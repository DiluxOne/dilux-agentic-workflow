"""#109: the stops are machine-readable: `parked`, the counters, and retry limits.

Every test runs on a temporary repository with a local bare repository
standing in for origin. The scripts run as subprocesses (the validators, the
hooks, `daw park` and `daw unpark`) or as module calls (`daw_park.record_run`,
which `daw run` will call). No model, no network.
"""
import hashlib
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
DAW = os.path.join(SCRIPTS, "daw.py")
HOOK = os.path.join(SCRIPTS, "hook-gate.py")
VALIDATE_SPEC = os.path.join(SCRIPTS, "validate_spec.py")
VALIDATE_PRD = os.path.join(SCRIPTS, "validate_prd.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
TICKET = "FEAT-007"
BRANCH = "feat/FEAT-007-product-catalog"
STATE = "daw/tickets/FEAT-007/state.json"
JOURNAL = "daw/tickets/FEAT-007/journal.jsonl"

sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from registry_seed import seed  # noqa: E402
import daw_park  # noqa: E402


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
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "seed"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    (work / "README.md").write_text("# project\n")
    (work / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "init")
    git(work, "remote", "add", "origin", str(origin))
    git(work, "push", "-q", "origin", "main")
    return origin


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args, "--repo", str(repo)],
                          capture_output=True, text=True, cwd=str(repo))


def open_ticket(tmp_path, config=None):
    """FEAT-007 in DEFINE on its branch, pushed to a bare origin."""
    origin = make_origin(tmp_path)
    repo = tmp_path / "repo"
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    if config is not None:
        (repo / ".daw").mkdir(exist_ok=True)
        (repo / ".daw" / "config.yml").write_text(config)
        git(repo, "add", ".daw/config.yml")
        git(repo, "commit", "-q", "-m", "config")
        git(repo, "push", "-q", "origin", "main")
    seed(repo, TICKET)
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text("Nothing to report.\n")
    r = transition(repo, "--to", "DEFINE", "--type", "FEAT", "--ticket", TICKET,
                   "--title", "the ticket", "--branch-name", "product-catalog",
                   "--action", "classified: a feature", "--write")
    assert r.returncode == 0, r.stderr
    return origin, repo


def state(repo):
    return json.loads((repo / STATE).read_text())


def origin_state(origin):
    return json.loads(git(origin, "show", "%s:%s" % (BRANCH, STATE)))


def journal(repo):
    path = repo / JOURNAL
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def failing_spec(repo):
    path = repo / "docs" / "daw" / "specs" / "spec-FEAT-007.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Spec\n\nnothing a validator would pass.\n")
    return path


def validate(script, repo, path, *extra):
    return subprocess.run([sys.executable, script, str(path), "--tier", "FEAT", *extra],
                          capture_output=True, text=True, cwd=str(repo))


# ── C1: a spec that fails three times parks the ticket ───────────────────────

