"""Checks of installing a tool from Preferences > Tools (studio/installer.py).

    .venv\\Scripts\\python.exe tools\\check_installer.py

No GPU and no downloads: the steps are small Python commands, and one real ``uv venv`` with
the Python that is there. Uses a temporary data folder, so engines/ is there too. Prints
OK / NG per check.
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from dataclasses import replace

from checklib import ROOT, check, finish, scratch

TEMP = scratch("studio-check-installer-")

from PySide6.QtWidgets import QApplication  # noqa: E402

from studio import installer as module  # noqa: E402
from studio import project_env, tools  # noqa: E402
from studio.installer import InstallError, Installer, Step, install, problem  # noqa: E402
from studio.jobs.checks import job_problems  # noqa: E402
from studio.jobs.job import Job, TaskEntry  # noqa: E402
from studio.paths import engines_dir  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

ENGINES = TEMP / "home" / "engines"


def python(code: str, title: str = "A step") -> Step:
    return Step(title, (sys.executable, "-c", code))


def made(*steps: Step, name: str = "fake") -> Installer:
    return Installer(name=name, label="Fake", contents=("One <thing>", "Another"),
                     licenses=(("A license", "https://example.com/?a=1&b=2"),), steps=steps,
                     download_gb=0.1, disk_gb=0.1, needs="Needs nothing.")


def run(what: Installer, canceled: threading.Event | None = None):
    """(the folder or None, the error, the step numbers, the lines)"""
    steps, lines = [], []
    try:
        folder = install(what, canceled or threading.Event(), lambda i, _s: steps.append(i),
                         lines.append)
        return folder, "", steps, lines
    except InstallError as error:
        return None, str(error), steps, lines


def left() -> list[str]:
    return sorted(p.name for p in ENGINES.iterdir()) if ENGINES.is_dir() else []


def steps_checks() -> None:
    check("engines/ is in the data folder of the test", engines_dir() == ENGINES, str(engines_dir()))
    write = python("import os; open('here.txt', 'w').write(os.getcwd()); print('one'); print('two')")
    folder, error, steps, lines = run(made(write, python("print(open('here.txt').read())")))
    check("install: both steps run in one folder, renamed at the end",
          folder == ENGINES / "fake" and (folder / "here.txt").is_file() and steps == [0, 1]
          and "one" in lines and "two" in lines and left() == ["fake"], f"{error} {steps} {left()}")
    (ENGINES / "fake" / "mine.txt").write_text("x")
    folder, error, steps, _ = run(made(write))
    check("install: a folder that is there is not touched", folder is None and "fake" in error
          and not steps and (ENGINES / "fake" / "mine.txt").is_file(), error)
    shutil.rmtree(ENGINES / "fake")

    folder, error, steps, _ = run(made(write, python("import sys; print('no network'); sys.exit(3)"),
                                       write))
    check("install: a failed step stops it, says why and leaves nothing",
          folder is None and "no network" in error and "3" in error and steps == [0, 1]
          and not left(), f"{error} {steps} {left()}")
    folder, error, _, _ = run(made(Step("x", ("no-such-program-here",))))
    check("install: a program that is not there", folder is None and error != "" and not left(), error)

    canceled = threading.Event()
    threading.Timer(1.0, canceled.set).start()
    started = time.monotonic()
    folder, error, _, _ = run(made(write, python("import time; time.sleep(60)")), canceled)
    check("install: a cancel stops the step and leaves nothing",
          folder is None and not error and time.monotonic() - started < 15 and not left(),
          f"{error} {time.monotonic() - started:.1f} {left()}")

    (ENGINES / ".fake-installing").mkdir(parents=True)
    (ENGINES / ".fake-installing" / "old.txt").write_text("x")
    folder, error, _, _ = run(made(write))
    check("install: what a killed run left is removed first",
          folder is not None and not (folder / "old.txt").exists() and left() == ["fake"], error)
    shutil.rmtree(ENGINES / "fake")

    huge = replace(made(write), disk_gb=10 ** 9)
    check("install: too little free space is said before", "GB" in problem(huge) and not run(huge)[2])
    find, module.find_uv = module.find_uv, lambda: None
    check("install: no uv is said before", "uv" in problem(made(write)))
    module.find_uv = find


def environment_checks() -> None:
    """Nothing goes into the app's own environment."""
    os.environ["VIRTUAL_ENV"] = str(ROOT / ".venv")
    os.environ["CHECK_FROM_ENV_FILE"] = "x"
    project_env.REPLACED["CHECK_FROM_ENV_FILE"] = None
    names = "'VIRTUAL_ENV', 'PYTHONPATH', 'CHECK_FROM_ENV_FILE'"
    _, error, _, lines = run(made(python(f"import os; print([n for n in ({names}) if n in os.environ])")))
    check("install: the commands do not get the app's environment or .env", "[]" in lines,
          f"{error} {lines}")
    shutil.rmtree(ENGINES / "fake", ignore_errors=True)

    uv = module.find_uv()
    if uv is None:
        print("--  uv is not found: its checks are left out")
        return
    folder, error, _, lines = run(made(
        Step("venv", ("{uv}", "venv", "--offline", "--no-project", "--relocatable", "--python",
                      sys.base_prefix, ".venv")),
        Step("list", ("{uv}", "pip", "list", "--offline", "--python", "{python}")),
        Step("python", ("{python}", "-c", "import sys; print('prefix', sys.prefix)"))))
    text = "\n".join(lines)
    check("install: uv makes the environment in the new folder",
          folder is not None and (folder / module.VENV_PYTHON).is_file()
          and ".fake-installing" in text.split("prefix")[-1] and "pyside6" not in text.lower(),
          f"{error} {text[-600:]}")
    if folder is not None:
        lines = run(made(Step("python", (str(folder / module.VENV_PYTHON), "-c",
                                         "import sys; print(sys.prefix)")), name="second"))[3]
        check("install: ... which works after the rename", str(folder / ".venv") in lines, str(lines))
    for name in ("fake", "second"):
        shutil.rmtree(ENGINES / name, ignore_errors=True)


