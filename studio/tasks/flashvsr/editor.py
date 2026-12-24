"""The FlashVSR+ task's settings form, generated from options.py.

The preset rows are the app's (``widgets.PresetRow``). The form
edits one task's values (the job panel copies them to the other selected
jobs). Labels marked ● differ from the preset (right-click to restore the
preset value). The encoding is a page of its own, the one the other upscalers
have too (``params.ParameterEditor`` with the app's shared encoding presets).
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QScrollArea,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from studio.grouped_choice import arranged_items, preset_arrangement
from studio.shell.i18n import tr as app_tr
from studio.taskkit import params
from studio.taskkit.base import TaskEditor
from studio.widgets import (
    PresetRow, Section, align_labels, ask_preset_name, browse_button, confirm_preset_delete,
    confirm_preset_switch, with_browse,
)
from studio.widgets import page_layout as settings_page_layout

from . import encode
from .options import GROUPS, OPTION_BY_KEY, OPTIONS, Option, sanitize, tooltip, validate
from .text import tr
from studio.shell import theme

def _placeholder(option: Option, context: dict) -> str:
    text = option.placeholder
    return text(context) if callable(text) else tr(text)


class Field(QObject):
    """One option's editor widget."""

    edited = Signal(object)

    def __init__(self, option: Option, parent: QWidget):
        super().__init__(parent)
        self.option = option
        self._shown_text = ""
        kind = option.kind
        if kind == "bool":
            self.widget = self.check = QCheckBox(parent)
            self.check.clicked.connect(self._bool_clicked)
        elif kind == "choice":
            self.widget = self.combo = QComboBox(parent)
            self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            self.combo.activated.connect(self._choice_activated)
        else:
            self.edit = QLineEdit(parent)
            if kind == "int":
                self.edit.setValidator(QIntValidator(-2**31, 2**31 - 1, self.edit))
            elif kind == "float":
                self.edit.setValidator(QDoubleValidator(self.edit))
            self.edit.editingFinished.connect(self._text_finished)
            if kind in ("dir", "file"):
                button = browse_button(None, tr("Choose a folder...") if kind == "dir"
                                       else tr("Choose a file..."), self._browse)
                self.widget = with_browse(self.edit, button, parent)
            else:
                self.widget = self.edit
        self.widget.setToolTip(tooltip(option))

    # -- display --------------------------------------------------------------
    def show_value(self, value, context: dict) -> None:
        option = self.option
        if option.kind == "bool":
            self.check.blockSignals(True)
            self.check.setChecked(bool(value))
            self.check.blockSignals(False)
        elif option.kind == "choice":
            combo = self.combo
            if combo.view().isVisible():
                return  # its list is open (a running job reports every chunk)
            combo.blockSignals(True)
            combo.clear()
            if option.nullable:
                combo.addItem(_placeholder(option, context), None)
            for choice in option.choices_for(context):
                combo.addItem(tr(option.choice_labels.get(choice, str(choice))), choice)
            index = next((i for i in range(combo.count()) if combo.itemData(i) == value), 0)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)
        else:
            text = "" if value is None else (f"{value:g}" if isinstance(value, float) else str(value))
            placeholder = _placeholder(option, context)
            # Not while the user types: a running job among the selected ones
            # refreshes the panel at every chunk.
            if self.edit.hasFocus() and self.edit.isModified():
                return
            if self.edit.text() != text:
                self.edit.setText(text)
            if self.edit.placeholderText() != placeholder or not self.edit.minimumWidth():
                self.edit.setPlaceholderText(placeholder)
                self._fit_width(placeholder)
            self._shown_text = text

    def _fit_width(self, placeholder: str) -> None:
        """A number's field as wide as ten digits or the text shown when it is empty (as the
        number fields of the other tasks, not the whole row)."""
        if self.option.kind not in ("int", "float"):
            return
        metrics = self.edit.fontMetrics()
        text = max(metrics.horizontalAdvance("0" * 10), metrics.horizontalAdvance(placeholder))
        self.edit.setFixedWidth(text + 16)    # the frame and the text margins

    # -- user edits -----------------------------------------------------------
    def _bool_clicked(self) -> None:
        self.edited.emit(self.check.isChecked())

    def _choice_activated(self, index: int) -> None:
        self.edited.emit(self.combo.itemData(index))

    def _text_finished(self) -> None:
        self.edit.setModified(False)
        text = self.edit.text().strip()
        if text == self._shown_text:
            return  # unchanged
        option = self.option
        if text == "":
            if option.nullable:
                value = None
            elif option.kind in ("str",):
                value = ""
            else:
                self.edit.setText(self._shown_text)
                return
        elif option.kind == "int":
            value = int(text)
        elif option.kind == "float":
            value = float(text.replace(",", "."))
        else:
            value = text
        self._shown_text = text
        self.edited.emit(value)

    def _browse(self) -> None:
        start = self.edit.text() or ""
        if self.option.kind == "dir":
            path = QFileDialog.getExistingDirectory(self.widget, tr(self.option.label), start)
        else:
            path, _ = QFileDialog.getSaveFileName(
                self.widget, tr(self.option.label), start,
                tr("Videos") + " (*.mp4 *.mkv *.mov);;" + tr("All files") + " (*)")
        if path:
            self.edit.setText(path.replace("/", "\\"))
            self._text_finished()


