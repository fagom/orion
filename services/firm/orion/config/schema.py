"""Every customizable thing in Orion, as a Pydantic model.

A *kind* is a type of config entity. Singleton kinds (firm, risk, paper, ...)
have exactly one entity keyed "default"; collection kinds (agent, desk) have
one entity per key. Each save creates a new immutable version (orion.config.store).

Add a field here and it appears in the UI automatically: the web app renders
every form from the exported JSON Schema.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from orion.config.fields import param


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


# ---------------------------------------------------------------- firm ------


class FirmConfig(ConfigModel):
    name: str = param("Orion Capital", label="Firm name", section="Identity", min_length=1, max_length=80)
    trading_enabled: bool = param(
        True,
        label="Trading enabled",
        help="Master kill switch. When off, the firm keeps analysing but opens no new paper positions.",
        section="Operations",
        widget="toggle",
        risk="enable",
    )
    intraday_capital_inr: float = param(
        1_000_000, label="Intraday book capital", section="Capital", unit="₹", ge=10_000, le=1_000_000_000,
        step=10_000, risk="increase",
    )
    longterm_capital_inr: float = param(
        1_000_000, label="Long-term book capital", section="Capital", unit="₹", ge=10_000, le=1_000_000_000,
        step=10_000, risk="increase",
    )
    market_open: str = param("09:15", label="Market open (IST)", section="Market hours", widget="time")
    market_close: str = param("15:30", label="Market close (IST)", section="Market hours", widget="time")
    llm_monthly_budget_usd: float = param(
        50, label="LLM monthly budget", help="Firm-wide hard stop on billed LLM spend. At the limit the firm "
        "falls back to deterministic-only mode.", section="Budget", unit="$", ge=0, le=10_000, step=5,
        risk="increase",
    )
    budget_exhausted_mode: Literal["deterministic_strict", "halt"] = param(
        "deterministic_strict",
        label="When LLM budget is exhausted",
        help="deterministic_strict: keep trading only candidates above the strict score threshold. "
        "halt: open no new positions.",
        section="Budget",
        widget="select",
    )


# ---------------------------------------------------------------- risk ------


class RiskConfig(ConfigModel):
    max_open_positions: int = param(
        5, label="Max open positions", section="Exposure", ge=1, le=50, widget="slider", risk="increase",
        tunable=True,
    )
    risk_per_trade_pct: float = param(
        0.5, label="Risk per trade", help="Capital lost if the stop is hit, as % of the book.", section="Exposure",
        unit="%", ge=0.05, le=2.0, step=0.05, widget="slider", risk="increase", tunable=True,
    )
    max_symbol_exposure_pct: float = param(
        20, label="Max notional per symbol", section="Exposure", unit="% of book", ge=1, le=100, step=1,
        widget="slider", risk="increase",
    )
    max_sector_exposure_pct: float = param(
        40, label="Max notional per sector", section="Exposure", unit="% of book", ge=5, le=100, step=5,
        widget="slider", risk="increase",
    )
    daily_loss_limit_pct: float = param(
        2.0, label="Daily loss limit", help="Kill switch for the day: no new entries once realised + open loss "
        "reaches this % of the intraday book.", section="Kill switches", unit="%", ge=0.25, le=10, step=0.25,
        widget="slider", risk="increase",
    )
    max_trades_per_day: int = param(
        12, label="Max trades per day", section="Kill switches", ge=1, le=100, risk="increase", tunable=True,
    )
    max_losses_per_desk_day: int = param(
        2, label="Max losing trades per desk per day", help="A desk takes no new entries for the rest of the "
        "session once this many of its trades have closed at a loss.", section="Kill switches", ge=1, le=50,
        risk="increase",
    )
    max_positions_per_group: int = param(
        2, label="Max open positions per group", help="Open positions allowed at once in one sector or contract "
        "group (energy, precious metals, index, ...). Correlated positions tend to stop out together, but on MCX "
        "(Oct 19 - Dec 1) a limit of 1 cut more winners than losers.",
        section="Exposure", ge=1, le=20, risk="increase",
    )
    no_trade_after_open_min: int = param(
        5, label="No entries after open for", section="Time windows", unit="min", ge=0, le=60, risk="decrease",
        tunable=True,
    )
    last_entry_time: str = param(
        "15:00", label="Last new entry", section="Time windows", widget="time", risk="increase",
    )
    min_minutes_between_trades: int = param(
        5, label="Cooldown between entries", section="Time windows", unit="min", ge=0, le=120, risk="decrease",
        tunable=True,
    )
    futures_max_notional_pct: float = param(
        150, label="Max futures notional per position", help="Price × multiplier × lots, as % of the desk's "
        "capital. Futures are leveraged, so this can exceed 100%.", section="Futures", unit="% of book", ge=10,
        le=1000, step=10, risk="increase",
    )
    futures_max_lots: int = param(5, label="Max lots per position", section="Futures", ge=1, le=500,
                                  risk="increase")
    options_max_premium_pct: float = param(
        10, label="Max premium per position", help="Premium paid (price × lot size × lots) as % of the desk's "
        "capital. For bought options this is also the most a position can lose.", section="Options", unit="% of book",
        ge=1, le=100, step=1, risk="increase",
    )
    options_max_lots: int = param(10, label="Max lots per position", section="Options", ge=1, le=500,
                                  risk="increase")
    options_max_group_premium_pct: float = param(
        25, label="Max premium per underlying", help="All open options on one index as % of the desk's capital.",
        section="Options", unit="% of book", ge=1, le=100, step=1, risk="increase",
    )
    futures_max_group_notional_pct: float = param(
        300, label="Max futures notional per group", help="All open futures in one group (energy, precious "
        "metals, ...) as % of the desk's capital.", section="Futures", unit="% of book", ge=10, le=2000, step=10,
        risk="increase",
    )


# ---------------------------------------------------------------- paper -----


class PaperBrokerConfig(ConfigModel):
    slippage_bps: float = param(
        3, label="Slippage", help="Added against you on every market fill.", section="Fills", unit="bps", ge=0,
        le=100, step=0.5,
    )
    fill_mode: Literal["next_quote_ltp", "bar_close"] = param(
        "next_quote_ltp", label="Fill price", section="Fills", widget="select",
    )
    square_off_time: str = param(
        "15:15", label="Intraday auto square-off", help="All MIS positions are closed at this time.",
        section="Intraday", widget="time",
    )
    brokerage_per_order_inr: float = param(
        20, label="Brokerage per executed order (cap)", section="Charges", unit="₹", ge=0, le=100,
    )
    brokerage_pct: float = param(
        0.03, label="Brokerage % (if below cap)", section="Charges", unit="%", ge=0, le=1, step=0.01,
    )
    apply_statutory_charges: bool = param(
        True, label="Apply STT, exchange, SEBI, GST and stamp duty", section="Charges", widget="toggle",
    )
    stt_sell_pct: float = param(0.025, label="STT (intraday, sell side)", section="Statutory rates", unit="%",
                                ge=0, le=1, step=0.001)
    exchange_txn_pct: float = param(0.00297, label="Exchange transaction charge", section="Statutory rates",
                                    unit="%", ge=0, le=1, step=0.00001)
    sebi_fee_pct: float = param(0.0001, label="SEBI turnover fee", section="Statutory rates", unit="%", ge=0, le=1,
                                step=0.00001)
    stamp_duty_buy_pct: float = param(0.003, label="Stamp duty (buy side)", section="Statutory rates", unit="%",
                                      ge=0, le=1, step=0.001)
    gst_pct: float = param(18, label="GST on brokerage + exchange + SEBI", section="Statutory rates", unit="%",
                           ge=0, le=30)
    ctt_sell_pct: float = param(0.01, label="CTT (commodity futures, sell side)", section="Commodity rates",
                                unit="%", ge=0, le=1, step=0.001)
    mcx_txn_pct: float = param(0.0021, label="MCX transaction charge (futures)", section="Commodity rates",
                               unit="%", ge=0, le=1, step=0.0001)
    stamp_duty_futures_buy_pct: float = param(0.002, label="Stamp duty (futures, buy side)",
                                              section="Commodity rates", unit="%", ge=0, le=1, step=0.001)
    ctt_options_sell_pct: float = param(0.05, label="CTT (commodity options, sell premium)",
                                        section="Commodity rates", unit="%", ge=0, le=1, step=0.001)
    mcx_options_txn_pct: float = param(0.0418, label="MCX transaction charge (options premium)",
                                       section="Commodity rates", unit="%", ge=0, le=1, step=0.0001)
    delivery_brokerage_per_order_inr: float = param(
        0, label="Delivery (CNC) brokerage per order", section="Delivery rates", unit="₹", ge=0, le=100,
    )
    stt_delivery_pct: float = param(0.1, label="STT (delivery, buy and sell)", section="Delivery rates", unit="%",
                                    ge=0, le=1, step=0.01)
    stamp_duty_delivery_buy_pct: float = param(0.015, label="Stamp duty (delivery, buy)", section="Delivery rates",
                                               unit="%", ge=0, le=1, step=0.001)
    dp_charge_per_sell_inr: float = param(15.93, label="DP charge per sell (per stock)", section="Delivery rates",
                                          unit="₹", ge=0, le=100, step=0.01)
    options_brokerage_per_order_inr: float = param(
        20, label="Options brokerage per executed order", help="Flat, as discount brokers charge for options.",
        section="Options rates", unit="₹", ge=0, le=100,
    )
    stt_options_sell_pct: float = param(0.1, label="STT (options, sell premium)", section="Options rates",
                                        unit="%", ge=0, le=1, step=0.01)
    options_txn_pct: float = param(0.03503, label="NSE options transaction charge (premium)",
                                   section="Options rates", unit="%", ge=0, le=1, step=0.0001)
    stamp_duty_options_buy_pct: float = param(0.003, label="Stamp duty (options, buy premium)",
                                              section="Options rates", unit="%", ge=0, le=1, step=0.001)
    options_half_spread_pct: float = param(
        0.5, label="Options half-spread", help="Paid on each side when the fill is not at a quoted bid/ask "
        "(replays, and exits at the last price).", section="Options rates", unit="% of premium", ge=0, le=10,
        step=0.1,
    )


# ---------------------------------------------------------------- scoring ---


class ScoringConfig(ConfigModel):
    score_threshold: float = param(
        65, label="Candidate score threshold", help="Minimum 0-100 score for a candidate to reach the desk.",
        section="Thresholds", ge=40, le=95, step=1, widget="slider", risk="decrease", tunable=True,
    )
    strict_threshold: float = param(
        80, label="Strict threshold (no-LLM mode)", section="Thresholds", ge=50, le=99, step=1, widget="slider",
        risk="decrease", tunable=True,
    )
    cio_grey_zone: float = param(
        5, label="CIO review band", help="Candidates within this many points of the threshold are escalated "
        "to the CIO.", section="Escalation", ge=0, le=20, step=1,
    )
    cio_drawdown_trigger_pct: float = param(
        1.0, label="Escalate everything after day loss of", help="Once the day's loss reaches this % of the "
        "intraday book, every approved candidate also goes to the CIO.", section="Escalation", unit="%", ge=0,
        le=10, step=0.25,
    )
    use_agents: bool = param(
        True, label="Agent review", help="When off, candidates above the strict threshold trade on the "
        "deterministic score alone.", section="Agents", widget="toggle",
    )
    on_agent_error: Literal["reject", "deterministic_strict"] = param(
        "reject", label="If an agent call fails", help="reject: skip the trade. deterministic_strict: trade only if "
        "the score clears the strict threshold.", section="Agents", widget="select", risk="enable",
    )
    weight_setup: float = param(0.5, label="Weight: setup quality", section="Weights", ge=0, le=1, step=0.05,
                                tunable=True)
    weight_regime: float = param(0.3, label="Weight: regime fit", section="Weights", ge=0, le=1, step=0.05,
                                 tunable=True)
    weight_htf: float = param(0.2, label="Weight: higher-timeframe alignment", section="Weights", ge=0, le=1,
                              step=0.05, tunable=True)

    @model_validator(mode="after")
    def _weights_sum_to_one(self) -> ScoringConfig:
        total = self.weight_setup + self.weight_regime + self.weight_htf
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"Scoring weights must sum to 1.0 (currently {total:.2f})")
        if self.strict_threshold < self.score_threshold:
            raise ValueError("Strict threshold must be at least the normal score threshold")
        return self


# ---------------------------------------------------------------- agents ----

AgentRole = Literal[
    "cio",
    "desk_analyst",
    "risk_officer",
    "journal",
    "strategy_researcher",
    "portfolio_manager",
    "equity_research",
    "options_strategist",
]
Provider = Literal["anthropic", "openai"]
Effort = Literal["low", "medium", "high"]
WakeSource = Literal["candidate", "escalation", "position_event", "eod", "weekly_research", "manual"]


class AgentConfig(ConfigModel):
    name: str = param(..., label="Name", section="Identity", min_length=1, max_length=60)
    title: str = param("", label="Title", section="Identity", max_length=80)
    role: AgentRole = param(..., label="Role", section="Identity", widget="select")
    reports_to: str | None = param(
        None, label="Reports to", help="Agent key of this agent's manager. Empty for the top of the org.",
        section="Identity", widget="agent-ref",
    )
    capabilities: str = param(
        "", label="Capabilities", help="Short description other agents read when deciding who to escalate to.",
        section="Identity", widget="textarea", max_length=500,
    )
    enabled: bool = param(True, label="Enabled", section="Identity", widget="toggle")

    provider: Provider = param("anthropic", label="Provider", section="Model", widget="select")
    model: str = param("claude-haiku-5-5", label="Model", section="Model", min_length=1)
    effort: Effort = param("low", label="Thinking effort", section="Model", widget="select")
    max_output_tokens: int = param(2000, label="Max output tokens", section="Model", ge=256, le=64_000, step=256)

    instructions: str = param(
        "", label="Instructions", help="System prompt for this agent. Versioned like every other setting.",
        section="Instructions", widget="prompt-editor", max_length=40_000,
    )

    can_approve: bool = param(True, label="May approve", section="Authority", widget="toggle", risk="enable")
    can_reject: bool = param(True, label="May reject", section="Authority", widget="toggle")
    can_reduce: bool = param(True, label="May reduce size", section="Authority", widget="toggle")
    max_reduce_pct: float = param(
        75, label="Largest size reduction", section="Authority", unit="%", ge=0, le=100, step=5,
    )

    wake_sources: list[WakeSource] = param(
        default_factory=lambda: ["candidate"], label="Wakes on", section="Run policy", widget="multiselect",
    )
    max_concurrent_runs: int = param(2, label="Max concurrent runs", section="Run policy", ge=1, le=16)
    llm_budget_monthly_usd: float = param(
        10, label="Monthly LLM budget", section="Budget", unit="$", ge=0, le=5_000, step=1, risk="increase",
    )


# ---------------------------------------------------------------- desks -----

#: Intervals OpenAlgo serves for the connected broker (Dhan: GET /api/v1/intervals).
Timeframe = Literal["1m", "5m", "15m", "1h", "D"]


class DeskConfig(ConfigModel):
    name: str = param(..., label="Desk name", section="Desk", min_length=1, max_length=60)
    book: Literal["intraday", "longterm"] = param("intraday", label="Book", section="Desk", widget="select")
    enabled: bool = param(True, label="Enabled", section="Desk", widget="toggle", risk="enable")
    analyst_agent: str | None = param(None, label="Analyst agent", section="Desk", widget="agent-ref")
    exchange: Literal["NSE", "BSE", "NFO", "MCX"] = param("NSE", label="Exchange", section="Universe",
                                                         widget="select")
    watchlist: list[str] = param(default_factory=list, label="Watchlist", section="Universe",
                                 widget="symbol-list")
    timeframe: Timeframe = param("5m", label="Signal timeframe", section="Signals", widget="select")
    htf_timeframe: Timeframe = param("1h", label="Higher timeframe", section="Signals", widget="select")
    setups: list[str] = param(
        default_factory=list, label="Enabled setups", help="Setup keys (see Strategies).", section="Signals",
        widget="multiselect",
    )
    instrument: Literal["equity", "futures", "options"] = param(
        "equity", label="Instrument", help="futures: the watchlist names underlyings (e.g. CRUDEOIL) and the "
        "desk trades their front-month contract, sized in lots. options: the watchlist names indices (e.g. NIFTY) or, "
        "on MCX, commodities (signals run on the front-month future); the desk buys calls (long signals) or puts "
        "(short signals).",
        section="Desk", widget="select",
    )
    capital_inr: float | None = param(
        None, label="Desk capital", help="This desk's book. Empty uses the firm's intraday capital. Risk limits "
        "(daily loss, positions, trades) apply per desk.", section="Desk", unit="₹", ge=10_000, le=1_000_000_000,
        risk="increase",
    )
    session_open: str | None = param(None, label="Session open", help="Empty uses the firm's market open.",
                                     section="Session", widget="time")
    session_close: str | None = param(None, label="Session close", help="Empty uses the firm's market close.",
                                      section="Session", widget="time")
    last_entry_time: str | None = param(None, label="Last new entry", help="Empty uses the risk setting.",
                                        section="Session", widget="time", risk="increase")
    square_off_time: str | None = param(None, label="Square-off time", help="Empty uses the paper broker setting.",
                                        section="Session", widget="time")
    stop_atr: float | None = param(
        None, label="Stop distance override", help="Overrides the setup's stop distance (EMA pullback: stop ATR; "
        "ORB: max stop ATR) on this desk only. Empty uses the setup's setting.", section="Signals", unit="ATR",
        ge=0.5, le=5, step=0.1, tunable=True,
    )
    target_r: float | None = param(
        None, label="Target override", help="Overrides the setup's reward-to-risk target on this desk only.",
        section="Signals", unit="R", ge=0.5, le=6, step=0.1, tunable=True,
    )
    breakeven_at_r: float | None = param(
        None, label="Move stop to entry at", help="Once the trade is this many R in profit. Empty: off.",
        section="Exits", unit="R", ge=0.3, le=5, step=0.1, tunable=True,
    )
    partial_at_r: float | None = param(
        None, label="Book part at", help="Close part of the position at this profit. Empty: off.", section="Exits",
        unit="R", ge=0.3, le=5, step=0.1, tunable=True,
    )
    partial_pct: float = param(50, label="Part to book", section="Exits", unit="%", ge=10, le=90, step=5)
    trail_start_r: float | None = param(
        None, label="Start trailing at", help="Once this many R in profit, the stop follows the best price. "
        "Empty: off.", section="Exits", unit="R", ge=0.3, le=5, step=0.1, tunable=True,
    )
    trail_r: float = param(1.0, label="Trail distance", help="Stop sits this many R behind the best price.",
                           section="Exits", unit="R", ge=0.2, le=5, step=0.1, tunable=True)
    time_stop_bars: int | None = param(
        None, label="Time stop", help="Exit if the trade has not reached the time-stop profit within this many "
        "signal bars. Empty: off. Useful for options (premium decays while waiting).", section="Exits",
        unit="bars", ge=1, le=100, tunable=True,
    )
    time_stop_min_r: float = param(0.5, label="Time-stop profit", section="Exits", unit="R", ge=0, le=3, step=0.1)
    market_index: str | None = param(
        None, label="Market index", help="Index used for market context (e.g. NIFTY). Empty: no context filters.",
        section="Market context",
    )
    index_filter: bool = param(
        False, label="Trade with the index", help="Trend setups only in the index's direction for the day (beyond "
        "its opening range); none while the index is still inside it.", section="Market context", widget="toggle",
    )
    relative_strength: bool = param(
        False, label="Relative strength", help="Trend setups buy only stocks beating the index today and short only "
        "those lagging it.", section="Market context", widget="toggle",
    )
    reversion_range_only: bool = param(
        False, label="Reversion on range days only", help="Mean-reversion setups only while the index is inside its "
        "opening range.", section="Market context", widget="toggle",
    )
    htf_gate: bool = param(
        False, label="Require higher-timeframe agreement", help="Trend setups only when the higher timeframe "
        "trends the same way (otherwise HTF only weighs into the score).", section="Own trend filters",
        widget="toggle",
    )
    day_trend_filter: bool = param(
        False, label="Trade with the day", help="Trend setups buy only above the previous session's close and "
        "short only below it.", section="Own trend filters", widget="toggle",
    )
    vol_band_filter: bool = param(
        False, label="Skip extreme volatility", help="No entries while ATR (as % of price) is in the bottom or top "
        "fifth of the history loaded for the scan.", section="Own trend filters", widget="toggle",
    )
    index_or_minutes: int = param(30, label="Index opening range", section="Market context", unit="min", ge=5,
                                  le=120)
    option_offset: Literal["ITM2", "ITM1", "ATM", "OTM1", "OTM2"] = param(
        "ATM", label="Strike", help="Which strike to buy relative to the index at signal time.", section="Options",
        widget="select",
    )
    option_min_days_to_expiry: int = param(
        1, label="Skip expiries closer than", help="1 skips expiry day (fast decay); 0 allows it.",
        section="Options", unit="days", ge=0, le=30, risk="decrease",
    )
    option_max_premium_loss_pct: float = param(
        40, label="Premium stop cap", help="The option's stop is the index stop converted with delta, but never "
        "lets the premium fall more than this.", section="Options", unit="%", ge=5, le=100, step=5,
        risk="increase",
    )
    option_lots: int = param(
        1, label="Lots per trade", help="Options desks buy this many lots per trade (the risk gate still caps the "
        "premium).", section="Options", unit="lots", ge=1, le=50, risk="increase",
    )
    one_lot_max_risk_pct: float = param(
        0, label="One-lot allowance", help="When the risk-per-trade rule rounds a futures or options trade to "
        "zero lots, still take one lot if its loss at the stop is at most this % of the desk's capital. 0 is off.",
        section="Limits", unit="%", ge=0, le=2.0, step=0.05, widget="slider", risk="increase",
    )
    option_strategist: bool = param(
        True, label="Options Strategist picks the strike", help="Reads the option chain's Greeks, IV, decay and "
        "liquidity and picks the strike and expiry, or skips the trade. Off: the fixed Strike setting above.",
        section="Options", widget="toggle",
    )
    option_include_minis: bool = param(
        True, label="Offer mini contracts", help="MCX: also consider CRUDEOILM / NATURALGASM options for "
        "CRUDEOIL / NATURALGAS signals (a tenth or a fifth of the exposure and premium).", section="Options",
        widget="toggle",
    )
    option_prefer_mini: bool = param(
        True, label="Prefer the mini when both qualify", section="Options", widget="toggle",
    )
    option_max_spread_pct: float = param(
        1.5, label="Max bid/ask spread", section="Options", unit="% of premium", ge=0.1, le=10, step=0.1,
        risk="increase",
    )
    option_max_theta_pct_day: float = param(
        6, label="Max time decay", help="Theta as % of the premium per day; faster-decaying strikes are skipped.",
        section="Options", unit="%/day", ge=0.5, le=50, step=0.5, risk="increase",
    )
    option_min_oi: int = param(50, label="Min open interest", section="Options", unit="contracts", ge=0, le=1_000_000)
    option_min_volume: int = param(100, label="Min volume today", section="Options", unit="contracts", ge=0,
                                   le=10_000_000)
    fo_ban_check: bool = param(
        True, label="Skip F&O-banned stocks", help="Stocks only: no entries in a stock in NSE's F&O ban period "
        "(NSE's daily list). If today's list cannot be fetched, the desk stands aside.", section="Stock checks",
        widget="toggle",
    )
    event_blackouts: list[str] = param(
        default_factory=list, label="Event blackouts", help="Stocks only: 'SYMBOL YYYY-MM-DD' per event (results, "
        "AGM). No entries the day before, of and after.", section="Stock checks",
    )
    max_open_gap_pct: float | None = param(
        3.0, label="Max opening gap", help="Stocks only: skip a stock that opened further than this from "
        "yesterday's close (usually results or news). Empty: off.", section="Stock checks", unit="%", ge=0.5,
        le=20, step=0.5, risk="increase",
    )
    max_iv_to_rv: float | None = param(
        1.6, label="Max IV vs realised volatility", help="Stock options only: skip when the ATM option's IV is more "
        "than this multiple of the stock's realised volatility (an event, often results, is priced in and IV "
        "collapses after it). Empty: off.", section="Stock checks", unit="x", ge=1, le=5, step=0.1,
        risk="increase",
    )
    roll_days_before_expiry: int = param(
        3, label="Roll futures this many days before expiry", help="Trade the next contract month once the "
        "front month is this close to expiry (MCX tender/delivery period).", section="Futures", unit="days",
        ge=0, le=15,
    )

    @model_validator(mode="after")
    def _blackouts_are_symbol_and_date(self) -> DeskConfig:
        from datetime import date as _date

        for e in self.event_blackouts:
            parts = e.split()
            try:
                ok = len(parts) == 2 and bool(_date.fromisoformat(parts[1]))
            except ValueError:
                ok = False
            if not ok:
                raise ValueError(f"Event blackout '{e}' must be 'SYMBOL YYYY-MM-DD', e.g. 'RELIANCE 2027-01-16'")
        return self


# ---------------------------------------------------------------- long-term --


class LongTermConfig(ConfigModel):
    """The long-term (CNC) paper book: weekly screen → research → portfolio manager → approvals → fills."""

    enabled: bool = param(True, label="Long-term desk", section="Desk", widget="toggle", risk="enable")
    universe: list[str] = param(default_factory=list, label="Universe", section="Universe", widget="symbol-list")
    benchmark: str = param("NIFTY", label="Benchmark index", help="Relative strength is measured against this "
                           "NSE index.", section="Universe")
    rebalance_day: Literal["Mon", "Tue", "Wed", "Thu", "Fri"] = param(
        "Fri", label="Rebalance day", section="Schedule", widget="select",
    )
    rebalance_time: str = param("18:30", label="Rebalance time (IST)", help="After the close; approved orders fill "
                                "at the next market open.", section="Schedule", widget="time")
    shortlist_size: int = param(8, label="Shortlist for research", section="Screen", ge=1, le=30)
    max_holdings: int = param(10, label="Max holdings", section="Limits", ge=1, le=50, risk="increase")
    max_position_pct: float = param(10, label="Max position size", section="Limits", unit="% of book", ge=1, le=50,
                                    risk="increase")
    max_sector_pct: float = param(30, label="Max sector weight", section="Limits", unit="% of book", ge=5, le=100,
                                  risk="increase")
    min_cash_pct: float = param(5, label="Keep in cash", section="Limits", unit="% of book", ge=0, le=90,
                                risk="decrease")
    exit_below_200dma: bool = param(
        True, label="Exit holdings that close below their 200-day average", section="Exits", widget="toggle",
        risk="decrease",
    )
    min_trade_inr: float = param(5_000, label="Skip trades smaller than", section="Orders", unit="₹", ge=0,
                                 le=10_000_000, step=1_000)
    auto_approve_below_inr: float = param(
        25_000, label="Auto-approve orders below", help="Larger orders wait for your approval in the Inbox.",
        section="Approvals", unit="₹", ge=0, le=10_000_000, step=5_000, risk="increase",
    )
    use_agents: bool = param(
        True, label="Research and portfolio-manager agents", help="When off, the book holds the top-ranked "
        "eligible stocks in equal weight.", section="Agents", widget="toggle",
    )


class TrendConfig(ConfigModel):
    """Index trend (paper): when an index's 10-day average crosses above its 50-day at the close, buy an
    in-the-money call 30-75 days out near the next session's close; sell when the trend ends or the close falls
    3 ATR below its best. Research: LOG #27 (2022-26, real option prices, not statistically proven)."""

    enabled: bool = param(True, label="Index trend desk", section="Desk", widget="toggle", risk="enable")
    symbols: list[str] = param(default_factory=lambda: ["NIFTY", "BANKNIFTY"], label="Indices", section="Desk",
                               widget="symbol-list")
    capital_inr: float = param(400_000, label="Desk capital", help="Notional paper capital: one ITM index lot "
                               "costs ₹60k-1.1L at 2026 lot sizes.", section="Capital", unit="₹", ge=10_000,
                               le=100_000_000, step=10_000, risk="increase")
    stake_pct: float = param(25, label="Premium per trade", help="Share of capital plus realised P&L; whole "
                             "lots only. One trade per index at a time.", section="Capital", unit="%", ge=1, le=100,
                             step=1, risk="increase")
    ema_fast: int = param(10, label="Fast average", section="Signal", unit="sessions", ge=2, le=100)
    ema_slow: int = param(50, label="Slow average", section="Signal", unit="sessions", ge=5, le=300)
    atr_sessions: int = param(14, label="Volatility window", help="Mean absolute daily % change.",
                              section="Signal", unit="sessions", ge=5, le=60)
    trail_atr: float = param(3.0, label="Trailing stop", help="Below the best close since the signal.",
                             section="Exits", unit="× volatility", ge=0.5, le=10, step=0.25)
    min_dte: int = param(30, label="Min days to expiry", section="Contract", unit="days", ge=7, le=120)
    max_dte: int = param(75, label="Max days to expiry", section="Contract", unit="days", ge=14, le=180)
    target_dte: int = param(60, label="Preferred days to expiry", section="Contract", unit="days", ge=7, le=180)
    roll_dte: int = param(15, label="Roll with fewer than", help="Sell and buy the next expiry when this few "
                          "days are left.", section="Contract", unit="days", ge=1, le=60)
    max_itm_pct: float = param(5, label="Deepest strike", help="The deepest call whose lot fits the stake, down "
                               "to this far below spot; ATM if nothing deeper fits.", section="Contract",
                               unit="% ITM", ge=0, le=15, step=0.5)
    max_spread_pct: float = param(5, label="Widest bid-ask", section="Contract", unit="% of premium", ge=0.5,
                                  le=20, step=0.5)
    scan_time: str = param("15:45", label="Read closes from (IST)", help="Retries every 15 minutes until the "
                           "day's close is out.", section="Schedule", widget="time")
    entry_time: str = param("15:15", label="Trade time (IST)", help="Next session: exits, rolls, then entries.",
                            section="Schedule", widget="time")
    half_spread_pct: float = param(0.3, label="Half-spread when no bid", section="Fills", unit="% of premium",
                                   ge=0, le=10, step=0.05)



