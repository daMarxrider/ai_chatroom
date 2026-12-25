"""Manage Switchboard device tokens and the web password, directly on the database.

Run on the server from the repo root (SB_DB picks the database, as for the server):
    python3 -m switchboard.admin token add laptop      # prints the new token once
    python3 -m switchboard.admin token add ci --agents 'ci:*' 'build-*'   # agent names it may use
    python3 -m switchboard.admin token list
    python3 -m switchboard.admin token revoke laptop
    python3 -m switchboard.admin password set          # pick or change it (prompts twice)
    python3 -m switchboard.admin password status       # exit 0 if one is set, else 1
    python3 -m switchboard.admin password reset        # forget it: nobody gets in until a new one is set
    python3 -m switchboard.admin tls init DIR          # self-signed Ed25519 + RSA-4096 certs
    cat my.crt my.key | python3 -m switchboard.admin tls import DIR   # your own cert for browsers
    python3 -m switchboard.admin client laptop         # installer for a client (use ./connect)

A token may only act under the agent names matching its patterns (default `<label>:*`).
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import ipaddress
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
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
    pw.add_parser("status", help="exit 0 if a password is set, 1 if not")
    pw.add_parser("reset", help="forget the password and log out every browser")
    tls = sub.add_parser("tls", help="TLS certificates").add_subparsers(dest="action", required=True)
    init = tls.add_parser("init", help="create self-signed certs (Ed25519 for sb, RSA for browsers)")
    init.add_argument("dir")
    init.add_argument(
        "--san", default=os.environ.get("SB_SAN") or None,
        help="subjectAltName entries, e.g. IP:192.168.1.10,DNS:board.lan "
        "(default $SB_SAN, else this machine's name and LAN address)",
    )
    init.add_argument(
        "--replace", action="store_true",
        help="make new ones even if there are some, also in place of an imported one"
        " (the old ones are moved aside; every client has to pin again)",
    )
    fpr = tls.add_parser("fingerprint", help="print the SHA-256 fingerprints clients compare before trusting")
    imp = tls.add_parser("import", help="use your own certificate for browsers and the app (PEM on stdin: certificate, chain, key)")
    chk = tls.add_parser("check", help="exit 1 if existing certificates do not cover an address")
    for p in (fpr, imp, chk):
        p.add_argument("dir", nargs="?", default=os.environ.get("SB_TLS_DIR") or str(ROOT / "data" / "tls"))
    imp.add_argument(
        "--address", default=san_address(os.environ.get("SB_SAN", "")),
        help="IP or name the certificate must cover (default: from $SB_SAN, else any the board already uses)",
    )
    chk.add_argument("--address", required=True)
    cl = sub.add_parser("client", help="print the installer for a client machine (used by ./connect)")
    cl.add_argument("machine")
    cl.add_argument("--address", help="IP or name this client reaches the board at")
    cl.add_argument("--new-token", action="store_true", help="replace the machine's token")
    args = ap.parse_args(argv)
    try:
        if args.what == "tls":
            directory = Path(args.dir)
            if args.action == "fingerprint":
                return tls_fingerprint(directory)
            if args.action == "import":
                return tls_import(directory, sys.stdin.read(), args.address)
            if args.action == "check":
                return tls_check(directory, args.address)
            return tls_init(directory, args.san or default_san(), args.replace)
    except CertError as e:
        print(e, file=sys.stderr)
        return 1

    store = Store(os.environ.get("SB_DB", str(ROOT / "data" / "switchboard.db")), Bus())
    try:
        if args.what == "client":
            print(client_installer(store, args.machine, args.address, args.new_token), end="")
        elif args.what == "password" and args.action == "status":
            is_set = store.password_set()
            print("a password is set" if is_set else "no password is set")
            return 0 if is_set else 1
        elif args.what == "password" and args.action == "set":
            password = ask_password()
            if password is None:
                return 1
            store.set_password(password)
            print("password set; every browser has to log in again")
        elif args.what == "password":
            store.reset_password()
            print("password cleared: over HTTPS the board refuses everyone (503) until one is set again"
                  " (password set); a plain-HTTP development server is OPEN until then")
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
    except CertError as e:
        print(e, file=sys.stderr)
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


def has_pair(directory: Path, kind: str) -> bool:
    return (directory / f"{kind}.crt").is_file() and (directory / f"{kind}.key").is_file()


def set_aside(directory: Path, kinds: list[str]) -> Path | None:
    """Move the pairs named `kinds` to replaced/<time>/, where the server does not load them."""
    files = [f for k in kinds for f in (directory / f"{k}.crt", directory / f"{k}.key") if f.exists()]
    if not files:
        return None
    parent = directory / "replaced"
    parent.mkdir(mode=0o700, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=parent))
    for f in files:
        f.rename(target / f.name)
    return target


def tls_init(directory: Path, san: str, replace: bool = False) -> int:
    """Write <kind>.crt/.key for each missing cert type into `directory` and print the
    fingerprints clients pin. Never overwrites: replacing a cert means re-pinning every client.
    A cert counts as present only with its key, so a half-finished earlier run is completed.
    An imported certificate (tls import) takes the place of the RSA one."""
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    if replace:
        old = set_aside(directory, [OWN, *CERTS])
        if old:
            print(f"moved the previous certificates to {old}")
    missing = [
        k for k in CERTS
        if not has_pair(directory, k) and not (k == "rsa" and has_pair(directory, OWN))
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


# Which client sees which certificate: OpenSSL picks by the signature algorithms a client offers,
# Ed25519 first (SignatureAlgorithms in deploy/openssl-pq.cnf).
OWN = "own"  # the name an imported certificate is stored under
CERT_USERS = {
    OWN: "your own, for browsers and the Android app",
    "rsa": "browsers and the Android app",
    "ed25519": "sb",
}
CERT_RE = re.compile(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", re.S)
KEY_RE = re.compile(r"-----BEGIN ([A-Z ]*)PRIVATE KEY-----.*?-----END \1PRIVATE KEY-----", re.S)


class CertError(Exception):
    pass


def openssl(*args: str, pem: str) -> str:
    """Output of an openssl command fed `pem` on stdin (a key never becomes an argument)."""
    done = subprocess.run(["openssl", *args], input=pem, capture_output=True, text=True)
    if done.returncode != 0:
        raise CertError(f"openssl {args[0]} failed: {done.stderr.strip()}")
    return done.stdout


def leaf(pem: str) -> str:
    """The first certificate of a PEM file: the server's own, any others are its chain."""
    found = CERT_RE.search(pem)
    if not found:
        raise CertError("no PEM certificate found")
    return found.group(0) + "\n"


