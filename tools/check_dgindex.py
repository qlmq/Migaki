"""Checks of the DGIndex task, the tool table (Preferences > Tools) and the run
of the tasks before one for its preview: CPU only.

    .venv\\Scripts\\python.exe tools\\check_dgindex.py

Uses a temporary data folder; from the real one it takes only the path of
DGIndex (data/tools.json) and the AviSynth plugin folders (for DGDecode's
D2VSource). ffmpeg / ffprobe from PATH. Prints OK / NG per check.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

from checklib import ROOT, check, finish, need_tools, output_as, run_hidden, scratch

TEMP = scratch("studio-check-h-", [ROOT / "examples" / "tasks"])
REAL_DATA = ROOT / "data"

from studio import tools  # noqa: E402
from studio.jobs.checks import job_problems  # noqa: E402
from studio.jobs.job import DONE, FAILED, WAITING, Job, TaskEntry  # noqa: E402
from studio.jobs.runner import PREPARING, run_job, run_tasks_before  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

WORK = TEMP / "work"
FFMPEG, FFPROBE = need_tools("ffmpeg", "ffprobe").values()
DVD_TEMPLATE = """# A DVD template for the check
# @input: d2v
D2VSource(d2v_path)
(wav_count > 0) ? AudioDub(last, WAVSource(wav_path)) : last
Crop(crop_left, crop_top, -crop_right, -crop_bottom)
Trim(trim_start, 0)
"""


def probe(path: Path) -> dict:
    out = run_hidden([FFPROBE, "-v", "error", "-count_frames", "-show_streams",
                      "-show_chapters", "-of", "json", str(path)])
    data = json.loads(out or "{}")
    video = next((s for s in data.get("streams", []) if s["codec_type"] == "video"), {})
    return {"codec": video.get("codec_name"), "frames": int(video.get("nb_read_frames") or 0),
            "audio": [s["codec_name"] for s in data.get("streams", []) if s["codec_type"] == "audio"],
            "chapters": len(data.get("chapters", []))}


def setup() -> list[Path]:
    """The real DGIndex and plugin folders in the temporary data folder; two VOBs."""
    real_tools = json.loads((REAL_DATA / "tools.json").read_text(encoding="utf-8"))
    tools.save({"dgindex": real_tools["dgindex"]})
    real = json.loads((REAL_DATA / "tasks" / "avisynth" / "settings.json").read_text("utf-8"))
    from studio_tasks.avisynth.core.settings import Settings
    from studio_tasks.avisynth.core.templates import TemplateStore

    store = TemplateStore()
    store.save("DVD", DVD_TEMPLATE)
    store.save("Bars", "BlankClip(length=30, width=320, height=240, pixel_type=\"YV12\", fps=30)\n")
    settings = Settings.load()
    settings.autoload_dirs = real.get("autoload_dirs", [])
    settings.default_template = "DVD"
    settings.save()
    vobs = []
    for number, (seconds, tone) in enumerate(((2, 440), (3, 660)), 1):
        vob = TEMP / "dvd" / f"VTS_01_{number}.VOB"
        vob.parent.mkdir(exist_ok=True)
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=size=720x480:rate=30000/1001:duration={seconds}",
                        "-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={seconds}",
                        "-c:v", "mpeg2video", "-b:v", "6M", "-g", "15", "-c:a", "ac3", "-b:a", "192k",
                        "-f", "vob", str(vob)], check=True, stdin=subprocess.DEVNULL)
        vobs.append(vob)
    return vobs


def main() -> int:
    REGISTRY.load(task_directories())
    check("load: dgindex, avisynth, ffmpeg from one folder",
          all(REGISTRY.get(i) is not None for i in ("dgindex", "avisynth", "ffmpeg")),
          "\n".join(REGISTRY.problems))
    vobs = setup()
    found_checks()
    requested_checks()
    problem_checks(vobs)
    run_checks(vobs)
    settings_checks(vobs)
    gui_checks(vobs)
    return finish(TEMP)


def found_checks() -> None:
    folder = TEMP / "bin"
    folder.mkdir()
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        (folder / name).write_bytes(b"")
    paths = {"ffmpeg": str(folder / "ffmpeg.exe")}
    check("found: a path set", tools.found("ffmpeg", paths=paths)[:2]
          == (str(folder / "ffmpeg.exe"), tools.SET))
    check("found: ffprobe next to the ffmpeg set", tools.found("ffprobe", paths=paths)
          == (str(folder / "ffprobe.exe"), tools.NEXT_TO, "ffmpeg"))
    check("found: PATH when nothing is set", tools.found("ffmpeg", paths={})[1] == tools.PATH)
    check("found: a path set that is not there",
          tools.found("ffmpeg", paths={"ffmpeg": str(folder / "no.exe")})[:2] == (None, tools.MISSING))
    check("found: not anywhere", tools.found("no-such-tool-x", paths={})[:2] == (None, tools.UNSET))
    check("found: python is the app's", tools.found("python", paths={})[1] == tools.APP)
    folder_tool = tools.Tool("engine", folder=True)
    check("found: a folder tool needs a folder",
          tools.found("engine", folder_tool, {"engine": str(folder)})[1] == tools.SET
          and tools.found("engine", folder_tool, {"engine": paths["ffmpeg"]})[1] == tools.MISSING
          and tools.found("engine", folder_tool, {})[1] == tools.UNSET)
    fallback = tools.Tool("engine_python", fallback=lambda: paths["ffmpeg"])
    check("found: the tool's own fallback", tools.found("engine_python", fallback, {})
          == (paths["ffmpeg"], tools.DEFAULT, ""))


def requested_checks() -> None:
    wanted = tools.requested(REGISTRY.ordered())
    users = {name: sorted(t.id for t in r.task_types) for name, r in wanted.items()}
    check("requested: DGIndex by the DGIndex task", users.get("dgindex") == ["dgindex"], str(users))
    check("requested: ffmpeg by every task that runs it",
          {"avisynth", "dgindex", "ffmpeg", "hqdn3d"} <= set(users.get("ffmpeg", [])), str(users))
    check("requested: ffprobe is the app's too", wanted["ffprobe"].app)
    check("requested: the FlashVSR+ folder is a folder", wanted["flashvsr"].tool.folder
          and wanted["flashvsr_python"].tool.optional)
    check("requested: a command task's tools from its command ({ffmpeg}, not {strength})",
          [t.name for t in REGISTRY.get("hqdn3d").tools()] == ["ffmpeg"],
          str([t.name for t in REGISTRY.get("hqdn3d").tools()]))
    check("requested: the description is kept", bool(wanted["dgindex"].tool.description))


def entries(*types: str) -> list[TaskEntry]:
    return [TaskEntry(t, REGISTRY.get(t).default_values()) for t in types]


def problem_checks(vobs: list[Path]) -> None:
    inputs = [str(p) for p in vobs]
    job = Job(inputs=inputs, tasks=entries("dgindex", "avisynth", "ffmpeg"))
    check("problems: DGIndex -> AviSynth (DVD) -> encode: none", job_problems(job) == [],
          str(job_problems(job)))
    job = Job(inputs=inputs, tasks=entries("avisynth", "ffmpeg"))
    check("problems: a DVD template without DGIndex",
          any("put the DGIndex task before" in p for p in job_problems(job)), str(job_problems(job)))
    job = Job(inputs=[str(TEMP / "x.d2v")], tasks=entries("avisynth", "ffmpeg"))
    check("problems: a project given as the job's file is fine",
          not any("DGIndex" in p for p in job_problems(job, inputs=False)),
          str(job_problems(job, inputs=False)))
    job = Job(inputs=inputs, tasks=entries("dgindex", "avisynth", "ffmpeg"))
    job.tasks[1].values["template"] = "Bars"
    check("problems: DGIndex before a template without # @input: not checked (it reads any)",
          not any("# @input" in p for p in job_problems(job)), str(job_problems(job)))
    from studio_tasks.avisynth.core.templates import TemplateStore

    TemplateStore().save("Mp4 only", "# @input: .MP4, mkv\nFFMS2(input_path)\n")
    job.tasks[1].values["template"] = "Mp4 only"
    check("problems: DGIndex before a template for other files (# @input)",
          any("reads only .mp4, .mkv files (# @input), not .d2v" in p for p in job_problems(job)),
          str(job_problems(job)))
    job = Job(inputs=inputs, tasks=entries("avisynth", "ffmpeg"))
    job.tasks[0].values["template"] = "Mp4 only"
    check("problems: the job's files checked too (# @input)",
          any("not .vob" in p for p in job_problems(job)), str(job_problems(job)))
    job = Job(inputs=[str(TEMP / "x.MKV")], tasks=entries("avisynth", "ffmpeg"))
    job.tasks[0].values["template"] = "Mp4 only"
    check("problems: an extension it reads (any case): none",
          not any("# @input" in p for p in job_problems(job, inputs=False)),
          str(job_problems(job, inputs=False)))
    TemplateStore().delete("Mp4 only")
    job = Job(inputs=inputs, tasks=entries("dgindex", "ffmpeg"))
    check("problems: only AviSynth reads DGIndex's output",
          any("cannot read the output of DGIndex" in p for p in job_problems(job)),
          str(job_problems(job)))
    job = Job(inputs=inputs, tasks=entries("dgindex"))
    check("problems: a job cannot end with DGIndex (add AviSynth)",
          any("add AviSynth after it" in p for p in job_problems(job)), str(job_problems(job)))
    saved = tools.configured()
    tools.save({**saved, "dgindex": str(TEMP / "missing" / "DGIndex.exe")})
    job = Job(inputs=inputs, tasks=entries("dgindex", "avisynth", "ffmpeg"))
    check("problems: a tool's path that is not there",
          any("dgindex is not where its path says" in p for p in job_problems(job)),
          str(job_problems(job)))
    tools.save(saved)

    from studio.jobs.workflows import new_job_tasks

    tagged = TEMP / "dvd" / "VTS_01_1 {crop@8,8,0,0}.VOB"
    copies = new_job_tasks(entries("dgindex", "avisynth"), [str(tagged)])
    check("new job: the file name's crop reaches AviSynth after DGIndex",
          copies[1].values["crop_offset"] == [8, 8, 0, 0], str(copies[1].values["crop_offset"]))


def run_checks(vobs: list[Path]) -> None:
    from studio_tasks.avisynth.core.prep import files_folder

    job = output_as(Job(inputs=[str(p) for p in vobs], tasks=entries("dgindex", "avisynth", "ffmpeg")),
                    "dvd")
    job.tasks[1].values["file_chapters"] = True
    # The preview's run: the tasks before the AviSynth task.
    inputs = run_tasks_before(job, 1, threading.Event(), root=WORK)
    d2v = Path(inputs[0]) if inputs else Path()
    check("preview input: the DGIndex project", d2v.suffix == ".d2v" and d2v.is_file()
          and job.tasks[0].status == DONE, str(inputs))
    files = files_folder(d2v)
    check("preview input: the WAV and the manifest next to it",
          (files / "prep.json").is_file() and (files / "track_1.wav").is_file(),
          str(sorted(p.name for p in files.iterdir())) if files.is_dir() else "no folder")
    check("preview input: the job stays waiting", job.status == WAITING)
    again = run_tasks_before(job, 1, threading.Event(), root=WORK)
    check("preview input again: reused", again == inputs
          and any(line.startswith("Reusing ") for line in job.log[-3:]), "\n".join(job.log[-3:]))

    run_job(job, threading.Event(), root=WORK)
    info = probe(Path(job.result_path)) if job.result_path else {}
    log = "\n".join(job.log)
    check("DGIndex -> AviSynth -> encode: done", job.status == DONE, job.error)
    check("the job reused the preview's DGIndex run", "----- [1/3] DGIndex -----\nReusing " in log, log[:400])
    check("output: FFV1, 5 s of frames, Opus from the WAV",
          info.get("codec") == "ffv1" and 148 <= info.get("frames", 0) <= 152
          and info.get("audio") == ["opus"], str(info))
    check("output: a chapter at each VOB's start (from the project)", info.get("chapters") == 2,
          str(info))

    from studio.jobs.runner import QueueRunner

    waiting = Job(inputs=[str(vobs[0])], tasks=entries("dgindex", "avisynth", "ffmpeg"))
    runner = QueueRunner(lambda: [waiting])
    PREPARING.add(waiting.id)
    check("queue: a job being prepared for a preview is left alone", runner._next() is None)
    PREPARING.discard(waiting.id)
    check("queue: ... and taken after", runner._next() is waiting)


_APP = None


def settings_checks(vobs: list[Path]) -> None:
    """The DGIndex task's settings: -fo, -ia and the audio tracks (-om 1 -tn)."""
    import hashlib
    from dataclasses import asdict

    from studio_tasks.avisynth import dgindex
    from studio_tasks.avisynth.core.prep import files_folder

    from PySide6.QtWidgets import QApplication

    global _APP     # widgets need it (kept for gui_checks: it must outlive this function)
    _APP = QApplication.instance() or QApplication([])
    task = REGISTRY.get("dgindex")
    before = hashlib.sha1(repr(asdict(dgindex.DGINDEX)).encode("utf-8")).hexdigest()
    check("dgindex settings: the defaults run the same command (nothing is redone)",
          dgindex.command({}) == dgindex.DGINDEX.command
          and task.fingerprint(task.default_values()) == before)
    check("dgindex settings: problems", task.problems(task.default_values()) == []
          and task.problems({"audio": "some", "tracks": ""}) != []
          and task.problems({"audio": "some", "tracks": "8z"}) != []
          and task.problems({"audio": "some", "tracks": "80, 81"}) == [],
          str(task.problems({"audio": "some", "tracks": "8z"})))
    check("dgindex settings: saved values checked", task.saved_problems({"om": "2"}) != []
          and task.saved_problems({"idct": "9"}) != [] and task.saved_problems({}) == [])
    check("dgindex settings: the summary shows what differs",
          task.summary({}) == "" and task.summary(
              {"field_operation": "1", "audio": "some", "tracks": "80"}) == "Force film · tracks 80",
          task.summary({"field_operation": "1", "audio": "some", "tracks": "80"}))
    editor = task.create_editor(None)
    editor.set_values(task.default_values())
    tracks = editor.rows["tracks"][1]
    disabled = not tracks.isEnabled()
    editor.set_values({**task.default_values(), "audio": "some", "tracks": "80"})
    check("dgindex settings: the editor (track IDs only for some tracks)",
          set(editor.rows) == {"field_operation", "idct", "audio", "tracks"} and disabled
          and tracks.isEnabled())

    def run(values: dict):
        job = Job(inputs=[str(vobs[0])], tasks=entries("dgindex", "avisynth", "ffmpeg"))
        job.tasks[0].values.update(values)
        from studio.taskkit.base import TaskError
        try:
            made = run_tasks_before(job, 1, threading.Event(), root=WORK)
        except TaskError:
            return job, None
        return job, Path(made[0]) if made else None

    job, d2v = run({"field_operation": "2", "idct": "5", "audio": "some", "tracks": "80"})
    text = d2v.read_text(encoding="latin-1") if d2v else ""
    check("dgindex settings: -fo 2 -ia 5 in the project, track 80 as the WAV",
          "Field_Operation=2" in text and "iDCT_Algorithm=5" in text
          and (files_folder(d2v) / "track_1.wav").is_file(), job.error)
    job, d2v = run({"audio": "some", "tracks": "82"})
    check("dgindex settings: a track the input does not have fails the task",
          d2v is None and job.tasks[0].status == FAILED and "82" in job.tasks[0].error,
          f"{job.tasks[0].status} {job.tasks[0].error}")


