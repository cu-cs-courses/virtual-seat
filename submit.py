#!/usr/bin/env python3
"""The submitter: a seat's files, pushed to the student's repository on GitHub.

It watches spool/ in the exam's desk/ for requests -- the desk writes one when
a student presses Submit, the bell (`exam.py collect`, or the automatic bell
the host's timer rings after `closes`) one per opened seat -- and for each it
commits the seat's files on top of the student's
repository and pushes with that repository's own deploy key, then writes the
result beside the request, for the desk to show, and a line to
submissions.log, for `collect` and `status` to read.

It is the one container in an exam that can reach the internet, on a network
of its own, and it listens on nothing: no seat can reach it, and the only
input it takes is a file the desk or the instructor wrote. Each key opens one
repository (a deploy key cannot be reused across repositories), so a key that
leaked would open one student's exam repository and nothing else.

The commit's author is the student, by name and with their GitHub noreply
address, so the history reads as theirs; its committer is the seats, so it
also says how it got there. The repository's README.md is kept as it is when
the seat had the seat edition copied over it (SUBMIT_KEEP), since that file is
the exam's text, not the student's work.

    /data/desk      rw   spool/, submissions.log
    /data/git       rw   a clone per student, reused between submissions
    /data/work      ro   the seats' live files
    /data/snapshots ro   the bell's copies
    /data/keys      ro   one deploy key per student, by GitHub handle or school username
"""
import datetime, json, os, pathlib, shutil, subprocess, sys, time

DATA = pathlib.Path(os.environ.get("SUBMIT_DATA", "/data"))
SPOOL, LOG = DATA / "desk" / "spool", DATA / "desk" / "submissions.log"
KNOWN = "/etc/ssh/github_known_hosts"
KEEP = [k for k in os.environ.get("SUBMIT_KEEP", "").split(",") if k]
COMMITTER = ("Exam seats", "exam-seats@cu-cs-classes.site")


def git(*args, cwd=None, env=None):
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True,
                          timeout=120).stdout.strip()


def reason(err):
    """What a student can be told, from git's own words."""
    text = (err or "").strip()
    if "Permission denied (publickey)" in text:
        return "GitHub did not accept the seat's key for this repository (exam.py repos adds it)"
    if "Repository not found" in text or "not found" in text.lower():
        return "GitHub has no such repository, or the key cannot see it"
    if "Could not resolve hostname" in text or "Network is unreachable" in text:
        return "GitHub could not be reached"
    # git's own closing lines say only that it could not read the remote; the
    # cause is the first line before them.
    boiler = ("fatal: Could not read from remote repository", "Please make sure you have the correct access",
              "and the repository exists")
    lines = [l for l in text.splitlines() if l.strip() and not l.startswith(boiler)]
    return lines[0][:200] if lines else (text.splitlines()[-1][:200] if text else "git failed")


def message(req):
    """The commit's message, which says how the files got there. The bell pushes every
    opened seat that differs from its repository, a Submit or not (2026-10-21), so its
    message says which: work after a Submit lands as a later commit, and the Submit's
    commit stays in the history."""
    seat, at, reason = req["seat"], req["at"], req["reason"]
    if reason == "submit":
        return f"Submitted from seat {seat} at {at}"
    if reason == "progress":
        return f"Seat {seat} as it was at {at}, sent by the instructor to see the progress"
    if reason == "test":
        return f"A test of the hand-in from seat {seat}, sent by the instructor at {at}"
    if req.get("after"):
        return f"The bell: seat {seat} as it was at {at}, after a submit at {req['after']}"
    return f"The bell: seat {seat} as it was at {at}, never submitted"


def push(req):
    key, repo, seat = req["key"], req["repo"], req["seat"]
    env = dict(os.environ, HOME="/tmp", GIT_TERMINAL_PROMPT="0",
               GIT_SSH_COMMAND=f"ssh -i {DATA / 'keys' / key} -o IdentitiesOnly=yes -o BatchMode=yes "
                               f"-o StrictHostKeyChecking=yes -o UserKnownHostsFile={KNOWN}")
    clone = DATA / "git" / key
    if not (clone / ".git").is_dir():
        shutil.rmtree(clone, ignore_errors=True)
        git("clone", "-q", f"git@github.com:{repo}.git", str(clone), env=env)
    else:
        git("fetch", "-q", "--prune", "origin", cwd=clone, env=env)
    branch = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=clone).split("/", 1)[1]
    git("checkout", "-q", "-B", branch, f"origin/{branch}", cwd=clone)
    git("reset", "-q", "--hard", f"origin/{branch}", cwd=clone)
    # The tree is the seat's: everything out but .git and what is kept, the
    # seat's files in. `add -A` then records the deletions too, and follows
    # the repository's .gitignore, so a compiled program stays out.
    for p in clone.iterdir():
        if p.name != ".git" and p.name not in KEEP:
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    src = DATA / req["source"]
    if not src.is_dir():
        raise RuntimeError(f"the seat has no files at {req['source']}")
    shutil.copytree(src, clone, dirs_exist_ok=True, symlinks=True,
                    ignore=shutil.ignore_patterns(".git", *KEEP))
    git("add", "-A", cwd=clone)
    files = len(git("ls-files", cwd=clone).splitlines())
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=clone).returncode == 0:
        return {"ok": True, "unchanged": True, "commit": git("rev-parse", "HEAD", cwd=clone), "files": files}
    # With a GitHub handle, the address GitHub files under the student's account;
    # without one, their school username at an address that goes nowhere.
    email = (f"{req['github']}@users.noreply.github.com" if req.get("github") else f"{key}@students.invalid")
    who = dict(env, GIT_AUTHOR_NAME=req.get("name") or key, GIT_AUTHOR_EMAIL=email,
               GIT_COMMITTER_NAME=COMMITTER[0], GIT_COMMITTER_EMAIL=COMMITTER[1])
    git("commit", "-q", "-m", message(req), cwd=clone, env=who)
    git("push", "-q", "origin", f"HEAD:{branch}", cwd=clone, env=env)
    return {"ok": True, "commit": git("rev-parse", "HEAD", cwd=clone), "files": files}


def handle_one(path):
    req = json.loads(path.read_text())
    try:
        try:
            result = push(req)
        except subprocess.CalledProcessError:
            time.sleep(2)   # once more, from a fresh fetch: another push may have landed first
            result = push(req)
    except subprocess.CalledProcessError as e:
        result = {"ok": False, "error": reason(e.stderr)}
    except Exception as e:
        result = {"ok": False, "error": str(e)[:200]}
    result.update({k: req.get(k) for k in ("id", "seat", "key", "github", "repo", "reason")},
                  at=f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
    done = path.with_suffix(".done")
    tmp = path.with_suffix(".donetmp")
    tmp.write_text(json.dumps(result))
    tmp.rename(done)
    with open(LOG, "a") as f:
        f.write(json.dumps(result) + "\n")
    path.unlink()
    print(f"{result['at']} {req['seat']} {req['key']} {req['reason']}: "
          f"{'ok ' + result.get('commit', '')[:10] if result['ok'] else 'FAILED ' + result['error']}", flush=True)


def main():
    SPOOL.mkdir(parents=True, exist_ok=True)
    keys = sorted(p.name for p in (DATA / "keys").glob("*") if not p.name.endswith(".pub"))
    print(f"submitter: {len(keys)} keys, watching {SPOOL}", flush=True)
    while True:
        for path in sorted(SPOOL.glob("*.req")):
            handle_one(path)
        time.sleep(0.5)


if __name__ == "__main__":
    sys.exit(main())
