"""Check the main window's parts: the room they take with long file names, the jobs dragged
into another order, the toolbar's items, and the settings and the log folded away.

    .venv\\Scripts\\python.exe tools\\check_main_window.py

Needs no GPU and no tools; the data folder is a scratch one.
"""

from __future__ import annotations

import sys
import time
import warnings
from pathlib import Path

from checklib import check, finish, scratch

TEMP = scratch("studio-check-window-")
warnings.filterwarnings("ignore", category=DeprecationWarning)      # (the drag events' QPoint)

from PySide6.QtCore import QPoint, QPointF, Qt                                # noqa: E402
from PySide6.QtGui import (                                                   # noqa: E402
    QContextMenuEvent, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent,
)
from PySide6.QtTest import QTest                                              # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QToolButton                # noqa: E402

from studio import toolbar                                                    # noqa: E402
from studio.flow_bar import INPUT_PAGE, OUTPUT_PAGE                           # noqa: E402
from studio.jobs.job import FAILED, Job, TaskEntry                            # noqa: E402
from studio.paths import data_dir, window_settings                            # noqa: E402
from studio.taskkit.registry import REGISTRY                                  # noqa: E402

LONG = "Mountain_railway_" + "2001_summer_holiday_" * 7 + ".mkv"      # no place to break it
LEFT = Qt.MouseButton.LeftButton


def pump(seconds: float = 0.0) -> None:
    end = time.monotonic() + seconds
    for _ in range(5):
        QApplication.processEvents()
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make(name: str) -> Job:
    path = TEMP / name
    path.write_bytes(b"x")
    return Job(inputs=[str(path)], tasks=[TaskEntry("ffmpeg", REGISTRY.get("ffmpeg").default_values())])


class _From:
    """An event of a drag, with the widget it comes from (Qt knows it only from a drag that
    runs, and the offscreen platform ends one at once)."""

    def __init__(self, *args):
        super().__init__(*args)
        self.origin = None

    def source(self):
        return self.origin


class Enter(_From, QDragEnterEvent):
    pass


class Move(_From, QDragMoveEvent):
    pass


class Drop(_From, QDropEvent):
    pass


def drag(source, start: QPoint, target, end: QPoint, drop: bool = True) -> list[bool]:
    """The mouse pressed in the list ``source`` and moved until it starts a drag, then what Qt
    sends for one to ``end`` in ``target``. Returns whether the target took each."""
    taken = []

    def run(actions) -> None:
        data = source.model().mimeData(source.selectedIndexes())
        state = (actions, data, LEFT, Qt.KeyboardModifier.NoModifier)

        def send(kind, handler, point) -> bool:
            event = kind(QPointF(point) if kind is Drop else point, *state)
            event.origin = source
            event.ignore()
            handler(event)
            taken.append(event.isAccepted())
            return taken[-1]

        if send(Enter, target.dragEnterEvent, end - QPoint(0, 3)) \
                and send(Move, target.dragMoveEvent, end):
            if drop:
                send(Drop, target.dropEvent, end)
                return
        target.dragLeaveEvent(QDragLeaveEvent())

    source.startDrag = run
    try:
        view = source.viewport()
        QTest.mousePress(view, LEFT, pos=start)
        for step in (6, 14, 24):
            if not taken:           # (a drag that ran has the mouse until the button is let go)
                QTest.mouseMove(view, start + QPoint(step, 0))
        QTest.mouseRelease(source.window(), LEFT)
    finally:
        del source.startDrag
    pump(0.05)
    return taken


# -- the room for long names --------------------------------------------------------------
def width_checks(window) -> None:
    short, long, failed = make("a.mkv"), make(LONG), make("f_" + LONG)
    failed.status, failed.error = FAILED, "Cannot open " + failed.inputs[0]
    window.model.add([short, long, failed])
    panel, seen = window.job_panel, {}
    for job in (short, long, failed):
        window._reselect([job])
        for page in (INPUT_PAGE, OUTPUT_PAGE):
            panel._choose_page(page)
            pump()
            seen[(job.name[:5], page[0])] = (window.top_split.sizes()[1],
                                             window.tabs.minimumSizeHint().width())
    widths = {width for width, _ in seen.values()}
    check("a long name: the right side as wide as before", len(widths) == 1, str(seen))
    check("a long name: nor does it ask for more", max(m for _, m in seen.values()) < 700, str(seen))
    window._reselect([long])
    pump()
    label = panel.selection_label
    lines = round(label.height() / label.fontMetrics().lineSpacing())
    check("a long name: whole, on more lines", lines >= 2 and label.text() == long.name
          and label.document().size().height() <= label.height() + 1,
          f"{lines} {label.height()} {label.document().size().height()}")
    window.model.remove([short, long, failed])


