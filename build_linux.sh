#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
version="$(python3 -c 'import config; print(config.APP_VERSION)')"

# Use an isolated environment: Debian/Ubuntu may block system-wide pip installs
# (PEP 668). Install python3-venv first if the venv module is not available.
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
fi
PYTHON="$PWD/.venv/bin/python"
PYINSTALLER="$PWD/.venv/bin/pyinstaller"
"$PYTHON" -m pip install --upgrade pip
"$PYTHON" -m pip install -r requirements.txt pyinstaller
"$PYTHON" tools/prepare_build_config.py
"$PYTHON" tools/extract_reference_sprites.py
"$PYTHON" tools/render_app_icon.py

# Use an onedir bundle so Qt plugins and the launcher assets remain beside the executable.
rm -rf build/CxWLauncher dist/CxWLauncher
"$PYINSTALLER" --noconfirm --clean --onedir --windowed \
  --add-data "assets:assets" \
  --add-data "wallp/java.png:wallp" \
  --add-data "wallp/rust.png:wallp" \
  --add-data "wallp/bedrock.png:wallp" \
  --add-data "wallp/dungeons2.png:wallp" \
  --add-data "wallp/dungeons.png:wallp" \
  --add-data "wallp/legends.png:wallp" \
  --name CxWLauncher main.py

arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
mkdir -p dist/packages dist/assets/icons
cp install_linux.sh dist/
cp assets/app_icon.png dist/assets/icons/cxwlauncher.png
tar -C dist -czf "$PWD/dist/packages/CxWLauncher-linux-${arch}.tar.gz" CxWLauncher install_linux.sh assets/icons/cxwlauncher.png
(
  cd dist
  zip -qr "packages/CxWLauncherPortable-linux-${arch}-${version}.zip" \
    CxWLauncher install_linux.sh assets/icons/cxwlauncher.png
)

if command -v dpkg-deb >/dev/null 2>&1; then
  pkg="dist/packages/deb-root"
  rm -rf "$pkg"
  install -d "$pkg/DEBIAN" "$pkg/opt/cxw-launcher" "$pkg/usr/bin" \
    "$pkg/usr/share/icons/hicolor/256x256/apps" "$pkg/usr/share/applications"
  cp -a dist/CxWLauncher/. "$pkg/opt/cxw-launcher/"
  cat > "$pkg/usr/bin/cxwlauncher" <<'LAUNCHER'
#!/usr/bin/env bash
set -u
APP_BIN="/opt/cxw-launcher/CxWLauncher"
LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/cxw-launcher"
mkdir -p "$LOG_DIR"
if [[ ! -x "$APP_BIN" ]]; then
  echo "CxW Launcher executable not found: $APP_BIN" >&2
  exit 127
fi
cd /opt/cxw-launcher
exec "$APP_BIN" "$@" >>"$LOG_DIR/launcher.log" 2>&1
LAUNCHER
  chmod 0755 "$pkg/usr/bin/cxwlauncher"
  install -m 0644 assets/app_icon.png "$pkg/usr/share/icons/hicolor/256x256/apps/cxwlauncher.png"
  install -m 0644 packaging/cxwlauncher.desktop "$pkg/usr/share/applications/cxwlauncher.desktop"
  install -m 0644 packaging/control "$pkg/DEBIAN/control"
  sed -i "s/^Architecture: all/Architecture: ${arch}/" "$pkg/DEBIAN/control"
  sed -i "s/^Version:.*/Version: ${version}/" "$pkg/DEBIAN/control"
  dpkg-deb --build "$pkg" "dist/packages/CxWLaunchersetup-${arch}-${version}.deb"
  rm -rf "$pkg"
fi

echo "Linux packages created in dist/packages."
