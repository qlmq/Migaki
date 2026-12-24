"""Running jobs: one at a time, each task in order, on a worker thread.

``run_job`` runs one job to the end (no Qt; tests call it directly).
For each task it plans the output (the working folder, the place its saving says, or
the job's output for the final task: the last one that writes a file), skips a task
whose earlier output is still valid (same fingerprint: same inputs, same task
settings, same tasks before it; the final task and those after it always run, unless
its output is to be used again) and the tasks before it (``plan.decide``), calls the task type's ``run`` with a
temporary output name and moves the file into place when ``run`` succeeds. A task that
writes no file (``writes_output = False``) passes its input on to the next task.

A saved task's file (``saving.py``) is still valid by the app's record (also from an
earlier job, or whatever it is, if the task says so); a file there that the app may not
replace stops the job. The record is written when the task makes the file.

When the job succeeds the working folder is removed, and the saved files not to be kept.
When it fails or is canceled the folder stays (with the finished tasks' outputs and
log.txt), so a requeued job continues from the first task that has to run again.

``run_tasks_before`` runs the tasks before one task the same way (for the
preview of its input: tasks that may run for one, ``can_preview``); the job
then reuses their outputs. Before a job (or those tasks) runs, ``checks.job_problems``
says what keeps it from starting (also shown on the settings tab).

A task that fails when Windows' virtual memory was nearly used up says so
(``memory.py``): the error itself often does not.

``QueueRunner`` takes waiting jobs from the list in order and reports to the
window through Qt signals (queued to the GUI thread).
"""

from __future__ import annotations

import os
import shutil
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from studio import memory
from studio.jobs.checks import job_problems
from studio.jobs.job import CANCELED, DONE, FAILED, RUNNING, SKIPPED, WAITING, Job, speed_text
from studio.jobs.plan import (
    LOG_NAME, OFF, PASS, USE, TaskPlan, decide, free_path, partial_path, plan_tasks, work_dir,
)
from studio.jobs.saving import BLOCKED, NUMBER, RECORDS, REUSE, state_of
from studio.shell.i18n import tr
from studio.taskkit.base import Canceled, RunContext, TaskError
from studio.taskkit.registry import REGISTRY

UPDATE_INTERVAL = 0.25  # seconds between progress updates sent to the window
# The log (English, as log.txt): a run starts with a JOB_RULE line (date, name) and ends
# with one (the result, the time and the output frames per second). Each task has a
# TASK_RULE line of its own with its name (the only line with it), then what it writes,
# then its result, time and speed.
JOB_RULE = "====="
TASK_RULE = "-----"
ENDED = {DONE: "Done in", FAILED: "Failed after", CANCELED: "Canceled after"}
# Jobs whose tasks run for a preview now (ids): the queue leaves them until that ends.
PREPARING: set[str] = set()


