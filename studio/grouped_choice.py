"""Choosing from a long list in categories: a combo whose list is a panel with the
categories on the left and their items on the right (``GroupedCombo``), and the dialog
that arranges them (``ArrangeDialog``: categories, order; for workflows also rename and
delete).

A combo is filled as before (``fill_choices``): rows before the first heading
are shown above the two panes (choices such as "Same as the app"); each
``PresetHeading`` starts a category. The combo keeps its signals: hovering an item
emits ``highlighted``, choosing one closes the panel (``popup_hidden``) and then emits
``activated``. A combo given an ``Organizer`` has an Organize button in its panel, and
emits ``arranged`` whenever that list's arrangement changes (from any window): its owner
fills it again.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QIconEngine, QKeyEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
    QToolButton, QVBoxLayout, QWidget,
)

from studio import icons
from studio.arrangement import UNSORTED, Arrangement, notifier
from studio.shell import theme
from studio.shell.i18n import tr

HEADING_ROLE = Qt.ItemDataRole.UserRole + 41     # a heading row: its category ("" = unsorted)
INDEX_ROLE = Qt.ItemDataRole.UserRole + 42       # a panel row: the combo's row
ALL = -1
REOPEN_GUARD_SECONDS = 0.3   # a press on the combo that closed its panel does not open it again


class PresetHeading(str):
    """An item of ``fill_choices`` that is a heading over the items after it (it cannot be
    chosen). ``key``: its category in an ``Arrangement`` (the text when not given)."""

    key: str

    def __new__(cls, text: str, key: str | None = None):
        heading = super().__new__(cls, text)
        heading.key = text if key is None else key
        return heading


# -- filling a combo (presets, schemes, workflows) ---------------------------------------
def built_in_tip() -> str:
    return tr("Padlock: built-in preset, cannot be overwritten or deleted")


SWATCH_ICON = QSize(40, 16)   # the swatch, a gap, the padlock


class _SwatchEngine(QIconEngine):
    """A preset's colors as a small swatch (a background with three dots), then the padlock
    of a built-in preset; the padlock is drawn in the theme's colors when shown."""

    def __init__(self, colors: tuple[str, ...], lock: QIcon | None):
        super().__init__()
        self.colors, self.lock = colors, lock

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        unit = rect.height() / SWATCH_ICON.height()
        background, *dots = self.colors
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(rect.x() + unit / 2, rect.y() + 2.5 * unit, 23 * unit, 11 * unit)
        painter.setPen(QPen(QColor(128, 128, 128, 170), unit))
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(box, 2 * unit, 2 * unit)
        painter.setPen(Qt.PenStyle.NoPen)
        for index, color in enumerate(dots[:3]):
            painter.setBrush(QColor(color))
            painter.drawEllipse(QRectF(box.x() + (2 + 6.5 * index) * unit, box.y() + 2.5 * unit,
                                       6 * unit, 6 * unit))
        painter.restore()
        if self.lock is not None:
            self.lock.paint(painter, QRect(round(rect.x() + 27 * unit), round(rect.y() + 2 * unit),
                                           round(12 * unit), round(12 * unit)), mode=mode)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        return self.scaledPixmap(size, mode, state, 1.0)

    def scaledPixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State,
                     scale: float) -> QPixmap:
        pixmap = QPixmap(size * scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, pixmap.rect(), mode, state)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        return pixmap

    def clone(self) -> QIconEngine:
        return _SwatchEngine(self.colors, self.lock)


def fill_choices(combo: QComboBox, items, current, lock: QIcon | None = None) -> None:
    """Fill a combo with presets or schemes: items are (shown text, data, built in[, swatch
    colors]) or a ``PresetHeading``; swatch colors: the background, then up to three colors
    shown as dots on it. ``lock``: the icon of a built-in item (none: no mark). ``current``:
    the data to show (no row matches: blank). Signals blocked meanwhile."""
    items = list(items)
    swatches = any(not isinstance(item, PresetHeading) and len(item) > 3 for item in items)
    headings = any(isinstance(item, PresetHeading) for item in items)
    combo.blockSignals(True)
    combo.clear()
    if swatches:
        combo.setIconSize(SWATCH_ICON if lock is not None else QSize(26, SWATCH_ICON.height()))
    combo.setMaxVisibleItems(24 if headings else 10)
    for item in items:
        if isinstance(item, PresetHeading):
            if combo.count():
                combo.insertSeparator(combo.count())
            combo.addItem(str(item))
            combo.setItemData(combo.count() - 1, item.key, HEADING_ROLE)
            row = combo.model().item(combo.count() - 1)
            row.setFlags(Qt.ItemFlag.NoItemFlags)
            font = QFont(combo.font())
            font.setBold(True)
            row.setFont(font)
            continue
        text, data, built_in, *colors = item
        mark = lock if built_in else None
        if colors:
            icon = QIcon(_SwatchEngine(tuple(colors[0]), mark))
        else:
            icon = mark or QIcon()
        combo.addItem(icon, text, data)
        if built_in and lock is not None:
            combo.setItemData(combo.count() - 1, built_in_tip(), Qt.ItemDataRole.ToolTipRole)
    combo.setCurrentIndex(combo.findData(current) if current is not None else -1)
    combo.blockSignals(False)


