"""The AviSynth task's settings (AvsBatch's job panel, without what the app shows
itself: the inputs, the output and the encode presets). It edits one job: the
app edits several selected jobs itself (studio/job_panel.py)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QToolTip, QVBoxLayout, QWidget,
)

from studio import icons
from studio.shell import theme as app_theme
from studio.widgets import PresetRow, Section, ignore_wheel, page_layout

from ..core import avs
from ..core.encoder import job_template, template_text
from ..core.errors import JobError
from ..core.job import RUNNING, Job
from ..core.prep import source_files
from ..core.proc import ffprobe_json
from ..core.settings import Settings
from ..core.templates import TemplateStore
from ..i18n import tr
from .code_editor import CodeEditor
from .template_list import (
    ask_template_name, confirm_delete, save_template, template_items, template_organizer,
)
from .variable_menu import variable_button
from .widgets import GripSplitter

# English; translated where shown (main.translatable_strings lists them).
FOLD_TIP = "Double-click: only the script / back"
CROP_NAMES = ("Left", "Right", "Top", "Bottom")


class _ProbeSignals(QObject):
    done = Signal(str, int, int)


class _ProbeTask(QRunnable):
    """Reads an input's frame size with ffprobe (off the UI thread)."""

    def __init__(self, path: str, ffprobe: str, signals: _ProbeSignals):
        super().__init__()
        self.path, self.ffprobe = path, ffprobe
        self.signals = signals   # owned by the panel: it outlives the task

    def run(self):
        width = height = 0
        try:
            info = ffprobe_json(self.ffprobe, self.path, avisynth=False)
            video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
            width, height = int(video.get("width") or 0), int(video.get("height") or 0)
        except Exception:
            pass
        try:
            self.signals.done.emit(self.path, width, height)
        except RuntimeError:   # the panel was closed meanwhile
            pass


class _OffsetSpin(QSpinBox):
    """An offset with its sign shown (+2, -2, +0). One cannot enter less than `lowest`
    (a value set by the program may be less, and stays)."""

    lowest = 0

    def set_lowest(self, value: int):
        self.lowest = value

    def stepEnabled(self):
        steps = super().stepEnabled()
        if self.value() <= self.lowest:
            steps &= ~QSpinBox.StepEnabledFlag.StepDownEnabled
        return steps

    def fixup(self, text: str) -> str:
        """Text that is not acceptable when the editing ends: less than the lowest."""
        try:
            value = int(text.strip())
        except ValueError:
            return text
        return text if value == self.value() else \
            self.textFromValue(min(max(value, self.lowest), self.maximum()))

    def textFromValue(self, value: int) -> str:
        return f"{value:+d}"

    def stepBy(self, steps: int):
        super().stepBy(max(steps, self.lowest - self.value()))

    def valueFromText(self, text: str) -> int:
        try:
            return int(text.strip() or 0)
        except ValueError:
            return 0

    def validate(self, text: str, pos: int):
        from PySide6.QtGui import QValidator
        stripped = text.strip()
        if stripped in ("", "+", "-"):
            return QValidator.State.Intermediate, text, pos
        try:
            value = int(stripped)
        except ValueError:
            return QValidator.State.Invalid, text, pos
        state = QValidator.State.Acceptable if self.lowest <= value <= self.maximum() \
            else QValidator.State.Intermediate
        return state, text, pos