def input_checks(window) -> None:
    job = make("input.mkv")
    window.model.add([job])
    window._reselect([job])
    window.job_panel._choose_page(INPUT_PAGE)
    pump()
    files = window.job_panel.inputs.list

    def shown() -> tuple[bool, bool]:
        """No bar over the paths; the last one is all in view."""
        last = files.visualItemRect(files.item(files.count() - 1))
        return (not files.horizontalScrollBar().isVisible(),
                last.bottom() <= files.viewport().height() and not files.verticalScrollBar().isVisible())

    one = files.height()
    check("input: a short path takes one line", all(shown()) and one < 40, f"{shown()} {one}")
    job.inputs = [str(TEMP / LONG), str(TEMP / ("b" + LONG)), "D:\\Videos\\part 3.mkv"]
    window.job_panel.set_jobs([])
    window.job_panel.set_jobs([job])
    pump()
    wide = files.height()
    check("input: long paths go on in the next line", all(shown()) and wide > 3 * one, f"{shown()} {wide}")
    sizes = window.top_split.sizes()
    window.top_split.setSizes([sum(sizes) - 420, 420])
    pump()
    check("input: a narrower list: more lines, still all shown", all(shown())
          and files.height() > wide, f"{shown()} {files.height()} {wide}")
    window.top_split.setSizes(sizes)
    pump()
    check("input: wide again: as before", files.height() == wide, f"{files.height()} {wide}")
    job.inputs = [str(TEMP / f"{i}.mkv") for i in range(9)]
    window.job_panel.set_jobs([])
    window.job_panel.set_jobs([job])
    pump()
    check("input: many files: a scroll bar at the side", files.verticalScrollBar().isVisible()
          and not files.horizontalScrollBar().isVisible() and files.height() < 9 * 24)
    window.model.remove([job])


# -- the jobs' order ------------------------------------------------------------------------
def order_checks(window) -> None:
    jobs = [make(f"{name}.mkv") for name in "abcde"]
    window.model.add(jobs)
    view = window.job_list
    pump()

    def order() -> str:
        return "".join(job.name[0] for job in window.model.jobs)

    def selected() -> str:
        return "".join(job.name[0] for job in window.selected_jobs())

    def at(row: int, part: float) -> QPoint:
        rect = view.visualRect(window.model.index(row, 0))
        return QPoint(120, rect.top() + int(rect.height() * part))

    def move(row: int, to: int, part: float, drop: bool = True) -> None:
        drag(view, at(row, 0.3), view, at(to, part), drop)

    window._reselect([jobs[0]])
    lines = []
    view_show = view._show_drop
    view._show_drop = lambda row: (lines.append(row), view_show(row))
    move(0, 2, 0.8)
    check("drag: a job to below the third", order() == "bcade" and selected() == "a",
          f"{order()} {selected()}")
    check("drag: a line shows where, and goes", 3 in lines and view._drop_row is None, str(lines))
    move(2, 0, 0.2)
    check("drag: back to the top", order() == "abcde", order())
    window._reselect([jobs[0], jobs[2]])
    move(2, 4, 0.8)
    check("drag: two of them, in their order, still selected", order() == "bdeac"
          and selected() == "ac", f"{order()} {selected()}")
    window._reselect([jobs[1]])
    move(0, 0, 0.9)
    check("drag: dropped where it is: nothing changes", order() == "bdeac", order())
    move(0, 3, 0.8, drop=False)
    check("drag: given up with Esc: nothing changes", order() == "bdeac"
          and view._drop_row is None, order())
    window.model.save()
    saved = (data_dir() / "queue.json").read_text(encoding="utf-8")
    places = [saved.index(f"{name}.mkv") for name in "bdeac"]
    check("drag: the order is saved", places == sorted(places))
    window.model.remove(jobs)


