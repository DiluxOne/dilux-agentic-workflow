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