def _remove(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    except OSError:
        pass


class _JobLog:
    """Lines to the job (shown in the window) and to log.txt in the working folder."""

    def __init__(self, job: Job, folder: Path, on_line: Callable[[Job, str], None]):
        self.job, self.on_line = job, on_line
        self.path = folder / LOG_NAME

    def __call__(self, text: str) -> None:
        for line in str(text).splitlines() or [""]:
            line = line.rstrip()
            self.job.add_log(line)
            try:
                with open(self.path, "a", encoding="utf-8") as file:
                    file.write(line + "\n")
            except OSError:
                pass
            self.on_line(self.job, line)


def run_job(job: Job, canceled: threading.Event,
            on_update: Callable[[Job], None] = lambda job: None,
            on_line: Callable[[Job, str], None] = lambda job, line: None,
            root: Path | None = None) -> None:
    """Run ``job`` (its status ends as done, failed or canceled)."""
    folder = work_dir(job, root)
    job.status, job.started, job.finished = RUNNING, time.time(), None
    job.error, job.current_task, job.result_path = "", None, ""
    job.log.clear()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        _finish(job, FAILED, f"Cannot create the working folder {folder}: {error}", on_update)
        return
    log = _JobLog(job, folder, on_line)
    log(f"{JOB_RULE} {datetime.now():%Y-%m-%d %H:%M:%S} {job.name} {JOB_RULE}")
    on_update(job)

    problem = _check(job)
    if problem:
        log(problem)
        _finish(job, FAILED, problem, on_update, log)
        return
    plans = plan_tasks(job, root)
    final_index = next((p.index for p in plans if p.final), len(plans) - 1)
    status, _ = _run_plans(job, plans, len(plans), folder, canceled, log, on_update)
    if status != DONE:
        task = job.tasks[job.current_task]
        message = task.error or ("Canceled" if status == CANCELED else "Failed")
        _finish(job, status, message, on_update, log)
        return
    job.result_path = job.tasks[final_index].output
    log(f"Output: {job.result_path}")
    for plan in plans:          # saved, but not to be kept once the job is done
        if plan.saving is not None and not plan.final and not plan.saving.keep \
                and state_of(plan.output, plan.fingerprint, job.inputs) == REUSE:
            # (what this task makes, unchanged: never a file of the user's or of other settings)
            task_type = REGISTRY.get(job.tasks[plan.index].type)
            for path in [plan.output, *task_type.companion_paths(plan.output)]:
                _remove(path)
            RECORDS.remove(plan.output)
            log(f"Removed {plan.output} (saved until the job is done)")
    job.ran = job.settings()
    _finish(job, DONE, "", on_update, log)
    _remove(folder)


def _run_plans(job: Job, plans: list[TaskPlan], count: int, folder: Path, canceled, log,
               on_update) -> tuple[str, list[Path]]:
    """Run (or reuse, or pass by) the first ``count`` tasks; (DONE or the failing task's
    status, the next task's inputs)."""
    inputs = [Path(p) for p in job.inputs]
    steps, _states = decide(job, plans, count)
    for plan, task, step in zip(plans, job.tasks, steps):
        task_type = REGISTRY.get(task.type)
        name = task_type.display_name(task.values) if task_type is not None else task.type
        log(f"{TASK_RULE} [{plan.index + 1}/{len(plans)}] {name} {TASK_RULE}")
        if step == OFF:
            # (what it made before stays: turned on again it may be used)
            log("Off, not run")
            task.frames = 0     # (not of this run: Job.output_frames)
            continue
        if step == PASS:
            log("Not run: a later task's saved file is used")
            task.reset_progress()
            task.status, task.output, task.fingerprint = SKIPPED, "", ""
            on_update(job)
            continue
        if step == USE:
            if not plan.writes:
                log("Done before, skipped")
                continue
            log(f"Reusing {plan.output}" + (" (saved)" if plan.saving is not None else ""))
            if plan.saving is not None:
                task.reset_progress()
                task.status, task.output, task.fingerprint = DONE, str(plan.output), plan.fingerprint
                on_update(job)
            inputs = [plan.output]
            continue
        task_inputs = inputs
        if len(inputs) > 1 and not task_type.multiple_inputs:
            log(f"{name} reads one file: using the first of "
                f"the {len(inputs)} inputs ({inputs[0].name})")
            task_inputs = inputs[:1]   # (a task that writes nothing passes on all of them)
        if plan.saving is not None and state_of(
                plan.output, plan.fingerprint, job.inputs, plan.saving.existing) in BLOCKED:
            # (checks.job_problems stops it before the job starts: a late change)
            job.current_task = plan.index
            task.status, task.error = FAILED, tr(
                "A file the app may not replace is at {path}").format(path=plan.output)
            log(task.error)
            on_update(job)
            return FAILED, inputs
        status = _run_task(job, plan, task, task_type, task_inputs, folder, canceled, log,
                           on_update, plan.final)
        if status != DONE:
            return status, inputs
        if plan.writes:
            inputs = [Path(task.output)]
    return DONE, inputs


def run_tasks_before(job: Job, index: int, canceled: threading.Event,
                     on_line: Callable[[Job, str], None] = lambda job, line: None,
                     on_update: Callable[[Job], None] = lambda job: None,
                     root: Path | None = None) -> list[str]:
    """Run the tasks before task ``index`` as the job would (reusing those still
    valid) and return task ``index``'s input files: for its preview. The tasks'
    statuses and outputs are kept, so the job reuses them. Raises TaskError
    (English) or Canceled."""
    problem = _check(job, upto=index)
    if problem:
        raise TaskError(problem)
    plans = plan_tasks(job, root)
    final_index = next((p.index for p in plans if p.final), len(plans) - 1)
    if index > final_index:
        raise TaskError("The tasks before this one write the job's output")
    folder = work_dir(job, root)
    folder.mkdir(parents=True, exist_ok=True)
    log = _JobLog(job, folder, on_line)
    log(f"{JOB_RULE} {datetime.now():%Y-%m-%d %H:%M:%S} {job.name}: the input of task "
        f"{index + 1} for a preview {JOB_RULE}")
    status, inputs = _run_plans(job, plans, index, folder, canceled, log, on_update)
    job.current_task = None
    on_update(job)
    if status == CANCELED:
        raise Canceled()
    if status != DONE:
        failed = next(t for t in job.tasks if t.status == FAILED)
        raise TaskError(failed.error or "Failed")
    return [str(p) for p in inputs]


def _check(job: Job, upto: int | None = None) -> str:
    """The problem that keeps the job from starting ('' = none), in the app's language
    (it becomes the job's error, with values in it: it cannot be translated when shown);
    ``upto``: of the tasks before that one only."""
    found = job_problems(job, tr, upto=upto)
    return found[0] if found else ""


def _run_task(job, plan: TaskPlan, task, task_type, inputs, folder, canceled, log,
              on_update, last) -> str:
    output = plan.output
    if plan.way == NUMBER:
        output = free_path(output)      # (the job's output: a file there is kept)
    temporary = partial_path(output)
    _remove(temporary)
    job.current_task = plan.index        # also for a failure here: run_job reports its error
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        task.status, task.error = FAILED, tr("Cannot create the folder {path}: {error}").format(
            path=output.parent, error=error)
        log(task.error)
        return FAILED
    task.reset_progress()
    task.status, task.started = RUNNING, time.time()
    task.output = task.fingerprint = ""
    if task_type.writes_output:
        log(f"Output: {output}")
    on_update(job)

    last_update = [0.0]

    def report(done=None, total=None, fps=None, stage=None, frames=True) -> None:
        if done is not None:
            task.frames_done = int(done)
            if frames:
                task.frames = max(task.frames, task.frames_done)
        if total is not None:
            task.frames_total = int(total)
        if fps is not None:
            task.fps = float(fps)
        if stage is not None:
            task.stage = str(stage)
        now = time.monotonic()
        if now - last_update[0] >= UPDATE_INTERVAL:
            last_update[0] = now
            on_update(job)

    context = RunContext(inputs=list(inputs), output=temporary, work_dir=folder,
                         values=dict(task.values), canceled=canceled, report=report, log=log,
                         env=dict(os.environ), destination=output)
    status, error = DONE, ""
    watch = memory.Watch()
    try:
        with watch:
            task_type.run(context)
        if canceled.is_set():
            raise Canceled()
        if task_type.writes_output:
            if not temporary.is_file():
                raise TaskError(tr("The task wrote no output ({name})").format(name=temporary.name))
            os.replace(temporary, output)
            if last or plan.saving is not None:     # (the job's output: may be used later)
                RECORDS.put(output, plan.fingerprint, job.inputs)
    except Canceled:
        status, error = CANCELED, "Canceled"
    except TaskError as failure:
        status, error = FAILED, str(failure) or "Failed"
    except Exception as failure:  # a task type's own bug: show it, keep the app running
        status = FAILED
        error = "".join(traceback.format_exception_only(type(failure), failure)).strip()
        log(traceback.format_exc())
    if status == FAILED and watch.ran_out(error):
        free, limit = watch.lowest
        log(f"Virtual memory (RAM + page file): {free:.1f} of {limit:.1f} GB free at the lowest. "
            f"Using the most now: {memory.programs_text(5)}")
        error = tr("Possibly out of virtual memory (RAM + page file: {free} of {limit} GB free at "
                   "the lowest): {error}").format(free=f"{free:.1f}", limit=f"{limit:.1f}",
                                                  error=error)
    task.finished = time.time()
    task.status, task.error = status, error
    seconds = task.finished - task.started
    if status == DONE:
        task.output = str(output) if task_type.writes_output else ""
        task.fingerprint = plan.fingerprint
        log(f"{ENDED[status]} {speed_text(seconds, task.frames)}")
    else:
        log(f"{ENDED[status]} {speed_text(seconds, 0)}" + (f": {error}" if status == FAILED else ""))
        if last or plan.saving is not None:
            _remove(temporary)  # not left next to the user's files
    on_update(job)
    return status


def _finish(job: Job, status: str, error: str, on_update, log=None) -> None:
    job.status, job.error, job.finished = status, error, time.time()
    if status == DONE:
        job.current_task = None
    if log is not None:
        frames = job.output_frames() if status == DONE else 0
        log(f"{JOB_RULE} {ENDED[status]} {speed_text(job.elapsed() or 0.0, frames)} {JOB_RULE}")
    on_update(job)


class QueueRunner(QObject):
    """Runs the waiting jobs in list order, one at a time, on a worker thread."""

    job_updated = Signal(object)          # Job
    job_log = Signal(object, str)         # Job, line
    job_started = Signal(object)          # Job
    job_finished = Signal(object)         # Job (done, failed or canceled)
    running_changed = Signal(bool)        # (it may arrive late: ``active`` is the state)

    def __init__(self, jobs: Callable[[], list[Job]], parent=None):
        super().__init__(parent)
        self._jobs = jobs
        # Held while the queue takes its next job, and by the window while it removes,
        # skips or requeues jobs: a job is not removed between being taken and running.
        self.lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._canceled = threading.Event()
        self._stop_after = False
        self._only: frozenset[str] | None = None    # the ids of the jobs to run (None: any)
        self._ended = True
        self.current: Job | None = None

    @property
    def active(self) -> bool:
        """Running jobs (False already while running_changed(False) is delivered)."""
        return self._thread is not None and self._thread.is_alive() and not self._ended

    def taken(self, job: Job) -> bool:
        """Running, or taken by the queue to run next (hold ``lock`` while asking)."""
        return job.status == RUNNING or job is self.current

    @property
    def stopping(self) -> bool:
        """No job is run after the current one."""
        return self.active and self._stop_after

    @property
    def only_chosen(self) -> bool:
        """Running only the jobs it was started with."""
        return self.active and self._only is not None

    def start(self, only: list[Job] | None = None) -> None:
        """Run the waiting jobs (``only``: those of them, then stop)."""
        if self.active:
            return
        self._stop_after = False
        self._only = None if only is None else frozenset(job.id for job in only)
        self._ended = False
        self._thread = threading.Thread(target=self._work, name="queue", daemon=True)
        self._thread.start()
        self.running_changed.emit(True)

    def stop(self, job: Job | None = None) -> bool:
        """Cancel ``job`` if it is still the running one (True) and stop the queue."""
        self._stop_after = True
        if job is not None and job is self.current:
            self._canceled.set()
            return True
        return job is None

    def stop_after_current(self, stop: bool = True) -> None:
        """Let the running job finish, then stop the queue (False: go on after all)."""
        if self.active:
            self._stop_after = stop

    def _next(self) -> Job | None:
        return next((job for job in list(self._jobs())
                     if job.status == WAITING and job.id not in PREPARING
                     and (self._only is None or job.id in self._only)), None)

    def _work(self) -> None:
        try:
            while not self._stop_after:
                with self.lock:
                    job = self._next()
                    if job is None:
                        break
                    self._canceled = threading.Event()
                    self.current = job
                self.job_started.emit(job)
                try:
                    run_job(job, self._canceled, self.job_updated.emit, self.job_log.emit)
                except Exception as failure:  # the app's own bug: fail the job, keep the queue
                    error = "".join(traceback.format_exception_only(type(failure), failure))
                    self.job_log.emit(job, traceback.format_exc().rstrip())
                    for task in job.tasks:
                        if task.status == RUNNING:
                            task.status, task.error = FAILED, error.strip()
                    _finish(job, FAILED, error.strip(), self.job_updated.emit)
                    threading.excepthook(threading.ExceptHookArgs(
                        (type(failure), failure, failure.__traceback__, threading.current_thread())))
                self.current = None
                self.job_finished.emit(job)
        finally:
            self.current = None
            self._ended = True
            self.running_changed.emit(False)
