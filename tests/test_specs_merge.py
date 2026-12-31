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
import live  # noqa: E402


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


# `daw specs apply` as a person runs it, and a note of each step of its lock: which
# file it asks for and, once it has it, whether the test had let it go by then.
NOTES_ITS_LOCK = """import fcntl, os, runpy, sys
daw, notes, released = sys.argv[1:]
real = fcntl.flock

def note(text):
    with open(notes, "a") as fh:
        fh.write(text + "\\n")

def flock(fd, how):
    note("asks for %d" % os.fstat(fd).st_ino)
    real(fd, how)
    note("has it, released" if os.path.exists(released) else "has it, held")

fcntl.flock = flock
sys.argv = [daw, "specs", "apply"]
runpy.run_path(daw, run_name="__main__")
"""


def test_the_command_waits_for_a_transition_to_end(repo, tmp_path):
    fcntl = pytest.importorskip("fcntl")
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    merge_main(repo)
    (repo / ".daw-sessions").mkdir(exist_ok=True)
    notes, released = tmp_path / "notes", tmp_path / "released"
    with open(repo / ".daw-sessions" / "state.lock", "a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with live.start([sys.executable, "-c", NOTES_ITS_LOCK, DAW, str(notes), str(released)],
                        cwd=str(repo)) as proc:
            proc.wait(notes.exists, "the command asking for the lock")
            released.write_text("")
            fcntl.flock(held, fcntl.LOCK_UN)
            done = proc.finish()
    lock = os.stat(repo / ".daw-sessions" / "state.lock").st_ino
    assert notes.read_text().splitlines() == ["asks for %d" % lock, "has it, released"], done
    assert done.returncode == 0, done.stderr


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


# ── #209: V7 of `daw verify`, with other tickets in the way ──────────────────

LEDGER = "openspec/specs/ledger/spec.md"


def v7(repo, ticket=TWO):
    """V7's rows, and that asking wrote nothing, git's index included."""
    mod = specs()
    assert hasattr(mod, "verify_findings"), "daw_specs.verify_findings is missing"
    state = mod.carried(json.loads((repo / (folder(ticket) + "state.json")).read_text("utf-8")))
    was, index = everything(repo), (repo / ".git" / "index").read_bytes()
    rows = mod.verify_findings(str(repo), ticket, state)
    assert (repo / ".git" / "index").read_bytes() == index and everything(repo) == was
    return rows


def passes(repo, ticket=TWO):
    rows = v7(repo, ticket)
    assert [row[:2] for row in rows] == [("PASS", ticket)], rows
    return rows[0][2]


def fails(repo, subject, *said, ticket=TWO):
    rows = v7(repo, ticket)
    assert [row[:2] for row in rows] == [("FAIL", subject)], rows
    assert all(text in rows[0][2] for text in said), rows
    return rows[0][2]


def pr_open(repo, ticket=TWO):
    set_state(repo, ticket, "CLOSEOUT", gates={"commit": True, "pr": True})
    commit(repo, "chore: the pull request")


def closed_ticket(repo, ticket=TWO, **last):
    entry = dict({"from": "CLOSEOUT", "to": "IDLE", "action": "closed", "ticket": ticket,
                  "tier": "FEATURE", "specs": "daw"}, **last)
    write(repo, folder(ticket) + "state.json",
          json.dumps({"phase": "IDLE", "specs": None, "gates": {}, "history": [entry]}))
    commit(repo, "chore: closed")


