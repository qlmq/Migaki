"""Small shared widgets."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import (
    QEvent, QFileInfo, QObject, QRect, QSize, Qt, QTimer, Signal,
)
from PySide6.QtGui import (
    QBrush, QColor, QIcon, QPainter, QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QColorDialog, QHBoxLayout, QToolButton, QWidget,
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
