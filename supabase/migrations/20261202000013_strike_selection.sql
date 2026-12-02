-- The Options Strategist's runs (choosing which option to buy) are a new agent-run purpose.
alter table public.agent_runs drop constraint agent_runs_purpose_chk;
alter table public.agent_runs add constraint agent_runs_purpose_chk
  check (purpose in ('review', 'escalation', 'risk_note', 'journal', 'research', 'strike_selection'));
