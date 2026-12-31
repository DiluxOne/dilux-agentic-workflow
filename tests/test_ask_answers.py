"""#236 C2: a "no" git can say is an answer, and nothing that asks changes for it.

Real git, in the four places the PRD names: a folder that is not a repository,
a repository with no remote, a detached HEAD, and a file that is not in the
commit. The first half asks `ask.py`; the second, the scripts, which do there
what they did before there was an `ask.py`.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "daw", "scripts")
sys.path.insert(0, HERE)
sys.path.insert(0, SCRIPTS)
import ask  # noqa: E402
import check_facts  # noqa: E402
import daw_blockers  # noqa: E402
import daw_coverage  # noqa: E402
import daw_lease  # noqa: E402
import daw_list  # noqa: E402
import daw_receipt  # noqa: E402
import daw_state  # noqa: E402
import daw_tickets  # noqa: E402
import daw_workspace  # noqa: E402
import forge  # noqa: E402
import ticket_worktree  # noqa: E402

TICKET = "FEAT-001"


def script(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_236",
                                                  os.path.join(SCRIPTS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vt = script("validate-transition")
gate = script("hook-gate")
boot = script("session-boot")


def git(root, *args):
    r = subprocess.run(["git", "-C", str(root), "-c", "user.name=T", "-c", "user.email=t@t",
                        *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture(autouse=True)
def alone(tmp_path, monkeypatch):
    """No config of the machine, and no pull request's branch from outside."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in (daw_state.DETACHED_BRANCH_ENV, "DAW_RUN_TICKET", "CLAUDE_PROJECT_DIR"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def plain(tmp_path):
    (tmp_path / "plain").mkdir()
    return str(tmp_path / "plain")


