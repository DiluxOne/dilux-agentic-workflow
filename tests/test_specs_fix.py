"""#211: a BUG and a QUICK-FIX say what they do to what is described.

The approved document of a BUG (its RCA), or of a QUICK-FIX opened before the
types (its brief), carries one line, `**Described behaviour:** unchanged — <why>`;
a BUG that alters what is
described writes an OpenSpec change instead, and never both. Into CLOSEOUT, DAW
leaves `openspec/specs/` as it is and keeps the reason in the ticket's receipt,
or applies the change; a description edited by hand is refused.

A BUG is walked once from IDLE to VERIFY with the line and once with a change, a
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
sys.path.insert(0, os.path.join(ROOT, "tests"))
import legacy_tiers  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location("fix_fixture_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


V = _load("test_specs_verify")          # its own copies, told the ticket is a FIX
P, D = V.P, V.D
TICKET = "FIX-001"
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
- Modules: invoices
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
    text = text.replace("src/config/loader.test.ts::keeps the trailing newline",
                        "%s::test_header" % TEST).replace(
        "src/config/loader.test.ts::falls back when unreadable", "%s::test_empty" % TEST)
    head, rest = text.split("\n", 1)
    return head + "\n" + named + rest


def write_change(repo, deltas=None, proposal=PROPOSAL):
    P.write(repo, CHANGE + "/proposal.md", proposal)
    for capability, text in (deltas or {"invoices": DELTA_TEXT}).items():
        P.write(repo, "%s/specs/%s/spec.md" % (CHANGE, capability), text)


def validate(repo, script, rel, tier="BUG", *more):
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
    edge = ("--title", "the header", "--branch-name", "export-header",
            "--action", "classified: a fix")
    if tier in legacy_tiers.TIERS:           # opened before the types, and still open
        legacy_tiers.leave_classify(repo.parent, repo, tier, TICKET, *edge)
    else:
        ok(transition(repo, "--to", "DEFINE", "--type", tier, "--ticket", TICKET, *edge,
                      "--write"))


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
    to_define(repo, "BUG")
    if change:
        write_change(repo)
    P.write(repo, RCA, rca or (RCA_TEXT if change else with_line(RCA_TEXT)))
    approve_define(repo)
    approve_plan(repo, change)
    reports(repo, "BUG")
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


def test_c6_every_description_edited_is_named_at_once(fix):
    _by_hand(fix)
    _by_hand(fix, LEDGER)
    r = to_closeout(fix)
    assert r.returncode == 2 and SPEC in r.stderr and LEDGER in r.stderr, r.stderr


def test_a_description_reached_through_a_symlink_is_refused(fix):
    (fix / "elsewhere").mkdir()
    P.write(fix, "elsewhere/spec.md", "# by hand\n")
    os.symlink(fix / "elsewhere", fix / "openspec/specs/linked")
    was = everything(fix)
    r = to_closeout(fix)
    assert r.returncode == 2 and "openspec/specs/linked is a symlink" in r.stderr, r.stderr
    assert everything(fix) == was


def test_a_description_in_conflict_is_no_restored_one(fix):
    blob = git(fix, "rev-parse", "HEAD:" + SPEC)
    subprocess.run(["git", "-C", str(fix), "update-index", "--index-info"], check=True, text=True,
                   input="0 %s\t%s\n" % ("0" * 40, SPEC) + "".join(
                       "100644 %s %d\t%s\n" % (blob, stage, SPEC) for stage in (1, 2, 3)))
    with pytest.raises(specs().SpecsRefused, match=re.escape(SPEC)):
        specs().run_step(str(fix), TICKET, V.state(fix))


def test_a_note_beside_the_descriptions_is_no_description(fix):
    P.write(fix, "openspec/specs/invoices/notes.md", "A note.\n")
    ok(to_closeout(fix))


def test_a_branch_with_no_default_branch_is_no_verdict(fix):
    git(fix, "update-ref", "-d", "refs/remotes/origin/main")
    git(fix, "branch", "-q", "-D", "main")
    was = files(fix, "openspec", "daw")
    with pytest.raises(specs().SpecsUnknown):
        specs().run_step(str(fix), TICKET, V.state(fix))
    assert files(fix, "openspec", "daw") == was


@pytest.mark.parametrize("how, said", [
    (lambda r: P.write(r, RCA, RCA_TEXT), "does not say"),
    (write_change, "Keep one of the two"),
    (lambda r: P.write(r, RCA, with_line(RCA_TEXT, "**Described behaviour:** unchanged —")),
     "gives no reason"),
    (lambda r: os.unlink(r / RCA), "cannot be read"),
], ids=["neither", "both", "no-reason", "no-document"])
def test_the_step_reads_the_document_and_the_change_again(fix, how, said):
    """What DEFINE approved is not taken on trust: the step asks by itself."""
    how(fix)
    was = everything(fix)
    with pytest.raises(specs().SpecsRefused, match=said):
        specs().run_step(str(fix), TICKET, V.state(fix))
    assert everything(fix) == was


# ── A FIX that alters what is described has a change ─────────────────────────

@pytest.fixture(scope="module")
def built_change(tmp_path_factory):
    return built(tmp_path_factory, "fix-change", lambda repo: to_verify(repo, change=True))


@pytest.fixture()
def altered(built_change, tmp_path, monkeypatch):
    """A FIX at the end of VERIFY whose change alters what is described."""
    return V.copy_of(built_change, tmp_path, monkeypatch)


def test_a_fix_with_a_change_has_it_applied_and_archived(altered):
    receipts = os.listdir(P.folder(altered) / "receipts")
    held = [(P.folder(altered) / "receipts" / n).read_text(encoding="utf-8") for n in receipts
            if n.startswith(("prd-validated-", "spec-validated-"))]
    assert len(held) == 2 and all("\nopenspec: %s\n" % CHANGE in text for text in held), held
    assert any("\ntests: 2\n" in text for text in held), held
    r = ok(to_closeout(altered))
    assert "described behaviour" not in r.stderr, r.stderr
    text = (altered / SPEC).read_text(encoding="utf-8")
    assert "also when it is empty" in text and "#### Scenario: The list is empty\n" in text
    assert "FR-01" not in text and "- **TEST** %s::test_empty" % TEST in text
    body = body_of(altered)
    assert body["change"] == CHANGE and body["archived"] == V.archived(altered)
    assert body["unchanged"] is None and list(body["specs"]) == [SPEC]
    close(altered)


def test_a_fix_with_a_change_is_refused_over_an_edit_of_another_description(altered):
    _by_hand(altered, LEDGER)
    was = everything(altered)
    r = to_closeout(altered)
    assert r.returncode == 2 and LEDGER in r.stderr and SPEC not in r.stderr, r.stderr
    assert everything(altered) == was


def test_a_fix_with_a_change_whose_test_is_missing_is_refused(altered):
    P.write(altered, TEST, "def test_header():\n    pass\n")
    git(altered, "commit", "-q", "-am", "test: gone")
    r = to_closeout(altered)
    assert r.returncode == 2 and "`%s::test_empty`" % TEST in r.stderr, r.stderr


def test_a_fix_plan_approved_before_the_fix_had_a_change_spares_no_test(altered):
    """Its receipt has no `tests:` line, as one approved before #210 has none."""
    receipts = P.folder(altered) / "receipts"
    name, = [n for n in os.listdir(receipts) if n.startswith("spec-validated-")]
    text = (receipts / name).read_text(encoding="utf-8")
    os.unlink(receipts / name)
    P.write(receipts, "spec-validated-0123456789ab", text.replace("tests: 2\n", ""))
    P.write(altered, TEST, "def test_header():\n    pass\n")
    with pytest.raises(specs().SpecsRefused, match="%s::test_empty" % TEST):
        specs().run_step(str(altered), TICKET, V.state(altered))


