"""#104: who works a ticket, across machines: take, the heartbeat, the lease.

Every test runs against a local bare repository standing in for origin and two
clones standing in for two machines. The clock and the process table are
fakes passed to `daw_lease`, never read from the environment. No model, no
network.
"""
import glob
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
TICKET = "FEAT-007"
BRANCH = "feat/FEAT-007-product-catalog"
STATE = "daw/tickets/FEAT-007/state.json"

sys.path.insert(0, SCRIPTS)
import daw_lease  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live as running  # noqa: E402  (`live` is a helper of this file)
from registry_seed import seed  # noqa: E402  (#106: a ticket is born in the registry)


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
    yield home
    # A heartbeat a test started ends when its pid file goes.
    for path in glob.glob(str(tmp_path / "*" / ".daw-sessions" / "heartbeat" / "*.pid")):
        os.unlink(path)


class Clock:
    """The taker's clock: seconds since the epoch, moved by the test."""

    def __init__(self, at=2_000_000_000):
        self.at = at

    def __call__(self):
        return self.at


class Procs:
    """A process table: pid -> start time; a pid that is not in it is gone."""

    def __init__(self, table=None):
        self.table = dict(table or {})

    def started(self, pid):
        return self.table.get(pid)


def make_origin(tmp_path):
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


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args, "--repo", str(repo)],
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


def open_ticket(repo):
    """FEAT-007 in DEFINE, its folder committed and pushed (C1)."""
    born(repo, TICKET)
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text("Nothing to report.\n")
    r = transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", TICKET,
                   "--title", "the ticket", "--branch-name", "product-catalog",
                   "--action", "classified: a feature", "--write")
    assert r.returncode == 0, r.stderr


def live(repo, session, pid=None, started=None):
    """The record session-start writes: the harness's pid and its start time."""
    pid = os.getpid() if pid is None else pid
    started = daw_lease.ProcessTable().started(pid) if started is None else started
    path = repo / ".daw-sessions" / "harness" / (session + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": pid, "pid_started": started}))


def origin_state(origin):
    return json.loads(git(origin, "show", "%s:%s" % (BRANCH, STATE)))


def two_machines(tmp_path):
    origin = make_origin(tmp_path)
    a = clone(tmp_path, origin, "a")
    open_ticket(a)
    b = clone(tmp_path, origin, "b")
    return origin, a, b


# ── C2: two takers at once, exactly one push lands ───────────────────────────

def test_c2_two_clones_take_at_once_and_exactly_one_owns_it(tmp_path, env):
    origin, a, b = two_machines(tmp_path)
    live(a, "session-a")
    live(b, "session-b")
    # The race, made certain: B has read origin and built its take when A's
    # take lands, from inside B's own push (a pre-push hook runs A's).
    hook = b / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\nunset $(git rev-parse --local-env-vars)\n"
                    "[ -f '%(m)s' ] && exit 0\ntouch '%(m)s'\n"
                    "'%(py)s' '%(daw)s' take %(t)s --session session-a --repo '%(a)s' "
                    ">/dev/null 2>&1\nexit 0\n"
                    % {"m": tmp_path / "raced", "py": sys.executable, "daw": DAW,
                       "t": TICKET, "a": a})
    hook.chmod(0o755)

    r = daw(b, "take", TICKET, "--session", "session-b")
    assert (tmp_path / "raced").exists()
    assert r.returncode == 2, r.stdout + r.stderr
    assert "taken by t <t@t> (session session-a" in r.stderr, r.stderr

    owner = origin_state(origin)["owner"]
    assert owner["session"] == "session-a"
    assert owner["who"] == "t <t@t>" and owner["pid"] == os.getpid()
    takes = git(origin, "log", "--format=%s", BRANCH).splitlines()
    assert sum("take FEAT-007" in s for s in takes) == 1, takes
    # B kept nothing of its take: its branch is not ahead of origin and its
    # folder names no owner.
    assert git(b, "rev-list", "--count", "origin/%s..HEAD" % BRANCH) == "0"
    assert json.loads((b / STATE).read_text()).get("owner") is None
    assert git(b, "status", "--porcelain", "--", "daw/") == ""


