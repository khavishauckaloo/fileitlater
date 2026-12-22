"""App menu entry, desktop shortcut and icon, and removing everything again. No root needed."""
import os
import shutil
import subprocess
from pathlib import Path

from . import service, vault
from .store import Store, data_dir

HERE = Path(__file__).parent
ENTRY = """[Desktop Entry]
Type=Application
Version=1.0
Name=FileItLater
GenericName=File organiser
Comment=You said later. It's now.
Exec="{exe}" gui
Icon={icon}
Terminal=false
Categories=Utility;
Keywords=files;organise;organize;downloads;rules;
StartupNotify=true
StartupWMClass=fileitlater
"""


def _home(*parts: str) -> Path:
    return Path.home().joinpath(*parts)


def share() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or _home(".local", "share"))


def paths() -> dict[str, Path]:
    return {"command": _home(".local", "bin", "fileitlater"),
            "menu": share() / "applications" / "fileitlater.desktop",
            "icon": share() / "icons" / "hicolor" / "scalable" / "apps" / "fileitlater.svg"}


def desktop_folder() -> Path | None:
    try:
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5)
        folder = Path(out.stdout.strip() or _home("Desktop"))
    except (OSError, subprocess.TimeoutExpired):
        folder = _home("Desktop")
    return folder if folder.is_dir() and folder != Path.home() else None


def _quiet(*command: str) -> None:
    if shutil.which(command[0]):
        print("   $", " ".join(command))
        subprocess.run(command, check=False, timeout=60)


DBUS = """[D-BUS Service]
Name=io.github.khavishauckaloo.FileItLater
Exec={command} dbus
"""


def extras() -> dict[str, tuple[Path, str]]:
    """Man page, Tab completion and D-Bus activation: (where, text)."""
    bundled = HERE / "share"
    return {"man page  ": (share() / "man" / "man1" / "fileitlater.1", (bundled / "fileitlater.1").read_text()),
            "completion": (share() / "bash-completion" / "completions" / "fileitlater",
                           (bundled / "completion.bash").read_text()),
            "D-Bus     ": (share() / "dbus-1" / "services" / "io.github.khavishauckaloo.FileItLater.service",
                           DBUS.format(command=service.launcher()))}


def packaged() -> bool:
    """Installed from the .deb package, which apt removes."""
    return bool(os.environ.get("FILEITLATER_BIN"))


def integrate() -> int:
    where = paths()
    for title, (path, text) in extras().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print(f"   {title} ", path)
    _quiet("busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
           "ReloadConfig")
    where["icon"].parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HERE / "icon.svg", where["icon"])
    print("   icon      ", where["icon"])
    # a full icon path works even when the desktop's icon cache is out of date
    entry = ENTRY.format(exe=where["command"], icon=where["icon"])
    where["menu"].parent.mkdir(parents=True, exist_ok=True)
    where["menu"].write_text(entry)
    where["menu"].chmod(0o755)
    print("   app menu  ", where["menu"])
    folder = desktop_folder()
    if folder:
        shortcut = folder / "fileitlater.desktop"
        shortcut.write_text(entry)
        shortcut.chmod(0o755)
        _quiet("gio", "set", str(shortcut), "metadata::trusted", "true")
        print("   desktop   ", shortcut)
    else:
        print("   desktop    skipped: no Desktop folder found")
    _quiet("desktop-file-validate", str(where["menu"]))
    _quiet("update-desktop-database", str(where["menu"].parent))
    _quiet("kbuildsycoca6" if shutil.which("kbuildsycoca6") else "kbuildsycoca5")
    return 0


def _inside(folder: Path) -> list[Path]:
    """Everything in a folder, deepest first. Links are listed, never followed."""
    found = []
    for base, folders, files in os.walk(folder, topdown=False):
        found += [Path(base, name) for name in files + folders]
    return found + [folder]


def uninstall(purge: bool = False, report=lambda line, done, total: None) -> None:
    """Remove the app. Rules and activity stay unless purge is set. Your own files are never touched.
    report(line, done, total) is called for every step, so progress can be shown."""
    report("Stopping the background service and tray icon...", 0, 1)
    problem = service.turn_off() if shutil.which("systemctl") else ""
    note = f"Background service: {problem.splitlines()[0]}" if problem else "Background service stopped."
    where = paths()
    venv = data_dir() / "venv"
    targets = [service._config("systemd", "user", service.NAME), where["menu"], where["icon"],
               *(path for path, _ in extras().values())]
    folder = desktop_folder()
    if folder:
        targets.append(folder / "fileitlater.desktop")
    command = where["command"]
    if command.is_symlink() and Path(os.readlink(command)).is_relative_to(venv):
        targets.append(command)  # only the link our installer made
    targets = [p for p in targets if p.is_symlink() or p.is_file()]
    remove = data_dir() if purge else venv
    if purge and (data_dir() / "fileitlater.db").exists():
        for rule in Store().rules():
            vault.forget(rule["id"])  # passwords go with the rules
    if remove.is_dir():
        targets += _inside(remove)
    total = len(targets)
    report(note, 0, total)
    for done, path in enumerate(targets, 1):
        try:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
            line = f"removed {path}"
        except FileNotFoundError:
            line = f"already gone {path}"
        except OSError as e:
            line = f"could NOT remove {path}: {e.strerror}"
        report(line, done, total)
    if packaged():
        report("To remove the program itself, run: sudo apt remove fileitlater", total, total)
    if not purge:
        report(f"Kept your rules and activity in {data_dir()}", total, total)
