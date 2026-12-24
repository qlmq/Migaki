"""Test task type: waits, reporting progress, and copies its input to its output.

For checking the queue without real tools: put this folder's parent in
STUDIO_TASK_PATH (tools/check_jobs.py uses copies in a test folder). Settings: how long
to wait, how many frames to report, the frame to fail at (0 = never) and
whether to ignore a cancel (to test a task that does not stop).
"""

from __future__ import annotations

import shutil
import time

from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QSpinBox

from studio.taskkit.base import TaskEditor, TaskError, TaskType

from . import helper


class _Editor(TaskEditor):
    def __init__(self, task_type, parent):
        super().__init__(parent)
        tr = task_type.tr
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.seconds = QSpinBox(self, minimum=0, maximum=3600)
        self.frames = QSpinBox(self, minimum=1, maximum=100000)
        self.fail_at = QSpinBox(self, minimum=0, maximum=100000)
        self.ignore_cancel = QCheckBox(tr("Ignore a cancel"), self)
        form.addRow(QLabel(tr("Seconds"), self), self.seconds)
        form.addRow(QLabel(tr("Frames"), self), self.frames)
        form.addRow(QLabel(tr("Fail at frame (0 = never)"), self), self.fail_at)
        form.addRow(self.ignore_cancel)
        for box in (self.seconds, self.frames, self.fail_at):
            box.valueChanged.connect(self._changed)
        self.ignore_cancel.toggled.connect(self._changed)
        self._quiet = False

    def set_values(self, values: dict) -> None:
        self._quiet = True
        self.seconds.setValue(int(values.get("seconds", 3)))
        self.frames.setValue(int(values.get("frames", 30)))
        self.fail_at.setValue(int(values.get("fail_at", 0)))
        self.ignore_cancel.setChecked(bool(values.get("ignore_cancel", False)))
        self._quiet = False

    def _changed(self, *_args) -> None:
        if not self._quiet:
            self.edited.emit({"seconds": self.seconds.value(), "frames": self.frames.value(),
                              "fail_at": self.fail_at.value(),
                              "ignore_cancel": self.ignore_cancel.isChecked()})


class WaitTask(TaskType):
    label = "Wait (test)"
    description = "Waits and copies the input: for testing the queue"
    multiple_inputs = True

    def default_values(self) -> dict:
        return {"seconds": 3, "frames": 30, "fail_at": 0, "ignore_cancel": False}

    def problems(self, values: dict) -> list[str]:
        return [] if values.get("frames", 1) >= 1 else [self.tr("Frames must be at least 1")]

    def summary(self, values: dict) -> str:
        return self.tr("{seconds} s").format(seconds=values.get("seconds", 3))

    def create_editor(self, parent):
        return _Editor(self, parent)

    def run(self, context) -> None:
        values = context.values
        frames, fail_at = int(values["frames"]), int(values["fail_at"])
        step = float(values["seconds"]) / frames
        context.log(helper.describe(context.inputs, context.output))
        started = time.monotonic()
        for frame in range(1, frames + 1):
            if not values.get("ignore_cancel"):
                context.check_canceled()
            time.sleep(step)
            if frame == fail_at:
                raise TaskError(self.tr("Failed at frame {frame} on purpose").format(frame=frame))
            elapsed = time.monotonic() - started
            context.progress(frame, frames, frame / elapsed if elapsed else 0.0)
        with open(context.output, "wb") as out:
            for path in context.inputs:
                with open(path, "rb") as source:
                    shutil.copyfileobj(source, out)


TASK_TYPE = WaitTask
