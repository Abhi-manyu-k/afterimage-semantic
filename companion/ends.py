"""Loose ends: what the writer put off, turned away from, never said or stopped halfway, found in their own sentences.

These are the best questions a book can ask, because the writer has already begun to answer them. Nothing here thinks: each
is a turn of phrase a person uses when there is more ("Anyway.", "I'll tell you about that another time", "I never asked").
It is read once per page, in well under a millisecond, and no model is involved. The phrases are English ones; a page that
stops in the middle is noticed in any language."""

from __future__ import annotations

import re
from functools import lru_cache

from .multilingual import split_sentences_with_spans

_SAY = r"(?:tell|told|ask|asked|say|said|mention|mentioned|speak|spoke|spoken|talk|talked|write|wrote|written|explain|explained|admit|admitted|apologi[sz]ed?|thank|thanked)"
_WHO = r"(?:i|we|you|he|she|they|nobody|no one|none of (?:us|them))"
_LATER = r"(?:later|another (?:time|day|night|letter|page)|some ?day|one day|soon|next (?:time|letter|page|week|month|year)|when (?:i|we|you|it)|in person|properly|eventually)"

# In order: where two fit one sentence, the first is the one worth asking about.
_SIGNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple((kind, re.compile(sign, re.I)) for kind, sign in (
    ("later", rf"\b(?:i'?ll|i will|i shall|i'm going to|i promise|i promised|let me)\b[^.?!]{{0,70}}\b(?:tell|explain|write|show|describe|finish|get to|come (?:back )?to)\b[^.?!]*\b{_LATER}\b"
              r"|\bremind me to (?:tell|ask|write|show|say)\b|\bthat'?s (?:a story for )?another (?:story|day|time)\b|\ba (?:story|letter) for another\b"
              r"|\bmore (?:on|about) (?:that|this|it|him|her|them) (?:later|soon|another time|next time)\b|\bi (?:keep|kept|have been|'ve been|been) meaning to\b|\bi meant to\b"),
    ("almost", rf"\b(?:i|we|you|he|she|they) (?:should|could) have (?!(?:to|the|a|an|some|it|this|that|these|those|my|your|his|her|our|their|one|two|more|no|any)\b)\w+|\bi wish(?:ed)? (?:i|we|you|he|she|they|it) (?:had|could|would|were|knew|did)\b|\bif only\b|\b(?:i|we|he|she|they) (?:almost|nearly) \w+"),
    ("unsaid", rf"\b{_WHO} (?:\w+ )?(?:never|didn't|did not|haven't|hasn't|hadn't|couldn't|wouldn't|won't|can't) (?:(?:even|really|ever|quite|once|actually) )?(?:{_SAY})\b"
               rf"|\b(?:nobody|no one|none of (?:us|them)) (?:ever |has |had |has ever )?(?:{_SAY})\b|\bwithout (?:saying|telling|asking|a word)\b"),
    ("unknown", r"\b(?:i|we|he|she|they|you) (?:(?:still|often|sometimes|really|just|honestly) )*(?:don't|do not|didn't|never|doesn't) (?:(?:quite|really|even) )?(?:know|knew|found out|find out|understand|understood) (?:why|what|who|how|where|if|whether)\b"
                r"|\bi (?:still |often |sometimes |always )?wonder(?:ed)? (?:why|what|who|how|where|if|whether)\b|\bnobody (?:really )?knows\b|\bfor some reason\b"
                r"|\bi'?m (?:still )?not sure (?:why|what|who|how|where|if|whether)\b|\bi (?:can't|cannot|couldn't|don't) (?:quite |even )?remember\b"),
    ("remembered", r"\b(?:i|we) (?:(?:still|vividly|always|only|just|mostly|clearly|often) )*(?:remember|recall)\b(?! to\b)|\bi can (?:still|almost) (?:see|hear|smell|taste|feel|picture)\b"
                   r"|\bi(?:'ll| will) never forget\b|\bthe (?:last|first) time (?:i|we|you|he|she|they)\b"),
))
_AWAY = re.compile(r"(?:(?:but|so|and|well|oh),? )?(?:any ?ways?|anyhow|never ?mind|forget (?:it|that|i said)|(?:it )?doesn't matter|it does not matter|moving on|where was i|enough (?:about|of) (?:that|this|me|it))\b", re.I)
_SMALL_TALK = re.compile(r"\bhow (?:are|have) (?:you|things|u)\b|\bhow(?:'s| is) (?:it|everything|life)\b|\bwhat'?s up\b|(?:\bright|\bisn't it|\byou know|\bno|\bremember|\bokay|\bok|\bhuh)\?$", re.I)
_LISTED = re.compile(r"\s*(?:[-*•–—#>]|\d+[.)]|\[[ x]\])", re.I)
_DONE = tuple(".!?؟।\"”’')]:")

