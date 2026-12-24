"""Checks of workflows, chaining, resuming and working-folder cleanup (no GPU, no real tools).

    .venv\\Scripts\\python.exe tools\\check_workflows.py

Uses a temporary data folder (STUDIO_HOME), working folder and task folder
(STUDIO_TASK_PATH: the test task in tools/test_tasks/wait and a command task
that writes no file). Prints OK / NG per check; exit code 1 if any failed.
"""

from __future__ import annotations

import json
import shutil
import sys
import threading
from pathlib import Path

from checklib import ROOT, check, finish, output_as, scratch  # noqa: E402

TEMP = scratch("studio-check-f-", task_path=["tasks"])   # data, working root and task folder in it

from studio import data_files  # noqa: E402
from studio.jobs.checks import job_problems  # noqa: E402
from studio.jobs.job import DONE, FAILED, Job, TaskEntry  # noqa: E402
from studio.jobs.plan import plan_tasks, planned_output, unused_work_dirs, work_dir  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.jobs.saving import Saving, saving_of  # noqa: E402
from studio.jobs.store import load_queue, queue_file  # noqa: E402
from studio.jobs.workflows import WorkflowStore, new_job_tasks, workflows_file  # noqa: E402
from studio.paths import default_work_root  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402
from studio.workflow_lists import workflow_arrangement  # noqa: E402
from studio.flow_bar import OUTPUT_PAGE, task_page  # noqa: E402
from studio.shell.i18n import tr  # noqa: E402


NOTE_TOML = '''label = "Note (test)"
writes_output = false
command = ["{python}", "-c", "import sys; print('saw', sys.argv[1])", "{input}"]
[progress]
format = "none"
'''
# Writes a copy of its (first) input: one input only.
COPY_TOML = '''label = "Copy (test)"
command = ["{python}", "-c", "import shutil, sys; shutil.copyfile(sys.argv[1], sys.argv[2])", "{input}", "{output}"]
[progress]
format = "none"
'''
JOIN_TOML = '''label = "Join (test)"
command = ["{python}", "-c", "print(1)", "{inputs}", "{output}"]
writes_output = false
[progress]
format = "none"
'''




def wait(seconds=0, fail_at=0, frames=5) -> TaskEntry:
    return TaskEntry("wait", {"seconds": seconds, "frames": frames, "fail_at": fail_at,
                              "ignore_cancel": False})


def setup() -> Path:
    tasks = TEMP / "tasks"
    tasks.mkdir()
    shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", tasks / "wait")
    (tasks / "note").mkdir()
    (tasks / "note" / "task.toml").write_text(NOTE_TOML, encoding="utf-8")
    (tasks / "copy").mkdir()
    (tasks / "copy" / "task.toml").write_text(COPY_TOML, encoding="utf-8")
    (tasks / "join").mkdir()
    (tasks / "join" / "task.toml").write_text(JOIN_TOML, encoding="utf-8")
    REGISTRY.load(task_directories())
    clip = TEMP / "in" / "clip {crop@4,4,0,0}.mkv"
    clip.parent.mkdir()
    clip.write_bytes(b"video" * 100)
    return clip


def workflow_checks(clip: Path) -> None:
    flows = WorkflowStore()
    check("workflows: none at first", flows.names() == [] and flows.default == "")
    flows.put("Two steps", [wait(), wait()])
    flows.put("Avs", [TaskEntry("avisynth", {**REGISTRY.get("avisynth").default_values(),
                                             "crop_offset": [8, 8, 0, 0], "trim_start": 3})])
    flows.set_default("Two steps")
    again = WorkflowStore()
    check("workflows: saved and read back", again.names() == ["Two steps", "Avs"]
          and again.default == "Two steps" and len(again.find("Two steps").tasks) == 2)
    again.rename("Two steps", "Two")
    check("workflows: rename keeps the default", WorkflowStore().default == "Two")
    try:
        again.rename("Two", "Avs")
        check("workflows: no two with one name", False)
    except ValueError:
        check("workflows: no two with one name", True)
    again.delete("Two")
    check("workflows: delete drops the default", WorkflowStore().default == ""
          and WorkflowStore().names() == ["Avs"])
    tasks = new_job_tasks(again.find("Avs").tasks, [str(clip)])
    check("new job: the crop and trim are the file's, not the workflow's",
          tasks[0].values["crop_offset"] == [4, 4, 0, 0] and tasks[0].values["trim_start"] == 0,
          str(tasks[0].values))
    plain = new_job_tasks(again.find("Avs").tasks, [str(TEMP / "in" / "plain.mkv")])
    check("new job: no tag, no offset", plain[0].values["crop_offset"] == [0, 0, 0, 0])
    check("new job: copies, not run", tasks[0].status == "waiting" and tasks[0].output == ""
          and tasks[0] is not again.find("Avs").tasks[0])

    data = json.loads(workflows_file().read_text(encoding="utf-8"))
    data["workflows"][0]["tasks"][0]["values"]["tile"] = 1
    workflows_file().write_text(json.dumps(data), encoding="utf-8")
    data_files.LOAD_PROBLEMS.clear()
    broken = WorkflowStore()
    check("workflows: values a task cannot use set the file aside",
          broken.names() == [] and len(data_files.LOAD_PROBLEMS) == 1
          and list(workflows_file().parent.glob("workflows.incompatible-*.json")),
          str(data_files.LOAD_PROBLEMS))
    workflows_file().write_text('{"version": 1, "workflows": [{"name": "x"}]}', encoding="utf-8")
    data_files.LOAD_PROBLEMS.clear()
    check("workflows: a workflow without tasks is refused",
          WorkflowStore().names() == [] and len(data_files.LOAD_PROBLEMS) == 1)


