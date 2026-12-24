"""The Settings tab: a flow strip of the selected jobs' input, tasks and output
(``studio/flow_bar.py``) above the settings of the part chosen on it.

Edits apply to every selected job. The tasks shown are the first selected job's; a
setting changed there, or a task added, removed or moved, is changed the same way in the
other jobs, which keep the rest as they have it. So their tasks must be the same kinds in
the same order: otherwise the tasks cannot be edited (``tasks_locked``) until the others
are given the first job's (a button, which asks). Running jobs cannot be edited. A task's
settings take the rest of the tab's height (``TaskEditor.fills_height``); those
with several pages (``TaskType.editor_pages``) have a tab for each. Where the files the
tasks make are saved, the job's output among them, is on the Output page
(``output_page.py``). What a saved task will do in the next run also shows on the strip (a
dot on its button), beside the tabs of its settings and in the job list's tooltip.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton, QScrollArea,
    QStackedWidget, QTabBar, QVBoxLayout, QWidget,
)

from studio import icons
from studio.grouped_choice import ArrangeDialog, GroupedCombo, ask_name, fill_choices
from studio.flow_bar import INPUT_PAGE, OUTPUT_PAGE, FlowBar, FlowItem, global_rect, task_page
from studio.input_list import InputList
from studio.jobs.checks import changed_since_run, job_problems, last_writer
from studio.jobs.job import DONE, FAILED, RUNNING, Job, TaskEntry
from studio.jobs.model import changed_text, saved_text, task_name
from studio.jobs.plan import TaskPlan, output_state, plan_tasks, saved_states
from studio.jobs.saving import UNNEEDED, edited, hand_over, saving_of
from studio.jobs.workflows import WorkflowStore, new_job_tasks
from studio.preview_input import can_make, make_input
from studio.output_page import MADE, STATE_ROLES, FileRow, OutputPage
from studio.shell import theme
from studio.shell.i18n import tr
from studio.task_choice import TaskChooser
from studio.taskkit.base import TaskEditor
from studio.taskkit.registry import REGISTRY
from studio.widgets import ElidedLabel, Section, discard, ignore_wheel, page_layout
from studio.workflow_lists import workflow_arrangement, workflow_items, workflow_organizer

MIXED_TEXT = "(mixed)"
NOTICE_LINES = 6        # of a failed job's error (the log has the rest)


def _state_note(state: str) -> str:
    """What the next run does with a task's saved file, or that the task does not run."""
    if state == UNNEEDED:
        return tr("Not run: a later task's saved file is used")
    return tr("Saved output: {state}").format(state=saved_text(state)) if state else ""


def _scrolled(widget: QWidget, parent: QWidget) -> QScrollArea:
    area = QScrollArea(parent)
    area.setWidgetResizable(True)
    area.setWidget(widget)
    theme.frameless(area)
    return area


class SettingsTabs(QTabBar):
    """The tabs of a task's settings (one at least), with a short note at the right end of
    their row (what the next run does with a saved output; a click shows its settings): a
    note that comes and goes moves nothing."""

    note_clicked = Signal()
    GAP = 16        # between the last tab and the note
    MARGIN = 6      # right of the note, as the pages' margin

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setExpanding(False)
        self.note = ""
        self._note_role = "muted"
        self.setMouseTracking(True)     # (the cursor over the note)

    def set_note(self, text: str, role: str = "muted") -> None:
        self.note, self._note_role = text, role
        self.setToolTip(text)      # (whole, where the row is too narrow for it)
        self.update()

    def note_room(self) -> QRect:
        """Where the note is drawn (empty: there is none, or no room for it)."""
        if not self.note or not self.count():
            return QRect()
        left = self.tabRect(self.count() - 1).right() + self.GAP
        room = QRect(left, 0, self.width() - self.MARGIN - left, self.height())
        return room if room.width() >= self.fontMetrics().averageCharWidth() * 6 else QRect()

    def _on_note(self, pos: QPoint) -> bool:
        room = self.note_room()
        room.setLeft(max(room.left(), room.right()
                         - self.fontMetrics().horizontalAdvance(self.note)))
        return room.contains(pos)

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._on_note(
            event.position().toPoint()) else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton \
                and self._on_note(event.position().toPoint()):
            self.note_clicked.emit()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        room = self.note_room()
        if room.isEmpty():
            return                 # (the strip's dot and the tooltip still tell)
        painter = QPainter(self)
        painter.setPen(theme.color(self._note_role))
        painter.drawText(room, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         self.fontMetrics().elidedText(self.note, Qt.TextElideMode.ElideRight,
                                                       room.width()))


