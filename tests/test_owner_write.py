"""#167: a session that does not own a ticket cannot write it, hook or no hook.

`transition.py --write` checks the ticket's owner on origin itself, with the
session the command names (`--session`), so a second clone with no hook is
held the same as one under the hooks. Every test runs against a local bare
repository standing in for origin and two clones standing in for two
machines, with the fake clock and process table of `test_ticket_lease.py`.
No hook runs unless a test calls it, and no model.
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_ticket_lease import (  # noqa: E402,F401  (`env` is a fixture)
    BRANCH, DAW, GRAPH, ROOT, STATE, TICKET, TRANSITION, Clock, Procs, daw_lease, env, git,
    live, origin_state, two_machines)


def run(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def origin_refs(origin):
    """What origin holds of the ticket: its branch's tip and its heartbeat."""
    return (git(origin, "rev-parse", "refs/heads/" + BRANCH),
            git(origin, "for-each-ref", "--format=%(objectname)",
                "refs/daw/heartbeat/" + TICKET))


def taken_by_a(tmp_path, b_fresh=True):
    """FEAT-007 owned by session A; clone B on its branch, as of before the
    take (a stale HEAD that names no owner) or after it."""
    origin, a, b = two_machines(tmp_path)
    if not b_fresh:
        git(b, "checkout", "-q", "-b", BRANCH, "origin/" + BRANCH)
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", now=Clock()(), proc=Procs(), host="host-a",
                   spawn=None)
    if b_fresh:
        git(b, "fetch", "-q", "origin")
        git(b, "checkout", "-q", "-b", BRANCH, "origin/" + BRANCH)
    return origin, a, b


PAUSE = ("--to", "IDLE", "--action", "pause: later", "--write")


# ── C1: another session is refused, naming the owner, and origin is untouched ─

@pytest.mark.parametrize("b_fresh", [True, False], ids=["fetched", "stale-head"])
def test_c1_another_session_is_refused_naming_the_owner(tmp_path, env, b_fresh):
    origin, _, b = taken_by_a(tmp_path, b_fresh)
    before = origin_refs(origin)
    state_before = (b / STATE).read_text()
    r = run(b, *PAUSE, "--session", "session-b")
    assert r.returncode == 2, r.stdout + r.stderr
    said = r.stderr
    assert said.startswith("daw-transition: "), said
    assert "taken by t <t@t> (session session-a, on host-a)" in said, said
    assert "daw take --orphan FEAT-007" in said, said
    assert origin_refs(origin) == before
    assert origin_state(origin)["owner"]["session"] == "session-a"
    # Nothing was written here either: not the state, not a commit.
    assert (b / STATE).read_text() == state_before
    assert git(b, "status", "--porcelain", "--", "daw/") == ""


# ── C2: a write that names no session is refused, and told how to name it ────

@pytest.mark.parametrize("flags", [(), ("--session", "bad/id"), ("--session", "")],
                         ids=["none", "not-an-id", "empty"])
def test_c2_a_write_that_names_no_session_is_refused_with_the_flag(tmp_path, env, flags):
    origin, a, b = taken_by_a(tmp_path)
    for repo in (b, a):                  # the owner's own clone too: it must name itself
        before = origin_refs(origin)
        r = run(repo, *PAUSE, *flags)
        assert r.returncode == 2, r.stdout + r.stderr
        said = r.stderr
        assert "add `--session <id>`" in said and "the session start printed" in said, said
        assert "taken by t <t@t> (session session-a, on host-a)" in said, said
        assert origin_refs(origin) == before
        assert git(repo, "status", "--porcelain", "--", "daw/") == ""


# ── C3: the owner, naming its own session, writes as before ──────────────────

@pytest.mark.parametrize("where", ["a", "b"], ids=["its-clone", "a-second-clone"])
def test_c3_the_owner_with_its_own_session_writes_as_today(tmp_path, env, where):
    origin, a, b = taken_by_a(tmp_path)
    repo = a if where == "a" else b
    r = run(repo, *PAUSE, "--session", "session-a")
    assert r.returncode == 0, r.stdout + r.stderr
    state = origin_state(origin)
    assert state["phase"] == "IDLE" and state["owner"] is None
    assert git(origin, "rev-parse", "refs/heads/" + BRANCH) == \
        git(repo, "rev-parse", "refs/heads/" + BRANCH)
    assert origin_refs(origin)[1] == ""          # the pause released it: no heartbeat


# ── C4: the four spellings #142's review found, run for real, change nothing ─

PY = "'%s'" % sys.executable
T = "%s '%s' --graph '%s'" % (PY, TRANSITION, GRAPH)
D = "%s '%s'" % (PY, DAW)
SPELLINGS = {
    # (a) the order of the arguments: the flag's value before the ticket.
    "argument-order": D + " release --session session-b FEAT-007",
    # (b) two commands in one line: a take, then the write.
    "two-commands": D + " take --session session-b FEAT-007; "
                    + T + " --to IDLE --action 'pause: later' --write --session session-b",
    # (c) a separator inside quotes, before --write.
    "quoted-separator": T + " --to IDLE --action 'pause: a; b' --write --session session-b",
    # (d) a release from a clone that has only fetched origin.
    "fetched-only": D + " release FEAT-007 --session session-b",
}


def test_c4_each_spelling_from_142_changes_nothing_on_origin(tmp_path, env):
    for spelling in sorted(SPELLINGS):
        _spelling_changes_nothing(tmp_path / spelling, spelling)


