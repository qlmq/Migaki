"""Saving and loading the queue (data/queue.json).

A queue this version cannot read completely (an unknown entry, a wrong type, an
unknown status) is set aside, not converted (``studio.data_files``).
"""

from __future__ import annotations

import json
from pathlib import Path

from studio.data_files import set_aside, write_json
from studio.jobs.checks import last_writer
from studio.jobs.job import CANCELED, RUNNING, Job, TaskEntry
from studio.jobs.saving import (
    FOLDER, NAME, NUMBER, REPLACE, Saving, edited, saving_of, upgraded,
)
from studio.paths import data_dir

QUEUE_VERSION = 1


def queue_file() -> Path:
    return data_dir() / "queue.json"


def check_saved_values(tasks: list[TaskEntry], where: str = "") -> None:
    """Saved tasks' values in the task types' (those loaded) form of today; any they can no
    longer use: ValueError (``where`` before it). Task types that are not loaded are kept
    (the runner reports them). For the queue and the workflows."""
    from studio.taskkit.registry import REGISTRY

    for task in tasks:
        task.saving = upgraded(task.saving)
        try:
            Saving.of(task.saving)
        except ValueError as error:
            raise ValueError(f"{where}{task.type}: {error}") from None
        task_type = REGISTRY.get(task.type)
        if task_type is None:
            continue
        task.values = task_type.upgrade_values(task.values)
        problems = task_type.saved_problems(task.values)
        if problems:
            more = f" (+{len(problems) - 3})" if len(problems) > 3 else ""
            raise ValueError(f"{where}{task.type}: " + "; ".join(problems[:3]) + more)


# The output's folder, name and full path, which a job had itself until 2026-12-23.
OLD_OUTPUT = ("output_dir", "output_name", "output_path")


def _take_old_output(data) -> dict[str, str]:
    """The OLD_OUTPUT entries of a saved job (or of what it ran with), taken out of it."""
    if not isinstance(data, dict):
        return {}
    found = {key: data.pop(key) for key in OLD_OUTPUT if key in data}
    if not all(isinstance(value, str) for value in found.values()):
        raise ValueError("job: the output's folder, name and path must be text")
    return found


def _set_old_output(job: Job, old: dict[str, str]) -> None:
    """Set them on the task that writes the job's output, which has them today (they counted
    only when it did not save its file itself)."""
    folder, name, path = (old.get(key, "") for key in OLD_OUTPUT)
    writer = last_writer(job)
    if writer is None or not (folder or name or path):
        return
    task = job.tasks[writer[0]]
    saving = saving_of(task)
    if saving.saved:
        return
    way = NUMBER
    if path:
        folder, name, way = str(Path(path).parent), Path(path).stem, REPLACE
    changes = {"place": FOLDER, "folder": folder, "existing": way} if folder else {}
    task.saving = edited(saving, True, name=(name or NAME).replace(NAME, saving.name),
                         **changes).to_dict()


def _upgraded_run(ran: dict) -> dict:
    """The settings a done job ran with, in today's form as its own are (or it would look
    changed); {} = not known, when they cannot be read."""
    if not ran:
        return {}
    try:
        old = _take_old_output(ran)
        run = Job(inputs=ran["inputs"],
                  tasks=[TaskEntry(type=t["type"], values=t["values"], saving=t["saving"],
                                   off=t.get("off", False)) for t in ran["tasks"]])
        check_saved_values(run.tasks)
        _set_old_output(run, old)
        return run.settings()
    except (AttributeError, KeyError, TypeError, ValueError):
        return {}


def load_queue() -> list[Job]:
    path = queue_file()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("version") != QUEUE_VERSION:
            raise ValueError(f"not a version {QUEUE_VERSION} queue file")
        if set(data) - {"version", "jobs"} or not isinstance(data.get("jobs"), list):
            raise ValueError("unexpected entries")
        jobs = []
        for item in data["jobs"]:
            old = _take_old_output(item)
            job = Job.from_dict(item)
            check_saved_values(job.tasks)
            _set_old_output(job, old)
            job.ran = _upgraded_run(job.ran)
            jobs.append(job)
    except (OSError, ValueError) as error:
        set_aside(path, str(error))
        return []
    for job in jobs:
        # Running when the app stopped (closed by force, crashed).
        if job.status == RUNNING:
            job.status = CANCELED
            job.error = "Interrupted: the app stopped while the job was running"
            for task in job.tasks:
                if task.status == RUNNING:
                    task.status = CANCELED
    return jobs


def save_queue(jobs: list[Job]) -> None:
    write_json(queue_file(), {"version": QUEUE_VERSION, "jobs": [job.to_dict() for job in jobs]})
