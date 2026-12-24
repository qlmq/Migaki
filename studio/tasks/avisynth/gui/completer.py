"""Code completion for the script editor: the list under the cursor and its keys, and
the function library it draws on (collected once, in the background)."""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPalette
from PySide6.QtWidgets import (
    QApplication, QFrame, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate,
)

from ..core.errors import JobError
from ..core.settings import Settings
from ..core import avsfuncs, completion
from ..i18n import tr

ITEM_ROLE = Qt.ItemDataRole.UserRole
MAX_ROWS = 10
MAX_ITEMS = 200
# A letter for each kind, in one of the editor's colors.
KIND_MARKS = {"function": ("f", "function"), "argument": ("a", "argument"),
              "variable": ("v", "variable"), "keyword": ("k", "keyword"),
              "value": ("s", "string"), "directive": ("@", "directive")}


class _LibraryLoader(QObject):
    """The functions AviSynth knows. Collected again when a plugin folder changed."""

    loaded = Signal(object, object)     # key, list of functions

    def __init__(self):
        super().__init__()
        self.library = completion.Library()
        self._key = None
        self.loaded.connect(self._loaded)

    def refresh(self):
        """Call when an editor gets the focus: quick unless something changed."""
        settings = Settings.load()
        self.library.variables = dict(completion.VARIABLES)
        folders = settings.autoload_folders()[0]
        key = []
        for folder in avsfuncs.plugin_folders() + folders:
            try:    # changes when a file is added or removed
                key.append((str(folder), folder.stat().st_mtime_ns))
            except OSError:
                pass
        if key == self._key:
            return
        self._key = key

        def work():
            try:
                functions = avsfuncs.load(folders)
            except (JobError, KeyError):     # AviSynth does not start: the scripts' only
                functions = avsfuncs.script_functions(avsfuncs.plugin_folders() + folders)
            try:
                self.loaded.emit(key, functions)
            except RuntimeError:            # the program is closing
                pass
        threading.Thread(target=work, daemon=True).start()

    def _loaded(self, key, functions):
        if key == self._key:
            self.library.functions = {f.name.lower(): f for f in functions}


_loader: _LibraryLoader | None = None


def library_loader() -> _LibraryLoader:
    global _loader
    if _loader is None:
        _loader = _LibraryLoader()
    return _loader


class _ItemDelegate(QStyledItemDelegate):
    """The kind's letter, the name, and its detail (dim, shortened)."""

    MARK, GAP = 18, 14

    def __init__(self, popup: CompletionPopup):
        super().__init__(popup)
        self.popup = popup

    def sizeHint(self, option, index):
        return QSize(100, QFontMetrics(self.popup.font()).height() + 4)

    def paint(self, painter, option, index):
        item: completion.Item = index.data(ITEM_ROLE)
        colors = self.popup.colors
        painter.save()
        rect = option.rect
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor(colors["selection"]))
        font = QFont(self.popup.font())
        metrics = QFontMetrics(font)
        flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        letter, color = KIND_MARKS[item.kind]
        painter.setFont(font)
        painter.setPen(QColor(colors[color]))
        painter.drawText(QRect(rect.left(), rect.top(), self.MARK, rect.height()),
                         Qt.AlignmentFlag.AlignCenter, letter)
        painter.setPen(QColor(colors["text"]))
        name = rect.adjusted(self.MARK + 2, 0, -6, 0)
        painter.drawText(name, flags, item.label)
        detail = name.adjusted(metrics.horizontalAdvance(item.label) + self.GAP, 0, 0, 0)
        if item.detail and detail.width() > 30:
            painter.setPen(QColor(colors["line_numbers"]))
            painter.drawText(detail, flags, metrics.elidedText(
                tr(item.detail), Qt.TextElideMode.ElideRight, detail.width()))
        painter.restore()


class CompletionPopup(QListWidget):
    """The list. The editor keeps the focus and passes on the keys."""

    def __init__(self, editor):
        super().__init__(editor)
        # A tool tip window: above a modal dialog too, and never takes the focus.
        self.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFrameShape(QFrame.Shape.Box)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.colors = editor.colors
        self.setItemDelegate(_ItemDelegate(self))

    def restyle(self, font: QFont, colors: dict[str, str]):
        self.colors = colors
        self.setFont(font)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(colors["background"]))
        palette.setColor(QPalette.ColorRole.Text, QColor(colors["text"]))
        self.setPalette(palette)

    def set_items(self, items: list[completion.Item]):
        self.clear()
        for item in items[:MAX_ITEMS]:
            row = QListWidgetItem(item.label)
            row.setData(ITEM_ROLE, item)
            if item.detail:
                row.setToolTip(item.detail)
            self.addItem(row)
        self.setCurrentRow(0)

    def place(self, cursor: QRect):
        """Below the cursor's line (global), or above it where there is no room."""
        metrics = QFontMetrics(self.font())
        items = [self.item(i).data(ITEM_ROLE) for i in range(self.count())]
        names = max(metrics.horizontalAdvance(i.label) for i in items)
        details = max((metrics.horizontalAdvance(i.detail) for i in items), default=0)
        width = min(620, max(220, _ItemDelegate.MARK + names + _ItemDelegate.GAP + details + 40))
        height = min(len(items), MAX_ROWS) * self.sizeHintForRow(0) + 2 * self.frameWidth()
        screen = (QApplication.screenAt(cursor.center()) or self.screen()).availableGeometry()
        x = max(screen.left(), min(cursor.left(), screen.right() - width))
        y = cursor.bottom() + 2
        if y + height > screen.bottom():
            y = cursor.top() - height - 2
        self.setGeometry(x, y, width, height)