def chain_checks(clip: Path) -> None:
    root = TEMP / "work"
    note = TaskEntry("note", {})
    job = output_as(Job(inputs=[str(clip)], tasks=[wait(), note, wait()]), "chain")
    plans = plan_tasks(job, root)
    check("plan: the last writing task is final", [p.final for p in plans] == [False, False, True])
    run_job(job, threading.Event(), root=root)
    check("chain: done", job.status == DONE, job.error)
    check("chain: the note task saw the first task's output",
          any("saw" in line and "01-wait" in line for line in job.log), "\n".join(job.log[-8:]))
    check("chain: the note task has no output", job.tasks[1].output == "")
    described = [line for line in job.log if line.startswith("in:")]
    check("chain: the third task read the first's output",
          len(described) == 2 and "01-wait" in described[1], "\n".join(described))

    job = output_as(Job(inputs=[str(clip)], tasks=[wait(), note]), "tail")
    plans = plan_tasks(job, root)
    check("plan: a note at the end: the task before it is final",
          [p.final for p in plans] == [True, False] and plans[1].output == plans[0].output)
    check("plan: the planned output is the final task's", planned_output(job) == str(plans[0].output))
    run_job(job, threading.Event(), root=root)
    check("tail note: done, the result is the first task's",
          job.status == DONE and job.result_path == job.tasks[0].output
          and Path(job.result_path).is_file(), job.error)
    check("tail note: it saw the job's output",
          any("saw" in line and "tail" in line for line in job.log), "\n".join(job.log[-6:]))

    # Resume: the third task fails; the first and the note are reused afterwards.
    job = output_as(Job(inputs=[str(clip)], tasks=[wait(), note, wait(fail_at=2)]), "resume")
    run_job(job, threading.Event(), root=root)
    check("resume: failed at the third task", job.status == FAILED and job.current_task == 2)
    check("resume: the working folder is kept", work_dir(job, root).is_dir())
    job.tasks[2].values["fail_at"] = 0
    job.requeue()
    run_job(job, threading.Event(), root=root)
    log = "\n".join(job.log)
    check("resume: done", job.status == DONE, job.error)
    check("resume: the first task reused", "\nReusing " in log and "----- [1/3]" in log)
    check("resume: the note skipped", "Done before, skipped" in log, log[-400:])
    check("resume: working folder removed", not work_dir(job, root).exists())