def found_checks() -> None:
    folder_tool, program = tools.Tool("some-engine", folder=True), tools.Tool("some-engine")
    check("tools: an engine that is nowhere", tools.found("some-engine", folder_tool)[1] == tools.UNSET)
    (ENGINES / "some-engine").mkdir(parents=True)
    check("tools: engines/<name> is found without a path", tools.found("some-engine", folder_tool)
          == (str(ENGINES / "some-engine"), tools.ENGINES, ""))
    check("tools: ... for a folder only", tools.found("some-engine", program)[0] is None)
    other = TEMP / "elsewhere"
    other.mkdir()
    check("tools: a path that is set goes first",
          tools.found("some-engine", folder_tool, {"some-engine": str(other)})[:2]
          == (str(other), tools.SET))
    shutil.rmtree(ENGINES / "some-engine")

    REGISTRY.load(task_directories())
    rtx = REGISTRY.get("rtxvsr")
    tool = next(t for t in rtx.tools() if t.name == "rtxvsr")
    check("rtxvsr: its tool can be installed, under the tool's name",
          tool.installer is not None and tool.installer.name == tool.name)
    words = [word for step in tool.installer.steps for word in step.args]
    uv_pip = [step.args for step in tool.installer.steps if step.args[:2] == ("{uv}", "pip")]
    check("rtxvsr: every uv pip names the new environment and exact versions",
          len(uv_pip) == 2 and all("--python" in args and args[args.index("--python") + 1] == "{python}"
                                   for args in uv_pip)
          and {w.split("==")[0] for w in words if "==" in w} == {"torch", "nvidia-vfx", "numpy"},
          str(uv_pip))
    job = Job(inputs=[str(TEMP / "in.mkv")], tasks=[TaskEntry("rtxvsr", rtx.default_values())])
    messages = " ".join(job_problems(job))
    check("rtxvsr: a job says that it can be installed", "install it" in messages, messages)


