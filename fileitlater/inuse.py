"""Which files are still being written? Read from /proc, the way lsof does it."""
import os


def open_for_writing() -> set[tuple[int, int]]:
    """(device, inode) of every file another process of this user holds open for writing."""
    busy, me = set(), str(os.getpid())
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or pid == me:
            continue
        try:
            handles = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue  # not ours, or it just exited
        for handle in handles:
            try:
                with open(f"/proc/{pid}/fdinfo/{handle}") as f:
                    flags = next(int(line.split()[1], 8) for line in f if line.startswith("flags:"))
                if flags & os.O_ACCMODE == os.O_RDONLY:
                    continue
                info = os.stat(f"/proc/{pid}/fd/{handle}")
                busy.add((info.st_dev, info.st_ino))
            except (OSError, StopIteration, ValueError):
                continue
    return busy
