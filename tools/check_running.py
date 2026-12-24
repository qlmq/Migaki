"""Checks of what runs and how the user is told (no GPU, no real tools).

    .venv\\Scripts\\python.exe tools\\check_running.py

Tasks that are off, duplicated jobs, running only the selected jobs, stopping after the
running one, the notification at the end and the double click that opens the output. Uses
the test task in tools/test_tasks/wait and a temporary data folder; no notification is
shown and nothing is opened. Prints OK / NG per check; exit code 1 if any failed.
"""

from __future__ import annotations

import json
import shutil
import sys
import threading
import time
from pathlib import Path

from checklib import ROOT, check, finish, output_as, scratch

TEMP = scratch("studio-check-running-", task_path=["tasks"])

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox  # noqa: E402

from studio import job_panel, main_window, notify  # noqa: E402
from studio.flow_bar import task_page  # noqa: E402
from studio.jobs.checks import changed_since_run, job_problems  # noqa: E402
from studio.jobs.job import CANCELED, DONE, FAILED, RUNNING, SKIPPED, WAITING, Job, TaskEntry  # noqa: E402
from studio.jobs.model import job_row, job_tooltip  # noqa: E402
from studio.jobs.plan import OFF, RUN, USE, decide, plan_tasks, planned_output, saved_states  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.jobs.saving import NUMBER, REPLACE, Saving, saving_of  # noqa: E402
from studio.jobs.store import load_queue, queue_file, save_queue  # noqa: E402
from studio.jobs.workflows import WorkflowStore, workflows_file  # noqa: E402
from studio.preview_input import can_make  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402



def wait(seconds=0, fail_at=0, frames=5, off=False, name="") -> TaskEntry:
    saving = Saving(name=name).to_dict() if name else {}
    return TaskEntry("wait", {"seconds": seconds, "frames": frames, "fail_at": fail_at,
                              "ignore_cancel": False}, off=off, saving=saving)


def clip(name: str) -> Path:
    path = TEMP / "in" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"video" * 100)
    return path


class ShownMenu(QMenu):
    """A context menu that is not opened: ``last`` is the one that would have been."""
    last: QMenu | None = None

    def exec(self, *_args):
        ShownMenu.last = self


def menu_of(module, open_menu) -> dict:
    """The actions, by text, of the menu ``open_menu`` opens in ``module``."""
    module.QMenu = ShownMenu
    try:
        open_menu()
    finally:
        module.QMenu = QMenu
    return {x.text().split("\t")[0]: x for x in ShownMenu.last.actions() if x.text()}


def job_of(name: str, *tasks: TaskEntry, **more) -> Job:
    return Job(inputs=[str(clip(name))], tasks=list(tasks), **more)


def run(job: Job) -> list[str]:
    run_job(job, threading.Event())
    return job.log


def pump(until=lambda: False, seconds: float = 0.0) -> bool:
    """Events for ``seconds``, or until ``until()`` (True) for at most that long."""
    end = time.monotonic() + seconds
    while True:
        QApplication.processEvents()
        if until():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.01)


# -- tasks that are off -----------------------------------------------------------------
def off_plan_checks() -> None:
    job = job_of("plan.mkv", wait(frames=3, name="{name}_a"), wait(frames=4, name="{name}_b", off=True),
                 wait(frames=5, name="{name}_c"))
    without = Job(inputs=job.inputs, tasks=[job.tasks[0], job.tasks[2]])
    plans, others = plan_tasks(job), plan_tasks(without)
    check("off: the other tasks' files are those of a job without it",
          [plans[0].fingerprint, plans[2].fingerprint] == [p.fingerprint for p in others])
    check("off: the output's name is as without it",
          Path(planned_output(job)).stem == "plan_a_c", planned_output(job))
    check("off: it does nothing", decide(job, plans)[0] == [RUN, OFF, RUN]
          and not plans[1].final and not plans[1].writes)
    job.tasks[1].saving = Saving(place="input", name="{name}_b").to_dict()
    check("off: no saved file of it", saved_states(job) == {} and job_problems(job) == [])
    (TEMP / "in" / "plan_a_b.mkv").write_bytes(b"the user's")
    check("off: a file at its place is no problem", job_problems(job) == [])
    job.tasks[1].off = False
    check("on again: it is", any("plan_a_b" in p for p in job_problems(job)), str(job_problems(job)))
    job.tasks[2].off = True
    job.tasks[1].saving = {}
    plans = plan_tasks(job)
    check("the last one off: the one before it writes the output",
          plans[1].final and Path(planned_output(job)).name.startswith("plan_a.")
          and not plans[2].final, planned_output(job))
    for task in job.tasks:
        task.off = True
    check("all off: the job cannot start, no output", len(job_problems(job)) == 1
          and planned_output(job) == "", str(job_problems(job)))
    unknown = job_of("unknown.mkv", TaskEntry("not-there", {}, off=True), wait())
    check("off: a kind of task not there is no problem", job_problems(unknown) == []
          and Path(planned_output(unknown)).suffix != "")
    script = job_of("script.mkv", TaskEntry("avisynth", REGISTRY.get("avisynth").default_values()),
                    TaskEntry("ffmpeg", REGISTRY.get("ffmpeg").default_values()))
    before = [p for p in job_problems(script) if "after" in p]
    script.tasks[1].off = True
    after = [p for p in job_problems(script) if "after" in p]
    check("off: the task that reads a script: the script cannot be the output",
          len(after) == len(before) + 1, f"{before} {after}")
    index = job_of("disc.vob", TaskEntry("dgindex", REGISTRY.get("dgindex").default_values()),
                   TaskEntry("avisynth", REGISTRY.get("avisynth").default_values()))
    check("preview: the task before runs for it", can_make(index, 1))
    index.tasks[0].off = True
    check("preview: off: nothing to run for it", not can_make(index, 1))
    index.tasks[0].off, index.tasks[1].off = False, True
    check("preview: none for a task that is off", not can_make(index, 1))


