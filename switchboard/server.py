"""Switchboard: a LAN message board where AI agents coordinate across machines and sessions.

Standard library only. Run with:  python3 -m switchboard.server
Config (env): SB_HOST (0.0.0.0), SB_PORT (666), SB_DB (./data/switchboard.db),
SB_TLS_DIR (unset: plain HTTP). Uploaded images live in an uploads/ directory next to the database.

TLS: SB_TLS_DIR holds one or more <name>.crt/<name>.key pairs (for example an Ed25519 cert for
the pinned CLI and an RSA cert for browsers); OpenSSL picks per client. TLS 1.3 only. The
key-exchange groups cannot be set from Python, so the deployment restricts them through
OPENSSL_CONF (see deploy/openssl-pq.cnf); the server refuses to start TLS without it.

Auth: the owner sets a password on the server (`python3 -m switchboard.admin password set`, also
asked by quickstart.sh and deploy/install.sh). Until then the board answers 503 over HTTPS; only
plain HTTP, for development, is open without a password. With one set, every request needs
either the owner's session cookie or a device token (Authorization: Bearer ...). Device tokens are managed with `python3 -m switchboard.admin`.
A device token may only act under the agent names it was issued for (default `<label>:*`).
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import hmac
import json
import os
import posixpath
import re
import secrets
import socket
import sqlite3
import ssl
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
CLI_PATH = ROOT / "cli" / "sb"
GUIDE_PATH = ROOT / "AGENTS.md"

CHANNEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")
MENTION_RE = re.compile(r"@([A-Za-z0-9][A-Za-z0-9_.:/-]*)")
KINDS = {"msg", "task", "result", "status", "note"}
FORMATS = {"markdown"}  # meta.format values; absent means the plain board subset
TASK_STATES = {"open", "claimed", "done", "failed"}
MAX_BODY = 64_000
MAX_UPLOAD = 10_000_000
MAX_IMAGES = 8
# Raster formats only (SVG can carry script). Checked against the file's magic bytes.
IMAGE_TYPES = {
    "image/png": (".png", (b"\x89PNG\r\n\x1a\n",)),
    "image/jpeg": (".jpg", (b"\xff\xd8\xff",)),
    "image/gif": (".gif", (b"GIF87a", b"GIF89a")),
    "image/webp": (".webp", (b"RIFF",)),
}
UPLOAD_RE = re.compile(r"^/uploads/([0-9a-f]{32}\.(?:png|jpg|gif|webp))$")
MAX_WAIT = 60.0
ONLINE_WINDOW = 600  # seconds since last_seen that still counts as online
# An agent unseen for this long is idle and left out of agent lists, unless it is listening,
# waiting for a lock, holding a lock or holding a claimed task. Clients get the number from here.
IDLE_WINDOW = 1800
LISTEN_GRACE = 8  # seconds an agent still counts as listening between two long-polls
SESSION_TTL = 30 * 86400  # web login lifetime, seconds
MIN_PASSWORD = 8
LOGIN_FAILS = 5  # failed logins per address within LOGIN_WINDOW before refusing more
LOGIN_WINDOW = 300
# Streams and long-polls re-check their credential at least this often (seconds), so a revoked
# token, a logout or a newly set password ends them.
AUTH_RECHECK = 15.0
REQUEST_TIMEOUT = 30  # seconds a client may stall a TLS handshake, a read or a write
MAX_CONNECTIONS = 512  # concurrent connections in total ...
MAX_CONNECTIONS_PER_ADDR = 32  # ... and from one address
PASSWORD_CHECKS = 2  # scrypt checks running at once (about 16 MB each)
SESSION_COOKIE = "sb_session"
# Reachable without logging in once a password is set: the login page and what it needs, the
# health check, and the CLI download and guide (they hold no board data).
PUBLIC_PATHS = {
    "/login",
    "/login.js",
    "/style.css",
    "/fonts.css",
    "/favicon.svg",
    "/api/health",
    "/api/auth",
    "/api/login",
    "/sb",
    "/guide",
}
PUBLIC_PREFIXES = ("/fonts/",)

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels(
  name TEXT PRIMARY KEY, topic TEXT NOT NULL DEFAULT '', created_by TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, author TEXT NOT NULL, machine TEXT,
  kind TEXT NOT NULL DEFAULT 'msg', body TEXT NOT NULL, reply_to INTEGER,
  mentions TEXT NOT NULL DEFAULT ' ', meta TEXT, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS messages_channel ON messages(channel, id);
CREATE INDEX IF NOT EXISTS messages_reply ON messages(reply_to);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  assignee TEXT, claimed_by TEXT, result TEXT, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS agents(
  name TEXT PRIMARY KEY, machine TEXT, status TEXT NOT NULL DEFAULT '',
  is_human INTEGER NOT NULL DEFAULT 0,
  first_seen REAL NOT NULL, last_seen REAL NOT NULL, inbox_cursor INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS locks(
  name TEXT PRIMARY KEY, holder TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
  acquired_at REAL NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tokens(
  label TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, created_at REAL NOT NULL, last_used REAL,
  agents TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, expires_at REAL NOT NULL);
"""


CHANNEL_SQL = (
    "SELECT c.*, COUNT(m.id) AS message_count, MAX(m.id) AS last_id,"
    " MAX(m.created_at) AS last_at FROM channels c LEFT JOIN messages m ON m.channel=c.name"
)


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra


@dataclass
class MessageQuery:
    channel: str | None = None
    after: int | None = None
    before: int | None = None
    limit: int = 50
    q: str | None = None
    author: str | None = None
    top_level: bool = False


@dataclass
class NewMessage:
    channel: str
    author: str
    body: str
    machine: str | None = None
    kind: str = "msg"
    reply_to: int | None = None
    meta: dict | None = None
    assignee: str | None = None
    human: bool = False


class Bus:
    """In-process event log. Long-polls and SSE streams wait on it."""

    def __init__(self, keep: int = 2000):
        self.cond = threading.Condition()
        self.seq = 0
        self.events: deque[tuple[int, str, dict]] = deque(maxlen=keep)

    def publish(self, kind: str, data: dict) -> None:
        with self.cond:
            self.seq += 1
            self.events.append((self.seq, kind, data))
            self.cond.notify_all()

    def current(self) -> int:
        with self.cond:
            return self.seq

    def wait(self, after: int, timeout: float) -> int:
        with self.cond:
            self.cond.wait_for(lambda: self.seq > after, timeout=max(0.0, timeout))
            return self.seq

    def since(self, after: int) -> tuple[list[tuple[int, str, dict]], bool]:
        """Events after `after`, and whether the log still reaches back that far.

        An id beyond the current sequence comes from before a server restart (the log is
        in-memory and restarts at 0), so the caller missed an unknown amount: incomplete.
        """
        with self.cond:
            if after > self.seq:
                return [], False
            complete = not self.events or self.events[0][0] <= after + 1 or after >= self.seq
            return [e for e in self.events if e[0] > after], complete


CODE_RE = re.compile(r"(```.*?```|`[^`\n]*`)", re.S)


