"""Task parameters declared as data, and the settings widget made from them.

A command task type (task.toml) lists its parameters; a Python task type may
use the same classes. Each parameter has a name, a type (int, float, bool,
choice, text, path), a default, an English label and description (translated
through the task folder's translations), limits or choices, and optionally a
condition on other parameters for when it applies (``enabled_if``: a value, or
a list of the values it applies with). ``group`` puts it under a heading of its
own (parameters without one go under "Parameters"); headings follow the order
of their first parameter.

``ParameterPresets`` keeps named sets of values in the task type's data folder
(``data/tasks/<ID>/presets.json``, each as its differences from the defaults;
built-ins come from the code); given one, the editor shows a preset row above
the sections. The task's values then hold the preset's name too (``PRESET_KEY``,
not a parameter: leave it out of the command line and the fingerprint).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QLabel, QLineEdit, QMenu, QSpinBox,
    QWidget,
)

from studio.data_files import read_json, set_aside, write_json
from studio.grouped_choice import arranged_items, preset_arrangement
from studio.paths import task_data_dir
from studio.shell import theme
from studio.shell.i18n import tr as app_tr
from studio.taskkit.base import TaskEditor
from studio.taskkit.encode_presets import KEY as ENCODE_KEY
from studio.widgets import (
    PresetRow, Section, align_labels, ask_preset_name, browse_button, confirm_preset_delete,
    confirm_preset_switch, page_layout, with_browse,
)

KINDS = ("int", "float", "bool", "choice", "text", "path")
PARAMETER_KEYS = {"name", "type", "label", "description", "default", "min", "max", "step",
                  "decimals", "choices", "enabled_if", "required", "placeholder", "path_kind",
                  "group"}


@dataclass
class Choice:
    value: str
    label: str


@dataclass
class Parameter:
    name: str
    kind: str
    label: str
    default: Any
    description: str = ""
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    decimals: int = 2
    choices: list[Choice] = field(default_factory=list)
    enabled_if: dict[str, Any] = field(default_factory=dict)
    required: bool = False
    placeholder: str = ""
    path_kind: str = "file"   # file | folder | save
    group: str = ""           # the heading it is shown under ("" = Parameters)


def _number(value, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{where}: not a number")
    return value


def parse_parameters(items, where: str = "parameters") -> list[Parameter]:
    """From task.toml's [[parameters]] tables; raises ValueError with what is wrong."""
    if not isinstance(items, list):
        raise ValueError(f"{where}: must be a list of tables ([[parameters]])")
    found: list[Parameter] = []
    for number, item in enumerate(items, 1):
        at = f"{where} #{number}"
        if not isinstance(item, dict):
            raise ValueError(f"{at}: not a table")
        unknown = set(item) - PARAMETER_KEYS
        if unknown:
            raise ValueError(f"{at}: unknown keys {sorted(unknown)}")
        name, kind = item.get("name"), item.get("type", "text")
        if not isinstance(name, str) or not name.isidentifier():
            raise ValueError(f"{at}: 'name' must be a name like strength or tile_size")
        at = f"{where} {name!r}"
        if kind not in KINDS:
            raise ValueError(f"{at}: 'type' must be one of {', '.join(KINDS)}")
        choices = []
        for choice in item.get("choices", []):
            if isinstance(choice, str):
                choices.append(Choice(choice, choice))
            elif isinstance(choice, dict) and isinstance(choice.get("value"), str):
                choices.append(Choice(choice["value"], str(choice.get("label", choice["value"]))))
            else:
                raise ValueError(f"{at}: a choice must be a string or {{ value = ..., label = ... }}")
        if kind == "choice" and not choices:
            raise ValueError(f"{at}: a choice parameter needs 'choices'")
        default = item.get("default", {"int": 0, "float": 0.0, "bool": False,
                                       "choice": choices[0].value if choices else ""}.get(kind, ""))
        parameter = Parameter(
            name=name, kind=kind, label=str(item.get("label", name)), default=default,
            description=str(item.get("description", "")),
            minimum=_number(item["min"], at) if "min" in item else None,
            maximum=_number(item["max"], at) if "max" in item else None,
            step=_number(item["step"], at) if "step" in item else None,
            decimals=int(item.get("decimals", 2)), choices=choices,
            enabled_if=dict(item.get("enabled_if", {})), required=bool(item.get("required", False)),
            placeholder=str(item.get("placeholder", "")),
            path_kind=str(item.get("path_kind", "file")), group=str(item.get("group", "")))
        problem = value_problem(parameter, default)
        if problem:
            raise ValueError(f"{at}: the default: {problem}")
        found.append(parameter)
    names = [p.name for p in found]
    for parameter in found:
        for other in parameter.enabled_if:
            if other not in names:
                raise ValueError(f"{where} {parameter.name!r}: enabled_if refers to {other!r}, "
                                 "which is not a parameter")
    if len(set(names)) != len(names):
        raise ValueError(f"{where}: two parameters have the same name")
    return found


