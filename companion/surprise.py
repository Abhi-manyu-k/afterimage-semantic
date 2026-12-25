"""Dual-path cross-chapter discovery ('Surprise me') with code-verified citations and blind evaluation."""

from __future__ import annotations

import json
import random
import re
from typing import Any

from .config import MAX_ACTIVE_CANDIDATES
from .db import CompanionDB, new_id, utc_now
from .embeddings import EmbeddingManager, _cosine_dense_pre, _cosine_sparse_pre
from .learning import score_candidate_with_preferences
from .llm import LocalLLMClient
from .multilingual import split_sentences_with_spans
from .pages import name_of
from .recompute import RecomputeEngine

_ABSTENTION_THRESHOLD_STRUCTURAL = 0.42
_ABSTENTION_THRESHOLD_BASELINE = 0.12
_ABSTENTION_EVIDENCE_MIN = 0.30

_PATTERN_LABELS = {
    "ritual_or_habit_echo": "Changed ritual or repeated gesture across chapters",
    "delayed_question_answer": "Question answered across a long gap",
    "imagined_vs_lived_asymmetry": "Imagined life vs lived reality",
    "public_vs_private_contradiction": "Public message vs private note",
    "omission_or_playlist_echo": "Omission, silence, or playlist revision echo",
    "place_change_contrast": "Remembered place vs changed present",
    "revision_echo": "Cut or revised line echoing elsewhere",
    "similarity_baseline": "Lexical/embedding similarity match",
}


def verify_citation(db: CompanionDB, citation: dict[str, Any]) -> tuple[bool, str]:
    """Verify every citation against the exact active piece revision or versioned track entry."""
    pid = citation.get("piece_id")
    rid = citation.get("revision_id")
    if not pid or not rid:
        return False, "Missing piece_id or revision_id."
    piece = db.get_piece(pid, include_tracks=True)
    if piece is None:
        return False, f"Piece {pid} does not exist."
    if not piece.get("is_active"):
        return False, f"Piece {pid} is deleted/inactive."
    if piece.get("epistemic_layer") != "manuscript":
        return False, f"Piece {pid} is outside active manuscript layer ({piece.get('epistemic_layer')})."
    if piece.get("current_revision_id") != rid:
        return False, f"Stale revision_id {rid} (current is {piece.get('current_revision_id')})."

    track_id = citation.get("track_entry_id")
    if track_id:
        with db.read() as conn:
            tr = conn.execute(
                "SELECT * FROM playlist_tracks WHERE track_entry_id=? AND piece_id=?",
                (track_id, pid),
            ).fetchone()
        if tr is None:
            return False, f"Track entry {track_id} not found for piece {pid}."
        if tr["revision_id"] != rid:
            return False, f"Track entry {track_id} belongs to stale revision {tr['revision_id']}."
        if tr["title"] not in (citation.get("excerpt") or ""):
            return False, "Track title does not match citation excerpt."
        return True, "ok"

    start = citation.get("char_start")
    end = citation.get("char_end")
    excerpt = citation.get("excerpt")
    if start is None or end is None or excerpt is None:
        return False, "Missing character span or excerpt."
    body = piece.get("body") or ""
    if not (0 <= int(start) < int(end) <= len(body)):
        return False, "Citation character span out of bounds."
    if body[int(start) : int(end)] != excerpt:
        return False, "Citation excerpt does not match exact source revision text."
    return True, "ok"


def _make_text_citation(piece: dict[str, Any], excerpt: str, start: int, end: int) -> dict[str, Any]:
    return {
        "piece_id": piece["piece_id"],
        "revision_id": piece["current_revision_id"],
        "chapter_title": piece.get("chapter_title") or "",
        "piece_title": name_of(piece),
        "form": piece["form"],
        "excerpt": excerpt,
        "char_start": start,
        "char_end": end,
        "track_entry_id": None,
    }


def _make_track_citation(piece: dict[str, Any], tr: dict[str, Any]) -> dict[str, Any]:
    suffix = ""
    if tr.get("status") == "missing_gap":
        suffix = " [missing]"
    elif tr.get("status") == "deliberate_repeat":
        suffix = " [repeat]"
    ann = f" — {tr['annotation']}" if tr.get("annotation") else ""
    excerpt = f"Track {tr['position']}: {tr['title']}" + (f" ({tr['artist']})" if tr.get("artist") else "") + suffix + ann
    return {
        "piece_id": piece["piece_id"],
        "revision_id": piece["current_revision_id"],
        "chapter_title": piece.get("chapter_title") or "",
        "piece_title": name_of(piece),
        "form": "playlist",
        "excerpt": excerpt,
        "char_start": None,
        "char_end": None,
        "track_entry_id": tr["track_entry_id"],
    }


def _lightweight_structural_affinity(
    src: dict[str, Any],
    tgt: dict[str, Any],
    src_facets: dict[str, Any],
    tgt_facets: dict[str, Any],
    src_idx: int,
    tgt_idx: int,
) -> float:
    """Cheap facet-level affinity score for Stratum 2 hybrid candidate shortlisting."""
    src_actions = set(src_facets.get("actions", []))
    tgt_actions = set(tgt_facets.get("actions", []))
    non_trivial = (src_actions & tgt_actions) - {"leaving_or_returning", "withholding_or_omission"}
    score = 0.55 * len(non_trivial)

    src_rev = set(src_facets.get("reversals", []))
    tgt_rev = set(tgt_facets.get("reversals", []))
    src_om = set(src_facets.get("omissions", []))
    tgt_om = set(tgt_facets.get("omissions", []))
    src_roles = src_facets.get("roles", {})
    tgt_roles = tgt_facets.get("roles", {})

    src_auth = (src_roles.get("viewpoint") or src_roles.get("sender") or "").strip().lower()
    tgt_auth = (tgt_roles.get("viewpoint") or tgt_roles.get("sender") or "").strip().lower()
    same_auth = bool(src_auth and tgt_auth and src_auth == tgt_auth)

    if not same_auth and (
        ("imagined_other_claim" in src_rev and (tgt_facets.get("place_time_mode") == "present_lived" or bool(tgt_actions & {"financial_or_practical_burden", "place_transformation"})))
        or ("imagined_other_claim" in tgt_rev and (src_facets.get("place_time_mode") == "present_lived" or bool(src_actions & {"financial_or_practical_burden", "place_transformation"})))
    ):
        score += 1.25

    src_city_n = (src.get("city") or "").strip().lower()
    tgt_city_n = (tgt.get("city") or "").strip().lower()
    same_or_open_city = (not src_city_n or not tgt_city_n or src_city_n == tgt_city_n)

    if (src_facets.get("place_time_mode") == "remembered_past" and tgt_facets.get("place_time_mode") == "present_lived") or (
        tgt_facets.get("place_time_mode") == "remembered_past" and src_facets.get("place_time_mode") == "present_lived"
    ):
        if same_or_open_city:
            if "place_transformation" in (src_actions | tgt_actions):
                score += 1.15
            else:
                score += 0.6

    if ("has_question" in src_om and bool(tgt_actions & {"keeping_or_carrying", "withholding_or_omission", "time_or_clock_check", "physical_latch_or_gesture", "replaying_or_repeating"})) or (
        "has_question" in tgt_om and bool(src_actions & {"keeping_or_carrying", "withholding_or_omission", "time_or_clock_check", "physical_latch_or_gesture", "replaying_or_repeating"})
    ):
        score += 0.9

    gap_aligned = (
        bool({"missing_song_gap", "version_asymmetry"} & src_rev) and bool(tgt_actions & {"withholding_or_omission", "editing_or_cutting"})
    ) or (
        bool({"missing_song_gap", "version_asymmetry"} & tgt_rev) and bool(src_actions & {"withholding_or_omission", "editing_or_cutting"})
    )
    rep_aligned = (
        "deliberate_track_repeat" in src_rev and bool(tgt_actions & {"replaying_or_repeating", "waiting_or_delay", "time_or_clock_check"})
    ) or (
        "deliberate_track_repeat" in tgt_rev and bool(src_actions & {"replaying_or_repeating", "waiting_or_delay", "time_or_clock_check"})
    )
    if gap_aligned or rep_aligned:
        score += 1.0

    if same_auth and (
        (src_roles.get("delivery_status") == "unsent_draft" and tgt_roles.get("delivery_status") in {"delivered", "delayed"})
        or (tgt_roles.get("delivery_status") == "unsent_draft" and src_roles.get("delivery_status") in {"delivered", "delayed"})
    ):
        score += 1.35

    if ("human_lines_cut" in src_om or "human_lines_cut" in tgt_om) and non_trivial:
        score += 0.5

    if src_idx != tgt_idx and src.get("form") != tgt.get("form"):
        score += 0.15
    return score


