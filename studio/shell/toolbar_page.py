"""Preferences > Toolbar: two lists, of the items on the toolbar and of the others, to drag
them between (RoomTerm's), each with a check for its label. The toolbar follows each change
at once; Cancel puts it back.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QStyle,
    QStyledItemDelegate, QStyleOptionButton, QStyleOptionViewItem, QVBoxLayout, QWidget,
)

from studio import icons, toolbar
from studio.shell import theme
from studio.shell.i18n import tr

NAME_ROLE = Qt.ItemDataRole.UserRole
LABEL_ROLE = NAME_ROLE + 1      # is its label shown (None: no choice)


class _LabelDelegate(QStyledItemDelegate):
    """At the right end of an item with a label: a check box for it."""

    PAD, GAP = 8, 4

    def check_rect(self, row: QRect) -> QRect:
        view = self.parent()
        width = (view.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, view)
                 + self.GAP + view.fontMetrics().horizontalAdvance(tr("Label")) + 2 * self.PAD)
        return QRect(row.right() + 1 - width, row.top(), width, row.height())

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        shown = index.data(LABEL_ROLE)
        if shown is None:
            return
        view, style = self.parent(), self.parent().style()
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        area = self.check_rect(option.rect).adjusted(self.PAD, 0, -self.PAD, 0)
        box = QStyleOptionButton()
        box.initFrom(view)
        side = style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, view)
        box.rect = QRect(area.left(), area.center().y() - side // 2 + 1, side, side)
        box.state = QStyle.StateFlag.State_Enabled | (
            QStyle.StateFlag.State_On if shown else QStyle.StateFlag.State_Off)
        style.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, box, painter, view)
        painter.save()
        selected = opt.state & QStyle.StateFlag.State_Selected
        painter.setPen(opt.palette.color(QPalette.ColorRole.HighlightedText) if selected
                       else theme.color("muted"))
        painter.drawText(area.adjusted(side + self.GAP, 0, 0, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, tr("Label"))
        painter.restore()


class ItemList(QListWidget):
    dropped = Signal(QListWidget, int)      # the list its current item comes from, the row
    label_clicked = Signal(int)             # the row

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setIconSize(QSize(icons.SIZE, icons.SIZE))
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setItemDelegate(_LabelDelegate(self))
        self._on_check = False      # the mouse was pressed there: no drag, no removal

    def label_rect(self, row: int) -> QRect:
        """Where a click switches the row's label."""
        return self.itemDelegate().check_rect(self.visualItemRect(self.item(row)))

    def _press(self, event) -> bool:
        point = event.position().toPoint()
        item = self.itemAt(point)
        self._on_check = (event.button() == Qt.MouseButton.LeftButton and item is not None
                          and item.data(LABEL_ROLE) is not None
                          and self.label_rect(self.row(item)).contains(point))
        if self._on_check:
            self.setCurrentItem(item)
            self.label_clicked.emit(self.row(item))
        return self._on_check

    def mousePressEvent(self, event) -> None:
        if not self._press(event):
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if not self._press(event):          # (a second click there switches it back)
            super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not self._on_check:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._on_check:
            self._on_check = False
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        item = self.currentItem()
        if event.key() == Qt.Key.Key_Space and item is not None \
                and item.data(LABEL_ROLE) is not None:
            self.label_clicked.emit(self.currentRow())
        else:
            super().keyPressEvent(event)

    def supportedDropActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction | Qt.DropAction.CopyAction

    def drop_row(self, point) -> int:
        index = self.indexAt(point)
        if not index.isValid():
            return self.count()
        return index.row() + (point.y() > self.visualRect(index).center().y())

    def dropEvent(self, event) -> None:
        """Left to the page: Qt would make another item."""
        source = event.source()
        if not isinstance(source, ItemList):
            return
        row = self.drop_row(event.position().toPoint())
        event.setDropAction(Qt.DropAction.CopyAction)       # (the source keeps its item)
        event.accept()
        self.stopAutoScroll()
        self.setState(self.State.NoState)                   # (the line between the rows goes)
        self.viewport().update()
        QTimer.singleShot(0, self, lambda: self.dropped.emit(source, row))


