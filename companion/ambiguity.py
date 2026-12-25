"""Optional on-demand 'Can this still be read both ways?' ambiguity and provenance check.

Invariants:
- Never assigns a probability, percentage, or numeric existence score.
- Strictly separates what a document displays from what independent evidence proves.
- Distinguishes deliberate contradiction from continuity mistake.
- Leaves undecidable and apparent-confirmation passages alone.
"""

from __future__ import annotations

import re
from typing import Any

from .db import CompanionDB
from .llm import LocalLLMClient
from .multilingual import split_sentences_with_spans
from .pages import name_of
from .recompute import _HISTORICAL_CUE_RE, _SELF_AUTHORSHIP_RE, _THIRD_PARTY_WITNESS_RE, _YEAR_RE, _extract_internal_markers


def _norm(val: str | None) -> str:
    return (val or "").strip().lower()


def _find_span_for_regex(body: str, pattern: re.Pattern[str]) -> tuple[str, int, int] | None:
    for sent, start, end in split_sentences_with_spans(body):
        if pattern.search(sent):
            return sent, start, end
    return None


def _make_citation(piece: dict[str, Any], excerpt: str, start: int | None, end: int | None) -> dict[str, Any]:
    return {
        "piece_id": piece["piece_id"],
        "revision_id": piece.get("current_revision_id"),
        "chapter_title": piece.get("chapter_title") or "",
        "piece_title": name_of(piece),
        "form": piece.get("form"),
        "excerpt": excerpt,
        "char_start": start,
        "char_end": end,
        "track_entry_id": None,
    }


def _distinctive_tokens(text: str) -> set[str]:
    stop = {
        "about", "after", "again", "before", "could", "every", "first", "found",
        "house", "maybe", "never", "other", "quiet", "right", "still", "their",
        "there", "these", "thing", "think", "those", "today", "under", "until",
        "where", "which", "while", "would", "years", "yours", "letter", "email",
        "night", "morning", "evening", "water", "light", "table", "chair",
    }
    words = re.findall(r"[A-Za-z]{5,}", (text or "").lower())
    return {w for w in words if w not in stop}


def _find_private_note_leak(db: CompanionDB, piece: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, Any]] | None:
    """Check if a document attributed to one correspondent echoes content unique to another's private note."""
    sender_norm = _norm(piece.get("displayed_sender") or piece.get("viewpoint"))
    if not sender_norm or piece.get("form") == "note":
        return None
    if piece.get("delivery_status") in {"private_only", "unsent_draft"}:
        return None
    cur_tokens = _distinctive_tokens(piece.get("body") or "")
    if len(cur_tokens) < 3:
        return None

    all_pieces = db.list_pieces(include_inactive=False, epistemic_layer="manuscript")
    public_token_docs: list[tuple[str, set[str]]] | None = None
    for other in all_pieces:
        if other["piece_id"] == piece["piece_id"]:
            continue
        if other["form"] != "note" and other.get("delivery_status") not in {"private_only", "unsent_draft"}:
            continue
        other_author = _norm(other.get("viewpoint") or other.get("displayed_sender"))
        if not other_author or other_author == sender_norm:
            continue
        if sender_norm in _norm(other.get("disclosure_route")):
            continue
        # Only count tokens unique to the private note (not repeated across public correspondence).
        other_tokens = _distinctive_tokens(other.get("body") or "")
        shared = sorted(cur_tokens & other_tokens)
        if len(shared) >= 2:
            # Verify those terms do not appear in earlier public correspondence by the note's author.
            if public_token_docs is None:
                public_token_docs = [
                    (pub["piece_id"], _distinctive_tokens(pub.get("body") or ""))
                    for pub in all_pieces
                    if pub["piece_id"] != piece["piece_id"]
                    and pub["form"] != "note"
                    and pub.get("delivery_status") not in {"private_only", "unsent_draft"}
                ]
            seen_pub: set[str] = set()
            for pub_id, pub_toks in public_token_docs:
                if pub_id == other["piece_id"]:
                    continue
                for tok in shared:
                    if tok not in seen_pub and tok in pub_toks:
                        seen_pub.add(tok)
            exclusive = [tok for tok in shared if tok not in seen_pub]
            if len(exclusive) >= 2:
                body = piece.get("body") or ""
                other_body = other.get("body") or ""
                src_span = next(((s, a, b) for s, a, b in split_sentences_with_spans(body) if any(tok in s.lower() for tok in exclusive)), None)
                oth_span = next(((s, a, b) for s, a, b in split_sentences_with_spans(other_body) if any(tok in s.lower() for tok in exclusive)), None)
                if src_span and oth_span:
                    src_cite = _make_citation(piece, src_span[0], src_span[1], src_span[2])
                    oth_cite = _make_citation(other, oth_span[0], oth_span[1], oth_span[2])
                    return other, ", ".join(exclusive[:4]), {"source": src_cite, "private_note": oth_cite}
    return None


