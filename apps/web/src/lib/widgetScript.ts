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

function title(w, text) {
  w.addSpacer(5);
  label(w, text.toUpperCase(), 8, C.dim, "bold");
  w.addSpacer(2);
}

// One line: left text, right-aligned P&L.
function row(w, left, value, extra) {
  const r = w.addStack();
  r.centerAlignContent();
  label(r, left, 10, C.text);
  r.addSpacer();
  if (extra) { label(r, extra, 9, C.dim); r.addSpacer(6); }
  label(r, inr(value), 10, pnlColor(value), "mono");
}

function sparkline(w, curve, width, height) {
  if (!curve || curve.length < 2) return;
  const vals = [0, ...curve.map((p) => p[1])];
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const ctx = new DrawContext();
  ctx.size = new Size(width, height);
  ctx.opaque = false;
  ctx.respectScreenScale = true;
  const y = (v) => height - 2 - ((v - lo) / span) * (height - 4);
  const zero = new Path();
  zero.move(new Point(0, y(0)));
  zero.addLine(new Point(width, y(0)));
  ctx.addPath(zero);
  ctx.setStrokeColor(C.card);
  ctx.setLineWidth(1);
  ctx.strokePath();
  const line = new Path();
  vals.forEach((v, i) => {
    const pt = new Point((i / (vals.length - 1)) * width, y(v));
    if (i === 0) line.move(pt); else line.addLine(pt);
  });
  ctx.addPath(line);
  ctx.setStrokeColor(pnlColor(vals[vals.length - 1]));
  ctx.setLineWidth(2);
  ctx.strokePath();
  const img = w.addImage(ctx.getImage());
  img.imageSize = new Size(width, height);
}

const AGENT_DOT = { working: "#34d399", on_duty: "#34d399", scheduled: "#60a5fa" };
const STATE = (s) => s === "live" ? C.up : s === "managing" ? C.warn : C.dim;

function desks(w, list) {
  for (const d of list || []) {
    const r = w.addStack();
    r.centerAlignContent();
    label(r, d.name, 10, C.text);
    r.addSpacer(5);
    label(r, d.state, 9, STATE(d.state));
    r.addSpacer();
    label(r, d.trades + (d.open ? " · " + d.open + " open" : "") + "  ", 9, C.dim);
    label(r, inr(d.pnl), 10, pnlColor(d.pnl), "mono");
  }
}

function agents(w, list) {
  const items = list || [];
  for (let i = 0; i < items.length; i += 2) {
    const r = w.addStack();
    for (const a of items.slice(i, i + 2)) {
      const cell = r.addStack();
      cell.size = new Size(150, 0);
      cell.centerAlignContent();
      label(cell, "●", 8, new Color(AGENT_DOT[a.status] || "#4b6b5f"));
      cell.addSpacer(4);
      label(cell, a.name, 10, a.status === "off_duty" || a.status === "disabled" ? C.dim : C.text);
      cell.addSpacer();
      if (a.runs_today) label(cell, String(a.runs_today), 9, C.dim, "mono");
      r.addSpacer(8);
    }
  }
  for (const a of items.filter((x) => x.doing).slice(0, 2)) label(w, a.name + ": " + a.doing, 9, C.up);
}

function large(w, d) {
  const p = d.paper;
  const hero = w.addStack();
  block(hero, "Paper P&L today", p.day_pnl, p.open_positions + " open · " + p.trades_today + " trades");
  hero.addSpacer();
  block(hero, "Account P&L", d.account.day_pnl, d.account.balance != null ? "balance " + inr(d.account.balance).replace("+", "") : null);
  w.addSpacer(4);
  sparkline(w, d.curve, 310, 30);
  title(w, "Desks");
  desks(w, d.desks);
  title(w, "Agents");
  agents(w, d.agents);
  title(w, "Trades");
  if (!(d.trades || []).length) label(w, "No trades today", 10, C.dim);
  for (const t of (d.trades || []).slice(0, 3)) {
    row(w, t.time + "  " + t.symbol.slice(0, 16) + "  " + t.side, t.pnl, t.open ? "open" : (t.exit_reason || "").replace("_", " "));
  }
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
  if (family === "large") {
    large(w, d);
  } else if (family === "small") {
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
    label(right, d.positions.length ? "Open" : "Desks", 10, C.dim);
    if (!d.positions.length) {
      for (const k of d.desks || []) {
        const r = right.addStack();
        label(r, k.name.slice(0, 14), 10, C.text);
        r.addSpacer();
        label(r, inr(k.pnl), 10, pnlColor(k.pnl), "mono");
      }
    }
    for (const pos of d.positions) {
      const r = right.addStack();
      label(r, pos.symbol.slice(0, 12), 10, C.text);
      r.addSpacer();
      label(r, inr(pos.pnl), 10, pnlColor(pos.pnl), "mono");
    }
  }
  w.addSpacer();
  const foot = family === "large"
    ? p.decisions + " decisions · " + p.filled + " filled" + (d.win_rate != null ? " · " + Math.round(d.win_rate * 100) + "% win" : "") +
      " · $" + (d.llm_usd_today || 0).toFixed(2) + " LLM · scan " + hhmm(d.last_scan_at) + " · " + hhmm(d.as_of)
    : "updated " + hhmm(d.as_of) + " · last scan " + hhmm(d.last_scan_at);
  label(w, foot, 9, C.dim);
  return w;
}

const widget = await build();
if (config.runsInWidget) Script.setWidget(widget);
else await widget.presentLarge();
Script.complete();
`;
}
