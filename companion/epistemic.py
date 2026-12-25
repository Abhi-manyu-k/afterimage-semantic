"""Grounded perspective-tracking ('Read as either friend') with strict zero-leakage gates."""

from __future__ import annotations

import json
import re
from typing import Any

from .db import CompanionDB, new_id, utc_now
from .llm import LocalLLMClient
from .multilingual import split_sentences_with_spans
from .pages import name_of


def _norm_name(val: str | None) -> str:
    return (val or "").strip().lower()


def _citation_for_piece(piece: dict[str, Any], excerpt: str | None = None) -> dict[str, Any]:
    body = piece.get("body") or ""
    if excerpt is not None and excerpt in body:
        start = body.index(excerpt)
        end = start + len(excerpt)
        chosen = excerpt
    else:
        spans = split_sentences_with_spans(body)
        if spans:
            chosen, start, end = spans[0]
            if len(chosen) > 180:
                chosen = body[start : start + 180]
                end = start + len(chosen)
        else:
            tracks = piece.get("tracks") or []
            if tracks:
                tr = tracks[0]
                return {
                    "piece_id": piece["piece_id"],
                    "revision_id": piece.get("current_revision_id"),
                    "chapter_title": piece.get("chapter_title") or "",
                    "piece_title": name_of(piece),
                    "form": piece.get("form"),
                    "excerpt": f"Track {tr['position']}: {tr['title']}" + (f" — {tr['artist']}" if tr.get("artist") else ""),
                    "char_start": None,
                    "char_end": None,
                    "track_entry_id": tr["track_entry_id"],
                }
            chosen, start, end = body, 0, len(body)
    return {
        "piece_id": piece["piece_id"],
        "revision_id": piece.get("current_revision_id"),
        "chapter_title": piece.get("chapter_title") or "",
        "piece_title": name_of(piece),
        "form": piece.get("form"),
        "excerpt": chosen,
        "char_start": start,
        "char_end": end,
        "track_entry_id": None,
    }


def _track_citation(piece: dict[str, Any], tr: dict[str, Any], note_suffix: str = "") -> dict[str, Any]:
    label = f"Track {tr['position']}: {tr['title']}"
    if tr.get("artist"):
        label += f" ({tr['artist']})"
    if tr.get("status") == "missing_gap":
        label += " [missing]"
    elif tr.get("status") == "deliberate_repeat":
        label += " [repeat]"
    if note_suffix:
        label += f" — {note_suffix}"
    return {
        "piece_id": piece["piece_id"],
        "revision_id": tr.get("revision_id") or piece.get("current_revision_id"),
        "chapter_title": piece.get("chapter_title") or "",
        "piece_title": name_of(piece),
        "form": "playlist",
        "excerpt": label,
        "char_start": None,
        "char_end": None,
        "track_entry_id": tr["track_entry_id"],
    }


def _has_disclosure_to(piece: dict[str, Any], perspective_norm: str) -> bool:
    route = (piece.get("disclosure_route") or "").strip().lower()
    if not route or not perspective_norm:
        return False
    return perspective_norm in route


def _anchor_time(piece: dict[str, Any]) -> float | None:
    if piece.get("written_sort_key") is not None:
        return float(piece["written_sort_key"])
    if piece.get("received_sort_key") is not None:
        return float(piece["received_sort_key"])
    return None


