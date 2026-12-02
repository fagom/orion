-- Self-hosted sign-in (no Supabase Auth): the administrator's password hash, and a session version
-- that signing out bumps so every outstanding token stops working.
alter table public.app_users
  add column password_hash text,
  add column session_version integer not null default 0;
