"""#112: `daw run <ID>`: take a ticket, run its phases headless, release it.

Every test runs `daw run` as a person would, against a local bare repository
standing in for origin, with the fake tool (`tests/fixtures/fake_tool.py`)
placed on `PATH` as the adapter's binary: no real tool, no model, no network.
What the fake tool does comes from its environment (`FAKE_TOOL_*`).
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
DAW = os.path.join(SCRIPTS, "daw.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
FAKE = os.path.join(ROOT, "tests", "fixtures", "fake_tool.py")
TICKET = "FEAT-007"
BRANCH = "feat/FEAT-007-product-catalog"
STATE = "daw/tickets/FEAT-007/state.json"
JOURNAL = "daw/tickets/FEAT-007/journal.jsonl"
TOKEN = "ghp_runTokenThatMustNeverLand0123456789"

sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from registry_seed import seed  # noqa: E402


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
    for name in list(os.environ):
        if name.startswith(("DAW_", "FAKE_TOOL_")):
            monkeypatch.delenv(name, raising=False)
    yield home
    # A heartbeat a test left behind ends when its pid file goes.
    for root, _, files in os.walk(str(tmp_path)):
        for name in files:
            if root.endswith(os.path.join(".daw-sessions", "heartbeat")) and name.endswith(".pid"):
                os.unlink(os.path.join(root, name))


def make_origin(tmp_path):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "seed"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    (work / "README.md").write_text("# project\n")
    (work / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n"
                                     ".daw-stop\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "init")
    git(work, "remote", "add", "origin", str(origin))
    git(work, "push", "-q", "origin", "main")
    return origin


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def open_ticket(tmp_path, autonomy=None):
    """FEAT-007 in DEFINE on its branch, pushed to a bare origin."""
    origin = make_origin(tmp_path)
    repo = tmp_path / "repo"
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    seed(repo, TICKET)
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text("Nothing to report.\n")
    extra = ["--autonomy", autonomy] if autonomy else []
    r = transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", TICKET,
                   "--title", "the ticket", "--branch-name", "product-catalog",
                   "--action", "classified: a feature", *extra, "--write")
    assert r.returncode == 0, r.stderr
    return origin, repo


def move_to(repo, phase):
    """The ticket moved to `phase` the way a transition leaves it, committed
    and pushed: the gates are not what these tests are about."""
    st = state(repo)
    st["history"].append({"timestamp": "2026-01-01T00:00:00Z", "from": st["phase"],
                          "to": phase, "action": "moved for the test", "ticket": TICKET,
                          "tier": "FEATURE"})
    st["phase"] = phase
    (repo / STATE).write_text(json.dumps(st, indent=2) + "\n")
    git(repo, "add", STATE)
    git(repo, "commit", "-q", "-m", "move to %s" % phase)
    git(repo, "push", "-q", "origin", BRANCH)


def fake_tool(tmp_path, name="claude"):
    """A directory holding an executable `name` that is the fake tool."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    stub = bindir / name
    stub.write_text("#!%s\nimport os, runpy\nos.environ['FAKE_TOOL_SELF'] = %r\n"
                    "runpy.run_path(%r, run_name='__main__')\n" % (sys.executable, str(stub), FAKE))
    stub.chmod(0o755)
    return bindir


def run(tmp_path, repo, *args, timeout=120, **fake):
    """`daw run` as a person starts it, with the fake tool first on PATH."""
    bindir = fake_tool(tmp_path)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DAW_", "FAKE_TOOL_"))}
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    env["FAKE_TOOL_LOG"] = str(tmp_path / "log")
    env.update({k: str(v) for k, v in fake.items()})
    return subprocess.run([sys.executable, DAW, "run", TICKET, *args, "--repo", str(repo)],
                          capture_output=True, text=True, cwd=str(repo), env=env,
                          timeout=timeout)


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args, "--repo", str(repo)],
                          capture_output=True, text=True, cwd=str(repo))


def state(repo):
    return json.loads((repo / STATE).read_text())


def origin_state(origin):
    return json.loads(git(origin, "show", "%s:%s" % (BRANCH, STATE)))


def journal(repo):
    path = repo / JOURNAL
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def runs(repo):
    return [j for j in journal(repo) if j.get("record") == "attempt" and j.get("scope") == "run"]


def starts(tmp_path):
    """How many times the fake tool started."""
    pids = tmp_path / "log" / "pids"
    if not pids.exists():
        return 0
    return sum(1 for l in pids.read_text().splitlines() if l.startswith("tool "))


# ── C1: a run takes the ticket, runs its phase, journals it and releases ─────

def test_c1_a_run_until_code_ends_in_code_released_with_one_complete_attempt(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    move_to(repo, "PLAN")
    r = run(tmp_path, repo, "--until", "CODE", FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0, r.stdout + r.stderr
    assert starts(tmp_path) == 1
    assert state(repo)["phase"] == "CODE"
    on_origin = origin_state(origin)
    assert on_origin["phase"] == "CODE", on_origin
    assert on_origin.get("owner") is None and state(repo).get("owner") is None
    assert on_origin.get("parked") is None
    attempts = runs(repo)
    assert len(attempts) == 1, attempts
    assert attempts[0]["outcome"] == "complete", attempts
    assert attempts[0]["phase_before"] == "PLAN" and attempts[0]["phase_after"] == "CODE"
    # The prompt is the runner's fixed one: the ticket, the phase, its rule file.
    prompt = (tmp_path / "log" / "stdin.txt").read_text()
    assert TICKET in prompt and "PLAN" in prompt
    assert "daw/rules/plan.instructions.md" in prompt
    assert "daw park %s --approval" % TICKET in prompt
    seen = json.loads((tmp_path / "log" / "env.json").read_text())
    assert seen["DAW_RUN_TICKET"] == TICKET and seen["DAW_RUN_PHASE"] == "PLAN"
    # The heartbeat is gone with the reservation.
    assert not git(origin, "for-each-ref", "refs/daw/heartbeat/")


def test_c1_a_ticket_not_yet_classified_is_refused(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = tmp_path / "repo"
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    r = run(tmp_path, repo)
    assert r.returncode == 2
    assert "classify it with a person first" in r.stderr, r.stderr
    assert starts(tmp_path) == 0
