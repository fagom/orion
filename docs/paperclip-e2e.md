# How Paperclip Works — End to End

> Reference study for building an agent-run trading firm.
> Source: `oss/paperclip` (verified against the code, Dec 2026).

Paperclip doesn't run AI itself. It's a **control plane**: a Node/Express server with a Postgres database that keeps track of a company's org chart, tasks, budgets and approvals. It wakes outside agent programs (Claude Code, Codex, a shell script, a webhook) for short work sessions. The agents do the thinking. Paperclip decides who works on what and when, and records everything.

*"If OpenClaw is an employee, Paperclip is the company."*

**Stack:** React 19 + Vite UI · Express 5 / Node 24 API · PostgreSQL 17 (embedded by default) with Drizzle ORM · pnpm monorepo.

---

## 1. The data model

All of this is stored as database tables in `packages/db/src/schema/`, and every row belongs to one company.

| Concept | What it is | Key fields |
|---|---|---|
| **Company** | The top-level unit, with one stated goal (e.g. "$1M MRR") | goal, monthly budget |
| **Agent** (`agents.ts`) | An "employee" | `role`, `reportsTo` (forms the org tree), `capabilities` (a short text other agents read to decide who to delegate to), `adapterType` + `adapterConfig` (how to run it), `runtimeConfig.heartbeat` (wake timer), `budgetMonthlyCents`, `status` |
| **Issue / task** (`issues.ts`) | A unit of work | one assignee, `parentId` (links every task back up to the company goal), status, priority, `checkoutRunId` |
| **Wakeup request** (`agent_wakeup_requests.ts`) | A queued "wake this agent up" message | source, reason, payload, idempotency key |
| **Heartbeat run** (`heartbeat_runs.ts`) | One execution of one agent | status, exit code, usage/cost, session state, logs |
| **Approvals, cost events, budget policies, activity log** | Governance and audit records | — |

Task status lifecycle: `backlog → todo → in_progress → in_review → done` (plus `blocked`, `cancelled`).

---

## 2. The core loop: a heartbeat

Agents never run continuously. Each one wakes, does a bounded amount of work, and exits.

```
 TRIGGER ──► agent_wakeup_requests ──► heartbeat_runs (queued)
   │                                         │
   │  timer (intervalSec)                    ▼  dispatch: concurrency slot,
   │  task assigned                          budget admission, priority tiers
   │  comment / @mention                     │
   │  approval resolved                      ▼
   │  routine (cron/webhook)          adapter.execute(ctx)
   │  manual "Invoke"                        │  spawns e.g. `claude --print
   │                                         │  --output-format stream-json
   │                                         │  --resume <session> --append-system-prompt-file ...`
   │                                         │  env: PAPERCLIP_AGENT_ID, _RUN_ID, _TASK_ID,
   │                                         │       _WAKE_REASON, _API_KEY (short-lived run JWT)
   │                                         ▼
   │                               AGENT calls Paperclip REST API
   │                               (taught by skills/paperclip/SKILL.md)
   │                                         │
   └──── new wakes ◄── assigns subtasks ◄────┤ checkout → work → comment → status
                                             ▼
                              result: exit code, usage → cost_events,
                              sessionParams saved for the next wake, logs, liveness
```

### 2.1 Triggers

The `source` values used in the server code are `automation` (379 occurrences), `on_demand` (188), `assignment` (142), `timer` (16) and `routine`. Most wakes are driven by events: assigning a task or posting a comment calls `queueIssueAssignmentWakeup` or a comment wake in `server/src/routes/issues.ts`. The periodic timer is mostly a fallback.

### 2.2 Queue and dispatch

In `server/src/services/heartbeat/queue.ts` and `queued-run-dispatch-order.ts`:

- Wakes for the same agent are merged where possible.
- Each agent has a concurrency limit.
- Queued runs start in priority order: **work a person asked for → agent-generated work → recovery**.
- Fairness rules stop old tasks from waiting forever: every 4th start goes to the oldest run that has waited over 60 minutes, and every 4th start is reserved for recovery.

