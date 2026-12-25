"""The world of one book: scraps of writing (called stars in here), who and where they are about (figures),
and what the writer has worked out so far (answers, which are scraps too).

Two figures are joined only by the writer's own words: a line that has them both, an answer about one that names the other,
a letter from one that mentions the other. `threads()` finds those lines, and nothing is joined without one to show for it.

Everything lives in the book's own database. Nothing here writes prose; it only keeps, finds and asks."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
import uuid
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import zip_longest
from typing import Any

from . import ends
from .db import CompanionDB, utc_now
from .multilingual import split_sentences_with_spans
from .pages import called as page_name

STORY = "story"
KINDS = ("person", "place", "thing", "law")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS world_stars (
    star_id TEXT PRIMARY KEY,
    body TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'written',
    source_ref TEXT NOT NULL DEFAULT '',
    hints_json TEXT NOT NULL DEFAULT '[]',
    owner_id TEXT NOT NULL DEFAULT '',
    question_key TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_world_stars_print ON world_stars(fingerprint);
CREATE INDEX IF NOT EXISTS idx_world_stars_owner_q ON world_stars(owner_id, question_key);
CREATE INDEX IF NOT EXISTS idx_world_stars_deleted ON world_stars(deleted_at);
CREATE TABLE IF NOT EXISTS world_figures (
    figure_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_world_figures_deleted ON world_figures(deleted_at);
CREATE TABLE IF NOT EXISTS world_links (
    figure_id TEXT NOT NULL,
    star_id TEXT NOT NULL,
    state TEXT NOT NULL,
    PRIMARY KEY (figure_id, star_id)
);
CREATE TABLE IF NOT EXISTS world_names (
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'found',
    updated_at TEXT NOT NULL
);
"""
TABLES = ("world_stars", "world_figures", "world_links", "world_names")

# Each question carries one plain sentence about why it is worth asking.
QUESTIONS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "person": (
        ("first", "What do people notice first about {name}, and what do they miss?", "Readers meet a person the way you would at a party: one true detail, then a surprise."),
        ("want", "What does {name} want badly enough to do something foolish?", "Wanting is what makes a person move. Once you know it, scenes begin to suggest themselves."),
        ("voice", "Write one thing only {name} would say.", "One line in their own voice will teach you more than a page of description."),
        ("hide", "What is {name} afraid somebody will find out?", "The distance between what a person shows and what they hide is where readers lean in."),
        ("alone", "What does {name} do when nobody is there?", "People are most themselves unobserved."),
        ("keep", "What does {name} keep that anyone else would throw away?", "An object can carry a history so you don't have to explain it."),
        ("owe", "Who does {name} owe, and who owes {name}?", "Debts tie people together. They give a story its knots."),
        ("line", "What would {name} never do? What would make them do it?", "Many stories are the road from the first answer to the second."),
        ("wrong", "What is {name} wrong about, and sure of?", "A mistake somebody believes in will carry a whole chapter."),
        ("good", "What is {name} better at than they let on?", "Readers love someone who is good at something."),
        ("room", "How does a room change when {name} walks in?", "You learn a person from what they do to other people."),
        ("child", "What did {name} believe at nine years old?", "Whatever it was, some of it is still in there."),
        ("angry", "What small thing makes {name} angrier than it should?", "It is never about the small thing."),
        ("last", "Who did {name} last lie to, and was it kind?", "Not every lie is a bad one. The kind ones say more."),
        ("hands", "What do {name}'s hands look like, and what have they been doing?", "Work and worry both show there first."),
        ("miss", "What does {name} miss and pretend not to?", "Pretending is an action. You can write it."),
    ),
    "place": (
        ("hear", "Close your eyes in {name}. What do you hear before you see anything?", "Sound puts a reader inside a place faster than a view does."),
        ("belong", "Who belongs in {name}, and who is only tolerated?", "A place comes alive when it treats people differently."),
        ("past", "What happened in {name} that nobody mentions?", "Places remember. A silence can hold up a whole chapter."),
        ("hour", "What is {name} like at its worst hour?", "You know a place when you know when to avoid it."),
        ("usual", "What is ordinary in {name} that would shock a visitor?", "What nobody explains is what makes a world feel real."),
        ("leave", "What does it cost to leave {name}?", "If leaving is easy, nothing there can trap anyone."),
        ("smell", "What does {name} smell of, and when is it strongest?", "A smell brings a place back faster than its name does."),
        ("gone", "What used to be in {name} and isn't now?", "People give directions by things that are gone."),
        ("name", "What do the people who live there call {name}?", "The name on the map is for visitors."),
        ("arrive", "What is the first thing you'd do on arriving in {name}?", "A place starts with what your body wants there."),
        ("keeper", "Who opens {name} in the morning, and who shuts it at night?", "Somebody always does. They know everything."),
        ("small", "What is the smallest thing you'd miss about {name}?", "The monument is for other people."),
    ),
    "thing": (
        ("close", "Hold {name} up close. What do you see that nobody else has noticed?", "One exact detail makes an object real."),
        ("before", "Who had {name} before, and how did it change hands?", "Objects travel. Their route is a story already."),
        ("lose", "What happens if {name} is lost?", "If the answer is nothing, it's scenery. If it's something, it's plot."),
        ("wrong", "Who has the wrong idea about {name}?", "Two people who see one object differently are already in a scene."),
        ("kept", "Where is {name} kept, and who knows?", "A hiding place says who isn't trusted."),
        ("worth", "What would someone give for {name}, and what is it worth?", "The gap between the two is a story."),
        ("mark", "What has time done to {name}?", "Damage is a record of what happened."),
    ),
    "law": (
        ("who", "“{name}” Who does this protect, and who pays for it?", "Every rule of a world has a winner."),
        ("break", "What happens to someone who breaks it?", "A rule matters once we have seen it broken."),
        ("child", "How would a child here learn it?", "This gives you a scene instead of an explanation."),
        ("edge", "Where does it stop being true?", "Stories like to live at the edge of a rule."),
        ("old", "Who remembers when it wasn't so?", "Everything unspoken started somewhere."),
    ),
    STORY: (
        ("image", "What picture do you keep returning to?", "Most books start as one image that won't leave. You don't have to know why yet."),
        ("whose", "Whose story is it? Who has the most to lose?", "It may not be the person you began with."),
        ("want", "What do they want, and what do they tell everyone they want?", "The first pulls the story. The second is what they talk about."),
        ("wall", "What stands in the way? Is some of it their own doing?", "The best obstacles are partly the person's own."),
        ("still", "What happens if nobody does anything?", "This is the clock. It tells you why the story happens now."),
        ("turn", "What happens that can't be undone?", "Somewhere near the middle, a door closes behind them."),
        ("last", "When the last page closes, what should the reader still be holding?", "An ending is a feeling before it is an event."),
    ),
}

# How many answers it takes before someone is well known. The guide stops asking about them then, unless it is asked to go on.
ENOUGH = {"person": 8, "place": 6, "thing": 4, "law": 4, STORY: len(QUESTIONS[STORY])}

# Asked under a line the writer already wrote. These come first: a question about your own sentence is never the same twice.
OWN_LINE: dict[str, tuple[tuple[str, str], ...]] = {
    "person": (
        ("What happened just before that?", "The moment before is often the better scene."),
        ("What did {name} leave out?", "What somebody leaves out is where a reader leans in."),
        ("Who else was there, and how would they tell it?", "Two people never remember the same afternoon."),
        ("Is that the truth, or is it what {name} tells people?", "Both answers are useful. They make different books."),
        ("How long has it been like that?", "Everything that is usual had a first time."),
        ("What would have to happen for that to change?", "That is one way to find out what your story is waiting for."),
    ),
    "place": (
        ("What stood in {name} before?", "Places remember. So do the people who live in them."),
        ("Who would miss {name} first?", "That person belongs in this book."),
        ("What can you hear in {name}, just then?", "Sound puts a reader inside a place faster than a view does."),
        ("Who isn't allowed in {name}?", "A place comes alive when it treats people differently."),
    ),
    "thing": (
        ("Where would you look for {name} now?", "Objects travel. Their route is a story already."),
        ("Who had {name} first?", "An old thing has seen more of this than anyone else."),
        ("What would {name} give away, if someone looked closely?", "One exact detail makes an object real."),
    ),
}

