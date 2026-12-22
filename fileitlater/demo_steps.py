"""What the demo does, screen by screen. `d` is the Demo object."""
import grp
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile

from . import system
from .demo import Skip
from .rules import FIELD_OPS
from .transfer import TEMPLATES


def tree(base):
    return sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file())


def expect(base, *files):
    assert tree(base) == sorted(files), f"found {tree(base)}, wanted {sorted(files)}"


def steps(d):
    yield "Adding folders", adding(d)
    yield "The rule window refuses mistakes", mistakes(d)
    yield "The rule window keeps every choice (save, reopen, compare)", round_trips(d)
    yield "Every action, from button to file", actions(d)
    yield "Managing rules", managing(d)
    yield "Sidebar and dots", sidebar(d)
    yield "Ready-made rules", ready_made(d)
    yield "Watching with the background service", watching(d)
    yield "Activity, export, import, remove, uninstall", the_rest(d)


def adding(d):
    base = d.folder("Start", "a.txt")

    def empty_window():
        assert d.win.title.text() == "Add a folder to begin"
        assert not d.win.new_button.isEnabled() and not d.win.watch_button.isEnabled()

    def refused(path, words):
        def test():
            d.add_folder(path)
            d.message(words)
            assert d.win.tree.topLevelItemCount() == 0
        return test

    def browse():
        d.chosen = str(base)
        d.click("Browse")
        assert d.win.path_edit.text() == str(base)

    def add():
        d.click("+ Add folder")
        assert d.win.selected == base and d.win.title.text() == "Start"

    yield "an empty window asks for a folder", empty_window
    yield "a folder that does not exist is refused", refused("/nowhere/at/all", "no folder")
    yield "a system folder is refused", refused("/etc", "off limits")
    d.folder(".secretplace")
    yield "a hidden folder is refused", refused(d.home / ".secretplace", "off limits")
    yield "Browse fills in the path", browse
    yield "Add folder shows it in the sidebar", add


def mistakes(d):
    base = d.home / "Start"

    def refuses(words, name="x", **spec):
        def test():
            before = len(d.store.rules())
            dialog = d.open_rule(base)
            d.fill(dialog, name, **spec)
            d.answers.append(True)
            d.save(dialog)
            d.message(words)
            assert dialog.isVisible() and len(d.store.rules()) == before
        return test

    ok = {"value": "out"}
    yield "no name", refuses("name", name="", **ok)
    yield "condition without a value", refuses("needs a value", conditions=[("name", "contains", "")], **ok)
    for field in ("size", "age (days)", "folder size", "folder files"):
        op = FIELD_OPS[field][0]
        yield f"{field} that is not a number", refuses("needs a number", conditions=[(field, op, "lots")], **ok)
    yield "no destination", refuses("destination", value="")
    yield "a / in a new name", refuses("cannot contain", action="rename", value="a/b")
    yield "a broken command", refuses("check the command", action="command", value='cp "oops')
    yield "two different passwords", refuses("not the same", action="compress", value="out", password="one",
                                             repeat="two")
    yield "an empty password", refuses("type a password", action="compress", value="out", password="")
    yield "drive trigger on a normal folder", refuses("removable drive", when="mount", **ok)

    def duplicate():
        d.new_rule(base, "Taken", value="out")
        dialog = d.open_rule(base)
        d.fill(dialog, "Taken", value="out")
        d.save(dialog)
        d.message("already has that name")

    def cancel():
        before = len(d.store.rules())
        dialog = d.open_rule(base)
        d.fill(dialog, "never", value="out")
        d.click("Cancel", dialog)
        assert not dialog.isVisible() and len(d.store.rules()) == before

    def admin_is_manual():
        dialog = d.open_rule(base)
        d.fill(dialog, "x", action="move", value="out", when="watch")
        dialog.action.setCurrentText("Lock or unlock (admin)")
        d.wait()
        assert not dialog.when.isEnabled() and dialog.when.currentText() == "Only when I ask"
        dialog.action.setCurrentText("Move to")
        d.wait()
        assert dialog.when.isEnabled() and dialog.when.currentText().startswith("Always")

    yield "a name that is already used", duplicate
    yield "Cancel saves nothing", cancel
    yield "admin actions are forced to Only when I ask", admin_is_manual


