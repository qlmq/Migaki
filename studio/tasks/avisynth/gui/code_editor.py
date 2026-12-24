"""A small code editor for AviSynth scripts: line numbers, highlighting, bracket matching."""

from __future__ import annotations

import re
import weakref
from dataclasses import dataclass

import shiboken6

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QPainter, QPalette, QSyntaxHighlighter, QTextCharFormat,
    QTextCursor, QTextFormat,
)
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget

from studio.shell import theme as app_theme

from ..core.settings import Settings
from ..core import completion
from .completer import Completer
from .editor_schemes import SCHEMES

# Words of the AviSynth language (case-insensitive, as AviSynth is).
KEYWORDS = {"function", "global", "return", "if", "else", "while", "for", "try", "catch",
            "true", "false", "yes", "no", "last", "__end__"}
# Variables the AviSynth task puts in front of the script.
VARIABLES = set(completion.VARIABLES)
VARIABLE_RE = re.compile(r"(wav_path|input_path)_\d+$")

IDENT = re.compile(r"[A-Za-z_]\w*")
NUMBER = re.compile(r"\$[0-9A-Fa-f]+|\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+")
DIRECTIVE = re.compile(r"#\s*@[\w-]+\s*:")

NORMAL, BLOCK_C, BLOCK_B, TRIPLE = 0, 1, 2, 3   # what a line ends inside
# A block's state is that mode plus 4 x the parentheses still open (calls over several lines).


# Color schemes. "background" .. "selection" color the editor, the rest the script's words.
THEMES: dict[str, dict[str, str]] = {
    "Light": {
        "background": "#ffffff", "text": "#1f1f1f", "line_numbers_bg": "#f3f3f3",
        "line_numbers": "#9a9a9a", "current_line_number": "#202020", "current_line": "#eef4fc",
        "selection": "#add6ff", "bracket_match": "#c8e6c9", "bracket_bad": "#ffcdd2",
        "comment": "#3f8f3f", "directive": "#a020c0", "string": "#a31515", "number": "#09865a",
        "keyword": "#0033cc", "function": "#7a4a00", "argument": "#6a3fb0",
        "variable": "#0070a0", "operator": "#606060",
    },
    "Dark": {
        "background": "#1e1e1e", "text": "#d4d4d4", "line_numbers_bg": "#1e1e1e",
        "line_numbers": "#6e7681", "current_line_number": "#c6c6c6", "current_line": "#2a2d2e",
        "selection": "#264f78", "bracket_match": "#2f5a3a", "bracket_bad": "#6b2b2b",
        "comment": "#6a9955", "directive": "#c586c0", "string": "#ce9178", "number": "#b5cea8",
        "keyword": "#569cd6", "function": "#dcdcaa", "argument": "#9cdcfe",
        "variable": "#4fc1ff", "operator": "#a0a0a0",
    },
}
THEMES.update(SCHEMES)   # one per app color preset after Light and Dark, under its name
TRANSLATED_THEMES = ("Light", "Dark")   # the others are the schemes' own names
DEFAULT_THEME = "Light"
SAME_AS_APP = ""     # editor_theme: the scheme of the app's color preset (Preferences > Colors)


def scheme_name(editor_theme: str) -> str | None:
    """The scheme used for a setting: "" follows the app's preset (also one being tried in
    Preferences > Colors). None: the app's preset has no scheme (one of the user's own)."""
    if editor_theme in THEMES:
        return editor_theme
    preset = app_theme.current_preset()
    return preset if preset in THEMES else None


def scheme_colors(editor_theme: str) -> dict[str, str]:
    """The colors of the scheme a setting uses (without the colors changed here)."""
    name = scheme_name(editor_theme)
    return dict(THEMES[name]) if name else from_app_colors()


