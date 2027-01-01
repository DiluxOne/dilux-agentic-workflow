"""#102: a ticket's state lives on its branch, in daw/tickets/<ID>/state.json.

Every test runs in a temporary git repository with a bare `origin`, through
`transition.py` as the model runs it (no `--state`: the resolver finds it).
No model, no network.
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import legacy_tiers  # noqa: E402  (a ticket opened before the types, #261)
from registry_seed import seed  # noqa: E402  (#106: a ticket is born in the registry)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")


def git(cwd, *args, check=True):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return home


def make_repo(tmp_path, name="project"):
    """A committed repository whose `origin` is a bare repository with main."""
    origin = tmp_path / (name + "-origin.git")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    (repo / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "fetch", "-q", "origin")
    seed(repo, "FEAT-007", "FEAT-009", "FIX-002", "DISC-001", "DISC-002")
    return repo


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def context_check(repo, ticket):
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % ticket)).write_text("Nothing to report.\n")


def open_ticket(repo, ticket="FEAT-007", short="product-catalog", tier="FEAT", to="DEFINE",
                action="classified: a feature"):
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    assert (repo / ".daw-sessions" / "classify.json").is_file()
    context_check(repo, ticket)
    return transition(repo, "--to", to, "--tier", tier, "--ticket", ticket,
                      "--title", "the ticket", "--branch-name", short,
                      "--action", action, "--write")


def open_discovery(repo, ticket, short):
    """A DISCOVERY ticket opened as the method did before #160 (no new ticket
    enters the tier now; one already open goes on): see legacy_discovery."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from legacy_discovery import legacy_transition
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    context_check(repo, ticket)
    return legacy_transition(repo.parent, repo, "--to", "DISCOVERY", "--tier", "DISCOVERY",
                             "--ticket", ticket, "--title", "the ticket", "--branch-name", short,
                             "--action", "classified: a discovery", "--write")


def state_of(repo, ticket="FEAT-007"):
    with open(repo / "daw" / "tickets" / ticket / "state.json", encoding="utf-8") as fh:
        return json.load(fh)


def last_commit(repo):
    subject = git(repo, "log", "-1", "--format=%s")
    files = git(repo, "show", "--name-only", "--format=", "HEAD").splitlines()
    return subject, files


# ── C1: leaving CLASSIFY opens the branch, the folder and DAW's commit ───────

def test_c1_leaving_classify_creates_the_branch_the_folder_and_the_commit(tmp_path, env):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    repo = make_repo(tmp_path)
    # Something of the user's is staged: DAW's commit must not take it.
    (repo / "README.md").write_text("# project, edited\n")
    git(repo, "add", "README.md")
    base = git(repo, "rev-parse", "origin/main")

    r = open_ticket(repo)
    assert r.returncode == 0, r.stderr

    assert git(repo, "symbolic-ref", "--short", "HEAD") == "feat/FEAT-007-product-catalog"
    assert git(repo, "merge-base", "HEAD", "origin/main") == base
    state = state_of(repo)
    assert state["phase"] == "DEFINE" and state["ticket"] == "FEAT-007"
    assert daw_state.validate_schema(state) == []
    assert not (repo / ".daw-sessions" / "classify.json").exists()
    assert not (repo / ".daw-state.json").exists()
    subject, files = last_commit(repo)
    assert subject == "\U0001f527 chore(daw): CLASSIFY → DEFINE (FEAT-007)"
    # Only the ticket's folder: its state, and the proof that rides with it (#103).
    assert all(f.startswith("daw/tickets/FEAT-007/") for f in files), files
    assert {"daw/tickets/FEAT-007/state.json", "daw/tickets/FEAT-007/config.json",
            "daw/tickets/FEAT-007/journal.jsonl", "daw/tickets/FEAT-007/history.md",
            "daw/tickets/FEAT-007/evidence/context-check-FEAT-007.md"} == set(files), files
    # The user's staged change is still staged, and still not committed.
    assert "README.md" in git(repo, "diff", "--cached", "--name-only")
    assert daw_state.resolve(str(repo))[:3] == (
        "ticket", str(repo / "daw" / "tickets" / "FEAT-007" / "state.json"), "FEAT-007")


def test_c1_the_branch_name_is_required_and_checked(tmp_path, env):
    repo = make_repo(tmp_path)
    r = open_ticket(repo, short="Not Kebab")
    assert r.returncode == 2
    assert "--branch-name" in r.stderr
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert (repo / ".daw-sessions" / "classify.json").is_file()
    assert not (repo / "daw").exists()


# ── C5: two worktrees, two tickets, two folders ──────────────────────────────

