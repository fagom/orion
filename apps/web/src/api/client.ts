import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

// ----------------------------------------------------------------- types ---

export type JsonSchema = {
  type?: string | string[];
  title?: string;
  description?: string;
  enum?: unknown[];
  anyOf?: JsonSchema[];
  items?: JsonSchema;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  default?: unknown;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  "x-orion-label"?: string;
  "x-orion-help"?: string;
  "x-orion-section"?: string;
  "x-orion-unit"?: string;
  "x-orion-step"?: number;
  "x-orion-widget"?: string;
  "x-orion-risk"?: "increase" | "decrease" | "enable";
  "x-orion-tunable"?: boolean;
};

export type ConfigKind = {
  kind: string;
  title: string;
  description: string;
  singleton: boolean;
  group: "firm" | "trading" | "setups" | "agents" | "system";
  schema: JsonSchema;
};

export type ConfigDoc<T = Record<string, unknown>> = {
  kind: string;
  key: string;
  version: number;
  data: T;
  updated_at: string;
  archived: boolean;
};

export type ConfigVersion = {
  version: number;
  data: Record<string, unknown>;
  author_type: "user" | "agent" | "system";
  author_id: string | null;
  note: string | null;
  created_at: string;
};

export type Activity = {
  id: number;
  at: string;
  actor_type: string;
  actor_id: string | null;
  action: string;
  entity_kind: string | null;
  entity_key: string | null;
  details: Record<string, unknown>;
};

export type AgentData = {
  name: string;
  title: string;
  role: string;
  reports_to: string | null;
  capabilities: string;
  enabled: boolean;
  provider: string;
  model: string;
  effort: string;
  instructions: string;
  llm_budget_monthly_usd: number;
  wake_sources: string[];
};

export type FieldError = { loc: (string | number)[]; msg: string; type: string };

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public body: Record<string, unknown> = {},
  ) {
    super(message);
  }
  get fieldErrors(): FieldError[] {
    return (this.body.fields as FieldError[] | undefined) ?? [];
  }
}

// ----------------------------------------------------------------- fetch ---

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  const body = await res.json().catch(() => ({}));
  if (res.status === 401 && !path.startsWith("/auth/")) {
    window.dispatchEvent(new Event("orion:signed-out"));  // the AuthGate shows the sign-in screen
  }
  if (!res.ok) {
    const detail = Array.isArray(body.detail) ? (body.detail[0]?.msg as string) : (body.detail as string);
    const message = (body.error as string) ?? detail ?? `Request failed (${res.status})`;
    throw new ApiError(res.status, message, body);
  }
  return body as T;
}

// ----------------------------------------------------------------- hooks ---

export const keys = {
  kinds: ["config", "kinds"] as const,
  list: (kind: string) => ["config", kind, "list"] as const,
  doc: (kind: string, key: string) => ["config", kind, key] as const,
  versions: (kind: string, key: string) => ["config", kind, key, "versions"] as const,
  activity: (kind?: string, key?: string) => ["activity", kind ?? "*", key ?? "*"] as const,
};

export function useKinds() {
  return useQuery({ queryKey: keys.kinds, queryFn: () => request<ConfigKind[]>("/config/kinds"), staleTime: Infinity });
}

export function useKind(kind: string) {
  const q = useKinds();
  return { ...q, data: q.data?.find((k) => k.kind === kind) };
}

export function useConfigList<T = Record<string, unknown>>(kind: string, includeArchived = false) {
  return useQuery({
    queryKey: [...keys.list(kind), includeArchived],
    queryFn: () => request<ConfigDoc<T>[]>(`/config/${kind}?include_archived=${includeArchived}`),
  });
}

export function useConfig<T = Record<string, unknown>>(kind: string, key = "default") {
  return useQuery({
    queryKey: keys.doc(kind, key),
    queryFn: () => request<ConfigDoc<T>>(`/config/${kind}/${key}`),
  });
}

export function useVersions(kind: string, key: string) {
  return useQuery({
    queryKey: keys.versions(kind, key),
    queryFn: () => request<ConfigVersion[]>(`/config/${kind}/${key}/versions`),
  });
}

export function useActivity(opts: { kind?: string; key?: string; limit?: number } = {}) {
  const params = new URLSearchParams({ limit: String(opts.limit ?? 50) });
  if (opts.kind) params.set("kind", opts.kind);
  if (opts.key) params.set("key", opts.key);
  return useQuery({
    queryKey: [...keys.activity(opts.kind, opts.key), opts.limit],
    queryFn: () => request<Activity[]>(`/activity?${params}`),
    refetchInterval: 15_000,
  });
}

function useInvalidateConfig() {
  const qc = useQueryClient();
  return (kind: string) => {
    void qc.invalidateQueries({ queryKey: ["config", kind] });
    void qc.invalidateQueries({ queryKey: ["activity"] });
  };
}