def value_problem(parameter: Parameter, value, tr: Callable[[str], str] | None = None) -> str:
    """What is wrong with ``value`` ('' = fine): English (a saved value's check), or with
    ``tr`` translated for the user (with a choice's labels instead of its values)."""
    shown = tr
    tr = tr or (lambda text: text)
    kind = parameter.kind
    if kind == "bool":
        return "" if isinstance(value, bool) else tr("must be true or false")
    if kind in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (
                kind == "int" and not isinstance(value, int)):
            return tr("must be a whole number") if kind == "int" else tr("must be a number")
        if parameter.minimum is not None and value < parameter.minimum:
            return tr("must be at least {number}").format(number=f"{parameter.minimum:g}")
        if parameter.maximum is not None and value > parameter.maximum:
            return tr("must be at most {number}").format(number=f"{parameter.maximum:g}")
        return ""
    if not isinstance(value, str):
        return tr("must be text")
    if kind == "choice" and value not in [c.value for c in parameter.choices]:
        choices = [tr(c.label) if shown else c.value for c in parameter.choices]
        return tr("must be one of {choices}").format(choices=", ".join(choices))
    return ""


def applies(parameter: Parameter, values: dict) -> bool:
    return all(values.get(name) in wanted if isinstance(wanted, list) else values.get(name) == wanted
               for name, wanted in parameter.enabled_if.items())


def defaults(parameters: list[Parameter]) -> dict:
    return {p.name: p.default for p in parameters}


def saved_problems(parameters: list[Parameter], values: dict,
                   text_keys: tuple[str, ...] = ()) -> list[str]:
    """Why values saved by another version cannot be used (``TaskType.saved_problems``,
    English): a key that is not a parameter nor one of ``text_keys`` (other values that are
    text, such as a preset's name), a value of the wrong kind. Missing keys are fine (the
    defaults)."""
    by_name = {p.name: p for p in parameters}
    found = [f"{name}: unknown" for name in values if name not in by_name and name not in text_keys]
    found += [f"{key}: not text" for key in text_keys if not isinstance(values.get(key, ""), str)]
    for name, value in values.items():
        if name in by_name and (problem := value_problem(by_name[name], value)):
            found.append(f"{name}: {problem}")
    return found


def problems(parameters: list[Parameter], values: dict, tr: Callable[[str], str]) -> list[str]:
    found = []
    for parameter in parameters:
        if not applies(parameter, values):
            continue
        value = values.get(parameter.name, parameter.default)
        problem = value_problem(parameter, value, tr)
        if not problem and parameter.required and value in ("", None):
            problem = tr("is required")
        if problem:
            found.append(f"{tr(parameter.label)}: {problem}")
    return found


PRESET_KEY = "preset"     # the task's values: the name of the preset they come from ("" = none)
PRESETS_VERSION = 1
# The pages of a form with the shared encoding presets (TaskType.editor_pages), and the
# groups on the second one (encoding.codec_parameters, encoding.AUDIO).
PAGES = ("Processing", "Encoding")
ENCODING_GROUPS = ("Encoding", "File type and audio")


