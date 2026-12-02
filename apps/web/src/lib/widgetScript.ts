/** The Scriptable (iOS) widget script, with the server URL and a widget key filled in. */
export function widgetScript(baseUrl: string, key: string): string {
  return `// Orion widget for Scriptable (https://scriptable.app). Read-only.
// Revoke this key any time in Orion: Firm -> Phone widget.
const BASE = ${JSON.stringify(baseUrl)};
const KEY = ${JSON.stringify(key)};

const C = {
  bg: new Color("#06140f"), card: new Color("#0f2e24"), text: new Color("#ecfdf5"),
  dim: new Color("#8fb3a5"), up: new Color("#34d399"), down: new Color("#f87171"), warn: new Color("#fbbf24"),
};
const inr = (v) => v == null ? "—" : (v < 0 ? "-" : v > 0 ? "+" : "") + "₹" +
  Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const pnlColor = (v) => v == null || v === 0 ? C.text : v > 0 ? C.up : C.down;
const hhmm = (iso) => iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false }) : "—";

async function load() {
  const req = new Request(BASE + "/api/widget");
  req.headers = { Authorization: "Bearer " + KEY };
  req.timeoutInterval = 15;
  const data = await req.loadJSON();
  if (req.response.statusCode !== 200) throw new Error(data.error || data.detail || "HTTP " + req.response.statusCode);
  return data;
}

function label(stack, text, size, color, weight) {
  const t = stack.addText(text);
  t.font = weight === "bold" ? Font.boldSystemFont(size) : weight === "mono" ? Font.boldMonospacedSystemFont(size) : Font.systemFont(size);
  t.textColor = color;
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.6;
  return t;
}

function header(w, d) {
  const row = w.addStack();
  row.centerAlignContent();
  label(row, "ORION", 11, C.up, "bold");
  row.addSpacer();
  const status = d.halted ? "HALTED" : !d.trading_enabled ? "OFF" : d.pending_approvals ? d.pending_approvals + " to approve" : "";
  if (status) label(row, status, 10, d.halted ? C.down : C.warn, "bold");
}

function block(stack, title, value, sub) {
  const s = stack.addStack();
  s.layoutVertically();
  label(s, title, 10, C.dim);
  label(s, inr(value), 20, pnlColor(value), "mono");
  if (sub) label(s, sub, 9, C.dim);
  return s;
}

async function build() {
  const w = new ListWidget();
  w.backgroundColor = C.bg;
  w.setPadding(12, 14, 12, 14);
  w.url = BASE;
  w.refreshAfterDate = new Date(Date.now() + 5 * 60 * 1000);
  let d;
  try {
    d = await load();
  } catch (e) {
    header(w, { halted: false, trading_enabled: true });
    w.addSpacer();
    label(w, "Can't reach Orion", 13, C.text, "bold");
    label(w, String(e.message || e).slice(0, 80), 10, C.dim);
    return w;
  }
  const family = config.widgetFamily || "medium";
  header(w, d);
  w.addSpacer(6);
  const p = d.paper;
  if (family === "small") {
    block(w, "Paper P&L today", p.day_pnl, p.open_positions + " open · " + p.trades_today + " trades");
    w.addSpacer(4);
    block(w, "Account P&L", d.account.day_pnl);
  } else {
    const row = w.addStack();
    const left = row.addStack();
    left.layoutVertically();
    block(left, "Paper P&L today", p.day_pnl, p.open_positions + " open · " + p.trades_today + " trades · " + p.decisions + " decisions");
    left.addSpacer(6);
    block(left, "Account P&L", d.account.day_pnl, d.account.balance != null ? "balance " + inr(d.account.balance).replace("+", "") : null);
    row.addSpacer();
    const right = row.addStack();
    right.layoutVertically();
    right.size = new Size(130, 0);
    label(right, d.positions.length ? "Open" : "No open positions", 10, C.dim);
    for (const pos of d.positions) {
      const r = right.addStack();
      label(r, pos.symbol.slice(0, 12), 10, C.text);
      r.addSpacer();
      label(r, inr(pos.pnl), 10, pnlColor(pos.pnl), "mono");
    }
  }
  w.addSpacer();
  label(w, "updated " + hhmm(d.as_of) + " · last scan " + hhmm(d.last_scan_at), 9, C.dim);
  return w;
}

const widget = await build();
if (config.runsInWidget) Script.setWidget(widget);
else await widget.presentMedium();
Script.complete();
`;
}