def test_c5_two_worktrees_each_commit_only_their_own_folder(tmp_path, env):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    first = make_repo(tmp_path)
    second = tmp_path / "project-wt"
    git(first, "worktree", "add", "-q", "--detach", str(second), "main")

    for repo, ticket in ((first, "FREE-001"), (second, "FREE-002")):
        r = open_ticket(repo, ticket=ticket, short="quick-look", tier="FREE", to="FREE",
                        action='free: "just let me look around"')
        assert r.returncode == 0, r.stderr
    for repo, ticket, other in ((first, "FREE-001", "FREE-002"),
                                (second, "FREE-002", "FREE-001")):
        r = transition(repo, "--to", "IDLE", "--action", "done: looked", "--write")
        assert r.returncode == 0, r.stderr
        assert git(repo, "symbolic-ref", "--short", "HEAD") == "free/%s-quick-look" % ticket
        subject, files = last_commit(repo)
        assert subject == "\U0001f527 chore(daw): FREE → IDLE (%s)" % ticket
        assert all(f.startswith("daw/tickets/%s/" % ticket) for f in files), files
        assert "daw/tickets/%s/state.json" % ticket in files
        log = git(repo, "log", "--format=%s", "origin/main..HEAD").splitlines()
        assert all(ticket in line and other not in line for line in log), log
        assert not (repo / "daw" / "tickets" / other).exists()
        state = state_of(repo, ticket)
        assert {e["ticket"] for e in state["history"]} == {ticket}
        assert [e["to"] for e in state["history"]] == ["CLASSIFY", "FREE", "IDLE"]
    # Each worktree resolves its own: both closed, so both are IDLE now.
    assert daw_state.resolve(str(first))[0] == "none"
    assert daw_state.resolve(str(second))[0] == "none"


# ── C6: a pause leaves the state on its branch, a resume takes it back ───────

def _receipt(repo, rel, tier):
    """A receipt as a validator writes it: the file, and the journal's line,
    in the ticket's folder (#103)."""
    import hashlib
    sys.path.insert(0, SCRIPTS)
    import daw_state
    text = (repo / rel).read_text()
    name = "prd-validated-%s" % hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    where = daw_state.proof_location(str(repo))
    os.makedirs(where["receipts"], exist_ok=True)
    with open(os.path.join(where["receipts"], name), "w", encoding="utf-8") as fh:
        fh.write("%s\ntier: %s\n" % (os.path.basename(rel), tier))
    with open(where["journal"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"record": "receipt", "name": name, "file": os.path.basename(rel),
                             "tier": tier}, sort_keys=True) + "\n")


def _to_code(repo, ticket="FIX-002"):
    """A QUICK-FIX opened before #261, the short way to CODE, by `legacy_tiers`."""
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    context_check(repo, ticket)
    legacy_tiers.leave_classify(repo.parent, repo, "QUICK-FIX", ticket, "--title", "the ticket",
                                "--branch-name", "typo-log-message", "--action", "classified")
    brief = repo / "docs" / "daw" / "prd" / ("fix-%s.md" % ticket)
    brief.parent.mkdir(parents=True)
    brief.write_text("# Fix %s\n\nThe log message has a typo.\n" % ticket)
    _receipt(repo, "docs/daw/prd/fix-%s.md" % ticket, "QUICK-FIX")
    r = transition(repo, "--claim", "define", "--write")
    assert r.returncode == 0, r.stderr
    r = transition(repo, "--to", "CODE", "--action", "brief approved", "--write")
    assert r.returncode == 0, r.stderr
    assert state_of(repo, ticket)["phase"] == "CODE"


def test_c6_a_ticket_paused_in_code_resumes_from_the_state_on_its_branch(tmp_path, env):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    repo = make_repo(tmp_path)
    _to_code(repo)
    branch = "fix/FIX-002-typo-log-message"

    r = transition(repo, "--to", "IDLE", "--action", "pause: the user needs the machine",
                   "--write")
    assert r.returncode == 0, r.stderr
    subject, files = git(repo, "log", "-1", "--format=%s", branch), None
    assert subject == "\U0001f527 chore(daw): CODE → IDLE (FIX-002)"
    paused = json.loads(git(repo, "show", "%s:daw/tickets/FIX-002/state.json" % branch))
    assert paused["phase"] == "IDLE"
    # The checkout went back to the default branch, which names no ticket.
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert daw_state.resolve(str(repo))[0] == "none"

    r = transition(repo, "--resume", "FIX-002", "--write")
    assert r.returncode == 0, r.stderr
    assert git(repo, "symbolic-ref", "--short", "HEAD") == branch
    state = state_of(repo, "FIX-002")
    assert state["phase"] == "CODE" and state["ticket"] == "FIX-002"
    # The state it resumed is the one committed on the branch, plus the resume.
    assert state["history"][:-1] == paused["history"]
    assert state["history"][-1]["action"].startswith("resume:")
    assert state["gates"].get("define") is True
    committed = json.loads(git(repo, "show", "HEAD:daw/tickets/FIX-002/state.json"))
    assert committed == state
    assert not (repo / ".daw-paused").exists()