export function useSaveConfig(kind: string, key: string) {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (v: { data: Record<string, unknown>; base_version: number; note?: string }) =>
      request<ConfigDoc>(`/config/${kind}/${key}`, { method: "PUT", body: JSON.stringify(v) }),
    onSuccess: () => invalidate(kind),
  });
}

export function useRestoreConfig(kind: string, key: string) {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (v: { version: number; base_version: number }) =>
      request<ConfigDoc>(`/config/${kind}/${key}/restore`, { method: "POST", body: JSON.stringify(v) }),
    onSuccess: () => invalidate(kind),
  });
}

export function useCreateConfig(kind: string) {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (v: { key: string; data: Record<string, unknown>; note?: string }) =>
      request<ConfigDoc>(`/config/${kind}`, { method: "POST", body: JSON.stringify(v) }),
    onSuccess: () => invalidate(kind),
  });
}

export function useArchiveConfig(kind: string, key: string) {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (archived: boolean) =>
      request<ConfigDoc>(`/config/${kind}/${key}/archive`, { method: "POST", body: JSON.stringify({ archived }) }),
    onSuccess: () => invalidate(kind),
  });
}

export async function searchSymbols(q: string, exchange?: string) {
  const params = new URLSearchParams({ q });
  if (exchange) params.set("exchange", exchange);
  return request<{ symbol: string; exchange: string; name: string | null }[]>(`/market/search?${params}`);
}

// ------------------------------------------------------------ trading ---

export type DecisionStatus = "proposed" | "reviewing" | "vetoed" | "blocked" | "filled" | "error" | "expired";

export type DecisionRow = {
  id: string;
  created_at: string;
  session_date: string;
  desk_key: string;
  symbol: string;
  exchange: string;
  side: "BUY" | "SELL";
  setup: string;
  score: number;
  entry: number;
  stop: number;
  target: number;
  proposed_qty: number;
  final_qty: number | null;
  status: DecisionStatus;
  review_mode: string | null;
  net_pnl: number | null;
  exit_reason: string | null;
  closed_at: string | null;
  instrument?: "equity" | "futures" | "options";
  multiplier?: number;
};

export type ReviewStep = {
  agent_key: string | null;
  purpose: string;
  outcome: string;
  multiplier: number;
  note: string;
  run_id: string | null;
};

export type AgentRun = {
  id: string;
  created_at: string;
  decision_id?: string | null;
  agent_key: string;
  agent_version: number;
  role?: string;
  purpose: string;
  status: "running" | "succeeded" | "failed" | "skipped";
  provider?: string | null;
  model: string | null;
  latency_ms: number | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens?: number;
  cost_usd: number;
  verdict: Record<string, unknown> | null;
  error: string | null;
  symbol?: string | null;
  side?: string | null;
  setup?: string | null;
};

export type Position = {
  id: string;
  desk_key: string;
  decision_id: string | null;
  symbol: string;
  exchange: string;
  side: "BUY" | "SELL";
  qty: number;
  entry_price: number;
  stop: number;
  /** The stop the trade opened with (1R); `stop` moves to breakeven and then trails. */
  initial_stop: number | null;
  /** Best price reached since entry (highest for a buy, lowest for a sell). */
  best_price: number | null;
  target: number;
  opened_at: string;
  closed_at: string | null;
  exit_price: number | null;
  exit_reason: string | null;
  gross_pnl: number | null;
  charges: number | null;
  net_pnl: number | null;
  last_price: number | null;
  last_price_at: string | null;
  instrument: "equity" | "futures" | "options";
  underlying: string | null;
  multiplier: number;
};

export type DecisionDetail = DecisionRow & {
  bar_ts: string;
  score_parts: Record<string, number>;
  features: Record<string, unknown>;
  review: { approved?: boolean; multiplier?: number; mode?: string; steps?: ReviewStep[] };
  gate: { action: string; qty: number; reasons: string[]; checks: Record<string, boolean> } | null;
  config_versions: Record<string, number>;
  scan_run_id: string | null;
  position_id: string | null;
  agent_runs: AgentRun[];
  position: Position | null;
  partials: Position[];
};

export type FirmStatus = {
  session_date: string;
  trading_enabled: boolean;
  capital_inr: number;
  day_pnl: number;
  realized_pnl: number;
  open_positions: number;
  trades_today: number;
  month_llm_usd: number;
  llm_budget_usd: number;
  last_scan_at: string | null;
  decisions: number;
  filled: number;
  vetoed: number;
  blocked: number;
};

export type ScanRun = {
  id: string;
  mode: string;
  desk_key: string;
  bar_ts: string | null;
  started_at: string;
  finished_at: string | null;
  symbols: number;
  candidates: number;
  error: string | null;
  has_trace?: boolean;
};

