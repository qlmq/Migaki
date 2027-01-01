"""Task types that run a video engine's own command line in the engine's venv.

The engine is a folder (a tool: Preferences > Tools) with its own Python,
``.venv\\Scripts\\python.exe`` there unless the tool ``<name>_python`` names
another one (``EngineTools``). The engine's code is used as it is. With an ``installer``
(studio/installer.py) the user can have the folder made there.

Such engines write a video without audio. The task has it written to its own
folder in the job's working folder (``scratch_folder``) and then ``add_audio``
copies it, with the input's audio tracks and chapters, into the task's output
(the file type of the encoding settings: .mkv, or .mp4 with its index first;
``check_output`` tries the audio in it before the engine starts). Audio keeps
its place relative to the input's first video frame, the engine's first frame,
and is cut at the video's end when the engine leaves out the input's end
(``EngineTask.stops_early``). Without audio, a non-.mp4 video is moved.

``EngineTask`` puts these together for a task type whose settings are
parameters (``taskkit.params``, with the built-in presets of ``built_in``,
"Default" = the engine's defaults unless a subclass gives others, and the
user's; ``make_presets`` may give another store, as FlashVSR+'s) plus the
shared encoding page (``encoding.codec_parameters`` and ``encoding.AUDIO_ITEMS``):
a subclass gives the parameters, the engine's tools, the command line and how to
read its output lines. An engine that follows the ``--progress-json`` agreement
(``json_progress``; FlashVSR+, RelayVSR, ReCaVSR) needs no reader of its own:
``JsonProgress`` reads its ``@@progress {json}`` lines, a cancel is written to
its stdin (the process tree is killed only if that takes ``CANCEL_TIMEOUT``;
without the agreement always) and the temporary files it announced are removed
when it did not end well.

The engine's environment (``engine_env``): the app's .env stays out, TEMP / TMP
point at the task's folder, so what an engine stages there is removed with the
job's working folder (torch's compile cache stays where it would be without
that). ``temp_in_task_folder = False`` leaves them as they are (FlashVSR+, whose
own .env sets TEMP).
"""

from __future__ import annotations

import getpass
import json
import os
import re
import statistics
import time
from collections import deque
from pathlib import Path
from typing import Callable, Iterable

from studio import media, project_env, tools
from studio.taskkit import encode_presets, encoding, params
from studio.taskkit.base import Canceled, RunContext, TaskError, TaskType
from studio.taskkit.process import child_env, remove_files, run_process

VENV_PYTHON = Path(".venv") / "Scripts" / "python.exe"
FFMPEG = tools.Tool("ffmpeg")     # shared with the FFmpeg task, which describes it


class EngineTools:
    """The tools for an engine: its folder (``name``) and its Python (``name_python``).

    ``marker``: a file in the folder, relative to it, that shows it is the engine's."""

    def __init__(self, name: str, label: str, marker: str, folder_description: str,
                 python_description: str, installer=None):
        self.name = name
        self.label = label
        self.marker = marker
        self.folder = tools.Tool(name, folder_description, folder=True,
                                 installer=installer)
        self.python = tools.Tool(name + "_python", python_description, optional=True,
                                 fallback=self._venv_python)

    def _venv_python(self) -> str | None:
        folder = tools.resolve(self.name, self.folder)
        return str(Path(folder) / VENV_PYTHON) if folder else None

    def required(self) -> tuple[tools.Tool, ...]:
        return self.folder, self.python, FFMPEG

    def locate(self, tr: Callable[[str], str]) -> tuple[Path, str]:
        """The engine's folder and Python; TaskError when they are not set up."""
        folder = tools.resolve(self.name, self.folder)
        if not folder or not (Path(folder) / self.marker).is_file():
            raise TaskError(tr("{engine} is not set up: set the tool \"{tool}\" to its folder "
                               "(the one with {file}) in Preferences > Tools").format(
                engine=self.label, tool=self.name, file=self.marker))
        python = tools.resolve(self.python.name, self.python) or str(Path(folder) / VENV_PYTHON)
        if not Path(python).is_file():
            raise TaskError(tr("{engine}'s Python is not found: {path}").format(
                engine=self.label, path=python))
        return Path(folder), python


