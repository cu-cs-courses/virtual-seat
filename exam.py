#!/usr/bin/env python3
"""The exam seats, one tool: everything an exam needs, read from one file.

    ./exam.py [--host NAME] <seats.yml> <verb> [options]

<seats.yml> sits in the course's repo beside the exam's key, e.g.
exams/m1-key/seats.yml, and says everything about the exam: its hostname, its
seats, its starter, its image. The hosts file, $EXAM_HOSTS or hosts.yml
beside this file, says everything about the machines. Verbs, in the order an
exam uses them (GUIDE.md is the runbook, step by step):

    passwords [--new]     one per seat, into the local state; never overwritten without --new
    seats [export.csv]    desk/seats.csv from a Brightspace Attempt Details export;
                          without one, the instructor's seat alone (a trial)
    repos [--go]          with `git:`, each student's GitHub handle, deploy key and
                          repository; prints what it would do, --go does it
    token [--show]        a new token for this exam's link; --show prints the current one
    name-seats DIR [--go] a local copy of the snapshots' seat folders, sN, named
                          "Name (sN)" from desk/seats.csv; shows, --go renames
    links [--go]          the instructor's page, linked from a module hidden from students in
                          the course's Content on Brightspace; --go makes it, or makes it anew
    header [--for WORD]   the quiz header carrying the link, and the LockDown list;
                          --for prints the link for one of the instructor's words, and
                          the instructor's pages, with the secret once `deploy` made it;
                          --content, for homework, a Content item's page: the seat and
                          the student's files to take home
    dns [--delete] [--name HOSTNAME]
                          the hostname's CNAME to the host's tunnel, through the API
    deploy                the desk, the image, the starter, the README and the state to the host
    build                 the seat image and the desk image, on the host
    up                    the network, the seats, the desk, and this exam's routes on the
                          shared proxy; refuses to start without a token
    up --desk             the desk alone, with the key the proxy sends it: no seat touched
    up --submitter        the submitter alone, likewise
    down                  removes this exam's containers and routes; keeps its files
    snapshot [--every N]  every seat's files to snapshots/<time>/; --every loops
    collect [--seat sN]   with `git:`, at the bell: a snapshot, pushed for everyone who
                          opened their seat, a Submit or not, where it differs from the repository
    bell [--at T] [--off] the automatic bell, `bell_grace` minutes after `closes`: armed by
                          deploy and up, which replace it, never two; --at for another time
    stop                  the stop button, from here: Submit closes this minute, every seat is
                          stopped, the bell rings; the desk's instructor page has the same button
    status                the go/no-go screen
    check [--out DIR]     a headless browser through the public hostname, as the instructor

    exam.py [--host NAME] ls
                          every exam on the host, no seats.yml needed: which are up, which
                          hostname each serves, its seats, its window and its bell

With a `git:` block, every seat's handout is its first commit and the desk
has Submit, which pushes the seat to <handout>-<handle> in the handout's org
with a deploy key that opens that one repository (README section 2).

The state -- passwords.txt, desk/seats.csv, desk/token.txt, keys/ -- is made here,
in state/<course>-<exam>/ ($EXAM_STATE in place of state/ beside this file;
never committed), and `deploy` carries it to the host's ~/exam/<course>-<exam>/,
where the seats' files, the snapshots, the bindings and the desk's log live and
are never deployed over. Made here, the
same token can be served from the fallback machine when the host is gone.

Written 2026-10-08 to replace up.sh, down.sh, snapshot.sh, passwords.sh,
seats.sh, token.sh, deploy.sh, status.sh and exam-dns.py, which each kept
their own parameters. Python and PyYAML; docker and ssh by
subprocess.
"""
import argparse
import base64
import csv
import datetime
import hashlib
import io
import json
import os
import textwrap
import pathlib
import re
import secrets
import shlex
import shutil
import string
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
import zoneinfo

import yaml

HERE = pathlib.Path(__file__).resolve().parent
STATE = pathlib.Path(os.environ.get("EXAM_STATE") or HERE / "state")
PROXY = "seats-proxy"   # one per machine; no `exam-` in it, so the old down.sh could not take it
LETTERS = string.ascii_lowercase + string.digits

# Every container: no capabilities, none to be gained, a cap on processes.
# The instructor's seat measured 102 processes after a Run (2026-10-08).
HARDEN = "--cap-drop ALL --security-opt no-new-privileges --pids-limit 256"


def fail(message):
    sys.exit(f"exam.py: {message}")


def random_word(n):
    return "".join(secrets.choice(LETTERS) for _ in range(n))


def read_hosts():
    """The machines: the hosts file at $EXAM_HOSTS, else hosts.yml beside this file."""
    path = pathlib.Path(os.environ.get("EXAM_HOSTS") or HERE / "hosts.yml")
    if not path.is_file():
        fail(f"no hosts file at {path}: copy hosts.example.yml there, or set EXAM_HOSTS")
    return yaml.safe_load(path.read_text())


class Exam:
    """One seats.yml, the host it runs on, and where its state lives."""

    REQUIRED = ("course", "exam", "title", "hostname", "seats", "instructor", "image")

    def __init__(self, path, host=None):
        self.file = pathlib.Path(path).resolve()
        if not self.file.is_file():
            fail(f"no such file: {path}")
        self.cfg = yaml.safe_load(self.file.read_text()) or {}
        missing = [k for k in self.REQUIRED if k not in self.cfg]
        if missing:
            fail(f"{self.file.name} has no {', '.join(missing)}")
        c = self.cfg
        # The state directory's name and every container's prefix: cs-101-m1.
        self.name = f"{c['course']}-{c['exam']}"
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", self.name):
            fail(f"course and exam make {self.name!r}; lowercase letters, digits and dashes only")
        self.seats = int(c["seats"])
        self.words = [str(w).upper() for w in c["instructor"]]
        self.ids = [str(i).upper() for i in c.get("instructor_ids") or []]
        self.image = str(c["image"])
        if not (HERE / "images" / self.image / "Dockerfile").is_file():
            fail(f"image {self.image!r}: no images/{self.image}/Dockerfile")
        # What kind of seat the image is: images/<image>/seat.json says, and a
        # VS Code image, which has none, is the default. `up` starts a seat by
        # its kind and routes it by its kind, the desk logs a student in by it,
        # and `check` reads it by it (README section 5).
        self.seat = {"kind": "code-server", "port": 8080, "project": "/home/coder/project"}
        seat_json = HERE / "images" / self.image / "seat.json"
        if seat_json.is_file():
            self.seat.update(json.loads(seat_json.read_text()))
        if self.seat["kind"] not in ("code-server", "terminal"):
            fail(f"images/{self.image}/seat.json: kind is code-server or terminal, not {self.seat['kind']!r}")
        # A seat with the host's GPU: its image's seat.json says "gpu": true, and `up`
        # gives every seat the device through CDI (README section 5).
        self.gpu = self.seat.get("gpu") is True
        # Whether a seat binds to the first computer that opens it: yes for an exam;
        # `bind: false` for homework, opened in the lab by day and at home by night,
        # where the token and the student's ID are the whole gate (README section 2).
        self.bind = c.get("bind", True)
        if not isinstance(self.bind, bool):
            fail(f"bind: {self.bind!r} is true or false")
        self.hostname = str(c["hostname"])
        # The typing probe in each seat's page (README section 6): off unless asked.
        self.probe = c.get("probe", False)
        if not isinstance(self.probe, bool):
            fail(f"probe: {self.probe!r} is true or false")
        # "download my files" in an exam's quiz header (2026-12-06): the desk's /files
        # zip, which every seat already answers, for a student to attach to the quiz's
        # last question, a Written Response that takes attachments. Off unless asked.
        self.download = c.get("download", False)
        if not isinstance(self.download, bool):
            fail(f"download: {self.download!r} is true or false")
        # The closing (2026-12-09): so long after `closes`, a timer on the host takes a
        # last snapshot and takes the exam down, which keeps every seat's files, so no
        # seat runs for days after its exam. Minutes, 180 by default; `off` for none.
        self.down_after = c.get("down_after", 180)
        if self.down_after is not False and (not isinstance(self.down_after, int) or isinstance(self.down_after, bool)
                                             or self.down_after < 0):
            fail(f"down_after: {self.down_after!r} is a number of minutes after closes, or off")
        res = c.get("resources") or {}
        # A Java seat's default is 4000m since 2026-10-27: an hour's exam took most
        # Java seats to a 2000m cap (README section 6),
        self.memory = str(res.get("memory", "4000m" if self.image == "java" else "2000m"))
        # and 4 CPUs, a ceiling and not a reservation: Java's tooling wanted more
        # than one core for 20-40 s as every seat started at once, the host at 48%.
        self.cpus = str(res.get("cpus", 4 if self.image == "java" else 2))
        # The hand-in, when there is one: Submit pushes a seat to
        # <org>/<handout>-<handle>, a repository Classroom 50 made when the
        # student accepted the assignment, or one `repos` made from the handout.
        g = c.get("git")
        self.git, self.repos = None, ""
        if g:
            handout = str(g.get("handout", ""))
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", handout):
                fail(f"git: handout {handout!r} is not owner/repo")
            mode = str(g.get("repos", "classroom50"))
            if mode not in ("classroom50", "create"):
                fail(f"git: repos is classroom50 or create, not {mode!r}")
            # When a student with a GitHub handle is invited to read the
            # repository `repos` made: at once, or only once the exam has
            # closed, since before then the repository holds the exam's text.
            invite = str(g.get("invite", "at-creation"))
            if invite not in ("at-creation", "after-closes"):
                fail(f"git: invite is at-creation or after-closes, not {invite!r}")
            if invite == "after-closes" and not c.get("closes"):
                fail("git: invite: after-closes needs a closes: time")
            self.git = {"handout": handout, "org": handout.split("/")[0], "mode": mode,
                        "instructor": str(g["instructor"]) if g.get("instructor") else None,
                        "roster": g.get("roster"), "invite": invite}
            self.repos = handout + "-"
        if "starter" not in c and not self.git:
            fail(f"{self.file.name} has neither a starter nor a git: handout")
        # The hosts a seat may reach, through the exam's egress proxy: Maven
        # Central for a project with a pom.xml, say. None without the key.
        self.egress = [str(h).strip().lower() for h in c.get("egress") or []]
        for h in self.egress:
            if not re.fullmatch(r"\.?[a-z0-9-]+(\.[a-z0-9-]+)+", h):
                fail(f"egress: {h!r} is not a host name (a leading dot also passes its subdomains)")
        # Each student's own repositories, read-only in their seat beside the
        # project (README section 2, "A student's own work"): `own: {org: ..., prefix:
        # ...}`, `folder:` the name the seat shows, `also:` a second GitHub account's
        # handle by the first's.
        o = c.get("own")
        self.own = None
        if o:
            org, prefix = str(o.get("org", "")), str(o.get("prefix", ""))
            folder = str(o.get("folder", "my-work"))
            if not re.fullmatch(r"[\w.-]+", org) or not re.fullmatch(r"[\w.-]+", prefix):
                fail(f"own: org {org!r} and prefix {prefix!r} are an organization and how its repositories begin")
            if not re.fullmatch(r"[\w-]+", folder):
                fail(f"own: folder {folder!r} is one plain folder name")
            also = {str(k).lower(): [str(h) for h in v] for k, v in (o.get("also") or {}).items()}
            self.own = {"org": org, "prefix": prefix, "folder": folder, "also": also}
        hosts = read_hosts()
        self.zone = hosts["zone"]
        self.dns_token_file = pathlib.Path(os.path.expanduser(hosts["dns_token"]))
        self.host_name = host or hosts["default"]
        if self.host_name not in hosts["hosts"]:
            fail(f"no host {self.host_name!r} in hosts.yml")
        self.host = hosts["hosts"][self.host_name]
        self.tunnels = {h["tunnel"]: n for n, h in hosts["hosts"].items()}
        self.local = STATE / self.name
        self.remote = f"{self.host['root']}/{self.name}"   # under the host's home directory
        # The campus route (README section 2): on a host on the campus network the
        # students' links go straight to it, under a hostname of its own with an A
        # record to the host's address, and not through Cloudflare. The tunnel's
        # hostname stays, for the instructor's pages, homework from home, and with
        # `off_campus: true` a second link in the quiz for whoever is not on campus.
        # A browser in the room and the host are on one network, so Cloudflare
        # need not be between them.
        self.campus = self.host.get("campus") or {}
        want = c.get("campus", True)
        if not isinstance(want, (bool, str)):
            fail(f"campus: {want!r} is true, false or a hostname")
        first, _, rest = self.hostname.partition(".")
        self.campus_host = (None if not self.campus or want is False else
                            want if isinstance(want, str) else f"{first}-campus.{rest}")
        if self.campus_host and not self.campus_host.endswith("." + self.zone):
            fail(f"campus: {self.campus_host} is not under {self.zone}")
        self.off_campus = c.get("off_campus", False)
        if not isinstance(self.off_campus, bool):
            fail(f"off_campus: {self.off_campus!r} is true or false")
        # Where the students' links point: the campus hostname when there is one.
        self.student_host = self.campus_host or self.hostname

    # -- the host ------------------------------------------------------------

    def ssh_argv(self):
        if not self.host.get("ssh"):
            return []
        return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", self.host["ssh"]]

    def run(self, script, *args, capture=False, check=True):
        """A bash script on the host, through `bash -s` because the login shell
        there is fish. Its arguments go through fish too, so none may hold a
        backslash, which fish reads inside single quotes."""
        for a in args:
            if "\\" in str(a):
                fail(f"a backslash in {a!r} would not survive the host's shell")
        argv = self.ssh_argv() + ["bash", "-s", "--"] + [shlex.quote(str(a)) if self.ssh_argv() else str(a) for a in args]
        sys.stdout.flush()   # what was printed here comes before what the host prints
        r = subprocess.run(argv, input=script, text=True, capture_output=capture)
        if check and r.returncode != 0:
            if capture:
                sys.stderr.write(r.stderr)
            fail(f"the host's side failed (exit {r.returncode})")
        return r.stdout if capture else r.returncode

    def pipe(self, command, data):
        """Bytes on the host's stdin for one simple command, the tar stream."""
        if "\\" in command:
            fail("a backslash would not survive the host's shell")
        argv = self.ssh_argv() + ["bash", "-c", shlex.quote(command) if self.ssh_argv() else command]
        r = subprocess.run(argv, input=data)
        if r.returncode != 0:
            fail(f"the host's side failed (exit {r.returncode})")

    # -- the state -----------------------------------------------------------

    def state(self, rel):
        return self.local / rel

    def token(self, required=True):
        """The token this exam's link carries: the literal in seats.yml, or the
        one `token` made."""
        t = str(self.cfg.get("token", "auto"))
        if t != "auto":
            return t
        p = self.state("desk/token.txt")
        if p.is_file() and p.read_text().strip():
            return p.read_text().strip()
        if required:
            fail(f"no token yet: ./exam.py {self.file} token")
        return None

    def instructor_secret(self, create=False):
        """The secret the instructor's pages want besides the token, which every student
        holds: (secret, made just now). Made once per exam, by `deploy`, and kept, so
        the Brightspace link that carries it stays good; None before that."""
        p = self.state("desk/instructor.txt")
        if p.is_file() and p.read_text().strip():
            return p.read_text().strip(), False
        if not create:
            return None, False
        write_private(p, random_word(20) + "\n")
        return p.read_text().strip(), True

    def instructor_url(self, page, word=None):
        """An instructor's page, with the word, the token and the secret when there is one."""
        secret, _ = self.instructor_secret()
        return (f"https://{self.hostname}/desk/{page}?id={word or self.words[0]}&t={self.token()}"
                + (f"&k={secret}" if secret else ""))

    def opens(self):
        o = self.cfg.get("opens")
        if not o:
            return None
        try:
            datetime.datetime.strptime(str(o), "%Y-%m-%d %H:%M")
        except ValueError:
            fail(f"opens: {o!r} is not YYYY-MM-DD HH:MM, New York time")
        return str(o)

    def closes(self):
        o = self.cfg.get("closes")
        if not o:
            return None
        try:
            datetime.datetime.strptime(str(o), "%Y-%m-%d %H:%M")
        except ValueError:
            fail(f"closes: {o!r} is not YYYY-MM-DD HH:MM, New York time")
        return str(o)

    def bell_time(self):
        """When the automatic bell rings, New York time: `bell_grace` minutes (10 unless
        seats.yml says, `off` for none) after `closes`. None without git, `closes` or a grace."""
        grace = self.cfg.get("bell_grace", 10)
        if not self.git or not self.closes() or grace is False or grace is None:
            return None
        if not isinstance(grace, int) or isinstance(grace, bool) or grace < 0:
            fail(f"bell_grace: {grace!r} is not a number of minutes, or off")
        return datetime.datetime.strptime(self.closes(), "%Y-%m-%d %H:%M") + datetime.timedelta(minutes=grace)

    def down_time(self):
        """When the closing takes the exam down, New York time: `down_after` minutes
        after `closes`. None without `closes`, or with `down_after: off`."""
        if self.down_after is False or not self.closes():
            return None
        return (datetime.datetime.strptime(self.closes(), "%Y-%m-%d %H:%M")
                + datetime.timedelta(minutes=self.down_after))

    def url(self, word=None, token=None, host=None):
        """A seat's link. An instructor's word carries the instructor's secret once
        `deploy` has made it: the desk opens nothing for a word without it."""
        word = word or self.words[0]
        secret = self.instructor_secret()[0] if word in self.words else None
        return (f"https://{host or self.hostname}/desk/?id={word}&t={token or self.token()}"
                + (f"&k={secret}" if secret else ""))

    def relative(self, value):
        return (self.file.parent / str(value)).resolve()


def write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o600)


# -- passwords, seats, token, header: local ---------------------------------

def cmd_passwords(ex, args):
    p = ex.state("passwords.txt")
    if p.exists() and not args.new:
        fail(f"{p} exists; --new makes new ones, and then seats.csv must be made again")
    write_private(p, "".join(f"s{i} {random_word(8)}\n" for i in range(1, ex.seats + 1)))
    print(f"{p}: {ex.seats} seats")
    if args.new and ex.state("desk/seats.csv").exists():
        print(f"seats.csv still holds the old passwords: ./exam.py {ex.file} seats <export.csv>")


