import { Check, X } from "lucide-react";

import { type LtOrder, useDecideOrder } from "@/api/client";
import { Button } from "@/components/ui/button";
import { timeAgo } from "@/lib/utils";

import { price, Side } from "./bits";
import { PrivateText, rupees } from "./Private";

/** A long-term order waiting for the board: what, how much, why, and approve / reject. */
export function ApprovalCard({ o, thesis }: { o: LtOrder; thesis?: string | null }) {
  const decide = useDecideOrder();
  return (
    <div className="flex flex-col gap-3 rounded-md border border-border p-5">
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <span>Portfolio Manager · long-term book</span>
        <span className="ml-auto">{timeAgo(o.created_at)}</span>
      </div>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-base font-medium">
          {o.action === "exit" ? "Exit" : o.action === "trim" ? "Trim" : o.action === "add" ? "Add to" : "Buy"}{" "}
          <span className="font-mono">{o.symbol}</span>
        </span>
        <Side side={o.side} />
        <span className="font-mono text-sm">
          {o.qty} × {price(o.est_price)} ≈ {rupees(o.notional)}
        </span>
        {o.target_weight_pct != null && (
          <span className="text-xs text-muted-foreground">target {o.target_weight_pct}% of the book</span>
        )}
      </div>
      <p className="rounded-md bg-muted/50 px-3 py-2 text-sm"><PrivateText text={o.reason} /></p>
      {thesis && <p className="line-clamp-3 text-xs text-muted-foreground">Thesis: <PrivateText text={thesis} /></p>}
      <div className="flex items-center gap-2">
        <span className="text-xs text-muted-foreground">Fills on paper at the next market open once approved.</span>
        <Button size="sm" variant="ghost" className="ml-auto" disabled={decide.isPending}
                onClick={() => decide.mutate({ id: o.id, approve: false })}>
          <X className="size-3.5" /> Reject
        </Button>
        <Button size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: o.id, approve: true })}>
          <Check className="size-3.5" /> Approve
        </Button>
      </div>
      {decide.error && <p className="text-xs text-destructive">{decide.error.message}</p>}
    </div>
  );
}
