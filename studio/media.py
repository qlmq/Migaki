"""Facts about media files read with ffprobe (no Qt)."""

from __future__ import annotations

import json
import math
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from studio import tools
from studio.taskkit.process import hidden_console


# Files a folder contributes (its direct children only): AvsBatch's list.
VIDEO_EXTENSIONS = frozenset(
    ".vob .mpg .mpeg .m2v .m2p .vro .mod .ts .m2ts .mts .tp .mkv .mp4 .m4v .mov .avi .wmv "
    ".asf .webm .flv .3gp .ogv .dv .y4m".split())


def natural_key(path: Path) -> list:
    """Sort key: file2 before file10, case ignored."""
    return [int(part) if part.isdigit() else part.casefold()
            for part in re.split(r"(\d+)", path.name)]


def folder_videos(folder: Path) -> list[Path]:
    """The video files directly in a folder, in natural order."""
    try:
        files = [p for p in folder.iterdir()
                 if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS]
    except OSError:
        return []
    return sorted(files, key=natural_key)


@dataclass
class VideoFacts:
    width: int
    height: int
    frames: int | None     # as probe_frames
    start: float           # the first video stream's start time (s)
    file_start: float      # the file's (the earliest of its streams)
    pixel_aspect: Fraction = Fraction(1)   # a pixel's width / height (1 when not tagged)
    seconds: float | None = None           # the video stream's duration (or the file's)


def size_for_height(facts: VideoFacts, height: int) -> tuple[int, int]:
    """(width, height) of an output ``height`` rows high with the input's display aspect
    ratio in square pixels, the width rounded half up to an even number (at least 2): the
    ``--height`` of ReCaVSR and SwiftVR."""
    width = Fraction(height * facts.width, facts.height) * facts.pixel_aspect
    return max(2, 2 * math.floor(width / 2 + Fraction(1, 2))), height


@dataclass
class AudioTrack:
    codec: str
    wide: bool             # samples of more than 16 bits


def _ffprobe(path: str, select: str, entries: str) -> dict | None:
    """ffprobe's JSON for ``entries`` of the streams ``select`` picks; None if it cannot
    tell (no ffprobe, not a media file)."""
    ffprobe = tools.resolve("ffprobe")
    if not ffprobe:
        return None
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", select, "-show_entries", entries,
             "-of", "json", path],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=60, **hidden_console())
        data = json.loads(result.stdout.decode("utf-8", errors="replace") or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _length(stream: dict, file: dict) -> tuple[int | None, float | None]:
    """(frames, seconds) of a video stream: the container's count, else duration x frame
    rate (an estimate)."""
    try:
        seconds = float(stream.get("duration") or file.get("duration") or 0) or None
    except ValueError:
        seconds = None
    try:
        frames = int(stream.get("nb_frames") or 0)
    except ValueError:
        frames = 0
    if frames > 0:
        return frames, seconds
    try:
        rate = Fraction(stream.get("avg_frame_rate") or "0")
    except (ValueError, ZeroDivisionError):
        return None, seconds
    return (round(seconds * rate) if rate and seconds else None), seconds


VIDEO_LENGTH = "stream=nb_frames,avg_frame_rate,duration:format=duration"


def audio_tracks(path: str) -> list[AudioTrack]:
    """The file's audio streams in order ([] if ffprobe cannot tell)."""
    data = _ffprobe(path, "a", "stream=codec_name,sample_fmt,bits_per_raw_sample,bits_per_sample")
    found = []
    for stream in (data or {}).get("streams") or []:
        bits = next((int(stream[key]) for key in ("bits_per_raw_sample", "bits_per_sample")
                     if str(stream.get(key, "")).isdigit() and int(stream[key]) > 0), 0)
        narrow = bits <= 16 if bits else str(stream.get("sample_fmt", ""))[:3] in ("u8", "u8p", "s16")
        found.append(AudioTrack(stream.get("codec_name") or "?", not narrow))
    return found


def probe_video(path: str) -> VideoFacts | None:
    """The first video stream's picture size, pixel shape, length and start times; None if
    ffprobe cannot tell. One ffprobe run."""
    data = _ffprobe(path, "v:0", "stream=width,height,sample_aspect_ratio,start_time,nb_frames,"
                                 "avg_frame_rate,duration:format=start_time,duration")
    if data is None:
        return None
    stream = (data.get("streams") or [{}])[0]
    file = data.get("format") or {}
    try:
        start = float(stream.get("start_time") or 0)
        file_start = float(file.get("start_time") or start)
        width, height = int(stream["width"]), int(stream["height"])
    except (ValueError, KeyError, TypeError):
        return None
    try:
        aspect = Fraction((stream.get("sample_aspect_ratio") or "").replace(":", "/")) or Fraction(1)
    except (ValueError, ZeroDivisionError):      # not tagged: "N/A" or "0:1"
        aspect = Fraction(1)
    frames, seconds = _length(stream, file)
    return VideoFacts(width, height, frames, start, min(start, file_start), aspect, seconds)


def probe_frames(path: str) -> int | None:
    """The first video stream's frame count: the container's count, else
    duration x frame rate (an estimate); None if ffprobe cannot tell."""
    data = _ffprobe(path, "v:0", VIDEO_LENGTH)
    if data is None:
        return None
    return _length((data.get("streams") or [{}])[0], data.get("format") or {})[0]
