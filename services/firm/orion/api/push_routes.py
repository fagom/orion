"""Turn trade alerts on/off for this device, list devices, send a test."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from orion.notify.push import Pusher
from orion.settings import get_settings


class SubKeys(BaseModel):
    p256dh: str
    auth: str


class Subscription(BaseModel):
    endpoint: str
    keys: SubKeys
    label: str | None = None


class Unsubscribe(BaseModel):
    endpoint: str


def _pusher(request: Request) -> Pusher:
    p = getattr(request.app.state, "pusher", None)
    if p is None:
        p = request.app.state.pusher = Pusher(request.app.state.engine, get_settings().push_subject)
    return p


def push_router() -> APIRouter:
    r = APIRouter(prefix="/push")

    @r.get("/key")
    def key(request: Request):
        return {"public_key": _pusher(request).public_key()}

    @r.post("/subscribe")
    def subscribe(body: Subscription, request: Request):
        if not body.endpoint.startswith("https://"):
            raise HTTPException(422, "Push endpoint must be https")
        _pusher(request).subscribe(body.model_dump(), (body.label or "")[:80] or None)
        return {"ok": True}

    @r.post("/unsubscribe")
    def unsubscribe(body: Unsubscribe, request: Request):
        return {"removed": _pusher(request).unsubscribe(endpoint=body.endpoint)}

    @r.get("/devices")
    def devices(request: Request):
        return [{**d, "endpoint": d["endpoint"]} for d in _pusher(request).devices()]

    @r.delete("/devices/{sub_id}")
    def remove(sub_id: str, request: Request):
        if not _pusher(request).unsubscribe(sub_id=sub_id):
            raise HTTPException(404, "No such device")
        return {"ok": True}

    @r.post("/test")
    def test(request: Request):
        p = _pusher(request)
        if not p.devices():
            raise HTTPException(409, "No device has alerts turned on yet")
        p.send("Orion test alert", "Trade alerts are working on this device.", "/alerts", "test", wait=True)
        return {"ok": True}

    return r