# -- the toolbar ----------------------------------------------------------------------------
def toolbar_checks(window) -> None:
    from studio.shell.preferences import PreferencesDialog

    bar = window.toolbar

    def shown() -> list[str]:
        """The items in view, from left to right."""
        pump()
        names = []
        for name, actions in window._tool_items.items():
            widget = actions[-1].defaultWidget()
            if actions[-1] in bar.actions() and widget.isVisible():
                names.append((widget.x(), name))
        return [name for _, name in sorted(names) if name != "preferences"]

    job = make("bar.mkv")
    window.model.add([job])
    window._reselect([job])
    window._update_queue_label()
    usual = [name for name in toolbar.DEFAULT if name not in toolbar.GAPS]
    check("toolbar: the default", shown() == usual, str(shown()))

    dialog = PreferencesDialog(window, ("", "toolbar"))
    dialog.toolbar.changed.connect(window.show_toolbar)
    page = dialog.toolbar
    dialog.show()
    pump()
    check("toolbar page: what can be added", [
        page.others.item(i).data(Qt.ItemDataRole.UserRole) for i in range(page.others.count())]
        == ["separator", "space", "duplicate"])

    def middle(view, row: int, part: float = 0.5) -> QPoint:
        rect = view.visualItemRect(view.item(row))
        return QPoint(60, rect.top() + int(rect.height() * part))

    def drag_item(source, row, target, to, part=0.8) -> None:
        source.setCurrentRow(row)
        drag(source, middle(source, row), target, middle(target, to, part))

    drag_item(page.others, 2, page.shown, 0)
    check("toolbar page: dragged in: at once on the toolbar", shown()[:2] == ["add", "duplicate"],
          str(shown()))
    drag_item(page.shown, 0, page.shown, 1)
    check("toolbar page: dragged into another place", shown()[:2] == ["duplicate", "add"], str(shown()))
    drag_item(page.shown, 0, page.others, 0)
    check("toolbar page: dragged out", shown() == usual, str(shown()))
    count = page.shown.count()
    page.shown.setCurrentRow(0)
    for _ in range(2):
        page.others.setCurrentRow(0)
        page._add_current()
    check("toolbar page: separators as many as wanted", page.shown.count() == count + 2
          and page.items()[:3] == ["add", "separator", "separator"], str(page.items()))
    page.remove(page.items().index("start"))
    check("toolbar page: removed", "start" not in shown())
    dialog.reject()
    pump()
    check("toolbar: Cancel puts it back", shown() == usual
          and window_settings().value("toolbar") is None, str(shown()))

    dialog = PreferencesDialog(window, ("", "toolbar"))
    dialog.toolbar.changed.connect(window.show_toolbar)
    dialog.toolbar._show(["counts", "separator", "start", "space", "workflow"], True)
    dialog.accept()
    check("toolbar: OK keeps it", toolbar.load() == ["counts", "separator", "start", "space", "workflow"]
          and shown() == ["counts", "start", "workflow"], f"{toolbar.load()} {shown()}")
    # The key works without its button; the counts' separator goes with them.
    keys = [a for a in window.actions() if a.shortcut().toString() == "Ctrl+O"]
    check("toolbar: Ctrl+O also without its button", len(keys) == 1 and keys[0].isEnabled())
    window.model.remove([job])
    window._update_queue_label()
    pump()
    check("toolbar: no jobs: no counts, no separator beside them",
          not window.counts_label.isVisible() and not window.counts_separator.isVisible())

    # A right click on a button: hide it.
    offered, wanted = [], ["Hide"]

    class Menu(QMenu):
        def exec(self, *_args):
            offered.extend(action.text() for action in self.actions())
            next(a for a in self.actions() if a.text().startswith(wanted[-1])).trigger()

    import studio.main_window as module
    module.QMenu, before = Menu, module.QMenu
    try:
        button = window._tool_items["start"][0].defaultWidget()
        point = button.rect().center()
        QApplication.sendEvent(button, QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, point, button.mapToGlobal(point)))
    finally:
        module.QMenu = before
    check("toolbar: a right click hides an item", "Start" in "".join(offered)
          and "start" not in shown() and "start" not in toolbar.load(), f"{offered} {shown()}")

    label_checks(window, PreferencesDialog, Menu, wanted)

    window_settings().setValue("toolbar", "start nonsense start space space")
    check("toolbar: unknown and repeated items are left out",
          toolbar.load() == ["start", "space", "space"], str(toolbar.load()))
    for _ in range(20):         # (the same buttons again and again)
        window.show_toolbar(["duplicate", "space"])
        window.show_toolbar(list(toolbar.DEFAULT))
        pump()
    check("toolbar: changed many times: no buttons left over",
          len(bar.findChildren(QToolButton)) < 12, str(len(bar.findChildren(QToolButton))))
    toolbar.save(list(toolbar.DEFAULT))
    check("toolbar: the default is not written down", window_settings().value("toolbar") is None)


