-- The Strategy Researcher: each study, and the desk changes it proposed with their test results.

create table public.rs_runs (
  id            uuid primary key default gen_random_uuid(),
  started_at    timestamptz not null default now(),
  finished_at   timestamptz,
  trigger       text not null,
  status        text not null default 'running',
  summary       text,
  evidence      jsonb not null default '{}'::jsonb,
  agent_run_id  uuid references public.agent_runs (id) on delete set null,
  constraint rs_runs_trigger_chk check (trigger in ('schedule', 'manual')),
  constraint rs_runs_status_chk check (status in ('running', 'succeeded', 'skipped', 'failed'))
);

create table public.rs_proposals (
  id            uuid primary key default gen_random_uuid(),
  created_at    timestamptz not null default now(),
  run_id        uuid not null references public.rs_runs (id) on delete cascade,
  desk_key      text not null,
  desk_version  integer not null,
  title         text not null,
  rationale     text not null,
  changes       jsonb not null,
  test          jsonb not null default '{}'::jsonb,
  status        text not null,
  status_reason text,
  decided_at    timestamptz,
  constraint rs_proposals_status_chk check (status in ('invalid', 'not_enough_trades', 'failed_test',
    'pending_approval', 'approved', 'rejected', 'expired'))
);

create index rs_runs_started_idx on public.rs_runs (started_at desc);
create index rs_proposals_run_idx on public.rs_proposals (run_id);
create index rs_proposals_status_idx on public.rs_proposals (status, created_at desc);

alter table public.rs_runs enable row level security;
alter table public.rs_proposals enable row level security;

-- The Large-cap Analyst's desk was retired in December 2026: archive the agent (its versions and history stay).
update public.config_entities set archived_at = now(), updated_at = now()
where kind = 'agent' and key = 'largecap-analyst' and archived_at is null
  and not exists (
    select 1 from public.config_entities d
    join public.config_versions v on v.entity_id = d.id and v.version = d.active_version
    where d.kind = 'desk' and d.archived_at is null and v.data ->> 'analyst_agent' = 'largecap-analyst');

-- Settings nothing reads any more: the old self-tuning and provider pages.
update public.config_entities set archived_at = now(), updated_at = now()
where kind in ('tuning', 'providers') and archived_at is null;
