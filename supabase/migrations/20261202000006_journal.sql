-- Trade journal: the Journal agent's post-mortem for each closed paper trade.

create table public.journal_entries (
  id            uuid primary key default gen_random_uuid(),
  created_at    timestamptz not null default now(),
  position_id   uuid not null unique references public.positions (id) on delete cascade,
  decision_id   uuid references public.decisions (id) on delete set null,
  agent_key     text not null,
  run_id        uuid,
  grade         text not null,
  summary       text not null,
  entry_timing  text not null,
  exit_timing   text not null,
  lesson        text not null,
  tags          jsonb not null default '[]'::jsonb,
  constraint journal_entries_grade_chk check (grade in ('good', 'acceptable', 'poor'))
);

create index journal_entries_created_idx on public.journal_entries (created_at desc);
create index journal_entries_decision_idx on public.journal_entries (decision_id);

alter table public.journal_entries enable row level security;