BUILT_IN = "Built-in"            # the default categories' keys (saved in English)
OWN = "Your presets"
LIGHT = "Light colors"
DARK = "Dark colors"


def category_label(category: str, arrangement: Arrangement | None = None) -> str:
    """A category's shown name: the default ones translated, the user's own as named."""
    if category == UNSORTED:
        return tr("Uncategorized")
    shown = arrangement.label(category) if arrangement and arrangement.label else None
    return shown or {BUILT_IN: tr("Built-in"), OWN: tr("Your presets"),
                     LIGHT: tr("Light colors"), DARK: tr("Dark colors")}.get(category, category)


def preset_arrangement(path, built_in) -> Arrangement:
    """The categories of a list of presets; before the user arranges them, the built-in
    ones (names in ``built_in``) under Built-in and the user's own unsorted."""
    return Arrangement(path, lambda name: BUILT_IN if name in built_in else UNSORTED)


def arranged_items(arrangement: Arrangement, items: dict[str, tuple], top=()) -> list:
    """``fill_choices`` items in the arrangement's categories: ``items`` maps each name to
    its item (in their natural order: the order the defaults keep); ``top`` comes first,
    in no category. Empty categories are left out."""
    out = list(top)
    for category, names in arrangement.groups(items):
        if names:
            out += [PresetHeading(category_label(category, arrangement), category),
                    *(items[name] for name in names)]
    return out


@dataclass
class Organizer:
    """What ``ArrangeDialog`` arranges. ``entries``: (name, shown text, icon) of every item
    in its natural order. Optional, for lists whose items it may change at once
    (workflows): ``rename`` (old, new) → an error to show or "", ``delete`` (parent, name)
    → deleted (it asks), ``describe`` (name) → its details; ``editable`` (name): rename /
    delete allowed."""

    arrangement: Arrangement
    title: str
    entries: Callable[[], list[tuple[str, str, QIcon]]]
    rename: Callable[[str, str], str] | None = None
    delete: Callable[[QWidget, str], bool] | None = None
    describe: Callable[[str], str] | None = None
    editable: Callable[[str], bool] = lambda _name: True


class GroupedCombo(QComboBox):
    popup_hidden = Signal()     # the panel closed (before ``activated`` of a choice)
    arranged = Signal()         # the arrangement changed: fill again
    organized = Signal()        # its Organize dialog closed (items may be renamed / deleted)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.organizer: Organizer | None = None
        self.place: QRect | None = None     # where the panel opens (global; None: this combo)
        self._panel: _ChoicePanel | None = None
        self._closed_by_press = 0.0     # when a press on this combo closed the panel
        notifier.changed.connect(self._file_changed)

    def set_arrangement(self, arrangement: Arrangement, title: str, **hooks) -> None:
        """Arrange this list with ``arrangement`` (its items: this combo's)."""
        self.organizer = Organizer(arrangement, title, self.entries, **hooks)

    def entries(self) -> list[tuple[str, str, QIcon]]:
        _top, groups = model_groups(self)
        return [(self.itemData(i), self.itemText(i), self.itemIcon(i))
                for _title, _key, rows in groups for i in rows]

    def showPopup(self) -> None:
        if self.count() == 0 or self.popup_visible():
            return
        if time.monotonic() - self._closed_by_press < REOPEN_GUARD_SECONDS:
            self._closed_by_press = 0.0         # (that press, passed on: it only closes)
            return
        self._panel = _ChoicePanel(self)
        self._panel.popup()

    def hidePopup(self) -> None:
        if self._panel is not None:
            self._panel.close()
        else:
            super().hidePopup()

    def opened_from(self) -> QRect:
        """What the panel opens at and what closes it when pressed again (global)."""
        return self.place or QRect(self.mapToGlobal(QPoint(0, 0)), self.size())

    def popup_visible(self) -> bool:
        return self._panel is not None and self._panel.isVisible()

    def panel(self) -> _ChoicePanel | None:
        return self._panel

    def _panel_hidden(self) -> None:
        self._panel = None
        self.popup_hidden.emit()

    def _file_changed(self, path: str) -> None:
        if self.organizer is not None and str(self.organizer.arrangement.path) == path:
            self.arranged.emit()

    def organize(self, category: str | None = None) -> None:
        if self.organizer is not None:
            ArrangeDialog(self.window(), self.organizer, category, self.iconSize()).exec()
            self.organized.emit()


