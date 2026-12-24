"""Pluggable local embedding manager with offline neural probe and multilingual lexical fallback."""

from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from typing import Any

from .db import CompanionDB, utc_now
from .multilingual import char_ngrams, tokenize_multilingual, transliterate_to_latin_approx

_MINILM_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"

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


def _cosine_sparse(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    dot = sum(val * b[k] for k, val in a.items() if k in b)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(dot / (na * nb))


def _cosine_dense(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(dot / (na * nb))


def _extract_lexical_terms(text: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for tok in tokenize_multilingual(text):
        if len(tok) <= 1 or tok in _BASIC_STOPWORDS:
            continue
        counts[f"w:{tok}"] += 1.0
        approx = transliterate_to_latin_approx(tok)
        if approx and len(approx) >= 2 and approx not in _BASIC_STOPWORDS:
            counts[f"x:{approx}"] += 0.9
    for gram in char_ngrams(text, n_min=3, n_max=4):
        if gram.startswith("~"):
            counts[f"g:{gram}"] += 0.5
        else:
            counts[f"g:{gram}"] += 0.25
    return counts


class EmbeddingManager:
    """Lazy offline neural embedding probe backed by deterministic multilingual TF-IDF vectors."""

    def __init__(self, db: CompanionDB):
        self.db = db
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
            # Never download from the network; load strictly from local cache.
            self._neural_model = sentence_transformers.SentenceTransformer(
                self._model_name,
                local_files_only=True,
            )
            self._neural_reason = f"Loaded cached {self._model_name} offline."
        except Exception as exc:
            self._neural_model = None
            self._neural_reason = f"Cached {self._model_name} not found offline ({exc.__class__.__name__}); using multilingual lexical fallback."

    def encoder(self) -> Any:
        """The cached offline sentence model, or None when only lexical matching is available."""
        self._probe_neural()
        return self._neural_model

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
        sig = self._signature()
        if self._idf_cache is not None and self._idf_signature == sig:
            return self._idf_cache
        pieces = self.db.list_pieces(include_inactive=False, epistemic_layer="manuscript")
        n_docs = max(len(pieces), 1)
        df: Counter[str] = Counter()
        for p in pieces:
            terms = set(_extract_lexical_terms(self.db.piece_searchable_text(p)).keys())
            for term in terms:
                df[term] += 1
        idf = {term: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0 for term, freq in df.items()}
        self._idf_cache = idf
        self._idf_signature = sig
        return idf

    def invalidate_idf(self) -> None:
        self._idf_cache = None
        self._idf_signature = None

    def compute_lexical_vector(self, text: str) -> dict[str, float]:
        idf = self._build_idf()
        tf = _extract_lexical_terms(text)
        if not tf:
            return {}
        vec = {k: (1.0 + math.log(v)) * idf.get(k, 1.0) for k, v in tf.items()}
        # Keep vector bounded for memory/storage efficiency.
        if len(vec) > 256:
            top = sorted(vec.items(), key=lambda kv: kv[1], reverse=True)[:256]
            vec = dict(top)
        return {k: round(v, 5) for k, v in vec.items()}

    def compute_and_store_piece(self, piece: dict[str, Any]) -> None:
        pid = piece["piece_id"]
        rid = piece.get("current_revision_id")
        if not rid:
            return
        text = self.db.piece_searchable_text(piece)
        now = utc_now()
        lex_vec = self.compute_lexical_vector(text)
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
                except Exception:
                    pass

    def _get_stored_vector(self, piece: dict[str, Any], provider: str) -> Any:
        pid = piece["piece_id"]
        rid = piece.get("current_revision_id")
        if not rid:
            return None
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT vector_json FROM embeddings WHERE piece_id=? AND revision_id=? AND provider=?",
                (pid, rid, provider),
            ).fetchone()
        if row is None:
            self.compute_and_store_piece(piece)
            with self.db.read() as conn:
                row = conn.execute(
                    "SELECT vector_json FROM embeddings WHERE piece_id=? AND revision_id=? AND provider=?",
                    (pid, rid, provider),
                ).fetchone()
        if row is None:
            return None
        return json.loads(row["vector_json"])

    def similarity(self, piece_a: dict[str, Any], piece_b: dict[str, Any]) -> tuple[float, str]:
        """Return (cosine_similarity, provider_used)."""
        self._probe_neural()
        if self._neural_model is not None:
            va = self._get_stored_vector(piece_a, self._neural_provider_key)
            vb = self._get_stored_vector(piece_b, self._neural_provider_key)
            if isinstance(va, list) and isinstance(vb, list):
                return _cosine_dense(va, vb), self._neural_provider_key
        va = self._get_stored_vector(piece_a, "lexical_tfidf") or {}
        vb = self._get_stored_vector(piece_b, "lexical_tfidf") or {}
        return _cosine_sparse(va, vb), "lexical_tfidf"

    def text_similarity(self, text_a: str, text_b: str) -> float:
        """Compute direct similarity between two short excerpts (used for sentence anchoring)."""
        va = self.compute_lexical_vector(text_a)
        vb = self.compute_lexical_vector(text_b)
        return _cosine_sparse(va, vb)
