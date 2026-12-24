"""Make the README's pictures: docs/images/<picture>.<language>.png.

    uv run python tools/make_screenshots.py [--out <folder>] [language ...]

The main window with made-up jobs, in a temporary data folder: nothing of the user's
settings, presets or queue is read, and the task types git ignores (private ones) are
left out. Nothing runs (no GPU, no tools needed) and no window appears; Windows only,
for its fonts and the title bar.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from checklib import ROOT, scratch

LANGUAGES = ("en", "ja")
SIZE = (1280, 800)
VIDEOS = "D:\\Videos\\"
ENGINES = {     # the file that shows a folder is the engine's
    "flashvsr": "inference/run_stream.py", "recavsr": "inference.py",
    "relayvsr": "inference.py", "seedvr": "inference.py",
    "swiftvr": "scripts/inference.py"}


TEMPLATE = """# DVD (VOB) -> deinterlaced and cropped, 540p.
#
# @input: d2v
# @crop: 8,8,0,0

SetMemoryMax(8192)
D2VSource(d2v_path)

QTGMC(Preset="Slower", EdiThreads=8)
Crop(crop_left, crop_top, -crop_right, -crop_bottom)
Spline36Resize(960, 540)

# The first audio track (its delay is applied already).
(wav_count > 0) ? AudioDub(last, WAVSource(wav_path)) : last
Trim(trim_start, 0)

Prefetch(16)
"""


def make_tools(folder: Path) -> None:
    """Empty files in the tools' places, so that no job says a tool is missing."""
    from studio import tools

    paths = {}
    for name in ("ffmpeg", "ffprobe", "dgindex"):
        paths[name] = folder / f"{name}.exe"
    files = list(paths.values())
    for name, marker in ENGINES.items():
        paths[name] = folder / name
        files += [folder / name / marker, folder / name / ".venv/Scripts/python.exe"]
    for file in files:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
    tools.save({name: str(path) for name, path in paths.items()})


def make_jobs(tr) -> list:
    """A done, a running, a waiting and a skipped job."""
    from studio.jobs.job import DONE, RUNNING, SKIPPED, Job, TaskEntry
    from studio.taskkit.registry import REGISTRY

    def task(type_id: str, **saving) -> TaskEntry:
        return TaskEntry(type_id, REGISTRY.get(type_id).default_values(), saving=saving)

    def finish(entry: TaskEntry, start: float, seconds: float, frames: int = 0) -> float:
        entry.status, entry.frames = DONE, frames
        entry.started, entry.finished = start, start + seconds
        return entry.finished

    def disc() -> list[TaskEntry]:
        return [task("dgindex"), task("avisynth"), task("ffmpeg", place="input", name="{name}_540p"),
                task("flashvsr", name="{name}_4K")]

    now = time.time()
    done = Job(inputs=[VIDEOS + "Harbor festival 1998.vob"], tasks=disc(), status=DONE)
    done.started = now - 2302 - 6239      # (the next one started when it was done)
    end = done.started
    for entry, seconds, frames in zip(done.tasks, (6, 3, 410, 5820), (0, 0, 10800, 10800)):
        end = finish(entry, end, seconds, frames)
    done.finished = end

    running = Job(inputs=[VIDEOS + "Mountain railway 2001.vob"], tasks=disc(), status=RUNNING,
                  current_task=3)
    running.started = now - 2300
    end = running.started
    for entry, seconds, frames in zip(running.tasks, (5, 3, 344), (0, 0, 8990)):
        end = finish(entry, end, seconds, frames)
    upscale = running.tasks[3]
    upscale.status, upscale.started = RUNNING, end
    upscale.frames_done = upscale.frames = 3520
    upscale.frames_total, upscale.fps = 8990, 1.86

    waiting = Job(inputs=[VIDEOS + "Aquarium.mp4"],
                  tasks=[task("relayvsr", place="input", name="{name}_4K")])
    discs = Job(inputs=[VIDEOS + "Winter market 2003.vob"], tasks=disc())
    skipped = Job(inputs=[VIDEOS + "Test clip.mkv"], tasks=[task("swiftvr")], status=SKIPPED)
    return [done, running, discs, waiting, skipped]


