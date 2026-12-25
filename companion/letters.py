"""Pieces (called letters in the code and the database): a book written out of order. Plain pages, letters, postcards, emails,
notes and playlists are written loose, in any order, and arranged afterwards. Two people may write to each other in them.

Every piece is an ordinary piece of the open book, so Read as, Two ways and every export work on it too.
Nothing here writes prose. It keeps, arranges, and offers one thing to write next."""

from __future__ import annotations

from collections import Counter
from datetime import date
from functools import lru_cache
from typing import Any

from .db import LOOSE_ORDER, CompanionDB
from .ear import SURE, Voice, closest, describe_voice, passages, two_lines
from .multilingual import split_sentences_with_spans
from .pages import name_of as named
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

FORMS = {"prose": "prose", "letter": "letter", "postcard": "letter", "email": "email", "note": "note", "playlist": "playlist"}
NAMED = {"letter": "a letter", "postcard": "a postcard", "email": "an email", "note": "a note", "playlist": "a playlist", "prose": "a page"}
SILENCES = ("", "same-day", "days", "weeks", "months", "a-year", "years")
HANDS = ("pen", "quick", "type", "print")
NOTES = ("look", "silence", "lean", "spark")
# What the room calls each detail, and where the book keeps it.
DETAILS = {
    "title": "title", "body": "body", "subject": "subject", "from": "displayed_sender", "to": "addressee",
    "place": "city", "when": "written_time_label", "arrived": "delivery_status", "reply_to": "reply_to_piece_id",
}
CLEAR = 0.2  # how much closer to one voice than the other before saying so
PROOF = 10  # signed letters the listener has to be tried on first, and it has to know nearly all of them
NEVER_READ = {"unsent_draft", "private_only", "lost"}

# Ways in that suit any book and ask for no form at all: a scene, a poem, a list, one line. key, what to write, why.
OPEN_SPARKS: tuple[tuple[str, str, str], ...] = (
    ("o-room", "A room in this book, before anyone walks in.", "Stay until you notice the thing that shouldn't be there."),
    ("o-overheard", "Something you overheard this week, said by someone in the book instead.", "Real talk is stranger than invented talk. Borrow it."),
    ("o-hands", "Somebody making something with their hands while they talk.", "People say more when they're looking at something else."),
    ("o-one", "If this book could keep only one sentence, what is it today?", "You can change your mind tomorrow."),
    ("o-table", "A meal, and who isn't eating.", "Everybody lies a little at a table."),
    ("o-unrelated", "Something that has nothing to do with this book.", "What you write when you look away often turns out to belong."),
    ("o-door", "Someone stands outside a door and doesn't knock.", "You don't have to know why yet. They might not either."),
    ("o-ten", "Ten things that are true in this book. Don't stop to choose.", "The seventh is usually the interesting one."),
    ("o-bad", "The bad version of a scene you've been putting off.", "Nobody will see it. There is usually one good line in the wreck."),
    ("o-object", "Follow one object through three pairs of hands.", "Watch the thing, and the people come with it."),
    ("o-funny", "The funniest thing that happens.", "Even the saddest books have one. It lets the reader trust you."),
    ("o-walk", "The way from one place in this book to another, on foot.", "A walk gives a thought somewhere to go."),
    ("o-last", "The last page, as it looks from here.", "You're allowed to be wrong. It gives you something to walk towards."),
    ("o-child", "What would a child of nine say this book is about?", "They'd be right about half of it."),
    ("o-weather", "The worst weather this book will ever have.", "Weather gives everybody the same problem and shows who they are."),
    ("o-kind", "Somebody says no, kindly.", "Refusals are where people are most themselves."),
    ("o-you", "A page that is just you, today. No characters.", "Your own voice is the one the others are made from."),
    ("o-two", "Two people disagree about something very small.", "It is never about the small thing."),
)
# For books where two people write to each other. key, form, what to write, why. {a} writes; {b} would read it.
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
PLACE_SPARKS: tuple[tuple[str, str, str], ...] = (
    ("ears", "Everything you can hear in {place} before six in the morning.", "Write the sounds first. The place will build itself around them."),
    ("return", "Somebody goes back to {place}, and it isn't how they left it.", "One changed thing, seen closely, does more than ten."),
    ("small", "The smallest true thing about {place}.", "Not the monument. The man who sells water beside it."),
    ("way-there", "How to get to {place}, for someone who has forgotten.", "Directions are a love letter with the feeling taken out. Leave it out."),
)
_BETWEEN = {key for key, *_ in SPARKS}
_PLACES = {key for key, *_ in PLACE_SPARKS}