def _get_bounded_candidates_with_cache(
    db: CompanionDB,
    source_piece_id: str,
    limit: int = MAX_ACTIVE_CANDIDATES,
    exclude_ids: set[str] | None = None,
    embeddings: EmbeddingManager | None = None,
    recompute: RecomputeEngine | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, int], dict[str, tuple[float, str]], dict[str, dict[str, Any]]]:
    """Return (source, bounded_candidates, reader_index, precomputed_sims, precomputed_facets)."""
    all_active = db.list_pieces(include_inactive=False, epistemic_layer="manuscript")
    playlist_items = [
        (p["piece_id"], p["current_playlist_version"])
        for p in all_active
        if p["form"] == "playlist"
    ]
    tracks_by_piece = db.get_playlist_tracks_batch(playlist_items) if playlist_items else {}
    reader_index: dict[str, int] = {}
    for idx, p in enumerate(all_active):
        p["tracks"] = tracks_by_piece.get(p["piece_id"], []) if p["form"] == "playlist" else []
        reader_index[p["piece_id"]] = idx

    source = next((p for p in all_active if p["piece_id"] == source_piece_id), None)
    if source is None:
        raise KeyError(f"Active manuscript piece {source_piece_id} not found.")

    excluded = set(exclude_ids or set()) | {source_piece_id}
    candidates = [p for p in all_active if p["piece_id"] not in excluded]
    src_idx = reader_index[source_piece_id]

    if len(candidates) <= limit:
        return source, candidates, reader_index, {}, {}

    if embeddings is None or recompute is None:
        # Backwards-compatible fallback when callers omit engines.
        candidates.sort(key=lambda p: (-abs(reader_index[p["piece_id"]] - src_idx), p["piece_id"]))
        return source, candidates[:limit], reader_index, {}, {}

    # Preload vectors and facets in bulk once for all three strata and downstream scoring.
    provider = embeddings.active_provider()
    vecs = embeddings.get_vectors_batch([source, *candidates], provider)
    src_entry = vecs.get(source_piece_id)
    pre_sims: dict[str, tuple[float, str]] = {}
    if src_entry is not None and isinstance(src_entry[0], list):
        for p in candidates:
            pe = vecs.get(p["piece_id"])
            if pe is not None and isinstance(pe[0], list):
                pre_sims[p["piece_id"]] = (_cosine_dense_pre(src_entry[0], src_entry[1], pe[0], pe[1]), provider)
            else:
                pre_sims[p["piece_id"]] = embeddings.similarity(source, p)
    elif src_entry is not None:
        for p in candidates:
            pe = vecs.get(p["piece_id"])
            if pe is not None:
                pre_sims[p["piece_id"]] = (_cosine_sparse_pre(src_entry[0], src_entry[1], pe[0], pe[1]), "lexical_tfidf")
            else:
                pre_sims[p["piece_id"]] = (0.0, "lexical_tfidf")
    else:
        for p in candidates:
            pre_sims[p["piece_id"]] = (0.0, provider)

    pre_facets = recompute.get_facets_batch([source_piece_id, *(p["piece_id"] for p in candidates)])
    src_facets = pre_facets.get(source_piece_id, {})

    # Deterministic 3-strata hybrid shortlist shared by both baseline and structural methods.
    k_sem = limit // 3
    k_struct = limit // 3

    selected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # Stratum 1: semantic/embedding top-K (decoys stay eligible here so decoy resistance is tested honestly).
    sem_ranked = [(pre_sims[p["piece_id"]][0], p["piece_id"], p) for p in candidates]
    sem_ranked.sort(key=lambda x: (-x[0], x[1]))
    for _, pid, p in sem_ranked[:k_sem]:
        if pid not in seen_ids:
            selected.append(p)
            seen_ids.add(pid)

    # Stratum 2: structural overlap top-K (skip impersonal inventory/notice lists).
    struct_ranked = []
    for p in candidates:
        pid = p["piece_id"]
        if pid in seen_ids:
            continue
        tf = pre_facets.get(pid, {})
        if tf.get("is_inventory_or_notice"):
            continue
        aff = _lightweight_structural_affinity(source, p, src_facets, tf, src_idx, reader_index[pid])
        if aff > 0:
            struct_ranked.append((aff, -abs(reader_index[pid] - src_idx), pid, p))
    struct_ranked.sort(key=lambda x: (-x[0], x[1], x[2]))
    for _, _, pid, p in struct_ranked[:k_struct]:
        if len(selected) >= limit:
            break
        selected.append(p)
        seen_ids.add(pid)

    # Stratum 3: distant / cross-form / cross-city diversity fill.
    src_city = (source.get("city") or "").strip().lower()
    div_ranked = []
    for p in candidates:
        pid = p["piece_id"]
        if pid in seen_ids:
            continue
        ch_dist = abs(int(source.get("chapter_reader_order", 0)) - int(p.get("chapter_reader_order", 0)))
        seq_dist = abs(reader_index[pid] - src_idx)
        form_bonus = 1 if p["form"] != source["form"] else 0
        p_city = (p.get("city") or "").strip().lower()
        city_bonus = 1 if (src_city and p_city and src_city != p_city) else 0
        tf = pre_facets.get(pid, {})
        inv_pen = -10 if tf.get("is_inventory_or_notice") else 0
        div_score = inv_pen + ch_dist + 0.25 * seq_dist + 1.5 * form_bonus + 1.2 * city_bonus
        div_ranked.append((div_score, pid, p))
    div_ranked.sort(key=lambda x: (-x[0], x[1]))
    for _, pid, p in div_ranked:
        if len(selected) >= limit:
            break
        selected.append(p)
        seen_ids.add(pid)

    return source, selected, reader_index, pre_sims, pre_facets


