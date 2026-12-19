"""#102 C8: a repository that signs its commits with a key that needs a prompt,
and no prompt to show it: the transition stops naming the reason, before
anything is written. DAW never turns signing off.

The signer is a `gpg.program` stub that fails as gpg does when pinentry has no
terminal. No model, no network.
"""
import json
import os
import stat
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from registry_seed import seed  # noqa: E402  (#106: a ticket is born in the registry)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
PINENTRY = "gpg: signing failed: Inappropriate ioctl for device"


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    d = tmp_path / "project"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    (d / "README.md").write_text("# project\n")
    (d / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "init")
    git(d, "remote", "add", "origin", str(origin))
    git(d, "push", "-q", "origin", "main")
    git(d, "fetch", "-q", "origin")
    seed(d, "FEAT-007")
    stub = tmp_path / "gpg-no-tty"
    stub.write_text("#!/bin/sh\necho '%s' >&2\nexit 2\n" % PINENTRY)
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    git(d, "config", "commit.gpgsign", "true")
    git(d, "config", "gpg.program", str(stub))
    git(d, "config", "user.signingkey", "test-signer@example.invalid")
    return d


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo), timeout=120,
                          stdin=subprocess.DEVNULL)


def test_c8_a_signature_that_needs_a_prompt_stops_the_transition_before_any_write(repo):
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr                 # CLASSIFY commits nothing
    classify = repo / ".daw-sessions" / "classify.json"
    before = classify.read_text()
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / "context-check-FEAT-007.md").write_text("Nothing to report.\n")
    head = git(repo, "rev-parse", "HEAD")

    r = transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", "FEAT-007",
                   "--title", "the ticket", "--branch-name", "product-catalog",
                   "--action", "classified", "--write")
    assert r.returncode == 2
    assert "commit.gpgsign" in r.stderr and PINENTRY in r.stderr, r.stderr
    assert "nothing was written" in r.stderr
    # Nothing was written: no branch, no folder, the CLASSIFY file as it was.
    assert classify.read_text() == before
    assert not (repo / "daw").exists()
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "branch", "--list", "feat/*") == ""
    # And signing is still on: DAW never turns it off.
    assert git(repo, "config", "commit.gpgsign") == "true"


def test_c8_on_the_ticket_branch_a_step_stops_too_and_the_state_is_untouched(repo):
    git(repo, "config", "commit.gpgsign", "false")
    assert transition(repo, "--to", "CLASSIFY", "--action", "classify: x",
                      "--write").returncode == 0
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / "context-check-FEAT-007.md").write_text("Nothing to report.\n")
    r = transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", "FEAT-007",
                   "--title", "the ticket", "--branch-name", "product-catalog",
                   "--action", "classified", "--write")
    assert r.returncode == 0, r.stderr
    git(repo, "config", "commit.gpgsign", "true")
    path = repo / "daw" / "tickets" / "FEAT-007" / "state.json"
    before = path.read_text()
    head = git(repo, "rev-parse", "HEAD")
    r = transition(repo, "--to", "IDLE", "--action", "pause: later", "--write")
    assert r.returncode == 2 and PINENTRY in r.stderr, r.stderr
    assert path.read_text() == before
    assert git(repo, "rev-parse", "HEAD") == head


def test_c8_signing_is_never_switched_off_in_the_writer():
    with open(TRANSITION, encoding="utf-8") as fh:
        text = fh.read()
    assert "gpgsign=false" not in text and "--no-gpg-sign" not in text
    assert "--no-verify" not in text
    # …and it asks git to sign, as the repository's config says, to find out.
    assert '"commit-tree", "-S"' in text
