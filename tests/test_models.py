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
PHASES = ("IDLE", "CLASSIFY", "DEFINE", "PLAN", "CODE", "VERIFY", "CLOSEOUT")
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


# The binaries the six adapters start, and the tests that start no process
# but this repository's own.
BINARIES = ("claude", "codex", "copilot", "cursor-agent", "gemini", "opencode")
UNGUARDED = ("test_c2_the_code_rules_write_the_failed_review_before_the_next_dispatch",
             "test_c5_every_adapter_says_whether_it_can_choose",
             "test_c6_every_rule_has_a_mutation_in_the_list")


@pytest.fixture()
def started_for_real(tmp_path, monkeypatch):
    """A PATH where each tool's own binary is a stub that writes its name to
    this file: a test that starts one, and so could spend on a model, fails."""
    guard = tmp_path / "guard"
    guard.mkdir()
    real = tmp_path / "real-tools-started"
    for name in BINARIES:
        (guard / name).write_text("#!/bin/sh\necho %s >> '%s'\nexit 97\n" % (name, real))
        (guard / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(guard) + os.pathsep + os.environ["PATH"])
    yield real
    assert not real.exists(), "a real tool was started: %s" % real.read_text()


@pytest.fixture()
def home(tmp_path, started_for_real, monkeypatch):
    """A HOME of its own, so a real ~/.daw/config.yml never takes part, and
    no tool's own binary within reach."""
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
    """FEAT-007 in `phase`, with the arrows that lead there and no gate of
    theirs: the gates are not what these tests are about."""
    path = repo / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    way = PHASES[:PHASES.index(phase) + 1]
    path.write_text(json.dumps({
        "phase": phase, "ticket": TICKET, "tier": "FEAT", "title": "the ticket",
        "graph": "2", "what": "openspec", "gates": {}, "history": [{
            "timestamp": "2020-01-01T00:00:0%dZ" % n, "from": src, "to": dst,
            "action": "moved for the test", "ticket": TICKET, "tier": "FEAT", "graph": "2"}
            for n, (src, dst) in enumerate(zip(way, way[1:]))],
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
    git(repo, "checkout", "-q", "-b", BRANCH)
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
    (ORG, "version: 2\nforge: hunter2\n", "config cannot be read"),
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


# ── C2: a block that failed twice gets the next size at its third attempt ────

def test_c2_the_third_attempt_of_a_block_uses_the_medium_model(tmp_path, home):
    user_config(home)
    repo = project(tmp_path, install=True)
    review = ".daw-work/review-block-1.md="
    session(tmp_path, repo, FAKE_TOOL_AGENT="daw-implementer")
    for said in ("verifier: FAIL the test never failed first", "verifier: FAIL still missing"):
        # The post hook judges the whole state, and CODE's needs the receipts
        # of every gate: the review is written while the state is one it takes.
        ticket(repo, "DEFINE")
        session(tmp_path, repo, FAKE_TOOL_HOOKED_WRITE=review + said)
        ticket(repo, "CODE")
        session(tmp_path, repo, FAKE_TOOL_AGENT="daw-implementer")
    assert [g["input"]["model"] for g in started(tmp_path)] == ["haiku", "haiku", "sonnet"]
    keys = ("size", "model", "block", "attempt", "escalated_from")
    assert [tuple(r.get(k) for k in keys) for r in subagents(repo)] == [
        ("small", "haiku", 1, 1, None), ("small", "haiku", 1, 2, None),
        ("medium", "sonnet", 1, 3, "small")]


def fail(repo, times, block=1, outcome="failed"):
    import daw_park
    for _ in range(times):
        daw_park.record_attempt(str(repo), TICKET, "review", "block %d" % block, outcome)


def chosen(repo, agent="daw-implementer"):
    """(size, escalated_from, attempt) of the next dispatch of `agent`."""
    gate(repo, subagent_type=agent, prompt="x")
    last = subagents(repo)[-1]
    return last["size"], last.get("escalated_from"), last.get("attempt")


def ladder(size="small", escalate="[medium, large]", after="      after: 2\n"):
    return ("version: 2\nmodels:\n  roles:\n    implement:\n      size: %s\n"
            "      escalate: %s\n%s" % (size, escalate, after))


def test_c2_the_ladder_climbs_a_step_each_after_failures_and_stops_at_its_last(tmp_path, home):
    user_config(home)
    repo = project(tmp_path, org=ladder())
    assert chosen(repo) == ("small", None, 1)
    fail(repo, 1)
    assert chosen(repo) == ("small", None, 2)
    fail(repo, 1, outcome="complete")          # a round that passed is no failure
    assert chosen(repo) == ("small", None, 2)
    fail(repo, 1)
    assert chosen(repo) == ("medium", "small", 3)
    fail(repo, 2)
    assert chosen(repo) == ("large", "medium", 5)
    fail(repo, 4)
    assert chosen(repo) == ("large", "medium", 9)


@pytest.mark.parametrize("org,want", [
    (ladder(after=""), "medium"),                        # 2 when unset
    (ladder(after="      after: 1\n"), "large"),
    (ladder(after="      after: 3\n"), "small"),
    (ladder(escalate="[large, medium]"), "medium"),      # from the smallest up
    (ladder(size="medium", escalate="[small, medium, large]"), "large"),
    (ladder(size="large", escalate="[medium]"), "large"),  # a climb never goes down
    (ladder(escalate="[]"), "small"),
])
def test_c2_after_two_failures_the_size_is_the_next_larger_one(tmp_path, home, org, want):
    user_config(home)
    repo = project(tmp_path, org=org)
    fail(repo, 2)
    assert chosen(repo)[0] == want


def test_c2_the_ladder_is_the_blocks_and_only_in_code(tmp_path, home):
    import daw_park
    user_config(home)
    repo = project(tmp_path)
    fail(repo, 2, block=2)                      # another block's failures
    assert chosen(repo) == ("small", None, 1)
    fail(repo, 2)
    assert chosen(repo)[0] == "medium"
    # An unpark of `review-limit` starts the ladder again with its counter.
    daw_park._append(str(repo), TICKET, {"record": "answer", "ticket": TICKET,
                                         "reason": "review-limit", "at": "2026-01-01T00:00:00Z"})
    assert chosen(repo) == ("small", None, 1)
    fail(repo, 2)
    st = json.loads((repo / STATE).read_text())
    (repo / STATE).write_text(json.dumps(dict(st, phase="PLAN")))
    assert chosen(repo) == ("small", None, None)


def test_c2_the_code_rules_write_the_failed_review_before_the_next_dispatch():
    """The review's file is what counts the round, so it comes first."""
    with open(os.path.join(ROOT, "daw", "rules", "code.instructions.md"), encoding="utf-8") as fh:
        text = " ".join(fh.read().split())
    assert "write the failing `.daw-work/review-block-N.md` **before** you dispatch the " \
           "implementer again" in text, "code.instructions.md no longer says the order"


# A headless run's own session gets its phase's role, and each attempt says so.

def run(tmp_path, repo, tool="claude", **fake):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the ticket")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main", BRANCH)
    env = dict(os.environ, FAKE_TOOL_LOG=str(tmp_path / "log"))
    env["PATH"] = str(fake_tool(tmp_path, tool)) + os.pathsep + env["PATH"]
    env.update(fake)
    r = subprocess.run([sys.executable, DAW, "run", TICKET, "--tool", tool, "--repo", str(repo)],
                       capture_output=True, text=True, cwd=str(repo), env=env, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    argv = json.loads((tmp_path / "log" / "argv.json").read_text())
    recs = [json.loads(l) for l in (repo / JOURNAL).read_text().splitlines() if l.strip()]
    return argv, [x for x in recs if x.get("record") == "attempt" and x.get("scope") == "run"][-1]


PLANNED = "version: 2\nmodels:\n  roles:\n    plan:\n      size: large\n"


def test_c2_a_headless_run_starts_on_its_phases_model_and_its_attempt_says_so(tmp_path, home):
    # The tool's own flag takes a full model ID, which a subagent's input does not.
    user_config(home, USER.replace("opus", "claude-opus-5-5[1m]"))
    repo = project(tmp_path, org=PLANNED, phase="PLAN")
    argv, attempt = run(tmp_path, repo)
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5[1m]", argv
    want = {"role": "plan", "size": "large", "model": "claude-opus-5-5[1m]"}
    assert {k: attempt.get(k) for k in want} == want and "why" not in attempt, attempt


@pytest.mark.parametrize("phase,org,user,why", [
    # On Claude Code the implementer has its own model: the session that
    # coordinates CODE keeps the tool's.
    ("CODE", ORG, USER, "coordinates CODE"),
    ("CLOSEOUT", ORG, USER, "CLOSEOUT has no role"),
    ("PLAN", ORG, USER, "no size for `plan`"),
    ("PLAN", PLANNED, USER.replace("opus", '"--yolo"'), "is not a model name"),
])
def test_c2_a_run_with_no_model_of_its_own_starts_as_the_tool_does(
        tmp_path, home, phase, org, user, why):
    user_config(home, user)
    repo = project(tmp_path, org=org, phase=phase)
    argv, attempt = run(tmp_path, repo)
    assert "--model" not in argv and "--yolo" not in argv, argv
    assert attempt["model"] == "inherit" and why in attempt["why"], attempt


def test_c2_code_on_a_tool_with_no_model_per_subagent_climbs_with_its_run(tmp_path, home):
    user_config(home, "version: 2\nmodels:\n  sizes:\n    opencode:\n"
                      "      small: openai/mini\n      medium: openai/mid\n")
    repo = project(tmp_path)
    fail(repo, 2)
    argv, attempt = run(tmp_path, repo, tool="opencode")
    assert argv[argv.index("-m") + 1] == "openai/mid", argv
    want = {"role": "implement", "size": "medium", "model": "openai/mid",
            "escalated_from": "small", "block": 1}
    assert {k: attempt.get(k) for k in want} == want, attempt


# ── C3: a repository moves a role only among the sizes the organization allows

ALLOWED = ("version: 2\nmodels:\n  roles:\n    plan:\n      size: small\n"
           "      allowed: [small, medium]\n      escalate: [medium]\n      after: 2\n")
ROLES = ("define", "plan", "implement", "review", "audit", "verify")


def member(tmp_path, repository, organization=ALLOWED):
    """A member repository and its workspace, each with its own config."""
    ws, repo = tmp_path / "workspace", tmp_path / "member"
    for base, text in ((ws, organization), (repo, repository)):
        base.mkdir()
        config(base, text)
    return ws, repo


def plan(body, role="plan"):
    return "version: 2\nmodels:\n  roles:\n    %s:\n%s" % (
        role, "".join("      %s\n" % line for line in body))


def resolved(ws, repo):
    import daw_config
    effective, _ = daw_config.resolve(daw_config.levels_for(str(repo), workspace=str(ws)))
    return effective["models"]["roles"]


def test_c3_a_size_the_organization_does_not_allow_is_refused(tmp_path, home):
    import daw_config
    ws, repo = member(tmp_path, plan(["size: large"]))
    with pytest.raises(daw_config.Invalid) as exc:
        resolved(ws, repo)
    said = str(exc.value)
    for part in ("`models.roles.plan.size`", "`models.roles.plan.allowed`", "`allowed-in`",
                 '"large"', '["small", "medium"]', str(ws)):
        assert part in said, said
    # As a person sees it, and with nothing printed as if it held.
    r = subprocess.run([sys.executable, DAW, "config", "show", "--workspace", str(ws),
                        "--repo", str(repo)], capture_output=True, text=True)
    assert r.returncode == 2 and "`allowed-in`" in r.stderr and not r.stdout, r.stdout + r.stderr


def test_c3_a_repository_picks_another_allowed_size_and_narrows_the_rest(tmp_path, home):
    ws, repo = member(tmp_path, plan(["size: medium", "allowed: [medium]", "escalate: []",
                                      "after: 1"]))
    assert resolved(ws, repo) == {"plan": {"size": "medium", "allowed": ["medium"],
                                           "escalate": [], "after": 1}}


@pytest.mark.parametrize("body,key,why", [
    (["allowed: [small, medium, large]"], "allowed", "`subset`"),
    (["escalate: [medium, large]"], "escalate", "`subset`"),
    (["after: 3"], "after", "`lower`"),
    # A narrower list the organization's own value is no longer in: refused,
    # never moved to the nearest size.
    (["allowed: [medium]"], "size", "`allowed-in`"),
    (["allowed: [small]"], "escalate", "`allowed-in`"),
])
def test_c3_every_other_move_against_the_organization_is_refused(tmp_path, home, body, key, why):
    import daw_config
    ws, repo = member(tmp_path, plan(body))
    with pytest.raises(daw_config.Invalid) as exc:
        resolved(ws, repo)
    assert "`models.roles.plan.%s`" % key in str(exc.value) and why in str(exc.value), \
        str(exc.value)


def test_c3_the_organizations_own_escalation_stays_among_its_allowed_sizes(tmp_path, home):
    import daw_config
    ws, repo = member(tmp_path, "version: 2\n", plan(["size: small", "allowed: [small, medium]",
                                                      "escalate: [medium, large]"]))
    with pytest.raises(daw_config.Invalid) as exc:
        resolved(ws, repo)
    assert "`models.roles.plan.escalate`" in str(exc.value) and '"large"' in str(exc.value)


@pytest.mark.parametrize("role", ROLES)
def test_c3_each_role_is_held_to_its_own_list(tmp_path, home, role):
    import daw_config
    ws, repo = member(tmp_path, plan(["size: large"], role),
                      plan(["size: small", "allowed: [small]"], role))
    with pytest.raises(daw_config.Invalid) as exc:
        resolved(ws, repo)
    said = str(exc.value)
    assert "`models.roles.%s.size`" % role in said and "`allowed-in`" in said, said


# ── C4: the roles are not the user's: only the sizes are ─────────────────────

def test_c4_a_user_config_that_sets_a_role_is_refused(tmp_path, home):
    import daw_config
    user_config(home, USER + "  roles:\n    implement:\n      size: large\n")
    repo = project(tmp_path)
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load(str(repo))
    said = str(exc.value)
    # Refused for whose it is, not as a key nobody knows.
    assert "`models.roles` in %s cannot be set at the user level" % (
        home / ".daw" / "config.yml") in said, said
    assert "only organization, repository may set it" in said, said
    # …and no subagent starts on what it asked for.
    assert gate(repo, subagent_type="daw-implementer", prompt="x") is None
    start = subagents(repo)[-1]
    assert start["model"] == "inherit" and "size" not in start, start


def test_c4_the_sizes_are_the_users_and_nobody_elses(tmp_path, home):
    import daw_config
    user_config(home)
    repo = project(tmp_path)
    effective, origin = daw_config.resolve(daw_config.levels_for(str(repo)))
    assert effective["models"]["sizes"]["claude"]["small"] == "haiku"
    assert origin["models.sizes.claude.small"] == "user"
    assert origin["models.roles.implement.size"] == "organization"
    # A repository, or an organization, cannot choose a person's model.
    theirs = "  sizes:\n    claude:\n      small: opus\n"
    for organization, repository, level in ((ORG + theirs, "version: 2\n", "organization"),
                                            (ORG, "version: 2\nmodels:\n" + theirs, "repository")):
        (tmp_path / level).mkdir()
        ws, member_repo = member(tmp_path / level, repository, organization)
        with pytest.raises(daw_config.Invalid) as exc:
            resolved(ws, member_repo)
        assert "`models.sizes` in" in str(exc.value), str(exc.value)
        assert "cannot be set at the %s level: only user may set it" % level in str(exc.value)


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot", "cursor", "gemini", "opencode"])
def test_c4_the_user_maps_the_three_sizes_of_each_tool(tmp_path, home, tool):
    import daw_config
    user_config(home, "version: 2\nmodels:\n  sizes:\n    %s:\n      small: a/one\n"
                      "      medium: two\n      large: three\n" % tool)
    assert daw_config.user_sizes(tool) == {"small": "a/one", "medium": "two", "large": "three"}
    assert daw_config.user_sizes("another") == {}
    assert [e for e in daw_config.resolve(daw_config.levels_for(str(tmp_path)))[1]
            if e.startswith("models.sizes.%s." % tool)]


# ── C5: a tool that cannot choose a model per subagent says `inherit`, and why

OPENCODE = "version: 2\nmodels:\n  sizes:\n    opencode:\n      small: openai/mini\n"


def plugin_call(repo, event, agent):
    """The subagent hook with the very arguments OpenCode's plugin passes."""
    import re
    with open(os.path.join(ROOT, "adapters", "opencode", "plugin", "daw.js"),
              encoding="utf-8") as fh:
        js = fh.read()
    call = re.search(r'execFileSync\("python3", \[([^\]]*"--mode", "subagent"[^\]]*)\]', js)
    names = {"gate": GATE, "event": event, "graph": GRAPH, "directory": str(repo)}
    args = [json.loads(a) if a.startswith('"') else names[a]
            for a in re.split(r",\s*", call.group(1).strip())]
    r = subprocess.run([sys.executable] + args, capture_output=True, text=True, cwd=str(repo),
                       input=json.dumps({"tool_name": "task",
                                         "tool_input": {"subagent_type": agent, "prompt": "x"}}))
    assert r.returncode == 0 and r.stdout == "", r.stdout + r.stderr


def report(repo):
    """`daw report`, as text and as data."""
    out = [subprocess.run([sys.executable, DAW, "report", TICKET, "--repo", str(repo), *extra],
                          capture_output=True, text=True, check=True).stdout
           for extra in ((), ("--json",))]
    return out[0], json.loads(out[1])


def section(text, title):
    """The lines of one section of the report."""
    lines = text.splitlines()
    assert title in lines, text
    body = lines[lines.index(title) + 1:]
    return body[:body.index("")] if "" in body else body


def test_c5_a_tool_that_cannot_choose_journals_inherit_and_the_report_lists_it(tmp_path, home):
    user_config(home, OPENCODE)
    repo = project(tmp_path)
    for _ in range(2):
        plugin_call(repo, "start", "daw-implementer")
        plugin_call(repo, "end", "daw-implementer")
    start = subagents(repo)
    assert len(start) == 2
    want = {"tool": "opencode", "role": "implement", "size": "small", "model": "inherit",
            "why": "OpenCode cannot choose a model per subagent"}
    assert {k: start[0].get(k) for k in want} == want, start
    text, data = report(repo)
    assert data["not_chosen"] == [{"role": "implement", "phase": None, "tool": "opencode",
                                   "size": "small", "runs": 2, "why": want["why"]}], data
    listed = section(text, "Not chosen")
    assert len(listed) == 1 and "implement" in listed[0] and want["why"] in listed[0] \
        and "2 runs" in listed[0], text


@pytest.mark.parametrize("tool,label", [
    ("codex", "OpenAI Codex CLI"), ("copilot", "GitHub Copilot CLI"), ("cursor", "Cursor"),
    ("gemini", "Google Gemini CLI")])
def test_c5_a_tool_whose_hooks_never_see_a_subagent_is_listed_from_its_session(
        tmp_path, home, tool, label):
    repo = project(tmp_path)
    (repo / ".daw-journal.jsonl").write_text(json.dumps({
        "record": "session", "at": "2020-01-01T00:00:00Z", "tool": tool, "model": "unknown",
        "measures": {"human_wait": False, "subagents": False, "model": False}}) + "\n")
    text, data = report(repo)
    assert data["not_chosen"] == [{
        "role": None, "phase": None, "tool": tool, "size": None, "runs": None,
        "why": "%s cannot choose a model per subagent" % label}], data
    assert label in section(text, "Not chosen")[0], text


def test_c5_every_adapter_says_whether_it_can_choose(tmp_path):
    import daw_models
    for tool in ("claude", "codex", "copilot", "cursor", "gemini", "opencode"):
        with open(os.path.join(ROOT, "adapters", tool, "adapter.json"), encoding="utf-8") as fh:
            recipe = json.load(fh)
        assert "subagent" in recipe["models"] and recipe["_models_note"], tool
        assert (daw_models.cannot_choose(tool) is None) == bool(recipe["models"]["subagent"]), tool
    assert daw_models.cannot_choose("nothing-here")


def test_c5_the_report_shows_the_model_of_each_role_and_each_run(tmp_path, home):
    user_config(home)
    repo = project(tmp_path, org=ORG + "    plan:\n      size: large\n", phase="PLAN")
    run(tmp_path, repo)
    ticket(repo, "CODE")
    ran = {"tool_name": "Agent", "tool_response": {"resolvedModel": "claude-haiku-5-5"}}
    gate(repo, subagent_type="daw-implementer", prompt="x")
    r = subprocess.run([sys.executable, GATE, "--mode", "subagent", "--event", "end", "--tool",
                        "claude", "--graph", GRAPH, "--repo", str(repo)], text=True,
                       input=json.dumps(dict(ran, tool_input={"subagent_type":
                                                              "daw-implementer"})))
    assert r.returncode == 0
    fail(repo, 2)
    gate(repo, subagent_type="daw-implementer", prompt="x")
    gate(repo, subagent_type="daw-arch-auditor", prompt="x")
    text, data = report(repo)
    rows = [tuple(r[k] for k in ("role", "size", "asked", "model", "runs", "escalated"))
            for r in data["roles"]]
    assert rows == [("plan", "large", "opus", "opus", 1, 0),
                    # What ran, where the tool names it, and not only what was asked.
                    ("implement", "small", "haiku", "claude-haiku-5-5", 1, 0),
                    ("implement", "medium", "sonnet", "sonnet", 1, 1),
                    ("audit", None, "inherit", "inherit", 1, 0)], rows
    assert [r["model"] for r in data["runs"]] == ["opus"], data["runs"]
    assert [(r["role"], r["why"]) for r in data["not_chosen"]] == [
        ("audit", "the config sets no size for `audit`")], data["not_chosen"]
    models = section(text, "Models")
    assert len(models) == 4 and "small → claude-haiku-5-5 (asked: haiku)" in models[1] \
        and "1 escalated" in models[2], text
    assert section(text, "Runs")[0].endswith("model opus"), text


def test_c5_records_written_before_this_are_read_as_they_were(tmp_path, home):
    repo = project(tmp_path)
    fail(repo, 1)
    import daw_park
    daw_park.record_attempt(str(repo), TICKET, "run", TICKET, "complete", seconds=3,
                            phase_before="PLAN", phase_after="CODE")
    gate(repo, tool=None, subagent_type="daw-implementer")
    text, data = report(repo)
    assert data["roles"] == [] and data["not_chosen"] == [] and data["runs"][0]["model"] is None
    assert "Models" not in text.splitlines() and "Not chosen" not in text, text
    assert section(text, "Runs") == ["  1. PLAN → CODE  complete  3s"], text


# ── C6: every rule has a fault the suite catches, with no paid model ─────────

# The faults of #115 in scripts/mutate.py, each killed by a test above or by
# tests/test_daw_config_levels.py.
RULES_115 = (
    "the subagent hook drops the rest of the call when it sets the model",
    "the subagent hook approves the call whose model it sets",
    "a full model ID is passed to a subagent whose input takes an alias",
    "a mapping that is a command's option is passed as a model",
    "a subagent that is not DAW's is given a role",
    "a role climbs one failure early",
    "an escalation can go down",
    "a block's ladder counts every block's failures",
    "a role climbs outside CODE",
    "a subagent's model is read from the ticket's committed record",
    "the journal quotes the user's file when it cannot be read",
    "a tool that cannot choose a model per subagent journals one",
    "the journal of a subagent says nothing of its role's model",
    "the end of a subagent forgets the model that ran",
    "Claude Code's hook swallows the model the gate chose",
    "OpenCode's plugin does not say which tool its subagent runs on",
    "daw run starts every phase on the tool's own model",
    "the session that coordinates CODE takes the implementer's model",
    "a run's attempt does not say its model",
    "a repository moves a role's `size` and `after` against the organization",
    "an `escalate` holds a size `allowed` leaves out",
    "a list the user level may set decides what is allowed",
    "a user's file sets `models.roles`, and a repository `models.sizes`",
    "daw report does not say what was not chosen",
)


def test_c6_every_rule_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    import re
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in RULES_115 if r not in listed]
    assert not missing, "rules of #115 with no fault in scripts/mutate.py: %s" % missing


def test_c6_every_criterion_runs_with_fake_tools_and_no_model(home, started_for_real):
    import re
    with open(os.path.abspath(__file__), encoding="utf-8") as fh:
        src = fh.read()
    for n in range(1, 7):
        assert "def test_c%d_" % n in src, "no test for C%d" % n
    # Every test that can start a process has the guard of the `home` fixture,
    # which fails it when one of the six tools' own binaries is started; and
    # the guard does see one.
    for name, args in re.findall(r"^def (test_\w+)\(\s*([^)]*)\)", src, re.M):
        if name not in UNGUARDED:
            assert "home" in args, "%s has no guard against a real tool" % name
    r = subprocess.run(["claude", "--version"], capture_output=True, text=True)
    assert r.returncode == 97 and started_for_real.read_text() == "claude\n", r.stdout
    started_for_real.unlink()
