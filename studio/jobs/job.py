"""A job: one input (or several joined) and the tasks run on it in order.

The first task reads the job's inputs; each later task reads the previous
task's output. The last task writes the job's output (next to the input by
default); the others write into the job's working folder, which is removed
when the job succeeds and kept when it fails, so a requeued job can reuse the
outputs of the tasks that finished (see ``runner.py``), or save it. Where each file goes
and its name: the task's ``saving`` (``saving.py``).
"""

from __future__ import annotations

import copy
import time
import uuid
from dataclasses import MISSING, dataclass, field, fields, replace
from pathlib import Path

from studio.jobs.saving import NUMBER, REPLACE, edited, saving_of

WAITING, RUNNING, DONE, FAILED, CANCELED = "waiting", "running", "done", "failed", "canceled"
SKIPPED = "skipped"   # waiting, but the queue passes it by (e.g. a job kept to edit a workflow)
STATUSES = (WAITING, RUNNING, DONE, FAILED, CANCELED, SKIPPED)
STATUS_LABELS = {WAITING: "Waiting", RUNNING: "Running", DONE: "Done", FAILED: "Failed",
                 CANCELED: "Canceled", SKIPPED: "Skipped"}  # English; translated when shown
# The color of each status: a role of the app's colors (shell/theme.py).
STATUS_ROLES = {WAITING: "waiting", RUNNING: "info", DONE: "success", FAILED: "error",
                CANCELED: "canceled", SKIPPED: "skipped"}
LOG_LIMIT = 5000  # lines kept in memory per job (the working folder has the whole log)


