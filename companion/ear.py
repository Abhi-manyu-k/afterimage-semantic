"""What the companion can hear: how each person writes, and which of the writer's own passages sit closest to this one.

The first half comes from this repository's original research. There, `memory.py` learned a writer's words one at a time by
keeping evidence for and against each: how often a word was written, against how often it was expected. `Voice` keeps
the same two counts with the same smoothing and the same limit, for two people instead of two predictions, so it can say what one does that the
other doesn't. It learns from a single letter, never forgets an earlier one, and needs no model at all."""

from __future__ import annotations

import math
import re
from collections import Counter
from statistics import median

from .embeddings import _cosine_sparse, _extract_lexical_terms
from .multilingual import split_sentences_with_spans
from .muse import _STOP

ENOUGH = 150  # words by one person before anything is said about how they write
SURE = 350  # and by both, before saying what one does that the other doesn't
LIMIT = 3.0  # as in memory.py: no single word may decide on its own
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*|[?!…—]", re.UNICODE)


def words_in(text: str) -> list[str]:
    return [w.replace("’", "'").casefold() for w in _WORD.findall(text)]


def spoken(text: str) -> list[str]:
    return [s.strip() for s, _, _ in split_sentences_with_spans(text) if len(_WORD.findall(s)) > 1]


class Voice:
    """How one person writes, heard against another."""

    def __init__(self, mine: list[str], theirs: list[str]):
        self.mine, self.pieces = Counter(), Counter()
        for text in mine:
            said = words_in(text)
            self.mine.update(said)
            self.pieces.update(set(said))
        self.theirs = Counter(w for text in theirs for w in words_in(text))
        self.count, self.other = sum(self.mine.values()), sum(self.theirs.values())
        self.texts = mine

    def evidence(self, word: str) -> float:
        """Above zero when this word is more this person's than the other's."""
        expected = self.theirs[word] * self.count / self.other if self.other else 0.0
        return max(-LIMIT, min(LIMIT, math.log((self.mine[word] + 0.5) / (expected + 0.5))))

    def score(self, text: str) -> float:
        said = words_in(text)
        return sum(self.evidence(w) for w in said) / math.sqrt(len(said)) if said else 0.0

    def own_words(self, most: int = 7, leave_out: frozenset[str] = frozenset()) -> list[str]:
        """Words they come back to, in more than one piece, that the other hardly uses."""
        kept = [w for w, n in self.mine.items() if n >= 3 and self.pieces[w] >= 2 and w.isalpha() and w.split("'")[0] not in _STOP and w not in leave_out and self.evidence(w) > 0.7]
        return sorted(kept, key=lambda w: -self.evidence(w) * math.log(1 + self.mine[w]))[:most]

    def typical(self, most: int = 2) -> list[str]:
        """Sentences only they would write, copied exactly, from different pieces."""
        best = []
        for text in self.texts:
            lines = [s for s in spoken(text) if 5 <= len(s.split()) <= 26 and s[0] not in "-•*"]
            if lines:
                best.append(max(lines, key=self.score))
        return sorted(dict.fromkeys(best), key=lambda s: -self.score(s))[:most]

    def length(self) -> int:
        lengths = [len(s.split()) for t in self.texts for s in spoken(t)]
        return round(median(lengths)) if lengths else 0

    def asks(self) -> float:
        lines = [s for t in self.texts for s in spoken(t)]
        return sum(s.rstrip("\"”’)").endswith(("?", "؟")) for s in lines) / len(lines) if lines else 0.0


def describe_voice(name: str, other: str, voice: Voice, against: Voice) -> str:
    """How someone writes, in a few plain sentences. Everything here is counted or copied, nothing is guessed."""
    if voice.count < ENOUGH:
        return ""
    out = [f"How {name} writes so far, counted from {voice.count} words: about {voice.length()} words to a sentence" + (f", where {other} uses about {against.length()}." if min(voice.count, against.count) >= SURE else ".")]
    if voice.asks() >= 0.18:
        out.append("Asks a lot of questions.")
    elif voice.asks() < 0.03 and voice.count > 300:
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


def closest(query: str, kept: list[tuple[str, str]], most: int = 4, alike: list[float | None] | None = None) -> list[tuple[str, str]]:
    """The passages nearest to this one, out of (where it is from, text). Nothing, when nothing is truly near.

    `alike` is what the listener made of each one. Shared words and shared meaning count the same: together they find
    a neighbouring passage more often than either does alone."""
    if not kept or not query.strip():
        return []
    vectors = [_extract_lexical_terms(text) for _, text in kept]
    seen = Counter(term for v in vectors for term in v)
    weigh = lambda terms: {k: (1 + math.log(v)) * (math.log((len(kept) + 1) / (seen[k] + 1)) + 1) if v >= 1 else v for k, v in terms.items()}
    mine = weigh(_extract_lexical_terms(query))
    words = [_cosine_sparse(mine, weigh(v)) for v in vectors]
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
