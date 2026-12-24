"""The saved workflows in categories: the lists that show them (the toolbar's, the job
panel's) and their Organize dialog (``grouped_choice.ArrangeDialog``: categories, order,
rename, delete; saving is in the job panel)."""

from __future__ import annotations

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMessageBox, QWidget

from studio.arrangement import Arrangement
from studio.grouped_choice import Organizer, arranged_items
from studio.jobs.model import task_name
from studio.jobs.saving import saving_of
from studio.jobs.workflows import WorkflowStore
from studio.paths import data_dir
from studio.shell.i18n import tr


def workflow_arrangement() -> Arrangement:
    return Arrangement(data_dir() / "workflow_groups.json")


def workflow_items(workflows: WorkflowStore, top=()) -> list:
    """``fill_choices`` items: ``top``, then the workflows in their categories."""
    return arranged_items(workflow_arrangement(),
                          {name: (name, name, False) for name in workflows.names()}, top)


def workflow_organizer(workflows: WorkflowStore) -> Organizer:
    def entries():
        return [(name, name + ("  " + tr("(for new jobs)") if name == workflows.default else ""),
                 QIcon()) for name in workflows.names()]

    def rename(old: str, new: str) -> str:
        if workflows.find(new):
            return tr("A workflow named {name} exists already.").format(name=new)
        workflows.rename(old, new)
        return ""

    def delete(parent: QWidget, name: str) -> bool:
        if QMessageBox.question(parent, tr("Delete"), tr(
                "Delete the workflow {name}? (Jobs keep their tasks.)").format(name=name)) \
                != QMessageBox.StandardButton.Yes:
            return False
        workflows.delete(name)
        return True

    def describe(name: str) -> str:
        workflow = workflows.find(name)
        if workflow is None:
            return ""
        lines = [f"{index}. {task_name(task)}" + (f" — {tr('saved')}" if saving_of(task).saved
                                                   else "")
                 + (f" — {tr('off')}" if task.off else "")
                 for index, task in enumerate(workflow.tasks, 1)]
        return "\n".join(lines) or tr("(no tasks)")

    return Organizer(workflow_arrangement(), tr("Workflows"), entries, rename, delete, describe)