def shoot(language: str, out: Path) -> None:
    temp = scratch("studio-check-shots-")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QTextCursor
    from PySide6.QtWidgets import QApplication, QPlainTextEdit

    from studio.flow_bar import OUTPUT_PAGE, task_page
    from studio.jobs import runner
    from studio.jobs.workflows import WorkflowStore
    from studio.shell import i18n, theme
    from studio.shell.i18n import tr
    from studio.taskkit.registry import load_all, private_task_ids

    app = QApplication([])
    app.setStyle("Fusion")
    if language == "en":
        app.setFont(QFont("Segoe UI", 9))      # an English Windows' (the Japanese one's draws \\ as ¥)
    theme.apply(theme.BUILT_IN["Light"], "Light")
    if language != "en" and (problem := i18n.load(language)):
        sys.exit(problem)
    registry = load_all()
    private = private_task_ids(registry)
    if private is None:
        sys.exit("git cannot tell which task types are private")
    for type_id in [i for i, t in registry.types.items() if t.folder.name in private]:
        del registry.types[type_id]
    make_tools(temp / "tools")
    from studio_tasks.avisynth.core.templates import TemplateStore

    TemplateStore().save("QTGMC", TEMPLATE)     # (none is built in)
    print(language, "task types:", ", ".join(registry.types))

    from studio import main_window

    jobs = make_jobs(tr)
    disc = "DVD → 4K"
    store = WorkflowStore()
    store.put(disc, jobs[0].tasks)
    store.put("RelayVSR 4K", jobs[3].tasks)
    store.set_default(disc)
    for job in jobs[:3]:
        job.workflow = disc

    runner.QueueRunner.active = property(lambda self: True)      # as if it ran the second job
    window = main_window.MainWindow()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.resize(*SIZE)
    window.show()
    window.runner.current = jobs[1]
    window.model.checks.ask = lambda _jobs: None    # (the made-up input files are not there)
    window.model.add(jobs)
    app.processEvents()
    window._running_changed(True)
    window.main_split.setSizes([SIZE[1] - 130, 130])
    # The log: only the jobs' lines, at their times (its first ones name the temporary folder).
    window._events.clear()
    window.log_event("info", tr("Added {count} job(s)").format(count=len(jobs)))
    window._job_started(jobs[0])
    window._job_finished(jobs[0])
    window._job_started(jobs[1])
    window._events = [(time.strftime("%H:%M:%S", time.localtime(at)), *event[1:]) for at, event in
                      zip((jobs[0].started - 40, jobs[0].started, jobs[0].finished,
                           jobs[1].started), window._events, strict=True)]

    def picture(name: str, scheme: str, job: int, page: tuple) -> None:
        theme.apply(theme.BUILT_IN[scheme], scheme)
        window._reselect([jobs[job]])
        window.job_panel._choose_page(page)
        app.processEvents()
        for script in window.job_panel.findChildren(QPlainTextEdit):
            # The AviSynth script from its first line of code, not the comments above.
            text = script.toPlainText()
            if "SetMemoryMax" in text:
                script.moveCursor(QTextCursor.MoveOperation.End)
                cursor = script.textCursor()
                cursor.setPosition(text.index("SetMemoryMax"))
                script.setTextCursor(cursor)
                script.verticalScrollBar().setValue(cursor.blockNumber())
        for _ in range(5):
            app.processEvents()
        file = out / f"{name}.{language}.png"
        window.grab().save(str(file))
        print(file, f"{file.stat().st_size // 1024} KB")

    picture("main", "Light", 2, task_page(3))
    picture("avisynth", "Dark", 2, task_page(1))
    picture("encoding", "Light", 3, task_page(0, 1))
    picture("output", "Light", 2, OUTPUT_PAGE)
    shutil.rmtree(temp, ignore_errors=True)
    sys.stdout.flush()
    os._exit(0)                      # (the window would ask about the running job)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("languages", nargs="*", metavar="language", default=LANGUAGES)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "images")
    parser.add_argument("--one", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    if options.one:
        shoot(options.languages[0], options.out)
    # One process per language: it is read once, at the start.
    env = {**os.environ, "QT_QPA_PLATFORM": "windows"}
    return max(subprocess.run([sys.executable, __file__, "--one", "--out", str(options.out),
                               language], env=env).returncode for language in options.languages)


if __name__ == "__main__":
    sys.exit(main())
