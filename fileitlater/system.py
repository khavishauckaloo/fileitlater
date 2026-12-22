"""Permissions, ownership, locking, commands and content detection."""
import fcntl
import functools
import grp
import os
import pwd
import shlex
import shutil
import stat
import struct
import subprocess
from pathlib import Path

PRESETS = {"Read only (444)": "444", "Private (600)": "600", "Normal (644)": "644",
           "Make runnable (+x)": "+x"}
CONTENT = ("Images", "Videos", "Music", "Documents", "Archives", "Programs and scripts", "Other")
PERMISSIONS = ("runnable", "read only", "private", "writable by others", "locked")


def wanted_mode(value: str, current: int) -> int:
    if value == "+x":
        return current | 0o100 | ((current & 0o044) >> 2)  # whoever may read may also run
    mode = int(value, 8)
    if not 0 <= mode <= 0o7777:
        raise ValueError(f"not a permission: {value}")
    return mode


def mode_of(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def locked(path: Path) -> bool:
    """The immutable flag (chattr +i). False where the filesystem has no such flag."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            raw = fcntl.ioctl(fd, 0x80086601, struct.pack("L", 0))  # FS_IOC_GETFLAGS
        finally:
            os.close(fd)
        return bool(struct.unpack("L", raw)[0] & 0x10)
    except OSError:
        return False


def has_permission(path: Path, what: str) -> bool:
    mode = mode_of(path)
    return {"runnable": lambda: bool(mode & 0o111), "read only": lambda: not mode & 0o222,
            "private": lambda: not mode & 0o077, "writable by others": lambda: bool(mode & 0o002),
            "locked": lambda: locked(path)}[what]()


def my_groups() -> list[str]:
    names = []
    for gid in sorted(set(os.getgroups()) | {os.getgid()}):
        try:
            names.append(grp.getgrgid(gid).gr_name)
        except KeyError:
            pass
    return names


def users() -> list[str]:
    me = pwd.getpwuid(os.getuid()).pw_name
    others = [u.pw_name for u in pwd.getpwall() if 1000 <= u.pw_uid < 60000 and u.pw_name != me]
    return [me, "root", *others]


def as_admin(action: dict, files: list[Path]) -> None:
    """Change owner or lock, through the system's password dialog.
    Only root-owned system programs run as administrator, never our own code."""
    if not shutil.which("pkexec"):
        raise OSError("pkexec is missing, so admin actions are not possible")
    for f in files:
        info = os.lstat(f)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or f.resolve() != f:
            raise OSError(f"refusing to touch {f}: not a plain file")
    if action["type"] == "chown":
        pwd.getpwnam(action["value"])  # the user must exist
        command = [shutil.which("chown", path="/usr/bin:/bin"), "-h", action["value"]]
    else:
        command = [shutil.which("chattr", path="/usr/bin:/bin:/usr/sbin:/sbin"),
                   "+i" if action["value"] == "lock" else "-i"]
    result = subprocess.run(["pkexec", *command, "--", *map(str, files)], capture_output=True, text=True,
                            timeout=120)
    if result.returncode:
        raise OSError(result.stderr.strip() or "not authorised")


def command_args(template: str, path: Path, folder: Path) -> list[str]:
    """Split first, fill in after: a file name is always one argument and never read by a shell."""
    parts = shlex.split(template)
    if not parts:
        raise ValueError("the command is empty")
    fill = {"{file}": str(path), "{name}": path.name, "{folder}": str(folder), "{ext}": path.suffix}
    args = []
    for i, part in enumerate(parts):
        if i and parts[i - 1] in ("-c", "-e") and any(k in part for k in fill):
            raise ValueError('do not put {file} inside -c "..."; pass it as a separate word')
        for key, value in fill.items():
            part = part.replace(key, value)
        args.append(part)
    return args


def run_command(template: str, path: Path, folder: Path) -> str:
    result = subprocess.run(command_args(template, path, folder), cwd=folder, capture_output=True, text=True,
                            errors="replace", timeout=120, stdin=subprocess.DEVNULL)
    output = (result.stdout + result.stderr).strip()[-200:]
    if result.returncode:
        raise OSError(f"exit {result.returncode}: {output}")
    return f"ran, exit 0 {output}".strip()


@functools.lru_cache(maxsize=4096)
def _mime(path: str, stamp: int, size: int) -> str:
    if not shutil.which("file"):
        raise ValueError("the 'file' program is missing")
    return subprocess.run(["file", "-b", "--mime-type", "--", path], capture_output=True, text=True,
                          timeout=20, check=True).stdout.strip()


def content_type(path: Path) -> str:
    """What the file really is, read from its content."""
    info = path.stat()
    mime = _mime(str(path), info.st_mtime_ns, info.st_size)
    main, _, sub = mime.partition("/")
    if any(w in sub for w in ("executable", "sharedlib", "dosexec", "msdownload", "script")):
        return "Programs and scripts"
    if main in ("image", "video", "audio"):
        return {"image": "Images", "video": "Videos", "audio": "Music"}[main]
    if main == "text" or sub in ("pdf", "msword", "rtf") or "officedocument" in sub or "opendocument" in sub \
            or sub.startswith("vnd.ms-"):
        return "Documents"
    if sub.removeprefix("x-") in ("zip", "gzip", "tar", "xz", "7z-compressed", "rar", "bzip2", "zstd"):
        return "Archives"
    return "Other"
