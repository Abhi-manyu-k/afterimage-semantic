"""The companion on the daily page: it brings back your own lines and asks questions.

Two rules hold throughout. It never drafts the page for the writer, and anything
shown as a quotation is copied from the writer's text and checked against it.
Everything except conversation works without a language model.
"""

from __future__ import annotations

import math
import random
import re
from collections import Counter
from datetime import date as Date
from datetime import timedelta
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Iterator

from . import ends
from .journal import Journal, parse_day
from .quoting import true_quotes
from .multilingual import split_sentences_with_spans

if TYPE_CHECKING:
    from .llm import LocalLLMClient

PAGE_CHARS = 4500
PAGE_STEP = 1000
HISTORY_CHARS = 2500
HISTORY_TURNS = 12
MAX_PASSAGES = 4000

OPENINGS = (
    "What was the first sound you noticed today?",
    "Describe the room as if you were leaving it for good.",
    "What did you almost say yesterday?",
    "Which small thing has been bothering you for longer than it should?",
    "Who have you been arguing with in your head?",
    "What does your body know this morning that you haven't admitted?",
    "What did someone's hands look like?",
    "What would you write if nobody could ever find this?",
    "What have you stopped noticing about where you live?",
    "What are you waiting for permission to do?",
    "Start with the weather. Then tell the truth.",
    "What did you dream, or what do you wish you had?",
    "What is the oldest object within reach, and how did it get here?",
    "What are you tired of explaining?",
    "Which conversation would you like to have again, slower?",
    "What smelled like home, the last time something did?",
    "Write down one thing you know now that you didn't last week.",
    "What are you pretending is fine?",
    "Whose voice do you hear when you hesitate?",
    "What was good yesterday that you haven't told anyone about?",
    "What would today look like if it went quietly right?",
    "Describe a door you have not opened in years.",
    "What did you last change your mind about?",
    "What are you carrying that belongs to someone else?",
)

ASKS = {
    "question": "Ask me the one question about this page that I would most want to answer next.",
    "avoiding": "What am I circling on this page without saying it? Quote the few words that make you think so, then ask me one question about it.",
    "alive": "Which single sentence on this page is most alive? Quote it exactly, then say why in one sentence.",
    "mirror": "Tell me back, in two plain sentences, what this page is really about.",
}

SYSTEM_PROMPT = (
    "You are a quiet reading companion beside someone's private page. You are not the writer. "
    "Never write, continue or rewrite their text, even if it seems helpful, unless they directly ask you to. "
    "Answer in at most three short sentences. Be specific to what is on the page and quote their exact words when you refer to them. "
    "Ask at most one question. No praise, no summaries nobody asked for, no advice nobody asked for, no lists, no headings. "
    "Do not state anything about their life that is not on the page. Reply in the language they are writing in. "
    "If they say they may hurt themselves or are in danger, set all of this aside: say plainly that you are only a program on their computer, "
    "and ask them to contact local emergency services or someone they trust right now."
)

_STOP = frozenset(
    """a about after again all also am an and any are around as at back be because been before being but by came can
    could did do does doing don down each even ever every few for from get go going got had has have having he her here
    hers him his how i if in into is it its just know like little made make many me more most much my myself never no not
    now of off on one only or other our out over own quite really said same say see she should so some something still
    such than that the their them then there these they thing things this those though through to today too two under
    until up us very want was way we well went were what when where which while who why will with would yes yet you your
    yesterday morning day time think feel felt write writing wrote page""".split()
)
_WORD_RE = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)


def sentences(text: str) -> list[str]:
    out = []
    for sent, _, _ in split_sentences_with_spans(text or ""):
        cleaned = sent.strip()
        if _WORD_RE.search(cleaned):
            out.append(cleaned)
    return out


def _terms(text: str) -> set[str]:
    out = set()
    for word in _WORD_RE.findall(text.lower()):
        word = word.replace("’", "'").split("'")[0]
        if word in _STOP or (word.isascii() and len(word) < 3):
            continue
        # Light English folding so "kettles" meets "kettle".
        if word.isascii():
            for suffix in ("ing", "ed", "es", "s"):
                if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                    word = word[: -len(suffix)]
                    break
            word = word.rstrip("e")
        out.add(word)
    return out


def when_label(then: Date, now: Date) -> str:
    gap = (now - then).days
    if gap == 1:
        return "yesterday"
    if 1 < gap < 7:
        return f"on {then:%A}"
    text = f"on {then.day} {then:%B}"
    return text if then.year == now.year else f"{text} {then.year}"


