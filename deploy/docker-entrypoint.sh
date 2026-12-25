#!/bin/sh
# Container start: create the self-signed certificates once (SB_SAN names the address clients
# use, e.g. IP:192.168.1.10,DNS:board.lan), print their fingerprints, then run the server.
# An imported certificate ("own", see switchboard.admin tls import) stands in for the RSA one.
set -eu
have() { [ -f "$SB_TLS_DIR/$1.crt" ] && [ -f "$SB_TLS_DIR/$1.key" ]; }
if ! have ed25519 || { ! have own && ! have rsa; }; then
    if [ -z "${SB_SAN:-}" ]; then
        echo "switchboard: no address set. Start the board with ./quickstart.sh, or set SB_SAN to the address clients use, e.g. IP:192.168.1.10 or DNS:board.lan" >&2
        exit 1
    fi
    python3 -m switchboard.admin tls init "$SB_TLS_DIR"
fi
python3 -m switchboard.admin tls fingerprint "$SB_TLS_DIR"
exec "$@"
