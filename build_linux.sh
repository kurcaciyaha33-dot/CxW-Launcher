#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != "Linux" ]]; then
  echo "build_linux.sh must run on a Linux host." >&2
  exit 1
fi
version="$(python3 -c 'import config; print(config.APP_VERSION)')"

# Use an isolated environment: Debian/Ubuntu may block system-wide pip installs
# (PEP 668). Install python3-venv first if the venv module is not available.
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv || {
    echo "Could not create the build environment. Install python3-venv and retry." >&2
    exit 1
  }
fi
PYTHON="$PWD/.venv/bin/python"
PYINSTALLER="$PWD/.venv/bin/pyinstaller"
if ! command -v zip >/dev/null 2>&1; then
  echo "The zip utility is required to create the portable Linux package." >&2
  exit 1
fi
"$PYTHON" -m pip install --upgrade pip
"$PYTHON" -m pip install -r requirements.txt pyinstaller
"$PYTHON" tools/prepare_build_config.py
QT_QPA_PLATFORM=offscreen "$PYTHON" tools/extract_reference_sprites.py
QT_QPA_PLATFORM=offscreen "$PYTHON" tools/build_installation_sprite_sheet.py
QT_QPA_PLATFORM=offscreen "$PYTHON" tools/render_app_icon.py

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
  --add-data "LICENSE:." \
  --add-data "COPYING.LESSER:." \
  --add-data "NOTICE.md:." \
  --add-data "THIRD_PARTY_LICENSES.md:." \
  --name CxWLauncher main.py

if ! command -v cargo >/dev/null 2>&1; then
  echo "The CxW Rust System build needs the stable Rust toolchain (cargo)." >&2
  exit 1
fi
cargo build --locked --release --manifest-path rust-edition/Cargo.toml \
  -p horizon-game --bin CxW-Rust-System -p horizon-prepare --bin CxW-Rust-System-Prepare
install -m 0755 rust-edition/target/release/CxW-Rust-System dist/CxWLauncher/CxW-Rust-System
install -m 0755 rust-edition/target/release/CxW-Rust-System-Prepare dist/CxWLauncher/CxW-Rust-System-Prepare
cp rust-edition/research-lock.json dist/CxWLauncher/research-lock.json
cp -a rust-edition/mods dist/CxWLauncher/mods

arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
case "$arch" in
  amd64|x86_64|x64) arch="amd64" ;;
  arm64|aarch64) arch="arm64" ;;
  *) echo "Unsupported Linux architecture: $arch" >&2; exit 1 ;;
esac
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
# Fail loudly (instead of only in the log) when distro libraries are missing,
# with the exact apt command that installs them.
MISSING_LIBS="$( { ldd "$APP_BIN" 2>/dev/null; find "$(dirname "$APP_BIN")" -name 'libqxcb.so' -exec ldd {} + 2>/dev/null; } | grep 'not found' | sort -u || true )"
if [[ -n "$MISSING_LIBS" ]]; then
  {
    echo "CxW Launcher cannot start: system libraries are missing:"
    echo "$MISSING_LIBS"
    GLIB_PKG="libglib2.0-0"
    apt-cache show libglib2.0-0t64 >/dev/null 2>&1 && GLIB_PKG="libglib2.0-0t64"
    echo "Install them with:"
    echo "  sudo apt update && sudo apt install -y libegl1 libgl1 libfontconfig1 $GLIB_PKG libdbus-1-3 libx11-6 libx11-xcb1 libxcb1 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0 libxkbcommon0"
  } | tee -a "$LOG_DIR/launcher.log" >&2
  exit 1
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
echo "Install the .deb with apt so dependencies are resolved automatically:"
echo "  sudo apt install ./dist/packages/CxWLaunchersetup-${arch}-${version}.deb"
echo "Plain 'dpkg -i' does not install dependencies; repair an unconfigured"
echo "package left by dpkg -i with:  sudo apt -f install"