def model_groups(combo: QComboBox) -> tuple[list[int], list[tuple[str, str, list[int]]]]:
    """The combo's rows before any heading, and (heading text, category, rows) of each
    heading (separators left out)."""
    top: list[int] = []
    groups: list[tuple[str, str, list[int]]] = []
    for row in range(combo.count()):
        key = combo.itemData(row, HEADING_ROLE)
        if key is not None:
            groups.append((combo.itemText(row), key, []))
        elif combo.itemData(row, Qt.ItemDataRole.AccessibleDescriptionRole) == "separator":
            continue
        elif groups:
            groups[-1][2].append(row)
        else:
            top.append(row)
    return top, groups


class NameDialog(QDialog):
    """The name to save something under: typed, or one of ``items`` (``fill_choices``
    items, in their categories) picked from the same panel as the lists (to replace it).
    ``current``: the name shown first (None: empty). ``organizer``: that of the list the
    items come from (all its items, not only these), for the panel's Organize button, like
    on every other list; ``refresh`` gives the items again after organizing."""

    def __init__(self, parent: QWidget | None, title: str, label: str, items, current: str | None,
                 organizer: Organizer | None = None, refresh: Callable[[], list] | None = None):
        super().__init__(parent)
        self._refresh = refresh
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(label, self))
        self.combo = GroupedCombo(self)
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo.setCompleter(None)       # (it would complete headings too)
        self.combo.setMinimumWidth(360)
        fill_choices(self.combo, items, current)
        if self.combo.currentIndex() < 0:
            self.combo.setEditText("")
        self.combo.lineEdit().selectAll()
        self.combo.organizer = organizer
        self.combo.organized.connect(self._fill_again)
        layout.addWidget(self.combo)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _fill_again(self) -> None:
        """After organizing: the items in their new categories, the name kept."""
        if self._refresh is None:
            return
        text = self.combo.currentText()
        fill_choices(self.combo, self._refresh(), None)
        row = next((r for r in range(self.combo.count())
                    if self.combo.itemData(r, HEADING_ROLE) is None
                    and self.combo.itemText(r) == text), -1)
        self.combo.setCurrentIndex(row)
        if row < 0:
            self.combo.setEditText(text)

    def name(self) -> str:
        """The item's data when its text is shown, else the text typed."""
        text = self.combo.currentText().strip()
        row = self.combo.currentIndex()
        if row >= 0 and self.combo.itemText(row) == self.combo.currentText():
            return self.combo.itemData(row)
        return text


def ask_name(parent: QWidget | None, title: str, label: str, items, current: str | None,
             organizer: Organizer | None = None,
             refresh: Callable[[], list] | None = None) -> str | None:
    """``NameDialog``'s name; None: canceled or empty."""
    dialog = NameDialog(parent, title, label, items, current, organizer, refresh)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    name = dialog.name()
    dialog.deleteLater()
    return name if accepted and name else None


