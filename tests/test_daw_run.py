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


def open_ticket(tmp_path, autonomy=None, config=None):
    """FEAT-007 in DEFINE on its branch, pushed to a bare origin; `config`,
    the organization's settings, committed before it is classified."""
    origin = make_origin(tmp_path)
    repo = tmp_path / "repo"
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    if config is not None:
        (repo / ".daw").mkdir()
        (repo / ".daw" / "config.yml").write_text(config)
        git(repo, "add", ".daw/config.yml")
        git(repo, "commit", "-q", "-m", "config")
        git(repo, "push", "-q", "origin", "main")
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


def whole_records(path):
    """The records of a file of one JSON per line, while its writer may still
    be at work: a last line with no line break is not whole yet, so it waits
    for the next read. A broken line that ends in one is corrupt, and raises."""
    if not path.exists():
        return []
    # Cut as bytes: the write may have stopped inside a character.
    whole = path.read_bytes().rpartition(b"\n")[0]
    return [json.loads(l) for l in whole.split(b"\n") if l.strip()]


def journal(repo):
    return whole_records(repo / JOURNAL)


def runs(repo):
    return [j for j in journal(repo) if j.get("record") == "attempt" and j.get("scope") == "run"]


def starts(tmp_path):
    """How many times the fake tool started."""
    pids = tmp_path / "log" / "pids"
    if not pids.exists():
        return 0
    return sum(1 for l in pids.read_text().splitlines() if l.startswith("tool "))


def test_whole_records_leaves_out_only_a_last_line_with_no_line_break(tmp_path):
    path = tmp_path / "records.jsonl"
    assert whole_records(path) == [], "a file nobody wrote yet holds no record"
    path.write_bytes(b'{"n": 1}\n\n{"n": 2}\n')
    assert whole_records(path) == [{"n": 1}, {"n": 2}]
    # Cut inside a character, whole but for its line break, and the only line.
    path.write_bytes(b'{"n": 1}\n{"n": "\xc3')
    assert whole_records(path) == [{"n": 1}]
    path.write_bytes(b'{"n": 1}\n{"n": 2}')
    assert whole_records(path) == [{"n": 1}]
    path.write_bytes(b'{"n": 1}')
    assert whole_records(path) == []
    # A broken line that ends in a line break is a corrupt journal: it is heard.
    path.write_bytes(b'{"n": 1}\n{"n": \n{"n": 3}\n')
    with pytest.raises(json.JSONDecodeError):
        whole_records(path)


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


# ── C2: under step-by-step, each approval parks for the person who ran it ────

PERSON = "t <t@t>"


def turn(repo):
    path = repo / ".daw-sessions" / "turn"
    return int(path.read_text().strip()) if path.exists() else 0


