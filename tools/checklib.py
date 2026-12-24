"""What the checks (tools/check_*.py) share: a scratch setup, the OK / NG lines and
their count, and the tools they need.

Import it before the app: ``scratch`` sets the environment the app reads when it
is imported.

    from checklib import ROOT, check, finish, scratch
    TEMP = scratch("studio-check-x-")
    ...
    sys.exit(finish(TEMP))
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAILURES: list[str] = []          # the names of the checks that failed

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def scratch(prefix: str, task_path: list[Path | str] | None = None) -> Path:
    """A new temporary folder for the run, and the app pointed into it: the data folder
    (STUDIO_HOME = <it>/home) and the default working root (TEMP / TMP = <it>/tmp), so the
    user's settings and work folders are not touched. ``task_path``: STUDIO_TASK_PATH, a
    relative folder inside the scratch one (none: only the app's own tasks). Qt draws
    offscreen unless told otherwise."""
    temp = Path(tempfile.mkdtemp(prefix=prefix))
    os.environ["STUDIO_HOME"] = str(temp / "home")
    os.environ["TMP"] = os.environ["TEMP"] = str(temp / "tmp")
    (temp / "tmp").mkdir()
    tempfile.tempdir = None              # tempfile reads TEMP again
    if task_path:
        os.environ["STUDIO_TASK_PATH"] = os.pathsep.join(str(temp / p) for p in task_path)
    else:
        os.environ.pop("STUDIO_TASK_PATH", None)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return temp


def check(name: str, ok: bool, detail: str = "") -> None:
    """One line: OK or NG and the name, with the detail when it failed."""
    print(("OK  " if ok else "NG  ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def finish(temp: Path | None = None) -> int:
    """The last line and the exit code (1 if any failed); deletes ``temp``."""
    if temp is not None:
        shutil.rmtree(temp, ignore_errors=True)
    print(f"{len(FAILURES)} failed" if FAILURES else "all OK")
    return 1 if FAILURES else 0


def output_as(job, name: str = "", folder="", path=""):
    """``job`` with its output's file name (and folder) set, as on the Output page;
    ``path``: in full, a file there is replaced."""
    from studio.jobs.checks import last_writer
    from studio.jobs.saving import FOLDER, REPLACE, edited, saving_of

    if path:
        name, folder = Path(path).stem, Path(path).parent
    changes = {"name": name} if name else {}
    if folder:
        changes.update(place=FOLDER, folder=str(folder))
    if path:
        changes["existing"] = REPLACE
    writer = last_writer(job)
    if writer is not None:
        task = job.tasks[writer[0]]
        task.saving = edited(saving_of(task), True, **changes).to_dict()
    return job


def run_hidden(args: list[str]) -> str:
    """A console tool's output, started as the app does (``taskkit.process.hidden_console``):
    ffprobe takes 2.5 s to start otherwise when the check itself has no console."""
    from studio.taskkit.process import hidden_console

    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, **hidden_console()).stdout


def need_tools(*names: str) -> dict[str, str]:
    """The programs (ffmpeg, ffprobe) the check runs, from PATH; exits with an NG line when
    one is missing (a check that cannot run fails rather than passing quietly)."""
    found = {name: shutil.which(name) for name in names}
    missing = [name for name, path in found.items() if not path]
    if missing:
        print(f"NG  not in PATH: {', '.join(missing)} (the check needs them)")
        sys.exit(1)
    return found
