"""Checks of what the job list tells and of edits that must not go wrong (no GPU, no real tools).

    .venv\\Scripts\\python.exe tools\\check_job_list.py

The Delete key and the question before removing, what keeps a waiting job from starting,
done jobs changed since they ran, a failed job's reason and log, the running task among
several, several jobs edited together, the workflow edited jobs came from, the mark of a
saved task on the page shown, and what the empty list says. Uses the test task in tools/test_tasks/wait and
a temporary data folder. Prints OK / NG per check; exit code 1 if any failed.
"""

from __future__ import annotations

import json
import shutil
import sys
import threading
import time
from pathlib import Path

from checklib import ROOT, check, finish, scratch

TEMP = scratch("studio-check-list-", task_path=["tasks"])

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from studio.job_list import result_role, result_text, task_number, task_parts  # noqa: E402
from studio.jobs.checks import changed_since_run  # noqa: E402
from studio.jobs.job import CANCELED, DONE, FAILED, RUNNING, SKIPPED, WAITING, Job, TaskEntry  # noqa: E402
from studio.jobs.model import job_row, job_tooltip, short_error  # noqa: E402
from studio.jobs.plan import intermediate_size, planned_output, work_dir  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.jobs.saving import Saving, saving_of  # noqa: E402
from studio.jobs.store import load_queue, queue_file, save_queue  # noqa: E402
from studio.flow_bar import OUTPUT_PAGE, task_page  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

COPY_TOML = '''label = "Copy (test)"
command = ["{python}", "-c", "import shutil, sys; shutil.copyfile(sys.argv[1], sys.argv[2])", "{input}", "{output}"]
[progress]
format = "none"
'''


def wait(seconds=0, fail_at=0, frames=5) -> TaskEntry:
    return TaskEntry("wait", {"seconds": seconds, "frames": frames, "fail_at": fail_at,
                              "ignore_cancel": False})


def clip(name: str) -> Path:
    path = TEMP / "in" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"video" * 100)
    return path


def pump(seconds: float = 0.0) -> None:
    end = time.monotonic() + seconds
    while True:
        QApplication.processEvents()
        if time.monotonic() >= end:
            return
        time.sleep(0.01)


def checked(window) -> None:
    """Wait until what keeps the waiting jobs from starting has been looked for."""
    window.model._recheck.stop()
    window.model._check_waiting()
    end = time.monotonic() + 10
    while window.model.checks.busy and time.monotonic() < end:
        pump(0.01)
    pump()


# -- the line of tasks ----------------------------------------------------------------------
def line_checks() -> None:
    names = ["First", "Second", "Third", "Fourth"]

    def line(current, room) -> str:
        return "".join(text for text, _ in task_parts(names, current, " > ", room, len))

    check("line: all of them when they fit", line(2, 100) == "First > Second > Third > Fourth")
    check("line: waiting: cut at the end as before", line(None, 10) == "First > Second > Third > Fourth")
    check("line: the first ones left out for the running one",
          line(2, 25) == "... > Third > Fourth", line(2, 25))
    check("line: only as many as needed", line(2, 27) == "... > Second > Third > Fourth", line(2, 27))
    check("line: no room: the running one from its start", line(3, 4) == "Fourth", line(3, 4))
    marked = [i for text, i in task_parts(names, 2, " > ", 25, len) if text.endswith("Third")]
    check("line: the running one is known by its number", marked == [2], str(marked))
    job = Job(inputs=["C:\\a.mp4"], tasks=[wait(), wait(), wait()], status=RUNNING, current_task=1)
    check("line: 2/3 for a running job", task_number(job_row(job)) == "2/3")
    job.status = FAILED
    check("line: no number when it does not run", task_number(job_row(job)) == "")
    job = Job(inputs=["C:\\a.mp4"], tasks=[wait()], status=RUNNING, current_task=0)
    check("line: no number for a single task", task_number(job_row(job)) == "")
    check("error: in one line", short_error("a\nb") == "a" and short_error("") == "")
    check("error: with what a first line introduces", short_error("Cannot read x:\n  no such file\nmore")
          == "Cannot read x: no such file")


