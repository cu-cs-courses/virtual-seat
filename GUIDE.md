# Setting up an exam with the seats, step by step

The runbook, in the order the work happens. Each step says what to run and
what a good result looks like; README.md says why each part is the way it is
(section 2 the parts, 3 what keeps an exam honest, 8 helping a student, 9
when something breaks). Everything runs from this directory, with your hosts
file in place (README, *The hosts file*). The examples use the host
`examhost`, the course `cs-101` and its hostname `exam-101.example.org`.

The first exam in a course takes about an hour spread over a week; after that,
about fifteen minutes. Do a trial run (part I) before the first real one.

## A. Once per course

Skip this part if the course has run an exam on the seats before.

1. **The hostname.** Every course has its own, such as
   `exam-101.example.org` under the `zone:` of the hosts file: LockDown
   Browser allows exact hostnames only, so a course's seats are paths under
   one name. On a host with `campus:` in the hosts file each also has a
   **campus hostname**, the same with `-campus` on its first part,
   `exam-101-campus.example.org`: the students' link in the room, straight to
   the host over the room's network and not through Cloudflare (README
   section 2, *The campus route*). Nothing to do for it here: step 7 makes
   its record.

2. **The tunnel's rule for it.** Add the hostname to your copy of the host's
   tunnel configuration, beside the others, sending it to
   `http://localhost:<port>` (the `port:` of the hosts file), then install it
   and restart the tunnel:

       ssh examhost 'sudo tee /etc/cloudflared/config.yml >/dev/null' < cloudflared-examhost.yml
       ssh examhost 'sudo systemctl restart cloudflared'
       ssh examhost 'systemctl is-active cloudflared'      # active

   Keep that file with your hosts file, outside this repository. The DNS
   record comes in step 7, once the exam's file names the hostname.

3. **The handout's home, if the exam hands in with git.** The students'
   repositories go in one GitHub organization, which must allow deploy keys
   (an organization setting, which only its owners can change). Nothing else
   is needed for a course without GitHub accounts.

## B. A week before: the exam's files

