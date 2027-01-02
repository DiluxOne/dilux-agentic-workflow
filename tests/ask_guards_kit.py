"""#236 C3: what the three files that ask it share (#275).

A step that protects something refuses when a question it asks fails. Each step of
`STEPS` runs in this process on a small repository of its own, with a bare origin beside
it. It runs once with every question answered, where it goes through, and then once for
each question a `protects` function asks (`tests/test_ask_rule.py` lists them), with
that one made to fail. Each time the step refuses, the refusal names the question and
says how to go on, and what it would have changed is as it was. At the end, every
function of the file's share has had a question of its own fail.

`test_ask_guards.py` runs the steps marked `GUARDS`, `test_ask_guards_tickets.py` those
marked `TICKETS`, and `test_ask_guards_specs.py` those marked `SPECS`;
`test_ask_guards_split.py` proves that together they leave out no step, no function and
no test. No model and no network: the forge is a stand-in.
"""
import atexit
import base64
import contextlib
import importlib.util
import io
import json
import os
import re
import runpy
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
for folder in (SCRIPTS, HERE):
    sys.path.insert(0, folder)
import ask  # noqa: E402
import daw_blockers  # noqa: E402
import daw_blocks  # noqa: E402
import daw_config  # noqa: E402
import daw_coverage  # noqa: E402
import daw_lease  # noqa: E402
import daw_levels  # noqa: E402
import daw_park  # noqa: E402
import daw_run  # noqa: E402
import daw_specs  # noqa: E402
import daw_tickets  # noqa: E402
import daw_whole  # noqa: E402
import daw_workspace  # noqa: E402
import test_ask_rule as rule  # noqa: E402
import test_parallel_blocks as blocks_of  # noqa: E402
import test_specs_apply as specs_of  # noqa: E402
import test_specs_merge as merge_of  # noqa: E402
import test_ticket_lease as lease_of  # noqa: E402
from blockers_kit import raw  # noqa: E402
from registry_seed import seed  # noqa: E402

TICKET, BRANCH = lease_of.TICKET, lease_of.BRANCH
FOLDER = "daw/tickets/%s/" % TICKET
WHY = "it was made to fail"
REAL = ask._start


def git(root, *args):
    return lease_of.git(root, *args)


# ── A question made to fail ──────────────────────────────────────────────────

# What runs once the step is done, or beside it, and never stops it: it says so
# on stderr. A question asked through one of these is a notice's, whoever asks.
BESIDE = {
    ("daw_lease.py", "end"): "the ticket is released already",
    ("daw_park.py", "_record_row"): "the park is made already",
    ("daw_tickets.py", "_refresh"): "the record is written already",
    ("daw_tickets.py", "main_notes"): "it reads the last copy fetched, and says so",
    ("daw_tickets.py", "set_parked"): "a row of the record, for a person to read",
    ("hook-gate.py", "_pipeline_started"): "whether a moment is timed",
    ("hook-gate.py", "consume_spent_goback"): "the proposal stays",
    ("hook-gate.py", "count_review_rounds"): "a counter",
    ("transition.py", "_check_blockers"): "a person reads its warning; in a run it stops (#154)",
    ("transition.py", "_status_box"): "a line about the state that was written",
}


class Fault:
    """Fails the `nth` question the `protects` functions ask, and no other."""

    calm = False                    # while a step is being prepared

    def __init__(self, nth):
        self.nth, self.asked, self.who, self.question = nth, 0, None, None

    def __call__(self, argv, *rest):
        through = [] if Fault.calm else rule.askers(sys._getframe(1))
        kinds = {rule.NOTICE if one in BESIDE else rule.ASKS.get(one) for one in through}
        if not through or rule.ASKS.get(through[0]) != rule.PROTECTS or rule.NOTICE in kinds:
            return REAL(argv, *rest)
        who = through[0]
        self.asked += 1
        if self.asked != self.nth:
            return REAL(argv, *rest)
        self.who, self.question = who, argv
        return None, None, None, WHY


@contextlib.contextmanager
def prepared():
    """Every question answered: what a step needs before it starts."""
    Fault.calm = True
    try:
        yield
    finally:
        Fault.calm = False


# The files, each with the steps and the functions it answers for.
GUARDS, TICKETS, SPECS = FILES = ("test_ask_guards.py", "test_ask_guards_tickets.py",
                                  "test_ask_guards_specs.py")
RAN = set()
FAILED = {name: set() for name in FILES}    # every function whose question failed in a step
                                            # of the file, and was refused


def names_it(said, question):
    """The refusal names the question, says why, and says how to go on."""
    asked = [w for w in question[1:] if not w.startswith(("/", "-"))]
    named = re.search(r"`%s [^`]*` could not be asked: %s" % (question[0], WHY), said)
    return named and any(w[:20] in said for w in asked) and "then try again" in said


def script(name, *argv, stdin="", cwd):
    """One of the scripts, run as its own program in this process: what it said
    when it refused (exit 2), else None."""
    out, err, at_exit, before = io.StringIO(), io.StringIO(), [], os.getcwd()
    old, sys.argv, sys.stdin = (sys.argv, sys.stdin), [name] + [str(a) for a in argv], \
        io.StringIO(stdin)
    register, atexit.register = atexit.register, lambda f, *a: at_exit.append((f, a))
    try:
        os.chdir(cwd)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                runpy.run_path(os.path.join(SCRIPTS, name + ".py"), run_name="__main__")
                code = 0
            except SystemExit as end:
                code = end.code or 0
            for f, a in at_exit:
                f(*a)
    finally:
        os.chdir(before)
        atexit.register = register
        sys.argv, sys.stdin = old
    assert code in (0, 2), "%s ended with %s: %s" % (name, code, err.getvalue())
    script.said = out.getvalue() + err.getvalue()
    return script.said if code else None


