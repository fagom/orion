# Life of a trade

<Pipeline />

```
bar close (+5 s) ─▶ scanner: setup fires, score = setup quality × regime × higher-timeframe alignment
                ─▶ options desks only: Options Strategist picks the contract from the chain (or skips)
                ─▶ desk analyst agent ─▶ approve / reject / reduce (× size)
                ─▶ CIO, only on escalation
                ─▶ risk gate (deterministic, final)
                ─▶ paper fill at the next quote + slippage
                ─▶ monitor every 10 s: stop · target · partial · breakeven · trail · time stop · square-off
                ─▶ charges, P&L, journal post-mortem
```

Every step is stored on the decision, with the config versions used, and shown as a timeline:

![Decision timeline](/screenshots/decision.png){.shot}

## Decision outcomes

| Status | Meaning |
|---|---|
| **Filled** | Survived review and the gate; a paper position was opened |
| **Vetoed** | An agent rejected it, or the Options Strategist found no option worth buying |
| **Blocked** | The risk gate said no, or one lot is too big for the desk's risk limits |
| **Expired** | Entries closed before it could be acted on |
