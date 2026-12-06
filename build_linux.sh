#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
version="$(python3 -c 'import config; print(config.APP_VERSION)')"
python3 -m pip install -r requirements.txt pyinstaller
python3 tools/prepare_build_config.py
python3 tools/extract_reference_sprites.py
python3 tools/render_app_icon.py
pyinstaller --noconfirm --clean --onefile --windowed --add-data "assets:assets" --name CxWLauncher main.py

arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
mkdir -p dist/packages
cp install_linux.sh dist/
cp install_from_archive.sh dist/packages/CxWLauncher-install.sh
mkdir -p dist/assets/icons
cp assets/app_icon.png dist/assets/icons/cxwlauncher.png
tar -C dist -czf "dist/packages/CxWLauncher-linux-${arch}.tar.gz" CxWLauncher install_linux.sh assets/icons/cxwlauncher.png

if command -v dpkg-deb >/dev/null 2>&1; then
  pkg="dist/packages/deb-root"
  install -D -m 0755 dist/CxWLauncher "$pkg/usr/bin/cxwlauncher"
  install -D -m 0644 assets/app_icon.png "$pkg/usr/share/icons/hicolor/256x256/apps/cxwlauncher.png"
  install -D -m 0644 packaging/cxwlauncher.desktop "$pkg/usr/share/applications/cxwlauncher.desktop"
  install -D -m 0644 packaging/control "$pkg/DEBIAN/control"
  sed -i "s/^Architecture: all/Architecture: ${arch}/" "$pkg/DEBIAN/control"
  sed -i "s/^Version:.*/Version: ${version}/" "$pkg/DEBIAN/control"
  dpkg-deb --build "$pkg" "dist/packages/cxwlauncher_${arch}_${version}.deb"
  rm -rf "$pkg"
fi
echo "Packages are in dist/packages (portable tar.gz, .sh installer, and .deb when dpkg-deb is installed)."
