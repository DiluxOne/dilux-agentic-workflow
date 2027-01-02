#!/usr/bin/env python3
"""Who works a ticket, across machines (#104): the push, the owner, the lease.

Every rule of a reservation lives here, so `transition.py`, `daw.py` and the
hooks share one source:

- **The push.** Each folder commit DAW makes is pushed to origin's ticket
  branch, never forced. A failed push is judged by git's exit status and by
  re-reading origin afterwards, never by git's error text: when origin's tip is
  not the commit just made, the push was rejected.
- **The owner.** `state.json` names who works the ticket, `owner: {who,
  session, host, pid, pid_started, taken_at}` or null, and only there: the
  copy on origin is the one that counts.
- **The heartbeat.** While a session owns a ticket, a detached process moves
  `refs/daw/heartbeat/<ID>` on origin to a new empty commit every
  `tickets.heartbeat-minutes`. It says only whether the owner is alive.
- **The lease.** A reservation is orphaned when the heartbeat's commit time is
  older than `tickets.lease-minutes` plus `tickets.clock-tolerance-minutes` by
  the clock of the machine that wants the ticket, or, on the owner's own host,
  when its process is gone or its process id now names another process.
- **Take, take over, release**: `daw take <ID>`, `daw take --orphan <ID>` and
  `daw release <ID>`.

The clock and the process table are parameters with real defaults, so the
suite passes fakes; nothing in the environment fakes them. Git runs as an
argument list, stdin closed, with no terminal prompt and a timeout, in the
shape `transition.py` uses.

    python3 daw_lease.py heartbeat <ID> --session S --repo DIR   (started by take)
"""
import argparse
import calendar
import contextlib
import functools
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git, #236)
import daw_branch  # noqa: E402
import daw_receipt  # noqa: E402
import daw_state  # noqa: E402
import daw_worker  # noqa: E402  (no credential in a journal line, #111)

def _git_env(**extra):
    """The environment as it is now, never prompting."""
    return dict(os.environ, GIT_TERMINAL_PROMPT="0", **extra)
REMOTE = "origin"
NETWORK_TIMEOUT = 180


class Refused(Exception):
    """A take or a release that stops, with the reason."""


def _refusing(step):
    """`step`, stopping with `Refused` at a question git could not be asked:
    its text names the question and says how to go on."""
    @functools.wraps(step)
    def refusing(*args, **kw):
        try:
            return step(*args, **kw)
        except ask.CouldNotAsk as why:
            raise Refused(str(why)) from None
    return refusing


def _why_not(step):
    """`step`, which returns None or the reason it did not land, giving a
    question git could not be asked as that reason."""
    @functools.wraps(step)
    def why_not(*args, **kw):
        try:
            return step(*args, **kw)
        except ask.CouldNotAsk as why:
            return str(why)
    return why_not


def _clean(text, limit=200):
    """Text read from git or from origin, safe to print: no control characters."""
    return "".join(c if c.isprintable() else "?" for c in str(text))[:limit]


# ── The push ─────────────────────────────────────────────────────────────────

def has_origin(root):
    """Has the repository a remote `origin`? Raises when git cannot say: that
    is not a repository with none, whose ticket nobody else can see."""
    return ask.remote_url(root, REMOTE) is not None


def push_argv(branch):
    """The push of the ticket branch: a plain fast-forward, never forced."""
    return ["push", REMOTE, "HEAD:refs/heads/" + branch]


def _ls_remote(root, *what):
    """The commit origin names for a ref, or "" when it has none."""
    said = ask.git(root, "ls-remote", *what, timeout=NETWORK_TIMEOUT).must().split()
    return said[0] if said else ""


def origin_tip(root, branch):
    """Origin's tip of `branch`, or "" when it has no such branch."""
    return _ls_remote(root, "--heads", REMOTE, "refs/heads/" + branch)


def fetch_branch(root, branch):
    """Origin's tip of `branch`, fetched into `refs/remotes/origin/<branch>`, or
    "" when origin has no such branch. Raises when origin cannot be read, or
    named a tip the fetch did not bring: what is here is then older than origin."""
    tip = origin_tip(root, branch)
    if tip:
        _fetch(root, branch)
    return tip


def _fetch(root, branch):
    ask.git(root, "fetch", "--quiet", "--no-tags", REMOTE,
            "+refs/heads/%s:refs/remotes/%s/%s" % (branch, REMOTE, branch), act=True,
            timeout=NETWORK_TIMEOUT).must()


def describe(root, sha):
    """`<sha> ("<subject>", by <author>)` of a commit, cleaned for printing."""
    got = ask.git(root, "log", "-1", "--format=%s%x00%an <%ae>", sha, "--")
    if not got.asked or "\x00" not in got.out:
        return "%s (git could not say whose it is)" % sha[:12]
    subject, author = got.line.split("\x00", 1)
    return '%s ("%s", by %s)' % (sha[:12], _clean(subject), _clean(author))


