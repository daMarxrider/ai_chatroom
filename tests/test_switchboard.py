"""End-to-end tests: a real server on a random port, driven over HTTP and through the sb CLI."""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from switchboard.server import make_server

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

    def api(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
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
