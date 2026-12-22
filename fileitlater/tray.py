"""Tray icon shown while the background service runs."""
import fcntl
import os
import subprocess
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import service
from .store import Store, data_dir
from .style import STYLE, app_icon, prepare_app


def open_app() -> None:
    subprocess.Popen(service.command("gui"), start_new_session=True)


def run() -> int:
    data_dir().mkdir(parents=True, exist_ok=True)
    lock = open(data_dir() / "tray.lock", "a+")  # "w" would wipe the running tray's id
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0  # one tray icon is enough
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()
    prepare_app()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(STYLE)
    icon = QSystemTrayIcon(app_icon())
    icon.setToolTip("Running in the background")
    menu = QMenu()
    menu.addAction("Open", open_app)
    store = Store()
    pause = menu.addAction("Pause all rules")
    pause.setCheckable(True)
    pause.setChecked(store.paused())
    pause.triggered.connect(store.set_paused)
    menu.addAction("Turn off background service", lambda: (service.turn_off(), app.quit()))
    menu.addAction("Hide this icon", app.quit)
    icon.setContextMenu(menu)
    icon.activated.connect(lambda why: why == QSystemTrayIcon.Trigger and open_app())
    icon.show()
    misses = [0]

    def check():
        pause.setChecked(store.paused())
        misses[0] = 0 if service.is_running() else misses[0] + 1
        if misses[0] >= 2:  # the service is off, so the icon goes too
            app.quit()

    timer = QTimer()
    timer.timeout.connect(check)
    timer.start(1000)
    return app.exec()
