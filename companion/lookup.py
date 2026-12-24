"""Looking something up, only when the writer says so.

This is the only time the running app reaches past this computer, apart from fetching a model you asked for. It sends a few words to Wikipedia, and nothing
else: no page, no name, no book. The companion may suggest words when it doesn't know something, but only a click sends them."""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Iterator

LONGEST = 80
MARK = "LOOK UP:"
# Said after a question that may be about the real world. A small model minds what is said last, and forgets it when told in general.
MAY_ASK = (
    "\n\n(If this asks about something in the real world and you aren't sure of the answer, don't guess and don't retell the page. Say in one sentence that you aren't sure, "
    f"then end with a line that reads {MARK} and two to six words for an encyclopedia, without the names of people in these pages. If it only asks about the page, just answer.)"
)
_FACT = re.compile(
    r"\b(((did|were|was|are|is|do|does|has|have) )?(people|there|anyone|anybody|somebody|they) (ever|really|actually|still)|is it true|in real life|real(ly)? (place|exist\w*)|existed|exists?|"
    r"historical(ly)?|accurate|when (did|was|were)|where (is|was|are)|what (is|was|are|were) an?|who was|how (do|does|did|long ago|far|old|many)|(which|what) (year|century)|"
    r"what (do|did) (they|people) call)\b", re.I)
# The page, or something in it: that is a question the companion can answer by reading.
_PAGE = re.compile(r"\b(this|my|the) (page|piece|letter|postcard|email|note|scene|line|sentence|paragraph|ending|opening|story|book|poem|title)\b|\bdo I\b|\bshould I\b", re.I)
_SCRIPTS = (("hi", "\u0900", "\u097f"), ("ur", "\u0600", "\u06ff"), ("bn", "\u0980", "\u09ff"), ("pa", "\u0a00", "\u0a7f"), ("ta", "\u0b80", "\u0bff"))


def trusted() -> ssl.SSLContext:
    """The usual certificates. A Python from python.org may not find a Mac's own, so point at them."""
    context = ssl.create_default_context()
    if not context.cert_store_stats()["x509_ca"] and Path("/etc/ssl/cert.pem").exists():
        context.load_verify_locations("/etc/ssl/cert.pem")
    return context


def asks_for_a_fact(question: str) -> bool:
    return bool(_FACT.search(question)) and not _PAGE.search(question)


def few_words(text: str) -> str:
    """What would be sent, exactly as it is shown to the writer first."""
    words = " ".join(re.sub(r"[\x00-\x1f\"“”*`<>{}\[\]|]+", " ", text).split()).strip(" .,;:!?-–—'")
    return words if len(words) <= LONGEST else words[:LONGEST].rsplit(" ", 1)[0]


def _where(words: str) -> str:
    return next((code for code, low, high in _SCRIPTS if any(low <= c <= high for c in words)), "en") + ".wikipedia.org"


def look_up(words: str, timeout: float = 12) -> dict[str, Any]:
    """The start of the encyclopedia article that fits best. {"title": ""} when nothing does."""
    words = few_words(words)
    if not words:
        raise ValueError("Say what to look up.")
    host = _where(words)
    query = urllib.parse.urlencode({
        "action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrsearch": words, "gsrlimit": 4,
        "prop": "extracts|info|pageprops", "exintro": 1, "explaintext": 1, "exlimit": 4, "inprop": "url", "ppprop": "disambiguation", "redirects": 1,
    })
    request = urllib.request.Request(f"https://{host}/w/api.php?{query}", headers={"User-Agent": "Afterimage (desktop writing app)", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=trusted()) as reply:
            got = json.loads(reply.read(2_000_000))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ConnectionError("Wikipedia couldn't be reached. Your page is fine; try again when you're online.") from exc
    found = (got.get("query") or {}).get("pages") or []
    pages = sorted(found.values() if isinstance(found, dict) else found, key=lambda p: p.get("index", 99))
    good = [p for p in pages if (p.get("extract") or "").strip() and "disambiguation" not in (p.get("pageprops") or {})]
    if not good:
        return {"words": words, "title": "", "text": "", "url": "", "from": host}
    best = good[0]
    link = best.get("fullurl", "")
    return {"words": words, "title": best["title"], "text": _start(best["extract"]), "url": link if link.startswith(f"https://{host}/") else f"https://{host}/", "from": host}


def _start(text: str, most: int = 900) -> str:
    text = " ".join(text.split())
    if len(text) <= most:
        return text
    cut = max(text.rfind(end, 0, most) for end in (". ", "। ", "۔ ", "! ", "? "))
    return text[: cut + 1] if cut > most // 3 else text[:most].rsplit(" ", 1)[0] + "…"


_MARKS = (MARK, MARK.capitalize())
_FOUND = re.compile(rf"[\s*_\"“(\[]*(?:{'|'.join(_MARKS)})")
_MAYBE = re.compile("[\\s*_\"“(\\[]*(?:" + "|".join(re.escape(m[:n]) for m in _MARKS for n in range(len(m) - 1, 0, -1)) + ")?$")


def hold_back(events: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Pass a streamed reply on, but turn a closing "LOOK UP: words" into {"lookup": words} instead of speech."""
    held, asked = "", None
    for event in events:
        if "text" not in event:
            yield event
            continue
        if asked is not None:
            asked += event["text"]
            if few_words(asked.rpartition("\n")[0]) or len(asked) > 300:
                break  # the words are complete, so there is nothing left to wait for
            continue
        held += event["text"]
        found = _FOUND.search(held)
        # Until it is clear that the mark isn't starting, its first letters wait here.
        end = found.start() if found else _MAYBE.search(held).start()
        said, rest = held[:end], held[found.end():] if found else held[end:]
        held, asked = ("", rest) if found else (rest, None)
        if said:
            yield {**event, "text": said}
    if held.strip():
        yield {"text": held.rstrip()}
    words = few_words(next((ln for ln in (asked or "").splitlines() if few_words(ln)), ""))
    if words:
        yield {"lookup": words}


__all__ = ["LONGEST", "MARK", "MAY_ASK", "asks_for_a_fact", "few_words", "hold_back", "look_up", "trusted"]
