#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SRC="${SCRIPT_DIR}/BywayMenuBar.swift"
APP_VERSION="${MENUBAR_VERSION:-$(/usr/bin/python3 -c 'import re, pathlib, sys; m = re.search(r"__version__\s*=\s*\"([^\"]+)\"", pathlib.Path(sys.argv[1]).read_text()); print(m.group(1) if m else "0.2.0")' "${REPO_ROOT}/mihomo_mac/__init__.py" 2>/dev/null || echo "0.2.0")}"
APP_DIR="${MENUBAR_APP_DIR:-$HOME/Applications/Byway.app}"
ARCH="${MENUBAR_ARCH:-native}"
CONTENTS_DIR="${APP_DIR}/Contents"
MACOS_DIR="${CONTENTS_DIR}/MacOS"
BIN_PATH="${MACOS_DIR}/Byway"
TMP_APP="${APP_DIR}.tmp.$$"

mkdir -p "$(dirname "$APP_DIR")"
rm -rf "$TMP_APP"
mkdir -p "${TMP_APP}/Contents/MacOS" "${TMP_APP}/Contents/Resources"

cat > "${TMP_APP}/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleExecutable</key>
    <string>Byway</string>
    <key>CFBundleIdentifier</key>
    <string>dev.byway.menubar</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>Byway</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>${APP_VERSION}</string>
    <key>CFBundleVersion</key>
    <string>${APP_VERSION}</string>
    <key>LSMinimumSystemVersion</key>
    <string>13.0</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
EOF

compile_arch() {
    local target_arch="$1"
    local out_bin="$2"
    /usr/bin/swiftc \
        -O \
        -target "${target_arch}-apple-macosx13.0" \
        -framework AppKit \
        -framework Foundation \
        "$SRC" \
        -o "$out_bin"
}

if [[ "$ARCH" == "native" ]]; then
    host_arch="$(uname -m)"
    if [[ "$host_arch" == "arm64" || "$host_arch" == "x86_64" ]]; then
        ARCH="$host_arch"
    else
        echo "Unsupported host arch: $host_arch" >&2
        exit 1
    fi
fi

if [[ "$ARCH" == "universal" ]]; then
    echo "Compiling ${SRC} -> universal (arm64 + x86_64) Byway.app ..."
    compile_arch "arm64" "${TMP_APP}/Contents/MacOS/Byway.arm64"
    compile_arch "x86_64" "${TMP_APP}/Contents/MacOS/Byway.x86_64"
    /usr/bin/lipo -create \
        "${TMP_APP}/Contents/MacOS/Byway.arm64" \
        "${TMP_APP}/Contents/MacOS/Byway.x86_64" \
        -output "${TMP_APP}/Contents/MacOS/Byway"
    rm -f "${TMP_APP}/Contents/MacOS/Byway.arm64" "${TMP_APP}/Contents/MacOS/Byway.x86_64"
elif [[ "$ARCH" == "arm64" || "$ARCH" == "x86_64" ]]; then
    echo "Compiling ${SRC} -> ${ARCH} Byway.app ..."
    compile_arch "$ARCH" "${TMP_APP}/Contents/MacOS/Byway"
else
    echo "Invalid MENUBAR_ARCH=${ARCH} (expected native, arm64, x86_64, or universal)" >&2
    exit 1
fi

/usr/bin/codesign --force --sign - "$TMP_APP" >/dev/null 2>&1 || true

rm -rf "$APP_DIR"
mv "$TMP_APP" "$APP_DIR"

echo "Built: ${APP_DIR}"
/usr/bin/file "$BIN_PATH"
