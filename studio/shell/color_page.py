"""Preferences > Colors: the app's colors (shell/theme.py).

A preset (built-in Light / Dark, or one saved here) and the colors changed from it:
a swatch per role picks one, a changed one has ● before its name (right-click the
name to restore it). Every change shows at once in every window; ``save`` keeps it
(OK), ``revert`` puts the saved colors back (Cancel).

The preset list: a panel of categories and their presets (``grouped_choice``), each
with a swatch of its colors. Until the user arranges them (``color_groups.json``): the
light schemes, the dark ones (Light / Dark first, then by name) and the user's own. While
the panel is open, the preset under the mouse or the arrow keys shows in every window
after ``PREVIEW_DELAY_MS``; closing it without choosing (Esc) puts the colors back.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QGridLayout, QGroupBox, QLabel, QMenu, QMessageBox, QPushButton, QVBoxLayout,
    QWidget,
)

from studio.arrangement import Arrangement
from studio.grouped_choice import DARK, LIGHT, OWN, arranged_items
from studio.paths import data_dir
from studio.shell import theme
from studio.shell.i18n import tr
from studio.widgets import PresetRow, ask_preset_name

PREVIEW_DELAY_MS = 150   # resting on a preset this long shows it (applying takes a moment)


def color_arrangement() -> Arrangement:
    """The categories of the color presets; before the user arranges them: light, dark,
    the user's own."""
    def default(name: str) -> str:
        if name not in theme.BUILT_IN:
            return OWN
        return DARK if theme.is_dark(theme.BUILT_IN[name]) else LIGHT
    return Arrangement(data_dir() / "color_groups.json", default)


