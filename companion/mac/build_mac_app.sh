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
  <string>Afterimage</string>
  <key>CFBundleIdentifier</key>
  <string>local.afterimage.companion</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Afterimage</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>0.11.1</string>
  <key>CFBundleVersion</key>
  <string>0.11.1</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSAppleEventsUsageDescription</key>
  <string>Afterimage reads the notes you choose from Notes, only when you ask it to. Your notes are never changed.</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
PLIST

# Drawn from app_icon.svg and kept in the repository, so every Mac shows exactly the same picture.
cp "$SCRIPT_DIR/Afterimage.icns" "$OUTPUT_APP/Contents/Resources/Afterimage.icns"

cat > "$OUTPUT_APP/Contents/MacOS/Afterimage" <<LAUNCHER
#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="${REPO_ROOT}"
LOG_FILE="\$HOME/Library/Logs/Afterimage Companion.log"
mkdir -p "\${LOG_FILE%/*}"

if [[ -x "\$REPO_ROOT/companion/.venv/bin/python" ]]; then
  PY="\$REPO_ROOT/companion/.venv/bin/python"
else
  PY="\$(command -v python3)"
fi

export PYTHONPATH="\$REPO_ROOT:\${PYTHONPATH:-}"
# Imported rather than run as a file, so that Python can keep the compiled copy of it too.
exec "\$PY" -c "from companion.mac.launch_mac import main; main()" >> "\$LOG_FILE" 2>&1
LAUNCHER

chmod +x "$OUTPUT_APP/Contents/MacOS/Afterimage"

# The Dock remembers an app's old picture until the app is announced again.
touch "$OUTPUT_APP"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [[ -x "$LSREGISTER" ]]; then "$LSREGISTER" -f "$OUTPUT_APP" >/dev/null 2>&1 || true; fi
echo "Built macOS app bundle: $OUTPUT_APP"
