"""Find the app's translatable strings and check the translation files.

    python -m studio.translation_check                   # the app and the folders in studio/tasks
    python -m studio.translation_check FOLDER...         # also these task folders
    python -m studio.translation_check --missing [CODE]  # the app's missing entries as JSON

Translatable strings are the string literals passed to ``tr`` (also
``self.tr`` and ``app_tr``, the app's ``tr`` in shared task code) or ``by_kind`` in the .py files, plus the English texts held as
data (status names, notes; in a task folder, the ``label``,
``description`` and ``category`` assigned in its classes, what its main.py's
``translatable_strings()`` returns, or the texts of its task.toml: label,
description, parameter labels, descriptions, placeholders and choice labels).
Only literals are found: pass the literal to ``tr`` itself, not an f-string
or a variable.

The app's strings (studio/ without studio/tasks/) are checked against
studio/translations. A task folder's strings are checked against its own
translations/<language>.json; strings the app already translates count as
translated there (a task's ``tr`` falls back to the app's strings).
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

STUDIO_DIR = Path(__file__).resolve().parent
_CALLS = {"tr", "app_tr", "by_kind"}
_CLASS_TEXTS = {"label", "description", "category"}
_FIELD = re.compile(r"\{(\w*)[^{}]*\}")


def _python_files(folder: Path, skip: Path | None = None) -> list[Path]:
    return sorted(p for p in folder.rglob("*.py") if skip is None or skip not in p.parents)


def _literal_strings(files: list[Path]) -> set[str]:
    found = set()
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if (isinstance(item, ast.Assign) and isinstance(item.value, ast.Constant)
                            and isinstance(item.value.value, str) and item.value.value
                            and any(getattr(t, "id", "") in _CLASS_TEXTS for t in item.targets)):
                        found.add(item.value.value)
            elif isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name in _CALLS:
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value:
                            found.add(arg.value)
    return found


def _data_strings() -> set[str]:
    from studio import job_panel
    from studio.jobs import job as job_module
    from studio.shell import preferences, theme

    from studio import tools
    from studio.taskkit import encoding, engine

    found = set(job_module.STATUS_LABELS.values())
    found.update(tool.description for tool in tools.APP_TOOLS)
    found.add(preferences.RESTART_NOTE)
    found |= encoding.texts() | {engine.AUDIO["label"], engine.AUDIO["description"]}
    for group, roles in theme.ROLE_GROUPS:     # Preferences > Colors
        found.add(group)
        found.update(label for _key, label in roles)
    found.update(theme.TRANSLATED_PRESETS)     # the built-in presets' names (the others: proper names)
    found.add(job_panel.MIXED_TEXT)
    return found


def source_strings() -> set[str]:
    files = _python_files(STUDIO_DIR, skip=STUDIO_DIR / "tasks")
    return {text for text in _literal_strings(files) | _data_strings() if text}


def task_folders() -> list[Path]:
    root = STUDIO_DIR / "tasks"
    return sorted(p for p in root.iterdir()
                  if p.is_dir() and ((p / "main.py").exists() or (p / "task.toml").exists()))


def _compare(name: str, sources: set[str], strings: dict[str, str],
             also_translated: set[str] = frozenset()) -> list[str]:
    found = [f"{name}: missing {text!r}" for text in sorted(sources - set(strings) - also_translated)]
    found += [f"{name}: unused {text!r}" for text in sorted(set(strings) - sources)]
    for text in sorted(sources & set(strings)):
        if sorted(_FIELD.findall(text)) != sorted(_FIELD.findall(strings[text])):
            found.append(f"{name}: fields of {text!r} differ in the translation")
    return found


def app_problems() -> list[str]:
    from studio.shell.i18n import APP_TRANSLATIONS_DIR, read_translation

    sources = source_strings()
    found = []
    for path in sorted(APP_TRANSLATIONS_DIR.glob("*.json")):
        try:
            strings = read_translation(path.stem)
        except (OSError, ValueError) as error:
            found.append(f"{path.name}: cannot read ({error})")
            continue
        found += _compare(path.name, sources, strings)
    return found


def _toml_strings(folder: Path) -> set[str]:
    import tomllib

    path = folder / "task.toml"
    if not path.exists():
        return set()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    found = {data.get("label", folder.name), data.get("description", "")}
    for parameter in data.get("parameters", []):
        found.update((parameter.get("label", parameter.get("name", "")),
                      parameter.get("description", ""), parameter.get("placeholder", ""),
                      parameter.get("group", "")))
        for choice in parameter.get("choices", []):
            found.add(choice if isinstance(choice, str) else str(choice.get("label", choice.get("value", ""))))
    return {text for text in found if isinstance(text, str) and text}


def task_folder_problems(folder: Path) -> list[str]:
    """Problems of one task folder's translations, for every language the app has."""
    from studio.shell.i18n import APP_TRANSLATIONS_DIR, read_translation

    sources = _literal_strings(_python_files(folder)) | _toml_strings(folder)
    if (folder / "main.py").exists():
        # Texts held as data: main.py's translatable_strings(), if it has one.
        from studio.taskkit.registry import import_main

        module = import_main(folder)
        hook = getattr(module, "translatable_strings", None)
        if hook is not None:
            sources |= set(hook())
        # The descriptions of the tools its task types use (shown in Preferences > Tools).
        classes = [getattr(module, "TASK_TYPE", None),
                   *getattr(module, "MORE_TASK_TYPES", {}).values()]
        for cls in classes:
            for item in getattr(cls, "required_tools", ()):
                if getattr(item, "description", ""):
                    sources.add(item.description)
                if getattr(item, "installer", None) is not None:
                    sources |= item.installer.texts()
    found = []
    for path in sorted(APP_TRANSLATIONS_DIR.glob("*.json")):
        code = path.stem
        name = f"{folder.name}/translations/{code}.json"
        own_path = folder / "translations" / f"{code}.json"
        try:
            own = read_translation(code, own_path.parent) if own_path.exists() else {}
        except (OSError, ValueError) as error:
            found.append(f"{name}: cannot read ({error})")
            continue
        found += _compare(name, sources, own, set(read_translation(code)))
    return found


def problems(extra_folders: list[Path] = ()) -> list[str]:
    found = app_problems()
    for folder in [*task_folders(), *extra_folders]:
        found += task_folder_problems(folder)
    return found


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if "--missing" in sys.argv:
        from studio.shell.i18n import APP_TRANSLATIONS_DIR, read_translation

        code = args[0] if args else "ja"
        have = read_translation(code) if (APP_TRANSLATIONS_DIR / f"{code}.json").exists() else {}
        missing = {text: "" for text in sorted(source_strings() - set(have))}
        print(json.dumps(missing, ensure_ascii=False, indent=2))
        return 0
    found = problems([Path(a) for a in args])
    for line in found:
        print("NG", line)
    print("translations OK" if not found else f"{len(found)} translation problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
