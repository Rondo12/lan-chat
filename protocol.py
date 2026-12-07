"""Shared helpers for the LAN chat app.

RP: every message is one JSON object followed by a newline. server.py and
client.py both import this file so they always agree on the framing.
"""

import json

# RP: keep these numbers matching section 2 of the report
PORT = 5050
MAX_LINE = 4096   # bytes, a client that sends a longer line gets dropped
VOTE_TIMEOUT = 30  # seconds before a vote closes on its own
COOLDOWN = 60      # seconds a rejected name has to wait before asking again


class LineTooLong(Exception):
    pass


def valid_name(name):
    # RP: keep names simple so /dm and /who stay easy to type.
    # the client checks this too so people find out before connecting
    return isinstance(name, str) and 1 <= len(name) <= 20 and all(c.isalnum() or c in "_-" for c in name)


def encode(msg):
    # compact separators so lines stay short, ensure_ascii keeps it plain bytes
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


def send_msg(sock, msg):
    # sendall loops until every byte is out, send() alone can stop partway
    sock.sendall(encode(msg))


class LineReader:
    """Pulls complete lines out of a TCP stream.

    TCP is a byte stream so one recv() can give us half a message or two
    messages at once. We keep whatever is after the last newline for later.
    """

    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def messages(self):
        """Yields one decoded message at a time. Yields None for a line that
        isn't valid JSON so the caller can answer with an error.
        Stops when the other side closes the connection."""
        while True:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                if len(line) > MAX_LINE:
                    raise LineTooLong()
                if not line.strip():
                    continue  # ignore blank lines, handy when testing with netcat
                try:
                    msg = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    yield None
                    continue
                yield msg if isinstance(msg, dict) else None

            # no full line yet. if the leftover is already too big there's no
            # point waiting for the newline
            if len(self.buf) > MAX_LINE:
                raise LineTooLong()
            try:
                data = self.sock.recv(4096)
            except OSError:
                return
            if not data:
                return  # other side closed
            self.buf += data
