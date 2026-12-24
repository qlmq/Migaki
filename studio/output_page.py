"""The Output page of the settings tab: the file each task makes, in a table, and below it
the settings of the one chosen: whether and where it is saved, its name, whether it stays
when the job is done and what is done with a file already there (``jobs/saving.py``), with
the path it gets and what the next run does with it. The last task that writes a file writes
the job's output, always saved.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHeaderView, QLabel, QLineEdit, QTreeWidget,
    QTreeWidgetItem, QWidget,
)

from studio.jobs.saving import (
    ANY, BLOCKED, FOLDER, INPUT_FOLDER, NAME, NEW, NUMBER, NUMBERED, OUTPUT_FOLDER, REDO,
    REPLACE, REPLACED, REUSE, SAME, UNNEEDED, Saving, place_of, way_of,
)
from studio.shell import theme
from studio.shell.i18n import tr
from studio.widgets import Section, browse_button, page_layout, with_browse

MADE = "made"       # a done job's output (its settings not changed since)
# The colors of what a task will do with its file (the strip's marks too).
STATE_ROLES = {NEW: "info", REUSE: "success", REDO: "info", UNNEEDED: "muted",
               NUMBERED: "info", REPLACED: "warning", MADE: "success",
               **{state: "warning" for state in BLOCKED}}
TASK, FILE, PLACE, NEXT = range(4)      # the table's columns


@dataclass(frozen=True)
class FileRow:
    """A task and the file it makes, as the table shows them."""

    index: int
    task: str                       # its name
    saving: Saving | None = None    # None: the task makes no file
    final: bool = False             # the job's output
    off: bool = False
    path: str = ""                  # "" = not saved, or not known
    state: str = ""                 # what the next run does with it (STATE_ROLES)


def next_text(state: str) -> str:
    """What the next run does with a task's file, in the table (translated)."""
    if state in BLOCKED:
        return tr("cannot start")
    return {NEW: tr("makes it"), REUSE: tr("uses the one there"), REDO: tr("makes it again"),
            UNNEEDED: tr("does not run"), NUMBERED: tr("makes one with a number"),
            REPLACED: tr("replaces it"), MADE: tr("made")}.get(state, "")


def state_note(state: str) -> str:
    """The same in a sentence (translated)."""
    if state in BLOCKED:
        return tr("A file the app may not replace is there: the job does not start (see "
                  "above).")
    return {
        NEW: tr("The next run makes this file."),
        REUSE: tr("The file is there and is used: the task does not run again."),
        REDO: tr("The file was made with other settings (of this task or one before it): the "
                 "task runs again and replaces it."),
        UNNEEDED: tr("The task does not run: a later task's saved file is used, so this one is "
                     "not needed."),
        NUMBERED: tr("A file with its name is there: the next run makes this one, with a "
                     "number."),
        REPLACED: tr("The file is there: the next run replaces it once it is done, whatever it "
                     "is."),
        MADE: tr("The job made this file."),
    }.get(state, "")


def place_text(row: FileRow) -> str:
    if row.saving is None:
        return ""
    place = place_of(row.saving, row.final)
    return {INPUT_FOLDER: tr("the input's"), OUTPUT_FOLDER: tr("the output's"),
            FOLDER: row.saving.folder}.get(place, "")


