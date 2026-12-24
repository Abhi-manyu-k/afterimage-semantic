"""Standalone macOS desktop launcher for Afterimage Companion.

Runs the loopback-only FastAPI server in a background thread and opens the quiet
writing interface in:
  1. A native Cocoa WebKit window (when `pywebview` is installed), else
  2. A chromeless standalone app window (Chrome / Brave / Edge / Arc), else
  3. The system default browser.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

from companion import __version__
from companion.app import create_app
from companion.config import DEFAULT_HOST, DEFAULT_PORT, DEFAULT_PROJECT_NAME, get_data_dir

_CHROMIUM_APP_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Arc.app/Contents/MacOS/Arc",
)


def _port_is_free(port: int, host: str = DEFAULT_HOST) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _pick_port(preferred: int) -> int:
    if _port_is_free(preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((DEFAULT_HOST, 0))
        return int(s.getsockname()[1])


def _wait_for_health(url: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=1.0) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            last_err = exc
            time.sleep(0.1)
    raise RuntimeError(f"Afterimage server did not respond on {url}/api/health: {last_err}")


def _find_chromium_app() -> str | None:
    if sys.platform != "darwin":
        return None
    for candidate in _CHROMIUM_APP_PATHS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch Afterimage as a standalone local Mac writing app.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Preferred loopback port (default: 8765).")
    parser.add_argument("--data-dir", type=Path, default=None, help="Private data directory outside the repository.")
    parser.add_argument("--project", type=str, default=DEFAULT_PROJECT_NAME, help="Initial project name (default: blank 'default').")
    parser.add_argument("--dry-run", action="store_true", help="Verify loopback startup and /api/health, then shut down cleanly.")
    args = parser.parse_args()

    resolved_data = get_data_dir(args.data_dir)
    port = _pick_port(args.port)
    url = f"http://{DEFAULT_HOST}:{port}"

    app = create_app(data_dir=resolved_data, project_name=args.project)
    config = uvicorn.Config(app, host=DEFAULT_HOST, port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        health = _wait_for_health(url, timeout=10.0)
        if args.dry_run:
            print(json.dumps({"ok": True, "url": url, "version": health.get("version"), "active_project": health.get("active_project"), "data_dir": str(resolved_data)}))
            return

        # 1. Preferred: native macOS Cocoa WebKit window via pywebview.
        try:
            import webview  # type: ignore[import-not-found]
        except Exception:
            webview = None

        if webview is not None:
            webview.create_window(
                "Afterimage",
                url,
                width=1260,
                height=840,
                min_size=(840, 560),
                background_color="#FAF7F2",
            )
            webview.start()
            return

        # 2. Fallback: chromeless standalone app window via installed Chromium browser.
        stop_event = threading.Event()

        def _handle_stop(_signum: int, _frame: object) -> None:
            stop_event.set()

        signal.signal(signal.SIGTERM, _handle_stop)
        signal.signal(signal.SIGINT, _handle_stop)

        browser_bin = _find_chromium_app()
        child: subprocess.Popen[bytes] | None = None
        if browser_bin:
            print(f"Afterimage v{__version__} listening on {url} (app window mode)")
            child = subprocess.Popen([browser_bin, f"--app={url}", "--new-window"])
        else:
            print(f"Afterimage v{__version__} listening on {url} (browser mode; press Ctrl+C to quit)")
            if sys.platform == "darwin":
                subprocess.Popen(["open", url])
            else:
                webbrowser.open(url)

        while not stop_event.is_set():
            if child is not None and child.poll() is not None:
                break
            time.sleep(0.3)
    finally:
        server.should_exit = True
        thread.join(timeout=3.0)


if __name__ == "__main__":
    main()
