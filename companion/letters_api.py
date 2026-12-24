"""Routes for Letters, and what the local model is asked there."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import muse
from .letters import Letters
from .llm import LocalLLMClient

if TYPE_CHECKING:
    from .app import AppContext

Form = Literal["letter", "postcard", "email", "note", "playlist"]
Arrived = Literal["", "unknown", "delivered", "sent_unconfirmed", "unsent_draft", "private_only", "delayed", "lost", "shared_playlist"]

SYSTEM_PROMPT = (
    "You are helping someone make their first book. It is told only through what two people send each other: letters, postcards, emails, notes, playlists. "
    "You are not the writer. Never write or rewrite any of it, not even one line. Ask, notice, and quote their exact words when you refer to them. "
    "Never present an invention as something they wrote. If something is left open on purpose, do not settle it. "
    "Use plain words, no writing-class terms, no praise, no headings. At most four short sentences. "
    "Reply in the language they are writing in. "
    "If the writer says they may hurt themselves or are in danger, set all of this aside: say plainly that you are only a program on their computer, "
    "and ask them to contact local emergency services or someone they trust right now."
)
ASKS = {
    "unsaid": "What is this piece not saying? Quote the place where you can feel it, and ask me one question about it.",
    "voice": "Does this sound like the person who signed it, going by the other things they wrote? Quote one line that does and one that could be anybody.",
    "reader": "What would the person receiving this notice first, and what might they get wrong?",
    "drift": "I said what this book must not become. Does this piece lean that way anywhere? Quote the line if so. If it doesn't, say so in one sentence.",
}


class Begin(BaseModel):
    one: str = Field(max_length=400)
    other: str = Field(max_length=400)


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


class Place(BaseModel):
    before: str = ""


class Talk(BaseModel):
    ask: Literal["unsaid", "voice", "reader", "drift"] | None = None
    text: str = Field(default="", max_length=20_000)
    shown: str = Field(default="", max_length=20_000)


def one_line(text: str | None, longest: int) -> str:
    lines = [ln.strip().strip('"“”*') for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines and len(lines[-1]) <= longest else ""


def model_spark(llm: LocalLLMClient, letters: Letters, sender: str) -> str:
    """A next letter, suggested from what is already there. Empty if the model can't."""
    result = llm.generate(
        SYSTEM_PROMPT + f" Now suggest one thing {sender} could write next, and in which form. Start from a specific detail in what is already written. "
        "Say what to write about, not what to say. One sentence, under 28 words, nothing else.",
        letters.overview(), max_tokens=110, temperature=0.9, timeout=60,
    )
    return one_line(result["text"], 260)


def two_doors(llm: LocalLLMClient, letters: Letters, piece_id: str) -> dict[str, str]:
    """How one piece reads if the open question goes each way."""
    wondering = letters.about()["open"]
    page = letters.as_text(piece_id, 3600)
    out = {}
    for side in ("one", "other"):
        result = llm.generate(
            SYSTEM_PROMPT + " Read the first piece below while believing one thing is true. Say in at most two sentences how it reads then, "
            "quoting the line that changes most. If a line makes this belief impossible, quote it and say so.",
            f"{page}\n\nBelieve this is true: {wondering[side] or wondering['question']}", max_tokens=160, temperature=0.4, timeout=60,
        )
        out[side] = re.sub(r"\n{2,}", "\n", (result["text"] or "").strip())[:700]
    return out


def add_letter_routes(app: FastAPI, ctx: "AppContext") -> None:
    def letters() -> Letters:
        return Letters(ctx.db)

    def known(work: Any) -> Any:
        try:
            return work()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="That one isn't here any more.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/letters")
    def state() -> dict[str, Any]:
        return letters().state()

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
        return {"spark": letters().next_spark(req.skip)}

    @app.post("/api/letters/ask")
    def ask() -> dict[str, Any]:
        llm, room = ctx.active_llm(), letters()
        if llm is None or not room.ready():
            return {"line": ""}
        sender = room.quieter()
        return {"line": model_spark(llm, room, sender), "from": sender}

    @app.post("/api/letters")
    def add(req: Piece) -> dict[str, Any]:
        room = letters()
        made = known(lambda: room.add(req.form or "letter", **{k: v for k, v in req.details().items() if isinstance(v, str)}))
        if req.tracks:
            made = known(lambda: room.edit(made["id"], tracks=[t.model_dump() for t in req.tracks]))
        ctx.recompute.recompute_piece(made["id"])
        return made

    @app.get("/api/letters/{piece_id}")
    def one(piece_id: str) -> dict[str, Any]:
        return known(lambda: letters().piece(piece_id))

    @app.patch("/api/letters/{piece_id}")
    def edit(piece_id: str, req: Piece) -> dict[str, Any]:
        out = known(lambda: letters().edit(piece_id, form=req.form, **req.details()))
        ctx.recompute.recompute_piece(piece_id)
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

    @app.post("/api/letters/{piece_id}/doors")
    def doors(piece_id: str) -> dict[str, Any]:
        llm = ctx.active_llm()
        return known(lambda: two_doors(llm, letters(), piece_id)) if llm else {"one": "", "other": ""}

    @app.get("/api/letters/{piece_id}/talk")
    def heard(piece_id: str) -> dict[str, Any]:
        return {"messages": ctx.journal.messages(f"piece:{ctx.db.project_name}:{piece_id}")}

    @app.delete("/api/letters/{piece_id}/talk")
    def forget(piece_id: str) -> dict[str, Any]:
        ctx.journal.clear_messages(f"piece:{ctx.db.project_name}:{piece_id}")
        return {"messages": []}

    @app.post("/api/letters/{piece_id}/talk")
    def talk(piece_id: str, req: Talk) -> StreamingResponse:
        """The same conversation the piece has in Book, asked with letters in mind."""
        llm = ctx.active_llm()
        page = known(lambda: letters().as_text(piece_id))
        said = ASKS[req.ask] if req.ask else req.text.strip()
        if not said:
            raise HTTPException(status_code=400, detail="Say something first.")

        def lines() -> Any:
            if llm is None:
                yield json.dumps({"error": "not_connected"}) + "\n"
                return
            for event in muse.talk(ctx.journal, llm, f"piece:{ctx.db.project_name}:{piece_id}", page, said, req.shown.strip() or None, system=SYSTEM_PROMPT):
                yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")


__all__ = ["add_letter_routes"]