# ---------------------------------------------------------------- crypto ----

CRYPTO_STRATEGIES = ("donchian55", "ema20_50")


class CryptoConfig(ConfigModel):
    """Crypto trend desk (paper): BTC / ETH / SOL perpetual futures on 4-hour bars, long and short, from the crypto
    OpenAlgo instance. Two rules run side by side, each with its own book: a 55-bar Donchian breakout (exit on a
    break of the opposite 27-bar channel) and an EMA 20/50 cross (exit on the opposite cross); both start with a
    2 ATR stop. Research (2026-12-24, orion.backtest.crypto_research): Orion's intraday setups lost on crypto;
    only 4h trend-following held up after fees, about +0.2R a trade, roughly 30% winners, lumpy."""

    enabled: bool = param(True, label="Crypto desk", section="Desk", widget="toggle", risk="enable")
    symbols: list[str] = param(default_factory=lambda: ["BTCUSDFUT", "ETHUSDFUT", "SOLUSDFUT"], label="Contracts",
                               help="Perpetual futures on the crypto OpenAlgo (exchange CRYPTO).", section="Desk",
                               widget="symbol-list")
    strategies: list[str] = param(default_factory=lambda: list(CRYPTO_STRATEGIES), label="Rules",
                                  help="donchian55 and/or ema20_50; each keeps its own paper book.", section="Desk")
    timeframe: str = param("4h", label="Bar", section="Signal", widget="select")
    donchian_bars: int = param(55, label="Donchian breakout", section="Signal", unit="bars", ge=10, le=200)
    ema_fast: int = param(20, label="Fast EMA", section="Signal", unit="bars", ge=2, le=100)
    ema_slow: int = param(50, label="Slow EMA", section="Signal", unit="bars", ge=5, le=300)
    stop_atr: float = param(2.0, label="Initial stop", section="Exits", unit="ATR", ge=0.5, le=6, step=0.25)
    capital_usdt: float = param(10_000, label="Capital per rule", help="Notional paper capital for each rule's "
                                "book.", section="Capital", unit="USDT", ge=100, le=10_000_000, step=100,
                                risk="increase")
    risk_per_trade_pct: float = param(0.25, label="Risk per trade", help="Loss at the initial stop, as % of the "
                                      "rule's capital plus its realised P&L. The research saw drawdowns of 17-28R.",
                                      section="Capital", unit="%", ge=0.05, le=2, step=0.05, risk="increase")
    max_leverage: float = param(3.0, label="Max notional", help="A position's notional is capped at this "
                                "multiple of the rule's capital.", section="Capital", unit="× capital", ge=0.5, le=10,
                                step=0.5, risk="increase")
    daily_loss_pct: float = param(2.0, label="Daily loss stop", help="No new entries for a rule once its losses "
                                  "since 00:00 UTC reach this % of its capital.", section="Capital", unit="%", ge=0.25,
                                  le=20, step=0.25, risk="increase")
    funding: bool = param(True, label="Charge funding", help="Perpetual funding every 8 hours at the exchange's "
                          "current rate: longs pay shorts when it is positive.", section="Fills", widget="toggle")
    funding_hours_utc: list[int] = param(default_factory=lambda: [0, 8, 16], label="Funding times (UTC hours)",
                                         section="Fills")
    usdt_inr: float = param(88.0, label="USDT to rupee rate", help="Converts crypto P&L to rupees on the shared "
                            "Decisions, Positions and Floor pages. Prices stay in USDT.", section="Capital", unit="₹",
                            ge=50, le=200, step=0.5)
    taker_fee_pct: float = param(0.05, label="Taker fee", section="Fills", unit="% per side", ge=0, le=1, step=0.01)
    half_spread_pct: float = param(0.02, label="Half-spread when no bid/ask", section="Fills", unit="%", ge=0,
                                   le=1, step=0.01)
    settle_seconds: int = param(20, label="Read a bar this long after it closes", section="Schedule", unit="s",
                                ge=0, le=600)
    use_agents: bool = param(True, label="Crypto Analyst reviews entries", section="Review", widget="toggle")
    alerts: bool = param(True, label="Push alerts on entries and exits", section="Review", widget="toggle")


