#!/bin/sh
# One-time install of the system service (needs sudo because port 666 is privileged).
# Run on the server from the repo root:  sudo deploy/install.sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p data && chown user:user data
install -m 644 deploy/switchboard.service /etc/systemd/system/switchboard.service
systemctl daemon-reload
systemctl enable --now switchboard
systemctl restart switchboard
sleep 1
systemctl --no-pager --lines=5 status switchboard
