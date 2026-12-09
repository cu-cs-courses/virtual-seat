# virtual-seat

One seat per student for a programming exam taken inside LockDown Browser, or
for a homework done from any browser. A seat is either an editor in the
browser, VS Code through code-server, or a terminal in the browser, ttyd
serving a tmux session; the image the exam names decides which. The seats run
in Docker on a machine of yours. They reach nothing on the network, the
student's browser reaches them through one hostname per course, and the files
a student writes stay on that machine, so the hand-in is a copy taken at the
bell rather than anything the student uploads. With a `git:` block, each
student's files also go to a repository of theirs on GitHub, from outside the
seat.

`exam.py` is the instructor's tool, and every verb's code is short and says
what it does. `desk.py` is the small web server that turns a student's own
Brightspace ID into their seat, logged in. `submit.py` pushes a seat's files
to GitHub. This file says what the parts are and why; `GUIDE.md` is the
runbook, step by step.

Some names inside the code are historical and stay as they are, since they
are what a running host already has: the tool is `exam.py`, the images are
`exam-ide-<image>`, `exam-desk` and `exam-submit`, and the host's timers are
`exam-bell-…`, `exam-down-…`, `exam-stop-…` and `exam-load-…`.

## Getting started

    git clone https://github.com/cu-cs-courses/virtual-seat
    cd virtual-seat
    cp hosts.example.yml hosts.yml        # then change every value
    ./exam.py examples/seats.yml --help

What it needs:

