-- Orion's administrator(s), linked to Supabase Auth users. The first-run setup creates the only row.
create table public.app_users (
  id          uuid primary key,             -- auth.users.id
  username    text not null unique,
  email       text not null unique,
  is_admin    boolean not null default true,
  created_at  timestamptz not null default now(),
  last_login_at timestamptz,
  constraint app_users_username_chk check (username ~ '^[A-Za-z0-9_.-]{3,32}$')
);
alter table public.app_users enable row level security;
