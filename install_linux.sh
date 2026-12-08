#!/usr/bin/env bash
set -euo pipefail
source_dir="$(cd "$(dirname "$0")" && pwd)"
bin_dir="${XDG_BIN_HOME:-$HOME/.local/bin}"
app_dir="$HOME/.local/share/cxw-launcher"
state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/cxw-launcher"
mkdir -p "$bin_dir" "$app_dir" "$state_dir" \
  "$HOME/.local/share/applications" \
  "$HOME/.local/share/icons/hicolor/256x256/apps"

if [[ ! -x "$source_dir/CxWLauncher/CxWLauncher" ]]; then
  echo "Invalid archive: CxWLauncher/CxWLauncher executable is missing." >&2
  exit 1
fi
rm -rf "$app_dir/CxWLauncher"
mkdir -p "$app_dir/CxWLauncher"
cp -a "$source_dir/CxWLauncher/." "$app_dir/CxWLauncher/"
install -m 0644 "$source_dir/assets/icons/cxwlauncher.png" \
  "$HOME/.local/share/icons/hicolor/256x256/apps/cxwlauncher.png"

cat > "$bin_dir/cxwlauncher" <<LAUNCHER
#!/usr/bin/env bash
set -u
APP_DIR="$app_dir/CxWLauncher"
LOG_DIR="\${XDG_STATE_HOME:-\$HOME/.local/state}/cxw-launcher"
mkdir -p "\$LOG_DIR"
cd "\$APP_DIR"
exec "\$APP_DIR/CxWLauncher" "\$@" >>"\$LOG_DIR/launcher.log" 2>&1
LAUNCHER
chmod 0755 "$bin_dir/cxwlauncher"

cat > "$HOME/.local/share/applications/cxwlauncher.desktop" <<DESKTOP
[Desktop Entry]
Name=CxW Launcher
Comment=Minecraft Launcher
Exec=$bin_dir/cxwlauncher
Icon=cxwlauncher
Terminal=false
Type=Application
Categories=Game;
StartupNotify=true
DESKTOP

echo "CxW Launcher installed. Run: $bin_dir/cxwlauncher"
echo "Crash log: $state_dir/launcher.log"
if [[ ":$PATH:" != *":$bin_dir:"* ]]; then
  echo "Add $bin_dir to PATH to run cxwlauncher from a terminal."
fi