def get_bounded_candidates(
    db: CompanionDB,
    source_piece_id: str,
    limit: int = MAX_ACTIVE_CANDIDATES,
    exclude_ids: set[str] | None = None,
    embeddings: EmbeddingManager | None = None,
    recompute: RecomputeEngine | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, int]]:
    """Return (source_piece, bounded_candidates, reader_index_map) for matched-budget comparison."""
    source, selected, reader_index, _, _ = _get_bounded_candidates_with_cache(
        db, source_piece_id, limit=limit, exclude_ids=exclude_ids, embeddings=embeddings, recompute=recompute
    )
    return source, selected, reader_index


def _dismissed_and_offered_pairs(db: CompanionDB, source_piece_id: str) -> tuple[set[str], dict[str, int]]:
    dismissed: set[str] = set()
    offered_counts: dict[str, int] = {}
    with db.read() as conn:
        rows = conn.execute(
            "SELECT target_piece_id, status FROM connections_log WHERE source_piece_id=?",
            (source_piece_id,),
        ).fetchall()
    for r in rows:
        tid = r["target_piece_id"]
        if r["status"] == "dismissed":
            dismissed.add(tid)
        elif r["status"] in {"offered", "pinned", "tried", "accepted"}:
            offered_counts[tid] = offered_counts.get(tid, 0) + 1
    return dismissed, offered_counts


def _best_anchor_citation(
    piece: dict[str, Any],
    preferred_claim_types: tuple[str, ...],
    recompute: RecomputeEngine,
    embeddings: EmbeddingManager,
    query_text: str = "",
) -> dict[str, Any]:
    """Select an exact verbatim sentence or versioned track entry matching the structural pattern."""
    claims = recompute.get_claims(piece["piece_id"])
    tracks = piece.get("tracks") or []
    # Prefer claim matching requested structural role.
    for ctype in preferred_claim_types:
        matching = [c for c in claims if c["claim_type"] == ctype]
        if matching:
            chosen = matching[0]
            if chosen.get("track_entry_id"):
                tr = next((t for t in tracks if t["track_entry_id"] == chosen["track_entry_id"]), None)
                if tr:
                    return _make_track_citation(piece, tr)
            if chosen.get("char_start") is not None and chosen.get("char_end") is not None:
                return _make_text_citation(piece, chosen["excerpt"], int(chosen["char_start"]), int(chosen["char_end"]))

    # Playlist fallback: prefer missing gap or repeat track, else first track.
    if tracks:
        special = next((t for t in tracks if t.get("status") in {"missing_gap", "deliberate_repeat"}), tracks[0])
        return _make_track_citation(piece, special)

    # Text fallback: choose highest lexical overlap with query_text if given, else longest informative sentence.
    body = piece.get("body") or ""
    spans = split_sentences_with_spans(body)
    if spans:
        if query_text:
            idf = embeddings._build_idf()
            q_vec, q_norm = embeddings.compute_lexical_vector_with_norm(query_text, idf)

            def _sim(span: tuple[str, int, int]) -> float:
                s_vec, s_norm = embeddings.compute_lexical_vector_with_norm(span[0], idf)
                return _cosine_sparse_pre(s_vec, s_norm, q_vec, q_norm)

            best = max(spans, key=_sim)
        else:
            best = max(spans, key=lambda s: len(s[0]))
        return _make_text_citation(piece, best[0], best[1], best[2])
    return _make_text_citation(piece, body, 0, len(body))


def _private_safety_note(src: dict[str, Any], tgt: dict[str, Any]) -> tuple[bool, str]:
    src_priv = src["form"] == "note" or src.get("delivery_status") in {"private_only", "unsent_draft"}
    tgt_priv = tgt["form"] == "note" or tgt.get("delivery_status") in {"private_only", "unsent_draft"}
    src_auth = (src.get("viewpoint") or src.get("displayed_sender") or "").strip().lower()
    tgt_auth = (tgt.get("viewpoint") or tgt.get("displayed_sender") or "").strip().lower()
    if (src_priv or tgt_priv) and (not src_auth or not tgt_auth or src_auth != tgt_auth):
        return (
            True,
            " Reader-level structural echo only — neither character has access to the other's private note.",
        )
    return False, ""


def _build_proposal_and_tags(
    pattern: str,
    src: dict[str, Any],
    tgt: dict[str, Any],
    src_facets: dict[str, Any],
    tgt_facets: dict[str, Any],
    src_cite: dict[str, Any],
    tgt_cite: dict[str, Any],
) -> tuple[str, str, set[str], dict[str, str] | None]:
    has_priv_boundary, priv_note = _private_safety_note(src, tgt)
    src_title = src.get("title") or src["form"]
    tgt_title = tgt.get("title") or tgt["form"]
    style_tags: set[str] = {"open_unexplained"}
    proposed_edit: dict[str, str] | None = None

    # Check if source has an explanatory line we can offer to cut cleanly.
    src_body = src.get("body") or ""
    expl_span = None
    for s, a, b in split_sentences_with_spans(src_body):
        if re.search(r"\b(because|the reason|which meant|i only meant|to explain|so you know)\b", s, re.IGNORECASE):
            expl_span = (s, a, b)
            break

    if pattern == "public_vs_private_contradiction":
        interp = (
            f"'{src_title}' ({src['form']}) and '{tgt_title}' ({tgt['form']}) belong to the same voice "
            "but hold back opposite things — what is stated outwardly diverges from the private draft."
            + priv_note
        )
        if expl_span:
            proposal = (
                f"Consider cutting the explanatory line \"{expl_span[0][:100]}\" from '{src_title}' "
                "so the restraint speaks against the private entry on its own."
            )
            style_tags.add("restrained_cut")
            proposed_edit = {
                "before_excerpt": expl_span[0],
                "proposed_excerpt": "",
                "rationale": "Removing the explanation sharpens the contrast with the private note.",
            }
        else:
            proposal = (
                f"Try adding one concrete, unexplained detail from '{tgt_title}' as a quiet slip "
                f"inside '{src_title}' without justifying it."
            )
            style_tags.add("concrete_detail")
    elif pattern == "delayed_question_answer":
        interp = (
            f"A question opened in one piece sits across chapters from an action, time, or admission in the other "
            f"('{src_title}' ↔ '{tgt_title}')."
            + priv_note
        )
        proposal = (
            "Leave the answer indirect: trim any sentence that spells out the link, or drop a single timed "
            "physical detail so the reader connects the question late."
        )
        style_tags.update({"restrained_cut", "concrete_detail"})
        if expl_span:
            proposed_edit = {
                "before_excerpt": expl_span[0],
                "proposed_excerpt": "",
                "rationale": "Letting the distant question answer itself without explanation keeps the echo alive.",
            }
    elif pattern == "imagined_vs_lived_asymmetry":
        interp = (
            f"One piece projects how the other's life must feel, while '{tgt_title}'/'{src_title}' shows a "
            "blunter lived detail or mood that quietly contradicts that assumption."
            + priv_note
        )
        proposal = (
            "Resist correcting the misunderstanding aloud. Keep the mistaken assumption intact and sharpen "
            "one ordinary practical detail in the opposite piece."
        )
        style_tags.update({"concrete_detail", "open_unexplained"})
    elif pattern == "omission_or_playlist_echo":
        interp = (
            f"A gap, repeat, or revision in '{src_title}' ↔ '{tgt_title}' echoes an unspoken absence in the other form."
            + priv_note
        )
        proposal = (
            "Leave the duplicate or missing entry unexplained — consider removing one reassuring line in prose "
            "so the silence does the work."
        )
        style_tags.update({"restrained_cut", "open_unexplained"})
        if expl_span:
            proposed_edit = {
                "before_excerpt": expl_span[0],
                "proposed_excerpt": "",
                "rationale": "Cutting reassurance preserves the weight of the omission/repeat.",
            }
    elif pattern == "place_change_contrast":
        interp = (
            f"'{src_title}' recalls an earlier place while '{tgt_title}' registers how the lived present "
            "has shifted — the contrast carries the time gap without naming it."
            + priv_note
        )
        if expl_span:
            proposal = (
                f"Trim \"{expl_span[0][:100]}\" so the changed street or room speaks against the memory on its own."
            )
            style_tags.update({"restrained_cut", "concrete_detail", "open_unexplained"})
            proposed_edit = {
                "before_excerpt": expl_span[0],
                "proposed_excerpt": "",
                "rationale": "Letting concrete present-day details stand against memory avoids explaining nostalgia.",
            }
        else:
            proposal = (
                "Keep the contrast concrete — leave one altered physical detail in the present piece unremarked "
                "beside the earlier memory rather than explaining what changed."
            )
            style_tags.update({"concrete_detail", "open_unexplained"})
    elif pattern == "revision_echo":
        interp = (
            f"Something trimmed or revised in '{src_title}' resonates structurally with '{tgt_title}'."
            + priv_note
        )
        proposal = (
            "Keep the cut out of the surface text, or echo the removed cadence as a brief fragment in the distant piece."
        )
        style_tags.add("restrained_cut")
    else:  # ritual_or_habit_echo
        shared = sorted(set(src_facets.get("actions", [])) & set(tgt_facets.get("actions", [])))
        shared_lbl = ", ".join(s.replace("_", " ") for s in shared[:3]) or "a recurring physical habit"
        interp = (
            f"Both '{src_title}' ({src.get('city') or 'unspecified place'}) and '{tgt_title}' "
            f"({tgt.get('city') or 'unspecified place'}) return to {shared_lbl}, "
            "giving distant moments a quiet structural rhyme."
            + priv_note
        )
        if expl_span:
            proposal = (
                f"Trim \"{expl_span[0][:100]}\" so the repeated habit stands unexplained between the two chapters."
            )
            style_tags.add("restrained_cut")
            proposed_edit = {
                "before_excerpt": expl_span[0],
                "proposed_excerpt": "",
                "rationale": "Unexplained habits travel better across distant chapters than spelled-out parallels.",
            }
        else:
            proposal = (
                f"Echo the same small gesture or measure from '{tgt_title}' once in '{src_title}' — "
                "one unremarked line, without naming the earlier piece."
            )
            style_tags.add("concrete_detail")

    # Encourage mixed-script echo tag if both pieces carry multiple scripts.
    if len(set(src_facets.get("scripts", [])) | set(tgt_facets.get("scripts", []))) >= 2:
        style_tags.add("multilingual_echo")
    return interp, proposal, style_tags, proposed_edit


