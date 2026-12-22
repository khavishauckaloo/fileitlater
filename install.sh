#!/bin/sh
# Installs for the current user only. sudo is used for one system library, if it is missing.
set -e
export PYTHONUNBUFFERED=1  # keep messages in the order things happen
src=$(cd "$(dirname "$0")" && pwd)
app="${XDG_DATA_HOME:-$HOME/.local/share}/fileitlater"
bin="$HOME/.local/bin"

step() { printf '\n==> %s\n' "$1"; }
trap 'code=$?; [ $code -eq 0 ] || printf "\nInstall FAILED (exit %s). The error is above.\n" $code' EXIT

step "1/6 Checking Python"
python3 --version
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10 or newer is needed")'

step "2/6 Checking the system library for window buttons and notifications"
if { ldconfig -p 2>/dev/null || /sbin/ldconfig -p 2>/dev/null; } | grep -q libxcb-cursor; then
    echo "already installed"
elif command -v apt >/dev/null; then
    echo "Running: sudo apt install libxcb-cursor0"
    echo "Type your password if asked. This is the only step that needs it."
    sudo apt install -y libxcb-cursor0 || echo "Could not install it. FileItLater will still be installed; run the command yourself later."
else
    echo "apt was not found. Install the xcb cursor library with your package manager."
fi

if ! command -v notify-send >/dev/null && command -v apt >/dev/null; then
    echo "Running: sudo apt install libnotify-bin (for notifications)"
    sudo apt install -y libnotify-bin || echo "Could not install it. Notify rules will not work until you do."
fi

for need in file:file pkexec:pkexec; do
    if ! command -v "${need%%:*}" >/dev/null; then
        echo "Note: '${need%%:*}' is missing. Install it with: sudo apt install ${need##*:}"
    fi
done

step "3/6 Creating a private environment in $app/venv"
mkdir -p "$app" "$bin"
python3 -m venv "$app/venv"
echo "done"

step "4/6 Installing FileItLater and its libraries (first time: a large download)"
"$app/venv/bin/pip" install --upgrade "$src"
# replace the app's own files even when the version number has not changed
"$app/venv/bin/pip" install --no-deps --force-reinstall "$src"

step "5/6 Adding the command, app menu entry, icon and desktop shortcut"
ln -sfv "$app/venv/bin/fileitlater" "$bin/fileitlater"
"$app/venv/bin/python" -m fileitlater integrate

step "6/6 Restarting the background service and tray icon if they are running"
if command -v systemctl >/dev/null && systemctl --user is-active --quiet fileitlater.service; then
    # the old tray icon still runs the old code
    pkill -u "$(id -u)" -f -- "-m fileitlater tray" || true
    sleep 1
    # rewrites the service file too, so new settings in it take effect
    "$app/venv/bin/python" -m fileitlater service-on
else
    echo "not running: turn it on inside the app"
fi

printf '\nIf the app icon does not show in your app menu: log out and log back in.\n'
printf 'If the desktop shortcut does not open: right-click it and choose "Allow Launching".\n'
printf '\nInstalled. Open FileItLater from your app menu, or run: fileitlater\n'
case ":$PATH:" in *":$bin:"*) ;; *) echo "Note: add $bin to your PATH (logging out and in usually does it)." ;; esac