def scratch_folder(context: RunContext, type_id: str) -> Path:
    """The task's own folder in the job's working folder, emptied (engines may refuse to
    overwrite what an earlier run left)."""
    folder = context.work_dir / type_id
    folder.mkdir(parents=True, exist_ok=True)
    for path in folder.iterdir():
        if path.is_file():
            path.unlink(missing_ok=True)
    return folder


def _inductor_cache(env: dict[str, str]) -> str:
    """Where torch keeps its compile cache by default (torch._inductor's cache_dir)."""
    user = re.sub(r'[\\/:*?"<>|]', "_", getpass.getuser())
    temp = env.get("TEMP") or env.get("TMP") or os.environ.get("TEMP", "")
    return str(Path(temp) / f"torchinductor_{user}")


def engine_env(context: RunContext, scratch: Path | None, extra: dict[str, str] | None = None) -> dict:
    """The app's .env left out; TEMP / TMP in ``scratch`` (None: as they are)."""
    env = child_env(context, {"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8",
                              "PYTHONUTF8": "1", "NO_COLOR": "1"})
    for key, before in project_env.REPLACED.items():
        if before is None:
            env.pop(key, None)
        else:
            env[key] = before
    if scratch is not None:
        env.setdefault("TORCHINDUCTOR_CACHE_DIR", _inductor_cache(env))
        env["TEMP"] = env["TMP"] = str(scratch)
    env.update(extra or {})
    return env


def command_line(args: list[str]) -> str:
    return "> " + " ".join(f'"{a}"' if " " in a else a for a in args)


PROGRESS_PREFIX = "@@progress "
FRAMES = re.compile(r"^frames \d+")
CANCEL_TIMEOUT = 10.0     # seconds an engine that reads "cancel" may take (about 1 is usual)
# How a Python program names what stopped it on stderr's last line ("ValueError: ...",
# argparse's "inference.py: error: ..."), or an encoder's own error ("x265 [error]: ...",
# "Svt[error]: ...").
REASON = re.compile(r"^(?!\w*Warning:)[A-Za-z_][\w.]*: \S|^\w+ ?\[error\]: \S")
# What an encoder says besides. x265 inside the engine's process writes it only when the
# process ends, so after the reason ("x265 [warning]: Source height < 720p; ...").
ENCODER_NOTICE = re.compile(r"^\w+ ?\[(?:debug|info|warn|warning)\]: ")


# The fields JsonProgress needs, by event (tools/check_engines.py --real finds them in the
# engines' sources). Others are read when there: done's vram_peak_gib and ram_peak_gib.
PROGRESS_FIELDS = {"start": {"total_frames", "total_exact"}, "temporary": {"path"},
                   "chunk": {"frames", "seconds", "produced", "total_frames", "total_exact"},
                   "done": {"frames", "inference_seconds"}}


class JsonProgress:
    """Reads an engine's ``@@progress {json}`` lines (events start, temporary, chunk, done).

    The stage says "preparing" until the first chunk is out. That chunk is left out of the
    speed (and so of the time left): it includes compiling. The speed is the median of the
    last chunks, since a later one may compile too (ReCaVSR's second has another shape than
    its first). After the last chunk the encoder still has frames to write (SVT-AV1 holds about
    140: a minute or more at 4K), so the stage says that. ``done``'s "fps" is not needed: it is ``frames`` / ``inference_seconds``."""

    def __init__(self, context: RunContext, label: str, tr: Callable[[str], str]):
        self.context = context
        self.label = label
        self.preparing = tr("Preparing (loading, compiling)")
        self.finishing = tr("Encoding the last frames")
        self.temporaries: list[str] = []
        self.total: int | None = None
        self.chunks = 0
        self.pace: deque[float] = deque(maxlen=15)     # seconds per frame, without the first

    def read(self, line: str) -> bool:
        """True when the line was one of these (not for the log)."""
        if not line.startswith(PROGRESS_PREFIX):
            return False
        try:
            data = json.loads(line[len(PROGRESS_PREFIX):])
        except ValueError:
            return False
        if not isinstance(data, dict):
            return False
        kind = data.get("event")
        total = data.get("total_frames")
        # An estimate (the engine is still counting) does not replace an exact count.
        if total and (data.get("total_exact") or not self.total):
            self.total = total
        if kind == "start":
            self.context.progress(done=0, total=self.total, stage=self.preparing)
        elif kind == "temporary":
            self.temporaries.append(str(data.get("path") or ""))
        elif kind == "chunk":
            self.chunks += 1
            if self.chunks > 1 and data.get("frames") and data.get("seconds"):
                self.pace.append(data["seconds"] / data["frames"])
            produced = data.get("produced") or 0
            if self.total and produced > self.total:      # the estimate was too low
                self.total = produced
            last = data.get("total_exact") and produced == self.total
            self.context.progress(done=produced, total=self.total,
                                  stage=self.finishing if last else "",
                                  fps=1 / statistics.median_low(self.pace) if self.pace else None)
        elif kind == "done":
            frames, seconds = data.get("frames"), data.get("inference_seconds")
            self.context.progress(done=frames, total=frames, stage="")
            parts = [f"{frames} frames"]
            if seconds:
                parts.append(f"inference {seconds:.1f} s ({(frames or 0) / seconds:.2f} fps)")
            for key, name in (("vram_peak_gib", "VRAM"), ("ram_peak_gib", "RAM")):
                if data.get(key) is not None:
                    parts.append(f"{name} peak {data[key]} GiB")
            self.context.log(f"{self.label}: " + ", ".join(parts))
        return True


