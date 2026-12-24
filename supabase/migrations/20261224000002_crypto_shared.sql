-- The crypto desk also writes to the shared ledger (scan_runs, decisions, agent_runs, positions) so it shows on
-- Live, Floor, Decisions and Positions like the Indian desks. Its positions use book 'crypto', which the intraday
-- engine (monitor, risk gate, square-off) never reads. Crypto trades have no fixed target and can exit on the rule.

alter table public.positions drop constraint positions_book_chk;
alter table public.positions add constraint positions_book_chk check (book in ('intraday', 'longterm', 'crypto'));

alter table public.positions drop constraint positions_exit_reason_chk;
alter table public.positions add constraint positions_exit_reason_chk check (
  exit_reason is null or exit_reason in
    ('stop', 'target', 'square_off', 'manual', 'kill_switch', 'partial', 'breakeven', 'trail', 'time', 'signal')
);

alter table public.decisions alter column target drop not null;
alter table public.positions alter column target drop not null;