def load(name):
    spec = importlib.util.spec_from_file_location("guards_" + name.replace("-", "_"),
                                                  os.path.join(SCRIPTS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vt = load("validate-transition")
gate = load("hook-gate")


# ── What must not have moved ─────────────────────────────────────────────────

def kept(world):
    """What a refused step leaves alone: origin, and the checkout's branches,
    index and files; not what DAW keeps to itself, nor what was only fetched."""
    held = {"origin": refs(world / "origin.git")}
    root = world / "repo"
    if root.is_dir():
        held["heads"] = refs(root, "refs/heads")
        held["HEAD"] = (root / ".git" / "HEAD").read_text()
        held["index"] = git(root, "ls-files", "-s")
        held["files"] = {}
        for base, folders, names in os.walk(root):
            folders[:] = [f for f in folders if f not in (".git", ".daw-sessions", ".daw-work")]
            for name in names:
                path = os.path.join(base, name)
                if name != ".daw-journal.jsonl" and not os.path.islink(path):
                    with open(path, "rb") as fh:
                        held["files"][os.path.relpath(path, root)] = fh.read()
        held["worktrees"] = git(root, "worktree", "list", "--porcelain")
    return held


def refs(root, *under):
    out = git(root, "for-each-ref", "--format=%(refname) %(objectname)", *under)
    return [l for l in out.splitlines() if "refs/daw/heartbeat" not in l]


# ── The worlds: a repository and its origin, built once and copied ───────────

BUILT = {}


@pytest.fixture(autouse=True, scope="module")
def home(tmp_path_factory):
    """No configuration of the machine; git's own identity, and no signing."""
    top = tmp_path_factory.mktemp("home")
    (top / ".gitconfig").write_text(
        "[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
        "[init]\n\tdefaultBranch = main\n[protocol \"file\"]\n\tallow = always\n")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("HOME", str(top))
        mp.setenv("GIT_CONFIG_GLOBAL", str(top / ".gitconfig"))
        for name in list(os.environ):
            if name.startswith("DAW_") or name == "CLAUDE_PROJECT_DIR":
                mp.delenv(name)
        yield top
    BUILT.clear()


@pytest.fixture
def worlds(tmp_path_factory, tmp_path):
    """`worlds(build)`: a fresh copy of what `build(folder)` made."""
    made = []

    def fresh(build):
        if build not in BUILT:
            top = tmp_path_factory.mktemp(build.__name__)
            build(top)
            BUILT[build] = top
        world = tmp_path / ("w%d" % len(made))
        made.append(world)
        shutil.copytree(BUILT[build], world, symlinks=True)
        for named in ["*/.git/config", "*/.git/worktrees/*/gitdir", "*/.git"]:
            for path in world.glob(named):      # each names its folder in full
                if path.is_file():
                    path.write_text(path.read_text().replace(str(BUILT[build]), str(world)))
        return world
    return fresh


def in_define(top):
    """FEAT-007 in DEFINE on its branch, taken by nobody."""
    origin = lease_of.make_origin(top)
    lease_of.open_ticket(lease_of.clone(top, origin, "repo"))
    lease_of.live(top / "repo", "s-1")


def without_registry(top):
    in_define(top)
    git(top / "repo", "update-ref", "-d", "refs/remotes/origin/daw/tickets")


def state_of(world):
    return world / "repo" / FOLDER / "state.json"


def put(world, commit=True, **more):
    """Fields of the committed state, written as DAW would leave them."""
    path = state_of(world)
    path.write_text(json.dumps(dict(json.loads(path.read_text()), **more), indent=2) + "\n")
    if commit:
        git(world / "repo", "commit", "-q", "-am", "for the test")
        git(world / "repo", "push", "-q", "origin", "HEAD")


def taken(top):
    in_define(top)
    daw_lease.take(str(top / "repo"), TICKET, "s-1", spawn=None)


def closed_pr(top):
    """Its `pr` gate claimed: DAW commits nothing more but the release."""
    taken(top)
    put(top, phase="CLOSEOUT", gates={"commit": True, "pr": True})


def in_closeout(top):
    taken(top)
    put(top, phase="CLOSEOUT", gates={}, tier="BUG")


def classified(top):
    """A new request in CLASSIFY, its record born in the registry."""
    origin = lease_of.make_origin(top)
    repo = lease_of.clone(top, origin, "repo")
    seed(repo, TICKET)
    assert script("transition", "--graph", GRAPH, "--to", "CLASSIFY", "--action",
                  "classify: the request", "--write", cwd=repo) is None, script.said
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text("Nothing to report.\n")


def paused(top):
    in_define(top)
    assert script("transition", "--graph", GRAPH, "--to", "IDLE", "--action", "pause: later",
                  "--write", cwd=top / "repo") is None, script.said
    assert git(top / "repo", "branch", "--show-current") == "main"


def quick_fix(top):
    """A QUICK-FIX in CODE, whose branch adds nothing to the default one yet."""
    in_define(top)
    root = top / "repo"
    git(root, "push", "-q", "origin", "HEAD:main")
    git(root, "fetch", "-q", "origin")
    git(root, "branch", "-q", "-f", "main", "HEAD")
    put(top, tier="QUICK-FIX", phase="CODE")


def on_github(top):
    """Its origin is GitHub's, with the clone's own pull request open there."""
    in_define(top)
    root = top / "repo"
    git(root, "remote", "set-url", "origin", "https://github.com/acme/project.git")
    (root / ".daw-sessions").mkdir(exist_ok=True)


def family(top):
    """A member, its workspace's clone beside it, and a forge that says nothing."""
    origin = top / "origin.git"
    git(top, "init", "-q", "--bare", "-b", "main", str(origin))
    for name in ("ws", "repo"):
        root = top / name
        git(top, "init", "-q", "-b", "main", str(root))
        (root / "README.md").write_text(name)
    (top / "repo" / "AGENTS.md").write_text("# r\n\n## Repo family\n\n| Field | Value |\n"
                                            "|---|---|\n| Workspace | acme/ws |\n")
    (top / "ws" / ".daw").mkdir()
    (top / "ws" / ".daw" / "config.yml").write_text("version: 1\n")
    (top / "ws" / "daw-family.md").write_text("# ws\n")
    for name in ("ws", "repo"):
        git(top / name, "add", "-A")
        git(top / name, "commit", "-q", "-m", "init")
    git(top / "ws", "remote", "add", "origin", str(origin))
    git(top / "ws", "push", "-q", "-u", "origin", "main")


def _specs_small(top, fixture):
    """The repository a fixture of another file builds, as `repo` of this world."""
    class Factory:                              # what the fixture takes from pytest
        def mktemp(self, _):
            (top / "x").mkdir()
            return top / "x"
    make = getattr(fixture, "__wrapped__", None) or fixture._get_wrapped_function()
    base = make(Factory())
    os.rename(base / "origin.git", top / "origin.git")
    git(base / "first", "remote", "set-url", "origin", str(top / "origin.git"))
    os.rename(base / "first", top / "repo")
    return top / "repo"


def closing(top):
    """The end of VERIFY of a ticket whose change touches the descriptions."""
    _specs_small(top, specs_of.small)


def in_merge(top):
    """A ticket at CLOSEOUT that took the default branch, where another one
    changed the same description: the merge is open, and in conflict."""
    repo = _specs_small(top, merge_of.small)
    m = merge_of
    for ticket, name in ((m.ONE, "CSV"), (m.TWO, "PDF")):
        m.start(repo, ticket, {m.CAPABILITY: m.delta("ADDED", ("FR-01 Export as " + name, "It."))})
        m.close(repo, ticket)
    m.lands(repo, m.ONE)
    assert m.merge_main(repo)


def in_blocks(top):
    """FEAT-007 in CODE with two blocks: the first reviewed, and not in yet;
    the second with a worktree its last attempt left work in."""
    p = blocks_of.Project(top, blocks_of.spec(b1=(["src/a.py"], "none"), b2=(["src/b.py"], "1")),
                          {}, files={".daw/scripts/hook-gate.py": "# DAW's\n"})
    root = str(p.repo)
    digests = [b["digest"] for b in daw_blocks.plan(root, TICKET)[0]]
    head = git(p.repo, "rev-parse", "HEAD")
    for n, name in ((1, "a"), (2, "b")):
        tree = top / ("repo--wt-feat-007-block-%d" % n)
        git(p.repo, "worktree", "add", "-q", "--detach", str(tree), head)
        (tree / "src").mkdir(exist_ok=True)
        (tree / "src" / (name + ".py")).write_text("X = 1\n")
    git(top / "repo--wt-feat-007-block-1", "add", "-A")
    git(top / "repo--wt-feat-007-block-1", "commit", "-q", "-m", "block 1")
    ready = git(top / "repo--wt-feat-007-block-1", "rev-parse", "HEAD")
    with open(p.repo / FOLDER / "journal.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"record": "block-ready", "ticket": TICKET, "block": 1, "attempt": 1,
                             "commit": ready, "base": head, "digest": digests[0]}) + "\n")
    git(p.repo, "commit", "-q", "-am", "a block is ready")
    git(p.repo, "push", "-q", "origin", BRANCH)
    (top / "ready").write_text(ready)


