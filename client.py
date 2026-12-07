"""Terminal client for the LAN chat.

Run:  python client.py --name ronnie --reason "in the 156 group"
      python client.py --host 192.168.1.20 --name isac

Commands once you're in:
  any text          send to everyone
  /dm name text     private message
  /yes id, /no id   vote on a join request
  /who              list members
  /quit             leave
"""

import argparse
import os
import socket
import sys
import threading
import time

from protocol import PORT, LineReader, LineTooLong, send_msg, valid_name


class ChatClient:
    def __init__(self, sock):
        self.sock = sock
        # IC: CONNECTING -> PENDING -> MEMBER, or ends in REJECTED / LEFT
        self.state = "CONNECTING"
        self.members = set()
        self.open_votes = {}  # request_id -> name, so /yes and /no can be checked locally
        self.send_lock = threading.Lock()

    def send(self, msg):
        with self.send_lock:
            send_msg(self.sock, msg)

    # ---------- receiving (runs on its own thread) ----------

    def receive_loop(self):
        reader = LineReader(self.sock)
        try:
            for msg in reader.messages():
                if msg is not None:
                    self.handle(msg)
        except LineTooLong:
            show("! server sent a line that was too long")
        # IC: socket closed. input() in the main thread can't be interrupted,
        # so we end the whole program from here
        if self.state not in ("REJECTED", "LEFT"):
            show("! connection to the server was lost")
        os._exit(0)

    def handle(self, msg):
        kind = msg.get("type")
        if kind == "JOIN_PENDING":
            self.state = "PENDING"
            show(f"* waiting for the members to vote (you are #{msg['position']} in line)")
        elif kind == "JOIN_RESULT":
            if msg["accepted"]:
                self.state = "MEMBER"
                if msg["required"] == 0:
                    show("* the room was empty, so you're in")
                else:
                    show(f"* you're in! ({msg['yes']} yes, {msg['no']} no)")
                show("  type to chat, /dm name text, /who, /quit")
            else:
                self.state = "REJECTED"
                show(f"* the members said no ({msg['yes']} yes, {msg['no']} no, needed {msg['required']})")
        elif kind == "MEMBER_LIST":
            self.members = set(msg["members"])
            show("* members: " + ", ".join(msg["members"]))
        elif kind == "MEMBER_JOINED":
            self.members.add(msg["name"])
            show(f"* {msg['name']} joined")
        elif kind == "MEMBER_LEFT":
            self.members.discard(msg["name"])
            how = "disconnected" if msg["reason"] == "disconnected" else "left"
            show(f"* {msg['name']} {how}")
        elif kind == "VOTE_REQ":
            rid = msg["request_id"]
            self.open_votes[rid] = msg["name"]
            reason = f' ("{msg["reason"]}")' if msg["reason"] else ""
            show(f"? {msg['name']} wants to join{reason}. type /yes {rid} or /no {rid} ({msg['timeout_s']} s)")
        elif kind == "VOTE_CLOSED":
            name = self.open_votes.pop(msg["request_id"], "the requester")
            show(f"* vote on {name} {msg['outcome']} ({msg['yes']} yes, {msg['no']} no)")
        elif kind == "MSG":
            when = time.strftime("%H:%M", time.localtime(msg["ts"]))
            if msg["to"] is None:
                show(f"[{when}] {msg['from']}: {msg['text']}")
            else:
                show(f"[{when}] (dm) {msg['from']}: {msg['text']}")
        elif kind == "ERROR":
            if msg["code"] in ("name_taken", "cooldown"):
                self.state = "REJECTED"
            show(f"! {msg['code']}: {msg['detail']}")

    # ---------- typing (main thread) ----------

    def input_loop(self):
        while True:
            try:
                line = input()
            except (EOFError, KeyboardInterrupt):
                line = "/quit"
            line = line.strip()
            if not line:
                continue
            try:
                if not self.run_command(line):
                    return
            except OSError:
                show("! could not send, the connection is gone")
                return

    def run_command(self, line):
        """Returns False when the user quits."""
        if line == "/quit":
            self.state = "LEFT"
            self.send({"type": "LEAVE"})
            show("* bye")
            return False
        if self.state != "MEMBER":
            show("! you can't do that until you're let in (type /quit to give up)")
            return True

        if line == "/who":
            show("* members: " + ", ".join(sorted(self.members)))
        elif line.startswith("/dm "):
            parts = line.split(" ", 2)
            if len(parts) < 3:
                show("! usage: /dm name text")
            else:
                self.send({"type": "MSG", "text": parts[2], "to": parts[1]})
                show(f"[{now()}] (dm to {parts[1]}) you: {parts[2]}")
        elif line.startswith("/yes ") or line.startswith("/no "):
            cmd, _, rid = line.partition(" ")
            if not rid.strip().isdigit():
                show(f"! usage: {cmd} id")
            elif int(rid) not in self.open_votes:
                # IC: happens if you vote after it already closed early
                show(f"! there's no open vote with id {rid.strip()}")
            else:
                self.send({"type": "VOTE", "request_id": int(rid), "accept": cmd == "/yes"})
        elif line.startswith("/"):
            show("! unknown command. try /dm, /yes, /no, /who or /quit")
        else:
            self.send({"type": "MSG", "text": line, "to": None})
            # IC: the server doesn't echo our own messages back, so print them here
            show(f"[{now()}] you: {line}")
        return True


# TODO(IC): if a message comes in while you are typing, it prints in the
# middle of your line. fine for the demo, maybe look at curses later
def show(text):
    print(text, flush=True)


def now():
    return time.strftime("%H:%M")


def main():
    parser = argparse.ArgumentParser(description="LAN chat client")
    parser.add_argument("--host", default="127.0.0.1", help="server IP address")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--name")
    parser.add_argument("--reason")
    args = parser.parse_args()

    name = args.name or input("name: ").strip()
    if not valid_name(name):
        show("! names can be 1-20 letters, digits, _ or - (no spaces)")
        sys.exit(1)
    reason = args.reason if args.reason is not None else input("why do you want to join? ").strip()

    try:
        sock = socket.create_connection((args.host, args.port), timeout=5)
    except OSError as e:
        show(f"! could not connect to {args.host}:{args.port} ({e})")
        sys.exit(1)
    sock.settimeout(None)  # the 5 s timeout was only for connecting

    client = ChatClient(sock)
    threading.Thread(target=client.receive_loop, daemon=True).start()
    client.send({"type": "JOIN_REQ", "name": name, "reason": reason})
    show(f"* connected to {args.host}:{args.port}, asking to join as {name}")
    client.input_loop()
    # IC: give the LEAVE a moment to go out before the process ends
    time.sleep(0.2)
    sock.close()


if __name__ == "__main__":
    main()