def cleanup_checks(clip: Path) -> None:
    root = default_work_root()
    kept = output_as(Job(inputs=[str(clip)], tasks=[wait(), wait(fail_at=1)]), "kept")
    gone = output_as(Job(inputs=[str(clip)], tasks=[wait(), wait(fail_at=1)]), "gone")
    for job in (kept, gone):
        run_job(job, threading.Event())
    other = root / "not-a-job"
    other.mkdir()
    found = unused_work_dirs({kept.id})
    check("unused: the folder of a job not in the list",
          [p.name for p, _ in found] == [gone.id] and found[0][1] > 0, str(found))
    check("unused: never other folders", other.is_dir())

    from PySide6.QtWidgets import QApplication, QMessageBox

    if QApplication.instance() is None:
        QApplication([])
    from studio.main_window import MainWindow

    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    data_files.LOAD_PROBLEMS.clear()   # the workflow files set aside above
    window = MainWindow()
    window.model.add([kept, gone])
    window._remove([kept])
    check("remove: the job's working folder goes with it", not work_dir(kept).exists())
    window.model.remove([gone])
    window._remove_unused_work_dirs()
    check("unused: removed from the menu", not work_dir(gone).exists() and other.is_dir())

    # Workflows in the window: the combo and new jobs.
    window.workflows.put("Two steps", [wait(seconds=1), wait(seconds=2)])
    window._fill_workflows()
    index = window.workflow_combo.findData("Two steps")
    window.workflow_combo.setCurrentIndex(index)
    window._workflow_chosen(index)
    window.add_paths([str(clip)])
    job = window.model.jobs[-1]
    check("window: new jobs get the chosen workflow",
          [t.values["seconds"] for t in job.tasks] == [1, 2])
    window._workflow_chosen(0)
    window.model.jobs[-1].tasks[0].values["seconds"] = 7
    window.add_paths([str(clip)])
    check("window: none chosen: the last job's tasks",
          window.model.jobs[-1].tasks[0].values["seconds"] == 7)

    # Several jobs selected: an edit applies only the changed setting.
    a = Job(inputs=[str(clip)], tasks=[wait(seconds=1, frames=11)])
    b = Job(inputs=[str(clip)], tasks=[wait(seconds=2, frames=22)])
    window.model.add([a, b])
    panel = window.job_panel
    panel.set_jobs([a, b])
    panel._values_edited(0, {**a.tasks[0].values, "seconds": 9})
    check("panel: only the changed setting goes to the other job",
          b.tasks[0].values["seconds"] == 9 and b.tasks[0].values["frames"] == 22,
          str(b.tasks[0].values))
    panel.apply_workflow("Two steps")
    check("panel: apply a workflow to the selected jobs",
          [t.values["seconds"] for t in a.tasks] == [1, 2] and len(b.tasks) == 2)
    name_checks(window, panel, a, b, clip)
    window.model.remove([a, b])
    input_list_checks(window, clip)
    flow_checks(window, clip)
    window.model.jobs.clear()
    window.close()


def _name(job: Job) -> str:
    return saving_of(job.tasks[-1]).name


def _set_name(job: Job, text: str) -> None:
    job.tasks[-1].saving = Saving(**{**saving_of(job.tasks[-1]).__dict__, "name": text}).to_dict()