# ── The steps ────────────────────────────────────────────────────────────────

def refusal(step, *errors):
    """What `step` refused with, or None when it went through."""
    try:
        step()
    except errors as why:
        return str(why)
    return None


def move(world, *argv):
    return script("transition", "--graph", GRAPH, *argv, "--write", cwd=world / "repo")


def hook(world, mode, tool, **given):
    root = world / "repo"
    event = {"session_id": "s-1", "tool_name": tool, "tool_input": given}
    return script("hook-gate", "--mode", mode, "--graph", GRAPH, "--repo", root,
                  stdin=json.dumps(event), cwd=root)


def hook_from_main(world):
    """The ticket's branch is only on origin: its owner is read as last fetched."""
    git(world / "repo", "checkout", "-q", "main")
    git(world / "repo", "branch", "-q", "-D", BRANCH)
    return hook(world, "pre", "Bash", command="python3 .daw/scripts/transition.py --resume %s "
                "--session s-1 --write" % TICKET)


def staged(world):
    """The ticket's folder rides along in a person's commit, as DAW wrote it."""
    root = world / "repo"
    (root / FOLDER / "note.md").write_text("x\n")
    git(root, "add", "-A")
    put(world, commit=False, autonomy="autopilot")
    git(root, "add", "-A")
    return hook(world, "commit", "Bash", command="git commit -m x")


def claim(gate_name, **state):
    def step(world):
        return vt.gate_evidence_missing(
            str(world / "repo"), dict({"ticket": TICKET, "specs": "daw"}, **state), [gate_name])
    return step


def pr_gate(receipt):
    def step(world):
        root = world / "repo"
        if receipt:
            (root / ".daw-sessions" / ("pr-%s.json" % TICKET)).write_text('{"number": 7}')
        with forge_says(world, "gh", '{"state": "OPEN", "headRefName": "%s"}' % BRANCH if receipt
                        else '[{"number": 7, "state": "OPEN"}]'):
            return vt.gate_evidence_missing(str(root), {"ticket": TICKET}, ["pr"])
    return step


@contextlib.contextmanager
def forge_says(world, name, out, code=0):
    folder = world / "bin"
    folder.mkdir(exist_ok=True)
    (folder / name).write_text("#!/bin/sh\ncat <<'END'\n%s\nEND\nexit %d\n" % (out, code))
    (folder / name).chmod(0o755)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])
        yield


def take(world, **how):
    return refusal(lambda: daw_lease.take(str(world / "repo"), TICKET, "s-1", spawn=None, **how),
                   daw_lease.Refused)


def take_over(world):
    """Another session's ticket, whose process is gone, with work left there."""
    root = world / "repo"
    put(world, owner={"who": "x", "session": "s-9", "host": "elsewhere", "pid": 1,
                      "pid_started": "1", "taken_at": "2020-01-01T00:00:00Z"})
    (root / "left.txt").write_text("not committed\n")
    lease = dict(orphan=True)
    git(root, "checkout", "-q", "--detach")
    git(root, "stash", "-u", "-q")
    git(root, "checkout", "-q", BRANCH)
    git(root, "stash", "pop", "-q")
    return take(world, **lease)


def elsewhere(world):
    """Taken from a checkout on `main`, behind origin's branch: it is checked
    out and caught up first."""
    root = world / "repo"
    tip = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "main")
    git(root, "branch", "-q", "-f", BRANCH, tip + "~1")
    return take(world)


def only_on_origin(world):
    root = world / "repo"
    git(root, "checkout", "-q", "main")
    git(root, "branch", "-q", "-D", BRANCH)
    return take(world)


def release_committed(world):
    return daw_lease.release_committed(str(world / "repo"), TICKET)


def new_with_notes(world):
    root = world / "repo"
    (root / "notes.md").write_text("what was found\n")
    with contextlib.redirect_stderr(io.StringIO()) as err, \
            contextlib.redirect_stdout(io.StringIO()):
        code = daw_tickets.main_new(str(root), "FEAT", "a title", notes_file=str(
            root / "notes.md"))
        read = code or daw_tickets.main_notes(str(root), "FEAT-008")
    return err.getvalue() if code or read else None


def notes_read(world):
    with prepared():
        assert new_with_notes(world) is None
    return refusal(lambda: daw_tickets.load_notes(str(world / "repo"), "FEAT-008"),
                   daw_tickets.Failed)


