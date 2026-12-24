"""Workflows: named lists of tasks (with their settings) that new jobs start with.

A workflow is AvsBatch's profile widened to the whole job: e.g. "DVD to 4K" =
an AviSynth task (QTGMC + FFV1) and a super-resolution task (4K Balanced +
AV1 NVENC). Files added or dropped become jobs with the chosen workflow's
tasks (``new_job_tasks``); with none chosen they get the tasks of the last job
in the list, as before. Saved in ``data/workflows.json``; a file this version
cannot read is set aside and reported (``data_files.set_aside``), like the queue.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from studio.data_files import set_aside, write_json
from studio.jobs.job import TaskEntry
from studio.jobs.saving import NAME
from studio.jobs.store import check_saved_values
from studio.paths import data_dir

WORKFLOWS_VERSION = 1


def workflows_file() -> Path:
    return data_dir() / "workflows.json"


@dataclass
class Workflow:
    name: str
    tasks: list[TaskEntry] = field(default_factory=list)   # settings only (never run)

    def to_dict(self) -> dict:
        tasks = []
        for task in self.tasks:
            item = {"type": task.type, "values": task.values}
            if task.saving:
                item["saving"] = task.saving
            if task.off:
                item["off"] = True
            tasks.append(item)
        return {"name": self.name, "tasks": tasks}


def _task(data, where: str) -> TaskEntry:
    if not isinstance(data, dict) or set(data) - {"type", "values", "saving", "off"}:
        raise ValueError(f"{where}: unexpected entries")
    if not isinstance(data.get("type"), str) or not isinstance(data.get("values", {}), dict) \
            or not isinstance(data.get("saving", {}), dict):
        raise ValueError(f"{where}: 'type' must be text, 'values' and 'saving' objects")
    if not isinstance(data.get("off", False), bool):
        raise ValueError(f"{where}: 'off' must be true or false")
    return TaskEntry(type=data["type"], values=dict(data.get("values", {})),
                     saving=dict(data.get("saving", {})), off=data.get("off", False))


class WorkflowStore:
    """The saved workflows and the one new jobs use ('' = the last job's tasks)."""

    def __init__(self, path: Path | None = None):
        self.path = path or workflows_file()
        self.workflows: list[Workflow] = []
        self.default = ""
        self.renamed: Callable[[str, str], None] = lambda old, new: None    # told of a rename
        self._load()

    # -- file ---------------------------------------------------------------------
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or data.get("version") != WORKFLOWS_VERSION:
                raise ValueError(f"not a version {WORKFLOWS_VERSION} workflows file")
            if set(data) - {"version", "default", "workflows"} \
                    or not isinstance(data.get("workflows"), list) \
                    or not isinstance(data.get("default", ""), str):
                raise ValueError("unexpected entries")
            workflows = []
            for number, item in enumerate(data["workflows"], 1):
                if not isinstance(item, dict) or set(item) - {"name", "tasks"} \
                        or not isinstance(item.get("name"), str) or not item["name"].strip() \
                        or not isinstance(item.get("tasks"), list):
                    raise ValueError(f"workflow {number}: needs a name and a list of tasks")
                workflows.append(Workflow(item["name"], [
                    _task(t, f"{item['name']}: task {i}") for i, t in enumerate(item["tasks"], 1)]))
            names = [w.name for w in workflows]
            if len(set(names)) != len(names):
                raise ValueError("two workflows have the same name")
            for workflow in workflows:
                check_saved_values(workflow.tasks, f"{workflow.name}: ")
        except (OSError, ValueError) as error:
            set_aside(self.path, str(error))
            return
        self.workflows = workflows
        self.default = data.get("default", "") if data.get("default", "") in names else ""

    def save(self) -> None:
        write_json(self.path, {"version": WORKFLOWS_VERSION, "default": self.default,
                                     "workflows": [w.to_dict() for w in self.workflows]})

    # -- editing ------------------------------------------------------------------
    def names(self) -> list[str]:
        return [w.name for w in self.workflows]

    def find(self, name: str) -> Workflow | None:
        return next((w for w in self.workflows if w.name == name), None)

    def put(self, name: str, tasks: list[TaskEntry]) -> None:
        """Save (or replace) ``name`` with the settings of ``tasks`` (and their saving)."""
        copies = [t.copy_settings() for t in tasks]
        existing = self.find(name)
        if existing:
            existing.tasks = copies
        else:
            self.workflows.append(Workflow(name, copies))
        self.save()

    def rename(self, old: str, new: str) -> None:
        workflow = self.find(old)
        if workflow is None or (new != old and self.find(new)):
            raise ValueError(new)
        workflow.name = new
        if self.default == old:
            self.default = new
        self.save()
        self.renamed(old, new)

    def delete(self, name: str) -> None:
        self.workflows = [w for w in self.workflows if w.name != name]
        if self.default == name:
            self.default = ""
        self.save()

    def set_default(self, name: str) -> None:
        self.default = name if self.find(name) else ""
        self.save()


def new_job_tasks(tasks: list[TaskEntry], inputs: list[str],
                  from_job: bool = False) -> list[TaskEntry]:
    """Copies of ``tasks`` for a new job with these inputs (a task may read settings
    from the input files' names, e.g. AviSynth's {crop@...} tag, also when another
    task such as DGIndex comes first). ``from_job``: they are another job's, not a
    workflow's: a file name without {name} in it is that job's own, not taken."""
    from studio.taskkit.registry import REGISTRY

    copies = [task.copy_settings() for task in tasks]
    for copy in copies:
        if from_job and NAME not in copy.saving.get("name", NAME):
            copy.saving = {k: v for k, v in copy.saving.items() if k != "name"}
        task_type = REGISTRY.get(copy.type)
        if task_type is not None:
            copy.values = task_type.new_job_values(dict(copy.values), list(inputs))
    return copies