def _spelling_changes_nothing(tmp_path, spelling):
    tmp_path.mkdir()
    if spelling == "fetched-only":
        origin, a, b = two_machines(tmp_path)
        live(a, "session-a")
        daw_lease.take(str(a), TICKET, "session-a", now=Clock()(), proc=Procs(),
                       host="host-a", spawn=None)
        git(b, "fetch", "-q", "origin")
        assert git(b, "for-each-ref", "refs/heads/" + BRANCH) == ""
    else:
        origin, a, b = taken_by_a(tmp_path)
    live(b, "session-b")
    before = origin_refs(origin)
    assert before[1], "A's take left a heartbeat on origin"
    # No hook: the shell runs the line as it is, in clone B.
    r = subprocess.run(["bash", "-c", SPELLINGS[spelling]], capture_output=True, text=True,
                       cwd=str(b))
    said = r.stderr
    assert r.returncode != 0, (spelling, r.stdout + said)
    assert "taken by t <t@t> (session session-a, on host-a)" in said, (spelling, said)
    if "transition.py" in SPELLINGS[spelling]:
        # The write itself is refused, not only the take before it.
        assert "daw-transition: this session (session-b) does not own the ticket" in said, \
            (spelling, said)
    assert origin_refs(origin) == before, spelling
    assert origin_state(origin)["owner"]["session"] == "session-a", spelling


# ── C5: a ticket nobody owns is written as before, with or without a session ─

@pytest.mark.parametrize("flags", [(), ("--session", "session-b")], ids=["none", "named"])
def test_c5_an_unowned_ticket_is_written_without_a_session(tmp_path, env, flags):
    origin, a, _ = two_machines(tmp_path)
    assert origin_state(origin).get("owner") is None
    r = run(a, *PAUSE, *flags)
    assert r.returncode == 0, r.stdout + r.stderr
    assert origin_state(origin)["phase"] == "IDLE"
    assert git(origin, "rev-parse", "refs/heads/" + BRANCH) == \
        git(a, "rev-parse", "refs/heads/" + BRANCH)


# ── C6: the hook binds --session to the event's session, and every rule has a
#        fault the suite catches ──────────────────────────────────────────────

GATE = os.path.join(ROOT, "daw", "scripts", "hook-gate.py")
MOVE = "python3 .daw/scripts/transition.py --to PLAN --action 'prd approved' --write"


def hook(repo, command, session):
    event = {"session_id": session, "tool_name": "Bash", "tool_input": {"command": command}}
    return subprocess.run([sys.executable, GATE, "--mode", "pre", "--dialect", "standard",
                           "--graph", GRAPH, "--repo", str(repo)], input=json.dumps(event),
                          capture_output=True, text=True, cwd=str(repo))


def test_c6_the_hook_refuses_a_transition_that_names_another_session(tmp_path, env):
    _, a, _ = taken_by_a(tmp_path)
    # Session B copies the owner's id into the flag: refused, in every spelling.
    for flags in ("--session session-a", "--session=session-a", "--sess session-a"):
        r = hook(a, "%s %s" % (MOVE, flags), "session-b")
        assert r.returncode == 2 and "names a session that is not this one" in r.stderr, \
            (flags, r.stderr)
    # The owner naming itself passes the hook.
    assert hook(a, MOVE + " --session session-a", "session-a").returncode == 0


RULES_167 = (
    "transition.py does not check the owner before a write",
    "a write that names no session passes on an owned ticket",
    "the owner of a write is read from HEAD instead of origin's branch",
    "a write reads the owner off a stale ref when the fetch of origin's tip fails",
    "a refused resume leaves the ticket's branch checked out",
    "a write names another session's id and passes",
    "the hooks let transition.py name another session",
)


def test_c6_every_rule_has_a_mutation_in_the_list():
    import re
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in RULES_167 if r not in listed]
    assert not missing, "rules of #167 with no fault in scripts/mutate.py: %s" % missing
    with open(os.path.join(ROOT, "scripts", "totals.d", "167.txt"), encoding="utf-8") as fh:
        assert "mutations +%d" % len(RULES_167) in fh.read()


# ── The review of #177: a refusal leaves nothing behind it ───────────────────

def test_a_refused_resume_leaves_the_checkout_where_it_was(tmp_path, env):
    origin, a, b = two_machines(tmp_path)
    assert run(a, *PAUSE).returncode == 0            # paused, nobody owns it
    git(b, "fetch", "-q", "origin")
    git(b, "branch", "-q", BRANCH, "origin/" + BRANCH)
    assert git(b, "symbolic-ref", "--short", "HEAD") == "main"
    # A takes it again, on origin; B's branch still has it paused and unowned.
    git(a, "checkout", "-q", BRANCH)
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", now=Clock()(), proc=Procs(), host="host-a",
                   spawn=None)
    before = origin_refs(origin)
    r = run(b, "--resume", TICKET, "--write", "--session", "session-b")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "taken by t <t@t> (session session-a, on host-a)" in r.stderr, r.stderr
    assert git(b, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(b, "status", "--porcelain") == ""
    assert origin_refs(origin) == before


def test_a_fetch_that_fails_after_ls_remote_does_not_read_a_stale_owner(tmp_path, env,
                                                                         monkeypatch):
    # B's branch and its origin/ ref are both from before A's take: neither
    # names an owner. ls-remote answers with A's tip; the fetch of it fails.
    _, _, b = taken_by_a(tmp_path, b_fresh=False)
    real = daw_lease.ask.git

    def no_fetch(root, *args, **kw):
        if args and args[0] == "fetch":
            return daw_lease.ask.Answer("git fetch origin", why="fatal: the network went away",
                                        how="Try again")
        return real(root, *args, **kw)

    monkeypatch.setattr(daw_lease.ask, "git", no_fetch)
    said = daw_lease.write_refusal(str(b), TICKET, "session-b")
    assert said and "`git fetch origin` could not be asked: fatal: the network went away" in said
    assert "who owns %s now is not known here, so nothing is written" % TICKET in said, said