def prd_read(world):
    """The PRD's copy of a split ticket, which `daw notes <ID><part>` prints."""
    with prepared():
        assert new_with_notes(world) is None
    root = str(world / "repo")
    return refusal(lambda: daw_tickets.load_prd(root, "FEAT-008", daw_tickets.tracking_ref(root)),
                   daw_tickets.Failed)


def no_origin(world):
    """A repository with no remote, that never fetched a registry: no link."""
    git(world / "repo", "remote", "remove", "origin")
    return blockers(world)


def verified_family(world):
    """`daw verify`'s question about the parts of a split."""
    verify = load("daw_verify")
    run = verify.Run(False)
    verify._check_family(run, str(world / "repo"), TICKET)
    return " ".join(c["reason"] for c in run.checks if c["verdict"] == verify.NO_VERDICT) or None


SPLIT = """# FEAT-009: the shop

- Tier: FEAT
- Created by: t <t@t>
- Created: 2026-01-01T00:00:00Z
- Criteria: 1
- Split: approved: too big

| Part | Repo | Ticket | Criteria | Depends on | Status |
|------|------|--------|----------|------------|--------|
| a | acme/shop | FEAT-009a | AC-01 | - | done |
"""


def all_merged(top):
    """A split ticket whose one part is on the default branch, checked out."""
    root = lease_of.clone(top, lease_of.make_origin(top), "repo")
    change = root / "openspec" / "changes" / "feat-009a-shop"
    for path, text in {
            change / "proposal.md": "## Why\n\nIt is needed.\n",
            change / "specs" / "shop" / "spec.md": (
                "## ADDED Requirements\n\n### Requirement: FR-01 the shop\n\nIt SHALL answer.\n\n"
                "#### Scenario: AC-01 asked\n\n- **WHEN** asked\n- **THEN** it answers\n"
                "- **TEST** tests/test_shop.py::test_shop\n"),
            root / "tests" / "test_shop.py": "def test_shop():\n    pass\n",
            root / ".daw" / "config.yml": "version: 2\ntests:\n  local:\n    command: \"true\"\n",
    }.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "the shop")
    git(root, "push", "-q", "origin", "main")
    raw(root, "FEAT-009", SPLIT)


def parts_together(world):
    """`daw whole`, on a forge that names this commit as the tip and the merge."""
    root = str(world / "repo")
    tip = git(root, "rev-parse", "HEAD").strip()
    with pytest.MonkeyPatch.context() as mp:
        for name, says in (("slug_of", "acme/shop"), ("head_at_default", {"sha": tip, "branch": "main"}),
                           ("merges_of", [{"number": 7, "commit": tip}])):
            mp.setattr(daw_whole.forge, name, lambda *_, says=says, **__: says)
        return refusal(lambda: daw_whole.whole(root, "FEAT-009"), daw_tickets.Failed, ask.CouldNotAsk)


def blockers(world):
    got = daw_blockers.blocked(str(world / "repo"), TICKET)
    return None if got["state"] == daw_blockers.CLEAR else " ".join(daw_blockers.lines(got))


def workspace_config(world):
    root = str(world / "repo")
    with forge_says(world, "gh", "no", 1):
        return refusal(lambda: daw_config.record(root, "FEAT-1"), daw_workspace.Unreachable)


def members_registry(world):
    return refusal(lambda: daw_tickets.registry(str(world / "repo")), daw_tickets.Failed)


def own_workspace(world):
    """The workspace itself, known by its remote or by the map it holds."""
    root = world / "ws"
    (root / "AGENTS.md").write_text((world / "repo" / "AGENTS.md").read_text())
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "declares itself")
    return refusal(lambda: daw_tickets.registry(str(root)), daw_tickets.Failed)


def coverage(world):
    """`daw test green`'s record of the coverage, with a file git does not track."""
    root = world / "repo"
    (root / ".daw").mkdir(exist_ok=True)
    (root / "a.py").write_text("A = 1\n")
    (root / "lcov.info").write_text("SF:a.py\nDA:1,1\nend_of_record\n")
    local = {"command": "%s -c pass" % sys.executable}
    cov = {"format": "lcov", "report": "lcov.info", "floor": 0}
    said = daw_coverage.record(str(root), TICKET, local, cov, 0)
    return said if "NOT measured" in said else None


def floor(world):
    root, base = str(world / "repo"), git(world / "repo", "rev-parse", "origin/main")
    got = {"change": {"base": base}, "totals": {}, "report": {"path": "x"}, "format": "lcov"}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(daw_coverage, "_judged", lambda *_: ({"floor": 0}, got, None))
        mp.setattr(daw_coverage, "_numbers", lambda *_: "")
        found = daw_coverage.verify_findings(root, TICKET)
    return next((said for level, said in found if level == "fail"), None)


def lost_tests(world):
    """VERIFY's reading of the tests a change lost, with one test file changed."""
    root = world / "repo"
    (root / ".daw").mkdir(exist_ok=True)
    (root / ".daw" / "config.yml").write_text(
        'version: 2\ntests:\n  levels:\n    unit:\n      paths: ["tests/**"]\n')
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_a.py").write_text("def test_a(): pass\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "a test, on the default branch")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    (root / "tests" / "test_a.py").write_text("def test_a(): return\n")
    with pytest.MonkeyPatch.context() as mp:
        # The settings on this disk, not the ones the ticket recorded.
        mp.setattr(daw_config, "_ticket_config", lambda _: None)
        found = daw_levels.verify_findings(str(root), TICKET, "")
    assert "F-VER-10" in [rule for rule, _, _ in found], found
    return next((said for _, level, said in found if level == "fail"), None)


def screen_tested(world):
    """`daw verify` of a screen and an e2e test the branch commits: it has one only
    once git said what changed and gave the test as HEAD holds it."""
    root = world / "repo"
    (root / ".daw").mkdir(exist_ok=True)
    (root / ".daw" / "config.yml").write_text(
        'version: 2\ntests:\n  levels:\n    e2e:\n      asks: ["web/**"]\n      paths: ["e2e/**"]\n')
    for path, text in (("e2e/page.spec.ts", "test('shows it', () => {})\n"), ("web/page.ts", "x\n")):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "the page")
    with prepared():
        state = dict(json.loads(state_of(world).read_text()),
                     config=daw_config.record(str(root), TICKET))
    try:
        return daw_levels.screen_missing(str(root), state, commits=True)
    except ask.CouldNotAsk as why:
        return str(why)


