"""#261: a ticket is opened with a type, walks what it owes, and every rule holds.

C2 is the whole flow: a bug in one plain file, from an issue typed Bug on the
forge to its close, through the real scripts. Nobody names its type on the
command line, nothing asks it for a Spec, and the history says so.

C9 is the list of every rule of #258 to #261: each has a fault in
`scripts/mutate.py` that still applies, and a line in `scripts/catchers.d/`
that names a test which is there. That the test goes red is what `mutate.py`
measures; here nothing runs it, and nothing needs a network or a model.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_run_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── C2: a bug in one plain file, from the issue to its close ─────────────────

ISSUE = 12
TICKET, BRANCH = "FIX-12", "fix/FIX-12-export-header"
URL = "https://github.com/o/first/issues/12"
CODE, TEST = "app/export.py", "tests/test_export.py"
RCA = "docs/daw/specs/rca-FIX-12.md"
OWED = ["cause", "test-first", "bug-test", "sast", "commit", "pr"]


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args], cwd=str(repo), capture_output=True,
                          text=True, timeout=300)


def steps(printed):
    """The steps `daw steps` says are owed, in its order."""
    return re.findall(r"^([a-z][a-z-]*) {2,}(?!decided)\S", printed, re.M)


@pytest.fixture(scope="module")
def bug(tmp_path_factory):
    """`(its folder, the helpers that walked it, what each command printed)`."""
    base = tmp_path_factory.mktemp("bug")
    F = _load("test_specs_fix")
    V, P = F.V, F.P
    said = {}
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as mp:
        V.D._set_env(base / "home", mp)
        repo = P.make_repo(base)
        F.TICKET = P.TICKET = V.TICKET = V.D.TICKET = TICKET
        fakes, routes = _load("test_specs_flow").stand_ins(base, mp, (BRANCH,))
        answers = {r: {"out": json.dumps([{"number": 1, "state": "OPEN"}])}
                   if r.startswith("pr list") else
                   {"out": json.dumps({"state": "OPEN", "headRefName": BRANCH})} for r in routes}
        answers["issue view 12"] = {"out": json.dumps({"number": ISSUE, "url": URL})}
        answers["api --hostname github.com repos/o/first/issues/12"] = {
            "out": json.dumps({"number": ISSUE, "html_url": URL, "type": {"name": "Bug"}})}
        fakes.add("gh", answers)

        said["new"] = daw(repo, "new", "--title", "the header", "--issue", str(ISSUE))
        assert said["new"].returncode == 0, said["new"].stderr
        said["box"] = daw(repo, "steps", "--type", "BUG", "--file", CODE)
        P.ok(P.transition(repo, "--to", "CLASSIFY", "--action", "classify: the header", "--write"))
        P.write(repo, ".daw-work/context-check-%s.md" % TICKET, "Nothing to report.\n")
        P.ok(P.transition(repo, "--to", "DEFINE", "--type", "BUG", "--ticket", TICKET, "--title",
                          "the header", "--branch-name", "export-header", "--file", CODE,
                          "--action", "classified: a bug", "--write"))
        # DEFINE: the cause, which names the file.
        P.write(repo, RCA, F.with_line(F.RCA_TEXT.replace("FIX-001", TICKET))
                + "\n## Files\n- %s\n- %s\n" % (CODE, TEST))
        P.ok(F.validate(repo, "validate_prd.py", RCA, "BUG"))
        V.commit_mine(repo, "docs: the root cause")
        P.ok(P.transition(repo, "--claim", "define", "--write"))
        P.ok(P.transition(repo, "--to", "PLAN", "--action", "approved", "--write"))
        # PLAN owes nothing: it is passed.
        P.ok(P.transition(repo, "--to", "CODE", "--action", "nothing to plan", "--write"))
        said["steps"] = daw(repo, "steps", TICKET)
        # CODE: its test and SAST are owed, and each gate refuses until it is earned.
        said["early"] = P.transition(repo, "--to", "VERIFY", "--action", "done", "--write")
        F.reports(repo, "BUG")
        P.ok(P.transition(repo, "--to", "VERIFY", "--action", "implemented", "--write"))
        P.ok(P.transition(repo, "--to", "CLOSEOUT", "--action", "nothing to verify", "--write"))
        said["open"] = P.transition(repo, "--to", "IDLE", "--action", "closed", "--write")
        if P.git(repo, "status", "--porcelain"):
            P.git(repo, "commit", "-q", "-a", "-m", "fix: the header")
        P.ok(P.transition(repo, "--claim", "commit", "--write"))
        P.git(repo, "push", "-q", "origin", "HEAD")
        P.ok(P.transition(repo, "--claim", "pr", "--write"))
        P.ok(P.transition(repo, "--to", "IDLE", "--action", "closed", "--write"))
        said["asked"] = fakes.calls("gh")
    return base, V, said


def test_c2_the_issue_says_it_is_a_bug_and_nobody_else_has_to(bug):
    base, V, said = bug
    assert said["new"].stdout.splitlines()[0] == TICKET
    record = V.git(base, "--git-dir", "origin.git", "show", "daw/tickets:daw/tickets/FIX-12.md")
    assert "- Tier: BUG" in record.splitlines() and "- Issue: " + URL in record.splitlines()


def test_c2_it_owes_its_cause_its_test_sast_the_commit_and_the_pull_request(bug):
    base, V, said = bug
    assert said["steps"].returncode == 0, said["steps"].stderr
    assert steps(said["steps"].stdout) == OWED, said["steps"].stdout
    assert steps(said["box"].stdout) == OWED, said["box"].stdout
    repo = base / "first"
    with open(repo / "daw/tickets" / TICKET / "state.json", encoding="utf-8") as fh:
        saved = json.load(fh)
    moved = [e for e in saved["history"] if e["from"] != e["to"]]
    assert [e["to"] for e in moved] == ["CLASSIFY", "DEFINE", "PLAN", "CODE", "VERIFY",
                                        "CLOSEOUT", "IDLE"]
    assert {e["to"]: [p["gate"] for p in e["passed"]] for e in moved if "passed" in e} == {
        "CODE": ["spec", "threat"], "CLOSEOUT": ["verify"]}
    # What it owes, it was asked for.
    assert said["early"].returncode == 2 and "gate" in said["early"].stderr
    assert said["open"].returncode == 2 and "commit" in said["open"].stderr
    claimed = {g for e in saved["history"] for g in e.get("gates") or ()}
    assert not claimed & {"spec", "threat", "verify"}, claimed


def test_c2_it_has_no_spec_and_daw_verify_passes_it(bug, monkeypatch, tmp_path):
    base, V, said = bug
    written = [n for _, _, names in os.walk(base / "first" / "docs") for n in names]
    assert "rca-FIX-12.md" in written
    assert not [n for n in written if n.startswith(("spec-", "fix-", "threat-", "verify-"))], written
    V.D._set_env(base / "home", monkeypatch)
    pushed = tmp_path / "ci"
    V.git(tmp_path, "clone", "-q", "--branch", BRANCH, str(base / "origin.git"), str(pushed))
    r = V.D.verify(pushed, branch=BRANCH, today=None)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]


def test_c2_the_forge_is_asked_twice_about_the_issue_and_told_nothing(bug):
    asked = [c for c in bug[2]["asked"] if c[0] != "pr"]
    assert asked == [["issue", "view", "12", "--json", "number,url"],
                     ["api", "--hostname", "github.com", "repos/o/first/issues/12"]]
