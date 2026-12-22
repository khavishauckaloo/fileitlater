"""Folder checks, export and import, and ready-made rules."""
import json
from pathlib import Path

from . import system
from .rules import FIELD_OPS, next_run


def folder_problem(text: str) -> str:
    if not text.strip():
        return "Type a folder path or press Browse."
    path = Path(text.strip()).expanduser()
    if not path.is_dir():
        return f"There is no folder at {path}."
    path, home = path.resolve(), Path.home().resolve()
    inside = any(Path(base) in path.parents for base in (home, "/media", "/mnt", "/run/media"))
    if not inside or any(part.startswith(".") for part in path.parts):
        return ("Choose a normal folder inside your home folder or on a removable drive. "
                "System and hidden folders are off limits.")
    return ""


def export_rules(store) -> str:
    home = str(Path.home())
    rules = []
    for r in store.rules():
        folder = r["folder"]
        if folder.startswith(home + "/"):
            folder = "~" + folder[len(home):]
        body = {k: v for k, v in r.items() if k not in ("id", "position", "next_run")}
        rules.append({**body, "folder": folder})
    return json.dumps({"app": "fileitlater", "version": 1, "rules": rules}, indent=2)


def import_rules(store, text: str) -> tuple[list[str], list[str]]:
    """Returns (added, skipped). Imported rules arrive switched off, so nothing runs before you look."""
    try:
        data = json.loads(text)
        assert data["app"] == "fileitlater" and isinstance(data["rules"], list)
    except (ValueError, KeyError, TypeError, AssertionError):
        raise ValueError("this is not a FileItLater export file") from None
    added, skipped = [], []
    names = {r["name"] for r in store.rules()}
    for rule in data["rules"]:
        try:
            name, folder = str(rule["name"]), str(rule["folder"])
            action, when = rule["action"], rule["when"]
            kind = str(action["type"])
            if kind not in ("move", "copy", "rename", "sort", "compress", "extract", "trash", "notify",
                            "tidy", "chmod", "chgrp", "chown", "lock", "command", "emptydirs"):
                raise ValueError("unknown action")
            if rule["match"] not in ("all", "any", "none"):
                raise ValueError("unknown match")
            for c in rule["conditions"]:
                if c["op"] not in FIELD_OPS[c["field"]] or c.get("unit", "MB") not in ("KB", "MB", "GB"):
                    raise ValueError("unknown condition")
                str(c["value"])
            value = action.get("value", "")
            if not isinstance(value, str):
                raise ValueError("bad value")
            if kind == "chmod":
                system.wanted_mode(value, 0)
            elif kind == "lock" and value not in ("lock", "unlock"):
                raise ValueError("bad value")
            elif kind == "command":
                system.command_args(value, Path("/tmp/x"), Path("/tmp"))
            when = {"every": 1, "unit": "days", "weekday": 6, "time": "09:00", **when}
            wrong = folder_problem(folder)
            if wrong:
                raise ValueError(wrong)
            run_at = next_run(when, 0)
        except (KeyError, TypeError, ValueError) as e:
            skipped.append(f"{rule.get('name', '?') if isinstance(rule, dict) else '?'}: {e}")
            continue
        base, n = name, 2
        while name in names:
            name, n = f"{base} ({n})", n + 1
        names.add(name)
        path = str(Path(folder).expanduser().resolve())
        store.add_folder(path)
        clean = {k: v for k, v in rule.items() if k not in ("id", "position", "next_run")}
        store.save_rule({**clean, "name": name, "folder": path, "when": when, "enabled": False}, run_at)
        line = f"{name} ({path})"
        if kind == "command":
            line += f"\n    runs: {action.get('value', '')}"
        if action.get("password"):
            line += "\n    needs its password typed again"
        added.append(line)
    return added, skipped


def _rule(name, action, conditions, when="watch", **extra):
    return {"name": name, "match": "all", "subfolders": False, "conditions": conditions, "action": action,
            "when": {"type": when, "every": 1, "unit": "days", "weekday": 6, "time": "09:00"}, **extra}


def _cond(field, op, value):
    return {"field": field, "op": op, "value": value, "unit": "MB"}


INSTALLERS = _rule("Trash old installers", {"type": "trash"},
                   [_cond("type", "is", "Installers"), _cond("age (days)", "older than", "30")])
SORT = _rule("Sort by file group", {"type": "sort", "value": ".", "by": "type"},
             [_cond("name", "contains", ".")])
# installers stay where they are, so the first rule can still find them when they get old
SORT_REST = _rule("Sort downloads", {"type": "sort", "value": ".", "by": "type"},
                  [_cond("name", "contains", "."), _cond("type", "is not", "Installers")])
TEMPLATES = {
    "Clean my Downloads": [INSTALLERS, SORT_REST],
    "Sort by file group": [SORT],
    "Trash old installers": [INSTALLERS],
    "Archive files older than 90 days": [_rule("Archive old files", {"type": "move", "value": "Archive"},
                                               [_cond("age (days)", "older than", "90")])],
    "Tidy file names": [_rule("Tidy file names", {"type": "tidy", "spaces": "_", "lower": False,
                                                  "number": False}, [_cond("name", "contains", ".")])],
    "Delete empty folders": [_rule("Delete empty folders", {"type": "emptydirs"}, [], subfolders=True)],
    "Tell me when there are over 100 files": [_rule("Too many files", {"type": "notify", "value": "Time to tidy"},
                                                    [_cond("folder files", "greater than", "100")])],
}


def add_template(engine, key: str, folder: str, enabled: bool) -> list[str]:
    names = {r["name"] for r in engine.store.rules()}
    added = []
    engine.store.add_folder(folder)
    for template in TEMPLATES[key]:
        rule = json.loads(json.dumps(template))
        base, n = rule["name"], 2
        while rule["name"] in names:
            rule["name"], n = f"{base} ({n})", n + 1
        names.add(rule["name"])
        engine.add_rule({**rule, "folder": folder, "enabled": enabled})
        added.append(rule["name"])
    return added