def passed_threat(world):
    """The state of a ticket in CODE whose named file is plain code: its edge
    passed `threat`."""
    state = json.loads(state_of(world).read_text())
    run = {key: state[key] for key in ("ticket", "tier", "graph")}
    state.update(phase="CODE", steps={"files": ["src/a.py"], "added": []}, history=[
        dict(run, **{"from": "CLASSIFY", "to": "DEFINE"}),
        dict(run, **{"from": "PLAN", "to": "CODE", "passed": [{
            "gate": "threat", "reason": "a FEAT owes no `threat` for the files it names"}]})])
    return state


def added_steps(world):
    """The block marker of a ticket in CODE whose branch changed plain code, and
    `.gitignore` as a hook does: it moves only once git said which files."""
    root, state = world / "repo", passed_threat(world)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "a.py").write_text("A = 1\n")
    with open(root / ".gitignore", "a", encoding="utf-8") as fh:
        fh.write(".daw-paused/\n")
    return vt.added_refusal(str(root), state, vt.graph_for(GRAPH, state))


def sensitive_write(world):
    """A write in CODE to a file git ignores, by a name that owes a threat model:
    it goes through only once git said that it is no change of the ticket's."""
    root = os.path.realpath(world / "repo")
    with open(os.path.join(root, ".gitignore"), "a", encoding="utf-8") as fh:
        fh.write("build/\n")
    return vt.sensitive_write_denied(os.path.join(root, "build", "auth", "login.py"), root,
                                     passed_threat(world), str(state_of(world)), GRAPH)


def credentials(world):
    (world / "repo" / "left.txt").write_text("x\n")
    return refusal(lambda: daw_run.scrub_changes(str(world / "repo"), {}), daw_run.Refused)


def start_a_run(world):
    """`daw run`, as far as whether the ticket may start: nothing is started."""
    class Started(Exception):
        pass

    def started(*_, **__):
        raise Started
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(daw_run, "check_tool", lambda *_: "claude")
        mp.setattr(daw_lease, "take", started)
        with contextlib.suppress(Started):
            return refusal(lambda: daw_run.run(str(world / "repo"), TICKET, env=dict(os.environ)),
                           daw_run.Refused)


def park(world):
    return refusal(lambda: daw_park.park(str(world / "repo"), TICKET, "question", "which?"),
                   daw_park.Refused)


def park_apart(world):
    """From a checkout that is not on the ticket's branch, and stays so."""
    git(world / "repo", "checkout", "-q", "main")
    return refusal(lambda: daw_park.park_apart(str(world / "repo"), TICKET, "gate-limit", "why"),
                   daw_park.Refused)


def worktree(*argv):
    return lambda world: script("ticket_worktree", *argv, "--ticket", "T-1", "--root",
                                world / "repo", cwd=world)


def reopened(world):
    """A worktree git still lists, and nobody has any more."""
    with prepared():
        worktree("open")(world)
    shutil.rmtree(world / "repo--wt-t-1")
    return worktree("open")(world)


def dropped(world):
    with prepared():
        assert worktree("open")(world) is None
    return worktree("close", "--drop", "given up")(world)


def merged(world):
    root = world / "repo"
    with prepared():
        assert worktree("open")(world) is None
    git(root, "remote", "set-url", "origin", "https://github.com/acme/project.git")
    with forge_says(world, "gh", '[{"number": 7, "state": "MERGED", "headRefName": "feat/T-1-x"}]'):
        return worktree("close")(world)


def members(world):
    """The members' sections written from the map, and committed in each clone."""
    catalog = load("family_catalog")
    root = world / "ws"
    (root / "AGENTS.md").write_text((world / "repo" / "AGENTS.md").read_text())
    (root / "daw-family.md").write_text(
        "| Repo | Provides | Consumed by | Consumes |\n|---|---|---|---|\n"
        "| repo | an API | none | none |\n")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        done = catalog.write_members(str(root), str(world), "acme/ws")
    return out.getvalue() if done < 1 else None


def bootstrapped(world):
    """A family with no map yet: its seed goes up as a pull request."""
    catalog = load("family_catalog")
    text = "\n## Repo family\n\n| Field | Value |\n|---|---|\n| Family | f |\n| Workspace | acme/n |\n"
    folder = world / "bin"
    folder.mkdir()
    (folder / "gh").write_text(
        '#!/bin/sh\ncase "$2" in\n clone) git clone -q "%s" "$4";;\n'
        " create) echo https://github.com/acme/n/pull/3;;\nesac\n" % (world / "origin.git"))
    (folder / "gh").chmod(0o755)
    before = refs(world / "origin.git")
    with pytest.MonkeyPatch.context() as mp, contextlib.redirect_stdout(io.StringIO()) as out:
        mp.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])
        mp.setattr(catalog, "_org_repos", lambda org: (["n"], None))
        mp.setattr(catalog, "fetch_remote", lambda slug: (text, "1"))
        assert catalog.bootstrap("acme", write=True) == 0
    pushed = refs(world / "origin.git") != before
    if pushed and "abierto" not in out.getvalue():
        git(world / "origin.git", "branch", "-D", "chore/daw-family-bootstrap")
    return None if "abierto" in out.getvalue() else out.getvalue()


def map_proposed(world):
    """The family map goes up as a pull request, and its clone goes away."""
    catalog = load("family_catalog")
    folder = world / "bin"
    folder.mkdir()
    (folder / "gh").write_text(
        '#!/bin/sh\ncase "$2" in\n clone) git clone -q "%s" "$4";;\n'
        " create) echo https://github.com/acme/n/pull/3;;\nesac\n" % (world / "origin.git"))
    (folder / "gh").chmod(0o755)
    before = refs(world / "origin.git")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])
        mp.setattr(catalog.forge, "map_file", lambda slug, why: {
            "status": "no-file", "text": None, "sha": "1" * 40, "public": False})
        said = refusal(lambda: catalog.open_map_pr(
            "acme/n", "version: 1\nfamilies:\n  f:\n    repos: [n]\n", "the map", "why"), SystemExit)
    left = [ref.split()[0] for ref in refs(world / "origin.git") if ref not in before]
    if said and left:                       # pushed, with no pull request: the refusal names it
        assert left[0][len("refs/heads/"):] in said, said
        git(world / "origin.git", "update-ref", "-d", left[0])
    return said


INDEX = ("| Repo | Ticket | Scope | Depends on | Status |\n|---|---|---|---|---|\n"
         "| acme/child | T-1a | a part | none | active |\n")


