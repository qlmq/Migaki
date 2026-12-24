"""AvsBatch's job, as the AviSynth task and its screens use it: the settings of one
script (template, crop offsets, trim, parameters, its own script, chapters) and the
file-name tags.

Copied from AvsBatch (``core/job.py``, 2026-12-19) without what the app does itself:
the presets, the output path and its rules, the progress and saving the job.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

WAITING, RUNNING, DONE = "waiting", "running", "done"

_TAG = re.compile(r"\{([^{}]*)\}")


@dataclass
class Job:
    inputs: list[str]
    template: str = ""
    crop_offset: list[int] = field(default_factory=lambda: [0, 0, 0, 0])  # L, R, T, B
    trim_start: int = 0
    file_chapters: bool = True        # several inputs: a chapter at each file's start
    params: str = ""
    script: str = ""                    # this job's own AVS script; "" = the template's
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    # WAITING: editable; RUNNING / DONE: read-only (the app's task is running).
    status: str = WAITING

    @property
    def input(self) -> Path:
        return Path(self.inputs[0])

    def effective_crop(self, default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        """Never below 0: AviSynth's Crop() takes a negative right or bottom as a width or
        height. (An offset made for another template's default can go below.)"""
        return tuple(max(0, d + o)  # type: ignore[return-value]
                     for d, o in zip(default, self.crop_offset))


# ------------------------------------------------------------ file-name tags

def read_tags(stem: str) -> tuple[list[int] | None, int | None]:
    """`{crop@l,r,t,b}` and `{trim@n}` from a file name: (crop offsets, trim)."""
    crop: list[int] | None = None
    trim: int | None = None
    for tag in _TAG.findall(stem):
        key, sep, value = tag.partition("@")
        if not sep:
            continue
        key = key.strip().lower()
        try:
            if key == "crop":
                numbers = [int(v) for v in value.split(",")]
                if len(numbers) == 4:
                    crop = numbers
            elif key == "trim":
                trim = int(value)
        except ValueError:
            pass
    return crop, trim


# Joined byte for byte (the concat: protocol) rather than file by file: program and
# transport streams split into parts (a DVD title's VOBs, cut recordings).
STREAM_EXTENSIONS = frozenset(".vob .mpg .mpeg .m2v .m2p .vro .mod .ts .m2ts .mts .tp".split())


def joins_as_stream(inputs: list[str]) -> bool:
    return len(inputs) > 1 and all(Path(p).suffix.lower() in STREAM_EXTENSIONS for p in inputs)