def _score_structural_pair(
    src: dict[str, Any],
    tgt: dict[str, Any],
    src_facets: dict[str, Any],
    tgt_facets: dict[str, Any],
    src_idx: int,
    tgt_idx: int,
    embeddings: EmbeddingManager,
    offered_count: int,
    db: CompanionDB,
    force_personalization_disabled: bool = False,
    precomputed_sim: tuple[float, str] | None = None,
) -> dict[str, Any]:
    src_actions = set(src_facets.get("actions", []))
    tgt_actions = set(tgt_facets.get("actions", []))
    shared_actions = sorted(src_actions & tgt_actions)

    src_roles = src_facets.get("roles", {})
    tgt_roles = tgt_facets.get("roles", {})
    src_author = (src_roles.get("viewpoint") or src_roles.get("sender") or "").strip().lower()
    tgt_author = (tgt_roles.get("viewpoint") or tgt_roles.get("sender") or "").strip().lower()
    same_author = bool(src_author and tgt_author and src_author == tgt_author)
    diff_author = bool(src_author and tgt_author and src_author != tgt_author)
    one_private = bool(src_roles.get("is_private")) != bool(tgt_roles.get("is_private"))

    src_rev = set(src_facets.get("reversals", []))
    tgt_rev = set(tgt_facets.get("reversals", []))
    src_om = set(src_facets.get("omissions", []))
    tgt_om = set(tgt_facets.get("omissions", []))

    non_trivial_actions = [a for a in shared_actions if a not in {"leaving_or_returning", "withholding_or_omission"}]

    emb_sim, emb_provider = precomputed_sim if precomputed_sim is not None else embeddings.similarity(src, tgt)
    src_is_inv = bool(src_facets.get("is_inventory_or_notice"))
    tgt_is_inv = bool(tgt_facets.get("is_inventory_or_notice"))

    src_mode = src_facets.get("place_time_mode")
    tgt_mode = tgt_facets.get("place_time_mode")
    src_addressee = (src_roles.get("addressee") or "").strip().lower()
    tgt_addressee = (tgt_roles.get("addressee") or "").strip().lower()

    # Compute surface noun overlap up front so pattern grounding can reference it.
    src_nouns = set(src_facets.get("content_nouns", []))
    tgt_nouns = set(tgt_facets.get("content_nouns", []))
    shared_nouns = src_nouns & tgt_nouns
    noun_jaccard = len(shared_nouns) / max(len(src_nouns | tgt_nouns), 1)

    # Detect pattern family and intrinsic structural strength.
    patterns: list[tuple[str, float, tuple[str, ...], tuple[str, ...]]] = []
    imagined_lived_signals = 0
    unsent_vs_sent = False
    cut_line_tension = False
    place_change_strong = False
    playlist_aligned = False
    delayed_grounded = False

    if not (src_is_inv or tgt_is_inv):
        src_deliv = src_roles.get("delivery_status")
        tgt_deliv = tgt_roles.get("delivery_status")
        src_city_n = (src.get("city") or "").strip().lower()
        tgt_city_n = (tgt.get("city") or "").strip().lower()
        same_city = bool(src_city_n and tgt_city_n and src_city_n == tgt_city_n)

        unsent_vs_sent = (
            (src_deliv == "unsent_draft" and tgt_deliv in {"delivered", "delayed"} and tgt["form"] in {"email", "letter"})
            or (tgt_deliv == "unsent_draft" and src_deliv in {"delivered", "delayed"} and src["form"] in {"email", "letter"})
        )
        outward_inward_tension = bool(non_trivial_actions) and (
            ((src_facets.get("has_explanatory_lines") or "imagined_other_claim" in src_rev) and (tgt_facets.get("consequences") or "financial_or_practical_burden" in tgt_actions or "withholding_or_omission" in tgt_actions))
            or ((tgt_facets.get("has_explanatory_lines") or "imagined_other_claim" in tgt_rev) and (src_facets.get("consequences") or "financial_or_practical_burden" in src_actions or "withholding_or_omission" in src_actions))
        )
        cut_line_tension = ("human_lines_cut" in src_om or "human_lines_cut" in tgt_om) and bool(non_trivial_actions)

        if same_author and one_private and (unsent_vs_sent or cut_line_tension or outward_inward_tension):
            if unsent_vs_sent:
                p_strength = 0.92 if (same_city or emb_sim >= 0.03 or src["form"] == tgt["form"]) else 0.86
            elif cut_line_tension:
                p_strength = 0.84
            else:
                p_strength = 0.80
            patterns.append(
                ("public_vs_private_contradiction", p_strength, ("silence_or_omission", "consequence", "ritual_or_habit"), ("silence_or_omission", "consequence", "ritual_or_habit"))
            )

        if not same_author and (
            ("imagined_other_claim" in src_rev and (tgt_mode == "present_lived" or "financial_or_practical_burden" in tgt_actions or "place_transformation" in tgt_actions))
            or ("imagined_other_claim" in tgt_rev and (src_mode == "present_lived" or "financial_or_practical_burden" in src_actions or "place_transformation" in src_actions))
        ):
            opp_mode = tgt_mode if "imagined_other_claim" in src_rev else src_mode
            opp_actions = tgt_actions if "imagined_other_claim" in src_rev else src_actions
            imagined_lived_signals = (
                int(opp_mode == "present_lived")
                + int("financial_or_practical_burden" in opp_actions)
                + int("place_transformation" in opp_actions)
            )
            addressee_aligned = bool((src_addressee and src_addressee == tgt_author) or (tgt_addressee and tgt_addressee == src_author))
            strength = min(0.98, 0.68 + 0.10 * imagined_lived_signals + (0.04 if addressee_aligned else 0.0))
            patterns.append(
                ("imagined_vs_lived_asymmetry", strength, ("assumption_about_other", "memory_or_change"), ("assumption_about_other", "consequence", "memory_or_change"))
            )

        past_present_pair = (src_mode == "remembered_past" and tgt_mode == "present_lived") or (
            tgt_mode == "remembered_past" and src_mode == "present_lived"
        )
        if past_present_pair and (same_city or not (src_city_n and tgt_city_n)) and (
            "place_transformation" in (src_actions | tgt_actions)
            or ("past_present_shift" in src_rev and "past_present_shift" in tgt_rev)
        ):
            place_change_strong = same_city and ("place_transformation" in (src_actions | tgt_actions))
            patterns.append(
                ("place_change_contrast", 0.92 if place_change_strong else 0.84, ("memory_or_change", "ritual_or_habit"), ("memory_or_change", "consequence"))
            )

        ans_buckets = {"keeping_or_carrying", "withholding_or_omission", "time_or_clock_check", "physical_latch_or_gesture", "replaying_or_repeating"}
        if (("has_question" in src_om and bool(tgt_actions & ans_buckets)) or (
            "has_question" in tgt_om and bool(src_actions & ans_buckets)
        )) and abs(src_idx - tgt_idx) >= 1:
            ans_piece = tgt if "has_question" in src_om else src
            strong_delay = (ans_piece["form"] in {"note", "letter"} and abs(src_idx - tgt_idx) >= 2) or emb_sim >= 0.04
            delayed_grounded = (emb_sim >= 0.05) or (len(shared_nouns) >= 1)
            dq_strength = (0.84 if strong_delay else 0.76) + (0.04 if delayed_grounded else 0.0)
            patterns.append(
                ("delayed_question_answer", dq_strength, ("question", "silence_or_omission"), ("keeping_or_carrying", "silence_or_omission", "ritual_or_habit"))
            )

        pl_cues = {"missing_song_gap", "deliberate_track_repeat", "version_asymmetry"}
        gap_match_src = bool({"missing_song_gap", "version_asymmetry"} & src_rev) and bool(tgt_actions & {"withholding_or_omission", "editing_or_cutting"})
        rep_match_src = ("deliberate_track_repeat" in src_rev) and bool(tgt_actions & {"replaying_or_repeating", "waiting_or_delay", "time_or_clock_check"})
        gap_match_tgt = bool({"missing_song_gap", "version_asymmetry"} & tgt_rev) and bool(src_actions & {"withholding_or_omission", "editing_or_cutting"})
        rep_match_tgt = ("deliberate_track_repeat" in tgt_rev) and bool(src_actions & {"replaying_or_repeating", "waiting_or_delay", "time_or_clock_check"})
        src_pl_hit = (src["form"] == "playlist" or bool(src_rev & pl_cues)) and (gap_match_src or rep_match_src)
        tgt_pl_hit = (tgt["form"] == "playlist" or bool(tgt_rev & pl_cues)) and (gap_match_tgt or rep_match_tgt)
        if src_pl_hit or tgt_pl_hit:
            playlist_aligned = True
            pl_strength = 0.93 if (src_pl_hit or emb_sim >= 0.04 or len(non_trivial_actions) >= 1) else 0.89
            patterns.append(
                ("omission_or_playlist_echo", pl_strength, ("silence_or_omission", "ritual_or_habit"), ("silence_or_omission", "ritual_or_habit"))
            )

        both_have_actor = src_facets.get("has_narrative_actor", True) and tgt_facets.get("has_narrative_actor", True)
        both_ritual = bool(src_facets.get("has_ritual_marker")) and bool(tgt_facets.get("has_ritual_marker"))
        either_ritual = bool(src_facets.get("has_ritual_marker")) or bool(tgt_facets.get("has_ritual_marker"))
        if len(non_trivial_actions) >= 2:
            patterns.append(
                ("ritual_or_habit_echo", 0.86, ("ritual_or_habit", "memory_or_change", "silence_or_omission"), ("ritual_or_habit", "memory_or_change", "silence_or_omission"))
            )
        elif len(non_trivial_actions) == 1 and (both_ritual or past_present_pair):
            patterns.append(
                ("ritual_or_habit_echo", 0.84, ("ritual_or_habit", "memory_or_change", "silence_or_omission"), ("ritual_or_habit", "memory_or_change", "silence_or_omission"))
            )
        elif len(non_trivial_actions) == 1 and either_ritual and (emb_sim >= 0.04 or both_have_actor):
            patterns.append(
                ("ritual_or_habit_echo", 0.78, ("ritual_or_habit", "memory_or_change", "silence_or_omission"), ("ritual_or_habit", "memory_or_change", "silence_or_omission"))
            )
        elif len(non_trivial_actions) == 1 and (src["form"] != tgt["form"] or abs(src_idx - tgt_idx) >= 2):
            patterns.append(
                ("ritual_or_habit_echo", 0.66, ("ritual_or_habit", "memory_or_change", "silence_or_omission"), ("ritual_or_habit", "memory_or_change", "silence_or_omission"))
            )

        if ("human_lines_cut" in src_om or "human_lines_cut" in tgt_om) and shared_actions:
            patterns.append(("revision_echo", 0.68, ("silence_or_omission", "ritual_or_habit"), ("silence_or_omission", "ritual_or_habit")))

    # Detect superficial noun decoy (high surface noun overlap or inventory/catalogue without narrative structure).
    best_pattern = max(patterns, key=lambda x: x[1]) if patterns else None
    is_superficial_decoy = (
        ((src_is_inv or tgt_is_inv) and (bool(shared_nouns) or emb_sim >= 0.15))
        or (best_pattern is None and (noun_jaccard >= 0.14 or len(shared_nouns) >= 2 or emb_sim >= 0.25))
        or (len(non_trivial_actions) == 0 and noun_jaccard >= 0.25 and best_pattern is not None and best_pattern[0] == "ritual_or_habit_echo")
    )

    # Calculate 5 explicit scoring components + bounded semantic tie-breaker.
    if best_pattern is not None:
        pattern_name, pat_strength, src_claim_prefs, tgt_claim_prefs = best_pattern
        action_support = min(1.0, len(non_trivial_actions) / 2.0)
        if pattern_name == "imagined_vs_lived_asymmetry" and imagined_lived_signals >= 2:
            action_support = max(action_support, min(1.0, imagined_lived_signals / 3.0))
        elif pattern_name == "public_vs_private_contradiction":
            action_support = max(action_support, 0.85 if unsent_vs_sent else 0.65)
        elif pattern_name == "place_change_contrast":
            action_support = max(action_support, 0.85 if place_change_strong else 0.70)
        elif pattern_name == "omission_or_playlist_echo" and playlist_aligned:
            action_support = max(action_support, 0.75)
        elif pattern_name == "delayed_question_answer" and delayed_grounded:
            action_support = max(action_support, 0.55)

        evidence = min(1.0, 0.45 * pat_strength + 0.30 * action_support + 0.25 * (1.0 if (src_rev or tgt_rev or src_om or tgt_om) else 0.3))
        if (
            len(non_trivial_actions) >= 1
            or (pattern_name == "imagined_vs_lived_asymmetry" and imagined_lived_signals >= 2)
            or (pattern_name == "public_vs_private_contradiction" and (unsent_vs_sent or cut_line_tension))
            or pattern_name == "place_change_contrast"
            or (pattern_name == "omission_or_playlist_echo" and playlist_aligned)
        ):
            spec_support = 1.0
        elif pattern_name == "delayed_question_answer" and delayed_grounded:
            spec_support = 0.85
        else:
            spec_support = 0.3
        form_or_delivery_contrast = (src["form"] != tgt["form"]) or (pattern_name == "public_vs_private_contradiction" and unsent_vs_sent)
        specificity = min(1.0, 0.55 * pat_strength + 0.25 * spec_support + 0.20 * (1.0 if form_or_delivery_contrast else 0.5))
    else:
        pattern_name = "none"
        src_claim_prefs = ("ritual_or_habit",)
        tgt_claim_prefs = ("ritual_or_habit",)
        evidence = round(min(0.24, 0.6 * emb_sim), 4)
        specificity = 0.12

    chapter_dist = abs(int(src.get("chapter_reader_order", 0)) - int(tgt.get("chapter_reader_order", 0)))
    seq_dist = abs(src_idx - tgt_idx)
    city_diff = bool(src.get("city") and tgt.get("city") and src["city"].strip().lower() != tgt["city"].strip().lower())
    form_diff = src["form"] != tgt["form"]
    distance = min(
        1.0,
        0.35 * min(1.0, chapter_dist / 3.0)
        + 0.25 * min(1.0, seq_dist / 5.0)
        + 0.20 * (1.0 if form_diff else 0.2)
        + 0.20 * (1.0 if city_diff else 0.3),
    )

    decoy_penalty = 0.38 if is_superficial_decoy else 0.0
    repeat_penalty = min(0.60, 0.25 * offered_count)
    novelty = max(0.0, 1.0 - decoy_penalty - repeat_penalty - (0.10 if noun_jaccard > 0.35 and not non_trivial_actions else 0.0))

    usefulness = 0.35
    if best_pattern is not None:
        usefulness = 0.72 + (0.16 if src_facets.get("has_explanatory_lines") else 0.0) + (0.10 if diff_author or one_private else 0.0)
    usefulness = min(1.0, usefulness)

    semantic_tiebreak = round(min(0.10, 0.28 * max(0.0, emb_sim)), 4) if (best_pattern is not None and not is_superficial_decoy) else 0.0
    base_total = (
        0.30 * evidence
        + 0.22 * specificity
        + 0.18 * distance
        + 0.16 * novelty
        + 0.14 * usefulness
        + semantic_tiebreak
        - decoy_penalty
        - 0.20 * offered_count
    )

    style_tags: set[str] = set()
    if best_pattern is not None:
        if src_facets.get("has_explanatory_lines") or pattern_name in {"public_vs_private_contradiction", "omission_or_playlist_echo"}:
            style_tags.add("restrained_cut")
        style_tags.add("open_unexplained")
        if pattern_name in {"imagined_vs_lived_asymmetry", "ritual_or_habit_echo", "place_change_contrast"}:
            style_tags.add("concrete_detail")
    pref = score_candidate_with_preferences(db, src, style_tags, force_disabled=force_personalization_disabled)
    total = round(base_total + pref["delta"], 4)

    return {
        "target": tgt,
        "pattern_type": pattern_name,
        "src_claim_prefs": src_claim_prefs,
        "tgt_claim_prefs": tgt_claim_prefs,
        "is_superficial_decoy": is_superficial_decoy,
        "embedding_similarity": round(emb_sim, 4),
        "embedding_provider": emb_provider,
        "chapter_distance": chapter_dist,
        "shared_actions": shared_actions,
        "shared_nouns": sorted(shared_nouns)[:8],
        "score_breakdown": {
            "evidence": round(evidence, 4),
            "specificity": round(specificity, 4),
            "distance": round(distance, 4),
            "novelty": round(novelty, 4),
            "usefulness": round(usefulness, 4),
            "semantic_tiebreak": semantic_tiebreak,
            "decoy_penalty": round(decoy_penalty, 4),
            "repeat_penalty": round(repeat_penalty, 4),
            "personalization_delta": pref["delta"],
            "applied_rules": pref["applied_rules"],
            "total": total,
        },
        "total_score": total,
    }


