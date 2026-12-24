"""A job's input files, read one after another in this order (AvsBatch's input list).

Add, remove and reorder them with the buttons at the right end of the
section's title line, by dragging within the list,
or by dropping files and folders from Explorer (a folder adds its video files,
in natural order). A job keeps at least one file.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget,
)

from studio.media import folder_videos
from studio.shell import theme
from studio.shell.i18n import tr
from studio.widgets import Section

MAX_ROWS = 6
PATH_ROLE = Qt.ItemDataRole.UserRole


def dropped_files(urls) -> list[str]:
    """Local files, and the video files of folders, in the order dropped."""
    files: list[str] = []
    for url in urls:
        if not url.isLocalFile():
            continue
        path = Path(url.toLocalFile())
        if path.is_dir():
            files += [str(p) for p in folder_videos(path)]
        elif path.is_file():
            files.append(str(path))
    return files


class _List(QListWidget):
    files_dropped = Signal(list, int)   # paths, the row they go before

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setUniformItemSizes(True)
        self.accept_files = True

    def _external(self, event) -> bool:
        return event.source() is not self and event.mimeData().hasUrls()

    def dragEnterEvent(self, event) -> None:
        if self._external(event):
            if self.accept_files:
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if self._external(event):
            if self.accept_files:
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if self._external(event):
            if not self.accept_files:
                event.ignore()
                return
            event.acceptProposedAction()
            item = self.itemAt(event.position().toPoint())
            row = self.row(item) if item is not None else self.count()
            if item is not None and event.position().y() > self.visualItemRect(item).center().y():
                row += 1
            self.files_dropped.emit(dropped_files(event.mimeData().urls()), row)
            return
        super().dropEvent(event)


class InputList(QWidget):
    changed = Signal(list)   # the new list of paths

    def __init__(self, section: Section):
        super().__init__(section.body)
        self.section = section
        self.read_only = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.list = _List(self)
        self.list.files_dropped.connect(self._insert)
        self.list.model().rowsMoved.connect(lambda *_: QTimer.singleShot(0, self._emit))
        self.list.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.list)
        self.add_button = section.add_button(
            "add", tr("Add files to this job (read after the others). Files and folders can "
                      "also be dropped on the list"), self._add)
        self.remove_button = section.add_button(
            "delete", tr("Remove the selected files from this job"), self._remove)
        self.up_button = section.add_button("up", tr("Move up (read earlier)"),
                                            lambda: self._move(-1))
        self.down_button = section.add_button("down", tr("Move down (read later)"),
                                              lambda: self._move(1))
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        theme.themed(self.note, "color: @warning;")
        self.note.hide()
        layout.addWidget(self.note)

    # -- showing ------------------------------------------------------------------
    def paths(self) -> list[str]:
        return [self.list.item(i).data(PATH_ROLE) for i in range(self.list.count())]

    def set_paths(self, paths: list[str], read_only: bool) -> None:
        if paths == self.paths() and read_only == self.read_only:
            return
        self.read_only = read_only
        self.list.clear()
        for path in paths:
            item = QListWidgetItem(path, self.list)
            item.setData(PATH_ROLE, path)
            item.setToolTip(path)
        self.list.accept_files = not read_only
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop if read_only
                                  else QAbstractItemView.DragDropMode.InternalMove)
        self.list.setAcceptDrops(not read_only)
        self.section.set_note("" if len(paths) < 2 else tr(
            "({count} files, joined in this order)").format(count=len(paths)))
        rows = min(max(len(paths), 1), MAX_ROWS)
        self.list.setFixedHeight(rows * max(self.list.sizeHintForRow(0), 18)
                                 + 2 * self.list.frameWidth() + 4)
        self._update_buttons()

    def set_note(self, text: str) -> None:
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def _update_buttons(self) -> None:
        rows = sorted(self.list.row(item) for item in self.list.selectedItems())
        count = self.list.count()
        editable = not self.read_only
        self.add_button.setEnabled(editable)
        self.remove_button.setEnabled(editable and bool(rows) and len(rows) < count)
        self.up_button.setEnabled(editable and bool(rows) and rows[0] > 0)
        self.down_button.setEnabled(editable and bool(rows) and rows[-1] < count - 1)

    # -- editing ------------------------------------------------------------------
    def _emit(self) -> None:
        self._update_buttons()
        self.changed.emit(self.paths())

    def _insert(self, files: list[str], row: int) -> None:
        if self.read_only or not files:
            return
        paths = self.paths()
        paths[row:row] = files
        self.set_paths(paths, False)
        for index in range(row, row + len(files)):
            self.list.item(index).setSelected(True)
        self._emit()

    def _add(self) -> None:
        start = str(Path(self.paths()[-1]).parent) if self.paths() else ""
        files, _ = QFileDialog.getOpenFileNames(self, tr("Add files to the job"), start)
        self._insert([str(Path(f)) for f in files], self.list.count())

    def _remove(self) -> None:
        rows = {self.list.row(item) for item in self.list.selectedItems()}
        paths = [p for i, p in enumerate(self.paths()) if i not in rows]
        if self.read_only or not rows or not paths:
            return
        self.set_paths(paths, False)
        self._emit()

    def _move(self, step: int) -> None:
        rows = sorted(self.list.row(item) for item in self.list.selectedItems())
        paths = self.paths()
        if self.read_only or not rows or rows[0] + step < 0 or rows[-1] + step >= len(paths):
            return
        moved = [paths[i] for i in rows]
        rest = [p for i, p in enumerate(paths) if i not in rows]
        at = rows[0] + step
        rest[at:at] = moved
        self.set_paths(rest, False)
        for index in range(at, at + len(moved)):
            self.list.item(index).setSelected(True)
        self._emit()