- **Here, where `exam.py` runs:** Python 3 with PyYAML, `ssh` to the host,
  and `git`. For a hand-in to GitHub, the GitHub CLI `gh`, logged in as
  someone who may create repositories in the handout's organization, and
  `ssh-keygen`. For `dns`, a Cloudflare API token in a file. For `check`,
  `nix-shell`, which fetches Chromium and Python's `websocket-client`. For
  `links`, [brightspace-cli](https://github.com/cu-cs-courses/brightspace-cli).
- **On the host:** Docker, `bash`, `python3`, `git`, `curl` and `flock`, and
  systemd with `sudo -n` allowed for `systemd-run` and `systemctl`, which the
  bell, the closing, the stop button and the load recorder use. A Cloudflare
  tunnel, `cloudflared`, running as a system service. For GPU seats, NVIDIA's
  container toolkit (section 5).
- **On Brightspace:** a quiz per exam that requires LockDown Browser and
  carries the seat's link in its header (`GUIDE.md` part C).

### The hosts file, and the three environment variables

What belongs to a machine rather than to an exam is the hosts file:
`hosts.yml` beside `exam.py`, or the file `$EXAM_HOSTS` names.
`hosts.example.yml` shows every key with a comment:

| key | what it is |
|---|---|
| `default` | the host `exam.py` uses unless it is given `--host NAME` |
| `zone` | the Cloudflare zone every exam hostname is under |
| `dns_token` | a file holding a Cloudflare API token that can edit DNS records in the zone |
| `hosts.NAME.ssh` | an ssh destination; empty for the machine `exam.py` runs on |
| `hosts.NAME.root` | the directory under the host user's home that holds every exam, `exam` |
| `hosts.NAME.port` | the port the shared proxy listens on, on `127.0.0.1`, where the tunnel sends every exam hostname |
| `hosts.NAME.tunnel` | the host's Cloudflare tunnel id; every host needs one |
| `hosts.NAME.ingress` | optional: the tunnel's rules on the host, read with `sudo -n` so that `dns` and `status` can say whether a hostname has one |
| `hosts.NAME.campus` | optional: `address`, the host's own address on the exam room's network, and `allow`, the range that route lets in (section 2) |

The environment variables:

- **`$EXAM_HOSTS`**, the hosts file, in place of `hosts.yml` beside `exam.py`.
- **`$EXAM_STATE`**, the local state directory, in place of `state/` beside
  `exam.py`.
- **`$EXAM_BRIGHTSPACE`**, brightspace-cli's `brightspace.py`. Without it,
  `exam.py` uses the first that exists of `../scripts/brightspace.py` and
  `../brightspace-cli/brightspace.py`, beside this directory, and otherwise
  `brightspace.py` on the `PATH`.

**The state holds student data and secrets.** An exam's state,
`state/<course>-<exam>/`, holds the seats' passwords, `seats.csv` with every
student's ID and name, the exam's token, the instructor's secret, the deploy
keys and the students' own work under `own/`. Keep it outside any repository,
with `$EXAM_STATE` pointing at it; `.gitignore` is a backstop, not the rule.
The same holds on the host for an exam's `desk/`, `work/` and `snapshots/`.

## 1. What a student does

1. In the room, the student opens LockDown Browser, logs in to Brightspace
   and starts the exam's quiz. LockDown allows Brightspace plus the domains
   listed on that quiz, and no other program. The list is the exam's
   `seats.yml`, under `lockdown:`, and `exam.py header` prints it; the
   course's exam hostname is the entry that matters, the rest are
   documentation sites.
2. The quiz's header holds one link, *open my seat*:
   `https://exam-101.example.org/desk/?id={OrgDefinedId}&t=<token>`.
   Brightspace fills in the student's own ID, so nobody types anything; the
   token is this exam's, and exists only in that header.
3. The desk checks the token, looks the ID up, logs in to that student's seat
   on their behalf, hands the browser the seat's session cookie and redirects
   to it.
4. The seat opens with the exam's starter, its README first, and the
   course's language underneath: for Java a **Run** link above `main` that
   runs the exam's checks, for C `make test` in a terminal. Files save as
   they are typed.
5. When the exam has a `git:` block, the quiz header's second link, *submit
   my files*, sends the seat's files to the student's own repository on
   GitHub, as often as they like. Nobody needs to know git. At the bell every
   seat's files are copied, and the copy of every seat that was opened is
   pushed wherever it differs from what the repository holds, so work done
   after a Submit lands too; without `git:`, the copy is the hand-in. The
   student submits the quiz, which has no questions: its Submit button alone
   releases LockDown Browser.

## 2. The parts, and where each one runs

    student's PC, LockDown Browser               examhost
    ┌───────────────────────────┐   https    ┌──────────────────────────────────────────────┐
    │ Brightspace quiz          │ ──► Cloudflare ──► cloudflared, the host's tunnel          │
    │   "open my seat" link     │      edge          (system service)                      │
    └───────────────────────────┘                    ▼ 127.0.0.1:8090                        │
                                              seats-proxy (Caddy), one per machine,          │
                                              routing by hostname:                           │
                                               exam-101… /desk/* ──► cs-101-m1-desk          │
                                                         /sN/*   ──► cs-101-m1-sN            │
                                               exam-102… /desk/* ──► cs-102-final-desk       │
                                                         /sN/*   ──► cs-102-final-sN         │
                                              each exam on its own internal network,         │
                                              no route out but its egress proxy, if any      │
                                              files: ~/exam/<course>-<exam>/work/sN/project  │
                                              hand-in: ~/exam/<course>-<exam>/snapshots/     │
                                             └──────────────────────────────────────────────┘

**The campus route.** When the host and the exam room share a network, a
student in the room does not need Cloudflare between them. So on a host with
`campus:` in the hosts file, every exam has a second hostname,
`exam-101-campus.example.org` for `exam-101.example.org`, an A record to the
host's address on that network, not proxied:

    student's PC, LockDown Browser ──── https, the room's network ───► examhost <address>:443
                                                                       seats-proxy, the same routes

The proxy listens there too, on the host's campus address, port 443, and
serves that hostname over HTTPS itself: a certificate from Let's Encrypt,
proved through Cloudflare's DNS, so the host need not be reachable from the
internet for the usual challenge. The DNS token is the one in `dns_token`,
which `up` writes to `~/exam/proxy/cloudflare.env`, readable by the host user
alone; the certificates are kept in the proxy's volume. The proxy is then
`exam-proxy`, Caddy built here with Cloudflare's DNS module (`images/proxy/`),
not the stock `caddy:2`; `build` makes it, and the first `up` on the host
replaces a proxy without it, every seat's connection dropping for a second and
coming back. The campus hostname's site has the same routes as the tunnel's,
and two rules before them: only addresses in `allow:` get in, anyone else
reading that the quiz has the other link; and the proxy sets
`CF-Connecting-IP`, the header the tunnel sets and the desk reads the
student's address from, to the address that connected, over anything the
browser sent, so the log and the one-computer rule work the same on both.

The quiz header's links are the campus hostname's. With `off_campus: true` in
seats.yml it carries the tunnel's too, *open my seat from off campus*, for a
student who is not on that network. LockDown's list carries both hostnames
always, so the tunnel's link can go into the header mid-exam if the campus
route fails (`header --tunnel`). The instructor's pages, the module of links
and a homework seat's page stay on the tunnel's hostname, which works from
anywhere. `campus: false` in seats.yml turns the route off; `status` checks
the campus record and, from the host, the certificate and the desk behind it.

**One file per exam.** The exam's `seats.yml` lives in the course's
repository beside the exam's key: its title, hostname, number of seats,
instructor's words, opening time, starter, seat README, image, resources,
the file the check opens, and the LockDown list. `examples/seats.yml` has
every key with a comment, and `examples/homework.yml` is a homework seat.
What belongs to a machine rather than an exam is the hosts file (above).

**The hostname and the tunnel.** One hostname per course, such as
`exam-101.example.org`, because LockDown Browser allows exact hostnames only:
every seat of an exam is a path under its course's hostname. Each is a
proxied CNAME to the host's Cloudflare tunnel, made and moved with `exam.py
dns` through the API, with the token in `dns_token`; nothing is done in the
Cloudflare dashboard. `cloudflared` runs on the host as a system service whose
configuration sends every exam hostname to `http://localhost:<port>` and
everything else to a 404. A hostname needs both the record and the rule;
`dns` and `status` say when the rule is missing, if the hosts file names the
configuration under `ingress:`.

**The proxy.** One Caddy container per machine, `seats-proxy`, the only
thing listening on the host, on `127.0.0.1:<port>` (and, with the campus
route, on the campus address's port 443). Its configuration is
`~/exam/proxy/`: a `Caddyfile` that imports one file per exam from `sites/`,
each written by that exam's `up` and removed by its `down`, and that answers
404 for a hostname with no exam. It refuses every internal Docker network on
the machine with a 403, since each is some exam's seats: a seat cannot reach
its own desk through it, nor a classmate's login, nor another exam's
hostname. It is on every exam's network and on the host's.

**The seats.** One container per student, `<course>-<exam>-s1` …, from the
image the exam's `image:` names (section 5): code-server with the course's
toolchain and extensions from Open VSX baked in, the extension gallery
switched off at run time, and the image's `settings.json` as the user
settings; or a terminal in the browser, ttyd on a tmux session with the
lab's tools. Each seat has its own password and its own copy of the starter,
bind-mounted from `~/exam/<course>-<exam>/work/sN/project/`, so the files
outlive the container. The seats sit on the exam's own network,
`<course>-<exam>-net`, which Docker creates as internal, with no route out:
nothing inside can reach an AI, GitHub, another exam's seats or anything
else.

**The egress proxy, when seats.yml has `egress:`.** A seat that needs a
library from Maven Central cannot fetch it on that network, so an exam may
name the hosts a seat may reach, and only those:

    egress:
      - repo.maven.apache.org
      - repo1.maven.org

`deploy` writes the list to `egress.txt` in the exam's directory on the host
and ships `images/egress/`; `build` makes `exam-egress`, a Squid on Alpine run
as its own unprivileged user, so every capability is dropped; `up` starts
`<course>-<exam>-egress` on the exam's outbound network, `<course>-<exam>-out`,
joins it to the seats' network under the name `egress`, and gives every seat
`HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY=localhost,127.0.0.1`. Maven, which
the Java extension runs to import a `pom.xml`, reads the same address from
`~/.m2/settings.xml`, baked into the Java image. The proxy passes a CONNECT on
port 443, or a plain request on 80 or 443, to a listed name, a leading dot
also passing its subdomains, and refuses everything else with 403: other
names, other ports, and any address given as numbers, which is never looked
up (`dstdomain -n` in `squid.conf`), so the desk, a classmate's seat and the
host stay out of reach through it. List hosts like Maven Central, which serve
what the exam needs, and never a shared CDN. Without `egress:` there is no
proxy and no variables; the Maven settings then name a host that does not
exist, so an import fails at once. `status` shows the proxy, what it passes
and how many requests it refused that day; `docker logs
<course>-<exam>-egress` has every request. Artem, 2026-10-18: *"We keep
hitting the network restriction on the seats. I think we should set up
network and an allow list for sites."*

**The desk** (`desk.py`, its own small container per exam,
`<course>-<exam>-desk`, on the exam's network). `GET /desk/?id=<ID>&t=<token>`
looks the ID up in `desk/seats.csv` (id, name, seat, password), POSTs the
seat's password to that seat's login on the student's behalf, sets the
`code-server-session` cookie for `/sN/` and redirects to
`/sN/?folder=/home/coder/project`; for a terminal seat it sets a cookie of
its own, `seat=<password>` for `/sN/`, which the proxy checks before adding
the seat's basic auth (section 5). It answers only the proxy: Caddy adds
`X-Desk-Key`, a secret made at every `up` and given to the two containers
alone, and a request without it, which can only come from inside the exam's
network, is refused with 403 and logged with the address it came from. Four
rules sit in front of the lookup:

- **This exam's link.** The link must carry this exam's token as `?t=…`, and
  the header `exam.py header` prints does. **The token applies to everyone,
  the instructor's word included**, and without one the desk opens nothing,
  which is also why `up` refuses to start without one. The link is different
  for every exam, so one remembered from a past exam opens nothing, and
  neither does the address without the token.
- **Opening time.** Before the time in `desk/open.txt` (`opens:` in
  seats.yml, New York time) a student is told when the exam opens and nothing
  else happens, so no seat can be bound from home the night before.
- **One computer per seat.** The first lookup for an ID records the client's
  address (`CF-Connecting-IP`) in `desk/taken.json`; a lookup from any other
  address is refused, *your seat was opened from another computer at 9:03;
  raise your hand*, and logged. A reload or a new tab from the same machine
  is fine. **Except with `bind: false`**, for homework (below): then the
  first address is still recorded, for the instructor's pages, and any other
  is let in and logged `ELSEWHERE` beside it.
- **The seat did not answer.** If the login fails the page says which seat
  is theirs and, for an editor seat, shows its password, so a manual login is
  still possible.

The instructor's words (`instructor:` in seats.yml) are exempt from the
opening time and the one-computer rule, never from the token, and never from
the instructor's secret (below): the instructor's link is a student's with
the word in place of the ID and the secret beside the token, and `exam.py
header --for WORD` prints it. The word is a label, your first name will do;
the secret is what opens. The instructor's Brightspace ID
(`instructor_ids:`) sits in the same seat, needs no secret, and is bound like
a student's, so the quiz's own link opens the instructor's seat, and a quiz
header that ever carried that ID for every student would let one browser in
and refuse the rest, and show the fault at once.

Every lookup is appended to `desk/desk.log` with the time, the address, the
ID and the outcome: `cookie`, `NO-COOKIE`, `UNKNOWN`, `EARLY`, `REFUSED`,
`ELSEWHERE`, `FILES`, `WRONG-TOKEN`, `NO-TOKEN-SET`, `NO-SECRET`,
`NOT-FROM-PROXY`, and the
`SUBMIT…` and instructor's pages' outcomes. `seats.csv`, `open.txt`,
`close.txt`, `bind.txt`, `token.txt` and `taken.json` are read on every
lookup, so editing them on the host is enough; nothing needs restarting.

**Homework seats: `bind: false`.** A homework seat is opened in the lab by
day and at home by night, so the one-computer rule does not fit: `deploy`
writes `desk/bind.txt` saying `off`, and the desk then lets a student's ID in
from any address. Every lookup still logs its address, one from an address
other than the first logs `ELSEWHERE` with the first beside it, and `status`
and the desk's log page show the first. Exams keep binding; `bind:` absent
means `true`. The desk's words change with it: a homework page says nothing
of LockDown or of raising a hand.

**The student's files, to take home.** `GET /desk/files?id=…&t=…`, behind the
same rules as the seat (the token, the list, the opening time, binding),
answers a zip of that student's own `project/`, named for the exam and the
minute, for a hand-in on Brightspace as for any assignment. It reads the
desk's read-only `work/` mount by a walk of its own, never git: every step is
opened with `O_NOFOLLOW` and by its parent directory's descriptor, so a
symbolic link in a seat, which could point at the desk's own files, is named
in the log and never followed; `..` is refused; FIFOs, sockets and devices
are skipped. Left out: `.git/`, what the seat's top `.gitignore` names (read
by the desk as data, in its common forms), and any file over 2 MB, the last
with its size in the log; at most 64 MB and 5,000 entries a zip. Logged as
`FILES` with the count, the bytes and what was left out. **It is there for
every exam, not only homework**, since it gives a student nothing their own
seat does not already show them.

**The same zip in an exam's header**, with `download: true` in seats.yml:
`header` puts *download my files* under the seat's link, as large, where a
git exam's *submit my files* was, and its off-campus twin beside the other,
with one line, *When you have finished, download your files and attach the
zip to the last question.* One way to hand in, then: the zip in the quiz.
With git a copy still goes to GitHub at the bell, which a line says, and
which is then the only way there, so `header` refuses a git exam whose bell
is off (`bell_grace: off`). Artem, 2026-12-06: *"We should replace that
Submit link with the Download my files link equal in size and style."* The
last question is a Written Response that takes attachments, so the files
reach Brightspace inside the quiz, under its IP restriction and LockDown.

**Submit, and the repositories.** An exam's `git:` block names the handout,
a template repository such as `your-org/cs-101-m1`, which is then also the
seats' starter, and where each student's repository comes from:
`repos: classroom50`, the ones Classroom 50 made when students accepted the
assignment, named by GitHub handle; or `repos: create`, which `exam.py repos`
makes from the handout, named by GitHub handle where the course's roster has
one and by the student's school username where it does not, so a course with
no GitHub at all works the same (a student with a handle is invited to read
theirs). Handles come from Classroom 50's roster, matched to Brightspace's by
name, or from a CSV `git: roster` names. Every seat is a git repository with
the handout as its first commit, so its Source Control panel shows what the
student changed; nothing in a seat can push. Submit does, from outside: the
desk writes a request into `desk/spool/`, and the **submitter** (`submit.py`,
one container per exam) commits the seat's files on top of the student's
repository and pushes with that repository's own **deploy key**, then writes
the receipt the desk shows and a line to `desk/submissions.log`. The commit's
author is the student, its committer "Exam seats". The commit's tree is the
seat's, so what is not in the seat is deleted, with three exceptions left as
the repository has them: `README.md`, when the seat's is the seat edition of
the exam text, and in Classroom 50 mode `.classroom50.yaml` and `.github/`,
Classroom 50's own, without which its workflow would vanish from the
student's repository on the first push. The seat's `.gitignore`, the
starter's, keeps a compiled program out, so a starter that compiles in place,
as a Maven project does into `target/`, carries one. The submitter reaches
the internet on the exam's outbound network, which only the egress proxy
shares, and it listens on nothing: no seat can reach it. A deploy key opens
one repository and cannot be reused on another, so the keys are one per
student per exam, made by `repos` into the state and deployed; a leaked key
opens one student's exam repository and nothing else. The organization must
allow deploy keys, and only its owners can add one. Submit is refused after
`closes:`.

**The bell pushes every opened seat, a Submit or not, and rings by itself.**
Artem, 2026-10-21: *"we need to change the seat design so that if there's
uncommitted (unpushed) code at the bell (or, better yet, 10 minutes after it)
it gets autosubmitted regardless."* The bell takes a snapshot and pushes
every seat that was opened, and the submitter answers "unchanged" where the
snapshot is what the repository already holds, so a seat with nothing new
gets no commit. **In an exam, work done after a student's Submit lands as a
later commit, and their Submit's commit stays in the history under it.** Each
commit says which it was: *The bell: seat s4 as it was at 11:00, after a
submit at 10:26*, or *…, never submitted*. A seat nobody opened is left
alone: it holds only the handout, and pushed it would land on top of anything
the student pushed from elsewhere.

The bell rings by itself `bell_grace` minutes after `closes` (10 unless
seats.yml says, `off` for none): a transient systemd timer on the host,
`exam-bell-<course>-<exam>.timer`, which runs `bell.sh` (the same script
`collect` sends, shipped by `deploy`) as the host's user and appends what it
prints to `bell.log` in the exam's directory. `deploy` and `up` arm it, and
arming again replaces it, so there are never two; `down` disarms it; a time
already past is not armed. `status` shows when it rings and what the last one
did. `collect` by hand still works, before or after it, and two bells find
each other's work done: the second pushes nothing new. A transient timer does
not outlive a reboot of the host: `status` then says *not armed*, and
`exam.py bell` arms it again.

**The closing** takes the exam down by itself `down_after` minutes after
`closes` (180 unless seats.yml says, `off` for none), after a last snapshot
of every seat: a transient systemd timer on the host,
`exam-down-<course>-<exam>.timer`, which runs `down.sh` (shipped by `deploy`:
the snapshot, then what `down` does, then the exam's bell, stop watcher and
load recorder off) and appends what it prints to `down.log`. `up` arms it,
`down` disarms it, a time already past is not armed, and `status` shows when
it runs or what the last one did. Like `down`, it keeps `work/`, `snapshots/`
and `desk/`. Artem, 2026-12-09: *"we probably need some setup that makes sure
a seat doesn't run for days after an exam finished."* `closing` arms it, or
`closing --off` disarms it, without an `up`; `down` by hand still works any
time before it. The instructor's Brightspace link leaves the module at the
next `links --go` only after a `down` run from `exam.py`, since the closing
cannot touch the local state.

**Every open seat at once.** Artem, 2026-10-20: *"it'd be good for me to
have a Submit all button somewhere handy so that i can check progress
whenever i want."* The desk's `/all`, behind the token, the instructor's word
and the instructor's secret, lists every seat with its repository, and its
button sends each seat opened that day, and the instructor's own, to GitHub;
the page then links each new commit. These pushes are reason `progress`,
committed as *"sent by the instructor"*: a student's receipt and `collect`
count only what the student pressed, so the bell still pushes whatever came
after. `/log`, behind the same rules, is the desk's record in a browser: the
opening and closing times, who is bound from where, the last twenty pushes
with their reasons, and the last forty lines of `desk.log`, newest first, the
token blanked. `/instructor` is the page that leads to them all, to the
instructor's own seat and to the repositories on GitHub, with a line on who
is bound and the latest push, and the stop button (section 11, `stop`).
`exam.py links --go` puts one link to it on Brightspace, in a module of the
course's Content hidden from students, *Exam seats*, through `brightspace.py
new-links --replace` (Artem, 2026-10-20: *"this should be a part of the
solution"*, and *"one item in the content that would lead to a page that
dispatches further"*). The module is the course's for every exam, holds one
link per exam whose state is here, and is made anew each time.

**For the quiz editor.** Artem, 2026-10-21: *"I'd like an easy to find spot
that i quickly reach to copy stuff from."* The instructor's page ends with a
box holding what the quiz editor needs, each block with a Copy button and a
read-only box to select by hand: the header for a quiz in LockDown and for one
without, the footer, and LockDown's allowed domains, with the warning when
they leave out the exam's hostname (without `lockdown:`, the plain header
alone; for homework, the Content item's page). `deploy` writes it as
`desk/quiz-editor.json`, mode 600 since the header carries the token, from
the same functions `header` prints from, so the two cannot disagree; a desk
without the file shows no box.

**The seats' code, read where it is.** Artem, 2026-10-21: *"a simple way for
me to inspect the code in seats without sending it to GitHub."* The desk's
`/code`, first on the instructor's page, lists every seat with the files that
differ from its handout, how many lines each gained and lost, and when the
seat was last saved. `/code?seat=sN` shows each changed file whole, numbered
as the editor numbers it, the student's lines tinted, with the diff from the
handout folded under it. Both pages fetch themselves again every 30 seconds
while the tab is shown, keeping the scroll and what is unfolded. The handout
is the seat's own first commit, which `up` made before anyone typed, so it is
exact per seat even if the starter is deployed again; and since `up` copies
the seat README over every seat's at each start, a `README.md` equal to the
one `deploy` last shipped (to the desk as `desk/seat-readme.md`) counts as
handed out too. It is read-only by construction: `up` mounts `work/` into the
desk read-only (`/desk/work`), git there only reads (`rev-list`, `ls-tree`,
`ls-files`, `cat-file`; never `status` or a diff against the files, which can
rewrite `.git/index`) and runs with `core.fsmonitor` off, so a seat's own
`.git/config` cannot make it run a command, a symbolic link is named and never
followed, and nothing is queued for the submitter. Build output the handout's
`.gitignore` names (`target/`) is left out; a file over 2 MB is named with its
size, and a page shows at most 256 KB of one file.

**The instructor's secret.** Every student's link carries the token, so an
instructor's word also wants `?k=…`, the instructor's secret, in
`desk/instructor.txt`, for everything it opens: the instructor's pages,
`/instructor`, `/all`, `/log`, `/code` and `/stop`, and the instructor's own
seat with its `/files` and `/submit`. A word without it is refused and logged
`NO-SECRET`. It is a random 20 characters, as the token is: `deploy` makes it
in the state the first time and carries it after, and `exam.py token`, making
a new token, drops it, so the next `deploy` makes a new one. Only the
instructor's links carry it, the ones `header --for` prints and the
Brightspace link `links` makes, which sits in a module hidden from students;
nobody types it. Artem, 2026-12-09: *"I actually see no reason for it not be
another random token refreshed every time. I never type it in manually."*
**A deploy that makes one says so, and the Brightspace link must then be made
again with `links --go`.** The secret never reaches the log: the desk blanks
`k=` in every line, and its pages ask the browser to send no Referer.

**Which repository mode.** Classroom 50 mode works only if every student has
accepted the assignment before the bell; a seat whose student has no
repository has nowhere to go. So `create` is the mode for seats: the
repository exists before anyone sits down, and a student does nothing but
accept a read invitation to see it afterwards. Classroom 50 mode fits work
the student keeps writing in their own repository, with write access and
Classroom 50's checks, and then only once `repos` without `--go` shows
everyone accepted. Never both for one handout: the two name the repositories
alike, so an accept after `create` meets a repository that is already there.

**The exam itself** is not in this repository. The starter and the seat
edition of its README live in the course's repository beside `seats.yml`
(`starter/`, `seat/README.md`); `deploy` carries them to the host, and `up`
copies the starter into each new seat and the seat README over its README.
The seat edition says *it saves as you type; what is in the seat at the end
is what gets marked*; a repository edition says *push as you go*. A
`starter:` may also be a git URL, cloned where `exam.py` runs, at deploy,
where the credentials are; with `git:` and no `starter:`, the handout itself
is cloned so.

**The Brightspace side** is a quiz: it requires LockDown Browser, allows the
domains above, runs for the period, carries the desk link in its **header**
and nowhere else, and has no questions, unless the zip is handed in to its
last one (`download: true`). A quiz with none can still be submitted, and its
Submit button is what releases the lock. The Description shows on the quiz's
summary page, before the attempt and outside the lock, so a link there would
open the seat from any browser; the header shows only inside the attempt,
which in this quiz means inside LockDown Browser. In the editor the header is
under *Timing & Display*, not the Description box at the top. **The header is
written in the editor by hand, never through the API**: Brightspace keeps
`{OrgDefinedId}` as a replace string only when the editor writes it, and
through the API stores the caller's own ID in its place, for every student.
The quiz is the lock; the exam happens on the other side of the link.
`GUIDE.md` part C has the steps, by hand or with brightspace-cli's
`bs-drive.py`.

**Two copies of the state.** An exam's passwords, `seats.csv` and token are
made where `exam.py` runs, in the state, and `deploy` carries them with the
code to the host's `~/exam/<course>-<exam>/`, where the seats' files, the
snapshots, the bindings and the desk's log live and are never deployed over.
Made here, the same token can be served from another host when the first is
gone (section 10). Never edit the deployed copy of the code. `exam.py` sends
every command through `bash -s`, whatever the host user's login shell, so no
argument may hold a backslash. The desk container keeps New York time (`TZ`
in `Dockerfile.desk`), and `snapshot` stamps in New York time too, so
`open.txt`, `desk.log` and the snapshots' names are local whatever the host's
clock; systemd's own logs are the host's.

### A student's own work, read-only in the seat (`own:`)

Students may want their own earlier work during an exam, and it is on
GitHub. A GitHub login inside LockDown wants a second factor on a phone that
is put away, and LockDown allows a whole site, which on `github.com` is every
public repository. So the repositories come to the seat instead:

```yaml
own:
  org: your-org
  prefix: cs-101-            # every repository whose name starts so
  folder: my-work            # what the seat shows; the default
  also:                      # a second GitHub account, by the first's handle
    student-handle: [student-second-handle]
```

`exam.py <seats.yml> own` lists, for each student in `seats.csv`, the
repositories in `org` that start with `prefix` and end with their handle (the
longest handle wins, so `-lee` never takes `-anna-lee`'s); `--go`
clones each through `gh` and copies it to `<state>/<course>-<exam>/own/<seat>/`,
a folder per repository named for its middle, `a7`, `jpa`, with a `README.md`
saying what it is. It needs the handles, so it runs after `repos --go`.
`deploy` ships `own/`; `up` mounts `own/sN` read-only at `<project>/my-work`
and adds `/my-work/` to the seat repository's `.git/info/exclude`.

**What makes it safe to hand to a seat.**
- *Read-only by the mount*: a write inside it fails with "Read-only file
  system".
- *Never handed in*: git in the seat ignores the folder, so a `git add -A`
  there takes the exam's files alone; on the host the folder is an empty
  mount point, so a snapshot, the bell and Submit never see its contents.
- *The student's own and nobody else's*: a seat gets the repositories of the
  student `seats.csv` puts in it, and the instructor's seat gets none.
- *Not part of the exam's project*: each `.java` is copied as `.java.txt` and
  each `pom.xml` (and Gradle file) gets `.txt` too, and history, build output
  and the editors' files are left out. A `pom.xml` under the workspace would
  have the Java extension import old projects, and an old `Main.java` would
  be compiled beside the exam's. `images/java/settings.json` colours
  `*.java.txt` as Java.

## 3. What keeps an exam honest

- **LockDown Browser's domain list.** The browser reaches Brightspace, the
  seat and the documentation sites the quiz allows, and no other program
  runs beside it.
- **The quiz is the lock.** A student is in LockDown from the moment the quiz
  starts until they submit it, and the seat's link is inside it, in the
  header, which shows only inside the attempt.
- **The token in the link, for everyone.** Knowing the desk's address is not
  enough; the address with the token is shown nowhere but the quiz's header,
  and it changes with every exam.
- **The opening time and the one-computer rule.** An ID cannot be used from
  home before the exam opens, nor from a second machine during it; both show
  in the room and in `desk.log`.
- **The seats have no network of their own.** Each exam's seats sit on an
  internal Docker network with no route out. With `egress:` a seat reaches
  the listed hosts and nothing else, through a proxy that refuses every other
  name, port and numeric address.
- **Who reaches the host's front door.** The tunnel's hostname reaches the
  desk, where the token, the ID and the one-computer rule decide. The campus
  hostname reaches the host's campus address on port 443, which the proxy
  answers only for the addresses in `allow:`.
- **The desk answers only the proxy, and the proxy refuses the seats.** A
  request without the proxy's secret header is refused and logged, so from a
  seat's terminal a student cannot ask the desk for a classmate's cookie, nor
  bind a classmate's ID to the wrong address, nor reach another exam's
  hostname. A seat's own login, code-server's page or a terminal seat's basic
  auth, asks for that seat's password.
- **One password per seat**, known to the desk and the instructor, shown to a
  student only when the automatic login fails.
- **The host itself is out of a seat's reach.** Docker's internal networks
  keep the host on the bridge, so `host/exam-seats-host-guard`, run at boot by
  `exam-seats-host-guard.service`, drops every NEW connection arriving on a
  Docker bridge (`br-+`, `docker0`), IPv4 and IPv6; nothing in the design
  needs one, and replies to the host's own connections still pass. Installed
  with `sudo install` to `/usr/local/sbin/` and `/etc/systemd/system/`, then
  `systemctl enable --now exam-seats-host-guard`; `systemctl stop` takes the
  rules out.
- **No privileges.** Every container drops every Linux capability, cannot
  gain one, and has a cap on processes (`--cap-drop ALL --security-opt
  no-new-privileges --pids-limit 256`); the shared proxy keeps
  `NET_BIND_SERVICE`.
- **The containers that reach the internet have no way in.** Neither the
  submitter nor the egress proxy publishes a port. The submitter listens on
  nothing and shares no network with the seats, and each of its keys opens
  one repository; the egress proxy shares the seats' network by design and
  passes only its list.
- **The snapshot is the record.** Timestamped copies of every seat, taken by
  the instructor, not uploaded by the student. With `git:`, Submit is the
  student's own act and the commit its receipt, and the bell's snapshot goes
  to the repository of every seat that was opened, as a later commit where it
  differs.
- **An instructor's word wants the instructor's secret**, for the
  instructor's pages and seat alike: a second random token, which only the
  instructor's links carry.

## 4. Files

In this repository:

| file | what it is |
|---|---|
| `exam.py` | the tool: every verb in section 11 |
| `hosts.example.yml` | the hosts file's shape, with invented values: copy it to `hosts.yml`, or point `$EXAM_HOSTS` at your copy |
| `examples/seats.yml`, `examples/homework.yml` | an exam's file with every key, and a homework seat's |
| `images/java/`, `images/c/`, `images/terminal/`, `images/gpu/` | a seat image each: `Dockerfile`, and `settings.json` for the two VS Code ones; Java's `maven-settings.xml` sends Maven through the egress proxy and `probe.js` is the typing probe; `terminal`'s `seat.json` says its kind, `seat.sh` what it runs, `nanorc`, `tmux.conf` and `bashrc` what a student gets; `gpu` is `terminal` with the CUDA toolkit, its `seat.json` saying `"gpu": true` and its other files links to `terminal`'s |
| `images/egress/` | the egress proxy's image: `Dockerfile`, `squid.conf` |
| `images/proxy/` | the shared proxy's image on a host with the campus route: Caddy with Cloudflare's DNS module |
| `Dockerfile.desk`, `desk.py` | the desk image and its program |
| `Dockerfile.submit`, `submit.py` | the submitter's image and its program: Submit's pushes, with git and ssh |
| `check-seat.py` | a headless browser doing what a student does, end to end; `exam.py check` runs it for a VS Code seat |
| `check-term.py` | the check for a terminal seat: the desk's link followed into the seat, `make test` typed over the terminal's websocket, the screen printed; `exam.py check` runs it |
| `host/exam-seats-host-guard`, `host/exam-seats-host-guard.service` | the firewall that keeps the seats off the host (section 3) |
| `GUIDE.md` | the runbook: setting up and running an exam, step by step |

Yours, kept outside this repository:

| file | what it is |
|---|---|
| `hosts.yml`, or `$EXAM_HOSTS` | the machines (above) |
| the tunnel's configuration | installed on the host as `/etc/cloudflared/config.yml`, or where `ingress:` says |
| `state/<course>-<exam>/`, or under `$EXAM_STATE` | `passwords.txt`, `desk/seats.csv`, `desk/token.txt`, `desk/instructor.txt`, `desk/link.json`, `keys/`, `own/`: made here, deployed |

On the host, `~/exam/` (the `root:` of the hosts file):

| path | what it is |
|---|---|
| `<course>-<exam>/ide/` | the desk and the image, as deployed |
| `<course>-<exam>/starter/`, `seat/README.md` | the exam's starter and seat README, as deployed |
| `<course>-<exam>/passwords.txt`, `desk/seats.csv`, `desk/token.txt`, `desk/instructor.txt`, `desk/quiz-editor.json` | the state, as deployed, mode 600 |
| `<course>-<exam>/desk/open.txt`, `desk/close.txt` | the opening time and the end of Submit, from `opens:` and `closes:` |
| `<course>-<exam>/desk/bind.txt` | `off` with `bind: false`: a seat opens from any address |
| `<course>-<exam>/egress.txt` | the hosts the egress proxy passes, from `egress:` |
| `<course>-<exam>/desk/taken.json`, `desk/desk.log` | the bindings and the log, written by the desk |
| `<course>-<exam>/keys/`, `git/`, `desk/spool/`, `desk/submissions.log` | with `git:`: the deploy keys, the submitter's clones, the requests, every push's result |
| `<course>-<exam>/bell.sh`, `bell.log`, `bell.lock` | with `git:`: the bell's script, which the host's timer `exam-bell-<course>-<exam>` runs; what each automatic bell printed; the lock that makes two bells wait for each other |
| `<course>-<exam>/down.sh`, `down.log` | the closing's script, which the timer `exam-down-<course>-<exam>` runs; what it printed |
| `<course>-<exam>/stop.sh`, `stop.log`, `desk/stop.req`, `desk/stop.done` | the stop button's script, its log, the desk's request and the result the desk shows |
| `<course>-<exam>/load/`, `load.py`, `load.log`, `desk/probe.jsonl` | the load recorder's samples, its script and log, and the typing probe's reports |
| `<course>-<exam>/own/sN/` | with `own:`: each student's own repositories, mounted read-only |
| `<course>-<exam>/work/sN/project/` | the seats' live files; student work |
| `<course>-<exam>/snapshots/<time>/sN/project/` | the copies; the last one is the hand-in |
| `proxy/Caddyfile`, `proxy/sites/<course>-<exam>.caddy` | the shared proxy's configuration, written by `up` and `down` |
| `proxy/cloudflare.env` | the DNS token the proxy proves campus certificates with, written by `up`, the host user's alone; the certificates are in the Docker volume `exam-proxy-data` |

Everything in the state, `desk/`, `own/`, `work/` and `snapshots/` names
students or holds their work, and stays out of every repository. A terminal
exam's site file under `proxy/sites/` carries the seats' passwords and is
mode 644, since the proxy, with no capabilities, reads it as anyone would;
the home directory above, the host user's at mode 750, is what keeps it in.

## 5. The seat images and their settings

An image is a directory under `images/`, named by `image:` in seats.yml and
built as `exam-ide-<name>`; a course that wants a different editor gets a
directory of its own. Its `settings.json` is copied in as the user settings
of every VS Code seat. The Java image's, line by line, most of them found by
`check-seat.py`:

| setting | why |
|---|---|
| `security.workspace.trust.enabled: false` | the folder opens in Restricted Mode otherwise, with no dialog; in that mode the Java extension runs without the debugger, so there is no Run link and no real error checking |
| `files.autoSave: afterDelay` | what is in the seat at the bell is what gets marked; nobody should lose work to a missing Ctrl+S |
| `workbench.startupEditor: readme` | the exam text opens first, as a rendered preview |
| `chat.disableAIFeatures: true`, `chat.commandCenter.enabled: false`, `workbench.secondarySideBar.defaultVisibility: hidden` | code-server's VS Code ships a chat panel open; it can reach nothing from a seat, and it still has no place on a no-AI exam |
| `java.jdt.ls.vmargs: -Xmx1G …` | the Java language server's heap, bounded |
| `java.server.launchMode: Standard`, `java.import.gradle.enabled: false` | the language server in full from the start; no Gradle import |
| `java.help.firstView: none`, `java.showBuildStatusOnStart.enabled: off`, the telemetry, tips, release-notes and walkthrough switches | nothing pops up on first open |
| `workbench.colorTheme: Default Dark Modern` | Artem, 2026-10-07 |
| `files.associations: *.java.txt → java` | a student's own earlier work (`own:`) is coloured as Java |
| `editor.minimap.enabled: false`, `breadcrumbs.enabled: false`, `editor.inlayHints.enabled: off`, `editor.semanticHighlighting.enabled: false`, `editor.occurrencesHighlight: off`, `editor.lightbulb.enabled: off` | a quieter editor: no minimap, no breadcrumbs, no grey parameter names in calls, no colouring from the language server over the plain syntax colours, no highlighting of the word under the cursor elsewhere, no lightbulb. Each costs the page work on every keystroke, which matters most on a slow PC. Suggestions stay as they were |
| `java.debug.settings.console: internalConsole` | Run's output goes to the Debug Console instead of a terminal; there each stack frame carries a link that opens the line on a plain click, where a terminal's links need Ctrl+click, which LockDown may not pass. The cost: no keyboard input to the program |
| `java.debug.settings.showToString: true` | the debugger writes this setting on the first Run, and any write under `java.*` makes the Java extension ask to reload; preset, nothing is written and nothing is asked |

Inside the Java image: code-server as the `coder` user, Temurin 25 at
`/opt/jdk`, and the extensions `redhat.java`, `vscjava.vscode-java-debug` and
`vscjava.vscode-java-test`. The Run link needs the first two; the third only
matters for JUnit. The Java extension is made to start when the seat opens,
not when the first `.java` file does, so the language server is ready sooner.
`~/.m2/settings.xml` sends Maven to `egress:3128`, the exam's egress proxy
when there is one (section 2). The language server takes a while to say
"Java: Ready" in the status bar; the Run link appears with it.

The C image (`images/c/README.md`): code-server on Debian 13 with gcc 14,
gdb, make and clangd, Open VSX's clangd extension, the settings above less
the Java ones, clangd pointed at the system's, and the terminal drawn in the
page. Its checks run as `make test` in a terminal.

The terminal image (`images/terminal/README.md`): no editor but nano.
Debian 13, so gcc 14.2, make 4.4, nano 8.4, entr 5.7 and tmux 3.5; ttyd, a
terminal in the browser, from the release's static binary pinned by the
checksum the release publishes, since Debian has no package; one tmux session
per seat, which every page load attaches to, so a reload or a dropped
connection loses nothing. nano reads the course's `nanorc`, copied into the
image; tmux has the mouse on and a status bar naming the three keys,
`Ctrl-b %`, `o` and `x`. **A seat's kind is `seat.json` in its image's
directory**, read by `exam.py`: `kind: terminal`, the port and the project
path; a VS Code image has none and is `code-server`. By the kind, `up` starts
the container (the password in `SEAT_PASSWORD`, which `seat.sh` gives ttyd as
basic auth, and `--init`, so the tmux server that outlives each terminal has
a parent that reaps), writes the proxy's route (a request carrying the desk's
cookie `seat=<password>` for `/sN/` is forwarded with the seat's
`Authorization` header added by the proxy, anything else gets a 403 saying
where the link is), tells the desk (`DESK_SEAT_KIND`, `DESK_SEAT_PORT`), and
`check` talks to the terminal over its websocket. The terminal and GPU images
build their user with the host's uid and gid, which `build` passes, so a
seat's files on the host are the host user's.

The GPU image (`images/gpu/README.md`): the terminal image with Debian's
`nvidia-cuda-toolkit` 12.4. Its `seat.json` adds `"gpu": true`, and `up` then
gives each seat `--device nvidia.com/gpu=all`: **the GPU reaches a seat
through CDI only**, the spec NVIDIA's `nvidia-cdi-refresh` keeps in
`/var/run/cdi/nvidia.yaml` on the host and Docker reads at every start, which
mounts the host's driver, `nvidia-smi` among it, and the device nodes.
Docker's own configuration is not touched: no `nvidia-ctk runtime
configure`, no `daemon.json`, no restart of the daemon, which every exam on
the machine runs on. `up` refuses to start a GPU exam when the spec does not
name the device. Its `nanorc`, `tmux.conf`, `bashrc` and `seat.sh` are links
to the terminal image's, which `deploy` ships as the files they name, so they
are written once. The browser tab says the exam's `title:` in either image,
through `SEAT_TITLE`.

After a change to an image: `exam.py <seats.yml> deploy`, `build`, `up`,
which recreates the containers; the seats' files survive, since they are on
the host.

## 6. Resources

Per seat, from `resources:` in seats.yml (by default `memory: 4000m, cpus: 4`
for `image: java` and `memory: 2000m, cpus: 2` otherwise): **the CPUs as
time** (`--cpus`, a quota, not pinning), **the memory as a hard cap**, with
Docker's default of as much again in swap, at most 256 processes, and
`--restart unless-stopped` so a reboot brings the seat back with its files.
The desk and the proxy are capped at 256 processes too and use tens of
megabytes.

What a seat uses, for sizing a host:

- **A Java seat:** code-server about 300 MB, the Java language server about
  600 MB, a student's own run 50–100 MB; about 940 MB and 100 processes after
  a Run, more as the editor and the language server grow over an hour's use,
  which is why the default cap is 4000m. The 4 CPUs are a ceiling, not a
  reservation: the language server's start is bursts of many threads, wanting
  more than a core for 20–40 s, and the quota is counted per 100 ms.
- **A C seat:** about 460 MB and 95 processes with clangd up.
- **A terminal seat:** about 9 MB and 4 processes with tmux up; `{ memory:
  512m, cpus: 1 }` is plenty.
- **A GPU seat:** the same as a terminal seat, with `{ memory: 2000m, cpus:
  2 }` for nvcc's sake. A CUDA process holds about 260 MiB of GPU memory
  before it allocates anything. GPU memory is shared by the seats as their
  programs ask; `status` shows the GPU's memory and load and every process on
  it by seat.

The one moment to watch is the start, when every language server starts at
once: a burst of compilation the host should absorb with threads to spare.
Above a seat's memory cap, the kernel kills the biggest process in the seat,
which is the language server, and the extension restarts it; the editor and
the files are unaffected.

A seat's disk use is watched rather than capped, since a bind mount cannot
carry a quota: `status` prints each seat's `work/` size and colours one past
1 GB red; section 9 says what to do.

### The load recorder and the typing probe

**Why both.** In code-server a keystroke is drawn in the browser and waits
for nothing on the server, while what follows it (a suggestion, a squiggle,
the colouring, an indent) comes back from the seat's language server. So when
a room says the editor is slow, the question is where the time goes, and it
takes a measurement on each side.

**The recorder, `load`.** A timer on the host, which `up` arms for the exam's
window (ten minutes before `opens` to ten after the bell, or after `closes`
without one). Every 5 s it writes `load/host.csv`, the host's CPU, memory,
swap and the kernel's pressure figures (how much of the last ten seconds
something waited for a CPU, for memory, for the disk), and `load/seats.csv`,
each of the exam's containers read off its own cgroup: its CPU, its memory and
processes, **how much its CPU quota held back** (`throttled_ms`) and its own
pressure. `load --report` reads both back, with what they say about how many
seats the host holds.

**The probe, `probe: true` in seats.yml.** `images/java/probe.js`, a script
beside the workbench's own, which the page's CSP admits as `'self'`. Five
seconds after the page loads it asks `/desk/probe` once, and does nothing
more unless the desk answers 204, which it does only when seats.yml says
`probe: true` and the browser carries the seat's probe cookie: the seat and a
MAC of it under the seat's password, set by the desk beside code-server's
session cookie, so a page cannot report for another seat and a restarted desk
still knows it. Then, every 30 s, it sends what it measured:

- every key pressed, counted, and, from Chrome's Event Timing API, each
  keystroke that took 16 ms or more from the press to the next paint, split
  into the wait before the page handled it (its main thread busy), the
  handling, and the drawing after it (layout, paint, the compositor and the
  GPU or its absence). A key not reported took under 16 ms;
- every frame of 50 ms or more (Long Animation Frames);
- the round trip to the desk, and to the seat's own code-server
  (`/sN/healthz`), which also waits when the seat's quota is spent, every
  15 s;
- once, the machine as the browser describes it: cores, memory, screen and
  scale, and the GPU renderer, where *SwiftShader* or *Basic Render Driver*
  means the page is drawn in software.

Timings only: no key, no text and nothing typed leaves the page. The desk
appends each report to `desk/probe.jsonl` with the time, the seat and the
address, and `load --report` adds a table per seat (keys, how many took 50,
100 and 200 ms or more, the slowest, the wait and the drawing, both round
trips, the long frames, the address), the machines grouped as they describe
themselves, and the room minute by minute: its slow keys beside the host's
CPU and the seats' throttling. If the keys are slow while the host idles, the
time is in the PC; if they rise and fall with the host, it is the server's.
Without `probe: true` the desk answers 404, as it does for any page it does
not have, and the script stops at its one question.

## 7. Running an exam

`GUIDE.md` is the runbook, step by step: a new course's hostname, the exam's
files, the state, the seats, the Brightspace quiz and its header, the night
before, the morning's go/no-go, the bell, the marking, and a trial run to do
first. This file keeps the reasons: section 2 for the parts and the header's
trap, 3 for what keeps it honest, 8 and 9 for the day itself.

## 8. Helping a student

| the student says | what happened | what to do |
|---|---|---|
| "the exam opens at 08:55" | the desk's clock, before `open.txt` | nothing; or edit `desk/open.txt` on the host, which is read live (and `opens:`, for the next deploy) |
| "your seat was opened from another computer" | their ID was used from another address first; `desk.log` has when and from where | if it is innocent (a changed machine), delete their key from `desk/taken.json` on the host and have them reload; if not, you have the time and the address |
| "is not on the list" | the ID is not in `seats.csv` | add a line (id, name, a free seat, its password from `passwords.txt`) to the host's `desk/seats.csv`, read live, and to the state's, or the next deploy takes it away |
| "that link is not this exam's" | the link's token is not the one deployed | `status` says whether the host's token is the local one; re-paste `header`'s link, or `deploy` |
| "the desk is not set up" | no token on the host | `token`, `deploy` |
| "the submission did not reach" its repository | the push failed; the page says why | `status`'s submit line, and `docker logs <course>-<exam>-submit` on the host; a missing deploy key is `repos --go` and `deploy`. The files are safe in the seat, and the bell pushes them |
| "your seat is sN but it did not answer" | the login to that seat failed | `docker restart <course>-<exam>-sN` on the host; for an editor seat the page shows the password for a manual login meanwhile |
| the editor is open but nothing runs | the language server is still starting, or the file is not a `.java` | wait for "Java: Ready" in the status bar |
| LockDown will not open the link | the domain is not on the quiz's list, or the link is not in the quiz header | the LockDown tab of the quiz; the list `header` prints |
| "an instructor's link without the instructor's secret" (you, not a student) | the link has your word and not the secret: one pasted before a `deploy` made the secret, or before a new token | open the page from the Brightspace link, after `links --go`; or `header --for WORD` |

## 9. When something breaks

| symptom | likely cause | what to do |
|---|---|---|
| the hostname answers 502 | nothing on the proxy's port on the machine the record points at | `status`; `up` |
| the hostname answers 404 "No exam at this address" | the proxy has no routes for it | `up` for that exam; `status` lists the exams up |
| the hostname answers 530 or times out | the tunnel is down, or has no rule for it | `sudo systemctl restart cloudflared` on the host, then `journalctl -u cloudflared` for "Registered tunnel connection"; `status` says whether the rule is there |
| the campus hostname has no good certificate | the proxy has not yet proved it through DNS | `docker logs seats-proxy` on the host; `status` checks it again |
| one seat is slow or its language server keeps restarting | at the memory cap | `docker update --memory 5000m --memory-swap 6000m <course>-<exam>-sN` on the host; the files are unaffected |
| a seat's disk is red in `status` | something in the seat is writing without end | `docker restart <course>-<exam>-sN`; the files stay; look at what grew before deleting anything |
| a seat is gone | the container stopped | `docker restart <course>-<exam>-sN`; the files are on the host |
| the host is unreachable | | another host (section 10) |
| the desk logs `NO-COOKIE` for everyone | the seats are not answering the desk on the exam's network | `docker ps`; `up` again; the password page still lets students into an editor seat by hand |
| the desk logs `NOT-FROM-PROXY` | something on the exam's network called the desk directly | refused already; `docker network inspect <course>-<exam>-net` says whose address it was |
| `up` says the proxy refused its configuration | a site file is malformed | it prints Caddy's own complaint; `~/exam/proxy/sites/` on the host |
| a GPU exam's `up` says *no CDI device nvidia.com/gpu=all*, or a GPU seat will not start: *unresolvable CDI devices* | the CDI spec, `/var/run/cdi/nvidia.yaml`, is missing: `/var/run` is emptied at boot and `nvidia-cdi-refresh.service` writes it again, unless it failed | `sudo systemctl start nvidia-cdi-refresh.service` on the host, then `nvidia-ctk cdi list` names `nvidia.com/gpu=all`; then `up`. `journalctl -u nvidia-cdi-refresh` says why it failed. Never `nvidia-ctk runtime configure` and never a Docker restart: every exam runs on that daemon |
| after a driver update on the host, a GPU seat will not start, or `make test` fails with *libcuda.so…: no such file* | the spec names the old driver's files | the same: `nvidia-cdi-refresh.path` regenerates it when the kernel's modules change, and a reboot after a driver update does it too. Then `up`, which recreates the seats with the new spec; their files stay |
| a GPU seat's program says *out of memory*, or everyone's is slow | one seat holds most of the GPU | `status`, its `on it:` line, names the seat and the process; `docker restart <course>-<exam>-sN` ends it, and the files stay |

## 10. Fallbacks

**Another host.** The state is made where `exam.py` runs, so any host in the
hosts file can serve the same exam with the same token: `./exam.py --host
NAME $Y deploy`, `build` and `up`, then `./exam.py --host NAME $Y dns`, which
moves the record to that host's tunnel (its tunnel needs a rule for the
hostname), and `curl` the desk until it answers 302, since the edge follows a
record change in a few seconds to a minute. Back: `./exam.py $Y dns`. Seats
bound on one host are not bound on the other; `taken.json` is per host, and
so are the seats' files.

**No seats at all.** The repository edition: the starter as an assignment
students accept and clone, in the lab's own IDE, pushing as they go. No
LockDown in that case.

## 11. The tools

**`exam.py [--host NAME] ls`** needs no seats.yml: every exam directory on
the host, the ones up first, each with how many of its seats are running,
whether its desk is up and how many seats were opened, the hostname it
serves, its window and its bell; then the ones down, whose files are kept.
Artem, 2026-10-22: *"exam.py ls would be nice"*.

**`exam.py [--host NAME] <seats.yml> <verb>`**:

- **`passwords [--new]`**: one per seat, eight letters and digits, into
  `<state>/<course>-<exam>/passwords.txt`, mode 600; never over an existing
  file without `--new`, after which `seats` must run again.
- **`seats [export.csv]`**: `desk/seats.csv` from a Brightspace Attempt
  Details export (its `Org Defined ID`, `LastName`, `FirstName` and
  `Username` columns): students by last name in s1 …, then the instructor's
  seat under each of `instructor:` and `instructor_ids:`; without an export,
  the instructor alone, in s1.
- **`repos [--go]`**: with `git:`, each student's GitHub handle from the
  roster, matched by name, and their repository's name; a deploy key each,
  into the state; the repository checked (Classroom 50) or created from the
  handout (create, with a read invitation for a student who has a handle,
  held until `closes` with `invite: after-closes`); the key attached. Bare,
  it prints what it would do; `--go` does it and writes `username`, `github`,
  `key` and `repo` into `seats.csv`. In Classroom 50 mode a student who
  accepts after the setup is added by `repos --go` then `deploy`, even during
  the exam: `deploy` empties `keys/` rather than replacing it, so the running
  submitter sees the new key, and no `up` is needed.
- **`own [--go]`**: with `own:`, each student's own repositories, listed;
  `--go` copies them into the state for `deploy` (section 2).
- **`token [--show]`**: a new 20-character token, or the current one; with a
  literal `token:` in seats.yml, that one. A new token drops the instructor's
  secret, which the next `deploy` makes anew.
- **`header [--for WORD] [--content] [--tunnel] [--no-lockdown]`**: the quiz
  header with the link, `{OrgDefinedId}` and the token, the footer with
  `references:`, and the LockDown list, with a warning for a reference
  LockDown will not open and an allowed site nothing links. `--for` prints
  one instructor word's links instead: the seat, on campus and through
  Cloudflare, the seat's files as a zip (`/files`), and the instructor's
  pages (`/instructor`, `/code`, `/log`, and `/all` with git), with the
  instructor's secret once `deploy` has made it. **`--content`**, for
  homework (no `lockdown:`, no `git:`), prints a page for a Content item
  instead: *open my seat* and *download my files*, both with
  `{OrgDefinedId}`, to be written in the editor by hand, never through the
  API. `--tunnel` prints the header with the tunnel's links, the fallback
  when the campus route fails; `--no-lockdown` the header for a sitting
  without LockDown, though `lockdown:` lists its domains.
- **`links [--go]`**: the instructor's page on Brightspace, one link per exam
  in the course's hidden *Exam seats* module, through brightspace-cli; bare,
  what it would make.
- **`dns [--delete] [--name HOSTNAME]`**: the hostname as a proxied CNAME to
  the host's tunnel, made or moved and read back, and whether the tunnel has a
  rule for it, and with the campus route the campus hostname's A record; or
  removed. `--name` works on another record.
- **`deploy`**: tar over ssh to `~/exam/<course>-<exam>/`: the desk and the
  image's directory as `ide/`, the starter, the seat README, the state,
  `open.txt` and `close.txt` from `opens:` and `closes:`, and the bell's, the
  closing's and the stop button's scripts; the seats' files, the snapshots,
  the bindings and the log are never touched. Run it before `build`, which
  builds from what it shipped.
- **`build`**: `exam-ide-<image>` and `exam-desk` on the host;
  `exam-submit` with `git:`, `exam-egress` with `egress:`, `exam-proxy` on a
  host with the campus route.
- **`up`**: refuses without a token; the exam's network, one container per
  seat (the starter copied in if the seat is new, the README replaced, the
  container started and routed by its image's kind, section 5), the desk with
  a new key, the submitter with `git:`, the egress proxy with `egress:`, the
  exam's site file, and the shared proxy refreshed (started if it is not
  running, connected to the network, every internal network refused,
  reloaded). Then the bell, the stop button's watcher, the closing and the
  load recorder are armed. Safe to run again: it recreates the containers and
  keeps the files. **`up --desk`** recreates the desk alone, with the key the
  proxy already sends it, after a `deploy` and `build` that changed
  `desk.py`: no seat, no proxy, no submitter is touched, so it can run while
  students work. **`up --submitter`** does the same for the submitter, after
  a change to `submit.py`; a request it was in the middle of stays in the
  spool for the new one.
- **`bell [--at 'YYYY-MM-DD HH:MM'] [--seat sN] [--off]`**: arms the
  automatic bell, `bell_grace` minutes after `closes` or at `--at` (New York),
  for every seat or for `--seat`; `--off` disarms it. `deploy` and `up` arm it
  already; this is for after a reboot, or a rehearsal.
- **`closing [--off]`**: arms the closing, or disarms it, without an `up`.
- **`down`**: the exam's containers, the egress proxy among them, its site
  file and its networks go; the proxy is refreshed; the bell, the stop
  watcher and the closing are disarmed; `work/`, `snapshots/` and `desk/`
  stay. Its instructor's link leaves the module at the next `links --go`.
- **`snapshot [--every N]`**: `work/` copied to `snapshots/<New York
  time>/`, with a count of files; `--every` repeats every N seconds until
  Ctrl-C.
- **`collect [--seat sN]`**: with `git:`, at the bell: a snapshot, then for
  every student with a repository who opened their seat, a Submit or not,
  that snapshot pushed as their last commit wherever it differs from the
  repository; prints each seat's outcome, whether its student had submitted,
  and a count. `--seat` rings for those seats only. The automatic bell runs
  the same script (section 2). A seat nobody opened is left alone.
- **`stop`**: the stop button, from the terminal: Submit closes this minute,
  every seat container is stopped (three seconds for the editor to save), and
  the bell rings at once, or a snapshot is taken when there is no `git:`; the
  seats' files are kept. The desk's instructor page has the same button,
  behind a sentence saying what it does: pressed, the desk closes Submit and
  writes `desk/stop.req`, and a path unit on the host, armed by `up` and taken
  away by `down`, runs `stop.sh` and writes `desk/stop.done` for the page to
  show. Artem, 2026-11-16: *"can you design and implement a stop button on my
  end?"*
- **`status`**: the go/no-go screen: which tunnel the hostname points at and
  whose it is, whether the tunnel has a rule for it, the campus record and
  certificate, the desk's answer for the instructor, and on the host the
  tunnel service and its last word, the seats, the egress proxy, each seat's
  memory and processes, the GPU, the opening time, whether the host's token
  and secret are the local ones, the bindings, `seats.csv` and `desk.log`,
  the snapshots, Submit and the bell, the load recorder, the closing, the
  stop button, each seat's disk, and the other exams up.
- **`load [--now [--minutes N]] [--every S] [--off] [--report [--since
  TIME]]`**: the load recorder (section 6), armed by `up` for the exam's
  window, which needs `opens:` and `closes:`; `--now` records from now,
  `--off` disarms it, `--report` reads it back, with the typing probe's table
  when the exam had `probe: true`.
- **`name-seats DIR [--go]`**: in a local copy of the snapshots, each seat's
  folder `sN` renamed `Name (sN)` from the state's `desk/seats.csv`, the
  instructor's seat too; a seat nobody was given keeps its number. Shows the
  renames, and with `--go` makes them.
- **`problems [--with SEATS_YML...] [--write]`**: `problems.md` beside
  `seats.yml`: each problem of the paper as the seats had it, the comment at
  the top of each problem's file in `starter/` (a file whose first comment
  line names a problem), with the functions' signatures from `solution/`
  beside it when there is one, or for a project the README's *The tasks*;
  `--with` adds another sitting's paper under its own heading, or says it
  shared one. Prints it, and with `--write` writes it.
- **`check [--out DIR]`**: runs `check-seat.py` under `nix-shell -p chromium
  python3Packages.websocket-client` with the instructor's link. When the file
  under `check:` is a JUnit class, `check_runs: tests` in seats.yml makes it
  run the class's tests from the palette (Test: Run All Tests) and print the
  Testing view's count, such as `10/10`, since there is no `main` to run. For
  a terminal seat it runs `check-term.py` instead, under `nix-shell` without
  Chromium: the desk's link followed into the seat, the terminal's websocket
  opened, `check_command` typed (`make test` unless seats.yml says otherwise)
  followed by `; echo "the check: exit $?"`, so that it waits for the command
  to finish, up to 120 seconds; and the screen printed as text with the exit
  status. Chromium needs a gigabyte or two of memory; where `exam.py` runs
  has too little, run `check-seat.py` on the host the same way, with the link
  from `header --for WORD`.

The seats.yml switches that are not verbs:

- **`probe: true`**: the typing probe in every Java seat's page (section 6);
  `up` tells the desk, and `up --desk` turns it on or off while the seats
  run, since the page asks the desk.
- **`bind: false`**: no one-computer rule, for homework (section 2); `deploy`
  writes `desk/bind.txt`, and `status` says *binding is off*.
- **An image whose `seat.json` says `"gpu": true`** (`images/gpu`) makes
  `up` give each seat the host's GPU through CDI, after checking that the
  spec names it, and `status` add two lines: the GPU's memory used of its
  total and its load, and every process on it by seat, found by its cgroup.
  A process of another exam or of the host is named as such.

**`check-seat.py <dir> <link> <file> <java|junit|c>`** drives a headless
Chromium into a seat through the public hostname and prints whether the
workbench opened trusted, which tab opened first, whether an AI chat panel is
visible, the status bar and the Problems panel; for Java the codelens over
`main` and the Debug Console's text after Run, which is the exact failure
line; for C the terminal's text after `make test`. It leaves screenshots in
`<dir>`. What it taught, so that it is not learnt twice: the README preview
is an out-of-process iframe that takes the keyboard focus when it finishes
loading, so the script waits for it; a synthetic click in the workbench moves
the focus back but the Explorer ignores such clicks, so the file is opened
with Ctrl+P; a terminal is drawn on a canvas unless the image turns GPU
acceleration off, which is one more reason Java's Run prints to the Debug
Console, whose text is in the page.

## Licence

MIT; see `LICENSE`.
