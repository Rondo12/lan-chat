"""Automated tests for the vote-to-join server.

Run:  python -m unittest -v test_chat.py

RP: each test starts a real server on a free port and talks to it over real
sockets, so the framing and the threads get tested too. vote timeout is 1 s
and cooldown is 2 s here so the whole file runs in a few seconds.
next step: add a test for the PING idea once CP gets to it
"""

import json
import socket
import threading
import time
import unittest

from server import ChatServer, required_votes


class TestClient:
    """Tiny client that just sends and reads JSON lines."""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.buf = b""

    def send(self, msg):
        self.sock.sendall((json.dumps(msg) + "\n").encode())

    def send_raw(self, data):
        self.sock.sendall(data)

    def recv(self, timeout=3):
        self.sock.settimeout(timeout)
        while b"\n" not in self.buf:
            data = self.sock.recv(4096)
            if not data:
                raise ConnectionError("closed")
            self.buf += data
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)

    def expect(self, kind, timeout=3):
        """Reads until a message of this type shows up, skipping others."""
        end = time.time() + timeout
        while time.time() < end:
            msg = self.recv(timeout=max(0.05, end - time.time()))
            if msg["type"] == kind:
                return msg
        raise AssertionError(f"never got {kind}")

    def nothing(self, wait=0.3):
        """Checks that no message arrives for a bit."""
        try:
            msg = self.recv(timeout=wait)
        except socket.timeout:
            return
        raise AssertionError(f"did not expect {msg}")

    def closed(self, timeout=3):
        """True if the server closed this connection."""
        end = time.time() + timeout
        try:
            while time.time() < end:
                self.recv(timeout=max(0.05, end - time.time()))
        except (ConnectionError, OSError):
            return True
        return False

    def close(self):
        self.sock.close()


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.server = ChatServer("127.0.0.1", 0, vote_timeout=1, cooldown=2, log=lambda *_: None)
        self.server.start()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.server.stop()

    def connect(self):
        c = TestClient(self.server.port)
        self.clients.append(c)
        return c

    def join_empty(self, name):
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": name, "reason": "first"})
        self.assertTrue(c.expect("JOIN_RESULT")["accepted"])
        c.expect("MEMBER_LIST")
        return c

    def join_voted(self, name, voters):
        """Has every voter say yes so `name` gets in."""
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": name, "reason": "test"})
        rid = c.expect("JOIN_PENDING")["request_id"]
        for v in voters:
            v.expect("VOTE_REQ")
            v.send({"type": "VOTE", "request_id": rid, "accept": True})
        self.assertTrue(c.expect("JOIN_RESULT")["accepted"])
        c.expect("MEMBER_LIST")
        for v in voters:
            v.expect("MEMBER_JOINED")
        return c

    # --- the cases from the report ---

    def test_threshold_table(self):
        self.assertEqual([required_votes(n) for n in range(1, 7)], [1, 2, 2, 3, 4, 4])

    def test_first_user_auto_admitted(self):
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": "ronnie", "reason": "first"})
        result = c.expect("JOIN_RESULT")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["required"], 0)
        self.assertEqual(c.expect("MEMBER_LIST")["members"], ["ronnie"])

    def test_two_members_both_must_say_yes(self):
        a = self.join_empty("ronnie")
        b = self.join_voted("isac", [a])
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": "ryland", "reason": "x"})
        rid = c.expect("JOIN_PENDING")["request_id"]
        a.expect("VOTE_REQ")
        b.expect("VOTE_REQ")
        a.send({"type": "VOTE", "request_id": rid, "accept": True})
        c.nothing()  # one yes isn't enough with 2 members
        b.send({"type": "VOTE", "request_id": rid, "accept": True})
        result = c.expect("JOIN_RESULT")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["required"], 2)

    def test_three_members_two_yes_ends_early(self):
        a = self.join_empty("ronnie")
        b = self.join_voted("isac", [a])
        c = self.join_voted("ryland", [a, b])
        d = self.connect()
        d.send({"type": "JOIN_REQ", "name": "cesar", "reason": "x"})
        rid = d.expect("JOIN_PENDING")["request_id"]
        for v in (a, b, c):
            v.expect("VOTE_REQ")
        a.send({"type": "VOTE", "request_id": rid, "accept": True})
        b.send({"type": "VOTE", "request_id": rid, "accept": True})
        result = d.expect("JOIN_RESULT", timeout=0.8)  # well before the 1 s timeout
        self.assertTrue(result["accepted"])
        self.assertEqual(c.expect("VOTE_CLOSED")["outcome"], "accepted")

    def test_no_answer_counts_as_no(self):
        a = self.join_empty("ronnie")
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": "isac", "reason": "x"})
        c.expect("JOIN_PENDING")
        a.expect("VOTE_REQ")
        result = c.expect("JOIN_RESULT", timeout=3)  # nobody votes, timer fires
        self.assertFalse(result["accepted"])
        self.assertEqual(result["no"], 1)
        self.assertTrue(c.closed())

    def test_voter_leaves_mid_vote(self):
        a = self.join_empty("ronnie")
        b = self.join_voted("isac", [a])
        c = self.join_voted("ryland", [a, b])
        d = self.connect()
        d.send({"type": "JOIN_REQ", "name": "cesar", "reason": "x"})
        rid = d.expect("JOIN_PENDING")["request_id"]
        for v in (a, b, c):
            v.expect("VOTE_REQ")
        a.send({"type": "VOTE", "request_id": rid, "accept": True})
        c.close()  # ryland drops, now 2 voters and 2 yes needed
        left = a.expect("MEMBER_LEFT")
        self.assertEqual(left, {"type": "MEMBER_LEFT", "name": "ryland", "reason": "disconnected"})
        d.nothing()
        b.send({"type": "VOTE", "request_id": rid, "accept": True})
        result = d.expect("JOIN_RESULT")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["required"], 2)

    def test_requester_leaves_cancels_vote(self):
        a = self.join_empty("ronnie")
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": "isac", "reason": "x"})
        c.expect("JOIN_PENDING")
        a.expect("VOTE_REQ")
        c.close()  # like pressing Ctrl+C while pending
        self.assertEqual(a.expect("VOTE_CLOSED")["outcome"], "cancelled")

    def test_duplicate_name_refused(self):
        self.join_empty("ronnie")
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": "Ronnie", "reason": "x"})  # case doesn't matter
        self.assertEqual(c.expect("ERROR")["code"], "name_taken")
        self.assertTrue(c.closed())

    def test_two_requests_get_queued(self):
        a = self.join_empty("ronnie")
        c1, c2 = self.connect(), self.connect()
        c1.send({"type": "JOIN_REQ", "name": "isac", "reason": "x"})
        r1 = c1.expect("JOIN_PENDING")
        c2.send({"type": "JOIN_REQ", "name": "ryland", "reason": "x"})
        r2 = c2.expect("JOIN_PENDING")
        self.assertEqual(r2["position"], 1)  # first one already moved into the vote
        self.assertEqual(a.expect("VOTE_REQ")["name"], "isac")
        a.nothing()  # only one vote at a time
        a.send({"type": "VOTE", "request_id": r1["request_id"], "accept": True})
        self.assertTrue(c1.expect("JOIN_RESULT")["accepted"])
        # now the second vote opens with both members as voters
        self.assertEqual(a.expect("VOTE_REQ")["request_id"], r2["request_id"])
        self.assertEqual(c1.expect("VOTE_REQ")["request_id"], r2["request_id"])

    def test_long_line_gets_dropped(self):
        a = self.join_empty("ronnie")
        a.send_raw(b"x" * 5000)
        self.assertTrue(a.closed())

    def test_pending_client_cannot_chat(self):
        self.join_empty("ronnie")
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": "isac", "reason": "x"})
        c.expect("JOIN_PENDING")
        c.send({"type": "MSG", "text": "hi", "to": None})
        self.assertEqual(c.expect("ERROR")["code"], "not_member")

    def test_rejected_name_has_cooldown(self):
        a = self.join_empty("ronnie")
        c = self.connect()
        c.send({"type": "JOIN_REQ", "name": "isac", "reason": "x"})
        rid = c.expect("JOIN_PENDING")["request_id"]
        a.expect("VOTE_REQ")
        a.send({"type": "VOTE", "request_id": rid, "accept": False})
        self.assertFalse(c.expect("JOIN_RESULT")["accepted"])
        again = self.connect()
        again.send({"type": "JOIN_REQ", "name": "isac", "reason": "please"})
        self.assertEqual(again.expect("ERROR")["code"], "cooldown")

    def test_chat_and_dm(self):
        a = self.join_empty("ronnie")
        b = self.join_voted("isac", [a])
        c = self.join_voted("ryland", [a, b])
        a.send({"type": "MSG", "text": "hey all", "to": None})
        self.assertEqual(b.expect("MSG")["text"], "hey all")
        self.assertEqual(c.expect("MSG")["from"], "ronnie")
        a.send({"type": "MSG", "text": "psst", "to": "isac"})
        self.assertEqual(b.expect("MSG")["to"], "isac")
        c.nothing()
        a.send({"type": "MSG", "text": "?", "to": "nobody"})
        self.assertEqual(a.expect("ERROR")["code"], "unknown_user")

    def test_leave_notifies_everyone(self):
        a = self.join_empty("ronnie")
        b = self.join_voted("isac", [a])
        b.send({"type": "LEAVE"})
        self.assertEqual(a.expect("MEMBER_LEFT"), {"type": "MEMBER_LEFT", "name": "isac", "reason": "left"})
        self.assertTrue(b.closed())

    def test_bad_json_gets_error(self):
        a = self.join_empty("ronnie")
        a.send_raw(b"this is not json\n")
        self.assertEqual(a.expect("ERROR")["code"], "bad_message")

    def test_split_and_joined_lines(self):
        # one message split across two sends, then two messages in one send
        a = self.join_empty("ronnie")
        b = self.join_voted("isac", [a])
        a.send_raw(b'{"type":"MSG","te')
        time.sleep(0.1)
        a.send_raw(b'xt":"one","to":null}\n{"type":"MSG","text":"two","to":null}\n')
        self.assertEqual(b.expect("MSG")["text"], "one")
        self.assertEqual(b.expect("MSG")["text"], "two")


if __name__ == "__main__":
    unittest.main()
