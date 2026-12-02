-- Read-only keys for the phone widget. Only a SHA-256 of each key is stored; the key is shown once.
create table public.widget_keys (
  id           uuid primary key default gen_random_uuid(),
  name         text not null,
  prefix       text not null,
  key_hash     text not null unique,
  created_at   timestamptz not null default now(),
  last_used_at timestamptz,
  revoked_at   timestamptz
);
alter table public.widget_keys enable row level security;
