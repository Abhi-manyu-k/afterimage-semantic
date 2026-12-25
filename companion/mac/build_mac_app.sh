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
  <string>0.13.0</string>
  <key>CFBundleVersion</key>
  <string>0.13.0</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSAppleEventsUsageDescription</key>
  <string>Afterimage reads the notes you choose from Notes, only when you ask it to. Your notes are never changed.</string>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
PLIST

# Drawn from app_icon.svg and kept in the repository, so every Mac shows exactly the same picture.
cp "$SCRIPT_DIR/Afterimage.icns" "$OUTPUT_APP/Contents/Resources/Afterimage.icns"

# A Mac's Python is an app of its own, and Stage Manager shows that app's picture, a rocket, whatever the Dock has been told.
# The same Python opened through a link in here is Afterimage to the Mac. The link is only kept if this Mac says so itself.
NAMED="$OUTPUT_APP/Contents/MacOS/python"
OPENING="$HOME/Library/Application Support/Afterimage Companion/.opening"  # see the launcher below
VENV_PY="$REPO_ROOT/companion/.venv/bin/python"
rm -f "$NAMED"
INNER=""
if [[ -x "$VENV_PY" ]]; then
  INNER="$("$VENV_PY" -c 'import sys, sysconfig; print(sys.base_prefix + "/Resources/Python.app/Contents/MacOS/" + (sysconfig.get_config_var("PYTHONFRAMEWORK") or "-"))' 2>/dev/null || true)"
fi
if [[ -n "$INNER" && -x "$INNER" ]]; then
  ln -s "$INNER" "$NAMED"
  if __PYVENV_LAUNCHER__="$VENV_PY" "$NAMED" -c 'import sys, webview; from Foundation import NSBundle; sys.exit(NSBundle.mainBundle().bundleIdentifier() != "local.afterimage.companion" or sys.prefix == sys.base_prefix)' >/dev/null 2>&1; then
    # The Mac files a page's own storage (an answer half typed, the view last used) and the window's size under the app's
    # name, so far Python's. They are copied across once, or an unfinished answer would seem to be gone.
    WAS="$("$VENV_PY" -c 'import plistlib, sys; print(plistlib.load(open(sys.argv[1], "rb"))["CFBundleIdentifier"])' "${INNER%/MacOS/*}/Info.plist" 2>/dev/null || true)"
    KEPT="$HOME/Library/WebKit"
    if [[ -n "$WAS" && -d "$KEPT/$WAS" && ( -e "$OPENING" || ! -e "$KEPT/local.afterimage.companion" ) ]]; then
      COPY="$(mktemp -d "$KEPT/afterimage.XXXXXX")"
      if cp -Rp "$KEPT/$WAS/." "$COPY/"; then
        if [[ -e "$KEPT/local.afterimage.companion" ]]; then mv "$KEPT/local.afterimage.companion" "$COPY.before"; fi
        mv "$COPY" "$KEPT/local.afterimage.companion"
      else
        rm -rf "$COPY"
        rm -f "$NAMED"
        echo "Keeping Python's picture in Stage Manager: the page's own storage couldn't be copied." >&2
      fi
      FRAME="$(defaults read "$WAS" "NSWindow Frame Afterimage" 2>/dev/null || true)"
      if [[ -n "$FRAME" ]]; then defaults write local.afterimage.companion "NSWindow Frame Afterimage" -string "$FRAME" 2>/dev/null || true; fi
    fi
  else
    rm -f "$NAMED"
  fi
fi
rm -f "$OPENING"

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
if [[ "\$(uname -m)" == "arm64" ]]; then
  P_CORES="\$(sysctl -n hw.perflevel0.physicalcpu 2>/dev/null || echo 4)"
  export VECLIB_MAXIMUM_THREADS="\${VECLIB_MAXIMUM_THREADS:-\$P_CORES}"
  export OPENBLAS_NUM_THREADS="\${OPENBLAS_NUM_THREADS:-\$P_CORES}"
  export OMP_NUM_THREADS="\${OMP_NUM_THREADS:-\$P_CORES}"
fi

# Open under Afterimage's own name and picture where that works. The app takes the mark away once its page is up; if the mark is
# still there the next time, that way didn't get as far as a page, and the app opens as plain Python instead.
NAMED="\${0%/*}/python"
OPENING="\$HOME/Library/Application Support/Afterimage Companion/.opening"
if [[ -x "\$NAMED" && ! -e "\$OPENING" ]] && mkdir -p "\${OPENING%/*}" && : > "\$OPENING"; then
  export __PYVENV_LAUNCHER__="\$PY" AFTERIMAGE_OPENING="\$OPENING"
  PY="\$NAMED"
fi
# Imported rather than run as a file, so that Python can keep the compiled copy of it too.
exec "\$PY" -c "from companion.mac.launch_mac import main; main()" >> "\$LOG_FILE" 2>&1
LAUNCHER

chmod +x "$OUTPUT_APP/Contents/MacOS/Afterimage"

# The Dock remembers an app's old picture until the app is announced again.
touch "$OUTPUT_APP"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [[ -x "$LSREGISTER" ]]; then "$LSREGISTER" -f "$OUTPUT_APP" >/dev/null 2>&1 || true; fi
echo "Built macOS app bundle: $OUTPUT_APP"
