"""Settings of the AviSynth task: tool paths, folders, the editor.

Copied from AvsBatch (``core/settings.py``, 2026-12-19). Differences: the tools
are the app's table (Preferences > Tools, studio/tools.py) shared with the
other tasks; the work folder is the app's job folder (``work_dir`` is set by the
task's run, never saved); the output folder, what happens when the output exists
and the accent color are the app's (not here).
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .errors import JobError
from studio import tools as app_tools
from studio.paths import default_work_root

from .storage import app_dir, load_json, save_json

# Built-in tools. An empty path means "search PATH for <name>".
BUILTIN_TOOLS: dict[str, str] = {
    "ffmpeg": "",
    "ffprobe": "",
    "dgindex": "",
}

# Fields not written to settings.json: the tools are the app's table (Preferences > Tools),
# the work folder is the running task's.
NOT_SAVED = frozenset({"tools", "work_dir"})


def _default_tools() -> dict[str, str]:
    return dict(BUILTIN_TOOLS)


@dataclass
class Settings:
    tools: dict[str, str] = field(default_factory=_default_tools)
    # The work folder's parent: set by the AviSynth task's run (its job folder); "" = the
    # app's job folders (the preview's: <job folders>\<job id>\avisynth). Not saved.
    work_dir: str = ""
    # New tasks start with these (the last ones chosen).
    default_template: str = ""
    default_video: str = ""          # a shared encoding preset (taskkit.encode_presets)
    default_audio: str | None = None   # None = the first audio preset, "" = no audio
    file_chapters: bool = True       # new jobs: a chapter at each input file's start
    # AviSynth plugin / script folders: every generated script calls AddAutoloadDir() for
    # them, in this order. [{"path": "C:\\...", "subfolders": false}, ...]
    autoload_dirs: list[dict] = field(default_factory=list)
    # The AVS editor: font family ("" = Cascadia Mono / Consolas), size, color scheme and
    # colors changed from the scheme (name -> "#rrggbb").
    editor_font: str = ""
    editor_font_size: int = 10
    editor_theme: str = ""    # a scheme of gui/code_editor.py THEMES; "": as the app's colors
    editor_colors: dict[str, str] = field(default_factory=dict)
    editor_autocomplete: bool = True    # suggest while typing (Ctrl+Space: always)
    # Behind the preview's frame: #rrggbb or "checker" (gray: unlike DVD black borders).
    preview_background: str = "#808080"

    # ---- persistence ---------------------------------------------------

    @staticmethod
    def path() -> Path:
        return app_dir() / "settings.json"

    @classmethod
    def load(cls) -> Settings:
        data = load_json(cls.path(), {})
        known = {f.name for f in fields(cls)} - NOT_SAVED
        settings = cls(**{k: v for k, v in data.items() if k in known})
        # The app's tool table (Preferences > Tools).
        settings.tools = {**BUILTIN_TOOLS, **app_tools.configured()}
        settings.autoload_dirs = [
            {"path": str(e.get("path", "")), "subfolders": bool(e.get("subfolders"))}
            for e in settings.autoload_dirs if isinstance(e, dict)]
        return settings

    def save(self) -> None:
        data = {k: v for k, v in asdict(self).items() if k not in NOT_SAVED}
        save_json(self.path(), data)

    # ---- resolved values -----------------------------------------------

    def work_root(self) -> Path:
        return Path(os.path.expandvars(self.work_dir)) if self.work_dir else default_work_root()

    def autoload_folders(self) -> tuple[list[Path], list[str]]:
        """The folders to AddAutoloadDir (subfolders expanded, hidden ones such as .git
        skipped), and the configured folders that do not exist."""
        folders: list[Path] = []
        missing: list[str] = []
        for entry in self.autoload_dirs:
            text = os.path.expandvars(str(entry.get("path", "")).strip().strip('"'))
            if not text:
                continue
            root = Path(text)
            if not root.is_dir():
                missing.append(text)
                continue
            found = [root]
            if entry.get("subfolders"):
                for parent, dirs, _ in os.walk(root):
                    dirs[:] = sorted((d for d in dirs if not d.startswith(".")), key=str.lower)
                    found += [Path(parent) / d for d in dirs]
            folders += [f for f in found if f not in folders]
        return folders, missing

    def tool_path(self, name: str) -> str:
        """The executable for a tool (the app's table, studio/tools.py); raises JobError
        if it cannot be found."""
        path, where, _ = app_tools.found(name, paths=self.tools)
        if path is None:   # (the words of the app's check before a job starts: jobs/checks.py)
            if where == app_tools.MISSING:
                raise JobError(f"{name} is not where its path says: {self.tools[name]} "
                               f"(Preferences > Tools)")
            raise JobError(f"{name} is not found: set its path in Preferences > Tools")
        return path