def cert_names(pem: str) -> list[str]:
    """The IP addresses and DNS names in the certificate's subjectAltName, in order."""
    text = openssl("x509", "-noout", "-ext", "subjectAltName", pem=leaf(pem))
    return [m.group(1) for m in re.finditer(r"(?:DNS|IP Address):([^,\s]+)", text)]


def same_address(name: str, address: str) -> bool:
    """Whether the certificate name covers `address` (a leading *. stands for one label)."""
    try:
        wanted = ipaddress.ip_address(address)
    except ValueError:
        name, address = name.lower(), address.lower().rstrip(".")
        return name == address or (name.startswith("*.") and address.partition(".")[2] == name[2:])
    try:
        return ipaddress.ip_address(name) == wanted
    except ValueError:
        return False


def covers(names: list[str], address: str) -> bool:
    return any(same_address(n, address) for n in names)


def reachable(names: list[str]) -> list[str]:
    """`names` without the ones that only mean this machine itself."""
    return [n for n in names if n.lower() != "localhost" and not n.startswith("127.") and n != "::1"]


def san_address(san: str) -> str | None:
    """The first address of a subjectAltName list such as IP:192.168.1.10,DNS:board.lan."""
    return san.split(",")[0].strip().partition(":")[2] or None


def check_address(address: str) -> None:
    """Refuse what cannot be the host part of the board's URL."""
    try:
        ipaddress.ip_address(address)
        return
    except ValueError:
        pass
    if not re.fullmatch(r"(?=.*[A-Za-z])[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", address):
        raise CertError(f"{address!r} is not an IP address or a host name (give it without https:// and port)")