def test_the_approval_of_the_rca_records_what_its_change_was_approved_against(altered):
    line, = [r for r in P.journal(altered) if r.get("record") == "specs-approved"]
    assert line["change"] == CHANGE and list(line["requirements"]) == ["invoices"]


def test_the_approval_of_an_rca_with_the_line_records_no_change(fix):
    assert not [r for r in P.journal(fix) if r.get("record") == "specs-approved"]


@pytest.mark.parametrize("rel", [RCA, DELTA, CHANGE + "/design.md"])
def test_an_edit_of_the_rca_or_of_its_change_drops_the_define_gate(altered, rel):
    vt = V._load("vt_fix", "daw/scripts/validate-transition.py")
    root = os.path.realpath(str(altered))
    assert vt._prd_receipt_missing(root, V.state(altered)) is None
    with open(altered / rel, "a", encoding="utf-8") as fh:
        fh.write("\nOne more line.\n")
    assert "no" in vt._prd_receipt_missing(root, V.state(altered))


def test_a_change_added_after_the_rca_was_approved_drops_the_define_gate(fix):
    vt = V._load("vt_fix", "daw/scripts/validate-transition.py")
    root = os.path.realpath(str(fix))
    assert vt._prd_receipt_missing(root, V.state(fix)) is None
    write_change(fix)
    assert vt._prd_receipt_missing(root, V.state(fix))
    # A ticket classified before keeps the receipt it has: of its RCA alone.
    assert vt._prd_receipt_missing(root, dict(V.state(fix), specs=None)) is None


