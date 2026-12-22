import os
import time
import zipfile
from datetime import datetime

import pytest

from fileitlater import fsops
from fileitlater.engine import Engine
from fileitlater.rules import check, next_run
from fileitlater.store import Store


@pytest.fixture
def env(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    engine = Engine(Store(tmp_path / "data" / "db.sqlite"))
    return engine, folder


def rule(folder, name="Invoices", value="invoice", action=None, **extra):
    return {"name": name, "folder": str(folder), "match": "all", "enabled": True, "auto": True,
            "conditions": [{"field": "name", "op": "starts with", "value": value}],
            "action": action or {"type": "move", "value": "Invoices"}, "when": {"type": "watch"}, **extra}


def write(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_move_never_overwrites(env):
    engine, d = env
    write(d / "Invoices" / "invoice.pdf", "old")
    write(d / "invoice.pdf", "new")
    engine.add_rule(rule(d))
    assert engine.execute(engine.plan()) == (1, 0)
    assert (d / "Invoices" / "invoice.pdf").read_text() == "old"
    assert (d / "Invoices" / "invoice (1).pdf").read_text() == "new"


def test_preview_changes_nothing_and_first_rule_wins(env):
    engine, d = env
    f = write(d / "invoice.pdf")
    engine.add_rule(rule(d))
    engine.add_rule(rule(d, "Second", action={"type": "move", "value": "Other"}))
    plans = engine.plan()
    assert [p.rule["name"] for p in plans] == ["Invoices"] and f.exists()


def test_subfolders_only_when_ticked_and_projects_skipped(env):
    engine, d = env
    write(d / "school" / "invoice.pdf")
    write(d / "code" / ".git" / "HEAD")
    write(d / "code" / "invoice.py")
    rid = engine.add_rule(rule(d, action={"type": "move", "value": str(d.parent / "out")}))
    assert engine.plan() == []
    engine.store.save_rule({**engine.store.rules()[0], "subfolders": True, "id": rid}, None)
    assert [p.source.parent.name for p in engine.plan()] == ["school"]


def test_hidden_partial_and_empty_values_ignored(env):
    engine, d = env
    write(d / ".invoice")
    write(d / "invoice.pdf.part")
    write(d / "invoice.pdf")
    engine.add_rule(rule(d, value=""))
    assert engine.plan() == []


def test_copy_happens_once_and_sort_by_type(env):
    engine, d = env
    write(d / "invoice.pdf")
    engine.add_rule(rule(d, action={"type": "copy", "value": "Backup"}))
    assert engine.execute(engine.plan()) == (1, 0)
    assert engine.plan() == []
    engine.store.delete_rule(engine.store.rules()[0]["id"])
    engine.add_rule(rule(d, action={"type": "sort", "value": ".", "by": "type"}, subfolders=True))
    engine.execute(engine.plan())
    assert (d / "Documents" / "invoice.pdf").exists()
    assert all(p.source.parent.name != "Documents" for p in engine.plan())


def test_only_watched_files_are_touched(env, monkeypatch):
    engine, d = env
    monkeypatch.setattr("fileitlater.engine.SETTLE", 0)
    a, b = write(d / "invoice_a.pdf"), write(d / "invoice_b.pdf")
    engine.add_rule(rule(d))
    engine.tick()
    assert a.exists() and b.exists()  # nothing happens before Start watching
    engine.start_watching(d)
    engine.stop_watching(b)
    engine.tick()
    assert not a.exists() and b.exists()
    engine.stop_watching(d)
    assert len(engine.store.rules()) == 1  # stopping keeps the rules


@pytest.mark.parametrize("op,value,expected", [("equal to", "2", True), ("bigger than", "2", False),
                                               ("smaller than", "3", True)])
def test_size_with_unit(env, op, value, expected):
    _, d = env
    f = write(d / "f", "x" * 2000)
    assert check({"field": "size", "op": op, "value": value, "unit": "KB"}, f, 0) is expected


def test_failure_is_recorded(env, monkeypatch):
    engine, d = env
    write(d / "invoice.pdf")
    engine.add_rule(rule(d))
    def boom(*a):
        raise PermissionError("no permission")
    monkeypatch.setattr(fsops, "apply", boom)
    assert engine.execute(engine.plan()) == (0, 1)
    assert engine.store.activity()[0][5] == "failed"


def test_missed_schedule_runs_once_then_moves_on(env, monkeypatch):
    engine, d = env
    monkeypatch.setattr("fileitlater.engine.SETTLE", 0)
    write(d / "invoice.pdf")
    engine.add_rule(rule(d, when={"type": "interval", "every": 1, "unit": "hours"}))
    engine.start_watching(d)
    later = time.time() + 10 * 3600
    engine.tick(later)
    assert not (d / "invoice.pdf").exists()
    assert engine.store.rules()[0]["next_run"] == pytest.approx(later + 3600)


@pytest.mark.parametrize("start,when,expected", [
    ((2026, 1, 31, 8), {"type": "interval", "every": 1, "unit": "months"}, (2026, 2, 28, 8)),
    ((2026, 12, 31, 10), {"type": "month_end", "time": "09:00"}, (2027, 1, 31, 9)),
    ((2028, 2, 1, 0), {"type": "month_end", "time": "09:00"}, (2028, 2, 29, 9)),
    ((2026, 12, 22, 20), {"type": "daily", "time": "09:00"}, (2026, 12, 23, 9)),
    ((2026, 12, 22, 20), {"type": "weekly", "weekday": 6, "time": "09:00"}, (2026, 12, 27, 9)),
])
def test_schedules(start, when, expected):
    got = next_run(when, datetime(*start).timestamp())
    assert datetime.fromtimestamp(got) == datetime(*expected)


def test_cross_drive_move(env, monkeypatch):
    engine, d = env
    src = write(d / "a.txt", "data")
    real, calls = fsops._rename_noreplace, []
    def fake(a, b):
        if not calls:
            calls.append(1)
            raise OSError(18, "cross-device")
        real(a, b)
    monkeypatch.setattr(fsops, "_rename_noreplace", fake)
    out = fsops.move(src, d / "other" / "a.txt")
    assert out.read_text() == "data" and not src.exists()
    assert not list((d / "other").glob(".fil-*"))


def test_copy_with_taken_name_does_not_repeat(env):
    engine, d = env
    write(d / "Backup" / "invoice.pdf", "something else")
    write(d / "invoice.pdf", "new")
    engine.add_rule(rule(d, action={"type": "copy", "value": "Backup"}))
    assert engine.execute(engine.plan()) == (1, 0)
    assert engine.plan() == []


@pytest.mark.parametrize("template", ["{date}_{name}{ext}", "{name}_old{ext}", "invoice.pdf"])
def test_rename_does_not_repeat(env, template):
    engine, d = env
    write(d / "invoice_a.pdf", "a")
    write(d / "invoice_b.pdf", "b")
    engine.add_rule(rule(d, action={"type": "rename", "value": template}))
    engine.execute(engine.plan())
    assert engine.plan() == []
    assert len(list(d.iterdir())) == 2


def test_install_entries_and_uninstall(tmp_path, monkeypatch):
    from fileitlater import desktop
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setattr(desktop.service, "turn_off", lambda: "")
    monkeypatch.setattr(desktop, "desktop_folder", lambda: tmp_path / "Desktop")
    (tmp_path / "Desktop").mkdir()
    keep = write(tmp_path / "Downloads" / "mine.txt")
    database = write(tmp_path / ".local/share/fileitlater/fileitlater.db")
    venv_bin = write(tmp_path / ".local/share/fileitlater/venv/bin/fileitlater")
    command = tmp_path / ".local/bin/fileitlater"
    command.parent.mkdir(parents=True)
    command.symlink_to(venv_bin)
    desktop.integrate()
    assert (tmp_path / "Desktop/fileitlater.desktop").exists() and desktop.paths()["menu"].exists()
    lines = []
    desktop.uninstall(report=lambda line, done, total: lines.append((line, done, total)))
    assert lines[-1][1] == lines[-1][2] and any("removed" in x[0] for x in lines)
    assert not command.is_symlink() and not desktop.paths()["menu"].exists() and not venv_bin.exists()
    assert database.exists() and keep.exists()
    desktop.uninstall(purge=True)
    assert not database.exists() and keep.exists()


def _rule(folder, action, conditions=None, when="watch", **extra):
    return {"folder": str(folder), "name": "r" + action["type"], "match": "all", "subfolders": False,
            "conditions": conditions or [{"field": "name", "op": "starts with", "value": "a"}],
            "action": action, "when": {"type": when}, "enabled": True, **extra}


def _engine(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    from fileitlater import notify, vault
    from fileitlater.engine import Engine
    from fileitlater.store import Store
    sent, secrets = [], {}
    monkeypatch.setattr(notify, "send", lambda title, body: sent.append(body))
    monkeypatch.setattr(vault, "load", lambda rule_id: secrets[rule_id])
    monkeypatch.setattr(vault, "forget", lambda rule_id: None)
    folder = tmp_path / "f"
    folder.mkdir()
    return Engine(Store()), folder, sent, secrets


def _old(path, text="hello"):
    write(path, text)
    os.utime(path, (1_600_000_000, 1_600_000_000))
    return path


def test_compress_once_then_extract(tmp_path, monkeypatch):
    engine, folder, _, _ = _engine(tmp_path, monkeypatch)
    _old(folder / "a.txt")
    engine.add_rule(_rule(folder, {"type": "compress", "value": "", "format": "zip", "original": "keep"}))
    assert engine.execute(engine.plan()) == (1, 0)
    assert zipfile.ZipFile(folder / "a.txt.zip").read("a.txt") == b"hello"
    assert engine.plan() == [] and (folder / "a.txt").exists()
    engine.add_rule(_rule(folder, {"type": "extract", "value": "out", "original": "keep"},
                          [{"field": "extension", "op": "is", "value": "zip"}]))
    assert engine.execute(engine.plan()) == (1, 0)
    assert (folder / "out/a.txt/a.txt").read_text() == "hello" and engine.plan() == []


def test_all_in_one_with_password(tmp_path, monkeypatch):
    import pyzipper
    engine, folder, _, secrets = _engine(tmp_path, monkeypatch)
    _old(folder / "a1.txt"), _old(folder / "a2.txt", "two")
    rule_id = engine.add_rule(_rule(folder, {"type": "compress", "value": "packed", "format": "zip",
                                             "together": True, "password": True, "original": "keep"}))
    secrets[rule_id] = "s3cret"
    assert engine.execute(engine.plan()) == (1, 0)
    made = next((folder / "packed").iterdir())
    with pyzipper.AESZipFile(made) as z:
        with pytest.raises(RuntimeError):
            z.read("a1.txt")
        z.setpassword(b"s3cret")
        assert z.read("a2.txt") == b"two"
    assert engine.plan() == []
    assert b"s3cret" not in engine.store.path.read_bytes()


def test_unsafe_archive_is_refused(tmp_path):
    from fileitlater import archive
    with zipfile.ZipFile(tmp_path / "bad.zip", "w") as z:
        z.writestr("../escape.txt", "x")
    with pytest.raises(ValueError):
        archive.extract(tmp_path / "bad.zip", tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists() and list((tmp_path / "out").iterdir()) == []


def test_folder_conditions_and_notify_once(tmp_path, monkeypatch):
    engine, folder, sent, _ = _engine(tmp_path, monkeypatch)
    for n in range(3):
        _old(folder / f"a{n}.txt")
    count = [{"field": "folder files", "op": "greater than", "value": "2"}]
    engine.add_rule(_rule(folder, {"type": "notify", "value": "Tidy up"}, count))
    engine.store.add_folder(str(folder))
    later = time.time() + 100
    engine.tick(later)
    assert sent == []  # not watching yet
    engine.start_watching(folder)
    engine.tick(later), engine.tick(later)
    assert len(sent) == 1 and sent[0].startswith("Tidy up") and "3 files" in sent[0]
    (folder / "a0.txt").unlink()
    engine.tick(later)
    _old(folder / "a0.txt")
    monkeypatch.setattr("fileitlater.engine.SETTLE", 0)
    engine.tick(later)
    assert len(sent) == 2  # dropped below, then crossed again
    size = [{"field": "folder size", "op": "bigger than", "value": "1", "unit": "GB"}]
    engine.add_rule(_rule(folder, {"type": "move", "value": "x"}, size, when="manual"))
    assert [p for p in engine.plan() if p.rule["action"]["type"] == "move"] == []


def test_notify_does_not_block_a_move(tmp_path, monkeypatch):
    engine, folder, sent, _ = _engine(tmp_path, monkeypatch)
    _old(folder / "a.txt")
    engine.add_rule(_rule(folder, {"type": "notify", "value": ""}))
    engine.add_rule(_rule(folder, {"type": "move", "value": "done"}))
    plans = engine.plan()
    assert sorted(p.rule["action"]["type"] for p in plans) == ["move", "notify"]


def test_permissions_then_next_rule(tmp_path, monkeypatch):
    engine, folder, _, _ = _engine(tmp_path, monkeypatch)
    path = _old(folder / "a.sh")
    path.chmod(0o644)
    engine.add_rule(_rule(folder, {"type": "chmod", "value": "+x"}, when="manual"))
    engine.add_rule(_rule(folder, {"type": "move", "value": "done"}, when="manual"))
    assert engine.execute(engine.plan()) == (1, 0) and path.stat().st_mode & 0o777 == 0o755
    assert engine.execute(engine.plan()) == (1, 0) and (folder / "done/a.sh").exists()


def test_admin_and_setuid_never_run_by_themselves(tmp_path, monkeypatch):
    from fileitlater import system
    from fileitlater.engine import manual_only
    engine, folder, _, _ = _engine(tmp_path, monkeypatch)
    _old(folder / "a.txt")
    calls = []
    monkeypatch.setattr(system, "as_admin", lambda action, files: calls.append((action["type"], len(files))))
    engine.add_rule(_rule(folder, {"type": "lock", "value": "lock"}))
    engine.store.add_folder(str(folder))
    engine.start_watching(folder)
    engine.tick(time.time() + 100)
    assert calls == [] and engine.plan(watched_only=True) == []
    assert engine.execute(engine.plan()) == (1, 0) and calls == [("lock", 1)]
    assert manual_only({"action": {"type": "chmod", "value": "4755"}})
    assert not manual_only({"action": {"type": "chmod", "value": "600"}})


def test_tidy_and_empty_folders(tmp_path, monkeypatch):
    engine, folder, _, _ = _engine(tmp_path, monkeypatch)
    _old(folder / "My Report.PDF")
    (folder / "empty").mkdir(), (folder / "full").mkdir(), (folder / "outer/inner").mkdir(parents=True)
    _old(folder / "full/x")
    engine.add_rule(_rule(folder, {"type": "tidy", "spaces": "_", "lower": True, "number": True},
                          [{"field": "extension", "op": "is", "value": "pdf"}], when="manual"))
    engine.add_rule(_rule(folder, {"type": "emptydirs"}, [], when="manual", subfolders=True))
    engine.execute(engine.plan())
    assert (folder / "my_report_001.pdf").exists() and not (folder / "empty").exists()
    assert (folder / "full/x").exists() and not (folder / "outer/inner").exists()
    assert [p.source.name for p in engine.plan()] == ["outer"]


def test_command_runs_once_and_names_cannot_inject(tmp_path, monkeypatch):
    from fileitlater import system
    engine, folder, _, _ = _engine(tmp_path, monkeypatch)
    nasty = _old(folder / "a; touch PWNED $(id).txt")
    engine.add_rule(_rule(folder, {"type": "command", "value": "cp {file} {folder}/copy.bak"}, when="manual"))
    assert engine.execute(engine.plan()) == (1, 0)
    assert (folder / "copy.bak").read_text() == "hello" and not (folder / "PWNED").exists() and nasty.exists()
    assert [p for p in engine.plan() if p.source == nasty] == []
    with pytest.raises(ValueError):
        system.command_args('sh -c "cat {file}"', nasty, folder)


def test_content_and_permission_conditions(tmp_path):
    fake = write(tmp_path / "photo.jpg", "just some text")
    now = time.time()
    assert check({"field": "content", "op": "is", "value": "Documents"}, fake, now)
    assert check({"field": "content", "op": "is not", "value": "Images"}, fake, now)
    fake.chmod(0o444)
    assert check({"field": "permission", "op": "is", "value": "read only"}, fake, now)
    assert check({"field": "permission", "op": "is not", "value": "runnable"}, fake, now)


def test_pause_export_import(tmp_path, monkeypatch):
    from fileitlater.transfer import export_rules, import_rules
    monkeypatch.setenv("HOME", str(tmp_path))
    engine, folder, sent, _ = _engine(tmp_path, monkeypatch)
    _old(folder / "a.txt")
    engine.add_rule(_rule(folder, {"type": "move", "value": "done"}))
    engine.store.add_folder(str(folder))
    engine.start_watching(folder)
    engine.store.set_paused(True)
    engine.tick(time.time() + 100)
    assert (folder / "a.txt").exists()
    text = export_rules(engine.store)
    added, skipped = import_rules(engine.store, text)
    assert len(added) == 1 and not skipped and engine.store.rules()[-1]["enabled"] is False
    assert import_rules(engine.store, text.replace('"move"', '"format-disk"'))[0] == []
    with pytest.raises(ValueError):
        import_rules(engine.store, "not json")


def test_inotify_wakes_on_new_file(tmp_path):
    from fileitlater.inotify import Watcher
    (tmp_path / "data").mkdir(), (tmp_path / "w").mkdir()
    watcher = Watcher()
    watcher.sync({str(tmp_path / "w")}, str(tmp_path / "data/x.poke"))
    write(tmp_path / "data/unrelated", "x")
    assert not watcher.wait(1)
    write(tmp_path / "w/new", "x")
    assert watcher.wait(3)
    write(tmp_path / "data/x.poke", "x")
    assert watcher.wait(3)
    watcher.close()


def test_every_ready_made_rule_works(tmp_path, monkeypatch):
    from fileitlater.transfer import TEMPLATES
    for key, rules in TEMPLATES.items():
        for rule in rules:
            assert all(str(c["value"]).strip() for c in rule["conditions"]), key
    engine, folder, _, _ = _engine(tmp_path, monkeypatch)
    _old(folder / "My File.txt")
    engine.add_rule({**TEMPLATES["Tidy file names"][0], "folder": str(folder), "enabled": True})
    engine.execute(engine.plan())
    assert (folder / "My_File.txt").exists()