# What to ask under each. The first half is the question, the second says why it is worth it. All of them can be answered in
# a fragment or in ten pages, as anything at all.
ASKS: dict[str, tuple[tuple[str, str], ...]] = {
    "later": (
        ("You said you'd come back to this. What is it?", "A promise is a page that already knows its first line."),
        ("This was put off. What if it can't wait?", "Whatever gets put off tends to be the thing itself."),
        ("What would you need to say first, to be able to tell it?", "Sometimes the page before the page is the one."),
    ),
    "aside": (
        ("What were you about to say?", "You changed the subject just here. Something was on its way."),
        ("Go back one sentence. What happened next?", "The turn away is often where the page was going."),
        ("Who would have noticed you change the subject?", "They could be the one who asks."),
    ),
    "almost": (
        ("It went the other way. What happens now?", "You can visit the other life for a page and come back."),
        ("What stopped it?", "The answer is usually a person, or a very small thing."),
        ("Where would everybody be tonight?", "One change, and see how far it travels."),
    ),
    "unsaid": (
        ("What were the words?", "Put them in somebody's mouth and see who flinches."),
        ("Somebody says it after all. Who, and where are they standing?", "A thing nobody says can hold up a whole chapter, until somebody does."),
        ("What did they say instead?", "People are never silent. They talk about the weather."),
    ),
    "unknown": (
        ("Guess, and write it as if you were sure.", "A guess has a shape. You can argue with it."),
        ("Who does know?", "Somebody always does. They would tell it differently."),
        ("Which answer would you rather not hear?", "That is often the one with a page in it."),
    ),
    "asked": (
        ("You asked this and walked on. What if somebody answers?", "The answer doesn't have to be right. It has to be somebody's."),
        ("Who in this book would have an answer?", "Two people will have two. That is already a scene."),
        ("When did you first ask this?", "Questions have a beginning too."),
    ),
    "remembered": (
        ("Stay there a little longer. What do you see next?", "The second thing you remember is usually the one nobody else has."),
        ("Who else was there, and what would they correct?", "Two people never remember the same afternoon."),
        ("What was different the day after?", "Something is always different, even if it is only you."),
        ("What was happening just outside the picture?", "Memory crops. Go and look at the edges."),
    ),
    "halfway": (
        ("This stops in the middle. What comes next?", "The hardest line is already there."),
    ),
    "once": (
        ("{name} was here once and hasn't come back. Where are they now?", "Somebody you only meet once can be waiting for you."),
        ("What does {name} remember about that day?", "You have only told it from one side."),
        ("{name} walks back in. Who looks up?", "The second time is when a stranger becomes somebody."),
    ),
}
STRENGTH = {kind: n for n, kind in enumerate(("later", "aside", "unsaid", "halfway", "almost", "unknown", "asked", "remembered", "once"))}


def _plain(text: str) -> str:
    return " ".join(text.replace("’", "'").split())


@lru_cache(maxsize=4000)
def sign(line: str) -> str:
    """What a sentence leaves open, by itself. "" for most of them."""
    said = _plain(line)
    if len(said.split()) < 3:
        return ""
    return next((kind for kind, found in _SIGNS if found.search(said)), "")


def ask(kind: str, number: int, name: str = "") -> tuple[str, str]:
    """A question for it and why, always the same one for the same line."""
    text, why = ASKS[kind][number % len(ASKS[kind])]
    return text.replace("{name}", name), why


def _shown(line: str) -> str:
    line = " ".join(line.split())
    return line if len(line) <= 240 else "…" + line[-240:].split(" ", 1)[-1]


@lru_cache(maxsize=1500)
def of(text: str, letter: bool = False) -> tuple[tuple[str, str], ...]:
    """The loose ends in one text: what kind, and the writer's own line. A letter ends with a name and not a full stop, and its
    questions are for whoever answers it, so neither counts there."""
    found: list[tuple[str, str]] = []
    before = ""
    for sentence, _, _ in split_sentences_with_spans(text):
        line = " ".join(sentence.split())
        said = _plain(line)
        long_enough = 3 <= len(said.split()) <= 40
        if (turn := _AWAY.match(said)) and len(before.split()) > 3:
            whole = len(said.split()) <= 6
            found.append(("aside", _shown(f"{before} {line if whole else line[:turn.end()].rstrip(' ,.') + '…'}")))
        elif long_enough and (kind := sign(line)):
            found.append((kind, _shown(line)))
        elif long_enough and not letter and len(said.split()) > 3 and line.endswith(("?", "؟")) and not _SMALL_TALK.search(said):
            found.append(("asked", _shown(line)))
        before = line
    last = next((p.strip() for p in reversed(text.split("\n")) if p.strip()), "")
    if not letter and len(last.split()) > 7 and not _LISTED.match(last) and not last.rstrip("*_ ").endswith(_DONE):
        parts = split_sentences_with_spans(last)
        found = [f for f in found if f[1] != " ".join(parts[-1][0].split())] if parts else found
        found.append(("halfway", _shown(parts[-1][0] if parts else last)))
    return tuple(found)


__all__ = ["ASKS", "STRENGTH", "ask", "of", "sign"]
