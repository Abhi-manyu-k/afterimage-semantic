"""Incremental extraction of verifiable claims, structural narrative facets, and cached embeddings."""

from __future__ import annotations

import json
import re
from typing import Any

from .db import CompanionDB, new_id, utc_now
from .embeddings import EmbeddingManager
from .multilingual import detect_scripts, split_sentences_with_spans, tokenize_multilingual, transliterate_to_latin_approx

# Domain-general narrative action cues (English + Hindi/Urdu/romanized markers).
_ACTION_BUCKETS: dict[str, tuple[str, ...]] = {
    "physical_latch_or_gesture": (
        "fold", "folded", "folding", "crease", "creased", "latch", "unfasten", "lock",
        "locked", "unlock", "bolt", "fasten", "unhook", "tuck", "tucked", "knot", "tie",
        "untie", "seal", "sealed", "zip", "zipped", "unplug", "tap", "tapped", "turn off",
        "switched off", "switch off", "rinse", "rinsed", "brew", "brewed", "pour", "poured",
        "unscrew", "unscrewed", "shove", "shoved", "count", "counted", "shut the",
        "close the", "check the", "slip into", "slip under",
        "ताला", "दरवाज़ा खुला", "दरवाज़ा बंद", "मोड़", "کنڈی", "چابی", "دروازہ",
    ),
    "time_or_clock_check": (
        "minutes", "minute", "hour", "hours", "clock", "midnight",
        "alarm", "schedule", "timetable", "seconds", "countdown", "timer",
        "o'clock",
        "समय", "घड़ी", "मिनट", "وقت", "گھڑی",
    ),
    "waiting_or_delay": (
        "wait", "waited", "waiting", "pause", "paused", "hesitate", "delay", "delayed",
        "linger", "lingered", "stay", "stayed", "platform", "bench", "postponed",
        "put off", "held back", "left it unread", "didn't open", "never opened",
        "इंतज़ार", "रुक", "रुका", "انتظار", "رک",
    ),
    "keeping_or_carrying": (
        "kept", "keep", "keeping", "carried", "carry", "saved", "save", "stored",
        "stashed", "drawer", "envelope", "tin", "box", "wallet", "notebook", "receipt",
        "ticket", "stub", "postcard", "coin", "ribbon", "bookmark", "folder", "archived",
        "सँभाल", "रखा", "रखी", "दराज", "سنبھال", "رکھا",
    ),
    "withholding_or_omission": (
        "never told", "didn't tell", "did not tell", "didn't send", "did not send",
        "left out", "omitted", "blank", "empty", "silence", "silent", "quiet", "unspoken",
        "crossed out", "deleted", "erased", "removed", "unanswered", "no reply",
        "stopped writing", "stopped asking", "didn't mention", "forgot to mention",
        "unsent", "missing", "gap", "couldn't say", "swallowed", "held it back",
        "चुप", "ख़ामोशी", "खामोशी", "नहीं भेजा", "छोड़ दिया", "خاموشی", "چپ", "ادھورا",
    ),
    "imagining_other_life": (
        "imagine", "imagined", "i imagine", "you must", "probably", "at least you",
        "must be easy", "must feel", "picture you", "envy", "if i had stayed",
        "if i had left", "maybe your", "sounds peaceful", "looks simple", "you always",
        "must have forgotten", "don't know how you", "suppose you",
        "शायद तुम", "तुम्हारे यहाँ", "लगता है तुम", "شاید تم", "تمہارے ہاں",
    ),
    "place_transformation": (
        "demolished", "torn down", "repainted", "renamed", "replaced", "closed down",
        "shut down", "boarded up", "no longer", "used to be", "new building", "tower",
        "concrete", "dug up", "cut down", "changed", "unrecognizable", "dust", "scaffolding",
        "eviction", "construction", "metro", "flyover",
        "बदल गया", "बदल गई", "टूट गया", "किराया", "निर्माण", "بدل گیا", "کرایہ", "تعمیر",
    ),
    "replaying_or_repeating": (
        "again", "twice", "repeat", "repeated", "replayed", "replay", "loop", "looped",
        "duplicate", "second time", "same track", "same song", "same line", "over and over",
        "every evening", "every sunday", "every night", "ritual", "habit", "still do",
        "बार-बार", "दोबारा", "फिर से", "हमेशा", "रोज़", "دوبارہ", "بار بار", "ہمیشہ",
    ),
    "leaving_or_returning": (
        "left", "leaving", "depart", "departure", "airport", "station", "train", "ferry",
        "flight", "suitcase", "pack", "packed", "unpack", "unpacked", "moving", "move",
        "return", "returning", "come back", "came back", "stay behind", "stayed behind",
        "छोड़", "लौट", "वापस", "सफ़र", "سفر", "واپس", "چھوڑ",
    ),
    "editing_or_cutting": (
        "crossed out", "rewrote", "rewrite", "draft", "version", "shortened", "cut",
        "trimmed", "replaced", "deleted", "edited", "earlier version", "changed the ending",
        "took out", "erased", "scratched out",
        "काट दिया", "मिटा दिया", "کاٹ دیا", "مٹا دیا",
    ),
    "financial_or_practical_burden": (
        "rent", "bill", "bills", "electricity", "power cut", "water", "tanker", "pipe",
        "leak", "plumbing", "repair", "queue", "form", "receipt", "fare", "cost", "budget",
        "salary", "debt", "hospital", "medicine", "pharmacy", "commute", "traffic", "heat",
        "humidity", "mold", "mould", "mosquito", "noise", "drain", "filter", "groceries",
        "बिजली", "पानी", "बिल", "किराया", "गर्मी", "دوا", "بجلی", "پانی", "بل", "کرایہ",
    ),
}

