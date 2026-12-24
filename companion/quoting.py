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


def as_written(said: str, page: str) -> str:
    """The page's own words for something quoted from memory, or "" if there is nothing like it on the page."""
    want = [_plain(w) for w in _WORD.findall(said)]
    here = [(m.start(), m.end(), _plain(m.group())) for m in _WORD.finditer(page)]
    if not want or not here:
        return ""
    words = [w for _, _, w in here]
    n = len(want)

    def cut(i: int, j: int) -> str:
        end = here[j - 1][1]
        # The full stop or question mark belongs to the line, if the quotation had one.
        while end < len(page) and page[end] in ".?!…।۔؟" and said.rstrip()[-1:] in ".?!…।۔؟":
            end += 1
        return " ".join(page[here[i][0]:end].split())

    for i in range(len(words) - n + 1):
        if words[i] == want[0] and words[i:i + n] == want:
            return cut(i, i + n)
    if n < 3:
        return ""
    best, where = 0.0, (0, 0)
    wanted = set(want)
    for i in range(len(words)):
        for size in {n, n - 1, n + 1}:
            window = words[i:i + size]
            if len(window) < size or size < 2 or len(wanted.intersection(window)) < 0.5 * n:
                continue
            alike = SequenceMatcher(None, want, window, autojunk=False).ratio()
            if alike > best:
                best, where = alike, (i, i + size)
    return cut(*where) if best >= CLOSE else ""


def _settle(opened: str, inside: str, closed: str, page: str) -> str:
    if len(_WORD.findall(inside)) < 2:
        return opened + inside + closed
    real = as_written(inside, page)
    if real:
        tail = inside.rstrip()[-1:]  # a comma that the sentence around it needed stays inside the marks
        return f"“{real}{',' if tail == ',' else ''}”"
    return inside if len(_WORD.findall(inside)) >= 3 else opened + inside + closed


def true_quotes(events: Iterable[dict[str, Any]], page: str) -> Iterator[dict[str, Any]]:
    """Pass a streamed reply on, with everything in quotation marks checked against the page."""
    held = ""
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
            out += held[:at] + _settle(held[at], held[at + 1:shut], held[shut], page)
            held = held[shut + 1:]
        if out:
            yield {**event, "text": out}
    if held:
        yield {"text": held}


__all__ = ["as_written", "true_quotes"]
