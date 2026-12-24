"""The AviSynth templates: named scripts, kept together in one file like the presets
(``data/tasks/avisynth/templates.json``: ``{"version": 1, "templates": [{"name", "text"[,
"renamed_from"]}]}``). There are no built-in ones.

A job (and a saved workflow) names its template and reads it when it runs, so a change to a
template reaches every job that uses it; a script edited in a job is that job's own. A
template that was renamed is still found by its former names (``renamed_from``), until
another one takes such a name.

``TemplateStore.current()`` is for reading (read again when the file changed); to change
something, load it afresh (``TemplateStore()``): each change is written at once.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from studio.data_files import set_aside

from .errors import JobError
from .storage import app_dir, load_json, save_json

VERSION = 1


@dataclass
class _Entry:
    name: str
    text: str
    renamed_from: list[str] = field(default_factory=list)


def _problem(data: dict) -> str:
    """Why the file's data cannot be used ("" = it can)."""
    if data.get("version") != VERSION:
        return f"version {data.get('version')!r}, not {VERSION}"
    if set(data) != {"version", "templates"} or not isinstance(data["templates"], list):
        return "not a list of templates"
    names: set[str] = set()
    for item in data["templates"]:
        if not isinstance(item, dict) or not {"name", "text"} <= set(item) <= {
                "name", "text", "renamed_from"} or not isinstance(item["name"], str) \
                or not isinstance(item["text"], str):
            return "a template is not {name, text}"
        former = item.get("renamed_from", [])
        if not isinstance(former, list) or not all(isinstance(n, str) for n in former):
            return "'renamed_from' is not a list of names"
        if not item["name"].strip() or item["name"] in names:
            return f"no name, or two templates named {item['name']!r}"
        names.add(item["name"])
    return ""


class TemplateStore:
    _shared: tuple[tuple, TemplateStore] | None = None

    @staticmethod
    def default_path() -> Path:
        return app_dir() / "templates.json"

    @classmethod
    def current(cls) -> TemplateStore:
        """A store to read, not to change: loaded again only when the file changed (the
        job list asks for every row it draws)."""
        path = cls.default_path()
        try:
            stat = path.stat()
            stamp = (str(path), stat.st_mtime_ns, stat.st_size)
        except OSError:
            stamp = (str(path), None, None)
        if cls._shared is None or cls._shared[0] != stamp:
            cls._shared = (stamp, cls(path))
        return cls._shared[1]

    def __init__(self, path: Path | None = None):
        self.path = path or self.default_path()
        self._entries: dict[str, _Entry] = {}
        data = load_json(self.path, {})
        if not data:
            return
        if problem := _problem(data):
            set_aside(self.path, problem)
            return
        self._entries = {item["name"]: _Entry(item["name"], item["text"],
                                              list(item.get("renamed_from", [])))
                         for item in data["templates"]}

    # -- reading ----------------------------------------------------------------------
    def names(self) -> list[str]:
        """All the names, sorted."""
        return sorted(self._entries, key=str.casefold)

    def find(self, name: str) -> str | None:
        """The present name of the template ``name`` (it may have been renamed), or None."""
        if name in self._entries:
            return name
        return next((e.name for e in self._entries.values() if name in e.renamed_from), None) \
            if name else None

    def text(self, name: str) -> str | None:
        """The template's script (``\\n`` line ends), or None without such a template."""
        found = self.find(name)
        return None if found is None else self._entries[found].text

    # -- changing ---------------------------------------------------------------------
    def save(self, name: str, text: str) -> None:
        """A new template, or a new text for the one with this name."""
        name = _checked(name)
        text = text.replace("\r\n", "\n")
        if name in self._entries:
            self._entries[name].text = text
        else:
            self._forget(name)
            self._entries[name] = _Entry(name, text)
        self._write()

    def rename(self, old: str, new: str) -> None:
        new = _checked(new)
        if new == old:
            return
        if new in self._entries:
            raise JobError(f"There is a template named '{new}' already.")
        entry = self._entries.pop(old)
        self._forget(new)
        entry.renamed_from = [n for n in entry.renamed_from if n != new] + [old]
        entry.name = new
        self._entries[new] = entry
        self._write()

    def delete(self, name: str) -> None:
        if self._entries.pop(name, None) is not None:
            self._write()

    def _forget(self, name: str) -> None:
        """``name`` is now another template's: no longer a former name of one."""
        for entry in self._entries.values():
            entry.renamed_from = [n for n in entry.renamed_from if n != name]

    def _write(self) -> None:
        save_json(self.path, {"version": VERSION, "templates": [
            {"name": e.name, "text": e.text,
             **({"renamed_from": e.renamed_from} if e.renamed_from else {})}
            for e in sorted(self._entries.values(), key=lambda e: e.name.casefold())]})
        TemplateStore._shared = None    # current() reads it again


def _checked(name: str) -> str:
    name = name.strip()
    if not name:
        raise JobError("A template needs a name.")
    return name