def off_run_checks() -> None:
    job = job_of("run.mkv", wait(), wait(fail_at=2, off=True), wait(frames=7))
    log = run(job)
    check("off: the job runs without it", job.status == DONE and Path(job.result_path).is_file(),
          job.error)
    check("off: the log says so", any("[2/3]" in line for line in log) and "Off, not run" in log)
    check("off: the job's frames are the others'", job.output_frames() == 7)
    check("off: the list strikes it out, the tooltip says so", job_row(job).off == (1,)
          and "— Off" in job_tooltip(job).splitlines()[3], job_tooltip(job))
    check("off: done, not changed", not changed_since_run(job))
    job.tasks[1].values["frames"] = 99
    check("off: its settings changed: the job is not", not changed_since_run(job))
    job.tasks[1].off = False
    check("turned on: the job is changed", changed_since_run(job))
    job.tasks[1].off, job.tasks[2].off = True, True
    check("another turned off: the job is changed", changed_since_run(job))
    # What it made before is used when it is turned on again.
    job = job_of("again.mkv", wait(frames=3), wait(frames=4), wait(fail_at=2))
    run(job)
    made = job.tasks[1].output
    check("(failed in the last task)", job.status == FAILED and Path(made).is_file())
    job.requeue()
    job.tasks[1].off = True
    check("turned off after it ran: the ones after it read the one before",
          decide(job, plan_tasks(job))[0] == [USE, OFF, RUN])
    run(job)
    check("(failed again)", job.status == FAILED and job.current_task == 2)
    job.requeue()
    job.tasks[1].off = False
    job.tasks[2].values["fail_at"] = 0
    check("turned on again: its file from before is used",
          decide(job, plan_tasks(job))[0] == [USE, USE, RUN])
    log = run(job)
    check("turned on again: the job is done", job.status == DONE
          and sum(line.startswith("Reusing ") for line in log) == 1 + 1, "\n".join(log))


def off_saved_checks() -> None:
    job = job_of("kept.mkv", wait(), wait(off=True))
    save_queue([job])
    check("off: kept in the queue", [t.off for t in load_queue()[0].tasks] == [False, True])
    data = job.to_dict()
    for task in data["tasks"]:
        del task["off"]
    check("a queue from before: every task on", not any(t.off for t in Job.from_dict(data).tasks))
    data["tasks"][0]["off"] = 1
    try:
        Job.from_dict(data)
        check("off: neither true nor false: refused", False)
    except ValueError:
        check("off: neither true nor false: refused", True)
    try:
        Job.from_dict({**job.to_dict(), "status": True})
        check("true where a text is due: refused", False)
    except ValueError:
        check("true where a text is due: refused", True)
    done = job_of("ran.mkv", wait(), wait(off=True))
    run(done)
    data = done.to_dict()
    for task in data["ran"]["tasks"][:1]:
        del task["off"]
    queue_file().write_text(json.dumps({"version": 1, "jobs": [data]}), encoding="utf-8")
    loaded = load_queue()
    check("a done job from before: not changed", len(loaded) == 1
          and loaded[0].ran != {} and not changed_since_run(loaded[0]))
    queue_file().unlink()
    store = WorkflowStore()
    store.put("Half", job.tasks)
    text = json.loads(workflows_file().read_text(encoding="utf-8"))
    check("off: kept in a workflow (only where it is)", [t.get("off") for t in
          text["workflows"][0]["tasks"]] == [None, True]
          and [t.off for t in WorkflowStore().find("Half").tasks] == [False, True])
    store.delete("Half")


