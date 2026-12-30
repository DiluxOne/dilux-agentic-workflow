"""#207: applying a change to `openspec/specs/`, and the step that does it.

`daw_specs.apply_change` is pure and is asked with texts; `compute`, `run_step`
and `revert_step` run on a small repository with a bare origin whose default
branch has two descriptions, and a ticket's change that adds, modifies, removes
and renames. A cut is a real one: another process that dies (`os._exit`) after
one of the step's actions. What a transition undoes when its commit is refused
runs through `transition.py`, on the ticket `tests/test_specs_verify.py` walks.
No model, no forge.
"""
import hashlib
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import daw_change  # noqa: E402

TICKET = "FEAT-001"
NAME = "feat-001-invoice-export"
CHANGE = "openspec/changes/" + NAME
RECEIPT = "daw/tickets/%s/receipts/specs-applied.json" % TICKET
STATE = {"phase": "CLOSEOUT", "tier": "FEATURE", "ticket": TICKET, "what": "openspec",
         "specs": "daw"}


def specs():
    """`daw_specs`, asserted present: at a tree without it each test fails on
    that, not on an ImportError that says nothing about the feature."""
    assert importlib.util.find_spec("daw_specs") is not None, "daw/scripts/daw_specs.py is missing"
    return importlib.import_module("daw_specs")


