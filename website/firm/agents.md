# The agents

![Org chart](/screenshots/org.png){.shot}

| Agent | Role |
|---|---|
| **CIO** | Final reviewer on escalation: grey-zone scores, or when the day's loss passes a trigger |
| **Risk Officer** | Writes risk notes on open exposure and the day's state; explains risk-gate blocks |
| **Options Strategist** | On options desks, reads the chain's Greeks, IV, decay and liquidity and picks the strike and expiry, or skips |
| **Options / Stock Options / Commodities / Crypto Analyst** | Each desk's reviewer: approve, reject or reduce with reasons |
| **Journal** | Writes a post-mortem for every closed trade after each session |
| **Equity Research** | Writes theses for the long-term shortlist |
| **Portfolio Manager** | Proposes long-term buys and sells within the limits |
| **Strategy Researcher** | Every Saturday, studies how each options desk traded and proposes small changes; those that pass a replay test wait for your approval |

## Authority and budgets

Each agent has a model, effort level, monthly budget and authority limits (for example "may reduce but not
below 0.5×"). Verdicts are structured JSON, validated against that authority, and stored with tokens, latency
and cost.

- An agent can **approve, reject or reduce**. It can never create a trade or make one bigger.
- When an agent fails or its budget runs out, the desk falls back to a strict deterministic threshold or to no
  trade, as configured. The Options Strategist falls back to its rule.
- Agents can be switched off per desk (review mode `deterministic`), and a firm-wide monthly LLM budget is a
  hard stop.

![Agent detail](/screenshots/agent.png){.shot}
