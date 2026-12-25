"""Readable Markdown export and lossless JSON export/import preserving metadata and privacy."""

from __future__ import annotations

import json
from typing import Any

from .config import SCHEMA_VERSION
from .db import CompanionDB, PIECE_METADATA_FIELDS, utc_now
from .letters import TABLES as LETTER_TABLES
from .letters import Letters
from .world import TABLES as WORLD_TABLES
from .world import World


def _format_piece_header_md(piece: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    title = piece.get("title") or ""
    form = piece.get("form") or "prose"
    heading = f"### {title}" if title else f"### ({form.title()})"
    lines.append(heading)

    meta_bits: list[str] = [f"Form: {form}"]
    if piece.get("displayed_sender"):
        cert = piece.get("sender_certainty") or "unknown"
        meta_bits.append(f"Displayed sender: {piece['displayed_sender']} ({cert.replace('_', ' ')})")
    elif piece.get("sender_certainty") in {"unknown", "deliberately_unknown"}:
        meta_bits.append(f"Sender: {piece['sender_certainty'].replace('_', ' ')}")
    if piece.get("addressee"):
        meta_bits.append(f"To: {piece['addressee']}")
    if piece.get("city"):
        meta_bits.append(f"Place: {piece['city']}")
    if piece.get("subject"):
        meta_bits.append(f"Subject: {piece['subject']}")
    if piece.get("delivery_status") and piece["delivery_status"] != "unknown":
        meta_bits.append(f"Status: {piece['delivery_status'].replace('_', ' ')}")
    for lbl_key, prefix in (
        ("event_time_label", "Event"),
        ("written_time_label", "Written"),
        ("received_time_label", "Received"),
    ):
        if piece.get(lbl_key):
            meta_bits.append(f"{prefix}: {piece[lbl_key]}")
    if piece.get("chronology_uncertainty") and piece["chronology_uncertainty"] not in {"exact", "unknown"}:
        meta_bits.append(f"Date certainty: {piece['chronology_uncertainty'].replace('_', ' ')}")
    if piece.get("place_time_mode") and piece["place_time_mode"] != "unspecified":
        meta_bits.append(f"Mode: {piece['place_time_mode'].replace('_', ' ')}")
    lines.append(f"*{' · '.join(meta_bits)}*")
    lines.append("")
    return lines


def export_readable_markdown(db: CompanionDB, order: str = "reader", include_private: bool = True) -> str:
    """Export active manuscript pieces cleanly without forcing dates or altering author prose."""
    out: list[str] = [f"# {db.project_name}", ""]
    pieces = db.list_pieces(include_inactive=False, epistemic_layer="manuscript")
    playlist_items = [
        (p["piece_id"], p["current_playlist_version"])
        for p in pieces
        if p.get("form") == "playlist"
    ]
    tracks_by_piece = db.get_playlist_tracks_batch(playlist_items) if playlist_items else {}
    piece_map: dict[str, dict[str, Any]] = {}
    for p in pieces:
        p["tracks"] = tracks_by_piece.get(p["piece_id"], [])
        piece_map[p["piece_id"]] = p

    if order == "chronology":
        chron = db.build_chronology_view(pieces=pieces)
        out.append("*Chronological reading view — uncertain dates and intervals are preserved without guessing.*")
        out.append("")
        for entry in chron["timeline"]:
            if entry["type"] == "gap":
                out.append("---")
                out.append(f"*[{entry['note']}]*")
                out.append("---")
                out.append("")
                continue
            piece = piece_map.get(entry["piece_id"])
            if not piece:
                continue
            if not include_private and (piece["form"] == "note" or piece["delivery_status"] in {"private_only", "unsent_draft"}):
                continue
            out.extend(_format_piece_header_md(piece))
            _append_piece_body_md(out, piece)
        if chron["undated_or_relative"]:
            out.append("## Uncertain / Undated Pieces")
            out.append("")
            for entry in chron["undated_or_relative"]:
                piece = piece_map.get(entry["piece_id"])
                if not piece:
                    continue
                if not include_private and (piece["form"] == "note" or piece["delivery_status"] in {"private_only", "unsent_draft"}):
                    continue
                out.extend(_format_piece_header_md(piece))
                _append_piece_body_md(out, piece)
        return "\n".join(out)

    chapters = db.list_chapters(include_inactive=False)
    by_ch: dict[str, list[dict[str, Any]]] = {}
    for p in pieces:
        by_ch.setdefault(p["chapter_id"], []).append(p)

    for idx, ch in enumerate(chapters, 1):
        ch_title = ch["title"].strip() or f"Chapter {idx}"
        out.append(f"## {ch_title}")
        out.append("")
        for piece in by_ch.get(ch["chapter_id"], []):
            if not include_private and (piece["form"] == "note" or piece["delivery_status"] in {"private_only", "unsent_draft"}):
                continue
            out.extend(_format_piece_header_md(piece))
            _append_piece_body_md(out, piece)
    return "\n".join(out)


def _append_piece_body_md(out: list[str], piece: dict[str, Any]) -> None:
    if piece.get("form") == "playlist":
        ver = piece.get("current_playlist_version", 1)
        heard = piece.get("recipient_heard_version")
        note = f"Playlist version {ver}"
        if heard is not None:
            note += f" (recipient heard v{heard})"
        out.append(f"*{note}*")
        out.append("")
        for tr in piece.get("tracks") or []:
            tag = ""
            if tr["status"] == "missing_gap":
                tag = " [missing]"
            elif tr["status"] == "deliberate_repeat":
                tag = " [repeat]"
            artist = f" — {tr['artist']}" if tr.get("artist") else ""
            out.append(f"{tr['position']}. {tr['title']}{artist}{tag}")
            if tr.get("annotation"):
                out.append(f"   > {tr['annotation']}")
        out.append("")
    body = piece.get("body") or ""
    if body:
        # Preserve exact line breaks, intentional typos, and multilingual scripts verbatim.
        out.append(body)
        out.append("")
    if piece.get("historical_source_note"):
        out.append(f"*Source note: {piece['historical_source_note']}*")
        out.append("")


def export_lossless_json(db: CompanionDB) -> dict[str, Any]:
    """Export complete project state with stable IDs, revisions, playlist versions, privacy, and rules."""
    with db.read() as conn:
        chapters = [dict(r) for r in conn.execute("SELECT * FROM chapters ORDER BY reader_order ASC").fetchall()]
        pieces = [dict(r) for r in conn.execute("SELECT * FROM pieces ORDER BY chapter_id ASC, piece_order ASC").fetchall()]
        revisions = [dict(r) for r in conn.execute("SELECT * FROM piece_revisions ORDER BY piece_id ASC, revision_number ASC").fetchall()]
        tracks = [dict(r) for r in conn.execute("SELECT * FROM playlist_tracks ORDER BY piece_id ASC, playlist_version ASC, position ASC").fetchall()]
        evidence = [dict(r) for r in conn.execute("SELECT * FROM learning_evidence ORDER BY created_at ASC").fetchall()]
        rules = [dict(r) for r in conn.execute("SELECT * FROM preference_rules ORDER BY updated_at ASC").fetchall()]
        connections = [
            dict(r)
            for r in conn.execute("SELECT * FROM connections_log WHERE status!='dismissed' ORDER BY created_at ASC").fetchall()
        ]
        dismissed_pairs = [
            dict(r)
            for r in conn.execute("SELECT connection_id, source_piece_id, target_piece_id, status, updated_at FROM connections_log WHERE status='dismissed'").fetchall()
        ]
        replies = [dict(r) for r in conn.execute("SELECT * FROM reply_drafts ORDER BY created_at ASC").fetchall()]

    World(db)
    Letters(db)
    with db.read() as conn:
        world, letters = (
            {table: [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")] for table in tables}
            for tables in (WORLD_TABLES, LETTER_TABLES)
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": utc_now(),
        "project_name": db.project_name,
        "project_settings": db.get_settings(),
        "chapters": chapters,
        "pieces": pieces,
        "piece_revisions": revisions,
        "playlist_tracks": tracks,
        "learning_evidence": evidence,
        "preference_rules": rules,
        "connections_log": connections,
        "dismissed_pairs": dismissed_pairs,
        "reply_drafts": replies,
        "world": world,
        "letters": letters,
    }


def import_lossless_json(
    db: CompanionDB,
    payload: dict[str, Any],
    replace_existing: bool = False,
) -> dict[str, Any]:
    """Import a lossless JSON bundle atomically, preserving exact text, IDs, playlist duplicates, and metadata."""
    if not isinstance(payload, dict) or "chapters" not in payload or "pieces" not in payload:
        raise ValueError("Invalid bundle: expected JSON object containing 'chapters' and 'pieces'.")

    now = utc_now()
    World(db)
    Letters(db)
    with db.transaction() as conn:
        if replace_existing:
            for tbl in (
                "extracted_claims",
                "structural_facets",
                "embeddings",
                "connections_log",
                "learning_evidence",
                "preference_rules",
                "reply_drafts",
                "playlist_tracks",
                "piece_revisions",
                "pieces",
                "chapters",
                "undo_log",
                *WORLD_TABLES,
                *LETTER_TABLES,
            ):
                conn.execute(f"DELETE FROM {tbl}")

        settings = payload.get("project_settings") or {}
        for k, v in settings.items():
            conn.execute(
                """
                INSERT INTO project_settings(key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (k, json.dumps(v), now),
            )

        for ch in payload.get("chapters", []):
            conn.execute(
                """
                INSERT OR REPLACE INTO chapters(
                    chapter_id, title, reader_order, author_notes, is_active, created_at, updated_at, deleted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ch["chapter_id"],
                    ch.get("title", ""),
                    int(ch.get("reader_order", 0)),
                    ch.get("author_notes", ""),
                    int(ch.get("is_active", 1)),
                    ch.get("created_at") or now,
                    ch.get("updated_at") or now,
                    ch.get("deleted_at"),
                ),
            )

        for p in payload.get("pieces", []):
            # Support both full-export rows and streamlined demo bundles with inline tracks.
            cols = {
                "piece_id": p["piece_id"],
                "chapter_id": p["chapter_id"],
                "piece_order": int(p.get("piece_order", 0)),
                "form": p.get("form", "prose"),
                "title": p.get("title", ""),
                "body": "" if p.get("body") is None else p["body"],
                "displayed_sender": p.get("displayed_sender"),
                "sender_certainty": p.get("sender_certainty", "unknown"),
                "authorship_evidence": p.get("authorship_evidence"),
                "addressee": p.get("addressee"),
                "viewpoint": p.get("viewpoint"),
                "city": p.get("city"),
                "subject": p.get("subject"),
                "thread_id": p.get("thread_id"),
                "reply_to_piece_id": p.get("reply_to_piece_id"),
                "delivery_status": p.get("delivery_status", "unknown"),
                "disclosure_route": p.get("disclosure_route"),
                "event_time_label": p.get("event_time_label"),
                "event_sort_key": p.get("event_sort_key"),
                "written_time_label": p.get("written_time_label"),
                "written_sort_key": p.get("written_sort_key"),
                "received_time_label": p.get("received_time_label"),
                "received_sort_key": p.get("received_sort_key"),
                "chronology_uncertainty": p.get("chronology_uncertainty", "unknown"),
                "chronology_note": p.get("chronology_note"),
                "epistemic_layer": p.get("epistemic_layer", "manuscript"),
                "place_time_mode": p.get("place_time_mode", "unspecified"),
                "historical_source_note": p.get("historical_source_note"),
                "intentional_error_note": p.get("intentional_error_note"),
                "recipient_heard_version": p.get("recipient_heard_version"),
                "current_playlist_version": int(p.get("current_playlist_version") or 1),
                "current_revision_id": p.get("current_revision_id") or f"rev_imp_{p['piece_id']}",
                "is_active": int(p.get("is_active", 1)),
                "created_at": p.get("created_at") or now,
                "updated_at": p.get("updated_at") or now,
                "deleted_at": p.get("deleted_at"),
            }
            names = ", ".join(cols.keys())
            placeholders = ", ".join("?" for _ in cols)
            conn.execute(f"INSERT OR REPLACE INTO pieces({names}) VALUES ({placeholders})", list(cols.values()))

        revs = payload.get("piece_revisions")
        if revs:
            for r in revs:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO piece_revisions(
                        revision_id, piece_id, revision_number, body, metadata_json,
                        playlist_version, checkpoint_type, parent_revision_id,
                        diff_summary_json, is_machine_origin, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["revision_id"],
                        r["piece_id"],
                        int(r.get("revision_number", 1)),
                        "" if r.get("body") is None else r["body"],
                        r.get("metadata_json") if isinstance(r.get("metadata_json"), str) else json.dumps(r.get("metadata") or {}),
                        int(r.get("playlist_version", 1)),
                        r.get("checkpoint_type", "import"),
                        r.get("parent_revision_id"),
                        r.get("diff_summary_json") if isinstance(r.get("diff_summary_json"), str) else json.dumps(r.get("diff_summary") or {}),
                        int(r.get("is_machine_origin", 0)),
                        r.get("created_at") or now,
                    ),
                )
        else:
            # Create initial import revision for each streamlined piece.
            for p in payload.get("pieces", []):
                rid = p.get("current_revision_id") or f"rev_imp_{p['piece_id']}"
                meta = {f: p.get(f) for f in PIECE_METADATA_FIELDS if f in p}
                conn.execute(
                    """
                    INSERT OR REPLACE INTO piece_revisions(
                        revision_id, piece_id, revision_number, body, metadata_json,
                        playlist_version, checkpoint_type, parent_revision_id,
                        diff_summary_json, is_machine_origin, created_at
                    ) VALUES (?, ?, 1, ?, ?, ?, 'import', NULL, '{}', 0, ?)
                    """,
                    (
                        rid,
                        p["piece_id"],
                        "" if p.get("body") is None else p["body"],
                        json.dumps(meta),
                        int(p.get("current_playlist_version") or 1),
                        p.get("created_at") or now,
                    ),
                )

        tracks = payload.get("playlist_tracks")
        if tracks:
            for tr in tracks:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO playlist_tracks(
                        track_entry_id, piece_id, revision_id, playlist_version,
                        position, title, artist, annotation, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tr["track_entry_id"],
                        tr["piece_id"],
                        tr["revision_id"],
                        int(tr.get("playlist_version", 1)),
                        int(tr["position"]),
                        tr["title"],
                        tr.get("artist", "") or "",
                        tr.get("annotation", "") or "",
                        tr.get("status", "present"),
                    ),
                )
        else:
            # Support inline playlist_versions or tracks inside streamlined bundles.
            for p in payload.get("pieces", []):
                rid = p.get("current_revision_id") or f"rev_imp_{p['piece_id']}"
                if p.get("playlist_versions"):
                    for ver_obj in p["playlist_versions"]:
                        ver = int(ver_obj["playlist_version"])
                        for idx, tr in enumerate(ver_obj.get("tracks", []), 1):
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO playlist_tracks(
                                    track_entry_id, piece_id, revision_id, playlist_version,
                                    position, title, artist, annotation, status
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    tr.get("track_entry_id") or f"trk_{p['piece_id']}_v{ver}_{idx}",
                                    p["piece_id"],
                                    rid,
                                    ver,
                                    int(tr.get("position", idx)),
                                    tr["title"],
                                    tr.get("artist", "") or "",
                                    tr.get("annotation", "") or "",
                                    tr.get("status", "present"),
                                ),
                            )
                elif p.get("tracks"):
                    ver = int(p.get("current_playlist_version") or 1)
                    for idx, tr in enumerate(p["tracks"], 1):
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO playlist_tracks(
                                track_entry_id, piece_id, revision_id, playlist_version,
                                position, title, artist, annotation, status
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                tr.get("track_entry_id") or f"trk_{p['piece_id']}_v{ver}_{idx}",
                                p["piece_id"],
                                rid,
                                ver,
                                int(tr.get("position", idx)),
                                tr["title"],
                                tr.get("artist", "") or "",
                                tr.get("annotation", "") or "",
                                tr.get("status", "present"),
                            ),
                        )

        for part, table in [("world", t) for t in WORLD_TABLES] + [("letters", t) for t in LETTER_TABLES]:
            columns = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
            for row in (payload.get(part) or {}).get(table, []):
                kept = [c for c in columns if c in row]
                conn.execute(
                    f"INSERT OR REPLACE INTO {table}({', '.join(kept)}) VALUES ({', '.join('?' * len(kept))})",
                    [row[c] for c in kept],
                )

        for ev in payload.get("learning_evidence", []):
            conn.execute(
                """
                INSERT OR REPLACE INTO learning_evidence(
                    evidence_id, piece_id, from_revision_id, to_revision_id,
                    feature_key, scope_correspondent, scope_form,
                    signal_value, weight, evidence_kind, before_excerpt,
                    after_excerpt, is_weak, is_machine_origin, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev["evidence_id"],
                    ev["piece_id"],
                    ev.get("from_revision_id"),
                    ev.get("to_revision_id"),
                    ev["feature_key"],
                    ev["scope_correspondent"],
                    ev["scope_form"],
                    float(ev.get("signal_value", 0.0)),
                    float(ev.get("weight", 0.0)),
                    ev.get("evidence_kind", "imported"),
                    ev.get("before_excerpt", ""),
                    ev.get("after_excerpt", ""),
                    int(ev.get("is_weak", 0)),
                    int(ev.get("is_machine_origin", 0)),
                    int(ev.get("active", 1)),
                    ev.get("created_at") or now,
                ),
            )

        for rule in payload.get("preference_rules", []):
            conn.execute(
                """
                INSERT OR REPLACE INTO preference_rules(
                    rule_id, feature_key, scope_correspondent, scope_form,
                    direction, confidence, status, description,
                    supporting_examples_json, counterexamples_json,
                    earlier_voice_snapshot_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule["rule_id"],
                    rule["feature_key"],
                    rule["scope_correspondent"],
                    rule["scope_form"],
                    float(rule.get("direction", 1.0)),
                    float(rule.get("confidence", 0.0)),
                    rule.get("status", "tentative"),
                    rule.get("description", ""),
                    rule.get("supporting_examples_json") or "[]",
                    rule.get("counterexamples_json") or "[]",
                    rule.get("earlier_voice_snapshot_json") or "[]",
                    rule.get("created_at") or now,
                    rule.get("updated_at") or now,
                ),
            )

        for c in payload.get("connections_log", []):
            conn.execute(
                """
                INSERT OR REPLACE INTO connections_log(
                    connection_id, source_piece_id, source_revision_id,
                    target_piece_id, target_revision_id, retrieval_method,
                    pattern_type, status, citations_json, interpretation,
                    proposal, proposed_edit_json, score_breakdown_json,
                    engine_mode, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    c["connection_id"],
                    c["source_piece_id"],
                    c["source_revision_id"],
                    c["target_piece_id"],
                    c["target_revision_id"],
                    c.get("retrieval_method", "structural_narrative"),
                    c.get("pattern_type", "ritual_or_habit_echo"),
                    c.get("status", "offered"),
                    c.get("citations_json") or "[]",
                    c.get("interpretation", ""),
                    c.get("proposal", ""),
                    c.get("proposed_edit_json"),
                    c.get("score_breakdown_json") or "{}",
                    c.get("engine_mode", "fallback_deterministic"),
                    c.get("created_at") or now,
                    c.get("updated_at") or now,
                ),
            )

        for d in payload.get("dismissed_pairs", []):
            conn.execute(
                """
                INSERT OR IGNORE INTO connections_log(
                    connection_id, source_piece_id, source_revision_id,
                    target_piece_id, target_revision_id, retrieval_method,
                    pattern_type, status, citations_json, interpretation,
                    proposal, proposed_edit_json, score_breakdown_json,
                    engine_mode, created_at, updated_at
                ) VALUES (?, ?, '', ?, '', 'structural_narrative', 'dismissed', 'dismissed', '[]', '', '', NULL, '{}', 'fallback_deterministic', ?, ?)
                """,
                (d["connection_id"], d["source_piece_id"], d["target_piece_id"], d.get("updated_at") or now, d.get("updated_at") or now),
            )

        for rpl in payload.get("reply_drafts", []):
            conn.execute(
                """
                INSERT OR REPLACE INTO reply_drafts(
                    draft_id, target_piece_id, perspective, draft_body,
                    engine_mode, model_id, fallback_reason, epistemic_audit_json,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rpl["draft_id"],
                    rpl["target_piece_id"],
                    rpl["perspective"],
                    rpl["draft_body"],
                    rpl.get("engine_mode", "fallback_deterministic"),
                    rpl.get("model_id"),
                    rpl.get("fallback_reason"),
                    rpl.get("epistemic_audit_json") or "{}",
                    rpl.get("status", "staged"),
                    rpl.get("created_at") or now,
                ),
            )

    return {
        "imported_chapters": len(payload.get("chapters", [])),
        "imported_pieces": len(payload.get("pieces", [])),
        "project_name": db.project_name,
    }