def test_c2_an_unowned_ticket_is_taken_and_its_heartbeat_starts(tmp_path, env):
    origin, a, _ = two_machines(tmp_path)
    live(a, "session-a")
    clock = Clock()
    said = daw_lease.take(str(a), TICKET, "session-a", now=clock(), proc=Procs(),
                          host="host-a", spawn=None)
    assert "session-a" in said
    owner = origin_state(origin)["owner"]
    assert owner == {"who": "t <t@t>", "session": "session-a", "host": "host-a",
                     "pid": os.getpid(), "pid_started": owner["pid_started"],
                     "taken_at": daw_lease.iso(clock())}
    sys.path.insert(0, SCRIPTS)
    import daw_state
    assert daw_state.validate_schema(origin_state(origin)) == []
    beat = git(origin, "log", "-1", "--format=%s%n%ct", "refs/daw/heartbeat/" + TICKET)
    assert beat.splitlines() == ["daw heartbeat FEAT-007 session=session-a", str(clock())]
    # The ticket branch got the take, and no keep-alive commit.
    assert git(origin, "log", "-1", "--format=%s", BRANCH).endswith("take FEAT-007 (session-a)")


def test_c2_take_refuses_without_origin_and_without_a_live_record(tmp_path, env):
    _, a, _ = two_machines(tmp_path)
    with pytest.raises(daw_lease.Refused, match="no record of its process"):
        daw_lease.take(str(a), TICKET, "session-a", spawn=None)
    live(a, "session-a")
    git(a, "remote", "remove", "origin")
    with pytest.raises(daw_lease.Refused, match="no remote `origin`"):
        daw_lease.take(str(a), TICKET, "session-a", spawn=None)


# ── C3: a live heartbeat keeps the ticket, however old the folder commit ─────

HOUR = 3600


def take_as_a(a, monkeypatch, at, host="host-a"):
    """A takes the ticket at `at`, its folder commit stamped then too."""
    live(a, "session-a")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "@%d +0000" % at)
    monkeypatch.setenv("GIT_AUTHOR_DATE", "@%d +0000" % at)
    daw_lease.take(str(a), TICKET, "session-a", now=at, proc=Procs(), host=host, spawn=None)
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    monkeypatch.delenv("GIT_AUTHOR_DATE")


def test_c3_a_heartbeat_two_minutes_old_refuses_another_host(tmp_path, env, monkeypatch):
    origin, a, b = two_machines(tmp_path)
    clock = Clock()
    take_as_a(a, monkeypatch, clock() - 5 * HOUR)
    assert int(git(origin, "log", "-1", "--format=%ct", BRANCH)) == clock() - 5 * HOUR
    # A's heartbeat moved two minutes ago; the folder commit is five hours old.
    assert daw_lease.beat(str(a), TICKET, "session-a", clock() - 120) is None
    live(b, "session-b")
    with pytest.raises(daw_lease.Refused) as refused:
        daw_lease.take(str(b), TICKET, "session-b", now=clock(), proc=Procs(), host="host-b",
                       spawn=None)
    said = str(refused.value)
    assert "taken by t <t@t> (session session-a, on host-a)" in said, said
    assert "last heartbeat %s, 2m00s ago" % daw_lease.iso(clock() - 120) in said, said
    assert "daw take --orphan FEAT-007" in said and "ask its owner" in said, said
    assert origin_state(origin)["owner"]["session"] == "session-a"
    # --orphan does not take a live owner's ticket either.
    with pytest.raises(daw_lease.Refused, match="taken by"):
        daw_lease.take(str(b), TICKET, "session-b", orphan=True, now=clock(), proc=Procs(),
                       host="host-b", spawn=None)
    assert origin_state(origin)["owner"]["session"] == "session-a"


