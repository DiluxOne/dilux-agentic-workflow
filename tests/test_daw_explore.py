"""#160: `/daw-explore` takes the place of the DISCOVERY tier.

Every test runs on local bare repositories (the registry's remote is a bare
`origin`), with no network and no model. The skill's rules are enforced by
`daw explore` (`daw/scripts/daw_explore.py`): it keeps its proposal in
`.daw-work/explore/`, which is gitignored, and creates a ticket only through
`daw_tickets.new`, with its notes in the record's own commit.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")
sys.path.insert(0, SCRIPTS)

BRANCH = "refs/heads/daw/tickets"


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
    cfg.write_text("[user]\n\tname = Tess T\n\temail = tess@example.test\n[commit]\n"
                   "\tgpgsign = false\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return home


def make_origin(tmp_path, name="project"):
    origin = tmp_path / (name + ".git")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    return origin


def clone(tmp_path, origin, name):
    """A committed clone of `origin` that ignores DAW's runtime, as `daw init` writes it."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    (repo / ".gitignore").write_text(".daw-state.json\n.daw-sessions/\n.daw-work/\n"
                                     ".daw-journal.jsonl\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    if not git(origin, "rev-parse", "--verify", "--quiet", "refs/heads/main", check=False):
        git(repo, "push", "-q", "origin", "main")
    else:
        git(repo, "fetch", "-q", "origin")
    return repo


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True,
                          cwd=str(repo))


def entry(title, tier="FEATURE", **kw):
    e = {"title": title, "tier": tier, "for": "people who %s" % title,
         "decided": ["it is small"], "open": ["how big the first cut is"],
         "waits-for": ["nothing"]}
    e.update(kw)
    return e


def propose(tmp_path, repo, entries):
    path = tmp_path / "proposal.json"
    path.write_text(json.dumps({"tickets": entries}))
    return daw(repo, "explore", "propose", "--file", str(path))


def snapshot(repo):
    """What a run must leave as it found: branches, HEAD, status, DAW's state."""
    return {
        "head": git(repo, "rev-parse", "HEAD"),
        "branches": git(repo, "for-each-ref", "--format=%(refname)", "refs/heads"),
        "status": git(repo, "status", "--porcelain", "--untracked-files=all"),
        "tickets_dir": os.path.isdir(os.path.join(str(repo), "daw", "tickets")),
        "state": [p for p in (".daw-state.json", ".daw-sessions/classify.json")
                  if os.path.exists(os.path.join(str(repo), p))],
    }


def records(origin):
    out = git(origin, "ls-tree", "-r", "--name-only", BRANCH, check=False)
    return sorted(p for p in out.splitlines() if p.endswith(".md") and "README" not in p)


# ── C1: nothing approved leaves nothing behind ───────────────────────────────

@pytest.mark.parametrize("ending", [("explore", "end"), ("explore", "approve")])
def test_c1_nothing_approved_leaves_no_ticket_branch_state_or_change(tmp_path, env, ending):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    before = snapshot(repo)

    r = propose(tmp_path, repo, [entry("export the report"), entry("a faster search", "FIX")])
    assert r.returncode == 0, r.stderr
    assert "1." in r.stdout and "export the report" in r.stdout
    assert "2." in r.stdout and "a faster search" in r.stdout
    assert os.path.isfile(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))

    r = daw(repo, *ending)
    assert r.returncode == 0, r.stderr
    assert not os.path.exists(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))

    assert snapshot(repo) == before
    assert git(origin, "for-each-ref", "--format=%(refname)") == "refs/heads/main"
    assert records(origin) == []


def test_c1_a_broken_proposal_is_refused_and_creates_nothing(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    before = snapshot(repo)
    bad = entry("x")
    del bad["waits-for"]
    r = propose(tmp_path, repo, [bad])
    assert r.returncode == 2 and "waits-for" in r.stderr
    r = propose(tmp_path, repo, [entry("x", "DISCOVERY")])
    assert r.returncode == 2 and "FEATURE, FIX or QUICK-FIX" in r.stderr
    r = propose(tmp_path, repo, [entry("-rf a flag")])
    assert r.returncode == 2 and "title" in r.stderr
    assert not os.path.exists(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))
    assert snapshot(repo) == before
    assert records(origin) == []
