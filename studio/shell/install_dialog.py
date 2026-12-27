"""The dialog that installs a tool (Preferences > Tools > Install..., studio/installer.py).

It first shows what is downloaded, from where, how much, into which folder and under which
licenses; Install works only once the user has ticked that they accept them. Then the steps run
on a thread: the step, the time and the commands' output are shown. Cancel (and closing the
window) stops the running command and removes what was made; the dialog closes when that is
done. ``installed`` is the new folder, or None.
"""

from __future__ import annotations

import html
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QProgressBar, QVBoxLayout,
    QWidget,
)

from studio.branding import APP_NAME
from studio.installer import InstallError, Installer, install, problem
from studio.shell import theme
from studio.shell.i18n import tr
from studio.widgets import WrappedText

LOG_LINES = 2000
WIDTH = 620


class _Signals(QObject):
    """From the thread to the dialog."""

    step = Signal(int)
    line = Signal(str)
    ended = Signal(object, str)      # the folder or None, why it failed


class InstallDialog(QDialog):
    def __init__(self, parent: QWidget | None, installer: Installer, translate=tr):
        """``translate``: the tr of the installer's texts (the task's)."""
        super().__init__(parent)
        self.installer = installer
        self.translate = translate
        self.installed = None
        self.canceled = threading.Event()
        self.thread_: threading.Thread | None = None
        self.started = 0.0
        self.setWindowTitle(tr("Install {name}").format(name=translate(installer.label)))
        self.signals = _Signals(self)
        self.signals.step.connect(self._step)
        self.signals.line.connect(self._line)
        self.signals.ended.connect(self._ended)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(self._label(tr(
            "These are downloaded from their makers' servers to this PC. {app} does not contain "
            "them.").format(app=APP_NAME)))
        layout.addWidget(self._label(self._list(
            html.escape(translate(text)) for text in installer.contents)))
        layout.addWidget(self._label(tr(
            "Download: about {download:g} GB. On the disk: about {disk:g} GB.").format(
                download=installer.download_gb, disk=installer.disk_gb)))
        if installer.needs:
            layout.addWidget(self._label(translate(installer.needs)))
        folder = WrappedText(self)
        folder.setText(tr("Folder: {folder}").format(folder=installer.folder))
        layout.addWidget(folder)
        layout.addWidget(self._label(tr("Their licenses (opened in the browser):")))
        layout.addWidget(self._label(self._list(
            f'<a href="{html.escape(address)}">{html.escape(name)}</a>'
            for name, address in installer.licenses)))
        self.agree = QCheckBox(tr("I have read these licenses and accept them"), self)
        layout.addWidget(self.agree)

        self.state = QLabel(self)
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 0)             # how much is left is not known
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        self.log = QPlainTextEdit(self)
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(LOG_LINES)
        self.log.setMinimumHeight(160)
        layout.addWidget(self.log, 1)
        layout.addStretch(0)                # while the log is hidden
        self.bar.hide()
        self.log.hide()

        buttons = QDialogButtonBox(self)
        self.start_button = buttons.addButton(tr("Install"), QDialogButtonBox.ButtonRole.ActionRole)
        self.close_button = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.start_button.clicked.connect(self._start)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.agree.toggled.connect(self._show_ready)
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self._show_time)
        self.step_text = ""
        self._show_ready()
        self.resize(WIDTH, layout.totalHeightForWidth(WIDTH))

    def _label(self, text: str) -> QLabel:
        label = QLabel(text, self)
        label.setWordWrap(True)
        label.setOpenExternalLinks(True)
        return label

    @staticmethod
    def _list(lines) -> str:
        return "<ul style='margin: 0 0 0 -22px'>" + "".join(f"<li>{line}</li>" for line in lines) + "</ul>"

    @property
    def running(self) -> bool:
        return self.thread_ is not None

    def _show_ready(self) -> None:
        reason = problem(self.installer)
        self.start_button.setEnabled(self.agree.isChecked() and not reason)
        self._say(reason, "error")

    def _say(self, text: str, role: str = "") -> None:
        self.state.setVisible(bool(text))
        self.state.setTextFormat(Qt.TextFormat.PlainText)
        self.state.setText(text)
        theme.themed(self.state, f"color: @{role};" if role else "")

    # -- running --------------------------------------------------------------------
    def _start(self) -> None:
        if self.running or not self.agree.isChecked():
            return
        self.canceled.clear()
        self.log.clear()
        self.agree.setEnabled(False)
        self.start_button.setEnabled(False)
        self.bar.show()
        self.log.show()
        self.resize(self.width(), max(
            self.height(), self.layout().totalHeightForWidth(self.width())))
        self.started = time.monotonic()
        self.step_text = ""
        self.clock.start()
        self.thread_ = threading.Thread(target=self._work, daemon=True)
        self.thread_.start()

    def _work(self) -> None:
        folder, error = None, ""
        try:
            folder = install(self.installer, self.canceled,
                             lambda index, _step: self.signals.step.emit(index),
                             self.signals.line.emit)
        except InstallError as reason:
            error = str(reason)
        except Exception as reason:            # noqa: BLE001 - the dialog must not wait forever
            error = f"{type(reason).__name__}: {reason}"
        self.signals.ended.emit(folder, error)

    def _step(self, index: int) -> None:
        self.step_text = tr("Step {number} of {count}: {step}").format(
            number=index + 1, count=len(self.installer.steps),
            step=self.translate(self.installer.steps[index].title))
        self._show_time()

    def _show_time(self) -> None:
        if self.canceled.is_set():
            self._say(tr("Canceling..."))
        elif self.step_text:
            seconds = int(time.monotonic() - self.started)
            self._say(f"{self.step_text}  ({seconds // 60}:{seconds % 60:02d})")

    def _line(self, line: str) -> None:
        self.log.appendPlainText(line)

    def _ended(self, folder, error: str) -> None:
        self.thread_.join()
        self.thread_ = None
        self.clock.stop()
        self.bar.hide()
        self.installed = folder
        if folder is None and not error:       # canceled
            super().reject()
            return
        self.close_button.setEnabled(True)
        if folder is None:
            self.agree.setEnabled(True)
            self._show_ready()
            self._say(tr("It could not be installed: {error}").format(error=error), "error")
            return
        self.agree.hide()
        self.start_button.hide()
        self.close_button.setText(tr("Close"))
        self._say(tr("Installed. It is used without setting its path."), "success")

    def reject(self) -> None:
        """Cancel, Esc and the window's X: a running installation is stopped first."""
        if self.running:
            self.canceled.set()
            self.close_button.setEnabled(False)
            self._show_time()
            return
        if self.installed is not None:
            self.accept()
        else:
            super().reject()