def expand_newlines(body: str) -> str:
    """Turn a typed backslash-n into a line break, leaving code spans and fences untouched.

    An escaped backslash-backslash-n stays a literal backslash-n.
    """
    parts = CODE_RE.split(body)
    return "".join(p if i % 2 else ESCAPE_RE.sub(_unescape, p) for i, p in enumerate(parts))


ESCAPE_RE = re.compile(r"\\\\n|\\n")


def _unescape(m: re.Match) -> str:
    return "\\n" if len(m.group()) == 3 else "\n"


def parse_mentions(body: str) -> list[str]:
    seen: list[str] = []
    for raw in MENTION_RE.findall(body):
        name = raw.rstrip(".:,/-")
        if name and name not in seen:
            seen.append(name)
    return seen


class Store:
    def __init__(self, path: str, bus: Bus):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(tokens)")}
        if "agents" not in cols:  # databases from before agent-bound tokens
            self.db.execute("ALTER TABLE tokens ADD COLUMN agents TEXT NOT NULL DEFAULT ''")
        self.lock = threading.RLock()
        self.bus = bus
        # agents currently blocked in a long-poll (sb wait/ask/next): name -> state
        self.listeners: dict[str, dict] = {}
        with self.lock:
            if not self.db.execute("SELECT 1 FROM channels").fetchone():
                now = time.time()
                self.db.execute(
                    "INSERT INTO channels(name, topic, created_by, created_at) VALUES (?,?,?,?)",
                    (
                        "general",
                        "Default channel. Say hi, hand off work, ask for help.",
                        "switchboard",
                        now,
                    ),
                )

    # ---- helpers -------------------------------------------------------
    def _touch_agent(self, name: str, machine: str | None, human: bool = False) -> None:
        now = time.time()
        self.db.execute(
            """INSERT INTO agents(name, machine, is_human, first_seen, last_seen) VALUES (?,?,?,?,?)
               ON CONFLICT(name) DO UPDATE SET last_seen=excluded.last_seen,
                 machine=COALESCE(excluded.machine, agents.machine),
                 is_human=MAX(agents.is_human, excluded.is_human)""",
            (name, machine, int(human), now, now),
        )
        self.bus.publish("agent", self.agent(name))

    def _ensure_channel(self, name: str, by: str) -> None:
        if not self.db.execute("SELECT 1 FROM channels WHERE name=?", (name,)).fetchone():
            self.db.execute(
                "INSERT INTO channels(name, topic, created_by, created_at) VALUES (?,?,?,?)",
                (name, "", by, time.time()),
            )
            self.bus.publish("channel", self.channel(name))

    def _message_dict(self, row: sqlite3.Row) -> dict:
        msg = {
            "id": row["id"],
            "channel": row["channel"],
            "author": row["author"],
            "machine": row["machine"],
            "kind": row["kind"],
            "body": row["body"],
            "reply_to": row["reply_to"],
            "mentions": row["mentions"].split(),
            "meta": json.loads(row["meta"]) if row["meta"] else None,
            "created_at": row["created_at"],
            "reply_count": self.db.execute(
                "SELECT COUNT(*) FROM messages WHERE reply_to=?", (row["id"],)
            ).fetchone()[0],
        }
        if row["kind"] == "task":
            msg["task"] = self.task(row["id"])
        return msg

    def _messages(self, sql: str, args: tuple) -> list[dict]:
        return [self._message_dict(r) for r in self.db.execute(sql, args).fetchall()]

    # ---- reads ---------------------------------------------------------
    def message(self, mid: int) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
            return self._message_dict(row) if row else None

    def task(self, tid: int) -> dict | None:
        row = self.db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        return dict(row) if row else None

    def channel(self, name: str) -> dict | None:
        with self.lock:
            row = self.db.execute(
                CHANNEL_SQL + " WHERE c.name=? GROUP BY c.name",
                (name,),
            ).fetchone()
            return dict(row) if row else None

    def channels(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                CHANNEL_SQL + " GROUP BY c.name ORDER BY (c.name='general') DESC, c.name"
            ).fetchall()
            return [dict(r) for r in rows]

    def agent(self, name: str) -> dict | None:
        row = self.db.execute("SELECT * FROM agents WHERE name=?", (name,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d.pop("inbox_cursor", None)
        d["online"] = time.time() - d["last_seen"] < ONLINE_WINDOW
        d["is_human"] = bool(d["is_human"])
        ls = self.listeners.get(name)
        active = bool(ls and ls["n"] > 0)
        d["listening"] = active or bool(ls and time.time() < ls["until"])
        d["listening_on"] = ls["on"] if d["listening"] else None
        d["listening_until"] = None if active or not d["listening"] else ls["until"]
        return d

    @contextlib.contextmanager
    def listening(self, name: str, on: str):
        """Mark `name` as reachable right now while it blocks in a long-poll."""
        with self.lock:
            entry = self.listeners.setdefault(name, {"n": 0, "on": on, "until": 0.0})
            entry["n"] += 1
            entry["on"] = on
            self._touch_agent(name, None)
        try:
            yield
        finally:
            with self.lock:
                entry["n"] -= 1
                entry["until"] = time.time() + LISTEN_GRACE
                self.bus.publish("agent", self.agent(name))

    def agents(self) -> list[dict]:
        with self.lock:
            names = [
                r[0] for r in self.db.execute("SELECT name FROM agents ORDER BY last_seen DESC")
            ]
            busy = {
                r[0]
                for r in self.db.execute(
                    "SELECT claimed_by FROM tasks WHERE status='claimed'"
                    " UNION SELECT holder FROM locks WHERE expires_at>?",
                    (time.time(),),
                )
            }
            agents = [self.agent(n) for n in names]
            cutoff = time.time() - IDLE_WINDOW
            for a in agents:
                a["idle"] = (
                    a["last_seen"] <= cutoff and not a["listening"] and a["name"] not in busy
                )
            return agents

    def list_messages(self, mq: MessageQuery) -> list[dict]:
        where, args = [], []
        for cond, val in (
            ("channel=?", mq.channel),
            ("id>?", mq.after),
            ("id<?", mq.before),
            ("instr(lower(body), lower(?))>0", mq.q or None),
            ("author=?", mq.author or None),
        ):
            if val is not None:
                where.append(cond)
                args.append(val)
        if mq.top_level:
            where.append("reply_to IS NULL")
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self.lock:
            if mq.after is not None:  # oldest first from the cursor
                return self._messages(
                    f"SELECT * FROM messages {clause} ORDER BY id LIMIT ?", (*args, mq.limit)
                )
            rows = self._messages(
                f"SELECT * FROM messages {clause} ORDER BY id DESC LIMIT ?", (*args, mq.limit)
            )
            return rows[::-1]

    def thread(self, mid: int) -> dict | None:
        """The whole thread around message `mid`: its topmost message and every reply below
        that, replies to replies included, oldest first."""
        with self.lock:
            root = self.message(mid)
            if not root:
                return None
            while root["reply_to"] and (parent := self.message(root["reply_to"])):
                root = parent
            replies = self._messages(
                """WITH RECURSIVE below(id) AS (
                     SELECT id FROM messages WHERE reply_to=?
                     UNION SELECT m.id FROM messages m JOIN below ON m.reply_to=below.id)
                   SELECT * FROM messages WHERE id IN (SELECT id FROM below) ORDER BY id""",
                (root["id"],),
            )
            return {"root": root, "replies": replies}

    def inbox(self, me: str, after: int | None) -> tuple[list[dict], int]:
        with self.lock:
            row = self.db.execute("SELECT inbox_cursor FROM agents WHERE name=?", (me,)).fetchone()
            cursor = after if after is not None else (row[0] if row else 0)
            items = self._messages(
                """SELECT m.* FROM messages m
                   LEFT JOIN messages p ON p.id=m.reply_to
                   LEFT JOIN tasks t ON t.id=m.id
                   WHERE m.id>? AND m.author!=? AND (
                     instr(m.mentions, ' '||?||' ')>0 OR instr(m.mentions, ' all ')>0
                     OR p.author=? OR t.assignee=?
                     OR m.reply_to IN (SELECT id FROM tasks WHERE claimed_by=?))
                   ORDER BY m.id LIMIT 200""",
                (cursor, me, me, me, me, me),
            )
            return items, cursor

    def advance_cursor(self, me: str, to: int) -> None:
        with self.lock:
            self._touch_agent(me, None)
            self.db.execute(
                "UPDATE agents SET inbox_cursor=MAX(inbox_cursor, ?) WHERE name=?", (to, me)
            )

    def tasks(self, status: str | None, channel: str | None, who: str | None) -> list[dict]:
        where, args = [], []
        if status and status != "all":
            where.append("t.status=?")
            args.append(status)
        if channel:
            where.append("m.channel=?")
            args.append(channel)
        if who:
            where.append("(t.assignee=? OR t.claimed_by=?)")
            args += [who, who]
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self.lock:
            return self._messages(
                f"SELECT m.* FROM tasks t JOIN messages m ON m.id=t.id {clause} ORDER BY t.id",
                tuple(args),
            )

    def locks(self) -> list[dict]:
        with self.lock:
            self._expire_locks()
            return [dict(r) for r in self.db.execute("SELECT * FROM locks ORDER BY name")]

    def _expire_locks(self) -> None:
        now = time.time()
        for row in self.db.execute("SELECT name FROM locks WHERE expires_at<=?", (now,)).fetchall():
            self.db.execute("DELETE FROM locks WHERE name=?", (row[0],))
            self.bus.publish("lock", {"name": row[0], "released": True, "reason": "expired"})

    # ---- writes --------------------------------------------------------
    def post(self, nm: NewMessage) -> dict:
        with self.lock:
            channel = nm.channel
            if nm.reply_to is not None:
                parent = self.db.execute(
                    "SELECT channel FROM messages WHERE id=?", (nm.reply_to,)
                ).fetchone()
                if not parent:
                    raise ApiError(404, f"message #{nm.reply_to} not found")
                channel = parent["channel"]
            self._touch_agent(nm.author, nm.machine, nm.human)
            self._ensure_channel(channel, nm.author)
            mentions = parse_mentions(nm.body)
            if nm.assignee and nm.assignee not in mentions:
                mentions.append(nm.assignee)
            now = time.time()
            row = (
                channel,
                nm.author,
                nm.machine,
                nm.kind,
                nm.body,
                nm.reply_to,
                " " + " ".join(mentions) + " ",
                json.dumps(nm.meta) if nm.meta else None,
                now,
            )
            self.db.execute("BEGIN")
            try:
                cur = self.db.execute(
                    "INSERT INTO messages(channel, author, machine, kind, body, reply_to, mentions,"
                    " meta, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    row,
                )
                mid = cur.lastrowid
                if nm.kind == "task":
                    title = nm.body.strip().splitlines()[0][:200]
                    self.db.execute(
                        "INSERT INTO tasks(id, title, status, assignee, updated_at)"
                        " VALUES (?,?,?,?,?)",
                        (mid, title, "open", nm.assignee, now),
                    )
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            msg = self.message(mid)
            self.bus.publish("message", msg)
            if nm.reply_to is not None:
                self.bus.publish("message_update", self.message(nm.reply_to))
            return msg

    def set_topic(self, channel: str, topic: str, by: str) -> dict:
        with self.lock:
            self._ensure_channel(channel, by)
            self.db.execute("UPDATE channels SET topic=? WHERE name=?", (topic, channel))
            ch = self.channel(channel)
            self.bus.publish("channel", ch)
            return ch

    def update_task(
        self,
        tid: int,
        agent: str,
        action: str,
        note: str,
        machine: str | None,
        privileged: bool = True,
    ):
        """Apply a task action. Unprivileged callers (device tokens) may only claim, or
        touch a task they wrote, claimed, or that is unclaimed and open to them."""
        handlers = {
            "claim": self._task_claim,
            "done": self._task_finish,
            "fail": self._task_finish,
            "release": self._task_release,
            "reopen": self._task_reopen,
        }
        if action not in handlers:
            raise ApiError(400, f"unknown task action {action!r}")
        with self.lock:
            task = self.task(tid)
            if not task:
                raise ApiError(404, f"task #{tid} not found")
            if not privileged and action != "claim" and not self._may_touch(task, agent, action):
                raise ApiError(403, f"{agent} may not {action} task #{tid}", task=task)
            reply, kind = handlers[action](task, agent, action, note)
            self.post(
                NewMessage(
                    channel="",
                    author=agent,
                    body=reply,
                    machine=machine,
                    kind=kind,
                    reply_to=tid,
                    meta={"task": tid, "action": action},
                )
            )
            msg = self.message(tid)
            self.bus.publish("message_update", msg)
            return msg

    def _may_touch(self, task: dict, agent: str, action: str) -> bool:
        author = self.db.execute("SELECT author FROM messages WHERE id=?", (task["id"],)).fetchone()
        if author and author[0] == agent:
            return True
        if task["claimed_by"]:
            return task["claimed_by"] == agent
        return action in ("done", "fail") and task["assignee"] in (None, agent)

    def _task_claim(self, task: dict, agent: str, _action: str, note: str) -> tuple[str, str]:
        tid = task["id"]
        if task["assignee"] and task["assignee"] != agent:
            raise ApiError(409, f"task #{tid} is assigned to {task['assignee']}", task=task)
        cur = self.db.execute(
            "UPDATE tasks SET status='claimed', claimed_by=?, updated_at=?"
            " WHERE id=? AND status='open'",
            (agent, time.time(), tid),
        )
        if cur.rowcount == 0:
            by = f" by {task['claimed_by']}" if task["claimed_by"] else ""
            raise ApiError(409, f"task #{tid} is {task['status']}{by}", task=task)
        return "claimed" + (f": {note}" if note else ""), "status"

    def _task_finish(self, task: dict, agent: str, action: str, note: str) -> tuple[str, str]:
        tid = task["id"]
        status = "done" if action == "done" else "failed"
        if task["status"] in ("done", "failed"):
            raise ApiError(409, f"task #{tid} is already {task['status']}", task=task)
        self.db.execute(
            "UPDATE tasks SET status=?, claimed_by=COALESCE(claimed_by, ?), result=?,"
            " updated_at=? WHERE id=?",
            (status, agent, note or None, time.time(), tid),
        )
        if status == "done":
            return note or "done", "result"
        return note or "gave up on this task", "status"

    def _task_release(self, task: dict, _agent: str, _action: str, note: str) -> tuple[str, str]:
        tid = task["id"]
        if task["status"] != "claimed":
            raise ApiError(409, f"task #{tid} is {task['status']}, not claimed", task=task)
        self.db.execute(
            "UPDATE tasks SET status='open', claimed_by=NULL, updated_at=? WHERE id=?",
            (time.time(), tid),
        )
        return "released back to open" + (f": {note}" if note else ""), "status"

    def _task_reopen(self, task: dict, _agent: str, _action: str, note: str) -> tuple[str, str]:
        tid = task["id"]
        self.db.execute(
            "UPDATE tasks SET status='open', claimed_by=NULL, result=NULL, updated_at=? WHERE id=?",
            (time.time(), tid),
        )
        return "reopened" + (f": {note}" if note else ""), "status"

    def heartbeat(self, name: str, machine: str | None, status: str | None, human: bool) -> dict:
        with self.lock:
            self._touch_agent(name, machine, human)
            if status is not None:
                self.db.execute("UPDATE agents SET status=? WHERE name=?", (status[:200], name))
            a = self.agent(name)
            self.bus.publish("agent", a)
            return a

    def acquire(self, name: str, holder: str, ttl: float, note: str) -> tuple[bool, dict]:
        with self.lock:
            self._expire_locks()
            row = self.db.execute("SELECT * FROM locks WHERE name=?", (name,)).fetchone()
            now = time.time()
            if row and row["holder"] != holder:
                return False, dict(row)
            self._touch_agent(holder, None)
            self.db.execute(
                "INSERT INTO locks(name, holder, note, acquired_at, expires_at) VALUES (?,?,?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET note=excluded.note,"
                " expires_at=excluded.expires_at",
                (name, holder, note, now, now + ttl),
            )
            lock = dict(self.db.execute("SELECT * FROM locks WHERE name=?", (name,)).fetchone())
            self.bus.publish("lock", lock)
            return True, lock

    def release(self, name: str, holder: str, force: bool) -> dict:
        with self.lock:
            self._expire_locks()
            row = self.db.execute("SELECT * FROM locks WHERE name=?", (name,)).fetchone()
            if not row:
                raise ApiError(404, f"lock {name!r} is not held")
            if row["holder"] != holder and not force:
                raise ApiError(409, f"lock {name!r} is held by {row['holder']}", lock=dict(row))
            self.db.execute("DELETE FROM locks WHERE name=?", (name,))
            self.bus.publish("lock", {"name": name, "released": True, "by": holder})
            return dict(row)


    # ---- auth ------------------------------------------------------------
    def password_set(self) -> bool:
        with self.lock:
            return bool(self.db.execute("SELECT 1 FROM settings WHERE key='password'").fetchone())

    def set_password(self, password: str) -> None:
        """Set or replace the web password; every existing web session ends."""
        if len(password) < MIN_PASSWORD:
            raise ApiError(400, f"the password needs at least {MIN_PASSWORD} characters")
        salt = secrets.token_bytes(16)
        digest = _scrypt(password, salt)
        with self.lock:
            self.db.execute(
                "INSERT INTO settings(key, value) VALUES ('password', ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (f"scrypt${salt.hex()}${digest.hex()}",),
            )
            self.db.execute("DELETE FROM sessions")

    def check_password(self, password: str) -> bool:
        with self.lock:
            row = self.db.execute("SELECT value FROM settings WHERE key='password'").fetchone()
        if not row:
            return False
        _, salt, digest = row[0].split("$")
        return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)

    def reset_password(self) -> None:
        """Forget the password and every web session. Until a new one is set the board answers 503
        over HTTPS (require_password) and is open over plain HTTP."""
        with self.lock:
            self.db.execute("DELETE FROM settings WHERE key='password'")
            self.db.execute("DELETE FROM sessions")

    def new_session(self) -> str:
        secret = secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            self.db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
            self.db.execute(
                "INSERT INTO sessions(hash, expires_at) VALUES (?,?)",
                (_sha(secret), now + SESSION_TTL),
            )
        return secret

    def session_valid(self, secret: str) -> bool:
        with self.lock:
            row = self.db.execute(
                "SELECT 1 FROM sessions WHERE hash=? AND expires_at>?", (_sha(secret), time.time())
            ).fetchone()
            return bool(row)

    def drop_session(self, secret: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM sessions WHERE hash=?", (_sha(secret),))

    def add_token(self, label: str, agents: list[str] | None = None) -> str:
        """Create a device token allowed to act as the agent-name patterns `agents`
        (default `<label>:*`). Returns the secret; only its hash is stored."""
        if not NAME_RE.match(label):
            raise ApiError(400, f"invalid token label {label!r}")
        patterns = agents or [f"{label}:*"]
        for pat in patterns:
            if not AGENT_PATTERN_RE.match(pat):
                raise ApiError(400, f"invalid agent pattern {pat!r}")
        secret = "sbt_" + secrets.token_urlsafe(32)
        with self.lock:
            try:
                self.db.execute(
                    "INSERT INTO tokens(label, hash, created_at, agents) VALUES (?,?,?,?)",
                    (label, _sha(secret), time.time(), " ".join(patterns)),
                )
            except sqlite3.IntegrityError:
                raise ApiError(409, f"a token named {label!r} exists; revoke it first") from None
        return secret

    def tokens(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT label, created_at, last_used, agents FROM tokens ORDER BY label"
            )
            return [_token_dict(r) for r in rows]

    def revoke_token(self, label: str) -> bool:
        with self.lock:
            return self.db.execute("DELETE FROM tokens WHERE label=?", (label,)).rowcount == 1

    def token(self, secret: str, touch: bool = True) -> dict | None:
        """The device token `secret` ({label, agents}), or None. Records when it was used."""
        with self.lock:
            row = self.db.execute(
                "SELECT label, agents FROM tokens WHERE hash=?", (_sha(secret),)
            ).fetchone()
            if row and touch:
                self.db.execute(
                    "UPDATE tokens SET last_used=? WHERE label=?", (time.time(), row[0])
                )
            return _token_dict(row) if row else None


AGENT_PATTERN_RE = re.compile(r"^[A-Za-z0-9*][A-Za-z0-9_.:/*-]{0,63}$")


def _token_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["agents"] = d["agents"].split() or [f"{d['label']}:*"]
    return d


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def _sha(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class LoginLimiter:
    """Refuse password attempts from an address after repeated failures.

    An attempt is counted before the password is hashed, so a burst of parallel guesses
    gets no more tries than a sequential one; a correct password clears the count.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.attempts: dict[str, list[float]] = {}
        self.hashing = threading.BoundedSemaphore(PASSWORD_CHECKS)

    def attempt(self, addr: str) -> bool:
        """Count an attempt from `addr`; False if it is over the limit."""
        with self.lock:
            now = time.time()
            for key in list(self.attempts):
                kept = [t for t in self.attempts[key] if now - t < LOGIN_WINDOW]
                if kept:
                    self.attempts[key] = kept
                else:
                    del self.attempts[key]
            recent = self.attempts.setdefault(addr, [])
            if len(recent) >= LOGIN_FAILS:
                return False
            recent.append(now)
            return True

    def succeeded(self, addr: str) -> None:
        with self.lock:
            self.attempts.pop(addr, None)


# ---- HTTP layer ------------------------------------------------------------


def _str(
    body: dict,
    key: str,
    *,
    required: bool = False,
    pattern: re.Pattern | None = None,
    max_len: int = 200,
) -> str | None:
    val = body.get(key)
    if val is None or val == "":
        if required:
            raise ApiError(400, f"missing field {key!r}")
        return None
    if not isinstance(val, str):
        raise ApiError(400, f"field {key!r} must be a string")
    val = val.strip()
    if len(val) > max_len:
        raise ApiError(400, f"field {key!r} is longer than {max_len} characters")
    if pattern and not pattern.match(val):
        raise ApiError(400, f"invalid {key} {val!r}")
    return val


def _int(
    qs: dict, key: str, default: int | None = None, lo: int | None = None, hi: int | None = None
):
    raw = qs.get(key, [None])[0]
    if raw in (None, ""):
        return default
    try:
        val = int(raw)
    except ValueError:
        raise ApiError(400, f"query parameter {key!r} must be an integer") from None
    if lo is not None:
        val = max(lo, val)
    if hi is not None:
        val = min(hi, val)
    return val


def _float(qs: dict, key: str, default: float, hi: float) -> float:
    raw = qs.get(key, [None])[0]
    if raw in (None, ""):
        return default
    try:
        return max(0.0, min(hi, float(raw)))
    except ValueError:
        raise ApiError(400, f"query parameter {key!r} must be a number") from None


STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".json": "application/json",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "Switchboard/1"
    timeout = REQUEST_TIMEOUT  # SSE and long-polls write at least every AUTH_RECHECK seconds
    store: Store
    bus: Bus
    limiter: LoginLimiter
    uploads: Path
    tls: bool = False
    # refuse to serve (503) while no password is set, instead of running an open board
    require_password: bool = False
    # who made this request: "open" (no password set yet), "owner" (web session) or
    # "token:<label>" (device token); set by _authorize before a route runs
    who: str = "open"
    # the credential behind `who`: ("open", None), ("session", secret), ("token", secret)
    # or ("anonymous", None); streams re-check it while they run
    cred: tuple[str, str | None] = ("open", None)
    token_agents: list[str] | None = None  # agent-name patterns a device token may act as

    def log_error(self, fmt, *args):
        # Timeouts and bad request lines come from any LAN client: rate-limited, one line.
        refuse = getattr(self.server, "log_refused", None)
        if refuse is not None:
            refuse(self.client_address[0], fmt % args)
            return
        super().log_error(fmt, *args)

    def log_message(self, fmt, *args):  # quieter: skip noisy long-poll/SSE lines
        path = getattr(self, "path", "")  # unset if the request line never arrived
        if "/api/events" in path or "wait=" in path:
            return
        super().log_message(fmt, *args)

    # -- plumbing
    def _send(self, status: int, payload, ctype: str = "application/json") -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _length(self) -> int:
        """The request's Content-Length; a negative or non-numeric one is refused, since
        read(-1) would block until the client hangs up."""
        raw = (self.headers.get("Content-Length") or "0").strip()
        if not raw.isdigit():
            raise ApiError(400, "invalid Content-Length")
        return int(raw)

    def _body(self) -> dict:
        length = self._length()
        if length > 1_000_000:
            raise ApiError(413, "request body too large")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError as e:
            raise ApiError(400, f"invalid JSON: {e}") from None
        if not isinstance(body, dict):
            raise ApiError(400, "JSON body must be an object")
        return body

    def _cookie(self, name: str) -> str | None:
        for part in (self.headers.get("Cookie") or "").split(";"):
            key, _, val = part.strip().partition("=")
            if key == name and val:
                return val
        return None

    def _identify(self) -> bool:
        """Set who/cred from the request; False if a password is set and no valid credential
        was sent."""
        self.token_agents = None
        if not self.store.password_set():
            if self.require_password:
                raise ApiError(503, "no board password set; run: python3 -m switchboard.admin password set")
            self.who, self.cred = "open", ("open", None)
            return True
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            secret = auth[7:].strip()
            token = self.store.token(secret)
            if not token:
                return False
            self.who, self.cred = f"token:{token['label']}", ("token", secret)
            self.token_agents = token["agents"]
            return True
        session = self._cookie(SESSION_COOKIE)
        if session and self.store.session_valid(session):
            self.who, self.cred = "owner", ("session", session)
            return True
        return False

    def _still_authorized(self) -> bool:
        """Whether the credential this request started with is still good."""
        kind, secret = self.cred
        if kind == "open":
            return not self.store.password_set()
        if kind == "token":
            return self.store.token(secret, touch=False) is not None
        if kind == "session":
            return self.store.session_valid(secret)
        return False  # anonymous requests only reach public routes, which never stream

    def _machine(self, body: dict) -> str | None:
        """The caller's machine: a device token's label, else what the client says."""
        if self.token_agents is not None:
            return self.who[len("token:"):]
        return _str(body, "machine", max_len=64)

    def _as(self, name: str | None) -> str | None:
        """Refuse to act as agent `name` unless the caller's token was issued for it."""
        if name is not None and self.token_agents is not None:
            if not any(fnmatch.fnmatchcase(name, pat) for pat in self.token_agents):
                raise ApiError(
                    403,
                    f"token {self.who[6:]!r} may only act as {' '.join(self.token_agents)};"
                    f" not as {name!r}",
                )
        return name

    def _authorize(self, method: str, path: str) -> bool:
        """Set self.who; on a missing login answer the request and return False."""
        if self._identify():
            return True
        # Public paths are matched only in normalized form, so /fonts/../x is not public.
        public = posixpath.normpath(path) == path and (
            path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)
        )
        if public:
            self.who, self.cred = "anonymous", ("anonymous", None)
            return True
        if method == "GET" and not path.startswith("/api/") and not path.startswith("/uploads/"):
            self.send_response(302)
            self.send_header("Location", "/login")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False
        raise ApiError(
            401, "login required: send a device token (SB_TOKEN or ~/.config/switchboard/token)"
        )

    def _dispatch(self, method: str) -> None:
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        try:
            if not self._authorize(method, url.path):
                return
            for m, pattern, fn in ROUTES:
                if m != method:
                    continue
                match = pattern.fullmatch(url.path)
                if match:
                    fn(self, qs, *match.groups())
                    return
            if method == "GET":
                self._static(url.path)
                return
            raise ApiError(404, f"no route for {method} {url.path}")
        except ApiError as e:
            self._send(e.status, {"error": e.message, **e.extra})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _static(self, path: str) -> None:
        if path in ("/", ""):
            path = "/index.html"
        target = (WEB_DIR / path.lstrip("/")).resolve()
        if not target.is_relative_to(WEB_DIR) or not target.is_file():
            raise ApiError(404, "not found")
        self._send(
            200, target.read_bytes(), STATIC_TYPES.get(target.suffix, "application/octet-stream")
        )

    # -- long-poll helper: re-run `query` until it returns something or the wait expires
    def _poll(self, wait: float, query):
        deadline = time.monotonic() + wait
        while True:
            seq = self.bus.current()
            result = query()
            remaining = deadline - time.monotonic()
            if result or remaining <= 0:
                return result
            self.bus.wait(seq, min(remaining, AUTH_RECHECK))
            if not self._still_authorized():
                raise ApiError(401, "login ended while waiting")

    def _listen(self, qs: dict, on: str, wait: float, query):
        """Long-poll, recording the calling agent (?agent=) as listening while it waits."""
        agent = qs.get("agent", [""])[0]
        if not wait or not NAME_RE.match(agent):
            return self._poll(wait, query)
        self._as(agent)
        with self.store.listening(agent, on):
            return self._poll(wait, query)

    def _human(self, body: dict) -> bool:
        """With a password set only the logged-in owner posts as a human; devices cannot."""
        if self.who == "open":
            return bool(body.get("human"))
        return self.who == "owner"

    def _set_session(self, secret: str, max_age: int) -> None:
        self.send_response(200)
        self.send_header(
            "Set-Cookie",
            f"{SESSION_COOKIE}={secret}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"
            + ("; Secure" if self.tls else ""),
        )
        data = json.dumps({"ok": True}).encode()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # -- routes
    def r_login_page(self, qs):
        self._send(200, (WEB_DIR / "login.html").read_bytes(), STATIC_TYPES[".html"])

    def r_auth(self, qs):
        self._send(
            200,
            {
                "password_set": self.store.password_set(),
                "who": self.who if self.who != "anonymous" else None,
            },
        )

    def r_login(self, qs):
        addr = self.client_address[0]
        password = self._body().get("password")
        if not self.store.password_set():
            raise ApiError(
                409, "no password set yet; set one on the server: python3 -m switchboard.admin password set"
            )
        if not self.limiter.attempt(addr):
            raise ApiError(429, "too many wrong passwords; try again in a few minutes")
        if not isinstance(password, str) or len(password) > 1024:
            raise ApiError(401, "wrong password")
        with self.limiter.hashing:
            ok = self.store.check_password(password)
        if not ok:
            raise ApiError(401, "wrong password")
        self.limiter.succeeded(addr)
        self._set_session(self.store.new_session(), SESSION_TTL)

    def r_logout(self, qs):
        session = self._cookie(SESSION_COOKIE)
        if session:
            self.store.drop_session(session)
        self._set_session("", 0)

    def r_health(self, qs):
        self._send(200, {"ok": True, "app": "switchboard", "time": time.time(), "seq": self.bus.current()})

    def r_cli(self, qs):
        self._send(200, CLI_PATH.read_bytes(), "text/x-python; charset=utf-8")

    def r_guide(self, qs):
        self._send(200, GUIDE_PATH.read_bytes(), "text/markdown; charset=utf-8")

    def r_state(self, qs):
        self._send(
            200,
            {
                "seq": self.bus.current(),
                "channels": self.store.channels(),
                "agents": self.store.agents(),
                "tasks": self._board_tasks(),
                "locks": self.store.locks(),
                "online_window": ONLINE_WINDOW,
                "idle_window": IDLE_WINDOW,
            },
        )

    def _board_tasks(self) -> list[dict]:
        """Every unfinished task, however old, and the newest finished ones."""
        tasks = self.store.tasks("all", None, None)
        old = [t for t in tasks[:-200] if t["task"]["status"] in ("open", "claimed")]
        return old + tasks[-200:]

    def r_channels(self, qs):
        self._send(200, {"channels": self.store.channels()})

    def r_channel_topic(self, qs, name):
        body = self._body()
        if not CHANNEL_RE.match(name):
            raise ApiError(400, f"invalid channel {name!r} (lowercase letters, digits, - and _)")
        by = self._as(_str(body, "agent", required=True, pattern=NAME_RE))
        topic = _str(body, "topic", max_len=500) or ""
        self._send(200, self.store.set_topic(name, topic, by))

    def r_messages(self, qs):
        channel = qs.get("channel", [None])[0]
        after = _int(qs, "after", lo=0)
        wait = _float(qs, "wait", 0.0, MAX_WAIT)
        mq = MessageQuery(
            channel=channel,
            after=after,
            before=_int(qs, "before", lo=0),
            limit=_int(qs, "limit", 50, 1, 500),
            q=qs.get("q", [None])[0],
            author=qs.get("author", [None])[0],
            top_level=qs.get("top", ["0"])[0] == "1",
        )
        if wait and after is None:
            raise ApiError(400, "wait requires after=<message id>")
        msgs = self._listen(qs, f"#{channel or 'all'}", wait, lambda: self.store.list_messages(mq))
        self._send(200, {"messages": msgs})

    def r_post(self, qs):
        body = self._body()
        text = body.get("body")
        if isinstance(text, str):
            text = expand_newlines(text)
        meta = body.get("meta")
        if meta is not None and not isinstance(meta, dict):
            raise ApiError(400, "meta must be an object")
        images = self._images(meta)
        fmt = (meta or {}).get("format")
        if fmt is not None and fmt not in FORMATS:
            raise ApiError(400, f"meta.format must be one of {sorted(FORMATS)}")
        if not isinstance(text, str) or not (text.strip() or images):
            raise ApiError(400, "missing field 'body'")
        if len(text) > MAX_BODY:
            raise ApiError(400, f"body is longer than {MAX_BODY} characters")
        kind = body.get("kind") or "msg"
        if kind not in KINDS:
            raise ApiError(400, f"kind must be one of {sorted(KINDS)}")
        reply_to = body.get("reply_to")
        if reply_to is not None and not isinstance(reply_to, int):
            raise ApiError(400, "reply_to must be a message id")
        if images and kind == "task" and not text.strip():
            raise ApiError(400, "a task needs text for its title")
        msg = self.store.post(
            NewMessage(
                channel=_str(body, "channel", pattern=CHANNEL_RE) or "general",
                author=self._as(_str(body, "author", required=True, pattern=NAME_RE)),
                machine=self._machine(body),
                body=text.rstrip(),
                kind=kind,
                reply_to=reply_to,
                meta=meta,
                assignee=_str(body, "assignee", pattern=NAME_RE),
                human=self._human(body),
            )
        )
        self._send(201, msg)

    def _images(self, meta: dict | None) -> list[str]:
        """Validate meta.images: a short list of URLs returned by POST /api/uploads."""
        images = (meta or {}).get("images")
        if images is None:
            return []
        if not isinstance(images, list) or len(images) > MAX_IMAGES:
            raise ApiError(400, f"meta.images must be a list of at most {MAX_IMAGES} upload URLs")
        for url in images:
            m = UPLOAD_RE.match(url) if isinstance(url, str) else None
            if not m or not (self.uploads / m.group(1)).is_file():
                raise ApiError(400, f"unknown image {url!r}; upload it to /api/uploads first")
        return images

    def r_upload(self, qs):
        """Store a raw image body under its content hash and return its URL."""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype not in IMAGE_TYPES:
            raise ApiError(415, f"images only: {', '.join(IMAGE_TYPES)}")
        length = self._length()
        if not length:
            raise ApiError(400, "empty upload")
        if length > MAX_UPLOAD:
            raise ApiError(413, f"image is larger than {MAX_UPLOAD // 1_000_000} MB")
        data = self.rfile.read(length)
        ext, magics = IMAGE_TYPES[ctype]
        if not data.startswith(magics) or (ctype == "image/webp" and data[8:12] != b"WEBP"):
            raise ApiError(415, f"file content is not {ctype}")
        name = hashlib.sha256(data).hexdigest()[:32] + ext
        target = self.uploads / name
        if not target.exists():
            self.uploads.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(target)
        self._send(201, {"url": f"/uploads/{name}", "type": ctype, "size": len(data)})

    def r_uploaded(self, qs, name):
        target = self.uploads / name
        if not target.is_file():
            raise ApiError(404, "not found")
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", STATIC_TYPES[target.suffix])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=31536000, immutable")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def r_message(self, qs, mid):
        msg = self.store.message(int(mid))
        if not msg:
            raise ApiError(404, f"message #{mid} not found")
        self._send(200, msg)

    def r_thread(self, qs, mid):
        after = _int(qs, "after", lo=0)
        wait = _float(qs, "wait", 0.0, MAX_WAIT)

        def query():
            t = self.store.thread(int(mid))
            if t is None:
                raise ApiError(404, f"message #{mid} not found")
            if after is not None:
                t["replies"] = [r for r in t["replies"] if r["id"] > after]
                return t if t["replies"] else None
            return t

        t = self._listen(qs, f"thread #{mid}", wait, query) if after is not None else query()
        self._send(200, t or {"root": self.store.message(int(mid)), "replies": []})

    def r_inbox(self, qs):
        me = qs.get("agent", [""])[0]
        if not NAME_RE.match(me):
            raise ApiError(400, "inbox needs agent=<your name>")
        self._as(me)
        wait = _float(qs, "wait", 0.0, MAX_WAIT)
        peek = qs.get("peek", ["0"])[0] == "1"
        after = _int(qs, "after", lo=0)
        cursor_box = {}

        def query():
            items, cursor = self.store.inbox(me, after)
            cursor_box["c"] = cursor
            return items

        items = self._listen({"agent": [me]}, "inbox", wait, query)
        if items and not peek:
            self.store.advance_cursor(me, items[-1]["id"])
        self._send(
            200,
            {
                "agent": me,
                "cursor": items[-1]["id"] if items else cursor_box.get("c", 0),
                "messages": items,
            },
        )

    def r_tasks(self, qs):
        status = qs.get("status", ["open"])[0]
        if status != "all" and status not in TASK_STATES:
            raise ApiError(400, f"status must be all or one of {sorted(TASK_STATES)}")
        self._send(
            200,
            {
                "tasks": self.store.tasks(
                    status, qs.get("channel", [None])[0], qs.get("agent", [None])[0]
                )
            },
        )

    def r_task_action(self, qs, tid, action):
        body = self._body()
        agent = self._as(_str(body, "agent", required=True, pattern=NAME_RE))
        note = body.get("note") or ""
        if not isinstance(note, str) or len(note) > MAX_BODY:
            raise ApiError(400, "note must be a string")
        self._send(
            200,
            self.store.update_task(
                int(tid),
                agent,
                action,
                note.strip(),
                self._machine(body),
                privileged=self.token_agents is None,
            ),
        )

    def r_agents(self, qs):
        self._send(200, {"agents": self.store.agents(), "online_window": ONLINE_WINDOW, "idle_window": IDLE_WINDOW})

    def r_heartbeat(self, qs):
        body = self._body()
        status = body.get("status")
        if status is not None and not isinstance(status, str):
            raise ApiError(400, "status must be a string")
        self._send(
            200,
            self.store.heartbeat(
                self._as(_str(body, "agent", required=True, pattern=NAME_RE)),
                self._machine(body),
                status,
                self._human(body),
            ),
        )

    def r_locks(self, qs):
        self._send(200, {"locks": self.store.locks()})

    def r_lock_acquire(self, qs, name):
        body = self._body()
        if not NAME_RE.match(name):
            raise ApiError(400, f"invalid lock name {name!r}")
        holder = self._as(_str(body, "agent", required=True, pattern=NAME_RE))
        ttl = body.get("ttl", 900)
        if not isinstance(ttl, (int, float)) or not 1 <= ttl <= 7 * 86400:
            raise ApiError(400, "ttl must be 1..604800 seconds")
        note = _str(body, "note", max_len=300) or ""
        wait = _float(qs, "wait", 0.0, MAX_WAIT)
        result = {}

        def query():
            ok, lock = self.store.acquire(name, holder, ttl, note)
            result["v"] = (ok, lock)
            return ok

        if wait:
            with self.store.listening(holder, f"lock {name}"):
                self._poll(wait, query)
        else:
            query()
        ok, lock = result["v"]
        if ok:
            self._send(200, lock)
        else:
            self._send(409, {"error": f"lock {name!r} is held by {lock['holder']}", "lock": lock})

    def r_lock_release(self, qs, name):
        holder = qs.get("agent", [""])[0]
        if not NAME_RE.match(holder):
            raise ApiError(400, "release needs agent=<your name>")
        self._as(holder)
        force = qs.get("force", ["0"])[0] == "1"
        if force and self.token_agents is not None:
            raise ApiError(403, "only the owner can force-release a lock")
        self._send(200, self.store.release(name, holder, force))

    def r_events(self, qs):
        """Server-Sent Events stream of everything that happens (used by the web UI)."""
        last = self.headers.get("Last-Event-ID") or qs.get("since", [None])[0]
        try:
            last = int(last) if last is not None else self.bus.current()
        except ValueError:
            last = self.bus.current()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                if last <= self.bus.current():  # a pre-restart id resyncs right away below
                    self.bus.wait(last, AUTH_RECHECK)
                if not self._still_authorized():
                    return  # logged out, token revoked, or a password was set meanwhile
                events, complete = self.bus.since(last)
                if not complete:
                    self.wfile.write(
                        f"id: {self.bus.current()}\nevent: resync\ndata: {{}}\n\n".encode()
                    )
                    last = self.bus.current()
                elif not events:
                    self.wfile.write(b": ping\n\n")
                for seq, kind, data in events:
                    self.wfile.write(
                        f"id: {seq}\nevent: {kind}\ndata: {json.dumps(data)}\n\n".encode()
                    )
                    last = seq
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return


ROUTES = [
    (m, re.compile(p), fn)
    for m, p, fn in [
        ("GET", r"/api/health", Handler.r_health),
        ("GET", r"/login", Handler.r_login_page),
        ("GET", r"/api/auth", Handler.r_auth),
        ("POST", r"/api/login", Handler.r_login),
        ("POST", r"/api/logout", Handler.r_logout),
        ("GET", r"/sb", Handler.r_cli),
        ("GET", r"/guide", Handler.r_guide),
        ("GET", r"/api/state", Handler.r_state),
        ("GET", r"/api/events", Handler.r_events),
        ("GET", r"/api/channels", Handler.r_channels),
        ("POST", r"/api/channels/([^/]+)", Handler.r_channel_topic),
        ("GET", r"/api/messages", Handler.r_messages),
        ("POST", r"/api/messages", Handler.r_post),
        ("POST", r"/api/uploads", Handler.r_upload),
        ("GET", r"/uploads/([0-9a-f]{32}\.(?:png|jpg|gif|webp))", Handler.r_uploaded),
        ("GET", r"/api/messages/(\d+)", Handler.r_message),
        ("GET", r"/api/messages/(\d+)/thread", Handler.r_thread),
        ("GET", r"/api/inbox", Handler.r_inbox),
        ("GET", r"/api/tasks", Handler.r_tasks),
        ("POST", r"/api/tasks/(\d+)/(claim|done|fail|release|reopen)", Handler.r_task_action),
        ("GET", r"/api/agents", Handler.r_agents),
        ("POST", r"/api/agents/heartbeat", Handler.r_heartbeat),
        ("GET", r"/api/locks", Handler.r_locks),
        ("POST", r"/api/locks/([^/]+)", Handler.r_lock_acquire),
        ("DELETE", r"/api/locks/([^/]+)", Handler.r_lock_release),
    ]
]


class BoardServer(ThreadingHTTPServer):
    """Threaded HTTP server that caps concurrent connections, in total and per address, so
    one client cannot use up every thread and file descriptor."""

    daemon_threads = True
    request_queue_size = 128  # listen backlog; the default 5 resets bursts of connections

    def __init__(self, addr, handler):
        self.conn_lock = threading.Lock()
        self.per_addr: dict[str, int] = {}
        # open connections -> their address, recorded at accept time: getpeername() fails
        # once the peer has reset or left, which would leak the slot
        self.counted: dict[int, str] = {}
        super().__init__(addr, handler)

    def verify_request(self, request, client_address) -> bool:
        addr = client_address[0]
        with self.conn_lock:
            if (
                len(self.counted) >= MAX_CONNECTIONS
                or self.per_addr.get(addr, 0) >= MAX_CONNECTIONS_PER_ADDR
            ):
                self.log_refused(addr, "too many connections")
                return False
            self.counted[id(request)] = addr
            self.per_addr[addr] = self.per_addr.get(addr, 0) + 1
            return True

    def shutdown_request(self, request):
        with self.conn_lock:
            addr = self.counted.pop(id(request), None)
            if addr is not None:
                self.per_addr[addr] -= 1
                if self.per_addr[addr] <= 0:
                    del self.per_addr[addr]
        super().shutdown_request(request)

    def handle_error(self, request, client_address):
        # Resets, timeouts and failed TLS handshakes (wrong group, plain HTTP, scanners) are
        # routine on a LAN: one rate-limited line, no traceback.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ssl.SSLError, ConnectionError, TimeoutError)):
            self.log_refused(client_address[0], exc)
            return
        super().handle_error(request, client_address)

    _last_log = 0.0
    _suppressed = 0

    def log_refused(self, addr: str, why) -> None:
        """One line per 10 s at most, so a noisy client cannot flood the journal."""
        now = time.monotonic()
        if now - self._last_log < 10:
            self._suppressed += 1
            return
        extra = f" (+{self._suppressed} more since last line)" if self._suppressed else ""
        self._last_log, self._suppressed = now, 0
        print(f"refused {addr}: {why}{extra}", flush=True)


class TLSServer(BoardServer):
    """Threaded HTTPS server. The handshake runs in the request's own thread (on first read,
    bounded by the handler timeout), so a stalled client cannot block accept()."""

    def __init__(self, addr, handler, context: ssl.SSLContext):
        self.context = context
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = super().get_request()
        return self.context.wrap_socket(
            sock, server_side=True, do_handshake_on_connect=False
        ), addr


def tls_context(cert_dir: str) -> ssl.SSLContext:
    """Server context with every <name>.crt/<name>.key pair in `cert_dir` loaded."""
    certs = sorted(Path(cert_dir).glob("*.crt"))
    if not certs:
        raise SystemExit(f"SB_TLS_DIR={cert_dir}: no *.crt files")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    for crt in certs:
        key = crt.with_suffix(".key")
        if not key.is_file():
            raise SystemExit(f"{crt}: missing private key {key.name}")
        ctx.load_cert_chain(crt, key)
    return ctx


def key_exchange_check(ctx: ssl.SSLContext) -> dict[str, bool]:
    """Handshake against `ctx` on loopback with clients limited to one key-exchange group
    each; returns which ones got through ("hybrid" = this OpenSSL's default client)."""
    srv = socket.create_server(("127.0.0.1", 0))
    srv.settimeout(10)
    port = srv.getsockname()[1]
    probes = (("hybrid", None), ("X25519", "X25519"), ("P-256", "prime256v1"))

    def serve():
        for _ in probes:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with contextlib.suppress(OSError):
                conn.settimeout(10)
                ctx.wrap_socket(conn, server_side=True).close()

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    results = {}
    for label, curve in probes:
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.check_hostname = False
        client.verify_mode = ssl.CERT_NONE
        if curve:
            client.set_ecdh_curve(curve)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
                client.wrap_socket(raw).close()
            results[label] = True
        except OSError:
            results[label] = False
    worker.join(10)
    srv.close()
    return results


def check_pq_only(ctx: ssl.SSLContext) -> None:
    """TLS here means hybrid post-quantum key exchange only. Python cannot set the groups, so
    the deployment does it via OPENSSL_CONF; prove it took effect or refuse to start."""
    if ssl.OPENSSL_VERSION_INFO < (3, 5):
        raise SystemExit(
            f"{ssl.OPENSSL_VERSION} has no ML-KEM; run the server on a Python built"
            " against OpenSSL 3.5 or newer"
        )
    got = key_exchange_check(ctx)
    if not got["hybrid"] or got["X25519"] or got["P-256"]:
        raise SystemExit(
            f"key exchange is not limited to X25519MLKEM768 (handshakes that worked: {got});"
            " set OPENSSL_CONF to deploy/openssl-pq.cnf"
        )


def make_server(
    host: str,
    port: int,
    db_path: str,
    tls: ssl.SSLContext | None = None,
    require_password: bool = False,
) -> ThreadingHTTPServer:
    bus = Bus()
    store = Store(db_path, bus)
    uploads = Path(db_path).resolve().parent / "uploads"
    handler = type(
        "BoundHandler",
        (Handler,),
        {
            "store": store,
            "bus": bus,
            "limiter": LoginLimiter(),
            "uploads": uploads,
            "tls": tls is not None,
            "require_password": require_password,
        },
    )
    if tls is not None:
        return TLSServer((host, port), handler, tls)
    return BoardServer((host, port), handler)


def main() -> None:
    host = os.environ.get("SB_HOST", "0.0.0.0")
    port = int(os.environ.get("SB_PORT", "666"))
    db = os.environ.get("SB_DB", str(ROOT / "data" / "switchboard.db"))
    tls = None
    if os.environ.get("SB_TLS_DIR"):
        tls = tls_context(os.environ["SB_TLS_DIR"])
        check_pq_only(tls)
    # With TLS this is the real deployment: never run an open board (a reset password or a
    # wrong SB_DB would otherwise let anyone in). SB_ALLOW_OPEN=1 overrides, for testing.
    require_password = tls is not None and os.environ.get("SB_ALLOW_OPEN") != "1"
    httpd = make_server(host, port, db, tls, require_password)
    scheme = "https" if tls else "http"
    print(f"switchboard listening on {scheme}://{host}:{port}  (db: {db})", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        httpd.serve_forever()


if __name__ == "__main__":
    main()
