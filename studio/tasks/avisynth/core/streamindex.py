"""Frame access to program streams (VOB, MPG) whose timestamps jump.

A VOB cut together from several recordings restarts its clock at every join. ffmpeg
then gives no length (or a wrong one) and -ss lands anywhere, as both go by time.
For such a file the video packets are listed once (reads the whole file), and a frame
is found by counting from the keyframe before it, read from its byte position.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .errors import JobError
from .proc import CancelToken, capture

PROGRAM_STREAMS = {".vob", ".mpg", ".mpeg", ".m2p", ".vro", ".mod"}
SAMPLES = 64
CHUNK = 8192                # a VOB pack is 2048 bytes: some pack header is in here
MIN_RATE = 500_000          # bits/s between two samples; less means the clock jumped ahead

_PACK = b"\0\0\1\xba"


def _clock(data: bytes) -> tuple[int, float] | None:
    """(offset, seconds) of the first pack header's clock (SCR)."""
    at = data.find(_PACK)
    while 0 <= at <= len(data) - 10:
        b = data[at + 4:at + 10]
        if b[0] >> 6 == 1:      # MPEG-2
            ticks = ((b[0] >> 3 & 7) << 30 | (b[0] & 3) << 28 | b[1] << 20 | b[2] >> 3 << 15
                     | (b[2] & 3) << 13 | b[3] << 5 | b[4] >> 3)
            return at, ticks / 90000
        if b[0] >> 4 == 2:      # MPEG-1
            ticks = (b[0] >> 1 & 7) << 30 | b[1] << 22 | b[2] >> 1 << 15 | b[3] << 7 | b[4] >> 1
            return at, ticks / 90000
        at = data.find(_PACK, at + 4)
    return None


def clock_jumps(paths: list[str]) -> bool:
    """Whether the clock of these files, read as one, goes back or leaps ahead. Looks
    at some places only: a short leap ahead in a long file can go unnoticed."""
    if any(Path(p).suffix.lower() not in PROGRAM_STREAMS for p in paths):
        return False
    per_file = max(4, SAMPLES // len(paths))
    samples: list[tuple[int, float]] = []
    base = 0
    for path in paths:
        with open(path, "rb", buffering=0) as stream:
            size = Path(path).stat().st_size
            for i in range(per_file):
                at = max(0, size - CHUNK) * i // (per_file - 1)
                stream.seek(at)
                found = _clock(stream.read(CHUNK))
                if found and (not samples or base + at + found[0] > samples[-1][0]):
                    samples.append((base + at + found[0], found[1]))
        base += size
    return any(t2 < t1 or (p2 - p1) * 8 < MIN_RATE * (t2 - t1)
               for (p1, t1), (p2, t2) in zip(samples, samples[1:]))


@dataclass
class StreamIndex:
    paths: list[str]
    frames: int
    keys: list[tuple[int, int]]     # keyframes: (number in display order, byte position)

    def frame(self, number: int) -> tuple[list[str], str]:
        """(input arguments, select filter) that give this frame as the first one."""
        at = bisect_right(self.keys, (number, float("inf"))) - 1
        if at < 0:      # before the first keyframe: B frames, dropped if they refer further back
            return self._from(0), f"select='eq(n,{number})+eq(pict_type,I)'"
        # Count from the keyframe itself: the decoder may or may not give the B frames
        # shown before it, as they need the group of pictures before.
        first, position = self.keys[at]
        return (self._from(position if at else 0),
                "select='if(eq(pict_type,I)*not(ld(1)),st(1,1)*0+st(0,n)*0);"
                f"ld(1)*eq(n-ld(0),{number - first})'")

    def _from(self, position: int) -> list[str]:
        """Read the files as one from a byte position on."""
        rest = list(self.paths)
        while len(rest) > 1 and position >= (size := Path(rest[0]).stat().st_size):
            position -= size
            rest.pop(0)
        if position:
            rest[0] = f"subfile,,start,{position},end,0,,:{rest[0]}"
        target = rest[0] if len(rest) == 1 else "concat:" + "|".join(rest)
        return ["-f", "mpeg", "-i", target]


def build(ffprobe: str, paths: list[str], target: str, fps: Fraction,
          cancel: CancelToken | None = None) -> StreamIndex:
    """List the video packets of target (the paths read as one)."""
    code, out, err = capture(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "packet=pts_time,dts_time,pos,flags", "-of", "csv=p=0", target], cancel)
    keys: list[tuple[int, int]] = []
    count = 0
    for line in out.splitlines():
        fields = line.strip().split(",")
        if len(fields) < 4:
            continue
        pts, dts, position, flags = fields[:4]
        if "K" in flags and position.isdigit():
            try:        # shown later than decoded: after the B frames that follow it
                late = max(0, round((float(pts) - float(dts)) * fps) - 1)
            except ValueError:
                late = 0
            keys.append((count + late, int(position)))
        count += 1
    if code != 0 and not count or not keys:
        raise JobError("Could not list the input's frames:\n" + err.strip()[-500:])
    return StreamIndex(list(paths), count, keys)