def cmd_seats(ex, args):
    p = ex.state("passwords.txt")
    if not p.is_file():
        fail(f"no passwords yet: ./exam.py {ex.file} passwords")
    passwords = dict(line.split() for line in p.read_text().splitlines() if line.strip())
    students = {}
    if args.export:
        with open(args.export, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                students[r["Org Defined ID"].strip().upper()] = (r["LastName"].strip(), r["FirstName"].strip(),
                                                                 (r.get("Username") or "").strip().lower())
    # Seats by last name; the seat after the last student is the instructor's,
    # under each of the instructor's words and IDs.
    ordered = sorted(students.items(), key=lambda kv: (kv[1][0].lower(), kv[1][1].lower()))
    mine = len(ordered) + 1
    if mine > ex.seats:
        fail(f"{len(ordered)} students and the instructor need {mine} seats; seats.yml says {ex.seats}")
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["id", "name", "seat", "password", "username"])
    for n, (ident, (last, first, username)) in enumerate(ordered, 1):
        w.writerow([ident, f"{first} {last}", f"s{n}", passwords[f"s{n}"], username])
    for ident in ex.words + ex.ids:
        w.writerow([ident, ex.words[0].capitalize(), f"s{mine}", passwords[f"s{mine}"], ""])
    write_private(ex.state("desk/seats.csv"), out.getvalue())
    who = f"{len(ordered)} students in s1..s{len(ordered)}, " if ordered else "no students (a trial), "
    print(f"{ex.state('desk/seats.csv')}: {who}the instructor in s{mine} as {', '.join(ex.words + ex.ids)}")
    if ex.git:
        print(f"then the repositories: ./exam.py {ex.file} repos")


def cmd_token(ex, args):
    if str(ex.cfg.get("token", "auto")) != "auto":
        print(f"the token is set in {ex.file.name}: {ex.token()}")
        return
    p = ex.state("desk/token.txt")
    if not args.show:
        write_private(p, random_word(20) + "\n")
        # The instructor's secret goes with the token it rode beside: the next
        # `deploy` makes a new one, and says so. The instructor's link on
        # Brightspace carried the old token and is made again either way.
        old = ex.state("desk/instructor.txt")
        if old.exists():
            old.unlink()
            print("the instructor's secret is made anew at the next deploy; then links --go")
    print(f"{p}: {ex.token()}")
    print(f"the header that carries it: ./exam.py {ex.file} header; then deploy")


# The Brightspace tool (brightspace-cli's brightspace.py): $EXAM_BRIGHTSPACE, else the first
# of these beside this directory that exists, else brightspace.py on the PATH.
BRIGHTSPACE = os.environ.get("EXAM_BRIGHTSPACE") or next(
    (str(p) for p in (HERE.parent / "scripts" / "brightspace.py", HERE.parent / "brightspace-cli" / "brightspace.py")
     if p.exists()), "brightspace.py")


def cmd_links(ex, args):
    """The instructor's page on Brightspace: one link, in a module of the course's
    Content hidden from students, to the desk's /instructor, which leads to every
    seat and the button that sends them all, the desk's log, the instructor's
    own seat and the repositories. Artem, 2026-10-20: "this should be a part of
    the solution ... We will need it for other courses as well", and "one item
    in the content that would lead to a page that dispatches further". One
    module for the course, "Exam seats", holding one link per exam whose state
    is here: each exam's `links --go` writes its link to its state and makes
    the module anew from every exam's, so the links carry the current tokens
    and no exam's run drops another's. `down` removes an exam's
    link from the state, and the next `links --go` drops it from the module."""
    # `brightspace:` in seats.yml names the course for brightspace.py; cmsc-120 is 120 otherwise
    label = str(ex.cfg.get("brightspace") or re.sub(r"^[a-z]+-", "", str(ex.cfg["course"])))
    # With the instructor's secret once `deploy` has made it: the module is hidden from
    # students, and the secret is what keeps the pages from their token.
    url = ex.instructor_url("instructor")
    if not ex.instructor_secret()[0]:
        print("no instructor's secret yet: `deploy` makes it, and this link should then be made again")
    # This exam's link into its state, then the module from every exam's of this course.
    mine = ex.state("desk/link.json")
    mine.write_text(json.dumps({"label": label, "title": f"{ex.cfg['title']}: the instructor's page", "url": url}) + "\n")
    argv = [BRIGHTSPACE, "new-links", label, "--module", "Exam seats", "--replace"]
    for f in sorted(ex.local.parent.glob(f"{ex.cfg['course']}-*/desk/link.json")):
        d = json.loads(f.read_text())
        if d.get("label") == label:
            argv += ["--link", d["title"], d["url"]]
    if args.go:
        argv.append("--go")
    r = subprocess.run(argv)
    if r.returncode:
        fail(f"brightspace.py new-links {label} did not finish; nothing here changed")


def cmd_header(ex, args):
    token = ex.token()
    # The fallback: the same header with the tunnel's links, for the quiz editor mid-exam
    # when the campus route fails. LockDown's list has both hostnames already.
    if args.tunnel:
        if not ex.campus_host:
            print(f"(no campus route for {ex.file.name}: the header's links are the tunnel's already)")
        ex.student_host, ex.campus_host = ex.hostname, None
    if args.for_:
        word = args.for_.upper()
        if word not in ex.words + ex.ids:
            fail(f"{word} is not one of the instructor's words or IDs in {ex.file.name}")
        # the seat, with the instructor's secret when the link is a word's and `deploy`
        # has made one; then the seat's files as a zip, what a student's "download my
        # files" gives them
        secret = ex.instructor_secret()[0] if word in ex.words else None
        if ex.campus_host:
            print(ex.url(word, token, ex.campus_host), "  (on campus)")
        print(ex.url(word, token), "  (through Cloudflare, from anywhere)" if ex.campus_host else "")
        print(f"https://{ex.hostname}/desk/files?id={word}&t={token}" + (f"&k={secret}" if secret else ""))
        if word in ex.words:
            # the instructor's pages, with the secret once `deploy` has made it: the page
            # that leads to the others, the seats' code, the desk's log, and with git the
            # page of every seat with the button that sends them all
            for page in ("instructor", "code", "log") + (("all",) if ex.git else ()):
                print(ex.instructor_url(page, word))
        return
    lockdown = ex.cfg.get("lockdown") or []
    if args.content:
        # A homework seat's page: not in a quiz, so neither the lock nor Submit belongs on it.
        if lockdown or ex.git:
            fail(f"--content is for a seat with neither lockdown: nor git: (homework); {ex.file.name} has "
                 f"{'lockdown:' if lockdown else 'git:'}, so its link belongs in a quiz header: header")
        print("The page, for a Content item's HTML source on Brightspace: written in the editor by")
        print("hand, never through the API, which puts your own ID in for every student:")
        print()
        print(content_html(ex, token))
        return
    locked = bool(lockdown) and not args.no_lockdown
    print("The header, for the quiz editor's HTML source (Timing & Display, never the")
    print("Description, never through the API, which puts your own ID in for every student):")
    print()
    print(header_html(ex, token, locked))
    footer = footer_html(ex)
    if footer:
        print()
        print("The footer, the open book, for the same tab's footer (its HTML source too):")
        print()
        print(footer)
    if not lockdown and not ex.git:
        print("\n(a Content item instead of a quiz, for homework: header --content)")
    if locked:
        domains, warning = lockdown_domains(ex)
        print()
        print("LockDown Browser's allowed domains, for the quiz's LockDown tab:")
        print()
        print(domains)
        if warning:
            print(f"\n({warning})")


def header_html(ex, token, locked):
    """The quiz header's HTML, for a quiz in LockDown or one without: what `header` prints
    and what the instructor's page offers to copy (quiz_editor), from this one place.
    The layout is Artem's, 2026-10-21: each link alone on its line, centred and large,
    so a student finds it at a glance, and the quiz's own Submit button said for what
    it is."""
    big = '<p style="text-align: center;"><a rel="noopener" href="{href}" target="_blank">' \
          '<span style="font-size: 32px;">&gt;&gt;&gt; {text} &lt;&lt;&lt;</span></a></p>'
    host = ex.student_host
    lines = [f"<h4>{ex.cfg['title']}</h4>",
             "<p>Your work is on the other side of this link:</p>",
             big.format(href=f"https://{host}/desk/?id={{OrgDefinedId}}&amp;t={token}", text="open my seat")]
    if ex.download:
        # One way to hand in: the zip, attached to the quiz's last question. With git
        # a copy goes to GitHub at the bell, so the bell has to be set.
        if ex.git and not ex.bell_time():
            fail("download: true takes the header's Submit link away, so with git: the bell is the only way "
                 "to GitHub, and bell_grace: off turns it off; give it a number of minutes, or leave it out for 10")
        lines.append("<p>When you have finished, download your files and attach the zip to the last question.</p>")
        lines.append(big.format(href=f"https://{host}/desk/files?id={{OrgDefinedId}}&amp;t={token}",
                                text="download my files"))
        if ex.git:
            lines.append("<p>A copy of your files also goes to GitHub when the exam ends.</p>")
    elif ex.git:
        org = ex.git["org"]
        # the org's repository list shows each member their own repositories
        lines.append(f'<p>Your files go to a repository on GitHub: <a rel="noopener" '
                     f'href="https://github.com/orgs/{org}/repositories?type=source" target="_blank">'
                     f'github.com/orgs/{org}</a> when you click the following link:</p>')
        lines.append(big.format(href=f"https://{host}/desk/submit?id={{OrgDefinedId}}&amp;t={token}",
                                text="submit my files"))
        bell = ex.bell_time()
        auto = (f" It also autosubmits {ex.cfg.get('bell_grace', 10)} minutes after the end." if bell else "")
        lines.append(f"<p>Submit as often as you like.{auto}</p>")
    if ex.campus_host and ex.off_campus:
        # The same seat through Cloudflare, for a student who is not on the campus network,
        # whom the campus link turns away.
        off = f"https://{ex.hostname}/desk/{{page}}?id={{{{OrgDefinedId}}}}&amp;t={token}"
        more = ([("files", "download my files from off campus")] if ex.download else
                [("submit", "submit my files from off campus")] if ex.git else [])
        lines.append('<p>Not on campus? These links are for you instead: '
                     f'<a rel="noopener" href="{off.format(page="")}" target="_blank">open my seat from off campus</a>'
                     + "".join(f'{" and" if k == len(more) - 1 else ","} <a rel="noopener" href="{off.format(page=page)}" '
                               f'target="_blank">{text}</a>' for k, (page, text) in enumerate(more)) + ".</p>")
    if ex.download:
        # Here the quiz's Submit is what hands the zip in, so it is not called idle.
        lines.append("<p>The big blue [Submit Quiz] button below hands in the zip you attached" +
                     (", and lets you out of LockDown.</p>" if locked else ".</p>"))
    else:
        lines.append("<p>The big blue [Submit Quiz] button below doesn't do anything " +
                     ("except letting you out of LockDown.</p>" if locked else
                      "useful except for keeping Brightspace happy.</p>"))
    return "\n".join(lines)


def footer_html(ex):
    """The quiz footer's HTML: the open book, `references:` as links, or None without them.
    LockDown Browser has no address bar, so a site on its allowed list is reachable only if
    the quiz links it. They go in the footer, apart from the header's seat link."""
    refs = ex.cfg.get("references") or []
    if not refs:
        return None
    return "\n".join(["<p>Open book: these open from here.</p>",
                      "<ul>" + "".join(f'<li><a rel="noopener" href="{r["url"]}" target="_blank">{r["title"]}</a></li>'
                                       for r in refs) + "</ul>"])


def content_html(ex, token):
    """A homework seat's page in the course's Content, for a seat with no lock and no Submit:
    the seat, and the student's own files to take home and hand in on Brightspace as for any
    assignment. Both links carry {OrgDefinedId}, which Brightspace fills in for each student
    only when the page was written in the editor by hand; through the API it stores the caller's own."""
    big = '<p style="text-align: center;"><a rel="noopener" href="{href}" target="_blank">' \
          '<span style="font-size: 32px;">&gt;&gt;&gt; {text} &lt;&lt;&lt;</span></a></p>'
    link = f"https://{ex.hostname}/desk/{{page}}?id={{{{OrgDefinedId}}}}&amp;t={token}"
    return "\n".join([
        f"<h4>{ex.cfg['title']}</h4>",
        "<p>Your seat: a terminal with the course's tools and a GPU, from any browser, in the lab or at home.</p>",
        big.format(href=link.format(page=""), text="open my seat"),
        "<p>Your seat's files as a zip, to hand in on Brightspace as for any assignment:</p>",
        big.format(href=link.format(page="files"), text="download my files"),
        "<p>These links are yours alone: whoever has them can open your seat.</p>"])


def lockdown_domains(ex):
    """LockDown Browser's allowed domains for the quiz's LockDown tab, comma-separated, and a
    warning when they leave out the exam's own hostname; (None, None) without `lockdown:`."""
    lockdown = list(ex.cfg.get("lockdown") or [])
    if not lockdown:
        return None, None
    # The campus hostname beside the tunnel's, which stays listed: then the tunnel's
    # link can be put in the header mid-exam if the campus route fails.
    if ex.campus_host and ex.campus_host not in lockdown:
        lockdown.insert(lockdown.index(ex.hostname) + 1 if ex.hostname in lockdown else 0, ex.campus_host)
    warnings = []
    if ex.hostname not in lockdown:
        warnings.append(f"lockdown does not list {ex.hostname}, the one domain the exam cannot do without")
    # A reference LockDown will not open, and an allowed domain nothing links to,
    # since a student in LockDown reaches only what the header links. Brightspace
    # and a CDN are what pages load, not what students read, so they need no link.
    linked = {urllib.parse.urlsplit(r["url"]).hostname for r in ex.cfg.get("references") or []}
    for host in sorted(linked - set(lockdown)):
        warnings.append(f"references link {host}, which lockdown does not list, so LockDown will not open it")
    read = [d for d in lockdown if d not in (ex.hostname, ex.campus_host) and "brightspace" not in d
            and not d.startswith("cdn.")]
    unlinked = [d for d in read if d not in linked]
    if unlinked:
        warnings.append(f"lockdown allows {', '.join(unlinked)}, but no reference links there, "
                        f"so no student can reach it: add it to references")
    return ", ".join(lockdown), "; ".join(warnings) or None


def quiz_editor(ex, token):
    """What the quiz editor needs, for the instructor's page to offer to copy (2026-10-21):
    the header for a quiz in LockDown and for one without when `lockdown:` lists domains,
    the plain header alone when it does not, and the domains. `deploy` writes it into the
    desk's state as quiz-editor.json; it carries the token, which the desk holds already."""
    if not ex.bind and not ex.cfg.get("lockdown") and not ex.git:
        # homework: no quiz at all, so a Content item, with the same warning as the header's
        return {"title": ex.cfg["title"], "heading": "For the students' Content item",
                "intro": "This goes in a Content item's HTML source on Brightspace, written in the editor by "
                         "hand: never through the API, which puts your own ID in for every student. The same "
                         "text as exam.py header --content.",
                "items": [{"name": "The students' page", "text": content_html(ex, token)}]}
    domains, warning = lockdown_domains(ex)
    items = []
    if domains:
        items.append({"name": "Header, quiz in LockDown", "text": header_html(ex, token, True)})
    items.append({"name": "Header, quiz without LockDown", "text": header_html(ex, token, False)})
    if footer_html(ex):
        items.append({"name": "Footer, the open book", "text": footer_html(ex)})
    if domains:
        items.append({"name": "LockDown's allowed domains", "text": domains, "warning": warning})
    return {"title": ex.cfg["title"], "items": items}


# -- dns ---------------------------------------------------------------------