def run_engine(args: list[str], context: RunContext, on_line: Callable[[str, str], None],
               folder: Path, env: dict, label: str, tr: Callable[[str], str],
               cancel_text: str | None = None) -> None:
    """Run the engine in its folder (cancel: ``cancel_text`` to its stdin, without one the
    process tree is killed); TaskError when it fails (with the reason, if stderr ended
    with one, an encoder's notices aside), Canceled when it was canceled."""
    context.log(command_line(args))
    last_error = [""]

    def read(stream: str, line: str) -> None:
        if stream == "stderr" and line.strip() and not ENCODER_NOTICE.match(line.strip()):
            last_error[0] = line.strip()
        on_line(stream, line)

    try:
        code = run_process(args, context, read, cwd=str(folder), env=env,
                           cancel_text=cancel_text, cancel_timeout=CANCEL_TIMEOUT)
    except OSError as error:
        raise TaskError(tr("Cannot start {engine}: {error}").format(engine=label, error=error)) \
            from None
    if code is None:
        raise Canceled()
    if code != 0:
        problem = tr("{engine} ended with exit code {code}").format(engine=label, code=code)
        reason = last_error[0] if REASON.match(last_error[0]) else ""
        raise TaskError(f"{problem}: {reason}" if reason else problem)


def muxer(output: Path) -> str:
    """ffmpeg's format for the output."""
    return "mp4" if output.suffix.lower() == ".mp4" else "matroska"


def _trial(ffmpeg: str, context: RunContext, trial: Path, args: list[str]) -> str:
    """Write ``trial`` with ``args``, then remove it: ffmpeg's first message when it fails
    ("" when it works)."""
    lines: list[str] = []
    code = run_process([ffmpeg, "-v", "error", "-nostdin", "-y", *args, "-f", muxer(trial),
                        str(trial)], context, lambda _s, line: lines.append(line))
    trial.unlink(missing_ok=True)
    if code is None:
        raise Canceled()
    return next((line.strip() for line in lines if line.strip()), f"exit code {code}") \
        if code else ""


def container_problem(ffmpeg: str, context: RunContext, trial: Path, ffv1: bool,
                      audio: bool) -> tuple[str, str]:
    """Can ``ffmpeg`` put the video and the input's audio (copied) into a file like ``trial``
    (written with a moment of both, then removed)? ("", "") when it can, else ("video" or
    "audio", ffmpeg's reason)."""
    picture = ["-f", "lavfi", "-i", "color=s=64x64:d=0.1"]
    codec = ["-c:v", "ffv1" if ffv1 else "mpeg4"]
    if ffv1:
        found = _trial(ffmpeg, context, trial, [*picture, *codec])
        if found:
            return "video", found
    if audio:
        found = _trial(ffmpeg, context, trial, ["-t", "1", "-i", str(context.input), *picture,
                                                "-map", "1:v", "-map", "0:a?", *codec,
                                                "-c:a", "copy"])
        if found:
            return "audio", found
    return "", ""


def ffv1_error(tr: Callable[[str], str], reason: str) -> TaskError:
    """For ``container_problem``'s "video"."""
    return TaskError(tr("This ffmpeg cannot write ffv1 into .mp4 (8.0 or newer can): {reason}. "
                        "Choose the file type .mkv, or set a newer ffmpeg in Preferences > "
                        "Tools").format(reason=reason))


