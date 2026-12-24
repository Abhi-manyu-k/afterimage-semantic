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
from typing import Any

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


def _page_address(url: str) -> str:
    """Where the window opens. Naming the version means a page kept by the Mac from an earlier one is never shown instead."""
    return f"{url}/?v={__version__}"


def _find_chromium_app() -> str | None:
    if sys.platform != "darwin":
        return None
    for candidate in _CHROMIUM_APP_PATHS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _wear_icon() -> None:
    """While it runs, the Dock would otherwise show Python's picture instead of Afterimage's."""
    import AppKit  # type: ignore[import-not-found]

    picture = AppKit.NSImage.alloc().initWithContentsOfFile_(str(Path(__file__).with_name("Afterimage.icns")))
    if picture is not None:
        AppKit.NSApplication.sharedApplication().setApplicationIconImage_(picture)


def _melt_title_bar(native: object) -> None:
    """Let the page run up behind the traffic lights, and remember where the window was left."""
    import AppKit  # type: ignore[import-not-found]

    native.setStyleMask_(native.styleMask() | getattr(AppKit, "NSWindowStyleMaskFullSizeContentView", 1 << 15))
    native.setTitlebarAppearsTransparent_(True)
    native.setTitleVisibility_(getattr(AppKit, "NSWindowTitleHidden", 1))
    # pywebview paints an opaque strip behind the title; clear it or it would cover the page.
    content = native.contentView()
    for view in content.superview().subviews():
        if view is not content and view.respondsToSelector_("setBackgroundColor:"):
            view.setBackgroundColor_(AppKit.NSColor.clearColor())
    native.setFrameUsingName_("Afterimage")
    native.setFrameAutosaveName_("Afterimage")


def _open_in_the_dark(native: object) -> None:
    """A web view is white until its first page arrives. Let the window's own night show through instead."""
    page = native.contentView()
    if page.respondsToSelector_("setUnderPageBackgroundColor:"):
        page.setUnderPageBackgroundColor_(native.backgroundColor())
        page.setValue_forKey_(False, "drawsBackground")


class _Bridge:
    """The only thing the page may tell the window: whether words are still on their way to disk."""

    def __init__(self) -> None:
        self._unsaved = False

    def unsaved(self, value: bool) -> None:
        self._unsaved = bool(value)


def _open_native_window(webview: Any, url: str) -> None:
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
    bridge = _Bridge()
    window = webview.create_window(
        "Afterimage",
        url,
        js_api=bridge,
        width=1260,
        height=840,
        min_size=(840, 560),
        background_color="#10151F",
        text_select=True,
    )
    melted = threading.Event()

    def before_show() -> None:  # pywebview runs this one on the main thread, where Cocoa needs it.
        try:
            _melt_title_bar(window.native)
            melted.set()
        except Exception as exc:  # The ordinary title bar works too.
            print(f"Keeping the standard title bar: {exc}", file=sys.stderr)
        try:
            _open_in_the_dark(window.native)
        except Exception as exc:
            print(f"The window may open white for a moment: {exc}", file=sys.stderr)
        try:
            _wear_icon()
        except Exception as exc:
            print(f"Keeping the standard Dock picture: {exc}", file=sys.stderr)

    def loaded() -> None:
        if melted.is_set():
            window.run_js("document.documentElement.classList.add('native-mac')")

    def save_then_close() -> None:
        try:
            window.run_js("window.afterimageLeave && void window.afterimageLeave()")
            deadline = time.time() + 2.0
            while bridge._unsaved and time.time() < deadline:
                time.sleep(0.05)
        finally:
            window.destroy()

    leaving = threading.Event()

    def closing() -> bool:
        # Quitting straight after the last word: let that word land first, then close.
        if not bridge._unsaved or leaving.is_set():
            return True
        leaving.set()
        threading.Thread(target=save_then_close, daemon=True).start()
        return False

    window.events.before_show += before_show
    window.events.loaded += loaded
    window.events.closing += closing
    # Without this, pywebview wipes the page's storage, and with it any unsaved draft, on each launch.
    webview.start(private_mode=False)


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
            _open_native_window(webview, _page_address(url))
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
            # Its own profile keeps this a separate process. Otherwise an already open browser takes
            # the window over, this child exits at once, and the server would stop under the page.
            child = subprocess.Popen([
                browser_bin, f"--app={_page_address(url)}", "--new-window", "--no-first-run", "--no-default-browser-check",
                f"--user-data-dir={resolved_data / 'window'}",
            ])
        else:
            print(f"Afterimage v{__version__} listening on {url} (browser mode; press Ctrl+C to quit)")
            if sys.platform == "darwin":
                subprocess.Popen(["open", _page_address(url)])
            else:
                webbrowser.open(_page_address(url))

        while not stop_event.is_set():
            if child is not None and child.poll() is not None:
                break
            time.sleep(0.3)
    finally:
        app.state.ctx.keeper.close()
        server.should_exit = True
        thread.join(timeout=3.0)


if __name__ == "__main__":
    main()
