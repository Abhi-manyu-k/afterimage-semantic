"""Tests for opening the app: somewhere to type before the rest has arrived, and nothing lost or out of date on the way.
There is no Mac here, so the window is a stand-in that writes down what is asked of it. All text is invented."""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import uvicorn

from companion import door as front
from companion.app import create_app
from companion.db import CompanionDB
from companion.door import Door
from companion.embeddings import EmbeddingManager
from companion.journal import Journal
from companion.letters import Letters
from companion.recompute import RecomputeEngine
from companion.tests.test_daily import Client
from companion.world import World

REPO = Path(__file__).resolve().parents[2]


class Opened:
    """The front door on an address of its own, with or without the rest behind it."""

    def __init__(self, folder: Path) -> None:
        self.door = Door(folder)
        self.door.open_books()
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.origin = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(self.door, log_config=None, lifespan="off", ws="none", http="h11", timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True)
        self.thread.start()

    def __enter__(self) -> "Opened":
        return self

    def __exit__(self, *_: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)
        self.door.close()

    def ask(self, path: str, method: str = "GET", body: object = None, headers: dict[str, str] | None = None, timeout: float = 10) -> tuple[int, dict[str, str], bytes]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.origin + path, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as got:
                return got.status, {k.lower(): v for k, v in got.headers.items()}, got.read()
        except urllib.error.HTTPError as exc:
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def given(page: bytes) -> dict:
    return json.loads(re.search(r'id="given">(.*?)</script>', page.decode(), re.S).group(1))


class TestTheDoor(unittest.TestCase):
    def setUp(self) -> None:
        kept = tempfile.TemporaryDirectory()
        self.addCleanup(kept.cleanup)
        self.folder = Path(kept.name)

    def test_the_page_comes_with_what_is_written_on_it_before_the_rest_has_arrived(self) -> None:
        journal, day = Journal(self.folder), front.today()
        before = (datetime.fromisoformat(day) - timedelta(days=1)).date().isoformat()
        journal.save_day(before, "The tide clock had stopped at four. Nobody wound it.", kept_line="Nobody wound it.")
        journal.save_day(day, "Mara counts the </script><b>plums</b> & keeps “one”.\n\nلا")
        with Opened(self.folder) as o:
            status, headers, page = o.ask("/?v=1")
            self.assertEqual((status, headers["cache-control"]), (200, "no-store"))
            first = given(page)
            self.assertEqual(first["day"]["body"], "Mara counts the </script><b>plums</b> & keeps “one”.\n\nلا")
            self.assertEqual(first["day"]["date"], day)
            self.assertEqual(first["afterimages"][0]["line"], "Nobody wound it.")
            self.assertTrue(first["more"])
            self.assertIsNone(o.door.app)
            for path in re.findall(r'"(/static/[^"]+)"', page.decode()):
                status, headers, _ = o.ask(path)
                self.assertEqual((status, headers["cache-control"]), (200, "public, max-age=31536000, immutable"), path)
            self.assertEqual(o.ask("/static/js/util.js")[1]["cache-control"], "no-cache")
            self.assertEqual(o.ask("/static/~000000000000/js/util.js")[1]["cache-control"], "no-cache")  # a page from before an update
            for path in ("/static/../door.py", "/static/%2e%2e/door.py", "/static/nothing.js"):
                self.assertEqual(o.ask(path)[0], 404, path)

    def test_whatever_is_asked_too_early_waits_and_is_answered(self) -> None:
        with Opened(self.folder) as o:
            got: list[int] = []
            early = threading.Thread(target=lambda: got.append(o.ask(f"/api/days/{front.today()}", "PUT", {"body": "Typed at once."})[0]))
            early.start()
            time.sleep(0.3)
            self.assertEqual(got, [])
            o.door.let_in()
            early.join(timeout=10)
            self.assertEqual(got, [200])
            self.assertEqual(given(o.ask("/")[2])["day"]["body"], "Typed at once.")

    def test_only_afterimage_itself_is_answered_before_and_after(self) -> None:
        with Opened(self.folder) as o:
            for late in (False, True):
                if late:
                    o.door.let_in()
                for path in ("/", "/static/app.css", "/api/awake"):
                    self.assertEqual(o.ask(path, headers={"Host": "evil.example"})[0], 403, (late, path))
                    self.assertEqual(o.ask(path, headers={"Origin": "https://evil.example"})[0], 403, (late, path))
            self.assertFalse(o.door.awake.is_set())
            self.assertEqual(o.ask("/api/awake", "POST", headers={"Origin": o.origin})[0], 200)
            self.assertTrue(o.door.awake.is_set())

    def test_a_rest_that_never_comes_is_said_and_the_page_still_opens(self) -> None:
        with mock.patch("companion.app.create_app", side_effect=RuntimeError("no room")), mock.patch("traceback.print_exc"), Opened(self.folder) as o:
            o.door.let_in()
            self.assertEqual(given(o.ask("/")[2])["day"]["body"], "")
            status, _, said = o.ask("/api/health")
            self.assertEqual(status, 503)
            self.assertIn("What you type is kept", json.loads(said)["detail"])

    def test_a_page_opens_even_when_the_journal_cannot_be_read(self) -> None:
        with mock.patch("companion.door.Journal", side_effect=sqlite3.DatabaseError("not a database")), mock.patch("traceback.print_exc"), Opened(self.folder) as o:
            status, _, page = o.ask("/")
            self.assertEqual(status, 200)
            self.assertIsNone(given(page))

    def test_the_rest_of_the_lines_begin_with_the_one_already_shown(self) -> None:
        with Client(create_app(self.folder)) as c:
            c.post("/api/letters", json={"form": "prose", "body": "Oona left the ferry lamp on.\n\nShe always does."})
            c.post("/api/world/figures", json={"kind": "person", "name": "Oona"})
            first = given(c.get("/").text.encode())
            whole = c.get(f"/api/today/{first['day']['date']}").json()
            self.assertEqual(first["afterimages"][0], whole["afterimages"][0])
            self.assertFalse(whole["more"])