def _persist_connection(db: CompanionDB, payload: dict[str, Any]) -> dict[str, Any]:
    conn_id = new_id("conn")
    now = utc_now()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO connections_log(
                connection_id, source_piece_id, source_revision_id,
                target_piece_id, target_revision_id, retrieval_method,
                pattern_type, status, citations_json, interpretation,
                proposal, proposed_edit_json, score_breakdown_json,
                engine_mode, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'offered', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                conn_id,
                payload["source_piece_id"],
                payload["source_revision_id"],
                payload["target_piece_id"],
                payload["target_revision_id"],
                payload["retrieval_method"],
                payload["pattern_type"],
                json.dumps(payload["citations"]),
                payload["interpretation"],
                payload["proposal"],
                json.dumps(payload.get("proposed_edit")) if payload.get("proposed_edit") else None,
                json.dumps(payload["score_breakdown"]),
                payload["engine_mode"],
                now,
                now,
            ),
        )
    return {"connection_id": conn_id, "status": "offered", "created_at": now, **payload}


def find_surprise(
    db: CompanionDB,
    embeddings: EmbeddingManager,
    recompute: RecomputeEngine,
    llm: LocalLLMClient | None,
    source_piece_id: str,
    method: str = "structural_narrative",
    exclude_target_ids: list[str] | None = None,
    budget: int = MAX_ACTIVE_CANDIDATES,
    persist: bool = True,
    force_personalization_disabled: bool = False,
    _preloaded: tuple[dict[str, Any], list[dict[str, Any]], dict[str, int], dict[str, tuple[float, str]], dict[str, dict[str, Any]], dict[str, int]] | None = None,
) -> dict[str, Any]:
    """Run either similarity_baseline or structural_narrative under the exact same candidate budget."""
    if _preloaded is not None:
        source, candidates, reader_index, pre_sims, pre_facets, offered_counts = _preloaded
    else:
        dismissed, offered_counts = _dismissed_and_offered_pairs(db, source_piece_id)
        exclude = set(exclude_target_ids or []) | dismissed
        source, candidates, reader_index, pre_sims, pre_facets = _get_bounded_candidates_with_cache(
            db,
            source_piece_id,
            limit=budget,
            exclude_ids=exclude,
            embeddings=embeddings,
            recompute=recompute,
        )
    src_idx = reader_index[source_piece_id]

    if not candidates:
        return {
            "abstained": True,
            "reason": "No eligible distant manuscript pieces remain inside the active pool.",
            "retrieval_method": method,
            "candidate_budget": budget,
            "candidates_examined": 0,
            "engine_mode": "fallback_deterministic",
            "invalid_citations": [],
        }

    invalid_citations: list[dict[str, Any]] = []

    if method == "similarity_baseline":
        ranked = []
        for cand in candidates:
            sim_pair = pre_sims.get(cand["piece_id"])
            sim, prov = sim_pair if sim_pair is not None else embeddings.similarity(source, cand)
            ranked.append((sim, prov, cand))
        ranked.sort(key=lambda x: (-x[0], x[2]["piece_id"]))
        best_sim, best_prov, best_tgt = ranked[0]
        if best_sim < _ABSTENTION_THRESHOLD_BASELINE:
            return {
                "abstained": True,
                "reason": f"Highest similarity ({best_sim:.3f}) fell below baseline threshold ({_ABSTENTION_THRESHOLD_BASELINE}).",
                "retrieval_method": method,
                "candidate_budget": budget,
                "candidates_examined": len(candidates),
                "engine_mode": "fallback_deterministic",
                "invalid_citations": invalid_citations,
            }
        src_text = db.piece_searchable_text(source)
        tgt_text = db.piece_searchable_text(best_tgt)
        src_cite = _best_anchor_citation(source, (), recompute, embeddings, query_text=tgt_text)
        tgt_cite = _best_anchor_citation(best_tgt, (), recompute, embeddings, query_text=src_text)
        for cite in (src_cite, tgt_cite):
            ok, msg = verify_citation(db, cite)
            if not ok:
                invalid_citations.append({"citation": cite, "error": msg})
        if invalid_citations:
            return {
                "abstained": True,
                "reason": "Candidate failed strict citation verification against source revisions.",
                "retrieval_method": method,
                "candidate_budget": budget,
                "candidates_examined": len(candidates),
                "engine_mode": "fallback_deterministic",
                "invalid_citations": invalid_citations,
            }
        _, priv_note = _private_safety_note(source, best_tgt)
        payload = {
            "abstained": False,
            "source_piece_id": source["piece_id"],
            "source_revision_id": source["current_revision_id"],
            "target_piece_id": best_tgt["piece_id"],
            "target_revision_id": best_tgt["current_revision_id"],
            "retrieval_method": "similarity_baseline",
            "pattern_type": "similarity_baseline",
            "pattern_label": _PATTERN_LABELS["similarity_baseline"],
            "citations": [src_cite, tgt_cite],
            "interpretation": (
                f"'{name_of(source)}' and '{name_of(best_tgt)}' share "
                f"surface/lexical similarity ({best_sim:.3f} via {best_prov})." + priv_note
            ),
            "proposal": "Compare both passages side by side to check whether the shared vocabulary carries weight or should be thinned.",
            "proposed_edit": None,
            "score_breakdown": {
                "similarity": round(best_sim, 4),
                "provider": best_prov,
                "total": round(best_sim, 4),
            },
            "candidate_budget": budget,
            "candidates_examined": len(candidates),
            "engine_mode": "fallback_deterministic",
            "invalid_citations": invalid_citations,
            "contrasting_option": None,
        }
        return _persist_connection(db, payload) if persist else payload

    # Structural narrative retrieval path.
    src_facets = pre_facets.get(source["piece_id"]) if source["piece_id"] in pre_facets else recompute.get_facets(source["piece_id"])
    scored_list: list[dict[str, Any]] = []
    for cand in candidates:
        pid = cand["piece_id"]
        tgt_facets = pre_facets.get(pid) if pid in pre_facets else recompute.get_facets(pid)
        scored = _score_structural_pair(
            source,
            cand,
            src_facets,
            tgt_facets,
            src_idx,
            reader_index[pid],
            embeddings,
            offered_counts.get(pid, 0),
            db,
            force_personalization_disabled=force_personalization_disabled,
            precomputed_sim=pre_sims.get(pid),
        )
        scored_list.append(scored)

    scored_list.sort(key=lambda x: (-x["total_score"], -x["score_breakdown"]["evidence"], x["target"]["piece_id"]))
    best = scored_list[0]

    if (
        best["pattern_type"] == "none"
        or best["total_score"] < _ABSTENTION_THRESHOLD_STRUCTURAL
        or best["score_breakdown"]["evidence"] < _ABSTENTION_EVIDENCE_MIN
    ):
        return {
            "abstained": True,
            "reason": (
                f"Evidence too weak to propose a cross-chapter connection "
                f"(top score {best['total_score']:.3f}, evidence {best['score_breakdown']['evidence']:.3f}). "
                "Abstaining honestly instead of forcing a link."
            ),
            "retrieval_method": method,
            "candidate_budget": budget,
            "candidates_examined": len(candidates),
            "engine_mode": "fallback_deterministic",
            "invalid_citations": invalid_citations,
            "top_rejected_score": best["total_score"],
        }

    best_tgt = best["target"]
    tgt_pid = best_tgt["piece_id"]
    tgt_facets = pre_facets.get(tgt_pid) if tgt_pid in pre_facets else recompute.get_facets(tgt_pid)
    src_cite = _best_anchor_citation(
        source, best["src_claim_prefs"], recompute, embeddings, query_text=db.piece_searchable_text(best_tgt)
    )
    tgt_cite = _best_anchor_citation(
        best_tgt, best["tgt_claim_prefs"], recompute, embeddings, query_text=db.piece_searchable_text(source)
    )

    for cite in (src_cite, tgt_cite):
        ok, msg = verify_citation(db, cite)
        if not ok:
            invalid_citations.append({"citation": cite, "error": msg})
    if invalid_citations:
        return {
            "abstained": True,
            "reason": "Citation failed strict code verification against current source revisions.",
            "retrieval_method": method,
            "candidate_budget": budget,
            "candidates_examined": len(candidates),
            "engine_mode": "fallback_deterministic",
            "invalid_citations": invalid_citations,
        }

    interp, proposal, _, proposed_edit = _build_proposal_and_tags(
        best["pattern_type"], source, best_tgt, src_facets, tgt_facets, src_cite, tgt_cite
    )

    # Optional local LLM editorial sharpening strictly grounded in the two verified citations.
    engine_mode = "fallback_deterministic"
    fallback_reason: str | None = "No local LLM active; using deterministic structural explanation."
    if llm is not None:
        status = llm.probe_status(timeout=0.5)
        if status["available"]:
            gen = llm.generate(
                system_prompt=(
                    "You are a restrained literary editor. Given two verified excerpts, "
                    "state the structural connection and one concrete editorial option in 2 concise sentences. "
                    "Never invent plot facts or imply a private note was read by another character."
                ),
                user_prompt=(
                    f"Excerpt A ({src_cite['form']}, {src_cite['piece_title']}): {src_cite['excerpt']}\n"
                    f"Excerpt B ({tgt_cite['form']}, {tgt_cite['piece_title']}): {tgt_cite['excerpt']}\n"
                    f"Detected pattern: {_PATTERN_LABELS.get(best['pattern_type'], best['pattern_type'])}"
                ),
                max_tokens=160,
                temperature=0.4,
                _selected_model=status["selected_model"],
            )
            if gen["used_llm"] and gen["text"]:
                proposal = gen["text"].strip()
                engine_mode = "local_llm"
                fallback_reason = None

    # Occasional contrasting possibility when personalization shifted the top pick.
    contrasting: dict[str, Any] | None = None
    if len(scored_list) > 1 and abs(best["score_breakdown"]["personalization_delta"]) > 0.01:
        alt = scored_list[1]
        if alt["pattern_type"] != "none" and alt["total_score"] >= _ABSTENTION_THRESHOLD_STRUCTURAL - 0.08:
            contrasting = {
                "target_piece_id": alt["target"]["piece_id"],
                "target_title": name_of(alt["target"]),
                "pattern_type": alt["pattern_type"],
                "note": "Contrasting possibility surfaced without changing your stored preferences.",
            }

    ch_dist = int(best.get("chapter_distance", 0))
    form_pair = f"{source['form']} ↔ {best_tgt['form']}"
    city_pair = f"{source.get('city') or 'unspecified'} ↔ {best_tgt.get('city') or 'unspecified'}"
    why_parts = []
    if best["shared_actions"]:
        why_parts.append(f"shared cues: {', '.join(a.replace('_', ' ') for a in best['shared_actions'][:3])}")
    if ch_dist:
        why_parts.append(f"{ch_dist} ch apart")
    if source["form"] != best_tgt["form"]:
        why_parts.append(form_pair)
    if best["shared_nouns"]:
        why_parts.append(f"surface overlap: {', '.join(best['shared_nouns'][:4])}")
    evidence_summary = {
        "pattern": best["pattern_type"],
        "shared_actions": best["shared_actions"],
        "shared_nouns": best["shared_nouns"],
        "chapter_distance": ch_dist,
        "form_pair": form_pair,
        "city_pair": city_pair,
        "embedding_provider": best["embedding_provider"],
        "embedding_similarity": best["embedding_similarity"],
        "why_selected": " · ".join(why_parts) if why_parts else _PATTERN_LABELS.get(best["pattern_type"], best["pattern_type"]),
    }

    payload = {
        "abstained": False,
        "source_piece_id": source["piece_id"],
        "source_revision_id": source["current_revision_id"],
        "target_piece_id": best_tgt["piece_id"],
        "target_revision_id": best_tgt["current_revision_id"],
        "retrieval_method": "structural_narrative",
        "pattern_type": best["pattern_type"],
        "pattern_label": _PATTERN_LABELS.get(best["pattern_type"], best["pattern_type"]),
        "citations": [src_cite, tgt_cite],
        "interpretation": interp,
        "proposal": proposal,
        "proposed_edit": proposed_edit,
        "score_breakdown": best["score_breakdown"],
        "evidence_summary": evidence_summary,
        "candidate_budget": budget,
        "candidates_examined": len(candidates),
        "shared_actions": best["shared_actions"],
        "shared_nouns": best["shared_nouns"],
        "engine_mode": engine_mode,
        "fallback_reason": fallback_reason,
        "invalid_citations": invalid_citations,
        "contrasting_option": contrasting,
    }
    return _persist_connection(db, payload) if persist else payload


