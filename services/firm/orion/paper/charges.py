"""Round-trip charges for one paper trade, by segment, from the paper broker config.

Rates are config (Settings → Paper broker) because they change; OpenAlgo's
/charges endpoint can be used to calibrate them.

* equity intraday: STT on sell, NSE transaction charge, SEBI fee, stamp duty on buy
* commodity futures (MCX, non-agri): CTT on sell, MCX transaction charge, SEBI fee,
  stamp duty on buy
* MCX options (buyer, on premium): CTT on the sell premium, MCX options transaction charge
* index options (buyer, on premium): STT on the sell premium, NSE options transaction
  charge, SEBI fee, stamp duty on the buy premium
* delivery (CNC, long-term book): STT on both sides, NSE transaction charge, SEBI fee,
  stamp duty on buy; see `one_side` for single orders and the DP charge on sells
GST applies to brokerage + exchange + SEBI in both.
"""

from __future__ import annotations

from dataclasses import dataclass

from orion.config.schema import PaperBrokerConfig


@dataclass(frozen=True)
class Charges:
    brokerage: float
    stt: float
    exchange: float
    sebi: float
    stamp: float
    gst: float

    @property
    def total(self) -> float:
        return round(self.brokerage + self.stt + self.exchange + self.sebi + self.stamp + self.gst, 2)


def round_trip(cfg: PaperBrokerConfig, *, side: str, qty: int, entry: float, exit: float,
               multiplier: float = 1.0, instrument: str = "equity", exchange: str = "") -> Charges:
    units = qty * multiplier
    buy_value = units * (entry if side == "BUY" else exit)
    sell_value = units * (exit if side == "BUY" else entry)
    turnover = buy_value + sell_value

    def brokerage(value: float) -> float:
        return min(cfg.brokerage_per_order_inr, value * cfg.brokerage_pct / 100)

    if instrument == "options":
        b = 2 * cfg.options_brokerage_per_order_inr  # flat per executed order, entry and exit
    elif instrument == "delivery":
        b = 2 * cfg.delivery_brokerage_per_order_inr
    else:
        b = brokerage(buy_value) + brokerage(sell_value)
    if not cfg.apply_statutory_charges:
        return Charges(round(b, 2), 0, 0, 0, 0, 0)
    if instrument == "delivery":  # CNC: STT on both sides, DP charge on the sell
        tax = turnover * cfg.stt_delivery_pct / 100
        exch = turnover * cfg.exchange_txn_pct / 100
        stamp = buy_value * cfg.stamp_duty_delivery_buy_pct / 100
    elif instrument == "options" and exchange == "MCX":  # commodity option buyer: CTT on the sell premium
        tax = sell_value * cfg.ctt_options_sell_pct / 100
        exch = turnover * cfg.mcx_options_txn_pct / 100
        stamp = buy_value * cfg.stamp_duty_options_buy_pct / 100
    elif instrument == "options":  # option buyer: values are premium turnover
        tax = sell_value * cfg.stt_options_sell_pct / 100
        exch = turnover * cfg.options_txn_pct / 100
        stamp = buy_value * cfg.stamp_duty_options_buy_pct / 100
    elif instrument == "futures":
        tax = sell_value * cfg.ctt_sell_pct / 100
        exch = turnover * cfg.mcx_txn_pct / 100
        stamp = buy_value * cfg.stamp_duty_futures_buy_pct / 100
    else:
        tax = sell_value * cfg.stt_sell_pct / 100
        exch = turnover * cfg.exchange_txn_pct / 100
        stamp = buy_value * cfg.stamp_duty_buy_pct / 100
    sebi = turnover * cfg.sebi_fee_pct / 100
    gst = (b + exch + sebi) * cfg.gst_pct / 100
    return Charges(round(b, 2), round(tax, 2), round(exch, 2), round(sebi, 2), round(stamp, 2), round(gst, 2))


def one_side(cfg: PaperBrokerConfig, *, side: str, qty: int, price: float) -> float:
    """Charges for a single delivery (CNC) order: the long-term book buys and sells on different days."""
    value = qty * price
    b = cfg.delivery_brokerage_per_order_inr
    if not cfg.apply_statutory_charges:
        return round(b, 2)
    stt = value * cfg.stt_delivery_pct / 100
    exch = value * cfg.exchange_txn_pct / 100
    sebi = value * cfg.sebi_fee_pct / 100
    stamp = value * cfg.stamp_duty_delivery_buy_pct / 100 if side == "BUY" else 0.0
    dp = cfg.dp_charge_per_sell_inr if side == "SELL" else 0.0
    gst = (b + exch + sebi + dp) * cfg.gst_pct / 100
    return round(b + stt + exch + sebi + stamp + dp + gst, 2)
