"""Command line. `fileitlater run NAME` is the hook other tools (like Scheduler) can call."""
import argparse
import logging
import sys
from pathlib import Path

from . import service
from .engine import Engine
from .rules import describe_when
from .store import Store
from .transfer import export_rules, import_rules

def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="fileitlater", description="You said later. It's now.")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="open the app (default)")
    sub.add_parser("engine", help="run the background engine")
    sub.add_parser("list", help="list rules")
    for name, text in (("preview", "show what a rule would do"), ("run", "run a rule now")):
        sub.add_parser(name, help=text).add_argument("rule", help="rule name")
    for name, text in (("export", "save all rules to a file"), ("import", "add rules from a file")):
        sub.add_parser(name, help=text).add_argument("file")
    sub.add_parser("pause", help="pause all automatic rules")
    sub.add_parser("resume", help="resume them")
    sub.add_parser("tray", help="show the tray icon")
    sub.add_parser("dbus", help="serve the D-Bus interface (started by the bus)")
    test = sub.add_parser("selftest", help="check that everything works on this computer")
    test.add_argument("--keep", action="store_true", help="keep the temporary files")
    test.add_argument("--verbose", "-v", action="store_true", help="show every single case")
    demo = sub.add_parser("demo", help="watch the app test itself in a window")
    demo.add_argument("--fast", action="store_true", help="run without pauses")
    demo.add_argument("--headless", action="store_true", help="run without showing a window")
    demo.add_argument("--keep", action="store_true", help="keep the demo files")
    demo.add_argument("--admin", action="store_true", help="also lock a demo file (asks your password)")
    demo.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("service-on", help="run in the background, now and at every login")
    sub.add_parser("service-off", help="stop running in the background")
    sub.add_parser("integrate", help="add the app menu entry, icon and desktop shortcut")
    remove = sub.add_parser("uninstall", help="remove the app")
    remove.add_argument("--purge", action="store_true", help="also delete your rules and activity")
    remove.add_argument("--yes", action="store_true", help="do not ask first")
    args = parser.parse_args(argv)

    if args.cmd in (None, "gui"):
        from .gui import run
        return run()
    if args.cmd == "integrate":
        from .desktop import integrate
        return integrate()
    if args.cmd == "uninstall":
        from .desktop import uninstall
        extra = " and DELETE your rules and activity" if args.purge else " (rules are kept)"
        if not args.yes:
            try:
                answer = input(f"Uninstall FileItLater{extra}? [y/N] ")
            except (EOFError, KeyboardInterrupt):
                answer = ""
            if answer.strip().lower() not in ("y", "yes"):
                print("Nothing was removed.")
                return 1
        print("Uninstalling FileItLater...")
        uninstall(args.purge, lambda line, done, total: print(f"[{done}/{total}] {line}"))
        print("FileItLater has been uninstalled.")
        return 0
    if args.cmd == "dbus":
        from .dbus_service import run
        return run()
    if args.cmd == "selftest":
        logging.disable(logging.CRITICAL)
        from .selftest import run
        return run(args.keep, args.verbose)
    if args.cmd == "demo":
        from . import demo
        if args.inside:
            return demo.inside(args.fast, args.admin)
        return demo.run(args.fast, args.headless, args.keep, args.admin)
    if args.cmd == "tray":
        from .tray import run
        return run()
    if args.cmd in ("service-on", "service-off"):
        problem = service.turn_on() if args.cmd == "service-on" else service.turn_off()
        print(problem or "Done.")
        return 1 if problem else 0
    engine = Engine(Store())
    if args.cmd == "engine":
        engine.run_forever()
        return 0
    if args.cmd in ("pause", "resume"):
        engine.store.set_paused(args.cmd == "pause")
        print("Paused." if args.cmd == "pause" else "Resumed.")
        return 0
    if args.cmd in ("export", "import"):
        try:
            if args.cmd == "export":
                Path(args.file).write_text(export_rules(engine.store))
                print(f"Saved to {args.file}")
            else:
                added, skipped = import_rules(engine.store, Path(args.file).read_text())
                print("\n".join([f"added, switched off: {a}" for a in added] + [f"skipped: {s}" for s in skipped]))
        except (OSError, ValueError) as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    rules = engine.store.rules()
    if args.cmd == "list":
        for r in rules:
            print(f"{r['name']}\t{r['folder']}\t{describe_when(r['when'])}")
        return 0
    ids = {r["id"] for r in rules if r["name"] == args.rule and r.get("enabled", True)}
    if not ids:
        print(f"No enabled rule called {args.rule!r}.", file=sys.stderr)
        return 2
    plans = engine.plan(ids)
    for p in plans:
        print(f"{p.source} -> {p.describe()}")
    if args.cmd == "preview":
        return 0
    done, failed = engine.execute(plans)
    print(f"{done} done, {failed} failed")
    return 1 if failed else 0