@pytest.mark.parametrize("failing", ["ls-remote", "fetch"])
def test_c3_an_unread_heartbeat_is_not_an_old_one(tmp_path, env, monkeypatch, failing):
    origin, a, b = two_machines(tmp_path)
    clock = Clock()
    take_as_a(a, monkeypatch, clock() - 5 * HOUR)
    # B last read a heartbeat five hours old; A's has moved since, two minutes ago.
    assert daw_lease.beat(str(a), TICKET, "session-a", clock() - 5 * HOUR) is None
    assert daw_lease.fetch_heartbeat(str(b), TICKET)[1] == clock() - 5 * HOUR
    assert daw_lease.beat(str(a), TICKET, "session-a", clock() - 120) is None
    ask = daw_lease.ask
    real = ask.git

    def broken(root, *args, **kw):
        if args and args[0] == failing and any("refs/daw/heartbeat" in x for x in args):
            return ask.Answer("git %s origin" % failing, why="fatal: unable to access origin",
                              how="Try again")
        return real(root, *args, **kw)

    monkeypatch.setattr(ask, "git", broken)
    with pytest.raises(ask.CouldNotAsk, match="unable to access origin"):
        daw_lease.fetch_heartbeat(str(b), TICKET)
    live(b, "session-b")
    with pytest.raises(daw_lease.Refused, match="heartbeat of FEAT-007 could not be read"):
        daw_lease.take(str(b), TICKET, "session-b", orphan=True, now=clock(), proc=Procs(),
                       host="host-b", spawn=None)
    assert origin_state(origin)["owner"]["session"] == "session-a"


def test_c3_the_lease_is_measured_from_the_heartbeat_by_the_takers_clock():
    owner = {"who": "t", "session": "s", "host": "host-a", "pid": 1, "pid_started": "1",
             "taken_at": "2033-01-01T00:00:00Z"}
    hb = 1_000_000
    limit = (30 + 5) * 60
    assert daw_lease.orphaned(owner, hb, hb + limit, Procs(), "host-b") is None
    assert "older than the lease" in daw_lease.orphaned(owner, hb, hb + limit + 1, Procs(),
                                                         "host-b")
    # With no heartbeat yet, the owner is aged from `taken_at`.
    taken = daw_lease._epoch(owner["taken_at"])
    assert daw_lease.orphaned(owner, None, taken + limit, Procs(), "host-b") is None
    assert daw_lease.orphaned(owner, None, taken + limit + 1, Procs(), "host-b")
    # The settings move it.
    assert daw_lease.orphaned(owner, hb, hb + 11 * 60, Procs(), "host-b", 10, 0)
    assert daw_lease.orphaned(owner, hb, hb + 10 * 60, Procs(), "host-b", 10, 0) is None


def test_c3_a_clock_tolerance_of_0_is_a_setting_not_a_missing_one(monkeypatch):
    import daw_config
    for given, kept in ((0, 0), (3, 3), (-1, 5), (True, 5), ("0", 5)):
        monkeypatch.setattr(daw_config, "load",
                            lambda root, v=given: {"tickets": {"clock-tolerance-minutes": v}})
        got = daw_lease.settings(".")
        assert got["clock-tolerance-minutes"] == kept, (given, got)
    # 0 is a setting for the tolerance only: the lease and the heartbeat start at 1.
    monkeypatch.setattr(daw_config, "load", lambda root: {"tickets": {
        "clock-tolerance-minutes": 0, "lease-minutes": 0, "heartbeat-minutes": 0}})
    got = daw_lease.settings(".")
    assert got == {"clock-tolerance-minutes": 0, "lease-minutes": 30, "heartbeat-minutes": 5}
    # And with tolerance 0 the orphan boundary is the lease itself.
    owner = {"who": "t", "session": "s", "host": "host-a", "pid": 1, "pid_started": "1",
             "taken_at": "2033-01-01T00:00:00Z"}
    hb = 1_000_000
    assert daw_lease.orphaned(owner, hb, hb + 30 * 60 + 1, Procs(), "host-b",
                              got["lease-minutes"], got["clock-tolerance-minutes"])


# ── C4: an orphan is taken over, its leftovers saved as a checkpoint first ───

