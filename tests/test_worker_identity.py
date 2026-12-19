"""#111: the worker's own identity, each rule called directly.

`daw run` (#112) and `daw worker` (#113) are not here yet: each criterion
calls the piece they will call (`daw/scripts/daw_worker.py`). Every test runs
against a local bare repository and fake `gh`/`az` (`tests/fakecli.py`); no
forge, no network, no model.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import daw_worker  # noqa: E402
from fakecli import FakeCLI  # noqa: E402

WORKER = {"name": "DAW Worker", "email": "daw-worker@example.org"}
PERSON = ("Ana Person", "ana@example.org")
TOKEN = "ghp_fakeTOKENvalue0123456789abcdef"
AZ_TOKEN = "azpat-fake-0123456789"


def git(cwd, *args, env=None, check=True):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    if check:
        assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = %s\n\temail = %s\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n" % PERSON)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    for var in ("CLAUDE_PROJECT_DIR", "DAW_GITHUB_TOKEN", "DAW_AZURE_TOKEN", "GH_TOKEN",
                "GITHUB_TOKEN", "AZURE_DEVOPS_EXT_PAT", "DAW_ISOLATED", "GIT_AUTHOR_NAME",
                "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(var, raising=False)
    return home


def write_config(repo, body):
    (repo / ".daw").mkdir(exist_ok=True)
    (repo / ".daw" / "config.yml").write_text("version: 2\n" + body)


def worker_config(repo, extra=""):
    write_config(repo, "worker:\n  identity:\n    name: %s\n    email: %s\n    github: daw-bot\n%s"
                 % (WORKER["name"], WORKER["email"], extra))


def make_repo(tmp_path):
    """A bare origin with `main`, and a clone of it."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "repo"
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    (repo / "README.md").write_text("# project\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    return origin, repo


def journal(repo, ticket):
    path = repo / "daw" / "tickets" / ticket / "journal.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# ── C1: the worker's commits carry its identity; the approver is journalled ──

def test_c1_a_worker_commit_and_push_carry_the_worker_identity(tmp_path, home, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch).git().add("gh")
    origin, repo = make_repo(tmp_path)
    worker_config(repo)
    found, why = daw_worker.identity(str(repo))
    assert why is None and found["name"] == WORKER["name"], why
    env = daw_worker.git_env(found)

    folder = repo / "daw" / "tickets" / "FEAT-007"
    folder.mkdir(parents=True)
    (folder / "state.json").write_text("{}\n")
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-q", "-m", "daw: FEAT-007 PLAN -> CODE", env=env)
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/feat/FEAT-007-x", env=env)
    assert any("push" in argv for argv in fake.calls("git")), "the push went through git"

    who = git(origin, "log", "-1", "--format=%an|%ae|%cn|%ce", "refs/heads/feat/FEAT-007-x")
    assert who == "%s|%s|%s|%s" % (WORKER["name"], WORKER["email"],
                                   WORKER["name"], WORKER["email"])

    assert daw_worker.record_approval(str(repo), "FEAT-007", "ana (Ana Person)", "PLAN -> CODE")
    approvals = [e for e in journal(repo, "FEAT-007") if e.get("record") == "approval"]
    assert approvals and approvals[-1]["by"] == "ana (Ana Person)"
    assert approvals[-1]["step"] == "PLAN -> CODE"
    assert WORKER["name"] not in approvals[-1]["by"]


def test_c1_git_env_leaves_the_base_untouched():
    base = {"PATH": "/bin"}
    env = daw_worker.git_env(WORKER, base)
    assert base == {"PATH": "/bin"}
    assert env["GIT_COMMITTER_EMAIL"] == WORKER["email"]
    assert env["GIT_AUTHOR_EMAIL"] == WORKER["email"]


# ── C2: no worker.identity, no worker ─────────────────────────────────────────

def test_c2_a_worker_without_identity_refuses_naming_the_key(tmp_path, home):
    _, repo = make_repo(tmp_path)
    ok, why = daw_worker.may_start(str(repo))
    assert ok is False
    assert "worker.identity" in why

    write_config(repo, "forge: github\n")
    ok, why = daw_worker.may_start(str(repo))
    assert ok is False and "worker.identity" in why


def test_c2_an_identity_without_email_refuses(tmp_path, home):
    _, repo = make_repo(tmp_path)
    write_config(repo, "worker:\n  identity:\n    name: DAW Worker\n    email: \"\"\n")
    ok, why = daw_worker.may_start(str(repo))
    assert ok is False and "worker.identity.email" in why


def test_c2_an_invalid_config_refuses_with_a_sentence(tmp_path, home):
    _, repo = make_repo(tmp_path)
    write_config(repo, "worker:\n  identity:\n    name: DAW Worker\n")
    ok, why = daw_worker.may_start(str(repo))
    assert ok is False and "worker.identity" in why


def test_c2_a_worker_with_its_identity_may_start(tmp_path, home):
    _, repo = make_repo(tmp_path)
    worker_config(repo)
    assert daw_worker.may_start(str(repo)) == (True, None)


def test_c2_a_repository_level_cannot_set_the_identity(tmp_path, home):
    """`fixed`: only the organization says who the worker is."""
    import daw_config
    ws = tmp_path / "ws"
    ws.mkdir()
    write_config(ws, "forge: github\n")
    _, repo = make_repo(tmp_path)
    worker_config(repo)
    with pytest.raises(daw_config.Invalid) as err:
        daw_config.resolve(daw_config.levels_for(str(repo), workspace=str(ws)))
    assert "`worker`" in str(err.value) and "organization" in str(err.value)