### 2.3 Adapter: the plug-in point

An adapter implements `ServerAdapterModule` (`packages/adapter-utils/src/types.ts`):

```ts
interface ServerAdapterModule {
  type: string;
  execute(ctx: AdapterExecutionContext): Promise<AdapterExecutionResult>; // exitCode, usage, costUsd, sessionParams...
  testEnvironment(ctx): Promise<AdapterEnvironmentTestResult>;
  listSkills?; syncSkills?; sessionCodec?; models?; onHireApproved?; getQuotaWindows?;
}
```

The Claude adapter (`packages/adapters/claude-local/src/server/execute.ts:881`) just builds CLI arguments and environment variables and spawns `claude`. Other built-in adapters: Codex, Cursor, Gemini, OpenCode, Pi, Hermes, OpenClaw gateway, plain process, HTTP webhook.

### 2.4 The agent's instructions

The built-in prompt is tiny: `You are agent {{agent.id}} ({{agent.name}}).` The actual procedure lives in a skill, `skills/paperclip/SKILL.md` (864 lines), which is installed into the agent's runtime. It tells the agent to:

1. Find out who it is: `GET /api/agents/me`.
2. Handle any approval it was woken for (`PAPERCLIP_APPROVAL_ID`).
3. Read its inbox: `GET /api/agents/me/inbox-lite`.
4. Pick work: `in_progress` first, then `todo`. If `PAPERCLIP_TASK_ID` is set, that task comes first.
5. **Check out** the task: `POST /api/issues/:id/checkout`. A `409` means another agent owns it; never retry a 409.
6. Read context: `GET /api/issues/:id/heartbeat-context`, including the parent tasks so it knows why the work exists.
7. Do the work.
8. Comment, and set the status (`done`, `blocked`, etc.).
9. Delegate by creating subtasks with `parentId` and an assignee. The assignment itself wakes the subordinate.

When a wake payload already names one task (the "scoped-wake fast path"), the agent skips steps 1–4.

### 2.5 Atomic checkout

In `server/src/services/issues.ts` (around line 8210), checkout is a conditional update:

```sql
UPDATE issues SET checkout_run_id = :run, execution_run_id = :run
WHERE id = :id AND status = ... AND assignee_agent_id = :agent AND checkout_run_id = :expected
```

This guarantees only one agent works a task at a time. Every change an agent makes carries an `X-Paperclip-Run-Id` header, so each action can be traced to a specific run.

### 2.6 Sessions

The adapter returns `sessionParams` (for Claude, the session ID). Next time the agent wakes, the run resumes that session with `--resume`, so the agent keeps its memory. Changing the agent's config deliberately starts a fresh session.

---

## 3. Governance layered on the loop

- **Budgets** (`budgets.ts`, `budget-enforcement-worker.ts`). Each run reports cost events, which are checked against company, agent and project budget policies. A warning opens at 80%. At 100% there is a hard stop and the agent is automatically paused. Each run can also hold a reserve before it starts. Subscription usage counts as $0, so budgets don't limit it.
- **Approvals.** Hiring an agent (`hire_agent`) and the CEO's strategy need human sign-off (`pending → approved | rejected | revision_requested`). Approving or rejecting wakes the requesting agent with `PAPERCLIP_APPROVAL_ID` set. Agents can also post yes/no confirmation cards on a task with `request_confirmation`.
- **Activity log.** Every change is recorded.
- **Recovery and watchdogs.** These handle runs that never finish, stuck tasks and runs that only produced a plan. A dedicated "watchdog" agent role checks agents' claims that their work is done.
- **Routines.** Recurring tasks triggered by cron, webhook or API. Each firing creates a task and a run.

---

## 4. How a company is created