@_why_not
def push(root, branch, local):
    """Push the ticket branch, whose tip is `local`. None when origin has it (or
    there is no origin to push to: see `no_origin`), else the reason it did not
    land. Never retried, never forced."""
    if not has_origin(root):
        return None
    pushed = ask.git(root, *push_argv(branch), act=True, no=(1,), timeout=NETWORK_TIMEOUT)
    if pushed.asked and pushed.yes:
        return None
    # The exit status says the push failed; origin says why it matters.
    try:
        tip = origin_tip(root, branch)
        if tip and tip != local:
            _fetch(root, branch)         # its object, so its subject and author can be named
    except ask.CouldNotAsk as why:
        return ("origin could not be read after the push of %s failed, so DAW cannot tell "
                "whether it landed: %s" % (branch, why))
    if tip == local:
        return None                      # it landed after all: the failure was elsewhere
    said = pushed.failure or pushed.said
    if not tip:
        return ("origin refused the push of %s (a protection rule or a hook on origin, say). "
                "The ticket branch and refs/daw/heartbeat/* must accept your pushes "
                "(docs/INSTALL.md). What git said: %s" % (branch, said))
    return ("origin's %s moved to %s, which this checkout does not have. Another session or "
            "machine wrote the ticket. Fetch it and read its state before going on; nothing "
            "was retried. What git said: %s" % (branch, describe(root, tip), said))


def no_origin(root):
    """The note for a repository with no `origin`: nothing is pushed (D1)."""
    return None if has_origin(root) else (
        "daw: this repository has no remote `origin`, so the ticket's commit stays local: "
        "no other machine can see it or reserve against it.")


# ── The clock, the process table, the host ───────────────────────────────────

def real_clock():
    """Seconds since the epoch, by this machine's clock."""
    return time.time()


def iso(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(seconds)))


def _epoch(stamp):
    try:
        return int(calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError, OverflowError):
        return None


class ProcessTable:
    """This machine's processes: `started(pid)` is a process's start time, as a
    string, or None when there is no such process."""

    def started(self, pid):
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return None
        if pid <= 0:
            return None
        stat = "/proc/%d/stat" % pid
        if os.path.isdir("/proc/self"):
            try:
                with open(stat, encoding="utf-8", errors="replace") as fh:
                    fields = fh.read().rsplit(")", 1)[1].split()
                with open("/proc/stat", encoding="utf-8") as fh:
                    btime = next(int(ln.split()[1]) for ln in fh if ln.startswith("btime "))
            except (OSError, IndexError, StopIteration, ValueError):
                return None
            # Field 22 of the stat line (the 20th after the command's name):
            # clock ticks since boot.
            if fields[0] == "Z":
                return None                  # a zombie has finished
            return str(int(btime + int(fields[19]) / os.sysconf("SC_CLK_TCK")))
        try:
            r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                               text=True, stdin=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        out = (r.stdout or "").strip()
        return out if r.returncode == 0 and out else None


def here():
    return socket.gethostname()


# ── Settings ─────────────────────────────────────────────────────────────────

DEFAULTS = {"heartbeat-minutes": 5, "lease-minutes": 30, "clock-tolerance-minutes": 5}
# Each key's least value, the schema's `minimum`: a tolerance of 0 is a setting,
# not a missing one, and must not fall back to the default.
MINIMUM = {"heartbeat-minutes": 1, "lease-minutes": 1, "clock-tolerance-minutes": 0}


def settings(root):
    """`tickets.*` as `daw_config`, the one reader, resolves them."""
    import daw_config
    try:
        data = daw_config.load(root)
    except ask.CouldNotAsk:
        raise                               # whose settings these are is not known
    except Exception:                       # noqa: BLE001 — the reader names it elsewhere
        data = None
    if data is None:
        # No file at any level: the schema's defaults, which are the config's.
        defaults = daw_config._defaults(daw_config.load_schema(), "", {})
        data = {"tickets": {k[len("tickets."):]: v for k, v in defaults.items()
                            if k.startswith("tickets.")}}
    tickets = data.get("tickets") if isinstance(data, dict) else None
    out = dict(DEFAULTS)
    if isinstance(tickets, dict):
        for key in DEFAULTS:
            value = tickets.get(key)
            if isinstance(value, int) and not isinstance(value, bool) \
                    and value >= MINIMUM[key]:
                out[key] = value
    return out


# ── The owner and the heartbeat, as origin has them ─────────────────────────

def heartbeat_ref(ticket):
    return "refs/daw/heartbeat/" + ticket


def _rel(ticket):
    return "%s/%s/" % (daw_state.TICKETS, ticket)


def _state_rel(ticket):
    return "%s/%s/%s" % (daw_state.TICKETS, ticket, daw_state.STATE_FILE)


def state_at(root, rev, ticket):
    """The ticket's `state.json` as `rev` has it, as a dict, or None when `rev`
    has none or it is not a JSON object. Raises when git cannot say."""
    text = ask.file_at(root, rev, _state_rel(ticket))
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def owner_at(root, rev, ticket):
    """The `owner` of the ticket's state as `rev` has it, or None."""
    data = state_at(root, rev, ticket)
    owner = data.get("owner") if data is not None else None
    return owner if isinstance(owner, dict) else None


