"""#248: git cleans nothing up by itself in a repository a test makes.

A commit or a push starts `git maintenance` behind it, which removes files of
`.git` while the test copies, compares or deletes them. `tests/conftest.py`
turns it off for every test and every process a test starts, in two places: the
environment, and the configuration every new repository is born with, for the
git that runs without that environment (the receiving side of a push). These
read git's own trace of the commands it ran.
"""
import os
import subprocess
import sys

import pytest

import conftest
import live

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "daw", "scripts")
sys.path.insert(0, SCRIPTS)
from test_ticket_push import (BRANCH, clone, env, make_origin,  # noqa: E402,F401
                              open_ticket)

OFF = {"maintenance.auto": "false", "gc.auto": "0"}
# What a control turns on again, to show that the trace would say so. It ends
# before the command does, so nothing of it is left running.
ON = {"maintenance.auto": "true", "gc.auto": "1"}
HERE = {"maintenance.autoDetach": "false", "gc.autoDetach": "false"}


def git(cwd, *args, check=True):
    # A bare one is named outright: `safe.bareRepository = explicit` finds no other.
    where = ["--git-dir", str(cwd)] if str(cwd).endswith(".git") else ["-C", str(cwd)]
    r = subprocess.run(["git", *where, *args], capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def settings(cwd, *where):
    """The two keys as git reads them in `cwd`: "" for one that is not set."""
    return {key: git(cwd, "config", *where, "--get", key, check=False) for key in OFF}


@pytest.fixture(autouse=True)
def person(monkeypatch):
    """Who commits here, with no configuration of the machine needed."""
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv("GIT_%s_NAME" % who, "t")
        monkeypatch.setenv("GIT_%s_EMAIL" % who, "t@t")


@pytest.fixture()
def trace(tmp_path, monkeypatch):
    """`trace()`: the command of each git that ran since the test began, the
    ones another git started too, by its own account."""
    path = tmp_path / "trace.jsonl"
    monkeypatch.setenv("GIT_TRACE2_EVENT", str(path))
    return lambda: {e["name"] for e in live.records(path) if e["event"] == "cmd_name"}


CLEANING = {"maintenance", "gc"}


def commit(repo, *options):
    git(repo, *options, "commit", "-q", "--allow-empty", "-m", "one more")


def pushed(tmp_path):
    """A repository with a commit, pushed to a bare one beside it: both."""
    origin, repo = tmp_path / "origin.git", tmp_path / "repo"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(tmp_path, "init", "-q", str(repo))
    commit(repo)
    git(repo, "push", "-q", str(origin), "HEAD:refs/heads/main")
    return origin, repo


# ── C1: a repository a test makes, and commits in ───────────────────────────

def test_c1_a_commit_and_a_push_start_no_maintenance(tmp_path, trace):
    origin, repo = pushed(tmp_path)
    assert {"commit", "push", "receive-pack"} <= trace()
    assert not trace() & CLEANING
    assert settings(repo) == settings(origin) == OFF


def test_c1_the_trace_shows_a_maintenance_that_does_start(tmp_path, trace):
    """The control: with both keys on, the same commit starts it and the trace says so."""
    git(tmp_path, "init", "-q", "repo")
    commit(tmp_path / "repo", *(word for key, value in {**ON, **HERE}.items()
                                for word in ("-c", "%s=%s" % (key, value))))
    assert "maintenance" in trace()


@pytest.mark.parametrize("key", sorted(OFF))
def test_c1_the_environment_turns_each_key_off_where_there_is_no_repository(key, tmp_path):
    assert settings(tmp_path)[key] == OFF[key]


@pytest.mark.parametrize("key", sorted(OFF))
def test_c1_every_new_repository_says_each_key_itself(key, tmp_path):
    """For the git that runs without the environment of the test."""
    origin, repo = pushed(tmp_path)
    git(tmp_path, "clone", "-q", str(origin), "clone")
    for where in (origin, repo, tmp_path / "clone"):
        assert settings(where, "--local")[key] == OFF[key], where


def test_c1_what_the_machine_already_passes_to_git_is_kept_and_the_two_keys_win():
    given = {conftest.COUNT: "2", conftest.KEY % 0: "user.name", conftest.VALUE % 0: "machine",
             conftest.KEY % 1: "gc.auto", conftest.VALUE % 1: "0", "PATH": "/bin"}
    got = conftest.variables(given)
    assert got.pop(conftest.COUNT) == "4" and "PATH" not in got
    pairs = [(got.pop(conftest.KEY % n), got.pop(conftest.VALUE % n)) for n in range(4)]
    assert pairs == [("user.name", "machine"), ("gc.auto", "0"), *conftest.OFF] and not got


# ── C2: whatever file git reads its configuration from ──────────────────────

@pytest.mark.parametrize("file", ["another", os.devnull, "", None])
def test_c2_another_global_configuration_turns_nothing_on(file, tmp_path, monkeypatch, trace):
    """Another file, here one that asks for both; an empty one; and none at all."""
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    if file is None:
        monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
    else:
        if file == "another":
            file = str(tmp_path / "gitconfig")
            for key, value in ON.items():
                git(tmp_path, "config", "--file", file, key, value)
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", file)
    origin, repo = pushed(tmp_path)
    assert {"commit", "push", "receive-pack"} <= trace()
    assert not trace() & CLEANING
    assert settings(tmp_path) == settings(repo) == settings(origin) == OFF


# ── C3: a script of DAW, a process of its own that runs git ─────────────────

def test_c3_a_script_that_commits_and_pushes_starts_no_maintenance(tmp_path, env, trace):
    """`transition.py`: it commits the ticket's folder and pushes it."""
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "a")
    before = git(origin, "for-each-ref", "refs/heads/" + BRANCH)
    open_ticket(repo)
    assert not before and git(origin, "for-each-ref", "refs/heads/" + BRANCH)
    assert "receive-pack" in trace() and not trace() & CLEANING
    assert settings(repo) == settings(origin) == OFF


def test_c3_a_script_that_drops_every_variable_of_git_finds_both_keys_off(tmp_path):
    """`check_facts.py` runs git with none of the test's variables."""
    import check_facts
    git(tmp_path, "init", "-q", "repo")
    assert not any(name in check_facts.git_env() for name in conftest.SHARED)
    for key, value in OFF.items():
        got = check_facts.git(str(tmp_path / "repo"), ["config", "--get", key])
        assert got.decode().strip() == value