def _luminance(name: str) -> float:
    def channel(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    c = QColor(name)
    return 0.2126 * channel(c.redF()) + 0.7152 * channel(c.greenF()) + 0.0722 * channel(c.blueF())


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _mix(a: str, b: str, t: float) -> str:
    x, y = QColor(a), QColor(b)
    return QColor(round(x.red() + (y.red() - x.red()) * t), round(x.green() + (y.green() - x.green()) * t),
                  round(x.blue() + (y.blue() - x.blue()) * t)).name()


def from_app_colors() -> dict[str, str]:
    """For an app preset of the user's own: the Light or Dark scheme's word colors on the
    app's background, text, notes and selection; a word too faint there moved toward the
    text, a selection the text cannot be read on toward the background."""
    app = app_theme.current()
    colors = dict(THEMES["Dark" if app_theme.is_dark() else "Light"])
    bg, text = app["base"], app["text"]
    colors.update(background=bg, text=text, line_numbers_bg=bg, line_numbers=app["muted"],
                  current_line_number=text, current_line=app["hover"],
                  selection=_mix(bg, app["selection"], 0.5))
    for key in ("comment", "directive", "string", "number", "keyword", "function", "argument",
                "variable", "operator"):
        for _ in range(10):
            if _contrast(colors[key], bg) >= 3.0:
                break
            colors[key] = _mix(colors[key], text, 0.15)
    for _ in range(10):
        if _contrast(text, colors["selection"]) >= 4.0:
            break
        colors["selection"] = _mix(colors["selection"], bg, 0.2)
    return colors
# The colors one can change, with their labels (Preferences > AviSynth > Editor).
COLOR_LABELS = {
    "background": "Background", "text": "Text", "line_numbers_bg": "Line number area",
    "line_numbers": "Line numbers", "current_line_number": "Current line number",
    "current_line": "Current line", "selection": "Selection",
    "bracket_match": "Matching bracket", "bracket_bad": "Unmatched bracket, error line",
    "comment": "Comments", "directive": "Directives (# @input: ...)", "string": "Strings",
    "number": "Numbers", "keyword": "Keywords", "function": "Function names",
    "argument": "Named arguments", "variable": "Template variables",
    "operator": "Operators (? : \\)",
}
TOKEN_FONT = {"comment": (False, True), "directive": (True, False), "keyword": (True, False),
              "variable": (True, False)}   # bold, italic
DEFAULT_FONT_SIZE = 10


@dataclass
class EditorStyle:
    font: QFont
    colors: dict[str, str]
    autocomplete: bool = True

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> EditorStyle:
        settings = settings or Settings.load()
        colors = scheme_colors(settings.editor_theme)
        colors.update({k: v for k, v in settings.editor_colors.items()
                       if k in colors and QColor.isValidColorName(v)})
        return cls(code_font(settings.editor_font_size or DEFAULT_FONT_SIZE,
                             settings.editor_font), colors, settings.editor_autocomplete)


def _token_formats(colors: dict[str, str]) -> dict[str, QTextCharFormat]:
    formats = {}
    for key in ("comment", "directive", "string", "number", "keyword", "function", "variable",
                "argument", "operator"):
        f = QTextCharFormat()
        f.setForeground(QColor(colors[key]))
        bold, italic = TOKEN_FONT.get(key, (False, False))
        if bold:
            f.setFontWeight(QFont.Weight.Bold)
        if italic:
            f.setFontItalic(True)
        formats[key] = f
    value = QTextCharFormat()
    value.setForeground(QColor(colors["directive"]))
    formats["directive_value"] = value
    return formats


class AvsHighlighter(QSyntaxHighlighter):
    def __init__(self, document, colors: dict[str, str] | None = None):
        super().__init__(document)
        self.styles = _token_formats(colors or THEMES[DEFAULT_THEME])

    def set_colors(self, colors: dict[str, str]):
        self.styles = _token_formats(colors)
        self.rehighlight()

    def highlightBlock(self, text: str):  # noqa: C901 - a small hand-written lexer
        n = len(text)
        previous = max(self.previousBlockState(), 0)
        state, depth = previous & 3, previous >> 2   # depth: open parentheses (name=value)
        start = 0      # where the current multi-line token began on this line
        i = 0

        def close(token: str, style: str) -> int:
            end = text.find(token, i)
            stop = n if end < 0 else end + len(token)
            self.setFormat(start, stop - start, self.styles[style])
            return stop if end >= 0 else -1

        while i <= n:
            if state == BLOCK_C:
                end = close("*/", "comment")
            elif state == BLOCK_B:
                end = close("*]", "comment")
            elif state == TRIPLE:
                end = close('"""', "string")
            else:
                end = None
            if end is not None:
                if end < 0:
                    self.setCurrentBlockState(state | depth << 2)
                    return
                i, state = end, NORMAL
                continue
            if i >= n:
                break
            c = text[i]
            if text.startswith("/*", i) or text.startswith("[*", i):
                state = BLOCK_C if c == "/" else BLOCK_B
                start, i = i, i + 2
                continue
            if text.startswith('"""', i):
                state, start, i = TRIPLE, i, i + 3
                continue
            if c == "#":
                m = DIRECTIVE.match(text, i)
                if m:
                    self.setFormat(i, m.end() - i, self.styles["directive"])
                    self.setFormat(m.end(), n - m.end(), self.styles["directive_value"])
                else:
                    self.setFormat(i, n - i, self.styles["comment"])
                break
            if c == '"':
                end = text.find('"', i + 1)
                stop = n if end < 0 else end + 1
                self.setFormat(i, stop - i, self.styles["string"])
                i = stop
                continue
            m = NUMBER.match(text, i)
            if m and (c != "$" or len(m.group()) > 1):
                self.setFormat(i, m.end() - i, self.styles["number"])
                i = m.end()
                continue
            m = IDENT.match(text, i)
            if m:
                word = m.group()
                rest = text[m.end():].lstrip()
                if word.lower() == "__end__":
                    self.setFormat(i, n - i, self.styles["comment"])
                    break
                if word.lower() in KEYWORDS:
                    style = "keyword"
                elif word in VARIABLES or VARIABLE_RE.match(word):
                    style = "variable"
                elif rest.startswith("("):
                    style = "function"
                elif depth > 0 and rest.startswith("=") and not rest.startswith("=="):
                    style = "argument"
                else:
                    style = None
                if style:
                    self.setFormat(i, m.end() - i, self.styles[style])
                i = m.end()
                continue
            if c == "(":
                depth += 1
            elif c == ")":
                depth = max(depth - 1, 0)
            elif c in "\\?:":
                self.setFormat(i, 1, self.styles["operator"])
            i += 1
        self.setCurrentBlockState(NORMAL | min(depth, 1000) << 2)


class _LineNumbers(QWidget):
    def __init__(self, editor: CodeEditor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.editor.line_number_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_line_numbers(event)


def code_font(size: int = DEFAULT_FONT_SIZE, family: str = "") -> QFont:
    """The editor font: family if installed, else Cascadia Mono, Consolas or the system's."""
    families = QFontDatabase.families()
    for name in (family, "Cascadia Mono", "Consolas"):
        if name and name in families:
            font = QFont(name)
            break
    else:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPointSize(size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


class CodeEditor(QPlainTextEdit):
    """Plain-text editor with line numbers, AviSynth highlighting and editing helpers:
    Enter keeps the indent, Tab / Shift+Tab indent the selected lines, Ctrl+/ toggles
    '#' comments, the bracket at the cursor is matched, and names are completed
    (completer.context tells the template's kind and the job's parameters)."""

    INDENT = "    "

    _instances: weakref.WeakSet = weakref.WeakSet()

    def __init__(self, parent=None, style: EditorStyle | None = None):
        super().__init__(parent)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.colors = dict(THEMES[DEFAULT_THEME])
        self.error_line: int | None = None      # marked red (counted from 1)
        self.highlighter = AvsHighlighter(self.document())
        self.numbers = _LineNumbers(self)
        self.completer = Completer(self)
        self.apply_style(style or EditorStyle.from_settings())
        CodeEditor._instances.add(self)
        self.blockCountChanged.connect(self._update_margin)
        self.updateRequest.connect(self._update_numbers)
        self.cursorPositionChanged.connect(self._update_selections)
        self._update_margin()
        self._update_selections()

    # ---- style ------------------------------------------------------------------------

    def apply_style(self, style: EditorStyle):
        self.colors = dict(style.colors)
        self.completer.automatic = style.autocomplete
        self.setFont(style.font)
        self.numbers.setFont(style.font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        palette = self.palette()
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive,
                      QPalette.ColorGroup.Disabled):
            palette.setColor(group, QPalette.ColorRole.Base, QColor(self.colors["background"]))
            palette.setColor(group, QPalette.ColorRole.Text, QColor(self.colors["text"]))
            palette.setColor(group, QPalette.ColorRole.Highlight, QColor(self.colors["selection"]))
            palette.setColor(group, QPalette.ColorRole.HighlightedText, QColor(self.colors["text"]))
        self.setPalette(palette)
        self.highlighter.set_colors(self.colors)
        self._update_margin()
        self.resizeEvent(None)
        self._update_selections()

    @classmethod
    def refresh_all(cls, settings: Settings | None = None):
        """Settings changed: restyle every open editor."""
        style = EditorStyle.from_settings(settings)
        for editor in list(cls._instances):
            if shiboken6.isValid(editor):   # a closed dialog's editor may be gone
                editor.apply_style(style)
            else:
                cls._instances.discard(editor)

    # ---- line numbers ----------------------------------------------------------------

    def line_number_width(self) -> int:
        digits = max(3, len(str(self.blockCount())))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_margin(self, *_):
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _update_numbers(self, rect: QRect, dy: int):
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_margin()

    def resizeEvent(self, event):
        if event is not None:
            super().resizeEvent(event)
        r = self.contentsRect()
        self.numbers.setGeometry(QRect(r.left(), r.top(), self.line_number_width(), r.height()))

    def paint_line_numbers(self, event):
        painter = QPainter(self.numbers)
        painter.fillRect(event.rect(), QColor(self.colors["line_numbers_bg"]))
        painter.setFont(self.font())
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        current = self.textCursor().blockNumber()
        width = self.numbers.width() - 6
        height = self.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.setPen(QColor(self.colors["current_line_number" if number == current
                                                  else "line_numbers"]))
                painter.drawText(0, top, width, height, Qt.AlignmentFlag.AlignRight,
                                 str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1

    # ---- current line and bracket matching ----------------------------------------------

    def _update_selections(self):
        if not hasattr(self, "numbers"):   # called while still being built
            return
        selections = []
        hint = self.document().isEmpty() and self.placeholderText()    # (the line would hide it)
        if not self.isReadOnly() and self.isEnabled() and not hint:
            line = QTextEdit.ExtraSelection()
            line.format.setBackground(QColor(self.colors["current_line"]))
            line.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            line.cursor = self.textCursor()
            line.cursor.clearSelection()
            selections.append(line)
        if self.error_line:
            block = self.document().findBlockByNumber(self.error_line - 1)
            if block.isValid():
                error = QTextEdit.ExtraSelection()
                # The scheme's mark for a wrong bracket: readable under its text colors.
                error.format.setBackground(QColor(self.colors["bracket_bad"]))
                error.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
                error.cursor = QTextCursor(block)
                selections.append(error)
        selections += self._bracket_selections()
        self.setExtraSelections(selections)
        self.numbers.update()

    def mark_error(self, line: int | None, move: bool = True):
        """Mark a line (counted from 1) as the one with the error, and go to it."""
        self.error_line = line
        block = self.document().findBlockByNumber(line - 1) if line else None
        if move and block is not None and block.isValid():
            self.setTextCursor(QTextCursor(block))
            self.centerCursor()
        self._update_selections()

    def _bracket_selections(self) -> list:
        text = self.toPlainText()
        pos = self.textCursor().position()
        pairs = {"(": ")", "[": "]", "{": "}"}
        closing = {v: k for k, v in pairs.items()}
        for at in (pos, pos - 1):
            if 0 <= at < len(text) and (text[at] in pairs or text[at] in closing):
                break
        else:
            return []
        char = text[at]
        step, target = (1, pairs[char]) if char in pairs else (-1, closing[char])
        level, j = 0, at
        while 0 <= j < len(text):
            if text[j] == char:
                level += 1
            elif text[j] == target:
                level -= 1
                if level == 0:
                    match = self.colors["bracket_match"]
                    return [self._mark(at, match), self._mark(j, match)]
            j += step
        return [self._mark(at, self.colors["bracket_bad"])]   # unmatched

    def _mark(self, position: int, color: str):
        selection = QTextEdit.ExtraSelection()
        selection.format.setBackground(QColor(color))
        selection.cursor = QTextCursor(self.document())
        selection.cursor.setPosition(position)
        selection.cursor.movePosition(QTextCursor.MoveOperation.NextCharacter,
                                      QTextCursor.MoveMode.KeepAnchor)
        return selection

    def setReadOnly(self, read_only: bool):
        super().setReadOnly(read_only)
        self._update_selections()

    def changeEvent(self, event):
        super().changeEvent(event)
        self._update_selections()

    # ---- editing helpers --------------------------------------------------------------

    def keyPressEvent(self, event):
        if self.isReadOnly():
            return super().keyPressEvent(event)
        if self.completer.key(event):
            return
        self._edit_key(event)
        self.completer.typed(event)

    def _edit_key(self, event):
        key, mods = event.key(), event.modifiers()
        plain = not mods & ~Qt.KeyboardModifier.KeypadModifier
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and plain:
            line = self.textCursor().block().text()
            indent = line[:len(line) - len(line.lstrip(" \t"))]
            self.textCursor().insertText("\n" + indent)
            self.ensureCursorVisible()
            return
        if key == Qt.Key.Key_Tab and self.textCursor().hasSelection():
            return self._indent_lines(+1)
        if key == Qt.Key.Key_Backtab:
            return self._indent_lines(-1)
        if key == Qt.Key.Key_Slash and mods == Qt.KeyboardModifier.ControlModifier:
            return self._toggle_comment()
        super().keyPressEvent(event)

    def _selected_blocks(self):
        cursor = self.textCursor()
        doc = self.document()
        first = doc.findBlock(cursor.selectionStart())
        last = doc.findBlock(max(cursor.selectionEnd() - (1 if cursor.hasSelection() else 0),
                                 cursor.selectionStart()))
        blocks, block = [], first
        while block.isValid():
            blocks.append(block)
            if block == last:
                break
            block = block.next()
        return blocks

    def _edit_lines(self, change):
        """Apply change(text) -> text to each selected line, as one undo step."""
        blocks = self._selected_blocks()
        cursor = self.textCursor()
        cursor.beginEditBlock()
        for block in blocks:
            new = change(block.text())
            if new != block.text():
                c = QTextCursor(block)
                c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                c.insertText(new)
        cursor.endEditBlock()
        # Keep the changed lines selected (to indent or comment them again).
        end = QTextCursor(blocks[-1])
        end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        if len(blocks) > 1 or self.textCursor().hasSelection():
            selection = QTextCursor(self.document())
            selection.setPosition(blocks[0].position())
            selection.setPosition(end.position(), QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(selection)

    def _indent_lines(self, direction: int):
        def change(line: str) -> str:
            if direction > 0:
                return self.INDENT + line if line.strip() else line
            if line.startswith("\t"):
                return line[1:]
            spaces = len(line) - len(line.lstrip(" "))
            return line[min(spaces, len(self.INDENT)):]
        self._edit_lines(change)

    def _toggle_comment(self):
        lines = [b.text() for b in self._selected_blocks() if b.text().strip()]
        uncomment = bool(lines) and all(l.lstrip().startswith("#") for l in lines)

        def change(line: str) -> str:
            if not line.strip():
                return line
            body = line.lstrip()
            indent = line[:len(line) - len(body)]
            if uncomment:
                body = body[1:]
                return indent + (body[1:] if body.startswith(" ") else body)
            return indent + "# " + body
        self._edit_lines(change)


# The app's colors changed: an editor that follows them (and every other) is restyled.
app_theme.notifier.changed.connect(lambda: CodeEditor.refresh_all())
