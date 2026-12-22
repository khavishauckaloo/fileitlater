"""Rules, watched folders and activity, kept in SQLite."""
import json
import os
import sqlite3
import time
from pathlib import Path

from . import vault


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(base).expanduser() / "fileitlater"


class Store:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or data_dir() / "fileitlater.db")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS folders(path TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS watch(path TEXT PRIMARY KEY, active INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, folder TEXT NOT NULL,
                position INTEGER NOT NULL, body TEXT NOT NULL, next_run REAL);
            CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, at REAL, rule TEXT,
                source TEXT, action TEXT, result TEXT, status TEXT, error TEXT);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS seen(rule_id INTEGER, key TEXT, PRIMARY KEY(rule_id, key));
        """)

    def signal_file(self) -> Path:
        return self.path.with_suffix(".poke")

    def poke(self) -> None:
        """Wake the background engine: something it depends on changed."""
        self.signal_file().write_text(str(time.time()))

    def paused(self) -> bool:
        row = self.db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
        return bool(row) and row[0] == "1"

    def set_paused(self, value: bool) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings VALUES('paused', ?)", (str(int(value)),))
        self.poke()

    def add_folder(self, path: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO folders VALUES(?)", (str(Path(path).resolve()),))

    def remove_folder(self, path: str) -> None:
        self.db.execute("DELETE FROM folders WHERE path=?", (path,))
        for rule in self.rules():
            if Path(rule["folder"]).is_relative_to(path):
                self.delete_rule(rule["id"])
        self.forget_watch(path)

    def folders(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT path FROM folders ORDER BY path")]

    def forget_watch(self, path: str) -> None:
        """Drop the start/stop choices for a path and everything inside it."""
        for (p,) in self.db.execute("SELECT path FROM watch").fetchall():
            if Path(p).is_relative_to(path):
                self.db.execute("DELETE FROM watch WHERE path=?", (p,))

    def set_watching(self, path: str, active: bool) -> None:
        self.forget_watch(path)
        self.db.execute("INSERT INTO watch VALUES(?,?)", (path, int(active)))
        self.poke()

    def watch_map(self) -> dict[str, int]:
        return dict(self.db.execute("SELECT path, active FROM watch"))

    def rules(self) -> list[dict]:
        rows = self.db.execute("SELECT id, folder, position, body, next_run FROM rules ORDER BY folder, position, id")
        return [{**json.loads(b), "id": i, "folder": f, "position": p, "next_run": n} for i, f, p, b, n in rows]

    def save_rule(self, rule: dict, next_run: float | None) -> int:
        body = json.dumps({k: v for k, v in rule.items() if k not in ("id", "folder", "position", "next_run")})
        if rule.get("id"):
            old = self.db.execute("SELECT body FROM rules WHERE id=?", (rule["id"],)).fetchone()
            self.db.execute("UPDATE rules SET body=?, next_run=? WHERE id=?", (body, next_run, rule["id"]))
            what = ("action", "conditions", "match", "subfolders")
            if old and any(json.loads(old[0]).get(k) != rule.get(k) for k in what):
                self.forget_seen(rule["id"])  # a changed rule starts fresh; on/off alone does not
            self.poke()
            return rule["id"]
        pos = self.db.execute("SELECT COALESCE(MAX(position),0)+1 FROM rules WHERE folder=?",
                              (rule["folder"],)).fetchone()[0]
        new_id = self.db.execute("INSERT INTO rules(folder, position, body, next_run) VALUES(?,?,?,?)",
                                 (rule["folder"], pos, body, next_run)).lastrowid
        self.poke()
        return new_id

    def set_next_run(self, rule_id: int, value: float | None) -> None:
        self.db.execute("UPDATE rules SET next_run=? WHERE id=?", (value, rule_id))

    def delete_rule(self, rule_id: int) -> None:
        self.db.execute("DELETE FROM rules WHERE id=?", (rule_id,))
        self.forget_seen(rule_id)
        vault.forget(rule_id)
        self.poke()

    def seen(self, rule_id: int) -> set[str]:
        """What a rule has already reported or packed, so it is not done twice."""
        return {r[0] for r in self.db.execute("SELECT key FROM seen WHERE rule_id=?", (rule_id,))}

    def remember(self, rule_id: int, keys, replace: bool = False) -> None:
        if replace:
            self.forget_seen(rule_id)
        self.db.executemany("INSERT OR IGNORE INTO seen VALUES(?,?)", [(rule_id, k) for k in keys])

    def forget_seen(self, rule_id: int) -> None:
        self.db.execute("DELETE FROM seen WHERE rule_id=?", (rule_id,))

    def swap(self, a: dict, b: dict) -> None:
        self.db.execute("UPDATE rules SET position=? WHERE id=?", (b["position"], a["id"]))
        self.db.execute("UPDATE rules SET position=? WHERE id=?", (a["position"], b["id"]))

    def begin(self, rule: str, source: str, action: str) -> int:
        """Write down what is about to happen, before doing it."""
        return self.db.execute("INSERT INTO activity(at, rule, source, action, status) VALUES(?,?,?,?,'pending')",
                               (time.time(), rule, source, action)).lastrowid

    def finish(self, entry: int, result: str | None, error: str | None = None) -> None:
        self.db.execute("UPDATE activity SET result=?, error=?, status=? WHERE id=?",
                        (result, error, "failed" if error else "done", entry))

    def mark_interrupted(self) -> None:
        self.db.execute("UPDATE activity SET status='interrupted', error='stopped part way: check this file' "
                        "WHERE status='pending'")

    def recently_produced(self, path: str, seconds: int = 86400) -> bool:
        return self.db.execute("SELECT 1 FROM activity WHERE result=? AND status='done' AND action!='tidy' AND at>? LIMIT 1",
                               (path, time.time() - seconds)).fetchone() is not None

    def activity(self, limit: int = 200) -> list[tuple]:
        return self.db.execute("SELECT at, rule, source, action, result, status, error FROM activity "
                               "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