def name_checks(window, panel, a: Job, b: Job, clip: Path) -> None:
    """The output's name: the last task's (on the Output page), saved with the workflow."""
    from PySide6.QtWidgets import QMessageBox

    from studio.jobs.plan import default_stem
    plain = Path(planned_output(a)).name
    panel.set_jobs([a, b])
    panel._choose_page(OUTPUT_PAGE)
    page = panel.output_page
    check("output page: the last task's file at first",
          panel.pages.currentWidget() is panel.output_area and page.row.final
          and page.row.index == len(a.tasks) - 1)
    page.name.setText("{name}-mine")
    page.name.setModified(True)
    page._typed()
    check("name: typed for the selected jobs", _name(a) == _name(b) == "{name}-mine",
          f"{a.tasks[-1].saving} {b.tasks[-1].saving}")
    check("name: the output is the input's name + it",
          Path(planned_output(a)).name == default_stem(a.inputs) + "-mine" + Path(plain).suffix,
          planned_output(a))
    _set_name(a, "named")
    check("name: a whole name", Path(planned_output(a)).stem == "named")
    copied = new_job_tasks(a.tasks, a.inputs, from_job=True)
    check("name: a whole name is the job's own, not for a new job made like it",
          saving_of(copied[-1]).name == "{name}" and _name(a) == "named"
          and saving_of(new_job_tasks(a.tasks, a.inputs)[-1]).name == "named")
    _set_name(a, "{name}-mine")
    check("name: one with {name} is for it too",
          saving_of(new_job_tasks(a.tasks, a.inputs, from_job=True)[-1]).name == "{name}-mine")
    check("name: the workflow differs while the name differs",
          panel._current_workflow() == "")
    panel.workflows.put("Named", a.tasks)
    check("name: saved with the workflow",
          saving_of(WorkflowStore().find("Named").tasks[-1]).name == "{name}-mine")
    check("name: the workflow is found with its name", panel._current_workflow() == "Named")
    import studio.job_panel as job_panel_module
    asked: list = []
    default_before = panel.workflows.default
    ask, question = job_panel_module.ask_name, QMessageBox.question
    offered: list = []
    answer = ["Saved here", True]

    def get_name(parent, title, label, items, current, organizer=None, refresh=None):
        check("save: the workflow list's Organize, and the list again after it",
              organizer is panel.workflow_combo.organizer and refresh() == items)
        offered.append(current)
        names = [item[1] for item in items if not isinstance(item, str)]
        check("save: the workflows offered in their categories", sorted(names) == sorted(
            panel.workflows.names()), str(names))
        return answer[0] if answer[1] else None
    job_panel_module.ask_name = get_name
    QMessageBox.question = staticmethod(lambda *a, **k: asked.append(a) or QMessageBox.StandardButton.Yes)
    try:
        taken = a.workflow
        answer[1] = False                        # (canceled: only what is offered)
        panel.save_workflow()
        check("save: the workflow the jobs were taken from is offered first, also when the "
              "tasks are another one", taken != "Named" and offered == [taken], f"{taken} {offered}")
        a.workflow = b.workflow = ""
        offered.clear()
        panel.save_workflow()
        check("save: else the workflow the tasks are", offered == ["Named"], str(offered))
        offered.clear()
        answer[1] = True
        panel.save_workflow()
        check("save: no question, the default workflow kept",
              not asked and WorkflowStore().find("Saved here") is not None
              and panel.workflows.default == default_before == WorkflowStore().default)
        check("save: the jobs remember the workflow", a.workflow == b.workflow == "Saved here")
        _set_name(a, "{name}")
        _set_name(b, "{name}")
        panel.apply_workflow("Named")
        check("name: applying the workflow sets it", _name(a) == _name(b) == "{name}-mine")
        check("applying a workflow: the jobs remember it", a.workflow == b.workflow == "Named")
        for job in (a, b):
            _set_name(job, "{name}-edited")
        offered.clear()
        answer[0] = "Named"
        asked.clear()
        panel.save_workflow()
        check("save after editing: the loaded workflow offered first (to overwrite it)",
              offered == ["Named"] and len(asked) == 1
              and saving_of(WorkflowStore().find("Named").tasks[-1]).name == "{name}-edited",
              str(offered))
        for job in (a, b):
            _set_name(job, "{name}-mine")
        panel.workflows.put("Named", a.tasks)
    finally:
        job_panel_module.ask_name, QMessageBox.question = ask, question
    # Saved with a suffix (before 2026-12-23): it is the name now, in both files.
    data = json.loads(workflows_file().read_text(encoding="utf-8"))
    for item in data["workflows"]:
        if item["name"] == "Named":
            item["tasks"][0]["saving"] = {"place": "input", "suffix": ""}
            item["tasks"][-1]["saving"] = {"place": "input", "suffix": "-old"}
    workflows_file().write_text(json.dumps(data), encoding="utf-8")
    moved = WorkflowStore().find("Named")
    check("an earlier workflow's suffixes: the names now", moved is not None
          and moved.tasks[0].saving == {"place": "input"}
          and moved.tasks[-1].saving == {"place": "input", "name": "{name}-old"},
          str(moved and [t.saving for t in moved.tasks]))
    panel.workflows.put("Named", a.tasks)
    old_job = a.to_dict()
    old_job["tasks"][-1]["saving"] = {"suffix": "-older"}
    queue_file().write_text(json.dumps({"version": 1, "jobs": [old_job]}), encoding="utf-8")
    loaded = load_queue()
    check("an earlier queue's suffix: the name now",
          len(loaded) == 1 and _name(loaded[0]) == "{name}-older", str(loaded))
    queue_file().unlink()
    old = {k: v for k, v in a.to_dict().items() if k != "workflow"}
    check("a queue saved before the workflow name: still read", Job.from_dict(old).workflow == "")
    window.workflows.set_default("Named")
    window.add_paths([str(clip)])
    check("name: new jobs get the workflow's", _name(window.model.jobs[-1]) == "{name}-mine")
    check("new jobs remember the workflow they were made from", window.model.jobs[-1].workflow == "Named")
    window.model.remove([window.model.jobs[-1]])
    window.workflows.set_default("")
    _set_name(a, "a/b")
    check("name: a character a file name cannot have is a problem",
          any("file name" in p for p in job_problems(a)), str(job_problems(a)))
    _set_name(a, "{name}-mine")
    kept = a.tasks[-1].saving
    for name, folder, wanted in (("a:b", "", "file name"), ("a?b", "C:\\out", "file name"),
                                 ("", "C:\\out<", "folder"), ("ab", "C:\\o|ut", "folder")):
        found = job_problems(output_as(a, name, folder=folder), inputs=False)
        check(f"output {folder} {name}: a character it cannot have is a problem",
              any(wanted in p for p in found), str(found))
        a.tasks[-1].saving = kept
    check("a drive's colon is no problem", not any(
        "folder" in p for p in job_problems(output_as(a, folder="D:\\x"), inputs=False)))
    a.tasks[-1].saving = kept
    # Choosing the workflow a job is again: no question (its crop comes from the file name).
    tagged = TEMP / "in" / "tagged {crop@4,4,0,0}.mkv"
    avs = TaskEntry("avisynth", REGISTRY.get("avisynth").default_values())
    panel.workflows.put("Cropped", [avs])
    cropped = Job(inputs=[str(tagged)], tasks=new_job_tasks([avs], [str(tagged)]))
    window.model.add([cropped])
    panel.set_jobs([cropped])
    asked, question = [], QMessageBox.question
    QMessageBox.question = staticmethod(
        lambda *x, **k: asked.append(x) or QMessageBox.StandardButton.No)
    try:
        current = panel._current_workflow()
        panel.apply_workflow("Cropped")
    finally:
        QMessageBox.question = question
    check("the workflow a job is (crop from the file name), chosen again: no question",
          current == "Cropped" and asked == []
          and cropped.tasks[0].values["crop_offset"] == [4, 4, 0, 0],
          f"{current} {len(asked)} {cropped.tasks[0].values['crop_offset']}")
    window.model.remove([cropped])
    panel.workflows.delete("Cropped")
    panel.set_jobs([a, b])
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    panel.set_jobs([b])
    panel.clear_tasks()
    check("starting from no tasks", b.tasks == [] and b.workflow == "")
    # The workflows in categories: both lists and the Organize dialog (Manage workflows).
    from studio.grouped_choice import ArrangeDialog
    workflow_arrangement().save([("Mine", ["Named"]), ("", [])])
    toolbar = window.workflow_combo
    check("workflows in categories: the toolbar's list", toolbar.itemText(0) == tr("Workflow of the last job")
          and toolbar.findText("Mine") >= 0 and toolbar.findText("Mine") < toolbar.findData("Named"))
    check("workflows in categories: the job panel's list", panel.workflow_combo.findText("Mine") >= 0)
    opened: list = []
    exec_dialog = ArrangeDialog.exec
    ArrangeDialog.exec = lambda self: opened.append(self) or 0
    try:
        panel._manage_workflows()
    finally:
        ArrangeDialog.exec = exec_dialog
    check("Manage workflows: the Organize dialog with rename, delete and details",
          len(opened) == 1 and opened[0].rename_button is not None
          and opened[0].delete_button is not None and opened[0].details is not None)
    workflow_arrangement().path.unlink()
    window.workflows.delete("Named")
    panel.wanted = task_page(0)      # (clear_tasks chose the input page)


