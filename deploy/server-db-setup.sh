#!/usr/bin/env bash
# One-time: Orion's Postgres as a Docker container (localhost:5433 only, data in the orion-pg-data volume,
# memory-capped), plus generated secrets in /etc/orion/orion.env. Safe to re-run.
set -euo pipefail
ENV=/etc/orion/orion.env
if ! sudo grep -q '^ORION_DATABASE_URL=' $ENV; then
  PW=$(openssl rand -hex 24)
  echo "ORION_DATABASE_URL=postgresql+psycopg://orion:$PW@127.0.0.1:5433/orion" | sudo tee -a $ENV >/dev/null
fi
sudo grep -q '^ORION_AUTH_SECRET=' $ENV || echo "ORION_AUTH_SECRET=$(openssl rand -hex 32)" | sudo tee -a $ENV >/dev/null
PW=$(sudo grep '^ORION_DATABASE_URL=' $ENV | sed -E 's#.*//orion:([^@]+)@.*#\1#')

if ! sudo docker inspect orion-pg >/dev/null 2>&1; then
  sudo docker run -d --name orion-pg --restart unless-stopped \
    -p 127.0.0.1:5433:5432 -v orion-pg-data:/var/lib/postgresql \
    -e POSTGRES_USER=orion -e POSTGRES_PASSWORD="$PW" -e POSTGRES_DB=orion \
    --memory 512m --shm-size 128m --log-opt max-size=10m --log-opt max-file=3 \
    postgres:18-alpine -c shared_buffers=96MB -c max_connections=40 -c work_mem=4MB \
      -c effective_cache_size=512MB >/dev/null
fi
for _ in $(seq 30); do sudo docker exec orion-pg pg_isready -q -U orion -d orion && break; sleep 1; done
echo "postgres ready: $(sudo docker exec orion-pg psql -U orion -d orion -Atc 'show server_version')"