def gui_checks(vobs: list[Path]) -> None:
    from PySide6.QtWidgets import QApplication

    from studio.job_panel import JobPanel
    from studio.jobs.workflows import WorkflowStore
    from studio.shell.tool_table import ToolTable

    app = QApplication.instance() or QApplication([])
    table = ToolTable()
    names = [table.item(r, 0).text() for r in range(table.rowCount())]
    check("tool table: every tool asked for", {"dgindex", "ffmpeg", "ffprobe", "flashvsr"} <= set(names),
          str(names))
    check("tool table: an unset tool shows where it is found",
          "(PATH)" in table.edits["ffmpeg"].placeholderText()
          and table.edits["ffmpeg"].text() == "", table.edits["ffmpeg"].placeholderText())
    folder = TEMP / "drop" / "bin"
    folder.mkdir(parents=True)
    (folder / "ffmpeg.exe").write_bytes(b"")
    (folder / "ffprobe.exe").write_bytes(b"")
    done = table.dropped([folder.parent])
    check("tool table: a dropped folder sets its tools (bin too)", sorted(done) == ["ffmpeg", "ffprobe"]
          and table.values()["ffmpeg"] == str(folder / "ffmpeg.exe"), str(done))
    table.edits["ffprobe"].setText("")
    check("tool table: ffprobe then next to that ffmpeg",
          "next to ffmpeg" in table.edits["ffprobe"].placeholderText(),
          table.edits["ffprobe"].placeholderText())
    tools.save({**tools.configured(), "old-tool": "C:\\old.exe"})
    table = ToolTable()
    row = next(r for r in range(table.rowCount()) if table.item(r, 0).text() == "old-tool")
    check("tool table: a tool no task uses stays", table.item(row, 4).text() != "")

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton, QWidget

    from studio.shell.preferences import PreferencesDialog

    holder = QWidget()
    dialog = PreferencesDialog(holder)
    dialog.tools.edits["old-tool"].setText("")
    dialog.accept()
    check("preferences: OK saves the table (an emptied path is dropped)",
          "old-tool" not in tools.configured() and "dgindex" in tools.configured())

    # The AviSynth task's preview after DGIndex: the panel gives the editor a maker.
    from studio_tasks.avisynth.core.prep import files_folder

    job = Job(inputs=[str(p) for p in vobs], tasks=entries("dgindex", "avisynth", "ffmpeg"))
    panel = JobPanel(WorkflowStore())
    edited: list = []
    panel.jobs_edited.connect(edited.append)
    panel.set_jobs([job])
    panel._choose_page(("task", 1, 0))
    editor = panel._editor
    check("panel: the AviSynth editor can make its input", editor is not None
          and editor.make_input is not None and editor.panel.preview_button.isEnabled())
    check("panel: no problems shown", panel.tasks_note.isHidden(), panel.tasks_note.text())

    # The task's shared settings are in Preferences, under its name.
    from studio_tasks.avisynth.core.settings import Settings as AvsSettings

    requested: list = []
    panel.settings_requested.connect(lambda *a: requested.append(a))
    template = editor.job.template
    editor.panel.edit_templates.emit(template)
    check("panel: the template's Edit asks for Preferences at it",
          requested == [("avisynth", "templates", template)], str(requested))
    check("editor: no settings button of its own", not any(
        b.text().startswith("Templates") for b in editor.findChildren(QPushButton)))
    dialog = PreferencesDialog(holder, ("avisynth", "templates"), template)
    check("preferences: the AviSynth pages are there",
          [k for o, k in dialog.pages if o == "avisynth"]
          == ["general", "avisynth", "appearance", "editor", "templates"], str(list(dialog.pages)))
    page = dialog.sidebar.currentItem().data(0, Qt.ItemDataRole.UserRole)
    avs_settings = dialog.task_settings["avisynth"]
    check("preferences: opened at the template", page[:2] == ("avisynth", "templates")
          and avs_settings.templates.current == template, f"{page} {avs_settings.templates.current}")
    before = AvsSettings.load().file_chapters
    avs_settings.general.file_chapters.setChecked(not before)
    dialog.accept()
    check("preferences: OK saves the AviSynth settings", AvsSettings.load().file_chapters != before)
    dialog = PreferencesDialog(holder)
    dialog.task_settings["avisynth"].general.file_chapters.setChecked(before)
    dialog.reject()
    check("preferences: Cancel keeps them", AvsSettings.load().file_chapters != before)
    dialog = PreferencesDialog(holder)
    dialog.task_settings["avisynth"].general.file_chapters.setChecked(before)
    dialog.accept()
    import studio.jobs.runner as runner_module

    real_root = runner_module.work_dir
    runner_module.work_dir = lambda job, root=None: real_root(job, WORK)
    try:
        made = editor.make_input()
    finally:
        runner_module.work_dir = real_root
    check("panel: the maker ran DGIndex and gave the project", bool(made)
          and made[0].endswith(".d2v") and files_folder(Path(made[0])).is_dir()
          and job.tasks[0].status == DONE and edited, str(made))
    preview_checks(editor, made, vobs, app)
    panel._choose_page(("task", 2, 0))
    check("panel: the encode has no maker (AviSynth cannot run for a preview)",
          not getattr(panel._editor, "make_input", None))
    job.tasks.insert(0, TaskEntry("avisynth", REGISTRY.get("avisynth").default_values()))
    panel.set_jobs([job])
    from studio.shell import theme

    check("panel: problems shown in the warning color", not panel.tasks_note.isHidden()
          and theme.hex_color("warning") in panel.tasks_note.styleSheet(), panel.tasks_note.text())
    app.processEvents()



