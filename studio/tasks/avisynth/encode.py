"""The encode task (ID ``ffmpeg``): encodes its input with ffmpeg. The video's settings are
the ones the upscalers have (``taskkit.encoding``) with the app's shared encoding presets;
the audio's come from its own presets (``data/tasks/avisynth/presets.json``).

The input is an AviSynth script (the AviSynth task's output: ffmpeg reads it
with ``-f avisynth``, picture and sound) or any video file (its video and all
its audio tracks). From a script it also takes the ``# @chapters:`` line the
AviSynth task writes and the template's ``# @ffmpeg-input:`` / ``# @ffmpeg:``
options.

What only this task has, so no preset holds it: each codec's "Pixel format as the input" (on
for FFV1: a file between two tasks should lose nothing), and as codecs a copy of the video
stream and one's own ffmpeg options with any file type.

The values hold the presets' settings, not only their names (as the
super-resolution task does): a job keeps its own, and the page marks those that
differ from the preset with ●. An empty ``audio_preset`` is no audio.
"""

from __future__ import annotations

import time
from dataclasses import asdict
from pathlib import Path

from studio import tools
from studio.taskkit import encode_presets, encoding, engine, params
from studio.taskkit.base import Canceled, RunContext, TaskError, TaskType
from studio.taskkit.encode_presets import KEY

from .bridge import FFMPEG, cancel_bridge, task_callbacks
from .core import avs, chapters, expr
from .core.encoder import (
    Prepared, ScriptInfo, Source, analyze_audio, encode_command, is_audio_copy, is_video_copy,
    probe_input, probe_script, read_script,
)
from .core.errors import Canceled as AvsCanceled
from .core.errors import JobError
from .core.presets import NORMALIZE_MODES, NORMALIZE_NONE, AudioPreset, PresetStore
from .core.proc import FfmpegErrors, command_line, run, split_args
from .core.settings import Settings

WORK_NAME = "ffmpeg"     # the task's folder inside the job's working folder
AUDIO_TYPES = {"audio_preset": str, "audio_args": str, "normalize": str,
               "peak_db": float, "lufs": float, "true_peak": float}
COPY, CUSTOM = "copy", "custom"          # this task's own "codecs"
NEW_ENCODING = "FFV1"                    # a new task's preset, until one is chosen


# -- the video's settings --------------------------------------------------------------

def _video_items() -> list[dict]:
    """The shared settings (``encoding.codec_parameters``) with this task's own ones."""
    items = []
    for item in encoding.codec_parameters():
        name = item["name"]
        if name == "codec":
            item = {**item, "default": "ffv1", "choices": [
                *item["choices"], {"value": COPY, "label": "Copy the video (no encoding)"},
                {"value": CUSTOM, "label": "Own ffmpeg options"}]}
        elif name.endswith("_format"):
            codec = name.removesuffix("_format")
            as_input = f"{codec}_as_input"
            items.append({
                "name": as_input, "type": "bool", "group": encoding.GROUP,
                "label": "Pixel format as the input", "default": codec == "ffv1",
                "enabled_if": {"codec": codec},
                "description": "Keep the input's pixel format (what the encoder does not take "
                               "becomes the nearest one it does). Not part of the presets"})
            item = {**item, "enabled_if": {"codec": codec, as_input: False},
                    "description": "What the video is converted to; 10-bit (10le) reduces banding"}
        elif name == "container":
            # (with the codec: the audio has a part of its own below)
            item = {**item, "group": encoding.GROUP,
                    "enabled_if": {"codec": [*encoding.CODECS, COPY]},
                    "description": "The output file's. Automatic: .mp4 (with ffv1 it needs ffmpeg "
                                   "8.0 or newer), .mkv for a copy. .mkv holds more audio formats, "
                                   "but rounds the times to 1/1000 s: a frame rate like 59.94 is "
                                   "not exact"}
        items.append(item)
    return items + [
        {"name": "custom_args", "type": "text", "group": encoding.GROUP,
         "label": "ffmpeg options", "default": "", "enabled_if": {"codec": CUSTOM},
         "placeholder": "e.g. -c:v prores_ks -profile:v 3",
         "description": "ffmpeg's video options. {width} and {height} are the input's size, e.g. "
                        "-vf scale={width*2}:-2"},
        {"name": "custom_ext", "type": "text", "group": encoding.GROUP,
         "label": "File type", "default": "mkv", "enabled_if": {"codec": CUSTOM},
         "placeholder": "e.g. mov",
         "description": "The output file's extension (the container)"}]


