"""#208: two tickets on one description. A branch that takes the default branch
applies its change again over what is there, with `daw specs apply`.

Most cases run on a small repository with a bare origin, where a ticket is its
folder, its branch and its change, and the step into CLOSEOUT is `run_step`; the
merges, rebases and conflicts are git's own. The command runs as a person runs
it, `daw.py specs apply` in another process. What an edge does runs through
`transition.py`, on the ticket `tests/test_specs_verify.py` walks. No model, no
forge.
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
DAW = os.path.join(SCRIPTS, "daw.py")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "tests"))


def _load(name):
    spec = importlib.util.spec_from_file_location("merge_fixture_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


V = _load("test_specs_verify")
git, ok, write = V.git, V.ok, V.P.write


def specs():
    """`daw_specs`, asserted to have #208's part: at a tree without it each
    test fails on that."""
    mod = importlib.import_module("daw_specs")
    for name in ("base_descriptions", "approval_line"):
        assert hasattr(mod, name), "daw_specs.%s is missing" % name
    return mod


ONE, TWO, THREE = "FEAT-001", "FEAT-002", "FEAT-003"
SHORT = {ONE: "csv-export", TWO: "pdf-export", THREE: "csv-columns"}
CAPABILITY = "invoices"
SPEC = "openspec/specs/invoices/spec.md"
START = """# invoices Specification

## Purpose
What the product does with an invoice.

## Requirements

### Requirement: Show the list
THE system SHALL show the invoices of the owner.

#### Scenario: The owner opens the list
- **WHEN** the owner opens the list
- **THEN** THE system SHALL show their invoices

### Requirement: Fax an invoice
THE system SHALL fax one invoice.

#### Scenario: Fax
- **WHEN** the owner faxes an invoice
- **THEN** THE system SHALL say it was sent

### Requirement: Print an invoice
THE system SHALL print one invoice.

#### Scenario: Print
- **WHEN** the owner prints an invoice
- **THEN** THE system SHALL send one page
"""


def delta(kind, *requirements):
    """A section of a delta: (heading, statement) pairs."""
    return "## %s Requirements\n" % kind + "".join(
        "\n### Requirement: %s\n%s\n\n#### Scenario: AC-01 It does\n- **WHEN** asked\n"
        "- **THEN** THE system SHALL do it\n" % r for r in requirements)


def branch(ticket):
    return "feat/%s-%s" % (ticket, SHORT[ticket])


def change(ticket):
    return "openspec/changes/%s-%s" % (ticket.lower(), SHORT[ticket])


def folder(ticket):
    return "daw/tickets/%s/" % ticket


def receipt(ticket):
    return folder(ticket) + "receipts/specs-applied.json"


def state_of(ticket, phase, **more):
    return dict({"phase": phase, "tier": "FEATURE", "ticket": ticket, "what": "openspec",
                 "specs": "daw", "gates": {}, "history": []}, **more)


def set_state(repo, ticket, phase, **more):
    write(repo, folder(ticket) + "state.json", json.dumps(state_of(ticket, phase, **more)) + "\n")


def commit(repo, message):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def journal(repo, ticket):
    text = (repo / (folder(ticket) + "journal.jsonl")).read_text(encoding="utf-8")
    return [json.loads(ln) for ln in text.splitlines()]


def described(repo, rel=SPEC):
    return (repo / rel).read_text(encoding="utf-8")


def names(repo, rel=SPEC):
    return re.findall(r"^### Requirement: (.*)$", described(repo, rel), re.M)


def start(repo, ticket, deltas, frm="origin/main"):
    """The ticket on its branch from `frm`, its change approved and committed."""
    git(repo, "checkout", "-q", "--no-track", "-b", branch(ticket), frm)
    write(repo, change(ticket) + "/proposal.md", "## Why\nThe owner asked.\n")
    for capability, text in deltas.items():
        write(repo, "%s/specs/%s/spec.md" % (change(ticket), capability), text)
    set_state(repo, ticket, "DEFINE")
    write(repo, folder(ticket) + "journal.jsonl", '{"record": "gates"}\n')
    commit(repo, "docs: the change of " + ticket)
    approve(repo, ticket)


def approve(repo, ticket):
    """What the edge DEFINE -> PLAN leaves, and the ticket on to VERIFY."""
    line = specs().approval_line(str(repo), ticket, state_of(ticket, "PLAN"))
    with open(repo / (folder(ticket) + "journal.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, sort_keys=True) + "\n")
    set_state(repo, ticket, "VERIFY")
    commit(repo, "chore: %s is approved" % ticket)


def close(repo, ticket):
    """The edge into CLOSEOUT, and the commit of what it staged."""
    specs().run_step(str(repo), ticket, state_of(ticket, "CLOSEOUT"))
    set_state(repo, ticket, "CLOSEOUT")
    commit(repo, "feat: " + ticket)


def lands(repo, ticket, squash=False):
    """The ticket's pull request merged into the default branch, and fetched."""
    here = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    git(repo, "checkout", "-q", "main")
    if squash:
        git(repo, "merge", "-q", "--squash", branch(ticket))
        git(repo, "commit", "-q", "-m", "feat: %s, squashed" % ticket)
    else:
        git(repo, "merge", "-q", "--no-ff", "-m", "merge " + ticket, branch(ticket))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "checkout", "-q", here)


def daw_specs_apply(repo, **env):
    return subprocess.run([sys.executable, DAW, "specs", "apply"], capture_output=True, text=True,
                          cwd=str(repo), env=dict(os.environ, **env))


