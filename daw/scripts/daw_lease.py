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
import json
import os
import signal
import socket
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import daw_branch  # noqa: E402
import daw_receipt  # noqa: E402
import daw_state  # noqa: E402
import daw_worker  # noqa: E402  (no credential in a journal line, #111)

def _git_env(**extra):
    """The environment as it is now, never prompting."""
    return dict(os.environ, GIT_TERMINAL_PROMPT="0", **extra)
REMOTE = "origin"
NETWORK_TIMEOUT = 180


def _git(root, *args, timeout=60, env=None):
    """(code, stdout, stderr) of git in `root`, never prompting: stdin closed."""
    try:
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, env=env or _git_env(), timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", "git %s did not finish in %ds" % (args[0] if args else "", timeout)
    except OSError as exc:
        return 127, "", str(exc)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def _clean(text, limit=200):
    """Text read from git or from origin, safe to print: no control characters."""
    return "".join(c if c.isprintable() else "?" for c in str(text))[:limit]


# ── The push ─────────────────────────────────────────────────────────────────

def has_origin(root):
    return _git(root, "remote", "get-url", REMOTE)[0] == 0


def push_argv(branch):
    """The push of the ticket branch: a plain fast-forward, never forced."""
    return ["push", REMOTE, "HEAD:refs/heads/" + branch]


def fetch_branch(root, branch):
    """Origin's tip of `branch`, fetched into `refs/remotes/origin/<branch>`:
    (sha or "" when origin has no such branch, None when origin cannot be read)."""
    code, out, _ = _git(root, "ls-remote", "--heads", REMOTE, "refs/heads/" + branch,
                        timeout=NETWORK_TIMEOUT)
    if code != 0:
        return None
    tip = out.split()[0] if out.split() else ""
    if tip:
        # The tip's object, so its subject and author can be named.
        _git(root, "fetch", "--quiet", "--no-tags", REMOTE,
             "+refs/heads/%s:refs/remotes/%s/%s" % (branch, REMOTE, branch),
             timeout=NETWORK_TIMEOUT)
    return tip


def describe(root, sha):
    """`<sha> ("<subject>", by <author>)` of a commit, cleaned for printing."""
    code, out, _ = _git(root, "log", "-1", "--format=%s%x00%an <%ae>", sha, "--")
    if code != 0 or "\x00" not in out:
        return sha[:12]
    subject, author = out.split("\x00", 1)
    return '%s ("%s", by %s)' % (sha[:12], _clean(subject), _clean(author))


def push(root, branch, local):
    """Push the ticket branch, whose tip is `local`. None when origin has it (or
    there is no origin to push to: see `no_origin`), else the reason it did not
    land. Never retried, never forced."""
    if not has_origin(root):
        return None
    code, _, _ = _git(root, *push_argv(branch), timeout=NETWORK_TIMEOUT)
    if code == 0:
        return None
    # The exit status says the push failed; origin says why it matters.
    tip = fetch_branch(root, branch)
    if tip == local:
        return None                      # it landed after all: the failure was elsewhere
    if tip is None:
        return ("origin could not be read after the push of %s failed, so DAW cannot tell "
                "whether it landed. Check the connection to origin and run the step again."
                % branch)
    if not tip:
        return ("origin refused the push of %s (a protection rule or a hook on origin, say). "
                "The ticket branch and refs/daw/heartbeat/* must accept your pushes "
                "(docs/INSTALL.md)." % branch)
    return ("origin's %s moved to %s, which this checkout does not have. Another session or "
            "machine wrote the ticket. Fetch it and read its state before going on; nothing "
            "was retried." % (branch, describe(root, tip)))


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
    has none or it is not a JSON object."""
    code, text, _ = _git(root, "show", "%s:%s" % (rev, _state_rel(ticket)))
    if code != 0:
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
    ("", None) when origin has none; (None, None) when origin cannot be read."""
    ref = heartbeat_ref(ticket)
    code, out, _ = _git(root, "ls-remote", REMOTE, ref, timeout=NETWORK_TIMEOUT)
    if code != 0:
        return None, None
    sha = out.split()[0] if out.split() else ""
    if not sha:
        _git(root, "update-ref", "-d", ref)
        return "", None
    code, _, _ = _git(root, "fetch", "--quiet", "--no-tags", REMOTE, "+%s:%s" % (ref, ref),
                      timeout=NETWORK_TIMEOUT)
    # A failed fetch leaves whatever an earlier one brought: that is no reading
    # of origin, and a stale beat must not age a live owner.
    here_sha, when = local_heartbeat(root, ticket)
    if code != 0 or here_sha != sha:
        return None, None
    return sha, when


