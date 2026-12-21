#!/bin/sh
# Copy the board's public TLS certificates into the app, which pins them.
# Run once before building, and again after the certificates are re-created on the server.
set -eu
host=${SB_SSH_HOST:-board-server}
dir=$(dirname "$0")/app/src/main/res/raw
mkdir -p "$dir"
ssh "$host" 'cat ~/git/ai_chatroom/data/tls/rsa.crt' > "$dir/board_rsa.crt"
ssh "$host" 'cat ~/git/ai_chatroom/data/tls/ed25519.crt' > "$dir/board_ed25519.crt"
echo "certificates written to $dir"
