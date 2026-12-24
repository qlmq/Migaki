"""The app's colors: a scheme of named colors (roles), from a preset (built-in Light
and Dark, or one saved in Preferences) with some colors changed (Preferences >
Colors). Stored in ``data/colors.json``.

``apply`` sets them for every window at once: the Qt palette, the style sheets set
with ``themed`` (``@role`` stands for a color), the widgets that paint with
``color(role)`` and whoever listens to ``notifier.changed`` (e.g. a task's code
editor). A widget's colors therefore come from here, never written in its code:
``themed(label, "color: @muted;")``, ``color("accent")``.
"""

from __future__ import annotations

import re

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication, QFrame, QProxyStyle, QScrollArea, QScrollBar, QStyle, QWidget,
)

from studio.data_files import read_json, write_json
from studio.paths import data_dir
from studio.shell.color_presets import PRESETS as _SCHEMES

# The roles, in the order Preferences lists them: (group, [(key, English label), ...]).
ROLE_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Window and controls", (
        ("window", "Window background"),
        ("text", "Text"),
        ("muted", "Secondary text (notes, disabled)"),
        ("base", "Input fields and lists"),
        ("alternate_base", "Alternate rows, help boxes"),
        ("button", "Buttons"),
        ("button_text", "Button text"),
        ("border", "Borders and lines"),
        ("icon", "Icons"),
    )),
    ("Selection and highlight", (
        ("selection", "Selected item"),
        ("selection_text", "Selected item text"),
        ("accent", "Accent (section bars, progress)"),
        ("hover", "Under the mouse"),
        ("link", "Links"),
    )),
    ("Status", (
        ("info", "Information, running"),
        ("success", "Success, done"),
        ("warning", "Warnings"),
        ("error", "Errors"),
        ("changed", "Changed values (●)"),
        ("waiting", "Waiting jobs"),
        ("canceled", "Canceled jobs"),
        ("skipped", "Skipped jobs"),
    )),
)
ROLES: dict[str, str] = {key: label for _, roles in ROLE_GROUPS for key, label in roles}

LIGHT, DARK = "Light", "Dark"
BUILT_IN: dict[str, dict[str, str]] = {
    LIGHT: {
        "window": "#f0f0f0", "text": "#1f1f1f", "muted": "#6f6f6f", "base": "#ffffff",
        "alternate_base": "#f6f6f6", "button": "#f7f7f7", "button_text": "#1f1f1f",
        "border": "#b9b9b9", "icon": "#303030",
        "selection": "#2c7bd0", "selection_text": "#ffffff", "accent": "#2c7bd0",
        "hover": "#e2edf9", "link": "#1a62b8",
        "info": "#1565c0", "success": "#2e7d32", "warning": "#e66a00", "error": "#c62828",
        "changed": "#e67e22", "waiting": "#9e9e9e", "canceled": "#8d6e63",
        "skipped": "#8e7cc3",
    },
    DARK: {
        "window": "#262626", "text": "#e4e4e4", "muted": "#9b9b9b", "base": "#1b1b1b",
        "alternate_base": "#2e2e2e", "button": "#313131", "button_text": "#e4e4e4",
        "border": "#4d4d4d", "icon": "#d6d6d6",
        "selection": "#2f66a8", "selection_text": "#ffffff", "accent": "#4b97e6",
        "hover": "#33404e", "link": "#6db3ff",
        "info": "#64a7f0", "success": "#69bb6d", "warning": "#ffa245", "error": "#f05a57",
        "changed": "#ffab52", "waiting": "#8c8c8c", "canceled": "#b09186",
        "skipped": "#a593d6",
    },
    **_SCHEMES,    # Fluent, Nord, Catppuccin, ... (shell/color_presets.py)
}
TRANSLATED_PRESETS = (LIGHT, DARK)   # the others are the schemes' own names
DEFAULT_PRESET = LIGHT

_ROLE_REF = re.compile(r"@([a-z_]+)")
_STYLE_PROPERTY = "themeStyle"   # a widget's style sheet with @role, set by themed()
_TEXT_PROPERTY = "themeText"     # a label's rich text with @role, set by themed_text()


class _Notifier(QObject):
    changed = Signal()      # after apply: the colors are new


notifier = _Notifier()
_colors: dict[str, str] = dict(BUILT_IN[DEFAULT_PRESET])
_preset: str | None = DEFAULT_PRESET


