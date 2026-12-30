"""Synthetic bars and config snapshots for tests (no DB, no network)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pandas as pd

from orion.config.defaults import (default_agents, default_contracts, equity_analyst_template,
                                   equity_desk_template)
from orion.config.schema import (
    SETUP_KINDS,
    DeskConfig,
    FirmConfig,
    PaperBrokerConfig,
    RiskConfig,
    RoutinesConfig,
    ScoringConfig,
    get_kind,
)
from orion.config.snapshot import Snapshot
from orion.data.candles import IST

SESSION = date(2026, 11, 26)  # a Thursday


def bars_from(rows: list[tuple[datetime, float, float, float, float, float]]) -> pd.DataFrame:
    idx = pd.DatetimeIndex([r[0] for r in rows], name="ts")
    return pd.DataFrame([r[1:] for r in rows], index=idx, columns=["open", "high", "low", "close", "volume"])


def flat_days(n_days: int, end: date, price: float = 100.0, wiggle: float = 0.3, step_min: int = 5,
              volume: float = 1000.0) -> list[tuple]:
    """n_days of quiet 5m bars before `end`, alternating up/down closes."""
    rows = []
    d = end
    days = []
    while len(days) < n_days:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            days.append(d)
    for day in reversed(days):
        t = datetime.combine(day, time(9, 15), IST)
        for i in range(75):
            # Deterministic noise so directional movement is non-zero (real ranges are never perfectly flat).
            up = wiggle * (0.6 + 0.4 * ((i * 7) % 5) / 4)
            dn = wiggle * (0.6 + 0.4 * ((i * 3) % 5) / 4)
            c = price + (wiggle / 3 if i % 2 else -wiggle / 3)
            rows.append((t, price, price + up, price - dn, c, volume))
            t += timedelta(minutes=step_min)
    return rows


def at(hh: int, mm: int, day: date = SESSION) -> datetime:
    return datetime.combine(day, time(hh, mm), IST)


def snapshot(*, desk: DeskConfig | None = None, scoring: dict | None = None, risk: dict | None = None,
             firm: dict | None = None, agents: dict | None = None, setups: dict | None = None,
             paper: dict | None = None) -> Snapshot:
    desks = {"test-desk": desk or equity_desk_template()}
    agent_cfgs = {**default_agents(), "largecap-analyst": equity_analyst_template()}
    for k, overrides in (agents or {}).items():
        agent_cfgs[k] = agent_cfgs[k].model_copy(update=overrides)
    setup_cfgs = {k: get_kind(kind).model() for k, kind in SETUP_KINDS.items()}
    for k, overrides in (setups or {}).items():
        setup_cfgs[k] = setup_cfgs[k].model_copy(update=overrides)
    versions = {"firm/default": 1, "risk/default": 1, "paper/default": 1, "scoring/default": 1,
                "desk/test-desk": 1, **{f"{kind}/default": 1 for kind in SETUP_KINDS.values()},
                **{f"agent/{k}": 1 for k in agent_cfgs}, **{f"contract/{k}": 1 for k in default_contracts()}}
    return Snapshot(
        firm=FirmConfig(**(firm or {})),
        risk=RiskConfig(**(risk or {})),
        paper=PaperBrokerConfig(**(paper or {})),
        scoring=ScoringConfig(**(scoring or {})),
        routines=RoutinesConfig(),
        desks=desks,
        agents=agent_cfgs,
        setups=setup_cfgs,
        contracts={c.name: c for c in default_contracts().values()},
        versions=versions,
    )