def _minimal_revision_for_corroboration(excerpt: str) -> dict[str, str]:
    # Soften witness certainty lightly without altering the voice.
    proposed = re.sub(
        r"\b(verified|confirmed with|witnessed|receipt stamped|spoke directly to|met (?:her|him)|saw (?:her|him))\b",
        "mentioned seeing someone who resembled",
        excerpt,
        count=1,
        flags=re.IGNORECASE,
    )
    if proposed == excerpt:
        proposed = f"I was told — though I did not verify it myself — {excerpt[0].lower() + excerpt[1:] if len(excerpt) > 1 else excerpt}"
    return {
        "before_excerpt": excerpt,
        "proposed_excerpt": proposed,
        "rationale": "Optional softening if you want this clue to stay open rather than strongly corroborating external presence.",
    }


def _minimal_revision_for_self_authorship(excerpt: str) -> dict[str, str]:
    proposed = re.sub(
        r"\b(wrote it myself|sent it to myself|in my own handwriting|signed (?:her|his) name|fabricated the|i invented)\b",
        "could not tell whose hand had written it",
        excerpt,
        count=1,
        flags=re.IGNORECASE,
    )
    if proposed == excerpt:
        proposed = f"(Keep ambiguous — soften direct link to the undisclosed phrase in: \"{excerpt[:120]}\")"
    return {
        "before_excerpt": excerpt,
        "proposed_excerpt": proposed,
        "rationale": "Optional edit if this detail leaks private information unintentionally; keep it as written if the tension is deliberate.",
    }


