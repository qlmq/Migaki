"""Small shared widgets."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import (
    QEvent, QFileInfo, QObject, QRect, QRectF, QSize, Qt, QTimer, Signal,
)
from PySide6.QtGui import (
    QBrush, QColor, QIcon, QPainter, QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QColorDialog, QHBoxLayout, QSplitter, QSplitterHandle, QToolButton,
    QWidget,
)
from studio.shell import theme as app_theme

from ..i18n import tr


class _DropMark(QWidget):
    """Where a drop goes: a solid line, or a tinted area with a border."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        color = app_theme.color("accent")
        if self.height() <= 3:
            painter.fillRect(self.rect(), color)
            return
        painter.setPen(color)
        color.setAlpha(50)
        painter.setBrush(color)
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class FileDrops(QObject):
    """Files and folders dropped on a list or table: dropped(paths, row) is called.

    between=True: row is where they go in (a line shows it; the end = the row count).
    Otherwise it is the row under the mouse (marked), or -1 beside the rows (all marked).
    around: a widget around the view that takes drops too, as beside the rows."""

    def __init__(self, view: QAbstractItemView, dropped: Callable[[list[Path], int], None],
                 between: bool, around: QWidget | None = None,
                 enabled: Callable[[], bool] = lambda: True):
        super().__init__(view)
        self.view, self.dropped, self.between = view, dropped, between
        self.enabled = enabled
        self.mark = _DropMark(view.viewport())
        for widget in (view.viewport(), around):
            if widget is not None:
                widget.setAcceptDrops(True)
                widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.DragLeave:
            self.mark.hide()
            return False
        if kind not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop) \
                or not event.mimeData().hasUrls():
            return False                # the view's own rows being moved, or nothing of ours
        self.mark.hide()
        paths = [self._target(u.toLocalFile()) for u in event.mimeData().urls()
                 if u.isLocalFile()]
        if not paths or not self.enabled():
            event.ignore()
            return True
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        row = self._row(event.position().toPoint()) if watched is self.view.viewport() \
            else self._row(None)
        if kind == QEvent.Type.Drop:
            # Later: the program dragged from waits until this event is done.
            QTimer.singleShot(0, self, lambda: self.dropped(paths, row))
        else:
            self._show_mark(row)
        return True

    @staticmethod
    def _target(path: str) -> Path:
        """A shortcut (.lnk) stands for what it points to."""
        if path.lower().endswith(".lnk"):
            path = QFileInfo(path).symLinkTarget() or path
        return Path(path)

    def _rect(self, row: int) -> QRect:
        rect = self.view.visualRect(self.view.model().index(row, 0))
        return QRect(0, rect.top(), self.view.viewport().width(), rect.height())

    def _row(self, pos) -> int:
        count = self.view.model().rowCount()
        index = self.view.indexAt(pos) if pos is not None else None
        if index is None or not index.isValid():
            return count if self.between else -1
        if self.between and pos.y() > self._rect(index.row()).center().y():
            return index.row() + 1
        return index.row()

    def _show_mark(self, row: int):
        if self.between:
            count = self.view.model().rowCount()
            y = self._rect(row).top() if row < count else \
                self._rect(count - 1).bottom() + 1 if count else 0
            rect = QRect(0, max(0, min(y - 1, self.view.viewport().height() - 3)),
                         self.view.viewport().width(), 3)
        else:
            rect = self._rect(row) if row >= 0 else self.view.viewport().rect()
        self.mark.setGeometry(rect)
        self.mark.raise_()
        self.mark.show()


# ---------------------------------------------------------------- backgrounds

CHECKER = "checker"
# The preview's background choices: value -> name. Values are #rrggbb or CHECKER.
BACKGROUNDS = {"#202020": "Dark gray", "#808080": "Gray", "#ffffff": "White",
               CHECKER: "Checkerboard"}


def background_brush(value: str) -> QBrush:
    """A brush for a background value (a color, or a gray/white checkerboard)."""
    if value == CHECKER:
        tile = QPixmap(16, 16)
        tile.fill(QColor("#ffffff"))
        painter = QPainter(tile)
        painter.fillRect(0, 0, 8, 8, QColor("#c8c8c8"))
        painter.fillRect(8, 8, 8, 8, QColor("#c8c8c8"))
        painter.end()
        return QBrush(tile)
    color = QColor(value)
    return QBrush(color if color.isValid() else QColor("#808080"))


def background_text_color(value: str) -> QColor:
    """Readable text on that background."""
    if value == CHECKER:
        return QColor("#202020")
    color = QColor(value)
    return QColor("#202020") if color.isValid() and color.lightnessF() > 0.55 else QColor("#e8e8e8")


def background_name(value: str) -> str:
    name = BACKGROUNDS.get(value.lower())
    return tr(name) if name else tr("Custom ({color})").format(color=value)


