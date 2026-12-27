"""Small widgets shared by the settings panels (sections in AvsBatch's look)."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QPainter, QPalette, QTextDocument, QTextOption,
)
from PySide6.QtWidgets import (
    QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QMenu, QMessageBox, QSizePolicy, QSplitter, QSplitterHandle, QTextEdit,
    QToolButton, QVBoxLayout, QWidget,
)

from studio import icons
from studio.grouped_choice import GroupedCombo, arranged_items, ask_name, built_in_tip, fill_choices
from studio.shell import theme
from studio.shell.i18n import tr


class _WheelPasser(QObject):
    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.Wheel:
            return False
        area = _scroll_area(watched, event)
        if area is not None:   # to the nearest page that can still move that way
            QApplication.sendEvent(area.viewport(), event)
        else:
            event.ignore()     # goes on to the parents
        return True


def _scroll_area(widget: QWidget, event) -> QAbstractScrollArea | None:
    delta = event.angleDelta()
    vertical = abs(delta.y()) >= abs(delta.x())
    step = delta.y() if vertical else delta.x()
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea):
            bar = parent.verticalScrollBar() if vertical else parent.horizontalScrollBar()
            if (step < 0 and bar.value() < bar.maximum()) or (step > 0 and bar.value() > bar.minimum()):
                return parent
        parent = parent.parentWidget()
    return None


def ignore_wheel(page: QWidget) -> None:
    """The wheel scrolls the page also over its number fields and combo boxes,
    instead of changing their values (a field that scrolls under the mouse would
    change). As in AvsBatch's job panel. Call again for fields added later."""
    passer = page.findChild(_WheelPasser, options=Qt.FindChildOption.FindDirectChildrenOnly)
    if passer is None:
        passer = _WheelPasser(page)
    for kind in (QAbstractSpinBox, QComboBox):
        for field in page.findChildren(kind):
            field.removeEventFilter(passer)   # never twice
            field.installEventFilter(passer)


class Section(QWidget):
    """A titled part of the settings, without a frame and not foldable (AvsBatch's
    look): a line down its left edge, in the accent color beside the title and
    pale below it, the title in bold with an optional note after it, and small
    icon buttons at the right end of the title line (``add_button``). The fields
    go in a two-column grid (label, field): ``add_row``; or give ``body`` a layout of
    its own (the AviSynth task's panel)."""

    LINE = 4            # the left edge line (thinner than the job list's state stripe)
    INDENT = 14

    def __init__(self, title: str, parent: QWidget | None = None, note: str = ""):
        super().__init__(parent)
        self._title, self._note, self._note_role = title, note, "muted"
        self.title_room = 0         # kept free at the title line's right end (other buttons)
        self.setAccessibleName(title)
        self._header = self.fontMetrics().height() + 8
        layout = QVBoxLayout(self)
        layout.setContentsMargins(self.INDENT, self._header + 5, 0, 4)
        layout.setSpacing(0)
        self.body = QWidget(self)
        self._grid: QGridLayout | None = None
        layout.addWidget(self.body)
        self.buttons = QWidget(self)
        row = QHBoxLayout(self.buttons)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)

    @property
    def grid(self) -> QGridLayout:
        """The body's two-column grid, made at the first use."""
        if self._grid is None:
            self._grid = QGridLayout(self.body)
            self._grid.setContentsMargins(0, 0, 0, 0)
            self._grid.setColumnStretch(1, 1)
            self._grid.setHorizontalSpacing(12)
        return self._grid

    # -- title ----------------------------------------------------------------------
    def title(self) -> str:
        return self._title

    def header_height(self) -> int:
        return self._header

    def header_width(self, title: str, note: str) -> int:
        """The room a title line with these texts takes."""
        bold = QFont(self.font())
        bold.setBold(True)
        return (self.INDENT + QFontMetrics(bold).horizontalAdvance(title) + 8
                + self.fontMetrics().horizontalAdvance(note))

    def set_title(self, title: str, note: str = "", note_role: str = "muted") -> None:
        """``note_role``: the note's color, a role of the app's colors (shell/theme.py)."""
        self._title, self._note, self._note_role = title, note, note_role
        self.setAccessibleName(title)
        self.update()

    def set_note(self, note: str, role: str = "muted") -> None:
        self.set_title(self._title, note, role)

    def add_button(self, icon_name: str, tooltip: str, slot=None, menu: QMenu | None = None) -> QToolButton:
        """An icon button at the right end of the title line (with a menu: it opens it)."""
        button = icons.tool_button(self.buttons, icon_name, tooltip, slot, menu)
        self.buttons.layout().addWidget(button)
        self._place_buttons()
        return button

    def _place_buttons(self) -> None:
        hint = self.buttons.sizeHint()
        height = min(hint.height(), self._header)
        self.buttons.setGeometry(self.width() - hint.width(), (self._header - height) // 2 + 1,
                                 hint.width(), height)
        self.buttons.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_buttons()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        color = theme.color("accent" if self.isEnabled() else "muted")
        pale = QColor(color)
        pale.setAlpha(70)
        painter.fillRect(0, self._header, self.LINE, self.height() - self._header - 2, pale)
        painter.fillRect(0, 2, self.LINE, self._header - 2, color)
        flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        room = max(self.title_room, self.buttons.width() + 8 if self.buttons.layout().count() else 0)
        rect = QRect(self.INDENT, 0, self.width() - self.INDENT - room, self._header)
        bold = QFont(self.font())
        bold.setBold(True)
        painter.setFont(bold)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.drawText(rect, flags, self._title)
        if self._note:
            rect.setLeft(rect.left() + QFontMetrics(bold).horizontalAdvance(self._title) + 8)
            painter.setFont(self.font())
            painter.setPen(theme.color(self._note_role if self.isEnabled() else "muted"))
            painter.drawText(rect, flags, self.fontMetrics().elidedText(
                self._note, Qt.TextElideMode.ElideRight, max(0, rect.width())))

    # -- fields ---------------------------------------------------------------------
    def add_row(self, label: QWidget | None, field: QWidget, alignment=Qt.AlignmentFlag(0)) -> None:
        row = self.grid.rowCount()
        if label is not None:
            self.grid.addWidget(label, row, 0)
            self.grid.addWidget(field, row, 1, alignment)
        else:
            self.grid.addWidget(field, row, 0, 1, 2, alignment)


