"""Saving a task's output: where it goes, whether it stays, and the record of the files
the app made.

A task that writes a file can keep it outside the job's working folder (``Saving``, a
task entry's ``saving``): in the job's output folder, the input's folder or a folder
given, under the name its ``name`` gives (``file_name``: "{name}" in it is the name so
far, the input's as the tasks before named it). Such a file is used again by a later run
(of this job or another with the same inputs) when it was made with the same settings:
the app keeps a record of each file it made (``data/saved_outputs.json``: the
fingerprint of the inputs and of all the settings up to that task, the job's inputs, its
size and time). The tasks before it then do not run (``plan.decide``). A file there that
the app did not make, that was changed after, or that was made from other inputs is
never overwritten: the job does not start (``checks.job_problems``), unless the task
uses any file that is there.

The last task that writes a file writes the job's output, always saved: in the input's
folder unless a folder is given. A file there: the new one gets a number (NUMBER, unless
chosen otherwise), replaces it whatever it is (REPLACE), or it is used as another task's
is. The first two are the output's alone: when another task becomes the last one they go
to it, with the folder (``hand_over``). All of it is set on the Output page
(``studio/output_page.py``).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass, fields, replace
from pathlib import Path

from studio.data_files import write_json
from studio.paths import data_dir

# Where a saved output goes ("" = not saved: the job's working folder).
OUTPUT_FOLDER, INPUT_FOLDER, FOLDER = "output", "input", "folder"
PLACES = ("", OUTPUT_FOLDER, INPUT_FOLDER, FOLDER)
# A file already there: used only if made with the same settings from the same inputs, or
# used whatever it is; the job's output only: kept, the new one gets a number, or replaced.
SAME, ANY = "same", "any"
NUMBER, REPLACE = "number", "replace"
NAME = "{name}"              # in a file name: the name so far

# What a saved task will do with its file (``state_of``).
NEW = "new"                  # none there: made
REUSE = "reuse"              # there and still valid (or any file is used): not run
REDO = "redo"                # made by the app from these inputs, but with other settings:
                             # made again, replacing it
UNNEEDED = "unneeded"        # (plan.saved_states) not usable, but a later task's file is
                             # used: the task does not run, a file there is left alone
UNKNOWN = "unknown"          # not made by the app (no record): left alone, the job stops
CHANGED = "changed"          # changed after the app made it: left alone, the job stops
OTHER_INPUTS = "other"       # made from other input files: left alone, the job stops
BLOCKED = (UNKNOWN, CHANGED, OTHER_INPUTS)
# The job's output, NUMBER or REPLACE, with a file there (only the Output page shows them).
NUMBERED, REPLACED = "numbered", "replaced"


@dataclass(frozen=True)
class Saving:
    place: str = ""          # one of PLACES
    folder: str = ""         # for FOLDER
    name: str = NAME         # the file's name without its extension (``file_name``)
    keep: bool = True        # after the job succeeds (a saved task that is not the last)
    existing: str = SAME     # SAME or ANY; the job's output (saved): also NUMBER or REPLACE

    @property
    def saved(self) -> bool:
        return bool(self.place)

    @classmethod
    def of(cls, data: dict) -> Saving:
        """From a task entry's ``saving``; ValueError for unknown entries or wrong types."""
        if not isinstance(data, dict):
            raise ValueError("saving: not an object")
        known = {f.name: f for f in fields(cls)}
        unknown = set(data) - set(known)
        if unknown:
            raise ValueError(f"saving: unknown entries {sorted(unknown)}")
        for name, value in data.items():
            wanted = bool if name == "keep" else str
            if type(value) is not wanted:
                raise ValueError(f"saving: {name!r} has the wrong type")
        saving = cls(**data)
        if saving.place not in PLACES or saving.existing not in (SAME, ANY, NUMBER, REPLACE):
            raise ValueError("saving: unknown place or way to use a file there")
        return saving

    def to_dict(self) -> dict:
        """Only what differs from not saving (an empty dict for the default)."""
        default = Saving()
        return {f.name: getattr(self, f.name) for f in fields(self)
                if getattr(self, f.name) != getattr(default, f.name)}


def file_name(template: str, before: str, extension: str) -> str:
    """The file name (no extension) that ``template`` gives: NAME in it is the name
    ``before``; the extension, typed too, is not doubled; empty: ``before`` as it is."""
    template = template.strip()
    if extension and template.lower().endswith(extension.lower()):
        template = template[:-len(extension)]
    return (template or NAME).replace(NAME, before)


def saving_of(task) -> Saving:
    """A task entry's saving (the default if it cannot be read: checked when loaded)."""
    try:
        return Saving.of(task.saving)
    except ValueError:
        return Saving()


def place_of(saving: Saving, final: bool) -> str:
    """Where the file goes, one of PLACES. The ``final`` task's, the job's output: in the
    input's folder unless a folder is given."""
    return INPUT_FOLDER if final and saving.place != FOLDER else saving.place


def way_of(saving: Saving, final: bool) -> str:
    """What is done with a file already there: SAME or ANY; the job's output (``final``):
    NUMBER as long as nothing is chosen, or REPLACE too."""
    if final:
        return saving.existing if saving.saved else NUMBER
    return saving.existing if saving.existing in (SAME, ANY) else SAME