def label_checks(window, dialog_type, menu_type, wanted) -> None:
    """The labels switched on the page and with a right click."""
    import studio.main_window as module

    window.show_toolbar(list(toolbar.DEFAULT))
    toolbar.save(list(toolbar.DEFAULT))
    window.resize(1800, window.height())
    pump()

    def button(name: str) -> QToolButton:
        return window._tool_items[name][0].defaultWidget()

    def icon_only(name: str) -> bool:
        return button(name).toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly

    dialog = dialog_type(window, ("", "toolbar"))
    dialog.toolbar.changed.connect(window.show_toolbar)
    page = dialog.toolbar
    page._show(toolbar.DEFAULT)
    dialog.show()
    pump()

    def click(name: str, how=QTest.mouseClick) -> None:
        how(page.shown.viewport(), LEFT,
            pos=page.shown.label_rect(page.items().index(name)).center())
        pump()

    wide = button("start").width()
    before = page.items()
    click("start")
    check("labels: off with a click, at once", icon_only("start") and not icon_only("stop")
          and button("start").width() < wide - 15, f"{wide} {button('start').width()}")
    tip = button("start").toolTip()
    window.start_action.setEnabled(False)
    window.start_action.setEnabled(True)
    check("labels: the tooltip begins with the name instead", tip.startswith("Start\n")
          and button("start").toolTip() == tip, tip)
    click("start")
    check("labels: on again", not icon_only("start") and button("start").width() == wide
          and not button("start").toolTip().startswith("Start\n"))
    click("stop", QTest.mouseDClick)
    check("labels: a double click there removes nothing", page.items() == before, str(page.items()))
    page.unlabeled.clear()
    page._changed()
    click("workflow")
    check("labels: \"New jobs:\", also with room for it", not window.new_jobs_label.isVisible()
          and window.workflow_combo.isVisible())
    page.shown.setCurrentRow(page.items().index("skip"))
    QTest.keyClick(page.shown, Qt.Key.Key_Space)
    check("labels: with the space key", icon_only("skip"))
    dialog.reject()
    pump()
    check("labels: Cancel puts them back", not icon_only("skip") and window.new_jobs_label.isVisible()
          and not toolbar.load_unlabeled())

    module.QMenu, before = menu_type, module.QMenu
    wanted.append("Show its label")
    try:
        point = button("remove").rect().center()
        QApplication.sendEvent(button("remove"), QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, point, button("remove").mapToGlobal(point)))
    finally:
        module.QMenu = before
    check("labels: off with a right click, and saved", icon_only("remove")
          and toolbar.load_unlabeled() == {"remove"}, str(toolbar.load_unlabeled()))
    dialog = dialog_type(window, ("", "toolbar"))
    dialog.toolbar.changed.connect(window.show_toolbar)
    dialog.toolbar._reset()
    dialog.accept()
    check("labels: the default has them all", not icon_only("remove") and not toolbar.load_unlabeled())


# -- folded parts -----------------------------------------------------------------------------
def fold_checks(window, new_window):
    """Ends with another window, started with what the first one saved."""
    def double_click(splitter) -> None:
        QTest.mouseDClick(splitter.handle(1), LEFT)
        pump()

    top, main = window.top_split, window.main_split
    before = top.sizes(), main.sizes()
    double_click(top)
    check("fold: the settings away, the list has the room", top.sizes()[1] == 0
          and top.sizes()[0] > sum(before[0]) - 20 and main.sizes() == before[1], str(top.sizes()))
    double_click(main)
    check("fold: the log away", main.sizes()[1] == 0, str(main.sizes()))
    window.close()
    window = new_window()
    top, main = window.top_split, window.main_split
    check("fold: still so after a restart", top.sizes()[1] == 0 and main.sizes()[1] == 0,
          f"{top.sizes()} {main.sizes()}")
    double_click(top)
    double_click(main)
    after = top.sizes(), main.sizes()
    check("fold: back to the sizes before, in the room there is now", all(
        abs(one[0] / sum(one) - two[0] / sum(two)) < 0.01 for one, two in zip(before, after)),
        f"{before} {after}")
    window.close()
    window = new_window()
    check("fold: not folded after the next restart", window.top_split.sizes()[1] > 100
          and window.main_split.sizes()[1] > 50)
    return window


def main() -> int:
    REGISTRY.load([Path(__file__).resolve().parents[1] / "studio" / "tasks"])
    app = QApplication([])
    from studio.main_window import MainWindow

    def new_window():
        window = MainWindow()
        window.show()
        pump()
        return window

    window = new_window()
    window.resize(1300, 850)
    window.model.checks.ask = lambda _job: None
    width_checks(window)
    input_checks(window)
    order_checks(window)
    toolbar_checks(window)
    window = fold_checks(window, new_window)
    window.close()
    app.processEvents()
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