_CAPITAL = re.compile(r"[^\W\d_a-z][\w’'-]*[^\W\d_](?:[ ](?:(?:of|the|de|la|van|von|al|bin)[ ])?[^\W\d_a-z][\w’'-]*[^\W\d_])*")
_NOT_NAMES = frozenset(
    """a an and as at but by for from he her here his how i if in is it its maybe me my no not now of oh on once one or our
    perhaps she so some sometimes still that the their then there these they this those to today tomorrow we what when
    where which while who why will with yes yesterday you your monday tuesday wednesday thursday friday saturday sunday
    january february march april may june july august september october november december god lord mr mrs ms dr sir madam
    only every everyone everybody everything each all most many few both either neither nobody none nothing no-one someone
    somebody something somewhere anyone anybody anything whoever whatever whenever wherever after before because until till
    since again even just never always soon later early inside outside above below behind beneath under over between through
    during without within across along around against near next last first second third another other others such same much
    more less very too also however although though unless instead meanwhile suddenly finally eventually outside upstairs
    downstairs whose am are was were be been being do does did don't didn't doesn't isn't wasn't can can't could couldn't
    would wouldn't should have has had hadn't hasn't let let's i'm i've i'd i'll it's that's there's he's she's they're we're
    you're what's who's where's how's hello hi hey dear thanks thank please sorry good bad old new little big two three four
    five six seven eight nine ten hundred thousand morning evening night noon midnight spring summer autumn winter
    english hindi urdu french german spanish italian christmas easter diwali eid chapter part note notes draft idea ideas
    scene scenes character characters story novel book title untitled todo okay ok tv ps nb am pm""".split()
)
_MARK = r"\w\u0900-\u097F\u0600-\u06FF"


# Asked under a line that has two of them in it.
TOGETHER: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("person", "person"): (
        ("What does {name} want from {other}, and never say?", "Most of what happens between two people is this."),
        ("What does {name} know about {other} that {other} doesn't?", "A reader who knows it too will not put the book down."),
    ),
    ("person", "place"): (
        ("What can {name} only do in {other}?", "That is why the scene has to happen there."),
        ("What does {name} remember when they are in {other}?", "A place is mostly what happened there."),
    ),
    ("person", "thing"): (
        ("What does {name} see in {other} that nobody else does?", "An object is worth what somebody would do to keep it."),
        ("What would {name} do to get {other} back?", "It tells you how far they would go."),
    ),
    ("place", "thing"): (
        ("How did {other} come to be in {name}?", "Somebody brought it, or left it."),
    ),
}

_BULLET = re.compile(r"^\s*(?:[-*•–—x]|\d+[.)]|\[.\])\s+")
_FORM = {"letter": "Letter", "note": "Note", "email": "Email", "playlist": "Playlist", "postcard": "Postcard"}
_FROM = {"obsidian": "From Obsidian", "notes": "From Notes", "file": "From a file", "paste": "Pasted in", "today": "A morning page", "written": "Written here"}


def spoken(name: str, kind: str) -> str:
    """How a name sits in a question: "Idris", but "the harbour master", and "the tide clock" even if it was written with a capital."""
    article = _ARTICLE.match(name)
    if kind != "law" and article and name[article.end()].islower():
        return name[0].lower() + name[1:]
    first = name.split()[0].casefold() if name.split() else ""
    plain = kind != "law" and name[:1].isascii() and name[:1].islower() and first not in ("the", "a", "an", "my", "our", "his", "her", "their", "your", "no", "some")
    return f"the {name}" if plain else name


_HAS_LETTER_RE = re.compile(r"[^\W\d_]")
_WORD_RE = re.compile(rf"[{_MARK}]+")
_EVERYDAY_RE = re.compile(r"\b[a-z][a-z'’-]+\b")
_POSSESSIVE_RE = re.compile(r"[’']s$")


@lru_cache(maxsize=20_000)
def lines_of(text: str) -> tuple[tuple[str, int, int], ...]:
    """Each sentence, and which paragraph it is in. Kept, because the same pages are read again and again."""
    out = []
    for sentence, start, end in split_sentences_with_spans(text):
        line = " ".join(_BULLET.sub("", sentence).split())
        if _HAS_LETTER_RE.search(line):
            # The mark that closes a quotation belongs to the sentence before it.
            while text[end:end + 1] in tuple("”’\"'»") and text[end:end + 1]:
                line, end = line + text[end], end + 1
            out.append((line, start, text.count("\n", 0, start)))
    return tuple(out)


def shorten(line: str, most: int = 260) -> str:
    return line if len(line) <= most else line[:most].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def fingerprint(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).casefold().encode("utf-8")).hexdigest()[:32]


_ARTICLE = re.compile(r"^(The|A|An)\s+(?=\S)", re.IGNORECASE)


@lru_cache(maxsize=4000)
def mentions(name: str, kind: str = "") -> re.Pattern[str]:
    """Match a name as a whole word. 'Will' must not match 'will', but 'the ferryman' may open a sentence. The capital in
    'The tide clock' is only there because it was written down as a name, so the clock is found in 'your tide clock' too."""
    article = _ARTICLE.match(name)
    rest = name[article.end():] if article else name
    flags = 0 if any(ch.isupper() for ch in rest) and kind != "thing" else re.IGNORECASE
    found = re.escape(rest)
    if article and " " not in rest:  # "the door" is somebody's door; "door" is anybody's
        found = rf"(?i:{re.escape(article[1])})\s+{found}"
    return re.compile(rf"(?<![{_MARK}]){found}(?![{_MARK}])", flags)


@lru_cache(maxsize=4000)
def _mention_spec(name: str, kind: str = "") -> tuple[re.Pattern[str], str, bool]:
    pattern = mentions(name, kind)
    article = _ARTICLE.match(name)
    rest = name[article.end():] if article else name
    case_sensitive = any(ch.isupper() for ch in rest) and kind != "thing"
    needle = (rest if case_sensitive else rest.lower()) if rest.isascii() else ""
    return pattern, needle, case_sensitive


def _text_mentions(text: str, name: str, kind: str = "") -> bool:
    if not text:
        return False
    pattern, needle, case_sensitive = _mention_spec(name, kind)
    if needle and needle not in (text if case_sensitive else text.lower()):
        return False
    return pattern.search(text) is not None


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(text.casefold().replace("’", "").replace("'", ""))


