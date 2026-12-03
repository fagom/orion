import { Play } from "lucide-react";
import { useState } from "react";

import { useAgentsStatus, useDesksStatus, useLive, useRunner } from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import {
  AgentBoard,
  DeskStrip,
  EventFeed,
  LiveCounts,
  PipelineStage,
  useFreshIds,
} from "@/components/live/Live";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function LiveBadge({ running }: { running: boolean }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[11px]",
      running ? "border-[var(--chart-vetoed)]/50 text-[var(--chart-vetoed)]" : "border-border text-muted-foreground")}>
      <span className={cn("size-1.5 rounded-full", running ? "animate-pulse bg-[var(--chart-vetoed)]" : "bg-muted-foreground")} />
      {running ? "LIVE" : "IDLE"}
    </span>
  );
}

export function LivePage() {
  const [hours, setHours] = useState(0);
  const live = useLive(hours);
  const agents = useAgentsStatus();
  const desks = useDesksStatus();
  const runner = useRunner();
  const events = live.data?.events ?? [];
  const journeys = live.data?.journeys ?? [];
  const freshEvents = useFreshIds(events.map((e) => e.id));
  const freshJourneys = useFreshIds(journeys.map((j) => j.id));
  const [replay, setReplay] = useState<string | null>(null);
  const [replayTick, setReplayTick] = useState(0);
  const running = Boolean(runner.data?.running);

  const replayLatest = () => {
    const latest = journeys[0];
    if (!latest) return;
    setReplay(latest.id);
    setReplayTick((t) => t + 1);
  };

  return (
    <Page
      title="Live"
      actions={
        <div className="flex items-center gap-2">
          <LiveBadge running={running} />
          <select className="h-8 border border-border bg-background px-2 text-xs" value={hours}
                  onChange={(e) => setHours(Number(e.target.value))} aria-label="Window">
            <option value={0}>Today</option>
            <option value={6}>Last 6 h</option>
            <option value={24}>Last 24 h</option>
            <option value={72}>Last 3 days</option>
          </select>
          <Button size="sm" variant="outline" onClick={replayLatest} disabled={!journeys.length}>
            <Play className="size-3.5" /> Replay latest
          </Button>
        </div>
      }
    >
      <p className="mb-6 max-w-3xl text-sm text-muted-foreground">
        Everything the firm is doing, as it happens: desks scanning, the scanner proposing, the Options Strategist
        picking a strike, analysts approving or rejecting, the risk gate, paper fills and exits. Updates every few
        seconds; new events animate in.
      </p>

      <div className="mb-6"><LiveCounts journeys={journeys} events={events} /></div>

      <SectionTitle>Desks</SectionTitle>
      <div className="mb-8"><DeskStrip desks={desks.data ?? []} events={events} /></div>

      <SectionTitle>Decision pipeline</SectionTitle>
      <div className="mb-8">
        <PipelineStage key={replayTick} journeys={journeys} fresh={freshJourneys} replay={replay} max={10} />
      </div>

      <div className="grid grid-cols-1 gap-8 xl:grid-cols-[minmax(0,1fr)_minmax(0,28rem)]">
        <div>
          <SectionTitle>Agents</SectionTitle>
          <AgentBoard agents={agents.data ?? []} events={events} fresh={freshEvents} />
        </div>
        <div>
          <SectionTitle>Feed</SectionTitle>
          <div className="max-h-[70vh] overflow-y-auto">
            <EventFeed events={events} fresh={freshEvents} limit={120} />
          </div>
        </div>
      </div>
    </Page>
  );
}
