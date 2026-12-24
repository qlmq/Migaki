"""The parts of AvsBatch's job run the app's tasks use: the script (AviSynth task and
its preview), probing, the audio analysis and the ffmpeg command (encode task).

Copied from AvsBatch (``core/encoder.py``, 2026-12-19) without its whole-job run
(the app runs the tasks) and its ffmpeg templates (the app uses AviSynth templates
only).
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

from . import avs, chapters, expr, streamindex
from .errors import Canceled, JobError
from .job import Job, joins_as_stream
from .prep import indexed_variables
from .presets import NORMALIZE_LOUDNESS, NORMALIZE_NONE, NORMALIZE_PEAK, AudioPreset
from .proc import CancelToken, capture, ffprobe_json, run, split_args, without_address
from .settings import Settings
from .templates import TemplateStore

SCRIPT_NAME = "job.avs"
AUDIO_SCRIPT_NAME = "audio.avs"

Log = Callable[[str, str], None]   # (level: info/ok/warn/error/tool, message)


@dataclass
class Callbacks:
    log: Log
    stage: Callable[[str], None] = lambda text: None                  # "Preprocessing", ...
    progress: Callable[[int, int, float], None] = lambda done, total, fps: None
    # A step that counts no frames (indexing, audio analysis): the fraction done, 0..1.
    # None: as progress in per mille.
    part: Callable[[float], None] | None = None

    def fraction(self, done: float) -> None:
        if self.part is not None:
            self.part(done)
        else:
            self.progress(int(done * 1000), 1000, 0.0)


@dataclass
class AudioTrack:
    index: int              # among the source's audio streams (ffmpeg's 0:a:<index>)
    channels: int = 0
    sample_rate: int = 0


@dataclass
class ScriptInfo:
    """What the source gives: the script's output, or the input file (after the trim)."""
    width: int = 0
    height: int = 0
    frames: int = 0
    fps: str = ""
    pix_fmt: str = ""
    tracks: list[AudioTrack] = field(default_factory=list)   # the audio tracks used
    duration: float = 0.0
    # frames is the duration times the frame rate (the file does not say): it can be
    # too many, e.g. a VOB's duration counts its audio (see count_frames)
    frames_estimated: bool = False

    @property
    def has_audio(self) -> bool:
        return bool(self.tracks)

    @property
    def channels(self) -> int:
        return self.tracks[0].channels if self.tracks else 0

    @property
    def sample_rate(self) -> int:
        return self.tracks[0].sample_rate if self.tracks else 0

    def describe(self) -> str:
        text = f"{self.width}x{self.height} {self.pix_fmt} {self.fps} fps, {self.frames} frames"
        if not self.tracks:
            return text + ", no audio"
        audio = ", ".join(f"{t.channels} ch {t.sample_rate} Hz" for t in self.tracks)
        return text + (f", audio {audio}" if len(self.tracks) == 1
                       else f", {len(self.tracks)} audio tracks ({audio})")


@dataclass
class Source:
    """What ffmpeg reads: a generated script, or a video file (the encode task's input)."""
    path: Path | str
    avisynth: bool
    info: ScriptInfo
    input_opts: list[str] = field(default_factory=list)   # the template's @ffmpeg-input

    def input_args(self, seek: float = 0.0) -> list[str]:
        """ffmpeg's arguments to open the source, starting `seek` seconds in."""
        args = list(self.input_opts)
        if seek > 0:
            args += ["-ss", f"{seek:.6f}"]
        if self.avisynth:
            return args + ["-f", "avisynth", "-i", str(self.path)]
        return args + ["-i", str(self.path)]


@dataclass
class Prepared:
    """A job resolved against the templates and settings: the AviSynth task's has no
    encoding (video / audio None), the encode task's has ffmpeg's options for the video
    and its audio preset."""
    template: avs.Template
    video: list[str] | None
    audio: AudioPreset | None
    work: Path
    variables: dict = field(default_factory=dict)    # the preprocessor's outputs


# ------------------------------------------------------------------ helpers

def work_dir(settings: Settings, job: Job) -> Path:
    return settings.work_root() / job.id


def template_text(name: str) -> str:
    """The template's script ("" if there is none)."""
    return TemplateStore.current().text(name) or ""


