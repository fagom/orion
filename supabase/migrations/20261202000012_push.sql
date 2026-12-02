-- Web push (trade alerts). One row per browser/phone that turned alerts on, plus the server's VAPID key pair.
create table public.push_subscriptions (
  id           uuid primary key default gen_random_uuid(),
  endpoint     text not null unique,
  p256dh       text not null,
  auth         text not null,
  label        text,
  created_at   timestamptz not null default now(),
  last_sent_at timestamptz,
  failures     int not null default 0
);
alter table public.push_subscriptions enable row level security;

create table public.push_vapid (
  id          int primary key default 1 check (id = 1),
  private_pem text not null,
  public_key  text not null,
  created_at  timestamptz not null default now()
);
alter table public.push_vapid enable row level security;
