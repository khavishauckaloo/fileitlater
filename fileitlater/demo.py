"""`fileitlater demo`: open the real window and work through the whole app while you watch.

It runs with a temporary home folder, so your rules, files, Trash and services are not touched."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path


def run(fast=False, headless=False, keep=False, admin=False) -> int:
    """Set up the temporary home, then run the demo in a fresh process that lives inside it."""
    from . import service

    real = Path.home()
    home = Path(tempfile.mkdtemp(prefix="fileitlater-demo-", dir=real))
    env = {**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share"),
           "FILEITLATER_DEMO_HOME": str(home)}
    env.pop("XDG_CONFIG_HOME", None)
    if (real / ".Xauthority").exists():
        env.setdefault("XAUTHORITY", str(real / ".Xauthority"))
    if not os.environ.get("FILEITLATER_BIN"):
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    if headless:
        env["QT_QPA_PLATFORM"] = "offscreen"
    flags = [f for f, on in (("--fast", fast), ("--admin", admin)) if on]
    try:
        return subprocess.run(service.command("demo", "--inside", *flags), env=env, cwd=home).returncode
    finally:
        if keep:
            print(f"Demo files kept in {home}")
        else:
            shutil.rmtree(home, ignore_errors=True)


def inside(fast=False, admin=False) -> int:
    home = Path(os.environ.get("FILEITLATER_DEMO_HOME", ""))
    if not home.name.startswith("fileitlater-demo-") or Path.home() != home:
        print("Run this as: fileitlater demo", file=sys.stderr)
        return 2
    return Demo(home, fast, admin).run()


class Skip(Exception):
    pass


class Demo:
    def __init__(self, home: Path, fast: bool, admin: bool):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QPushButton

        from . import gui, service, vault
        from .engine import Engine
        from .store import Store
        from .style import STYLE, prepare_app

        self.Qt, self.QTimer, self.QTest = Qt, QTimer, QTest
        self.QApplication, self.QMenu, self.QMessageBox, self.QPushButton = QApplication, QMenu, QMessageBox, QPushButton
        self.gui, self.home, self.admin = gui, home, admin
        self.delay = 30 if fast else 450
        self.results = {"PASS": 0, "FAIL": 0, "SKIP": 0}
        self.messages, self.answers, self.menu_choice, self.chosen = [], [], None, ""
        self.engine_process = None
        self.log = open(home / "engine.log", "a")

        # the background service is a real engine process, started and stopped by the app's own button
        service.is_running = lambda: self.engine_process is not None and self.engine_process.poll() is None

        def turn_on():
            self.engine_process = subprocess.Popen(service.command("engine"), stdout=self.log, stderr=self.log)
            return ""

        def turn_off():
            self.stop_engine()
            return ""

        service.turn_on, service.turn_off, service.start_tray = turn_on, turn_off, lambda: None
        # file choosers answer with whatever the current step picked
        QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: self.chosen)
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (self.chosen, ""))
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (self.chosen, ""))
        # passwords are kept in memory, never in your keyring
        secrets = {}

        def keyring_call(action, rule_id, *args):
            if action == "set_password":
                secrets[rule_id] = args[0]
            elif action == "delete_password":
                secrets.pop(rule_id, None)
            else:
                return secrets.get(rule_id)

        vault._call = keyring_call

        prepare_app()
        self.app = QApplication.instance() or QApplication(sys.argv)
        self.app.setStyleSheet(STYLE)
        self.app.setQuitOnLastWindowClosed(False)
        self.engine = Engine(Store())
        self.store = self.engine.store
        self.win = gui.Window(self.engine)
        self.win.show()
        self.watch_popups()

    # ---- answering message boxes and menus ----
    def watch_popups(self):
        self.seen = set()

        def look():
            self.QTimer.singleShot(40, look)  # first, because answering may open another box
            popup = self.QApplication.activePopupWidget()
            if isinstance(popup, self.QMenu) and self.menu_choice:
                choice, self.menu_choice = self.menu_choice, None
                action = next(a for a in popup.actions() if a.text() == choice)
                popup.close()
                self.QTimer.singleShot(0, action.trigger)
                return
            box = self.QApplication.activeModalWidget()
            if isinstance(box, self.QMessageBox) and id(box) not in self.seen:
                self.seen.add(id(box))
                self.QTimer.singleShot(self.delay * 2, lambda: self.answer(box))

        look()

    def answer(self, box):
        yes = self.answers.pop(0) if self.answers else True
        self.messages.append(box.text())
        buttons = self.QMessageBox
        wanted = box.button(buttons.Yes if yes else buttons.No) or box.button(buttons.Ok)
        wanted.click()
        self.seen.discard(id(box))

    # ---- driving the window ----
    def wait(self, ms=None):
        self.QTest.qWait(self.delay if ms is None else ms)

    def until(self, test, what, seconds=25):
        end = time.time() + seconds
        while time.time() < end:
            self.wait(100)
            if test():
                return
        raise AssertionError(f"waited {seconds} s for {what}")

    def button(self, parent, text):
        for b in parent.findChildren(self.QPushButton):
            if b.text() == text and b.isVisibleTo(parent):
                return b
        raise AssertionError(f"there is no '{text}' button")

    def click(self, widget_or_text, parent=None):
        widget = self.button(parent or self.win, widget_or_text) if isinstance(widget_or_text, str) else widget_or_text
        assert widget.isEnabled(), f"'{widget.text()}' is greyed out"
        self.QTest.mouseClick(widget, self.Qt.LeftButton)
        self.wait()

    def message(self, part):
        assert any(part.lower() in m.lower() for m in self.messages), f"no message with '{part}': {self.messages[-2:]}"

    def item(self, path: Path):
        """The tree row for a path, opening folders on the way."""
        for top in [self.win.tree.topLevelItem(i) for i in range(self.win.tree.topLevelItemCount())]:
            base = Path(top.data(0, self.Qt.UserRole))
            if path != base and base not in path.parents:
                continue
            node = top
            for part in path.relative_to(base).parts:
                # Opening fills the row at once. Do not wait here: the window rebuilds the tree when files
                # change, which would delete the row we are holding.
                node.setExpanded(True)
                base = base / part
                node = next(node.child(i) for i in range(node.childCount())
                            if node.child(i).data(0, self.Qt.UserRole) == str(base))
            return node
        raise AssertionError(f"{path.name} is not in the sidebar")

    def select(self, path: Path):
        self.win.tree.setCurrentItem(self.item(path))
        self.wait()

    def dot(self, path: Path) -> str:
        image = self.item(path).icon(0).pixmap(12, 12).toImage()
        color = image.pixelColor(image.width() // 2, image.height() // 2)
        names = {self.gui.GREEN.lower(): "green", self.gui.YELLOW.lower(): "yellow"}
        return names.get(color.name().lower(), "none") if color.alpha() else "none"

    def add_folder(self, path: Path):
        self.win.path_edit.setText(str(path))
        self.click("+ Add folder")

    # ---- the rule window ----
    def open_rule(self, folder: Path):
        self.select(folder)
        self.click("+ New rule")
        assert self.win.dialog and self.win.dialog.isVisible(), "the rule window did not open"
        return self.win.dialog

    def fill(self, dialog, name, action="move", value="", conditions=(("name", "contains", "."),), match="all",
             when="manual", **options):
        gui = self.gui

        def key(table, wanted):
            return next(k for k, v in table.items() if v == wanted)

        dialog.name.setText(name)
        dialog.match.setCurrentText(match)
        dialog.action.setCurrentText(key(gui.ACTIONS, action))
        self.wait(30)
        if action != "emptydirs":
            def rows():
                found = (dialog.conditions.itemAt(i).widget() for i in range(dialog.conditions.count()))
                return [r for r in found if r is not None and r.parent() is not None]

            while len(rows()) < len(conditions):
                self.click("+ Condition", dialog)
            while len(rows()) > len(conditions):
                self.click(self.button(rows()[-1], "Remove"))
            for line, (field, op, wanted, *unit) in zip(rows(), conditions):
                line.field.setCurrentText(key(gui.FIELDS, field))
                line.op.setCurrentText(op)
                if field in line.CHOICES:
                    line.group.setCurrentIndex(line.group.findData(wanted))
                else:
                    line.text.setText(str(wanted))
                if unit:
                    line.unit.setCurrentText(unit[0])
        if action in ("move", "copy", "sort", "rename", "compress", "extract", "notify", "command"):
            dialog.value.setText(value)
        if "by" in options:
            dialog.by.setCurrentIndex(dialog.by.findData(options["by"]))
        if "format" in options:
            dialog.format.setCurrentText(options["format"])
        if "together" in options:
            dialog.together.setCurrentIndex(int(options["together"]))
        if "original" in options:
            dialog.original_file.setCurrentIndex(int(options["original"] == "trash"))
        if "password" in options:
            dialog.locked.setChecked(True)
            dialog.password.setText(options["password"])
            dialog.repeat.setText(options.get("repeat", options["password"]))
        if "preset" in options:
            dialog.preset.setCurrentText(options["preset"])
            if options["preset"] == "Custom":
                for bit, box in dialog.bits.items():
                    box.setChecked(bool(int(options["mode"], 8) & bit))
        if "spaces" in options:
            dialog.spaces.setCurrentIndex(dialog.spaces.findData(options["spaces"]))
            dialog.lower.setChecked(options.get("lower", False))
            dialog.number.setChecked(options.get("number", False))
        for attribute, widget in (("group", "group_name"), ("owner", "owner"), ("lock", "lock_mode")):
            if attribute in options:
                getattr(dialog, widget).setCurrentText(options[attribute])
        if dialog.when.isEnabled():
            dialog.when.setCurrentText(key(gui.WHENS, when))
        if "every" in options:
            dialog.every.setValue(options["every"])
            dialog.unit.setCurrentText(options["unit"])
        if "weekday" in options:
            dialog.day.setCurrentIndex(options["weekday"])
        if "time" in options:
            dialog.time.setTime(dialog.time.time().fromString(options["time"], "HH:mm"))
        dialog.subfolders.setChecked(options.get("subfolders", False))
        self.wait()

    def save(self, dialog):
        self.click("Save rule", dialog)

    def new_rule(self, folder, name, **spec):
        dialog = self.open_rule(folder)
        self.fill(dialog, name, **spec)
        self.save(dialog)
        assert not dialog.isVisible(), f"the rule was not saved: {self.messages[-1:]}"
        assert any(r["name"] == name for r in self.store.rules()), "the rule is missing"

    def rule(self, name):
        return next(r for r in self.store.rules() if r["name"] == name)

    def card_button(self, rule_name, text):
        from PySide6.QtWidgets import QLabel
        for i in range(self.win.cards.count()):
            card = self.win.cards.itemAt(i).widget()
            if card and any(w.text() == rule_name for w in card.findChildren(QLabel)):
                self.click(self.button(card, text))
                return
        raise AssertionError(f"no card for {rule_name}")

    def card_names(self):
        from PySide6.QtWidgets import QLabel
        cards = (self.win.cards.itemAt(i).widget() for i in range(self.win.cards.count()))
        return [c.findChild(QLabel).text() for c in cards if c is not None]

    def file_now(self, folder: Path) -> int:
        """Press File it now, check the preview, confirm. Returns how many lines the preview had."""
        self.select(folder)
        self.win.dialog = None
        self.click("File it now")
        preview = self.win.dialog
        assert preview is not None and preview.isVisible(), f"no preview: {self.win.status.text()}"
        from PySide6.QtWidgets import QTableWidget
        lines = preview.findChild(QTableWidget).rowCount()
        self.wait()
        self.click(f"File {lines} now", preview)
        return lines

    # ---- files ----
    def folder(self, name, *files, age=None):
        base = self.home / name
        base.mkdir(parents=True)
        for f in files:
            self.file(base / f, age=age)
        return base

    def file(self, path: Path, data=None, age=None, mode=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((data if data is not None else f"demo {path.name}\n").encode())
        if age:
            os.utime(path, (time.time() - age * 86400,) * 2)
        if mode is not None:
            path.chmod(mode)
        return path

    def stop_engine(self):
        if self.engine_process is not None:
            self.engine_process.terminate()
            self.engine_process.wait(10)
            self.engine_process = None

    # ---- running ----
    def step(self, title, test):
        self.win.setWindowTitle(f"FileItLater demo: {title}")
        self.messages.clear()
        self.answers.clear()
        try:
            test()
            state, why = "PASS", ""
        except Skip as e:
            state, why = "SKIP", str(e)
        except Exception as e:
            line = traceback.extract_tb(e.__traceback__)[-1]
            state, why = "FAIL", f"{type(e).__name__}: {e} (demo.py line {line.lineno})"
        for widget in self.app.topLevelWidgets():  # leave nothing open for the next step
            if widget is not self.win and widget.isVisible():
                widget.close()
        self.results[state] += 1
        print(f"  [{state}] {title}" + (f"  - {why}" if why else ""), flush=True)

    def run(self) -> int:
        print("Watch the window. Do not use the mouse or keyboard until it closes.\n")
        self.wait(1500)
        try:
            from .demo_steps import steps
            for heading, group in steps(self):
                print(f"\n{heading}")
                for title, test in group:
                    self.step(title, test)
        finally:
            self.stop_engine()
            self.win.timer.stop()
            self.win.close()
        print(f"\n{self.results['PASS']} passed, {self.results['FAIL']} failed, {self.results['SKIP']} skipped")
        return 1 if self.results["FAIL"] else 0
