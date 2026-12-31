"""A typed, versioned view of every config the intraday engine reads.

Loaded once per scan (config freshness at the run boundary, as in Paperclip):
a scan that is already running finishes with the config it started with, and
every decision records the exact versions it used.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from orion.config.schema import (
    SETUP_KINDS,
    AgentConfig,
    ContractSpec,
    DeskConfig,
    LongTermConfig,
    MarketBriefConfig,
    FirmConfig,
    PaperBrokerConfig,
    ResearchConfig,
    RiskConfig,
    RoutinesConfig,
    ScoringConfig,
    get_kind,
)
from orion.config.store import ConfigStore


@dataclass(frozen=True)
class Session:
    """A desk's trading day, as HH:MM strings in IST."""

    open: str
    close: str
    last_entry: str
    square_off: str


@dataclass(frozen=True)
class Snapshot:
    firm: FirmConfig
    risk: RiskConfig
    paper: PaperBrokerConfig
    scoring: ScoringConfig
    routines: RoutinesConfig
    desks: dict[str, DeskConfig]
    agents: dict[str, AgentConfig]
    setups: dict[str, object]  # setup key -> its config model
    contracts: dict[str, ContractSpec] = field(default_factory=dict)  # by symbol root, e.g. "CRUDEOIL"
    longterm: "LongTermConfig | None" = None
    research: ResearchConfig = field(default_factory=ResearchConfig)
    market_brief: MarketBriefConfig = field(default_factory=MarketBriefConfig)
    versions: dict[str, int] = field(default_factory=dict)  # "kind/key" -> version

    def desk_capital(self, desk_key: str) -> float:
        return self.desks[desk_key].capital_inr or self.firm.intraday_capital_inr

    def session(self, desk_key: str) -> "Session":
        d = self.desks[desk_key]
        return Session(
            open=d.session_open or self.firm.market_open,
            close=d.session_close or self.firm.market_close,
            last_entry=d.last_entry_time or self.risk.last_entry_time,
            square_off=d.square_off_time or self.paper.square_off_time,
        )

    def versions_for(self, desk_key: str, agent_keys: list[str] = ()) -> dict[str, int]:
        """The versions that shaped one decision on one desk."""
        desk = self.desks[desk_key]
        keys = ["firm/default", "risk/default", "paper/default", "scoring/default", f"desk/{desk_key}"]
        keys += [f"{SETUP_KINDS[s]}/default" for s in desk.setups if s in SETUP_KINDS]
        keys += [f"agent/{a}" for a in agent_keys]
        if desk.instrument == "futures":
            keys += [f"contract/{w.lower()}" for w in desk.watchlist]
        return {k: self.versions[k] for k in keys if k in self.versions}


def load_snapshot(store: ConfigStore) -> Snapshot:
    versions: dict[str, int] = {}

    def one(kind: str):
        doc = store.get(kind, "default")
        versions[f"{kind}/default"] = doc.version
        return get_kind(kind).model.model_validate(doc.data)

    desks = {}
    for doc in store.list("desk"):
        versions[f"desk/{doc.key}"] = doc.version
        desks[doc.key] = DeskConfig.model_validate(doc.data)
    contracts = {}
    for doc in store.list("contract"):
        versions[f"contract/{doc.key}"] = doc.version
        spec = ContractSpec.model_validate(doc.data)
        contracts[spec.name.upper()] = spec
    agents = {}
    for doc in store.list("agent"):
        versions[f"agent/{doc.key}"] = doc.version
        agents[doc.key] = AgentConfig.model_validate(doc.data)

    return Snapshot(
        firm=one("firm"),
        risk=one("risk"),
        paper=one("paper"),
        scoring=one("scoring"),
        routines=one("routines"),
        desks=desks,
        agents=agents,
        setups={key: one(kind) for key, kind in SETUP_KINDS.items()},
        contracts=contracts,
        longterm=one("longterm"),
        research=one("research"),
        market_brief=one("market_brief"),
        versions=versions,
    )
