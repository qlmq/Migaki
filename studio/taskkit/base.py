"""The interface of a task type.

A task type lives in its own folder, ``studio/tasks/<ID>/`` (published or
private: see registry.py). A Python task type is a ``main.py``
that defines ``TASK_TYPE``, a subclass of ``TaskType`` (and ``MORE_TASK_TYPES
= {ID: class}`` for more types that share the folder's code and translations);
command task types (``task.toml``) are built on the same class.

The runner calls ``run`` on a worker thread, once per task, with a
``RunContext``: the input file(s), where to write the output, the task's
values, and callbacks for progress and log lines. ``run`` returns when the
output is written, raises ``TaskError`` with a message for the user when it
fails, and returns soon after ``context.canceled`` is set (raising
``Canceled`` or not). The output goes to a temporary name; the runner moves it
to its place after ``run`` succeeds, so a file under the real name is always
complete.

Settings shared by all of a type's tasks (not a task's values: e.g. template
folders, editor colors) go in Preferences: ``create_settings`` gives the pages,
shown under the type's name; a task's editor opens Preferences at one of them
with ``TaskEditor.settings_requested``.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from studio.tools import Tool, tool_of


class TaskError(Exception):
    """A task failed; the message is shown to the user (one line first)."""


class Canceled(Exception):
    """The task stopped because it was asked to."""


@dataclass
class RunContext:
    inputs: list[Path]                 # the job's inputs for the first task, else [previous output]
    output: Path                       # write the output here (a temporary name)
    work_dir: Path                     # the job's working folder (kept if the job fails)
    values: dict
    canceled: threading.Event
    report: Callable[..., None]        # report(done=, total=, fps=, stage=, frames=)
    log: Callable[[str], None]
    env: dict[str, str] = field(default_factory=dict)  # environment for child processes
    # Where the runner moves the output after run (e.g. to name files that go with it).
    destination: Path | None = None

    @property
    def input(self) -> Path:
        return self.inputs[0]

    def progress(self, done: int | None = None, total: int | None = None,
                 fps: float | None = None, stage: str | None = None,
                 frames: bool = True) -> None:
        """``frames``: done / total count frames (the task's speed after it: the most
        frames counted ÷ its time); False when they are parts of a whole (e.g. per mille
        of a step that counts no frames)."""
        self.report(done=done, total=total, fps=fps, stage=stage, frames=frames)

    def check_canceled(self) -> None:
        if self.canceled.is_set():
            raise Canceled()


class TaskEditor(QWidget):
    """A task's settings widget. ``set_values`` shows values (no signal);
    ``edited`` carries the whole new values dict after a user edit.

    It fills the settings tab below the flow strip. With ``fills_height`` False
    the app puts it in a scroll area; True: it uses the height given and scrolls
    what it needs to itself (e.g. a text editor that takes the rest).
    """

    edited = Signal(dict)
    # The titles of the task type's editor_pages, e.g. with a mark for changed
    # values (shown on the tabs; translated).
    page_titles_changed = Signal(list)
    # Open Preferences at a page of the type's settings (``SettingsPage.key``) and
    # show something there (``TaskSettings.show_detail``; "" = nothing). The editor
    # is made again after Preferences closes, so it shows the settings as saved.
    settings_requested = Signal(str, str)
    fills_height = False

    def show_page(self, index: int) -> None:
        """Show one of the task type's ``editor_pages`` (only called when it has some)."""

    def set_values(self, values: dict) -> None:
        raise NotImplementedError

    def set_read_only(self, read_only: bool) -> None:
        self.setEnabled(not read_only)

    def set_job(self, job_id: str, inputs: list[str]) -> None:
        """The job the values belong to (called before ``set_values``): its id and
        the task's input files, for previews ([] when they do not exist yet,
        e.g. the output of a task that has not run)."""

    def set_input_maker(self, make: Callable[[], list[str] | None] | None) -> None:
        """For a preview: ``make()`` runs the tasks before this one (all of them
        ``can_preview``) in the job's working folder, as the job would, showing
        their progress, and returns this task's input files (None: failed or
        canceled; it said why). None: the input cannot be made now (a task before
        cannot run for a preview, or the job is running). Called after ``set_job``."""


@dataclass
class SettingsPage:
    """A page of a task type's settings in Preferences."""
    key: str             # the type's own name for it (settings_requested, show_detail)
    title: str           # English: translated with the type's tr
    description: str     # English, one line under the title ("" = none)
    widget: QWidget


class TaskSettings:
    """A task type's shared settings in Preferences: its pages, under the type's
    name in the sidebar. Made when Preferences opens (``TaskType.create_settings``);
    the widgets read the saved settings then and save them in ``apply``."""

    def __init__(self, pages: list[SettingsPage]):
        self.pages = pages
        # Show one of these pages (by key): set by Preferences, e.g. to point at what
        # apply or can_close asks about.
        self.show_page: Callable[[str], None] = lambda key: None

    def apply(self) -> bool:
        """OK was pressed: save. False keeps Preferences open (say why first)."""
        return True

    def can_close(self) -> bool:
        """Before Preferences closes (OK or Cancel), e.g. to ask about a file edited
        but not saved. False keeps it open."""
        return True

    def show_detail(self, key: str, detail: str) -> None:
        """Preferences was opened at page ``key`` to show ``detail`` (e.g. a template)."""

    def closed(self) -> None:
        """Preferences closed (OK or Cancel), e.g. to refresh what is read from files."""