def _load(name):
    spec = importlib.util.spec_from_file_location("apply_fixture_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


V = _load("test_specs_verify")
git, ok = V.git, V.ok

INVOICES = """# invoices Specification

## Purpose
What the product does with an invoice, for whoever reads it next.

## Requirements

### Requirement: Show the list
THE system SHALL show the invoices of the owner.

#### Scenario: The owner opens the list
- **WHEN** the owner opens the list
- **THEN** THE system SHALL show their invoices

### Requirement: FR-07 Print an invoice
THE system SHALL print one invoice.

#### Scenario: AC-09 Print
- **WHEN** the owner prints an invoice
- **THEN** THE system SHALL send one page

### Requirement: Fax an invoice
THE system SHALL fax an invoice.

## Notes
A note somebody wrote, about FR-07.
"""
LEGACY = """# legacy Specification

## Requirements

### Requirement: Telex
THE system SHALL telex an invoice.
"""
DELTA_INVOICES = """## ADDED Requirements

### Requirement: FR-01 Export the list
THE system SHALL export the list as CSV.

```
# invoice,total
### Requirement: not a heading
```

#### Scenario: AC-01 The owner exports
- **WHEN** the owner exports the list
- **THEN** THE system SHALL return a CSV

## MODIFIED Requirements

### Requirement: FR-02 Print a document
THE system SHALL print an invoice on one or more pages.

#### Scenario: AC-02
- **WHEN** the owner prints an invoice
- **THEN** THE system SHALL send its pages

## REMOVED Requirements

### Requirement: FR-03 Fax an invoice
Nobody has a fax.

## RENAMED Requirements

- FROM: `### Requirement: Print an invoice`
- TO: `### Requirement: FR-02 Print a document`
"""
DELTA_LEGACY = "## REMOVED Requirements\n\n### Requirement: NFR-01 Telex\nNobody has one.\n"
DELTA_REPORTS = """## ADDED Requirements

### Requirement: FR-04 Monthly report
THE system SHALL report the month.
"""
# What the four operations leave of INVOICES, to the byte.
INVOICES_AFTER = """# invoices Specification

## Purpose
What the product does with an invoice, for whoever reads it next.

## Requirements

### Requirement: Show the list
THE system SHALL show the invoices of the owner.

#### Scenario: The owner opens the list
- **WHEN** the owner opens the list
- **THEN** THE system SHALL show their invoices

### Requirement: Print a document
THE system SHALL print an invoice on one or more pages.

#### Scenario: Scenario 1
- **WHEN** the owner prints an invoice
- **THEN** THE system SHALL send its pages

### Requirement: Export the list
THE system SHALL export the list as CSV.

```
# invoice,total
### Requirement: not a heading
```

#### Scenario: The owner exports
- **WHEN** the owner exports the list
- **THEN** THE system SHALL return a CSV

## Notes
A note somebody wrote, about FR-07.
"""
DELTAS = {"invoices": DELTA_INVOICES, "legacy": DELTA_LEGACY, "reports": DELTA_REPORTS}


def path_of(capability):
    return "openspec/specs/%s/spec.md" % capability


def write_change(root, deltas, change=CHANGE):
    V.P.write(root, change + "/proposal.md", "## Why\nInvoices are copied by hand.\n")
    for capability, text in deltas.items():
        V.P.write(root, "%s/specs/%s/spec.md" % (change, capability), text)


def parsed(tmp_path, deltas):
    write_change(tmp_path, deltas)
    return daw_change.parse_change(str(tmp_path), CHANGE)


def applied(tmp_path, before, delta):
    return specs().apply_change({"invoices": before},
                                parsed(tmp_path, {"invoices": delta}))["invoices"]


# ── apply_change: pure, by name, in one order ────────────────────────────────

def test_the_four_operations_leave_exactly_the_text_expected(tmp_path):
    before = {"invoices": INVOICES, "legacy": LEGACY, "reports": None, "other": "kept as it is"}
    kept = dict(before)
    after = specs().apply_change(before, parsed(tmp_path, DELTAS))
    assert before == kept, "apply_change changed what it was given"
    assert after["invoices"] == INVOICES_AFTER
    assert after["legacy"] is None, "a capability with no requirement left keeps a description"
    assert after["other"] == "kept as it is"
    assert after["reports"] == (
        "# reports Specification\n\n## Purpose\nWhat the capability `reports` does today, as first "
        "described by the OpenSpec change `%s`.\n\n## Requirements\n\n### Requirement: Monthly "
        "report\nTHE system SHALL report the month.\n" % NAME)


def test_a_new_capability_takes_the_deltas_own_purpose(tmp_path):
    text = applied(tmp_path, None, "## Purpose\nWhat we owe and are owed.\n\n" + DELTA_REPORTS)
    assert "\n## Purpose\nWhat we owe and are owed.\n\n## Requirements\n" in text


def test_the_order_is_renamed_removed_modified_added(tmp_path):
    before = "## Requirements\n\n### Requirement: A\none\n\n### Requirement: B\ntwo\n"
    text = applied(tmp_path, before, (
        "## ADDED Requirements\n### Requirement: B\nnew b\n### Requirement: A\nnew a\n"
        "## MODIFIED Requirements\n### Requirement: C\nchanged\n"
        "## REMOVED Requirements\n### Requirement: B\ngone\n"
        "## RENAMED Requirements\n- FROM: A\n- TO: C\n"))
    assert text == ("## Requirements\n\n### Requirement: C\nchanged\n\n### Requirement: B\nnew b\n\n"
                    "### Requirement: A\nnew a\n")


def test_a_description_with_no_requirements_section_gets_one(tmp_path):
    text = applied(tmp_path, "# invoices\n\nSome prose.", DELTA_REPORTS)
    assert text == ("# invoices\n\nSome prose.\n\n## Requirements\n\n### Requirement: Monthly "
                    "report\nTHE system SHALL report the month.\n")


def _delta(kind, *names):
    return "## %s Requirements\n" % kind + "".join(
        "\n### Requirement: %s\nTHE system SHALL.\n" % n for n in names)


@pytest.mark.parametrize("before, delta, named", [
    (INVOICES, _delta("ADDED", "FR-01 Show the list"), "Show the list"),
    (INVOICES, _delta("ADDED", "FR-01 New", "FR-02 New"), "New"),
    (INVOICES, _delta("MODIFIED", "FR-01 Show the lists"), "Show the lists"),
    (INVOICES, _delta("MODIFIED", "FR-01 Show the list", "FR-02 Show the list"), "Show the list"),
    (INVOICES, _delta("REMOVED", "FR-01 show the list"), "show the list"),
    (INVOICES, "## RENAMED Requirements\n- FROM: Nothing\n- TO: Something\n", "Nothing"),
    (INVOICES, "## RENAMED Requirements\n- FROM: Show the list\n- TO: Fax an invoice\n",
     "Fax an invoice"),
    (INVOICES, "## RENAMED Requirements\n- FROM: Show the list\n", "Show the list"),
    (INVOICES, "## RENAMED Requirements\n- TO: Show the list\n", "Show the list"),
    (INVOICES, "## RENAMED Requirements\nThe list is the ledger now.\n", "RENAMED"),
    (INVOICES, _delta("RENAMED", "FR-01 Ledger"), "Ledger"),
    (INVOICES, _delta("ADDED", "FR-01"), "FR-01"),
    (INVOICES + "\n### Requirement: FR-02 Show the list\nTwice.\n", _delta("ADDED", "New"),
     "Show the list"),
    (INVOICES + "\n### Requirement: NFR-02\nNo name.\n", _delta("ADDED", "New"), "NFR-02"),
    (None, _delta("MODIFIED", "FR-01 Show the list"), "Show the list"),
    (None, _delta("REMOVED", "FR-01 Show the list"), "Show the list"),
    (None, "## RENAMED Requirements\n- FROM: Old\n- TO: New\n", "Old"),
    (INVOICES, "## ADDED Requirements\n\nNothing under it.\n", "no requirement"),
], ids=["added-exists", "added-twice", "modified-missing", "modified-twice", "removed-by-case",
        "renamed-missing", "renamed-onto", "no-to", "no-from", "no-pair", "renamed-heading",
        "number-only", "two-in-the-description", "number-only-described", "modified-none",
        "removed-none", "renamed-none", "empty"])
def test_what_does_not_apply_is_refused_naming_capability_and_requirement(
        tmp_path, before, delta, named):
    with pytest.raises(specs().SpecsRefused) as why:
        applied(tmp_path, before, delta)
    assert "`invoices`" in str(why.value) and named in str(why.value), why.value


def test_a_capability_whose_description_was_not_read_is_refused(tmp_path):
    change = parsed(tmp_path, {"invoices": DELTA_REPORTS})
    with pytest.raises(specs().SpecsRefused, match="`invoices`"):
        specs().apply_change({}, change)


# ── A small repository with a ticket at the end of VERIFY ────────────────────

@pytest.fixture(scope="module")
def small(tmp_path_factory):
    base = tmp_path_factory.mktemp("specs-apply")
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as mp:
        V.D._set_env(base / "home", mp)
        repo = base / "first"
        git(base, "init", "-q", "--bare", "-b", "main", str(base / "origin.git"))
        git(base, "init", "-q", "-b", "main", str(repo))
        V.P.write(repo, ".gitignore", ".daw-sessions/\n")
        V.P.write(repo, path_of("invoices"), INVOICES)
        V.P.write(repo, path_of("legacy"), LEGACY)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "init")
        git(repo, "remote", "add", "origin", str(base / "origin.git"))
        git(repo, "push", "-q", "origin", "main")
        git(repo, "checkout", "-q", "-b", "feat/FEAT-001-invoice-export")
        write_change(repo, DELTAS)
        V.P.write(repo, "daw/tickets/%s/state.json" % TICKET,
                  json.dumps(dict(STATE, phase="VERIFY", gates={}, history=[])))
        V.P.write(repo, "daw/tickets/%s/journal.jsonl" % TICKET, '{"record": "gates"}\n')
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "docs: the change")
    return base


