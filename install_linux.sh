#!/usr/bin/env bash
set -euo pipefail
source_dir="$(cd "$(dirname "$0")" && pwd)"
bin_dir="${XDG_BIN_HOME:-$HOME/.local/bin}"
app_dir="$HOME/.local/share/cxw-launcher"
mkdir -p "$bin_dir" "$app_dir" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/256x256/apps"
install -m 0755 "$source_dir/CxWLauncher" "$app_dir/CxWLauncher"
install -m 0644 "$source_dir/assets/icons/cxwlauncher.png" "$HOME/.local/share/icons/hicolor/256x256/apps/cxwlauncher.png"
ln -sf "$app_dir/CxWLauncher" "$bin_dir/cxwlauncher"
cat > "$HOME/.local/share/applications/cxwlauncher.desktop" <<EOF
[Desktop Entry]
Name=CxW Launcher
Comment=Minecraft Launcher
Exec=$app_dir/CxWLauncher
Icon=cxwlauncher
Terminal=false
Type=Application
Categories=Game;
EOF
echo "CxW Launcher installed. Start it from your app menu or run: cxwlauncher"
