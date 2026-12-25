"""What to call a page that has no title, and when it says it was written. Both are read from the page, and nothing is guessed:
a time that isn't a date ("the week of the storm") stays without one."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTH = r"(?P<m>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_YEAR = r"(?P<y>1\d{3}|2[01]\d{2})"
_WRITTEN = (
    re.compile(rf"\b{_YEAR}[-/.](?P<n>\d{{1,2}})[-/.](?P<d>\d{{1,2}})\b"),
    re.compile(r"\b(?P<d>\d{1,2})\s?[./-]\s?(?P<n>\d{1,2})\s?[./-]\s?(?P<y>[12]\d{3}|\d{2})\b"),
    re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+{_MONTH},?\s+{_YEAR}\b", re.I),
    re.compile(rf"\b{_MONTH}\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+{_YEAR}\b", re.I),
    re.compile(rf"\b{_MONTH},?\s+{_YEAR}\b", re.I),
    re.compile(rf"\b{_YEAR}\b"),
)
_CLOCK = re.compile(r"\b(?P<h>\d{1,2})(?:[:.](?P<min>\d{2}))?\s*(?P<half>[ap])\.?m\b|\b(?P<h24>[01]?\d|2[0-3])[:.](?P<min24>[0-5]\d)\b", re.I)
_GREETING = 3  # "Dear Mara," and nothing longer


def read_when(label: str | None) -> dict[str, Any] | None:
    """The date in "03.11.2026", "3 Nov 2026, late", "November 2026" or "2026". The day comes before the month, unless that
    can't be. `key` sorts them: the year, and how far into it. None when there is no date to read."""
    label = label or ""
    for form in _WRITTEN:
        found = form.search(label)
        if not found:
            continue
        got = found.groupdict()
        year = int(got["y"]) + (0 if len(got["y"]) == 4 else 2000 if int(got["y"]) < 50 else 1900)
        month = int(got["n"]) if got.get("n") else next((i for i, m in enumerate(MONTHS, 1) if got.get("m") and m.startswith(got["m"].lower()[:3])), 0)
        day = int(got["d"]) if got.get("d") else 0
        if month > 12 >= day:
            day, month = month, day
        try:
            into = date(year, month or 1, day or 1).timetuple().tm_yday - 1
        except ValueError:
            continue
        clock = _CLOCK.search(label[: found.start()] + " " + label[found.end():]) if day else None
        hours = 0.0
        if clock:
            hour = int(clock["h"] or clock["h24"])
            if clock["half"]:
                hour = hour % 12 + (12 if clock["half"].lower() == "p" else 0)
            hours = min(hour, 23) + int(clock["min"] or clock["min24"] or 0) / 60
        said = " ".join(str(x) for x in (day or "", MONTHS[month - 1].capitalize() if month else "", year) if x)
        return {"key": round(year + (into + hours / 24) / 366, 7), "said": said}
    return None


def past_greeting(body: str) -> str:
    """What a page says after "Dear Mara,"."""
    body = body.strip()
    greeting, _, rest = body.partition("\n")
    return rest.strip() if rest.strip() and len(greeting.split()) <= _GREETING and greeting.rstrip().endswith((",", ":", "!")) else body


_FIRST_SENT_RE = re.compile(r"(.+?[.!?…]+[\"”’)]*)(?=\s)")


def called(piece: dict[str, Any], most: int = 44) -> str:
    """What to call a page: its title, its subject, or how it begins. "" when there is nothing on it."""
    said = (piece.get("title") or piece.get("subject") or "").strip()
    if not said:
        words = " ".join(past_greeting((piece.get("body") or "").lstrip()[:3000]).split())  # it is in how a page begins
        first = _FIRST_SENT_RE.match(words)
        said = first[1] if first and len(first[1]) <= most and len(first[1].split()) > 2 else words
    if not said and piece.get("tracks"):
        said = piece["tracks"][0].get("title") or ""
    return said if len(said) <= most else said[:most].rsplit(" ", 1)[0].rstrip(",;:—– ") + "…"



A_LINE = 25  # characters gone from one place at once: about a line


def lost(before: str, after: str) -> int:
    """How many characters went from a text, or were written over, between one version and the next."""

    def same(a: str, b: str, most: int) -> int:
        low, high = 0, most
        while low < high:
            half = (low + high + 1) // 2
            if a[low:half] == b[low:half]:
                low = half
            else:
                high = half - 1
        return low

    short = min(len(before), len(after))
    start = same(before, after, short)
    return len(before) - start - same(before[::-1], after[::-1], short - start)


def worth_keeping(kept: str | None, now: str, new: str) -> tuple[bool, bool]:
    """A page read `now` and is about to read `new`; `kept` is the last version put aside. Whether `now` has to be put aside too,
    and whether `kept` still has to be there.

    What went a word at a time went as much as what went at once. So the wording from before a cut is put aside as soon as the cut
    begins, and let go again if it ends after a few letters."""
    gone = lost(now, new)
    keep = gone >= A_LINE or (gone > 0 and lost(new, now) == 0)
    if kept is None or lost(now, kept):
        return keep, True
    if not lost(new, kept):  # still being cut from it, and it has all of this
        return False, True
    return keep, lost(kept, now) >= A_LINE


def name_of(piece: dict[str, Any]) -> str:
    """The same, for a sentence that needs something to say even about an empty page."""
    return called(piece) or f"an empty {piece.get('form') if piece.get('form') not in (None, 'prose') else 'page'}"


__all__ = ["called", "name_of", "past_greeting", "read_when"]
