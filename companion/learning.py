"""Observable, scoped, and reversible revision learning with weak-edit and machine-origin filtering."""

from __future__ import annotations

import difflib
import json
import re
from typing import Any

from .config import MAX_EXAMPLES_PER_RULE, MAX_PREFERENCE_RULES
from .db import CompanionDB, new_id, utc_now
from .multilingual import detect_scripts

_EXPLANATORY_RE = re.compile(
    r"\b(because|the reason|which meant|i only meant|to explain|i suppose|in other words|"
    r"simply put|that is why|that's why|so you know|what i mean is|meaning that|as you know|"
    r"i wanted you to understand|i was trying to say)\b",
    re.IGNORECASE,
)
_CERTAINTY_RE = re.compile(
    r"\b(definitely|undoubtedly|proves|for certain|certainly|without a doubt|beyond doubt|clearly proved)\b",
    re.IGNORECASE,
)
_ABSTRACT_FEELING_RE = re.compile(
    r"\b(sad|sadness|lonely|loneliness|anxious|anxiety|guilty|guilt|afraid|fear|nostalgic|nostalgia|"
    r"overwhelmed|heartbroken|conflicted|emotional|upset|frustrated)\b",
    re.IGNORECASE,
)
_CONCRETE_DETAIL_RE = re.compile(
    r"\b(\d{1,2}:\d{2}|\d+\s*(?:minutes?|hours?|days?|years?|steps?|rupees?|cents?|meters?)|"
    r"kettle|spoon|gate|latch|receipt|coin|dust|window|stairs|bulb|fan|tea|rain|sleeve|pocket|wall|door|key)\b",
    re.IGNORECASE,
)

_FEATURE_DESCRIPTIONS = {
    "cut_explanations": "You tend to cut explanatory or justificatory clauses here, leaving the observation bare.",
    "keep_explicit_reflection": "You tend to keep or add explicit explanation and reflection in this voice/form.",
    "compress_to_restraint": "You tend to trim length and trailing summaries toward quieter restraint.",
    "preserve_ambiguity": "You tend to remove overly certain proof language so meaning stays open.",
    "sharpen_concrete_detail": "You tend to trade abstract emotion labels for concrete sensory or practical details.",
    "preserve_multilingual_mix": "You tend to keep or introduce mixed scripts and code-switched phrasing.",
}

_WEAK_EDIT_RATIO_MAX_CHARS = 3


def _norm_scope_correspondent(piece: dict[str, Any]) -> str:
    raw = (piece.get("viewpoint") or piece.get("displayed_sender") or "unattributed").strip()
    return raw.lower() if raw else "unattributed"


def _edit_distance_small(a: str, b: str, limit: int = 3) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    if a == b:
        return 0
    dp = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev = dp[0]
        dp[0] = i
        best = dp[0]
        for j, cb in enumerate(b, 1):
            cur = dp[j]
            cost = 0 if ca == cb else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = cur
            if dp[j] < best:
                best = dp[j]
        if best > limit:
            return limit + 1
    return dp[-1]


def _extract_removed_and_added_text(before: str, after: str) -> tuple[list[str], list[str]]:
    b_lines = before.splitlines()
    a_lines = after.splitlines()
    matcher = difflib.SequenceMatcher(a=b_lines, b=a_lines)
    removed: list[str] = []
    added: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in {"delete", "replace"}:
            removed.extend(b_lines[i1:i2])
        if tag in {"insert", "replace"}:
            added.extend(a_lines[j1:j2])
    return removed, added