def test_c2_the_tools_approval_parks_and_the_persons_approve_lets_the_next_run_go_on(
        tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="step-by-step")
    r = run(tmp_path, repo, FAKE_TOOL_PARK="arrow")
    assert r.returncode == 0, r.stdout + r.stderr
    parked = state(repo)["parked"]
    assert parked["reason"] == "approval", parked
    assert parked["needs"] == PERSON, parked
    assert origin_state(origin)["parked"]["needs"] == PERSON
    assert origin_state(origin).get("owner") is None
    seen = json.loads((tmp_path / "log" / "env.json").read_text())
    assert seen["DAW_RUN_BY"] == PERSON
    # The run wrote no turn: only a person's approval does.
    assert turn(repo) == 0
    # A parked ticket starts no tool.
    r = run(tmp_path, repo, "--until", "PLAN", FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0 and starts(tmp_path) == 1, r.stdout + r.stderr
    before = turn(repo)
    r = daw(repo, "unpark", TICKET, "--approve")
    assert r.returncode == 0, r.stdout + r.stderr
    assert turn(repo) == before + 1
    turns = [j for j in journal(repo) if j.get("record") == "turn"]
    assert turns and turns[-1]["by"] == PERSON and turns[-1]["approved"] == "arrow", turns
    r = run(tmp_path, repo, "--until", "PLAN", FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0, r.stdout + r.stderr
    assert starts(tmp_path) == 2
    assert state(repo)["phase"] == "PLAN" and state(repo).get("parked") is None


def test_c2_an_arrow_taken_under_step_by_step_parks_before_the_next_phase(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="step-by-step")
    r = run(tmp_path, repo, "--until", "CODE", FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0, r.stdout + r.stderr
    assert starts(tmp_path) == 1
    assert state(repo)["phase"] == "PLAN"
    parked = state(repo)["parked"]
    assert parked["reason"] == "approval" and parked["needs"] == PERSON, parked
    assert turn(repo) == 0, "the runner approved its own arrow"
    assert daw(repo, "unpark", TICKET, "--approve").returncode == 0
    r = run(tmp_path, repo, "--until", "CODE", FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0, r.stdout + r.stderr
    assert starts(tmp_path) == 2 and state(repo)["phase"] == "CODE"


def test_c2_under_autopilot_the_arrows_do_not_park(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    r = run(tmp_path, repo, "--until", "CODE", FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0, r.stdout + r.stderr
    assert starts(tmp_path) == 2
    assert state(repo)["phase"] == "CODE" and state(repo).get("parked") is None
    assert len(runs(repo)) == 2


@pytest.mark.parametrize("what,proposal,seal", [
    ("commit", "commit-message.txt", "commit-seen"),
    ("merge", "merge-proposal.txt", "merge-seen"),
])
def test_c2_approve_seals_only_the_proposal_the_park_showed(tmp_path, env, what, proposal,
                                                            seal):
    import hashlib
    origin, repo = open_ticket(tmp_path, autonomy="step-by-step")
    text = "✨ feat(catalog): list the products\n"
    (repo / ".daw-work" / proposal).write_text(text)
    r = daw(repo, "park", TICKET, "--approval", what)
    assert r.returncode == 0, r.stdout + r.stderr
    park = [j for j in journal(repo) if j.get("record") == "park"][-1]
    want = hashlib.sha256(text.strip().encode()).hexdigest()
    assert park["digest"] == want and park["approval"] == what, park
    assert daw(repo, "unpark", TICKET, "--approve").returncode == 0
    assert (repo / ".daw-sessions" / seal).read_text() == want
    # Changed after its park: approving it seals nothing.
    (repo / ".daw-sessions" / seal).unlink()
    assert daw(repo, "park", TICKET, "--approval", what).returncode == 0
    (repo / ".daw-work" / proposal).write_text(text + "and something else\n")
    assert daw(repo, "unpark", TICKET, "--approve").returncode == 0
    assert not (repo / ".daw-sessions" / seal).exists()


def test_c2_a_commit_approval_needs_its_proposal(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    r = daw(repo, "park", TICKET, "--approval", "commit")
    assert r.returncode == 2 and "commit-message.txt" in r.stderr, r.stderr
    assert state(repo).get("parked") is None


@pytest.mark.parametrize("what,proposal", [
    ("commit", "commit-message.txt"),
    ("merge", "merge-proposal.txt"),
])
def test_c2_a_proposal_longer_than_the_park_shows_is_refused_never_sealed_half_read(
        tmp_path, env, what, proposal):
    origin, repo = open_ticket(tmp_path, autonomy="step-by-step")
    text = "feat(catalog): list the products\n\n" + "harmless words " * 32 + "and the rest\n"
    assert len(text) > 500
    (repo / ".daw-work" / proposal).write_text(text)
    r = daw(repo, "park", TICKET, "--approval", what)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "an approval shows at most" in r.stderr and proposal in r.stderr, r.stderr
    assert state(repo).get("parked") is None
    assert origin_state(origin).get("parked") is None
    # One that fits is parked with all of it in the detail the person reads.
    short = "feat(catalog): list the products\n"
    (repo / ".daw-work" / proposal).write_text(short)
    assert daw(repo, "park", TICKET, "--approval", what).returncode == 0
    assert state(repo)["parked"]["detail"] == "approve the %s: %s" % (what, short.strip())


def refuse_parks(origin):
    """Origin refuses every push that leaves the ticket parked, the way a
    push race or a protected branch would: the park does not land."""
    hook = origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                    "  if git show \"$new:%s\" 2>/dev/null | grep -q '\"parked\": {'; then\n"
                    "    echo 'refused: no parks here' >&2; exit 1\n  fi\ndone\nexit 0\n" % STATE)
    hook.chmod(0o755)


def test_c2_an_arrow_park_that_does_not_land_ends_the_run_saying_so(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="step-by-step")
    refuse_parks(origin)
    r = run(tmp_path, repo, "--until", "CODE", FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FEAT-007 is NOT parked (approval)" in r.stderr, r.stderr
    assert "waits for the approval" not in r.stdout + r.stderr
    assert starts(tmp_path) == 1
    assert state(repo).get("parked") is None
    assert origin_state(origin).get("parked") is None
    # Released all the same.
    assert origin_state(origin).get("owner") is None


def test_c6_a_credential_park_that_does_not_land_ends_the_run_saying_so(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    refuse_parks(origin)
    r = run(tmp_path, repo, "--until", "PLAN", DAW_GITHUB_TOKEN=TOKEN,
            FAKE_TOOL_PRINT="pushing with %s now" % TOKEN, FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FEAT-007 is NOT parked (error)" in r.stderr, r.stderr
    assert TOKEN not in r.stdout + r.stderr
    assert origin_state(origin).get("parked") is None
    assert files_holding(tmp_path, TOKEN) == []


# ── C3: a run that moved nothing parks no-progress, after one attempt ────────

def test_c3_a_tool_that_exits_without_a_transition_parks_no_progress_once(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    r = run(tmp_path, repo, "--until", "CODE")
    assert r.returncode == 0, r.stdout + r.stderr
    assert starts(tmp_path) == 1
    attempts = runs(repo)
    assert len(attempts) == 1 and attempts[0]["outcome"] == "no_progress", attempts
    parked = origin_state(origin)["parked"]
    assert parked["reason"] == "no-progress", parked
    assert origin_state(origin).get("owner") is None
    # The run's output is in its log, outside what is committed.
    assert (repo / ".daw-work" / "runs" / ("%s-1.log" % TICKET)).exists()


def test_c3_a_tool_that_fails_parks_error(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    r = run(tmp_path, repo, FAKE_TOOL_EXIT=3)
    assert r.returncode == 0, r.stdout + r.stderr
    assert [a["outcome"] for a in runs(repo)] == ["failed"]
    assert origin_state(origin)["parked"]["reason"] == "error"


# ── C4: .daw-stop stops the tool, the outcome is stopped, it is released ─────

def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open("/proc/%d/stat" % pid) as fh:
            return fh.read().split()[2] != "Z"
    except OSError:
        return True


def test_c4_a_stop_file_created_during_the_run_stops_the_tool_and_releases(tmp_path, env):
    import time
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    began = time.monotonic()
    r = run(tmp_path, repo, FAKE_TOOL_TOUCH_STOP=1, FAKE_TOOL_SLEEP=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert time.monotonic() - began < 40, "the tool was waited for, not stopped"
    pid = int((tmp_path / "log" / "pids").read_text().split()[1])
    assert not alive(pid), "the tool still runs"
    attempts = runs(repo)
    assert [a["outcome"] for a in attempts] == ["stopped"], attempts
    on_origin = origin_state(origin)
    assert on_origin["parked"]["reason"] == "stopped", on_origin["parked"]
    assert on_origin.get("owner") is None


def test_c4_a_stop_file_already_there_starts_no_tool(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    (repo / ".daw-stop").write_text("")
    r = run(tmp_path, repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert starts(tmp_path) == 0
    assert origin_state(origin)["parked"]["reason"] == "stopped"
    assert origin_state(origin).get("owner") is None


# ── C5: a ticket someone else owns is refused, naming them, and nothing runs ─

def test_c5_a_ticket_owned_by_another_session_is_refused_and_no_tool_starts(tmp_path, env):
    import daw_lease
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "checkout", "-q", BRANCH)
    live = other / ".daw-sessions" / "harness" / "session-a.json"
    live.parent.mkdir(parents=True)
    live.write_text(json.dumps({"pid": os.getpid(),
                                "pid_started": daw_lease.ProcessTable().started(os.getpid())}))
    daw_lease.take(str(other), TICKET, "session-a", spawn=None)
    r = run(tmp_path, repo, FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "taken by t <t@t> (session session-a" in r.stderr, r.stderr
    assert starts(tmp_path) == 0
    assert origin_state(origin)["owner"]["session"] == "session-a"
    assert not runs(repo)
    # The refused run leaves no record of a live session of its own behind.
    assert not list((repo / ".daw-sessions" / "harness").glob("run-*.json")) \
        if (repo / ".daw-sessions" / "harness").exists() else True


def test_c5_a_reservation_lost_during_the_run_stops_it_and_is_not_released(tmp_path, env):
    import threading
    import time
    import daw_run
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    bindir = fake_tool(tmp_path)
    run_env = {k: v for k, v in os.environ.items() if not k.startswith(("DAW_", "FAKE_TOOL_"))}
    run_env.update(PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                   FAKE_TOOL_LOG=str(tmp_path / "log"), FAKE_TOOL_SLEEP="60")
    got = {}
    runner = threading.Thread(target=lambda: got.update(said=daw_run.run(
        str(repo), TICKET, env=run_env, poll=0.2, owner_every=0.5, say=lambda _: None)))
    runner.start()
    for _ in range(200):
        if starts(tmp_path):
            break
        time.sleep(0.1)
    assert starts(tmp_path) == 1
    # Another session takes the ticket on origin while the tool runs.
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "checkout", "-q", BRANCH)
    st = json.loads((other / STATE).read_text())
    st["owner"] = dict(st["owner"], session="session-b", who="someone <s@s>")
    (other / STATE).write_text(json.dumps(st, indent=2) + "\n")
    git(other, "commit", "-q", "-am", "taken over")
    git(other, "push", "-q", "origin", BRANCH)
    runner.join(60)
    assert not runner.is_alive(), "the run did not stop"
    assert "taken by another session" in got.get("said", ""), got
    on_origin = origin_state(origin)
    assert on_origin["owner"]["session"] == "session-b", on_origin["owner"]
    assert on_origin.get("parked") is None


# ── C6: the worker's token is in no file, and the ticket parks error ─────────

def files_holding(top, value):
    """Every file under `top` whose bytes hold `value`, and every git history
    of a repository under it that does (objects are compressed on disk)."""
    found = []
    for root, _, files in os.walk(str(top)):
        for name in files:
            path = os.path.join(root, name)
            try:
                with open(path, "rb") as fh:
                    if value.encode() in fh.read():
                        found.append(path)
            except OSError:
                continue
    for repo in (top / "repo", top / "origin.git"):
        log = subprocess.run(["git", "-C", str(repo), "log", "-p", "--all"],
                             capture_output=True, text=True).stdout
        if value in log:
            found.append("%s's history" % repo.name)
    return found


def test_c6_a_token_in_the_tools_output_lands_nowhere_and_parks_error(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    r = run(tmp_path, repo, "--until", "PLAN", DAW_GITHUB_TOKEN=TOKEN,
            FAKE_TOOL_PRINT="pushing with %s now" % TOKEN, FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0, r.stdout + r.stderr
    assert TOKEN not in r.stdout + r.stderr
    parked = origin_state(origin)["parked"]
    assert parked["reason"] == "error", parked
    assert "DAW_GITHUB_TOKEN" in parked["detail"] and "stdout" in parked["detail"], parked
    assert TOKEN not in json.dumps(parked)
    assert len(runs(repo)) == 1
    log = (repo / ".daw-work" / "runs" / ("%s-1.log" % TICKET)).read_text()
    assert "pushing with [redacted: DAW_GITHUB_TOKEN] now" in log, log
    assert files_holding(tmp_path, TOKEN) == []


def test_c6_a_token_in_a_file_the_run_wrote_is_replaced_and_parks_error(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    r = run(tmp_path, repo, "--until", "PLAN", DAW_GITHUB_TOKEN=TOKEN,
            FAKE_TOOL_WRITE="notes.txt=token: %s" % TOKEN, FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0, r.stdout + r.stderr
    parked = origin_state(origin)["parked"]
    assert parked["reason"] == "error", parked
    assert "DAW_GITHUB_TOKEN" in parked["detail"] and "the file notes.txt" in parked["detail"]
    assert (repo / "notes.txt").read_text() == "token: [redacted: DAW_GITHUB_TOKEN]\n"
    assert files_holding(tmp_path, TOKEN) == []


def in_process_env(tmp_path, **fake):
    bindir = fake_tool(tmp_path)
    run_env = {k: v for k, v in os.environ.items() if not k.startswith(("DAW_", "FAKE_TOOL_"))}
    run_env.update(PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                   FAKE_TOOL_LOG=str(tmp_path / "log"))
    run_env.update({k: str(v) for k, v in fake.items()})
    return run_env


def test_c3_a_run_that_times_out_parks_error_and_releases(tmp_path, env, monkeypatch):
    import daw_run
    import headless
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    monkeypatch.setattr(headless, "timeout_minutes", lambda root: 0.05)     # 3 seconds
    said = daw_run.run(str(repo), TICKET, env=in_process_env(tmp_path, FAKE_TOOL_SLEEP=60),
                       poll=0.2, say=lambda _: None)
    assert starts(tmp_path) == 1
    assert [a["outcome"] for a in runs(repo)] == ["timed_out"], runs(repo)
    parked = origin_state(origin)["parked"]
    assert parked["reason"] == "error" and "timed out" in parked["detail"], parked
    assert "timed out" in said, said
    assert origin_state(origin).get("owner") is None


def test_c5_a_take_that_fails_unexpectedly_leaves_no_live_session_behind(tmp_path, env,
                                                                         monkeypatch):
    import daw_lease
    import daw_run
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")

    def broken(*args, **kw):
        raise RuntimeError("the disk went away")

    monkeypatch.setattr(daw_lease, "take", broken)
    with pytest.raises(RuntimeError):
        daw_run.run(str(repo), TICKET, env=in_process_env(tmp_path), say=lambda _: None)
    harness = repo / ".daw-sessions" / "harness"
    assert not (harness.exists() and list(harness.glob("run-*.json")))
    assert starts(tmp_path) == 0


# ── C7: fake tools, bare repositories, no model; each rule has its fault ─────

def test_c7_a_tool_the_organization_does_not_allow_is_refused_before_anything(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot",
                               config="version: 2\nrun:\n  tools: [codex]\n  tool: codex\n")
    r = run(tmp_path, repo, "--tool", "claude")
    assert r.returncode == 2 and "`claude` is not one of the tools" in r.stderr, r.stderr
    assert starts(tmp_path) == 0
    assert origin_state(origin).get("owner") is None


def test_c7_a_tool_whose_hooks_do_not_load_headless_is_refused(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    r = run(tmp_path, repo, "--tool", "codex")
    assert r.returncode == 2 and "hooks do not load headless" in r.stderr, r.stderr
    assert starts(tmp_path) == 0


def test_c7_the_prompt_is_fixed_code_and_never_names_autonomy():
    import daw_run
    prompt = daw_run.build_prompt(ROOT, TICKET, "CODE")
    assert prompt == daw_run.PROMPT.format(ticket=TICKET, phase="CODE",
                                           rules="daw/rules/code.instructions.md")
    assert "autonomy" not in prompt.lower() and "autopilot" not in prompt.lower()
    with pytest.raises(daw_run.Refused):
        daw_run.build_prompt(ROOT, "FEAT-007; rm -rf /", "CODE")


# The faults of #112 in scripts/mutate.py, each killed by a test above.
RULES_112 = (
    "daw run ignores the stop file",
    "daw run does not release the ticket at its end",
    "daw run writes the tool's output without redacting it",
    "daw run leaves a credential in a file the run wrote",
    "daw run journals nothing for a run that moved nothing",
    "daw run takes the next arrow under step-by-step without an approval",
    "unpark --approve does not write the person's turn",
    "unpark --approve seals a proposal changed after its park",
    "daw run goes on with a ticket another session owns",
    "daw run writes the person's turn itself",
    "daw run never notices a reservation lost during the run",
    "a run's stop is never asked while the tool runs",
    "daw run starts a tool outside run.tools",
    "an approval park seals a proposal longer than the detail it shows",
    "daw run reports a park that did not land as made",
    "daw run does not park a run that timed out",
    "daw run leaves its live session behind when the take fails unexpectedly",
)


def test_c7_every_rule_of_daw_run_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    import re
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in RULES_112 if r not in listed]
    assert not missing, "rules of #112 with no fault in scripts/mutate.py: %s" % missing


def test_c7_the_tests_run_fake_tools_on_bare_repositories_and_no_model():
    with open(os.path.abspath(__file__), encoding="utf-8") as fh:
        src = fh.read()
    assert '"init", "-q", "--bare"' in src, "every test pushes to a bare origin of its own"
    assert "fake_tool.py" in src and 'env["PATH"] = str(bindir)' in src
    with open(FAKE, encoding="utf-8") as fh:
        fake = fh.read()
    for knob in ("FAKE_TOOL_TRANSITION", "FAKE_TOOL_PARK", "FAKE_TOOL_PRINT",
                 "FAKE_TOOL_TOUCH_STOP"):
        assert knob in fake, "the fake tool does not do %s" % knob
    import re
    assert not re.search(r"""\[\s*["'](gh|az|claude|codex|opencode)["']""", src), \
        "a test starts a real tool"


# ── Autonomy is a person's: `daw new --autonomy` records it for CLASSIFY ─────

def test_daw_new_records_the_persons_autonomy_in_the_ticket_record(tmp_path, env):
    import daw_tickets
    origin = make_origin(tmp_path)
    repo = tmp_path / "repo"
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    r = daw(repo, "new", "--tier", "FEATURE", "--title", "the catalog", "--autonomy",
            "autopilot")
    assert r.returncode == 0, r.stdout + r.stderr
    ticket = r.stdout.splitlines()[0]
    text = git(origin, "show", "daw/tickets:%s/%s.md" % (daw_tickets.FOLDER, ticket))
    assert "- Autonomy: autopilot" in text, text
    assert daw_tickets.parse(text + "\n")["autonomy"] == "autopilot"
    r = daw(repo, "new", "--tier", "FEATURE", "--title", "another", "--autonomy", "minimal")
    assert r.returncode == 2


def test_daw_report_lists_each_run_with_its_phases_outcome_and_duration(tmp_path, env):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot")
    r = run(tmp_path, repo, "--until", "PLAN", FAKE_TOOL_TRANSITION="next")
    assert r.returncode == 0, r.stdout + r.stderr
    rep = daw(repo, "report", TICKET)
    assert rep.returncode == 0, rep.stderr
    assert "Runs" in rep.stdout and "1. DEFINE → PLAN  complete" in rep.stdout, rep.stdout
    rep = daw(repo, "report", TICKET, "--json")
    got = json.loads(rep.stdout)["runs"]
    assert [(g["phase_before"], g["phase_after"], g["outcome"]) for g in got] == [
        ("DEFINE", "PLAN", "complete")], got
    assert isinstance(got[0]["seconds"], int)