def round_trips(d):
    base = d.folder("Choices", "a.txt")
    d.add_folder(base)

    def trip(**spec):
        def test():
            d.new_rule(base, "trip", **spec)
            saved = d.rule("trip")
            d.card_button("trip", "Edit")
            again = d.win.dialog.data()
            for key in ("name", "match", "conditions", "action", "when", "subfolders"):
                got, was = again[key], saved[key]
                if key == "conditions":
                    got = [(c["field"], c["op"], c["value"]) for c in got]
                    was = [(c["field"], c["op"], c["value"]) for c in was]
                assert got == was, f"{key} changed: {was} became {got}"
            for c, wanted in zip(saved["conditions"], spec.get("conditions", [])):
                assert c["value"] == str(wanted[2]), f"saved {c['value']}, typed {wanted[2]}"
            d.click("Cancel", d.win.dialog)
            d.store.delete_rule(saved["id"])
            d.win.refresh_panel()
        return test

    numbers = ("size", "age (days)", "folder size", "folder files")
    for field, ops in FIELD_OPS.items():
        if field == "size (MB)":
            continue
        for op in ops:
            if field == "type":
                values = ("Images", "Other")
            elif field == "content":
                values = (system.CONTENT[0], system.CONTENT[-1])
            elif field == "permission":
                values = (system.PERMISSIONS[0], system.PERMISSIONS[-1])
            else:
                values = ("7" if field in numbers else "abc",)
            for value in values:
                unit = ("GB",) if "size" in field else ()
                yield f"condition: {field} {op} {value}", trip(value="out", conditions=[(field, op, value, *unit)])
    three = [("name", "starts with", "a"), ("extension", "is", "txt"), ("size", "smaller than", "5", "KB")]
    for match in ("all", "any", "none"):
        yield f"three conditions, match {match}", trip(value="out", match=match, conditions=three)
    for by in ("type", "extension", "month"):
        yield f"sort {by}", trip(action="sort", value=".", by=by)
    for form, together, original in (("zip", True, "trash"), ("tar.gz", False, "keep")):
        yield f"compress {form}", trip(action="compress", value="out", format=form, together=together,
                                       original=original)
    yield "extract, trash the original", trip(action="extract", value="out", original="trash")
    yield "trash", trip(action="trash")
    yield "notify", trip(action="notify", value="look here")
    for preset in system.PRESETS:
        yield f"permissions: {preset}", trip(action="chmod", preset=preset)
    yield "permissions: custom 750", trip(action="chmod", preset="Custom", mode="750")
    yield "permissions: setuid asks first", trip(action="chmod", preset="Custom", mode="4755", when="manual")
    for spaces in ("_", "-", "remove", "keep"):
        yield f"tidy names: {spaces}", trip(action="tidy", spaces=spaces, lower=True, number=True)
    yield "change group", trip(action="chgrp", group=system.my_groups()[-1])
    yield "change owner", trip(action="chown", owner="root")
    for mode in ("lock", "unlock"):
        yield f"{mode} a file", trip(action="lock", lock=mode)
    yield "run a command", trip(action="command", value="gzip -k {file}")
    yield "delete empty folders", trip(action="emptydirs", subfolders=True)
    yield "when: Always", trip(value="out", when="watch")
    yield "when: Every 45 minutes", trip(value="out", when="interval", every=45, unit="minutes")
    yield "when: Once, after 3 weeks", trip(value="out", when="once_after", every=3, unit="weeks")
    yield "when: Daily", trip(value="out", when="daily", time="07:45")
    yield "when: Weekly", trip(value="out", when="weekly", weekday=4, time="18:30")
    yield "when: End of month", trip(value="out", when="month_end", time="23:00")
    yield "when: Only when I ask", trip(value="out", when="manual")
    yield "subfolders ticked", trip(value="out", subfolders=True)


