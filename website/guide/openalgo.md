# OpenAlgo (read-only)

[OpenAlgo](https://github.com/marketcalls/openalgo) is an open-source, self-hosted bridge to Indian brokers
(Zerodha, Dhan, Angel One, Fyers and many more) with one uniform REST API. Orion uses it as its **only window
to the market**: all prices, candles, option chains, Greeks, the trading calendar and the read-only account view
come from it.

```
                    ┌──────────────────── your OpenAlgo instance ────────────────────┐
  broker (Dhan,     │  history  quotes  multiquotes  depth  optionchain  optiongreeks │
  Zerodha, …) ◀───▶ │  expiry  optionsymbol  search  market/timings  funds  …         │
                    └──────────────────────────────▲─────────────────────────────────┘
                                                   │  HTTPS + API key, read-only allowlist
                                            ┌──────┴──────┐
                                            │    Orion    │  scans, agents, risk gate,
                                            │   (paper)   │  paper fills, recorder, UI
                                            └─────────────┘
```

## Read-only by construction

`services/firm/orion/data/openalgo_client.py` holds an explicit allowlist and refuses any other endpoint
*before* a request is built. The OpenAlgo SDK's order-capable `api` object is never created; only its
`openalgo.ta` indicator library is used.

| Used for | OpenAlgo endpoints |
|---|---|
| Candles for scanning, replay and the recorder | `history`, `intervals` |
| Live prices for fills and position monitoring | `quotes`, `multiquotes`, `depth` |
| Instruments, futures and option contracts | `symbol`, `search`, `expiry`, `optionsymbol`, `syntheticfuture` |
| Options analytics (strike choice, chain snapshots) | `optionchain`, `optiongreeks`, `multioptiongreeks` |
| Trading calendar and session times | `market/holidays`, `market/timings` |
| Charges and portfolio analytics | `charges`, `sectorrotation`, `portfolio/backtest`, `portfolio/tearsheet` |
| Account guard (read-only view of the real account) | `funds`, `positionbook`, `tradebook`, `holdings` |
| Health check | `ping` |

::: danger Never on the list
`placeorder`, `placesmartorder`, `modifyorder`, `cancelorder`, `closeposition`, `analyzertoggle`, or anything
else that changes the account or the OpenAlgo instance.
:::

## What you need on the OpenAlgo side

1. A running OpenAlgo instance, logged in to your broker. Most Indian brokers expire sessions daily, so log in
   to OpenAlgo each morning. If the broker session lapses, data calls fail: scans log the error and take no
   trades until data comes back.
2. An OpenAlgo API key (OpenAlgo → API Key), set as `ORION_OPENALGO_API_KEY`, and the instance URL as
   `ORION_OPENALGO_HOST`.
3. A broker plan that includes historical data and option chains, for the options and MCX desks.

The [Crypto desk](/firm/desks) is optional and uses a **second** OpenAlgo instance connected to a crypto broker, through
the same read-only client.

Orion and OpenAlgo can run on the same machine (that is how the reference deployment runs) or apart.
