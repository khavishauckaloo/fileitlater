# How FileItLater works

## The parts

```mermaid
flowchart LR
  GUI[Window - PySide6] --> DB[(SQLite, WAL)]
  CLI[Command line] --> DB
  DBUS[D-Bus service] --> DB
  TRAY[Tray icon] --> DB
  DB <--> ENGINE[Engine - systemd user service]
  GUI --> PLAN
  CLI --> PLAN
  EVENTS[inotify, mount table, timers] --> ENGINE
  ENGINE --> PLAN[Plan: which rule wins]
  PLAN --> ACT[Execute]
  ACT --> FS[Files]
  ACT --> LOG[(Activity log)]
```

The window, command line, D-Bus service and background engine are separate processes. They do not talk to
each other directly: they share one database, and use the same planning and execution code. A file lock
makes sure only one of them changes files at a time, and another stops a second engine from starting.

| Module | Job |
|---|---|
| `rules.py` | what a rule matches and when it runs; changes nothing |
| `engine.py` | picks the winning rule, builds plans, executes them, runs the background loop |
| `fsops.py`, `archive.py` | move, copy, rename, compress and extract without overwriting |
| `system.py` | permissions, locking, admin actions, commands, content type |
| `store.py` | rules, watched folders, activity and settings in SQLite |
| `inotify.py`, `inuse.py` | kernel notifications and open-file detection |
| `gui.py`, `cli.py`, `tray.py`, `dbus_service.py` | the ways in |
| `service.py`, `desktop.py` | the systemd unit, menu entry, icon and uninstall |

Data lives in `~/.local/share/fileitlater/`.

## The life of a file

1. The engine sleeps until inotify reports a change, the mount table changes, or a timer is due.
   It also wakes once a minute, for age rules and drives that send no events.
2. **Plan.** For each file in a rule's folder, the closest folder's rules come first, then rule order. The
   first usable match wins. Notify rules never take a file away from another rule.
3. Automatic runs only take files that are watched, quiet for 5 seconds and not open for writing.
4. **Execute.** A row goes into the activity log before the action and is completed after it.

The preview and the real run use the same planning code.

## Decisions

| Problem | Choice | Why |
|---|---|---|
| A move must never overwrite | `renameat2(RENAME_NOREPLACE)`, hard link as fallback | checking first and renaming after leaves a race |
| Moving to another drive | copy to a temporary name, `fsync`, compare, rename, then delete the source | a crash leaves the original or a complete copy |
| Knowing what happened after a crash | log the action before doing it | unfinished rows are marked interrupted at start |
| Noticing new files | `inotify` through `ctypes`, plus a slow check | the engine sleeps when idle |
| Drives plugged in | `poll()` on `/proc/self/mounts` | the kernel flags mount changes; no extra library |
| Downloads still running | skip unfinished names, recent files and files open for writing (`/proc/*/fdinfo`) | a half file must not be moved |
| Admin actions | `pkexec` runs only the system's `chown` and `chattr`, and never automatically | code the user can edit never runs as root |
| User commands | split into arguments before filling in file names, no shell | a file name cannot inject a command |
| Hostile archives | refuse absolute paths, `..` and links | nothing is written outside the new folder |
| Passwords | desktop keyring | never stored in the database or in exports |
| Imported rules | arrive switched off | nothing runs before it has been read |
| Rules going in circles | a produced file is not moved again for 24 hours | stops endless loops |

## Service limits

The unit sets `NoNewPrivileges`, `RestrictSUIDSGID`, `RestrictRealtime`, `LockPersonality`,
`SystemCallArchitectures=native`, `MemoryMax`, `TasksMax`, `CPUQuota` and idle disk priority. If the
service will not stay up with them, the app writes the unit without them. User commands inherit the limits,
so `sudo` does not work inside a command. File-system sandboxing is left out on purpose: rules must reach
the folders you choose.

## Testing

| Layer | What it does |
|---|---|
| `tests/` | unit tests, plus crash tests that `SIGKILL` a real process in the middle of a move or copy |
| `fileitlater selftest` | each condition, action option and schedule type on the user's own system |
| `fileitlater demo` | drives the real window on a temporary home folder |

The demo replaces systemd, the file chooser and the keyring with stand-ins, so those are checked separately.

## Known limits

- There is no undo.
- After a kill during a cross-drive copy, a hidden `.fil-*.part` file can remain in the destination.
- After a kill between copying and deleting, both files exist.
- A power cut is harsher than a killed process and is not tested.
- Only files opened by your own user can be seen in `/proc`.
