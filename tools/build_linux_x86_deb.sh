#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ "${CXW_LINUX_X86_CONTAINER:-}" != "1" ]]; then
  root="$PWD"
  mkdir -p dist/packages
  python3 tools/prepare_build_config.py
  docker run --rm --platform linux/386 \
    -e CXW_LINUX_X86_CONTAINER=1 \
    -v "$root:/src" -w /src \
    i386/debian:bookworm-slim \
    /bin/bash /src/tools/build_linux_x86_deb.sh
  exit 0
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  ca-certificates dpkg-dev python3 python3-pip python3-pyqt6 \
  python3-pyqt6.qtsvg python3-pyqt6.qtwebengine python3-numpy python3-requests \
  libgl1 libegl1 libfontconfig1 libglib2.0-0 libdbus-1-3 libx11-6 libx11-xcb1 \
  libxcb1 libxkbcommon0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
  libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0

version="$(python3 -c 'import config; print(config.APP_VERSION)')"
stage="/tmp/cxw-launcher-i386"
rm -rf "$stage"
install -d "$stage/DEBIAN" "$stage/usr/share/cxw-launcher/vendor" \
  "$stage/usr/bin" "$stage/usr/share/icons/hicolor/256x256/apps" \
  "$stage/usr/share/applications"
cp ./*.py "$stage/usr/share/cxw-launcher/"
cp -a assets "$stage/usr/share/cxw-launcher/assets"
if [[ -f cxw_build_config.py ]]; then
  cp cxw_build_config.py "$stage/usr/share/cxw-launcher/"
fi
python3 -m pip install --break-system-packages --no-deps \
  --target "$stage/usr/share/cxw-launcher/vendor" minecraft-launcher-lib

cat > "$stage/usr/bin/cxwlauncher" <<'LAUNCHER'
#!/bin/sh
set -u
export PYTHONPATH="/usr/share/cxw-launcher/vendor${PYTHONPATH:+:$PYTHONPATH}"
LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/cxw-launcher"
mkdir -p "$LOG_DIR"
cd /usr/share/cxw-launcher
exec /usr/bin/python3 /usr/share/cxw-launcher/main.py "$@" >>"$LOG_DIR/launcher.log" 2>&1
LAUNCHER
chmod 0755 "$stage/usr/bin/cxwlauncher"
install -m 0644 assets/app_icon.png "$stage/usr/share/icons/hicolor/256x256/apps/cxwlauncher.png"
install -m 0644 packaging/cxwlauncher.desktop "$stage/usr/share/applications/cxwlauncher.desktop"
cat > "$stage/DEBIAN/control" <<CONTROL
Package: cxw-launcher
Version: ${version}
Section: games
Priority: optional
Architecture: i386
Depends: python3 (>= 3.11), python3-pyqt6, python3-pyqt6.qtsvg, python3-pyqt6.qtwebengine, python3-numpy, python3-requests, libgl1, libegl1, libfontconfig1, libglib2.0-0t64 | libglib2.0-0, libdbus-1-3, libx11-6, libx11-xcb1, libxcb1, libxkbcommon0, libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxcb-shape0, libxcb-xinerama0, libxcb-xkb1, libxkbcommon-x11-0
Maintainer: CoCo X Who? <cocoxwho@gmail.com>
Description: CxW Launcher for 32-bit Intel Linux
 A Minecraft-inspired launcher for Java Edition and other game editions.
CONTROL
mkdir -p dist/packages
dpkg-deb --build --root-owner-group "$stage" dist/packages/CxWLauncher-Linux-x86.deb
