"""Checks of the jobs, the queue file, the task loader and the runner (no GPU, no real tools).

    .venv\\Scripts\\python.exe tools\\check_jobs.py

Uses a temporary data folder (STUDIO_HOME), working folder and task folder
(STUDIO_TASK_PATH: the test task type in tools/test_tasks/wait and a few
broken ones). The private-task check adds a folder to studio/tasks for a
moment and removes it. Prints OK / NG per check; exit code 1 if any failed.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from checklib import ROOT, check, finish, output_as, scratch  # noqa: E402

TEMP = scratch("studio-check-", task_path=["tasks"])   # data, working root and task folder in it

from studio import data_files  # noqa: E402
from studio.jobs import store  # noqa: E402
from studio.jobs.job import CANCELED, DONE, FAILED, SKIPPED, WAITING, Job, TaskEntry  # noqa: E402
from studio.jobs.plan import plan_tasks, work_dir  # noqa: E402
from studio.jobs.saving import REPLACE  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.taskkit.registry import REGISTRY, TASKS_DIR, private_task_ids, task_directories  # noqa: E402

WORK = TEMP / "work"




def make_task_folders() -> Path:
    tasks = TEMP / "tasks"
    tasks.mkdir(parents=True)
    shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", tasks / "wait")
    both = tasks / "both"
    both.mkdir()
    (both / "main.py").write_text("", encoding="utf-8")
    (both / "task.toml").write_text("", encoding="utf-8")
    (tasks / "syntax").mkdir()
    (tasks / "syntax" / "main.py").write_text("def broken(:\n", encoding="utf-8")
    (tasks / "notype").mkdir()
    (tasks / "notype" / "main.py").write_text("X = 1\n", encoding="utf-8")
    (tasks / "empty").mkdir()
    (tasks / "_ignored").mkdir()
    (tasks / "badjson").mkdir()
    (tasks / "badjson" / "translations").mkdir()
    (tasks / "badjson" / "translations" / "ja.json").write_text("{", encoding="utf-8")
    (tasks / "badjson" / "main.py").write_text(
        "from studio.taskkit.base import TaskType\nclass T(TaskType):\n    pass\nTASK_TYPE = T\n",
        encoding="utf-8")
    task = "from studio.taskkit.base import TaskType\nclass T(TaskType):\n    pass\n"
    (tasks / "zpair").mkdir()     # after "wait": its extra 'wait' is the second one
    (tasks / "zpair" / "main.py").write_text(
        task + "TASK_TYPE = T\nMORE_TASK_TYPES = {'pair-two': T, 'wait': T}\n", encoding="utf-8")
    (tasks / "badmore").mkdir()
    (tasks / "badmore" / "main.py").write_text(
        task + "TASK_TYPE = T\nMORE_TASK_TYPES = {'bad id': T}\n", encoding="utf-8")
    return tasks


def loader_checks(tasks: Path) -> None:
    from studio.shell import i18n

    i18n.load("ja")  # task folders read their translations for the chosen language
    first = TEMP / "first"
    shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", first / "dup")
    shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", tasks / "dup")
    check("loader: STUDIO_TASK_PATH after studio/tasks", task_directories() == [TASKS_DIR, tasks])
    REGISTRY.load([first, tasks])
    problems = "\n".join(REGISTRY.problems)
    check("loader: the test task loads", REGISTRY.get("wait") is not None, problems)
    check("loader: its translation is used", REGISTRY.get("wait").tr("Seconds") == "秒数")
    check("loader: the app's strings are the fallback", REGISTRY.get("wait").tr("Workflow") == "ワークフロー")
    for name in ("both", "syntax", "notype", "empty", "badjson"):
        check(f"loader: '{name}' reported", any(f"{os.sep}{name}:" in p for p in REGISTRY.problems),
              problems)
        check(f"loader: '{name}' not loaded", REGISTRY.get(name) is None)
    check("loader: a second folder with the same ID is reported",
          any("'dup' is already loaded" in p for p in REGISTRY.problems), problems)
    check("loader: the first one is kept", REGISTRY.get("dup").folder == first / "dup")
    check("loader: '_ignored' skipped", not any("_ignored" in p for p in REGISTRY.problems))
    check("loader: MORE_TASK_TYPES adds a type from the same folder",
          REGISTRY.get("zpair") is not None and REGISTRY.get("pair-two") is not None
          and REGISTRY.get("pair-two").folder == tasks / "zpair"
          and REGISTRY.get("pair-two").id == "pair-two", problems)
    check("loader: an extra type with a taken ID is reported, the first kept",
          any("'wait' is already loaded" in p for p in REGISTRY.problems)
          and REGISTRY.get("wait").folder == tasks / "wait", problems)
    check("loader: an extra type with a bad ID: the folder is reported",
          REGISTRY.get("badmore") is None
          and any(f"{os.sep}badmore:" in p for p in REGISTRY.problems), problems)
    for name in ("dup", "zpair", "badmore"):
        shutil.rmtree(tasks / name)
    i18n.load("en")
    REGISTRY.load([tasks])
    check("loader: English without a language", REGISTRY.get("wait").tr("Seconds") == "Seconds")


def private_checks() -> None:
    """A new folder in studio/tasks is private (git ignores it) until .gitignore lists it."""
    # Two: the first and the last asked about (there may be private folders of the user's).
    names = ["aa-check-private", "zz-check-private"]
    try:
        for name in names:
            shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", TASKS_DIR / name)
        REGISTRY.load(task_directories())
        check("private: load from studio/tasks", all(REGISTRY.get(n) is not None for n in names),
              "\n".join(REGISTRY.problems))
        private = private_task_ids(REGISTRY) or []
        check("private: git reports them as private, not the published ones",
              set(names) <= set(private) and not {"avisynth", "flashvsr", "swiftvr"} & set(private),
              f"{len(private)} private")
    finally:
        for name in names:
            shutil.rmtree(TASKS_DIR / name, ignore_errors=True)
    REGISTRY.load(task_directories())


def wait(seconds=0.2, frames=4, fail_at=0, ignore_cancel=False) -> TaskEntry:
    return TaskEntry("wait", {"seconds": seconds, "frames": frames, "fail_at": fail_at,
                              "ignore_cancel": ignore_cancel})


def runner_checks() -> None:
    source = TEMP / "videos" / "clip.mp4"
    source.parent.mkdir()
    source.write_bytes(b"0123456789" * 1000)
    updates: list[str] = []

    def run(job, event=None):
        run_job(job, event or threading.Event(), lambda j: updates.append(j.status),
                lambda j, line: None, root=WORK)

    # Two tasks, success: the output next to the input, the working folder removed.
    job = Job(inputs=[str(source)], tasks=[wait(), wait()])
    run(job)
    out = source.with_name("clip-out.mp4")
    check("run: two tasks done", job.status == DONE and all(t.status == DONE for t in job.tasks),
          job.error)
    check("run: output next to the input", out.read_bytes() == source.read_bytes())
    check("run: no partial file left", not list(source.parent.glob(".*partial*")))
    check("run: working folder removed on success", not work_dir(job, WORK).exists())
    check("run: progress reported", updates.count("running") > 2)
    log = "\n".join(job.log)
    check("log: a rule starts the run and each task",
          job.log[0].startswith("===== ") and job.log[0].endswith(" =====")
          and [line for line in job.log if line.startswith("----- [")]
          == [f"----- [{n}/2] Wait (test): 0.2 s -----" for n in (1, 2)], log[:500])
    check("log: each task ends with its time, frames and fps",
          len([line for line in job.log if line.startswith("Done in 0:00:00, 4 frames, ")
               and line.endswith(" fps")]) == 2, log)
    check("log: a task's name is only on its rule's line",
          [line for line in job.log if "Wait (test)" in line and not line.startswith("----- [")] == [], log)
    check("log: the job ends with its time and its output's frames per second",
          job.log[-1].startswith("===== Done in 0:00:00, 4 frames, ")
          and job.log[-1].endswith(" fps =====") and job.log[-2].startswith("Output: "), log[-300:])
    check("speed: a task's frames and fps, the job's",
          [t.frames for t in job.tasks] == [4, 4]
          and abs(job.tasks[0].average_fps() - 4 / job.tasks[0].elapsed()) < 1e-6
          and abs(job.average_fps() - 4 / job.elapsed()) < 1e-6)
    from studio.job_list import result_text
    from studio.jobs.model import job_row, job_tooltip
    text = result_text(job_row(job))
    check("list: Done in with the fps", text.startswith("Done in 0:00:00 · ")
          and text.endswith(" fps"), text)
    tip = job_tooltip(job).splitlines()
    check("tooltip: the inputs, then each task's state",
          tip[0] == str(source) and tip[1] == "" and tip[2].startswith("1. Wait (test): 0.2 s — Done in 0:00:00 · ")
          and tip[3].startswith("2. Wait (test): 0.2 s — Done in ") and tip[3].endswith(" fps"), str(tip))

    # Same job again: the existing output is kept, the new one is numbered.
    job.requeue()
    run(job)
    check("run: existing output kept, new one numbered",
          job.result_path.endswith("clip-out (2).mp4") and out.exists(), job.result_path)

    # Failure in the second task: the first task's output stays for a resume.
    job = output_as(Job(inputs=[str(source)], tasks=[wait(), wait(fail_at=2)]), "resume")
    run(job)
    first = Path(job.tasks[0].output)
    check("fail: job failed in task 2", job.status == FAILED and job.current_task == 1, job.error)
    check("fail: the message is the task's", "on purpose" in job.error, job.error)
    check("fail: working folder kept with task 1's output",
          first.is_file() and first.parent == work_dir(job, WORK))
    check("fail: log.txt kept", (work_dir(job, WORK) / "log.txt").is_file())
    check("fail: no partial output next to the input",
          not list(source.parent.glob(".resume*")))
    check("fail: the task's line and the job's end",
          job.log[-2].startswith("Failed after 0:00:00: ") and "on purpose" in job.log[-2]
          and job.log[-1].startswith("===== Failed after 0:00:00 =====")
          and "fps" not in job.log[-1], "\n".join(job.log[-4:]))
    tip = job_tooltip(job).splitlines()
    check("tooltip: a failed task's error", tip[3].startswith("2. Wait (test): 0.2 s — Failed: ")
          and "on purpose" in tip[3] and "Done in" in tip[2], str(tip))
    text = result_text(job_row(job))
    check("list: no fps when failed", "fps" not in text, text)

    # Resume: task 1 is reused, task 2 runs again.
    started = job.tasks[0].started
    job.tasks[1].values["fail_at"] = 0
    job.requeue()
    run(job)
    check("resume: done", job.status == DONE, job.error)
    check("resume: task 1 reused (not run again)", job.tasks[0].started == started)
    check("resume: log says reusing", any(line.startswith("Reusing ") for line in job.log))
    check("resume: the job's fps: its output's frames (task 1's were not this run's time)",
          job.average_fps() is not None and abs(job.average_fps() - 4 / job.elapsed()) < 1e-6)

    # A changed task 1 runs again (its fingerprint changed).
    job = output_as(Job(inputs=[str(source)], tasks=[wait(), wait(fail_at=1)]), "change")
    run(job)
    started = job.tasks[0].started
    job.tasks[0].values["seconds"] = 0.1
    job.tasks[1].values["fail_at"] = 0
    job.requeue()
    run(job)
    check("resume: a changed task runs again", job.status == DONE and job.tasks[0].started != started)

    # The input changed (size): everything runs again.
    job = output_as(Job(inputs=[str(source)], tasks=[wait(), wait(fail_at=1)]), "input")
    run(job)
    started = job.tasks[0].started
    with open(source, "ab") as file:
        file.write(b"more")
    job.tasks[1].values["fail_at"] = 0
    job.requeue()
    run(job)
    check("resume: a changed input runs everything again", job.tasks[0].started != started)

    # Cancel while running: canceled, working folder kept.
    job = output_as(Job(inputs=[str(source)], tasks=[wait(), wait(seconds=5, frames=50)]),
                    "cancel")
    event = threading.Event()
    thread = threading.Thread(target=run, args=(job, event))
    thread.start()
    while job.current_task != 1:
        time.sleep(0.02)
    time.sleep(0.2)
    begin = time.monotonic()
    event.set()
    thread.join(10)
    check("cancel: canceled quickly", job.status == CANCELED and time.monotonic() - begin < 1,
          f"{job.status} after {time.monotonic() - begin:.2f}s")
    check("cancel: task 1's output kept", Path(job.tasks[0].output).is_file())
    check("cancel: the task's line has the time only",
          job.log[-2].startswith("Canceled after 0:00:0") and ":" not in job.log[-2][22:], job.log[-2])

    # A task that ignores the cancel still ends as canceled when it returns.
    job = output_as(Job(inputs=[str(source)], tasks=[wait(seconds=0.5, frames=5, ignore_cancel=True)]),
                    "ignore")
    event = threading.Event()
    event.set()
    run(job, event)
    check("cancel: ignored cancel still canceled", job.status == CANCELED)
    check("cancel: no output under the real name", not source.with_name("ignore.mp4").exists())

    # Several inputs joined: the first task reads all of them.
    second = source.with_name("clip2.mp4")
    second.write_bytes(b"abc")
    job = output_as(Job(inputs=[str(source), str(second)], tasks=[wait()]), "joined")
    run(job)
    check("inputs: joined", source.with_name("joined.mp4").read_bytes()
          == source.read_bytes() + b"abc")

    # Problems that keep a job from starting.
    for name, job, text in (
            ("no tasks", Job(inputs=[str(source)]), "no tasks"),
            ("missing input", Job(inputs=[str(source) + ".x"], tasks=[wait()]), "not found"),
            ("unknown type", Job(inputs=[str(source)], tasks=[TaskEntry("nope")]),
                    "not available"),
            ("bad values", Job(inputs=[str(source)], tasks=[wait(frames=0)]), "at least 1")):
        run(job)
        check(f"refuse: {name}", job.status == FAILED and text in job.error, job.error)

    # An unexpected exception in a task type: failed with the message, app goes on.
    from studio.taskkit.base import TaskType

    class Broken(TaskType):
        def run(self, context):
            raise ZeroDivisionError("boom")

    REGISTRY.types["broken"] = Broken("broken", TEMP, lambda t: t)
    job = output_as(Job(inputs=[str(source)], tasks=[TaskEntry("broken")]), "broken")
    run(job)
    check("bug in a task: failed with its message",
          job.status == FAILED and "ZeroDivisionError: boom" in job.error, job.error)
    del REGISTRY.types["broken"]

    # An output folder that cannot be made (a file in its place): the job fails at its
    # task (it was left running, the queue's thread ending on tasks[None]).
    blocker = TEMP / "a-file"
    blocker.write_text("x")
    job = output_as(Job(inputs=[str(source)], tasks=[wait()]), folder=str(blocker / "sub"))
    run(job)
    check("output folder not made: failed at the task, with its reason",
          job.status == FAILED and job.current_task == 0 and "Cannot create the folder" in job.error,
          f"{job.status} {job.current_task} {job.error}")
    check("output folder not made: in the log", any("Cannot create the folder" in line
                                                    for line in job.log))

    # Requeued after a run: the last output is no longer shown as the job's.
    job = output_as(Job(inputs=[str(source)], tasks=[wait()]), "again")
    run(job)
    first = job.result_path
    job.requeue()
    check("requeue: the last run's output is forgotten", first and not job.result_path,
          job.result_path)

    # A bug in the app itself (here plan_tasks) fails the job; the queue goes on.
    from PySide6.QtWidgets import QApplication
    import studio.jobs.plan as plan_module
    from studio.jobs import runner as runner_module
    app = QApplication.instance() or QApplication([])   # the GUI checks later need widgets
    real_plan, real_root = runner_module.plan_tasks, plan_module.default_work_root
    plan_module.default_work_root = lambda: WORK   # not the user's %TEMP%\studio
    calls = []

    def broken_plan(job, root=None):
        calls.append(job)
        if len(calls) == 1:
            raise RuntimeError("planned bug")
        return real_plan(job, root)

    hooked = []
    real_hook = threading.excepthook
    threading.excepthook = lambda args: hooked.append(args.exc_type)
    runner_module.plan_tasks = broken_plan
    try:
        queued = [output_as(Job(inputs=[str(source)], tasks=[wait(seconds=0)]),
                            f"queue{n}", folder=str(TEMP / "queued")) for n in range(2)]
        queue = runner_module.QueueRunner(lambda: queued)
        ended = []
        queue.job_finished.connect(lambda job: ended.append(job.status))
        queue.start()
        deadline = time.monotonic() + 20
        while (queue.active or len(ended) < 2) and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        app.processEvents()
    finally:
        runner_module.plan_tasks, plan_module.default_work_root = real_plan, real_root
        threading.excepthook = real_hook
    check("queue: a bug in run_job fails that job and the next one runs",
          ended == [FAILED, DONE] and "RuntimeError: planned bug" in queued[0].error, str(ended))
    check("queue: the bug goes to threading.excepthook (data/error.log)",
          hooked == [RuntimeError], str(hooked))

    # Progress in parts of a whole (frames=False) counts no frames: no fps for that task;
    # the job's fps is of the frames of the last task that counted them.
    class Parts(TaskType):
        writes_output = False

        def run(self, context):
            context.progress(500, 1000, frames=False)
            context.progress(1000, 1000, frames=False)

    REGISTRY.types["parts"] = Parts("parts", TEMP, lambda t: t)
    job = output_as(Job(inputs=[str(source)], tasks=[wait(), TaskEntry("parts")]), "parts")
    run(job)
    second = job.log.index("----- [2/2] Task -----")
    parts_line = next((line for line in job.log[second:] if line.startswith("Done in ")), "")
    check("parts: done, no frames counted, its line has the time only",
          job.status == DONE and job.tasks[1].frames == 0 and job.tasks[1].average_fps() is None
          and parts_line and "frames" not in parts_line, parts_line or "\n".join(job.log))
    check("parts: the job's fps from the frames task 1 counted",
          job.output_frames() == 4 and job.average_fps() is not None, str(job.output_frames()))
    tip = job_tooltip(job).splitlines()
    check("tooltip: no fps for a task that counted no frames",
          tip[3].startswith("2. Task — Done in ") and "fps" not in tip[3], str(tip))
    del REGISTRY.types["parts"]

    # Output names.
    job = output_as(Job(inputs=[str(source)], tasks=[wait()]), folder=str(TEMP / "out"))
    check("plan: output folder", plan_tasks(job, WORK)[-1].output == TEMP / "out" / "clip.mp4")
    job = output_as(Job(inputs=[str(source)], tasks=[wait()]), path=str(TEMP / "x.mkv"))
    check("plan: a folder, a name, replacing what is there",
          plan_tasks(job, WORK)[-1].output == TEMP / "x.mp4"
          and plan_tasks(job, WORK)[-1].way == REPLACE, str(plan_tasks(job, WORK)[-1]))
    job = Job(inputs=[str(source)], tasks=[wait(), wait()])
    plans = plan_tasks(job, WORK)
    check("plan: intermediate in the working folder", plans[0].output.parent == work_dir(job, WORK))


def store_checks() -> None:
    jobs = [Job(inputs=["C:\\a.mp4"], tasks=[wait()]), Job(inputs=["C:\\b.mp4"], status="running",
                                                           tasks=[wait()])]
    jobs[1].tasks[0].status = "running"
    store.save_queue(jobs)
    loaded = store.load_queue()
    check("store: round trip", [j.inputs for j in loaded] == [j.inputs for j in jobs]
          and loaded[0].tasks[0].values == jobs[0].tasks[0].values)
    check("store: a running job loads as canceled",
          loaded[1].status == CANCELED and loaded[1].tasks[0].status == CANCELED)
    check("store: no temporary file left", not list(store.queue_file().parent.glob("*.tmp")))
    data = json.loads(store.queue_file().read_text(encoding="utf-8"))
    data["jobs"][0]["tasks"][0]["unknown"] = 1
    store.queue_file().write_text(json.dumps(data), encoding="utf-8")
    check("store: an unknown entry sets the file aside", store.load_queue() == [])
    aside = list(store.queue_file().parent.glob("queue.incompatible-*.json"))
    check("store: the file is kept under a new name", len(aside) == 1 and not store.queue_file().exists())
    check("store: the problem is reported", any("unknown entries" in p for p in data_files.LOAD_PROBLEMS),
          str(data_files.LOAD_PROBLEMS))


def bar_height_checks(app, window, jobs) -> None:
    """Only a running job's item has the room for the progress bar."""
    from studio.job_list import JobDelegate
    from studio.jobs.job import RUNNING

    view = window.job_list
    window.show()

    def heights() -> list[int]:
        for _ in range(5):
            app.processEvents()
        return [view.visualRect(window.model.index(i, 0)).height() for i in range(len(jobs))]

    before = heights()
    check("bar: no room for it while no job runs", len(set(before)) == 1, str(before))
    status = jobs[0].status
    jobs[0].status = RUNNING
    window.model.job_changed(jobs[0])
    running = heights()
    check("bar: a running job's item is taller by the bar",
          running[0] == before[0] + JobDelegate.BAR + 2 and running[1:] == before[1:], str(running))
    jobs[0].status = status
    window.model.job_changed(jobs[0])
    check("bar: back when it stops", heights() == before, str(heights()))
    window.hide()