# ── C9: once the pull request is open, DAW's bookkeeping stays off the branch ─

def test_c9_from_the_pr_claim_on_no_commit_lands_on_the_ticket_branch(tmp_path, env):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    repo = make_repo(tmp_path)
    r = open_discovery(repo, ticket="DISC-001", short="market-research")
    assert r.returncode == 0, r.stderr
    branch = "discovery/DISC-001-market-research"
    assert git(repo, "symbolic-ref", "--short", "HEAD") == branch
    # Until the pull request, every step is committed.
    r = transition(repo, "--claim", "commit", "--write")
    assert r.returncode == 0, r.stderr
    assert last_commit(repo)[0] == "\U0001f527 chore(daw): DISCOVERY → DISCOVERY (DISC-001)"
    head = git(repo, "rev-parse", "HEAD")

    # The pull request is open: the `pr` gate is claimed. From here on the
    # head that CI and the reviewers saw does not move.
    r = transition(repo, "--claim", "pr", "--write")
    assert r.returncode == 0, r.stderr
    assert git(repo, "rev-parse", "HEAD") == head
    assert state_of(repo, "DISC-001")["gates"]["pr"] is True
    r = transition(repo, "--to", "IDLE", "--action", "done: the discovery closed", "--write")
    assert r.returncode == 0, r.stderr
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "rev-parse", branch) == head
    # The closing record is written, in the working tree only.
    assert state_of(repo, "DISC-001")["phase"] == "IDLE"
    assert "daw/tickets/DISC-001/state.json" in git(repo, "status", "--porcelain")
    assert daw_state.resolve(str(repo))[0] == "none"


def test_c9_the_next_ticket_leaves_classify_after_one_closed_past_its_pr(tmp_path, env):
    """DAW's closing write after the pull request stays uncommitted on the old
    branch; the next ticket's branch still opens from origin/<default>."""
    sys.path.insert(0, SCRIPTS)
    import daw_state
    repo = make_repo(tmp_path)
    r = open_discovery(repo, ticket="DISC-001", short="market-research")
    assert r.returncode == 0, r.stderr
    old = "discovery/DISC-001-market-research"
    for args in (("--claim", "commit"), ("--claim", "pr"),
                 ("--to", "IDLE", "--action", "done: the discovery closed")):
        r = transition(repo, *args, "--write")
        assert r.returncode == 0, r.stderr
    head = git(repo, "rev-parse", old)

    r = open_discovery(repo, ticket="DISC-002", short="pricing-research")
    assert r.returncode == 0, r.stderr
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "discovery/DISC-002-pricing-research"
    assert git(repo, "merge-base", "HEAD", "origin/main") == git(repo, "rev-parse", "origin/main")
    assert git(repo, "rev-parse", old) == head
    assert daw_state.resolve(str(repo))[2] == "DISC-002"
    files = last_commit(repo)[1]
    assert all(f.startswith("daw/tickets/DISC-002/") for f in files), files
    assert "daw/tickets/DISC-002/state.json" in files


def test_c6_a_classify_started_on_a_paused_tickets_branch_is_the_state(tmp_path, env):
    """On a paused ticket's branch, a new CLASSIFY is what the hooks judge, and
    it leaves CLASSIFY onto its own branch."""
    sys.path.insert(0, SCRIPTS)
    import daw_state
    repo = make_repo(tmp_path)
    _to_code(repo)
    branch = "fix/FIX-002-typo-log-message"
    r = transition(repo, "--to", "IDLE", "--action", "pause: later", "--write")
    assert r.returncode == 0, r.stderr
    git(repo, "checkout", "-q", branch)
    assert daw_state.resolve(str(repo))[2] == "FIX-002"

    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: another request", "--write")
    assert r.returncode == 0, r.stderr
    assert daw_state.resolve(str(repo))[0] == "classify"
    context_check(repo, "FEAT-009")
    r = transition(repo, "--to", "DEFINE", "--type", "FEAT", "--ticket", "FEAT-009",
                   "--title", "t", "--branch-name", "other-thing", "--action", "classified: x",
                   "--write")
    assert r.returncode == 0, r.stderr
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "feat/FEAT-009-other-thing"
    assert json.loads(git(repo, "show", "%s:daw/tickets/FIX-002/state.json" % branch))[
        "phase"] == "IDLE"


def test_a_refused_daw_commit_leaves_nothing_staged(tmp_path, env):
    repo = make_repo(tmp_path)
    r = open_discovery(repo, ticket="DISC-001", short="market-research")
    assert r.returncode == 0, r.stderr
    before = state_of(repo, "DISC-001")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'refused by the repository' >&2\nexit 1\n")
    hook.chmod(0o755)
    r = transition(repo, "--claim", "commit", "--write")
    assert r.returncode == 2
    assert "refused by the repository" in r.stderr
    assert state_of(repo, "DISC-001") == before
    assert git(repo, "diff", "--cached", "--name-only") == ""
