"""The OpenSpec bridge: a spec that names one change, and a receipt that seals it.

For a ticket with `what: openspec` the what lives in `openspec/changes/<name>` and
the ticket's spec writes only the how. Approving the spec approves both, so the
receipt hashes both (`daw_receipt.sealed_text`), and the spec gate refuses the
moment either one changes. The bridge is @mdiloreto's idea and code (#57,
part A), here chosen with a validated setting.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VALIDATE = os.path.join(ROOT, "daw", "scripts", "validate_spec.py")
CHANGE = "openspec/changes/add-export"


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, os.path.join(ROOT, "daw", "scripts"))
import daw_receipt  # noqa: E402

vt = _load("vt_seal", "daw/scripts/validate-transition.py")


def _fixture(marker, tag):
    """The healthy spec and PRD the suite already carries, read rather than
    copied (the same source tests/test_validators.py reads)."""
    suite = open(os.path.join(ROOT, "scripts/verify_install.sh"), encoding="utf-8").read()
    at = suite.index(marker)
    return suite[suite.index("\n", at) + 1:suite.index("\n" + tag, at)]


SPEC = _fixture('cat > "$VS/spec-FEAT-001.md" <<\'SPECEOF\'', "SPECEOF")
PRD = _fixture('cat > "$VP/docs/daw/prd/prd-FEAT-001.md" <<\'PRDEOF\'', "PRDEOF")
FIXPLAN = _fixture('cat > "$VS/fix-FIX-002.md" <<\'FIXEOF\'', "FIXEOF")

PROPOSAL = """## Why
Customers ask for their invoices as a spreadsheet they can file with their accountant.

## What Changes
- Every invoice list can be exported to CSV with the same filters the screen shows.
"""
REQUIREMENT = """## ADDED Requirements
### Requirement: Invoice export
The system SHALL export the filtered invoice list as CSV on request by the owner.