def job_template(job: Job) -> avs.Template:
    """The template the job uses: its own text (edited in the job), else the saved one."""
    if job.script.strip():
        return avs.Template.parse(job.template or "job", job.script)
    if not job.template:
        raise JobError("The job has no script: no template is selected.")
    text = TemplateStore.current().text(job.template)
    if text is None:
        raise JobError(f"Template not found: {job.template}")
    return avs.Template.parse(job.template, text)


def prepare(job: Job, settings: Settings) -> Prepared:
    """The template and the work folder (the script, the preview)."""
    if not job.inputs:
        raise JobError("The job has no input file.")
    for name in job.inputs:
        if not Path(name).is_file():
            raise JobError(f"Input file not found: {name}")
    template = job_template(job)
    return Prepared(template, None, None, work_dir(settings, job))


def script_variables(job: Job, template: avs.Template, prep_vars: dict,
                     work: Path) -> dict[str, str]:
    """All variables given to the template, as AviSynth literals (core/completion.py lists
    them). ``work``: the folder the script is written in; it exists."""
    left, right, top, bottom = job.effective_crop(template.crop)
    variables: dict[str, str] = {
        "input_path": avs.literal(Path(job.inputs[0])),
        "input_count": avs.literal(len(job.inputs)),
    }
    for number, name in enumerate(job.inputs, 1):
        variables[f"input_path_{number}"] = avs.literal(Path(name))
    variables |= {
        "work_dir": avs.literal(work),
        "crop_left": avs.literal(left), "crop_right": avs.literal(right),
        "crop_top": avs.literal(top), "crop_bottom": avs.literal(bottom),
        "trim_start": avs.literal(int(job.trim_start)),
    }
    for name, value in prep_vars.items():
        variables[name] = avs.literal(Path(value) if isinstance(value, str) and value else value)
    params = avs.parse_params(job.params)
    clashes = sorted(set(n.lower() for n in params) & set(n.lower() for n in variables))
    if clashes:
        raise JobError(f"Parameters cannot replace built-in variables: {', '.join(clashes)}")
    return variables | params


def build_script(job: Job, prepared: Prepared, settings: Settings,
                 callbacks: Callbacks) -> Path:
    """Write the job's script. A DGIndex project as the input (the DGIndex task's output)
    adds its variables (d2v_path, wav_path...)."""
    prepared.work.mkdir(parents=True, exist_ok=True)
    prep_vars = indexed_variables(job.inputs)
    folders, missing = settings.autoload_folders()
    for folder in missing:
        callbacks.log("warn", f"Plugin folder not found (Preferences > AviSynth > Plugin folders): {folder}")
    prepared.variables = dict(prep_vars)
    text = avs.render(prepared.template.text, script_variables(
        job, prepared.template, prep_vars, prepared.work), folders)
    path = prepared.work / SCRIPT_NAME
    avs.write_script(path, text)
    return path


def read_script(path: Path) -> str:
    """A generated script as AviSynth reads it, with \n line ends."""
    return path.read_bytes().decode(avs.SCRIPT_ENCODING, "replace").replace("\r\n", "\n")


def explain_line(message: str, script: Path, template_text: str) -> str:
    """Add which template line an AviSynth error is about: it counts the lines of the
    generated script, which has the variables and plugin folders on top."""
    line = avs.script_error_line(message, script.name)
    try:
        number = line and avs.template_line(read_script(script), template_text, line)
    except OSError:
        number = None
    return f"{message}\n\n{script.name} line {line} = line {number} of the template" if number \
        else message


def probe_script(settings: Settings, script: Path, cancel: CancelToken | None = None) -> ScriptInfo:
    info = ffprobe_json(settings.tool_path("ffprobe"), str(script), avisynth=True, cancel=cancel)
    result = ScriptInfo()
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "video" and not result.width:
            result.width = int(stream.get("width") or 0)
            result.height = int(stream.get("height") or 0)
            result.frames = int(stream.get("nb_frames") or 0)
            result.fps = stream.get("r_frame_rate") or ""
            result.pix_fmt = stream.get("pix_fmt") or ""
    result.tracks = _audio_tracks(info.get("streams", []))[:1]   # a script has one
    result.duration = float(info.get("format", {}).get("duration") or 0)
    if not result.width:
        raise JobError("The script has no video.")
    return result


