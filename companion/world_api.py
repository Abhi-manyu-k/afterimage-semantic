"""Routes for World and for bringing in notes, and what the local model is asked there."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import gather, keeper, muse
from .asking import told
from .kept import unless_seen
from .letters import Letters
from .llm import LocalLLMClient
from .portrait import portraits
from .world import QUESTIONS, STORY, World, mentions

if TYPE_CHECKING:
    from .app import AppContext

ASKS = {
    "unknown": "What is the most important thing I haven't decided yet? Ask me about it.",
    "clash": "Do any of my notes disagree with each other? Quote the two places and ask me which is true.",
    "whatif": "Give me three different what-ifs that would test this, one short line each, each starting with “What if”.",
    "scene": "Which one moment here is asking to be written as a scene? Point to my own words and say in one sentence why.",
}

SYSTEM_PROMPT = (
    "You are helping someone make their first book. They have scraps of writing and are finding out who and what is in them. "
    "You are not the writer. Never write scenes, descriptions or lines for the book. Ask, notice, and offer possibilities only as what-ifs. "
    "Everything you say must rest on their own notes; quote their exact words when you refer to them, and never present an invention as something they wrote. "
    "Use plain words, no writing-class terms, no praise, no headings. At most four short sentences unless they ask for a list. "
    "Reply in the language they are writing in. "
    "If they say they may hurt themselves or are in danger, set all of this aside: say plainly that you are only a program on their computer, "
    "and ask them to contact local emergency services or someone they trust right now."
)


class NextRequest(BaseModel):
    focus: str = ""
    skip: list[str] = Field(default_factory=list, max_length=400)


class StarRequest(BaseModel):
    body: str = Field(min_length=1, max_length=400_000)
    title: str = ""
    source: Literal["written", "today", "paste"] = "written"
    figure_id: str = ""


class StarEdit(BaseModel):
    body: str | None = Field(default=None, max_length=400_000)
    gone: bool | None = None


class LinkRequest(BaseModel):
    figure_id: str
    on: bool = True


class FigureRequest(BaseModel):
    kind: Literal["person", "place", "thing", "law"]
    name: str = Field(min_length=1, max_length=400)
    star_id: str = ""


class FigureEdit(BaseModel):
    name: str | None = Field(default=None, max_length=400)
    kind: Literal["person", "place", "thing", "law"] | None = None
    aliases: list[str] | None = Field(default=None, max_length=20)
    gone: bool | None = None


class LineRequest(BaseModel):
    key: str = Field(min_length=1, max_length=80)
    aside: bool = True


class AnswerRequest(BaseModel):
    owner: str
    key: str = Field(min_length=1, max_length=80)
    question: str = Field(max_length=1000)
    body: str = Field(min_length=1, max_length=400_000)


class NameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=400)


class PromptRequest(BaseModel):
    owner: str
    question: str = Field(default="", max_length=1000)


class WorldTalkRequest(BaseModel):
    ask: Literal["unknown", "clash", "whatif", "scene"] | None = None
    text: str = Field(default="", max_length=20_000)
    shown: str = Field(default="", max_length=20_000)
    ahead: bool = False  # nothing is asked yet, only read


class SceneRequest(BaseModel):
    title: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=400_000)
    from_guide: bool = False


class BringItem(BaseModel):
    title: str = Field(default="", max_length=400)
    body: str = Field(max_length=1_000_000)


class BringRequest(BaseModel):
    source: Literal["obsidian", "notes", "file", "paste"]
    vault: str = ""
    refs: list[str] = Field(default_factory=list, max_length=gather.MAX_NOTES)
    items: list[BringItem] = Field(default_factory=list, max_length=gather.MAX_NOTES)
    split: bool = True


def tailored_question(llm: LocalLLMClient, world: World, owner: str, usual: str) -> str:
    """The guide's question, asked again through the writer's own notes. Empty if the model can't."""
    result = llm.generate(
        SYSTEM_PROMPT + " Now ask exactly one question, under 30 words, that gets at the same thing as the question you are given "
        "but starts from a specific detail in their notes. Reply with the question only.",
        f"Their notes:\n\n{world.as_text(owner, 3000)}\n\nThe question to make specific: {usual or 'What matters most here that is not decided yet?'}",
        max_tokens=110, temperature=0.8, timeout=240,
    )
    lines = [ln.strip().strip('"“”*') for ln in (result["text"] or "").splitlines() if ln.strip()]
    line = lines[-1] if lines else ""
    return line if 0 < len(line) <= 300 and line.rstrip().endswith(("?", "؟")) else ""


