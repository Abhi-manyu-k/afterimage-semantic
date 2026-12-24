#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPANION_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$COMPANION_DIR/.." && pwd)"
OUTPUT_APP="$HOME/Applications/Afterimage.app"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --output)
      OUTPUT_APP="$2"
      shift 2
      ;;
    *)
      echo "Usage: $0 [--output /path/to/Afterimage.app]" >&2
      exit 1
      ;;
  esac
done

mkdir -p "$OUTPUT_APP/Contents/MacOS" "$OUTPUT_APP/Contents/Resources"

cat > "$OUTPUT_APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleDisplayName</key>
  <string>Afterimage</string>
  <key>CFBundleExecutable</key>
  <string>Afterimage</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>local.afterimage.companion</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Afterimage</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>0.6.0</string>
  <key>CFBundleVersion</key>
  <string>0.6.0</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSAppleEventsUsageDescription</key>
  <string>Afterimage reads the notes you choose from Notes, only when you ask it to. Your notes are never changed.</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
PLIST

cp "$SCRIPT_DIR/app_icon.svg" "$OUTPUT_APP/Contents/Resources/app_icon.svg"

# Optional macOS .icns icon generation when native macOS tools are present.
if command -v qlmanage >/dev/null 2>&1 && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  TMP_ICON_DIR="$(mktemp -d)"
  ICONSET="$TMP_ICON_DIR/AppIcon.iconset"
  mkdir -p "$ICONSET"
  if qlmanage -t -s 1024 -o "$TMP_ICON_DIR" "$SCRIPT_DIR/app_icon.svg" >/dev/null 2>&1; then
    BASE_PNG="$TMP_ICON_DIR/app_icon.svg.png"
    if [[ -f "$BASE_PNG" ]]; then
      for sz in 16 32 128 256 512; do
        sips -z "$sz" "$sz" "$BASE_PNG" --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null 2>&1 || true
        dbl=$((sz * 2))
        sips -z "$dbl" "$dbl" "$BASE_PNG" --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null 2>&1 || true
      done
      iconutil -c icns "$ICONSET" -o "$OUTPUT_APP/Contents/Resources/AppIcon.icns" >/dev/null 2>&1 || true
    fi
  fi
  rm -rf "$TMP_ICON_DIR"
fi

cat > "$OUTPUT_APP/Contents/MacOS/Afterimage" <<LAUNCHER
#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="${REPO_ROOT}"
LOG_FILE="\$HOME/Library/Logs/Afterimage Companion.log"
mkdir -p "\$(dirname "\$LOG_FILE")"

if [[ -x "\$REPO_ROOT/companion/.venv/bin/python" ]]; then
  PY="\$REPO_ROOT/companion/.venv/bin/python"
else
  PY="\$(command -v python3)"
fi

export PYTHONPATH="\$REPO_ROOT:\${PYTHONPATH:-}"
exec "\$PY" -m companion.mac.launch_mac >> "\$LOG_FILE" 2>&1
LAUNCHER

chmod +x "$OUTPUT_APP/Contents/MacOS/Afterimage"
echo "Built macOS app bundle: $OUTPUT_APP"
