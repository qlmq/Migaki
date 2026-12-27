"""Template editor (Preferences > AviSynth > Templates): the templates, a text editor, and
help. Save writes the template at once (core/templates.py)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QInputDialog, QLabel, QListWidget, QMessageBox, QVBoxLayout, QWidget,
)
from studio.shell import theme as app_theme

from ..core.errors import JobError
from ..core.templates import TemplateStore
from ..i18n import tr
from ..core import avs
from studio import icons
from studio.grouped_choice import ArrangeDialog
from studio.widgets import GripSplitter

from . import template_list
from .code_editor import CodeEditor
from .variable_menu import variable_button

HELP_AVS = ("The button at the top right lists the variables, the directives and a few examples; "
            "Ctrl+Space suggests them while typing. A job's parameters (name=value) are "
            "variables too. The generated script is written in the ANSI code page.")

NEW_TEXT = """# @crop: 0,0,0,0

LWLibavVideoSource(input_path, cachedir=work_dir)
Crop(crop_left, crop_top, -crop_right, -crop_bottom)
Trim(trim_start, 0)
"""


class TemplatePage(QWidget):
    """The Templates page: the list of the templates in their categories, and the chosen one."""

    def __init__(self, select: str = "", parent=None):
        super().__init__(parent)
        self.current: str | None = None

        self.list = QListWidget()
        self.list.setMinimumWidth(150)
        self.editor = CodeEditor()
        self.editor.completer.context = lambda: {}
        self.status = QLabel()
        app_theme.muted(self.status)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(2)
        left_layout.addLayout(icons.button_row(left, (
            ("add", tr("New template"), self._new),
            ("duplicate", tr("Duplicate"), self._duplicate),
            ("rename", tr("Rename"), self._rename),
            ("delete", tr("Delete"), self._delete),
            ("presets", tr("Organize..."), self._organize))))
        left_layout.addWidget(self.list, 1)

        help_label = self.help_label = QLabel(tr(HELP_AVS))
        help_label.setWordWrap(True)
        app_theme.themed(help_label, "background: @alternate_base; padding: 6px; border: 1px solid @border;")
        right = QWidget()
        # Above the editor, as the list's buttons above the list (their tops in line):
        # save (Ctrl+S), then the template's state.
        top = icons.button_row(right, (
            ("save", tr("Save the template (Ctrl+S)"), self._save),))
        self.save_button = top.itemAt(0).widget()
        self.save_button.setShortcut("Ctrl+S")
        top.insertSpacing(1, 8)
        top.insertWidget(2, self.status, 1)
        self.variables_button = variable_button(self.editor, right)
        top.addWidget(self.variables_button)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(2)
        right_layout.addLayout(top)
        right_layout.addWidget(self.editor, 1)
        right_layout.addWidget(help_label)

        splitter = GripSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([180, 820])
        splitter.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

        self.editor.document().modificationChanged.connect(self._update_status)
        self.list.currentItemChanged.connect(
            lambda item, _: self._switch(item.data(Qt.ItemDataRole.UserRole) if item else ""))
        self._refresh(select)

    # ------------------------------------------------------------- templates

    def _refresh(self, select: str = ""):
        self.list.blockSignals(True)
        template_list.fill_list(self.list)
        self.list.blockSignals(False)
        names = [self.list.item(row).data(Qt.ItemDataRole.UserRole)
                 for row in range(self.list.count())]
        first = next((name for name in names if name), "")
        target = TemplateStore.current().find(select) or first
        if not (target and template_list.select_in_list(self.list, target)):
            self._load(None)

    def _select_row(self, name: str):
        template_list.select_in_list(self.list, name)

    def _switch(self, name: str):
        if name == self.current:
            return
        if not self._confirm_discard():
            self.list.blockSignals(True)
            self._select_row(self.current or "")
            self.list.blockSignals(False)
            return
        self._load(name or None)

    def _load(self, name: str | None):
        text = TemplateStore.current().text(name) if name else None
        self.current = name if text is not None else None
        self.editor.setPlainText(text or "")
        self.editor.setEnabled(text is not None)
        self.editor.document().setModified(False)
        self._update_status()

    def _update_status(self, *_):
        if not self.current:
            self.status.setText(tr("No templates yet: + makes one"))
            self.save_button.setEnabled(False)
            return
        modified = self.editor.document().isModified()
        text = self.current + ("  — " + tr("modified") if modified else "")
        try:
            template = avs.Template.parse(self.current, self.editor.toPlainText())
            template.crop  # noqa: B018 (validates)
            text += "  |  " + (tr("reads {extensions} files").format(
                extensions=", ".join(template.inputs)) if template.inputs
                else tr("reads any input"))
        except JobError as e:
            text += f"  |  {e}"
        self.status.setText(text)
        self.save_button.setEnabled(modified)

    def _confirm_discard(self) -> bool:
        if not self.current or not self.editor.document().isModified():
            return True
        answer = QMessageBox.question(
            self, tr("Unsaved changes"), tr("Save the changes to {name}?").format(name=self.current),
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            return self._save()
        return answer == QMessageBox.StandardButton.Discard

    def _save(self) -> bool:
        if not self.current:
            return False
        try:
            TemplateStore().save(self.current, self.editor.toPlainText())
        except OSError as e:
            QMessageBox.warning(self, tr("Save failed"), str(e))
            return False
        self.editor.document().setModified(False)
        self._update_status()
        return True

    def _ask_name(self, title: str, default: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, tr("Template name:"), text=default)
        name = name.strip()
        if not ok or not name:
            return None
        if name in TemplateStore.current().names():
            QMessageBox.warning(self, title, tr("A template named {name} already exists.").format(name=name))
            return None
        return name

    def _new(self):
        if not self._confirm_discard():
            return
        name = self._ask_name(tr("New template"))
        if name:
            template_list.save_template(name, NEW_TEXT, self.current or "")
            self.current = None
            self._refresh(name)

    def _duplicate(self):
        if not self.current or not self._confirm_discard():
            return
        name = self._ask_name(tr("Duplicate template"),
                              tr("{template} copy").format(template=self.current))
        if name:
            template_list.save_template(name, TemplateStore.current().text(self.current) or "",
                                        self.current)
            self.current = None
            self._refresh(name)

    def _rename(self):
        if not self.current or not self._confirm_discard():
            return
        name = self._ask_name(tr("Rename template"), self.current)
        if name:
            old, self.current = self.current, None
            arrangement = template_list.template_arrangement()
            groups = arrangement.groups(TemplateStore.current().names())
            TemplateStore().rename(old, name)
            arrangement.save([(category, [name if n == old else n for n in names])
                              for category, names in groups])
            self._refresh(name)

    def _delete(self):
        if not self.current or not template_list.confirm_delete(self, self.current):
            return
        TemplateStore().delete(self.current)
        self.editor.document().setModified(False)
        self.current = None
        self._refresh()

    def _organize(self):
        """The categories and the order (as from the list's panel in the task's settings)."""
        if self._confirm_discard():
            ArrangeDialog(self.window(), template_list.template_organizer()).exec()
            current, self.current = self.current, None      # (read again: renamed or gone)
            self._refresh(current or "")

    def confirm_discard(self) -> bool:
        """Before the dialog closes: save or drop unsaved changes (False: stay open)."""
        if self._confirm_discard():
            self.editor.document().setModified(False)
            return True
        return False

    def select(self, name: str):
        """Show this template (asks about unsaved changes first, as a click does)."""
        self._select_row(TemplateStore.current().find(name) or "")
