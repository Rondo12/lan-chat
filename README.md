# lan-chat

Group project for CSCI 156 (Computer Networks) at Fresno State. Ronnie, Isac, Ryland and Cesar.

It's a chat room for computers on the same network. One computer runs the server and everyone else connects to it. The catch is you can't just join. The people already in the room get a vote, and you need at least 2/3 of them to say yes.

Only uses the Python standard library, so there's nothing to install. Python 3.6 or newer should work.

## Files

- `server.py` - the server
- `client.py` - the terminal client
- `protocol.py` - settings and the send/receive helpers both of them use
- `test_chat.py` - tests

## How to run it

Start the server in one terminal:

```
python server.py
```

Then open a terminal for each person and run the client (on Mac it might be `python3`):

```
python client.py --name ronnie --reason "first one here"
python client.py --name isac --reason "in the 156 group"
```

If you're on a different computer than the server, add `--host` with the server's IP:

```
python client.py --host 192.168.1.20 --name cesar
```

You can get the IP with `ipconfig` on Windows or `ipconfig getifaddr en0` on Mac. Windows/Mac might ask if Python can accept connections the first time, just allow it. Campus wifi sometimes blocks laptops from talking to each other, so if that happens use a phone hotspot.

The server uses port 5050 by default. `--port` changes it and `--timeout 10` makes the vote timer shorter (good for the demo).

Once you're in:

```
hey everyone        sends to everyone
/dm isac hey        private message to isac
/yes 3  or  /no 3   vote on request 3
/who                see who's in the room
/quit               leave
```

## Tests

```
python -m unittest -v test_chat.py
```

There are 16 and they should all pass in a few seconds. They start their own server so you don't need one running.

## Demo plan

5 terminals on one laptop, zoom in so people can read it.

1. Start the server with `python server.py --timeout 15`.
2. `python client.py --name ronnie --reason "first one here"`. Nobody's in the room yet so ronnie gets in right away.
3. `python client.py --name isac --reason "in the 156 group"`. Isac waits. In ronnie's window type `/yes 2` and isac gets in.
4. Ronnie types `hey everyone`, isac types `/dm ronnie only you see this`.
5. `python client.py --name stranger --reason "let me in"`. In ronnie's window type `/no 3`. With 2 members both have to say yes, so one no is enough and stranger gets kicked.
6. Close isac's window. Ronnie sees "isac disconnected" and the server is fine. (/quit or Ctrl+C shows "isac left" instead.)
7. If there's time: start another client and don't vote. After 15 s it fails on its own since no answer counts as no.

Request ids go up by 1 each time, so if something gets redone just use whatever id the vote message shows.

## Git

```
git clone https://github.com/Rondo12/lan-chat.git
cd lan-chat
git checkout -b yourname-whatever
```

Make your changes, run the tests, then:

```
git add .
git commit -m "what you changed"
git push -u origin yourname-whatever
```

Open a pull request into main and get someone else to look at it before merging. Do `git checkout main` and `git pull` before starting something new.
