import { OctagonX } from "lucide-react";
import { useState } from "react";

import { useAccount, useResumeTrading } from "@/api/client";
import { PrivateText } from "@/components/trading/Private";
import { Button } from "@/components/ui/button";
import { timeAgo } from "@/lib/utils";

/** Red banner on every page while the account guard has halted trading for the day. */
export function HaltBanner() {
  const account = useAccount();
  const resume = useResumeTrading();
  const [confirming, setConfirming] = useState(false);
  const a = account.data;
  if (!a?.halted || !a.halt) return null;
  return (
    <div className="flex items-center gap-3 border-b border-destructive/40 bg-destructive/15 px-6 py-3 text-sm">
      <OctagonX className="size-4 shrink-0 text-destructive" />
      <div className="min-w-0 flex-1">
        <span className="font-medium">Trading halted for today.</span> <PrivateText text={a.halt.reason} />
        {a.halt.flattened > 0 && <span className="text-muted-foreground"> · closed {a.halt.flattened} paper positions</span>}
        <span className="text-muted-foreground"> · {timeAgo(a.halt.halted_at)}</span>
      </div>
      {confirming ? (
        <>
          <span className="text-xs text-muted-foreground">The guard will not halt again today.</span>
          <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>Cancel</Button>
          <Button size="sm" variant="destructive" disabled={resume.isPending} onClick={() => resume.mutate(undefined, { onSuccess: () => setConfirming(false) })}>
            Resume trading today
          </Button>
        </>
      ) : (
        <Button size="sm" variant="outline" onClick={() => setConfirming(true)}>Resume…</Button>
      )}
    </div>
  );
}