def fetch_heartbeat(root, ticket):
    """(sha, commit time) of origin's heartbeat, fetched into the same ref here;
    ("", None) when origin has none. Raises when origin cannot be read."""
    ref = heartbeat_ref(ticket)
    sha = _ls_remote(root, REMOTE, ref)
    if not sha:
        ask.git(root, "update-ref", "-d", ref, act=True).must()
        return "", None
    # A failed fetch leaves whatever an earlier one brought: that is no reading
    # of origin, and a stale beat must not age a live owner.
    ask.git(root, "fetch", "--quiet", "--no-tags", REMOTE, "+%s:%s" % (ref, ref), act=True,
            timeout=NETWORK_TIMEOUT).must()
    return local_heartbeat(root, ticket)


def local_heartbeat(root, ticket):
    """(sha, commit time) of the heartbeat as last fetched here, or ("", None)."""
    sha = ask.commit(root, heartbeat_ref(ticket))
    if sha is None:
        return "", None
    when = ask.git(root, "log", "-1", "--format=%ct", sha, "--")
    if not when.must().isdigit():
        raise ask.CouldNotAsk(when.question, "%s is no commit" % sha[:12])
    return sha, int(when.line)


@_why_not
def beat(root, ticket, session, now):
    """Move origin's heartbeat one commit on: an empty tree, the previous beat as
    parent, the session in the message, stamped by `now`. None, or the reason."""
    sha, _ = fetch_heartbeat(root, ticket)
    tree = ask.git(root, "mktree", act=True).must()
    stamp = "@%d +0000" % int(now)
    env = _git_env(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    # Not signed: the heartbeat is no commit of the project, sits on no branch,
    # and a background process has nobody to answer a signing prompt.
    argv = ["commit-tree", "--no-gpg-sign", tree, "-m",
            "daw heartbeat %s session=%s" % (ticket, session)]
    if sha:
        argv[3:3] = ["-p", sha]
    new = ask.git(root, *argv, act=True, env=env).must()
    pushed = ask.git(root, "push", REMOTE, "%s:%s" % (new, heartbeat_ref(ticket)), act=True,
                     timeout=NETWORK_TIMEOUT)
    if not pushed.asked:
        return "origin did not take the heartbeat: %s" % pushed.why
    ask.git(root, "update-ref", heartbeat_ref(ticket), new, act=True).must()
    return None


@_why_not
def delete_heartbeat(root, ticket):
    """Remove `refs/daw/heartbeat/<ID>` from origin and from here. None, or
    the reason origin still has it."""
    ref = heartbeat_ref(ticket)
    ask.git(root, "update-ref", "-d", ref, act=True).must()
    if not _ls_remote(root, REMOTE, ref):
        return None
    gone = ask.git(root, "push", REMOTE, ":" + ref, act=True, timeout=NETWORK_TIMEOUT)
    return None if gone.asked else "origin kept %s: %s" % (ref, gone.why)


# ── Orphans ──────────────────────────────────────────────────────────────────

def local_death(owner, proc, host):
    """Why the owner's process on this host is gone, or None (C5)."""
    if not isinstance(owner, dict) or owner.get("host") != host:
        return None
    started = proc.started(owner.get("pid"))
    if started is None:
        return "its process %s on %s no longer exists" % (owner.get("pid"), _clean(host))
    if str(started) != str(owner.get("pid_started")):
        return ("its process id %s on %s now names another process (started %s, not %s)"
                % (owner.get("pid"), _clean(host), _clean(started),
                   _clean(owner.get("pid_started"))))
    return None


def orphaned(owner, heartbeat_time, now, proc, host, lease_minutes=30, tolerance_minutes=5):
    """Why the reservation is orphaned, or None while its owner is alive.

    `now` is the taker's clock, `heartbeat_time` the commit time of origin's
    heartbeat (None when there is none: the owner is aged from `taken_at`).
    """
    why = local_death(owner, proc, host)
    if why:
        return why
    limit = lease_expiry(owner, heartbeat_time, lease_minutes, tolerance_minutes)
    if limit is None:
        return "it has no heartbeat and no time it was taken"
    since = heartbeat_time if heartbeat_time is not None else _epoch(owner.get("taken_at"))
    if now > limit:
        return ("its last heartbeat, %s, is %s old by this machine's clock: older than the "
                "lease of %d minutes plus %d of clock tolerance"
                % (iso(since), _age(now - since), lease_minutes, tolerance_minutes))
    return None


def lease_expiry(owner, heartbeat_time, lease_minutes=30, tolerance_minutes=5):
    """When the reservation becomes orphaned by the clock, in seconds since the
    epoch: origin's last heartbeat (or `taken_at` when there is none) plus the
    lease plus the clock tolerance. None when neither time is known. Nothing
    stores it: `orphaned` and `daw list` both compute it here."""
    since = heartbeat_time if heartbeat_time is not None else _epoch(
        owner.get("taken_at") if isinstance(owner, dict) else None)
    if since is None:
        return None
    return since + (lease_minutes + tolerance_minutes) * 60


def _age(seconds):
    seconds = max(0, int(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return "%dh%02dm" % (h, m) if h else ("%dm%02ds" % (m, s) if m else "%ds" % s)


def describe_owner(owner):
    return "%s (session %s, on %s)" % (_clean(owner.get("who") or "unknown"),
                                       _clean(owner.get("session") or "?"),
                                       _clean(owner.get("host") or "?"))


def last_heartbeat(owner, heartbeat_time, now):
    if heartbeat_time is None:
        return "no heartbeat yet (taken at %s)" % _clean(owner.get("taken_at") or "?")
    return "last heartbeat %s, %s ago" % (iso(heartbeat_time), _age(now - heartbeat_time))


def refusal(ticket, owner, heartbeat_time, now, orphan_reason=None, note=None):
    """What a session that is not the owner is told, with its remedies. `note`
    says why the heartbeat could not be read, when it could not."""
    lines = (["%s is taken by %s." % (ticket, describe_owner(owner)), note + "."] if note else
             ["%s is taken by %s; %s." % (ticket, describe_owner(owner),
                                          last_heartbeat(owner, heartbeat_time, now))])
    if orphan_reason:
        lines.append("It is orphaned: %s. Take it over with `daw take --orphan %s`, which "
                     "saves what its worktree left as a checkpoint and records the attempt."
                     % (orphan_reason, ticket))
    else:
        lines.append("Wait for it to be released, ask its owner, or, once it is orphaned (no "
                     "heartbeat for the lease plus the clock tolerance), take it over with "
                     "`daw take --orphan %s`." % ticket)
    return " ".join(lines)


# ── The live session: the harness's process, as session-start recorded it ────

def live_path(root, session):
    # Not under `.daw-sessions/live/`, whose markers are counted as sessions
    # and swept after two hours: this record lives as long as its session.
    return os.path.join(root, ".daw-sessions", "harness", session + ".json")


def record_live(root, session, pid, proc=None):
    """Written by session-start: the harness's pid and its start time."""
    proc = proc or ProcessTable()
    path = live_path(root, session)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"pid": int(pid), "pid_started": proc.started(pid)}, fh)
    except (OSError, TypeError, ValueError):
        pass


def read_live(root, session):
    try:
        with open(live_path(root, session), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("pid"), int) \
            or not isinstance(data.get("pid_started"), str):
        return None
    return data


def safe_session(session_id):
    """A session id as DAW names it on disk and in `owner.session`: one flat
    name, the way session-start's `safe_id` writes its marker."""
    clean = "".join(c if (c.isalnum() or c in "-_.") else "-" for c in str(session_id))
    return (clean.strip(".-") or "session")[:120]


def session_ok(session):
    return isinstance(session, str) and bool(session) and len(session) <= 128 and all(
        c.isalnum() or c in "-_." for c in session)


# ── Where the ticket is worked: its branch and its worktree ─────────────────

def ticket_branch(root, ticket, remote=True):
    """The branch that names `ticket`: a local one, else (`remote`) origin's, or
    None. Raises when git or origin cannot say which there are."""
    out = ask.git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads").out
    names = matching_branches(out.splitlines(), ticket)
    if len(names) == 1:
        return names[0]
    if names or not remote:
        return None
    names = matching_branches(remote_heads(root), ticket)
    return names[0] if len(names) == 1 else None


def remote_heads(root):
    """Origin's branch names: one `ls-remote --heads` for every ticket of the
    repository. Raises when origin cannot be read."""
    names = []
    for line in ask.git(root, "ls-remote", "--heads", REMOTE,
                        timeout=NETWORK_TIMEOUT).must().splitlines():
        ref = line.split()[-1] if line.split() else ""
        if ref.startswith("refs/heads/"):
            names.append(ref[len("refs/heads/"):])
    return names


def matching_branches(names, ticket):
    """The branches among `names` that name `ticket`, by the one matcher:
    `FEAT-1` never matches `FEAT-11`, and `chore/<ID>-row-*` never matches."""
    return [n for n in names if "/" in n and daw_branch.ticket_names_branch(ticket, n)]


def ticket_ref(root, ticket):
    """The ref that holds the ticket's branch here, read without the network:
    its local branch, else origin's as last fetched (a clone that has only
    fetched origin has no local one). None when neither names it."""
    branch = ticket_branch(root, ticket, remote=False)
    if branch:
        return "refs/heads/" + branch
    prefix = "refs/remotes/%s/" % REMOTE
    names = [ref for ref in ask.git(root, "for-each-ref", "--format=%(refname)",
                                    prefix).out.splitlines()
             if "/" in ref[len(prefix):]
             and daw_branch.ticket_names_branch(ticket, ref[len(prefix):])]
    return names[0] if len(names) == 1 else None


def ticket_worktree(root, branch):
    """The worktree checked out on `branch`, or None."""
    path = None
    for line in ask.git(root, "worktree", "list", "--porcelain").out.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == "branch refs/heads/" + branch and path:
            return path
    return None


def _checkout(root, branch, tip):
    """Put `root` on `branch`, from origin's `tip` when there is no local one."""
    if ask.commit(root, "refs/heads/" + branch) is not None:
        done = ask.git(root, "checkout", "--quiet", branch, act=True)
    elif tip:
        done = ask.git(root, "checkout", "--quiet", "--no-track", "-b", branch, tip, act=True)
    else:
        raise Refused("neither this checkout nor origin has the branch %s" % branch)
    if not done.asked:
        raise Refused("git could not check out %s: %s" % (branch, done.failure))


@contextlib.contextmanager
def apart(root, ticket):
    """A worktree on the ticket's branch, for whoever writes there and must not move
    this checkout: the one that has the branch, else a temporary one, which always
    goes. Raises `Refused`, or `ask.CouldNotAsk` for the caller to refuse with."""
    branch = ticket_branch(root, ticket)
    if branch is None:
        raise Refused("no single branch, here or on origin, names %s" % ticket)
    there = ticket_worktree(root, branch)
    if there is not None:
        yield there
        return
    try:
        top = tempfile.mkdtemp(prefix="daw-apart-")
    except OSError as why:
        raise Refused("there is no folder for a worktree of %s: %s" % (branch, why))
    tree = os.path.join(top, ticket)
    try:
        what = ["--quiet", tree, branch]
        if ask.commit(root, "refs/heads/" + branch) is None:
            what = ["--quiet", "--no-track", "-b", branch, tree, fetch_branch(root, branch)]
        made = ask.git(root, "worktree", "add", *what, act=True, timeout=300)
        if not made.asked:
            raise Refused("git could not check out %s in a worktree: %s" % (branch, made.failure))
        yield tree
    finally:
        _drop_apart(root, tree, top)


def _drop_apart(root, tree, top):
    """The temporary worktree gone, whatever git says. Said when git still lists it."""
    gone = ask.git(root, "worktree", "remove", "--force", tree, act=True, timeout=120)
    shutil.rmtree(top, ignore_errors=True)
    if not gone.asked:
        pruned = ask.git(root, "worktree", "prune", act=True)
        if not pruned.asked:
            ask.notice("a temporary worktree is gone and git still lists it", pruned.failure)


def _catch_up(wt, branch, tip):
    """Bring the worktree's branch up to origin's tip, never over local work."""
    under = lambda old, new: ask.git(wt, "merge-base", "--is-ancestor", old, new, no=(1,)).yes
    if not tip or ask.head(wt) == tip or under(tip, "HEAD"):
        return
    if under("HEAD", tip):
        merged = ask.git(wt, "merge", "--ff-only", "--quiet", tip, act=True)
        if merged.asked:
            return
        raise Refused("git could not bring %s up to origin's %s: %s"
                      % (branch, tip[:12], merged.failure))
    raise Refused("%s here and on origin have diverged (origin is at %s). Settle them first."
                  % (branch, describe(wt, tip)))


# ── The write of a ticket: only its owner's session writes an owned ticket ───

def owner_on_origin(root, ticket):
    """The ticket's `owner` as origin's branch has it (fetched now), else as
    `HEAD` has it: with no origin, no branch, or no such branch on origin.
    Raises when origin cannot be read: every copy here may be older than
    origin, so none of them says who owns the ticket now."""
    branch = daw_state.current_branch(root)
    tip = fetch_branch(root, branch) if branch and has_origin(root) else ""
    # The tip ls-remote named, never `refs/remotes/origin/<branch>`.
    return owner_at(root, tip or "HEAD", ticket)


def write_refusal(root, ticket, session, now=None):
    """Why `transition.py --write --session <session>` may not write `ticket`,
    or None (#167). The same rule as `release`: a ticket somebody owns is
    written only by its owner's session, named on the command line; a ticket
    nobody owns is written as before (#104, B1)."""
    try:
        owner = owner_on_origin(root, ticket)
    except ask.CouldNotAsk as why:
        return ("who owns %s now is not known here, so nothing is written: %s" % (ticket, why))
    if owner is None:
        return None
    if session is None or not session_ok(session):
        return ("%s is taken by %s, and this write names %s. A taken ticket is written by "
                "the session that owns it: add `--session <id>`, with the id the session "
                "start printed." % (ticket, describe_owner(owner),
                                    "no session" if session is None
                                    else "a session id that is not one (%s)" % _clean(session)))
    if owner.get("session") != session:
        beat, note = heartbeat_here(root, ticket)
        now = real_clock() if now is None else now
        return ("this session (%s) does not own the ticket. %s"
                % (session, refusal(ticket, owner, beat, now, note=note)))
    return None


def heartbeat_here(root, ticket):
    """(commit time, note) of the heartbeat as last fetched here, for a refusal
    that stands whatever it says: unread, the note says so."""
    try:
        return local_heartbeat(root, ticket)[1], None
    except ask.CouldNotAsk as why:
        return None, "Its heartbeat could not be read here: %s" % why


@_refusing
def _locate(root, ticket):
    """(worktree, branch, origin's tip) of the ticket, fetched and caught up."""
    if not daw_state.ticket_id_ok(ticket):
        raise Refused("%r is not a ticket ID" % ticket)
    if not has_origin(root):
        raise Refused("this repository has no remote `origin`, so there is nowhere to reserve "
                      "%s against: add the remote and run it again" % ticket)
    branch = ticket_branch(root, ticket)
    if branch is None:
        raise Refused("no single branch, here or on origin, names %s" % ticket)
    tip = fetch_branch(root, branch)
    wt = ticket_worktree(root, branch)
    if wt is None:
        _checkout(root, branch, tip)
        wt = root
    _catch_up(wt, branch, tip)
    if not os.path.isfile(os.path.join(wt, *_state_rel(ticket).split("/"))):
        raise Refused("%s has no state on %s" % (ticket, branch))
    return wt, branch, tip


# ── Writing the folder: the owner, the journal, the commit and the push ──────

def _read_state(wt, ticket):
    path = os.path.join(wt, *_state_rel(ticket).split("/"))
    with open(path, encoding="utf-8") as fh:
        return path, fh.read()


def _write(path, text):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _set_owner(wt, ticket, owner):
    path, text = _read_state(wt, ticket)
    state = json.loads(text)
    state["owner"] = owner
    _write(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    return path, text


def _journal(wt, ticket, record):
    path = daw_state.ticket_journal_path(wt, ticket)
    try:
        with open(path, encoding="utf-8") as fh:
            before = fh.read()
    except OSError:
        before = None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(daw_worker.journal_line(record) + "\n")
    return path, before


def _put_back(saved):
    for path, text in saved:
        try:
            if text is None:
                os.unlink(path)
            else:
                _write(path, text)
        except OSError:
            pass


@_refusing
def _commit(wt, ticket, message):
    """Commit the ticket's folder and nothing else. (before, after) heads. A
    commit that cannot be told is taken back: nothing of it stays."""
    rel = _rel(ticket)
    before = ask.head(wt)
    done = ask.git(wt, "add", "--", rel, act=True)
    if done.asked:
        done = ask.git(wt, "commit", "--quiet", "--only", "-m", message, "--", rel, act=True,
                       timeout=120)
    if not done.asked:
        undo_index(wt, rel)
        raise Refused("git could not commit %s's folder: %s" % (ticket, done.failure))
    try:
        return before, ask.head(wt)
    except ask.CouldNotAsk:
        _undo(wt, ticket, before)
        raise


def undo_index(wt, rel):
    """What a refused commit staged under `rel` leaves the index too. Said when
    git cannot: the person has it to do."""
    back = ask.git(wt, "reset", "--quiet", "--", rel, act=True)
    if not back.asked:
        ask.notice("%s stays staged" % rel, back.failure)


def _undo(wt, ticket, before, after=None):
    """Take DAW's own commit back: `before` is the head it was made on."""
    if before:
        moved = ask.git(wt, "update-ref", "-m", "daw: push rejected", "HEAD", before,
                        *([after] if after else []), act=True)
        if not moved.asked:
            ask.notice("DAW's commit of %s stays on the branch" % ticket, moved.failure)
    undo_index(wt, _rel(ticket))


@_refusing
def checkpoint(wt, ticket, session):
    """Commit what the worktree has uncommitted, left by `session`. The sha, or None."""
    if not ask.git(wt, "status", "--porcelain", "--untracked-files=all").line:
        return None
    done = ask.git(wt, "add", "--all", act=True)
    if done.asked:
        done = ask.git(wt, "commit", "--quiet", "-m",
                       "chore(daw): checkpoint of %s left by %s" % (ticket, session), act=True,
                       timeout=120)
    if not done.asked:
        raise Refused("the checkpoint of what %s's worktree left could not be committed: %s"
                      % (ticket, done.failure))
    return ask.head(wt)


# ── Take, take over, release ────────────────────────────────────────────────

def spawn_heartbeat(wt, ticket, session):
    """The detached heartbeat: no shell, stdio on /dev/null, its own session."""
    try:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "heartbeat", ticket,
                          "--session", session, "--repo", wt],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
    except OSError:
        pass


@_refusing
def take(root, ticket, session, orphan=False, now=None, proc=None, host=None,
         spawn=spawn_heartbeat):
    """`daw take <ID>`: the ticket becomes this session's. Returns the sentence
    to print; raises Refused with the reason."""
    now = real_clock() if now is None else now
    proc = proc or ProcessTable()
    host = host or here()
    if not session_ok(session):
        raise Refused("--session takes the session id the session start printed "
                      "(letters, digits, dots, dashes, underscores)")
    live = read_live(root, session)
    if live is None:
        raise Refused("this session (%s) has no record of its process in "
                      ".daw-sessions/harness/: the session-start hook writes it. Start the "
                      "session with DAW's hooks installed." % session)
    wt, branch, tip = _locate(root, ticket)
    cfg = settings(wt)
    owner = owner_at(wt, "refs/remotes/%s/%s" % (REMOTE, branch), ticket) if tip \
        else owner_at(wt, "HEAD", ticket)
    previous = None
    if owner and owner.get("session") == session:
        if spawn and not _still_mine_any(pid_path(wt, ticket), proc):
            spawn(wt, ticket, session)       # its heartbeat had stopped: start it again
        return "%s is already this session's." % ticket
    if owner:
        try:
            hb_time = fetch_heartbeat(wt, ticket)[1]
        except ask.CouldNotAsk as why:
            # Origin's heartbeat could not be read: no heartbeat is not the same
            # as an unread one, and a live owner must not be judged orphaned.
            if not local_death(owner, proc, host):
                raise Refused("origin's heartbeat of %s could not be read, so whether its owner "
                              "(%s) is still working it is unknown: %s"
                              % (ticket, _clean(owner.get("session") or "unknown"), why))
            hb_time = None
        reason = orphaned(owner, hb_time, now, proc, host, cfg["lease-minutes"],
                          cfg["clock-tolerance-minutes"])
        if reason is None:
            raise Refused(refusal(ticket, owner, hb_time, now))
        if not orphan and not local_death(owner, proc, host):
            raise Refused(refusal(ticket, owner, hb_time, now, orphan_reason=reason))
        previous = (owner, reason)
    if previous:
        checkpoint(wt, ticket, previous[0].get("session") or "an unknown session")
    saved = []
    try:
        if previous:
            saved.append(_journal(wt, ticket, {
                "record": "attempt", "kind": "attempt", "ticket": ticket, "at": iso(now),
                "reason": previous[1], "previous_owner": previous[0], "by": session}))
        saved.append(_set_owner(wt, ticket, {
            "who": daw_receipt.author(wt), "session": session, "host": host,
            "pid": live["pid"], "pid_started": live["pid_started"], "taken_at": iso(now)}))
    except (OSError, ValueError) as exc:
        _put_back(saved)
        raise Refused("%s's state could not be written: %s" % (ticket, exc))
    try:
        before, after = _commit(wt, ticket, "\U0001f527 chore(daw): take %s (%s)"
                                % (ticket, session))
    except Refused:
        _put_back(saved)
        raise
    why = push(wt, branch, after)
    if why:
        _undo(wt, ticket, before, after)
        _put_back(saved)
        try:
            tip = fetch_branch(wt, branch)
            winner = owner_at(wt, tip, ticket) if tip else None
        except ask.CouldNotAsk:
            winner = None                # `why` says what is known of it
        if winner and winner != owner:
            raise Refused("%s is taken by %s: its push landed first. Nothing of this take "
                          "was kept." % (ticket, describe_owner(winner)))
        raise Refused("the take did not land: " + why)
    silent = beat(wt, ticket, session, now)
    if spawn:
        spawn(wt, ticket, session)
    note = " It was taken over: %s." % previous[1] if previous else ""
    if silent:
        note += " Its first heartbeat did not reach origin: %s." % silent.rstrip(".")
    return "%s is this session's (%s, on %s).%s" % (ticket, session, host, note)


def pid_path(root, ticket):
    return os.path.join(root, ".daw-sessions", "heartbeat", ticket + ".pid")


def stop_heartbeat(root, ticket, proc=None):
    """Remove the heartbeat's pid file and end its process, when it is still it."""
    proc = proc or ProcessTable()
    path = pid_path(root, ticket)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        os.unlink(path)
    except (OSError, ValueError):
        return
    pid = data.get("pid") if isinstance(data, dict) else None
    if isinstance(pid, int) and pid != os.getpid() and proc.started(pid) is not None \
            and proc.started(pid) == data.get("pid_started"):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


@_why_not
def end(root, ticket):
    """After the release has landed: the heartbeat stops and its ref goes."""
    stop_heartbeat(root, ticket)
    if has_origin(root):
        return delete_heartbeat(root, ticket)
    return None


@_refusing
def release(root, ticket, session, now=None):
    """`daw release <ID> --session S`: `owner` null on origin, the heartbeat
    gone. Only the owner's session releases a ticket somebody owns, so the
    session is always named and always compared."""
    if not session_ok(session):
        raise Refused("--session takes this session's id, as the session start printed it: "
                      "a ticket is released by the session that owns it.")
    wt, branch, tip = _locate(root, ticket)
    owner = owner_at(wt, "HEAD", ticket)
    if owner is not None:
        if owner.get("session") != session:
            raise Refused("%s is not this session's to release: it is taken by %s."
                          % (ticket, describe_owner(owner)))
        saved = [_set_owner(wt, ticket, None)]
        try:
            before, after = _commit(wt, ticket, "\U0001f527 chore(daw): release %s" % ticket)
        except Refused:
            _put_back(saved)
            raise
        why = push(wt, branch, after)
        if why:
            _undo(wt, ticket, before, after)
            _put_back(saved)
            raise Refused("the release did not land: " + why)
    why = end(wt, ticket)
    if why:
        raise Refused("%s is released, but %s" % (ticket, why))
    return "%s is released: nobody owns it." % ticket


@_why_not
def release_committed(root, ticket):
    """The closeout's release once the pull request is open (#104, C1): one
    commit of the ticket's committed state with `owner` null and nothing else,
    pushed. The working tree keeps the closing write. None, or the reason."""
    rel = _state_rel(ticket)
    if owner_at(root, "HEAD", ticket) is None:
        return None
    state = state_at(root, "HEAD", ticket)
    state["owner"] = None
    # Asked before anything moves: what cannot be answered stops it here.
    before, pushes = ask.head(root), has_origin(root)
    branch = daw_state.current_branch(root) if pushes else None
    blob_file = os.path.join(root, ".daw-sessions", "release-%s.%d.json" % (ticket, os.getpid()))
    index = blob_file + ".index"
    try:
        os.makedirs(os.path.dirname(blob_file), exist_ok=True)
        with open(blob_file, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        env = _git_env(GIT_INDEX_FILE=index)
        blob = ask.git(root, "hash-object", "-w", "--", blob_file, act=True).must()
        ask.git(root, "read-tree", "HEAD", act=True, env=env).must()
        ask.git(root, "update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, rel),
                act=True, env=env).must()
        tree = ask.git(root, "write-tree", act=True, env=env).must()
        after = ask.git(root, "commit-tree", tree, "-p", before, "-m",
                        "\U0001f527 chore(daw): release %s" % ticket, act=True,
                        timeout=120).must()
    except ask.CouldNotAsk as why:
        return "git could not commit the release: %s" % why
    finally:
        for path in (blob_file, index):
            try:
                os.unlink(path)
            except OSError:
                pass
    ask.git(root, "update-ref", "-m", "daw: release", "HEAD", after, before, act=True).must()
    staged = ask.git(root, "update-index", "--cacheinfo", "100644,%s,%s" % (blob, rel), act=True)
    why = None if staged.asked else str(staged.failure)
    if why is None and branch:
        why = push(root, branch, after)
        why = "the push to origin was rejected: " + why if why else None
    if why:
        _undo(root, ticket, before, after)
    return why


# ── The heartbeat process ────────────────────────────────────────────────────

def run_heartbeat(root, ticket, session, now=real_clock, proc=None, host=None,
                  sleep=time.sleep, poll=5):
    """Beat every `tickets.heartbeat-minutes` while this session owns the
    ticket; return the reason it stopped."""
    proc = proc or ProcessTable()
    host = host or here()
    path = pid_path(root, ticket)
    me = {"pid": os.getpid(), "pid_started": proc.started(os.getpid())}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _write(path, json.dumps(me))
    try:
        every = settings(root)["heartbeat-minutes"]
    except ask.CouldNotAsk as why:
        every = DEFAULTS["heartbeat-minutes"]
        ask.notice("the heartbeat of %s beats every %d minutes, the default" % (ticket, every), why)
    interval = every * 60
    while True:
        waited = 0
        while waited < interval:
            sleep(poll)
            waited += poll
            if not _still_mine(path, me):
                return "its pid file is gone: released"
        try:
            branch = ticket_branch(root, ticket)
            if not branch:
                continue
            tip = fetch_branch(root, branch)
            owner = owner_at(root, tip, ticket) if tip else None
        except ask.CouldNotAsk as why:
            ask.notice("the heartbeat of %s waits for its next beat" % ticket, why)
            continue                     # origin unreadable: try again at the next beat
        if owner is None or owner.get("session") != session:
            _drop(path)
            return "origin names another owner"
        if owner and local_death(owner, proc, host):
            _drop(path)
            return "the owner's process is gone"
        beat(root, ticket, session, now())


def _still_mine_any(path, proc):
    """Is the heartbeat recorded at `path` a running process?"""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return False
    pid = data.get("pid") if isinstance(data, dict) else None
    return proc.started(pid) is not None and proc.started(pid) == data.get("pid_started")


def _still_mine(path, me):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh) == me
    except (OSError, ValueError):
        return False


def _drop(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="daw_lease")
    sub = ap.add_subparsers(dest="cmd", required=True)
    hb = sub.add_parser("heartbeat", help="keep a taken ticket's heartbeat moving")
    hb.add_argument("ticket")
    hb.add_argument("--session", required=True)
    hb.add_argument("--repo", default=".")
    args = ap.parse_args(argv)
    if not daw_state.ticket_id_ok(args.ticket) or not session_ok(args.session):
        return 2
    run_heartbeat(os.path.abspath(args.repo), args.ticket, args.session)
    return 0


if __name__ == "__main__":
    sys.exit(ask.answered("daw lease", main))