def _audio_tracks(streams: list[dict]) -> list[AudioTrack]:
    tracks = [s for s in streams if s.get("codec_type") == "audio"]
    return [AudioTrack(i, int(s.get("channels") or 0), int(s.get("sample_rate") or 0))
            for i, s in enumerate(tracks)]


def probe_input(settings: Settings, path: Path | str,
                cancel: CancelToken | None = None) -> ScriptInfo:
    """The input file's video and all its audio tracks."""
    info = ffprobe_json(settings.tool_path("ffprobe"), str(path), avisynth=False, cancel=cancel)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    if video is None:
        raise JobError(f"The input has no video: {path}")
    fps = video.get("avg_frame_rate") or ""
    if fps in ("", "0/0"):
        fps = video.get("r_frame_rate") or ""
    duration = float(info.get("format", {}).get("duration") or video.get("duration") or 0)
    frames = int(video.get("nb_frames") or 0)
    estimated = False
    if not frames and duration and _fraction(fps):
        frames = round(duration * _fraction(fps))
        estimated = True
    return ScriptInfo(int(video.get("width") or 0), int(video.get("height") or 0), frames, fps,
                      video.get("pix_fmt") or "", _audio_tracks(streams), duration, estimated)


def count_frames(settings: Settings, inputs: JobInput,
                 cancel: CancelToken | None = None) -> int:
    """The input's video frames, counted: its packets are read, not decoded (a 9 MB
    VOB takes about 2 s). 0 if ffprobe cannot tell."""
    code, out, _ = capture([settings.tool_path("ffprobe"), "-v", "error", "-select_streams",
                            "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets",
                            "-of", "csv=p=0", *inputs.args()], cancel)
    if cancel is not None and cancel.canceled:
        raise Canceled()
    try:
        return int(out.strip().splitlines()[0]) if code == 0 else 0
    except (ValueError, IndexError):
        return 0


CONCAT_LIST = "inputs.ffconcat"


@dataclass
class JobInput:
    """A job's input files read by ffmpeg as one: a single file; parts of a program or
    transport stream joined byte for byte (the concat: protocol, so a GOP split
    between VOB files stays whole); other files one after another (the concat
    demuxer, from a list in the work folder; they need the same streams)."""
    target: str                     # what -i reads
    info: ScriptInfo                # the first file's streams; frames/duration of all
    list_path: Path | None = None   # the concat demuxer's list
    list_text: str = ""
    index: streamindex.StreamIndex | None = None    # see index_input

    def args(self) -> list[str]:
        """-f ... -i ...; writes the list again if the work folder was cleared."""
        if self.list_path is None:
            return ["-i", self.target]
        if not self.list_path.exists():
            self.list_path.parent.mkdir(parents=True, exist_ok=True)
            self.list_path.write_text(self.list_text, "utf-8")
        return ["-f", "concat", "-safe", "0", "-i", self.target]


def _ffconcat_quote(path: str) -> str:
    return "'" + path.replace("'", "'\\''") + "'"


