"""Routes for Pieces (called letters in the code), and what the local model is asked there."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import muse
from .asking import told
from .kept import unless_seen
from .letters import Letters
from .llm import LocalLLMClient
from .quoting import as_written
from .world import World

if TYPE_CHECKING:
    from .app import AppContext

Form = Literal["prose", "letter", "postcard", "email", "note", "playlist"]
Arrived = Literal["", "unknown", "delivered", "sent_unconfirmed", "unsent_draft", "private_only", "delayed", "lost", "shared_playlist"]

SYSTEM_PROMPT = (
    "You are a careful first reader for someone writing their first book in loose pieces, to be put in order later. "
    "The shape of the book is theirs to find, so don't suggest one. "
    "You never write or rewrite any of it, not even one line. You notice, and you ask. "
    "Quote their exact words, in quotation marks, and never put words there that aren't on the page. "
    "If the book leaves something open on purpose, leave it open. "
    "If they ask whether something is good, quote the line that works hardest and say what it does, then quote the one that does the least and say why. "
    "Use short plain sentences, four at most. No praise, no headings, no lists. Reply in the language they are writing in. "
    "If the writer says they may hurt themselves or are in danger, set all of this aside: say plainly that you are only a program on their computer, "
    "and ask them to contact local emergency services or someone they trust right now."
)


class Begin(BaseModel):
    one: str = Field(default="", max_length=400)
    other: str = Field(default="", max_length=400)


class Person(BaseModel):
    name: str = Field(default="", max_length=400)
    hand: str = ""


class OpenQuestion(BaseModel):
    question: str = Field(default="", max_length=1000)
    one: str = Field(default="", max_length=400)
    other: str = Field(default="", max_length=400)


class About(BaseModel):
    people: list[Person] | None = Field(default=None, max_length=2)
    open: OpenQuestion | None = None
    avoid: str | None = Field(default=None, max_length=4000)


class Track(BaseModel):
    title: str = Field(max_length=400)
    artist: str = Field(default="", max_length=400)
    annotation: str = Field(default="", max_length=2000)
    status: Literal["present", "missing_gap", "deliberate_repeat"] = "present"


class Piece(BaseModel):
    form: Form | None = None
    title: str | None = Field(default=None, max_length=1000)
    subject: str | None = Field(default=None, max_length=1000)
    body: str | None = Field(default=None, max_length=1_000_000)
    sender: str | None = Field(default=None, max_length=400)
    to: str | None = Field(default=None, max_length=400)
    place: str | None = Field(default=None, max_length=400)
    when: str | None = Field(default=None, max_length=400)
    arrived: Arrived | None = None
    reply_to: str | None = None
    silence: str | None = None
    lean: str | None = None
    spark: str | None = Field(default=None, max_length=400)
    tracks: list[Track] | None = Field(default=None, max_length=300)

    def details(self) -> dict[str, Any]:
        out = {k: v for k, v in self.model_dump(exclude_none=True).items() if k not in ("form", "sender")}
        if self.sender is not None:
            out["from"] = self.sender
        return out


class Skip(BaseModel):
    skip: list[str] = Field(default_factory=list, max_length=600)


class LetBe(BaseModel):
    key: str = Field(pattern=r"^end:[\w-]{1,60}$")
    on: bool = True


class Place(BaseModel):
    before: str = ""


class Talk(BaseModel):
    ask: Literal["unsaid", "alive", "voice", "reader", "drift", "next", "back", "missing", "together"] | None = None
    text: str = Field(default="", max_length=20_000)
    shown: str = Field(default="", max_length=20_000)
    ahead: bool = False  # nothing is asked yet, only read


ALL = "all"  # the conversation about every piece at once
ABOUT_ALL = {
    "next": (
        "Suggest one thing I could write next. Choose one small thing above, an object, a place or a remark, that is mentioned once and never explained. "
        "Say what it is, where it came up, and what about it hasn't been told yet. One sentence, 15 to 30 words, beginning with “You could”. "
        "Don't make up anything that happened, don't say whether to write it as a scene, a letter or anything else, and don't write it for me."),
    "back": (
        "What keeps coming back in these pages without my pointing at it? Choose one plain thing, an object, a sound or a word, that is in at least two of them. "
        "Name it. Then quote a few words from one page and a few from another, saying which pages. Then ask me one short question about what it is doing there. No theories."),
    "missing": (
        "Who or what do these pages keep mentioning and never show? Name it, quote the few words that mention it, and ask me one question about it."),
    "together": (
        "Which two of these pages belong beside each other? Quote a few words from each, then say in one sentence what happens to them when they are read together."),
}


def question(letters: Letters, piece_id: str, ask: str) -> tuple[str, str]:
    """What the model is shown, and what it is asked, for one of the ready-made questions. Names do better than roles."""
    if piece_id == ALL:
        return letters.about_all(), ABOUT_ALL[ask]
    piece = letters.piece(piece_id)
    sender = piece["from"] or "the person writing"
    reader = piece["to"] or next((p["name"] for p in letters.about()["people"] if p["name"] != sender), "the other one")
    kind = {"letter": "letter", "postcard": "postcard", "email": "email", "note": "private note", "playlist": "playlist"}.get(piece["form"], "page")
    if ask == "alive":
        return letters.as_text(piece_id, only=("near",)), (
            f"Which one sentence in this {kind} is most alive? Quote it exactly, then say in one sentence what it does that the lines around it don't. "
            "If something from elsewhere in my own pages belongs beside it, quote a few words of that too.")
    if ask == "unsaid" and not piece["from"]:
        return letters.as_text(piece_id, only=("facts", "near")), (
            f"This {kind} is stepping around something. Find the place where you can feel it: a subject dropped too fast, an odd detail, a joke in the wrong spot. "
            "Reply in this order. First quote that place, under fifteen words. Then one sentence on what is being stepped around. "
            "Then one question for me, the writer, that the page doesn't already answer.")
    if ask == "unsaid":
        return letters.as_text(piece_id, only=("answers", "facts")), (
            f"{sender} is keeping something from {reader} in this {kind}. Find the place where you can feel it: a subject dropped too fast, an odd detail, a joke in the wrong spot. "
            f"Reply in this order. First quote that place, under fifteen words. Then one sentence on what {sender} seems to be stepping around. "
            "Then one question for me, the writer, that the page doesn't already answer.")
    if ask == "voice":
        most, least = letters.lines_for(piece_id)
        heard = letters.heard_as(piece_id)
        if heard and heard != piece["from"]:
            return letters.as_text(piece_id, only=("voice",)), (
                f"Something that hears only how things are written, and not what they say, finds this {kind} closer to how {heard} writes than to how {sender} does. "
                f"Begin by telling me that. Then quote the one line here that sounds least like {sender}, and say in one sentence what gives it away. Don't rewrite it. It may be on purpose, so don't call it a mistake.")
        if most:
            return letters.as_text(piece_id, only=("voice",)), (
                f"Counting words, the line here most like {sender} is “{most}” and the least like {sender} is “{least}”. "
                "In one sentence each, tell me what the first line does that the second doesn't. Don't rewrite either.")
        return letters.as_text(piece_id, only=("voice", "near")), (
            f"Quote the one line in this {kind} that only {sender} could have written, and one that anybody could have written. Say why in one sentence each.")
    if ask == "reader":
        return letters.as_text(piece_id, only=("answers",)), (
            f"{reader} has just read this {kind} from {sender}. First quote the words that will stay with {reader} longest, and say in one sentence why those. "
            f"Then quote the words {reader} is most likely to take the wrong way, and say in one sentence how.")
    avoid = letters.about()["avoid"] or "a book I have read before"
    return letters.as_text(piece_id, only=()), (
        f"I don't want my book to become this: “{avoid}” "
        f"Is there a line in this {kind} that belongs in that book instead of mine? If there is, quote it and say in one sentence what it has in common with it. "
        "If there really isn't, say only that this one doesn't lean that way.")


def two_doors(llm: LocalLLMClient, letters: Letters, piece_id: str) -> dict[str, str]:
    """The one line in a piece that turns with the open question, and what it says each way. Asking about one line
    both ways beats asking about each way alone: a small model then has to tell the two apart."""
    wondering = letters.about()["open"]
    piece = letters.piece(piece_id)
    ask = (
        f"{letters.as_text(piece_id, only=())}\n\n"
        f"A reader of this book will never be told which of these is true{': ' + wondering['question'] if wondering['question'] else '.'}\n"
        f"A. {wondering['one'] or 'Yes.'}\nB. {wondering['other'] or 'No.'}\n"
        f"Find the one sentence in {piece['from'] + chr(39) + 's' if piece['from'] else 'the'} words above that reads differently depending on which the reader believes. "
        "Prefer an odd or lonely one. Reply in exactly these three lines and nothing else:\n"
        "LINE: the sentence, copied exactly\n"
        "A: what a reader who believes A hears in it, in under 25 words\n"
        "B: what a reader who believes B hears in it, in under 25 words"
    )
    said: dict[str, str] = {}
    for warmth in (0.4, 0.8):
        text = llm.generate(SYSTEM_PROMPT, ask, max_tokens=190, temperature=warmth, timeout=240)["text"] or ""
        said = {key: value.strip().strip('"“”*').strip() for key, value in re.findall(r"^\W*(LINE|A|B)\b\W*?[:.]\s*(.+)$", text, re.M)}
        if said.get("A") and said.get("B"):
            break
    if not (said.get("A") and said.get("B")):
        return {"line": "", "one": "", "other": ""}
    # Only quote what is truly on the page.
    line = as_written(said.get("LINE", ""), f"{piece['subject']} {piece['body']}")
    return {"line": line[:400], "one": said["A"][:400], "other": said["B"][:400]}


def add_letter_routes(app: FastAPI, ctx: "AppContext") -> None:
    def letters() -> Letters:
        return Letters(ctx.db, ctx.listener)

    def known(work: Any) -> Any:
        try:
            return work()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="That one isn't here any more.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/letters")
    def state(request: Request) -> Response:
        return unless_seen(request, ctx.db.kept, "letters", letters().state)

    @app.post("/api/letters/begin")
    def begin(req: Begin) -> dict[str, Any]:
        known(lambda: letters().begin(req.one, req.other))
        return letters().state()

    @app.patch("/api/letters/about")
    def about(req: About) -> dict[str, Any]:
        known(lambda: letters().change([p.model_dump() for p in req.people] if req.people else None, req.open.model_dump() if req.open else None, req.avoid))
        return letters().state()

    @app.post("/api/letters/spark")
    def spark(req: Skip) -> dict[str, Any]:
        room = letters()
        return {"spark": room.next_spark(req.skip), "ends": len(room.loose_ends()) if room.ready() else 0}

    @app.get("/api/letters/ends")
    def loose_ends() -> dict[str, Any]:
        return {"ends": letters().loose_ends()}

    @app.post("/api/letters/ends")
    def let_be(req: LetBe) -> dict[str, Any]:
        letters().let_be(req.key, req.on)
        return {"ok": True}

    @app.post("/api/letters")
    def add(req: Piece) -> dict[str, Any]:
        room = letters()
        made = known(lambda: room.add(req.form or "prose", **{k: v for k, v in req.details().items() if isinstance(v, str)}))
        if req.tracks:
            made = known(lambda: room.edit(made["id"], tracks=[t.model_dump() for t in req.tracks]))
        ctx.recompute.touch(made["id"])
        return made

    @app.get("/api/letters/{piece_id}")
    def one(piece_id: str) -> dict[str, Any]:
        return known(lambda: letters().piece(piece_id))

    @app.patch("/api/letters/{piece_id}")
    def edit(piece_id: str, req: Piece) -> dict[str, Any]:
        out = known(lambda: letters().edit(piece_id, form=req.form, **req.details()))
        ctx.recompute.touch(piece_id)
        return out

    @app.post("/api/letters/{piece_id}/place")
    def place(piece_id: str, req: Place) -> dict[str, Any]:
        known(lambda: letters().place(piece_id, req.before))
        ctx.recompute.on_manuscript_reordered()
        return letters().state()

    @app.post("/api/letters/{piece_id}/loosen")
    def loosen(piece_id: str) -> dict[str, Any]:
        known(lambda: letters().loosen(piece_id))
        ctx.recompute.on_manuscript_reordered()
        return letters().state()

    @app.post("/api/letters/{piece_id}/settle")
    def settle(piece_id: str) -> dict[str, Any]:
        """The page has been put down. Its place joins World; names World doesn't know yet are pointed out."""
        return World(ctx.db).settle(piece_id)

    @app.get("/api/letters/{piece_id}/known")
    def on_page(piece_id: str) -> dict[str, Any]:
        """What the writer has already worked out about whoever and whatever is on this page."""
        return {"known": World(ctx.db).on_page(piece_id)}

    @app.post("/api/letters/{piece_id}/doors")
    def doors(piece_id: str) -> StreamingResponse:
        room = letters()
        known(lambda: room.piece(piece_id))
        return told(ctx.active_llm(), lambda llm: two_doors(llm, room, piece_id))

    @app.get("/api/letters/{piece_id}/talk")
    def heard(piece_id: str) -> dict[str, Any]:
        ctx.listener.catch_up(letters().passages_kept())  # so that it has heard everything by the time it's asked
        return {"messages": ctx.journal.messages(f"piece:{ctx.db.project_name}:{piece_id}")}

    @app.delete("/api/letters/{piece_id}/talk")
    def forget(piece_id: str) -> dict[str, Any]:
        ctx.journal.clear_messages(f"piece:{ctx.db.project_name}:{piece_id}")
        return {"messages": []}

    @app.post("/api/letters/{piece_id}/talk")
    def talk(piece_id: str, req: Talk) -> StreamingResponse:
        """The same conversation the piece has in Book, asked with loose pieces in mind. "all" is about every piece at once."""
        llm, room, text = ctx.active_llm(), letters(), req.text.strip()
        if req.ask and (req.ask in ABOUT_ALL) != (piece_id == ALL):
            raise HTTPException(status_code=400, detail="That can't be asked about this.")
        if piece_id == ALL and not any(room.pieces()):
            raise HTTPException(status_code=409, detail="Write one thing first, so your companion has something to go on.")
        page, said = known(lambda: question(room, piece_id, req.ask) if req.ask else (room.about_all(text) if piece_id == ALL else room.as_text(piece_id), text))
        if not said and not req.ahead:
            raise HTTPException(status_code=400, detail="Say something first.")

        def lines() -> Any:
            if llm is None:
                yield json.dumps({"error": "not_connected"}) + "\n"
                return
            for event in muse.talk(ctx.journal, llm, f"piece:{ctx.db.project_name}:{piece_id}", page, said, req.shown.strip() or None, system=SYSTEM_PROMPT, may_look=not req.ask, ahead=req.ahead):
                yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")


__all__ = ["add_letter_routes"]
