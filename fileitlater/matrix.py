"""Every condition, action, option and schedule, one case each. Run by `fileitlater selftest`."""
import grp
import io
import itertools
import os
import stat
import tarfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

from . import rules, system
from .engine import Engine, manual_only
from .store import Store

OLD = 1_600_000_000  # 13 September 2020
ANY = [{"field": "name", "op": "contains", "value": "."}]
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c4944415408d763f8"
                    "cfc000000301010018dd8db00000000049454e44ae426082")


class Lab:
    """Fresh folders and rules on a private database."""

    def __init__(self, root: Path):
        self.root = root
        self.count = 0
        self.store = Store(root / "matrix-data" / "m.db")
        self.engine = Engine(self.store)

    def folder(self, *files, age_from=OLD) -> Path:
        self.count += 1
        base = self.root / f"m{self.count}"
        base.mkdir()
        for name in files:
            self.file(base / name, f"test {name}", age_from)
        return base

    @staticmethod
    def file(path: Path, data="x", mtime=OLD, mode=None) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        if mtime:
            os.utime(path, (mtime, mtime))
        if mode is not None:
            path.chmod(mode)
        return path

    def rule(self, base, action, conditions=None, when=None, **extra) -> int:
        self.count += 1
        body = {"folder": str(base), "name": f"m{self.count} {action['type']}", "match": "all", "subfolders": False,
                "enabled": True, "action": action, "conditions": ANY if conditions is None else conditions,
                "when": {"type": "manual", "every": 1, "unit": "days", "weekday": 0, "time": "09:00", **(when or {})},
                **extra}
        return self.engine.add_rule(body)

    def apply(self, rule_id, done=None, failed=0):
        result = self.engine.execute(self.engine.plan({rule_id}))
        errors = [row[6] for row in self.store.activity(3) if row[6]]
        if result[1] != failed or (done is not None and result[0] != done):
            raise AssertionError(f"done/failed {result}, wanted {done}/{failed} {errors[:1]}")

    def run(self, action, files=("a.txt",), done=None, **kw) -> Path:
        base = self.folder(*files)
        self.apply(self.rule(base, action, **kw), done)
        return base


def tree(base: Path) -> set:
    return {str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()}


def expect(base: Path, *files):
    assert tree(base) == set(files), f"found {sorted(tree(base))}, wanted {sorted(files)}"


def equals(got, wanted):
    assert got == wanted, f"got {got!r}, wanted {wanted!r}"


def cond(field, op, value, unit="MB"):
    return {"field": field, "op": op, "value": str(value), "unit": unit}


