"""What a rule matches and when it runs. No file is changed here."""
import calendar
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import system

TYPES = {
    "Images": "jpg jpeg png gif webp bmp svg heic",
    "Videos": "mp4 mkv mov avi webm",
    "Music": "mp3 wav flac ogg m4a",
    "Documents": "pdf doc docx odt txt md rtf xls xlsx ods csv ppt pptx odp",
    "Archives": "zip tar gz xz bz2 7z rar",
    "Installers": "deb rpm appimage flatpakref",
}
SECONDS = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400, "weeks": 604800}
MIN_INTERVAL = 5
UNITS = {"KB": 1_000, "MB": 1_000_000, "GB": 1_000_000_000}


def kind_of(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    return next((k for k, v in TYPES.items() if ext in v.split()), "Other")


_SIZES, _IS = ("bigger than", "smaller than", "equal to"), ("is", "is not")
FIELD_OPS = {"name": ("starts with", "contains", "ends with"), "extension": _IS, "type": _IS, "content": _IS,
             "permission": _IS, "size": _SIZES, "size (MB)": _SIZES, "folder size": _SIZES,
             "folder files": ("greater than", "smaller than", "equal to"),
             "age (days)": ("older than", "newer than")}
FOLDER_FIELDS = ("folder size", "folder files")  # about the rule's folder, not one file


def has_file_conditions(rule: dict) -> bool:
    return any(c["field"] not in FOLDER_FIELDS for c in rule["conditions"])


def check(cond: dict, path: Path, now: float, folder: tuple[int, int] = (0, 0)) -> bool:
    field, op, value = cond["field"], cond["op"], str(cond["value"]).strip()
    if not value:
        return False  # an empty value must never match everything
    if field == "name":
        name, value = path.name.lower(), value.lower()
        return {"starts with": name.startswith, "ends with": name.endswith,
                "contains": name.__contains__}[op](value)
    if field == "extension":
        wanted = {v.strip().lstrip(".").lower() for v in value.split(",") if v.strip()}
        return (path.suffix.lower().lstrip(".") in wanted) == (op == "is")
    if field == "type":
        return (kind_of(path) == value) == (op == "is")
    if field == "folder files":
        count, wanted = folder[0], int(float(value))
        return count == wanted if op == "equal to" else count > wanted if op == "greater than" else count < wanted
    if field == "content":
        return (system.content_type(path) == value) == (op == "is")
    if field == "permission":
        return system.has_permission(path, value) == (op == "is")
    stat = None if field == "folder size" else path.stat()
    if field in ("size", "size (MB)", "folder size"):
        size = folder[1] if field == "folder size" else stat.st_size
        size, wanted = size / UNITS[cond.get("unit", "MB")], float(value)
        if op == "equal to":  # equal as shown, to one decimal place
            return round(size, 1) == round(wanted, 1)
        return size > wanted if op == "bigger than" else size < wanted
    if field == "age (days)":
        age = (now - stat.st_mtime) / 86400
        return age > float(value) if op == "older than" else age < float(value)
    raise ValueError(f"unknown condition: {field}")


def matches(rule: dict, path: Path, now: float | None = None, folder: tuple[int, int] = (0, 0)) -> bool:
    """folder is (number of files, total bytes) of the rule's folder."""
    now = time.time() if now is None else now
    results = [check(c, path, now, folder) for c in rule["conditions"]]
    if not results:
        return False
    mode = rule.get("match", "all")
    return all(results) if mode == "all" else any(results) if mode == "any" else not any(results)


def add_months(d: datetime, n: int) -> datetime:
    y, m = divmod(d.month - 1 + n, 12)
    year, month = d.year + y, m + 1
    return d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1]))


def next_run(when: dict, after: float) -> float | None:
    """Next time a scheduled rule is due, strictly after `after`. None = not timed."""
    kind = when["type"]
    if kind in ("watch", "manual", "mount"):
        return None
    start = datetime.fromtimestamp(after)
    if kind in ("interval", "once_after"):
        n, unit = max(1, int(when["every"])), when["unit"]
        if unit == "months":
            return add_months(start, n).timestamp()
        return after + max(MIN_INTERVAL, n * SECONDS[unit])
    hour, minute = (int(x) for x in when.get("time", "09:00").split(":"))
    at = start.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if kind == "daily":
        return (at if at > start else at + timedelta(days=1)).timestamp()
    if kind == "weekly":
        at += timedelta(days=(int(when["weekday"]) - at.weekday()) % 7)
        return (at if at > start else at + timedelta(days=7)).timestamp()
    if kind == "month_end":
        def end(d):
            return d.replace(day=calendar.monthrange(d.year, d.month)[1])
        result = end(at)
        if result <= start:
            result = end(add_months(at.replace(day=1), 1))
        return result.timestamp()
    raise ValueError(f"unknown schedule: {kind}")


def describe_when(when: dict) -> str:
    kind = when["type"]
    days = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
    return {
        "watch": lambda: "Always (as files arrive)",
        "manual": lambda: "Only when I ask",
        "mount": lambda: "When the drive is plugged in",
        "interval": lambda: f"Every {when['every']} {when['unit']}",
        "once_after": lambda: f"Once, after {when['every']} {when['unit']}",
        "daily": lambda: f"Daily at {when['time']}",
        "weekly": lambda: f"{days[int(when['weekday'])]}s at {when['time']}",
        "month_end": lambda: f"End of month at {when['time']}",
    }[kind]()