def blind_compare(
    db: CompanionDB,
    embeddings: EmbeddingManager,
    recompute: RecomputeEngine,
    llm: LocalLLMClient | None,
    source_piece_id: str,
    seed: int | None = None,
    budget: int = MAX_ACTIVE_CANDIDATES,
) -> dict[str, Any]:
    """Compare similarity_baseline and structural_narrative blindly at the exact same candidate budget."""
    dismissed, offered_counts = _dismissed_and_offered_pairs(db, source_piece_id)
    source, candidates, reader_index, pre_sims, pre_facets = _get_bounded_candidates_with_cache(
        db,
        source_piece_id,
        limit=budget,
        exclude_ids=dismissed,
        embeddings=embeddings,
        recompute=recompute,
    )
    preloaded = (source, candidates, reader_index, pre_sims, pre_facets, offered_counts)
    base = find_surprise(db, embeddings, recompute, None, source_piece_id, method="similarity_baseline", budget=budget, persist=False, _preloaded=preloaded)
    struct = find_surprise(db, embeddings, recompute, llm, source_piece_id, method="structural_narrative", budget=budget, persist=False, _preloaded=preloaded)

    items = [
        {"_hidden_method": "similarity_baseline", "result": base},
        {"_hidden_method": "structural_narrative", "result": struct},
    ]
    rng = random.Random(seed)
    rng.shuffle(items)

    blind_options = []
    hidden_key = {}
    for label, entry in zip(("Option A", "Option B"), items):
        r = entry["result"]
        hidden_key[label] = entry["_hidden_method"]
        blind_options.append(
            {
                "label": label,
                "abstained": r["abstained"],
                "reason": r.get("reason"),
                "citations": r.get("citations", []),
                "interpretation": r.get("interpretation"),
                "proposal": r.get("proposal"),
                "ratings": {
                    "surprise": None,
                    "emotional_truth": None,
                    "usefulness": None,
                    "notes": "",
                },
            }
        )
    return {
        "source_piece_id": source_piece_id,
        "candidate_budget": budget,
        "seed": seed,
        "blind_options": blind_options,
        "hidden_method_key": hidden_key,
    }


