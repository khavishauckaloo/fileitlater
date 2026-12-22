"""Decides which rule wins for each file, previews it, does it, and runs schedules."""
import contextlib
import fcntl
import grp
import logging
import os
import pwd
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import archive, fsops, inotify, inuse, notify, system, vault
from .rules import has_file_conditions, matches, next_run
from .store import Store

log = logging.getLogger("fileitlater")
UNFINISHED = (".part", ".crdownload", ".tmp", ".download", ".partial")
SETTLE = 5  # seconds a file must be untouched before automatic rules take it
EMPTY_AGE = 3600  # an empty folder must stay untouched this long before it is removed automatically
ADMIN = ("chown", "lock")


def is_watching(path: Path, choices: dict) -> bool:
    """The closest Start or Stop choice wins. Nothing chosen means not watching."""
    for p in (path, *path.parents):
        if str(p) in choices:
            return bool(choices[str(p)])
    return False


def covers(rule: dict, folder: Path) -> bool:
    base = Path(rule["folder"])
    return folder == base or bool(rule.get("subfolders")) and base in folder.parents


@dataclass
class Plan:
    rule: dict
    source: Path
    target: Path | None  # None = Trash, or a notification
    extra: list = field(default_factory=list)  # more files packed into the same archive
    note: str = ""  # notification text
    keys: list = field(default_factory=list)  # remembered once done

    def describe(self) -> str:
        kind = self.rule["action"]["type"]
        if kind == "notify":
            return f"Notify: {self.note}"
        if self.note:
            return self.note
        return str(self.target or ("Delete empty folder" if kind == "emptydirs" else "Trash"))


def key_of(path: Path) -> str:
    return f"{path}|{int(path.stat().st_mtime)}"


def notifies(rule: dict) -> bool:
    return rule["action"]["type"] == "notify"


def archive_name(action: dict, stem: str) -> str:
    return stem + (".tar.gz" if action.get("format") == "tar.gz" else ".zip")


def destination(rule: dict) -> Path:
    folder = Path(rule["action"].get("value") or ".").expanduser()
    return folder if folder.is_absolute() else Path(rule["folder"]) / folder


def walk(folder: Path, recurse: bool):
    """Plain files only. Hidden files, links and code projects are left alone."""
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError as e:
        log.warning("cannot read %s: %s", folder, e)
        return
    for e in entries:
        if e.name.startswith(".") or e.is_symlink():
            continue
        if e.is_file():
            if not e.name.lower().endswith(UNFINISHED):
                yield Path(e.path)
        elif recurse and e.is_dir() and not os.path.exists(os.path.join(e.path, ".git")):
            yield from walk(Path(e.path), True)


def manual_only(rule: dict) -> bool:
    """Admin actions and setuid/setgid never run by themselves."""
    action = rule["action"]
    if action["type"] in ADMIN:
        return True
    return action["type"] == "chmod" and action["value"] != "+x" and bool(int(action["value"], 8) & 0o6000)


def tidy_name(action: dict, path: Path) -> str:
    stem, suffix = path.stem, path.suffix
    spaces = action.get("spaces", "keep")
    if spaces != "keep":
        stem = re.sub(r"\s+", "" if spaces == "remove" else spaces, stem.strip())
    if action.get("lower"):
        stem, suffix = stem.lower(), suffix.lower()
    return (stem or path.stem) + suffix


def numbered(path: Path) -> bool:
    return re.search(r"_\d{3,}$", path.stem) is not None


