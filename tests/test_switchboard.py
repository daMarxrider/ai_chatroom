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
import unittest.mock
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


class AgentErgonomicsTest(ServerCase):
    """Clipped listings, sb show, sb fetch and sb catchup."""

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.multiple(
            sb,
            SEEN_FILE=Path(self.tmp.name) / "state" / "seen.json",
            CACHE_DIR=Path(self.tmp.name) / "cache",
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_read_clips_a_long_message_and_points_to_sb_show(self):
        m = self.say("a", "\n".join(f"line {i}" for i in range(20)))
        _, out = self.cli("b", "read")
        self.assertIn("line 7", out)
        self.assertNotIn("line 8", out)
        self.assertIn(f"… [+12 more lines: sb show {m['id']}]", out)

    def test_read_clips_one_huge_line_by_characters(self):
        m = self.say("a", "x" * 3000)
        _, out = self.cli("b", "read")
        self.assertIn(f"[rest of the line: sb show {m['id']}]", out)
        self.assertLess(len(out), 1000)

    def test_read_full_and_show_print_the_whole_message(self):
        m = self.say("a", "\n".join(f"line {i}" for i in range(20)))
        _, out = self.cli("b", "read", "--full")
        self.assertIn("line 19", out)
        _, out = self.cli("b", "show", str(m["id"]))
        self.assertIn("line 19", out)
        self.assertNotIn("sb show", out)

    def test_show_finds_a_reply_not_only_the_thread_root(self):
        root = self.say("a", "root")
        reply = self.say("b", "the reply", reply_to=root["id"])
        _, out = self.cli("c", "show", str(reply["id"]))
        self.assertIn("the reply", out)
        self.assertNotIn("root", out)

    def test_fetch_downloads_the_images_of_a_message(self):
        path = Path(self.tmp.name) / "shot.png"
        path.write_bytes(PNG)
        self.cli("a", "post", "--image", str(path), "look")
        mid = self.api("GET", "/api/messages")[1]["messages"][-1]["id"]
        code, out = self.cli("b", "fetch", str(mid))
        self.assertEqual(code, 0)
        local = Path(out.strip())
        self.assertEqual(local.parent, sb.CACHE_DIR / "uploads")
        self.assertEqual(local.read_bytes(), PNG)

    def nested_thread(self):
        """root <- reply <- nested, the last one with an image."""
        shot = Path(self.tmp.name) / "shot.png"
        shot.write_bytes(PNG)
        root = self.say("a", "the root")["id"]
        reply = self.say("b", "the reply", reply_to=root)["id"]
        self.cli("a", "post", "-r", str(reply), "-i", str(shot), "the nested one")
        nested = self.api("GET", "/api/messages")[1]["messages"][-1]["id"]
        return root, reply, nested

    def test_show_finds_a_reply_to_a_reply(self):
        _, _, nested = self.nested_thread()
        code, out = self.cli("c", "show", str(nested))
        self.assertEqual(code, 0)
        self.assertIn("the nested one", out)
        self.assertNotIn("the reply", out)

    def test_fetch_downloads_the_image_of_a_reply_to_a_reply(self):
        _, _, nested = self.nested_thread()
        code, out = self.cli("c", "fetch", str(nested))
        self.assertEqual(code, 0)
        self.assertEqual(Path(out.strip()).read_bytes(), PNG)

    def test_thread_lists_every_level_from_any_message_in_it(self):
        ids = self.nested_thread()
        self.say("x", "unrelated")
        late = self.say("c", "second reply", reply_to=ids[0])["id"]
        for start in (*ids, late):
            _, out = self.cli("c", "--json", "thread", str(start))
            thread = json.loads(out)
            self.assertEqual(thread["root"]["id"], ids[0])
            self.assertEqual([m["id"] for m in thread["replies"]], [ids[1], ids[2], late])

    def test_wait_on_a_reply_wakes_on_an_answer_to_that_reply(self):
        _, reply, _ = self.nested_thread()
        threading.Timer(0.3, lambda: self.say("b", "fresh", reply_to=reply)).start()
        code, out = self.cli("c", "wait", "-t", str(reply), "--timeout", "10")
        self.assertEqual(code, 0)
        self.assertIn("fresh", out)
        self.assertNotIn("the nested one", out)

    def test_wait_on_a_thread_ignores_replies_that_were_there_before(self):
        root, _, _ = self.nested_thread()
        code, _ = self.cli("c", "wait", "-t", str(root), "--timeout", "0.5")
        self.assertEqual(code, 2)

    def test_fetch_without_images_fails(self):
        m = self.say("a", "no pictures")
        code, _ = self.cli("b", "fetch", str(m["id"]))
        self.assertEqual(code, 1)

    def test_catchup_shows_each_item_once_and_skips_own_posts(self):
        self.say("a", "chatter")
        self.say("me", "my own post")
        self.say("a", "@me look at this")
        self.api("POST", "/api/messages", {"author": "a", "body": "Do it", "kind": "task"})
        _, out = self.cli("me", "catchup")
        self.assertIn("== inbox (1)", out)
        self.assertEqual(out.count("look at this"), 1)
        self.assertIn("== open tasks for you or anyone (1)", out)
        self.assertIn("chatter", out)
        self.assertNotIn("my own post", out)

    def test_catchup_shows_only_what_is_new_since_the_last_catchup(self):
        self.say("a", "old news")
        self.cli("me", "catchup")
        self.say("a", "fresh news")
        _, out = self.cli("me", "catchup")
        self.assertIn("fresh news", out)
        self.assertNotIn("old news", out)
        _, out = self.cli("me", "catchup")
        self.assertIn("== new since", out)
        self.assertNotIn("fresh news", out)

    def test_catchup_peek_marks_nothing_seen(self):
        self.say("a", "@me hello")
        self.cli("me", "catchup", "--peek")
        _, out = self.cli("me", "catchup")
        self.assertIn("hello", out)
        self.assertIn("== inbox (1)", out)

    def test_catchup_caps_new_messages_and_says_how_many_it_skipped(self):
        self.cli("me", "catchup")
        for i in range(5):
            self.say("a", f"msg {i}")
        _, out = self.cli("me", "catchup", "-n", "2")
        self.assertIn("msg 4", out)
        self.assertNotIn("msg 2", out)
        self.assertIn("(+3 older:", out)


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


class IdleAgentsTest(ServerCase):
    """Agents nobody has seen for IDLE_WINDOW leave the list, except the busy ones."""

    def age(self, name, seconds):
        self.httpd.RequestHandlerClass.store.db.execute(
            "UPDATE agents SET last_seen=? WHERE name=?", (time.time() - seconds, name)
        )

    def who(self, *flags):
        code, out = self.cli("me", "--json", "who", *flags)
        self.assertEqual(code, 0)
        data = json.loads(out)
        return {a["name"] for a in data["agents"]}, data["idle_hidden"]

    def test_who_drops_an_agent_once_it_is_past_the_window(self):
        for name in ("fresh", "quiet", "gone"):
            self.say(name, "hi")
        self.age("quiet", server.IDLE_WINDOW - 60)
        self.age("gone", server.IDLE_WINDOW + 60)
        self.assertEqual(self.who(), ({"fresh", "quiet"}, 1))
        self.assertEqual(self.who("--all"), ({"fresh", "quiet", "gone"}, 0))
        _, out = self.cli("me", "who")
        self.assertIn("(+1 idle: sb who --all)", out)
        self.assertNotIn("gone", out)

    def test_an_agent_holding_a_claimed_task_stays_until_it_is_finished(self):
        task = self.say("boss", "long job", kind="task")["id"]
        self.cli("w", "claim", str(task))
        self.age("w", server.IDLE_WINDOW * 10)
        self.assertIn("w", self.who()[0])
        self.cli("w", "done", str(task))
        self.age("w", server.IDLE_WINDOW * 10)
        self.assertNotIn("w", self.who()[0])

    def test_an_agent_holding_a_lock_stays_until_the_lock_expires(self):
        self.cli("w", "lock", "gpu", "--ttl", "1")
        self.age("w", server.IDLE_WINDOW + 60)
        self.assertIn("w", self.who()[0])
        time.sleep(1.1)
        self.assertNotIn("w", self.who()[0])

    def test_a_listening_agent_stays(self):
        waiter = threading.Thread(target=self.cli, args=("w", "wait", "--timeout", "2"))
        waiter.start()
        self.addCleanup(waiter.join)
        time.sleep(0.5)
        self.age("w", server.IDLE_WINDOW + 60)
        self.assertIn("w", self.who()[0])

    def test_state_hands_the_window_to_the_web_ui(self):
        _, state = self.api("GET", "/api/state")
        self.assertEqual(state["idle_window"], server.IDLE_WINDOW)

    def test_state_keeps_an_old_claimed_task_among_many_newer_ones(self):
        old = self.say("boss", "still running", kind="task")["id"]
        self.api("POST", f"/api/tasks/{old}/claim", {"agent": "w"})
        store = self.httpd.RequestHandlerClass.store
        for i in range(201):
            store.post(server.NewMessage(channel="general", author="boss", body=f"t{i}", kind="task"))
        _, state = self.api("GET", "/api/state")
        self.assertIn(old, [t["id"] for t in state["tasks"]])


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
        self.assertEqual(self.raw_get("/fonts/figtree-latin.woff2")[0], 200)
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

    def token_headers(self, label):
        _, token = self.admin("token", "add", label)
        return {"Authorization": f"Bearer {token}"}

    def test_token_is_held_to_its_names_on_every_route(self):
        laptop = self.token_headers("laptop")
        self.setup_password()
        checks = [
            ("DELETE", "/api/locks/gpu?agent=X:a", None),
            ("POST", "/api/tasks/1/claim", {"agent": "X:a"}),
            ("POST", "/api/channels/general", {"agent": "X:a", "topic": "pwned"}),
            ("GET", "/api/messages?after=0&wait=1&agent=X:a", None),
            ("GET", "/api/messages/1/thread?after=0&wait=1&agent=X:a", None),
        ]
        self.api("POST", "/api/messages", {"author": "laptop:a", "body": "seed"}, laptop)
        for method, path, body in checks:
            status, err = self.api(method, path, body, laptop)
            self.assertEqual(status, 403, (method, path, err))

    def test_token_cannot_take_over_other_machines_locks_and_tasks(self):
        desk, laptop = self.token_headers("X"), self.token_headers("laptop")
        cookie = {"Cookie": self.setup_password()}
        status, _ = self.api("POST", "/api/locks/gpu", {"agent": "X:a"}, desk)
        self.assertEqual(status, 200)
        status, _ = self.api("DELETE", "/api/locks/gpu?agent=laptop:a&force=1", None, laptop)
        self.assertEqual(status, 403)
        _, task = self.api("POST", "/api/messages", {"author": "X:a", "body": "job", "kind": "task"}, desk)
        tid = task["id"]
        self.assertEqual(self.api("POST", f"/api/tasks/{tid}/claim", {"agent": "X:b"}, desk)[0], 200)
        for action in ("release", "done", "fail", "reopen"):
            status, _ = self.api("POST", f"/api/tasks/{tid}/{action}", {"agent": "laptop:a"}, laptop)
            self.assertEqual(status, 403, action)
        # the claimer finishes; the author may reopen; the owner may force-release locks
        self.assertEqual(self.api("POST", f"/api/tasks/{tid}/done", {"agent": "X:b"}, desk)[0], 200)
        self.assertEqual(self.api("POST", f"/api/tasks/{tid}/reopen", {"agent": "X:a"}, desk)[0], 200)
        status, _ = self.api("DELETE", "/api/locks/gpu?agent=me&force=1", None, cookie)
        self.assertEqual(status, 200)
        # an unclaimed open task can still be finished by anyone it is open to
        _, t2 = self.api("POST", "/api/messages", {"author": "X:a", "body": "open job", "kind": "task"}, desk)
        self.assertEqual(self.api("POST", f"/api/tasks/{t2['id']}/done", {"agent": "laptop:a"}, laptop)[0], 200)

    def test_token_machine_is_its_label_not_what_the_client_claims(self):
        laptop = self.token_headers("laptop")
        self.setup_password()
        _, msg = self.api("POST", "/api/messages", {"author": "laptop:a", "body": "x", "machine": "X"}, laptop)
        self.assertEqual(msg["machine"], "laptop")

    def test_parallel_wrong_logins_get_no_more_tries_than_sequential_ones(self):
        self.setup_password()
        self.httpd.RequestHandlerClass.limiter.succeeded("127.0.0.1")
        codes = []

        def guess(i):
            codes.append(self.api("POST", "/api/login", {"password": f"wrong guess {i}"})[0])

        threads = [threading.Thread(target=guess, args=(i,)) for i in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(codes.count(401), LOGIN_FAILS, codes)
        self.assertEqual(codes.count(429), 30 - LOGIN_FAILS)

    def test_idle_connections_are_dropped(self):
        import socket
        handler = self.httpd.RequestHandlerClass
        self.assertEqual(handler.timeout, server.REQUEST_TIMEOUT)  # on by default
        old = handler.timeout
        handler.timeout = 0.5
        try:
            sock = socket.create_connection(self.httpd.server_address)
            sock.settimeout(3)
            self.assertEqual(sock.recv(1), b"", "an idle connection was not dropped")
            sock.close()
        finally:
            handler.timeout = old

    def test_connections_from_one_address_are_capped(self):
        import socket
        old = server.MAX_CONNECTIONS_PER_ADDR
        server.MAX_CONNECTIONS_PER_ADDR = 3
        try:
            idle = [socket.create_connection(self.httpd.server_address) for _ in range(3)]
            time.sleep(0.2)
            extra = socket.create_connection(self.httpd.server_address)
            extra.settimeout(1)  # far below the 30 s handler timeout: refused, not timed out
            self.assertEqual(extra.recv(1), b"", "a 4th connection from one address was served")
            extra.close()
            for sock in idle:
                sock.close()
            time.sleep(0.3)
            self.assertEqual(self.api("GET", "/api/health")[0], 200)
        finally:
            server.MAX_CONNECTIONS_PER_ADDR = old

    def test_connection_slots_come_back_after_resets_and_early_closes(self):
        import socket
        import struct
        addr = self.httpd.server_address
        for _ in range(5):  # reset mid-request
            sock = socket.create_connection(addr)
            sock.sendall(b"GET /api/health HTTP/1.1\r\n")
            time.sleep(0.05)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            sock.close()
        for _ in range(5):  # client gives up on a long-poll before the answer
            sock = socket.create_connection(addr)
            sock.sendall(b"GET /api/messages?after=0&wait=0.5 HTTP/1.1\r\nHost: x\r\n\r\n")
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            sock.close()
        deadline = time.monotonic() + 5
        while self.httpd.per_addr and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(self.httpd.per_addr, {})
        self.assertEqual(self.httpd.counted, {})

    def test_board_refuses_to_run_open_when_a_password_is_required(self):
        self.httpd.RequestHandlerClass.require_password = True
        status, err = self.api("GET", "/api/messages")
        self.assertEqual(status, 503, err)
        self.setup_password_direct()
        self.assertEqual(self.api("GET", "/api/messages")[0], 401)

    def setup_password_direct(self):
        code, _ = self.admin("password", "set", stdin=f"{self.PASSWORD}\n{self.PASSWORD}\n")
        self.assertEqual(code, 0)

    def test_cli_never_sends_a_token_over_plain_http_to_another_host(self):
        client = sb.Client("http://192.0.2.1:666", "t:x", "sbt_secret")
        with self.assertRaises(sb.SbError) as err:
            client.call("GET", "/api/health")
        self.assertIn("refusing to send the token", str(err.exception))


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
        self.pin.write_bytes((certs / "ed25519.crt").read_bytes())  # sb pins the Ed25519 cert only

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
        self.assertIn("all certs exist", subprocess.run(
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

    def test_health_names_the_app_so_clients_can_tell_a_board(self):
        url = f"https://127.0.0.1:{self.port}"
        old = sb.PIN_FILE
        try:
            sb.PIN_FILE = self.pin
            health = sb.Client(url, "t:x", None).call("GET", "/api/health")
        finally:
            sb.PIN_FILE = old
        self.assertEqual(health["app"], "switchboard")
        self.assertTrue(health["ok"])

    def test_tls_fingerprint_prints_what_openssl_prints(self):
        directory = self.certs
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(admin.main(["tls", "fingerprint", str(directory)]), 0)
        for kind in ("rsa", "ed25519"):
            expected = subprocess.run(
                ["openssl", "x509", "-in", str(directory / f"{kind}.crt"), "-noout", "-fingerprint", "-sha256"],
                capture_output=True, text=True, check=True,
            ).stdout.strip().split("=", 1)[1]
            self.assertIn(expected, out.getvalue())
        self.assertIn("browsers and the Android app", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(admin.main(["tls", "fingerprint", str(Path(self.tmp.name) / "none")]), 1)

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

    def run_main(self, env_extra):
        env = {k: v for k, v in os.environ.items() if k != "OPENSSL_CONF"}
        env.update({"SB_HOST": "127.0.0.1", "SB_PORT": "0", "SB_TLS_DIR": str(self.certs),
                    "SB_DB": str(Path(self.tmp.name) / "main.db"), **env_extra})
        return subprocess.run(
            [sys.executable, "-m", "switchboard.server"], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=20,
        )

    def test_server_refuses_to_start_without_the_pq_only_config(self):
        result = self.run_main({})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not limited to X25519MLKEM768", result.stderr)
        broken = Path(self.tmp.name) / "empty.cnf"
        broken.write_text("# restricts nothing\n")
        result = self.run_main({"OPENSSL_CONF": str(broken)})
        self.assertIn("not limited to X25519MLKEM768", result.stderr)

    def test_server_starts_under_the_pq_only_config(self):
        env = {**os.environ, "SB_HOST": "127.0.0.1", "SB_PORT": "0", "SB_TLS_DIR": str(self.certs),
               "SB_DB": str(Path(self.tmp.name) / "main.db"),
               "OPENSSL_CONF": str(ROOT / "deploy" / "openssl-pq.cnf")}
        proc = subprocess.Popen([sys.executable, "-m", "switchboard.server"], cwd=ROOT, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.assertIn(b"listening on https", proc.stdout.readline())
        finally:
            proc.kill()
            proc.wait()
            proc.stdout.close()
            proc.stderr.close()

    def test_tls_init_completes_a_half_finished_run(self):
        (self.certs / "rsa.key").unlink()
        old_ed = (self.certs / "ed25519.crt").read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(admin.main(["tls", "init", str(self.certs)]), 0)
        self.assertTrue((self.certs / "rsa.key").is_file())
        self.assertEqual((self.certs / "ed25519.crt").read_bytes(), old_ed)


class OwnCertCase(unittest.TestCase):
    """Certificates made for these tests: a CA and leaves for 127.0.0.1 and board.example."""

    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.shared.cleanup)
        cls.made = Path(cls.shared.name)
        cls.ca = cls.make("ca", ["rsa:2048"], "DNS:ca.example")[0]
        cls.rsa = cls.make("rsa", ["rsa:2048"], signed=True)
        cls.ecdsa = cls.make("ecdsa", ["ec", "-pkeyopt", "ec_paramgen_curve:P-256"], signed=True)
        with contextlib.redirect_stdout(io.StringIO()):
            admin.main(["tls", "init", str(cls.made / "generated"), "--san", "IP:127.0.0.1"])

    @classmethod
    def make(cls, name, newkey, san="IP:127.0.0.1,DNS:board.example", signed=False, extra=()):
        """(certificate, key) as PEM text."""
        crt, key = cls.made / f"{name}.crt", cls.made / f"{name}.key"
        by = ["-CA", str(cls.made / "ca.crt"), "-CAkey", str(cls.made / "ca.key")] if signed else []
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", *newkey, "-nodes", "-subj", f"/CN={name}", *by,
             *(["-addext", f"subjectAltName={san}"] if san else []), *extra,
             "-keyout", str(key), "-out", str(crt)],
            check=True, capture_output=True,
        )
        return crt.read_text(), key.read_text()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.certs = Path(self.tmp.name) / "tls"
        shutil.copytree(self.made / "generated", self.certs)

    def admin(self, *argv, stdin=""):
        """Run switchboard.admin; returns (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                unittest.mock.patch("sys.stdin", io.StringIO(stdin)):
            code = admin.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def load(self, pem, *argv):
        argv = argv or ("--address", "127.0.0.1")
        return self.admin("tls", "import", str(self.certs), *argv, stdin=pem)

    def files(self):
        return {str(f.relative_to(self.certs)): f.read_bytes() for f in self.certs.rglob("*") if f.is_file()}


class ImportCertTest(OwnCertCase):
    def test_import_takes_the_place_of_the_rsa_cert_and_moves_it_aside(self):
        before = self.files()
        crt, key = self.rsa
        code, _, err = self.load(crt + self.ca + key, "--address", "board.example")
        self.assertEqual(code, 0, err)
        after = self.files()
        self.assertEqual(after["own.crt"].decode(), crt + self.ca)
        self.assertEqual((self.certs / "own.key").stat().st_mode & 0o077, 0)
        self.assertEqual(after["ed25519.crt"], before["ed25519.crt"])
        self.assertEqual(after["ed25519.key"], before["ed25519.key"])
        self.assertNotIn("rsa.crt", after)
        kept = {name.rsplit("/", 1)[1]: data for name, data in after.items() if name.startswith("replaced/")}
        self.assertEqual(kept, {"rsa.crt": before["rsa.crt"], "rsa.key": before["rsa.key"]})
        # a later start must not bring the generated one back
        self.assertEqual(self.admin("tls", "init", str(self.certs))[0], 1)
        self.assertFalse((self.certs / "rsa.crt").exists())

    def test_renewal_keeps_every_earlier_cert_and_a_repeat_changes_nothing(self):
        self.assertEqual(self.load("".join(self.rsa))[0], 0)
        self.assertEqual(self.load("".join(self.ecdsa))[0], 0)
        self.assertEqual(len(list((self.certs / "replaced").glob("*/*.key"))), 2)
        before = self.files()
        code, out, _ = self.load("".join(self.ecdsa))
        self.assertEqual((code, self.files()), (0, before))
        self.assertIn("already in use", out)

    def test_the_leaf_goes_first_whatever_the_order(self):
        crt, key = self.ecdsa
        self.assertEqual(self.load(key + self.ca + crt)[0], 0)
        self.assertEqual((self.certs / "own.crt").read_text(), crt + self.ca)
        expected = subprocess.run(
            ["openssl", "x509", "-noout", "-fingerprint", "-sha256"], input=crt,
            capture_output=True, text=True, check=True,
        ).stdout.strip().split("=", 1)[1]
        self.assertIn(expected, self.admin("tls", "fingerprint", str(self.certs))[1])

    def test_unusable_certs_are_refused_and_change_nothing(self):
        rsa, ecdsa = self.rsa, self.ecdsa
        locked = subprocess.run(
            ["openssl", "pkey", "-aes256", "-passout", "pass:secret"], input=rsa[1],
            capture_output=True, text=True, check=True,
        ).stdout
        past = ("-not_before", "20200101000000Z", "-not_after", "20200201000000Z")
        future = ("-not_before", "20900101000000Z", "-not_after", "20910101000000Z")
        p256 = ["ec", "-pkeyopt", "ec_paramgen_curve:P-256"]
        cases = {
            "does not belong": (rsa[0] + ecdsa[1], ()),
            "expired on": ("".join(self.make("past", p256, extra=past)), ()),
            "not valid before": ("".join(self.make("future", p256, extra=future)), ()),
            "passphrase": (rsa[0] + locked, ()),
            "does not cover board.lan": ("".join(rsa), ("--address", "board.lan")),
            "no subjectAltName": ("".join(self.make("nameless", p256, san=None)), ()),
            "expected one PEM private key, found 0": (rsa[0], ()),
            "no PEM certificate": (rsa[1], ()),
            "browsers need": ("".join(self.make("ed", ["ed25519"])), ()),
            "does not accept": ("".join(self.make("weak", ["rsa:1024"])), ()),
        }
        before = self.files()
        for message, (pem, argv) in cases.items():
            with self.subTest(message):
                code, _, err = self.load(pem, *argv)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
                self.assertEqual(self.files(), before)

    def test_names_are_compared_as_a_browser_does(self):
        for name, address, expected in (
            ("192.168.1.10", "192.168.1.10", True),
            ("192.168.1.10", "192.168.1.1", False),
            ("*.example.com", "board.example.com", True),
            ("*.example.com", "a.board.example.com", False),
            ("*.example.com", "example.com", False),
            ("Board.LAN", "board.lan", True),
            ("FE80:0:0:0:0:0:0:1", "fe80::1", True),
        ):
            self.assertEqual(admin.same_address(name, address), expected, (name, address))

    def test_without_an_address_the_own_cert_must_cover_one_sb_uses(self):
        for san, expected in (("DNS:board.lan,IP:127.0.0.1", 1), ("DNS:board.lan,DNS:board.example", 0)):
            self.admin("tls", "init", str(self.certs), "--replace", "--san", san)
            code, _, err = self.admin("tls", "import", str(self.certs), stdin="".join(self.rsa))
            self.assertEqual(code, expected, err)

    def test_check_tells_whether_the_board_can_move_to_an_address(self):
        check = ("tls", "check", str(self.certs), "--address")
        self.assertEqual(self.admin(*check, "127.0.0.1")[0], 0)
        code, _, err = self.admin(*check, "10.0.0.9")
        self.assertEqual(code, 1)
        self.assertIn("is for 127.0.0.1, not 10.0.0.9", err)
        self.assertEqual(self.admin("tls", "check", str(self.certs / "none"), "--address", "10.0.0.9")[0], 0)

    def test_replace_makes_new_certs_and_keeps_the_old_ones(self):
        old = self.files()
        self.assertEqual(
            self.admin("tls", "init", str(self.certs), "--replace", "--san", "IP:10.0.0.9")[0], 0)
        self.assertNotEqual(self.files()["ed25519.crt"], old["ed25519.crt"])
        self.assertEqual(admin.cert_names((self.certs / "rsa.crt").read_text()), ["10.0.0.9"])
        self.assertEqual(len(list((self.certs / "replaced").glob("*/*"))), 4)
        # and it is the way back from an imported one
        self.assertEqual(self.load("".join(self.rsa))[0], 0)
        self.admin("tls", "init", str(self.certs), "--replace", "--san", "IP:10.0.0.9")
        self.assertFalse((self.certs / "own.crt").exists())
        self.assertTrue((self.certs / "rsa.crt").exists())

    def test_sb_gets_its_pinned_cert_next_to_an_own_ecdsa_or_rsa_one(self):
        """Under the deployed OpenSSL config: by its default OpenSSL would hand sb the ECDSA cert."""
        for kind, algorithm in (("ecdsa", "ecdsa_secp256r1_sha256"), ("rsa", "rsa_pss_rsae_sha256")):
            with self.subTest(kind):
                self.assertEqual(self.load("".join(getattr(self, kind)) + self.ca)[0], 0)
                port = self.start_server()
                with unittest.mock.patch.object(sb, "PIN_FILE", self.certs / "ed25519.crt"):
                    health = sb.Client(f"https://127.0.0.1:{port}", "t:x", None).call("GET", "/api/health")
                self.assertTrue(health["ok"])
                # what Chromium and the Android app offer: no Ed25519
                browser = subprocess.run(
                    ["openssl", "s_client", "-connect", f"127.0.0.1:{port}", "-brief", "-sigalgs",
                     "ecdsa_secp256r1_sha256:rsa_pss_rsae_sha256:rsa_pkcs1_sha256:ecdsa_secp384r1_sha384",
                     "-CAfile", str(self.made / "ca.crt"), "-verify_ip", "127.0.0.1"],
                    input=b"", capture_output=True, timeout=20,
                ).stderr.decode()
                self.assertIn(algorithm, browser)
                self.assertIn("Verification: OK", browser)

    def start_server(self):
        """A board on a free port in its own process, as OPENSSL_CONF is read only once."""
        script = (
            "import sys; from switchboard import server;"
            "h = server.make_server('127.0.0.1', 0, sys.argv[1], server.tls_context(sys.argv[2]));"
            "print(h.server_address[1], flush=True); h.serve_forever()"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script, str(Path(self.tmp.name) / "pq.db"), str(self.certs)], cwd=ROOT,
            env={**os.environ, "OPENSSL_CONF": str(ROOT / "deploy" / "openssl-pq.cnf")},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return int(proc.stdout.readline())


class ClientInstallerTest(OwnCertCase):
    """`switchboard.admin client`, which ./connect runs, and the script it prints."""

    def setUp(self):
        super().setUp()
        db = str(Path(self.tmp.name) / "t.db")
        self.httpd = make_server("127.0.0.1", 0, db, server.tls_context(str(self.certs)), True)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.store = self.httpd.RequestHandlerClass.store
        self.store.set_password("correct horse")
        env = {"SB_DB": db, "SB_TLS_DIR": str(self.certs), "SB_SAN": ""}
        for patch in (unittest.mock.patch.dict(os.environ, env),
                      unittest.mock.patch.object(admin, "PORT", self.httpd.server_address[1])):
            patch.start()
            self.addCleanup(patch.stop)
        self.home = Path(self.tmp.name) / "it's home"
        self.home.mkdir()
        self.config = self.home / ".config" / "switchboard"

    def connect(self, *argv):
        # 127.0.0.1 is all the test certificate names; without --address it is no use to others
        code, script, err = self.admin("client", "--address", "127.0.0.1", *argv)
        self.assertEqual(code, 0, err)
        return script

    def install(self, script, **env):
        return subprocess.run(["sh"], input=script, capture_output=True, text=True, timeout=60,
                              cwd=self.home, env={"PATH": os.environ["PATH"], "HOME": str(self.home), **env})

    def test_install_then_update_keeps_the_token(self):
        done = self.install(self.connect("desk.lan"))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("logged in as token:desk", done.stdout)
        self.assertIn("not on your PATH", done.stderr)
        token = (self.config / "token").read_text()
        self.assertEqual((self.config / "token").stat().st_mode & 0o777, 0o600)
        self.assertNotIn(token.strip(), done.stdout + done.stderr)

        (self.config / "server.pem").write_text("outdated")
        again = self.connect("desk")
        self.assertNotIn("sbt_", again)
        done = self.install(again, PATH=f"{self.home}/.local/bin:{os.environ['PATH']}")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("PATH", done.stderr)
        self.assertEqual((self.config / "token").read_text(), token)
        # the wrapper acts as the name the token is for, whatever this machine is called
        posted = subprocess.run([str(self.home / ".local/bin/sb"), "post", "hello"], cwd=self.home,
                                env={"PATH": os.environ["PATH"], "HOME": str(self.home)},
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(posted.returncode, 0, posted.stderr)

    def test_a_lost_token_is_explained_and_can_be_replaced(self):
        self.store.add_token("desk", ["desk:*", "ci-*"])
        done = self.install(self.connect("desk"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("connect --new-token desk | sh", done.stderr)
        done = self.install(self.connect("--new-token", "desk"))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([t["agents"] for t in self.store.tokens()], [["desk:*", "ci-*"]])

    def test_a_token_the_board_no_longer_accepts_is_explained(self):
        self.install(self.connect("desk"))
        self.store.revoke_token("desk")
        self.store.add_token("desk")
        done = self.install(self.connect("desk"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("--new-token desk", done.stderr)

    def test_a_truncated_script_does_nothing(self):
        script = self.connect("desk")
        body = script.rstrip("\n")
        cuts = [len(body) * i // 12 for i in range(1, 12)] + [len(body) - len("switchboard_setup"), len(body) - 3]
        for cut in cuts:
            self.install(script[:cut])
            self.assertEqual(list(self.home.iterdir()), [], f"cut at {cut} of {len(script)}")

    def test_another_program_called_sb_is_left_alone(self):
        other = self.home / ".local" / "bin" / "sb"
        other.parent.mkdir(parents=True)
        other.write_text("#!/bin/sh\necho something else\n")
        done = self.install(self.connect("desk"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("some other program", done.stderr)
        self.assertIn("something else", other.read_text())

    def test_bad_machine_names_and_addresses_create_no_token(self):
        for argv in (["a b"], ["x;reboot"], ["$(id)"], [""], ["desk:x"], ["--address", "10.0.0.9", "desk"], ["desk"]):
            with self.subTest(argv):  # the last one: a certificate for 127.0.0.1 only and no address given
                self.assertEqual(self.admin("client", *argv)[0], 1)
        self.assertEqual(self.store.tokens(), [])

    def test_address_is_the_saved_one_if_the_pinned_cert_covers_it(self):
        pem = self.make("names", ["ed25519"], san="DNS:localhost,IP:10.0.0.5,DNS:board.lan")[0]
        for san, given, expected in (
            ("", None, "10.0.0.5"), ("DNS:board.lan", None, "board.lan"),
            ("DNS:board.example.com", None, "10.0.0.5"), ("", "board.lan", "board.lan"),
        ):
            with unittest.mock.patch.dict(os.environ, {"SB_SAN": san}):
                self.assertEqual(admin.client_address(pem, given), expected)


class BoardUrlTest(unittest.TestCase):
    """sb has no built-in board address: --url, $SB_URL, then the url file from setup."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_file, self.old_env = sb.URL_FILE, os.environ.pop("SB_URL", None)
        sb.URL_FILE = Path(self.tmp.name) / "url"

    def tearDown(self):
        sb.URL_FILE = self.old_file
        if self.old_env is not None:
            os.environ["SB_URL"] = self.old_env
        self.tmp.cleanup()

    def test_order_is_flag_then_env_then_file(self):
        sb.URL_FILE.write_text("https://from-file:666\n")
        self.assertEqual(sb.board_url(None), "https://from-file:666")
        os.environ["SB_URL"] = "https://from-env:666"
        try:
            self.assertEqual(sb.board_url(None), "https://from-env:666")
            self.assertEqual(sb.board_url("https://from-flag:666"), "https://from-flag:666")
        finally:
            del os.environ["SB_URL"]

    def test_without_an_address_it_says_how_to_set_one(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            sb.board_url(None)
        self.assertIn("SB_URL", err.getvalue())
