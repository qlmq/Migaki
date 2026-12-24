"""Settings pages (in Preferences, under AviSynth: settings.py): General (chapters of new
tasks), plugin folders, the preview's background and the AVS editor's font and colors.

Copied from AvsBatch (``gui/settings_dialog.py``, 2026-12-19) without what the app does
itself: the tools (Preferences > Tools), the output folder, what happens when the output
exists and the work folders.
"""

from __future__ import annotations

import html
import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QFileDialog, QFontComboBox, QFormLayout,
    QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from studio.shell import theme as app_theme

from ..core.settings import Settings
from ..i18n import tr
from studio import icons
from studio.arrangement import Arrangement
from studio.grouped_choice import DARK, LIGHT, GroupedCombo, arranged_items, fill_choices
from studio.widgets import browse_button

from ..core.storage import app_dir

from .widgets import BackgroundPicker, FileDrops, background_name
from .code_editor import (
    COLOR_LABELS, DEFAULT_FONT_SIZE, SAME_AS_APP, THEMES, TRANSLATED_THEMES, CodeEditor,
    EditorStyle, code_font, scheme_colors,
)


def theme_arrangement() -> Arrangement:
    """The categories of the editor's schemes (Organize, as every list of presets);
    before the user arranges them: light, dark."""
    def default(name: str) -> str:
        dark = QColor(THEMES[name]["background"]).lightnessF() < 0.5
        return DARK if dark else LIGHT     # keys: grouped_choice.category_label shows them
    return Arrangement(app_dir() / "editor_theme_groups.json", default)


def theme_items(arrangement: Arrangement | None = None) -> list:
    """The editor's schemes for ``fill_choices``: "Same as the app", then the schemes in
    their categories (at first the light ones and the dark ones, Light / Dark first, then
    by name), each with a swatch (background, text, keywords, strings)."""
    def item(name: str):
        c = THEMES[name]
        return (tr(name) if name in TRANSLATED_THEMES else name, name, False,
                (c["background"], c["text"], c["keyword"], c["string"]))

    names = sorted(THEMES, key=lambda n: (n not in TRANSLATED_THEMES, n.casefold()))
    return arranged_items(arrangement or theme_arrangement(), {n: item(n) for n in names},
                          top=[(tr("Same as the app"), SAME_AS_APP, False)])

SAMPLE = """# A sample script (not saved).
# @input: d2v
# @crop: 8,8,0,0
D2VSource(d2v_path)
/* QTGMC: slow, but good */
QTGMC(Preset="Slower", EdiThreads=8)
w = Width() - crop_left - crop_right
ConvertBits(10, dither=0)
(wav_count > 0) ? AudioDub(last, WAVSource(wav_path)) : last
Trim(trim_start, 0)
"""

def _rows_height(table: QTableWidget, rows: int) -> int:
    """Height for the header and this many rows."""
    return (table.horizontalHeader().sizeHint().height()
            + table.verticalHeader().defaultSectionSize() * rows + 2 * table.frameWidth() + 2)


