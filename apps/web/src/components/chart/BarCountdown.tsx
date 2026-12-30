import { Timer } from "lucide-react";

import { useNow } from "@/components/trading/Presence";
import { barClose, barCountdown } from "@/lib/bars";

/** Time left until the current candle of the chosen timeframe closes; nothing while the market is closed. */
export function BarCountdown({ exchange, interval }: { exchange: string; interval: string }) {
  const now = useNow();
  const at = barClose(exchange, interval, now);
  if (at === null) return null;
  return (
    <span className="flex h-10 shrink-0 items-center gap-1 px-1.5 font-mono text-xs whitespace-nowrap tabular-nums md:h-7"
          role="timer" aria-label={`${interval} candle closes in`} title={`Time left in this ${interval} candle`}>
      <Timer className="size-3.5 text-muted-foreground" aria-hidden />
      {barCountdown(at - now)}
    </span>
  );
}
