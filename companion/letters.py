"""Letters: a book written out of order. Letters, postcards, emails, notes and playlists between two
people are written loose, in any order, and arranged afterwards.

Every piece is an ordinary piece of the open book, so Read as, Two ways and every export work on it too.
Nothing here writes prose. It keeps, arranges, and offers one thing to write next."""

from __future__ import annotations

from collections import Counter
from typing import Any

from .db import LOOSE_ORDER, CompanionDB
from .ear import SURE, Voice, closest, describe_voice, passages, two_lines
from .multilingual import split_sentences_with_spans
from .world import STORY, World

TABLES = ("letter_notes",)
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS letter_notes (
    piece_id TEXT PRIMARY KEY,
    look TEXT NOT NULL DEFAULT '',
    silence TEXT NOT NULL DEFAULT '',
    lean TEXT NOT NULL DEFAULT '',
    spark TEXT NOT NULL DEFAULT ''
);
"""

FORMS = {"letter": "letter", "postcard": "letter", "email": "email", "note": "note", "playlist": "playlist"}
NAMED = {"letter": "a letter", "postcard": "a postcard", "email": "an email", "note": "a note", "playlist": "a playlist", "prose": "a page"}
SILENCES = ("", "same-day", "days", "weeks", "months", "a-year", "years")
HANDS = ("pen", "quick", "type", "print")
NOTES = ("look", "silence", "lean", "spark")
# What the room calls each detail, and where the book keeps it.
DETAILS = {
    "title": "title", "body": "body", "subject": "subject", "from": "displayed_sender", "to": "addressee",
    "place": "city", "when": "written_time_label", "arrived": "delivery_status", "reply_to": "reply_to_piece_id",
}
NEVER_READ = {"unsent_draft", "private_only", "lost"}

# key, form, what to write, why it is worth writing. {a} writes; {b} would read it.
SPARKS: tuple[tuple[str, str, str, str], ...] = (
    ("silence", "letter", "{a} writes for the first time in a long while, and doesn't say why now.", "Readers lean in when a letter leaves something out."),
    ("things-to-tell", "note", "A list on {a}'s phone called “things to tell {b}”.", "Nobody performs in their own notes. Let one of the items be crossed out."),
    ("ordinary", "letter", "An ordinary Tuesday, told by {a}. Nothing happens in it.", "Small days are what people miss. Save the drama for later."),
    ("five-songs", "playlist", "Five songs for a journey {a} is taking alone.", "The order is the message. Put the one that matters fourth."),
    ("disliked", "postcard", "A postcard from somewhere {a} didn't like.", "There isn't room to explain, which is the point."),
    ("misremember", "letter", "{a} remembers something from when they were small, and gets one detail wrong.", "{b} will notice. That's two letters from one mistake."),
    ("subject-only", "email", "An email from {a} with a subject line and nothing else.", "Decide what the empty part is before you leave it empty."),
    ("view", "letter", "{a} describes the view from where they're sitting to someone who used to know it.", "Describing a place to a person who left it shows who has changed."),
    ("shopping", "note", "A shopping list of {a}'s that turns into something else by the sixth line.", "Let the reader catch the turn before {a} does."),
    ("unsent", "letter", "The letter {a} wrote and never sent.", "Unsent letters can afford to be honest. The reader will know something {b} doesn't."),
    ("wrong-song", "playlist", "A playlist from {a} with one song that doesn't belong.", "{b} will ask about it, or very carefully not ask."),
    ("three-am", "email", "What {a} sends at three in the morning.", "Write the one that takes it back tomorrow."),
    ("never-been", "postcard", "A postcard from somewhere {a} has never been.", "People sometimes send the trip they meant to take."),
    ("buried", "letter", "Big news from {a}, mentioned once, in the middle, as if it were nothing.", "Where someone hides a thing tells you its size."),
    ("directions", "note", "Directions {a} wrote down for someone who will get lost anyway.", "Landmarks that are gone make the best directions."),
    ("nine", "letter", "One from when {a} was nine, spelling and all.", "A child says the true thing straight out. The rest of the book can take its time."),
    ("cant-listen", "playlist", "The songs {a} can't listen to any more.", "Say why for only one of them."),
    ("out-of-office", "email", "The out-of-office reply {a} leaves on. It says slightly too much.", "Comedy lets a sad thing in by the side door."),
    ("platform", "postcard", "{a} writes from a station, with four minutes left.", "A deadline makes people say what they mean, or miss it."),
    ("no-sorry", "letter", "An apology from {a} that never uses the word.", "Let {b} decide whether it counts."),
    ("dark", "note", "Something {a} typed in the dark and can't quite explain in the morning.", "Leave one word unreadable."),
    ("same-day", "letter", "They were both there. {a} tells it one way.", "Let {b} tell it another way later. Neither of them has to be right."),
    ("same-room", "playlist", "What was playing in the room they both remember.", "If they disagree about one song, keep both versions."),
    ("forward", "email", "{a} forwards something to {b} without a word. What is it?", "What people pass on without comment is a comment."),
    ("late", "letter", "A letter of {a}'s that turns up years after it was written.", "Decide what has happened since, and don't let the letter know."),
)
PLACE_SPARKS: tuple[tuple[str, str, str, str], ...] = (
    ("ears", "note", "Everything {a} can hear in {place} before six in the morning.", "Write the sounds first. The place will build itself around them."),
    ("return", "letter", "{a} goes back to {place}, and it isn't how they left it.", "One changed thing, seen closely, does more than ten."),
    ("small", "postcard", "The smallest true thing about {place}.", "Not the monument. The man who sells water beside it."),
    ("way-there", "letter", "How to get to {place}, for someone who has forgotten.", "Directions are a love letter with the feeling taken out. Leave it out."),
)


class Letters:
    def __init__(self, db: CompanionDB):
        self.db = db
        with db.read() as conn:
            conn.executescript(SCHEMA_SQL)

    # What the room knows about the book -----------------------------------

    def about(self) -> dict[str, Any]:
        kept = self.db.get_settings().get("letters") or {}
        return {
            "people": kept.get("people") or [],
            "open": {"question": "", "one": "", "other": "", **(kept.get("open") or {})},
            "avoid": kept.get("avoid") or "",
            "ideas": kept.get("ideas") or [],
            "loose": kept.get("loose") or "",
        }

    def _keep(self, about: dict[str, Any]) -> None:
        self.db.update_setting("letters", about)

    def ready(self) -> bool:
        return len(self.about()["people"]) == 2

    def begin(self, one: str, other: str) -> None:
        names = [" ".join(n.split())[:80] for n in (one, other)]
        if not all(names):
            raise ValueError("Give them each something to be called. An initial is enough.")
        if names[0].casefold() == names[1].casefold():
            raise ValueError("Call them two different things, so you can tell who is writing.")
        if self.ready():
            raise ValueError("These letters already have two people.")
        world = World(self.db)
        about = self.about()
        about["people"] = [
            {"name": name, "hand": hand, "figure": world.add_figure("person", name)} for name, hand in zip(names, ("pen", "quick"))
        ]
        self._keep(about)
        self.loose_chapter()

    def change(self, people: list[dict[str, Any]] | None = None, open_question: dict[str, str] | None = None, avoid: str | None = None) -> None:
        about = self.about()
        if open_question is not None:
            about["open"] = {k: " ".join(open_question.get(k, about["open"][k]).split())[:300] for k in ("question", "one", "other")}
        if avoid is not None:
            about["avoid"] = avoid.strip()[:1000]
        renamed = []
        if people is not None and len(people) == len(about["people"]):
            for old, new in zip(about["people"], people):
                name = " ".join(new.get("name", "").split())[:80] or old["name"]
                if name != old["name"]:
                    renamed.append((old["name"], name, old.get("figure")))
                old.update(name=name, hand=new["hand"] if new.get("hand") in HANDS else old["hand"])
            if len({p["name"].casefold() for p in about["people"]}) < 2:
                raise ValueError("Call them two different things, so you can tell who is writing.")
        if renamed:
            self._rename({old: new for old, new, _ in renamed})
        self._keep(about)
        world = World(self.db)
        known = {f["figure_id"]: f for f in world.figures()}
        for old, new, figure in renamed:
            if figure in known:
                # Notes that use the old name still belong to them.
                world.edit_figure(figure, name=new, aliases=[*known[figure]["aliases"], old])

    def _rename(self, names: dict[str, str]) -> None:
        """Change who signs each piece, in one step so two people can swap names. The writing itself is never touched."""
        with self.db.transaction() as conn:
            for column in ("displayed_sender", "addressee", "viewpoint"):
                for row in conn.execute(f"SELECT piece_id, {column} AS name FROM pieces").fetchall():
                    if row["name"] in names:
                        conn.execute(f"UPDATE pieces SET {column}=? WHERE piece_id=?", (names[row["name"]], row["piece_id"]))

    def loose_chapter(self) -> str:
        about = self.about()
        chapter = self.db.get_chapter(about["loose"]) if about["loose"] else None
        if chapter and chapter["is_active"]:
            return chapter["chapter_id"]
        made = self.db.create_chapter("Loose pages", reader_order=LOOSE_ORDER)
        self._keep({**about, "loose": made["chapter_id"]})
        return made["chapter_id"]

    # Reading ---------------------------------------------------------------

    def _notes(self) -> dict[str, dict[str, str]]:
        with self.db.read() as conn:
            return {r["piece_id"]: dict(r) for r in conn.execute("SELECT * FROM letter_notes")}

    def _view(self, piece: dict[str, Any], notes: dict[str, dict[str, str]]) -> dict[str, Any]:
        note = notes.get(piece["piece_id"], {})
        out = {name: piece[column] or "" for name, column in DETAILS.items()}
        out.update({k: note.get(k, "") for k in NOTES})
        out.update(id=piece["piece_id"], form="postcard" if piece["form"] == "letter" and out["look"] == "postcard" else piece["form"],
                   chapter=piece["chapter_id"], chapter_title=piece["chapter_title"], made=piece["created_at"], revision=piece["current_revision_id"])
        if piece["form"] == "playlist":
            tracks = piece.get("tracks") or self.db.get_playlist_tracks(piece["piece_id"], piece["current_playlist_version"])
            out["tracks"] = [{k: t[k] for k in ("title", "artist", "annotation", "status")} for t in tracks]
        return out

    def piece(self, piece_id: str) -> dict[str, Any]:
        piece = self.db.get_piece(piece_id)
        if piece is None or not piece["is_active"]:
            raise KeyError(piece_id)
        return self._view(piece, self._notes())

    def pieces(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Everything in order, and everything still loose."""
        loose_id, notes = self.about()["loose"], self._notes()
        placed, loose = [], []
        for piece in self.db.list_pieces(epistemic_layer="manuscript"):
            (loose if piece["chapter_id"] == loose_id else placed).append(self._view(piece, notes))
        return placed, sorted(loose, key=lambda p: p["made"], reverse=True)

    def state(self) -> dict[str, Any]:
        about = self.about()
        placed, loose = self.pieces()
        return {"ready": self.ready(), "book": self.db.project_name, "people": about["people"], "open": about["open"], "avoid": about["avoid"],
                "placed": placed, "loose": loose}

    # Changing --------------------------------------------------------------

    def _note(self, piece_id: str, values: dict[str, str]) -> None:
        values = {k: v for k, v in values.items() if k in NOTES}
        if values.get("silence", "") not in SILENCES or values.get("lean", "") not in ("", "open", "one", "other"):
            raise ValueError("That isn't one of the choices.")
        if not values:
            return
        with self.db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO letter_notes(piece_id) VALUES (?)", (piece_id,))
            conn.execute(f"UPDATE letter_notes SET {', '.join(f'{k}=?' for k in values)} WHERE piece_id=?", (*values.values(), piece_id))

    def add(self, form: str, **details: str) -> dict[str, Any]:
        """A new loose piece. If it answers another, it goes back the other way."""
        if form not in FORMS:
            raise ValueError("That isn't a kind of letter.")
        people = [p["name"] for p in self.about()["people"]]
        answering = self.piece(details["reply_to"]) if details.get("reply_to") else None
        sender = details.get("from") or (answering["to"] if answering else "") or (self.quieter() if people else "")
        other = next((n for n in people if n != sender), "")
        to = details.get("to") or (answering["from"] if answering else "") or other
        columns = {column: details[name] for name, column in DETAILS.items() if details.get(name)}
        if form in ("note", "playlist"):
            columns.setdefault("delivery_status", "private_only" if form == "note" else "shared_playlist")
        piece = self.db.create_piece({**columns, "chapter_id": self.loose_chapter(), "form": FORMS[form],
                                      "displayed_sender": sender or None, "addressee": None if form == "note" else to or None})
        self._note(piece["piece_id"], {"look": "postcard" if form == "postcard" else "", "spark": details.get("spark", "")})
        return self.piece(piece["piece_id"])

    def edit(self, piece_id: str, **changes: Any) -> dict[str, Any]:
        self.piece(piece_id)
        if changes.get("form") is not None:
            form = changes.pop("form")
            if form not in FORMS:
                raise ValueError("That isn't a kind of letter.")
            self._note(piece_id, {"look": "postcard" if form == "postcard" else ""})
            self.db.update_piece_autosave(piece_id, {"form": FORMS[form]})
        columns = {column: changes[name] for name, column in DETAILS.items() if changes.get(name) is not None}
        for column in ("displayed_sender", "addressee", "reply_to_piece_id"):
            if columns.get(column) == "":
                columns[column] = None
        if columns:
            self.db.update_piece_autosave(piece_id, columns)
        self._note(piece_id, {k: changes[k] for k in ("silence", "lean", "spark") if changes.get(k) is not None})
        if changes.get("tracks") is not None:
            self.db.save_tracks(piece_id, changes["tracks"])
        return self.piece(piece_id)

    def place(self, piece_id: str, before: str = "") -> None:
        """Put a piece in order, just before another one, or at the end."""
        self.piece(piece_id)
        loose_id = self.loose_chapter()
        order = [p for p in self.pieces()[0] if p["id"] != piece_id]
        at = next((i for i, p in enumerate(order) if p["id"] == before), len(order))
        if before and at == len(order):
            raise KeyError(before)
        if order:
            chapter = order[at if at < len(order) else -1]["chapter"]
        else:
            chapters = [c for c in self.db.list_chapters() if c["chapter_id"] != loose_id]
            chapter = (chapters[0] if chapters else self.db.create_chapter("Letters"))["chapter_id"]
        ids = [p["id"] for p in order if p["chapter"] == chapter]
        ids.insert(ids.index(before) if before else len(ids), piece_id)
        self.db.reorder_pieces([{"piece_id": i, "chapter_id": chapter, "piece_order": n} for n, i in enumerate(ids)])

    def loosen(self, piece_id: str) -> None:
        self.piece(piece_id)
        self.db.reorder_pieces([{"piece_id": piece_id, "chapter_id": self.loose_chapter(), "piece_order": 0}])

    # What to write next ------------------------------------------------------

    def quieter(self) -> str:
        """Whoever has written less so far."""
        people = [p["name"] for p in self.about()["people"]]
        placed, loose = self.pieces()
        said = Counter(p["from"] for p in placed + loose)
        return min(people, key=lambda n: (said[n], people.index(n)))

    @staticmethod
    def last_question(body: str) -> str:
        asked = [s.strip() for s, _, _ in split_sentences_with_spans(body) if s.strip().endswith(("?", "؟")) and len(s.split()) > 2]
        return asked[-1] if asked and len(asked[-1]) <= 200 else ""

    def next_spark(self, skip: list[str] | None = None) -> dict[str, Any] | None:
        """One thing worth writing now: a question left hanging, an idea the writer kept, or a way in."""
        about = self.about()
        people = [p["name"] for p in about["people"]]
        if len(people) != 2:
            return None
        placed, loose = self.pieces()
        every = sorted(placed + loose, key=lambda p: p["made"])
        waved = {*(skip or []), *(p["spark"] for p in every)}
        quiet = self.quieter()
        found: list[tuple[float, dict[str, Any]]] = []

        def offer(score: float, key: str, form: str, line: str, why: str, sender: str = "", **more: str) -> None:
            if key not in waved:
                found.append((score, {"key": key, "form": form, "line": line, "why": why, "from": sender or quiet, **more}))

        for i, idea in enumerate(about["ideas"]):
            who = people[1] if idea.get("from") == "other" else people[0] if idea.get("from") == "one" else quiet
            names = {"a": who, "b": next(n for n in people if n != who)}
            offer(80 - i * 0.7 + (3 if who == quiet else 0), idea["key"], idea.get("form", "letter"), _fill(idea["line"], names), _fill(idea.get("why", ""), names), who)
        answered = {p["reply_to"] for p in every}
        for i, p in enumerate(reversed(every)):
            if p["id"] in answered or p["arrived"] in NEVER_READ or p["from"] not in people or p["form"] not in ("letter", "postcard", "email") or not p["body"].strip():
                continue
            other = next(n for n in people if n != p["from"])
            fresh = 0 if every[-1]["reply_to"] else 12
            asked = self.last_question(p["body"])
            if asked:
                offer(74 + fresh - i, f"answer:{p['id']}", "letter", f"“{asked}”", f"{p['from']} asked, and nobody has answered. {other} can answer, or very carefully not.", other, reply_to=p["id"])
            elif i < 6:
                offer(66 + fresh - i, f"answer:{p['id']}", "letter", f"{other} hasn't answered “{named(p).rstrip('.')}.”", "What they leave out of the answer can be the answer.", other, reply_to=p["id"])
        forms = Counter(p["form"] for p in every)
        last = every[-1]["form"] if every else ""
        places = [f["name"] for f in World(self.db).figures() if f["kind"] == "place"]
        names = {"a": quiet, "b": next(n for n in people if n != quiet)}
        for i, (key, form, line, why) in enumerate(SPARKS):
            offer(72 - i * 0.6 - 4 * (form == last) + 2 * (bool(every) and not forms[form]), key, form, _fill(line, names), _fill(why, names))
        for i, place in enumerate(places[:6]):
            key, form, line, why = PLACE_SPARKS[(i + len(every)) % len(PLACE_SPARKS)]
            offer(71 - i * 2 - 4 * (form == last), f"{key}:{place}", form, _fill(line, {**names, "place": place}), _fill(why, names), place=place)
        if len(every) >= 3:
            for i, p in enumerate(p for p in reversed(every) if len(p["body"].split()) > 40):
                other_form = min((f for f in FORMS if f not in (p["form"], "postcard")), key=lambda f: forms[f])
                offer(69 - i * 3, f"again:{p['id']}", other_form, f"Take “{named(p)}” and tell it again as {NAMED[other_form]}.",
                      "This is how a style turns up: say one thing two ways and keep whichever is more alive.", p["from"])
        for before, after in zip(placed, placed[1:]):
            if after["silence"] in ("months", "a-year", "years"):
                offer(68, f"gap:{after['id']}", "letter", f"Between “{named(before)}” and “{named(after)}” there is a long silence. What did one of them almost send?",
                      "You don't have to use it. It helps to know.", arrived="unsent_draft")
        return max(found, key=lambda s: s[0])[1] if found else None

    # For the local model -------------------------------------------------------

    def _said_by(self, name: str, leave_out: str = "") -> list[str]:
        placed, loose = self.pieces()
        return [p["body"] for p in [*placed, *reversed(loose)] if p["from"] == name and p["id"] != leave_out and p["body"].strip()]

    def voices(self, leave_out: str = "") -> dict[str, Voice]:
        names = [p["name"] for p in self.about()["people"]]
        said = {n: self._said_by(n, leave_out) for n in names}
        return {n: Voice(said[n], [t for m in names if m != n for t in said[m]]) for n in names}

    def brief(self, limit: int = 1300) -> str:
        """What the writer has decided about the book, in their own words."""
        about = self.about()
        names = [p["name"] for p in about["people"]]
        parts = [f"The book: {' and '.join(names)} write to each other."] if names else []
        if about["open"]["question"]:
            parts.append(f"Left open on purpose, never to be settled: {about['open']['question']}")
        world = World(self.db)
        for figure, label in ((STORY, "the book"), *((p["figure"], p["name"]) for p in about["people"] if p.get("figure"))):
            try:
                known = world.dossier(figure)
            except KeyError:
                continue
            said = [a["body"] for a in known["answers"]] + [s["body"] for s in known["stars"]]
            if said:
                parts.append(f"The writer on {label}: " + " / ".join(" ".join(t.split())[:200] for t in said[:3]))
        return _fit(parts, limit)

    def near(self, piece: dict[str, Any], most: int = 4) -> list[tuple[str, str]]:
        """The writer's own passages, from other pieces and from their notes, that sit closest to this one."""
        placed, loose = self.pieces()
        kept = [(f"{p['from'] or 'someone'}, “{named(p)}”", t) for p in placed + loose if p["id"] not in (piece["id"], piece["reply_to"]) for t in passages(p["body"])]
        kept += [("the writer's notes", t) for s in World(self.db).stars() for t in passages(s["body"])]
        return closest(" ".join([piece["title"], piece["subject"], piece["place"], piece["body"][-1500:]]), kept, most)

    def as_text(self, piece_id: str, limit: int = 4400, only: tuple[str, ...] = ("answers", "book", "voices", "near")) -> str:
        """One piece, and what the companion should have in mind while reading it, as plain text.

        A small model does better when it is shown only what a question needs, so each question names its parts. It also
        mixes up two letters unless the one being asked about comes last, under its own name. That one is never cut to make room."""
        piece = self.piece(piece_id)
        itself = f"THIS IS THE ONE BEING ASKED ABOUT\n{describe(piece, 3000)}"
        parts = []
        if "answers" in only and piece["reply_to"]:
            try:
                before = self.piece(piece["reply_to"])
                parts.append(f"EARLIER, FOR BACKGROUND ONLY. {before['from'].upper() or 'THE OTHER ONE'} HAD WRITTEN THIS\n{describe(before, 900)}")
            except KeyError:
                pass
        if "book" in only:
            parts.append("ABOUT THE BOOK\n" + self.brief())
        if "voices" in only or "voice" in only:
            voices = self.voices(leave_out=piece_id)
            names = sorted(voices, key=lambda n: n != piece["from"])
            heard = [describe_voice(n, m, voices[n], voices[m]) for n, m in zip(names, reversed(names))][: 1 if "voice" in only else 2]
            if any(heard):
                parts.append("HOW THEY WRITE ELSEWHERE\n" + "\n".join(h for h in heard if h))
        near = self.near(piece) if "near" in only else []
        if near:
            parts.append("FROM ELSEWHERE IN THE WRITER'S OWN PAGES\n" + "\n".join(f"- {where}: “{' '.join(text.split())[:330]}”" for where, text in near))
        around = _fit(parts, limit - len(itself) - 2)
        return f"{around}\n\n{itself}" if around else itself

    def lines_for(self, piece_id: str) -> tuple[str, str]:
        """The line that is most like the person who signed this, and the one that is least."""
        piece = self.piece(piece_id)
        voice = self.voices(leave_out=piece_id).get(piece["from"])
        return two_lines(piece["body"], voice) if voice and min(voice.count, voice.other) >= SURE else ("", "")

    def overview(self, limit: int = 4200) -> str:
        placed, loose = self.pieces()
        parts = [self.brief()]
        for p in reversed([*placed, *reversed(loose)][-14:]):
            parts.append(describe(p, 260))
        return _fit(parts, limit)