def test_c1_the_third_failure_parks_gate_limit_and_refuses_the_next_edge(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    spec = failing_spec(repo)
    for n in range(1, 4):
        r = validate(VALIDATE_SPEC, repo, spec)
        assert r.returncode == 2, r.stdout + r.stderr
        if n < 3:
            assert state(repo).get("parked") is None, n
    first_fail = next(l for l in r.stdout.splitlines() if "❌" in l).strip()
    parked = state(repo)["parked"]
    assert parked["reason"] == "gate-limit", parked
    assert first_fail[:80] in parked["detail"], (first_fail, parked)
    assert parked["needs"] == "owner" and parked["by"] and parked["at"]
    # The park is pushed: origin's copy is the one that counts.
    assert origin_state(origin)["parked"]["reason"] == "gate-limit"
    attempts = [j for j in journal(repo) if j.get("record") == "attempt"
                and j.get("scope") == "gate"]
    assert [a["outcome"] for a in attempts] == ["failed"] * 3, attempts
    assert any(j.get("record") == "park" and j.get("reason") == "gate-limit"
               for j in journal(repo))
    # The next forward transition is refused, naming the reason.
    r = transition(repo, "--to", "PLAN", "--action", "defined", "--write")
    assert r.returncode != 0
    said = r.stdout + r.stderr
    assert "FEAT-007 is parked: gate-limit" in said, said
    assert "daw unpark FEAT-007" in said, said
    assert state(repo)["phase"] == "DEFINE"


def test_c1_a_parked_ticket_can_still_be_set_aside(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    spec = failing_spec(repo)
    for _ in range(3):
        validate(VALIDATE_SPEC, repo, spec)
    assert state(repo)["parked"]["reason"] == "gate-limit"
    r = transition(repo, "--to", "IDLE", "--action", "pause: waiting on a person", "--write")
    assert r.returncode == 0, r.stdout + r.stderr
    paused = json.loads(git(repo, "show", "%s:%s" % (BRANCH, STATE)))
    # A pause sets the ticket aside and answers nothing: it stays parked, so
    # a pause and a resume is no way past the limit.
    assert paused["phase"] == "IDLE", paused
    assert paused["parked"]["reason"] == "gate-limit", paused
    # …and the resume that picks it up is refused until it is unparked.
    r = transition(repo, "--resume", TICKET, "--write")
    assert r.returncode != 0, r.stdout + r.stderr
    assert "FEAT-007 is parked: gate-limit" in r.stdout + r.stderr, r.stdout + r.stderr
    r = daw(repo, "unpark", TICKET, "--answer", "the spec is fixed")
    assert r.returncode == 0, r.stdout + r.stderr
    r = transition(repo, "--resume", TICKET, "--write")
    assert r.returncode == 0, r.stdout + r.stderr
    assert state(repo)["phase"] == "DEFINE" and state(repo).get("parked") is None


def test_c1_check_mode_records_no_attempt(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    spec = failing_spec(repo)
    for _ in range(4):
        validate(VALIDATE_SPEC, repo, spec, "--check")
    assert not [j for j in journal(repo) if j.get("record") == "attempt"]
    assert state(repo).get("parked") is None


def test_c1_a_state_without_parked_stays_valid():
    import daw_state
    base = {"phase": "DEFINE", "history": []}
    assert daw_state.validate_schema(base) == []
    assert daw_state.validate_schema(dict(base, parked=None)) == []
    good = {"reason": "question", "detail": "Which currency?", "at": "2026-01-01T00:00:00Z",
            "by": "t <t@t>", "needs": "owner"}
    assert daw_state.validate_schema(dict(base, parked=good)) == []
    assert daw_state.validate_schema(dict(base, parked=dict(good, reason="bored")))


# ── C2: a block whose review fails three rounds parks the ticket ─────────────

def post_hook(repo):
    return subprocess.run([sys.executable, HOOK, "--mode", "post", "--graph", GRAPH,
                           "--repo", str(repo)], capture_output=True, text=True,
                          cwd=str(repo), stdin=subprocess.DEVNULL)


def review(repo, n, text):
    (repo / ".daw-work" / ("review-block-%d.md" % n)).write_text(text)


def test_c2_the_third_failed_round_of_a_block_parks_review_limit(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    review(repo, 2, "verifier: FAIL — the test of AC-01 never failed\narch: PASS\n")
    r = post_hook(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    # Writing the same content again is not a new round, and neither is a
    # call that wrote nothing.
    review(repo, 2, "verifier: FAIL — the test of AC-01 never failed\narch: PASS\n")
    post_hook(repo)
    post_hook(repo)
    rounds = [j for j in journal(repo) if j.get("scope") == "review"]
    assert [(j["key"], j["outcome"]) for j in rounds] == [("block 2", "failed")], rounds
    # A passing review is a round, and not a failed one.
    review(repo, 2, "verifier: PASS — no failing test left\narch: PASS\n")
    post_hook(repo)
    review(repo, 2, "verifier: PASS\narch: FAILED — the module reaches into another's tables\n")
    post_hook(repo)
    assert state(repo).get("parked") is None
    review(repo, 2, "verifier: ❌ AC-02 untested\narch: PASS\n")
    r = post_hook(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    parked = state(repo)["parked"]
    assert parked["reason"] == "review-limit", parked
    assert "block 2" in parked["detail"], parked
    assert origin_state(origin)["parked"]["reason"] == "review-limit"
    assert "FEAT-007 is parked: review-limit" in r.stdout + r.stderr
    rounds = [j for j in journal(repo) if j.get("scope") == "review"]
    assert [j["outcome"] for j in rounds] == ["failed", "complete", "failed", "failed"]
    assert all(len(j["digest"]) == 64 for j in rounds)


def test_c2_review_rounds_follow_the_config(tmp_path, env):
    origin, repo = open_ticket(tmp_path, config="version: 2\nlimits:\n  review-rounds: 1\n")
    review(repo, 1, "verifier: FAIL — nothing tested\narch: PASS\n")
    post_hook(repo)
    assert state(repo)["parked"]["reason"] == "review-limit"


# ── C3: daw park --question, daw unpark --answer ─────────────────────────────

def test_c3_park_a_question_and_unpark_it_with_the_answer(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    r = daw(repo, "park", TICKET, "--question", "Which currency?")
    assert r.returncode == 0, r.stdout + r.stderr
    parked = state(repo)["parked"]
    assert parked["reason"] == "question" and parked["detail"] == "Which currency?", parked
    assert parked["needs"] == "owner" and parked["by"] == "t <t@t>"
    assert origin_state(origin)["parked"] == parked
    # Only the ticket's folder went into the commit.
    assert git(repo, "show", "--name-only", "--format=", "HEAD").splitlines() == [
        JOURNAL, STATE]
    # Waiting on a person, the ticket does not move forward.
    r = transition(repo, "--to", "PLAN", "--action", "defined", "--write")
    assert r.returncode != 0 and "FEAT-007 is parked: question — Which currency?" in r.stderr

    r = daw(repo, "unpark", TICKET, "--answer", "ARS")
    assert r.returncode == 0, r.stdout + r.stderr
    assert state(repo).get("parked") is None
    assert origin_state(origin).get("parked") is None
    said = [j for j in journal(repo) if j.get("record") == "answer"]
    assert len(said) == 1 and said[0]["answer"] == "ARS" and said[0]["reason"] == "question"
    import daw_park
    assert daw_park.answers(str(repo), TICKET)[-1]["answer"] == "ARS"
    assert daw_park.latest_answer(str(repo), TICKET)["answer"] == "ARS"


def test_c3_unpark_refuses_what_is_not_parked_and_a_park_needs_its_text(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    r = daw(repo, "unpark", TICKET, "--answer", "ARS")
    assert r.returncode == 2 and "FEAT-007 is not parked" in r.stderr, r.stderr
    r = daw(repo, "park", TICKET, "--question", "   ")
    assert r.returncode == 2, r.stdout + r.stderr
    assert state(repo).get("parked") is None
    daw(repo, "park", TICKET, "--question", "Which currency?")
    r = daw(repo, "unpark", TICKET, "--approve")
    assert r.returncode == 2 and "--answer" in r.stderr, r.stderr
    assert state(repo)["parked"]["reason"] == "question"


def test_c3_the_session_boot_reads_the_answer_from_the_journal(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    daw(repo, "park", TICKET, "--question", "Which currency?")
    daw(repo, "unpark", TICKET, "--answer", "ARS")
    boot = os.path.join(SCRIPTS, "session-boot.py")
    r = subprocess.run([sys.executable, boot, "--repo", str(repo), "--method",
                        os.path.join(ROOT, "daw")], capture_output=True, text=True,
                       cwd=str(repo), stdin=subprocess.DEVNULL)
    assert "ARS" in r.stdout and "Which currency?" in r.stdout, r.stdout + r.stderr


def test_c3_a_go_back_is_parked_and_approved_through_daw(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    text = "ask: DEFINE -> CLASSIFY? the tier looks wrong: is this a FIX?"
    (repo / ".daw-work" / "goback-proposal.txt").write_text(text + "\n")
    r = daw(repo, "park", TICKET, "--go-back")
    assert r.returncode == 0, r.stdout + r.stderr
    parked = state(repo)["parked"]
    assert parked["reason"] == "go-back" and parked["detail"] == text
    park = [j for j in journal(repo) if j.get("record") == "park"][-1]
    assert park["digest"] == hashlib.sha256(text.encode()).hexdigest()
    r = daw(repo, "unpark", TICKET, "--approve")
    assert r.returncode == 0, r.stdout + r.stderr
    import daw_park
    assert daw_park.approved(str(repo), TICKET, text + "\n")
    assert not daw_park.approved(str(repo), TICKET, "ask: DEFINE -> CLASSIFY? something else")


def test_c3_the_go_back_gate_takes_the_journaled_approval_of_those_bytes(tmp_path, env):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "vt_park", os.path.join(SCRIPTS, "validate-transition.py"))
    vt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vt)
    origin, repo = open_ticket(tmp_path)
    graph = vt.graph_for(GRAPH, state(repo))
    (repo / ".daw-sessions" / "turn").write_text("1")
    text = "ask: PLAN -> DEFINE? the spec found a gap in the change: drop AC-03?"
    (repo / ".daw-work" / "goback-proposal.txt").write_text(text + "\n")
    old = dict(state(repo), phase="PLAN")
    new = dict(old, phase="DEFINE", history=old["history"] + [
        {"timestamp": "2099-01-01T00:00:00Z", "from": "PLAN", "to": "DEFINE",
         "action": "back: AC-03", "ticket": TICKET, "tier": "FEAT", "graph": old["graph"],
         "steps": old["steps"]}])
    assert "has not been in front of the user" in vt.goback_gate(str(repo), old, new, graph)
    assert daw(repo, "park", TICKET, "--go-back").returncode == 0
    assert daw(repo, "unpark", TICKET, "--approve").returncode == 0
    assert vt.goback_gate(str(repo), old, new, graph) is None
    # Another question is not approved by that approval.
    (repo / ".daw-work" / "goback-proposal.txt").write_text(text + " And AC-04?\n")
    assert "has not been in front of the user" in vt.goback_gate(str(repo), old, new, graph)


# ── C4: an unpark of gate-limit starts the counter at zero ───────────────────

def test_c4_after_a_gate_limit_unpark_the_counter_starts_at_zero(tmp_path, env):
    import daw_park
    origin, repo = open_ticket(tmp_path)
    spec = failing_spec(repo)
    key = "docs/daw/specs/spec-FEAT-007.md"
    for _ in range(3):
        validate(VALIDATE_SPEC, repo, spec)
    assert state(repo)["parked"]["reason"] == "gate-limit"
    assert daw_park.failures(str(repo), TICKET, "gate", key) == 3
    r = daw(repo, "unpark", TICKET, "--answer", "drop the threat section, it is a FIX")
    assert r.returncode == 0, r.stdout + r.stderr
    assert daw_park.failures(str(repo), TICKET, "gate", key) == 0
    validate(VALIDATE_SPEC, repo, spec)
    assert daw_park.failures(str(repo), TICKET, "gate", key) == 1
    validate(VALIDATE_SPEC, repo, spec)
    assert state(repo).get("parked") is None
    validate(VALIDATE_SPEC, repo, spec)
    assert state(repo)["parked"]["reason"] == "gate-limit"
    # Nothing was deleted: the journal keeps all six failures.
    assert len([j for j in journal(repo) if j.get("scope") == "gate"]) == 6


def test_c4_another_reason_unparked_does_not_reset_the_gate_counter(tmp_path, env):
    import daw_park
    origin, repo = open_ticket(tmp_path)
    spec = failing_spec(repo)
    for _ in range(2):
        validate(VALIDATE_SPEC, repo, spec)
    daw(repo, "park", TICKET, "--question", "Which currency?")
    daw(repo, "unpark", TICKET, "--answer", "ARS")
    assert daw_park.failures(str(repo), TICKET, "gate", "docs/daw/specs/spec-FEAT-007.md") == 2
    validate(VALIDATE_SPEC, repo, spec)
    assert state(repo)["parked"]["reason"] == "gate-limit"


# ── C5: a run that moved nothing is no_progress, and parks ───────────────────

def test_c5_a_clean_run_with_no_transition_is_no_progress_and_parks(tmp_path, env):
    import daw_park
    origin, repo = open_ticket(tmp_path)
    got = daw_park.record_run(str(repo), TICKET, "complete", 600, "DEFINE", "DEFINE")
    assert got == {"outcome": "no_progress", "parked": "no-progress"}, got
    parked = state(repo)["parked"]
    assert parked["reason"] == "no-progress" and parked["needs"] == "owner", parked
    assert origin_state(origin)["parked"]["reason"] == "no-progress"
    runs = [j for j in journal(repo) if j.get("scope") == "run"]
    assert len(runs) == 1 and runs[0]["outcome"] == "no_progress", runs
    assert runs[0]["seconds"] == 600 and runs[0]["key"] == TICKET


def test_c5_a_run_that_moved_parks_nothing_and_each_outcome_parks_its_reason(tmp_path, env):
    import daw_park
    origin, repo = open_ticket(tmp_path)
    got = daw_park.record_run(str(repo), TICKET, "complete", 60, "CLASSIFY", "DEFINE")
    assert got == {"outcome": "complete", "parked": None}, got
    assert state(repo).get("parked") is None
    # The run's record is committed and pushed even when nothing parks.
    assert any(j.get("scope") == "run" for j in
               (json.loads(l) for l in git(origin, "show", "%s:%s" % (BRANCH, JOURNAL))
                .splitlines()))
    for outcome, reason in (("stopped", "stopped"), ("failed", "error")):
        got = daw_park.record_run(str(repo), TICKET, outcome, 60, "DEFINE", "DEFINE")
        assert got == {"outcome": outcome, "parked": reason}, got
        assert state(repo)["parked"]["reason"] == reason
        assert daw(repo, "unpark", TICKET, "--answer", "go on").returncode == 0
    with pytest.raises(ValueError):
        daw_park.record_run(str(repo), TICKET, "running", 1, "DEFINE", "DEFINE")


# ── C9: the ticket's minutes are the runs' minutes ───────────────────────────

def test_c9_runs_that_add_up_to_the_limit_park_time_limit(tmp_path, env):
    import daw_park
    origin, repo = open_ticket(tmp_path, config="version: 2\nlimits:\n  ticket-minutes: 180\n")
    phases = ("DEFINE", "PLAN", "CODE", "VERIFY")
    for n in range(2):
        got = daw_park.record_run(str(repo), TICKET, "complete", 60 * 60, phases[n],
                                  phases[n + 1])
        assert got["parked"] is None, (n, got)
    got = daw_park.record_run(str(repo), TICKET, "complete", 60 * 60, "CODE", "VERIFY")
    assert got == {"outcome": "complete", "parked": "time-limit"}, got
    parked = state(repo)["parked"]
    assert parked["reason"] == "time-limit" and "180" in parked["detail"], parked
    # An unpark from time-limit starts the minutes again.
    assert daw(repo, "unpark", TICKET, "--answer", "one more hour").returncode == 0
    assert daw_park.run_seconds(str(repo), TICKET) == 0
    got = daw_park.record_run(str(repo), TICKET, "complete", 60 * 60, "VERIFY", "CLOSEOUT")
    assert got["parked"] is None


def test_c9_an_interactive_session_is_never_parked_by_time(tmp_path, env):
    import daw_park
    origin, repo = open_ticket(tmp_path, config="version: 2\nlimits:\n  ticket-minutes: 1\n")
    # Hours of turns and stops: the hooks of an interactive session record
    # them, and none is a run.
    for mode in ("turn", "stop", "turn", "stop"):
        r = subprocess.run([sys.executable, HOOK, "--mode", mode, "--graph", GRAPH,
                            "--repo", str(repo)], capture_output=True, text=True,
                           cwd=str(repo), stdin=subprocess.DEVNULL)
        assert r.returncode == 0, r.stderr
    with open(repo / JOURNAL, "a") as fh:
        fh.write(json.dumps({"record": "turn", "ticket": TICKET, "at": "2026-01-01T03:00:00Z",
                             "idle_since": "2026-01-01T00:00:00Z"}) + "\n")
    assert daw_park.run_seconds(str(repo), TICKET) == 0
    assert not [j for j in journal(repo) if j.get("scope") == "run"]
    assert state(repo).get("parked") is None


# ── C6: the limit is the organization's, and F-PRD-LOOP reads it ─────────────

def _plain_repo(path, config):
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / ".daw").mkdir()
    (path / ".daw" / "config.yml").write_text(config)
    return path


@pytest.mark.parametrize("key", ["gate-attempts", "review-rounds", "ticket-minutes"])
def test_c6_a_repository_cannot_raise_a_limit_above_the_organizations(tmp_path, env, key):
    org = _plain_repo(tmp_path / "workspace", "version: 2\nlimits:\n  %s: 3\n" % key)
    repo = _plain_repo(tmp_path / "member", "version: 2\nlimits:\n  %s: 4\n" % key)
    r = daw(repo, "config", "show", "--workspace", str(org))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "limits.%s" % key in r.stderr and "lower" in r.stderr, r.stderr
    # Lowering it is the repository's to do.
    (repo / ".daw" / "config.yml").write_text("version: 2\nlimits:\n  %s: 2\n" % key)
    r = daw(repo, "config", "show", "--workspace", str(org), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["limits.%s" % key] == {"value": 2, "level": "repository"}


def test_c6_a_refused_config_does_not_raise_the_limit(tmp_path, env):
    # The repository sets 2; the user's file sets a key only the organization
    # and the repository may set, so the config is refused. The validators
    # and the hook do not fall back to the schema's 3: no level is looser.
    repo = _plain_repo(tmp_path / "repo", "version: 2\nlimits:\n  gate-attempts: 2\n")
    (env / ".daw").mkdir()
    (env / ".daw" / "config.yml").write_text(
        "version: 2\nlimits:\n  gate-attempts: 9\n  review-rounds: 9\n")
    import daw_config
    with pytest.raises(daw_config.Invalid):
        daw_config.load(str(repo))
    got = daw_park.limits(str(repo))
    assert got["gate-attempts"] == 2, got
    assert got["review-rounds"] == 3 and got["ticket-minutes"] == 180, got
    row = _loop_row(validate(VALIDATE_PRD, repo, _prd(repo, 2)).stdout)
    assert "❌" in row and "the ceiling is 2" in row, row


def test_c6_a_tampered_record_does_not_raise_the_limit(tmp_path, env):
    origin, repo = open_ticket(tmp_path, config="version: 2\nlimits:\n  gate-attempts: 2\n")
    import daw_config
    import daw_state
    path = daw_state.config_path(str(repo), TICKET)
    rec = json.load(open(path, encoding="utf-8"))
    rec["effective"]["limits"]["gate-attempts"] = 7
    json.dump(rec, open(path, "w", encoding="utf-8"))
    with pytest.raises(daw_config.Tampered):
        daw_config.load(str(repo))
    assert daw_park.limits(str(repo))["gate-attempts"] == 2
    spec = failing_spec(repo)
    for _ in range(2):
        validate(VALIDATE_SPEC, repo, spec)
    assert state(repo)["parked"]["reason"] == "gate-limit"


def test_c6_a_limit_of_zero_is_refused(tmp_path, env):
    repo = _plain_repo(tmp_path / "repo", "version: 2\nlimits:\n  gate-attempts: 0\n")
    r = daw(repo, "config", "show")
    assert r.returncode == 2 and "gate-attempts" in r.stderr, r.stdout + r.stderr


def _prd(repo, loops):
    path = repo / "docs" / "prd.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("# PRD\n\n| Field | Value |\n|---|---|\n| PRD loops | %d |\n"
                    "| Loops since last human decision | %d |\n" % (loops, loops))
    return path


def _loop_row(out):
    return next(l for l in out.splitlines() if "F-PRD-LOOP" in l)


def test_c6_f_prd_loop_stops_at_the_configured_round(tmp_path, env):
    repo = _plain_repo(tmp_path / "repo", "version: 2\nlimits:\n  gate-attempts: 2\n")
    row = _loop_row(validate(VALIDATE_PRD, repo, _prd(repo, 1)).stdout)
    assert "✅" in row and "ceiling of 2" in row, row
    row = _loop_row(validate(VALIDATE_PRD, repo, _prd(repo, 2)).stdout)
    assert "❌" in row and "the ceiling is 2" in row, row
    # With no config the ceiling is today's: 3.
    plain = tmp_path / "plain"
    plain.mkdir()
    git(plain, "init", "-q", "-b", "main")
    row = _loop_row(validate(VALIDATE_PRD, plain, _prd(plain, 2)).stdout)
    assert "✅" in row and "ceiling of 3" in row, row
    row = _loop_row(validate(VALIDATE_PRD, plain, _prd(plain, 3)).stdout)
    assert "❌" in row, row


def test_c6_the_validators_hold_no_ceiling_of_their_own():
    for name in ("validate_prd.py", "validate_spec.py"):
        src = open(os.path.join(SCRIPTS, name), encoding="utf-8").read()
        assert "LOOP_CEILING" not in src, name
        assert "gate_limit(" in src, name


# ── C7: a corrupt state is reported parked: corrupt-state wherever listed ────

def own_record(repo):
    """FEAT-007's record with this repository's own row, as `daw new` writes it."""
    import daw_tickets as dt
    root = str(repo)
    remote, ref = dt.registry(root)
    tip = dt.fetch(root, remote, ref)
    path = "%s/%s.md" % (dt.FOLDER, TICKET)
    text = dt.render({"id": TICKET, "title": "the ticket", "tier": "FEAT",
                      "created-by": "t <t@t>", "created": "2026-01-01T00:00:00Z",
                      "parts": [{"repo": dt.repo_name(root), "depends": [],
                                 "status": "active"}]}, path)
    assert dt._push(root, remote, dt._commit(root, tip, {path: text}, "record")) is None
    dt.fetch(root, remote, ref)


def row(repo):
    import daw_tickets as dt
    dt.fetch(str(repo))
    return dt.load(str(repo), TICKET)["parts"][0]


def test_c7_a_corrupt_state_is_parked_corrupt_state_in_the_hook_the_report_and_the_row(
        tmp_path, env):
    import daw_park
    origin, repo = open_ticket(tmp_path)
    own_record(repo)
    broken = dict(state(repo), phase="SOMEWHERE")
    text = json.dumps(broken, indent=2) + "\n"
    (repo / STATE).write_text(text)

    r = post_hook(repo)
    said = r.stdout + r.stderr
    assert "FEAT-007 is parked: corrupt-state" in said, said
    parked = daw_park.parked_of(str(repo), TICKET)
    assert parked["reason"] == "corrupt-state" and "SOMEWHERE" in parked["detail"], parked
    # Never written into the broken file.
    assert (repo / STATE).read_text() == text
    # The record's row says it, and the part keeps its status.
    got = row(repo)
    assert got["parked"] == "corrupt-state" and got["status"] == "active", got
    # The report lists it.
    r = daw(repo, "report", TICKET)
    assert "parked: corrupt-state" in r.stdout, r.stdout + r.stderr
    r = daw(repo, "report", TICKET, "--json")
    assert json.loads(r.stdout)["parked"]["reason"] == "corrupt-state", r.stdout
    # A second call says it again without a second push of the record.
    pushes = git(origin, "rev-list", "--count", "daw/tickets")
    r = post_hook(repo)
    assert "corrupt" in r.stdout + r.stderr
    assert git(origin, "rev-list", "--count", "daw/tickets") == pushes


def test_c7_a_repaired_state_clears_the_corrupt_state_row(tmp_path, env):
    # Review of #149: the hook set the row to `corrupt-state` and nothing ever
    # cleared it once the state was repaired.
    origin, repo = open_ticket(tmp_path)
    own_record(repo)
    good = (repo / STATE).read_text()
    (repo / STATE).write_text(json.dumps(dict(state(repo), phase="SOMEWHERE"), indent=2) + "\n")
    post_hook(repo)
    assert row(repo)["parked"] == "corrupt-state"
    (repo / STATE).write_text(good)
    r = post_hook(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "parked" not in row(repo), row(repo)
    # Once: a later call pushes nothing more.
    pushes = git(origin, "rev-list", "--count", "daw/tickets")
    post_hook(repo)
    assert git(origin, "rev-list", "--count", "daw/tickets") == pushes


def test_c7_an_abandon_of_a_parked_ticket_clears_its_row(tmp_path, env):
    # Review of #149: an abandon clears `parked` in the state, and the
    # record's row kept saying `parked: question` for a dead ticket.
    origin, repo = open_ticket(tmp_path)
    own_record(repo)
    assert daw(repo, "park", TICKET, "--question", "Which currency?").returncode == 0
    assert row(repo)["parked"] == "question"
    r = transition(repo, "--to", "IDLE", "--action", "abandon: wrong idea", "--write")
    assert r.returncode == 0, r.stderr
    assert "parked" not in row(repo), row(repo)


def test_c7_a_park_shows_in_the_record_and_the_report_and_an_unpark_clears_them(
        tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    own_record(repo)
    assert daw(repo, "park", TICKET, "--question", "Which currency?").returncode == 0
    got = row(repo)
    assert got["parked"] == "question" and got["status"] == "active", got
    import daw_tickets as dt
    text = git(repo, "show", "refs/remotes/origin/daw/tickets:daw/tickets/FEAT-007.md")
    assert "| Repo | Depends on | Status | Parked |" in text
    assert "| active | parked: question |" in text, text
    assert "Which currency" not in text, "the record gets the reason, never the detail"
    r = daw(repo, "report", TICKET)
    assert "parked: question — Which currency?" in r.stdout, r.stdout
    assert daw(repo, "unpark", TICKET, "--answer", "ARS").returncode == 0
    assert "parked" not in row(repo)
    r = daw(repo, "report", TICKET, "--json")
    assert json.loads(r.stdout)["parked"] is None
    assert "parked:" not in daw(repo, "report", TICKET).stdout
    # A record written before the column reads as not parked.
    three = dt.parse(text.replace(" Parked |", "").replace("--------|\n", "\n", 1)
                     .replace(" parked: question |", ""), "r.md")
    assert "parked" not in three["parts"][0]


def test_c7_a_ticket_with_no_record_still_parks(tmp_path, env):
    origin, repo = open_ticket(tmp_path)          # the seeded record names another repo
    r = daw(repo, "park", TICKET, "--question", "Which currency?")
    assert r.returncode == 0, r.stdout + r.stderr
    assert state(repo)["parked"]["reason"] == "question"
    assert "row" in r.stderr, r.stderr


# ── C8: what the faults of scripts/mutate.py need the suite to see ───────────

def _vt():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "vt_park_c8", os.path.join(SCRIPTS, "validate-transition.py"))
    vt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vt)
    return vt


PARKED = {"reason": "question", "detail": "Which currency?", "at": "2026-01-01T00:00:00Z",
          "by": "t <t@t>", "needs": "owner"}


def _edge(old, src, dst, action):
    return dict(old, phase=dst, history=old["history"] + [
        {"timestamp": "2099-01-01T00:00:00Z", "from": src, "to": dst, "action": action,
         "ticket": TICKET, "tier": "FEATURE"}])


def test_c8_validate_itself_refuses_a_parked_tickets_forward_edge():
    vt = _vt()
    graph = json.load(open(GRAPH, encoding="utf-8"))
    old = {"phase": "DEFINE", "tier": "FEATURE", "ticket": TICKET, "gates": {"define": True},
           "history": [{"timestamp": "2026-01-01T00:00:00Z", "from": "CLASSIFY",
                        "to": "DEFINE", "action": "classified", "ticket": TICKET,
                        "tier": "FEATURE"}], "parked": PARKED}
    with pytest.raises(vt.Block) as why:
        vt.validate(old, _edge(old, "DEFINE", "PLAN", "defined"), graph)
    assert "FEAT-007 is parked: question — Which currency?" in str(why.value)
    assert "daw unpark FEAT-007" in str(why.value)
    # Unparked, the same edge is the graph's to judge, not the park's.
    free = dict(old, parked=None)
    try:
        vt.validate(free, _edge(free, "DEFINE", "PLAN", "defined"), graph)
    except vt.Block as exc:
        assert "parked" not in str(exc)


def _parked_define():
    return {"phase": "DEFINE", "tier": "FEATURE", "ticket": TICKET, "gates": {},
            "history": [{"timestamp": "2026-01-01T00:00:00Z", "from": "CLASSIFY",
                         "to": "DEFINE", "action": "classified", "ticket": TICKET,
                         "tier": "FEATURE"}], "parked": PARKED}


@pytest.mark.parametrize("parked", [None, dict(PARKED, detail="answered, honest")])
def test_c1_a_write_of_the_state_cannot_clear_or_change_parked(parked):
    # An in-phase write appends no history entry, and returned before any
    # check about `parked`: clearing it by hand made the stop a suggestion.
    vt = _vt()
    graph = json.load(open(GRAPH, encoding="utf-8"))
    old = _parked_define()
    with pytest.raises(vt.Block) as why:
        vt.validate(old, dict(old, parked=parked), graph, tool_name="Write")
    said = str(why.value)
    assert "parked" in said and "daw unpark FEAT-007" in said, said
    # Nor can a write park a ticket by hand: `daw park` is the one writer.
    free = dict(old, parked=None)
    with pytest.raises(vt.Block):
        vt.validate(free, dict(free, parked=PARKED), graph, tool_name="Edit")
    # Post mode's replay judges edges already taken, and `daw unpark` cleared it.
    vt.validate(old, dict(old, parked=None), graph, max_appended=None)


def test_c1_a_pause_keeps_parked_and_only_the_closeout_or_an_abandon_clears_it():
    import transition as tr
    graph = json.load(open(GRAPH, encoding="utf-8"))
    vt = _vt()
    old = _parked_define()
    paused = tr.build_next_state(old, "IDLE", "pause: waiting", {}, None)
    assert paused["parked"] == PARKED, paused
    vt.validate(old, paused, graph)
    # A pause that clears it is refused: a resume would walk past the limit.
    with pytest.raises(vt.Block) as why:
        vt.validate(old, dict(paused, parked=None), graph)
    assert "parked" in str(why.value)
    abandoned = tr.build_next_state(old, "IDLE", "abandon: wrong idea", {}, None)
    assert abandoned["parked"] is None
    vt.validate(old, abandoned, graph)


def test_c8_going_back_from_a_parked_ticket_stays_open():
    vt = _vt()
    graph = json.load(open(GRAPH, encoding="utf-8"))
    old = {"phase": "PLAN", "tier": "FEATURE", "ticket": TICKET, "gates": {},
           "history": [], "parked": PARKED}
    back = _edge(old, "PLAN", "DEFINE", "back: the change has a gap")
    vt._check_not_parked(old, back, back["history"][-1:], graph)
    pause = _edge(old, "PLAN", "IDLE", "pause: waiting")
    vt._check_not_parked(old, pause, pause["history"][-1:], graph)
    forward = _edge(old, "PLAN", "CODE", "planned")
    with pytest.raises(vt.Block):
        vt._check_not_parked(old, forward, forward["history"][-1:], graph)


def test_c8_f_spec_loop_stops_at_the_configured_round(tmp_path, env):
    repo = _plain_repo(tmp_path / "repo", "version: 2\nlimits:\n  gate-attempts: 2\n")
    path = repo / "docs" / "spec.md"
    path.parent.mkdir()
    for loops, mark in ((1, "✅"), (2, "❌")):
        path.write_text("# Spec\n\n| Field | Value |\n|---|---|\n| Spec loops | %d |\n"
                        "| Loops since last human decision | %d |\n" % (loops, loops))
        out = validate(VALIDATE_SPEC, repo, path).stdout
        loop = next(l for l in out.splitlines() if "F-SPEC-LOOP" in l)
        assert mark in loop and " 2" in loop, loop


# ── The agent cannot unpark its own ticket (#109, review of #149) ────────────

def shell_hook(repo, command, mode="commit", dialect="standard"):
    event = {"tool_name": "Bash", "tool_input": {"command": command}}
    return subprocess.run([sys.executable, HOOK, "--mode", mode, "--dialect", dialect,
                           "--graph", GRAPH, "--repo", str(repo)], input=json.dumps(event),
                          capture_output=True, text=True, cwd=str(repo))


@pytest.mark.parametrize("command", [
    "python3 .daw/scripts/daw.py unpark FEAT-007 --approve",
    "python3 .daw/scripts/daw.py park FEAT-007 --go-back && "
    "python3 .daw/scripts/daw.py unpark FEAT-007 --approve",
    "daw unpark FEAT-007 --answer \"go on\"",
    "python3 -c 'import daw_park; daw_park.unpark(\".\", \"FEAT-007\", approve=True)'",
    "cd .daw/scripts && python3 -c 'from daw_park import unpark'",
])
def test_the_agents_shell_cannot_unpark_and_its_approval_never_passes_the_gate(
        tmp_path, env, command):
    origin, repo = open_ticket(tmp_path)
    text = "ask: PLAN -> DEFINE? the spec found a gap in the change: drop AC-03?"
    (repo / ".daw-work" / "goback-proposal.txt").write_text(text + "\n")
    assert daw(repo, "park", TICKET, "--go-back").returncode == 0
    for mode, dialect in (("commit", "standard"), ("pre", "codex"), ("pre", "copilot")):
        r = shell_hook(repo, command, mode, dialect)
        assert r.returncode == 2, (mode, dialect, r.stdout + r.stderr)
        assert "`daw unpark` is a person's answer" in r.stdout + r.stderr
    # Refused, the command never ran: no approval is journaled, and the
    # go-back gate still waits for the user's seal.
    assert not [j for j in journal(repo) if j.get("record") == "answer"]
    vt = _vt()
    graph = vt.graph_for(GRAPH, state(repo))
    (repo / ".daw-sessions").mkdir(exist_ok=True)
    (repo / ".daw-sessions" / "turn").write_text("1")
    old = dict(state(repo), phase="PLAN")
    new = _edge(old, "PLAN", "DEFINE", "back: AC-03")
    assert "has not been in front of the user" in vt.goback_gate(str(repo), old, new, graph)


@pytest.mark.parametrize("command", [
    "python3 .daw/scripts/daw.py park FEAT-007 --question \"Which currency?\"",
    "python3 .daw/scripts/daw.py report FEAT-007",
    "git log --oneline",
])
def test_the_agents_shell_may_still_park_and_read(tmp_path, env, command):
    origin, repo = open_ticket(tmp_path)
    r = shell_hook(repo, command)
    assert "`daw unpark` is a person's answer" not in r.stdout + r.stderr


def test_a_refusal_of_a_parked_ticket_says_a_person_unparks_it():
    said = daw_park.remedy(TICKET, PARKED)
    assert "daw unpark FEAT-007" in said and "person" in said and "refused" in said, said


# ── A review file left by an earlier ticket is not a round of this one ───────

def test_a_review_written_before_the_ticket_began_is_not_counted(tmp_path, env):
    origin, repo = open_ticket(tmp_path, config="version: 2\nlimits:\n  review-rounds: 1\n")
    review(repo, 3, "verifier: FAIL — an earlier ticket's block\narch: PASS\n")
    old = 946684800                      # 2000-01-01: long before this ticket
    os.utime(repo / ".daw-work" / "review-block-3.md", (old, old))
    r = post_hook(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [j for j in journal(repo) if j.get("scope") == "review"]
    assert state(repo).get("parked") is None
    # Written again during this ticket, it is this ticket's round.
    review(repo, 3, "verifier: FAIL — this ticket's block\narch: PASS\n")
    post_hook(repo)
    assert state(repo)["parked"]["reason"] == "review-limit"


# ── A shell write of `parked` is caught by the post hook's replay ────────────

def _write_state(repo, st):
    (repo / STATE).write_text(json.dumps(st, indent=2) + "\n")


def test_a_shell_write_that_clears_parked_is_reported_by_the_post_hook(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    assert daw(repo, "park", TICKET, "--question", "Which currency?").returncode == 0
    r = post_hook(repo)
    assert "written by hand" not in r.stdout + r.stderr and \
        "cleared by hand" not in r.stdout + r.stderr, r.stdout + r.stderr
    # `jq '.parked = null'`: the pre-write hook never sees the shell.
    _write_state(repo, dict(state(repo), parked=None))
    r = post_hook(repo)
    assert "cleared by hand" in r.stdout + r.stderr, r.stdout + r.stderr
    # `daw unpark` clears it with the answer journaled, and the replay agrees.
    git(repo, "checkout", "--", STATE)
    assert state(repo)["parked"]["reason"] == "question"
    assert daw(repo, "unpark", TICKET, "--answer", "ARS").returncode == 0
    r = post_hook(repo)
    assert "by hand" not in r.stdout + r.stderr, r.stdout + r.stderr


def test_a_shell_write_that_sets_parked_is_reported_by_the_post_hook(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    _write_state(repo, dict(state(repo), parked=PARKED))
    r = post_hook(repo)
    assert "written by hand" in r.stdout + r.stderr, r.stdout + r.stderr


def test_the_replay_lets_the_end_of_a_parked_ticket_clear_it():
    vt = _vt()
    ended = dict(_parked_define(), parked=None, phase="IDLE")
    ended["history"] = ended["history"] + [
        {"timestamp": "2099-01-01T00:00:00Z", "from": "DEFINE", "to": "IDLE",
         "action": "abandon: wrong idea", "ticket": TICKET, "tier": "FEAT"}]
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        folder = os.path.join(d, "daw", "tickets", TICKET)
        os.makedirs(folder)
        with open(os.path.join(folder, "journal.jsonl"), "w") as fh:
            fh.write(json.dumps({"record": "park", "reason": "question",
                                 "detail": "Which currency?"}) + "\n")
        path = os.path.join(folder, "state.json")
        vt._check_parked_journaled(ended, path)
        paused = dict(ended, history=ended["history"][:-1] + [
            dict(ended["history"][-1], action="pause: waiting")])
        with pytest.raises(vt.Block):
            vt._check_parked_journaled(paused, path)


@pytest.mark.parametrize("text,failed", [
    ("verifier: failover covered, PASS\n", False),
    ("arch: rejects invalid input at the edge — PASS\n", False),
    ("verifier: FAIL — nothing tested\n", True),
    ("verifier: **FAILED**: AC-02\n", True),
    ("arch: Rejected, it reaches into another module\n", True),
    ("verifier: ❌ AC-02 untested\n", True),
])
def test_c2_a_failed_verdict_is_a_whole_word(text, failed):
    # Review of #149: a bare prefix counted `failover covered, PASS` a failure.
    assert (daw_park.review_failed(text) is not None) is failed
