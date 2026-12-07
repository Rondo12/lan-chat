# shared stuff for server.py and client.py so both sides frame messages the same way
# every message = one json object + "\n"

import json

# RP: if you change any of these, update section 2 of the report too
PORT = 5050
MAX_LINE = 4096   # bytes. anyone sending a longer line gets kicked
VOTE_TIMEOUT = 30  # seconds
COOLDOWN = 60      # seconds before a rejected name can ask again


class LineTooLong(Exception):
    pass


def valid_name(name):
    # RP: letters, digits, _ and - only, max 20. no spaces so /dm doesn't break
    # client checks this too so you find out before connecting
    return isinstance(name, str) and 1 <= len(name) <= 20 and all(c.isalnum() or c in "_-" for c in name)


def encode(msg):
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


def send_msg(sock, msg):
    # sendall not send. send() can stop halfway through
    sock.sendall(encode(msg))


class LineReader:
    # RP: recv() doesn't line up with our messages. one recv can be half a
    # message or two of them, so we keep a buffer and only hand back full lines

    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def messages(self):
        # gives back one message (dict) at a time, or None if a line wasn't valid json.
        # stops when the other side closes
        while True:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                if len(line) > MAX_LINE:
                    raise LineTooLong()
                if not line.strip():
                    continue  # skip empty lines (happens a lot typing into netcat)
                try:
                    msg = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    yield None
                    continue
                yield msg if isinstance(msg, dict) else None

            # still no newline and it's already too big, don't wait around
            if len(self.buf) > MAX_LINE:
                raise LineTooLong()
            try:
                data = self.sock.recv(4096)
            except OSError:
                return
            if not data:
                return  # closed
            self.buf += data
