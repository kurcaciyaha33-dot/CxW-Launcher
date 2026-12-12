#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "build_macos.sh must run on macOS." >&2
  exit 1
fi
version="$(python3 -c 'import config; print(config.APP_VERSION)')"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv || {
    echo "Could not create the build environment with python3 -m venv." >&2
    exit 1
  }
fi
PYTHON="$PWD/.venv/bin/python"
"$PYTHON" -m pip install --upgrade pip
"$PYTHON" -m pip install -r requirements.txt pyinstaller
"$PYTHON" tools/prepare_build_config.py
QT_QPA_PLATFORM=offscreen "$PYTHON" tools/extract_reference_sprites.py
QT_QPA_PLATFORM=offscreen "$PYTHON" tools/build_installation_sprite_sheet.py
QT_QPA_PLATFORM=offscreen "$PYTHON" tools/render_app_icon.py
"$PYTHON" -m PyInstaller --noconfirm --clean --windowed --icon assets/app_icon.icns \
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
  --name CxWLauncher \
  --osx-bundle-identifier com.cocoxwho.cxwlauncher main.py
if ! command -v cargo >/dev/null 2>&1; then
  echo "The CxW Rust System build needs the stable Rust toolchain (cargo)." >&2
  exit 1
fi
cargo build --locked --release --manifest-path rust-edition/Cargo.toml \
  -p horizon-game --bin CxW-Rust-System -p horizon-prepare --bin CxW-Rust-System-Prepare
install -m 0755 rust-edition/target/release/CxW-Rust-System \
  dist/CxWLauncher.app/Contents/MacOS/CxW-Rust-System
install -m 0755 rust-edition/target/release/CxW-Rust-System-Prepare \
  dist/CxWLauncher.app/Contents/MacOS/CxW-Rust-System-Prepare
cp rust-edition/research-lock.json \
  dist/CxWLauncher.app/Contents/MacOS/research-lock.json
cp -a rust-edition/mods dist/CxWLauncher.app/Contents/MacOS/mods
arch="$(uname -m)"
case "$arch" in
  arm64|aarch64) arch="arm64" ;;
  x86_64) arch="x86_64" ;;
  *) echo "Unsupported macOS architecture: $arch" >&2; exit 1 ;;
esac
productbuild --component dist/CxWLauncher.app /Applications \
  "dist/CxWLaunchersetup-${arch}-${version}.pkg"
ditto -c -k --sequesterRsrc --keepParent dist/CxWLauncher.app \
  "dist/CxWLauncherPortable-macos-${arch}-${version}.zip"
echo "Selesai: dist/CxWLaunchersetup-${arch}-${version}.pkg dan dist/CxWLauncherPortable-macos-${arch}-${version}.zip"