class TestNothingKeptGoesStale(unittest.TestCase):
    def setUp(self) -> None:
        kept = tempfile.TemporaryDirectory()
        self.addCleanup(kept.cleanup)
        self.folder = Path(kept.name)

    def test_answers_are_only_repeated_while_nothing_has_changed(self) -> None:
        with Client(create_app(self.folder)) as c:
            c.post("/api/world/figures", json={"kind": "person", "name": "Mara"})
            made = c.post("/api/letters", json={"form": "prose", "body": "Mara and the tide clock."}).json()
            c.put("/api/days/2031-03-01", json={"body": "First light."})
            for path in ("/api/letters", "/api/world", "/api/manuscript", "/api/days"):
                tag = c.get(path).headers["etag"]
                self.assertEqual(c.get(path, headers={"If-None-Match": tag}).status_code, 304, path)
            tags = {p: c.get(p).headers["etag"] for p in ("/api/letters", "/api/world", "/api/manuscript")}
            c.ask("PATCH", f"/api/letters/{made['id']}", json={"body": "Mara sold the tide clock."})
            for path, tag in tags.items():
                got = c.get(path, headers={"If-None-Match": tag})
                self.assertEqual(got.status_code, 200, path)
                self.assertIn("sold the tide clock", got.text, path)
            days = c.get("/api/days").headers["etag"]
            c.put("/api/days/2031-03-01", json={"body": "Second light."})
            self.assertIn("Second light", c.get("/api/days", headers={"If-None-Match": days}).text)

    def test_another_book_is_never_shown_the_last_ones_answers(self) -> None:
        with Client(create_app(self.folder)) as c:
            c.post("/api/letters", json={"form": "prose", "body": "Mara and the tide clock."})
            tag = c.get("/api/letters").headers["etag"]
            c.post("/api/projects", json={"name": "ferry"})
            got = c.get("/api/letters", headers={"If-None-Match": tag})
            self.assertEqual(got.status_code, 200)
            self.assertNotIn("tide clock", got.text)

    def test_what_somebody_else_writes_is_seen(self) -> None:
        here, there = CompanionDB("default", self.folder), CompanionDB("default", self.folder)
        self.assertEqual(Letters(here).pieces(), ([], []))
        Letters(there).add("prose", body="Pell came back.")
        self.assertEqual([p["body"] for p in Letters(here).pieces()[1]], ["Pell came back."])
        self.assertEqual(len(World(here).scraps()), 1)

    def test_surprise_reads_the_newest_words(self) -> None:
        db = CompanionDB("default", self.folder)
        engine = RecomputeEngine(db, EmbeddingManager(db))
        one = db.create_piece({"chapter_id": Letters(db).loose_chapter(), "title": "One", "body": "Corran keeps the harbour ledger."})["piece_id"]
        before = engine.get_facets(one)
        db.update_piece_autosave(one, {"body": "Corran burned the harbour ledger, and lied about it to Mara."})
        engine.touch(one)
        self.assertNotEqual(engine.get_facets(one), before)

    def test_a_copy_made_while_the_book_is_open_is_whole(self) -> None:
        db = CompanionDB("default", self.folder)
        letters = Letters(db)
        letters.pieces()  # keeps the book open, so the newest words are still in the file beside it
        for n in range(40):
            letters.add("prose", body=f"Page {n} of the ferry book.")
        out = db.copy_to("second")
        self.assertEqual({p["body"] for p in Letters(CompanionDB("second", self.folder)).pieces()[1]}, {f"Page {n} of the ferry book." for n in range(40)})
        with sqlite3.connect(out) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_words_survive_an_app_that_was_cut_off(self) -> None:
        code = (
            "import os, sys; from pathlib import Path; from companion.journal import Journal; from companion.db import CompanionDB; from companion.letters import Letters\n"
            "f = Path(sys.argv[1]); j = Journal(f); j.list_days(); l = Letters(CompanionDB('default', f)); l.pieces()\n"
            "j.save_day('2031-03-01', 'The last line before the lights went.'); l.add('prose', body='And the last page.')\n"
            "os.kill(os.getpid(), 9)\n"
        )
        subprocess.run([sys.executable, "-c", code, str(self.folder)], cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO)}, timeout=20)
        self.assertEqual(Journal(self.folder).get_day("2031-03-01")["body"], "The last line before the lights went.")
        self.assertEqual([p["body"] for p in Letters(CompanionDB("default", self.folder)).pieces()[1]], ["And the last page."])