def cloudflare(ex, method, path, data=None):
    token = ex.dns_token_file.read_text().strip()
    req = urllib.request.Request("https://api.cloudflare.com/client/v4" + path, method=method,
                                 data=json.dumps(data).encode() if data else None,
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        fail(f"Cloudflare refused {method} {path}: {e.code} {e.read().decode()[:300]}")
    if not r["success"]:
        fail(f"Cloudflare refused: {r['errors']}")
    return r["result"]


def dns_record(ex, name=None):
    zid = cloudflare(ex, "GET", f"/zones?name={ex.zone}")[0]["id"]
    return zid, cloudflare(ex, "GET", f"/zones/{zid}/dns_records?name={name or ex.hostname}")


def ingress(ex):
    """The host's tunnel rules as (hostname, service) pairs, or None when they cannot be read."""
    path = ex.host.get("ingress")
    if not path:
        return None
    out = ex.run(f"sudo -n cat {shlex.quote(path)}", capture=True, check=False)
    try:
        rules = (yaml.safe_load(out) or {}).get("ingress") or []
    except yaml.YAMLError:
        return None
    return [(r.get("hostname"), r.get("service")) for r in rules if isinstance(r, dict)]


def cmd_dns(ex, args):
    # --name works on another record than the exam's own: the old hostname's, at the end.
    name = args.name or ex.hostname
    if not name.endswith("." + ex.zone):
        fail(f"{name} is not under {ex.zone}")
    zid, have = dns_record(ex, name)
    if args.delete:
        for r in have:
            cloudflare(ex, "DELETE", f"/zones/{zid}/dns_records/{r['id']}")
            print("deleted", r["name"])
        return
    target = ex.host["tunnel"] + ".cfargotunnel.com"
    body = {"type": "CNAME", "name": name, "content": target, "proxied": True, "ttl": 1}
    r = (cloudflare(ex, "PATCH", f"/zones/{zid}/dns_records/{have[0]['id']}", body) if have
         else cloudflare(ex, "POST", f"/zones/{zid}/dns_records", body))
    back = cloudflare(ex, "GET", f"/zones/{zid}/dns_records/{r['id']}")
    print(f"{back['name']} -> {back['content']} proxied={back['proxied']} ({ex.host_name}'s tunnel)")
    rules = ingress(ex)
    want = f"http://localhost:{ex.host['port']}"
    if rules is None:
        print(f"the tunnel's own rules are not readable from here: make sure they send {name} to {want}")
    elif (name, want) not in rules:
        print(f"the tunnel does not send {name} to {want} yet: add it to {ex.host_name}'s tunnel "
              f"configuration (cloudflared-{ex.host_name}.yml, wherever you keep it), install it as "
              f"{ex.host['ingress']} and restart cloudflared")
    if ex.campus_host and not args.name:
        # The campus hostname: an A record to the host, not proxied, so a browser on
        # the campus network connects to the host itself and Cloudflare is not in it.
        _, have = dns_record(ex, ex.campus_host)
        body = {"type": "A", "name": ex.campus_host, "content": ex.campus["address"], "proxied": False, "ttl": 300}
        for r in [r for r in have if r["type"] != "A"]:
            cloudflare(ex, "DELETE", f"/zones/{zid}/dns_records/{r['id']}")
        have = [r for r in have if r["type"] == "A"]
        r = (cloudflare(ex, "PATCH", f"/zones/{zid}/dns_records/{have[0]['id']}", body) if have
             else cloudflare(ex, "POST", f"/zones/{zid}/dns_records", body))
        back = cloudflare(ex, "GET", f"/zones/{zid}/dns_records/{r['id']}")
        print(f"{back['name']} -> {back['content']} proxied={back['proxied']} (the campus route, straight to {ex.host_name})")


# -- deploy, build -----------------------------------------------------------

def add_tree(tar, src, arc, skip=(".git",), follow=False):
    """A directory into the tar. With `follow`, a link is shipped as the file it names, which
    must be under images/: images/gpu links the terminal image's files rather than copying
    them, so the course's nanorc and the tmux bar are written once, and the host's build
    context gets the files themselves."""
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(part in skip for part in rel.parts):
            continue
        if follow and path.is_symlink():
            real = path.resolve()
            if not real.is_file() or not real.is_relative_to(HERE / "images"):
                fail(f"{path} links to {real}, which is not a file under images/")
            tar.add(real, arcname=f"{arc}/{rel}", recursive=False)
            continue
        tar.add(path, arcname=f"{arc}/{rel}", recursive=False)


def add_bytes(tar, arc, data, mode=0o644):
    info = tarfile.TarInfo(arc)
    info.size, info.mode, info.mtime = len(data), mode, int(time.time())
    tar.addfile(info, io.BytesIO(data))


def cmd_deploy(ex, args):
    # The handout itself is the starter when seats.yml names no other.
    starter = str(ex.cfg.get("starter") or f"git@github.com:{ex.git['handout']}.git")
    with tempfile.TemporaryDirectory() as tmp:
        # A git URL is cloned here, where the credentials are, not on the host.
        if re.match(r"^(https?://|git@|ssh://)", starter):
            src = pathlib.Path(tmp) / "starter"
            subprocess.run(["git", "clone", "-q", "--depth", "1", starter, str(src)], check=True)
        else:
            src = ex.relative(starter)
        if not src.is_dir():
            fail(f"starter: no directory {src}")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for f in ("desk.py", "Dockerfile.desk") + (("submit.py", "Dockerfile.submit") if ex.git else ()):
                tar.add(HERE / f, arcname=f"ide/{f}")
            add_tree(tar, HERE / "images" / ex.image, f"ide/images/{ex.image}", follow=True)
            if ex.campus:
                add_tree(tar, HERE / "images" / "proxy", "ide/images/proxy")
            if ex.egress:
                add_tree(tar, HERE / "images" / "egress", "ide/images/egress")
                add_bytes(tar, "egress.txt", ("\n".join(ex.egress) + "\n").encode())
            add_tree(tar, src, "starter")
            if ex.cfg.get("readme"):
                readme = ex.relative(ex.cfg["readme"])
                if not readme.is_file():
                    fail(f"readme: no file {readme}")
                tar.add(readme, arcname="seat/README.md")
                # and for the desk, whose page of the seats' code counts a README.md equal
                # to it as handed out: `up` copies it over every seat's at each start
                tar.add(readme, arcname="desk/seat-readme.md")
            missing = []
            for rel in ("passwords.txt", "desk/seats.csv"):
                p = ex.state(rel)
                if p.is_file():
                    add_bytes(tar, rel, p.read_bytes(), 0o600)
                else:
                    missing.append(rel)
            token = ex.token(required=False)
            if token:
                add_bytes(tar, "desk/token.txt", (token + "\n").encode(), 0o600)
                # The quiz editor's material for the instructor's page to offer to copy:
                # the header as `header` prints it, and the LockDown domains. It carries
                # the token, so it is the desk's like token.txt, mode 600.
                add_bytes(tar, "desk/quiz-editor.json",
                          (json.dumps(quiz_editor(ex, token), indent=1) + "\n").encode(), 0o600)
            else:
                missing.append("desk/token.txt")
            # The instructor's secret: made the first time, kept after, so the
            # Brightspace link that carries it stays good from one deploy to the next.
            secret, made = ex.instructor_secret(create=True)
            add_bytes(tar, "desk/instructor.txt", (secret + "\n").encode(), 0o600)
            # open.txt is the desk's clock; without `opens:` nobody is held back.
            if ex.opens():
                add_bytes(tar, "desk/open.txt", (ex.opens() + "\n").encode())
            # close.txt ends Submit; without `closes:` it never ends.
            if ex.closes():
                add_bytes(tar, "desk/close.txt", (ex.closes() + "\n").encode())
            # bind.txt turns the one-computer rule off, for homework; without it a seat binds.
            if not ex.bind:
                add_bytes(tar, "desk/bind.txt", b"off\n")
            # The bell, for the host's timer to ring: the same script `collect` sends.
            if ex.git:
                add_bytes(tar, "bell.sh", COLLECT.encode(), 0o755)
            # The stop button's host side, for the watcher `up` arms and for `exam.py ... stop`.
            add_bytes(tar, "stop.sh", STOP_SH.encode(), 0o755)
            # The closing, for the timer `up` arms: a last snapshot, then down.
            add_bytes(tar, "down.sh", DOWN_SH.encode(), 0o755)
            # The deploy keys, for the submitter: one per student, mode 600.
            if ex.own:
                if ex.state("own").is_dir():
                    add_tree(tar, ex.state("own"), "own")
                else:
                    missing.append("own/")
            if ex.git:
                keys = sorted(ex.state("keys").glob("*")) if ex.state("keys").is_dir() else []
                for k in keys:
                    add_bytes(tar, f"keys/{k.name}", k.read_bytes(), 0o600)
                if not keys:
                    missing.append("keys/")
    # Replaced whole, so a file taken out of the starter does not linger; the
    # seats' files, the snapshots, the bindings and the log are never touched.
    # keys/ is emptied, not removed: the running submitter has it mounted, and
    # a new directory would be invisible to it, so a key added mid-exam for a
    # student who accepted late would need an `up`.
    ex.pipe(f"mkdir -p ~/{ex.remote} && cd ~/{ex.remote} && rm -rf ide starter seat own egress.txt bell.sh stop.sh down.sh desk/quiz-editor.json desk/open.txt desk/close.txt desk/bind.txt desk/seat-readme.md && "
            f"{{ [ ! -d keys ] || find keys -mindepth 1 -delete; }} && tar -x && chmod 700 keys 2>/dev/null; true",
            buf.getvalue())
    print(f"deployed to {ex.host_name}:~/{ex.remote}" + ("" if ex.opens() else ", with no opening time"))
    if made:
        print(f"  a new instructor's secret, {ex.state('desk/instructor.txt')}: once the desk runs this desk.py\n"
              f"  (build, then up or up --desk), the instructor's pages want it, and the Brightspace link without\n"
              f"  it stops opening them. Make that link again: ./exam.py {ex.file} links --go")
    for rel in missing:
        verb = {"passwords.txt": "passwords", "desk/seats.csv": "seats <export.csv>", "desk/token.txt": "token",
                "keys/": "repos --go", "own/": "own --go"}[rel]
        print(f"  not deployed, not made yet: {rel} (./exam.py {ex.file} {verb})"
              + ("; the seats open without it" if rel == "own/" else "; up refuses without it"))
    # The automatic bell follows `closes`, so a deploy that moved it moves the bell.
    if ex.git:
        arm_bell(ex)


def cmd_build(ex, args):
    # An image whose Dockerfile takes the host's uid and gid (the terminal
    # seat's student, as the submitter's user) is built with them, so that the
    # files a seat writes on the host are the host user's.
    ids = "1" if "ARG UID" in (HERE / "images" / ex.image / "Dockerfile").read_text() else ""
    ex.run("""set -euo pipefail
cd ~/"$1/ide"
ids=()
if [ -n "$5" ]; then ids=(--build-arg UID="$(id -u)" --build-arg GID="$(id -g)"); fi
docker build -q ${ids[@]+"${ids[@]}"} -t "exam-ide-$2:latest" "images/$2" | sed "s/^/exam-ide-$2: /"
docker build -q -t exam-desk:latest -f Dockerfile.desk . | sed "s/^/exam-desk: /"
if [ "$3" = 1 ]; then
    docker build -q --build-arg UID="$(id -u)" --build-arg GID="$(id -g)" -t exam-submit:latest -f Dockerfile.submit . \
        | sed "s/^/exam-submit: /"
fi
if [ "$4" = 1 ]; then
    docker build -q -t exam-egress:latest images/egress | sed "s/^/exam-egress: /"
fi
if [ "$6" = 1 ]; then
    docker build -q -t exam-proxy:latest images/proxy | sed "s/^/exam-proxy: /"
fi
""", ex.remote, ex.image, int(bool(ex.git)), int(bool(ex.egress)), ids, int(bool(ex.campus)))


# -- up, down: the containers and the shared proxy ---------------------------

# Rewrites the shared proxy's main file and reloads it, starting the proxy if
# it is not running. Every internal Docker network on the machine is some
# exam's seats, so the proxy refuses all of them, not only this exam's: a
# seat on one exam's network could otherwise ask the proxy for another's
# hostname. Each exam's routes are a file under proxy/sites/.
PROXY_REFRESH = r"""
proxy_refresh() {
    # campus: the host's campus address, empty on a host without the campus route
    local root=$1 port=$2 campus=${3:-} dir="$HOME/$1/proxy"
    mkdir -p "$dir/sites"
    local subnets
    subnets=$(docker network ls -q --filter driver=bridge | xargs -r docker network inspect \
        -f '{{if .Internal}}{{(index .IPAM.Config 0).Subnet}}{{end}}' | xargs)
    {
        echo "# The proxy every exam on this machine shares, written by exam.py; each"
        echo "# exam's routes are in sites/<course>-<exam>.caddy."
        echo "{"
        if [ -n "$campus" ]; then
            # The campus hostnames are HTTPS, here: certificates from Let's Encrypt, proved
            # through Cloudflare's DNS with the token in cloudflare.env, kept in the proxy's
            # volume. No redirect from HTTP: the tunnel's sites are HTTP on 8080, and stay so.
            echo "    auto_https disable_redirects"
            echo "    http_port 8080"
            echo "    https_port 8443"
            echo "    cert_issuer acme {"
            echo "        dns cloudflare {env.CF_API_TOKEN}"
            # A campus network may refuse DNS to outside servers, so Caddy does not ask
            # Cloudflare's nameservers whether the challenge's record is there; it waits
            # instead, and Let's Encrypt, from outside, does the asking.
            echo "        propagation_delay 30s"
            echo "        propagation_timeout -1"
            echo "    }"
        else
            echo "    auto_https off"
        fi
        echo "}"
        echo "(refuse-seats) {"
        if [ -n "$subnets" ]; then
            echo "    @seats remote_ip $subnets"
            echo "    handle @seats {"
            echo "        respond \"Not from a seat.\" 403"
            echo "    }"
        fi
        echo "}"
        echo "import sites/*.caddy"
        echo ":8080 {"
        echo "    respond \"No exam at this address.\" 404"
        echo "}"
    } > "$dir/Caddyfile"
    # A proxy without the campus route's image and port, on a host that has it, is
    # replaced: the seats' connections drop for a second and come back by themselves.
    local image=caddy:2 run=(-p "127.0.0.1:$port:8080")
    if [ -n "$campus" ]; then
        docker image inspect exam-proxy:latest >/dev/null 2>&1 || { echo "no image exam-proxy: exam.py ... build" >&2; return 1; }
        [ -s "$dir/cloudflare.env" ] || { echo "no $dir/cloudflare.env, the DNS token: exam.py ... up writes it" >&2; return 1; }
        image=exam-proxy:latest
        run+=(-p "$campus:443:8443" --env-file "$dir/cloudflare.env"
              -v exam-proxy-data:/data -v exam-proxy-config:/config)
    fi
    if [ -n "$(docker ps -q --filter "name=^$PROXY$")" ] &&
       { [ "$(docker inspect -f '{{.Config.Image}}' "$PROXY")" != "$image" ] ||
         { [ -n "$campus" ] && [ -z "$(docker port "$PROXY" 8443/tcp 2>/dev/null)" ]; }; }; then
        echo "  proxy:     replaced, for the campus route ($image, $campus:443)"
        docker rm -f "$PROXY" >/dev/null
    fi
    if [ -z "$(docker ps -q --filter "name=^$PROXY$")" ]; then
        docker rm -f "$PROXY" >/dev/null 2>&1 || true
        # The proxy keeps NET_BIND_SERVICE: caddy:2's binary carries it as a
        # file capability, and no-new-privileges refuses to run it without.
        docker run -d --name "$PROXY" --restart unless-stopped "${run[@]}" \
            $HARDEN --cap-add NET_BIND_SERVICE \
            -v "$dir:/etc/caddy:ro" "$image" >/dev/null
        sleep 1
    fi
    for site in "$dir"/sites/*.caddy; do
        [ -e "$site" ] || continue
        local net
        net=$(basename "$site" .caddy)-net
        if docker network inspect "$net" >/dev/null 2>&1 &&
           ! docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$PROXY" | grep -qw -- "$net"; then
            docker network connect "$net" "$PROXY"
        fi
    done
    docker exec "$PROXY" caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 \
        || { echo "the proxy refused its new configuration:" >&2;
             docker exec "$PROXY" caddy validate --config /etc/caddy/Caddyfile 2>&1 | tail -5 >&2; return 1; }
}
"""


def host_script(body):
    return f"set -euo pipefail\nPROXY={PROXY}\nHARDEN=\"{HARDEN}\"\n{PROXY_REFRESH}\n{body}"


UP = host_script(r"""
root=$1 name=$2 seats=$3 image=$4 memory=$5 cpus=$6 words=$7 port=$8 hostname=$9 repos=${10} keep=${11} only=${12}
kind=${13} seatport=${14} project=${15} gpu=${16} title=${17} probe=${18:-0}
campus_host=${19:-} campus=${20:-} campus_allow=${21:-} own=${22:-}
cd ~/"$root/$name" 2>/dev/null || { echo "not deployed: exam.py ... deploy" >&2; exit 1; }
for f in passwords.txt desk/seats.csv; do
    [ -s "$f" ] || { echo "no $f on the host: make it with exam.py, then deploy" >&2; exit 1; }
done
# The token is the one thing between a stranger with the address and a seat.
[ -s desk/token.txt ] || { echo "no token on the host: exam.py ... token, then deploy; up refuses to start without one" >&2; exit 1; }
for i in "exam-ide-$image" exam-desk $([ -n "$repos" ] && echo exam-submit); do
    docker image inspect "$i:latest" >/dev/null 2>&1 || { echo "no image $i: exam.py ... build" >&2; exit 1; }
done
docker image inspect caddy:2 >/dev/null 2>&1 || docker pull -q caddy:2 >/dev/null
uid=$(id -u) gid=$(id -g)
# The desk writes desk/ as this user; a file a root process left there is handed back.
if [ -n "$(find desk ! -user "$uid" -print -quit)" ]; then
    docker run --rm --user 0 --entrypoint chown -v "$PWD/desk:/d" exam-desk:latest -R "$uid:$gid" /d
fi
net=$name-net
# The desk: desk/ to keep its log and bindings in, and the seats' files read-only,
# for the instructor's page of the seats' code, which can then write nothing to them.
start_desk() {
    mkdir -p work
    docker rm -f "$name-desk" >/dev/null 2>&1 || true
    docker run -d --name "$name-desk" --network "$net" --restart unless-stopped $HARDEN \
        --user "$uid:$gid" -e DESK_KEY="$1" -e DESK_SEATS="$name-" -e DESK_INSTRUCTOR="$words" \
        -e DESK_SEAT_KIND="$kind" -e DESK_SEAT_PORT="$seatport" -e DESK_PROBE="$probe" \
        -v "$PWD/desk:/desk/data" -v "$PWD/work:/desk/work:ro" exam-desk:latest >/dev/null
}
# The submitter: the one container that reaches the internet, on a network of
# its own, listening on nothing; it reads the desk's requests from desk/spool.
start_submitter() {
    mkdir -p git keys snapshots desk/spool
    [ -n "$(ls keys 2>/dev/null)" ] || echo "no deploy keys on the host: exam.py ... repos --go, then deploy; Submit will fail" >&2
    docker network inspect "$name-out" >/dev/null 2>&1 || docker network create "$name-out" >/dev/null
    docker rm -f "$name-submit" >/dev/null 2>&1 || true
    docker run -d --name "$name-submit" --network "$name-out" --restart unless-stopped $HARDEN \
        --user "$uid:$gid" -e SUBMIT_KEEP="$keep" \
        -v "$PWD/desk:/data/desk" -v "$PWD/git:/data/git" -v "$PWD/work:/data/work:ro" \
        -v "$PWD/snapshots:/data/snapshots:ro" -v "$PWD/keys:/data/keys:ro" exam-submit:latest >/dev/null
}
# --desk, --submitter: those alone, so no seat and no proxy is touched and a
# change to either can land while students work. The desk keeps the key the
# proxy already sends it. A request the submitter was in the middle of stays
# in the spool, and the new one takes it up.
if [ -n "$only" ]; then
    if [[ ",$only," == *,desk,* ]]; then
        key=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$name-desk" 2>/dev/null | sed -n 's/^DESK_KEY=//p' || true)
        [ -n "$key" ] || { echo "no desk to take the proxy's key from: exam.py ... up" >&2; exit 1; }
        docker network inspect "$net" >/dev/null 2>&1 || { echo "no network $net: exam.py ... up" >&2; exit 1; }
        start_desk "$key"
        echo "up: $name's desk alone, with the key the proxy sends it"
    fi
    if [[ ",$only," == *,submitter,* ]]; then
        [ -n "$repos" ] || { echo "no git: block, so no submitter" >&2; exit 1; }
        start_submitter
        echo "up: $name's submitter alone"
    fi
    echo "nothing else touched:"
    docker ps --filter "name=^$name-" --format '  {{.Names}}  {{.Status}}' | sort -V
    exit 0
fi
# A GPU seat gets the host's GPU through CDI, which Docker reads at every start: the
# spec NVIDIA's nvidia-cdi-refresh writes must name the device, or every seat would
# fail to start, half-way through. Captured first: grep -q under pipefail is SIGPIPE.
gpu_flags=()
if [ "$gpu" = 1 ]; then
    devices=$(nvidia-ctk cdi list 2>/dev/null || true)
    grep -qx 'nvidia.com/gpu=all' <<<"$devices" || { echo "no CDI device nvidia.com/gpu=all on the host:" \
        "sudo systemctl start nvidia-cdi-refresh.service, then nvidia-ctk cdi list (README section 9)" >&2; exit 1; }
    gpu_flags=(--device nvidia.com/gpu=all)
fi
docker network inspect "$net" >/dev/null 2>&1 || docker network create --internal "$net" >/dev/null
# The desk's secret, new at every start, known to the desk and the proxy only.
key=$(head -c 24 /dev/urandom | base64 | tr -d '+/=\n')
# The way out, when seats.yml names hosts under egress: deploy wrote them to
# egress.txt, and a proxy that passes only those sits on the seats' network as
# `egress` and on the outbound one. The seats get its address in the usual
# variables; Maven, in the seat image, has it in ~/.m2/settings.xml.
proxy_env=()
docker rm -f "$name-egress" >/dev/null 2>&1 || true
if [ -s egress.txt ]; then
    docker image inspect exam-egress:latest >/dev/null 2>&1 || { echo "no image exam-egress: exam.py ... build" >&2; exit 1; }
    docker network inspect "$name-out" >/dev/null 2>&1 || docker network create "$name-out" >/dev/null
    docker run -d --name "$name-egress" --network "$name-out" --restart unless-stopped $HARDEN \
        --memory 256m -v "$PWD/egress.txt:/etc/squid/allowed:ro" exam-egress:latest >/dev/null
    docker network connect --alias egress "$net" "$name-egress"
    for v in HTTP_PROXY HTTPS_PROXY http_proxy https_proxy; do proxy_env+=(-e "$v=http://egress:3128"); done
    proxy_env+=(-e NO_PROXY=localhost,127.0.0.1 -e no_proxy=localhost,127.0.0.1)
fi
for i in $(seq 1 "$seats"); do
    dir=work/s$i/project
    if [ ! -d "$dir" ]; then
        mkdir -p "$dir" && cp -r starter/. "$dir"/ && rm -rf "$dir/.git"
        if [ -f seat/README.md ]; then cp seat/README.md "$dir/README.md"; fi
        # The handout is the seat's first commit, so its Source Control panel
        # shows what the student changed. Nothing in a seat can push; Submit
        # does, from outside it. A student's own commit there is signed by the seat.
        git -C "$dir" init -q -b main
        git -C "$dir" add -A
        git -C "$dir" -c user.name=Handout -c user.email=exam-seats@cu-cs-classes.site commit -q -m "The handout"
        git -C "$dir" config user.name "Seat s$i"
        git -C "$dir" config user.email "s$i@exam-seats.invalid"
    elif [ -f seat/README.md ]; then
        cp seat/README.md "$dir/README.md"
    fi
    pw=$(awk -v s="s$i" '$1 == s {print $2}' passwords.txt)
    [ -n "$pw" ] || { echo "no password for s$i in passwords.txt" >&2; exit 1; }
    mounts=(-v "$PWD/$dir:$project")
    # The student's own repositories, read-only, as a folder in the project
    # (`own:`). The folder is git's to ignore, so nothing in it is handed in,
    # and on the host it is an empty mount point, so no snapshot holds it.
    if [ -n "$own" ] && [ -d "own/s$i" ]; then
        mkdir -p "$dir/$own"
        grep -qxF "/$own/" "$dir/.git/info/exclude" 2>/dev/null || echo "/$own/" >> "$dir/.git/info/exclude"
        mounts+=(-v "$PWD/own/s$i:$project/$own:ro")
    fi
    docker rm -f "$name-s$i" >/dev/null 2>&1 || true
    if [ "$kind" = terminal ]; then
        # A terminal seat: ttyd on a tmux session, with the seat's password as
        # its basic auth (the image's seat.sh), and --init, so that the tmux
        # server, which lives on after each terminal detaches, has a parent
        # that reaps. The title is the browser tab's; the GPU, when the image has one.
        docker run -d --name "$name-s$i" --network "$net" $HARDEN --init \
            --memory "$memory" --cpus "$cpus" --restart unless-stopped \
            -e SEAT_PASSWORD="$pw" -e SEAT_TITLE="$title" ${proxy_env[@]+"${proxy_env[@]}"} \
            ${gpu_flags[@]+"${gpu_flags[@]}"} "${mounts[@]}" "exam-ide-$image:latest" >/dev/null
    else
        docker run -d --name "$name-s$i" --network "$net" $HARDEN ${gpu_flags[@]+"${gpu_flags[@]}"} \
            --memory "$memory" --cpus "$cpus" --restart unless-stopped \
            -e PASSWORD="$pw" -e EXTENSIONS_GALLERY='{"serviceUrl": ""}' ${proxy_env[@]+"${proxy_env[@]}"} \
            "${mounts[@]}" \
            "exam-ide-$image:latest" --auth password --bind-addr 0.0.0.0:$seatport \
            --disable-telemetry --disable-update-check "$project" >/dev/null
    fi
done
start_desk "$key"
if [ -n "$repos" ]; then
    start_submitter
fi
mkdir -p ~/"$root/proxy/sites"
# The routes, the same under both hostnames: the desk, then each seat.
routes() {
    echo "    handle_path /desk* {"
    echo "        reverse_proxy $name-desk:8091 {"
    echo "            header_up X-Desk-Key $key"
    echo "        }"
    echo "    }"
    for i in $(seq 1 "$seats"); do
        if [ "$kind" = terminal ]; then
            # Only a request carrying the desk's cookie for this seat gets
            # through, and the proxy adds the seat's basic auth itself: from a
            # classmate's seat, which reaches this one on their network, the
            # terminal asks for a password nobody has. The file carries the
            # passwords, so it is the host user's alone.
            pw=$(awk -v s="s$i" '$1 == s {print $2}' passwords.txt)
            echo "    handle_path /s$i/* {"
            echo "        @in header_regexp Cookie \"(^|;\\s*)seat=$pw(;|\$)\""
            echo "        handle @in {"
            echo "            reverse_proxy $name-s$i:$seatport {"
            echo "                header_up Authorization \"Basic $(printf 'student:%s' "$pw" | base64 -w0)\""
            echo "            }"
            echo "        }"
            echo "        respond \"Your quiz has the link to your seat.\" 403"
            echo "    }"
        else
            echo "    handle_path /s$i/* {"
            echo "        reverse_proxy $name-s$i:$seatport"
            echo "    }"
        fi
    done
    echo "    handle / {"
    echo "        respond \"The exam's seats. Your quiz has the link to yours.\" 200"
    echo "    }"
}
{
    echo "# $name, written by exam.py up: its hostnames, its desk and its seats."
    echo "http://$hostname:8080 {"
    echo "    import refuse-seats"
    routes
    echo "}"
    if [ -n "$campus_host" ]; then
        # The campus route: straight from the campus network, HTTPS here, and nobody
        # else; in a route, so the order below is the order things happen. The desk
        # reads the student's address from CF-Connecting-IP, which the tunnel sets;
        # here the proxy sets it, over anything the browser sent.
        echo "https://$campus_host:8443 {"
        echo "    route {"
        echo "    @outside not remote_ip $campus_allow"
        echo "    respond @outside \"This link is for the campus network. Off campus, your quiz has the other one.\" 403"
        echo "    request_header CF-Connecting-IP {remote_host}"
        echo "    import refuse-seats"
        routes
        echo "    }"
        echo "}"
    fi
} > ~/"$root/proxy/sites/$name.caddy"
# Readable by the proxy, whose root has no capability (HARDEN drops them all,
# DAC_OVERRIDE included) and so reads a file as anyone would: 600 locked it
# out on 2026-10-21. A terminal exam's file carries the seats' passwords; what
# keeps them in is the home directory above, the host user's and mode 750.
chmod 644 ~/"$root/proxy/sites/$name.caddy"
proxy_refresh "$root" "$port" "$campus"
echo "up: $name, $seats seats and the desk behind https://$hostname/ (the proxy on 127.0.0.1:$port)"
[ -z "$campus_host" ] || echo "    and on campus behind https://$campus_host/ (the proxy on $campus:443)"
docker ps --filter "name=^$name-" --format '  {{.Names}}  {{.Status}}' | sort -V
""")

DOWN_BODY = r"""
root=$1 name=$2 port=$3 campus=${4:-}
docker ps -a --format '{{.Names}}' | grep -E "^$name-(s[0-9]+|desk|submit|egress)$" | xargs -r docker rm -f >/dev/null
rm -f ~/"$root/proxy/sites/$name.caddy"
docker network disconnect "$name-net" "$PROXY" >/dev/null 2>&1 || true
docker network rm "$name-net" "$name-out" >/dev/null 2>&1 || true
if docker ps -q --filter "name=^$PROXY$" | grep -q .; then proxy_refresh "$root" "$port" "$campus"; fi
echo "down: $name; its work/, snapshots/ and desk/ kept"
"""
DOWN = host_script(DOWN_BODY)

# The closing, down.sh, which `deploy` ships and the timer `up` arms runs: a last
# snapshot of every seat, then what `down` does, then the exam's other timers off.
# Arguments: down's own, the host's root, the exam, the proxy's port, the campus address.
DOWN_SH = host_script(r"""
cd ~/"$1/$2"
stamp=$(TZ=America/New_York date +%Y-%m-%d-%H%M%S)
mkdir -p "snapshots/$stamp"
cp -r work/. "snapshots/$stamp"/
echo "the closing, $(TZ=America/New_York date '+%Y-%m-%d %H:%M') New York: snapshot snapshots/$stamp, $(ls "snapshots/$stamp" | wc -l) seats"
""" + DOWN_BODY + r"""
sudo -n systemctl stop "exam-bell-$name.timer" "exam-stop-$name.path" "exam-load-$name.timer" >/dev/null 2>&1 || true
""")

ARM_DOWN = r"""set -euo pipefail
name=$1 dir=$2 when=$3; shift 3
unit=exam-down-$name
cd ~/"$dir" 2>/dev/null || { echo "  closing:   not deployed, so not armed"; exit 0; }
sudo -n systemctl stop "$unit.timer" >/dev/null 2>&1 || true
sudo -n systemctl reset-failed "$unit.timer" "$unit.service" >/dev/null 2>&1 || true
if [ -z "$when" ]; then echo "  closing:   not armed"; exit 0; fi
[ -s down.sh ] || { echo "  closing:   no down.sh here, so not armed: exam.py ... deploy" >&2; exit 0; }
touch down.log   # made by the user first: systemd opens it as root, and a file it made would be root's
sudo -n systemd-run --quiet --unit="$unit" --description="the closing of $name" \
    --on-calendar="$when America/New_York" --timer-property=AccuracySec=1s \
    --uid="$(id -u)" --gid="$(id -g)" --setenv=HOME="$HOME" \
    --property=StandardOutput="append:$PWD/down.log" --property=StandardError="append:$PWD/down.log" \
    /bin/bash "$PWD/down.sh" "$@"
next=$(systemctl show --timestamp=unix -p NextElapseUSecRealtime --value "$unit.timer")
echo "  closing:   armed, $unit.timer, takes it down $(TZ=America/New_York date -d "$next" '+%Y-%m-%d %H:%M') New York, after a last snapshot"
"""


def arm_down(ex, off=False):
    """Arms the closing for `closes` plus `down_after`, or disarms it: off, no
    `closes`, `down_after: off`, or a time already past."""
    when = ex.down_time()
    now = datetime.datetime.now(zoneinfo.ZoneInfo("America/New_York")).replace(tzinfo=None)
    if off or not when:
        why = "" if off else (" (no closes:)" if not ex.closes() else " (down_after: off)")
        print(f"the closing: none{why}")
        ex.run(ARM_DOWN, ex.name, ex.remote, "")
    elif when <= now:
        print(f"the closing: {when:%Y-%m-%d %H:%M} has passed, so it is not armed; `down` when you are done")
        ex.run(ARM_DOWN, ex.name, ex.remote, "")
    else:
        ex.run(ARM_DOWN, ex.name, ex.remote, f"{when:%Y-%m-%d %H:%M:%S}",
               ex.host["root"], ex.name, str(ex.host["port"]), ex.campus.get("address", ""))



def cmd_up(ex, args):
    # What a Submit leaves as the repository has it rather than taking the
    # seat's: the README when the seat has the seat edition over it, and in
    # Classroom 50 mode Classroom 50's own files, without which its workflow
    # would vanish from the student's repository on the first push.
    keep = (["README.md"] if ex.cfg.get("readme") else []) + \
           ([".classroom50.yaml", ".github"] if ex.git and ex.git["mode"] == "classroom50" else [])
    if ex.campus:
        campus_token(ex)
    ex.run(UP, ex.host["root"], ex.name, ex.seats, ex.image, ex.memory, ex.cpus,
           ",".join(ex.words), ex.host["port"], ex.hostname, ex.repos, ",".join(keep),
           ",".join(p for p, on in (("desk", args.desk), ("submitter", args.submitter)) if on),
           ex.seat["kind"], str(ex.seat["port"]), ex.seat["project"], int(ex.gpu), str(ex.cfg["title"]),
           int(ex.probe), ex.campus_host or "", ex.campus.get("address", ""), ex.campus.get("allow", ""),
           ex.own["folder"] if ex.own else "")
    # The automatic bell, armed with every up, replaced and never doubled.
    if ex.git:
        arm_bell(ex)
    # The stop button's watcher, likewise.
    if not args.desk and not args.submitter:
        arm_stop(ex, on=True)
        arm_down(ex)
        # And the load recorder, for the exam's window: a sitting that was not
        # recorded cannot be asked afterwards why it felt slow.
        if ex.cfg.get("opens") and ex.closes():
            arm_load(ex, LOAD_EVERY, quiet_if_past=True)


def campus_token(ex):
    """The DNS token on the host, for the proxy's certificates: proxy/cloudflare.env,
    the host user's alone. It is the one `dns` uses here; it could be one that edits
    DNS records only, which is all the certificates need."""
    token = ex.dns_token_file.read_text().strip()
    if not re.fullmatch(r"[\w-]+", token):
        fail(f"{ex.dns_token_file} does not hold a token")
    ex.pipe(f"umask 077 && mkdir -p ~/{ex.host['root']}/proxy && cat > ~/{ex.host['root']}/proxy/cloudflare.env",
            f"CF_API_TOKEN={token}\n".encode())


def cmd_down(ex, args):
    ex.run(DOWN, ex.host["root"], ex.name, ex.host["port"], ex.campus.get("address", ""))
    # No submitter is left to push, so no bell either.
    arm_bell(ex, off=True)
    arm_stop(ex, on=False)
    arm_down(ex, off=True)
    # Its instructor's link leaves the Exam seats module at the next `links --go`.
    f = ex.state("desk/link.json")
    if f.exists():
        f.unlink()


# -- snapshot ----------------------------------------------------------------

SNAPSHOT = r"""set -euo pipefail
cd ~/"$1"
# New York time, as the desk's log is: the hand-in is "the 10:50 snapshot".
stamp=$(TZ=America/New_York date +%Y-%m-%d-%H%M%S)
mkdir -p "snapshots/$stamp"
cp -r work/. "snapshots/$stamp"/
echo "snapshot: ~/$1/snapshots/$stamp, $(find "snapshots/$stamp" -type f -not -path '*/.*' | wc -l) files in $(ls "snapshots/$stamp" | wc -l) seats"
"""


def cmd_snapshot(ex, args):
    while True:
        ex.run(SNAPSHOT, ex.remote, check=not args.every)
        if not args.every:
            return
        time.sleep(args.every)


# -- status --------------------------------------------------------------------

STATUS = r"""
remote=$1 name=$2 token_md5=$3 seats=$4 color=$5 secret_md5=$6 gpu=$7 campus_host=${8:-} campus=${9:-}
if [ "$color" = 1 ]; then red=$'\e[31m' plain=$'\e[0m'; else red= plain=; fi
cd ~/"$remote" 2>/dev/null || { echo "  not deployed: no ~/$remote"; exit 0; }
c() { docker ps --filter "name=^$1$" --format '{{.Status}}' | sed 's/^$/down/'; }
echo "  tunnel:    $(sudo -n systemctl is-active cloudflared 2>/dev/null || echo '?') since $(sudo -n systemctl show -p ActiveEnterTimestamp --value cloudflared 2>/dev/null | cut -d' ' -f2-3); last: $(sudo -n journalctl -u cloudflared --no-pager -n 300 2>/dev/null | grep -E 'Registered tunnel connection|ERR' | tail -n 1 | sed -E 's/.*(INF|ERR) //' | cut -c1-70)"
up=$(docker ps --filter "name=^$name-s[0-9]+$" --format '{{.Names}}' | wc -l)
echo "  seats:     $up of $seats up; desk $(c "$name-desk"); proxy $(c seats-proxy)"
# The campus route, asked from this host, whose own address is on campus: the
# certificate is checked as any browser checks it, and 200 is the desk answering.
if [ -n "$campus_host" ]; then
    got=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 --resolve "$campus_host:443:$campus" \
          "https://$campus_host/desk/health" 2>&1); rc=$?
    case "$rc:$got" in
        0:200) echo "  campus:    https://$campus_host/ answers, its certificate good ($campus:443)";;
        60:*|35:*) echo "  campus:    ${red}https://$campus_host/ has no good certificate yet${plain} (curl $rc): the proxy's log, docker logs seats-proxy";;
        *) echo "  campus:    ${red}https://$campus_host/ did not answer as it should${plain}: curl $rc, HTTP $got";;
    esac
fi
if [ -s egress.txt ] || docker ps -a --format '{{.Names}}' | grep -qx "$name-egress"; then
    echo "  egress:    $(c "$name-egress"); passes $(xargs < egress.txt 2>/dev/null || echo nothing); refused today: $(docker logs --since "$(date +%Y-%m-%dT00:00:00)" "$name-egress" 2>/dev/null | grep -c TCP_DENIED || true)"
fi
echo "  memory:    $(docker stats --no-stream --format '{{.Name}} {{.MemUsage}} {{.PIDs}}' $(docker ps -q --filter "name=^$name-s[0-9]+$") 2>/dev/null \
    | sort -V | awk -v n="$name-" '{sub(n, "", $1); printf "%s %s/%s %sp  ", $1, $2, $4, $5}')"
# A GPU exam: the one GPU every seat shares, and who is on it. Each compute process is
# found by its host pid, and its container by the 64-character id in its cgroup; a seat
# of this exam is named by its seat, anything else by its container or as the host's.
if [ "$gpu" = 1 ]; then
    devices=$(nvidia-ctk cdi list 2>/dev/null || true)
    cdi=$(grep -qx 'nvidia.com/gpu=all' <<<"$devices" && echo "CDI nvidia.com/gpu=all" \
        || echo "${red}CDI has no nvidia.com/gpu=all: README section 9${plain}")
    echo "  gpu:       $(nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader,nounits 2>/dev/null \
        | awk -F', ' '{printf "%s, %s of %s MiB used, %s%% busy", $1, $2, $3, $4}'); $cdi"
    ids=$(docker ps --no-trunc --format '{{.ID}} {{.Names}}')
    uses=$(nvidia-smi --query-compute-apps=pid,used_memory,process_name --format=csv,noheader,nounits 2>/dev/null \
        | while IFS=', ' read -r pid mem proc; do
            cid=$(grep -m1 -oE '[0-9a-f]{64}' "/proc/$pid/cgroup" 2>/dev/null || true)
            who=$(awk -v c="$cid" '$1 == c {print $2}' <<<"$ids")
            printf '%s %s %s MiB  ' "${who:-host}" "$(basename "$proc")" "$mem"
        done | sed "s/$name-//g")
    echo "  on it:     ${uses:-nothing}"
fi
if [ -s desk/open.txt ]; then echo "  opens:     $(cat desk/open.txt) (New York)"; else echo "  opens:     no opening time: students are not held back"; fi
if [ -s desk/token.txt ]; then
    here=$(tr -d '\n' < desk/token.txt | md5sum | cut -c1-32)
    [ "$here" = "$token_md5" ] && echo "  token:     set, the same as the local state's" \
        || echo "  token:     set, but NOT the local state's: deploy, or the header's link is dead"
else
    echo "  token:     NONE: the desk opens nothing"
fi
if [ -s desk/instructor.txt ]; then
    here=$(tr -d '\n' < desk/instructor.txt | md5sum | cut -c1-32)
    [ "$here" = "$secret_md5" ] && echo "  secret:    the instructor's, set, the same as the local state's" \
        || echo "  secret:    the instructor's, set, but NOT the local state's: deploy, then links --go"
else
    echo "  secret:    none: the instructor's pages take the token and the word alone"
fi
bound=$(python3 - <<'PY'
import json
try:
    t = json.load(open("desk/taken.json"))
except (OSError, ValueError):
    t = {}
print("; ".join([f"{len(t)}:"] + [f"{k} from {v['ip']} at {v['at']}" for k, v in t.items()]) if t else "none")
PY
)
if [ "$(cat desk/bind.txt 2>/dev/null)" = off ]; then
    echo "  bound:     binding is off: a seat opens from any computer, every address logged; first opened: $bound"
else
    echo "  bound:     $bound"
fi
echo "  seats.csv: $(($(wc -l < desk/seats.csv 2>/dev/null || echo 1) - 1)) rows; desk.log: $(wc -l < desk/desk.log 2>/dev/null || echo 0) lines, last: $(tail -n 1 desk/desk.log 2>/dev/null | sed -E 's/t=[a-z0-9]+/t=<token>/; s/agent=.*//' || echo -)"
echo "  snapshots: $(ls snapshots 2>/dev/null | wc -l), last: $(ls snapshots 2>/dev/null | tail -n 1)"
if docker ps -a --format '{{.Names}}' | grep -qx "$name-submit"; then
    subs=$(python3 - <<'PY'
import json
ok, bell, progress, other, bad, last = {}, 0, 0, 0, 0, ""
try:
    for line in open("desk/submissions.log"):
        try:
            s = json.loads(line)
        except ValueError:
            continue
        if not s.get("ok"):
            bad += 1
        elif s.get("reason") == "bell":
            bell += 1
        elif s.get("reason") == "progress":
            progress += 1
        elif s.get("reason") == "submit":
            ok[s.get("key")] = s.get("at", "")
        else:
            other += 1
        last = max(last, s.get("at", ""))
except OSError:
    pass
print(f"{len(ok)} submitted, {progress} sent by the instructor, {bell} bell pushes, {other} tests, {bad} failed; "
      f"last {last[11:16] or 'none'}")
PY
)
    echo "  submit:    $subs; submitter $(c "$name-submit"); $(ls keys 2>/dev/null | grep -vc '\.pub$') deploy keys"
    # The automatic bell: whether the host's timer is armed and when it rings, and
    # what the last one it rang did, from bell.log.
    unit=exam-bell-$name
    if [ "$(systemctl is-active "$unit.timer" 2>/dev/null)" = active ]; then
        next=$(systemctl show --timestamp=unix -p NextElapseUSecRealtime --value "$unit.timer")
        echo "  bell:      armed, $unit.timer, rings $(TZ=America/New_York date -d "$next" '+%Y-%m-%d %H:%M') New York"
    elif [ "$(systemctl is-active "$unit.service" 2>/dev/null)" = active ]; then
        echo "  bell:      ringing now"
    else
        echo "  bell:      not armed (exam.py ... bell arms it)"
    fi
    echo "  last bell: $(grep -E '^the bell, .* pushed \(' bell.log 2>/dev/null | tail -n 1 | sed 's/^the bell, //' || true)$([ -s bell.log ] || echo 'none rung by the timer yet')"
    # The load recorder (exam.py ... load): armed, recording, or what it has.
    unit=exam-load-$name
    if [ "$(systemctl is-active "$unit.service" 2>/dev/null)" = active ]; then
        echo "  load:      recording now, $(($(wc -l < load/host.csv 2>/dev/null || echo 1) - 1)) samples so far"
    elif [ "$(systemctl is-active "$unit.timer" 2>/dev/null)" = active ]; then
        next=$(systemctl show --timestamp=unix -p NextElapseUSecRealtime --value "$unit.timer")
        echo "  load:      armed, records from $(TZ=America/New_York date -d "$next" '+%Y-%m-%d %H:%M') New York"
    elif [ -s load/host.csv ]; then
        echo "  load:      recorded $(($(wc -l < load/host.csv) - 1)) samples (exam.py ... load --report)"
    else
        echo "  load:      not armed (exam.py ... load arms it)"
    fi
fi
# The closing (down_after): armed and when, or what the last one did, from down.log.
unit=exam-down-$name
if [ "$(systemctl is-active "$unit.timer" 2>/dev/null)" = active ]; then
    next=$(systemctl show --timestamp=unix -p NextElapseUSecRealtime --value "$unit.timer")
    echo "  closing:   armed, takes it down $(TZ=America/New_York date -d "$next" '+%Y-%m-%d %H:%M') New York, after a last snapshot"
else
    echo "  closing:   not armed$([ -s down.log ] && echo "; last: $(grep '^the closing' down.log | tail -n 1)")"
fi
# The stop button: whether the host's watcher stands behind the desk's Stop page,
# and what the last press did, from stop.done.
unit=exam-stop-$name
if [ "$(systemctl is-active "$unit.path" 2>/dev/null)" = active ]; then
    echo "  stop:      the desk's Stop button is armed"
else
    echo "  stop:      the desk's Stop button is NOT armed (exam.py ... up arms it; exam.py ... stop works from here)"
fi
if [ -s desk/stop.done ]; then
    echo "  last stop: $(python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["at"], "by", d.get("by"), "-", d.get("summary"))' desk/stop.done)"
fi
# A seat's files on the host: no quota is possible on the bind mount, so a
# seat past 1 GB is shown in red and README section 9 says what to do.
echo -n "  disk:      "
for d in $(ls -d work/s* 2>/dev/null | sort -V); do
    mb=$(du -sm "$d" | cut -f1)
    if [ "$mb" -gt 1024 ]; then echo -n "${red}$(basename "$d") ${mb}M${plain}  "; else echo -n "$(basename "$d") ${mb}M  "; fi
done
echo
echo "  host:      load $(cut -d' ' -f1-3 /proc/loadavg), $(free -g | awk '/Mem/ {print $7}') GB free; exams up: $(ls ~/"${remote%/*}"/proxy/sites 2>/dev/null | sed 's/\.caddy$//' | xargs)"
"""


def cmd_status(ex, args):
    token = ex.token(required=False)
    print(f"{ex.name} on {ex.host_name}")
    try:
        _, have = dns_record(ex)
        if have:
            tunnel = have[0]["content"].split(".")[0]
            print(f"  hostname:  {ex.hostname} -> tunnel {tunnel[:8]}... = {ex.tunnels.get(tunnel, 'unknown')}"
                  f"{'' if ex.tunnels.get(tunnel) == ex.host_name else '  (NOT this host)'}")
        else:
            print(f"  hostname:  {ex.hostname} has no DNS record: ./exam.py {ex.file} dns")
    except (OSError, urllib.error.URLError) as e:
        print(f"  hostname:  the Cloudflare API did not answer: {e}")
    rules = ingress(ex)
    want = f"http://localhost:{ex.host['port']}"
    if rules is not None:
        print(f"  ingress:   {'the tunnel sends it to ' + want if (ex.hostname, want) in rules else 'the tunnel has NO rule for it to ' + want}")
    if ex.campus_host:
        try:
            _, have = dns_record(ex, ex.campus_host)
            a = [r["content"] for r in have if r["type"] == "A" and not r["proxied"]]
            print(f"  campus:    {ex.campus_host} -> " + (a[0] + ('' if a[0] == ex.campus['address'] else '  (NOT this host)')
                                                          if a else f"no A record: ./exam.py {ex.file} dns"))
        except (OSError, urllib.error.URLError) as e:
            print(f"  campus:    the Cloudflare API did not answer: {e}")
    if token:
        r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} -> %{redirect_url}",
                            "--max-time", "20", ex.url(token=token)], capture_output=True, text=True)
        print(f"  desk:      {r.stdout}   ({ex.words[0]} landing in a seat is a 302 to /sN/)")
    else:
        print("  desk:      no token yet, so no link to try")
    md5 = hashlib.md5(token.encode()).hexdigest() if token else "-"
    secret, _ = ex.instructor_secret()
    secret_md5 = hashlib.md5(secret.encode()).hexdigest() if secret else "-"
    ex.run(STATUS, ex.remote, ex.name, md5, ex.seats, int(sys.stdout.isatty()), secret_md5, int(ex.gpu),
           ex.campus_host or "", ex.campus.get("address", ""), check=False)