# -- the panel ------------------------------------------------------------------------------
class _ChoicePanel(QFrame):
    """[filter] [Organize] / the rows before any heading / categories | items."""

    def __init__(self, combo: GroupedCombo):
        super().__init__(combo, Qt.WindowType.Popup)
        self.combo = combo
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._closed = False
        self.top, groups = model_groups(combo)
        if not groups:          # no headings: one plain list
            self.top = []
        self.groups = [g for g in groups if g[2]]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        self.filter = QLineEdit(self)
        self.filter.setPlaceholderText(tr("Filter by name"))
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._filtered)
        self.filter.installEventFilter(self)
        top_row = QHBoxLayout()
        top_row.setSpacing(4)
        top_row.addWidget(self.filter, 1)
        self.organize_button: QToolButton | None = None
        if combo.organizer is not None:
            self.organize_button = icons.tool_button(self, "presets", tr("Organize..."),
                                                     self._organize)
            top_row.addWidget(self.organize_button)
        layout.addLayout(top_row)
        self.top_list = self._list() if self.top else None
        if self.top_list is not None:
            layout.addWidget(self.top_list)
        panes = QHBoxLayout()
        panes.setSpacing(4)
        self.categories: QListWidget | None = None
        if self.groups:
            self.categories = QListWidget(self)
            self.categories.setFixedWidth(180)
            self.categories.addItem(QListWidgetItem(tr("All")))
            self.categories.item(0).setData(INDEX_ROLE, ALL)
            for number, (title, _key, rows) in enumerate(self.groups):
                item = QListWidgetItem(title)
                item.setData(INDEX_ROLE, number)
                item.setToolTip(f"{title} ({len(rows)})")
                self.categories.addItem(item)
            self.categories.currentRowChanged.connect(lambda _row: self._show_items())
            panes.addWidget(self.categories)
        self.items = self._list()
        panes.addWidget(self.items, 1)
        layout.addLayout(panes, 1)

    def _list(self) -> QListWidget:
        view = QListWidget(self)
        view.setMouseTracking(True)
        view.setIconSize(self.combo.iconSize())
        view.setUniformItemSizes(True)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.itemEntered.connect(lambda item: item.flags() & Qt.ItemFlag.ItemIsEnabled
                                 and view.setCurrentItem(item))
        view.currentItemChanged.connect(self._hovered)
        view.itemClicked.connect(self._clicked)
        return view

    # -- showing ----------------------------------------------------------------------------
    def popup(self) -> None:
        current = self.combo.currentIndex()
        group = next((n for n, g in enumerate(self.groups) if current in g[2]), ALL)
        self.blockSignals(True)
        if self.categories is not None:
            self.categories.blockSignals(True)
            self.categories.setCurrentRow(group + 1)
            self.categories.blockSignals(False)
        self._fill_top()
        self._show_items(select=current)
        self.blockSignals(False)
        self._place()
        self.show()
        self.filter.setFocus()
        item = self._item_of(self.items, current)
        if item is not None:
            self.items.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _place(self) -> None:
        combo = self.combo
        row = max(self.items.sizeHintForRow(0), combo.fontMetrics().height() + 6)
        rows = sum(len(g[2]) + 1 for g in self.groups) + (0 if self.groups else len(
            [r for r in range(combo.count()) if r not in self.top]))
        height = min(max(rows, 6), 18) * row + self.filter.sizeHint().height() + 40
        if self.top_list is not None:
            height += self.top_list.height() + 4
        if combo.organizer is not None:
            height += 34
        place = combo.opened_from()
        width = max(place.width(), 560 if self.groups else 320)
        screen = (QApplication.screenAt(place.center()) or combo.screen()).availableGeometry()
        x = min(max(place.x(), screen.left()), screen.right() - width)
        y = place.y() + place.height()
        if y + height > screen.bottom():
            y = max(screen.top(), place.y() - height)
        self.setGeometry(x, y, width, min(height, screen.height()))

    def _fill_top(self) -> None:
        view = self.top_list
        if view is None:
            return
        text = self.filter.text().casefold()
        view.clear()
        for row in self.top:
            if text in self.combo.itemText(row).casefold():
                view.addItem(self._row_item(row))
        view.setVisible(view.count() > 0)
        view.setFixedHeight(view.count() * max(view.sizeHintForRow(0), 1) + 2 * view.frameWidth())

    def _row_item(self, row: int) -> QListWidgetItem:
        combo = self.combo
        item = QListWidgetItem(combo.itemIcon(row), combo.itemText(row))
        item.setData(INDEX_ROLE, row)
        tip = combo.itemData(row, Qt.ItemDataRole.ToolTipRole)
        if tip:
            item.setToolTip(tip)
        if not combo.model().flags(combo.model().index(row, 0)) & Qt.ItemFlag.ItemIsEnabled:
            item.setFlags(Qt.ItemFlag.NoItemFlags)      # shown, not to be chosen
        return item

    def _show_items(self, select: int | None = None) -> None:
        view = self.items
        text = self.filter.text().casefold()
        if select is None and view.currentItem() is not None:
            select = view.currentItem().data(INDEX_ROLE)
        chosen = self.categories.currentItem().data(INDEX_ROLE) \
            if self.categories is not None and self.categories.currentItem() else ALL
        view.blockSignals(True)
        view.clear()
        if self.groups:
            shown = self.groups if chosen == ALL else [self.groups[chosen]]
            for title, _key, rows in shown:
                rows = [r for r in rows if text in self.combo.itemText(r).casefold()]
                if not rows:
                    continue
                if chosen == ALL:
                    heading = QListWidgetItem(title)
                    heading.setFlags(Qt.ItemFlag.NoItemFlags)
                    font = QFont(view.font())
                    font.setBold(True)
                    heading.setFont(font)
                    view.addItem(heading)
                for row in rows:
                    view.addItem(self._row_item(row))
        else:
            for row in range(self.combo.count()):
                if row not in self.top and self.combo.itemData(
                        row, Qt.ItemDataRole.AccessibleDescriptionRole) != "separator" \
                        and text in self.combo.itemText(row).casefold():
                    view.addItem(self._row_item(row))
        item = self._item_of(view, select) or next(
            (view.item(i) for i in range(view.count())
             if view.item(i).flags() & Qt.ItemFlag.ItemIsEnabled), None)
        view.setCurrentItem(item)
        view.blockSignals(False)

    @staticmethod
    def _item_of(view: QListWidget, row: int | None) -> QListWidgetItem | None:
        if row is None:
            return None
        return next((view.item(i) for i in range(view.count())
                     if view.item(i).data(INDEX_ROLE) == row), None)

    def _filtered(self, text: str) -> None:
        if text and self.categories is not None and self.categories.currentRow() != 0:
            self.categories.blockSignals(True)
            self.categories.setCurrentRow(0)        # a filter looks in every category
            self.categories.blockSignals(False)
        self._fill_top()
        self._show_items()

    # -- choosing ---------------------------------------------------------------------------
    def _hovered(self, item: QListWidgetItem | None, _previous=None) -> None:
        if not self._closed and item is not None and item.data(INDEX_ROLE) is not None:
            self.combo.highlighted.emit(item.data(INDEX_ROLE))

    def _clicked(self, item: QListWidgetItem) -> None:
        if item.flags() & Qt.ItemFlag.ItemIsEnabled and item.data(INDEX_ROLE) is not None:
            self.choose(item.data(INDEX_ROLE))

    def choose(self, row: int) -> None:
        """As the combo's own list: closed first (``popup_hidden``), then ``activated``."""
        combo = self.combo
        self.close()
        selection = combo.view().selectionModel()
        selection.blockSignals(True)        # (no ``highlighted`` from the combo's own list)
        combo.setCurrentIndex(row)
        selection.blockSignals(False)
        combo.activated.emit(row)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.filter and isinstance(event, QKeyEvent) \
                and event.type() == QKeyEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                QApplication.sendEvent(self.items, QKeyEvent(event.type(), key, event.modifiers()))
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                item = self.items.currentItem()
                if item is None and self.top_list is not None and self.top_list.count():
                    item = self.top_list.item(0)
                if item is not None:
                    self._clicked(item)
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event) -> None:
        """A press outside closes the panel (Qt); one on the combo only closes it, as the
        combo's own list does (Qt would pass it on to the combo, which opens it again)."""
        if not self.rect().contains(event.position().toPoint()):
            if self.combo.opened_from().contains(event.globalPosition().toPoint()):
                self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
                self.combo._closed_by_press = time.monotonic()
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if not self._closed:
            self._closed = True
            self.combo._panel_hidden()

    def _organize(self) -> None:
        category = None
        if self.categories is not None and self.categories.currentRow() > 0:
            category = self.groups[self.categories.currentRow() - 1][1]
        combo = self.combo
        self.close()
        QTimer.singleShot(0, lambda: combo.organize(category))