# ---------------------------------------------------------------- swing -----


class SwingConfig(ConfigModel):
    """Post-results drift (paper): after a stock's results, buy the ATM monthly option in the direction of the
    results-day reaction at the next open, hold a few sessions. Signals come from NSE's daily F&O bhavcopy."""

    enabled: bool = param(True, label="Post-results desk", section="Desk", widget="toggle", risk="enable")
    capital_inr: float = param(100_000, label="Desk capital", section="Capital", unit="₹", ge=10_000,
                               le=100_000_000, step=10_000, risk="increase")
    max_positions: int = param(2, label="Max open positions", section="Capital", ge=1, le=20, risk="increase")
    stake_inr: float = param(45_000, label="Max premium per position", help="Whole lots only; a signal whose "
                             "one lot costs more is skipped.", section="Capital", unit="₹", ge=1_000,
                             le=10_000_000, step=1_000, risk="increase")
    min_abs_z: float = param(1.0, label="Minimum results-day reaction", help="The near future's move on the "
                             "results-digested day, in daily standard deviations.", section="Signal", unit="σ",
                             ge=0.5, le=5, step=0.25, risk="decrease")
    iv_crush_pct: float = param(15, label="IV fall that marks results day", section="Signal", unit="%", ge=5,
                                le=50, step=1)
    calls_only: bool = param(False, label="Calls only", help="Research: up-reactions carried the edge; puts "
                             "lost slightly (a split found after the holdout, so untested).", section="Signal",
                             widget="toggle")
    liquidity_top: int = param(100, label="Most liquid stocks only", help="Ranked by the median option volume "
                               "of the last 60 sessions.", section="Signal", ge=10, le=300, step=10)
    min_days_to_expiry: int = param(18, label="Min days to expiry", section="Contract", unit="days", ge=7, le=60)
    hold_sessions: int = param(5, label="Hold for", help="Sessions including the entry day; exit at the exit "
                               "time on the last one.", section="Exits", unit="sessions", ge=1, le=20)
    scan_time: str = param("19:00", label="Nightly scan from (IST)", help="NSE publishes the bhavcopy in the "
                           "evening; the scan retries every 15 minutes until it is out.", section="Schedule",
                           widget="time")
    entry_time: str = param("09:20", label="Entry time (IST)", section="Schedule", widget="time")
    exit_time: str = param("15:20", label="Exit time (IST)", section="Schedule", widget="time")
    half_spread_pct: float = param(0.75, label="Half-spread when no bid/ask", section="Fills", unit="% of premium",
                                   ge=0, le=10, step=0.05)


