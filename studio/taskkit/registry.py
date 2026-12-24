"""Find and load the task types.

Every task type is a folder in ``studio/tasks/<ID>/``; the folder name is the
ID that jobs refer to. Which of them are published is up to git:
``.gitignore`` ignores ``studio/tasks/*`` and lists the published folders as
exceptions, so a new folder stays private until it is added there. Folders
in the directories of ``STUDIO_TASK_PATH`` (separated by ';') load too, after
those (tests; tasks kept in another repository).

A folder holds ``main.py`` (a Python task type, defining ``TASK_TYPE``) or
``task.toml`` (a command task type), not both, plus optional
``translations/<language>.json`` and any helper files. ``main.py`` is loaded
as a package, so it can import its folder's other files with
``from . import helper``. A ``main.py`` can define more task types that share
the folder's code, translations and files: ``MORE_TASK_TYPES = {ID: class}``
(each ID is unique like a folder's).

A folder that cannot be loaded is reported and skipped; the other types still
load. Of two folders with the same ID the first one loads (studio/tasks, then
STUDIO_TASK_PATH in order) and the other is reported. Folders whose names
start with ``_`` or ``.`` are ignored. A ``main.py`` folder whose package
name (``-`` becomes ``_``) is already taken, ``my-task`` after ``my_task``,
is reported too.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import traceback
import types
from pathlib import Path

from studio.branding import env_name
from studio.paths import PROJECT_DIR
from studio.shell.i18n import translator
from studio.taskkit.base import TaskType

TASKS_DIR = Path(__file__).resolve().parents[1] / "tasks"
PATH_VARIABLE = env_name("TASK_PATH")
PACKAGE = "studio_tasks"   # parent of the loaded task packages: studio_tasks.<ID>
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class Registry:
    def __init__(self):
        self.types: dict[str, TaskType] = {}
        self.problems: list[str] = []   # English, one per folder that did not load

    def get(self, type_id: str) -> TaskType | None:
        return self.types.get(type_id)

    def ordered(self) -> list[TaskType]:
        """By label (as shown)."""
        return sorted(self.types.values(), key=lambda t: t.tr(t.label).lower())

    def load(self, directories: list[Path]) -> None:
        self.types.clear()
        self.problems.clear()
        loaded_from: dict[str, Path] = {}
        packages: dict[str, Path] = {}    # a main.py folder's package name -> the folder
        for directory in directories:
            for folder in _folders(directory):
                if folder.name in loaded_from:
                    self.problems.append(f"{folder}: the ID {folder.name!r} is already loaded "
                                         f"from {loaded_from[folder.name]}")
                    continue
                # Two folders in one package would load each other's files.
                package = package_name(folder) if (folder / "main.py").exists() else None
                if package in packages:
                    self.problems.append(
                        f"{folder}: its Python package {package} is the one of "
                        f"{packages[package]} ('-' becomes '_'); rename one of the folders")
                    continue
                ids = self._load_folder(folder, set(loaded_from))
                for type_id in ids:
                    loaded_from[type_id] = folder
                if ids and package:
                    packages[package] = folder

    def _load_folder(self, folder: Path, taken: set[str]) -> list[str]:
        """Load a folder's task types; their IDs ([] if it did not load)."""
        main, toml = folder / "main.py", folder / "task.toml"
        if main.exists() and toml.exists():
            self.problems.append(f"{folder}: has both main.py and task.toml; keep one")
            return []
        if not _ID.match(folder.name):
            self.problems.append(f"{folder}: the folder name is not a valid ID "
                                 "(letters, digits, '-' and '_')")
            return []
        try:
            tr = translator(folder)
        except (OSError, ValueError) as error:
            self.problems.append(f"{folder}: cannot read the translation ({error})")
            return []
        try:
            if main.exists():
                loaded = _load_python(folder, tr)
            elif toml.exists():
                from studio.taskkit import command

                loaded = {folder.name: command.load(folder.name, folder, tr)}
            else:
                self.problems.append(f"{folder}: no main.py or task.toml")
                return []
        except Exception as error:  # the user's code: report anything
            detail = "".join(traceback.format_exception_only(type(error), error)).strip()
            self.problems.append(f"{folder}: cannot load ({detail})")
            return []
        ids = []
        for type_id, task_type in loaded.items():
            if type_id in taken or type_id in ids:
                self.problems.append(f"{folder}: the ID {type_id!r} is already loaded")
                continue
            self.types[type_id] = task_type
            ids.append(type_id)
        return ids


