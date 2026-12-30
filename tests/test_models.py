"""#115: a model per role, the person's own, with a ladder in CODE.

The organization says which size each role gets and how it climbs
(`models.roles`); the person says which model each size is on their tool
(`models.sizes`, in `~/.daw/config.yml`). Every test runs on an installed
project or on a temporary repository, with the fake tool
(`tests/fixtures/fake_tool.py`) in the place of the adapter's binary: no real
tool, no model, no network. The fake `claude` runs the project's own hooks on
an `Agent` call and applies the input they give back, as Claude Code does, so
a test sees the input a subagent would start with.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
GATE = os.path.join(SCRIPTS, "hook-gate.py")
DAW = os.path.join(SCRIPTS, "daw.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
FAKE = os.path.join(ROOT, "tests", "fixtures", "fake_tool.py")
TICKET = "FEAT-007"
BRANCH = "feat/FEAT-007-product-catalog"
STATE = "daw/tickets/FEAT-007/state.json"
JOURNAL = "daw/tickets/FEAT-007/journal.jsonl"

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

# The PRD's `implement: {size: small, escalate: [medium], after: 2}`, in the
# block form the reader takes (it reads no flow mapping).
ORG = """\
version: 2
models:
  roles:
    implement:
      size: small
      escalate: [medium]
      after: 2
"""
USER = """\
version: 2
models:
  sizes:
    claude:
      small: haiku
      medium: sonnet
      large: opus
"""


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A HOME of its own, so a real ~/.daw/config.yml never takes part."""
    h = tmp_path / "home"
    h.mkdir()
    cfg = h / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    for name in list(os.environ):
        if name.startswith(("DAW_", "FAKE_TOOL_", "CLAUDE_")):
            monkeypatch.delenv(name, raising=False)
    return h


def user_config(home, text=USER):
    (home / ".daw").mkdir(exist_ok=True)
    (home / ".daw" / "config.yml").write_text(text)


def config(repo, text):
    (repo / ".daw").mkdir(exist_ok=True)
    (repo / ".daw" / "config.yml").write_text(text)


def ticket(repo, phase="CODE"):
    """FEAT-007 in `phase` on its branch, the way its transitions leave it:
    the gates are not what these tests are about."""
    git(repo, "checkout", "-q", "-b", BRANCH)
    path = repo / STATE
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "phase": phase, "ticket": TICKET, "tier": "FEATURE", "title": "the ticket",
        "autonomy": "autopilot", "gates": {},
        "history": [{"timestamp": "2026-01-01T00:00:00Z", "from": "IDLE", "to": phase,
                     "action": "moved for the test", "ticket": TICKET, "tier": "FEATURE"}],
    }, indent=2) + "\n")


def project(tmp_path, org=ORG, phase="CODE", install=False):
    """A repository with the ticket in `phase`; with `install`, DAW is in it
    as `install.sh` leaves it for Claude Code."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    if install:
        r = subprocess.run(["bash", os.path.join(ROOT, "install.sh"), str(repo), "--target",
                            "claude"], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
    if org is not None:
        config(repo, org)
    ticket(repo, phase)
    return repo


def fake_tool(tmp_path, name="claude"):
    """A directory holding an executable `name` that is the fake tool."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    stub = bindir / name
    stub.write_text("#!%s\nimport os, runpy\nos.environ['FAKE_TOOL_SELF'] = %r\n"
                    "runpy.run_path(%r, run_name='__main__')\n" % (sys.executable, str(stub), FAKE))
    stub.chmod(0o755)
    return bindir