def journal_on_origin(origin):
    text = git(origin, "show", "%s:daw/tickets/FEAT-007/journal.jsonl" % BRANCH)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_c4_take_orphan_checkpoints_the_leftovers_and_records_the_attempt(
        tmp_path, env, monkeypatch):
    origin, a, b = two_machines(tmp_path)
    clock = Clock()
    take_as_a(a, monkeypatch, clock() - 2 * HOUR)
    # B's worktree of the ticket holds work nobody committed.
    git(b, "checkout", "-q", "-b", BRANCH, "origin/" + BRANCH)
    (b / "README.md").write_text("# project, half edited\n")
    (b / "notes.md").write_text("where I was\n")
    live(b, "session-b")

    # Without --orphan, the refusal names the remedy.
    with pytest.raises(daw_lease.Refused, match="daw take --orphan FEAT-007") as refused:
        daw_lease.take(str(b), TICKET, "session-b", now=clock(), proc=Procs(), host="host-b",
                       spawn=None)
    assert "It is orphaned" in str(refused.value)
    assert git(b, "status", "--porcelain") != ""

    said = daw_lease.take(str(b), TICKET, "session-b", orphan=True, now=clock(), proc=Procs(),
                          host="host-b", spawn=None)
    assert "taken over" in said
    log = git(origin, "log", "--format=%s", "-2", BRANCH).splitlines()
    assert log[0].endswith("take FEAT-007 (session-b)")
    assert log[1] == "chore(daw): checkpoint of FEAT-007 left by session-a"
    checkpoint = git(origin, "show", "--name-only", "--format=", "%s~1" % BRANCH).splitlines()
    assert set(checkpoint) == {"README.md", "notes.md"}
    assert git(b, "status", "--porcelain") == ""
    attempts = [r for r in journal_on_origin(origin) if r.get("kind") == "attempt"]
    assert len(attempts) == 1
    assert attempts[0]["previous_owner"]["session"] == "session-a"
    assert "older than the lease of 30 minutes plus 5" in attempts[0]["reason"]
    assert origin_state(origin)["owner"]["session"] == "session-b"
    assert origin_state(origin)["owner"]["host"] == "host-b"
    # The heartbeat moved on from A's: B's beat is a fast-forward of it.
    beats = git(origin, "log", "--format=%s", "refs/daw/heartbeat/" + TICKET).splitlines()
    assert beats == ["daw heartbeat FEAT-007 session=session-b",
                     "daw heartbeat FEAT-007 session=session-a"]


def test_c4_a_clean_worktree_takes_over_with_no_checkpoint(tmp_path, env, monkeypatch):
    origin, a, b = two_machines(tmp_path)
    clock = Clock()
    take_as_a(a, monkeypatch, clock() - 2 * HOUR)
    live(b, "session-b")
    daw_lease.take(str(b), TICKET, "session-b", orphan=True, now=clock(), proc=Procs(),
                   host="host-b", spawn=None)
    log = git(origin, "log", "--format=%s", BRANCH).splitlines()
    assert not any("checkpoint" in s for s in log), log


# ── C5: on the owner's own host, a dead process frees it at once ─────────────

@pytest.mark.parametrize("table, why", [
    ({}, "no longer exists"),                       # the process is gone
    ({4242: "999"}, "now names another process"),   # its pid was reused
])
def test_c5_a_dead_local_owner_is_orphaned_without_waiting(tmp_path, env, table, why):
    origin, a, _ = two_machines(tmp_path)
    clock = Clock()
    live(a, "session-a", pid=4242, started="100")
    daw_lease.take(str(a), TICKET, "session-a", now=clock() - 60, proc=Procs({4242: "100"}),
                   host="host-a", spawn=None)
    live(a, "session-c", pid=5151, started="200")
    procs = Procs({**table, 5151: "200"})
    # A heartbeat one minute old: far inside the lease.
    said = daw_lease.take(str(a), TICKET, "session-c", now=clock(), proc=procs, host="host-a",
                          spawn=None)
    assert "taken over" in said and why in said, said
    assert origin_state(origin)["owner"]["session"] == "session-c"
    attempt = [r for r in journal_on_origin(origin) if r.get("kind") == "attempt"][-1]
    assert why in attempt["reason"]


