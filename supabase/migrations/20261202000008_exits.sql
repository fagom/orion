-- Exit management: breakeven, partial booking, trailing stops and time stops.
alter table public.positions
  add column initial_stop numeric(18, 4),
  add column best_price   numeric(18, 4),
  add column partial_done boolean not null default false;

update public.positions set initial_stop = stop where initial_stop is null;

alter table public.positions drop constraint positions_exit_reason_chk;
alter table public.positions add constraint positions_exit_reason_chk check (
  exit_reason is null or exit_reason in
    ('stop', 'target', 'square_off', 'manual', 'kill_switch', 'partial', 'breakeven', 'trail', 'time')
);
