"""#211: a FIX and a QUICK-FIX say what they do to what is described.

The approved document of a new FIX (its RCA) or QUICK-FIX (its brief) carries
one line, `**Described behaviour:** unchanged — <why>`; a FIX that alters what is
described writes an OpenSpec change instead, and never both. Into CLOSEOUT, DAW
leaves `openspec/specs/` as it is and keeps the reason in the ticket's receipt,
or applies the change; a description edited by hand is refused.

A FIX is walked once from IDLE to VERIFY with the line and once with a change, a
QUICK-FIX to the end of CODE, with the real `transition.py` and validators; every
case copies one of them. No model, no forge.
"""
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
sys.path.insert(0, SCRIPTS)


def _load(name):
    spec = importlib.util.spec_from_file_location("fix_fixture_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


V = _load("test_specs_verify")          # its own copies, told the ticket is a FIX
P, D = V.P, V.D
TICKET, OTHER = "FIX-001", "FEAT-009"
P.TICKET = V.TICKET = D.TICKET = TICKET
BRANCH = V.BRANCH = "fix/FIX-001-export-header"
RCA = "docs/daw/specs/rca-%s.md" % TICKET
BRIEF = "docs/daw/prd/fix-%s.md" % TICKET
PLAN = "docs/daw/specs/fix-%s.md" % TICKET
NAME = V.NAME = "fix-001-export-header"
CHANGE = V.CHANGE = "openspec/changes/" + NAME
DELTA = CHANGE + "/specs/invoices/spec.md"
SPEC = "openspec/specs/invoices/spec.md"
LEDGER = "openspec/specs/ledger/spec.md"
RECEIPT = "daw/tickets/%s/receipts/specs-applied.json" % TICKET
TEST = "tests/test_export.py"
git, ok, transition = P.git, P.ok, P.transition

DESCRIBED = """# invoices Specification

## Purpose
What the product does with an invoice.

## Requirements

### Requirement: Export the list
THE system SHALL export the list with a header.

#### Scenario: The owner exports
- **WHEN** the owner exports the list
- **THEN** THE system SHALL return a CSV whose first line is the header
"""
WHY = "the export had lost the header `Export the list` asks for"
LINE = "**Described behaviour:** unchanged — " + WHY
RCA_TEXT = """# RCA FIX-001: The export loses its header

## Context and Problem
The exported file starts at the first invoice, so the accountant's import rejects it.

## Root cause
The writer skips its first row, which became the header when the format changed.

## Goals
- The exported file is accepted again.

## Functional Requirements
- FR-01: THE export SHALL start with the header.

## Non-Functional Requirements
- NFR-01: THE export SHALL answer in under 500 ms at p95.

## Acceptance Criteria
- AC-01 (FR-01): WHEN the owner exports the list, THE export SHALL start with the header.
- AC-02 (FR-01): IF the list is empty, THEN THE export SHALL hold the header alone.

## Dependencies
- None.

## Risks and Mitigations
- A reader that skips the first line: none is known.
"""
BRIEF_TEXT = """# Fix FIX-001: The export loses its header

- **Bug**: the export has no header
- **Change**: app/export.py:2 — keep the first row
- **Regression test**: test_header
- **Risk**: none
"""
PROPOSAL = """# Change FIX-001: The empty export

## Why
An empty list exports an empty file, and what is described asks for no better.

## Goals
- An empty export says what its columns are.

## What Changes
- The export of an empty list holds the header alone.

## Dependencies
- None.

## Risks and Mitigations
- None known.

## Impact
- Affected specs: invoices
"""
DELTA_TEXT = """## MODIFIED Requirements

### Requirement: FR-01 Export the list
THE system SHALL export the list with a header, also when it is empty.

#### Scenario: AC-01 The owner exports
- **WHEN** the owner exports the list
- **THEN** THE system SHALL return a CSV whose first line is the header

#### Scenario: AC-02 The list is empty
- **IF** the list is empty
- **THEN** THE system SHALL return the header alone
"""


def specs():
    return importlib.import_module("daw_specs")


def with_line(text, line=LINE):
    return text + "\n" + line + "\n"


def fix_plan(named=""):
    """The fix-plan as `daw-create-spec` writes it filled in, naming its tests."""
    with open(os.path.join(ROOT, "skills", "daw-create-spec", "SKILL.md"), encoding="utf-8") as fh:
        text = fh.read()
    at = text.index("### The fix-plan, in the shape the validator reads")
    text = re.search(r"```markdown\n(.*?)```", text[at:], re.S).group(1).replace("{ticket}", TICKET)
    text = text.replace("- [ ] **Regression test** —",
                        "- [ ] **Regression test** `%s::test_header` —" % TEST).replace(
        "- [ ] An unreadable file", "- [ ] `%s::test_empty`: an unreadable file" % TEST)
    head, rest = text.split("\n", 1)
    return head + "\n" + named + rest


def write_change(repo, deltas=None, proposal=PROPOSAL):
    P.write(repo, CHANGE + "/proposal.md", proposal)
    for capability, text in (deltas or {"invoices": DELTA_TEXT}).items():
        P.write(repo, "%s/specs/%s/spec.md" % (CHANGE, capability), text)


def validate(repo, script, rel, tier="FIX", *more):
    return P.run(repo, os.path.join(SCRIPTS, script), rel, "--tier", tier, *more)


def make_repo(base):
    """A repository whose default branch describes two capabilities."""
    repo = P.make_repo(base)
    P.write(repo, SPEC, DESCRIBED)
    P.write(repo, LEDGER, DESCRIBED.replace("Export the list", "Show the ledger"))
    git(repo, "add", "-A", "--", "openspec")
    git(repo, "commit", "-q", "-m", "docs: what the product does")
    git(repo, "push", "-q", "origin", "main")
    return repo


def to_define(repo, tier):
    ok(transition(repo, "--to", "CLASSIFY", "--action", "classify: the header", "--write"))
    P.write(repo, ".daw-work/context-check-%s.md" % TICKET, "Nothing to report.\n")
    ok(transition(repo, "--to", "DEFINE", "--tier", tier, "--ticket", TICKET,
                  "--title", "the header", "--branch-name", "export-header",
                  "--action", "classified: a fix", "--write"))


def reports(repo, tier):
    """The code, its tests, and the two reports CODE ends with, approved."""
    P.write(repo, "app/export.py", "def export(rows):\n    return rows\n")
    P.write(repo, TEST, "def test_header():\n    pass\n\n\ndef test_empty():\n    pass\n")
    P.write(repo, "docs/daw/reports/tests-%s.md" % TICKET,
            P._fixture('cat > "$VP/docs/daw/reports/tests-FEAT-001.md" <<\'TSTEOF\'', "TSTEOF")
            .replace("80% (AGENTS.md)", "80% (default)").replace("FEAT-001", TICKET))
    sast = "docs/daw/security/sast-%s.md" % TICKET
    P.write(repo, sast, D.V._worked("daw-security-sast", D.V.TESTS_DOC, TICKET))
    P.write(repo, "docs/daw/specs/decisions-%s.md" % TICKET,
            "No decisions were approved outside the spec during this ticket.\n")
    ok(validate(repo, "validate_tests.py", "docs/daw/reports/tests-%s.md" % TICKET, tier))
    ok(validate(repo, "validate_sast.py", sast, tier))
    V.commit_mine(repo, "fix: the header")
    ok(transition(repo, "--claim", "tests", "--claim", "sast", "--write"))


def scan(repo):
    impact = V._load("impact_scan", "daw/scripts/impact_scan.py")
    digest = impact.spec_digest(str(repo / PLAN), (repo / PLAN).read_text(encoding="utf-8"),
                                str(repo))
    rel = ".daw-work/impact-scan-%s.md" % TICKET
    P.write(repo, rel, "Spec: %s sha256:%s\nUndeclared:\n- none\nWriters:\n- none\n"
            % (PLAN, digest))
    ok(P.run(repo, os.path.join(SCRIPTS, "impact_scan.py"), "--validate", rel, "--spec", PLAN))


def approve_define(repo):
    ok(validate(repo, "validate_prd.py", RCA))
    V.commit_mine(repo, "docs: the root cause")
    ok(transition(repo, "--claim", "define", "--write"))
    ok(transition(repo, "--to", "PLAN", "--action", "approved", "--write"))


def name_tests(repo):
    """PLAN's one edit of the change: each scenario's test."""
    text = (repo / DELTA).read_text(encoding="utf-8")
    for after, name in (("is the header\n", "test_header"), ("the header alone\n", "test_empty")):
        text = text.replace(after, after + "- **TEST** %s::%s\n" % (TEST, name))
    P.write(repo, DELTA, text)


def approve_plan(repo, change):
    if change:
        name_tests(repo)
    P.write(repo, PLAN, fix_plan("\n**OpenSpec change:** %s\n" % CHANGE if change else ""))
    ok(validate(repo, "validate_spec.py", PLAN))
    threat = "docs/daw/security/threat-%s.md" % TICKET
    P.write(repo, threat, P._fixture('cat > "$VTM/threat-FEAT-001.md" <<\'TMEOF\'', "TMEOF")
            .replace("FEAT-001", TICKET))
    ok(validate(repo, "validate_threat.py", threat))
    V.commit_mine(repo, "docs: the fix-plan")
    ok(transition(repo, "--claim", "spec", "--claim", "threat", "--write"))
    scan(repo)
    ok(transition(repo, "--to", "CODE", "--action", "approved", "--write"))


def to_verify(repo, change=False, rca=None):
    to_define(repo, "FIX")
    if change:
        write_change(repo)
    P.write(repo, RCA, rca or (RCA_TEXT if change else with_line(RCA_TEXT)))
    approve_define(repo)
    approve_plan(repo, change)
    reports(repo, "FIX")
    ok(transition(repo, "--to", "VERIFY", "--action", "implemented", "--write"))
    verdict = "docs/daw/reports/verify-%s.md" % TICKET
    P.write(repo, verdict, """# Verify FIX-001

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
""")
    ok(validate(repo, "validate_verify.py", verdict))
    V.commit_mine(repo, "docs: the verdict")
    ok(transition(repo, "--claim", "verify", "--write"))
    assert git(repo, "status", "--porcelain") == ""


def to_the_end_of_code(repo):
    to_define(repo, "QUICK-FIX")
    P.write(repo, BRIEF, BRIEF_TEXT + "- " + LINE + "\n")
    ok(validate(repo, "validate_prd.py", BRIEF, "QUICK-FIX"))
    V.commit_mine(repo, "docs: the brief")
    ok(transition(repo, "--claim", "define", "--write"))
    ok(transition(repo, "--to", "CODE", "--action", "approved", "--write"))
    reports(repo, "QUICK-FIX")
    assert git(repo, "status", "--porcelain") == ""


def built(factory, name, walk):
    base = factory.mktemp(name)
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as mp:
        D._set_env(base / "home", mp)
        walk(make_repo(base))
    return base


@pytest.fixture(scope="module")
def built_fix(tmp_path_factory):
    return built(tmp_path_factory, "fix-line", to_verify)


@pytest.fixture()
def fix(built_fix, tmp_path, monkeypatch):
    """A FIX at the end of VERIFY that says the descriptions stay as they are."""
    return V.copy_of(built_fix, tmp_path, monkeypatch)


def to_closeout(repo):
    return transition(repo, "--to", "CLOSEOUT", "--action", "verified", "--write")


def files(repo, *under):
    out = {}
    for top in under:
        for base, _, names in os.walk(repo / top):
            for name in names:
                path = os.path.join(base, name)
                with open(path, "rb") as fh:
                    out[os.path.relpath(path, repo)] = fh.read()
    return out


def everything(repo):
    return (files(repo, "openspec", "daw"), git(repo, "ls-files", "-s"),
            git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD"))


def body_of(repo):
    return json.loads((repo / RECEIPT).read_text(encoding="utf-8"))


def close(repo):
    P.write(repo, "CHANGELOG.md", "- [FIX-001] the header is back\n")
    git(repo, "add", "--", "CHANGELOG.md")
    git(repo, "commit", "-q", "-m", "docs: the changelog")
    ok(transition(repo, "--claim", "commit", "--write"))


# ── C6: a FIX that restores what is described closes and says why ────────────

def test_c6_a_fix_that_restores_what_is_described_closes_and_says_why(fix):
    was = files(fix, "openspec")
    r = ok(to_closeout(fix))
    assert "described behaviour: unchanged — " + WHY in r.stderr, r.stderr
    assert files(fix, "openspec") == was and not (fix / "openspec/changes").exists()
    assert body_of(fix) == {"change": None, "change_sha256": None, "archived": None, "specs": {},
                            "base": git(fix, "merge-base", "HEAD", "origin/main"), "unchanged": WHY}
    close(fix)
    assert git(fix, "diff", "--name-only", "origin/main", "HEAD", "--", "openspec") == ""
    ok(transition(fix, "--claim", "pr", "--write"))
    ok(transition(fix, "--to", "IDLE", "--action", "closed", "--write"))


def _by_hand(repo, rel=SPEC):
    P.write(repo, rel, "# by hand\n")


def _committed(repo):
    _by_hand(repo)
    git(repo, "commit", "-q", "-am", "docs: by hand")


def _staged_and_put_back(repo):
    was = (repo / SPEC).read_text(encoding="utf-8")
    _by_hand(repo)
    git(repo, "add", "--", SPEC)
    P.write(repo, SPEC, was)


def _new_and_staged(repo):
    _by_hand(repo, "openspec/specs/new one/spec.md")
    git(repo, "add", "-A", "--", "openspec")


@pytest.mark.parametrize("edit, named", [
    (_by_hand, SPEC), (_committed, SPEC), (_staged_and_put_back, SPEC),
    (lambda r: os.unlink(r / SPEC), SPEC),
    (lambda r: _by_hand(r, "openspec/specs/new/spec.md"), "openspec/specs/new/spec.md"),
    (_new_and_staged, "openspec/specs/new one/spec.md"),
], ids=["edited", "committed", "staged", "removed", "new", "new-staged"])
def test_c6_a_fix_that_changes_it_with_no_change_written_is_refused(fix, edit, named):
    edit(fix)
    was = everything(fix)
    r = to_closeout(fix)
    assert r.returncode == 2 and "nothing was written" in r.stderr, r.stderr
    assert named in r.stderr and "DEFINE" in r.stderr, r.stderr
    assert everything(fix) == was and V.state(fix)["phase"] == "VERIFY"
    # The command it names puts it back, and the edge is open again.
    command = re.search(r"`((?:git (?:checkout|rm)|rm) [^`]+)`", r.stderr)
    assert command, r.stderr
    subprocess.run(["bash", "-c", command.group(1)], cwd=str(fix), check=True,
                   capture_output=True)
    if git(fix, "status", "--porcelain"):
        git(fix, "commit", "-q", "-am", "docs: put back")
    ok(to_closeout(fix))
