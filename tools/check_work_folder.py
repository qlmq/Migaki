"""Check the working files' folder set in Preferences (no GPU, offscreen).

Uses a scratch data folder (STUDIO_HOME) and scratch TEMP, so the real settings
and queue are not touched. Usage: python tools/check_work_folder.py <scratch>
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

SCRATCH = Path(sys.argv[1]).resolve()
shutil.rmtree(SCRATCH, ignore_errors=True)
(SCRATCH / "home").mkdir(parents=True)
(SCRATCH / "temp").mkdir()
os.environ.update(STUDIO_HOME=str(SCRATCH / "home"), STUDIO_MULTI_INSTANCE="1",
                  QT_QPA_PLATFORM="offscreen", TMP=str(SCRATCH / "temp"),
                  TEMP=str(SCRATCH / "temp"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from checklib import check, finish  # noqa: E402

import tempfile  # noqa: E402

tempfile.tempdir = None
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from studio import paths  # noqa: E402
from studio.jobs.job import Job  # noqa: E402
from studio.jobs.plan import work_dir  # noqa: E402
from studio.shell import preferences  # noqa: E402





class FakeRunner:
    active = False


app = QApplication([])
messages: list[tuple[str, str]] = []
QMessageBox.warning = staticmethod(lambda _p, _t, text, *a, **k: messages.append(("warning", text)))
QMessageBox.information = staticmethod(lambda _p, _t, text, *a, **k: messages.append(("info", text)))

from PySide6.QtWidgets import QWidget  # noqa: E402

window = QWidget()
window.runner = FakeRunner()
job = Job(inputs=[str(SCRATCH / "in.mp4")])
job_id = job.id

system = SCRATCH / "temp" / "studio"
check("nothing set: the system's temporary folder", paths.default_work_root() == system)
check("nothing set: no window.ini written by reading", not paths.window_settings_file().exists())

# An old job folder in the system's place, to be reported on the change.
old_job = system / job_id
old_job.mkdir(parents=True)
(old_job / "mid.mkv").write_bytes(b"x" * 1000)


def dialog_with(text: str) -> tuple[preferences.PreferencesDialog, bool]:
    dialog = preferences.PreferencesDialog(window)
    dialog.work_folder.setText(text)
    messages.clear()
    text = dialog._checked_work_folder()
    if text is not None:
        dialog._save_work_folder(text)
    return dialog, text is not None


chosen = SCRATCH / "work here"
dialog, ok = dialog_with(str(chosen))
check("a new folder is accepted and created", ok and chosen.is_dir())
check("it is saved in window.ini", paths.saved_work_folder() == str(chosen))
check("jobs use it", paths.default_work_root() == chosen)
check("a job's folder is <folder>\\<job id>", work_dir(job) == chosen / job.id)
check("the folders left in the old place are reported",
      len(messages) == 1 and messages[0][0] == "info" and str(system) in messages[0][1]
      and "1" in messages[0][1])
check("no write-test file is left", not any(chosen.iterdir()))

dialog, ok = dialog_with("relative\\folder")
check("a relative path is refused", not ok and messages and messages[0][0] == "warning")
check("the saved folder stays", paths.saved_work_folder() == str(chosen))

blocker = SCRATCH / "a file"
blocker.write_bytes(b"")
dialog, ok = dialog_with(str(blocker / "inside"))
check("a folder that cannot be made is refused", not ok and messages and messages[0][0] == "warning")

dialog, ok = dialog_with(str(chosen))
check("unchanged: nothing asked", ok and not messages)

dialog, ok = dialog_with("")
check("empty: back to the system's folder", ok and paths.default_work_root() == system
      and paths.saved_work_folder() == "")
check("nothing left in the chosen folder: no report", not messages)

# OK when a task's settings refuse to close: the folder is not saved either.
class Refusing:
    def can_close(self):
        return True

    def apply(self):
        return False

    def closed(self):
        pass


dialog = preferences.PreferencesDialog(window)
dialog.work_folder.setText(str(SCRATCH / "not yet"))
dialog.task_settings["refusing"] = Refusing()
messages.clear()
dialog.accept()
check("a task's settings refuse: the folder is not saved", paths.saved_work_folder() == ""
      and dialog.result() != dialog.DialogCode.Accepted)
del dialog.task_settings["refusing"]
dialog.reject()

window.runner.active = True
dialog = preferences.PreferencesDialog(window)
check("while a job runs the field cannot be changed", not dialog.work_folder.isEnabled())
window.runner.active = False

sys.exit(finish())
