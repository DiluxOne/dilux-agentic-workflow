"""#106: tickets are born in the registry, `daw new`.

Every test runs on local bare repositories (the registry's remote is a bare
`origin`), a fake forge for gh and az (tests/fakecli.py), and no model. The
record lives at `daw/tickets/<ID>.md` on the branch `daw/tickets`, which
`daw new` writes with git's plumbing and pushes without force.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)

from fakecli import FakeCLI  # noqa: E402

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


def clone(tmp_path, origin, name, id_source=None):
    """A committed clone of `origin`; `id_source` writes `.daw/config.yml`."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    if id_source:
        (repo / ".daw").mkdir()
        (repo / ".daw" / "config.yml").write_text(
            "version: 2\ntickets:\n  id-source: %s\n" % id_source)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    if not git(origin, "rev-parse", "--verify", "--quiet", "refs/heads/main", check=False):
        git(repo, "push", "-q", "origin", "main")
    return repo


def daw_new(repo, *args):
    return subprocess.run([sys.executable, DAW, "new", *args], capture_output=True, text=True,
                          cwd=str(repo))


def records(origin):
    """The record files on the registry branch of `origin`."""
    out = git(origin, "ls-tree", "-r", "--name-only", BRANCH, check=False)
    return sorted(p for p in out.splitlines() if p.endswith(".md") and "README" not in p)


def record_text(origin, ticket):
    return git(origin, "show", "%s:daw/tickets/%s.md" % (BRANCH, ticket))


# ── C1: an empty registry, `counter`: FEAT-001, one part row ─────────────────

def test_c1_counter_on_an_empty_registry_writes_feat_001(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project", id_source="counter")
    head = git(repo, "rev-parse", "HEAD")

    r = daw_new(repo, "--tier", "FEATURE", "--title", "x")
    assert r.returncode == 0, r.stderr
    assert "FEAT-001" in r.stdout

    assert records(origin) == ["daw/tickets/FEAT-001.md"]
    text = record_text(origin, "FEAT-001")
    lines = text.splitlines()
    assert lines[0] == "# FEAT-001: x"
    assert "- Tier: FEATURE" in lines
    assert "- Created by: Tess T <tess@example.test>" in lines
    assert any(l.startswith("- Created: ") for l in lines)
    assert not any(l.startswith("- Issue:") for l in lines)
    assert "| Repo | Depends on | Status |" in lines
    rows = [l for l in lines if l.startswith("| ") and "Repo" not in l]
    assert rows == ["| project | - | active |"]
    # The commit is the person's own, and the checkout was never touched.
    author = git(origin, "log", "-1", "--format=%an <%ae>", BRANCH)
    assert author == "Tess T <tess@example.test>"
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(repo, "status", "--porcelain") == ""
    # The record reads back through the one reader.
    import daw_tickets
    rec = daw_tickets.parse(text, "FEAT-001.md")
    assert rec["id"] == "FEAT-001" and rec["tier"] == "FEATURE"
    assert rec["parts"] == [{"repo": "project", "depends": [], "status": "active"}]
    # The registry is never merged into main.
    assert records_on(origin, "refs/heads/main") == []


def records_on(origin, ref):
    out = git(origin, "ls-tree", "-r", "--name-only", ref, check=False)
    return [p for p in out.splitlines() if p.startswith("daw/tickets/")]


def test_c1_the_next_counter_is_the_highest_plus_one(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")         # no file: counter is the default
    for _ in range(2):
        assert daw_new(repo, "--tier", "FEATURE", "--title", "x").returncode == 0
    r = daw_new(repo, "--tier", "QUICK-FIX", "--title", "a fix")
    assert r.returncode == 0, r.stderr
    r = daw_new(repo, "--tier", "DISCOVERY", "--title", "a question")
    assert r.returncode == 0, r.stderr
    assert records(origin) == ["daw/tickets/DISC-001.md", "daw/tickets/FEAT-001.md",
                               "daw/tickets/FEAT-002.md", "daw/tickets/FIX-001.md"]


def test_c1_the_number_keeps_its_digits_past_999(tmp_path, env):
    import daw_tickets
    assert daw_tickets.next_id("FEAT", []) == "FEAT-001"
    assert daw_tickets.next_id("FEAT", ["FEAT-999.md", "FIX-1200.md"]) == "FEAT-1000"
    assert daw_tickets.next_id("FEAT", ["FEAT-1000.md", "FEAT-7.md"]) == "FEAT-1001"


def test_c1_free_takes_no_id_and_a_bad_title_is_refused(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    r = daw_new(repo, "--tier", "FREE", "--title", "x")
    assert r.returncode != 0 and "FREE" in r.stderr
    for title in ("a | b", "-x", ""):
        r = daw_new(repo, "--tier", "FEATURE", "--title", title)
        assert r.returncode != 0, title
    r = daw_new(repo, "--tier", "FEATURE", "--title", "two\nlines")
    assert r.returncode != 0
    assert records(origin) == []
