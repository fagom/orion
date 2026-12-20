"""Trade alerts: formatting/filters, engine events, and the push API."""

import pytest
from fastapi.testclient import TestClient

from orion.api.app import create_app
from orion.config.schema import AlertsConfig
from orion.notify.alerts import TradeAlerts, halt_alert, trade_alert

ENTRY = {"event": "entry", "desk_key": "index-options", "desk": "Index Options", "symbol": "NIFTY08DEC25600PE",
         "side": "BUY", "qty": 1, "instrument": "options", "price": 193.3, "stop": 180.0, "target": 220.0,
         "setup": "ema_pullback", "decision_id": "d1"}
EXIT = {"event": "exit", "desk_key": "mcx-options", "desk": "MCX Futures", "symbol": "CRUDEOIL19DEC25FUT",
        "side": "SELL", "qty": 2, "instrument": "futures", "price": 5100.0, "entry": 5150.0, "reason": "target",
        "net_pnl": 9870.5, "decision_id": "d2"}


def test_trade_alert_text_and_filters():
    cfg = AlertsConfig()
    n = trade_alert(cfg, ENTRY)
    assert n["title"] == "Index Options · BUY NIFTY08DEC25600PE"
    assert "1 lot @ ₹193.30" in n["body"] and "ema pullback" in n["body"] and n["url"] == "/decisions/d1"
    x = trade_alert(cfg, EXIT)
    assert x["title"] == "MCX Futures · CRUDEOIL19DEC25FUT +₹9,870.50" and x["body"].startswith("Target hit · SELL 2 lots")
    assert trade_alert(cfg, {**ENTRY, "desk_key": "largecap-intraday"}) is None  # desk not selected by default
    assert trade_alert(cfg.model_copy(update={"enabled": False}), ENTRY) is None
    assert trade_alert(cfg.model_copy(update={"on_entry": False}), ENTRY) is None
    assert trade_alert(cfg.model_copy(update={"on_exit": False}), EXIT) is None
    assert halt_alert(cfg, "Paper loss limit", 2)["body"] == "Paper loss limit · closed 2 paper positions"
    assert halt_alert(cfg.model_copy(update={"on_halt": False}), "x", 0) is None


class FakePusher:
    def __init__(self):
        self.sent = []

    def send(self, *a, **k):
        self.sent.append(a)


class Store:
    def __init__(self, data):
        self.data = data

    def get(self, kind):
        return type("Doc", (), {"data": self.data})()


def test_trade_alerts_reads_config_each_time():
    p = FakePusher()
    data = AlertsConfig().model_dump()
    alerts = TradeAlerts(Store(data), p)
    alerts.on_trade(ENTRY)
    data["enabled"] = False  # switched off in the UI
    alerts.on_trade(ENTRY)
    alerts.on_trade({"event": "bogus"})  # never raises
    assert len(p.sent) == 1


@pytest.mark.db
def test_push_api(clean_engine):
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        k1 = c.get("/api/push/key").json()["public_key"]
        assert len(k1) > 80 and c.get("/api/push/key").json()["public_key"] == k1  # stable once generated
        assert c.post("/api/push/test").status_code == 409
        sub = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "p", "auth": "a"}, "label": "iPhone"}
        assert c.post("/api/push/subscribe", json=sub).status_code == 200
        assert c.post("/api/push/subscribe", json=sub).status_code == 200  # idempotent
        devs = c.get("/api/push/devices").json()
        assert len(devs) == 1 and devs[0]["label"] == "iPhone"
        assert c.post("/api/push/subscribe", json={**sub, "endpoint": "http://evil"}).status_code == 422
        assert c.delete(f"/api/push/devices/{devs[0]['id']}").status_code == 200
        assert c.get("/api/push/devices").json() == []
        assert c.get("/api/config/alerts/default").json()["data"]["desks"] == ["index-options", "mcx-options", "stock-options"]


def test_engine_emits_entry_and_exit_events():
    from orion.firm.intraday import IntradayEngine
    from orion.firm.ledger import MemoryLedger
    from orion.firm.market import ReplayMarket

    from .helpers import at, snapshot
    from .test_replay import DESK, LOOSE, session_bars

    snap = snapshot(desk=DESK, scoring=LOOSE)
    events = []
    engine = IntradayEngine(MemoryLedger(), ReplayMarket({("TEST", "5m"): session_bars()}, "5m"),
                            on_trade=events.append)
    t = at(9, 20)
    while t <= at(15, 30):
        engine.monitor(snap, t)
        if t < at(15, 15):
            engine.scan(snap, "test-desk", t)
        t = t.__class__.fromtimestamp(t.timestamp() + 300, t.tzinfo)
    assert [e["event"] for e in events] == ["entry", "exit"]
    assert events[0]["symbol"] == events[1]["symbol"] == "TEST" and "net_pnl" in events[1]
    boom = IntradayEngine(MemoryLedger(), ReplayMarket({}, "5m"), on_trade=lambda e: 1 / 0)
    boom._emit({"event": "entry"})  # a failing alert never breaks trading


@pytest.mark.db
def test_push_is_encrypted_and_signed_for_the_device(clean_engine):
    """Real web-push crypto end to end against a local fake push service."""
    import base64
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    import http_ece
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from orion.notify.push import Pusher

    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    device = ec.generate_private_key(ec.SECP256R1())
    auth = b"0123456789abcdef"
    got = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got["headers"] = dict(self.headers)
            got["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        p = Pusher(clean_engine, "https://example.com")
        pub = device.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        p.subscribe({"endpoint": f"http://127.0.0.1:{srv.server_port}/push/x", "keys": {"p256dh": b64(pub), "auth": b64(auth)}},
                    "test")
        p.send("Index Options · BUY NIFTY", "1 lot @ ₹193.30", "/decisions/d1", "trade-d1", wait=True)
    finally:
        srv.shutdown()

    msg = json.loads(http_ece.decrypt(got["body"], private_key=device, auth_secret=auth, version="aes128gcm"))
    assert msg == {"title": "Index Options · BUY NIFTY", "body": "1 lot @ ₹193.30", "url": "/decisions/d1", "tag": "trade-d1"}
    hdr = {k.lower(): v for k, v in got["headers"].items()}
    scheme, _, rest = hdr["authorization"].partition(" ")
    assert scheme == "vapid"  # RFC 8292, what Apple's push service expects
    token = dict(x.strip().split("=", 1) for x in rest.split(","))["t"]
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["sub"] == "https://example.com" and claims["aud"] == f"http://127.0.0.1:{srv.server_port}"
    assert p.devices()[0]["last_sent_at"] is not None


def test_too_small_trades_are_recorded_as_blocked():
    """A signal that sizes to zero is a visible blocked decision, not silently dropped."""
    from orion.firm.intraday import IntradayEngine
    from orion.firm.ledger import MemoryLedger
    from orion.firm.market import ReplayMarket

    from .helpers import at, snapshot
    from .test_replay import DESK, LOOSE, session_bars

    snap = snapshot(desk=DESK.model_copy(update={"capital_inr": 10.0}), scoring=LOOSE)
    ledger = MemoryLedger()
    engine = IntradayEngine(ledger, ReplayMarket({("TEST", "5m"): session_bars()}, "5m"))
    t = at(9, 20)
    while t < at(15, 15):
        engine.scan(snap, "test-desk", t)
        t = t.__class__.fromtimestamp(t.timestamp() + 300, t.tzinfo)
    d = next(iter(ledger.decisions.values()))
    assert d["status"] == "blocked" and d["final_qty"] == 0 and not ledger.positions
    assert d["gate"]["reasons"][0].startswith("Too small: 1 share")