class FileTable(QTreeWidget):
    """The tasks in order with the files they make, as high as its rows."""

    chosen = Signal(int)        # a task's index
    PADDING = 14                # beside a column's text
    WIDEST = 0.28               # of the table: the task's and the place's columns

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)     # (names differ at their ends)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHeaderLabels([tr("Task"), tr("File"), tr("Saved to"), tr("Next run")])
        header = self.header()
        header.setSectionsMovable(False)
        header.setSectionsClickable(False)
        header.setStretchLastSection(False)
        for column in (TASK, PLACE, NEXT):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(FILE, QHeaderView.ResizeMode.Stretch)
        self.setStyleSheet("QTreeWidget::item { padding: 2px 3px; }")
        self.rows: list[FileRow] = []
        self._quiet = False
        self.currentItemChanged.connect(self._current_changed)
        theme.notifier.changed.connect(self._color)

    def show_rows(self, rows: list[FileRow], current: int) -> None:
        self._quiet = True
        self.rows = list(rows)
        while self.topLevelItemCount() > len(rows):
            self.takeTopLevelItem(self.topLevelItemCount() - 1)
        while self.topLevelItemCount() < len(rows):
            QTreeWidgetItem(self)
        for number, row in enumerate(rows):
            item = self.topLevelItem(number)
            if row.saving is None:
                file = tr("(makes no file)")
            elif row.off or row.final or row.saving.saved:
                file = Path(row.path).name if row.path else ""
            else:
                file = tr("(not saved)")
            task = tr("{task} (output)").format(task=row.task) if row.final else row.task
            for column, text in ((TASK, task), (FILE, file), (PLACE, place_text(row)),
                                 (NEXT, tr("off") if row.off else next_text(row.state))):
                item.setText(column, text)
                font = item.font(column)
                font.setStrikeOut(row.off and column == TASK)
                item.setFont(column, font)
                item.setToolTip(column, row.path if column in (FILE, PLACE) and row.path
                                else text)
            if row.index == current:
                self.setCurrentItem(item)
        self._quiet = False
        self._color()
        self._fit()

    def _color(self) -> None:
        for number, row in enumerate(self.rows[:self.topLevelItemCount()]):
            quiet = row.off or row.saving is None or not (row.final or row.saving.saved)
            for column in range(4):
                role = ("muted" if quiet else
                        STATE_ROLES.get(row.state, "text") if column == NEXT else "text")
                self.topLevelItem(number).setForeground(column, QBrush(theme.color(role)))

    def _fit(self) -> None:
        widest = int(self.viewport().width() * self.WIDEST)
        header = self.header()
        for column in (TASK, PLACE, NEXT):
            wanted = max(self.sizeHintForColumn(column), header.sectionSizeHint(column)) \
                + self.PADDING
            self.setColumnWidth(column, wanted if column == NEXT else min(wanted, widest))
        rows = self.topLevelItemCount()
        self.setFixedHeight(header.sizeHint().height() + 2 * self.frameWidth()
                            + rows * (self.sizeHintForRow(0) if rows else 0))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _current_changed(self, item, _before=None) -> None:
        number = self.indexOfTopLevelItem(item) if item is not None else -1
        if not self._quiet and 0 <= number < len(self.rows):
            self.chosen.emit(self.rows[number].index)