# -- removing --------------------------------------------------------------------------------
def remove_checks(window) -> None:
    asked: list[str] = []
    answer = [QMessageBox.StandardButton.No]
    QMessageBox.question = staticmethod(lambda _p, _t, text, *a, **k: asked.append(text) or answer[0])
    model = window.model
    waiting = Job(inputs=[str(clip("waiting.mkv"))], tasks=[wait(frames=7), wait()])
    done = Job(inputs=[str(clip("done.mkv"))], tasks=[wait()])
    failed = Job(inputs=[str(clip("failed.mkv"))], tasks=[wait(), wait(fail_at=1)])
    for job in (done, failed):
        run_job(job, threading.Event())
    model.add([waiting, done, failed])
    window.show()
    window.activateWindow()
    pump(0.05)

    window._reselect([waiting])
    window.job_panel._choose_page(task_page(0))
    pump()
    field = window.job_panel._editor.frames
    field.setFocus()
    pump()
    check("delete key: (the focus is on a setting)", field.hasFocus())
    QTest.keyClick(field, Qt.Key.Key_Delete)
    pump()
    check("delete key: with the focus on a setting nothing is removed",
          waiting in model.jobs and not asked, str(asked))
    # A field takes the key itself; a dropdown or a button does not.
    for widget in (window.job_panel.workflow_combo, window.job_panel.save_workflow_button,
                   window.job_panel.bar.buttons()[0], window.global_log):
        widget.setEnabled(True)
        widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        widget.setFocus()
        pump()
        QTest.keyClick(widget, Qt.Key.Key_Delete)
        pump()
        check(f"delete key: nor with the focus on a {type(widget).__name__}",
              widget.hasFocus() and waiting in model.jobs and not asked, str(asked))

    def press() -> None:
        asked.clear()
        window.job_list.setFocus()
        pump()
        QTest.keyClick(window.job_list, Qt.Key.Key_Delete)
        pump()

    window._reselect([waiting])
    press()
    check("delete key: in the list: asks", len(asked) == 1 and waiting in model.jobs, str(asked))
    check("remove: no intermediate files named when there are none", "\n" not in asked[0], asked[0])
    window._reselect([failed])
    press()
    check("remove: a failed job's intermediate files are named",
          intermediate_size(failed) == 500 and "500 B" in asked[0], asked[0])
    check("remove: No keeps the job and its files", failed in model.jobs and work_dir(failed).is_dir())
    asked.clear()
    window._remove_by_status((FAILED, CANCELED), "none", "{count}?", "{count} removed")
    check("remove by status: names them, too", len(asked) == 1 and "500 B" in asked[0], str(asked))
    window._reselect([done])
    press()
    check("remove: a done job without a question", not asked and done not in model.jobs, str(asked))
    run_job(done, threading.Event())
    done.tasks[0].values["frames"] = 6
    model.add([done])
    window._reselect([done])
    press()
    check("remove: a done job changed since asks", len(asked) == 1 and done in model.jobs)
    answer[0] = QMessageBox.StandardButton.Yes
    window._reselect([waiting, done, failed])
    press()
    check("remove: Yes removes all of them, asking once",
          len(asked) == 1 and not model.jobs and not work_dir(failed).exists(), str(asked))
    asked.clear()
    window._remove_selected()
    check("remove: nothing selected: no question", not asked)


class _Windows(QObject):
    """Notes the parts of a window that come up as windows of their own."""

    def __init__(self):
        super().__init__()
        self.shown: list[str] = []

    def eventFilter(self, widget, event) -> bool:
        if event.type() == QEvent.Type.Show and widget.isWidgetType() and widget.isWindow():
            self.shown.append(type(widget).__name__)
        return False


def window_checks(window) -> None:
    """Settings made again before they were shown (several jobs selected at once)."""
    jobs = [Job(inputs=[str(clip(f"w{i}.mkv"))], tasks=[wait() for _ in range(i)]) for i in (1, 2, 3)]
    window.model.add(jobs)
    pump()
    watch = _Windows()
    QApplication.instance().installEventFilter(watch)
    window._reselect(jobs)
    pump(0.05)
    QApplication.instance().removeEventFilter(watch)
    check("select several: no part of the settings comes up as a window", not watch.shown,
          str(watch.shown))
    check("select several: the window stays the active one", window.isActiveWindow())
    window.model.remove(jobs)