# ---------------------------------------------------------------- tuning ----


class TuningConfig(ConfigModel):
    autonomy: Literal["off", "propose_only", "bounded_auto"] = param(
        "bounded_auto", label="Self-tuning autonomy", section="Autonomy", widget="select",
        help="bounded_auto applies validated changes that stay in bounds and do not raise risk; everything "
        "else waits for approval.",
    )
    lookback_sessions: int = param(60, label="Validation lookback", section="Validation", unit="sessions", ge=10,
                                   le=500)
    min_trades: int = param(30, label="Minimum trades for a verdict", section="Validation", ge=5, le=1000)
    shadow_sessions: int = param(5, label="Shadow run before promotion", section="Promotion", unit="sessions",
                                 ge=0, le=60)
    rollback_expectancy_floor_r: float = param(
        -0.1, label="Rollback if expectancy falls below", section="Promotion", unit="R", ge=-2, le=1, step=0.05,
    )


# ---------------------------------------------------------------- routines --


class RoutinesConfig(ConfigModel):
    scanner_enabled: bool = param(True, label="Intraday scanner", section="Intraday", widget="toggle",
                                  risk="enable")
    scan_delay_s: int = param(
        5, label="Scan after bar close", help="Seconds to wait after a bar closes before scanning, so the "
        "broker has published it.", section="Intraday", unit="s", ge=0, le=60,
    )
    quote_poll_s: int = param(
        10, label="Position check interval", help="How often open positions are checked against their stop "
        "and target.", section="Intraday", unit="s", ge=2, le=120,
    )
    history_days: int = param(5, label="History loaded per scan", section="Intraday", unit="days", ge=2, le=30)
    eod_journal_time: str = param("15:45", label="Journal after NSE close", help="The Journal agent writes a "
                                  "post-mortem for every trade closed so far today.", section="End of day",
                                  widget="time")
    evening_journal_time: str = param("23:45", label="Journal after MCX close", section="End of day",
                                      widget="time")
    research_cron: str = param("0 9 * * 6", label="Strategy research", section="Research", widget="cron")