def indexed(top):
    """The workspace of an initiative, its index on origin's default branch."""
    origin = lease_of.make_origin(top)
    root = lease_of.clone(top, origin, "repo")
    (root / "docs" / "daw" / "prd").mkdir(parents=True)
    (root / "docs" / "daw" / "prd" / "prd-T-1.md").write_text(INDEX)
    (root / "daw-family.md").write_text("# f\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "the index")
    git(root, "push", "-q", "origin", "main")
    git(root, "remote", "set-url", "origin", "https://github.com/acme/ws.git")


def indexed_here(top):
    """The same, with an origin its clone can be brought up to date from."""
    indexed(top)
    git(top / "repo", "remote", "set-url", "origin", str(top / "origin.git"))


def index(*argv):
    """`family_index_pr.py`, on a forge that says yes to everything."""
    def step(world):
        folder = world / "bin"
        folder.mkdir()
        (folder / "content").write_text(base64.b64encode(INDEX.encode()).decode())
        (folder / "gh").write_text("""#!/bin/sh
case "$1 $2" in
 api*) cat "%(bin)s/content";;
 "pr list") echo '[{"number": 9, "headRefName": "feat/T-1a-x", "state": "MERGED"}]';;
 "pr view") echo '{"state": "OPEN", "files": [{"path": "docs/daw/prd/prd-T-1.md"}]}';;
 "pr create") echo https://github.com/acme/ws/pull/77;;
 "repo clone") git clone -q "%(origin)s" "$4";;
esac
""" % {"bin": folder, "origin": world / "origin.git"})
        (folder / "gh").chmod(0o755)
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])
            said = script("family_index_pr", *argv, "--root", world / "repo", cwd=world)
        if said and "chore/T-1-row-child" in git(world / "origin.git", "branch"):
            # Its branch is there with no pull request: it must be the last step's.
            assert "gh pr create" in said, said
            git(world / "origin.git", "branch", "-q", "-D", "chore/T-1-row-child")
        return said
    return step


def specs_step(world):
    return refusal(lambda: daw_specs.run_step(str(world / "repo"), specs_of.TICKET,
                                              specs_of.STATE), daw_specs.SpecsUnknown)


def specs_back(world):
    root = str(world / "repo")
    with prepared():
        assert specs_step(world) is None
    before = kept(world)
    said = refusal(lambda: daw_specs.revert_step(
        root, specs_of.TICKET, dict(specs_of.STATE, phase="VERIFY")), daw_specs.SpecsUnknown)
    assert said is None or kept(world) == before
    return said


def specs_approved(world):
    return refusal(lambda: daw_specs.approval_line(
        str(world / "repo"), specs_of.TICKET, dict(specs_of.STATE, phase="PLAN")),
        daw_specs.SpecsUnknown)


def specs_merge(world):
    root = world / "repo"
    before = merge_of.everything(root)
    said = script("daw", "specs", "apply", cwd=root)
    assert said is None or merge_of.everything(root) == before
    return said


def specs_verified(world):
    """`daw verify` on a closed ticket's descriptions: no verdict is no pass."""
    root, state = str(world / "repo"), dict(specs_of.STATE)
    with prepared():
        assert specs_step(world) is None
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "closed")
    rows = daw_specs.verify_findings(root, specs_of.TICKET, state)
    bad = [why for verdict, _, why in rows if verdict != "PASS"]
    return " ".join(bad) or None


def specs_undone(world):
    """The undo of a step, for a transition that did not land."""
    with prepared():
        undo = daw_specs.run_step(str(world / "repo"), specs_of.TICKET, specs_of.STATE)
    return undo()


def specs_edited(world):
    """`daw verify` on a change edited after it was applied: git says which file."""
    root = world / "repo"
    with prepared():
        assert specs_step(world) is None
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "closed")
    for path in (root / "openspec" / "changes" / "archive").glob("*/proposal.md"):
        path.write_text("another reason\n")
    rows = daw_specs.verify_findings(str(root), specs_of.TICKET, dict(specs_of.STATE))
    return " ".join(why for verdict, _, why in rows if verdict == daw_specs.NO_VERDICT) or None


def staged_by_hand(world):
    """The same, staged by hand and put back on disk."""
    path = world / "repo" / "openspec" / "specs" / "invoices" / "spec.md"
    was = path.read_text()
    path.write_text(was + "\nedited by hand\n")
    git(world / "repo", "add", "-A")
    path.write_text(was)
    return by_hand(world, edit="")


def by_hand(world, edit="\nedited by hand\n"):
    """A fix, whose descriptions nobody may have edited by hand."""
    root, m = world / "repo", daw_specs
    path = root / "openspec" / "specs" / "invoices" / "spec.md"
    path.write_text(path.read_text() + edit)

    def step():
        base = m._merge_base(str(root))
        try:
            m._not_by_hand(str(root), specs_of.TICKET, base[0], base[1], set())
        except m.SpecsRefused as why:
            if isinstance(why, m.SpecsUnknown):
                raise
    return refusal(step, m.SpecsUnknown)


def blocks_in(world):
    """One start of the blocks: what is there, the first integrated, the second's
    worktree opened again with what it held handed on, and closed."""
    root = str(world / "repo")
    with prepared():
        plan = daw_blocks.plan(root, TICKET)[0]

    def start():
        b = daw_blocks._Blocks(root, root, TICKET, "claude", "s-1", {}, plan, lambda: None, 1,
                               lambda line: None)
        b.recover()
        b._check_start()
        assert sorted(b.ready) == [1], "the reviewed block was not found"
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(b, "_advance", lambda: None)
            b._integrate(1)
            assert b.done == {1}
            b._worktree(2)
        assert "previous.patch" in " ".join(os.listdir(
            os.path.join(root, ".daw-work", "blocks", TICKET)))
        return b
    return refusal(start, daw_blocks.Refused, ask.CouldNotAsk)


def block_committed(world):
    """An attempt that wrote a file its block does not list, and then its own."""
    root = str(world / "repo")
    with prepared():
        b = daw_blocks._Blocks(root, root, TICKET, "claude", "s-1", {},
                               daw_blocks.plan(root, TICKET)[0], lambda: None, 1,
                               lambda line: None)
    tree = world / "repo--wt-feat-007-block-2"
    job = {"block": 2, "tree": str(tree), "base": git(tree, "rev-parse", "HEAD"), "attempt": 1}
    (tree / "README.md").write_text("changed\n")
    (tree / "extra.py").write_text("x\n")

    def step():
        with pytest.raises(daw_blocks._Ended, match="does not list"):
            b._commit(job)
        assert not (tree / "extra.py").exists()
        b._commit(job)
    return refusal(step, daw_blocks.Refused)