_CONTENT_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "have", "has", "had",
        "were", "was", "are", "but", "not", "you", "your", "yours", "she", "her",
        "hers", "him", "his", "they", "them", "their", "our", "out", "into", "over",
        "after", "before", "about", "would", "could", "should", "will", "just", "very",
        "some", "more", "most", "much", "many", "only", "even", "also", "then", "than",
        "when", "what", "where", "which", "while", "been", "being", "does", "did",
        "done", "like", "know", "said", "says", "think", "went", "come", "came",
        "make", "made", "take", "took", "still", "back", "here", "there", "today",
        "yesterday", "tomorrow", "because", "though", "always", "never", "maybe",
    }
)

_RITUAL_RE = re.compile(
    r"\b(used to|every (?:morning|evening|night|sunday|monday|friday|week|winter|summer)|always|habit|ritual|routine|still (?:do|does|keep|keeps|check|checks|walk|walks|make|makes|leave|leaves|fold|folds|pour|pours|count|counts|lock|locks|wait|waits|play|plays))\b|रोज़|हमेशा|ہمیشہ",
    re.IGNORECASE,
)
_ASSUMPTION_RE = re.compile(
    r"\b(i imagine|i picture|you must|probably|at least you|sounds (?:calm|easy|peaceful|simple)|must be (?:easy|nice|quiet)|you always|maybe you)\b|शायद तुम|तुम शायद|شاید تم",
    re.IGNORECASE,
)
_OMISSION_RE = re.compile(
    r"\b(never told|didn't tell|did not tell|didn't send|did not send|stopped (?:checking|writing|asking)|left out|crossed out|forgot to|didn't mention|unanswered|no reply|unsent)\b|नहीं भेजा|खामोशी|خاموشی",
    re.IGNORECASE,
)
_MEMORY_RE = re.compile(
    r"\b(remember|back then|used to be|no longer|changed|torn down|demolished|repainted|renamed|years ago|as kids|when we were)\b|याद|बदल गया|یاد|بدل گیا",
    re.IGNORECASE,
)
_CONSEQUENCE_RE = re.compile(
    r"\b(because|so i|since then|cost me|paid for|guilt|guilty|made me|left me|had to|ended up|consequence|price of)\b|इसलिए|اس لیے",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(1[4-9]\d{2}|20[0-2]\d)\b")
_HISTORICAL_CUE_RE = re.compile(
    r"\b(built in|founded in|century|treaty|independence|partition|archive|chronicled|recorded in|historical|municipality|gazette)\b",
    re.IGNORECASE,
)
_SIGNATURE_RE = re.compile(r"(?:^|\n)\s*(?:—|--|-)\s*[A-Za-z\u0900-\u097F\u0600-\u06FF][^\n]{0,36}\s*$")
_HEADER_RE = re.compile(r"(?:^|\n)\s*(?:From|To|Subject|Date|Sent)\s*:\s*[^\n]+", re.IGNORECASE)
_RECOLLECTION_RE = re.compile(
    r"\b(i remember|i recall|i still have|in my head|i swear|i think i saw|must have dreamed)\b",
    re.IGNORECASE,
)
_THIRD_PARTY_WITNESS_RE = re.compile(
    r"\b(handed me|verified|signed by|witnessed|clerk|neighbour|neighbor|postman|landlady|landlord|stationmaster|receptionist|bartender|pharmacist|courier|notary|receipt stamped|confirmed with|spoke directly to|met her|met him|saw her|saw him|argued with)\b",
    re.IGNORECASE,
)
_SELF_AUTHORSHIP_RE = re.compile(
    r"\b(wrote it myself|sent it to myself|my own handwriting|in my own hand|signed her name|signed his name|typed it from my own|drafted it under|fabricated the|i invented)\b",
    re.IGNORECASE,
)


_TIME_EXPR_RE = re.compile(
    r"\b\d{1,2}:\d{2}\b"
    r"|\b\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?)\b"
    r"|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+(?:minutes?|hours?|seconds?|o'clock|am|pm)\b"
    r"|\b(?:at|past|before|after|until)\s+(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b",
    re.IGNORECASE,
)
_NARRATIVE_ACTOR_RE = re.compile(
    r"\b(i|me|my|mine|we|us|our|you|your|he|him|his|she|her|they|them|their|"
    r"grandmother|grandfather|mother|father|sister|brother|waiter|landlord|clerk|advisor|friend|neighbour|neighbor)\b|"
    r"मैंने|हमने|तुम|तुम्हारे|मैं|हम|تم|میں|ہم",
    re.IGNORECASE,
)
_NOTICE_OR_CATALOGUE_RE = re.compile(
    r"\b(inventory list|catalogue|catalog|circular|tariff|flyer|pamphlet|newsletter|"
    r"discounted in bulk|listings|building notice|municipal circular|notice from the|"
    r"percent off|counter opens at|schedule listings|pruning on|"
    r"per unit|sold out|in stock|item no\.?|qty|sku|subtotal|price list)\b",
    re.IGNORECASE,
)


_EXPLANATORY_LINE_RE = re.compile(
    r"\b(because|the reason|which meant|i only meant|to explain|what i mean is|in other words|so you know)\b",
    re.IGNORECASE,
)


def _compile_action_matchers() -> tuple[tuple[str, tuple[str, ...], frozenset[str], re.Pattern[str] | None], ...]:
    compiled = []
    for bucket, cues in _ACTION_BUCKETS.items():
        phrases: list[str] = []
        words: list[str] = []
        for cue in cues:
            if " " in cue or any(ord(ch) > 127 for ch in cue):
                phrases.append(cue)
            else:
                words.append(cue)
        word_re = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b") if words else None
        compiled.append((bucket, tuple(phrases), frozenset(words), word_re))
    return tuple(compiled)


_ACTION_MATCHERS = _compile_action_matchers()


def _match_action_buckets(text: str) -> list[str]:
    lower = (text or "").lower()
    trans_tokens = {transliterate_to_latin_approx(tok) for tok in tokenize_multilingual(text)}
    matched: list[str] = []
    for bucket, phrases, word_set, word_re in _ACTION_MATCHERS:
        if any(cue in lower for cue in phrases):
            matched.append(bucket)
        elif word_re is not None and (word_re.search(lower) is not None or not word_set.isdisjoint(trans_tokens)):
            matched.append(bucket)
    if "time_or_clock_check" not in matched and _TIME_EXPR_RE.search(lower):
        matched.append("time_or_clock_check")
    return matched


def _extract_content_nouns(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokenize_multilingual(text):
        if len(tok) < 4 or tok in _CONTENT_STOPWORDS:
            continue
        if tok.isdigit():
            continue
        norm = transliterate_to_latin_approx(tok) or tok
        if norm in _CONTENT_STOPWORDS or len(norm) < 3:
            continue
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out[:64]


def _extract_internal_markers(piece: dict[str, Any]) -> list[str]:
    body = piece.get("body") or ""
    markers: list[str] = []
    if _HEADER_RE.search(body) or piece.get("subject"):
        markers.append("email_or_letter_header")
    if _SIGNATURE_RE.search(body) or piece.get("displayed_sender"):
        markers.append("signature_or_displayed_sender")
    if piece.get("written_time_label") or piece.get("received_time_label") or _YEAR_RE.search(body):
        markers.append("timestamp_or_date_string")
    if piece.get("form") == "playlist":
        markers.append("shared_or_attributed_playlist")
    if _RECOLLECTION_RE.search(body):
        markers.append("narrator_recollection")
    return markers


def _revision_delta_summary(db: CompanionDB, piece_id: str) -> dict[str, Any]:
    revs = [r for r in db.list_revisions(piece_id) if not r.get("is_machine_origin")]
    if len(revs) < 2:
        return {"human_revision_count": len(revs), "cut_words": 0, "removed_snippets": []}
    newest = revs[0]["body"] or ""
    oldest = revs[-1]["body"] or ""
    old_sents = [s for s, _, _ in split_sentences_with_spans(oldest)]
    new_sents_set = {s.strip() for s, _, _ in split_sentences_with_spans(newest)}
    removed = [s for s in old_sents if s.strip() and s.strip() not in new_sents_set]
    cut_words = max(0, len(oldest.split()) - len(newest.split()))
    return {
        "human_revision_count": len(revs),
        "cut_words": cut_words,
        "removed_snippets": removed[:5],
    }


# A connection still stands while the wording it was found in is the wording on the page.
_STANDS = """EXISTS (SELECT 1 FROM pieces p WHERE p.piece_id = {0}_piece_id AND p.current_revision_id = {0}_revision_id
             AND p.is_active = 1 AND p.epistemic_layer = 'manuscript')"""


class RecomputeEngine:
    """Keeps extracted claims, structural facets, embeddings, and stale-connection flags synchronized."""

    def __init__(self, db: CompanionDB, embeddings: EmbeddingManager):
        self.db = db
        self.embeddings = embeddings
        self._facets_cache: dict[str, dict[str, Any]] = {}
        self._facets_mark: tuple[int, str] | None = None

    def _invalidate_facets(self) -> None:
        self._facets_cache.clear()
        self._facets_mark = None

    def _sync_facets_mark(self) -> tuple[int, str]:
        mark = (self.db.kept.mark(), self.db.kept.born)
        if self._facets_mark != mark:
            self._facets_cache.clear()
            self._facets_mark = mark
        return mark

    def touch(self, piece_id: str) -> None:
        """The page has changed. What was worked out from its old words goes, and is worked out again when somebody asks for it,
        so that saving never costs more than writing the words down."""
        with self.db.transaction() as conn:
            for table in ("extracted_claims", "structural_facets", "embeddings"):
                conn.execute(f"DELETE FROM {table} WHERE piece_id=?", (piece_id,))
            conn.execute(
                f"""UPDATE connections_log SET status='stale', updated_at=? WHERE status NOT IN ('dismissed','stale')
                    AND ((source_piece_id=? AND NOT {_STANDS.format('source')}) OR (target_piece_id=? AND NOT {_STANDS.format('target')}))""",
                (utc_now(), piece_id, piece_id),
            )
        self._facets_cache.pop(piece_id, None)
        self._facets_mark = None
        self.embeddings.invalidate_idf()

    def touch_all(self) -> None:
        """The same for the whole book, after something that may have changed any of it."""
        with self.db.transaction() as conn:
            for table in ("extracted_claims", "structural_facets", "embeddings"):
                conn.execute(f"DELETE FROM {table}")
            conn.execute(
                f"""UPDATE connections_log SET status='stale', updated_at=? WHERE status NOT IN ('dismissed','stale')
                    AND NOT ({_STANDS.format('source')} AND {_STANDS.format('target')})""",
                (utc_now(),),
            )
        self._invalidate_facets()
        self.embeddings.invalidate_idf()

    @staticmethod
    def _mark_stale_in_tx(conn: Any, piece_id: str, valid_revision_id: str | None, now: str) -> int:
        if valid_revision_id is None:
            cur = conn.execute(
                """
                UPDATE connections_log
                SET status='stale', updated_at=?
                WHERE (source_piece_id=? OR target_piece_id=?) AND status NOT IN ('dismissed','stale')
                """,
                (now, piece_id, piece_id),
            )
        else:
            cur = conn.execute(
                """
                UPDATE connections_log
                SET status='stale', updated_at=?
                WHERE (
                    (source_piece_id=? AND source_revision_id!=?)
                    OR (target_piece_id=? AND target_revision_id!=?)
                ) AND status NOT IN ('dismissed','stale')
                """,
                (now, piece_id, valid_revision_id, piece_id, valid_revision_id),
            )
        return int(cur.rowcount or 0)

    def mark_connections_stale(self, piece_id: str, valid_revision_id: str | None) -> int:
        now = utc_now()
        with self.db.transaction() as conn:
            return self._mark_stale_in_tx(conn, piece_id, valid_revision_id, now)

    def clear_piece_derived(self, piece_id: str) -> None:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM extracted_claims WHERE piece_id=?", (piece_id,))
            conn.execute("DELETE FROM structural_facets WHERE piece_id=?", (piece_id,))
            self._mark_stale_in_tx(conn, piece_id, None, now)
        self._facets_cache.pop(piece_id, None)
        self._facets_mark = None
        self.embeddings.invalidate_idf()

    def recompute_piece(self, piece_id: str, _piece: dict[str, Any] | None = None) -> None:
        piece = _piece if _piece is not None else self.db.get_piece(piece_id, include_tracks=True)
        if piece is None or not piece.get("is_active") or piece.get("epistemic_layer") != "manuscript":
            self.clear_piece_derived(piece_id)
            return

        rid = piece.get("current_revision_id")
        if not rid:
            return
        body = piece.get("body") or ""
        speaker = piece.get("viewpoint") or piece.get("displayed_sender") or None
        visibility = (
            "private_only"
            if piece.get("form") == "note" or piece.get("delivery_status") in {"private_only", "unsent_draft", "lost"}
            else "correspondence_or_text"
        )
        now = utc_now()

        claims: list[dict[str, Any]] = []
        for sent, start, end in split_sentences_with_spans(body):
            assert body[start:end] == sent
            if "?" in sent:
                claims.append(
                    {
                        "claim_type": "question",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {"unanswered_candidate": True},
                    }
                )
            if _RITUAL_RE.search(sent):
                claims.append(
                    {
                        "claim_type": "ritual_or_habit",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {},
                    }
                )
            if _ASSUMPTION_RE.search(sent):
                claims.append(
                    {
                        "claim_type": "assumption_about_other",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {},
                    }
                )
            if _OMISSION_RE.search(sent):
                claims.append(
                    {
                        "claim_type": "silence_or_omission",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {},
                    }
                )
            if _MEMORY_RE.search(sent):
                claims.append(
                    {
                        "claim_type": "memory_or_change",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {"place_time_mode": piece.get("place_time_mode")},
                    }
                )
            if _CONSEQUENCE_RE.search(sent):
                claims.append(
                    {
                        "claim_type": "consequence",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {},
                    }
                )
            if _THIRD_PARTY_WITNESS_RE.search(sent):
                claims.append(
                    {
                        "claim_type": "corroboration_cue",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {},
                    }
                )
            if _SELF_AUTHORSHIP_RE.search(sent):
                claims.append(
                    {
                        "claim_type": "self_authorship_cue",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {},
                    }
                )
            if _HISTORICAL_CUE_RE.search(sent) or (
                piece.get("place_time_mode") == "historical_claim_needs_source" and _YEAR_RE.search(sent)
            ):
                claims.append(
                    {
                        "claim_type": "historical_claim",
                        "excerpt": sent,
                        "char_start": start,
                        "char_end": end,
                        "track_entry_id": None,
                        "detail": {"has_source": bool((piece.get("historical_source_note") or "").strip())},
                    }
                )

        # Playlist-derived structural claims (missing gaps, deliberate repeats, version changes).
        tracks = piece.get("tracks") or []
        title_counts: dict[str, int] = {}
        missing_tracks: list[str] = []
        repeat_tracks: list[str] = []
        for tr in tracks:
            key = f"{tr.get('title','').strip().lower()}::{tr.get('artist','').strip().lower()}"
            title_counts[key] = title_counts.get(key, 0) + 1
            if tr.get("status") == "missing_gap":
                missing_tracks.append(tr["title"])
                claims.append(
                    {
                        "claim_type": "silence_or_omission",
                        "excerpt": f"Track {tr['position']}: {tr['title']} [missing]",
                        "char_start": None,
                        "char_end": None,
                        "track_entry_id": tr["track_entry_id"],
                        "detail": {"kind": "missing_gap", "annotation": tr.get("annotation", "")},
                    }
                )
            if tr.get("status") == "deliberate_repeat" or title_counts[key] >= 2:
                repeat_tracks.append(tr["title"])
                claims.append(
                    {
                        "claim_type": "ritual_or_habit",
                        "excerpt": f"Track {tr['position']}: {tr['title']} ({tr.get('artist', '')})",
                        "char_start": None,
                        "char_end": None,
                        "track_entry_id": tr["track_entry_id"],
                        "detail": {"kind": "deliberate_repeat", "annotation": tr.get("annotation", "")},
                    }
                )

        searchable = self.db.piece_searchable_text(piece)
        actions = set(_match_action_buckets(searchable))
        if missing_tracks:
            actions.add("withholding_or_omission")
        if repeat_tracks:
            actions.add("replaying_or_repeating")

        reversals: list[str] = []
        if piece.get("place_time_mode") == "remembered_past":
            reversals.append("remembered_past")
        elif piece.get("place_time_mode") == "present_lived":
            reversals.append("present_lived")
        if int(piece.get("current_playlist_version") or 1) > 1:
            reversals.append("playlist_revised")
        if piece.get("recipient_heard_version") is not None and int(piece["recipient_heard_version"]) < int(piece.get("current_playlist_version") or 1):
            reversals.append("version_asymmetry")
        if missing_tracks:
            reversals.append("missing_song_gap")
        if repeat_tracks:
            reversals.append("deliberate_track_repeat")
        if any(c["claim_type"] == "memory_or_change" for c in claims):
            reversals.append("past_present_shift")
        if any(c["claim_type"] == "assumption_about_other" for c in claims):
            reversals.append("imagined_other_claim")

        omissions: list[str] = []
        questions = [c["excerpt"] for c in claims if c["claim_type"] == "question"]
        if questions:
            omissions.append("has_question")
        if missing_tracks:
            omissions.append("missing_playlist_track")
        if piece.get("delivery_status") in {"unsent_draft", "private_only"}:
            omissions.append("unshared_or_private")
        if not (piece.get("displayed_sender") or "").strip():
            omissions.append("blank_sender")
        if not (piece.get("written_time_label") or "").strip():
            omissions.append("unknown_written_date")

        rev_summary = _revision_delta_summary(self.db, piece_id)
        if rev_summary["cut_words"] > 0:
            omissions.append("human_lines_cut")

        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        has_narrative_actor = (piece.get("form") == "playlist") or bool(_NARRATIVE_ACTOR_RE.search(body))
        is_short_bullet_errand = (
            (piece.get("form") != "playlist")
            and (not has_narrative_actor)
            and len(lines) >= 2
            and (sum(len(ln.split()) for ln in lines) / len(lines) <= 4.5)
        )
        is_inventory_or_notice = (
            (piece.get("form") != "playlist")
            and (not has_narrative_actor)
            and (bool(_NOTICE_OR_CATALOGUE_RE.search(searchable)) or is_short_bullet_errand)
        )
        has_ritual_marker = any(c["claim_type"] == "ritual_or_habit" for c in claims)

        facets = {
            "actions": sorted(actions),
            "roles": {
                "sender": piece.get("displayed_sender"),
                "addressee": piece.get("addressee"),
                "viewpoint": piece.get("viewpoint"),
                "form": piece.get("form"),
                "delivery_status": piece.get("delivery_status"),
                "sender_certainty": piece.get("sender_certainty"),
                "is_private": visibility == "private_only",
            },
            "omissions": sorted(set(omissions)),
            "questions": questions[:10],
            "reversals": sorted(set(reversals)),
            "consequences": [c["excerpt"] for c in claims if c["claim_type"] == "consequence"][:8],
            "revisions": rev_summary,
            "content_nouns": _extract_content_nouns(searchable),
            "internal_markers": _extract_internal_markers(piece),
            "scripts": detect_scripts(searchable),
            "repeat_tracks": repeat_tracks,
            "missing_tracks": missing_tracks,
            "has_narrative_actor": has_narrative_actor,
            "is_inventory_or_notice": is_inventory_or_notice,
            "has_ritual_marker": has_ritual_marker,
            "has_explanatory_lines": bool(_EXPLANATORY_LINE_RE.search(body)),
            "city": piece.get("city") or "",
            "place_time_mode": piece.get("place_time_mode") or "unspecified",
        }

        with self.db.transaction() as conn:
            conn.execute("DELETE FROM extracted_claims WHERE piece_id=?", (piece_id,))
            if claims:
                conn.executemany(
                    """
                    INSERT INTO extracted_claims(
                        claim_id, piece_id, revision_id, claim_type, speaker,
                        visibility_scope, excerpt, char_start, char_end,
                        track_entry_id, detail_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            new_id("clm"),
                            piece_id,
                            rid,
                            c["claim_type"],
                            speaker,
                            visibility,
                            c["excerpt"],
                            c["char_start"],
                            c["char_end"],
                            c["track_entry_id"],
                            json.dumps(c["detail"]),
                            now,
                        )
                        for c in claims
                    ],
                )
            conn.execute(
                """
                INSERT INTO structural_facets(piece_id, revision_id, facets_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(piece_id) DO UPDATE SET
                    revision_id=excluded.revision_id,
                    facets_json=excluded.facets_json,
                    updated_at=excluded.updated_at
                """,
                (piece_id, rid, json.dumps(facets), now),
            )
            self._mark_stale_in_tx(conn, piece_id, rid, now)

        self._facets_cache[piece_id] = facets
        self._facets_mark = None

    def _facets_row(self, piece_id: str) -> Any:
        """The facets of the page as it reads now. Working them out finds its claims as well."""
        find = """SELECT f.facets_json FROM structural_facets f JOIN pieces p ON p.piece_id = f.piece_id
                  WHERE f.piece_id=? AND f.revision_id = p.current_revision_id"""
        with self.db.read() as conn:
            row = conn.execute(find, (piece_id,)).fetchone()
        if row is None:
            self.recompute_piece(piece_id)
            with self.db.read() as conn:
                row = conn.execute(find, (piece_id,)).fetchone()
        return row

    def get_facets(self, piece_id: str) -> dict[str, Any]:
        self._sync_facets_mark()
        cached = self._facets_cache.get(piece_id)
        if cached is not None:
            return cached
        row = self._facets_row(piece_id)
        parsed = json.loads(row["facets_json"]) if row else {}
        self._sync_facets_mark()
        self._facets_cache[piece_id] = parsed
        return parsed

    def get_facets_batch(self, piece_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Fetch current structural facets for multiple pieces in one query, populating missing ones."""
        if not piece_ids:
            return {}
        self._sync_facets_mark()
        out: dict[str, dict[str, Any]] = {}
        missing: list[str] = []
        for pid in dict.fromkeys(piece_ids):
            cached = self._facets_cache.get(pid)
            if cached is not None:
                out[pid] = cached
            else:
                missing.append(pid)
        if missing:
            found: set[str] = set()
            with self.db.read() as conn:
                for start in range(0, len(missing), 400):
                    chunk = missing[start : start + 400]
                    placeholders = ",".join("?" * len(chunk))
                    rows = conn.execute(
                        f"""SELECT f.piece_id, f.facets_json FROM structural_facets f
                            JOIN pieces p ON p.piece_id = f.piece_id
                            WHERE f.piece_id IN ({placeholders}) AND f.revision_id = p.current_revision_id""",
                        chunk,
                    ).fetchall()
                    for r in rows:
                        parsed = json.loads(r["facets_json"])
                        self._facets_cache[r["piece_id"]] = parsed
                        out[r["piece_id"]] = parsed
                        found.add(r["piece_id"])
            still_missing = [pid for pid in missing if pid not in found]
            for pid in still_missing:
                self.recompute_piece(pid)
            if still_missing:
                with self.db.read() as conn:
                    for start in range(0, len(still_missing), 400):
                        chunk = still_missing[start : start + 400]
                        placeholders = ",".join("?" * len(chunk))
                        rows = conn.execute(
                            f"""SELECT f.piece_id, f.facets_json FROM structural_facets f
                                JOIN pieces p ON p.piece_id = f.piece_id
                                WHERE f.piece_id IN ({placeholders}) AND f.revision_id = p.current_revision_id""",
                            chunk,
                        ).fetchall()
                        for r in rows:
                            parsed = json.loads(r["facets_json"])
                            self._facets_cache[r["piece_id"]] = parsed
                            out[r["piece_id"]] = parsed
            for pid in still_missing:
                out.setdefault(pid, {})
            self._facets_mark = (self.db.kept.mark(), self.db.kept.born)
        return out

    def get_claims(self, piece_id: str) -> list[dict[str, Any]]:
        self._facets_row(piece_id)
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM extracted_claims WHERE piece_id=?", (piece_id,)).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["detail"] = json.loads(item["detail_json"] or "{}")
            out.append(item)
        return out

    def recompute_all(self) -> int:
        pieces = self.db.list_pieces(include_inactive=True)
        playlist_items = [
            (p["piece_id"], p["current_playlist_version"])
            for p in pieces
            if p.get("form") == "playlist"
        ]
        tracks_by_piece = self.db.get_playlist_tracks_batch(playlist_items) if playlist_items else {}
        for p in pieces:
            p["tracks"] = tracks_by_piece.get(p["piece_id"], []) if p.get("form") == "playlist" else []
        active_count = 0
        with self.db.transaction():
            for p in pieces:
                self.recompute_piece(p["piece_id"], _piece=p)
                if p.get("is_active") and p.get("epistemic_layer") == "manuscript":
                    active_count += 1
        return active_count

    def on_manuscript_reordered(self) -> None:
        """Invalidate non-dismissed connections whose distance/order metadata may have shifted."""
        self.embeddings.invalidate_idf()
        self._invalidate_facets()
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE connections_log SET status='stale', updated_at=? WHERE status='offered'",
                (now,),
            )