def audio_codec(fallback: str, track: media.AudioTrack) -> list[str]:
    """The encoder of a track the output cannot hold as it is, and its options."""
    if fallback == "pcm":
        return ["pcm_s24le" if track.wide else "pcm_s16le"]
    return ["aac", "320k"] if fallback == "aac" else [fallback]


def convert_audio(ffmpeg: str, context: RunContext, trial: Path, fallback: str) -> list[str]:
    """ffmpeg's options for the input's audio tracks: copied, those a file like ``trial`` cannot
    hold converted. TaskError (ffmpeg's reason, English) when one cannot be converted either."""
    options: list[str] = []
    for number, track in enumerate(media.audio_tracks(str(context.input))):
        one = ["-t", "1", "-i", str(context.input), "-map", f"0:a:{number}"]
        if not _trial(ffmpeg, context, trial, [*one, "-c:a", "copy"]):
            continue
        codec, *rate = audio_codec(fallback, track)
        reason = _trial(ffmpeg, context, trial,
                        [*one, "-c:a", codec, *(["-b:a", *rate] if rate else [])])
        if reason:
            raise TaskError(reason)
        options += [f"-c:a:{number}", codec, *([f"-b:a:{number}", *rate] if rate else [])]
        context.log(f"Audio track {number + 1} ({track.codec}) cannot be copied into "
                    f"{trial.suffix}: converted to {codec}")
    return options


def check_output(context: RunContext, scratch: Path, ffv1: bool, keep_audio: bool,
                 tr: Callable[[str], str], fallback: str = "stop") -> list[str]:
    """Before the engine starts: TaskError when its video or the input's audio cannot go into
    the output's file type, so that a run never fails at the copy after hours. The options
    for ``add_audio`` that convert the audio tracks it cannot hold (``fallback``)."""
    ffmpeg = tools.resolve(FFMPEG.name, FFMPEG)
    if not ffmpeg:
        raise TaskError(tr("ffmpeg is not found: set the tool \"ffmpeg\" in Preferences > Tools"))
    suffix = context.output.suffix.lower()
    trial = scratch / f"check{suffix}"
    kind, reason = container_problem(ffmpeg, context, trial, ffv1, keep_audio)
    if kind == "video":
        raise ffv1_error(tr, reason)
    if kind == "audio" and fallback != "stop":
        try:
            return convert_audio(ffmpeg, context, trial, fallback)
        except TaskError as error:
            raise TaskError(tr("The input's audio can be neither copied into {type} nor converted "
                               "to {codec}: {reason}. Choose another file type or audio format, "
                               "or switch \"Audio and chapters\" off").format(
                type=suffix, codec=fallback, reason=error)) from None
    if kind == "audio":
        raise TaskError(tr("The input's audio cannot be copied into {type}: {reason}. Choose "
                           "another file type, have the audio converted (\"Audio that cannot be "
                           "copied\"), or switch \"Audio and chapters\" off").format(
            type=suffix, reason=reason))
    return []


def moov_reserve(frames: int, seconds: float) -> int:
    """Bytes kept free at the start of an .mp4 for its index (moov): players that read the file
    from the start find it there, and the file is not written a second time (faststart). It
    grows with the video frames and audio packets, 0.6-1.6 KB a second with AAC, AC-3, DTS,
    FLAC and Opus (measured for FlashVSR+); what is left over stays as a free box."""
    return 65536 + 32 * frames + int(2000 * seconds)


