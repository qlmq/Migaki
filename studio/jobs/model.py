"""The job list model: the jobs in queue order, shown as ``JobRow``s."""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, QTimer

from studio.jobs import store
from studio.jobs.checks import JobChecks, changed_since_run
from studio.jobs.job import (
    CANCELED, DONE, FAILED, RUNNING, STATUS_LABELS, WAITING, Job, TaskEntry, format_clock,
)
from studio.jobs.plan import planned_output, saved_states
from studio.jobs.saving import BLOCKED, NEW, REDO, REUSE, UNNEEDED
from studio.shell.i18n import tr
from studio.taskkit.registry import REGISTRY

JOB_ROLE = Qt.ItemDataRole.UserRole
JOB_ROW_ROLE = Qt.ItemDataRole.UserRole + 1


@dataclass
class JobRow:
    """What the job list (studio/job_list.py) shows for one job."""
    inputs: list[str]
    output: str = ""                    # planned or written output path
    tasks: list[str] = field(default_factory=list)  # display names, in order
    current_task: int | None = None     # index of the running (or failed) task
    status: str = WAITING
    frames_done: int = 0                # of the current task
    frames_total: int = 0
    fps: float = 0.0
    stage: str = ""                     # e.g. "Loading the model"; shown instead of frames
    eta: float | None = None            # seconds left in the current task (None = unknown)
    elapsed: float | None = None        # seconds since the job started (running / finished)
    average_fps: float | None = None    # done: its output frames per second of its time
    error: str = ""
    problem: str = ""                   # waiting: what keeps it from starting
    changed: bool = False               # done: its settings were changed after it ran
    off: tuple[int, ...] = ()           # the tasks that are off


def task_name(task: TaskEntry) -> str:
    task_type = REGISTRY.get(task.type)
    if task_type is None:
        return tr("{type} (not available)").format(type=task.type)
    return task_type.display_name(task.values)


def short_error(error: str) -> str:
    """An error in one line: its first, with the next when it only introduces that."""
    lines = [line.strip() for line in error.splitlines() if line.strip()]
    return " ".join(lines[:2] if lines and lines[0].endswith(":") else lines[:1])


def done_text(seconds: float | None, fps: float | None) -> str:
    """"Done in 0:01:23 · 14.87 fps" (of a job or a task; no frames counted: no fps)."""
    if seconds is None:
        return tr("Done")
    if fps is None:
        return tr("Done in {time}").format(time=format_clock(seconds))
    return tr("Done in {time} · {fps} fps").format(time=format_clock(seconds), fps=f"{fps:.2f}")


def task_state(task: TaskEntry) -> str:
    """A task's state for the job's tooltip: off, done (time, fps), running (stage, %),
    failed (the error's first line), canceled or waiting."""
    if task.off:
        return tr("Off")
    if task.status == DONE:
        return done_text(task.elapsed(), task.average_fps())
    if task.status == RUNNING:
        percent = (f"{100 * task.frames_done // task.frames_total}%"
                   if task.frames_total else "")
        detail = " ".join(filter(None, [task.stage, percent]))
        return tr("Running") + (f" · {detail}" if detail else "")
    if task.status == FAILED:
        error = short_error(tr(task.error)) if task.error else ""
        return tr("Failed: {error}").format(error=error) if error else tr("Failed")
    if task.status == CANCELED:
        return tr("Canceled")
    return tr(STATUS_LABELS.get(task.status, task.status))


def saved_text(state: str) -> str:
    """What a task will do with its saved file, or that it will not run because a later
    one's is used (plan.saved_states), in words, translated."""
    if state == NEW:
        return tr("saves a new file")
    if state == REUSE:
        return tr("uses the saved file")
    if state == REDO:
        return tr("makes the saved file again")
    if state == UNNEEDED:
        return tr("does not run: a later task's saved file is used")
    return tr("a file it may not replace is there") if state in BLOCKED else ""


def problem_text(problem: str) -> str:
    return tr("Cannot start: {problem}").format(problem=problem)


def changed_text() -> str:
    return tr("The settings were changed after it ran: requeue it to run it with them")


def job_tooltip(job: Job, problem: str = "") -> str:
    """The inputs, what is to be known about the job, then each task's state (and while it
    waits, what it will do with a saved file)."""
    lines = list(job.inputs)
    if problem:
        lines += ["", problem_text(problem)]
    if changed_since_run(job):
        lines += ["", changed_text()]
    if job.tasks:
        try:
            states = saved_states(job) if job.status not in (RUNNING, DONE) else {}
        except KeyError:
            states = {}
        lines.append("")
        for number, task in enumerate(job.tasks, 1):
            text = f"{number}. {task_name(task)} — {task_state(task)}"
            if number - 1 in states:
                text += f" ({saved_text(states[number - 1])})"
            lines.append(text)
    return "\n".join(lines)


