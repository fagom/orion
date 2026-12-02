# Dashboard tour

![Dashboard](/screenshots/dashboard.png){.shot}

| Page | What it shows |
|---|---|
| **Dashboard** | Live strip (agents' latest verdicts and the decision pipeline), account and paper P&L, LLM spend, 14-day charts, recent decisions, live feed |
| **Live** | Everything the firm does as it happens, animated: desks scanning, each decision travelling through the stations, agents thinking and writing, the feed |
| **Inbox** | Long-term orders waiting for approval; trading halts |
| **Floor** | Live firm: desk status and next scan, open positions, today's decisions, "Scan now" |
| **Decisions** | Every proposal with its full timeline: scanner, strike selection, agents, risk gate, fill, partials, exit |
| **Positions** | Open and closed paper positions with exit reasons |
| **Portfolio** | Long-term book, holdings, latest rebalance, approvals |
| **Journal** | Expectancy by desk and setup, plus the Journal agent's post-mortems |
| **Routines** | Schedules, data recorder runs, latest option chains (PCR, max OI, ATM IV) |
| **Agents / Org** | Each agent's settings, runs, audit trail and costs; the reporting chart |
| **Alerts / Phone widget** | Push alerts per device; read-only widget keys. See [Phone](/guide/phone) |
| **Desks / Strategies / Risk / Config / Costs** | Everything editable, versioned and audited |

## Live

![Live](/screenshots/live.png){.shot}

The **Live** page (and the strip at the top of the dashboard) shows the firm working, from `GET /api/live`:

- **Desks**: a radar sweeps while a desk's scanner runs; otherwise the countdown to its next scan.
- **Decision pipeline**: one lane per decision through *Scanner → Strike pick → Desk analyst → CIO → Risk gate → Paper fill*. A new decision animates along its lane and stops where it ended: a red ✕ where an agent rejected it, an amber shield where the risk gate blocked it, a check when it filled. Hover a station for the agent's note; click a lane for the decision. **Replay latest** plays the newest one again.
- **Agents**: a pulsing ring and "thinking" dots while an agent works; its latest verdict (approve, reject, picked, wrote) types itself out when it lands.
- **Feed**: proposals, every agent verdict with all its reasons and risks, gate results, fills, exits with P&L, and scans that found setups, newest first.

Everything polls every 3 seconds; only events that arrive while the page is open animate, and nothing moves under *reduce motion*.

## Floor

![Floor](/screenshots/floor.png){.shot}

## Positions

![Positions](/screenshots/positions.png){.shot}

## Journal

![Journal](/screenshots/journal.png){.shot}

*Screenshots from the reference deployment. All trading shown is paper; the account figures come from the real account, read-only via OpenAlgo.*