@pytest.fixture()
def repo(small, tmp_path, monkeypatch):
    return V.copy_of(small, tmp_path, monkeypatch)


def files(repo, *under):
    """Every file under these folders and its bytes."""
    out = {}
    for top in under or ("openspec", "daw"):
        for base, _, names in os.walk(repo / top):
            for name in names:
                path = os.path.join(base, name)
                with open(path, "rb") as fh:
                    out[os.path.relpath(path, repo)] = fh.read()
    return out


def index(repo):
    return git(repo, "ls-files", "-s", "--", "openspec")


def all_of(repo):
    return files(repo), index(repo), git(repo, "status", "--porcelain")


def step(repo):
    return specs().run_step(str(repo), TICKET, STATE)


def base_of(repo):
    return git(repo, "rev-parse", "origin/main")


# ── compute ──────────────────────────────────────────────────────────────────

def test_compute_reads_the_base_and_never_the_disk(repo):
    V.P.write(repo, path_of("invoices"), "edited on the disk\n")
    before, after = specs().compute(str(repo), TICKET, base_of(repo))
    assert before == {"invoices": INVOICES, "legacy": LEGACY, "reports": None}
    assert after["invoices"] == INVOICES_AFTER and after["legacy"] is None
    archived = "openspec/changes/archive/2026-01-01-" + NAME
    os.makedirs(repo / "openspec/changes/archive")
    os.rename(repo / CHANGE, repo / archived)
    assert specs().compute(str(repo), TICKET, base_of(repo)) == (before, after)


@pytest.mark.parametrize("base", ["0" * 40, "nowhere", "", "--all", None])
def test_a_base_git_cannot_read_is_no_verdict_and_never_an_empty_one(repo, base):
    with pytest.raises(specs().SpecsUnknown):
        specs().compute(str(repo), TICKET, base)


def test_a_description_git_lost_is_no_verdict(repo):
    sha = git(repo, "rev-parse", "origin/main:" + path_of("invoices"))
    for top in (repo, repo.parent / "origin.git"):
        for held in top.glob("**/objects/%s/%s" % (sha[:2], sha[2:])):
            held.chmod(0o644)
            held.unlink()
    with pytest.raises(specs().SpecsUnknown):
        specs().compute(str(repo), TICKET, base_of(repo))


def test_a_ticket_with_no_change_is_refused(repo):
    shutil.rmtree(repo / CHANGE)
    with pytest.raises(specs().SpecsRefused, match="no OpenSpec change"):
        specs().compute(str(repo), TICKET, base_of(repo))


# ── run_step: every check before the first write ─────────────────────────────

def test_the_step_writes_the_descriptions_and_stages_them(repo):
    P = V.P
    P.write(repo, "openspec/notes.md", "not DAW's to stage\n")
    step(repo)
    assert (repo / path_of("invoices")).read_text(encoding="utf-8") == INVOICES_AFTER
    assert not (repo / "openspec/specs/legacy").exists()
    staged = git(repo, "diff", "--cached", "--no-renames", "--name-status").splitlines()
    place = V.archived(repo)
    assert staged == sorted(
        ["D\t%s/%s" % (CHANGE, f) for f in ["proposal.md"] + ["specs/%s/spec.md" % c for c in DELTAS]]
        + ["A\t%s/%s" % (place, f) for f in ["proposal.md"] + ["specs/%s/spec.md" % c for c in DELTAS]]
        + ["M\t" + path_of("invoices"), "D\t" + path_of("legacy"), "A\t" + path_of("reports")],
        key=lambda ln: ln.split("\t")[1])


def _symlinked(repo):
    os.rename(repo / "openspec/specs/invoices", repo / "openspec/moved")
    os.symlink(repo / "openspec/moved", repo / "openspec/specs/invoices")


def _symlinked_archive(repo):
    (repo / "elsewhere").mkdir()
    os.symlink(repo / "elsewhere", repo / "openspec/changes/archive")