def _is_shortcut(event) -> bool:
    """Ctrl or Alt with a key, or a function key; not AltGr (Ctrl+Alt), which types."""
    mods = event.modifiers()
    return bool(mods & Qt.KeyboardModifier.ControlModifier) \
        != bool(mods & Qt.KeyboardModifier.AltModifier) \
        or Qt.Key.Key_F1 <= event.key() <= Qt.Key.Key_F35


class Completer(QObject):
    """Ties a CodeEditor to its list. While typing it opens by itself (if the setting is
    on) once two letters are there; Ctrl+Space opens it any time."""

    ACCEPT = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab)
    MOVES = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1, Qt.Key.Key_PageUp: -MAX_ROWS,
             Qt.Key.Key_PageDown: MAX_ROWS}

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.automatic = True
        # -> the job's parameters; set by whoever owns the editor.
        self.context: Callable[[], dict[str, str]] = lambda: {}
        self.popup = CompletionPopup(editor)
        self.popup.hide()
        self.popup.itemClicked.connect(lambda _: self.accept())
        self.result: completion.Result | None = None
        self.asked = False          # opened with Ctrl+Space: stays open with less typed
        self.window = None          # the one watched for moves
        editor.installEventFilter(self)
        editor.viewport().installEventFilter(self)
        editor.verticalScrollBar().valueChanged.connect(lambda _: self.hide())
        editor.horizontalScrollBar().valueChanged.connect(lambda _: self._place())

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.FocusIn and watched is self.editor:
            if not self.editor.isReadOnly():
                library_loader().refresh()
        elif kind in (QEvent.Type.FocusOut, QEvent.Type.Hide, QEvent.Type.MouseButtonPress):
            self.hide()
        elif kind == QEvent.Type.ShortcutOverride and self.popup.isVisible():
            if event.key() == Qt.Key.Key_Escape:
                event.accept()      # closes the list, not the dialog
            elif _is_shortcut(event) and event.key() not in (Qt.Key.Key_Control,
                                                             Qt.Key.Key_Space):
                self.hide()
        elif kind in (QEvent.Type.Move, QEvent.Type.Resize) and watched is self.window:
            # Once laid out, the list follows. (Typing can resize a window: a longer status.)
            QTimer.singleShot(0, self, self._place)
        return False

    def hide(self):
        self.popup.hide()
        self.asked = False

    def key(self, event) -> bool:
        """A key press before the editor has it: whether it was used up here."""
        key, mods = event.key(), event.modifiers()
        if key == Qt.Key.Key_Space and mods == Qt.KeyboardModifier.ControlModifier:
            self.asked = True
            self.update()
            return True
        if not self.popup.isVisible():
            return False
        if key == Qt.Key.Key_Escape:
            self.hide()
            return True
        if mods & ~Qt.KeyboardModifier.KeypadModifier:
            return False
        if key in self.ACCEPT:
            self.accept()
            return True
        if key in self.MOVES:
            count, row = self.popup.count(), self.popup.currentRow()
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                row = (row + self.MOVES[key]) % count
            else:
                row = max(0, min(count - 1, row + self.MOVES[key]))
            self.popup.setCurrentRow(row)
            return True
        return False

    def typed(self, event):
        """After the editor handled a key press."""
        text = event.text()
        if text and (text.isalnum() or text in "_@{\"") and not _is_shortcut(event):
            if self.popup.isVisible() or self.asked or self.automatic:
                self.update(text)
        elif event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            if self.popup.isVisible():
                self.update()
        elif event.key() not in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt):
            # A space belongs to a value ("Very Slow"); elsewhere it ends the word.
            if text == " " and self.popup.isVisible() and self.result \
                    and self.result.items[0].kind == "value":
                self.update()
            else:
                self.hide()

    def update(self, typed: str = ""):
        """Open the list, or fit it to what is typed now."""
        editor = self.editor
        if editor.isReadOnly() or editor.textCursor().hasSelection():
            return self.hide()
        params = self.context()
        result = completion.complete(editor.toPlainText(), editor.textCursor().position(),
                                     library_loader().library, params)
        if result is None or not result.items:
            return self.hide()
        if not self.asked:
            # By itself: from two letters, or where it is clear what fits; not for parts of
            # words, nor for a word that is complete.
            clear = result.items[0].kind in ("value", "directive") or typed == "{"
            names = {i.label.lower() for i in result.items}
            if not (clear or len(result.typed) > 1) or not result.prefix \
                    or result.typed.lower() in names:
                return self.hide()
        self.result = result
        self.popup.restyle(editor.font(), editor.colors)
        self.popup.set_items(result.items)
        if self.window is not editor.window():
            self.window = editor.window()
            self.window.installEventFilter(self)
        self._place()
        self.popup.show()

    def _place(self):
        if self.result is None or not self.popup.count():
            return
        cursor = self.editor.textCursor()
        cursor.setPosition(min(self.result.start, len(self.editor.toPlainText())))
        rect = self.editor.cursorRect(cursor)
        viewport = self.editor.viewport()
        self.popup.place(QRect(viewport.mapToGlobal(rect.topLeft()) - QPoint(
            _ItemDelegate.MARK + 2, 0), rect.size()))

    def accept(self):
        row = self.popup.currentItem()
        if row is None or self.result is None:
            return self.hide()
        item: completion.Item = row.data(ITEM_ROLE)
        asked = item.text.endswith(('="', ": "))    # a value comes next: offer those
        self.hide()
        cursor = self.editor.textCursor()
        cursor.setPosition(self.result.start, cursor.MoveMode.KeepAnchor)
        cursor.insertText(item.text)
        self.editor.setTextCursor(cursor)
        if asked:
            self.update()