export type TraceStep = {
  ms: number;
  kind: "context" | "fetch" | "regime" | "setup" | "filter" | "score" | "decision" | "error";
  outcome: string;
  text: string;
  symbol?: string;
  setup?: string;
  decision_id?: string;
  data?: Record<string, unknown>;
};

export type ScanDecision = {
  id: string;
  created_at: string;
  symbol: string;
  underlying: string | null;
  instrument: string | null;
  side: string;
  setup: string;
  score: number;
  status: DecisionStatus;
  review: { steps?: ReviewStep[]; mode?: string } | null;
  gate: { action: string; qty: number; reasons: string[]; checks: Record<string, boolean> } | null;
  final_qty: number | null;
  entry: number;
  stop: number;
  target: number;
  index_side: string | null;
  agent_runs: AgentRun[];
};

export type ScanDetail = ScanRun & {
  desk_name: string;
  trace: TraceStep[];
  summary: string[];
  decisions: ScanDecision[];
  prev_id: string | null;
  next_id: string | null;
};

export type Costs = {
  month_start: string;
  month_total_usd: number;
  by_agent: {
    agent_key: string;
    model: string;
    runs: number;
    cost_usd: number;
    input_tokens: number;
    output_tokens: number;
    failed: number;
  }[];
  daily: { day: string; cost_usd: number; runs: number }[];
};

export type DailyCharts = {
  since: string;
  days: number;
  decisions: { day: string; status: DecisionStatus; n: number }[];
  pnl: { day: string; net_pnl: number; wins: number; closed: number }[];
};

const LIVE = 10_000;

export function useFirmStatus() {
  return useQuery({ queryKey: ["firm", "status"], queryFn: () => request<FirmStatus>("/firm/status"), refetchInterval: LIVE });
}

export function useDecisions(day?: string) {
  const qs = day ? `?day=${day}` : "";
  return useQuery({
    queryKey: ["decisions", day ?? "all"],
    queryFn: () => request<DecisionRow[]>(`/decisions${qs}`),
    refetchInterval: LIVE,
  });
}

export function useDecision(id: string) {
  return useQuery({ queryKey: ["decision", id], queryFn: () => request<DecisionDetail>(`/decisions/${id}`) });
}

export function usePositions(status: "open" | "closed" | "all", day?: string) {
  const qs = new URLSearchParams({ status });
  if (day) qs.set("day", day);
  return useQuery({
    queryKey: ["positions", status, day ?? "all"],
    queryFn: () => request<Position[]>(`/positions?${qs}`),
    refetchInterval: status === "open" ? 5_000 : LIVE,
  });
}

export function useAgentRuns(agent?: string) {
  const qs = agent ? `?agent=${agent}` : "";
  return useQuery({ queryKey: ["agent-runs", agent ?? "*"], queryFn: () => request<AgentRun[]>(`/agent-runs${qs}`) });
}

export function useScan(id: string) {
  return useQuery({ queryKey: ["scan", id], queryFn: () => request<ScanDetail>(`/scans/${id}`), enabled: !!id });
}

export function useScans() {
  return useQuery({ queryKey: ["scans"], queryFn: () => request<ScanRun[]>("/scans"), refetchInterval: LIVE });
}

export function useCosts() {
  return useQuery({ queryKey: ["costs"], queryFn: () => request<Costs>("/costs"), refetchInterval: 30_000 });
}

export function useDailyCharts(days = 14) {
  return useQuery({ queryKey: ["charts", days], queryFn: () => request<DailyCharts>(`/charts/daily?days=${days}`) });
}

export function useScanNow(desk: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      request<{ symbols: number; candidates: number; decisions: string[]; errors: string[] }>(`/desks/${desk}/scan`, {
        method: "POST",
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["decisions"] });
      void qc.invalidateQueries({ queryKey: ["positions"] });
      void qc.invalidateQueries({ queryKey: ["firm"] });
      void qc.invalidateQueries({ queryKey: ["scans"] });
    },
  });
}

export type RecorderRun = {
  id: string;
  kind: "eod" | "chain";
  started_at: string;
  finished_at: string | null;
  contracts: number;
  bars: number;
  snapshots: number;
  errors: number;
  first_error: string | null;
  /** The run's errors grouped by cause, e.g. "Broker login invalid … (20 of 20 calls)". */
  cause: string | null;
};

export function useRecorderRuns() {
  return useQuery({ queryKey: ["recorder-runs"], queryFn: () => request<RecorderRun[]>("/recorder-runs"), refetchInterval: 30_000 });
}

// ------------------------------------------------------------ account ---