def edited(saving: Saving, final: bool, **changes) -> Saving:
    """``saving`` with ``changes`` as they are shown (``place_of``, ``way_of``): what was
    not chosen stays the default (nothing), so that settings set back are the same again."""
    if not final:
        if changes.get("existing") in (NUMBER, REPLACE):
            del changes["existing"]             # (chosen for another job's output)
    elif {"place", "existing"} & set(changes):
        place = changes.get("place", place_of(saving, True))
        way = changes.get("existing", way_of(saving, True))
        if place != FOLDER:
            place = "" if way == NUMBER else INPUT_FOLDER
        changes.update(place=place, existing=way if place else SAME)
    new = replace(saving, **changes)
    return new if new.place == FOLDER else replace(new, folder="")


def hand_over(before, after) -> None:
    """Task ``after`` writes the job's output now, ``before`` did (None: no such task). A
    folder chosen for the output, with a number or replacing what is there, goes with the
    output: to ``after``, unless it saves its file somewhere already."""
    if before is None or after is None or before is after:
        return
    old, new = saving_of(before), saving_of(after)
    if not old.saved or old.existing not in (NUMBER, REPLACE):
        return                      # (saved to be used again: it stays so)
    if not new.saved:
        after.saving = replace(new, place=old.place, folder=old.folder,
                               existing=old.existing).to_dict()
    elif before.off:
        return                      # (its own again when it is turned on)
    before.saving = replace(old, place="", folder="", existing=SAME).to_dict()


# -- the record of the files made -------------------------------------------------------
RECORDS_VERSION = 1


def key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def stamp(path) -> list | None:
    """[size, modification time (ns)] of a file, None if it is not there."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return [stat.st_size, stat.st_mtime_ns] if os.path.isfile(path) else None


class Records:
    """``data/saved_outputs.json``: per file the app saved, what it was made from. Read
    again when the file changed (another instance of the app); the runner's thread and
    the window both use it."""

    def __init__(self):
        self._lock = threading.Lock()
        self._files: dict[str, dict] = {}
        self._read_at: object = None

    @staticmethod
    def path() -> Path:
        return data_dir() / "saved_outputs.json"

    def _load(self) -> None:
        path = self.path()
        at = (str(path), stamp(path))
        if at == self._read_at:
            return
        self._read_at = at
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            files = data["files"] if data.get("version") == RECORDS_VERSION else {}
            self._files = {k: v for k, v in files.items() if isinstance(v, dict)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self._files = {}      # (none yet, or unreadable: then nothing counts as made)

    def _save(self) -> None:
        write_json(self.path(), {"version": RECORDS_VERSION, "files": self._files})
        self._read_at = (str(self.path()), stamp(self.path()))

    def get(self, path) -> dict | None:
        with self._lock:
            self._load()
            return self._files.get(key(path))

    def put(self, path, fingerprint: str, inputs: list[str]) -> None:
        """The file at ``path`` was just made with ``fingerprint`` for a job with these
        input files."""
        with self._lock:
            self._load()
            self._files[key(path)] = {"stamp": stamp(path), "fingerprint": fingerprint,
                                      "inputs": [key(p) for p in inputs]}
            self._save()

    def remove(self, path) -> None:
        with self._lock:
            self._load()
            if self._files.pop(key(path), None) is not None:
                self._save()


RECORDS = Records()


def state_of(path, fingerprint: str, inputs: list[str], existing: str = SAME) -> str:
    """What a saved task does with ``path`` (NEW, REUSE, REDO or one of BLOCKED): made
    with ``fingerprint`` for a job with ``inputs``."""
    found = stamp(path)
    if found is None:
        return NEW
    if existing == ANY:
        return REUSE
    record = RECORDS.get(path)
    if record is None:
        return UNKNOWN
    if record.get("stamp") != found:
        return CHANGED
    if record.get("inputs") != [key(p) for p in inputs]:
        return OTHER_INPUTS
    return REUSE if record.get("fingerprint") == fingerprint else REDO


def content_of(path, fingerprint: str, planned: str, existing: str) -> str:
    """What the later tasks' fingerprints build on: ``planned`` (the settings up to this
    task) when its file is made with them. Another file that is used as it is counts as
    what it was made with, one the app did not make or that was changed after as itself:
    a later task's file made from it is not taken for one made with these settings."""
    found = stamp(path)
    if found is None:
        return planned
    record = RECORDS.get(path)
    if record is not None and record.get("stamp") == found:
        made = record.get("fingerprint")
        return str(made) if existing == ANY and made != fingerprint else planned
    if existing == ANY or record is not None:
        return hashlib.sha1(f"file|{key(path)}|{found}".encode()).hexdigest()
    return planned


def upgraded(saving: dict) -> dict:
    """A saving with the suffix of before (2026-12-23) as today's name."""
    if not isinstance(saving, dict) or not isinstance(saving.get("suffix"), str):
        return saving
    rest = {k: v for k, v in saving.items() if k != "suffix"}
    return {**rest, "name": NAME + saving["suffix"]} if saving["suffix"] else rest
