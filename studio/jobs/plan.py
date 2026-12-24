"""Where a job's files go: its output, its tasks' intermediate files (in its working folder,
or saved where a task's ``saving`` says), its working folder; and which of its tasks a run
runs (``decide``): those whose files are still valid, and those before them, do not.

A task that is off (``TaskEntry.off``) keeps its place and number (so the other tasks'
files in the working folder keep their names), and all else is as if it were not there."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from studio.jobs.job import DONE, LOG_LIMIT, Job
from studio.jobs.saving import (
    ANY, FOLDER, INPUT_FOLDER, NEW, NUMBER, NUMBERED, OUTPUT_FOLDER, REDO, REPLACE, REPLACED,
    REUSE, SAME, UNNEEDED, Saving, content_of, file_name, key, saving_of, state_of, way_of,
)
from studio.paths import default_work_root
from studio.taskkit.registry import REGISTRY

LOG_NAME = "log.txt"        # a job's log, in its working folder


def work_dir(job: Job, root: Path | None = None) -> Path:
    return (root or default_work_root()) / job.id


def is_job_id(name: str) -> bool:
    return len(name) == 12 and all(c in "0123456789abcdef" for c in name)


def remove_work_dir(folder: Path) -> bool:
    """Delete a job's working folder (True if it is gone). Only a folder named
    like a job id, so a mistake never deletes anything else."""
    if not is_job_id(folder.name):
        return False
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def folder_size(folder: Path) -> int:
    total = 0
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            pass
    return total


def format_size(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def intermediate_size(job: Job, root: Path | None = None) -> int:
    """The bytes of the files the job's tasks made in its working folder (not its log)."""
    folder = work_dir(job, root)
    try:
        log = (folder / LOG_NAME).stat().st_size
    except OSError:
        log = 0
    return max(0, folder_size(folder) - log)


def saved_log(job: Job, root: Path | None = None) -> list[str]:
    """The end of the log in the job's working folder ([] when there is none)."""
    try:
        text = (work_dir(job, root) / LOG_NAME).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-LOG_LIMIT:]


def unused_work_dirs(job_ids: set[str], root: Path | None = None) -> list[tuple[Path, int]]:
    """Working folders (with their sizes) of jobs that are not in ``job_ids``: left by
    a job removed while the app was not running it, or by a crash."""
    root = root or default_work_root()
    try:
        folders = [p for p in root.iterdir() if p.is_dir() and is_job_id(p.name)
                   and p.name not in job_ids]
    except OSError:
        return []
    return [(folder, folder_size(folder)) for folder in sorted(folders)]


@dataclass
class TaskPlan:
    index: int
    extension: str
    output: Path            # where the task's output goes (the job's output for the final)
    fingerprint: str        # of everything the output depends on, this task's settings included
    writes: bool = True     # False: the task writes no file (the next reads its input)
    final: bool = False     # writes the job's output (the last task that writes a file)
    saving: Saving | None = None    # saved where this says, to be used again (None: not so)
    way: str = ""           # the final task's: what is done with a file there (``way_of``)
    off: bool = False       # the task does not run (the rest here says nothing)


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


def partial_path(path: Path) -> Path:
    """The temporary name a task writes to: '.<name>.partial<ext>' in the same folder."""
    return path.with_name(f".{path.stem}.partial{path.suffix}")


def _input_fingerprint(inputs: list[str]) -> str:
    digest = hashlib.sha1()
    for name in inputs:
        digest.update(os.path.normcase(os.path.abspath(name)).encode("utf-8"))
        try:
            stat = os.stat(name)
            digest.update(f"|{stat.st_size}|{stat.st_mtime_ns}".encode())
        except OSError:
            digest.update(b"|missing")
    return digest.hexdigest()


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text)[:40] or "task"


_TAG = re.compile(r"\{([^{}]*)\}")
_VOB_PART = re.compile(r"^(VTS_\d\d)_([1-9])$", re.IGNORECASE)


def clean_stem(stem: str) -> str:
    """A name without its {tags} (AvsBatch's {crop@...} and {trim@...})."""
    text = _TAG.sub("", stem)
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" .")
    return text or "output"


def default_stem(inputs: list[str]) -> str:
    """The output's name when none is set (AvsBatch's rule): the input's name
    without tags. Several inputs: VOB parts of one title (VTS_01_1.VOB + ...) give
    VTS_01; other files from one folder give the folder's name (a VIDEO_TS folder:
    the folder above it); else the first input's name."""
    paths = [Path(p) for p in inputs]
    if len(paths) > 1:
        titles = {m.group(1).upper() if (m := _VOB_PART.match(p.stem)) else None for p in paths}
        if len(titles) == 1 and None not in titles:
            return _VOB_PART.match(paths[0].stem).group(1)
        folders = {p.parent for p in paths}
        if len(folders) == 1:
            folder = folders.pop()
            if folder.name.upper() == "VIDEO_TS" and folder.parent.name:
                folder = folder.parent
            if folder.name:
                return clean_stem(folder.name)
    return clean_stem(paths[0].stem)