PARAMETERS = params.parse_parameters(_video_items())
BY_NAME = {p.name: p for p in PARAMETERS}


def video_options(values: dict, info: ScriptInfo) -> list[str]:
    """ffmpeg's options for the video; JobError: they cannot be made."""
    codec = values["codec"]
    if codec == COPY:
        return ["-c:v", "copy"]
    if codec == CUSTOM:
        return split_args(expr.expand(values["custom_args"], {
            "ch": info.channels or 2, "sr": info.sample_rate or 48000,
            "width": info.width, "height": info.height}))
    pixel_format = None
    if not values[f"{codec}_as_input"]:
        pixel_format = values[f"{codec}_format"]
        if info.width % 2 or info.height % 2:        # only 4:4:4 holds every pixel
            pixel_format = encoding.full_chroma(codec, pixel_format) or pixel_format
    try:
        return encoding.ffmpeg_args(values, pixel_format)
    except ValueError as error:
        raise JobError(str(error)) from None


# -- values <-> presets ----------------------------------------------------------------

def audio_values(preset: AudioPreset | None, keep: dict | None = None) -> dict:
    """The values of an audio preset; None = no audio (the settings stay as ``keep``'s)."""
    if preset is None:
        base = AudioPreset("")
        values = {"audio_args": base.args, "normalize": base.normalize, "peak_db": base.peak_db,
                  "lufs": base.lufs, "true_peak": base.true_peak}
        values |= {k: v for k, v in (keep or {}).items() if k in AUDIO_TYPES}
        return values | {"audio_preset": ""}
    return {"audio_preset": preset.name, "audio_args": preset.args,
            "normalize": preset.normalize, "peak_db": float(preset.peak_db),
            "lufs": float(preset.lufs), "true_peak": float(preset.true_peak)}


def audio_of(values: dict) -> AudioPreset | None:
    if not values.get("audio_preset"):
        return None
    return AudioPreset(values["audio_preset"], values["audio_args"], values["normalize"],
                       values["peak_db"], values["lufs"], values["true_peak"])


def audio_differs(values: dict, store: PresetStore) -> set[str]:
    """The keys whose value is not the named audio preset's (a preset not found: none)."""
    name = values.get("audio_preset")
    preset = store.find_audio(name) if name else None
    if preset is None:
        return set()
    return {k for k, v in audio_values(preset).items() if values.get(k) != v}


