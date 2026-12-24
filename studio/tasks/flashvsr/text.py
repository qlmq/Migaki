"""The translator of this task folder, for modules that cannot take it as an
argument (options.py is shared with FlashVSR+'s Python, without Qt).

main.py installs the folder's translator; until then texts stay English.
"""

from __future__ import annotations

from typing import Callable

_translate: Callable[[str], str] = lambda text: text


def install(translate: Callable[[str], str]) -> None:
    global _translate
    _translate = translate


def tr(text: str) -> str:
    return _translate(text)
