"""SQLite WAL storage for projects, revisions, playlists, epistemic records, and learning state."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DEFAULT_LLM_ENDPOINT, DEFAULT_PROJECT_NAME, get_data_dir, sanitize_project_name
from .kept import Kept
from .lent import Lent
from .pages import name_of, read_when, worth_keeping

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS project_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chapters (
    chapter_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    reader_order INTEGER NOT NULL,
    author_notes TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS pieces (
    piece_id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL REFERENCES chapters(chapter_id),
    piece_order INTEGER NOT NULL,
    form TEXT NOT NULL CHECK(form IN ('letter','email','playlist','note','prose')),
    title TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    displayed_sender TEXT,
    sender_certainty TEXT NOT NULL DEFAULT 'unknown'
        CHECK(sender_certainty IN ('unknown','attributed_in_text','independently_corroborated','contested','deliberately_unknown')),
    authorship_evidence TEXT,
    addressee TEXT,
    viewpoint TEXT,
    city TEXT,
    subject TEXT,
    thread_id TEXT,
    reply_to_piece_id TEXT,
    delivery_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK(delivery_status IN ('unknown','delivered','sent_unconfirmed','unsent_draft','private_only','delayed','lost','shared_playlist')),
    disclosure_route TEXT,
    event_time_label TEXT,
    event_sort_key REAL,
    written_time_label TEXT,
    written_sort_key REAL,
    received_time_label TEXT,
    received_sort_key REAL,
    chronology_uncertainty TEXT NOT NULL DEFAULT 'unknown'
        CHECK(chronology_uncertainty IN ('exact','approximate','unknown','relative_only')),
    chronology_note TEXT,
    epistemic_layer TEXT NOT NULL DEFAULT 'manuscript'
        CHECK(epistemic_layer IN ('manuscript','author_intention','real_world_research','rejected_draft')),
    place_time_mode TEXT NOT NULL DEFAULT 'unspecified'
        CHECK(place_time_mode IN ('unspecified','remembered_past','present_lived','historical_claim_needs_source')),
    historical_source_note TEXT,
    intentional_error_note TEXT,
    recipient_heard_version INTEGER,
    current_playlist_version INTEGER NOT NULL DEFAULT 1,
    current_revision_id TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS piece_revisions (
    revision_id TEXT PRIMARY KEY,
    piece_id TEXT NOT NULL REFERENCES pieces(piece_id),
    revision_number INTEGER NOT NULL,
    body TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    playlist_version INTEGER NOT NULL DEFAULT 1,
    checkpoint_type TEXT NOT NULL
        CHECK(checkpoint_type IN ('autosave','manual_checkpoint','import','restore','accepted_edit')),
    parent_revision_id TEXT,
    diff_summary_json TEXT NOT NULL DEFAULT '{}',
    is_machine_origin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_tracks (
    track_entry_id TEXT PRIMARY KEY,
    piece_id TEXT NOT NULL REFERENCES pieces(piece_id),
    revision_id TEXT NOT NULL REFERENCES piece_revisions(revision_id),
    playlist_version INTEGER NOT NULL DEFAULT 1,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    artist TEXT NOT NULL DEFAULT '',
    annotation TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'present'
        CHECK(status IN ('present','missing_gap','deliberate_repeat'))
);

CREATE TABLE IF NOT EXISTS extracted_claims (
    claim_id TEXT PRIMARY KEY,
    piece_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    claim_type TEXT NOT NULL,
    speaker TEXT,
    visibility_scope TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    char_start INTEGER,
    char_end INTEGER,
    track_entry_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS structural_facets (
    piece_id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL,
    facets_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS embeddings (
    piece_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    vector_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(piece_id, revision_id, provider)
);

CREATE TABLE IF NOT EXISTS connections_log (
    connection_id TEXT PRIMARY KEY,
    source_piece_id TEXT NOT NULL,
    source_revision_id TEXT NOT NULL,
    target_piece_id TEXT NOT NULL,
    target_revision_id TEXT NOT NULL,
    retrieval_method TEXT NOT NULL,
    pattern_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'offered'
        CHECK(status IN ('offered','pinned','dismissed','tried','accepted','stale')),
    citations_json TEXT NOT NULL,
    interpretation TEXT NOT NULL,
    proposal TEXT NOT NULL,
    proposed_edit_json TEXT,
    score_breakdown_json TEXT NOT NULL,
    engine_mode TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS learning_evidence (
    evidence_id TEXT PRIMARY KEY,
    piece_id TEXT NOT NULL,
    from_revision_id TEXT,
    to_revision_id TEXT,
    feature_key TEXT NOT NULL,
    scope_correspondent TEXT NOT NULL,
    scope_form TEXT NOT NULL,
    signal_value REAL NOT NULL,
    weight REAL NOT NULL,
    evidence_kind TEXT NOT NULL,
    before_excerpt TEXT NOT NULL DEFAULT '',
    after_excerpt TEXT NOT NULL DEFAULT '',
    is_weak INTEGER NOT NULL DEFAULT 0,
    is_machine_origin INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS preference_rules (
    rule_id TEXT PRIMARY KEY,
    feature_key TEXT NOT NULL,
    scope_correspondent TEXT NOT NULL,
    scope_form TEXT NOT NULL,
    direction REAL NOT NULL,
    confidence REAL NOT NULL,
    status TEXT NOT NULL
        CHECK(status IN ('tentative','confirmed','narrowed','contradicted','erased')),
    description TEXT NOT NULL,
    supporting_examples_json TEXT NOT NULL,
    counterexamples_json TEXT NOT NULL,
    earlier_voice_snapshot_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reply_drafts (
    draft_id TEXT PRIMARY KEY,
    target_piece_id TEXT NOT NULL,
    perspective TEXT NOT NULL,
    draft_body TEXT NOT NULL,
    engine_mode TEXT NOT NULL,
    model_id TEXT,
    fallback_reason TEXT,
    epistemic_audit_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'staged'
        CHECK(status IN ('staged','accepted','discarded')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS undo_log (
    undo_id TEXT PRIMARY KEY,
    action_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pieces_chapter ON pieces(chapter_id, piece_order);
CREATE INDEX IF NOT EXISTS idx_revisions_piece ON piece_revisions(piece_id, revision_number);
CREATE INDEX IF NOT EXISTS idx_revisions_when ON piece_revisions(created_at);
CREATE INDEX IF NOT EXISTS idx_tracks_piece_ver ON playlist_tracks(piece_id, playlist_version, position);
CREATE INDEX IF NOT EXISTS idx_claims_piece ON extracted_claims(piece_id);
CREATE INDEX IF NOT EXISTS idx_evidence_piece ON learning_evidence(piece_id);
CREATE INDEX IF NOT EXISTS idx_connections_src ON connections_log(source_piece_id, status);
CREATE INDEX IF NOT EXISTS idx_pieces_layer_active ON pieces(epistemic_layer, is_active);
CREATE INDEX IF NOT EXISTS idx_connections_tgt ON connections_log(target_piece_id, status);
CREATE INDEX IF NOT EXISTS idx_connections_status ON connections_log(status);
CREATE INDEX IF NOT EXISTS idx_reply_drafts_piece ON reply_drafts(target_piece_id, created_at);
"""

