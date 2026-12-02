-- Orion foundations: versioned configuration, activity log, candle cache.
--
-- Everything the operator can customize is a config entity (kind + key) whose
-- content lives in immutable, numbered versions. The service connects as the
-- postgres role; RLS is enabled with no policies so the PostgREST anon /
-- authenticated roles cannot read or write these tables.

create table public.config_entities (
  id              uuid primary key default gen_random_uuid(),
  kind            text not null,
  key             text not null,
  active_version  integer not null,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  archived_at     timestamptz,
  constraint config_entities_kind_key_uq unique (kind, key),
  constraint config_entities_kind_chk check (kind ~ '^[a-z][a-z0-9_]*$'),
  constraint config_entities_key_chk check (key ~ '^[a-z0-9][a-z0-9_-]*$')
);

create table public.config_versions (
  id              uuid primary key default gen_random_uuid(),
  entity_id       uuid not null references public.config_entities (id) on delete cascade,
  version         integer not null,
  data            jsonb not null,
  schema_version  integer not null default 1,
  author_type     text not null,
  author_id       text,
  note            text,
  created_at      timestamptz not null default now(),
  constraint config_versions_entity_version_uq unique (entity_id, version),
  constraint config_versions_version_chk check (version >= 1),
  constraint config_versions_author_type_chk check (author_type in ('user', 'agent', 'system'))
);

-- The unique (entity_id, version) index also serves FK lookups on entity_id.

create table public.activity_log (
  id           bigint generated always as identity primary key,
  at           timestamptz not null default now(),
  actor_type   text not null,
  actor_id     text,
  action       text not null,
  entity_kind  text,
  entity_key   text,
  run_id       uuid,
  details      jsonb not null default '{}'::jsonb,
  constraint activity_log_actor_type_chk check (actor_type in ('user', 'agent', 'system'))
);

create index activity_log_at_idx on public.activity_log (at desc);
create index activity_log_entity_idx on public.activity_log (entity_kind, entity_key, at desc);

create table public.candles (
  symbol    text not null,
  exchange  text not null,
  interval  text not null,
  ts        timestamptz not null,
  open      numeric(18, 4) not null,
  high      numeric(18, 4) not null,
  low       numeric(18, 4) not null,
  close     numeric(18, 4) not null,
  volume    bigint not null default 0,
  primary key (symbol, exchange, interval, ts)
);

alter table public.config_entities enable row level security;
alter table public.config_versions enable row level security;
alter table public.activity_log    enable row level security;
alter table public.candles         enable row level security;