export type AccountState = {
  snapshot: {
    taken_at: string;
    available_cash: number | null;
    collateral: number | null;
    utilised: number | null;
    broker_day_pnl: number | null;
    paper_day_pnl: number;
    broker_error: string | null;
  } | null;
  balance: number | null;
  loss_limit_inr: number | null;
  paper_capital_inr: number;
  paper_loss_limit_inr: number | null;
  guard: { enabled: boolean; watch_broker_pnl: boolean; watch_paper_pnl: boolean; flatten_on_halt: boolean };
  halt: { session_date: string; halted_at: string; source: string; reason: string; flattened: number;
          resumed_at: string | null; resumed_by: string | null } | null;
  halted: boolean;
};

export type RunnerState = {
  embedded: boolean;
  running: boolean | null;
  last_step_at?: string | null;
  last_error?: string | null;
  live_desks?: string[];
  db: { last_scan_at: string | null; last_guard_at: string | null; last_record_at: string | null };
};

export function useAccount() {
  return useQuery({ queryKey: ["account"], queryFn: () => request<AccountState>("/account"), refetchInterval: 10_000 });
}

export function useRunner() {
  return useQuery({ queryKey: ["runner"], queryFn: () => request<RunnerState>("/runner"), refetchInterval: 10_000 });
}

export function useResumeTrading() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request<{ resumed: boolean }>("/account/resume", { method: "POST" }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["account"] });
      void qc.invalidateQueries({ queryKey: ["activity"] });
    },
  });
}

// ------------------------------------------------------------ live status ---

export type DeskStatus = {
  desk_key: string;
  name: string;
  instrument: "equity" | "futures" | "options";
  enabled: boolean;
  timeframe: string;
  session_open: string;
  session_close: string;
  last_entry: string;
  square_off: string;
  trading_day: boolean;
  in_session: boolean;
  entries_open: boolean;
  next_scan_at: string | null;
  watchlist: string[];
  analyst_agent: string | null;
  scans_today: number;
  candidates_today: number;
  decisions_today: number;
  filled_today: number;
  last_scan_at: string | null;
  doing: string | null;
  /** Desks run outside the Indian engine (the crypto desk): their own page instead of /desks/:key. */
  external?: boolean;
  page?: string;
};

export type AgentStatusValue = "working" | "on_duty" | "scheduled" | "off_duty" | "unassigned" | "disabled";

export type AgentStatus = {
  key: string;
  name: string;
  title: string;
  role: string;
  model: string;
  status: AgentStatusValue;
  doing: { doing: string; since: string } | null;
  duty: string;
  desks: string[];
  next: string | null;
  note: string;
  runs_today: number;
  cost_today: number;
  last_run: { created_at: string; purpose: string; status: string; action: string | null; decision_id: string | null; symbol: string | null } | null;
};

export function useDesksStatus() {
  return useQuery({ queryKey: ["desks-status"], queryFn: () => request<DeskStatus[]>("/desks/status"), refetchInterval: 5_000 });
}

export function useAgentsStatus() {
  return useQuery({ queryKey: ["agents-status"], queryFn: () => request<AgentStatus[]>("/agents/status"), refetchInterval: 3_000 });
}

// ---------------------------------------------------------------- journal ---

export type JournalEntry = {
  id: string;
  created_at: string;
  grade: "good" | "acceptable" | "poor";
  summary: string;
  entry_timing: string;
  exit_timing: string;
  lesson: string;
  tags: string[];
  decision_id: string | null;
  position_id: string;
  desk_key: string;
  symbol: string;
  underlying: string | null;
  instrument: string;
  side: string;
  qty: number;
  entry_price: number;
  exit_price: number;
  exit_reason: string;
  opened_at: string;
  closed_at: string;
  net_pnl: number;
  setup: string | null;
  score: number | null;
};

export type JournalStats = {
  pending: number;
  by_desk_setup: { desk_key: string; setup: string; trades: number; wins: number; net: number; charges: number;
                   avg_win: number; avg_loss: number; expectancy: number; journaled: number }[];
};

export function useJournal() {
  return useQuery({ queryKey: ["journal"], queryFn: () => request<JournalEntry[]>("/journal"), refetchInterval: 30_000 });
}

export function useJournalStats() {
  return useQuery({ queryKey: ["journal-stats"], queryFn: () => request<JournalStats>("/journal/stats"), refetchInterval: 30_000 });
}

export function useRunJournal() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request<{ written: number; failed: number; skipped_reason: string | null }>("/journal/run", { method: "POST" }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["journal"] });
      void qc.invalidateQueries({ queryKey: ["journal-stats"] });
    },
  });
}

// ---------------------------------------------------------------- broker ---

export type BrokerHolding = { symbol: string; exchange: string; product: string; quantity: number; pnl: number; pnlpercent: number };
export type BrokerPosition = { symbol: string; exchange: string; product: string; quantity: string; average_price: string; ltp: string; pnl: string };