# -- check -------------------------------------------------------------------

def cmd_check(ex, args):
    out = args.out or tempfile.mkdtemp(prefix=f"seat-check-{ex.name}-")
    pathlib.Path(out).mkdir(parents=True, exist_ok=True)
    if ex.seat["kind"] == "terminal":
        # A terminal seat has no workbench to drive: the check follows the
        # desk's link into the seat, opens the terminal's websocket, types the
        # checks' command and prints what came back. No Chromium.
        command = str(ex.cfg.get("check_command") or "make test")
        cmd = " ".join(shlex.quote(a) for a in ["python3", str(HERE / "check-term.py"), out, ex.url(), command])
        print(f"checking {ex.hostname} as {ex.words[0]}, over the terminal's websocket; the transcript lands in {out}",
              flush=True)
        r = subprocess.run(["nix-shell", "-p", "python3Packages.websocket-client", "--run", cmd])
        sys.exit(r.returncode)
    target = str(ex.cfg.get("check") or "")
    if not target:
        fail(f"{ex.file.name} has no `check:`, the file the check opens and runs")
    # A JUnit class has no main to run: `check_runs: tests` runs its tests instead.
    lang = "c" if ex.image == "c" else ("junit" if ex.cfg.get("check_runs") == "tests" else "java")
    cmd = " ".join(shlex.quote(a) for a in ["python3", str(HERE / "check-seat.py"), out, ex.url(), target, lang])
    print(f"checking {ex.hostname} as {ex.words[0]}; screenshots in {out}", flush=True)
    r = subprocess.run(["nix-shell", "-p", "chromium", "python3Packages.websocket-client", "--run", cmd])
    sys.exit(r.returncode)


