"""Telling the user that the queue has finished while they do something else: a Windows
notification from an icon in the notification area, and the window's button on the taskbar
flashes. The icon is there only until the window is in front again; a click on the
notification or the icon brings it there.

A notification says how many jobs were done, not their files' names (it may be seen by
others: on the lock screen, while the screen is shared).
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QWidget

from studio import paths

KEY = "notify"          # in window.ini, set in Preferences


def wanted() -> bool:
    return paths.window_settings().value(KEY, "true") != "false"


def save_wanted(on: bool) -> None:
    paths.window_settings().setValue(KEY, "true" if on else "false")


class Notifier(QObject):
    clicked = Signal()

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.window = window
        self._icon: QSystemTrayIcon | None = None

    @staticmethod
    def in_front() -> bool:
        """The user is in the app (any of its windows)."""
        return QApplication.applicationState() == Qt.ApplicationState.ApplicationActive

    def tell(self, title: str, text: str, warning: bool = False) -> None:
        QApplication.alert(self.window)
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self._icon is None:
            self._icon = QSystemTrayIcon(self.window.windowIcon(), self)
            self._icon.messageClicked.connect(self.clicked)
            self._icon.activated.connect(lambda _reason: self.clicked.emit())
        self._icon.setToolTip(f"{title}\n{text}")
        self._icon.show()
        if warning:
            self._icon.showMessage(title, text, QSystemTrayIcon.MessageIcon.Warning)
        else:
            self._icon.showMessage(title, text, self.window.windowIcon())

    def clear(self) -> None:
        if self._icon is not None:
            self._icon.hide()
