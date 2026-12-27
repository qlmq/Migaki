"""The job list: three lines per job and a status stripe down the left edge.

Drawn like AvsBatch's list: line 1 is the input path, line 2 the output path,
line 3 the job's tasks with the progress, the result or what keeps the job from
starting on the right. A task that is off is struck out. When the tasks do not fit, the
running (or failed) one is shown first of all. A running job gets a thin progress bar along the bottom (and the room for it: only
a running job's item is that much taller). The stripe is the
item's full height with no margin, so jobs in a row with the same status
make one unbroken line.

The model gives each row a ``JobRow`` (``JOB_ROW_ROLE``, studio/jobs/model.py): what
the list shows, kept apart from the job itself so the drawing does not depend on it.
"""

from __future__ import annotations

from pathlib import PureWindowsPath

from PySide6.QtCore import QItemSelectionModel, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QListView, QStyle, QStyledItemDelegate,
    QStyleOptionViewItem,
)

from studio.jobs.job import (  # noqa: F401 (format_clock: also the window's)
    CANCELED, DONE, FAILED, RUNNING, SKIPPED, STATUS_ROLES, WAITING, Job, format_clock,
)
from studio.jobs.model import (
    JOB_ROLE, JOB_ROW_ROLE, JobRow, done_text, problem_text, short_error,
)
from studio import icons
from studio.shell import theme
from studio.shell.i18n import tr


def progress_parts(row: JobRow) -> tuple[float | None, str]:
    """(fraction of the current task done or None if unknown, text) of a running job."""
    fraction = row.frames_done / row.frames_total if row.frames_total else None
    percent = f"{int(100 * fraction)}%" if fraction is not None else ""
    if row.stage:
        return fraction, "   ".join(filter(None, [row.stage, percent]))
    if row.frames_total:
        parts = [percent, f"{row.frames_done}/{row.frames_total}"]
    else:  # the total is unknown: only the count
        parts = [str(row.frames_done)] if row.frames_done else []
    if row.fps:
        parts.append(f"{row.fps:.2f} fps")
    if row.eta is not None:
        parts.append(tr("ETA {time}").format(time=format_clock(row.eta)))
    return fraction, "   ".join(parts) or tr("Starting...")


