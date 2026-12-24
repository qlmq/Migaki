"""Writing the JSON files in data/ and setting aside the ones that cannot be read.

Every JSON file of the app and its task types is written here: to a temporary file
that then replaces the file, so a crash never leaves half a file.

A file this version cannot read (it does not parse, or it has entries this version
cannot use) is not converted: it is renamed to ``<name>.incompatible-<date and
time>.json`` and kept, the app goes on without it, and the problem is reported
(``LOAD_PROBLEMS``: a dialog at start-up, the log for files read later).
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

# English, one per file set aside: "<file>: <problem> (kept as <name>)". Appended
# from any thread; the main window reports them.
LOAD_PROBLEMS: list[str] = []


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                         newline="\n")
    os.replace(temporary, path)


def set_aside(path: Path, problem: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.stem}.incompatible-{stamp}{path.suffix}")
    number = 2
    while target.exists():      # another one this second: keep both
        target = path.with_name(f"{path.stem}.incompatible-{stamp}-{number}{path.suffix}")
        number += 1
    os.replace(path, target)
    LOAD_PROBLEMS.append(f"{path.name}: {problem} (kept as {target.name})")
    return target


def read_json(path: Path, default):
    """The file's data; the default when there is no file or it cannot be opened. A file
    that does not parse is set aside (and the default returned). A byte order mark before
    it (Notepad writes one) is fine."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return default
    try:
        return json.loads(text)
    except ValueError as error:
        set_aside(path, f"not JSON ({error})")
        return default