class _CheckLabel(QLabel):
    """Label beside a check box in a shared row: clicking it toggles the box."""

    def __init__(self, text: str, check: QCheckBox, parent: QWidget):
        super().__init__(text, parent)
        self.check = check

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.check.isEnabled() \
                and self.rect().contains(event.position().toPoint()):
            self.check.click()
        super().mouseReleaseEvent(event)


class FlashVSREditor(TaskEditor):
    """The Processing page (a preset row and the option groups) and the Encoding page
    (``params.PAGES``), each scrolling on its own."""

    fills_height = True

    def __init__(self, task_type, parent: QWidget | None = None):
        super().__init__(parent)
        self.task_type = task_type
        self.presets = task_type.presets
        self.values: dict = task_type.default_values()
        self._read_only = False
        self.fields: dict[str, Field] = {}
        self.labels: dict[str, QLabel] = {}
        self._page_titles: list[str] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.notice = QLabel(self)
        self.notice.setWordWrap(True)
        theme.themed(self.notice, "color: @warning;")
        layout.addWidget(self.notice)
        self.pages = QStackedWidget(self)
        layout.addWidget(self.pages, 1)

        page = QWidget()
        page_layout = settings_page_layout(page)
        self.preset_row = PresetRow(page, app_tr("Preset"))
        self.arrangement = preset_arrangement(
            self.presets.path.with_name("process_preset_groups.json"), self.presets.builtin)
        # chosen: user choices only (also re-choosing the current one).
        self.preset_row.chosen.connect(self._apply_preset)
        self.preset_row.save.connect(self._save_preset)
        self.preset_row.delete.connect(self._delete_preset)
        self.preset_row.set_arrangement(self.arrangement, tr("Processing presets"))
        self.preset_row.combo.arranged.connect(self.reload_presets)
        page_layout.addWidget(self.preset_row)
        groups: dict[str, Section] = {}
        self.groups = groups
        for title in GROUPS:
            groups[title] = Section(tr(title), page)
            page_layout.addWidget(groups[title])
        page_layout.addStretch(1)
        self.encoding = params.ParameterEditor(
            params.parse_parameters(encode.ITEMS), task_type.tr, self, hide=True,
            encodings=task_type.encodings)
        self.encoding.edited.connect(self._encoding_edited)
        for content in (page, self.encoding):
            scroll = QScrollArea(self.pages)
            scroll.setWidgetResizable(True)
            scroll.setWidget(content)
            theme.frameless(scroll)
            self.pages.addWidget(scroll)

        first_column: list[QLabel] = []
        # Shared rows: row title -> (its title label, the row's layout, its options).
        self.rows: dict[str, tuple[QLabel, QHBoxLayout, list[str]]] = {}
        self.pairs: dict[str, QWidget] = {}   # a shared row's option -> its box and label
        for option in OPTIONS:
            group = groups[option.group]
            field = Field(option, group.body)
            field.edited.connect(lambda value, key=option.key: self._edited(key, value))
            field.widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            if option.row:
                # Several check boxes on one line, each with its label after it.
                label = _CheckLabel(tr(option.label), field.check, group.body)
                if option.row not in self.rows:
                    title = QLabel(tr(option.row), group.body)
                    holder = QWidget(group.body)
                    line = QHBoxLayout(holder)
                    line.setContentsMargins(0, 0, 0, 0)
                    line.setSpacing(16)
                    group.add_row(title, holder, Qt.AlignmentFlag.AlignLeft)
                    self.rows[option.row] = (title, line, [])
                    first_column.append(title)
                title, line, keys = self.rows[option.row]
                # Each box with its label in one widget, hidden together (no gap is left).
                pair = QWidget(line.parentWidget())
                pair_line = QHBoxLayout(pair)
                pair_line.setContentsMargins(0, 0, 0, 0)
                pair_line.setSpacing(4)
                field.widget.setParent(pair)
                label.setParent(pair)
                pair_line.addWidget(field.widget)
                pair_line.addWidget(label)
                line.addWidget(pair)
                self.pairs[option.key] = pair
                keys.append(option.key)
            else:
                label = QLabel(tr(option.label), group.body)
                group.add_row(label, field.widget, Qt.AlignmentFlag.AlignLeft
                              if option.kind in ("bool", "choice", "int", "float")
                              else Qt.AlignmentFlag(0))
                first_column.append(label)
            label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            label.customContextMenuRequested.connect(
                lambda pos, key=option.key, lab=label: self._label_menu(key, lab, pos))
            label.setToolTip(tooltip(option))
            self.fields[option.key] = field
            self.labels[option.key] = label

        align_labels(groups.values(), first_column)
        self.reload_presets()

    # -- TaskEditor ---------------------------------------------------------------
    def set_values(self, values: dict) -> None:
        self.values = self.task_type.full_values(values)
        self.encoding.set_values(self.values)
        self.refresh()

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        self.encoding.set_read_only(read_only)
        self.refresh()

    def show_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)

    def _emit(self) -> None:
        self.encoding.set_values(self.values)
        self.edited.emit(dict(self.values))
        self.refresh()

    def _encoding_edited(self, values: dict) -> None:
        self.values = dict(values)          # (the other options as they were given to it)
        self.edited.emit(dict(self.values))
        self.refresh()

    # -- display ------------------------------------------------------------------
    def reload_presets(self) -> None:
        presets = self.presets
        self.preset_row.fill(arranged_items(self.arrangement, {
            name: (name, name, name in presets.builtin) for name in presets.names()}),
            self.values.get(params.PRESET_KEY, ""))

    def refresh(self) -> None:
        values = self.values
        editable = not self._read_only
        marked = False
        name = values.get(params.PRESET_KEY, "")
        preset = self.presets.values(name)
        shown: set[str] = set()
        for option in OPTIONS:
            field, label = self.fields[option.key], self.labels[option.key]
            field.show_value(values.get(option.key, option.default), values)
            # As the other tasks' pages: what does not apply is hidden, also read-only.
            applies = option.is_enabled(values)
            for widget in (field.widget, label, self.pairs.get(option.key)):
                if widget is not None:
                    widget.setVisible(applies)
            field.widget.setEnabled(editable)
            label.setEnabled(editable)
            if applies:
                shown.add(option.group)
            differs = preset is not None and preset.get(option.key) != values.get(option.key)
            theme.themed_text(label, theme.CHANGED_MARK
                              + tr(option.label) if differs else tr(option.label))
            marked = marked or differs
        for title, line, keys in self.rows.values():
            visible = any(not self.labels[key].isHidden() for key in keys)
            title.setVisible(visible)
            line.parentWidget().setVisible(visible)
        for group, section in self.groups.items():
            section.setVisible(group in shown)
        titles = [text + (" ●" if changed else "") for text, changed in (
            (app_tr("Processing"), marked), (app_tr("Encoding"), self.encoding.is_changed()))]
        if titles != self._page_titles:
            self._page_titles = titles
            self.page_titles_changed.emit(titles)
        combo = self.preset_row.combo
        combo.blockSignals(True)
        combo.setCurrentIndex(combo.findData(name))  # -1 (blank) for an unknown one
        combo.blockSignals(False)
        self.preset_row.set_state(editable, name in self.presets.names()
                                  and name not in self.presets.builtin)
        problems = validate(values)
        self.notice.setText(" / ".join(problems))
        self.notice.setVisible(bool(problems))

    # -- edits --------------------------------------------------------------------
    def _edited(self, key: str, value) -> None:
        if self._read_only or self.values.get(key) == value:
            return
        self.values.update({other: OPTION_BY_KEY[other].default
                            for other in OPTION_BY_KEY[key].resets})
        self.values[key] = value
        sanitize(self.values)
        self._emit()

    def _label_menu(self, key: str, label: QLabel, pos) -> None:
        preset = self.presets.values(self.values.get(params.PRESET_KEY, ""))
        menu = QMenu(self)
        action = menu.addAction(app_tr("Restore the preset value"))
        action.setEnabled(not self._read_only and preset is not None)
        if menu.exec(label.mapToGlobal(pos)) is action and self.values.get(key) != preset[key]:
            self.values[key] = preset[key]
            sanitize(self.values)
            self._emit()

    # -- presets (processing; the encoding page has its own) ------------------------
    def _apply_preset(self) -> None:
        presets = self.presets
        name = self.preset_row.combo.currentData() or ""
        if self._read_only or name not in presets.names():
            self.refresh()
            return
        current = self.values.get(params.PRESET_KEY, "")
        # Ask only when the switch would discard values edited away from a preset.
        if current in presets.names() and not presets.matches(current, self.values) and \
                not confirm_preset_switch(self, name):
            self.refresh()  # put the combo back to the task's preset
            return
        presets.apply(name, self.values)
        self.values[params.PRESET_KEY] = name
        self._emit()

    def _save_preset(self) -> None:
        presets = self.presets
        current = self.values.get(params.PRESET_KEY, "")
        name = ask_preset_name(self, app_tr("Save preset"),
                               [n for n in presets.names() if n not in presets.builtin], current,
                               presets.builtin, self.preset_row.combo.organizer)
        if name is None:
            return
        self.arrangement.place(name, current, presets.names())
        presets.put(name, self.values)
        self.reload_presets()
        self.values[params.PRESET_KEY] = name
        self._emit()

    def _delete_preset(self) -> None:
        presets = self.presets
        name = self.preset_row.combo.currentData() or ""
        if not name or name in presets.builtin or not confirm_preset_delete(self, name):
            return
        presets.remove(name)
        self.reload_presets()
        self.refresh()
