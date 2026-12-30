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
    assert hasattr(mod, "base_descriptions"), "daw_specs.base_descriptions is missing"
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
    both = ["Show the list", "Print an invoice", "Export as CSV", "Export as PDF"]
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
