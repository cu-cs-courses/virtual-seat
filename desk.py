#!/usr/bin/env python3
"""The front desk: a student's own ID becomes their seat, logged in.

GET /?id=P00000000 looks the ID up in seats.csv (id, name, seat, password),
logs in to that seat's code-server on the student's behalf, hands the browser
the session cookie for /sN/ and redirects there. The quiz's header carries the
link with Brightspace's {OrgDefinedId} replace string, so nobody types
anything; GET / with no ID, or an unknown one, shows a one-field form for the
ID instead. Every lookup is appended to desk.log with the time and the
address it came from. Runs inside the exam network, where the seats are.
seats.csv, open.txt, close.txt, token.txt and taken.json are read on every
lookup, so editing them is enough; nothing needs restarting. A student's link
must carry the exam's token as ?t=..., so the link is different for every
exam and a URL remembered from one is useless at the next; `exam.py token`
makes it and `exam.py header` prints the header that carries it. Without
token.txt the desk opens nothing: the token is what stands between a stranger
who has the address and a seat, so a missing one is a desk not set up, not a
desk open to all.

A seat binds to the first computer that opens it: the first lookup for an ID
records the client's address in taken.json, and a lookup from another address
is refused and logged. A student who gave a friend their ID is then the one
refused in the room, where it shows. A reload or a new tab from the same
machine is fine; moving a student to another machine is their line removed
from taken.json, which is re-read on every lookup. Students are also refused
before the time in open.txt ("2026-10-07 08:55"), so no seat is bound from
home the night before. Only the instructor's words (DESK_INSTRUCTOR, from
seats.yml's `instructor:`; none without it) are exempt from both, never bound
and never refused -- but never exempt from the token, nor, once the exam has
one, from the instructor's secret (below). The instructor's Brightspace ID is
not exempt from anything: should a quiz header ever carry it for every
student, binding refuses all but the first and shows the fault at once.

The desk answers only the proxy. It sits on the seats' network, so a
student's terminal can reach it directly, and with a classmate's ID and the
token -- which every student has -- it would hand over the classmate's cookie
or bind their ID to the wrong address. So the proxy adds X-Desk-Key, a secret
made at each start and given to both containers, and a request without it is
refused and logged with the address it came from (2026-10-08).

Submit (2026-10-09). When seats.csv gives a student a GitHub handle, /submit
behind the same rules shows a button, and pressing it sends the seat's files
to the student's repository: the desk writes a request into spool/, the
submitter (submit.py, the one container that can reach GitHub and the one
nothing can reach) commits the files on top of the repository and pushes with
its deploy key, and the desk shows the receipt it writes back. A student may
submit until the time in close.txt, as often as they like; the last one
counts, and `exam.py collect` pushes the bell snapshot for anyone who never
did.

Every open seat at once (2026-10-20). /all, for the instructor's words only,
lists the seats with their repositories, and its button sends every seat
opened today, and the instructor's own, to GitHub: a push of reason
"progress", so the instructor can read the room's work during the period.
Artem, 2026-10-20: "it'd be good for me to have a Submit all button somewhere
handy so that i can check progress whenever i want." It is never a
student's submission: their receipt and `collect` both count only what the
student pressed, so the bell still pushes whatever came after. /log, behind
the same rules, is the desk's own record in a browser: the times, who is
bound where, the latest lines of desk.log and the latest pushes. /instructor
is the one page Brightspace links to: it leads to the others, the instructor's
seat and the repositories on GitHub (Artem, 2026-10-20: "one item in the
content that would lead to a page that dispatches further").

The seats' code, read where it is (2026-10-21). /code, for the instructor,
lists every seat with the files that differ from its handout and when they
were last saved, and /code?seat=sN shows each changed file whole, numbered as
the editor numbers it, with the student's lines tinted and the diff from the
handout under it. Artem, 2026-10-21: "a simple way for me to inspect the code
in seats without sending it to GitHub." The seats' files are mounted here
read-only, at /desk/work, so the desk cannot write to them whatever it does;
the handout is each seat's own first commit, which `up` made before anyone
typed; git only reads (rev-list, ls-tree, ls-files, cat-file, never status
or a diff against the files, which can rewrite .git/index); a symbolic link
is named and never followed; and nothing is queued for the submitter, so
nothing reaches GitHub.

The instructor's secret (2026-10-21). Every student's link carries the token,
so an instructor's word wants more than the token beside it. When
instructor.txt exists, an instructor's word opens nothing without it as
?k=...: not /instructor, /all, /log, /code and /stop, and not the
instructor's own seat, its /files or its /submit (admit). Only the
instructor's links carry it, `exam.py header --for` and the Brightspace link
`exam.py links` makes; without the file the token and the word are the gate.
The word is a label, then, and the secret is what opens: a random one per
exam, made by `deploy`, and made anew after `exam.py token` makes a new
token. Artem, 2026-12-09: "I actually see no reason for it not be another
random token refreshed every time. I never type it in manually." The quiz's
own link opens the instructor's seat by the instructor's Brightspace ID,
which is no word and is bound like a student's. The secret never reaches the
log: log() blanks it, and the pages ask the browser to send no Referer, which
would otherwise carry it to the next page's log line.

Homework seats (2026-10-22): a student opens the seat in the lab by day and
at home by night, so bind.txt saying `off` (seats.yml's `bind: false`) lets a
seat open from any address. The first address is still recorded, every lookup
still logs its own, and one from an address other than the first logs
ELSEWHERE beside it; the token and the student's ID remain the gate. /files,
behind the same rules as the seat itself, answers a zip of the student's own project/ to hand in on
Brightspace: read from the read-only work/ mount by a walk that opens every
step with O_NOFOLLOW and never runs git, `.git/` and what the seat's .gitignore
names left out, and nothing over 2 MB a file. It gives nothing the seat does
not show already, so it is there for every exam as well.
"""
import base64, csv, datetime, difflib, errno, hashlib, hmac, html, http.server, io, json, os, re, secrets, stat, \
    subprocess, time, urllib.error, urllib.parse, urllib.request, zipfile

DATA = os.environ.get("DESK_DATA", "/desk/data")
FOLDER = "/home/coder/project"
# A seat's container is this prefix and the seat: exam-s1, or cs-101-m1-s1
# when the tool names an exam's seats after the exam.
SEATS = os.environ.get("DESK_SEATS", "exam-")
# What kind of seat sits behind /sN/, and on which port: code-server, logged in
# to for its session cookie, or a terminal (images/terminal), let in on the
# desk's own cookie, which the proxy turns into the seat's basic auth.
SEAT_KIND = os.environ.get("DESK_SEAT_KIND", "code-server")
SEAT_PORT = os.environ.get("DESK_SEAT_PORT", "8080")
# The secret the proxy adds to everything it forwards; empty refuses everything.
KEY = os.environ.get("DESK_KEY", "")
SPOOL = os.path.join(DATA, "spool")
SUBMISSIONS = os.path.join(DATA, "submissions.log")
WAIT = 60   # seconds a Submit waits for GitHub before saying it is queued
# The seats' files, mounted read-only: <seat>/project, as work/ on the host.
WORK = os.environ.get("DESK_WORK", "/desk/work")
# The typing probe (the Java image's probe.js): on when seats.yml says probe: true.
# Its reports go to probe.jsonl, one line each, timings only.
PROBE = os.environ.get("DESK_PROBE", "") == "1"
PROBE_MOST = 64 * 1024   # the largest report taken; a real one is a few kilobytes
READ = 2 * 1024 * 1024   # a file bigger than this is named with its size, not read
SHOW = 256 * 1024        # the most of one file a page shows


def seats():
    """seats.csv, read on every lookup, so a line added during the exam counts at once."""
    table = {}
    with open(os.path.join(DATA, "seats.csv"), newline="") as f:
        for row in csv.DictReader(f):
            # repo, key and github are there when the exam has Submit: the
            # student's repository, the name its deploy key is filed under,
            # and their GitHub handle if they have one.
            table[row["id"].strip().upper()] = (row["name"].strip(), row["seat"].strip(), row["password"].strip(),
                                                {k: (row.get(k) or "").strip() for k in ("repo", "key", "github")})
    return table

