"""#212: the whole flow, from CLASSIFY to `daw verify` with both tickets merged.

Two FEATUREs, each with its own `FR-01` on the same description, and a FIX that
restores what is described are walked with the real `transition.py` and the real
validators: every part of #159 in the order a person meets it, with git's own
merge and its conflict in the middle. Stand-ins of `npm`, `npx`, `node`, of the
model CLIs and of the forges' are first on PATH and write down every call, and
git may use no protocol but `file`. `gh` alone is ever asked: the `pr` gate asks
the forge for the ticket's pull request, and the stand-in answers. So the walk
itself proves that it needs no network and no paid model.
"""
import functools
import importlib.util
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import daw_specs  # noqa: E402
from fakecli import FakeCLI  # noqa: E402
from registry_seed import seed  # noqa: E402  (#106: a ticket is born in the registry)

NEVER_ASKED = ("npm", "npx", "node", "claude", "opencode", "az")
SPEC = "openspec/specs/invoices/spec.md"


def _load(name, as_):
    spec = importlib.util.spec_from_file_location(
        "flow_%s_%s" % (as_, name), os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The second ticket's change, with the first one's numbers: `FR-01` in both.
SECOND = """## ADDED Requirements

### Requirement: FR-01 Print an invoice
THE system SHALL print one invoice when the owner asks for it.

#### Scenario: AC-01 The owner prints an invoice
- **WHEN** the owner prints an invoice
- **THEN** THE system SHALL send one page to the printer

#### Scenario: AC-02 The printer is off
- **WHEN** the owner prints an invoice and the printer is off
- **THEN** THE system SHALL say so and print nothing

### Requirement: FR-02 Number the pages
THE system SHALL number the pages of an invoice that has more than one.

#### Scenario: AC-03 An invoice of two pages
- **WHEN** the owner prints an invoice of two pages
- **THEN** THE system SHALL number both

### Requirement: NFR-01 Printing time
THE system SHALL send an invoice to the printer in under 1 second at p95.

#### Scenario: AC-04 A long invoice
- **WHEN** the owner prints an invoice of 50 pages
- **THEN** THE system SHALL send it in under 1 second at p95
"""


def first():
    """The walk of `tests/test_specs_verify.py`, as it is: FEAT-001."""
    return _load("test_specs_verify", "first")


def second():
    """The same walk by FEAT-002, with its own change, code and tests."""
    walk = _load("test_specs_verify", "second")
    P, was, now = walk.P, "FEAT-001", "FEAT-002"
    change, tests = "openspec/changes/feat-002-invoice-printing", "tests/test_printing.py"

    def mine(text):
        return text.replace(was, now).replace(P._OS.CHANGE, change).replace(
            "tests/test_public.py", tests)
    fixture, P.SPEC_TEXT = P._fixture, mine(P.SPEC_TEXT)
    P._fixture = lambda marker, tag: mine(fixture(marker, tag))
    P._OS.write_change = functools.partial(P._OS.write_change, spec=SECOND, change=change,
                                           proposal=mine(P._OS.PROPOSAL))
    walk.TICKET = P.TICKET = now
    walk.BRANCH = P.BRANCH = P.BRANCH.replace(was, now)
    walk.CHANGE = P.CHANGE = change
    walk.TESTS = P.TESTS = tests
    walk.D.SAST, P.SPEC = mine(walk.D.SAST), mine(P.SPEC)
    walk.CODE = "app/printing.py"
    return walk


def stand_ins(tmp_path, monkeypatch, branches):
    """What answers in place of every program that would leave this machine."""
    fakes = FakeCLI(tmp_path, monkeypatch)
    for name in NEVER_ASKED:
        fakes.add(name)
    routes = {}
    for number, branch in enumerate(branches, 1):
        routes["pr list --head " + branch] = {
            "out": json.dumps([{"number": number, "state": "OPEN"}])}
        routes["pr view %d" % number] = {
            "out": json.dumps({"state": "OPEN", "headRefName": branch})}
    fakes.add("gh", routes)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    return fakes, tuple(routes)


def closes(walk, repo):
    """From VERIFY to IDLE: DAW applies the change, one commit has it all, and
    that commit is the pull request. What closing writes after it stays here."""
    walk.ok(walk.to_closeout(repo))
    if walk.git(repo, "status", "--porcelain"):
        walk.git(repo, "commit", "-q", "-m", "feat: " + walk.TICKET)
    walk.ok(walk.transition(repo, "--claim", "commit", "--write"))
    walk.git(repo, "push", "-q", "origin", "HEAD")
    for args in (("--claim", "pr"), ("--to", "IDLE", "--action", "closed")):
        walk.ok(walk.transition(repo, *args, "--write"))
    assert walk.state(repo)["phase"] == "IDLE"


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args], cwd=str(repo), capture_output=True,
                          text=True, timeout=300)


