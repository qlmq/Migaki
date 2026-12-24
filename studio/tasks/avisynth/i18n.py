"""``tr`` for the copied AvsBatch screens (gui/): this folder's translations
(translations/<language>.json), then the app's. The task types use their own
``self.tr``, which is the same."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

_FOLDER = Path(__file__).resolve().parent
_tr: Callable[[str], str] | None = None


def tr(text: str) -> str:
    global _tr
    if _tr is None:     # made at the first use: after the app has loaded the language
        from studio.shell.i18n import translator

        _tr = translator(_FOLDER)
    return _tr(text)