def _folders(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))),
                  key=lambda p: p.name.lower())


def package_name(folder: Path) -> str:
    """The package a task folder's main.py loads as."""
    return f"{PACKAGE}.{folder.name.replace('-', '_')}"


def import_main(folder: Path):
    """A task folder's main.py as the package ``studio_tasks.<ID>`` (relative
    imports reach the folder's other files)."""
    if PACKAGE not in sys.modules:
        parent = types.ModuleType(PACKAGE)
        parent.__path__ = []
        sys.modules[PACKAGE] = parent
    name = package_name(folder)
    for loaded in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
        del sys.modules[loaded]   # a reload picks up edited files
    spec = importlib.util.spec_from_file_location(
        name, folder / "main.py", submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


def _load_python(folder: Path, tr) -> dict[str, TaskType]:
    """The folder's task types by ID: TASK_TYPE (the folder's name) and MORE_TASK_TYPES."""
    module = import_main(folder)
    classes = {folder.name: getattr(module, "TASK_TYPE", None)}
    more = getattr(module, "MORE_TASK_TYPES", {})
    if not isinstance(more, dict):
        raise TypeError("MORE_TASK_TYPES is not a dict of ID: class")
    for type_id, cls in more.items():
        if not (isinstance(type_id, str) and _ID.match(type_id)):
            raise TypeError(f"MORE_TASK_TYPES: {type_id!r} is not a valid ID")
        classes[type_id] = cls
    for type_id, cls in classes.items():
        if not (isinstance(cls, type) and issubclass(cls, TaskType)):
            raise TypeError(f"main.py does not set {type_id!r} to a subclass of TaskType "
                            "(TASK_TYPE, MORE_TASK_TYPES)")
    return {type_id: cls(type_id, folder, tr) for type_id, cls in classes.items()}


def task_directories() -> list[Path]:
    """studio/tasks, then the directories in STUDIO_TASK_PATH."""
    extra = [Path(part) for part in os.environ.get(PATH_VARIABLE, "").split(os.pathsep)
             if part.strip()]
    return [TASKS_DIR, *extra]


def private_task_ids(registry: Registry) -> list[str] | None:
    """IDs of the loaded task folders in studio/tasks that git ignores (not
    published); None if git cannot tell (not installed, not a repository)."""
    folders = [task.folder for task in registry.types.values()
               if task.folder.parent.resolve() == TASKS_DIR.resolve()]
    if not folders:
        return []
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        result = subprocess.run(
            # (-z and bytes: text mode would end the lines with \r\n, and git take the \r as
            # part of the name)
            ["git", "-C", str(PROJECT_DIR), "check-ignore", "-z", "--stdin"],
            input="\0".join(str(f.relative_to(PROJECT_DIR)).replace("\\", "/") + "/"
                            for f in folders).encode("utf-8"),
            capture_output=True, timeout=10, creationflags=flags)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if result.returncode not in (0, 1):   # 1 = none ignored; 128 = not a repository
        return None
    ignored = {name.rstrip("/").rsplit("/", 1)[-1]
               for name in result.stdout.decode("utf-8").split("\0")}
    return sorted(f.name for f in folders if f.name in ignored)


REGISTRY = Registry()


def load_all() -> Registry:
    REGISTRY.load(task_directories())
    return REGISTRY