def open_inputs(settings: Settings, job: Job, work: Path,
                cancel: CancelToken | None = None) -> JobInput:
    """Probe the job's inputs and say how ffmpeg reads them as one."""
    paths = [Path(p) for p in job.inputs]
    if len(paths) == 1:
        return JobInput(str(paths[0]), probe_input(settings, paths[0], cancel))
    if joins_as_stream(job.inputs):
        # Parts of one stream: its streams from the first part, its length as a whole
        # (the parts' own lengths overlap where a GOP is split between them).
        target = "concat:" + "|".join(job.inputs)
        with ThreadPoolExecutor(2) as pool:
            first, whole = pool.map(lambda x: probe_input(settings, x, cancel), (paths[0], target))
        return JobInput(target, replace(first, frames=whole.frames, duration=whole.duration,
                                        frames_estimated=whole.frames_estimated))
    with ThreadPoolExecutor(min(8, len(paths))) as pool:      # ffprobe each file at once
        infos = list(pool.map(lambda x: probe_input(settings, x, cancel), paths))
    first = infos[0]
    for path, info in zip(paths[1:], infos[1:]):
        differs = [what for what, a, b in (
            ("size", (first.width, first.height), (info.width, info.height)),
            ("frame rate", _fraction(first.fps), _fraction(info.fps)),
            ("audio tracks", len(first.tracks), len(info.tracks))) if a != b]
        if differs:
            raise JobError(f"Cannot join {path.name} to {paths[0].name}: its "
                           f"{', '.join(differs)} differ{'s' if len(differs) == 1 else ''}.")
    info = replace(first, frames=sum(i.frames for i in infos),
                   duration=sum(i.duration for i in infos),
                   frames_estimated=any(i.frames_estimated for i in infos))
    lines = ["ffconcat version 1.0"]
    for path, part in zip(paths, infos):
        lines.append(f"file {_ffconcat_quote(str(path))}")
        if part.duration:
            lines.append(f"duration {part.duration:.6f}")
    target = work / CONCAT_LIST
    result = JobInput(str(target), info, target, "\n".join(lines) + "\n")
    target.unlink(missing_ok=True)
    result.args()
    return result


def needs_index(job: Job, inputs: JobInput) -> bool:
    """Whether frames cannot be found by time: the input's timestamps jump."""
    return inputs.list_path is None and streamindex.clock_jumps(job.inputs)


def index_input(settings: Settings, job: Job, inputs: JobInput,
                cancel: CancelToken | None = None) -> None:
    """List the input's frames (reads all of it), for a preview that can seek."""
    fps = _fraction(inputs.info.fps)
    inputs.index = streamindex.build(settings.tool_path("ffprobe"), job.inputs, inputs.target,
                                     fps, cancel)
    frames = inputs.index.frames
    inputs.info = replace(inputs.info, frames=frames,
                          duration=float(frames / fps) if fps else inputs.info.duration)


def _fraction(text: str) -> Fraction:
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError):
        return Fraction(0)
    return value if value > 0 else Fraction(0)


def build_source(job: Job, prepared: Prepared, settings: Settings, cancel: CancelToken,
                 callbacks: Callbacks) -> Source:
    """Write the job's script and open it (the AviSynth task and its preview). An
    AviSynth error names the template's line."""
    template = prepared.template
    script = build_script(job, prepared, settings, callbacks)
    callbacks.stage("Opening script")
    try:
        info = probe_script(settings, script, cancel)
    except JobError as e:
        raise JobError(explain_line(str(e), script, template.text)) from None
    return Source(script, True, info, split_args(template.ffmpeg_input))


_COPY_VIDEO = re.compile(r"(?:^|\s)-(?:c|codec|c:v|codec:v|vcodec)(?::0)?\s+copy(?:\s|$)")
_COPY_AUDIO = re.compile(r"(?:^|\s)-(?:c|codec|c:a|codec:a|acodec)(?::\d+)?\s+copy(?:\s|$)")


def is_video_copy(options: str) -> bool:
    return bool(_COPY_VIDEO.search(options))


def is_audio_copy(preset: AudioPreset) -> bool:
    return bool(_COPY_AUDIO.search(preset.args))


# ------------------------------------------------------------ audio analysis

_JSON_BLOCK = re.compile(r"\{[^{}]*\}", re.S)
_MAX_VOLUME = re.compile(r"max_volume:\s*(-?[\d.]+|-inf) dB")


