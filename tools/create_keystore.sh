#!/usr/bin/env bash
# Create the CxW Launcher Android release keystore ONCE and its base64 form
# for GitHub Actions secrets. Never commit the .jks or the .b64 file.
#
# Passwords are read from the environment (CXW_KEYSTORE_PASSWORD,
# CXW_KEY_PASSWORD) or prompted for - never from arguments or literals.
# The keystore is written outside the repo (default: ~/cxw-keystore/).
set -euo pipefail

OUT_DIR="${CXW_KEYSTORE_DIR:-$HOME/cxw-keystore}"
KEYSTORE="$OUT_DIR/cxw-launcher.jks"
B64_FILE="$OUT_DIR/cxw-launcher.jks.b64"
ALIAS="${CXW_KEY_ALIAS:-cxwlauncher}"

if [ -e "$KEYSTORE" ]; then
    echo "Refusing to overwrite existing keystore: $KEYSTORE" >&2
    echo "Move or delete it yourself if you really mean to create a new one." >&2
    exit 1
fi

if [ -z "${CXW_KEYSTORE_PASSWORD:-}" ]; then
    read -rsp "Keystore password: " CXW_KEYSTORE_PASSWORD
    echo >&2
    export CXW_KEYSTORE_PASSWORD
fi
if [ -z "${CXW_KEY_PASSWORD:-}" ]; then
    read -rsp "Key password: " CXW_KEY_PASSWORD
    echo >&2
    export CXW_KEY_PASSWORD
fi
if [ -z "${CXW_KEYSTORE_PASSWORD:-}" ] || [ -z "${CXW_KEY_PASSWORD:-}" ]; then
    echo "Both CXW_KEYSTORE_PASSWORD and CXW_KEY_PASSWORD are required." >&2
    exit 1
fi

command -v keytool >/dev/null 2>&1 || { echo "keytool not found on PATH (install a JDK)." >&2; exit 1; }

mkdir -p "$OUT_DIR"
chmod 700 "$OUT_DIR" 2>/dev/null || true

keytool -genkeypair \
    -alias "$ALIAS" \
    -keyalg RSA -keysize 4096 -validity 10000 \
    -keystore "$KEYSTORE" \
    -dname "CN=CoCo X Who?, O=CxW Launcher, C=ID" \
    -storepass:env CXW_KEYSTORE_PASSWORD \
    -keypass:env CXW_KEY_PASSWORD

chmod 600 "$KEYSTORE" 2>/dev/null || true

# Single-line base64 (no wrapping) for the CXW_KEYSTORE_BASE64 GitHub secret.
base64 < "$KEYSTORE" | tr -d '\n' > "$B64_FILE"
printf '\n' >> "$B64_FILE"
chmod 600 "$B64_FILE" 2>/dev/null || true

echo "Keystore created: $KEYSTORE (alias: $ALIAS)"
echo "Base64 written to: $B64_FILE"
echo "Next: set GitHub secrets CXW_KEY_ALIAS, CXW_KEY_PASSWORD,"
echo "CXW_KEYSTORE_PASSWORD and CXW_KEYSTORE_BASE64 (contents of the .b64 file)."