def _fit(parts: list[str], limit: int) -> str:
    out = ""
    for part in parts:
        if limit - len(out) < 80:
            break
        out += part[: limit - len(out)] + "\n\n"
    return out.strip()


def _fill(text: str, names: dict[str, str]) -> str:
    """Put names in. A name may hold braces of its own, so this is not str.format."""
    for key, value in names.items():
        text = text.replace(f"{{{key}}}", value)
    return text


def named(piece: dict[str, Any]) -> str:
    """What to call a piece that may have no title."""
    body = piece["body"].strip()
    greeting, _, rest = body.partition("\n")
    if rest.strip() and len(greeting.split()) <= 3 and greeting.rstrip().endswith((",", ":", "!")):
        body = rest
    said = piece["title"] or piece["subject"] or " ".join(body.split())
    return (said if len(said) <= 44 else said[:44].rsplit(" ", 1)[0] + "…") or f"an empty {piece['form']}"


def describe(piece: dict[str, Any], limit: int = 2600) -> str:
    head = NAMED.get(piece["form"], "a page")
    if piece["from"]:
        head += f" by {piece['from']}"
    if piece["to"]:
        head += f" to {piece['to']}"
    for detail in (piece["place"], piece["when"]):
        head += f", {detail}" if detail else ""
    body = [piece["title"] or piece["subject"], *(f"{i}. {t['title']} {t['artist']} {t['annotation']}".strip() for i, t in enumerate(piece.get("tracks", []), 1)), piece["body"]]
    return f"[{head[0].upper()}{head[1:]}]\n" + _both_ends("\n".join(b for b in body if b), limit)


def _both_ends(text: str, limit: int) -> str:
    """How a letter opens and how it closes matter most, so a long one loses its middle."""
    if len(text) <= limit:
        return text
    head = limit * 3 // 5
    return f"{text[:head].rstrip()} […] {text[head - limit:].lstrip()}"


__all__ = ["DETAILS", "FORMS", "Letters", "TABLES", "describe", "named"]