class ParameterPresets:
    """Named sets of parameter values: built-ins from the code (complete sets: the defaults
    with the given changes) and the user's, saved in data/tasks/<ID>/presets.json as their
    differences from the defaults. A preset covers every parameter but ``excluded`` (values
    that belong to one video, such as time ranges). A file this version cannot use is set
    aside (data_files) and the user's presets start empty."""

    def __init__(self, type_id: str, parameters: list[Parameter],
                 built_in: dict[str, dict] | None = None, excluded: tuple[str, ...] = ()):
        self.parameters = [p for p in parameters if p.name not in excluded]
        self.defaults = defaults(self.parameters)
        self.builtin = {name: {**self.defaults, **changes}
                        for name, changes in (built_in or {}).items()}
        self.path = task_data_dir(type_id) / "presets.json"
        self.user: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        data = read_json(self.path, None)
        if data is None:
            return {}
        problem = self._problem(data)
        if problem:
            set_aside(self.path, problem)
            return {}
        return {name: {**self.defaults, **changes} for name, changes in data["presets"].items()}

    def _problem(self, data) -> str:
        """English: why the file cannot be used ('' = fine)."""
        if not isinstance(data, dict) or data.get("version") != PRESETS_VERSION \
                or not isinstance(data.get("presets"), dict):
            return f"not a version {PRESETS_VERSION} presets file"
        by_name = {p.name: p for p in self.parameters}
        for name, changes in data["presets"].items():
            if not isinstance(changes, dict):
                return f"preset {name!r} is not a table"
            for key, value in changes.items():
                if key not in by_name:
                    return f"preset {name!r}: unknown setting {key!r}"
                problem = value_problem(by_name[key], value)
                if problem:
                    return f"preset {name!r}: {key} {problem}"
        return ""

    def _save(self) -> None:
        presets = {name: {k: v for k, v in values.items() if v != self.defaults[k]}
                   for name, values in self.user.items()}
        write_json(self.path, {"version": PRESETS_VERSION, "presets": presets})

    def names(self) -> list[str]:
        """Built-ins first (in their order), then the user's by name."""
        return list(self.builtin) + sorted((n for n in self.user if n not in self.builtin),
                                           key=str.lower)

    def values(self, name: str) -> dict | None:
        found = self.builtin.get(name) or self.user.get(name)
        return dict(found) if found is not None else None

    def matches(self, name: str, values: dict) -> bool:
        preset = self.values(name)
        return preset is not None and all(values.get(k, self.defaults[k]) == v
                                          for k, v in preset.items())

    def unusable(self) -> dict[str, str]:
        """Presets the task cannot use (shown greyed out): none, they are all its own."""
        return {}

    def can_save(self, values: dict) -> bool:
        return True

    def put(self, name: str, values: dict) -> None:
        if name in self.builtin:
            raise ValueError(f"{name!r} is a built-in preset")
        self.user[name] = {k: values.get(k, default) for k, default in self.defaults.items()}
        self._save()

    def remove(self, name: str) -> None:
        if self.user.pop(name, None) is not None:
            self._save()


@dataclass
class _PresetList:
    """One list of presets on the form: ``ParameterPresets`` or the shared encoding presets."""

    presets: Any
    key: str                     # the value that holds the chosen one's name
    row: PresetRow
    arrangement: Any