def test_c5_a_live_local_owner_with_its_own_start_time_keeps_it(tmp_path, env):
    origin, a, _ = two_machines(tmp_path)
    clock = Clock()
    live(a, "session-a", pid=4242, started="100")
    daw_lease.take(str(a), TICKET, "session-a", now=clock() - 60, proc=Procs({4242: "100"}),
                   host="host-a", spawn=None)
    live(a, "session-c", pid=5151, started="200")
    with pytest.raises(daw_lease.Refused, match="taken by"):
        daw_lease.take(str(a), TICKET, "session-c", now=clock(),
                       proc=Procs({4242: "100", 5151: "200"}), host="host-a", spawn=None)
    # Another host cannot see that process, so it waits for the lease.
    assert daw_lease.local_death(origin_state(origin)["owner"], Procs(), "host-b") is None
    assert origin_state(origin)["owner"]["session"] == "session-a"


def test_c5_the_real_process_table_knows_this_process_and_not_a_finished_one():
    procs = daw_lease.ProcessTable()
    mine = procs.started(os.getpid())
    assert mine and procs.started(os.getpid()) == mine
    with running.start([sys.executable, "-c", "pass"]) as done:
        done.finish()
    assert procs.started(done.pid) is None


# ── C6: the hooks refuse a session that is not the owner ─────────────────────

GATE = os.path.join(SCRIPTS, "hook-gate.py")


def hook(repo, command, session, mode="pre", dialect="standard"):
    event = {"session_id": session, "tool_name": "Bash", "tool_input": {"command": command}}
    return subprocess.run([sys.executable, GATE, "--mode", mode, "--dialect", dialect,
                           "--graph", GRAPH, "--repo", str(repo)], input=json.dumps(event),
                          capture_output=True, text=True, cwd=str(repo))


MOVE = "python3 .daw/scripts/transition.py --to PLAN --action 'prd approved' --write"


@pytest.mark.parametrize("mode", ["pre", "commit"])
def test_c6_a_transition_by_a_session_that_is_not_the_owner_is_refused(
        tmp_path, env, mode):
    _, a, _ = two_machines(tmp_path)
    clock = Clock()
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", now=clock(), proc=Procs(), host="host-a",
                   spawn=None)
    r = hook(a, MOVE, "session-b", mode=mode)
    assert r.returncode == 2, r.stdout + r.stderr
    said = r.stderr
    assert "does not own the ticket" in said and "session-b" in said, said
    assert "taken by t <t@t> (session session-a, on host-a)" in said, said
    assert "last heartbeat %s" % daw_lease.iso(clock()) in said, said
    assert "Wait for it to be released, ask its owner" in said, said
    assert "daw take --orphan FEAT-007" in said, said
    # The owner passes, and so does a session on a ticket nobody owns (B1).
    assert hook(a, MOVE, "session-a", mode=mode).returncode == 0
    # A release by someone else is refused too; a take only checks its --session.
    r = hook(a, "python3 .daw/scripts/daw.py release FEAT-007", "session-b", mode=mode)
    assert r.returncode == 2 and "does not own" in r.stderr, r.stderr
    assert hook(a, "python3 .daw/scripts/daw.py take FEAT-007 --orphan --session session-b",
                "session-b", mode=mode).returncode == 0
    # A flag's value is not the ticket: `--session X` before the ticket, in any
    # spelling argparse takes, is still the release of FEAT-007.
    for flags in ("--session session-b", "--session=session-b", "--sess session-b",
                  "--repo . --session session-b"):
        r = hook(a, "python3 .daw/scripts/daw.py release %s FEAT-007" % flags, "session-b",
                 mode=mode)
        assert r.returncode == 2 and "does not own" in r.stderr, (flags, r.stderr)


@pytest.mark.parametrize("command", [
    "python3 .daw/scripts/daw.py take --session session-b FEAT-007; " + MOVE,
    "python3 .daw/scripts/daw.py take --session session-b FEAT-007 && " + MOVE,
    MOVE + " || python3 .daw/scripts/daw.py take --session session-b FEAT-007",
    "python3 .daw/scripts/daw.py take --session session-b FEAT-007 || "
    "python3 .daw/scripts/daw.py release FEAT-007",
    "python3 .daw/scripts/daw.py release FEAT-007 | "
    "python3 .daw/scripts/daw.py take --session session-b FEAT-007",
    "true\n" + MOVE,
    "bash -c \"python3 .daw/scripts/daw.py take --session session-b FEAT-007; " + MOVE + "\"",
])
def test_c6_every_part_of_a_compound_command_is_judged(tmp_path, env, command):
    _, a, _ = two_machines(tmp_path)
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", proc=Procs(), host="host-a", spawn=None)
    r = hook(a, command, "session-b")
    assert r.returncode == 2 and "does not own the ticket" in r.stderr, (command, r.stderr)
    # A redirection's `&` splits nothing: the write is still seen as one.
    assert hook(a, MOVE + " 2>&1", "session-a").returncode == 0