class ToolbarPage(QWidget):
    # The items now chosen, from left to right, and the names of those without their label.
    changed = Signal(object, object)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.saved = toolbar.load()
        self.saved_unlabeled = toolbar.load_unlabeled()
        self.unlabeled = set(self.saved_unlabeled)      # (also of items not on the toolbar)
        self._texts = toolbar.texts()
        self.shown, self.others = ItemList(self), ItemList(self)
        self.shown.dropped.connect(self._drop_on_toolbar)
        self.others.dropped.connect(self._drop_on_others)
        self.shown.itemDoubleClicked.connect(lambda _item: self.remove(self.shown.currentRow()))
        self.others.itemDoubleClicked.connect(lambda _item: self._add_current())
        self.shown.label_clicked.connect(self._switch_label)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        lists = QHBoxLayout()
        lists.setSpacing(16)
        for title, view in ((tr("On the toolbar, from left to right"), self.shown),
                            (tr("Can be added"), self.others)):
            column = QVBoxLayout()
            heading = QLabel(title, self)
            font = QFont(heading.font())
            font.setBold(True)
            heading.setFont(font)
            column.addWidget(heading)
            column.addWidget(view, 1)
            lists.addLayout(column, 1)
        layout.addLayout(lists, 1)
        note = QLabel(tr("What follows a flexible space is at the right. In a window too narrow "
                         "for all of it, the rest is in the menu of the arrow at its end."), self)
        note.setWordWrap(True)
        theme.muted(note)
        layout.addWidget(note)
        row = QHBoxLayout()
        self.reset_button = QPushButton(tr("Restore the default"), self)
        self.reset_button.setAutoDefault(False)
        self.reset_button.clicked.connect(self._reset)
        row.addWidget(self.reset_button)
        row.addStretch(1)
        layout.addLayout(row)
        self._show(self.saved)

    def items(self) -> list[str]:
        return [self.shown.item(row).data(NAME_ROLE) for row in range(self.shown.count())]

    # -- the lists ------------------------------------------------------------------
    def _item(self, name: str, on_toolbar: bool = True) -> QListWidgetItem:
        icon = toolbar.ICONS.get(name)
        item = QListWidgetItem(icons.icon(icon, self) if icon else QIcon(), self._texts[name])
        item.setData(NAME_ROLE, name)
        if on_toolbar and name in toolbar.ICONS:
            item.setData(LABEL_ROLE, name not in self.unlabeled)
        item.setSizeHint(QSize(0, 28))
        if name in toolbar.GAPS:
            item.setForeground(theme.color("muted"))
        # (without the flag for dropping: that goes between them)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                      | Qt.ItemFlag.ItemIsDragEnabled)
        return item

    def _show(self, items, tell: bool = False) -> None:
        self.shown.clear()
        for name in items:
            self.shown.addItem(self._item(name))
        self._show_others(tell)

    def _show_others(self, tell: bool = True) -> None:
        self.others.clear()
        shown = self.items()
        for name in self._texts:
            if name in toolbar.GAPS or name not in shown:
                self.others.addItem(self._item(name, on_toolbar=False))
        self._changed(tell)

    def _changed(self, tell: bool = True) -> None:
        self.reset_button.setEnabled(self.items() != list(toolbar.DEFAULT) or bool(self.unlabeled))
        if tell:
            self.changed.emit(self.items(), set(self.unlabeled))

    # -- editing ----------------------------------------------------------------------
    def _reset(self) -> None:
        self.unlabeled.clear()
        self._show(toolbar.DEFAULT, True)

    def _switch_label(self, row: int) -> None:
        item = self.shown.item(row)
        self.unlabeled ^= {item.data(NAME_ROLE)}
        item.setData(LABEL_ROLE, not item.data(LABEL_ROLE))
        self._changed()

    def add(self, name: str, row: int) -> None:
        self.shown.insertItem(row, self._item(name))
        self.shown.setCurrentRow(row)
        self._show_others()

    def remove(self, row: int) -> None:
        if self.shown.takeItem(row) is not None:
            self._show_others()

    def _add_current(self) -> None:
        """After the chosen item, or else where the left part ends."""
        row = self.shown.currentRow() + 1
        if not row:
            row = [*self.items(), toolbar.SPACE].index(toolbar.SPACE)
        self.add(self.others.currentItem().data(NAME_ROLE), row)

    def _drop_on_toolbar(self, source: QListWidget, row: int) -> None:
        item = source.currentItem()
        if item is None:
            return
        name = item.data(NAME_ROLE)
        if source is self.shown:
            old = self.shown.currentRow()
            self.shown.takeItem(old)
            row -= old < row
        self.add(name, row)

    def _drop_on_others(self, source: QListWidget, _row: int) -> None:
        if source is self.shown:
            self.remove(self.shown.currentRow())

    # -- OK / Cancel ------------------------------------------------------------------
    def save(self) -> None:
        if self.items() != self.saved:
            self.saved = self.items()
            toolbar.save(self.saved)
        if self.unlabeled != self.saved_unlabeled:
            self.saved_unlabeled = set(self.unlabeled)
            toolbar.save_unlabeled(self.saved_unlabeled)

    def revert(self) -> None:
        if self.items() != self.saved or self.unlabeled != self.saved_unlabeled:
            self.changed.emit(self.saved, set(self.saved_unlabeled))