# ---------------------------------------------------------------- alerts -----


class AlertsConfig(ConfigModel):
    """Push notifications to phones and browsers that turned alerts on (Firm -> Alerts)."""

    enabled: bool = param(True, label="Trade alerts", help="Master switch for every alert.", section="Alerts",
                          widget="toggle")
    desks: list[str] = param(
        default_factory=lambda: ["index-options", "mcx-options", "stock-options"], label="Desks",
        help="Desk keys that send alerts.", section="Alerts", widget="multiselect",
    )
    on_entry: bool = param(True, label="When a trade opens", section="Alerts", widget="toggle")
    on_exit: bool = param(True, label="When a trade closes", help="Stop, target, trail, square-off.",
                          section="Alerts", widget="toggle")
    on_halt: bool = param(True, label="When the account guard halts the day", section="Alerts", widget="toggle")
    on_data_problem: bool = param(
        True, label="When the data recorder fails", help="The broker login has expired or the recorder got no "
        "candles. Expired contracts cannot be fetched later, so this lists the ones about to be lost. At most "
        "one alert a day for chain snapshots; every failed end-of-day run alerts.", section="Alerts",
        widget="toggle",
    )


# ---------------------------------------------------------------- guard ------


class AccountGuardConfig(ConfigModel):
    """Deterministic daily hard stop from the real account (read-only) and Orion's paper book."""

    enabled: bool = param(True, label="Account guard", section="Guard", widget="toggle", risk="decrease")
    check_every_s: int = param(30, label="Check every", section="Guard", unit="s", ge=5, le=600)
    watch_from: str = param(
        "09:00", label="Watch the account from", help="The account is read on every trading day (NSE or MCX) between "
        "these times, whether or not an Orion desk is in session, so manual trades (e.g. MCX in the evening) count.",
        section="Guard", widget="time",
    )
    watch_until: str = param("23:30", label="…until", section="Guard", widget="time")
    broker_loss_limit_inr: float = param(
        20_000, label="Account loss limit", help="Halt the day when the real account's day P&L (broker M2M) reaches "
        "this loss.", section="Real account", unit="₹", ge=0, le=100_000_000, step=1000, risk="increase",
    )
    broker_loss_limit_pct_of_balance: float = param(
        2.0, label="…or % of account balance", help="Also at this % of the account balance (available + utilised + "
        "collateral); the smaller limit applies. 0 turns it off.", section="Real account", unit="%", ge=0, le=50,
        step=0.25, risk="increase",
    )
    paper_loss_limit_pct: float = param(
        2.0, label="Paper loss limit", help="Halt the day when Orion's paper P&L across all desks reaches this % of "
        "the paper desks' total capital. 0 turns it off.", section="Paper book", unit="% of paper capital", ge=0,
        le=50, step=0.25, risk="increase",
    )
    min_available_cash_inr: float = param(
        0, label="Halt if available cash below", help="0 turns it off.", section="Real account", unit="₹", ge=0,
        le=100_000_000, step=1000, risk="decrease",
    )
    watch_broker_pnl: bool = param(
        True, label="Watch the real account's day P&L", help="Broker M2M (realised + unrealised) from OpenAlgo "
        "funds. Catches losses from trading done outside Orion on the same account.", section="Sources",
        widget="toggle", risk="decrease",
    )
    watch_paper_pnl: bool = param(True, label="Watch Orion's paper day P&L", section="Sources", widget="toggle",
                                  risk="decrease")
    flatten_on_halt: bool = param(
        True, label="Close open paper positions on halt", section="On halt", widget="toggle", risk="decrease",
    )