def preview_checks(editor, made: list[str] | None, vobs: list[Path], app) -> None:
    """AvsBatch's preview after the DGIndex task: the Source tab shows the files the
    project indexes (ffmpeg cannot read a .d2v), the Output tab builds the script."""
    import time

    from studio_tasks.avisynth.core.prep import source_files
    from studio_tasks.avisynth.gui.preview import PreviewDialog

    check("preview: the source of a project is its VOBs",
          source_files(made or []) == [str(p) for p in vobs], str(source_files(made or [])))
    editor.inputs = list(made or [])
    editor.job.inputs = list(made or [])
    # Choosing another template makes the panel show its job again: the Input list
    # (the app shows the inputs) stays hidden.
    combo = editor.panel.template
    other = next((i for i in range(combo.count()) if i != combo.currentIndex()
                  and combo.itemData(i) not in (None, "")), None)
    if other is not None:
        before = combo.currentIndex()
        combo.setCurrentIndex(other)
        combo.activated.emit(other)
        app.processEvents()
        from studio.widgets import Section
        check("editor: no Input list after choosing another template",
              "Input" not in [w.accessibleName() for w in editor.panel.findChildren(Section)
                              if w.isVisibleTo(editor)], combo.currentText())
        combo.setCurrentIndex(before)
        combo.activated.emit(before)
        app.processEvents()
    dialog = PreviewDialog(editor.job, editor)
    shown: dict[str, list] = {"source": [], "output": []}
    for name in shown:
        view = getattr(dialog, name).view
        real = view.set_image

        def spy(image, error="", real=real, name=name):
            shown[name].append((image is not None and not image.isNull(), str(error)))
            real(image, error)
        view.set_image = spy
    asked: list = []
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.question = staticmethod(lambda *a, **k: asked.append(a) or QMessageBox.StandardButton.No)
    dialog.output.build(ask=True)
    end = time.monotonic() + 120
    while time.monotonic() < end and not (any(ok for ok, _ in shown["source"])
                                         and any(ok for ok, _ in shown["output"])):
        app.processEvents()
        time.sleep(0.05)
    check("preview: the Source tab shows a frame", any(ok for ok, _ in shown["source"]),
          str(shown["source"][-2:]))
    check("preview: the Output tab shows the script's frame, without asking to preprocess",
          any(ok for ok, _ in shown["output"]) and not asked, f"{shown['output'][-2:]} {asked}")
    # A VOB's frames are first its duration (audio included) times the frame rate, then
    # counted: the slider must end at the last real frame, which shows.
    source = dialog.source
    end = time.monotonic() + 60
    while time.monotonic() < end and (source.inputs is None
                                      or source.inputs.info.frames_estimated):
        app.processEvents()
        time.sleep(0.05)
    from studio_tasks.avisynth.core import encoder
    counted = encoder.count_frames(source.settings, source.inputs)
    check("preview: the source's frames are counted, not estimated",
          counted > 0 and source.frame.maximum() == counted - 1,
          f"slider ends at {source.frame.maximum()}, counted {counted}")
    shown["source"].clear()
    source.frame.setValue(source.frame.maximum())
    end = time.monotonic() + 30
    while time.monotonic() < end and not shown["source"]:
        app.processEvents()
        time.sleep(0.05)
    check("preview: the last source frame shows", any(ok for ok, _ in shown["source"]),
          str(shown["source"][-1:]))
    from studio_tasks.avisynth.gui.preview import _clock
    wanted = (f"{_clock(float(source.frame.value() / source.fps))} / "
              f"{_clock(float(source.frames / source.fps))}")
    check("preview: the frame's time and the length show", source.time.text() == wanted
          and _clock(3723.4567) == "1:02:03.457", f"{source.time.text()!r} vs {wanted!r}")
    # A click on the frame slider moves it there (the app's Fusion pages instead).
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    app.setStyle("Fusion")
    slider = dialog.source.slider
    dialog.show()
    app.processEvents()
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(int(slider.width() * 0.8), slider.height() // 2))
    wanted = slider.maximum() * 0.8
    check("preview: a click on the frame slider moves it there",
          abs(slider.value() - wanted) <= slider.maximum() * 0.05,
          f"{slider.value()} of {slider.maximum()}, width {slider.width()}")
    dialog.close()
    dialog.deleteLater()


if __name__ == "__main__":
    sys.exit(main())
