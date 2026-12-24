"""Where the AviSynth task keeps its files, and JSON load/save helpers.

Copied from AvsBatch (``core/storage.py``, 2026-12-19) and pointed at the app's
folders; nothing is created outside the project:

    data\\tasks\\avisynth\\        settings.json, presets.json, templates.json, window.ini

STUDIO_HOME moves data\\ (for tests).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from studio.data_files import read_json, set_aside, write_json
from studio.paths import task_data_dir

TYPE_ID = "avisynth"


def app_dir() -> Path:
    """Settings, presets, templates and the window state of this task."""
    base = task_data_dir(TYPE_ID)
    base.mkdir(parents=True, exist_ok=True)
    return base


def load_json(path: Path, default: Any) -> Any:
    """Read a JSON file; a missing file gives the default. A file that is not JSON
    is set aside and reported, as the app's files (studio.data_files)."""
    data = read_json(path, default)
    if type(data) is not type(default):
        set_aside(path, f"not a JSON {type(default).__name__}")
        return default
    return data


def save_json(path: Path, data: Any) -> None:
    write_json(path, data)