# ---------------------------------------------------------------- recorder ---

RecordInterval = Literal["1m", "5m", "15m", "1h"]


class RecorderConfig(ConfigModel):
    """Records option and futures data before it disappears (expired contracts drop out of OpenAlgo)."""

    enabled: bool = param(True, label="Recorder enabled", section="Recorder", widget="toggle")
    eod_time: str = param(
        "23:58", label="Daily recording time (IST)", help="After MCX closes, so the day's NFO and MCX contracts "
        "are captured before the broker's overnight master-contract refresh drops expired ones.",
        section="Recorder", widget="time",
    )
    option_underlyings: list[str] = param(
        default_factory=lambda: ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"], label="Option underlyings", section="Options",
        widget="multiselect",
    )
    option_expiries: int = param(2, label="Nearest expiries to record", section="Options", ge=1, le=6)
    strikes_each_side: int = param(15, label="Strikes each side of ATM", section="Options", ge=2, le=40)
    chain_snapshot_min: int = param(
        15, label="Chain snapshot every", help="IV, OI, bid/ask and Greeks for the nearest expiry during market "
        "hours. 0 turns snapshots off.", section="Options", unit="min", ge=0, le=120,
    )
    stock_option_underlyings: list[str] = param(
        default_factory=lambda: ["RELIANCE", "HDFCBANK", "ICICIBANK", "SBIN", "AXISBANK", "INFY", "TCS",
                                 "BHARTIARTL", "LT", "ITC", "BAJFINANCE", "M&M"],
        label="Stock option underlyings", help="NSE stocks whose option chains are snapshotted with the index "
        "chains, and whose near-the-money strikes (nearest monthly expiry only) are recorded daily.",
        section="Stock options", widget="multiselect",
    )
    stock_strikes_each_side: int = param(6, label="Stock strikes each side of ATM", section="Stock options",
                                         ge=2, le=20)
    mcx_option_underlyings: list[str] = param(
        default_factory=lambda: ["CRUDEOIL", "CRUDEOILM", "NATURALGAS", "NATURALGASM", "GOLDM", "SILVERM"],
        label="MCX option underlyings", help="Option chains every snapshot interval during MCX hours, and candles "
        "for the strikes near the money at the daily recording.", section="MCX options", widget="multiselect",
    )
    mcx_strikes_each_side: int = param(8, label="MCX strikes each side of ATM", section="MCX options", ge=2, le=30)
    futures: list[str] = param(
        default_factory=lambda: ["CRUDEOIL", "CRUDEOILM", "NATURALGAS", "NATURALGASM", "GOLDM", "SILVERM"],
        label="MCX futures", section="Futures", widget="multiselect",
    )
    futures_months: int = param(2, label="Contract months to record", section="Futures", ge=1, le=4)
    intervals: list[RecordInterval] = param(
        default_factory=lambda: ["1m", "5m"], label="Bar intervals", section="Data", widget="multiselect",
    )
    chain_keep_days: int = param(
        30, label="Keep chain snapshots in the database", help="Older snapshots move to Parquet files next to the "
        "recorded candles (only when a candle directory is configured), keeping the database small.",
        section="Data", unit="days", ge=3, le=3650,
    )
    lookback_days_new: int = param(
        45, label="History for a newly seen contract", section="Data", unit="days", ge=1, le=120,
    )
    request_spacing_s: float = param(
        0.25, label="Pause between history requests", help="Keeps within the broker's history rate limit "
        "(Dhan: 5 requests/s).", section="Data", unit="s", ge=0.05, le=5, step=0.05,
    )


# ---------------------------------------------------------------- providers --


class ProvidersConfig(ConfigModel):
    cheap_model: str = param("claude-haiku-5-5", label="Cheap tier model", section="Defaults")
    senior_model: str = param("claude-sonnet-5-5", label="Senior tier model", section="Defaults")
    anthropic_enabled: bool = param(True, label="Anthropic", section="Providers", widget="toggle")
    openai_enabled: bool = param(False, label="OpenAI", section="Providers", widget="toggle")


# ---------------------------------------------------------------- appearance -