# -- the scheme ------------------------------------------------------------------------
class Scheme:
    """What colors.json holds: the preset chosen, the colors changed from it, and the
    user's own presets (complete sets)."""

    def __init__(self, preset: str = DEFAULT_PRESET, changed: dict[str, str] | None = None,
                 presets: dict[str, dict[str, str]] | None = None):
        self.preset = preset
        self.changed = dict(changed or {})
        self.presets = {name: dict(colors) for name, colors in (presets or {}).items()}

    def copy(self) -> Scheme:
        return Scheme(self.preset, self.changed, self.presets)

    def preset_names(self) -> list[str]:
        return list(BUILT_IN) + sorted((n for n in self.presets if n not in BUILT_IN),
                                       key=str.lower)

    def preset_colors(self, name: str | None = None) -> dict[str, str]:
        """A preset's colors, complete (a role it lacks: the Light preset's)."""
        name = self.preset if name is None else name
        colors = dict(BUILT_IN[LIGHT])
        colors.update(BUILT_IN.get(name) or self.presets.get(name) or {})
        return colors

    def colors(self) -> dict[str, str]:
        colors = self.preset_colors()
        colors.update(self.changed)
        return colors

    def to_json(self) -> dict:
        return {"preset": self.preset, "changed": self.changed, "presets": self.presets}

    @classmethod
    def from_json(cls, data) -> Scheme:
        """Unknown roles and colors that are not colors are dropped."""
        def colors_of(value) -> dict[str, str]:
            if not isinstance(value, dict):
                return {}
            return {k: str(v).lower() for k, v in value.items()
                    if k in ROLES and isinstance(v, str) and QColor.isValidColorName(v)}

        data = data if isinstance(data, dict) else {}
        saved = data.get("presets")
        presets = {str(name): colors_of(colors) for name, colors in saved.items()
                   if str(name) not in BUILT_IN} if isinstance(saved, dict) else {}
        preset = str(data.get("preset") or DEFAULT_PRESET)
        if preset not in BUILT_IN and preset not in presets:
            preset = DEFAULT_PRESET
        return cls(preset, colors_of(data.get("changed")), presets)


def scheme_file():
    return data_dir() / "colors.json"


def load() -> Scheme:
    """A file that does not parse is set aside (data_files); colors that are not
    colors are dropped (Scheme.from_json)."""
    return Scheme.from_json(read_json(scheme_file(), {}))


def save(scheme: Scheme) -> None:
    write_json(scheme_file(), scheme.to_json())


# -- reading the colors in use ----------------------------------------------------------
def hex_color(role: str) -> str:
    return _colors[role]


def color(role: str) -> QColor:
    return QColor(_colors[role])


def current() -> dict[str, str]:
    return dict(_colors)


def current_preset() -> str | None:
    """The preset the colors in use come from (also one tried in Preferences > Colors);
    None: colors applied without one."""
    return _preset


def is_dark(colors: dict[str, str] | None = None) -> bool:
    """Whether these colors (default: the ones in use) are a dark scheme."""
    return QColor((colors or _colors)["window"]).lightnessF() < 0.5


def overlay(alpha: float, role: str = "text") -> str:
    """A see-through ``role`` color for a style sheet (hover / pressed on the window)."""
    c = color(role)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha})"


def fill(template: str) -> str:
    """``template`` with each @role replaced by its color."""
    return _ROLE_REF.sub(lambda m: _colors.get(m.group(1), m.group(0)), template)


def span(role: str, text: str) -> str:
    """Rich text: ``text`` (already escaped) in a role's color."""
    return f"<span style='color:{_colors[role]}'>{text}</span>"


def themed(widget: QWidget, style: str) -> None:
    """Set ``widget``'s style sheet from ``style`` with @role colors, kept up to date."""
    widget.setProperty(_STYLE_PROPERTY, style)
    widget.setStyleSheet(fill(style))


def muted(widget: QWidget) -> None:
    """Secondary text: notes, hints."""
    themed(widget, "color: @muted;")


def themed_text(label, text: str) -> None:
    """Set a label's rich text from ``text`` with @role colors, kept up to date."""
    label.setProperty(_TEXT_PROPERTY, text)
    label.setText(fill(text))


