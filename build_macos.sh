#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
version="$(python3 -c 'import config; print(config.APP_VERSION)')"
python3 -m pip install -r requirements.txt pyinstaller
python3 tools/prepare_build_config.py
python3 tools/render_app_icon.py
pyinstaller --noconfirm --clean --windowed --icon assets/app_icon.icns \
  --add-data "assets:assets" \
  --add-data "wallp/java.png:wallp" \
  --add-data "wallp/rust.png:wallp" \
  --add-data "wallp/bedrock.png:wallp" \
  --add-data "wallp/dungeons2.png:wallp" \
  --add-data "wallp/dungeons.png:wallp" \
  --add-data "wallp/legends.png:wallp" \
  --name CxWLauncher \
  --osx-bundle-identifier com.cxw.launcher main.py
arch="$(uname -m)"
if [[ "$arch" == "aarch64" ]]; then arch="arm64"; fi
productbuild --component dist/CxWLauncher.app /Applications \
  "dist/CxWLaunchersetup-${arch}-${version}.pkg"
ditto -c -k --sequesterRsrc --keepParent dist/CxWLauncher.app \
  "dist/CxWLauncherPortable-macos-${arch}-${version}.zip"
echo "Selesai: dist/CxWLaunchersetup-${arch}-${version}.pkg dan dist/CxWLauncherPortable-macos-${arch}-${version}.zip"