PAGE = """<!doctype html><meta charset="utf-8"><title>Your seat</title>
<style>body{{font-family:sans-serif;max-width:36em;margin:4em auto;line-height:1.5}}
input{{font-size:1.2em;padding:.3em}}button{{font-size:1.2em;padding:.3em .8em}}
code{{background:#eee;padding:0 .2em}}</style>
<h1>Your seat</h1>{body}"""

# The seats' code: as wide as the screen, the code in monospace, the student's lines tinted.
WIDE = """<!doctype html><meta charset="utf-8"><title>The seats' code</title>
<style>body{{font-family:sans-serif;max-width:120em;margin:1em auto;padding:0 1em;line-height:1.4}}
code{{background:#eee;padding:0 .2em}}h2{{font-size:1.2em}}h3{{font-size:1em;margin:1.5em 0 .3em}}
h2{{position:sticky;top:0;z-index:1;background:#fff;margin:0;padding:.5em 0;border-bottom:1px solid #ddd}}
h3 small{{font-weight:normal;color:#666}}summary{{cursor:pointer;margin:.4em 0;color:#444}}
.code{{font-family:monospace;font-size:.9em;overflow-x:auto;border:1px solid #ddd;padding:.3em 0;tab-size:4}}
.code div{{white-space:pre;min-width:max-content;padding-right:1em}}
.code .n{{display:inline-block;width:3.5em;padding-right:1em;text-align:right;color:#999;user-select:none}}
.code .a{{background:#dcfce4}}.code .d{{background:#ffe4e1}}.code .h{{color:#888}}</style>
<h1>The seats' code</h1><div id="live">{body}</div>"""
# The code pages update themselves (Artem, 2026-12-09: "I'd prefer it updating
# itself with ajax (or whatever) every 30 seconds"): the same address fetched
# again with auto=1, which the desk does not log on /code, and #live swapped in
# place, the scroll and each open <details> kept. Not while the tab is hidden,
# which catches up when it is shown, nor while text is selected on the page.
LIVE = """<script>(function () {
  function tick() {
    if (document.hidden || String(window.getSelection())) return;
    var url = location.href + (location.search ? "&" : "?") + "auto=1";
    fetch(url, {credentials: "same-origin", cache: "no-store", referrerPolicy: "no-referrer"})
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (text) {
        if (!text) return;
        var fresh = new DOMParser().parseFromString(text, "text/html").getElementById("live");
        var live = document.getElementById("live");
        if (!fresh || !live) return;
        var open = [], y = window.scrollY;
        live.querySelectorAll("details").forEach(function (d, i) { if (d.open) open.push(i); });
        live.innerHTML = fresh.innerHTML;
        live.querySelectorAll("details").forEach(function (d, i) { if (open.indexOf(i) >= 0) d.open = true; });
        window.scrollTo(0, y);
      })
      .catch(function () {});
  }
  setInterval(tick, 30000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) tick(); });
})();</script>"""


def quiet(path, query):
    """A code page's own refresh, which is not a person looking: logged by nobody.
    Only on /code, so auto=1 on a student's link silences nothing."""
    return path.rstrip("/").endswith("/code") and (query.get("auto") or [""])[0] == "1"


def log(line):
    # The instructor's secret never reaches the log, wherever in a line it came from.
    line = re.sub(r"\bk=[A-Za-z0-9]+", "k=<secret>", line)
    with open(os.path.join(DATA, "desk.log"), "a") as f:
        f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")


TAKEN = os.path.join(DATA, "taken.json")
# Words only: an ID that can come out of a quiz header is bound like a student's.
INSTRUCTOR = {w.strip().upper() for w in os.environ.get("DESK_INSTRUCTOR", "").split(",") if w.strip()}


def exam_token():
    """The token this exam's link must carry (desk/token.txt); None when the file is absent, and then none is required."""
    try:
        with open(os.path.join(DATA, "token.txt")) as f:
            return f.read().strip() or None
    except OSError:
        return None


def instructor_secret():
    """The secret an instructor's word wants beside it as ?k=... (instructor.txt), for the
    instructor's pages and seat alike; None when the exam has none yet, and then the token
    and the word are the gate."""
    try:
        with open(os.path.join(DATA, "instructor.txt")) as f:
            return f.read().strip() or None
    except OSError:
        return None


def clock(name):
    """A time from open.txt or close.txt, New York time; None when the file is absent."""
    try:
        with open(os.path.join(DATA, name)) as f:
            return datetime.datetime.strptime(f.read().strip(), "%Y-%m-%d %H:%M")
    except (OSError, ValueError):
        return None


def last_stop():
    """What the last press of the stop button did, from stop.done, which the host's stop.sh
    writes; None before the first."""
    try:
        with open(os.path.join(DATA, "stop.done")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def binding():
    """Whether a seat binds to the first computer that opens it: yes, unless bind.txt says
    off, which `deploy` writes for seats.yml's `bind: false` (homework: the lab by day, home
    by night). Read on every lookup, like the rest."""
    try:
        with open(os.path.join(DATA, "bind.txt")) as f:
            return f.read().strip().lower() != "off"
    except OSError:
        return True


def taken():
    try:
        with open(TAKEN) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def take(ident, who):
    """The address this ID's seat is bound to: the first caller's, kept."""
    t = taken()
    if ident not in t:
        t[ident] = {"ip": who, "at": f"{datetime.datetime.now():%H:%M}"}
        with open(TAKEN, "w") as f:
            json.dump(t, f, indent=1)
    return t[ident]


def last_submit(ident, reasons=("submit",)):
    """The latest push for this ID, of these reasons, that changed what GitHub holds, from submissions.log;
    None if none did. A student's receipt is only what they pressed themselves."""
    last = None
    try:
        with open(SUBMISSIONS) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("id") == ident and r.get("ok") and not r.get("unchanged") and r.get("reason") in reasons:
                    last = r
    except OSError:
        pass
    return last


def enqueue(ident, name, seat, git, reason="submit"):
    """A request for the submitter; returns the path its result will appear at."""
    os.makedirs(SPOOL, exist_ok=True)
    now = datetime.datetime.now()
    base = os.path.join(SPOOL, f"{now:%Y%m%d-%H%M%S}-{seat}-{secrets.token_hex(3)}")
    req = {"id": ident, "name": name, "seat": seat, "repo": git["repo"], "key": git["key"], "github": git["github"],
           "source": f"work/{seat}/project", "reason": reason, "at": f"{now:%H:%M:%S}"}
    with open(base + ".tmp", "w") as f:
        json.dump(req, f)
    os.rename(base + ".tmp", base + ".req")   # whole, or not at all
    return base + ".done"


def one_row_per_seat(bound):
    """(id, name, seat, git, opened) per seat, in seat order: the student's row, or the
    instructor's for their own seat, whichever of its rows opened it."""
    rows = {}
    for rid, (rname, rseat, _, rgit) in seats().items():
        opened = rid in INSTRUCTOR or rid in bound
        if rseat not in rows or (opened and not rows[rseat][4]):
            rows[rseat] = (rid, rname, rseat, rgit, opened)
    return sorted(rows.values(), key=lambda r: int(r[2].lstrip("s") or 0))


# -- the seats' code, read in place: git that only reads ----------------------

def git_read(project, *args, data=None):
    """A git command that only reads, in a seat's repository; its output, as bytes."""
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0",
           # never a repository above the seat's, should the seat's own be missing
           "GIT_CEILING_DIRECTORIES": os.path.dirname(os.path.abspath(project))}
    # The seat's .git/config is the student's to write, and git obeys it: core.fsmonitor
    # names a command that `ls-files --others` runs, here, beside the token and every
    # seat's password (found 2026-10-22). A setting on the command line outranks the
    # repository's, so this one is fixed off.
    r = subprocess.run(["git", "--no-optional-locks", "-c", "safe.directory=*", "-c", "core.fsmonitor=false",
                        "-C", project, *args], input=data, capture_output=True, timeout=20, env=env)
    if r.returncode:
        raise RuntimeError((r.stderr.decode(errors="replace").strip().splitlines() or ["git failed"])[-1])
    return r.stdout