def result_text(row: JobRow) -> str:
    """The right-hand text of a job that does not run ("" = nothing to tell)."""
    if row.status == DONE:
        text = done_text(row.elapsed, row.average_fps)
        return tr("Settings changed") + " · " + text if row.changed else text
    if row.status == WAITING:
        return problem_text(row.problem) if row.problem else ""
    if row.status == CANCELED:
        if row.frames_total:
            return tr("Canceled at {percent}%").format(
                percent=100 * row.frames_done // row.frames_total)
        return tr("Canceled")
    if row.status == SKIPPED:
        return tr("Skipped")
    error = short_error(row.error)
    return tr("Failed: {error}").format(error=error) if error else tr("Failed")


def result_role(row: JobRow) -> str:
    """The color role of that text."""
    return "warning" if row.status == WAITING or row.changed else STATUS_ROLES[row.status]


def task_number(row: JobRow) -> str:
    """"3/7": which of its tasks a running job is at ("" with a single one)."""
    if row.status != RUNNING or row.current_task is None or len(row.tasks) < 2:
        return ""
    return f"{row.current_task + 1}/{len(row.tasks)}"


def task_parts(names: list[str], current: int | None, arrow: str, room: int,
               width) -> list[tuple[str, int | None]]:
    """The tasks' line as (text, task index or None) parts that fit ``room`` (``width``: of
    a text): all of them, or without the first ones when the ``current`` one would not be
    seen whole. The last part may still be too long."""
    parts = [((arrow if i else "") + name, i) for i, name in enumerate(names)]
    if current is None or width("".join(text for text, _ in parts)) <= room:
        return parts
    after = arrow + "..." if current + 1 < len(names) else ""
    for first in range(current + 1):
        shown = [("...", None)] * bool(first) + [
            ((arrow if i else "") + names[i], i) for i in range(first, len(names))]
        until = "".join(text for text, i in shown if i is None or i <= current)
        if width(until + after) <= room:
            return shown
    # Not even with all before it left out: its name from the start.
    return [(names[i] if i == current else arrow + names[i], i)
            for i in range(current, len(names))]


class JobDelegate(QStyledItemDelegate):
    PAD_X, PAD_Y, GAP, BAR = 8, 5, 2, 4   # BAR: progress bar height
    STRIPE = 6                             # the status stripe's width
    TASK_ARROW = "  ›  "

    @staticmethod
    def _small(font: QFont) -> QFont:
        small = QFont(font)
        small.setPointSizeF(font.pointSizeF() * 0.88)
        return small

    def sizeHint(self, option, index):
        big = QFontMetrics(option.font).height()
        small = QFontMetrics(self._small(option.font)).height()
        job: Job | None = index.data(JOB_ROLE)   # its status only: no JobRow made
        bar = self.BAR + 2 if job is not None and job.status == RUNNING else 0
        return QSize(240, big + 2 * (small + self.GAP) + 2 * self.PAD_Y + bar)

    @staticmethod
    def _path(painter, rect: QRect, path: str, prefix: str, font: QFont, name_font: QFont,
              color: QColor, dim: QColor) -> int:
        """prefix + folder (dim, shortened in the middle) + name (elided at the end)."""
        fm, nfm = QFontMetrics(font), QFontMetrics(name_font)
        pure = PureWindowsPath(path)
        parent = str(pure.parent)
        folder = prefix + (parent.rstrip("\\") + "\\" if parent not in ("", ".") else "")
        name = pure.name
        folder = fm.elidedText(folder, Qt.TextElideMode.ElideMiddle,
                               max(0, rect.width() - nfm.horizontalAdvance(name)))
        flags = Qt.AlignmentFlag.AlignVCenter
        painter.setFont(font)
        painter.setPen(dim)
        painter.drawText(rect, flags, folder)
        x = rect.left() + fm.horizontalAdvance(folder)
        painter.setFont(name_font)
        painter.setPen(color)
        shown = nfm.elidedText(name, Qt.TextElideMode.ElideRight, max(0, rect.right() - x))
        painter.drawText(QRect(x, rect.top(), max(0, rect.right() - x), rect.height()), flags,
                         shown)
        return x + nfm.horizontalAdvance(shown)

    def _tasks(self, painter, rect: QRect, row: JobRow, font: QFont, color: QColor,
               dim: QColor) -> None:
        """The task names in order; the running (or failed) one in the full color, and
        always seen; one that is off struck out."""
        fm = QFontMetrics(font)
        struck = QFont(font)
        struck.setStrikeOut(True)
        painter.setFont(font)
        if not row.tasks:
            painter.setPen(dim)
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, tr("(no tasks)"))
            return
        highlight = row.current_task if row.status in (RUNNING, FAILED, CANCELED) else None
        x, right = rect.left(), rect.right()
        number = task_number(row)
        if number:
            painter.setPen(color)
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, number)
            x += fm.horizontalAdvance(number + "   ")
        for text, i in task_parts(row.tasks, highlight, self.TASK_ARROW, right - x,
                                  fm.horizontalAdvance):
            room = right - x
            if room <= 0:
                break
            shown = fm.elidedText(text, Qt.TextElideMode.ElideRight, room)
            painter.setPen(color if i is not None and i == highlight else dim)
            whole, area = shown == text, QRect(x, rect.top(), room, rect.height())
            x += fm.horizontalAdvance(shown)
            if i in row.off and shown.startswith(self.TASK_ARROW):      # (not the arrow)
                painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, self.TASK_ARROW)
                area.setLeft(area.left() + fm.horizontalAdvance(self.TASK_ARROW))
                shown = shown[len(self.TASK_ARROW):]
            painter.setFont(struck if i in row.off else font)
            painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, shown)
            painter.setFont(font)
            if not whole:
                break

    def paint(self, painter, option, index):
        row: JobRow = index.data(JOB_ROW_ROLE)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)  # background
        if row is None:
            return

        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        # The colors of the state's group: an inactive window's selection is pale
        # with dark text, the active one is the accent with light text.
        group = (QPalette.ColorGroup.Active if opt.state & QStyle.StateFlag.State_Active
                 else QPalette.ColorGroup.Inactive)
        color = opt.palette.color(group, QPalette.ColorRole.HighlightedText if selected
                                  else QPalette.ColorRole.Text)
        dim = QColor(color)
        dim.setAlphaF(0.6)
        rect = opt.rect.adjusted(self.STRIPE + self.PAD_X, self.PAD_Y, -self.PAD_X, -self.PAD_Y)
        font = opt.font
        bold = QFont(font)
        bold.setBold(True)
        small = self._small(font)
        fm, sfm = QFontMetrics(font), QFontMetrics(small)

        painter.save()
        # The status stripe: top to bottom with no margin, so it joins the next job's.
        painter.fillRect(QRect(opt.rect.left(), opt.rect.top(), self.STRIPE, opt.rect.height()),
                         theme.color(STATUS_ROLES.get(row.status, STATUS_ROLES[WAITING])))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Line 1: input path (+ the number of further inputs joined to it).
        line1 = QRect(rect.left(), rect.top(), rect.width(), fm.height())
        x = self._path(painter, line1, row.inputs[0] if row.inputs else "", "", font, bold,
                       color, dim)
        if len(row.inputs) > 1:
            painter.setFont(font)
            painter.setPen(dim)
            painter.drawText(QRect(x, line1.top(), max(0, line1.right() - x), line1.height()),
                             Qt.AlignmentFlag.AlignVCenter,
                             "  " + tr("+{count} files").format(count=len(row.inputs) - 1))

        # Line 2: output path.
        line2 = QRect(line1.left(), line1.bottom() + 1 + self.GAP, line1.width(), sfm.height())
        if row.output:
            self._path(painter, line2, row.output, "→ ", small, small, color, dim)

        # Line 3: the tasks; progress or the result on the right.
        line3 = QRect(line1.left(), line2.bottom() + 1 + self.GAP, line1.width(), sfm.height())
        right_edge = line3.right()
        painter.setFont(small)
        if row.status == RUNNING:
            fraction, progress = progress_parts(row)
            width = min(sfm.horizontalAdvance(progress), line3.width() * 60 // 100)
            area = QRect(line3.right() - width, line3.top(), width, line3.height())
            painter.setPen(color)
            painter.drawText(area, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                             sfm.elidedText(progress, Qt.TextElideMode.ElideLeft, width))
            right_edge = area.left() - 12
            # The bar: the item's whole width, along its bottom.
            bar = QRectF(opt.rect.left() + self.STRIPE + 4, opt.rect.bottom() - self.BAR - 2,
                         opt.rect.width() - self.STRIPE - 8, self.BAR)
            accent = theme.color("accent")
            track = QColor(color if selected else accent)
            track.setAlphaF(0.25 if selected else 0.15)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track)
            painter.drawRoundedRect(bar, self.BAR / 2, self.BAR / 2)
            if fraction:
                filled = QRectF(bar)
                filled.setWidth(max(self.BAR, bar.width() * min(fraction, 1.0)))
                painter.setBrush(color if selected else accent)
                painter.drawRoundedRect(filled, self.BAR / 2, self.BAR / 2)
        elif label := result_text(row):
            width = min(sfm.horizontalAdvance(label), line3.width() * 55 // 100)
            area = QRect(line3.right() - width, line3.top(), width, line3.height())
            painter.setPen(color if selected else theme.color(result_role(row)))
            painter.drawText(area, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                             sfm.elidedText(label, Qt.TextElideMode.ElideRight, width))
            right_edge = area.left() - 12
        self._tasks(painter, QRect(line3.left(), line3.top(),
                                   max(0, right_edge - line3.left()), line3.height()),
                    row, small, color, dim)
        painter.restore()


class JobList(QListView):
    """Accepts dropped files; reorders the selected rows by drag and drop. Where they go is
    not left to Qt (the model takes no drops): the list finds the place, shows it with a line
    between the jobs, and the owner moves them."""

    DROP_LINE = 3       # px

    HINT_ICON, HINT_WIDTH, HINT_GAP = 32, 420, 10    # px: of the empty list's hint

    files_dropped = Signal(list)
    rows_dropped = Signal(int)  # move the selected jobs to before this row

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAlternatingRowColors(True)
        self._drop_row: int | None = None     # a drag of the jobs is over the list: before it
        self._running: dict[int, bool] = {}   # row -> running, as last laid out
        self._hint: tuple[str, list[str]] = ("", [])
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setItemDelegate(JobDelegate(self))

    def setModel(self, model) -> None:
        super().setModel(model)
        # Rows added, removed or moved are laid out again anyway: forget what was running.
        for signal in (model.rowsInserted, model.rowsRemoved, model.rowsMoved, model.modelReset,
                       model.layoutChanged):
            signal.connect(self._running.clear)
            signal.connect(self.viewport().update)      # (the hint of the empty list)

    # -- the empty list ---------------------------------------------------------------
    def set_hint(self, title: str, lines: list[str]) -> None:
        """What the list says in its middle while it has no jobs."""
        self._hint = (title, list(lines))
        self.viewport().update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._drop_row is not None:
            QPainter(self.viewport()).fillRect(self._drop_mark(), theme.color("accent"))
        title, lines = self._hint
        if not title or self.model() is None or self.model().rowCount():
            return
        painter = QPainter(self.viewport())
        big = QFont(self.font())
        big.setPointSizeF(big.pointSizeF() * 1.25)
        area = self.viewport().rect().adjusted(16, 16, -16, -16)
        width = min(area.width(), self.HINT_WIDTH)
        flags = Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap
        texts = [(title, big, "text")] + [(line, self.font(), "muted") for line in lines]
        heights = [QFontMetrics(font).boundingRect(QRect(0, 0, width, 10000), flags, text).height()
                   for text, font, _ in texts]
        height = self.HINT_ICON + sum(heights) + self.HINT_GAP * len(texts)
        left = area.left() + (area.width() - width) // 2
        top = area.top() + max(0, (area.height() - height) * 2 // 5)     # a little above the middle
        icons.icon("video", self).paint(
            painter, left, top, width, self.HINT_ICON, Qt.AlignmentFlag.AlignCenter)
        y = top + self.HINT_ICON + self.HINT_GAP
        for (text, font, role), used in zip(texts, heights):
            painter.setFont(font)
            painter.setPen(theme.color(role))
            painter.drawText(QRect(left, y, width, used), flags, text)
            y += used + self.HINT_GAP

    def dataChanged(self, top_left, bottom_right, roles=()):
        """A job that starts or stops running changes its item's height (the progress bar)."""
        super().dataChanged(top_left, bottom_right, roles)
        delegate = self.itemDelegate()
        for number in range(top_left.row(), bottom_right.row() + 1):
            index = self.model().index(number, 0)
            job = index.data(JOB_ROLE)
            running = job is not None and job.status == RUNNING
            if self._running.get(number) != running:
                self._running[number] = running
                delegate.sizeHintChanged.emit(index)

    def selectionCommand(self, index, event=None):
        """A click beside the jobs keeps the selection."""
        if not index.isValid():
            return QItemSelectionModel.SelectionFlag.NoUpdate
        return super().selectionCommand(index, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.viewport().update()   # the lines are elided to the width

    # -- drag and drop ----------------------------------------------------------------
    def drop_row(self, point) -> int:
        """The row that jobs dropped at ``point`` go before (the row count: the end)."""
        index = self.indexAt(point)
        if not index.isValid():
            return self.model().rowCount()
        return index.row() + (point.y() > self.visualRect(index).center().y())

    def _drop_mark(self) -> QRect:
        """The line between the jobs where they go."""
        count = self.model().rowCount()
        y = 0
        if count:
            y = self.visualRect(self.model().index(min(self._drop_row, count - 1), 0)).top() \
                if self._drop_row < count \
                else self.visualRect(self.model().index(count - 1, 0)).bottom() + 1
        area = self.viewport().rect()
        top = max(0, min(y - self.DROP_LINE // 2, area.height() - self.DROP_LINE))
        return QRect(0, top, area.width(), self.DROP_LINE)

    def _show_drop(self, row: int | None) -> None:
        if row != self._drop_row:
            self._drop_row = row
            self.viewport().update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() or event.source() is self:
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        elif event.source() is self:
            super().dragMoveEvent(event)        # (scrolls near the edges)
            self._show_drop(self.drop_row(event.position().toPoint()))
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        super().dragLeaveEvent(event)
        self._show_drop(None)

    def dropEvent(self, event):
        self._show_drop(None)
        self.stopAutoScroll()
        self.setState(self.State.NoState)
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            event.acceptProposedAction()
        elif event.source() is self:
            event.acceptProposedAction()
            row = self.drop_row(event.position().toPoint())
            # Later: the drag is still going on, and moving the jobs changes the list.
            QTimer.singleShot(0, self, lambda: self.rows_dropped.emit(row))
