#!/usr/bin/env bash
# Ship the current checkout to the server and restart Orion.
#   deploy/deploy.sh              build web, sync code, install deps, migrate, restart
#   deploy/deploy.sh --sync-only  build web and sync code only (first install)
# Needs: SSH key at ../homelab-key-pair.pem (or ORION_SSH_KEY), one-time server-setup.sh + server-db-setup.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${ORION_HOST:-ubuntu@options.pocketscalper.com}
KEY=${ORION_SSH_KEY:-../homelab-key-pair.pem}
SSH="ssh -i $KEY -o ConnectTimeout=15"

echo "› building web"
(cd apps/web && pnpm build >/dev/null)

echo "› syncing code"
rsync -az --delete -e "$SSH" \
  --exclude '.git' --exclude 'node_modules' --exclude '.venv' --exclude '.orion' --exclude '.env' \
  --exclude '__pycache__' --exclude '.pytest_cache' --exclude 'supabase/.temp' --exclude 'supabase/.branches' \
  --exclude '/apps/web/src' --exclude '/logs' --exclude '.DS_Store' \
  ./ "$HOST:/opt/orion/"

[ "${1:-}" = "--sync-only" ] && { echo "› synced"; exit 0; }

echo "› installing deps + restarting"
$SSH "$HOST" 'set -e
  cd /opt/orion/services/firm
  UV_PYTHON_PREFERENCE=only-system /snap/bin/uv sync --frozen --no-dev -q
  bash /opt/orion/deploy/migrate.sh
  sudo systemctl restart orion
  sleep 4
  systemctl is-active orion
  curl -s -o /dev/null -w "health %{http_code}\n" http://127.0.0.1:8110/api/health'
