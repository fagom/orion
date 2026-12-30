import { Clock } from "lucide-react";

import type { DeskStatus } from "@/api/client";
import { useNow } from "@/components/trading/Presence";
import { countdown, istDay, nextScan, whenIst } from "@/lib/day";

const names = new Intl.ListFormat("en", { type: "conjunction" });

/** Which desks scan next, a bar that fills as the scan approaches, and a live countdown. */
export function NextScan({ desks }: { desks: DeskStatus[] | undefined }) {
  const now = useNow();
  const next = desks && nextScan(desks, now);
  if (!next) {
    return (
      <p className="flex min-h-5 items-center gap-2 text-sm text-muted-foreground">
        <Clock className="size-4 shrink-0" /> {desks ? "No scan scheduled" : "Loading…"}
      </p>
    );
  }
  const today = istDay(next.at) === istDay(now);
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
      <span className="flex min-w-0 items-center gap-2">
        <Clock className="size-4 shrink-0 text-muted-foreground" />
        <span className="text-muted-foreground">Next scan</span>
        {next.desks.length === 1 ? <span className="truncate">{next.desks[0]}</span> : (
          <>
            <span className="hidden truncate lg:inline">{names.format(next.desks)}</span>
            <span className="lg:hidden">{next.desks.length} desks</span>
          </>
        )}
      </span>
      {next.progress != null && (
        <span className="order-last h-1 w-full overflow-hidden rounded-full bg-muted sm:order-none sm:w-auto sm:flex-1" aria-hidden>
          <span className="block h-full rounded-full bg-orion-accent transition-[width] duration-1000 ease-linear motion-reduce:transition-none"
                style={{ width: `${next.progress}%` }} />
        </span>
      )}
      {next.desks.length > 1 && (
        <span className="order-last w-full text-xs text-muted-foreground lg:hidden">{names.format(next.desks)}</span>
      )}
      <span className="ml-auto font-mono text-xs tabular-nums">
        {today && <>{countdown(new Date(next.at).getTime() - now)} <span className="text-muted-foreground">· </span></>}
        <span className="text-muted-foreground">{whenIst(next.at, now)}</span>
      </span>
    </div>
  );
}
