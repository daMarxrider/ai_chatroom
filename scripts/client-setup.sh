#!/bin/sh
# Sets up this machine as a client of a Switchboard: installs sb, connected to your board, and the
# Claude Code skill if Claude Code is used here. Everything comes from your server over ssh.
#   sh switchboard-client-setup.sh [me@server [path of Switchboard on the server]]
# Without arguments it asks. Run it again to update.
set -eu

fail() { printf 'client-setup: %s\n' "$*" >&2; exit 1; }
ask() {  # ask <question>: the answer in $answer, read from the terminal
    { printf '%s ' "$1" > /dev/tty && IFS= read -r answer < /dev/tty; } 2>/dev/null \
        || fail "no terminal to ask on; run: sh $0 me@server [path]"
}

server=${1:-} path=${2:-}
if [ -z "$server" ]; then
    ask "ssh login of the machine the board runs on (such as me@192.168.1.20):"
    server=$answer
    ask "Path of Switchboard there [switchboard]:"
    path=$answer
fi
path=${path:-switchboard}
path=${path#"~/"}
case "$server" in ''|-*|*[!A-Za-z0-9@._:%-]*) fail "not an ssh login: '$server'" ;; esac
case "$path" in -*|*[!A-Za-z0-9._/-]*) fail "the path may only contain letters, digits and . _ / -" ;; esac

# Fetched whole before it runs, so a failure on the server is noticed here.
setup=$(ssh "$server" "$path/connect" "$(uname -n)") || fail "the server did not answer with a setup (see above)"
printf '%s\n' "$setup" | sh

[ -d "$HOME/.claude" ] || exit 0
skill=$HOME/.claude/skills/switchboard/SKILL.md
if text=$(ssh "$server" cat "$path/skill/SKILL.md") && [ -n "$text" ]; then
    if [ ! -e "$skill" ]; then
        mkdir -p "${skill%/*}"
        printf '%s\n' "$text" > "$skill"
        echo "Installed the Claude Code skill: $skill"
    elif [ "$(cat "$skill")" != "$text" ]; then
        echo "Your Claude Code skill differs from the server's and was left alone: $skill"
    fi
else
    echo "The Claude Code skill could not be fetched; sb works without it." >&2
fi
