"""`fileitlater selftest`: try every feature on temporary files. Your rules and files are not touched."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

from . import matrix


class Skip(Exception):
    pass


def run(keep: bool = False, verbose: bool = False) -> int:
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="fileitlater-selftest-", dir=cache))
    real_data = os.environ.get("XDG_DATA_HOME")
    results = {"PASS": 0, "FAIL": 0, "SKIP": 0}

    def check(title, test):
        try:
            test()
            state, why = "PASS", ""
        except Skip as e:
            state, why = "SKIP", str(e)
        except Exception as e:
            line = traceback.extract_tb(e.__traceback__)[-1]
            state, why = "FAIL", f"{type(e).__name__}: {e} ({Path(line.filename).name}:{line.lineno})"
        results[state] += 1
        print(f"  [{state}] {title}" + (f"  - {why}" if why else ""), flush=True)

    def group(title, cases):
        """Many small cases, shown as one line unless something is wrong or --verbose is given."""
        print(f"\n{title}", flush=True)
        before = dict(results)
        for name, test in cases:
            if verbose:
                check(name, test)
                continue
            with contextlib.redirect_stdout(io.StringIO()) as quiet:
                check(name, test)
            if not quiet.getvalue().lstrip().startswith("[PASS]"):
                print(quiet.getvalue(), end="", flush=True)
        ran = {k: results[k] - before[k] for k in results}
        if not verbose:
            print(f"  {ran['PASS']} passed, {ran['FAIL']} failed, {ran['SKIP']} skipped", flush=True)

    os.environ["XDG_DATA_HOME"] = str(root / "data")  # a separate, empty database
    try:
        _tests(root, check, real_data)
        lab = matrix.Lab(root)
        for title, cases in matrix.GROUPS:
            group(title, cases(lab))
    finally:
        if real_data is None:
            os.environ.pop("XDG_DATA_HOME", None)
        else:
            os.environ["XDG_DATA_HOME"] = real_data
        if keep:
            print(f"\nTest files kept in {root}")
        else:
            shutil.rmtree(root, ignore_errors=True)
    print(f"\n{results['PASS']} passed, {results['FAIL']} failed, {results['SKIP']} skipped")
    return 1 if results["FAIL"] else 0


def _tests(root, check, real_data):
    from . import archive, fsops, inotify, inuse, notify, vault
    from .dbus_service import NAME, PATH
    from .engine import Engine, manual_only
    from .store import Store
    from .transfer import export_rules, import_rules

    store = Store(root / "data" / "selftest.db")
    engine = Engine(store)
    count = [0]

    def folder(*files):
        count[0] += 1
        base = root / f"t{count[0]}"
        base.mkdir()
        for name in files:
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"test {name}")
            os.utime(path, (1_600_000_000, 1_600_000_000))
        return base

    def rule(base, action, conditions=None, when="manual", **extra):
        body = {"folder": str(base), "name": f"selftest {base.name} {action['type']}", "match": "all",
                "subfolders": False, "enabled": True, "action": action,
                "conditions": [{"field": "name", "op": "contains", "value": "."}] if conditions is None
                else conditions,
                "when": {"type": when, "every": 5, "unit": "seconds", "weekday": 0, "time": "09:00"}, **extra}
        return engine.add_rule(body)

    def apply(rule_id, done=1):
        result = engine.execute(engine.plan({rule_id}))
        if result != (done, 0):
            errors = [row[6] for row in store.activity(3) if row[6]]
            raise AssertionError(f"expected {done} done, got {result} {errors[:1]}")

    def simple(action, start, expect, gone=()):
        base = folder(*start)
        apply(rule(base, action))
        assert all((base / p).exists() for p in expect), f"missing: {expect}"
        assert not any((base / p).exists() for p in gone), f"still there: {gone}"
        return base

    print("File actions")
    check("move, never overwriting", lambda: simple({"type": "move", "value": "out"}, ["a.txt"], ["out/a.txt"],
                                                    ["a.txt"]))
    check("copy", lambda: simple({"type": "copy", "value": "out"}, ["a.txt"], ["a.txt", "out/a.txt"]))
    check("rename", lambda: simple({"type": "rename", "value": "{date}_{name}{ext}"}, ["a.txt"],
                                   ["2020-09-13_a.txt"], ["a.txt"]))
    check("sort into folders", lambda: simple({"type": "sort", "value": ".", "by": "type"}, ["a.jpg"],
                                              ["Images/a.jpg"]))
    check("tidy names", lambda: simple({"type": "tidy", "spaces": "_", "lower": True}, ["My File.TXT"],
                                       ["my_file.txt"]))

    def trash():
        base = folder("fileitlater-selftest-trash.txt")
        apply(rule(base, {"type": "trash"}))
        assert not (base / "fileitlater-selftest-trash.txt").exists()

    check("send to Trash", trash)

    def zip_and_extract():
        base = simple({"type": "compress", "value": "", "format": "zip", "original": "keep"}, ["a.txt"],
                      ["a.txt.zip"])
        apply(rule(base, {"type": "extract", "value": "out", "original": "keep"},
                   [{"field": "extension", "op": "is", "value": "zip"}]))
        assert (base / "out/a.txt/a.txt").read_text() == "test a.txt"

    check("compress and extract", zip_and_extract)

    def password_zip():
        import pyzipper
        base = folder("secret.txt")
        made = archive.compress([base / "secret.txt"], base, base / "s.zip", "selftest-password")
        with pyzipper.AESZipFile(made) as z:
            z.setpassword(b"selftest-password")
            assert z.read("secret.txt") == b"test secret.txt"

    check("password zip (AES)", password_zip)

    def unsafe_archive():
        base = folder()
        with zipfile.ZipFile(base / "bad.zip", "w") as z:
            z.writestr("../escape.txt", "x")
        try:
            archive.extract(base / "bad.zip", base / "out")
        except ValueError:
            assert not (base / "escape.txt").exists()
            return
        raise AssertionError("an unsafe archive was extracted")

    check("unsafe archive is refused", unsafe_archive)

    def permissions():
        base = folder("run.sh")
        apply(rule(base, {"type": "chmod", "value": "+x"}))
        assert os.access(base / "run.sh", os.X_OK)

    check("change permissions", permissions)

    def admin_guard():
        assert manual_only({"action": {"type": "lock", "value": "lock"}})
        assert manual_only({"action": {"type": "chmod", "value": "4755"}})
        if not shutil.which("pkexec"):
            raise Skip("pkexec is not installed, so owner and lock rules cannot run")

    check("admin rules are manual only", admin_guard)

    def command():
        base = folder("a; touch INJECTED.txt")
        apply(rule(base, {"type": "command", "value": "cp {file} {folder}/copy.bak"}))
        assert (base / "copy.bak").exists() and not (base / "INJECTED").exists()

    check("run a command, safe with strange names", command)

    def empty_folders():
        base = folder("keep/x.txt")
        (base / "empty").mkdir()
        apply(rule(base, {"type": "emptydirs"}, []))
        assert not (base / "empty").exists() and (base / "keep/x.txt").exists()

    check("delete empty folders", empty_folders)

    print("\nConditions and schedules")

    def conditions():
        base = folder("fake.jpg")
        from .rules import check as matches_one
        now = time.time()
        assert matches_one({"field": "content", "op": "is", "value": "Documents"}, base / "fake.jpg", now)
        assert matches_one({"field": "age (days)", "op": "older than", "value": "30"}, base / "fake.jpg", now)
        assert matches_one({"field": "permission", "op": "is not", "value": "runnable"}, base / "fake.jpg", now)

    check("real file type, age and permission", conditions)

    def timer():
        base = folder("a.txt")
        rule(base, {"type": "move", "value": "out"}, when="interval")
        store.add_folder(str(base))
        engine.start_watching(base)
        time.sleep(5.5)  # a file must be quiet for 5 seconds first
        engine.tick(time.time() + 30)
        assert (base / "out/a.txt").exists()

    check("timed rule (takes 6 s)", timer)

    def drive():
        base = root / "usb-drive"
        rule_id = engine.add_rule({"folder": str(base), "name": "selftest drive", "match": "all",
                                   "subfolders": False, "enabled": True, "action": {"type": "move", "value": "out"},
                                   "conditions": [{"field": "name", "op": "contains", "value": "."}],
                                   "when": {"type": "mount"}})
        store.set_watching(str(base), True)
        engine.tick()
        base.mkdir()  # stands in for the drive appearing
        (base / "a.txt").write_text("x")
        os.utime(base / "a.txt", (1_600_000_000, 1_600_000_000))
        time.sleep(5.5)
        engine.tick()
        assert (base / "out/a.txt").exists(), f"rule {rule_id} did not run"

    check("run when a drive appears (simulated, takes 6 s)", drive)

    def pause():
        base = folder("a.txt")
        rule(base, {"type": "move", "value": "out"}, when="interval")
        engine.start_watching(base)
        store.set_paused(True)
        try:
            engine.tick(time.time() + 30)
            assert (base / "a.txt").exists()
        finally:
            store.set_paused(False)

    check("pause all", pause)

    def export():
        added, _ = import_rules(store, export_rules(store))
        # the self-test folders are hidden under ~/.cache, so the folder check refuses them: that is correct
        assert json.loads(export_rules(store))["rules"] and added == []

    check("export, and import refuses unsafe folders", export)

    print("\nLinux features")

    def atomic():
        if not hasattr(fsops._libc, "renameat2"):
            raise Skip("renameat2 not available; the hard-link fallback is used")
        base = folder("a", "b")
        try:
            fsops._rename_noreplace(base / "a", base / "b")
        except FileExistsError:
            return
        raise AssertionError("a file was overwritten")

    check("renameat2 refuses to overwrite", atomic)

    def watching():
        base = folder()
        watcher = inotify.Watcher()
        try:
            watcher.sync({str(base)}, str(root / "data" / "x.poke"))
            (base / "new").write_text("x")
            assert watcher.wait(3), "no event"
        finally:
            watcher.close()

    check("inotify sees new files", watching)

    def busy():
        base = folder("download.iso")
        writer = subprocess.Popen([sys.executable, "-c", "import sys,time; f=open(sys.argv[1],'a'); "
                                   "print(1, flush=True); time.sleep(30)", str(base / "download.iso")],
                                  stdout=subprocess.PIPE)
        try:
            writer.stdout.readline()
            info = (base / "download.iso").stat()
            assert (info.st_dev, info.st_ino) in inuse.open_for_writing()
        finally:
            writer.kill()
            writer.wait()

    check("/proc finds files still being written", busy)

    def keyring():
        if not vault.available():
            raise Skip("no desktop keyring, so password rules cannot be saved")

    check("desktop keyring", keyring)

    def notification():
        if not shutil.which("notify-send"):
            raise Skip("install libnotify-bin")
        try:
            notify.send("FileItLater self-test", "If you can read this, notifications work.")
        except subprocess.CalledProcessError as e:
            raise Skip("no notification service is running") from e

    check("notification (look for it on your screen)", notification)

    def systemd():
        if not shutil.which("systemctl"):
            raise Skip("systemd not found")
        state = subprocess.run(["systemctl", "--user", "is-active", "fileitlater.service"],
                               capture_output=True, text=True, timeout=20).stdout.strip()
        if state != "active":
            raise Skip(f"the background service is {state or 'not reachable'}; turn it on to check it")

    check("background service is running", systemd)

    def dbus():
        if not shutil.which("busctl"):
            raise Skip("busctl not found")
        env = dict(os.environ)
        if real_data is None:
            env.pop("XDG_DATA_HOME", None)
        out = subprocess.run(["busctl", "--user", "call", NAME, PATH, NAME, "Paused"], capture_output=True,
                             text=True, timeout=30, env=env)
        if out.returncode:
            raise Skip(f"not answering: {out.stderr.strip()[:80]} (log out and in after installing)")
        assert out.stdout.startswith("b ")

    check("D-Bus service answers", dbus)
