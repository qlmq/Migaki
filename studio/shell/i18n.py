"""Translations.

The app is written in English; ``tr(text)`` returns the translation of an
English source string from the chosen language's JSON file
(``{"_language": "<native name>", "<English>": "<translation>"}``), or the
text itself when there is none. Strings with values are translated as
templates first and filled in afterwards: ``tr("{count} selected").format(count=n)``.

The app's own strings are in ``studio/translations``. A task folder has its
own ``translations`` folder; ``translator(folder)`` gives a ``tr`` that looks
there first and then in the app's strings (shared words such as Input).

The language is chosen in Preferences and stored in window.ini; English is
the default. It applies from the next start. ``python -m studio.translation_check``
reports strings a translation lacks and entries no longer used.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

APP_TRANSLATIONS_DIR = Path(__file__).resolve().parents[1] / "translations"
DEFAULT_LANGUAGE = "en"
LANGUAGE_KEY = "_language"

_strings: dict[str, str] = {}
_language = DEFAULT_LANGUAGE
_folders: dict[Path, dict[str, str]] = {}


def tr(text: str) -> str:
    return _strings.get(text, text) if text else text


def languages() -> dict[str, str]:
    """Language code -> native name, English first (from the app's translations)."""
    found = {DEFAULT_LANGUAGE: "English"}
    for path in sorted(APP_TRANSLATIONS_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        found[path.stem] = str(data.get(LANGUAGE_KEY) or path.stem)
    return found


def read_translation(code: str, directory: Path = APP_TRANSLATIONS_DIR) -> dict[str, str]:
    path = directory / f"{code}.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return {k: v for k, v in data.items() if k != LANGUAGE_KEY and isinstance(v, str) and v}


def load(code: str) -> str | None:
    """Use language ``code`` for the app's strings; returns a problem
    description if it cannot be read (the app then stays in English)."""
    global _strings, _language
    _strings, _language = {}, DEFAULT_LANGUAGE
    _folders.clear()
    if not code or code == DEFAULT_LANGUAGE:
        return None
    try:
        _strings = read_translation(code)
    except (OSError, ValueError) as error:
        return f"{code}: {error}"
    _language = code
    _load_qt_translation(code)
    return None


def translator(folder: Path) -> Callable[[str], str]:
    """``tr`` for a task folder: its ``translations/<language>.json``, then the
    app's strings. A missing file means no strings of its own; an unreadable
    one raises (the task loader reports it)."""
    folder = folder.resolve()
    if folder not in _folders:
        own: dict[str, str] = {}
        path = folder / "translations" / f"{_language}.json"
        if _language != DEFAULT_LANGUAGE and path.is_file():
            own = read_translation(_language, path.parent)
        _folders[folder] = own

    def task_tr(text: str) -> str:
        if not text:
            return text
        strings = _folders.get(folder, {})
        return strings[text] if text in strings else tr(text)

    return task_tr


def _load_qt_translation(code: str) -> None:
    """Qt's own texts (Yes / No / Cancel buttons, edit menus) in the same language."""
    from PySide6.QtCore import QCoreApplication, QLibraryInfo, QTranslator

    app = QCoreApplication.instance()
    if app is None:
        return
    translator_ = QTranslator(app)
    if translator_.load(f"qtbase_{code}", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator_)


def current() -> str:
    return _language


def _settings():
    from studio.paths import window_settings

    return window_settings()


def saved_language() -> str:
    return str(_settings().value("language", DEFAULT_LANGUAGE) or DEFAULT_LANGUAGE)


def save_language(code: str) -> None:
    _settings().setValue("language", code)
