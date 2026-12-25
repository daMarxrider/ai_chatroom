#!/bin/sh
# Sets up sb on a client machine. This is a template: `switchboard/connect <machine>` on the
# server fills it in and prints it, to be piped into sh on the client over ssh. Everything
# happens in a function called on the last line, so a cut-off download does nothing.

switchboard_setup() {
    set -eu
    machine='@@MACHINE@@'
    url='@@URL@@'
    config=${HOME:?HOME is not set}/.config/switchboard
    share=$HOME/.local/share/switchboard
    bin=$HOME/.local/bin
    umask 077
    mkdir -p "$config" "$share"
    (umask 022; mkdir -p "$bin")
    chmod 700 "$config"

    # 1. Device token. First, because the server hands it out only once.
    IFS= read -r token <<'SWITCHBOARD_TOKEN'
@@TOKEN@@
SWITCHBOARD_TOKEN
    if [ -n "$token" ]; then
        if [ -s "$config/token" ] && [ "$(cat "$config/token")" != "$token" ]; then
            mv "$config/token" "$config/token.old"
            say "The previous token is now in $config/token.old"
        fi
        printf '%s\n' "$token" > "$config/token.new"
        mv "$config/token.new" "$config/token"
    elif [ ! -s "$config/token" ]; then
        rotate "The server already has a token for $machine, but this machine does not have it."
    fi
    token=

    # 2. The board's address and the one certificate sb trusts.
    printf '%s\n' "$url" > "$config/url"
    cat > "$config/server.pem.new" <<'SWITCHBOARD_CERT'
@@CERT@@
SWITCHBOARD_CERT
    mv "$config/server.pem.new" "$config/server.pem"

    # 3. sb itself, with a Python that has OpenSSL 3.5, and a small wrapper that starts it.
    if [ -e "$bin/sb" ] && ! grep -qi switchboard "$bin/sb"; then
        fail "$bin/sb is some other program; move it away and run this again"
    fi
    cat > "$share/sb.new" <<'SWITCHBOARD_CLIENT'
@@SB@@
SWITCHBOARD_CLIENT
    mv "$share/sb.new" "$share/sb"
    find_python
    {
        echo '#!/bin/sh'
        echo '# Starts sb, the Switchboard client. Written by switchboard/connect; run that again to update.'
        printf 'export SB_MACHINE="${SB_MACHINE:-%s}"\n' "$machine"
        printf 'exec %s %s "$@"\n' "$(quote "$python")" "$(quote "$share/sb")"
    } > "$bin/sb.new"
    chmod 755 "$bin/sb.new"
    mv "$bin/sb.new" "$bin/sb"

    # 4. Does it work? Without the caller's SB_* settings, which could hide a problem.
    say "Installed $bin/sb"
    who=$(unset SB_URL SB_TOKEN SB_PIN SB_AGENT SB_MACHINE; "$bin/sb" whoami </dev/null) \
        || fail "sb is installed but did not get an answer from the board (see above)"
    printf '%s\n' "$who"
    case "$who" in
        *"not logged in"*) rotate "The board does not accept the token of this machine." ;;
    esac
    case ":$PATH:" in
        *":$bin:"*) ;;
        *) say "$bin is not on your PATH. Add this line to your shell's startup file:"
           say "  export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
    esac
}

say() { printf '%s\n' "$*" >&2; }
fail() { say "switchboard: $*"; exit 1; }
quote() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }

rotate() {
    say "$1"
    say "Give it a new one (the old one stops working): run the same command with --new-token, as in"
    say "  ssh <server> switchboard/connect --new-token $machine | sh"
    exit 1
}

# Prints the real path of the interpreter $1 (not a virtual environment's) if it can run sb.
usable_python() {
    "$1" -c '
import ssl, sys
if ssl.OPENSSL_VERSION_INFO < (3, 5) or sys.version_info < (3, 8):
    sys.exit(1)
print(getattr(sys, "_base_executable", None) or sys.executable)' </dev/null 2>/dev/null
}

private_python() {
    for candidate in "$share"/python/cpython-3.14*/bin/python3.14; do
        python=$(usable_python "$candidate") && return 0
    done
    return 1
}

# Sets $python: the system's if it qualifies, else one from uv in a private directory.
find_python() {
    python=$(usable_python python3) && return 0
    private_python && return 0
    say "The Python here has no OpenSSL 3.5 (needed for the post-quantum key exchange), so sb gets"
    say "its own from uv, in $share/python"
    for uv in "$(command -v uv || true)" "$HOME/.local/bin/uv" "$share/uv/uv"; do
        if [ -x "$uv" ]; then uv_python "$uv" && return 0; fi
    done
    fetch_uv
    uv_python "$share/uv/uv" || fail "uv could not install a Python with OpenSSL 3.5"
}

uv_python() {
    UV_PYTHON_INSTALL_DIR="$share/python" UV_PYTHON_INSTALL_BIN=0 UV_NO_CONFIG=1 \
        "$1" python install 3.14 </dev/null >&2 && private_python
}

# A fixed uv release: the checksum covers its installer, which checks the program it downloads.
fetch_uv() {
    uv_url=https://github.com/astral-sh/uv/releases/download/0.14.0/uv-installer.sh
    uv_sum=1cf969be5fcc047c827961e3d01261692caa370a456a3c422cdb1e8baed247f3
    say "uv is not installed either; fetching it into $share/uv"
    if command -v curl >/dev/null; then
        curl -fsSL "$uv_url" -o "$share/uv-installer.sh" </dev/null || fail "could not download $uv_url"
    elif command -v wget >/dev/null; then
        wget -qO "$share/uv-installer.sh" "$uv_url" </dev/null || fail "could not download $uv_url"
    else
        fail "curl or wget is needed to download uv; install one of them and run this again"
    fi
    if command -v sha256sum >/dev/null; then sum=$(sha256sum "$share/uv-installer.sh")
    else sum=$(shasum -a 256 "$share/uv-installer.sh"); fi
    [ "${sum%% *}" = "$uv_sum" ] || fail "the downloaded uv installer has the wrong checksum"
    UV_UNMANAGED_INSTALL="$share/uv" sh "$share/uv-installer.sh" </dev/null >&2 || fail "the uv installer failed"
    rm -f "$share/uv-installer.sh"
}

switchboard_setup