def conflicted(repo):
    return git(repo, "diff", "--name-only", "--diff-filter=U").splitlines()


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    """A default branch with one description, and nothing else."""
    base = tmp_path_factory.mktemp("specs-merge")
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as mp:
        V.D._set_env(base / "home", mp)
        repo = base / "first"
        git(base, "init", "-q", "--bare", "-b", "main", str(base / "origin.git"))
        git(base, "init", "-q", "-b", "main", str(repo))
        write(repo, ".gitignore", ".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
        write(repo, SPEC, START)
        commit(repo, "init")
        git(repo, "remote", "add", "origin", str(base / "origin.git"))
        git(repo, "push", "-q", "origin", "main")
    return base


@pytest.fixture()
def repo(small, tmp_path, monkeypatch):
    return V.copy_of(small, tmp_path, monkeypatch)


# ── C3: both requirements are there by name, and a later ticket changes one ──

def test_c3_two_tickets_that_each_add_an_fr_01_both_land_by_name(repo):
    start(repo, ONE, {CAPABILITY: delta("ADDED", ("FR-01 Export as CSV", "A CSV."))})
    close(repo, ONE)
    start(repo, TWO, {CAPABILITY: delta("ADDED", ("FR-01 Export as PDF", "A PDF."))})
    close(repo, TWO)
    lands(repo, ONE)
    # The second takes the default branch: git cannot join two texts added side by side.
    assert subprocess.run(["git", "-C", str(repo), "merge", "-q", "origin/main"],
                          capture_output=True).returncode == 1
    assert conflicted(repo) == [SPEC]
    r = daw_specs_apply(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert SPEC in r.stdout and receipt(TWO) in r.stdout, r.stdout
    assert conflicted(repo) == [], "the conflict is not marked as solved"
    git(repo, "commit", "-q", "--no-edit")
    assert git(repo, "status", "--porcelain") == ""
    lands(repo, TWO)
    git(repo, "checkout", "-q", "main")
    both = ["Show the list", "Fax an invoice", "Print an invoice", "Export as CSV", "Export as PDF"]
    assert names(repo) == both
    assert not re.search(r"\b(FR|NFR|AC)-\d", described(repo)), described(repo)
    # A later ticket changes one of them by its name, under a number of its own.
    start(repo, THREE, {CAPABILITY: delta("MODIFIED", ("FR-04 Export as CSV", "A CSV with totals."))})
    close(repo, THREE)
    lands(repo, THREE)
    git(repo, "checkout", "-q", "main")
    assert names(repo) == both
    assert "A CSV with totals." in described(repo) and "A CSV.\n" not in described(repo)
    assert "A PDF." in described(repo)


# ── C4: different requirements are both kept; the same one stops ─────────────

def merge_main(repo):
    """`git merge` of the fetched default branch: whether git left a conflict."""
    return subprocess.run(["git", "-C", str(repo), "merge", "-q", "--no-edit", "origin/main"],
                          capture_output=True).returncode == 1


def everything(repo):
    """Every byte the command could touch: the tree, the index with its
    conflict stages, git's own view and the open merge."""
    held = {}
    for top in ("openspec", "daw"):
        for base, _, found in os.walk(repo / top):
            for name in found:
                path = os.path.join(base, name)
                with open(path, "rb") as fh:
                    held[os.path.relpath(path, repo)] = fh.read()
    merge = repo / ".git" / "MERGE_HEAD"
    return (held, git(repo, "ls-files", "-s"), git(repo, "status", "--porcelain"),
            merge.read_bytes() if merge.exists() else None)


FIRST_LIST = delta("MODIFIED", ("FR-01 Show the list", "The first ticket's list."))
SECOND_PRINT = delta("MODIFIED", ("FR-01 Print an invoice", "The second ticket's print."))
# Side by side in the file, which git's text merge cannot join.
FIRST_LAST = delta("MODIFIED", ("FR-01 Print an invoice", "The first ticket's print."))
SECOND_NEXT = delta("ADDED", ("FR-01 Mail an invoice", "The second ticket's mail."))


def both_closed(repo, first, second):
    """Two tickets from one commit, both at CLOSEOUT, the first one merged."""
    start(repo, ONE, {CAPABILITY: first})
    close(repo, ONE)
    start(repo, TWO, {CAPABILITY: second})
    close(repo, TWO)
    lands(repo, ONE)


@pytest.mark.parametrize("how, first, second, kept", [
    ("clean", FIRST_LIST, SECOND_PRINT, ["The first ticket's list.", "The second ticket's print."]),
    ("conflicted", FIRST_LAST, SECOND_NEXT, ["The first ticket's print.",
                                             "The second ticket's mail."]),
    ("rebase", FIRST_LAST, SECOND_NEXT, ["The first ticket's print.",
                                         "The second ticket's mail."])],
    ids=["clean", "conflicted", "rebase"])
def test_c4_two_tickets_on_different_requirements_both_stay(repo, how, first, second, kept):
    both_closed(repo, first, second)
    if how == "rebase":
        r = subprocess.run(["git", "-C", str(repo), "rebase", "-q", "origin/main"],
                           capture_output=True, text=True)
        assert r.returncode == 1 and conflicted(repo) == [SPEC], r.stderr
        r = daw_specs_apply(repo)
        assert r.returncode == 2 and "when the rebase ends" in r.stderr, r.stderr
        git(repo, "checkout", "--theirs", "--", SPEC)          # either side, and go on
        git(repo, "add", "--", SPEC)
        git(repo, "-c", "core.editor=true", "rebase", "--continue")
        assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == branch(TWO)
    else:
        assert merge_main(repo) is (how == "conflicted")
    r = daw_specs_apply(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert all(text in described(repo) for text in kept), described(repo)
    assert names(repo)[:3] == ["Show the list", "Fax an invoice", "Print an invoice"]
    assert "<<<<<<<" not in described(repo) and conflicted(repo) == []
    body = json.loads((repo / receipt(TWO)).read_text(encoding="utf-8"))
    assert body["base"] == git(repo, "rev-parse", "origin/main")
    assert specs().receipt_problem(str(repo), TWO) is None
    before, after = specs().compute(str(repo), TWO, body["base"])
    assert kept[0] in before[CAPABILITY] and kept[1] not in before[CAPABILITY]
    assert after[CAPABILITY] == described(repo)


@pytest.mark.parametrize("first, second, theirs, ours", [
    (delta("MODIFIED", ("FR-01 Print an invoice", "Printed in colour.")),
     delta("MODIFIED", ("FR-09 Print an invoice", "Printed on both sides.")),
     "Printed in colour.", "Printed on both sides."),
    (delta("ADDED", ("FR-01 Export", "Exported as CSV.")),
     delta("ADDED", ("FR-01 Export", "Exported as PDF.")), "Exported as CSV.", "Exported as PDF."),
    (delta("REMOVED", ("Print an invoice", "Nobody prints.")), SECOND_PRINT,
     "not there any more", "The second ticket's print."),
    (delta("MODIFIED", ("Print an invoice", "Printed in colour.")),
     delta("REMOVED", ("FR-01 Print an invoice", "Nobody prints.")),
     "Printed in colour.", "removes it"),
    (delta("MODIFIED", ("Print an invoice", "Printed in colour.")),
     "## RENAMED Requirements\n- FROM: Print an invoice\n- TO: Print a document\n",
     "Printed in colour.", "`Print a document`"),
    (delta("ADDED", ("Print a document", "Any document.")),
     "## RENAMED Requirements\n- FROM: Print an invoice\n- TO: Print a document\n",
     "Any document.", "`Print an invoice`"),
], ids=["modified", "added", "gone", "removed", "renamed", "renamed-onto"])
def test_c4_the_same_requirement_stops_and_shows_both_versions(repo, first, second, theirs, ours):
    both_closed(repo, first, second)
    merge_main(repo)
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2, r.stdout + r.stderr
    assert theirs in r.stderr and ours in r.stderr and "`invoices`" in r.stderr, r.stderr
    assert "DEFINE" in r.stderr and "git merge --abort" in r.stderr, r.stderr
    assert everything(repo) == was, "a refused command wrote something"


def test_c4_a_requirement_git_merges_by_itself_still_stops(repo):
    """Git joins two edits of one requirement when their lines are apart."""
    text = "THE system SHALL print one invoice.\n\n%s\n\n#### Scenario: Print\n- **WHEN** %s\n"
    long = "\n".join("Line %d." % n for n in range(9))
    write(repo, SPEC, START.replace("THE system SHALL print one invoice.\n\n#### Scenario: Print\n"
                                    "- **WHEN** the owner prints an invoice\n",
                                    text % (long, "the owner prints")))
    commit(repo, "docs: a longer one")
    git(repo, "push", "-q", "origin", "main")
    head = "## MODIFIED Requirements\n\n### Requirement: Print an invoice\n"
    then = "- **THEN** THE system SHALL send one page\n"
    both_closed(repo, head + (text % (long, "the owner prints")).replace("one", "each") + then,
                head + text % (long, "anybody prints") + then)
    assert merge_main(repo) is False, "git found a conflict, so this tests nothing"
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2, r.stdout
    assert "SHALL print each invoice" in r.stderr and "anybody prints" in r.stderr, r.stderr
    assert everything(repo) == was


# ── base_descriptions: what the ticket's change rests on ─────────────────────

LIST, FAX, PRINT = "Show the list", "Fax an invoice", "Print an invoice"


def modifies(name, text):
    return {CAPABILITY: delta("MODIFIED", ("FR-01 " + name, text))}


def witnessed_at(monkeypatch, moment):
    monkeypatch.setattr(importlib.import_module("daw_receipt"), "now_iso", lambda: moment)


def main_at(repo):
    return git(repo, "rev-parse", "origin/main")


def before(repo, ticket, base=None):
    return specs().base_descriptions(str(repo), ticket, base or main_at(repo))[CAPABILITY]


def test_the_changes_under_a_ticket_are_applied_in_the_order_of_their_receipts(repo, monkeypatch):
    # FEAT-002 is under FEAT-001: the IDs and the order go opposite ways.
    start(repo, TWO, modifies(PRINT, "Printed first."))
    witnessed_at(monkeypatch, "2026-03-02T10:00:00Z")
    close(repo, TWO)
    start(repo, ONE, modifies(PRINT, "Printed second."), frm=branch(TWO))
    witnessed_at(monkeypatch, "2026-03-02T11:00:00Z")
    close(repo, ONE)
    start(repo, THREE, modifies(PRINT, "Printed third."), frm=branch(ONE))
    assert "Printed second." in before(repo, THREE)
    # The step goes on over them, before any of them is merged.
    close(repo, THREE)
    assert "Printed third." in described(repo) and "Printed second." not in described(repo)
    body = json.loads((repo / receipt(THREE)).read_text(encoding="utf-8"))
    assert body["base"] == main_at(repo)


@pytest.mark.parametrize("squash", [False, True], ids=["merged", "squashed"])
def test_a_change_the_base_has_already_is_not_applied_twice(repo, squash):
    start(repo, ONE, {CAPABILITY: delta("ADDED", ("FR-01 Export", "A CSV."))})
    close(repo, ONE)
    start(repo, TWO, modifies("Export", "A CSV with totals."), frm=branch(ONE))
    close(repo, TWO)
    lands(repo, ONE, squash=squash)
    merge_main(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 0, r.stderr
    if git(repo, "status", "--porcelain"):
        git(repo, "commit", "-q", "-m", "merge the default branch")
    assert before(repo, TWO) == git(repo, "show", "origin/main:" + SPEC) + "\n"
    assert names(repo) == [LIST, FAX, PRINT, "Export"] and "A CSV with totals." in described(repo)


def test_an_older_base_does_not_count_what_the_branch_took_later(repo):
    old = main_at(repo)
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    was = specs().compute(str(repo), TWO, old)
    merge_main(repo)
    assert specs().compute(str(repo), TWO, old) == was
    assert "The first ticket's list." not in was[0][CAPABILITY]
    # At today's base it is there.
    assert "The first ticket's list." in before(repo, TWO)


@pytest.mark.parametrize("base", ["0" * 40, "nowhere"])
def test_a_base_git_cannot_read_is_named_and_never_an_empty_description(repo, base):
    start(repo, ONE, modifies(PRINT, "Printed in colour."))
    with pytest.raises(specs().SpecsUnknown, match="cannot read the commit " + base):
        before(repo, ONE, base)


def _stack(repo):
    start(repo, ONE, modifies(LIST, "The first ticket's list."))
    close(repo, ONE)
    start(repo, TWO, modifies(PRINT, "The second ticket's print."), frm=branch(ONE))


def _archive(repo, ticket):
    where = "openspec/changes/archive"
    return next(where + "/" + n for n in os.listdir(repo / where) if n.endswith(SHORT[ticket]))


def _no_change(repo):
    body = json.loads((repo / receipt(ONE)).read_text(encoding="utf-8"))
    body.update(change=None, change_sha256=None, archived=None, specs={}, unchanged="a typo")
    write(repo, receipt(ONE), json.dumps(body))


@pytest.mark.parametrize("how, said", [
    (lambda r: write(r, receipt(ONE), "{}\n"), "its keys are not"),
    (lambda r: write(r, receipt(ONE), (r / receipt(ONE)).read_text(encoding="utf-8") + "\n"),
     "journal does not record"),
    (lambda r: write(r, _archive(r, ONE) + "/specs/invoices/spec.md", FIRST_LAST), "was edited"),
    (lambda r: os.unlink(r / receipt(ONE)), "no receipt"),
], ids=["malformed", "unwitnessed", "edited", "none"])
def test_a_receipt_under_this_ticket_that_cannot_be_used_stops_naming_its_ticket(repo, how, said):
    _stack(repo)
    how(repo)
    with pytest.raises(specs().SpecsRefused) as why:
        before(repo, TWO)
    assert ONE in str(why.value) and said in str(why.value), why.value
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and ONE in r.stderr and everything(repo) == was, r.stderr


def test_a_ticket_under_this_one_that_changed_no_behaviour_is_skipped(repo):
    _stack(repo)
    _no_change(repo)
    assert before(repo, TWO) == START


def test_an_archived_change_of_another_capability_needs_no_receipt(repo):
    _stack(repo)
    os.unlink(repo / receipt(ONE))
    os.rename(repo / _archive(repo, ONE) / "specs" / "invoices",
              repo / _archive(repo, ONE) / "specs" / "ledger")
    assert before(repo, TWO) == START


def test_a_ticket_under_this_one_in_conflict_with_the_base_is_not_written_over_it(repo):
    start(repo, THREE, modifies(LIST, "The third ticket's list."))
    close(repo, THREE)
    git(repo, "checkout", "-q", "main")
    _stack(repo)
    close(repo, TWO)
    lands(repo, THREE)
    merge_main(repo)
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and everything(repo) == was, r.stdout
    assert "Ticket %s is under this one" % ONE in r.stderr, r.stderr
    assert "The third ticket's list." in r.stderr and "The first ticket's list." in r.stderr


# ── What the change was approved against ─────────────────────────────────────

def approvals(repo, ticket=ONE):
    return [r for r in journal(repo, ticket) if r.get("record") == "specs-approved"]


def test_the_approval_names_each_requirement_and_its_digest(repo):
    text = (delta("ADDED", ("FR-01 Export", "A CSV.")) + delta("MODIFIED", ("FR-02 " + LIST, "All."))
            + delta("REMOVED", ("FR-03 " + FAX, "No fax."))
            + "## RENAMED Requirements\n- FROM: %s\n- TO: FR-04 Print a page\n" % PRINT)
    start(repo, ONE, {CAPABILITY: text, "reports": delta("ADDED", ("FR-05 Month", "It."))})
    line = approvals(repo)[-1]
    held = line["requirements"]
    assert line["change"] == change(ONE) and line["ticket"] == ONE
    assert git(repo, "merge-base", "--is-ancestor", line["commit"], "HEAD") == ""
    assert sorted(held) == [CAPABILITY, "reports"] and held["reports"] == {"Month": None}
    assert sorted(k for k, v in held[CAPABILITY].items() if v is None) == ["Export", "Print a page"]
    assert sorted(k for k, v in held[CAPABILITY].items() if v) == sorted([LIST, FAX, PRINT])
    assert all(re.match("^[0-9a-f]{64}$", v) for v in held[CAPABILITY].values() if v)


def test_a_heading_written_with_its_number_or_crlf_is_no_conflict(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    git(repo, "checkout", "-q", "main")
    text = described(repo).replace("Requirement: Print", "Requirement: FR-08 Print").replace(
        "Scenario: Print", "Scenario: AC-03 Print").replace("\n", "\r\n")
    (repo / SPEC).write_bytes(text.encode("utf-8"))
    commit(repo, "docs: numbers and another editor")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "checkout", "-q", branch(TWO))
    merge_main(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 0, r.stderr
    assert "The second ticket's print." in described(repo) and "FR-08" not in described(repo)


def _forget_the_approval(repo, ticket):
    rel = folder(ticket) + "journal.jsonl"
    kept = [ln for ln in (repo / rel).read_text(encoding="utf-8").splitlines(keepends=True)
            if "specs-approved" not in ln]
    write(repo, rel, "".join(kept))


@pytest.mark.parametrize("sealed", [True, False], ids=["its-receipt", "nothing"])
def test_a_ticket_approved_before_this_is_compared_with_its_receipts_commit(repo, sealed):
    start(repo, ONE, modifies(PRINT, "Printed in colour."))
    close(repo, ONE)
    git(repo, "checkout", "-q", "--no-track", "-b", branch(TWO), "origin/main")
    write(repo, change(TWO) + "/proposal.md", "## Why\nThe owner asked.\n")
    write(repo, change(TWO) + "/specs/invoices/spec.md", SECOND_PRINT)
    set_state(repo, TWO, "VERIFY")
    write(repo, folder(TWO) + "journal.jsonl", '{"record": "gates"}\n')
    if sealed:
        R = importlib.import_module("daw_receipt")
        write(repo, folder(TWO) + "receipts/prd-validated-"
              + R.digest_of(R.change_sealed(str(repo), change(TWO))), "x\n")
    commit(repo, "docs: approved")
    lands(repo, ONE)
    merge_main(repo)
    r = daw_specs_apply(repo)
    if sealed:
        assert r.returncode == 2 and "Printed in colour." in r.stderr, r.stderr
        return
    assert r.returncode == 0 and "not recorded" in r.stderr, r.stderr
    close(repo, TWO)
    assert "The second ticket's print." in described(repo)


@pytest.mark.parametrize("held", ["line", "receipt"])
def test_the_test_lines_plan_writes_leave_the_approval_standing(repo, held):
    """#210: PLAN writes a TEST line in each scenario of a change DEFINE approved.
    What it was approved against is still known, so another ticket's text is not
    written over."""
    start(repo, ONE, modifies(PRINT, "Printed in colour."))
    close(repo, ONE)
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    if held == "receipt":                       # approved before the edge left a line
        _forget_the_approval(repo, TWO)
        R = importlib.import_module("daw_receipt")
        write(repo, folder(TWO) + "receipts/prd-validated-"
              + R.digest_of(R.change_defined(str(repo), change(TWO))), "x\n")
        commit(repo, "docs: approved")
    write(repo, change(TWO) + "/specs/invoices/spec.md",
          SECOND_PRINT + "- **TEST** tests/test_print.py::test_print\n")
    write(repo, "tests/test_print.py", "def test_print():\n    pass\n")
    commit(repo, "docs: the spec")
    lands(repo, ONE)
    merge_main(repo)
    was = everything(repo)
    for r in (lambda: specs().run_step(str(repo), TWO, state_of(TWO, "CLOSEOUT")),
              lambda: specs().compute(str(repo), TWO, main_at(repo))):
        with pytest.raises(specs().SpecsConflict) as why:
            r()
        assert "Printed in colour." in str(why.value) and "second ticket's print" in str(why.value)
    assert everything(repo) == was


def test_an_approval_that_does_not_name_a_requirement_is_no_verdict(repo):
    start(repo, ONE, modifies(PRINT, "Printed in colour."))
    line = approvals(repo)[-1]
    line["requirements"] = {CAPABILITY: {}}
    with open(repo / (folder(ONE) + "journal.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
    with pytest.raises(specs().SpecsUnknown, match="does not say"):
        specs().compute(str(repo), ONE, main_at(repo))


def test_an_approval_of_another_text_of_the_change_is_not_its_own(repo):
    start(repo, ONE, modifies(PRINT, "Printed in colour."))
    write(repo, change(ONE) + "/specs/invoices/spec.md", FIRST_LIST)
    known = specs()._compute(str(repo), ONE, specs()._parsed(str(repo), ONE)[1], main_at(repo))[2]
    assert known is False
    approve(repo, ONE)
    known = specs()._compute(str(repo), ONE, specs()._parsed(str(repo), ONE)[1], main_at(repo))[2]
    assert known is True


def test_an_approval_git_cannot_place_is_no_verdict(repo):
    start(repo, ONE, modifies(PRINT, "Printed in colour."))
    git(repo, "checkout", "-q", "--orphan", "feat/FEAT-001-nothing-yet")
    with pytest.raises(specs().SpecsUnknown, match="HEAD"):
        specs().approval_line(str(repo), ONE, state_of(ONE, "PLAN"))


# ── The command: what it writes, and when it does not ────────────────────────

def test_a_second_run_writes_nothing(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    merge_main(repo)
    assert daw_specs_apply(repo).returncode == 0
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 0 and "already" in r.stdout and "staged" not in r.stdout, r.stdout
    assert everything(repo) == was


@pytest.mark.parametrize("how", ["claimed", "closed"])
def test_once_the_pull_request_is_open_only_the_descriptions_are_written(repo, how):
    both_closed(repo, FIRST_LAST, SECOND_NEXT)
    if how == "claimed":
        set_state(repo, TWO, "CLOSEOUT", gates={"commit": True, "pr": True})
    else:
        write(repo, folder(TWO) + "state.json", json.dumps(
            {"phase": "IDLE", "gates": {}, "history": [
                {"from": "CLOSEOUT", "to": "IDLE", "action": "closed", "ticket": TWO,
                 "tier": "FEATURE", "specs": "daw"}]}))
    commit(repo, "chore: the state")
    assert merge_main(repo) is True
    was = everything(repo)[0]
    r = daw_specs_apply(repo)
    assert r.returncode == 0, r.stderr
    now = everything(repo)[0]
    assert [rel for rel in now if now[rel] != was.get(rel)] == [SPEC] and set(now) == set(was)
    assert "The first ticket's print." in described(repo)
    assert "The second ticket's mail." in described(repo)


def test_a_closed_ticket_is_told_the_correction_is_a_new_one(repo):
    both_closed(repo, FIRST_LAST, SECOND_PRINT)
    write(repo, folder(TWO) + "state.json", json.dumps(
        {"phase": "IDLE", "history": [{"from": "CLOSEOUT", "to": "IDLE", "action": "closed",
                                       "ticket": TWO, "tier": "FEATURE", "specs": "daw"}]}))
    commit(repo, "chore: closed")
    merge_main(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "a new ticket" in r.stderr and "DEFINE" not in r.stderr, r.stderr


def test_before_closeout_the_branch_only_carries_what_others_wrote(repo):
    start(repo, ONE, modifies(PRINT, "Printed once."))
    close(repo, ONE)
    start(repo, TWO, {CAPABILITY: SECOND_NEXT}, frm=branch(ONE))
    # The ticket under this one adds beside what the default branch adds.
    git(repo, "checkout", "-q", "main")
    write(repo, SPEC, START + "\n### Requirement: Pay an invoice\nBy card.\n")
    commit(repo, "docs: one more")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "checkout", "-q", branch(TWO))
    merge_main(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 0, r.stderr
    assert conflicted(repo) == [] and names(repo) == [LIST, FAX, PRINT, "Pay an invoice"]
    assert "Printed once." in described(repo) and "mail" not in described(repo)
    assert (repo / change(TWO)).is_dir() and not (repo / receipt(TWO)).exists()


def test_a_conflict_is_found_before_closeout_too(repo):
    start(repo, ONE, modifies(PRINT, "Printed in colour."))
    close(repo, ONE)
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    lands(repo, ONE)
    merge_main(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "Printed in colour." in r.stderr, r.stderr
    with pytest.raises(specs().SpecsConflict) as why:
        specs().run_step(str(repo), TWO, state_of(TWO, "CLOSEOUT"))
    assert [c["requirement"] for c in why.value.conflicts] == [PRINT]
    # Back in DEFINE the change is written again, over what is there now.
    set_state(repo, TWO, "DEFINE")
    assert daw_specs_apply(repo).returncode == 0
    approve(repo, TWO)
    close(repo, TWO)
    assert "The second ticket's print." in described(repo)


def test_every_conflict_is_shown_not_only_the_first(repo):
    text = delta("MODIFIED", ("FR-01 " + LIST, "%s list."), ("FR-02 " + PRINT, "%s print."))
    both_closed(repo, text.replace("%s", "One"), text.replace("%s", "Two"))
    merge_main(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2
    assert all(t in r.stderr for t in ("One list.", "Two list.", "One print.", "Two print."))


def test_a_ticket_with_no_change_yet_has_nothing_to_write(repo):
    git(repo, "checkout", "-q", "-b", branch(ONE))
    set_state(repo, ONE, "DEFINE")
    r = daw_specs_apply(repo)
    assert r.returncode == 0 and "no change yet" in r.stderr, r.stderr


@pytest.mark.parametrize("tier", ["FEATURE", "FIX"])
def test_a_ticket_the_step_is_not_for_is_told_so(repo, tier):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    set_state(repo, TWO, "CLOSEOUT", specs=None, tier=tier)
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 0 and TWO in r.stderr and everything(repo) == was, r.stderr


@pytest.mark.parametrize("tier", ["FIX", "QUICK-FIX"])
def test_a_fix_with_no_change_is_told_it_leaves_the_descriptions_as_they_are(repo, tier):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    git(repo, "checkout", "-q", "--no-track", "-b", "fix/FIX-004-a-typo", "origin/main")
    set_state(repo, "FIX-004", "CLOSEOUT", tier=tier)
    commit(repo, "fix: a typo")
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 0 and "leaves the descriptions as they are" in r.stderr, r.stderr
    assert everything(repo) == was


def test_a_fix_with_a_change_applies_it_again(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    set_state(repo, TWO, "CLOSEOUT", tier="FIX")
    commit(repo, "chore: a FIX")
    merge_main(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 0, r.stderr
    assert "The first ticket's list." in described(repo)
    assert "The second ticket's print." in described(repo)


def test_a_branch_that_names_no_ticket_is_refused(repo):
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "names no ticket" in r.stderr, r.stderr


def test_a_ticket_already_merged_leaves_the_default_branchs_text(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    merge_main(repo)
    assert daw_specs_apply(repo).returncode == 0
    commit(repo, "chore: over the default branch")
    lands(repo, TWO)
    git(repo, "merge", "-q", "origin/main")
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 0 and everything(repo) == was, r.stderr


# ── The command refuses before it writes ─────────────────────────────────────

def test_an_edit_nobody_committed_is_not_written_over(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    merge_main(repo)
    write(repo, SPEC, described(repo) + "\nBy hand.\n")
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "nobody committed" in r.stderr and SPEC in r.stderr, r.stderr
    assert everything(repo) == was


def test_in_an_open_merge_an_edit_after_git_merged_the_file_is_not_written_over(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "origin/main")
    assert conflicted(repo) == []
    merged = described(repo)
    write(repo, SPEC, merged + "\nBy hand.\n")
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "nobody committed" in r.stderr, r.stderr
    assert everything(repo) == was
    write(repo, SPEC, merged)
    assert daw_specs_apply(repo).returncode == 0


def test_a_merge_of_two_branches_at_once_is_refused(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    for name in ("one", "two"):
        git(repo, "checkout", "-q", "-b", name, "origin/main")
        write(repo, name + ".txt", name)
        commit(repo, name)
    git(repo, "checkout", "-q", branch(TWO))
    git(repo, "merge", "-q", "--no-commit", "one", "two")
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "2 branches at once" in r.stderr, r.stderr
    assert everything(repo) == was


def test_a_merge_older_than_what_the_branch_took_is_refused(repo):
    old = main_at(repo)
    git(repo, "branch", "-q", "old", old)
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    git(repo, "checkout", "-q", "old")
    write(repo, "old.txt", "old")
    commit(repo, "chore: from before")
    git(repo, "checkout", "-q", branch(TWO))
    merge_main(repo)
    assert daw_specs_apply(repo).returncode == 0
    commit(repo, "chore: over the default branch")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "old")
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "older than the branch's" in r.stderr, r.stderr
    assert everything(repo) == was


def test_no_default_branch_is_no_verdict(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    git(repo, "branch", "-q", "-D", "main")
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "no merge base" in r.stderr and everything(repo) == was, r.stderr


@pytest.mark.parametrize("name", ["_stage", "receipt_problem"])
def test_a_run_that_fails_halfway_leaves_the_conflict_as_git_did(repo, monkeypatch, name):
    both_closed(repo, FIRST_LAST, SECOND_NEXT)
    assert merge_main(repo) is True
    was = everything(repo)
    real, calls = getattr(specs(), name), []

    def fails(*args):
        calls.append(args)
        # `receipt_problem` is asked before the first write too.
        if described(repo).count("<<<<<<<"):
            return real(*args)
        raise OSError("the disk is full")
    monkeypatch.setattr(specs(), name, fails)
    with pytest.raises(specs().SpecsUnknown, match="the disk is full"):
        specs().apply_again(str(repo))
    assert calls and everything(repo) == was


@pytest.mark.parametrize("module, name", [("daw_specs", "_put"), ("daw_receipt", "witness"),
                                          ("daw_specs", "_stage")])
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_run_killed_halfway_is_finished_by_the_next(repo, module, name, when):
    both_closed(repo, FIRST_LAST, SECOND_NEXT)
    assert merge_main(repo) is True
    code = """
import importlib, os, sys
sys.path.insert(0, sys.argv[1])
import daw_specs
held = importlib.import_module(sys.argv[2])
real = getattr(held, sys.argv[3])
def cut(*args, **kwargs):
    if sys.argv[4] == "after":
        real(*args, **kwargs)
    os._exit(9)
setattr(held, sys.argv[3], cut)
daw_specs.apply_again(os.getcwd())
"""
    r = subprocess.run([sys.executable, "-c", code, SCRIPTS, module, name, when],
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 9, r.stderr
    r = daw_specs_apply(repo)
    assert r.returncode == 0, r.stderr
    assert conflicted(repo) == [] and specs().receipt_problem(str(repo), TWO) is None
    assert "<<<<<<<" not in described(repo) and "The first ticket's print." in described(repo)
    git(repo, "commit", "-q", "--no-edit")
    assert git(repo, "status", "--porcelain") == ""


def test_a_receipt_of_this_ticket_made_to_fit_an_edited_change_is_refused(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    write(repo, _archive(repo, TWO) + "/specs/invoices/spec.md",
          SECOND_PRINT.replace("The second ticket's", "Nobody's"))
    R = importlib.import_module("daw_receipt")
    mod = specs()
    body = json.loads((repo / receipt(TWO)).read_text(encoding="utf-8"))
    body["change_sha256"] = mod._digest(R.change_sealed(str(repo), change(TWO)))
    _forget_the_approval(repo, TWO)
    _, after = mod.compute(str(repo), TWO, main_at(repo))
    merge_main(repo)
    base = main_at(repo)
    old, new = mod.compute(str(repo), TWO, base)
    body.update(base=base, specs={SPEC: {"before": mod._digest(old[CAPABILITY]),
                                         "after": mod._digest(new[CAPABILITY])}})
    write(repo, receipt(TWO), json.dumps(body, indent=2, sort_keys=True) + "\n")
    was = everything(repo)
    r = daw_specs_apply(repo)
    assert r.returncode == 2 and "journal does not record" in r.stderr, r.stdout + r.stderr
    assert everything(repo) == was


def test_a_description_in_conflict_this_ticket_does_not_touch_is_only_named(repo):
    other = "openspec/specs/ledger/spec.md"
    start(repo, ONE, {"ledger": delta("ADDED", ("Ledger", "The first ticket's."))})
    close(repo, ONE)
    start(repo, TWO, {CAPABILITY: SECOND_PRINT}, frm=branch(ONE))
    git(repo, "checkout", "-q", "main")
    write(repo, other, "# ledger\n\n## Requirements\n\n### Requirement: Other\nIt.\n")
    commit(repo, "docs: the ledger")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "checkout", "-q", branch(TWO))
    assert merge_main(repo) is True
    r = daw_specs_apply(repo)
    assert r.returncode == 0 and other in r.stderr and other not in r.stdout, r.stderr
    assert conflicted(repo) == [other]


def test_what_it_prints_shows_no_credential_and_drives_no_terminal(repo, monkeypatch):
    both_closed(repo, modifies(PRINT, "Token s3cr3t-value \x1b[2J\x07 here.")[CAPABILITY], SECOND_PRINT)
    merge_main(repo)
    r = daw_specs_apply(repo, DAW_GITHUB_TOKEN="s3cr3t-value")
    assert r.returncode == 2 and "here." in r.stderr, r.stderr
    # Nor does what the edge into CLOSEOUT prints, which is the conflict itself.
    monkeypatch.setenv("DAW_GITHUB_TOKEN", "s3cr3t-value")
    with pytest.raises(specs().SpecsConflict) as why:
        specs().compute(str(repo), TWO, main_at(repo))
    for text in (r.stderr, str(why.value)):
        assert "s3cr3t-value" not in text and "\x1b" not in text and "\x07" not in text, text


def test_the_command_waits_for_a_transition_to_end(repo):
    fcntl = pytest.importorskip("fcntl")
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    merge_main(repo)
    (repo / ".daw-sessions").mkdir(exist_ok=True)
    with open(repo / ".daw-sessions" / "state.lock", "a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        running = subprocess.Popen([sys.executable, DAW, "specs", "apply"], cwd=str(repo),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with pytest.raises(subprocess.TimeoutExpired):
            running.wait(timeout=2)
    out, err = running.communicate(timeout=60)
    assert running.returncode == 0, err


# ── Going back from CLOSEOUT after the base moved ────────────────────────────

def back(repo, ticket=TWO):
    return specs().revert_step(str(repo), ticket, state_of(ticket, "VERIFY"))


def test_going_back_keeps_what_the_default_branch_brought(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    merge_main(repo)
    assert daw_specs_apply(repo).returncode == 0
    commit(repo, "chore: over the default branch")
    back(repo)
    assert described(repo) == git(repo, "show", "origin/main:" + SPEC) + "\n"
    assert "The first ticket's list." in described(repo)
    assert (repo / change(TWO)).is_dir() and not (repo / receipt(TWO)).exists()


def test_going_back_is_how_a_conflict_is_settled(repo):
    both_closed(repo, FIRST_LAST, SECOND_PRINT)
    merge_main(repo)
    git(repo, "checkout", "--ours", "--", SPEC)          # what a person may have left
    commit(repo, "merge the default branch")
    assert daw_specs_apply(repo).returncode == 2
    back(repo)
    assert described(repo) == git(repo, "show", "origin/main:" + SPEC) + "\n"


def test_going_back_over_a_text_daw_did_not_write_names_the_command(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    merge_main(repo)
    write(repo, SPEC, described(repo) + "\nBy hand.\n")
    commit(repo, "docs: by hand")
    with pytest.raises(specs().SpecsRefused) as why:
        back(repo)
    command = re.search(r"`(git checkout [^`]+)`", str(why.value))
    assert command, why.value
    git(repo, *command.group(1).split()[1:])
    back(repo)
    assert "The first ticket's list." in described(repo) and "By hand." not in described(repo)


# ── Through transition.py, on the ticket walked from IDLE ────────────────────

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return V.build(tmp_path_factory.mktemp("specs-merge-walk"))


@pytest.fixture()
def walked(built, tmp_path, monkeypatch):
    return V.copy_of(built, tmp_path, monkeypatch)


def test_the_edge_that_approves_a_change_records_what_it_was_approved_against(walked):
    line, = approvals(walked, V.TICKET)
    assert sorted(line) == ["at", "change", "change_sha256", "commit", "record", "requirements",
                            "ticket"]
    # HEAD at the approval: the commit of the edge itself is the next one.
    after = git(walked, "log", "--format=%H", "-S", "specs-approved", "--",
                "daw/tickets/%s/journal.jsonl" % V.TICKET).splitlines()[-1]
    assert line["commit"] == git(walked, "rev-parse", after + "^")
    assert line["change"] == V.CHANGE and set(line["requirements"]) == {"invoices"}


def go_back(repo, frm, to):
    write(repo, ".daw-work/goback-proposal.txt", "correction: the text: %s -> %s\n" % (frm, to))
    ok(V.transition(repo, "--to", to, "--action", "correction: the text", "--write"))


def test_a_change_approved_again_writes_a_new_line_and_a_refused_commit_none(walked):
    for frm, to in (("VERIFY", "CODE"), ("CODE", "PLAN"), ("PLAN", "DEFINE")):
        go_back(walked, frm, to)
    rel = V.CHANGE + "/proposal.md"
    write(walked, rel, (walked / rel).read_text(encoding="utf-8") + "\nOne more reason.\n")
    V.validator(walked, "validate_prd.py", V.CHANGE)
    V.commit_mine(walked, "docs: the change, corrected")
    ok(V.transition(walked, "--claim", "define", "--write"))
    was = everything(walked)
    hook = walked / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    to_plan = ("--to", "PLAN", "--action", "approved", "--write")
    assert V.transition(walked, *to_plan).returncode == 2
    assert everything(walked) == was and len(approvals(walked, V.TICKET)) == 1
    hook.unlink()
    ok(V.transition(walked, *to_plan))
    first, last = approvals(walked, V.TICKET)
    assert first["change_sha256"] != last["change_sha256"]


def test_a_requirement_the_default_branch_added_stops_the_edge_into_closeout(walked):
    there = "### Requirement: Export the filtered list\nThe other ticket's export.\n"
    git(walked, "checkout", "-q", "main")
    write(walked, V.DESCRIPTION, "# invoices\n\n## Requirements\n\n" + there)
    commit(walked, "docs: another ticket")
    git(walked, "push", "-q", "origin", "main")
    git(walked, "checkout", "-q", V.BRANCH)
    assert merge_main(walked) is False
    was = everything(walked)
    r = V.to_closeout(walked)
    assert r.returncode == 2 and "The other ticket's export." in r.stderr, r.stderr
    assert "Export the filtered list" in r.stderr and "ticket " + V.TICKET in r.stderr
    assert everything(walked) == was and V.state(walked)["phase"] == "VERIFY"