# ── A QUICK-FIX ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def built_quick(tmp_path_factory):
    return built(tmp_path_factory, "quick-fix", to_the_end_of_code)


@pytest.fixture()
def quick(built_quick, tmp_path, monkeypatch):
    """A QUICK-FIX at the end of CODE."""
    return V.copy_of(built_quick, tmp_path, monkeypatch)


def test_a_quick_fix_closes_and_says_why(quick):
    was = files(quick, "openspec")
    r = ok(to_closeout(quick))
    assert "described behaviour: unchanged — " + WHY in r.stderr, r.stderr
    assert files(quick, "openspec") == was and body_of(quick)["unchanged"] == WHY
    close(quick)


def test_a_quick_fix_with_an_edited_description_or_a_change_is_refused(quick):
    _by_hand(quick)
    r = to_closeout(quick)
    assert r.returncode == 2 and SPEC in r.stderr, r.stderr
    git(quick, "checkout", "--", SPEC)
    write_change(quick)
    r = to_closeout(quick)
    assert r.returncode == 2 and "is a BUG" in r.stderr, r.stderr


def test_a_quick_fixs_gate_reads_its_brief_and_no_change(quick):
    vt = V._load("vt_fix", "daw/scripts/validate-transition.py")
    root = os.path.realpath(str(quick))
    assert vt._prd_receipt_missing(root, V.state(quick)) is None
    os.unlink(quick / BRIEF)
    write_change(quick)
    assert BRIEF in vt._prd_receipt_missing(root, V.state(quick))
    # A ticket classified before could define a change instead, and still can.
    assert CHANGE in vt._prd_receipt_missing(root, dict(V.state(quick), specs=None))


# ── Going back, a cut run, and `daw verify` ──────────────────────────────────