def add_audio(context: RunContext, video: Path, keep_audio: bool, tr: Callable[[str], str],
              convert: Iterable[str] = (), cut: bool = False) -> None:
    """Copy the engine's ``video`` into the task's output, with the input's audio tracks
    and chapters when ``keep_audio`` (``convert``: ``check_output``'s options for them;
    ``cut``: the engine left out the input's end, the audio ends with the video). In .mp4
    the index goes first. Without the audio, a video of the output's file type (not .mp4)
    is moved instead of copied when it can be."""
    if not video.is_file():
        raise TaskError(tr("The engine wrote no video: {path}").format(path=video))
    mp4 = muxer(context.output) == "mp4"
    if not keep_audio and not mp4 and video.suffix.lower() == context.output.suffix.lower():
        try:
            os.replace(video, context.output)
            context.log(f"Moved {video.name} to the output")
            return
        except OSError:
            pass    # on another drive: copied below
    ffmpeg = tools.resolve(FFMPEG.name, FFMPEG)
    if not ffmpeg:
        raise TaskError(tr("ffmpeg is not found: set the tool \"ffmpeg\" in Preferences > Tools"))
    length = media.probe_video(str(video)) if mp4 or cut else None
    args = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", str(video)]
    if keep_audio:
        # ffmpeg starts each file at its earliest stream: when the input's video starts
        # after that, its audio moves with it (the engine's video starts at its first frame).
        facts = media.probe_video(str(context.input))
        late = max(0.0, facts.start - facts.file_start) if facts else 0.0
        if late > 0.0005:
            args += ["-itsoffset", f"{-late:.6f}"]
        if cut and length is not None and length.seconds:
            # The audio up to the video's end (-t counts on the time -itsoffset gave). Not
            # -shortest: it also cuts the video when the audio ends first, and its last
            # frames when both end together.
            args += ["-t", f"{length.seconds:.6f}"]
        args += ["-i", str(context.input), "-map", "0:v:0", "-map", "1:a?", "-map_chapters", "1"]
    else:
        args += ["-map", "0:v:0", "-map_chapters", "-1"]
    args += ["-c", "copy", *convert]
    reserve = None
    if mp4 and length is not None and length.frames and length.seconds:
        reserve = moov_reserve(length.frames, length.seconds)
    context.progress(stage=tr("Adding the audio") if keep_audio else tr("Writing the output"),
                     frames=False)

    def write(reserve: int | None) -> tuple[int | None, list[str]]:
        index = (["-moov_size", str(reserve)] if reserve else ["-movflags", "+faststart"]) \
            if mp4 else []
        command = [*args, *index, "-f", muxer(context.output), str(context.output)]
        context.log(command_line(command))
        lines: list[str] = []
        return run_process(command, context, lambda _s, line: lines.append(line)), lines

    code, lines = write(reserve)
    if code not in (0, None) and reserve and any("reserved_moov_size" in line for line in lines):
        code, lines = write(None)      # the index did not fit: written at the end, then moved
    if code is None:
        raise Canceled()
    if code != 0:
        for line in lines[-10:]:
            context.log(line)
        raise TaskError(tr("ffmpeg could not write the output (exit code {code})").format(code=code))
    video.unlink(missing_ok=True)


AUDIO = encoding.AUDIO     # the setting every engine task has
def precision(name: str, label: str, description: str) -> dict:
    """A bf16 / int8 choice of the group Precision (RelayVSR's and ReCaVSR's linear layers and
    attention)."""
    return {"name": name, "type": "choice", "group": "Precision", "label": label,
            "default": "bf16", "choices": ["bf16", "int8"], "description": description}


DEFAULT_PRESET = "Default"    # built in: the engine's defaults


def parameter_strings(parameters: list[params.Parameter],
                      presets: Iterable[str] = (DEFAULT_PRESET,)) -> set[str]:
    """The English texts of parameters and the built-in presets' names (for a main.py's
    translatable_strings)."""
    found = set(presets)
    for parameter in parameters:
        found.update((parameter.label, parameter.description, parameter.placeholder,
                      parameter.group))
        # Numbers and single words that read the same everywhere are left as they are.
        found.update(choice.label for choice in parameter.choices
                     if not re.fullmatch(r"[\d.x:]+|\.?[a-z]+[\w-]*", choice.label))
    return {text for text in found if text}


class Rate:
    """Frames per second from the frames counted so far (from the first report on, so a
    model's loading and compiling do not count)."""

    def __init__(self):
        self.first: tuple[float, int] | None = None

    def update(self, done: int) -> float | None:
        now = time.monotonic()
        if self.first is None:
            self.first = (now, done)
            return None
        seconds, frames = now - self.first[0], done - self.first[1]
        return frames / seconds if seconds > 0 and frames > 0 else None


