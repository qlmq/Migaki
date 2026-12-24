"""The encoding presets every task type that encodes shares: the engines' and the FFmpeg task
(data/encode_presets.json).

The app holds the presets and the encoders' tuning; an engine without options encodes as its
original did (2026-12-21). So a preset is a whole encoder setting, always written out (no
"default"), the tuning in ``parameters``, and all of it is passed to the engine.

A task type shows the presets through ``encoding.EncodePresetView``: the preset as the task's
values, None when its encoder cannot do it (the list shows it greyed out). No Qt here:
FlashVSR+'s Python loads it too (check_options.py).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from pathlib import Path

from studio.data_files import read_json, set_aside, write_json
from studio.paths import data_dir

VERSION = 1
KEY = "encode_preset"             # the task's values: the name of the preset they come from
AUTO = "auto"                     # the file type the task chooses by itself
CONTAINERS = (AUTO, ".mkv", ".mp4")


@dataclass(frozen=True)
class EncodePreset:
    codec: str                    # ffmpeg's encoder name
    preset: str                   # "": the codec has none (ffv1)
    quality: float | None         # CQ (nvenc) or CRF; None: lossless
    pixel_format: str
    tune: str = ""                # "": the codec has none
    threads: int | None = None    # None: not a setting of the codec's
    parameters: str = ""          # the encoder's tuning, in its own form
    container: str = AUTO
    audio_fallback: str = "stop"  # for audio the container cannot hold as it is


# Tuning for live action (the engines build none in for x264 / x265):
# - aq-mode=3: auto-variance AQ biased to dark scenes (less banding in shadows)
# - psy-rd / psy-rdoq: keep grain and fine texture instead of smoothing it away
# - sao=0, deblock=-1,-1: no SAO and weaker deblocking, both blur the detail super-resolution
#   makes (x264's film tune already lowers the deblocking)
# - bframes=8: better rate allocation for camera footage
X265 = "aq-mode=3:aq-strength=0.8:psy-rd=2.0:psy-rdoq=1.0:sao=0:deblock=-1,-1:bframes=8"
X264 = "aq-mode=3:bframes=8"
# lp=5: the same output as SVT-AV1's own choice with 32 threads, 12 GiB instead of 20 at 4K.
SVTAV1 = "enable-variance-boost=1:lp=5"
# Constant quality (VBR without a target), a full second pass, AQ, lookahead (each frame of it
# costs GPU memory) and B-frames.
NVENC = ("-rc vbr -b:v 0 -multipass fullres -spatial-aq 1 -temporal-aq 1 -aq-strength 8 "
         "-rc-lookahead 20 -b_ref_mode middle -bf 4")
# Without a ceiling hevc_nvenc keeps a 4K encode near 21 Mbps, whatever the quality.
HEVC_NVENC = f"{NVENC} -maxrate 80M -bufsize 160M"

# One per codec, for high quality: AV1, HEVC, H.264, FFV1; NVENC first within each. They are
# each codec's defaults on the encoding page too (``encoding.codec_parameters``).
BUILT_IN = {
    "AV1 NVENC": EncodePreset("av1_nvenc", "p7", 20.0, "yuv420p10le", "uhq", None, NVENC),
    "AV1 SVT": EncodePreset("libsvtav1", "2", 16.0, "yuv420p10le", "vq", None, SVTAV1),
    "HEVC NVENC": EncodePreset("hevc_nvenc", "p7", 16.0, "yuv420p10le", "uhq", None, HEVC_NVENC),
    "HEVC x265": EncodePreset("libx265", "slow", 16.0, "yuv420p10le", "none", 32, X265),
    "H.264 NVENC": EncodePreset("h264_nvenc", "p7", 16.0, "yuv420p", "hq", None, NVENC),
    "H.264 x264": EncodePreset("libx264", "slow", 16.0, "yuv420p", "film", 32, X264),
    "FFV1": EncodePreset("ffv1", "", None, "yuv420p10le", "", 0),
}
BY_CODEC = {preset.codec: preset for preset in BUILT_IN.values()}


def _parse(data) -> EncodePreset:
    """From the file; ValueError with what is wrong."""
    if not isinstance(data, dict):
        raise ValueError("not a table")
    unknown = set(data) - set(EncodePreset.__dataclass_fields__)
    if unknown:
        raise ValueError(f"unknown settings {sorted(unknown)}")
    try:
        preset = EncodePreset(**data)
    except TypeError as error:
        raise ValueError(str(error)) from None
    for name in ("codec", "preset", "pixel_format", "tune", "parameters", "audio_fallback"):
        if not isinstance(getattr(preset, name), str):
            raise ValueError(f"{name} must be text")
    if not preset.codec or not preset.pixel_format:
        raise ValueError("codec and pixel_format must be set")
    if preset.container not in CONTAINERS:
        raise ValueError(f"container must be one of {', '.join(CONTAINERS)}")
    if preset.quality is not None and (isinstance(preset.quality, bool)
                                       or not isinstance(preset.quality, (int, float))):
        raise ValueError("quality must be a number")
    if preset.threads is not None and (isinstance(preset.threads, bool)
                                       or not isinstance(preset.threads, int)):
        raise ValueError("threads must be a whole number")
    return preset


class EncodePresets:
    """The built-in presets and the user's."""

    def __init__(self, path: Path):
        self.path = path
        self.builtin = BUILT_IN
        self.user: dict[str, EncodePreset] = self._load()

    def _load(self) -> dict[str, EncodePreset]:
        data = read_json(self.path, None)
        if data is None:
            return {}
        if not isinstance(data, dict) or data.get("version") != VERSION \
                or not isinstance(data.get("presets"), dict):
            set_aside(self.path, f"not a version {VERSION} encoding presets file")
            return {}
        found = {}
        for name, item in data["presets"].items():
            try:
                found[name] = _parse(item)
            except ValueError as error:
                set_aside(self.path, f"preset {name!r}: {error}")
                return {}
        return found

    def names(self) -> list[str]:
        """Built-ins first (in their order), then the user's by name."""
        return list(self.builtin) + sorted((n for n in self.user if n not in self.builtin),
                                           key=str.lower)

    def get(self, name: str) -> EncodePreset | None:
        return self.builtin.get(name) or self.user.get(name)

    def put(self, name: str, codec: str, settings: dict) -> None:
        """Save a user's preset. What ``settings`` leaves out (the task has no such setting)
        stays as the preset of this name has it, or as the codec's built-in one when the
        codec changes."""
        if name in self.builtin:
            raise ValueError(f"{name!r} is a built-in preset")
        base = self.user.get(name)
        if base is None or base.codec != codec:
            base = BY_CODEC[codec]
        self.user[name] = replace(base, **settings)
        self._save()

    def remove(self, name: str) -> None:
        if self.user.pop(name, None) is not None:
            self._save()

    def _save(self) -> None:
        write_json(self.path, {"version": VERSION, "presets": {
            name: asdict(preset) for name, preset in self.user.items()}})


_shared: dict[Path, EncodePresets] = {}


def shared() -> EncodePresets:
    """The app's one list (so that what one task's page saves is on every other's)."""
    path = data_dir() / "encode_presets.json"
    if path not in _shared:
        _shared[path] = EncodePresets(path)
    return _shared[path]