# -- arranging ------------------------------------------------------------------------------
class _ReorderList(QListWidget):
    """A list whose rows are dragged into a new order: the drop is not left to Qt (which
    would put a row dropped on another in its place); ``reordered`` gives the dragged rows
    and the row they go before, and the owner fills the list again. A list given
    ``items_view`` also takes that list's rows dropped on one of its rows
    (``items_dropped``: that row)."""

    reordered = Signal(list, int)
    items_dropped = Signal(int)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.items_view: QListWidget | None = None
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDropIndicatorShown(True)

    def insert_row(self, point: QPoint) -> int:
        """The row a drop at ``point`` goes before (between rows: no row is dropped on)."""
        index = self.indexAt(point)
        if not index.isValid():
            return self.count()
        return index.row() + (point.y() > self.visualRect(index).center().y())

    def _kind(self, event) -> str:
        if event.source() is self:
            return "self"
        if self.items_view is not None and event.source() is self.items_view:
            return "items"
        return ""

    def dragEnterEvent(self, event) -> None:
        if self._kind(event):
            event.setDropAction(Qt.DropAction.CopyAction)   # (the source keeps its rows)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        kind = self._kind(event)
        row = self.indexAt(event.position().toPoint()).row()
        if kind == "self" or (kind == "items" and row >= 0 and row != self.currentRow()):
            if kind == "self":
                super().dragMoveEvent(event)    # (the line between rows)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        kind = self._kind(event)
        point = event.position().toPoint()
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.drop(kind, point)
        self.viewport().update()

    def drop(self, kind: str, point: QPoint) -> None:
        if kind == "self":
            rows = sorted(index.row() for index in self.selectedIndexes())
            at = self.insert_row(point)
            if rows:
                QTimer.singleShot(0, lambda: self.reordered.emit(rows, at))
        elif kind == "items":
            row = self.indexAt(point).row()
            if row >= 0:
                QTimer.singleShot(0, lambda: self.items_dropped.emit(row))