def analyze_audio(preset: AudioPreset, source: Source, track: AudioTrack, settings: Settings,
                  cancel: CancelToken, callbacks: Callbacks,
                  script_dir: Path | None = None) -> float | None:
    """The gain (dB) that normalizes one audio track, or None for no change.

    A script is read through an audio-only copy (KillVideo), so heavy video filters
    do not run; an input file is read with -vn.
    """
    if preset.normalize == NORMALIZE_NONE:
        return None
    if source.avisynth:
        audio_script = (script_dir / AUDIO_SCRIPT_NAME) if script_dir \
            else source.path.with_name(AUDIO_SCRIPT_NAME)
        avs.write_script(audio_script,
                         f'Import({avs.quote(avs.ansi_path(source.path))})\nKillVideo()\n')
        input_args = ["-f", "avisynth", "-i", str(audio_script)]
    else:
        input_args = source.input_args()
    if preset.normalize == NORMALIZE_LOUDNESS:
        audio_filter = (f"loudnorm=I={preset.lufs}:TP={preset.true_peak}:LRA=50"
                        ":print_format=json")
    elif preset.normalize == NORMALIZE_PEAK:
        audio_filter = "volumedetect"
    else:
        raise JobError(f"Unknown normalize mode '{preset.normalize}'")

    count = len(source.info.tracks)
    which = f" track {track.index + 1}" if count > 1 else ""
    callbacks.stage("Analyzing audio" + which)
    callbacks.log("info", f"Analyzing audio{which} ({preset.normalize})...")
    args = [settings.tool_path("ffmpeg"), "-hide_banner", "-nostdin", "-nostats",
            "-progress", "pipe:1", *input_args, "-map", f"0:a:{track.index}",
            "-vn", "-sn", "-dn", "-af", audio_filter, "-f", "null", "-"]
    stderr: list[str] = []
    duration = source.info.duration

    def on_progress(line: str) -> None:
        key, _, value = line.partition("=")
        if key == "out_time_us" and duration > 0 and value.strip().isdigit():
            done = min(1.0, int(value) / 1e6 / duration)
            callbacks.fraction(done)

    code = run(args, cancel, on_progress, stderr.append)
    if code != 0:
        for line in stderr[-15:]:
            callbacks.log("tool", line)
        reason = next((line for line in stderr[-15:] if "error" in line.lower()),
                      stderr[-1] if stderr else "")
        raise JobError(f"Audio analysis failed (ffmpeg exit {code}): "
                       + without_address(reason).strip())
    output = "\n".join(stderr)
    if preset.normalize == NORMALIZE_PEAK:
        match = _MAX_VOLUME.search(output)
        if not match:
            raise JobError("Audio analysis gave no peak level.")
        if match.group(1) == "-inf":
            callbacks.log("warn", "The audio is silent; no normalization.")
            return None
        peak = float(match.group(1))
        gain = preset.peak_db - peak
        callbacks.log("info", f"Peak {peak:.2f} dBFS -> gain {gain:+.2f} dB "
                              f"(target {preset.peak_db} dBFS)")
        return gain

    blocks = _JSON_BLOCK.findall(output)
    try:
        measured = json.loads(blocks[-1])
        loudness = float(measured["input_i"])
        true_peak = float(measured["input_tp"])
    except (IndexError, KeyError, ValueError):
        raise JobError("Audio analysis gave no loudness values.") from None
    if loudness == float("-inf") or loudness < -70:
        callbacks.log("warn", "The audio is (nearly) silent; no normalization.")
        return None
    gain = preset.lufs - loudness
    callbacks.log("info", f"Loudness {loudness:.2f} LUFS, true peak {true_peak:.2f} dBTP")
    if true_peak + gain > preset.true_peak:
        capped = preset.true_peak - true_peak
        callbacks.log("warn", f"Reaching {preset.lufs} LUFS needs {gain:+.2f} dB, which would put "
                              f"the true peak above {preset.true_peak} dBTP: using {capped:+.2f} dB "
                              f"(result about {loudness + capped:.1f} LUFS).")
        gain = capped
    else:
        callbacks.log("info", f"Gain {gain:+.2f} dB (target {preset.lufs} LUFS)")
    return gain


def _with_volume(args: list[str], gain: float) -> list[str]:
    """Put volume=<gain>dB first in the audio filter chain of the args."""
    volume = f"volume={gain:.3f}dB"
    for flag in ("-af", "-filter:a", "-filter:a:0"):
        if flag in args:
            i = args.index(flag)
            if i + 1 < len(args):
                return args[:i + 1] + [f"{volume},{args[i + 1]}"] + args[i + 2:]
    return args + ["-af", volume]


# ----------------------------------------------------------------- encoding

def _is_option(token: str) -> bool:
    return bool(re.match(r"-[A-Za-z]", token))


