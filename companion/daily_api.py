"""Routes for the daily page, the companion's voice, app settings, and saving files."""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import __version__, hardware, keeper, muse
from .door import day_for, note_for
from .door import today as today_is
from .cuts import cut_from
from .io_formats import export_lossless_json, export_readable_markdown
from .journal import parse_day
from .kept import unless_seen
from .letters import Letters
from .llm import chat_models, discover_servers
from .lookup import look_up
from .pages import name_of
from .world import World

if TYPE_CHECKING:
    from .app import AppContext

MAX_PICTURE_BYTES = 30 * 1024 * 1024


class DayUpdate(BaseModel):
    body: str | None = None
    kept_line: str | None = None
    risen: bool | None = None
    note: str | None = Field(default=None, max_length=2000)  # for tomorrow
    note_piece: str | None = Field(default=None, max_length=80)


class TalkRequest(BaseModel):
    ask: Literal["question", "avoiding", "alive", "mirror"] | None = None
    text: str = Field(default="", max_length=8000)
    shown: str = Field(default="", max_length=400)
    ahead: bool = False  # nothing is asked yet, only read


class SkipRequest(BaseModel):
    skip: int = Field(default=0, ge=0)


class AppSettingsUpdate(BaseModel):
    goal: int | None = Field(default=None, ge=10, le=20000)
    light: Literal["sunrise", "day", "night"] | None = None
    horizon: Literal["city", "hills", "plain"] | None = None
    face: Literal["serif", "sans", "mono"] | None = None
    size: int | None = Field(default=None, ge=15, le=34)
    llm_with_app: bool | None = None
    lookups: Literal["ask", "off"] | None = None


class ConnectRequest(BaseModel):
    enabled: bool
    endpoint: str | None = None
    model: str | None = None


class StartRequest(BaseModel):
    app: Literal["lmstudio", "ollama"]


class ToBookRequest(BaseModel):
    text: str = Field(min_length=1)
    title: str = ""


class LookUpRequest(BaseModel):
    words: str = Field(max_length=400)


class SaveRequest(BaseModel):
    kind: Literal["pages", "book-reader", "book-chronology", "book-json", "world"]


def downloads_dir(data_dir: Path) -> Path:
    override = os.environ.get("AFTERIMAGE_EXPORT_DIR")
    folder = Path(override).expanduser() if override else Path.home() / "Downloads"
    if not override and not folder.is_dir():
        folder = data_dir / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _save_file(folder: Path, stem: str, suffix: str, data: bytes) -> dict[str, str]:
    """Write a new file, never replacing one that is already there."""
    stem = re.sub(r"[^\w .-]+", "-", stem).strip(" .-") or "Afterimage"
    for n in range(1, 1000):
        path = folder / f"{stem}{'' if n == 1 else f' {n}'}{suffix}"
        try:
            with open(path, "xb") as fh:
                fh.write(data)
        except FileExistsError:
            continue
        return {"path": str(path), "name": path.name, "folder": folder.name}
    raise HTTPException(status_code=409, detail="Too many files with that name in the folder.")