class TaskType:
    """Subclass in a task folder's main.py and assign it to ``TASK_TYPE``.

    Texts (``label``, ``description``, problems, stage names) are written in
    English and shown through ``self.tr``, which looks in the folder's
    ``translations/<language>.json`` first.
    """

    label = "Task"
    description = ""
    # The category the task is listed in when one is added, until the user arranges that
    # list (English, shown through self.tr; "" = uncategorized).
    category = ""
    # Whether the task writes a file (its output is the next task's input).
    writes_output = True
    # Whether the task reads all the job's input files, joined in order (as the
    # first task of a job with several). False: it gets the first one only, and the
    # job's log says so.
    multiple_inputs = False
    # The pages of the task's settings (English, shown through self.tr): tabs above
    # them on the settings tab, shown by the editor's show_page. () = one page.
    editor_pages: tuple[str, ...] = ()
    # Whether the output is only of use to a task after it (e.g. a script that names
    # files in the job's working folder, which is removed when the job is done): a
    # job cannot end with it.
    intermediate = False
    # The task types that can read the output (their IDs; () = any).
    read_by: tuple[str, ...] = ()
    # Whether the task may run on its own so that a later task's settings can show a
    # preview: quick, on the CPU (e.g. indexing a DVD). It runs in the job's working
    # folder and the job reuses its output.
    can_preview = False
    # The external tools the task runs: names (see studio/tools.py), or Tool for a
    # description, a folder or an optional one. Preferences > Tools sets their paths.
    required_tools: tuple[str | Tool, ...] = ()

    def __init__(self, type_id: str, folder: Path, tr: Callable[[str], str]):
        self.id = type_id
        self.folder = folder
        self.tr = tr

    # -- values -----------------------------------------------------------------
    def default_values(self) -> dict:
        return {}

    def problems(self, values: dict) -> list[str]:
        """Translated messages for values the task cannot run with ([] = fine)."""
        return []

    def new_job_values(self, values: dict, inputs: list[str]) -> dict:
        """The values for a new job with these inputs, from ``values`` (the
        defaults or the previous job's): e.g. settings read from the file name."""
        return values

    def input_problems(self, values: dict, previous, inputs: list[str],
                       suffix: str = "") -> list[str]:
        """Translated messages when the task cannot read what it is given: the output
        of the task type ``previous`` (its extension: ``suffix``, '' if unknown), or
        (None) the job's files ``inputs``."""
        return []

    def names_work_folder(self, values: dict) -> bool:
        """Of an ``intermediate`` task: whether its output names the job's working folder (e.g.
        for an index file). It cannot be saved then: the folder is removed with the job."""
        return False

    def memory_needed(self, values: dict) -> float:
        """About how much virtual memory (memory.py; GB) the task takes with these values, if
        that is a lot (0: not, or not known): the user is warned when less is free."""
        return 0

    def tools(self) -> list[Tool]:
        """The tools the task runs (from ``required_tools``)."""
        return [tool_of(item) for item in self.required_tools]

    def upgrade_values(self, values: dict) -> dict:
        """Values read from a saved queue or workflow, in today's form with the same meaning
        (for a type whose settings changed; before ``saved_problems``)."""
        return values

    def saved_problems(self, values: dict) -> list[str]:
        """Why values saved by another version cannot be used (unknown keys,
        wrong types; English). A queue file with any is set aside. [] = fine."""
        return []

    def summary(self, values: dict) -> str:
        """A few words shown after the task's name in the job list ('' = none)."""
        return ""

    def display_name(self, values: dict) -> str:
        summary = self.summary(values)
        return self.tr(self.label) + (f": {summary}" if summary else "")

    def fingerprint(self, values: dict) -> str:
        """Changes whenever the output would; the default covers the values."""
        text = json.dumps(values, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    # -- output -----------------------------------------------------------------
    def output_extension(self, values: dict, input_suffix: str) -> str:
        """The output file's extension ('.mkv'), given the input's."""
        return input_suffix or ".mkv"

    def companion_paths(self, output: Path) -> list[Path]:
        """Files or folders the task writes next to its output (e.g. DGIndex's audio):
        removed with it when a saved output is not kept."""
        return []

    # -- settings widget ----------------------------------------------------------
    def create_editor(self, parent: QWidget) -> TaskEditor | None:
        return None

    def create_settings(self, parent: QWidget) -> TaskSettings | None:
        """The type's shared settings for Preferences (None: it has none)."""
        return None

    # -- running ------------------------------------------------------------------
    def run(self, context: RunContext) -> None:
        raise NotImplementedError
