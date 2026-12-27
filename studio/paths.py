"""Where the app keeps its files.

Everything is inside the project folder (data/ for settings, presets, the
queue, workflows and window state; engines/ for the engines the app installs; the task
types are code, in studio/tasks/). The exceptions are the job
working folders (the files passed between tasks), under the system temporary
folder unless another folder is set in Preferences, and the output folders the
user picks. ``<PREFIX>HOME`` (STUDIO_HOME) moves data/ and engines/ elsewhere,
e.g. to test without touching the real queue.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from studio.branding import APP_ID, env_name

PROJECT_DIR = Path(__file__).resolve().parents[1]
HOME_VARIABLE = env_name("HOME")


def home_dir() -> Path:
    value = os.environ.get(HOME_VARIABLE, "").strip()
    return Path(value) if value else PROJECT_DIR


def data_dir() -> Path:
    return home_dir() / "data"


def engines_dir() -> Path:
    """Where the engines the app installs are (studio/installer.py), a folder per tool:
    ``engines/<tool>`` is found without a path in Preferences > Tools."""
    return home_dir() / "engines"


def task_data_dir(type_id: str) -> Path:
    """Where a task type keeps its own files (presets, settings): data/tasks/<ID>/."""
    return data_dir() / "tasks" / type_id


def window_settings_file() -> Path:
    return data_dir() / "window.ini"


WORK_FOLDER_KEY = "work_folder"     # in window.ini, set in Preferences


def system_work_root() -> Path:
    """The working folders' parent when none is set: ``<temp>/<APP_ID>``."""
    return Path(tempfile.gettempdir()) / APP_ID


def window_settings():
    """The app's window.ini (window state, language, Preferences' own state)."""
    from PySide6.QtCore import QSettings

    path = window_settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    return QSettings(str(path), QSettings.Format.IniFormat)


def saved_work_folder() -> str:
    """The parent of the job working folders set in Preferences ('' = the system's)."""
    if not window_settings_file().is_file():
        return ""
    return str(window_settings().value(WORK_FOLDER_KEY, "") or "").strip()


def save_work_folder(folder: str) -> None:
    settings = window_settings()
    settings.setValue(WORK_FOLDER_KEY, folder)
    settings.sync()


def default_work_root() -> Path:
    """Parent of the job working folders (each job's is ``<this>/<job id>``): the
    folder set in Preferences, else ``<temp>/<APP_ID>``. Read on each call, so a
    change applies to the jobs started after it."""
    saved = saved_work_folder()
    return Path(saved) if saved else system_work_root()