def _track_option(option: str, number: int) -> str:
    """-b:a -> -b:a:1, -ac -> -ac:a:1 (the option for one output audio stream)."""
    if option in ("-af", "-filter:a"):
        return f"-filter:a:{number}"
    name, _, spec = option.partition(":")
    return f"{name}:{spec or 'a'}:{number}"


def audio_args(preset: AudioPreset, info: ScriptInfo, gains: list[float | None]) -> list[str]:
    """-map and the preset's options for the audio tracks; {expressions} and the
    normalization gain are worked out per track."""
    def names(track: AudioTrack) -> dict[str, float]:
        return {"ch": track.channels or 2, "sr": track.sample_rate or 48000,
                "width": info.width, "height": info.height}

    tracks = info.tracks
    args = [part for track in tracks for part in ("-map", f"0:a:{track.index}")]
    if len(tracks) == 1:
        options = split_args(expr.expand(preset.args, names(tracks[0])))
        return args + (_with_volume(options, gains[0]) if gains[0] is not None else options)

    # Several tracks: options with an {expression} and the filters are given per track.
    tokens = split_args(preset.args)
    common: list[str] = []
    per_track: list[tuple[str, str]] = []
    audio_filter = ""
    i = 0
    while i < len(tokens):
        token = tokens[i]
        value = tokens[i + 1] if i + 1 < len(tokens) and _is_option(token) \
            and not _is_option(tokens[i + 1]) else None
        if value is None:
            common.append(token)
            i += 1
            continue
        if token in ("-af", "-filter:a"):
            audio_filter = value
        elif "{" in value:
            per_track.append((token, value))
        else:
            common += [token, value]
        i += 2
    args += common
    for number, track in enumerate(tracks):
        for option, value in per_track:
            args += [_track_option(option, number), expr.expand(value, names(track))]
        chain = [f"volume={gains[number]:.3f}dB"] if gains[number] is not None else []
        chain += [audio_filter] if audio_filter else []
        if chain:
            args += [f"-filter:a:{number}", ",".join(chain)]
    return args


def file_chapters(job: Job, settings: Settings, prepared: Prepared, source: Source,
                  cancel: CancelToken | None = None) -> list[float]:
    """Output times of chapters at the input files' starts. From the DGIndex project
    when there is one (exact, GOP by GOP); else from the files' lengths."""
    starts = None
    d2v = prepared.variables.get("d2v_path")
    if d2v:
        starts = chapters.d2v_file_starts(Path(d2v))
    # (The app's AviSynth task reads the DGIndex task's project: its one input.)
    reads_d2v = bool(d2v) and [Path(p) for p in job.inputs] == [Path(d2v)]
    if starts is None or (len(starts) != len(job.inputs) and not reads_d2v):
        with ThreadPoolExecutor(min(8, len(job.inputs))) as pool:
            infos = list(pool.map(lambda p: probe_input(settings, p, cancel), job.inputs))
        starts = chapters.cumulative_starts([i.duration for i in infos])
    info = source.info
    # The template trims; assume in its output frames (Trim after the deinterlacer).
    fps = _fraction(info.fps)
    offset = float(job.trim_start / fps) if fps else 0.0
    length = info.duration or (float(info.frames / _fraction(info.fps)) if _fraction(info.fps) else 0.0)
    return chapters.chapter_times(starts, offset, length)


def encode_command(settings: Settings, prepared: Prepared, source: Source,
                   gains: list[float | None], output: Path,
                   chapter_file: Path | None = None) -> list[str]:
    info = source.info
    # (level+: "[error] " before an error, for its reason when it fails: proc.FfmpegErrors)
    args = [settings.tool_path("ffmpeg"), "-hide_banner", "-loglevel", "level+info", "-nostdin",
            "-nostats", "-y", "-progress", "pipe:1", *source.input_args()]
    if chapter_file:    # input 1: chapters only, replacing the input's own
        args += ["-f", "ffmetadata", "-i", str(chapter_file), "-map_chapters", "1"]
    args += ["-map", "0:v:0"]
    args += prepared.video
    if prepared.audio and info.has_audio:
        args += audio_args(prepared.audio, info, gains)
    else:
        args += ["-an"]
    args += split_args(prepared.template.ffmpeg_output)
    args.append(str(output))
    return args