class OutputPage(QWidget):
    chosen = Signal(int)            # a task's index: show the settings of its file
    edited = Signal(int, dict)      # a task's index, what was changed (``saving.edited``)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = page_layout(self)
        self.files = Section(tr("Files"), self,
                             tr("(what each task makes; the chosen one's settings are below)"))
        layout.addWidget(self.files)
        self.table = FileTable(self.files.body)
        self.table.chosen.connect(self.chosen)
        self.files.add_row(None, self.table)
        self.section = Section("", self)
        layout.addWidget(self.section)
        layout.addStretch(1)
        body = self.section.body
        self._quiet = False
        self.row: FileRow | None = None     # the one whose settings are shown

        self.place = QComboBox(body)
        self.place.activated.connect(self._place_chosen)
        self.folder = QLineEdit(body)
        self.folder.setPlaceholderText(tr("(a full path)"))
        self.folder.editingFinished.connect(self._typed)
        self.browse = browse_button(None, tr("Choose a folder..."), self._browse)
        self.name = QLineEdit(body)
        self.name.editingFinished.connect(self._typed)
        self.name.setToolTip(tr("{name} is the name so far: the input's, as the tasks before "
                                "this one named it (saved or not). {name}_4K adds after it, "
                                "HQ_{name} before it; without {name} this is the whole name. "
                                "The extension is added."))
        self.keep = QCheckBox(tr("Keep it when the job is done"), body)
        self.keep.setToolTip(tr("Off: removed when the job succeeds (kept when it fails or is "
                                "canceled, to continue from it)."))
        self.keep.toggled.connect(lambda on: self._edit(keep=on))
        self.existing = QComboBox(body)
        self.existing.activated.connect(
            lambda _index: self._edit(existing=self.existing.currentData()))
        self.path = QLabel(body)
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.state = QLabel(body)
        self.state.setWordWrap(True)

        for combo in (self.place, self.existing):     # (long choices: no wider than the page)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(16)
        self.path.setMinimumWidth(1)
        self.rows: dict[str, tuple[QWidget, QWidget]] = {}
        for key, label, field in (
                ("place", tr("Save to"), self.place),
                ("folder", tr("Folder"), with_browse(self.folder, self.browse, body)),
                ("name", tr("File name"), self.name),
                ("keep", "", self.keep),
                ("existing", tr("If the file exists"), self.existing),
                ("path", tr("File"), self.path)):
            title = QLabel(label, body)
            self.section.add_row(title, field)
            self.rows[key] = (title, field)
        self.section.add_row(None, self.state)
        # (the fields stay in place from task to task, whichever of the rows it has)
        self.section.grid.setColumnMinimumWidth(0, max(
            title.sizeHint().width() for title, _field in self.rows.values()))

    # -- showing ------------------------------------------------------------------
    def show_files(self, rows: list[FileRow], current: int, read_only: bool,
                   output_of_all: bool = False) -> None:
        """The tasks' files and the settings of the one of task ``current``;
        ``output_of_all``: the output's are for jobs whose tasks differ."""
        self.files.setVisible(bool(rows))
        self.table.show_rows(rows, current)
        row = next((r for r in rows if r.index == current), None)
        other = self.row is None or row is None or self.row.index != row.index
        self.row = row
        self.section.setVisible(row is not None)
        if row is None:
            return
        self._quiet = True
        self.section.set_title(row.task, "" if row.saving is None else
                               tr("(on the way)") if not row.final else
                               tr("(the output of all the selected jobs)") if output_of_all else
                               tr("(the job's output)"))
        self._show_settings(row, other)
        for widget in (self.place, self.folder, self.browse, self.name, self.keep,
                       self.existing):
            widget.setEnabled(not read_only)
        self._quiet = False

    def _show_settings(self, row: FileRow, other: bool) -> None:
        saving, final = row.saving or Saving(), row.final
        place, way = place_of(saving, final), way_of(saving, final)
        self.place.clear()
        if not final:
            self.place.addItem(tr("Don't save (removed when the job is done)"), "")
            self.place.addItem(tr("The output's folder"), OUTPUT_FOLDER)
        self.place.addItem(tr("The input's folder"), INPUT_FOLDER)
        self.place.addItem(tr("A folder"), FOLDER)
        self.place.setCurrentIndex(max(0, self.place.findData(place)))
        self.existing.clear()
        if final:
            self.existing.addItem(tr("Make another one, with a number: (2)"), NUMBER)
            self.existing.addItem(tr("Replace it"), REPLACE)
        self.existing.addItem(tr("Use it if the settings are the same, else make it again"),
                              SAME)
        self.existing.addItem(tr("Use it as it is, also with other settings"), ANY)
        self.existing.setCurrentIndex(max(0, self.existing.findData(way)))
        self.existing.setToolTip(tr(
            "The settings of this task and those before it, and the input files: the app "
            "records them for each file it makes. The tasks before a file that is used do not "
            "run. A file the app did not make, or changed after, is used only as it is, never "
            "made again.") + ("\n" + tr("Replacing it: whatever it is, also a file the app did "
                                        "not make.") if final else ""))
        # (a field being typed in keeps its text, unless it is another task's now)
        for edit, text in ((self.folder, saving.folder), (self.name, saving.name)):
            if other or not edit.hasFocus():
                edit.setText(text)
        self.keep.setChecked(saving.keep)
        file, saved = row.saving is not None, bool(place)
        self._show("place", file)
        self._show("folder", file and place == FOLDER)
        self._show("name", file)            # (the later tasks' {name}, saved or not)
        self._show("keep", file and saved and not final)
        self._show("existing", file and saved)
        self._show("path", bool(row.path))
        self.path.setText(row.path)
        if row.off:
            note, role = tr("The task is off: it does not run."), "muted"
        elif not file:
            note, role = tr("The task makes no file: the next one reads what it read."), "muted"
        elif row.state:
            note, role = state_note(row.state), STATE_ROLES.get(row.state, "muted")
        elif not saved:
            note, role = tr("Not saved: the file is made in the job's working folder."), "muted"
        else:
            note, role = "", "muted"
        self.state.setText(note)
        self.state.setVisible(bool(note))
        theme.themed(self.state, f"color: @{role};")

    def _show(self, key: str, visible: bool) -> None:
        for widget in self.rows[key]:
            widget.setVisible(visible)

    # -- editing ------------------------------------------------------------------
    def _edit(self, **changes) -> None:
        if not self._quiet and self.row is not None:
            self.edited.emit(self.row.index, changes)

    def _place_chosen(self, _index: int) -> None:
        place = self.place.currentData()
        self._edit(place=place)
        if place == FOLDER and not self.folder.text():
            self.folder.setFocus()

    def _typed(self) -> None:
        """A typed folder or name (only a change: leaving a field changes nothing)."""
        changes = {}
        for key, edit in (("folder", self.folder), ("name", self.name)):
            if edit.isModified():
                edit.setModified(False)
                changes[key] = edit.text().strip()
        if "name" in changes and not changes["name"]:
            changes["name"] = NAME        # (cleared: the name so far)
            self.name.setText(NAME)
        if changes:
            self._edit(**changes)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, tr("Folder"), self.folder.text())
        if path:
            self.folder.setText(path.replace("/", "\\"))
            self._edit(folder=self.folder.text())
