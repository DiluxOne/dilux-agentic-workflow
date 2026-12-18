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
    return repo


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def context_check(repo, ticket):
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % ticket)).write_text("Nothing to report.\n")


def open_ticket(repo, ticket="FEAT-007", short="product-catalog", tier="FEATURE", to="DEFINE",
                action="classified: a feature"):
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    assert (repo / ".daw-sessions" / "classify.json").is_file()
    context_check(repo, ticket)
    return transition(repo, "--to", to, "--tier", tier, "--ticket", ticket,
                      "--title", "the ticket", "--branch-name", short,
                      "--action", action, "--write")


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
    assert files == ["daw/tickets/FEAT-007/state.json"]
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
        assert files == ["daw/tickets/%s/state.json" % ticket]
        log = git(repo, "log", "--format=%s", "origin/main..HEAD").splitlines()
        assert all(ticket in line and other not in line for line in log), log
        assert not (repo / "daw" / "tickets" / other).exists()
        state = state_of(repo, ticket)
        assert {e["ticket"] for e in state["history"]} == {ticket}
        assert [e["to"] for e in state["history"]] == ["CLASSIFY", "FREE", "IDLE"]
    # Each worktree resolves its own: both closed, so both are IDLE now.
    assert daw_state.resolve(str(first))[0] == "none"
    assert daw_state.resolve(str(second))[0] == "none"
