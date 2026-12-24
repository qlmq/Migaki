"""The user's categories and order for a list of named things (presets, workflows).

Kept apart from the things themselves, one file per list (``<name>_groups.json`` in
data/ or a task's data folder): ``{"version": 1, "groups": [{"name": ..., "items":
[...]}]}``, the categories in their order, each with its items' names in their order.
Built-in items are arranged like the user's own. The category "" (``UNSORTED``) holds
what is in no category and is always last.

Names the file does not have (new built-ins, everything before the user arranged the
list) go to the category ``default`` gives them, made after the user's own if needed.
Those categories are keys in English, saved as they are whatever the language; ``label``
(else ``grouped_choice.category_label``'s table) shows them translated, so switching the
language does not split a category in two. The user's own categories are shown as named;
names the file has but the list no longer does are left out. A file this version
cannot read is set aside (``data_files``) and the defaults used.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from studio.data_files import read_json, set_aside, write_json

VERSION = 1
UNSORTED = ""

Groups = list[tuple[str, list[str]]]


class _Notifier(QObject):
    changed = Signal(str)     # the file's path: every list shown from it fills again


notifier = _Notifier()


class Arrangement:
    def __init__(self, path: Path, default: Callable[[str], str] | None = None,
                 label: Callable[[str], str | None] | None = None):
        self.path = Path(path)
        self.default = default or (lambda _name: UNSORTED)
        self.label = label        # a category's shown name (None: not one of its own)

    # -- reading ------------------------------------------------------------------------
    def _stored(self) -> Groups | None:
        data = read_json(self.path, None)
        if data is None:
            return None
        problem = _problem(data)
        if problem:
            set_aside(self.path, problem)
            return None
        return [(group["name"], list(group["items"])) for group in data["groups"]]

    def groups(self, names: Iterable[str]) -> Groups:
        """Every name once, in its category and order; the categories in their order
        (empty ones too), the unsorted one last (also when empty)."""
        names = list(dict.fromkeys(names))
        present = set(names)
        groups: Groups = []
        placed: set[str] = set()
        for category, items in self._stored() or []:
            kept = [n for n in items if n in present and n not in placed]
            placed.update(kept)
            groups.append((category, kept))
        for name in names:
            if name in placed:
                continue
            category = self.default(name) or UNSORTED
            group = next((g for g in groups if g[0] == category), None)
            if group is None:
                group = (category, [])
                groups.append(group)
            group[1].append(name)
        unsorted = [g for g in groups if g[0] == UNSORTED]
        items = [n for g in unsorted for n in g[1]]
        return [g for g in groups if g[0] != UNSORTED] + [(UNSORTED, items)]

    # -- changing -----------------------------------------------------------------------
    def save(self, groups: Groups) -> None:
        unsorted = [n for c, items in groups if c == UNSORTED for n in items]
        ordered = [(c, items) for c, items in groups if c != UNSORTED] + [(UNSORTED, unsorted)]
        write_json(self.path, {"version": VERSION, "groups": [
            {"name": c, "items": list(items)} for c, items in ordered]})
        notifier.changed.emit(str(self.path))

    def place(self, name: str, near: str, names: Iterable[str]) -> None:
        """A newly saved item: at the end of the category of ``near`` (the item it was
        saved from) when the user put it there (not where ``default`` puts it: a preset
        saved from a built-in one stays out of Built-in); else where ``default`` puts it."""
        names = list(names)
        if name in names:        # (replaced: it keeps its place)
            return
        groups = self.groups(names)
        for category, items in groups:
            if near in items and category not in (self.default(near), self.default(name)):
                items.append(name)
                self.save(groups)
                return


def _problem(data) -> str:
    if not isinstance(data, dict) or set(data) != {"version", "groups"}:
        return "not an arrangement"
    if data["version"] != VERSION:
        return f"version {data['version']!r}, not {VERSION}"
    groups = data["groups"]
    if not isinstance(groups, list):
        return "'groups' is not a list"
    seen: set[str] = set()
    for group in groups:
        if not isinstance(group, dict) or set(group) != {"name", "items"} \
                or not isinstance(group["name"], str) or not isinstance(group["items"], list) \
                or not all(isinstance(n, str) for n in group["items"]):
            return "a group is not {name, items}"
        if group["name"] in seen:
            return f"two groups named {group['name']!r}"
        seen.add(group["name"])
    return ""
