"""The project's ``.env`` (machine-specific environment variables).

Read once at start-up, before anything reads the app's variables. Values from
the file win over the inherited environment (TEMP / TMP are always set).
Tasks start with this environment. ``REPLACED`` keeps the previous values.
"""

from __future__ import annotations

import os
from pathlib import Path

from studio.paths import PROJECT_DIR

ENV_FILE = PROJECT_DIR / ".env"
# Variables set from the file -> their value before (None: not set).
REPLACED: dict[str, str | None] = {}


def load(path: Path = ENV_FILE) -> None:
    try:
        from dotenv import dotenv_values
    except ImportError:
        return
    if not path.is_file():
        return
    for key, value in dotenv_values(path, encoding="utf-8-sig").items():
        if value is not None:
            REPLACED.setdefault(key, os.environ.get(key))
            os.environ[key] = os.path.expandvars(value)