# -- what keeps a job from starting -------------------------------------------------------------
def problem_checks(window) -> None:
    model = window.model
    path = clip("gone.mkv")
    job = Job(inputs=[str(path)], tasks=[wait()])
    bad = Job(inputs=[str(path)], tasks=[wait(frames=0)])
    skipped = Job(inputs=[str(path)], tasks=[wait(frames=0)], status=SKIPPED)
    model.add([job, bad, skipped])
    checked(window)
    check("problem: none for a job that can start", model.problem(job) == ""
          and result_text(job_row(job, model.problem(job))) == "")
    row = job_row(bad, model.problem(bad))
    check("problem: shown for one that cannot", "Frames must be at least 1" in result_text(row)
          and result_role(row) == "warning", result_text(row))
    check("problem: in the tooltip", "Frames must be at least 1" in job_tooltip(bad, model.problem(bad)))
    check("problem: not for a skipped job", model.problem(skipped) == "")
    path.unlink()
    checked(window)
    check("problem: a file that is gone", "gone.mkv" in model.problem(job), model.problem(job))
    clip("gone.mkv")
    checked(window)
    check("problem: and back", model.problem(job) == "", model.problem(job))
    bad.tasks[0].values = {**bad.tasks[0].values, "frames": 3}
    window._jobs_edited([bad])
    end = time.monotonic() + 10
    while model.problem(bad) and time.monotonic() < end:
        pump(0.02)
    check("problem: solved by an edit, on its own", model.problem(bad) == "", model.problem(bad))
    drawn: list = []
    model.dataChanged.connect(lambda a, _b, _r=None: drawn.append(a.row()))
    checked(window)
    check("problem: nothing drawn again when nothing changed", not drawn, str(drawn))
    model.dataChanged.disconnect()
    window.job_list.setModel(model)      # (its own connection went with it)
    model.remove([job, bad, skipped])


# -- changed since it ran --------------------------------------------------------------------------
def changed_checks(window) -> None:
    job = Job(inputs=[str(clip("ran.mkv"))], tasks=[wait(), wait(frames=9)])
    check("changed: not a job that has not run", not changed_since_run(job))
    run_job(job, threading.Event())
    check("changed: (done)", job.status == DONE, job.error)
    check("changed: not right after it ran", not changed_since_run(job))
    row = job_row(job)
    check("changed: the list as before", result_role(row) == "success" and not row.changed)
    before = dict(job.tasks[1].values)

    window.model.add([job])
    window._reselect([job])
    panel = window.job_panel
    panel._choose_page(task_page(1))
    pump()
    check("changed: no note", not panel.requeue_button.isVisible() and panel.changed_note.text() == "")
    places = [panel.bar.y(), panel.pages.y(), panel.pages.height()]
    panel._values_edited(1, {**before, "frames": 8})
    pump()
    row = job_row(job)
    check("changed: by a setting", changed_since_run(job) and job.status == DONE and row.changed
          and result_role(row) == "warning", result_text(row))
    check("changed: noted with a button", panel.requeue_button.isVisible()
          and panel.changed_note.text() != "")
    check("changed: nothing on the page moves", places == [
        panel.bar.y(), panel.pages.y(), panel.pages.height()], str(places))
    panel._values_edited(1, before)
    pump()
    check("changed: not when it is set back", not changed_since_run(job)
          and not panel.requeue_button.isVisible())
    for name, change, undo in (
            ("the output's name", lambda: setattr(job.tasks[-1], "saving", {"name": "x"}),
             lambda: setattr(job.tasks[-1], "saving", {})),
            ("a saved output", lambda: setattr(job.tasks[0], "saving", Saving(place="input").to_dict()),
             lambda: setattr(job.tasks[0], "saving", {})),
            ("one more task", lambda: job.tasks.append(wait()), lambda: job.tasks.pop()),
            ("the order of files", lambda: job.inputs.append("C:\\b.mkv"), lambda: job.inputs.pop())):
        change()
        now = changed_since_run(job)
        undo()
        check(f"changed: by {name}, and back", now and not changed_since_run(job))
    wait_type = REGISTRY.get("wait")
    wait_type.fingerprint = lambda values: str(values["frames"])     # (as a preset's name)
    job.tasks[1].values["seconds"] = 0.001
    check("changed: not by what the output does not depend on", not changed_since_run(job))

    # Saved with the queue; settings in an earlier form are upgraded the same way.
    del wait_type.fingerprint
    job.tasks[1].values["seconds"] = 0
    save_queue([job])
    check("changed: saved with the queue", not changed_since_run(load_queue()[0]))
    wait_type.upgrade_values = lambda values: {**values, "frames": values["frames"] * 2}
    loaded = load_queue()[0]
    check("changed: not by settings read in a newer form", loaded.tasks[1].values["frames"] == 18
          and not changed_since_run(loaded))
    del wait_type.upgrade_values
    data = json.loads(queue_file().read_text("utf-8"))
    data["jobs"][0]["ran"] = {"inputs": 3}
    queue_file().write_text(json.dumps(data), "utf-8")
    loaded = load_queue()
    check("changed: a record that cannot be read is only forgotten",
          len(loaded) == 1 and loaded[0].ran == {} and not changed_since_run(loaded[0]))
    del data["jobs"][0]["ran"]
    queue_file().write_text(json.dumps(data), "utf-8")
    check("changed: a queue without it is read", len(load_queue()) == 1)

    panel._values_edited(1, {**before, "frames": 8})
    pump()
    panel.requeue_button.click()
    pump()
    check("changed: the button requeues it", job.status == WAITING and job.ran == {}
          and not panel.requeue_button.isVisible())
    window.model.remove([job])


