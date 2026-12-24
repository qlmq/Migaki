"""Choosing the kind of a task to add: the same panel as the preset and workflow lists
(``grouped_choice``: filter, categories | tasks, Organize), opened from the flow strip's
＋ button and a task's context menu instead of from a combo on the page.

Before the user arranges them (``data/task_groups.json``) the kinds are in the categories
their types name (``TaskType.category``).
"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtWidgets import QWidget

from studio.arrangement import UNSORTED, Arrangement
from studio.grouped_choice import HEADING_ROLE, GroupedCombo, arranged_items, fill_choices
from studio.paths import data_dir
from studio.shell.i18n import tr
from studio.taskkit.registry import REGISTRY


def _category(type_id: str) -> str:
    task_type = REGISTRY.get(type_id)
    return task_type.category if task_type and task_type.category else UNSORTED


def _label(category: str) -> str | None:
    """A category the task types name, in their translation."""
    task_type = next((t for t in REGISTRY.ordered() if t.category == category), None)
    return task_type.tr(category) if task_type else None


def task_arrangement() -> Arrangement:
    return Arrangement(data_dir() / "task_groups.json", _category, _label)


class TaskChooser(GroupedCombo):
    """Never shown itself: only its panel, at a place given with ``open_at``."""

    chosen = Signal(str)      # a task type's id

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.hide()
        self.set_arrangement(task_arrangement(), tr("Tasks"))
        self.arranged.connect(self.fill)
        self.activated.connect(lambda row: self.chosen.emit(self.itemData(row)))
        self.fill()

    def fill(self) -> None:
        types = {t.id: t for t in REGISTRY.ordered()}
        fill_choices(self, arranged_items(self.organizer.arrangement, {
            type_id: (t.tr(t.label), type_id, False) for type_id, t in types.items()}), None)
        for row in range(self.count()):
            task_type = types.get(self.itemData(row))
            if self.itemData(row, HEADING_ROLE) is None and task_type and task_type.description:
                self.setItemData(row, task_type.tr(task_type.description),
                                 Qt.ItemDataRole.ToolTipRole)

    def open_at(self, place: QRect) -> None:
        """Open the panel below ``place`` (global; above it when there is no room)."""
        self.fill()          # (nothing chosen from the last time)
        self.place = place
        self.showPopup()