def analyze_perspective(
    db: CompanionDB,
    target_piece_id: str,
    perspective: str,
    respect_reader_order: bool = True,
) -> dict[str, Any]:
    """Compute what a correspondent could know, may suspect, reader knows, and what stays private."""
    persp_norm = _norm_name(perspective)
    all_pieces = db.list_pieces(include_inactive=False, epistemic_layer="manuscript")
    # Attach current tracks for playlists in a single batch query.
    playlist_items = [
        (row["piece_id"], row["current_playlist_version"])
        for row in all_pieces
        if row["form"] == "playlist"
    ]
    tracks_by_piece = db.get_playlist_tracks_batch(playlist_items) if playlist_items else {}
    by_id: dict[str, dict[str, Any]] = {}
    reader_pos: dict[str, int] = {}
    for idx, row in enumerate(all_pieces):
        row["tracks"] = tracks_by_piece.get(row["piece_id"], []) if row["form"] == "playlist" else []
        by_id[row["piece_id"]] = row
        reader_pos[row["piece_id"]] = idx

    target = by_id.get(target_piece_id)
    if target is None:
        raise KeyError(f"Active manuscript piece {target_piece_id} not found.")

    t_pos = reader_pos[target_piece_id]
    t_cur = _anchor_time(target)

    could_know: list[dict[str, Any]] = []
    private_to_self: list[dict[str, Any]] = []
    may_suspect: list[dict[str, Any]] = []
    reader_knows: list[dict[str, Any]] = []
    remains_private: list[dict[str, Any]] = []
    shielded_piece_ids: list[str] = []
    future_piece_ids: list[str] = []

    for piece in all_pieces:
        pid = piece["piece_id"]
        pos = reader_pos[pid]

        # Strict Future-Chapter Gate: never leak future reader-order chapters into knowledge OR reader_knows.
        if respect_reader_order and pos > t_pos:
            future_piece_ids.append(pid)
            continue

        sender_norm = _norm_name(piece.get("displayed_sender"))
        addressee_norm = _norm_name(piece.get("addressee"))
        viewpoint_norm = _norm_name(piece.get("viewpoint"))
        author_norms = {n for n in (sender_norm, viewpoint_norm) if n}
        delivery = piece.get("delivery_status") or "unknown"
        certainty = piece.get("sender_certainty") or "unknown"
        is_private_form = piece["form"] == "note" or delivery in {"private_only", "unsent_draft", "lost"}
        disclosed = _has_disclosure_to(piece, persp_norm)
        base_cite = _citation_for_piece(piece)

        # Every non-future manuscript piece is visible to the reader.
        reader_knows.append(
            {
                "claim": f"{piece.get('title') or piece['form'].title()} ({piece['form']}, {delivery.replace('_', ' ')})",
                "reason": "Visible to reader at or before this point in reading order.",
                "citation": base_cite,
                "piece_id": pid,
            }
        )

        # Case 1: Private note, unsent draft, or lost correspondence.
        if is_private_form:
            if persp_norm in author_norms and certainty != "deliberately_unknown":
                private_to_self.append(
                    {
                        "claim": f"Private {piece['form']} written by {perspective} — informs their inner state, unavailable to others.",
                        "reason": f"Status: {delivery.replace('_', ' ')}; no recipient access without explicit disclosure route.",
                        "private_informs_behavior": True,
                        "citation": base_cite,
                        "piece_id": pid,
                    }
                )
            elif disclosed:
                could_know.append(
                    {
                        "claim": f"Disclosed {piece['form']} ({name_of(piece)}) via: {piece.get('disclosure_route')}",
                        "reason": "Explicit disclosure route grants access.",
                        "private_informs_behavior": False,
                        "citation": base_cite,
                        "piece_id": pid,
                    }
                )
            else:
                shielded_piece_ids.append(pid)
                remains_private.append(
                    {
                        "claim": f"Hidden {piece['form']} ({name_of(piece)})",
                        "reason": f"Private/unsent ({delivery.replace('_', ' ')}) with no disclosure route to {perspective}.",
                        "citation": base_cite,
                        "piece_id": pid,
                    }
                )
            continue

        # Case 2: Authored by this perspective (unless deliberately unknown authorship).
        if persp_norm in author_norms and certainty != "deliberately_unknown":
            # Also check if a letter/email sent by them might not yet have reached the other person.
            note = "Authored by this perspective."
            if delivery == "sent_unconfirmed":
                note = "Sent by this perspective; receipt is unconfirmed."
            could_know.append(
                {
                    "claim": f"{piece.get('title') or piece['form'].title()} ({piece['form']})",
                    "reason": note,
                    "provenance": "self_authored",
                    "citation": base_cite,
                    "piece_id": pid,
                }
            )
            continue

        # Case 3: Addressed to this perspective (check arrival timing, playlist versions, and unknown sender).
        if persp_norm == addressee_norm or (persp_norm and addressee_norm == "" and delivery in {"delivered", "delayed", "shared_playlist"} and certainty == "deliberately_unknown"):
            t_recv = (
                float(piece["received_sort_key"])
                if piece.get("received_sort_key") is not None
                else (float(piece["written_sort_key"]) if piece.get("written_sort_key") is not None else None)
            )
            if t_cur is not None and t_recv is not None and t_recv > t_cur:
                shielded_piece_ids.append(pid)
                remains_private.append(
                    {
                        "claim": f"Undelivered as of now: {piece.get('title') or piece['form'].title()}",
                        "reason": (
                            f"Arrives later chronologically (received anchor {t_recv} > current anchor {t_cur}). "
                            "Reader may see it now, but recipient has not received it yet."
                        ),
                        "citation": base_cite,
                        "piece_id": pid,
                    }
                )
                continue

            if delivery == "sent_unconfirmed" and piece.get("received_sort_key") is None:
                may_suspect.append(
                    {
                        "claim": f"Possible unconfirmed {piece['form']}: {name_of(piece)}",
                        "reason": "Delivery status is sent_unconfirmed with no recorded receipt.",
                        "citation": base_cite,
                        "piece_id": pid,
                    }
                )
                continue

            # Playlist version gate: show recipient ONLY the version they actually heard.
            if piece["form"] == "playlist":
                cur_ver = int(piece.get("current_playlist_version") or 1)
                heard_ver = piece.get("recipient_heard_version")
                if heard_ver is not None and int(heard_ver) < cur_ver:
                    heard_tracks = db.get_playlist_tracks(pid, int(heard_ver))
                    cur_tracks = piece.get("tracks") or []
                    heard_sig = {(tr["title"], tr.get("artist", ""), tr["status"]) for tr in heard_tracks}
                    if heard_tracks:
                        for tr in heard_tracks:
                            could_know.append(
                                {
                                    "claim": f"Playlist v{heard_ver} track: {tr['title']}",
                                    "reason": f"Recipient heard playlist version {heard_ver} (before revision to v{cur_ver}).",
                                    "provenance": "playlist_heard_version",
                                    "citation": _track_citation(piece, tr, f"v{heard_ver}"),
                                    "piece_id": pid,
                                }
                            )
                    else:
                        could_know.append(
                            {
                                "claim": f"Playlist v{heard_ver} ({name_of(piece)})",
                                "reason": f"Recipient heard version {heard_ver} before revision v{cur_ver}.",
                                "provenance": "playlist_heard_version",
                                "citation": base_cite,
                                "piece_id": pid,
                            }
                        )
                    revised_only = [
                        tr for tr in cur_tracks if (tr["title"], tr.get("artist", ""), tr["status"]) not in heard_sig
                    ]
                    if revised_only:
                        shielded_piece_ids.append(f"{pid}@v{cur_ver}")
                        for tr in revised_only:
                            remains_private.append(
                                {
                                    "claim": f"Unheard playlist revision (v{cur_ver}): {tr['title']}",
                                    "reason": f"Added or changed after recipient heard version {heard_ver}.",
                                    "citation": _track_citation(piece, tr, f"v{cur_ver} only"),
                                    "piece_id": pid,
                                }
                            )
                    continue

            # Unknown or deliberately unknown sender provenance check.
            if not (piece.get("displayed_sender") or "").strip() or certainty in {"unknown", "deliberately_unknown"}:
                could_know.append(
                    {
                        "claim": f"Received {piece['form']} from unknown/unverified sender: {name_of(piece)}",
                        "reason": "Document reached this perspective, but authorship is unknown or unverified.",
                        "provenance": "received_unknown_sender",
                        "citation": base_cite,
                        "piece_id": pid,
                    }
                )
                may_suspect.append(
                    {
                        "claim": f"Uncertain sender on '{name_of(piece)}'",
                        "reason": "No verified sender identity — cannot assume who created this document.",
                        "citation": base_cite,
                        "piece_id": pid,
                    }
                )
            else:
                could_know.append(
                    {
                        "claim": f"{piece.get('title') or piece['form'].title()} from {piece['displayed_sender']} (displayed)",
                        "reason": f"Addressed to {perspective} with status '{delivery.replace('_', ' ')}'. Displayed sender is not independent proof of authorship.",
                        "provenance": "received_displayed_sender",
                        "citation": base_cite,
                        "piece_id": pid,
                    }
                )
            continue

        # Case 4: Everything else (another character's prose/viewpoint or unrelated thread).
        if disclosed:
            could_know.append(
                {
                    "claim": f"Accessible via disclosure: {piece.get('title') or piece['form'].title()}",
                    "reason": f"Disclosure route: {piece.get('disclosure_route')}",
                    "citation": base_cite,
                    "piece_id": pid,
                }
            )
        else:
            shielded_piece_ids.append(pid)
            remains_private.append(
                {
                    "claim": f"Outside {perspective}'s access: {piece.get('title') or piece['form'].title()}",
                    "reason": "Belongs to another viewpoint or correspondence thread with no access path.",
                    "citation": base_cite,
                    "piece_id": pid,
                }
            )

    # Derive grounded suspicions strictly from items visible to this perspective (never shielded/future items!).
    visible_items = could_know + private_to_self
    seen_suspect_keys: set[tuple[str, str]] = {(m["piece_id"], m["claim"]) for m in may_suspect}
    for item in visible_items:
        pid = item["piece_id"]
        piece = by_id.get(pid)
        if not piece:
            continue
        for sent, start, end in split_sentences_with_spans(piece.get("body") or ""):
            if "?" in sent:
                claim_text = f"Open question still hanging: \"{sent[:110]}\""
                key = (pid, claim_text)
                if key not in seen_suspect_keys:
                    seen_suspect_keys.add(key)
                    may_suspect.append(
                        {
                            "claim": claim_text,
                            "reason": "Grounded in text visible to this perspective.",
                            "citation": {
                                "piece_id": pid,
                                "revision_id": piece.get("current_revision_id"),
                                "chapter_title": piece.get("chapter_title") or "",
                                "piece_title": name_of(piece),
                                "form": piece.get("form"),
                                "excerpt": sent,
                                "char_start": start,
                                "char_end": end,
                                "track_entry_id": None,
                            },
                            "piece_id": pid,
                        }
                    )
                break
        if piece.get("delivery_status") == "delayed":
            claim_text = f"Delay noticed around '{name_of(piece)}'"
            key = (pid, claim_text)
            if key not in seen_suspect_keys:
                seen_suspect_keys.add(key)
                may_suspect.append(
                    {
                        "claim": claim_text,
                        "reason": "Delivery was delayed, which may create silence or misreading.",
                        "citation": item["citation"],
                        "piece_id": pid,
                    }
                )

    return {
        "perspective": perspective,
        "target_piece_id": target_piece_id,
        "target_piece_title": name_of(target),
        "respect_reader_order": respect_reader_order,
        "could_know": could_know,
        "private_to_self": private_to_self,
        "may_suspect": may_suspect[:12],
        "reader_knows": reader_knows,
        "remains_private": remains_private,
        "shielded_piece_ids": sorted(set(shielded_piece_ids)),
        "future_piece_ids": sorted(set(future_piece_ids)),
    }