# -- a failed job --------------------------------------------------------------------------------
def failed_checks(window) -> None:
    job = Job(inputs=[str(clip("fails.mkv"))], tasks=[wait(), wait(fail_at=1)])
    run_job(job, threading.Event())
    window.model.add([job])
    panel = window.job_panel
    window._reselect([job])
    pump()
    check("failed: the reason on the settings tab", panel.notice.isVisible()
          and "on purpose" in panel.notice.text() and "2" in panel.notice.text(), panel.notice.text())
    window.tabs.setCurrentWidget(panel)
    panel.log_button.click()
    check("failed: its button shows the log", window.tabs.currentWidget() is window.job_log
          and "on purpose" in window.job_log.toPlainText())
    window.tabs.setCurrentWidget(panel)
    ran = list(job.log)
    job.log.clear()                      # as after the app was started again
    window._show_job_log()
    check("failed: the log of an earlier start is read from its working folder",
          window.job_log.toPlainText().splitlines() == ran)
    job.error = job.tasks[1].error = "\n".join(f"line {i} <b>" for i in range(30))
    panel.refresh()
    check("failed: a long error is cut, its characters as they are",
          len(panel.notice.text().splitlines()) == 7 and "line 0 <b>" in panel.notice.text())
    window._requeue()
    check("failed: nothing said once it waits again", not panel.notice.isVisible()
          and not panel.log_button.isVisible())
    window.model.remove([job])


