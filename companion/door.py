"""The way in. Today's page is answered from here while the rest of Afterimage is still getting up.

Opening the app used to mean waiting for all of it. Now the address answers at once: everything written on the page so far is
read straight from the journal and put into the page itself, so there is somewhere to type before anything else has arrived.
The rest takes much longer to start, and comes in behind it. Whatever the page asks for in the meantime waits its turn.

Only what the first page needs is imported here."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
import traceback
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from . import __version__, muse
from .config import DEFAULT_PROJECT_NAME, LOOPBACK_HOSTS, get_data_dir
from .db import CompanionDB
from .journal import Journal, parse_day
from .letters import Letters, yours
from .safety import copy_before_update
from .world import World

STATIC_DIR = Path(__file__).resolve().parent / "static"
_TYPES = {
    ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8",
    ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
}
_REFUSED = "This address only answers Afterimage itself."


def ours(headers: dict[str, str]) -> bool:
    """Other websites open in a browser must not be able to read or change the writing here."""
    try:
        host, origin = headers.get("host", ""), headers.get("origin")
        return (urlsplit(f"//{host}").hostname or "") in LOOPBACK_HOSTS and (origin is None or urlsplit(origin).netloc == host)
    except ValueError:
        return False


# What the page is made of ------------------------------------------------------


@lru_cache(maxsize=1)
def _shown() -> tuple[str, dict[str, Path]]:
    """A name for this exact set of files, and the files. Under that name they can be kept for good: change one, and the
    name is another."""
    files = {p.relative_to(STATIC_DIR).as_posix(): p for p in sorted(STATIC_DIR.rglob("*")) if p.is_file()}
    marks = "\n".join(f"{name} {p.stat().st_size} {p.stat().st_mtime_ns}" for name, p in files.items())
    return hashlib.sha256(f"{__version__}\n{marks}".encode()).hexdigest()[:12], files


@lru_cache(maxsize=128)
def _stamped_bytes(stamp: str, rel: str) -> bytes:
    _, files = _shown()
    file = files[rel]
    return file.read_bytes()


@lru_cache(maxsize=64)
def _read_static(path_str: str, mtime_ns: int, size: int) -> bytes:
    return Path(path_str).read_bytes()


@lru_cache(maxsize=4)
def _page_template(stamp: str, mac: bool) -> str:
    _, files = _shown()
    page = files["index.html"].read_text(encoding="utf-8").replace('"/static/', f'"/static/~{stamp}/')
    # Asked for by name, or each would only be found once the one that needs it had come.
    first = f'<link rel="modulepreload" href="/static/~{stamp}/js/main.js" />'
    page = page.replace(first, "\n  ".join(first.replace("main.js", name[3:]) for name in files if name.startswith("js/") and name != "js/sky-worker.js"))
    if mac:
        page = page.replace('<html lang="en">', '<html lang="en" class="native-mac">')
    return page


def file_at(path: str) -> tuple[int, bytes, str, str]:
    """A piece of the page: /static/~name-of-the-set/app.css, or without the name. How it went, what is in it, what it is, and
    how long it may be kept."""
    stamp, files = _shown()
    path = unquote(path).removeprefix("/static/")
    rel = re.sub(r"^~[0-9a-f]+/", "", path)
    file = files.get(rel)
    if file is None:
        return 404, b"", "text/plain", "no-store"
    if path.startswith(f"~{stamp}/"):
        return 200, _stamped_bytes(stamp, rel), _TYPES.get(file.suffix, "application/octet-stream"), "public, max-age=31536000, immutable"
    st = file.stat()
    return 200, _read_static(str(file), st.st_mtime_ns, st.st_size), _TYPES.get(file.suffix, "application/octet-stream"), "no-cache"


async def _answer(send: Any, status: int, body: bytes, kind: str, keep: str = "no-store", head: bool = False) -> None:
    headers = [(b"content-type", kind.encode()), (b"content-length", str(len(body)).encode()), (b"cache-control", keep.encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": b"" if head else body})


# The first page ------------------------------------------------------------------


def today() -> str:
    """Until 3 am, it is still the day you haven't gone to bed from. The page reckons the same way."""
    return (datetime.now() - timedelta(hours=3)).date().isoformat()


def lines_for(
    journal: Journal,
    db: CompanionDB,
    day: str,
    listener: Any = None,
    all_of_them: bool = True,
    days: list[dict[str, Any]] | None = None,
    letters: Letters | None = None,
) -> list[dict[str, Any]]:
    """What waits above a blank page: the writer's own lines, whatever they were in the middle of, something they could write,
    and one open question. `all_of_them` False gives the ones that are quick to find, and always the right one first."""
    lines: list[dict[str, Any]] = [*muse.afterimages(journal, day)]
    letters = letters if letters is not None else Letters(db, listener)
    left = letters.left_off()
    known_days = days if days is not None else journal.list_days()
    if left and left["at"] <= max((d["updated_at"] for d in known_days), default=""):
        left = None
    if all_of_them or not (lines or left):
        step = World(db).next_step()
        if step["kind"] == "question":
            lines.insert(min(2, len(lines)), {"kind": "world", "date": "", "line": f"“{step['quote']}” {step['question']}" if step.get("quote") else step["question"], "label": f"Still open about {step['about']}", "owner": step["owner"]})
        spark = letters.next_spark()
        if spark:
            quote = spark.get("quote", "")
            lines.insert(min(1, len(lines)), {"kind": "letter", "date": "", "line": f"“{quote}” {spark['line']}" if quote else spark["line"], "label": "A loose end of yours" if quote else "Something you could write"})
    if left:  # whatever they were in the middle of comes first
        lines.insert(0, {"kind": "page", "date": "", "line": left["line"], "label": left["label"], "piece": left["id"]})
    note = note_for(journal, db, letters, day)
    if note:  # unless they left themselves a note
        lines.insert(0, note)
    return lines


