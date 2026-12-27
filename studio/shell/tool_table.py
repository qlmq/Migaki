"""Preferences > Tools: the external programs (and folders) the tasks run.

One row per tool the app or a loaded task type uses (``tools.requested``),
then the tools set in data/tools.json that none uses now (kept, so a task
folder put back finds its path). Each row: the name (its description as the
tooltip), the path (empty: where it is found instead, in gray; a tool that is not
found and has an installer: "Install...", shell/install_dialog.py), a browse button, whether it is found and which tasks use it. Dropping a program on a
row sets its path; dropping a folder (or programs) sets every tool found
there by name (``<folder>\\bin`` too). ``values()`` gives the table to save.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QWidget,
)

from studio import tools
from studio.branding import APP_NAME
from studio.shell import theme
from studio.shell.i18n import tr
from studio.shell.install_dialog import InstallDialog
from studio.taskkit.registry import REGISTRY
from studio.widgets import browse_button

NAME, PATH, BROWSE, STATE, USERS = range(5)


class ToolTable(QTableWidget):
    def __init__(self, parent: QWidget | None = None, task_types=None):
        super().__init__(0, 5, parent)
        self.setHorizontalHeaderLabels([tr("Name"), tr("Path"), "", tr("Found"), tr("Used by")])
        header = self.horizontalHeader()
        header.setSectionResizeMode(PATH, QHeaderView.ResizeMode.Stretch)
        for column in (NAME, BROWSE, STATE, USERS):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.verticalHeader().hide()
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.edits: dict[str, QLineEdit] = {}
        self.specs: dict[str, tools.Tool] = {}
        self.install_buttons: dict[str, QPushButton] = {}
        saved = tools.configured()
        wanted = tools.requested(REGISTRY.ordered() if task_types is None else task_types)
        for name, request in wanted.items():
            self._add_row(name, request.tool, saved.get(name, ""), self._users(request),
                          self._description(request),
                          request.described_by.tr if request.described_by is not None else tr)
        for name, path in saved.items():
            if name not in wanted:
                self._add_row(name, tools.Tool(name), path, tr("(no task now)"), "")
        self.refresh()

    # -- rows ---------------------------------------------------------------------
    @staticmethod
    def _users(request: tools.Requested) -> str:
        names = [APP_NAME] if request.app else []
        names += [t.tr(t.label) for t in request.task_types]
        return ", ".join(names)

    @staticmethod
    def _description(request: tools.Requested) -> str:
        text = request.tool.description
        if not text:
            return ""
        return request.described_by.tr(text) if request.described_by is not None else tr(text)

    def _add_row(self, name: str, tool: tools.Tool, path: str, users: str,
                 description: str, translate=tr) -> None:
        row = self.rowCount()
        self.insertRow(row)
        item = QTableWidgetItem(name)
        tip = description
        if tool.folder:
            tip = (tip + "\n" if tip else "") + tr("A folder")
        if tool.optional:
            tip = (tip + "\n" if tip else "") + tr("Optional")
        item.setToolTip(tip)
        self.setItem(row, NAME, item)
        edit = QLineEdit(path, self)
        edit.setFrame(False)
        edit.setToolTip(tip)
        edit.textChanged.connect(self.refresh)
        self.setCellWidget(row, PATH, edit if tool.installer is None
                           else self._with_install(name, tool, edit, translate))
        browse = browse_button(self, tr("Choose the folder...") if tool.folder
                               else tr("Choose the program..."), lambda n=name: self._browse(n))
        self.setCellWidget(row, BROWSE, browse)
        self.setItem(row, STATE, QTableWidgetItem())
        users_item = QTableWidgetItem(users)
        users_item.setToolTip(users)
        self.setItem(row, USERS, users_item)
        self.edits[name] = edit
        self.specs[name] = tool

    def _with_install(self, name: str, tool: tools.Tool, edit: QLineEdit, translate) -> QWidget:
        holder = QWidget(self)
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(4)
        line.addWidget(edit, 1)
        button = QPushButton(tr("Install..."), holder)
        button.setToolTip(tr("Shows what is downloaded and its licenses first"))
        button.clicked.connect(lambda _checked=False: self._install(name, tool, translate))
        line.addWidget(button)
        self.install_buttons[name] = button
        return holder

    def _install(self, name: str, tool: tools.Tool, translate) -> None:
        dialog = InstallDialog(self, tool.installer, translate)
        dialog.exec()
        if dialog.installed is not None:
            self.edits[name].clear()       # found in engines/ without a path
        dialog.deleteLater()
        self.refresh()

    def values(self) -> dict[str, str]:
        return {name: edit.text().strip() for name, edit in self.edits.items()}

    def refresh(self) -> None:
        """Show where each tool is found with the paths as typed (each depends on the
        others: ffprobe next to ffmpeg)."""
        paths = self.values()
        for row in range(self.rowCount()):
            name = self.item(row, NAME).text()
            tool = self.specs[name]
            path, where, other = tools.found(name, tool, paths)
            edit = self.edits[name]
            if not edit.text().strip():
                if path is None:
                    edit.setPlaceholderText(tr("(not found)") if not tool.optional
                                            else tr("(optional)"))
                elif where == tools.NEXT_TO:
                    edit.setPlaceholderText(tr("{path} (next to {tool})").format(path=path, tool=other))
                elif where == tools.PATH:
                    edit.setPlaceholderText(tr("{path} (PATH)").format(path=path))
                else:
                    edit.setPlaceholderText(path)
            if name in self.install_buttons:
                self.install_buttons[name].setVisible(
                    path is None and not tool.installer.folder.exists())
            state = self.item(row, STATE)
            if path is not None:
                state.setText("✓")
                state.setForeground(theme.color("success"))
                state.setToolTip(path)
            elif tool.optional and where != tools.MISSING:
                state.setText("")
                state.setToolTip("")
            else:
                state.setText(tr("Not there") if where == tools.MISSING else tr("Not found"))
                state.setForeground(theme.color("error"))
                state.setToolTip(tr("Set its path (or drop the program here)."))

    def _browse(self, name: str) -> None:
        edit = self.edits[name]
        start = edit.text().strip() or edit.placeholderText().split(" (")[0]
        if self.specs[name].folder:
            path = QFileDialog.getExistingDirectory(self, tr("The folder of {tool}").format(
                tool=name), start)
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, tr("The program of {tool}").format(tool=name), start,
                tr("Programs (*.exe *.bat *.cmd);;All files (*)"))
        if path:
            edit.setText(str(Path(path)))

    # -- drops ----------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if not paths:
            return
        event.acceptProposedAction()
        row = self.rowAt(event.position().toPoint().y())
        self.dropped(paths, self.item(row, NAME).text() if row >= 0 else None)

    def dropped(self, paths: list[Path], on: str | None = None) -> list[str]:
        """Set the paths from dropped files: one dropped on a tool's row is its path;
        else programs (and the ones in dropped folders) set the tools of their name.
        Returns the names set."""
        if on is not None and len(paths) == 1 and \
                (paths[0].is_dir() if self.specs[on].folder else paths[0].is_file()):
            self.edits[on].setText(str(paths[0]))
            return [on]
        names = {name.lower(): name for name in self.edits}
        done = []
        for path in paths:
            if path.is_dir():
                candidates = [f for folder in (path, path / "bin") if folder.is_dir()
                              for f in folder.iterdir() if f.suffix.lower() in (".exe", ".bat", ".cmd")]
            else:
                candidates = [path]
            for file in candidates:
                name = names.get(file.stem.lower())
                if name is not None and not self.specs[name].folder:
                    self.edits[name].setText(str(file))
                    done.append(name)
        return done
