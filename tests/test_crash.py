"""Kill the process with SIGKILL at the worst moments and check that no file is lost."""
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from fileitlater.store import Store

CHILD = textwrap.dedent("""
    import errno, os, shutil, signal, sys
    from pathlib import Path
    from fileitlater import fsops
    from fileitlater.engine import Engine
    from fileitlater.store import Store

    point, root = sys.argv[1], Path(sys.argv[2])
    die = lambda: os.kill(os.getpid(), signal.SIGKILL)
    real_rename, real_copy = fsops._rename_noreplace, shutil.copy2

    def rename(src, dst):
        if point == "before rename": die()
        if point == "after rename":
            real_rename(src, dst); die()
        if src.parent != dst.parent:  # behave as if the destination were on another disk
            raise OSError(errno.EXDEV, "cross-device")
        real_rename(src, dst)
        if point == "copy in place" and src.name.startswith(".fil-"): die()

    def copy(src, dst):
        if point == "half copied":
            Path(dst).write_bytes(Path(src).read_bytes()[:1000]); die()
        real_copy(src, dst)
        if point == "copied": die()

    fsops.shutil.copy2 = copy
    fsops._rename_noreplace = rename

    engine = Engine(Store(root / "db.sqlite"))
    engine.add_rule({"folder": str(root / "in"), "name": "move", "match": "all", "subfolders": False,
                     "enabled": True, "conditions": [{"field": "name", "op": "contains", "value": "."}],
                     "action": {"type": "move", "value": str(root / "out")}, "when": {"type": "manual"}})
    engine.execute(engine.plan())
""")

DATA = bytes(range(256)) * 4096  # 1 MB


@pytest.mark.parametrize("point", ["before rename", "after rename", "half copied", "copied", "copy in place"])
def test_kill_during_move_loses_nothing(tmp_path, point):
    (tmp_path / "in").mkdir()
    (tmp_path / "in/big.bin").write_bytes(DATA)
    child = subprocess.run([sys.executable, "-c", CHILD, point, str(tmp_path)], capture_output=True, timeout=60,
                           cwd=Path(__file__).parent.parent)
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    places = (tmp_path / "in/big.bin", tmp_path / "out/big.bin")
    assert any(p.exists() and p.read_bytes() == DATA for p in places), "the file was lost"
    assert not places[1].exists() or places[1].read_bytes() == DATA, "a half file took the real name"

    store = Store(tmp_path / "db.sqlite")
    store.mark_interrupted()  # what the engine does when it starts again
    assert [row[5] for row in store.activity()] == ["interrupted"]
