"""The two who write to each other, as they already are on the page: how each of them writes, what they say about themselves,
what the other says about them, and what they never bring up.

Nothing here is guessed and no model is asked. A trait is a turn of phrase people use for what is usual with them ("I never keep
anything", "You always left first", "I'm afraid of…"), shown as the writer's own sentence with where it stands, and with something
to ask under it so that it can be built on. The phrases are English ones; how somebody writes is counted in any language."""

from __future__ import annotations

import re
from functools import lru_cache
from itertools import chain, zip_longest
from typing import TYPE_CHECKING, Any

from .ear import ENOUGH, SURE, Voice, words_in
from .multilingual import split_sentences_with_spans
from .world import World, fingerprint, heard, shorten, spoken

if TYPE_CHECKING:
    from .letters import Letters

_ADV = r"(?:(?:still|just|really|also|always|never|secretly|honestly|do|actually|even|only|once) )*"
_PAST = (r"(?:\w+ed|told|asked|said|got|saw|went|knew|had|did|came|found|heard|thought|meant|gave|wrote|made|took|left|sent|felt|met|"
         r"understood|forgot|spoke|brought|read|was|were|believed|noticed|seen|been)")
_WILL = r"(?:'ll|'d| will| would| won't| wouldn't)"

# In order: the first that fits says what kind of thing a line gives away. {i} is "i" or "you", {am} what goes with it.
_SIGNS: tuple[tuple[str, str], ...] = (
    ("fear", r"\b{i}(?:{am})(?: \w+)?(?: \w+)? (?:afraid|scared|terrified|frightened) (?:of|to(?! (?:say|report|tell you)\b))\b|\b{i} " + _ADV + r"(?:dread|fear)\b"),
    ("vow", r"\b{i}" + _WILL + r" (?:always|never)\b(?! forget)|\b{i} (?:promised (?:myself|yourself)|swore)\b"),
    ("hate", r"\b{i} " + _ADV + r"(?:hates?|hated|despised?|loathed?|resent(?:ed)?|can't stand|cannot stand|couldn't stand|can't bear|cannot bear|couldn't bear)\b"),
    ("ended", r"\b{i} used to\b|\b{i}(?:{am}|'ve)? (?:no longer|gave up|given up|stopped|quit)\b|\b{i} (?:don't|do not|can't) [^.?!,;]{0,60}\b(?:any ?more|any longer)\b"),
    ("want", r"\b{i}(?:'ve| have)? " + _ADV + r"(?:wanted|want|wished|wish|longed|long|dreamed|dreamt|dream)\b(?! to (?:tell|say|ask|write|let|thank|know|show|hear|send|check|see you|make sure|talk|add|apologi[sz]e)\b)(?! you\b)"),
    ("usual", r"\b{i}(?:{am}|'ve| have|'d| had| do| can| could| was| were)?(?: (?:have|had|could))? (?:almost )?(?:always|rarely|seldom|usually|often|hardly ever|(?:almost )?never(?! " + _PAST + r"\b| forget\b| mind\b))\b"
              r"|\b{i}(?:'ve| have) never (?!(?:seen|heard|met|been so|felt so|forgotten|told|said|asked|mentioned)\b)\w+"
              r"|\bevery (?:single )?(?:morning|night|evening|day|time|sunday|monday|tuesday|wednesday|thursday|friday|saturday|summer|winter|spring|year|week)\b(?! (?:that|last|this|for|until|we|you|they|he|she)\b)[^.?!]{0,40}\b{i} (?!was\b|were\b)|\b{i} (?!was\b|were\b)[^.?!]{0,50}\bevery (?:single )?(?:morning|night|evening|day|sunday|monday|tuesday|wednesday|thursday|friday|saturday|summer|winter|spring|year|week)\b(?! (?:that|last|this|for|until)\b)"),
    ("am", r"\b{i}(?:{am}) (?:the (?:only|kind|sort|type|one|worst|best|first|last)\b|not (?:a|the|as|very|much|good|brave|proud|kind|patient|like)\b|no good\b|(?:good|bad|terrible|hopeless|useless|better|worse) (?:at|with)\b|someone who\b|somebody who\b|a person who\b"
           r"|(?:proud|ashamed|jealous|stubborn|careful|careless|brave|a coward|a liar|kind|cruel|patient|impatient|lazy|shy|vain|greedy|proud of|like my|like your)\b)"
           r"|\b(?:everyone|everybody|people|they|nobody|my \w+|your \w+) (?:always |never |once )?(?:says?|said|thinks?|thought|tells?|told|calls?|called) (?:that )?(?:{me}|{i})\b"),
    ("love", r"\b{i} " + _ADV + r"(?:love|loved|adore|adored|miss)\b(?! (?:you|me|u|it here)\b)(?! to (?:hear|see) from\b)"),
    ("still", r"\b{i} still (?!(?:don't|do not|can't|cannot|haven't|have to|need to|remember|wonder|want to (?:tell|say|ask))\b)\w+"),
)