def gui_checks() -> None:
    """The window with the queue runner: two jobs run in order, one fails, a skipped one
    does not run; skipping toggles; a job's tasks can be cleared."""
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from studio import paths

    paths.default_work_root = lambda: WORK  # keep the working folders in the test folder
    import studio.jobs.plan as plan_module

    plan_module.default_work_root = lambda: WORK
    data_files.LOAD_PROBLEMS.clear()
    store.queue_file().unlink(missing_ok=True)
    from studio.main_window import MainWindow

    window = MainWindow()
    source = TEMP / "videos" / "gui.mp4"
    source.write_bytes(b"x" * 100)
    folder = TEMP / "videos" / "folder"
    folder.mkdir()
    for name in ("b10.vob", "b2.vob", "notes.txt"):
        (folder / name).write_bytes(b"v")
    window.add_paths([str(source), str(folder)])
    jobs = window.model.jobs
    check("gui: a file and a folder make two jobs", len(jobs) == 2)
    check("gui: the folder's videos joined in natural order",
          [Path(p).name for p in jobs[1].inputs] == ["b2.vob", "b10.vob"], str(jobs[1].inputs))
    jobs[0].tasks = [wait(), wait()]
    jobs[1].tasks = [wait(fail_at=1)]
    window.add_paths([str(source)])
    check("gui: a new job gets the last job's tasks",
          [t.values for t in window.model.jobs[2].tasks] == [t.values for t in jobs[1].tasks])
    window._reselect([jobs[2]])
    window._toggle_skip()
    check("gui: skip", jobs[2].status == SKIPPED)
    window._reselect([jobs[0]])     # its log is shown while it runs
    order: list[str] = []
    window.runner.job_started.connect(lambda job: order.append(job.name))
    loop = QEventLoop()
    window.runner.running_changed.connect(lambda running: running or QTimer.singleShot(0, loop.quit))
    window._start()
    QTimer.singleShot(20000, loop.quit)
    loop.exec()
    check("gui: jobs ran in list order", order == ["gui.mp4", "b2.vob"], str(order))
    check("gui: statuses (the skipped job did not run)", [j.status for j in jobs] == [DONE, FAILED, SKIPPED],
          str([j.status for j in jobs]))
    check("gui: runner stopped", not window.runner.active)
    shown = window.job_log.toPlainText().splitlines()
    check("gui: the log shown while the job ran has every line, the tasks' rules too",
          shown == jobs[0].log and len([line for line in shown if line.startswith("----- [")]) == 2,
          "\n".join(shown))
    bar_height_checks(app, window, jobs)
    window.model.save()
    saved = store.load_queue()
    check("gui: queue saved", [j.status for j in saved] == [DONE, FAILED, SKIPPED])
    window._reselect([jobs[1], jobs[2]])
    window._toggle_skip()
    check("gui: skipping a failed and a skipped job skips both",
          [jobs[1].status, jobs[2].status] == [SKIPPED, SKIPPED])
    window._toggle_skip()
    check("gui: skipping only skipped jobs requeues them",
          [jobs[1].status, jobs[2].status] == [WAITING, WAITING])
    # A job the queue has taken (not running yet): not removed, skipped or requeued.
    window.runner.current = jobs[1]
    window._remove([jobs[1]])
    window._reselect([jobs[1]])
    window._toggle_skip()
    check("gui: a job the queue has taken stays, waiting",
          jobs[1] in window.model.jobs and jobs[1].status == WAITING)
    window.runner.current = None
    # A late running_changed(False) of a run that ended: the buttons follow the queue's state.
    window.runner._thread = threading.Thread(target=time.sleep, args=(0.5,))
    window.runner._ended = False
    window.runner._thread.start()
    window._running_changed(False)
    check("gui: a late 'not running' while a run goes on: Stop stays on",
          window.stop_action.isEnabled() and not window.start_action.isEnabled())
    window.runner._thread.join()
    window.runner._ended = True
    window._running_changed(True)
    check("gui: and when it has ended: Start on", window.start_action.isEnabled())
    from PySide6.QtWidgets import QMessageBox

    asked = QMessageBox.question
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    window._reselect([jobs[2]])
    window._selection_changed()
    window.job_panel.clear_tasks()
    QMessageBox.question = asked
    check("gui: clearing a job's tasks", jobs[2].tasks == [] and len(jobs[1].tasks) == 1)
    window._reselect([jobs[1]])
    window._requeue()
    check("gui: requeue", jobs[1].status == WAITING)
    window.close()
    app.processEvents()


def main() -> int:
    tasks = make_task_folders()
    loader_checks(tasks)
    private_checks()
    runner_checks()
    store_checks()
    gui_checks()
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
