"""The output's encoding settings: one page for every task type with its own encoder.

``CODECS`` is what the engines' encoders accept (FlashVSR+, RelayVSR and ReCaVSR have the same
options; their check scripts compare it with them), less ``NOT_OFFERED_TUNES``. ``codec_parameters`` gives a task its
settings: the codec, then each codec's own ones (only the chosen codec's are shown), at first
as in the codec's built-in preset, and the output's file type (``container``: the task's, not
passed to the engine). ``codec_args`` makes the options from the values and
``EncodePresetView`` the settings from the app's shared encoding presets. ``ffmpeg_args`` is
``codec_args`` for ffmpeg itself (the FFmpeg task). No Qt here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .encode_presets import AUTO, BY_CODEC, EncodePreset, EncodePresets

GROUP = "Encoding"        # the settings' headings on the encoding page
OUTPUT_GROUP = "File type and audio"
X26X_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow",
                "slower", "veryslow", "placebo")
NVENC_PRESETS = ("p1", "p2", "p3", "p4", "p5", "p6", "p7")
SVTAV1_PRESETS = tuple(str(level) for level in range(14))      # 0 is the slowest
LABELS = {
    "hevc_nvenc": "hevc_nvenc (HEVC, GPU)", "libx265": "libx265 (HEVC, CPU)",
    "h264_nvenc": "h264_nvenc (H.264, GPU)", "libx264": "libx264 (H.264, CPU)",
    "av1_nvenc": "av1_nvenc (AV1, GPU, RTX 40 or newer)", "libsvtav1": "libsvtav1 (AV1, CPU)",
    "ffv1": "ffv1 (lossless)",
}
KEY_VALUE = "The encoder's tuning, as key=value:key=value"
OPTIONS = "The encoder's tuning, as ffmpeg options: -name value -name value"
# The option of each encoder's parameters, and an example.
PARAMETERS = {
    "hevc_nvenc": ("--nvenc-options", "e.g. -bf 3 -rc-lookahead 48"),
    "h264_nvenc": ("--nvenc-options", "e.g. -bf 3 -rc-lookahead 48"),
    "av1_nvenc": ("--nvenc-options", "e.g. -bf 3 -rc-lookahead 48"),
    "libx265": ("--x265-params", "e.g. aq-mode=3:psy-rd=2.0"),
    "libx264": ("--x264-params", "e.g. aq-mode=2:psy-rd=1.0,0.15"),
    "libsvtav1": ("--svtav1-params", "e.g. film-grain=8:lp=4"),
}
# Built-in tuning an encoder refuses to open with, by (codec's end, setting, its value):
# NVENC's lossless has no AQ; x265's zerolatency has no B-frames, and its ultrafast looks
# ahead 5 frames, fewer than 8 B-frames in a row.
REFUSED = {("_nvenc", "tune", "lossless"): ("-spatial-aq", "-temporal-aq", "-aq-strength"),
           ("libx265", "tune", "zerolatency"): ("bframes",),
           ("libx265", "preset", "ultrafast"): ("bframes",)}


@dataclass(frozen=True)
class Codec:
    """What one --video-codec accepts (its defaults are its built-in preset's)."""

    formats: tuple[str, ...]
    presets: tuple[str, ...] = ()     # none: lossless, without a quality either
    tunes: tuple[str, ...] = ()
    max_quality: int = 51
    whole_quality: bool = False       # only whole numbers
    min_threads: int | None = None    # None: takes no number of threads; 0: automatic


X265_TUNES = ("none", "grain", "psnr", "ssim", "fastdecode", "zerolatency", "animation")
X264_TUNES = ("none", "film", "animation", "grain", "stillimage", "psnr", "ssim", "fastdecode",
              "zerolatency")
H264_NVENC_TUNES = ("none", "hq", "ll", "ull", "lossless")
NVENC_TUNES = ("none", "hq", "uhq", "ll", "ull", "lossless")
# Tunes the engines accept but the app does not offer: AV1 NVENC has no lossless mode on the
# RTX 40 series (the engines' trial encode fails before the run). The check scripts add them
# when they compare the tunes with the engines'.
NOT_OFFERED_TUNES = {"av1_nvenc": ("lossless",)}
# The virtual memory (GB) an encoder and its ffmpeg take for 4K, as measured with the built-in
# presets (see memory_needed); the others (NVENC, x265) about 5.
ENCODER_MEMORY = {"libsvtav1": 12.0, "libx264": 6.0, "ffv1": 1.0}
SVTAV1_TUNES = ("vq", "psnr", "ssim", "ms-ssim", "vmaf")
CODECS = {
    "hevc_nvenc": Codec(("yuv420p10le", "yuv420p"), NVENC_PRESETS, NVENC_TUNES),
    "libx265": Codec(("yuv420p10le", "yuv420p", "yuv422p10le", "yuv444p10le"),
                     X26X_PRESETS, X265_TUNES, min_threads=1),
    "h264_nvenc": Codec(("yuv420p", "yuv444p"), NVENC_PRESETS, H264_NVENC_TUNES),
    "libx264": Codec(("yuv420p", "yuv444p", "yuv420p10le", "yuv422p10le", "yuv444p10le"),
                     X26X_PRESETS, X264_TUNES, min_threads=0),
    "av1_nvenc": Codec(("yuv420p10le", "yuv420p"), NVENC_PRESETS,
                       tuple(t for t in NVENC_TUNES if t not in NOT_OFFERED_TUNES["av1_nvenc"]),
                       63),
    "libsvtav1": Codec(("yuv420p10le", "yuv420p"), SVTAV1_PRESETS, SVTAV1_TUNES, 63,
                       whole_quality=True),
    "ffv1": Codec(("yuv420p10le", "yuv420p", "yuv444p", "yuv422p10le", "yuv444p10le"),
                  min_threads=0),
}
CODEC_DESCRIPTION = ("The nvenc encoders run on the GPU, the libx264, libx265 and libsvtav1 ones "
                     "on the CPU; ffv1 is lossless. libsvtav1 is slow and reserves about 12 GiB "
                     "of memory (RAM and page file) at 4K, 3.5 GiB at 1080p")
CONTAINER = {
    "name": "container", "type": "choice", "group": OUTPUT_GROUP, "label": "File type",
    "default": AUTO, "choices": [{"value": AUTO, "label": "Automatic"},
                                 *({"value": v, "label": v} for v in (".mkv", ".mp4"))],
    "description": "The output file's. Automatic: .mp4 (with ffv1 it needs ffmpeg 8.0 or newer). "
                   ".mkv holds more audio formats, but rounds the times to 1/1000 s: a frame rate "
                   "like 59.94 is not exact"}

# Part of the shared presets; engine.py applies it for the engines that write no audio.
AUDIO_FALLBACK = {"name": "audio_fallback", "type": "choice", "group": OUTPUT_GROUP,
                  "label": "Audio that cannot be copied", "default": "stop",
                  "choices": [{"value": "stop", "label": "Stop before the run"},
                              {"value": "flac", "label": "FLAC (lossless)"},
                              {"value": "alac", "label": "ALAC (lossless)"},
                              {"value": "pcm", "label": "PCM (lossless)"},
                              {"value": "aac", "label": "AAC 320 kb/s"}],
                  "description": "What to do with audio the file type cannot hold as it is (DVD "
                                 "LPCM; TrueHD in .mp4). Checked before the engine starts; audio "
                                 "that can be copied always is"}

# The engines write the video only; the app copies the input's audio and chapters into the
# output (``engine.add_audio``) when this is on.
AUDIO = {"name": "audio", "type": "bool", "group": OUTPUT_GROUP, "label": "Audio and chapters",
         "default": True,
         "description": "Copy the input's audio tracks and chapters into the output (the engine "
                        "writes the video only)"}
AUDIO_ITEMS = (AUDIO, {**AUDIO_FALLBACK, "enabled_if": {"audio": True}})


def codec_parameters(codecs: dict[str, Codec] = CODECS,
                     description: str = CODEC_DESCRIPTION) -> list[dict]:
    """The settings (``taskkit.params`` items); each codec's defaults: its built-in preset."""
    items: list[dict] = [
        {"name": "codec", "type": "choice", "group": GROUP, "label": "Codec",
         "default": "libx264", "choices": [{"value": name, "label": LABELS[name]}
                                           for name in codecs], "description": description}]
    for name, codec in codecs.items():
        preset = BY_CODEC[name]
        nvenc = name.endswith("_nvenc")

        def add(setting: str, kind: str, label: str, default, description: str, **more) -> None:
            items.append({"name": f"{name}_{setting}", "type": kind, "group": GROUP,
                          "label": label, "default": default, "description": description,
                          "enabled_if": {"codec": name}, **more})
        if codec.presets:
            add("preset", "choice", "Encoder preset", preset.preset,
                "Slower presets make smaller files at the same quality (libsvtav1: 0 is the "
                "slowest)" if name == "libsvtav1" else
                "Slower presets make smaller files at the same quality",
                choices=list(codec.presets))
            add("quality", "int" if codec.whole_quality else "float",
                "Quality (CQ)" if nvenc else "Quality (CRF)",
                int(preset.quality) if codec.whole_quality else preset.quality,
                "Lower is better quality and a bigger file", min=0, max=codec.max_quality,
                **({} if codec.whole_quality else {"decimals": 1}))
        if codec.tunes:
            add("tune", "choice", "Tune", preset.tune,
                "What the encoder is tuned for. The parameters below win over it",
                choices=list(codec.tunes))
        add("format", "choice", "Pixel format", preset.pixel_format,
            "10-bit (10le) keeps the model's output finer than 8 bits and reduces banding",
            choices=list(codec.formats))
        if codec.min_threads is not None:
            add("threads", "int", "Threads", preset.threads,
                "The encoder's CPU threads" if codec.min_threads else
                "The encoder's CPU threads (0: automatic)", min=codec.min_threads, max=256)
        if name in PARAMETERS:
            add("params", "text", "Parameters", preset.parameters,
                OPTIONS if nvenc else KEY_VALUE, placeholder=PARAMETERS[name][1])
    items.append(CONTAINER)
    return items


def texts() -> set[str]:
    """The English texts of the page (translated with the app's: ``translation_check``)."""
    found = set()
    for item in (*codec_parameters(), AUDIO_FALLBACK, AUDIO):
        found.update((item["label"], item["description"], item["group"],
                      item.get("placeholder", "")))
        found.update(choice["label"] for choice in item.get("choices", ())
                     if isinstance(choice, dict) and not choice["label"].startswith("."))
    return found - {""}


def upgraded(values: dict) -> dict:
    """Values saved while the engines had the tuning built in (2026-12-21: ``<codec>_parameters``
    held only what was added to it): the same settings, the tuning written out."""
    old = {name: values.get(f"{name}_parameters") for name in PARAMETERS}
    if all(text is None for text in old.values()):
        return values
    new = {key: value for key, value in values.items() if not key.endswith("_parameters")}
    for name, text in old.items():
        new[f"{name}_params"] = joined(name, text or "")
    return new


def joined(codec: str, text: str) -> str:
    """The codec's built-in tuning with ``text`` added (what comes later wins)."""
    return (" " if codec.endswith("_nvenc") else ":").join(
        part for part in (BY_CODEC[codec].parameters, text.strip(" :")) if part)


def memory_needed(values: dict) -> float:
    """About the virtual memory (GB) ffmpeg or the engine's encoder takes for an output of
    ``values["height"]`` (16:9)."""
    return ENCODER_MEMORY.get(values.get("codec"), 5.0) * (values["height"] / 2160) ** 2


def output_extension(values: dict) -> str:
    if "container" not in values:       # a task type without these settings
        return ".mkv"
    if values["container"] != AUTO:
        return values["container"]
    return ".mp4"       # ffv1 too: .mkv's times, in 1/1000 s, make 59.94 fps 19001/317


class EncodePresetView:
    """The shared encoding presets as the values of ``codec_parameters`` (what
    ``params.ParameterEditor`` needs of a list of presets)."""

    # A codec's settings: the preset's field -> the end of the value's name.
    FIELDS = {"preset": "preset", "quality": "quality", "pixel_format": "format", "tune": "tune",
              "threads": "threads", "parameters": "params"}

    def __init__(self, store: EncodePresets, codecs: dict[str, Codec] = CODECS,
                 audio_fallback: bool = True):
        """``audio_fallback``: False for a type that encodes the audio by its own settings
        (a preset saved there keeps the one it has)."""
        self.store = store
        self.codecs = codecs
        self.audio_fallback = audio_fallback
        self.path = store.path
        self.builtin = store.builtin

    @property
    def user(self) -> dict:
        return self.store.user

    def names(self) -> list[str]:
        return self.store.names()

    @staticmethod
    def _usable(preset: EncodePreset, codec: Codec) -> bool:
        if codec.presets and (preset.preset not in codec.presets or preset.quality is None
                              or not 0 <= preset.quality <= codec.max_quality
                              or codec.whole_quality and preset.quality != int(preset.quality)):
            return False
        return preset.pixel_format in codec.formats \
            and (not codec.tunes or preset.tune in codec.tunes)

    def values(self, name: str) -> dict | None:
        """None: no such preset, or not one these encoders can do."""
        preset = self.store.get(name)
        codec = self.codecs.get(preset.codec) if preset is not None else None
        if codec is None or not self._usable(preset, codec):
            return None
        values = {"codec": preset.codec, "container": preset.container,
                  "format": preset.pixel_format}
        if self.audio_fallback:
            values["audio_fallback"] = preset.audio_fallback
        if codec.presets:
            values["preset"] = preset.preset
            values["quality"] = (int if codec.whole_quality else float)(preset.quality)
        if codec.tunes:
            values["tune"] = preset.tune
        if codec.min_threads is not None:
            values["threads"] = preset.threads
        if preset.codec in PARAMETERS:
            values["params"] = preset.parameters
        return {f"{preset.codec}_{key}" if key in self.FIELDS.values() else key: value
                for key, value in values.items()}

    def unusable(self) -> dict[str, str]:
        """The presets these encoders cannot do: name -> what it asks for."""
        return {name: f"{preset.codec}, {preset.pixel_format}" for name in self.names()
                if self.values(name) is None and (preset := self.store.get(name))}

    def matches(self, name: str, values: dict) -> bool:
        preset = self.values(name)
        return preset is not None and all(values.get(k) == v for k, v in preset.items())

    def can_save(self, values: dict) -> bool:
        """Whether the values are a shared preset's (not a codec only the type itself has)."""
        return values["codec"] in self.codecs

    def put(self, name: str, values: dict) -> None:
        codec = values["codec"]
        settings = {field: values[f"{codec}_{end}"] for field, end in self.FIELDS.items()
                    if f"{codec}_{end}" in values}
        settings["container"] = values["container"]
        if self.audio_fallback:
            settings["audio_fallback"] = values["audio_fallback"]
        self.store.put(name, codec, settings)

    def remove(self, name: str) -> None:
        self.store.remove(name)


def encoder_params(values: dict) -> str:
    """The chosen codec's parameters, without the built-in tuning its tune or preset cannot
    go with (the user's own stay: the encoder says what is wrong with them)."""
    name = values["codec"]
    text = values[f"{name}_params"].strip()
    for (end, setting, chosen), refused in REFUSED.items():
        if name.endswith(end) and values.get(f"{name}_{setting}") == chosen:
            nvenc = end == "_nvenc"
            own = _parts(BY_CODEC[name].parameters, nvenc)
            text = (" " if nvenc else ":").join(
                part for part in _parts(text, nvenc)
                if part not in own or re.split("[ =]", part)[0] not in refused)
    return text


def _parts(text: str, nvenc: bool) -> list[str]:
    """"-name value" pairs or "key=value"s."""
    if not nvenc:
        return [part for part in text.split(":") if part]
    words = text.split()
    return [" ".join(words[i:i + 2]) for i in range(0, len(words), 2)]


def codec_args(values: dict) -> list[str]:
    """The options, the same for every engine; all the chosen codec's are passed."""
    name = values["codec"]
    args = ["--video-codec", name, "--video-pix-fmt", values[f"{name}_format"]]
    if f"{name}_preset" in values:
        args += ["--video-preset", values[f"{name}_preset"],
                 "--video-quality", f"{values[f'{name}_quality']:g}"]
    if f"{name}_tune" in values:
        args += ["--video-tune", values[f"{name}_tune"]]
    if f"{name}_threads" in values:
        args += ["--video-threads", str(values[f"{name}_threads"])]
    if name in PARAMETERS and (text := encoder_params(values)):
        args.append(f"{PARAMETERS[name][0]}={text}")        # joined: it may start with a dash
    return args


# As the engines' encoders have them (their encoding.py): FFV1 version 3 with the range coder
# and the large context model, every frame a keyframe, 24 slices encoded in parallel, each with
# a CRC; SVT-AV1's tunes are numbers among its parameters; NVENC's 10-bit 4:2:0 is p010le.
FFV1_OPTIONS = "-level 3 -coder 1 -context 1 -g 1 -slices 24 -slicecrc 1"
SVTAV1_TUNE_IDS = {"vq": 0, "psnr": 1, "ssim": 2, "ms-ssim": 4, "vmaf": 5}
NVENC_10BIT = {"yuv420p10le": "p010le"}


def ffmpeg_args(values: dict, pixel_format: str | None) -> list[str]:
    """The chosen codec's settings as ffmpeg's own options: the same encoder settings as the
    engines make of ``codec_args`` (``check_engines.py --real`` compares them). Each is the
    video's (``:v``): the command can encode audio too. ``pixel_format``: what to convert
    the video to, or None (as the input). ValueError: parameters that are not options."""
    name = values["codec"]
    codec = CODECS[name]
    nvenc = name.endswith("_nvenc")
    options: list[tuple[str, str]] = [("c", name)]
    if name == "ffv1":
        options += _pairs(FFV1_OPTIONS)
    if codec.presets:
        options += [("preset", values[f"{name}_preset"]),
                    ("cq" if nvenc else "crf", f"{values[f'{name}_quality']:g}")]
    parameters = encoder_params(values).strip(" :") if name in PARAMETERS else ""
    if name == "libsvtav1":
        tune = SVTAV1_TUNE_IDS[values[f"{name}_tune"]]
        parameters = ":".join(filter(None, (f"tune={tune}", parameters)))
    elif codec.tunes and values[f"{name}_tune"] != "none":
        options.append(("tune", values[f"{name}_tune"]))
    if name == "libx265":
        parameters = ":".join(filter(None, (f"pools={values[f'{name}_threads']}", parameters)))
    elif codec.min_threads is not None:
        options.append(("threads", str(values[f"{name}_threads"])))
    if nvenc:                               # later ones win, as with the engines
        options += _pairs(parameters)
    elif parameters:
        options.append((PARAMETERS[name][0].removeprefix("--"), parameters))
    if pixel_format is not None:
        options.append(("pix_fmt", NVENC_10BIT.get(pixel_format, pixel_format) if nvenc
                        else pixel_format))
    if name in ("libx265", "hevc_nvenc") and output_extension(values) == ".mp4":
        options.append(("tag", "hvc1"))     # for Apple players
    return [part for option, value in options
            for part in (f"-{option}" if ":" in option else f"-{option}:v", value)]


def _pairs(text: str) -> list[tuple[str, str]]:
    """"-name value -name value" as pairs."""
    words = text.split()
    pairs = [(words[i], words[i + 1]) for i in range(0, len(words) - 1, 2)]
    if len(words) % 2 or not all(len(name) > 1 and name[0] == "-" for name, _ in pairs):
        raise ValueError(f"The encoder's parameters must be pairs of -name value: {text}")
    return [(name[1:], value) for name, value in pairs]


def video_name(values: dict) -> str:
    """The file the engine writes, of the output's file type (``engine.add_audio`` adds the
    audio; ffv1 into .mp4 too, since 2026-12-22 for RelayVSR and ReCaVSR)."""
    return "engine" + output_extension(values)


def full_chroma(codec: str, pixel_format: str) -> str | None:
    """The 4:4:4 format to use instead of ``pixel_format`` for a frame with an odd side
    (4:2:0 and 4:2:2 cannot hold one): the same depth, else 10-bit; None: the codec has
    none."""
    formats = CODECS[codec].formats
    wanted = "yuv444p10le" if "10" in pixel_format else "yuv444p"
    return next((f for f in (wanted, "yuv444p10le") if f in formats), None)