def _both(repo):
    shutil.copytree(repo / CHANGE, repo / "openspec/changes/archive" / ("2026-01-01-" + NAME))


@pytest.mark.parametrize("how, said", [
    (lambda r: V.P.write(r, path_of("invoices"), INVOICES + "By hand.\n"), path_of("invoices")),
    (lambda r: V.P.write(r, path_of("reports"), "# in no receipt of this branch\n"),
     "daw.py specs apply"),
    (lambda r: os.unlink(r / path_of("legacy")) or V.P.write(
        r, CHANGE + "/specs/legacy/spec.md", _delta("ADDED", "FR-05 Pigeon")), path_of("legacy")),
    (_symlinked, "symlink"), (_symlinked_archive, "symlink"), (_both, "2 places"),
    (lambda r: V.P.write(r, ".gitignore", ".daw-sessions/\nopenspec/changes/archive/\n"), "ignores"),
    (lambda r: V.P.write(r, ".gitignore", ".daw-sessions/\nopenspec/specs/\n"), "ignores"),
    (lambda r: V.P.write(r, CHANGE + "/specs/invoices/spec.md", _delta("MODIFIED", "FR-01 X")),
     "requirement `X`"),
    (lambda r: V.P.write(r, CHANGE + "/specs/spec.md", DELTA_REPORTS), "under no capability"),
    (lambda r: (r / path_of("invoices")).write_bytes(b"\xff\xfe"), "UTF-8"),
], ids=["edited", "unexplained", "deleted", "symlink", "archive-symlink", "both", "archive-ignored",
        "specs-ignored", "does-not-apply", "no-capability", "not-utf8"])
def test_a_refusal_comes_before_any_write(repo, how, said):
    how(repo)
    was = all_of(repo)
    with pytest.raises(specs().SpecsRefused) as why:
        step(repo)
    assert said in str(why.value), why.value
    assert all_of(repo) == was, "a refused step wrote something"


def test_a_branch_with_no_default_branch_is_no_verdict(repo):
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    git(repo, "branch", "-q", "-D", "main")
    was = all_of(repo)
    with pytest.raises(specs().SpecsUnknown):
        step(repo)
    assert all_of(repo) == was


@pytest.mark.parametrize("state", [
    dict(STATE, specs=None), {k: v for k, v in STATE.items() if k != "specs"},
    dict(STATE, tier="FIX", specs=None), dict(STATE, tier="QUICK-FIX", specs=None)])
def test_the_step_is_only_of_a_ticket_with_specs_daw(repo, state):
    was = all_of(repo)
    for name in ("run_step", "revert_step"):
        undo = getattr(specs(), name)(str(repo), TICKET, state)
        assert all_of(repo) == was, name
        assert undo() is None and all_of(repo) == was, name


def test_a_description_with_crlf_keeps_it(repo):
    (repo / path_of("invoices")).write_bytes(INVOICES.replace("\n", "\r\n").encode("utf-8"))
    was = files(repo)
    undo = step(repo)
    assert (repo / path_of("invoices")).read_bytes() == \
        INVOICES_AFTER.replace("\n", "\r\n").encode("utf-8")
    assert undo() is None and files(repo) == was


# ── C5: a scenario whose test does not exist ─────────────────────────────────

TESTED = "tests/test_export.py"
SCENARIO = "AC-01 The owner exports"


def names_test(repo, line, scenario=SCENARIO, capability="invoices"):
    """The change with `line` at the end of one of its scenarios."""
    path = "%s/specs/%s/spec.md" % (CHANGE, capability)
    head, sep, rest = (repo / path).read_text(encoding="utf-8").partition(
        "#### Scenario: %s\n" % scenario)
    assert sep, scenario
    body, end, after = rest.partition("\n\n")
    V.P.write(repo, path, head + sep + body + "\n" + line + (end or "\n") + after)


def refused_step(repo):
    """The step's refusal, once it is known that nothing was written."""
    was = all_of(repo)
    with pytest.raises(specs().SpecsRefused) as why:
        step(repo)
    assert all_of(repo) == was, "a refused step wrote something"
    return str(why.value)


@pytest.mark.parametrize("content", [None, "def test_other():\n    pass\n",
                                     "def test_export_all():\n    pass\n",
                                     "def my_test_export():\n    pass\n"],
                         ids=["no-file", "no-name", "longer-name", "ends-alike"])
def test_c5_a_scenario_whose_test_is_missing_stops_the_step_naming_both(repo, content):
    names_test(repo, "- **TEST** %s::test_export" % TESTED)
    if content is not None:
        V.P.write(repo, TESTED, content)
    said = refused_step(repo)
    assert "`%s`" % SCENARIO in said and "`%s::test_export`" % TESTED in said, said
    assert "`invoices`" in said and "PLAN" in said, said
    # Written, it lets the step through.
    V.P.write(repo, TESTED, "def test_export():\n    pass\n")
    step(repo)


def test_c5_every_missing_test_is_named(repo):
    names_test(repo, "- **TEST** tests/test_a.py::test_a")
    names_test(repo, "- **TEST** tests/test_b.py::test_b", scenario="AC-02")
    said = refused_step(repo)
    for each in (SCENARIO, "AC-02", "tests/test_a.py::test_a", "tests/test_b.py::test_b"):
        assert "`%s`" % each in said, said