# A Mac, as far as the launcher can tell. It writes down everything that is asked of it.
FAKE_MAC = {
    "webview/__init__.py": '''
import threading, time, urllib.request
settings, said = {}, []
class Event(list):
    def __iadd__(self, f): self.append(f); return self
class Native:
    def backgroundColor(self): return "night"
    def setContentView_(self, page): said.append("page in")
    def makeFirstResponder_(self, page): said.append("page has the keys")
    def __getattr__(self, name): return lambda *a: self
    def styleMask(self): return 0
    def subviews(self): return []
class Page:
    def respondsToSelector_(self, _): return True
    def __getattr__(self, name): return lambda *a: None
class Window:
    uid = "one"
    def __init__(self, url): self.url, self.native = url, Native()
    class events: before_show, loaded, closing = Event(), Event(), Event()
    def load_html(self, html): said.append("trouble: " + ("no such door" if "no such door" in html else html))
def create_window(_title, url, **_):
    global window
    window = Window(url); return window
def start(**_):
    import AppKit
    from PyObjCTools import AppHelper
    for f in window.events.before_show: f()
    for key in "abc": AppKit.press(key)
    said.append("quit still works" if AppKit.press("q", 1 << 20) else "quit was swallowed")
    if settings.get("fail"): time.sleep(1.5)
    else:
        page = urllib.request.urlopen(window.url, timeout=10).read().decode()
        said.append("mac page" if 'class="native-mac"' in page else "plain page")
        AppKit.press("d")
        urllib.request.urlopen(urllib.request.Request(window.url.split("/?")[0] + "/api/awake", method="POST"), timeout=10).close()
        end = time.time() + 5
        while not AppHelper.asked and time.time() < end: time.sleep(0.01)
        AppKit.queue.append("e")  # pressed while the others were still being held
        for f in AppHelper.asked: f()
        said.append("typed: " + "".join(AppKit.queue))
        said.append("later keys go straight through" if AppKit.press("f") else "a later key was held")
    print("\\n".join(said), flush=True)
''',
    "webview/platforms/__init__.py": "",
    "webview/platforms/cocoa.py": "import webview\nclass Host: webview = webview.Page()\nclass BrowserView: instances = {'one': Host}\n",
    "AppKit.py": '''
NSEventModifierFlagCommand, NSEventMaskKeyDown = 1 << 20, 1 << 10
queue, watching = [], []
class Key(str):
    def modifierFlags(self): return self.flags
def press(name, flags=0):
    key = Key(name); key.flags = flags
    for watch in watching: key = watch(key) if key is not None else None
    return key
class NSEvent:
    addLocalMonitorForEventsMatchingMask_handler_ = staticmethod(lambda mask, f: watching.append(f) or f)
    removeMonitor_ = staticmethod(watching.remove)
class App:
    def postEvent_atStart_(self, key, start): queue.insert(0, key) if start else queue.append(key)
    def setApplicationIconImage_(self, _): pass
class NSApplication: sharedApplication = staticmethod(App)
class NSImage:
    alloc = staticmethod(lambda: NSImage())
    def initWithContentsOfFile_(self, _): return None
class NSColor: clearColor = staticmethod(lambda: None)
''',
    "PyObjCTools/__init__.py": "",
    "PyObjCTools/AppHelper.py": "asked = []\ncallAfter = asked.append\ndef callLater(seconds, f): pass\n",
}