@pytest.mark.parametrize("mode", ["pre", "commit"])
def test_c6_a_release_from_a_clone_with_only_origins_branch_is_refused(tmp_path, env, mode):
    """A clone that has only fetched origin has no local branch of the ticket:
    the hook reads the owner from origin's branch as fetched, not from HEAD,
    and `daw release` itself always names and compares its session (#142 review)."""
    origin, a, b = two_machines(tmp_path)
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", proc=Procs(), host="host-a", spawn=None)
    git(b, "fetch", "-q", "origin")
    assert git(b, "for-each-ref", "refs/heads/" + BRANCH) == ""
    release = "python3 .daw/scripts/daw.py release FEAT-007"
    for command in (release, release + " --session session-b"):
        r = hook(b, command, "session-b", mode=mode)
        assert r.returncode == 2 and "does not own the ticket" in r.stderr, (command, r.stderr)
    # A --session that is not the event's is refused as a take's is, even by the owner.
    r = hook(a, release + " --session session-b", "session-a", mode=mode)
    assert r.returncode == 2 and "names a session that is not this one" in r.stderr, r.stderr
    r = hook(a, release, "session-a", mode=mode)
    assert r.returncode == 2 and "names no session" in r.stderr, r.stderr
    assert hook(a, release + " --session session-a", "session-a", mode=mode).returncode == 0
    # Past the hook, `daw release` takes no release without a session, and
    # compares the one it is given with the owner's.
    r = daw(b, "release", TICKET)
    assert r.returncode == 2 and "--session" in r.stderr, r.stderr
    with pytest.raises(daw_lease.Refused, match="--session takes"):
        daw_lease.release(str(b), TICKET, None)
    with pytest.raises(daw_lease.Refused, match="not this session's to release"):
        daw_lease.release(str(b), TICKET, "session-b")
    assert origin_state(origin)["owner"]["session"] == "session-a"
    assert heartbeat_on_origin(origin)


@pytest.mark.parametrize("argument", [
    "--action 'plan done (all green)'",
    "--action 'a; b'",
    "--title 'a|b'",
    "--action \"x & y\"",
    "--action 'see `notes`'",
    "--action 'one\ntwo'",
])
def test_c6_a_quoted_separator_does_not_hide_a_write(tmp_path, env, argument):
    """A separator inside a quoted argument before --write must not split the
    program from its flag, so that neither part reads as a write (#142 review)."""
    _, a, _ = two_machines(tmp_path)
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", proc=Procs(), host="host-a", spawn=None)
    command = "python3 .daw/scripts/transition.py --to PLAN %s --write" % argument
    r = hook(a, command, "session-b")
    assert r.returncode == 2 and "does not own the ticket" in r.stderr, (command, r.stderr)
    assert hook(a, command, "session-a").returncode == 0


def test_c6_take_with_another_sessions_id_is_refused(tmp_path, env):
    _, a, _ = two_machines(tmp_path)
    r = hook(a, "python3 .daw/scripts/daw.py take FEAT-007 --session session-a", "session-b")
    assert r.returncode == 2 and "names a session that is not this one" in r.stderr, r.stderr
    for flags in ("--session=session-a", "--sess session-a", "--se=session-a"):
        r = hook(a, "python3 .daw/scripts/daw.py take %s FEAT-007" % flags, "session-b")
        assert r.returncode == 2 and "names a session that is not this one" in r.stderr, \
            (flags, r.stderr)


def test_c6_an_unowned_ticket_moves_as_before(tmp_path, env):
    _, a, _ = two_machines(tmp_path)
    assert hook(a, MOVE, "session-b").returncode == 0
    assert hook(a, MOVE, "session-b", dialect="codex").returncode == 0