def input_checks(clip: Path) -> None:
    from studio.jobs.plan import default_stem

    check("several inputs: declared by the types",
          REGISTRY.get("wait").multiple_inputs and REGISTRY.get("avisynth").multiple_inputs
          and not REGISTRY.get("flashvsr").multiple_inputs
          and REGISTRY.get("join").multiple_inputs and not REGISTRY.get("copy").multiple_inputs)
    second = clip.with_name("second.mkv")
    second.write_bytes(b"other")
    root = TEMP / "work"
    job = output_as(Job(inputs=[str(clip), str(second)], tasks=[TaskEntry("copy", {})]), "first")
    run_job(job, threading.Event(), root=root)
    check("several inputs: a one-file task gets the first", job.status == DONE
          and Path(job.result_path).read_bytes() == clip.read_bytes(), job.error)
    check("several inputs: the log says so",
          any("reads one file: using the first of the 2 inputs" in line for line in job.log))
    job = output_as(Job(inputs=[str(clip), str(second)], tasks=[wait()]), "joined")
    run_job(job, threading.Event(), root=root)
    check("several inputs: a joining task gets all",
          Path(job.result_path).read_bytes() == clip.read_bytes() + b"other", job.error)
    job = output_as(Job(inputs=[str(clip), str(second)], tasks=[TaskEntry("join", {}), wait()]),
                    "passed")
    run_job(job, threading.Event(), root=root)
    check("several inputs: passed on after a task that writes nothing",
          Path(job.result_path).read_bytes() == clip.read_bytes() + b"other", job.error)

    folder = Path("C:/v/Movie {crop@8,8,0,0}")
    cases = [
        (["C:/a/clip {crop@4,4,0,0}.mkv"], "clip"),
        (["C:/d/VIDEO_TS/VTS_01_1.VOB", "C:/d/VIDEO_TS/VTS_01_2.VOB"], "VTS_01"),
        (["C:/d/VIDEO_TS/VTS_01_1.VOB", "C:/d/VIDEO_TS/VTS_02_1.VOB"], "d"),
        ([str(folder / "1.mp4"), str(folder / "2.mp4")], "Movie"),
        (["C:/a/x.mp4", "C:/b/y.mp4"], "x"),
    ]
    for inputs, expected in cases:
        check(f"default name: {expected}", default_stem(inputs) == expected, default_stem(inputs))