class ArrangeDialog(QDialog):
    """Categories | items, and the current item's details under them. Every change is saved
    at once."""

    DETAIL_LINES = 6    # the details' height at least (a workflow of 4 tasks and its suffix)

    def __init__(self, parent: QWidget | None, organizer: Organizer, category: str | None = None,
                 icon_size: QSize | None = None):
        super().__init__(parent)
        self.organizer = organizer
        self.setWindowTitle(tr("Organize: {title}").format(title=organizer.title))
        self.resize(680, 560 if organizer.describe else 460)
        layout = QVBoxLayout(self)
        panes = QHBoxLayout()

        left = QVBoxLayout()
        left.setSpacing(2)
        left.addWidget(QLabel(tr("Categories"), self))
        self.categories = _ReorderList(self)
        self.categories.currentRowChanged.connect(lambda _row: self._fill_items())
        self.categories.reordered.connect(self._categories_reordered)
        self.categories.items_dropped.connect(self._dropped_on)
        left.addWidget(self.categories, 1)
        self.category_buttons = icons.button_row(self, (
            ("new", tr("New category..."), self._new_category),
            ("rename", tr("Rename the category..."), self._rename_category),
            ("delete", tr("Delete the category"), self._delete_category),
            ("up", tr("Move up"), lambda: self._move_category(-1)),
            ("down", tr("Move down"), lambda: self._move_category(1))))
        left.addLayout(self.category_buttons)
        panes.addLayout(left, 2)

        middle = QVBoxLayout()
        middle.setSpacing(2)
        middle.addWidget(QLabel(organizer.title, self))
        self.items = _ReorderList(self)
        self.items.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        if icon_size is not None:
            self.items.setIconSize(icon_size)
        self.items.reordered.connect(self._items_reordered)
        self.items.currentRowChanged.connect(lambda _row: self._show_details())
        self.items.itemSelectionChanged.connect(self._update_buttons)
        self.categories.items_view = self.items
        middle.addWidget(self.items, 1)
        # Icons only, in the categories' order (rename, delete, up, down), then the moves
        # (to a category, by name) a little apart from up and down.
        buttons = self.item_buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(2)
        self.rename_button = self.delete_button = None
        if organizer.rename is not None:
            self.rename_button = icons.tool_button(self, "rename", tr("Rename..."), self._rename_item)
        if organizer.delete is not None:
            self.delete_button = icons.tool_button(self, "delete", tr("Delete"), self._delete_item)
        self.up_button = icons.tool_button(self, "up", tr("Move up"), lambda: self._move_items(-1))
        self.down_button = icons.tool_button(self, "down", tr("Move down"),
                                             lambda: self._move_items(1))
        self.move_menu = QMenu(self)
        self.move_menu.aboutToShow.connect(self._fill_move_menu)
        self.move_button = icons.tool_button(self, "move_to", tr("Move to a category"),
                                             menu=self.move_menu)
        self.sort_button = icons.tool_button(self, "sort", tr("Sort this category by name"),
                                             self._sort)
        for button in (self.rename_button, self.delete_button, self.up_button, self.down_button):
            if button is not None:
                buttons.addWidget(button)
        buttons.addSpacing(8)
        buttons.addWidget(self.move_button)
        buttons.addWidget(self.sort_button)
        buttons.addStretch(1)
        middle.addLayout(buttons)
        panes.addLayout(middle, 3)
        layout.addLayout(panes, 1)

        # The current item's details (a workflow's tasks), under both lists: their lines
        # are as wide as a task's summary.
        self.details: QLabel | None = None
        if organizer.describe is not None:
            self.details = QLabel(self)
            self.details.setWordWrap(True)
            self.details.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.details.setFrameShape(QFrame.Shape.StyledPanel)
            self.details.setMargin(4)
            lines = self.DETAIL_LINES * self.details.fontMetrics().lineSpacing()
            self.details.setMinimumHeight(lines + 2 * (4 + self.details.frameWidth()))
            layout.addWidget(self.details)

        bottom = QHBoxLayout()
        hint = QLabel(tr("Drag items to reorder them, or onto a category to move them there."), self)
        theme.muted(hint)
        bottom.addWidget(hint, 1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        close.rejected.connect(self.reject)
        bottom.addWidget(close)
        layout.addLayout(bottom)

        self._load()
        row = next((n for n, (c, _i) in enumerate(self.groups) if c == category), 0)
        self._fill_categories(row)

    # -- state ------------------------------------------------------------------------------
    def _load(self) -> None:
        entries = self.organizer.entries()
        self.info = {name: (text, icon) for name, text, icon in entries}
        self.groups: list[tuple[str, list[str]]] = [
            (c, list(items)) for c, items in self.organizer.arrangement.groups(self.info)]

    def _save(self) -> None:
        self.organizer.arrangement.save([(c, list(items)) for c, items in self.groups])

    def _category(self) -> int:
        return max(0, min(self.categories.currentRow(), len(self.groups) - 1))

    def _selected(self) -> list[str]:
        return [item.data(INDEX_ROLE) for item in self.items.selectedItems()]

    # -- showing ----------------------------------------------------------------------------
    def _fill_categories(self, row: int) -> None:
        view = self.categories
        view.blockSignals(True)
        view.clear()
        for category, items in self.groups:
            item = QListWidgetItem(
                f"{category_label(category, self.organizer.arrangement)}  ({len(items)})")
            item.setData(INDEX_ROLE, category)
            if category == UNSORTED:      # always last, not moved
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            else:                         # (nothing is dropped on a row: between them)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
            view.addItem(item)
        view.setCurrentRow(max(0, min(row, view.count() - 1)))
        view.blockSignals(False)
        self._fill_items()

    def _fill_items(self, selected: list[str] | None = None) -> None:
        view = self.items
        view.blockSignals(True)
        view.clear()
        names = self.groups[self._category()][1] if self.groups else []
        for name in names:
            text, icon = self.info.get(name, (name, QIcon()))
            item = QListWidgetItem(icon, text)
            item.setData(INDEX_ROLE, name)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
            view.addItem(item)
        for row in range(view.count()):
            if view.item(row).data(INDEX_ROLE) in (selected or []):
                view.item(row).setSelected(True)
        if selected:
            view.setCurrentRow(names.index(selected[0]),
                               view.selectionModel().SelectionFlag.NoUpdate)
        elif view.count():
            view.setCurrentRow(0)
        view.blockSignals(False)
        self._show_details()
        self._update_buttons()

    def _show_details(self) -> None:
        if self.details is None:
            return
        item = self.items.currentItem()
        self.details.setText(self.organizer.describe(item.data(INDEX_ROLE)) if item else "")

    def _update_buttons(self) -> None:
        category = self.groups[self._category()][0] if self.groups else UNSORTED
        own = category != UNSORTED
        last = self._category() >= len(self.groups) - 2
        for index, enabled in enumerate((True, own, own, own and self._category() > 0,
                                         own and not last)):
            self.category_buttons.itemAt(index).widget().setEnabled(enabled)
        selected = self._selected()
        single = len(selected) == 1 and self.organizer.editable(selected[0])
        for button in (self.up_button, self.down_button, self.move_button):
            button.setEnabled(bool(selected))
        for button in (self.rename_button, self.delete_button):
            if button is not None:
                button.setEnabled(single)
        self.sort_button.setEnabled(self.items.count() > 1)

    # -- categories -------------------------------------------------------------------------
    def _ask_category(self, title: str, text: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, tr("Category name:"), text=text)
        name = name.strip()
        if not ok or not name or name == text:
            return None
        if any(name in (c, category_label(c, self.organizer.arrangement))
               for c, _items in self.groups):
            QMessageBox.warning(self, title, tr("A category named {name} exists already.")
                                .format(name=name))
            return None
        return name

    def _new_category(self, move: list[str] | None = None) -> None:
        name = self._ask_category(tr("New category"))
        if name is None:
            return
        at = min(self._category() + 1, len(self.groups) - 1)
        self.groups.insert(at, (name, []))
        if move:
            self._move_to(at, move)
            return
        self._save()
        self._fill_categories(at)

    def _rename_category(self) -> None:
        row = self._category()
        old, items = self.groups[row]
        if old == UNSORTED:
            return
        name = self._ask_category(tr("Rename the category"),
                                  category_label(old, self.organizer.arrangement))
        if name is not None:
            self.groups[row] = (name, items)
            self._save()
            self._fill_categories(row)

    def _delete_category(self) -> None:
        row = self._category()
        category, items = self.groups[row]
        if category == UNSORTED:
            return
        if items and QMessageBox.question(self, tr("Delete the category"), tr(
                "Delete the category {name}? Its {count} item(s) move to Uncategorized.")
                .format(name=category_label(category, self.organizer.arrangement),
                        count=len(items))) != QMessageBox.StandardButton.Yes:
            return
        del self.groups[row]
        self.groups[-1][1].extend(items)
        self._save()
        self._fill_categories(min(row, len(self.groups) - 1))

    def _move_category(self, step: int) -> None:
        row = self._category()
        target = row + step
        if self.groups[row][0] == UNSORTED or not 0 <= target < len(self.groups) - 1:
            return
        self.groups[row], self.groups[target] = self.groups[target], self.groups[row]
        self._save()
        self._fill_categories(target)

    def _categories_reordered(self, rows: list[int], at: int) -> None:
        """Categories dragged before row ``at`` (the unsorted one is not moved and stays
        last)."""
        moved = [self.groups[r] for r in rows if self.groups[r][0] != UNSORTED]
        if not moved:
            return
        at -= sum(1 for r in rows if r < at and self.groups[r][0] != UNSORTED)
        rest = [g for g in self.groups if g not in moved and g[0] != UNSORTED]
        at = max(0, min(at, len(rest)))
        self.groups = rest[:at] + moved + rest[at:] + [g for g in self.groups if g[0] == UNSORTED]
        self._save()
        self._fill_categories(self.groups.index(moved[0]))

    # -- items ------------------------------------------------------------------------------
    def _move_items(self, step: int) -> None:
        names = self.groups[self._category()][1]
        selected = set(self._selected())
        rows = [n for n, name in enumerate(names) if name in selected]
        if not rows or (step < 0 and rows[0] == 0) or (step > 0 and rows[-1] == len(names) - 1):
            return
        for row in rows if step < 0 else reversed(rows):
            names[row], names[row + step] = names[row + step], names[row]
        self._save()
        self._fill_items([n for n in names if n in selected])

    def _items_reordered(self, rows: list[int], at: int) -> None:
        """Items of the shown category dragged before row ``at``."""
        names = self.groups[self._category()][1]
        moved = [names[r] for r in rows if 0 <= r < len(names)]
        if not moved:
            return
        at -= sum(1 for r in rows if r < at)
        rest = [n for n in names if n not in moved]
        at = max(0, min(at, len(rest)))
        names[:] = rest[:at] + moved + rest[at:]
        self._save()
        self._fill_items(moved)

    def _move_to(self, target: int, names: list[str]) -> None:
        """The items to the end of category ``target``; the list shows them there."""
        names = [n for n in names if n not in self.groups[target][1]]
        if names:
            for _category, items in self.groups:
                items[:] = [n for n in items if n not in names]
            self.groups[target][1].extend(names)
            self._save()
        self._fill_categories(target)
        self._fill_items(names)

    def _dropped_on(self, row: int) -> None:
        if 0 <= row < len(self.groups):
            self._move_to(row, self._selected())

    def _fill_move_menu(self) -> None:
        menu = self.move_menu
        menu.clear()
        selected = self._selected()
        for row, (category, _items) in enumerate(self.groups):
            action = menu.addAction(category_label(category, self.organizer.arrangement))
            action.setEnabled(bool(selected) and row != self._category())
            action.triggered.connect(lambda _c=False, r=row: self._move_to(r, self._selected()))
        menu.addSeparator()
        menu.addAction(tr("New category...")).triggered.connect(
            lambda: self._new_category(self._selected()))

    def _sort(self) -> None:
        row = self._category()
        category, names = self.groups[row]
        names.sort(key=lambda n: self.info.get(n, (n,))[0].casefold())
        self._save()
        self._fill_items(self._selected())

    def _rename_item(self) -> None:
        selected = self._selected()
        if len(selected) != 1 or self.organizer.rename is None:
            return
        old = selected[0]
        new, ok = QInputDialog.getText(self, tr("Rename"), tr("New name:"), text=old)
        new = new.strip()
        if not ok or not new or new == old:
            return
        problem = self.organizer.rename(old, new)
        if problem:
            QMessageBox.warning(self, tr("Rename"), problem)
            return
        for _category, items in self.groups:
            items[:] = [new if n == old else n for n in items]
        self._save()
        self._load()
        self._fill_categories(self._category())
        self._fill_items([new])

    def _delete_item(self) -> None:
        selected = self._selected()
        if len(selected) != 1 or self.organizer.delete is None \
                or not self.organizer.delete(self, selected[0]):
            return
        for _category, items in self.groups:
            items[:] = [n for n in items if n != selected[0]]
        self._save()
        self._load()
        self._fill_categories(self._category())
