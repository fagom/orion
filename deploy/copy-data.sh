#!/usr/bin/env bash
# One-time: copy the firm's data from the local database to the server's (not candles: those are
# Parquet files on the server; not app_users: the first visit runs setup). Run before the first start.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${ORION_HOST:-ubuntu@options.pocketscalper.com}
KEY=${ORION_SSH_KEY:-../homelab-key-pair.pem}
dump=$(mktemp)
supabase db dump --local --data-only -s public -x public.candles -x public.app_users -f "$dump" 2>/dev/null
scp -q -i "$KEY" "$dump" "$HOST:/tmp/orion-data.sql" && rm -f "$dump"
ssh -i "$KEY" "$HOST" 'set -e
  PSQL="sudo docker exec -i orion-pg psql -U orion -d orion -q -v ON_ERROR_STOP=1"
  n=$($PSQL -At -c "select count(*) from config_versions")
  if [ "$n" != "0" ]; then echo "server already has data ($n config versions); skipped"; rm -f /tmp/orion-data.sql; exit 0; fi
  $PSQL --single-transaction < /tmp/orion-data.sql >/dev/null
  rm -f /tmp/orion-data.sql
  for t in config_versions decisions positions agent_runs chain_snapshots activity_log; do
    printf "%-16s %s\n" $t "$($PSQL -At -c "select count(*) from $t")"; done'