def format_clock(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    total = int(seconds)
    return f"{total // 3600:d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def speed_text(seconds: float, frames: int) -> str:
    """The log's (English) "0:01:23, 1234 frames, 14.87 fps" (no frames: the time only)."""
    text = format_clock(seconds)
    if frames and seconds > 0:
        text += f", {frames} frames, {frames / seconds:.2f} fps"
    return text


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class TaskEntry:
    type: str                            # the task type's ID (its folder name)
    values: dict = field(default_factory=dict)
    id: str = field(default_factory=_new_id)
    status: str = WAITING
    frames_done: int = 0
    frames_total: int = 0
    fps: float = 0.0
    stage: str = ""
    frames: int = 0                      # the most frames its progress counted (0: it counted
                                         # none, e.g. only parts of a whole): for its speed
    started: float | None = None
    finished: float | None = None
    error: str = ""
    output: str = ""                     # the file the task wrote
    fingerprint: str = ""                # of the run that wrote it
    saving: dict = field(default_factory=dict)   # where its output is saved (saving.Saving)
    off: bool = False                    # kept with its settings, but the job runs as if it
                                         # were not there

    def reset_progress(self) -> None:
        self.status = WAITING
        self.frames_done = self.frames_total = self.frames = 0
        self.fps = 0.0
        self.stage = self.error = ""
        self.started = self.finished = None

    def elapsed(self) -> float | None:
        if self.started is None:
            return None
        end = self.finished if self.finished is not None and self.status != RUNNING else time.time()
        return max(0.0, end - self.started)

    def average_fps(self) -> float | None:
        """Frames per second of the whole run (start-up included); None: not done, or
        no frames counted."""
        seconds = self.elapsed()
        if self.status != DONE or not self.frames or not seconds:
            return None
        return self.frames / seconds

    def copy_settings(self) -> TaskEntry:
        """The same task, not yet run (for another job)."""
        return TaskEntry(type=self.type, values=copy.deepcopy(self.values),
                         saving=dict(self.saving), off=self.off)


@dataclass
class Job:
    inputs: list[str]
    tasks: list[TaskEntry] = field(default_factory=list)
    workflow: str = ""                   # the saved workflow its tasks were last taken from
                                         # or saved as (offered first when saving again)
    id: str = field(default_factory=_new_id)
    status: str = WAITING
    current_task: int | None = None      # index of the running / failed / canceled task
    started: float | None = None
    finished: float | None = None
    error: str = ""
    result_path: str = ""                # the output written by the last run
    ran: dict = field(default_factory=dict)   # done: the settings it ran with (``settings``)
    log: list[str] = field(default_factory=list, repr=False)  # not saved

    @property
    def name(self) -> str:
        return Path(self.inputs[0]).name if self.inputs else ""

    def elapsed(self) -> float | None:
        if self.started is None:
            return None
        end = self.finished if self.finished is not None and self.status != RUNNING else time.time()
        return max(0.0, end - self.started)

    def output_frames(self) -> int:
        """The frames of its output: those of the last done task that counted frames."""
        return next((t.frames for t in reversed(self.tasks) if t.status == DONE and t.frames), 0)

    def average_fps(self) -> float | None:
        """Output frames per second of the whole job's time (tasks reused from an
        earlier run took none of it); None: not done, or no frames counted."""
        seconds = self.elapsed()
        frames = self.output_frames()
        if self.status != DONE or not frames or not seconds:
            return None
        return frames / seconds

    def current(self) -> TaskEntry | None:
        if self.current_task is None or not 0 <= self.current_task < len(self.tasks):
            return None
        return self.tasks[self.current_task]

    def eta(self) -> float | None:
        """Seconds left in the running task (unknown for the tasks after it)."""
        task = self.current()
        if self.status != RUNNING or task is None or not task.fps or not task.frames_total:
            return None
        return max(0, task.frames_total - task.frames_done) / task.fps

    def settings(self) -> dict:
        """A copy of what a run depends on, kept when it is done (``ran``) to tell whether
        it was changed since (``checks.changed_since_run``)."""
        return {"inputs": list(self.inputs),
                "tasks": [{"type": t.type, "values": copy.deepcopy(t.values),
                           "saving": dict(t.saving), "off": t.off} for t in self.tasks]}

    def snapshot(self) -> Job:
        """The job as it is now (without its log), to read on another thread."""
        return replace(self, inputs=list(self.inputs), ran={}, log=[], tasks=[
            replace(t, values=copy.deepcopy(t.values), saving=dict(t.saving))
            for t in self.tasks])

    def duplicate(self) -> Job:
        """A new job with the same inputs and tasks, to run with other settings. An output
        that replaces the file there gets a number instead: the two jobs would replace each
        other's."""
        tasks = [t.copy_settings() for t in self.tasks]
        for task in tasks:
            if task.saving.get("existing") == REPLACE:
                task.saving = edited(saving_of(task), True, existing=NUMBER).to_dict()
        return Job(inputs=list(self.inputs), tasks=tasks, workflow=self.workflow,
                   status=SKIPPED if self.status == SKIPPED else WAITING)

    def requeue(self) -> None:
        """Wait to run again. Task outputs stay: the runner reuses those still valid."""
        self.status = WAITING
        self.ran = {}
        self.current_task = None
        self.started = self.finished = None
        self.error = self.result_path = ""   # the next run's output is planned again
        for task in self.tasks:
            if task.status != DONE:
                task.reset_progress()

    def skip(self) -> None:
        """Not to run until requeued: as requeue (task outputs stay), then skipped."""
        self.requeue()
        self.status = SKIPPED

    def add_log(self, line: str) -> None:
        self.log.append(line)
        if len(self.log) > LOG_LIMIT:
            del self.log[:len(self.log) - LOG_LIMIT]

    # -- saving -------------------------------------------------------------------
    def to_dict(self) -> dict:
        data = {f.name: getattr(self, f.name) for f in fields(self) if f.name not in ("log", "tasks")}
        data["tasks"] = [{f.name: getattr(t, f.name) for f in fields(t)} for t in self.tasks]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Job:
        """Strict: unknown entries, missing required ones or wrong types raise ValueError."""
        values = _checked(cls, data, "job", skip=("log", "tasks"))
        tasks = data.get("tasks", [])
        if not isinstance(tasks, list):
            raise ValueError("job: 'tasks' is not a list")
        job = cls(**values, tasks=[TaskEntry(**_checked(TaskEntry, t, "task")) for t in tasks])
        if not job.inputs or not all(isinstance(p, str) for p in job.inputs):
            raise ValueError("job: 'inputs' must be a list of paths")
        for status in [job.status] + [t.status for t in job.tasks]:
            if status not in STATUSES:
                raise ValueError(f"job: unknown status {status!r}")
        return job


_TYPES = {"str": (str,), "int": (int,), "float": (int, float), "dict": (dict,),
          "list": (list,), "bool": (bool,), "None": (type(None),)}


def _allowed(annotation: str) -> tuple[type, ...]:
    """Python types for an annotation such as 'float | None' or 'list[str]'."""
    allowed: list[type] = []
    for kind in annotation.split("|"):
        allowed += _TYPES[kind.strip().split("[")[0]]
    return tuple(allowed)


def _checked(cls, data, where: str, skip: tuple[str, ...] = ()) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"{where}: not an object")
    known = {f.name: f for f in fields(cls) if f.name not in skip}
    unknown = set(data) - set(known) - set(skip)
    if unknown:
        raise ValueError(f"{where}: unknown entries {sorted(unknown)}")
    out = {}
    for name, spec in known.items():
        if name not in data:
            if spec.default is MISSING and spec.default_factory is MISSING:
                raise ValueError(f"{where}: missing {name!r}")
            continue
        value, allowed = data[name], _allowed(str(spec.type))
        if not isinstance(value, allowed) or (isinstance(value, bool) and bool not in allowed):
            raise ValueError(f"{where}: {name!r} has the wrong type ({type(value).__name__})")
        out[name] = value
    return out
