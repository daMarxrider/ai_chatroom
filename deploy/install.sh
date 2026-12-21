#!/bin/sh
# Install or update the Switchboard system service. Safe to re-run after every `git pull`.
# Run on the server from the repo:   sudo deploy/install.sh
#   --password   pick a new board password even if one is set (logs out every browser)
#
# It makes sure the service has what it needs, in this order, and only then restarts it:
#   1. a CPython built against OpenSSL >= 3.5 (uv-managed, for the post-quantum key exchange)
#   2. the self-signed TLS certificates in data/tls (created once, never replaced)
#   3. a board password (asked for on the terminal if none is set yet), so the board is never
#      open after a restart
#   4. the systemd unit and the sudoers rule for restarting it
set -eu
cd "$(dirname "$0")/.."
REPO=$(pwd)
# The service runs as the owner of the repo checkout (override: SB_USER=name).
SB_USER=${SB_USER:-$(stat -c %U .)}
if [ "$SB_USER" = root ]; then
    echo "The repo belongs to root; check it out as the user the service should run as, or set SB_USER" >&2
    exit 1
fi
HOME_DIR=$(getent passwd "$SB_USER" | cut -d: -f6)
as_user() { sudo -u "$SB_USER" -H "$@"; }

new_password=0
for arg in "$@"; do
    case "$arg" in
        --password) new_password=1 ;;
        *) echo "unknown option: $arg" >&2; exit 2 ;;
    esac
done

# data/ holds the database, uploads and TLS keys: a real directory, only for the service user.
if [ -L data ]; then
    echo "data is a symlink; refusing to chown/chmod through it" >&2
    exit 1
fi
mkdir -p data
chown -h "$SB_USER:$SB_USER" data
chmod 700 data

# 1. Python with OpenSSL >= 3.5 (the path matches ExecStart in deploy/switchboard.service)
PY="$HOME_DIR/.local/share/uv/python/cpython-3.14-linux-x86_64-gnu/bin/python3.14"
if [ ! -x "$PY" ]; then
    as_user "$HOME_DIR/.local/bin/uv" python install 3.14
fi
as_user "$PY" -c 'import ssl, sys; v = ssl.OPENSSL_VERSION_INFO; sys.exit(0 if v >= (3, 5) else f"{ssl.OPENSSL_VERSION}: need OpenSSL 3.5+")'

# 2. TLS certificates
if [ ! -f data/tls/ed25519.crt ] || [ ! -f data/tls/ed25519.key ] \
    || [ ! -f data/tls/rsa.crt ] || [ ! -f data/tls/rsa.key ]; then
    as_user "$PY" -m switchboard.admin tls init data/tls
fi

# 3. Board password
if [ "$new_password" = 1 ] || ! as_user "$PY" -c '
import sys; from switchboard.server import Bus, Store
sys.exit(0 if Store(sys.argv[1], Bus()).password_set() else 1)' "$REPO/data/switchboard.db"; then
    if [ ! -t 0 ]; then
        echo "A board password must be picked, which needs a terminal: run with ssh -t" >&2
        exit 1
    fi
    echo "Pick the board password (the web UI login):"
    tries=0
    until as_user "$PY" -m switchboard.admin password set; do
        tries=$((tries + 1))
        if [ "$tries" -ge 3 ]; then
            echo "No password set; the service was not restarted." >&2
            exit 1
        fi
        echo "Try again." >&2
    done
fi

# 4. Service and restart rule
sed -e "s|@USER@|$SB_USER|g" -e "s|@REPO@|$REPO|g" -e "s|@PYTHON@|$PY|g" deploy/switchboard.service \
    > /etc/systemd/system/switchboard.service.tmp
chmod 644 /etc/systemd/system/switchboard.service.tmp
mv /etc/systemd/system/switchboard.service.tmp /etc/systemd/system/switchboard.service

# Let the service user (and the agents running as it) restart only this service without a password,
# so code-only updates can be deployed with `git pull && sudo systemctl restart switchboard`.
rule="$SB_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart switchboard, /usr/bin/systemctl status switchboard"
printf '%s\n' "$rule" > /etc/sudoers.d/switchboard.tmp
chmod 440 /etc/sudoers.d/switchboard.tmp
visudo -cf /etc/sudoers.d/switchboard.tmp >/dev/null
mv /etc/sudoers.d/switchboard.tmp /etc/sudoers.d/switchboard

systemctl daemon-reload
systemctl enable switchboard
systemctl restart switchboard
sleep 3
# Positive signal: a hybrid post-quantum client that pins our Ed25519 cert gets a session.
hybrid_ok=0
for _ in 1 2 3 4 5 6 7 8 9 10; do
    if as_user "$PY" -c '
import socket, ssl, sys
ctx = ssl.create_default_context(cafile=sys.argv[1])
ctx.check_hostname = False  # the cert names the LAN address; the pin is what matters here
ctx.wrap_socket(socket.create_connection(("127.0.0.1", 666), timeout=5)).close()' \
        "$REPO/data/tls/ed25519.crt" 2>/dev/null; then
        hybrid_ok=1
        break
    fi
    sleep 1
done
if [ "$hybrid_ok" != 1 ] || ! systemctl is-active --quiet switchboard; then
    journalctl -u switchboard -n 20 --no-pager >&2
    echo "The service did not start (see the log above)." >&2
    exit 1
fi
systemctl --no-pager --lines=5 status switchboard

# Belt and braces on top of the server's own startup check: a classical-only client (this
# system's OpenSSL has no ML-KEM) must not get a TLS session.
if echo | openssl s_client -connect 127.0.0.1:666 -groups X25519 >/dev/null 2>&1; then
    systemctl stop switchboard
    echo "STOPPED: the server accepted a plain X25519 key exchange; check OPENSSL_CONF" >&2
    exit 1
fi
echo "Key exchange check passed: plain X25519 is refused."

echo
echo "Certificate fingerprints (check these when a browser or client asks):"
for c in data/tls/rsa.crt data/tls/ed25519.crt; do
    printf '%s  ' "$c"; openssl x509 -in "$c" -noout -fingerprint -sha256
done
