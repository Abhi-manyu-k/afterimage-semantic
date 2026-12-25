"""What the companion can hear: how each person writes, and which of the writer's own passages sit closest to this one.

The first half comes from this repository's original research. There, `memory.py` learned a writer's words one at a time by
keeping evidence for and against each: how often a word was written, against how often it was expected. `Voice` keeps
the same two counts with the same smoothing and the same limit, for two people instead of two predictions, so it can say what one does that the
other doesn't. It learns from a single letter, never forgets an earlier one, and needs no model at all."""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from statistics import median

from .embeddings import _compute_lexical_terms, _cosine_sparse_pre, _extract_lexical_terms_cached, _norm_sparse
from .multilingual import split_sentences_with_spans
from .muse import _STOP

ENOUGH = 150  # words by one person before anything is said about how they write
SURE = 350  # and by both, before saying what one does that the other doesn't
LIMIT = 3.0  # as in memory.py: no single word may decide on its own
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*|[?!…—]", re.UNICODE)


@lru_cache(maxsize=800)
def _counted(text: str) -> Counter[str]:
    """How often each word is in one text. A piece is counted once and not again until it changes. Not to be written to."""
    return Counter(words_in(text))


@lru_cache(maxsize=800)
def _spoken(text: str) -> tuple[str, ...]:
    return tuple(spoken(text))


def words_in(text: str) -> list[str]:
    return [w.replace("’", "'").casefold() for w in _WORD.findall(text)]


def spoken(text: str) -> list[str]:
    return [s.strip() for s, _, _ in split_sentences_with_spans(text) if len(_WORD.findall(s)) > 1]


class Voice:
    """How one person writes, heard against another."""

    def __init__(self, mine: list[str], theirs: list[str]):
        self.mine, self.pieces = Counter(), Counter()
        for text in mine:
            said = _counted(text)
            self.mine.update(said)
            self.pieces.update(said.keys())
        self.theirs: Counter[str] = Counter()
        for text in theirs:
            self.theirs.update(_counted(text))
        self.count, self.other = sum(self.mine.values()), sum(self.theirs.values())
        self.texts = mine
        self._spoken_by_text: list[tuple[str, ...]] | None = None
        self._all_spoken_cache: list[str] | None = None

    def _spoken_groups(self) -> list[tuple[str, ...]]:
        if self._spoken_by_text is None:
            self._spoken_by_text = [_spoken(t) for t in self.texts]
        return self._spoken_by_text

    def _all_spoken(self) -> list[str]:
        if self._all_spoken_cache is None:
            self._all_spoken_cache = [s for group in self._spoken_groups() for s in group]
        return self._all_spoken_cache

    def evidence(self, word: str) -> float:
        """Above zero when this word is more this person's than the other's."""
        expected = self.theirs[word] * self.count / self.other if self.other else 0.0
        return max(-LIMIT, min(LIMIT, math.log((self.mine[word] + 0.5) / (expected + 0.5))))

    def score(self, text: str) -> float:
        said = words_in(text)
        return sum(self.evidence(w) for w in said) / math.sqrt(len(said)) if said else 0.0

    def own_words(self, most: int = 7, leave_out: frozenset[str] = frozenset()) -> list[str]:
        """Words they come back to, in more than one piece, that the other hardly uses."""
        scored = []
        for w, n in self.mine.items():
            if n >= 3 and self.pieces[w] >= 2 and w.isalpha() and w.split("'")[0] not in _STOP and w not in leave_out:
                ev = self.evidence(w)
                if ev > 0.7:
                    scored.append((-ev * math.log(1 + n), w))
        scored.sort()
        return [w for _, w in scored[:most]]

    def typical(self, most: int = 2) -> list[str]:
        """Sentences only they would write, copied exactly, from different pieces."""
        best: dict[str, float] = {}
        for group in self._spoken_groups():
            lines = [s for s in group if 5 <= len(s.split()) <= 26 and s[0] not in "-•*"]
            if lines:
                score, line = max(((self.score(s), s) for s in lines), key=lambda pair: pair[0])
                if line not in best or score > best[line]:
                    best[line] = score
        return sorted(best, key=lambda s: -best[s])[:most]

    def length(self) -> int:
        lengths = [len(s.split()) for s in self._all_spoken()]
        return round(median(lengths)) if lengths else 0

    def asks(self) -> float:
        lines = self._all_spoken()
        return sum(s.rstrip("\"”’)").endswith(("?", "؟")) for s in lines) / len(lines) if lines else 0.0


