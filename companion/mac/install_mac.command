#!/usr/bin/env bash
set -euo pipefail

# One-click macOS installer for Afterimage Companion.
# Double-click this file (or Right-click -> Open on first run if Gatekeeper prompts).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_SUPPORT="$HOME/Library/Application Support/Afterimage Companion"
RUNTIME_ROOT="$APP_SUPPORT/runtime"
DATA_DIR="$APP_SUPPORT"
APP_DEST=""
SKIP_PIP=0
NO_OPEN=0
NON_INTERACTIVE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --runtime-root)
      RUNTIME_ROOT="$2"
      shift 2
      ;;
    --app-output)
      APP_DEST="$2"
      shift 2
      ;;
    --data-dir)
      DATA_DIR="$2"
      shift 2
      ;;
    --skip-pip)
      SKIP_PIP=1
      shift
      ;;
    --no-open)
      NO_OPEN=1
      shift
      ;;
    --non-interactive)
      NON_INTERACTIVE=1
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      echo "Usage: $0 [--runtime-root DIR] [--app-output PATH] [--data-dir DIR] [--skip-pip] [--no-open] [--non-interactive]" >&2
      exit 1
      ;;
  esac
done

pause_before_exit() {
  local code=$?
  if [[ "$code" -ne 0 ]]; then
    echo ""
    echo "Afterimage installation did not complete (exit code $code)." >&2
    if [[ "$NON_INTERACTIVE" -eq 0 && -t 0 ]]; then
      read -r -p "Press Enter to close this window..." _ || true
    fi
  fi
}
trap pause_before_exit EXIT

echo ""
echo "============================================"
echo "  Afterimage — One-Click Mac Installer"
echo "============================================"
echo ""

# 1. Locate payload directory.
PAYLOAD_SRC=""
if [[ -d "$SCRIPT_DIR/.payload/companion" ]]; then
  PAYLOAD_SRC="$SCRIPT_DIR/.payload/companion"
elif [[ -d "$SCRIPT_DIR/payload/companion" ]]; then
  PAYLOAD_SRC="$SCRIPT_DIR/payload/companion"
elif [[ -f "$SCRIPT_DIR/../__init__.py" ]]; then
  PAYLOAD_SRC="$(cd "$SCRIPT_DIR/.." && pwd)"
else
  echo "Error: Could not find the Afterimage app payload next to this installer." >&2
  echo "Make sure you extracted the entire Afterimage-Mac-Installer.zip folder." >&2
  exit 1
fi

# 2. Locate Python >= 3.10 with venv support.
export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:$PATH"
PYTHON_BIN=""
for candidate in python3 python3.13 python3.12 python3.11 python3.10; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys, venv; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
      PYTHON_BIN="$(command -v "$candidate")"
      break
    fi
  fi
done

if [[ -z "$PYTHON_BIN" ]]; then
  echo "Error: Python 3.10 or newer (with venv) is required to run Afterimage locally." >&2
  echo "Install it via either:" >&2
  echo "  • Homebrew:  brew install python" >&2
  echo "  • Official:  https://www.python.org/downloads/macos/" >&2
  echo "Then double-click Install Afterimage.command again." >&2
  exit 1
fi
echo "Using Python: $PYTHON_BIN ($("$PYTHON_BIN" -V 2>&1))"

# 3. Choose destination for Afterimage.app.
if [[ -z "$APP_DEST" ]]; then
  if [[ -d "/Applications" && -w "/Applications" ]]; then
    APP_DEST="/Applications/Afterimage.app"
  else
    APP_DEST="$HOME/Applications/Afterimage.app"
  fi
fi

mkdir -p "$RUNTIME_ROOT/companion" "$DATA_DIR"

# 4. Copy code into permanent runtime without touching user projects/ or existing .venv.
echo "Installing app runtime to:"
echo "  $RUNTIME_ROOT/companion"
"$PYTHON_BIN" - "$PAYLOAD_SRC" "$RUNTIME_ROOT/companion" <<'PY'
import os
import shutil
import stat
import sys