class ColorPage(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.saved = theme.load()
        self.scheme = self.saved.copy()
        self.labels: dict[str, QLabel] = {}
        self.swatches: dict[str, QPushButton] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.preset_row = PresetRow(self, tr("Preset"), tr("Choosing a preset sets every color"),
                                    tr("Save these colors as a preset..."), tr("Delete this preset"))
        self.preset_row.chosen.connect(self._preset_chosen)
        self.preset_row.save.connect(self._save_preset)
        self.preset_row.delete.connect(self._delete_preset)
        self.preset = self.preset_row.combo
        self.arrangement = color_arrangement()
        self.preset_row.set_arrangement(self.arrangement, tr("Color presets"))
        self.preset.arranged.connect(self._fill_presets)
        self.delete_button = self.preset_row.delete_button
        layout.addWidget(self.preset_row)
        self._previewing = False
        self._preview_name: str | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(PREVIEW_DELAY_MS)
        self._preview_timer.timeout.connect(self._show_preview)
        self.preset.highlighted.connect(self._preview_soon)
        self.preset_row.combo.popup_hidden.connect(self._end_preview)

        # A group per kind of color, its roles in two columns; the same column widths
        # in every group, so the swatches line up.
        grids: list[QGridLayout] = []
        for group_title, roles in theme.ROLE_GROUPS:
            box = QGroupBox(tr(group_title), self)
            grid = QGridLayout(box)
            grid.setVerticalSpacing(4)
            grid.setHorizontalSpacing(10)
            half = (len(roles) + 1) // 2
            for index, (key, label_text) in enumerate(roles):
                label = QLabel(box)
                label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                label.customContextMenuRequested.connect(
                    lambda pos, k=key: self._label_menu(k, pos))
                swatch = QPushButton(box)
                swatch.setFixedSize(92, 22)
                swatch.clicked.connect(lambda _=False, k=key: self._pick(k))
                swatch.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                swatch.customContextMenuRequested.connect(
                    lambda pos, k=key: self._label_menu(k, pos, self.swatches[k]))
                row_index, column = index % half, (index // half) * 3
                grid.addWidget(label, row_index, column)
                grid.addWidget(swatch, row_index, column + 1)
                self.labels[key] = label
                self.swatches[key] = swatch
                label.setProperty("roleText", tr(label_text))
            grid.setColumnMinimumWidth(2, 28)    # room between the two columns
            grid.setColumnStretch(5, 1)
            grids.append(grid)
            layout.addWidget(box)
        layout.addStretch(1)
        self._fill_presets()
        self._show()
        width = max(label.sizeHint().width() for label in self.labels.values()) + 6
        for grid in grids:
            grid.setColumnMinimumWidth(0, width)
            grid.setColumnMinimumWidth(3, width)

    # -- showing ------------------------------------------------------------------------
    def _fill_presets(self) -> None:
        def item(name: str):
            colors = self.scheme.preset_colors(name)
            return (tr(name) if name in theme.TRANSLATED_PRESETS else name, name,
                    name in theme.BUILT_IN,
                    (colors["window"], colors["text"], colors["selection"], colors["accent"]))

        self.preset_row.fill(arranged_items(self.arrangement, {n: item(n) for n in self._names()}),
                             self.scheme.preset)
        self.preset_row.set_state(True, self.scheme.preset not in theme.BUILT_IN)

    def _names(self) -> list[str]:
        """Every preset in the order the default categories keep: the light ones, the dark
        ones (Light / Dark first, then by name), the user's own."""
        def order(name: str):
            return (theme.is_dark(theme.BUILT_IN[name]), name not in theme.TRANSLATED_PRESETS,
                    name.casefold())
        own = [n for n in self.scheme.preset_names() if n not in theme.BUILT_IN]
        return sorted(theme.BUILT_IN, key=order) + own

    def _show(self) -> None:
        colors = self.scheme.colors()
        for key, swatch in self.swatches.items():
            color = QColor(colors[key])
            changed = key in self.scheme.changed
            text = "#000000" if color.lightness() > 140 else "#ffffff"
            swatch.setText(color.name())
            swatch.setToolTip(tr("Changed from the preset") if changed else tr("From the preset"))
            # The swatch shows its own color, not the theme's.
            swatch.setStyleSheet(f"QPushButton {{ background: {color.name()}; color: {text}; "
                                 "border: 1px solid #808080; border-radius: 3px; }")
            label = self.labels[key]
            name = label.property("roleText")
            theme.themed_text(label, theme.CHANGED_MARK + name
                              if changed else name)

    def _changed(self) -> None:
        """Show the colors here and in every window now (kept or not on OK / Cancel)."""
        theme.apply(self.scheme)
        self._show()

    # -- trying a preset while the list is open -----------------------------------------
    def _preview_soon(self, index: int) -> None:
        self._preview_name = self.preset.itemData(index)
        self._preview_timer.start()

    def _show_preview(self) -> None:
        name = self._preview_name
        if name is None or not self.preset.popup_visible():
            return
        colors = self.scheme.colors() if name == self.scheme.preset \
            else self.scheme.preset_colors(name)
        if colors != theme.current():
            theme.apply(colors, name)
            self._previewing = True

    def _end_preview(self) -> None:
        """The list closed: the colors back as they were (a choice comes after this)."""
        self._preview_timer.stop()
        if self._previewing:
            self._previewing = False
            theme.apply(self.scheme)

    # -- editing ------------------------------------------------------------------------
    def _pick(self, key: str) -> None:
        current = QColor(self.scheme.colors()[key])
        color = QColorDialog.getColor(current, self, tr(theme.ROLES[key]))
        if not color.isValid():
            return
        if color.name() == self.scheme.preset_colors()[key]:
            self.scheme.changed.pop(key, None)
        else:
            self.scheme.changed[key] = color.name()
        self._changed()

    def _label_menu(self, key: str, pos, widget: QWidget | None = None) -> None:
        widget = widget or self.labels[key]
        menu = QMenu(self)
        restore = menu.addAction(tr("Restore the preset's color"))
        restore.setEnabled(key in self.scheme.changed)
        if menu.exec(widget.mapToGlobal(pos)) is restore:
            self.scheme.changed.pop(key, None)
            self._changed()

    def _preset_chosen(self) -> None:
        name = self.preset.currentData()
        if name == self.scheme.preset and not self.scheme.changed:
            return
        if self.scheme.changed and QMessageBox.question(
                self, tr("Colors"), tr("Choosing a preset drops the {count} colors changed "
                                       "here. Choose it?").format(count=len(self.scheme.changed))
        ) != QMessageBox.StandardButton.Yes:
            self.preset.setCurrentIndex(self.preset.findData(self.scheme.preset))
            return
        self.scheme.preset = name
        self.scheme.changed = {}
        self.delete_button.setEnabled(name not in theme.BUILT_IN)
        self._changed()

    def _save_preset(self) -> None:
        name = ask_preset_name(self, tr("Save the colors"), list(self.scheme.presets),
                               self.scheme.preset,
                               set(theme.BUILT_IN) | {tr(n) for n in theme.TRANSLATED_PRESETS},
                               self.preset.organizer)
        if name is None:
            return
        self.arrangement.place(name, self.scheme.preset, self._names())
        self.scheme.presets[name] = self.scheme.colors()
        self.scheme.preset = name
        self.scheme.changed = {}
        self._fill_presets()
        self._changed()

    def _delete_preset(self) -> None:
        name = self.scheme.preset
        if name in theme.BUILT_IN or QMessageBox.question(
                self, tr("Colors"), tr("Delete the preset {name}?").format(name=name)
        ) != QMessageBox.StandardButton.Yes:
            return
        # The colors stay as they are: changes from the Light preset.
        colors = self.scheme.colors()
        del self.scheme.presets[name]
        self.scheme.preset = theme.DEFAULT_PRESET
        base = self.scheme.preset_colors()
        self.scheme.changed = {k: v for k, v in colors.items() if base.get(k) != v}
        self._fill_presets()
        self._changed()

    # -- OK / Cancel ----------------------------------------------------------------------
    def save(self) -> None:
        if self.scheme.to_json() != self.saved.to_json():
            theme.save(self.scheme)
            self.saved = self.scheme.copy()

    def revert(self) -> None:
        if theme.current() != self.saved.colors():
            theme.apply(self.saved)
