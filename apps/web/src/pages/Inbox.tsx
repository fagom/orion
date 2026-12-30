import { useAccount, useLtOrders, usePendingProposals } from "@/api/client";
import { ApprovalCard } from "@/components/trading/Approvals";
import { PrivateText } from "@/components/trading/Private";
import { ProposalCard } from "@/components/trading/Research";
import { EmptyState, Page } from "@/components/layout/Layout";

export function InboxPage() {
  const account = useAccount();
  const pending = useLtOrders("pending_approval");
  const proposals = usePendingProposals().data ?? [];
  const a = account.data;
  const orders = pending.data ?? [];
  const nothing = !(a?.halted && a.halt) && orders.length === 0 && proposals.length === 0;
  return (
    <Page title="Inbox">
      <div className="flex max-w-3xl flex-col gap-3">
        {a?.halted && a.halt && (
          <div className="flex flex-col gap-2 rounded-md border border-destructive/40 p-5">
            <span className="text-xs text-muted-foreground">
              Account guard · {new Date(a.halt.halted_at).toLocaleString("en-IN", { hour12: false })}
            </span>
            <span className="text-base font-medium">Trading is halted for today</span>
            <p className="text-sm text-muted-foreground"><PrivateText text={a.halt.reason} />. Use the banner above to resume if you want to override it.</p>
          </div>
        )}
        {orders.map((o) => (
          <ApprovalCard key={o.id} o={o} />
        ))}
        {proposals.map((p) => (
          <ProposalCard key={p.id} p={p} />
        ))}
        {nothing && (
          <EmptyState title="All clear" body="Long-term orders above the auto-approve limit, desk changes from the Strategy Researcher and account-guard alerts appear here. Nothing needs you right now." />
        )}
      </div>
    </Page>
  );
}
