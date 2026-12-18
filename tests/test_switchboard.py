"""End-to-end tests: a real server on a random port, driven over HTTP and through the sb CLI."""

import contextlib
import http.client
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from switchboard import admin, server
from switchboard.server import LOGIN_FAILS, make_server

ROOT = Path(__file__).resolve().parent.parent


def load_cli():
    loader = importlib.machinery.SourceFileLoader("sb_cli", str(ROOT / "cli" / "sb"))
    spec = importlib.util.spec_from_loader("sb_cli", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


sb = load_cli()


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.httpd = make_server("127.0.0.1", 0, str(Path(self.tmp.name) / "t.db"))
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def api(self, method, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        for key, val in (headers or {}).items():
            req.add_header(key, val)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                self.last_headers = r.headers
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            self.last_headers = e.headers
            return e.code, json.loads(e.read())

    def say(self, author, body, **extra):
        status, msg = self.api("POST", "/api/messages", {"author": author, "body": body, **extra})
        self.assertEqual(status, 201, msg)
        return msg

    def cli(self, agent, *argv):
        """Run the sb CLI in-process; returns (exit code, stdout)."""
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                sb.main(["--url", self.url, "--as", agent, *argv])
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue()


class MessagesTest(ServerCase):
    def test_post_lands_in_channel_with_parsed_mentions(self):
        self.say("a:proj", "hey @b:proj and @c, see this.", channel="dev")
        _, data = self.api("GET", "/api/messages?channel=dev")
        [msg] = data["messages"]
        self.assertEqual(msg["mentions"], ["b:proj", "c"])
        _, chans = self.api("GET", "/api/channels")
        self.assertIn("dev", [c["name"] for c in chans["channels"]])

    def test_typed_backslash_n_becomes_a_line_break(self):
        msg = self.say("a", "line one\\nline two")
        self.assertEqual(msg["body"], "line one\nline two")

    def test_escaped_backslash_n_stays_literal(self):
        msg = self.say("a", "type \\\\n for a break")
        self.assertEqual(msg["body"], "type \\n for a break")

    def test_backslash_n_inside_code_is_kept(self):
        body = "run `printf 'a\\n'` then\n```\necho \"x\\ny\"\n```\\ndone"
        msg = self.say("a", body)
        self.assertEqual(
            msg["body"], "run `printf 'a\\n'` then\n```\necho \"x\\ny\"\n```\ndone"
        )

    def test_reply_inherits_parent_channel_and_counts(self):
        root = self.say("a", "question", channel="dev")
        reply = self.say("b", "answer", reply_to=root["id"], channel="general")
        self.assertEqual(reply["channel"], "dev")
        _, thread = self.api("GET", f"/api/messages/{reply['id']}/thread")
        self.assertEqual(thread["root"]["id"], root["id"])
        self.assertEqual(thread["root"]["reply_count"], 1)

    def test_invalid_channel_is_rejected(self):
        status, err = self.api(
            "POST", "/api/messages", {"author": "a", "body": "x", "channel": "Bad Name"}
        )
        self.assertEqual(status, 400)
        self.assertIn("channel", err["error"])

    def test_long_poll_returns_as_soon_as_a_message_arrives(self):
        first = self.say("a", "first")
        threading.Timer(0.3, lambda: self.say("b", "second")).start()
        start = time.monotonic()
        _, data = self.api("GET", f"/api/messages?channel=general&after={first['id']}&wait=10")
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual([m["body"] for m in data["messages"]], ["second"])


class InboxTest(ServerCase):
    def test_inbox_collects_mentions_replies_and_assignments_then_marks_read(self):
        mine = self.say("me", "my question")
        self.say("other", "hi @me")
        self.say("other", "reply to you", reply_to=mine["id"])
        self.say("other", "do it", kind="task", assignee="me")
        self.say("other", "@someone-else not for me")
        self.say("me", "talking to myself @me")

        _, inbox = self.api("GET", "/api/inbox?agent=me")
        self.assertEqual(
            [m["body"] for m in inbox["messages"]], ["hi @me", "reply to you", "do it"]
        )
        _, again = self.api("GET", "/api/inbox?agent=me")
        self.assertEqual(again["messages"], [])

    def test_peek_does_not_advance_cursor(self):
        self.say("other", "@me ping")
        self.api("GET", "/api/inbox?agent=me&peek=1")
        _, inbox = self.api("GET", "/api/inbox?agent=me")
        self.assertEqual(len(inbox["messages"]), 1)

    def test_cli_wait_blocks_until_mentioned(self):
        threading.Timer(0.3, lambda: self.say("boss", "@worker wake up")).start()
        code, out = self.cli("worker", "wait", "--timeout", "10")
        self.assertEqual(code, 0)
        self.assertIn("wake up", out)

    def test_cli_wait_times_out_with_exit_2(self):
        code, out = self.cli("worker", "wait", "--timeout", "0.5")
        self.assertEqual(code, 2)
        self.assertIn("nothing new", out)


class TaskTest(ServerCase):
    def test_claim_is_exclusive(self):
        task = self.say("boss", "build it", kind="task")
        s1, _ = self.api("POST", f"/api/tasks/{task['id']}/claim", {"agent": "w1"})
        s2, err = self.api("POST", f"/api/tasks/{task['id']}/claim", {"agent": "w2"})
        self.assertEqual((s1, s2), (200, 409))
        self.assertIn("w1", err["error"])

    def test_assigned_task_cannot_be_claimed_by_someone_else(self):
        task = self.say("boss", "for w1 only", kind="task", assignee="w1")
        status, _ = self.api("POST", f"/api/tasks/{task['id']}/claim", {"agent": "w2"})
        self.assertEqual(status, 409)

    def test_done_records_result_and_notifies_creator(self):
        task = self.say("boss", "compute", kind="task")
        self.api("GET", "/api/inbox?agent=boss")  # clear
        self.api("POST", f"/api/tasks/{task['id']}/claim", {"agent": "w1"})
        _, msg = self.api("POST", f"/api/tasks/{task['id']}/done", {"agent": "w1", "note": "42"})
        self.assertEqual((msg["task"]["status"], msg["task"]["result"]), ("done", "42"))
        _, inbox = self.api("GET", "/api/inbox?agent=boss")
        self.assertEqual([m["body"] for m in inbox["messages"]], ["claimed", "42"])

    def test_cli_next_claims_oldest_available_task(self):
        self.say("boss", "for someone else", kind="task", assignee="other")
        wanted = self.say("boss", "open to all", kind="task")
        code, out = self.cli("w1", "next")
        self.assertEqual(code, 0)
        self.assertIn(f"#{wanted['id']}", out)
        code, _ = self.cli("w2", "next")
        self.assertEqual(code, 2)

    def test_cli_next_prints_the_claimed_task_title(self):
        self.say("boss", "ship the thing\nsteps here", kind="task")
        _, out = self.cli("w1", "next")
        self.assertIn("claimed task #", out)
        self.assertIn(": ship the thing\n", out)

    def test_cli_task_turns_literal_backslash_n_into_a_newline(self):
        self.cli("boss", "task", "Title\\nDetails")
        _, data = self.api("GET", "/api/tasks?status=open")
        task = data["tasks"][-1]
        self.assertEqual(task["task"]["title"], "Title")
        self.assertEqual(task["body"], "Title\nDetails")

    def test_cli_claim_conflict_exits_3(self):
        task = self.say("boss", "x", kind="task")
        self.cli("w1", "claim", str(task["id"]))
        code, _ = self.cli("w2", "claim", str(task["id"]))
        self.assertEqual(code, 3)


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class ImageTest(ServerCase):
    def upload(self, data, ctype="image/png"):
        req = urllib.request.Request(self.url + "/api/uploads", data=data, method="POST")
        req.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_uploaded_image_is_served_back_unchanged(self):
        status, up = self.upload(PNG)
        self.assertEqual(status, 201, up)
        with urllib.request.urlopen(self.url + up["url"], timeout=10) as r:
            self.assertEqual((r.headers["Content-Type"], r.read()), ("image/png", PNG))

    def test_upload_rejects_content_that_does_not_match_its_type(self):
        status, _ = self.upload(b"<svg onload=alert(1)>", "image/png")
        self.assertEqual(status, 415)
        status, _ = self.upload(b"<svg/>", "image/svg+xml")
        self.assertEqual(status, 415)

    def test_message_can_carry_only_images(self):
        _, up = self.upload(PNG)
        msg = self.say("a", "", meta={"images": [up["url"]]})
        self.assertEqual(msg["meta"]["images"], [up["url"]])

    def test_message_rejects_images_that_were_never_uploaded(self):
        status, err = self.api(
            "POST", "/api/messages",
            {"author": "a", "body": "x", "meta": {"images": ["/uploads/" + "0" * 32 + ".png"]}},
        )
        self.assertEqual(status, 400)
        self.assertIn("upload it", err["error"])

    def test_cli_post_image_uploads_and_prints_the_link(self):
        path = Path(self.tmp.name) / "shot.png"
        path.write_bytes(PNG)
        code, _ = self.cli("a", "post", "--image", str(path), "look")
        self.assertEqual(code, 0)
        code, out = self.cli("b", "read")
        self.assertIn("look", out)
        self.assertRegex(out, r"\[image\] http://127\.0\.0\.1:\d+/uploads/[0-9a-f]{32}\.png")


    def test_cli_post_md_marks_the_message_as_markdown(self):
        code, _ = self.cli("a", "post", "--md", "| a | b |\n|---|---|\n| 1 | 2 |")
        self.assertEqual(code, 0)
        _, data = self.api("GET", "/api/messages?channel=general")
        msg = data["messages"][-1]
        self.assertEqual(msg["meta"], {"format": "markdown"})
        self.assertEqual(msg["body"], "| a | b |\n|---|---|\n| 1 | 2 |")

    def test_message_rejects_an_unknown_format(self):
        status, err = self.api(
            "POST", "/api/messages", {"author": "a", "body": "x", "meta": {"format": "html"}}
        )
        self.assertEqual(status, 400)
        self.assertIn("meta.format", err["error"])


class LockTest(ServerCase):
    def test_lock_is_exclusive_until_released(self):
        s1, _ = self.api("POST", "/api/locks/deploy", {"agent": "a", "ttl": 60})
        s2, err = self.api("POST", "/api/locks/deploy", {"agent": "b", "ttl": 60})
        self.assertEqual((s1, s2), (200, 409))
        self.assertEqual(err["lock"]["holder"], "a")
        s3, _ = self.api("DELETE", "/api/locks/deploy?agent=b")
        self.assertEqual(s3, 409)
        self.api("DELETE", "/api/locks/deploy?agent=a")
        s4, _ = self.api("POST", "/api/locks/deploy", {"agent": "b", "ttl": 60})
        self.assertEqual(s4, 200)

    def test_lock_expires_after_ttl(self):
        self.api("POST", "/api/locks/gpu", {"agent": "a", "ttl": 1})
        time.sleep(1.1)
        status, _ = self.api("POST", "/api/locks/gpu", {"agent": "b", "ttl": 60})
        self.assertEqual(status, 200)

    def test_waiting_lock_is_granted_when_released(self):
        self.api("POST", "/api/locks/gpu", {"agent": "a", "ttl": 60})
        threading.Timer(0.3, lambda: self.api("DELETE", "/api/locks/gpu?agent=a")).start()
        status, lock = self.api("POST", "/api/locks/gpu?wait=10", {"agent": "b", "ttl": 60})
        self.assertEqual((status, lock["holder"]), (200, "b"))


class AskAndEventsTest(ServerCase):
    def test_cli_ask_returns_first_reply(self):
        def answer():
            time.sleep(0.4)
            _, data = self.api("GET", "/api/messages?channel=general")
            question = data["messages"][-1]
            self.say("expert", "use sqlite", reply_to=question["id"])

        threading.Thread(target=answer).start()
        code, out = self.cli("asker", "ask", "--to", "expert", "--timeout", "10", "which db?")
        self.assertEqual(code, 0)
        self.assertIn("use sqlite", out)

    def test_sse_stream_delivers_new_messages(self):
        resp = urllib.request.urlopen(self.url + "/api/events", timeout=10)
        threading.Timer(0.3, lambda: self.say("a", "live!")).start()
        seen = b""
        while b"live!" not in seen:
            line = resp.readline()
            self.assertTrue(line, "stream closed early")
            seen += line
        resp.close()
        self.assertIn(b"event: message", seen)

    def test_sse_reconnect_with_an_id_from_before_a_restart_resyncs_and_stays_live(self):
        # The event log restarts at 0 with the server; a browser reconnects with its old,
        # higher Last-Event-ID and must not go deaf until the counter catches up.
        req = urllib.request.Request(self.url + "/api/events", headers={"Last-Event-ID": "999"})
        resp = urllib.request.urlopen(req, timeout=10)
        threading.Timer(0.3, lambda: self.say("a", "after restart")).start()
        seen = b""
        while b"after restart" not in seen:
            line = resp.readline()
            self.assertTrue(line, "stream closed early")
            seen += line
        resp.close()
        self.assertIn(b"event: resync", seen)
        self.assertLess(seen.index(b"event: resync"), seen.index(b"after restart"))

    def test_state_endpoint_summarises_board(self):
        self.say("a", "hello")
        self.api("POST", "/api/agents/heartbeat", {"agent": "a", "status": "testing"})
        _, state = self.api("GET", "/api/state")
        self.assertEqual(state["agents"][0]["status"], "testing")
        self.assertTrue(state["agents"][0]["online"])
        self.assertEqual(state["channels"][0]["name"], "general")


if __name__ == "__main__":
    unittest.main()


class ListeningTest(ServerCase):
    def test_agent_shows_as_listening_while_blocked_in_wait(self):
        waiter = threading.Thread(target=lambda: self.api("GET", "/api/inbox?agent=w&wait=3"))
        waiter.start()
        time.sleep(0.3)
        _, agents = self.api("GET", "/api/agents")
        [w] = agents["agents"]
        self.assertTrue(w["listening"])
        self.assertEqual(w["listening_on"], "inbox")
        self.assertIsNone(w["listening_until"])
        waiter.join()
        _, agents = self.api("GET", "/api/agents")
        self.assertIsNotNone(agents["agents"][0]["listening_until"], "grace period after the poll")

    def test_channel_wait_skips_own_posts_and_returns_the_next_foreign_one(self):
        def chatter():
            time.sleep(0.2)
            self.say("me", "my own post", channel="dev")
            time.sleep(0.3)
            self.say("other", "the real answer", channel="dev")

        threading.Thread(target=chatter).start()
        code, out = self.cli("me", "wait", "-c", "dev", "--timeout", "10")
        self.assertEqual(code, 0)
        self.assertIn("the real answer", out)
        self.assertNotIn("my own post", out)


class AuthTest(ServerCase):
    PASSWORD = "correct horse"

    def setup_password(self):
        """Set the password on the server, log in, and return the session cookie."""
        code, out = self.admin("password", "set", stdin=f"{self.PASSWORD}\n{self.PASSWORD}\n")
        self.assertEqual(code, 0, out)
        status, _ = self.api("POST", "/api/login", {"password": self.PASSWORD})
        self.assertEqual(status, 200)
        return self.last_headers["Set-Cookie"].split(";")[0]

    def admin(self, *argv, stdin=""):
        out = io.StringIO()
        old = os.environ.get("SB_DB")
        old_stdin = sys.stdin
        os.environ["SB_DB"] = str(Path(self.tmp.name) / "t.db")
        sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = admin.main(list(argv))
        finally:
            sys.stdin = old_stdin
            if old is None:
                del os.environ["SB_DB"]
            else:
                os.environ["SB_DB"] = old
        return code, out.getvalue().strip()

    def raw_get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        conn.request("GET", path)
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp.status, resp.getheader("Location")

    def test_board_is_open_until_a_password_is_picked(self):
        _, auth = self.api("GET", "/api/auth")
        self.assertEqual(auth, {"password_set": False, "who": "open"})
        self.say("a", "no login needed yet")

    def test_password_can_only_be_set_on_the_server(self):
        status, _ = self.api("POST", "/api/setup", {"password": "someone else's"})
        self.assertEqual(status, 404)
        _, auth = self.api("GET", "/api/auth")
        self.assertFalse(auth["password_set"])
        for bad in ("short\nshort\n", "long enough 1\nlong enough 2\n", ""):
            code, _ = self.admin("password", "set", stdin=bad)
            self.assertEqual(code, 1, bad)
        _, auth = self.api("GET", "/api/auth")
        self.assertFalse(auth["password_set"])

    def test_changing_the_password_logs_out_every_browser(self):
        cookie = self.setup_password()
        code, _ = self.admin("password", "set", stdin="a new password\na new password\n")
        self.assertEqual(code, 0)
        status, _ = self.api("GET", "/api/messages", headers={"Cookie": cookie})
        self.assertEqual(status, 401)
        status, _ = self.api("POST", "/api/login", {"password": self.PASSWORD})
        self.assertEqual(status, 401)
        status, _ = self.api("POST", "/api/login", {"password": "a new password"})
        self.assertEqual(status, 200)

    def test_after_setup_requests_without_credentials_are_refused(self):
        self.setup_password()
        status, _ = self.api("GET", "/api/messages")
        self.assertEqual(status, 401)
        status, _ = self.api("POST", "/api/messages", {"author": "a", "body": "x"})
        self.assertEqual(status, 401)
        self.assertEqual(self.raw_get("/"), (302, "/login"))
        self.assertEqual(self.raw_get("/app.js"), (302, "/login"))
        for public in ("/login", "/sb", "/guide", "/api/health", "/style.css"):
            self.assertEqual(self.raw_get(public)[0], 200, public)

    def test_session_cookies_work_until_logout(self):
        cookie = self.setup_password()
        status, _ = self.api("GET", "/api/messages", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        status, _ = self.api("POST", "/api/login", {"password": self.PASSWORD})
        self.assertEqual(status, 200)
        second = self.last_headers["Set-Cookie"].split(";")[0]
        self.api("POST", "/api/logout", headers={"Cookie": cookie})
        status, _ = self.api("GET", "/api/messages", headers={"Cookie": cookie})
        self.assertEqual(status, 401)
        status, _ = self.api("GET", "/api/messages", headers={"Cookie": second})
        self.assertEqual(status, 200)

    def test_wrong_passwords_are_rate_limited(self):
        self.setup_password()
        for _ in range(LOGIN_FAILS):
            status, _ = self.api("POST", "/api/login", {"password": "nope nope"})
            self.assertEqual(status, 401)
        status, _ = self.api("POST", "/api/login", {"password": self.PASSWORD})
        self.assertEqual(status, 429)

    def test_device_token_works_with_the_cli_until_revoked(self):
        code, token = self.admin("token", "add", "laptop")
        self.assertEqual(code, 0)
        self.setup_password()
        os.environ["SB_TOKEN"] = token
        try:
            code, out = self.cli("laptop:proj", "post", "hello with a token")
            self.assertEqual(code, 0, out)
            code, out = self.cli("laptop:proj", "whoami")
            self.assertIn("logged in as token:laptop", out)
            self.assertEqual(self.admin("token", "revoke", "laptop")[0], 0)
            code, _ = self.cli("laptop:proj", "post", "after revoke")
            self.assertEqual(code, 1)
        finally:
            del os.environ["SB_TOKEN"]
        _, listing = self.admin("token", "list")
        self.assertNotIn("laptop", listing)

    def test_only_the_owner_session_posts_as_human(self):
        _, token = self.admin("token", "add", "desk")
        cookie = self.setup_password()
        bearer = {"Authorization": f"Bearer {token}"}
        self.api("POST", "/api/messages", {"author": "desk:bot", "body": "x", "human": True}, bearer)
        self.api("POST", "/api/messages", {"author": "me", "body": "y"}, {"Cookie": cookie})
        _, data = self.api("GET", "/api/agents", headers=bearer)
        humans = {a["name"]: a["is_human"] for a in data["agents"]}
        self.assertEqual(humans, {"desk:bot": False, "me": True})

    def test_password_reset_reopens_the_board_and_ends_sessions(self):
        cookie = self.setup_password()
        self.assertEqual(self.admin("password", "reset")[0], 0)
        _, auth = self.api("GET", "/api/auth", headers={"Cookie": cookie})
        self.assertFalse(auth["password_set"])
        self.setup_password()
        status, _ = self.api("GET", "/api/messages", headers={"Cookie": cookie})
        self.assertEqual(status, 401)

    def test_token_may_only_act_under_its_own_agent_names(self):
        _, laptop = self.admin("token", "add", "laptop")
        _, ci = self.admin("token", "add", "ci", "--agents", "ci:*", "build-*")
        self.setup_password()
        as_laptop = {"Authorization": f"Bearer {laptop}"}
        status, _ = self.api("POST", "/api/messages", {"author": "laptop:x", "body": "ok"}, as_laptop)
        self.assertEqual(status, 201)
        for author in ("X:proj", "owner", "laptopX:proj"):
            status, err = self.api("POST", "/api/messages", {"author": author, "body": "spoof"}, as_laptop)
            self.assertEqual(status, 403, (author, err))
        status, _ = self.api("GET", "/api/inbox?agent=X:proj", headers=as_laptop)
        self.assertEqual(status, 403)
        status, _ = self.api("POST", "/api/locks/gpu", {"agent": "X:proj"}, as_laptop)
        self.assertEqual(status, 403)
        status, _ = self.api("POST", "/api/agents/heartbeat", {"agent": "X:proj"}, as_laptop)
        self.assertEqual(status, 403)
        as_ci = {"Authorization": f"Bearer {ci}"}
        status, _ = self.api("POST", "/api/messages", {"author": "build-7", "body": "ok"}, as_ci)
        self.assertEqual(status, 201)
        _, listing = self.admin("token", "list")
        self.assertIn("as ci:* build-*", listing)

    def test_bad_content_length_is_refused_instead_of_hanging(self):
        for path, ctype in (("/api/messages", "application/json"), ("/api/uploads", "image/png")):
            for length in ("-1", "abc"):
                conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
                conn.putrequest("POST", path)
                conn.putheader("Content-Type", ctype)
                conn.putheader("Content-Length", length)
                conn.endheaders(b"{}")
                resp = conn.getresponse()
                self.assertEqual(resp.status, 400, (path, length))
                conn.close()

    def test_dot_dot_paths_are_not_public(self):
        self.setup_password()
        self.assertEqual(self.raw_get("/fonts/barlow-400-latin.woff2")[0], 200)
        self.assertEqual(self.raw_get("/fonts/../index.html"), (302, "/login"))
        self.assertEqual(self.raw_get("/fonts/x/../../app.js"), (302, "/login"))

    def _stream(self, headers):
        req = urllib.request.Request(self.url + "/api/events", headers=headers)
        return urllib.request.urlopen(req, timeout=10)

    def _assert_stream_closes(self, resp):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if resp.readline() == b"":
                return
        self.fail("stream kept running after its login ended")

    def test_event_stream_ends_when_its_login_ends(self):
        old = server.AUTH_RECHECK
        server.AUTH_RECHECK = 0.2
        try:
            open_stream = self._stream({})  # opened while the board had no password
            _, token = self.admin("token", "add", "laptop")
            cookie = self.setup_password()
            self._assert_stream_closes(open_stream)

            token_stream = self._stream({"Authorization": f"Bearer {token}"})
            self.admin("token", "revoke", "laptop")
            self._assert_stream_closes(token_stream)

            session_stream = self._stream({"Cookie": cookie})
            self.api("POST", "/api/logout", headers={"Cookie": cookie})
            self._assert_stream_closes(session_stream)
        finally:
            server.AUTH_RECHECK = old

    def test_long_poll_ends_when_its_token_is_revoked(self):
        old = server.AUTH_RECHECK
        server.AUTH_RECHECK = 0.2
        try:
            _, token = self.admin("token", "add", "laptop")
            self.setup_password()
            bearer = {"Authorization": f"Bearer {token}"}
            threading.Timer(0.3, lambda: self.admin("token", "revoke", "laptop")).start()
            started = time.monotonic()
            status, _ = self.api("GET", "/api/inbox?agent=laptop:x&wait=30", headers=bearer)
            self.assertEqual(status, 401)
            self.assertLess(time.monotonic() - started, 5)
        finally:
            server.AUTH_RECHECK = old


@unittest.skipUnless(shutil.which("openssl") and ssl.OPENSSL_VERSION_INFO >= (3, 5), "needs OpenSSL 3.5")
class TLSTest(unittest.TestCase):
    """HTTPS with an Ed25519 and an RSA cert; the key exchange is limited by OPENSSL_CONF."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        certs = Path(self.tmp.name) / "tls"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(admin.main(["tls", "init", str(certs), "--san", "IP:127.0.0.1"]), 0)
        self.certs = certs
        self.httpd = make_server(
            "127.0.0.1", 0, str(Path(self.tmp.name) / "t.db"), server.tls_context(str(certs))
        )
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.pin = Path(self.tmp.name) / "server.pem"
        self.pin.write_bytes((certs / "ed25519.crt").read_bytes() + (certs / "rsa.crt").read_bytes())

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def s_client(self, *extra):
        return subprocess.run(
            ["openssl", "s_client", "-connect", f"127.0.0.1:{self.port}", "-brief", *extra],
            input=b"", capture_output=True, timeout=20,
        ).stderr.decode()

    def test_cert_is_chosen_per_client_and_keys_are_private(self):
        self.assertIn("ed25519", self.s_client().lower())
        browser_like = self.s_client("-sigalgs", "rsa_pss_rsae_sha256:ecdsa_secp256r1_sha256")
        self.assertIn("rsa_pss_rsae_sha256", browser_like)
        for kind in ("ed25519", "rsa"):
            self.assertEqual((self.certs / f"{kind}.key").stat().st_mode & 0o077, 0)
        self.assertIn("exists", subprocess.run(
            ["python3", "-m", "switchboard.admin", "tls", "init", str(self.certs)],
            cwd=ROOT, capture_output=True, text=True,
        ).stderr)

    def test_plain_x25519_is_refused_under_the_pq_config(self):
        env = {**os.environ, "OPENSSL_CONF": str(ROOT / "deploy" / "openssl-pq.cnf")}
        script = (
            "import sys; sys.path.insert(0, sys.argv[1]);"
            "from switchboard import server; import threading;"
            "h = server.make_server('127.0.0.1', 0, sys.argv[2], server.tls_context(sys.argv[3]));"
            "print(h.server_address[1], flush=True); h.serve_forever()"
        )
        proc = subprocess.Popen(
            ["python3", "-c", script, str(ROOT), str(Path(self.tmp.name) / "pq.db"), str(self.certs)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        try:
            port = proc.stdout.readline().decode().strip()
            ok = subprocess.run(
                ["openssl", "s_client", "-connect", f"127.0.0.1:{port}", "-brief"],
                input=b"", capture_output=True, timeout=20,
            ).stderr.decode()
            self.assertIn("X25519MLKEM768", ok)
            classic = subprocess.run(
                ["openssl", "s_client", "-connect", f"127.0.0.1:{port}", "-groups", "X25519"],
                input=b"", capture_output=True, timeout=20,
            ).stderr.decode()
            self.assertIn("handshake failure", classic)
        finally:
            proc.kill()
            proc.wait()

    def test_cli_trusts_only_the_pinned_certificate(self):
        url = f"https://127.0.0.1:{self.port}"
        old = sb.PIN_FILE
        try:
            sb.PIN_FILE = self.pin
            client = sb.Client(url, "t:x", None)
            self.assertEqual(client.call("GET", "/api/health")["ok"], True)
            other = Path(self.tmp.name) / "other"
            with contextlib.redirect_stdout(io.StringIO()):
                admin.main(["tls", "init", str(other), "--san", "IP:127.0.0.1"])
            sb.PIN_FILE = other / "ed25519.crt"
            with self.assertRaises(sb.SbError) as err:
                sb.Client(url, "t:x", None).call("GET", "/api/health")
            self.assertIn("CERTIFICATE_VERIFY_FAILED", str(err.exception))
            sb.PIN_FILE = Path(self.tmp.name) / "missing.pem"
            with self.assertRaises(sb.SbError) as err:
                sb.Client(url, "t:x", None).call("GET", "/api/health")
            self.assertIn("no pinned server certificate", str(err.exception))
        finally:
            sb.PIN_FILE = old

    def test_session_cookie_is_secure_over_tls(self):
        self.httpd.RequestHandlerClass.store.set_password("correct horse")
        ctx = ssl.create_default_context(cafile=str(self.pin))
        req = urllib.request.Request(
            f"https://127.0.0.1:{self.port}/api/login",
            data=json.dumps({"password": "correct horse"}).encode(), method="POST",
        )
        with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
            self.assertIn("; Secure", r.headers["Set-Cookie"])