# -- repos, collect: the git hand-in -------------------------------------------

def gh(*args, check=True):
    r = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        fail(f"gh api {' '.join(args[:3])}: {r.stderr.strip()[:300]}")
    return r


def plain(name):
    """A name as both rosters can agree on it: no accents, no case, single spaces."""
    text = unicodedata.normalize("NFKD", name)
    return " ".join("".join(ch for ch in text if not unicodedata.combining(ch)).lower().replace("-", " ").split())


def roster(ex, required):
    """The course's students with their GitHub handles: Classroom 50's roster
    through the API, or a CSV with the same columns that seats.yml names.
    None when there is none and none is required."""
    src = ex.git.get("roster")
    if src:
        text = ex.relative(src).read_text()
    else:
        path = f"repos/{ex.git['org']}/classroom50/contents/{ex.cfg['course']}/roster.csv"
        r = gh(path, "--jq", ".content", check=False)
        if r.returncode != 0:
            if required:
                fail(f"no Classroom 50 roster at {ex.git['org']}/classroom50:{ex.cfg['course']}/roster.csv; "
                     f"name one under git: roster")
            return None
        text = base64.b64decode(r.stdout).decode()
    return [r for r in csv.DictReader(io.StringIO(text)) if (r.get("role") or "student") == "student"]


def cmd_repos(ex, args):
    if not ex.git:
        fail(f"{ex.file.name} has no git: block")
    path = ex.state("desk/seats.csv")
    if not path.is_file():
        fail(f"no seats yet: ./exam.py {ex.file} seats <export.csv>")
    rows = list(csv.DictReader(io.StringIO(path.read_text())))
    mine = set(ex.words + ex.ids)
    students = [r for r in rows if r["id"].upper() not in mine]
    classroom50 = ex.git["mode"] == "classroom50"
    # GitHub handles, where a roster has them. Brightspace knows the students
    # by name and ID, the roster by name and handle: the name is what the two
    # have in common. A full name first, then a last name that only one
    # student on each side has. Classroom 50's repositories are named by
    # handle, so there a handle is required; a repository exam.py creates is
    # named by the handle if there is one and by the school username if not,
    # so a course with no GitHub at all works the same.
    people = roster(ex, required=classroom50) if students else None
    full, last = {}, {}
    for r in people or []:
        full.setdefault(plain(f"{r['first_name']} {r['last_name']}"), []).append(r["username"])
        last.setdefault(plain(r["last_name"]), []).append(r["username"])
    lasts = {}
    for r in students:
        lasts.setdefault(plain(r["name"]).split(" ")[-1], []).append(r)
    org, handout = ex.git["handout"].split("/", 1)
    for r in rows:
        if r["id"].upper() in mine:
            r["github"] = ex.git["instructor"] or ""
        else:
            hit = full.get(plain(r["name"])) or []
            if len(hit) != 1:
                surname = plain(r["name"]).split(" ")[-1]
                hit = last.get(surname, []) if len(lasts.get(surname, [])) == 1 else []
            r["github"] = hit[0] if len(hit) == 1 else (r.get("github") or "")
        # Brightspace gives the school username as an address, ab12345@school.edu,
        # and a repository name cannot hold an @: the part before it is the name.
        school = (r.get("username") or "").split("@")[0]
        r["key"] = r["github"] or ("" if classroom50 else school)
        r["repo"] = f"{org}/{handout}-{r['key']}" if r["key"] else ""
    nameless = [r["name"] for r in students if not r["key"]]
    print(f"{ex.name}: {len(students)} students, {sum(1 for r in students if r['github'])} with a GitHub handle; "
          f"repositories {org}/{handout}-<{'handle' if classroom50 else 'handle or school username'}> "
          f"({ex.git['mode']}{'' if people is not None or not students else ', no roster: by school username'})")
    for name in nameless:
        print(f"  no repository for {name}: " + ("not in Classroom 50's roster under that name" if classroom50
                                                else "no GitHub handle and no school username in seats.csv"))
    # One repository per seat: the instructor's words and IDs share his.
    seat_of = {}
    for r in rows:
        if r["key"]:
            seat_of.setdefault(r["key"], (r["seat"], r["id"].upper() in mine, r["repo"], r["github"]))
    order = sorted(seat_of.items(), key=lambda kv: int(kv[1][0][1:]))
    keys = ex.state("keys")
    # An exam's repository holds its text, so `invite: after-closes` keeps the
    # students out of it until the exam has closed; `repos --go` run after that
    # invites them, to repositories made before.
    held = None
    if ex.git["invite"] == "after-closes":
        closes = datetime.datetime.strptime(ex.closes(), "%Y-%m-%d %H:%M")
        if datetime.datetime.now(zoneinfo.ZoneInfo("America/New_York")).replace(tzinfo=None) < closes:
            held = ex.closes()
    todo = []
    for key_name, (seat, teacher, repo, github) in order:
        key = keys / key_name
        pub = keys / f"{key_name}.pub"
        exists = gh(f"repos/{repo}", check=False).returncode == 0
        attached = False
        if exists and pub.is_file():
            listed = json.loads(gh(f"repos/{repo}/keys").stdout)
            attached = any(k["key"].split()[:2] == pub.read_text().split()[:2] for k in listed)
        steps = []
        if not key.is_file():
            steps.append("make a key")
        if not exists:
            steps.append("NOT ACCEPTED YET: no repository" if classroom50 else "create the repository")
        if not attached:
            steps.append("attach the deploy key")
        invited = False
        if exists and github and not teacher and not classroom50:
            invited = (gh(f"repos/{repo}/collaborators/{github}", check=False).returncode == 0
                       or github.lower() in [i["invitee"]["login"].lower() for i in
                                             json.loads(gh(f"repos/{repo}/invitations").stdout)])
        invite = not classroom50 and not teacher and github and not invited
        if invite:
            steps.append(f"invite the student to read it after {held}" if held else "invite the student to read it")
        print(f"  {seat:4} {repo:44} {'ready' if not steps else ', '.join(steps)}")
        todo.append((key_name, seat, teacher, repo, github, key, pub, exists, attached, invite and not held))
    if not args.go:
        print("nothing changed; --go does it, and writes the repositories into seats.csv")
        return
    out = io.StringIO()
    w = csv.DictWriter(out, ["id", "name", "seat", "password", "username", "github", "key", "repo"],
                       lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    write_private(path, out.getvalue())
    keys.mkdir(parents=True, exist_ok=True)
    keys.chmod(0o700)
    for key_name, seat, teacher, repo, github, key, pub, exists, attached, invite in todo:
        if not key.is_file():
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"exam-seats {ex.name} {key_name}",
                            "-f", str(key)], check=True)
        if not exists:
            if classroom50:
                print(f"  {seat} {repo}: no repository, skipped (the student has not accepted the assignment)")
                continue
            gh("-X", "POST", f"repos/{ex.git['handout']}/generate", "-f", f"owner={org}",
               "-f", f"name={repo.split('/', 1)[1]}", "-F", "private=true")
            # Generation is asynchronous: wait for the handout's commit to land.
            for _ in range(30):
                if gh(f"repos/{repo}/commits?per_page=1", check=False).returncode == 0:
                    break
                time.sleep(2)
        if invite:
            # A student with a GitHub account can see what was received.
            gh("-X", "PUT", f"repos/{repo}/collaborators/{github}", "-f", "permission=pull")
        if not attached:
            gh("-X", "POST", f"repos/{repo}/keys", "-f", f"title=exam seats {ex.name} {seat}",
               "-f", f"key={pub.read_text().strip()}", "-F", "read_only=false")
        print(f"  {seat} {repo}: ready")
    print(f"seats.csv carries the repositories now; then: ./exam.py {ex.file} deploy")