def _anniversary(now: Date, months: int) -> Date | None:
    index = now.year * 12 + now.month - 1 - months
    try:
        return Date(index // 12, index % 12 + 1, now.day)
    except ValueError:
        return None


LEFT_OPEN = {"later": "You put this off", "aside": "You changed the subject", "unsaid": "You left this unsaid", "almost": "You wondered about this", "unknown": "You didn't know"}


def afterimages(journal: Journal, day: str) -> list[dict[str, str]]:
    """Lines of the writer's own from earlier pages, most fitting first."""
    now = parse_day(day)
    earlier = {d["date"]: d for d in journal.list_days() if d["date"] < day}
    if not earlier:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(kind: str, date: str, line: str, label: str) -> None:
        line = line.strip()
        if line and line not in seen:
            seen.add(line)
            out.append({"kind": kind, "date": date, "line": line, "label": label})

    for months, label in ((12, "A year ago today"), (1, "A month ago today")):
        then = _anniversary(now, months)
        page = earlier.get(then.isoformat()) if then else None
        if page:
            add("anniversary", page["date"], page["kept_line"] or pick_line(page["body"]), label)

    last = earlier[max(earlier)]
    last_when = when_label(parse_day(last["date"]), now)
    closing = sentences(last["body"])
    if closing:
        add("last", last["date"], closing[-1], f"Where you left off {last_when}")

    since = (now - timedelta(days=21)).isoformat()
    for date in sorted((d for d in earlier if d >= since), reverse=True):
        questions = [s for s in sentences(earlier[date]["body"]) if s.endswith(("?", "؟"))]
        if questions:
            add("question", date, questions[-1], f"You asked {when_label(parse_day(date), now)}")
            break

    # Something they put off or turned away from in the last three weeks.
    for date in sorted((d for d in earlier if d >= since), reverse=True):
        left = sorted((e for e in ends.of(earlier[date]["body"]) if e[0] in LEFT_OPEN), key=lambda e: ends.STRENGTH[e[0]])
        if left:
            kind, line = left[0]
            add("open", date, line, f"{LEFT_OPEN[kind]} {when_label(parse_day(date), now)}")
            break

    kept = [d for d in earlier.values() if d["kept_line"]]
    random.Random(day).shuffle(kept)
    for page in kept[:3]:
        add("kept", page["date"], page["kept_line"], f"A line you kept {when_label(parse_day(page['date']), now)}")
    return out


def opening(journal: Journal, day: str, skip: int = 0) -> str:
    """A prompt from the built-in list, stable for the day and different on each request."""
    order = list(OPENINGS)
    random.Random(f"opening:{day}").shuffle(order)
    return order[skip % len(order)]


def pick_line(body: str, skip: int = 0) -> str:
    """Pick one sentence worth keeping: neither a fragment nor a paragraph, with uncommon words."""
    options = sentences(body)
    if not options:
        return ""
    option_terms = [_terms(s) for s in options]
    counts = Counter(t for terms in option_terms for t in terms)

    def score(item: tuple[int, str]) -> float:
        idx, text = item
        words = len(text.split())
        fit = 1.0 if 6 <= words <= 24 else 0.45 if words < 40 else 0.2
        terms = option_terms[idx]
        rarity = sum(1 / counts[t] for t in terms) / max(4, words)
        return fit * (0.4 + rarity)

    ranked = sorted(enumerate(options), key=lambda item: (-score(item), item[0]))
    return ranked[skip % len(ranked)][1]


@lru_cache(maxsize=512)
def _day_sentence_terms(body: str) -> tuple[tuple[str, frozenset[str]], ...]:
    return tuple((s, frozenset(_terms(s))) for s in sentences(body) if len(s.split()) >= 5)


def echo(journal: Journal, day: str, encoder: Any = None) -> dict[str, Any] | None:
    """Find one earlier sentence that resonates with this page, or nothing if none truly does."""
    now = parse_day(day)
    body = journal.get_day(day)["body"]
    here = sentences(body)
    indexed: list[tuple[str, str, frozenset[str]]] = []
    for d in reversed(journal.list_days()):
        if d["date"] >= day:
            continue
        for s, terms in _day_sentence_terms(d["body"]):
            indexed.append((d["date"], s, terms))
            if len(indexed) >= MAX_PASSAGES:
                break
        if len(indexed) >= MAX_PASSAGES:
            break
    if not here or not indexed:
        return None

    best: tuple[float, str, str] | None = None
    if encoder is not None:
        chosen = here[-60:]
        ours = encoder.encode(chosen, normalize_embeddings=True)
        theirs = encoder.encode([s for _, s, _ in indexed], normalize_embeddings=True)
        grid = theirs @ ours.T
        row = int(grid.max(axis=1).argmax())
        if float(grid[row].max()) >= 0.45:
            best = (float(grid[row].max()), indexed[row][0], indexed[row][1])
    if best is None:
        frequency = Counter(t for _, _, terms in indexed for t in terms)
        page_terms = _terms(body)
        n_indexed = len(indexed)
        for date, line, terms in indexed:
            shared = terms & page_terms
            if len(shared) < 2:
                continue
            weight = sum(math.log((n_indexed + 1) / frequency[t]) + 1 for t in shared)
            score = weight / math.sqrt(len(terms) + 3)
            if best is None or score > best[0]:
                best = (score, date, line)
    if best is None:
        return None
    return {"date": best[1], "line": best[2], "label": when_label(parse_day(best[1]), now)}


def _tail(text: str, limit: int) -> str:
    return text if len(text) <= limit else "…" + text[-limit:]


def _steady_tail(text: str, limit: int, step: int = PAGE_STEP) -> str:
    """The end of a page that is still being written. Where it begins moves only once in a while, and not with every letter:
    a model that sees the same beginning again doesn't have to read it again."""
    start = max(0, len(text) - limit) // step * step
    return "…" + text[start:] if start else text


def lately(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """As much of a conversation as the model is reminded of: always the last HISTORY_TURNS or HISTORY_CHARS of it, whichever is
    less, and up to half as much again. Old turns leave several at once, for the same reason that a page is cut in steps."""

    def over(part: list[dict[str, Any]], times: float) -> bool:
        return len(part) > HISTORY_TURNS * times or sum(len(m["content"]) for m in part) > HISTORY_CHARS * times

    start = 0
    for end in range(1, len(history) + 1):
        if over(history[start:end], 1.5):
            while over(history[start:end], 1):
                start += 1
    return history[start:]


def build_messages(page: str, history: list[dict[str, Any]], ask: str, system: str = SYSTEM_PROMPT) -> list[dict[str, str]]:
    """Assemble a prompt small enough for a modest local model, with strictly alternating turns."""
    label = "Their page so far" if system is SYSTEM_PROMPT else "Their notes"
    system = system + f"\n\n{label}:\n\"\"\"\n" + (_steady_tail(page.strip(), PAGE_CHARS) or "(blank)") + "\n\"\"\""
    turns = [{"role": item["role"], "content": item["content"]} for item in history]
    turns.append({"role": "user", "content": ask})
    merged: list[dict[str, str]] = []
    for turn in turns:
        if not merged and turn["role"] == "assistant":
            system += f"\n\nYou said earlier: {turn['content']}"
        elif merged and merged[-1]["role"] == turn["role"]:
            merged[-1]["content"] += "\n\n" + turn["content"]
        else:
            merged.append(turn)
    return [{"role": "system", "content": system}, *merged]


def talk(
    journal: Journal, llm: LocalLLMClient, scope: str, page: str, ask: str, shown: str | None = None,
    system: str = SYSTEM_PROMPT, may_look: bool = False, ahead: bool = False,
) -> Iterator[dict[str, Any]]:
    """Stream a reply. The exchange is remembered only once some answer has arrived.

    With `ahead`, nothing has been asked yet: the model only reads everything that comes before the question."""
    from .lookup import MAY_ASK, asks_for_a_fact, hold_back  # not needed to open a page, and slow to bring in

    history = lately(journal.messages(scope, limit=1000))
    if ahead:
        yield from llm.read_ahead(build_messages(page, history, "…", system))
        return
    said: list[str] = []
    model = ""
    messages = build_messages(page, history, ask, system)
    # Only when the writer asks something of their own. The ready-made questions are about the page, and need no facts.
    may_look = may_look and journal.settings()["lookups"] == "ask"
    if may_look and asks_for_a_fact(shown or ask):
        messages[-1]["content"] += MAY_ASK
    try:
        spoken = hold_back(llm.stream(messages)) if may_look else llm.stream(messages)
        # Only what the writer said counts. A line it made up itself is no truer the second time.
        theirs = [page, ask, *(m["content"] for m in history if m["role"] == "user")]
        for event in true_quotes(spoken, "\n".join(theirs)):
            if "text" in event:
                said.append(event["text"])
            model = event.get("model", model)
            yield event
    finally:
        reply = "".join(said).strip()
        if reply:
            journal.add_message(scope, "user", shown or ask)
            journal.add_message(scope, "assistant", reply, model)


def ask_opening(journal: Journal, llm: LocalLLMClient, day: str) -> str | None:
    """One question drawn from the writer's recent pages, or None if the model can't provide one."""
    recent = [d for d in journal.list_days() if d["date"] < day][-3:]
    if not recent:
        return None
    pages = "\n\n".join(f"[{d['date']}]\n{_tail(d['body'].strip(), 1400)}" for d in recent)
    result = llm.generate(
        "You read someone's recent private pages and ask one question to begin today's page. "
        "Ask about something specific and unfinished in them: a person, an object, a decision, a thing mentioned once. "
        "Reply with the question only, under 25 words, in the language they write in. No greeting, no quotation marks.",
        f"Recent pages:\n\n{pages}",
        max_tokens=60,
        temperature=0.8,
        timeout=12,
        polite=True,
    )
    lines = [ln.strip().strip('"“”') for ln in (result["text"] or "").splitlines() if ln.strip()]
    line = lines[-1] if lines else ""
    return line if 0 < len(line) <= 260 else None