def actions(d):
    def action(name, files, check, age=None, **spec):
        def test():
            base = d.folder(f"Act/{name}", *files, age=age)
            d.add_folder(base)
            d.new_rule(base, name, **spec)
            d.file_now(base)
            assert "0 failed" in d.win.status.text(), f"{d.win.status.text()} {d.store.activity(1)[0][6]}"
            check(base)
        return test

    yield "Move", action("move", ["invoice.pdf", "keep.txt"],
                         lambda b: expect(b, "Invoices/invoice.pdf", "keep.txt"),
                         value="Invoices", conditions=[("name", "starts with", "invoice")])
    yield "Copy", action("copy", ["a.txt"], lambda b: expect(b, "a.txt", "Backup/a.txt"),
                         action="copy", value="Backup")
    yield "Rename", action("rename", ["a.txt"], lambda b: expect(b, "old_a.txt"), action="rename",
                           value="old_{name}{ext}")
    yield "Sort into folders", action("sort", ["a.jpg", "b.pdf"],
                                      lambda b: expect(b, "Images/a.jpg", "Documents/b.pdf"),
                                      action="sort", value=".", by="type")
    yield "Tidy names", action("tidy", ["My Photo.JPG"], lambda b: expect(b, "my_photo.jpg"), action="tidy",
                               spaces="_", lower=True)

    def zipped(b):
        with zipfile.ZipFile(next((b / "out").iterdir())) as z:
            assert sorted(z.namelist()) == ["a.txt", "b.txt"]

    yield "Compress", action("compress", ["a.txt", "b.txt"], zipped, action="compress", value="out",
                             format="zip", together=True)

    def secret(b):
        import pyzipper
        with pyzipper.AESZipFile(next((b / "out").iterdir())) as z:
            try:
                z.read("a.txt")
                raise AssertionError("it opened without a password")
            except RuntimeError:
                pass
            z.setpassword(b"demo-pass")
            assert z.read("a.txt") == b"demo a.txt\n"

    yield "Compress with a password", action("password", ["a.txt"], secret, action="compress", value="out",
                                             password="demo-pass")

    def extract():
        base = d.folder("Act/extract")
        with zipfile.ZipFile(base / "p.zip", "w") as z:
            z.writestr("inner.txt", "hi")
        d.add_folder(base)
        d.new_rule(base, "extract", action="extract", value="out",
                   conditions=[("extension", "is", "zip")])
        d.file_now(base)
        expect(base, "p.zip", "out/p/inner.txt")

    yield "Extract archive", extract

    def trashed(b):
        expect(b)
        assert list((d.home / ".local/share/Trash/files").glob("bye.txt*")), "it is not in the Trash"

    yield "Send to Trash", action("trash", ["bye.txt"], trashed, action="trash")

    def notified():
        base = d.folder("Act/notify", "1.txt", "2.txt", "3.txt")
        d.add_folder(base)
        d.new_rule(base, "notify", action="notify", value="Too full",
                   conditions=[("folder files", "greater than", "2")])
        d.file_now(base)
        row = d.store.activity(1)[0]
        assert "Too full" in (row[4] or "") or "notify-send" in (row[6] or ""), row
        expect(base, "1.txt", "2.txt", "3.txt")

    yield "Notify me", notified

    def private(b):
        assert stat.S_IMODE((b / "a.txt").stat().st_mode) == 0o600

    yield "Change permissions", action("chmod", ["a.txt"], private, action="chmod", preset="Private (600)")

    def group():
        others = [g for g in os.getgroups() if g != os.getgid()]
        if not others:
            raise Skip("you belong to one group only")
        name = grp.getgrgid(others[0]).gr_name

        def check(b):
            assert (b / "a.txt").stat().st_gid == others[0]

        action("chgrp", ["a.txt"], check, action="chgrp", group=name)()

    yield "Change group", group

    def lock():
        if not d.admin:
            raise Skip("needs your password; run: fileitlater demo --admin")
        base = d.folder("Act/lock", "keep-me.txt")
        d.add_folder(base)
        d.new_rule(base, "lock", action="lock", lock="lock")
        try:
            d.file_now(base)
            assert system.locked(base / "keep-me.txt"), d.store.activity(1)[0][6] or "not locked"
        finally:
            if system.locked(base / "keep-me.txt"):
                d.card_button("lock", "Edit")
                d.win.dialog.lock_mode.setCurrentText("unlock")
                d.save(d.win.dialog)
                d.file_now(base)
        assert not system.locked(base / "keep-me.txt"), "still locked"

    yield "Lock and unlock (admin)", lock

    yield "Run a command", action("command", ["a.txt"], lambda b: expect(b, "a.txt", "a.txt.bak"),
                                  action="command", value="cp {file} {file}.bak")

    def empties():
        base = d.folder("Act/empty", "full/x.txt")
        (base / "hollow").mkdir()
        d.add_folder(base)
        d.new_rule(base, "empty", action="emptydirs")
        d.file_now(base)
        assert not (base / "hollow").exists() and (base / "full/x.txt").exists()

    yield "Delete empty folders", empties

    def preview_cancel():
        base = d.folder("Act/cancel", "a.txt")
        d.add_folder(base)
        d.new_rule(base, "cancel", value="out")
        d.click("File it now")
        d.click("Cancel", d.win.dialog)
        expect(base, "a.txt")

    def nothing():
        d.select(d.home / "Act/move")
        d.click("File it now")
        assert "Nothing to file" in d.win.status.text()

    yield "Cancel in the preview moves nothing", preview_cancel
    yield "File it now with nothing to do says so", nothing