# -- several jobs edited together ----------------------------------------------------------------
def together_checks(window) -> None:
    panel = window.job_panel
    question = QMessageBox.question
    a = Job(inputs=[str(clip("a.mkv"))], tasks=[wait(frames=11), wait(frames=12)])
    b = Job(inputs=[str(clip("b.mkv"))], tasks=[wait(frames=21), wait(frames=22)])
    other = Job(inputs=[str(clip("c.mkv"))], tasks=[TaskEntry("copy", {})])
    window.model.add([a, b, other])

    def frames(job) -> list:
        return [task.values.get("frames") for task in job.tasks]

    # The same kinds of tasks: each change is made in each job.
    window._reselect([a, b])
    panel._choose_page(task_page(0))
    pump()
    check("together: editable", not panel.tasks_locked and panel.add_button.isEnabled())
    check("together: the note says what goes to the others", panel.tasks_note.isVisible())
    panel._add_task(REGISTRY.get("wait"), 1)
    check("together: a task added to both, the others' settings kept",
          frames(a) == [11, 30, 12] and frames(b) == [21, 30, 22], f"{frames(a)} {frames(b)}")
    check("together: (each its own copy)", a.tasks[1] is not b.tasks[1]
          and a.tasks[1].id != b.tasks[1].id)
    panel._move_task(2, 0)
    check("together: moved in both", frames(a) == [12, 11, 30] and frames(b) == [22, 21, 30],
          f"{frames(a)} {frames(b)}")
    panel._remove_task(2)
    check("together: removed from both", frames(a) == [12, 11] and frames(b) == [22, 21])
    a.tasks[0].saving = Saving(place="input", name="{name}-a").to_dict()
    b.tasks[0].saving = Saving(place="input", name="{name}-b").to_dict()
    panel.show_file(0)
    panel._file_edited(0, {"keep": False})
    check("together: of a saved output, too, only what was changed",
          saving_of(b.tasks[0]) == Saving(place="input", name="{name}-b", keep=False)
          and saving_of(a.tasks[0]).keep is False, str(b.tasks[0].saving))
    panel._file_edited(0, {"keep": True})
    check("together: and a default chosen again", saving_of(b.tasks[0]).keep is True
          and saving_of(b.tasks[0]).name == "{name}-b", str(b.tasks[0].saving))

    # Other kinds of tasks: not editable together.
    window._reselect([a, other])
    panel._choose_page(task_page(0, 0))
    pump()
    before = [frames(a), [t.type for t in other.tasks]]
    check("other tasks: said, with a button", panel.notice.isVisible() and panel.match_button.isVisible())
    check("other tasks: locked", panel.tasks_locked and not panel.add_button.isEnabled()
          and not panel.bar.movable)
    panel._values_edited(0, {**a.tasks[0].values, "frames": 99})
    panel._file_edited(0, {"place": "output"})
    panel.show_file(0)
    check("other tasks: a file on the way is locked", not panel.output_page.place.isEnabled())
    panel.show_file(1)
    check("other tasks: the output's settings are not", panel.output_page.place.isEnabled())
    panel._add_task(REGISTRY.get("wait"), 0)
    panel._remove_task(0)
    panel._move_task(0, 1)
    check("other tasks: nothing changes them", [frames(a), [t.type for t in other.tasks]] == before
          and saving_of(a.tasks[0]).name == "{name}-a")
    panel._choose_page(OUTPUT_PAGE)
    page = panel.output_page
    page.place.setCurrentIndex(page.place.findData("folder"))
    page.place.activated.emit(page.place.currentIndex())
    page.folder.setText("D:\\out")
    page.folder.setModified(True)
    page._typed()
    check("other tasks: the output's folder is still for all", all(
        saving_of(job.tasks[-1]).folder == "D:\\out" and Path(planned_output(job)).parent
        == Path("D:\\out") for job in (a, other)), f"{a.tasks[-1].saving} {other.tasks[-1].saving}")
    asked: list[str] = []
    QMessageBox.question = staticmethod(
        lambda _p, _t, text, *_a, **_k: asked.append(text) or QMessageBox.StandardButton.No)
    panel.match_button.click()
    check("other tasks: the button asks", len(asked) == 1 and "a.mkv" in asked[0]
          and [t.type for t in other.tasks] == ["copy"], str(asked))
    QMessageBox.question = staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    panel.match_button.click()
    pump()
    check("other tasks: then the others have the first job's", frames(other) == frames(a)
          and other.tasks[0] is not a.tasks[0] and not panel.tasks_locked
          and not panel.match_button.isVisible())
    b.status = RUNNING
    window._reselect([a, b])
    pump()
    check("running: locked, without that button", panel.tasks_locked and panel.notice.isVisible()
          and not panel.match_button.isVisible())
    b.status = WAITING
    QMessageBox.question = question
    window.model.remove([a, b, other])