4. **The key directory** in the course's repository, `exams/<exam>-key/`,
   kept from any published site if it holds a solution. It holds:
   - **the handout**: a `starter/` directory, or a template repository in
     your organization (Classroom 50's, or one made with `gh repo create
     --template`). Run its checks on the untouched starter: they should fail
     on the first task. Each problem's comment at the top of its file may be
     Markdown, code in backticks and the functions asked for as a list, which
     `problems` passes through as written.
   - **`seat/README.md`**, the seat edition of the exam text: *your files
     save as you type; what is in your seat at the end is what is marked*,
     and how to run the checks: for Java the Run link above `main`, for a
     terminal seat `make test` at the prompt.
   - **`problems.md`**, the paper's problems in one file: `./exam.py $Y
     problems --write`, with `--with` the `seats.yml` of another sitting of
     the same paper. Written the day the paper is, and again when it
     changes.
   - **`seats.yml`**, copied from `examples/seats.yml` and changed field by
     field:

     | field | what to put |
     |---|---|
     | `course`, `exam` | `cs-101`, `m1`: they name the state directory and every container |
     | `title` | the quiz header's heading |
     | `hostname` | the course's, from step 1 |
     | `seats` | the students, plus one for the instructor |
     | `instructor`, `instructor_ids` | a word that names you, such as your first name: it labels your seat and opens nothing without the instructor's secret; and optionally your own Brightspace ID, which the quiz's own link opens your seat with |
     | `opens` | the minute before the exam starts, New York time |
     | `closes` | the end of the exam, when Submit stops; the automatic bell rings `bell_grace` minutes later, and the closing `down_after` minutes later |
     | `bell_grace` | optional: minutes from `closes` to the automatic bell, 10 unless set; `off` for none |
     | `down_after` | optional: minutes from `closes` to the closing, 180 unless set; `off` for none |
     | `token` | `auto` |
     | `starter` or `git:` | the handout: a directory, or `git: { handout: your-org/<repo>, repos: create }` (or `repos: classroom50`) |
     | `git: invite` | `after-closes` for an exam: the repositories hold its text, so `repos` invites nobody until `closes`, and `repos --go` run after it invites each student with a handle; `at-creation`, the default, invites at once |
     | `own` | optional: `{ org: your-org, prefix: cs-101- }`, each student's own repositories read-only in their seat as `my-work/` (README section 2); `also:` a second account's handle by the first's |
     | `readme` | `seat/README.md` |
     | `image`, `resources` | `java`, `c`, `terminal` or `gpu`; `{ memory: 4000m, cpus: 4 }` is the default for `image: java`, `{ memory: 2000m, cpus: 2 }` for the others; `{ memory: 512m, cpus: 1 }` is plenty for a terminal |
     | `bind` | optional: `false` for homework only (part J), where a seat opens from any computer; an exam leaves it out and binds |
     | `download` | optional: `true` puts *download my files* in the header in place of Submit, for a zip attached to the quiz's last question |
     | `check` | the file the check opens and runs, such as `MidtermTest.java` or `trial.c`; a terminal seat wants none, and takes `check_command` when its checks are not `make test` |
     | `check_runs` | `tests` when that file is a JUnit class: the check runs its tests, there being no `main` |
     | `egress` | optional: the hosts a seat may reach, through the exam's egress proxy; `[repo.maven.apache.org, repo1.maven.org]` for a starter with a `pom.xml`. Left out, a seat reaches nothing |
     | `lockdown` | the hostname first, then Brightspace and every documentation site the exam allows; `header` adds the campus hostname after it |
     | `off_campus` | optional: `true` when some students sit the exam off campus: the header then carries a second pair of links, through Cloudflare, *open my seat from off campus*. Left out, the header has the campus links alone |
     | `campus` | optional: `false` for no campus route (the header's links go through Cloudflare), or another campus hostname than the default |
     | `references` | the open book, `{ title:, url: }` each: the quiz's footer links them, apart from the header's seat link, and LockDown opens nothing else, since it has no address bar. `header` warns about a link `lockdown` does not allow and about an allowed site nothing links |
     | `probe` | optional: `true` for the typing probe in each Java seat (README section 6) |
     | `brightspace` | optional: the course's label for brightspace-cli, when `course:` does not end in it |

   Commit them to the course repository.

5. **Name the file for the steps below:**

       Y=../cs-101/exams/m1-key/seats.yml

6. **The state**, made here in `state/<course>-<exam>/` (or under
   `$EXAM_STATE`) and never committed:

       ./exam.py $Y passwords                      # passwords.txt: N seats
       ./exam.py $Y seats "<export.csv>"           # "K students in s1..sK, the instructor in sK+1"
       ./exam.py $Y repos                          # with git: what it would do, one line per student
       ./exam.py $Y repos --go                     # every line "ready"
       ./exam.py $Y own --go                       # with own: each student's repositories, "s1 15 folders, ..."
       ./exam.py $Y token                          # this exam's token

   The export is any quiz's **Attempt Details** export from Brightspace, which
   carries each student's Org Defined ID and username beside their name. A
   student `repos` cannot place is printed by name: in Classroom 50 mode that
   is a name the roster spells differently, or a student who has not accepted
   the assignment yet.

7. **The DNS records**, once per course:

       ./exam.py $Y dns                            # "<hostname> -> <tunnel>.cfargotunnel.com proxied=True"
                                                   # "<campus hostname> -> <campus address> proxied=False"

   If it adds that the tunnel does not send the hostname to the proxy's port,
   step 2 is not done. The campus hostname is an A record to the host's own
   address, not proxied; its certificate the proxy fetches itself, through
   the DNS token `up` puts on the host, the first time a browser asks for it.

8. **The seats, on the host:**

       ./exam.py $Y deploy                         # "deployed to examhost:~/exam/<course>-<exam>"
       ./exam.py $Y build                          # an image id each: exam-ide-<image>, exam-desk, exam-proxy, and exam-submit with git
       ./exam.py $Y up                             # every seat, the desk, and the submitter with git, "up: ..."

9. **Check it, end to end:**

       ./exam.py $Y status
       ./exam.py $Y check

   `status` is good when: the hostname points at the host's tunnel and the
   tunnel sends it to the proxy's port; the campus hostname points at the
   host's address, and from the host it *answers, its certificate good*; the
   desk line is a 302 to `/sN/` (the instructor landing in their seat); every
   seat, the desk and the proxy are up; the token is set and the same as the
   local state's; `bound` says none. `check` should print the workbench
   trusted and dark, no AI chat, the exam's file open with no problems, and
   the first task's failure after Run (Java) or after `make test` (C; in a
   terminal seat the screen's text, since there is no browser). Screenshots,
   or the transcript, land in the directory it names.

## C. Brightspace, by hand, or with `bs-drive.py`

Steps 10 to 12 below are the quiz's editor page, and brightspace-cli's
`extras/bs-drive/bs-drive.py` does them as commands, each read back from a
fresh load (its README has the rest):

    bs-drive.py header   101 'Midterm 1' --header header.html --footer footer.html --go
    bs-drive.py lockdown 101 'Midterm 1' --domains '<the comma-separated line header prints>' --go
    bs-drive.py visible  101 'Midterm 1' --go

Try each on a copy of the quiz in a sandbox course first, as any write to
Brightspace. Making a live quiz visible is the one step to keep by hand: it is
what puts the exam in front of the room.

10. **The quiz.** In the UI (or `brightspace.py new-quiz --like-from` for the
    shell): *requires LockDown Browser*, with the allowed domains `./exam.py
    $Y header` prints at its end; open for the period only; one attempt; **no
    questions**, unless the exam has `download: true`, whose zip goes to the
    last question, a Written Response that takes attachments. A quiz with
    none can still be submitted, and its Submit button is what releases the
    lock; the header says so.

11. **The header.** Print it:

        ./exam.py $Y header

    and paste the HTML into the quiz editor's **header**, under *Timing &
    Display*, through the editor's HTML source button. Its links are the
    campus hostname's. Its last line says the quiz's own Submit button lets
    the student out of LockDown; for a session run without LockDown, though
    `lockdown:` lists its domains, print it with `header --no-lockdown`,
    which says the button only keeps Brightspace happy. Not the Description
    at the top, which shows outside the lock, and **never through the API**,
    which writes your own ID in place of `{OrgDefinedId}` for every student.

    **The fallback, should the campus route fail mid-exam**, is the same
    header with the tunnel's links, through Cloudflare, pasted over it:
    `./exam.py $Y header --tunnel`. LockDown's list has both hostnames, so
    nothing else changes.

    **Then the footer**, which `header` prints next when `references:` lists
    the open book: into the same tab's **footer**, the same way. LockDown has
    no address bar, so a site on its list is reachable only through a link
    here.

    **Or copy it from the instructor's page**: after `deploy`, the page the
    Brightspace link in step 12 opens ends with *For the quiz editor*, the
    header with LockDown and without, the footer, and the LockDown domains,
    each with a Copy button; the same text `header` prints. **Paste the
    domains as the one comma-separated line they come as.** The LockDown box
    takes newlines without complaint and then lets the browser open each
    allowed site's first page and nothing behind it.

12. **Check what is stored.** Reopen the header's HTML source: the link must
    read `?id={OrgDefinedId}&amp;t=<the token>`, braces and all. Your own
    preview cannot tell: it shows your ID either way. Once per course, a
    learner account in a sandbox course clicks the link and lands in
    `desk/desk.log` with its own ID.

    **And the instructor's page, on Brightspace:**

        ./exam.py $Y links                         # what it would make
        ./exam.py $Y links --go                    # one link, in a hidden module of the course's Content

    The link opens the desk's instructor page, which leads to the seats' code,
    every seat (and with git the button that sends them all to GitHub), the
    desk's log, the stop button, your own seat and the repositories. The
    module, *Exam seats*, is the course's for every exam and is made anew each
    time, since the link carries the token and the instructor's secret: after
    `token`, run it again, and after the `deploy` that says it made a new
    instructor's secret. `brightspace:` in seats.yml names the course when the
    number in `course:` is not its label.

**The load is recorded by itself:** `up` arms the recorder for the exam's
window, and says so (`load: armed …`). By hand, after a reboot, which drops
it, or for an exam already up:

    ./exam.py $Y load                          # records from ten minutes before opens to ten after the bell, every 5 s

It is a timer on the host like the bell's, and `status` says whether it is
armed. **`probe: true` in seats.yml adds the typing probe** (README section
6): each seat's page reports how long its keystrokes take to reach the screen
and the round trip to the server, timings only. It costs the seat nothing a
student can see; `up --desk` turns it on or off while the seats run. After
the exam, `./exam.py $Y load --report` prints the host's CPU and memory at
their peaks, the seats' together and each one's, what each seat's CPU quota
held back, what those say about how many seats the host holds, and with the
probe a table of every seat's keystrokes and the room minute by minute. The
samples stay in `~/exam/<course>-<exam>/load/`, two CSV files.

## D. The night before

13. **Clear the bindings** from any test, and check the opening time:

        ssh examhost 'rm -f ~/exam/<course>-<exam>/desk/taken.json'
        ./exam.py $Y status                        # bound: none; opens: the right minute

    A wrong opening time is `opens:` in seats.yml, then `deploy`.

14. **Check again:** `./exam.py $Y check`.

## E. The morning: go or no-go

15. `./exam.py $Y status`, against the list in step 9, a quarter of an hour
    before the start. Anything wrong that cannot be fixed by the start: the
    fallback is another host or the repository edition (README section 10).

## F. During

16. Three terminals:

        ./exam.py $Y snapshot --every 600                         # insurance, every ten minutes; Ctrl-C stops it
        ssh examhost 'tail -f ~/exam/<course>-<exam>/desk/desk.log'   # who got in, who was refused, who submitted
        ./exam.py $Y status                                       # any time

    Or in a browser, from the link `links` made: *The seats' code* shows what
    each student has written so far, read in place, sent nowhere; the desk's
    log is the second terminal without ssh, and *Every seat* sends the room's
    work to GitHub whenever you want to read it.

    Say once, at the start: *the link in the quiz header opens your seat; the
    Run link, or `make test` in a terminal seat, runs the checks; with git,
    "submit my files" sends them, as often as you like; raise your hand if a
    page says so.* README section 8 has what each page a student might see
    means and what to do.

## G. The bell

17. **The hand-in.** With git it rings by itself, `bell_grace` minutes (10)
    after `closes`: `deploy` and `up` armed it, and `status` says when it
    rings, then what it did. It pushes every opened seat whose files differ
    from its repository, a Submit or not: work after a Submit lands as a later
    commit, the Submit's commit still in the history. By hand, any time, and
    harmless beside it:

        ./exam.py $Y collect                       # with git: each seat, "submitted at …" or "never submitted", and what was pushed
        ./exam.py $Y snapshot                      # without git

    With git, a line saying NOT pushed names the reason; the files are in the
    snapshot either way. After a reboot of the host, `status` says the bell is
    not armed: `./exam.py $Y bell` arms it again.

16a. **The invitations wait until you mean to release the paper.** With
    `git: invite: after-closes`, `repos --go` run after the exam invites
    every student with a handle to their repository, which hands them the
    paper. Run it when you mean them to have it, such as when the marks go
    out, and not merely because the last sitting has closed.

17a. **Stopping early: the Stop button.** When the room has to move on
    before `closes`, the instructor's page (the Brightspace link) has *Stop
    the exam*, a page with one button behind a sentence saying what it does.
    Pressed, Submit closes this minute, every seat is stopped on the host,
    and the bell rings at once: every opened seat goes to its repository as
    it stands, and the page shows the bell's lines. A student still in a
    seat sees it disconnect and nothing else, so say it first: *what is in
    your seat is sent for you*. The same from a terminal:

        ./exam.py $Y stop

    `up` arms the watcher behind the button (a path unit on the host, like
    the bell's timer, so a reboot drops it and `up` puts it back) and `down`
    takes it away; `status` says whether it stands and what the last press
    did. The seats stay stopped: `down` when the exam is over, or `up` to
    start them again for another sitting, after `deploy` has put `closes`
    back, since the button wrote the present minute over it.

18. **A copy for marking**, where you keep student work, and each seat's
    folder named after its student, `Name (sN)`, before anything reads it:

        scp -r examhost:~/exam/<course>-<exam>/snapshots <where student work is kept>/<exam>-seats
        ./exam.py $Y name-seats <where student work is kept>/<exam>-seats --go

    The names come from the state's `desk/seats.csv`, which has to be the one
    the sitting ran under: a seats file made again later, for a sitting moved
    to another day, numbers the seats anew.

19. **`./exam.py $Y down`**, whenever convenient: the containers go, and the
    files, snapshots, desk log and repositories stay.

## H. After

19a. **The recordings, when the recorder was on** (and the probe, when
    seats.yml says `probe: true`): read them back, and keep the raw files
    with the course's other student data:

        ./exam.py $Y load --report > report.txt
        scp examhost:~/exam/<course>-<exam>/load/*.csv examhost:~/exam/<course>-<exam>/desk/probe.jsonl \
            <where student work is kept>/perf/<course>-<exam>-<date>/

    Before `down` or after: `down` keeps `load/` and `desk/`.

19b. **Down**, `./exam.py $Y down`, when you are done with the seats. If you
    are not, the closing does it `down_after` minutes after `closes`, three
    hours unless seats.yml says, after a last snapshot; `status` says when.

20. **Marking** runs on the last snapshot, `snapshots/<time>/sN/project`, or
    with git on each student's repository; `<state>/<course>-<exam>/desk/seats.csv`
    maps seats and repositories to names. Student work stays out of any
    repository that is published.

21. **Retiring a hostname**, at the end of a course's last exam on it, is
    optional: its record with `./exam.py $Y dns --delete`, and its line out of
    the tunnel's configuration, installed as in step 2.

## I. A trial run

The whole of B and D with nobody's data, before the first real exam in a
course: a `seats.yml` with `exam: trial`, `seats: 2`, and `seats` run with no
export, which makes the instructor's seat alone. With git, `git: instructor:`
set to your own GitHub handle makes your seat push to a repository of your
own. Your seat's link is `./exam.py $Y header --for <your word>`, printed
after `deploy` so that it carries the instructor's secret; open it, edit a
file, submit, then `collect`, and read the result on GitHub.

## J. A homework seat

Not an exam: no quiz, no LockDown, no opening or closing time, no bell. A
seat a student opens from any browser for the length of a homework, in the
lab by day and at home by night, and hands in from by downloading their
files. `examples/homework.yml` is the worked example: the terminal seat with
CUDA and the host's GPU (`images/gpu`).

1. **`seats.yml`** as in step 4, without `opens`, `closes`, `git:` and
   `lockdown:`, and with **`bind: false`**: a seat opens from any address,
   every address logged (README section 2). `image: gpu` for CUDA, with
   `resources: { memory: 2000m, cpus: 2 }`.

2. **The state, the seats and the check**, as steps 6, 8 and 9:

       Y=../cs-101/exams/gpu-seats/seats.yml
       ./exam.py $Y passwords && ./exam.py $Y seats "<export.csv>" && ./exam.py $Y token
       ./exam.py $Y deploy && ./exam.py $Y build && ./exam.py $Y up
       ./exam.py $Y status                         # gpu: the GPU and CDI nvidia.com/gpu=all; bound: binding is off
       ./exam.py $Y check                          # make test: its output, exit 0

   `up` refuses a GPU exam when the host's CDI spec does not name the GPU;
   README section 9 has the fix.

3. **Your page, on Brightspace:** `./exam.py $Y links --go`, as step 12,
   again after a new `token`.

4. **The students' page**, a Content item made by hand: print it,

       ./exam.py $Y header --content

   or copy it from *For the students' Content item* at the end of your
   page, and paste it into a new item's HTML source in the editor. **Never
   through the API**, which writes your own ID in place of
   `{OrgDefinedId}` for every student. Then check as step 12 does: reopen
   the source and read `?id={OrgDefinedId}&amp;t=…` in both links, and
   have a learner account open it and land in `desk/desk.log` with its own
   ID. It has two links, *open my seat* and *download my files*; the
   second gives a zip of the student's project to hand in on Brightspace,
   compiled programs and anything over 2 MB left out.

5. **During:** `status`'s `gpu:` and `on it:` lines say how full the GPU is
   and which seat holds what; a seat that holds too much is `docker restart
   <course>-<exam>-sN` on the host, and its files stay. *The seats' code*,
   on your page, reads every seat in place.

6. **At the end of the term:** `./exam.py $Y snapshot` for the record, then
   `down`; `work/` stays on the host until it is removed.

**From the instructor's seats to the class.** A homework seat is often tried
with the instructor's seat alone, in s1. With the roster the instructor's
seat moves to the last, so the trial's files must not be left for a student:
on the host, the seats down and the tries removed, then the seats made again
with new passwords.

    ./exam.py $Y down
    ssh examhost 'rm -rf ~/exam/<course>-<exam>/work ~/exam/<course>-<exam>/desk/taken.json'
    # seats.yml: seats: the students and the instructor, committed
    ./exam.py $Y passwords --new
    ./exam.py $Y seats "<the course's Attempt Details export.csv>"   # "K students in s1..sK, the instructor in sK+1"
    ./exam.py $Y deploy && ./exam.py $Y up && ./exam.py $Y check
    ./exam.py $Y header --content                                   # then step 4, by hand

The token and your secret stay, so the Brightspace link `links` made still
opens your page.