def _fallback_reply_text(
    perspective: str,
    target_piece: dict[str, Any],
    analysis: dict[str, Any],
    guidance: str,
) -> str:
    """Restrained deterministic reply sketch using strictly visible material."""
    visible_ids = {i["piece_id"] for i in analysis["could_know"] + analysis["private_to_self"]}
    lines: list[str] = []
    if target_piece["piece_id"] in visible_ids:
        questions = [s for s, _, _ in split_sentences_with_spans(target_piece.get("body") or "") if "?" in s]
        if questions:
            q = questions[0].strip()
            lines.append(f"I saw your question — \"{q}\"")
            lines.append("I started writing an answer twice and left most of it out.")
        else:
            snippet = ""
            spans = split_sentences_with_spans(target_piece.get("body") or "")
            if spans:
                snippet = spans[-1][0].strip()
            if snippet:
                lines.append(f"Your line stayed with me: \"{snippet[:100]}\"")
            lines.append("Things here are smaller and louder than they sound from far away.")
    else:
        lines.append("I do not have that message in front of me yet.")
        lines.append("Writing anyway before the silence gets stiff.")

    if analysis["private_to_self"]:
        lines.append("There is something I kept in my own notes instead of sending; maybe it shows in the pause.")
    if guidance.strip():
        lines.append(f"[Direction kept in mind: {guidance.strip()}]")
    lines.append(f"\n— {perspective}")
    return "\n\n".join(lines)