def off_window_checks(window) -> None:
    panel = window.job_panel
    a = job_of("ga.mkv", wait(frames=3), wait(frames=4), wait())
    b = job_of("gb.mkv", wait(frames=5), wait(frames=6), wait())
    window.workflows.put("Three", a.tasks)
    a.workflow = "Three"
    window.model.add([a, b])
    window._reselect([a, b])
    panel._choose_page(task_page(1, 0))

    def menu(index: int) -> dict:
        return menu_of(job_panel, lambda: panel._task_menu(index, QPoint()))

    menu(1)["Turn off (keeps its settings)"].trigger()
    check("off: in all of the selected jobs, their settings kept",
          a.tasks[1].off and b.tasks[1].off and not a.tasks[0].off
          and (a.tasks[1].values["frames"], b.tasks[1].values["frames"]) == (4, 6))
    chip = next(c for c in panel.bar.buttons() if c.page == task_page(1, 0))
    check("off: its button is struck out, the others not", chip.font().strikeOut() and chip.off
          and sum(c.font().strikeOut() for c in panel.bar.buttons()) == 1
          and "Off" in chip.parentWidget().toolTip())
    check("off: the page says so", "Off" in panel.tabs.note, panel.tabs.note)
    panel._values_edited(1, {**a.tasks[1].values, "frames": 8})
    check("off: its settings can still be edited", a.tasks[1].values["frames"] == 8)
    a.tasks[1].values["frames"] = 4
    window._reselect([a])
    check("off: the workflow is changed", panel.workflow_combo.currentText() == "Three (changed)",
          panel.workflow_combo.currentText())
    menu(1)["Turn on"].trigger()
    check("turned on: not off, not changed", not a.tasks[1].off
          and panel.workflow_combo.currentText() == "Three"
          and not any(c.off for c in panel.bar.buttons()))
    a.status = RUNNING
    panel.refresh()
    check("running: neither", not menu(1)["Turn off (keeps its settings)"].isEnabled())
    a.status = WAITING
    window.workflows.delete("Three")
    window._remove([a, b])


