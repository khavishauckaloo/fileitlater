#!/bin/sh
# Builds dist/fileitlater_<version>_<arch>.deb. Build on the same kind of system you will install on:
# some bundled libraries are tied to that system's Python version.
set -eu
cd "$(dirname "$0")/.."
py=${PYTHON:-/usr/bin/python3}  # the system Python the package will run on
version=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
arch=$(dpkg --print-architecture)
work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT
root="${work:?}/pkg"
lib="$root/opt/fileitlater/lib"
mkdir -p "$lib" "$root/DEBIAN" "$root/usr/bin" "$root/usr/share/applications" \
    "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/man/man1" \
    "$root/usr/share/bash-completion/completions" "$root/usr/share/dbus-1/services" "$root/usr/share/doc/fileitlater"

echo "==> Collecting the app and its libraries"
"$py" -m venv "$work/venv"
"$work/venv/bin/pip" install --quiet --target "$lib" .
rm -rf "${lib:?}/bin"
find "${lib:?}" -name __pycache__ -type d -prune -exec rm -rf {} +

echo "==> Adding the launcher, menu entry, icon, man page, completion and D-Bus file"
pyver=$("$py" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
# name the exact Python the bundled libraries were installed with
printf '#!/usr/bin/python%s\n' "$pyver" > "$root/usr/bin/fileitlater"
cat >> "$root/usr/bin/fileitlater" <<'PY'
import os
import sys

sys.path.insert(0, "/opt/fileitlater/lib")
os.environ["FILEITLATER_BIN"] = "/usr/bin/fileitlater"

from fileitlater.cli import main

sys.exit(main())
PY
chmod 755 "$root/usr/bin/fileitlater"
cat > "$root/usr/share/applications/fileitlater.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=FileItLater
GenericName=File organiser
Comment=You said later. It's now.
Exec=/usr/bin/fileitlater gui
Icon=fileitlater
Terminal=false
Categories=Utility;
StartupWMClass=fileitlater
DESKTOP
cp fileitlater/icon.svg "$root/usr/share/icons/hicolor/scalable/apps/fileitlater.svg"
gzip -9nc fileitlater/share/fileitlater.1 > "$root/usr/share/man/man1/fileitlater.1.gz"
cp fileitlater/share/completion.bash "$root/usr/share/bash-completion/completions/fileitlater"
cat > "$root/usr/share/dbus-1/services/io.github.khavishauckaloo.FileItLater.service" <<'DBUS'
[D-BUS Service]
Name=io.github.khavishauckaloo.FileItLater
Exec=/usr/bin/fileitlater dbus
DBUS
cp README.md ARCHITECTURE.md "$root/usr/share/doc/fileitlater/"
cp LICENSE "$root/usr/share/doc/fileitlater/copyright"

chmod -R u=rwX,go=rX "$root"
cat > "$root/DEBIAN/control" <<CONTROL
Package: fileitlater
Version: $version
Architecture: $arch
Maintainer: Khavish Auckaloo <a.khavish.personal@gmail.com>
Depends: python$pyver, libxcb-cursor0, libnotify-bin, file, libegl1, libgl1, libfontconfig1, libdbus-1-3, libxkbcommon0, libxkbcommon-x11-0, libx11-6, libx11-xcb1, libxcb-glx0, libxcb-icccm4, libxcb-keysyms1, libxcb-randr0, libxcb-shape0, libxcb-sync1, libxcb-xfixes0, libxcb-xkb1, libwayland-client0, libwayland-cursor0, libwayland-egl1, libgssapi-krb5-2, libwayland-server0
Recommends: pkexec
Installed-Size: $(du -sk "$root" | cut -f1)
Section: utils
Priority: optional
Description: rule-based file organiser for Linux
 Move, sort, rename, compress and tidy files with rules, run by a systemd
 user service that uses inotify. Libraries are bundled in /opt/fileitlater.
CONTROL

echo "==> Building the package"
mkdir -p dist
dpkg-deb --root-owner-group --build "$root" "dist/fileitlater_${version}_${arch}.deb"
echo "Install with: sudo apt install ./dist/fileitlater_${version}_${arch}.deb"