def discard(widget: QWidget) -> None:
    """Take a widget out of the window for good. Hidden first: Qt shows a widget added to a
    visible one a moment later, and one taken out before that would come up as a window of
    its own (and take the focus from the app's)."""
    widget.hide()
    widget.setParent(None)
    widget.deleteLater()


class ElidedLabel(QLabel):
    """One line of text cut to the room it gets (it asks for its whole width, and gives
    way when there is less)."""

    def __init__(self, parent: QWidget | None = None,
                 alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft):
        super().__init__(parent)
        self.setAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), self.alignment(), self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, self.width()))


class WrappedText(QTextEdit):
    """Read-only text that takes the width it gets and the height it needs: long names and
    paths, also without spaces, go on in the next line instead of making the window's part
    they are in wider (a QLabel asks for its longest word). It can be selected and copied."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(0)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        """Plain text always (names and errors have any characters)."""
        if text != self.toPlainText():
            self.setPlainText(text)
            self.updateGeometry()

    def heightForWidth(self, width: int) -> int:
        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setDefaultFont(self.font())
        document.setDefaultTextOption(self.document().defaultTextOption())
        document.setPlainText(self.toPlainText())
        document.setTextWidth(max(1, width))
        return round(document.size().height() + 0.499)

    def sizeHint(self) -> QSize:
        widest = max((self.fontMetrics().horizontalAdvance(line)
                      for line in self.toPlainText().split("\n")), default=0) + 2
        return QSize(widest, self.heightForWidth(widest))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.fontMetrics().height())

    def wheelEvent(self, event) -> None:
        event.ignore()          # (all of it shows: the page scrolls)


# -- splitters --------------------------------------------------------------------------
class _GripHandle(QSplitterHandle):
    """A splitter handle that shows it can be dragged: a faint line with a grip in the
    middle, in the accent color while the mouse is over it."""

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setToolTip(tr("Drag to resize"))
        self._ignore_drag = False

    def mousePressEvent(self, event):
        self._ignore_drag = False
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.splitter().foldable:
            self._ignore_drag = True    # the handle moves away from the mouse: no drag
            self.splitter().toggle_fold()

    def mouseMoveEvent(self, event):
        if not self._ignore_drag:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._ignore_drag = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hover = self.underMouse()
        r = QRectF(self.rect())
        vertical = self.orientation() == Qt.Orientation.Vertical   # stacked: a horizontal bar
        line = theme.color("accent" if hover else "border")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(line)
        if vertical:
            painter.drawRect(QRectF(r.left() + 4, r.center().y() - 0.5, r.width() - 8, 1))
            grip = QRectF(r.center().x() - 22, r.center().y() - 2.5, 44, 5)
        else:
            painter.drawRect(QRectF(r.center().x() - 0.5, r.top() + 4, 1, r.height() - 8))
            grip = QRectF(r.center().x() - 2.5, r.center().y() - 22, 5, 44)
        painter.setBrush(theme.color("accent" if hover else "muted"))
        painter.drawRoundedRect(grip, 2.5, 2.5)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class GripSplitter(QSplitter):
    HANDLE = 11         # px

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setHandleWidth(self.HANDLE)
        self.foldable = False
        self._unfolded: list[int] = []      # the sizes to go back to
        self.splitterMoved.connect(self._moved)

    def createHandle(self):
        return _GripHandle(self.orientation(), self)

    # ---- folding one part away, so that the other has all the room

    def set_foldable(self, part: int, tip: str, margin: int = 0):
        """A double click on the handle folds this part (0 or 1) away, and back. margin:
        kept free beside the folded part, where the window's edge would be in the way."""
        self.foldable = True
        self._part, self._margin = part, margin
        self.setCollapsible(part, False)        # only so, not by dragging
        self.handle(1).setToolTip(tr("Drag to resize") + "\n" + tip)

    def folded(self) -> bool:
        return bool(self._unfolded)

    def toggle_fold(self):
        if self.folded():
            sizes = self._unfolded
            self._set_folded([])
            self.setSizes(sizes)
        else:
            self.fold(self.sizes())

    def fold(self, sizes: list[int]):
        """Fold; sizes are the ones to go back to."""
        self._set_folded(sizes)
        self.setSizes([0 if i == self._part else sum(sizes) for i in range(2)])

    def unfolded_sizes(self) -> str:
        """The sizes to go back to, to be saved with ``saveState`` ("" = not folded)."""
        return " ".join(map(str, self._unfolded))

    def restore_fold(self, saved):
        """After ``restoreState``: folded as it was (``unfolded_sizes``)."""
        self.setHandleWidth(self.HANDLE)        # (the state of another version has its own)
        sizes = [int(part) for part in str(saved or "").split() if part.isdigit()]
        if len(sizes) == 2 and sum(sizes):
            self.fold(sizes)

    def _set_folded(self, sizes: list[int]):
        self._unfolded = sizes
        self.setCollapsible(self._part, bool(sizes))
        margins = [0, 0, 0, 0]
        if sizes and self._margin:
            side = self._part * 2 + (self.orientation() == Qt.Orientation.Vertical)
            margins[side] = self._margin
        self.setContentsMargins(*margins)

    def _moved(self, *_):
        if self.folded() and self.sizes()[self._part] > 0:       # dragged open
            self._set_folded([])