def _made(i: str, am: str, me: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    return tuple((kind, re.compile(sign.replace("{i}", i).replace("{am}", am).replace("{me}", me), re.I)) for kind, sign in _SIGNS)


_SELF = _made("i", r"'m| am|'ve been| have been| was", "me")
_YOU = _made("you", r"'re| are|'ve been| have been| were", "you")
_ME, _ANYBODY = re.compile(r"\b(?:i|me)\b", re.I), re.compile(r"\byou", re.I)
_THEM = re.compile(r"\b(?:always|never|rarely|seldom|usually|often|used to|hardly ever|no longer|hates?|hated|loves?|loved|wants?|wanted|(?:is|was) (?:the (?:kind|sort|type|only)|not|afraid|scared|good at|bad at)|can't stand|couldn't stand|every (?:morning|night|day|year))\b", re.I)
_LEANS = re.compile(r"^(?:it|that|this|but|and|so|which)\b|\b(?:it|them|that|this|there|so)(?:[.!,;…]|$| (?:every|always|again|anyway|away|too)\b)", re.I)  # means little without the line before it
_SPEECH = tuple("“\"‘«'")
STRENGTH = {kind: n for n, kind in enumerate(("fear", "vow", "am", "want", "usual", "ended", "hate", "love", "still"))}

# Under each kind, what could be asked about it. {name} is whose trait it is and {other} the one they write to.
ASKS: dict[str, tuple[tuple[str, str], ...]] = {
    "fear": (
        ("What has {name} done, so far, to keep away from it?", "People arrange whole lives around a fear, and call it taste."),
        ("It happens anyway. What does {name} do first?", "The first thing somebody does is who they are. The second is manners."),
        ("Does {other} know?", "A fear changes the moment one other person knows about it."),
    ),
    "vow": (
        ("What would it take for {name} to break that?", "A promise tells the reader exactly where to look."),
        ("Who was {name} when that was promised?", "The one who promises is never quite the one who has to keep it."),
        ("Who pays for it, if {name} keeps it?", "Somebody usually does, and usually it is someone else."),
    ),
    "am": (
        ("Who would laugh, hearing {name} say that?", "What people say about themselves is half of it. The rest is who disagrees."),
        ("When did {name} start to believe that?", "Nobody is born knowing what they are like. There was a day."),
        ("Write the one time it wasn't true.", "An exception shows a person better than the rule does."),
    ),
    "want": (
        ("What has {name} already done to get it?", "Wanting is a feeling. Doing something about it is a chapter."),
        ("What would {name} lose, if it came?", "Getting what you want is where a good deal of trouble begins."),
        ("Has {name} ever said this out loud?", "And to whom? That may be the letter."),
    ),
    "usual": (
        ("When did {name} do the opposite, just once?", "The day somebody goes against their own habit is usually a scene."),
        ("Where did {name} get that from?", "Every habit had a first day, and often another person in it."),
        ("Who has had to live with that?", "A trait gets interesting once it costs somebody something."),
    ),
    "ended": (
        ("What was the last time like?", "Nobody knows it is the last time. The reader will."),
        ("What came in its place?", "Something always moves into the empty room."),
        ("Would {name} have it back?", "The quick answer and the true one may differ."),
    ),
    "hate": (
        ("What does {name} do instead of saying so?", "People hide a dislike badly, and in their own way."),
        ("Who does {name} put up with it for?", "That is a love story, told sideways."),
        ("When did that start?", "It is rarely about the thing itself."),
    ),
    "love": (
        ("What would {name} give up to keep it?", "The answer tells you what comes second."),
        ("When did {name} last have it, or do it, or see it?", "The distance since then is worth a paragraph."),
        ("Who thinks that is silly?", "What we love in spite of somebody says the most."),
    ),
    "still": (
        ("What would make {name} stop?", "“Still” means there was a day it could have ended."),
        ("Who would be surprised to hear it?", "What somebody has kept up in secret is a small gift to a reader."),
    ),
    "told": (
        ("Is {other} right about that?", "What we are told about ourselves can be truer than what we would say."),
        ("What did {name} think, reading that?", "The answer to a letter begins long before anybody writes it."),
        ("What would {name} say {other} has got wrong?", "Two people who know each other well are each a little out of date."),
    ),
    "page": (
        ("When did {name} do the opposite, just once?", "The day somebody goes against their own habit is usually a scene."),
        ("What would {name} say to that?", "You have told it from outside. They might tell it differently."),
        ("Who has had to live with that?", "A trait gets interesting once it costs somebody something."),
    ),
    "silent": (
        ("What is {name} not saying about {thing}?", "Whatever somebody never brings up, they have usually thought about."),
        ("Does {name} know about {thing}?", "Not having heard and not having answered are two different letters."),
    ),
}


def _with(before: str, line: str) -> str:
    """The line as it is shown: together with the one before it, when it is short and leans on it."""
    return f"{before} {line}" if len(line.split()) <= 11 and 2 < len(before.split()) <= 26 and _LEANS.search(line) else line


@lru_cache(maxsize=1500)
def traits(text: str) -> tuple[tuple[str, str, str, str], ...]:
    """The lines in somebody's piece that say what they are like, and in a letter, what the one who gets it is like: who it is
    about ("i" or "you"), what kind, the line itself, and the line as it is shown. Questions aren't counted, and neither is what somebody else is quoted as saying."""
    found, line = [], ""
    for sentence, _, _ in split_sentences_with_spans(text):
        before, line = line, " ".join(sentence.split())
        said = line.replace("’", "'")
        if not 3 <= len(said.split()) <= 70 or said.startswith(_SPEECH) or said.rstrip("\"”)").endswith("?"):
            continue
        for who, there, signs in (("i", _ME, _SELF), ("you", _ANYBODY, _YOU)):
            if not there.search(said):
                continue
            kind = next((k for k, sign in signs if (at := sign.search(said)) and said.count('"', 0, at.start()) % 2 == 0 and said.count("“", 0, at.start()) == said.count("”", 0, at.start())), "")
            if kind:
                found.append((who, kind, line, _with(before, line)))
    return tuple(found)


@lru_cache(maxsize=4)
def writes(name: str, other: str, mine: tuple[str, ...], theirs: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """How somebody writes, in a few plain sentences, and the words that are theirs. All of it is counted."""
    voice, against = Voice(list(mine), list(theirs)), Voice(list(theirs), list(mine))
    if voice.count < ENOUGH:
        return (), ()
    says, long = [], voice.length()
    if against.count >= ENOUGH and max(long, against.length()) >= 1.3 * max(1, min(long, against.length())):
        says.append(f"{'Longer' if long > against.length() else 'Shorter'} sentences: about {long} words, where {other} takes {against.length()}.")
    else:
        says.append(f"About {long} words to a sentence.")
    asks = voice.asks()
    if asks >= 0.15:
        says.append(f"One sentence in {max(2, round(1 / asks))} is a question.")
    elif asks < 0.03 and voice.count > 300:
        says.append("Almost never asks a question.")
    own = voice.own_words(5, frozenset(words_in(f"{name} {other}"))) if min(voice.count, against.count) >= SURE else []
    return tuple(says), tuple(own)


def portraits(letters: "Letters", world: World) -> list[dict[str, Any]]:
    """Both of them, or nothing in a book where nobody writes to anybody. The lines come in the order they are worth reading: one
    of their own, then one about them, and so on."""
    people = letters.about()["people"]
    now = world.now()
    known = {f["figure_id"]: f for f in now.figures}
    if len(people) != 2 or any(p.get("figure") not in known for p in people):
        return []
    with world.db.read() as conn:
        aside = {(r["figure_id"], r["star_id"][5:]) for r in conn.execute("SELECT figure_id, star_id FROM world_links WHERE star_id LIKE 'line:%' AND state='off'")}
    by = {p["name"]: [] for p in people}
    others = []  # pages nobody signs, and notes that were brought in
    for star in sorted(now.stars, key=lambda s: s["created_at"], reverse=True):
        if star["question_key"] or star["star_id"] in now.again.pages:  # an answer is a decision, and a note that became a page is on it
            continue
        by.get(star.get("from", ""), others).append(star)
    out = []
    for me, them in (people, people[::-1]):
        name, other, figure = me["name"], them["name"], known[me["figure"]]
        answered = {s["question_key"]: s for s in now.stars if s["owner_id"] == me["figure"] and s["question_key"]}
        seen: set[str] = set()

        def line(star: dict[str, Any], who: str, kind: str, text: str, shown: str) -> dict[str, Any] | None:
            print_ = fingerprint(text)
            key = f"own-{print_[:10]}"
            if key in seen or (me["figure"], key) in aside:
                return None
            seen.add(key)
            return {"key": key, "who": who, "kind": kind, "line": shorten(shown), "star": star["star_id"], "label": World.label(star), **_answer(answered, key),
                    "asks": _asks("told" if who == "told" else kind, int(print_[10:14], 16), name, other)}

        def best(found: Any, most: int) -> list[dict[str, Any]]:
            every = [x for x in found if x]  # a line that is already shown under another isn't shown by itself as well
            every = [x for x in every if not any(x["line"] != y["line"] and x["line"] in y["line"] for y in every)]
            return sorted(every, key=lambda x: STRENGTH.get(x["kind"], 9) + 4 * (len(x["line"].split()) > 30))[:most]

        own = best((line(s, "own", kind, text, shown) for s in by[name] if s["form"] != "playlist" for who, kind, text, shown in traits(s["body"]) if who == "i"), 10)
        told = best((line(s, "told", kind, text, shown) for s in by[other] if s["form"] != "playlist" for who, kind, text, shown in traits(s["body"]) if who == "you" and s["to"] in ("", name)), 10)
        called = [(n, "person") for n in (figure["name"], *figure["aliases"]) if n]
        page = best((line(s, "told" if s.get("from") == other else "page", "page", text, _with(_line_before(s["body"], at), text))
                     for s in chain(others, by[other]) for n in called for at, text, _, _ in heard(s["body"]).own(*n) if _THEM.search(text)), 8)
        silent = _silent(me, them, by, now.figures, answered, aside)
        texts = {n: tuple(s["body"] for s in reversed(by[n]) if s["body"]) for n in by}
        says, words = writes(name, other, texts[name], texts[other])
        out.append({"id": me["figure"], "name": name, "other": other, "hand": me["hand"], "pieces": len(by[name]), "says": list(says), "words": list(words),
                    "lines": [x for turn in zip_longest(own, told, chain(silent, page)) for x in turn if x]})
    return out if any(p["lines"] or p["says"] for p in out) else []


def _answer(answered: dict[str, dict[str, Any]], key: str) -> dict[str, str]:
    """What the writer has built on a line, if they have."""
    star = answered.get(key)
    return {"answer": star["body"], "answered": star["star_id"], "since": star["updated_at"]} if star else {"answer": "", "answered": ""}


def _line_before(body: str, at: int) -> str:
    return " ".join(heard(body).sentences[at - 1].split()) if at else ""


def _asks(kind: str, turn: int, name: str, other: str, thing: str = "") -> list[list[str]]:
    bank = ASKS[kind]
    turn %= len(bank)
    return [[text.replace("{name}", name).replace("{other}", other).replace("{thing}", thing), why] for text, why in (*bank[turn:], *bank[:turn])]


def _silent(me: dict[str, Any], them: dict[str, Any], by: dict[str, list[dict[str, Any]]], figures: list[dict[str, Any]], answered: dict[str, dict[str, Any]], aside: set[tuple[str, str]]) -> list[dict[str, Any]]:
    """What the other keeps writing about and this one, who has had every chance, has never once brought up."""
    mine, theirs = by[me["name"]], by[them["name"]]
    if len(mine) < 3 or sum(len(s["body"].split()) for s in mine) < ENOUGH:
        return []
    found = []
    for f in figures:
        key = f"silent-{f['figure_id']}"
        if f["kind"] not in ("person", "place", "thing") or f["figure_id"] in (me["figure"], them["figure"]) or (me["figure"], key) in aside:
            continue
        called = [(n, f["kind"]) for n in (f["name"], *f["aliases"]) if n]
        said = [s for s in theirs if any(heard(s["body"]).names(*n) for n in called)]
        if len(said) >= 2 and not any(heard(s["body"]).names(*n) or n[0] == s.get("place") for s in mine for n in called):
            found.append((-len(said), key, f, said[0]))
    if not found:
        return []
    count, key, f, star = min(found, key=lambda x: x[:2])
    thing = spoken(f["name"], f["kind"])
    return [{"key": key, "who": "silent", "kind": "silent", "line": f"{them['name']} has written about {thing} {'twice' if count == -2 else f'{-count} times'}. {me['name']} never has.", "star": star["star_id"], "label": "",
             **_answer(answered, key), "asks": _asks("silent", len(key), me["name"], them["name"], thing)}]


__all__ = ["ASKS", "portraits", "traits", "writes"]
