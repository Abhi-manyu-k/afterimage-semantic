"""FastAPI loopback-only backend for the Afterimage Writing Companion."""

from __future__ import annotations

import gc
import resource
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

from . import __version__, hardware, keeper
from .ambiguity import check_both_ways
from .config import DEFAULT_PROJECT_NAME, get_data_dir, sanitize_project_name, validate_loopback_url
from .daily_api import add_daily_routes
from .db import CompanionDB, list_projects
from .door import file_at, first_page, ours
from .embeddings import EmbeddingManager
from .epistemic import analyze_perspective, draft_reply_in_voice, list_reply_drafts
from .io_formats import export_lossless_json, export_readable_markdown, import_lossless_json
from .journal import Journal
from .kept import unless_seen
from .learning import (
    apply_preference_action,
    compare_raw_wordings,
    deactivate_piece_evidence,
    list_preferences,
    recompute_preferences,
    record_checkpoint_evidence,
)
from .keeper import ModelKeeper
from .listener import Listener
from .llm import READS, READS_SMALL, LocalLLMClient
from .models import (
    BlindCompareRequest,
    ChapterCreate,
    ChapterUpdate,
    CheckpointRequest,
    CompareWordingsRequest,
    ConnectionActionRequest,
    ImportJsonRequest,
    LearningSettingsUpdate,
    PerspectiveRequest,
    PieceCreate,
    PieceReorderRequest,
    PieceUpdate,
    PlaylistUpdateRequest,
    PreferenceActionRequest,
    ProjectCreate,
    ReorderRequest,
    ReplyAcceptRequest,
    ReplyDraftRequest,
    SurpriseRequest,
)
from .pages import name_of, read_when
from .recompute import RecomputeEngine
from .safety import copy_before_update
from .surprise import apply_connection_action, blind_compare, find_surprise, list_connections
from .world import World
from .letters_api import add_letter_routes
from .world_api import add_world_routes

# When a small computer gets its memory back: ten minutes after the companion was last used, or soon when macOS has none left.
IDLE_REST_SMALL = 600.0
PRESSURE_REST_SMALL = 30.0
CRITICAL = 4  # 2 is ordinary with a model loaded on 8 GB


def _rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports kilobytes.
    if sys.platform == "darwin":
        return round(usage / (1024 * 1024), 2)
    return round(usage / 1024, 2)


