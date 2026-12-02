-- Instrument-aware trading: futures (and later options) are sized in lots with a
-- contract multiplier; each desk is its own risk book.

alter table public.decisions
  add column instrument text not null default 'equity',
  add column underlying text,
  add column multiplier numeric(18, 4) not null default 1,
  add constraint decisions_instrument_chk check (instrument in ('equity', 'futures', 'options'));

alter table public.positions
  add column instrument text not null default 'equity',
  add column underlying text,
  add column multiplier numeric(18, 4) not null default 1,
  add constraint positions_instrument_chk check (instrument in ('equity', 'futures', 'options')),
  add constraint positions_multiplier_chk check (multiplier > 0);

-- Book state is now per desk.
create index positions_desk_open_idx on public.positions (mode, desk_key) where closed_at is null;
create index positions_desk_opened_idx on public.positions (mode, desk_key, opened_at desc);
