/** Paperclip-style KPI strip: one row of tiles separated by hairlines, values in mono. */
import { cn } from "@/lib/utils";

export function StatStrip({ children, cols = 5 }: { children: React.ReactNode; cols?: 4 | 5 | 6 }) {
  return (
    <div
      className={cn(
        "grid grid-cols-2 divide-x divide-border border-y border-border",
        cols === 6 ? "md:grid-cols-3 xl:grid-cols-6" : cols === 5 ? "lg:grid-cols-5" : "lg:grid-cols-4",
      )}
    >
      {children}
    </div>
  );
}

export function Stat({
  label,
  value,
  sub,
  meter,
  icon: Icon,
  plain = false,
}: {
  label: string;
  value: React.ReactNode;
  /** Render the value in the sans font (words such as "On"/"Halted" rather than numbers). */
  plain?: boolean;
  sub?: React.ReactNode;
  /** 0-100: a thin usage bar under the value (e.g. share of a loss limit used). */
  meter?: number | null;
  icon?: React.ComponentType<{ className?: string }>;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1 px-5 py-4">
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-xs text-muted-foreground">{label}</span>
        {Icon && <Icon className="size-3.5 shrink-0 text-muted-foreground" />}
      </div>
      <div className={cn("truncate text-xl leading-tight sm:text-2xl", plain ? "font-medium" : "font-mono")}>{value}</div>
      {meter != null && (
        <div className="h-1 w-full rounded-full bg-muted" aria-label={`${Math.round(meter)}% used`}>
          <div
            className="h-1 rounded-full"
            style={{ width: `${Math.min(100, Math.max(0, meter))}%`, background: meter >= 75 ? "var(--chart-pnl-down)" : "var(--orion-accent)" }}
          />
        </div>
      )}
      {sub && <span className="truncate text-xs text-muted-foreground">{sub}</span>}
    </div>
  );
}
