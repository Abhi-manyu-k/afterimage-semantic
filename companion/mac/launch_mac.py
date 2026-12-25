"""Standalone macOS desktop launcher for Afterimage Companion.

Made so that you can click and start typing. The window goes up at once, today's page is answered from a small front door
(companion/door.py) that is ready long before the rest, and any key pressed before the page can take it is held and then
typed. Everything else starts after that.

The page is shown in:
  1. A native Cocoa WebKit window (when `pywebview` is installed), else
  2. A chromeless standalone app window (Chrome / Brave / Edge / Arc), else
  3. The system default browser.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Callable

from companion import __version__
from companion.config import DEFAULT_HOST, DEFAULT_PORT, DEFAULT_PROJECT_NAME, get_data_dir

_CHROMIUM_APP_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Arc.app/Contents/MacOS/Arc",
)


def _listen(preferred: int) -> socket.socket:
    """An address of our own, taken before anything is started. Whoever knocks early waits; nobody is turned away."""
    for port in (preferred, 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((DEFAULT_HOST, port))
            s.listen(128)
            return s
        except OSError:
            s.close()
            if port == 0:
                raise
    raise OSError("No free address.")


class _House:
    """Everything behind the window. The door opens first, then the rest comes in."""

    def __init__(self, data_dir: Path, project: str, sock: socket.socket) -> None:
        self.data_dir, self.project, self.sock = data_dir, project, sock
        self.door: Any = None
        self.server: Any = None
        self.mac = False
        self.on_awake: Callable[[], None] = lambda: None
        self.on_trouble: Callable[[str], None] = lambda _why: None
        self.trouble = ""
        self.threads = [threading.Thread(target=self._serve, daemon=True, name="door")]
        self.threads[0].start()

    def _serve(self) -> None:
        try:
            import uvicorn

            from companion.door import Door

            self.door = Door(self.data_dir, self.project)
            self.door.mac = self.mac
            self.door.open_books()
            self.threads.append(threading.Thread(target=self._rest, daemon=True, name="the rest"))
            self.threads[-1].start()
            config = uvicorn.Config(self.door, log_config=None, access_log=False, lifespan="off", ws="none", http="h11", loop="asyncio", timeout_graceful_shutdown=2)
            self.server = uvicorn.Server(config)
            self.server.run(sockets=[self.sock])
        except BaseException as exc:
            traceback.print_exc()
            self.trouble = str(exc) or type(exc).__name__
            self.on_trouble(self.trouble)

    def _rest(self) -> None:
        """The page comes first. The rest would only be in its way, so it waits until there is somewhere to type."""
        if self.door.awake.wait(4.0):
            _page_is_up()
            self.on_awake()
        self.door.let_in()
        if self.door.app is not None:
            self.door.app.state.ctx.settle_in(1.5)

    def close(self) -> None:
        if self.server is not None:  # whatever is still being saved comes first
            self.server.should_exit = True
            self.threads[0].join(timeout=3.0)
        if self.door is not None:
            self.door.close()


def _wait_for_health(url: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=max(1.0, deadline - time.time())) as resp:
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


def _page_is_up() -> None:
    """Take away the launcher's mark: opening under Afterimage's own name works on this Mac (see mac/build_mac_app.sh)."""
    mark = os.environ.pop("AFTERIMAGE_OPENING", "")
    if mark:
        Path(mark).unlink(missing_ok=True)


def _wear_icon() -> None:
    """While it runs as plain Python, the Dock would otherwise show Python's picture instead of Afterimage's."""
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


def _put_page_in(native: Any, page: Any) -> None:
    """pywebview keeps the page out of its window until every last piece of it has loaded. Put it in now, ready for keys.
    A web view is white until its first page arrives, so until then the window's own night shows through."""
    if page.respondsToSelector_("setUnderPageBackgroundColor:"):
        page.setUnderPageBackgroundColor_(native.backgroundColor())
    page.setValue_forKey_(False, "drawsBackground")
    native.setContentView_(page)
    native.makeFirstResponder_(page)