def local_heartbeat(root, ticket):
    """(sha, commit time) of the heartbeat as last fetched here, or ("", None)."""
    code, out, _ = _git(root, "log", "-1", "--format=%H %ct", heartbeat_ref(ticket), "--")
    if code != 0 or len(out.split()) != 2:
        return "", None
    sha, when = out.split()
    return sha, int(when)


def beat(root, ticket, session, now):
    """Move origin's heartbeat one commit on: an empty tree, the previous beat as
    parent, the session in the message, stamped by `now`. None, or the reason."""
    sha, _ = fetch_heartbeat(root, ticket)
    if sha is None:
        return "origin could not be read"
    code, tree, err = _git(root, "mktree")
    if code != 0:
        return err or "git mktree failed"
    stamp = "@%d +0000" % int(now)
    env = _git_env(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    # Not signed: the heartbeat is no commit of the project, sits on no branch,
    # and a background process has nobody to answer a signing prompt.
    argv = ["commit-tree", "--no-gpg-sign", tree, "-m",
            "daw heartbeat %s session=%s" % (ticket, session)]
    if sha:
        argv[3:3] = ["-p", sha]
    code, new, err = _git(root, *argv, env=env)
    if code != 0:
        return err or "git commit-tree failed"
    code, _, _ = _git(root, "push", REMOTE, "%s:%s" % (new, heartbeat_ref(ticket)),
                      timeout=NETWORK_TIMEOUT)
    if code != 0:
        return "origin did not take the heartbeat"
    _git(root, "update-ref", heartbeat_ref(ticket), new)
    return None


def delete_heartbeat(root, ticket):
    """Remove `refs/daw/heartbeat/<ID>` from origin and from here."""
    ref = heartbeat_ref(ticket)
    _git(root, "update-ref", "-d", ref)
    code, out, _ = _git(root, "ls-remote", REMOTE, ref, timeout=NETWORK_TIMEOUT)
    if code == 0 and not out.strip():
        return None
    code, _, _ = _git(root, "push", REMOTE, ":" + ref, timeout=NETWORK_TIMEOUT)
    return None if code == 0 else "origin kept %s" % ref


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


def refusal(ticket, owner, heartbeat_time, now, orphan_reason=None):
    """What a session that is not the owner is told, with its remedies."""
    lines = ["%s is taken by %s; %s." % (ticket, describe_owner(owner),
                                        last_heartbeat(owner, heartbeat_time, now))]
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
    """The branch that names `ticket`: a local one, else (`remote`) origin's. None."""
    code, out, _ = _git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    names = matching_branches(out.splitlines() if code == 0 else [], ticket)
    if len(names) == 1:
        return names[0]
    if names or not remote:
        return None
    names = matching_branches(remote_heads(root)[0] or [], ticket)
    return names[0] if len(names) == 1 else None


def remote_heads(root):
    """(origin's branch names, None), or (None, git's reason) when origin
    cannot be read: one `ls-remote --heads` for every ticket of the repository."""
    code, out, err = _git(root, "ls-remote", "--heads", REMOTE, timeout=NETWORK_TIMEOUT)
    if code != 0:
        lines = [l.strip() for l in (err or "").splitlines() if l.strip()]
        said = [l for l in lines if l.startswith(("fatal:", "error:"))] or lines
        return None, _clean(said[0] if said else "git ls-remote exited %d" % code, 300)
    names = []
    for line in out.splitlines():
        ref = line.split()[-1] if line.split() else ""
        if ref.startswith("refs/heads/"):
            names.append(ref[len("refs/heads/"):])
    return names, None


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
    code, out, _ = _git(root, "for-each-ref", "--format=%(refname)", prefix)
    names = [ref for ref in (out.splitlines() if code == 0 else [])
             if "/" in ref[len(prefix):]
             and daw_branch.ticket_names_branch(ticket, ref[len(prefix):])]
    return names[0] if len(names) == 1 else None


def ticket_worktree(root, branch):
    """The worktree checked out on `branch`, or None."""
    code, out, _ = _git(root, "worktree", "list", "--porcelain")
    path = None
    for line in (out.splitlines() if code == 0 else []):
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == "branch refs/heads/" + branch and path:
            return path
    return None


class Refused(Exception):
    """A take or a release that stops, with the reason."""


def _checkout(root, branch, tip):
    """Put `root` on `branch`, from origin's `tip` when there is no local one."""
    if _git(root, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch)[0] == 0:
        code, _, err = _git(root, "checkout", "--quiet", branch)
    elif tip:
        code, _, err = _git(root, "checkout", "--quiet", "--no-track", "-b", branch, tip)
    else:
        raise Refused("neither this checkout nor origin has the branch %s" % branch)
    if code != 0:
        raise Refused("git could not check out %s: %s" % (branch, _clean(err, 300)))


def _catch_up(wt, branch, tip):
    """Bring the worktree's branch up to origin's tip, never over local work."""
    head = _head(wt)
    if not tip or head == tip or _git(wt, "merge-base", "--is-ancestor", tip, "HEAD")[0] == 0:
        return
    if _git(wt, "merge-base", "--is-ancestor", "HEAD", tip)[0] == 0:
        code, _, err = _git(wt, "merge", "--ff-only", "--quiet", tip)
        if code == 0:
            return
        raise Refused("git could not bring %s up to origin's %s: %s"
                      % (branch, tip[:12], _clean(err, 300)))
    raise Refused("%s here and on origin have diverged (origin is at %s). Settle them first."
                  % (branch, describe(wt, tip)))


# ── The write of a ticket: only its owner's session writes an owned ticket ───

def owner_on_origin(root, ticket):
    """The ticket's `owner` as origin's branch has it (fetched now), else as
    `HEAD` has it: with no origin, no branch, or an origin that cannot be read
    (the push that follows would fail then anyway). False when origin named its
    tip and the fetch did not bring it: every copy here is older than origin,
    so none of them says who owns the ticket now."""
    branch = daw_state.current_branch(root)
    tip = fetch_branch(root, branch) if branch and has_origin(root) else None
    if tip:
        # The tip ls-remote named, never `refs/remotes/origin/<branch>`, which a
        # fetch that failed after it leaves where it was.
        if _git(root, "cat-file", "-e", tip + "^{commit}")[0] != 0:
            return False
        return owner_at(root, tip, ticket)
    return owner_at(root, "HEAD", ticket)


def write_refusal(root, ticket, session, now=None):
    """Why `transition.py --write --session <session>` may not write `ticket`,
    or None (#167). The same rule as `release`: a ticket somebody owns is
    written only by its owner's session, named on the command line; a ticket
    nobody owns is written as before (#104, B1)."""
    owner = owner_on_origin(root, ticket)
    if owner is False:
        return ("origin's branch of %s could not be fetched, so who owns the ticket now is not "
                "known here and nothing is written: run it again when origin answers." % ticket)
    if owner is None:
        return None
    if session is None or not session_ok(session):
        return ("%s is taken by %s, and this write names %s. A taken ticket is written by "
                "the session that owns it: add `--session <id>`, with the id the session "
                "start printed." % (ticket, describe_owner(owner),
                                    "no session" if session is None
                                    else "a session id that is not one (%s)" % _clean(session)))
    if owner.get("session") != session:
        _, beat = local_heartbeat(root, ticket)
        now = real_clock() if now is None else now
        return ("this session (%s) does not own the ticket. %s"
                % (session, refusal(ticket, owner, beat, now)))
    return None


def _head(root):
    code, out, _ = _git(root, "rev-parse", "--verify", "--quiet", "HEAD")
    return out if code == 0 else None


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
    if tip is None:
        raise Refused("origin could not be read; check the connection and run it again")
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


def _commit(wt, ticket, message):
    """Commit the ticket's folder and nothing else. (before, after) heads."""
    rel = _rel(ticket)
    before = _head(wt)
    code, _, err = _git(wt, "add", "--", rel)
    if code == 0:
        code, _, err = _git(wt, "commit", "--quiet", "--only", "-m", message, "--", rel,
                            timeout=120)
    if code != 0:
        _git(wt, "reset", "--quiet", "--", rel)
        raise Refused("git could not commit %s's folder: %s" % (ticket, _clean(err, 300)))
    return before, _head(wt)


def _undo(wt, ticket, before, after):
    _git(wt, "update-ref", "-m", "daw: push rejected", "HEAD", before, after)
    _git(wt, "reset", "--quiet", "--", _rel(ticket))


def checkpoint(wt, ticket, session):
    """Commit what the worktree has uncommitted, left by `session`. The sha, or None."""
    code, out, _ = _git(wt, "status", "--porcelain", "--untracked-files=all")
    if code != 0 or not out.strip():
        return None
    code, _, err = _git(wt, "add", "--all")
    if code == 0:
        code, _, err = _git(wt, "commit", "--quiet", "-m",
                            "chore(daw): checkpoint of %s left by %s" % (ticket, session),
                            timeout=120)
    if code != 0:
        raise Refused("the checkpoint of what %s's worktree left could not be committed: %s"
                      % (ticket, _clean(err, 300)))
    return _head(wt)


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
        hb_sha, hb_time = fetch_heartbeat(wt, ticket)
        if hb_sha is None and not local_death(owner, proc, host):
            # Origin's heartbeat could not be read: no heartbeat is not the same
            # as an unread one, and a live owner must not be judged orphaned.
            raise Refused("origin's heartbeat of %s could not be read, so whether its owner "
                          "(%s) is still working it is unknown; run it again."
                          % (ticket, _clean(owner.get("session") or "unknown")))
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
        fetch_branch(wt, branch)
        winner = owner_at(wt, "refs/remotes/%s/%s" % (REMOTE, branch), ticket)
        if winner:
            raise Refused("%s is taken by %s: its push landed first. Nothing of this take "
                          "was kept." % (ticket, describe_owner(winner)))
        raise Refused("the take did not land: " + why)
    beat(wt, ticket, session, now)
    if spawn:
        spawn(wt, ticket, session)
    note = " It was taken over: %s." % previous[1] if previous else ""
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


def end(root, ticket):
    """After the release has landed: the heartbeat stops and its ref goes."""
    stop_heartbeat(root, ticket)
    if has_origin(root):
        return delete_heartbeat(root, ticket)
    return None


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


def release_committed(root, ticket):
    """The closeout's release once the pull request is open (#104, C1): one
    commit of the ticket's committed state with `owner` null and nothing else,
    pushed. The working tree keeps the closing write. None, or the reason."""
    rel = _state_rel(ticket)
    if owner_at(root, "HEAD", ticket) is None:
        return None
    code, text, err = _git(root, "show", "HEAD:" + rel)
    if code != 0:
        return "git could not read the committed state: %s" % _clean(err, 300)
    state = json.loads(text)
    state["owner"] = None
    blob_file = os.path.join(root, ".daw-sessions", "release-%s.%d.json" % (ticket, os.getpid()))
    index = blob_file + ".index"
    try:
        os.makedirs(os.path.dirname(blob_file), exist_ok=True)
        with open(blob_file, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        code, blob, err = _git(root, "hash-object", "-w", "--", blob_file)
        env = _git_env(GIT_INDEX_FILE=index)
        steps = [("read-tree", "HEAD"),
                 ("update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, rel))]
        for argv in steps:
            if code != 0:
                break
            code, _, err = _git(root, *argv, env=env)
        tree = ""
        if code == 0:
            code, tree, err = _git(root, "write-tree", env=env)
        before = _head(root)
        if code == 0:
            code, after, err = _git(root, "commit-tree", tree, "-p", before, "-m",
                                    "\U0001f527 chore(daw): release %s" % ticket, timeout=120)
    finally:
        for path in (blob_file, index):
            try:
                os.unlink(path)
            except OSError:
                pass
    if code != 0:
        return "git could not commit the release: %s" % _clean(err, 300)
    _git(root, "update-ref", "-m", "daw: release", "HEAD", after, before)
    _git(root, "update-index", "--cacheinfo", "100644,%s,%s" % (blob, rel))
    if not has_origin(root):
        return None
    branch = daw_state.current_branch(root)
    why = push(root, branch, after) if branch else None
    if why:
        _git(root, "update-ref", "-m", "daw: push rejected", "HEAD", before, after)
        _git(root, "reset", "--quiet", "--", rel)
        return "the push to origin was rejected: " + why
    return None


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
    interval = settings(root)["heartbeat-minutes"] * 60
    while True:
        waited = 0
        while waited < interval:
            sleep(poll)
            waited += poll
            if not _still_mine(path, me):
                return "its pid file is gone: released"
        branch = ticket_branch(root, ticket)
        tip = fetch_branch(root, branch) if branch else None
        if tip is None:
            continue                     # origin unreadable: try again at the next beat
        owner = owner_at(root, "refs/remotes/%s/%s" % (REMOTE, branch), ticket) if tip else None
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
    sys.exit(main())