class TestTheWindow(unittest.TestCase):
    def setUp(self) -> None:
        kept = tempfile.TemporaryDirectory()
        self.addCleanup(kept.cleanup)
        self.folder = Path(kept.name)
        for name, text in FAKE_MAC.items():
            path = self.folder / "fake" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def launch(self, before: str = "") -> list[str]:
        code = f"import sys\n{before}\nfrom companion.mac.launch_mac import main\nsys.argv = ['x', '--port', '0', '--data-dir', {str(self.folder / 'data')!r}]\nmain()"
        out = subprocess.run([sys.executable, "-c", code], cwd=REPO, env={**os.environ, "PYTHONPATH": f"{self.folder / 'fake'}{os.pathsep}{REPO}"}, capture_output=True, text=True, timeout=40)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.said = out.stderr
        return out.stdout.strip().splitlines()

    def test_keys_pressed_before_the_page_are_typed_into_it_in_order(self) -> None:
        self.assertEqual(self.launch(), ["page in", "page has the keys", "quit still works", "mac page", "typed: abcde", "later keys go straight through"], self.said)

    def test_the_launchers_mark_goes_once_there_is_a_page_and_stays_if_there_is_none(self) -> None:
        mark = self.folder / ".opening"
        mark.touch()
        named = f"import os; os.environ['AFTERIMAGE_OPENING'] = {str(mark)!r}\n"
        self.launch(named + "import webview; webview.settings['fail'] = True\nimport companion.door\ndef no(*_): raise OSError('no such door')\ncompanion.door.Door = no")
        self.assertTrue(mark.exists())
        self.launch(named)
        self.assertFalse(mark.exists())

    def test_a_door_that_will_not_open_says_so_in_the_window(self) -> None:
        said = self.launch("import webview; webview.settings['fail'] = True\nimport companion.door\ndef no(*_): raise OSError('no such door')\ncompanion.door.Door = no")
        self.assertEqual(said[-1], "trouble: no such door", self.said)