class Engine:
    def __init__(self, store: Store):
        self.store = store
        self.mounted: set[int] = set()  # "drive plugged in" rules whose folder is currently there

    def add_rule(self, rule: dict) -> int:
        when = rule["when"]
        return self.store.save_rule(rule, next_run(when, time.time()))

    def enabled_rules(self) -> list[dict]:
        return [r for r in self.store.rules() if r.get("enabled", True)]

    def applicable(self, path: Path, rules: list[dict]) -> list[dict]:
        """Rules that could apply to a file or folder, strongest first."""
        folder = path if path.is_dir() else path.parent
        found = [r for r in rules if covers(r, folder)]
        return sorted(found, key=lambda r: (-len(Path(r["folder"]).parts), r["position"], r["id"]))

    def stats(self, rule: dict, cache: dict) -> tuple[int, int]:
        """(files, bytes) in the rule's folder, worked out once per pass."""
        if not any(c["field"].startswith("folder ") for c in rule["conditions"]):
            return (0, 0)
        key = (rule["folder"], bool(rule.get("subfolders")))
        if key not in cache:
            count = size = 0
            for path in walk(Path(rule["folder"]), key[1]):
                with contextlib.suppress(OSError):
                    size += path.stat().st_size
                    count += 1
            cache[key] = (count, size)
        return cache[key]

    def matches(self, rule: dict, path: Path, cache: dict) -> bool:
        return matches(rule, path, folder=self.stats(rule, cache))

    def winner(self, path: Path, rules: list[dict], cache: dict | None = None) -> dict | None:
        """The rule that acts on a file. Notify rules never take a file away from others."""
        cache = {} if cache is None else cache
        for rule in self.applicable(path, [r for r in rules if not notifies(r)]):
            try:
                if rule["action"]["type"] != "emptydirs" and self.matches(rule, path, cache) \
                        and self.usable(rule, path):
                    return rule
            except (OSError, ValueError, KeyError) as e:
                log.warning("rule %s on %s: %s", rule.get("name"), path, e)
                break
        return None

    def usable(self, rule: dict, path: Path) -> bool:
        """A rule with nothing left to do on a file leaves it for the next rule."""
        action = rule["action"]
        kind = action["type"]
        if kind == "compress":
            return path.suffix.lower() not in archive.PACKED
        if kind == "extract":
            return archive.can_extract(path)
        if kind == "command":
            return key_of(path) not in self.store.seen(rule["id"])
        if kind == "lock":
            return system.locked(path) != (action["value"] == "lock")
        if system.locked(path):
            return False  # nothing can change a locked file
        if kind == "chmod":
            return system.wanted_mode(action["value"], system.mode_of(path)) != system.mode_of(path)
        if kind == "chgrp":
            return path.stat().st_gid != grp.getgrnam(action["value"]).gr_gid
        if kind == "chown":
            return path.stat().st_uid != pwd.getpwnam(action["value"]).pw_uid
        if kind == "tidy":
            return tidy_name(action, path) != path.name or bool(action.get("number")) and not numbered(path)
        return True

    def touches(self, path: Path, rules: list[dict]) -> bool:
        """Does any rule concern this file?"""
        for rule in self.applicable(path, [r for r in rules if has_file_conditions(r)]):
            with contextlib.suppress(OSError, ValueError, KeyError):
                if self.matches(rule, path, {}):
                    return True
        return any(not has_file_conditions(r) and r["action"]["type"] not in ("notify", "emptydirs")
                   and self.winner(path, [r]) for r in self.applicable(path, rules))

    def candidates(self, cache: dict):
        """Yield (file, winning rule). A folder's own rules beat inherited ones."""
        rules = self.enabled_rules()
        seen = set()
        for root in sorted({r["folder"] for r in rules}):
            if not os.path.isdir(root):
                continue  # for example a drive that is not plugged in
            recurse = any(r.get("subfolders") for r in rules if r["folder"] == root)
            for path in walk(Path(root), recurse):
                if path in seen:
                    continue
                seen.add(path)
                rule = self.winner(path, rules, cache)
                if rule:
                    yield path, rule

    def plan(self, rule_ids: set[int] | None = None, settle: float = 0, scope: Path | None = None,
             watched_only: bool = False) -> list[Plan]:
        plans, bundles, waiting, cache = [], {}, set(), {}
        choices = self.store.watch_map()
        numbers: dict[Path, int] = {}

        busy = inuse.open_for_writing() if settle else set()

        def settled(path):
            stat = path.stat()
            if not settle:
                return True
            return time.time() - max(stat.st_mtime, stat.st_ctime) >= settle and (stat.st_dev, stat.st_ino) not in busy

        for path, rule in self.candidates(cache):
            if rule_ids is not None and rule["id"] not in rule_ids:
                continue
            if scope is not None and not path.is_relative_to(scope):
                continue
            if watched_only and (not is_watching(path, choices) or manual_only(rule)):
                continue
            try:
                action, base = rule["action"], Path(rule["folder"])
                kind = action["type"]
                if not settled(path):
                    waiting.add(rule["id"])
                    continue
                if kind in ("chmod", "chgrp", "chown", "lock"):
                    note = {"chmod": lambda: f"Permissions {system.mode_of(path):o} → "
                                             f"{system.wanted_mode(action['value'], system.mode_of(path)):o}",
                            "chgrp": lambda: f"Group → {action['value']}",
                            "chown": lambda: f"Owner → {action['value']} (asks for your password)",
                            "lock": lambda: f"{action['value'].title()} (asks for your password)"}[kind]()
                    plans.append(Plan(rule, path, None, note=note))
                    continue
                if kind == "command":
                    system.command_args(action["value"], path, base)  # fail early on a bad command
                    plans.append(Plan(rule, path, None, note=f"Run: {action['value']}", keys=[key_of(path)]))
                    continue
                if kind == "tidy":
                    name = tidy_name(action, path)
                    if action.get("number") and not numbered(path):
                        if path.parent not in numbers:
                            used = [int(m.group(1)) for p in path.parent.iterdir()
                                    if (m := re.search(r"_(\d{3,})$", p.stem))]
                            numbers[path.parent] = max(used, default=0)
                        numbers[path.parent] += 1
                        name = f"{Path(name).stem}_{numbers[path.parent]:03}{Path(name).suffix}"
                    plans.append(Plan(rule, path, path.with_name(name)))
                    continue
                if kind == "compress":
                    if action.get("together"):
                        bundles.setdefault(rule["id"], (rule, []))[1].append(path)
                        continue
                    target = destination(rule) / archive_name(action, path.name)
                    if archive.compressed_already(path, target):
                        continue
                    plans.append(Plan(rule, path, target))
                    continue
                if kind == "extract":
                    if key_of(path) not in self.store.seen(rule["id"]):
                        plans.append(Plan(rule, path, destination(rule) / archive.stem_of(path),
                                          keys=[key_of(path)]))
                    continue
                target = fsops.target_for(action, path, base)
                if target is not None:
                    if target == path:
                        continue  # already where it belongs
                    if kind in ("move", "copy") and target.parent != base and target.parent in path.parents:
                        continue  # already inside the destination
                    if kind == "copy" and fsops.already_copied(path, target):
                        continue
                    if kind == "rename" and fsops.already_renamed(action["value"], path):
                        continue
                plans.append(Plan(rule, path, target))
            except (OSError, ValueError) as e:
                log.warning("cannot plan %s: %s", path, e)

        for rule_id, (rule, files) in bundles.items():
            try:
                keys = [key_of(f) for f in files]
                if rule_id in waiting or set(keys) <= self.store.seen(rule_id):
                    continue  # wait for files still being written; nothing new otherwise
                name = f"{Path(rule['folder']).name}-{time.strftime('%Y-%m-%d_%H%M')}"
                plans.append(Plan(rule, files[0], destination(rule) / archive_name(rule["action"], name),
                                  extra=files[1:], keys=keys))
            except OSError as e:
                log.warning("cannot plan an archive: %s", e)

        for rule in self.enabled_rules():
            if rule["action"]["type"] != "emptydirs" or (rule_ids is not None and rule["id"] not in rule_ids):
                continue
            for folder in self.empty_folders(rule):
                if scope is not None and not folder.is_relative_to(scope):
                    continue
                if watched_only and not is_watching(folder, choices):
                    continue
                with contextlib.suppress(OSError):
                    if not settle or time.time() - folder.stat().st_mtime >= EMPTY_AGE:
                        plans.append(Plan(rule, folder, None))

        for rule in filter(notifies, self.enabled_rules()):
            if rule_ids is not None and rule["id"] not in rule_ids:
                continue
            base = Path(rule["folder"])
            if not base.is_dir():
                continue
            concerned = scope is None or base.is_relative_to(scope) or covers(
                rule, scope if scope.is_dir() else scope.parent)
            if not concerned:
                continue
            try:
                if not has_file_conditions(rule):
                    if (watched_only and not is_watching(base, choices)) or not self.matches(rule, base, cache):
                        continue
                    count, size = self.stats(rule, cache)
                    facts = f"{base.name}: {count} files, {size / 1_000_000:.1f} MB"
                    found, keys = base, ["folder"]
                else:
                    files = [p for p in walk(base, bool(rule.get("subfolders")))
                             if (scope is None or p.is_relative_to(scope))
                             and (not watched_only or is_watching(p, choices))
                             and settled(p) and self.matches(rule, p, cache)]
                    if not files:
                        continue
                    facts = f"{len(files)} matching in {base.name}: " + ", ".join(p.name for p in files[:3])
                    found, keys = files[0], [str(p) for p in files]
                message = rule["action"].get("value", "").strip()
                plans.append(Plan(rule, found, None, note=f"{message} ({facts})" if message else facts, keys=keys))
            except (OSError, ValueError, KeyError) as e:
                log.warning("notify rule %s: %s", rule.get("name"), e)
        return plans

    def empty_folders(self, rule: dict):
        """Empty folders below the rule's folder, never the folder itself or one a rule uses."""
        base = Path(rule["folder"])
        keep = {Path(f) for f in self.store.folders()}
        for r in self.store.rules():
            keep.add(Path(r["folder"]))
            if r["action"]["type"] in ("move", "copy", "sort", "compress", "extract"):
                keep.add(destination(r))

        def visit(folder, depth):
            try:
                entries = list(os.scandir(folder))
            except OSError:
                return
            for e in entries:
                if e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                    path = Path(e.path)
                    if (path / ".git").exists():
                        continue
                    if rule.get("subfolders"):
                        yield from visit(path, depth + 1)
                    if path not in keep and not any(path.iterdir()):
                        yield path

        yield from visit(base, 0)

    def start_watching(self, path: Path) -> None:
        now = time.time()
        for rule in self.store.rules():  # timers count from now, not from when the rule was saved
            base = Path(rule["folder"])
            if base.is_relative_to(path) or covers(rule, path if path.is_dir() else path.parent):
                self.store.set_next_run(rule["id"], next_run(rule["when"], now))
        self.store.set_watching(str(path), True)
        for rule in self.store.rules():
            if notifies(rule):
                self.store.forget_seen(rule["id"])  # tell me again after a fresh start

    def stop_watching(self, path: Path) -> None:
        """Rules are kept. They are just not applied by themselves."""
        self.store.set_watching(str(path), False)

    @contextlib.contextmanager
    def lock(self):
        """Only one run at a time, across the app, the background engine and the CLI."""
        with open(self.store.path.with_suffix(".lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def execute(self, plans: list[Plan], automatic: bool = False) -> tuple[int, int]:
        done = failed = 0
        admin: dict[int, list[Plan]] = {}
        with self.lock():
            for p in plans:
                kind = p.rule["action"]["type"]
                there = p.source.is_dir() if kind == "emptydirs" else kind == "notify" or p.source.is_file()
                if not there:
                    continue  # it changed since the preview
                if automatic and kind in ("move", "copy", "rename", "sort", "compress", "extract") \
                        and self.store.recently_produced(str(p.source)):
                    log.warning("not touching %s again (rules may be going in circles)", p.source)
                    continue
                if kind in ADMIN:
                    if not automatic:
                        admin.setdefault(p.rule["id"], []).append(p)
                    continue
                entry = self.store.begin(p.rule["name"], str(p.source), kind)
                try:
                    result = self.perform(p)
                    self.store.finish(entry, result)
                    done += 1
                except Exception as e:  # one bad file must not stop the rest
                    self.store.finish(entry, None, str(e))
                    failed += 1
                # failures are remembered too, or they would repeat over and over
                if p.keys:
                    self.store.remember(p.rule["id"], p.keys, replace=kind == "notify")
                    if kind == "command" and p.source.is_file():  # it may have changed the file itself
                        self.store.remember(p.rule["id"], [key_of(p.source)])
            for group in admin.values():  # one password prompt per rule, not per file
                action = group[0].rule["action"]
                entries = [self.store.begin(p.rule["name"], str(p.source), action["type"]) for p in group]
                try:
                    system.as_admin(action, [p.source for p in group])
                    result, error = f"{action['type']} {action['value']}", None
                    done += len(group)
                except Exception as e:
                    result, error = None, str(e)
                    failed += len(group)
                for entry in entries:
                    self.store.finish(entry, result, error)
        return done, failed

    def perform(self, p: Plan) -> str:
        action, base = p.rule["action"], Path(p.rule["folder"])
        kind = action["type"]
        if kind == "notify":
            notify.send(f"FileItLater: {p.rule['name']}", p.note)
            return p.note
        if kind == "emptydirs":
            os.rmdir(p.source)  # refuses a folder that is no longer empty
            return "deleted"
        if kind == "chmod":
            mode = system.wanted_mode(action["value"], system.mode_of(p.source))
            os.chmod(p.source, mode)
            return f"permissions {mode:o}"
        if kind == "chgrp":
            os.chown(p.source, -1, grp.getgrnam(action["value"]).gr_gid, follow_symlinks=False)
            return f"group {action['value']}"
        if kind == "command":
            return system.run_command(action["value"], p.source, base)
        if kind == "tidy":
            return str(fsops.move(p.source, p.target))
        if kind in ("compress", "extract"):
            sources = [s for s in (p.source, *p.extra) if s.is_file()]
            if kind == "extract":
                result = archive.extract(p.source, p.target.parent)
            else:
                password = vault.load(p.rule["id"]) if action.get("password") else None
                result = archive.compress(sources, base if p.extra else p.source.parent, p.target, password)
            if action.get("original") == "trash":
                for source in sources:
                    fsops.apply({"type": "trash"}, source)
            return str(result)
        result = fsops.apply(action, p.source, base)
        return str(result) if result else "Trash"

    def tick(self, now: float | None = None, watch: bool = True) -> None:
        """One step of the background engine. Only watched files are touched."""
        if self.store.paused():
            return
        now = time.time() if now is None else now
        due = set()
        for r in self.store.rules():
            if not r.get("enabled", True):
                continue
            kind = r["when"]["type"]
            if kind == "watch":
                if watch:
                    due.add(r["id"])
            elif kind == "mount":
                if not os.path.isdir(r["folder"]):
                    self.mounted.discard(r["id"])
                elif r["id"] not in self.mounted:
                    waiting = [p for p in walk(Path(r["folder"]), bool(r.get("subfolders")))
                               if time.time() - p.stat().st_ctime < SETTLE]
                    if not waiting:  # otherwise look again shortly
                        self.mounted.add(r["id"])
                        due.add(r["id"])
            elif r["next_run"] is not None and r["next_run"] <= now:
                due.add(r["id"])
                # a missed time runs once, then moves to the next future time
                self.store.set_next_run(r["id"], None if kind == "once_after" else next_run(r["when"], now))
        if due:
            plans, firing = self.plan(due, settle=SETTLE, watched_only=True), []
            found = {p.rule["id"] for p in plans}
            for rule in self.store.rules():  # an "Always" notification fires once per new thing
                if rule["id"] in due and notifies(rule) and rule["when"]["type"] == "watch":
                    if rule["id"] not in found:
                        self.store.forget_seen(rule["id"])
            for p in plans:
                if notifies(p.rule) and p.rule["when"]["type"] == "watch":
                    if set(p.keys) <= self.store.seen(p.rule["id"]):
                        self.store.remember(p.rule["id"], p.keys, replace=True)
                        continue
                firing.append(p)
            self.execute(firing, automatic=True)

    def run_forever(self) -> None:
        with open(self.store.path.with_suffix(".engine"), "w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log.error("the engine is already running")
                return
            with self.lock():
                self.store.mark_interrupted()
            self.loop()

    def folders_to_watch(self) -> set[str]:
        found = set()
        for r in self.enabled_rules():
            base = Path(r["folder"])
            if not base.is_dir():
                continue
            found.add(str(base))
            if r.get("subfolders"):
                for root, dirs, _ in os.walk(base):
                    dirs[:] = [d for d in dirs if not d.startswith(".")
                               and not os.path.exists(os.path.join(root, d, ".git"))]
                    found.update(os.path.join(root, d) for d in dirs)
        return found

    def loop(self) -> None:
        """Sleep until inotify reports a change or a timer is due."""
        try:
            watcher = inotify.Watcher()
        except OSError as e:
            log.warning("%s: checking every 2 seconds instead", e)
            watcher = None
        busy_until = time.time() + SETTLE + 3
        while True:
            try:
                if watcher:
                    watcher.sync(self.folders_to_watch(), str(self.store.signal_file()))
                self.tick()
                timers = [] if self.store.paused() else \
                    [r["next_run"] for r in self.enabled_rules() if r["next_run"] is not None]
            except Exception:
                log.exception("engine step failed")
                timers = []
            now = time.time()
            if watcher is None:
                time.sleep(2)
                continue
            # after a change, keep looking until files have settled; otherwise a slow safety check
            timeout = 2 if now < busy_until or not watcher.complete else 60
            if timers:
                timeout = max(0.5, min(timeout, min(timers) - now))
            if watcher.wait(timeout):
                busy_until = time.time() + SETTLE + 3
