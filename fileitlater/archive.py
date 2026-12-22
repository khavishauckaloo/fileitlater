"""Compress and extract. Work happens on temporary files; nothing is overwritten."""
import os
import shutil
import tarfile
import tempfile
import zipfile
from pathlib import Path

from .fsops import _rename_noreplace, free_name, normal_mode

PACKED = (".zip", ".gz", ".tgz", ".xz", ".bz2", ".7z", ".rar")  # not worth compressing again
TARS = (".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")


def can_extract(path: Path) -> bool:
    return path.name.lower().endswith((".zip", *TARS))


def stem_of(path: Path) -> str:
    for ending in (*TARS, ".zip"):
        if path.name.lower().endswith(ending):
            return path.name[:-len(ending)] or "extracted"
    return path.stem


def compressed_already(src: Path, target: Path) -> bool:
    """An archive carries its source's time, so an unchanged file is not packed twice."""
    stamp, candidate, n = int(src.stat().st_mtime), target, 1
    while os.path.lexists(candidate):
        if int(candidate.stat().st_mtime) == stamp:
            return True
        candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return False


def compress(sources: list[Path], base: Path, target: Path, password: str | None = None) -> Path:
    """Pack files into target (.zip or .tar.gz). Names inside are relative to base."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".fil-", suffix=".part")
    os.close(fd)
    tmp = Path(tmp)
    try:
        names = [str(s.relative_to(base)) if s.is_relative_to(base) else s.name for s in sources]
        if target.name.endswith(".tar.gz"):
            if password:
                raise ValueError("passwords work with zip only")
            with tarfile.open(tmp, "w:gz") as t:
                for source, name in zip(sources, names):
                    t.add(source, arcname=name, recursive=False)
            with tarfile.open(tmp) as t:  # reading it all back checks it
                for member in t:
                    with t.extractfile(member) as f:
                        while f.read(1 << 20):
                            pass
        else:
            if password:
                import pyzipper
                opened = pyzipper.AESZipFile(tmp, "w", compression=pyzipper.ZIP_DEFLATED,
                                             encryption=pyzipper.WZ_AES)
                opened.setpassword(password.encode())
            else:
                opened = zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, strict_timestamps=False)
            with opened as z:
                for source, name in zip(sources, names):
                    z.write(source, name)
            check = pyzipper.AESZipFile(tmp) if password else zipfile.ZipFile(tmp)
            with check as z:
                if password:
                    z.setpassword(password.encode())
                if z.testzip() is not None:
                    raise OSError("the archive failed its check")
        with open(tmp, "rb+") as f:
            os.fsync(f.fileno())
        newest = max(s.stat().st_mtime for s in sources)
        os.utime(tmp, (newest, newest))
        if not password:
            normal_mode(tmp)  # an archive with a password stays private
        while True:
            final = free_name(target)
            try:
                _rename_noreplace(tmp, final)
                return final
            except FileExistsError:
                continue
    finally:
        tmp.unlink(missing_ok=True)


def _safe(name: str) -> Path:
    path = Path(name)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"unsafe path in the archive: {name}")
    return path


def extract(src: Path, parent: Path) -> Path:
    """Unpack into a new folder named after the archive. Links and paths that escape are refused."""
    parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=parent, prefix=".fil-"))
    try:
        zipped = src.name.lower().endswith(".zip")
        with (zipfile.ZipFile(src) if zipped else tarfile.open(src)) as a:
            if zipped:
                members = [(i.filename, i.is_dir(), i.file_size, i) for i in a.infolist()]
                if any(i.flag_bits & 1 for i in a.infolist()):
                    raise ValueError("this zip has a password; open it by hand")
            else:
                found = a.getmembers()
                if any(not (m.isfile() or m.isdir()) for m in found):
                    raise ValueError("the archive holds links or special files")
                members = [(m.name, m.isdir(), m.size, m) for m in found]
            if sum(m[2] for m in members) > shutil.disk_usage(parent).free * 0.9:
                raise OSError("not enough free space to extract this")
            for name, is_dir, _, member in members:
                out = tmp / _safe(name)
                if is_dir:
                    out.mkdir(parents=True, exist_ok=True)
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                with (a.open(member) if zipped else a.extractfile(member)) as source, open(out, "xb") as dest:
                    shutil.copyfileobj(source, dest)
        target = parent / stem_of(src)
        final, n = target, 1
        while os.path.lexists(final):
            final, n = parent / f"{target.name} ({n})", n + 1
        normal_mode(tmp, folder=True)
        os.rename(tmp, final)
        return final
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
