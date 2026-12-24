"""The list of what a script can use: the variables the app sets, the directives and a few
lines to start from, each with what it is. Choosing one puts it in the script."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QMenu, QPlainTextEdit, QToolButton, QTreeWidget, QTreeWidgetItem, QWidget, QWidgetAction,
)

from studio import icons

from ..core.completion import DGINDEX_VARIABLES, DIRECTIVES, EXAMPLES, SCRIPT_VARIABLES
from ..i18n import tr

CHOICE = Qt.ItemDataRole.UserRole       # (the text, how it is inserted); none: a heading


def insert_word(editor: QPlainTextEdit, text: str) -> None:
    """At the cursor (in place of the selection)."""
    editor.textCursor().insertText(text)


def insert_line(editor: QPlainTextEdit, text: str) -> None:
    """On a line of its own: the cursor's if that is empty, else a new one above it."""
    cursor = editor.textCursor()
    cursor.beginEditBlock()
    cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
    if cursor.block().text().strip():
        cursor.insertText("\n")
        cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock)
    cursor.insertText(text)
    cursor.endEditBlock()
    editor.setTextCursor(cursor)


class VariableList(QTreeWidget):
    """Names (in the editor's font) and what they are, under headings."""

    def __init__(self, editor: QPlainTextEdit, chosen: Callable[[], None]):
        super().__init__()
        self.editor, self.chosen = editor, chosen
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.TextElideMode.ElideNone)
        for title, items, insert in (
                (tr("Variables"), SCRIPT_VARIABLES, insert_word),
                (tr("Variables after the DGIndex task"), DGINDEX_VARIABLES, insert_word),
                (tr("Directives (comment lines)"),
                 {f"# @{name}: ": detail for name, detail in DIRECTIVES.items()}, insert_line),
                (tr("Examples"), EXAMPLES, insert_line)):
            heading = QTreeWidgetItem(self, [title])
            heading.setFlags(Qt.ItemFlag.ItemIsEnabled)
            heading.setFirstColumnSpanned(True)
            font = heading.font(0)
            font.setBold(True)
            heading.setFont(0, font)
            for text, detail in items.items():
                item = QTreeWidgetItem(self, [f"  {text.strip()}", tr(detail)])
                item.setData(0, CHOICE, (text, insert))
        self.itemEntered.connect(self._entered)
        self.itemClicked.connect(lambda item, _column: self._choose(item))

    def prepare(self) -> None:
        """Before it is shown: the editor's font, the size of all of it."""
        for item in self._items():
            if item.data(0, CHOICE):
                item.setFont(0, self.editor.font())
        self.setCurrentItem(None)
        self.setFocus()     # (the arrow keys, once the menu is up)
        width = 0
        for column in range(2):
            self.resizeColumnToContents(column)
            self.setColumnWidth(column, self.columnWidth(column) + 16)
            width += self.columnWidth(column)
        height = sum(self.visualItemRect(item).height() for item in self._items())
        available = self.editor.screen().availableGeometry().height() - 60
        scrolls = height > available
        self.setFixedSize(width + 2 * self.frameWidth()
                          + (self.verticalScrollBar().sizeHint().width() if scrolls else 0),
                          min(height, available) + 2 * self.frameWidth())

    def _items(self) -> list[QTreeWidgetItem]:
        return [self.topLevelItem(row) for row in range(self.topLevelItemCount())]

    def _entered(self, item: QTreeWidgetItem) -> None:
        self.setCurrentItem(item if item.data(0, CHOICE) and not self.editor.isReadOnly()
                            else None)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem():
            self._choose(self.currentItem())
        else:
            super().keyPressEvent(event)

    def _choose(self, item: QTreeWidgetItem) -> None:
        choice = item.data(0, CHOICE)
        if not choice or self.editor.isReadOnly() or not self.editor.isEnabled():
            return
        self.chosen()
        text, insert = choice
        insert(self.editor, text)
        self.editor.setFocus()


def variable_button(editor: QPlainTextEdit, parent: QWidget | None = None) -> QToolButton:
    """The button for a script editor that opens the list."""
    button = icons.tool_button(parent, "variables", tr(
        "Variables, directives and examples: what a script can use (choose one to put it "
        "in the script)"))
    menu = QMenu(button)
    names = VariableList(editor, menu.close)
    action = QWidgetAction(menu)
    action.setDefaultWidget(names)
    menu.addAction(action)
    menu.aboutToShow.connect(names.prepare)
    button.setMenu(menu)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    button.names = names
    return button