class Heard:
    """What one text says, worked out once and kept: its lines, who it names, and what in it looks like a name. A book is
    read again after every change, and nearly all of it is the same as before."""

    __slots__ = ("text", "_lower", "_lines", "_sentences", "_names", "_says", "_own", "_capitals", "_everyday", "_places", "_keys", "_runs")

    def __init__(self, text: str):
        self.text = text
        self._lower = self._lines = self._sentences = self._capitals = self._everyday = self._places = self._keys = self._runs = None
        self._names: dict[tuple[str, str], bool] = {}
        self._says: dict[tuple[str, str], frozenset[int]] = {}
        self._own: dict[tuple[str, str], tuple[tuple[int, str, str, int], ...]] = {}

    def _text_lower(self) -> str:
        if self._lower is None:
            self._lower = self.text.lower()
        return self._lower

    @property
    def lines(self) -> tuple[tuple[str, int, int], ...]:
        if self._lines is None:
            self._lines = lines_of(self.text)
        return self._lines

    @property
    def sentences(self) -> tuple[str, ...]:
        if self._sentences is None:
            self._sentences = tuple(s for s, _, _ in split_sentences_with_spans(self.text))
        return self._sentences

    def names(self, name: str, kind: str = "") -> bool:
        key = (name, kind)
        if key not in self._names:
            pattern, needle, case_sensitive = _mention_spec(name, kind)
            if needle and needle not in (self.text if case_sensitive else self._text_lower()):
                self._names[key] = False
            else:
                self._names[key] = pattern.search(self.text) is not None
        return self._names[key]

    def says(self, name: str, kind: str = "") -> frozenset[int]:
        """Which of its lines name them."""
        key = (name, kind)
        if key not in self._says:
            found = mentions(name, kind)
            self._says[key] = frozenset(n for n, (line, _, _) in enumerate(self.lines) if found.search(line)) if self.names(name, kind) else frozenset()
        return self._says[key]

    def own(self, name: str, kind: str) -> tuple[tuple[int, str, str, int], ...]:
        """The lines about them that a question can be asked under: where, the line, its mark, and a number drawn from it."""
        key = (name, kind)
        if key not in self._own:
            out = []
            for n, sentence in enumerate(self.sentences if self.names(name, kind) else ()):
                line = " ".join(sentence.split())
                if 5 <= len(line.split()) <= 26 and mentions(name, kind).search(line):
                    print_ = fingerprint(line)
                    out.append((n, line, f"own-{print_[:10]}", int(print_[10:14], 16)))
            self._own[key] = tuple(out)
        return self._own[key]

    @property
    def keys(self) -> tuple[str, ...]:
        """Its lines by their words alone, so that a line is the same line whichever way its quotation marks lean."""
        if self._keys is None:
            self._keys = tuple(" ".join(_words(line)) for line, _, _ in self.lines)
        return self._keys

    @property
    def runs(self) -> frozenset[int]:
        """Every three words in a row. Two versions of one page share many of these; two pages hardly any."""
        if self._runs is None:
            words = _words(self.text)
            self._runs = frozenset(map(hash, zip(words, words[1:], words[2:])))
        return self._runs

    @property
    def everyday(self) -> Counter[str]:
        """Words it uses without a capital."""
        if self._everyday is None:
            self._everyday = Counter(sys.intern(word) for word in _EVERYDAY_RE.findall(self.text))
        return self._everyday

    @property
    def capitals(self) -> Counter[tuple[str, bool]]:
        """Words with a capital, and whether each stood at the opening of a sentence."""
        if self._capitals is None:
            self._capitals = Counter()
            for sentence in self.sentences:
                clean = sentence.lstrip(" \t\"'“‘(*_-–—>#")
                for m in _CAPITAL.finditer(clean):
                    name = _POSSESSIVE_RE.sub("", m.group(0))
                    self._capitals[name, m.start() == 0 or clean[: m.start()].rstrip().endswith(("“", '"', ":", "—"))] += 1
        return self._capitals

    @property
    def places(self) -> frozenset[str]:
        """Names it uses the way a place is used: "the ferry to Corran", "a room in Port Sela"."""
        if self._places is None:
            found, flat = set(), " ".join(self.text.split())
            for m in _CAPITAL.finditer(flat):
                name = m.group(0)
                if name.casefold().split()[0] in _NOT_NAMES or name.isupper() or _POSSESSIVE_RE.search(name) or flat[m.end():m.end() + 2] in ("’s", "'s"):
                    continue
                if _INTO.search(flat[max(0, m.start() - 48):m.start()]):
                    found.add(name)
            self._places = frozenset(found)
        return self._places


@lru_cache(maxsize=1500)
def heard(text: str) -> Heard:
    return Heard(text)


def find_names(texts: list[str], hints: list[list[str]] | None = None) -> list[tuple[str, int]]:
    """Names that keep turning up, with the number of texts holding each. Works for scripts with capitals."""
    seen_in: dict[str, set[int]] = defaultdict(set)
    total: Counter[str] = Counter()
    inside: Counter[str] = Counter()
    everyday: dict[str, int] = {}
    for text in texts:
        for word, count in heard(text).everyday.items():
            everyday[word] = everyday.get(word, 0) + count
    usual = everyday.get

    @lru_cache(maxsize=None)
    def read(name: str, opening: bool) -> tuple[str, bool]:
        # "Only Mara remembers": the first word is there for the sentence, the second is a name.
        while opening and " " in name and (name.split()[0].casefold().replace("’", "'") in _NOT_NAMES or usual(name.split()[0].casefold())):
            name, opening = name.split(" ", 1)[1], False
        if name.casefold().replace("’", "'") in _NOT_NAMES or len(name) < 2 or name.isupper():
            return "", opening
        return name, opening

    for i, text in enumerate(texts):
        for (name, opening), count in heard(text).capitals.items():
            name, opening = read(name, opening)
            if name:
                seen_in[name].add(i)
                total[name] += count
                inside[name] += 0 if opening else count
    linked = {h for hs in (hints or []) for h in hs if h.strip()}
    for i, hs in enumerate(hints or []):
        for h in hs:
            seen_in[h].add(i)
    real = [
        name for name in seen_in
        if name in linked
        or (inside[name] and total[name] >= 2 and usual(name.casefold(), 0) <= total[name])
        or (total[name] >= 3 and len(seen_in[name]) >= 2 and not usual(name.casefold()))
    ]
    # "Mara Venn" and "Mara" are one person: keep the form that turns up most, and count both.
    real.sort(key=lambda n: (-len(seen_in[n]), -total[n], n))
    kept: dict[str, set[int]] = {}
    holds: dict[str, str] = {}  # a word of a kept name → that name
    for name in real:
        words = name.split()
        if not any(word in holds for word in words):
            kept[name] = set(seen_in[name])
            for word in words:
                holds[word] = name
    for name, where in seen_in.items():
        words = set(name.split())
        for other in {holds[word] for word in words if word in holds}:
            if name != other and set(other.split()) <= words:
                kept[other] |= where
    return sorted(((n, len(where)) for n, where in kept.items()), key=lambda item: (-item[1], -total[item[0]], item[0]))


_USUAL = re.compile(r"\b(?:always|never|every|still|used to|years|usually|often|stopped|no longer|keeps?|sometimes)\b", re.I)
_INTO = re.compile(
    r"\b(?:in|at|near|through|outside|across|around|towards?|beyond|leaving|left|reach(?:ed|ing)?|visit(?:ed|ing)?|"
    r"(?:train|bus|flight|ferry|boat|road|way|walk|walked|went|go|goes|going|gone|came|come|coming|back|home|moved?|moving|drive|drove|fly|flew|flying|"
    r"travel(?:led|ed|ling|ing)?|trip|return(?:ed|ing)?|sail(?:ed|ing)?|arriv(?:ed|ing)) (?:back )?(?:to|from|for|in|at))\s+(?:the\s+|old\s+)*$"
)


def find_places(texts: list[str]) -> dict[str, int]:
    """Names that are used the way a place is, and in how many texts. Once is enough."""
    seen: Counter[str] = Counter()
    for text in texts:
        seen.update(heard(text).places)
    return dict(seen)


class _Notes:
    """How much of each note a page holds. A page is only compared again when it has changed."""

    def __init__(self, bodies: tuple[str, ...]):
        self.holding: dict[int, list[int]] = defaultdict(list)
        self.seen: dict[str, Counter[int]] = {}
        for i, body in enumerate(bodies):
            for run in heard(body).runs:
                self.holding[run].append(i)

    def on(self, page: str) -> Counter[int]:
        if page not in self.seen:
            if len(self.seen) > 3000:
                self.seen.clear()
            self.seen[page] = Counter(i for run in heard(page).runs if run in self.holding for i in self.holding[run])
        return self.seen[page]


_notes = lru_cache(maxsize=2)(_Notes)