def note_for(journal: Journal, db: CompanionDB, letters: Letters, day: str) -> dict[str, Any] | None:
    """The note the writer left for this day. It has done its work once anything was written on a day in between."""
    left = journal.note_for(day)
    if left is None:
        return None
    start = [datetime.fromisoformat(f"{d}T03:00").astimezone(timezone.utc).isoformat(timespec="milliseconds")
             for d in ((parse_day(left["date"]) + timedelta(days=1)).isoformat(), day)]
    with db.read() as conn:
        if conn.execute("SELECT 1 FROM piece_revisions WHERE created_at >= ? AND created_at < ? LIMIT 1", start).fetchone():
            return None
    try:
        piece = letters.piece(left["note_piece"]) if left["note_piece"] else None
    except KeyError:  # thrown away since, or in another book
        piece = None
    when = muse.when_label(parse_day(left["date"]), parse_day(day))
    return {"kind": "note", "date": left["date"], "line": left["note"], "piece": piece["id"] if piece else "",
            "label": f"You left yourself this {when}" + (f", for {yours(piece)}" if piece else "")}


def day_for(journal: Journal, db: CompanionDB, day: str, listener: Any = None, all_of_them: bool = True) -> dict[str, Any]:
    """Everything the page for one day shows."""
    from .keeper import small

    days = journal.list_days()
    letters = Letters(db, listener)
    return {
        "day": journal.get_day(day),
        "letters": letters.ready(),
        "afterimages": lines_for(journal, db, day, listener, all_of_them, days=days, letters=letters),
        "first_time": not days and World(db).empty(),
        "opening": muse.opening(journal, day),
        "messages": journal.messages(f"day:{day}"),
        "settings": journal.settings(),
        "small": small(),
        "more": not all_of_them,  # the rest of the lines can be asked for once the page is open
    }


def first_page(journal: Journal | None, db: CompanionDB | None, mac: bool = False) -> bytes:
    """The page, with today already on it. Without a journal it is the bare page, which then asks for everything itself."""
    stamp, _ = _shown()
    page = _page_template(stamp, mac)
    try:
        given = day_for(journal, db, today(), all_of_them=False) if journal and db else None
    except Exception:  # whatever is wrong with it, a page must open
        traceback.print_exc()
        given = None
    words = json.dumps(given, ensure_ascii=False).replace("<", "\\u003c")
    return page.replace('<script type="application/json" id="given">null', f'<script type="application/json" id="given">{words}').encode()


# The door itself -------------------------------------------------------------------


class Door:
    """An ASGI app that is ready almost at once, and hands over to the whole one when that has arrived."""

    def __init__(self, data_dir: Path | str | None = None, project: str = DEFAULT_PROJECT_NAME):
        self.data_dir, self.project = get_data_dir(data_dir), project
        self.journal: Journal | None = None
        self.db: CompanionDB | None = None
        self.app: Any = None
        self.trouble = ""
        self.mac = False  # the page runs up behind the window's own buttons
        self.knocked = threading.Event()  # the page has been handed over
        self.awake = threading.Event()  # the page can take what is typed
        self.came = threading.Event()  # the rest is here, or never will be
        self._waiters_lock = threading.Lock()
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []

    def open_books(self) -> None:
        """The copy that is made before a new version touches anything comes first, always."""
        try:
            copy_before_update(self.data_dir, __version__)
            self.journal = Journal(self.data_dir)
            self.db = CompanionDB(self.project, self.data_dir)
        except Exception:
            traceback.print_exc()
            self.journal = self.db = None

    def let_in(self) -> None:
        """Start the rest."""
        try:
            from .app import create_app

            self.app = create_app(self.data_dir, self.project, journal=self.journal, db=self.db)
        except Exception as exc:
            traceback.print_exc()
            self.trouble = f"Afterimage couldn't start all the way ({exc}). What you type is kept on this Mac. Quit, and open it again."
        self.came.set()
        with self._waiters_lock:
            waiters = self._waiters
            self._waiters = []
        for loop, ev in waiters:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        path, method = scope["path"], scope["method"]
        early = path == "/" or path == "/api/awake" or path.startswith("/static/")
        if early and not ours({k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}):
            return await _answer(send, 403, json.dumps({"detail": _REFUSED}).encode(), "application/json")
        if path == "/" and method in ("GET", "HEAD"):
            await _answer(send, 200, first_page(self.journal, self.db, self.mac), _TYPES[".html"], head=method == "HEAD")
            return self.knocked.set()
        if path == "/api/awake":
            self.awake.set()
            return await _answer(send, 200, b"{}", "application/json")
        if path.startswith("/static/"):
            return await _answer(send, *file_at(path), head=method == "HEAD")
        if not self.came.is_set():
            loop = asyncio.get_running_loop()
            ev = asyncio.Event()
            with self._waiters_lock:
                if self.came.is_set():
                    ev.set()
                else:
                    self._waiters.append((loop, ev))
            await ev.wait()
        if self.app is None:
            return await _answer(send, 503, json.dumps({"detail": self.trouble}).encode(), "application/json")
        await self.app(scope, receive, send)

    def close(self) -> None:
        """Put away whatever has been started."""
        if self.app is not None:
            self.app.state.ctx.close()
        else:
            if self.journal is not None:
                self.journal.close()
            if self.db is not None:
                self.db.close()


__all__ = ["Door", "STATIC_DIR", "day_for", "file_at", "first_page", "lines_for", "ours", "today"]
