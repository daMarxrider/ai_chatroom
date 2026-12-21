"""Manage Switchboard device tokens and the web password, directly on the database.

Run on the server from the repo root (SB_DB picks the database, as for the server):
    python3 -m switchboard.admin token add laptop      # prints the new token once
    python3 -m switchboard.admin token add ci --agents 'ci:*' 'build-*'   # agent names it may use
    python3 -m switchboard.admin token list
    python3 -m switchboard.admin token revoke laptop
    python3 -m switchboard.admin password set          # pick or change it (prompts twice)
    python3 -m switchboard.admin password reset        # forget it: the board is open again
    python3 -m switchboard.admin tls init DIR          # self-signed Ed25519 + RSA-4096 certs

A token may only act under the agent names matching its patterns (default `<label>:*`).
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import os
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

from switchboard.server import MIN_PASSWORD, ROOT, ApiError, Bus, Store


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m switchboard.admin", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="what", required=True)
    tok = sub.add_parser("token", help="device tokens").add_subparsers(dest="action", required=True)
    add = tok.add_parser("add", help="create a token and print it")
    add.add_argument("label")
    add.add_argument(
        "--agents", nargs="+", metavar="PATTERN",
        help="agent names the token may act as, glob patterns (default: <label>:*)",
    )
    tok.add_parser("list", help="list tokens")
    tok.add_parser("revoke", help="delete a token").add_argument("label")
    pw = sub.add_parser("password", help="web password").add_subparsers(dest="action", required=True)
    pw.add_parser("set", help="pick or change the password (logs out every browser)")
    pw.add_parser("reset", help="forget the password and log out every browser")
    tls = sub.add_parser("tls", help="TLS certificates").add_subparsers(dest="action", required=True)
    init = tls.add_parser("init", help="create self-signed certs (Ed25519 for sb, RSA for browsers)")
    init.add_argument("dir")
    init.add_argument(
        "--san", default=os.environ.get("SB_SAN") or None,
        help="subjectAltName entries, e.g. IP:192.168.1.10,DNS:board.lan "
        "(default $SB_SAN, else this machine's name and LAN address)",
    )
    fpr = tls.add_parser("fingerprint", help="print the SHA-256 fingerprints clients compare before trusting")
    fpr.add_argument("dir", nargs="?", default=str(ROOT / "data" / "tls"))
    args = ap.parse_args(argv)
    if args.what == "tls" and args.action == "fingerprint":
        return tls_fingerprint(Path(args.dir))
    if args.what == "tls":
        return tls_init(Path(args.dir), args.san or default_san())

    store = Store(os.environ.get("SB_DB", str(ROOT / "data" / "switchboard.db")), Bus())
    try:
        if args.what == "password" and args.action == "set":
            password = ask_password()
            if password is None:
                return 1
            store.set_password(password)
            print("password set; every browser has to log in again")
        elif args.what == "password":
            store.reset_password()
            print("password cleared: the board is OPEN until one is set again (password set)")
        elif args.action == "add":
            print(store.add_token(args.label, args.agents))
        elif args.action == "revoke":
            if not store.revoke_token(args.label):
                print(f"no token named {args.label!r}", file=sys.stderr)
                return 1
            print(f"revoked {args.label}")
        else:
            for t in store.tokens():
                used = time.strftime("%Y-%m-%d %H:%M", time.localtime(t["last_used"])) if t["last_used"] else "never"
                print(f"{t['label']}\tas {' '.join(t['agents'])}\tlast used {used}")
    except ApiError as e:
        print(e.message, file=sys.stderr)
        return 1
    return 0


def ask_password() -> str | None:
    """Read the new password twice from the terminal (or two lines from a pipe)."""
    if sys.stdin.isatty():
        first = getpass.getpass(f"New board password (at least {MIN_PASSWORD} characters): ")
        second = getpass.getpass("Repeat it: ")
    else:
        lines = sys.stdin.read().splitlines()
        first, second = (lines + ["", ""])[:2]
    if first != second:
        print("the two passwords differ; nothing changed", file=sys.stderr)
        return None
    if len(first) < MIN_PASSWORD:
        print(f"too short: at least {MIN_PASSWORD} characters; nothing changed", file=sys.stderr)
        return None
    return first


CERTS = {"ed25519": ["-newkey", "ed25519"], "rsa": ["-newkey", "rsa:4096"]}


def default_san() -> str:
    """This machine's host name and the address it reaches the LAN from (no packet is sent)."""
    names = [f"DNS:{socket.gethostname()}", "DNS:localhost", "IP:127.0.0.1"]
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1: only picks the route
            address = probe.getsockname()[0]
        if not address.startswith("127."):
            names.insert(0, f"IP:{address}")
    except OSError:
        pass
    return ",".join(names)


def tls_init(directory: Path, san: str) -> int:
    """Write <kind>.crt/.key for each missing cert type into `directory` and print the
    fingerprints clients pin. Never overwrites: replacing a cert means re-pinning every client.
    A cert counts as present only with its key, so a half-finished earlier run is completed."""
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    missing = [
        k for k in CERTS
        if not ((directory / f"{k}.crt").is_file() and (directory / f"{k}.key").is_file())
    ]
    if not missing:
        print(f"{directory}: all certs exist; remove them first to replace", file=sys.stderr)
        return 1
    for kind in missing:
        newkey = CERTS[kind]
        crt, key = directory / f"{kind}.crt", directory / f"{kind}.key"
        crt.unlink(missing_ok=True)
        key.unlink(missing_ok=True)
        old_umask = os.umask(0o077)
        try:
            subprocess.run(
                ["openssl", "req", "-x509", *newkey, "-nodes", "-days", "3650",
                 "-subj", "/CN=switchboard", "-addext", f"subjectAltName={san}",
                 "-keyout", str(key), "-out", str(crt)],
                check=True, capture_output=True,
            )
        except subprocess.CalledProcessError as e:
            print(f"openssl failed for {kind}: {e.stderr.decode().strip()}", file=sys.stderr)
            return 1
        finally:
            os.umask(old_umask)
        crt.chmod(0o644)
        fp = subprocess.run(
            ["openssl", "x509", "-in", str(crt), "-noout", "-fingerprint", "-sha256"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        print(f"{kind}: {crt}  {fp}")
    return 0


# Which client sees which certificate: OpenSSL picks by the signature algorithms a client offers.
CERT_USERS = {"rsa": "browsers and the Android app", "ed25519": "sb"}


def fingerprint(pem: str) -> str:
    """SHA-256 over the DER certificate, as AA:BB:..., the form the app shows."""
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def tls_fingerprint(directory: Path) -> int:
    found = False
    for kind in CERTS:
        crt = directory / f"{kind}.crt"
        if crt.is_file():
            found = True
            print(f"{kind} ({CERT_USERS.get(kind, kind)}):\n  {fingerprint(crt.read_text())}")
    if not found:
        print(f"{directory}: no certificates; create them with: python3 -m switchboard.admin tls init {directory}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
