"""File actions that never overwrite an existing file."""
import ctypes
import errno
import filecmp
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from .rules import kind_of

_libc = ctypes.CDLL(None, use_errno=True)
_AT_FDCWD, _NOREPLACE = -100, 1


def _rename_noreplace(src: Path, dst: Path) -> None:
    """Atomic rename that fails if dst exists (renameat2), with a hard-link fallback."""
    fn = getattr(_libc, "renameat2", None)
    if fn is not None:
        if fn(_AT_FDCWD, os.fsencode(src), _AT_FDCWD, os.fsencode(dst), _NOREPLACE) == 0:
            return
        err = ctypes.get_errno()
        if err not in (errno.ENOSYS, errno.EINVAL):
            raise OSError(err, os.strerror(err), str(dst))
    os.link(src, dst)  # raises FileExistsError instead of replacing
    os.unlink(src)


def normal_mode(path: Path, folder: bool = False) -> None:
    """Temporary files start out private. Give the result the usual permissions for a new file."""
    mask = os.umask(0)
    os.umask(mask)
    os.chmod(path, (0o777 if folder else 0o666) & ~mask)


def free_name(target: Path) -> Path:
    candidate, n = target, 1
    while os.path.lexists(candidate):
        candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return candidate


def already_copied(src: Path, target: Path) -> bool:
    """True if target, or a numbered twin of it, is already a copy of src."""
    stat, candidate, n = src.stat(), target, 1
    while os.path.lexists(candidate):
        other = candidate.stat()
        if other.st_size == stat.st_size and int(other.st_mtime) == int(stat.st_mtime):
            return True
        candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return False


def already_renamed(template: str, src: Path) -> bool:
    """True if the name already fits the template, so it is not renamed again and again."""
    parts = {"{name}": ".+", "{ext}": re.escape(src.suffix), "{date}": r"\d{4}-\d\d-\d\d"}
    pattern = "".join(parts.get(p, re.escape(p)) for p in re.split(r"(\{name\}|\{ext\}|\{date\})", template))
    plain = re.sub(r" \(\d+\)(?=(\.[^.]*)?$)", "", src.name)
    return any(re.fullmatch(pattern, name) for name in (src.name, plain))


def _copy_to(src: Path, target: Path) -> Path:
    """Copy through a temporary file, verify it, then give it its final name."""
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".fil-", suffix=".part")
    os.close(fd)
    tmp = Path(tmp)
    try:
        shutil.copy2(src, tmp)
        with open(tmp, "rb+") as f:
            os.fsync(f.fileno())
        if not filecmp.cmp(src, tmp, shallow=False):
            raise OSError("the copy does not match the original")
        while True:
            final = free_name(target)
            try:
                _rename_noreplace(tmp, final)
                return final
            except FileExistsError:
                continue
    finally:
        tmp.unlink(missing_ok=True)


def move(src: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    while True:
        final = free_name(target)
        try:
            _rename_noreplace(src, final)
            return final
        except FileExistsError:
            continue
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
            final = _copy_to(src, target)  # another drive: copy, check, then remove
            src.unlink()
            return final


def target_for(action: dict, src: Path, base: Path | None = None) -> Path | None:
    """Where the action would put the file. None means Trash."""
    kind = action["type"]
    if kind == "trash":
        return None
    value = action.get("value", "").strip()
    if kind == "rename":
        date = datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y-%m-%d")
        name = value.replace("{name}", src.stem).replace("{ext}", src.suffix).replace("{date}", date)
        if not name or "/" in name or name in (".", ".."):
            raise ValueError("the new name must be a plain file name")
        return src.with_name(name)
    if not value:
        raise ValueError("choose a destination folder")
    folder = Path(value).expanduser()
    if not folder.is_absolute():
        folder = (base or src.parent) / folder  # relative to the rule's folder
    if kind == "sort":
        by = action.get("by", "type")
        sub = {"type": lambda: kind_of(src),
               "extension": lambda: src.suffix.lstrip(".").lower() or "no extension",
               "month": lambda: datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y-%m")}[by]()
        folder = folder / sub
    return folder / src.name


def apply(action: dict, src: Path, base: Path | None = None) -> Path | None:
    target = target_for(action, src, base)
    if target is None:
        from send2trash import send2trash
        send2trash(str(src))
        return None
    if action["type"] == "copy":
        target.parent.mkdir(parents=True, exist_ok=True)
        return _copy_to(src, target)
    return move(src, target)