def output_path(job: Job, saving: Saving, name: str, extension: str) -> Path:
    """The job's output (before a number that keeps it apart from a file there):
    ``saving`` is the final task's, ``name`` the one the tasks give it (``task_names``)."""
    folder = Path(saving.folder) if saving.place == FOLDER else \
        Path(job.inputs[0]).parent if job.inputs else Path(".")
    path = folder / (name + extension)
    if way_of(saving, True) == NUMBER and any(_same(path, Path(p)) for p in job.inputs):
        path = folder / (name + "-out" + extension)     # (never over an input)
    return path


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def free_path(path: Path) -> Path:
    """``path``, or 'name (2).ext' and so on if a file is there already."""
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def _task_types(job: Job) -> tuple[list, int]:
    """The job's task types and the index of the final task (the last one that
    writes a file; not one that is off). Raises KeyError for an unknown task type (of a
    task that is off: None in the list)."""
    types = []
    for task in job.tasks:
        task_type = REGISTRY.get(task.type)
        if task_type is None and not task.off:
            raise KeyError(task.type)
        types.append(task_type)
    on = [i for i, task in enumerate(job.tasks) if not task.off]
    writers = [i for i in on if types[i].writes_output]
    return types, (writers or on or [len(types) - 1])[-1]


def _extensions(job: Job, types: list):
    """(index, task, task type, its output's extension) for each task: a task's extension
    follows what it reads (the job's first file, else the last file written before it)."""
    suffix = Path(job.inputs[0]).suffix if job.inputs else ""
    for index, (task, task_type) in enumerate(zip(job.tasks, types)):
        if task.off:
            yield index, task, task_type, ""
            continue
        extension = task_type.output_extension(task.values, suffix)
        yield index, task, task_type, extension
        if task_type.writes_output:
            suffix = extension


def task_names(job: Job, items) -> dict[int, str]:
    """Each task's file name (no extension): the input's name, then what each task that
    writes a file makes of the name before it (its "{name}_a", then "{name}_b": name_a_b),
    saved or not."""
    name, found = default_stem(job.inputs) if job.inputs else "", {}
    for index, task, task_type, extension in items:
        if not task.off and task_type.writes_output:
            name = file_name(saving_of(task).name, name, extension)
        found[index] = name
    return found


def _layout(job: Job, types: list, final: int, root: Path | None):
    """(index, task, task type, extension, output, saving or None) of each task; no file is
    read. The final task writes the job's output (``output_path``; its saving only when a
    file there may be used). A saved task before it: in its folder ("the job's output
    folder": the final output's), under its name (``task_names``). Nothing is renamed to
    keep two apart: a saved file at an input's or another task's path is a problem before
    the job starts (``checks.saving_problems``)."""
    folder = work_dir(job, root)
    items = list(_extensions(job, types))
    input_folder = Path(job.inputs[0]).parent if job.inputs else Path(".")
    final_output, final_saving = None, Saving()
    names = task_names(job, items)
    if items and not job.tasks[final].off:
        _, task, task_type, extension = items[final]
        if task_type.writes_output:
            final_saving = saving_of(task)
        final_output = output_path(job, final_saving, names[final], extension)
    places = {OUTPUT_FOLDER: final_output.parent if final_output is not None else input_folder,
              INPUT_FOLDER: input_folder}
    for index, task, task_type, extension in items:
        if task.off:
            yield index, task, task_type, extension, folder, None
            continue
        saving = saving_of(task) if task_type.writes_output else Saving()
        if index == final:
            yield index, task, task_type, extension, final_output, \
                final_saving if way_of(final_saving, True) in (SAME, ANY) else None
        elif index > final and final_output is not None:
            yield index, task, task_type, extension, final_output, None   # (they read it)
        elif saving.saved:
            where = Path(saving.folder) if saving.place == FOLDER else places[saving.place]
            yield index, task, task_type, extension, where / (names[index] + extension), saving
        else:
            yield index, task, task_type, extension, \
                folder / f"{index + 1:02d}-{_safe(task.type)}{extension}", None


