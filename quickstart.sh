#!/bin/sh
# Start or update Switchboard with Docker. Safe to run again, for example after `git pull`.
#   --address NAME          the IP or name clients use (default: this machine's LAN address)
#   --cert FILE --key FILE  your own certificate (PEM, with its chain) for browsers and the app,
#                           instead of the random self-signed one; run it again to renew
# The first run creates the certificates and asks for the board password; a script can pipe the
# password in instead: printf '%s\n' "$password" | ./quickstart.sh
set -eu

fail() { printf 'quickstart: %s\n' "$*" >&2; exit 1; }
usage() { sed -n '3,5s/^# \{0,1\}//p' "$0" >&2; exit 2; }

address='' cert='' key=''
while [ $# -gt 0 ]; do
    case "$1" in
        --address|--cert|--key)
            [ $# -ge 2 ] && [ -n "$2" ] || usage
            case "$1" in --address) address=$2 ;; --cert) cert=$2 ;; *) key=$2 ;; esac
            shift ;;
        *) usage ;;
    esac
    shift
done
if [ -n "$cert$key" ]; then
    [ -n "$cert" ] && [ -n "$key" ] || fail "--cert and --key belong together"
    for f in "$cert" "$key"; do
        [ -r "$f" ] && [ ! -d "$f" ] || fail "cannot read $f"
    done
    # The paths are relative to the caller's directory, which is left next.
    case "$cert" in /*) ;; *) cert=$PWD/$cert ;; esac
    case "$key" in /*) ;; *) key=$PWD/$key ;; esac
fi
case "$address" in
    *[!A-Za-z0-9.:-]*) fail "--address takes an IP address or a host name, without https:// or a port" ;;
esac
cd "$(dirname "$0")"

# 1. Docker
command -v docker >/dev/null || fail "Docker is not installed: https://docs.docker.com/engine/install/"
docker compose version >/dev/null 2>&1 \
    || fail "the Docker Compose plugin (v2) is missing: https://docs.docker.com/compose/install/"
docker info >/dev/null 2>&1 \
    || fail "cannot talk to Docker: it is not running, or $(id -un) may not use it ('docker info' says why)"

# 2. The address: --address, else the one saved in .env, else the LAN address of this machine
#    (the source address of its default route; no packet is sent).
detected=$(ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
saved=''
[ ! -f .env ] || saved=$(sed -n "s/^SB_SAN=//p" .env | tail -n 1 | tr -d "\"' ")
if [ -n "$address" ]; then
    case "$address" in
        *:*) san=IP:$address ;;
        *[!0-9.]*) san=DNS:$address ;;
        *) san=IP:$address ;;
    esac
elif [ -n "$saved" ]; then
    san=$saved
elif [ -n "$detected" ]; then
    san=IP:$detected
else
    fail "cannot find this machine's LAN address; give it with --address"
fi
address=${san%%,*}
address=${address#*:}
if [ "$san" = "$saved" ] && [ -n "$detected" ] && [ "$san" != "IP:$detected" ] && [ "${san#IP:}" != "$san" ]; then
    echo "Note: the board is set up for $address, but this machine's address is now $detected." >&2
fi
export SB_SAN="$san"  # for compose.yaml; the same as in .env once that is written

# 3. Image and certificates. The checks run before anything is changed.
docker compose build </dev/null || fail "the image could not be built (see above)"
tls() { docker compose run --rm -T --no-deps --entrypoint python3 switchboard -m switchboard.admin tls "$@"; }
recreate=''
if [ -n "$cert" ]; then  # over stdin, so file permissions do not matter in the container
    { cat "$cert"; echo; cat "$key"; } | tls import --address "$address" \
        || fail "the certificate was not installed; nothing was changed"
    recreate=--force-recreate
elif [ "$san" != "$saved" ]; then
    tls check --address "$address" </dev/null || {
        echo "Either keep the old address (--address), or make new certificates for the new one, which" >&2
        echo "every browser, app and agent machine then has to trust again:" >&2
        echo "  docker compose run --rm --entrypoint python3 switchboard -m switchboard.admin tls init /data/tls --replace --san $san" >&2
        fail "the board was not changed"
    }
fi
if [ "$san" != "$saved" ]; then
    rest=$( [ ! -f .env ] || grep -v '^SB_SAN=' .env || true)
    printf '%s\n' ${rest:+"$rest"} "SB_SAN=$san" > .env
fi

# 4. Start
if ! out=$(docker compose up -d $recreate </dev/null 2>&1); then
    printf '%s\n' "$out" >&2
    case "$out" in
        *"privileged port"*|*"permission denied"*)
            fail "Docker may not open port 666, which is normal for rootless Docker. Allow it with
  echo net.ipv4.ip_unprivileged_port_start=666 | sudo tee /etc/sysctl.d/50-switchboard.conf && sudo sysctl --system
and run this again" ;;
        *"already allocated"*|*"already in use"*)
            fail "port 666 is taken by another program (sudo ss -ltnp 'sport = :666' shows which); stop it and run this again" ;;
    esac
    fail "the board could not be started (see above)"
fi
echo "Waiting for the board ..."
tries=0
# A real handshake with the certificate sb pins, from inside the container.
until docker compose exec -T switchboard python3 -c '
import os, socket, ssl
ctx = ssl.create_default_context(cafile=os.environ["SB_TLS_DIR"] + "/ed25519.crt")
ctx.check_hostname = False
port = int(os.environ["SB_PORT"])
ctx.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=5)).close()' </dev/null >/dev/null 2>&1; do
    tries=$((tries + 1))
    if [ "$tries" -ge 30 ]; then
        docker compose logs --tail 20 switchboard >&2
        fail "the board does not answer (its log is above)"
    fi
    sleep 1
done

# 5. Board password, only if there is none yet
if ! docker compose exec -T switchboard python3 -m switchboard.admin password status </dev/null >/dev/null; then
    if [ -t 0 ]; then
        echo "Pick the board password (the web login):"
        tries=0
        until docker compose exec switchboard python3 -m switchboard.admin password set; do
            tries=$((tries + 1))
            [ "$tries" -lt 3 ] || fail "no password set; until there is one the board refuses everyone. Run this again"
        done
    else
        IFS= read -r password || [ -n "$password" ] \
            || fail "the board needs a password; run this on a terminal, or pipe the password in"
        printf '%s\n%s\n' "$password" "$password" \
            | docker compose exec -T switchboard python3 -m switchboard.admin password set \
            || fail "no password set; until there is one the board refuses everyone. Run this again"
    fi
fi

# 6. What to do next
case "$address" in *:*) host="[$address]" ;; *) host=$address ;; esac
here=$(pwd -P)
case "$here" in "$HOME"/*) here=${here#"$HOME"/} ;; esac
cat <<MESSAGE

Switchboard is running: https://$host:666

Its certificates, to compare when a browser or the Android app asks:
$(docker compose exec -T switchboard python3 -m switchboard.admin tls fingerprint </dev/null)

On each machine with agents, run this (with the user and name you use for ssh to this machine):
  ssh ${SUDO_USER:-$(id -un)}@$address $here/connect "\$(uname -n)" | sh
MESSAGE
