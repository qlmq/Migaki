"""Icons drawn from the Windows icon font (Segoe Fluent Icons): AvsBatch's
(gui/icons.py, copied 2026-12-19), for the toolbar and the settings' buttons.

The glyphs match the title bar's caption buttons. An icon is drawn when shown, in
the app's colors of the moment (shell/theme.py: "icon", "muted" when disabled), so
it follows a change of colors. Without the font (older Windows), the Qt style's
standard icons are used.
"""

from __future__ import annotations

import functools

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (
    QFont, QFontDatabase, QFontMetricsF, QIcon, QIconEngine, QPainter, QPalette, QPixmap,
)
from PySide6.QtWidgets import (
    QHBoxLayout, QMenu, QProxyStyle, QStyle, QStyleOptionToolButton, QToolButton, QWidget,
)

from studio.shell import theme

SIZE = 16

# name: (glyph, color role or None for "icon", fallback standard pixmap)
GLYPHS = {
    "add": ("\ue710", None, QStyle.StandardPixmap.SP_FileDialogNewFolder),
    "start": ("\uf5b0", "success", QStyle.StandardPixmap.SP_MediaPlay),
    "stop": ("\uee95", "error", QStyle.StandardPixmap.SP_MediaStop),
    "preview": ("\ue890", None, QStyle.StandardPixmap.SP_FileDialogContentsView),
    "presets": ("\ue9e9", None, QStyle.StandardPixmap.SP_FileDialogListView),
    # Toolbar.
    "remove": ("\ue711", None, QStyle.StandardPixmap.SP_DialogCloseButton),
    "requeue": ("\ue72c", None, QStyle.StandardPixmap.SP_BrowserReload),
    "skip": ("\ue893", None, QStyle.StandardPixmap.SP_MediaSkipForward),
    "new": ("\ue7c3", None, QStyle.StandardPixmap.SP_FileIcon),
    "settings": ("\ue713", None, QStyle.StandardPixmap.SP_FileDialogDetailedView),
    # The empty job list.
    "video": ("\ue714", "muted", QStyle.StandardPixmap.SP_FileIcon),
    # List buttons (templates, presets).
    "variables": ("\ue943", None, QStyle.StandardPixmap.SP_FileDialogInfoView),
    "duplicate": ("\ue8c8", None, QStyle.StandardPixmap.SP_FileDialogNewFolder),
    "rename": ("\ue8ac", None, QStyle.StandardPixmap.SP_FileDialogDetailedView),
    "delete": ("\ue74d", None, QStyle.StandardPixmap.SP_TrashIcon),
    "undo": ("\ue7a7", None, QStyle.StandardPixmap.SP_ArrowBack),
    "save_as": ("\ue792", None, QStyle.StandardPixmap.SP_DialogSaveButton),
    "save": ("\ue74e", None, QStyle.StandardPixmap.SP_DialogSaveButton),
    "lock": ("\ue72e", "muted", QStyle.StandardPixmap.SP_MessageBoxInformation),
    "up": ("\ue74a", None, QStyle.StandardPixmap.SP_ArrowUp),
    "down": ("\ue74b", None, QStyle.StandardPixmap.SP_ArrowDown),
    # Organize dialog: to another category, by name.
    "move_to": ("\ue8de", None, QStyle.StandardPixmap.SP_DirLinkIcon),
    "sort": ("\ue8cb", None, QStyle.StandardPixmap.SP_FileDialogListView),
}
# Glyphs that fill their square, where the others leave a margin: drawn smaller.
SCALES = {"requeue": 0.875}


@functools.cache
def font_family() -> str | None:
    """The icon font's family; None without it (older Windows). Also the title bar's."""
    families = set(QFontDatabase.families())
    return next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in families), None)


class _GlyphEngine(QIconEngine):
    """A glyph of the icon font, drawn in a theme color when the icon is shown."""

    def __init__(self, family: str, glyph: str, role: str, scale: float = 1.0):
        super().__init__()
        self.family, self.glyph, self.role, self.scale = family, glyph, role, scale

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        font = QFont(self.family)
        font.setPixelSize(max(1, round(min(rect.width(), rect.height()) * self.scale)))
        painter.setFont(font)
        painter.setPen(theme.color("muted" if mode == QIcon.Mode.Disabled else self.role))
        painter.drawText(QRectF(rect), Qt.AlignmentFlag.AlignCenter, self.glyph)
        painter.restore()

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        return self.scaledPixmap(size, mode, state, 1.0)

    def scaledPixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State,
                     scale: float) -> QPixmap:
        pixmap = QPixmap(size * scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, pixmap.rect(), mode, state)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        return pixmap

    def clone(self) -> QIconEngine:
        return _GlyphEngine(self.family, self.glyph, self.role, self.scale)