def check_both_ways(db: CompanionDB, llm: LocalLLMClient | None, piece_id: str) -> dict[str, Any]:
    """Evaluate whether both readings survive without assigning existence probabilities."""
    piece = db.get_piece(piece_id, include_tracks=True)
    if piece is None:
        raise KeyError(f"Piece {piece_id} not found.")

    body = piece.get("body") or ""
    internal_markers = _extract_internal_markers(piece)
    authorship_ev = (piece.get("authorship_evidence") or "").strip() or None
    certainty = piece.get("sender_certainty") or "unknown"
    independently_corroborated = certainty == "independently_corroborated" or bool(authorship_ev)

    displayed_summary = {
        "displayed_sender": piece.get("displayed_sender"),
        "sender_certainty": certainty,
        "delivery_status": piece.get("delivery_status"),
        "internal_markers_found": internal_markers,
        "note": (
            "Displayed headers, signatures, shared playlists, timestamps, and narrator recollection "
            "describe what the document presents inside the story — they never prove external authorship."
        ),
    }

    proven_summary = {
        "independently_corroborated": independently_corroborated,
        "authorship_evidence": authorship_ev,
        "summary": (
            f"Independent evidence recorded: {authorship_ev}"
            if authorship_ev
            else (
                "Piece is marked independently corroborated in metadata; verify the cited passage matches what you intend."
                if certainty == "independently_corroborated"
                else "No independent proof of external authorship is established. Missing evidence also proves nothing."
            )
        ),
    }

    pressure_details: list[dict[str, Any]] = []
    witness_span = _find_span_for_regex(body, _THIRD_PARTY_WITNESS_RE)
    self_auth_span = _find_span_for_regex(body, _SELF_AUTHORSHIP_RE)
    note_leak = _find_private_note_leak(db, piece)
    date_inversion = (
        piece.get("written_sort_key") is not None
        and piece.get("received_sort_key") is not None
        and float(piece["received_sort_key"]) < float(piece["written_sort_key"])
    )

    intentional_note = (piece.get("intentional_error_note") or "").strip()
    is_deliberate_mode = bool(intentional_note) or certainty == "contested" or piece.get("place_time_mode") == "remembered_past"

    pressure_on: str | None = None
    contradiction_kind: str | None = None
    suggested_revision: dict[str, str] | None = None
    classification = "undecidable_both_survive"
    recommendation = "leave_as_is"

    # Strong corroboration check.
    if independently_corroborated or witness_span:
        pressure_on = "solitary_reading"
        classification = "strong_corroboration_pressure"
        recommendation = "optional_soften_or_keep"
        if witness_span:
            cite = _make_citation(piece, witness_span[0], witness_span[1], witness_span[2])
            pressure_details.append(
                {
                    "kind": "third_party_corroboration",
                    "detail": "Passage introduces a third-party witness or physical verification beyond the document itself.",
                    "citation": cite,
                }
            )
            suggested_revision = _minimal_revision_for_corroboration(witness_span[0])
        elif authorship_ev:
            spans = split_sentences_with_spans(body)
            cite = _make_citation(piece, spans[0][0], spans[0][1], spans[0][2]) if spans else _make_citation(piece, body, 0, len(body))
            pressure_details.append(
                {
                    "kind": "metadata_corroboration",
                    "detail": f"Independent authorship evidence recorded in metadata: {authorship_ev}",
                    "citation": cite,
                }
            )

    # Strong self-authorship / timeline / undisclosed-private-note leak check.
    if self_auth_span or note_leak or date_inversion:
        pressure_on = "independent_correspondent_reading" if pressure_on is None else "both_readings_in_tension"
        classification = "strong_self_authorship_or_continuity_pressure"
        contradiction_kind = "deliberate_contradiction" if is_deliberate_mode else "possible_continuity_mistake"
        recommendation = "review_intentional_vs_mistake"
        if self_auth_span:
            cite = _make_citation(piece, self_auth_span[0], self_auth_span[1], self_auth_span[2])
            pressure_details.append(
                {
                    "kind": "self_authorship_cue",
                    "detail": "Text explicitly points toward narrator-created provenance.",
                    "contradiction_kind": contradiction_kind,
                    "citation": cite,
                }
            )
            if suggested_revision is None:
                suggested_revision = _minimal_revision_for_self_authorship(self_auth_span[0])
        if note_leak:
            other_piece, shared_terms, cites = note_leak
            pressure_details.append(
                {
                    "kind": "undisclosed_private_note_leak",
                    "detail": (
                        f"Shares distinctive wording ({shared_terms}) exclusive to '{name_of(other_piece)}', "
                        "which is private/unsent with no disclosure route."
                    ),
                    "contradiction_kind": contradiction_kind,
                    "citation": cites["source"],
                    "secondary_citation": cites["private_note"],
                }
            )
            if suggested_revision is None:
                suggested_revision = _minimal_revision_for_self_authorship(cites["source"]["excerpt"])
        if date_inversion:
            spans = split_sentences_with_spans(body)
            cite = _make_citation(piece, spans[0][0], spans[0][1], spans[0][2]) if spans else _make_citation(piece, body, 0, len(body))
            pressure_details.append(
                {
                    "kind": "timeline_inversion",
                    "detail": (
                        f"Received anchor ({piece['received_sort_key']}) precedes written anchor ({piece['written_sort_key']}). "
                        + ("Marked as deliberate/contested." if is_deliberate_mode else "Check if this is an accidental continuity slip.")
                    ),
                    "contradiction_kind": contradiction_kind,
                    "citation": cite,
                }
            )

    # Misleading apparent confirmation (document claims attribution, proves nothing).
    if pressure_on is None and internal_markers:
        classification = "apparent_confirmation_both_survive"
        recommendation = "leave_as_is"
        suggested_revision = None
        first_span = split_sentences_with_spans(body)
        cite = (
            _make_citation(piece, first_span[0][0], first_span[0][1], first_span[0][2])
            if first_span
            else _make_citation(piece, body, 0, len(body))
        )
        pressure_details.append(
            {
                "kind": "apparent_confirmation_only",
                "detail": (
                    f"Contains {', '.join(m.replace('_', ' ') for m in internal_markers)}, "
                    "which looks like proof at a glance, yet proves nothing outside the document itself."
                ),
                "citation": cite,
            }
        )

    # How both readings survive (never asserting a supernatural reading, never assigning probability).
    if classification == "strong_corroboration_pressure":
        both_survive = {
            "external_correspondent_reading": "Supported strongly here by the cited independent witness or corroborating record.",
            "solitary_reading": (
                "Under pressure, though still maintainable only if the narrator's account of the witness/record "
                "is itself unreliable or misremembered."
            ),
        }
    elif classification == "strong_self_authorship_or_continuity_pressure":
        both_survive = {
            "external_correspondent_reading": (
                "Under pressure from the cited self-authorship cue or undisclosed leak; survives only if an unrecorded "
                "transmission channel, coincidence, or intentional contradiction explains it."
            ),
            "solitary_reading": "Directly reinforced by the cited passage.",
        }
    elif classification == "apparent_confirmation_both_survive":
        both_survive = {
            "external_correspondent_reading": "Reads naturally at face value — take the voice seriously as written.",
            "solitary_reading": (
                "Also survives cleanly, because internal document markers (signatures, headers, timestamps, shared playlists, "
                "or recollection) could all be authored or reconstructed from one side."
            ),
        }
    else:
        both_survive = {
            "external_correspondent_reading": "Intact — nothing contradicts taking this as genuine correspondence or memory.",
            "solitary_reading": "Intact — nothing independently compels or rules out a solitary origin either.",
        }

    # Separate historical source & memory audit (never fabricates citations!).
    historical_check: dict[str, Any] | None = None
    has_hist_cue = bool(_HISTORICAL_CUE_RE.search(body))
    has_year = bool(_YEAR_RE.search(body))
    source_note = (piece.get("historical_source_note") or "").strip()
    if piece.get("place_time_mode") == "historical_claim_needs_source" or (has_hist_cue and has_year and not source_note):
        historical_check = {
            "needs_dated_source": not bool(source_note),
            "recorded_source": source_note or None,
            "note": (
                f"Historical source recorded: {source_note}"
                if source_note
                else "Historical claim detected without a dated source. Verify independently — no citation is generated here."
            ),
        }
    elif piece.get("place_time_mode") == "remembered_past":
        historical_check = {
            "needs_dated_source": False,
            "recorded_source": None,
            "note": "Marked as remembered past — inaccurate personal memory can remain dramatically true without correction.",
        }

    engine_mode = "fallback_deterministic"
    fallback_reason = "Rule-based provenance audit (local LLM optional for prose notes only)."
    if llm is not None:
        status = llm.probe_status(timeout=0.5)
        if status["available"]:
            engine_mode = "deterministic_plus_local_llm_available"
            fallback_reason = None

    return {
        "piece_id": piece_id,
        "piece_title": name_of(piece),
        "classification": classification,
        "pressure_on": pressure_on,
        "contradiction_kind": contradiction_kind,
        "intentional_error_note": intentional_note or None,
        "recommendation": recommendation,
        "leave_alone": recommendation == "leave_as_is",
        "what_document_displays": displayed_summary,
        "what_is_independently_proven": proven_summary,
        "pressure_details": pressure_details,
        "how_each_reading_survives": both_survive,
        "suggested_revision": suggested_revision,
        "historical_check": historical_check,
        "engine_mode": engine_mode,
        "fallback_reason": fallback_reason,
    }