# The bell: a snapshot, then every opened seat pushed to its repository, a Submit
# or not. Artem, 2026-10-21: "if there's uncommitted (unpushed) code at the bell
# (or, better yet, 10 minutes after it) it gets autosubmitted regardless." So work
# done after a Submit does not stay in the seat. The submitter answers "unchanged" when the snapshot is what the
# repository already holds, so a seat with nothing new gets no commit, and work
# after a Submit lands as a later commit with the Submit's still in the history.
# `exam.py collect` sends this to the host; `deploy` also writes it there as
# bell.sh, which the automatic bell runs (arm_bell). Arguments: the exam's
# directory under the home directory, then seats to ring for, all when none.
# Two bells at once wait for each other, and the second finds nothing new.
COLLECT = r"""set -euo pipefail
cd ~/"$1"
exec 9>bell.lock
flock 9
stamp=$(TZ=America/New_York date +%Y-%m-%d-%H%M%S)
mkdir -p "snapshots/$stamp"
cp -r work/. "snapshots/$stamp"/
echo "the bell, $(TZ=America/New_York date '+%Y-%m-%d %H:%M:%S'): the snapshot ~/$1/snapshots/$stamp"
TZ=America/New_York python3 - "$stamp" "${@:2}" <<'PY'
import csv, datetime, json, os, secrets, sys, time
stamp, only = sys.argv[1], set(sys.argv[2:])
seats = {}
for r in csv.DictReader(open("desk/seats.csv")):
    if (r.get("repo") or "").strip() and (r.get("key") or "").strip():
        seats.setdefault(r["seat"], (r["key"].strip(), r["name"], r["id"], r["repo"].strip(), (r.get("github") or "").strip()))
submitted = {}   # the student's last Submit that reached GitHub, by key
try:
    for line in open("desk/submissions.log"):
        try:
            s = json.loads(line)
        except ValueError:
            continue
        if s.get("ok") and s.get("reason") == "submit":
            submitted[s.get("key")] = s
except OSError:
    pass
# A seat nobody was let into holds the handout and nothing of the student's.
# Pushed, it would land on top of whatever they pushed from elsewhere, from a
# clone of their own.
try:
    taken = json.load(open("desk/taken.json"))
except (OSError, ValueError):
    taken = {}
bound = {r["seat"] for r in csv.DictReader(open("desk/seats.csv")) if r.get("id") in taken}
os.makedirs("desk/spool", exist_ok=True)
waiting, lines, tally = {}, {}, {"pushed": 0, "after": 0, "same": 0, "unopened": 0, "failed": 0}
at = f"{stamp[-6:-4]}:{stamp[-4:-2]}"
# A Submit's time, with its date when it was not the bell's day: seats are used on more than one.
def when(s):
    day, hm = s["at"][:10], s["at"][11:16]
    return hm if day == stamp[:10] else f"{day[5:7]}/{day[8:10]} {hm}"
for seat, (key, name, ident, repo, github) in sorted(seats.items(), key=lambda kv: int(kv[0][1:])):
    if only and seat not in only:
        continue
    s = submitted.get(key)
    case = f"submitted at {when(s)}" if s else "never submitted"
    if seat not in bound:
        lines[seat] = f"  {seat} {repo}: {case}; nobody opened the seat, so nothing pushed"
        tally["unopened"] += 1
        continue
    if not os.path.isdir(f"snapshots/{stamp}/{seat}/project"):
        lines[seat] = f"  {seat} {repo}: {case}; nothing in the snapshot"
        tally["failed"] += 1
        continue
    base = f"desk/spool/{datetime.datetime.now():%Y%m%d-%H%M%S}-{seat}-bell-{secrets.token_hex(3)}"
    req = {"id": ident, "name": name, "seat": seat, "key": key, "github": github, "repo": repo,
           "source": f"snapshots/{stamp}/{seat}/project", "reason": "bell", "at": at,
           "after": when(s) if s else None}
    json.dump(req, open(base + ".tmp", "w"))
    os.rename(base + ".tmp", base + ".req")
    waiting[base + ".done"] = (seat, repo, case, bool(s))
deadline = time.time() + 30 + 10 * len(waiting)
while waiting and time.time() < deadline:
    for done in list(waiting):
        if os.path.exists(done):
            seat, repo, case, after = waiting.pop(done)
            r = json.load(open(done))
            if r.get("ok") and r.get("unchanged"):
                what = "the bell snapshot is what the repository holds, so nothing new to push"
                tally["same"] += 1
            elif r.get("ok"):
                what = f"the bell snapshot pushed, commit {r['commit'][:10]}"
                tally["pushed"] += 1
                tally["after"] += after
            else:
                what = f"NOT pushed: {r.get('error')}"
                tally["failed"] += 1
            lines[seat] = f"  {seat} {repo}: {case}; {what}"
    time.sleep(0.5)
for seat, repo, case, after in waiting.values():
    lines[seat] = f"  {seat} {repo}: {case}; still queued: is the submitter up? (exam.py ... status)"
for seat in sorted(lines, key=lambda s: int(s[1:])):
    print(lines[seat])
print(f"the bell, {datetime.datetime.now():%Y-%m-%d %H:%M:%S}: {tally['pushed']} pushed ({tally['after']} after a submit), "
      f"{tally['same']} with nothing new, {tally['unopened']} not opened, {tally['failed']} NOT pushed, "
      f"{len(waiting)} still queued")
PY
"""


# The automatic bell: a transient systemd timer on the host, one per exam and always
# the same name, so arming it again replaces it and two never coexist. It runs
# bell.sh, the script above, as the host's user, and appends what it prints to
# bell.log in the exam's directory, which `status` reads. A transient timer does
# not outlive a reboot of the host; `status` then says it is not armed, and
# `exam.py bell` arms it again. Arguments: the exam's name, its directory, the
# time in New York (empty to disarm), then the seats to ring for, all when none.
ARM = r"""set -euo pipefail
name=$1 dir=$2 when=$3; shift 3
unit=exam-bell-$name
cd ~/"$dir" 2>/dev/null || { echo "  bell:      not deployed, so not armed"; exit 0; }
sudo -n systemctl stop "$unit.timer" >/dev/null 2>&1 || true
sudo -n systemctl reset-failed "$unit.timer" "$unit.service" >/dev/null 2>&1 || true
if [ -z "$when" ]; then echo "  bell:      not armed"; exit 0; fi
if systemctl is-active -q "$unit.service"; then
    echo "  bell:      ringing right now, so not armed again; arm it after: exam.py ... bell" >&2; exit 0
fi
[ -s bell.sh ] || { echo "  bell:      no bell.sh here, so not armed: exam.py ... deploy" >&2; exit 0; }
touch bell.log   # made by the user first: systemd opens it as root, and a file it made would be root's
sudo -n systemd-run --quiet --unit="$unit" --description="the automatic bell of $name" \
    --on-calendar="$when America/New_York" --timer-property=AccuracySec=1s \
    --uid="$(id -u)" --gid="$(id -g)" --setenv=HOME="$HOME" \
    --property=StandardOutput="append:$PWD/bell.log" --property=StandardError="append:$PWD/bell.log" \
    /bin/bash "$PWD/bell.sh" "$dir" "$@"
next=$(systemctl show --timestamp=unix -p NextElapseUSecRealtime --value "$unit.timer")
echo "  bell:      armed, $unit.timer, rings $(TZ=America/New_York date -d "$next" '+%Y-%m-%d %H:%M:%S') New York${*:+, for $*}"
"""


def arm_bell(ex, when=None, seats=(), off=False):
    """Arms the automatic bell for `when` (closes plus the grace by default), or
    disarms it: off, no git, no `closes`, or a time already past."""
    when = when or ex.bell_time()
    now = datetime.datetime.now(zoneinfo.ZoneInfo("America/New_York")).replace(tzinfo=None)
    if off or not when:
        why = "" if off else (" (no git: block)" if not ex.git else " (no closes:)" if not ex.closes() else " (bell_grace: off)")
        print(f"the automatic bell: none{why}")
        ex.run(ARM, ex.name, ex.remote, "")
    elif when <= now:
        print(f"the automatic bell: {when:%Y-%m-%d %H:%M} has passed, so it is not armed")
        ex.run(ARM, ex.name, ex.remote, "")
    else:
        ex.run(ARM, ex.name, ex.remote, f"{when:%Y-%m-%d %H:%M:%S}", *seats)


OWN_README = """# Your own work, read-only

Your repositories in {org} as they were on {date}, a folder each, named for
the assignment or the class. Nothing here is handed in, and nothing here can
be changed: copy what you need into this exam's own files.

So that the editor does not take these old projects for part of this one,
each `.java` file here is named `.java.txt`, and each `pom.xml` is
`pom.xml.txt`. They open, read and search like any other file.
"""

# What a seat's copy leaves out: history, build output and the editors' files,
# none of it the student's code. Build files and Java sources are renamed, so
# that the seat's Java extension neither imports an old project nor puts its
# classes beside the exam's: a Main.java in my-work/a3 would otherwise be
# compiled with the exam's own.
OWN_DROP = {".git", ".github", ".idea", ".vscode", ".settings", ".mvn", "target", "build", "out", "bin",
            ".classpath", ".project", ".classroom50.yaml", ".gitignore", ".DS_Store"}
OWN_RENAME = ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")


def cmd_own(ex, args):
    """Each student's own repositories, copied for their seat: state/own/<seat>/,
    shipped by deploy and mounted read-only by up."""
    if not ex.own:
        fail(f"{ex.file.name} has no own: block")
    path = ex.state("desk/seats.csv")
    if not path.is_file():
        fail(f"no seats yet: ./exam.py {ex.file} seats <export.csv>")
    rows = list(csv.DictReader(io.StringIO(path.read_text())))
    if rows and "github" not in rows[0]:
        fail(f"seats.csv has no GitHub handles yet: ./exam.py {ex.file} repos --go writes them")
    o = ex.own
    mine = set(ex.words + ex.ids)
    students = [r for r in rows if r["id"].upper() not in mine]
    # Each handle, the second accounts too, to its seat; a repository goes to the
    # longest handle its name ends with, so that -lee never takes -anna-lee's.
    seat_of = {}
    for r in students:
        if r.get("github"):
            for h in [r["github"]] + o["also"].get(r["github"].lower(), []):
                seat_of[h.lower()] = r["seat"]
    names = gh(f"orgs/{o['org']}/repos?per_page=100", "--paginate", "--jq", ".[].name").stdout.split()
    found = {r["seat"]: [] for r in students}
    for n in sorted(names):
        low = n.lower()
        if not low.startswith(o["prefix"].lower()):
            continue
        hits = [h for h in seat_of if low.endswith("-" + h) and len(low) > len(o["prefix"]) + len(h) + 1]
        if hits:
            h = max(hits, key=len)
            found[seat_of[h]].append((n, n[len(o["prefix"]):len(n) - len(h) - 1], h))
    print(f"{ex.name}: each student's repositories in {o['org']} beginning {o['prefix']}, "
          f"read-only in their seat as {o['folder']}/")
    for r in students:
        repos = found[r["seat"]]
        if not r.get("github"):
            print(f"  {r['seat']:4} {r['name']:24} no GitHub handle in seats.csv: nothing")
            continue
        print(f"  {r['seat']:4} {r['name']:24} {len(repos):2}: {' '.join(short for _, short, _ in repos)}")
    if not args.go:
        print("nothing copied; --go clones them into the state, and deploy ships them")
        return
    date = datetime.datetime.now(zoneinfo.ZoneInfo("America/New_York")).strftime("%A %-m/%-d, %-I:%M %p")
    root = ex.state("own")
    with tempfile.TemporaryDirectory() as tmp:
        for r in students:
            repos = found[r["seat"]]
            dest = root / r["seat"]
            shutil.rmtree(dest, ignore_errors=True)
            if not repos:
                continue
            dest.mkdir(parents=True)
            taken, files, size = set(), 0, 0
            for n, short, h in repos:
                folder = short if short not in taken else f"{short}-{h}"
                taken.add(folder)
                src = pathlib.Path(tmp) / n
                subprocess.run(["gh", "repo", "clone", f"{o['org']}/{n}", str(src), "--", "-q", "--depth", "1"],
                               check=True, capture_output=True)
                for f in sorted(src.rglob("*")):
                    rel = f.relative_to(src)
                    if any(part in OWN_DROP for part in rel.parts) or not f.is_file() or f.is_symlink():
                        continue
                    name = rel.name
                    if name.endswith(".java") or name in OWN_RENAME:
                        name += ".txt"
                    out = dest / folder / rel.parent / name
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(f, out)
                    files += 1
                    size += f.stat().st_size
            (dest / "README.md").write_text(OWN_README.format(org=o["org"], date=date))
            print(f"  {r['seat']:4} {len(taken)} folders, {files} files, {size // 1024} KB")
    print(f"copied into {root}; then ./exam.py {ex.file} deploy, and up mounts each in its seat")


def cmd_closing(ex, args):
    """Arms the closing, or disarms it, without an `up`: for an exam already up
    when its seats.yml changed, or deployed before there was a closing."""
    arm_down(ex, off=args.off)


def cmd_bell(ex, args):
    when = None
    if args.at:
        try:
            when = datetime.datetime.strptime(args.at, "%Y-%m-%d %H:%M")
        except ValueError:
            fail(f"--at {args.at!r} is not YYYY-MM-DD HH:MM, New York time")
    if not ex.git and not args.off:
        fail(f"{ex.file.name} has no git: block; the bell is collect, which needs one")
    arm_bell(ex, when, args.seat or (), args.off)


# The stop button, for when the room has to move on with seats still open: Artem,
# 2026-11-16: "can you design and implement a stop button on my end?" Its host
# side is stop.sh, which `deploy` ships beside bell.sh. It takes the request (desk/stop.req, written by
# the desk's Stop page) out of the way first, so the watcher below does not fire
# again; closes Submit this minute, as the desk already did; stops every seat
# container, three seconds' grace for the editor to save; then rings the bell,
# bell.sh, the hand-in, or takes a snapshot when the exam has no git; and writes
# desk/stop.done, which the desk's page waits for and shows. Arguments: the exam's
# directory under the home directory, and who asked, `desk` or `terminal`.
STOP_SH = r"""set -euo pipefail
dir=$1 by=${2:-terminal}
cd ~/"$dir"
name=${dir##*/}
exec 8>stop.lock
flock 8
if [ -f desk/stop.req ]; then
    mv -f desk/stop.req desk/stop.taken
    by=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("by", "desk"))' desk/stop.taken 2>/dev/null || echo desk)
fi
now=$(TZ=America/New_York date '+%Y-%m-%d %H:%M')
if [ ! -s desk/close.txt ] || [[ "$(cat desk/close.txt)" > "$now" ]]; then echo "$now" > desk/close.txt; fi
seats=$(docker ps --format '{{.Names}}' | grep -E "^$name-s[0-9]+$" | sort -V || true)
n=0
if [ -n "$seats" ]; then docker stop -t 3 $seats >/dev/null; n=$(wc -l <<<"$seats"); fi
stamp=$(TZ=America/New_York date '+%Y-%m-%d %H:%M:%S')
if [ -s bell.sh ]; then
    out=$(/bin/bash bell.sh "$dir" 2>&1 | tee -a bell.log)
    summary=$(tail -n 1 <<<"$out")
else
    snap=$(TZ=America/New_York date +%Y-%m-%d-%H%M%S)
    mkdir -p "snapshots/$snap" && cp -r work/. "snapshots/$snap"/
    out="the snapshot ~/$dir/snapshots/$snap"
    summary="no git, so no push: the files are in snapshots/$snap"
fi
python3 - "$stamp" "$by" "$n" "$summary" "$out" <<'PY'
import json, os, sys
stamp, by, n, summary, out = sys.argv[1:6]
json.dump({"at": stamp, "by": by, "seats": int(n), "summary": f"{n} seats stopped; {summary}",
           "lines": out.splitlines()}, open("desk/stop.done.tmp", "w"))
os.rename("desk/stop.done.tmp", "desk/stop.done")
PY
echo "stop, $stamp, by $by: $n seats stopped; $summary" | tee -a stop.log
"""

# The watcher: a transient systemd path unit on the host, one per exam and always
# the same name, so arming it again replaces it. It runs stop.sh as the host's user
# the moment desk/stop.req appears, which the desk's Stop page writes; `up` arms it,
# `down` takes it away, and `status` says whether it stands. Like the bell's timer
# it does not outlive a reboot; `up` after one arms it again. Arguments: the exam's
# name, its directory, and `on` or nothing.
ARM_STOP = r"""set -euo pipefail
name=$1 dir=$2 on=$3
unit=exam-stop-$name
cd ~/"$dir" 2>/dev/null || { echo "  stop:      not deployed, so no watcher"; exit 0; }
sudo -n systemctl stop "$unit.path" "$unit.service" >/dev/null 2>&1 || true
sudo -n systemctl reset-failed "$unit.path" "$unit.service" >/dev/null 2>&1 || true
if [ -z "$on" ]; then echo "  stop:      the desk's Stop button is off"; exit 0; fi
[ -s stop.sh ] || { echo "  stop:      no stop.sh here, so no watcher: exam.py ... deploy" >&2; exit 0; }
rm -f desk/stop.req
touch stop.log   # made by the user first: systemd opens it as root, and a file it made would be root's
sudo -n systemd-run --quiet --unit="$unit" --description="the stop button of $name" \
    --path-property=PathExists="$PWD/desk/stop.req" \
    --uid="$(id -u)" --gid="$(id -g)" --setenv=HOME="$HOME" \
    --property=StandardOutput="append:$PWD/stop.log" --property=StandardError="append:$PWD/stop.log" \
    /bin/bash "$PWD/stop.sh" "$dir" desk
echo "  stop:      the desk's Stop button is armed ($unit.path watches desk/stop.req)"
"""

STOP_RUN = r"""set -euo pipefail
cd ~/"$1" 2>/dev/null || { echo "not deployed: exam.py ... deploy" >&2; exit 1; }
[ -s stop.sh ] || { echo "no stop.sh here: exam.py ... deploy" >&2; exit 1; }
/bin/bash stop.sh "$1" terminal
"""


def arm_stop(ex, on):
    ex.run(ARM_STOP, ex.name, ex.remote, "on" if on else "")


def cmd_stop(ex, args):
    ex.run(STOP_RUN, ex.remote)
    print("Submit is closed and every seat is stopped; the seats' files are kept. `down` when the exam is over,\n"
          "or `up` to start the seats again, which puts close.txt back as seats.yml has it only with `deploy`.")


def cmd_collect(ex, args):
    if not ex.git:
        fail(f"{ex.file.name} has no git: block; `snapshot` is the hand-in")
    ex.run(COLLECT, ex.remote, *(args.seat or []))



# -- load: what the seats cost the host, measured during an exam ---------------
# To assess how many seats a host holds: a sampler on the host, timed like
# the bell: from ten minutes before `opens` to ten minutes after the bell, every
# few seconds, the host's CPU, load and memory and each container's CPU and
# memory, into ~/exam/<course>-<exam>/load/. `load --report` reads it back.