def session(tmp_path, repo, **fake):
    """The fake `claude` started once in the project, as a person's session."""
    env = dict(os.environ, FAKE_TOOL_LOG=str(tmp_path / "log"))
    env.update({k: str(v) for k, v in fake.items()})
    r = subprocess.run([str(fake_tool(tmp_path) / "claude"), "-p"], input="", env=env,
                       cwd=str(repo), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def started(tmp_path):
    """The input each subagent of the fake tool started with, oldest first."""
    path = tmp_path / "log" / "agents.jsonl"
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


def subagents(repo, event="start"):
    path = repo / JOURNAL
    recs = [json.loads(l) for l in path.read_text().splitlines() if l.strip()] \
        if path.exists() else []
    return [r for r in recs if r.get("record") == "subagent" and r.get("event") == event]


# ── C1: the implementer starts with the user's small model, and it is journaled

def test_c1_the_implementer_starts_with_the_users_small_model(tmp_path, home):
    user_config(home)
    repo = project(tmp_path, install=True)
    session(tmp_path, repo, FAKE_TOOL_AGENT="daw-implementer",
            FAKE_TOOL_RESOLVED="claude-haiku-5-5")
    got = started(tmp_path)
    assert len(got) == 1, got
    # Only `model` is DAW's: the rest of the call goes back as it came.
    assert got[0]["input"] == dict(got[0]["asked"], model="haiku"), got
    assert "model" not in got[0]["asked"]
    # The hook approves nothing: the tool's own permission flow is unchanged.
    said = json.loads(got[0]["said"])
    assert set(said) == {"hookSpecificOutput"}, said
    assert set(said["hookSpecificOutput"]) == {"hookEventName", "updatedInput"}, said
    start = subagents(repo)
    assert len(start) == 1, start
    want = {"name": "daw-implementer", "tool": "claude", "role": "implement", "size": "small",
            "model": "haiku", "block": 1, "attempt": 1}
    assert {k: start[0].get(k) for k in want} == want, start
    assert "why" not in start[0] and "escalated_from" not in start[0], start
    # What the tool says it ran is kept too, on the end record.
    assert subagents(repo, "end")[0]["resolved_model"] == "claude-haiku-5-5"


def gate(repo, event="start", tool="claude", **tool_input):
    """The subagent hook's gate, as the adapter's shim calls it."""
    args = [sys.executable, GATE, "--mode", "subagent", "--event", event, "--graph", GRAPH,
            "--repo", str(repo)] + (["--tool", tool] if tool else [])
    r = subprocess.run(args, input=json.dumps({"tool_name": "Agent", "tool_input": tool_input}),
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


def given(out):
    return out["hookSpecificOutput"]["updatedInput"]["model"] if out else None


def test_c1_each_agent_has_its_role_and_another_subagent_is_left_alone(tmp_path, home):
    user_config(home)
    repo = project(tmp_path, org="version: 2\nmodels:\n  roles:\n"
                   "    implement:\n      size: small\n"
                   "    review:\n      size: medium\n"
                   "    verify:\n      size: large\n"
                   "    audit:\n      size: large\n")
    for agent, role, model in (("daw-implementer", "implement", "haiku"),
                               ("daw:daw-implementer", "implement", "haiku"),
                               ("daw-module-verifier", "review", "sonnet"),
                               ("daw-arch-auditor", "audit", "opus"),
                               ("daw-sec-auditor", "audit", "opus"),
                               ("daw-impact-scanner", "audit", "opus")):
        assert given(gate(repo, subagent_type=agent, prompt="x")) == model, agent
        assert subagents(repo)[-1]["role"] == role, agent
    assert gate(repo, subagent_type="Explore", prompt="x") is None
    last = subagents(repo)[-1]
    assert set(last) == {"record", "name", "event", "at"}, last
    # Outside CODE the module verifier verifies, and nothing has a block.
    st = json.loads((repo / STATE).read_text())
    (repo / STATE).write_text(json.dumps(dict(st, phase="VERIFY")))
    assert given(gate(repo, subagent_type="daw-module-verifier", prompt="x")) == "opus"
    last = subagents(repo)[-1]
    assert last["role"] == "verify" and "block" not in last and "attempt" not in last, last


@pytest.mark.parametrize("org,user,why", [
    (None, USER, "no size for `implement`"),
    (ORG, None, "no model for `small` on `claude`"),
    (ORG, USER.replace("haiku", "claude-haiku-5-5"), "takes only haiku, sonnet, opus, fable"),
    (ORG, USER.replace("haiku", '"--dangerous"'), "is not a model name"),
    (ORG, USER.replace("haiku", "inherit"), "maps `small` to `inherit`"),
    (ORG + "nonsense: 1\n", USER, "config cannot be read"),
    (ORG, "version: 2\nsecret: hunter2\n", "config cannot be read"),
])
def test_c1_when_no_model_can_be_chosen_the_call_goes_on_and_says_why(
        tmp_path, home, org, user, why):
    if user is not None:
        user_config(home, user)
    repo = project(tmp_path, org=org)
    assert gate(repo, subagent_type="daw-implementer", prompt="x") is None
    start = subagents(repo)[-1]
    assert start["model"] == "inherit" and why in start["why"], start
    # Names only: nothing else of the user's file reaches the journal.
    assert "hunter2" not in json.dumps(start) and "--dangerous" not in json.dumps(start)


def test_c1_the_sizes_are_the_live_users_never_the_tickets_record(tmp_path, home):
    """The ticket's record is committed and may hold another person's mapping
    after a take-over: it gives the roles, and never a model's name."""
    import daw_config
    repo = project(tmp_path)
    user_config(home, USER.replace("haiku", "opus"))
    digest = daw_config.record(str(repo), TICKET)
    st = json.loads((repo / STATE).read_text())
    (repo / STATE).write_text(json.dumps(dict(st, config=digest)))
    user_config(home)
    assert given(gate(repo, subagent_type="daw-implementer", prompt="x")) == "haiku"
    # …and the roles are the recorded ones: a live change waits for the next ticket.
    config(repo, ORG.replace("size: small", "size: large"))
    assert given(gate(repo, subagent_type="daw-implementer", prompt="x")) == "haiku"


def test_c1_without_a_tool_the_gate_records_what_it_always_did(tmp_path, home):
    user_config(home)
    repo = project(tmp_path)
    assert gate(repo, tool=None, subagent_type="daw-implementer", prompt="x") is None
    assert set(subagents(repo)[-1]) == {"record", "name", "event", "at"}
