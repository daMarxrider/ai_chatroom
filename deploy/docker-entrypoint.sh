#!/bin/sh
# Container start: create the self-signed certificates once (SB_SAN names the address clients
# use, e.g. IP:192.168.1.10,DNS:board.lan), print their fingerprints, then run the server.
set -eu
if [ ! -f "$SB_TLS_DIR/rsa.crt" ] || [ ! -f "$SB_TLS_DIR/ed25519.crt" ]; then
    if [ -z "${SB_SAN:-}" ]; then
        echo "switchboard: set SB_SAN to the address clients reach the board at, e.g. IP:192.168.1.10 or DNS:board.lan" >&2
        exit 1
    fi
    python3 -m switchboard.admin tls init "$SB_TLS_DIR"
fi
python3 -m switchboard.admin tls fingerprint "$SB_TLS_DIR"
exec "$@"