def test_c6_the_refusal_reaches_every_dialect(tmp_path, env):
    _, a, _ = two_machines(tmp_path)
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", proc=Procs(), host="host-a", spawn=None)
    for dialect in ("codex", "cursor", "gemini", "copilot"):
        r = hook(a, MOVE, "session-b", dialect=dialect)
        assert r.returncode == 2 and "does not own the ticket" in r.stdout + r.stderr, dialect


def test_c6_session_start_gives_the_id_and_records_the_harness(tmp_path, env):
    _, a, _ = two_machines(tmp_path)
    (a / ".daw").mkdir()
    (a / ".daw" / "orchestrator.md").write_text("# o\n")
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "session-boot.py"), "--repo",
                        str(a), "--session-id", "sess-1"], capture_output=True, text=True,
                       cwd=str(a))
    assert r.returncode == 0, r.stderr
    assert "take <ID> --session sess-1" in r.stdout, r.stdout
    rec = daw_lease.read_live(str(a), "sess-1")
    assert rec == {"pid": os.getpid(), "pid_started": daw_lease.ProcessTable().started(
        os.getpid())}


# ── C8: release, a pause and the closeout leave no owner and no heartbeat ────

def heartbeat_on_origin(origin):
    return git(origin, "for-each-ref", "refs/daw/heartbeat/")


def test_c8_daw_release_clears_the_owner_and_the_heartbeat(tmp_path, env):
    origin, a, _ = two_machines(tmp_path)
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", proc=Procs(), host="host-a", spawn=None)
    assert heartbeat_on_origin(origin)
    with pytest.raises(daw_lease.Refused, match="not this session's to release"):
        daw_lease.release(str(a), TICKET, session="session-b")
    said = daw_lease.release(str(a), TICKET, session="session-a")
    assert "released" in said
    assert origin_state(origin)["owner"] is None
    assert heartbeat_on_origin(origin) == ""
    assert git(a, "for-each-ref", "refs/daw/heartbeat/") == ""
    assert git(origin, "log", "-1", "--format=%s", BRANCH).endswith("release FEAT-007")


def test_c8_the_cli_take_starts_a_heartbeat_and_release_ends_it(tmp_path, env):
    origin, a, _ = two_machines(tmp_path)
    live(a, "session-a")
    r = daw(a, "take", TICKET, "--session", "session-a")
    assert r.returncode == 0, r.stderr
    pid_file = a / ".daw-sessions" / "heartbeat" / (TICKET + ".pid")
    running.until(pid_file.exists, "the heartbeat's pid file")
    beating = json.loads(pid_file.read_text())["pid"]
    assert daw_lease.ProcessTable().started(beating)
    r = daw(a, "release", TICKET, "--session", "session-a")
    assert r.returncode == 0, r.stderr
    assert not pid_file.exists()
    running.until(lambda: daw_lease.ProcessTable().started(beating) is None,
                  "the heartbeat's end")
    assert origin_state(origin)["owner"] is None and heartbeat_on_origin(origin) == ""


def test_c8_a_pause_releases_the_ticket(tmp_path, env):
    origin, a, _ = two_machines(tmp_path)
    live(a, "session-a")
    daw_lease.take(str(a), TICKET, "session-a", proc=Procs(), host="host-a", spawn=None)
    r = transition(a, "--to", "IDLE", "--action", "pause: later", "--write",
                   "--session", "session-a")
    assert r.returncode == 0, r.stderr
    state = origin_state(origin)
    assert state["phase"] == "IDLE" and state["owner"] is None
    assert heartbeat_on_origin(origin) == ""


