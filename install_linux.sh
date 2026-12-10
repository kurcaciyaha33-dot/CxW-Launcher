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

# The bundled Qt binary loads distro libraries (EGL/GL/X11/xcb) that are not
# shipped in the archive. On Debian/Ubuntu they come from apt; offer to
# install the missing ones instead of letting the launcher fail silently.
GLIB_PKG="libglib2.0-0"
if command -v apt-cache >/dev/null 2>&1 && apt-cache show libglib2.0-0t64 >/dev/null 2>&1; then
  GLIB_PKG="libglib2.0-0t64"
fi
RUNTIME_PKGS=(libegl1 libgl1 libfontconfig1 "$GLIB_PKG" libdbus-1-3 libx11-6 libx11-xcb1
  libxcb1 libxkbcommon0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0
  libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0)
if command -v apt-get >/dev/null 2>&1 && command -v dpkg >/dev/null 2>&1; then
  MISSING_PKGS=()
  for pkg in "${RUNTIME_PKGS[@]}"; do
    dpkg -s "$pkg" >/dev/null 2>&1 || MISSING_PKGS+=("$pkg")
  done
  if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
    echo "Missing runtime libraries: ${MISSING_PKGS[*]}"
    echo "Install them with:"
    echo "  sudo apt update && sudo apt install -y ${RUNTIME_PKGS[*]}"
    install_deps=""
    if [[ "${CXW_INSTALL_DEPS:-}" == "1" ]]; then
      install_deps="y"
    elif [[ -t 0 && "${CXW_SKIP_DEPS:-}" != "1" ]]; then
      read -r -p "Install them now with sudo apt? [y/N] " install_deps || install_deps=""
    fi
    if [[ "$install_deps" =~ ^[Yy]$ ]]; then
      sudo apt-get update
      sudo apt-get install -y "${RUNTIME_PKGS[@]}"
    else
      echo "Continuing without them; CxW Launcher will not start until they are installed."
    fi
  fi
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
APP_BIN="\$APP_DIR/CxWLauncher"
MISSING_LIBS="\$( { ldd "\$APP_BIN" 2>/dev/null; find "\$APP_DIR" -name 'libqxcb.so' -exec ldd {} + 2>/dev/null; } | grep 'not found' | sort -u || true )"
if [[ -n "\$MISSING_LIBS" ]]; then
  {
    echo "CxW Launcher cannot start: system libraries are missing:"
    echo "\$MISSING_LIBS"
    GLIB_PKG="libglib2.0-0"
    apt-cache show libglib2.0-0t64 >/dev/null 2>&1 && GLIB_PKG="libglib2.0-0t64"
    echo "Install them with:"
    echo "  sudo apt update && sudo apt install -y libegl1 libgl1 libfontconfig1 \$GLIB_PKG libdbus-1-3 libx11-6 libx11-xcb1 libxcb1 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0 libxkbcommon0"
  } | tee -a "\$LOG_DIR/launcher.log" >&2
  exit 1
fi
cd "\$APP_DIR"
exec "\$APP_BIN" "\$@" >>"\$LOG_DIR/launcher.log" 2>&1
LAUNCHER
chmod 0755 "$bin_dir/cxwlauncher"

cat > "$HOME/.local/share/applications/cxwlauncher.desktop" <<DESKTOP
[Desktop Entry]
Name=CxW Launcher
Comment=CxW Launcher
Exec=$bin_dir/cxwlauncher
Icon=cxwlauncher
Terminal=false
Type=Application
Categories=Game;
StartupNotify=true
StartupWMClass=CxWLauncher
DESKTOP

echo "CxW Launcher installed. Run: $bin_dir/cxwlauncher"
echo "Crash log: $state_dir/launcher.log"
if [[ ":$PATH:" != *":$bin_dir:"* ]]; then
  echo "Add $bin_dir to PATH to run cxwlauncher from a terminal."
fi