class Forge:
    """What happens on the server, each time in a clone of its own."""

    def __init__(self, git, base):
        self.git, self.base, self.count = git, base, 0

    def clone(self, branch):
        self.count += 1
        there = self.base / ("clone-%d" % self.count)
        self.git(self.base, "clone", "-q", "--branch", branch, str(self.base / "origin.git"),
                 str(there))
        return there

    def merge(self, branch):
        """The pull request of `branch`, merged into the default branch."""
        there = self.clone("main")
        self.git(there, "merge", "-q", "--no-ff", "-m", "merge " + branch, "origin/" + branch)
        self.git(there, "push", "-q", "origin", "main")

    def verify(self, walk, at=None):
        """`daw verify` of the ticket, as CI runs it: V7's rows, once the exit agrees."""
        there = self.clone(at or walk.BRANCH)
        self.git(there, "checkout", "-q", "--detach")
        r = daw(there, "verify", "--repo", str(there), "--branch", walk.BRANCH, "--json")
        checks = json.loads(r.stdout)["checks"]
        rows = [(c["verdict"], c["subject"], c["reason"]) for c in checks if c["rule"] == "V7-specs"]
        others = [c for c in checks if c["verdict"] != "PASS" and c["rule"] != "V7-specs"]
        assert not others, others
        assert r.returncode == (0 if all(row[0] == "PASS" for row in rows) else 1), r.stderr[-1500:]
        return rows

    def passes(self, walk, at=None):
        rows = self.verify(walk, at)
        assert [row[:2] for row in rows] == [("PASS", walk.TICKET)], rows


def test_c9_two_features_and_a_fix_from_classify_to_daw_verify_after_the_merges(
        tmp_path, monkeypatch):
    one, two, fix = first(), second(), _load("test_specs_fix", "fix")
    git = one.git
    fakes, routes = stand_ins(tmp_path, monkeypatch, (one.BRANCH, two.BRANCH, fix.BRANCH))
    (tmp_path / "home").mkdir()
    one.D._set_env(tmp_path / "home", monkeypatch)
    repo, forge = one.P.make_repo(tmp_path), Forge(git, tmp_path)
    seed(repo, two.TICKET, fix.TICKET)
    one.P.write(repo, SPEC, fix.DESCRIBED)
    git(repo, "add", "--", SPEC)
    git(repo, "commit", "-q", "-m", "docs: what the product does")
    git(repo, "push", "-q", "origin", "main")
    start = git(repo, "rev-parse", "HEAD")

    # Both from the same default branch, and both closed before either merges.
    for walk in (one, two):
        walk.to_verify(repo)
        assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == walk.BRANCH
        assert git(repo, "merge-base", "HEAD", "origin/main") == start
        assert "### Requirement: FR-01 " in (
            repo / walk.CHANGE / "specs/invoices/spec.md").read_text(encoding="utf-8")
        closes(walk, repo)
        assert not (repo / walk.CHANGE).exists(), "the change was not archived"
        forge.passes(walk)
    forge.merge(one.BRANCH)

    # The second takes the default branch: git cannot join the two, and DAW does.
    git(repo, "fetch", "-q", "origin")
    assert subprocess.run(["git", "-C", str(repo), "merge", "-q", "origin/main"],
                          capture_output=True).returncode == 1
    assert git(repo, "diff", "--name-only", "--diff-filter=U").splitlines() == [SPEC]
    r = daw(repo, "specs", "apply")
    assert r.returncode == 0 and SPEC in r.stdout, r.stdout + r.stderr
    git(repo, "commit", "-q", "--no-edit")
    git(repo, "push", "-q", "origin", "HEAD")
    forge.passes(two)
    forge.merge(two.BRANCH)

    # On the default branch: both, by name, each scenario they wrote with its test.
    for walk in (one, two):
        forge.passes(walk, at="main")
    merged = forge.clone("main")
    text = (merged / SPEC).read_text(encoding="utf-8")
    assert re.findall(r"^### Requirement: (.*)$", text, re.M) == [
        "Export the list", "Export the filtered list", "Keep the columns of the screen",
        "Export time", "Print an invoice", "Number the pages", "Printing time"]
    assert not re.search(r"\b(FR|NFR|AC)-\d", text), text
    assert len(re.findall(r"^- \*\*TEST\*\* ", text, re.M)) == 8
    assert daw_specs.missing_tests(str(merged), {"invoices": text}) == []

    # A FIX that restores what is described says so, and the descriptions stay.
    git(repo, "fetch", "-q", "origin")
    fix.to_verify(repo)
    closes(fix.V, repo)
    assert (repo / SPEC).read_text(encoding="utf-8") == text
    forge.passes(fix.V)

    # The same branch, with a test the first ticket's scenario names deleted.
    git(repo, "rm", "-q", "--", one.TESTS)
    git(repo, "commit", "-q", "-m", "chore: that test goes")
    git(repo, "push", "-q", "origin", "HEAD")
    rows = forge.verify(fix.V)
    assert [row[:2] for row in rows] == [("FAIL", SPEC)], rows
    assert "`Columns in screen order`: `%s::test_columnas`" % one.TESTS in rows[0][2], rows
    assert two.TESTS not in rows[0][2], rows

    # Nothing of it asked the network or a model, and a call would have shown.
    assert {name: fakes.calls(name) for name in NEVER_ASKED} == dict.fromkeys(NEVER_ASKED, [])
    asked = [" ".join(call) for call in fakes.calls("gh")]
    assert asked and all(call.startswith(routes) for call in asked), asked
    for name in NEVER_ASKED:
        subprocess.run([name, "x"], capture_output=True)
        assert fakes.calls(name) == [["x"]], "a call to %s would not have shown" % name
    refused = subprocess.run(["git", "ls-remote", "https://github.com/DiluxOne/x"],
                             capture_output=True, text=True)
    assert refused.returncode != 0 and "not allowed" in refused.stderr, refused.stderr