# -- duplicating --------------------------------------------------------------------------
def duplicate_checks(window) -> None:
    source = output_as(job_of("dup.mkv", wait(frames=6), wait(off=True), workflow="W"),
                       "{name}-x")
    source.tasks[0].values["frames"] = 6
    source.tasks[0].values["seconds"] = 0
    other = job_of("other.mkv", wait())
    window.model.add([source, other])
    run(source)
    window.show()
    window.activateWindow()
    pump(seconds=0.05)
    window._reselect([source])
    window.job_panel._choose_page(task_page(0, 0))
    jobs = window.model.jobs
    for widget in (window.job_panel._editor.frames, window.job_list):
        widget.setFocus()
        pump()
        QTest.keyClick(widget, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
        pump()
        if widget is not window.job_list:
            check("Ctrl+D with the focus on a setting: nothing", widget.hasFocus() and len(jobs) == 2)
    copy = jobs[1]
    check("duplicate (Ctrl+D): after the job, selected, not run", len(jobs) == 3
          and jobs[0] is source and jobs[2] is other and window.selected_jobs() == [copy]
          and copy.status == WAITING and copy.ran == {} and copy.result_path == "")
    check("duplicate: the same settings, its own id", copy.id != source.id
          and copy.settings() == source.settings() and copy.workflow == "W"
          and copy.tasks[0].id != source.tasks[0].id and copy.tasks[0].status == WAITING)
    source.tasks[0].values["list"] = [1, 2]
    second = source.duplicate()
    second.tasks[0].values["list"].append(3)
    check("duplicate: its settings are its own", source.tasks[0].values["list"] == [1, 2])
    del source.tasks[0].values["list"]
    run(copy)
    check("duplicate: it writes a file of its own", copy.status == DONE
          and copy.result_path != source.result_path and Path(source.result_path).is_file(),
          f"{source.result_path} {copy.result_path}")
    full = output_as(job_of("full.mkv", wait()), path=str(TEMP / "out" / "exact.mkv"))
    copied = full.duplicate()
    check("duplicate: an output that replaces a file: the same folder and name, a number",
          saving_of(full.tasks[0]).existing == REPLACE and saving_of(copied.tasks[0])
          == Saving(place="folder", folder=str(TEMP / "out"), name="exact", existing=NUMBER),
          str(copied.tasks[0].saving))
    run(full)
    run(copied)
    check("duplicate: the first one's output stays", Path(full.result_path).is_file()
          and copied.status == DONE and copied.result_path != full.result_path, copied.error)
    other.skip()
    window._reselect([source, other])
    window._duplicate()
    check("duplicate: several: after the last, in order, skipped stays skipped",
          [j.name for j in window.model.jobs] == ["dup.mkv", "dup.mkv", "other.mkv", "dup.mkv",
                                                  "other.mkv"]
          and window.model.jobs[4].status == SKIPPED and window.model.jobs[3].status == WAITING)
    window._remove(list(window.model.jobs))


# -- which jobs run --------------------------------------------------------------------------
def queue_checks(window) -> None:
    ended = lambda: not window.runner.active and window.start_action.isEnabled()  # noqa: E731
    a, b, c = (job_of(f"q{n}.mkv", wait(0.5)) for n in "abc")
    window.model.add([a, b, c])
    window._reselect([b])
    window._start_selected()
    check("only the selected: said", window.runner.only_chosen
          and window.queue_label.text() == "Running the chosen jobs only", window.queue_label.text())
    window._start_selected()
    check("only the selected: the others wait", pump(ended, 10)
          and [j.status for j in (a, b, c)] == [WAITING, DONE, WAITING],
          str([j.status for j in (a, b, c)]))
    window._start_selected()
    check("only the selected: a done one is not run again", not window.runner.active
          and b.status == DONE and "Requeue" in window._events[-1][2])
    a.status, a.error = FAILED, "x"
    c.skip()
    window._reselect([a, b, c])
    window._start_selected()
    check("only the selected: failed and skipped ones, too", pump(ended, 10)
          and [j.status for j in (a, b, c)] == [DONE, DONE, DONE])
    for job in (a, b, c):
        job.requeue()
        job.tasks[0].values["seconds"] = 0.6
    window._start()
    check("stop after the running job: off at first", not window.stop_after_action.isChecked()
          and not window.runner.only_chosen and window.queue_label.text() == "Queue running")
    pump(lambda: window.runner.current is a and a.status == RUNNING, 5)
    window.stop_after_action.trigger()
    check("stop after the running job: said", window.runner.stopping
          and window.stop_after_action.isChecked()
          and window.queue_label.text() == "Stops after this job", window.queue_label.text())
    check("stop after the running job: it is finished, the next is not begun", pump(ended, 10)
          and [j.status for j in (a, b, c)] == [DONE, WAITING, WAITING]
          and not window.stop_after_action.isChecked(), str([j.status for j in (a, b, c)]))
    window._start()
    pump(lambda: window.runner.current is b and b.status == RUNNING, 5)
    window.stop_after_action.trigger()
    window.stop_after_action.trigger()
    check("changed one's mind: the queue goes on", not window.runner.stopping and pump(ended, 10)
          and [j.status for j in (a, b, c)] == [DONE, DONE, DONE])
    window._remove([a, b, c])


# -- telling the user -------------------------------------------------------------------------
def notifier_checks(window) -> None:
    """The icon and its messages (offscreen: nothing is shown; the calls are Qt's own)."""
    from PySide6.QtWidgets import QSystemTrayIcon

    available = QSystemTrayIcon.isSystemTrayAvailable
    notifier = notify.Notifier(window)
    clicks: list = []
    notifier.clicked.connect(lambda: clicks.append(1))
    try:
        QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: False)
        notifier.tell("Title", "Text")
        check("notifier: no notification area: no icon", notifier._icon is None)
        QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)
        notifier.tell("Title", "Text")
        notifier.tell("Title", "Text", True)
        check("notifier: an icon with the text", notifier._icon.isVisible()
              and "Text" in notifier._icon.toolTip())
    finally:
        QSystemTrayIcon.isSystemTrayAvailable = available
    notifier._icon.messageClicked.emit()
    notifier._icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    check("notifier: a click on either is told", len(clicks) == 2)
    notifier.clear()
    check("notifier: gone when the window is in front", not notifier._icon.isVisible())


