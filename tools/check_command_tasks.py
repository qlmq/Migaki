"""Checks of command task types (task.toml), the parameter editor and the process runner.

    .venv\\Scripts\\python.exe tools\\check_command_tasks.py

No GPU. Uses a temporary data folder and task folder, tools/test_tasks/fake_cli.py
(progress as regex / '\\r' / JSON / percent, failures, cancel) and the example
examples/tasks/hqdn3d with the ffmpeg found in PATH (a short test clip made
with ffmpeg's testsrc, CPU only; without ffmpeg and ffprobe in PATH it fails).
Prints OK / NG per check.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from checklib import ROOT, check, finish, need_tools, output_as, scratch

TEMP = scratch("studio-check-b2-", ["tasks", ROOT / "examples" / "tasks"])
TASKS = TEMP / "tasks"

from studio.jobs.job import CANCELED, DONE, FAILED, Job, TaskEntry  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

WORK = TEMP / "work"
FAKE = ROOT / "tools" / "test_tasks" / "fake_cli.py"


def toml_task(name: str, text: str) -> None:
    folder = TASKS / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "task.toml").write_text(text, encoding="utf-8")


FAKE_TASK = '''
label = "Fake {mode}"
output_extension = ".txt"
command = ["{{python}}", "{fake}", "{mode}", "{{output}}", "{{frames}}", "{{delay}}",
           {{ if = {{ extra = true }}, args = ["{{inputs}}"] }}]
[[parameters]]
name = "frames"
type = "int"
default = 20
min = 1
[[parameters]]
name = "delay"
type = "float"
default = 0.01
[[parameters]]
name = "extra"
type = "bool"
default = false
{sections}
'''


def make_tasks() -> None:
    fake = str(FAKE).replace("\\", "\\\\")
    sections = {
        "regex": '[progress]\nformat = "regex"\nstream = "stderr"\n'
                 "pattern = 'frame=\\s*(?P<frame>\\d+)\\s+fps=(?P<fps>[\\d.]+)'\n",
        "json": '[progress]\nformat = "json"\nstream = "stdout"\nprefix = "@@progress "\n',
        "percent": "[progress]\nformat = \"regex\"\npattern = 'progress (?P<percent>[\\d.]+)%'\n",
        "fail": "", "nooutput": "", "text": "", "grandchild": "",
        "ignore": '[cancel]\nmethod = "stdin"\ntext = "cancel"\ntimeout = 1\n',
        "stdin": '[cancel]\nmethod = "stdin"\ntext = "cancel"\ntimeout = 10\n',
    }
    for mode, section in sections.items():
        toml_task(f"fake-{mode}", FAKE_TASK.format(mode=mode, fake=fake, sections=section))
    toml_task("fake-kill", FAKE_TASK.format(mode="ignore", fake=fake, sections=""))
    # done / total that are not frames
    toml_task("fake-parts", FAKE_TASK.format(mode="json", fake=fake,
                                             sections=sections["json"] + "frames = false\n"))
    toml_task("missing-tool", 'command = ["{no_such_tool_x}", "{output}"]\n')
    toml_task("if-list", 'summary = "{mode} {flag}"\n'
              'command = ["{python}", "-c", "pass", { if = { mode = ["a", "b"] }, args = ["--ab"] },'
              ' { if = { flag = true }, args = ["--flag"] }]\n'
              '[[parameters]]\nname = "mode"\ntype = "choice"\nchoices = ["a", "b", "c"]\n'
              '[[parameters]]\nname = "flag"\ntype = "bool"\ndefault = false\n')
    folder = TASKS / "bom"          # as Notepad saves it
    folder.mkdir()
    (folder / "task.toml").write_text('label = "BOM"\ncommand = ["x"]\n', encoding="utf-8-sig")
    for name in ("my-task", "my_task"):   # one Python package name: studio_tasks.my_task
        folder = TASKS / name
        folder.mkdir()
        (folder / "main.py").write_text(
            "from studio.taskkit.base import TaskType\n\n\n"
            f"class Task(TaskType):\n    label = {name!r}\n\n\nTASK_TYPE = Task\n", encoding="utf-8")
    broken = {
        "bad-syntax": "label = \n",
        "bad-key": 'command = ["x"]\ncolor = "red"\n',
        "bad-type": 'command = ["x"]\n[[parameters]]\nname = "a"\ntype = "number"\n',
        "bad-enabled": 'command = ["x"]\n[[parameters]]\nname = "a"\nenabled_if = { b = 1 }\n',
        "bad-command": 'command = "ffmpeg -i x"\n',
        "bad-regex": 'command = ["x"]\n[progress]\nformat = "regex"\npattern = "("\n',
        "bad-format": 'command = ["x"]\n[progress]\nformat = "xml"\n',
        "bad-default": 'command = ["x"]\n[[parameters]]\nname = "a"\ntype = "int"\ndefault = 5\nmax = 3\n',
        "bad-if": 'command = ["x", { if = { nope = 1 }, args = ["y"] }]\n',
        "bad-if-table": 'command = ["x", { if = "a", args = ["y"] }]\n',
        "bad-inputs": 'command = ["x", "--list={inputs}"]\n',
        "bad-inputs-cwd": 'command = ["x"]\ncwd = "{inputs}"\n',
        "bad-writes": 'command = ["x"]\nwrites_output = "no"\n',
        "bad-timeout": 'command = ["x"]\n[cancel]\ntimeout = "5"\n',
        "bad-frames": 'command = ["x"]\n[progress]\nframes = 0\n',
    }
    for name, text in broken.items():
        toml_task(name, text)


def loader_checks() -> None:
    REGISTRY.load(task_directories())
    problems = "\n".join(REGISTRY.problems)
    for name in ("fake-regex", "fake-json", "hqdn3d", "missing-tool", "if-list"):
        check(f"load: {name}", REGISTRY.get(name) is not None, problems)
    check("load: a task.toml with a byte order mark", REGISTRY.get("bom") is not None
          and REGISTRY.get("bom").label == "BOM", problems)
    for name in ("bad-syntax", "bad-key", "bad-type", "bad-enabled", "bad-command", "bad-regex",
                 "bad-format", "bad-default", "bad-if", "bad-if-table", "bad-inputs",
                 "bad-inputs-cwd", "bad-writes", "bad-timeout", "bad-frames"):
        reported = [p for p in REGISTRY.problems if f"{os.sep}{name}:" in p]
        check(f"load: {name} reported", bool(reported) and REGISTRY.get(name) is None, problems)
    reported = [p for p in REGISTRY.problems if f"{os.sep}bad-inputs:" in p]
    check("load: {inputs} in an argument says where it may be",
          bool(reported) and "whole argument" in reported[0], str(reported))
    clash = [p for p in REGISTRY.problems if "Python package" in p]
    check("load: my-task and my_task, one package: the second reported",
          REGISTRY.get("my-task") is not None and REGISTRY.get("my_task") is None
          and len(clash) == 1 and f"{os.sep}my_task:" in clash[0], problems)
    hq = REGISTRY.get("hqdn3d")
    check("hqdn3d: defaults", hq.default_values()["luma_spatial"] == 4.0
          and hq.default_values()["audio"] is True)
    check("hqdn3d: summary", hq.display_name(hq.default_values()) == "Denoise (hqdn3d): 4.0",
          hq.display_name(hq.default_values()))
    check("hqdn3d: a bad value is a problem",
          hq.problems({**hq.default_values(), "luma_spatial": 99.0}) != [])
    check("hqdn3d: fingerprint changes with a value",
          hq.fingerprint(hq.default_values()) != hq.fingerprint({**hq.default_values(), "audio": False}))


def format_checks() -> None:
    """task.toml details: if with a list, the summary's bools, saved values; the shared
    helpers next to them (translated problems, BOM, which ffprobe)."""
    from studio import data_files, tools
    from studio.taskkit import params
    from studio.taskkit.base import RunContext

    task = REGISTRY.get("if-list")

    def arguments(values: dict) -> list[str]:
        context = RunContext(inputs=[TEMP / "in.txt"], output=TEMP / "out.txt", work_dir=TEMP,
                             values=values, canceled=threading.Event(),
                             report=lambda **_k: None, log=lambda _l: None)
        return task.arguments(context)[0]
    shown = {mode: "--ab" in arguments({"mode": mode, "flag": False}) for mode in "abc"}
    check("command: if with a list of values (any of them)",
          shown == {"a": True, "b": True, "c": False}, str(shown))
    check("command: a bool condition", "--flag" in arguments({"mode": "c", "flag": True}))
    check("summary: a bool as the command shows it (true / false)",
          task.summary({"mode": "a", "flag": True}) == "a true", task.summary({"flag": True}))
    check("saved values: today's are fine", task.saved_problems(task.default_values()) == [])
    check("saved values: an unknown key or a wrong type is a problem",
          task.saved_problems({"nope": 1}) != [] and task.saved_problems({"mode": "d"}) != []
          and task.saved_problems({"flag": "yes"}) != [], str(task.saved_problems({"nope": 1})))

    parameters = params.parse_parameters([
        {"name": "count", "type": "int", "label": "Count", "default": 2, "min": 1, "max": 9},
        {"name": "speed", "type": "choice", "label": "Speed",
         "choices": [{"value": "f", "label": "Fast"}, {"value": "s", "label": "Slow"}]},
        {"name": "note", "type": "text", "label": "Note", "required": True}])
    marked = params.problems(parameters, {"count": 0, "speed": "x", "note": ""},
                             lambda text: f"<{text}>")
    check("params: the problems translated, a choice by its labels", marked == [
        "<Count>: <must be at least {number}>".replace("{number}", "1"),
        "<Speed>: <must be one of {choices}>".replace("{choices}", "<Fast>, <Slow>"),
        "<Note>: <is required>"], str(marked))
    check("params: saved values in English, a choice by its values",
          params.saved_problems(parameters, {"count": 10, "speed": "x"})
          == ["count: must be at most 9", "speed: must be one of f, s"])

    bom = TEMP / "bom.json"
    bom.write_text('{"a": 1}', encoding="utf-8-sig")
    check("data files: JSON with a byte order mark read, not set aside",
          data_files.read_json(bom, None) == {"a": 1} and bom.exists())

    folders = {}
    for name, programs in (("dg", ("dgindex", "ffprobe")), ("ff", ("ffmpeg", "ffprobe"))):
        folders[name] = TEMP / "programs" / name
        folders[name].mkdir(parents=True)
        for program in programs:
            (folders[name] / f"{program}.exe").write_bytes(b"")
    paths = {"dgindex": str(folders["dg"] / "dgindex.exe"),
             "ffmpeg": str(folders["ff"] / "ffmpeg.exe")}
    found = tools.found("ffprobe", paths=paths)
    check("tools: ffprobe next to ffmpeg, not next to a program set before it",
          found == (str(folders["ff"] / "ffprobe.exe"), tools.NEXT_TO, "ffmpeg"), str(found))


def editor_checks() -> None:
    from PySide6.QtWidgets import QApplication

    from studio.taskkit import params

    if QApplication.instance() is None:
        QApplication([])
    parameters = params.parse_parameters([
        {"name": "mode", "type": "choice", "choices": ["fast", {"value": "slow", "label": "Slow"}]},
        {"name": "depth", "type": "int", "default": 3, "min": 1, "max": 9,
         "enabled_if": {"mode": "slow"}},
        {"name": "note", "type": "text", "required": True},
        {"name": "file", "type": "path"},
        {"name": "on", "type": "bool", "default": True}])
    editor = params.ParameterEditor(parameters, lambda t: t, None)
    seen: list[dict] = []
    editor.edited.connect(seen.append)
    editor.set_values({"mode": "fast"})
    check("editor: set_values sends nothing", seen == [])
    depth = editor.rows["depth"][1]
    check("editor: enabled_if off", not depth.isEnabled())
    editor.rows["mode"][1].setCurrentIndex(1)
    check("editor: edited with all values", seen and seen[-1]["mode"] == "slow"
          and seen[-1]["depth"] == 3 and seen[-1]["on"] is True, str(seen))
    check("editor: enabled_if on", depth.isEnabled())
    depth.setValue(50)
    check("editor: the range holds", seen[-1]["depth"] == 9)
    editor.set_read_only(True)
    check("editor: read-only", not depth.isEnabled() and not editor.rows["mode"][1].isEnabled())
    check("params: required text is a problem",
          params.problems(parameters, {"mode": "fast", "note": ""}, lambda t: t) == ["note: is required"])
    check("params: a condition that does not hold skips the check",
          params.problems(parameters, {"mode": "fast", "depth": 99, "note": "x"}, lambda t: t) == [])


def run(task: TaskEntry, inputs: list[Path], event: threading.Event | None = None,
        name: str = "out") -> Job:
    job = output_as(Job(inputs=[str(p) for p in inputs], tasks=[task]), name)
    run_job(job, event or threading.Event(), root=WORK)
    return job


def fake_checks() -> None:
    source = TEMP / "in.txt"
    source.write_text("input", encoding="utf-8")
    for mode in ("regex", "json", "percent"):
        job = run(TaskEntry(f"fake-{mode}", {"frames": 20, "delay": 0.01, "extra": False}), [source],
                  name=mode)
        task = job.tasks[0]
        # regex: the fake prints no total and there is no probe, so it stays unknown
        expected = {"percent": (1000, 1000), "regex": (20, 0)}.get(mode, (20, 20))
        check(f"{mode}: done", job.status == DONE, job.error)
        check(f"{mode}: progress to the end", (task.frames_done, task.frames_total) == expected,
              f"{task.frames_done}/{task.frames_total}")
        if mode != "percent":
            check(f"{mode}: fps", task.fps > 0)
        if mode == "json":
            check("json: frames counted", task.frames == 20, str(task.frames))
    job = run(TaskEntry("fake-parts", {"frames": 20, "delay": 0.01, "extra": False}), [source],
              name="parts")
    task = job.tasks[0]
    check("json, frames = false: progress, no frames counted", job.status == DONE
          and (task.frames_done, task.frames_total, task.frames) == (20, 20, 0),
          f"{task.frames_done}/{task.frames_total}, {task.frames}")

    # A program that leaves a process holding its output: the task ends without waiting.
    begin = time.monotonic()
    job = run(TaskEntry("fake-grandchild", {"frames": 1, "delay": 0.01, "extra": False}),
              [source], name="grandchild")
    took = time.monotonic() - begin
    pid = next((line.split()[1] for line in job.log if line.startswith("grandchild ")), "")
    check(f"grandchild holding the output: done in {took:.1f}s, said in the log",
          job.status == DONE and took < 8 and any("still holds its output" in line
                                                   for line in job.log), str(job.log[-4:]))
    if pid.isdigit():   # this check's own process
        subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
    job = run(TaskEntry("fake-regex", {"frames": 400, "delay": 0.005, "extra": False}), [source],
              name="quiet")
    progress_lines = [line for line in job.log if line.startswith("frame=")]
    check("regex: progress lines are thinned out in the log", len(progress_lines) <= 3,
          str(len(progress_lines)))
    job = run(TaskEntry("fake-fail", {}), [source], name="fail")
    check("fail: exit code reported", job.status == FAILED and "exit code 3" in job.error, job.error)
    check("fail: with the last line of its stderr", job.error.endswith(": something went wrong"),
          job.error)
    check("fail: its output is in the log", any("something went wrong" in l for l in job.log))
    job = run(TaskEntry("fake-nooutput", {}), [source], name="none")
    check("no output: failed", job.status == FAILED and "no output" in job.error, job.error)
    job = run(TaskEntry("fake-text", {}), [source], name="text")
    check("text: UTF-8 and cp932 lines decoded",
          "日本語 UTF-8" in job.log and "日本語 cp932" in job.log, str(job.log[-6:]))
    job = run(TaskEntry("missing-tool", {}), [source], name="tool")
    check("missing tool: named", job.status == FAILED and "no_such_tool_x" in job.error, job.error)

    second = TEMP / "in2.txt"
    second.write_text("2", encoding="utf-8")
    job = run(TaskEntry("fake-regex", {"frames": 2, "extra": True}), [source, second], name="extra")
    command = next(line for line in job.log if line.startswith("> "))
    check("command: {inputs} and a conditional entry",
          command.endswith(f"{source} {second}"), command)

    for name, mode, slow_ok in (("kill", "fake-kill", 2.0), ("stdin", "fake-stdin", 3.0),
                                ("stdin ignored, then killed", "fake-ignore", 4.0)):
        event = threading.Event()
        holder: list[Job] = []
        task = TaskEntry(mode, {"frames": 100000, "delay": 0.01, "extra": False})
        thread = threading.Thread(target=lambda: holder.append(run(task, [source], event, mode)))
        thread.start()
        time.sleep(1.0)
        begin = time.monotonic()
        event.set()
        thread.join(30)
        took = time.monotonic() - begin
        job = holder[0] if holder else None
        check(f"cancel ({name}): canceled in {took:.1f}s",
              job is not None and job.status == CANCELED and took < slow_ok,
              f"{job and job.status} after {took:.1f}s")
        if mode == "fake-stdin":
            check("cancel (stdin): the program stopped itself",
                  any("stopped by cancel" in line for line in job.log))
        if mode == "fake-ignore":
            killed = [line for line in job.log if line.startswith("Still running")]
            check("cancel (ignored): killed after the timeout, said once",
                  len(killed) == 1, str(killed))
    leftover = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"(Get-CimInstance Win32_Process | Where-Object {{ $_.Name -like 'python*' -and $_.CommandLine -like '*{FAKE.name}*' }})"
         ".ProcessId"], capture_output=True, text=True).stdout
    check("cancel: no fake_cli process left", not any(c.isdigit() for c in leftover), leftover)


def ffmpeg_checks() -> None:
    ffmpeg = need_tools("ffmpeg", "ffprobe")["ffmpeg"]
    clip = TEMP / "clip.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x240:rate=30:duration=4", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=4", "-c:v", "libx264", "-c:a", "aac", "-shortest",
                    str(clip)], check=True, stdin=subprocess.DEVNULL)
    job = run(TaskEntry("hqdn3d", REGISTRY.get("hqdn3d").default_values()), [clip], name="hq")
    task = job.tasks[0]
    out = Path(job.result_path) if job.result_path else None
    check("hqdn3d: done", job.status == DONE, job.error)
    check("hqdn3d: progress with the probed total", task.frames_total == 120
          and task.frames_done == 120, f"{task.frames_done}/{task.frames_total}")
    if out:
        probe = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-show_entries",
                                "stream=codec_name", "-of", "json", str(out)],
                               capture_output=True, text=True)
        codecs = [s["codec_name"] for s in json.loads(probe.stdout)["streams"]]
        check("hqdn3d: FFV1 with the audio copied", codecs == ["ffv1", "aac"], str(codecs))
    job = run(TaskEntry("hqdn3d", {**REGISTRY.get("hqdn3d").default_values(), "audio": False}),
              [clip], name="hq-noaudio")
    probe = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-show_entries",
                            "stream=codec_name", "-of", "json", job.result_path],
                           capture_output=True, text=True)
    codecs = [s["codec_name"] for s in json.loads(probe.stdout)["streams"]]
    check("hqdn3d: no audio when unchecked", codecs == ["ffv1"], str(codecs))


def main() -> int:
    make_tasks()
    loader_checks()
    format_checks()
    editor_checks()
    fake_checks()
    ffmpeg_checks()
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
