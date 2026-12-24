"""Trade alerts: turn engine events into push notifications, filtered by the `alerts` config."""

from __future__ import annotations

import logging

from orion.config.schema import AlertsConfig

log = logging.getLogger(__name__)

REASONS = {"stop": "Stopped out", "target": "Target hit", "trail": "Trailed out", "square_off": "Squared off",
           "kill_switch": "Closed by halt", "time": "Time stop", "manual": "Closed manually", "breakeven": "Breakeven"}


def _inr(v: float, signed: bool = False) -> str:
    s = f"₹{abs(v):,.2f}"
    return (("+" if v > 0 else "-" if v < 0 else "") if signed else ("-" if v < 0 else "")) + s


def _qty(e: dict) -> str:
    q = e.get("qty") or 0
    if e.get("instrument") in ("options", "futures"):
        return f"{q} lot" + ("" if q == 1 else "s")
    return f"{q} sh"


def trade_alert(cfg: AlertsConfig, e: dict) -> dict | None:
    """The notification for an engine trade event, or None when alerts for it are off."""
    if not cfg.enabled or e.get("desk_key") not in cfg.desks:
        return None
    url = f"/decisions/{e['decision_id']}" if e.get("decision_id") else "/positions"
    if e["event"] == "entry" and cfg.on_entry:
        setup = (e.get("setup") or "").replace("_", " ")
        return {"title": f"{e['desk']} · {e['side']} {e['symbol']}",
                "body": f"{_qty(e)} @ {_inr(e['price'])} · SL {_inr(e['stop'])} · T {_inr(e['target'])}"
                        + (f" · {setup}" if setup else ""),
                "url": url, "tag": f"trade-{e.get('decision_id')}"}
    if e["event"] == "exit" and cfg.on_exit:
        reason = REASONS.get(e.get("reason") or "", (e.get("reason") or "Closed").replace("_", " ").capitalize())
        return {"title": f"{e['desk']} · {e['symbol']} {_inr(e['net_pnl'], signed=True)}",
                "body": f"{reason} · {e['side']} {_qty(e)} · {_inr(e['entry'])} → {_inr(e['price'])}",
                "url": url, "tag": f"trade-{e.get('decision_id')}"}
    return None


CRYPTO_RULES = {"donchian55": "Donchian", "ema20_50": "EMA 20/50"}
CRYPTO_REASONS = {"stop": "Stop hit", "signal": "Trend over"}


def _usdt(v: float, signed: bool = False) -> str:
    return f"{v:+,.2f} USDT" if signed else f"{v:,.6g}"


def crypto_alert(cfg: AlertsConfig, e: dict) -> dict | None:
    """The notification for a crypto desk entry or exit (prices in USDT)."""
    if not cfg.enabled:
        return None
    rule = CRYPTO_RULES.get(e.get("strategy", ""), e.get("strategy", ""))
    coin = str(e["symbol"]).removesuffix("USDFUT")
    tag = f"crypto-{e.get('position_id')}"
    if e["event"] == "entry" and cfg.on_entry:
        return {"title": f"Crypto · {e['side']} {coin} ({rule})",
                "body": f"{e['qty']:g} @ {_usdt(e['price'])} · SL {_usdt(e['stop'])}", "url": "/crypto", "tag": tag}
    if e["event"] == "exit" and cfg.on_exit:
        r = f" ({e['r']:+.2f}R)" if e.get("r") is not None else ""
        return {"title": f"Crypto · {coin} {_usdt(e['net_pnl'], signed=True)}{r}",
                "body": f"{CRYPTO_REASONS.get(e.get('reason') or '', 'Closed')} · {rule} {e['side']} · "
                        f"{_usdt(e['entry'])} → {_usdt(e['price'])}", "url": "/crypto", "tag": tag}
    return None


def halt_alert(cfg: AlertsConfig, reason: str, flattened: int) -> dict | None:
    if not cfg.enabled or not cfg.on_halt:
        return None
    return {"title": "Orion halted trading for today",
            "body": reason + (f" · closed {flattened} paper position" + ("" if flattened == 1 else "s") if flattened else ""),
            "url": "/floor", "tag": "halt"}


def recorder_alert(cfg: AlertsConfig, res, kind: str) -> dict | None:
    """A failed recorder run: what went wrong and which contracts will lose their history if it isn't fixed."""
    if not cfg.enabled or not cfg.on_data_problem or not res.failed:
        return None
    what = "End-of-day recording" if kind == "eod" else "Option-chain snapshot"
    body = res.errors[0] if res.errors else "No data recorded"
    if res.at_risk:
        body += " · Expiring soon, history lost unless recorded before then: " + ", ".join(res.at_risk[:8])
    return {"title": f"Orion: {what} failed", "body": body[:500], "url": "/routines", "tag": f"recorder-{kind}"}


class TradeAlerts:
    """Wire between the engine/guard and the pusher; reads the alerts config on every event."""

    def __init__(self, store, pusher):
        self.store = store
        self.pusher = pusher

    def _cfg(self) -> AlertsConfig:
        return AlertsConfig.model_validate(self.store.get("alerts").data)

    def _send(self, n: dict | None) -> None:
        if n is not None:
            self.pusher.send(n["title"], n["body"], n["url"], n["tag"])

    def on_trade(self, event: dict) -> None:
        try:
            self._send(trade_alert(self._cfg(), event))
        except Exception:
            log.exception("trade alert failed")

    def on_crypto(self, event: dict) -> None:
        try:
            self._send(crypto_alert(self._cfg(), event))
        except Exception:
            log.exception("crypto alert failed")

    def on_halt(self, reason: str, flattened: int) -> None:
        try:
            self._send(halt_alert(self._cfg(), reason, flattened))
        except Exception:
            log.exception("halt alert failed")

    def on_recorder(self, res, kind: str) -> None:
        try:
            self._send(recorder_alert(self._cfg(), res, kind))
        except Exception:
            log.exception("recorder alert failed")
