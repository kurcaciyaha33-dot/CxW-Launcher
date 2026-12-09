#!/usr/bin/env bash
set -euo pipefail
package_dir="$(cd "$(dirname "$0")" && pwd)"
archive="$(find "$package_dir" -maxdepth 1 -type f -name 'CxWLauncher-linux-*.tar.gz' -print -quit)"
if [[ -z "$archive" ]]; then
  echo "Place this installer beside the CxWLauncher Linux .tar.gz archive." >&2
  exit 1
fi
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
tar -xzf "$archive" -C "$tmp"
bash "$tmp/install_linux.sh"
