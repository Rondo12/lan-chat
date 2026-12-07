# LAN Chat with Vote-to-Join

CSCI 156 group project: Ronnie Pabelonio, Isac Casanova, Ryland Bailey, Cesar Perdomo.

A chat room for computers on the same network. One machine runs the server and everyone else connects as a client. New users have to be voted in by at least 2/3 of the people already in the room.

Python 3.8 or newer, standard library only. Nothing to install.

## Files

| File | What it does |
| --- | --- |
| server.py | The server. One thread per client, vote logic, leave handling |
| client.py | Terminal client |
| protocol.py | Shared settings and the JSON-lines send/read helpers |
| test_chat.py | Automated tests for every case in the report |

## Running it

Open one terminal for the server:

```
python server.py
```

Then one terminal per person (on Mac/Linux it may be `python3` instead of `python`):

```
python client.py --name ronnie --reason "first one here"
python client.py --name isac --reason "in the 156 group"
```

To connect from another computer on the same Wi-Fi, use the server's IP address:

```
python client.py --host 192.168.1.20 --name cesar
```

Find the server's IP with `ipconfig` (Windows) or `ipconfig getifaddr en0` (Mac). The first time, Windows or macOS may ask whether Python can accept connections. Allow it on private networks. Campus Wi-Fi might block laptops from reaching each other, so a phone hotspot is the backup plan.

Server options: `--port 6000` to change the port, `--timeout 10` to shorten the vote timer (handy in the demo).

### Client commands

| Type this | What happens |
| --- | --- |
| any text | Sends to everyone |
| /dm isac hey | Private message to isac |
| /yes 3 or /no 3 | Vote on join request 3 |
| /who | Lists the members |
| /quit | Leaves the room |

## Running the tests

```
python -m unittest -v test_chat.py
```

All 16 tests should pass in about 3 seconds. They start a real server on a free port, so nothing else needs to be running.

## Live demo script (about 3 minutes)

Use 5 terminals on one laptop. Make the text big enough for the room to read.

1. **Server.** `python server.py --timeout 15`. Point out it's listening on port 5050.
2. **First user.** `python client.py --name ronnie --reason "first one here"`. Empty room, so it gets in right away.
3. **Accepted join.** `python client.py --name isac --reason "in the 156 group"`. Isac's window says it's waiting. In Ronnie's window, type `/yes 2`. Isac gets in.
4. **Chat.** Ronnie types `hey everyone`. Isac types `/dm ronnie only you see this`.
5. **Rejected join.** `python client.py --name stranger --reason "let me in"`. Both members get a vote prompt. Type `/no 3` in Ronnie's window. With 2 members both have to say yes, so one no ends the vote right away. Stranger gets "the members said no" and is disconnected.
6. **Clean leave.** Close Isac's terminal window. Ronnie sees "isac disconnected" and the server keeps running. (Typing /quit or pressing Ctrl+C instead shows "isac left".)
7. **Optional: timeout.** Start one more client and don't vote. After 15 seconds the vote fails on its own because no answer counts as no.

The request ids go up by one each time (1, 2, 3...). If you restart a step, read the id from the vote prompt instead of the script.

## Working on it with git

```
git clone https://github.com/<owner>/lan-chat.git
cd lan-chat
git checkout -b your-name-change       # your own branch
# ...edit, then run the tests...
git add .
git commit -m "Short note about what you changed"
git push -u origin your-name-change
```

Then open a pull request into `main` on GitHub and have someone else look it over before merging. Before starting something new, run `git checkout main` and `git pull` to get everyone's latest changes.
