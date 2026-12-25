"""Pluggable local embedding manager with offline neural probe and multilingual lexical fallback."""

from __future__ import annotations

import json
import math
import os
import re
import threading
from collections import Counter, OrderedDict
from functools import lru_cache
from typing import Any

from .db import CompanionDB, utc_now
from .multilingual import tokenize_multilingual, transliterate_to_latin_approx

_MINILM_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
_VEC_CACHE_MAX = 2048

_BASIC_STOPWORDS = frozenset(
    {
        "the", "a", "an", "and", "or", "but", "if", "then", "than", "that", "this",
        "these", "those", "is", "are", "was", "were", "be", "been", "being", "to",
        "of", "in", "on", "at", "by", "for", "with", "from", "as", "into", "about",
        "it", "its", "he", "she", "they", "them", "we", "our", "you", "your", "i",
        "me", "my", "mine", "his", "her", "hers", "their", "not", "no", "so", "do",
        "did", "does", "had", "has", "have", "would", "could", "should", "will",
        "just", "very", "also", "all", "can", "up", "out", "over", "after", "before",
    }
)


def _norm_sparse(v: dict[str, float]) -> float:
    return math.sqrt(sum(x * x for x in v.values()))


def _norm_dense(v: list[float]) -> float:
    return math.sqrt(sum(x * x for x in v))


def _cosine_sparse_pre(a: dict[str, float], na: float, b: dict[str, float], nb: float) -> float:
    if not a or not b or na == 0.0 or nb == 0.0:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    dot = sum(val * b[k] for k, val in a.items() if k in b)
    return float(dot / (na * nb))