# -- path fields ------------------------------------------------------------------------
def browse_button(parent: QWidget | None, tooltip: str, slot=None) -> QToolButton:
    """The "..." button that opens a file or folder dialog (every path field's)."""
    button = QToolButton(parent)
    button.setText("...")
    button.setToolTip(tooltip)
    button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
    if slot is not None:
        button.clicked.connect(lambda _checked=False: slot())
    return button


def with_browse(edit: QWidget, button: QToolButton, parent: QWidget | None = None) -> QWidget:
    """A path field and its "..." button on one line."""
    holder = QWidget(parent if parent is not None else edit.parentWidget())
    line = QHBoxLayout(holder)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(2)
    line.addWidget(edit, 1)
    button.setParent(holder)
    line.addWidget(button)
    return holder


# -- settings pages ---------------------------------------------------------------------
PAGE_MARGIN = 6         # around a settings page's sections


def section_spacing(page: QWidget) -> int:
    """Between a page's sections (and its preset row): a line of its text (2026-12-20;
    AvsBatch's 10 px looked crowded)."""
    return QFontMetrics(page.font()).lineSpacing()


def align_labels(sections, labels) -> None:
    """One label column width for these sections: the widest label with room for the mark of
    a changed value (``theme.CHANGED_MARK``), so the fields of every section start at the same
    place and do not move when a mark comes or goes. Call it before a label gets its mark."""
    width = max((label.fontMetrics().horizontalAdvance("\u25cf " + label.text())
                 for label in labels), default=0)
    for section in sections:
        section.grid.setColumnMinimumWidth(0, width)


def page_layout(page: QWidget) -> QVBoxLayout:
    """The layout of a settings page that holds sections, the same on every task's page
    (the input / output pages too), so their titles are in the same place."""
    layout = QVBoxLayout(page)
    layout.setContentsMargins(PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN)
    layout.setSpacing(section_spacing(page))
    return layout


