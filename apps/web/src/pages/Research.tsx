import { FlaskConical } from "lucide-react";
import { Link } from "react-router-dom";

import { type ResearchRun, useResearch, useRunResearch } from "@/api/client";
import { EmptyState, Page } from "@/components/layout/Layout";
import { Pnl } from "@/components/trading/bits";
import { PrivateText } from "@/components/trading/Private";
import { ProposalCard } from "@/components/trading/Research";
import { Button } from "@/components/ui/button";

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false });

function Study({ run }: { run: ResearchRun }) {
  const desks = Object.entries(run.evidence);
  return (
    <section className="border-t border-border py-6 first:border-t-0 first:pt-0">
      <h2 className="text-sm font-medium">
        {when(run.started_at)}
        {run.trigger === "manual" && <span className="font-normal text-muted-foreground"> · started by you</span>}
        {run.status === "failed" && <span className="font-normal text-destructive"> · failed</span>}
        {run.status === "skipped" && <span className="font-normal text-muted-foreground"> · skipped</span>}
      </h2>
      {run.status === "running" ? (
        <p className="mt-2 text-sm text-muted-foreground">Replaying each desk's recent sessions. This can take several minutes.</p>
      ) : (
        <p className="mt-2 max-w-3xl text-sm leading-relaxed"><PrivateText text={run.summary} /></p>
      )}
      {desks.length > 0 && (
        <dl className="mt-3 flex flex-wrap gap-x-8 gap-y-2 text-sm">
          {desks.map(([k, e]) => (
            <div key={k}>
              <dt className="text-xs text-muted-foreground">{k.replaceAll("-", " ")}</dt>
              <dd>{e.early.trades} trades studied, <Pnl value={e.early.net} /></dd>
            </div>
          ))}
        </dl>
      )}
      {run.proposals.length > 0 ? (
        <div className="mt-4 flex max-w-4xl flex-col gap-3">
          {run.proposals.map((p) => <ProposalCard key={p.id} p={p} />)}
        </div>
      ) : (
        run.status === "succeeded" && <p className="mt-3 text-sm text-muted-foreground">No changes proposed.</p>
      )}
    </section>
  );
}

export function ResearchPage() {
  const q = useResearch();
  const start = useRunResearch();
  const busy = start.isPending || !!q.data?.running;
  return (
    <Page
      title="Research"
      actions={
        <Button size="sm" variant="outline" disabled={busy} onClick={() => start.mutate()}>
          <FlaskConical className="size-3.5" /> {busy ? "Studying…" : "Study now"}
        </Button>
      }
    >
      <p className="mb-6 max-w-3xl text-sm text-muted-foreground">
        Every week the Strategy Researcher studies how each options desk traded and proposes small changes. Each one is
        replayed on recorded sessions against today's settings, and only those that pass wait for your approval.
        {q.data && <> Next study: {when(q.data.next)}. <Link to="/config/research" className="underline underline-offset-2 hover:text-foreground">Change</Link></>}
      </p>
      {start.error && <p className="mb-4 text-sm text-destructive">{start.error.message}</p>}
      {q.error && <p className="mb-4 text-sm text-destructive">{q.error.message}</p>}
      {q.data?.runs.map((r) => <Study key={r.id} run={r} />)}
      {q.data && !q.data.runs.length && (
        <EmptyState title="No studies yet" body="The first one runs at the time above, or press Study now." />
      )}
    </Page>
  );
}
