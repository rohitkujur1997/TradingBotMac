#!/bin/bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
destination="${1:-$HOME/Applications}"
bundle="$destination/Binocular Notifications.app"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
output="$stage/Binocular Notifications.app"
mkdir -p "$output/Contents/MacOS" "$output/Contents/Resources" "$destination"
cat > "$output/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>local.binocular.terminal.notifications</string>
<key>CFBundleName</key><string>Binocular Notifications</string>
<key>CFBundleDisplayName</key><string>Binocular Trading Terminal</string>
<key>CFBundleExecutable</key><string>BinocularNotificationBridge</string>
<key>CFBundleIconFile</key><string>icon.icns</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>LSUIElement</key><true/>
</dict></plist>
PLIST
cp "$root/../desktop/src-tauri/icons/icon.icns" "$output/Contents/Resources/icon.icns"
xcrun swiftc -target "$(uname -m)-apple-macosx13.0" -module-cache-path "$stage/module-cache" -O "$root/NotificationBridge.swift" -o "$output/Contents/MacOS/BinocularNotificationBridge"
codesign --force --sign "${BINOCULAR_SIGNING_IDENTITY:--}" "$output"
codesign --verify --strict "$output"
ditto "$output" "$bundle"
registrar=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister
if [[ -x "$registrar" ]]; then
    "$registrar" -f "$bundle"
fi
printf '%s\n' "$bundle"