def missing(repo, texts):
    assert hasattr(specs(), "missing_tests"), "daw_specs looks no test up"
    return specs().missing_tests(repo, texts)


def _linked_file(repo):
    V.P.write(repo, "elsewhere.py", "def test_export():\n    pass\n")
    (repo / "tests").mkdir()
    os.symlink(repo / "elsewhere.py", repo / TESTED)


def _linked_folder(repo):
    V.P.write(repo, "elsewhere/test_export.py", "def test_export():\n    pass\n")
    os.symlink(repo / "elsewhere", repo / "tests")


def _a_pipe(repo):
    (repo / "tests").mkdir()
    os.mkfifo(repo / TESTED)


@pytest.mark.parametrize("how", [_linked_file, _linked_folder, _a_pipe,
                                 lambda r: (r / TESTED).mkdir(parents=True)],
                         ids=["symlink", "symlinked-folder", "pipe", "folder"])
def test_c5_a_test_is_a_regular_file_of_the_repository(repo, monkeypatch, how):
    names_test(repo, "- **TEST** %s::test_export" % TESTED)
    how(repo)
    real = open

    def guarded(path, *args, **kwargs):     # reading the pipe would never end
        assert not str(path).endswith(TESTED), "it was opened"
        return real(path, *args, **kwargs)
    monkeypatch.setattr("builtins.open", guarded)
    assert "`%s::test_export`" % TESTED in refused_step(repo)


def test_c5_a_requirement_the_ticket_does_not_touch_is_not_looked_up(repo):
    gone = "- **TEST** tests/gone.py::test_gone"
    described = INVOICES.replace("SHALL show their invoices\n",
                                 "SHALL show their invoices\n%s\n" % gone)
    assert gone in described
    V.P.write(repo, path_of("invoices"), described)
    git(repo, "commit", "-q", "-m", "docs: described", "--", path_of("invoices"))
    git(repo, "push", "-q", "origin", "HEAD:main")
    # Nor a scenario under a requirement the change removes.
    V.P.write(repo, CHANGE + "/specs/legacy/spec.md",
              DELTA_LEGACY + "\n#### Scenario: AC-07 Telex\n%s\n" % gone)
    step(repo)
    assert gone in (repo / path_of("invoices")).read_text(encoding="utf-8")


def test_c5_the_test_line_goes_into_the_description_with_its_scenario(repo):
    line = "- **TEST** %s::test_export" % TESTED
    names_test(repo, line)
    V.P.write(repo, TESTED, "def test_export():\n    pass\n")
    step(repo)
    assert (repo / path_of("invoices")).read_text(encoding="utf-8") == INVOICES_AFTER.replace(
        "SHALL return a CSV\n", "SHALL return a CSV\n%s\n" % line)


def test_c5_a_ticket_approved_before_its_spec_named_tests_is_not_held_to_it(repo):
    names_test(repo, "- **TEST** %s::test_export" % TESTED)
    receipt = "daw/tickets/%s/receipts/spec-validated-0123456789ab" % TICKET
    V.P.write(repo, receipt, "spec-%s.md\ntier: FEATURE\nfacts: none\ntests: 1\n" % TICKET)
    assert SCENARIO in refused_step(repo)
    V.P.write(repo, receipt, "spec-%s.md\ntier: FEATURE\nfacts: none\n" % TICKET)
    step(repo)


SCENARIO_WITH = "### Requirement: R\nTHE system SHALL.\n\n#### Scenario: S\n- **WHEN** x\n%s\n"


@pytest.mark.parametrize("line", [
    "- **TEST** ../out.py::test_x", "- **TEST** tests/../../out.py::test_x",
    "- **TEST** /etc/hosts::localhost", "- **TEST** C:/out.py::test_x",
    "- **TEST** ./here.py::test_x", "- **TEST** tests//here.py::test_x",
    "- **TEST** tests\\here.py::test_x", "- **TEST** here.py", "- **TEST** here.py::",
    "- **TEST** ::test_x", "- **TEST** `here.py::test_x`", "- **TEST** here.py::[x]",
    "- **TEST**", "  - **TEST** here.py::test_x", "* **TEST** here.py::test_x",
    "- **TEST:** here.py::test_x", "- **TEST** here.py::test_x\0"])
def test_c5_a_line_that_is_not_one_is_missing_and_opens_nothing(repo, monkeypatch, line):
    V.P.write(repo, "here.py", "def test_x():\n    pass\n")
    V.P.write(repo.parent, "out.py", "def test_x():\n    pass\n")
    outside = []
    real = open
    monkeypatch.setattr("builtins.open", lambda path, *a, **k: outside.append(str(path))
                        or real(path, *a, **k))
    got = missing(str(repo), {"invoices": SCENARIO_WITH % line})
    assert [(cap, scn) for cap, scn, _ in got] == [("invoices", "S")], got
    assert not [p for p in outside if p.endswith(("out.py", "hosts"))], outside


