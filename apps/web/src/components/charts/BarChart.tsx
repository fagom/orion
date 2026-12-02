/**
 * Small daily bar charts for the dashboard (Paperclip's 14-day panels).
 * Stacked mode: one bar per day, segments per series, 2px surface gaps, 4px
 * rounded data-end. Signed mode: one series around a zero baseline (P&L).
 * Hover any day for a tooltip; series totals are shown as labels in the legend.
 */
import { useState } from "react";

export type Series = { key: string; label: string; color: string };
export type DayDatum = { day: string; values: Record<string, number> };

const W = 320;
const H = 120;
const PAD = { top: 8, right: 4, bottom: 18, left: 4 };

function shortDay(iso: string) {
  const d = new Date(`${iso}T00:00:00`);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

export function BarChart({
  title,
  subtitle,
  series,
  data,
  signed = false,
  format = (n: number) => String(n),
}: {
  title: string;
  subtitle: string;
  series: Series[];
  data: DayDatum[];
  signed?: boolean;
  format?: (n: number) => string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;
  const slot = plotW / Math.max(data.length, 1);
  const barW = Math.max(4, Math.min(14, slot - 6));

  const totals = data.map((d) => series.reduce((s, x) => s + (d.values[x.key] ?? 0), 0));
  const maxPos = Math.max(1e-9, ...totals.map((t) => (signed ? Math.max(t, 0) : t)));
  const maxNeg = signed ? Math.max(0, ...totals.map((t) => Math.max(-t, 0))) : 0;
  const scale = plotH / (maxPos + maxNeg || 1);
  const zeroY = PAD.top + maxPos * scale;
  const empty = totals.every((t) => t === 0);

  return (
    <div className="relative flex flex-col gap-2 border border-border p-4">
      <div>
        <div className="text-sm">{title}</div>
        <div className="text-xs text-muted-foreground">{subtitle}</div>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={`${title}, ${subtitle}`}>
        <line x1={PAD.left} x2={W - PAD.right} y1={zeroY} y2={zeroY} stroke="var(--chart-grid)" strokeWidth={1} />
        {data.map((d, i) => {
          const cx = PAD.left + slot * i + slot / 2;
          const x = cx - barW / 2;
          let up = zeroY;
          const segs = series
            .map((s) => ({ s, v: d.values[s.key] ?? 0 }))
            .filter((x) => x.v !== 0);
          return (
            <g key={d.day}>
              {segs.map(({ s, v }, j) => {
                const h = Math.abs(v) * scale;
                const negative = signed && v < 0;
                const y = negative ? zeroY : up - h;
                if (!negative) up = y;
                const isEnd = negative || j === segs.length - 1;
                // 2px surface gap between stacked segments.
                const gap = !negative && j > 0 ? 2 : 0;
                return (
                  <path
                    key={s.key}
                    d={roundedBar(x, y, barW, Math.max(0, h - gap), isEnd ? 2 : 0, negative)}
                    fill={s.color}
                    opacity={hover === null || hover === i ? 1 : 0.45}
                  />
                );
              })}
              <rect
                x={PAD.left + slot * i}
                y={PAD.top}
                width={slot}
                height={plotH}
                fill="transparent"
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(null)}
              />
              {(i === 0 || i === data.length - 1 || i === Math.floor(data.length / 2)) && (
                <text x={cx} y={H - 4} textAnchor="middle" className="fill-muted-foreground" fontSize={9}>
                  {shortDay(d.day)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {empty && (
        <div className="pointer-events-none absolute inset-x-0 top-1/2 text-center text-xs text-muted-foreground">
          No data yet
        </div>
      )}
      {hover !== null && data[hover] && (
        <div className="pointer-events-none absolute top-12 right-4 rounded-md border border-border bg-popover px-2.5 py-1.5 text-xs shadow-md">
          <div className="mb-1 font-mono text-muted-foreground">{data[hover]!.day}</div>
          {series.map((s) => (
            <div key={s.key} className="flex items-center gap-2">
              <span className="size-2 rounded-sm" style={{ background: s.color }} />
              <span>{s.label}</span>
              <span className="ml-auto pl-3 font-mono">{format(data[hover]!.values[s.key] ?? 0)}</span>
            </div>
          ))}
        </div>
      )}
      {series.length > 1 && (
        <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
          {series.map((s) => (
            <span key={s.key} className="flex items-center gap-1.5">
              <span className="size-2 rounded-sm" style={{ background: s.color }} />
              {s.label}
              <span className="font-mono text-foreground">
                {format(data.reduce((sum, d) => sum + (d.values[s.key] ?? 0), 0))}
              </span>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

/** Bar with the data-end corners rounded (top for positive bars, bottom for negative). */
function roundedBar(x: number, y: number, w: number, h: number, r: number, negative: boolean) {
  if (h <= 0) return "";
  const rr = Math.min(r, h, w / 2);
  if (rr === 0) return `M${x},${y}h${w}v${h}h${-w}z`;
  if (negative) {
    return `M${x},${y}h${w}v${h - rr}q0,${rr} ${-rr},${rr}h${-(w - 2 * rr)}q${-rr},0 ${-rr},${-rr}z`;
  }
  return `M${x},${y + rr}q0,${-rr} ${rr},${-rr}h${w - 2 * rr}q${rr},0 ${rr},${rr}v${h - rr}h${-w}z`;
}

/** Fill in missing days so every chart has one slot per day. */
export function lastNDays(n: number, today = new Date()): string[] {
  const out: string[] = [];
  for (let i = n - 1; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(d.getDate() - i);
    out.push(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`);
  }
  return out;
}