def tls_import(directory: Path, pem: str, address: str | None) -> int:
    """Install the certificate, chain and key in `pem` for browsers and the Android app, in place
    of the generated RSA one. The Ed25519 certificate stays, so sb's pin survives renewals.
    Nothing is changed unless every check passes; the replaced certificate is moved aside."""
    certs = [c + "\n" for c in dict.fromkeys(CERT_RE.findall(pem))]
    keys = list(dict.fromkeys(m.group(0) + "\n" for m in KEY_RE.finditer(pem)))
    if not certs:
        raise CertError("no PEM certificate found (a .pfx/.p12 or DER file has to be converted with openssl first)")
    if len(keys) != 1:
        raise CertError(f"expected one PEM private key, found {len(keys)}")
    [key] = keys
    if "ENCRYPTED" in key:
        raise CertError("the private key is protected by a passphrase, which the server cannot type in;"
                        " remove it with: openssl pkey -in KEY -out NEWKEY")
    public = openssl("pkey", "-pubout", pem=key)
    match = [c for c in certs if openssl("x509", "-noout", "-pubkey", pem=c) == public]
    if not match:
        raise CertError("the private key does not belong to the certificate")
    cert = match[0]
    chain = cert + "".join(c for c in certs if c != cert)

    about = openssl("pkey", "-pubin", "-noout", "-text", pem=public)
    if "Modulus:" not in about and "prime256v1" not in about and "secp384r1" not in about:
        raise CertError("browsers need an RSA key or an ECDSA one on P-256 or P-384; this key is neither")
    dates = dict(
        line.split("=", 1) for line in openssl("x509", "-noout", "-dates", pem=cert).splitlines() if "=" in line
    )
    if ssl.cert_time_to_seconds(dates["notAfter"]) <= time.time():
        raise CertError(f"the certificate expired on {dates['notAfter']}")
    if ssl.cert_time_to_seconds(dates["notBefore"]) > time.time():
        raise CertError(f"the certificate is not valid before {dates['notBefore']}")

    names = cert_names(cert)
    if address:
        check_address(address)
        wanted = [address]
    else:
        sb_crt = directory / "ed25519.crt"
        wanted = reachable(cert_names(sb_crt.read_text()) if sb_crt.is_file()
                           else [san_address(n) or "" for n in default_san().split(",")])
    if not any(covers(names, w) for w in wanted):
        raise CertError(f"the certificate does not cover {' or '.join(wanted) or 'any address of this board'}, only:"
                        f" {', '.join(names) or 'nothing (no subjectAltName)'}; name the address it is for with --address")

    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    crt_file, key_file = directory / f"{OWN}.crt", directory / f"{OWN}.key"
    if has_pair(directory, OWN) and crt_file.read_text() == chain and key_file.read_text() == key:
        print(f"this certificate is already in use (valid until {dates['notAfter']})")
        return 0
    with tempfile.TemporaryDirectory(dir=directory) as tmp:  # mode 700, on the same file system
        new_crt, new_key = Path(tmp) / "crt", Path(tmp) / "key"
        new_crt.write_text(chain)
        new_key.touch(mode=0o600)
        new_key.write_text(key)
        try:
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(new_crt, new_key)
        except ssl.SSLError as e:
            raise CertError(f"OpenSSL does not accept this certificate: {e.reason or e}") from None
        old = set_aside(directory, [OWN, "rsa"])
        new_key.rename(key_file)
        new_crt.rename(crt_file)
    crt_file.chmod(0o644)
    print(f"{OWN}: {crt_file}  valid until {dates['notAfter']}  {fingerprint(cert)}")
    if old:
        print(f"moved the previous certificate to {old}")
    print("restart the server to use it")
    return 0


