"""Main window: job list | settings / job log / info, with the overall log below.

The job list is drawn like AvsBatch's (three lines per job, a status stripe on
the left, see job_list.py). A double click on the handle beside the settings, or above the
overall log, folds that part away, and back. The toolbar's items and their order are the
user's (toolbar.py).
"""

from __future__ import annotations

import html
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QShortcut, QTextOption
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QLabel, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QSizePolicy, QTabWidget, QTextBrowser, QToolBar, QToolButton, QWidget,
    QWidgetAction,
)

from studio import data_files, icons, memory, toolbar, tools
from studio.branding import APP_NAME
from studio.grouped_choice import GroupedCombo, category_label, fill_choices
from studio.job_list import JobList, format_clock
from studio.job_panel import JobPanel
from studio.jobs.checks import changed_since_run, memory_shortage
from studio.jobs.job import (
    CANCELED, DONE, FAILED, RUNNING, SKIPPED, STATUS_LABELS, STATUS_ROLES, WAITING, Job,
)
from studio.jobs.model import JobModel, short_error, task_name
from studio.jobs.plan import (
    format_size, intermediate_size, planned_output, remove_work_dir, saved_log, unused_work_dirs,
    work_dir,
)
from studio.jobs.runner import QueueRunner
from studio.jobs.workflows import WorkflowStore, new_job_tasks
from studio.media import folder_videos
from studio.notify import Notifier, wanted as notify_wanted
from studio.paths import data_dir, window_settings
from studio.shell import theme
from studio.shell.i18n import tr
from studio.shell.preferences import PreferencesDialog
from studio.shell.title_bar import RESIZE_BORDER, TitleBar, WindowsFrame, custom_frame_wanted
from studio.taskkit.registry import PATH_VARIABLE, REGISTRY, TASKS_DIR, private_task_ids
from studio.widgets import GripSplitter
from studio.workflow_lists import workflow_arrangement, workflow_items, workflow_organizer

