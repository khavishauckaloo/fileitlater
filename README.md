<p align="center">
  <img src="docs/icon.png" width="128" alt="FileItLater icon">
</p>

<h1 align="center">FileItLater</h1>

<p align="center"><i>You said later. It's now.</i></p>

<p align="center">
  <a href="https://github.com/khavishauckaloo/fileitlater/actions/workflows/test.yml"><img src="https://github.com/khavishauckaloo/fileitlater/actions/workflows/test.yml/badge.svg" alt="tests"></a>
  <a href="https://github.com/khavishauckaloo/fileitlater/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/platform-Linux-lightgrey" alt="Linux">
  <img src="https://img.shields.io/badge/status-beta-orange" alt="beta">
</p>

A file organiser for Linux that works by rules. Pick a folder, say what to look for, what to do and when.
It can sort your Downloads as files arrive, rename photos, zip old logs or clear out installers you forgot
about, with a preview before you run anything by hand.

<p align="center">
  <img src="docs/screenshots/main.png" alt="The main window">
</p>

## Download

| | Link |
|---|---|
| Package for Debian and Ubuntu (x86_64, Python 3.14) | [fileitlater_amd64.deb](https://github.com/khavishauckaloo/fileitlater/releases/latest/download/fileitlater_amd64.deb) |
| Source, for other versions and distributions | [fileitlater-source.tar.gz](https://github.com/khavishauckaloo/fileitlater/releases/latest/download/fileitlater-source.tar.gz) |

**Beta.** Tested on Linux only, on x86_64 with GNOME and Python 3.14. Fedora, Arch and other desktops have
not been tried by hand. There is no Windows or macOS version.

## Install

**Package** (only for systems whose Python is 3.14):

```bash
sudo apt install ./fileitlater_amd64.deb
```

**From source** (Python 3.10 or newer, with the `venv` module):

```bash
mkdir fileitlater && tar -xzf fileitlater-source.tar.gz -C fileitlater --strip-components=1
cd fileitlater && ./install.sh
```

The source install goes into `~/.local` and downloads the libraries it needs. Use one method or the other,
not both. Then open **FileItLater** from your app menu, or run `fileitlater`.

**Remove it:** `sudo apt remove fileitlater` for the package; for a source install press **Uninstall** in
the app or run `fileitlater uninstall` (`--purge` also deletes your rules). Turn the background service off
before removing the package.

## Features

- **Conditions** on name, extension, file group, size, age, real file type, permission and folder totals
- **Actions:** move, copy, rename, sort, tidy names, compress (with an optional AES password), extract,
  Trash, notify, permissions, group, owner, lock, run a command, delete empty folders
- **Schedules:** as files arrive, at intervals, daily, weekly, monthly, on drive plug-in, or only on demand
- **Careful by design:** previews, no overwriting, unfinished and open files skipped, an activity log
- **Linux native:** systemd user service, inotify, D-Bus interface, tray icon, man page, Tab completion

## Screenshots

| Making a rule | Password-protected zip |
|---|---|
| ![New rule](docs/screenshots/new-rule.png) | ![Password zip](docs/screenshots/password-zip.png) |
| **Preview before anything moves** | **Activity log** |
| ![Preview](docs/screenshots/preview.png) | ![Activity](docs/screenshots/activity.png) |

## First rule

1. **Add a folder**, then press **+ New rule**.
2. Say **if** a file matches, **then** what to do, and **when**.
3. **File it now** shows a preview and runs the rules once.
4. **Start watching** lets them run by themselves. Turn the **background service** on to keep that going
   after the window closes and after a restart.

Rules run from top to bottom and the first match wins. A subfolder's own rules beat the parent's.
Green dot: rules are being applied. Yellow: rules exist but are not started. No dot: no rule applies there.
On stock GNOME the tray icon needs the AppIndicator extension.

## Rules in detail

| If | Means |
|---|---|
| name | the file's name starts with, contains or ends with some text |
| extension | the ending, such as `pdf` (several: `pdf, png`) |
| file group | a family of endings: Images, Videos, Music, Documents, Archives, Installers, Other |
| size | bigger than, smaller than or equal to, in KB, MB or GB |
| age (days) | how long since the file last changed |
| folder size | total size of the rule's folder |
| number of files in folder | more, fewer or exactly; subfolders count only if the rule includes them |
| real file type | what the content is, whatever the extension says |
| permission | runnable, read only, private, writable by others, locked |

**all** needs every condition, **any** needs one, **none** needs every condition to be false.

| Then | Means |
|---|---|
| Move to | takes the file to the folder you choose |
| Copy to | leaves it and puts a copy there |
| Rename | new name; `{name}` old name, `{ext}` ending, `{date}` last change |
| Sort into folders | makes subfolders by file group, extension or month; `.` means inside this folder |
| Compress | zip or tar.gz, each file or all in one; keeps or trashes the original; zip can have a password |
| Extract archive | unpacks zip and tar files into a new folder; refuses unsafe archives |
| Send to Trash | you can still restore it |
| Notify me | shows a notification and leaves files alone; other rules still apply |
| Tidy names | replaces or removes spaces, makes lowercase, adds `_001` numbers |
| Change permissions | read only, private, normal, runnable, or your own choice including setuid/setgid |
| Change group | to one of the groups you belong to |
| Change owner (admin) | asks for your password |
| Lock or unlock (admin) | a locked file cannot be changed, moved or deleted until unlocked; asks for your password |
| Run a command | runs your program on each matching file, once per version of the file |
| Delete empty folders | removes empty subfolders; automatic runs wait until one is an hour old |

**When:** as files arrive, every N seconds to months, once after N, daily, weekly, end of month,
or only when you ask.

A taken name gets a number, so nothing is overwritten. Hidden files, links, unfinished downloads and
Git projects are skipped.

**Passwords** are kept in your desktop keyring. Password zips use AES-256: open them with 7-Zip or an
archive manager that supports AES. If you forget the password, the files cannot be recovered.

A **Notify me** rule set to "as files arrive" tells you once, and again only when something new matches.

## Commands, admin actions and safety

**Run a command:** write the program and its arguments, for example `gzip -k {file}`. `{file}`, `{name}`,
`{folder}` and `{ext}` are filled in as single arguments, so a strange file name cannot add commands.
There is no shell: pipes and `>` do not work, so put those in a script and run the script.
A command has 120 seconds to finish.

**Admin actions** (owner, lock) and **setuid/setgid** only run when you press **File it now**, never in the
background. Only the system's `chown` and `chattr` run as administrator. Locking works on filesystems
such as ext4 and Btrfs, not on FAT or NTFS drives.

## Drives and D-Bus

**When the drive is plugged in** runs a rule when its folder on a removable drive appears. Start watching
it once. It also runs when the service starts and the drive is already there.

Other programs can use the D-Bus interface (`ListRules`, `Preview`, `Run`, `Paused`, `SetPaused`):

```bash
busctl --user call io.github.khavishauckaloo.FileItLater /io/github/khavishauckaloo/FileItLater \
  io.github.khavishauckaloo.FileItLater ListRules
```

Admin and setuid rules cannot be run this way.

## Ready-made rules, pause, export and import

- **Ready-made** adds common rules, such as **Clean my Downloads** (old installers to Trash, everything else
  sorted). Nothing runs until you start watching. In an already watched folder they arrive switched off.
- **Pause all** (also in the tray) stops automatic rules. **File it now** still works.
- **Export** saves your rules to a file. **Import** adds them switched off; passwords are not included.
  Only import files you trust, and read any command before you switch its rule on.

## Command line

```bash
fileitlater list
fileitlater preview "Invoices"
fileitlater run "Invoices"     # runs now, watched or not
fileitlater service-on         # or service-off
fileitlater pause              # or resume
fileitlater export rules.json  # or import
fileitlater selftest
man fileitlater
```

## Limits

- No undo. Check the preview; the Activity tab shows where files went.
- The engine uses inotify. It also checks once a minute, for age rules and network drives.
- A time missed while the PC was off runs once when the engine starts again.
- The engine will not move a file it put there in the last 24 hours, to stop circular rules.

## Development

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e . pytest
python -m pytest                 # unit and crash tests
fileitlater selftest             # every condition, action and schedule on temporary files (-v lists each)
fileitlater demo                 # opens the app on a temporary home and works through its screens
sh packaging/build-deb.sh        # builds dist/*.deb for this system's Python
```

[ARCHITECTURE.md](ARCHITECTURE.md) explains how it works and why. Bug reports are welcome in
[Issues](https://github.com/khavishauckaloo/fileitlater/issues); please include your distribution,
the output of `fileitlater selftest` and `journalctl --user -u fileitlater -n 50`.

## License

[MIT](LICENSE) © 2026 Khavish Auckaloo.

The app uses [PySide6](https://doc.qt.io/qtforpython-6/) (LGPL-3.0), Send2Trash (BSD), pyzipper (MIT) and
keyring (MIT). Each keeps its own license.