def tls_check(directory: Path, address: str) -> int:
    """Whether the board can be given `address`: its browser certificate (the imported one, else
    the generated one) has to cover it. No certificate yet is fine: it is made for the address."""
    check_address(address)
    for kind in (OWN, "rsa"):
        if has_pair(directory, kind):
            names = cert_names((directory / f"{kind}.crt").read_text())
            if covers(names, address):
                return 0
            raise CertError(f"the board's certificate is for {', '.join(names)}, not {address};"
                            " import one that covers it, or make new ones with tls init --replace --san")
    return 0


def fingerprint(pem: str) -> str:
    """SHA-256 over the DER certificate, as AA:BB:..., the form the app shows."""
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf(pem))).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def tls_fingerprint(directory: Path) -> int:
    found = False
    for kind, users in CERT_USERS.items():
        crt = directory / f"{kind}.crt"
        if crt.is_file():
            found = True
            print(f"{kind} ({users}):\n  {fingerprint(crt.read_text())}")
    if not found:
        print(f"{directory}: no certificates; create them with: python3 -m switchboard.admin tls init {directory}", file=sys.stderr)
        return 1
    return 0


PORT = 666  # where clients reach the board, however the server itself is run


def client_address(pinned: str, address: str | None) -> str:
    """The address sb uses: `address`, else the board's own ($SB_SAN), else the first one in the
    certificate sb pins. sb checks the name too, so it has to be in that certificate."""
    names = cert_names(pinned)
    if address:
        check_address(address)
        if not covers(names, address):
            raise CertError(f"the certificate sb pins does not cover {address}, only: {', '.join(names)}")
        return address
    saved = san_address(os.environ.get("SB_SAN", ""))
    if saved and covers(names, saved):
        return saved
    usable = [n for n in reachable(names) if not n.startswith("*")]
    if not usable:
        raise CertError(f"the certificate sb pins names no address other machines can use, only: {', '.join(names)}")
    return usable[0]


def client_installer(store: Store, machine: str, address: str | None, new_token: bool) -> str:
    """The sh script that sets up `machine`: sb, the pinned certificate, the address and, if the
    machine has none yet, a new device token. The token appears nowhere but in this output."""
    machine = machine.split(".")[0]  # sb names agents after the short host name
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}", machine):
        raise CertError(f"{machine!r} is not a machine name (letters, digits, - and _)")
    directory = Path(os.environ.get("SB_TLS_DIR") or ROOT / "data" / "tls")
    try:
        pinned = leaf((directory / "ed25519.crt").read_text())
        client = (ROOT / "cli" / "sb").read_text()
        script = (ROOT / "deploy" / "client-install.sh").read_text()
    except OSError as e:
        raise CertError(f"cannot read {e.filename}: {e.strerror}") from None
    host = client_address(pinned, address)
    url = f"https://{f'[{host}]' if ':' in host else host}:{PORT}"

    # Last, so that no token is created or replaced when something above failed.
    old = next((t for t in store.tokens() if t["label"] == machine), None)
    token = ""
    if old and new_token:
        store.revoke_token(machine)
    if not old or new_token:
        token = store.add_token(machine, old["agents"] if old else None)
    values = {"MACHINE": machine, "URL": url, "TOKEN": token, "CERT": pinned.strip(), "SB": client.strip("\n")}
    return re.sub(r"@@([A-Z]+)@@", lambda m: values[m.group(1)], script)


if __name__ == "__main__":
    sys.exit(main())
