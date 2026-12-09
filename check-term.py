#!/usr/bin/env python3
"""Open the instructor's terminal seat the way a student does, and type `make test`.

    nix-shell -p python3Packages.websocket-client --run \
        'python3 check-term.py <dir> <link> [command] [seconds]'   # the transcript lands in <dir>/terminal.txt

`exam.py <seats.yml> check` runs it, with the instructor's link, for an exam
whose image is a terminal (images/terminal/seat.json). It follows the desk's
link, which is a 302 that sets the seat's cookie and lands in /sN/; fetches
the seat's page and the token ttyd hands out there; opens the terminal's
websocket with the cookie, which the proxy turns into the seat's basic auth;
waits for the prompt; types the command, with `; echo "the check: exit $?"`
after it; waits for that line, up to 120 seconds (an nvcc build and its run
take about ten); and prints the screen as text, the escape sequences
stripped. No browser is involved.

What it taught: ttyd's first websocket message must carry the token from
/token, or ttyd closes the socket; websocket-client's recv() can block past
its timeout on this stream, so the frames are read behind select() with a
deadline, and pings are answered by hand; and Cloudflare refuses Python's
default user agent before the desk sees it. Written 2026-10-21.
"""
import http.cookiejar, json, re, select, sys, time, urllib.request
import websocket

OUT, LINK = sys.argv[1], sys.argv[2]
CMD = sys.argv[3] if len(sys.argv) > 3 else "make test"
WAIT = float(sys.argv[4]) if len(sys.argv) > 4 else 120
# What the shell prints when the command is done: the typed line echoes `$?`, the output a number.
DONE = re.compile(r"the check: exit (\d+)")

# Cloudflare, in front of the tunnel, refuses Python's own user agent with a 403
# before the desk sees the request (found 2026-10-21); a browser's name passes.
AGENT = "Mozilla/5.0 (X11; Linux x86_64) exam-ide check-term"
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
opener.addheaders = [("User-Agent", AGENT)]
resp = opener.open(LINK, timeout=20)     # the desk's 302, followed into the seat
page = resp.read().decode("utf-8", "replace")
seat_url = resp.geturl()
title = re.search(r"<title>([^<]*)", page)
print(f"desk: landed on {seat_url}")
print(f"seat page: {resp.status}, title {title.group(1).strip() if title else '?'!r}, "
      f"{'ttyd' if 'ttyd' in page.lower() else 'NOT ttyd'}")
seat_cookies = [c for c in jar if c.name == "seat"]
print(f"cookie: {'seat, for ' + seat_cookies[0].path if seat_cookies else 'NONE'}")
if not seat_url.rstrip("/").endswith(tuple(f"/s{i}" for i in range(1, 100))):
    print("not in a seat; stopping")
    sys.exit(1)

token = json.load(opener.open(seat_url.rstrip("/") + "/token", timeout=20))["token"]
cookie_header = "; ".join(f"{c.name}={c.value}" for c in jar)
ws_url = re.sub(r"^http", "ws", seat_url.rstrip("/")) + "/ws"
ws = websocket.create_connection(ws_url, subprotocols=["tty"], timeout=5,
                                 header=[f"Cookie: {cookie_header}", f"User-Agent: {AGENT}"])
ws.send_binary(json.dumps({"AuthToken": token, "columns": 120, "rows": 36}).encode())


def read(seconds, until=None):
    """Every output byte in the next `seconds`, pings answered, titles printed; with
    `until`, a regex, stop a second after the screen's text first matches it."""
    buf = b""
    end = time.time() + seconds
    while time.time() < end:
        if until and until.search("\n".join(lines(buf))):
            end = min(end, time.time() + 1)
            until = None
        ready, _, _ = select.select([ws.sock], [], [], 0.3)
        if not ready:
            continue
        fr = ws.recv_frame()
        if fr.opcode == 9:
            ws.pong(fr.data)
        elif fr.opcode == 8:
            print("the seat closed the socket")
            break
        elif fr.data[:1] == b"0":
            buf += fr.data[1:]
        elif fr.data[:1] == b"1":
            print(f"title: {fr.data[1:].decode('utf-8', 'replace')}")
    return buf


def lines(raw):
    text = raw.decode("utf-8", "replace")
    text = re.sub(r"\x1b\][^\x07]*\x07", "", text)       # titles
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)    # cursor, colours, modes
    text = re.sub(r"\x1b[()][A-Z0-9]|\x1b[=>]|\r", "", text)
    return [l.rstrip() for l in text.split("\n") if l.strip()]


before = read(3)
print("prompt:", (lines(before) or ["(nothing came)"])[-1][:100])
started = time.time()
ws.send_binary(b"0" + CMD.encode() + b'; echo "the check: exit $?"\r')
after = read(WAIT, DONE)
done = DONE.search("\n".join(lines(after)))
print(f"after `{CMD}`, " + (f"exit {done.group(1)} in {time.time() - started - 1:.0f} s" if done else
                            f"NOT finished in {WAIT:.0f} s") + "; the screen's last lines:")
for l in lines(after)[-12:]:
    print("  " + l[:140])
with open(f"{OUT}/terminal.txt", "wb") as f:
    f.write(before + after)
ws.close()
