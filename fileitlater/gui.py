"""The PySide6 window."""
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTime, QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QListView, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSpinBox,
    QStackedWidget, QTableWidget, QTableWidgetItem, QTimeEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget)

from . import desktop, service, system, vault
from .engine import Engine, covers, is_watching, manual_only
from .rules import TYPES, describe_when, has_file_conditions
from .store import Store
from .transfer import TEMPLATES, add_template, export_rules, folder_problem, import_rules
from .style import GREEN, STYLE, YELLOW, app_icon, dot, prepare_app

FIELDS = {"name": "name", "extension": "extension", "file group": "type", "size": "size",
          "age (days)": "age (days)", "folder size": "folder size", "number of files in folder": "folder files",
          "real file type": "content", "permission": "permission"}
OPS = {"name": ["starts with", "contains", "ends with"], "extension": ["is", "is not"],
       "type": ["is", "is not"], "size": ["bigger than", "smaller than", "equal to"],
       "age (days)": ["older than", "newer than"], "folder size": ["bigger than", "smaller than", "equal to"],
       "folder files": ["greater than", "smaller than", "equal to"], "content": ["is", "is not"],
       "permission": ["is", "is not"]}
ACTIONS = {"Move to": "move", "Copy to": "copy", "Rename": "rename", "Sort into folders": "sort",
           "Compress": "compress", "Extract archive": "extract", "Send to Trash": "trash", "Notify me": "notify",
           "Tidy names": "tidy", "Change permissions": "chmod", "Change group": "chgrp",
           "Change owner (admin)": "chown", "Lock or unlock (admin)": "lock", "Run a command": "command",
           "Delete empty folders": "emptydirs"}
SPACES = {"_": "spaces become _", "-": "spaces become -", "remove": "remove spaces", "keep": "keep spaces"}
WHENS = {"Always (as files arrive)": "watch", "Every ...": "interval", "Once, after ...": "once_after",
         "Daily": "daily", "Weekly": "weekly", "At the end of each month": "month_end",
         "Only when I ask": "manual", "When the drive is plugged in": "mount"}
PICKER = 250  # every first dropdown has this width, so the rows line up
BY = {"type": "by file group", "extension": "by extension", "month": "by month"}


def label(text, name=""):
    w = QLabel(text)
    w.setObjectName(name)
    w.setTextFormat(Qt.PlainText)  # file and rule names are never read as HTML
    return w


def button(text, slot, primary=False):
    b = QPushButton(text)
    b.setObjectName("primary" if primary else "")
    b.setCursor(Qt.PointingHandCursor)
    b.setAutoDefault(False)
    b.clicked.connect(lambda _=False: slot())
    return b


def combo(items, current=None, width=None):
    c = QComboBox()
    c.setView(QListView())  # needed for the hover style in the dropdown list
    c.addItems(list(items))
    if current is not None:
        c.setCurrentText(str(current))
    if width:
        c.setFixedWidth(width)
    return c


def row(*widgets):
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    for x in widgets:
        lay.addStretch() if x is None else lay.addWidget(x)
    return w


def stack(*widgets):
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    for x in widgets:
        lay.addWidget(x)
    return w


def screen_room(widget):
    """Space a window may take, leaving a margin for its title bar and the desktop."""
    area = (widget.screen() or QApplication.primaryScreen()).availableGeometry()
    return area.width() - 40, area.height() - 80


def fit(window, width, height):
    """Resize to what is wanted, but never bigger than the screen."""
    max_width, max_height = screen_room(window)
    window.resize(min(width, max_width), min(height, max_height))