def plan_tasks(job: Job, root: Path | None = None) -> list[TaskPlan]:
    """Each task's output and fingerprint. Raises KeyError for an unknown task type.

    The final task (the last one that writes a file) writes the job's output;
    a task that writes no file passes its input on to the next, and those after
    the final task read the job's output."""
    types, final = _task_types(job)
    plans = []
    content = _input_fingerprint(job.inputs)    # of what the next task reads
    before = None                               # the last file written before
    for index, task, task_type, extension, output, saving in _layout(job, types, final, root):
        if task.off:
            plans.append(TaskPlan(index, extension, output, "", writes=False, off=True))
            continue
        content = fingerprint = _digest(
            f"{content}|{task.type}|{task_type.fingerprint(task.values)}")
        if task_type.intermediate and before is not None:
            fingerprint = _digest(f"{fingerprint}|{key(before)}")   # (its file names that one)
        plans.append(TaskPlan(index, extension, output, fingerprint, task_type.writes_output,
                              index == final, saving,
                              way_of(saving_of(task) if task_type.writes_output else Saving(),
                                     True) if index == final else ""))
        if saving is not None:
            content = content_of(output, fingerprint, content, saving.existing)
        if task_type.writes_output:
            before = output
    return plans


# What a run does with a task (``decide``).
RUN = "run"
USE = "use"                 # its file from before is used (a task that writes none: it has run)
PASS = "pass"               # nothing reads its file: a later task's is used
OFF = "off"                 # it is off


def decide(job: Job, plans: list[TaskPlan], count: int | None = None
           ) -> tuple[list[str], dict[int, str]]:
    """What a run started now does with each of the first ``count`` tasks (all: to the
    job's output; fewer: to the file the task after them reads): (RUN, USE, PASS or OFF each,
    the states of the saved ones by index: saving.NEW, REUSE, REDO, one of BLOCKED).

    A file made with the same settings from the same inputs is used, wherever the files
    before it are; the tasks before it then need not run. A task that writes no file runs
    unless it has, and with it the tasks whose file it reads."""
    count = len(plans) if count is None else count
    final = next((p.index for p in plans if p.final), len(plans) - 1)
    types = [REGISTRY.get(task.type) for task in job.tasks]
    states: dict[int, str] = {}
    usable = []
    before = True           # the last file written before can be used
    for plan, task in zip(plans[:count], job.tasks):
        if plan.off:
            usable.append(False)
            continue
        ran = plan.index < final and task.status == DONE and task.fingerprint == plan.fingerprint
        if not plan.writes:
            usable.append(ran)
            continue
        if plan.saving is not None:
            state = state_of(plan.output, plan.fingerprint, job.inputs, plan.saving.existing)
            ok = state == REUSE
        else:
            ok = ran and _same(Path(task.output), plan.output) and plan.output.is_file()
        if ok and types[plan.index].intermediate and not before \
                and not (plan.saving is not None and plan.saving.existing == ANY):
            ok = False      # (its file names the one before, which is made again)
        if plan.saving is not None:
            states[plan.index] = REDO if state == REUSE and not ok else state
        usable.append(ok)
        before = ok
    steps = [RUN] * count
    needed = True           # the file this task makes is read
    for index in reversed(range(count)):
        if plans[index].off:
            steps[index] = OFF
        elif usable[index]:
            steps[index] = USE
            if plans[index].writes:
                needed = needed and types[index].intermediate
        elif needed or not plans[index].writes:
            needed = True
        else:
            steps[index] = PASS
    return steps, states


def saved_states(job: Job, root: Path | None = None, plans: list[TaskPlan] | None = None,
                 count: int | None = None) -> dict[int, str]:
    """What the job's tasks would do with their files if it started now, by index: a saved
    one's state (as ``decide`` gives it), UNNEEDED for one that does not run because a later
    task's file is used (saved itself or not). Raises KeyError for an unknown task type."""
    plans = plan_tasks(job, root) if plans is None else plans
    steps, states = decide(job, plans, count)
    return {index: UNNEEDED if step == PASS else states[index]
            for index, step in enumerate(steps) if step == PASS or index in states}


def output_state(plan: TaskPlan) -> tuple[Path, str]:
    """The file a run started now would write as the job's output and what it does with one
    there (``plan``: the final task's, not saved to be used again: NUMBER or REPLACE)."""
    if not plan.output.exists():
        return plan.output, NEW
    return (plan.output, REPLACED) if plan.way == REPLACE else (free_path(plan.output), NUMBERED)


def planned_output(job: Job) -> str:
    """The job's output for display ('' if it cannot be planned yet): the final task's
    output as plan_tasks gives it, without the fingerprints (no file is read; the job
    list asks for every row it draws)."""
    if job.result_path:
        return job.result_path
    if not job.tasks:
        return ""
    try:
        types, final = _task_types(job)
    except KeyError:
        return ""
    for index, _task, _type, _extension, output, _saving in _layout(job, types, final, None):
        if index == final:
            return "" if job.tasks[index].off else str(output)      # (all of them are off)
    return ""
