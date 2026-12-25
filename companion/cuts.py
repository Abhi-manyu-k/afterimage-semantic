"""What was cut from a page. Earlier versions of every page are kept anyway, so nothing has to be put aside while writing:
the lines that were on the page once, and aren't now, are looked for when somebody asks.

A line that was only reworded or moved is still there, and one that was caught half typed never was a line. Neither counts."""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache
from typing import Any

from .multilingual import split_sentences_with_spans

ALIKE = 0.72  # as many words in common as this, and it is the same line said better
MOST = 60  # passages, the newest first
_EDGES = ".,;:!?…\"'“”‘’«»()[]{}*_-–—।॥؟۔،"
_STOPS = ".!?…।॥؟۔"
_ENDS = tuple(_STOPS + "\"”’)")


@lru_cache(maxsize=400)
def _lines(text: str) -> tuple[tuple[tuple[str, ...], int, int], ...]:
    """Every sentence by its words alone, and where it stands."""
    out = []
    for sentence, start, end in split_sentences_with_spans(text):
        words = tuple(w for w in (raw.strip(_EDGES) for raw in sentence.casefold().split()) if w)
        if words:
            out.append((words, start, end))
    return tuple(out)


def _flat(lines: Any) -> str:
    return f" {' '.join(' '.join(words) for words, *_ in lines)} "


def _half(short: tuple[str, ...], long: tuple[str, ...]) -> bool:
    """Whether `short` is `long`, caught before it was finished. Its last word may have been in the middle of being typed."""
    return 1 < len(short) <= len(long) and short[:-1] == long[: len(short) - 1] and long[len(short) - 1].startswith(short[-1])


def _rest(words: tuple[str, ...], there: dict[tuple[str, ...], tuple[int, int]], text: str, start: int, end: int, alone: bool) -> dict[str, Any]:
    """Only part of a line may have been cut: how it began or how it ended is still on the page. Then just the part that went
    counts, and it goes back right there. A word or two could be anybody's, so those only count where the line stood (`alone`)."""
    for kept in range(len(words) - 3, 0 if alone else 2, -1):
        if (whole := words[:kept]) in there or (tail := words[-kept:]) in there:
            at = [m for m in re.finditer(r"\S+", text[start:end]) if m[0].strip(_EDGES)]
            if whole in there:
                return {"start": start + at[kept].start(), "end": end, "after": whole}
            return {"start": start, "end": start + at[len(words) - kept - 1].end(), "before": tail}
    return {"start": start, "end": end}


def _alike(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    if min(len(a), len(b)) * 2 < ALIKE * (len(a) + len(b)):
        return False
    return 2 * sum((Counter(a) & Counter(b)).values()) >= ALIKE * (len(a) + len(b))


def _js(text: str, at: int) -> int:
    """The same place, counted the way a browser counts."""
    return at + sum(ord(c) > 0xFFFF for c in text[:at])


def cut_from(now: str, earlier: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """The passages that are gone from a page, out of its (when, text) versions, newest first. `put` is what to type at `at` to
    have one back where it was."""
    here = _lines(now)
    page = _flat(here)
    there = {words: (start, end) for words, start, end in here}
    seen: set[tuple[str, ...]] = set(there)
    found: list[dict[str, Any]] = []  # one for each line that is gone
    follows = {(here[i - 1][0] if i else ()): words for i, (words, _, _) in enumerate(here)}  # what comes after each line now
    for version, (_, text) in enumerate(earlier):
        lines = _lines(text)
        for n, (words, start, end) in enumerate(lines):
            if words in seen:
                continue
            seen.add(words)
            whole = text[start:end].rstrip().endswith(_ENDS)
            if len(words) < (2 if whole else 4) or f" {' '.join(words)}{' ' if whole else ''}" in page:
                continue
            if any(_half(words, line) or _alike(words, line) for line in there):
                continue
            again = next((f for f in found if _half(words, f["words"]) or _half(f["words"], words) or _alike(words, f["words"])), None)
            line = {"words": words, "version": version, "n": n, "after": None, "before": None, **_rest(words, there, text, start, end, follows.get(lines[n - 1][0] if n else (), ())[:1] == words[:1])}
            if again is None:
                found.append(line)
            elif len(words) > len(again["words"]):  # it was caught on its way out, and this is all of it
                again.update(line)
    found.sort(key=lambda f: (f["version"], f["n"]))
    out: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []
    for line in [*found, None]:
        if run and (line is None or line["version"] != run[-1]["version"] or line["n"] != run[-1]["n"] + 1 or line["after"] or run[-1]["before"]):
            when, text = earlier[run[0]["version"]]
            out.append({"text": text[run[0]["start"]:run[-1]["end"]].strip(), "when": when, **_back(now, there, text, run)})
            run = []
        if line:
            run.append(line)
    return out[:MOST]


def _back(now: str, there: dict[tuple[str, ...], tuple[int, int]], text: str, run: list[dict[str, Any]]) -> dict[str, Any]:
    """Where a passage goes: after the line that came before it, or else before the one that followed, or else at the end."""
    lines, first, last = _lines(text), run[0], run[-1]
    said = text[first["start"]:last["end"]].strip()
    if first["after"]:
        start, end = there[first["after"]]
        inside = start + len(now[start:end].rstrip(_STOPS))
        return {"at": _js(now, inside), "put": " " + (said.rstrip(_STOPS) if inside < end else said)}
    if last["before"]:
        return {"at": _js(now, there[last["before"]][0]), "put": said + " "}
    before = text[lines[first["n"] - 1][2]:first["start"]] if first["n"] else "\n\n"
    after = text[last["end"]:lines[last["n"] + 1][1]] if last["n"] + 1 < len(lines) else "\n\n"
    before, after = (gap if gap and not gap.strip() else " " for gap in (before, after))
    for words, _, _ in reversed(lines[: first["n"]]):
        if words in there:
            at = there[words][1]
            return {"at": _js(now, at), "put": before + said + ("" if not now[at:] or now[at].isspace() else after)}
    for words, _, _ in lines[last["n"] + 1:]:
        if words in there:
            at = there[words][0]
            return {"at": _js(now, at), "put": said + after}
    kept = now.rstrip()
    return {"at": _js(now, len(kept)), "put": ("\n\n" if kept else "") + said}


__all__ = ["cut_from"]
