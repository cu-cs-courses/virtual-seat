# The terminal seat image

A seat that is a terminal in the browser, close to a Linux lab's own
command line. Debian 13, so the tools come out as gcc 14.2, make 4.4, nano
8.4, entr 5.7 and tmux 3.5. In the browser it is `ttyd`, which Debian does
not package, so the release's static binary, pinned by the checksum the
release publishes; what it serves is one `tmux` session, attached anew by
every page load, so a reload, a closed tab or a dropped connection loses
nothing, and two tabs show the same screen. There is no network inside.

## What a student sees

A terminal with a prompt in `project/`, the handout's files there, a line
saying how to read the exam text (`less README.md`), and a status bar naming
the three keys a student needs: `Ctrl-b %` splits the screen into two halves,
`Ctrl-b o` goes to the other half, `Ctrl-b x` closes one. nano in one half
and `make test`, or `entr`, in the other. The mouse works too: a click goes
to that half, the wheel scrolls back. The checks run as `make test`, as in
`images/c`; `README.md` in the seat says so.

nano reads the course's own configuration, copied here as `nanorc`: keep it
the same as the one the course hands out. It has no `set modernbindings`,
which older nano does not take. `images/gpu` links this directory's
`nanorc`, `tmux.conf`, `bashrc` and `seat.sh` rather than copying them, so a
change here is a change there, at its next `build`. The browser tab says the
exam's `title:`, which `up` passes as `SEAT_TITLE` (*Exam seat* without it).

## How the seat is reached, and why that differs from the VS Code seats

`seat.json` says `kind: terminal`, and `exam.py` reads it:

- `up` starts the container with the seat's password in `SEAT_PASSWORD`,
  which `seat.sh` gives ttyd as basic auth for the user `student`, and
  `--init`, so the tmux server, which lives on after each terminal detaches,
  has a parent that reaps.
- the proxy's route for `/sN/` forwards only a request carrying the desk's
  cookie, `seat=<password>` scoped to `/sN/`, and adds the `Authorization`
  header itself; anything else gets a 403 that says where the link is.
- the desk, told the kind in `DESK_SEAT_KIND`, sets that cookie and redirects
  to `/sN/`, instead of logging in to code-server and passing on its session
  cookie. The password is the cookie's value: it is already the one secret
  per seat, and what it opens is the seat it belongs to.

So from a classmate's seat this terminal is a password prompt, as a
code-server seat's login page is, and from the browser it is the desk's link
and nothing typed. `exam.py check` talks to the terminal over its websocket,
types `make test` and prints what came back; no Chromium is needed.

The student's user is made with the host's uid and gid, which `exam.py
build` passes, so that the seat's files on the host are the host user's.

## What to press

nano's Ctrl-O and Ctrl-X, tmux's Ctrl-b, and Ctrl-W, which a browser may take
for closing the tab (nano 8 searches with Ctrl-F as well, and the bar says
so). Try them in the browser the students will use before the first exam.
