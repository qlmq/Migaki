"""Chapters at input-file boundaries: where each file starts in the joined input, and
the ffmetadata file ffmpeg reads them from."""

from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

# Containers whose ffmpeg muxer writes chapters.
CHAPTER_EXTENSIONS = frozenset("mkv mka mk3d webm mp4 m4v m4a mov".split())
METADATA_NAME = "chapters.ffmeta"

_FRAME_RATE = re.compile(r"^Frame_Rate=\d+\s*\((\d+)/(\d+)\)", re.MULTILINE)
_FIELD_OPERATION = re.compile(r"^Field_Operation=(\d)", re.MULTILINE)


def d2v_file_starts(path: Path) -> list[float] | None:
    """Seconds at which each input file starts in a DGIndex project's output, or None
    if the file cannot be read. A GOP belongs to the file it starts in; frames are
    counted as D2VSource gives them (pulldown honored unless the project says not)."""
    try:
        lines = path.read_text("latin-1").splitlines()
        count = int(lines[1])
    except (OSError, ValueError, IndexError):
        return None
    text = "\n".join(lines)
    rate = _FRAME_RATE.search(text)
    if not rate:
        return None
    fps = Fraction(int(rate.group(1)), int(rate.group(2)))
    operation = int(m.group(1)) if (m := _FIELD_OPERATION.search(text)) else 0
    if operation == 1:                     # Force Film: 23.976 fps, a frame per picture
        fps = Fraction(24000, 1001)
    # The GOP lines follow the second blank line (after the file list and settings).
    blanks = [i for i, line in enumerate(lines) if not line.strip()]
    if len(blanks) < 2:
        return None
    halves = [0] * count                   # fields (or frames x2) per file
    for line in lines[blanks[1] + 1:]:
        parts = line.split()
        if len(parts) < 8 or not parts[2].isdigit():
            continue
        file = int(parts[2])
        if not 0 <= file < count:
            return None
        for flag in parts[7:]:
            try:
                value = int(flag, 16)
            except ValueError:
                return None
            if value == 0xFF:              # end of stream
                break
            halves[file] += 3 if operation == 0 and value & 0x01 else 2   # RFF: 3 fields
    starts, done = [], 0
    for fields in halves:
        starts.append(float(Fraction(done, 2) / fps))
        done += fields
    return starts


def cumulative_starts(durations: list[float]) -> list[float]:
    starts, total = [], 0.0
    for duration in durations:
        starts.append(total)
        total += duration
    return starts


def chapter_times(starts: list[float], offset: float, length: float) -> list[float]:
    """Start times in the output: the source's file starts moved by the seconds cut
    from its beginning (offset); the first chapter is always at 0. Starts inside a
    second of the previous one, or past the end, are left out."""
    times = [0.0]
    for start in starts[1:]:
        time = start - offset
        if time - times[-1] >= 1.0 and (not length or time < length - 0.5):
            times.append(time)
    return times


def ffmetadata(times: list[float], length: float) -> str:
    """An ffmetadata file with chapters "Chapter 01", ... at the given times."""
    width = max(2, len(str(len(times))))
    lines = [";FFMETADATA1"]
    for number, start in enumerate(times, 1):
        end = times[number] if number < len(times) else max(length, start + 1.0)
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={round(start * 1000)}",
                  f"END={round(end * 1000)}", f"title=Chapter {number:0{width}d}"]
    return "\n".join(lines) + "\n"
