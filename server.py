"""LAN chat server with vote-to-join.

Run:  python server.py            (listens on 0.0.0.0:5050)
      python server.py --port 6000
"""

import argparse
import math
import socket
import threading
import time
from collections import deque

from protocol import COOLDOWN, MAX_LINE, PORT, VOTE_TIMEOUT, LineReader, LineTooLong, send_msg, valid_name


class Conn:
    """One connected client. state goes new -> pending -> member, or ends in closed."""

    def __init__(self, sock, addr):
        self.sock = sock
        self.addr = addr
        self.name = None
        self.state = "new"
        # RP: the timer thread and this client's own thread can both send to
        # the same socket, so sends go through this lock or lines get mixed up
        self.send_lock = threading.Lock()

    def send(self, msg):
        with self.send_lock:
            try:
                send_msg(self.sock, msg)
            except OSError:
                pass  # the reader thread will notice the dead socket and clean up

    def close(self):
        with self.send_lock:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)  # wakes up the blocked recv()
            except OSError:
                pass
            self.sock.close()


class JoinRequest:
    def __init__(self, req_id, conn, reason):
        self.id = req_id
        self.conn = conn
        self.reason = reason


class Vote:
    def __init__(self, request, voters):
        self.request = request
        self.voters = set(voters)
        self.yes = set()
        self.no = set()
        self.timer = None


def required_votes(n):
    # RB: 2/3 rounded up. n=1 -> 1, n=2 -> 2, n=3 -> 2, n=4 -> 3
    return math.ceil(2 * n / 3)


