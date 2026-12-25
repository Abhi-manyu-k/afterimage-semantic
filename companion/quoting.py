"""Quotation marks are a promise. A small model often means to quote a page and gets a word wrong, so whatever it puts in
quotation marks is held for a moment and compared with what is really there. The writer's own words go in; if the page
says nothing like it, the words stay but the marks come off."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Iterable, Iterator

_WORD = re.compile(r"[^\W_]+(?:[’'][^\W_]+)*", re.UNICODE)
_PAIRS = {"“": "”", '"': '"', "«": "»", "„": "“"}
LONGEST = 420
CLOSE = 0.74  # how alike the words have to be before it counts as the same line, misremembered


def _plain(word: str) -> str:
    return word.casefold().replace("’", "'")


def _index_page(page: str) -> tuple[list[tuple[int, int, str]], list[str], dict[str, list[int]]]:
    here = [(m.start(), m.end(), _plain(m.group())) for m in _WORD.finditer(page)]
    words = [w for _, _, w in here]
    positions: dict[str, list[int]] = {}
    for i, w in enumerate(words):
        positions.setdefault(w, []).append(i)
    return here, words, positions


def _as_written_indexed(
    said: str,
    page: str,
    index: tuple[list[tuple[int, int, str]], list[str], dict[str, list[int]]],
) -> str:
    want = [_plain(w) for w in _WORD.findall(said)]
    here, words, positions = index
    if not want or not here:
        return ""
    n = len(want)
    total = len(words)
    has_tail_punct = said.rstrip()[-1:] in ".?!…।۔؟"

    def cut(i: int, j: int) -> str:
        end = here[j - 1][1]
        # The full stop or question mark belongs to the line, if the quotation had one.
        if has_tail_punct:
            while end < len(page) and page[end] in ".?!…।۔؟":
                end += 1
        return " ".join(page[here[i][0]:end].split())

    for i in positions.get(want[0], ()):
        if i + n <= total and words[i:i + n] == want:
            return cut(i, i + n)
    if n < 3:
        return ""
    best, where = 0.0, (0, 0)
    wanted = set(want)
    min_overlap = 0.5 * n
    # Only candidate window starts containing at least min_overlap distinct words from `want` can qualify.
    counts: dict[int, int] = {}
    for w in wanted:
        occs = positions.get(w)
        if not occs:
            continue
        last_start = -1
        for pos in occs:
            lo = pos - n
            if lo < 0:
                lo = 0
            if lo <= last_start:
                lo = last_start + 1
            for start in range(lo, pos + 1):
                counts[start] = counts.get(start, 0) + 1
            last_start = pos
    sizes = tuple({n, n - 1, n + 1})
    for i in sorted(k for k, c in counts.items() if c >= min_overlap):
        for size in sizes:
            if size < 2 or i + size > total:
                continue
            window = words[i:i + size]
            if len(wanted.intersection(window)) < min_overlap:
                continue
            alike = SequenceMatcher(None, want, window, autojunk=False).ratio()
            if alike > best:
                best, where = alike, (i, i + size)
    return cut(*where) if best >= CLOSE else ""


def as_written(said: str, page: str) -> str:
    """The page's own words for something quoted from memory, or "" if there is nothing like it on the page."""
    return _as_written_indexed(said, page, _index_page(page))


def _settle(
    opened: str,
    inside: str,
    closed: str,
    page: str,
    index: tuple[list[tuple[int, int, str]], list[str], dict[str, list[int]]] | None = None,
) -> str:
    word_count = len(_WORD.findall(inside))
    if word_count < 2:
        return opened + inside + closed
    real = _as_written_indexed(inside, page, index if index is not None else _index_page(page))
    if real:
        tail = inside.rstrip()[-1:]  # a comma that the sentence around it needed stays inside the marks
        return f"“{real}{',' if tail == ',' else ''}”"
    return inside if word_count >= 3 else opened + inside + closed


def true_quotes(events: Iterable[dict[str, Any]], page: str) -> Iterator[dict[str, Any]]:
    """Pass a streamed reply on, with everything in quotation marks checked against the page."""
    held = ""
    page_index: tuple[list[tuple[int, int, str]], list[str], dict[str, list[int]]] | None = None
    for event in events:
        if "text" not in event:
            if held and ("done" in event or "error" in event):
                yield {"text": held}
                held = ""
            yield event
            continue
        held += event["text"]
        out = ""
        while held:
            at = min((i for i in (held.find(mark) for mark in _PAIRS) if i >= 0), default=-1)
            if at < 0:
                out, held = out + held, ""
                break
            shut = held.find(_PAIRS[held[at]], at + 1)
            if shut < 0:
                if len(held) - at > LONGEST:
                    out, held = out + held[:at + 1], held[at + 1:]
                    continue
                out, held = out + held[:at], held[at:]
                break
            if page_index is None:
                page_index = _index_page(page)
            out += held[:at] + _settle(held[at], held[at + 1:shut], held[shut], page, page_index)
            held = held[shut + 1:]
        if out:
            yield {**event, "text": out}
    if held:
        yield {"text": held}


__all__ = ["as_written", "true_quotes"]