class CropFields(QWidget):
    """Per side: the template's default (# @crop:, fixed) + the job's offset (edited)
    = the crop used. `columns` sides per row."""

    edited = Signal(int, int)            # side (0..3 = L, R, T, B), new offset
    LIMIT = 9999                         # offsets from -LIMIT to LIMIT

    def __init__(self, columns: int = 2, parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        self.bases: list[QLabel] = []
        self.offsets: list[_OffsetSpin] = []
        self.results: list[QLabel] = []
        for i, name in enumerate(CROP_NAMES):
            row, col = divmod(i, columns)
            col *= 5
            base = QLabel()
            base.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            base.setMinimumWidth(24)
            app_theme.muted(base)
            base.setToolTip(tr("The template's default (# @crop:). Change it in the template."))
            spin = _OffsetSpin()
            spin.setRange(-self.LIMIT, self.LIMIT)
            spin.setToolTip(tr("This job's offset from the template's default (the file-name "
                               "tag {crop@l,r,t,b} sets it too)."))
            spin.valueChanged.connect(lambda value, i=i: self._changed(i, value))
            result = QLabel()
            result.setMinimumWidth(48)
            grid.addWidget(QLabel(tr(name)), row, col)
            grid.addWidget(base, row, col + 1)
            grid.addWidget(spin, row, col + 2)
            grid.addWidget(result, row, col + 3)
            grid.setColumnMinimumWidth(col + 4, 14)
            self.bases.append(base)
            self.offsets.append(spin)
            self.results.append(result)
        grid.setColumnStretch(columns * 5, 1)
        self._loading = False

    def set_values(self, bases, offsets):
        """bases / offsets: 4 values each. An offset cannot be set below -base (where
        the crop is 0)."""
        self._loading = True
        try:
            for i in range(4):
                self.bases[i].setText(str(bases[i]))
                self.offsets[i].set_lowest(-bases[i])
                self.offsets[i].setValue(offsets[i])
                self._show_result(i)
        finally:
            self._loading = False

    def _show_result(self, i: int):
        base = int(self.bases[i].text())
        offset = self.offsets[i].value()
        value = base + offset
        role = "error" if value < 0 else "warning" if value % 2 else ""
        # (no color: the label's own; Qt draws "inherit" in black)
        style = f" style='color:{app_theme.hex_color(role)}'" if role else ""
        self.results[i].setText(f"= <b{style}>{max(value, 0)}</b>")
        self.results[i].setToolTip(tr("{value} is below 0: 0 is used.").format(
            value=f"{base} {offset:+d}") if value < 0 else "")

    def _changed(self, i: int, value: int):
        self._show_result(i)
        if not self._loading:
            self.edited.emit(i, value)

    def set_read_only(self, read_only: bool):
        for spin in self.offsets:
            spin.setReadOnly(read_only)
            spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons if read_only
                                  else QSpinBox.ButtonSymbols.UpDownArrows)


def completion_context(job: Job | None) -> dict[str, str]:
    """For the script editor: the job's parameters."""
    if job is None:
        return {}
    try:
        params = avs.parse_params(job.params, avs.raw_value)
    except JobError:                # being typed
        params = {}
    return params


def _job_crop(job: Job) -> tuple[int, int, int, int]:
    """The default crop of the script the job uses (its own or the template's)."""
    try:
        return job_template(job).crop
    except JobError:
        return (0, 0, 0, 0)