export function useBrokerHoldings() {
  return useQuery({
    queryKey: ["broker-holdings"],
    queryFn: () => request<{ holdings: BrokerHolding[]; statistics: Record<string, number> }>("/broker/holdings"),
    refetchInterval: 60_000,
    retry: 0,
  });
}

export function useBrokerPositions() {
  return useQuery({ queryKey: ["broker-positions"], queryFn: () => request<BrokerPosition[]>("/broker/positions"), refetchInterval: 30_000, retry: 0 });
}

// -------------------------------------------------------------- long-term ---

export type LtHolding = {
  symbol: string; qty: number; avg_cost: number; last_price: number; last_price_at: string | null; opened_at: string;
  conviction: number | null; thesis: string | null; invalidation: string | null;
  value: number; weight_pct: number; pnl: number; pnl_pct: number; sector: string;
};

export type LtBook = {
  capital: number; cash: number; invested: number; value: number; book_value: number; pnl: number; pnl_pct: number;
  charges: number; holdings: LtHolding[];
};

export type LtOrder = {
  id: string; created_at: string; run_id: string | null; symbol: string; side: "BUY" | "SELL"; qty: number;
  est_price: number; notional: number; target_weight_pct: number | null; action: string; reason: string;
  status: "pending_approval" | "approved" | "rejected" | "filled" | "cancelled"; approval_required: boolean;
  decided_at: string | null; decided_by: string | null; fill_price: number | null; filled_at: string | null;
  charges: number | null;
};

export type LtRun = {
  id: string; started_at: string; finished_at: string | null; trigger: string; status: "running" | "succeeded" | "failed";
  screened: number; shortlisted: number; orders: number; pm_summary: string | null; mode: string; error: string | null;
};

export type LtScreenRow = {
  symbol: string; rank: number | null; score: number | null; eligible: boolean; shortlisted: boolean;
  metrics: Record<string, number | boolean | string | null>;
};

export type LtThesis = { symbol: string; conviction: number; thesis: string; risks: string[]; invalidation: string };

export type LtRunDetail = LtRun & { screen: LtScreenRow[]; theses: LtThesis[]; orders: LtOrder[] };

export function useLtBook() {
  return useQuery({ queryKey: ["lt", "book"], queryFn: () => request<LtBook>("/longterm/book"), refetchInterval: 30_000 });
}

export function useLtRuns() {
  return useQuery({ queryKey: ["lt", "runs"], queryFn: () => request<LtRun[]>("/longterm/runs"), refetchInterval: 10_000 });
}

export function useLtRun(id: string | undefined) {
  return useQuery({
    queryKey: ["lt", "run", id],
    queryFn: () => request<LtRunDetail>(`/longterm/runs/${id}`),
    enabled: !!id,
    refetchInterval: 15_000,
  });
}

export function useLtOrders(status?: LtOrder["status"]) {
  const qs = status ? `?status=${status}` : "";
  return useQuery({ queryKey: ["lt", "orders", status ?? "all"], queryFn: () => request<LtOrder[]>(`/longterm/orders${qs}`), refetchInterval: 10_000 });
}

export function useDecideOrder() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { id: string; approve: boolean }) =>
      request<{ status: string }>(`/longterm/orders/${v.id}/${v.approve ? "approve" : "reject"}`, { method: "POST" }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["lt"] });
      void qc.invalidateQueries({ queryKey: ["activity"] });
    },
  });
}

// --------------------------------------------------------- strategy research ---

export type ReplayPart = { sessions: number; trades: number; net: number; per_trade: number; win_rate: number; max_drawdown: number };
type ReplaySide = { early: ReplayPart; late: ReplayPart; all: ReplayPart };

export type Proposal = {
  id: string; run_id: string; created_at: string; desk_key: string; title: string; rationale: string;
  changes: Record<string, number | boolean | null>;
  /** Empty when the proposal could not be tested. */
  test: {
    from?: string | null; to?: string | null; split?: string | null; current?: ReplaySide; changed?: ReplaySide;
    t_stat?: number; enough_trades?: boolean; passed?: boolean; checks?: { label: string; ok: boolean }[];
  };
  status: "invalid" | "not_enough_trades" | "failed_test" | "pending_approval" | "approved" | "rejected" | "expired";
  status_reason: string | null;
};

export type ResearchRun = {
  id: string; started_at: string; finished_at: string | null; trigger: "schedule" | "manual";
  status: "running" | "succeeded" | "skipped" | "failed"; summary: string | null;
  evidence: Record<string, { sessions: number; left_out: string[]; early: ReplayPart }>;
  proposals: Proposal[];
};

export function useResearch() {
  return useQuery({
    queryKey: ["research"], queryFn: () => request<{ runs: ResearchRun[]; next: string; running: boolean }>("/research"),
    refetchInterval: 10_000,
  });
}

