"""External tools (ffmpeg, ffprobe, DGIndex, the FlashVSR+ folder, ...): name -> path.

Task types say which tools they use (``TaskType.required_tools``: names, or
``Tool`` for a description, a folder or an optional tool; a command task's
are the tools its command names, ``{ffmpeg}``). The app collects them and
Preferences > Tools sets their paths in ``data/tools.json`` (``{"ffmpeg":
"C:\\Enc\\FFmpeg\\bin\\ffmpeg.exe"}``). A tool shared by several task types
has one path: a task that needs a special build asks for another name (e.g.
``ffmpeg-full``).

A tool without a path is looked for: ``python`` is this app's own Python
(python.exe, also when the app runs under pythonw.exe); a tool's own
``fallback``; a folder's is ``engines/<name>`` in the app's folder, where a tool
with an ``installer`` is installed (studio/installer.py); a program's is
 ``<name>.exe`` next to the programs that are set, those whose
names begin as this one's does first (ffprobe next to the ffmpeg chosen, so the
two match, rather than next to another program that has one); then PATH.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from studio.data_files import read_json, set_aside, write_json
from studio.paths import data_dir, engines_dir


@dataclass(frozen=True)
class Tool:
    name: str
    description: str = ""          # English; shown through the asking task type's tr
    folder: bool = False           # a folder, not a program
    optional: bool = False         # the task works without it (the description says how)
    # Where it is when no path is set (None = look as for any tool); e.g. the
    # Python in a program's own folder.
    fallback: Callable[[], str | None] | None = field(default=None, compare=False)
    # studio.installer.Installer: Preferences > Tools can install it (into engines/<name>).
    installer: object = field(default=None, compare=False)


def tool_of(item: str | Tool) -> Tool:
    return item if isinstance(item, Tool) else Tool(item)


# The app's own: reading the inputs' length and picture size.
APP_TOOLS = (Tool("ffprobe", "Reads the input files' length and picture size"),)


def tools_file() -> Path:
    return data_dir() / "tools.json"


def configured() -> dict[str, str]:
    """The paths set in Preferences > Tools. A file that cannot be read is set aside."""
    path = tools_file()
    data = read_json(path, {})
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        set_aside(path, "not a table of tool paths")
        return {}
    return {str(k): v for k, v in data.items() if v}


def save(paths: dict[str, str]) -> None:
    """Write the table (names with an empty path are left out)."""
    write_json(tools_file(), {name: path.strip() for name, path in paths.items() if path.strip()})


def _expand(path: str) -> str:
    return os.path.expandvars(path.strip().strip('"'))


def _exists(path: str, tool: Tool) -> bool:
    return Path(path).is_dir() if tool.folder else Path(path).is_file()


# Where a found tool came from (found()'s second value).
SET, APP, DEFAULT, ENGINES, NEXT_TO, PATH, MISSING, UNSET = (
    "set", "app", "default", "engines", "next to", "PATH", "missing", "unset")


_IN_PATH: dict[tuple[str, str], tuple[float, str | None]] = {}
PATH_SECONDS = 3.0      # an answer is used again this long


def _in_path(name: str) -> str | None:
    """shutil.which, remembered for a moment: it tries every folder of PATH, and the check
    of each waiting job asks for the same programs."""
    key, now = (name, os.environ.get("PATH", "")), time.monotonic()
    asked, path = _IN_PATH.get(key, (-PATH_SECONDS, None))
    if now - asked >= PATH_SECONDS:
        path = shutil.which(name)
        _IN_PATH[key] = (now, path)
    return path


def found(name: str, tool: Tool | None = None,
          paths: dict[str, str] | None = None) -> tuple[str | None, str, str]:
    """(the path or None, where it came from (SET, APP, DEFAULT, ENGINES, NEXT_TO, PATH; MISSING
    = the path set is not there, UNSET = not found), the tool it is next to).
    ``paths``: the table to use (default: the saved one)."""
    tool = tool or Tool(name)
    paths = configured() if paths is None else paths
    set_path = _expand(paths.get(name, ""))
    if set_path:
        return (set_path, SET, "") if _exists(set_path, tool) else (None, MISSING, "")
    if name == "python":
        exe = Path(sys.executable)
        console = exe.with_name("python.exe")
        return str(console if console.is_file() else exe), APP, ""
    if tool.fallback is not None:
        path = tool.fallback()
        if path and _exists(path, tool):
            return path, DEFAULT, ""
    if tool.folder:
        folder = engines_dir() / name
        return (str(folder), ENGINES, "") if folder.is_dir() else (None, UNSET, "")
    def alike(other: str) -> int:      # how many first letters the names share
        return next((i for i, (a, b) in enumerate(zip(name, other)) if a != b),
                    min(len(name), len(other)))
    for other, value in sorted(paths.items(), key=lambda item: -alike(item[0])):
        value = _expand(value)
        if other != name and Path(value).is_file():
            candidate = Path(value).with_name(name + ".exe")
            if candidate.is_file():
                return str(candidate), NEXT_TO, other
    path = _in_path(name)
    return (path, PATH, "") if path else (None, UNSET, "")


def resolve(name: str, tool: Tool | None = None) -> str | None:
    """The program (or folder) for ``name``, or None if it cannot be found."""
    return found(name, tool)[0]


@dataclass
class Requested:
    tool: Tool
    task_types: list = field(default_factory=list)   # the task types that use it
    described_by: object = None    # the task type whose tr shows the description (None: the app)
    app: bool = False              # the app itself uses it too


def requested(task_types) -> dict[str, Requested]:
    """Every tool the app and these task types use, by name (the first description
    given is kept)."""
    found_tools: dict[str, Requested] = {}
    for tool in APP_TOOLS:
        found_tools[tool.name] = Requested(tool, app=True)
    for task_type in task_types:
        for tool in task_type.tools():
            known = found_tools.get(tool.name)
            if known is None:
                found_tools[tool.name] = Requested(tool, [task_type], task_type)
                continue
            known.task_types.append(task_type)
            if not known.tool.description and tool.description:
                known.tool, known.described_by = tool, task_type
    return found_tools