def notify_checks(window) -> None:
    told: list[tuple] = []
    front = [False]
    window.notifier.tell = lambda title, text, warning=False: told.append((title, text, warning))
    window.notifier.in_front = lambda: front[0]
    ended = lambda: not window.runner.active and window.start_action.isEnabled()  # noqa: E731

    def finish_queue(*jobs: Job) -> list[tuple]:
        told.clear()
        window.model.add(list(jobs))
        window._start()
        pump(ended, 10)
        pump(seconds=0.05)
        return list(told)

    one = finish_queue(job_of("secret-name.mkv", wait()), job_of("secret-too.mkv", wait(fail_at=2)),
                       job_of("last.mkv", wait()))
    check("told once when the queue has finished", len(one) == 1 and "2 done" in one[0][1]
          and "1 failed" in one[0][1] and one[0][2], str(one))
    check("told without the files' names", "secret" not in str(one))
    window._remove(list(window.model.jobs))
    front[0] = True
    check("not told while the user is here", finish_queue(job_of("n1.mkv", wait())) == [])
    front[0] = False
    notify.save_wanted(False)
    check("not told when it is turned off", finish_queue(job_of("n2.mkv", wait())) == [])
    notify.save_wanted(True)
    window._reselect([])
    left = job_of("n4.mkv", wait())
    window.model.add([left])
    only = job_of("n3.mkv", wait())
    window.model.add([only])
    window._reselect([only])
    told.clear()
    window._start_selected()
    pump(ended, 10)
    pump(seconds=0.05)
    check("told what still waits", len(told) == 1 and "1 still waiting" in told[0][1]
          and not told[0][2], str(told))
    window._remove(list(window.model.jobs))
    told.clear()
    long = job_of("n5.mkv", wait(20))
    window.model.add([long])
    window._start()
    pump(lambda: long.status == RUNNING, 5)
    window.runner.stop(long)
    pump(ended, 10)
    pump(seconds=0.05)
    check("not told when the user stopped it", long.status == CANCELED and told == [], str(told))
    window._remove(list(window.model.jobs))
    from studio.shell.preferences import PreferencesDialog
    dialog = PreferencesDialog(window)
    check("preferences: on at first", dialog.notify.isChecked())
    dialog.notify.setChecked(False)
    dialog.accept()
    check("preferences: saved", not notify.wanted())
    notify.save_wanted(True)


def open_checks(window) -> None:
    opened: list = []
    window._open = lambda path, show: opened.append((Path(path), show))
    done, waiting = job_of("o1.mkv", wait()), job_of("o2.mkv", wait())
    run(done)
    window.model.add([done, waiting])
    window.show()
    pump(seconds=0.05)

    def twice(row: int) -> None:
        view = window.job_list
        place = view.visualRect(window.model.index(row, 0)).center()
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=place)
        QTest.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=place)
        pump()

    twice(1)
    check("double click: a job not done: nothing", opened == [])
    twice(0)
    check("double click: the output opens", opened == [(Path(done.result_path), False)], str(opened))
    Path(done.result_path).unlink()
    opened.clear()
    twice(0)
    check("double click: gone: said", opened == [] and "no longer there" in window._events[-1][2])
    window._remove([done, waiting])


def menu_checks(window) -> None:
    done, waiting = job_of("m1.mkv", wait(), status=DONE), job_of("m2.mkv", wait())
    window.model.add([done, waiting])

    def menu(*jobs: Job) -> dict:
        window._reselect(list(jobs))
        return menu_of(main_window, lambda: window._job_menu(QPoint()))

    found = menu(waiting)
    check("menu: one job", found["Run only this job"].isEnabled()
          and found["Duplicate"].isEnabled())
    check("menu: a done job: not to run", not menu(done)["Run only this job"].isEnabled())
    check("menu: several", menu(done, waiting)["Run only the selected jobs"].isEnabled())
    found = menu()
    check("menu: none", not found["Run only the selected jobs"].isEnabled()
          and not found["Duplicate"].isEnabled())
    window._remove([done, waiting])


def main() -> int:
    tasks = TEMP / "tasks"
    tasks.mkdir()
    shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", tasks / "wait")
    REGISTRY.load(task_directories())
    app = QApplication([])
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    off_plan_checks()
    off_run_checks()
    off_saved_checks()
    window = main_window.MainWindow()
    window.resize(1200, 800)
    window.notifier.tell = lambda *_args, **_more: None
    off_window_checks(window)
    duplicate_checks(window)
    menu_checks(window)
    queue_checks(window)
    notifier_checks(window)
    notify_checks(window)
    open_checks(window)
    window.close()
    app.processEvents()
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