def blob_id(data, like):
    """The id git gives these bytes as a file, in the hash its ids are in (`like` is one)."""
    algo = hashlib.sha256 if len(like) == 64 else hashlib.sha1
    return algo(b"blob %d\0" % len(data) + data).hexdigest()


def blobs(project, ids):
    """The handout's files, by id, in one call."""
    if not ids:
        return {}
    out, found, i = git_read(project, "cat-file", "--batch", data=("\n".join(ids) + "\n").encode()), {}, 0
    while i < len(out):
        nl = out.index(b"\n", i)
        head = out[i:nl].split()
        if len(head) == 3:   # <id> blob <size>, then the bytes and a newline
            size = int(head[2])
            found[head[0].decode()] = out[nl + 1:nl + 1 + size]
            i = nl + 2 + size
        else:                # <id> missing
            i = nl + 1
    return found


def changes(seat):
    """What a seat holds that its handout did not. The handout is the seat's first commit,
    which `up` made from the starter and the seat README before anyone typed; the files are
    read where they are. Returns the files that differ, each a dict with path, what (changed,
    new, deleted, link, big, outside), mtime, before and after, and the names of those that
    do not. Build output the handout's .gitignore names is left out, as git leaves it out."""
    project = os.path.join(WORK, seat, "project")
    home = os.path.realpath(project)
    if not os.path.isdir(os.path.join(project, ".git")):
        raise RuntimeError("the seat has no repository, so no handout to compare with")
    root = git_read(project, "rev-list", "--max-parents=0", "HEAD").split()[-1].decode()
    handout = {}
    for entry in git_read(project, "ls-tree", "-r", "-z", root).split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            mode, _, oid = meta.split()
            handout[os.fsdecode(path)] = (mode.decode(), oid.decode())
    now = {os.fsdecode(p) for p in git_read(project, "ls-files", "-z", "--cached", "--others",
                                            "--exclude-standard").split(b"\0") if p}
    try:   # the seat README as `deploy` last shipped it, which `up` copies into every seat
        with open(os.path.join(DATA, "seat-readme.md"), "rb") as fh:
            readme = fh.read()
    except OSError:
        readme = None
    files, same = [], []
    for path in sorted(set(handout) | now):
        was = handout.get(path)
        full = os.path.join(project, path)
        try:
            st = os.lstat(full)
        except OSError:
            if was:
                files.append({"path": path, "what": "deleted", "oid": was[1], "mtime": None, "size": 0})
            continue
        f = {"path": path, "oid": was[1] if was else None, "mtime": st.st_mtime, "size": st.st_size}
        if stat.S_ISLNK(st.st_mode):
            # named, never followed: a link to the desk's own files would print them
            target = os.fsencode(os.readlink(full))
            if was and was[0] == "120000" and blob_id(target, was[1]) == was[1]:
                same.append(path)
                continue
            f.update(what="link", after=target)
        elif not stat.S_ISREG(st.st_mode):
            continue
        elif not os.path.realpath(full).startswith(home + os.sep):
            f["what"] = "outside"   # under a linked directory: not read
        elif st.st_size > READ:
            f["what"] = "big"
        else:
            fd = os.open(full, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as fh:
                data = fh.read(READ)
            if was and blob_id(data, was[1]) == was[1]:
                same.append(path)
                continue
            # `up` copies the seat README over README.md every time, so a seat made
            # before the README last changed holds the newer one, and it is the handout's
            if path == "README.md" and data == readme:
                same.append(path)
                continue
            f.update(what="changed" if was else "new", after=data)
        files.append(f)
    old = blobs(project, sorted({f["oid"] for f in files if f["oid"] and f["what"] in ("changed", "deleted")}))
    for f in files:
        f["before"] = old.get(f["oid"]) if f["oid"] else None
    return files, same


# -- a student's files, to take home: no git, no link followed ------------------

TAKE_TOTAL = 64 * 1024 * 1024   # the most one zip holds, uncompressed
TAKE_COUNT = 5000               # the most entries looked at in one seat


def open_in(project, rel):
    """A file under the seat's project, opened without following a link anywhere on the way:
    each directory by its descriptor, O_NOFOLLOW at every step, and never `..`. A student
    can put a link to /desk/data/seats.csv in their seat; the desk must never read it."""
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise OSError(f"not a plain path: {rel!r}")
    fd = os.open(project, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for p in parts[:-1]:
            nfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        # O_NONBLOCK: a FIFO in the seat would otherwise hold the desk until someone writes to it
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)


def ignore_rules(project):
    """The seat's own .gitignore as rules, (regex, negated, directories only, anchored), read as
    data and never handed to git, which would obey the seat's .git/config. The common forms:
    `#` comments, `!` negation, a trailing `/` for a directory, a leading or inner `/` to anchor
    the pattern at the top, `*`, `?`, `[...]` and `**`. A .gitignore below the top is not read."""
    try:
        fd = open_in(project, ".gitignore")
    except OSError:
        return []
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return []
        text = f.read(64 * 1024).decode("utf-8", "replace")
    rules = []
    for line in text.splitlines():
        line = line.rstrip(" \t\r")
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        if neg:
            line = line[1:]
        if line.startswith("\\"):
            line = line[1:]
        only_dir = line.endswith("/")
        line = line.rstrip("/")
        anchored = "/" in line
        line = line.lstrip("/")
        if not line:
            continue
        rx, i = "", 0
        while i < len(line):
            if line.startswith("**/", i):
                rx, i = rx + "(?:.*/)?", i + 3
            elif line.startswith("/**", i) and i + 3 == len(line):
                rx, i = rx + "/.*", i + 3
            elif line[i] == "*":
                rx, i = rx + (".*" if line.startswith("**", i) else "[^/]*"), i + (2 if line.startswith("**", i) else 1)
            elif line[i] == "?":
                rx, i = rx + "[^/]", i + 1
            elif line[i] == "[" and "]" in line[i + 2:]:
                end = line.index("]", i + 2)
                body = line[i + 1:end]
                rx += "[" + ("^" + body[1:] if body.startswith("!") else body).replace("\\", "\\\\") + "]"
                i = end + 1
            else:
                rx, i = rx + re.escape(line[i]), i + 1
        rules.append((re.compile(rx), neg, only_dir, anchored))
    return rules


def ignored(rules, rel, is_dir):
    """Whether the seat's .gitignore leaves this path out: the last rule that matches decides."""
    out, base = False, rel.rsplit("/", 1)[-1]
    for rx, neg, only_dir, anchored in rules:
        if (not only_dir or is_dir) and rx.fullmatch(rel if anchored else base):
            out = not neg
    return out


def take_home(seat):
    """What /files puts in the zip: (path, bytes, mode, mtime) for each file of the seat's
    project, and the names left out with why. Read from the read-only work/ mount, walked
    here rather than by git; `.git/` and what the .gitignore names are left out, as are
    links, which are named and never followed, and any file over READ (2 MB)."""
    project = os.path.join(WORK, seat, "project")
    rules = ignore_rules(project)
    files, left, total, seen = [], [], 0, 0
    todo = [""]
    while todo:
        rel_dir = todo.pop()
        try:
            fd = open_in(project, rel_dir) if rel_dir else os.open(project, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            continue
        try:
            names = sorted(os.listdir(fd))
        finally:
            os.close(fd)
        for n in names:
            seen += 1
            if seen > TAKE_COUNT:
                left.append(("...", f"more than {TAKE_COUNT} entries"))
                todo = []
                break
            rel = f"{rel_dir}/{n}" if rel_dir else n
            if n == ".git":
                continue
            try:
                fd = open_in(project, rel)
            except OSError as e:
                if e.errno == errno.ELOOP:      # a link: named, not followed
                    left.append((rel, "a link"))
                continue
            try:
                st = os.fstat(fd)
                if stat.S_ISDIR(st.st_mode):
                    if not ignored(rules, rel, True):
                        todo.append(rel)
                    continue
                if not stat.S_ISREG(st.st_mode) or ignored(rules, rel, False):
                    continue                    # a FIFO, a socket, a device; or ignored
                if st.st_size > READ:
                    left.append((rel, f"{st.st_size} bytes, over {READ // (1024 * 1024)} MB"))
                    continue
                if total + st.st_size > TAKE_TOTAL:
                    left.append((rel, f"past {TAKE_TOTAL // (1024 * 1024)} MB in all"))
                    continue
                chunks, size = [], 0
                while size <= READ:
                    chunk = os.read(fd, READ + 1 - size)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                data = b"".join(chunks)[:READ]
            finally:
                os.close(fd)
            total += len(data)
            files.append((rel, data, st.st_mode, st.st_mtime))
    return sorted(files), left


def text_lines(data):
    """A file's lines as the editor numbers them, or None for a binary file."""
    if data is None or b"\0" in data[:8192]:
        return None
    lines = data[:SHOW].decode("utf-8", "replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def shown(path):
    return html.escape(path.encode("utf-8", "surrogateescape").decode("utf-8", "replace"))


def saved(t):
    """A save time as the room says it: 10:21 (4 min ago), or the date when not today."""
    then, now = datetime.datetime.fromtimestamp(t), datetime.datetime.now()
    if then.date() != now.date():
        return f"{then:%m/%d %H:%M}"
    return f"{then:%H:%M} ({max(0, int((now - then).total_seconds() // 60))} min ago)"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def login(seat, password):
    """What lets the browser into the seat; None if the seat is down. For code-server, its
    session cookie, got by logging in as the student would. For a terminal seat, the password
    itself: it is the desk's cookie, which the proxy turns into the seat's basic auth, so the
    desk only looks that the seat answers to it."""
    if SEAT_KIND == "terminal":
        auth = base64.b64encode(f"student:{password}".encode()).decode()
        req = urllib.request.Request(f"http://{SEATS}{seat}:{SEAT_PORT}/token",
                                     headers={"Authorization": f"Basic {auth}"})
        try:
            urllib.request.urlopen(req, timeout=10).read()
        except Exception:
            return None
        return password
    data = urllib.parse.urlencode({"password": password}).encode()
    req = urllib.request.Request(f"http://{SEATS}{seat}:{SEAT_PORT}/login?base=./", data=data, method="POST")
    try:
        resp = urllib.request.build_opener(NoRedirect).open(req, timeout=10)
    except urllib.error.HTTPError as e:
        resp = e
    except Exception:
        return None
    for name, value in resp.headers.items():
        if name.lower() == "set-cookie" and value.startswith("code-server-session="):
            return value.split(";", 1)[0].split("=", 1)[1]
    return None


def probe_mark(seat, password):
    """The probe's cookie for a seat: the seat and a MAC of it under the seat's own
    password, so the desk knows which seat reports without trusting the page, and
    a restarted desk, which keeps the passwords, still knows it."""
    return f"{seat}.{hmac.new(password.encode(), f'probe:{seat}'.encode(), hashlib.sha256).hexdigest()[:24]}"


class Desk(http.server.BaseHTTPRequestHandler):
    def from_proxy(self):
        # Not through the proxy: a seat's terminal on the exam network. The
        # address is the seat's own, which says whose terminal it was.
        if not KEY or not hmac.compare_digest(self.headers.get("X-Desk-Key", ""), KEY):
            log(f"{self.client_address[0]} NOT-FROM-PROXY {self.command} {self.path!r}")
            self.reply(403, "Not from here.", "text/plain")
            return False
        return True

    def do_GET(self):
        if not self.from_proxy():
            return
        url = urllib.parse.urlparse(self.path)
        if url.path.rstrip("/") == "/health":
            return self.reply(200, "ok", "text/plain")
        query = urllib.parse.parse_qs(url.query)
        if url.path.rstrip("/") == "/submit":
            return self.submit(query, press=False)
        if url.path.rstrip("/") == "/all":
            return self.every_seat(query, press=False)
        if url.path.rstrip("/") == "/log":
            return self.desk_log(query)
        if url.path.rstrip("/") == "/instructor":
            return self.dispatch(query)
        if url.path.rstrip("/") == "/stop":
            return self.stop(query, press=False)
        if url.path.rstrip("/") == "/code":
            return self.code(query)
        if url.path.rstrip("/") == "/probe":
            return self.probe(None)
        if url.path.rstrip("/") == "/files":
            return self.files(query)
        found = self.admit(query, "Open my seat")
        if not found:
            return
        ident, name, seat, password, git, sent, who = found
        cookie = login(seat, password)
        log(f"{who} {ident} {name} {seat} {'cookie' if cookie else 'NO-COOKIE'}")
        if SEAT_KIND == "terminal":
            # The desk's own cookie: the proxy admits /sN/ on it and adds the seat's basic auth.
            target = f"/{seat}/"
            set_cookie = f"seat={password}; Path=/{seat}/; Secure; HttpOnly; SameSite=Lax"
        else:
            target = f"/{seat}/?folder={FOLDER}"
            set_cookie = f"code-server-session={cookie}; Path=/{seat}/; Secure; SameSite=Lax"
        if cookie:
            self.send_response(302)
            self.send_header("Set-Cookie", set_cookie)
            if PROBE and SEAT_KIND != "terminal":
                self.send_header("Set-Cookie", f"probe={probe_mark(seat, password)}; Path=/desk/probe; "
                                               "Secure; HttpOnly; SameSite=Strict")
            self.send_header("Location", target)
            self.end_headers()
            return
        # The seat did not answer: say where it is and what opens it.
        if SEAT_KIND == "terminal":
            # The cookie goes out all the same, so that the link works once the seat is
            # back; there is no password to type, since the proxy supplies it.
            body = (f"<p>{html.escape(name)}, your seat is <b>{seat}</b>, but it did not answer just now. "
                    f"Wait a moment, then <a href=\"{target}\">open it</a>; if that fails, "
                    f"{'try again in a few minutes' if not binding() else 'raise your hand'}.</p>")
            data = PAGE.format(body=body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Set-Cookie", set_cookie)
            self.end_headers()
            self.wfile.write(data)
            return
        body = (f"<p>{html.escape(name)}, your seat is <b>{seat}</b>, but it did not answer just now. "
                f"<a href=\"{target}\">Open it</a> and enter the password <code>{html.escape(password)}</code>; "
                f"if that fails, raise your hand.</p>")
        return self.reply(200, PAGE.format(body=body))

    def do_POST(self):
        if not self.from_proxy():
            return
        url = urllib.parse.urlparse(self.path)
        if url.path.rstrip("/") == "/probe":
            return self.probe(int(self.headers.get("Content-Length") or 0))
        if url.path.rstrip("/") not in ("/submit", "/all", "/stop"):
            return self.reply(404, "No such page.", "text/plain")
        length = min(int(self.headers.get("Content-Length") or 0), 4096)
        query = urllib.parse.parse_qs(self.rfile.read(length).decode(errors="replace"))
        if url.path.rstrip("/") == "/all":
            return self.every_seat(query, press=True)
        if url.path.rstrip("/") == "/stop":
            return self.stop(query, press=True)
        return self.submit(query, press=True)

    def admit(self, query, button):
        """The rules every page shares: the token, the list, the opening time,
        the one computer. The student's row if they pass; None, with the page
        already sent, if they do not."""
        ident = (query.get("id") or [""])[0].strip().upper()
        who = self.headers.get("CF-Connecting-IP") or self.client_address[0]
        # What the browser says about itself, for deciding what the desk may require
        # of it: LockDown Browser's agent string and the quiz page as the referer.
        if not quiet(urllib.parse.urlparse(self.path).path, query):
            log(f"{who} {ident or '-'} {self.command} {urllib.parse.urlparse(self.path).path} "
                f"agent={self.headers.get('User-Agent', '-')!r} referer={self.headers.get('Referer', '-')!r}")
        # The token first, and for everyone: the instructor's word included.
        token = exam_token()
        sent = (query.get("t") or [""])[0].strip()
        # A homework seat, binding off, is opened from home, where there is no quiz and no hand to raise.
        home = not binding()
        if not token:
            log(f"{who} {ident or '-'} NO-TOKEN-SET")
            self.reply(200, PAGE.format(body="<p>The seats are not set up yet.</p>" if home else
                                        "<p>The desk is not set up for this exam yet. Raise your hand.</p>"))
            return None
        if not hmac.compare_digest(sent, token):
            log(f"{who} {ident or '-'} WRONG-TOKEN {sent!r}")
            self.reply(200, PAGE.format(body="<p>That link is out of date. Open the one on Brightspace again.</p>"
                                        if home else "<p>That link is not this exam's. "
                                                     "Open the quiz in LockDown Browser and click its link.</p>"))
            return None
        if not ident:
            self.form("Type your student ID, the one on your card.", sent, button)
            return None
        found = seats().get(ident)
        if not found:
            log(f"{who} {ident} UNKNOWN")
            self.form(f"<b>{html.escape(ident)}</b> is not on the list. " +
                      ("Check the ID." if home else "Check the ID, or raise your hand."), sent, button)
            return None
        name, seat, password, git = found
        # An instructor's word is let past the opening time and the one-computer rule,
        # and every student's link carries the token: so once the exam has the
        # instructor's secret, a word opens nothing without it, the seat included
        # (2026-12-09). The instructor's Brightspace ID needs none: it is not a word,
        # and is bound like a student's.
        if ident in INSTRUCTOR:
            secret = instructor_secret()
            if secret and not hmac.compare_digest((query.get("k") or [""])[0].strip(), secret):
                log(f"{who} {ident} NO-SECRET")
                self.page("<p>This is an instructor's link without the instructor's secret. "
                          "Open it from the instructor's page on Brightspace.</p>")
                return None
        if ident not in INSTRUCTOR:
            when = clock("open.txt")
            if when and datetime.datetime.now() < when:
                log(f"{who} {ident} {name} {seat} EARLY, opens {when:%H:%M}")
                self.form(f"<b>{html.escape(name)}</b>, the exam opens at {when:%H:%M}. Come back then.", sent, button)
                return None
            # The first address is kept with binding off too: it is what says the seat
            # was opened, and when, on the instructor's pages.
            bound = take(ident, who)
            if bound["ip"] != who:
                if binding():
                    log(f"{who} {ident} {name} {seat} REFUSED, bound to {bound['ip']} since {bound['at']}")
                    self.form(f"<b>{html.escape(name)}</b>, your seat was opened from another computer "
                              f"at {bound['at']}. Raise your hand.", sent, button)
                    return None
                log(f"{who} {ident} {name} {seat} ELSEWHERE, first opened from {bound['ip']} at {bound['at']}; "
                    f"binding is off")
        return ident, name, seat, password, git, sent, who

    def submit(self, query, press):
        """GET: what Submit will do, and the last receipt. POST: do it."""
        found = self.admit(query, "Submit")
        if not found:
            return
        ident, name, seat, password, git, sent, who = found
        name_h, repo = html.escape(name), html.escape(git["repo"])
        if not (git["repo"] and git["key"]):
            log(f"{who} {ident} {name} {seat} SUBMIT-NO-REPO")
            return self.page(f"<p>{name_h}, seat <b>{seat}</b> has no repository to submit to. Raise your hand; "
                             f"what is in your seat at the end is kept either way.</p>")
        closes = clock("close.txt")
        if closes and datetime.datetime.now() >= closes:
            log(f"{who} {ident} {name} {seat} SUBMIT-CLOSED")
            last = last_submit(ident)
            then = ("Your last submission is what counts." if last else
                    f"What was in your seat then is sent to <code>{repo}</code> for you.")
            return self.page(f"<p>{name_h}, submitting closed at {closes:%H:%M}. {then}</p>" +
                             self.receipt(last, "Your last submission"))
        until = f" until {closes:%H:%M}" if closes else ""
        if not press:
            return self.page(
                f"<p>{name_h}, this sends the files in your seat, <b>{seat}</b>, to your repository, "
                f"<code>{repo}</code>. You can submit as often as you like{until}; the last one counts.</p>"
                f"<form method=\"post\"><input type=\"hidden\" name=\"id\" value=\"{html.escape(ident)}\">"
                f"<input type=\"hidden\" name=\"t\" value=\"{html.escape(sent)}\">"
                f"<button>Submit my files</button></form>" + self.receipt(last_submit(ident), "Your last submission"))
        done = enqueue(ident, name, seat, git)
        log(f"{who} {ident} {name} {seat} SUBMIT queued")
        deadline = time.time() + WAIT
        while time.time() < deadline and not os.path.exists(done):
            time.sleep(0.25)
        try:
            with open(done) as f:
                result = json.load(f)
        except (OSError, ValueError):
            log(f"{who} {ident} {name} {seat} SUBMIT-SLOW")
            return self.page(f"<p>{name_h}, your submission is queued: GitHub has not answered yet. Your files are "
                             f"safe in your seat. Come back to this page in a minute to see whether it arrived.</p>")
        if result.get("ok"):
            log(f"{who} {ident} {name} {seat} SUBMITTED {result.get('commit', '')[:10]}")
            return self.page(self.receipt(result, "Submitted") +
                             f"<p>You can submit again{until}; the last one counts.</p>")
        log(f"{who} {ident} {name} {seat} SUBMIT-FAILED {result.get('error', '')[:120]!r}")
        return self.page(f"<p>{name_h}, the submission did not reach <code>{repo}</code>: "
                         f"{html.escape(result.get('error', 'no reason given'))}.</p><p>Your files are safe in your "
                         f"seat, and what is there at the end is sent for you. Raise your hand.</p>")

    def files(self, query):
        """The student's own files as a zip, to hand in on Brightspace as for any assignment:
        behind the same rules as their seat, which shows them the same files already."""
        found = self.admit(query, "Download my files")
        if not found:
            return
        ident, name, seat, password, git, sent, who = found
        try:
            files, left = take_home(seat)
        except OSError as e:
            log(f"{who} {ident} {name} {seat} FILES-FAILED {e!r}")
            return self.page(f"<p>{html.escape(name)}, the files of seat <b>{seat}</b> could not be read just now. "
                             f"Your files are safe in your seat; try again in a minute.</p>")
        now = datetime.datetime.now()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for rel, data, mode, mtime in files:
                info = zipfile.ZipInfo("project/" + rel.encode("utf-8", "surrogateescape").decode("utf-8", "replace"),
                                       max(datetime.datetime.fromtimestamp(mtime), datetime.datetime(1980, 1, 1))
                                       .timetuple()[:6])
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | (mode & 0o755)) << 16
                z.writestr(info, data)
        body = buf.getvalue()
        out = ", ".join(f"{r} ({why})" for r, why in left[:5]) + (f" and {len(left) - 5} more" if len(left) > 5 else "")
        log(f"{who} {ident} {name} {seat} FILES {len(files)} files, {sum(len(d) for _, d, _, _ in files)} bytes, "
            f"zip {len(body)}" + (f"; left out {out}" if left else ""))
        filename = f"{SEATS.rstrip('-') or 'seat'}-{now:%Y-%m-%d-%H%M}.zip"
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f"attachment; filename=\"{filename}\"")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def instructor(self, query, button, what):
        """admit, and then the instructor's words only; the row, or None with the page sent."""
        found = self.admit(query, button)
        if not found:
            return None
        ident, name, seat, password, git, sent, who = found
        if ident not in INSTRUCTOR:
            log(f"{who} {ident} {name} {seat} {what}-REFUSED")
            self.page("<p>This page is the instructor's.</p>")
            return None
        # Every student holds the token; the instructor's secret, when the exam has
        # one, is what only the instructor's links carry. What was sent is not logged.
        secret = instructor_secret()
        if secret and not hmac.compare_digest((query.get("k") or [""])[0].strip(), secret):
            log(f"{who} {ident} {what}-NO-SECRET")
            self.page("<p>This page is the instructor's, and this link is not the instructor's link to it. "
                      "Open it from the instructor's link on Brightspace.</p>")
            return None
        return found

    def carry(self, query):
        """What every link on an instructor's page carries: the word, the token, and the secret."""
        keep = {n: (query.get(n) or [""])[0].strip() for n in ("id", "t", "k")}
        keep["id"] = keep["id"].upper()
        return urllib.parse.urlencode({n: v for n, v in keep.items() if v})

    def hidden(self, query):
        """The same, as a form's hidden fields."""
        return "".join(f"<input type=\"hidden\" name=\"{n}\" value=\"{html.escape(v)}\">"
                       for n, v in urllib.parse.parse_qsl(self.carry(query)))

    def links(self, q):
        """The instructor's pages, each linking the others."""
        return (f"<p><a href=\"instructor?{q}\">The instructor's page</a> &middot; <a href=\"code?{q}\">The seats' code</a> "
                f"&middot; <a href=\"all?{q}\">Every seat</a> &middot; <a href=\"log?{q}\">The desk's log</a> "
                f"&middot; <a href=\"stop?{q}\">Stop the exam</a> &middot; <a href=\"./?{q}\">My seat</a></p>")

    def dispatch(self, query):
        """The instructor's: the page Brightspace links to, leading to every other."""
        found = self.instructor(query, "Open the instructor's page", "INSTRUCTOR")
        if not found:
            return
        ident, name, seat, password, git, sent, who = found
        q = self.carry(query)
        rows = seats()
        bound, opens, closes = taken(), clock("open.txt"), clock("close.txt")
        # the instructor's seat is not a student's, whichever of its rows says so
        mine = {r[1] for i, r in rows.items() if i in INSTRUCTOR}
        students = {r[1] for r in rows.values()} - mine
        opened = {rows[i][1] for i in bound if i in rows} - mine
        # the repositories' common name: a student's repository is <org>/<handout>-<their handle>
        repos = sorted({g["repo"][:-len(g["key"]) - 1] for _, _, _, g in rows.values()
                        if g["repo"] and g["key"] and g["repo"].endswith("-" + g["key"])})
        last = None
        try:
            with open(SUBMISSIONS) as f:
                for line in f:
                    try:
                        last = json.loads(line)
                    except ValueError:
                        pass
        except OSError:
            pass
        items = [f"<li><a href=\"code?{q}\">The seats' code</a>: what each seat holds that its handout did not, "
                 f"read where it is; nothing is sent anywhere</li>"]
        if repos:
            items.append(f"<li><a href=\"all?{q}\">Every seat</a>: who opened theirs, and the button that sends "
                         f"every open seat to GitHub</li>")
        items.append(f"<li><a href=\"log?{q}\">The desk's log</a>: who is bound from where, every push, "
                     f"the desk's latest lines</li>")
        items.append(f"<li><a href=\"stop?{q}\">Stop the exam</a>: Submit closes, every seat is stopped, and "
                     f"what each opened seat holds goes to GitHub, behind a button</li>")
        items.append(f"<li><a href=\"./?{q}\">My seat</a>, {seat}</li>")
        for prefix in repos:
            org, rest = prefix.split("/", 1)
            items.append(f"<li><a href=\"https://github.com/orgs/{html.escape(org)}/repositories?q={html.escape(rest)}\">"
                         f"The repositories on GitHub</a>, <code>{html.escape(prefix)}-</code>&hellip;</li>")
        when = (f"Opens {f'{opens:%Y-%m-%d %H:%M}' if opens else 'whenever'}"
                + (f", Submit closes {closes:%H:%M}" if closes else "") + ".")
        pushed = (f" Last push {html.escape(last.get('at', '?')[11:16])}, {html.escape(str(last.get('seat')))}, "
                  f"{html.escape(str(last.get('reason')))}." if last else "")
        stopped = last_stop()
        if stopped:
            pushed += (f" <b>Stopped at {html.escape(stopped.get('at', '?')[11:16])}</b>: "
                       f"{html.escape(stopped.get('summary', ''))}")
        log(f"{who} {ident} INSTRUCTOR-VIEW")
        return self.page(f"<p>{when} {len(opened)} of {len(students)} seats opened today.{pushed}</p>"
                         f"<ul>{''.join(items)}</ul>" + self.quiz_editor_box())

    def quiz_editor_box(self):
        """For the quiz editor: the quiz header and LockDown's domains, each to copy as it
        stands, from quiz-editor.json, which `deploy` writes from what `exam.py header`
        prints. Artem, 2026-10-21: "I'd like an easy to find spot that i quickly reach to
        copy stuff from". None of it shows without the file."""
        try:
            with open(os.path.join(DATA, "quiz-editor.json")) as f:
                material = json.load(f)
            items = material["items"]
        except (OSError, ValueError, KeyError, TypeError):
            return ""
        blocks = []
        for n, item in enumerate(items):
            text = str(item.get("text", ""))
            rows = min(16, text.count("\n") + 2)
            warn = f"<p><b>{html.escape(str(item['warning']))}</b></p>" if item.get("warning") else ""
            blocks.append(
                f"<h3>{html.escape(str(item.get('name', '')))}</h3>{warn}"
                f"<textarea id=\"qe{n}\" readonly rows=\"{rows}\" style=\"width:100%;font-family:monospace;"
                f"font-size:.8em\">{html.escape(text)}</textarea>"
                f"<p><button type=\"button\" onclick=\"copyText('qe{n}', this)\">Copy</button></p>")
        # a homework seat's material is a Content item rather than a quiz header, and says so itself
        heading = html.escape(str(material.get("heading") or "For the quiz editor"))
        intro = html.escape(str(material.get("intro") or
                                "The header goes in the quiz editor's HTML source of the Header, under Timing & "
                                "Display: never the Description, never through the API. The domains go on the "
                                "quiz's LockDown tab."))
        return (f"<h2>{heading}</h2><p>{intro}</p>" + "".join(blocks) +
                # the clipboard where the browser allows it; otherwise the text is left
                # selected in its box, for Ctrl+C
                "<script>function copyText(id, b) { var t = document.getElementById(id); t.select(); "
                "var done = function () { b.textContent = 'Copied'; }; "
                "var by_hand = function () { b.textContent = 'Selected: press Ctrl+C'; }; "
                "if (navigator.clipboard) { navigator.clipboard.writeText(t.value).then(done, by_hand); } "
                "else { by_hand(); } }</script>")

    def desk_log(self, query):
        """The instructor's: the desk's record, in a browser."""
        found = self.instructor(query, "Open the log", "LOG")
        if not found:
            return
        ident, name, seat, password, git, sent, who = found
        q = self.carry(query)
        names = {rid: (rname, rseat) for rid, (rname, rseat, _, _) in seats().items()}
        opens, closes = clock("open.txt"), clock("close.txt")
        bound = [f"<li><b>{names.get(i, ('?', '?'))[1]}</b> {html.escape(names.get(i, (i, ''))[0])}: "
                 f"at {html.escape(b['at'])} from <code>{html.escape(b['ip'])}</code></li>" for i, b in taken().items()]
        try:
            with open(os.path.join(DATA, "desk.log")) as f:
                lines = f.readlines()[-40:]
        except OSError:
            lines = []
        # the token and the secret blanked (the secret never reaches the log; this is the
        # backstop), and the browser's description, long and the same on every line, dropped
        tidy = [html.escape(re.sub(r"\bk=[A-Za-z0-9]+", "k=<secret>",
                                   re.sub(r"t=[A-Za-z0-9]+", "t=<token>", re.sub(r" agent=.*", "", line.rstrip()))))
                for line in reversed(lines)]
        pushes = []
        try:
            with open(SUBMISSIONS) as f:
                for line in f.readlines()[-20:]:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    what = (("unchanged" if r.get("unchanged") else f"commit {html.escape(str(r.get('commit', ''))[:10])}")
                            if r.get("ok") else f"FAILED: {html.escape(str(r.get('error', '')))}")
                    pushes.append(f"<li>{html.escape(r.get('at', '?')[11:19])} <b>{html.escape(str(r.get('seat')))}</b> "
                                  f"{html.escape(str(r.get('reason')))}: {what}</li>")
        except OSError:
            pass
        log(f"{who} {ident} LOG-VIEW")
        return self.page(
            self.links(q)
            + f"<p>Opens {f'{opens:%Y-%m-%d %H:%M}' if opens else 'whenever'}, Submit closes "
              f"{f'{closes:%Y-%m-%d %H:%M}' if closes else 'never'}. Now {datetime.datetime.now():%H:%M}.</p>"
            + f"<h2>Bound</h2><ul>{''.join(bound) or '<li>nobody yet</li>'}</ul>"
            + f"<h2>Pushes, newest last</h2><ul>{''.join(pushes) or '<li>none</li>'}</ul>"
            + f"<h2>The desk, newest first</h2><pre style=\"font-size:.8em;white-space:pre-wrap\">{chr(10).join(tidy)}</pre>")

    def every_seat(self, query, press):
        """The instructor's: every seat, and a button that sends each one opened today to GitHub."""
        found = self.instructor(query, "Open the seats", "ALL")
        if not found:
            return
        ident, name, seat, password, git, sent, who = found
        q = self.carry(query)
        bound = taken()
        order = one_row_per_seat(bound)
        form = f"<form method=\"post\">{self.hidden(query)}<button>Send every open seat to GitHub now</button></form>"
        if not press:
            lines = []
            for rid, rname, rseat, rgit, opened in order:
                when = ("yours" if rid in INSTRUCTOR else f"opened {bound[rid]['at']}") if opened else "not opened today"
                last = last_submit(rid, ("submit", "progress", "bell"))
                pushed = f", last sent {html.escape(last['at'][11:16])}" if last else ""
                repo = (f"<a href=\"https://github.com/{html.escape(rgit['repo'])}/commits\">{html.escape(rgit['repo'])}</a>"
                        if rgit["repo"] else "no repository")
                lines.append(f"<li><b>{rseat}</b> {html.escape(rname)}: {when}{pushed}; {repo}</li>")
            log(f"{who} {ident} ALL-VIEW")
            return self.page(self.links(q) + f"<p>Every seat opened today, and yours, goes to its repository as it is now. "
                             f"A student's own Submit is not touched, and the bell still pushes at the end.</p>"
                             f"{form}<ul>{''.join(lines)}</ul>")
        waiting = {}
        for rid, rname, rseat, rgit, opened in order:
            if opened and rgit["repo"] and rgit["key"]:
                waiting[enqueue(rid, rname, rseat, rgit, reason="progress")] = (rseat, rname, rgit["repo"])
        log(f"{who} {ident} ALL {len(waiting)} queued")
        results = {}
        deadline = time.time() + WAIT + 5 * len(waiting)
        while time.time() < deadline and len(results) < len(waiting):
            for done in waiting:
                if done not in results and os.path.exists(done):
                    try:
                        with open(done) as f:
                            results[done] = json.load(f)
                    except (OSError, ValueError):
                        pass
            time.sleep(0.25)
        lines = []
        for done, (rseat, rname, repo) in waiting.items():
            r = results.get(done)
            if r is None:
                what = "still queued: GitHub has not answered yet"
            elif not r.get("ok"):
                what = f"NOT sent: {html.escape(r.get('error', 'no reason given'))}"
            elif r.get("unchanged"):
                what = "unchanged since the last push"
            else:
                what = (f"sent, <a href=\"https://github.com/{html.escape(repo)}/commit/{html.escape(r['commit'])}\">"
                        f"commit {html.escape(r['commit'][:10])}</a>")
            lines.append(f"<li><b>{rseat}</b> {html.escape(rname)}: {what}</li>")
        none = "" if waiting else "<p>No seat has been opened today.</p>"
        return self.page(self.links(q) + f"<p>At {datetime.datetime.now():%H:%M}:</p>{none}<ul>{''.join(lines)}</ul>{form}")

    def stop(self, query, press):
        """The instructor's: the stop button, for when the room has to move on with seats
        still open. Artem, 2026-11-16: "can you design and implement a stop button on my
        end?" Pressed, Submit closes this minute, every seat is stopped on the
        host, and what each opened seat holds goes to its repository, as the bell would send
        it. The desk can close Submit itself, since close.txt is read on every request; the
        seats are containers on the host, which only the host can stop, so the desk writes
        stop.req and the host's watcher (`exam.py ... up` arms it, a path unit on that file)
        runs stop.sh, which stops them, rings the bell and writes stop.done. The page waits
        for that file and shows what it says."""
        found = self.instructor(query, "Open the stop page", "STOP")
        if not found:
            return
        ident, name, seat, password, git, sent, who = found
        q = self.carry(query)
        last = last_stop()
        was = (f"<p><b>Stopped at {html.escape(last.get('at', '?')[11:19])}</b> by "
               f"{html.escape(str(last.get('by', '?')))}: {html.escape(last.get('summary', ''))}</p>") if last else ""
        form = f"<form method=\"post\">{self.hidden(query)}<button>Stop the exam now</button></form>"
        if not press:
            closes = clock("close.txt")
            when = (f"Submit is set to close at {closes:%H:%M}." if closes and closes > datetime.datetime.now()
                    else f"Submit closed at {closes:%H:%M}." if closes else "Submit has no closing time.")
            log(f"{who} {ident} STOP-VIEW")
            return self.page(self.links(q) + f"<p>This ends the exam now: Submit closes this minute, every seat "
                             f"is stopped, and what each opened seat holds goes to its repository, as the bell "
                             f"would send it. A student still in a seat sees it disconnect and nothing else, so "
                             f"say it first: <i>what is in your seat is sent for you</i>. {when}</p>{was}{form}")
        now = datetime.datetime.now()
        closes = clock("close.txt")
        if not closes or closes > now:
            with open(os.path.join(DATA, "close.txt"), "w") as f:
                f.write(f"{now:%Y-%m-%d %H:%M}\n")
        req = {"at": f"{now:%Y-%m-%d %H:%M:%S}", "by": ident}
        tmp = os.path.join(DATA, "stop.req.tmp")
        with open(tmp, "w") as f:
            json.dump(req, f)
        os.rename(tmp, os.path.join(DATA, "stop.req"))
        log(f"{who} {ident} STOP requested")
        deadline = time.time() + WAIT + 30
        done = None
        while time.time() < deadline:
            done = last_stop()
            if done and done.get("at", "") >= req["at"]:
                break
            done = None
            time.sleep(0.5)
        if done:
            log(f"{who} {ident} STOPPED {done.get('summary', '')[:120]!r}")
            lines = "".join(f"<li>{html.escape(l.strip())}</li>" for l in done.get("lines", []) if l.strip())
            return self.page(self.links(q) + f"<p><b>Stopped at {html.escape(done.get('at', '?')[11:19])}</b>: "
                             f"{html.escape(done.get('summary', ''))}</p><ul>{lines}</ul>")
        log(f"{who} {ident} STOP-SLOW")
        return self.page(self.links(q) + f"<p>Submit is closed. The host has not stopped the seats yet: the "
                         f"watcher that does it is armed by <code>exam.py &lt;seats.yml&gt; up</code>, and "
                         f"<code>exam.py &lt;seats.yml&gt; stop</code> does the same from a terminal. Reload "
                         f"this page in a minute.</p>")

    def code(self, query):
        """The instructor's: what each seat holds that its handout did not, read where it is.
        Without ?seat=, every seat in a line; with it, that seat's changed files whole."""
        found = self.instructor(query, "Open the seats' code", "CODE")
        if not found:
            return
        ident, name, seat, password, git, sent, who = found
        q = self.carry(query)
        bound = taken()
        order = one_row_per_seat(bound)
        want = (query.get("seat") or [""])[0].strip().lower()
        auto = quiet(urllib.parse.urlparse(self.path).path, query)
        top = self.links(q)
        if not os.path.isdir(WORK):
            log(f"{who} {ident} CODE-NO-WORK")
            return self.wide(top + "<p>This desk cannot see the seats' files: it was started before it could. "
                                   "<code>exam.py &lt;seats.yml&gt; up --desk</code> starts it again with them, "
                                   "and touches no seat.</p>")
        now = f"Read at {datetime.datetime.now():%H:%M:%S}; this page updates itself every 30 seconds."
        place = [r[2] for r in order]
        if want and want not in place:
            log(f"{who} {ident} CODE-NO-SEAT {want[:12]!r}")
            return self.wide(top + f"<p>No seat {html.escape(want[:12])} in this exam.</p>")

        def opened(rid, is_open):
            return ("yours" if rid in INSTRUCTOR else f"opened {bound[rid]['at']}") if is_open else "not opened today"

        def counts(f):
            before, after = text_lines(f.get("before") or b""), text_lines(f.get("after"))
            if f["what"] == "changed" and before is not None and after is not None:
                ops = difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
                plus = sum(j2 - j1 for tag, i1, i2, j1, j2 in ops if tag in ("replace", "insert"))
                minus = sum(i2 - i1 for tag, i1, i2, j1, j2 in ops if tag in ("replace", "delete"))
                return f"+{plus} &minus;{minus}"
            if f["what"] == "big":
                return f"{f['size']} bytes, not read"
            return {"changed": "changed", "new": "new", "deleted": "deleted", "link": "a link",
                    "outside": "outside the seat, not read"}[f["what"]]

        if not want:
            lines = []
            for rid, rname, rseat, rgit, is_open in order:
                try:
                    files, _ = changes(rseat)
                    last = max((f["mtime"] for f in files if f["mtime"]), default=None)
                    what = (f"last save {saved(last)}; " + ", ".join(
                        f"<code>{shown(f['path'])}</code> {counts(f)}" for f in files)) if files else "as handed out"
                except (OSError, RuntimeError, subprocess.SubprocessError) as e:
                    what = f"could not be read: {html.escape(str(e))}"
                lines.append(f"<li><a href=\"code?seat={rseat}&amp;{html.escape(q)}\"><b>{rseat}</b></a> "
                             f"{html.escape(rname)}, {opened(rid, is_open)}: {what}</li>")
            if not auto:
                log(f"{who} {ident} CODE-VIEW")
            return self.wide(top + f"<p>{now} <a href=\"code?{html.escape(q)}\">Refresh</a>. What each seat holds that "
                                   f"its handout did not, read where it is; nothing is sent anywhere. Build output the "
                                   f"handout's <code>.gitignore</code> names is left out.</p><ul>{''.join(lines)}</ul>")

        rid, rname, rseat, rgit, is_open = order[place.index(want)]
        i = place.index(want)
        nav = [f"<a href=\"code?{html.escape(q)}\">Every seat's code</a>"]
        if i > 0:
            nav.append(f"<a href=\"code?seat={place[i - 1]}&amp;{html.escape(q)}\">&larr; {place[i - 1]}</a>")
        if i < len(place) - 1:
            nav.append(f"<a href=\"code?seat={place[i + 1]}&amp;{html.escape(q)}\">{place[i + 1]} &rarr;</a>")
        nav.append(f"<a href=\"code?seat={rseat}&amp;{html.escape(q)}\">Refresh</a>")
        head = f"<h2>{rseat} {html.escape(rname)}, {opened(rid, is_open)}</h2>"
        try:
            files, same = changes(rseat)
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            log(f"{who} {ident} CODE-VIEW {rseat} FAILED")
            return self.wide(top + f"<p>{' &middot; '.join(nav)}</p>{head}<p>Could not be read: {html.escape(str(e))}</p>")
        last = max((f["mtime"] for f in files if f["mtime"]), default=None)
        parts = [top, f"<p>{' &middot; '.join(nav)}</p>", head,
                 f"<p>{'Last save ' + saved(last) + '.' if last else 'As handed out.'} {now} Build output the "
                 f"handout's <code>.gitignore</code> names is left out.</p>"]
        for f in files:
            parts.append(f"<h3>{shown(f['path'])} <small>{counts(f)}</small></h3>")
            if f["what"] == "link":
                parts.append(f"<p>A link to <code>{shown(os.fsdecode(f['after']))}</code>, not followed.</p>")
                continue
            if f["what"] in ("big", "outside"):
                continue
            after = text_lines(f.get("after"))
            before = text_lines(f.get("before") or b"")
            if f["what"] == "deleted":
                parts.append("<p>In the handout, and not in the seat now.</p>")
                continue
            if after is None:
                parts.append(f"<p>Not text: {f['size']} bytes.</p>")
                continue
            tinted = set(range(len(after)))
            if f["what"] == "changed" and before is not None:
                tinted = {j for tag, i1, i2, j1, j2 in
                          difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
                          if tag in ("replace", "insert") for j in range(j1, j2)}
            cut = "" if len(f["after"]) <= SHOW else f"<p>The first {SHOW // 1024} KB of {f['size']} bytes.</p>"
            parts.append(self.listing([(n + 1, line, "a" if n in tinted else "") for n, line in enumerate(after)]) + cut)
            if f["what"] == "changed" and before is not None:
                diff = list(difflib.unified_diff(before, after, "the handout", "the seat", lineterm="", n=3))
                rows = [("", line, "h" if k < 2 or line.startswith("@@") else
                         "a" if line.startswith("+") else "d" if line.startswith("-") else "") for k, line in enumerate(diff)]
                parts.append(f"<details><summary>What changed from the handout</summary>{self.listing(rows)}</details>")
        if same:
            parts.append(f"<p>As handed out: {', '.join(f'<code>{shown(p)}</code>' for p in same)}.</p>")
        if not auto:
            log(f"{who} {ident} CODE-VIEW {rseat}")
        return self.wide("".join(parts))

    def listing(self, rows):
        """Lines in a monospace block: (number, text, class) each, the class tinting the line."""
        out = []
        for n, line, cls in rows:
            attr = f" class=\"{cls}\"" if cls else ""
            out.append(f"<div{attr}><span class=\"n\">{n}</span>{html.escape(line) or ' '}</div>")
        return f"<div class=\"code\">{''.join(out)}</div>"

    def wide(self, body):
        return self.reply(200, WIDE.format(body=body) + LIVE)

    def receipt(self, r, title):
        if not r:
            return ""
        what = "unchanged since the last time, " if r.get("unchanged") else ""
        return (f"<p><b>{title}</b> at {html.escape(r.get('at', '?'))}: {what}{r.get('files', '?')} files, "
                f"commit <code>{html.escape(str(r.get('commit', ''))[:10])}</code> in "
                f"<code>{html.escape(r.get('repo', ''))}</code>.</p>")

    def form(self, message, token, button):
        # The token rides along, so a corrected ID is still this exam's link.
        body = (f"<p>{message}</p><form method=\"get\"><input name=\"id\" autofocus placeholder=\"P00000000\"> "
                f"<input type=\"hidden\" name=\"t\" value=\"{html.escape(token)}\"> "
                f"<button>{button}</button></form>")
        return self.reply(200, PAGE.format(body=body))

    def page(self, body):
        return self.reply(200, PAGE.format(body=body))

    def probe(self, length):
        """The typing probe. A GET, the page's one question and its pings, is 204
        when the probe is on and the cookie names a seat; a POST is a report,
        appended to probe.jsonl with the time, the seat and the address. Anything
        else is the 404 every unknown page gets, which is all an old seat sees."""
        mark = ""
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "probe":
                mark = v
        seat = mark.partition(".")[0]
        known = {row[1]: row[2] for row in seats().values()} if PROBE and mark else {}
        if seat not in known or not hmac.compare_digest(mark, probe_mark(seat, known[seat])):
            return self.reply(404, "No such page.", "text/plain")
        if length is not None:
            if length <= 0 or length > PROBE_MOST:
                return self.reply(413, "Too large.", "text/plain")
            try:
                report = json.loads(self.rfile.read(length))
            except ValueError:
                return self.reply(400, "Not JSON.", "text/plain")
            if not isinstance(report, dict):
                return self.reply(400, "Not a report.", "text/plain")
            who = self.headers.get("CF-Connecting-IP") or self.client_address[0]
            line = json.dumps({"time": f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}", "seat": seat,
                               "addr": who, "report": report}, separators=(",", ":"))
            with open(os.path.join(DATA, "probe.jsonl"), "a") as f:
                f.write(line + "\n")
        self.send_response(204)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def reply(self, code, text, ctype="text/html; charset=utf-8"):
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        # No Referer from these pages: an instructor's page's address carries the secret,
        # and the next page's log line would record it.
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"desk: {len(seats())} seats, instructor {sorted(INSTRUCTOR)}, seats named {SEATS}sN,"
          f" {'a proxy key' if KEY else 'NO proxy key: everything refused'},"
          f" Submit for {sum(1 for _, _, _, g in seats().values() if g['repo'])} of the rows", flush=True)
    http.server.ThreadingHTTPServer(("0.0.0.0", 8091), Desk).serve_forever()