@pytest.fixture
def repo(tmp_path):
    """One commit on `main`, no remote."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("one\r\ntwo\n")
    git(root, "add", "a.txt")
    git(root, "commit", "-q", "-m", "first")
    return str(root)


@pytest.fixture
def detached(repo):
    git(repo, "checkout", "-q", "--detach")
    return repo


@pytest.fixture
def empty(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main", "empty")
    return str(tmp_path / "empty")


# ── What `ask.py` says of the four ───────────────────────────────────────────

def test_c2_a_folder_that_is_not_a_repository_is_an_answer(plain):
    got = ask.git(plain, "status", "--porcelain")
    assert got.asked and not got.yes and got.out == ""
    assert ask.toplevel(plain) is ask.branch(plain) is ask.remote_url(plain) is None
    assert ask.head(plain) is ask.file_at(plain, "HEAD", "a.txt") is None
    assert ask.default_branch(plain) is None


def test_c2_an_act_there_is_not(plain):
    assert not ask.git(plain, "add", "-A", act=True).asked


def test_c2_no_remote_a_detached_head_and_no_file_are_answers(repo):
    assert ask.remote_url(repo) is ask.default_branch(repo) is None
    assert ask.branch(repo) == "main" and ask.toplevel(repo) == os.path.realpath(repo)
    assert ask.file_at(repo, "HEAD", "a.txt") == "one\ntwo\n"
    assert ask.file_at(repo, "HEAD", "a.txt", raw=True) == b"one\r\ntwo\n"
    assert ask.file_at(repo, "HEAD", "b.txt") is None
    with open(os.path.join(repo, "b.txt"), "w") as fh:
        fh.write("on disk only")
    assert ask.file_at(repo, "HEAD", "b.txt") is None
    assert ask.file_at(repo, "refs/remotes/origin/x", "a.txt") is None
    assert ask.commit(repo, "refs/heads/none") is None
    tip = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "--detach")
    assert ask.branch(repo) is None and ask.head(repo) == tip


def test_c2_a_repository_with_no_commit_yet_is_an_answer(empty):
    assert ask.head(empty) is None and ask.file_at(empty, "HEAD", "a.txt") is None
    assert ask.branch(empty) == "main"


def test_c2_the_remote_and_its_default_branch_are_named(repo):
    git(repo, "remote", "add", "origin", "https://example.org/a/b.git")
    git(repo, "update-ref", "refs/remotes/origin/release/1", "HEAD")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/release/1")
    assert ask.remote_url(repo) == "https://example.org/a/b.git"
    assert ask.default_branch(repo) == "release/1"


def _no_head(root):
    os.unlink(os.path.join(root, ".git", "HEAD"))


def _no_objects(root):
    shutil.rmtree(os.path.join(root, ".git", "objects"))
    os.mkdir(os.path.join(root, ".git", "objects"))


def test_c2_a_broken_repository_is_not_one_that_is_not_there(repo):
    os.mkdir(os.path.join(repo, "sub"))
    _no_head(repo)
    for where in (repo, os.path.join(repo, "sub")):
        for question in (ask.toplevel, ask.branch, ask.remote_url, ask.head):
            with pytest.raises(ask.CouldNotAsk, match="not a git repository"):
                question(where)


def test_c2_a_commit_git_cannot_read_is_not_a_file_that_is_not_there(repo):
    _no_objects(repo)
    for rev in ("HEAD", "1" * 40):
        with pytest.raises(ask.CouldNotAsk, match="git ls-tree"):
            ask.file_at(repo, rev, "a.txt")
    with pytest.raises(ask.CouldNotAsk):
        ask.git(repo, "status", "--porcelain").out


# ── What the scripts do there, as before ─────────────────────────────────────

def test_c2_outside_a_repository_each_script_does_what_it_did(plain):
    os.makedirs(os.path.join(plain, "daw", "tickets", TICKET))
    state = {"ticket": TICKET, "tier": "QUICK-FIX", "phase": "CODE"}
    assert daw_state.current_branch(plain) is None
    assert daw_state.resolve(plain) == ("none", None, None)
    assert daw_workspace.agents_text(plain) == "" and not daw_workspace.holds_map(plain)
    assert daw_workspace.find(plain) == daw_workspace.NO_FAMILY
    assert not daw_lease.has_origin(plain) and "no remote `origin`" in daw_lease.no_origin(plain)
    assert forge.resolve(plain) is forge.slug_of(plain) is None
    assert boot.awaiting_review(plain) == []
    assert gate.staged_ticket_folder_altered(plain) is None
    assert vt._commit_evidence_missing(plain, state) is None
    assert vt._pr_evidence_missing(plain, state) is None
    assert vt._branch_insertions(plain) is None
    assert vt.source_changed_in_no_source_phase(plain, "PLAN") is None
    assert daw_coverage.merge_base(plain)[0] is None
    assert ticket_worktree._toplevel(plain) is None
    assert check_facts.read_head(plain) == (None, "--checkout is not a git work tree")
    assert daw_tickets.load(plain, TICKET) is None
    assert daw_receipt.author(plain) == "unknown"
    assert daw_blockers.blocked(plain, TICKET)["state"] == daw_blockers.CLEAR


def test_c2_with_no_remote_each_script_does_what_it_did(repo, tmp_path):
    state = {"ticket": TICKET, "tier": "FEATURE"}
    assert not daw_lease.has_origin(repo) and daw_lease.push(repo, "feat/x", "sha") is None
    assert forge.resolve(repo) is None and boot.awaiting_review(repo) == []
    assert vt._pr_evidence_missing(repo, state) is None
    assert daw_tickets.registry(repo)[0] == "origin" and daw_tickets.repo_name(repo) == "repo"
    assert daw_blockers.blocked(repo, TICKET)["state"] == daw_blockers.CLEAR
    other = tmp_path / "asker"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    assert daw_list.clone_of(str(other), "repo") == (
        None, "the clone of repo at %s has no remote `origin`" % repo)
    assert daw_list.clone_of(str(other), "gone")[1].startswith("there is no clone of gone at ")


def test_c2_on_a_detached_head_each_script_does_what_it_did(detached, monkeypatch):
    git(detached, "remote", "add", "origin", os.path.join(detached, "nowhere"))
    assert daw_state.current_branch(detached) is None
    assert vt._pr_evidence_missing(detached, {"ticket": TICKET}) is None
    assert vt._branch_insertions(detached) is None
    monkeypatch.setenv(daw_state.DETACHED_BRANCH_ENV, "feat/feat-001-x")
    assert daw_state.current_branch(detached) == "feat/feat-001-x"


def test_c2_for_a_file_that_is_not_in_the_commit_each_script_does_what_it_did(repo):
    folder = os.path.join(repo, "daw", "tickets", TICKET)
    os.makedirs(folder)
    path = os.path.join(folder, "state.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"ticket": TICKET, "phase": "CODE", "owner": {"session": "s"}}, fh)
    assert daw_lease.state_at(repo, "HEAD", TICKET) is None
    assert daw_lease.owner_at(repo, "HEAD", TICKET) is None
    assert vt._journal_prefix_rewritten(path) is None
    assert daw_workspace.agents_text(repo) == "" and not daw_workspace.holds_map(repo)
    assert daw_coverage.base_floor(repo, git(repo, "rev-parse", "HEAD")) is None
    git(repo, "update-ref", "refs/remotes/origin/daw/tickets", "HEAD")
    assert daw_tickets.load(repo, TICKET) is None
    assert daw_lease.state_at(repo, "refs/heads/none", TICKET) is None