class Again:
    """What was in a note first and is on a page of the book now. A letter is often begun in Notes and finished here. That is
    one letter, however much of it has changed since, and the page is the one that counts."""

    def __init__(self, stars: list[dict[str, Any]]):
        pages = [(s["star_id"], heard(s["body"])) for s in stars if s["source"] == "piece" and s["body"]]
        notes = [(s["star_id"], heard(s["body"])) for s in stars if s["source"] != "piece" and not s["owner_id"] and not s["question_key"]]
        self.pages: dict[str, set[str]] = {}  # a note → the pages it became
        self.lines: dict[str, frozenset[int]] = {}  # a note → which of its lines are word for word on some page
        if not pages or not notes:
            return
        said = {key: page_id for page_id, page in pages for key in page.keys}
        known = _notes(tuple(note.text for _, note in notes))
        shared: dict[int, dict[str, int]] = defaultdict(dict)
        for page_id, page in pages:
            for i, n in known.on(page.text).items():
                if n >= 3:
                    shared[i][page_id] = n
        size = {page_id: len(page.runs) for page_id, page in pages}
        for i, (star_id, note) in enumerate(notes):
            same = frozenset(n for n, key in enumerate(note.keys) if key in said)
            whole = len(note.runs)
            # Most of it is there; or a good part is, and the page isn't just a piece cut out of something longer.
            became = {p for p, n in shared[i].items() if n >= max(3, 0.6 * whole) or (n >= max(6, 0.2 * whole) and whole <= 1.5 * size[p])}
            if not became and same and len(same) == len(note.keys):
                became = {said[key] for key in note.keys}
            if became:
                self.pages[star_id] = became
            if same:
                self.lines[star_id] = same