# Every 5 s: the host's CPU, memory and pressure, and each of the exam's
# containers read off its own cgroup: CPU, what its quota held back
# (throttled), pressure, memory, processes. Read directly rather than through
# `docker stats`, which takes a second or two a call and gives no throttling.
LOAD_EVERY = 5
LOAD_PY = r"""
import csv, datetime, json, os, subprocess, sys, time, zoneinfo
name, until, every = sys.argv[1], sys.argv[2], int(sys.argv[3])
NY = zoneinfo.ZoneInfo("America/New_York")   # the host's clock may be UTC; seats.yml is New York
nyNow = lambda: datetime.datetime.now(NY).replace(tzinfo=None)
end = datetime.datetime.strptime(until, "%Y-%m-%d %H:%M:%S")
os.makedirs("load", exist_ok=True)
def cpu():
    f = open("/proc/stat").readline().split()[1:]
    v = [int(x) for x in f]
    return sum(v), v[3] + v[4]          # total, idle + iowait
def mem():
    m = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":"); m[k] = int(v.split()[0]) // 1024
    return m
def some(path):
    # a pressure file's "some avg10": the share of the last ten seconds in which something waited
    try:
        return float(open(path).readline().split()[1].split("=")[1])
    except (OSError, IndexError, ValueError):
        return ""
def stat(path):
    try:
        return dict(line.split() for line in open(path))
    except OSError:
        return {}
def one(path):
    try:
        return int(open(path).read().split()[0])
    except (OSError, ValueError, IndexError):
        return 0
HOST = ["time", "cpu_busy_pct", "load1", "mem_total_mb", "mem_used_mb", "swap_used_mb", "bound", "cores",
        "cpu_some10", "mem_some10", "io_some10"]
SEATS = ["time", "container", "cpu_pct", "mem_mb", "pids", "throttled_ms", "throttled_periods",
         "cpu_some10", "mem_some10"]
def table(path, header):
    # A file from before these columns is kept beside, so no row is read under the wrong header.
    if os.path.exists(path) and os.path.getsize(path):
        with open(path) as f:
            if f.readline().strip() != ",".join(header):
                os.rename(path, path + "." + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    f = open(path, "a", newline="")
    w = csv.writer(f)
    if f.tell() == 0:
        w.writerow(header)
    return f, w
host, hw = table("load/host.csv", HOST)
seats, sw = table("load/seats.csv", SEATS)
def containers():
    out = subprocess.run(["docker", "ps", "--no-trunc", "--filter", f"name=^{name}-", "--format", "{{.ID}} {{.Names}}"],
                         capture_output=True, text=True).stdout
    return {n[len(name) + 1:]: f"/sys/fs/cgroup/system.slice/docker-{i}.scope" for i, n in
            (line.split() for line in out.splitlines() if line.strip())}
cg, seen, last = containers(), {}, 0.0
t0, i0 = cpu(); w0 = time.monotonic()
while nyNow() < end:
    time.sleep(every)
    if time.monotonic() - last > 60:          # a seat restarted is a new container
        cg, last = containers(), time.monotonic()
    t1, i1 = cpu(); busy = 100 * (1 - (i1 - i0) / max(t1 - t0, 1)); t0, i0 = t1, i1
    w1 = time.monotonic(); wall = max(w1 - w0, 1e-6); w0 = w1
    m = mem()
    try:
        bound = len(json.load(open("desk/taken.json")))
    except (OSError, ValueError):
        bound = 0
    now = nyNow().strftime("%Y-%m-%d %H:%M:%S")
    hw.writerow([now, f"{busy:.1f}", open("/proc/loadavg").read().split()[0], m["MemTotal"],
                 m["MemTotal"] - m["MemAvailable"], m["SwapTotal"] - m["SwapFree"], bound, os.cpu_count(),
                 some("/proc/pressure/cpu"), some("/proc/pressure/memory"), some("/proc/pressure/io")])
    for short, path in sorted(cg.items()):
        st = stat(f"{path}/cpu.stat")
        if not st:
            continue
        now_c = (int(st.get("usage_usec", 0)), int(st.get("throttled_usec", 0)), int(st.get("nr_throttled", 0)))
        before = seen.get(short); seen[short] = now_c
        if before is None:
            continue                          # a first reading has nothing to subtract from
        sw.writerow([now, short, f"{(now_c[0] - before[0]) / 1e4 / wall:.1f}",
                     f"{one(f'{path}/memory.current') / 1048576:.0f}", one(f"{path}/pids.current"),
                     f"{(now_c[1] - before[1]) / 1000:.0f}", now_c[2] - before[2],
                     some(f"{path}/cpu.pressure"), some(f"{path}/memory.pressure")])
    host.flush(); seats.flush()
"""

LOAD_ARM = r"""set -euo pipefail
name=$1 dir=$2 start=$3 until=$4 every=$5
unit=exam-load-$name
cd ~/"$dir" 2>/dev/null || { echo "  load:      not deployed, so not armed"; exit 0; }
sudo -n systemctl stop "$unit.timer" "$unit.service" >/dev/null 2>&1 || true
sudo -n systemctl reset-failed "$unit.timer" "$unit.service" >/dev/null 2>&1 || true
if [ -z "$until" ]; then echo "  load:      not armed"; exit 0; fi
cat > load.py
touch load.log   # made by the user first: systemd opens it as root, and a file it made would be root's
args=(--quiet --unit="$unit" --description="the load recorder of $name"
      --uid="$(id -u)" --gid="$(id -g)" --setenv=HOME="$HOME" --working-directory="$PWD"
      --property=StandardOutput="append:$PWD/load.log" --property=StandardError="append:$PWD/load.log")
if [ "$start" = now ]; then
    sudo -n systemd-run "${args[@]}" /usr/bin/python3 "$PWD/load.py" "$name" "$until" "$every"
    echo "  load:      recording now, every ${every}s, until $until New York, into ~/$dir/load/"
else
    sudo -n systemd-run "${args[@]}" --on-calendar="$start America/New_York" --timer-property=AccuracySec=1s \
        /usr/bin/python3 "$PWD/load.py" "$name" "$until" "$every"
    echo "  load:      armed, $unit.timer, records from $start to $until New York, every ${every}s"
fi
"""

LOAD_REPORT = r"""
import csv, datetime, statistics, sys
opens, closes = sys.argv[1], sys.argv[2]
P = lambda s: datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
try:
    host = list(csv.DictReader(open("load/host.csv"))); seats = list(csv.DictReader(open("load/seats.csv")))
except OSError:
    print("no load/ here yet: nothing recorded"); sys.exit(0)
if not host:
    print("load/host.csv is empty"); sys.exit(0)
o, c = (P(opens + ":00") if opens else P(host[0]["time"])), (P(closes + ":00") if closes else P(host[-1]["time"]))
cores = int(host[0]["cores"]); total = int(host[0]["mem_total_mb"])
before = [h for h in host if P(h["time"]) < o]
during = [h for h in host if o <= P(h["time"]) <= c]
print(f"recorded {host[0]['time']} to {host[-1]['time']}, {len(host)} samples; the exam window {o:%H:%M}-{c:%H:%M}")
if not during:
    print("  the recorder was not on in this window: no host figures")
else:
    print(f"host: {cores} cores, {total / 1024:.0f} GB")
    base = statistics.median(int(h["mem_used_mb"]) for h in before) if before else None
    if base is not None:
        print(f"  before it opened: {base / 1024:.1f} GB used, CPU {statistics.median(float(h['cpu_busy_pct']) for h in before):.0f}% busy")
    pk = max(during, key=lambda h: float(h["cpu_busy_pct"]))
    pm = max(during, key=lambda h: int(h["mem_used_mb"]))
    print(f"  CPU: peak {float(pk['cpu_busy_pct']):.0f}% busy at {pk['time'][11:]}, median {statistics.median(float(h['cpu_busy_pct']) for h in during):.0f}%; load1 peak {max(float(h['load1']) for h in during):.1f}")
    print(f"  memory: peak {int(pm['mem_used_mb']) / 1024:.1f} GB used at {pm['time'][11:]}; swap peak {max(int(h['swap_used_mb']) for h in during)} MB")
    print(f"  seats in use: {max(int(h['bound']) for h in host)} at most")
st = [r for r in seats if r["container"].startswith("s") and r["container"][1:].isdigit() and o <= P(r["time"]) <= c]
if not st:
    print("no seat samples in the window: the recorder was not on")
else:
    by = {}
    for r in st:
        by.setdefault(r["container"], []).append(r)
    used = {k: v for k, v in by.items() if max(float(r["mem_mb"]) for r in v) > 200}
    peaks = [max(float(r["mem_mb"]) for r in v) for v in used.values()]
    idle = [max(float(r["mem_mb"]) for r in v) for k, v in by.items() if k not in used]
    print(f"seats: {len(used)} used (over 200 MB at some point), {len(idle)} idle")
    if peaks:
        print(f"  memory per used seat: peak median {statistics.median(peaks):.0f} MB, largest {max(peaks):.0f} MB")
    t = {}
    for r in st:
        t.setdefault(r["time"], 0.0); t[r["time"]] += float(r["cpu_pct"]) / 100
    tp = max(t, key=t.get)
    print(f"  CPU of all seats together: peak {t[tp]:.1f} cores at {tp[11:]}, median {statistics.median(t.values()):.1f} cores")
    cpp = [max(float(r["cpu_pct"]) for r in v) / 100 for v in used.values()]
    if peaks and used:
        per_mem = statistics.median(peaks); per_cpu = t[tp] / len(used)
        room = total - (base or 0)
        print("what it says about scale (the same seats, the same exam):")
        print(f"  by memory: {room / 1024:.0f} GB free before it opened / {per_mem:.0f} MB a seat = about {int(room / per_mem)} seats")
        print(f"  by CPU at its busiest minute: {cores} cores / {per_cpu:.2f} cores a seat = about {int(cores / per_cpu)} seats opening at once")
        print(f"  one seat's CPU peak: median {statistics.median(cpp):.2f} cores, largest {max(cpp):.2f}")
    # Since 2026-11-21: what each seat's CPU quota held back, and how long its
    # processes waited for a CPU or for memory, as the cgroup counts them.
    if "throttled_ms" in st[0]:
        th = {k: sum(float(r["throttled_ms"] or 0) for r in v) for k, v in used.items()}
        hit = {k: sum(1 for r in v if float(r["throttled_ms"] or 0) > 0) for k, v in used.items()}
        worst = max(th, key=th.get) if th else None
        print("waiting, per used seat (cgroup counters):")
        if worst:
            print(f"  held back by the CPU quota: {sum(1 for v in th.values() if v)} of {len(th)} seats at some point;"
                  f" the most, {worst}, {th[worst] / 1000:.1f} s in {hit[worst]} samples")
        cs = [float(r["cpu_some10"]) for r in st if r["cpu_some10"] not in ("", None)]
        ms = [float(r["mem_some10"]) for r in st if r["mem_some10"] not in ("", None)]
        if cs:
            print(f"  waiting for a CPU (some avg10): median {statistics.median(cs):.1f}%, peak {max(cs):.1f}%")
        if ms:
            print(f"  waiting for memory (some avg10): median {statistics.median(ms):.1f}%, peak {max(ms):.1f}%")
    if "cpu_some10" in host[0]:
        hc = [float(h["cpu_some10"]) for h in during if h["cpu_some10"]]
        if hc:
            print(f"  the host waiting for a CPU (some avg10): median {statistics.median(hc):.1f}%, peak {max(hc):.1f}%")
# The typing probe's reports, when the exam had probe: true.
import json, os
if os.path.exists("desk/probe.jsonl"):
    reps = []
    for line in open("desk/probe.jsonl"):
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if o <= P(x["time"]) <= c:
            reps.append(x)
    print()
    print(f"typing (the probe): {len(reps)} reports in the window" + ("" if reps else "; nothing to read"))
    def q(v, f):
        v = sorted(v)
        return v[min(len(v) - 1, int(f * len(v)))] if v else 0
    by = {}
    for x in reps:
        by.setdefault(x["seat"], []).append(x)
    rows = []
    for seat in sorted(by, key=lambda k: int(k[1:]) if k[1:].isdigit() else 0):
        xs = by[seat]; r = [x["report"] for x in xs]
        keys = sum(int(y.get("keys") or 0) for y in r)
        worst = [w for y in r for w in (y.get("worst") or [])]
        durs = [w[0] for w in worst]
        over = lambda ms: sum(1 for d in durs if d >= ms)
        rtt = [v for y in r for v in (y.get("rtt") or []) if v >= 0]
        rts = [v for y in r for v in (y.get("rtt_seat") or []) if v >= 0]
        frames = sum(int(y.get("nframes") or 0) for y in r)
        mach = next((y["machine"] for y in r if y.get("machine")), {})
        rows.append((seat, keys, over(50), over(100), over(200), max(durs, default=0),
                     statistics.median([w[1] for w in worst]) if worst else 0,
                     statistics.median([w[3] for w in worst]) if worst else 0,
                     q(rtt, .5), q(rtt, .95), q(rts, .5), q(rts, .95), frames, xs[0]["addr"], mach))
    if rows:
        print("  per seat: keys typed; of them, how many took 50, 100, 200 ms or more from press to paint;")
        print("  the slowest; for the slow ones (16 ms+), the median wait before the page handled the key")
        print("  and after, drawing it; the round trip to the desk and to the seat, median and 95th; frames of 50 ms+")
        print(f"  {'seat':5} {'keys':>6} {'50+':>5} {'100+':>5} {'200+':>5} {'max':>6} {'wait':>5} {'draw':>5}"
              f" {'desk':>9} {'seat rtt':>9} {'frames':>6}  address")
        for (seat, keys, o50, o100, o200, mx, wait, draw, r50, r95, s50, s95, frames, addr, mach) in rows:
            print(f"  {seat:5} {keys:6} {o50:5} {o100:5} {o200:5} {mx:6} {wait:5.0f} {draw:5.0f}"
                  f" {r50:4}/{r95:<4} {s50:4}/{s95:<4} {frames:6}  {addr}")
        kinds = {}
        for row in rows:
            m_ = row[-1]
            k = (m_.get("cores"), m_.get("memory"), m_.get("screen"), m_.get("dpr"), m_.get("gpu"))
            kinds.setdefault(k, []).append(row[0])
        print("  the machines, as their browsers describe them (cores, memory GB, screen, scale, GPU):")
        for k, ss in kinds.items():
            print(f"    {', '.join(ss)}: {k[0]} cores, {k[1]} GB, {k[2]} at {k[3]}, {k[4]}")
        tk = sum(r_[1] for r_ in rows); t100 = sum(r_[3] for r_ in rows)
        print(f"  all seats: {tk} keys, {t100} of them 100 ms or more ({100 * t100 / max(tk, 1):.1f}%)")
        # Minute by minute, the room's slow keys beside the host's CPU: if they rise
        # together the server is in it; if the keys are slow while the host idles, it is not.
        mins = {}
        for x in reps:
            mm = x["time"][:16]; y = x["report"]
            a = mins.setdefault(mm, [0, 0, 0])
            a[0] += int(y.get("keys") or 0); a[1] += sum(1 for w in (y.get("worst") or []) if w[0] >= 100)
        hm = {}
        for h in host:
            hm.setdefault(h["time"][:16], []).append(float(h["cpu_busy_pct"]))
        tm = {}
        for r_ in st:
            tm.setdefault(r_["time"][:16], 0.0)
            tm[r_["time"][:16]] += float(r_.get("throttled_ms") or 0)
        print("  by minute: keys, of them 100 ms+, the host's CPU busy, all seats' throttled ms")
        for mm in sorted(mins):
            k_, s_ = mins[mm][0], mins[mm][1]
            if k_:
                cpu_ = statistics.mean(hm[mm]) if mm in hm else float("nan")
                print(f"    {mm[11:]}  {k_:5} {s_:4}  {cpu_:5.0f}%  {tm.get(mm, 0):7.0f}")
"""


def cmd_load(ex, args):
    if args.report:
        ex.run(f"set -euo pipefail\ncd ~/\"$1\"\npython3 - \"$2\" \"$3\" <<'PY'\n{LOAD_REPORT}\nPY\n",
               ex.remote, args.since or ex.cfg.get("opens") or "", ex.closes() or "")
        return
    every = args.every
    if args.off:
        ex.run(LOAD_ARM, ex.name, ex.remote, "", "", every)
        return
    if args.now:
        now = datetime.datetime.now(zoneinfo.ZoneInfo("America/New_York")).replace(tzinfo=None)
        record_load(ex, "now", now + datetime.timedelta(minutes=args.minutes or 5), every)
        return
    if not ex.cfg.get("opens") or not ex.closes():
        fail("load needs opens: and closes: in seats.yml, or --now")
    arm_load(ex, every)


def arm_load(ex, every, quiet_if_past=False):
    """The recorder, armed for the exam's window: ten minutes before opens to ten
    after the bell. `up` arms it too, and says nothing when the window is over."""
    now = datetime.datetime.now(zoneinfo.ZoneInfo("America/New_York")).replace(tzinfo=None)
    start_t = datetime.datetime.strptime(str(ex.cfg["opens"]), "%Y-%m-%d %H:%M") - datetime.timedelta(minutes=10)
    until = (ex.bell_time() or datetime.datetime.strptime(ex.closes(), "%Y-%m-%d %H:%M")) + datetime.timedelta(minutes=10)
    if until <= now:
        if quiet_if_past:
            print(f"  load:      not armed: the window ended {until:%Y-%m-%d %H:%M}; exam.py ... load --now records now")
            return
        fail(f"the window ends {until:%Y-%m-%d %H:%M}, which has passed; --now records from now")
    record_load(ex, f"{max(start_t, now + datetime.timedelta(minutes=1)):%Y-%m-%d %H:%M:%S}", until, every)


def record_load(ex, start, until, every):
    argv = ex.ssh_argv() + ["bash", "-s", "--"] + [shlex.quote(str(a)) if ex.ssh_argv() else str(a) for a in
                                                   (ex.name, ex.remote, start, f"{until:%Y-%m-%d %H:%M:%S}", every)]
    # The arm script reads load.py from its stdin after itself: one ssh, both texts.
    script = LOAD_ARM.replace("cat > load.py", "cat > load.py <<'LOADPY'\n" + LOAD_PY + "\nLOADPY")
    sys.stdout.flush()
    r = subprocess.run(argv, input=script, text=True)
    if r.returncode:
        fail("the load recorder was not armed")

# -- the command line ----------------------------------------------------------

# -- ls: every exam on a host -------------------------------------------------

LS = r"""set -uo pipefail
cd ~/"$1" || exit 1
running=$(docker ps --format '{{.Names}}')
for d in */; do
  n=${d%/}
  [ -d "$n/desk" ] || continue
  seats=$(printf '%s\n' "$running" | grep -cE "^$n-s[0-9]+$")
  desk=$(printf '%s\n' "$running" | grep -qx "$n-desk" && echo up || echo down)
  host=""
  [ -f "proxy/sites/$n.caddy" ] && host=$(sed -nE 's|^http://([^:]+):.*|\1|p' "proxy/sites/$n.caddy" | head -1)
  total=$(grep -c . "$n/passwords.txt" 2>/dev/null || echo 0)   # one password per seat
  bound=$(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))))" "$n/desk/taken.json" 2>/dev/null || echo 0)
  opens=$(cat "$n/desk/open.txt" 2>/dev/null); closes=$(cat "$n/desk/close.txt" 2>/dev/null)
  next=$(systemctl show --timestamp=unix -p NextElapseUSecRealtime --value "exam-bell-$n.timer" 2>/dev/null)
  bell=""
  [ -n "$next" ] && [ "$next" != "n/a" ] && bell=$(TZ=America/New_York date -d "$next" '+%Y-%m-%d %H:%M' 2>/dev/null)
  last=$(grep '^the bell' "$n/bell.log" 2>/dev/null | tail -1 | cut -c10-)
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$n" "$desk" "$seats" "$total" "$bound" "$host" "$opens" "$closes" "$bell" "$last"
done
"""


