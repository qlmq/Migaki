"""Start the app:  python -m studio   (from the repository root, in the venv).

Also runs under pythonw.exe (no console; make-shortcut.bat creates a shortcut
that starts it that way): uncaught errors are then appended to
data/error.log and shown in a message box.
"""

import os
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

from studio import project_env


def _activate_venv() -> None:
    """What activating the venv does, for a start from a shortcut to its
    pythonw.exe: VIRTUAL_ENV and its Scripts folder first in PATH (tasks and
    the DLLs they load inherit them)."""
    if sys.prefix == sys.base_prefix:
        return
    os.environ.setdefault("VIRTUAL_ENV", sys.prefix)
    scripts = str(Path(sys.executable).resolve().parent)
    paths = os.environ.get("PATH", "").split(os.pathsep)
    if not any(os.path.normcase(p) == os.path.normcase(scripts) for p in paths):
        os.environ["PATH"] = os.pathsep.join([scripts] + paths)


_activate_venv()
# Before anything reads the app's variables (STUDIO_HOME and the others).
project_env.load()

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from studio.branding import APP_NAME, APP_USER_MODEL_ID  # noqa: E402
from studio.paths import data_dir  # noqa: E402
from studio.shell import i18n  # noqa: E402
from studio.shell.i18n import tr  # noqa: E402

ICON = Path(__file__).resolve().parent / "assets" / "icon.ico"


def _error_log() -> Path:
    return data_dir() / "error.log"


def _install_error_handler() -> None:
    if sys.stdout is None:  # pythonw: printing would raise
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    def write(kind, value, tb) -> Path:
        text = "".join(traceback.format_exception(kind, value, tb))
        log = _error_log()
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a", encoding="utf-8") as file:
                file.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S}\n{text}\n")
        except OSError:
            pass
        sys.__stderr__ and sys.__stderr__.write(text)
        return log

    def handle(kind, value, tb):
        log = write(kind, value, tb)
        if QApplication.instance() is not None:
            QMessageBox.critical(None, tr("{app} error").format(app=APP_NAME),
                                 tr("An unexpected error occurred.") + "\n"
                                 + tr("Logged to: {path}").format(path=log) + f"\n\n{value}")

    def handle_thread(args):
        # Another thread (the queue's): logged only, a dialog belongs to the GUI thread.
        if args.exc_type is not SystemExit:
            write(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = handle
    threading.excepthook = handle_thread


def main() -> int:
    _install_error_handler()
    if sys.platform == "win32":
        # Own taskbar entry and icon instead of python(w).exe's.
        import ctypes

        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    from studio.shell import single_instance

    instance = None
    if not single_instance.disabled():
        instance = single_instance.SingleInstance(data_dir())
        if not instance.acquire():
            return 0  # the running app comes to the front instead
    app.setStyle("Fusion")
    from PySide6.QtGui import QIcon

    app.setWindowIcon(QIcon(str(ICON)))
    from studio.shell import theme

    theme.apply(theme.load())
    problem = i18n.load(i18n.saved_language())
    from studio.taskkit.registry import load_all

    load_all()  # after the language: task types get their translations
    from studio.main_window import MainWindow

    window = MainWindow()
    if problem:
        window.log_event("error", f"Cannot read the translation: {problem}")
    window.show()
    if instance is not None:
        instance.listen(window.bring_to_front)
    try:
        return app.exec()
    finally:
        if instance is not None:
            instance.release()


if __name__ == "__main__":
    sys.exit(main())