class ChatServer:
    def __init__(self, host="0.0.0.0", port=PORT, vote_timeout=VOTE_TIMEOUT, cooldown=COOLDOWN, log=print):
        self.host = host
        self.port = port
        self.vote_timeout = vote_timeout
        self.cooldown = cooldown
        self.log = log

        # RP: everything below is shared between threads, only touch it while
        # holding self.lock
        self.lock = threading.Lock()
        self.members = {}      # lowercase name -> Conn
        self.queue = deque()   # JoinRequest objects waiting for their turn
        self.vote = None       # the one open Vote, or None
        self.cooldowns = {}    # lowercase name -> time the cooldown ends
        self.next_id = 1

        self.listener = None
        self.running = False

    # ---------- networking ----------

    def start(self):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # so we can restart right away without "address already in use"
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind((self.host, self.port))
        self.port = self.listener.getsockname()[1]  # matters when port=0 in the tests
        self.listener.listen()
        self.running = True
        self.log(f"server listening on {self.host}:{self.port}")

    def serve_forever(self):
        # RP: accept() wakes up every second so Ctrl+C works on Windows too.
        # without the timeout Windows ignores Ctrl+C until someone connects
        self.listener.settimeout(1.0)
        while self.running:
            try:
                sock, addr = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break  # listener was closed by stop()
            sock.settimeout(None)  # client sockets should block normally
            conn = Conn(sock, addr)
            self.log(f"connection from {addr[0]}:{addr[1]}")
            threading.Thread(target=self.handle_client, args=(conn,), daemon=True).start()

    def stop(self):
        self.running = False
        if self.listener:
            self.listener.close()
        with self.lock:
            if self.vote and self.vote.timer:
                self.vote.timer.cancel()
            everyone = list(self.members.values()) + [r.conn for r in self.queue]
            if self.vote:
                everyone.append(self.vote.request.conn)
        for c in everyone:
            c.close()

    def handle_client(self, conn):
        """RP: one of these threads runs per client. It reads lines and hands
        them to dispatch(). Sending happens after the lock is released (see flush)."""
        reader = LineReader(conn.sock)
        try:
            for msg in reader.messages():
                with self.lock:
                    out = self.dispatch(conn, msg)
                self.flush(out)
                if conn.state == "closed":
                    break
        except LineTooLong:
            # CP: no error message here on purpose, we just drop them
            self.log(f"{conn.addr[0]}:{conn.addr[1]} sent a line over {MAX_LINE} bytes, dropping")
        # CP: getting here means the client left, crashed, or we closed it.
        # treat all of those like a LEAVE so the room stays consistent
        # TODO(CP): a frozen laptop that never closes the socket stays "in" until
        # TCP gives up. a PING every ~15 s would catch that faster
        with self.lock:
            out = self.remove(conn, "disconnected")
        self.flush(out)
        conn.close()

    def flush(self, out):
        """RP: out is a list of (conn, message) pairs. A message of None means
        close that connection. We build the list while holding the lock and
        send after, so one slow client can't freeze the whole server."""
        for conn, msg in out:
            if msg is None:
                conn.close()
            else:
                conn.send(msg)

    # ---------- message handling (all of these run with self.lock held) ----------

    def dispatch(self, conn, msg):
        # RP: every incoming message goes through here. IC, if the client
        # ever gets a new message type, it needs a branch here too
        if msg is None or not isinstance(msg.get("type"), str):
            return [(conn, error("bad_message", "expected a JSON object with a type field"))]
        kind = msg["type"]
        if kind == "JOIN_REQ":
            return self.on_join_req(conn, msg)
        if kind == "LEAVE":
            return self.remove(conn, "left")
        if conn.state != "member":
            # pending (or brand new) clients can only ask to join or leave
            return [(conn, error("not_member", "you are not a member yet"))]
        if kind == "VOTE":
            return self.on_vote(conn, msg)
        if kind == "MSG":
            return self.on_msg(conn, msg)
        return [(conn, error("bad_message", f"unknown type {kind}"))]

    def on_join_req(self, conn, msg):
        if conn.state != "new":
            return [(conn, error("bad_message", "you already sent a join request"))]
        name, reason = msg.get("name"), msg.get("reason", "")
        if not valid_name(name) or not isinstance(reason, str):
            conn.state = "closed"
            return [(conn, error("bad_message", "name must be 1-20 letters, digits, _ or -")), (conn, None)]
        key = name.lower()

        until = self.cooldowns.get(key, 0)
        if until > time.time():
            conn.state = "closed"
            return [(conn, error("cooldown", f"wait {math.ceil(until - time.time())} s before asking again")), (conn, None)]
        if self.name_taken(key):
            conn.state = "closed"
            return [(conn, error("name_taken", f"{name} is already in use")), (conn, None)]

        conn.name = name
        conn.state = "pending"
        req = JoinRequest(self.next_id, conn, reason[:200])
        self.next_id += 1
        self.log(f"join request {req.id} from {name}: {reason!r}")

        # RB: empty room and nobody ahead of them -> nobody can vote, let them in
        if not self.members and self.vote is None and not self.queue:
            return self.admit(req, yes=0, no=0, required=0)

        self.queue.append(req)
        out = [(conn, {"type": "JOIN_PENDING", "request_id": req.id, "position": len(self.queue)})]
        out += self.start_next_vote()
        return out

    def name_taken(self, key):
        if key in self.members:
            return True
        if any(r.conn.name.lower() == key for r in self.queue):
            return True
        return self.vote is not None and self.vote.request.conn.name.lower() == key

    def start_next_vote(self):
        """RB: starts the vote for the next queued request, if nothing is open."""
        out = []
        while self.vote is None and self.queue:
            req = self.queue.popleft()
            if not self.members:
                # everyone left while this person was waiting
                out += self.admit(req, yes=0, no=0, required=0)
                continue
            self.vote = Vote(req, self.members.values())
            needed = required_votes(len(self.vote.voters))
            self.log(f"vote {req.id} open for {req.conn.name}, {needed} of {len(self.vote.voters)} needed")
            for voter in self.vote.voters:
                out.append((voter, {"type": "VOTE_REQ", "request_id": req.id, "name": req.conn.name,
                                    "reason": req.reason, "timeout_s": self.vote_timeout}))
            # the timer runs on its own thread, so it takes the lock itself
            self.vote.timer = threading.Timer(self.vote_timeout, self.on_timeout, args=(req.id,))
            self.vote.timer.daemon = True
            self.vote.timer.start()
        return out

    def on_vote(self, conn, msg):
        vote = self.vote
        if vote is None or msg.get("request_id") != vote.request.id:
            return [(conn, error("bad_message", "no open vote with that request_id"))]
        if conn not in vote.voters:
            # RB: someone who joined after the vote opened doesn't get a say
            return [(conn, error("not_voter", "you are not a voter in this vote"))]
        if conn in vote.yes or conn in vote.no:
            # only the first vote counts, ignore repeats
            # TODO(RB): ask the group if people should be able to change their vote
            return []
        if msg.get("accept") is True:
            vote.yes.add(conn)
        elif msg.get("accept") is False:
            vote.no.add(conn)
        else:
            return [(conn, error("bad_message", "accept must be true or false"))]
        return self.check_vote()

    def check_vote(self):
        """RB: close the vote early as soon as the answer can't change."""
        vote = self.vote
        n = len(vote.voters)
        needed = required_votes(n)
        yes = len(vote.yes)
        undecided = n - yes - len(vote.no)
        if n == 0 or yes >= needed:
            return self.finish_vote(True)
        if yes + undecided < needed:
            return self.finish_vote(False)
        return []

    def on_timeout(self, req_id):
        with self.lock:
            if self.vote is None or self.vote.request.id != req_id:
                return  # already finished before the timer fired
            # RB: anyone who didn't answer counts as a no
            out = self.finish_vote(len(self.vote.yes) >= required_votes(len(self.vote.voters)), timed_out=True)
        self.flush(out)

    def finish_vote(self, accepted, timed_out=False):
        vote = self.vote
        self.vote = None
        vote.timer.cancel()
        req = vote.request
        yes = len(vote.yes)
        # on a timeout, voters who never answered count as no
        no = len(vote.voters) - yes if timed_out else len(vote.no)
        needed = required_votes(len(vote.voters))
        self.log(f"vote {req.id} for {req.conn.name}: {'accepted' if accepted else 'rejected'} ({yes} yes, {no} no)")

        out = []
        closed = {"type": "VOTE_CLOSED", "request_id": req.id,
                  "outcome": "accepted" if accepted else "rejected", "yes": yes, "no": no}
        for voter in vote.voters:
            out.append((voter, closed))
        if accepted:
            out += self.admit(req, yes, no, needed)
        else:
            req.conn.state = "closed"
            self.cooldowns[req.conn.name.lower()] = time.time() + self.cooldown
            out.append((req.conn, {"type": "JOIN_RESULT", "request_id": req.id, "accepted": False,
                                   "yes": yes, "no": no, "required": needed}))
            out.append((req.conn, None))
        out += self.start_next_vote()
        return out

    def admit(self, req, yes, no, required):
        conn = req.conn
        conn.state = "member"
        others = list(self.members.values())
        self.members[conn.name.lower()] = conn
        self.log(f"{conn.name} joined ({len(self.members)} members)")
        out = [(conn, {"type": "JOIN_RESULT", "request_id": req.id, "accepted": True,
                       "yes": yes, "no": no, "required": required}),
               (conn, {"type": "MEMBER_LIST", "members": [c.name for c in self.members.values()]})]
        out += [(m, {"type": "MEMBER_JOINED", "name": conn.name}) for m in others]
        return out

    def on_msg(self, conn, msg):
        # RP: to=None means everyone except the sender (the client prints its own copy)
        text, to = msg.get("text"), msg.get("to")
        if not isinstance(text, str) or not text.strip():
            return [(conn, error("bad_message", "text must be a non-empty string"))]
        out_msg = {"type": "MSG", "from": conn.name, "text": text, "to": to, "ts": int(time.time())}
        if to is None:
            return [(m, out_msg) for m in self.members.values() if m is not conn]
        if not isinstance(to, str) or to.lower() not in self.members:
            return [(conn, error("unknown_user", f"no member named {to}"))]
        return [(self.members[to.lower()], out_msg)]

    def remove(self, conn, reason):
        """CP: handles LEAVE and disconnects the same way."""
        out = []
        old_state = conn.state
        conn.state = "closed"
        if old_state == "member":
            del self.members[conn.name.lower()]
            self.log(f"{conn.name} {reason}")
            out += [(m, {"type": "MEMBER_LEFT", "name": conn.name, "reason": reason}) for m in self.members.values()]
            vote = self.vote
            if vote and conn in vote.voters:
                # drop them from the vote and redo the math with who's left
                vote.voters.discard(conn)
                vote.yes.discard(conn)
                vote.no.discard(conn)
                out += self.check_vote()
        elif old_state == "pending":
            # CP: a requester who leaves mid-vote cancels it, one still in line just drops out
            if self.vote and self.vote.request.conn is conn:
                vote = self.vote
                self.vote = None
                vote.timer.cancel()
                self.log(f"vote {vote.request.id} cancelled, {conn.name} left")
                closed = {"type": "VOTE_CLOSED", "request_id": vote.request.id, "outcome": "cancelled",
                          "yes": len(vote.yes), "no": len(vote.no)}
                out += [(v, closed) for v in vote.voters]
                out += self.start_next_vote()
            else:
                self.queue = deque(r for r in self.queue if r.conn is not conn)
        if reason == "left" and old_state != "closed":
            out.append((conn, None))  # we close their socket after any last messages
        return out


def error(code, detail):
    return {"type": "ERROR", "code": code, "detail": detail}


def main():
    parser = argparse.ArgumentParser(description="LAN chat server with vote-to-join")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--timeout", type=int, default=VOTE_TIMEOUT, help="vote timeout in seconds")
    args = parser.parse_args()

    server = ChatServer(args.host, args.port, vote_timeout=args.timeout)
    server.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.stop()


if __name__ == "__main__":
    main()