def task_list_checks(panel, job) -> None:
    """The list of tasks to add: the panel of the other lists, at ＋ and at a task."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from studio.flow_bar import task_page
    from studio.jobs.job import RUNNING, WAITING
    from studio.paths import data_dir
    from studio.shell.i18n import tr
    from studio.task_choice import task_arrangement

    chooser = panel.task_chooser
    kinds = [t.type for t in job.tasks]
    panel._choose_page(task_page(0))
    QTest.mouseClick(panel.add_button, Qt.MouseButton.LeftButton)
    choice = chooser.panel()
    check("task list: ＋ opens the panel, below the button", chooser.popup_visible()
          and choice.geometry().top() >= panel.add_button.mapToGlobal(QPoint(0, 0)).y()
          and not chooser.isVisible())
    if choice is None:
        return
    names = [choice.categories.item(r).text() for r in range(choice.categories.count())]
    upscaling = REGISTRY.get("flashvsr").tr("Upscaling")
    check("task list: the types' categories, the others uncategorized",
          upscaling in names and names[-1] == tr("Uncategorized"), str(names))
    choice.filter.setText("flash")
    check("task list: the filter, and a description on the item",
          [choice.items.item(r).text() for r in range(choice.items.count())]
          == [upscaling, "FlashVSR+"] and choice.items.item(1).toolTip() != "")
    QTest.keyClick(choice.filter, Qt.Key.Key_Return)
    check("task list: Enter adds it after the task shown", [t.type for t in job.tasks]
          == [kinds[0], "flashvsr", *kinds[1:]] and panel.page == task_page(1)
          and not chooser.popup_visible(), str([t.type for t in job.tasks]))
    panel._remove_task(1)
    QTest.mouseClick(panel.add_button, Qt.MouseButton.LeftButton)
    choice = chooser.panel()
    point = panel.add_button.mapToGlobal(panel.add_button.rect().center())
    QApplication.sendEvent(choice, QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(choice.mapFromGlobal(point)), QPointF(point),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    chooser.hidePopup()
    chooser.showPopup()
    check("task list: pressing ＋ again only closes it", not chooser.popup_visible())
    panel._choose_task(len(job.tasks), panel.bar.task_place(len(job.tasks) - 1))
    row = chooser.findData("wait")
    chooser.panel().choose(row)
    check("task list: opened at a task: added after that one", job.tasks[-1].type == "wait"
          and len(job.tasks) == len(kinds) + 1)
    panel._remove_task(len(job.tasks) - 1)
    task_arrangement().save([("Mine", ["wait"]), ("", [])])
    names = [chooser.itemText(r) for r in range(chooser.count())]
    check("task list: arranged: the user's category first, saved in its file",
          names[0] == "Mine" and (data_dir() / "task_groups.json").is_file(), str(names[:3]))
    job.status = RUNNING
    panel.refresh()
    panel._choose_task(0, panel.bar.task_place(0))
    check("task list: not for a running job", not panel.add_button.isEnabled()
          and not chooser.popup_visible())
    job.status = WAITING
    panel.refresh()
    check("task list: the job's tasks as before", [t.type for t in job.tasks] == kinds,
          str([t.type for t in job.tasks]))
    panel._choose_page(task_page(0))


def flow_checks(window, clip: Path) -> None:
    """The settings tab's flow strip: pages, adding, moving, removing tasks."""
    from studio.flow_bar import INPUT_PAGE, OUTPUT_PAGE, task_page

    panel = window.job_panel
    flash = TaskEntry("flashvsr", REGISTRY.get("flashvsr").default_values())
    job = Job(inputs=[str(clip)], tasks=[wait(1), flash])
    window.model.add([job])
    window._reselect([job])
    window._selection_changed()

    def texts() -> list[str]:
        return [chip.text() for chip in panel.bar.buttons()]

    def checked() -> list[str]:
        return [chip.text() for chip in panel.bar.buttons() if chip.isChecked()]

    def tabs() -> list[str]:
        return [panel.tabs.tabText(i) for i in range(panel.tabs.count())] \
            if not panel.tabs.isHidden() else []

    check("strip: input, the tasks (one button each) and the output, without numbers",
          len(texts()) == 4 and texts()[2] == "FlashVSR+"
          and not any(t[:1].isdigit() for t in texts()), str(texts()))
    check("strip: the first task shown", panel.page == task_page(0)
          and panel.pages.currentWidget() is panel.task_page and len(checked()) == 1
          and checked() == [texts()[1]], str(checked()))
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    def chip_of(page):
        return next(chip for chip in panel.bar.buttons() if chip.page == page)

    QTest.mouseClick(chip_of(task_page(0)), Qt.MouseButton.LeftButton)
    check("strip: clicking the shown page's button keeps it checked",
          panel.page == task_page(0) and checked() == [texts()[1]], str(checked()))
    QTest.mouseClick(chip_of(OUTPUT_PAGE), Qt.MouseButton.LeftButton)
    check("strip: clicking another button shows its page",
          panel.page == OUTPUT_PAGE and checked() == [texts()[-1]], str(checked()))
    QTest.mouseClick(chip_of(OUTPUT_PAGE), Qt.MouseButton.LeftButton)
    check("strip: and clicking it again keeps it checked", checked() == [texts()[-1]], str(checked()))
    panel._choose_page(task_page(0))
    check("tabs: a task with one page: its settings", tabs() == [tr("Settings")]
          and not panel.tabs.isHidden(), str(tabs()))
    QTest.mouseClick(chip_of(task_page(1)), Qt.MouseButton.LeftButton)
    editor = panel._editor
    check("tabs: a task's pages above its settings", editor is not None and len(tabs()) == 2
          and panel.tabs.currentIndex() == 0 and editor.pages.currentIndex() == 0
          and checked() == [texts()[2]], f"{tabs()} {checked()}")
    panel.tabs.setCurrentIndex(1)
    check("tabs: the second page, the same editor; the strip's button stays checked",
          panel._editor is editor and editor.pages.currentIndex() == 1
          and panel.page == task_page(1, 1) and checked() == [texts()[2]], str(checked()))
    QTest.mouseClick(chip_of(task_page(1)), Qt.MouseButton.LeftButton)
    check("tabs: a click on the shown task keeps its tab", panel.page == task_page(1, 1)
          and panel.tabs.currentIndex() == 1)
    editor.encoding.rows["av1_nvenc_quality"][3](30.0)
    editor.encoding._changed()
    check("tabs: ● on the page with a change", "●" in tabs()[1] and "●" not in tabs()[0]
          and flash.values["av1_nvenc_quality"] == 30.0 and panel._editor is editor, str(tabs()))
    job.tasks.append(TaskEntry("relayvsr", REGISTRY.get("relayvsr").default_values()))
    panel.refresh(rebuild_editor=True)
    QTest.mouseClick(chip_of(task_page(2)), Qt.MouseButton.LeftButton)
    check("tabs: another task opens at its own tab", panel.page == task_page(2, 0)
          and panel.tabs.currentIndex() == 0)
    panel.tabs.setCurrentIndex(1)
    engine = panel._editor
    shown = [title for title, section in engine.sections.items() if not section.isHidden()]
    check("tabs: the other upscaler's encoding page",
          panel.page == task_page(2, 1) and shown == ["Encoding", "File type and audio"]
          and engine.preset_row.isHidden() and not engine.encode_row.isHidden(), str(shown))
    panel.tabs.setCurrentIndex(0)
    shown = [title for title, section in engine.sections.items() if not section.isHidden()]
    check("tabs: its processing page", "Encoding" not in shown and "Upscaling" in shown
          and not engine.preset_row.isHidden() and engine.encode_row.isHidden(), str(shown))
    QTest.mouseClick(chip_of(task_page(1)), Qt.MouseButton.LeftButton)
    first_tab = panel.page
    QTest.mouseClick(chip_of(task_page(2)), Qt.MouseButton.LeftButton)
    check("tabs: each task keeps its own, back and forth", first_tab == task_page(1, 1)
          and panel.page == task_page(2, 0) and panel.tabs.currentIndex() == 0,
          f"{first_tab} {panel.page}")
    panel._move_task(1, 2)
    moved = panel.page
    QTest.mouseClick(chip_of(task_page(1)), Qt.MouseButton.LeftButton)
    check("tabs: they move with the tasks", moved == task_page(2, 1)
          and panel.page == task_page(1, 0), f"{moved} {panel.page}")
    panel._move_task(1, 2)
    QTest.mouseClick(chip_of(task_page(1)), Qt.MouseButton.LeftButton)
    other = Job(inputs=list(job.inputs), tasks=[t.copy_settings() for t in job.tasks])
    panel.set_jobs([other])
    check("tabs: the same task of another job: the same tab", panel.page == task_page(1, 1)
          and panel.tabs.currentIndex() == 1, str(panel.page))
    panel.set_jobs([job])
    job.tasks.pop()
    panel.refresh(rebuild_editor=True)
    panel._choose_page(OUTPUT_PAGE)
    check("strip: the output page", panel.pages.currentWidget() is panel.output_area)
    panel._choose_page(INPUT_PAGE)
    check("strip: the input page", panel.pages.currentWidget() is panel.input_page)
    panel._add_task(REGISTRY.get("wait"))
    check("strip: ＋ on the input page adds the first task",
          [t.type for t in job.tasks] == ["wait", "wait", "flashvsr"] and panel.page == task_page(0))
    task_list_checks(panel, job)
    panel._task_dropped(0, 3)
    check("strip: dragged to the end", [t.type for t in job.tasks] == ["wait", "flashvsr", "wait"]
          and panel.page == task_page(2), str([t.type for t in job.tasks]))
    panel._task_dropped(1, 0)
    check("strip: dragged to the front", [t.type for t in job.tasks] == ["flashvsr", "wait", "wait"])
    panel._task_dropped(1, 2)
    check("strip: dropped in place: no change", [t.type for t in job.tasks]
          == ["flashvsr", "wait", "wait"])
    panel._move_task(0, 1)
    check("strip: move later", [t.type for t in job.tasks] == ["wait", "flashvsr", "wait"])
    panel._choose_page(task_page(2))
    panel._remove_task(2)
    check("strip: removing the shown last task shows the one before, at its tab",
          len(job.tasks) == 2 and panel.page == task_page(1, 1)
          and panel.pages.currentWidget() is panel.task_page)
    job.tasks = []
    panel.refresh(rebuild_editor=True)
    check("strip: no tasks: the input page", panel.page == INPUT_PAGE
          and panel.tasks_note.text() != "")
    job.tasks = [wait(1)]
    panel.refresh(rebuild_editor=True)
    check("strip: with a task again, its page (not stuck on the input)",
          panel.page == task_page(0) and panel.pages.currentWidget() is panel.task_page)
    job.status = "running"
    panel.refresh()
    check("strip: a running job's tasks cannot be dragged", not panel.bar.movable)
    job.status = "waiting"
    window.model.remove([job])


