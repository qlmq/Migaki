"""Whether a job can start: what keeps it from starting (``job_problems``), shown in
the job's panel and in the job list (``JobChecks``) and checked again by the runner before
each job. And whether a done job's settings were changed after it ran
(``changed_since_run``). And whether enough virtual memory is free for it
(``memory_shortage``: a warning, it does not keep the job from starting).
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from studio import memory, tools
from studio.branding import APP_NAME
from studio.jobs.job import DONE, Job
from studio.jobs.plan import plan_tasks, saved_states
from studio.jobs.saving import CHANGED, FOLDER, OTHER_INPUTS, UNKNOWN, key, saving_of
from studio.taskkit.registry import REGISTRY


BAD_NAME_CHARACTERS = '\\/:*?"<>|'   # not allowed in a Windows file name
BAD_PATH_CHARACTERS = '*?"<>|'        # nor in a folder's path (after its drive)


def _without_drive(path: str) -> str:
    return path[2:] if path[1:2] == ":" else path


def _same(text: str) -> str:
    return text


def previous_writer(job: Job, index: int):
    """The task type whose output task ``index`` reads (None: the job's files)."""
    for before in range(index - 1, -1, -1):
        task_type = REGISTRY.get(job.tasks[before].type)
        if task_type is not None and task_type.writes_output and not job.tasks[before].off:
            return task_type
    return None


def job_problems(job: Job, tr: Callable[[str], str] = _same, upto: int | None = None,
                 inputs: bool = True) -> list[str]:
    """What keeps the job from starting ([] = none). ``tr`` translates the app's
    texts (the task types' are translated already); ``upto``: only the tasks before
    that one; ``inputs`` False: not whether the input files are there."""
    if not job.tasks:
        return [tr("The job has no tasks")]
    if all(task.off for task in job.tasks):
        return [tr("All tasks of the job are off")]
    found = []
    if inputs:
        for path in job.inputs:
            if not os.path.isfile(path):
                found.append(tr("Input not found: {path}").format(path=path))
    tasks = job.tasks if upto is None else job.tasks[:upto]
    saved = tools.configured()
    suffix = Path(job.inputs[0]).suffix if job.inputs else ""   # (of what the task reads)
    for index, task in enumerate(tasks):
        if task.off:
            continue
        task_type = REGISTRY.get(task.type)
        if task_type is None:
            suffix = ""     # (unknown from here on)
            found.append(tr("Task {number}: the task type {type} is not available").format(
                number=index + 1, type=task.type))
            continue
        head = tr("Task {number} ({name}): ").format(
            number=index + 1, name=task_type.display_name(task.values))
        previous = previous_writer(job, index)
        messages = list(task_type.problems(task.values))
        if previous is not None and previous.read_by and task_type.id not in previous.read_by:
            readers = [REGISTRY.get(i) for i in previous.read_by]
            messages.append(tr("it cannot read the output of {previous} (only {readers} can)")
                            .format(previous=previous.tr(previous.label), readers=", ".join(
                                t.tr(t.label) for t in readers if t is not None)))
        else:
            messages += task_type.input_problems(task.values, previous, list(job.inputs),
                                                 suffix if previous is not None else "")
        for tool in task_type.tools():
            path, where, _ = tools.found(tool.name, tool, saved)
            if path is None and not tool.optional:
                messages.append((tr("{tool} is not where its path says: {path} (Preferences > "
                                    "Tools)") if where == tools.MISSING else
                                 tr("{tool} is not found: install it or set its path in "
                                    "Preferences > Tools") if tool.installer is not None else
                                 tr("{tool} is not found: set its path in Preferences > Tools"))
                                .format(tool=tool.name, path=saved.get(tool.name, "")))
        if task_type.writes_output:
            suffix = task_type.output_extension(task.values, suffix)
        if messages:
            found.append(head + "; ".join(messages))
    found += saving_problems(job, tr, upto)
    ending = last_writer(job) if upto is None else None
    if ending is not None and ending[1].intermediate:
        task_type = ending[1]
        readers = [REGISTRY.get(i) for i in task_type.read_by]
        names = ", ".join(t.tr(t.label) for t in readers if t is not None)
        found.append((tr("{task} makes a file only the task after it can use: add {readers} "
                         "after it") if names else
                      tr("{task} makes a file only the task after it can use: add a task that "
                         "reads it (e.g. an encode)")).format(
            task=task_type.tr(task_type.label), readers=names))
    return found


def changed_since_run(job: Job) -> bool:
    """Whether a done job's settings are no longer those it ran with, as far as a run
    depends on them (not a preset's name, nor a task that is and was off; a template edited
    since is not the job's change)."""
    if job.status != DONE or not job.ran:
        return False
    now, ran = job.settings(), job.ran
    if now == ran:
        return False
    tasks, tasks_then = ([task for task in settings["tasks"] if not task["off"]]
                         for settings in (now, ran))
    if any(now[name] != ran.get(name) for name in now if name != "tasks") \
            or len(tasks) != len(tasks_then):
        return True
    for task, before in zip(tasks, tasks_then):
        if task["type"] != before["type"] or task["saving"] != before["saving"]:
            return True
        if task["values"] == before["values"]:
            continue
        task_type = REGISTRY.get(task["type"])
        if task_type is None \
                or task_type.fingerprint(task["values"]) != task_type.fingerprint(before["values"]):
            return True
    return False


class JobChecks(QObject):
    """Looks for what keeps jobs from starting on a thread of its own, for the job list:
    the files and folders asked for may be on a drive that answers slowly."""

    found = Signal(str, str)        # job id, the first problem (translated; "" = none)

    def __init__(self, tr: Callable[[str], str], parent: QObject | None = None):
        super().__init__(parent)
        self.tr_text = tr
        self._lock = threading.Lock()
        self._waiting: dict[str, Job] = {}      # copies: the jobs may be edited meanwhile
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._thread is not None

    def ask(self, jobs: list[Job]) -> None:
        """Check ``jobs`` as they are now (one still to be checked: only as it is now)."""
        copies = {job.id: job.snapshot() for job in jobs}
        with self._lock:
            self._waiting.update(copies)
            if self._thread is not None or not self._waiting:
                return
            self._thread = threading.Thread(target=self._work, name="checks", daemon=True)
            self._thread.start()

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._waiting:
                    self._thread = None
                    return
                job = self._waiting.pop(next(iter(self._waiting)))
            try:
                problems = job_problems(job, self.tr_text)
            except Exception:       # (a task type's bug: the runner reports it with the job)
                problems = []
            try:
                self.found.emit(job.id, problems[0] if problems else "")
            except RuntimeError:    # the window is gone (the app ends)
                return


def last_writer(job: Job):
    """(index, task type) of the job's last task that writes a file (and is not off), or
    None."""
    for index in range(len(job.tasks) - 1, -1, -1):
        task_type = REGISTRY.get(job.tasks[index].type)
        if task_type is not None and task_type.writes_output and not job.tasks[index].off:
            return index, task_type
    return None


def memory_shortage(jobs: list[Job]) -> tuple[str, float, memory.State] | None:
    """The task of these jobs that needs the most virtual memory, how much (GB, about) and
    what is free, if that is less (None: enough, or not known)."""
    needs = [(task_type.memory_needed(task.values), task_type, task)
             for job in jobs for task in job.tasks
             if not task.off and (task_type := REGISTRY.get(task.type)) is not None]
    needed, task_type, task = max(needs, key=lambda item: item[0], default=(0, None, None))
    short = memory.shortage(needed)
    return (task_type.display_name(task.values), needed, short) if short is not None else None


def saving_problems(job: Job, tr: Callable[[str], str] = _same,
                    upto: int | None = None) -> list[str]:
    """What keeps the tasks' saved outputs from being written: a name or folder that
    cannot be used, a saved file that names a file not saved, two outputs at one path, a
    file there that the app may not replace (``saving.BLOCKED``)."""
    count = len(job.tasks) if upto is None else upto
    types = [REGISTRY.get(task.type) for task in job.tasks]
    writes = [t is not None and t.writes_output and not task.off
              for t, task in zip(types, job.tasks)]
    if any(t is None and not task.off for t, task in zip(types, job.tasks)):
        return []                       # (reported with the task)
    found = []

    def head(index: int) -> str:
        return tr("Task {number} ({name}): ").format(
            number=index + 1, name=types[index].display_name(job.tasks[index].values))

    for index in range(count):
        saving, task_type = saving_of(job.tasks[index]), types[index]
        if not writes[index]:
            continue
        if any(c in BAD_NAME_CHARACTERS for c in saving.name):
            found.append(head(index) + tr("the file name cannot contain any of {characters}")
                         .format(characters=" ".join(BAD_NAME_CHARACTERS)))
        if saving.place == FOLDER and not saving.folder.strip():
            found.append(head(index) + tr("choose the folder to save its output in"))
        elif saving.place == FOLDER and (
                any(c in BAD_PATH_CHARACTERS for c in _without_drive(saving.folder))
                or not Path(saving.folder).is_absolute()):
            found.append(head(index) + tr("the folder to save in must be a full path without "
                                          "any of {characters}").format(
                characters=" ".join(BAD_PATH_CHARACTERS)))
        # A file that names the files of the task before it (AviSynth's script: the
        # DGIndex project and audio) is of no use once those are removed.
        if saving.saved and task_type.intermediate \
                and task_type.names_work_folder(job.tasks[index].values):
            found.append(head(index) + tr("its file names the job's working folder, which is "
                                          "removed when the job is done: do not save it "
                                          "(Output page)"))
        elif saving.saved and task_type.intermediate:
            before = next((i for i in range(index - 1, -1, -1) if writes[i]), None)
            if before is not None:
                kept = saving_of(job.tasks[before])
                name = types[before].tr(types[before].label)
                if not kept.saved:
                    found.append(head(index) + tr("its file names the files of {task}: save "
                                                  "{task}'s output too").format(task=name))
                elif saving.keep and not kept.keep:
                    found.append(head(index) + tr("its file names the files of {task}: keep "
                                                  "{task}'s output too").format(task=name))
    if found:
        return found
    try:
        plans = plan_tasks(job)
    except KeyError:
        return found
    # Two outputs at one path (or an output at an input's).
    where: dict[str, int] = {key(p): -1 for p in job.inputs}
    for plan in plans[:count]:
        if not plan.writes or not (plan.saving is not None or plan.final):
            continue
        other = where.get(key(plan.output))
        if other is not None:
            found.append(head(plan.index) + (
                tr("its output would be the input file {path}") if other < 0 else
                tr("its output would be the same file as task {number}'s: {path}")).format(
                path=plan.output, number=other + 1))
        where.setdefault(key(plan.output), plan.index)
    if found:
        return found
    messages = {
        UNKNOWN: tr("{path} is there and {app} did not make it: move or rename it, choose "
                    "another name or folder, or let the task use the file as it is (Output page)"),
        CHANGED: tr("{path} was changed after {app} made it: move or rename it, choose another "
                    "name or folder, or let the task use the file as it is (Output page)"),
        OTHER_INPUTS: tr("{path} was made from other input files: choose another name or "
                         "folder (Output page), or remove it"),
    }
    for index, state in saved_states(job, plans=plans, count=count).items():
        if state in messages:
            found.append(head(index) + messages[state].format(
                path=plans[index].output, app=APP_NAME))
    return found