class Letters:
    """Loose pieces of any kind, put in order later. Two people may write to each other in them; nobody has to."""

    def __init__(self, db: CompanionDB, listener: Any = None):
        self.db = db
        self.listener = listener
        db.make(SCHEMA_SQL)

    # What the room knows about the book -----------------------------------

    def about(self) -> dict[str, Any]:
        kept = self.db.get_settings().get("letters") or {}
        return {
            "people": kept.get("people") or [],
            "open": {"question": "", "one": "", "other": "", **(kept.get("open") or {})},
            "avoid": kept.get("avoid") or "",
            "ideas": kept.get("ideas") or [],
            "loose": kept.get("loose") or "",
            "let_be": kept.get("let_be") or [],
            "begun": bool(kept.get("begun") or kept.get("people")),
        }

    def _keep(self, about: dict[str, Any]) -> None:
        self.db.update_setting("letters", about)

    def ready(self) -> bool:
        return self.about()["begun"]

    def begin(self, one: str = "", other: str = "") -> None:
        """Start, with two people who write to each other or with nobody in particular."""
        if one.strip() or other.strip():
            self._name(one, other)
        self._keep({**self.about(), "begun": True})
        self.loose_chapter()

    def _name(self, one: str, other: str) -> None:
        names = [" ".join(n.split())[:80] for n in (one, other)]
        if not all(names):
            raise ValueError("Give them each something to be called. An initial is enough.")
        if names[0].casefold() == names[1].casefold():
            raise ValueError("Call them two different things, so you can tell who is writing.")
        about = self.about()
        if about["people"]:
            raise ValueError("There are two people here already.")
        world = World(self.db)
        known = {f["name"].casefold(): f["figure_id"] for f in world.figures() if f["kind"] == "person"}
        about["people"] = [
            {"name": name, "hand": hand, "figure": known.get(name.casefold()) or world.add_figure("person", name)} for name, hand in zip(names, ("pen", "quick"))
        ]
        self._keep(about)

    def change(self, people: list[dict[str, Any]] | None = None, open_question: dict[str, str] | None = None, avoid: str | None = None) -> None:
        if people is not None and not self.about()["people"]:
            if len(people) == 2 and any(p.get("name", "").strip() for p in people):
                self._name(people[0].get("name", ""), people[1].get("name", ""))
        about = self.about()
        if open_question is not None:
            about["open"] = {k: " ".join(open_question.get(k, about["open"][k]).split())[:300] for k in ("question", "one", "other")}
        if avoid is not None:
            about["avoid"] = avoid.strip()[:1000]
        renamed = []
        if people is not None and len(people) == len(about["people"]):
            named = []  # on the side until it is certain that they can be called this
            for old, new in zip(about["people"], people):
                name = " ".join(new.get("name", "").split())[:80] or old["name"]
                if name != old["name"]:
                    renamed.append((old["name"], name, old.get("figure")))
                named.append({**old, "name": name, "hand": new["hand"] if new.get("hand") in HANDS else old["hand"]})
            if len({p["name"].casefold() for p in named}) < 2:
                raise ValueError("Call them two different things, so you can tell who is writing.")
            about["people"] = named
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

    def _notes_for(self, piece_id: str) -> dict[str, dict[str, str]]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM letter_notes WHERE piece_id=?", (piece_id,)).fetchone()
        return {piece_id: dict(row)} if row is not None else {}

    def _view(self, piece: dict[str, Any], notes: dict[str, dict[str, str]]) -> dict[str, Any]:
        note = notes.get(piece["piece_id"], {})
        out = {name: piece[column] or "" for name, column in DETAILS.items()}
        out.update({k: note.get(k, "") for k in NOTES})
        out.update(id=piece["piece_id"], form="postcard" if piece["form"] == "letter" and out["look"] == "postcard" else piece["form"],
                   chapter=piece["chapter_id"], chapter_title=piece["chapter_title"], made=piece["created_at"], revision=piece["current_revision_id"])
        if piece["form"] == "playlist":
            tracks = piece["tracks"] if "tracks" in piece else self.db.get_playlist_tracks(piece["piece_id"], piece["current_playlist_version"])
            out["tracks"] = [{k: t[k] for k in ("title", "artist", "annotation", "status")} for t in tracks]
        return out

    def piece(self, piece_id: str) -> dict[str, Any]:
        piece = self.db.get_piece(piece_id)
        if piece is None or not piece["is_active"]:
            raise KeyError(piece_id)
        return self._view(piece, self._notes_for(piece_id))

    def pieces(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Everything in order, and everything still loose."""
        return self.db.kept("letters", self._pieces)

    def _pieces(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        loose_id, notes = self.about()["loose"], self._notes()
        all_pieces = self.db.list_pieces(epistemic_layer="manuscript")
        playlist_items = [(p["piece_id"], p["current_playlist_version"]) for p in all_pieces if p["form"] == "playlist"]
        tracks_by_piece = self.db.get_playlist_tracks_batch(playlist_items) if playlist_items else {}
        placed, loose = [], []
        for piece in all_pieces:
            if piece["form"] == "playlist":
                piece["tracks"] = tracks_by_piece.get(piece["piece_id"], [])
            (loose if piece["chapter_id"] == loose_id else placed).append(self._view(piece, notes))
        return placed, sorted(loose, key=lambda p: p["made"], reverse=True)

    def state(self) -> dict[str, Any]:
        about = self.about()
        placed, loose = self.pieces()
        return {"ready": self.ready(), "book": self.db.project_name, "people": about["people"], "open": about["open"], "avoid": about["avoid"],
                "placed": placed, "loose": loose}

    # Changing --------------------------------------------------------------

    def left_off(self) -> dict[str, str] | None:
        """The page written on last, and the last thing it says: somewhere to carry on from."""
        with self.db.read() as conn:
            last = conn.execute("""SELECT r.piece_id, MAX(r.created_at) AS at FROM piece_revisions r JOIN pieces p ON p.piece_id = r.piece_id
                                   WHERE p.is_active = 1 AND p.epistemic_layer = 'manuscript' AND trim(p.body) != '' GROUP BY r.piece_id ORDER BY at DESC LIMIT 1""").fetchone()
        if last is None:
            return None
        piece = self.piece(last["piece_id"])
        said = [s for s in (" ".join(s.split()) for s, _, _ in split_sentences_with_spans(piece["body"])) if len(s.split()) > 2]
        line = said[-1] if said else named(piece)
        return {"id": piece["id"], "at": last["at"], "line": line if len(line) <= 220 else "…" + line[-220:].split(" ", 1)[-1], "label": f"Carry on with {yours(piece)}"}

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
            raise ValueError("That isn't a kind of page.")
        people = [p["name"] for p in self.about()["people"]]
        answering = self.piece(details["reply_to"]) if details.get("reply_to") else None
        # A plain page belongs to nobody until the writer says so.
        between = bool(people) and form != "prose"
        sender = "" if form == "prose" else details.get("from") or (answering["to"] if answering else "") or (self.quieter() if between else "")
        other = next((n for n in people if n != sender), "") if between else ""
        to = "" if form == "prose" else details.get("to") or (answering["from"] if answering else "") or other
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
                raise ValueError("That isn't a kind of page.")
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
            chapter = (chapters[0] if chapters else self.db.create_chapter("Pages"))["chapter_id"]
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
        if not people:
            return ""
        placed, loose = self.pieces()
        said = Counter(p["from"] for p in placed + loose)
        return min(people, key=lambda n: (said[n], people.index(n)))

    @staticmethod
    @lru_cache(maxsize=1500)
    def last_question(body: str) -> str:
        asked = [s.strip() for s, _, _ in split_sentences_with_spans(body) if s.strip().endswith(("?", "؟")) and len(s.split()) > 2]
        return asked[-1] if asked and len(asked[-1]) <= 200 else ""

    @staticmethod
    def kind_of(key: str) -> str:
        """What sort of suggestion a key was."""
        if key.startswith("o-"):
            return "open"
        if key.startswith("end:"):
            return "end"
        if key in _BETWEEN:
            return "between"
        head = key.split(":")[0]
        return head if head in ("answer", "again", "gap") else "place" if head in _PLACES and ":" in key else "idea" if key else ""

    def loose_ends(self) -> list[dict[str, Any]]:
        """What the writer left open and hasn't followed yet, or asked to be left alone about."""
        placed, loose = self.pieces()
        past = {p["spark"] for p in placed + loose} | set(self.about()["let_be"])
        return [e for e in World(self.db).now().ends if e["key"] not in past]

    def let_be(self, key: str, on: bool = True) -> None:
        about = self.about()
        self._keep({**about, "let_be": [k for k in about["let_be"] if k != key][-999:] + [key] * on})

    def next_spark(self, skip: list[str] | None = None, day: int | None = None) -> dict[str, Any] | None:
        """One thing worth writing now. It never offers the same sort of thing twice running, and it steps back from
        whatever form the last few pieces took, so that no way of writing becomes the only one."""
        about = self.about()
        if not about["begun"]:
            return None
        people = [p["name"] for p in about["people"]]
        placed, loose = self.pieces()
        every = sorted(placed + loose, key=lambda p: p["made"])
        used = {p["spark"] for p in every}
        waved = [*(skip or [])]
        day = date.today().toordinal() if day is None else day
        quiet = self.quieter()
        lately = [k for k in (*(self.kind_of(p["spark"]) for p in every[-2:]), *(self.kind_of(k) for k in waved)) if k][-3:]
        forms, last = Counter(p["form"] for p in every), [p["form"] for p in every[-3:]]
        found: list[tuple[float, dict[str, Any]]] = []

        def offer(kind: str, depth: float, key: str, form: str, line: str, why: str, sender: str = "", **more: str) -> None:
            if key in used or key in waved:
                return
            score = 10.0 - depth
            if lately:
                score -= 40 * (kind == lately[-1]) + 16 * (kind in lately[:-1])
            if form:
                score -= 5 * (last[-1:] == [form] and kind != "answer") + 30 * (len(last) == 3 and set(last) == {form})
            found.append((score, {"key": key, "kind": kind, "form": form, "line": line, "why": why, "from": sender, **more}))

        def turned(items: tuple[Any, ...]) -> list[Any]:
            """The same list, starting somewhere else each day."""
            return [items[(i + day) % len(items)] for i in range(len(items))]

        # What they left open themselves comes first: they have already begun it.
        for i, e in enumerate(sorted(self.loose_ends(), key=lambda e: e["turn"])[:24]):
            promised = e["kind"] == "later" and e["form"] in FORMS and e["from"]  # promised in a letter, so told in one
            offer("end", i * 0.35, e["key"], e["form"] if promised else "", e["question"], e["why"], e["from"] if promised else "",
                  quote=e["quote"], where=e["where"], page=e["piece"], star=e["star"], carry=e["piece"] if e["kind"] == "halfway" else "")
        for i, idea in enumerate(about["ideas"]):
            who = (people[1] if idea.get("from") == "other" else people[0] if idea.get("from") == "one" else quiet) if people else ""
            names = {"a": who, "b": next((n for n in people if n != who), "")}
            offer("idea", 0.2 + i * 0.3, idea["key"], idea.get("form", ""), _fill(idea["line"], names), _fill(idea.get("why", ""), names), who if idea.get("form", "prose") != "prose" else "")
        for i, (key, line, why) in enumerate(turned(OPEN_SPARKS)):
            offer("open", 0.5 + i * 0.3, key, "", line, why)
        answered = {p["reply_to"] for p in every}
        for i, p in enumerate(reversed(every)):
            if p["id"] in answered or p["arrived"] in NEVER_READ or p["from"] not in people or p["form"] not in ("letter", "postcard", "email") or not p["body"].strip():
                continue
            other = next(n for n in people if n != p["from"])
            asked = self.last_question(p["body"])
            if asked:
                offer("answer", i * 0.5, f"answer:{p['id']}", p["form"], f"“{asked}”", f"{p['from']} asked, and nobody has answered. {other} can answer, or very carefully not.", other, reply_to=p["id"])
            elif i < 6:
                offer("answer", 1.5 + i * 0.5, f"answer:{p['id']}", p["form"], f"{other} hasn't answered “{named(p).rstrip('.')}.”", "What they leave out of the answer can be the answer.", other, reply_to=p["id"])
        names = {"a": quiet, "b": next((n for n in people if n != quiet), "")}
        if people:
            for i, (key, form, line, why) in enumerate(turned(SPARKS)):
                offer("between", 1 + i * 0.3 - (bool(every) and not forms[form]), key, form, _fill(line, names), _fill(why, names), quiet)
        places = [f["name"] for f in World(self.db).figures() if f["kind"] == "place"]
        for i, place in enumerate(places[:6]):
            key, line, why = PLACE_SPARKS[(i + len(every) + day) % len(PLACE_SPARKS)]
            offer("place", 1.2 + i * 0.4, f"{key}:{place}", "", _fill(line, {"place": place}), why, place=place)
        if len(every) >= 3:
            for i, p in enumerate(p for p in reversed(every) if len(p["body"].split()) > 40):
                other_form = min((f for f in FORMS if f not in (p["form"], "postcard", "playlist")), key=lambda f: forms[f])
                offer("again", 2.5 + i, f"again:{p['id']}", other_form, f"Take “{named(p)}” and tell it again as {NAMED[other_form]}.",
                      "This is how a style turns up: say one thing two ways and keep whichever is more alive.", p["from"] if other_form != "prose" else "")
        for before, after in zip(placed, placed[1:]):
            if after["silence"] in ("months", "a-year", "years"):
                offer("gap", 2, f"gap:{after['id']}", "", f"Between “{named(before)}” and “{named(after)}” there is a long silence. What almost got written in it?",
                      "You don't have to use it. It helps to know.")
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
        parts = [f"In parts of this book, {' and '.join(names)} write to each other."] if names else []
        if about["open"]["question"]:
            parts.append(f"Left open on purpose, never to be settled: {about['open']['question']}")
        world = World(self.db)
        for figure, label in ((STORY, "the book"), *((p["figure"], p["name"]) for p in about["people"] if p.get("figure"))):
            try:
                known = world.dossier(figure)
            except KeyError:
                continue
            said = [a["body"] for a in known["answers"]] + [s["body"] for s in known["stars"] if s["source"] != "piece"]
            if said:
                parts.append(f"The writer on {label}: " + " / ".join(" ".join(t.split())[:200] for t in said[:3]))
        return _fit(parts, limit)

    def _kept(self, leave_out: tuple[str, ...] = ()) -> list[tuple[str, str]]:
        """Every passage the writer has here, in pieces and in notes, and where it is from."""
        placed, loose = self.pieces()
        kept = [(f"{p['from'] + ', ' if p['from'] else ''}“{named(p)}”", t) for p in placed + loose if p["id"] not in leave_out for t in passages(p["body"])]
        now = World(self.db).now()  # a note this letter grew out of is not another place where the writer says the same
        return kept + [("the writer's notes", t) for s in now.stars if s["source"] != "piece" and s["star_id"] not in now.again.pages for t in passages(s["body"])]

    def passages_kept(self) -> list[str]:
        return [t for _, t in self._kept()]

    def near(self, piece: dict[str, Any], most: int = 4) -> list[tuple[str, str]]:
        """The writer's own passages, from other pieces and from their notes, that sit closest to this one."""
        kept = self._kept((piece["id"], piece["reply_to"]))
        about = " ".join([piece["title"], piece["subject"], piece["place"], piece["body"][-1500:]])
        alike = self.listener.likeness((passages(piece["body"]) or [about])[-1], [t for _, t in kept]) if self.listener and kept else None
        return closest(about, kept, most, alike)

    def heard_as(self, piece_id: str) -> str:
        """Whose voice the listener hears in a piece, or "" when it can't be sure.

        It tells two real authors apart nine times in ten, but two people made up by one writer are much harder, and there it
        can be sure and wrong. So it is tried on the letters already signed here, each against all the others, and says
        nothing at all until it knows nearly every one of them."""
        names = [p["name"] for p in self.about()["people"]]
        placed, loose = self.pieces()
        signed = {p["id"]: (p["from"], passages(p["body"])[:6]) for p in placed + loose if p["from"] in names and len(p["body"].split()) >= 40}
        if not self.listener or piece_id not in signed or len(signed) <= PROOF:
            return ""
        if self.listener.ready():
            self.listener.hear([t for _, texts in signed.values() for t in texts])

        def heard(one: str) -> str:
            said: dict[str, list[str]] = {n: [] for n in names}
            for other, (who, texts) in signed.items():
                if other not in (one, piece_id):
                    said[who] += texts
            near = self.listener.sounds_like(signed[one][1], said)
            best = max(near, key=lambda n: near[n]) if near else ""
            return best if best and near[best] >= (CLEAR if one == piece_id else 0) else ""

        known = [heard(one) == who for one, (who, _) in signed.items() if one != piece_id]
        return heard(piece_id) if sum(known) >= 0.9 * len(known) else ""

    def as_text(self, piece_id: str, limit: int = 4400, only: tuple[str, ...] = ("answers", "book", "facts", "voices", "near")) -> str:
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
        facts = self.facts(piece_id) if "facts" in only else ""
        if facts:
            parts.append("WHAT THE WRITER HAS ALREADY DECIDED\n" + facts)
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

    def facts(self, piece_id: str, limit: int = 700) -> str:
        """What World holds about whoever and whatever this piece mentions."""
        told = [f"{who['name']}: " + " / ".join(" ".join(s["body"].split())[:160] for s in who["said"][:3]) for who in World(self.db).on_page(piece_id)]
        return "\n".join(told)[:limit]

    def about_all(self, ask: str = "", limit: int = 4400) -> str:
        """The whole book, as much of it as fits: what comes closest to the question in full, and how every recent piece opens."""
        kept = self._kept()
        alike = self.listener.likeness(ask, [t for _, t in kept]) if self.listener and ask and kept else None
        near = closest(ask, kept, 5, alike) if ask else []
        found = "PASSAGES THAT MAY BEAR ON WHAT THEY ASK\n" + "\n".join(f"- {where}: “{' '.join(text.split())[:380]}”" for where, text in near) if near else ""
        return f"{self.overview(limit - len(found) - 2)}\n\n{found}".strip()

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


def yours(piece: dict[str, Any]) -> str:
    """What to call a piece to whoever wrote it: its title, or "your letter to Idris"."""
    title = piece["title"] or piece["subject"]
    if title:
        return f"“{title}”"
    whom = f" to {piece['to']}" if piece["to"] and piece["form"] not in ("prose", "note") else ""
    return f"your {'page' if piece['form'] == 'prose' else piece['form']}{whom}"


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
        # "B." at the end of a sentence needs only one full stop.
        text = text.replace(f"{{{key}}}.", value.rstrip(".") + ".").replace(f"{{{key}}}", value)
    return text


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
