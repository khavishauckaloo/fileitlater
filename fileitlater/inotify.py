"""A small wrapper over Linux inotify, so the engine sleeps until something happens."""
import ctypes
import os
import select
import struct
import time

_libc = ctypes.CDLL(None, use_errno=True)
# modify, attrib, close after write, moved from/to, create, delete
MASK = 0x2 | 0x4 | 0x8 | 0x40 | 0x80 | 0x100 | 0x200
_HEADER = struct.Struct("iIII")


class Watcher:
    def __init__(self):
        self.fd = _libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify is not available")
        self.watches: dict[str, int] = {}
        self.only: dict[int, str] = {}  # folders where just one file name matters
        self.complete = True
        try:
            self.mounts = open("/proc/self/mounts")  # the kernel flags this file when a drive comes or goes
        except OSError:
            self.mounts = None

    def sync(self, folders: set[str], signal_file: str) -> None:
        """Watch exactly these folders, plus the file the app touches when rules change."""
        data = os.path.dirname(signal_file)
        wanted = folders | {data}
        for path in [p for p in self.watches if p not in wanted]:
            _libc.inotify_rm_watch(self.fd, self.watches.pop(path))
        self.complete = True
        for path in wanted:
            wd = _libc.inotify_add_watch(self.fd, os.fsencode(path), MASK)
            if wd < 0:
                self.complete = False  # e.g. the system's watch limit: the engine polls instead
                continue
            self.watches[path] = wd
            if path == data and path not in folders:
                self.only[wd] = os.path.basename(signal_file)

    def _drain(self) -> bool:
        relevant = False
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                return relevant
            offset = 0
            while offset < len(data):
                wd, _, _, length = _HEADER.unpack_from(data, offset)
                name = data[offset + 16:offset + 16 + length].rstrip(b"\0").decode(errors="replace")
                offset += 16 + length
                relevant = relevant or self.only.get(wd, name) == name

    def wait(self, timeout: float) -> bool:
        """True if a file changed, or a drive came or went, before the timeout."""
        poller = select.poll()
        poller.register(self.fd, select.POLLIN)
        if self.mounts:
            poller.register(self.mounts, select.POLLPRI)
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return False
            ready = poller.poll(left * 1000)
            if not ready:
                return False
            time.sleep(0.5)  # let a burst of events finish
            if any(fd != self.fd for fd, _ in ready):
                self.mounts.seek(0)
                self.mounts.read()
                return True
            if self._drain():
                return True

    def close(self) -> None:
        if self.mounts:
            self.mounts.close()
        os.close(self.fd)