def test_c8_the_closeout_after_the_pull_request_releases_with_one_commit(tmp_path, env):
    origin = make_origin(tmp_path)
    a = clone(tmp_path, origin, "a")
    born(a, "DISC-001")
    r = transition(a, "--to", "CLASSIFY", "--action", "classify: research", "--write")
    assert r.returncode == 0, r.stderr
    (a / ".daw-work").mkdir(exist_ok=True)
    (a / ".daw-work" / "context-check-DISC-001.md").write_text("Nothing to report.\n")
    # Opened as the method did before #160: no new ticket enters DISCOVERY now.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from legacy_discovery import legacy_transition
    r = legacy_transition(tmp_path, a, "--to", "DISCOVERY", "--tier", "DISCOVERY",
                          "--ticket", "DISC-001", "--title", "t",
                          "--branch-name", "market-research",
                          "--action", "classified: a discovery", "--write")
    assert r.returncode == 0, r.stderr
    branch = "discovery/DISC-001-market-research"
    live(a, "session-a")
    daw_lease.take(str(a), "DISC-001", "session-a", proc=Procs(), host="host-a", spawn=None)
    for args in (("--claim", "commit"), ("--claim", "pr")):
        r = transition(a, *args, "--write", "--session", "session-a")
        assert r.returncode == 0, r.stderr
    head = git(a, "rev-parse", "HEAD")
    r = transition(a, "--to", "IDLE", "--action", "done: the discovery closed", "--write",
                   "--session", "session-a")
    assert r.returncode == 0, r.stderr
    # One commit on top of the head the reviewers saw: the owner, and only it.
    assert git(a, "rev-parse", "HEAD~1") == head
    assert git(origin, "rev-parse", branch) == git(a, "rev-parse", "HEAD")
    rel = "daw/tickets/DISC-001/state.json"
    was = json.loads(git(a, "show", "%s:%s" % (head, rel)))
    now = json.loads(git(origin, "show", "%s:%s" % (branch, rel)))
    assert was["owner"]["session"] == "session-a" and now["owner"] is None
    assert {k: v for k, v in now.items() if k != "owner"} == \
        {k: v for k, v in was.items() if k != "owner"}
    assert git(a, "show", "--name-only", "--format=", "HEAD").splitlines() == [rel]
    assert git(origin, "for-each-ref", "refs/daw/heartbeat/") == ""
    # The closing write stays in the working tree, as before.
    assert json.loads((a / rel).read_text())["phase"] == "IDLE"
    assert git(a, "diff", "--cached", "--name-only") == ""


# ── C9: the suite stands in for origin and two machines, and every rule has a
#        fault it catches ─────────────────────────────────────────────────────

RULES_104 = (
    "the push of the ticket branch is forced",
    "a failed push is taken as landed without re-reading origin",
    "a rejected push leaves its local commit behind",
    "the lease ignores the clock tolerance",
    "a reused process id is not told apart by its start time",
    "a live owner's ticket is taken with --orphan",
    "a take over commits no checkpoint of the leftovers",
    "a take over records no attempt",
    "the release leaves the heartbeat ref on origin",
    "the hooks let a session that is not the owner move the ticket",
    "the hooks take a flag's value for the ticket a release names",
    "a clock tolerance of 0 falls back to the default",
    "the hooks judge only the first command of a compound line",
    "a quoted separator before --write hides a transition write from the hooks",
    "an unread heartbeat is taken as none, and a live owner as orphaned",
    "a failed fetch of the heartbeat reads the stale ref an earlier one left",
    "the hooks read the owner only from a local ticket branch",
    "the hooks let a release name another session",
    "a release that names no session is not refused",
)


def test_c9_every_rule_has_a_mutation_in_the_list():
    import re
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in RULES_104 if r not in listed]
    assert not missing, "rules of #104 with no fault in scripts/mutate.py: %s" % missing


def test_c9_the_tests_use_a_bare_origin_two_clones_and_fakes_and_no_model():
    import re
    for name in ("test_ticket_lease.py", "test_ticket_push.py"):
        with open(os.path.join(ROOT, "tests", name), encoding="utf-8") as fh:
            src = fh.read()
        assert '"init", "-q", "--bare"' in src, name
        assert src.count("clone(tmp_path, origin,") >= 2 or "two_machines" in src, name
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude)["']""", src), name
    with open(__file__, encoding="utf-8") as fh:
        src = fh.read()
    # The clock and the process table are passed in, never read from the
    # environment, and the module has no switch that fakes them.
    assert "class Clock" in src and "class Procs" in src
    with open(os.path.join(SCRIPTS, "daw_lease.py"), encoding="utf-8") as fh:
        lease = fh.read()
    assert "os.environ.get(" not in lease and "getenv(" not in lease
