"""What the tests of #154 (a ticket waits on another) share: local bare
repositories as origins, records pushed to their registry, ticket branches at
a phase, and the fake `gh` and `az` of `fakecli.py`. No network, no model.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

NONE_MERGED = "[]"


def git(cwd, *args, check=True):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def person(tmp_path, monkeypatch):
    """A home with a git identity, and no run and no session in the environment."""
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = Tess T\n\temail = tess@example.test\n[commit]\n"
                   "\tgpgsign = false\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    for name in list(os.environ):
        if name.startswith("DAW_"):
            monkeypatch.delenv(name, raising=False)
    return home


def repo(tmp_path, name, config=None):
    """`<name>.git`, a bare origin, and `<name>`, its clone, side by side with
    the others; `config` is its `.daw/config.yml`, committed."""
    origin = tmp_path / "origins" / (name + ".git")
    origin.parent.mkdir(exist_ok=True)
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    clone = tmp_path / "work" / name
    clone.mkdir(parents=True)
    git(clone, "init", "-q", "-b", "main")
    (clone / "README.md").write_text("# %s\n" % name)
    (clone / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
    if config is not None:
        (clone / ".daw").mkdir()
        (clone / ".daw" / "config.yml").write_text(config)
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "init")
    git(clone, "remote", "add", "origin", str(origin))
    git(clone, "push", "-q", "origin", "main")
    return clone


def record(root, ticket, parts=(("acme/shop", "active"),), by=(), issue=None):
    """A record pushed to the registry of `root`, as DAW writes it."""
    import daw_tickets as dt
    rec = {"id": ticket, "title": "the ticket %s" % ticket,
           "tier": {"FEAT": "FEATURE", "FIX": "FIX", "DISC": "DISCOVERY"}[ticket.split("-")[0]],
           "created-by": "Tess T <tess@example.test>", "created": "2026-01-01T00:00:00Z",
           "parts": [{"repo": r, "depends": [], "status": s} for r, s in parts]}
    if issue:
        rec["issue"] = issue
    if by:
        rec["blocked-by"] = list(by)
    raw(root, ticket, dt.render(rec))


def raw(root, ticket, text):
    """A record file pushed as it is, whatever it holds."""
    import daw_tickets as dt
    remote, ref = dt.registry(str(root))
    tip = dt.ensure(str(root), remote, ref)
    path = "%s/%s.md" % (dt.FOLDER, ticket)
    sha = dt._commit(str(root), tip, {path: text}, "seed %s" % ticket)
    assert dt._push(str(root), remote, sha) is None
    dt.fetch(str(root), remote, ref)


def registry_text(root, ticket):
    """The record as origin has it now, never as this clone fetched it."""
    origin = git(root, "config", "remote.origin.url")
    return git(origin, "show", "daw/tickets:daw/tickets/%s.md" % ticket)


def registry_tip(root):
    return git(git(root, "config", "remote.origin.url"), "rev-parse", "daw/tickets")


def branch(clone, ticket, phase, owner=None, action="moved", name=None):
    """Origin's ticket branch holds the ticket's state at `phase`, reached by
    `action`; the clone keeps no local branch of it."""
    name = name or "feat/%s-work" % ticket
    git(clone, "checkout", "-q", "-B", name, "main")
    folder = clone / "daw" / "tickets" / ticket
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text(json.dumps(
        {"phase": phase, "tier": "FEATURE", "ticket": ticket, "owner": owner,
         "history": [{"timestamp": "2026-01-01T00:00:00Z", "from": "CODE", "to": phase,
                      "action": action}]}, indent=2) + "\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "state of %s" % ticket)
    git(clone, "push", "-q", "-f", "origin", name)
    git(clone, "checkout", "-q", "main")
    git(clone, "branch", "-q", "-D", name)
    return name


def merged(*tickets):
    """What gh lists as merged: one pull request per ticket, from its branch."""
    return json.dumps([{"number": 40 + n, "headRefName": "feat/%s-work" % t, "state": "MERGED"}
                       for n, t in enumerate(tickets)])


def on_forge(cli, prefix, suffix=""):
    """A `git` that says each clone's origin is `<prefix><its name><suffix>`,
    and is the real git for everything else: these origins are local paths,
    which no forge knows."""
    wrapper = os.path.join(cli.bin, "git")
    with open(wrapper, "w") as fh:
        fh.write('#!/bin/sh\ncase "$*" in *"remote get-url origin") '
                 'echo "%s$(basename "$2")%s";; *) exec %s "$@";; esac\n'
                 % (prefix, suffix, cli.real_git))
    os.chmod(wrapper, 0o755)


def module():
    """`daw_blockers`, once it exists: without it a failed assertion that says
    so, never an ImportError."""
    assert os.path.isfile(os.path.join(SCRIPTS, "daw_blockers.py")), \
        "daw/scripts/daw_blockers.py does not exist: nothing says whether a ticket is blocked"
    import daw_blockers
    return daw_blockers


def blocked(root, ticket, **kw):
    return module().blocked(str(root), ticket, **kw)


def daw(root, *args, env=None):
    return subprocess.run([sys.executable, DAW, *args, "--repo", str(root)], capture_output=True,
                          text=True, cwd=str(root), env=dict(os.environ, **(env or {})))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    return person(tmp_path, monkeypatch)