class EngineTask(TaskType):
    """A task type that runs an engine's own command line (see the module's docstring).

    A subclass sets ``label``, ``description``, ``engine``, ``required_tools``
    (``engine.required()``), ``parameters`` (``with_audio``: its own and the audio's),
    ``suffix`` and implements ``command`` and, unless the engine reports as JSON
    (``json_progress``: ``command`` passes --progress-json), ``read_line``; ``prepare`` may
    check the input first."""

    category = "Upscaling"
    engine: EngineTools
    parameters: list[params.Parameter] = []
    json_progress = False             # see JsonProgress; also cancels through stdin
    # The built-in presets (their changes from the defaults), the one of a new task, and
    # the parameters no preset covers.
    built_in: dict[str, dict] = {DEFAULT_PRESET: {}}
    default_preset = DEFAULT_PRESET
    not_in_presets: tuple[str, ...] = ()
    # The shared encoding preset of a new task, for a type with ``encoding.codec_parameters``
    # ("": the type has none of the shared presets).
    default_encoding = ""
    # TEMP / TMP in the task's folder (engine_env); False for an engine whose own .env sets
    # them, so that its compile cache stays where it keeps it.
    temp_in_task_folder = True
    # The virtual memory it takes (GB, without the encoder) for 1080p and 4K output; what it
    # keeps on the GPU counts too. None: not known.
    memory: tuple[float, float] | None = None

    def __init__(self, type_id, folder, tr):
        super().__init__(type_id, folder, tr)
        self.by_name = {p.name: p for p in self.parameters}
        self.presets = self.make_presets()
        self.encodings = None
        if self.default_encoding:
            self.encodings = encoding.EncodePresetView(encode_presets.shared())
            self.editor_pages = params.PAGES

    def make_presets(self):
        """The task's presets of its parameters (in its data folder); with the shared encoding
        presets, the encoding and output settings are theirs, not in these."""
        shared = tuple(p.name for p in self.parameters if p.group in params.ENCODING_GROUPS) \
            if self.default_encoding else ()
        return params.ParameterPresets(self.id, self.parameters, self.built_in,
                                       (*self.not_in_presets, *shared))

    @classmethod
    def with_audio(cls, items: list[dict]) -> list[params.Parameter]:
        return params.parse_parameters([*items, *encoding.AUDIO_ITEMS])

    # -- values -----------------------------------------------------------------
    def full_values(self, values: dict) -> dict:
        return {**self.default_values(), **values}

    def default_values(self) -> dict:
        values = {**params.defaults(self.parameters), **self.built_in[self.default_preset],
                  params.PRESET_KEY: self.default_preset}
        if self.encodings is not None:
            values.update(self.encodings.values(self.default_encoding) or {})
            values[encode_presets.KEY] = self.default_encoding
        return values

    def memory_needed(self, values: dict) -> float:
        """From the output's height (16:9); 0 when only the input tells it."""
        values = self.full_values(values)
        height = values.get("height")
        if self.memory is None or not height or values.get("size", "height") == "factor" \
                or values.get("size") == "model":
            return 0
        low, high = self.memory
        share = (height ** 2 - 1080 ** 2) / (2160 ** 2 - 1080 ** 2)      # by the pixels
        return low + (high - low) * max(share, 0) + self.encoder_memory(values)

    def encoder_memory(self, values: dict) -> float:
        """The encoder's part of ``memory_needed``: as much as an ffmpeg of its own takes."""
        return encoding.memory_needed(values)

    def preset_keys(self) -> tuple[str, ...]:
        """The values that name a preset (not parameters)."""
        return (params.PRESET_KEY,) + ((encode_presets.KEY,) if self.encodings else ())

    def upgrade_values(self, values: dict) -> dict:
        """Before the shared encoding presets (2026-12-21): the settings without a name."""
        if self.encodings is None or "codec" not in values:
            return values
        return {encode_presets.KEY: "", **encoding.upgraded(values)}

    def saved_problems(self, values: dict) -> list[str]:
        return params.saved_problems(self.parameters, values, self.preset_keys())

    def problems(self, values: dict) -> list[str]:
        return params.problems(self.parameters, self.full_values(values), self.tr)

    def summary_parts(self, values: dict) -> list[str]:
        """A few words about the values for the job list (after the preset's name)."""
        return []

    def summary(self, values: dict) -> str:
        values = self.full_values(values)
        parts = self.summary_parts(values)
        preset = values[params.PRESET_KEY]
        if preset in self.presets.names():   # its name, * when the values were changed from it
            changed = not self.presets.matches(preset, values)
            name = self.tr(preset) if preset in self.presets.builtin else preset
            parts.insert(0, name + ("*" if changed else ""))
        return " · ".join(parts)

    def encoding_name(self, values: dict) -> str:
        """For the summary: the encoding preset (* when changed from it), else the codec."""
        name = values.get(encode_presets.KEY, "")
        if self.encodings is None or self.encodings.values(name) is None:
            return values["codec"]
        return name + ("" if self.encodings.matches(name, values) else "*")

    def fingerprint(self, values: dict) -> str:
        values = self.full_values(values)
        for key in self.preset_keys():           # the names change nothing in the output
            values.pop(key)
        return super().fingerprint(values)

    def output_extension(self, values: dict, input_suffix: str) -> str:
        return encoding.output_extension(self.full_values(values))

    def create_editor(self, parent):
        return params.ParameterEditor(self.parameters, self.tr, parent, self.presets, hide=True,
                                      encodings=self.encodings)

    # -- running ------------------------------------------------------------------
    def video_name(self, values: dict) -> str:
        """The file the engine writes, in the task's folder."""
        return encoding.video_name(values) if self.default_encoding else "engine.mp4"

    def command(self, values: dict, input_path: str, video: Path, python: str,
                folder: Path) -> list[str]:
        raise NotImplementedError

    def environment(self, folder: Path) -> dict[str, str]:
        """Variables the engine needs besides engine_env's."""
        return {}

    def prepare(self, context: RunContext, values: dict, folder: Path, state: dict) -> None:
        """Before the engine starts (e.g. read the input's size); may change ``values`` (the
        run's own copy) for this input and raise TaskError."""

    def allow_odd_size(self, context: RunContext, values: dict, width: int, height: int) -> None:
        """For ``prepare``: an output with an odd side is written 4:4:4 (in as many bits);
        TaskError when the codec cannot."""
        if not (width % 2 or height % 2):
            return
        codec = values["codec"]
        chosen = values[f"{codec}_format"]
        wanted = encoding.full_chroma(codec, chosen)
        if wanted is None:
            raise TaskError(self.tr(
                "The output would be {width}x{height}: {codec} cannot encode an odd width or "
                "height. Choose libx264, libx265, h264_nvenc or ffv1, or another size").format(
                width=width, height=height, codec=codec))
        if wanted != chosen:
            values[f"{codec}_format"] = wanted
            context.log(f"The output is {width}x{height} (an odd side): {wanted} instead "
                        f"of {chosen}")

    def stops_early(self, values: dict) -> bool:
        """The engine leaves out the input's end (the audio is cut at its video's end)."""
        return False

    def read_line(self, line: str, context: RunContext, state: dict) -> bool:
        """An output line of the engine (not its JSON progress): True when it was progress
        (logged now and then), such as "frames N/M", what the forks print beside the JSON."""
        return self.json_progress and FRAMES.match(line) is not None

    def run(self, context: RunContext) -> None:
        tr = self.tr
        label = tr(self.label)
        if len(context.inputs) > 1:
            raise TaskError(tr("{engine} takes one input file: put a task that joins the inputs "
                               "before it").format(engine=label))
        values = self.full_values(context.values)
        folder, python = self.engine.locate(tr)
        scratch = scratch_folder(context, self.id)
        video = scratch / self.video_name(values)
        state: dict = {"logged": 0.0, "rate": Rate(), "total": None}
        context.progress(stage=tr("Starting"))
        self.prepare(context, values, folder, state)
        convert = check_output(context, scratch, values.get("codec") == "ffv1", values["audio"],
                               tr, values["audio_fallback"])
        args = self.command(values, str(context.input), video, python, folder)
        env = engine_env(context, scratch if self.temp_in_task_folder else None,
                         self.environment(folder))
        progress = JsonProgress(context, label, tr) if self.json_progress else None

        def on_line(_stream: str, line: str) -> None:
            if progress is not None and progress.read(line):
                return
            if self.read_line(line, context, state):
                now = time.monotonic()
                if now - state["logged"] < LOG_EVERY:
                    return
                state["logged"] = now
            context.log(line)

        try:
            run_engine(args, context, on_line, folder, env, label, tr,
                       cancel_text="cancel" if progress is not None else None)
        except (Canceled, TaskError):
            left = remove_files(progress.temporaries) if progress is not None else []
            if left:
                context.log("Could not remove: " + ", ".join(left))
            raise
        context.check_canceled()
        add_audio(context, video, values["audio"], tr, convert, self.stops_early(values))


LOG_EVERY = 10.0   # seconds between logged progress lines
