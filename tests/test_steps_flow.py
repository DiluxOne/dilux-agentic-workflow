"""#286: the whole flow of a ticket whose steps and screens are asked by its diff.

One BUG over plain code, in a repository with `tests.levels.e2e` set up. In CODE
it goes to write a login: the write is stopped (#285) until its threat model is
made, and its Spec is earned where the ticket stands. A shell command changes a
screen no document names. Another ticket's work lands on the default branch and
is merged, and owes nothing of this one (#284). VERIFY does not close on the
screen with no e2e test (#286); once it has one the ticket closes, and `daw
verify` passes on a clone, as CI runs it.

The scripts are the real ones, with a bare `origin`. What would leave this
machine is a stand-in that writes down its calls, and git may use no protocol
but `file`: no network, no forge and no paid model.
"""
import importlib.util
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_flow_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


A = _load("test_steps_added")           # the BUG of #285, its documents and its claims
W = _load("test_specs_flow")            # the stand-ins of what would leave this machine
R, F, G = A.R, A.F, A.G
P, V, D = A.P, A.V, A.D
TICKET, BRANCH, LOGIN = A.TICKET, A.BRANCH, A.LOGIN
SCREEN, E2E = "src/web/page.tsx", "e2e/page.spec.ts"
THEIRS = ("src/auth/session.py", "src/web/theirs.tsx")
VERDICT = "docs/daw/reports/verify-%s.md" % TICKET
LEVELS = """version: 2
tests:
  levels:
    unit:
      paths: ["tests/**", "src/**/*.test.ts"]
    e2e:
      asks: ["src/web/**"]
      paths: ["e2e/**"]
"""


def levels_set_up(repo):
    """On the default branch, before the ticket is opened."""
    P.write(repo, ".daw/config.yml", LEVELS)
    P.write(repo, SCREEN, "export const page = 1\n")
    R.committed(repo, "feat: the page")
    P.git(repo, "push", "-q", "origin", "main")


def the_cause(repo):
    P.write(repo, F.RCA, F.with_line(F.RCA_TEXT) + "\n## Files\n- %s\n- %s\n" % (A.CODE, F.TEST))
    F.approve_define(repo)
    P.ok(A.to(repo, "CODE"))


def the_spec(repo):
    P.write(repo, F.PLAN, re.sub(r"(?m)^(- \[ \] `%s::\w+`)(?! \(unit\))" % F.TEST, r"\1 (unit)",
                                 F.fix_plan().replace("src/config/loader.ts", LOGIN)))
    P.ok(F.validate(repo, "validate_spec.py", F.PLAN))
    F.scan(repo)


def to_the_verdict(repo):
    """From CODE, its two gates earned, to the end of VERIFY."""
    P.ok(A.to(repo, "VERIFY"))
    P.write(repo, VERDICT, A.VERDICT)
    P.ok(F.validate(repo, "validate_verify.py", VERDICT))
    V.commit_mine(repo, "docs: the verdict")
    P.ok(A.claim(repo, "verify"))


def owed(repo):
    return {step: row["path"] for step, row in R.owed(repo, V.state(repo)).items()}


def test_a_write_is_stopped_its_step_earned_the_screen_tested_and_the_ticket_closes(tmp_path,
                                                                                    monkeypatch):
    (tmp_path / "home").mkdir()
    D._set_env(tmp_path / "home", monkeypatch)
    fakes, asked = W.stand_ins(tmp_path, monkeypatch, (BRANCH,))
    repo = F.make_repo(tmp_path)
    levels_set_up(repo)
    F.to_define(repo, "BUG")
    the_cause(repo)
    F.reports(repo, "BUG")
    assert "threat" not in owed(repo) and "spec" not in owed(repo)

    # The write is stopped, and its step is earned where the ticket stands.
    assert "owes a threat model" in A.writes(repo, LOGIN)
    A.threat_model(repo)
    P.ok(A.claim(repo, "threat"))
    assert A.writes(repo, LOGIN) == ""
    R.sensitive(repo)
    R.shell(repo, "echo 'export const page = 2' > " + SCREEN)
    the_spec(repo)
    P.ok(A.claim(repo, "spec"))
    V.commit_mine(repo, "fix: the login and its page")
    before = owed(repo)
    assert before["threat"] == LOGIN

    # The default branch moves and is merged: nothing of it is the ticket's.
    R.main_moves(repo, *THEIRS)
    P.git(repo, "merge", "-q", "--no-edit", "origin/main")
    assert all((repo / rel).is_file() for rel in THEIRS) and owed(repo) == before
    G.hooks_pass(repo)

    # VERIFY does not close on the screen, and says which one it is.
    to_the_verdict(repo)
    at = V.state(repo)
    r = A.to(repo, "CLOSEOUT")
    assert r.returncode == 2 and V.state(repo) == at, r.stdout + r.stderr
    assert "no test of the level `e2e` goes with it" in r.stderr and "`%s`" % SCREEN in r.stderr
    assert THEIRS[1] not in r.stderr, r.stderr

    # Back to CODE for it, and its gates earned again.
    P.ok(P.transition(repo, "--to", "CODE", "--action", "corrective loop: the page has no e2e test",
                      "--clear-gate", "tests", "--clear-gate", "sast", "--clear-gate", "verify",
                      "--write"))
    assert A.writes(repo, E2E) == ""
    P.write(repo, E2E, "test('shows the page', async () => {})\n")
    F.reports(repo, "BUG")
    to_the_verdict(repo)
    P.ok(A.to(repo, "CLOSEOUT"))
    if P.git(repo, "status", "--porcelain"):
        P.git(repo, "commit", "-q", "-a", "-m", "fix: the header")
    P.ok(A.claim(repo, "commit"))
    P.git(repo, "push", "-q", "origin", "HEAD")
    P.ok(A.claim(repo, "pr"))
    P.ok(A.to(repo, "IDLE"))
    G.hooks_pass(repo)
    P.git(repo, "push", "-q", "origin", "HEAD")
    assert V.state(repo)["phase"] == "IDLE"
    record, = A.added(repo)
    assert record["path"] == LOGIN and record["steps"] == ["spec", "threat"]

    # On the pull request everything passes, the screen among it.
    there = tmp_path / "ci"
    P.git(tmp_path, "clone", "-q", "--branch", BRANCH, str(tmp_path / "origin.git"), str(there))
    P.git(there, "checkout", "-q", "--detach")
    r = D.verify(there, "--json", branch=BRANCH, today=None)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
    rows = {c["rule"]: c["verdict"] for c in json.loads(r.stdout)["checks"]}
    assert rows["V9-screen"] == rows["V3-journal"] == "PASS"
    # And it stops passing when the test of the screen goes.
    P.git(there, "rm", "-q", E2E)
    P.git(there, "commit", "-q", "-m", "test: no more")
    r = D.verify(there, branch=BRANCH, today=None)
    said, = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL V9-screen")]
    assert r.returncode == 1 and "`%s`" % SCREEN in said, r.stdout[-3000:]

    # Nobody was asked anything but the pull request of the ticket's branch.
    calls = {name: fakes.calls(name) for name in W.NEVER_ASKED + ("gh",)}
    assert not any(calls[name] for name in W.NEVER_ASKED), calls
    said = [" ".join(call) for call in calls["gh"]]
    assert said and all(call.startswith(asked) for call in said), said
