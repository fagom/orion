-- Each scan's step-by-step trace: data fetched, setup checks with the reason they did or did not fire, filters,
-- score against threshold, and how each candidate's decision ended. Shown in the Live feed and on /scans/:id.
alter table public.scan_runs add column if not exists trace jsonb;
-- One line per instrument, derived from the trace when the scan finishes: the Live feed reads only this.
alter table public.scan_runs add column if not exists trace_summary jsonb;