class TestItsOwnName(unittest.TestCase):
    """Opening as Afterimage and not as Python, on a Mac made of small scripts."""

    def setUp(self) -> None:
        kept = tempfile.TemporaryDirectory()
        self.addCleanup(kept.cleanup)
        self.folder = Path(kept.name)
        self.home, self.app = self.folder / "home", self.folder / "Afterimage.app"
        mac = self.folder / "a runtime" / "companion" / "mac"
        shutil.copytree(REPO / "companion" / "mac", mac, ignore=shutil.ignore_patterns("__pycache__"))
        python_app = self.folder / "Versions" / "3.13" / "Resources" / "Python.app" / "Contents"
        self.inner = python_app / "MacOS" / "Python"
        self.script(mac.parent / ".venv" / "bin" / "python", f"""case "$2" in
            *PYTHONFRAMEWORK*) echo "{self.inner}";; *launch_mac*) echo plain;; *) exec "{sys.executable}" "$@";; esac""")
        self.script(self.inner, """case "$2" in
            *NSBundle*) exit "${DISAGREES:-0}";; *) echo "named for $__PYVENV_LAUNCHER__"; [[ -e "$AFTERIMAGE_OPENING" ]] && echo marked;; esac""")
        (python_app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "org.python.python"}))
        self.storage = self.home / "Library" / "WebKit"
        self.put("org.python.python", "an answer half typed")
        self.mark = self.home / "Library" / "Application Support" / "Afterimage Companion" / ".opening"

    @staticmethod
    def script(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/usr/bin/env bash\n{text}\n", encoding="utf-8")
        path.chmod(0o755)

    def put(self, name: str, text: str) -> None:
        (self.storage / name / "WebsiteData").mkdir(parents=True, exist_ok=True)
        (self.storage / name / "WebsiteData" / "drafts").write_text(text, encoding="utf-8")

    def drafts(self) -> str:
        return (self.storage / "local.afterimage.companion" / "WebsiteData" / "drafts").read_text(encoding="utf-8")

    def build(self, **more: str) -> None:
        subprocess.run(["bash", str(self.folder / "a runtime" / "companion" / "mac" / "build_mac_app.sh"), "--output", str(self.app)],
                       env={**os.environ, "HOME": str(self.home), **more}, check=True, capture_output=True, timeout=20)

    def click(self) -> list[str]:
        log = self.home / "Library" / "Logs" / "Afterimage Companion.log"
        log.unlink(missing_ok=True)
        subprocess.run([str(self.app / "Contents" / "MacOS" / "Afterimage")], env={**os.environ, "HOME": str(self.home)}, check=False, timeout=20)
        return log.read_text(encoding="utf-8").splitlines()

    def test_it_opens_under_its_own_name_and_brings_the_pages_storage_along_once(self) -> None:
        self.build()
        named = [f"named for {self.folder / 'a runtime' / 'companion' / '.venv' / 'bin' / 'python'}", "marked"]
        self.assertEqual(self.drafts(), "an answer half typed")
        self.assertEqual(self.click(), named)
        self.mark.unlink()  # what the app does when its page is up
        self.assertEqual(self.click(), named)
        self.mark.unlink()
        self.put("local.afterimage.companion", "a newer one")
        self.build()  # an update leaves it alone
        self.assertEqual(self.drafts(), "a newer one")
        self.assertEqual(sorted(p.name for p in self.storage.iterdir()), ["local.afterimage.companion", "org.python.python"])

    def test_when_that_never_reached_a_page_it_opens_the_plain_way_from_then_on(self) -> None:
        self.build()
        self.click()  # the mark is still there afterwards
        self.assertEqual(self.click(), ["plain"])
        self.assertEqual(self.click(), ["plain"])
        self.put("org.python.python", "typed since")
        self.build()  # a new version tries again, with what was typed in between, and throws nothing away
        self.assertEqual(self.drafts(), "typed since")
        self.assertEqual(len(list(self.storage.glob("afterimage.*.before"))), 1)
        self.assertNotEqual(self.click(), ["plain"])

    def test_a_mac_that_does_not_see_it_or_has_no_such_python_changes_nothing(self) -> None:
        self.build(DISAGREES="1")
        self.assertEqual(self.click(), ["plain"])
        self.inner.unlink()
        self.build()
        self.assertEqual(self.click(), ["plain"])
        self.assertEqual([p.name for p in self.storage.iterdir()], ["org.python.python"])

    def test_a_python_that_was_taken_away_since_does_not_stop_it_opening(self) -> None:
        self.build()
        self.inner.unlink()
        self.assertEqual(self.click(), ["plain"])


# The page's side of the sky, with a painter that writes down what it is asked for and takes its time.
FAKE_PAINTER = """
const asked = [];
globalThis.window = globalThis;
globalThis.HTMLCanvasElement = class { transferControlToOffscreen() { return {}; } };
globalThis.addEventListener = () => {};
globalThis.document = { addEventListener() {}, hidden: false, createElement: () => ({}) };
globalThis.matchMedia = () => ({ matches: true });
globalThis.innerWidth = 900; globalThis.innerHeight = 600; globalThis.devicePixelRatio = 1;
globalThis.requestAnimationFrame = (f) => setTimeout(() => f(performance.now()), 1);
globalThis.Worker = class extends EventTarget {
  constructor() { super(); setTimeout(() => this.say({ able: true }), 5); }
  say(data) { const e = Object.assign(new Event("message"), { data }); this.onmessage?.(e); this.dispatchEvent(e); }
  terminate() { this.gone = true; }
  postMessage(what) { if (what.canvas || this.gone) return; asked.push(what.light); setTimeout(() => this.say({ painted: true }), 20); }
};
const { LiveSky } = await import(process.argv[1]);
const canvas = Object.assign(new HTMLCanvasElement(), { classList: { add() {} }, style: {}, clientWidth: 900, clientHeight: 600, width: 0, height: 0 });
const sky = new LiveSky(canvas);
sky.setDate("2031-03-01");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
await wait(60);
for (const light of [0.3, 0.5, 0.7, 0.9]) { sky.setLight(light); await wait(4); }
await wait(120);
console.log(JSON.stringify(asked));
process.exit(0);
"""


@unittest.skipUnless(shutil.which("node"), "needs node to run the page's own code")
class TestTheSky(unittest.TestCase):
    def test_the_companion_can_take_the_cursor_the_moment_it_opens(self) -> None:
        # A panel that only fades into being visible refuses the cursor, and what is typed next lands in the page.
        look = Path(__file__).resolve().parents[1] / "static"
        for sheet, opened in (("app.css", ".margin-open #margin {"), ("letters.css", ".letter-talking #letter-margin {")):
            rule = (look / sheet).read_text(encoding="utf-8").split(opened, 1)[1].split("}", 1)[0]
            self.assertIn("visibility: visible", rule)
            self.assertNotIn("visibility", rule.split("transition:", 1)[1])

    def test_the_newest_sky_always_reaches_the_painter(self) -> None:
        out = subprocess.run(["node", "--input-type=module", "-e", FAKE_PAINTER, (REPO / "companion/static/js/sky.js").as_uri()], capture_output=True, text=True, timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        asked = json.loads(out.stdout)
        self.assertGreater(len(asked), 1)
        self.assertEqual(asked[-1], 0.9)
        self.assertLess(len(asked), 6)  # what was asked for while it was busy is not painted late


if __name__ == "__main__":
    unittest.main()
