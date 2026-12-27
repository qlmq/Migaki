"""Installing what a task runs, on the user's word (Preferences > Tools > Install...).

A tool may have an ``Installer``: what is downloaded, under which licenses, and the steps, each
a command. The app contains and passes on none of it: the files come from their makers'
servers to this PC, as if the user had typed the commands, and only after the user has
accepted the licenses in the dialog (``shell/install_dialog.py``).

``install`` runs the steps into ``engines/.<name>-installing`` and renames that to
``engines/<name>`` when all of them worked, so a folder with the final name is complete. A
failure or a cancel leaves nothing behind (but uv's own download cache, which makes the next
try faster). A folder that is there already is never touched.

The commands get no Python or uv settings of the app's own environment: ``uv pip`` would
otherwise install into the app's .venv (VIRTUAL_ENV, set by ``uv run``). The steps name the
Python they mean for the same reason.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from studio import project_env
from studio.paths import engines_dir
from studio.shell.i18n import tr
from studio.taskkit.base import RunContext
from studio.taskkit.process import run_process

GB = 1024 ** 3
VENV_PYTHON = Path(".venv") / "Scripts" / "python.exe"
# Of the app's own environment: not for the commands.
OWN_VARIABLES = ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT", "UV_PYTHON",
                 "UV_WORKING_DIR", "UV_PROJECT", "UV")
SPARE_GB = 1.0            # free space asked for besides what stays on the disk
MOVE_SECONDS = 15.0       # a virus scanner may still hold a new file


class InstallError(Exception):
    """Why it did not work (translated)."""


@dataclass(frozen=True)
class Step:
    title: str                    # English
    # The command; {uv}, {folder} (where it is made) and {python} (its .venv's) are filled in.
    args: tuple[str, ...]


@dataclass(frozen=True)
class Installer:
    """What installing a tool does. The texts are English, translated by the task's tr."""

    name: str                                # the tool's, and the folder's in engines/
    label: str
    contents: tuple[str, ...]                # what is downloaded and from where, one line each
    licenses: tuple[tuple[str, str], ...]    # (name, web address)
    steps: tuple[Step, ...]
    download_gb: float
    disk_gb: float
    needs: str = ""                          # e.g. the GPU

    def texts(self) -> set[str]:
        """What is translated (not the licenses' names)."""
        return {self.label, *self.contents, *(step.title for step in self.steps),
                *([self.needs] if self.needs else [])}

    @property
    def folder(self) -> Path:
        return engines_dir() / self.name


def find_uv() -> str | None:
    """uv itself: the one that started the app, else in PATH, else where its installer puts it."""
    for path in (os.environ.get("UV"), shutil.which("uv"),
                 Path.home() / ".local" / "bin" / "uv.exe"):
        if path and Path(path).is_file():
            return str(path)
    return None


def _environment() -> dict[str, str]:
    env = dict(os.environ)
    for key, before in project_env.REPLACED.items():     # the app's .env
        if before is None:
            env.pop(key, None)
        else:
            env[key] = before
    for key in OWN_VARIABLES:
        env.pop(key, None)
    env.update(PYTHONUTF8="1", NO_COLOR="1")
    return env


def problem(installer: Installer) -> str:
    """Why it cannot start now ("" = it can)."""
    folder = installer.folder
    if folder.exists():
        return tr("{folder} is there already. Delete it to install again").format(folder=folder)
    if find_uv() is None:
        return tr("uv is not found. It is needed to install this (docs.astral.sh/uv)")
    place = folder
    while not place.exists():
        place = place.parent
    free = shutil.disk_usage(place).free / GB
    needed = installer.disk_gb + SPARE_GB
    if free < needed:
        return tr("Not enough free space on {drive}: {needed:g} GB are needed, {free:.1f} GB are "
                  "free").format(drive=place.drive or place, needed=needed, free=free)
    return ""


def install(installer: Installer, canceled: threading.Event,
            on_step: Callable[[int, Step], None], on_line: Callable[[str], None]) -> Path | None:
    """The new folder, or None when it was canceled; InstallError when it did not work."""
    reason = problem(installer)
    if reason:
        raise InstallError(reason)
    target = installer.folder
    folder = target.with_name(f".{installer.name}-installing")
    _remove(folder)               # left by a run that was killed
    names = {"{uv}": find_uv(), "{folder}": str(folder), "{python}": str(folder / VENV_PYTHON)}
    env = _environment()
    context = RunContext(inputs=[], output=target, work_dir=folder, values={}, canceled=canceled,
                         report=lambda **_: None, log=on_line, env=env)
    try:
        folder.mkdir(parents=True)
        for index, step in enumerate(installer.steps):
            on_step(index, step)
            args = [_filled(arg, names) for arg in step.args]
            on_line("> " + subprocess.list2cmdline(args))
            last = [""]

            def read(_stream: str, line: str) -> None:
                last[0] = line.strip() or last[0]
                on_line(line)

            code = run_process(args, context, read, cwd=str(folder), env=env)
            if code is None:
                return None
            if code != 0:
                raise InstallError(tr("{line} (exit code {code})").format(line=last[0], code=code)
                                   .strip())
        _move(folder, target)
        return target
    except OSError as error:
        raise InstallError(str(error)) from None
    finally:
        _remove(folder)


def _filled(arg: str, names: dict[str, str]) -> str:
    for name, value in names.items():
        arg = arg.replace(name, value)
    return arg


def _move(folder: Path, target: Path) -> None:
    end = time.monotonic() + MOVE_SECONDS
    while True:
        try:
            folder.rename(target)
            return
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.5)


def _remove(folder: Path) -> None:
    """The unfinished folder (a program that was just killed may hold a file for a moment)."""
    for _ in range(10):
        if not folder.exists():
            return
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            time.sleep(0.3)
