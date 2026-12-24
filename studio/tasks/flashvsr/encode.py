"""FlashVSR+'s encoding settings: the page every upscaler shares (``taskkit.encoding``), with
the audio's (the app adds it: FlashVSR+ runs with --no-audio). All of them are passed, so the
output does not depend on the engine's defaults. No Qt here: check_options.py loads it with
FlashVSR+'s Python.
"""

from __future__ import annotations

from studio.taskkit import encoding
from studio.taskkit.encode_presets import KEY

# FlashVSR+'s p010le is left out: it is yuv420p10le in another layout.
SAME_FORMAT = {"p010le": "yuv420p10le"}
CODECS = encoding.CODECS
# Formats FlashVSR+ takes that the app does not offer: 10-bit H.264 NVENC only the RTX 50
# series encodes (an RTX 40 fails FlashVSR+'s trial encode), as AV1 NVENC's lossless tune
# (encoding.NOT_OFFERED_TUNES). check_options.py adds them when it compares.
NOT_OFFERED_FORMATS = {"h264_nvenc": ("yuv420p10le",)}
ITEMS = [*encoding.codec_parameters(CODECS), *encoding.AUDIO_ITEMS]
DEFAULTS = {item["name"]: item["default"] for item in ITEMS}


def to_args(values: dict) -> list[str]:
    """The encoding options (the audio is the app's: no --audio-fallback)."""
    return encoding.codec_args(values)


def upgraded(values: dict) -> dict:
    """The task's values as saved before the shared page (2026-12-21: ``video_codec`` ...,
    None = the codec's default) in today's form, meaning the same."""
    if "video_codec" not in values:
        return encoding.upgraded(values)
    old = {key: values.get(key) for key in (
        "video_codec", "video_preset", "video_quality", "video_tune", "video_pix_fmt",
        "video_threads", "nvenc_options", "x265_params", "x264_params", "svtav1_params")}
    kept = {key: value for key, value in values.items() if key not in old}
    codec = old["video_codec"] if old["video_codec"] in CODECS else "hevc_nvenc"
    new = {**DEFAULTS, "codec": codec}
    for name, (flag, _example) in encoding.PARAMETERS.items():
        new[f"{name}_params"] = encoding.joined(name, old[flag[2:].replace("-", "_")] or "")
    for end, value in (("preset", old["video_preset"]), ("quality", old["video_quality"]),
                       ("tune", old["video_tune"]), ("threads", old["video_threads"]),
                       ("format", SAME_FORMAT.get(old["video_pix_fmt"], old["video_pix_fmt"]))):
        if value is not None and f"{codec}_{end}" in DEFAULTS:
            new[f"{codec}_{end}"] = int(value) if end == "quality" \
                and CODECS[codec].whole_quality else value
    return {**new, KEY: "", **kept}
