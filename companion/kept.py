"""Things worked out from a database, kept until anything in that database changes.

SQLite can say, in a few millionths of a second, whether anybody else has written to a file since it was last asked. So an
answer is never older than the words it came from, whoever changed them: this app, another window, or a script."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections import defaultdict
from typing import Any, Callable


class Kept:
    def __init__(self, connect: Callable[[], sqlite3.Connection]):
        self._connect = connect  # must be usable from any thread
        self._watch: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self._turns: dict[Any, threading.RLock] = defaultdict(threading.RLock)
        self._found: dict[Any, tuple[int, Any]] = {}
        self.born = ""  # which counting a mark belongs to

    def mark(self) -> int:
        """A number that is different whenever the file is. The connection that asks never writes, so every write counts.
        It also stays open, which saves SQLite from putting the whole file in order after each small write."""
        with self._lock:
            if self._watch is None:
                self._watch = self._connect()
                self._found.clear()  # a new connection counts from the start again
                self.born = uuid.uuid4().hex[:8]
            return int(self._watch.execute("PRAGMA data_version").fetchone()[0])

    def __call__(self, key: Any, work: Callable[[], Any]) -> Any:
        """work(), or what it gave last time if nothing has changed since. Whoever gets it must leave it as it is."""
        mark = self.mark()
        found = self._found.get(key)
        if found and found[0] == mark:
            return found[1]
        with self._lock:
            turn = self._turns[key]
        with turn:  # one at a time: whoever comes second gets what the first one found
            mark = self.mark()  # taken before the reading, so a write in between only means reading again
            found = self._found.get(key)
            if found and found[0] == mark:
                return found[1]
            value = work()
            for old in [k for k, (then, _) in list(self._found.items()) if then != mark]:
                self._found.pop(old, None)  # nobody will ask for these again
            self._found[key] = (mark, value)
            return value

    def close(self) -> None:
        with self._lock:
            if self._watch is not None:
                self._watch.close()
                self._watch = None
            self._found.clear()


def unless_seen(request: Any, kept: Kept, what: str, work: Callable[[], Any]) -> Any:
    """An answer that is long to send and to draw. A page that still has the last one, when nothing has changed since, is only
    told that."""
    from starlette.responses import Response  # the first page is on its way before any of this is needed

    tag = f'"{kept.mark()}-{kept.born}"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    whole = kept(("sent", what), lambda: json.dumps(work(), ensure_ascii=False, separators=(",", ":")).encode())
    return Response(whole, media_type="application/json", headers={"ETag": tag})


__all__ = ["Kept", "unless_seen"]