def job_row(job: Job, problem: str = "") -> JobRow:
    current = job.current()
    return JobRow(
        inputs=job.inputs,
        output=planned_output(job),
        tasks=[task_name(task) for task in job.tasks],
        current_task=job.current_task,
        status=job.status,
        frames_done=current.frames_done if current else 0,
        frames_total=current.frames_total if current else 0,
        fps=current.fps if current else 0.0,
        stage=current.stage if current else "",
        eta=job.eta(),
        elapsed=job.elapsed(),
        average_fps=job.average_fps(),
        # Fixed texts ("Canceled") are translated here; those with values in them were
        # translated when they were set (runner._check).
        error=tr(job.error) if job.error else "",
        problem=problem,
        changed=changed_since_run(job),
        off=tuple(i for i, task in enumerate(job.tasks) if task.off),
    )


class JobModel(QAbstractListModel):
    RECHECK_MS = 300        # after the last change

    def __init__(self, parent=None):
        super().__init__(parent)
        self.jobs: list[Job] = store.load_queue()
        # What keeps the waiting jobs from starting (job id -> the first problem). Any
        # change may make or solve one (a file another job writes, a tool, a template), so
        # all of them are checked again shortly after it, on the thread of JobChecks.
        self._problems: dict[str, str] = {}
        self.checks = JobChecks(tr, self)
        self.checks.found.connect(self._problem_found)
        self._recheck = QTimer(self, singleShot=True, interval=self.RECHECK_MS)
        self._recheck.timeout.connect(self._check_waiting)
        self.recheck()

    # -- what keeps a waiting job from starting -----------------------------------
    def recheck(self) -> None:
        self._recheck.start()

    def _check_waiting(self) -> None:
        ids = {job.id for job in self.jobs}
        self._problems = {i: p for i, p in self._problems.items() if i in ids}
        self.checks.ask([job for job in self.jobs if job.status == WAITING])

    def _problem_found(self, job_id: str, problem: str) -> None:
        if self._problems.get(job_id, "") == problem:
            return
        self._problems[job_id] = problem
        for row, job in enumerate(self.jobs):
            if job.id == job_id:
                self.dataChanged.emit(self.index(row, 0), self.index(row, 0))

    def problem(self, job: Job) -> str:
        return self._problems.get(job.id, "") if job.status == WAITING else ""

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.jobs)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.jobs):
            return None
        job = self.jobs[index.row()]
        if role == JOB_ROLE:
            return job
        if role == JOB_ROW_ROLE:
            return job_row(job, self.problem(job))
        if role == Qt.ItemDataRole.ToolTipRole:
            return job_tooltip(job, self.problem(job))
        return None

    def flags(self, index):
        base = super().flags(index)
        return base | Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else base

    # -- changes ------------------------------------------------------------------
    def row_of(self, job: Job) -> int:
        for row, item in enumerate(self.jobs):
            if item is job:
                return row
        return -1

    def job_changed(self, job: Job) -> None:
        row = self.row_of(job)
        if row >= 0:
            index = self.index(row, 0)
            self.dataChanged.emit(index, index)
        if job.status != RUNNING:       # (not at each step of its progress)
            self.recheck()

    def refresh_all(self) -> None:
        self.recheck()
        if self.jobs:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.jobs) - 1, 0))

    def add(self, jobs: list[Job], row: int | None = None) -> None:
        """Add ``jobs`` at the end (or before ``row``)."""
        if not jobs:
            return
        start = len(self.jobs) if row is None else row
        self.beginInsertRows(QModelIndex(), start, start + len(jobs) - 1)
        self.jobs[start:start] = jobs
        self.endInsertRows()
        self.recheck()

    def remove(self, jobs: list[Job]) -> None:
        for job in jobs:
            row = self.row_of(job)
            if row >= 0:
                self.beginRemoveRows(QModelIndex(), row, row)
                del self.jobs[row]
                self.endRemoveRows()

    def move(self, jobs: list[Job], row: int) -> bool:
        """Move ``jobs`` (in list order) to before ``row``; they stay selected. False: they
        are there already."""
        moving = [job for job in self.jobs if any(job is j for j in jobs)]
        if not moving:
            return False
        before = self.jobs[row] if row < len(self.jobs) else None
        while before is not None and any(before is j for j in moving):
            row += 1
            before = self.jobs[row] if row < len(self.jobs) else None
        rest = [job for job in self.jobs if not any(job is j for j in moving)]
        at = len(rest) if before is None else next(i for i, j in enumerate(rest) if j is before)
        order = rest[:at] + moving + rest[at:]
        if all(a is b for a, b in zip(order, self.jobs)):
            return False
        self.layoutAboutToBeChanged.emit()
        indexes = self.persistentIndexList()
        held = [self.jobs[index.row()] for index in indexes]
        self.jobs = order
        self.changePersistentIndexList(
            indexes, [self.index(self.row_of(job), 0) for job in held])
        self.layoutChanged.emit()
        return True

    def save(self) -> None:
        store.save_queue(self.jobs)