@pytest.mark.parametrize("line", [
    "- **TEST** here.py::test_x", "- **TEST** here.py::TestX::test_x",
    "- **TEST** here.py::test_x[one-1]", "- **TEST** here.py::exports the whole list  "])
def test_c5_a_line_whose_test_is_there_is_not_missing(repo, line):
    V.P.write(repo, "here.py", "class TestX:\n    def test_x(self):\n        'exports the whole list'\n")
    assert missing(str(repo), {"invoices": SCENARIO_WITH % line, "none": None}) == []


@pytest.mark.parametrize("text", [
    SCENARIO_WITH % "```\n- **TEST** gone.py::test_x\n```",
    "### Requirement: R\n- **TEST** gone.py::test_x\n",
    "#### Scenario: under no requirement\n- **TEST** gone.py::test_x\n",
    SCENARIO_WITH % "\n## Notes\n- **TEST** gone.py::test_x",
    SCENARIO_WITH % "The word TEST, and gone.py::test_x.",
], ids=["fence", "outside-a-scenario", "no-requirement", "after-it", "prose"])
def test_c5_what_is_not_in_a_scenario_is_no_test_line(repo, text):
    assert missing(str(repo), {"invoices": text}) == []


# ── C7: a step cut off halfway, run again, ends as in one go ─────────────────

# Another process runs the step (or the whole transition) and dies right after,
# or right before, one call of one of its actions.
CUT = """
import os, sys
sys.path.insert(0, sys.argv[1])
import daw_receipt, daw_specs, daw_state, daw_tests
module, name, nth, when, day = sys.argv[2:7]
if day != "-":
    daw_receipt.now_iso = lambda: day + "T10:00:00Z"
if module != "-":
    held = {"daw_specs": daw_specs, "daw_receipt": daw_receipt, "daw_tests": daw_tests,
            "os": os}[module]
    real, calls = getattr(held, name), []
    def cut(*args, **kwargs):
        calls.append(name)
        if when == "before" and len(calls) == int(nth):
            os._exit(9)
        out = real(*args, **kwargs)
        if when == "after" and len(calls) == int(nth):
            os._exit(9)
        return out
    setattr(held, name, cut)
if len(sys.argv) > 7:
    import runpy
    script = os.path.join(sys.argv[1], "transition.py")
    sys.argv = [script] + sys.argv[7:]
    runpy.run_path(script, run_name="__main__")
else:
    daw_specs.run_step(os.getcwd(), "FEAT-001", {"tier": "FEATURE", "specs": "daw"})
"""


def run_cut(repo, module="-", name="-", nth=1, when="after", day="-", argv=()):
    return subprocess.run([sys.executable, "-c", CUT, SCRIPTS, module, name, str(nth), when, day,
                           *argv], capture_output=True, text=True, cwd=str(repo))


def witnesses(repo):
    text = (repo / ("daw/tickets/%s/journal.jsonl" % TICKET)).read_text(encoding="utf-8")
    return [json.loads(ln) for ln in text.splitlines() if "specs-applied.json" in ln]


def result(repo):
    """What the step leaves, the moment of its witness apart."""
    return (files(repo, "openspec"), index(repo), (repo / RECEIPT).read_bytes(),
            [w["sha256"] for w in witnesses(repo)],
            sorted(ln for ln in git(repo, "status", "--porcelain").splitlines()))


CUTS = [("os", "replace", 1, "before"), ("os", "replace", 1, "after"), ("os", "unlink", 1, "after"),
        ("os", "replace", 2, "after"), ("os", "rename", 1, "before"), ("os", "rename", 1, "after"),
        ("daw_receipt", "witness", 1, "before"), ("daw_receipt", "witness", 1, "after"),
        ("daw_specs", "_stage", 1, "before"), ("daw_specs", "_stage", 1, "after")]


@pytest.fixture(scope="module")
def one_go(small, tmp_path_factory):
    """What the step leaves when nothing cuts it, on 2 March."""
    with pytest.MonkeyPatch.context() as mp:
        repo = V.copy_of(small, tmp_path_factory.mktemp("one-go"), mp)
        r = run_cut(repo, day="2026-03-02")
        assert r.returncode == 0, r.stderr[-1500:]
        return result(repo)


@pytest.mark.parametrize("module, name, nth, when", CUTS)
def test_c7_a_step_cut_and_run_again_ends_as_in_one_go(repo, one_go, module, name, nth, when):
    r = run_cut(repo, module, name, nth, when, day="2026-03-02")
    assert r.returncode == 9, "the cut never came: %s" % r.stderr[-1500:]
    r = run_cut(repo, day="2026-03-02")
    assert r.returncode == 0, r.stderr[-1500:]
    assert result(repo) == one_go


def test_c7_run_again_on_another_day_the_archive_keeps_its_first_date(repo, one_go):
    assert run_cut(repo, "os", "rename", 1, "after", day="2026-03-02").returncode == 9
    r = run_cut(repo, day="2026-03-05")
    assert r.returncode == 0, r.stderr[-1500:]
    assert V.archived(repo).endswith("/2026-03-02-" + NAME)
    assert result(repo) == one_go


def test_c7_a_finished_step_run_again_changes_nothing(repo, one_go):
    for day in ("2026-03-02", "2026-03-09"):
        assert run_cut(repo, day=day).returncode == 0
    assert result(repo) == one_go


