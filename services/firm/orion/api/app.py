"""HTTP API for the dashboard."""

from __future__ import annotations

import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import Engine, text

from orion.api.auth import auth_from_settings, auth_router, require_session
from orion.api.charts import router as charts_router
from orion.api.firm_routes import router as firm_router
from orion.api.live import router as live_router
from orion.api.push_routes import push_router
from orion.api.widget import widget_router
from orion.config.schema import KINDS, get_kind
from orion.config.store import (
    Author,
    ConfigDoc,
    ConfigInvalid,
    ConfigNotFound,
    ConfigStore,
    VersionConflict,
    seed_defaults,
)
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient
from orion.db import get_engine
from orion.settings import get_settings

mimetypes.add_type("application/manifest+json", ".webmanifest")

WEB_DIST = Path(__file__).resolve().parents[4] / "apps" / "web" / "dist"
BOARD = Author("user", "board")


def create_app(engine: Engine | None = None, *, seed: bool = True, run_firm: bool | None = None,
               auth="settings") -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if seed:
            seed_defaults(app.state.store)
        app.state.runner = None
        if run_firm if run_firm is not None else get_settings().run_firm:
            import logging

            from orion.firm.runner import FirmRunner

            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
            logging.getLogger("httpx").setLevel(logging.WARNING)

            app.state.runner = FirmRunner(app.state.engine)
            app.state.pusher = app.state.runner.alerts.pusher
            app.state.runner.start_thread()
        yield
        if app.state.runner is not None:
            app.state.runner.stop()

    app = FastAPI(title="Orion", version="0.1.0", lifespan=lifespan)
    app.state.engine = engine or get_engine()
    app.state.store = ConfigStore(app.state.engine)
    app.state.auth = auth_from_settings(get_settings(), app.state.engine) if auth == "settings" else auth
    app.middleware("http")(require_session)

    @app.exception_handler(ConfigNotFound)
    async def _not_found(_: Request, exc: ConfigNotFound):
        return JSONResponse(status_code=404, content={"error": f"Not found: {exc}"})

    @app.exception_handler(VersionConflict)
    async def _conflict(_: Request, exc: VersionConflict):
        return JSONResponse(
            status_code=409,
            content={"error": str(exc), "current_version": exc.actual,
                     "hint": "Someone else saved first. Reload, re-apply your change, and save again."},
        )

    @app.exception_handler(ConfigInvalid)
    async def _invalid(_: Request, exc: ConfigInvalid):
        return JSONResponse(status_code=422, content={"error": "Validation failed", "fields": exc.errors})

    @app.exception_handler(KeyError)
    async def _unknown_kind(_: Request, exc: KeyError):
        return JSONResponse(status_code=404, content={"error": str(exc.args[0]) if exc.args else "Unknown"})

    app.include_router(auth_router(), prefix="/api")
    app.include_router(_routes(), prefix="/api")
    app.include_router(firm_router(), prefix="/api")
    app.include_router(widget_router(), prefix="/api")
    app.include_router(push_router(), prefix="/api")
    app.include_router(live_router(), prefix="/api")
    app.include_router(charts_router(), prefix="/api")

    if WEB_DIST.exists():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            candidate = WEB_DIST / path
            if path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(WEB_DIST / "index.html")

    return app


# ------------------------------------------------------------------ routes ---


class CreateBody(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$", max_length=60)
    data: dict[str, Any]
    note: str | None = None


class SaveBody(BaseModel):
    data: dict[str, Any]
    base_version: int
    note: str | None = None


class RestoreBody(BaseModel):
    version: int
    base_version: int


class ArchiveBody(BaseModel):
    archived: bool


def _doc(d: ConfigDoc) -> dict[str, Any]:
    return {"kind": d.kind, "key": d.key, "version": d.version, "data": d.data,
            "updated_at": d.updated_at.isoformat(), "archived": d.archived}


def _routes():
    from fastapi import APIRouter

    r = APIRouter()

    def store(request: Request) -> ConfigStore:
        return request.app.state.store

    @r.get("/health")
    def health(request: Request):
        with request.app.state.engine.connect() as conn:
            conn.execute(text("select 1"))
        return {"ok": True}

    @r.get("/config/kinds")
    def kinds():
        return [
            {"kind": k.kind, "title": k.title, "description": k.description, "singleton": k.singleton,
             "group": k.group, "schema": k.model.model_json_schema()}
            for k in KINDS.values()
        ]

    @r.get("/config/{kind}")
    def list_kind(kind: str, include_archived: bool = False, s: ConfigStore = Depends(store)):
        return [_doc(d) for d in s.list(kind, include_archived=include_archived)]

    @r.post("/config/{kind}", status_code=201)
    def create(kind: str, body: CreateBody, s: ConfigStore = Depends(store)):
        if get_kind(kind).singleton:
            raise HTTPException(400, f"'{kind}' is a singleton; edit it with PUT /config/{kind}/default")
        return _doc(s.create(kind, body.key, body.data, BOARD, body.note))

    @r.get("/config/{kind}/{key}")
    def get(kind: str, key: str, s: ConfigStore = Depends(store)):
        return _doc(s.get(kind, key))

    @r.put("/config/{kind}/{key}")
    def save(kind: str, key: str, body: SaveBody, s: ConfigStore = Depends(store)):
        return _doc(s.save(kind, key, body.data, base_version=body.base_version, author=BOARD, note=body.note))

    @r.get("/config/{kind}/{key}/versions")
    def versions(kind: str, key: str, s: ConfigStore = Depends(store)):
        return [
            {"version": v.version, "data": v.data, "author_type": v.author_type, "author_id": v.author_id,
             "note": v.note, "created_at": v.created_at.isoformat()}
            for v in s.versions(kind, key)
        ]

    @r.post("/config/{kind}/{key}/restore")
    def restore(kind: str, key: str, body: RestoreBody, s: ConfigStore = Depends(store)):
        return _doc(s.restore(kind, key, body.version, base_version=body.base_version, author=BOARD))

    @r.post("/config/{kind}/{key}/archive")
    def archive(kind: str, key: str, body: ArchiveBody, s: ConfigStore = Depends(store)):
        if get_kind(kind).singleton:
            raise HTTPException(400, f"'{kind}' is a singleton and cannot be archived")
        return _doc(s.set_archived(kind, key, body.archived, BOARD))

    @r.get("/activity")
    def activity(
        request: Request,
        limit: int = Query(50, ge=1, le=500),
        kind: str | None = None,
        key: str | None = None,
    ):
        with request.app.state.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "select id, at, actor_type, actor_id, action, entity_kind, entity_key, details "
                    "from activity_log "
                    "where (cast(:kind as text) is null or entity_kind = :kind) "
                    "and (cast(:key as text) is null or entity_key = :key) "
                    "order by at desc, id desc limit :limit"
                ),
                {"limit": limit, "kind": kind, "key": key},
            ).mappings().all()
        return [{**row, "at": row["at"].isoformat()} for row in rows]

    @r.get("/market/search")
    def market_search(q: str = Query(min_length=1, max_length=40), exchange: str | None = None):
        try:
            with OpenAlgoReadClient() as client:
                results = client.search(q, exchange)
        except OpenAlgoError as exc:
            raise HTTPException(502, str(exc)) from None
        return [
            {"symbol": x.get("symbol"), "exchange": x.get("exchange"), "name": x.get("name")}
            for x in (results or [])[:25]
        ]

    return r