def what_ifs(llm: LocalLLMClient, world: World, owner: str, question: str) -> list[str]:
    result = llm.generate(
        SYSTEM_PROMPT + " Now offer exactly three what-ifs that could answer the question you are given. Make them pull in different directions. "
        "One per line, each under 18 words, each starting with “What if”. In another language, start with its own words for that. Nothing else.",
        f"Their notes:\n\n{world.as_text(owner, 3000)}\n\nThe question: {question}",
        max_tokens=200, temperature=0.95, timeout=240,
    )
    lines = [re.sub(r"^[\s\d.)•*-]+", "", ln).strip().strip('"“”') for ln in (result["text"] or "").splitlines()]
    return [ln for ln in lines if 8 < len(ln) <= 220 and ln.rstrip().endswith(("?", "؟", "."))][:3]


def model_names(llm: LocalLLMClient, texts: list[str]) -> list[dict[str, str]]:
    """Names the model finds. Kept only when the exact words are in the text, so nothing can be invented."""
    joined = "\n\n".join(texts)
    result = llm.generate(
        "You read notes for a book and list who and what is in them. List the people (including unnamed ones, such as “the ferryman”), "
        "the places, and the objects that seem to matter. Copy each exactly as it is written in the notes. "
        'Reply with JSON only: [{"name": "...", "kind": "person"}]. kind is person, place or thing. At most 12.',
        joined, max_tokens=400, temperature=0.1, timeout=120, polite=True,
    )
    if result.get("trouble") in ("busy", "replaced", "slow", "no_server", "no_model", "memory", "failed"):
        raise InterruptedError(result["trouble"])
    found = re.search(r"\[.*\]", result["text"] or "", re.S)
    try:
        items = json.loads(found.group(0)) if found else []
    except ValueError:
        return []
    out = []
    for item in items if isinstance(items, list) else []:
        name = " ".join(str(item.get("name", "")).split()) if isinstance(item, dict) else ""
        if 1 < len(name) <= 60 and item.get("kind") in ("person", "place", "thing") and mentions(name).search(joined):
            out.append({"name": name, "kind": item["kind"]})
    return out