@pytest.mark.parametrize("module, name, nth, when", CUTS)
def test_c7_undoing_a_resumed_step_goes_back_to_before_it(repo, module, name, nth, when):
    was = all_of(repo)
    assert run_cut(repo, module, name, nth, when).returncode == 9
    undo = step(repo)
    assert undo() is None
    assert all_of(repo) == was


def test_c7_an_edit_made_after_the_cut_is_not_written_over(repo):
    assert run_cut(repo, "os", "rename", 1, "after").returncode == 9
    with open(repo / path_of("invoices"), "a", encoding="utf-8") as fh:
        fh.write("By hand.\n")
    was = all_of(repo)
    with pytest.raises(specs().SpecsRefused, match="lose an edit"):
        step(repo)
    assert all_of(repo) == was


# ── Undo, and going back ─────────────────────────────────────────────────────

def test_the_undo_puts_back_the_tree_the_index_and_the_journal(repo):
    # A part of the change staged and a part not: the index comes back as it was.
    V.P.write(repo, CHANGE + "/design.md", "Staged.\n")
    git(repo, "add", "--", CHANGE)
    V.P.write(repo, CHANGE + "/design.md", "And edited after.\n")
    was = all_of(repo)
    undo = step(repo)
    assert all_of(repo) != was
    assert undo() is None
    assert all_of(repo) == was
    assert undo() is None and all_of(repo) == was, "an undo called twice is not the same"


@pytest.mark.parametrize("name", ["_move", "_stage"])
def test_a_step_that_fails_halfway_leaves_nothing(repo, monkeypatch, name):
    was = all_of(repo)
    real, calls = getattr(specs(), name), []

    def fails(*args):
        calls.append(args)
        if len(calls) == 1:
            raise OSError("the disk is full")
        return real(*args)
    monkeypatch.setattr(specs(), name, fails)
    with pytest.raises(specs().SpecsUnknown, match="the disk is full"):
        step(repo)
    assert all_of(repo) == was


def test_going_back_opens_the_change_and_restores_the_descriptions(repo):
    was = files(repo, "openspec"), index(repo)
    step(repo)
    git(repo, "commit", "-q", "-m", "feat: the export")
    after = all_of(repo)
    undo = specs().revert_step(str(repo), TICKET, STATE)
    assert (files(repo, "openspec"), index(repo)) == was
    assert not (repo / RECEIPT).exists()
    assert undo() is None and all_of(repo) == after, "the undo of a go-back"
    # Taken back and done again, on what the commit had.
    specs().revert_step(str(repo), TICKET, STATE)
    step(repo)
    assert files(repo, "openspec") == {k: v for k, v in after[0].items() if k.startswith("openspec")}


def test_going_back_over_nothing_does_nothing(repo):
    was = all_of(repo)
    undo = specs().revert_step(str(repo), TICKET, STATE)
    assert all_of(repo) == was
    assert undo() is None and all_of(repo) == was


def _edited_with_its_receipt(repo):
    """The description edited, and the receipt told that it is what the step wrote."""
    V.P.write(repo, path_of("invoices"), "By hand.\n")
    body = json.loads((repo / RECEIPT).read_text(encoding="utf-8"))
    body["specs"][path_of("invoices")]["after"] = hashlib.sha256(b"By hand.\n").hexdigest()
    V.P.write(repo, RECEIPT, json.dumps(body, indent=2, sort_keys=True) + "\n")


@pytest.mark.parametrize("how, said", [
    (_edited_with_its_receipt, "specs-applied.json"),
    (lambda r: V.P.write(r, path_of("invoices"), "By hand.\n"), path_of("invoices")),
    (lambda r: V.P.write(r, path_of("legacy"), "By hand.\n"), path_of("legacy")),
    (lambda r: os.unlink(r / RECEIPT), "specs-applied.json"),
    (lambda r: V.P.write(r, RECEIPT, "{}\n"), "specs-applied.json")],
    ids=["edited-receipt", "edited", "written-again", "no-receipt", "forged-receipt"])
def test_going_back_refuses_what_it_would_lose_naming_it(repo, how, said):
    step(repo)
    how(repo)
    was = all_of(repo)
    with pytest.raises(specs().SpecsRefused) as why:
        specs().revert_step(str(repo), TICKET, STATE)
    assert said in str(why.value), why.value
    assert all_of(repo) == was


def test_a_go_back_cut_halfway_is_finished_by_the_next(repo):
    was = files(repo, "openspec"), index(repo)
    step(repo)
    real = os.rename
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(specs()._Back, "__call__", lambda self: None)     # a kill undoes nothing

        def cut(src, dst):
            real(src, dst)
            raise KeyboardInterrupt
        mp.setattr(os, "rename", cut)
        with pytest.raises(KeyboardInterrupt):
            specs().revert_step(str(repo), TICKET, STATE)
    specs().revert_step(str(repo), TICKET, STATE)
    assert (files(repo, "openspec"), index(repo)) == was and not (repo / RECEIPT).exists()