def managing(d):
    base = d.folder("Manage", "a.txt")
    d.add_folder(base)

    def two():
        d.new_rule(base, "first", value="one")
        d.new_rule(base, "second", value="two")
        assert d.card_names() == ["first", "second"]

    def move_up():
        d.card_button("second", "Move up")
        assert d.card_names() == ["second", "first"]
        d.file_now(base)
        expect(base, "two/a.txt")

    def off():
        d.file(base / "b.txt")
        d.card_button("second", "Rule on")
        assert d.rule("second")["enabled"] is False
        d.file_now(base)
        expect(base, "two/a.txt", "one/b.txt")
        d.card_button("second", "Rule off")
        assert d.rule("second")["enabled"] is True

    def edit():
        d.card_button("first", "Edit")
        d.win.dialog.name.setText("renamed")
        d.win.dialog.value.setText("three")
        d.save(d.win.dialog)
        assert "renamed" in d.card_names() and d.rule("renamed")["action"]["value"] == "three"

    def delete():
        d.answers.append(False)
        d.card_button("renamed", "Delete")
        assert "renamed" in d.card_names()
        d.card_button("renamed", "Delete")
        assert d.card_names() == ["second"]

    yield "two rules are listed in order", two
    yield "Move up changes which rule wins", move_up
    yield "Rule on / Rule off", off
    yield "Edit changes a rule", edit
    yield "Delete asks first", delete


def sidebar(d):
    base = d.folder("Side", "inner/a.pdf", "inner/b.txt")

    def closed():
        d.add_folder(base)
        assert not d.win.tree.currentItem().isExpanded()
        assert d.dot(base) == "none"

    def yellow():
        d.new_rule(base, "pdfs", value="out", conditions=[("extension", "is", "pdf")], subfolders=True,
                   when="watch")
        assert d.dot(base) == "yellow" and d.dot(base / "inner") == "yellow"
        assert d.dot(base / "inner/a.pdf") == "yellow" and d.dot(base / "inner/b.txt") == "none"

    def start_needs_rule():
        d.select(base / "inner/b.txt")
        assert not d.win.watch_button.isEnabled()

    def belongs():
        d.select(base / "inner/a.pdf")
        assert d.card_names() == ["pdfs"]

    def new_file():
        d.file(base / "appeared.pdf")
        def shown():
            names = [i.data(0, d.Qt.UserRole) for i in d.win.items()]
            return str(base / "appeared.pdf") in names

        d.until(shown, "the new file to show", 10)
        assert d.dot(base / "appeared.pdf") == "yellow"

    yield "folders start closed, with no dot", closed
    yield "a rule gives yellow dots to what it applies to", yellow
    yield "Start is greyed out where no rule applies", start_needs_rule
    yield "a file shows the rules that apply to it", belongs
    yield "new files appear by themselves", new_file


def ready_made(d):
    def template(key, number):
        def test():
            base = d.home / "Downloads" if key == "Clean my Downloads" else d.home / f"Ready/{number}"
            base.mkdir(parents=True)
            d.file(base / "a.txt", age=200)
            if key != "Clean my Downloads":
                d.add_folder(base)
                d.select(base)
            before = len(d.store.rules())
            d.menu_choice = key
            d.click("Ready-made")
            d.until(lambda: len(d.store.rules()) == before + len(TEMPLATES[key]) and d.messages, "the rules", 10)
            d.wait(300)
            assert d.win.selected == base
            assert len(d.card_names()) == len(TEMPLATES[key])
        return test

    for number, key in enumerate(TEMPLATES):
        yield key, template(key, number)