def counts_checks(window) -> None:
    job = Job(inputs=[str(clip("run.mkv"))], tasks=[wait(), wait()], status=RUNNING, current_task=1)
    job.tasks[1].status, job.tasks[1].fps = RUNNING, 10.0
    job.tasks[1].frames_done, job.tasks[1].frames_total = 100, 700
    check("counts: which task, and its time left", "2/2" in window._running_note(job)
          and "0:01:00" in window._running_note(job), window._running_note(job))
    job.tasks[1].fps = 0.0
    check("counts: the time unknown: which task", window._running_note(job) == "&nbsp;(2/2)")
    single = Job(inputs=job.inputs, tasks=[wait()], status=RUNNING, current_task=0)
    check("counts: a single task, unknown: nothing", window._running_note(single) == "")


def workflow_checks(window) -> None:
    """The settings tab names the workflow the tasks were taken from, also once edited."""
    panel, store = window.job_panel, window.workflows
    combo = panel.workflow_combo
    store.put("Slow", [wait(1)])
    store.put("Two", [wait(), wait()])
    a, b = (Job(inputs=[str(clip(name))], tasks=[wait(1)], workflow="Slow")
            for name in ("wa.mkv", "wb.mkv"))
    window.model.add([a, b])
    panel.set_jobs([a, b])
    plain = combo.toolTip()
    check("workflow: not edited: its name", combo.currentText() == "Slow")
    panel._values_edited(0, {**a.tasks[0].values, "frames": 9})
    check("workflow: a setting edited: its name, changed",
          combo.currentText() == "Slow (changed)" and "Slow" in combo.toolTip()
          and combo.toolTip() != plain, combo.currentText())
    panel._values_edited(0, {**a.tasks[0].values, "frames": 5})
    check("workflow: set back: its name", combo.currentText() == "Slow"
          and combo.toolTip() == plain, combo.currentText())
    panel._choose_page(task_page(0, 0))
    panel._file_edited(0, {"existing": "any"})
    check("workflow: where a task is saved edited: changed", combo.currentText() == "Slow (changed)",
          combo.currentText())
    question = QMessageBox.question
    asked: list = []
    QMessageBox.question = staticmethod(
        lambda *args, **kwargs: asked.append(args) or QMessageBox.StandardButton.Yes)
    try:
        row = combo.findData("Slow")
        combo.setCurrentIndex(row)
        panel._workflow_chosen(row)
    finally:
        QMessageBox.question = question
    check("workflow: chosen again: set back, asked first", len(asked) == 1
          and combo.currentText() == "Slow" and not saving_of(a.tasks[0]).saved,
          f"{len(asked)} {combo.currentText()}")
    b.workflow = "Two"
    panel._values_edited(0, {**a.tasks[0].values, "frames": 9})
    check("workflow: edited jobs of different ones: mixed", combo.currentText() == "(mixed)",
          combo.currentText())
    b.workflow = "Slow"
    window._save_timer.stop()
    error = combo.organizer.rename("Slow", "Slower")
    panel.refresh()
    check("workflow: renamed: the jobs keep it, the queue is saved", error == ""
          and a.workflow == b.workflow == "Slower" and window._save_timer.isActive()
          and combo.currentText() == "Slower (changed)", f"{error} {combo.currentText()}")
    store.delete("Slower")
    panel.refresh()
    check("workflow: deleted: not a saved one", combo.currentText() == "(not a saved workflow)",
          combo.currentText())
    store.delete("Two")
    panel.set_jobs([])
    window.model.remove([a, b])


