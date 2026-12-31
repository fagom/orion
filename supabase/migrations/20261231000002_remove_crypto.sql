-- The crypto desk is gone: delete everything it wrote, then its tables. Trades, decisions, scans, agent runs and
-- journal entries of the other desks are not touched.

delete from public.journal_entries where position_id in (select id from public.positions where desk_key = 'crypto')
  or decision_id in (select id from public.decisions where desk_key = 'crypto');
delete from public.agent_runs where agent_key = 'crypto-analyst'
  or decision_id in (select id from public.decisions where desk_key = 'crypto');
delete from public.positions where desk_key = 'crypto' or book = 'crypto';
delete from public.decisions where desk_key = 'crypto';
delete from public.scan_runs where desk_key = 'crypto';

delete from public.activity_log where (entity_kind = 'crypto') or (entity_kind = 'agent' and entity_key = 'crypto-analyst');
delete from public.config_entities where kind = 'crypto' or (kind = 'agent' and key = 'crypto-analyst');

drop table public.cr_funding;
drop table public.cr_positions;
drop table public.cr_signals;
drop table public.cr_runs;

-- What the shared ledger allowed only for crypto.
alter table public.positions drop constraint positions_book_chk;
alter table public.positions add constraint positions_book_chk check (book in ('intraday', 'longterm'));
alter table public.positions drop constraint positions_exit_reason_chk;
alter table public.positions add constraint positions_exit_reason_chk check (
  exit_reason is null or exit_reason in
    ('stop', 'target', 'square_off', 'manual', 'kill_switch', 'partial', 'breakeven', 'trail', 'time')
);
alter table public.decisions alter column target set not null;
alter table public.positions alter column target set not null;
