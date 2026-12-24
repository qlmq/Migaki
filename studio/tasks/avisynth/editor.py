"""The AviSynth task's settings: AvsBatch's job panel for one stand-in job.

AvsBatch's ``JobPanel`` (gui/job_panel.py) edits AvsBatch ``Job`` objects; this
widget gives it one, made from the task's values, and sends the values back
after each edit. The app shows the inputs and the output itself (the copy has no
Input list, output folder / name / path, profiles or encode presets; its Chapters
check box stays). The shared settings (templates,
plugin folders, the editors' colors) are in Preferences (settings.py): the template's
Edit button opens it there; Preview opens AvsBatch's preview of the task's input (the job's
files when the task is the first one; after the DGIndex task, its project,
which the app makes first when it is not there: ``set_input_maker``).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QVBoxLayout, QWidget

from studio.taskkit.base import TaskEditor

from .core.job import DONE, WAITING
from .core.settings import Settings
from .gui.job_panel import JobPanel
from .i18n import tr
from .main import WORK_NAME, job_values, make_job

# AvsBatch's jobs always have an input: this stands in while the task's is not known.
NO_INPUT = "(the task's input)"


class AvisynthEditor(TaskEditor):
    # AvsBatch's panel takes the height given: its fields scroll above the script,
    # which takes the rest (the splitter between them moves).
    fills_height = True

    def __init__(self, task_type, parent: QWidget | None = None):
        super().__init__(parent)
        self.task_type = task_type
        self.read_only = False
        self.job_id = ""
        self.inputs: list[str] = []
        self.make_input = None   # runs the tasks before this one (the app's; None: cannot)
        self.job = make_job(task_type.default_values(), [])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.panel = panel = JobPanel(self)
        panel.edited.connect(self._edited)
        panel.edit_templates.connect(
            lambda name: self.settings_requested.emit("templates", name))
        panel.preview.connect(self._preview)
        panel.template_remembered.connect(self._remember_template)
        panel.template_chosen.connect(self._show)
        # The fields' part is never taller than the fields: a smaller script gives the
        # room to nothing else, instead of a gap below the fields.
        panel.body.installEventFilter(self)
        layout.addWidget(panel, 1)
        self._fit_fields()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.panel.body and event.type() in (QEvent.Type.LayoutRequest,
                                                          QEvent.Type.Resize):
            self._fit_fields()
        return False

    def _fit_fields(self) -> None:
        scroll = self.panel.scroll
        height = self.panel.body.sizeHint().height() + 2 * scroll.frameWidth()
        bar = scroll.horizontalScrollBar()
        if bar.isVisible():
            height += bar.sizeHint().height()
        if scroll.maximumHeight() != height:
            scroll.setMaximumHeight(height)

    # -- TaskEditor ---------------------------------------------------------------
    def set_job(self, job_id: str, inputs: list[str]) -> None:
        self.job_id = job_id
        self.inputs = [str(p) for p in inputs]

    def set_input_maker(self, make) -> None:
        self.make_input = make
        self._show_preview_button()

    def set_values(self, values: dict) -> None:
        if job_values(self.job) == {**job_values(self.job), **values} \
                and self.job.inputs == (self.inputs or [NO_INPUT]) and self.panel.job is not None:
            return   # unchanged (e.g. a refresh while typing in the script)
        # The preview's work folder is the one the task runs in: <job folder>\avisynth.
        job_id = str(Path(self.job_id) / WORK_NAME) if self.job_id else WORK_NAME
        self.job = make_job({**job_values(self.job), **values}, self.inputs or [NO_INPUT], job_id)
        self._show()

    def set_read_only(self, read_only: bool) -> None:
        self.read_only = read_only
        self._show()

    # -- the panel ------------------------------------------------------------------
    def _show(self) -> None:
        # Read-only: shown as AvsBatch shows a finished job (values selectable, preview allowed).
        self.job.status = DONE if self.read_only else WAITING
        self.panel.set_job(self.job, not self.read_only)
        self._show_preview_button()

    def _show_preview_button(self) -> None:
        ready = bool(self.inputs) and all(Path(p).is_file() for p in self.inputs)
        self.panel.preview_button.setEnabled(ready or self.make_input is not None)
        self.panel.preview_button.setToolTip(
            tr("Preview the task's input") if ready else
            tr("Preview: runs the tasks before this one first (their output is kept for the job)")
            if self.make_input is not None else
            tr("Preview needs the task's input: the job's files, or the previous task's output "
               "once it is written"))

    def _edited(self) -> None:
        if not self.read_only:
            self.edited.emit(job_values(self.job))

    def _remember_template(self, template: str) -> None:
        """New tasks start with the template chosen last (as in AvsBatch)."""
        settings = Settings.load()
        settings.default_template = template
        settings.save()

    def _preview(self) -> None:
        if self.make_input is not None:
            # The tasks before (e.g. DGIndex) run, or are reused when still valid.
            inputs = self.make_input()
            if not inputs:
                return
            self.inputs = list(inputs)
            self.job.inputs = list(inputs)
        if not self.inputs:
            return
        from .gui.preview import PreviewDialog

        before = job_values(self.job)
        dialog = PreviewDialog(self.job, self)
        dialog.exec()
        dialog.deleteLater()
        if job_values(self.job) != before:
            self._edited()
        self._show()