src = sys.argv[1]
dst = sys.argv[2]
skip_dirs = {"__pycache__", ".venv"}
skip_suffixes = (".pyc", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm")

# Remove stale code files outside .venv and data artifacts.
if os.path.isdir(dst):
    for root, dirs, files in os.walk(dst, topdown=False):
        rel_root = os.path.relpath(root, dst)
        parts = [] if rel_root == "." else rel_root.split(os.sep)
        if parts and parts[0] == ".venv":
            continue
        for fname in files:
            if fname.endswith((".sqlite3", ".sqlite3-wal", ".sqlite3-shm")):
                continue
            os.remove(os.path.join(root, fname))
        for dname in dirs:
            if dname == ".venv" and rel_root == ".":
                continue
            full_d = os.path.join(root, dname)
            try:
                os.rmdir(full_d)
            except OSError:
                pass

for root, dirs, files in os.walk(src):
    dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
    rel_root = os.path.relpath(root, src)
    target_dir = dst if rel_root == "." else os.path.join(dst, rel_root)
    os.makedirs(target_dir, exist_ok=True)
    for fname in sorted(files):
        if fname.endswith(skip_suffixes):
            continue
        s_file = os.path.join(root, fname)
        d_file = os.path.join(target_dir, fname)
        shutil.copy2(s_file, d_file)
        if fname.endswith((".sh", ".command")):
            st = os.stat(d_file)
            os.chmod(d_file, stat.S_IMODE(st.st_mode) | 0o111)
PY

# 5. Create/update isolated virtualenv and install dependencies.
PY_EXEC="$PYTHON_BIN"
if [[ "$SKIP_PIP" -eq 0 ]]; then
  VENV_DIR="$RUNTIME_ROOT/companion/.venv"
  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    echo "Creating isolated Python environment..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
  fi
  PY_EXEC="$VENV_DIR/bin/python"
  echo "Installing core dependencies..."
  "$PY_EXEC" -m pip install --upgrade pip --quiet
  "$PY_EXEC" -m pip install -r "$RUNTIME_ROOT/companion/requirements.txt" --quiet
  echo "Installing optional native Cocoa window support (pywebview)..."
  "$PY_EXEC" -m pip install pywebview --quiet || echo "  (Note: pywebview skipped; Afterimage will use a clean standalone browser window instead.)"
else
  echo "Skipping pip installation (--skip-pip)."
fi

# 6. Build Afterimage.app bundle and clear quarantine flag.
echo "Building app bundle at:"
echo "  $APP_DEST"
bash "$RUNTIME_ROOT/companion/mac/build_mac_app.sh" --output "$APP_DEST"
if command -v xattr >/dev/null 2>&1; then
  xattr -dr com.apple.quarantine "$APP_DEST" 2>/dev/null || true
fi

# 7. Fast startup self-check.
echo "Running startup self-check..."
PYTHONPATH="$RUNTIME_ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PY_EXEC" -m companion.mac.launch_mac --dry-run --data-dir "$DATA_DIR"

echo ""
echo "============================================"
echo "  Afterimage is installed and ready!"
echo "============================================"
echo "App:           $APP_DEST"
echo "Private data:  $DATA_DIR"
echo "Your companion: start LM Studio, Ollama or another local model app, then in Afterimage"
echo "               press Cmd-, and choose Look for local models. Writing works without it."
echo "Optional ML:   AFTERIMAGE_EMBEDDING_MODEL=\"sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2\""
echo ""
echo "You can delete this installer folder anytime."
echo ""

# 8. Open Afterimage.app automatically on macOS unless suppressed.
if [[ "$NO_OPEN" -eq 0 ]]; then
  if command -v open >/dev/null 2>&1 && [[ "$(uname -s)" == "Darwin" ]]; then
    open "$APP_DEST"
  fi
fi