class AppContext:
    """Holds active project DB and pluggable local engines."""

    def __init__(self, data_dir: Path | str | None = None, project_name: str = DEFAULT_PROJECT_NAME, journal: Journal | None = None, db: CompanionDB | None = None):
        """The journal and the book may be open already: the first page is shown from them before anything here exists."""
        self.data_dir = get_data_dir(data_dir)
        if journal is None:
            copy_before_update(self.data_dir, __version__)
        self.keeper = ModelKeeper(self.data_dir)
        # On a small computer the model is given less to hold in mind, and gives its memory back sooner.
        self.small = keeper.small()
        self.keeper.small = self.small
        self.keeper.reads, self.keeper.keep = (READS_SMALL, "15m") if self.small else (READS, "2h")  # longer than the watch below, which also counts typing
        self._last_model_use = 0.0
        self._stop_watch = threading.Event()
        self._watch_lock = threading.Lock()
        self._watch_thread: threading.Thread | None = None
        self.journal = journal or Journal(self.data_dir, small_mem=self.small)
        self.db: CompanionDB | None = None
        self.settled = False
        self.listener = Listener(
            self.data_dir,
            small_mem=self.small,
            pause_when=lambda: self.keeper.busy() or self.llm._now is not None,
        )
        self.select_project(project_name, db)

    def select_project(self, project_name: str, db: CompanionDB | None = None) -> None:
        safe = sanitize_project_name(project_name)
        before, self.db = self.db, db or CompanionDB(project_name=safe, data_dir=self.data_dir, small_mem=self.small)
        if before is not None:
            before.close()
        World(self.db)
        if self.settled:
            self.db.daily_backup()
        self.embeddings = EmbeddingManager(self.db, small_mem=self.small)
        self.recompute = RecomputeEngine(self.db, self.embeddings)
        self.share_model_settings()
        settings = self.db.get_settings()
        endpoint = settings.get("llm_endpoint") or "http://127.0.0.1:1234/v1"
        try:
            endpoint = validate_loopback_url(endpoint)
        except ValueError:
            endpoint = "http://127.0.0.1:1234/v1"
        self.llm = LocalLLMClient(endpoint=endpoint, model=settings.get("llm_model") or "")
        self.llm.reads, self.llm.keep = self.keeper.reads, self.keeper.keep
        self.llm.small = self.small
        self.llm.on_activity = self.keep_model
        self.look_after_model()

    def keep_model(self) -> None:
        """The companion is being used, so the ten minutes start again."""
        self._last_model_use = time.monotonic()
        self.keeper.touch()

    def _ensure_watchdog(self) -> None:
        if not self.small or self._stop_watch.is_set():
            return
        with self._watch_lock:
            if self._watch_thread is not None and self._watch_thread.is_alive():
                return
            self._watch_thread = threading.Thread(target=self._watch_idle, daemon=True, name="model idle watch")
            self._watch_thread.start()

    def _watch_idle(self) -> None:
        while not self._stop_watch.wait(15.0):
            state = self.keeper.now.get("state")
            if state not in ("starting", "loading", "ready"):
                break
            if state != "ready" or self.llm.busy():
                continue
            if not self.llm.hold:
                continue
            limit = PRESSURE_REST_SMALL if hardware.memory_pressure() >= CRITICAL else IDLE_REST_SMALL
            if (time.monotonic() - self._last_model_use) >= limit:
                if self.rest_model():
                    break

    def rest_model(self) -> bool:
        """Unload the local model, release the listener mmap, and trim caches/SQLite memory. Not while somebody waits for an
        answer, and not when the writer looks after the model: only what Afterimage woke can it put to rest."""
        if self.llm.busy() or not self.llm.hold:
            return False
        self.keeper.rest()
        self.listener.release_model()
        self.embeddings.clear_caches()
        if self.db is not None:
            self.db.shrink_memory()
        self.journal.shrink_memory()
        gc.collect()
        return True

    def settle_in(self, wait: float = 0.0) -> None:
        """What a day's opening asks for and nobody should have to wait for: the daily copies, and one quiet read through the
        book so that World is there at once. Starts by itself when Afterimage does, a moment after the page."""

        def work() -> None:
            hardware.set_background_qos()
            time.sleep(wait)
            for copy in (self.journal.daily_backup, self.db.daily_backup):
                try:
                    copy()
                except Exception as exc:  # a full disk must not keep somebody from their own writing
                    print(f"Afterimage couldn't make today's copy: {exc}", file=sys.stderr, flush=True)
            self.settled = True
            if self.small:
                return
            try:
                World(self.db).warm()
            except Exception as exc:  # it will be read when it is needed
                print(f"Afterimage couldn't read ahead: {exc}", file=sys.stderr, flush=True)

        threading.Thread(target=work, daemon=True, name="settling in").start()

    def close(self) -> None:
        self._stop_watch.set()
        self.keeper.close()
        self.listener.close()
        self.journal.close()
        if self.db is not None:
            self.db.close()

    def look_after_model(self) -> None:
        """Whether Afterimage wakes the model and puts it away, or leaves that to the writer."""
        with_app = bool(self.journal.settings()["llm_with_app"])
        self.llm.hold = with_app
        self.llm.name_of = self.keeper.name_of if with_app else None

        def _before() -> Iterator[dict[str, Any]]:
            self.listener.release_model()
            self.keep_model()
            self._ensure_watchdog()
            yield from self.keeper.until_ready(self.llm.endpoint, self.llm.preferred_model)

        self.llm.before = _before if with_app else None

    def share_model_settings(self) -> None:
        """The local model is connected once for the whole app; projects follow that choice."""
        if self.journal.has_setting("llm_enabled"):
            chosen, here = self.journal.settings(), self.db.get_settings()
            for key in ("llm_enabled", "llm_endpoint", "llm_model"):
                if here[key] != chosen[key]:
                    self.db.update_setting(key, chosen[key])

    def connect_model(self, **values: Any) -> None:
        """Change llm_enabled, llm_endpoint or llm_model everywhere. The endpoint must be loopback."""
        if "llm_endpoint" in values:
            values["llm_endpoint"] = validate_loopback_url(values["llm_endpoint"])
        current = self.db.get_settings()
        self.journal.update_settings(
            {key: values.get(key, current[key]) for key in ("llm_enabled", "llm_endpoint", "llm_model")}
        )
        self.share_model_settings()
        settings = self.journal.settings()
        self.llm.set_endpoint(settings["llm_endpoint"], settings["llm_model"])

    def wake_model(self) -> bool:
        """Start the connected model's app if it isn't running, and bring the model in. Only ever because the writer has
        opened the companion or asked it something: opening Afterimage to write starts nothing."""
        settings = self.journal.settings()
        if not (settings["llm_enabled"] and settings["llm_with_app"]):
            return False
        self.listener.release_model()
        self.keep_model()
        woke = self.keeper.wake(settings["llm_endpoint"], settings["llm_model"])
        if woke:
            self._ensure_watchdog()
        return woke

    def active_llm(self) -> LocalLLMClient | None:
        return self.llm if bool(self.db.get_settings().get("llm_enabled", False)) else None


