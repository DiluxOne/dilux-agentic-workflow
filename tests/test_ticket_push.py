"""#104: every folder commit DAW makes is pushed to origin, without force.

Each test runs against a local bare repository standing in for origin and,
where two machines matter, two clones of it. `transition.py` runs as the model
runs it. No model, no network.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")

sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from registry_seed import seed  # noqa: E402  (#106: a ticket is born in the registry)
BRANCH = "feat/FEAT-007-product-catalog"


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


def make_origin(tmp_path):
    """A bare origin with `main`, and the first clone."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "main")
    (seed / "README.md").write_text("# project\n")
    (seed / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "init")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    return origin


def clone(tmp_path, origin, name):
    path = tmp_path / name
    git(tmp_path, "clone", "-q", str(origin), str(path))
    return path


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def born(repo, ticket):
    """The ticket's record on origin's registry branch, as `daw new` leaves it
    (#106): seeded once, so a second clone opening the same ticket finds it."""
    import daw_tickets
    remote, ref = daw_tickets.registry(str(repo))
    daw_tickets.fetch(str(repo), remote, ref)
    there = subprocess.run(["git", "-C", str(repo), "cat-file", "-e",
                            "%s:%s/%s.md" % (ref, daw_tickets.FOLDER, ticket)],
                           capture_output=True)
    if there.returncode != 0:
        seed(repo, ticket)


def open_ticket(repo, ticket="FEAT-007", short="product-catalog"):
    born(repo, ticket)
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % ticket)).write_text("Nothing to report.\n")
    r = transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", ticket,
                   "--title", "the ticket", "--branch-name", short,
                   "--action", "classified: a feature", "--write")
    assert r.returncode == 0, r.stderr
    return r


def _proof():
    """The walk to PLAN the #103 suite already carries, read rather than copied."""
    spec = importlib.util.spec_from_file_location(
        "ticket_proof_walk", os.path.join(ROOT, "tests", "test_ticket_proof.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def origin_tip(origin, branch=BRANCH):
    return git(origin, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch, check=False)


# ── C1: the folder commit is on origin's ticket branch ───────────────────────

def test_c1_a_transition_from_define_to_plan_lands_its_commit_on_origin(tmp_path, env):
    proof = _proof()
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "a")
    born(repo, proof.TICKET)
    proof.to_plan(repo)
    branch = proof.BRANCH
    head = git(repo, "rev-parse", "HEAD")
    assert git(repo, "log", "-1", "--format=%s") == (
        "\U0001f527 chore(daw): DEFINE \u2192 PLAN (%s)" % proof.TICKET)
    assert origin_tip(origin, branch) == head
    on_origin = json.loads(git(origin, "show", "%s:daw/tickets/%s/state.json"
                               % (branch, proof.TICKET)))
    assert on_origin["phase"] == "PLAN"
    # Pushed, never forced: origin's branch is the local one, commit for commit.
    assert git(origin, "rev-list", "--count", branch) == git(repo, "rev-list", "--count", "HEAD")


def test_c1_the_push_never_forces(tmp_path, env):
    sys.path.insert(0, SCRIPTS)
    import daw_lease
    argv = daw_lease.push_argv("feat/FEAT-007-x")
    assert argv[:2] == ["push", "origin"]
    assert not any(a in ("-f", "--force", "--force-with-lease") or a.startswith("+")
                   or a.startswith("--force") for a in argv), argv
    assert argv[-1] == "HEAD:refs/heads/feat/FEAT-007-x"


def test_c1_a_repository_with_no_origin_does_not_push_and_says_so(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "a")
    open_ticket(repo)
    git(repo, "remote", "remove", "origin")
    head = git(repo, "rev-parse", "HEAD")
    r = transition(repo, "--to", "IDLE", "--action", "pause: later", "--write")
    assert r.returncode == 0, r.stderr
    assert "no remote `origin`" in r.stderr
    assert git(repo, "rev-parse", BRANCH) != head          # committed, locally


# ── C7: a push origin rejects stops the transition, the folder unchanged ─────

def snapshot(repo):
    folder = repo / "daw" / "tickets" / "FEAT-007"
    return {str(p.relative_to(repo)): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file()}


def test_c7_a_rejected_push_stops_with_the_reason_and_the_folder_unchanged(tmp_path, env):
    origin = make_origin(tmp_path)
    a = clone(tmp_path, origin, "a")
    open_ticket(a)
    # Another machine moves origin's ticket branch.
    b = clone(tmp_path, origin, "b")
    git(b, "checkout", "-q", "-b", BRANCH, "origin/" + BRANCH)
    (b / "notes.md").write_text("from b\n")
    git(b, "add", "notes.md")
    git(b, "-c", "user.name=Bea", "-c", "user.email=bea@b", "commit", "-q", "-m",
        "docs: notes from the other machine")
    git(b, "push", "-q", "origin", BRANCH)
    moved = git(b, "rev-parse", "HEAD")

    before = snapshot(a)
    head = git(a, "rev-parse", "HEAD")
    r = transition(a, "--to", "IDLE", "--action", "pause: later", "--write")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "the push to origin was rejected" in r.stderr, r.stderr
    assert "origin's %s moved to %s" % (BRANCH, moved[:12]) in r.stderr, r.stderr
    assert '"docs: notes from the other machine", by Bea <bea@b>' in r.stderr, r.stderr
    assert "nothing was retried" in r.stderr
    # Nothing of the step is left: the commit, the folder, the index, the checkout.
    assert git(a, "rev-parse", "HEAD") == head
    assert git(a, "symbolic-ref", "--short", "HEAD") == BRANCH
    assert snapshot(a) == before
    assert git(a, "status", "--porcelain", "--", "daw/") == ""
    assert origin_tip(origin) == moved
    assert r.stdout == ""


def test_c7_a_failed_push_that_landed_is_not_a_rejection(tmp_path, env):
    """The exit status says the push failed; origin says it landed: the
    transition stands (a post-receive hook that fails, say)."""
    origin = make_origin(tmp_path)
    a = clone(tmp_path, origin, "a")
    open_ticket(a)
    hook = a / ".git" / "hooks" / "pre-push"
    # Lands the push itself, then reports failure: origin has the commit.
    hook.write_text("#!/bin/sh\nunset $(git rev-parse --local-env-vars)\n"
                    "[ -f '%(m)s' ] && exit 0\ntouch '%(m)s'\n"
                    "git -C '%(a)s' push -q --no-verify origin HEAD:refs/heads/%(b)s\nexit 1\n"
                    % {"m": tmp_path / "once", "a": a, "b": BRANCH})
    hook.chmod(0o755)
    r = transition(a, "--to", "IDLE", "--action", "pause: later", "--write")
    assert r.returncode == 0, r.stderr
    assert origin_tip(origin) == git(a, "rev-parse", BRANCH)
