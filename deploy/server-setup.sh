#!/usr/bin/env bash
# One-time setup on the EC2 box (run as ubuntu with sudo). Safe to re-run.
set -euo pipefail

# 2 GB swap, so a memory spike can't take OpenAlgo down with it.
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/90-orion-swap.conf >/dev/null && sudo sysctl -q --system
fi

# Service user, code, data, secrets.
id orion >/dev/null 2>&1 || sudo useradd --system --home /var/lib/orion --shell /usr/sbin/nologin orion
sudo install -d -o ubuntu -g ubuntu -m 755 /opt/orion
sudo install -d -o orion -g orion -m 750 /var/lib/orion /var/lib/orion/candles
sudo install -d -o root -g orion -m 750 /etc/orion
[ -f /etc/orion/orion.env ] || sudo install -o root -g orion -m 640 /dev/null /etc/orion/orion.env

# Unit + nginx site (copied from the synced checkout).
sudo install -m 644 /opt/orion/deploy/orion.service /etc/systemd/system/orion.service
sudo systemctl daemon-reload
sudo systemctl enable orion >/dev/null 2>&1
sudo install -m 644 /opt/orion/deploy/nginx-capital.conf /etc/nginx/sites-available/capital.pocketscalper.com
sudo ln -sf /etc/nginx/sites-available/capital.pocketscalper.com /etc/nginx/sites-enabled/capital.pocketscalper.com
sudo nginx -t -q && sudo systemctl reload nginx
echo "server setup ok"
