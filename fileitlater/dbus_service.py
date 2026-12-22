"""D-Bus interface on the session bus, started on demand by the bus itself."""
import json
import sys

from PySide6.QtCore import ClassInfo, QCoreApplication, QObject, QTimer, Slot
from PySide6.QtDBus import QDBusConnection

from .engine import Engine, manual_only
from .rules import describe_when
from .store import Store

NAME = "io.github.khavishauckaloo.FileItLater"
PATH = "/io/github/khavishauckaloo/FileItLater"


@ClassInfo({"D-Bus Interface": NAME})
class Api(QObject):
    """Only saved rules can be run. Admin and setuid rules are never available here."""

    def __init__(self, idle: QTimer):
        super().__init__()
        self.engine, self.idle = Engine(Store()), idle

    def _plans(self, name: str):
        self.idle.start()
        ids = {r["id"] for r in self.engine.enabled_rules() if r["name"] == name and not manual_only(r)}
        return self.engine.plan(ids) if ids else None

    @Slot(result=str)
    def ListRules(self) -> str:
        self.idle.start()
        return json.dumps([{"name": r["name"], "folder": r["folder"], "when": describe_when(r["when"]),
                            "enabled": r.get("enabled", True)} for r in self.engine.store.rules()])

    @Slot(str, result=str)
    def Preview(self, name: str) -> str:
        plans = self._plans(name)
        if plans is None:
            return "error: no rule of that name can be run"
        return "\n".join(f"{p.source} -> {p.describe()}" for p in plans) or "nothing to do"

    @Slot(str, result=str)
    def Run(self, name: str) -> str:
        plans = self._plans(name)
        if plans is None:
            return "error: no rule of that name can be run"
        done, failed = self.engine.execute(plans)
        return f"{done} done, {failed} failed"

    @Slot(result=bool)
    def Paused(self) -> bool:
        self.idle.start()
        return self.engine.store.paused()

    @Slot(bool)
    def SetPaused(self, value: bool) -> None:
        self.idle.start()
        self.engine.store.set_paused(value)


def run() -> int:
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    idle = QTimer()
    idle.setInterval(60_000)  # leave after a quiet minute; the bus starts us again when needed
    idle.timeout.connect(app.quit)
    api = Api(idle)
    bus = QDBusConnection.sessionBus()
    if not bus.registerObject(PATH, api, QDBusConnection.ExportAllSlots) or not bus.registerService(NAME):
        print(f"cannot use D-Bus: {bus.lastError().message()}", file=sys.stderr)
        return 1
    idle.start()
    return app.exec()
