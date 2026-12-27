"""Preferences dialog: pages chosen in a sidebar. The app's: General (language,
notification, the folder for the files passed between tasks), Colors (shell/color_page.py),
Toolbar (its items and their order, shell/toolbar_page.py) and Tools (the programs the tasks run, shell/tool_table.py). Then, under each task type's name,
the pages of its shared settings (``TaskType.create_settings``). OK saves all;
a page can be opened directly (``PreferencesDialog(parent, (owner, key), detail)``,
e.g. from a task's settings)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QStackedWidget, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from studio import notify, paths, tools
from studio.branding import APP_NAME
from studio.jobs.plan import is_job_id, folder_size, format_size
from studio.shell import i18n, theme
from studio.shell.color_page import ColorPage
from studio.shell.i18n import tr
from studio.shell.tool_table import ToolTable
from studio.shell.toolbar_page import ToolbarPage
from studio.taskkit.base import TaskSettings
from studio.taskkit.registry import REGISTRY
from studio.widgets import browse_button, with_browse

RESTART_NOTE = "The language changes when {app} is started again."
APP = ""                # the owner of the app's own pages
PAGE_ROLE = Qt.ItemDataRole.UserRole


class PreferencesDialog(QDialog):
    def __init__(self, parent: QWidget, page: tuple[str, str] | None = None, detail: str = ""):
        """``page``: (owner, key) to show first: owner "" for the app's ("general",
        "toolbar", "tools" ...), else a task type's id and its page's key; ``detail`` goes to the
        task's ``show_detail``."""
        super().__init__(parent)
        self.setWindowTitle(tr("Preferences"))
        self.sidebar = QTreeWidget(self)
        self.sidebar.setHeaderHidden(True)
        self.sidebar.setRootIsDecorated(False)
        self.sidebar.setIndentation(14)
        self.sidebar.setStyleSheet("QTreeWidget { border: none; background: transparent; }"
                                   "QTreeWidget { outline: 0; }"
                                   "QTreeWidget::item { padding: 3px 4px; }")
        self.stack = QStackedWidget(self)
        self.pages: dict[tuple[str, str], QTreeWidgetItem] = {}
        self.task_settings: dict[str, TaskSettings] = {}

        self._add_page(None, APP, "general", tr("General"),
                       tr("Language, notifications and the working files' folder."),
                       self._general_page())
        self.colors = ColorPage()
        self._add_page(None, APP, "colors", tr("Colors"), tr(
            "The colors of every window. A change shows at once; OK keeps it, Cancel puts "
            "the saved colors back."), self.colors)
        self.toolbar = ToolbarPage()
        self._add_page(None, APP, "toolbar", tr("Toolbar"), tr(
            "Drag the items to move, add or remove them; a double-click adds or removes one, "
            "too. Label: shown with its text, or as an icon only. A change shows at once; "
            "Cancel puts the toolbar back."), self.toolbar)
        self._add_page(None, APP, "tools", tr("Tools"), tr(
            "The programs and folders the tasks run. Empty: looked for next to the programs "
            "set here (ffprobe next to ffmpeg), then in PATH. Drop a program on a row to set "
            "it, or a folder to set every tool in it."), self._tools_page())
        for task_type in REGISTRY.ordered():
            settings = task_type.create_settings(self)
            if settings is None or not settings.pages:
                continue
            self.task_settings[task_type.id] = settings
            settings.show_page = lambda key, owner=task_type.id: self.show_page((owner, key))
            group = QTreeWidgetItem(self.sidebar, [task_type.tr(task_type.label)])
            font = QFont(group.font(0))
            font.setBold(True)
            group.setFont(0, font)
            group.setFlags(Qt.ItemFlag.ItemIsEnabled)     # a heading: its pages below
            for settings_page in settings.pages:
                self._add_page(group, task_type.id, settings_page.key,
                               task_type.tr(settings_page.title),
                               task_type.tr(settings_page.description)
                               if settings_page.description else "", settings_page.widget)
        self.sidebar.expandAll()
        self.sidebar.currentItemChanged.connect(self._page_chosen)
        self.sidebar.setFixedWidth(max(self.sidebar.sizeHintForColumn(0), 120) + 24)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.sidebar)
        body.addWidget(self.stack, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(buttons)

        self.resize(1000, 680)
        geometry = self._state().value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self.show_page(page or (APP, "general"), detail)

    # -- pages ----------------------------------------------------------------------
    def _add_page(self, group: QTreeWidgetItem | None, owner: str, key: str, title: str,
                  description: str, widget: QWidget) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel(title, page)
        font = QFont(heading.font())
        font.setPointSizeF(font.pointSizeF() * 1.35)
        font.setBold(True)
        heading.setFont(font)
        layout.addWidget(heading)
        if description:
            sub = QLabel(description, page)
            sub.setWordWrap(True)
            theme.muted(sub)
            layout.addWidget(sub)
        layout.addSpacing(6)
        layout.addWidget(widget, 1)
        self.stack.addWidget(page)
        item = QTreeWidgetItem(group if group is not None else self.sidebar, [title])
        item.setData(0, PAGE_ROLE, (owner, key, self.stack.count() - 1))
        self.pages[(owner, key)] = item

    def _page_chosen(self, item: QTreeWidgetItem | None, _previous=None) -> None:
        if item is not None and item.data(0, PAGE_ROLE):
            self.stack.setCurrentIndex(item.data(0, PAGE_ROLE)[2])

    def show_page(self, page: tuple[str, str], detail: str = "") -> None:
        owner, key = page
        item = self.pages.get((owner, key)) or next(
            (i for (o, _), i in self.pages.items() if o == owner), self.pages[(APP, "general")])
        self.sidebar.setCurrentItem(item)
        self._page_chosen(item)
        settings = self.task_settings.get(owner)
        if settings is not None and detail:
            settings.show_detail(item.data(0, PAGE_ROLE)[1], detail)

    @staticmethod
    def _state() -> QSettings:
        state = paths.window_settings()
        state.beginGroup("preferences")
        return state

    def _general_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        general = QGroupBox(tr("Display"), page)
        form = QFormLayout(general)
        self.language = QComboBox(general)
        for code, name in i18n.languages().items():
            self.language.addItem(name, code)
        self.language.setCurrentIndex(max(0, self.language.findData(i18n.saved_language())))
        form.addRow(tr("Language"), self.language)

        self.notify = QCheckBox(tr("Tell me when the queue has finished"), general)
        self.notify.setToolTip(tr("A Windows notification, when another program is in front. It "
                                  "has the number of jobs, not their names."))
        self.notify.setChecked(notify.wanted())
        form.addRow(tr("Notification"), self.notify)

        layout.addWidget(general)

        # Where the files passed between tasks go: each job gets <folder>\<job id>.
        work = QGroupBox(tr("Working files"), page)
        work_form = QFormLayout(work)
        self.work_folder = QLineEdit(paths.saved_work_folder(), work)
        self.work_folder.setPlaceholderText(str(paths.system_work_root()))
        self.work_folder.setMinimumWidth(360)
        browse = browse_button(None, tr("Choose a folder..."), self._pick_work_folder)
        work_form.addRow(tr("Folder"), with_browse(self.work_folder, browse, work))
        note = QLabel(tr("The files passed between tasks and each task's work files go in a "
                         "folder per job here. It is deleted when the job is done and kept "
                         "when the job fails or is stopped, so that it can resume. Empty: the "
                         "system's temporary folder."), work)
        note.setWordWrap(True)
        theme.muted(note)
        work_form.addRow(note)
        layout.addWidget(work)
        # A running job keeps the folder it started with; changing it then would leave
        # its folder where the app no longer looks (stop, remove, resume).
        runner = getattr(self.parent(), "runner", None)
        if runner is not None and runner.active:
            for widget in (self.work_folder, browse):
                widget.setEnabled(False)
            self.work_folder.setToolTip(tr("Can be changed while no job is running."))
        layout.addStretch(1)
        return page

    def _tools_page(self) -> QWidget:
        """The programs and folders the tasks run (what each needs is the task's own)."""
        self.tools = ToolTable()
        return self.tools

    def _pick_work_folder(self) -> None:
        start = self.work_folder.text().strip() or str(paths.system_work_root())
        folder = QFileDialog.getExistingDirectory(self, tr("Working files"), start)
        if folder:
            self.work_folder.setText(str(Path(folder)))

    def _checked_work_folder(self) -> str | None:
        """The working files' folder as it will be saved; None (and a message) if it cannot
        be used. Nothing is saved yet (the task pages may still refuse to close)."""
        text = self.work_folder.text().strip()
        if text and text != paths.saved_work_folder():
            folder = Path(text)
            if not folder.is_absolute():
                QMessageBox.warning(self, tr("Working files"),
                                    tr("Enter a full path, with its drive (e.g. D:\\Work)."))
                return None
            try:
                folder.mkdir(parents=True, exist_ok=True)
                probe = folder / ".write-test"
                probe.write_bytes(b"")
                probe.unlink()
            except OSError as error:
                QMessageBox.warning(self, tr("Working files"),
                                    tr("This folder cannot be used: {error}").format(error=error))
                return None
            text = str(folder)
        return text

    def _save_work_folder(self, text: str) -> None:
        if text == paths.saved_work_folder():
            return
        old_root = paths.default_work_root()
        paths.save_work_folder(text)
        if paths.default_work_root() != old_root:
            self._report_old_folders(old_root)

    def _report_old_folders(self, old_root: Path) -> None:
        """Job folders already in the old place stay there and are no longer used."""
        try:
            folders = [p for p in old_root.iterdir() if p.is_dir() and is_job_id(p.name)]
        except OSError:
            return
        if folders:
            size = sum(folder_size(folder) for folder in folders)
            QMessageBox.information(self, tr("Working files"), tr(
                "{count} job folders ({size}) stay in {folder}. They are not used from now "
                "on: a job stopped or failed before keeps its intermediate files there and "
                "starts over. Set the folder back to resume them, or delete them.").format(
                    count=len(folders), size=format_size(size), folder=old_root))

    def _tasks_can_close(self) -> bool:
        return all(settings.can_close() for settings in self.task_settings.values())

    def reject(self) -> None:
        if self._tasks_can_close():
            self.colors.revert()
            self.toolbar.revert()
            super().reject()

    def done(self, result: int) -> None:
        self._state().setValue("geometry", self.saveGeometry())
        super().done(result)
        for settings in self.task_settings.values():
            settings.closed()

    def accept(self) -> None:
        if not self._tasks_can_close():
            return
        work_folder = self._checked_work_folder()
        if work_folder is None:
            self.show_page((APP, "general"))
            return
        for settings in self.task_settings.values():
            if not settings.apply():
                return
        self._save_work_folder(work_folder)
        if self.notify.isChecked() != notify.wanted():
            notify.save_wanted(self.notify.isChecked())
        values = {name: path for name, path in self.tools.values().items() if path}
        if values != tools.configured():
            tools.save(values)
        self.colors.save()
        self.toolbar.save()
        code = self.language.currentData()
        if code != i18n.saved_language():
            i18n.save_language(code)
            # In the language now shown, then in the chosen one.
            message = tr(RESTART_NOTE).format(app=APP_NAME)
            chosen = RESTART_NOTE if code == i18n.DEFAULT_LANGUAGE else \
                i18n.read_translation(code).get(RESTART_NOTE)
            if chosen and chosen.format(app=APP_NAME) != message:
                message += "\n" + chosen.format(app=APP_NAME)
            QMessageBox.information(self, tr("Language"), message)
        super().accept()