PIECE_METADATA_FIELDS = (
    "chapter_id",
    "piece_order",
    "form",
    "title",
    "displayed_sender",
    "sender_certainty",
    "authorship_evidence",
    "addressee",
    "viewpoint",
    "city",
    "subject",
    "thread_id",
    "reply_to_piece_id",
    "delivery_status",
    "disclosure_route",
    "event_time_label",
    "event_sort_key",
    "written_time_label",
    "written_sort_key",
    "received_time_label",
    "received_sort_key",
    "chronology_uncertainty",
    "chronology_note",
    "epistemic_layer",
    "place_time_mode",
    "historical_source_note",
    "intentional_error_note",
    "recipient_heard_version",
    "current_playlist_version",
    "is_active",
)

LOOSE_ORDER = 1_000_000

DEFAULT_SETTINGS: dict[str, Any] = {
    "personalization_enabled": True,
    "contrast_rate": 0.2,
    "llm_enabled": False,
    "llm_endpoint": DEFAULT_LLM_ENDPOINT,
    "llm_model": "",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id(prefix: str = "id") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def piece_metadata_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    return {field: row.get(field) for field in PIECE_METADATA_FIELDS if field in row}


def list_projects(data_dir: Path | None = None) -> list[str]:
    root = get_data_dir(data_dir)
    proj_dir = root / "projects"
    names = sorted(p.stem for p in proj_dir.glob("*.sqlite3") if p.is_file())
    if DEFAULT_PROJECT_NAME not in names:
        names.insert(0, DEFAULT_PROJECT_NAME)
    return names


def project_db_path(project_name: str, data_dir: Path | None = None) -> Path:
    root = get_data_dir(data_dir)
    safe = sanitize_project_name(project_name)
    return root / "projects" / f"{safe}.sqlite3"


def _later(years: float) -> str:
    whole = round(years)
    return "A year or so later" if whole <= 1 else f"About {whole} years later"


class CompanionDB:
    """Thread-safe SQLite manager for a single writing project. Its connections are lent for one call at a time."""

    def __init__(self, project_name: str = DEFAULT_PROJECT_NAME, data_dir: Path | None = None, small_mem: bool | None = None):
        from . import keeper

        self.data_dir = get_data_dir(data_dir)
        self.project_name = sanitize_project_name(project_name)
        self.db_path = project_db_path(self.project_name, self.data_dir)
        self._small_mem = keeper.small() if small_mem is None else bool(small_mem)
        self._local = threading.local()
        self._lent = Lent(self._connect)
        self.kept = Kept(self._open_watch)
        self._made: set[str] = set()
        self.init_schema()

    def _open_watch(self) -> sqlite3.Connection:
        """Dedicated non-writing connection so PRAGMA data_version observes every commit."""
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")  # every save is on the disk itself before it counts as saved
        if self._small_mem:
            conn.execute("PRAGMA cache_size=-4096")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA mmap_size=16777216")
        else:
            conn.execute("PRAGMA cache_size=-16384")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA mmap_size=134217728")
        return conn

    def shrink_memory(self) -> None:
        """Ask SQLite to give back what its waiting connections remember of the pages they read."""
        self._lent.shrink()

    def make(self, schema: str) -> None:
        """Tables another part of the app needs. Looked at once for each book that is opened."""
        if schema not in self._made:
            with self.read() as conn:
                conn.executescript(schema)
            self._made.add(schema)

    def close(self) -> None:
        """Whatever is being written now is finished first, on its own connection."""
        self.kept.close()
        self._lent.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lent() as conn:
            if conn.in_transaction:
                depth = getattr(self._local, "sp_depth", 0) + 1
                self._local.sp_depth = depth
                sp = f"db_sp_{depth}"
                conn.execute(f"SAVEPOINT {sp}")
                try:
                    yield conn
                except Exception:
                    conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                    conn.execute(f"RELEASE SAVEPOINT {sp}")
                    raise
                else:
                    conn.execute(f"RELEASE SAVEPOINT {sp}")
                finally:
                    self._local.sp_depth = depth - 1
                return
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with self._lent() as conn:
            yield conn

    def init_schema(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.read() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA_SQL)
            now = utc_now()
            for key, val in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO project_settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                    (key, json.dumps(val), now),
                )
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def backup(self, tag: str = "manual") -> Path:
        safe_tag = "".join(ch for ch in tag if ch.isalnum() or ch in "_-")[:24] or "manual"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = self.data_dir / "backups" / f"{self.project_name}_{stamp}_{safe_tag}.sqlite3"
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self.read() as conn:
            dest_conn = sqlite3.connect(str(dest))
            try:
                conn.backup(dest_conn)
            finally:
                dest_conn.close()
        return dest

    def daily_backup(self, keep: int = 14) -> Path | None:
        """One copy of this book per day it is opened, once it holds anything."""
        with self.read() as conn:
            if not any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in ("pieces", "world_stars", "world_figures")):
                return None
        folder = self.data_dir / "backups"
        dest = folder / f"book_{self.project_name}_{datetime.now():%Y-%m-%d}.sqlite3"
        if dest.exists():
            return dest
        folder.mkdir(parents=True, exist_ok=True)
        partial = dest.with_suffix(".partial")
        partial.unlink(missing_ok=True)
        with self.read() as conn:
            target = sqlite3.connect(str(partial))
            try:
                conn.backup(target)
            finally:
                target.close()
        os.chmod(partial, 0o600)
        partial.replace(dest)
        dated = "[0-9]" * 4 + "-" + "[0-9]" * 2 + "-" + "[0-9]" * 2
        for stale in sorted(folder.glob(f"book_{self.project_name}_{dated}.sqlite3"))[:-keep]:
            stale.unlink()
        return dest

    def _load_settings(self) -> list[tuple[str, str]]:
        with self.read() as conn:
            return [(r["key"], r["value_json"]) for r in conn.execute("SELECT key, value_json FROM project_settings")]

    def get_settings(self) -> dict[str, Any]:
        """The caller's own copy, all the way down: what is changed in it is not changed for anybody else."""
        return {**DEFAULT_SETTINGS, **{key: json.loads(value) for key, value in self.kept("settings", self._load_settings)}}

    def update_setting(self, key: str, value: Any) -> None:
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO project_settings(key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (key, json.dumps(value), now),
            )

    def log_undo(self, action_type: str, payload: dict[str, Any]) -> str:
        undo_id = new_id("undo")
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO undo_log(undo_id, action_type, payload_json, created_at) VALUES (?, ?, ?, ?)",
                (undo_id, action_type, json.dumps(payload), utc_now()),
            )
        return undo_id

    def pop_undo(self) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM undo_log ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM undo_log WHERE undo_id=?", (row["undo_id"],))
            return {
                "undo_id": row["undo_id"],
                "action_type": row["action_type"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
            }

    def list_chapters(self, include_inactive: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM chapters"
        if not include_inactive:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY reader_order ASC, created_at ASC"
        with self.read() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def get_chapter(self, chapter_id: str) -> dict[str, Any] | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM chapters WHERE chapter_id=?", (chapter_id,)).fetchone()
            return dict(row) if row else None

    def create_chapter(
        self,
        title: str = "",
        author_notes: str = "",
        reader_order: int | None = None,
        chapter_id: str | None = None,
    ) -> dict[str, Any]:
        cid = chapter_id or new_id("ch")
        now = utc_now()
        with self.transaction() as conn:
            if reader_order is None:
                # Loose pages always stay last; new chapters go before them.
                mx = conn.execute("SELECT COALESCE(MAX(reader_order), -1) FROM chapters WHERE reader_order < ?", (LOOSE_ORDER,)).fetchone()[0]
                reader_order = int(mx) + 1
            conn.execute(
                """
                INSERT INTO chapters(chapter_id, title, reader_order, author_notes, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (cid, title, reader_order, author_notes, now, now),
            )
            row = conn.execute("SELECT * FROM chapters WHERE chapter_id=?", (cid,)).fetchone()
            return dict(row)

    def update_chapter(self, chapter_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"title", "author_notes", "reader_order", "is_active"}
        filtered = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if "is_active" in filtered:
            filtered["is_active"] = 1 if filtered["is_active"] else 0
        now = utc_now()
        with self.transaction() as conn:
            existing = conn.execute("SELECT * FROM chapters WHERE chapter_id=?", (chapter_id,)).fetchone()
            if existing is None:
                return None
            if filtered:
                if filtered.get("is_active") == 0:
                    filtered["deleted_at"] = now
                elif filtered.get("is_active") == 1:
                    filtered["deleted_at"] = None
                filtered["updated_at"] = now
                cols = ", ".join(f"{k}=?" for k in filtered)
                conn.execute(
                    f"UPDATE chapters SET {cols} WHERE chapter_id=?",
                    [*filtered.values(), chapter_id],
                )
            row = conn.execute("SELECT * FROM chapters WHERE chapter_id=?", (chapter_id,)).fetchone()
            return dict(row)

    def reorder_chapters(self, ordered_ids: list[str]) -> list[dict[str, Any]]:
        now = utc_now()
        with self.transaction() as conn:
            for idx, cid in enumerate(ordered_ids):
                conn.execute(
                    "UPDATE chapters SET reader_order=?, updated_at=? WHERE chapter_id=?",
                    (idx, now, cid),
                )
        return self.list_chapters(include_inactive=False)

    def list_pieces(
        self,
        include_inactive: bool = False,
        epistemic_layer: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_inactive:
            clauses.append("p.is_active = 1 AND c.is_active = 1")
        if epistemic_layer:
            clauses.append("p.epistemic_layer = ?")
            params.append(epistemic_layer)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT p.*, c.reader_order AS chapter_reader_order, c.title AS chapter_title
            FROM pieces p
            JOIN chapters c ON c.chapter_id = p.chapter_id
            {where}
            ORDER BY c.reader_order ASC, p.piece_order ASC, p.created_at ASC
        """
        with self.read() as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return rows

    def get_piece(self, piece_id: str, include_tracks: bool = True) -> dict[str, Any] | None:
        with self.read() as conn:
            row = conn.execute(
                """
                SELECT p.*, c.reader_order AS chapter_reader_order, c.title AS chapter_title
                FROM pieces p
                JOIN chapters c ON c.chapter_id = p.chapter_id
                WHERE p.piece_id = ?
                """,
                (piece_id,),
            ).fetchone()
            if row is None:
                return None
            out = dict(row)
            if include_tracks:
                out["tracks"] = self._fetch_tracks(conn, piece_id, out["current_playlist_version"])
            return out

    def _fetch_tracks(
        self,
        conn: sqlite3.Connection,
        piece_id: str,
        playlist_version: int | None = None,
    ) -> list[dict[str, Any]]:
        if playlist_version is not None:
            rows = conn.execute(
                """
                SELECT * FROM playlist_tracks
                WHERE piece_id=? AND playlist_version=? AND revision_id=(
                    SELECT revision_id FROM playlist_tracks WHERE piece_id=? AND playlist_version=? ORDER BY rowid DESC LIMIT 1)
                ORDER BY position ASC, rowid ASC
                """,
                (piece_id, playlist_version, piece_id, playlist_version),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM playlist_tracks
                WHERE piece_id=?
                ORDER BY playlist_version ASC, position ASC, rowid ASC
                """,
                (piece_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_playlist_tracks(self, piece_id: str, playlist_version: int | None = None) -> list[dict[str, Any]]:
        with self.read() as conn:
            return self._fetch_tracks(conn, piece_id, playlist_version)

    def get_playlist_tracks_batch(self, items: list[tuple[str, int]]) -> dict[str, list[dict[str, Any]]]:
        """Fetch latest-revision playlist tracks for multiple (piece_id, playlist_version) pairs in one query."""
        if not items:
            return {}
        wanted = {pid: ver for pid, ver in items}
        piece_ids = list(wanted)
        out: dict[str, list[dict[str, Any]]] = {pid: [] for pid in piece_ids}
        latest_rev: dict[tuple[str, int], tuple[int, str]] = {}
        rows_by_key: dict[tuple[str, int, str], list[dict[str, Any]]] = {}
        with self.read() as conn:
            for start in range(0, len(piece_ids), 400):
                chunk = piece_ids[start : start + 400]
                placeholders = ",".join("?" * len(chunk))
                rows = conn.execute(
                    f"""
                    SELECT rowid AS _track_rowid, * FROM playlist_tracks
                    WHERE piece_id IN ({placeholders})
                    ORDER BY piece_id ASC, position ASC, rowid ASC
                    """,
                    chunk,
                ).fetchall()
                for r in rows:
                    pid = r["piece_id"]
                    ver = int(r["playlist_version"])
                    if wanted.get(pid) != ver:
                        continue
                    rev = r["revision_id"]
                    rid = int(r["_track_rowid"])
                    prev = latest_rev.get((pid, ver))
                    if prev is None or rid > prev[0]:
                        latest_rev[(pid, ver)] = (rid, rev)
                    item = dict(r)
                    item.pop("_track_rowid", None)
                    rows_by_key.setdefault((pid, ver, rev), []).append(item)
        for (pid, ver), (_, rev) in latest_rev.items():
            out[pid] = rows_by_key.get((pid, ver, rev), [])
        return out

    def has_active_pieces(self, epistemic_layer: str | None = None) -> bool:
        sql = "SELECT 1 FROM pieces p JOIN chapters c ON c.chapter_id = p.chapter_id WHERE p.is_active = 1 AND c.is_active = 1"
        params: list[Any] = []
        if epistemic_layer:
            sql += " AND p.epistemic_layer = ?"
            params.append(epistemic_layer)
        sql += " LIMIT 1"
        with self.read() as conn:
            return conn.execute(sql, params).fetchone() is not None

    def get_playlist_versions(self, piece_id: str) -> list[dict[str, Any]]:
        with self.read() as conn:
            vers = conn.execute(
                "SELECT DISTINCT playlist_version FROM playlist_tracks WHERE piece_id=? ORDER BY playlist_version ASC",
                (piece_id,),
            ).fetchall()
            out = []
            for v in vers:
                ver_num = int(v["playlist_version"])
                out.append(
                    {
                        "playlist_version": ver_num,
                        "tracks": self._fetch_tracks(conn, piece_id, ver_num),
                    }
                )
            return out

    def create_piece(
        self,
        data: dict[str, Any],
        tracks: list[dict[str, Any]] | None = None,
        checkpoint_type: str = "manual_checkpoint",
        is_machine_origin: bool = False,
        piece_id: str | None = None,
        revision_id: str | None = None,
    ) -> dict[str, Any]:
        pid = piece_id or new_id("pc")
        rid = revision_id or new_id("rev")
        now = utc_now()
        body = data.get("body", "")
        if body is None:
            body = ""
        # Never strip or normalize body text: preserve intentional line breaks, typos, and whitespace.
        with self.transaction() as conn:
            chapter_id = data["chapter_id"]
            if data.get("piece_order") is None:
                mx = conn.execute(
                    "SELECT COALESCE(MAX(piece_order), -1) FROM pieces WHERE chapter_id=?",
                    (chapter_id,),
                ).fetchone()[0]
                piece_order = int(mx) + 1
            else:
                piece_order = int(data["piece_order"])

            playlist_version = int(data.get("current_playlist_version") or 1)
            cols = {
                "piece_id": pid,
                "chapter_id": chapter_id,
                "piece_order": piece_order,
                "form": data.get("form", "prose"),
                "title": data.get("title", "") or "",
                "body": body,
                "displayed_sender": data.get("displayed_sender"),
                "sender_certainty": data.get("sender_certainty", "unknown"),
                "authorship_evidence": data.get("authorship_evidence"),
                "addressee": data.get("addressee"),
                "viewpoint": data.get("viewpoint"),
                "city": data.get("city"),
                "subject": data.get("subject"),
                "thread_id": data.get("thread_id"),
                "reply_to_piece_id": data.get("reply_to_piece_id"),
                "delivery_status": data.get("delivery_status", "unknown"),
                "disclosure_route": data.get("disclosure_route"),
                "event_time_label": data.get("event_time_label"),
                "event_sort_key": data.get("event_sort_key"),
                "written_time_label": data.get("written_time_label"),
                "written_sort_key": data.get("written_sort_key"),
                "received_time_label": data.get("received_time_label"),
                "received_sort_key": data.get("received_sort_key"),
                "chronology_uncertainty": data.get("chronology_uncertainty", "unknown"),
                "chronology_note": data.get("chronology_note"),
                "epistemic_layer": data.get("epistemic_layer", "manuscript"),
                "place_time_mode": data.get("place_time_mode", "unspecified"),
                "historical_source_note": data.get("historical_source_note"),
                "intentional_error_note": data.get("intentional_error_note"),
                "recipient_heard_version": data.get("recipient_heard_version"),
                "current_playlist_version": playlist_version,
                "current_revision_id": rid,
                "is_active": 1,
                "created_at": now,
                "updated_at": now,
            }
            names = ", ".join(cols.keys())
            placeholders = ", ".join("?" for _ in cols)
            conn.execute(f"INSERT INTO pieces({names}) VALUES ({placeholders})", list(cols.values()))

            meta_snap = piece_metadata_snapshot(cols)
            conn.execute(
                """
                INSERT INTO piece_revisions(
                    revision_id, piece_id, revision_number, body, metadata_json,
                    playlist_version, checkpoint_type, parent_revision_id,
                    diff_summary_json, is_machine_origin, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, NULL, '{}', ?, ?)
                """,
                (rid, pid, body, json.dumps(meta_snap), playlist_version, checkpoint_type, 1 if is_machine_origin else 0, now),
            )
            if tracks:
                for idx, tr in enumerate(tracks):
                    tid = tr.get("track_entry_id") or new_id("trk")
                    pos = tr.get("position") if tr.get("position") is not None else idx + 1
                    conn.execute(
                        """
                        INSERT INTO playlist_tracks(
                            track_entry_id, piece_id, revision_id, playlist_version,
                            position, title, artist, annotation, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            tid,
                            pid,
                            rid,
                            playlist_version,
                            int(pos),
                            tr["title"],
                            tr.get("artist", "") or "",
                            tr.get("annotation", "") or "",
                            tr.get("status", "present"),
                        ),
                    )
        return self.get_piece(pid, include_tracks=True)  # type: ignore[return-value]

    def update_piece_autosave(self, piece_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        """Persist current draft edits quietly without creating a noisy learning checkpoint."""
        allowed = set(PIECE_METADATA_FIELDS) | {"body"}
        filtered = {k: v for k, v in updates.items() if k in allowed}
        now = utc_now()
        with self.transaction() as conn:
            existing = conn.execute("SELECT * FROM pieces WHERE piece_id=?", (piece_id,)).fetchone()
            if existing is None:
                return None
            ex_dict = dict(existing)
            prev_body = ex_dict["body"]
            prev_rev_id = ex_dict["current_revision_id"]
            if not filtered:
                return self.get_piece(piece_id, include_tracks=True)

            # Save an undo snapshot on substantive edits before overwriting.
            if "body" in filtered and filtered["body"] != prev_body:
                conn.execute(
                    "INSERT INTO undo_log(undo_id, action_type, payload_json, created_at) VALUES (?, 'piece_body', ?, ?)",
                    (new_id("undo"), json.dumps({"piece_id": piece_id, "body": prev_body}), now),
                )

            # Always advance revision_id on autosave so citations never silently mismatch changed text.
            # Keep last autosave revision separate from manual checkpoints.
            new_rev_id = prev_rev_id
            if "body" in filtered and filtered["body"] != prev_body:
                max_num = conn.execute(
                    "SELECT COALESCE(MAX(revision_number), 0) FROM piece_revisions WHERE piece_id=?",
                    (piece_id,),
                ).fetchone()[0]
                new_rev_id = new_id("rev")
                merged = dict(ex_dict)
                merged.update(filtered)
                conn.execute(
                    """
                    INSERT INTO piece_revisions(
                        revision_id, piece_id, revision_number, body, metadata_json,
                        playlist_version, checkpoint_type, parent_revision_id,
                        diff_summary_json, is_machine_origin, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'autosave', ?, '{}', 0, ?)
                    """,
                    (
                        new_rev_id,
                        piece_id,
                        int(max_num) + 1,
                        filtered["body"],
                        json.dumps(piece_metadata_snapshot(merged)),
                        int(merged["current_playlist_version"]),
                        prev_rev_id,
                        now,
                    ),
                )
                # Keep playlist tracks linked to the current revision for version lookup.
                if merged.get("form") == "playlist":
                    old_tracks = self._fetch_tracks(conn, piece_id, int(merged["current_playlist_version"]))
                    for tr in old_tracks:
                        conn.execute(
                            """
                            INSERT INTO playlist_tracks(
                                track_entry_id, piece_id, revision_id, playlist_version,
                                position, title, artist, annotation, status
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_id("trk"),
                                piece_id,
                                new_rev_id,
                                int(merged["current_playlist_version"]),
                                tr["position"],
                                tr["title"],
                                tr["artist"],
                                tr["annotation"],
                                tr["status"],
                            ),
                        )
                filtered["current_revision_id"] = new_rev_id

            filtered["updated_at"] = now
            cols = ", ".join(f"{k}=?" for k in filtered)
            conn.execute(
                f"UPDATE pieces SET {cols} WHERE piece_id=?",
                [*filtered.values(), piece_id],
            )
            if new_rev_id != prev_rev_id:
                self._fold_autosave(conn, piece_id, prev_rev_id, new_rev_id, now)
        return self.get_piece(piece_id, include_tracks=True)

    @staticmethod
    def _fold_autosave(
        conn: sqlite3.Connection, piece_id: str, prev_rev_id: str | None, new_rev_id: str, now: str
    ) -> None:
        """Keep one autosave per five minutes, so history stays readable and the file stays small. Whatever was there before a line or
        more went is always kept, so that it can be put back."""

        def bucket(stamp: str) -> int:
            return int(datetime.fromisoformat(stamp).timestamp() // 300)

        def revision(revision_id: str | None) -> sqlite3.Row | None:
            return conn.execute("SELECT * FROM piece_revisions WHERE revision_id=?", (revision_id,)).fetchone()

        def passing(rev: sqlite3.Row | None) -> bool:
            return (rev is not None and rev["checkpoint_type"] == "autosave" and bucket(rev["created_at"]) == bucket(now)
                    and not conn.execute("SELECT 1 FROM playlist_tracks WHERE revision_id=? LIMIT 1", (rev["revision_id"],)).fetchone())

        def fold(rev: sqlite3.Row, into: str) -> None:
            conn.execute("UPDATE piece_revisions SET parent_revision_id=? WHERE revision_id=?", (rev["parent_revision_id"], into))
            conn.execute("DELETE FROM piece_revisions WHERE revision_id=?", (rev["revision_id"],))
            conn.execute("DELETE FROM embeddings WHERE revision_id=?", (rev["revision_id"],))

        prev = revision(prev_rev_id)
        if not passing(prev):
            return
        before = revision(prev["parent_revision_id"])
        keep, still = worth_keeping(before["body"] if before is not None else None, prev["body"], revision(new_rev_id)["body"])
        if not still and passing(before):
            fold(before, prev["revision_id"])
            prev = revision(prev_rev_id)
        if not keep:
            fold(prev, new_rev_id)

    def create_checkpoint(
        self,
        piece_id: str,
        body: str | None = None,
        note: str = "",
        checkpoint_type: str = "manual_checkpoint",
        is_machine_origin: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
        """Save a deliberate revision checkpoint. Returns (piece, prev_checkpoint_rev, new_rev)."""
        now = utc_now()
        with self.transaction() as conn:
            existing = conn.execute("SELECT * FROM pieces WHERE piece_id=?", (piece_id,)).fetchone()
            if existing is None:
                raise KeyError(f"Piece {piece_id} not found")
            ex_dict = dict(existing)
            new_body = ex_dict["body"] if body is None else body
            prev_cp = conn.execute(
                """
                SELECT * FROM piece_revisions
                WHERE piece_id=? AND checkpoint_type IN ('manual_checkpoint','import','restore','accepted_edit')
                ORDER BY revision_number DESC LIMIT 1
                """,
                (piece_id,),
            ).fetchone()
            prev_rev = dict(prev_cp) if prev_cp else None
            max_num = conn.execute(
                "SELECT COALESCE(MAX(revision_number), 0) FROM piece_revisions WHERE piece_id=?",
                (piece_id,),
            ).fetchone()[0]
            new_rev_id = new_id("rev")
            merged = dict(ex_dict)
            merged["body"] = new_body
            diff_summary = {"note": note, "char_delta": len(new_body) - len(prev_rev["body"]) if prev_rev else 0}
            conn.execute(
                """
                INSERT INTO piece_revisions(
                    revision_id, piece_id, revision_number, body, metadata_json,
                    playlist_version, checkpoint_type, parent_revision_id,
                    diff_summary_json, is_machine_origin, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_rev_id,
                    piece_id,
                    int(max_num) + 1,
                    new_body,
                    json.dumps(piece_metadata_snapshot(merged)),
                    int(ex_dict["current_playlist_version"]),
                    checkpoint_type,
                    ex_dict["current_revision_id"],
                    json.dumps(diff_summary),
                    1 if is_machine_origin else 0,
                    now,
                ),
            )
            if ex_dict["form"] == "playlist":
                cur_tracks = self._fetch_tracks(conn, piece_id, int(ex_dict["current_playlist_version"]))
                for tr in cur_tracks:
                    conn.execute(
                        """
                        INSERT INTO playlist_tracks(
                            track_entry_id, piece_id, revision_id, playlist_version,
                            position, title, artist, annotation, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("trk"),
                            piece_id,
                            new_rev_id,
                            int(ex_dict["current_playlist_version"]),
                            tr["position"],
                            tr["title"],
                            tr["artist"],
                            tr["annotation"],
                            tr["status"],
                        ),
                    )
            conn.execute(
                "UPDATE pieces SET body=?, current_revision_id=?, updated_at=? WHERE piece_id=?",
                (new_body, new_rev_id, now, piece_id),
            )
            new_rev_row = dict(
                conn.execute("SELECT * FROM piece_revisions WHERE revision_id=?", (new_rev_id,)).fetchone()
            )
        return self.get_piece(piece_id, include_tracks=True), prev_rev, new_rev_row  # type: ignore[return-value]

    def update_playlist(
        self,
        piece_id: str,
        tracks: list[dict[str, Any]],
        recipient_heard_version: int | None = None,
        checkpoint_note: str = "",
    ) -> dict[str, Any]:
        """Store a new immutable playlist version, preserving duplicates, gaps, and order diffs."""
        now = utc_now()
        with self.transaction() as conn:
            existing = conn.execute("SELECT * FROM pieces WHERE piece_id=?", (piece_id,)).fetchone()
            if existing is None:
                raise KeyError(f"Piece {piece_id} not found")
            ex_dict = dict(existing)
            prev_ver = int(ex_dict["current_playlist_version"])
            prev_tracks = self._fetch_tracks(conn, piece_id, prev_ver)
            new_ver = prev_ver + 1 if prev_tracks else prev_ver

            max_num = conn.execute(
                "SELECT COALESCE(MAX(revision_number), 0) FROM piece_revisions WHERE piece_id=?",
                (piece_id,),
            ).fetchone()[0]
            new_rev_id = new_id("rev")

            # Compute diff against previous version (titles, order, repeats, missing gaps).
            prev_keys = [(t["title"], t["artist"], t["status"]) for t in prev_tracks]
            new_keys = [(t["title"], t.get("artist", ""), t.get("status", "present")) for t in tracks]
            seen_titles: dict[str, int] = {}
            duplicates: list[str] = []
            for t in tracks:
                key = f"{t['title'].strip().lower()}::{t.get('artist','').strip().lower()}"
                seen_titles[key] = seen_titles.get(key, 0) + 1
                if seen_titles[key] == 2:
                    duplicates.append(t["title"])
            missing_gaps = [t["title"] for t in tracks if t.get("status") == "missing_gap"]
            diff = {
                "note": checkpoint_note,
                "previous_version": prev_ver,
                "new_version": new_ver,
                "added": [k[0] for k in new_keys if k not in prev_keys],
                "removed": [k[0] for k in prev_keys if k not in new_keys],
                "reordered": [k[0] for k in prev_keys if k in new_keys] != [k[0] for k in new_keys if k in prev_keys],
                "duplicates": duplicates,
                "missing_gaps": missing_gaps,
            }

            heard_ver = ex_dict["recipient_heard_version"] if recipient_heard_version is None else recipient_heard_version
            merged = dict(ex_dict)
            merged["current_playlist_version"] = new_ver
            merged["recipient_heard_version"] = heard_ver
            conn.execute(
                """
                INSERT INTO piece_revisions(
                    revision_id, piece_id, revision_number, body, metadata_json,
                    playlist_version, checkpoint_type, parent_revision_id,
                    diff_summary_json, is_machine_origin, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'manual_checkpoint', ?, ?, 0, ?)
                """,
                (
                    new_rev_id,
                    piece_id,
                    int(max_num) + 1,
                    ex_dict["body"],
                    json.dumps(piece_metadata_snapshot(merged)),
                    new_ver,
                    ex_dict["current_revision_id"],
                    json.dumps(diff),
                    now,
                ),
            )
            for idx, tr in enumerate(tracks):
                tid = new_id("trk")
                pos = tr.get("position") if tr.get("position") is not None else idx + 1
                conn.execute(
                    """
                    INSERT INTO playlist_tracks(
                        track_entry_id, piece_id, revision_id, playlist_version,
                        position, title, artist, annotation, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        piece_id,
                        new_rev_id,
                        new_ver,
                        int(pos),
                        tr["title"],
                        tr.get("artist", "") or "",
                        tr.get("annotation", "") or "",
                        tr.get("status", "present"),
                    ),
                )
            conn.execute(
                """
                UPDATE pieces
                SET current_playlist_version=?, recipient_heard_version=?, current_revision_id=?, updated_at=?
                WHERE piece_id=?
                """,
                (new_ver, heard_ver, new_rev_id, now, piece_id),
            )
        piece = self.get_piece(piece_id, include_tracks=True)
        return {"piece": piece, "version_diff": diff, "versions": self.get_playlist_versions(piece_id)}

    def list_revisions(self, piece_id: str) -> list[dict[str, Any]]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM piece_revisions WHERE piece_id=? ORDER BY revision_number DESC",
                (piece_id,),
            ).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["metadata"] = json.loads(item["metadata_json"])
                item["diff_summary"] = json.loads(item["diff_summary_json"] or "{}")
                out.append(item)
            return out

    def restore_revision(self, piece_id: str, revision_id: str) -> dict[str, Any]:
        now = utc_now()
        with self.transaction() as conn:
            target = conn.execute(
                "SELECT * FROM piece_revisions WHERE piece_id=? AND revision_id=?",
                (piece_id, revision_id),
            ).fetchone()
            if target is None:
                raise KeyError(f"Revision {revision_id} not found for piece {piece_id}")
            t_dict = dict(target)
            meta = json.loads(t_dict["metadata_json"])
            max_num = conn.execute(
                "SELECT COALESCE(MAX(revision_number), 0) FROM piece_revisions WHERE piece_id=?",
                (piece_id,),
            ).fetchone()[0]
            new_rev_id = new_id("rev")
            conn.execute(
                """
                INSERT INTO piece_revisions(
                    revision_id, piece_id, revision_number, body, metadata_json,
                    playlist_version, checkpoint_type, parent_revision_id,
                    diff_summary_json, is_machine_origin, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'restore', ?, ?, 0, ?)
                """,
                (
                    new_rev_id,
                    piece_id,
                    int(max_num) + 1,
                    t_dict["body"],
                    t_dict["metadata_json"],
                    int(t_dict["playlist_version"]),
                    revision_id,
                    json.dumps({"restored_from": revision_id, "restored_number": t_dict["revision_number"]}),
                    now,
                ),
            )
            restore_tracks = conn.execute(
                "SELECT * FROM playlist_tracks WHERE piece_id=? AND revision_id=? ORDER BY position ASC",
                (piece_id, revision_id),
            ).fetchall()
            if restore_tracks:
                ver = int(t_dict["playlist_version"])
                conn.execute(
                    "DELETE FROM playlist_tracks WHERE piece_id=? AND playlist_version=?",
                    (piece_id, ver),
                )
                for tr in restore_tracks:
                    conn.execute(
                        """
                        INSERT INTO playlist_tracks(
                            track_entry_id, piece_id, revision_id, playlist_version,
                            position, title, artist, annotation, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("trk"),
                            piece_id,
                            new_rev_id,
                            ver,
                            tr["position"],
                            tr["title"],
                            tr["artist"],
                            tr["annotation"],
                            tr["status"],
                        ),
                    )
            allowed_meta = {k: v for k, v in meta.items() if k in PIECE_METADATA_FIELDS and k != "chapter_id"}
            allowed_meta["body"] = t_dict["body"]
            allowed_meta["current_revision_id"] = new_rev_id
            allowed_meta["current_playlist_version"] = int(t_dict["playlist_version"])
            allowed_meta["is_active"] = 1
            allowed_meta["deleted_at"] = None
            allowed_meta["updated_at"] = now
            cols = ", ".join(f"{k}=?" for k in allowed_meta)
            conn.execute(f"UPDATE pieces SET {cols} WHERE piece_id=?", [*allowed_meta.values(), piece_id])
        return self.get_piece(piece_id, include_tracks=True)  # type: ignore[return-value]

    def save_tracks(self, piece_id: str, tracks: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Quietly keep the playlist as it stands. Once someone has heard a version, changes become the next one."""
        piece = self.get_piece(piece_id, include_tracks=False)
        if piece is None:
            return None
        version = int(piece["current_playlist_version"])
        if piece["recipient_heard_version"] is not None and int(piece["recipient_heard_version"]) >= version:
            return self.update_playlist(piece_id, tracks)["piece"]
        with self.transaction() as conn:
            conn.execute("DELETE FROM playlist_tracks WHERE piece_id=? AND playlist_version=?", (piece_id, version))
            conn.executemany(
                "INSERT INTO playlist_tracks(track_entry_id, piece_id, revision_id, playlist_version, position, title, artist, annotation, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(new_id("trk"), piece_id, piece["current_revision_id"], version, i + 1, t["title"], t.get("artist") or "",
                  t.get("annotation") or "", t.get("status") or "present") for i, t in enumerate(tracks)],
            )
            conn.execute("UPDATE pieces SET updated_at=? WHERE piece_id=?", (utc_now(), piece_id))
        return self.get_piece(piece_id)

    def soft_delete_piece(self, piece_id: str) -> dict[str, Any] | None:
        now = utc_now()
        with self.transaction() as conn:
            existing = conn.execute("SELECT * FROM pieces WHERE piece_id=?", (piece_id,)).fetchone()
            if existing is None:
                return None
            conn.execute(
                "UPDATE pieces SET is_active=0, deleted_at=?, updated_at=? WHERE piece_id=?",
                (now, now, piece_id),
            )
            conn.execute(
                "INSERT INTO undo_log(undo_id, action_type, payload_json, created_at) VALUES (?, 'delete_piece', ?, ?)",
                (new_id("undo"), json.dumps({"piece_id": piece_id}), now),
            )
        return self.get_piece(piece_id, include_tracks=True)

    def restore_piece(self, piece_id: str) -> dict[str, Any] | None:
        now = utc_now()
        with self.transaction() as conn:
            existing = conn.execute("SELECT * FROM pieces WHERE piece_id=?", (piece_id,)).fetchone()
            if existing is None:
                return None
            conn.execute(
                "UPDATE pieces SET is_active=1, deleted_at=NULL, updated_at=? WHERE piece_id=?",
                (now, piece_id),
            )
        return self.get_piece(piece_id, include_tracks=True)

    def reorder_pieces(self, items: list[dict[str, Any]]) -> None:
        now = utc_now()
        with self.transaction() as conn:
            for item in items:
                conn.execute(
                    "UPDATE pieces SET chapter_id=?, piece_order=?, updated_at=? WHERE piece_id=?",
                    (item["chapter_id"], int(item["piece_order"]), now, item["piece_id"]),
                )

    def list_correspondents(self) -> list[str]:
        with self.read() as conn:
            rows = conn.execute(
                """
                SELECT displayed_sender, addressee, viewpoint FROM pieces
                WHERE is_active=1 AND epistemic_layer='manuscript'
                """
            ).fetchall()
        names: set[str] = set()
        for r in rows:
            for key in ("displayed_sender", "addressee", "viewpoint"):
                val = (r[key] or "").strip()
                if val:
                    names.add(val)
        return sorted(names)

    def piece_searchable_text(self, piece: dict[str, Any]) -> str:
        """Assemble exact text representation including playlist titles/artists/annotations."""
        parts = []
        if piece.get("title"):
            parts.append(piece["title"])
        if piece.get("subject"):
            parts.append(piece["subject"])
        if piece.get("body"):
            parts.append(piece["body"])
        tracks = piece.get("tracks")
        if tracks is None and piece.get("form") == "playlist":
            tracks = self.get_playlist_tracks(piece["piece_id"], piece.get("current_playlist_version"))
        if tracks:
            for tr in tracks:
                line = f"{tr.get('position','')}. {tr.get('title','')} {tr.get('artist','')} {tr.get('annotation','')}".strip()
                if line:
                    parts.append(line)
        return "\n".join(parts)

    def build_chronology_view(self, pieces: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Return pieces ordered chronologically while preserving uncertain dates and gaps."""
        if pieces is None:
            pieces = self.list_pieces(include_inactive=False, epistemic_layer="manuscript")
        keys = ("event_sort_key", "written_sort_key", "received_sort_key")
        # A writer who numbers time their own way ("1", "2.5") is left to it. Otherwise a date is read where one is written.
        calendar = all(p[k] is None or 1000 <= p[k] < 2200 for p in pieces for k in keys)
        dated_events: list[dict[str, Any]] = []
        undated: list[dict[str, Any]] = []
        for idx, p in enumerate(pieces):
            anchors = []
            for kind, label_key, key_col in (
                ("event", "event_time_label", "event_sort_key"),
                ("written", "written_time_label", "written_sort_key"),
                ("received", "received_time_label", "received_sort_key"),
            ):
                if p.get(key_col) is not None or p.get(label_key):
                    read = read_when(p.get(label_key)) if calendar and p.get(key_col) is None else None
                    anchors.append(
                        {
                            "anchor_type": kind,
                            "label": p.get(label_key) or "",
                            "sort_key": read["key"] if read else p.get(key_col),
                        }
                    )
            entry_base = {
                "piece_id": p["piece_id"],
                "title": name_of(p),
                "form": p["form"],
                "chapter_title": p["chapter_title"],
                "reader_index": idx + 1,
                "displayed_sender": p["displayed_sender"],
                "addressee": p["addressee"],
                "city": p["city"],
                "delivery_status": p["delivery_status"],
                "chronology_uncertainty": p["chronology_uncertainty"],
                "chronology_note": p["chronology_note"],
                "anchors": anchors,
            }
            numeric_keys = [a["sort_key"] for a in anchors if a["sort_key"] is not None]
            if numeric_keys:
                primary_anchor = min(
                    (a for a in anchors if a["sort_key"] is not None),
                    key=lambda a: (a["sort_key"], 0 if a["anchor_type"] == "event" else 1),
                )
                dated_events.append({**entry_base, "primary_sort_key": primary_anchor["sort_key"], "primary_anchor": primary_anchor})
            else:
                undated.append(entry_base)

        dated_events.sort(key=lambda x: (x["primary_sort_key"], x["reader_index"]))
        # Insert explicit gap markers when numeric span jumps noticeably without filling/guessing dates.
        timeline: list[dict[str, Any]] = []
        prev_key: float | None = None
        for item in dated_events:
            cur_key = float(item["primary_sort_key"])
            if prev_key is not None and (cur_key - prev_key) >= 1.0:
                timeline.append(
                    {
                        "type": "gap",
                        "from_key": prev_key,
                        "to_key": cur_key,
                        "span": round(cur_key - prev_key, 2),
                        "note": _later(cur_key - prev_key) if calendar else "Some time passes",
                    }
                )
            timeline.append({"type": "piece", **item})
            prev_key = cur_key

        return {
            "timeline": timeline,
            "undated_or_relative": undated,
            "total_manuscript_pieces": len(pieces),
        }

    def copy_to(self, target_project_name: str) -> Path:
        """A copy under another name, whole even while this one is being written in."""
        dest = project_db_path(target_project_name, self.data_dir)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self.read() as conn:
            target = sqlite3.connect(str(dest))
            try:
                conn.backup(target)
            finally:
                target.close()
        return dest