class JobPanel(QWidget):
    jobs_edited = Signal(list)   # jobs whose settings changed
    workflows_changed = Signal()
    # Open Preferences at a task type's settings page: (type id, page key, detail).
    settings_requested = Signal(str, str, str)
    log_requested = Signal()     # show the job's log
    requeue_requested = Signal()

    def __init__(self, workflows: WorkflowStore, parent: QWidget | None = None):
        super().__init__(parent)
        self.workflows = workflows
        self.jobs: list[Job] = []
        self.wanted = task_page(0)    # the page last chosen
        self.page = self.wanted       # the page shown: the chosen one, if the job has it
        self._editor: TaskEditor | None = None
        self._editor_task: int | None = None
        self._page_titles: list[str] = []     # the shown editor's page titles (marks)
        self.task_tabs: dict[str, int] = {}   # the tab last chosen of each task (its id)
        self._states: dict[int, str] = {}     # what the first job's saved tasks will do
        self.file_task = ""     # the Output page: the task (its id) whose file's settings are
                                # shown; "" = the one that writes the job's output

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.selection_label = QLabel(self)
        layout.addWidget(self.selection_label)

        # -- the workflow: the saved one the tasks are, to choose another, save, manage ------
        workflow_row = QHBoxLayout()
        workflow_row.setSpacing(2)
        self.workflow_label = QLabel(tr("Workflow"), self)
        workflow_row.addWidget(self.workflow_label)
        workflow_row.addSpacing(6)
        self.workflow_combo = GroupedCombo(self)
        self.workflow_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.workflow_combo.activated.connect(self._workflow_chosen)
        self.workflow_combo.organizer = workflow_organizer(self.workflows)
        self.workflow_combo.arranged.connect(self._show_workflow)
        workflow_row.addWidget(self.workflow_combo)
        self.clear_tasks_button, self.save_workflow_button, self.manage_workflows_button = (
            icons.tool_button(self, name, tip, slot) for name, tip, slot in (
                ("new", tr("Start from no tasks (input → output only)"), self.clear_tasks),
                ("save_as", tr("Save these tasks as a workflow..."), self.save_workflow),
                ("presets", tr("Manage workflows..."), self._manage_workflows)))
        workflow_row.addWidget(self.clear_tasks_button)
        workflow_row.addWidget(self.save_workflow_button)
        workflow_row.addWidget(self.manage_workflows_button)
        # At the right end of this row, which is there anyway: editing a done job makes it
        # come up, and nothing may move under the mouse then.
        workflow_row.addSpacing(12)
        self.changed_note = ElidedLabel(self, Qt.AlignmentFlag.AlignRight)
        theme.themed(self.changed_note, "color: @warning;")
        workflow_row.addWidget(self.changed_note, 1)
        workflow_row.addSpacing(6)
        self.requeue_button = QPushButton(tr("Requeue"), self)
        self.requeue_button.setToolTip(changed_text())
        self.requeue_button.clicked.connect(lambda: self.requeue_requested.emit())
        self.requeue_button.setFixedHeight(self.workflow_combo.sizeHint().height())
        workflow_row.addWidget(self.requeue_button)
        self.workflow_holder = QWidget(self)
        self.workflow_holder.setLayout(workflow_row)
        workflow_row.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.workflow_holder)
        # What is to be known about the selected jobs as a whole, with what can be done.
        self.notice = QLabel(self)
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)     # (errors have any characters)
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.match_button = QPushButton(tr("Give all of them the first job's tasks..."), self)
        self.match_button.clicked.connect(lambda: self.match_tasks())
        self.log_button = QPushButton(tr("Show the log"), self)
        self.log_button.clicked.connect(lambda: self.log_requested.emit())
        notice_row = QHBoxLayout()
        notice_row.addWidget(self.notice, 1)
        for button in (self.match_button, self.log_button):
            notice_row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(notice_row)

        # -- the flow strip: input → tasks → output, and its buttons ------------------
        self.bar = FlowBar(self)
        self.bar.page_chosen.connect(self._item_chosen)
        self.bar.task_menu.connect(self._task_menu)
        self.bar.task_dropped.connect(self._task_dropped)
        self.task_chooser = TaskChooser(self)
        self.task_chooser.chosen.connect(self._task_chosen)
        self._add_at = 0              # where the task chosen there goes
        # Framed as a task, before the output: "... → [＋] → [Output]".
        self.add_button = self.bar.add_task_button(
            tr("Add a task (after the one shown)"),
            lambda: self._choose_task(self._add_position(), global_rect(self.add_button)))
        layout.addWidget(self.bar)
        self.tasks_note = QLabel(self)
        self.tasks_note.setWordWrap(True)
        theme.muted(self.tasks_note)
        layout.addWidget(self.tasks_note)

        self.pages = QStackedWidget(self)
        layout.addWidget(self.pages, 1)

        # -- input (one job selected) ------------------------------------------------
        input_content = QWidget()
        input_layout = page_layout(input_content)
        self.input_group = Section(tr("Input"), input_content)
        input_layout.addWidget(self.input_group)
        self.inputs = InputList(self.input_group)
        self.inputs.changed.connect(self._inputs_edited)
        self.input_group.add_row(None, self.inputs)
        self.input_note = QLabel(tr("Select one job to see and edit its input files."),
                                 input_content)
        theme.muted(self.input_note)
        input_layout.addWidget(self.input_note)
        input_layout.addStretch(1)
        self.input_page = _scrolled(input_content, self.pages)
        self.pages.addWidget(self.input_page)

        # -- output ---------------------------------------------------------------
        self.output_page = OutputPage()
        self.output_page.chosen.connect(self.show_file)
        self.output_page.edited.connect(self._file_edited)
        self.output_area = _scrolled(self.output_page, self.pages)
        self.pages.addWidget(self.output_area)
        ignore_wheel(self.output_page)
        ignore_wheel(input_content)

        # -- the chosen task's settings ----------------------------------------------
        self.task_page = QWidget(self.pages)
        task_layout = QVBoxLayout(self.task_page)
        task_layout.setContentsMargins(0, 0, 0, 0)     # as the input and output pages
        self.tabs = SettingsTabs(self.task_page)     # the pages of a task's settings
        self.tabs.currentChanged.connect(self._tab_chosen)
        self.tabs.note_clicked.connect(lambda: self.show_file(self.page[1]))
        task_layout.addWidget(self.tabs)
        self.editor_holder = QWidget(self.task_page)
        task_layout.addWidget(self.editor_holder, 1)
        holder_layout = QVBoxLayout(self.editor_holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        self.editor_note = QLabel(self.editor_holder)
        theme.muted(self.editor_note)
        holder_layout.addWidget(self.editor_note)
        self.editor_layout = QVBoxLayout()
        self.editor_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.addLayout(self.editor_layout, 1)
        self.pages.addWidget(self.task_page)
        self.set_jobs([])

    # -- showing ------------------------------------------------------------------
    @property
    def read_only(self) -> bool:
        return any(job.status == RUNNING for job in self.jobs)

    @property
    def kinds_differ(self) -> bool:
        """The selected jobs' tasks are not the same kinds in the same order."""
        kinds = [[task.type for task in job.tasks] for job in self.jobs]
        return any(other != kinds[0] for other in kinds[1:])

    @property
    def tasks_locked(self) -> bool:
        """The tasks and their settings cannot be edited (the output's still can when only
        the jobs' tasks differ)."""
        return self.read_only or self.kinds_differ

    def set_jobs(self, jobs: list[Job]) -> None:
        before = self.jobs[0].tasks if self.jobs else []
        self.jobs = list(jobs)
        # From job to job the same task stays at the same tab, to compare their settings.
        # The Output page: the same task's file, else the output's.
        chosen, self.file_task = self.file_task, ""
        for old, task in zip(before, self.jobs[0].tasks if self.jobs else []):
            if old.type == task.type:
                self.task_tabs[task.id] = self.task_tabs.get(old.id, 0)
                if old.id == chosen:
                    self.file_task = task.id
        self.output_page.row = None     # (another job's: its fields are filled anew)
        self.refresh(rebuild_editor=True)

    def refresh(self, rebuild_editor: bool = False) -> None:
        jobs = self.jobs
        for widget in (self.workflow_holder, self.bar, self.pages):
            widget.setVisible(bool(jobs))
        if not jobs:
            self.selection_label.setText(tr("No job selected"))
        elif len(jobs) == 1:
            self.selection_label.setText(jobs[0].name)
        else:
            self.selection_label.setText(tr("{count} selected").format(count=len(jobs)))
        self._show_notice()
        self._show_changed()
        if not jobs:
            self.tasks_note.hide()
            self._set_editor(None)
            return
        first = jobs[0]
        # The page shown: the chosen one; a task's that the job does not have falls
        # back to its last task, or the input when it has none. Each task has its own tab.
        self.page = self.wanted
        kind, index, _sub = self.page
        if kind == "task":
            self.page = self._page_of_task(min(index, len(first.tasks) - 1)) \
                if first.tasks else INPUT_PAGE

        single = len(jobs) == 1
        self.input_group.setVisible(single)
        self.input_note.setVisible(not single)
        if single:
            self.inputs.set_paths(list(first.inputs), self.read_only)
            self._update_input_note()
        plans: list[TaskPlan] = []
        self._states = {}
        try:
            if first.tasks:
                plans = plan_tasks(first)
                self._states = saved_states(first, plans=plans)
        except KeyError:
            pass                        # (a task type that is not there)
        if first.status in (RUNNING, DONE):     # (what did not run is said there: Skipped)
            self._states = {i: s for i, s in self._states.items() if s != UNNEEDED}
        self._show_output(plans)

        same = all(_same_tasks(job.tasks, first.tasks) for job in jobs[1:])
        # What keeps the job from starting (e.g. a tool not found, a task that cannot
        # read the one before it); the inputs have their own page.
        problems = job_problems(first, tr, inputs=False) if first.tasks else []
        if problems:
            self.tasks_note.setText("\n".join(problems))
        elif len(jobs) > 1 and not same:
            self.tasks_note.setText("" if self.kinds_differ else tr(     # (the notice says it)
                "The first job's settings are shown; the others have some of their own. What you "
                "change goes to all of the selected jobs, the rest stays as each has it."))
        elif not first.tasks:
            self.tasks_note.setText(tr("Add the tasks to run on the input, in order (＋)."))
        else:
            self.tasks_note.setText("")
        self.tasks_note.setVisible(bool(self.tasks_note.text()))
        theme.themed(self.tasks_note, "color: @warning;" if problems else "color: @muted;")
        self.add_button.setEnabled(not self.tasks_locked and bool(REGISTRY.types))
        self._show_workflow()

        kind, index, sub = self.page
        if kind != "task":
            if rebuild_editor or (self._editor_task is not None
                                  and self._editor_task >= len(first.tasks)):
                self._set_editor(None)
            self.pages.setCurrentWidget(self.input_page if kind == "input" else self.output_area)
        else:
            if rebuild_editor or index != self._editor_task:
                self._set_editor(index)
            elif self._editor is not None:
                self._editor.set_values(first.tasks[index].values)
                self._editor.set_read_only(self.tasks_locked)
            task = first.tasks[index]
            if self._editor is not None and self._pages_of(task):
                self._editor.show_page(sub)
            state = self._states.get(index, "")
            self.tabs.set_note(tr("Off: the task does not run") if task.off
                               else _state_note(state), STATE_ROLES.get(state, "muted"))
            self.pages.setCurrentWidget(self.task_page)
        self._update_bar()

    def _show_notice(self) -> None:
        """The row above the strip: why the jobs or their tasks cannot be edited, or why the
        job failed."""
        jobs, text, role = self.jobs, "", "warning"
        failed = len(jobs) == 1 and jobs[0].status == FAILED
        if self.read_only:
            text = tr("A running job cannot be edited.")
        elif self.kinds_differ:
            text = tr("The selected jobs' tasks are not the same kinds in the same order: they "
                      "cannot be edited together (the first job's are shown).")
        elif failed:
            job, role = jobs[0], "error"
            task = job.current()
            lines = (tr(job.error) or tr("Failed")).splitlines()
            error = "\n".join(lines[:NOTICE_LINES] + ["..."] * (len(lines) > NOTICE_LINES))
            text = tr("Failed in task {number} ({name}): {error}").format(
                number=job.current_task + 1, name=task_name(task), error=error) \
                if task is not None and len(job.tasks) > 1 \
                else tr("Failed: {error}").format(error=error)
        self.notice.setText(text)
        theme.themed(self.notice, f"color: @{role};")
        self.notice.setVisible(bool(text))
        self.match_button.setVisible(self.kinds_differ and not self.read_only)
        self.log_button.setVisible(failed)

    def _show_changed(self) -> None:
        """Done jobs changed since they ran: they stay done until they are requeued."""
        changed = bool(self.jobs) and all(changed_since_run(job) for job in self.jobs)
        self.changed_note.setText(tr("Changed after it ran") if changed else "")
        self.changed_note.setToolTip(changed_text() if changed else "")
        self.requeue_button.setVisible(changed)

    def _pages_of(self, task: TaskEntry) -> tuple[str, ...]:
        task_type = REGISTRY.get(task.type)
        return task_type.editor_pages if task_type else ()

    def _final_index(self, job: Job) -> int | None:
        """The task that writes the job's output (the last that writes a file)."""
        last = last_writer(job)
        return last[0] if last is not None else None

    def _show_output(self, plans: list[TaskPlan]) -> None:
        """The Output page: the first job's tasks and the files they make (``plans``: []
        when they cannot be planned)."""
        first = self.jobs[0]
        final = self._final_index(first)
        # (done and not changed since: the file it made, which the next run would keep)
        made = first.result_path if first.status == DONE and not changed_since_run(first) else ""
        rows = []
        for index, task in enumerate(first.tasks):
            task_type = REGISTRY.get(task.type)
            writes = task_type is not None and task_type.writes_output
            path, state = "", self._states.get(index, "")
            if writes and plans and not task.off:
                plan = plans[index]
                if index == final and made:
                    path, state = made, MADE
                elif index == final and plan.saving is None:
                    path, state = output_state(plan)
                    state = "" if first.status == RUNNING else state
                elif index == final or plan.saving is not None:
                    path = plan.output
                if path and not Path(path).is_absolute():
                    path = state = ""       # (no folder chosen yet: said above)
            rows.append(FileRow(
                index, task_type.tr(task_type.label) if task_type else task.type,
                saving_of(task) if writes else None, index == final, task.off, str(path), state))
        current = next((i for i, task in enumerate(first.tasks) if task.id == self.file_task),
                       final if final is not None else len(rows) - 1)
        differ = self.kinds_differ
        self.output_page.show_files(rows, current, self.read_only or (
            differ and current != final), differ)

    def show_file(self, index: int) -> None:
        """The Output page with the settings of the file task ``index`` makes."""
        if not self.jobs or not 0 <= index < len(self.jobs[0].tasks):
            return
        final = index == self._final_index(self.jobs[0])
        self.file_task = "" if final else self.jobs[0].tasks[index].id
        if self.page == OUTPUT_PAGE:
            self.refresh()
        else:
            self._choose_page(OUTPUT_PAGE)

    def _update_bar(self) -> None:
        if not self.jobs:
            return
        first = self.jobs[0]
        inputs = first.inputs if len(self.jobs) == 1 else []
        items = [FlowItem(INPUT_PAGE, tr("Input") + (f" ({len(inputs)})" if len(inputs) > 1
                                                     else ""),
                          "\n".join(Path(p).name for p in inputs))]
        for index, task in enumerate(first.tasks):
            task_type = REGISTRY.get(task.type)
            label = task_type.tr(task_type.label) if task_type else task.type
            tip = task_name(task)
            if task_type and task_type.description:
                tip += "\n" + task_type.tr(task_type.description)
            state = self._states.get(index)
            if task.off:
                tip += "\n" + tr("Off: the task does not run")
            if state:
                tip += "\n" + _state_note(state)
            if not self.tasks_locked:
                tip += "\n" + tr("Drag to change the order; right-click for more.")
            # (no number on the strip: the order shows it)
            items.append(FlowItem(task_page(index), label, tip,
                                  STATE_ROLES.get(state, "") if state else "", task.off))
        items.append(FlowItem(OUTPUT_PAGE, tr("Output")))
        self.bar.set_items(items, (*self.page[:2], 0), movable=not self.tasks_locked)
        self._update_tabs()

    def _update_tabs(self) -> None:
        """The tabs of the shown task's settings: one for each of their pages."""
        kind, index, sub = self.page
        titles = []
        if kind == "task" and index < len(self.jobs[0].tasks):
            task = self.jobs[0].tasks[index]
            task_type = REGISTRY.get(task.type)
            if task_type is not None:
                titles = [task_type.tr(p) for p in task_type.editor_pages]
                if self._editor is not None and len(self._page_titles) == len(titles):
                    titles = list(self._page_titles)
            titles = titles or [tr("Settings")]     # (the row is there for every task)
        self.tabs.blockSignals(True)
        while self.tabs.count() > len(titles):
            self.tabs.removeTab(self.tabs.count() - 1)
        for number, title in enumerate(titles):
            if number >= self.tabs.count():
                self.tabs.addTab(title)
            elif self.tabs.tabText(number) != title:
                self.tabs.setTabText(number, title)
        if titles:
            self.tabs.setCurrentIndex(sub)
        self.tabs.blockSignals(False)
        self.tabs.setVisible(bool(titles))

    def _tab_chosen(self, tab: int) -> None:
        if self.page[0] != "task" or tab < 0:
            return
        self._choose_page(task_page(self.page[1], tab))
        area = self.editor_layout.itemAt(0)
        if area is not None and isinstance(area.widget(), QScrollArea):
            area.widget().verticalScrollBar().setValue(0)

    def _item_chosen(self, page: tuple) -> None:
        """A button of the strip: a task at the tab last chosen for it."""
        self._choose_page(self._page_of_task(page[1]) if page[0] == "task" else page)

    def _page_of_task(self, index: int) -> tuple:
        task = self.jobs[0].tasks[index]
        tab = self.task_tabs.get(task.id, 0)
        last = max(0, len(self._pages_of(task)) - 1)
        return task_page(index, tab if tab <= last else 0)

    def _choose_page(self, page: tuple) -> None:
        if page == self.page:
            self._update_bar()       # the button stays checked
            return
        self.wanted = page
        if page[0] == "task" and page[1] < len(self.jobs[0].tasks):
            self.task_tabs[self.jobs[0].tasks[page[1]].id] = page[2]
        self.refresh()

    def _page_titles_changed(self, titles: list) -> None:
        self._page_titles = list(titles)
        self._update_bar()

    def _set_editor(self, index: int | None) -> None:
        if self._editor is not None:
            holder = self.editor_layout.takeAt(0)
            widget = holder.widget() if holder else self._editor
            discard(widget)
            self._editor = None
        self._editor_task = index
        self._page_titles = []
        if index is None or not self.jobs:
            self.editor_note.setText(tr("Select a task to see its settings."))
            self.editor_note.show()
            return
        task = self.jobs[0].tasks[index]
        task_type = REGISTRY.get(task.type)
        editor = task_type.create_editor(self.editor_holder) if task_type else None
        if editor is None:
            self.editor_note.setText(tr("This task has no settings.") if task_type else
                                     tr("The task type {type} is not available.").format(type=task.type))
            self.editor_note.show()
            return
        self.editor_note.hide()
        first = self.jobs[0]
        before = next((t for t in reversed(first.tasks[:index]) if not t.off), None)
        if before is None:
            inputs = list(first.inputs)
        else:  # the previous task's output, once it is written
            inputs = [before.output] if before.output and Path(before.output).is_file() else []
        editor.page_titles_changed.connect(self._page_titles_changed)
        editor.set_job(first.id, inputs)
        editor.set_input_maker(
            (lambda job=first, i=index: make_input(self, job, i,
                                                   lambda: self.jobs_edited.emit([job])))
            if not self.read_only and can_make(first, index) else None)
        editor.set_values(dict(task.values))
        editor.set_read_only(self.tasks_locked)
        editor.edited.connect(lambda values, i=index: self._values_edited(i, values))
        editor.settings_requested.connect(
            lambda key, detail, type_id=task.type: self.settings_requested.emit(
                type_id, key, detail))
        self.editor_layout.addWidget(editor if editor.fills_height
                                     else _scrolled(editor, self.editor_holder))
        self._editor = editor
        ignore_wheel(editor)   # the wheel scrolls the settings, never changes a value

    # -- editing ------------------------------------------------------------------
    def _inputs_edited(self, paths: list[str]) -> None:
        if self.read_only or len(self.jobs) != 1 or not paths:
            return
        self.jobs[0].inputs = list(paths)
        self.jobs_edited.emit(self.jobs)
        self.refresh(rebuild_editor=True)   # the first task's settings see the new files

    def _update_input_note(self) -> None:
        job = self.jobs[0]
        first = next((REGISTRY.get(task.type) for task in job.tasks if not task.off), None)
        note = ""
        if len(job.inputs) > 1 and first is not None and not first.multiple_inputs:
            note = tr("{task} reads one file: only the first one is used.").format(
                task=first.tr(first.label))
        self.inputs.set_note(note)

    def match_tasks(self) -> None:
        """Give the other selected jobs the first one's tasks (asks first), as new jobs with
        their inputs would get them."""
        if self.read_only or not self.kinds_differ:
            return
        first, others = self.jobs[0], self.jobs[1:]
        if QMessageBox.question(self, tr("Tasks"), tr(
                "Replace the tasks of the other {count} selected job(s) with those of {name}? "
                "Their own tasks and settings are lost.").format(
                    count=len(others), name=first.name)) != QMessageBox.StandardButton.Yes:
            return
        for job in others:
            job.tasks = new_job_tasks(first.tasks, job.inputs, from_job=True)
            job.workflow = first.workflow
        self._tasks_changed()

    def _change_tasks(self, change) -> None:
        """``change(job)`` the task list of every selected job. Where the output goes
        follows it when another task writes it then."""
        for job in self.jobs:
            before = _final_task(job)
            change(job)
            hand_over(before, _final_task(job))

    def _tasks_changed(self, select: int | None = None) -> None:
        """The selected jobs' task lists changed (each in the same way)."""
        if select is not None:
            self.wanted = task_page(select)
        self.jobs_edited.emit(self.jobs)
        self.refresh(rebuild_editor=True)

    def _add_position(self) -> int:
        """Where the ＋ button adds a task: after the one shown (first after the
        input, last after the output)."""
        tasks = self.jobs[0].tasks if self.jobs else []
        kind, index, _sub = self.page
        if kind == "input":
            return 0
        if kind == "task" and index < len(tasks):
            return index + 1
        return len(tasks)

    def _choose_task(self, at: int, place: QRect) -> None:
        """Open the list of the kinds of tasks at ``place``; the chosen one goes in at ``at``."""
        if self.tasks_locked or not self.jobs:
            return
        self._add_at = at
        self.task_chooser.open_at(place)

    def _task_chosen(self, type_id: str) -> None:
        task_type = REGISTRY.get(type_id)
        if task_type is not None:
            self._add_task(task_type, self._add_at)

    def _add_task(self, task_type, at: int | None = None) -> None:
        if self.tasks_locked or not self.jobs:
            return
        at = self._add_position() if at is None else max(0, min(at, len(self.jobs[0].tasks)))
        self._change_tasks(lambda job: job.tasks.insert(at, TaskEntry(
            type=task_type.id,
            values=task_type.new_job_values(task_type.default_values(), job.inputs))))
        self._tasks_changed(at)

    def _remove_task(self, index: int) -> None:
        tasks = self.jobs[0].tasks if self.jobs else []
        if self.tasks_locked or not 0 <= index < len(tasks):
            return
        self._change_tasks(lambda job: job.tasks.pop(index))
        self._tasks_changed(min(index, len(tasks) - 1) if tasks else None)

    def _turn_task(self, index: int, off: bool) -> None:
        """Turn a task off (it stays, with its settings, but does not run) or on again."""
        tasks = self.jobs[0].tasks if self.jobs else []
        if self.tasks_locked or not 0 <= index < len(tasks):
            return
        self._change_tasks(lambda job: setattr(job.tasks[index], "off", off))
        self._tasks_changed()

    def _move_task(self, index: int, target: int) -> None:
        """Move the task at ``index`` to position ``target`` (in the list without it)."""
        tasks = self.jobs[0].tasks if self.jobs else []
        if self.tasks_locked or not (0 <= index < len(tasks) and 0 <= target < len(tasks)) \
                or target == index:
            return
        self._change_tasks(lambda job: job.tasks.insert(target, job.tasks.pop(index)))
        self._tasks_changed(target)

    def _task_dropped(self, index: int, before: int) -> None:
        """A task dragged on the strip: put it before the task ``before`` (len = last)."""
        self._move_task(index, before - 1 if index < before else before)

    def _task_menu(self, index: int, pos: QPoint) -> None:
        if not self.jobs or index >= len(self.jobs[0].tasks):
            return
        count = len(self.jobs[0].tasks)
        editable = not self.tasks_locked
        menu = QMenu(self)
        add = menu.addAction(tr("Add a task after this one..."))
        add.setEnabled(editable and bool(REGISTRY.types))
        menu.addSeparator()
        off = self.jobs[0].tasks[index].off
        menu.addAction(tr("Turn on") if off else tr("Turn off (keeps its settings)"),
                       lambda: self._turn_task(index, not off)).setEnabled(editable)
        menu.addAction(tr("Where its file goes..."), lambda: self.show_file(index))
        menu.addSeparator()
        menu.addAction(tr("Move earlier"), lambda: self._move_task(index, index - 1)) \
            .setEnabled(editable and index > 0)
        menu.addAction(tr("Move later"), lambda: self._move_task(index, index + 1)) \
            .setEnabled(editable and index < count - 1)
        menu.addSeparator()
        menu.addAction(tr("Remove"), lambda: self._remove_task(index)).setEnabled(editable)
        if menu.exec(pos) is add:
            self._choose_task(index + 1, self.bar.task_place(index))

    def _values_edited(self, index: int, values: dict) -> None:
        if self.tasks_locked or not self.jobs or index >= len(self.jobs[0].tasks):
            return
        # The other selected jobs get only the settings that changed (each keeps its
        # own, e.g. the crop read from its file name).
        before = self.jobs[0].tasks[index].values
        for job in self.jobs:
            job.tasks[index].values = _with_change(job.tasks[index].values, before, values)
        self._update_bar()
        self._show_workflow()
        self._show_changed()
        self.jobs_edited.emit(self.jobs)

    def _file_edited(self, index: int, changes: dict) -> None:
        """What was changed for the file task ``index`` of the first job makes, in every
        selected job (the output's also when their tasks are of other kinds)."""
        if self.read_only or not self.jobs or index >= len(self.jobs[0].tasks):
            return
        differ = self.kinds_differ
        if differ and index != self._final_index(self.jobs[0]):
            return
        changed = False
        for job in self.jobs:
            final = self._final_index(job)
            at = final if differ else index
            if at is None:
                continue
            task = job.tasks[at]
            saving = edited(saving_of(task), at == final, **changes).to_dict()
            changed = changed or saving != task.saving
            task.saving = saving
        if changed:
            self.jobs_edited.emit(self.jobs)
            self.refresh()

    # -- workflows ----------------------------------------------------------------
    def _current_workflow(self) -> str | None:
        """The saved workflow every selected job's tasks are, as a new job with its inputs
        would get them; "" for none (no saved one, edited, or the jobs differ)."""
        for name in self.workflows.names():
            workflow = self.workflows.find(name)
            if workflow is not None and all(
                    _same_tasks(job.tasks, new_job_tasks(workflow.tasks, job.inputs))
                    for job in self.jobs):
                return name
        return ""

    def _loaded_workflow(self) -> str:
        """The saved workflow the selected jobs' tasks were last taken from or saved as,
        whatever they are now ("" = none, or not the same one)."""
        taken = {job.workflow for job in self.jobs}
        name = taken.pop() if len(taken) == 1 else ""
        return name if self.workflows.find(name) is not None else ""

    def _show_workflow(self) -> None:
        combo = self.workflow_combo
        names = self.workflows.names()
        current = self._current_workflow() if self.jobs else ""
        loaded = self._loaded_workflow()
        tip = tr("The saved workflow the selected jobs' tasks are. Choosing one replaces their "
                 "tasks with it.")
        if current:
            top = []
        elif loaded:
            top = [(tr("{name} (changed)").format(name=loaded), "", False)]
            tip = tr("The tasks were taken from the workflow {name} and are no longer the same. "
                     "Choose it in the list to set them back, or save them with the button at "
                     "the right.").format(name=loaded)
        elif len({job.workflow for job in self.jobs}) > 1:
            top = [(tr(MIXED_TEXT), "", False)]
        else:
            top = [(tr("(not a saved workflow)") if names else tr("(no workflows saved)"), "",
                    False)]
        combo.setToolTip(tip)
        fill_choices(combo, workflow_items(self.workflows, top), current)
        if combo.currentIndex() < 0:
            combo.setCurrentIndex(0)
        editable = bool(self.jobs) and not self.read_only
        combo.setEnabled(editable and bool(names))
        self.clear_tasks_button.setEnabled(editable and any(job.tasks for job in self.jobs))
        self.save_workflow_button.setEnabled(bool(self.jobs) and bool(self.jobs[0].tasks))
        self.manage_workflows_button.setEnabled(bool(names))

    def _workflow_chosen(self, index: int) -> None:
        name = self.workflow_combo.itemData(index)
        if name:
            self.apply_workflow(name)
        self._show_workflow()     # (also when the replacing was declined)

    def apply_workflow(self, name: str) -> None:
        workflow = self.workflows.find(name)
        if workflow is None or self.read_only or not self.jobs:
            return
        # Compared as _current_workflow does: as a new job with its inputs would get the
        # workflow (the crop of a file name's tags is not a change of the user's).
        if any(job.tasks and not _same_tasks(job.tasks, new_job_tasks(workflow.tasks, job.inputs))
               for job in self.jobs) \
                and QMessageBox.question(self, tr("Workflow"), tr(
                    "Replace the tasks of {count} job(s) with the workflow {name}?").format(
                    count=len(self.jobs), name=name)) != QMessageBox.StandardButton.Yes:
            return
        for job in self.jobs:
            job.tasks = new_job_tasks(workflow.tasks, job.inputs)
            job.workflow = name
        self.jobs_edited.emit(self.jobs)
        self.wanted = task_page(0)
        self.refresh(rebuild_editor=True)

    def clear_tasks(self) -> None:
        """Remove every task of the selected jobs (Input → Output), to build a workflow
        from nothing."""
        if self.read_only or not any(job.tasks for job in self.jobs):
            return
        if QMessageBox.question(self, tr("Workflow"), tr(
                "Remove all the tasks of {count} job(s)? (Input → Output only)").format(
                count=len(self.jobs))) != QMessageBox.StandardButton.Yes:
            return
        for job in self.jobs:
            job.tasks = []
            job.workflow = ""
        self.jobs_edited.emit(self.jobs)
        self.wanted = INPUT_PAGE
        self.refresh(rebuild_editor=True)

    def save_workflow(self) -> None:
        if not self.jobs or not self.jobs[0].tasks:
            return
        names = self.workflows.names()
        # The workflow the jobs were last taken from (or saved as), else the one their tasks
        # are: to overwrite it after editing, OK is enough.
        loaded = self._loaded_workflow() or self._current_workflow()
        name = ask_name(self, tr("Save as a workflow"),
                        tr("Name (new jobs can start with these tasks and their settings):"),
                        workflow_items(self.workflows), loaded if loaded in names else None,
                        organizer=self.workflow_combo.organizer,
                        refresh=lambda: workflow_items(self.workflows))
        if self.workflows.names() != names:     # (renamed / deleted in Organize)
            names = self.workflows.names()
            self.workflows_changed.emit()
            self._show_workflow()
        if name is None:
            return
        if name in names and QMessageBox.question(
                self, tr("Save as a workflow"),
                tr("Replace the workflow {name}?").format(name=name)) \
                != QMessageBox.StandardButton.Yes:
            return
        # Saving does not change the workflow new jobs start with (the toolbar's list does).
        first = self.jobs[0]
        workflow_arrangement().place(name, loaded, names)    # (a new one: by the loaded one)
        self.workflows.put(name, first.tasks)
        for job in self.jobs:
            if _same_tasks(job.tasks, first.tasks):
                job.workflow = name
        self.jobs_edited.emit(self.jobs)
        self.workflows_changed.emit()
        self._show_workflow()

    def _manage_workflows(self) -> None:
        ArrangeDialog(self, self.workflow_combo.organizer).exec()
        self.workflows_changed.emit()
        self._show_workflow()


def _with_change(own: dict, before: dict, after: dict) -> dict:
    """``own`` with what is different in ``after`` from ``before``."""
    changed = {key: value for key, value in after.items()
               if key not in before or before[key] != value}
    return {key: value for key, value in {**own, **changed}.items()
            if key in after or key not in before}


def _final_task(job: Job) -> TaskEntry | None:
    """The task that writes the job's output."""
    last = last_writer(job)
    return job.tasks[last[0]] if last is not None else None


def _same_tasks(a: list[TaskEntry], b: list[TaskEntry]) -> bool:
    return len(a) == len(b) and all(
        x.type == y.type and x.values == y.values and x.saving == y.saving and x.off == y.off
        for x, y in zip(a, b))