class AppearanceConfig(ConfigModel):
    theme: Literal["dark", "light", "system"] = param("dark", label="Theme", section="Theme", widget="select")
    accent: str = param("#34d399", label="Accent colour", section="Theme", widget="color")
    sidebar_sections: list[str] = param(
        default_factory=lambda: ["trading", "agents", "firm"], label="Sidebar sections (in order)",
        section="Layout", widget="multiselect",
    )
    dashboard_widgets: list[str] = param(
        default_factory=lambda: ["live_agents", "kpis", "charts", "activity"],
        label="Dashboard widgets (in order)", section="Layout", widget="multiselect",
    )


# ---------------------------------------------------------------- contracts --


class ContractSpec(ConfigModel):
    """What one lot of a futures contract is worth. The broker reports lotsize=1 for MCX (orders are in lots),
    so P&L and risk need this multiplier: rupees per 1-point price move per lot."""

    name: str = param(..., label="Symbol root", help="As in OpenAlgo symbols, e.g. CRUDEOIL for "
                      "CRUDEOIL18DEC26FUT.", section="Contract", min_length=1, max_length=30)
    exchange: Literal["MCX", "NFO", "BFO"] = param("MCX", label="Exchange", section="Contract", widget="select")
    multiplier: float = param(..., label="Multiplier", help="₹ P&L per 1-point move per lot.", section="Contract",
                              ge=0.0001, le=1_000_000)
    price_unit: str = param("", label="Price quoted per", section="Contract", max_length=30)
    lot_unit: str = param("", label="One lot is", section="Contract", max_length=30)
    group: Literal["energy", "precious_metals", "base_metals", "agri", "index"] = param(
        "energy", label="Group", help="Used by the risk gate's sector (group) exposure cap.", section="Contract",
        widget="select",
    )
    verified: bool = param(
        False, label="Verified against contract notes", help="Defaults come from MCX contract specifications; "
        "tick this once you have checked them against your broker's contract notes.", section="Contract",
        widget="toggle",
    )


# ---------------------------------------------------------------- setups ----


class EmaPullbackConfig(ConfigModel):
    """Trend continuation: buy a pullback to the fast EMA in an up-trend (mirror for shorts)."""

    enabled: bool = param(True, label="Enabled", section="Setup", widget="toggle", risk="enable")
    allow_shorts: bool = param(True, label="Allow shorts", section="Setup", widget="toggle", risk="enable")
    fast_ema: int = param(20, label="Fast EMA", section="Trend", ge=5, le=100, tunable=True)
    slow_ema: int = param(50, label="Slow EMA", section="Trend", ge=10, le=300, tunable=True)
    min_adx: float = param(20, label="Minimum ADX", section="Trend", ge=10, le=50, step=1, tunable=True)
    pullback_atr: float = param(
        0.5, label="Pullback reach", help="The bar's low (high for shorts) must come within this many ATRs of "
        "the fast EMA.", section="Entry", unit="ATR", ge=0, le=3, step=0.05, tunable=True,
    )
    atr_period: int = param(14, label="ATR period", section="Risk", ge=5, le=50)
    stop_atr: float = param(1.5, label="Stop distance", section="Risk", unit="ATR", ge=0.5, le=5, step=0.1,
                            tunable=True)
    target_r: float = param(2.0, label="Target", section="Risk", unit="R", ge=0.5, le=6, step=0.1, tunable=True)


class OrbConfig(ConfigModel):
    """Opening-range breakout: trade the first close outside the first N minutes' range."""

    enabled: bool = param(True, label="Enabled", section="Setup", widget="toggle", risk="enable")
    allow_shorts: bool = param(True, label="Allow shorts", section="Setup", widget="toggle", risk="enable")
    range_minutes: int = param(15, label="Opening range", section="Range", unit="min", ge=5, le=60, step=5,
                               tunable=True)
    buffer_atr: float = param(0.1, label="Breakout buffer", section="Range", unit="ATR", ge=0, le=1, step=0.05,
                              tunable=True)
    max_range_atr: float = param(
        3.0, label="Skip if range wider than", section="Range", unit="ATR", ge=0.5, le=10, step=0.1, tunable=True,
    )
    valid_until: str = param("11:30", label="No ORB entries after", section="Range", widget="time")
    atr_period: int = param(14, label="ATR period", section="Risk", ge=5, le=50)
    max_stop_atr: float = param(2.0, label="Max stop distance", section="Risk", unit="ATR", ge=0.5, le=5, step=0.1,
                                tunable=True)
    target_r: float = param(2.0, label="Target", section="Risk", unit="R", ge=0.5, le=6, step=0.1, tunable=True)


class _StructureRisk(ConfigModel):
    """Shared risk fields for structure-based setups: the stop sits beyond the structure."""

    atr_period: int = param(14, label="ATR period", section="Risk", ge=5, le=50)
    stop_buffer_atr: float = param(
        0.1, label="Stop buffer", help="Beyond the swept wick / zone edge by this many ATRs.", section="Risk",
        unit="ATR", ge=0, le=2, step=0.05, tunable=True,
    )
    max_stop_atr: float = param(
        2.5, label="Skip if stop wider than", help="Structure too far away: the trade is skipped.",
        section="Risk", unit="ATR", ge=0.5, le=6, step=0.1, tunable=True,
    )
    min_stop_atr: float = param(
        0.3, label="Minimum stop distance", help="Stops tighter than this are widened (noise protection).",
        section="Risk", unit="ATR", ge=0.1, le=2, step=0.05, tunable=True,
    )
    structure_target: bool = param(
        True, label="Target the next opposing level", help="Aim for the nearest opposing liquidity / zone when "
        "it is at least the minimum reward away; otherwise use the R target.", section="Risk", widget="toggle",
    )
    min_target_r: float = param(1.5, label="Minimum reward", section="Risk", unit="R", ge=0.5, le=5, step=0.1,
                                tunable=True)
    target_r: float = param(2.0, label="Target", help="Used when no structure target qualifies.", section="Risk",
                            unit="R", ge=0.5, le=6, step=0.1, tunable=True)


class LiquiditySweepConfig(_StructureRisk):
    """Liquidity sweep: price runs the stops beyond a known high/low, then closes back inside. Fade it."""

    enabled: bool = param(True, label="Enabled", section="Setup", widget="toggle", risk="enable")
    allow_shorts: bool = param(True, label="Allow shorts", section="Setup", widget="toggle", risk="enable")
    use_prev_day: bool = param(True, label="Previous day high/low", section="Levels", widget="toggle")
    use_equal: bool = param(True, label="Equal highs/lows", section="Levels", widget="toggle")
    use_swing: bool = param(True, label="Latest swing high/low", section="Levels", widget="toggle")
    swing_bars: int = param(2, label="Swing strength", help="Bars on each side that a swing must exceed.",
                            section="Levels", ge=1, le=6, tunable=True)
    lookback_bars: int = param(120, label="Look back", section="Levels", unit="bars", ge=20, le=500)
    equal_tolerance_atr: float = param(0.15, label="Equal highs/lows tolerance", section="Levels", unit="ATR",
                                       ge=0.02, le=1, step=0.01, tunable=True)
    max_sweep_atr: float = param(
        1.0, label="Max sweep depth", help="A push further beyond the level than this is a breakout, not a sweep.",
        section="Entry", unit="ATR", ge=0.1, le=3, step=0.05, tunable=True,
    )
    min_wick_frac: float = param(
        0.35, label="Minimum rejection wick", help="Wick beyond the close as a share of the bar's range.",
        section="Entry", ge=0, le=0.9, step=0.05, tunable=True,
    )


