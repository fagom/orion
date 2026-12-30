# Risk controls

## Risk gate

Checked on every proposal, after the agents (`services/firm/orion/risk/`). The gate can shrink a trade to fit or
block it, and always has the final say.

| Check | |
|---|---|
| Kill switch | Master switch: the firm keeps analysing but opens nothing |
| Trading window | Desk session, no entries in the first minutes after the open, last-entry time |
| Daily loss limit | Stops new entries for the day |
| Max trades per day / open positions | Caps on activity and concurrent exposure |
| Cooldown | Minimum minutes between entries |
| Duplicate positions | One position per contract |
| Risk per trade | Share of desk capital at risk |
| Notional and premium caps | Including the options premium cap and max lots |
| Symbol and sector exposure | Concentration limits |
| Day halt | Set by the account guard |

Its checks show as chips on the decision page.

## Account guard

Every 30 seconds it reads the **real** account through OpenAlgo (`funds`, `positionbook`) together with Orion's
paper P&L, and halts new entries for the day when either loss limit is hit, closing the intraday desks' open paper
trades (a setting, on by default). A halt shows as a banner and an Inbox item, and can send a push alert.

## When OpenAlgo fails

A timeout or an error answer costs only the request that failed:

| Part | What happens |
|---|---|
| Account guard | Records the broker as unreachable and still enforces the paper loss limit |
| Stops and targets | Checked on every trade that has a live price; the others wait for the next pass |
| Loss-limit halt | Still closes open trades, at the last seen price |
| Square-off | Uses the last seen price; a trade that never had one waits for a quote |
| Chain snapshot | Keeps what it has and stops at the first timeout, so stop checks are not held up |

A request can take up to 15 seconds to time out, and stops are not checked during that wait.