@pytest.mark.parametrize("which, to", [("fix", "VERIFY"), ("quick", "CODE")])
def test_going_back_takes_the_receipt_back_and_the_next_closeout_writes_it(which, to, request):
    repo = request.getfixturevalue(which)
    was = files(repo, "openspec")
    ok(to_closeout(repo))
    P.write(repo, ".daw-work/goback-proposal.txt", "correction: CLOSEOUT -> %s: a typo\n" % to)
    ok(transition(repo, "--to", to, "--action", "correction: a typo", "--write"))
    assert not (repo / RECEIPT).exists() and files(repo, "openspec") == was
    assert RECEIPT not in git(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    specs().run_step(str(repo), TICKET, V.state(repo))
    assert body_of(repo)["unchanged"] == WHY


def test_the_undo_of_the_step_and_of_going_back_leave_what_was_there(fix):
    P.write(fix, "staged.txt", "The agent's own.\n")
    git(fix, "add", "--", "staged.txt")
    was = everything(fix)
    undo = specs().run_step(str(fix), TICKET, V.state(fix))
    after = everything(fix)
    assert after != was and undo() is None and everything(fix) == was
    specs().run_step(str(fix), TICKET, V.state(fix))
    after = everything(fix)
    undo = specs().revert_step(str(fix), TICKET, V.state(fix))
    assert not (fix / RECEIPT).exists() and undo() is None and everything(fix) == after


def test_going_back_trusts_no_receipt_edited_by_hand(fix):
    specs().run_step(str(fix), TICKET, V.state(fix))
    P.write(fix, RECEIPT, json.dumps(dict(body_of(fix), unchanged="another")))
    with pytest.raises(specs().SpecsRefused, match="specs-applied.json"):
        specs().revert_step(str(fix), TICKET, V.state(fix))


CUT = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
import daw_receipt, daw_specs
if sys.argv[2] != "-":
    real = daw_receipt.witness
    def cut(*args, **kwargs):
        if sys.argv[2] == "after":
            real(*args, **kwargs)
        os._exit(9)
    daw_receipt.witness = cut
with open(sys.argv[3], encoding="utf-8") as fh:
    daw_specs.run_step(os.getcwd(), "FIX-001", json.load(fh))
"""


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_run_cut_halfway_is_finished_by_the_next_and_undone_whole(fix, when):
    path = str(P.folder(fix) / "state.json")
    was = everything(fix)
    r = subprocess.run([sys.executable, "-c", CUT, SCRIPTS, when, path], cwd=str(fix),
                       capture_output=True, text=True)
    assert r.returncode == 9 and (fix / RECEIPT).is_file(), r.stderr
    undo = specs().run_step(str(fix), TICKET, V.state(fix))
    seen = [e for e in P.journal(fix) if e.get("name") == "specs-applied.json"]
    assert len(seen) == 1 and body_of(fix)["unchanged"] == WHY
    assert undo() is None and everything(fix) == was
    ok(to_closeout(fix))


def test_a_change_applied_by_a_cut_run_is_no_edit_by_hand(altered):
    path = str(P.folder(altered) / "state.json")
    r = subprocess.run([sys.executable, "-c", CUT, SCRIPTS, "before", path], cwd=str(altered),
                       capture_output=True, text=True)
    assert r.returncode == 9 and "also when it is empty" in (altered / SPEC).read_text(
        encoding="utf-8"), r.stderr
    ok(to_closeout(altered))
    assert body_of(altered)["change"] == CHANGE


@pytest.mark.parametrize("which", ["fix", "altered", "quick"])
def test_verify_takes_the_receipts_of_the_ticket(which, request):
    repo = request.getfixturevalue(which)
    ok(to_closeout(repo))
    close(repo)
    git(repo, "checkout", "-q", "--detach")
    r = D.verify(repo, branch=BRANCH, today=None)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
    assert [ln for ln in D.lines(r, "PASS") if "V1-receipt" in ln and RECEIPT in ln], r.stdout
    if which == "altered":
        assert "·  F-PRD-13 not run" in r.stdout, r.stdout[-3000:]


def _descriptions_rows(repo):
    """V7's rows (#209) of the ticket, asked as `daw verify` asks them."""
    state = specs().carried(V.state(repo))
    assert specs().applies(state)
    return specs().verify_findings(str(repo), TICKET, state)


@pytest.mark.parametrize("which", ["fix", "quick"])
def test_the_pull_request_of_a_fix_with_the_line_is_asked_for_its_descriptions(which, request):
    repo = request.getfixturevalue(which)
    [(verdict, subject, reason)] = _descriptions_rows(repo)
    assert (verdict, subject) == ("PASS", TICKET) and "has no change" in reason, reason
    ok(to_closeout(repo))
    close(repo)
    [(verdict, subject, reason)] = _descriptions_rows(repo)
    assert (verdict, subject) == ("PASS", TICKET), reason
    assert "leaves as they are" in reason and "change in it" not in reason, reason
    _by_hand(repo)
    git(repo, "commit", "-q", "-am", "docs: after the step")
    [(verdict, subject, reason)] = _descriptions_rows(repo)
    assert (verdict, subject) == ("FAIL", SPEC) and "no change behind it" in reason, reason


def test_the_pull_request_of_a_fix_whose_receipt_is_gone_is_told_which(fix):
    ok(to_closeout(fix))
    (fix / RECEIPT).unlink()
    [(verdict, subject, reason)] = _descriptions_rows(fix)
    assert (verdict, subject) == ("FAIL", RECEIPT), reason
    assert "missing" in reason and "the change of ticket" not in reason, reason


def _rewrite(repo, **change):
    """The receipt changed and witnessed again, as a shell could."""
    body = dict(body_of(repo), **change)
    importlib.import_module("daw_tests").write_receipt(str(repo), TICKET, "specs-applied.json", body)


@pytest.mark.parametrize("how, said", [
    (lambda r: _rewrite(r, unchanged="another reason"), "its reason is not"),
    (lambda r: _rewrite(r, archived="openspec/changes/archive/2026-01-01-x"), "names what did"),
    (lambda r: _rewrite(r, specs={SPEC: {"before": None, "after": None}}), "names what did"),
    (lambda r: P.write(r, "daw/tickets/%s/state.json" % TICKET, json.dumps(
        dict(V.state(r), tier="FEAT"))), "only a FIX or a QUICK-FIX"),
    (lambda r: P.write(r, "daw/tickets/%s/state.json" % TICKET, json.dumps(
        dict(V.state(r), specs=None))), "only a FIX or a QUICK-FIX"),
    (lambda r: P.write(r, "daw/tickets/%s/state.json" % TICKET, "{"), "cannot be read"),
    (write_change, "change is " + CHANGE),
    (lambda r: P.write(r, RECEIPT, json.dumps(body_of(r))), "journal does not record"),
], ids=["reason", "archived", "specs", "a-feature", "before", "no-state", "a-change", "bytes"])
def test_a_receipt_of_no_change_that_is_not_the_steps_is_refused(fix, how, said):
    ok(to_closeout(fix))
    assert specs().receipt_problem(str(fix), TICKET) is None
    how(fix)
    why = specs().receipt_problem(str(fix), TICKET)
    assert why and said in why, why


# ── A branch stacked on a ticket whose change is applied ─────────────────────

M = _load("test_specs_merge")
small, repo = M.small, M.repo           # its repository, with an `origin` and one description
FOURTH = "FIX-004"


def stacked(repo, tier="BUG"):
    """A fix with the line on the branch of a FEATURE that is in CLOSEOUT."""
    M.start(repo, M.ONE, {M.CAPABILITY: M.FIRST_LIST})
    M.close(repo, M.ONE)
    git(repo, "checkout", "-q", "--no-track", "-b", "fix/FIX-004-a-typo")
    P.write(repo, specs().approved_document(FOURTH, tier), with_line("# RCA\n"))
    M.set_state(repo, FOURTH, "VERIFY", tier=tier)
    M.commit(repo, "fix: a typo")
    return M.state_of(FOURTH, "CLOSEOUT", tier=tier)


@pytest.mark.parametrize("tier", ["FIX", "QUICK-FIX"])
def test_what_the_ticket_under_it_applied_is_no_edit_by_hand(repo, tier):
    state = stacked(repo, tier)
    was = M.described(repo)
    assert "The first ticket's list." in was
    specs().run_step(str(repo), FOURTH, state)
    assert M.described(repo) == was
    assert json.loads((repo / M.receipt(FOURTH)).read_text(encoding="utf-8"))["unchanged"] == WHY


def test_an_edit_over_what_the_ticket_under_it_applied_is_refused(repo):
    state = stacked(repo)
    P.write(repo, M.SPEC, M.described(repo) + "\nBy hand.\n")
    M.commit(repo, "docs: by hand")
    with pytest.raises(specs().SpecsRefused, match=re.escape(M.SPEC)) as why:
        specs().run_step(str(repo), FOURTH, state)
    command = re.search(r"`(git checkout [^`]+)`", str(why.value))
    assert command, why.value
    git(repo, *command.group(1).split()[1:])
    assert "The first ticket's list." in M.described(repo), "it put back the default branch's"
    specs().run_step(str(repo), FOURTH, state)