def _cosine_sparse(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    dot = sum(val * b[k] for k, val in a.items() if k in b)
    na = _norm_sparse(a)
    nb = _norm_sparse(b)
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(dot / (na * nb))


def _cosine_dense_pre(a: list[float], na: float, b: list[float], nb: float) -> float:
    if not a or not b or len(a) != len(b) or na == 0.0 or nb == 0.0:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    return float(dot / (na * nb))


def _cosine_dense(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return _cosine_dense_pre(a, _norm_dense(a), b, _norm_dense(b))


def _compute_lexical_terms(text: str) -> dict[str, float]:
    counts: dict[str, float] = {}
    for tok in tokenize_multilingual(text):
        approx = transliterate_to_latin_approx(tok)
        if len(tok) > 1 and tok not in _BASIC_STOPWORDS:
            wk = f"w:{tok}"
            counts[wk] = counts.get(wk, 0.0) + 1.0
            if approx and len(approx) >= 2 and approx not in _BASIC_STOPWORDS:
                xk = f"x:{approx}"
                counts[xk] = counts.get(xk, 0.0) + 0.9
        padded = f"<{tok}>"
        length = len(padded)
        if length >= 3:
            for i in range(length - 2):
                gk = f"g:{padded[i : i + 3]}"
                counts[gk] = counts.get(gk, 0.0) + 0.25
        if length >= 4:
            for i in range(length - 3):
                gk = f"g:{padded[i : i + 4]}"
                counts[gk] = counts.get(gk, 0.0) + 0.25
        if approx and approx != tok and len(approx) >= 3:
            gk = f"g:~{approx}"
            counts[gk] = counts.get(gk, 0.0) + 0.5
    return counts


@lru_cache(maxsize=4096)
def _extract_lexical_terms_cached(text: str) -> tuple[tuple[str, float], ...]:
    return tuple(_compute_lexical_terms(text).items())


def _extract_lexical_terms(text: str) -> Counter[str]:
    if len(text) <= 20000:
        return Counter(dict(_extract_lexical_terms_cached(text)))
    return Counter(_compute_lexical_terms(text))


def _vector_norm(vec: Any) -> float:
    if isinstance(vec, dict):
        return _norm_sparse(vec)
    if isinstance(vec, list):
        return _norm_dense(vec)
    return 0.0


class EmbeddingManager:
    """Lazy offline neural embedding probe backed by deterministic multilingual TF-IDF vectors."""

    def __init__(self, db: CompanionDB, small_mem: bool = False):
        self.db = db
        self._small_mem = small_mem
        self._vec_cache_max = 512 if small_mem else _VEC_CACHE_MAX
        self._model_name = (os.environ.get("AFTERIMAGE_EMBEDDING_MODEL") or _MINILM_MODEL_NAME).strip() or _MINILM_MODEL_NAME
        if self._model_name == _MINILM_MODEL_NAME:
            self._neural_provider_key = "neural_minilm"
        else:
            slug = re.sub(r"[^a-z0-9]+", "_", self._model_name.lower()).strip("_")[:40]
            self._neural_provider_key = f"neural_{slug}"
        self._probe_done = False
        self._neural_model: Any = None
        self._neural_reason = "Not probed yet."
        self._idf_cache: dict[str, float] | None = None
        self._idf_signature: tuple[tuple[str, str], ...] | None = None
        self._idf_mark: tuple[int, str] | None = None
        self._vec_cache: OrderedDict[tuple[str, str, str, str], tuple[Any, float]] = OrderedDict()
        self._vec_lock = threading.Lock()

    def clear_caches(self) -> None:
        """Drop in-memory vector and IDF caches to reclaim RAM."""
        self.forget()
        self.invalidate_idf()

    def _probe_neural(self) -> None:
        if self._probe_done:
            return
        self._probe_done = True
        try:
            import sentence_transformers  # type: ignore[import-not-found]
        except Exception as exc:
            self._neural_model = None
            self._neural_reason = f"sentence-transformers unavailable locally ({exc.__class__.__name__}); using multilingual lexical fallback."
            return
        try:
            from . import hardware

            # Never download from the network; load strictly from local cache.
            kwargs: dict[str, Any] = {"local_files_only": True}
            if self._small_mem and hardware.is_apple_silicon():
                kwargs["device"] = "cpu"
            self._neural_model = sentence_transformers.SentenceTransformer(
                self._model_name,
                **kwargs,
            )
            self._neural_reason = f"Loaded cached {self._model_name} offline."
        except Exception as exc:
            self._neural_model = None
            self._neural_reason = f"Cached {self._model_name} not found offline ({exc.__class__.__name__}); using multilingual lexical fallback."

    def encoder(self) -> Any:
        """The cached offline sentence model, or None when only lexical matching is available."""
        self._probe_neural()
        return self._neural_model

    def active_provider(self) -> str:
        self._probe_neural()
        return self._neural_provider_key if self._neural_model is not None else "lexical_tfidf"

    def status(self) -> dict[str, Any]:
        self._probe_neural()
        neural_ok = self._neural_model is not None
        return {
            "provider_name": self._model_name if neural_ok else "multilingual_lexical_tfidf",
            "configured_model": self._model_name,
            "neural_provider_key": self._neural_provider_key,
            "neural_available": neural_ok,
            "neural_reason": self._neural_reason,
            "fallback_active": not neural_ok,
            "multilingual_notes": (
                "Lexical TF-IDF combines Unicode word tokens, 3-4 character n-grams, and compact "
                "Devanagari/Urdu-to-Latin approximate folding. Semantic paraphrase matching across "
                "unshared scripts remains limited without local multilingual neural embeddings."
            ),
        }

    def _signature(self) -> tuple[tuple[str, str], ...]:
        """Which pages there are, and which wording of each."""
        with self.db.read() as conn:
            return tuple(
                (r["piece_id"], r["rev"])
                for r in conn.execute(
                    """SELECT p.piece_id, COALESCE(p.current_revision_id, '') AS rev FROM pieces p JOIN chapters c ON c.chapter_id = p.chapter_id
                       WHERE p.is_active = 1 AND c.is_active = 1 AND p.epistemic_layer = 'manuscript' ORDER BY p.piece_id"""
                )
            )

    def _build_idf(self) -> dict[str, float]:
        mark = (self.db.kept.mark(), self.db.kept.born)
        if self._idf_cache is not None and self._idf_mark == mark:
            return self._idf_cache
        sig = self._signature()
        if self._idf_cache is not None and self._idf_signature == sig:
            self._idf_mark = mark
            return self._idf_cache
        pieces = self.db.list_pieces(include_inactive=False, epistemic_layer="manuscript")
        playlist_items = [(p["piece_id"], p["current_playlist_version"]) for p in pieces if p.get("form") == "playlist"]
        if playlist_items:
            tracks_by_piece = self.db.get_playlist_tracks_batch(playlist_items)
            for p in pieces:
                if p.get("form") == "playlist":
                    p["tracks"] = tracks_by_piece.get(p["piece_id"], [])
        n_docs = max(len(pieces), 1)
        df: Counter[str] = Counter()
        for p in pieces:
            text = self.db.piece_searchable_text(p)
            terms = _extract_lexical_terms_cached(text) if len(text) <= 20000 else _compute_lexical_terms(text).items()
            for term, _ in terms:
                df[term] += 1
        idf = {term: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0 for term, freq in df.items()}
        self._idf_cache = idf
        self._idf_signature = sig
        self._idf_mark = mark
        return idf

    def invalidate_idf(self) -> None:
        self._idf_cache = None
        self._idf_signature = None
        self._idf_mark = None

    def _compute_lexical_vector_with_idf(self, text: str, idf: dict[str, float]) -> dict[str, float]:
        items = _extract_lexical_terms_cached(text) if len(text) <= 20000 else _compute_lexical_terms(text).items()
        if not items:
            return {}
        vec = {k: (1.0 + math.log(v)) * idf.get(k, 1.0) for k, v in items}
        # Keep vector bounded for memory/storage efficiency.
        if len(vec) > 256:
            top = sorted(vec.items(), key=lambda kv: kv[1], reverse=True)[:256]
            vec = dict(top)
        return {k: round(v, 5) for k, v in vec.items()}

    def compute_lexical_vector_with_norm(self, text: str, idf: dict[str, float] | None = None) -> tuple[dict[str, float], float]:
        vec = self._compute_lexical_vector_with_idf(text, idf if idf is not None else self._build_idf())
        return vec, _norm_sparse(vec)

    def compute_lexical_vector(self, text: str) -> dict[str, float]:
        return self._compute_lexical_vector_with_idf(text, self._build_idf())

    @staticmethod
    def _cache_key(piece: dict[str, Any], provider: str) -> tuple[str, str, str, str]:
        """A new title or subject is no new revision, but it does change when the page was last written to."""
        return piece["piece_id"], piece["current_revision_id"], provider, piece.get("updated_at") or ""

    def _cache_put(self, key: tuple[str, str, str, str], vec: Any) -> tuple[Any, float]:
        entry = (vec, _vector_norm(vec))
        with self._vec_lock:
            self._vec_cache[key] = entry
            self._vec_cache.move_to_end(key)
            while len(self._vec_cache) > self._vec_cache_max:
                self._vec_cache.popitem(last=False)
        return entry

    def _cache_get(self, key: tuple[str, str, str, str]) -> tuple[Any, float] | None:
        with self._vec_lock:
            entry = self._vec_cache.get(key)
            if entry is not None:
                self._vec_cache.move_to_end(key)
        return entry

    def forget(self, piece_id: str | None = None) -> None:
        """Let go of what was worked out from one page, or from all of them. Goes with deleting the rows it came from."""
        with self._vec_lock:
            for key in [k for k in self._vec_cache if piece_id in (None, k[0])]:
                del self._vec_cache[key]

    def compute_and_store_piece(self, piece: dict[str, Any], idf: dict[str, float] | None = None) -> None:
        pid = piece["piece_id"]
        rid = piece.get("current_revision_id")
        if not rid:
            return
        text = self.db.piece_searchable_text(piece)
        now = utc_now()
        lex_vec = self._compute_lexical_vector_with_idf(text, idf if idf is not None else self._build_idf())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO embeddings(piece_id, revision_id, provider, vector_json, updated_at)
                VALUES (?, ?, 'lexical_tfidf', ?, ?)
                ON CONFLICT(piece_id, revision_id, provider)
                DO UPDATE SET vector_json=excluded.vector_json, updated_at=excluded.updated_at
                """,
                (pid, rid, json.dumps(lex_vec), now),
            )
            self._cache_put(self._cache_key(piece, "lexical_tfidf"), lex_vec)
            self._probe_neural()
            if self._neural_model is not None:
                try:
                    raw_vec = self._neural_model.encode(text, normalize_embeddings=True)
                    dense = [round(float(x), 6) for x in raw_vec.tolist()]
                    conn.execute(
                        """
                        INSERT INTO embeddings(piece_id, revision_id, provider, vector_json, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(piece_id, revision_id, provider)
                        DO UPDATE SET vector_json=excluded.vector_json, updated_at=excluded.updated_at
                        """,
                        (pid, rid, self._neural_provider_key, json.dumps(dense), now),
                    )
                    self._cache_put(self._cache_key(piece, self._neural_provider_key), dense)
                except Exception:
                    pass

    def _get_stored_entry(self, piece: dict[str, Any], provider: str) -> tuple[Any, float] | None:
        pid = piece["piece_id"]
        rid = piece.get("current_revision_id")
        if not rid:
            return None
        key = self._cache_key(piece, provider)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT vector_json FROM embeddings WHERE piece_id=? AND revision_id=? AND provider=?",
                (pid, rid, provider),
            ).fetchone()
        if row is None:
            self.compute_and_store_piece(piece)
            cached = self._cache_get(key)
            if cached is not None:
                return cached
            with self.db.read() as conn:
                row = conn.execute(
                    "SELECT vector_json FROM embeddings WHERE piece_id=? AND revision_id=? AND provider=?",
                    (pid, rid, provider),
                ).fetchone()
        if row is None:
            return None
        return self._cache_put(key, json.loads(row["vector_json"]))

    def _get_stored_vector(self, piece: dict[str, Any], provider: str) -> Any:
        entry = self._get_stored_entry(piece, provider)
        return entry[0] if entry is not None else None

    def get_vectors_batch(self, pieces: list[dict[str, Any]], provider: str) -> dict[str, tuple[Any, float]]:
        """Load decoded (vector, norm) entries for many pieces in one query, populating missing ones."""
        out: dict[str, tuple[Any, float]] = {}
        missing_pieces: dict[tuple[str, str], dict[str, Any]] = {}
        for p in pieces:
            pid = p["piece_id"]
            rid = p.get("current_revision_id")
            if not rid:
                continue
            cached = self._cache_get(self._cache_key(p, provider))
            if cached is not None:
                out[pid] = cached
            else:
                missing_pieces[(pid, rid)] = p
        if missing_pieces:
            pids = list({pid for pid, _ in missing_pieces})
            with self.db.read() as conn:
                for start in range(0, len(pids), 400):
                    chunk = pids[start : start + 400]
                    placeholders = ",".join("?" * len(chunk))
                    rows = conn.execute(
                        f"SELECT piece_id, revision_id, vector_json FROM embeddings WHERE provider=? AND piece_id IN ({placeholders})",
                        [provider, *chunk],
                    ).fetchall()
                    for r in rows:
                        key = (r["piece_id"], r["revision_id"])
                        if key in missing_pieces:
                            entry = self._cache_put(self._cache_key(missing_pieces[key], provider), json.loads(r["vector_json"]))
                            out[r["piece_id"]] = entry
                            missing_pieces.pop(key, None)
        if missing_pieces:
            idf = self._build_idf() if provider == "lexical_tfidf" else None
            for (pid, rid), p in missing_pieces.items():
                self.compute_and_store_piece(p, idf=idf)
                entry = self._cache_get(self._cache_key(p, provider))
                if entry is not None:
                    out[pid] = entry
        return out

    def similarity(self, piece_a: dict[str, Any], piece_b: dict[str, Any]) -> tuple[float, str]:
        """Return (cosine_similarity, provider_used)."""
        self._probe_neural()
        if self._neural_model is not None:
            ea = self._get_stored_entry(piece_a, self._neural_provider_key)
            eb = self._get_stored_entry(piece_b, self._neural_provider_key)
            if ea is not None and eb is not None and isinstance(ea[0], list) and isinstance(eb[0], list):
                return _cosine_dense_pre(ea[0], ea[1], eb[0], eb[1]), self._neural_provider_key
        ea = self._get_stored_entry(piece_a, "lexical_tfidf")
        eb = self._get_stored_entry(piece_b, "lexical_tfidf")
        if ea is None or eb is None:
            return 0.0, "lexical_tfidf"
        return _cosine_sparse_pre(ea[0], ea[1], eb[0], eb[1]), "lexical_tfidf"

    def text_similarity(self, text_a: str, text_b: str) -> float:
        """Compute direct similarity between two short excerpts (used for sentence anchoring)."""
        idf = self._build_idf()
        va = self._compute_lexical_vector_with_idf(text_a, idf)
        vb = self._compute_lexical_vector_with_idf(text_b, idf)
        return _cosine_sparse(va, vb)
