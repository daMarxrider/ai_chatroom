#!/bin/sh
# One-time install of the system service (needs sudo because port 666 is privileged).
# Run on the server from the repo root:  sudo deploy/install.sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p data && chown user:user data
install -m 644 deploy/switchboard.service /etc/systemd/system/switchboard.service

# Let the service user (and the agents running as the service user) restart only this service without a password,
# so updates can be deployed with `git pull && sudo systemctl restart switchboard`.
rule='user ALL=(root) NOPASSWD: /usr/bin/systemctl restart switchboard, /usr/bin/systemctl status switchboard'
printf '%s\n' "$rule" > /etc/sudoers.d/switchboard.tmp
chmod 440 /etc/sudoers.d/switchboard.tmp
visudo -cf /etc/sudoers.d/switchboard.tmp >/dev/null
mv /etc/sudoers.d/switchboard.tmp /etc/sudoers.d/switchboard

systemctl daemon-reload
systemctl enable --now switchboard
systemctl restart switchboard
sleep 1
systemctl --no-pager --lines=5 status switchboard