class JobPanel(QWidget):
    """Settings (scrollable) above, the job's AVS script below, split by a handle."""

    edited = Signal()                 # the job changed
    edit_templates = Signal(str)      # open the template editor at this template
    preview = Signal()
    template_remembered = Signal(str)  # the template chosen: the default of new tasks
    template_chosen = Signal()        # the job got another template

    def __init__(self, parent=None):
        super().__init__(parent)
        self.job: Job | None = None
        self._loading = False
        self.editable = False
        self._sizes: dict[str, tuple[int, int]] = {}
        self._probing: set[str] = set()
        self._sources: dict[tuple[str, ...], str] = {}   # inputs -> the file to read the size of
        self._pool = QThreadPool.globalInstance()
        self._probe_signals = _ProbeSignals(self)
        self._probe_signals.done.connect(self._probed)
        self.script_changed = False       # read (and cleared) by the main window
        self.settings = Settings.load()
        self._build()
        self.set_job(None, False)

    # ------------------------------------------------------------------ layout

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and watched is self.scroll.viewport():
            self._align_script()
        elif watched is self.script_area and event.type() in (
                QEvent.Type.MouseButtonDblClick, QEvent.Type.ToolTip):
            # The script's title line works as the handle does: when the script has all the
            # room, the handle is next to the window's title bar and easy to miss. (The area
            # gets what its children do not use, also while they are disabled.)
            if event.type() == QEvent.Type.ToolTip:
                on_title = event.pos().y() < self._script_title_bottom()
                QToolTip.showText(event.globalPos(), self.script_tip if on_title else "",
                                  self.script_area)
                return True
            if event.button() == Qt.MouseButton.LeftButton \
                    and event.position().y() < self._script_title_bottom():
                self.splitter.toggle_fold()
                return True
        return super().eventFilter(watched, event)

    def _script_title_bottom(self) -> int:
        return self.script_box.y() + self.script_box.header_height()

    def _align_script(self):
        """Keep the script's edges in line with the sections above, which are narrower
        while their scroll bar shows."""
        page, view = self.body.layout().contentsMargins(), self.scroll.viewport()
        left = view.x()
        right = self.scroll.width() - left - view.width()
        self.script_area.layout().setContentsMargins(left + page.left(), 4,
                                                     right + page.right(), 6)

    def _build(self):
        body = QWidget()
        outer = page_layout(body)       # as the other tasks' pages
        # (AvsBatch's Input list is not here: the app shows the task's inputs itself.)

        processing = Section(tr("Processing"))
        form = QFormLayout(processing.body)
        form.setContentsMargins(0, 0, 0, 0)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        # As the presets' rows (choose, save, delete; Organize in the list's panel), but a
        # job follows its template: Edit changes it for every job (Preferences).
        row = self.template_row = PresetRow(
            processing.body, "", save_tip=tr("Save the script below as a template..."),
            delete_tip=tr("Delete this template"))
        self.template = row.combo
        self.template.setToolTip(tr("The script to start from; edit it below for this job only"))
        self.template.organizer = template_organizer()
        row.chosen.connect(self._template_edited)
        row.save.connect(self._save_as_template)
        row.delete.connect(self._delete_template)
        self.template.arranged.connect(self._fill_templates)
        self.template.organized.connect(self._templates_changed)
        edit = self.edit_button = QPushButton(tr("Edit..."))
        edit.setToolTip(tr("Edit the template in Preferences: for all the jobs that use it"))
        edit.clicked.connect(lambda: self.edit_templates.emit(self.template.currentData() or ""))
        row.layout().insertSpacing(row.layout().count() - 1, 4)
        row.layout().insertWidget(row.layout().count() - 1, edit)
        form.addRow(tr("Template"), row)

        outer.addWidget(processing)

        chapters_box = Section(tr("Chapters"))
        chapters_form = QFormLayout(chapters_box.body)
        chapters_form.setContentsMargins(0, 0, 0, 0)
        self.chapters = QCheckBox(tr("A chapter at each input file's start"))
        self.chapters.setToolTip(tr("For jobs with several input files: Chapter 01, 02, ... where "
                                    "each file starts (replacing the inputs' own chapters). "
                                    "Matroska and MP4/MOV only."))
        self.chapters.clicked.connect(self._chapters_edited)
        chapters_form.addRow(self.chapters)
        outer.addWidget(chapters_box)

        crop_box = Section(tr("Crop"), note=tr("(template default + this job's offset)"))
        crop_layout = QVBoxLayout(crop_box.body)
        crop_layout.setContentsMargins(0, 0, 0, 0)
        self.crop = CropFields(2)
        self.crop.edited.connect(self._crop_edited)
        crop_layout.addWidget(self.crop)
        self.crop_info = QLabel()
        self.crop_info.setWordWrap(True)
        crop_layout.addWidget(self.crop_info)
        outer.addWidget(crop_box)

        params_box = Section(tr("Trim and parameters"))
        params_layout = QVBoxLayout(params_box.body)
        params_layout.setContentsMargins(0, 0, 0, 0)
        form2 = QFormLayout()
        self.trim = QSpinBox()
        self.trim.setRange(0, 999999)
        self.trim.setSuffix(tr(" frames"))
        self.trim.setToolTip(tr("Passed to the template as trim_start."))
        form2.addRow(tr("Trim start"), self.trim)
        params_layout.addLayout(form2)
        params_layout.addWidget(QLabel(tr("Parameters (name=value per line, passed to the template)")))
        self.params = QPlainTextEdit()
        self.params.setMinimumHeight(70)
        self.params.setMaximumHeight(140)
        params_layout.addWidget(self.params)
        self.params_error = QLabel()
        app_theme.themed(self.params_error, "color: @error;")
        self.params_error.setWordWrap(True)
        params_layout.addWidget(self.params_error)
        outer.addWidget(params_box)

        script_box = self.script_box = Section(tr("AVS script"))
        self.script_tip = tr(FOLD_TIP)      # the title line's tool tip
        script_layout = QVBoxLayout(script_box.body)
        script_layout.setContentsMargins(0, 0, 0, 0)
        self.script = CodeEditor()
        self.script.completer.context = lambda: completion_context(self.job)
        self.script.setMinimumHeight(120)
        self.script.setPlaceholderText(tr("Choose a template above, or write the script here"))
        script_layout.addWidget(self.script)
        self.script_error = QLabel()
        app_theme.themed(self.script_error, "color: @error;")
        self.script_error.setWordWrap(True)
        self.script_error.hide()
        script_layout.addWidget(self.script_error)
        outer.addStretch(1)
        self.body = body
        ignore_wheel(body)
        scroll = self.scroll = QScrollArea()
        app_theme.frameless(scroll)     # as the app's other settings pages
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        self.splitter = GripSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(scroll)
        self.script_area = QWidget()
        # The scroll area's background (the window color), not the tab's lighter one: the
        # script is part of the same page.
        self.script_area.setAutoFillBackground(True)
        area_layout = QGridLayout(self.script_area)
        area_layout.addWidget(script_box, 0, 0)
        # At the right end of the script's title line: always in view, and the editor has the
        # height. (Two are icons only, so that they fit beside the title in a narrow panel.)
        height = script_box.header_height() + 4
        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        for name, tip, slot in (
                ("undo", tr("Reset to template: drop this job's changes and use the template "
                            "again"), self._reset_script),
                ("save_as", tr("Save as template...: save this script as a template and "
                               "use it for the job"), self._save_as_template)):
            button = icons.tool_button(None, name, tip, slot)
            button.setFixedSize(height + 2, height)
            buttons.addWidget(button)
        self.reset_script, self.save_template = (buttons.itemAt(i).widget() for i in range(2))
        self.variables_button = variable_button(self.script)
        self.variables_button.setFixedSize(height + 2, height)
        buttons.insertWidget(0, self.variables_button)
        buttons.addSpacing(4)
        self.preview_button = QPushButton(tr("Preview..."))
        self.preview_button.setIcon(icons.icon("preview", self))
        self.preview_button.setToolTip(tr("Preview the task's input"))
        self.preview_button.setFixedHeight(height)
        self.preview_button.clicked.connect(self.preview.emit)
        buttons.addWidget(self.preview_button)
        area_layout.addLayout(buttons, 0, 0,
                              Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        # The buttons never cover the title: its note is shortened, down to this width.
        script_box.title_room = 10 + buttons.sizeHint().width()
        script_box.setMinimumWidth(script_box.header_width(tr("AVS script"), tr("(this job)"))
                                   + script_box.title_room)
        self.script_area.installEventFilter(self)
        scroll.viewport().installEventFilter(self)
        self._align_script()
        self.splitter.addWidget(self.script_area)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.set_foldable(0, tr(FOLD_TIP))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter)

        self.trim.valueChanged.connect(lambda value: self._apply("trim_start", value))
        self.params.textChanged.connect(self._params_edited)
        self.script.textChanged.connect(self._script_edited)

    # --------------------------------------------------------------- loading

    def reload_choices(self):
        """The templates may have changed."""
        self.settings = Settings.load()
        self.set_job(self.job, self.editable)

    def set_job(self, job: Job | None, editable: bool):
        self.job = job
        self._loading = True
        try:
            self.editable = job is not None and editable
            self.body.setEnabled(job is not None)
            self.script_box.setEnabled(job is not None)
            self._set_read_only(job is not None and not editable)
            self.preview_button.setEnabled(job is not None and job.status != RUNNING)
            self.chapters.setChecked(bool(job and job.file_chapters))
            self._fill_templates()
            self.trim.setValue(job.trim_start if job else 0)
            self.params.setPlainText(job.params if job else "")
            self.params.setPlaceholderText(tr("e.g. strength=1.5"))
            self._load_script()
            self._load_crop()
            self._update_info()
        finally:
            self._loading = False

    def _fill_templates(self):
        """The templates in their categories, the job's shown (a missing one by its name)."""
        name = self.job.template if self.job else ""
        found = TemplateStore.current().find(name)
        top = [(f"{name}  " + tr("(missing)"), name, False)] if name and found is None else []
        self.template_row.fill(template_items(top), found or name)
        self.template_row.set_state(self.editable, found is not None)
        self.edit_button.setEnabled(self.job is not None)

    def _templates_changed(self):
        """After Organize (also from the name dialog) or Delete: templates may be renamed or
        gone. A job keeps the script of a template deleted here, as its own."""
        job = self.job
        if job is not None and self.editable and job.template and not job.script \
                and TemplateStore.current().find(job.template) is None:
            job.script = self.script.toPlainText()
            self.edited.emit()
        self.reload_choices()

    def _set_read_only(self, read_only: bool):
        """Running / finished jobs: every value stays visible, none editable."""
        self.crop.set_read_only(read_only)
        # Read-only, not disabled: the value stays readable.
        self.chapters.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, read_only)
        self.chapters.setFocusPolicy(Qt.FocusPolicy.NoFocus if read_only else Qt.FocusPolicy.StrongFocus)
        self.trim.setReadOnly(read_only)
        self.trim.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons if read_only
                                   else QSpinBox.ButtonSymbols.UpDownArrows)
        self.params.setReadOnly(read_only)

    # ---- the job's AVS script ----------------------------------------------------

    def _load_script(self):
        job = self.job
        cursor = self.script.textCursor().position()
        self.script.setPlainText(
            (job.script or template_text(job.template)) if job else "")
        cursor_after = self.script.textCursor()
        cursor_after.setPosition(min(cursor, len(self.script.toPlainText())))
        self.script.setTextCursor(cursor_after)
        self.script.setReadOnly(not self.editable)
        self._update_script_state()

    def _update_script_state(self):
        job = self.job
        edited = bool(job and job.script)
        found = TemplateStore.current().find(job.template) if job else None
        name = found or (job.template if job else "")
        # Beside the title: whether it is read-only or changed, and the template's name.
        # The rest is in the title's tool tip.
        notes = [tr("this job")]
        if not self.editable:
            notes.append(tr("read-only"))
        if edited:
            notes.append(tr("edited from {template}").format(template=name) if name
                         else tr("own script"))
            tip = tr("Edited for this job (the template is unchanged).") if name \
                else tr("This job's own script")
        else:
            if name:
                notes.append(tr("from {template}").format(template=name))
            tip = tr("The template's script.") if name else ""
            if self.editable:
                tip = f"{tip} {tr('Edit below to change it for this job only.')}".strip()
        if name:
            tip = tr("Template: {name}").format(name=name) + "\n" + tip
        self.script_tip = f"{tip}\n{tr(FOLD_TIP)}" if job and tip else tr(FOLD_TIP)
        self.script_box.set_title(tr("AVS script"), f"({', '.join(notes)})" if job else "",
                                  "changed" if edited else "muted")
        self.reset_script.setEnabled(edited and self.editable and found is not None)
        written = bool(self.script.toPlainText().strip())
        self.save_template.setEnabled(written and self.editable)
        self.template_row.save_button.setEnabled(written and self.editable)
        try:
            if written:         # (no script at all: the task's own note says so)
                job_template(job).crop  # noqa: B018 (validates directives)
            self.script_error.hide()
        except JobError as e:
            self.script_error.setText(str(e))
            self.script_error.show()

    def _script_edited(self):
        if self._loading or self.script.isReadOnly() or self.job is None:
            return
        text = self.script.toPlainText()
        # Identical to the template: not edited (follows later template changes).
        self.job.script = "" if text == template_text(self.job.template) else text
        self._reload_crop()   # its '# @crop:' may have changed the default
        self.script_changed = True
        self._update_script_state()
        self._update_info()
        self.edited.emit()

    def _reload_crop(self):
        """The defaults may have changed (the offsets are kept): show them again."""
        self._loading, loading = True, self._loading
        try:
            self._load_crop()
        finally:
            self._loading = loading

    def _reset_script(self):
        if self.job is None or QMessageBox.question(
                self, tr("Reset to template"),
                tr("Drop this job's script changes?")) != QMessageBox.StandardButton.Yes:
            return
        self.job.script = ""
        self._reload_crop()
        self.script_changed = True
        self._loading = True
        try:
            self._load_script()
        finally:
            self._loading = False
        self._update_info()
        self.edited.emit()

    def _save_as_template(self):
        if self.job is None or self.script.isReadOnly():
            return
        text = self.script.toPlainText()
        current = TemplateStore.current().find(self.job.template) or ""
        name = ask_template_name(self, tr("Save as template"), current)
        if name is None:
            self._templates_changed()       # (its panel can organize them)
            return
        save_template(name, text, TemplateStore.current().find(self.job.template) or "")
        self.job.template = name
        self.job.script = ""
        self._reload_crop()
        self.script_changed = True
        self.edited.emit()
        self.template_chosen.emit()
        self.reload_choices()

    def _delete_template(self):
        name = self.template.currentData()
        if not self.editable or name not in TemplateStore.current().names() \
                or not confirm_delete(self, name):
            return
        TemplateStore().delete(name)
        self._templates_changed()

    def _load_crop(self):
        if self.job is None:
            self.crop.set_values((0, 0, 0, 0), (0, 0, 0, 0))
        else:
            self.crop.set_values(_job_crop(self.job), self.job.crop_offset)

    # --------------------------------------------------------------- editing

    def _apply(self, key: str, value):
        if self._loading or not self.editable:
            return
        setattr(self.job, key, value)
        self._update_info()
        self.edited.emit()

    def _template_edited(self):
        if not self.editable:
            return
        name = self.template.currentData()
        if TemplateStore.current().find(name) is None or not self._set_template(name):
            self._reload()   # back to the current template
            return
        self.template_chosen.emit()   # may join or split VOB parts
        self.template_remembered.emit(name)   # the default of new tasks
        self._reload()

    def _reload(self):
        self._loading = True
        try:
            self.set_job(self.job, self.editable)
        finally:
            self._loading = False

    def _set_template(self, name: str) -> bool:
        """Give the job the template (its edited script is dropped, after asking).
        False if the user said no."""
        if self.job.script and QMessageBox.question(
                self, tr("Template"),
                tr("This job has an edited script. Replace it with the template {name}?")
                .format(name=name)) != QMessageBox.StandardButton.Yes:
            return False
        # The offsets are kept: the crop becomes the new template's default + offset.
        self.job.script = ""
        self.job.template = name
        self.script_changed = True
        self._load_crop()
        self._update_info()
        self.edited.emit()
        return True

    def _crop_edited(self, index: int, offset: int):
        if self._loading or not self.editable:
            return
        offsets = list(self.job.crop_offset)
        offsets[index] = offset
        self.job.crop_offset = offsets
        self._update_info()
        self.edited.emit()

    def _params_edited(self):
        if self._loading:
            return
        self._apply("params", self.params.toPlainText())

    def _chapters_edited(self):
        if self._loading or not self.editable:
            return
        self.job.file_chapters = self.chapters.isChecked()
        self.edited.emit()

    # ------------------------------------------------------------------ info

    def _update_info(self):
        job = self.job
        if job is None:
            self.crop_info.setText("")
            self.params_error.setText("")
            return
        # Crop: source size, cropped size, odd values.
        lines = []
        default = _job_crop(job)
        crop = job.effective_crop(default)
        path = self._source(job)
        size = self._sizes.get(path) if path else None
        if path and size is None:
            self._probe(path)
            lines.append(tr("Source: reading..."))
        elif size and size[0]:
            left, right, top, bottom = crop
            w, h = size[0] - left - right, size[1] - top - bottom
            lines.append(tr("Source {source} → after crop {cropped}").format(
                source=f"{size[0]}x{size[1]}", cropped=f"{w}x{h}"))
        odd = [tr(CROP_NAMES[i]) for i in range(4) if crop[i] % 2]
        below = [tr(CROP_NAMES[i]) for i in range(4) if default[i] + job.crop_offset[i] < 0]
        text = "<br>".join(lines)
        if odd:
            text += f"<br><span style='color:{app_theme.hex_color('warning')}'>" + tr(
                "Odd crop ({sides}): 4:2:0 video needs even values.").format(
                sides=", ".join(odd)) + "</span>"
        if below:
            text += f"<br><span style='color:{app_theme.hex_color('error')}'>" + tr(
                "Below 0 ({sides}): 0 is used.").format(sides=", ".join(below)) + "</span>"
        self.crop_info.setText(text)
        try:
            avs.parse_params(job.params)
            self.params_error.setText("")
        except JobError as e:
            self.params_error.setText(str(e))

    def _source(self, job: Job) -> str:
        """The file whose frame size is shown: the first input, or the first file a DGIndex
        project indexes when that is the input (ffmpeg cannot read a project). '' when
        there is none to read; a task input not written yet is asked for again later."""
        key = tuple(job.inputs)
        if key in self._sources:
            return self._sources[key]
        if not job.inputs or not Path(job.inputs[0]).is_file():
            return ""
        first = Path(source_files(list(job.inputs))[0])
        self._sources[key] = str(first) if first.suffix.lower() != ".d2v" and first.is_file() \
            else ""
        return self._sources[key]

    def _probe(self, path: str):
        if path in self._probing:
            return
        try:
            ffprobe = self.settings.tool_path("ffprobe")
        except JobError:
            self._sizes[path] = (0, 0)
            return
        self._probing.add(path)
        self._pool.start(_ProbeTask(path, ffprobe, self._probe_signals))

    def _probed(self, path: str, width: int, height: int):
        self._probing.discard(path)
        self._sizes[path] = (width, height)
        if self.job is not None and self._sources.get(tuple(self.job.inputs)) == path:
            self._update_info()