def create_app(
    data_dir: Path | str | None = None, project_name: str = DEFAULT_PROJECT_NAME, journal: Journal | None = None, db: CompanionDB | None = None
) -> FastAPI:
    ctx = AppContext(data_dir, project_name, journal, db)
    app = FastAPI(title="Afterimage Companion", version=__version__, docs_url=None, redoc_url=None)
    app.state.ctx = ctx

    @app.api_route("/static/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def files(request: Request, path: str) -> Response:
        status, body, kind, keep = file_at(request.url.path)
        return Response(b"" if request.method == "HEAD" else body, status, {"Cache-Control": keep}, kind)

    active_llm = ctx.active_llm

    @app.middleware("http")
    async def only_this_app(request: Request, call_next: Any) -> Any:
        """Other websites open in a browser must not be able to read or change the writing here."""
        if not ours(dict(request.headers)):
            return JSONResponse({"detail": "This address only answers Afterimage itself."}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.get("/", include_in_schema=False)
    def serve_index() -> HTMLResponse:
        return HTMLResponse(first_page(ctx.journal, ctx.db))

    @app.post("/api/awake")
    def awake() -> dict[str, Any]:
        return {}

    add_daily_routes(app, ctx)
    add_world_routes(app, ctx)
    add_letter_routes(app, ctx)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        settings = ctx.db.get_settings()
        llm_enabled = bool(settings.get("llm_enabled", False))
        llm_status = ctx.llm.probe_status(timeout=0.8)
        llm_status["server_available"] = bool(llm_status["available"])
        llm_status["server_reason"] = llm_status["reason"]
        llm_status["llm_enabled"] = llm_enabled
        if not llm_enabled:
            llm_status["reason"] = "Local generation disabled in settings (offline search remains independent)."
        return {
            "status": "ok",
            "version": __version__,
            "active_project": ctx.db.project_name,
            "data_dir": str(ctx.data_dir),
            "projects": list_projects(ctx.data_dir),
            "embeddings": ctx.embeddings.status(),
            "llm": llm_status,
            "memory_rss_mb": _rss_mb(),
            "privacy": {
                "loopback_only": True,
                "external_telemetry": False,
                "hosted_inference": False,
            },
        }

    @app.get("/api/projects")
    def api_list_projects() -> dict[str, Any]:
        return {"active": ctx.db.project_name, "projects": list_projects(ctx.data_dir)}

    @app.post("/api/projects")
    def api_create_project(req: ProjectCreate) -> dict[str, Any]:
        try:
            safe = sanitize_project_name(req.name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ctx.select_project(safe)
        return {"active": ctx.db.project_name, "projects": list_projects(ctx.data_dir)}

    @app.post("/api/projects/{name}/select")
    def api_select_project(name: str) -> dict[str, Any]:
        try:
            ctx.select_project(name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"active": ctx.db.project_name, "projects": list_projects(ctx.data_dir)}

    @app.get("/api/manuscript")
    def api_manuscript(request: Request) -> Response:
        return unless_seen(request, ctx.db.kept, "manuscript", manuscript)

    def manuscript() -> dict[str, Any]:
        chapters = ctx.db.list_chapters(include_inactive=False)
        active_chapter_ids = {c["chapter_id"] for c in chapters}
        all_pieces = ctx.db.list_pieces(include_inactive=True)
        active_all = [p for p in all_pieces if p.get("is_active") and p["chapter_id"] in active_chapter_ids]
        active_manuscript = [p for p in active_all if p["epistemic_layer"] == "manuscript"]
        playlist_items = [
            (p["piece_id"], p["current_playlist_version"])
            for p in active_manuscript
            if p["form"] == "playlist"
        ]
        tracks_by_piece = ctx.db.get_playlist_tracks_batch(playlist_items) if playlist_items else {}
        for p in active_manuscript:
            p["tracks"] = tracks_by_piece.get(p["piece_id"], []) if p["form"] == "playlist" else []
        non_manuscript: dict[str, list[dict[str, Any]]] = {
            layer: [] for layer in ("author_intention", "real_world_research", "rejected_draft")
        }
        for p in active_all:
            layer = p["epistemic_layer"]
            if layer in non_manuscript:
                non_manuscript[layer].append(p)
        deleted = [p for p in all_pieces if not p.get("is_active")]
        for p in (*active_manuscript, *(p for ps in non_manuscript.values() for p in ps), *deleted):
            p["called"] = name_of(p)
        names: set[str] = set()
        for p in all_pieces:
            if p.get("is_active") and p["epistemic_layer"] == "manuscript":
                for key in ("displayed_sender", "addressee", "viewpoint"):
                    val = (p.get(key) or "").strip()
                    if val:
                        names.add(val)
        return {
            "project": ctx.db.project_name,
            "chapters": chapters,
            "pieces": active_manuscript,
            "chronology": ctx.db.build_chronology_view(pieces=active_manuscript),
            "non_manuscript": non_manuscript,
            "deleted": deleted,
            "correspondents": sorted(names),
            "pinned_connections": list_connections(ctx.db, status="pinned"),
            "settings": ctx.db.get_settings(),
        }

    @app.post("/api/chapters")
    def api_create_chapter(req: ChapterCreate) -> dict[str, Any]:
        return ctx.db.create_chapter(title=req.title, author_notes=req.author_notes, reader_order=req.reader_order)

    @app.patch("/api/chapters/{chapter_id}")
    def api_update_chapter(chapter_id: str, req: ChapterUpdate) -> dict[str, Any]:
        updated = ctx.db.update_chapter(chapter_id, req.model_dump(exclude_unset=True))
        if updated is None:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        return updated

    @app.delete("/api/chapters/{chapter_id}")
    def api_delete_chapter(chapter_id: str) -> dict[str, Any]:
        updated = ctx.db.update_chapter(chapter_id, {"is_active": False})
        if updated is None:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        ctx.recompute.touch_all()
        return {"deleted": True, "chapter": updated}

    @app.post("/api/chapters/reorder")
    def api_reorder_chapters(req: ReorderRequest) -> dict[str, Any]:
        chapters = ctx.db.reorder_chapters(req.ordered_ids)
        ctx.recompute.on_manuscript_reordered()
        return {"chapters": chapters}

    @app.post("/api/pieces")
    def api_create_piece(req: PieceCreate) -> dict[str, Any]:
        if ctx.db.get_chapter(req.chapter_id) is None:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        tracks = [t.model_dump() for t in req.tracks] if req.tracks else None
        piece_data = req.model_dump(exclude={"tracks"})
        piece = ctx.db.create_piece(piece_data, tracks=tracks)
        ctx.recompute.touch(piece["piece_id"])
        return piece

    @app.get("/api/pieces/{piece_id}")
    def api_get_piece(piece_id: str) -> dict[str, Any]:
        piece = ctx.db.get_piece(piece_id, include_tracks=True)
        if piece is None:
            raise HTTPException(status_code=404, detail="Piece not found.")
        piece["playlist_versions"] = ctx.db.get_playlist_versions(piece_id) if piece["form"] == "playlist" else []
        piece["facets"] = ctx.recompute.get_facets(piece_id) if piece.get("is_active") and piece.get("epistemic_layer") == "manuscript" else {}
        piece["reply_drafts"] = list_reply_drafts(ctx.db, piece_id)
        piece["written_read"] = read_when(piece["written_time_label"])
        return piece

    @app.patch("/api/pieces/{piece_id}")
    def api_update_piece(piece_id: str, req: PieceUpdate) -> dict[str, Any]:
        updates = req.model_dump(exclude_unset=True)
        updated = ctx.db.update_piece_autosave(piece_id, updates)
        if updated is None:
            raise HTTPException(status_code=404, detail="Piece not found.")
        ctx.recompute.touch(piece_id)
        return {**updated, "called": name_of(updated), "written_read": read_when(updated["written_time_label"])}

    @app.post("/api/pieces/{piece_id}/checkpoint")
    def api_checkpoint_piece(piece_id: str, req: CheckpointRequest) -> dict[str, Any]:
        try:
            piece, prev_rev, new_rev = ctx.db.create_checkpoint(piece_id, body=req.body, note=req.note)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        ctx.recompute.touch(piece_id)
        learning = record_checkpoint_evidence(ctx.db, piece_id, prev_rev, new_rev)
        return {
            "piece": piece,
            "revision": new_rev,
            "learning": learning,
        }

    @app.delete("/api/pieces/{piece_id}")
    def api_delete_piece(piece_id: str) -> dict[str, Any]:
        deleted = ctx.db.soft_delete_piece(piece_id)
        if deleted is None:
            raise HTTPException(status_code=404, detail="Piece not found.")
        ctx.recompute.clear_piece_derived(piece_id)
        deactivate_piece_evidence(ctx.db, piece_id)
        return {"deleted": True, "piece": deleted}

    @app.post("/api/pieces/{piece_id}/restore")
    def api_restore_piece(piece_id: str) -> dict[str, Any]:
        restored = ctx.db.restore_piece(piece_id)
        if restored is None:
            raise HTTPException(status_code=404, detail="Piece not found.")
        ctx.recompute.touch(piece_id)
        return {"restored": True, "piece": restored}

    @app.post("/api/pieces/reorder")
    def api_reorder_pieces(req: PieceReorderRequest) -> dict[str, Any]:
        ctx.db.reorder_pieces([item.model_dump() for item in req.items])
        ctx.recompute.on_manuscript_reordered()
        return {"ok": True}

    @app.get("/api/pieces/{piece_id}/revisions")
    def api_list_revisions(piece_id: str) -> dict[str, Any]:
        if ctx.db.get_piece(piece_id, include_tracks=False) is None:
            raise HTTPException(status_code=404, detail="Piece not found.")
        return {"piece_id": piece_id, "revisions": ctx.db.list_revisions(piece_id)}

    @app.post("/api/pieces/{piece_id}/revisions/{revision_id}/restore")
    def api_restore_revision(piece_id: str, revision_id: str) -> dict[str, Any]:
        try:
            piece = ctx.db.restore_revision(piece_id, revision_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        ctx.recompute.touch(piece_id)
        return {"piece": piece}

    @app.put("/api/pieces/{piece_id}/playlist")
    def api_update_playlist(piece_id: str, req: PlaylistUpdateRequest) -> dict[str, Any]:
        try:
            res = ctx.db.update_playlist(
                piece_id,
                [t.model_dump() for t in req.tracks],
                recipient_heard_version=req.recipient_heard_version,
                checkpoint_note=req.checkpoint_note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        ctx.recompute.touch(piece_id)
        return res

    @app.post("/api/pieces/{piece_id}/perspective")
    def api_perspective(piece_id: str, req: PerspectiveRequest) -> dict[str, Any]:
        try:
            return analyze_perspective(ctx.db, piece_id, req.perspective, respect_reader_order=req.respect_reader_order)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/pieces/{piece_id}/reply-draft")
    def api_reply_draft(piece_id: str, req: ReplyDraftRequest) -> dict[str, Any]:
        try:
            return draft_reply_in_voice(ctx.db, active_llm(), piece_id, req.perspective, guidance=req.guidance)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/reply-drafts/{draft_id}/accept")
    def api_accept_reply(draft_id: str, req: ReplyAcceptRequest) -> dict[str, Any]:
        with ctx.db.read() as conn:
            row = conn.execute("SELECT * FROM reply_drafts WHERE draft_id=?", (draft_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Reply draft not found.")
        draft = dict(row)
        target = ctx.db.get_piece(draft["target_piece_id"], include_tracks=False)
        chapter_id = req.chapter_id or (target["chapter_id"] if target else None)
        if not chapter_id:
            raise HTTPException(status_code=400, detail="Target chapter_id required.")
        new_piece = ctx.db.create_piece(
            {
                "chapter_id": chapter_id,
                "form": req.form or "letter",
                "title": req.title or f"Reply draft ({draft['perspective']})",
                "body": draft["draft_body"],
                "displayed_sender": draft["perspective"],
                "sender_certainty": "attributed_in_text",
                "addressee": (target.get("displayed_sender") if target else None),
                "viewpoint": draft["perspective"],
                "reply_to_piece_id": draft["target_piece_id"],
                "delivery_status": "unsent_draft",
            },
            checkpoint_type="accepted_edit",
            is_machine_origin=True,
        )
        with ctx.db.transaction() as conn:
            conn.execute("UPDATE reply_drafts SET status='accepted' WHERE draft_id=?", (draft_id,))
        ctx.recompute.touch(new_piece["piece_id"])
        return {"accepted": True, "piece": new_piece, "is_machine_origin": True}

    @app.post("/api/reply-drafts/{draft_id}/discard")
    def api_discard_reply(draft_id: str) -> dict[str, Any]:
        with ctx.db.transaction() as conn:
            cur = conn.execute("UPDATE reply_drafts SET status='discarded' WHERE draft_id=?", (draft_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Reply draft not found.")
        return {"discarded": True, "draft_id": draft_id}

    @app.post("/api/pieces/{piece_id}/both-ways")
    def api_both_ways(piece_id: str) -> dict[str, Any]:
        try:
            return check_both_ways(ctx.db, active_llm(), piece_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/pieces/{piece_id}/surprise")
    def api_surprise(piece_id: str, req: SurpriseRequest) -> dict[str, Any]:
        try:
            return find_surprise(
                ctx.db,
                ctx.embeddings,
                ctx.recompute,
                active_llm(),
                piece_id,
                method=req.method,
                exclude_target_ids=req.exclude_target_ids,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/pieces/{piece_id}/surprise/blind-compare")
    def api_blind_compare(piece_id: str, req: BlindCompareRequest) -> dict[str, Any]:
        try:
            res = blind_compare(ctx.db, ctx.embeddings, ctx.recompute, active_llm(), piece_id, seed=req.seed)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        # Keep hidden_method_key out of the default UI payload.
        return {
            "source_piece_id": res["source_piece_id"],
            "candidate_budget": res["candidate_budget"],
            "blind_options": res["blind_options"],
        }

    @app.post("/api/connections/{connection_id}/action")
    def api_connection_action(connection_id: str, req: ConnectionActionRequest) -> dict[str, Any]:
        try:
            return apply_connection_action(ctx.db, connection_id, req.action)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/learning/preferences")
    def api_get_preferences() -> dict[str, Any]:
        with ctx.db.read() as conn:
            ev_count = conn.execute("SELECT COUNT(*) FROM learning_evidence WHERE active=1 AND is_weak=0 AND is_machine_origin=0").fetchone()[0]
            weak_count = conn.execute("SELECT COUNT(*) FROM learning_evidence WHERE active=1 AND is_weak=1").fetchone()[0]
        return {
            "settings": ctx.db.get_settings(),
            "rules": list_preferences(ctx.db),
            "strong_evidence_count": int(ev_count),
            "filtered_weak_edits_count": int(weak_count),
        }

    @app.patch("/api/learning/settings")
    def api_update_settings(req: LearningSettingsUpdate) -> dict[str, Any]:
        if req.personalization_enabled is not None:
            ctx.db.update_setting("personalization_enabled", req.personalization_enabled)
        changes = req.model_dump(include={"llm_enabled", "llm_endpoint", "llm_model"}, exclude_none=True)
        if changes:
            try:
                ctx.connect_model(**changes)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        settings = ctx.db.get_settings()
        llm_status = ctx.llm.probe_status(timeout=0.8)
        llm_status["server_available"] = bool(llm_status["available"])
        llm_status["server_reason"] = llm_status["reason"]
        llm_status["llm_enabled"] = bool(settings.get("llm_enabled", False))
        if not llm_status["llm_enabled"]:
            llm_status["reason"] = "Local generation disabled in settings (offline search remains independent)."
        return {"settings": settings, "llm": llm_status}

    @app.post("/api/llm/test")
    def api_test_llm() -> dict[str, Any]:
        settings = ctx.db.get_settings()
        llm_status = ctx.llm.probe_status(timeout=2.0)
        llm_status["server_available"] = bool(llm_status["available"])
        llm_status["server_reason"] = llm_status["reason"]
        llm_status["llm_enabled"] = bool(settings.get("llm_enabled", False))
        return llm_status

    @app.post("/api/learning/compare-wordings")
    def api_compare_wordings(req: CompareWordingsRequest) -> dict[str, Any]:
        piece = ctx.db.get_piece(req.piece_id, include_tracks=False)
        if piece is None:
            raise HTTPException(status_code=404, detail="Piece not found.")
        return compare_raw_wordings(
            ctx.db,
            piece,
            req.wording_a,
            req.wording_b,
            force_disabled=req.force_disabled,
        )

    @app.post("/api/learning/preferences/{rule_id}/action")
    def api_preference_action(rule_id: str, req: PreferenceActionRequest) -> dict[str, Any]:
        try:
            return apply_preference_action(
                ctx.db,
                rule_id,
                req.action,
                note=req.note,
                scope_correspondent=req.scope_correspondent,
                scope_form=req.scope_form,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/export/markdown")
    def api_export_markdown(order: str = Query("reader", pattern="^(reader|chronology)$")) -> PlainTextResponse:
        md = export_readable_markdown(ctx.db, order=order)
        return PlainTextResponse(
            content=md,
            headers={"Content-Disposition": f'attachment; filename="{ctx.db.project_name}_{order}.md"'},
        )

    @app.get("/api/export/json")
    def api_export_json() -> dict[str, Any]:
        return export_lossless_json(ctx.db)

    @app.post("/api/import/json")
    def api_import_json(req: ImportJsonRequest) -> dict[str, Any]:
        if req.target_project:
            try:
                ctx.select_project(req.target_project)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            stats = import_lossless_json(ctx.db, req.payload, replace_existing=req.replace_existing)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ctx.share_model_settings()
        ctx.recompute.touch_all()
        recompute_preferences(ctx.db)
        return {**stats, "active_project": ctx.db.project_name}

    @app.post("/api/undo")
    def api_undo() -> dict[str, Any]:
        item = ctx.db.pop_undo()
        if item is None:
            return {"undone": False, "reason": "Nothing to undo."}
        atype = item["action_type"]
        payload = item["payload"]
        if atype == "piece_body":
            ctx.db.update_piece_autosave(payload["piece_id"], {"body": payload["body"]})
            ctx.recompute.touch(payload["piece_id"])
            return {"undone": True, "action_type": atype, "piece_id": payload["piece_id"]}
        if atype == "delete_piece":
            ctx.db.restore_piece(payload["piece_id"])
            ctx.recompute.touch(payload["piece_id"])
            return {"undone": True, "action_type": atype, "piece_id": payload["piece_id"]}
        return {"undone": False, "reason": f"Unsupported undo type: {atype}"}

    return app