def add_world_routes(app: FastAPI, ctx: "AppContext") -> None:
    listed: dict[str, dict[str, dict[str, Any]]] = {}

    def world() -> World:
        return World(ctx.db)

    def known(work: Any) -> Any:
        try:
            return work()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="That isn't in this world any more.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/world")
    def state(request: Request) -> Response:
        return unless_seen(request, ctx.db.kept, "world", lambda: {**world().state(), "letters": Letters(ctx.db).ready(), "two": portraits(Letters(ctx.db), world())})

    @app.post("/api/world/next")
    def next_step(req: NextRequest) -> dict[str, Any]:
        scenes = ctx.db.has_active_pieces()
        return {"step": known(lambda: world().next_step(req.focus, req.skip, scenes))}

    @app.post("/api/world/stars")
    def add_star(req: StarRequest) -> dict[str, Any]:
        w = world()
        made, already = w.add_stars([{"body": req.body, "title": req.title, "source": req.source}])
        if made and req.figure_id:
            known(lambda: w.link(made[0], req.figure_id, True))
        return {"star_id": made[0] if made else None, "already": bool(already)}

    @app.get("/api/world/stars/{star_id}")
    def one_star(star_id: str) -> dict[str, Any]:
        w = world()
        star = known(lambda: w.star(star_id))
        return {"id": star_id, "title": star["title"], "body": star["body"], "source": star["source"], "question": star["question"],
                "owner": star["owner_id"], "figures": w.linked([star], w.figures())[star_id], "page": min(w.now().again.pages.get(star_id, ("",)))}

    @app.patch("/api/world/stars/{star_id}")
    def edit_star(star_id: str, req: StarEdit) -> dict[str, Any]:
        w = world()
        if req.gone is not None:
            w.set_star_gone(star_id, req.gone)
        if req.body is not None and req.body.strip():
            known(lambda: w.edit_star(star_id, req.body or ""))
        return {"ok": True}

    @app.post("/api/world/stars/{star_id}/link")
    def link(star_id: str, req: LinkRequest) -> dict[str, Any]:
        known(lambda: world().link(star_id, req.figure_id, req.on))
        return {"ok": True}

    @app.post("/api/world/figures")
    def add_figure(req: FigureRequest) -> dict[str, Any]:
        w = world()
        figure_id = known(lambda: w.add_figure(req.kind, req.name))
        w.note_name(req.name, req.kind, "figure")
        if req.star_id:
            known(lambda: w.link(req.star_id, figure_id, True))
        return {"figure_id": figure_id}

    @app.get("/api/world/figures/{figure_id}")
    def dossier(figure_id: str) -> dict[str, Any]:
        d = known(lambda: world().dossier(figure_id))
        # The lines are what is shown. The whole of every page they are on would be most of the book.
        return {**d, "stars": [{k: v for k, v in s.items() if k != "body"} for s in d["stars"]]}

    @app.patch("/api/world/figures/{figure_id}")
    def edit_figure(figure_id: str, req: FigureEdit) -> dict[str, Any]:
        w = world()
        if req.gone is not None:
            w.set_figure_gone(figure_id, req.gone)
        elif req.name is not None or req.kind is not None or req.aliases is not None:
            known(lambda: w.edit_figure(figure_id, req.name, req.kind, req.aliases))
        return {"ok": True}

    @app.post("/api/world/figures/{figure_id}/lines")
    def set_line_aside(figure_id: str, req: LineRequest) -> dict[str, Any]:
        known(lambda: world().set_line_aside(figure_id, req.key, req.aside))
        return {"ok": True}

    @app.post("/api/world/answers")
    def answer(req: AnswerRequest) -> dict[str, Any]:
        if not req.body.strip():
            raise HTTPException(status_code=400, detail="Write something first.")
        return {"star_id": known(lambda: world().answer(req.owner, req.key, req.question, req.body))}

    @app.post("/api/world/names/dismiss")
    def dismiss(req: NameRequest) -> dict[str, Any]:
        world().note_name(req.name, status="no")
        return {"ok": True}

    @app.post("/api/world/look")
    def look() -> StreamingResponse:
        """Let the local model read the scraps for names, a few at a time."""
        llm = ctx.active_llm()
        w = world()

        def lines() -> Any:
            if llm is None or not llm.probe_status(timeout=1.5)["available"]:
                yield json.dumps({"error": "not_connected"}) + "\n"
                return
            if keeper.app_for(ctx.llm.endpoint) and not ctx.keeper.awake(ctx.llm.endpoint, ctx.llm.preferred_model):
                # Nobody asked for this, so it isn't worth waking a model for. Capital letters find most names.
                yield json.dumps({"done": True}) + "\n"
                return
            batches: list[list[str]] = [[]]
            for star in w.stars():
                text = star["body"][:3000]
                if batches[-1] and sum(map(len, batches[-1])) + len(text) > 3500:
                    batches.append([])
                batches[-1].append(text)
            for i, batch in enumerate(batches[:40]):
                try:
                    names = model_names(llm, batch) if batch else []
                except InterruptedError:  # somebody asked it something, which matters more
                    break
                for item in names:
                    w.note_name(item["name"], item["kind"])
                yield json.dumps({"read": i + 1, "of": min(len(batches), 40)}) + "\n"
            yield json.dumps({"done": True}) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.post("/api/world/ask")
    def ask(req: PromptRequest) -> StreamingResponse:
        w = world()
        known(lambda: w.figure(req.owner))
        return told(ctx.active_llm(), lambda llm: {"question": tailored_question(llm, w, req.owner, req.question)})

    @app.post("/api/world/whatif")
    def whatif(req: PromptRequest) -> StreamingResponse:
        w = world()
        known(lambda: w.figure(req.owner))
        return told(ctx.active_llm(), lambda llm: {"ideas": what_ifs(llm, w, req.owner, req.question)})

    def scope(figure_id: str) -> str:
        return f"world:{ctx.db.project_name}:{figure_id}"

    @app.get("/api/world/figures/{figure_id}/talk")
    def heard(figure_id: str) -> dict[str, Any]:
        return {"messages": ctx.journal.messages(scope(figure_id))}

    @app.post("/api/world/figures/{figure_id}/talk")
    def talk(figure_id: str, req: WorldTalkRequest) -> StreamingResponse:
        llm = ctx.active_llm()
        page = known(lambda: world().as_text(figure_id))
        said = ASKS[req.ask] if req.ask else req.text.strip()
        if not said and not req.ahead:
            raise HTTPException(status_code=400, detail="Say something first.")

        def lines() -> Any:
            if llm is None:
                yield json.dumps({"error": "not_connected"}) + "\n"
                return
            for event in muse.talk(ctx.journal, llm, scope(figure_id), page, said, req.shown.strip() or None, system=SYSTEM_PROMPT, may_look=not req.ask, ahead=req.ahead):
                yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.delete("/api/world/figures/{figure_id}/talk")
    def forget(figure_id: str) -> dict[str, Any]:
        ctx.journal.clear_messages(scope(figure_id))
        return {"messages": []}

    @app.post("/api/world/scene")
    def scene(req: SceneRequest) -> dict[str, Any]:
        """Open a page in the book. It holds the writer's own words, or nothing."""
        chapters = ctx.db.list_chapters()
        chapter = chapters[-1] if chapters else ctx.db.create_chapter("Chapter 1")
        piece = ctx.db.create_piece({"chapter_id": chapter["chapter_id"], "form": "prose", "title": req.title, "body": req.body})
        ctx.recompute.touch(piece["piece_id"])
        return {"piece_id": piece["piece_id"]}

    # Bringing notes in --------------------------------------------------

    @app.get("/api/gather/sources")
    def sources() -> dict[str, Any]:
        return {"obsidian": [{"id": v["id"], "name": v["name"]} for v in gather.vaults()], "notes": gather.notes_available()}

    @app.post("/api/gather/list")
    def listing(req: BringRequest) -> dict[str, Any]:
        """Read titles and first lines so the writer can choose. Nothing is kept yet."""
        try:
            notes = gather.read_vault(req.vault) if req.source == "obsidian" else gather.read_notes()
        except gather.GatherError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        listed.clear()
        listed[f"{req.source}:{req.vault}"] = {n["ref"]: n for n in notes}
        here = {s["source_ref"] for s in world().stars() if s["source"] == req.source}
        out = [{**gather.summary(n, req.source), "here": n["ref"] in here} for n in notes]
        return {"notes": sorted((n for n in out if n["words"]), key=lambda n: n["modified"], reverse=True)}

    @app.post("/api/gather/bring")
    def bring(req: BringRequest) -> dict[str, Any]:
        if req.source in ("obsidian", "notes"):
            notes = listed.get(f"{req.source}:{req.vault}", {})
            chosen = [notes[ref] for ref in req.refs if ref in notes]
        else:
            chosen = [{"title": i.title, "body": i.body, "ref": i.title} for i in req.items]
        scraps = [scrap for note in chosen for scrap in gather.scraps(note, req.source, req.split)]
        made, already = world().add_stars(scraps)
        return {"added": len(made), "already": already, "ids": made}


__all__ = ["QUESTIONS", "STORY", "add_world_routes"]