def analyze_checkpoint_diff(
    before_text: str,
    after_text: str,
    piece: dict[str, Any],
    is_machine_origin: bool = False,
) -> list[dict[str, Any]]:
    """Classify human revision deltas into scoped learning evidence, filtering noise and machine drafts."""
    if is_machine_origin or before_text == after_text:
        return []

    b_words = before_text.split()
    a_words = after_text.split()
    correspondent = _norm_scope_correspondent(piece)
    form = piece.get("form") or "prose"

    # Weak-edit check: pure punctuation/whitespace or tiny single-token typo correction.
    b_strip = re.sub(r"\s+", " ", before_text).strip()
    a_strip = re.sub(r"\s+", " ", after_text).strip()
    b_alpha = re.sub(r"[^\w]+", "", b_strip.lower())
    a_alpha = re.sub(r"[^\w]+", "", a_strip.lower())
    if b_alpha == a_alpha:
        return [
            {
                "feature_key": "minor_punctuation_or_spacing",
                "scope_correspondent": correspondent,
                "scope_form": form,
                "signal_value": 0.0,
                "weight": 0.0,
                "evidence_kind": "weak_punctuation_or_spacing",
                "before_excerpt": b_strip[:120],
                "after_excerpt": a_strip[:120],
                "is_weak": True,
                "is_machine_origin": False,
            }
        ]

    # Single word typo check via token diff.
    tok_matcher = difflib.SequenceMatcher(a=b_words, b=a_words)
    changed_ops = [op for op in tok_matcher.get_opcodes() if op[0] != "equal"]
    if len(changed_ops) == 1:
        tag, i1, i2, j1, j2 = changed_ops[0]
        if tag == "replace" and (i2 - i1) == 1 and (j2 - j1) == 1:
            old_tok = b_words[i1]
            new_tok = a_words[j1]
            if _edit_distance_small(old_tok.lower(), new_tok.lower(), limit=_WEAK_EDIT_RATIO_MAX_CHARS - 1) <= 2:
                return [
                    {
                        "feature_key": "minor_spelling_fix",
                        "scope_correspondent": correspondent,
                        "scope_form": form,
                        "signal_value": 0.0,
                        "weight": 0.0,
                        "evidence_kind": "weak_spelling_fix",
                        "before_excerpt": old_tok,
                        "after_excerpt": new_tok,
                        "is_weak": True,
                        "is_machine_origin": False,
                    }
                ]

    removed_lines, added_lines = _extract_removed_and_added_text(before_text, after_text)
    removed_text = "\n".join(removed_lines)
    added_text = "\n".join(added_lines)

    # Also compute token-level removed/added spans for inline clause edits on a single line.
    removed_inline_parts: list[str] = []
    added_inline_parts: list[str] = []
    for tag, i1, i2, j1, j2 in changed_ops:
        if tag in {"delete", "replace"}:
            removed_inline_parts.append(" ".join(b_words[i1:i2]))
        if tag in {"insert", "replace"}:
            added_inline_parts.append(" ".join(a_words[j1:j2]))
    removed_all = removed_inline_parts[0] if len(removed_inline_parts) == 1 else " | ".join(removed_inline_parts)
    added_all = added_inline_parts[0] if len(added_inline_parts) == 1 else " | ".join(added_inline_parts)

    events: list[dict[str, Any]] = []

    b_expl = len(_EXPLANATORY_RE.findall(before_text))
    a_expl = len(_EXPLANATORY_RE.findall(after_text))
    if b_expl > a_expl and len(a_words) >= 3:
        events.append(
            {
                "feature_key": "cut_explanations",
                "scope_correspondent": correspondent,
                "scope_form": form,
                "signal_value": 1.0,
                "weight": 1.0,
                "evidence_kind": "removed_explanatory_clause",
                "before_excerpt": (removed_all or removed_text)[:160],
                "after_excerpt": (added_all or added_text or "(kept core line)")[:160],
                "is_weak": False,
                "is_machine_origin": False,
            }
        )
    elif a_expl > b_expl and len(added_all.split()) >= 5:
        events.append(
            {
                "feature_key": "keep_explicit_reflection",
                "scope_correspondent": correspondent,
                "scope_form": form,
                "signal_value": 1.0,
                "weight": 1.0,
                "evidence_kind": "added_explicit_explanation",
                "before_excerpt": (removed_all or removed_text)[:160],
                "after_excerpt": (added_all or added_text)[:160],
                "is_weak": False,
                "is_machine_origin": False,
            }
        )

    b_cert = len(_CERTAINTY_RE.findall(before_text))
    a_cert = len(_CERTAINTY_RE.findall(after_text))
    if b_cert > a_cert:
        events.append(
            {
                "feature_key": "preserve_ambiguity",
                "scope_correspondent": correspondent,
                "scope_form": form,
                "signal_value": 1.0,
                "weight": 1.0,
                "evidence_kind": "removed_overcertain_language",
                "before_excerpt": (removed_all or removed_text)[:160],
                "after_excerpt": (added_all or added_text)[:160],
                "is_weak": False,
                "is_machine_origin": False,
            }
        )

    b_abs = len(_ABSTRACT_FEELING_RE.findall(before_text))
    a_abs = len(_ABSTRACT_FEELING_RE.findall(after_text))
    b_conc = len(_CONCRETE_DETAIL_RE.findall(before_text))
    a_conc = len(_CONCRETE_DETAIL_RE.findall(after_text))
    if a_conc > b_conc and a_abs <= b_abs and len(added_all.split()) >= 2:
        events.append(
            {
                "feature_key": "sharpen_concrete_detail",
                "scope_correspondent": correspondent,
                "scope_form": form,
                "signal_value": 1.0,
                "weight": 1.0,
                "evidence_kind": "replaced_abstraction_with_concrete_detail",
                "before_excerpt": (removed_all or removed_text)[:160],
                "after_excerpt": (added_all or added_text)[:160],
                "is_weak": False,
                "is_machine_origin": False,
            }
        )

    b_scripts = set(detect_scripts(before_text))
    a_scripts = set(detect_scripts(after_text))
    if len(a_scripts) > len(b_scripts) and len(a_scripts) >= 2:
        events.append(
            {
                "feature_key": "preserve_multilingual_mix",
                "scope_correspondent": correspondent,
                "scope_form": form,
                "signal_value": 1.0,
                "weight": 1.0,
                "evidence_kind": "introduced_mixed_script",
                "before_excerpt": (removed_all or removed_text)[:160],
                "after_excerpt": (added_all or added_text)[:160],
                "is_weak": False,
                "is_machine_origin": False,
            }
        )

    word_drop = len(b_words) - len(a_words)
    if not events and len(b_words) >= 10 and word_drop >= 5 and word_drop / max(len(b_words), 1) >= 0.15:
        events.append(
            {
                "feature_key": "compress_to_restraint",
                "scope_correspondent": correspondent,
                "scope_form": form,
                "signal_value": 1.0,
                "weight": 1.0,
                "evidence_kind": "substantive_compression",
                "before_excerpt": (removed_all or removed_text)[:160],
                "after_excerpt": (added_all or added_text or "(trimmed)")[:160],
                "is_weak": False,
                "is_machine_origin": False,
            }
        )

    if not events:
        # Small single deletion (< 4 words) or uncategorized tiny edit is recorded strictly as weak evidence.
        events.append(
            {
                "feature_key": "minor_edit",
                "scope_correspondent": correspondent,
                "scope_form": form,
                "signal_value": 0.0,
                "weight": 0.0,
                "evidence_kind": "weak_small_edit",
                "before_excerpt": (removed_all or removed_text)[:120],
                "after_excerpt": (added_all or added_text)[:120],
                "is_weak": True,
                "is_machine_origin": False,
            }
        )
    return events