export function usePendingProposals() {
  return useQuery({ queryKey: ["research", "pending"], queryFn: () => request<Proposal[]>("/research/pending"), refetchInterval: 30_000 });
}

export function useRunResearch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request<{ started: boolean }>("/research/run", { method: "POST" }),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["research"] }),
  });
}

export function useDecideProposal() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { id: string; approve: boolean }) =>
      request<{ status: string }>(`/research/proposals/${v.id}/${v.approve ? "approve" : "reject"}`, { method: "POST" }),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["research"] });
      void qc.invalidateQueries({ queryKey: ["config"] });
      void qc.invalidateQueries({ queryKey: ["activity"] });
    },
  });
}

export function useRebalanceNow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request<{ started: boolean }>("/longterm/run", { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["lt"] }),
  });
}

export type ChainSummary = {
  underlying: string; exchange: string; expiry: string; taken_at: string; underlying_ltp: number; atm_strike: number;
  strikes: number; pcr_oi: number | null; max_call_oi_strike: number | null; max_put_oi_strike: number | null;
  atm_ce_iv: number | null; atm_pe_iv: number | null; atm_ce_ltp: number | null; atm_pe_ltp: number | null;
};

export function useLatestChains() {
  return useQuery({
    queryKey: ["chains", "latest"],
    queryFn: () => request<{ chains: ChainSummary[]; snapshots_today: number }>("/chains/latest"),
    refetchInterval: 30_000,
  });
}

// ------------------------------------------------------------------ auth ---

export type AuthUser = { username: string; email: string };
export type AuthStatus = { enabled: boolean; needs_setup: boolean; user: AuthUser | null };

export function useAuthStatus() {
  return useQuery({ queryKey: ["auth"], queryFn: () => request<AuthStatus>("/auth/status"), staleTime: 60_000, retry: false });
}

export function useAuthAction<B>(path: "/auth/login" | "/auth/setup" | "/auth/logout") {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: B) => request<{ ok: boolean }>(path, { method: "POST", body: JSON.stringify(body ?? {}) }),
    onSuccess: () => {
      if (path === "/auth/logout") qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "auth" });
      void qc.invalidateQueries();
    },
  });
}

// ---------------------------------------------------------------- widget ---

export type WidgetKey = { id: string; name: string; prefix: string; created_at: string; last_used_at: string | null };

export function useWidgetKeys() {
  return useQuery({ queryKey: ["widget-keys"], queryFn: () => request<WidgetKey[]>("/widget-keys") });
}

export function useCreateWidgetKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      request<WidgetKey & { key: string }>("/widget-keys", { method: "POST", body: JSON.stringify({ name }) }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["widget-keys"] }),
  });
}

export function useRevokeWidgetKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<{ ok: boolean }>(`/widget-keys/${id}`, { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["widget-keys"] }),
  });
}

// ------------------------------------------------------------------ push ---

export type PushDevice = { id: string; label: string | null; created_at: string; last_sent_at: string | null;
  failures: number; endpoint: string };

export function usePushDevices() {
  return useQuery({ queryKey: ["push-devices"], queryFn: () => request<PushDevice[]>("/push/devices") });
}

export function usePushAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { path: string; method?: string; body?: unknown }) =>
      request<Record<string, unknown>>(`/push/${v.path}`, {
        method: v.method ?? "POST", body: v.body === undefined ? undefined : JSON.stringify(v.body),
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["push-devices"] }),
  });
}

// ------------------------------------------------------------------- live ---

export type LiveEventKind = "scan" | "proposal" | "agent" | "gate" | "fill" | "exit";

export type LiveEvent = {
  id: string;
  at: string;
  kind: LiveEventKind;
  actor: string;
  actor_name: string;
  desk?: string | null;
  decision_id?: string | null;
  symbol?: string | null;
  purpose?: string;
  outcome: string;
  title: string;
  text?: string | null;
  items?: string[];
  risks?: string[];
  value?: number;
  meta?: { model?: string; latency_ms?: number; cost_usd?: number; confidence?: number | null };
  scan_id?: string;
};

export type Station = "scanner" | "strategist" | "analyst" | "cio" | "gate" | "fill";

export type Journey = {
  id: string;
  at: string;
  desk: string;
  symbol: string;
  underlying?: string | null;
  side: string;
  setup: string;
  instrument?: string | null;
  status: string;
  result: "filled" | "vetoed" | "blocked" | "pending" | "error" | "expired";
  stations: { station: Station; outcome?: string | null; note?: string | null; agent_key?: string | null }[];
  end: Station;
};

export type LiveData = { now: string; events: LiveEvent[]; journeys: Journey[]; stations: Station[] };

/** hours = 0 means today (since midnight IST). */
export function useLive(hours = 0) {
  return useQuery({
    queryKey: ["live", hours],
    queryFn: () => request<LiveData>(`/live?hours=${hours}`),
    refetchInterval: 3_000,
  });
}