class Reading:
    """The whole book as it stands at one moment: every scrap, everyone in it, and what follows from the two. What takes
    longer to work out waits until somebody asks."""

    def __init__(self, world: "World"):
        self._world, self._lock = world, threading.RLock()
        self.stars, self.figures = world.scraps(), world.figures()
        self.again = Again(self.stars)
        self.links = world.linked(self.stars, self.figures, self.again)
        self.star = {star["star_id"]: star for star in self.stars}
        answers_by_owner: dict[str, list[dict[str, str]]] = defaultdict(list)
        for s in reversed(self.stars):
            if s["question_key"] and s["owner_id"]:
                answers_by_owner[s["owner_id"]].append({"question": s["question"], "body": s["body"]})
        self.answers_by_owner: dict[str, list[dict[str, str]]] = answers_by_owner
        self._threads: list[dict[str, Any]] | None = None
        self._names: list[dict[str, Any]] | None = None
        self._ends: list[dict[str, Any]] | None = None

    @property
    def ends(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._ends is None:
                self._ends = self._world.loose_ends(self)
            return self._ends

    @property
    def threads(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._threads is None:
                self._threads = self._world.threads(self.stars, self.figures, self.links, self.again)
            return self._threads

    @property
    def names(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._names is None:
                self._names = self._world.candidates([s for s in self.stars if s["star_id"] not in self.again.pages], self.figures)
            return self._names


class World:
    def __init__(self, db: CompanionDB):
        self.db = db
        db.make(SCHEMA_SQL)

    # Reading ------------------------------------------------------------

    def now(self) -> Reading:
        """The book as it reads now. The same reading serves until a word of it changes."""
        return self.db.kept("world", lambda: Reading(self))

    def stars(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM world_stars WHERE deleted_at IS NULL ORDER BY created_at, rowid").fetchall()
        return [{**dict(r), "hints": json.loads(r["hints_json"])} for r in rows]

    def pieces(self) -> list[dict[str, Any]]:
        """The book's own pages, seen from here. Nothing is copied: change the page and the sky changes with it."""
        out = []
        for p in self.db.list_pieces(epistemic_layer="manuscript"):
            body = (p["body"] or "").strip()
            where = " ".join((p["city"] or "").split())
            if body or where:
                out.append({
                    "star_id": p["piece_id"], "body": body, "title": p["title"] or p["subject"] or "", "source": "piece", "source_ref": "",
                    "hints": [where] if 1 < len(where) <= 48 else [], "owner_id": "", "question_key": "", "question": "",
                    "fingerprint": fingerprint(body) if body else "", "created_at": p["created_at"], "updated_at": p["updated_at"], "deleted_at": None,
                    "also": "\n".join(x for x in (where, p["displayed_sender"], p["addressee"]) if x),
                    "form": p["form"], "from": p["displayed_sender"] or "", "to": p["addressee"] or "", "place": where,
                })
        return out

    def scraps(self) -> list[dict[str, Any]]:
        """Everything there is to go on: what was brought in or said here, and every page of the book."""
        return self.stars() + self.pieces()

    def empty(self) -> bool:
        """Nothing brought in, nobody made up, and nothing written yet."""
        with self.db.read() as conn:
            if any(conn.execute(f"SELECT 1 FROM {table} WHERE deleted_at IS NULL LIMIT 1").fetchone() for table in ("world_stars", "world_figures")):
                return False
            cur = conn.execute(
                """SELECT p.body, p.city FROM pieces p JOIN chapters c ON c.chapter_id = p.chapter_id
                   WHERE p.is_active = 1 AND c.is_active = 1 AND p.epistemic_layer = 'manuscript'
                     AND (p.body != '' OR COALESCE(p.city, '') != '')"""
            )
            for row in cur:
                if (row["body"] or "").strip() or (row["city"] or "").strip():
                    return False
        return True

    def figures(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM world_figures WHERE deleted_at IS NULL ORDER BY created_at, rowid").fetchall()
        return [{**dict(r), "aliases": json.loads(r["aliases_json"])} for r in rows]

    def star(self, star_id: str) -> dict[str, Any]:
        return self.now().star[star_id]

    def figure(self, figure_id: str) -> dict[str, Any]:
        if figure_id == STORY:
            return {"figure_id": STORY, "kind": STORY, "name": "Your story", "aliases": []}
        for figure in self.now().figures:
            if figure["figure_id"] == figure_id:
                return figure
        raise KeyError(figure_id)

    def linked(self, stars: list[dict[str, Any]], figures: list[dict[str, Any]], again: Again | None = None) -> dict[str, list[str]]:
        """star_id → the figures it is about: its owner, anyone it names, and anyone the writer tied it to. A note that has
        become a page is only still about those who aren't on that page."""
        with self.db.read() as conn:
            chosen = {(r["star_id"], r["figure_id"]): r["state"] for r in conn.execute("SELECT * FROM world_links")}
        called = [(f["figure_id"], [(n, f["kind"]) for n in (f["name"], *f["aliases"]) if n and f["kind"] != "law"]) for f in figures]
        out, called_as = {}, dict(called)
        again = again or Again([])
        for star in stars:
            body_text = star["body"]
            title_text = star["title"]
            also_text = star.get("also", "")
            body_heard = heard(body_text) if body_text else None
            here = []
            for figure_id, names in called:
                state = chosen.get((star["star_id"], figure_id))
                if (
                    star["owner_id"] == figure_id
                    or star["question_key"] == f"pair-{figure_id}"
                    or state == "on"
                    or (
                        state != "off"
                        and any(
                            (body_heard is not None and body_heard.names(*n))
                            or (title_text and _text_mentions(title_text, *n))
                            or (also_text and _text_mentions(also_text, *n))
                            for n in names
                        )
                    )
                ):
                    here.append(figure_id)
            if same := again.lines.get(star["star_id"]):  # a line that is on a page now has been counted there
                page = body_heard if body_heard is not None else heard("")
                here = [i for i in here if chosen.get((star["star_id"], i)) == "on" or any((title_text and _text_mentions(title_text, *n)) or page.says(*n) - same for n in called_as[i])]
            out[star["star_id"]] = here
        for star_id, pages in again.pages.items():
            there = {i for page in pages for i in out[page]}
            out[star_id] = [i for i in out[star_id] if i not in there]
        return out

    @staticmethod
    def label(star: dict[str, Any]) -> str:
        """Where a line is from, in a few words."""
        if star["question_key"]:
            return f"You answered: {star['question']}"
        if star["source"] != "piece":
            return " · ".join(x for x in (_FROM.get(star["source"], ""), star["title"]) if x)
        kind = _FORM.get(star.get("form", ""), "Page")
        who = f"{kind} from {star['from']}" if star["from"] and kind != "Page" else kind
        who += f" to {star['to']}" if star["to"] and star["from"] and kind != "Page" else ""
        return " · ".join(dict.fromkeys(x for x in (who, star["title"], star["place"]) if x))  # a page named after its place says it once

    def loose_ends(self, now: Reading) -> list[dict[str, Any]]:
        """What the writer left open, in their own words, the newest page first and at most three to a page. `turn` says which of
        its page's it is, so that whoever offers them one at a time can go round the pages."""
        out: list[dict[str, Any]] = []
        had: set[str] = set()
        stars = [s for s in now.stars if s["body"] and not s["question_key"] and s["star_id"] not in now.again.pages and s.get("form") != "playlist"]

        def where(star: dict[str, Any], line: str) -> str:
            label, opens = self.label(star), page_name(star, 40)
            return f"{label} · {opens}" if opens and not star["title"] and star["source"] == "piece" and not star["from"] and not line.startswith(opens.rstrip("….")) else label

        def add(star: dict[str, Any], kind: str, line: str, turn: int, key: str = "", name: str = "") -> None:
            mark = fingerprint(line)
            question, why = ends.ask(kind, int(mark[10:14], 16), name)
            page = star["source"] == "piece"
            out.append({"key": f"end:{key or mark[:10]}", "kind": kind, "quote": line, "question": question, "why": why, "where": where(star, line), "turn": turn,
                        "piece": star["star_id"] if page else "", "star": "" if page else star["star_id"], "form": star.get("form", ""), "from": star.get("from", "")})

        newest = sorted(range(len(stars)), key=lambda i: (stars[i]["updated_at"], i), reverse=True)
        for star in (stars[i] for i in newest):
            open_ = sorted((e for e in ends.of(star["body"], star.get("form") in ("letter", "email")) if e[1] not in had), key=lambda e: ends.STRENGTH[e[0]])
            for turn, (kind, line) in enumerate(open_[:3]):
                had.add(line)
                add(star, kind, line, turn)
        # Somebody met once, a few pages ago, and never again.
        pages = sorted((s for s in stars if s["source"] == "piece"), key=lambda s: s["created_at"], reverse=True)
        since = {s["star_id"]: i for i, s in enumerate(pages)}
        write = {name for s in pages for name in (s["from"], s["to"])}
        met: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for star in stars:
            for figure_id in now.links[star["star_id"]]:
                met[figure_id].append(star)
        for f in now.figures:
            on = met[f["figure_id"]]
            if f["kind"] != "person" or f["name"] in write or len(on) != 1 or since.get(on[0]["star_id"], 0) < 3:
                continue
            page = heard(on[0]["body"])
            says = [n for called in (f["name"], *f["aliases"]) if called for n in page.says(called, "person")]
            line = shorten(page.lines[min(says)][0]) if says else ""
            if line and line not in had:  # one question to a line
                had.add(line)
                name = spoken(f["name"], "person")
                add(on[0], "once", line, 1, f"once-{f['figure_id']}", name[:1].upper() + name[1:])
        return out

    def threads(self, stars: list[dict[str, Any]] | None = None, figures: list[dict[str, Any]] | None = None, links: dict[str, list[str]] | None = None, again: Again | None = None) -> list[dict[str, Any]]:
        """Who and what the writer has put together, each with the lines that do it. Most often first, then most recent."""
        if stars is None and figures is None:
            return self.now().threads
        stars = self.scraps() if stars is None else stars
        figures = self.figures() if figures is None else figures
        again = Again(stars) if again is None else again
        links = self.linked(stars, figures, again) if links is None else links
        order = {f["figure_id"]: i for i, f in enumerate(figures)}
        called = {f["figure_id"]: [(n, f["kind"]) for n in (f["name"], *f["aliases"]) if n] if f["kind"] != "law" else [] for f in figures}

        def names(figure_id: str, text: str) -> bool:
            return bool(text) and any(_text_mentions(text, *n) for n in called[figure_id])

        with self.db.read() as conn:
            tied = {(r["star_id"], r["figure_id"]) for r in conn.execute("SELECT * FROM world_links WHERE state='on'")}
        found: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

        def join(a: str, b: str, rank: int, line: str, star: dict[str, Any] | None, label: str) -> None:
            pair = (a, b) if order[a] < order[b] else (b, a)
            if star and star["question_key"] and len(star["body"].split()) <= 45:
                line = " ".join(star["body"].split())  # a short answer is kept whole
            found[pair].append({"rank": rank, "line": shorten(line), "star": star["star_id"] if star else "", "label": label,
                                "at": star["updated_at"] if star else "", "answer": bool(star and star["question_key"])})

        for f in figures:  # a law is the writer's own sentence too
            if f["kind"] == "law":
                for other in figures:
                    if names(other["figure_id"], f["name"]):
                        join(f["figure_id"], other["figure_id"], 1, f["name"], None, "A way of this world")
        for star in stars:
            here = links[star["star_id"]]
            if len(here) < 2:
                continue
            page = heard(star["body"])
            lines, label, same = page.lines, self.label(star), again.lines.get(star["star_id"], frozenset())
            # "Dear Idris," puts nobody together. A line has to say something.
            says = {i: {n for name in called[i] for n in page.says(*name) - same if star["owner_id"] or len(lines[n][0].split()) > 2} for i in here}
            whose = {i for i in here if star["owner_id"] == i or (star["star_id"], i) in tied or names(i, star["title"]) or names(i, star.get("from", ""))}
            opening = next((line for n, (line, _, _) in enumerate(lines) if n not in same and len(line.split()) >= 4), "")
            for x, a in enumerate(here):
                sa = says[a]
                for b in here[x + 1:]:
                    sb = says[b]
                    both = sa & sb
                    if star["question_key"] in (f"pair-{a}", f"pair-{b}"):
                        join(a, b, 0, " ".join(star["body"].split()), star, label)
                    elif both:
                        join(a, b, 1, lines[min(both, key=lambda n: abs(len(lines[n][0]) - 90))][0], star, label)
                    elif whose & {a, b} and (told := sb if a in whose else sa):
                        join(a, b, 1 if star["owner_id"] else 2, lines[min(told, key=lambda n: abs(len(lines[n][0]) - 90))][0], star, label)
                    else:
                        best_close = None
                        if sa and sb:
                            for n in sa:
                                if (n - 1) in sb and lines[n][2] == lines[n - 1][2]:
                                    if best_close is None or n - 1 < best_close:
                                        best_close = n - 1
                                if (n + 1) in sb and lines[n][2] == lines[n + 1][2]:
                                    if best_close is None or n < best_close:
                                        best_close = n
                        if best_close is not None:
                            join(a, b, 2, f"{lines[best_close][0]} {lines[best_close + 1][0]}", star, label)
                        elif opening and star.get("from") and ({a, b} & whose) and any(names(i, f"{star['to']}\n{star['place']}") for i in {a, b} - whose):
                            join(a, b, 3, opening, star, label)  # one wrote to the other, or wrote from there
        out = []
        for (a, b), lines_ in found.items():
            best = sorted(sorted(lines_, key=lambda e: e["at"], reverse=True), key=lambda e: e["rank"])
            out.append({"a": a, "b": b, "count": len(best), "at": max(e["at"] for e in best), "lines": [{k: e[k] for k in ("star", "line", "label", "answer")} for e in best[:8]], "rank": best[0]["rank"]})
        out.sort(key=lambda t: t["at"], reverse=True)
        out.sort(key=lambda t: (t["rank"] > 2, -t["count"]))
        return out

    @staticmethod
    def apart(threads: list[dict[str, Any]], stars: list[dict[str, Any]], figures: list[dict[str, Any]], links: dict[str, list[str]]) -> list[list[str]]:
        """People who are each on more than one page, and never yet together."""
        seen = Counter(i for s in stars if not s["question_key"] for i in links[s["star_id"]])
        joined = {(t["a"], t["b"]) for t in threads}
        people = [f["figure_id"] for f in figures if f["kind"] == "person" and seen[f["figure_id"]]]
        pairs = [(a, b) for x, a in enumerate(people) for b in people[x + 1:] if (a, b) not in joined and seen[a] + seen[b] > 2]
        return [list(p) for p in sorted(pairs, key=lambda p: -(seen[p[0]] + seen[p[1]]))[:3]]

    def candidates(self, stars: list[dict[str, Any]], figures: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Names not yet placed, each with a line that shows it in use."""
        with self.db.read() as conn:
            known = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM world_names")}
        taken = {n.casefold() for f in figures for n in (f["name"], *f["aliases"], *f["name"].split())}
        dismissed = {n.casefold() for n, r in known.items() if r["status"] == "no"}
        texts = [s["body"] for s in stars]
        found = dict(find_names(texts, [s["hints"] for s in stars]))
        found_words = {w for other in found for w in other.split()}
        places = {h for s in stars if s["source"] == "piece" for h in s["hints"]}
        for name, count in find_places(texts).items():
            words = name.split()
            if name not in found and found_words.isdisjoint(words):
                found[name] = count
                found_words.update(words)
                places.add(name)
            elif name in found and count * 2 > found[name]:
                places.add(name)
        pages = [heard(t) for t in texts]
        for name, row in known.items():
            if row["status"] in ("found", "asked") and name not in found:
                found[name] = sum(page.names(name) for page in pages)
        out = []
        for name, count in found.items():
            if not count or name.casefold() in taken or name.casefold() in dismissed:
                continue
            out.append({"name": name, "count": count, "kind": known.get(name, {}).get("kind", "") or ("place" if name in places else "")})
        return [{**c, "line": self.line_with(c["name"], texts, pages=pages)} for c in sorted(out, key=lambda c: (-c["count"], c["name"]))[:40]]

    @staticmethod
    def line_with(name: str, texts: list[str], pages: list[Heard] | None = None) -> str:
        pattern = mentions(name)
        best = ""
        for page in (pages if pages is not None else (heard(t) for t in texts)):
            for sentence in page.sentences if page.names(name) else ():
                line = sentence.strip()
                if pattern.search(line) and (not best or abs(len(line) - 80) < abs(len(best) - 80)):
                    best = line
        return best if len(best) <= 220 else best[:217].rstrip() + "…"

    def warm(self, pause: float = 0.004) -> None:
        """Read the whole book once, a page at a time and out of the way, so that the first look at it is as quick as the next."""
        called = [(n, f["kind"]) for f in self.figures() for n in (f["name"], *f["aliases"]) if n and f["kind"] != "law"]
        for star in self.scraps():
            page = heard(star["body"])
            page.lines, page.capitals, page.everyday, page.places, page.keys, page.runs
            for name in called:
                page.names(*name)
            time.sleep(pause)
        self.next_step()
        time.sleep(pause)
        self.state()

    def state(self) -> dict[str, Any]:
        return self.db.kept("world-state", self._state)

    def _state(self) -> dict[str, Any]:
        now = self.now()
        stars, figures, links, threads = now.stars, now.figures, now.links, now.threads
        answered = Counter(s["owner_id"] for s in stars if s["question_key"])
        return {
            "book": self.db.project_name,
            "stars": [
                {
                    "id": s["star_id"], "title": s["title"], "source": s["source"], "owner": s["owner_id"],
                    "words": len(s["body"].split()), "excerpt": " ".join(s["body"].split())[:180], "called": page_name(s, 60),
                    "figures": links[s["star_id"]], "page": min(now.again.pages.get(s["star_id"], ("",))),
                }
                for s in stars
            ],
            "figures": [
                {"id": f["figure_id"], "kind": f["kind"], "name": f["name"], "said": spoken(f["name"], f["kind"]), "answered": min(answered[f["figure_id"]], ENOUGH[f["kind"]]), "questions": ENOUGH[f["kind"]]}
                for f in figures
            ],
            "story": {"answered": len({s["question_key"] for s in stars if s["owner_id"] == STORY and s["question_key"]}), "questions": len(QUESTIONS[STORY])},
            "names": now.names,
            "threads": threads[:120],
            "apart": self.apart(threads, stars, figures, links),
        }

    def dossier(self, figure_id: str) -> dict[str, Any]:
        """All the writer has said about one figure, in their own words."""
        figure, now = self.figure(figure_id), self.now()
        stars, links = now.stars, now.links
        answers = [s for s in stars if s["owner_id"] == figure_id and s["question_key"]]
        found = [s for s in stars if figure_id in links[s["star_id"]] and not (s["owner_id"] == figure_id and s["question_key"])]
        called = [(n, figure["kind"]) for n in (figure["name"], *figure["aliases"]) if n and figure["kind"] not in ("law", STORY)]

        def told(star: dict[str, Any]) -> list[str]:
            """The sentences that name them. If it is about them without saying so, how it opens."""
            page, same = heard(star["body"]), now.again.lines.get(star["star_id"], ())
            full = [n for n, (line, _, _) in enumerate(page.lines) if len(line.split()) > 2 and n not in same] or range(len(page.lines))  # "Dear Idris," says nothing
            says = {n for name in called for n in page.says(*name)}
            return [shorten(page.lines[n][0]) for n in ([n for n in full if n in says] or full[:1])]

        return {
            "figure": {k: figure[k] for k in ("figure_id", "kind", "name", "aliases")},
            "answers": [{"id": s["star_id"], "key": s["question_key"], "question": s["question"], "body": s["body"]} for s in answers],
            "stars": [{"id": s["star_id"], "title": s["title"], "source": s["source"], "body": s["body"], "label": self.label(s), "lines": told(s)} for s in found],
        }

    def as_text(self, figure_id: str, limit: int = 3600) -> str:
        """A figure's dossier as plain text for the local model."""
        d = self.dossier(figure_id)
        parts = [f"{d['figure']['kind'].upper()}: {d['figure']['name']}"]
        parts += [f"Asked: {a['question']}\nThey wrote: {a['body']}" for a in d["answers"]]
        parts += [f"From their notes: {s['body']}" for s in d["stars"]]
        if figure_id == STORY:
            figures = self.figures()
            names = {f["figure_id"]: f["name"] for f in figures}
            parts += [f"In it: {f['name']} ({f['kind']})" for f in figures]
            parts += [f"{names[t['a']]} and {names[t['b']]}, in their own words: “{t['lines'][0]['line']}”" for t in self.threads()[:14] if t["a"] in names and t["b"] in names]
        out = ""
        for part in parts:
            room = limit - len(out)
            if room < 80:
                break
            out += part[:room] + "\n\n"
        return out.strip()

    # Guiding ------------------------------------------------------------

    def next_step(self, focus: str = "", skip: list[str] | None = None, has_scenes: bool = False) -> dict[str, Any]:
        """The one thing most worth doing now. Steps the writer has waved away are passed over."""
        return self.db.kept(("next", focus, tuple(skip or ()), has_scenes), lambda: self._next_step(focus, skip, has_scenes))

    def _next_step(self, focus: str, skip: list[str] | None, has_scenes: bool) -> dict[str, Any]:
        now, waved = self.now(), set(skip or [])
        stars, figures, links = now.stars, now.figures, now.links
        if not stars and not figures:
            return {"kind": "gather", "key": "gather"}
        done: dict[str, dict[str, str]] = defaultdict(dict)
        for s in stars:
            if s["question_key"]:
                done[s["owner_id"]][s["question_key"]] = s["body"]
        people = [f for f in figures if f["kind"] == "person"]
        places = [f for f in figures if f["kind"] == "place"]
        steps: list[tuple[float, dict[str, Any]]] = []
        threads = now.threads
        by_id = {f["figure_id"]: f for f in figures}

        asked_of = Counter(key for owner in done for key in done[owner])

        def ask(owner: str, kind: str, name: str, base: float, fall: float, turn: int = 0) -> None:
            if not focus and len(done[owner]) >= ENOUGH[kind]:
                return
            # Two people are never walked through the same questions in the same order.
            bank = QUESTIONS[kind]
            shift = 0 if kind == STORY else turn * 3 % len(bank)
            left = [q for q in (*bank[shift:], *bank[:shift]) if q[0] not in done[owner]]
            left = [q for q in left if f"{owner}:{q[0]}" not in waved]
            left.sort(key=lambda q: asked_of[q[0]] if kind != STORY else 0)
            passed = sum(k.startswith(f"{owner}:") for k in waved)
            so_far = len(done[owner]) + passed
            if not focus:
                base -= 4 * passed  # waved away twice: time to ask about somebody else
            step = {"kind": "question", "owner": owner, "about": name, "owner_kind": kind}
            name = spoken(name, kind)
            for i, (key, text, why) in enumerate(left):
                steps.append((base - fall * len(done[owner]) - i * 0.4 - (i > 0) * 25, {
                    **step, "key": f"{owner}:{key}", "question_key": key, "question": text.replace("{name}", name), "why": why,
                }))
            # Every other question starts from a line of their own.
            for i, (key, line, text, why) in enumerate(own_lines(owner, kind, name)):
                steps.append((base - fall * len(done[owner]) + (14 if so_far % 2 == 0 else -0.3) - i * 0.4 - (i > 0) * 25, {
                    **step, "key": f"{owner}:{key}", "question_key": key, "question": text.replace("{name}", name), "why": why, "quote": line,
                }))

        def own_lines(owner: str, kind: str, name: str) -> list[tuple[str, str, str, str]]:
            if kind not in OWN_LINE:
                return []
            figure = by_id[owner]
            called = [(n, figure["kind"]) for n in (figure["name"], *figure["aliases"]) if n]
            pairs = []
            for t in threads:
                other = by_id[t["b"] if t["a"] == owner else t["a"]] if owner in (t["a"], t["b"]) else None
                line = next((e["line"] for e in t["lines"] if not e["answer"]), "")
                asks = TOGETHER.get((kind, other["kind"])) if other and line else None
                key = f"pair-{other['figure_id']}" if other else ""
                if asks and key not in done[owner] and f"{owner}:{key}" not in waved:
                    text, why = asks[int(fingerprint(line)[10:14], 16) % len(asks)]
                    pairs.append((key, line, text.replace("{other}", spoken(other["name"], other["kind"])), why))
            found = []
            for star in reversed(stars):
                if star["question_key"] or owner not in links[star["star_id"]]:
                    continue
                page = heard(star["body"])
                for _, line, key, number in sorted({x for n in called for x in page.own(*n)}):
                    if key not in done[owner] and f"{owner}:{key}" not in waved:
                        fits = OWN_LINE[kind] if kind != "person" or _USUAL.search(line) else OWN_LINE[kind][:4]
                        left = ends.sign(line)  # a line that leaves something open asks its own question, and comes first
                        text, why = ends.ask(left, number) if left else fits[number % len(fits)]
                        found.append((not left, (key, line, text, why)))
                if len(found) >= 8:
                    break
            found = [asked for _, asked in sorted(found, key=lambda f: f[0])]
            # In turn: what is between two of them, then one line by itself.
            return [x for both in zip_longest(pairs[:8], found) for x in both if x]

        if focus:
            figure = self.figure(focus)
            ask(focus, figure["kind"], figure["name"], 100, 0)
        else:
            turns: Counter[str] = Counter()
            for f in figures:
                ask(f["figure_id"], f["kind"], f["name"], {"person": 72, "place": 66, "thing": 58, "law": 60}[f["kind"]], 9, turns[f["kind"]])
                turns[f["kind"]] += 1
            if people:
                ask(STORY, STORY, "your story", 69, 8)
            for i, c in enumerate(now.names[:12]):
                steps.append((95 - 7 * len(figures) - i + min(c["count"], 6), {"kind": "name", "key": f"name:{c['name']}", **{**c, "guess": c["kind"], "kind": "name"}}))
            if not people:
                steps.append((80, {"kind": "new", "key": "new:person", "new_kind": "person", "question": "Who can you already see?",
                                   "why": "A name is enough. If there isn't one yet, “the ferryman” or “my aunt, sort of” will do."}))
            elif not places:
                steps.append((63, {"kind": "new", "key": "new:place", "new_kind": "place", "question": f"Where is {spoken(people[0]['name'], 'person')}, when you picture them?",
                                   "why": "A town, a kitchen, a stairwell. Small places hold a story better than large ones."}))
            if people and places and not any(f["kind"] == "law" for f in figures):
                steps.append((56, {"kind": "new", "key": "new:law", "new_kind": "law", "question": "What does everyone in this world know, and nobody say?",
                                   "why": "Every world runs on something unspoken, whether it has dragons or a housing board."}))
            if figures:
                loose = sorted((s for s in stars if s["source"] != "piece" and not links[s["star_id"]] and not s["owner_id"] and s["star_id"] not in now.again.pages), key=lambda s: -min(len(s["body"]), 600))
                for i, s in enumerate(loose[:6]):
                    steps.append((52 - i * 3, {"kind": "loose", "key": f"loose:{s['star_id']}", "star_id": s["star_id"], "title": s["title"], "body": s["body"][:420]}))
            ready = [p for p in people if len(done[p["figure_id"]]) >= 2]
            if ready:
                lead = max(ready, key=lambda p: len(done[p["figure_id"]]))
                want = done[lead["figure_id"]].get("want", "")
                where = next((by_id[i]["name"] for t in threads for i in (t["a"], t["b"]) if lead["figure_id"] in (t["a"], t["b"]) and by_id[i]["kind"] == "place"), places[0]["name"] if places else "")
                called = spoken(lead["name"], "person")
                steps.append((44 if has_scenes else 76, {
                    "kind": "scene", "key": f"scene:{lead['figure_id']}", "owner": lead["figure_id"], "about": lead["name"], "want": want[:240],
                    "question": f"You know enough about {called} to write a scene." if not where else f"Put {called} in {spoken(where, 'place')}, and let something go wrong.",
                }))
        steps = [s for s in steps if s[1]["key"] not in waved]
        if not steps:
            return {"kind": "rest", "key": "rest"}
        return max(steps, key=lambda s: s[0])[1]

    # Changing -----------------------------------------------------------

    def add_stars(self, items: list[dict[str, Any]]) -> tuple[list[str], int]:
        """Keep new scraps verbatim. Returns the new ids and how many were already here."""
        made, already = [], 0
        now = utc_now()
        with self.db.transaction() as conn:
            for item in items:
                body = (item.get("body") or "").strip()
                if not body:
                    continue
                mark = fingerprint(body)
                if not item.get("question_key") and conn.execute("SELECT 1 FROM world_stars WHERE fingerprint=? AND deleted_at IS NULL", (mark,)).fetchone():
                    already += 1
                    continue
                star_id = f"st_{uuid.uuid4().hex[:16]}"
                conn.execute(
                    "INSERT INTO world_stars(star_id, body, title, source, source_ref, hints_json, owner_id, question_key, question, fingerprint, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (star_id, body, (item.get("title") or "").strip()[:200], item.get("source") or "written", item.get("source_ref") or "",
                     json.dumps(item.get("hints") or [], ensure_ascii=False), item.get("owner_id") or "", item.get("question_key") or "",
                     item.get("question") or "", mark, now, now),
                )
                made.append(star_id)
        return made, already

    def answer(self, owner_id: str, key: str, question: str, body: str) -> str:
        self.figure(owner_id)
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT star_id FROM world_stars WHERE owner_id=? AND question_key=? AND deleted_at IS NULL", (owner_id, key)
            ).fetchone()
            if row:
                conn.execute("UPDATE world_stars SET body=?, question=?, fingerprint=?, updated_at=? WHERE star_id=?",
                             (body.strip(), question, fingerprint(body), utc_now(), row["star_id"]))
                return row["star_id"]
        return self.add_stars([{"body": body, "source": "answer", "owner_id": owner_id, "question_key": key, "question": question}])[0][0]

    def edit_star(self, star_id: str, body: str) -> None:
        if self.star(star_id)["source"] == "piece":
            raise ValueError("That is a page of the book. Open it to change it.")
        with self.db.transaction() as conn:
            conn.execute("UPDATE world_stars SET body=?, fingerprint=?, updated_at=? WHERE star_id=?", (body.strip(), fingerprint(body), utc_now(), star_id))

    def set_star_gone(self, star_id: str, gone: bool) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE world_stars SET deleted_at=? WHERE star_id=?", (utc_now() if gone else None, star_id))

    def link(self, star_id: str, figure_id: str, on: bool) -> None:
        self.star(star_id), self.figure(figure_id)
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO world_links(figure_id, star_id, state) VALUES (?, ?, ?) ON CONFLICT(figure_id, star_id) DO UPDATE SET state=excluded.state",
                         (figure_id, star_id, "on" if on else "off"))

    def set_line_aside(self, figure_id: str, key: str, aside: bool) -> None:
        """A line that says nothing about somebody after all isn't shown as if it did."""
        self.figure(figure_id)
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO world_links(figure_id, star_id, state) VALUES (?, ?, ?) ON CONFLICT(figure_id, star_id) DO UPDATE SET state=excluded.state",
                         (figure_id, f"line:{key}", "off" if aside else "on"))

    def add_figure(self, kind: str, name: str) -> str:
        name = " ".join(name.split())[:160]
        if kind not in KINDS or not name:
            raise ValueError("A name is needed.")
        for f in self.now().figures:
            if f["kind"] == kind and f["name"].casefold() == name.casefold():
                return f["figure_id"]
        figure_id, now = f"fg_{uuid.uuid4().hex[:16]}", utc_now()
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO world_figures(figure_id, kind, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?)", (figure_id, kind, name, now, now))
        return figure_id

    def edit_figure(self, figure_id: str, name: str | None = None, kind: str | None = None, aliases: list[str] | None = None) -> None:
        figure = self.figure(figure_id)
        if figure_id == STORY or (kind is not None and kind not in KINDS):
            raise ValueError("That can't be changed.")
        name = " ".join((name or "").split())[:160] or figure["name"]
        others = figure["aliases"] if aliases is None else [a for a in (" ".join(x.split())[:80] for x in aliases) if a and a != name]
        with self.db.transaction() as conn:
            conn.execute("UPDATE world_figures SET name=?, kind=?, aliases_json=?, updated_at=? WHERE figure_id=?",
                         (name, kind or figure["kind"], json.dumps(others, ensure_ascii=False), utc_now(), figure_id))

    def set_figure_gone(self, figure_id: str, gone: bool) -> None:
        """Letting go of a figure leaves every scrap about it where it is."""
        with self.db.transaction() as conn:
            conn.execute("UPDATE world_figures SET deleted_at=? WHERE figure_id=?", (utc_now() if gone else None, figure_id))

    def note_name(self, name: str, kind: str = "", status: str = "found") -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO world_names(name, kind, status, updated_at) VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                "status=CASE WHEN world_names.status IN ('no', 'asked') AND excluded.status='found' THEN world_names.status ELSE excluded.status END, "
                "kind=CASE WHEN excluded.kind='' THEN world_names.kind ELSE excluded.kind END, updated_at=excluded.updated_at",
                (name, kind, status, utc_now()),
            )

    # While writing ---------------------------------------------------------

    def on_page(self, piece_id: str) -> list[dict[str, Any]]:
        """Who and what a page is about, with what the writer has already worked out about each. Only where there is something."""
        now = self.now()
        figures = now.figures
        page = now.star.get(piece_id)
        if page is None:
            raw = self.db.get_piece(piece_id, include_tracks=False)
            if raw is None or not raw.get("is_active") or raw.get("epistemic_layer") != "manuscript":
                return []
            body = (raw["body"] or "").strip()
            where = " ".join((raw["city"] or "").split())
            if not (body or where):
                return []
            page = {
                "star_id": raw["piece_id"], "body": body, "title": raw["title"] or raw["subject"] or "", "source": "piece", "source_ref": "",
                "hints": [where] if 1 < len(where) <= 48 else [], "owner_id": "", "question_key": "", "question": "",
                "fingerprint": fingerprint(body) if body else "", "created_at": raw["created_at"], "updated_at": raw["updated_at"], "deleted_at": None,
                "also": "\n".join(x for x in (where, raw["displayed_sender"], raw["addressee"]) if x),
                "form": raw["form"], "from": raw["displayed_sender"] or "", "to": raw["addressee"] or "", "place": where,
            }
        here = set(now.links.get(piece_id) or self.linked([page], figures)[piece_id])
        out = []
        for f in figures:
            fid = f["figure_id"]
            if fid not in here:
                continue
            said = now.answers_by_owner.get(fid)
            if said:
                out.append({"id": fid, "name": f["name"], "kind": f["kind"], "said": said})
        return out

    def settle(self, piece_id: str) -> dict[str, Any]:
        """A page has just been put down. A place the writer named on its line joins the world; names only used in the
        text are pointed out, once each, and left for the writer to decide."""
        page = self.now().star.get(piece_id) or next((p for p in self.pieces() if p["star_id"] == piece_id), None)
        if page is None:
            return {"placed": [], "new": []}
        with self.db.read() as conn:
            gone = {r["name"].casefold() for r in conn.execute("SELECT name FROM world_figures")}
            gone |= {r["name"].casefold() for r in conn.execute("SELECT name FROM world_names WHERE status='no'")}
            asked = {r["name"] for r in conn.execute("SELECT name FROM world_names WHERE status='asked'")}
        placed = []
        for where in page["hints"]:
            if where.casefold() not in gone:
                placed.append({"id": self.add_figure("place", where), "name": where})
        text = f"{page['title']}\n{page['body']}"
        new = [{"name": c["name"], "kind": c["kind"]} for c in self.now().names if c["name"] not in asked and mentions(c["name"]).search(text) and (c["kind"] == "place" or c["count"] > 1)][:3]
        for one in new:
            self.note_name(one["name"], one["kind"], "asked")
        return {"placed": placed, "new": new}

    def export_markdown(self) -> str:
        titles = {"person": "People", "place": "Places", "thing": "Things", "law": "Ways of this world"}
        out = [f"# The world of {self.db.project_name}", ""]

        def tell(figure_id: str, heading: str) -> None:
            d = self.dossier(figure_id)
            out.extend([heading, ""])
            for a in d["answers"]:
                out.extend([f"*{a['question']}*", "", a["body"], ""])
            for s in (s for s in d["stars"] if s["source"] != "piece"):
                out.extend(["> " + s["body"].replace("\n", "\n> "), ""])

        if any(s["owner_id"] == STORY for s in self.stars()):
            tell(STORY, "## The story")
        figures = self.figures()
        for kind in KINDS:
            some = [f for f in figures if f["kind"] == kind]
            if some:
                out.extend([f"## {titles[kind]}", ""])
                for f in some:
                    tell(f["figure_id"], f"### {f['name']}")
        stars = self.stars()
        links = self.linked(stars, figures)
        loose = [s for s in stars if not links[s["star_id"]] and not s["owner_id"]]
        if loose:
            out.extend(["## Not about anyone yet", ""])
            for s in loose:
                out.extend([f"### {s['title']}" if s["title"] else "---", "", s["body"], ""])
        return "\n".join(out)
