"""The input of a task for its preview: runs the tasks before it (all of them
``can_preview``, e.g. DGIndex) in the job's working folder, with a progress
dialog that can cancel. The job keeps their outputs and reuses them when it
runs (``runner.run_tasks_before``)."""

from __future__ import annotations

import threading
import traceback

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QMessageBox, QProgressDialog, QWidget

from studio.jobs.job import RUNNING, Job
from studio.jobs.runner import PREPARING, run_tasks_before
from studio.shell.i18n import tr
from studio.taskkit.base import Canceled, TaskError
from studio.taskkit.registry import REGISTRY


def can_make(job: Job, index: int) -> bool:
    """Whether task ``index``'s input can be made for a preview: every task before it
    (not off) may run for one, it is not off itself, and the job is not running."""
    if index <= 0 or job.status == RUNNING or index >= len(job.tasks) or job.tasks[index].off:
        return False
    types = [REGISTRY.get(task.type) for task in job.tasks[:index] if not task.off]
    return bool(types) and all(t is not None and t.can_preview for t in types)


def make_input(parent: QWidget, job: Job, index: int, changed) -> list[str] | None:
    """Run the tasks before task ``index`` and return its input (None: failed or
    canceled, after saying why). ``changed()`` is called when the job's tasks may
    have changed (their statuses and outputs)."""
    if job.status == RUNNING or job.id in PREPARING:
        return None
    PREPARING.add(job.id)   # the queue leaves the job alone meanwhile
    canceled = threading.Event()
    result: dict = {}

    def work() -> None:
        try:
            result["inputs"] = run_tasks_before(job, index, canceled)
        except Canceled:
            result["canceled"] = True
        except TaskError as error:
            result["error"] = str(error)
        except Exception:   # a task type's own bug: show it, keep the app running
            result["error"] = traceback.format_exc()

    names = ", ".join(REGISTRY.get(t.type).tr(REGISTRY.get(t.type).label)
                      for t in job.tasks[:index] if not t.off)
    dialog = QProgressDialog(tr("Running {tasks} for the preview...").format(tasks=names),
                             tr("Cancel"), 0, 0, parent)
    dialog.setWindowTitle(tr("Preview"))
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setMinimumDuration(400)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)
    dialog.canceled.connect(canceled.set)
    thread = threading.Thread(target=work, name="preview-input", daemon=True)
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(100)

    def poll() -> None:
        task = job.tasks[job.current_task] if job.current_task is not None \
            and job.current_task < len(job.tasks) else None
        if task is not None and task.frames_total:
            dialog.setRange(0, 1000)
            dialog.setValue(min(1000, int(1000 * task.frames_done / task.frames_total)))
        if job.log:
            dialog.setLabelText(tr("Running {tasks} for the preview...").format(tasks=names)
                                + "\n" + job.log[-1][:120])
        if not thread.is_alive():
            loop.quit()

    timer.timeout.connect(poll)
    try:
        thread.start()
        timer.start()
        loop.exec()
    finally:
        timer.stop()
        thread.join()
        dialog.close()
        dialog.deleteLater()
        PREPARING.discard(job.id)
        changed()
    if "error" in result:
        QMessageBox.warning(parent, tr("Preview"), tr(
            "The tasks before this one failed, so there is no input to preview:\n{error}")
            .format(error=result["error"]))
        return None
    return result.get("inputs")