#### Scenario: Owner exports
- **WHEN** the owner asks for an export
- **THEN** a CSV with one row per invoice is returned
"""


def linked(spec=SPEC, change=CHANGE):
    """The healthy spec with the one line that names its change."""
    head, sep, rest = spec.partition("\n\n")
    return "%s\n\n**OpenSpec change:** `%s`\n%s%s" % (head, change, sep, rest)


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "proj"
    (r / "docs" / "daw" / "specs").mkdir(parents=True)
    (r / "docs" / "daw" / "prd").mkdir(parents=True)
    (r / "docs" / "daw" / "prd" / "prd-FEAT-001.md").write_text(PRD, encoding="utf-8")
    ch = r / CHANGE
    (ch / "specs" / "invoices").mkdir(parents=True)
    (ch / "proposal.md").write_text(PROPOSAL, encoding="utf-8")
    (ch / "tasks.md").write_text("- [ ] 1.1 Add the export\n", encoding="utf-8")
    (ch / "specs" / "invoices" / "spec.md").write_text(REQUIREMENT, encoding="utf-8")
    (r / ".daw-state.json").write_text(json.dumps(
        {"phase": "PLAN", "tier": "FEATURE", "ticket": "FEAT-001", "what": "openspec",
         "gates": {}, "history": []}))
    return r


def validate(repo, text, name="spec-FEAT-001.md", tier="FEATURE"):
    path = repo / "docs" / "daw" / "specs" / name
    path.write_text(text, encoding="utf-8")
    out = subprocess.run([sys.executable, VALIDATE, str(path), "--tier", tier],
                         capture_output=True, text=True, cwd=str(repo))
    return out, path


def failed(out, rule):
    return any(rule in ln and "❌" in ln for ln in out.stdout.splitlines())


def gate(repo):
    root = os.path.realpath(str(repo))
    state = json.load(open(os.path.join(root, ".daw-state.json")))
    return vt._spec_receipt_missing(root, state)


# ── C4: the spec names one change, writes only the how, and seals it ──────────

def test_a_spec_naming_one_change_with_only_the_how_passes(repo):
    out, _ = validate(repo, linked())
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr
    assert "✅ F-SPEC-OS-01" in out.stdout and "✅ F-SPEC-OS-02" in out.stdout
    assert "Seals: " + CHANGE in out.stdout


def test_the_receipt_names_the_change_and_its_digest_is_over_sealed_text(repo):
    out, path = validate(repo, linked())
    assert out.returncode == 0, out.stdout[-800:]
    text = path.read_text(encoding="utf-8")
    sealed = daw_receipt.sealed_text(str(path), text)
    assert sealed != text and sealed.startswith(text)
    for rel in ("proposal.md", "tasks.md", "specs/invoices/spec.md"):
        assert "%s/%s\0" % (CHANGE, rel) in sealed, rel
    name = "spec-validated-" + daw_receipt.digest_of(sealed)
    receipt = repo / ".daw-sessions" / name
    assert receipt.is_file(), os.listdir(repo / ".daw-sessions")
    assert "openspec: %s" % CHANGE in receipt.read_text().splitlines()
    assert not (repo / ".daw-sessions" / ("spec-validated-" + daw_receipt.digest_of(text))).exists()
    records = [json.loads(ln) for ln in open(repo / ".daw-journal.jsonl")]
    assert any(r.get("name") == name and r.get("openspec") == CHANGE for r in records)
    assert gate(repo) is None, "the gate does not open on the receipt the validator wrote"


def test_a_spec_naming_no_change_fails(repo):
    out, _ = validate(repo, SPEC)
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01"), out.stdout[-800:]


def test_a_spec_naming_two_changes_fails(repo):
    (repo / "openspec" / "changes" / "add-other").mkdir()
    (repo / "openspec" / "changes" / "add-other" / "proposal.md").write_text("## Why\nx\n")
    two = linked(linked(change="openspec/changes/add-other"))
    out, _ = validate(repo, two)
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01"), out.stdout[-800:]
    assert "exactly one" in out.stdout


def test_a_fix_plan_that_names_no_change_passes_and_keeps_todays_receipt(repo):
    # A FIX answers to an RCA, not to an OpenSpec change: a bug fix in an
    # openspec project is not made to invent one to get its receipt.
    out, path = validate(repo, FIXPLAN, name="fix-FIX-002.md", tier="FIX")
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr
    assert "F-SPEC-OS" not in out.stdout, out.stdout[-800:]
    name = "spec-validated-" + daw_receipt.digest_of(path.read_text(encoding="utf-8"))
    assert (repo / ".daw-sessions" / name).is_file(), os.listdir(repo / ".daw-sessions")


def test_a_fix_plan_that_names_a_change_is_held_to_the_bridge(repo):
    out, _ = validate(repo, linked(FIXPLAN), name="fix-FIX-002.md", tier="FIX")
    assert out.returncode == 0 and "✅ F-SPEC-OS-01" in out.stdout, out.stdout[-1500:]
    assert "Seals: " + CHANGE in out.stdout
    out, _ = validate(repo, linked(FIXPLAN) + "\n### Requirement: Invoice export\n",
                      name="fix-FIX-002.md", tier="FIX")
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-02"), out.stdout[-800:]
    out, _ = validate(repo, linked(FIXPLAN, "openspec/changes/add-nothing"),
                      name="fix-FIX-002.md", tier="FIX")
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01"), out.stdout[-800:]


@pytest.mark.parametrize("bad", ["openspec/changes/../../etc", "openspec/changes/Add_Export",
                                 "openspec/changes/-x", "changes/add-export",
                                 "openspec/changes/archive/2026-01-01-add-export"])
def test_a_change_name_that_is_not_one_fails(repo, bad):
    out, _ = validate(repo, linked(change=bad))
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01"), out.stdout[-800:]
    assert not list(repo.glob(".daw-sessions/spec-validated-*")), "a refused spec left a receipt"


def test_a_change_folder_that_does_not_exist_fails(repo):
    out, _ = validate(repo, linked(change="openspec/changes/add-nothing"))
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01"), out.stdout[-800:]


def test_a_change_with_no_proposal_fails(repo):
    os.remove(repo / CHANGE / "proposal.md")
    out, _ = validate(repo, linked())
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01") and "proposal.md" in out.stdout


@pytest.mark.parametrize("copied", [
    "### Requirement: Invoice export\n",
    "#### Scenario: Owner exports\n",
    "Customers ask for   their invoices as a spreadsheet they can file with their accountant.\n",
    "The system SHALL export the filtered invoice list as CSV on request by the owner.\n",
])
def test_a_spec_that_copies_the_what_fails(repo, copied):
    out, _ = validate(repo, linked() + "\n" + copied)
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-02"), out.stdout[-800:]


def test_a_short_line_shared_with_the_proposal_is_not_a_copy(repo):
    out, _ = validate(repo, linked() + "\n## Why\n")
    assert out.returncode == 0 and not failed(out, "F-SPEC-OS-02"), out.stdout[-800:]


def test_a_change_with_a_symlink_out_of_the_repo_is_refused(repo, tmp_path):
    outside = tmp_path / "secret.md"
    outside.write_text("x\n")
    os.symlink(outside, repo / CHANGE / "leak.md")
    out, _ = validate(repo, linked())
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01") and "symlink" in out.stdout


@pytest.mark.parametrize("link", ["proposal.md", "specs"])
def test_a_change_with_a_symlink_inside_the_repo_is_refused(repo, link):
    # A link the seal skipped would leave its target free to change after the
    # approval with the digest unchanged: docs/ is writable in DEFINE and PLAN.
    target = repo / "docs" / ("what.md" if link == "proposal.md" else "what")
    os.replace(repo / CHANGE / link, target)
    os.symlink(target, repo / CHANGE / link)
    out, _ = validate(repo, linked())
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01") and "symlink" in out.stdout
    assert not list(repo.glob(".daw-sessions/spec-validated-*")), "a refused spec left a receipt"
    with pytest.raises(daw_receipt.SealError):
        daw_receipt.change_files(str(repo), CHANGE)


def test_a_change_that_is_not_utf8_is_refused(repo):
    (repo / CHANGE / "blob.bin").write_bytes(b"\xff\xfe\x00")
    out, _ = validate(repo, linked())
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01"), out.stdout[-800:]


def test_a_change_past_the_caps_is_refused(repo, monkeypatch):
    monkeypatch.setattr(daw_receipt, "SEAL_MAX_FILES", 2)
    with pytest.raises(daw_receipt.SealError):
        daw_receipt.change_files(str(repo), CHANGE)


def test_a_what_the_helper_never_writes_stops_the_validation(repo):
    (repo / ".daw-state.json").write_text(json.dumps(
        {"phase": "PLAN", "tier": "FEATURE", "ticket": "FEAT-001", "what": "daw",
         "gates": {}, "history": []}))
    out, _ = validate(repo, linked())
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01"), out.stdout[-800:]
    assert ".daw-state.json" in out.stdout


# ── C5: an edit to the change after the seal drops the approval ───────────────

@pytest.mark.parametrize("edit", ["modify", "add", "remove"])
def test_editing_the_change_after_the_seal_drops_the_approval(repo, edit):
    out, path = validate(repo, linked())
    assert out.returncode == 0 and gate(repo) is None, out.stdout[-800:]
    target = repo / CHANGE
    if edit == "modify":
        with open(target / "tasks.md", "a", encoding="utf-8") as fh:
            fh.write("- [ ] 1.2 And also email it\n")
    elif edit == "add":
        (target / "design.md").write_text("## Context\nx\n")
    else:
        os.remove(target / "tasks.md")
    why = gate(repo)
    assert why and "OpenSpec change" in why, f"the gate stayed open after the change was {edit}ed"
    out, _ = validate(repo, path.read_text(encoding="utf-8"))
    assert out.returncode == 0, out.stdout[-800:]
    assert gate(repo) is None, "validating again did not reopen the gate"


def test_a_state_without_what_does_not_reopen_it(repo):
    out, _ = validate(repo, linked())
    assert out.returncode == 0
    with open(repo / CHANGE / "proposal.md", "a", encoding="utf-8") as fh:
        fh.write("- And PDFs, while we are at it.\n")
    assert gate(repo)
    state = json.load(open(repo / ".daw-state.json"))
    del state["what"]
    (repo / ".daw-state.json").write_text(json.dumps(state))
    assert gate(repo), "a state with no `what` unsealed an edited change"
    # Validated again as a legacy ticket, the receipt still covers the change
    # the spec names: the gate opens, and the next edit closes it again.
    out, _ = validate(repo, (repo / "docs" / "daw" / "specs" / "spec-FEAT-001.md").read_text())
    assert out.returncode == 0, out.stdout[-800:]
    assert gate(repo) is None, "a legacy ticket's spec does not open its own gate"
    (repo / CHANGE / "tasks.md").write_text("- [ ] 1.1 Something else entirely\n")
    assert gate(repo), "for a legacy ticket, the change the spec names was no longer sealed"


def test_a_change_removed_after_the_seal_refuses(repo):
    out, _ = validate(repo, linked())
    assert out.returncode == 0
    shutil.rmtree(repo / CHANGE)
    why = gate(repo)
    assert why and "cannot seal" in why


def test_the_change_may_be_written_while_planning(repo):
    """Choice B: `openspec/` is a document folder, like `docs/`."""
    root = os.path.realpath(str(repo))
    for phase in ("DEFINE", "PLAN", "IDLE"):
        assert vt.source_write_denied(os.path.join(root, CHANGE, "proposal.md"), root, phase) is None
    assert vt.source_write_denied(os.path.join(root, "openspecx", "a.py"), root, "PLAN")
    assert "openspec/" in vt.ALLOWED_DIR_PREFIXES


# ── #207: a change that was archived keeps its name and its seals ─────────────

import daw_change  # noqa: E402

ARCHIVED = "openspec/changes/archive/2026-03-02-add-export"


def archive(repo, to=ARCHIVED, copy=False):
    (repo / to).parent.mkdir(parents=True, exist_ok=True)
    (shutil.copytree if copy else os.rename)(repo / CHANGE, repo / to)


def test_change_folder_is_the_open_path_or_the_archived_one(repo):
    assert daw_change.change_folder(str(repo), CHANGE) == CHANGE
    archive(repo)
    assert daw_change.change_folder(str(repo), CHANGE) == ARCHIVED


@pytest.mark.parametrize("how", ["both", "two archived", "none"])
def test_change_folder_never_picks(repo, how):
    if how == "none":
        shutil.rmtree(repo / CHANGE)
    else:
        archive(repo, copy=True)
        if how == "two archived":
            archive(repo, to=ARCHIVED.replace("2026-03-02", "2026-04-01"))
    with pytest.raises(daw_change.ChangeError):
        daw_change.change_folder(str(repo), CHANGE)
    with pytest.raises(daw_receipt.SealError):
        daw_receipt.change_files(str(repo), CHANGE)


@pytest.mark.parametrize("name", ["openspec/changes/archive", "openspec/changes/../x",
                                  "changes/add-export", ARCHIVED, "openspec/changes/Add"])
def test_change_folder_takes_only_a_changes_open_path(repo, name):
    archive(repo)
    with pytest.raises(daw_change.ChangeError):
        daw_change.change_folder(str(repo), name)


def test_a_folder_in_the_archive_that_only_ends_alike_is_another_change(repo):
    archive(repo, to="openspec/changes/archive/2026-03-02-re-add-export", copy=True)
    archive(repo, to="openspec/changes/archive/add-export", copy=True)
    assert daw_change.change_folder(str(repo), CHANGE) == CHANGE


def test_the_digests_are_the_same_before_and_after_the_archive(repo):
    out, path = validate(repo, linked())
    assert out.returncode == 0 and gate(repo) is None
    text = path.read_text(encoding="utf-8")
    before = (daw_receipt.sealed_text(str(path), text), daw_receipt.change_sealed(str(repo), CHANGE),
              daw_receipt.change_files(str(repo), CHANGE))
    archive(repo)
    assert (daw_receipt.sealed_text(str(path), text), daw_receipt.change_sealed(str(repo), CHANGE),
            daw_receipt.change_files(str(repo), CHANGE)) == before
    assert before[2][0][0] == CHANGE + "/proposal.md"
    assert gate(repo) is None, "archiving the change dropped the spec's approval"
    out, _ = validate(repo, text)
    assert out.returncode == 0 and "✅ F-SPEC-OS-01" in out.stdout, out.stdout[-800:]


def test_an_edit_to_the_archived_change_still_drops_the_approval(repo):
    out, _ = validate(repo, linked())
    assert out.returncode == 0
    archive(repo)
    with open(repo / ARCHIVED / "proposal.md", "a", encoding="utf-8") as fh:
        fh.write("- And PDFs, while we are at it.\n")
    assert gate(repo), "an archived change can be edited under its approval"


def test_a_symlink_in_the_archive_is_refused(repo, tmp_path):
    archive(repo, to="openspec/elsewhere")
    (repo / "openspec" / "changes" / "archive").mkdir()
    os.symlink(repo / "openspec" / "elsewhere", repo / ARCHIVED)
    with pytest.raises(daw_receipt.SealError):
        daw_receipt.change_files(str(repo), CHANGE)


def test_a_code_fence_hides_headings_only_when_it_is_closed():
    lines = ["```", "# a", "````", "# b", "~~~ sh", "# c", "~~~", "# d", "```sh", "# e"]
    assert daw_change.fenced(lines) == [True] * 3 + [False] + [True] * 3 + [False] * 3
    assert daw_change.fenced(["````", "# a", "```", "# b", "```"]) == [False, False] + [True] * 3
    # A file of fences nobody closes is read in one pass, not once for each.
    many = ["```x"] * 200000
    start = time.monotonic()
    assert not any(daw_change.fenced(many))
    assert time.monotonic() - start < 10


def test_find_change_names_an_archived_change_by_its_open_path(repo):
    mine = "openspec/changes/feat-001-export"
    archive(repo, to=mine)
    assert daw_change.find_change(str(repo), "FEAT-001") == mine
    kept = "openspec/changes/archive/2026-03-02-feat-001-export"
    os.makedirs(repo / kept.rsplit("/", 1)[0])
    os.rename(repo / mine, repo / kept)
    assert daw_change.find_change(str(repo), "FEAT-001") == mine
    assert daw_change.find_change(str(repo), "FEAT-00") is None
    for path in (kept, kept + "/proposal.md", mine, mine + "/proposal.md"):
        assert daw_change.change_of(str(repo / path)) == (str(repo), mine), path
    assert daw_change.change_of(str(repo / "openspec/changes/archive")) is None
    # Two different ones, open or archived, are still never picked from.
    (repo / "openspec/changes/feat-001-import").mkdir()
    with pytest.raises(daw_change.ChangeError):
        daw_change.find_change(str(repo), "FEAT-001")


# ── #210: each scenario names its test, and PLAN edits nothing else ───────────
#
# On a ticket walked to PLAN by the real scripts, with `specs: "daw"` in its state.

V = _load("seal_specs_verify", "tests/test_specs_verify.py")
P = V.P
DELTA = P.CHANGE + "/" + P._OS.CAPABILITY
AC1 = "`AC-01 Owner exports the filtered list`"
LINE = "- **TEST** %s::test_form_visible" % P.TESTS


@pytest.fixture(scope="module")
def built_plan(tmp_path_factory):
    base = tmp_path_factory.mktemp("seal-plan")
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as mp:
        V.D._set_env(base / "home", mp)
        P.to_plan(P.make_repo(base))
    return base


@pytest.fixture()
def plan(built_plan, tmp_path, monkeypatch):
    return V.copy_of(built_plan, tmp_path, monkeypatch)


def spec_of(plan, text=None):
    P.write(plan, P.SPEC, text or P.SPEC_TEXT)
    return P.run(plan, VALIDATE, P.SPEC, "--tier", "FEATURE")


def os03(out):
    return [ln for ln in out.stdout.splitlines() if "❌ F-SPEC-OS-03" in ln]


def edit(plan, old, new, rel=DELTA):
    text = (plan / rel).read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    P.write(plan, rel, text.replace(old, new))


def spec_receipts(plan):
    return [n for n in P.receipt_names(plan) if n.startswith("spec-validated-")]


def test_a_scenario_with_its_test_passes_and_the_receipt_counts_them(plan):
    P.name_tests(plan)
    out = spec_of(plan)
    assert out.returncode == 0 and "✅ F-SPEC-OS-03" in out.stdout, out.stdout[-2500:]
    name, = spec_receipts(plan)
    lines = (P.folder(plan) / "receipts" / name).read_text(encoding="utf-8").splitlines()
    assert "tests: 4" in lines, lines
    assert [r["tests"] for r in P.journal(plan) if r.get("name") == name] == ["4"]
    # The lines are PLAN's to write: the approval of DEFINE stands.
    root = os.path.realpath(str(plan))
    assert vt._prd_receipt_missing(root, V.state(plan)) is None


def test_a_required_test_may_be_named_with_its_file(plan):
    P.name_tests(plan)
    bare = P.SPEC_TEXT.replace("- `%s` (new) — sus pruebas\n" % P.TESTS, "")
    out = spec_of(plan, bare)
    assert len(os03(out)) == 1 and "`%s::test_columnas`" % P.TESTS in os03(out)[0], os03(out)
    for name in P.SCENARIO_TESTS.values():
        bare = bare.replace("- [ ] %s " % name, "- [ ] `%s::%s` " % (P.TESTS, name))
    out = spec_of(plan, bare)
    assert out.returncode == 0, out.stdout[-2500:]


@pytest.mark.parametrize("line, said", [
    ("", "no TEST line"),
    (LINE + "\n" + LINE, "2 TEST lines"),
    ("- **TEST** ../out.py::test_form_visible", "is not `- **TEST** <file>::<name>`"),
    ("- **TEST** /etc/hosts::localhost", "is not `- **TEST** <file>::<name>`"),
    ("- **TEST** test_form_visible", "is not `- **TEST** <file>::<name>`"),
    ("- **TEST** %s::test_nobody_requires" % P.TESTS, "no Required test"),
    ("- **TEST** tests/other.py::test_form_visible", "no Required test"),
    ("```\n%s\n```" % LINE, "no TEST line"),
], ids=["none", "two", "dotdot", "absolute", "no-file", "not-required", "other-file", "fenced"])
def test_a_scenario_without_its_one_required_test_is_refused_naming_it(plan, line, said):
    P.name_tests(plan)
    edit(plan, "\n" + LINE, "\n" + line if line else "")
    out = spec_of(plan)
    rows = os03(out)
    assert out.returncode == 2 and rows and AC1 in rows[0] and said in rows[0], out.stdout[-2500:]
    assert "AC-02" not in rows[0], rows[0]
    assert not spec_receipts(plan), "a refused spec left a receipt"


@pytest.mark.parametrize("how", [
    lambda r: edit(r, "one row per invoice", "one row per customer"),
    lambda r: edit(r, "\n" + LINE, "\n" + LINE + "\n"),
    lambda r: edit(r, "- Exporting to PDF", "- Exporting to XML", P.CHANGE + "/proposal.md"),
    lambda r: P.write(r, P.CHANGE + "/design.md", "One more.\n"),
], ids=["scenario", "blank-line", "proposal", "new-file"])
def test_any_other_edit_of_the_approved_change_is_refused_validated_again_or_not(plan, how):
    P.name_tests(plan)
    how(plan)
    out = spec_of(plan)
    assert out.returncode == 2 and "not what DEFINE approved" in os03(out)[0], out.stdout[-2500:]
    # Validated again from PLAN, it has a receipt, and nobody approved it.
    ok = P.run(plan, V.SCRIPTS + "/validate_prd.py", P.CHANGE, "--tier", "FEATURE")
    assert ok.returncode == 0, ok.stdout[-1500:]
    out = spec_of(plan)
    assert out.returncode == 2 and "not what DEFINE approved" in os03(out)[0], out.stdout[-2500:]


def test_an_edit_approved_in_define_is_what_plan_starts_from(plan):
    P.write(plan, ".daw-work/goback-proposal.txt", "correction: PLAN -> DEFINE: the rows\n")
    P.ok(P.transition(plan, "--to", "DEFINE", "--action", "correction: the rows", "--write"))
    edit(plan, "one row per invoice", "one row per customer")
    P.ok(P.run(plan, V.SCRIPTS + "/validate_prd.py", P.CHANGE, "--tier", "FEATURE"))
    P.commit_docs(plan, "docs: the rows")
    P.ok(P.transition(plan, "--claim", "define", "--write"))
    P.ok(P.transition(plan, "--to", "PLAN", "--action", "approved again", "--write"))
    P.name_tests(plan)
    out = spec_of(plan)
    assert out.returncode == 0, out.stdout[-2500:]


@pytest.mark.parametrize("again", [False, True])
def test_a_change_no_receipt_of_define_names_is_refused(plan, again):
    path = P.folder(plan) / "journal.jsonl"
    path.write_text("".join(ln + "\n" for ln in path.read_text(encoding="utf-8").splitlines()
                            if "prd-validated-" not in ln), encoding="utf-8")
    P.name_tests(plan)
    if again:           # one written after the edge out of DEFINE is not its approval
        P.ok(P.run(plan, V.SCRIPTS + "/validate_prd.py", P.CHANGE, "--tier", "FEATURE"))
    out = spec_of(plan)
    assert out.returncode == 2 and "no receipt of DEFINE" in os03(out)[0], out.stdout[-2500:]


@pytest.mark.parametrize("old", [True, False])
def test_a_spec_approved_before_is_not_asked_for_its_tests(plan, old):
    receipt = ("spec-FEAT-001.md\ntier: FEATURE\nfacts: none\n" + ("" if old else "tests: 4\n")
               + "depends: 1\n")         # only what #210 added is missing, not #118's line
    P.write(plan, "daw/tickets/FEAT-001/receipts/spec-validated-0123456789ab", receipt)
    out = spec_of(plan)
    assert (out.returncode == 0) is old and bool(os03(out)) is not old, out.stdout[-2500:]
    if old:
        written, = [n for n in spec_receipts(plan) if not n.endswith("0123456789ab")]
        text = (P.folder(plan) / "receipts" / written).read_text(encoding="utf-8")
        assert "tests:" not in text, text


def test_a_state_that_breaks_its_schema_is_refused_not_skipped(plan):
    path = P.folder(plan) / "state.json"
    path.write_text(json.dumps(dict(V.state(plan), specs="openspec")), encoding="utf-8")
    out = spec_of(plan)
    assert out.returncode == 2 and os03(out), out.stdout[-2500:]


REMOVES = """## REMOVED Requirements