def describe_voice(name: str, other: str, voice: Voice, against: Voice) -> str:
    """How someone writes, in a few plain sentences. Everything here is counted or copied, nothing is guessed."""
    if voice.count < ENOUGH:
        return ""
    out = [f"How {name} writes so far, counted from {voice.count} words: about {voice.length()} words to a sentence" + (f", where {other} uses about {against.length()}." if min(voice.count, against.count) >= SURE else ".")]
    asks = voice.asks()
    if asks >= 0.18:
        out.append("Asks a lot of questions.")
    elif asks < 0.03 and voice.count > 300:
        out.append("Almost never asks a question.")
    names = frozenset(words_in(f"{name} {other}"))
    own = voice.own_words(leave_out=names)
    if own and min(voice.count, against.count) >= SURE:
        out.append(f"Words {name} comes back to that {other} hardly uses: {', '.join(own)}.")
    lines = voice.typical()
    if lines:
        out.append("Typical: " + " / ".join(f"“{s}”" for s in lines))
    return " ".join(out)


def two_lines(text: str, voice: Voice) -> tuple[str, str]:
    """The line in a piece that is most this person's, and the one that is least."""
    lines = [s for s in spoken(text) if len(s.split()) >= 4]
    if len(lines) < 3:
        return "", ""
    ranked = sorted(lines, key=voice.score)
    return ranked[-1], ranked[0]


def passages(text: str, size: int = 45) -> list[str]:
    """Runs of whole sentences, each about `size` words, copied exactly."""
    out, start, count = [], None, 0
    for sentence, begin, end in split_sentences_with_spans(text):
        if start is None:
            start, count = begin, 0
        count += len(sentence.split())
        if count >= size:
            out.append(text[start:end].strip())
            start = None
    if start is not None and text[start:].strip():
        out.append(text[start:].strip())
    return [p for p in out if len(p.split()) >= 4]


def _spread(values: list[float]) -> list[float]:
    """How far each value stands from the others."""
    middle = sum(values) / len(values)
    width = math.sqrt(sum((v - middle) ** 2 for v in values) / len(values))
    return [(v - middle) / width if width > 1e-9 else 0.0 for v in values]


def _terms_items(text: str) -> tuple[tuple[str, float], ...]:
    if len(text) <= 20000:
        return _extract_lexical_terms_cached(text)
    return tuple(_compute_lexical_terms(text).items())


def closest(query: str, kept: list[tuple[str, str]], most: int = 4, alike: list[float | None] | None = None) -> list[tuple[str, str]]:
    """The passages nearest to this one, out of (where it is from, text). Nothing, when nothing is truly near.

    `alike` is what the listener made of each one. Shared words and shared meaning count the same: together they find
    a neighbouring passage more often than either does alone."""
    if not kept or not query.strip():
        return []
    vectors = [_terms_items(text) for _, text in kept]
    seen: Counter[str] = Counter()
    for v in vectors:
        for term, _ in v:
            seen[term] += 1
    n_docs = len(kept) + 1
    idf = {k: math.log(n_docs / (freq + 1)) + 1 for k, freq in seen.items()}

    def weigh(items: tuple[tuple[str, float], ...]) -> tuple[dict[str, float], float]:
        vec = {k: (1 + math.log(v)) * idf.get(k, math.log(n_docs) + 1) if v >= 1 else v for k, v in items}
        return vec, _norm_sparse(vec)

    mine, mine_norm = weigh(_terms_items(query))
    words = []
    for v in vectors:
        vec, norm = weigh(v)
        words.append(_cosine_sparse_pre(mine, mine_norm, vec, norm))
    means = _spread([a if a is not None else 0.0 for a in alike]) if alike and None not in alike else [0.0] * len(kept)
    shared = _spread(words) if any(means) else words
    ranked = sorted(((shared[i] + means[i], i) for i in range(len(kept))), reverse=True)
    out: list[tuple[str, str]] = []
    for _, i in ranked:
        if len(out) == most:
            break
        if words[i] < 0.06 and means[i] < 1.5:
            continue
        if sum(where == kept[i][0] for where, _ in out) < 2:
            out.append(kept[i])
    return out


__all__ = ["SURE", "Voice", "closest", "describe_voice", "passages", "spoken", "two_lines", "words_in"]