class SettingsPages(QWidget):
    """The General page; the other pages are its plugins_page, editor_page and
    appearance_page. save() writes them all."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = Settings.load()

        # ---- New tasks
        self.file_chapters = QCheckBox(tr("A chapter at each input file's start (Chapter 01, 02, ...)"))
        self.file_chapters.setChecked(self.settings.file_chapters)
        self.file_chapters.setToolTip(tr("For jobs with several input files; the default of new "
                                         "tasks (each task can change it). Replaces the inputs' "
                                         "own chapters. Matroska and MP4/MOV only."))
        new_box, new_form = self._group(tr("New tasks"),
                                        tr("The settings new AviSynth tasks start with."))
        new_form.addRow(tr("Chapters"), self.file_chapters)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(new_box)
        layout.addStretch(1)
        self.plugins_page = self._autoload_box()
        self.editor_page = self._editor_tab()
        self.appearance_page = self._appearance_tab()

    # ------------------------------------------------------- plugin folders

    def _autoload_box(self) -> QWidget:
        box = QWidget()
        self.autoload = QTableWidget(0, 3)
        self.autoload.setHorizontalHeaderLabels(["Folder", "Subfolders", ""])
        header = self.autoload.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.autoload.verticalHeader().hide()
        self.autoload.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.autoload.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.autoload.itemChanged.connect(lambda _: self._check_autoload())
        for entry in self.settings.autoload_dirs:
            self._add_autoload_row(entry["path"], entry["subfolders"])
        self.autoload.setMinimumHeight(_rows_height(self.autoload, 3))
        FileDrops(self.autoload, self._autoload_dropped, between=True)
        self.autoload_info = QLabel()
        self.autoload_info.setWordWrap(True)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(icons.button_row(box, (
            ("add", tr("Add a folder... (or drop folders on the list)"), self._add_autoload),
            ("delete", tr("Remove"), self._remove_autoload),
            ("up", tr("Move up"), lambda: self._move_autoload(-1)),
            ("down", tr("Move down (added later: searched first)"),
             lambda: self._move_autoload(1)))))
        layout.addWidget(self.autoload, 1)
        layout.addWidget(self.autoload_info)
        self._check_autoload()
        return box

    def _add_autoload_row(self, path: str, subfolders: bool, row: int | None = None):
        row = self.autoload.rowCount() if row is None else row
        self.autoload.blockSignals(True)
        self.autoload.insertRow(row)
        self.autoload.setItem(row, 0, QTableWidgetItem(path))
        check = QTableWidgetItem()
        check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                       | Qt.ItemFlag.ItemIsSelectable)
        check.setCheckState(Qt.CheckState.Checked if subfolders else Qt.CheckState.Unchecked)
        check.setToolTip(tr("Also add every subfolder (hidden ones such as .git are skipped)."))
        self.autoload.setItem(row, 1, check)
        browse = browse_button(None, tr("Choose a folder..."), lambda: self._browse_autoload(
            self.autoload.indexAt(browse.pos()).row()))
        self.autoload.setCellWidget(row, 2, browse)
        self.autoload.blockSignals(False)

    def _autoload_values(self) -> list[dict]:
        values = []
        for row in range(self.autoload.rowCount()):
            path = self.autoload.item(row, 0).text().strip()
            if path:
                values.append({"path": path, "subfolders":
                               self.autoload.item(row, 1).checkState() == Qt.CheckState.Checked})
        return values

    def _browse_autoload(self, row: int):
        if row < 0:
            return
        folder = QFileDialog.getExistingDirectory(self, tr("Plugin folder"),
                                                  self.autoload.item(row, 0).text())
        if folder:
            self.autoload.item(row, 0).setText(str(Path(folder)))

    def _add_autoload(self):
        folder = QFileDialog.getExistingDirectory(self, tr("Plugin folder"))
        if folder:
            self._add_autoload_row(str(Path(folder)), False)
            self.autoload.selectRow(self.autoload.rowCount() - 1)
            self._check_autoload()

    def _autoload_dropped(self, dropped: list[Path], row: int):
        """Folders go in at this row; a plugin or script stands for its folder."""
        def key(path) -> str:
            return os.path.normcase(os.path.normpath(os.path.expandvars(str(path))))
        for path in dropped:
            if not path.is_dir():
                if path.suffix.lower() not in (".avsi", ".avs", ".dll"):
                    continue
                path = path.parent
            known = [key(self.autoload.item(r, 0).text()) for r in range(self.autoload.rowCount())]
            if key(path) in known:
                self.autoload.selectRow(known.index(key(path)))
                continue
            row = min(row, self.autoload.rowCount())
            self._add_autoload_row(str(path), False, row)
            self.autoload.selectRow(row)
            row += 1
        self._check_autoload()

    def _remove_autoload(self):
        row = self.autoload.currentRow()
        if row >= 0:
            self.autoload.removeRow(row)
            self._check_autoload()

    def _move_autoload(self, step: int):
        row = self.autoload.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.autoload.rowCount():
            return
        path = self.autoload.item(row, 0).text()
        subfolders = self.autoload.item(row, 1).checkState() == Qt.CheckState.Checked
        self.autoload.removeRow(row)
        self._add_autoload_row(path, subfolders, target)
        self.autoload.selectRow(target)
        self._check_autoload()

    def _check_autoload(self):
        folders, missing = Settings(autoload_dirs=self._autoload_values()).autoload_folders()
        text = tr("{count} folder(s) are added to every script.").format(count=len(folders)) \
            if folders else tr("No folders: only AviSynth's own plugin folders are used.")
        if missing:
            text += "<br>" + app_theme.span("error", tr("Not found: ") + ", ".join(
                html.escape(m) for m in missing))
        self.autoload_info.setText(text)
        self.autoload_info.setToolTip("\n".join(map(str, folders)))

    # ----------------------------------------------------------------- editor

    def _editor_tab(self) -> QWidget:
        tab = QWidget()
        self.colors = dict(self.settings.editor_colors)   # changed from the scheme
        self.autocomplete = QCheckBox(tr("Suggest names while typing (Ctrl+Space: any time)"))
        self.autocomplete.setChecked(self.settings.editor_autocomplete)
        self.font_family = QFontComboBox()
        self.font_family.setFontFilters(QFontComboBox.FontFilter.MonospacedFonts)
        self.font_family.setCurrentFont(QFont(code_font(DEFAULT_FONT_SIZE,
                                                        self.settings.editor_font).family()))
        self.font_size = QSpinBox()
        self.font_size.setRange(6, 32)
        self.font_size.setSuffix(tr(" pt"))
        self.font_size.setValue(self.settings.editor_font_size or DEFAULT_FONT_SIZE)
        self.theme = GroupedCombo()
        self.theme_arrangement = theme_arrangement()
        self.theme.set_arrangement(self.theme_arrangement, tr("Editor color schemes"))
        self.theme.arranged.connect(lambda: self._fill_themes(self.theme.currentData()))
        self._fill_themes(self.settings.editor_theme)
        reset = QPushButton(tr("Reset colors"))
        reset.setToolTip(tr("Use the scheme's colors (drop the ones changed here)."))
        reset.clicked.connect(self._reset_colors)
        top = QHBoxLayout()
        for widget in (QLabel(tr("Font")), self.font_family, QLabel(tr("Size")), self.font_size,
                       QLabel(tr("Scheme")), self.theme, reset):
            top.addWidget(widget)
        top.addStretch(1)

        colors_box = QGroupBox(tr("Colors (click to change)"))
        grid = QGridLayout(colors_box)
        grid.setVerticalSpacing(2)
        self.color_buttons: dict[str, QPushButton] = {}
        keys = list(COLOR_LABELS)
        half = (len(keys) + 1) // 2
        for index, key in enumerate(keys):
            button = QPushButton()
            button.setFixedSize(84, 22)
            button.clicked.connect(lambda _=False, key=key: self._pick_color(key))
            row, column = index % half, (index // half) * 3
            grid.addWidget(QLabel(tr(COLOR_LABELS[key])), row, column)
            grid.addWidget(button, row, column + 1)
            self.color_buttons[key] = button
        grid.setColumnMinimumWidth(2, 32)    # room between the two columns
        grid.setColumnStretch(4, 1)

        self.sample = CodeEditor(style=self._editor_style())
        self.sample.setPlainText(SAMPLE)
        # Put the cursor after "QTGMC(" so the current line and bracket colors show.
        cursor = self.sample.textCursor()
        cursor.setPosition(SAMPLE.index("QTGMC(") + len("QTGMC("))
        self.sample.setTextCursor(cursor)
        self.sample.setMinimumHeight(170)

        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        self.autocomplete.toggled.connect(self._style_changed)
        layout.addLayout(top)
        layout.addWidget(self.autocomplete)
        layout.addWidget(colors_box)
        layout.addWidget(QLabel(tr("Preview")))
        layout.addWidget(self.sample, 1)
        self.font_family.currentFontChanged.connect(self._style_changed)
        self.font_size.valueChanged.connect(self._style_changed)
        self.theme.currentIndexChanged.connect(self._reset_colors)   # a scheme is a whole set
        # Following the app: its colors may change while this page is open.
        app_theme.notifier.changed.connect(self._style_changed)
        self._style_changed()
        return tab

    def _editor_settings(self) -> Settings:
        return Settings(editor_font=self.font_family.currentFont().family(),
                        editor_font_size=self.font_size.value(),
                        editor_theme=self.theme.currentData(),
                        editor_autocomplete=self.autocomplete.isChecked(),
                        editor_colors=dict(self.colors))

    def _editor_style(self) -> EditorStyle:
        return EditorStyle.from_settings(self._editor_settings())

    def _style_changed(self, *_):
        style = self._editor_style()
        self.sample.apply_style(style)
        for key, button in self.color_buttons.items():
            color = QColor(style.colors[key])
            text = "#000000" if color.lightness() > 140 else "#ffffff"
            changed = key in self.colors
            button.setText(color.name() + (" *" if changed else ""))
            button.setToolTip(tr("Changed from the scheme") if changed else tr("From the scheme"))
            button.setStyleSheet(f"QPushButton {{ background: {color.name()}; color: {text}; "
                                 "border: 1px solid #8a8a8a; border-radius: 3px; }")

    def _pick_color(self, key: str):
        current = QColor(self._editor_style().colors[key])
        color = QColorDialog.getColor(current, self, COLOR_LABELS[key])
        if not color.isValid():
            return
        if color.name() == scheme_colors(self.theme.currentData())[key]:
            self.colors.pop(key, None)
        else:
            self.colors[key] = color.name()
        self._style_changed()

    def _reset_colors(self):
        self.colors.clear()
        self._style_changed()

    def _fill_themes(self, current: str | None) -> None:
        """The schemes in their categories (again after Organize), ``current`` chosen
        (unknown: Same as the app). No signal: the chosen scheme stays the same."""
        fill_choices(self.theme, theme_items(self.theme_arrangement), current)
        if self.theme.currentIndex() < 0:
            self.theme.blockSignals(True)
            self.theme.setCurrentIndex(0)
            self.theme.blockSignals(False)

    # ------------------------------------------------------------------- save

    @staticmethod
    def _group(title: str, hint: str) -> tuple[QGroupBox, QFormLayout]:
        """A titled group: a short gray note, then a form."""
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        note = QLabel(hint)
        note.setWordWrap(True)
        app_theme.muted(note)
        layout.addWidget(note)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        return box, form

    # ------------------------------------------------------------- appearance

    def _appearance_tab(self) -> QWidget:
        """The preview's background (the app's colors are in Preferences > Colors)."""
        tab = QWidget()
        preview_box = QGroupBox(tr("Preview window"))
        preview_row = QHBoxLayout(preview_box)
        self.preview_background = BackgroundPicker(self.settings.preview_background)
        self.preview_background_name = QLabel()
        self.preview_background.changed.connect(self._preview_background_changed)
        self._preview_background_changed(self.preview_background.value)
        preview_row.addWidget(QLabel(tr("Background (default; the preview can switch it)")))
        preview_row.addWidget(self.preview_background)
        preview_row.addWidget(self.preview_background_name)
        preview_row.addStretch(1)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(preview_box)
        layout.addStretch(1)
        return tab

    def _preview_background_changed(self, value: str):
        self.preview_background_name.setText(background_name(value))

    def save(self):
        # Read again: the other settings (the template chosen last, ...) may have changed
        # since the pages were opened; only the pages' own are written.
        settings = self.settings = Settings.load()
        settings.autoload_dirs = self._autoload_values()
        settings.file_chapters = self.file_chapters.isChecked()
        editor = self._editor_settings()
        settings.editor_font = editor.editor_font
        settings.editor_font_size = editor.editor_font_size
        settings.editor_theme = editor.editor_theme
        settings.editor_autocomplete = editor.editor_autocomplete
        settings.editor_colors = editor.editor_colors
        settings.preview_background = self.preview_background.value
        settings.save()
        CodeEditor.refresh_all(self.settings)
