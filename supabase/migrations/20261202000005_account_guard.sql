-- Account guard: snapshots of the real broker account (read-only) and Orion's
-- paper P&L, and the per-day hard stop they can trigger.

create table public.account_snapshots (
  id                bigint generated always as identity primary key,
  taken_at          timestamptz not null default now(),
  session_date      date not null,
  available_cash    numeric(18, 2),
  collateral        numeric(18, 2),
  utilised          numeric(18, 2),
  broker_day_pnl    numeric(18, 2),
  paper_day_pnl     numeric(18, 2) not null default 0,
  broker_error      text
);

create index account_snapshots_taken_idx on public.account_snapshots (taken_at desc);
create index account_snapshots_session_idx on public.account_snapshots (session_date, taken_at desc);

create table public.day_halts (
  session_date  date primary key,
  halted_at     timestamptz not null default now(),
  source        text not null,
  reason        text not null,
  flattened     integer not null default 0,
  resumed_at    timestamptz,
  resumed_by    text,
  constraint day_halts_source_chk check (source in ('broker_pnl', 'paper_pnl', 'cash_floor', 'manual'))
);

alter table public.account_snapshots enable row level security;
alter table public.day_halts         enable row level security;