def block_attempted(world):
    """An attempt whose reviewer leaves a file behind: it is put back."""
    root = str(world / "repo")
    tree = world / "repo--wt-feat-007-block-2"
    with prepared():
        b = daw_blocks._Blocks(root, root, TICKET, "claude", "s-1", {},
                               daw_blocks.plan(root, TICKET)[0], lambda: None, 1,
                               lambda line: None)

    def tool(job, who, prompt):
        if who != "implementer":
            (tree / "left.txt").write_text("a reviewer's\n")
        return "%s: PASS" % who
    job = {"block": 2, "tree": str(tree), "base": git(tree, "rev-parse", "HEAD"), "attempt": 1}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(b, "_tool", tool)
        mp.setattr(b, "_test", lambda *_: None)
        said = refusal(lambda: b._attempt(job), daw_blocks.Refused)
    assert said or not (tree / "left.txt").exists()
    return said


def block_in_conflict(world):
    """The first block's file is on the ticket's branch already, and other."""
    root = world / "repo"
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "a.py").write_text("X = 2\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "something else")
    git(root, "push", "-q", "origin", BRANCH)
    before = kept(world)
    with prepared():
        plan = daw_blocks.plan(str(root), TICKET)[0]

    def start():
        b = daw_blocks._Blocks(str(root), str(root), TICKET, "claude", "s-1", {},
                               plan, lambda: None, 1, lambda line: None)
        b.recover()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(b, "_reopen", lambda *_: None)
            mp.setattr(b, "_undo", lambda head, real=b._undo: real(head))
            b._integrate(1)
    said = refusal(start, daw_blocks.Refused, ask.CouldNotAsk)
    if said and "reset" not in said:
        assert kept(world)["heads"] == before["heads"]
    return said


def session_blocks(world):
    """`daw blocks`, as far as whether they may start here."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(daw_blocks, "plan", lambda *_: (None, "one by one"))
        return refusal(lambda: daw_blocks.for_session(str(world / "repo"), TICKET, "s-1",
                                                      env=dict(os.environ)),
                       daw_blocks.Refused, ask.CouldNotAsk)


# (the file that runs it, name, the world, the step, what of the world it may have moved
# before it refused). Three files, because one of them alone outgrew a shard of the suite
# (#275): a new step goes into the one that takes least, and `SHARES` with it.
STEPS = [
    (GUARDS, "the hook, before a write", quick_fix,
     lambda w: hook(w, "pre", "Write", file_path=str(w / "repo" / "a.py"), content="A = 2\n"), ()),
    (GUARDS, "the hook, before a commit", in_define, staged, None),
    (GUARDS, "the hook, before a taken ticket moves", taken, lambda w: hook(
        w, "pre", "Bash", command="python3 .daw/scripts/transition.py --resume %s --to PLAN "
        "--action x --session s-1 --write" % TICKET), ()),
    (GUARDS, "the hook, with no local branch", taken, hook_from_main, None),
    (GUARDS, "the hook, after a command", in_define, lambda w: hook(w, "post", "Bash", command="ls"), ()),
    (TICKETS, "a claim", in_closeout, lambda w: move(w, "--claim", "commit", "--session", "s-1"), ()),
    (TICKETS, "a pause", in_define, lambda w: move(w, "--to", "IDLE", "--action", "pause: x"), ()),
    (TICKETS, "leaving CLASSIFY", classified, lambda w: move(
        w, "--to", "DEFINE", "--type", "FEAT", "--ticket", TICKET, "--title", "t",
        "--branch-name", "product-catalog", "--action", "classified"), ("HEAD", "heads", "worktrees")),
    (TICKETS, "a resume", paused, lambda w: move(w, "--resume", TICKET), ()),
    (GUARDS, "the commit gate", in_define, claim("commit"), ()),
    (GUARDS, "the pr gate, by its branch", on_github, pr_gate(False), ()),
    (GUARDS, "the pr gate, by its receipt", on_github, pr_gate(True), ()),
    (TICKETS, "a take", in_define, take, ()),
    (TICKETS, "a take over", in_define, take_over, None),
    (TICKETS, "a take from another branch", in_define, elsewhere, None),
    (TICKETS, "a take with no local branch", in_define, only_on_origin, None),
    (TICKETS, "a park from another branch", in_define, park_apart, None),
    (TICKETS, "a release", taken, lambda w: refusal(
        lambda: daw_lease.release(str(w / "repo"), TICKET, "s-1"), daw_lease.Refused), ()),
    (TICKETS, "the release at the closeout", closed_pr, release_committed, ()),
    (TICKETS, "a new ticket with its notes", in_define, new_with_notes, None),
    (TICKETS, "a ticket's notes", in_define, notes_read, None),
    (TICKETS, "the PRD's copy of a split ticket", in_define, prd_read, None),
    (GUARDS, "what blocks a ticket", in_define, blockers, ()),
    (GUARDS, "what blocks a ticket, with no origin", without_registry, no_origin, None),
    (SPECS, "the parts of a split, verified", in_define, verified_family, ()),
    (SPECS, "the parts of a split, together", all_merged, parts_together, ()),
    (SPECS, "the workspace's rules", family, workspace_config, ()),
    (SPECS, "the workspace's registry", family, members_registry, ()),
    (SPECS, "the workspace itself", family, own_workspace, None),
    (GUARDS, "the coverage", in_define, coverage, None),
    (GUARDS, "the coverage's floor", in_define, floor, ()),
    (GUARDS, "the tests a change lost", in_define, lost_tests, None),
    (GUARDS, "the e2e test of a changed screen", in_define, screen_tested, None),
    (GUARDS, "the steps the branch's files add", in_define, added_steps, None),
    (GUARDS, "the write of a sensitive file", in_define, sensitive_write, None),
    (GUARDS, "the credentials a run left", in_define, credentials, None),
    (GUARDS, "a run's start", in_define, start_a_run, ()),
    (GUARDS, "a park", in_define, park, ()),
    (GUARDS, "a worktree opened", in_define, worktree("open"), ()),
    (GUARDS, "a worktree opened again", in_define, reopened, None),
    (GUARDS, "a worktree dropped", in_define, dropped, None),
    (GUARDS, "a worktree closed", in_define, merged, None),
    (SPECS, "the members' sections", family, members, ("nothing",)),
    (SPECS, "a family's first map", in_define, bootstrapped, ()),
    (SPECS, "the family map, proposed", in_define, map_proposed, ()),
    (SPECS, "the index, published", in_define, index("publish", "--ticket", TICKET), ()),
    (SPECS, "the index, merged", indexed_here, index("merge", "--pr", "7", "--repo", "acme/ws"), ()),
    (SPECS, "a row of the index", indexed, index("update-row", "--ticket", "T-1", "--repo-row",
                                          "acme/child", "--status", "done"), ()),
    (SPECS, "the descriptions, into CLOSEOUT", closing, specs_step, ()),
    (SPECS, "the descriptions, taken back", closing, specs_back, None),
    (SPECS, "the descriptions, undone", closing, specs_undone, None),
    (SPECS, "the descriptions, edited after", closing, specs_edited, None),
    (SPECS, "the descriptions, approved", closing, specs_approved, ()),
    (SPECS, "the descriptions, in a merge", in_merge, specs_merge, ()),
    (SPECS, "the descriptions, verified", closing, specs_verified, None),
    (SPECS, "the descriptions of a fix", closing, by_hand, None),
    (SPECS, "the descriptions of a fix, staged", closing, staged_by_hand, None),
    (GUARDS, "the blocks", in_blocks, blocks_in, None),
    (GUARDS, "a block's commit", in_blocks, block_committed, None),
    (GUARDS, "a block's attempt", in_blocks, block_attempted, None),
    (GUARDS, "a block in conflict", in_blocks, block_in_conflict, None),
    (GUARDS, "a session's blocks", in_blocks, session_blocks, ()),
]

# What each file answers for: every function `protects` names in `test_ask_rule.py`, in the
# file whose steps make a question of it fail, by its script.
SHARES = {
    GUARDS: {
        "daw_blockers.py": "Asker._has_registry",
        "daw_blocks.py": "_worktrees _Blocks._has _Blocks._save _Blocks._changed "
                         "_Blocks._put_back _Blocks._attempt _Blocks._commit "
                         "_Blocks._check_start _Blocks._unjudged _Blocks._worktree "
                         "_Blocks._hand_on _Blocks._remove _Blocks._integrate _Blocks._clash "
                         "_Blocks._undo for_session",
        "daw_coverage.py": "merge_base changed_lines measure_base base_floor",
        "daw_lease.py": "ticket_ref",
        "daw_levels.py": "_changed _tests _at_head",
        "daw_run.py": "scrub_changes",
        "daw_steps.py": "changed _differ _gained left_out",
        "hook-gate.py": "staged_ticket_folder_altered",
        "ticket_worktree.py": "_toplevel _worktrees _default_ref open_wt close_wt",
        "validate-transition.py": "_branch_insertions _commit_evidence_missing "
                                  "_specs_uncommitted _pr_evidence_missing "
                                  "_journal_prefix_rewritten",
    },
    TICKETS: {
        "daw_lease.py": "has_origin _ls_remote _fetch push state_at fetch_heartbeat "
                        "ticket_branch remote_heads ticket_worktree _checkout apart _catch_up _commit "
                        "checkpoint release_committed",
        "daw_state.py": "current_branch",
        "daw_tickets.py": "load_notes load_prd probe fetch names_at load load_all _author "
                          "_signs _commit _push repo_name inside_checkout unpublished",
        "transition.py": "signing_blocked _commit_folder _commit_and_push "
                         "_settle_closed_folders _default_branch _open_branch _resume_checkout "
                         "_pre_pause_header",
    },
    SPECS: {
        "daw_specs.py": "_blob_at _commit_at _listed_at _archived_here _approved _index_entries "
                        "_stage _index_as _not_ignored _in_index _not_by_hand _way_back "
                        "_merge_head _base_now _as_staged _in_conflict _files_sealed _files_at "
                        "_changed _described_at",
        "daw_tickets.py": "_workspace_clone",
        "daw_verify.py": "_registry",
        "daw_whole.py": "_at_the_tip _on_the_branch whole",
        "daw_workspace.py": "agents_text _own_slug holds_map _default_branch _from_clone",
        "family_catalog.py": "write_members _standing bootstrap _push_map _map_pull_request",
        "family_index_pr.py": "_ws_slug publish _leash merge _row_ticket update_row",
    },
}


def steps_of(name):
    """The steps file NAME runs, as `parametrize` takes them: each row without its file."""
    mine = [s for s in STEPS if s[0] == name]
    return {"argvalues": [s[2:] for s in mine], "ids": [s[1].replace(" ", "-") for s in mine]}


def fails_each_question(name, worlds, monkeypatch, build, step, moved):
    """Step STEP of file NAME refuses each question that fails, and goes on with none."""
    monkeypatch.setattr(ask, "_NOTICED", set())
    RAN.add(step)
    nth = 0
    while True:
        world = worlds(build)
        before = None if moved is None else kept(world)
        fault = Fault(nth)
        monkeypatch.setattr(ask, "_start", fault)
        said = step(world)
        monkeypatch.setattr(ask, "_start", REAL)
        if not nth:
            assert said is None, "it does not go through with every question answered: " + said
            assert fault.asked, "nothing that protects asks anything here"
            nth, total = 1, fault.asked
            continue
        if fault.who is None:
            break
        where = "%s:%s, `%s`" % (fault.who + (" ".join(fault.question),))
        assert said, "it went on past a question that could not be asked: " + where
        assert names_it(said, fault.question), "%s said only: %s" % (where, said)
        if before is not None:
            now = kept(world)
            for what in before:
                assert what in moved or now[what] == before[what], "%s moved after %s" % (what, where)
        FAILED[name].add(fault.who)
        shutil.rmtree(world)
        nth += 1
        assert nth <= total + 40, "it asks without end"


def none_left_out(name):
    """Every function of NAME's share had a question fail in a step of that file."""
    if any(s[3] not in RAN for s in STEPS if s[0] == name):
        pytest.skip("only some of the steps ran")
    missing = sorted(set(shared(name)) - FAILED[name])
    assert not missing, "no step of %s fails a question of:\n%s" % (
        name, "\n".join("%s: %s" % who for who in missing))


def shared(name):
    """The (script, function) pairs of NAME's share."""
    return [(script, f) for script, functions in SHARES[name].items() for f in functions.split()]