class SupplyDemandConfig(_StructureRisk):
    """Supply/demand: the first return to a fresh base that price left violently."""

    enabled: bool = param(True, label="Enabled", section="Setup", widget="toggle", risk="enable")
    allow_shorts: bool = param(True, label="Allow shorts", section="Setup", widget="toggle", risk="enable")
    base_max_bars: int = param(3, label="Base length (max)", section="Zones", unit="bars", ge=1, le=6, tunable=True)
    base_max_atr: float = param(0.8, label="Base candle range (max)", section="Zones", unit="ATR", ge=0.2, le=2,
                                step=0.05, tunable=True)
    impulse_atr: float = param(1.5, label="Impulse body (min)", help="How violently price must leave the base.",
                               section="Zones", unit="ATR", ge=0.5, le=5, step=0.1, tunable=True)
    lookback_bars: int = param(150, label="Look back", section="Zones", unit="bars", ge=20, le=500)
    fresh_only: bool = param(True, label="First touch only", section="Entry", widget="toggle")
    require_rejection: bool = param(
        True, label="Require a rejection close", help="The touching bar must close back outside the zone in the "
        "trade's direction.", section="Entry", widget="toggle",
    )


class FvgConfig(_StructureRisk):
    """Fair value gap: a three-candle imbalance left by displacement; enter on the first retrace into it."""

    enabled: bool = param(True, label="Enabled", section="Setup", widget="toggle", risk="enable")
    allow_shorts: bool = param(True, label="Allow shorts", section="Setup", widget="toggle", risk="enable")
    min_gap_atr: float = param(0.25, label="Gap size (min)", section="Gaps", unit="ATR", ge=0.05, le=2, step=0.05,
                               tunable=True)
    lookback_bars: int = param(40, label="Look back", section="Gaps", unit="bars", ge=5, le=300)
    max_age_bars: int = param(20, label="Gap expires after", section="Gaps", unit="bars", ge=2, le=200, tunable=True)
    require_sweep: bool = param(
        False, label="Only after a liquidity sweep", help="The displacement must follow a sweep of a recent swing "
        "on the other side (the classic sweep → displacement → FVG sequence).", section="Entry", widget="toggle",
    )
    require_rejection: bool = param(True, label="Require a rejection close", section="Entry", widget="toggle")


class VwapReversionConfig(_StructureRisk):
    """VWAP reversion: fade a stretched move away from the session VWAP once it starts to turn, and
    target the VWAP itself. Suited to range days in liquid large caps."""

    enabled: bool = param(True, label="Enabled", section="Setup", widget="toggle", risk="enable")
    allow_shorts: bool = param(True, label="Allow shorts", section="Setup", widget="toggle", risk="enable")
    stretch_atr: float = param(
        2.0, label="Stretch from VWAP", help="How far price must be from the session VWAP.", section="Entry",
        unit="ATR", ge=0.5, le=6, step=0.1, tunable=True,
    )
    rsi_period: int = param(3, label="RSI period", section="Entry", ge=2, le=14)
    rsi_extreme: float = param(
        15, label="RSI extreme", help="Long below this, short above 100 minus this.", section="Entry", ge=1, le=40,
        tunable=True,
    )
    start_after_min: int = param(
        30, label="Start after", help="Minutes after the open before VWAP is trusted.", section="Entry",
        unit="min", ge=0, le=180,
    )
    require_reversal: bool = param(True, label="Require a turning bar", help="The signal bar closes back toward "
                                   "VWAP (green for longs, red for shorts).", section="Entry", widget="toggle")
    max_stop_atr: float = param(2.0, label="Skip if stop wider than", section="Risk", unit="ATR", ge=0.5, le=6,
                                step=0.1, tunable=True)
    min_target_r: float = param(1.0, label="Minimum reward to VWAP", help="Skip when VWAP is closer than this.",
                                section="Risk", unit="R", ge=0.3, le=5, step=0.1, tunable=True)


# ---------------------------------------------------------------- registry --


@dataclass(frozen=True)
class Kind:
    kind: str
    model: type[ConfigModel]
    title: str
    description: str
    singleton: bool
    group: Literal["firm", "trading", "agents", "system", "setups"]


KINDS: dict[str, Kind] = {
    k.kind: k
    for k in [
        Kind("firm", FirmConfig, "Firm", "Identity, capital, kill switch and LLM budget.", True, "firm"),
        Kind("risk", RiskConfig, "Risk", "Hard limits enforced by the deterministic risk gate.", True, "firm"),
        Kind("guard", AccountGuardConfig, "Account guard",
             "Daily hard stop from the real account balance and day P&L, and Orion's paper P&L.", True, "firm"),
        Kind("alerts", AlertsConfig, "Alerts", "Push notifications when desks open or close trades.", True,
             "firm"),
        Kind("paper", PaperBrokerConfig, "Paper broker", "Fill simulation and charges.", True, "trading"),
        Kind("scoring", ScoringConfig, "Scoring", "Candidate scoring weights and thresholds.", True, "trading"),
        Kind("longterm", LongTermConfig, "Long-term book",
             "Weekly screen, research, portfolio manager, limits and approvals for the delivery book.", True,
             "trading"),
        Kind("trend", TrendConfig, "Index trend",
             "Daily trend signal on NIFTY / BANKNIFTY, traded with in-the-money calls 30-75 days out.", True,
             "trading"),
        Kind("crypto", CryptoConfig, "Crypto desk",
             "4-hour trend rules on BTC / ETH / SOL perpetuals from the crypto OpenAlgo, paper only.", True,
             "trading"),
        Kind("swing", SwingConfig, "Post-results desk",
             "Paper swing trades in stock options after quarterly results, from NSE's daily bhavcopy.", True,
             "trading"),
        Kind("tuning", TuningConfig, "Self-tuning", "How far the firm may change its own config.", True, "system"),
        Kind("routines", RoutinesConfig, "Routines", "Schedules for scanners, journals and research.", True,
             "system"),
        Kind("recorder", RecorderConfig, "Data recorder",
             "Records option and futures candles and option-chain snapshots before contracts expire.", True,
             "system"),
        Kind("providers", ProvidersConfig, "Providers", "LLM providers and default models.", True, "system"),
        Kind("appearance", AppearanceConfig, "Appearance", "Theme and layout of this dashboard.", True, "system"),
        Kind("agent", AgentConfig, "Agents", "Every employee of the firm.", False, "agents"),
        Kind("desk", DeskConfig, "Desks", "Trading desks, their universe and setups.", False, "trading"),
        Kind("contract", ContractSpec, "Contract specs",
             "Futures multipliers and groups (MCX lot sizes are not reported by the broker).", False, "trading"),
        Kind("setup_ema_pullback", EmaPullbackConfig, "EMA pullback",
             "Trend continuation: enter on a pullback to the fast EMA.", True, "setups"),
        Kind("setup_orb", OrbConfig, "Opening-range breakout",
             "Trade the first close outside the opening range.", True, "setups"),
        Kind("setup_liquidity_sweep", LiquiditySweepConfig, "Liquidity sweep",
             "Fade a stop run beyond a known high/low that closes back inside.", True, "setups"),
        Kind("setup_sd_zone", SupplyDemandConfig, "Supply & demand zones",
             "First return to a fresh base that price left violently.", True, "setups"),
        Kind("setup_fvg", FvgConfig, "Fair value gap",
             "First retrace into a three-candle imbalance left by displacement.", True, "setups"),
        Kind("setup_vwap_reversion", VwapReversionConfig, "VWAP reversion",
             "Fade a stretched move back to the session VWAP.", True, "setups"),
    ]
}

#: Desk `setups` entries name these keys; each maps to its config kind.
SETUP_KINDS: dict[str, str] = {"ema_pullback": "setup_ema_pullback", "orb": "setup_orb",
                               "liquidity_sweep": "setup_liquidity_sweep", "sd_zone": "setup_sd_zone",
                               "fvg": "setup_fvg", "vwap_reversion": "setup_vwap_reversion"}

#: Setups that bet against the move (the rest follow it). Market-context filters treat them differently.
REVERSION_SETUPS: frozenset[str] = frozenset({"vwap_reversion"})


def get_kind(kind: str) -> Kind:
    try:
        return KINDS[kind]
    except KeyError:
        raise KeyError(f"Unknown config kind '{kind}'") from None