def scrolling(widget):
    """Put a widget in an area that scrolls when the window is too small for it."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    widget.setObjectName("page")
    area.setWidget(widget)
    return area


def short(path):
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def full(text):
    return Path(text.strip()).expanduser()


def path_field(value, title, placeholder):
    """A path can be typed or browsed."""
    edit = QLineEdit(value)
    edit.setPlaceholderText(placeholder)

    def browse():
        start = str(full(edit.text())) if edit.text().strip() else str(Path.home())
        chosen = QFileDialog.getExistingDirectory(None, title, start)
        if chosen:
            edit.setText(chosen)

    return edit, button("Browse", browse)


def tell(title, text, question=False):
    """A free-standing message box. No parent, so moving it does not drag the main window."""
    box = QMessageBox()
    box.setWindowTitle(title)
    box.setTextFormat(Qt.PlainText)
    box.setText(text)
    box.setStandardButtons(QMessageBox.Yes | QMessageBox.No if question else QMessageBox.Ok)
    return box.exec() == (QMessageBox.Yes if question else QMessageBox.Ok)


def table(headers, rows):
    t = QTableWidget(len(rows), len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setEditTriggers(QTableWidget.NoEditTriggers)
    t.setSelectionBehavior(QTableWidget.SelectRows)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    for i, values in enumerate(rows):
        for j, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            t.setItem(i, j, item)
    return t


class ConditionRow(QWidget):
    def __init__(self, cond, removed=lambda: None):
        super().__init__()
        self.removed = removed
        field = "size" if cond["field"] == "size (MB)" else cond["field"]
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.field = combo(FIELDS, next(k for k, v in FIELDS.items() if v == field), PICKER)
        self.op = combo(OPS[field], cond["op"], 150)
        self.text = QLineEdit(str(cond["value"]))
        self.group = combo([])
        self.fill_choices(field, cond["value"])
        self.unit = combo(["KB", "MB", "GB"], cond.get("unit", "MB"), 80)
        for w in (self.field, self.op):
            lay.addWidget(w)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.group, 1)
        lay.addWidget(self.unit)
        lay.addWidget(button("Remove", self.remove))
        self.field.currentTextChanged.connect(self.changed)
        self.show_for(field)

    CHOICES = ("type", "content", "permission")

    def fill_choices(self, field, value=None):
        self.group.clear()
        if field == "type":
            for name, extensions in TYPES.items():
                self.group.addItem(f"{name} ({', '.join(extensions.split()[:3])} ...)", name)
            self.group.addItem("Other (anything else)", "Other")
        elif field in self.CHOICES:
            for name in system.CONTENT if field == "content" else system.PERMISSIONS:
                self.group.addItem(name, name)
        self.group.setCurrentIndex(max(0, self.group.findData(value)))

    def show_for(self, field):
        self.group.setVisible(field in self.CHOICES)
        self.text.setVisible(field not in self.CHOICES)
        self.unit.setVisible(field in ("size", "folder size"))
        self.text.setPlaceholderText({"name": "invoice", "extension": "pdf, png", "type": "",
                                      "size": "100", "age (days)": "30",
                                      "folder size": "500", "folder files": "100"}.get(field, ""))

    def changed(self, shown):
        field = FIELDS[shown]
        self.op.clear()
        self.op.addItems(OPS[field])
        self.text.clear()
        self.fill_choices(field)
        self.show_for(field)

    def remove(self):
        self.setParent(None)
        self.deleteLater()
        self.removed()

    def data(self):
        field = FIELDS[self.field.currentText()]
        value = self.group.currentData() if field in self.CHOICES else self.text.text().strip()
        return {"field": field, "op": self.op.currentText(), "value": value, "unit": self.unit.currentText()}


class RuleDialog(QDialog):
    def __init__(self, store, folder, rule=None):
        super().__init__()
        rule = rule or {"name": "", "match": "all", "subfolders": False,
                        "conditions": [{"field": "name", "op": "starts with", "value": ""}],
                        "action": {"type": "move", "value": ""}, "when": {"type": "watch"}}
        self.store, self.original = store, rule
        self.setWindowTitle("Edit rule" if rule.get("id") else "New rule")
        self.setMinimumSize(min(720, screen_room(self)[0]), 320)
        self.body = QWidget()
        grid = QGridLayout(self.body)
        grid.setContentsMargins(20, 20, 20, 12)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)

        def add(line, title, widget):
            if title:
                heading = label(title, "heading")
                heading.setFixedHeight(34)  # same as a field, so the text lines up with it
                grid.addWidget(heading, line, 0, Qt.AlignTop | Qt.AlignLeft)
            grid.addWidget(widget, line, 1)

        self.name = QLineEdit(rule["name"])
        self.name.setPlaceholderText("for example Invoices")
        add(0, "Name", self.name)
        self.folder, browse = path_field(folder, "Folder for this rule", "folder path")
        add(1, "Folder", row(self.folder, browse))

        self.match = combo(["all", "any", "none"], rule["match"], PICKER)
        self.if_row = row(self.match, label("of these are true"), None)
        add(2, "If", self.if_row)
        self.if_heading = grid.itemAtPosition(2, 0).widget()
        holder = self.holder = QWidget()
        self.conditions = QVBoxLayout(holder)
        self.conditions.setContentsMargins(0, 0, 0, 0)
        self.conditions.setSpacing(10)
        for c in rule["conditions"]:
            self.conditions.addWidget(ConditionRow(c, self.fit_later))
        add(3, "", holder)
        self.more = row(button("+ Condition", self.add_condition), None)
        add(4, "", self.more)

        act = rule["action"]
        self.action = combo(ACTIONS, next(k for k, v in ACTIONS.items() if v == act["type"]), PICKER)
        self.value, self.browse = path_field(act.get("value", ""), "Destination", "")
        self.by = combo([], width=170)
        for key, text in BY.items():
            self.by.addItem(text, key)
        self.by.setCurrentIndex(max(0, self.by.findData(act.get("by", "type"))))
        then = row(self.action, self.by, self.value, self.browse)
        then.layout().addStretch()  # keeps the dropdown on the left when the other fields are hidden
        then.layout().setStretchFactor(self.value, 100)
        self.format = combo(["zip", "tar.gz"], act.get("format", "zip"), 110)
        self.together = combo(["each file on its own", "all in one archive"], width=230)
        self.together.setCurrentIndex(int(bool(act.get("together"))))
        self.original_file = combo(["keep the original", "trash the original"], width=230)
        self.original_file.setCurrentIndex(int(act.get("original") == "trash"))
        self.options = row(self.format, self.together, self.original_file, None)
        self.locked = QCheckBox("Protect with a password")
        self.locked.setChecked(bool(act.get("password")))
        self.password, self.repeat = QLineEdit(), QLineEdit()
        for field_, text in ((self.password, "password"), (self.repeat, "password again")):
            field_.setEchoMode(QLineEdit.Password)
            field_.setPlaceholderText("unchanged" if act.get("password") else text)
        self.secrets = row(self.password, self.repeat)
        value = act.get("value", "")
        preset = next((k for k, v in system.PRESETS.items() if v == value), "Custom" if value else None)
        self.preset = combo([*system.PRESETS, "Custom"], preset if act["type"] == "chmod" else None, 230)
        bits = int(value, 8) if act["type"] == "chmod" and value.isdigit() else 0o644
        boxes = QWidget()
        matrix = QGridLayout(boxes)
        matrix.setContentsMargins(0, 0, 0, 0)
        self.bits = {}
        for r_, (who, shift) in enumerate((("you", 6), ("group", 3), ("others", 0))):
            matrix.addWidget(label(who), r_, 0)
            for c_, (what, bit) in enumerate((("read", 4), ("write", 2), ("run", 1)), 1):
                box = self.bits[bit << shift] = QCheckBox(what)
                matrix.addWidget(box, r_, c_)
        for c_, (text, bit) in enumerate((("setuid (runs as you)", 0o4000), ("setgid (runs as group)", 0o2000)), 1):
            box = self.bits[bit] = QCheckBox(text)
            matrix.addWidget(box, 3, c_)
        matrix.setColumnStretch(4, 1)
        for bit, box in self.bits.items():
            box.setChecked(bool(bits & bit))
        self.custom = boxes
        self.spaces = combo([], width=230)
        for key, text in SPACES.items():
            self.spaces.addItem(text, key)
        self.spaces.setCurrentIndex(max(0, self.spaces.findData(act.get("spaces", "_"))))
        self.lower, self.number = QCheckBox("make lowercase"), QCheckBox("add numbers (_001)")
        self.lower.setChecked(act.get("lower", False))
        self.number.setChecked(act.get("number", False))
        self.tidy = row(self.spaces, self.lower, self.number, None)
        self.group_name = combo(system.my_groups(), value if act["type"] == "chgrp" else None, 230)
        self.owner = combo(system.users(), value if act["type"] == "chown" else None, 230)
        self.lock_mode = combo(["lock", "unlock"], value if act["type"] == "lock" else None, 230)
        self.extra = row(self.preset, self.group_name, self.owner, self.lock_mode, None)
        add(5, "Then", stack(then, self.options, self.locked, self.secrets, self.tidy, self.extra, self.custom))

        when = rule["when"]
        self.when = combo(WHENS, next(k for k, v in WHENS.items() if v == when["type"]), PICKER)
        self.every = QSpinBox()
        self.every.setRange(1, 100000)
        self.every.setFixedWidth(110)
        self.every.setValue(int(when.get("every", 1)))
        self.every.setButtonSymbols(QSpinBox.NoButtons)
        self.unit = combo(["seconds", "minutes", "hours", "days", "weeks", "months"],
                          when.get("unit", "hours"), 150)
        self.day = combo("Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(), width=150)
        self.day.setCurrentIndex(int(when.get("weekday", 6)))
        self.time = QTimeEdit(QTime.fromString(when.get("time", "09:00"), "HH:mm"))
        self.time.setDisplayFormat("HH:mm")
        self.time.setFixedWidth(110)
        self.time.setButtonSymbols(QTimeEdit.NoButtons)
        add(6, "When", row(self.when, self.every, self.unit, self.day, self.time, None))

        self.subfolders = QCheckBox("Also apply to subfolders")
        self.subfolders.setChecked(rule.get("subfolders", False))
        add(7, "", self.subfolders)
        grid.setRowStretch(8, 1)  # spare height goes below, so rows do not spread out
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = scrolling(self.body)
        outer.addWidget(self.scroll)
        self.footer = row(None, button("Cancel", self.reject), button("Save rule", self.save, True))
        self.footer.layout().setContentsMargins(20, 8, 20, 16)
        outer.addWidget(self.footer)
        self.action.currentTextChanged.connect(self.refresh)
        self.when.currentTextChanged.connect(self.refresh)
        self.format.currentTextChanged.connect(self.refresh)
        self.locked.toggled.connect(self.refresh)
        self.preset.currentTextChanged.connect(self.refresh)
        for box in self.bits.values():
            box.toggled.connect(self.refresh)
        self.refresh()
        self.fit_now()

    def add_condition(self):
        added = ConditionRow({"field": "name", "op": "contains", "value": ""}, self.fit_later)
        self.conditions.addWidget(added)
        self.fit_later()
        QTimer.singleShot(50, lambda: added.parent() and self.scroll.ensureWidgetVisible(added))

    def fit_later(self):
        QTimer.singleShot(0, self.fit_now)  # after Qt has worked out the new sizes

    def fit_now(self):
        """Grow with the conditions until the screen is full, then scroll."""
        self.body.layout().activate()
        wanted = self.body.sizeHint()
        fit(self, max(860, self.width() if self.isVisible() else wanted.width()),
            wanted.height() + self.footer.sizeHint().height() + 4)

    def refresh(self, *_):
        kind, when = ACTIONS[self.action.currentText()], WHENS[self.when.currentText()]
        self.value.setVisible(kind in ("move", "copy", "sort", "rename", "compress", "extract", "notify", "command"))
        self.tidy.setVisible(kind == "tidy")
        self.extra.setVisible(kind in ("chmod", "chgrp", "chown", "lock"))
        for widget, owner in ((self.preset, "chmod"), (self.group_name, "chgrp"), (self.owner, "chown"),
                              (self.lock_mode, "lock")):
            widget.setVisible(kind == owner)
        self.custom.setVisible(kind == "chmod" and self.preset.currentText() == "Custom")
        for widget in (self.if_heading, self.if_row, self.holder, self.more):
            widget.setVisible(kind != "emptydirs")
        manual = manual_only({"action": self.action_data(kind)})
        if manual and self.when.isEnabled():
            self.before_admin = self.when.currentText()
            self.when.setEnabled(False)
            self.when.setCurrentText("Only when I ask")
        elif not manual and not self.when.isEnabled():
            self.when.setEnabled(True)
            self.when.setCurrentText(self.before_admin)  # give back the earlier choice
        when = WHENS[self.when.currentText()]
        self.by.setVisible(kind == "sort")
        self.browse.setVisible(kind in ("move", "copy", "sort", "compress", "extract"))
        self.options.setVisible(kind in ("compress", "extract"))
        self.format.setVisible(kind == "compress")
        self.together.setVisible(kind == "compress")
        self.locked.setVisible(kind == "compress" and self.format.currentText() == "zip")
        self.secrets.setVisible(not self.locked.isHidden() and self.locked.isChecked())
        self.value.setPlaceholderText({"rename": "{date}_{name}{ext}", "notify": "message (optional)",
                                       "compress": "save in (empty = same folder)",
                                       "command": "program arguments, e.g. gzip -k {file}",
                                       "extract": "extract to (empty = same folder)"}
                                      .get(kind, "type a folder path, or Browse"))
        self.every.setVisible(when in ("interval", "once_after"))
        self.unit.setVisible(when in ("interval", "once_after"))
        self.day.setVisible(when == "weekly")
        self.time.setVisible(when in ("daily", "weekly", "month_end"))
        if hasattr(self, "footer"):
            self.fit_later()

    def action_data(self, kind):
        action = {"type": kind, "value": self.value.text().strip(), "by": self.by.currentData()}
        if kind == "chmod":
            chosen = system.PRESETS.get(self.preset.currentText())
            action["value"] = chosen or f"{sum(bit for bit, box in self.bits.items() if box.isChecked()):03o}"
        if kind in ("chgrp", "chown", "lock"):
            action["value"] = {"chgrp": self.group_name, "chown": self.owner,
                               "lock": self.lock_mode}[kind].currentText()
        if kind == "tidy":
            action.update(spaces=self.spaces.currentData(), lower=self.lower.isChecked(),
                          number=self.number.isChecked())
        if kind in ("compress", "extract"):
            action["original"] = "trash" if self.original_file.currentIndex() else "keep"
        if kind == "compress":
            action.update(format=self.format.currentText(), together=bool(self.together.currentIndex()),
                          password=self.format.currentText() == "zip" and self.locked.isChecked())
        return action

    def data(self):
        kind, when = ACTIONS[self.action.currentText()], WHENS[self.when.currentText()]
        rows = [self.conditions.itemAt(i).widget() for i in range(self.conditions.count())]
        original = {k: v for k, v in self.original.items() if k != "auto"}
        return {**original, "folder": str(full(self.folder.text()).resolve()), "name": self.name.text().strip(),
                "match": self.match.currentText(), "enabled": self.original.get("enabled", True),
                "subfolders": self.subfolders.isChecked(),
                "conditions": [] if kind == "emptydirs" else
                              [w.data() for w in rows if w is not None and w.parent() is not None],
                "action": self.action_data(kind),
                "when": {"type": when, "every": self.every.value(), "unit": self.unit.currentText(),
                         "weekday": self.day.currentIndex(), "time": self.time.time().toString("HH:mm")}}

    def problem(self):
        wrong = folder_problem(self.folder.text())
        if wrong:
            return wrong
        d = self.data()
        if not d["name"]:
            return "Give the rule a name."
        if any(r["name"] == d["name"] and r["id"] != d.get("id") for r in self.store.rules()):
            return "Another rule already has that name."
        kind = d["action"]["type"]
        if d["when"]["type"] == "mount" and not any(
                Path(base) in Path(d["folder"]).parents for base in ("/media", "/mnt", "/run/media")):
            return "Choose a folder on a removable drive (under /media, /run/media or /mnt)."
        if kind != "emptydirs" and (not d["conditions"] or not all(c["value"] for c in d["conditions"])):
            return "Every condition needs a value."
        for c in d["conditions"]:
            if c["field"] in ("size", "age (days)", "folder size", "folder files"):
                try:
                    float(c["value"])
                except ValueError:
                    return f"{c['field']} needs a number."
        if d["action"].get("password"):
            stored = self.original.get("action", {}).get("password")
            if not self.password.text() and not stored:
                return "Type a password."
            if self.password.text() != self.repeat.text():
                return "The two passwords are not the same."
            if not vault.available():
                return "Your desktop keyring is not available, so the password cannot be stored safely."
        if kind == "command":
            try:
                system.command_args(d["action"]["value"], Path("/tmp/example"), Path("/tmp"))
            except ValueError as e:
                return f"Check the command: {e}."
        if d["action"]["type"] in ("move", "copy", "sort", "rename") and not d["action"]["value"]:
            return "Choose a destination or a new name. Use . to sort inside this folder."
        if d["action"]["type"] == "rename" and "/" in d["action"]["value"]:
            return "A new name cannot contain /."
        return ""

    def save(self):
        problem = self.problem()
        action = self.data()["action"]
        if problem:
            tell("Check the rule", problem)
        elif action["type"] == "chmod" and manual_only({"action": action}) and not tell(
                "Security risk", "setuid and setgid let other users run a file with your rights. "
                "Only use them if you know you need them. Save anyway?", True):
            return
        elif action["type"] == "command" and not tell(
                "Run a command", "This command runs on your files with your rights:\n\n" + action["value"]
                + "\n\nSave it?", True):
            return
        else:
            self.accept()


def notify(text):
    """A desktop notification, where the system has notify-send."""
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "--app-name=FileItLater", "FileItLater", text])


class UninstallWindow(QDialog):
    def __init__(self, purge):
        super().__init__()
        self.purge, self.lines, self.progress = purge, [], (0, 1)
        self.failure, self.worker = "", None
        self.setWindowTitle("Uninstalling")
        self.setWindowIcon(app_icon())
        fit(self, 760, 480)
        lay = QVBoxLayout(self)
        self.heading = label("Uninstalling FileItLater...", "title")
        self.bar = QProgressBar()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.close_button = button("Close", self.accept, True)
        self.close_button.setEnabled(False)
        for w in (self.heading, self.bar, self.log, row(None, self.close_button)):
            lay.addWidget(w)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.drain)
        self.finished.connect(lambda _: QApplication.instance().quit())

    def report(self, line, done, total):
        """Called from the worker thread: only store, the window reads it."""
        self.lines.append(line)
        self.progress = (done, max(1, total))

    def start(self):
        notify("Uninstalling...")

        def work():
            try:
                desktop.uninstall(self.purge, self.report)
            except Exception as e:
                self.failure = str(e)

        self.worker = threading.Thread(target=work)
        self.worker.start()
        self.timer.start(50)

    def drain(self):
        finished = not self.worker.is_alive()
        count = len(self.lines)
        if count:
            self.log.appendPlainText("\n".join(self.lines[:count]))
            del self.lines[:count]
        done, total = self.progress
        self.bar.setMaximum(total)
        self.bar.setValue(done)
        if finished:
            self.timer.stop()
            text = f"Uninstall failed: {self.failure}" if self.failure else "FileItLater has been uninstalled."
            self.heading.setText(text)
            self.log.appendPlainText(text)
            self.close_button.setEnabled(True)
            notify(text)

    def reject(self):
        if self.worker is None or not self.worker.is_alive():
            super().reject()  # cannot be closed halfway


class Window(QMainWindow):
    def __init__(self, engine):
        super().__init__()
        self.engine, self.selected, self.dialog = engine, None, None
        self.running, self.signature = False, None
        self.worker, self.worker_result = None, ""
        self.setWindowTitle("FileItLater")
        self.setWindowIcon(app_icon())
        root = QWidget()
        root.setObjectName("page")
        root.setMinimumSize(780, 580)  # below this the page scrolls instead of squeezing
        lay = QVBoxLayout(root)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(14)
        self.tabs = [button("Rules", lambda: self.show_page(0)), button("Activity", lambda: self.show_page(1))]
        for t in self.tabs:
            t.setCheckable(True)
        self.service_button = button("", self.toggle_service)
        self.pause_button = button("Pause all", self.toggle_pause)
        lay.addWidget(row(*self.tabs, None, self.pause_button, self.service_button))
        self.pages = QStackedWidget()
        lay.addWidget(self.pages)
        self.setCentralWidget(scrolling(root))

        rules_page = QWidget()
        body = QHBoxLayout(rules_page)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(16)
        side_box = QWidget()
        side_box.setFixedWidth(360)
        side = QVBoxLayout(side_box)
        side.setContentsMargins(0, 0, 0, 0)
        self.path_edit, browse = path_field("", "Choose a folder", "folder path, e.g. ~/Downloads")
        self.path_edit.returnPressed.connect(self.add_folder)
        side.addWidget(row(self.path_edit, browse))
        side.addWidget(button("+ Add folder", self.add_folder))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.currentItemChanged.connect(self.select)
        self.tree.itemExpanded.connect(self.expand)
        side.addWidget(self.tree)
        side.addWidget(row(button("Import", self.import_file), button("Export", self.export_file), None,
                           button("Uninstall", self.uninstall)))
        body.addWidget(side_box)

        main = QVBoxLayout()
        self.title = label("Add a folder to begin", "title")
        self.watch_button = button("Start watching", self.toggle_watch)
        self.remove_button = button("Remove", self.remove)
        main.addWidget(row(self.title, None, self.watch_button, self.remove_button))
        self.where = label("", "muted")
        self.where.setWordWrap(True)
        main.addWidget(self.where)
        self.state = label("", "muted")
        main.addWidget(self.state)
        self.new_button = button("+ New rule", self.edit_rule)
        self.ready_button = button("Ready-made", self.ready_menu)
        main.addWidget(row(None, self.ready_button, self.new_button))
        holder = QWidget()
        self.cards = QVBoxLayout(holder)
        self.cards.setContentsMargins(0, 0, 0, 0)
        self.cards.setAlignment(Qt.AlignTop)
        main.addWidget(scrolling(holder))
        self.status = label("", "muted")
        main.addWidget(row(self.status, None, button("File it now", self.file_now, True)))
        body.addLayout(main)
        self.pages.addWidget(rules_page)

        self.activity_page = QWidget()
        QVBoxLayout(self.activity_page).setContentsMargins(0, 0, 0, 0)
        self.pages.addWidget(self.activity_page)
        self.reload_tree()
        self.show_page(0)
        fit(self, 1180, 760)
        self.refresh_service()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(3000)

    # ---- the folder tree ----
    def make_item(self, parent, path, text=None):
        item = QTreeWidgetItem(parent, [text or path.name])
        item.setData(0, Qt.UserRole, str(path))
        item.setToolTip(0, str(path))
        if path.is_dir():
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        return item

    @staticmethod
    def listing(folder):
        try:
            found = [p for p in folder.iterdir() if not p.name.startswith(".") and not p.is_symlink()]
        except OSError:
            return []
        return sorted(found, key=lambda p: (not p.is_dir(), p.name.lower()))[:500]

    def expand(self, item):
        if not item.childCount():
            for p in self.listing(Path(item.data(0, Qt.UserRole))):
                self.make_item(item, p)
            self.paint_dots()

    def items(self):
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            yield item
            stack.extend(item.child(i) for i in range(item.childCount()))

    def disk_signature(self):
        folders = [Path(f) for f in self.engine.store.folders()]
        folders += [Path(i.data(0, Qt.UserRole)) for i in self.items() if i.isExpanded()]
        return tuple(sorted({(str(f), tuple(p.name for p in self.listing(f))) for f in folders}))

    def reload_tree(self, keep=None):
        """Rebuild the tree. Only folders the user opened are open again."""
        keep = keep or (str(self.selected) if self.selected else None)
        opened = {i.data(0, Qt.UserRole) for i in self.items() if i.isExpanded()}
        self.tree.blockSignals(True)
        self.tree.clear()
        for f in self.engine.store.folders():
            self.make_item(self.tree, Path(f), short(f))
        pending = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        target = None
        while pending:
            item = pending.pop(0)
            path = item.data(0, Qt.UserRole)
            if path == keep:
                target = item
            if path in opened and Path(path).is_dir():
                self.expand(item)
                item.setExpanded(True)
                pending.extend(item.child(i) for i in range(item.childCount()))
        target = target or self.tree.topLevelItem(0)
        self.tree.setCurrentItem(target)
        self.tree.blockSignals(False)
        self.signature = self.disk_signature()
        self.select(target)

    def applies(self, path, rules):
        """Folders: any rule covers them. Files: a rule actually matches them."""
        if path.is_dir():
            return any(covers(r, path) for r in rules)
        return self.engine.touches(path, rules)

    def paint_dots(self):
        """Green: rules are being applied. Yellow: rules exist but are not started."""
        every, choices = self.engine.store.rules(), self.engine.store.watch_map()
        on = [r for r in every if r.get("enabled", True)]
        for item in self.items():
            path = Path(item.data(0, Qt.UserRole))
            if not self.engine.store.paused() and is_watching(path, choices) and self.applies(path, on):
                color, tip = GREEN, "rules are being applied"
            elif self.applies(path, every):
                color, tip = YELLOW, "has rules, not started"
            else:
                color, tip = None, ""
            item.setIcon(0, dot(color))
            item.setToolTip(0, f"{path}\n{tip}".strip())

    def toggle_pause(self):
        self.engine.store.set_paused(not self.engine.store.paused())
        self.refresh_panel()

    def ready_menu(self):
        menu = QMenu(self)
        for key in TEMPLATES:
            menu.addAction(key, lambda key=key: self.use_template(key))
        menu.exec(self.ready_button.mapToGlobal(self.ready_button.rect().bottomLeft()))

    def use_template(self, key):
        folder = self.selected or Path.home() / "Downloads"
        folder = folder if folder.is_dir() else folder.parent
        if key == "Clean my Downloads":
            folder = Path.home() / "Downloads"
        wrong = folder_problem(str(folder))
        if wrong:
            tell("Ready-made rules", wrong)
            return
        folder = folder.resolve()
        watched = is_watching(folder, self.engine.store.watch_map())
        names = add_template(self.engine, key, str(folder), enabled=not watched)
        then = ("They are switched off because this folder is already being watched. Check them, then turn "
                "them on." if watched else "Nothing runs until you press Start watching or File it now.")
        tell("Rules added", f"Added to {short(str(folder))}: {', '.join(names)}.\n\n{then}")
        self.reload_tree(str(folder))

    def export_file(self):
        path, _ = QFileDialog.getSaveFileName(None, "Export rules", str(Path.home() / "fileitlater-rules.json"),
                                              "JSON (*.json)")
        if path:
            try:
                Path(path).write_text(export_rules(self.engine.store))
                self.status.setText(f"Rules saved to {short(path)}. Passwords are not included.")
            except OSError as e:
                tell("Export failed", str(e))

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(None, "Import rules", str(Path.home()), "JSON (*.json)")
        if not path:
            return
        try:
            added, skipped = import_rules(self.engine.store, Path(path).read_text())
        except (OSError, ValueError) as e:
            tell("Import failed", str(e))
            return
        text = "Imported rules are switched off. Check each one before turning it on.\n\n" + "\n".join(added)
        if skipped:
            text += "\n\nSkipped:\n" + "\n".join(skipped)
        tell("Import", text[:3000])
        self.reload_tree()

    def tick(self):
        self.refresh_service()
        if (self.pause_button.text() == "Resume all") != self.engine.store.paused():
            self.refresh_panel()  # paused or resumed from the tray
        if self.pages.currentIndex() == 1:
            self.fill_activity()
        elif self.disk_signature() != self.signature:
            self.reload_tree()

    # ---- selection and watching ----
    def select(self, item, _previous=None):
        self.selected = Path(item.data(0, Qt.UserRole)) if item else None
        self.refresh_panel()

    def refresh_panel(self):
        path = self.selected
        self.paint_dots()
        self.fill_rules()
        self.pause_button.setText("Resume all" if self.engine.store.paused() else "Pause all")
        for b in (self.watch_button, self.remove_button, self.new_button):
            b.setEnabled(path is not None)
        if path is None:
            self.title.setText("Add a folder to begin")
            self.where.setText("")
            self.state.setText("")
            return
        name = path.name if len(path.name) <= 34 else path.name[:31] + "..."
        self.title.setText(name)
        self.title.setToolTip(str(path))
        self.where.setText(short(str(path)))
        rules, choices = self.engine.enabled_rules(), self.engine.store.watch_map()
        watching, applies = is_watching(path, choices), self.applies(path, rules)
        self.watch_button.setText("Stop watching" if watching else "Start watching")
        self.watch_button.setEnabled(watching or applies)
        self.watch_button.setToolTip("" if watching or applies else "Add a rule that applies to this first")
        roots = [Path(f) for f in self.engine.store.folders()]
        removable = path in roots or any(r["folder"] == str(path) for r in self.engine.store.rules())
        self.remove_button.setEnabled(removable)
        self.remove_button.setToolTip("" if removable else "There are no rules of its own to remove")
        if not applies:
            self.state.setText("No rule applies here.")
        elif not watching:
            self.state.setText("Not watching.")
        elif self.engine.store.paused():
            self.state.setText("Paused. Nothing runs by itself.")
        elif not self.running:
            self.state.setText("Watching, but the background service is off.")
        else:
            self.state.setText("Watching.")

    def toggle_watch(self):
        path = self.selected
        if path is None:
            return
        if is_watching(path, self.engine.store.watch_map()):
            self.engine.stop_watching(path)
            self.refresh_panel()
            return
        rules = {r["id"] for r in self.engine.enabled_rules() if r["when"]["type"] == "watch"}
        plans = [p for p in self.engine.plan(rules, scope=path) if not manual_only(p.rule)]
        if plans:
            self.show_preview(plans, lambda: self.begin_watching(path, plans))
        else:
            self.begin_watching(path, [])

    def begin_watching(self, path, plans):
        self.engine.start_watching(path)
        self.run_plans(plans)
        if not service.is_running() and tell("Background service is off", "Rules only run by themselves while "
                                             "the background service is on. Turn it on now?", True):
            self.toggle_service()
        self.reload_tree()

    def remove(self):
        path = self.selected
        if path is None:
            return
        if str(path) in self.engine.store.folders():
            if tell("Remove folder", f"Remove {short(str(path))} and all its rules? Your files stay.", True):
                self.engine.store.remove_folder(str(path))
                self.selected = None
                self.reload_tree()
        elif tell("Remove rules", f"Remove the rules of {short(str(path))}? Your files stay.", True):
            for r in self.engine.store.rules():
                if r["folder"] == str(path):
                    self.engine.store.delete_rule(r["id"])
            self.refresh_panel()

    def add_folder(self):
        problem = folder_problem(self.path_edit.text())
        if problem:
            tell("Cannot add that folder", problem)
            return
        path = str(full(self.path_edit.text()).resolve())
        self.engine.store.add_folder(path)
        self.path_edit.clear()
        self.reload_tree(path)

    # ---- rules ----
    def shown_rules(self):
        if self.selected is None:
            return []
        rules = self.engine.store.rules()
        if self.selected.is_dir():
            return self.engine.applicable(self.selected, rules)

        def fits(r):
            try:
                return has_file_conditions(r) and self.engine.matches(r, self.selected, {})
            except (OSError, ValueError, KeyError):
                return False

        return [r for r in self.engine.applicable(self.selected, rules) if fits(r)]

    def fill_rules(self):
        while self.cards.count():
            w = self.cards.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        rules = self.shown_rules()
        if not rules:
            self.cards.addWidget(label("No rules yet." if self.selected else "", "muted"))
        for r in rules:
            card = QFrame()
            card.setObjectName("card")
            lay = QVBoxLayout(card)
            lay.setContentsMargins(14, 12, 14, 12)
            parts = [f"{next(k for k, v in FIELDS.items() if v == ('size' if c['field'] == 'size (MB)' else c['field']))} "
                     f"{c['op']} {c['value']}" + (f" {c.get('unit', 'MB')}" if "size" in c["field"] else "")
                     for c in r["conditions"]]
            conds = (" or " if r["match"] != "all" else " and ").join(parts)
            if r["match"] == "none":
                conds = "none of: " + conds
            verb = next(k for k, v in ACTIONS.items() if v == r["action"]["type"])
            act = r["action"]
            dest = "" if act["type"] in ("trash", "emptydirs", "tidy") else " " + short(act.get("value", ""))
            if act["type"] == "compress":
                dest = f" to {act.get('format', 'zip')}" + (" with a password" if act.get("password") else "") + (
                    ", all in one" if act.get("together") else "")
            when = describe_when(r["when"])
            if r["next_run"] and r.get("enabled", True):
                when += f", next {datetime.fromtimestamp(r['next_run']):%d %b %H:%M:%S}"
            target = f"Applies to: files in {short(r['folder'])}"
            if r.get("subfolders"):
                target += " and its subfolders"
            if not self.selected.is_dir():
                target += f", including {self.selected.name}"
            lay.addWidget(label(r["name"], "heading"))
            for text in (target, f"If {conds} → {verb}{dest}" if r["conditions"] else verb, when):
                line = label(text, "muted")
                line.setWordWrap(True)
                lay.addWidget(line)
            siblings = [x for x in rules if x["folder"] == r["folder"]]
            n = siblings.index(r)
            up = button("Move up", lambda a=r, b=siblings[n - 1]: (self.engine.store.swap(a, b),
                                                                  self.refresh_panel()))
            up.setEnabled(n > 0 and self.selected.is_dir())
            lay.addWidget(row(None, button("Rule on" if r.get("enabled", True) else "Rule off",
                                           lambda r=r: self.toggle_rule(r)), up,
                              button("Edit", lambda r=r: self.edit_rule(r)),
                              button("Delete", lambda r=r: self.delete_rule(r))))
            self.cards.addWidget(card)

    def toggle_rule(self, r):
        r["enabled"] = not r.get("enabled", True)
        self.engine.store.save_rule(r, r["next_run"])
        self.refresh_panel()

    def delete_rule(self, r):
        if tell("Delete rule", f"Delete the rule “{r['name']}”?", True):
            self.engine.store.delete_rule(r["id"])
            self.refresh_panel()

    def open_window(self, dialog):
        """Dialogs are separate windows: not modal and with no parent, so each moves on its own."""
        if self.dialog is not None:
            self.dialog.close()
        self.dialog = dialog
        dialog.setWindowIcon(app_icon())
        dialog.show()

    def edit_rule(self, rule=None):
        if self.selected is None:
            return
        folder = self.selected if self.selected.is_dir() else self.selected.parent
        dialog = RuleDialog(self.engine.store, rule["folder"] if rule else str(folder), rule)
        dialog.accepted.connect(lambda: self.save_rule(dialog.data(), dialog.password.text()))
        self.open_window(dialog)

    def save_rule(self, data, password=""):
        if not any(Path(data["folder"]).is_relative_to(f) for f in self.engine.store.folders()):
            self.engine.store.add_folder(data["folder"])
        rule_id = self.engine.add_rule(data)
        if data["action"].get("password") and password:
            try:
                vault.save(rule_id, password)
            except Exception as e:
                tell("Password not saved", str(e))
        self.reload_tree()

    # ---- preview and running ----
    def preview_dialog(self, plans, confirm):
        d = QDialog()
        d.setWindowTitle("Preview")
        lay = QVBoxLayout(d)
        lay.addWidget(label("Nothing has moved yet", "title"))
        lay.addWidget(table(["File", "Goes to", "Rule"], [
            (short(str(p.source)), short(p.describe()), p.rule["name"]) for p in plans]))
        lay.addWidget(row(None, button("Cancel", d.reject), button(f"File {len(plans)} now", d.accept, True)))
        d.accepted.connect(confirm)
        fit(d, 900, 520)
        return d

    def show_preview(self, plans, confirm):
        self.open_window(self.preview_dialog(plans, confirm))

    def run_plans(self, plans):
        if plans:
            done, failed = self.engine.execute(plans)
            self.status.setText(f"{done} filed, {failed} failed." + (" See Activity." if failed else ""))

    def file_now(self):
        plans = self.engine.plan(scope=self.selected) if self.selected else []
        if not plans:
            self.status.setText("Nothing to file here. Suspiciously tidy.")
            return
        self.show_preview(plans, lambda: (self.run_plans(plans), self.reload_tree()))

    # ---- background service and activity ----
    def refresh_service(self):
        if self.worker is not None:
            return  # busy: the button stays locked until the switch is finished
        was, self.running = self.running, service.is_running()
        self.paint_service("on" if self.running else "off", f"Background service: {'on' if self.running else 'off'}")
        if was != self.running and self.selected is not None:
            self.refresh_panel()

    def paint_service(self, name, text):
        self.service_button.setText(text)
        if self.service_button.objectName() != name:
            self.service_button.setObjectName(name)
            self.service_button.style().unpolish(self.service_button)
            self.service_button.style().polish(self.service_button)

    def toggle_service(self):
        """systemctl can take seconds, so it runs aside and the button is locked meanwhile."""
        if self.worker is not None:
            return
        turning_off = service.is_running()
        self.service_button.setEnabled(False)
        self.paint_service("busy", f"Turning {'off' if turning_off else 'on'}...")

        def work():
            try:
                self.worker_result = service.turn_off() if turning_off else service.turn_on()
            except Exception as e:  # the button must always unlock
                self.worker_result = str(e)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()
        QTimer.singleShot(100, self.wait_for_service)

    def wait_for_service(self):
        if self.worker.is_alive():
            QTimer.singleShot(100, self.wait_for_service)
            return
        self.worker = None
        self.refresh_service()
        self.service_button.setEnabled(True)
        if self.worker_result:
            tell("Background service", self.worker_result)

    def uninstall(self):
        if self.worker is not None or not tell("Uninstall", "Remove FileItLater from this computer? "
                                               "Your own files are not touched.", True):
            return
        keep = tell("Your rules", "Keep your rules and activity list for a later install?", True)
        self.timer.stop()  # nothing may touch the files while they are being removed
        if self.dialog is not None:
            self.dialog.close()
        self.uninstall_window = UninstallWindow(purge=not keep)
        self.uninstall_window.show()
        self.hide()
        self.uninstall_window.start()

    def show_page(self, index):
        for i, t in enumerate(self.tabs):
            t.setChecked(i == index)
        if index == 1:
            self.fill_activity()
        self.pages.setCurrentIndex(index)

    def fill_activity(self):
        entries = self.engine.store.activity()
        lay = self.activity_page.layout()
        if lay.count() and getattr(self, "last_activity", None) == entries:
            return  # do not rebuild (and lose the scroll position) when nothing changed
        self.last_activity = entries
        while lay.count():
            w = lay.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        rows = [(f"{datetime.fromtimestamp(at):%d %b %H:%M}", short(source),
                 error or (f"{action} → {short(result or '')}" if status != "pending" else "working..."), rule)
                for at, rule, source, action, result, status, error in entries]
        lay.addWidget(label("Activity", "title"))
        if not rows:
            lay.addWidget(label("Nothing moved yet.", "muted"))
        lay.addWidget(table(["When", "File", "What happened", "Rule"], rows))

    def closeEvent(self, event):
        if self.dialog is not None:
            self.dialog.close()
        super().closeEvent(event)


def run() -> int:
    prepare_app()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = Window(Engine(Store()))
    window.show()
    if service.is_running():
        service.start_tray()
    return app.exec()