LEVEL_ROLES = {"info": "info", "ok": "success", "warn": "warning", "error": "error"}
EVENTS_KEPT = 2000    # the app's log lines kept to show again in new colors


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.model = JobModel(self)
        self.workflows = WorkflowStore()
        self.workflows.renamed = self._workflow_renamed
        self.runner = QueueRunner(lambda: self.model.jobs, self)
        self._quitting = False  # closing once the running job has stopped
        self._finished: list[str] = []      # how the jobs of this run of the queue ended
        self._run_started = 0.0
        self.notifier = Notifier(self)
        self.notifier.clicked.connect(self.bring_to_front)

        # -- widgets ----------------------------------------------------------
        self.job_list = JobList(self)
        self.job_list.setModel(self.model)
        self.job_list.files_dropped.connect(self.add_paths)
        self.job_list.rows_dropped.connect(self._move_selected_to)
        self.job_list.selectionModel().selectionChanged.connect(self._selection_changed)
        self.job_list.customContextMenuRequested.connect(self._job_menu)
        self.job_list.doubleClicked.connect(
            lambda index: self._open_output(self.model.jobs[index.row()]))

        self.job_panel = JobPanel(self.workflows, self)
        self.job_panel.jobs_edited.connect(self._jobs_edited)
        self.job_panel.workflows_changed.connect(self._fill_workflows)
        self.job_panel.log_requested.connect(lambda: self.tabs.setCurrentWidget(self.job_log))
        self.job_panel.requeue_requested.connect(self._requeue)
        self.job_panel.settings_requested.connect(
            lambda type_id, key, detail: self._preferences((type_id, key), detail))
        theme.notifier.changed.connect(self._colors_changed)
        self.job_log = QPlainTextEdit(self)
        self.job_log.setReadOnly(True)
        self.job_log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.job_log.setStyleSheet("font-family: Consolas, 'MS Gothic', monospace;")
        self.info = QTextBrowser(self)
        self.info.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self.job_panel, tr("Settings"))
        self.tabs.addTab(self.job_log, tr("Log"))
        self.tabs.addTab(self.info, tr("Info"))

        self.global_log = QPlainTextEdit(self)
        self.global_log.setReadOnly(True)
        self._events: list[tuple[str, str, str]] = []   # (time, level, message), to color again
        self._job_states: dict[str, tuple] = {}   # job id -> the state last shown (_job_updated)

        self.top_split = GripSplitter(Qt.Orientation.Horizontal, self)
        self.top_split.addWidget(self.job_list)
        self.top_split.addWidget(self.tabs)
        self.top_split.setStretchFactor(0, 2)
        self.top_split.setStretchFactor(1, 3)
        self.main_split = GripSplitter(Qt.Orientation.Vertical, self)
        self.main_split.addWidget(self.top_split)
        self.main_split.addWidget(self.global_log)
        self.main_split.setStretchFactor(0, 4)
        self.main_split.setStretchFactor(1, 1)
        # (beside a folded part: the window's edge, which resizes the window)
        self.top_split.set_foldable(1, tr("Double-click: hide the settings / back"),
                                    RESIZE_BORDER)
        self.main_split.set_foldable(1, tr("Double-click: hide the log / back"), RESIZE_BORDER)
        self.setCentralWidget(self.main_split)

        self._build_toolbar()
        # On Windows the toolbar goes into the title bar (shell/title_bar.py),
        # with the preferences button next to the minimize button.
        self._frame: WindowsFrame | None = None
        if custom_frame_wanted():
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
            self.title_bar = TitleBar(self, self.toolbar)
            self.title_bar.prefs_button.setToolTip(tr("Preferences"))
            self.title_bar.prefs_button.clicked.connect(lambda: self._preferences())
            self.setMenuWidget(self.title_bar)
            self._frame = WindowsFrame(self, self.title_bar)
        else:
            self.addToolBar(self.toolbar)
        self._frame_installed = False

        # -- runner -----------------------------------------------------------
        self.runner.job_updated.connect(self._job_updated)
        self.runner.job_log.connect(self._job_log_line)
        self.runner.job_started.connect(self._job_started)
        self.runner.job_finished.connect(self._job_finished)
        self.runner.running_changed.connect(self._running_changed)

        self._save_timer = QTimer(self, singleShot=True, interval=400)
        self._save_timer.timeout.connect(self.model.save)
        self._tick = QTimer(self, interval=1000)
        self._tick.timeout.connect(self._refresh_running)
        self._tick.start()

        self._restore_window()
        self._running_changed(False)
        self.log_event("info", tr("Started (data folder: {path})").format(path=data_dir()))
        self._log_task_types()
        self._report_unused_work_dirs()
        self._selection_changed()
        tools.configured()   # a tools.json that cannot be read is set aside now (reported below)
        self._reported_problems = len(data_files.LOAD_PROBLEMS)
        if data_files.LOAD_PROBLEMS:
            QTimer.singleShot(0, self._report_load_problems)

    def _log_task_types(self) -> None:
        here = [t.id for t in REGISTRY.ordered() if t.folder.parent.resolve() == TASKS_DIR.resolve()]
        elsewhere = [t.id for t in REGISTRY.ordered() if t.id not in here]
        self.log_event("info", tr("Task types: {names}").format(names=", ".join(here) or "-"))
        QTimer.singleShot(0, self._log_private_tasks)   # runs git: not before the window shows
        if elsewhere:
            self.log_event("info", tr("From {variable}: {names}").format(
                variable=PATH_VARIABLE, names=", ".join(elsewhere)))
        for problem in REGISTRY.problems:
            self.log_event("error", tr("Task type not loaded: ") + problem)

    def _log_private_tasks(self) -> None:
        private = private_task_ids(REGISTRY)
        if private:
            # Not in git: a reminder for a folder meant to be published (add it to .gitignore).
            self.log_event("info", tr("Private (not in git): {names}").format(names=", ".join(private)))

    def _report_load_problems(self) -> None:
        """Files written by another version were set aside, not read."""
        for problem in data_files.LOAD_PROBLEMS:
            self.log_event("error", tr("Set aside a file that cannot be read: ") + problem)
        QMessageBox.warning(
            self, tr("Cannot read the saved files"),
            tr("These files have entries this version cannot use. They were not read but "
               "renamed and kept; {app} started without them.").format(app=APP_NAME)
            + "\n" + tr("Folder: {path}").format(path=data_dir()) + "\n\n"
            + "\n\n".join(data_files.LOAD_PROBLEMS))

    # -- toolbar ----------------------------------------------------------------
    def _build_toolbar(self) -> None:
        """Every item there can be (``self._tool_items``: by its name in toolbar.py, the
        actions that show it), then those chosen on the toolbar (``show_toolbar``). The items'
        widgets are kept for as long as the window, on the toolbar or not."""
        bar = self.toolbar = QToolBar("main", self)
        bar.setMovable(False)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        bar.customContextMenuRequested.connect(self._toolbar_menu)
        self._tool_items: dict[str, list[QAction]] = {}
        self._gaps: list[QAction] = []          # separators and spaces, made for each layout
        self.counts_separator: QAction | None = None
        buttons: list[QToolButton] = []
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        bar.setIconSize(QSize(icons.SIZE, icons.SIZE))

        def item(name: str, *widgets: QWidget) -> None:
            """What shows the item ``name``."""
            for widget in widgets:
                shown = QWidgetAction(self)
                shown.setDefaultWidget(widget)
                self._tool_items.setdefault(name, []).append(shown)

        def button_for(act: QAction) -> QToolButton:
            button = QToolButton(bar)
            button.setToolButtonStyle(bar.toolButtonStyle())
            button.setIconSize(bar.iconSize())
            button.setDefaultAction(act)
            buttons.append(button)
            return button

        def action(name, icon_name, text, slot):
            act = QAction(icons.icon(icon_name, self), text, self)
            act.triggered.connect(slot)
            item(name, button_for(act))
            return act

        add = action("add", "add", tr("Add..."), self._add_dialog)
        add.setShortcut(QKeySequence("Ctrl+O"))
        self.addAction(add)         # (the key works also without the button)
        # The tasks that added or dropped files get.
        self.workflow_combo = GroupedCombo(self)
        self.workflow_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.workflow_combo.setToolTip(tr("Workflow for new jobs: the tasks that added or dropped "
                                          "files get (saved and managed on the settings tab)"))
        self.workflow_combo.activated.connect(self._workflow_chosen)
        self.workflow_combo.organizer = workflow_organizer(self.workflows)
        self.workflow_combo.arranged.connect(self._fill_workflows)
        # (Not the selected jobs', as on the settings tab.)
        self.new_jobs_label = QLabel(tr("New jobs:"), self)
        self.new_jobs_label.setContentsMargins(6, 0, 4, 0)
        self.new_jobs_label.setToolTip(self.workflow_combo.toolTip())
        theme.muted(self.new_jobs_label)
        item("workflow", self.new_jobs_label, self.workflow_combo)
        self.new_jobs_action = self._tool_items["workflow"][0]
        self._fill_workflows()

        def menu_button(name: str, act: QAction) -> QMenu:
            """A toolbar button for ``act`` with a menu at its arrow."""
            button = button_for(act)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            button.setMenu(QMenu(button))
            item(name, button)
            return button.menu()

        self.start_action = QAction(icons.icon("start", self), tr("Start"), self)
        self.start_action.setToolTip(tr("Run the waiting jobs, from the top of the list"))
        self.start_action.triggered.connect(self._start)
        menu = menu_button("start", self.start_action)
        menu.addAction(tr("Run all waiting jobs"), self._start)
        menu.addAction(tr("Run only the selected jobs"), self._start_selected)
        self.stop_action = QAction(icons.icon("stop", self), tr("Stop"), self)
        self.stop_action.setToolTip(tr("Cancel the running job and stop"))
        self.stop_action.triggered.connect(self._stop)
        menu = menu_button("stop", self.stop_action)
        menu.addAction(tr("Cancel the running job and stop"), self._stop)
        self.stop_after_action = menu.addAction(tr("Stop when the running job is done"))
        self.stop_after_action.setCheckable(True)
        self.stop_after_action.triggered.connect(self._stop_after_current)
        # Delete: the button removes the selected jobs, its menu removes by status.
        # The Delete key only while the job list has the focus: it is also pressed in the
        # settings' fields and lists.
        remove_selected = QAction(icons.icon("remove", self), tr("Remove"), self)
        remove_selected.setToolTip(tr("Remove the selected jobs from the list (Delete key in "
                                      "the list)"))
        remove_selected.triggered.connect(self._remove_selected)
        self.delete_key = self._list_key(QKeySequence.StandardKey.Delete, self._remove_selected)
        self.duplicate_key = self._list_key("Ctrl+D", self._duplicate)
        menu = menu_button("remove", remove_selected)
        menu.addAction(tr("Remove selected jobs"), self._remove_selected)
        menu.addSeparator()
        menu.addAction(tr("Remove finished jobs"), lambda: self._remove_by_status(
            (DONE,), tr("No finished jobs"), tr("Remove {count} finished job(s) from the list?"),
            tr("Removed {count} finished job(s)")))
        menu.addAction(tr("Remove failed and canceled jobs"), lambda: self._remove_by_status(
            (FAILED, CANCELED), tr("No failed or canceled jobs"),
            tr("Remove {count} failed or canceled job(s) from the list?"),
            tr("Removed {count} failed or canceled job(s)")))
        menu.addAction(tr("Remove all jobs"), lambda: self._remove_by_status(
            None, tr("No jobs"), tr("Remove all {count} job(s) from the list?"),
            tr("Removed {count} job(s)")))
        menu.addSeparator()
        menu.addAction(tr("Remove unused working folders..."), self._remove_unused_work_dirs)
        action("requeue", "requeue", tr("Requeue"), self._requeue)
        skip = action("skip", "skip", tr("Skip"), self._toggle_skip)
        skip.setToolTip(tr("Skip: the queue does not run the selected jobs (their settings can "
                           "still be edited); again, or Requeue, to run them"))
        duplicate = action("duplicate", "duplicate", tr("Duplicate"), self._duplicate)
        duplicate.setToolTip(tr("Add a copy of the selected jobs (Ctrl+D in the list)"))
        self.queue_label = QLabel(self)
        self.queue_label.setContentsMargins(6, 0, 6, 0)  # like a tool button's padding
        item("queue", self.queue_label)
        self.counts_label = QLabel(self)
        self.counts_label.setContentsMargins(6, 0, 6, 0)
        item("counts", self.counts_label)
        if not custom_frame_wanted():       # (else beside the minimize button)
            action("preferences", "settings", tr("Preferences..."), lambda: self._preferences())
        # The icons centred on the text, a little apart.
        icons.text_beside_icon(buttons)
        self._tooltips = {act: act.toolTip() for act in
                          (button.defaultAction() for button in buttons)}
        self.show_toolbar(toolbar.load(), toolbar.load_unlabeled())
        bar.installEventFilter(self)

    def show_toolbar(self, names: list[str], unlabeled: set[str] | None = None) -> None:
        """Put these items (toolbar.py) on the toolbar, from left to right; ``unlabeled``: the
        ones without their label (None: as they are)."""
        bar = self.toolbar
        if unlabeled is not None:
            self._show_labels(unlabeled)
        for act in bar.actions():
            bar.removeAction(act)
        for act in self._gaps:
            act.deleteLater()
        self._gaps = []
        # (a label's own state: _fit_toolbar and _update_queue_label hide it when needed)
        self._shown_items = list(names)
        for name in [*names, "preferences"]:
            if name in toolbar.GAPS:
                gap = QAction(self) if name == toolbar.SEPARATOR else QWidgetAction(self)
                if name == toolbar.SEPARATOR:
                    gap.setSeparator(True)
                else:
                    spacer = QWidget(bar)
                    spacer.setSizePolicy(QSizePolicy.Policy.Expanding,
                                         QSizePolicy.Policy.Preferred)
                    gap.setDefaultWidget(spacer)
                self._gaps.append(gap)
                bar.addAction(gap)
            else:
                bar.addActions(self._tool_items.get(name, []))
        # The counts are not there without jobs, nor the separator that sets them apart.
        self.counts_separator = None
        actions = bar.actions()
        if "counts" in names:
            at = actions.index(self._tool_items["counts"][0])
            self.counts_separator = next(
                (actions[i] for i in (at - 1, at + 1)
                 if 0 <= i < len(actions) and actions[i].isSeparator()), None)
        self._update_queue_label()

    def _show_labels(self, unlabeled: set[str]) -> None:
        self._unlabeled = set(unlabeled)
        for name in toolbar.ICONS:
            button = self._tool_items[name][0].defaultWidget()
            if not isinstance(button, QToolButton):     # (the workflow: _fit_toolbar)
                continue
            act = button.defaultAction()
            title, tip = act.text().rstrip("."), self._tooltips[act]
            if name in unlabeled:
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
                # What the button is, before what it does.
                act.setToolTip(tip if tip.startswith(title) else f"{title}\n{tip}")
            else:
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                act.setToolTip(tip)

    def _toolbar_menu(self, pos) -> None:
        """A right click on an item: its label, hide it, or all that Preferences > Toolbar
        offers."""
        act = self.toolbar.actionAt(pos)
        name = next((n for n, actions in self._tool_items.items() if act in actions), "")
        menu = QMenu(self)
        if name in self._shown_items:
            if name in toolbar.ICONS:
                label = menu.addAction(tr("Show its label"), lambda: self._switch_label(name))
                label.setCheckable(True)
                label.setChecked(name not in self._unlabeled)
            menu.addAction(tr("Hide {name} from the toolbar").format(name=toolbar.texts()[name]),
                           lambda: self._hide_item(name))
        menu.addAction(tr("Arrange the toolbar..."), lambda: self._preferences(("", "toolbar")))
        menu.exec(self.toolbar.mapToGlobal(pos))

    def _switch_label(self, name: str) -> None:
        unlabeled = self._unlabeled ^ {name}
        toolbar.save_unlabeled(unlabeled)
        self.show_toolbar(self._shown_items, unlabeled)

    def _hide_item(self, name: str) -> None:
        names = [n for n in self._shown_items if n != name]
        toolbar.save(names)
        self.show_toolbar(names)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.toolbar and event.type() == QEvent.Type.Resize:
            self._fit_toolbar()
        return super().eventFilter(watched, event)

    def _fit_toolbar(self) -> None:
        """"New jobs:" only while all of the toolbar has room: the counts at its end would
        go into its "»" menu first."""
        if "workflow" not in self._shown_items:
            return
        if "workflow" in self._unlabeled:
            self.new_jobs_action.setVisible(False)
            return
        needed = self.toolbar.sizeHint().width()
        if not self.new_jobs_action.isVisible():
            # (Some more than it needs: the counts change every second.)
            needed += self.new_jobs_label.sizeHint().width() + 24
        self.new_jobs_action.setVisible(needed <= self.toolbar.width())

    def _list_key(self, key, slot) -> QShortcut:
        """A key that works only while the job list has the focus."""
        shortcut = QShortcut(QKeySequence(key), self.job_list)
        # (PySide ignores the constructor's context=: the key would work in the whole window)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(slot)
        return shortcut

    def bring_to_front(self) -> None:
        """Another start of the app asked for this window."""
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    # -- workflows --------------------------------------------------------------------
    def _fill_workflows(self) -> None:
        combo = self.workflow_combo
        last = (tr("Workflow of the last job"), "", False)
        fill_choices(combo, workflow_items(self.workflows, [last]), self.workflows.default)
        if combo.currentIndex() < 0:
            combo.setCurrentIndex(0)
        self._show_hint()

    def _workflow_chosen(self, index: int) -> None:
        self.workflows.set_default(self.workflow_combo.itemData(index) or "")
        self._show_hint()

    def _workflow_renamed(self, old: str, new: str) -> None:
        """The jobs taken from it still are."""
        for job in self.model.jobs:
            if job.workflow == old:
                job.workflow = new
                self._save_timer.start()

    def _show_hint(self) -> None:
        """The empty job list says how to begin."""
        name = self.workflows.default
        self.job_list.set_hint(tr("Drop video files or folders here"), [
            tr("or choose them with Add at the top"),
            tr("One job per file; a folder's videos are joined in one job"),
            tr("Workflow of new jobs: {name}").format(name=name) if name
            else tr("Add their tasks afterwards with ＋ on the Settings tab")])

    def new_job_template(self) -> tuple[list, str]:
        """The tasks and workflow name new jobs get: the chosen workflow's, else the last
        job's."""
        workflow = self.workflows.find(self.workflows.default)
        if workflow is not None:
            return workflow.tasks, self.workflows.default
        last = self.model.jobs[-1] if self.model.jobs else None
        return (last.tasks, last.workflow) if last else ([], "")

    def _preferences(self, page: tuple[str, str] | None = None, detail: str = "") -> None:
        dialog = PreferencesDialog(self, page, detail)
        dialog.toolbar.changed.connect(self.show_toolbar)
        dialog.exec()
        dialog.deleteLater()
        # Also after Cancel: a task's settings may be files saved at once (templates).
        # The working folder may have moved, a tool be found now or no longer, a task's
        # editor show what its settings offer (made again).
        self.model.refresh_all()
        self._show_info()
        self.job_panel.refresh(rebuild_editor=True)

    # -- adding / removing ----------------------------------------------------------
    def _add_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Add videos"))
        if paths:
            self.add_paths(paths)

    def add_paths(self, paths: list[str]) -> None:
        """One job per file; a folder makes one job joining its video files."""
        inputs: list[list[str]] = []
        for name in paths:
            path = Path(name)
            if path.is_dir():
                files = folder_videos(path)
                if files:
                    inputs.append([str(p) for p in files])
                else:
                    self.log_event("warn", tr("No video files in {path}").format(path=path))
            elif path.is_file():
                inputs.append([str(path)])
        if not inputs:
            return
        template, workflow = self.new_job_template()
        from_job = self.workflows.find(self.workflows.default) is None
        jobs = [Job(inputs=item, tasks=new_job_tasks(template, item, from_job), workflow=workflow)
                for item in inputs]
        self.model.add(jobs)
        self._reselect(jobs)
        self.log_event("info", tr("Added {count} job(s)").format(count=len(jobs)))
        self._schedule_save()

    def _duplicate(self) -> None:
        """Copies of the selected jobs, after them: the same settings, not yet run."""
        selected = self.selected_jobs()
        if not selected:
            return
        self._commit_editing()
        copies = [job.duplicate() for job in selected]
        self.model.add(copies, self.model.row_of(selected[-1]) + 1)
        self._reselect(copies)
        self.log_event("info", tr("Duplicated {count} job(s)").format(count=len(copies)))
        self._schedule_save()

    def selected_jobs(self) -> list[Job]:
        rows = sorted(index.row() for index in self.job_list.selectionModel().selectedIndexes())
        return [self.model.jobs[row] for row in rows if row < len(self.model.jobs)]

    def _reselect(self, jobs: list[Job]) -> None:
        selection = self.job_list.selectionModel()
        selection.clearSelection()
        for job in jobs:
            row = self.model.row_of(job)
            if row >= 0:
                selection.select(self.model.index(row, 0), selection.SelectionFlag.Select)
        if jobs:
            row = self.model.row_of(jobs[0])
            if row >= 0:
                self.job_list.scrollTo(self.model.index(row, 0))

    def _remove(self, jobs: list[Job]) -> None:
        with self.runner.lock:
            jobs = [job for job in jobs if not self.runner.taken(job)]
            self.model.remove(jobs)
        # Their intermediate files can no longer be used (only the job could continue).
        for job in jobs:
            remove_work_dir(work_dir(job))
        self._selection_changed()
        self._schedule_save()

    def _confirm_remove(self, jobs: list[Job], question: str) -> bool:
        """Ask before removing; the intermediate files that go with the jobs are named."""
        size = sum(intermediate_size(job) for job in jobs)
        if size:
            question += "\n" + tr("Their intermediate files so far ({size}) are deleted, too: "
                                  "these jobs could have continued with them.").format(
                                      size=format_size(size))
        return QMessageBox.question(self, tr("Remove"), question) \
            == QMessageBox.StandardButton.Yes

    def _remove_selected(self) -> None:
        selected = self.selected_jobs()
        jobs = [job for job in selected if not self.runner.taken(job)]
        if len(jobs) < len(selected):
            self.log_event("warn", tr("A running job cannot be removed"))
        if not jobs:
            return
        # Done and as it ran: nothing is lost. Any other has settings or work in it.
        if any(job.status != DONE or changed_since_run(job) for job in jobs) \
                and not self._confirm_remove(jobs, tr(
                    "Remove {count} selected job(s) from the list?").format(count=len(jobs))):
            return
        self._remove(jobs)

    def _remove_by_status(self, statuses: tuple[str, ...] | None, none: str, question: str,
                          done: str) -> None:
        jobs = [job for job in self.model.jobs if job.status != RUNNING
                and (statuses is None or job.status in statuses)]
        if not jobs:
            self.log_event("info", none)
            return
        if not self._confirm_remove(jobs, question.format(count=len(jobs))):
            return
        self._remove(jobs)
        self.log_event("info", done.format(count=len(jobs)))

    def _report_unused_work_dirs(self) -> None:
        folders = unused_work_dirs({job.id for job in self.model.jobs})
        if folders:
            self.log_event("warn", tr(
                "{count} working folder(s) of jobs no longer in the list ({size}) in {path}. "
                "Remove > Remove unused working folders removes them.").format(
                count=len(folders), size=format_size(sum(size for _, size in folders)),
                path=folders[0][0].parent))

    def _remove_unused_work_dirs(self) -> None:
        folders = unused_work_dirs({job.id for job in self.model.jobs})
        if not folders:
            self.log_event("info", tr("No unused working folders"))
            return
        size = format_size(sum(size for _, size in folders))
        if QMessageBox.question(self, tr("Remove"), tr(
                "Remove {count} working folder(s) of jobs no longer in the list ({size})?\n"
                "{path}\nThe intermediate files in them are deleted. Close a second copy of the "
                "app that uses another data folder first: its folders are also here.").format(
                count=len(folders), size=size, path=folders[0][0].parent)) \
                != QMessageBox.StandardButton.Yes:
            return
        left = [folder for folder, _ in folders if not remove_work_dir(folder)]
        self.log_event("warn" if left else "info", tr(
            "Removed {count} working folder(s) ({size})").format(
            count=len(folders) - len(left), size=size)
            + (tr("; {count} could not be removed (in use?)").format(count=len(left)) if left else ""))

    def _move_selected_to(self, row: int) -> None:
        if self.model.move(self.selected_jobs(), row):
            self._schedule_save()

    def _requeue(self) -> None:
        with self.runner.lock:
            jobs = [job for job in self.selected_jobs() if not self.runner.taken(job)]
            for job in jobs:
                job.requeue()
        for job in jobs:
            self.model.job_changed(job)
        self.job_panel.refresh()
        self._show_info()
        self._schedule_save()

    def _toggle_skip(self) -> None:
        """Skip the selected jobs; when all of them are skipped already, requeue them."""
        with self.runner.lock:
            jobs = [job for job in self.selected_jobs() if not self.runner.taken(job)]
            unskip = all(job.status == SKIPPED for job in jobs)
            for job in jobs:
                if unskip:
                    job.requeue()
                else:
                    job.skip()
        if not jobs:
            return
        for job in jobs:
            self.model.job_changed(job)
        self.job_panel.refresh()
        self._show_info()
        self._schedule_save()

    # -- queue ----------------------------------------------------------------------
    @staticmethod
    def _commit_editing() -> None:
        """A value still being typed reaches its job: the title bar's buttons take no focus,
        so a field's editingFinished would come only after the job has started."""
        widget = QApplication.focusWidget()
        if widget is not None:
            widget.clearFocus()

    def _start(self) -> None:
        self._commit_editing()
        if not any(job.status == WAITING for job in self.model.jobs):
            self.log_event("info", tr("No waiting jobs"))
            return
        if self._memory_question([job for job in self.model.jobs if job.status == WAITING]):
            self._run()

    def _memory_question(self, jobs: list[Job]) -> bool:
        """Whether to start ``jobs``: asked when less virtual memory is free than they take."""
        short = memory_shortage(jobs)
        if short is None:
            return True
        task, needed, (free, limit) = short
        return QMessageBox.question(self, tr("Start"), "\n\n".join((
            tr("Little virtual memory (RAM + page file) is free, so the job may fail:"),
            tr("Free: {free} GB of {limit} GB\nNeeded: about {needed} GB ({task})\n"
               "Using the most now: {programs}").format(
                free=f"{free:.0f}", limit=f"{limit:.0f}", needed=f"{needed:.0f}", task=task,
                programs=memory.programs_text()),
            tr("Closing programs helps, or a larger page file (Windows: Advanced system "
               "settings > Performance > Advanced > Virtual memory)."),
            tr("Start anyway?")))) == QMessageBox.StandardButton.Yes

    @staticmethod
    def _can_run(job: Job) -> bool:
        """Run only the selected jobs: not those done already (Requeue runs them again)."""
        return job.status not in (DONE, RUNNING)

    def _start_selected(self) -> None:
        """Run the selected jobs only (those that failed, were canceled or are skipped, too)."""
        self._commit_editing()
        if self.runner.active:
            return
        jobs = [job for job in self.selected_jobs() if self._can_run(job)]
        if not jobs:
            self.log_event("info", tr("No selected job to run (Requeue those that are done "
                                      "to run them again)"))
            return
        if not self._memory_question(jobs):
            return
        again = [job for job in jobs if job.status != WAITING]
        for job in again:
            job.requeue()
            self.model.job_changed(job)
        if again:
            self.job_panel.refresh()
        self._run(jobs)

    def _run(self, only: list[Job] | None = None) -> None:
        self._finished, self._run_started = [], time.time()
        self.runner.start(only)

    def _stop_after_current(self, stop: bool) -> None:
        self.runner.stop_after_current(stop)
        self._update_queue_label()

    def _stop(self) -> None:
        # The queue keeps running while the question is open: cancel only the
        # job the user was asked about, not one that started meanwhile.
        job = self.runner.current
        if job is not None and QMessageBox.question(
                self, tr("Stop"), tr("Cancel the running job?")) != QMessageBox.StandardButton.Yes:
            return
        if not self.runner.stop(job):
            self.log_event(
                "info", tr("The job had already finished; the queue stops after the current job"))

    def _job_started(self, job: Job) -> None:
        self.log_event("info", tr("Started: {name}").format(name=job.name))
        short = memory_shortage([job])
        if short is not None:
            task, needed, (free, limit) = short
            self.log_event("warn", tr(
                "Little virtual memory (RAM + page file) is free: {free} of {limit} GB, {task} "
                "takes about {needed} GB").format(free=f"{free:.0f}", limit=f"{limit:.0f}",
                                                  task=task, needed=f"{needed:.0f}"))
        if job is getattr(self, "_log_job", None):
            self.job_log.clear()   # run_job starts the job's log again; its lines follow
        self._job_updated(job)

    def _job_finished(self, job: Job) -> None:
        if job.status == DONE:
            fps = job.average_fps()
            if fps is None:
                self.log_event("ok", tr("Done: {name} ({time})").format(
                    name=job.name, time=format_clock(job.elapsed())))
            else:
                self.log_event("ok", tr("Done: {name} ({time} · {fps} fps)").format(
                    name=job.name, time=format_clock(job.elapsed()), fps=f"{fps:.2f}"))
        elif job.status == CANCELED:
            self.log_event("warn", tr("Canceled: {name}").format(name=job.name))
        else:
            self.log_event("error", tr("Failed: {name}: {error}").format(
                name=job.name, error=short_error(tr(job.error)) if job.error else ""))
        self._finished.append(job.status)
        self._job_updated(job)

    def _tell_finished(self) -> None:
        """The queue has stopped: tell the user, unless they are here or stopped it."""
        ended, self._finished = self._finished, []
        if not ended or ended[-1] == CANCELED or self._quitting or not notify_wanted() \
                or self.notifier.in_front():
            return
        failed = ended.count(FAILED)
        waiting = sum(job.status == WAITING for job in self.model.jobs)
        parts = [tr("{count} done").format(count=ended.count(DONE))]
        if failed:
            parts.append(tr("{count} failed").format(count=failed))
        if waiting:
            parts.append(tr("{count} still waiting").format(count=waiting))
        self.notifier.tell(
            tr("The queue has finished"),
            " · ".join(parts + [format_clock(time.time() - self._run_started)]), bool(failed))

    def _open_output(self, job: Job) -> None:
        """A double click on a job: the video it made."""
        if job.status != DONE or not job.result_path:
            return
        path = Path(job.result_path)
        if path.is_file():
            self._open(path, False)
        else:
            self.log_event("warn", tr("The output is no longer there: {path}").format(path=path))

    def _job_updated(self, job: Job) -> None:
        self.model.job_changed(job)
        # The settings tab only when the job's or a task's state changed, not at each
        # progress report (the running job is read-only); the details follow the tick.
        state = (job.status, job.current_task, tuple(task.status for task in job.tasks))
        if self._job_states.get(job.id) != state:
            self._job_states[job.id] = state
            if any(selected is job for selected in self.selected_jobs()):
                self.job_panel.refresh()
                self._show_info()
        task = job.current()
        if job.status != RUNNING or task is None or not task.frames_done:
            self._schedule_save()  # state changes, not every progress step
        self._update_queue_label()

    def _job_log_line(self, job: Job, line: str) -> None:
        if job is getattr(self, "_log_job", None):
            self.job_log.appendPlainText(line)

    def _running_changed(self, _running: bool) -> None:
        # The queue's state now: a False from a run that ended may arrive after the next
        # run has started.
        running = self.runner.active
        self.start_action.setEnabled(not running)
        self.stop_action.setEnabled(running)
        self._update_queue_label()
        if not running:
            self._schedule_save()
            self._tell_finished()

    def _refresh_running(self) -> None:
        # Files set aside after start-up (a task's settings read later): in the log.
        for problem in data_files.LOAD_PROBLEMS[self._reported_problems:]:
            self.log_event("error", tr("Set aside a file that cannot be read: ") + problem)
        self._reported_problems = len(data_files.LOAD_PROBLEMS)
        job = self.runner.current
        if job is not None:
            self.model.job_changed(job)
            self._update_queue_label()  # the time left
            if any(selected is job for selected in self.selected_jobs()):
                self._show_info()       # its time and progress

    def _colors_changed(self) -> None:
        """Texts with colors in them (the counts, the job's details) are made again."""
        self._update_queue_label()
        self._show_info()
        self.global_log.clear()
        for event in self._events:
            self.global_log.appendHtml(self._event_html(*event))

    def _update_queue_label(self) -> None:
        counts: dict[str, int] = {}
        for job in self.model.jobs:
            counts[job.status] = counts.get(job.status, 0) + 1
        parts = [f"{tr(STATUS_LABELS[s])} {counts[s]}" for s in STATUS_LABELS if counts.get(s)]
        self.stop_after_action.setChecked(self.runner.stopping)
        self.queue_label.setText(
            tr("Stops after this job") if self.runner.stopping else
            tr("Running the chosen jobs only") if self.runner.only_chosen else
            tr("Queue running") if self.runner.active else tr("Queue stopped"))
        # Dots in the job list's status colors; the names are in the tooltip. Which task
        # runs, and its time left, follow the running count.
        current = self.runner.current
        items = []
        for status in STATUS_LABELS:
            if not counts.get(status):
                continue
            item = theme.span(STATUS_ROLES[status], "●") + f"&nbsp;{counts[status]}"
            if status == RUNNING and current is not None:
                item += self._running_note(current)
            items.append(item)
        self.counts_label.setText("&nbsp;&nbsp;&nbsp;".join(items))
        self.counts_label.setToolTip("\n".join(parts))
        self._tool_items["counts"][0].setVisible(bool(parts))
        if self.counts_separator is not None:
            self.counts_separator.setVisible(bool(parts))
        self._fit_toolbar()

    @staticmethod
    def _running_note(job: Job) -> str:
        """" (3/7 · 0:49:00 left)": the running task (of several) and its time left."""
        notes = []
        if job.current_task is not None and len(job.tasks) > 1:
            notes.append(f"{job.current_task + 1}/{len(job.tasks)}")
        eta = job.eta()
        if eta is not None:
            notes.append(tr("{time} left").format(time=format_clock(eta)))
        return "&nbsp;(" + html.escape(" · ".join(notes)) + ")" if notes else ""

    # -- selection / tabs -------------------------------------------------------------
    def _selection_changed(self, *_args) -> None:
        jobs = self.selected_jobs()
        self.job_panel.set_jobs(jobs)
        self._show_job_log()
        self._show_info()

    def _jobs_edited(self, jobs: list[Job]) -> None:
        for job in jobs:
            self.model.job_changed(job)
        self._show_info()
        self._schedule_save()

    def _show_job_log(self) -> None:
        jobs = self.selected_jobs()
        job = self._log_job = jobs[0] if jobs else None
        # (after the app was started again: the log its working folder has)
        self.job_log.setPlainText("\n".join(job.log or saved_log(job)) if job else "")
        self.job_log.verticalScrollBar().setValue(self.job_log.verticalScrollBar().maximum())

    def _show_info(self) -> None:
        jobs = self.selected_jobs()
        if not jobs:
            self.info.setHtml("")
            return
        job = jobs[0]
        rows = [(tr("Input") if len(job.inputs) == 1 else tr("Inputs"), "\n".join(job.inputs)),
                (tr("Output"), planned_output(job) or "-"),
                (tr("Status"), tr(STATUS_LABELS.get(job.status, job.status))
                 + (f" ({format_clock(job.elapsed())}" if job.elapsed() is not None else "")
                 + (f" · {job.average_fps():.2f} fps" if job.average_fps() is not None else "")
                 + (")" if job.elapsed() is not None else ""))]
        if job.error:
            rows.append((tr("Error"), tr(job.error)))
        rows.append((tr("Working folder"), str(work_dir(job))))
        for index, task in enumerate(job.tasks):
            state = tr("Off") if task.off else tr(STATUS_LABELS.get(task.status, task.status))
            text = f"{task_name(task)} · {state}"
            if task.started and task.finished:
                text += f" · {format_clock(task.finished - task.started)}"
                if task.average_fps() is not None:
                    text += f" · {task.average_fps():.2f} fps"
            if task.output:
                text += f"\n{task.output}"
            if task.error:
                text += f"\n{tr(task.error)}"
            rows.append((tr("Task {number}").format(number=index + 1), text))
        muted = theme.hex_color("muted")
        body = "".join(
            f"<tr><td style='color:{muted};padding-right:14px;vertical-align:top'>{html.escape(k)}</td>"
            f"<td>{html.escape(str(v)).replace(chr(10), '<br>')}</td></tr>" for k, v in rows)
        extra = (f"<p style='color:{muted}'>" + html.escape(tr(
            "({count} selected; showing the first)").format(count=len(jobs))) + "</p>"
            if len(jobs) > 1 else "")
        self.info.setHtml(f"<table cellspacing=4>{body}</table>{extra}")

    # -- context menu -------------------------------------------------------------------
    def _job_menu(self, pos) -> None:
        jobs = self.selected_jobs()
        menu = QMenu(self)
        single = jobs[0] if len(jobs) == 1 else None
        source = Path(single.inputs[0]) if single else None
        output = Path(planned_output(single)) if single and planned_output(single) else None
        folder = work_dir(single) if single else None
        for text, path, show in (
                (tr("Open the source video"), source, False),
                (tr("Open the output video"), output, False),
                (None, None, None),
                (tr("Show the source in Explorer"), source, True),
                (tr("Show the output in Explorer"), output, True),
                (tr("Open the working folder"), folder, False)):
            if text is None:
                menu.addSeparator()
                continue
            action = menu.addAction(text, lambda p=path, s=show: self._open(p, s))
            action.setEnabled(path is not None and path.exists())
        menu.addSeparator()
        only = menu.addAction(tr("Run only this job") if single else
                              tr("Run only the selected jobs"), self._start_selected)
        only.setEnabled(not self.runner.active and any(self._can_run(job) for job in jobs))
        duplicate = menu.addAction(tr("Duplicate") + "\t" + self.duplicate_key.key().toString(
            QKeySequence.SequenceFormat.NativeText), self._duplicate)
        duplicate.setEnabled(bool(jobs))
        editable = bool(jobs) and not any(job.status == RUNNING for job in jobs)
        skip = menu.addAction(tr("Skip"), self._toggle_skip)
        skip.setCheckable(True)
        skip.setChecked(bool(jobs) and all(job.status == SKIPPED for job in jobs))
        skip.setEnabled(editable)
        # Workflows: the same as the workflow row of the settings tab (the selected jobs).
        menu.addSeparator()
        use = menu.addMenu(tr("Use a workflow"))
        # In the user's categories and order (a submenu each when there are several).
        arrangement = workflow_arrangement()
        groups = [(c, items) for c, items in arrangement.groups(self.workflows.names()) if items]
        for category, items in groups:
            where = use if len(groups) == 1 else use.addMenu(category_label(category, arrangement))
            for name in items:
                where.addAction(name, lambda n=name: self.job_panel.apply_workflow(n))
        if not self.workflows.names():
            use.addAction(tr("(no workflows saved)")).setEnabled(False)
        use.setEnabled(editable)
        save = menu.addAction(tr("Save the tasks as a workflow..."), self.job_panel.save_workflow)
        save.setEnabled(single is not None and bool(single.tasks))
        menu.exec(self.job_list.viewport().mapToGlobal(pos))

    @staticmethod
    def _open(path: Path | None, show: bool) -> None:
        if path is None:
            return
        if show and sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # -- log / persistence ----------------------------------------------------------------
    def log_event(self, level: str, message: str) -> None:
        event = (datetime.now().strftime("%H:%M:%S"), level, message)
        self._events = self._events[-(EVENTS_KEPT - 1):] + [event]
        self.global_log.appendHtml(self._event_html(*event))

    @staticmethod
    def _event_html(stamp: str, level: str, message: str) -> str:
        return (theme.span("muted", stamp) + " "
                + theme.span(LEVEL_ROLES.get(level, "text"), html.escape(message)))

    def _schedule_save(self) -> None:
        self._update_queue_label()
        self._save_timer.start()

    def _restore_window(self) -> None:
        settings = window_settings()
        if settings.value("geometry"):
            self.restoreGeometry(settings.value("geometry"))
        else:
            self.resize(1400, 900)
        for key, splitter in (("top_split", self.top_split), ("main_split", self.main_split)):
            if settings.value(key):
                splitter.restoreState(settings.value(key))
            else:
                splitter.setSizes([560, 840] if splitter is self.top_split else [680, 220])
            splitter.restore_fold(settings.value(key + "_unfolded"))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._frame is not None and not self._frame_installed:
            self._frame_installed = True
            self._frame.install()

    def nativeEvent(self, event_type, message):
        if self._frame is not None and self._frame_installed:
            handled, result = self._frame.handle(message)
            if handled:
                return True, result
        return super().nativeEvent(event_type, message)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.model.recheck()    # (files may have been moved in Explorer)
            self.notifier.clear()

    def _close_when_stopped(self, running: bool) -> None:
        if not running and not self.runner.active:
            self.close()

    def closeEvent(self, event) -> None:
        self._commit_editing()
        if self.runner.active:
            # Close once the job has stopped, so it is not saved as running.
            if not self._quitting:
                if QMessageBox.question(self, tr("Quit"), tr("Cancel the running job and quit?")) \
                        != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
                self._quitting = True
                self.runner.running_changed.connect(self._close_when_stopped)
                self.runner.stop(self.runner.current)
                self.log_event("info", tr("Stopping the running job..."))
            event.ignore()
            return
        settings = window_settings()
        settings.setValue("geometry", self.saveGeometry())
        for key, splitter in (("top_split", self.top_split), ("main_split", self.main_split)):
            settings.setValue(key, splitter.saveState())
            settings.setValue(key + "_unfolded", splitter.unfolded_sizes())
        self.model.save()
        self.notifier.clear()
        event.accept()