// ------------------------------------------------------------ index trend desk
export type TrdPosition = {
  id: string; trade_id: string; signal_date: string; symbol: string; option_symbol: string; expiry: string;
  strike: number; lot: number; lots: number; qty: number; status: "open" | "closed"; entry_price: number;
  entry_at: string; entry_spot: number | null; last_price: number | null; last_at: string | null;
  exit_price: number | null; exit_at: string | null; exit_reason: string | null; gross_pnl: number | null;
  charges: number | null; net_pnl: number | null;
};
export type TrdBook = {
  capital: number; stake: number; cash: number; equity: number; realised: number; unrealised: number;
  charges: number; trades: number; wins: number; open: TrdPosition[]; closed: TrdPosition[];
};
export type TrdSignal = {
  id: string; trade_date: string; symbol: string; action: "enter" | "exit"; reason: string | null;
  close: number | null; status: "pending" | "filled" | "done" | "skipped" | "expired"; status_reason: string | null;
};
export type TrdState = {
  symbol: string; day: string; close: number; ema_fast: number; ema_slow: number; atr_pct: number; up: boolean;
  crossed_up: boolean; in_trade_since: string | null; best: number | null; trail: number | null; exit: boolean;
  exit_reason: string | null;
};
export type TrdRun = {
  id: string; started_at: string; finished_at: string | null; trade_date: string; trigger: string;
  status: "running" | "succeeded" | "failed" | "no_data"; signals: number; states: Record<string, TrdState>;
  notes: string[]; error: string | null;
};

export function useTrdBook() {
  return useQuery({ queryKey: ["trd", "book"], queryFn: () => request<TrdBook>("/trend/book"), refetchInterval: 30_000 });
}
export function useTrdSignals() {
  return useQuery({ queryKey: ["trd", "signals"], queryFn: () => request<TrdSignal[]>("/trend/signals"), refetchInterval: 30_000 });
}
export function useTrdRuns() {
  return useQuery({ queryKey: ["trd", "runs"], queryFn: () => request<TrdRun[]>("/trend/runs"), refetchInterval: 15_000 });
}
export function useTrdEvaluateNow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request<{ started: boolean; day: string }>("/trend/evaluate", { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["trd"] }),
  });
}

// ------------------------------------------------------------ crypto desk
export type CrPosition = {
  id: string; strategy: string; symbol: string; side: "BUY" | "SELL"; qty: number; status: "open" | "closed";
  entry_price: number; entry_at: string; initial_stop: number; stop: number; last_price: number | null;
  last_at: string | null; exit_price: number | null; exit_at: string | null; exit_reason: string | null;
  gross_pnl: number | null; fees: number | null; net_pnl: number | null; unrealized?: number;
  /** Perpetual funding booked so far, in USDT: negative when the position paid. */
  funding: number;
};
export type CrRule = {
  strategy: string; capital: number; realized: number; unrealized: number; equity: number; trades: number;
  wins: number; fees: number; funding: number; open: number;
};
export type CrBook = {
  rules: CrRule[]; open: CrPosition[]; closed: CrPosition[]; configured: boolean; enabled: boolean; timeframe: string;
};
export type CrSignal = {
  id: string; bar_ts: string; symbol: string; strategy: string; action: "enter" | "exit"; side: "BUY" | "SELL";
  reason: string | null; close: number | null; stop: number | null;
  status: "pending" | "filled" | "done" | "skipped" | "vetoed" | "failed"; status_reason: string | null;
  review: { mode?: string; outcome?: string; note?: string; agent_key?: string };
};
export type CrState = {
  strategy: string; bar_ts: string; close: number; atr: number; entry: "BUY" | "SELL" | null; exit_long: boolean;
  exit_short: boolean; stop: number | null; detail: Record<string, number>;
};
export type CrRun = {
  id: string; started_at: string; finished_at: string | null; bar_ts: string; trigger: string;
  status: "running" | "succeeded" | "failed" | "no_data"; signals: number; states: Record<string, CrState>;
  notes: string[]; error: string | null;
};

export function useCrBook() {
  return useQuery({ queryKey: ["cr", "book"], queryFn: () => request<CrBook>("/crypto/book"), refetchInterval: 30_000 });
}
export function useCrSignals() {
  return useQuery({ queryKey: ["cr", "signals"], queryFn: () => request<CrSignal[]>("/crypto/signals"), refetchInterval: 30_000 });
}
export function useCrRuns() {
  return useQuery({ queryKey: ["cr", "runs"], queryFn: () => request<CrRun[]>("/crypto/runs"), refetchInterval: 15_000 });
}
export function useCrEvaluateNow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request<{ started: boolean }>("/crypto/evaluate", { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["cr"] }),
  });
}