# ---- conditions ----
def condition_cases(lab: Lab):
    base = lab.folder()
    now = time.time()

    def yes_no(label, condition, yes, no, folder=(0, 0)):
        def test():
            for path in yes:
                assert rules.check(condition, path, now, folder), f"should match {path.name}"
            for path in no:
                assert not rules.check(condition, path, now, folder), f"should not match {path.name}"
        return label, test

    report = lab.file(base / "Report_2024.PDF", "%PDF-1.4\n%%EOF\n")
    photo = lab.file(base / "holiday.jpg", "plain words")
    bare = lab.file(base / "README", "text")
    for op, value, yes, no in (("starts with", "report", report, photo), ("contains", "_20", report, photo),
                               ("ends with", ".jpg", photo, report)):
        yield yes_no(f"name {op}", cond("name", op, value), [yes], [no])
    yield yes_no("extension is", cond("extension", "is", "pdf"), [report], [photo, bare])
    yield yes_no("extension is, a list with dots", cond("extension", "is", ".PDF, jpg"), [report, photo], [bare])
    yield yes_no("extension is not", cond("extension", "is not", "pdf"), [photo, bare], [report])

    samples = {"Images": "a.PNG", "Videos": "a.mkv", "Music": "a.flac", "Documents": "a.docx",
               "Archives": "a.7z", "Installers": "a.AppImage", "Other": "a.qqq"}
    paths = {group: lab.file(base / "groups" / name) for group, name in samples.items()}
    for group, path in paths.items():
        others = [p for g, p in paths.items() if g != group]
        yield yes_no(f"file group is {group}", cond("type", "is", group), [path], others)
        yield yes_no(f"file group is not {group}", cond("type", "is not", group), others, [path])

    sizes = {name: base / "sizes" / name for name in ("small", "exact", "big")}
    for unit, factor in rules.UNITS.items():
        def make(unit=unit, factor=factor):
            for name, size in (("small", factor // 2), ("exact", factor), ("big", factor * 3)):
                path = lab.file(base / "sizes" / f"{unit}-{name}", b"")
                os.truncate(path, size)  # takes no real space
            sizes = {n: base / "sizes" / f"{unit}-{n}" for n in ("small", "exact", "big")}
            for op, matching in (("bigger than", ["big"]), ("smaller than", ["small"]), ("equal to", ["exact"])):
                for name, path in sizes.items():
                    got = rules.check(cond("size", op, 1, unit), path, now)
                    assert got == (name in matching), f"{name} {op} 1 {unit} gave {got}"
        yield f"size bigger, smaller, equal ({unit})", make

    ages = {days: lab.file(base / "ages" / f"{days}d", "x", now - days * 86400 - 60) for days in (0, 10, 400)}
    yield yes_no("age older than", cond("age (days)", "older than", 9), [ages[10], ages[400]], [ages[0]])
    yield yes_no("age newer than", cond("age (days)", "newer than", 9), [ages[0]], [ages[10], ages[400]])

    for field, stats in (("folder files", (5, 0)), ("folder size", (0, 5_000_000))):
        greater = "greater than" if field == "folder files" else "bigger than"
        for op, low, high in ((greater, 4, 6), ("smaller than", 6, 4)):
            def test(field=field, op=op, stats=stats, low=low, high=high):
                assert rules.check(cond(field, op, low), report, now, stats)
                assert not rules.check(cond(field, op, high), report, now, stats)
            yield f"{field} {op}", test
        def test(field=field, stats=stats):
            assert rules.check(cond(field, "equal to", 5), report, now, stats)
            assert not rules.check(cond(field, "equal to", 7), report, now, stats)
        yield f"{field} equal to", test

    real = {"Images": lab.file(base / "real/picture.txt", PNG),
            "Videos": lab.file(base / "real/video.txt", b"\0\0\0\x18ftypmp42\0\0\0\0mp42isom" + bytes(500)),
            "Music": lab.file(base / "real/sound.txt", b"RIFF\x24\0\0\0WAVEfmt \x10\0\0\0\x01\0\x01\0"
                              b"\x40\x1f\0\0\x40\x1f\0\0\x01\0\x08\0data\0\0\0\0"),
            "Documents": lab.file(base / "real/document.bin", "%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n"),
            "Archives": base / "real/archive.txt",
            "Programs and scripts": lab.file(base / "real/script.txt", "#!/bin/sh\necho hi\n"),
            "Other": lab.file(base / "real/noise.txt", b"\x00\x01\x02\x03" * 300)}
    with zipfile.ZipFile(real["Archives"], "w") as z:
        z.writestr("inside", "x")
    for kind in system.CONTENT:
        path = real[kind]
        yield yes_no(f"real file type is {kind}", cond("content", "is", kind), [path],
                     [p for k, p in real.items() if k != kind])
        yield yes_no(f"real file type is not {kind}", cond("content", "is not", kind),
                     [p for k, p in real.items() if k != kind], [path])

    perms = {name: lab.file(base / "perms" / name, mode=mode) for name, mode in
             (("plain", 0o644), ("runnable", 0o755), ("readonly", 0o444), ("private", 0o600), ("open", 0o666))}
    for what, matching in (("runnable", ["runnable"]), ("read only", ["readonly"]), ("private", ["private"]),
                           ("writable by others", ["open"]), ("locked", [])):
        yes = [perms[n] for n in matching]
        no = [p for n, p in perms.items() if n not in matching]
        yield yes_no(f"permission is {what}", cond("permission", "is", what), yes, no)
        yield yes_no(f"permission is not {what}", cond("permission", "is not", what), no, yes)

    for mode, table in (("all", (True, False, False, False)), ("any", (True, True, True, False)),
                        ("none", (False, False, False, True))):
        def test(mode=mode, table=table):
            a, b = cond("name", "starts with", "a"), cond("name", "ends with", "z")
            for name, wanted in zip(("a_z", "a_b", "b_z", "b_b"), table):
                got = rules.matches({"match": mode, "conditions": [a, b]}, lab.file(base / "match" / name))
                assert got == wanted, f"{mode} on {name} gave {got}"
        yield f"match {mode} of two conditions", test

    for field in rules.FIELD_OPS:
        def test(field=field):
            assert not rules.check(cond(field, rules.FIELD_OPS[field][0], "  "), report, now)
        yield f"an empty {field} value matches nothing", test

    def no_conditions():
        assert not rules.matches({"match": "all", "conditions": []}, report)
    yield "a rule without conditions matches nothing", no_conditions


# ---- actions ----
def action_cases(lab: Lab):
    def move_to(value_of, wanted):
        def test():
            base = lab.folder("a.txt")
            other = lab.folder()
            lab.apply(lab.rule(base, {"type": "move", "value": value_of(other)}), 1)
            assert (wanted(base, other) / "a.txt").read_text() == "test a.txt" and not (base / "a.txt").exists()
        return test

    yield "move into a folder inside", move_to(lambda o: "out/deeper", lambda b, o: b / "out/deeper")
    yield "move to a full path", move_to(lambda o: str(o), lambda b, o: o)

    def never_overwrites():
        base = lab.folder("a.txt", "out/a.txt", "out/a (1).txt")
        lab.apply(lab.rule(base, {"type": "move", "value": "out"}), 1)
        expect(base, "out/a.txt", "out/a (1).txt", "out/a (2).txt")
    yield "move never overwrites", never_overwrites

    def odd_names():
        names = ("with spaces.txt", "ünïcode ☕.txt", "-dash.txt", "quote's \"x\".txt", "semi;colon $(x).txt",
                 "L" * 200 + ".txt")
        base = lab.run({"type": "move", "value": "out"}, names, done=len(names))
        expect(base, *(f"out/{n}" for n in names))
    yield "move odd and very long names", odd_names

    def copy_once():
        base = lab.folder("a.txt")
        rule_id = lab.rule(base, {"type": "copy", "value": "out"})
        lab.apply(rule_id, 1)
        lab.apply(rule_id, 0)
        expect(base, "a.txt", "out/a.txt")
        assert (base / "out/a.txt").stat().st_mtime == OLD
    yield "copy once, keeping the date", copy_once

    for template, wanted in (("{date}_{name}{ext}", "2020-09-13_a.txt"), ("{name}_old{ext}", "a_old.txt"),
                             ("fixed{ext}", "fixed.txt"), ("{name}-{date}{ext}", "a-2020-09-13.txt")):
        def test(template=template, wanted=wanted):
            base = lab.folder("a.txt")
            rule_id = lab.rule(base, {"type": "rename", "value": template})
            lab.apply(rule_id, 1)
            expect(base, wanted)
            lab.apply(rule_id, 0)
        yield f"rename {template}", test

    def rename_refuses_path():
        base = lab.folder("a.txt")
        rule_id = lab.rule(base, {"type": "rename", "value": "../{name}"})
        lab.apply(rule_id, 0)
        expect(base, "a.txt")
    yield "rename cannot leave the folder", rename_refuses_path

    for by, files, wanted in (("type", ("a.jpg", "b.mp3", "c.zzz"), ("Images/a.jpg", "Music/b.mp3", "Other/c.zzz")),
                              ("extension", ("a.JPG", "b.mp3"), ("jpg/a.JPG", "mp3/b.mp3")),
                              ("month", ("a.txt",), ("2020-09/a.txt",))):
        def test(by=by, files=files, wanted=wanted):
            base = lab.folder(*files)
            rule_id = lab.rule(base, {"type": "sort", "value": ".", "by": by})
            lab.apply(rule_id, len(files))
            expect(base, *wanted)
            lab.apply(rule_id, 0)
        yield f"sort by {by}", test

    def names_in(path: Path, password=None) -> set:
        if path.name.endswith(".tar.gz"):
            with tarfile.open(path) as t:
                return set(t.getnames())
        if password:
            import pyzipper
            with pyzipper.AESZipFile(path) as z:
                z.setpassword(password.encode())
                assert z.testzip() is None
                return set(z.namelist())
        with zipfile.ZipFile(path) as z:
            return set(z.namelist())

    for form, together, original in itertools.product(("zip", "tar.gz"), (False, True), ("keep", "trash")):
        def test(form=form, together=together, original=original):
            base = lab.folder("a.txt", "b.txt")
            action = {"type": "compress", "value": "packed", "format": form, "together": together,
                      "original": original}
            lab.apply(lab.rule(base, action), 1 if together else 2)
            made = sorted((base / "packed").iterdir())
            equals(len(made), 1 if together else 2)
            equals(set().union(*(names_in(p) for p in made)), {"a.txt", "b.txt"})
            equals((base / "a.txt").exists(), original == "keep")
            mask = os.umask(0)
            os.umask(mask)
            equals(oct(stat.S_IMODE(made[0].stat().st_mode)), oct(0o666 & ~mask))
        yield f"compress {form}, {'all in one' if together else 'each file'}, {original} original", test

    for ending in ("zip", "tar", "tar.gz", "tgz", "tar.xz", "tar.bz2"):
        for original in ("keep", "trash"):
            def test(ending=ending, original=original):
                base = lab.folder()
                archive_path = base / f"pack.{ending}"
                if ending == "zip":
                    with zipfile.ZipFile(archive_path, "w") as z:
                        z.writestr("d/inner.txt", "hello")
                else:
                    mode = {"tar": "w", "tar.gz": "w:gz", "tgz": "w:gz", "tar.xz": "w:xz", "tar.bz2": "w:bz2"}[ending]
                    with tarfile.open(archive_path, mode) as t:
                        info = tarfile.TarInfo("d/inner.txt")
                        info.size = 5
                        t.addfile(info, io.BytesIO(b"hello"))
                lab.apply(lab.rule(base, {"type": "extract", "value": "out", "original": original}), 1)
                equals((base / "out/pack/d/inner.txt").read_text(), "hello")
                equals(archive_path.exists(), original == "keep")
                mask = os.umask(0)
                os.umask(mask)
                equals(oct(stat.S_IMODE((base / "out/pack").stat().st_mode)), oct(0o777 & ~mask))
            yield f"extract {ending}, {original} original", test

    def unsafe(kind):
        def test():
            base = lab.folder()
            if kind == "link":
                with tarfile.open(base / "bad.tar", "w") as t:
                    info = tarfile.TarInfo("link")
                    info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
                    t.addfile(info)
            else:
                with zipfile.ZipFile(base / "bad.zip", "w") as z:
                    z.writestr("../escape" if kind == "parent" else "/tmp/absolute", "x")
            lab.apply(lab.rule(base, {"type": "extract", "value": "out", "original": "keep"}), 0, failed=1)
            assert not (base / "escape").exists() and not list((base / "out").iterdir())
        return test
    for kind in ("parent", "absolute", "link"):
        yield f"extract refuses a {kind} path", unsafe(kind)

    def trash():
        base = lab.run({"type": "trash"}, ("fileitlater-selftest-trash.txt",), done=1)
        expect(base)
    yield "send to Trash", trash

    for spaces, lower, number in itertools.product(("_", "-", "remove", "keep"), (False, True), (False, True)):
        def test(spaces=spaces, lower=lower, number=number):
            base = lab.folder("My  File.TXT")
            rule_id = lab.rule(base, {"type": "tidy", "value": "", "spaces": spaces, "lower": lower,
                                      "number": number})
            stem = "My  File" if spaces == "keep" else "My" + {"_": "_", "-": "-", "remove": ""}[spaces] + "File"
            wanted = (stem.lower() if lower else stem) + ("_001" if number else "") + (".txt" if lower else ".TXT")
            lab.apply(rule_id)
            expect(base, wanted)
            lab.apply(rule_id, 0)
        yield f"tidy: spaces {spaces}, lowercase {lower}, numbers {number}", test

    for value, start, wanted in (("444", 0o644, 0o444), ("600", 0o644, 0o600), ("644", 0o600, 0o644),
                                 ("+x", 0o644, 0o755), ("+x", 0o600, 0o700), ("750", 0o644, 0o750)):
        def test(value=value, start=start, wanted=wanted):
            base = lab.folder()
            path = lab.file(base / "a.sh", mode=start)
            rule_id = lab.rule(base, {"type": "chmod", "value": value})
            lab.apply(rule_id, 1)
            equals(oct(stat.S_IMODE(path.stat().st_mode)), oct(wanted))
            lab.apply(rule_id, 0)
        yield f"permissions {value} on a {start:o} file", test

    def change_group():
        others = [g for g in os.getgroups() if g != os.getgid()]
        if not others:
            from .selftest import Skip
            raise Skip("you belong to one group only")
        name = grp.getgrgid(others[0]).gr_name
        base = lab.folder("a.txt")
        rule_id = lab.rule(base, {"type": "chgrp", "value": name})
        lab.apply(rule_id, 1)
        equals((base / "a.txt").stat().st_gid, others[0])
        lab.apply(rule_id, 0)
    yield "change group", change_group

    def admin():
        for action in ({"type": "chown", "value": "root"}, {"type": "lock", "value": "lock"},
                       {"type": "lock", "value": "unlock"}, {"type": "chmod", "value": "4755"},
                       {"type": "chmod", "value": "2755"}):
            assert manual_only({"action": action}), f"{action} may run by itself"
    yield "owner, lock and setuid never run by themselves", admin

    def command(template, wanted):
        def test():
            base = lab.folder("a b.txt")
            lab.apply(lab.rule(base, {"type": "command", "value": template}), 1)
            assert (base / wanted).exists(), f"no {wanted}: {sorted(tree(base))}"
        return test
    yield "command with {file}", command("cp {file} {file}.bak", "a b.txt.bak")
    yield "command with {name} and {folder}", command("cp {name} {folder}/copy-{name}", "copy-a b.txt")
    yield "command with {ext}", command("cp {file} made{ext}", "made.txt")

    def command_fails():
        base = lab.folder("a.txt")
        rule_id = lab.rule(base, {"type": "command", "value": "false"})
        lab.apply(rule_id, 0, failed=1)
        lab.apply(rule_id, 0)  # not repeated over and over
    yield "a failing command is recorded once", command_fails

    for bad in ("", 'sh -c "echo {file}"', 'cp "unclosed'):
        def test(bad=bad):
            try:
                system.command_args(bad, Path("/tmp/x"), Path("/tmp"))
            except ValueError:
                return
            raise AssertionError("accepted")
        yield f"command refused: {bad or 'empty'}", test

    for deep in (False, True):
        def test(deep=deep):
            base = lab.folder("kept/file.txt")
            (base / "empty").mkdir()
            (base / "kept/inner-empty").mkdir()
            lab.apply(lab.rule(base, {"type": "emptydirs"}, [], subfolders=deep), 2 if deep else 1)
            assert not (base / "empty").exists() and (base / "kept").exists()
            equals((base / "kept/inner-empty").exists(), not deep)
        yield f"delete empty folders, subfolders {deep}", test


# ---- what is left alone, and which rule wins ----
def safety_cases(lab: Lab):
    def left_alone():
        base = lab.folder(".hidden.txt", "a.part", "b.crdownload", "c.tmp", "d.download", "e.partial",
                          "project/.git/config", "project/code.txt", ".secret/x.txt", "normal.txt")
        os.symlink(base / "normal.txt", base / "link.txt")
        lab.apply(lab.rule(base, {"type": "move", "value": "out"}, subfolders=True), 1)
        assert (base / "out/normal.txt").exists() and (base / "link.txt").is_symlink()
        assert (base / "project/code.txt").exists() and (base / ".secret/x.txt").exists()
    yield "hidden files, links, unfinished downloads and code projects are left alone", left_alone

    def subfolders():
        for deep, moved in ((False, 1), (True, 3)):
            base = lab.folder("top.log", "a/mid.log", "a/b/deep.log")
            lab.apply(lab.rule(base, {"type": "move", "value": "out"}, subfolders=deep), moved)
    yield "subfolders only when ticked", subfolders

    def first_wins():
        base = lab.folder("a.txt")
        first = lab.rule(base, {"type": "move", "value": "one"}, position=1)
        lab.rule(base, {"type": "move", "value": "two"})
        lab.engine.execute(lab.engine.plan(scope=base))
        rows = [r for r in lab.store.rules() if r["folder"] == str(base)]
        expect(base, f"{rows[0]['action']['value']}/a.txt")
        assert first
    yield "the first rule wins", first_wins

    def closest_wins():
        base = lab.folder("sub/a.txt")
        lab.rule(base, {"type": "move", "value": str(base / "outer")}, subfolders=True)
        lab.rule(base / "sub", {"type": "move", "value": str(base / "inner")})
        lab.engine.execute(lab.engine.plan(scope=base))
        expect(base, "inner/a.txt")
    yield "a folder's own rule beats an inherited one", closest_wins

    def disabled():
        base = lab.folder("a.txt")
        lab.apply(lab.rule(base, {"type": "move", "value": "out"}, enabled=False), 0)
        expect(base, "a.txt")
    yield "a rule that is off does nothing", disabled

    def missing_folder():
        lab.rule(lab.root / "not-there", {"type": "move", "value": "out"})
        lab.engine.plan()
    yield "a rule for a missing folder is skipped", missing_folder


# ---- schedules ----
def stamp(*parts) -> float:
    return datetime(*parts).timestamp()


def schedule_cases(lab: Lab):
    def next_is(when, after, wanted):
        def test():
            got = rules.next_run({"every": 1, "unit": "days", "weekday": 0, "time": "09:00", **when}, after)
            equals(got and str(datetime.fromtimestamp(got)), wanted and str(datetime.fromtimestamp(wanted)))
        return test

    start = stamp(2027, 1, 31, 10, 30)  # a Sunday
    for kind in ("watch", "manual", "mount"):
        yield f"{kind} has no timer", next_is({"type": kind}, start, None)
    for unit, every, wanted in (("seconds", 30, start + 30), ("seconds", 1, start + 5), ("minutes", 5, start + 300),
                                ("hours", 2, start + 7200), ("days", 3, start + 3 * 86400),
                                ("weeks", 2, start + 14 * 86400), ("months", 1, stamp(2027, 2, 28, 10, 30)),
                                ("months", 13, stamp(2028, 2, 29, 10, 30))):
        for kind in ("interval", "once_after"):
            yield f"{kind} {every} {unit}", next_is({"type": kind, "every": every, "unit": unit}, start, wanted)
    yield "daily, later today", next_is({"type": "daily", "time": "23:15"}, start, stamp(2027, 1, 31, 23, 15))
    yield "daily, tomorrow", next_is({"type": "daily", "time": "09:00"}, start, stamp(2027, 2, 1, 9, 0))
    for weekday, name in enumerate("Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()):
        day = stamp(2027, 2, 1 + weekday, 9, 0) if weekday < 6 else stamp(2027, 2, 7, 9, 0)
        yield f"weekly on {name}", next_is({"type": "weekly", "weekday": weekday}, start, day)
    for after, wanted in ((stamp(2027, 2, 3, 0, 0), stamp(2027, 2, 28, 9, 0)),
                          (stamp(2028, 2, 3, 0, 0), stamp(2028, 2, 29, 9, 0)),
                          (stamp(2027, 1, 31, 10, 0), stamp(2027, 2, 28, 9, 0)),
                          (stamp(2027, 12, 31, 10, 0), stamp(2028, 1, 31, 9, 0))):
        yield f"end of month after {datetime.fromtimestamp(after):%d %b %Y}", next_is(
            {"type": "month_end"}, after, wanted)

    # the background engine, with the clock moved forward
    timed = {"every 5 seconds": {"type": "interval", "every": 5, "unit": "seconds"},
             "every 2 months": {"type": "interval", "every": 2, "unit": "months"},
             "once after 1 hour": {"type": "once_after", "every": 1, "unit": "hours"},
             "daily": {"type": "daily"}, "weekly": {"type": "weekly", "weekday": 3},
             "at month end": {"type": "month_end"}}
    for label, when in timed.items():
        def test(when=when):
            base = lab.folder("a.txt")
            rule_id = lab.rule(base, {"type": "move", "value": "out"}, when=when)
            lab.engine.start_watching(base)
            time.sleep(0)
            due = next(r for r in lab.store.rules() if r["id"] == rule_id)["next_run"]
            lab.engine.tick(due - 1)
            expect(base, "a.txt")
            wait_until_settled(base / "a.txt")
            lab.engine.tick(due + 1)
            expect(base, "out/a.txt")
            later = next(r for r in lab.store.rules() if r["id"] == rule_id)["next_run"]
            if when["type"] == "once_after":
                assert later is None, "it would run again"
            else:
                assert later > due, "no next time was set"
        yield f"the engine runs a rule {label}", test

    def always():
        base = lab.folder("a.txt")
        lab.rule(base, {"type": "move", "value": "out"}, when={"type": "watch"})
        lab.engine.tick()
        expect(base, "a.txt")  # not watched yet
        lab.engine.start_watching(base)
        wait_until_settled(base / "a.txt")
        lab.engine.tick()
        expect(base, "out/a.txt")
        lab.engine.stop_watching(base)
        lab.file(base / "b.txt")
        wait_until_settled(base / "b.txt")
        lab.engine.tick()
        expect(base, "out/a.txt", "b.txt")
    yield "Always: only after Start, and not after Stop", always

    def manual_never():
        base = lab.folder("a.txt")
        lab.rule(base, {"type": "move", "value": "out"})
        lab.engine.start_watching(base)
        wait_until_settled(base / "a.txt")
        lab.engine.tick(time.time() + 10 ** 8)
        expect(base, "a.txt")
    yield "Only when I ask: the engine never runs it", manual_never

    def pause():
        base = lab.folder("a.txt")
        lab.rule(base, {"type": "move", "value": "out"}, when={"type": "watch"})
        lab.engine.start_watching(base)
        wait_until_settled(base / "a.txt")
        lab.store.set_paused(True)
        lab.engine.tick()
        expect(base, "a.txt")
        lab.store.set_paused(False)
        lab.engine.tick()
        expect(base, "out/a.txt")
    yield "Pause all stops everything until resumed", pause

    def choices():
        base = lab.folder("on/a.txt", "off/b.txt")
        lab.rule(base, {"type": "move", "value": str(base / "out")}, when={"type": "watch"}, subfolders=True)
        lab.engine.start_watching(base)
        lab.engine.stop_watching(base / "off")
        wait_until_settled(base / "on/a.txt")
        lab.engine.tick()
        expect(base, "out/a.txt", "off/b.txt")
    yield "Stop on a subfolder keeps it out", choices


def wait_until_settled(path: Path):
    """Automatic rules leave a file alone until it has been quiet for 5 seconds."""
    left = path.stat().st_ctime + 5.1 - time.time()
    if left > 0:
        time.sleep(left)


GROUPS = (("Every condition", condition_cases), ("Every action and option", action_cases),
          ("What is left alone, and which rule wins", safety_cases),
          ("Every schedule (takes about a minute)", schedule_cases))