class BackgroundPicker(QWidget):
    """A row of swatches (the BACKGROUNDS and one custom color) to pick a background."""

    changed = Signal(str)

    def __init__(self, value: str, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QToolButton] = {}
        for key, name in BACKGROUNDS.items():
            button = self._swatch(key, tr(name))
            self.buttons[key] = button
            layout.addWidget(button)
        self.custom_value = value if value.lower() not in BACKGROUNDS else "#3a5f8a"
        self.custom = self._swatch(self.custom_value, tr("Custom color... (click again to change)"))
        self.custom.clicked.connect(self._custom_clicked)
        layout.addWidget(self.custom)
        self.value = ""
        self.set_value(value)

    def _swatch(self, value: str, tip: str) -> QToolButton:
        button = QToolButton()
        button.setCheckable(True)
        button.setToolTip(tip)
        button.setFixedSize(26, 22)
        button.setIconSize(QSize(18, 14))
        button.setIcon(self._icon(value))
        app_theme.themed(button,
            "QToolButton { border: 1px solid @border; border-radius: 3px; background: @base; }"
            "QToolButton:checked { border: 2px solid palette(highlight); }")
        if value in BACKGROUNDS:
            button.clicked.connect(lambda _=False, v=value: self._chosen(v))
        self.group.addButton(button)
        return button

    @staticmethod
    def _icon(value: str) -> QIcon:
        pixmap = QPixmap(18, 14)
        painter = QPainter(pixmap)
        painter.fillRect(pixmap.rect(), background_brush(value))
        painter.setPen(QColor("#909090"))
        painter.drawRect(pixmap.rect().adjusted(0, 0, -1, -1))
        painter.end()
        return QIcon(pixmap)

    def set_value(self, value: str):
        value = value.lower() if value else "#808080"
        if value not in BACKGROUNDS:
            self.custom_value = value
            self.custom.setIcon(self._icon(value))
            self.custom.setChecked(True)
        else:
            self.buttons[value].setChecked(True)
        self.value = value

    def _chosen(self, value: str):
        if value != self.value:
            self.value = value
            self.changed.emit(value)

    def _custom_clicked(self):
        color = QColorDialog.getColor(QColor(self.custom_value), self, tr("Preview background"))
        if not color.isValid():   # canceled: keep the current choice checked
            self.set_value(self.value)
            return
        self.custom_value = color.name()
        self.custom.setIcon(self._icon(self.custom_value))
        self.custom.setChecked(True)
        self._chosen(self.custom_value)


class _GripHandle(QSplitterHandle):
    """A splitter handle that shows it can be dragged: a faint line with a grip in the
    middle, in the accent color while the mouse is over it."""

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setToolTip(tr("Drag to resize"))
        self._ignore_drag = False

    def mousePressEvent(self, event):
        self._ignore_drag = False
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.splitter().foldable:
            self._ignore_drag = True    # the handle moves away from the mouse: no drag
            self.splitter().toggle_fold()

    def mouseMoveEvent(self, event):
        if not self._ignore_drag:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._ignore_drag = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hover = self.underMouse()
        r = QRectF(self.rect())
        vertical = self.orientation() == Qt.Orientation.Vertical   # stacked: a horizontal bar
        line = app_theme.color("accent" if hover else "border")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(line)
        if vertical:
            painter.drawRect(QRectF(r.left() + 4, r.center().y() - 0.5, r.width() - 8, 1))
            grip = QRectF(r.center().x() - 22, r.center().y() - 2.5, 44, 5)
        else:
            painter.drawRect(QRectF(r.center().x() - 0.5, r.top() + 4, 1, r.height() - 8))
            grip = QRectF(r.center().x() - 2.5, r.center().y() - 22, 5, 44)
        painter.setBrush(app_theme.color("accent" if hover else "muted"))
        painter.drawRoundedRect(grip, 2.5, 2.5)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class GripSplitter(QSplitter):
    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setHandleWidth(11)
        self.foldable = False
        self._unfolded: list[int] = []      # the sizes to go back to
        self.splitterMoved.connect(self._moved)

    def createHandle(self):
        return _GripHandle(self.orientation(), self)

    # ---- folding one part away, so that the other has all the room

    def set_foldable(self, part: int, tip: str, margin: int = 0):
        """A double click on the handle folds this part (0 or 1) away, and back. margin:
        kept free beside the folded part, where the window's edge would be in the way."""
        self.foldable = True
        self._part, self._margin = part, margin
        self.setCollapsible(part, False)        # only so, not by dragging
        self.handle(1).setToolTip(tr("Drag to resize") + "\n" + tip)

    def folded(self) -> bool:
        return bool(self._unfolded)

    def toggle_fold(self):
        if self.folded():
            sizes = self._unfolded
            self._set_folded([])
            self.setSizes(sizes)
        else:
            self.fold(self.sizes())

    def fold(self, sizes: list[int]):
        """Fold; sizes are the ones to go back to."""
        self._set_folded(sizes)
        self.setSizes([0 if i == self._part else sum(sizes) for i in range(2)])

    def _set_folded(self, sizes: list[int]):
        self._unfolded = sizes
        self.setCollapsible(self._part, bool(sizes))
        margins = [0, 0, 0, 0]
        if sizes and self._margin:
            side = self._part * 2 + (self.orientation() == Qt.Orientation.Vertical)
            margins[side] = self._margin
        self.setContentsMargins(*margins)

    def _moved(self, *_):
        if self.folded() and self.sizes()[self._part] > 0:       # dragged open
            self._set_folded([])
