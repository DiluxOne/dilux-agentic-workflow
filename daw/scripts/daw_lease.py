#!/usr/bin/env python3
"""Who works a ticket, across machines (#104): the push, the owner, the lease.

Every rule of a reservation lives here, so `transition.py`, `daw.py` and the
hooks share one source:

- **The push.** Each folder commit DAW makes is pushed to origin's ticket
  branch, never forced. A failed push is judged by git's exit status and by
  re-reading origin afterwards, never by git's error text: when origin's tip is
  not the commit just made, the push was rejected.

Git runs as an argument list, stdin closed, with no terminal prompt and a
timeout, in the shape `transition.py` uses.
"""
import os
import subprocess

_GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0")
REMOTE = "origin"
NETWORK_TIMEOUT = 180


def _git(root, *args, timeout=60, env=None):
    """(code, stdout, stderr) of git in `root`, never prompting: stdin closed."""
    try:
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, env=env or _GIT_ENV, timeout=timeout)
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