### Requirement: FR-01 Fax
Nobody has one.

#### Scenario: AC-01 Fax
- **WHEN** the owner faxes
%s
"""


def _found(tmp_path, delta, tests=()):
    P._OS.write_change(tmp_path, spec=delta)
    validator = _load("seal_validate_spec", "daw/scripts/validate_spec.py")
    parsed = daw_change.parse_change(str(tmp_path), P.CHANGE)
    return validator._tests_named(parsed, [{"files": ["t.py"], "tests": list(tests)}])


def test_a_removed_requirement_owes_no_test_and_hides_none(tmp_path):
    assert _found(tmp_path, REMOVES % "- **THEN** a page goes out") == ([], 0)
    bad, _ = _found(tmp_path, REMOVES % "- **TEST** t.py::anything at all")
    assert len(bad) == 1 and "AC-01 Fax" in bad[0], bad


def test_a_modified_requirement_owes_the_test_of_each_scenario(tmp_path):
    delta = REMOVES.replace("REMOVED", "MODIFIED")
    bad, count = _found(tmp_path, delta % "- **THEN** a page goes out")
    assert len(bad) == 1 and "no TEST line" in bad[0] and count == 0
    assert _found(tmp_path, delta % "- **TEST** t.py::test_x", ["test_x"]) == ([], 1)


def test_the_line_is_no_part_of_the_scenarios_sentence(tmp_path):
    P._OS.write_change(tmp_path)
    was = daw_change.parse_change(str(tmp_path), P.CHANGE)["requirements"][0]["scenarios"][0]
    P.name_tests(tmp_path)
    now = daw_change.parse_change(str(tmp_path), P.CHANGE)["requirements"][0]["scenarios"][0]
    assert was["tests"] == [] and now["tests"] == [
        {"text": LINE, "file": P.TESTS, "name": "test_form_visible"}]
    for key in ("parts", "sentence", "then"):
        assert was[key] == now[key], key
    # One that is not well formed stays where it was written, and is marked.
    P.write(tmp_path, DELTA, (REMOVES % "- **TEST** nowhere").replace("REMOVED", "ADDED"))
    odd = daw_change.parse_change(str(tmp_path), P.CHANGE)["requirements"][0]["scenarios"][0]
    assert "nowhere" in odd["sentence"] and odd["tests"][0]["file"] is None


def test_the_define_seal_leaves_out_the_test_lines_and_nothing_else(tmp_path):
    root = str(tmp_path)
    P._OS.write_change(tmp_path)
    was = daw_receipt.change_sealed(root, P.CHANGE)
    assert daw_receipt.change_defined(root, P.CHANGE) == was, "a receipt on disk no longer holds"
    P.name_tests(tmp_path)
    assert daw_receipt.change_defined(root, P.CHANGE) == was
    assert daw_receipt.change_sealed(root, P.CHANGE) != was, "PLAN's lines are sealed by nothing"
    named = (tmp_path / DELTA).read_text(encoding="utf-8")
    for text in (named + "## Notes\n%s\n" % LINE, named + "\n```\n%s\n```\n" % LINE,
                 named + "- **TEST** ../x.py::y\n", named + "- **TEST** %s\n" % ("x" * 700),
                 named.replace("### Requirement: FR-02 Keep the columns of the screen\n",
                               "### Requirement: FR-02 Keep the columns of the screen\n%s\n" % LINE)):
        assert text != named
        P.write(tmp_path, DELTA, text)
        assert daw_receipt.change_defined(root, P.CHANGE) != was, text[-300:]
    P.write(tmp_path, DELTA, named)
    for rel in ("proposal.md", "specs/notes.md", "specs/.hidden/spec.md"):
        P.write(tmp_path, P.CHANGE + "/" + rel, "### Requirement: R\n#### Scenario: S\n")
        bare = daw_receipt.change_defined(root, P.CHANGE)
        P.write(tmp_path, P.CHANGE + "/" + rel,
                "### Requirement: R\n#### Scenario: S\n%s\n" % LINE)
        assert daw_receipt.change_defined(root, P.CHANGE) != bare, rel


# ── #211: a FIX that alters what is described: its RCA and its change ─────────
#
# On a FIX walked to PLAN by the real scripts, its RCA approved with its change.

F = _load("seal_specs_fix", "tests/test_specs_fix.py")


def test_the_receipt_of_an_rca_seals_its_text_and_its_change(tmp_path):
    F.write_change(tmp_path)
    alone = daw_receipt.fix_defined(str(tmp_path), "# RCA\n", None)
    both = daw_receipt.fix_defined(str(tmp_path), "# RCA\n", F.CHANGE)
    assert alone == "# RCA\n"
    assert both == "# RCA\n" + daw_receipt.change_defined(str(tmp_path), F.CHANGE)
    # The TEST lines PLAN writes are no part of it, as for a FEATURE.
    F.name_tests(tmp_path)
    assert daw_receipt.fix_defined(str(tmp_path), "# RCA\n", F.CHANGE) == both


@pytest.fixture(scope="module")
def built_fix_plan(tmp_path_factory):
    def walk(repo):
        F.to_define(repo, "FIX")
        F.write_change(repo)
        F.P.write(repo, F.RCA, F.RCA_TEXT)
        F.approve_define(repo)
        F.name_tests(repo)
    return F.built(tmp_path_factory, "seal-fix", walk)


@pytest.fixture()
def fix_plan(built_fix_plan, tmp_path, monkeypatch):
    return F.V.copy_of(built_fix_plan, tmp_path, monkeypatch)


NAMED = "\n**OpenSpec change:** %s\n" % F.CHANGE


def plan_of(repo, text=None):
    F.P.write(repo, F.PLAN, F.fix_plan(NAMED) if text is None else text)
    return F.validate(repo, "validate_spec.py", F.PLAN)


def test_a_fix_plan_names_the_change_and_each_scenarios_test(fix_plan):
    out = plan_of(fix_plan)
    assert out.returncode == 0 and "✅ F-SPEC-OS-03" in out.stdout, out.stdout[-2500:]
    name, = [n for n in F.P.receipt_names(fix_plan) if n.startswith("spec-validated-")]
    held = (F.P.folder(fix_plan) / "receipts" / name).read_text(encoding="utf-8")
    assert "tests: 2\n" in held and "openspec: %s\n" % F.CHANGE in held, held


@pytest.mark.parametrize("how, rule", [
    (lambda text: text.replace(NAMED, "\n"), "F-SPEC-OS-01"),
    (lambda text: text.replace(F.CHANGE, "openspec/changes/fix-002-another"), "F-SPEC-OS-01"),
    (lambda text: text + "\n### Requirement: Export the list\n", "F-SPEC-OS-02"),
    (lambda text: text.replace("%s::test_empty" % F.TEST, "test_empty"), "F-SPEC-OS-03"),
], ids=["no-change", "another", "copied", "bare-test"])
def test_a_fix_plan_of_a_fix_with_a_change_is_held_to_the_bridge(fix_plan, how, rule):
    F.P.write(fix_plan, "openspec/changes/fix-002-another/proposal.md", "## Why\nAnother.\n")
    out = plan_of(fix_plan, how(F.fix_plan(NAMED)))
    assert out.returncode == 2 and failed(out, rule), out.stdout[-2500:]


@pytest.mark.parametrize("form", ["`%s`", "%s", "(%s)", "%s:", "**%s**"])
def test_a_fix_plan_names_a_test_with_or_without_backticks(fix_plan, form):
    named = "%s::test_empty" % F.TEST
    out = plan_of(fix_plan, F.fix_plan(NAMED).replace("`%s`" % named, form % named))
    assert out.returncode == 0, out.stdout[-2500:]


@pytest.mark.parametrize("rel", [F.RCA, F.DELTA])
def test_plan_edits_neither_the_rca_nor_the_change_define_approved(fix_plan, rel):
    with open(fix_plan / rel, "a", encoding="utf-8") as fh:
        fh.write("\nOne more line.\n")
    out = plan_of(fix_plan)
    assert out.returncode == 2 and os03(out), out.stdout[-2500:]
    # Nor by validating it again from here.
    F.ok(F.validate(fix_plan, "validate_prd.py", F.RCA))
    assert os03(plan_of(fix_plan)), "a receipt nobody approved was taken"


def test_a_fix_whose_rca_is_gone_has_no_verdict_on_what_was_approved(fix_plan):
    os.unlink(fix_plan / F.RCA)
    out = plan_of(fix_plan)
    assert out.returncode == 2 and "cannot be read" in "".join(os03(out)), out.stdout[-2500:]


def test_a_fix_classified_before_is_held_to_none_of_it(fix_plan):
    path = F.P.folder(fix_plan) / "state.json"
    path.write_text(json.dumps(dict(F.V.state(fix_plan), specs=None)), encoding="utf-8")
    out = plan_of(fix_plan, F.fix_plan())
    assert out.returncode == 0 and "F-SPEC-OS" not in out.stdout, out.stdout[-2500:]
    out = plan_of(fix_plan)
    assert out.returncode == 0 and "F-SPEC-OS-03" not in out.stdout, out.stdout[-2500:]


def test_a_fix_plan_approved_before_the_fix_had_a_change_owes_its_tests(fix_plan):
    receipt = "daw/tickets/%s/receipts/spec-validated-0123456789ab" % F.TICKET
    F.P.write(fix_plan, receipt, "fix-%s.md\ntier: FIX\nfacts: none\n" % F.TICKET)
    out = plan_of(fix_plan)
    assert out.returncode == 0 and "✅ F-SPEC-OS-03" in out.stdout, out.stdout[-2500:]


def test_a_fix_that_leaves_what_is_described_owes_no_change(fix_plan):
    shutil.rmtree(fix_plan / F.CHANGE)
    out = plan_of(fix_plan, F.fix_plan())
    assert out.returncode == 0 and "F-SPEC-OS" not in out.stdout, out.stdout[-2500:]


def test_a_fix_with_no_change_that_names_another_owes_it_no_test(fix_plan):
    shutil.rmtree(fix_plan / F.CHANGE)
    other = "openspec/changes/add-export"
    F.P.write(fix_plan, other + "/proposal.md", "## Why\nAnother.\n")
    F.P.write(fix_plan, other + "/specs/invoices/spec.md", REQUIREMENT)
    out = plan_of(fix_plan, F.fix_plan(NAMED.replace(F.CHANGE, other)))
    assert out.returncode == 0 and "✅ F-SPEC-OS-01" in out.stdout, out.stdout[-2500:]
    assert "F-SPEC-OS-03" not in out.stdout, out.stdout[-2500:]


def test_two_changes_for_one_fix_are_no_verdict(fix_plan):
    F.P.write(fix_plan, "openspec/changes/fix-001-another/proposal.md", "## Why\nAnother.\n")
    out = plan_of(fix_plan)
    assert out.returncode == 2 and failed(out, "F-SPEC-OS-01"), out.stdout[-2500:]
