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


# ── C2: what was done before it stays, and the record names the file ─────────

def receipts(repo):
    folder = P.folder(repo) / "receipts"
    return {name: (folder / name).read_bytes() for name in P.receipt_names(repo)}


def committed(repo):
    return P.git(repo, "rev-list", "--reverse", "HEAD").split()


def the_spec(repo):
    """The fix-plan of the login, validated and scanned."""
    P.write(repo, F.PLAN, F.fix_plan().replace("src/config/loader.ts", LOGIN))
    P.ok(F.validate(repo, "validate_spec.py", F.PLAN))
    F.scan(repo)


@pytest.fixture(scope="module")
def closed(built, tmp_path_factory):
    """The BUG walked to its close: the login asked for, in CODE, a threat model
    and then a Spec. With what it held before the step came up."""
    base = tmp_path_factory.mktemp("steps-added-closed")
    with pytest.MonkeyPatch.context() as mp:
        repo = V.copy_of(built, base, mp)
        _load("test_specs_flow").stand_ins(base, mp, (BRANCH,))
        P.write(repo, ".daw-work/review-block-1.md", "verifier: PASS\narch: PASS\n")
        P.ok(P.transition(repo, "--block", "1/2", "--write"))
        before = {"state": V.state(repo), "commits": committed(repo), "receipts": receipts(repo),
                  "journal": P.journal(repo)}
        assert "owes a threat model" in writes(repo, LOGIN)
        threat_model(repo)
        P.ok(claim(repo, "threat"))
        P.write(repo, LOGIN, "def login():\n    return 1\n")
        V.commit_mine(repo, "fix: the login")
        before["asked"] = to(repo, "VERIFY")
        the_spec(repo)
        P.ok(claim(repo, "spec"))
        before["after"] = V.state(repo)
        G.hooks_pass(repo)
        V.commit_mine(repo, "docs: the fix-plan")
        P.ok(to(repo, "VERIFY"))
        P.write(repo, "docs/daw/reports/verify-%s.md" % TICKET, VERDICT)
        P.ok(F.validate(repo, "validate_verify.py", "docs/daw/reports/verify-%s.md" % TICKET))
        V.commit_mine(repo, "docs: the verdict")
        P.ok(claim(repo, "verify"))
        P.ok(to(repo, "CLOSEOUT"))
        if P.git(repo, "status", "--porcelain"):
            P.git(repo, "commit", "-q", "-a", "-m", "fix: the header")
        P.ok(claim(repo, "commit"))
        P.git(repo, "push", "-q", "origin", "HEAD")
        P.ok(claim(repo, "pr"))
        P.ok(to(repo, "IDLE"))
        G.hooks_pass(repo)
        P.git(repo, "push", "-q", "origin", "HEAD")
    return base, before


def test_c2_its_earlier_commits_receipts_and_marker_are_the_same_ones(closed):
    base, before = closed
    repo = base / "w" / "first"
    assert V.state(repo)["phase"] == "IDLE"
    assert committed(repo)[:len(before["commits"])] == before["commits"]
    held = receipts(repo)
    assert before["receipts"] and {n: held[n] for n in before["receipts"]} == before["receipts"]
    assert P.journal(repo)[:len(before["journal"])] == before["journal"]
    assert not [e for e in P.journal(repo) if e.get("record") == "spent"]
    # It never went back, and the claims moved the gates and nothing else.
    saved = V.state(repo)
    assert G.phases(saved) == G.FULL
    was, now = before["state"], dict(before["after"])
    assert now.pop("history")[:len(was["history"])] == was["history"] and was["block"] == "1/2"
    assert now == dict({k: v for k, v in was.items() if k != "history"},
                       gates=dict(was["gates"], spec=True, threat=True))


def test_c2_the_record_says_which_file_asked_for_it(closed):
    base, before = closed
    repo = base / "w" / "first"
    record, = added(repo)
    at = record.pop("at")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", at)
    assert record == {"record": "step-added", "steps": ["spec", "threat"], "path": LOGIN,
                      "rule": "sensitive: the built-in rule `**/*auth*/**`", "phase": "CODE",
                      "ticket": TICKET}
    lines = [ln for ln in (P.folder(repo) / "history.md").read_text(encoding="utf-8").splitlines()
             if ln.startswith("- ")]
    line = "- %s · step added in CODE · spec, threat · %s [%s]" % (at, record["rule"], LOGIN)
    assert line in lines
    # In its place: after the edge that passed it, and before the claim that earned it.
    edge, = [i for i, ln in enumerate(lines) if " · PLAN → CODE · " in ln]
    claims = [i for i, ln in enumerate(lines) if " · CODE → CODE · " in ln]
    assert edge < claims[0] < lines.index(line) < claims[1], lines
    assert "· passed: spec (" in lines[edge]
    # The edge out of CODE asked for the Spec, and said how to earn it there.
    asked = before["asked"]
    assert asked.returncode == 2
    for word in ("PLAN->CODE was taken", "owes `spec`", "[%s]" % LOGIN, "Earn it in CODE",
                 "validate_spec.py %s --tier BUG" % F.PLAN, "impact_scan.py --validate",
                 "--claim spec --write", "Go back to PLAN"):
        assert word in asked.stderr, asked.stderr


def test_c2_daw_verify_passes_it_on_a_clone(closed, tmp_path, monkeypatch):
    base, _ = closed
    D._set_env(base / "w" / "home", monkeypatch)
    there = tmp_path / "ci"
    P.git(tmp_path, "clone", "-q", "--branch", BRANCH, str(base / "w" / "origin.git"), str(there))
    r = D.verify(there, branch=BRANCH, today=None)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
    # The scan that the claim of the Spec read is in its evidence, as its edge leaves it.
    assert (P.folder(there) / "evidence" / ("impact-scan-%s.md" % TICKET)).is_file()
    # A record nobody wrote in the journal is one `history.md` does not say.
    path = P.folder(there) / "journal.jsonl"
    path.write_text("".join(ln for ln in path.read_text(encoding="utf-8").splitlines(True)
                            if "step-added" not in ln), encoding="utf-8")
    r = D.verify(there, branch=BRANCH, today=None)
    assert r.returncode == 1 and "history.md" in r.stdout