// ------------------------------------------------------------ post-results desk
export type SwPosition = {
  id: string; symbol: string; option_symbol: string; side: "CE" | "PE"; expiry: string; strike: number; lot: number;
  lots: number; qty: number; status: "open" | "closed"; entry_price: number; entry_at: string; exit_due: string;
  last_price: number | null; last_at: string | null; exit_price: number | null; exit_at: string | null;
  exit_reason: string | null; gross_pnl: number | null; charges: number | null; net_pnl: number | null;
};
export type SwBook = {
  capital: number; cash: number; equity: number; realised: number; unrealised: number; charges: number;
  trades: number; wins: number; open: SwPosition[]; closed: SwPosition[];
};
export type SwSignal = {
  id: string; trade_date: string; symbol: string; side: "CE" | "PE"; option_symbol: string; ref_price: number;
  z: number; iv_before: number | null; iv_after: number | null; liq_rank: number | null; lot: number | null;
  status: "pending" | "filled" | "skipped" | "expired"; status_reason: string | null;
};
export type SwRun = {
  id: string; started_at: string; finished_at: string | null; trade_date: string; trigger: string;
  status: "running" | "succeeded" | "failed" | "no_data"; stocks: number; signals: number; notes: string[];
  error: string | null;
};

export function useSwBook() {
  return useQuery({ queryKey: ["sw", "book"], queryFn: () => request<SwBook>("/swing/book"), refetchInterval: 30_000 });
}
export function useSwSignals() {
  return useQuery({ queryKey: ["sw", "signals"], queryFn: () => request<SwSignal[]>("/swing/signals"), refetchInterval: 30_000 });
}
export function useSwRuns() {
  return useQuery({ queryKey: ["sw", "runs"], queryFn: () => request<SwRun[]>("/swing/runs"), refetchInterval: 15_000 });
}
export function useSwScanNow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request<{ started: boolean; day: string }>("/swing/scan", { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["sw"] }),
  });
}

export type ExpiryRow = {
  underlying: string;
  exchange: "NFO" | "BFO" | "MCX";
  instrument: "fut" | "opt";
  expiry: string;
  days_to_expiry: number;
  kind: "weekly" | "monthly";
};
export function useExpiries(from: string, to: string) {
  return useQuery({
    queryKey: ["expiries", from, to],
    queryFn: () => request<{ as_of: string; rows: ExpiryRow[] }>(`/expiries?from=${from}&to=${to}`),
    staleTime: 5 * 60_000,
  });
}

// ------------------------------------------------------------- charts ---

export type ChartInstrument = {
  symbol: string;
  exchange: string;
  group: string;
  label: string;
  underlying: string;
  followed_by: string[];
};
export type ChartBar = { timestamp: number; open: number; high: number; low: number; close: number; volume: number };
export type ChartBarsPage = { symbol: string; exchange: string; interval: string; source: string; more: boolean; bars: ChartBar[] };
export type ChartQuote = {
  symbol: string;
  exchange: string;
  at: string;
  ltp: number | null;
  open: number | null;
  high: number | null;
  low: number | null;
  prev_close: number | null;
  volume: number | null;
  streamed?: boolean;
};
export type ChartTrade = {
  id: string;
  source: "intraday" | "trend" | "crypto";
  desk_key: string;
  strategy?: string;
  symbol: string;
  side: "BUY" | "SELL";
  qty: number;
  entry_price: number;
  exit_price: number | null;
  stop: number | null;
  target: number | null;
  opened_at: string;
  closed_at: string | null;
  exit_reason: string | null;
  net_pnl: number | null;
  instrument: string;
  on_chart: boolean;
  setup?: string | null;
  index_side?: string | null;
  index_entry?: number | null;
  index_stop?: number | null;
  index_target?: number | null;
  entry_spot?: number | null;
};

export function useChartInstruments() {
  return useQuery({
    queryKey: ["chart", "instruments"],
    queryFn: () => request<ChartInstrument[]>("/chart/instruments"),
    staleTime: 10 * 60_000,
  });
}

export function fetchChartBars(symbol: string, exchange: string, interval: string, before?: number) {
  const params = new URLSearchParams({ symbol, exchange, interval });
  if (before) params.set("before", String(before));
  return request<ChartBarsPage>(`/chart/bars?${params}`);
}

export function fetchChartQuote(symbol: string, exchange: string) {
  return request<ChartQuote>(`/chart/quote?${new URLSearchParams({ symbol, exchange })}`);
}

export function useChartTrades(symbol: string, exchange: string, underlying: string, enabled: boolean) {
  return useQuery({
    queryKey: ["chart", "trades", symbol, exchange, underlying],
    queryFn: () =>
      request<ChartTrade[]>(`/chart/trades?${new URLSearchParams({ symbol, exchange, underlying, days: "365" })}`),
    enabled,
    refetchInterval: 30_000,
  });
}