# -- preset rows ------------------------------------------------------------------------
class PresetRow(QWidget):
    """A preset's row, the same on every page: [label] combo [save] [delete]. Built-in
    presets have a padlock; delete is disabled for them (``set_state``). Choosing in the
    combo emits ``chosen``; the buttons ``save`` and ``delete``. ``fill`` can put headings
    (``PresetHeading``: categories, ``grouped_choice.arranged_items``) between the presets
    and a swatch of each preset's colors before it. The combo is a ``GroupedCombo``: its
    list is a panel of the categories and their presets; ``set_arrangement`` lets the user
    arrange them (the owner fills the row again on ``combo.arranged``)."""

    chosen = Signal()
    save = Signal()
    delete = Signal()

    def __init__(self, parent: QWidget | None, label: str, tooltip: str = "",
                 save_tip: str = "", delete_tip: str = ""):
        # The texts of a task's settings unless given (the colors page has its own).
        tooltip = tooltip or tr("Choosing a preset sets the settings below")
        save_tip = save_tip or tr("Save these settings as a preset...")
        delete_tip = delete_tip or tr("Delete this preset")
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.label = QLabel(label, self) if label else None
        if self.label is not None:
            row.addWidget(self.label)
            row.addSpacing(6)
        self.combo = GroupedCombo(self)
        self._icon_size = self.combo.iconSize()
        self.combo.setMinimumWidth(200)
        self.combo.setToolTip(tooltip + "\n" + built_in_tip())
        self.combo.activated.connect(lambda _index: self.chosen.emit())
        row.addWidget(self.combo)
        self.save_button = icons.tool_button(self, "save_as", save_tip, self.save.emit)
        self.delete_button = icons.tool_button(self, "delete", delete_tip, self.delete.emit)
        row.addWidget(self.save_button)
        row.addWidget(self.delete_button)
        row.addStretch(1)

    def fill(self, items, current, unusable: dict[str, str] | None = None) -> None:
        """items: as ``fill_choices``, with a padlock on the built-in ones; ``unusable``: those
        the task cannot use (name -> what they need), greyed out. Does not emit ``chosen``."""
        self.combo.setIconSize(self._icon_size)
        fill_choices(self.combo, items, current, icons.icon("lock", self))
        for name, needs in (unusable or {}).items():
            row = self.combo.findData(name)
            if row >= 0:
                self.combo.model().item(row).setFlags(Qt.ItemFlag.NoItemFlags)
                self.combo.setItemData(row, tr("This task cannot use it: {needs}").format(
                    needs=needs), Qt.ItemDataRole.ToolTipRole)

    def set_arrangement(self, arrangement, title: str) -> None:
        self.combo.set_arrangement(arrangement, title)

    def set_state(self, editable: bool, deletable: bool, savable: bool = True) -> None:
        self.combo.setEnabled(editable)
        self.save_button.setEnabled(editable and savable)
        self.delete_button.setEnabled(editable and deletable)


def confirm_preset_switch(parent: QWidget, name: str) -> bool:
    """Ask before a preset replaces settings changed from the current one (only then: the
    caller knows whether they were changed). True: go ahead."""
    return QMessageBox.question(parent, tr("Apply preset"), tr(
        "The settings were changed from their preset. Overwrite them with \"{name}\"?").format(
        name=name)) == QMessageBox.StandardButton.Yes


def confirm_preset_delete(parent: QWidget, name: str) -> bool:
    """Ask before deleting one of the user's presets of a task's settings. True: delete."""
    return QMessageBox.question(parent, tr("Delete preset"), tr(
        "Delete the preset {name}? Tasks that use it keep their settings.").format(
        name=name)) == QMessageBox.StandardButton.Yes


def ask_preset_name(parent: QWidget, title: str, own: list[str], current: str,
                    built_in, organizer=None) -> str | None:
    """The name to save a preset under: one of the user's own (``own``, replaced after
    asking; picked from the same panel as the preset lists, in the categories of the
    preset list's ``organizer``, with its Organize button) or a new one; a built-in name
    is refused. None: canceled."""
    choices = {name: (name, name, False) for name in own}

    def items() -> list:
        return arranged_items(organizer.arrangement, choices) if organizer is not None \
            else list(choices.values())
    name = ask_name(parent, title, tr("Name:"), items(), current if current in own else None,
                    organizer=organizer, refresh=items)
    if name is None:
        return None
    if name in built_in:
        QMessageBox.warning(parent, title,
                            tr("{name} is a built-in preset; choose another name.").format(name=name))
        return None
    if name in own and QMessageBox.question(
            parent, title, tr("Replace the preset {name}?").format(name=name)) \
            != QMessageBox.StandardButton.Yes:
        return None
    return name