def input_list_checks(window, clip: Path) -> None:
    from PySide6.QtWidgets import QMenu

    second = clip.with_name("second.mkv")
    job = Job(inputs=[str(clip)], tasks=[TaskEntry("flashvsr", REGISTRY.get("flashvsr").default_values())])
    window.model.add([job])
    window._reselect([job])
    window._selection_changed()
    panel = window.job_panel
    check("input list: shown for one job", not panel.input_group.isHidden()
          and panel.inputs.paths() == [str(clip)])
    panel.inputs._insert([str(second)], 1)
    check("input list: a file added to the job", job.inputs == [str(clip), str(second)])
    check("input list: the note for a one-file task", panel.inputs.note.text() != ""
          and not panel.inputs.note.isHidden(), panel.inputs.note.text())
    panel.inputs.list.item(1).setSelected(True)
    panel.inputs.list.item(0).setSelected(False)
    panel.inputs._move(-1)
    check("input list: reordered", job.inputs == [str(second), str(clip)])
    panel.inputs.list.selectAll()
    panel.inputs._remove()
    check("input list: never empty", len(job.inputs) == 2)
    panel.inputs.list.clearSelection()
    panel.inputs.list.item(0).setSelected(True)
    panel.inputs._remove()
    check("input list: removed", job.inputs == [str(clip)] and panel.inputs.note.isHidden())
    other = Job(inputs=[str(second)], tasks=[wait()])
    window.model.add([other])
    window._reselect([job, other])
    window._selection_changed()
    check("input list: hidden for several jobs", panel.input_group.isHidden())

    import studio.main_window as main_window

    shown: list[str] = []

    def record(menu, depth: int = 0) -> None:
        for action in menu.actions():
            shown.append("  " * depth + action.text())
            if action.menu():
                record(action.menu(), depth + 1)

    class Recording(QMenu):   # records the entries instead of opening
        def exec(self, *args, **kwargs):
            record(self)

    main_window.QMenu = Recording
    window._reselect([job])
    window._selection_changed()
    window._job_menu(window.job_list.rect().topLeft())
    from studio.shell.i18n import tr
    check("menu: use a workflow, with the saved ones", tr("Use a workflow") in shown
          and "  Two steps" in shown, str(shown))
    check("menu: save as a workflow", tr("Save the tasks as a workflow...") in shown)
    names = window.workflows.names()
    arrangement = workflow_arrangement()
    arrangement.save([("Favorites", [names[-1]]), ("", names[:-1])])
    shown.clear()
    window._job_menu(window.job_list.rect().topLeft())
    at = shown.index(tr("Use a workflow"))
    check("menu: the workflows in their categories and order, a submenu each",
          shown[at + 1:at + 3] == ["  Favorites", "    " + names[-1]]
          and shown[at + 3] == "  " + tr("Uncategorized"), str(shown))
    arrangement.path.unlink()
    main_window.QMenu = QMenu
    window.model.remove([job, other])


def main() -> int:
    clip = setup()
    workflow_checks(clip)
    input_checks(clip)
    chain_checks(clip)
    cleanup_checks(clip)
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
