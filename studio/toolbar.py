"""Which items the toolbar has, from left to right: chosen on Preferences > Toolbar
(shell/toolbar_page.py) or with a right click on an item, kept in window.ini.

Each item is known by a name; only gaps can be there more than once. What the items are
and do is the window's (main_window.py). An item with an icon can be shown without its label
("New jobs:" for the workflow list).
"""

from __future__ import annotations

from studio.paths import window_settings
from studio.shell.i18n import tr

SETTING = "toolbar"         # in window.ini
UNLABELED = "toolbar_unlabeled"     # the items shown without their label

SEPARATOR = "separator"
SPACE = "space"             # takes all the room there is: what follows is at the right
GAPS = (SEPARATOR, SPACE)

DEFAULT = ("add", "workflow", SEPARATOR, "start", "stop", SEPARATOR, "remove", "requeue", "skip",
           SPACE, "queue", SEPARATOR, "counts")
# The icon of each item (icons.py); those not here have none.
ICONS = {"add": "add", "start": "start", "stop": "stop", "remove": "remove",
         "requeue": "requeue", "skip": "skip", "duplicate": "duplicate", "workflow": "presets"}


def texts() -> dict[str, str]:
    """All items there can be, with what they are called."""
    return {
        SEPARATOR: tr("Separator"),
        SPACE: tr("Flexible space"),
        "add": tr("Add"),
        "workflow": tr("Workflow for new jobs"),
        "start": tr("Start"),
        "stop": tr("Stop"),
        "remove": tr("Remove"),
        "requeue": tr("Requeue"),
        "skip": tr("Skip"),
        "duplicate": tr("Duplicate"),
        "queue": tr("Queue state"),
        "counts": tr("Job counts and time left"),
    }


def known(items) -> list[str]:
    """``items`` without what is not one, or is there a second time."""
    names, found = texts(), []
    for item in items:
        if item in names and (item in GAPS or item not in found):
            found.append(item)
    return found


def load() -> list[str]:
    saved = window_settings().value(SETTING)
    # (never chosen: the default; chosen to be empty: empty)
    return list(DEFAULT) if saved is None else known(str(saved).split(" "))


def save(items: list[str]) -> None:
    _write(SETTING, None if list(items) == list(DEFAULT) else items)


def load_unlabeled() -> set[str]:
    return {name for name in str(window_settings().value(UNLABELED) or "").split() if name in ICONS}


def save_unlabeled(names: set[str]) -> None:
    _write(UNLABELED, sorted(names) or None)


def _write(key: str, names) -> None:
    """None: the default, which is not written down."""
    settings = window_settings()
    if names is None:
        settings.remove(key)
    else:
        settings.setValue(key, " ".join(names))
    settings.sync()