def rebase(repo):
    """The branch on the fetched default branch, its own side of each conflict."""
    r = subprocess.run(["git", "-C", str(repo), "rebase", "-q", "-X", "theirs", "origin/main"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_v7_a_stale_description_names_the_command_that_settles_it(repo):
    both_closed(repo, FIRST_LAST, SECOND_NEXT)
    passes(repo)                         # the default branch moved, this branch did not take it
    assert merge_main(repo) is True
    git(repo, "checkout", "--ours", "--", SPEC)
    commit(repo, "merge the default branch")
    fails(repo, SPEC, "stale", "`python3 .daw/scripts/daw.py specs apply`", "edit made by hand")
    assert daw_specs_apply(repo).returncode == 0
    commit(repo, "chore: over the default branch")
    assert "recomputes" in passes(repo)


def test_v7_gits_own_merge_of_two_tickets_passes_when_it_is_what_daw_writes(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    assert merge_main(repo) is False
    passes(repo)


def test_v7_an_edit_after_the_step_is_told_from_a_stale_text(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    write(repo, SPEC, described(repo).replace("The second", "A second"))
    commit(repo, "docs: a word")
    assert "stale" not in fails(repo, SPEC, "edited after the step wrote it", "specs apply")
    assert daw_specs_apply(repo).returncode == 0
    passes(repo)


@pytest.mark.parametrize("how", ["untouched", "claimed", "closed"])
def test_v7_a_description_and_its_line_endings(repo, how):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    if how == "claimed":
        pr_open(repo)
    if how == "closed":
        closed_ticket(repo)
    (repo / SPEC).write_bytes((repo / SPEC).read_bytes().replace(b"\n", b"\r\n"))
    commit(repo, "docs: another editor")
    passes(repo)


@pytest.mark.parametrize("lands_first", [False, True], ids=["unmerged", "merged"])
def test_v7_a_branch_on_an_unmerged_ticket_holds_both(repo, lands_first):
    start(repo, ONE, {CAPABILITY: FIRST_LIST, "ledger": delta("ADDED", ("Ledger", "It."))})
    close(repo, ONE)
    start(repo, TWO, {CAPABILITY: SECOND_PRINT}, frm=branch(ONE))
    passes(repo)                         # before its own CLOSEOUT, only the other's
    close(repo, TWO)
    if lands_first:
        pr_open(repo)
        lands(repo, ONE, squash=True)
        merge_main(repo)
    passes(repo)
    write(repo, LEDGER, described(repo, LEDGER).replace("It.", "It is."))
    commit(repo, "docs: the ledger")
    fails(repo, LEDGER, "no change behind it" if lands_first else "ticket %s, under" % ONE)


@pytest.mark.parametrize("stacked, third", [
    (False, "2026-03-02T09:00:00Z"), (False, "2026-03-02T12:00:00Z"),
    (True, "2026-03-02T12:00:00Z")], ids=["older", "younger", "stacked"])
def test_v7_a_receipt_from_before_a_rebase_still_recomputes(repo, monkeypatch, stacked, third):
    """The pull request is open, so `daw specs apply` leaves the receipt as it was."""
    start(repo, THREE, modifies(FAX, "The third ticket's fax."))
    witnessed_at(monkeypatch, third)
    close(repo, THREE)
    if stacked:
        start(repo, ONE, {CAPABILITY: FIRST_LIST})
        witnessed_at(monkeypatch, "2026-03-02T10:00:00Z")
        close(repo, ONE)
    start(repo, TWO, {CAPABILITY: SECOND_PRINT}, frm=branch(ONE) if stacked else "origin/main")
    witnessed_at(monkeypatch, "2026-03-02T11:00:00Z")
    close(repo, TWO)
    pr_open(repo)
    if stacked:
        lands(repo, ONE)
    lands(repo, THREE)
    base = json.loads((repo / receipt(TWO)).read_text("utf-8"))["base"]
    rebase(repo)
    assert daw_specs_apply(repo).returncode == 0
    if git(repo, "status", "--porcelain"):
        commit(repo, "chore: over the default branch")
    assert json.loads((repo / receipt(TWO)).read_text("utf-8"))["base"] == base != main_at(repo)
    passes(repo)
    # A receipt that says something else is none of the ways it is asked.
    body = json.loads((repo / receipt(TWO)).read_text("utf-8"))
    body["specs"][SPEC]["before"] = "0" * 64
    write(repo, receipt(TWO), json.dumps(body))
    fails(repo, receipt(TWO), base[:12], SPEC)


def test_v7_a_requirement_two_tickets_changed_is_named_without_its_texts(repo):
    both_closed(repo, FIRST_LAST, SECOND_PRINT)
    merge_main(repo)
    git(repo, "checkout", "--ours", "--", SPEC)
    commit(repo, "merge the default branch")
    why = fails(repo, SPEC, "`%s`" % PRINT, "ticket " + TWO, "specs apply` prints both")
    assert "ticket's print" not in why, why


def test_v7_a_ticket_already_merged_leaves_the_default_branchs_text(repo):
    both_closed(repo, FIRST_LIST, SECOND_PRINT)
    merge_main(repo)
    lands(repo, TWO)
    git(repo, "merge", "-q", "origin/main")
    git(repo, "checkout", "-q", "main")
    write(repo, SPEC, described(repo) + "\n### Requirement: Pay\nBy card.\n")
    commit(repo, "docs: later")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "checkout", "-q", branch(TWO))
    git(repo, "merge", "-q", "origin/main")
    passes(repo)
    write(repo, SPEC, described(repo).replace("By card.", "In cash."))
    commit(repo, "docs: by hand")
    fails(repo, SPEC, "specs apply")


def _new(repo):
    write(repo, LEDGER, "# ledger\n\n## Requirements\n\n### Requirement: Ledger\nIt.\n")


@pytest.mark.parametrize("phase", ["VERIFY", "CLOSEOUT"])
@pytest.mark.parametrize("edit", [_new, lambda r: os.unlink(r / LEDGER),
                                  lambda r: write(r, LEDGER, START)],
                         ids=["added", "removed", "edited"])
def test_v7_a_description_with_no_change_behind_it_fails(repo, phase, edit):
    if edit is not _new:
        _new(repo)
        commit(repo, "docs: the ledger")
        git(repo, "push", "-q", "origin", "main")
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    if phase == "CLOSEOUT":
        close(repo, TWO)
    edit(repo)
    commit(repo, "docs: the ledger, by hand")
    why = fails(repo, LEDGER, "no change behind it", TWO)
    # The command it names is the way back.
    git(repo, *re.search(r"`git ([^`]+)`", why).group(1).split())
    passes(repo)


def test_v7_a_description_nobody_committed_yet_is_seen(repo):
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    _new(repo)
    fails(repo, LEDGER, "no change behind it")


def test_v7_the_tickets_own_description_edited_before_closeout_fails(repo):
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    write(repo, SPEC, START.replace("one page", "two pages"))
    commit(repo, "docs: by hand")
    fails(repo, SPEC, "no change behind it yet", "CLOSEOUT", "specs apply")
    assert daw_specs_apply(repo).returncode == 0
    passes(repo)


def test_v7_a_description_that_is_a_symlink_fails(repo):
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    close(repo, TWO)
    os.rename(repo / SPEC, repo / "elsewhere.md")
    os.symlink("../../../elsewhere.md", repo / SPEC)
    commit(repo, "docs: a link")
    fails(repo, SPEC, "symlink")


def _older(repo, name):
    write(repo, "openspec/changes/%s/proposal.md" % name, "## Why\nBefore.\n")
    write(repo, "openspec/changes/%s/specs/ledger/spec.md" % name,
          delta("ADDED", ("Ledger", "It.")))


def test_v7_names_the_changes_older_tickets_left_open_and_passes(repo):
    for name in ("feat-090-old", "feat-091-older"):
        _older(repo, name)
    write(repo, "openspec/changes/README.md", "Changes.\n")
    commit(repo, "docs: older changes")
    git(repo, "push", "-q", "origin", "main")
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    _older(repo, "feat-092-mine-not-theirs")
    git(repo, "rm", "-q", "-r", "openspec/changes/feat-091-older")
    commit(repo, "docs: one goes, one comes")
    rows = v7(repo)
    assert [row[:2] for row in rows] == [("PASS", TWO)] * 2, rows
    assert "feat-090-old" in rows[1][2] and "openspec archive" in rows[1][2], rows
    assert not re.search("feat-09[12]|feat-002|README|archive,", rows[1][2]), rows


def test_v7_an_older_change_archived_on_this_branch_is_no_change_behind_its_description(repo):
    _older(repo, "feat-090-old")
    commit(repo, "docs: an older change")
    git(repo, "push", "-q", "origin", "main")
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    os.makedirs(repo / "openspec/changes/archive")
    os.rename(repo / "openspec/changes/feat-090-old",
              repo / "openspec/changes/archive/2026-01-02-feat-090-old")
    _new(repo)
    commit(repo, "docs: archived by hand")
    fails(repo, LEDGER, "no change behind it", "feat-090-old", "no receipt")


# ── The receipt and the archived change ──────────────────────────────────────

@pytest.mark.parametrize("phase, more, due", [
    ("CLOSEOUT", {}, True), ("closed", {}, True),
    ("VERIFY", {"history": [{"from": "CLOSEOUT", "to": "VERIFY"}]}, False),
    ("closed", {"from": "CODE", "action": "pause: later"}, False),
    ("closed", {"from": "CODE", "action": "abandon: no"}, False)],
    ids=["closeout", "closed", "back", "paused", "abandoned"])
def test_v7_the_step_ran_or_was_not_due_yet(repo, phase, more, due):
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    if phase == "closed":
        closed_ticket(repo, **more)
    else:
        set_state(repo, TWO, phase, **more)
    if due:
        fails(repo, receipt(TWO), "missing", "CLOSEOUT")
    else:
        passes(repo)


def _archived_file(repo, name):
    return "%s/%s" % (_archive(repo, TWO), name)


@pytest.mark.parametrize("name, how", [("tasks.md", "added"), ("proposal.md", "removed"),
                                       ("specs/invoices/spec.md", "edited")])
def test_v7_names_each_file_of_the_archived_change_that_is_not_the_one_applied(repo, name, how):
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    # Beside a folder that sorts before it, as the seal reads them.
    write(repo, change(TWO) + "/zeta.md", "Last by name, and read before specs/.\r\n")
    approve(repo, TWO)
    close(repo, TWO)
    rel = _archived_file(repo, name)
    if how == "removed":
        os.unlink(repo / rel)
    else:
        write(repo, rel, "Another text.\n")
    commit(repo, "docs: the archive")
    fails(repo, rel, how + " after the change was applied")
    # With the history squashed git cannot tell the file, and it still fails.
    git(repo, "reset", "-q", "--soft", "origin/main")
    commit(repo, "feat: all of it")
    fails(repo, _archive(repo, TWO), "git cannot tell which")


def test_v7_an_archived_file_that_is_a_symlink_or_no_text_fails_naming_it(repo):
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    close(repo, TWO)
    rel = _archived_file(repo, "proposal.md")
    (repo / rel).write_bytes(b"\xff\xfe")
    commit(repo, "docs: no text")
    fails(repo, _archive(repo, TWO), rel)
    os.unlink(repo / rel)
    os.symlink("specs/invoices/spec.md", repo / rel)
    commit(repo, "docs: a link")
    fails(repo, _archive(repo, TWO), rel, "symlink")


@pytest.mark.parametrize("edit, said", [
    (lambda b: b.update(note="x"), "keys"),
    (lambda b: b.update(change=None), "it is of None"),
    (lambda b: b["specs"].clear(), SPEC),
    (lambda b: b["specs"].update({LEDGER: {"before": None, "after": None}}), LEDGER)],
    ids=["shape", "no-change", "nothing", "one-more"])
def test_v7_a_receipt_that_says_something_else_fails_naming_it(repo, edit, said):
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    close(repo, TWO)
    body = json.loads((repo / receipt(TWO)).read_text("utf-8"))
    edit(body)
    write(repo, receipt(TWO), json.dumps(body))
    rows = v7(repo)
    assert ("FAIL", receipt(TWO)) in [row[:2] for row in rows], rows
    assert said in next(row[2] for row in rows if row[1] == receipt(TWO)), rows


@pytest.mark.parametrize("how, said", [("base", "0" * 40),
                                       ("main", "no merge base")])
def test_v7_what_git_cannot_answer_is_no_verdict(repo, how, said):
    start(repo, TWO, {CAPABILITY: SECOND_PRINT})
    close(repo, TWO)
    if how == "base":
        body = json.loads((repo / receipt(TWO)).read_text("utf-8"))
        write(repo, receipt(TWO), json.dumps(dict(body, base="0" * 40)))
    else:
        git(repo, "update-ref", "-d", "refs/remotes/origin/main")
        git(repo, "branch", "-q", "-D", "main")
    rows = v7(repo)
    assert [row[:2] for row in rows] == [("NO VERDICT", TWO)] and said in rows[0][2], rows


def test_v7_a_receipt_under_this_ticket_that_cannot_be_used_fails(repo):
    _stack(repo)
    close(repo, TWO)
    write(repo, receipt(ONE), "{}\n")
    fails(repo, receipt(TWO), ONE, "its keys are not")
    # Before the step there is no receipt of its own to name.
    git(repo, "checkout", "-q", "-f", "HEAD~1")
    write(repo, receipt(ONE), "{}\n")
    fails(repo, change(TWO), ONE)


def test_v7_a_name_cannot_write_a_row_of_its_own(repo, monkeypatch):
    name = "Print PASS V7-specs s3cr3t-value\x1b[2J"
    monkeypatch.setenv("DAW_GITHUB_TOKEN", "s3cr3t-value")
    both_closed(repo, delta("ADDED", (name, "One.")), delta("ADDED", (name, "Two.")))
    merge_main(repo)
    git(repo, "checkout", "--ours", "--", SPEC)
    commit(repo, "merge the default branch")
    why = fails(repo, SPEC, "Print PASS V7-specs")
    assert len(why.splitlines()) == 1 and "s3cr3t" not in why and "\x1b" not in why, why


# ── #212: a described test the branch removed ────────────────────────────────

LIST_TEST, PRINT_TEST, FAX_TEST = "tests/test_list.py", "tests/test_print.py", "tests/test_fax.py"
OPENS = "The owner opens the list"


def names_test(text, scenario, test):
    """`text` with the TEST line of a scenario, after its last bullet."""
    head = "#### Scenario: %s\n" % scenario
    at = text.index("\n- **THEN**", text.index(head)) + 1
    end = text.index("\n", at) + 1
    return text[:end] + "- **TEST** %s\n" % test + text[end:]


def holds(repo, rel, name):
    write(repo, rel, "def %s():\n    pass\n" % name)


@pytest.fixture()
def tested(repo):
    """A default branch whose description names a test for each scenario, and has them."""
    text = names_test(START, OPENS, LIST_TEST + "::test_list")
    text = names_test(text, "Print", PRINT_TEST + "::test_print")
    write(repo, SPEC, names_test(text, "Fax", FAX_TEST + "::test_fax"))
    for rel, name in ((LIST_TEST, "test_list"), (PRINT_TEST, "test_print"),
                      (FAX_TEST, "test_fax")):
        holds(repo, rel, name)
    commit(repo, "docs: each scenario and its test")
    git(repo, "push", "-q", "origin", "main")
    return repo


def adds(name="Pay", scenario="Pays", test="tests/test_pay.py::test_pay"):
    text = delta("ADDED", ("FR-01 " + name, "By card.")).replace("AC-01 It does", scenario)
    return names_test(text, scenario, test)


def _renamed(repo):
    holds(repo, LIST_TEST, "test_list_of_the_owner")


def _linked(repo):
    os.unlink(repo / LIST_TEST)
    write(repo, "elsewhere.py", "def test_list():\n    pass\n")
    os.symlink("../elsewhere.py", repo / LIST_TEST)


@pytest.mark.parametrize("capability", [CAPABILITY, "ledger"], ids=["touched", "untouched"])
@pytest.mark.parametrize("phase", ["VERIFY", "CLOSEOUT"])
@pytest.mark.parametrize("remove", [lambda r: os.unlink(r / LIST_TEST), _renamed, _linked],
                         ids=["deleted", "renamed", "symlink"])
def test_212_a_described_test_the_branch_removed_fails(tested, capability, phase, remove):
    start(tested, TWO, {capability: adds()})
    holds(tested, "tests/test_pay.py", "test_pay")
    if phase == "CLOSEOUT":
        close(tested, TWO)
    passes(tested)
    remove(tested)
    commit(tested, "chore: that test goes")
    fails(tested, SPEC, "`%s`" % OPENS, "`%s::test_list`" % LIST_TEST, "under that name",
          "OpenSpec change")


def test_212_one_row_for_each_description_names_every_test(tested):
    write(tested, LEDGER, names_test(START, "Fax", "tests/test_ledger.py::test_ledger"))
    holds(tested, "tests/test_ledger.py", "test_ledger")
    git(tested, "checkout", "-q", "main")
    commit(tested, "docs: the ledger")
    git(tested, "push", "-q", "origin", "main")
    start(tested, TWO, {CAPABILITY: adds()})
    for rel in (LIST_TEST, FAX_TEST, "tests/test_ledger.py"):
        os.unlink(tested / rel)
    rows = v7(tested)
    assert [row[:2] for row in rows] == [("FAIL", SPEC), ("FAIL", LEDGER)], rows
    assert "test_list`" in rows[0][2] and "test_fax`" in rows[0][2], rows
    assert "test_print" not in rows[0][2] and "test_ledger" not in rows[0][2], rows


def test_212_a_test_line_taken_out_by_hand_with_its_test_still_fails(tested):
    start(tested, TWO, {CAPABILITY: adds()})
    line = "- **TEST** %s::test_list\n" % LIST_TEST
    assert line in described(tested)
    write(tested, SPEC, described(tested).replace(line, ""))
    os.unlink(tested / LIST_TEST)
    rows = v7(tested)
    assert [row[:2] for row in rows] == [("FAIL", SPEC)] * 2, rows
    assert any(LIST_TEST in row[2] for row in rows), rows


@pytest.mark.parametrize("closed", [False, True], ids=["before", "applied"])
def test_212_a_change_that_says_where_the_test_is_now_passes(tested, closed):
    moved = delta("MODIFIED", (LIST, "Their list.")).replace("AC-01 It does", OPENS)
    start(tested, TWO, {CAPABILITY: names_test(moved, OPENS, "tests/test_all.py::test_list")})
    git(tested, "mv", LIST_TEST, "tests/test_all.py")
    commit(tested, "test: moved")
    if closed:
        close(tested, TWO)
    passes(tested)


@pytest.mark.parametrize("closed", [False, True], ids=["before", "applied"])
def test_212_a_test_removed_with_its_requirement_passes(tested, closed):
    """Before CLOSEOUT too: the code goes in CODE, and the description later."""
    start(tested, TWO, {CAPABILITY: delta("REMOVED", (FAX, "Nobody faxes."))})
    os.unlink(tested / FAX_TEST)
    commit(tested, "feat: no fax")
    if closed:
        close(tested, TWO)
    passes(tested)


def test_212_a_change_that_does_not_apply_removes_no_test(tested):
    start(tested, TWO, {CAPABILITY: delta("REMOVED", (FAX, "Nobody faxes."))
                        + "\n" + delta("ADDED", (PRINT, "Another."))})
    passes(tested)
    os.unlink(tested / FAX_TEST)
    fails(tested, SPEC, FAX_TEST)


@pytest.mark.parametrize("phase", ["VERIFY", "CLOSEOUT"])
def test_212_a_test_missing_at_the_merge_base_already_passes(tested, phase):
    git(tested, "checkout", "-q", "main")
    os.unlink(tested / LIST_TEST)
    write(tested, SPEC, names_test(described(tested), OPENS, "../out.py::test_out"))
    commit(tested, "chore: lost on the default branch")
    git(tested, "push", "-q", "origin", "main")
    start(tested, TWO, {CAPABILITY: adds()})
    holds(tested, "tests/test_pay.py", "test_pay")
    if phase == "CLOSEOUT":
        close(tested, TWO)
    passes(tested)


@pytest.mark.parametrize("ending", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_212_a_test_lost_on_the_default_branch_after_the_step_is_not_this_branchs(tested, ending):
    git(tested, "checkout", "-q", "main")
    (tested / SPEC).write_bytes((tested / SPEC).read_bytes().replace(b"\n", ending))
    if ending != b"\n":
        commit(tested, "docs: another editor")
        git(tested, "push", "-q", "origin", "main")
    kept = names_test(delta("MODIFIED", (LIST, "Their list.")).replace("AC-01 It does", OPENS),
                      OPENS, LIST_TEST + "::test_list")
    start(tested, TWO, {CAPABILITY: kept})
    close(tested, TWO)
    git(tested, "checkout", "-q", "main")
    os.unlink(tested / LIST_TEST)
    commit(tested, "chore: lost on the default branch")
    git(tested, "push", "-q", "origin", "main")
    git(tested, "checkout", "-q", branch(TWO))
    git(tested, "merge", "-q", "--no-edit", "origin/main")
    assert not (tested / LIST_TEST).exists()
    passes(tested)


def test_212_a_test_not_written_yet_passes_until_the_step(tested):
    start(tested, TWO, {CAPABILITY: adds()})
    passes(tested)
    holds(tested, "tests/test_pay.py", "test_pay")
    commit(tested, "feat: pay")
    close(tested, TWO)
    passes(tested)
    os.unlink(tested / "tests/test_pay.py")
    fails(tested, SPEC, "`Pays`", "`tests/test_pay.py::test_pay`")


def test_212_a_test_the_change_names_and_the_branch_removes_fails_before_the_step(tested):
    start(tested, TWO, {CAPABILITY: adds(test=FAX_TEST + "::test_fax").replace(
        "## ADDED", delta("REMOVED", (FAX, "Nobody faxes.")) + "\n## ADDED")})
    passes(tested)
    os.unlink(tested / FAX_TEST)
    fails(tested, SPEC, "`Pays`", FAX_TEST)


def approved_with(repo, ticket, *lines):
    write(repo, folder(ticket) + "receipts/spec-validated-0123456789ab",
          "\n".join(("spec-%s.md" % ticket, "tier: FEATURE", "facts: none") + lines) + "\n")


@pytest.mark.parametrize("mine", [False, True], ids=["under", "own"])
def test_212_the_test_of_a_change_applied_on_the_branch_is_owed(tested, mine):
    """Of the ticket under this one, or its own; and not when its Spec is from before #210."""
    start(tested, ONE, {CAPABILITY: adds()})
    holds(tested, "tests/test_pay.py", "test_pay")
    commit(tested, "feat: pay")
    close(tested, ONE)
    ticket = ONE
    if not mine:
        ticket = TWO
        start(tested, TWO, {CAPABILITY: SECOND_PRINT}, frm=branch(ONE))
    passes(tested, ticket)
    os.unlink(tested / "tests/test_pay.py")
    fails(tested, SPEC, "`Pays`", "tests/test_pay.py", ticket=ticket)
    approved_with(tested, ONE, "tests: 1")
    fails(tested, SPEC, "`Pays`", ticket=ticket)
    approved_with(tested, ONE)
    passes(tested, ticket)


def test_212_a_fix_with_a_change_always_owes_its_tests(tested):
    start(tested, TWO, {CAPABILITY: adds()})
    holds(tested, "tests/test_pay.py", "test_pay")
    commit(tested, "fix: pay")
    close(tested, TWO)
    set_state(tested, TWO, "CLOSEOUT", tier="FIX")
    approved_with(tested, TWO)
    passes(tested)
    os.unlink(tested / "tests/test_pay.py")
    fails(tested, SPEC, "tests/test_pay.py")


def test_212_a_capability_in_conflict_is_not_asked_for_its_tests(tested):
    both_closed(tested, FIRST_LAST, SECOND_PRINT)
    merge_main(tested)
    git(tested, "checkout", "--ours", "--", SPEC)
    commit(tested, "merge the default branch")
    os.unlink(tested / LIST_TEST)
    assert LIST_TEST not in fails(tested, SPEC, "`%s`" % PRINT)


def test_212_nor_is_one_the_ticket_under_this_one_left_in_conflict(tested):
    start(tested, THREE, modifies(LIST, "The third ticket's list."))
    close(tested, THREE)
    git(tested, "checkout", "-q", "main")
    _stack(tested)                       # before its own CLOSEOUT
    lands(tested, THREE)
    merge_main(tested)
    git(tested, "checkout", "--ours", "--", SPEC)
    commit(tested, "merge the default branch")
    os.unlink(tested / FAX_TEST)
    assert FAX_TEST not in fails(tested, SPEC, "ticket " + ONE, "`%s`" % LIST)


def _drop_blob(repo, spec):
    sha = git(repo, "rev-parse", spec)
    for top in (repo, repo.parent / "origin.git"):
        for held in top.glob("**/objects/%s/%s" % (sha[:2], sha[2:])):
            held.chmod(0o644)
            held.unlink()


def test_212_a_test_git_cannot_read_at_the_base_is_no_verdict(tested):
    start(tested, TWO, {CAPABILITY: adds()})
    os.unlink(tested / LIST_TEST)
    commit(tested, "chore: that test goes")
    _drop_blob(tested, "origin/main:" + LIST_TEST)
    rows = v7(tested)
    assert [row[:2] for row in rows] == [("NO VERDICT", TWO)] and LIST_TEST in rows[0][2], rows


@pytest.mark.parametrize("how", ["bytes", "symlink"])
def test_212_what_the_base_has_under_that_path_is_read_as_the_disk_is(tested, how):
    """A test file that is no UTF-8 is a test file; a symlink is none, there as here."""
    git(tested, "checkout", "-q", "main")
    if how == "bytes":
        (tested / LIST_TEST).write_bytes(b"# caf\xe9\ndef test_list():\n    pass\n")
    else:
        _linked(tested)
    commit(tested, "test: another file")
    git(tested, "push", "-q", "origin", "main")
    start(tested, TWO, {CAPABILITY: adds()})
    passes(tested)
    os.unlink(tested / LIST_TEST)
    if how == "bytes":
        fails(tested, SPEC, LIST_TEST)
    else:
        passes(tested)


def test_212_a_description_nobody_can_read_whole_still_names_its_tests(tested):
    git(tested, "checkout", "-q", "main")
    (tested / LEDGER).parent.mkdir(parents=True)
    (tested / LEDGER).write_bytes(described(tested).encode() + b"\nCaf\xe9.\n")
    write(tested, "elsewhere.md", described(tested))
    os.makedirs(tested / "openspec/specs/linked")
    os.symlink("../../../elsewhere.md", tested / "openspec/specs/linked/spec.md")
    commit(tested, "docs: two that are odd")
    git(tested, "push", "-q", "origin", "main")
    start(tested, TWO, {CAPABILITY: adds()})
    passes(tested)
    os.unlink(tested / LIST_TEST)
    rows = v7(tested)
    assert [row[:2] for row in rows] == [("FAIL", SPEC), ("FAIL", LEDGER)], rows


def test_212_a_test_line_cannot_write_a_row_of_its_own(tested, monkeypatch):
    monkeypatch.setenv("DAW_GITHUB_TOKEN", "s3cr3t-value")
    test = "tests/test_pay.py::pays s3cr3t-value"
    start(tested, TWO, {CAPABILITY: adds(test=test)})
    write(tested, "tests/test_pay.py", "# pays s3cr3t-value\n")
    commit(tested, "feat: pay")
    close(tested, TWO)
    os.unlink(tested / "tests/test_pay.py")
    why = fails(tested, SPEC, "tests/test_pay.py::pays")
    assert "s3cr3t" not in why and len(why.splitlines()) == 1, why
