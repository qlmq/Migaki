"""The encode task's page: the video's settings, the page the upscalers have too
(``params.ParameterEditor`` with the app's shared encoding presets), then an audio section
with its own preset row (choose, save, delete) above the preset's settings, which can be
changed for the job (● marks those that differ from the preset; right-click the label to
restore). The audio presets are this task's (``data/tasks/avisynth/presets.json``).
As the super-resolution task's page, the sections scroll in their own area. Rows
that do not apply (the audio settings without audio, the levels of the other
normalization) are hidden, as in the other tasks (read-only too).
The audio presets are read through ``PresetStore.current()`` (read again when the file
changed); saving and deleting load the file afresh."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QLabel, QLineEdit, QMenu, QMessageBox, QScrollArea, QVBoxLayout,
    QWidget,
)

from studio.grouped_choice import arranged_items, preset_arrangement
from studio.shell import theme
from studio.taskkit.base import TaskEditor
from studio.taskkit.encode_presets import KEY
from studio.taskkit.params import ParameterEditor
from studio.widgets import (
    PresetRow, Section, align_labels, ask_preset_name, confirm_preset_delete,
    confirm_preset_switch, page_layout,
)

from .core.presets import NORMALIZE_LOUDNESS, NORMALIZE_NONE, NORMALIZE_PEAK, PresetStore
from .core.settings import Settings
from .core.storage import app_dir
from .encode import AUDIO_TYPES, PARAMETERS, audio_differs, audio_of, audio_values

AUDIO_KEYS = set(AUDIO_TYPES) - {"audio_preset"}


class EncodeEditor(TaskEditor):
    fills_height = True    # its own scroll area

    def __init__(self, task_type, parent: QWidget | None = None):
        super().__init__(parent)
        self.tr = tr = task_type.tr   # the task folder's translation (shadows QObject.tr)
        self.task_type = task_type
        self.values: dict = task_type.default_values()
        self.read_only = False
        self.labels: dict[str, QLabel] = {}          # the audio's
        self.label_texts: dict[str, str] = {}
        self.arrangement = preset_arrangement(
            app_dir() / "audio_preset_groups.json",
            {p.name for p in PresetStore.current().audio() if p.builtin})

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body = QWidget()
        layout = page_layout(body)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        theme.frameless(scroll)
        outer.addWidget(scroll, 1)

        # -- video ------------------------------------------------------------------
        self.video = ParameterEditor(PARAMETERS, tr, body, hide=True,
                                     encodings=task_type.encodings)
        self.video.layout().setContentsMargins(0, 0, 0, 0)      # (the page has them)
        self.video.edited.connect(self._video_edited)
        self.video.encode_row.chosen.connect(self._encoding_chosen)
        layout.addWidget(self.video)

        # -- audio ------------------------------------------------------------------
        audio = Section(tr("Audio"), self)
        layout.addWidget(audio)
        # (Its label in the section's label column, as the rows below.)
        row = self.preset_row = PresetRow(audio.body, "")
        row.chosen.connect(self._apply_preset)
        row.save.connect(self._save_preset)
        row.delete.connect(self._delete_preset)
        row.set_arrangement(self.arrangement, tr("Audio presets"))
        row.combo.arranged.connect(self.refresh)
        audio.add_row(QLabel(tr("Preset"), audio.body), row)
        self.audio_args = QLineEdit(audio.body)
        self.audio_args.setToolTip(tr("ffmpeg's audio options. {ch} is the number of channels "
                                      "and {sr} the sample rate, e.g. -b:a {64*ch}k"))
        self.audio_args.editingFinished.connect(
            lambda: self._set("audio_args", self.audio_args.text().strip()))
        self._row(audio, "audio_args", tr("ffmpeg options"), self.audio_args)
        self.normalize = QComboBox(audio.body)
        for mode, text in ((NORMALIZE_NONE, tr("None")),
                           (NORMALIZE_LOUDNESS, tr("Loudness (EBU R128)")),
                           (NORMALIZE_PEAK, tr("Peak"))):
            self.normalize.addItem(text, mode)
        self.normalize.activated.connect(
            lambda _i: self._set("normalize", self.normalize.currentData()))
        self._row(audio, "normalize", tr("Normalization"), self.normalize, stretch=False)
        self.spins: dict[str, QDoubleSpinBox] = {}
        for key, label, suffix, low, high in (
                ("lufs", tr("Target loudness"), " LUFS", -70.0, 0.0),
                ("true_peak", tr("True peak limit"), " dBTP", -20.0, 0.0),
                ("peak_db", tr("Peak"), " dBFS", -40.0, 0.0)):
            spin = QDoubleSpinBox(audio.body)
            spin.setRange(low, high)
            spin.setDecimals(1)
            spin.setSingleStep(0.5)
            spin.setSuffix(suffix)
            # At each change, as the other tasks' number fields (the wheel does not change it).
            spin.valueChanged.connect(lambda value, k=key: self._set(k, round(value, 2)))
            self._row(audio, key, label, spin, stretch=False)
            self.spins[key] = spin
        layout.addStretch(1)
        align_labels((*self.video.sections.values(), audio), (
            *(label for label, *_ in self.video.rows.values()), *self.labels.values()))
        self.refresh()

    # -- building -------------------------------------------------------------------
    def _row(self, section: Section, key: str, text: str, field: QWidget,
             stretch: bool = True) -> None:
        label = QLabel(text, section.body)
        label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        label.customContextMenuRequested.connect(
            lambda pos, k=key, lab=label: self._label_menu(k, lab, pos))
        self.labels[key] = label
        self.label_texts[key] = text
        if stretch:
            section.add_row(label, field)
        else:
            section.add_row(label, field, Qt.AlignmentFlag.AlignLeft)

    # -- TaskEditor -----------------------------------------------------------------
    def set_values(self, values: dict) -> None:
        self.values = self.task_type.full_values(values)
        self.refresh()

    def set_read_only(self, read_only: bool) -> None:
        self.read_only = read_only
        self.video.set_read_only(read_only)
        self.refresh()

    # -- showing --------------------------------------------------------------------
    def refresh(self) -> None:
        store = PresetStore.current()
        values = self.values
        editable = not self.read_only
        self.video.set_values(values)
        self._fill(store)
        if not self.audio_args.hasFocus():
            self.audio_args.setText(values.get("audio_args", ""))
        self.normalize.setCurrentIndex(max(0, self.normalize.findData(values.get("normalize"))))
        for key, spin in self.spins.items():
            if not spin.hasFocus():
                spin.blockSignals(True)     # (a value out of its range is not an edit)
                spin.setValue(float(values.get(key, 0.0)))
                spin.blockSignals(False)

        has_audio = bool(values.get("audio_preset"))
        mode = values.get("normalize")
        applies = {key: has_audio for key in AUDIO_KEYS}
        applies["lufs"] = applies["true_peak"] = has_audio and mode == NORMALIZE_LOUDNESS
        applies["peak_db"] = has_audio and mode == NORMALIZE_PEAK
        widgets = {"audio_args": self.audio_args, "normalize": self.normalize, **self.spins}
        changed = audio_differs(values, store)
        for key, widget in widgets.items():
            label = self.labels[key]
            for part in (widget, label):
                part.setEnabled(editable and applies[key])
                part.setVisible(applies[key])
            text = self.label_texts[key]
            theme.themed_text(label, theme.CHANGED_MARK + text
                              if key in changed else text)
        preset = store.find_audio(values.get("audio_preset", ""))
        self.preset_row.set_state(editable, preset is not None and not preset.builtin)

    def _fill(self, store: PresetStore) -> None:
        """The audio presets, "(no audio)" (in no category) above them."""
        current = self.values.get("audio_preset", "")
        items = {p.name: (p.name, p.name, p.builtin) for p in store.audio()}
        top = [(self.tr("(no audio)"), "", False)]
        if current and current not in items:   # no longer saved: its name, as the job has it
            top.append((current + "  " + self.tr("(not saved)"), current, False))
        self.preset_row.fill(arranged_items(self.arrangement, items, top), current)

    # -- edits ----------------------------------------------------------------------
    def _video_edited(self, values: dict) -> None:
        self.values = dict(values)          # (the audio's as they were given to it)
        self.edited.emit(dict(self.values))

    def _encoding_chosen(self) -> None:
        """After an encoding preset was applied: new tasks start with it."""
        name = self.video.encode_row.combo.currentData()
        if name and not self.read_only and self.values.get(KEY) == name:
            settings = Settings.load()
            settings.default_video = name
            settings.save()

    def _set(self, key: str, value) -> None:
        if self.read_only or self.values.get(key) == value:
            return
        self.values[key] = value
        self._emit()

    def _emit(self) -> None:
        self.refresh()
        self.edited.emit(dict(self.values))

    def _label_menu(self, key: str, label: QLabel, pos) -> None:
        store = PresetStore.current()
        name = self.values.get("audio_preset", "")
        found = store.find_audio(name) if name else None
        preset = audio_values(found) if found else None
        menu = QMenu(self)
        action = menu.addAction(self.tr("Restore the preset value"))
        action.setEnabled(not self.read_only and preset is not None
                          and preset.get(key) != self.values.get(key))
        if menu.exec(label.mapToGlobal(pos)) is action and preset is not None:
            self._set(key, preset[key])

    # -- audio presets --------------------------------------------------------------
    def _apply_preset(self) -> None:
        store = PresetStore.current()
        name = self.preset_row.combo.currentData()
        if self.read_only:
            self.refresh()
            return
        # Ask only when the switch would discard settings changed from their preset.
        if audio_differs(self.values, store) and not confirm_preset_switch(
                self, name or self.tr("(no audio)")):
            self.refresh()
            return
        settings = Settings.load()
        self.values |= audio_values(store.find_audio(name) if name else None, keep=self.values)
        settings.default_audio = name
        settings.save()        # new tasks start with the presets chosen last (as in AvsBatch)
        self._emit()

    def _save_preset(self) -> None:
        tr = self.tr
        store = PresetStore()
        current = self.values.get("audio_preset", "")
        if not current and QMessageBox.question(
                self, tr("Save preset"), tr("Save these audio settings as a preset (it then "
                                            "includes audio)?")) != QMessageBox.StandardButton.Yes:
            return
        items = store.user_audio
        names = [p.name for p in items]
        name = ask_preset_name(self, tr("Save preset"), names, current,
                               {p.name for p in store.audio() if p.builtin},
                               self.preset_row.combo.organizer)
        if name is None:
            return
        self.arrangement.place(name, current, [p.name for p in store.audio()])
        preset = audio_of({**self.values, "audio_preset": name})
        if name in names:
            items[names.index(name)] = preset
        else:
            items.append(preset)
        store.save()
        self.values["audio_preset"] = name
        self._emit()

    def _delete_preset(self) -> None:
        store = PresetStore()
        name = self.values.get("audio_preset", "")
        items = store.user_audio
        names = [p.name for p in items]
        if self.read_only or name not in names:
            return
        if not confirm_preset_delete(self, name):
            return
        del items[names.index(name)]
        store.save()
        self.refresh()