def record_checkpoint_evidence(
    db: CompanionDB,
    piece_id: str,
    from_rev: dict[str, Any] | None,
    to_rev: dict[str, Any],
) -> dict[str, Any]:
    """Record revision learning signals from a deliberate checkpoint and refresh preference rules."""
    if from_rev is None or to_rev.get("is_machine_origin"):
        return {"recorded": [], "tentative_inference": None}
    piece = db.get_piece(piece_id, include_tracks=False)
    if piece is None:
        return {"recorded": [], "tentative_inference": None}

    events = analyze_checkpoint_diff(
        from_rev.get("body") or "",
        to_rev.get("body") or "",
        piece,
        is_machine_origin=bool(to_rev.get("is_machine_origin")),
    )
    now = utc_now()
    recorded: list[dict[str, Any]] = []
    with db.transaction() as conn:
        for ev in events:
            ev_id = new_id("ev")
            conn.execute(
                """
                INSERT INTO learning_evidence(
                    evidence_id, piece_id, from_revision_id, to_revision_id,
                    feature_key, scope_correspondent, scope_form,
                    signal_value, weight, evidence_kind, before_excerpt,
                    after_excerpt, is_weak, is_machine_origin, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    ev_id,
                    piece_id,
                    from_rev.get("revision_id"),
                    to_rev.get("revision_id"),
                    ev["feature_key"],
                    ev["scope_correspondent"],
                    ev["scope_form"],
                    ev["signal_value"],
                    ev["weight"],
                    ev["evidence_kind"],
                    ev["before_excerpt"],
                    ev["after_excerpt"],
                    1 if ev["is_weak"] else 0,
                    1 if ev["is_machine_origin"] else 0,
                    now,
                ),
            )
            recorded.append({"evidence_id": ev_id, **ev})

    rules = recompute_preferences(db)
    # Surface AT MOST ONE tentative inference when an updated strong feature reaches confidence >= 0.50.
    strong_keys = {(ev["feature_key"], ev["scope_correspondent"], ev["scope_form"]) for ev in events if not ev["is_weak"]}
    tentative: dict[str, Any] | None = None
    for rule in rules:
        key = (rule["feature_key"], rule["scope_correspondent"], rule["scope_form"])
        if key in strong_keys and rule["status"] in {"tentative", "confirmed", "narrowed"} and rule["confidence"] >= 0.50:
            tentative = rule
            break
    return {"recorded": recorded, "tentative_inference": tentative}


def recompute_preferences(db: CompanionDB) -> list[dict[str, Any]]:
    """Rebuild bounded preference rules deterministically from active, strong, human evidence."""
    with db.read() as conn:
        existing_rows = conn.execute("SELECT * FROM preference_rules").fetchall()
        ev_rows = conn.execute(
            """
            SELECT * FROM learning_evidence
            WHERE active=1 AND is_weak=0 AND is_machine_origin=0
            ORDER BY created_at ASC, rowid ASC
            """
        ).fetchall()

    existing_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in existing_rows:
        d = dict(row)
        existing_by_key[(d["feature_key"], d["scope_correspondent"], d["scope_form"])] = d

    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in ev_rows:
        d = dict(row)
        key = (d["feature_key"], d["scope_correspondent"], d["scope_form"])
        grouped.setdefault(key, []).append(d)

    now = utc_now()
    # Keep explicitly erased or contradicted rules if they carry snapshots, while removing stale unbacked rules.
    next_rules: list[dict[str, Any]] = []
    processed_keys: set[tuple[str, str, str]] = set()

    for key, items in list(grouped.items())[:MAX_PREFERENCE_RULES]:
        processed_keys.add(key)
        feature_key, scope_corr, scope_form = key
        prev = existing_by_key.get(key)
        if prev and prev["status"] == "erased":
            continue
        pos = [x for x in items if x["signal_value"] > 0]
        neg = [x for x in items if x["signal_value"] < 0]
        net = sum(x["signal_value"] * x["weight"] for x in items)
        total_w = sum(abs(x["weight"]) for x in items) or 1.0
        direction = max(-1.0, min(1.0, net / total_w))
        strong_count = len(pos) if direction >= 0 else len(neg)
        confidence = round(min(0.95, 0.25 * max(0, strong_count)), 3)
        status = prev["status"] if (prev and prev["status"] in {"confirmed", "narrowed", "contradicted"}) else "tentative"
        if prev and prev["status"] == "contradicted":
            direction = -0.5 if net >= 0 else direction

        examples = [
            {
                "evidence_id": x["evidence_id"],
                "piece_id": x["piece_id"],
                "before_excerpt": x["before_excerpt"],
                "after_excerpt": x["after_excerpt"],
                "kind": x["evidence_kind"],
            }
            for x in (pos if direction >= 0 else neg)[-MAX_EXAMPLES_PER_RULE:]
        ]
        counterexamples = [
            {
                "evidence_id": x["evidence_id"],
                "piece_id": x["piece_id"],
                "before_excerpt": x["before_excerpt"],
                "after_excerpt": x["after_excerpt"],
                "kind": x["evidence_kind"],
            }
            for x in (neg if direction >= 0 else pos)[-MAX_EXAMPLES_PER_RULE:]
        ]
        rule_id = prev["rule_id"] if prev else new_id("pref")
        desc = _FEATURE_DESCRIPTIONS.get(feature_key, f"Revision tendency: {feature_key.replace('_', ' ')}")
        earlier_snap = json.loads(prev["earlier_voice_snapshot_json"]) if prev else []
        created_at = prev["created_at"] if prev else now
        next_rules.append(
            {
                "rule_id": rule_id,
                "feature_key": feature_key,
                "scope_correspondent": scope_corr,
                "scope_form": scope_form,
                "direction": round(direction, 3),
                "confidence": confidence,
                "status": status,
                "description": f"{desc} (Scope: {scope_corr} / {scope_form})",
                "supporting_examples_json": json.dumps(examples),
                "counterexamples_json": json.dumps(counterexamples),
                "earlier_voice_snapshot_json": json.dumps(earlier_snap),
                "created_at": created_at,
                "updated_at": now,
            }
        )

    # Preserve erased/contradicted rules even if active evidence dropped to zero.
    with db.transaction() as conn:
        for key, prev in existing_by_key.items():
            if key not in processed_keys:
                if prev["status"] in {"erased", "contradicted"} and prev["earlier_voice_snapshot_json"] != "[]":
                    continue
                conn.execute("DELETE FROM preference_rules WHERE rule_id=?", (prev["rule_id"],))
        for r in next_rules:
            conn.execute(
                """
                INSERT INTO preference_rules(
                    rule_id, feature_key, scope_correspondent, scope_form,
                    direction, confidence, status, description,
                    supporting_examples_json, counterexamples_json,
                    earlier_voice_snapshot_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(rule_id) DO UPDATE SET
                    direction=excluded.direction,
                    confidence=excluded.confidence,
                    status=excluded.status,
                    description=excluded.description,
                    supporting_examples_json=excluded.supporting_examples_json,
                    counterexamples_json=excluded.counterexamples_json,
                    earlier_voice_snapshot_json=excluded.earlier_voice_snapshot_json,
                    updated_at=excluded.updated_at
                """,
                (
                    r["rule_id"],
                    r["feature_key"],
                    r["scope_correspondent"],
                    r["scope_form"],
                    r["direction"],
                    r["confidence"],
                    r["status"],
                    r["description"],
                    r["supporting_examples_json"],
                    r["counterexamples_json"],
                    r["earlier_voice_snapshot_json"],
                    r["created_at"],
                    r["updated_at"],
                ),
            )
    return list_preferences(db)


def _rules(db: CompanionDB) -> list[dict[str, Any]]:
    """The rules as they are stored, for reading only: everybody is given the same ones."""

    def load() -> list[dict[str, Any]]:
        with db.read() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM preference_rules ORDER BY confidence DESC, updated_at DESC")]

    return db.kept("preferences", load)


def list_preferences(db: CompanionDB) -> list[dict[str, Any]]:
    return [
        {
            **rule,
            "supporting_examples": json.loads(rule["supporting_examples_json"]),
            "counterexamples": json.loads(rule["counterexamples_json"]),
            "earlier_voice_snapshot": json.loads(rule["earlier_voice_snapshot_json"] or "[]"),
        }
        for rule in _rules(db)
    ]


def deactivate_evidence(db: CompanionDB, evidence_id: str) -> list[dict[str, Any]]:
    with db.transaction() as conn:
        conn.execute("UPDATE learning_evidence SET active=0 WHERE evidence_id=?", (evidence_id,))
    return recompute_preferences(db)


def deactivate_piece_evidence(db: CompanionDB, piece_id: str) -> list[dict[str, Any]]:
    with db.transaction() as conn:
        conn.execute("UPDATE learning_evidence SET active=0 WHERE piece_id=?", (piece_id,))
    return recompute_preferences(db)


def apply_preference_action(
    db: CompanionDB,
    rule_id: str,
    action: str,
    note: str = "",
    scope_correspondent: str | None = None,
    scope_form: str | None = None,
) -> dict[str, Any]:
    """Handle explicit user actions: confirm, narrow, contradict, undo, erase."""
    now = utc_now()
    with db.transaction() as conn:
        row = conn.execute("SELECT * FROM preference_rules WHERE rule_id=?", (rule_id,)).fetchone()
        if row is None:
            raise KeyError(f"Preference rule {rule_id} not found.")
        rule = dict(row)
        if action == "confirm":
            conn.execute("UPDATE preference_rules SET status='confirmed', updated_at=? WHERE rule_id=?", (now, rule_id))
        elif action == "narrow":
            new_corr = (scope_correspondent or rule["scope_correspondent"]).strip().lower()
            new_form = (scope_form or rule["scope_form"]).strip().lower()
            conn.execute(
                """
                UPDATE preference_rules
                SET status='narrowed', scope_correspondent=?, scope_form=?, updated_at=?
                WHERE rule_id=?
                """,
                (new_corr, new_form, now, rule_id),
            )
            conn.execute(
                """
                UPDATE learning_evidence
                SET scope_correspondent=?, scope_form=?
                WHERE feature_key=? AND scope_correspondent=? AND scope_form=?
                """,
                (new_corr, new_form, rule["feature_key"], rule["scope_correspondent"], rule["scope_form"]),
            )
        elif action == "contradict":
            # Preserve the earlier voice snapshot instead of silently overwriting history.
            snaps = json.loads(rule["earlier_voice_snapshot_json"] or "[]")
            snaps.append(
                {
                    "recorded_at": now,
                    "previous_direction": rule["direction"],
                    "previous_confidence": rule["confidence"],
                    "note": note or "Author marked counterexample.",
                }
            )
            ev_id = new_id("ev")
            conn.execute(
                """
                INSERT INTO learning_evidence(
                    evidence_id, piece_id, from_revision_id, to_revision_id,
                    feature_key, scope_correspondent, scope_form,
                    signal_value, weight, evidence_kind, before_excerpt,
                    after_excerpt, is_weak, is_machine_origin, active, created_at
                ) VALUES (?, 'author_feedback', NULL, NULL, ?, ?, ?, -1.0, 2.0, 'author_contradiction', '', ?, 0, 0, 1, ?)
                """,
                (ev_id, rule["feature_key"], rule["scope_correspondent"], rule["scope_form"], note[:160], now),
            )
            conn.execute(
                """
                UPDATE preference_rules
                SET status='contradicted', earlier_voice_snapshot_json=?, updated_at=?
                WHERE rule_id=?
                """,
                (json.dumps(snaps), now, rule_id),
            )
        elif action == "undo":
            latest = conn.execute(
                """
                SELECT evidence_id FROM learning_evidence
                WHERE feature_key=? AND scope_correspondent=? AND scope_form=? AND active=1
                ORDER BY created_at DESC, rowid DESC LIMIT 1
                """,
                (rule["feature_key"], rule["scope_correspondent"], rule["scope_form"]),
            ).fetchone()
            if latest:
                conn.execute("UPDATE learning_evidence SET active=0 WHERE evidence_id=?", (latest["evidence_id"],))
        elif action == "erase":
            conn.execute("UPDATE preference_rules SET status='erased', confidence=0.0, updated_at=? WHERE rule_id=?", (now, rule_id))
            conn.execute(
                """
                UPDATE learning_evidence SET active=0
                WHERE feature_key=? AND scope_correspondent=? AND scope_form=?
                """,
                (rule["feature_key"], rule["scope_correspondent"], rule["scope_form"]),
            )
        else:
            raise ValueError(f"Unsupported preference action: {action}")

    recompute_preferences(db)
    prefs = list_preferences(db)
    updated = next((p for p in prefs if p["rule_id"] == rule_id), None)
    return {"action": action, "rule": updated, "all_rules": prefs}


def score_candidate_with_preferences(
    db: CompanionDB,
    piece: dict[str, Any],
    candidate_style_tags: set[str],
    force_disabled: bool = False,
) -> dict[str, Any]:
    """Compute bounded, strictly scoped personalization delta for a suggestion candidate.

    Scope isolation invariant:
    Rules only apply when BOTH scope_correspondent AND scope_form match the current piece.
    """
    settings = db.get_settings()
    enabled = bool(settings.get("personalization_enabled", True)) and not force_disabled
    if not enabled:
        return {"personalization_enabled": False, "delta": 0.0, "applied_rules": []}

    corr = _norm_scope_correspondent(piece)
    form = (piece.get("form") or "prose").lower()
    delta = 0.0
    applied: list[dict[str, Any]] = []

    for rule in _rules(db):
        if rule["status"] not in {"tentative", "confirmed", "narrowed"}:
            continue
        if float(rule["confidence"]) < 0.45:
            continue
        if rule["scope_correspondent"] != corr or rule["scope_form"] != form:
            continue
        fkey = rule["feature_key"]
        direction = float(rule["direction"])
        conf = float(rule["confidence"])
        step = 0.0
        reason = ""
        if fkey == "cut_explanations":
            if "restrained_cut" in candidate_style_tags:
                step = 0.18 * conf * direction
                reason = "Matches preference for cutting explanations in this voice/form."
            elif "verbose_addition" in candidate_style_tags:
                step = -0.14 * conf * direction
                reason = "Penalized because this voice/form trims explanatory additions."
        elif fkey == "keep_explicit_reflection":
            if "explicit_reflection" in candidate_style_tags or "verbose_addition" in candidate_style_tags:
                step = 0.18 * conf * direction
                reason = "Matches preference for keeping explicit reflection in this voice/form."
            elif "restrained_cut" in candidate_style_tags:
                step = -0.12 * conf * direction
                reason = "Penalized because this voice/form favors keeping reflection explicit."
        elif fkey == "compress_to_restraint":
            if "restrained_cut" in candidate_style_tags:
                step = 0.15 * conf * direction
                reason = "Matches tendency toward shorter restrained beats."
        elif fkey == "preserve_ambiguity":
            if "open_unexplained" in candidate_style_tags:
                step = 0.16 * conf * direction
                reason = "Matches preference to leave clues unexplained."
        elif fkey == "sharpen_concrete_detail":
            if "concrete_detail" in candidate_style_tags:
                step = 0.15 * conf * direction
                reason = "Matches preference for concrete physical/practical details."
        elif fkey == "preserve_multilingual_mix":
            if "multilingual_echo" in candidate_style_tags:
                step = 0.14 * conf * direction
                reason = "Matches preference for keeping mixed scripts."

        if abs(step) > 1e-6:
            delta += step
            applied.append(
                {
                    "rule_id": rule["rule_id"],
                    "feature_key": fkey,
                    "scope": f"{corr} / {form}",
                    "confidence": conf,
                    "delta": round(step, 4),
                    "reason": reason,
                }
            )

    delta = max(-0.25, min(0.25, delta))
    return {
        "personalization_enabled": True,
        "delta": round(delta, 4),
        "applied_rules": applied,
    }


def extract_wording_features(text: str) -> dict[str, Any]:
    """Extract interpretable surface/rhetorical signals directly from raw untagged prose."""
    raw = text or ""
    words = raw.split()
    wc = len(words)
    sentences = [s.strip() for s in re.split(r"[.!?।\u06D4\n]+", raw) if s.strip()]
    sc = max(len(sentences), 1 if wc else 0)
    avg_sw = round(wc / sc, 2) if sc else 0.0
    expl = len(_EXPLANATORY_RE.findall(raw))
    cert = len(_CERTAINTY_RE.findall(raw))
    abst = len(_ABSTRACT_FEELING_RE.findall(raw))
    conc = len(_CONCRETE_DETAIL_RE.findall(raw))
    scripts = detect_scripts(raw)
    has_fragments = bool(sc > 0 and avg_sw <= 7.0)

    traits: list[str] = []
    if expl > 0:
        traits.append(f"{expl} explanatory clause{'s' if expl != 1 else ''}")
    if cert > 0:
        traits.append(f"{cert} certainty marker{'s' if cert != 1 else ''}")
    if conc > 0:
        traits.append(f"{conc} concrete detail{'s' if conc != 1 else ''}")
    if abst > 0:
        traits.append(f"{abst} abstract emotion word{'s' if abst != 1 else ''}")
    if len(scripts) >= 2:
        traits.append(f"mixed scripts ({'/'.join(scripts)})")
    if has_fragments and wc > 0:
        traits.append("short/restrained phrasing")
    if not traits and wc > 0:
        traits.append("neutral plain phrasing")

    return {
        "word_count": wc,
        "sentence_count": sc,
        "avg_sentence_words": avg_sw,
        "explanatory_clause_count": expl,
        "certainty_marker_count": cert,
        "abstract_emotion_count": abst,
        "concrete_detail_count": conc,
        "scripts": scripts,
        "script_count": len(scripts),
        "has_fragments": has_fragments,
        "summary_traits": traits,
    }


def _derive_style_tags_from_raw(text: str) -> set[str]:
    feats = extract_wording_features(text)
    tags: set[str] = set()
    if feats["explanatory_clause_count"] > 0:
        tags.add("verbose_addition")
        tags.add("explicit_reflection")
    elif feats["word_count"] > 0 and feats["word_count"] <= 14:
        tags.add("restrained_cut")
    if feats["certainty_marker_count"] == 0 and feats["word_count"] > 0:
        tags.add("open_unexplained")
    if feats["concrete_detail_count"] > feats["abstract_emotion_count"]:
        tags.add("concrete_detail")
    if feats["script_count"] >= 2:
        tags.add("multilingual_echo")
    return tags


def compare_raw_wordings(
    db: CompanionDB,
    piece: dict[str, Any],
    wording_a: str,
    wording_b: str,
    force_disabled: bool = False,
) -> dict[str, Any]:
    """Compare two pasted raw wordings with zero pre-assigned labels under strict rule scoping."""
    settings = db.get_settings()
    enabled = bool(settings.get("personalization_enabled", True)) and not force_disabled
    corr = _norm_scope_correspondent(piece)
    form = (piece.get("form") or "prose").lower()
    fa = extract_wording_features(wording_a)
    fb = extract_wording_features(wording_b)

    base = 0.5
    delta_a = 0.0
    delta_b = 0.0
    applied_a: list[dict[str, Any]] = []
    applied_b: list[dict[str, Any]] = []

    if enabled:
        for rule in _rules(db):
            if rule["status"] not in {"tentative", "confirmed", "narrowed"}:
                continue
            if float(rule["confidence"]) < 0.45:
                continue
            if rule["scope_correspondent"] != corr or rule["scope_form"] != form:
                continue
            fkey = rule["feature_key"]
            direction = float(rule["direction"])
            conf = float(rule["confidence"])
            sa = sb = 0.0
            reason_a = reason_b = ""

            if fkey == "cut_explanations":
                diff_expl = fb["explanatory_clause_count"] - fa["explanatory_clause_count"]
                if diff_expl > 0:
                    sa, sb = 0.16 * conf * direction, -0.14 * conf * direction
                    reason_a = "Fewer explanatory clauses than the alternative."
                    reason_b = "More explanatory clauses than the alternative."
                elif diff_expl < 0:
                    sa, sb = -0.14 * conf * direction, 0.16 * conf * direction
                    reason_a = "More explanatory clauses than the alternative."
                    reason_b = "Fewer explanatory clauses than the alternative."
                elif fa["word_count"] and fb["word_count"]:
                    max_wc = max(fa["word_count"], fb["word_count"])
                    if (fb["word_count"] - fa["word_count"]) / max_wc >= 0.25:
                        sa, sb = 0.10 * conf * direction, -0.06 * conf * direction
                        reason_a = "More concise wording with no added explanation."
                        reason_b = "Longer wording in a voice that trims explanation."
                    elif (fa["word_count"] - fb["word_count"]) / max_wc >= 0.25:
                        sa, sb = -0.06 * conf * direction, 0.10 * conf * direction
                        reason_a = "Longer wording in a voice that trims explanation."
                        reason_b = "More concise wording with no added explanation."

            elif fkey == "keep_explicit_reflection":
                diff_expl = fa["explanatory_clause_count"] - fb["explanatory_clause_count"]
                if diff_expl > 0:
                    sa, sb = 0.16 * conf * direction, -0.12 * conf * direction
                    reason_a = "Keeps reflection explicit."
                    reason_b = "Trims explicit reflection preferred in this scope."
                elif diff_expl < 0:
                    sa, sb = -0.12 * conf * direction, 0.16 * conf * direction
                    reason_a = "Trims explicit reflection preferred in this scope."
                    reason_b = "Keeps reflection explicit."

            elif fkey == "compress_to_restraint":
                max_wc = max(fa["word_count"], fb["word_count"], 1)
                if (fb["word_count"] - fa["word_count"]) / max_wc >= 0.20:
                    sa, sb = 0.14 * conf * direction, -0.10 * conf * direction
                    reason_a = "Shorter, more restrained phrasing."
                    reason_b = "Longer phrasing than this voice favors."
                elif (fa["word_count"] - fb["word_count"]) / max_wc >= 0.20:
                    sa, sb = -0.10 * conf * direction, 0.14 * conf * direction
                    reason_a = "Longer phrasing than this voice favors."
                    reason_b = "Shorter, more restrained phrasing."

            elif fkey == "preserve_ambiguity":
                if fb["certainty_marker_count"] > fa["certainty_marker_count"]:
                    sa, sb = 0.15 * conf * direction, -0.12 * conf * direction
                    reason_a = "Leaves certainty more open."
                    reason_b = "Contains stronger certainty phrasing."
                elif fa["certainty_marker_count"] > fb["certainty_marker_count"]:
                    sa, sb = -0.12 * conf * direction, 0.15 * conf * direction
                    reason_a = "Contains stronger certainty phrasing."
                    reason_b = "Leaves certainty more open."

            elif fkey == "sharpen_concrete_detail":
                net_a = fa["concrete_detail_count"] - fa["abstract_emotion_count"]
                net_b = fb["concrete_detail_count"] - fb["abstract_emotion_count"]
                if net_a > net_b:
                    sa, sb = 0.14 * conf * direction, -0.08 * conf * direction
                    reason_a = "More concrete relative to abstract emotion labels."
                    reason_b = "More abstract than the alternative."
                elif net_b > net_a:
                    sa, sb = -0.08 * conf * direction, 0.14 * conf * direction
                    reason_a = "More abstract than the alternative."
                    reason_b = "More concrete relative to abstract emotion labels."

            elif fkey == "preserve_multilingual_mix":
                if fa["script_count"] > fb["script_count"] and fa["script_count"] >= 2:
                    sa, sb = 0.14 * conf * direction, -0.06 * conf * direction
                    reason_a = "Preserves mixed-script phrasing."
                    reason_b = "Uses a single script."
                elif fb["script_count"] > fa["script_count"] and fb["script_count"] >= 2:
                    sa, sb = -0.06 * conf * direction, 0.14 * conf * direction
                    reason_a = "Uses a single script."
                    reason_b = "Preserves mixed-script phrasing."

            if abs(sa) > 1e-6:
                delta_a += sa
                applied_a.append({"rule_id": rule["rule_id"], "feature_key": fkey, "confidence": conf, "delta": round(sa, 4), "reason": reason_a})
            if abs(sb) > 1e-6:
                delta_b += sb
                applied_b.append({"rule_id": rule["rule_id"], "feature_key": fkey, "confidence": conf, "delta": round(sb, 4), "reason": reason_b})

    delta_a = round(max(-0.25, min(0.25, delta_a)), 4)
    delta_b = round(max(-0.25, min(0.25, delta_b)), 4)
    score_a = round(base + delta_a, 4)
    score_b = round(base + delta_b, 4)

    if abs(score_a - score_b) < 1e-4:
        preferred = "tie"
        explanation = (
            "No scoped learned rules differentiated these two raw wordings."
            if enabled
            else "Personalization is disabled — both wordings receive the neutral baseline score."
        )
    elif score_a > score_b:
        preferred = "A"
        explanation = f"Wording A ranks ahead by {round(score_a - score_b, 4)} for scope ({corr} / {form}) based purely on extracted raw-text features."
    else:
        preferred = "B"
        explanation = f"Wording B ranks ahead by {round(score_b - score_a, 4)} for scope ({corr} / {form}) based purely on extracted raw-text features."

    return {
        "preferred": preferred,
        "margin": round(abs(score_a - score_b), 4),
        "scope": {"correspondent": corr, "form": form},
        "personalization_enabled": enabled,
        "explanation": explanation,
        "option_a": {
            "text": wording_a,
            "base_score": base,
            "personalization_delta": delta_a,
            "final_score": score_a,
            "features": fa,
            "applied_rules": applied_a,
        },
        "option_b": {
            "text": wording_b,
            "base_score": base,
            "personalization_delta": delta_b,
            "final_score": score_b,
            "features": fb,
            "applied_rules": applied_b,
        },
    }


def rank_unseen_candidates(
    db: CompanionDB,
    piece: dict[str, Any],
    candidates: list[dict[str, Any]],
    force_disabled: bool = False,
) -> list[dict[str, Any]]:
    """Rank arbitrary unseen editorial options with transparent before/after personalization math."""
    scored: list[dict[str, Any]] = []
    for cand in candidates:
        base_score = float(cand.get("base_score", 0.5))
        if cand.get("style_tags") is not None:
            tags = set(cand.get("style_tags") or [])
        elif cand.get("text"):
            tags = _derive_style_tags_from_raw(cand["text"])
        else:
            tags = set()
        pref = score_candidate_with_preferences(db, piece, tags, force_disabled=force_disabled)
        final_score = round(base_score + pref["delta"], 4)
        scored.append(
            {
                **cand,
                "derived_style_tags": sorted(tags),
                "base_score": round(base_score, 4),
                "personalization_delta": pref["delta"],
                "final_score": final_score,
                "applied_rules": pref["applied_rules"],
                "personalization_enabled": pref["personalization_enabled"],
            }
        )
    scored.sort(key=lambda c: (-c["final_score"], -c["base_score"], c.get("id", "")))
    return scored
