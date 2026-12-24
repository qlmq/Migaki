"""The settings tab's flow strip: the job's input, its tasks in order and its
output, as buttons joined by arrows. A button shows that part's settings below
the strip. Tasks are moved by dragging their buttons onto another place in the
strip, and have a context menu.

A page is ``(kind, task index, tab)``: ``("input", -1, 0)``, ``("output", -1, 0)`` or
``("task", i, n)``, where n is the tab of a task whose settings have several pages
(``TaskType.editor_pages``; the settings tab shows those, a button's page is its first).
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QMimeData, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLayout, QSizePolicy, QStyle,
    QStyleOptionToolButton, QStylePainter, QToolButton, QWidget,
)

from studio.shell import theme
from studio.widgets import discard

INPUT_PAGE = ("input", -1, 0)
OUTPUT_PAGE = ("output", -1, 0)
MIME = "application/x-studio-task"


def global_rect(widget: QWidget) -> QRect:
    return QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())


def task_page(index: int, sub: int = 0) -> tuple:
    return ("task", index, sub)


@dataclass(frozen=True)
class FlowItem:
    page: tuple
    text: str
    tooltip: str = ""
    mark: str = ""          # a role of the app's colors: a dot in the button's corner
    off: bool = False       # a task that does not run: struck out

    @property
    def task(self) -> int | None:
        return self.page[1] if self.page[0] == "task" else None


class FlowLayout(QLayout):
    """Lays its widgets out left to right, wrapping onto more lines when narrow
    (each line's widgets centered vertically)."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 4):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect: QRect, apply: bool) -> int:
        """Place the items (when ``apply``); the height they take at this width."""
        lines: list[list] = [[]]
        x = rect.x()
        for item in self._items:
            if item.isEmpty():
                continue
            width = item.sizeHint().width()
            if lines[-1] and x + width > rect.right() + 1:
                lines.append([])
                x = rect.x()
            lines[-1].append(item)
            x += width + self._spacing
        y = rect.y()
        for line in lines:
            height = max((item.sizeHint().height() for item in line), default=0)
            x = rect.x()
            for item in line:
                hint = item.sizeHint()
                if apply:
                    item.setGeometry(QRect(QPoint(x, y + (height - hint.height()) // 2), hint))
                x += hint.width() + self._spacing
            y += height + self._spacing
        return y - rect.y() - self._spacing


class _ChipBase(QToolButton):
    """The look of a button of the strip: flat in its item's frame."""

    PAD = 8         # left and right of the text
    VPAD = 3        # above and below the text
    STYLE = ("QToolButton {{ border: none; border-radius: 3px;"
             " padding: {down}px {across}px; }}"
             "QToolButton:hover:!checked {{ background: @hover; }}"
             "QToolButton:checked {{ background: palette(highlight);"
             " color: palette(highlighted-text); }}")

    def __init__(self, text: str, parent: QWidget):
        super().__init__(parent)
        self.setText(text.replace("&", "&&"))
        theme.themed(self, self.STYLE.format(across=self.PAD, down=self.VPAD))

    def sizeHint(self) -> QSize:
        """The text and the padding only (Fusion adds about 9 px more across and 5 px
        more down)."""
        text = self.fontMetrics().horizontalAdvance(self.text().replace("&&", "&"))
        # (the height from the strip's font: a larger symbol does not make it taller)
        line = self.parentWidget().fontMetrics().height()
        return QSize(text + 2 * self.PAD + 2, line + 2 * self.VPAD + 2)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


class _PlusChip(_ChipBase):
    """The add-a-task button: a plus drawn in its exact middle (the "＋" character sits
    below the middle of the line), as wide as that character in a larger font."""

    ARM = 5         # from the middle to each end, px
    WIDTH = 2       # the lines'

    def __init__(self, parent: QWidget):
        super().__init__("＋", parent)
        font = self.font()      # (only for the width: the plus is drawn)
        font.setPointSizeF(font.pointSizeF() * 1.3)
        self.setFont(font)

    def paintEvent(self, event) -> None:
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ""
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option)
        group = QPalette.ColorGroup.Active if self.isEnabled() else QPalette.ColorGroup.Disabled
        painter.setPen(QPen(self.palette().color(group, QPalette.ColorRole.ButtonText),
                            self.WIDTH))
        x, y = self.width() // 2, self.height() // 2
        painter.drawLine(x - self.ARM, y, x + self.ARM, y)
        painter.drawLine(x, y - self.ARM, x, y + self.ARM)


class _Chip(_ChipBase):
    """A button of the strip that shows a page; a task's can be dragged to move the task."""

    DOT = 6         # the mark's diameter, px
    RING = 1.5      # around it on the button of the page shown, whose color may be the mark's

    OFF_STYLE = "QToolButton:!checked {{ color: @muted; }}"

    def __init__(self, bar: FlowBar, item: FlowItem, parent: QWidget):
        super().__init__(item.text, parent)
        page = item.page
        self.bar, self.page, self.mark, self.off = bar, page, item.mark, item.off
        if item.off:
            font = self.font()
            font.setStrikeOut(True)
            self.setFont(font)
            theme.themed(self, (self.STYLE + self.OFF_STYLE).format(
                across=self.PAD, down=self.VPAD))
        self.setCheckable(True)
        self._press: QPoint | None = None
        self.clicked.connect(lambda: bar.page_chosen.emit(page))

    def nextCheckState(self) -> None:
        """A click shows the page: the button of the page shown stays checked."""
        self.setChecked(True)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.mark:       # (e.g. a saved task's: whether its file is used or made)
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            dot = QRectF(self.width() - self.DOT - 2, 2, self.DOT, self.DOT)
            if self.isChecked():
                painter.setBrush(self.palette().color(QPalette.ColorRole.HighlightedText))
                painter.drawEllipse(dot.adjusted(-self.RING, -self.RING, self.RING, self.RING))
            painter.setBrush(theme.color(self.mark))
            painter.drawEllipse(dot)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._press is not None and self.page[0] == "task" and self.bar.movable and \
                (event.position().toPoint() - self._press).manhattanLength() \
                >= QApplication.startDragDistance():
            self._press = None
            self.setDown(False)
            data = QMimeData()
            data.setData(MIME, str(self.page[1]).encode())
            drag = QDrag(self)
            drag.setMimeData(data)
            drag.setPixmap(self.parentWidget().grab())
            drag.setHotSpot(self.mapTo(self.parentWidget(), event.position().toPoint()))
            drag.exec(Qt.DropAction.MoveAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._press = None
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        if self.page[0] == "task":
            self.bar.task_menu.emit(self.page[1], event.globalPos())


class _Group(QFrame):
    """The frame around an item's button."""

    def __init__(self, item: FlowItem | None, parent: QWidget):
        super().__init__(parent)
        self.item = item
        self.setObjectName("flowItem")
        self.setStyleSheet("QFrame#flowItem { border: 1px solid palette(mid);"
                           " border-radius: 4px; background: palette(base); }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(1)
        if item is not None:
            self.setToolTip(item.tooltip)


class FlowBar(QWidget):
    page_chosen = Signal(tuple)
    task_menu = Signal(int, QPoint)     # task index, global position
    task_dropped = Signal(int, int)     # task index, index to insert it before (len = last)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.flow = FlowLayout(self, spacing=4)
        self.movable = False
        self._key = None
        self._widgets: list[QWidget] = []
        self.before_output: list[QWidget] = []  # before the output's arrow (adding a task)
        self._drop_line: QRect | None = None
        self.setAcceptDrops(True)

    def add_task_button(self, tooltip: str, slot) -> QToolButton:
        """A plus button framed as a task, after the last task with arrows on both
        sides ("... → [＋] → [Output]"); a click calls ``slot``."""
        frame = _Group(None, self)
        button = _PlusChip(frame)
        button.setToolTip(tooltip)
        button.clicked.connect(lambda: slot())
        frame.layout().addWidget(button)
        self.before_output.append(frame)
        self.flow.addWidget(frame)
        return button

    def groups(self) -> list[_Group]:
        """The items' frames (not the task button's)."""
        return [w for w in self._widgets if isinstance(w, _Group)]

    def task_place(self, index: int) -> QRect:
        """Where the frame of the task ``index`` is (global)."""
        frame = next((g for g in self.groups() if g.item.task == index), self)
        return global_rect(frame)

    def _arrow(self) -> None:
        arrow = QLabel("→", self)
        theme.muted(arrow)
        self._widgets.append(arrow)
        self.flow.addWidget(arrow)

    def buttons(self) -> list[_Chip]:
        return [chip for group in self.groups() for chip in group.findChildren(_Chip)]

    def set_items(self, items: list[FlowItem], current: tuple, movable: bool) -> None:
        key = (tuple(items), current, movable)
        if key == self._key:
            for chip in self.buttons():     # (a click may have checked another one)
                chip.setChecked(chip.page == current)
            return
        self._key = key
        self.movable = movable
        while self.flow.count():
            self.flow.takeAt(0)
        for widget in self._widgets:
            discard(widget)
        self._widgets = []
        for number, item in enumerate(items):
            if item.page == OUTPUT_PAGE:
                for widget in self.before_output:
                    self._arrow()
                    self.flow.addWidget(widget)
            if number:
                self._arrow()
            group = _Group(item, self)
            chip = _Chip(self, item, group)
            chip.setChecked(item.page == current)
            group.layout().addWidget(chip)
            self._widgets.append(group)
            self.flow.addWidget(group)
        self.flow.invalidate()
        self.updateGeometry()

    # -- dropping a task ------------------------------------------------------------
    def _target(self, pos: QPoint) -> tuple[int, QRect]:
        """Where a task dropped at ``pos`` goes (insert before this task index) and
        the line that shows it."""
        tasks = [g for g in self.groups() if g.item.task is not None]
        for group in tasks:
            rect = group.geometry()
            if pos.y() < rect.top() or (pos.y() <= rect.bottom() and pos.x() < rect.center().x()):
                return group.item.task, QRect(rect.left() - 3, rect.top(), 2, rect.height())
        after = next((g for g in reversed(self.groups()) if g.item.task is not None), None)
        if after is None:
            return 0, QRect()
        rect = after.geometry()
        return after.item.task + 1, QRect(rect.right() + 2, rect.top(), 2, rect.height())

    def dragEnterEvent(self, event) -> None:
        if self.movable and event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if self.movable and event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()
            self._drop_line = self._target(event.position().toPoint())[1]
            self.update()

    def dragLeaveEvent(self, event) -> None:
        self._drop_line = None
        self.update()

    def dropEvent(self, event) -> None:
        self._drop_line = None
        self.update()
        if not (self.movable and event.mimeData().hasFormat(MIME)):
            return
        source = int(bytes(event.mimeData().data(MIME)).decode())
        event.acceptProposedAction()
        self.task_dropped.emit(source, self._target(event.position().toPoint())[0])

    def paintEvent(self, event) -> None:
        if self._drop_line is not None and not self._drop_line.isNull():
            painter = QPainter(self)
            painter.fillRect(self._drop_line, theme.color("accent"))