def add_daily_routes(app: FastAPI, ctx: "AppContext") -> None:
    journal = ctx.journal

    def checked(day: str) -> str:
        try:
            parse_day(day)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="That is not a date.") from exc
        return day

    def around(flat: str, at: int, needle: str) -> str:
        start = max(0, at - 40)
        if start:
            start = flat.find(" ", start, at) + 1 or at
        return ("…" if start else "") + flat[start : at + len(needle) + 70]

    def model_state() -> dict[str, Any]:
        settings = ctx.db.get_settings()
        enabled = bool(settings["llm_enabled"])
        now = ctx.keeper.now
        # While it loads there is nothing new to learn from asking it, and it has enough to do.
        status = ctx.llm.probe_status(timeout=0.8) if enabled and not ctx.keeper.busy() else None
        return {
            "enabled": enabled,
            "ready": bool(status and status["available"]),
            "reachable": bool(status and status["server_reachable"]),
            "endpoint": settings["llm_endpoint"],
            "model": (status or {}).get("selected_model") or settings["llm_model"],
            "models": chat_models((status or {}).get("models", [])),
            "waking": {**now, "seconds": round(time.time() - now["since"])} if now["state"] in ("starting", "loading", "failed") else None,
            "small": ctx.small,
            "pressure": hardware.memory_pressure(),
            "apple_silicon": hardware.is_apple_silicon(),
            "lighter": keeper.LIGHTER,
        }

    @app.get("/api/today/{day}")
    def today(day: str) -> dict[str, Any]:
        return day_for(journal, ctx.db, checked(day), ctx.listener)

    @app.put("/api/days/{day}")
    def save_day(day: str, req: DayUpdate) -> dict[str, Any]:
        checked(day)
        return journal.save_day(day, **req.model_dump())

    @app.get("/api/note")
    def note() -> dict[str, Any]:
        """The one line left for the next time: what was left today, which can still be changed, and what is waiting from before."""
        day = today_is()
        left = journal.get_day(day)
        return {"left": {"line": left["note"], "piece": left["note_piece"]}, "waiting": note_for(journal, ctx.db, Letters(ctx.db), day)}

    @app.get("/api/days")
    def days(request: Request) -> Response:
        return unless_seen(request, journal.kept, "days", every_day)

    def every_day() -> dict[str, Any]:
        out = []
        for d in journal.list_days():
            first = next(iter(muse.sentences(d["body"])), "")
            out.append(
                {
                    "date": d["date"],
                    "words": d["words"],
                    "risen": d["risen"],
                    "light": d["light"],
                    "kept_line": d["kept_line"],
                    "first_line": first[:220],
                }
            )
        return {"days": out}

    @app.get("/api/days/{day}/snapshots")
    def day_snapshots(day: str) -> dict[str, Any]:
        checked(day)
        kept = journal.snapshots(day)
        return {"cut": cut_from(journal.get_day(day)["body"], [(s["created_at"], s["body"]) for s in kept]), "snapshots": kept}

    @app.post("/api/days/{day}/opening")
    def day_opening(day: str, req: SkipRequest) -> dict[str, Any]:
        checked(day)
        # Only a companion that is already awake is asked, and only for a moment. A first line shouldn't have to be waited for.
        llm = ctx.active_llm() if ctx.keeper.now["state"] == "ready" else None
        asked = muse.ask_opening(journal, llm, day) if llm else None
        return {"line": asked or muse.opening(journal, day, req.skip), "from_model": bool(asked)}

    @app.post("/api/days/{day}/line")
    def day_line(day: str, req: SkipRequest) -> dict[str, Any]:
        checked(day)
        return {"line": muse.pick_line(journal.get_day(day)["body"], req.skip)}

    @app.post("/api/days/{day}/echo")
    def day_echo(day: str) -> dict[str, Any]:
        checked(day)
        return {"echo": muse.echo(journal, day, ctx.embeddings.encoder())}

    def stream(scope: str, page: str, req: TalkRequest) -> StreamingResponse:
        llm = ctx.active_llm()
        ask = muse.ASKS[req.ask] if req.ask else req.text.strip()
        if not ask and not req.ahead:
            raise HTTPException(status_code=400, detail="Say something first.")

        def lines() -> Any:
            if llm is None:
                yield json.dumps({"error": "not_connected"}) + "\n"
                return
            for event in muse.talk(journal, llm, scope, page, ask, req.shown.strip() or None, may_look=not req.ask, ahead=req.ahead):
                yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.post("/api/days/{day}/talk")
    def day_talk(day: str, req: TalkRequest) -> StreamingResponse:
        checked(day)
        return stream(f"day:{day}", journal.get_day(day)["body"], req)

    @app.delete("/api/days/{day}/talk")
    def forget_day_talk(day: str) -> dict[str, Any]:
        checked(day)
        journal.clear_messages(f"day:{day}")
        return {"messages": []}

    def piece_page(piece_id: str) -> tuple[str, str]:
        piece = ctx.db.get_piece(piece_id)
        if piece is None:
            raise HTTPException(status_code=404, detail="Piece not found.")
        return f"piece:{ctx.db.project_name}:{piece_id}", ctx.db.piece_searchable_text(piece)

    @app.get("/api/pieces/{piece_id}/versions")
    def versions(piece_id: str, all: bool = False) -> dict[str, Any]:
        """What was cut from a piece, and how it read before. Versions that read the same are shown once, unless all of them are
        asked for: then one counts by its details and its songs as well."""
        piece = ctx.db.get_piece(piece_id, include_tracks=False)
        if piece is None:
            raise HTTPException(status_code=404, detail="That one isn't here any more.")
        kept, last = [], None if all else (piece["body"],)
        for r in ctx.db.list_revisions(piece_id):
            this = (r["body"], r["metadata_json"], r["playlist_version"]) if all else (r["body"],)
            if this != last and (all or r["body"].strip()):
                kept.append({"id": r["revision_id"], "created_at": r["created_at"], "kind": r["checkpoint_type"], "words": len(r["body"].split()), "body": r["body"]})
            last = this
        return {"cut": cut_from(piece["body"], [(r["created_at"], r["body"]) for r in kept]), "snapshots": kept}

    @app.get("/api/pieces/{piece_id}/talk")
    def piece_messages(piece_id: str) -> dict[str, Any]:
        return {"messages": journal.messages(piece_page(piece_id)[0])}

    @app.post("/api/pieces/{piece_id}/talk")
    def piece_talk(piece_id: str, req: TalkRequest) -> StreamingResponse:
        return stream(*piece_page(piece_id), req)

    @app.delete("/api/pieces/{piece_id}/talk")
    def forget_piece_talk(piece_id: str) -> dict[str, Any]:
        journal.clear_messages(piece_page(piece_id)[0])
        return {"messages": []}

    @app.post("/api/days/{day}/to-book")
    def to_book(day: str, req: ToBookRequest) -> dict[str, Any]:
        """Copy a passage into the open book as a new piece. The page itself is left alone."""
        checked(day)
        chapters = ctx.db.list_chapters()
        chapter = chapters[-1] if chapters else ctx.db.create_chapter("Chapter 1")
        piece = ctx.db.create_piece(
            {"chapter_id": chapter["chapter_id"], "form": "prose", "title": req.title, "body": req.text}
        )
        ctx.recompute.touch(piece["piece_id"])
        return {"piece_id": piece["piece_id"], "chapter": chapter["title"] or "Untitled chapter", "book": ctx.db.project_name}

    @app.get("/api/search")
    def search(q: str = "") -> dict[str, Any]:
        needle = " ".join(q.split()).casefold()
        pieces = []
        if needle:
            for p in ctx.db.list_pieces():
                flat = " ".join(f"{p['title']} {p['body']}".split())
                at = flat.casefold().find(needle)
                if at >= 0:
                    pieces.append(
                        {
                            "piece_id": p["piece_id"],
                            "title": name_of(p),
                            "chapter": p["chapter_title"],
                            "excerpt": around(flat, at, needle),
                        }
                    )
        world = World(ctx.db)
        figures = [{"id": f["figure_id"], "name": f["name"], "kind": f["kind"]} for f in world.figures() if needle and needle in " ".join((f["name"], *f["aliases"])).casefold()]
        stars = []
        for s in world.stars() if needle else []:
            flat = " ".join(f"{s['title']} {s['body']}".split())
            at = flat.casefold().find(needle)
            if at >= 0:
                stars.append({"id": s["star_id"], "excerpt": around(flat, at, needle)})
        return {"days": journal.search(q), "pieces": pieces[:20], "figures": figures[:8], "stars": stars[:8]}

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return {"settings": journal.settings(), "model": model_state(), "data_dir": str(ctx.data_dir), "listener": ctx.listener.state()}

    @app.patch("/api/settings")
    def patch_settings(req: AppSettingsUpdate) -> dict[str, Any]:
        settings = journal.update_settings(req.model_dump(exclude_none=True))
        ctx.look_after_model()
        return {"settings": settings}

    @app.get("/api/companion")
    def companion() -> dict[str, Any]:
        return {"model": model_state()}

    @app.post("/api/companion/wake")
    def wake() -> dict[str, Any]:
        """Somebody is about to ask something, or is typing it: bring the model in now, and keep it while they think of what."""
        if ctx.llm.hold:
            ctx.keep_model()
        if ctx.active_llm() is not None and not ctx.keeper.awake(ctx.llm.endpoint, ctx.llm.preferred_model):
            ctx.wake_model()
        return {"model": model_state()}

    @app.post("/api/companion/rest")
    def rest() -> dict[str, Any]:
        rested = ctx.rest_model()
        return {"model": model_state(), "rested": rested}

    @app.get("/api/companion/details")
    def details() -> dict[str, str]:
        """What to send someone who is helping. None of the writer's words are in it."""
        settings = ctx.db.get_settings()
        status = ctx.llm.probe_status(timeout=3)
        lines = [f"Afterimage {__version__}", *ctx.keeper.details()[:1], f"Model: {settings['llm_model']} at {settings['llm_endpoint']}, reading {ctx.llm.reads}",
                 f"Answers now: {'yes' if status['server_reachable'] else 'no'}. Has: {', '.join(status['models']) or 'nothing'}", "", "Last questions (seconds to the first word, seconds in all):"]
        lines += [f"{a['at']} {a['ended']} {a['first']} {a['took']} read {a.get('read', '?')} said {a.get('said', '?')} {a.get('detail', '')}".rstrip() for a in ctx.llm.asked] or ["none yet"]
        return {"text": "\n".join([*lines, *ctx.keeper.details()[1:]])}

    @app.get("/api/companion/discover")
    def discover() -> dict[str, Any]:
        servers = discover_servers()
        running = {s["endpoint"] for s in servers}
        asleep = [{"id": a["id"], "name": a["name"]} for a in keeper.installed() if a["endpoint"] not in running]
        return {"servers": servers, "asleep": asleep, "suits": keeper.suits_this_mac()}

    @app.post("/api/companion/start")
    def start(req: StartRequest) -> dict[str, Any]:
        """Start an installed model app that isn't running, so its models can be listed."""
        chosen = next((a for a in keeper.installed() if a["id"] == req.app), None)
        if chosen is None or not ctx.keeper.wake(chosen["endpoint"]):
            raise HTTPException(status_code=409, detail="That model app isn't on this Mac.")
        return {"waking": ctx.keeper.now}

    @app.post("/api/companion/fetch")
    def fetch(lighter: bool = False) -> StreamingResponse:
        """Download the companion that suits this Mac, or the lighter one. Ollama does the downloading and must be awake."""
        model = keeper.LIGHTER["model"] if lighter else keeper.suits_this_mac()["model"]
        return StreamingResponse((json.dumps(step) + "\n" for step in keeper.fetch(model)), media_type="application/x-ndjson")

    @app.post("/api/listener/fetch")
    def fetch_listener() -> StreamingResponse:
        """Download the small model that listens (see listener.py). It is checked byte for byte."""
        return StreamingResponse((json.dumps(step) + "\n" for step in ctx.listener.fetch()), media_type="application/x-ndjson")

    @app.post("/api/lookup")
    def lookup(req: LookUpRequest) -> dict[str, Any]:
        """Send these words, and only these, to Wikipedia. The page calls this when the writer clicks."""
        if journal.settings()["lookups"] != "ask":
            raise HTTPException(status_code=403, detail="Looking things up is turned off in Settings.")
        try:
            return look_up(req.words)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ConnectionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/companion/connect")
    def connect(req: ConnectRequest) -> dict[str, Any]:
        values: dict[str, Any] = {"llm_enabled": req.enabled}
        if req.endpoint is not None:
            values["llm_endpoint"] = req.endpoint
        if req.model is not None:
            values["llm_model"] = req.model
        try:
            ctx.connect_model(**values)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Use an address on this Mac, such as http://127.0.0.1:1234/v1."
            ) from exc
        if req.enabled:
            ctx.wake_model()
        else:
            ctx.keeper.rest()
        return {"model": model_state()}

    # The native Mac window has no browser downloads, so files are written directly.
    @app.post("/api/save")
    def save(req: SaveRequest) -> dict[str, str]:
        folder = downloads_dir(ctx.data_dir)
        name = ctx.db.project_name
        if req.kind == "pages":
            stem, suffix, text = f"Morning pages {datetime.now():%Y-%m-%d}", ".md", journal.export_markdown()
        elif req.kind == "world":
            stem, suffix, text = f"{name} world", ".md", World(ctx.db).export_markdown()
        elif req.kind == "book-json":
            stem, suffix, text = f"{name} full copy", ".json", json.dumps(export_lossless_json(ctx.db), ensure_ascii=False, indent=2)
        else:
            order = req.kind.removeprefix("book-")
            stem, suffix, text = f"{name} {order} order", ".md", export_readable_markdown(ctx.db, order=order)
        return _save_file(folder, stem, suffix, text.encode("utf-8"))

    @app.post("/api/save/picture/{day}")
    async def save_picture(day: str, request: Request) -> dict[str, str]:
        checked(day)
        data = b""
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_PICTURE_BYTES:
                raise HTTPException(status_code=413, detail="That picture is too large.")
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(status_code=400, detail="Expected a PNG picture.")
        return _save_file(downloads_dir(ctx.data_dir), f"Morning {day}", ".png", data)