def watching(d):
    base = d.folder("Live")
    inbox, out = base / "inbox", base / "out"
    inbox.mkdir()

    def arrives(name):
        d.file(inbox / name)
        d.until(lambda: (out / name).exists(), f"{name} to be filed")

    def stays(name):
        d.file(inbox / name)
        d.wait(8000)
        assert (inbox / name).exists(), f"{name} was moved"
        (inbox / name).unlink()

    def start():
        d.add_folder(inbox)
        d.new_rule(inbox, "live", value=str(out), when="watch")
        d.answers.append(True)  # "Turn it on now?"
        d.click("Start watching")
        d.until(lambda: d.win.running, "the service to turn on")
        assert d.win.watch_button.text() == "Stop watching" and d.dot(inbox) == "green"
        assert d.win.service_button.text().endswith("on")

    def asks_first():
        d.click("Stop watching")
        d.file(inbox / "waiting.txt")
        d.click("Start watching")
        preview = d.win.dialog
        assert preview.isVisible() and (inbox / "waiting.txt").exists(), "it moved without asking"
        d.click("File 1 now", preview)
        assert (out / "waiting.txt").exists()

    def while_closed():
        d.win.close()
        arrives("closed.txt")
        d.win.show()
        d.wait()

    def pause():
        d.click("Pause all")
        assert d.dot(inbox) == "yellow" and "Paused" in d.win.state.text()
        stays("paused.txt")
        d.click("Resume all")
        assert d.dot(inbox) == "green"

    def stop():
        d.click("Stop watching")
        assert d.dot(inbox) == "yellow"
        stays("stopped.txt")
        d.click("Start watching")

    def in_use():
        path = inbox / "open.txt"
        writer = subprocess.Popen([sys.executable, "-c", "import sys,time; f=open(sys.argv[1],'w'); "
                                   "f.write('x'); f.flush(); print(1, flush=True); time.sleep(120)", str(path)],
                                  stdout=subprocess.PIPE)
        try:
            writer.stdout.readline()
            d.wait(9000)
            assert path.exists(), "it moved while still being written"
        finally:
            writer.kill()
            writer.wait()
        d.until(lambda: (out / "open.txt").exists(), "the closed file to be filed")

    def timed():
        folder = d.folder("Live/timed")
        d.add_folder(folder)
        d.new_rule(folder, "every 5 s", value=str(out), when="interval", every=5, unit="seconds")
        d.click("Start watching")
        d.file(folder / "tick.txt")
        d.until(lambda: (out / "tick.txt").exists(), "the timed rule", 30)

    def service_off():
        d.click(d.win.service_button)
        d.until(lambda: not d.win.running and d.win.service_button.isEnabled(), "the service to turn off")
        assert d.win.service_button.text().endswith("off")
        d.select(inbox)
        assert "service is off" in d.win.state.text()
        stays("off.txt")

    yield "Start watching turns the dot green and the service on", start
    yield "a new file is filed by itself", lambda: arrives("new.txt")
    yield "files already there are previewed first", asks_first
    yield "it keeps working with the window closed", while_closed
    yield "Pause all stops it, Resume all continues", pause
    yield "Stop watching stops it and keeps the rule", stop
    yield "a file still being written is left alone", in_use
    yield "a rule that runs every 5 seconds", timed
    yield "the service button turns it off", service_off


def the_rest(d):
    def activity():
        from PySide6.QtWidgets import QTableWidget
        d.click("Activity")
        assert d.win.activity_page.findChild(QTableWidget).rowCount() > 5
        d.wait(1000)
        d.click("Rules")

    export = d.home / "rules.json"

    def exported():
        d.chosen = str(export)
        d.click("Export")
        data = json.loads(export.read_text())
        assert len(data["rules"]) == len(d.store.rules()) and "demo-pass" not in export.read_text()

    def remove_folder():
        base = d.home / "Manage"
        d.select(base)
        d.answers.append(False)
        d.click("Remove")
        assert str(base) in d.store.folders()
        d.click("Remove")
        assert str(base) not in d.store.folders() and (base / "two/a.txt").exists()

    def imported():
        before = len(d.store.rules())
        d.chosen = str(export)
        d.click("Import")
        d.message("switched off")
        new = d.store.rules()
        assert len(new) > before and sum(not r["enabled"] for r in new) == len(new) - before

    def bad_import():
        d.chosen = str(d.file(d.home / "junk.json", "not rules"))
        d.click("Import")
        d.message("not a FileItLater")

    def uninstall_no():
        d.answers.append(False)
        d.click("Uninstall")
        d.message("remove fileitlater")
        assert d.win.isVisible()

    yield "the Activity page lists what happened", activity
    yield "Export writes every rule, without passwords", exported
    yield "Remove asks, then forgets the folder and keeps your files", remove_folder
    yield "Import brings rules back, switched off", imported
    yield "Import refuses a file that is not an export", bad_import
    yield "Uninstall asks first, and No means no", uninstall_no