class _BesideTextStyle(QProxyStyle):
    """Fusion's tool button label (icon beside text), but the icon centred on the text as it
    looks (half the cap height above the baseline; Japanese text's ink centre is about the
    same) instead of on the text's line, which puts the text about 1 px below the icon, and
    ``GAP`` more pixels between them. A button with a menu arrow beside it (Remove ▾) ends
    ``MENU_PULL`` pixels sooner after its text, so the arrow sits by its text instead of
    halfway to the next button, and ``MENU_TAIL`` pixels of space follow the arrow."""

    GAP = 2
    MENU_PULL = 6
    MENU_TAIL = 6

    def __init__(self):
        super().__init__("Fusion")

    @staticmethod
    def _ours(option) -> bool:
        return (isinstance(option, QStyleOptionToolButton)
                and option.toolButtonStyle == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
                and bool(option.text) and not option.icon.isNull()
                and not option.features & QStyleOptionToolButton.ToolButtonFeature.Arrow)

    @classmethod
    def _with_menu(cls, option) -> bool:
        return cls._ours(option) and bool(
            option.features & QStyleOptionToolButton.ToolButtonFeature.MenuButtonPopup)

    def sizeFromContents(self, contents, option, size, widget=None):
        result = super().sizeFromContents(contents, option, size, widget)
        if contents == QStyle.ContentsType.CT_ToolButton and self._ours(option):
            extra = self.GAP
            if self._with_menu(option):
                extra += self.MENU_TAIL - self.MENU_PULL
            result.setWidth(result.width() + extra)
        return result

    def subControlRect(self, control, option, sub_control, widget=None):
        rect = super().subControlRect(control, option, sub_control, widget)
        if control != QStyle.ComplexControl.CC_ToolButton or not self._with_menu(option):
            return rect
        # Fusion puts the arrow at the right edge: leave the tail free after it.
        if sub_control == QStyle.SubControl.SC_ToolButtonMenu:
            return rect.translated(-self.MENU_TAIL, 0)
        if sub_control == QStyle.SubControl.SC_ToolButton:
            return rect.adjusted(0, 0, -self.MENU_TAIL, 0)
        return rect

    def drawControl(self, element, option, painter, widget=None):
        if element != QStyle.ControlElement.CE_ToolButtonLabel or not self._ours(option):
            super().drawControl(element, option, painter, widget)
            return
        rect = QRect(option.rect)
        shift_x = shift_y = 0
        if option.state & (QStyle.StateFlag.State_Sunken | QStyle.StateFlag.State_On):
            shift_x = self.pixelMetric(QStyle.PixelMetric.PM_ButtonShiftHorizontal, option, widget)
            shift_y = self.pixelMetric(QStyle.PixelMetric.PM_ButtonShiftVertical, option, widget)
        if not option.state & QStyle.StateFlag.State_Enabled:
            mode = QIcon.Mode.Disabled
        elif option.state & QStyle.StateFlag.State_MouseOver and \
                option.state & QStyle.StateFlag.State_AutoRaise:
            mode = QIcon.Mode.Active
        else:
            mode = QIcon.Mode.Normal
        state = QIcon.State.On if option.state & QStyle.StateFlag.State_On else QIcon.State.Off
        scale = painter.device().devicePixelRatioF() if painter.device() else 1.0
        size = option.iconSize.boundedTo(rect.size())
        pixmap = option.icon.pixmap(size, scale, mode, state)
        width = pixmap.width() / pixmap.devicePixelRatio()
        height = pixmap.height() / pixmap.devicePixelRatio()
        painter.setFont(option.font)
        metrics = QFontMetricsF(option.font)
        # Where the text's baseline goes when drawn vertically centred in the rect.
        baseline = rect.top() + (rect.height() - metrics.height()) / 2 + metrics.ascent()
        centre = baseline - metrics.capHeight() / 2
        icon_area = QRect(rect.left(), rect.top(), int(width) + 4, rect.height())  # Fusion's
        x = icon_area.left() + (icon_area.width() - width) / 2 + shift_x
        y = round((centre - height / 2 + shift_y) * scale) / scale  # on the device grid
        painter.drawPixmap(QPointF(round(x * scale) / scale, y), pixmap)
        text_area = rect.adjusted(icon_area.width() + self.GAP, 0, 0, 0)
        text_area.translate(shift_x, shift_y)
        alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | \
            Qt.TextFlag.TextShowMnemonic
        if not self.styleHint(QStyle.StyleHint.SH_UnderlineShortcut, option, widget):
            alignment |= Qt.TextFlag.TextHideMnemonic
        self.drawItemText(painter, text_area, int(alignment), option.palette,
                          bool(option.state & QStyle.StateFlag.State_Enabled), option.text,
                          QPalette.ColorRole.ButtonText)


def text_beside_icon(buttons) -> None:
    """Give tool buttons that show their text beside the icon the style that lines the two
    up (``_BesideTextStyle``); one style for all of them, kept alive by the first."""
    buttons = list(buttons)
    if not buttons:
        return
    style = _BesideTextStyle()
    style.setParent(buttons[0])
    for button in buttons:
        button.setStyle(style)


def icon(name: str, widget: QWidget) -> QIcon:
    glyph, role, fallback = GLYPHS[name]
    family = font_family()
    if family is None:
        return widget.style().standardIcon(fallback)
    return QIcon(_GlyphEngine(family, glyph, role or "icon", SCALES.get(name, 1.0)))


def tool_button(parent: QWidget | None, name: str, tooltip: str, slot=None,
                menu: QMenu | None = None) -> QToolButton:
    """A small icon-only button (lists, section titles, the settings tab): with a menu,
    a click opens it."""
    button = QToolButton(parent)
    button.setIcon(icon(name, button))
    button.setIconSize(QSize(SIZE, SIZE))
    button.setAutoRaise(True)
    button.setToolTip(tooltip)
    if menu is not None:
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    if slot is not None:
        button.clicked.connect(lambda _checked=False: slot())
    return button


def button_row(parent: QWidget, buttons) -> QHBoxLayout:
    """A row of small icon-only buttons: buttons = [(icon name, tooltip, slot), ...]. The
    buttons are the row's first widgets (``row.itemAt(i).widget()``), then a stretch."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(2)
    for name, tip, slot in buttons:
        row.addWidget(tool_button(parent, name, tip, slot))
    row.addStretch(1)
    return row
