"""A scan's trace: every step one scan took, in order, so the UI can show what was fetched, what was checked and
why each instrument did or did not produce a trade.

Stored as jsonb on scan_runs.trace. A step is
  {"ms": 412, "kind": "setup", "symbol": "NIFTY", "outcome": "miss", "text": "no trend: ADX 14.2 < 18", "data": {...}}
kinds: context, fetch, regime, setup, filter, score, decision, error.
Agent runs, review steps and the gate are not copied here: they live on the decision (linked by decision_id) and the
scan endpoint merges them in.
"""

from __future__ import annotations

import time
from typing import Any

MAX_STEPS = 400  # a scan of a 50-name watchlist with two setups stays well under this


class ScanTrace:
    def __init__(self) -> None:
        self._t0 = time.perf_counter()
        self.steps: list[dict[str, Any]] = []
        self.dropped = 0

    def ms(self) -> int:
        return int((time.perf_counter() - self._t0) * 1000)

    def step(self, kind: str, outcome: str, text: str, *, symbol: str | None = None,
             data: dict[str, Any] | None = None, **extra: Any) -> None:
        if len(self.steps) >= MAX_STEPS:
            self.dropped += 1
            return
        st: dict[str, Any] = {"ms": self.ms(), "kind": kind, "outcome": outcome, "text": text}
        if symbol:
            st["symbol"] = symbol
        if data:
            st["data"] = data
        st.update({k: v for k, v in extra.items() if v is not None})
        self.steps.append(st)

    def dump(self) -> list[dict[str, Any]]:
        if self.dropped:
            return [*self.steps, {"ms": self.ms(), "kind": "error", "outcome": "info",
                                  "text": f"{self.dropped} more steps not recorded"}]
        return self.steps


def summarize(trace: list[dict[str, Any]] | None) -> list[str]:
    """One line per instrument: how far it got and why it stopped (the Live feed's expanded scan row)."""
    if not trace:
        return []
    order: list[str] = []
    parts: dict[str, list[str]] = {}
    for st in trace:
        sym = st.get("symbol")
        if not sym:
            if st["kind"] == "error" or (st["kind"] == "context" and st["outcome"] != "info"):
                order.append(f"· {st['text']}")
            continue
        if sym not in parts:
            parts[sym] = []
            order.append(sym)
        kind, out = st["kind"], st["outcome"]
        if kind == "fetch" and (out != "ok" or st.get("data", {}).get("main")):
            parts[sym].append(st["text"])
        elif kind == "setup":
            parts[sym].append(st["text"])
        elif kind in ("filter", "score", "decision", "error"):
            parts[sym].append(st["text"])
    return [o if o.startswith("·") else f"{o} · " + " · ".join(parts[o]) for o in order]