# ── Through transition.py, on the ticket walked to VERIFY ────────────────────

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return V.build(tmp_path_factory.mktemp("specs-apply-walk"))


@pytest.fixture()
def walked(built, tmp_path, monkeypatch):
    return V.copy_of(built, tmp_path, monkeypatch)


CLOSEOUT = ("--graph", V.P.GRAPH, "--to", "CLOSEOUT", "--action", "verified", "--write")


def test_c7_a_transition_cut_after_the_step_is_taken_again(walked):
    r = run_cut(walked, "daw_specs", "run_step", 1, "after", argv=CLOSEOUT)
    assert r.returncode == 9, r.stderr[-1500:]
    assert V.state(walked)["phase"] == "VERIFY"
    ok(V.to_closeout(walked))
    assert V.state(walked)["phase"] == "CLOSEOUT"
    git(walked, "commit", "-q", "-m", "feat: the export")
    ok(V.transition(walked, "--claim", "commit", "--write"))
    assert git(walked, "status", "--porcelain") == "" and len(witnesses(walked)) == 1


def _refused_commit(repo):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'not today' >&2\nexit 1\n")
    hook.chmod(0o755)
    return "not today"


def _rejected_push(repo):
    other = repo.parent / "other"
    git(repo.parent, "clone", "-q", "--branch", V.BRANCH, str(repo.parent / "origin.git"), str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "another machine")
    git(other, "push", "-q", "origin", V.BRANCH)
    return "rejected"


@pytest.mark.parametrize("stop", [_refused_commit, _rejected_push])
def test_a_transition_that_does_not_land_leaves_openspec_as_it_was(walked, stop):
    said = stop(walked)
    was, head = all_of(walked), git(walked, "rev-parse", "HEAD")
    r = V.to_closeout(walked)
    assert r.returncode == 2 and said in r.stderr, r.stderr[-1500:]
    assert (all_of(walked), git(walked, "rev-parse", "HEAD")) == (was, head)


def test_a_state_that_cannot_be_written_leaves_openspec_as_it_was(walked):
    was = all_of(walked)
    code = CUT.replace('if len(sys.argv) > 7:', '''
real_replace = os.replace
def full(src, dst):
    if str(dst).endswith("state.json"):
        raise OSError("the disk is full")
    return real_replace(src, dst)
os.replace = full
if len(sys.argv) > 7:''')
    r = subprocess.run([sys.executable, "-c", code, SCRIPTS, "-", "-", "1", "after", "-", *CLOSEOUT],
                       capture_output=True, text=True, cwd=str(walked))
    assert r.returncode == 2 and "the disk is full" in r.stderr, r.stderr[-1500:]
    assert all_of(walked) == was


def test_a_change_that_does_not_apply_stops_the_edge_and_says_which(walked):
    V.P.write(walked, V.DESCRIPTION, "# by hand\n")
    was = all_of(walked)
    r = V.to_closeout(walked)
    assert r.returncode == 2 and "nothing was written" in r.stderr and V.DESCRIPTION in r.stderr
    assert all_of(walked) == was and V.state(walked)["phase"] == "VERIFY"


def test_back_to_verify_takes_it_back_and_the_next_closeout_does_it_again(walked):
    was = files(walked, "openspec")
    ok(V.to_closeout(walked))
    git(walked, "commit", "-q", "-m", "feat: the export")
    V.P.write(walked, ".daw-work/goback-proposal.txt", "correction: CLOSEOUT -> VERIFY: a typo\n")
    ok(V.transition(walked, "--to", "VERIFY", "--action", "correction: a typo", "--write"))
    assert files(walked, "openspec") == was and not (walked / RECEIPT).exists()
    committed = git(walked, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    assert RECEIPT not in committed
    git(walked, "commit", "-q", "-m", "docs: the change is open again")
    V.validator(walked, "validate_verify.py", "docs/daw/reports/verify-%s.md" % TICKET)
    ok(V.transition(walked, "--claim", "verify", "--write"))
    ok(V.to_closeout(walked))
    assert (walked / V.DESCRIPTION).is_file() and (walked / RECEIPT).is_file()


def test_a_ticket_paused_at_closeout_resumes_without_the_step_again(walked):
    ok(V.to_closeout(walked))
    was = result(walked)
    old = dict(V.state(walked), phase="IDLE")
    new = V.state(walked)
    transition = V._load("transition", "daw/scripts/transition.py")
    assert transition._specs_step(str(walked), TICKET, old, new) is None
    assert result(walked) == was


def test_c5_the_edge_into_closeout_names_the_scenario_and_its_missing_test(walked):
    assert hasattr(V, "TESTS"), "the ticket's change names no test"
    os.unlink(walked / V.TESTS)
    git(walked, "commit", "-q", "-am", "test: gone")
    was = all_of(walked)
    r = V.to_closeout(walked)
    assert r.returncode == 2 and "nothing was written" in r.stderr, r.stderr[-1500:]
    assert "`AC-01 Owner exports the filtered list`" in r.stderr, r.stderr[-1500:]
    assert "`%s::test_form_visible`" % V.TESTS in r.stderr, r.stderr[-1500:]
    assert all_of(walked) == was and V.state(walked)["phase"] == "VERIFY"
