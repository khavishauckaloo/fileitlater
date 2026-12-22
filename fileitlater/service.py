"""The background service (systemd user unit) and the tray icon that starts at login."""
import fcntl
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from .store import data_dir

NAME = "fileitlater.service"
UNIT = """[Unit]
Description=FileItLater background service

[Service]
ExecStart={command} engine
Restart=on-failure
Nice=10
IOSchedulingClass=idle
{limits}
[Install]
WantedBy=default.target
"""
AUTOSTART = """[Desktop Entry]
Type=Application
Name=FileItLater tray
Exec={command} tray
Icon=fileitlater
NoDisplay=true
"""


# Limits that work for a user service without extra kernel features.
LIMITS = """NoNewPrivileges=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
LockPersonality=yes
SystemCallArchitectures=native
MemoryMax=1G
TasksMax=128
CPUQuota=50%
"""


def launcher() -> str:
    """How to start this copy of the app, quoted for unit and desktop files."""
    packaged = os.environ.get("FILEITLATER_BIN")
    return f'"{packaged}"' if packaged else f'"{sys.executable}" -m fileitlater'


def command(*args: str) -> list[str]:
    """The same, as a program and its arguments, for starting another part of the app."""
    packaged = os.environ.get("FILEITLATER_BIN")
    return [*([packaged] if packaged else [sys.executable, "-m", "fileitlater"]), *args]


def unit_text(limits: bool = True) -> str:
    return UNIT.format(command=launcher(), limits=LIMITS if limits else "")


def _config(*parts: str) -> Path:
    return Path("~/.config", *parts).expanduser()


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=20)


def is_running() -> bool:
    try:
        return _systemctl("is-active", NAME).stdout.strip() == "active"
    except (OSError, subprocess.TimeoutExpired):
        return False


def start_tray() -> None:
    subprocess.Popen(command("tray"), start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop_tray() -> None:
    """Close the tray icon at once. Its lock file holds its process id while it runs."""
    try:
        with open(data_dir() / "tray.lock") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return  # nobody holds the lock: no tray is running
            except BlockingIOError:
                pid = int(f.read().strip() or 0)
        if pid > 1 and pid != os.getpid():
            os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass


def turn_on() -> str:
    """Returns an empty string on success, otherwise what went wrong."""
    if not shutil.which("systemctl"):
        return "systemd was not found on this computer."
    unit = _config("systemd", "user", NAME)
    autostart = _config("autostart", "fileitlater-tray.desktop")
    for path, text in ((unit, unit_text()), (autostart, AUTOSTART.format(command=launcher()))):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    try:
        for limits in (True, False):
            unit.write_text(unit_text(limits))
            for args in (("daemon-reload",), ("enable", NAME), ("restart", NAME)):
                result = _systemctl(*args)
                if result.returncode:
                    break
            time.sleep(1)
            if not result.returncode and is_running():
                start_tray()
                return ""
            # an older system may refuse a limit: try once more without them
    except (OSError, subprocess.TimeoutExpired) as e:
        return str(e)
    autostart.unlink(missing_ok=True)
    return result.stderr.strip() or "The service did not stay running. See: journalctl --user -u fileitlater"


def turn_off() -> str:
    stop_tray()
    _config("autostart", "fileitlater-tray.desktop").unlink(missing_ok=True)
    try:
        result = _systemctl("disable", "--now", NAME)
    except (OSError, subprocess.TimeoutExpired) as e:
        return str(e)
    return result.stderr.strip() if result.returncode else ""