def wait(app, until, seconds: float = 20.0) -> bool:
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    return until()


def window_checks() -> None:
    from PySide6.QtWidgets import QLabel

    from studio.shell import tool_table
    from studio.shell.install_dialog import InstallDialog

    app = QApplication.instance() or QApplication([])
    good = made(python("print('hello')", "First"), python("import time; time.sleep(0.5)", "Second"))
    dialog = InstallDialog(None, good)
    dialog.show()
    shown = " ".join(label.text() for label in dialog.findChildren(QLabel))
    check("dialog: what is downloaded and the licenses are shown", "One &lt;thing&gt;" in shown
          and 'href="https://example.com/?a=1&amp;b=2"' in shown and "Needs nothing." in shown, shown)
    dialog.start_button.click()
    check("dialog: nothing starts before the licenses are accepted",
          not dialog.start_button.isEnabled() and not dialog.running and not left())
    dialog.agree.setChecked(True)
    dialog.start_button.click()
    check("dialog: it runs once they are", dialog.running and not dialog.start_button.isEnabled())
    done = wait(app, lambda: not dialog.running)
    check("dialog: installed", done and dialog.installed == ENGINES / "fake"
          and "hello" in dialog.log.toPlainText() and dialog.isVisible(), dialog.state.text())
    dialog.reject()
    check("dialog: Close closes it", not dialog.isVisible())
    again = InstallDialog(None, good)
    again.agree.setChecked(True)
    check("dialog: not over a folder that is there", not again.start_button.isEnabled()
          and "fake" in again.state.text(), again.state.text())
    shutil.rmtree(ENGINES / "fake")

    dialog = InstallDialog(None, made(python("import sys; print('broken'); sys.exit(1)")))
    dialog.show()
    dialog.agree.setChecked(True)
    dialog.start_button.click()
    wait(app, lambda: not dialog.running)
    check("dialog: a failure stays open, says why and can be tried again", dialog.isVisible()
          and dialog.installed is None and "broken" in dialog.state.text()
          and dialog.start_button.isEnabled(), dialog.state.text())
    dialog.reject()

    dialog = InstallDialog(None, made(python("import time; time.sleep(60)")))
    dialog.show()
    dialog.agree.setChecked(True)
    dialog.start_button.click()
    wait(app, lambda: bool(dialog.step_text))
    dialog.close()
    check("dialog: closing it while it runs cancels first", dialog.running and dialog.isVisible())
    done = wait(app, lambda: not dialog.running)
    check("dialog: ... and closes when that is done", done and not dialog.isVisible()
          and dialog.installed is None and not left(), str(left()))

    # The table: the button is there while the tool is not found.
    table = tool_table.ToolTable()
    table.show()
    button = table.install_buttons["rtxvsr"]
    check("table: Install... only for what can be installed", list(table.install_buttons) == ["rtxvsr"])
    check("table: ... shown while it is not found", button.isVisibleTo(table))
    table.edits["rtxvsr"].setText(str(TEMP / "elsewhere"))
    check("table: ... not when a folder is set", not button.isVisibleTo(table))
    table.edits["rtxvsr"].setText(str(TEMP / "gone"))
    check("table: ... shown when that is not there", button.isVisibleTo(table))

    class Installs:
        installed = ENGINES / "rtxvsr"

        def __init__(self, *_args): pass

        def exec(self): (ENGINES / "rtxvsr").mkdir(parents=True)

        def deleteLater(self): pass

    real, tool_table.InstallDialog = tool_table.InstallDialog, Installs
    button.click()
    tool_table.InstallDialog = real
    check("table: after it the tool is found without a path", table.values()["rtxvsr"] == ""
          and table.edits["rtxvsr"].placeholderText() == str(ENGINES / "rtxvsr")
          and not button.isVisibleTo(table), table.edits["rtxvsr"].placeholderText())


steps_checks()
environment_checks()
found_checks()
window_checks()
sys.exit(finish(TEMP))
