"""#285: a step that came up halfway is earned where the ticket stands.

An edge passed a gate because no file the ticket named owed its step. Then CODE
goes to write a sensitive file: the write hook refuses it, naming the step and
its commands, until the threat model is made. `transition.py --claim` earns the
gate in CODE, VERIFY or CLOSEOUT, and nothing else of the ticket moves. The
journal and `history.md` say which step, when and which file.

The tickets are walked by the real scripts, in repositories with a bare `origin`,
and `daw verify` runs on a clone, as CI does. No model and no forge.
"""
import importlib.util
import json
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_added_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load("test_steps_real")            # a ticket walked by hand, and what changed in it
F = _load("test_specs_fix")             # a BUG's documents, its scan and its reports
S, G, vt = R.S, R.S.G, R.vt
P, V, D = F.P, F.V, F.D
TICKET, BRANCH, CODE, LOGIN = F.TICKET, F.BRANCH, "app/export.py", "src/auth/login.py"
THREAT = "docs/daw/security/threat-%s.md" % TICKET
VERDICT = """# Verify FIX-001

## Criteria
- AC-01: PASSED
- AC-02: PASSED

## Steps
- Step 1: PASSED
- Step 2: PASSED

## Tests
- Test 1 (test_header): passed
- Test 2 (test_empty, a missing file): passed
- Test 3 (sad path, an invalid byte): passed

## Lint
No linter is configured in this project.

## Coverage
- Line: 91%
- Branch: 85%
- Function: 88%

## Security
Medium: 0, High: 0, Critical: 0

## Verdict
PASSED
"""


def writes(repo, rel):
    """What the write hook says of a write of `rel`: "" when it goes through."""
    r = P.hook(repo, "pre", rel)
    assert r.returncode in (0, 2), r.stderr
    return r.stderr if r.returncode else ""


def added(repo):
    """The `step-added` records of the ticket's journal."""
    return [e for e in P.journal(repo) if e.get("record") == "step-added"]


def claim(repo, *gates):
    return P.transition(repo, *[word for gate in gates for word in ("--claim", gate)], "--write")


def to(repo, phase):
    return P.transition(repo, "--to", phase, "--action", "on: " + phase, "--write")


def threat_model(repo):
    """The model of the login, made and validated. The ticket has no Spec, so it
    is checked against the files of its cause, and names one of them."""
    P.write(repo, THREAT, P._fixture('cat > "$VTM/threat-FEAT-001.md" <<\'TMEOF\'', "TMEOF")
            .replace("FEAT-001", TICKET).replace("app/routes/public.py", LOGIN)
            .replace("docs/daw/specs/spec-%s.md" % TICKET, F.RCA)
            .replace("| Block 1 |", "| `%s` calls it |" % CODE))
    P.ok(F.validate(repo, "validate_threat.py", THREAT))


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """A BUG in CODE whose cause names plain code, so it passed `spec` and
    `threat`, with its fix committed and the gates of CODE earned."""
    def walk(repo):
        F.to_define(repo, "BUG")
        P.write(repo, F.RCA, F.with_line(F.RCA_TEXT) + "\n## Files\n- %s\n- %s\n" % (CODE, F.TEST))
        F.approve_define(repo)
        P.ok(to(repo, "CODE"))
        F.reports(repo, "BUG")
        G.hooks_pass(repo)
    return F.built(tmp_path_factory, "steps-added", walk)


@pytest.fixture()
def bug(built, tmp_path, monkeypatch):
    return V.copy_of(built, tmp_path, monkeypatch)


# ── C1: the write is stopped, and goes on once the threat model is made ──────

def test_c1_the_write_is_stopped_and_goes_on_in_the_same_ticket_and_branch(bug):
    before = V.state(bug)
    assert before["history"][-2]["passed"] == S.whys("BUG", "spec", "threat")
    assert writes(bug, CODE) == ""
    said = writes(bug, LOGIN)
    for word in ("`%s` owes a threat model (the step `threat`)" % LOGIN,
                 "sensitive: the built-in rule `**/*auth*/**`",
                 "`python3 .daw/scripts/validate_threat.py %s --tier BUG`" % THREAT,
                 "`python3 .daw/scripts/transition.py --claim threat --write`",
                 "earn it here, in CODE", "It owes `spec` too"):
        assert word in said, said or "the write of %s went through" % LOGIN
    # Stopped again for as long as nobody makes it, and the state did not move.
    assert writes(bug, LOGIN) == said and V.state(bug) == before
    r = claim(bug, "threat")
    assert r.returncode == 2 and "there is no threat model to claim it for" in r.stderr, r.stderr
    threat_model(bug)
    assert writes(bug, LOGIN) == said
    P.ok(claim(bug, "threat"))
    G.hooks_pass(bug)
    assert writes(bug, LOGIN) == ""
    now = V.state(bug)
    event = now["history"].pop()
    assert (event["from"], event["to"], event["action"]) == ("CODE", "CODE", "claim: threat")
    assert now == dict(before, gates=dict(before["gates"], threat=True))
    assert P.git(bug, "branch", "--show-current") == BRANCH