def mark_checks(window) -> None:
    """A saved task's dot has a ring on the button of the page shown (its color may be the
    dot's own)."""
    panel = window.job_panel
    first = wait()
    first.saving = Saving(place="input", name="{name}-kept").to_dict()
    job = Job(inputs=[str(clip("mark.mkv"))], tasks=[first, wait()])
    window.model.add([job])
    panel.set_jobs([job])

    def ring(page) -> bool:
        panel._choose_page(page)
        pump()
        chip = next(c for c in panel.bar.buttons() if c.page == task_page(0, 0))
        image = chip.grab().toImage()
        scale = image.devicePixelRatio()
        middle = chip.width() - chip.DOT / 2 - 2
        light = chip.palette().color(chip.palette().ColorRole.HighlightedText)
        # Just left of the dot, at the height of its middle.
        found = image.pixelColor(int((middle - chip.DOT / 2 - 0.8) * scale),
                                 int((2 + chip.DOT / 2) * scale))
        return chip.mark != "" and all(abs(x - y) < 90 for x, y in zip(
            found.getRgb()[:3], light.getRgb()[:3])) and chip.isChecked()

    check("mark: on the page shown: a ring around it", ring(task_page(0, 0)))
    check("mark: on another page: none", not ring(task_page(1, 0)))
    panel.set_jobs([])
    window.model.remove([job])


def toolbar_checks(window) -> None:
    """In a narrow window the workflow box loses its label, not the toolbar its counts."""
    from PySide6.QtWidgets import QToolButton

    job = Job(inputs=[str(clip("toolbar.mkv"))], tasks=[wait()])
    window.model.add([job])
    bar, size = window.toolbar, window.size()
    more = next(b for b in bar.findChildren(QToolButton) if b.objectName() == "qt_toolbar_ext_button")
    seen = []
    for extra in (60, -30, 10, 60):          # (10 more than it needs: not shown again yet)
        window.new_jobs_action.setVisible(True)
        full = bar.sizeHint().width()
        window.new_jobs_action.setVisible(extra not in (10,))
        window.resize(window.width() + full + extra - bar.width(), window.height())
        pump()
        seen.append((window.new_jobs_label.isVisible(), window.counts_label.isVisible(),
                     more.isVisible()))
    check("toolbar: \"New jobs:\" only while all has room", seen == [
        (True, True, False), (False, True, False), (False, True, False), (True, True, False)],
        str(seen))
    window.resize(size)
    window.model.remove([job])


def hint_checks(window) -> None:
    """The empty list says how to begin; with a job it does not."""
    window.model.remove(list(window.model.jobs))
    jobs = window.job_list

    def drawn() -> bool:
        pump()
        image = jobs.viewport().grab().toImage()
        middle = image.width() // 2
        colors = {image.pixel(x, y) for x in range(middle - 60, middle + 60, 2)
                  for y in range(image.height() // 5, image.height() * 3 // 5, 2)}
        return len(colors) > 3

    title, lines = jobs._hint
    check("empty list: says how to begin", "Drop" in title and drawn())
    check("empty list: no workflow chosen: where to add the tasks", "＋" in lines[-1], lines[-1])
    window.workflows.put("Mine", [wait()])
    window._fill_workflows()
    window._workflow_chosen(window.workflow_combo.findData("Mine"))
    check("empty list: the workflow new jobs get", "Mine" in jobs._hint[1][-1], str(jobs._hint))
    window.workflows.rename("Mine", "Ours")
    window._fill_workflows()
    check("empty list: its new name", "Ours" in jobs._hint[1][-1], str(jobs._hint))
    window.workflows.delete("Ours")
    window._fill_workflows()
    check("empty list: deleted: none", "＋" in jobs._hint[1][-1], str(jobs._hint))
    job = Job(inputs=[str(clip("hint.mkv"))], tasks=[wait()])
    window.model.add([job])
    check("a job in the list: no hint", not drawn())
    window.model.remove([job])
    check("the last job removed: the hint again", drawn())


def main() -> int:
    tasks = TEMP / "tasks"
    tasks.mkdir()
    shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", tasks / "wait")
    (tasks / "copy").mkdir()
    (tasks / "copy" / "task.toml").write_text(COPY_TOML, encoding="utf-8")
    REGISTRY.load(task_directories())
    app = QApplication([])
    line_checks()
    from studio.main_window import MainWindow

    window = MainWindow()
    window.resize(1200, 800)
    remove_checks(window)
    window_checks(window)
    problem_checks(window)
    changed_checks(window)
    failed_checks(window)
    together_checks(window)
    counts_checks(window)
    workflow_checks(window)
    mark_checks(window)
    toolbar_checks(window)
    hint_checks(window)
    window.close()
    app.processEvents()
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