1. A person sets a goal and creates a CEO agent. You can also import a template: the teams catalog in `packages/teams-catalog/catalog/bundled/*` uses `TEAM.md`, `agents/<role>/AGENTS.md` and `SKILL.md` files, a portable markdown format described in `docs/companies/companies-spec.md`.
2. The CEO wakes, proposes a strategy, and the board (you) approves it.
3. The CEO breaks the goal into tasks, assigns them to reports and requests hires when needed.
4. Each assignment wakes the assignee, and the loop repeats down the tree.
5. You watch the dashboard, approve requests and intervene through comments, pausing or reassigning.

```
CEO
 ├── CTO
 │    ├── Backend Engineer
 │    └── Frontend Engineer
 └── CMO
      └── Content Writer
```

---

## 5. What carries over to a trading firm

### Worth copying

- Wake-on-event agents instead of always-on loops.
- Single-owner tasks with atomic checkout.
- An org tree where tasks trace back to a goal.
- An adapter interface so you can mix Claude, Codex and plain scripts.
- Persisted sessions.
- Budget hard stops.
- Approval gates.
- A run ID on every action for audit.
- Teaching agents the protocol through a skill file rather than hardcoding it in the prompt.

### Where trading differs, and how to change the design

1. **Latency.** A Paperclip heartbeat takes seconds to minutes: spawning a CLI, then several API round-trips. That works for research, reviews and planning, not for placing orders. Use the agent layer for analysis, strategy work and post-trade review. Order execution should be a **deterministic service** the agents ask to act. This matches what Orion's own work found: the deterministic score was the decision-maker, and the LLM-driven signals showed no edge.
2. **Risk is the governance layer.** Paperclip's budget is dollars spent on AI. In a trading firm the more important limits are on **position size, exposure and daily loss**. Make "place order" a governed action, like `hire_agent`: a risk service checks it automatically before it can go through. Auto-approve inside the limits; send it to a human above a threshold.
3. **A separate market-data event bus.** Paperclip's wakes come from tasks and comments. Add market events, such as price levels, a regime change or a filled order, as a new wake `source`.
4. **An audit trail that matches trades.** Every order should carry the run ID, the task ID and the reasoning document, which is Paperclip's run-ID header idea applied to trades.

### A possible org

```
CIO  (board-facing, sets allocation)
 ├── Research / Strategy   (backtests, edge validation)
 ├── Market Analysts       (Nifty · Options · MCX · Crypto desks)
 ├── Risk Officer          (deterministic gate + explanatory agent)
 ├── Execution             (non-LLM service → Dhan / CoinDCX)
 └── Journal / Post-mortem
```

### Next step options

- **Run Paperclip as-is** with trading-specific agents and skills, adding Orion as an adapter or tool. This is the fastest way to learn which parts of the model you actually need.
- **Build a slim version inside Orion** on Supabase. It needs about six tables: `agents`, `issues`, `wakeup_requests`, `runs`, `approvals` and `cost_events`.

---

## Key source files (in `oss/paperclip`)

| Area | Path |
|---|---|
| Agent / task / run schema | `packages/db/src/schema/{agents,issues,agent_wakeup_requests,heartbeat_runs}.ts` |
| Heartbeat orchestration | `server/src/services/heartbeat.ts`, `server/src/services/heartbeat/` |
| Wake queue and dispatch order | `server/src/services/heartbeat/queue.ts`, `queued-run-dispatch-order.ts` |
| Atomic checkout | `server/src/services/issues.ts` (~L8140–8290) |
| Adapter contract | `packages/adapter-utils/src/types.ts` (`ServerAdapterModule`) |
| Claude adapter | `packages/adapters/claude-local/src/server/execute.ts` |
| Agent protocol skill | `skills/paperclip/SKILL.md` |
| Budgets | `server/src/services/budgets.ts`, `budget-enforcement-worker.ts` |
| Approvals | `server/src/services/approvals.ts` |
| Team templates | `packages/teams-catalog/catalog/bundled/` |
| Docs | `docs/start/architecture.md`, `docs/guides/agent-developer/heartbeat-protocol.md` |
