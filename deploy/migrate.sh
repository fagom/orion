#!/usr/bin/env bash
# On the server: apply supabase/migrations/*.sql that haven't run yet, in order, each in a transaction.
set -euo pipefail
PSQL="sudo docker exec -i orion-pg psql -U orion -d orion -q -v ON_ERROR_STOP=1"
$PSQL -c "create table if not exists orion_migrations (name text primary key, applied_at timestamptz not null default now())"
for f in /opt/orion/supabase/migrations/*.sql; do
  n=$(basename "$f")
  if [ -z "$($PSQL -At -c "select 1 from orion_migrations where name = '$n'")" ]; then
    { cat "$f"; echo; echo "insert into orion_migrations (name) values ('$n');"; } | $PSQL --single-transaction
    echo "applied $n"
  fi
done