def draft_reply_in_voice(
    db: CompanionDB,
    llm: LocalLLMClient | None,
    target_piece_id: str,
    perspective: str,
    guidance: str = "",
) -> dict[str, Any]:
    """Generate a staged reply strictly outside the manuscript with zero epistemic leakage."""
    analysis = analyze_perspective(db, target_piece_id, perspective, respect_reader_order=True)
    target = db.get_piece(target_piece_id, include_tracks=True)
    if target is None:
        raise KeyError(f"Piece {target_piece_id} not found.")

    forbidden_ids = set(analysis["shielded_piece_ids"]) | set(analysis["future_piece_ids"])
    visible_context_parts: list[str] = []
    included_piece_ids: list[str] = []
    for item in analysis["could_know"] + analysis["private_to_self"]:
        pid = item["piece_id"]
        if pid in forbidden_ids:
            raise AssertionError(f"Epistemic leak prevented: attempted to include shielded piece {pid}")
        cite = item["citation"]
        tag = "[PRIVATE_SELF_ONLY]" if item.get("private_informs_behavior") else "[VISIBLE]"
        visible_context_parts.append(f"{tag} ({cite['form']}, {cite['piece_title']}): {cite['excerpt']}")
        included_piece_ids.append(pid)

    prompt_context = "\n".join(visible_context_parts[:14])
    # Final hard invariant check: none of the full shielded piece IDs may leak into prompt context.
    for fid in forbidden_ids:
        if "@" not in fid:
            assert fid not in prompt_context, f"Forbidden piece id leaked into prompt context: {fid}"

    system_prompt = (
        f"You are drafting an optional, restrained reply from the perspective of {perspective}. "
        "Stay grounded ONLY in the visible lines provided. Never reveal [PRIVATE_SELF_ONLY] notes "
        "as though the other person read them. Never claim facts outside the provided context. "
        "Avoid generic clichés or melodrama. Keep space for silence and ordinary detail."
    )
    user_prompt = (
        f"Accessible context for {perspective}:\n{prompt_context or '(No prior accessible messages.)'}\n\n"
        f"Optional author guidance: {guidance or 'Keep it brief and natural.'}\n"
        "Draft a possible reply strictly in voice."
    )

    if llm is None:
        gen = {
            "used_llm": False,
            "engine_mode": "fallback_deterministic",
            "model_id": None,
            "fallback_reason": "Local generation disabled in settings.",
            "text": None,
        }
    else:
        gen = llm.generate(system_prompt, user_prompt, max_tokens=280, temperature=0.55)

    post_gen_leak_checked = False
    post_gen_leak_blocked = False
    if gen["used_llm"] and gen["text"]:
        post_gen_leak_checked = True
        _tok_re = re.compile(r"[^\W\d_]{6,}", re.UNICODE)
        _common_ignore = frozenset({
            "before", "during", "around", "behind", "through", "between", "without",
            "another", "something", "nothing", "always", "already", "though", "should",
            "would", "could", "really", "little", "matter", "because", "please",
            "evening", "morning", "people", "letter", "second", "moment", "toward",
        })
        allowed_tokens = {
            t.lower() for t in _tok_re.findall(f"{prompt_context}\n{target.get('body') or ''}")
        }
        draft_tokens = {t.lower() for t in _tok_re.findall(gen["text"])}
        seen_forbidden_base: set[str] = set()
        forbidden_bases: list[str] = []
        for fid in forbidden_ids:
            base_pid = fid.split("@", 1)[0]
            if base_pid in seen_forbidden_base:
                continue
            seen_forbidden_base.add(base_pid)
            forbidden_bases.append(base_pid)
        pieces_by_id = {p["piece_id"]: p for p in db.list_pieces(include_inactive=True)} if forbidden_bases else {}
        for base_pid in forbidden_bases:
            f_piece = pieces_by_id.get(base_pid)
            if not f_piece:
                continue
            f_tokens = {
                t.lower()
                for t in _tok_re.findall(f_piece.get("body") or "")
                if t.lower() not in _common_ignore and t.lower() not in allowed_tokens
            }
            if len(f_tokens & draft_tokens) >= 2:
                post_gen_leak_blocked = True
                break

        if post_gen_leak_blocked:
            draft_body = _fallback_reply_text(perspective, target, analysis, guidance)
            gen["used_llm"] = False
            gen["engine_mode"] = "fallback_deterministic"
            gen["model_id"] = None
            gen["fallback_reason"] = "Local model output failed post-generation epistemic privacy guard; used deterministic fallback."
        else:
            draft_body = gen["text"]
    else:
        draft_body = _fallback_reply_text(perspective, target, analysis, guidance)

    audit = {
        "perspective": perspective,
        "included_piece_ids": sorted(set(included_piece_ids)),
        "shielded_piece_ids": analysis["shielded_piece_ids"],
        "future_piece_ids": analysis["future_piece_ids"],
        "zero_leak_verified": not bool(set(included_piece_ids) & forbidden_ids) and (not post_gen_leak_blocked),
        "post_gen_leak_checked": post_gen_leak_checked,
        "post_gen_leak_blocked": post_gen_leak_blocked,
    }
    draft_id = new_id("rpl")
    now = utc_now()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO reply_drafts(
                draft_id, target_piece_id, perspective, draft_body,
                engine_mode, model_id, fallback_reason, epistemic_audit_json,
                status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'staged', ?)
            """,
            (
                draft_id,
                target_piece_id,
                perspective,
                draft_body,
                gen["engine_mode"],
                gen["model_id"],
                gen["fallback_reason"],
                json.dumps(audit),
                now,
            ),
        )
    return {
        "draft_id": draft_id,
        "target_piece_id": target_piece_id,
        "perspective": perspective,
        "draft_body": draft_body,
        "engine_mode": gen["engine_mode"],
        "model_id": gen["model_id"],
        "fallback_reason": gen["fallback_reason"],
        "epistemic_audit": audit,
        "status": "staged",
        "created_at": now,
    }


def list_reply_drafts(db: CompanionDB, target_piece_id: str | None = None) -> list[dict[str, Any]]:
    with db.read() as conn:
        if target_piece_id:
            rows = conn.execute(
                "SELECT * FROM reply_drafts WHERE target_piece_id=? ORDER BY created_at DESC",
                (target_piece_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM reply_drafts ORDER BY created_at DESC").fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["epistemic_audit"] = json.loads(item["epistemic_audit_json"])
        out.append(item)
    return out
