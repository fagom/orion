# Market data recorder

Brokers drop expired contracts, so the only way to backtest options later is to record them now.

| When | What |
|---|---|
| **Evening (weekdays)** | 1-minute candles for the options and futures in play, the underlyings, and near-the-money strikes of the MCX options. A missed evening is caught up at the next start |
| **NSE hours** | Option-chain snapshots every 15 minutes (by default) for NIFTY, BANKNIFTY, FINNIFTY, SENSEX and the stock-options names: price, OI, IV, bid/ask and Greeks for the nearest expiry |
| **MCX hours** | The same for CRUDEOIL, CRUDEOILM, NATURALGAS, NATURALGASM, GOLDM and SILVERM options |

## Storage

Candles are written as monthly Parquet files (`<exchange>/<interval>/<symbol>/<YYYY-MM>.parquet`, zstd), about
22 bytes per candle and roughly 4–5 MB per trading day, when `ORION_CANDLES_DIR` is set. Otherwise they go to a
Postgres table. Chain snapshots older than 30 days are moved to Parquet as well.

![Routines](/screenshots/routines.png){.shot}