def paper_of(ex):
    """[(heading, body)] for each problem of an exam's paper: the comment at the
    top of each source file in its starter, the directory seats.yml names as
    starter: or, failing that, starter/ beside it. A file's first comment line
    is its heading, "Problem 1 of 4 --- a shelf of books", and a file whose
    first line does not say "problem" (Check.java, Lst.java) is not one; the rest is the body,
    as the seat had it."""
    where = ex.cfg.get("starter")
    src = ex.relative(where) if where and not re.match(r"^(https?://|git@|ssh://)", str(where)) \
        else ex.file.parent / "starter"
    if not src.is_dir():
        fail(f"no starter directory for the paper: {src} (a paper only in a handout repository is not read)")
    out = []
    for f in sorted(src.iterdir(), key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)]):
        if f.suffix not in (".java", ".c", ".h", ".py", ".arr") or not f.is_file():
            continue
        text = f.read_text()
        m = re.match(r"\s*/\*(.*?)\*/", text, re.S)
        lines = (m.group(1).strip("\n").split("\n") if m else
                 [re.sub(r"^\s*(//|#)\s?", "", l) for l in text.split("\n")[:next(
                     (i for i, l in enumerate(text.split("\n")) if not re.match(r"\s*(//|#)", l)), 0)]])
        lines = [l.rstrip() for l in lines]
        if not any(l.strip() for l in lines) or not re.search(r"\bproblem\b", lines[0], re.I):
            continue                      # Check.java, Lst.java: the course's, not a problem
        head = lines[0].strip()
        body = "\n".join(lines[1:]).strip("\n")
        sigs = signatures_of(src.parent / "solution" / f.name)
        words = ({nm for nm, _, _ in sigs}, {p for _, _, ps in sigs for p in ps},
                 {t for _, sg, _ in sigs for t in re.findall(r"\b[A-Z]\w+", sg)})
        md = markdown_of(body, words)
        if sigs:
            md += "\n\n```java\n" + "\n".join(sg for _, sg, _ in sigs) + "\n```"
        out.append((head, f.name, md, True))
    if not out and (src / "README.md").is_file():
        # A project's paper is its README, as some courses' midterms are: the problems
        # are its "The tasks" section, Markdown as the students read it.
        text = (src / "README.md").read_text()
        m = re.search(r"^## The tasks\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
        if m:
            body = re.sub(r"^(#+) ", lambda h: "#" + h.group(1) + " ", m.group(1).strip("\n"), flags=re.M)
            out.append(("The tasks", "README.md", body, True))
    if not out:
        fail(f"{src} has no file whose first comment line names a problem, nor a README with The tasks")
    return out


SIGNATURE = re.compile(r"^(?:static\s+)?((?:[A-Za-z][\w.]*(?:<[^>]*>)?(?:\[\])*\s+)+)([a-z]\w*)\(([^)]*)\)\s*\{", re.M)
KEYWORDS = ("switch", "while", "for", "do", "default", "record", "break", "return", "if", "else")
OPERATORS = ("||", "&&", "==", "!=", "<=", ">=", "->", "+=", "-=", "++", "--", "/", "%")
# a whole value in the prose, ticked before the words are: a quoted text, which
# on these papers is always a Java string; arithmetic, 185 / 60 or 1 + 3 + ...;
# the conditional's two marks, ? :
VALUES = re.compile(r'"[^"]*"'
                    r"|(?<![\w.])-?\d+(?: [-+*/%] -?\d+)+(?: \+ \.\.\.)?"
                    r"|\? :(?=[ .,;])")


def outside_ticks(text, pattern, wrap=lambda m: f"`{m.group(0)}`"):
    """pattern.sub on the parts of text not already in backticks."""
    parts = re.split(r"(`[^`]*`)", text)
    return "".join(pt if pt.startswith("`") else pattern.sub(wrap, pt) for pt in parts)


def signatures_of(solution_file):
    """[(name, 'int countSums(int n, int target)', [parameter names])] for the
    methods a solution file defines, main left out."""
    if not solution_file.is_file():
        return []
    out = []
    for m in SIGNATURE.finditer(solution_file.read_text()):
        result, name, params = m.group(1).strip(), m.group(2), m.group(3).strip()
        if name == "main":
            continue
        names = [x.split()[-1] for x in re.split(r",\s*(?![^<]*>)", params) if x.strip()]
        out.append((name, f"{result} {name}({params})", names))
    return out


def ticked(text, words):
    """A problem's plain prose as Markdown: code in backticks. Ticked are a
    call with its arguments, Lst.of(3, -2) or countBelow(0, ...); a dotted name,
    Lst.filter or Check.is; the problem's own functions and parameters, and i,
    j and k; a keyword where the prose means it, a while loop, no default; the
    // of a comment line; and an arrow, a comparison or an assignment with the
    words on either side of it, num=0, i <= n. Nothing already in backticks is
    touched."""
    text = re.sub(r"\bif / else if / else\b", "`if / else if / else`", text)
    text = outside_ticks(text, VALUES)
    out, i, n = [], 0, len(text)
    word = re.compile(r"[A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)*")
    fname, param, types, consts = words
    while i < n:
        if text[i] == "`":                                    # already code
            j = text.find("`", i + 1)
            j = n - 1 if j < 0 else j
            out.append(text[i:j + 1]); i = j + 1; continue
        m = word.match(text, i)
        if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            tok, j = m.group(0), m.end()
            nm = re.match(r"new\s+([A-Za-z_][\w.]*)\(", text[i:])
            if tok == "new" and nm:                          # new Random(42), as one span
                j = i + nm.end() - 1
            if j < n and text[j] == "(":                     # a call, to its matching paren
                depth, k = 0, j
                while k < n:
                    depth += {"(": 1, ")": -1}.get(text[k], 0)
                    k += 1
                    if depth == 0:
                        break
                out.append("`" + text[i:k].replace("`", "") + "`"); i = k; continue
            before = text[max(0, i - 6):i].lower()
            after = text[j:j + 8]
            opens = re.search(r"(^|[.:;]\s+)$", text[max(0, i - 3):i]) is not None
            if ("." in tok or tok in types or tok in consts or tok in ("i", "j", "k", "Lst", "Check", "main", "Link", "Empty", "true", "false")
                    # a function's name that is also a word, titles, is code where a sentence
                    # opens with it or it acts: titles takes; camelCase is code anywhere
                    or (tok in fname and (re.search(r"[a-z][A-Z0-9]", tok) or opens
                                          or re.search(r"\b(for|on|calls)\s+$", before)
                                          or re.match(r"\s+(takes|gives|says|calls|returns)\b", after)))
                    # a parameter: one letter, or a name that is not a plural noun (books)
                    or (tok in param and not ("'" in text[i - 1:i] + text[j:j + 1])
                        and ((len(tok) == 1 and tok not in "aAI") or (len(tok) > 1 and not tok.endswith("s"))))
                    or (tok == "rest" and before.endswith("on "))
                    or (tok in KEYWORDS and re.search(r"\b(a|an|the|each|no|one)\s+$", before))):
                out.append(f"`{tok}`"); i = j; continue
            out.append(tok); i = j; continue
        if text.startswith("//", i):
            out.append("`//`"); i += 2; continue
        op = next((o for o in OPERATORS if text.startswith(o, i)), None)
        if op and (i == 0 or text[i - 1] == " ") and (i + len(op) == n or text[i + len(op)] in " ,.;:"):
            out.append(f"`{op}`"); i += len(op); continue
        out.append(text[i]); i += 1
    return "".join(out)


def markdown_of(body, words):
    """The body, a paragraph at a time, words being (function names, parameter
    names, types): a paragraph that is a line of code, a record or a
    statement, becomes a java block; the rest is prose, ticked, and a run of
    two or more paragraphs that each open with one of the functions, unread
    takes ..., titles takes ..., is a list, an item a function.

    A comment written in Markdown already -- code in backticks, a list, a
    fenced block -- is the problem as the student read it, and is passed
    through as written. From 2026-12-06 every paper is (Artem: "It should be
    the rule going forward"); the guessing is for the plain papers before."""
    if re.search(r"`|^\s*[-*] |^\s*```", body, re.M):
        return textwrap.dedent(body).strip("\n")
    code = [p for p in re.split(r"\n\s*\n", body) if p.strip()
            and all(re.search(r"[;{}]\s*$", l) for l in p.split("\n") if l.strip())]
    # an enum's constants, SMALL and LARGE, are code in the prose too
    words = words + (set(re.findall(r"\b[A-Z][A-Z_]+\b", "\n".join(code))),)
    paras = []                                  # (kind, text): code, prose or item
    for para in re.split(r"\n\s*\n", body.strip("\n")):
        lines = para.split("\n")
        if para in code or all(re.search(r"[;{}]\s*$", l) for l in lines if l.strip()):
            paras.append(("code", "```java\n" + "\n".join(l.rstrip() for l in lines) + "\n```"))
            continue
        first = re.match(r"\s*(\w+)", para)
        kind = "item" if first and first.group(1) in words[0] else "prose"
        paras.append((kind, ticked(" ".join(l.strip() for l in lines), words)))
    # an item alone stays a paragraph
    for k, (kind, _) in enumerate(paras):
        if kind == "item" and not any(paras[j][0] == "item" for j in (k - 1, k + 1) if 0 <= j < len(paras)):
            paras[k] = ("prose", paras[k][1])
    def fill(text, first="", rest=""):
        # wrapped at 80, never inside a code span: its spaces are held fast
        held = re.sub(r"`[^`]*`", lambda m: m.group(0).replace(" ", "\0"), text)
        return textwrap.fill(held, 80, initial_indent=first, subsequent_indent=rest,
                             break_long_words=False, break_on_hyphens=False).replace("\0", " ")
    out = []
    for kind, text in paras:
        if kind == "code":
            out.append(text)
        elif kind == "item" and out and out[-1].startswith("- "):
            out[-1] += "\n" + fill(text, "- ", "  ")
        elif kind == "item":
            out.append(fill(text, "- ", "  "))
        else:
            out.append(fill(text))
    return "\n\n".join(out)


def cmd_problems(ex, args):
    """problems.md beside seats.yml: every problem of the paper, as the seats had
    it, and with --with the papers of other sittings of the same exam, each under
    its own heading. One file per exam, so its problems are listed in one place
    and not only across its starter's files (Artem, 2026-11-20). Prints it, and
    with --write writes it."""
    def section(e, level):
        lines = []
        for head, name, body, markdown in paper_of(e):
            lines += [f"{level} {head}", "", f"*`{name}`*", ""]
            lines += [body, ""] if markdown else ["```text", body, "```", ""]
        return lines
    title = ex.cfg["title"]
    # a sitting is named by its title and its day, since two can share a title
    day = lambda e: str(e.cfg.get("opens", ""))[:10]
    named = lambda e: f"{e.cfg['title']}, {day(e)}" if day(e) else e.cfg["title"]
    out = [f"# {named(ex)}: the problems", "",
           "Each problem as the paper gave it in `starter/`: the comment at the top of its",
           "file, with code in backticks and its functions' signatures, from `solution/`,",
           "after it; or for a project its README's tasks. Written by `exam.py seats.yml",
           "problems --write`. Not published: this directory is an answer key.", ""]
    out += section(ex, "##")
    handout = lambda e: (e.git or {}).get("handout")
    seen = {handout(ex): named(ex)} if handout(ex) else {}
    for other in args.with_ or []:
        o = Exam(other, args.host)
        rel = os.path.relpath(o.file.parent, ex.file.parent)
        has_own = (o.file.parent / "starter").is_dir() or (
            o.cfg.get("starter") and o.relative(o.cfg["starter"]).is_dir())
        if not has_own and handout(o) in seen:
            # a sitting from a handout repository already listed: the same paper
            out += [f"## {named(o)}", "", textwrap.fill(
                    f"*The same paper as {seen[handout(o)]}, from the same handout repository, "
                    f"`{handout(o)}`; its seats are `{rel}/seats.yml`.*", 80, break_long_words=False), ""]
            continue
        out += [f"## {named(o)}", "", textwrap.fill(
                f"*Its own paper, `{rel}/starter/`, beside `{rel}/seats.yml`.*", 80, break_long_words=False), ""]
        out += section(o, "###")
        if handout(o):
            seen.setdefault(handout(o), named(o))
    text = "\n".join(out).rstrip() + "\n"
    if args.write:
        (ex.file.parent / "problems.md").write_text(text)
        print(f"wrote {ex.file.parent / 'problems.md'}: {1 + len(args.with_ or [])} paper(s)")
    else:
        print(text, end="")


def cmd_name_seats(ex, args):
    """Each seat's folder in a local copy of the snapshots, named after its
    student: sN becomes "Name (sN)", the instructor's seat named for the first
    instructor's word, and a seat nobody was given keeps its number. Reads
    desk/seats.csv in this exam's state, the one the sitting ran under; run it on a copy made with the scp of the guide's step 18,
    before anything reads it. Shows the renames, and with --go makes them."""
    rows = list(csv.DictReader(open(ex.state("desk/seats.csv"))))
    who = {}
    for r in rows:
        who.setdefault(r["seat"], r["name"])
    root = pathlib.Path(args.dir).expanduser()
    if not root.is_dir():
        fail(f"no such directory: {root}")
    seats = sorted({d for d in root.rglob("s*") if d.is_dir() and re.fullmatch(r"s\d+", d.name)},
                   key=lambda d: (str(d.parent), int(d.name[1:])))
    if not seats:
        print(f"{root}: no seat folder named sN; nothing to rename")
        return
    for d in seats:
        name = who.get(d.name)
        if not name:
            print(f"  {d.relative_to(root)}: nobody's, kept")
            continue
        new = d.with_name(f"{name} ({d.name})")
        if new.exists():
            fail(f"{new} exists already")
        print(f"  {d.relative_to(root)} -> {new.name}")
        if args.go:
            d.rename(new)
    if not args.go:
        print("Nothing renamed; --go renames.")


def cmd_ls(host_name):
    """Every exam directory on the host, up ones first. Artem, 2026-10-22,
    after asking how to tell which seats were still up: "exam.py ls would be
    nice". It reads the host alone, so it needs no seats.yml."""
    hosts = read_hosts()
    name = host_name or hosts["default"]
    if name not in hosts["hosts"]:
        fail(f"no host {name!r} in hosts.yml")
    h = hosts["hosts"][name]
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", h["ssh"]] if h.get("ssh") else []
    r = subprocess.run(ssh + ["bash", "-s", "--", h["root"]], input=LS, text=True, capture_output=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        fail(f"could not read {name}")
    rows = [line.split("\t") for line in r.stdout.splitlines() if line.count("\t") == 9]
    up = [x for x in rows if x[1] == "up" or x[2] != "0"]
    down = [x for x in rows if x not in up]
    print(f"{name}: {len(up)} exam{'s' if len(up) != 1 else ''} up")
    for n, desk, seats, total, bound, host, opens, closes, bell, last in up:
        print(f"  {n}")
        print(f"      {seats} of {total} seats running, desk {desk}, {bound} opened"
              + (f"; serves {host}" if host else "; no hostname (another exam holds it, or none)"))
        print(f"      opens {opens or '-'}, closes {closes or '-'}; "
              + (f"bell {bell}" if bell else "no bell armed"))
        if last:
            print(f"      last bell {last}")
    if down:
        print(f"down, files kept: {', '.join(x[0] for x in down)}")


def main():
    # `ls` is about the host, not one exam, so it takes no seats.yml.
    argv = sys.argv[1:]
    if "ls" in argv[:3] and argv[-1] == "ls":
        host = argv[argv.index("--host") + 1] if "--host" in argv else None
        return cmd_ls(host)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 epilog="GUIDE.md is the runbook, step by step.")
    ap.add_argument("--host", help="a machine in hosts.yml other than its default")
    ap.add_argument("seats_yml", metavar="seats.yml")
    verbs = ap.add_subparsers(dest="verb", required=True, metavar="verb")
    v = verbs.add_parser("passwords"); v.add_argument("--new", action="store_true")
    v = verbs.add_parser("seats"); v.add_argument("export", nargs="?", help="a Brightspace Attempt Details export")
    v = verbs.add_parser("repos"); v.add_argument("--go", action="store_true")
    v = verbs.add_parser("own"); v.add_argument("--go", action="store_true")
    v = verbs.add_parser("token"); v.add_argument("--show", action="store_true")
    v = verbs.add_parser("header"); v.add_argument("--for", dest="for_", metavar="WORD")
    v.add_argument("--no-lockdown", action="store_true",
                   help="the quiz runs without LockDown this time, though seats.yml lists its domains")
    v.add_argument("--content", action="store_true",
                   help="a Content item's page instead of a quiz header, for homework: the seat and the files")
    v.add_argument("--tunnel", action="store_true",
                   help="the header with the tunnel's links, through Cloudflare: the fallback when the campus route fails")
    v = verbs.add_parser("links"); v.add_argument("--go", action="store_true")
    v = verbs.add_parser("dns"); v.add_argument("--delete", action="store_true")
    v.add_argument("--name", metavar="HOSTNAME", help="another record than the exam's own hostname")
    verbs.add_parser("deploy")
    verbs.add_parser("build")
    v = verbs.add_parser("up")
    v.add_argument("--desk", action="store_true", help="the desk alone, with the key it has; no seat touched")
    v.add_argument("--submitter", action="store_true", help="the submitter alone; no seat touched")
    verbs.add_parser("down")
    v = verbs.add_parser("snapshot"); v.add_argument("--every", type=int, metavar="SECONDS")
    v = verbs.add_parser("load", help="record the host's and the seats' load during the exam")
    v.add_argument("--every", type=int, default=LOAD_EVERY, metavar="SECONDS")
    v.add_argument("--now", action="store_true", help="record from now, for --minutes, instead of the exam's window")
    v.add_argument("--minutes", type=int, metavar="N", help="with --now: how long; 5 unless given")
    v.add_argument("--off", action="store_true", help="disarm it, or stop a recording")
    v.add_argument("--report", action="store_true", help="read what was recorded back")
    v.add_argument("--since", metavar="'YYYY-MM-DD HH:MM'", help="with --report: the window's start, instead of opens")
    v = verbs.add_parser("collect")
    v.add_argument("--seat", action="append", metavar="sN", help="ring for this seat only; once for each")
    v = verbs.add_parser("closing", help="arm the closing for closes plus down_after, or --off; up arms it too")
    v.add_argument("--off", action="store_true", help="disarm it")
    v = verbs.add_parser("bell")
    v.add_argument("--at", metavar="'YYYY-MM-DD HH:MM'", help="New York time, instead of closes plus bell_grace")
    v.add_argument("--seat", action="append", metavar="sN", help="ring for this seat only; once for each")
    v.add_argument("--off", action="store_true", help="disarm it")
    verbs.add_parser("stop", help="Submit closes this minute, every seat is stopped, the bell rings")
    verbs.add_parser("status")
    v = verbs.add_parser("check"); v.add_argument("--out", metavar="DIR")
    v = verbs.add_parser("name-seats", help="the snapshot copy's seat folders named after their students")
    v.add_argument("dir", help="the local copy of the snapshots, wherever student work is kept")
    v.add_argument("--go", action="store_true", help="rename; without it, show")
    v = verbs.add_parser("problems", help="problems.md beside seats.yml: the paper's problems in one file")
    v.add_argument("--with", dest="with_", nargs="*", metavar="SEATS_YML", help="other sittings' papers, each under its heading")
    v.add_argument("--write", action="store_true", help="write problems.md; without it, print it")
    args = ap.parse_args()
    ex = Exam(args.seats_yml, args.host)
    globals()["cmd_" + args.verb.replace("-", "_")](ex, args)


if __name__ == "__main__":
    main()