class ParameterEditor(TaskEditor):
    """A section per group with one row per parameter, its label in the left column as on
    the other tasks' pages; rows that do not apply are disabled. A label marked ● has a value
    other than the preset's (without a preset: the default; right-click it to restore that).
    With ``presets``, a preset row above the sections: choosing one sets its values (asking
    first when values changed from the current preset would be lost). With ``hide``, rows
    that do not apply are hidden instead (and a section with none that applies).
    ``encodings`` (``encoding.EncodePresetView``): the app's shared encoding presets, chosen
    and saved apart from ``presets``. The form then has two pages (``PAGES``), each with its
    preset row above its sections; with the encoding settings alone, only that one."""

    def __init__(self, parameters: list[Parameter], tr: Callable[[str], str], parent: QWidget,
                 presets: ParameterPresets | None = None, hide: bool = False, encodings=None):
        super().__init__(parent)
        self.parameters = parameters
        self.tr_task = tr
        self.presets = presets
        self.hide = hide
        self.values: dict = defaults(parameters)
        self._quiet = False
        self._read_only = False
        layout = page_layout(self)
        self.lists: list[_PresetList] = []
        self.preset_row: PresetRow | None = None
        if presets is not None:
            self.preset_row = self._preset_row(
                presets, PRESET_KEY, "preset_groups.json", app_tr("Preset"), app_tr("Presets"), self)
            layout.addWidget(self.preset_row)
        self.encode_row: PresetRow | None = None
        if encodings is not None:
            self.encode_row = self._preset_row(encodings, ENCODE_KEY, "encode_preset_groups.json",
                                               app_tr("Preset"), app_tr("Encoding presets"), self)
            layout.addWidget(self.encode_row)
        self.paged = encodings is not None and any(
            p.group not in ENCODING_GROUPS for p in parameters)
        self.page = 0
        self._page_titles: list[str] = []
        self.sections: dict[str, Section] = {}
        for parameter in parameters:
            if parameter.group not in self.sections:
                title = tr(parameter.group) if parameter.group else app_tr("Parameters")
                self.sections[parameter.group] = Section(title, self)
                layout.addWidget(self.sections[parameter.group])
        layout.addStretch(1)                       # the rows at the top, not spread out
        self.rows: dict[str, tuple[QLabel, QWidget, Callable[[], Any], Callable[[Any], None]]] = {}
        for parameter in parameters:
            section = self.sections[parameter.group]
            widget, get, put = self._field(parameter, tr, section.body)
            label = QLabel(tr(parameter.label), section.body)
            label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            label.customContextMenuRequested.connect(
                lambda pos, name=parameter.name, lab=label: self._label_menu(name, lab, pos))
            tip = tr(parameter.description) if parameter.description else ""
            widget.setToolTip(tip)
            label.setToolTip(tip)
            section.add_row(label, widget, Qt.AlignmentFlag.AlignLeft
                            if parameter.kind in ("int", "float", "choice", "bool")
                            else Qt.AlignmentFlag(0))
            self.rows[parameter.name] = (label, widget, get, put)
        align_labels(self.sections.values(), [label for label, *_ in self.rows.values()])

    def _preset_row(self, presets, key: str, groups_file: str, label: str, title: str,
                    parent: QWidget) -> PresetRow:
        row = PresetRow(parent, label)
        arrangement = preset_arrangement(presets.path.with_name(groups_file), presets.builtin)
        which = _PresetList(presets, key, row, arrangement)
        self.lists.append(which)
        row.chosen.connect(lambda: self._apply_preset(which))
        row.save.connect(lambda: self._save_preset(which))
        row.delete.connect(lambda: self._delete_preset(which))
        row.set_arrangement(arrangement, title)
        row.combo.arranged.connect(self._show_presets)
        return row

    def _field(self, parameter: Parameter, tr, parent: QWidget):
        kind = parameter.kind
        if kind == "bool":
            widget = QCheckBox(parent)
            widget.toggled.connect(self._changed)
            return widget, widget.isChecked, lambda v: widget.setChecked(bool(v))
        if kind == "int":
            widget = QSpinBox(parent)
            widget.setRange(int(parameter.minimum if parameter.minimum is not None else -2**31),
                            int(parameter.maximum if parameter.maximum is not None else 2**31 - 1))
            widget.setSingleStep(int(parameter.step or 1))
            widget.setMinimumWidth(110)
            widget.valueChanged.connect(self._changed)
            return widget, widget.value, lambda v: widget.setValue(int(v))
        if kind == "float":
            widget = QDoubleSpinBox(parent)
            widget.setDecimals(parameter.decimals)
            widget.setRange(parameter.minimum if parameter.minimum is not None else -1e12,
                            parameter.maximum if parameter.maximum is not None else 1e12)
            widget.setSingleStep(parameter.step or 1.0)
            widget.setMinimumWidth(110)
            widget.valueChanged.connect(self._changed)
            return widget, widget.value, lambda v: widget.setValue(float(v))
        if kind == "choice":
            widget = QComboBox(parent)
            for choice in parameter.choices:
                widget.addItem(tr(choice.label), choice.value)
            widget.currentIndexChanged.connect(self._changed)
            return (widget, widget.currentData,
                    lambda v: widget.setCurrentIndex(max(0, widget.findData(v))))
        edit = QLineEdit(parent)
        edit.setPlaceholderText(tr(parameter.placeholder) if parameter.placeholder else "")
        edit.editingFinished.connect(self._changed)
        if kind == "text":
            return edit, lambda: edit.text(), lambda v: edit.setText(str(v))

        def browse() -> None:
            if self._read_only:
                return
            if parameter.path_kind == "folder":
                path = QFileDialog.getExistingDirectory(self, tr(parameter.label), edit.text())
            elif parameter.path_kind == "save":
                path, _ = QFileDialog.getSaveFileName(self, tr(parameter.label), edit.text())
            else:
                path, _ = QFileDialog.getOpenFileName(self, tr(parameter.label), edit.text())
            if path:
                edit.setText(path.replace("/", "\\"))
                self._changed()

        button = browse_button(None, app_tr("Choose a folder...") if parameter.path_kind == "folder"
                               else app_tr("Choose a file..."), browse)
        holder = with_browse(edit, button, parent)
        return holder, lambda: edit.text(), lambda v: edit.setText(str(v))

    def _preset_values(self) -> dict:
        """The values of the presets the task's values come from (none, or unknown: empty)."""
        found: dict = {}
        for which in self.lists:
            found.update(which.presets.values(self.values.get(which.key, "")) or {})
        return found

    def _reference(self, name: str):
        """What the value is compared with for the ●: the preset's, else the default."""
        preset = self._preset_values()
        if name in preset:
            return preset[name]
        return defaults(self.parameters)[name]

    def _label_menu(self, name: str, label: QLabel, pos) -> None:
        reference = self._reference(name)
        from_preset = name in self._preset_values()
        menu = QMenu(self)
        action = menu.addAction(app_tr("Restore the preset value") if from_preset
                                else app_tr("Restore the default value"))
        action.setEnabled(not self._read_only and self.values.get(name) != reference)
        if menu.exec(label.mapToGlobal(pos)) is action:
            self.rows[name][3](reference)
            self._changed()

    # -- pages ------------------------------------------------------------------------------
    def show_page(self, index: int) -> None:
        if index != self.page:
            self.page = index
            self._update_enabled()

    def _on_page(self, group: str) -> bool:
        return not self.paged or (group in ENCODING_GROUPS) == (self.page == 1)

    def is_changed(self, page: int | None = None) -> bool:
        """Whether a setting that applies (of that page) is marked ●."""
        return any(applies(p, self.values) and self.values.get(p.name) != self._reference(p.name)
                   for p in self.parameters
                   if page is None or (p.group in ENCODING_GROUPS) == (page == 1))

    def _show_page_titles(self) -> None:
        if not self.paged:
            return
        titles = [title + (" ●" if self.is_changed(page) else "") for page, title in
                  enumerate((app_tr("Processing"), app_tr("Encoding")))]
        if titles != self._page_titles:
            self._page_titles = titles
            self.page_titles_changed.emit(titles)

    def set_values(self, values: dict) -> None:
        self._quiet = True
        self.values = {**defaults(self.parameters), **values}
        for name, (_label, _widget, _get, put) in self.rows.items():
            put(self.values[name])
        self._quiet = False
        self._update_enabled()

    # -- presets --------------------------------------------------------------------------
    def _show_presets(self) -> None:
        for which in self.lists:
            presets = which.presets
            name = self.values.get(which.key, "")
            which.row.fill(arranged_items(which.arrangement, {
                n: (self._shown(which, n), n, n in presets.builtin) for n in presets.names()}),
                name, presets.unusable())          # an unknown name: blank
            which.row.set_state(not self._read_only, name in presets.user,
                                presets.can_save(self.values))

    def _shown(self, which: _PresetList, name: str) -> str:
        """A preset's name; the task translates those of its own built-in ones."""
        return self.tr_task(name) if which.presets is self.presets and name in self.presets.builtin \
            else name

    def _apply_preset(self, which: _PresetList | None = None) -> None:
        which = which or self.lists[0]
        presets, combo = which.presets, which.row.combo
        name = combo.currentData() or ""
        preset = presets.values(name)
        if self._read_only or preset is None:
            self._show_presets()
            return
        current = self.values.get(which.key, "")
        # Ask only when the switch would discard values changed from the current preset.
        if presets.values(current) is not None and not presets.matches(current, self.values) \
                and not confirm_preset_switch(self, combo.currentText()):
            self._show_presets()     # the combo back to the task's preset
            return
        self.set_values({**self.values, **preset, which.key: name})
        self.edited.emit(dict(self.values))

    def _save_preset(self, which: _PresetList | None = None) -> None:
        which = which or self.lists[0]
        presets = which.presets
        current = self.values.get(which.key, "")
        own = [n for n in presets.names() if n not in presets.builtin]
        built_in = set(presets.builtin) | {self._shown(which, n) for n in presets.builtin}
        name = ask_preset_name(self, app_tr("Save preset"), own, current, built_in,
                               which.row.combo.organizer)
        if name is None:
            return
        which.arrangement.place(name, current, presets.names())
        presets.put(name, self.values)
        self.values = {**self.values, which.key: name}
        self._update_enabled()
        self.edited.emit(dict(self.values))

    def _delete_preset(self, which: _PresetList | None = None) -> None:
        which = which or self.lists[0]
        name = which.row.combo.currentData() or ""
        if name not in which.presets.user or not confirm_preset_delete(self, name):
            return
        which.presets.remove(name)
        self._update_enabled()   # the task keeps the name (shown blank) and its values

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        self._update_enabled()

    def _update_enabled(self) -> None:
        shown: set[str] = set()      # the groups with a row that applies
        for parameter in self.parameters:
            label, widget, _get, _put = self.rows[parameter.name]
            applying = applies(parameter, self.values)
            enabled = not self._read_only and applying
            widget.setEnabled(enabled)
            label.setEnabled(enabled)
            if self.hide:
                widget.setVisible(applying)
                label.setVisible(applying)
            if applying:
                shown.add(parameter.group)
        if self.hide:
            for group, section in self.sections.items():
                section.setVisible(group in shown and self._on_page(group))
        if self.paged:
            if self.preset_row is not None:
                self.preset_row.setVisible(self.page == 0)
            self.encode_row.setVisible(self.page == 1)
        for parameter in self.parameters:
            label = self.rows[parameter.name][0]
            text = self.tr_task(parameter.label)
            changed = self.values.get(parameter.name) != self._reference(parameter.name)
            theme.themed_text(label, theme.CHANGED_MARK + text if changed else text)
        self._show_presets()
        self._show_page_titles()

    def _changed(self, *_args) -> None:
        if self._quiet:
            return
        # Keys that are not parameters (the preset's name) stay.
        values = {**self.values, **{name: get() for name, (_l, _w, get, _p) in self.rows.items()}}
        if values == self.values:
            return
        self.values = values
        self._update_enabled()
        self.edited.emit(dict(values))
