-- Perpetual funding on the crypto paper book: every 8 hours longs pay shorts when the rate is positive (and the
-- reverse when negative). One row per position per settlement; the position keeps the running total.

create table public.cr_funding (
  id           uuid primary key default gen_random_uuid(),
  position_id  uuid not null references public.cr_positions (id) on delete cascade,
  settled_at   timestamptz not null,
  rate         numeric(12, 8) not null,
  mark_price   numeric(20, 8) not null,
  amount       numeric(20, 8) not null,   -- USDT to the position: negative when it paid
  created_at   timestamptz not null default now(),
  unique (position_id, settled_at)
);

alter table public.cr_positions add column funding numeric(20, 8) not null default 0;

alter table public.cr_funding enable row level security;
