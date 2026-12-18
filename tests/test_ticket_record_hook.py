"""#106 C7: the agent never writes a ticket record, nor the registry branch.

A record, `daw/tickets/<ID>.md`, is written by `daw new` and nothing else. The
pre hook refuses a Write or Edit of one (naming `daw new`), and the shell
spellings that write the registry branch `daw/tickets` directly: a push to
it, a checkout, switch or worktree of it, `git branch -f`/`-D` of it, and
`git update-ref` of it or of the remote-tracking ref the gate reads. No model,
no network.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
sys.path.insert(0, HERE)

from test_state_hooks import ADAPTERS, SHELL_HOOKS, _hook_env, env, git, make_repo, run_hook  # noqa: E402,F401

RECORD = "daw/tickets/FEAT-001.md"


@pytest.fixture()
def repo(tmp_path, env):  # noqa: F811
    return make_repo(tmp_path)


def _event(tool, path, **extra):
    tool_input = dict(extra, file_path=path)
    return json.dumps({"tool_name": tool, "session_id": "s-1", "tool_input": tool_input})


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_c7_a_write_of_a_ticket_record_is_refused_by_every_pre_hook(adapter, repo):
    code, out = run_hook(adapter, repo, _event("Write", RECORD, content="# FEAT-001: x\n"))
    assert code == 2, out
    if adapter != "opencode":                 # its plugin shows a sentence of its own
        assert "daw new" in out and RECORD in out, out


def test_c7_an_edit_of_a_ticket_record_is_refused(repo):
    code, out = run_hook("claude", repo, _event("Edit", RECORD, old_string="active",
                                                new_string="done"))
    assert code == 2 and "daw new" in out, out
    # A ticket's state folder keeps its own sentence (#102).
    code, out = run_hook("claude", repo, _event("Write", "daw/tickets/FEAT-001/state.json",
                                                content="{}\n"))
    assert code == 2 and "transition.py" in out, out


def _shell(repo, command):
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    r = subprocess.run(["bash", os.path.join(ROOT, "adapters/claude/hooks/confirm-commit.sh")],
                       input=event, capture_output=True, text=True, cwd=str(repo),
                       env=_hook_env(repo))
    return r.returncode, r.stdout + r.stderr


@pytest.mark.parametrize("command", [
    "git push origin HEAD:daw/tickets",
    "git push origin daw/tickets",
    "git push --force origin +abc123:refs/heads/daw/tickets",
    "git push origin --delete daw/tickets",
    "git checkout daw/tickets",
    "git checkout -b daw/tickets origin/daw/tickets",
    "git switch daw/tickets",
    "git worktree add ../registry daw/tickets",
    "git worktree add ../registry origin/daw/tickets",
    "git branch -f daw/tickets HEAD",
    "git branch -D daw/tickets",
    "git update-ref refs/heads/daw/tickets HEAD",
    "git update-ref refs/remotes/origin/daw/tickets HEAD",
    "git fetch . HEAD:refs/remotes/origin/daw/tickets",
    # git's shorthand spellings of the same refs (#136's review).
    "git fetch . HEAD:remotes/origin/daw/tickets",
    "git update-ref remotes/origin/daw/tickets HEAD",
    "git push origin HEAD:heads/daw/tickets",
    # A quote before the ref is the same ref (#136's review).
    'git push origin "daw/tickets"',
    "git checkout 'daw/tickets'",
    'git branch -D "daw/tickets"',
    'git update-ref "refs/heads/daw/tickets" HEAD',
    "echo '# FEAT-001: x' > daw/tickets/FEAT-001.md",
])
def test_c7_a_shell_write_of_the_registry_is_refused(command, repo):
    code, out = _shell(repo, command)
    assert code == 2, (command, out)
    assert "daw/tickets" in out, out


@pytest.mark.parametrize("command", [
    "git fetch origin",
    "git log origin/daw/tickets",
    "git show origin/daw/tickets:daw/tickets/FEAT-001.md",
    "git push origin feat/FEAT-001-product-catalog",
    "git checkout -b feat/FEAT-001-product-catalog",
    "python3 .daw/scripts/daw.py new --tier FEATURE --title x",
])
def test_c7_reading_the_registry_and_daw_new_stay_allowed(command, repo):
    code, out = _shell(repo, command)
    assert code == 0, (command, out)


def test_c7_every_pre_hook_refuses_a_push_to_the_registry(repo):
    command = "git push origin HEAD:daw/tickets"
    code, out = run_hook("copilot", repo, json.dumps(
        {"toolName": "bash", "toolArgs": json.dumps({"command": command})}))
    assert code == 2 and "daw new" in out, out