class EncodeTask(TaskType):
    label = "FFmpeg"
    category = "Video processing"
    description = ("Encodes the video with ffmpeg, with the encoding presets the upscalers have "
                   "too, and the audio (an AviSynth script: its picture and sound)")
    required_tools = (
        FFMPEG,
        "ffprobe",
    )

    def __init__(self, type_id, folder, tr):
        super().__init__(type_id, folder, tr)
        self.encodings = encoding.EncodePresetView(encode_presets.shared(), audio_fallback=False)

    # -- values -----------------------------------------------------------------
    def video_values(self, name: str) -> dict:
        """All of the video's settings, from this encoding preset."""
        return {**params.defaults(PARAMETERS), **(self.encodings.values(name) or {}), KEY: name}

    def full_values(self, values: dict) -> dict:
        return {**params.defaults(PARAMETERS), KEY: "", **values}

    def default_values(self) -> dict:
        """New tasks: the presets chosen last (as AvsBatch's new jobs)."""
        settings = Settings.load()
        name = settings.default_video
        if self.encodings.values(name) is None:
            name = NEW_ENCODING
        store = PresetStore.current()
        if settings.default_audio is None:
            audio = store.audio()[0]
        else:
            audio = store.find_audio(settings.default_audio) if settings.default_audio else None
        return self.video_values(name) | audio_values(audio)

    def upgrade_values(self, values: dict) -> dict:
        """Before the shared encoding presets (2026-12-23) the video's settings were ffmpeg's
        options as text and the file's extension: the same as today's FFV1, as a copy, or as
        one's own options. .mkv was the file type unless another was chosen: today's automatic
        one. (With a bit depth chosen: not read.)"""
        if "video_args" not in values or values.get("bit_depth"):
            return values
        args, ext = str(values["video_args"]).strip(), str(values.get("ext")).strip(". ")
        new = self.video_values("")
        if ext in ("mkv", "mp4") and args in (f"-c:v ffv1 {encoding.FFV1_OPTIONS} -threads 0",
                                              "-c:v copy"):
            new |= self.video_values("FFV1") if "ffv1" in args else {"codec": COPY}
            new["container"] = encode_presets.AUTO if ext == "mkv" else ".mp4"
        else:
            new |= {"codec": CUSTOM, "custom_args": args, "custom_ext": ext}
        return new | {k: v for k, v in values.items()
                      if k not in ("video_preset", "video_args", "ext", "bit_depth")}

    def saved_problems(self, values: dict) -> list[str]:
        found = params.saved_problems(
            PARAMETERS, {k: v for k, v in values.items() if k not in AUDIO_TYPES}, (KEY,))
        for key, kind in AUDIO_TYPES.items():
            value = values.get(key)
            if key not in values:
                found.append(f"{key}: missing")
            elif isinstance(value, bool) or not isinstance(
                    value, (int, float) if kind is float else kind):
                found.append(f"{key}: not {kind.__name__}")
        return found

    def problems(self, values: dict) -> list[str]:
        values = self.full_values(values)
        found = params.problems(PARAMETERS, values, self.tr)
        if values["codec"] == CUSTOM:
            if not values["custom_ext"].strip(". "):
                found.append(self.tr("Choose the file type (the file extension)"))
            if not values["custom_args"].strip():
                found.append(self.tr("Write the ffmpeg options for the video, or choose a codec"))
        audio = audio_of(values)
        if audio is not None:
            if audio.normalize not in NORMALIZE_MODES:
                found.append(self.tr("Unknown normalization: {mode}").format(mode=audio.normalize))
            elif is_audio_copy(audio) and audio.normalize != NORMALIZE_NONE:
                found.append(self.tr("Copying the audio stream cannot normalize it: set "
                                     "normalization to None"))
        return found

    def video_name(self, values: dict) -> str:
        """For the summary: the encoding preset (* when changed from it), else the codec."""
        codec, name = values["codec"], values[KEY]
        if codec == COPY:
            return self.tr("copy")
        if codec == CUSTOM:
            return self.tr("own options")
        if self.encodings.values(name) is None:
            return codec
        as_input = f"{codec}_as_input"
        same = self.encodings.matches(name, values) \
            and values[as_input] == BY_NAME[as_input].default
        return name + ("" if same else "*")

    def summary(self, values: dict) -> str:
        values = self.full_values(values)
        audio = values["audio_preset"] + (
            "*" if audio_differs(values, PresetStore.current()) else "") \
            if values.get("audio_preset") else self.tr("no audio")
        return f"{self.video_name(values)} · {audio}"

    def fingerprint(self, values: dict) -> str:
        """The settings that count: those of the chosen codec, without the presets' names."""
        values = self.full_values(values)
        audio = audio_of(values)
        return super().fingerprint({
            "video": {p.name: values[p.name] for p in PARAMETERS if params.applies(p, values)},
            "audio": None if audio is None else
            {k: v for k, v in audio_values(audio).items() if k != "audio_preset"}})

    def output_extension(self, values: dict, input_suffix: str) -> str:
        values = self.full_values(values)
        if values["codec"] == CUSTOM:
            return "." + values["custom_ext"].strip(". ")
        if values["codec"] == COPY and values["container"] == encode_presets.AUTO:
            return ".mkv"
        return encoding.output_extension(values)

    def create_editor(self, parent):
        from .encode_editor import EncodeEditor

        return EncodeEditor(self, parent)

    # -- running ------------------------------------------------------------------
    def run(self, context: RunContext) -> None:
        settings = Settings.load()
        values = self.full_values(context.values)
        audio = audio_of(values)
        work = context.work_dir / WORK_NAME
        work.mkdir(parents=True, exist_ok=True)
        with cancel_bridge(context) as token:
            callbacks = task_callbacks(context, self.tr)
            log = callbacks.log
            try:
                path = Path(context.inputs[0])
                script = path.suffix.lower() == ".avs"
                callbacks.stage("Opening input")
                if script:
                    template = avs.Template.parse(path.stem, read_script(path))
                    info = probe_script(settings, path, token)
                    if values["codec"] == COPY or values["codec"] == CUSTOM \
                            and is_video_copy(values["custom_args"]):
                        raise JobError("A copy of the video stream was asked for, which an "
                                       "AviSynth script does not have: choose a codec.")
                else:
                    template = avs.Template.parse(path.stem, "")
                    info = probe_input(settings, path, token)
                source = Source(path, script, info, split_args(template.ffmpeg_input))
                log("info", f"Input: {info.describe()}")
                log("info", f"Video: {values[KEY] or values['codec']} / audio: "
                            f"{audio.name if audio else '(none)'}")
                if audio and not info.has_audio:
                    log("warn", "There is no audio: encoding video only.")
                    audio = None
                prepared = Prepared(template, video_options(values, info), audio, work)
                if values["codec"] != CUSTOM:
                    self._check_output(context, work, values["codec"] == "ffv1",
                                       not script and audio is not None and is_audio_copy(audio))
                gains: list[float | None] = [None] * len(info.tracks)
                if audio:
                    gains = [analyze_audio(audio, source, track, settings, token, callbacks,
                                           script_dir=work) for track in info.tracks]
                chapter_file = self._chapters(template, info, context.output.suffix, work, log)
                args = encode_command(settings, prepared, source, gains, context.output,
                                      chapter_file)
                log("info", "Encode: " + command_line(args))
                self._encode(args, info.frames, token, callbacks)
            except AvsCanceled:
                raise Canceled() from None
            except JobError as error:
                if context.canceled.is_set():
                    raise Canceled() from None
                raise TaskError(str(error)) from None

    def _check_output(self, context: RunContext, work: Path, ffv1: bool, copied: bool) -> None:
        """TaskError, with what to do, when the output's file type cannot hold the video or the
        audio ``copied`` from the input (ffmpeg itself only ends with a code)."""
        kind, reason = engine.container_problem(
            tools.resolve(FFMPEG.name, FFMPEG), context,
            work / f"check{context.output.suffix}", ffv1, copied)
        if kind == "video":
            raise engine.ffv1_error(self.tr, reason)
        if kind == "audio":
            raise TaskError(self.tr(
                "The input's audio cannot be copied into {type}: {reason}. Choose another file "
                "type, or an audio preset that encodes it").format(
                    type=context.output.suffix, reason=reason))

    @staticmethod
    def _chapters(template: avs.Template, info, suffix: str, work: Path, log) -> Path | None:
        """The chapters the AviSynth task wrote in its script (# @chapters:), as an
        ffmetadata file for the encode."""
        text = template.directives.get("chapters", "").strip()
        if not text:
            return None
        try:
            times = [float(part) for part in text.replace(",", " ").split()]
        except ValueError:
            log("warn", f"Chapters not understood: {text}")
            return None
        if suffix.lower().lstrip(".") not in chapters.CHAPTER_EXTENSIONS:
            log("warn", f"No chapters: {suffix} files do not hold them.")
            return None
        path = work / chapters.METADATA_NAME
        path.write_text(chapters.ffmetadata(times, info.duration or 0.0), "utf-8")
        log("info", f"Chapters: {len(times)}")
        return path

    @staticmethod
    def _encode(args: list[str], frames: int, token, callbacks) -> None:
        callbacks.stage("Encoding the video")
        state = {"frame": 0, "fps": 0.0}
        errors = FfmpegErrors()

        def on_progress(line: str) -> None:
            key, _, value = line.partition("=")
            value = value.strip()
            if key == "frame" and value.isdigit():
                state["more"] = int(value) > state["frame"]
                state["frame"] = int(value)
            elif key == "fps":
                try:
                    state["fps"] = float(value)
                except ValueError:
                    pass
            elif key == "progress":
                if value == "continue" and state.get("more"):
                    errors.went_on()
                callbacks.progress(state["frame"], frames, state["fps"])

        def on_stderr(line: str) -> None:
            if line.strip():
                callbacks.log("tool", errors.read(line))

        started = time.monotonic()
        code = run(args, token, on_progress, on_stderr)
        if code != 0:
            reason = errors.reason()
            raise JobError(f"ffmpeg exited with code {code}" + (f": {reason}" if reason else ""))
        callbacks.log("ok", f"Encoded in {time.monotonic() - started:.0f} s")


assert {f for f in asdict(AudioPreset("")) if f not in ("name", "args", "builtin")} \
    <= set(AUDIO_TYPES)
