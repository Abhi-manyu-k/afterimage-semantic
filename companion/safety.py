"""A copy of everything, made before a new version of Afterimage opens a writer's books for the first time."""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

KEPT = 4  # how many of these copies to keep


def _books(data_dir: Path) -> list[Path]:
    return sorted([*data_dir.glob("*.sqlite3"), *(data_dir / "projects").glob("*.sqlite3")])


def _whole(path: Path) -> bool:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        conn.close()


def copy_before_update(data_dir: Path, version: str) -> Path | None:
    """Copy every book and every morning to backups/before-<version>, once, before anything else touches them. The copy only
    counts, and the version is only written down, when each file has been read back whole."""
    mark = data_dir / "opened-with.txt"
    try:
        if mark.read_text(encoding="utf-8").strip() == version:
            return None
    except (OSError, UnicodeDecodeError):
        pass
    books = _books(data_dir)
    dest = data_dir / "backups" / f"before-{version}"
    if books and not dest.exists():
        partial = dest.with_name(dest.name + ".partial")
        shutil.rmtree(partial, ignore_errors=True)
        try:
            for book in books:
                to = partial / book.relative_to(data_dir)
                to.parent.mkdir(parents=True, exist_ok=True)
                source, target = sqlite3.connect(str(book)), sqlite3.connect(str(to))
                try:
                    source.backup(target)
                    target.execute("PRAGMA journal_mode=DELETE")  # one plain file each, with nothing beside it
                finally:
                    target.close()
                    source.close()
                os.chmod(to, 0o600)
                if not _whole(to):
                    raise sqlite3.DatabaseError(f"The copy of {book.name} can't be read back.")
            partial.rename(dest)
        except (OSError, sqlite3.Error) as exc:
            # A full disk must not keep somebody from their own writing. It is tried again next time.
            print(f"Afterimage couldn't make a copy before updating: {exc}", flush=True)
            shutil.rmtree(partial, ignore_errors=True)
            return None
        for old in sorted((p for p in dest.parent.glob("before-*") if p.is_dir() and p != dest), key=lambda p: p.stat().st_mtime)[: -(KEPT - 1)]:
            shutil.rmtree(old, ignore_errors=True)
    mark.write_text(f"{version}\n", encoding="utf-8")
    return dest if books else None


__all__ = ["copy_before_update"]
