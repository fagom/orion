-- The last good answer of each outside source behind the market brief (morning and closing).

create table public.market_brief (
  part        text primary key,
  payload     jsonb,
  ok_at       timestamptz,
  tried_at    timestamptz not null default now(),
  error       text
);

alter table public.market_brief enable row level security;