class _Keys:
    """Holds what is typed between the click and the page being there, then types it. Nothing is ever kept back for good:
    when the page doesn't come, the keys go where they would have gone."""

    LONGEST = 6.0

    def __init__(self) -> None:
        self._held: list[Any] = []
        self._watch: Any = None

    def hold(self) -> None:
        import AppKit  # type: ignore[import-not-found]
        from PyObjCTools import AppHelper  # type: ignore[import-not-found]

        def pressed(event: Any) -> Any:
            if self._watch is None or event.modifierFlags() & AppKit.NSEventModifierFlagCommand:
                return event  # the menu's own keys, like quitting, always work
            self._held.append(event)
            return None

        self._watch = AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(AppKit.NSEventMaskKeyDown, pressed)
        AppHelper.callLater(self.LONGEST, self.let_go)

    def let_go(self) -> None:
        """On the main thread. The oldest goes to the very front, ahead of anything pressed since."""
        import AppKit  # type: ignore[import-not-found]

        watch, self._watch = self._watch, None
        if watch is None:
            return
        AppKit.NSEvent.removeMonitor_(watch)
        held, self._held = self._held, []
        for event in reversed(held):
            AppKit.NSApplication.sharedApplication().postEvent_atStart_(event, True)


class _Bridge:
    """The only thing the page may tell the window: whether words are still on their way to disk."""

    def __init__(self) -> None:
        self._unsaved = False

    def unsaved(self, value: bool) -> None:
        self._unsaved = bool(value)


_TROUBLE = """<body style="margin:0;height:100vh;display:grid;place-content:center;background:#10151F;color:#e9ecf2;font:17px/1.5 Georgia,serif;text-align:center">
<p>Afterimage couldn't open its page.<br>Your writing is where it was. Quit, and open it again.</p><p style="color:#8f9aae;font:12px/1.5 -apple-system,sans-serif">{why}</p></body>"""


def _open_native_window(webview: Any, url: str, house: _House) -> None:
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
    keys = _Keys()

    def before_show() -> None:  # pywebview runs this one on the main thread, where Cocoa needs it.
        try:
            from webview.platforms.cocoa import BrowserView  # type: ignore[import-not-found]

            _put_page_in(window.native, BrowserView.instances[window.uid].webview)
        except Exception as exc:  # it comes by itself once everything has loaded
            print(f"The page will show a little later: {exc}", file=sys.stderr)
        try:
            _melt_title_bar(window.native)
            melted.set()
            house.mac = True
            if house.door is not None:
                house.door.mac = True
        except Exception as exc:  # The ordinary title bar works too.
            print(f"Keeping the standard title bar: {exc}", file=sys.stderr)
        try:
            from PyObjCTools import AppHelper  # type: ignore[import-not-found]

            keys.hold()
            house.on_awake = lambda: AppHelper.callAfter(keys.let_go)
            if house.door is not None and house.door.awake.is_set():
                house.on_awake()
        except Exception as exc:
            print(f"Keys pressed before the page is there may be missed: {exc}", file=sys.stderr)
        try:
            _wear_icon()
        except Exception as exc:
            print(f"Keeping the standard Dock picture: {exc}", file=sys.stderr)

    def loaded() -> None:
        _page_is_up()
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

    house.on_trouble = lambda why: window.load_html(_TROUBLE.replace("{why}", html.escape(why)))
    if house.trouble:  # it was over before there was a window to say so
        threading.Thread(target=house.on_trouble, args=(house.trouble,), daemon=True).start()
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

    from companion import hardware

    hardware.cap_blas_threads()
    sys.setswitchinterval(0.0005)  # the window and everything behind it share one interpreter, and a key must not wait for its turn
    resolved_data = get_data_dir(args.data_dir)
    sock = _listen(args.port)
    url = f"http://{DEFAULT_HOST}:{sock.getsockname()[1]}"
    house = _House(resolved_data, args.project, sock)

    try:
        if args.dry_run:
            with urllib.request.urlopen(_page_address(url), timeout=20) as page:
                page.read()
            urllib.request.urlopen(urllib.request.Request(f"{url}/api/awake", method="POST"), timeout=20).close()
            health = _wait_for_health(url, timeout=30.0)
            print(json.dumps({"ok": True, "url": url, "version": health.get("version"), "active_project": health.get("active_project"), "data_dir": str(resolved_data)}))
            return

        # 1. Preferred: native macOS Cocoa WebKit window via pywebview.
        try:
            import webview  # type: ignore[import-not-found]
        except Exception:
            webview = None

        if webview is not None:
            _open_native_window(webview, _page_address(url), house)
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
                "--disable-background-networking", "--disable-extensions", "--disable-sync",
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
        house.close()


if __name__ == "__main__":
    main()