def apply_connection_action(db: CompanionDB, connection_id: str, action: str) -> dict[str, Any]:
    status_map = {"pin": "pinned", "dismiss": "dismissed", "try": "tried", "accept": "accepted"}
    if action not in status_map:
        raise ValueError(f"Invalid connection action: {action}")
    now = utc_now()
    with db.transaction() as conn:
        row = conn.execute("SELECT * FROM connections_log WHERE connection_id=?", (connection_id,)).fetchone()
        if row is None:
            raise KeyError(f"Connection {connection_id} not found.")
        conn.execute(
            "UPDATE connections_log SET status=?, updated_at=? WHERE connection_id=?",
            (status_map[action], now, connection_id),
        )
        updated = dict(conn.execute("SELECT * FROM connections_log WHERE connection_id=?", (connection_id,)).fetchone())
    updated["citations"] = json.loads(updated["citations_json"])
    updated["score_breakdown"] = json.loads(updated["score_breakdown_json"])
    updated["proposed_edit"] = json.loads(updated["proposed_edit_json"]) if updated["proposed_edit_json"] else None
    return updated


def list_connections(db: CompanionDB, status: str | None = None) -> list[dict[str, Any]]:
    with db.read() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM connections_log WHERE status=? ORDER BY updated_at DESC",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM connections_log WHERE status!='dismissed' ORDER BY updated_at DESC"
            ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["citations"] = json.loads(item["citations_json"])
        item["score_breakdown"] = json.loads(item["score_breakdown_json"])
        item["proposed_edit"] = json.loads(item["proposed_edit_json"]) if item["proposed_edit_json"] else None
        out.append(item)
    return out
