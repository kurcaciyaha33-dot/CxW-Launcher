#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -m pip install -r requirements.txt pyinstaller
python3 tools/prepare_build_config.py
python3 tools/render_app_icon.py
pyinstaller --noconfirm --clean --windowed --icon assets/app_icon.icns \
  --add-data "assets:assets" --name CxWLauncher \
  --osx-bundle-identifier com.cxw.launcher main.py
echo "Selesai: dist/CxWLauncher.app"