class _EdgedScrollBar(QScrollBar):
    """Fusion draws a scroll bar's edge lines only on the content's side and at its
    start, and leaves the outer side and the far end to the scroll area's frame;
    without a frame the bar looks cut open there. This bar draws those lines too."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        color = self.palette().color(QPalette.ColorRole.Window).darker(140)   # Fusion's outline
        color.setAlpha(180)
        painter.setPen(color)
        rect = self.rect()
        painter.drawLine(rect.topRight(), rect.bottomRight())     # right
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())   # bottom


def frameless(area: QScrollArea) -> None:
    """A scroll area without a frame, its scroll bars drawn closed. It keeps its own
    background (the window color), which sets it apart from a tab it is in (Fusion
    paints a tab lighter): what scrolls out of sight is then visibly cut at its edge.
    Call before using its scroll bars."""
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setVerticalScrollBar(_EdgedScrollBar(Qt.Orientation.Vertical, area))
    area.setHorizontalScrollBar(_EdgedScrollBar(Qt.Orientation.Horizontal, area))


# Before the label of a value that differs from its preset or default (for ``themed_text``).
CHANGED_MARK = "<span style='color:@changed'>●</span> "


# -- applying ---------------------------------------------------------------------------
def palette_of(colors: dict[str, str]) -> QPalette:
    c = {key: QColor(value) for key, value in colors.items()}
    palette = QPalette(c["button"], c["window"])   # derives light / mid / dark from them
    roles = QPalette.ColorRole
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive,
                  QPalette.ColorGroup.Disabled):
        disabled = group == QPalette.ColorGroup.Disabled
        text = c["muted"] if disabled else c["text"]
        palette.setColor(group, roles.Window, c["window"])
        palette.setColor(group, roles.WindowText, text)
        palette.setColor(group, roles.Base, c["window"] if disabled else c["base"])
        palette.setColor(group, roles.AlternateBase, c["alternate_base"])
        palette.setColor(group, roles.Text, text)
        palette.setColor(group, roles.PlaceholderText, c["muted"])
        palette.setColor(group, roles.Button, c["button"])
        palette.setColor(group, roles.ButtonText, c["muted"] if disabled else c["button_text"])
        palette.setColor(group, roles.ToolTipBase, c["base"])
        palette.setColor(group, roles.ToolTipText, c["text"])
        palette.setColor(group, roles.Mid, c["border"])
        palette.setColor(group, roles.Highlight, c["border"] if disabled else c["selection"])
        palette.setColor(group, roles.HighlightedText, c["selection_text"])
        palette.setColor(group, roles.Link, c["link"])
        palette.setColor(group, roles.LinkVisited, c["link"])
        palette.setColor(group, roles.BrightText, c["error"])
        if hasattr(roles, "Accent"):   # Qt 6.6+
            palette.setColor(group, roles.Accent, c["accent"])
    return palette


def apply(colors: dict[str, str] | Scheme, preset: str | None = None) -> None:
    """Use these colors in every window from now on (also the ones open). ``preset``: the
    preset they come from (a Scheme's own; ``current_preset``)."""
    global _colors, _preset
    if isinstance(colors, Scheme):
        preset = colors.preset
        colors = colors.colors()
    new = dict(BUILT_IN[LIGHT])
    new.update(colors)
    _colors = new
    _preset = preset
    app = QApplication.instance()
    if app is None:
        return
    app.setPalette(palette_of(new))
    for widget in app.allWidgets():
        style = widget.property(_STYLE_PROPERTY)
        if style:
            widget.setStyleSheet(fill(style))
        elif widget.styleSheet():
            widget.setStyleSheet(widget.styleSheet())   # palette(...) in it: read again
        text = widget.property(_TEXT_PROPERTY)
        if text and hasattr(widget, "setText"):
            widget.setText(fill(text))
        widget.update()
    notifier.changed.emit()


# -- the slider style ------------------------------------------------------------------
class _JumpStyle(QProxyStyle):
    """Fusion, but a left click on a slider's groove moves the slider there."""

    def __init__(self):
        super().__init__("Fusion")

    def styleHint(self, hint, option=None, widget=None, return_data=None) -> int:
        if hint == QStyle.StyleHint.SH_Slider_AbsoluteSetButtons:
            return Qt.MouseButton.LeftButton.value
        return super().styleHint(hint, option, widget, return_data)


def jump_on_click(slider) -> None:
    """Make a left click on ``slider``'s groove move it there, as Windows' own style
    does (AvsBatch's preview relies on it); Fusion, the app's style, moves it a page
    at a time. Only for this slider: the app's style stays plain Fusion (a proxy
    style for the whole app draws some widgets differently, e.g. tool buttons)."""
    style = _JumpStyle()
    style.setParent(slider)    # kept alive with the slider
    slider.setStyle(style)
