"""#284: the steps a ticket owes are worked out again from what it really changed.

Once a ticket entered CODE, `daw_steps.of_ticket` adds the files that differ from
the merge base with the default branch, `daw_steps.changed`, to the ones its box,
its cause and its Spec name. They only add. Every forward edge, the block marker
and `daw steps <ID>` ask it, and so does `daw verify`, from the commits alone.

The tickets are walked by the real scripts, in repositories with a bare `origin`,
and `daw verify` runs on a clone, as CI does. No model and no forge.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_real_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


S = _load("test_steps_gates")           # a type walked by the real scripts, and by hand
V = _load("test_specs_verify")          # a FEAT's documents, its scan and its reports
P, D, vt = V.P, V.D, S.vt
TICKET, BRANCH = V.TICKET, V.BRANCH
CODE, LOGIN = "app/public.py", "src/auth/login.py"
# The FEAT of the walk names plain code, so it owes no threat model.
P.SPEC_TEXT = P.SPEC_TEXT.replace("app/routes/public.py", CODE)
REPORTS = "docs/daw/reports/tests-%s.md" % TICKET


def steps():
    """The module, asked for inside a test: without the contracts the test fails
    an assertion."""
    import daw_steps
    for name in ("changed", "of_ticket"):
        assert hasattr(daw_steps, name), "daw_steps has no `%s`" % name
    return daw_steps


def changed(repo, commits=False):
    return steps().changed(str(repo), commits)


def owed(repo, state=None, commits=False):
    """`{step: its row}` of the ticket the FEAT's folder holds, or of `state`."""
    rows = steps().of_ticket(str(repo), state or V.state(repo), commits)
    return {row["step"]: row for row in rows}


def shell(repo, command):
    """A command of a shell, which no write hook sees."""
    subprocess.run(["sh", "-c", command], cwd=str(repo), check=True)


def sensitive(repo, rel=LOGIN):
    shell(repo, 'mkdir -p "$(dirname %s)" && echo "x = 1" > %s' % (rel, rel))


def to(repo, phase):
    return P.transition(repo, "--to", phase, "--action", "on: " + phase, "--write")


def committed(repo, message="feat: it"):
    P.git(repo, "add", "-A")
    P.git(repo, "commit", "-q", "-m", message)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """A FEAT in CODE, its code written and the gates of CODE earned: all its
    Spec names is plain code, so it passed `threat`."""
    base = tmp_path_factory.mktemp("real")
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as mp:
        D._set_env(base / "home", mp)
        repo = P.make_repo(base)
        P.to_plan(repo)
        P.earn_spec(repo)
        V.scan(repo)
        P.ok(to(repo, "CODE"))
        P.write(repo, CODE, "def form():\n    return 1\n")
        P.write(repo, P.TESTS, "".join("def %s():\n    pass\n\n\n" % name
                                       for name in P.SCENARIO_TESTS.values()))
        P.write(repo, REPORTS, P._fixture(
            'cat > "$VP/docs/daw/reports/tests-FEAT-001.md" <<\'TSTEOF\'', "TSTEOF").replace(
                "80% (AGENTS.md)", "80% (default)"))
        P.write(repo, D.SAST, D.V._worked("daw-security-sast", D.V.TESTS_DOC, TICKET))
        S.documents(P, repo, TICKET)
        V.validator(repo, "validate_tests.py", REPORTS)
        V.validator(repo, "validate_sast.py", D.SAST)
        committed(repo)
        P.ok(P.transition(repo, "--claim", "tests", "--claim", "sast", "--write"))
        S.G.hooks_pass(repo)
    return base


@pytest.fixture()
def repo(built, tmp_path, monkeypatch):
    return V.copy_of(built, tmp_path, monkeypatch)


def ci(repo, tmp_path, branch=BRANCH):
    """The branch as CI checks it out."""
    P.git(repo, "push", "-q", "origin", "HEAD")
    there = tmp_path / "ci"
    P.git(tmp_path, "clone", "-q", "--branch", branch,
          P.git(repo, "remote", "get-url", "origin"), str(there))
    P.git(there, "checkout", "-q", "--detach")
    return there


def bad(repo, *rules, branch=BRANCH):
    """What `daw verify` does not pass, of these rules."""
    r = D.verify(repo, branch=branch, today=None)
    return [ln for ln in r.stdout.splitlines() if ln.startswith(("FAIL ", "NO VERDICT "))
            and any(rule in ln for rule in rules)]


# ── C3: a sensitive file the hook did not see ────────────────────────────────

def test_c3_the_step_is_asked_when_code_ends_and_earned_by_going_back(repo):
    moved = {e["to"]: e for e in V.state(repo)["history"] if e["from"] != e["to"]}
    assert moved["CODE"]["passed"] == S.whys("FEAT", "threat") and "threat" not in owed(repo)
    sensitive(repo)
    row = owed(repo)["threat"]
    assert row["path"] == LOGIN and row["rule"].startswith("sensitive: the built-in rule `")
    before = V.state(repo)
    r = to(repo, "VERIFY")
    assert r.returncode == 2 and V.state(repo) == before, r.stderr
    for said in ("PLAN->CODE was taken", "owes `threat`", "[%s]" % LOGIN, "Go back to PLAN"):
        assert said in r.stderr, r.stderr
    # A command with no edge and no move of the marker is asked nothing.
    S.G.hooks_pass(repo)
    printed = subprocess.run([sys.executable, S.G.DAW, "steps", TICKET, "--repo", str(repo)],
                             capture_output=True, text=True)
    assert "threat      sensitive: " in printed.stdout and "[%s]" % LOGIN in printed.stdout
    # Back in PLAN the code is still there, so the edge asks for what it owes.
    P.ok(to(repo, "PLAN"))
    assert owed(repo)["threat"] == row
    S.G.hooks_pass(repo)
    V.validator(repo, "validate_spec.py", P.SPEC)
    P.ok(P.transition(repo, "--claim", "spec", "--write"))
    r = to(repo, "CODE")
    assert r.returncode == 2 and "the threat gate" in r.stderr, r.stderr
    threat = "docs/daw/security/threat-%s.md" % TICKET
    P.write(repo, threat, P._fixture('cat > "$VTM/threat-FEAT-001.md" <<\'TMEOF\'', "TMEOF")
            .replace("app/routes/public.py", CODE))
    V.validator(repo, "validate_threat.py", threat)
    P.ok(P.transition(repo, "--claim", "threat", "--write"))
    P.ok(to(repo, "CODE"))
    assert "passed" not in S.last(repo, TICKET)
    V.validator(repo, "validate_tests.py", REPORTS)
    V.validator(repo, "validate_sast.py", D.SAST)
    P.ok(P.transition(repo, "--claim", "tests", "--claim", "sast", "--write"))
    P.ok(to(repo, "VERIFY"))
    S.G.hooks_pass(repo)


def test_c3_daw_verify_fails_in_ci_naming_the_file_nobody_modelled(repo, tmp_path):
    steps()
    P.ok(to(repo, "VERIFY"))
    there = ci(repo, tmp_path)
    assert bad(there, "V3-journal") == []
    # What a build leaves in the checkout is no change of the ticket's.
    sensitive(there)
    assert bad(there, "V3-journal") == []
    P.git(there, "add", "-A")
    assert bad(there, "V3-journal") == []
    P.git(there, "commit", "-q", "-m", "feat: a login")
    said, = bad(there, "V3-journal")
    for word in ("FAIL", "PLAN->CODE", "owes `threat`", "[%s]" % LOGIN):
        assert word in said, said


@pytest.fixture(scope="module")
def doc_closed(tmp_path_factory):
    """A DOC over a guide, closed and pushed, and its `daw verify` checkout."""
    made = S.closed.__wrapped__(tmp_path_factory)
    return made[0]


def test_c3_a_closed_ticket_fails_it_too_in_its_journal_and_its_receipt(doc_closed, tmp_path,
                                                                        monkeypatch):
    """A DOC passed every gate, and the code came in after them: `define` and the
    receipt of no change are both asked again."""
    steps()
    D._set_env(doc_closed / "home", monkeypatch)
    branch = S.G.TYPES["DOC"][2]
    there = ci(doc_closed / "first", tmp_path, branch)
    assert bad(there, "V1-", "V3-", branch=branch) == []
    sensitive(there)
    assert bad(there, "V1-", "V3-", branch=branch) == []
    committed(there)
    receipt, journal = sorted(bad(there, "V1-", "V3-", branch=branch))
    assert "specs-applied.json" in receipt and "has no change" in receipt, receipt
    assert "DEFINE->PLAN" in journal and "[%s]" % LOGIN in journal, journal
    # A checkout with no default branch to compare with says nothing, and passes nothing.
    P.git(there, "remote", "set-head", "origin", "--delete")
    P.git(there, "update-ref", "-d", "refs/remotes/origin/main")
    lines = bad(there, "V1-", "V3-", branch=branch)
    assert len(lines) == 2, lines
    for line in lines:
        assert line.startswith("NO VERDICT ") and "no merge base with the default branch" in line


# ── A ticket walked by hand, for the hooks and for one step at a time ───────

@pytest.fixture()
def project(tmp_path, monkeypatch):
    """A repository with one commit on `main`, and the ticket's branch."""
    monkeypatch.setenv("HOME", str(tmp_path))
    D._set_env(tmp_path, monkeypatch)
    root = tmp_path / "proj"
    root.mkdir()
    P.git(root, "init", "-q", "-b", "main")
    P.write(root, "src/list.py", "def rows():\n    return []\n")
    P.write(root, "src/old.py", "x = 1\n")
    P.write(root, ".gitignore", "*.pyc\n")
    committed(root, "init")
    P.git(root, "checkout", "-q", "-b", "chore/it")
    return root


def in_code(project, phase="CODE", type_="TASK", files=("src/list.py",), **more):
    """A ticket that walked to `phase` by hand, and passed what its files do not owe."""
    old = S.standing(project, type_, phase, *files, **more)
    for entry in old["history"]:
        gates = {"PLAN": ("define",), "CODE": ("spec", "threat")}.get(entry["to"])
        if gates and type_ == "TASK":
            entry["passed"] = S.whys(type_, *gates)
    return old


def lands(project, state):
    """What the post hook says once `state` is on the disk."""
    path = str(project / ".daw-state.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    try:
        return vt.decide_post(path, S.GRAPH) or ""
    except vt.Block as why:
        return str(why)


def reviewed(project):
    for n in (1, 2):
        P.write(project, ".daw-work/review-block-%d.md" % n, "verifier: PASS\narch: PASS\n")


# ── C4: what was named is owed, touched or not ───────────────────────────────

def test_c4_a_sensitive_file_named_and_never_touched_is_owed_in_every_phase(project):
    """Its Spec names the login, and the branch changed plain code alone."""
    P.write(project, "src/list.py", "def rows():\n    return [1]\n")
    S.S.spec(project, "TASK", "src/list.py", LOGIN)
    assert set(changed(project)) == {"src/list.py"}
    want = {step: dict(row) for step, row in owed(project, in_code(project, "PLAN")).items()}
    assert want["threat"]["path"] == LOGIN
    for phase in ("CODE", "VERIFY", "CLOSEOUT"):
        state = in_code(project, phase)
        assert owed(project, state) == want == owed(project, state, commits=True), phase


def test_c4_when_the_ticket_closes_its_threat_model_is_still_owed(doc_closed, tmp_path,
                                                                 monkeypatch):
    """A DOC whose Spec names the login nobody touched: at the edge that closes
    it, and once it is closed."""
    steps()
    D._set_env(doc_closed / "home", monkeypatch)
    branch = S.G.TYPES["DOC"][2]
    there = ci(doc_closed / "first", tmp_path, branch)
    P.git(there, "checkout", "-q", branch)
    S.S.spec(there, "DOC", "docs/guide.md", LOGIN)
    committed(there, "docs: a spec")
    assert S.G.saved_state(there, S.DOC)["phase"] == "CLOSEOUT"
    r = to(there, "IDLE")
    assert r.returncode == 2 and "was taken" in r.stderr and "[%s]" % LOGIN in r.stderr, r.stderr
    done = V.copy_of(doc_closed, tmp_path, monkeypatch)
    S.S.spec(done, "DOC", "docs/guide.md", LOGIN)
    committed(done, "docs: a spec")
    state = S.G.saved_state(done, S.DOC)
    assert state["phase"] == "IDLE" and LOGIN not in changed(done, True)
    assert owed(done, state)["threat"]["path"] == LOGIN
    said, = bad(done, "V3-", branch=branch)
    assert said.startswith("FAIL ") and "[%s]" % LOGIN in said, said


def test_c4_what_changed_moves_no_step_that_was_owed_already(project):
    """A step keeps its rule and its file, whatever the branch changed since."""
    for type_, files in (("TASK", ["src/list.py", LOGIN]), ("FEAT", ["src/list.py"]),
                         ("DOC", ["docs/a.md"]), ("TASK", [])):
        old = S.standing(project, type_, "CODE", *files)
        before = owed(project, old)
        for rel in ("app/auth.py", "docs/b.md", "package.json"):
            P.write(project, rel, "x\n")
        after = owed(project, old)
        assert {step: after[step] for step in before} == before
        assert list(after) == S.S.every(type_)
        P.git(project, "clean", "-q", "-f", "-d", "app", "docs", "package.json")


# ── C5: the default branch, brought into the ticket's ────────────────────────

def main_moves(repo, *files):
    """Another ticket's work lands on the default branch, a sensitive file in it."""
    here = P.git(repo, "branch", "--show-current")
    P.git(repo, "checkout", "-q", "main")
    for rel in files:
        P.write(repo, rel, "theirs = 1\n")
    committed(repo, "feat: another ticket's")
    if P.git(repo, "remote"):
        P.git(repo, "push", "-q", "origin", "main")
    P.git(repo, "checkout", "-q", here)


def test_c5_what_the_default_branch_brings_is_not_the_tickets(repo, tmp_path):
    before, mine = owed(repo), changed(repo)
    assert "threat" not in before and mine == changed(repo, True)
    main_moves(repo, LOGIN, "package.json")
    assert changed(repo) == mine and owed(repo) == before
    # While the merge is open, and once it is committed.
    P.git(repo, "merge", "-q", "--no-commit", "--no-ff", "origin/main")
    assert (repo / LOGIN).is_file() and P.git(repo, "rev-parse", "MERGE_HEAD")
    assert changed(repo) == mine and owed(repo) == before
    P.git(repo, "commit", "-q", "-m", "merge main")
    assert changed(repo) == mine == changed(repo, True)
    assert owed(repo) == before == owed(repo, commits=True)
    P.ok(to(repo, "VERIFY"))
    there = ci(repo, tmp_path)
    assert bad(there, "V3-journal") == []
    # And a change of the ticket's own to that same file counts.
    sensitive(repo)
    assert changed(repo) == dict(mine, **{LOGIN: True})
    assert owed(repo)["threat"]["path"] == LOGIN


def test_c5_in_an_open_merge_the_tickets_own_changes_count(project):
    for rel in ("src/list.py", "src/mine.py"):
        P.write(project, rel, "mine = 1\n")
    committed(project, "feat: mine")
    main_moves(project, "src/list.py", LOGIN, "src/theirs.py", "src/index.py")
    got = subprocess.run(["git", "-C", str(project), "merge", "-q", "main"], capture_output=True)
    assert got.returncode == 1, "the merge was to stop in a conflict"
    # In conflict, it is not theirs; nor is what a merge is used to slip in, in
    # the tree, in the index or beside them.
    mine = {"src/list.py": True, "src/mine.py": True}
    assert changed(project) == mine
    sensitive(project)
    P.write(project, "src/index.py", "slipped = 1\n")
    P.git(project, "add", "src/index.py")
    P.write(project, "src/index.py", "theirs = 1\n")
    P.write(project, "src/new.py", "x\n")
    assert changed(project) == dict(mine, **{LOGIN: True, "src/index.py": True,
                                             "src/new.py": False})
    # Settled as they have it, it is theirs; the commits say what they said.
    P.git(project, "checkout", "-q", "MERGE_HEAD", "--", ".")
    assert changed(project) == {"src/mine.py": True, "src/new.py": False}
    assert changed(project, True) == mine
    committed(project, "merge main")
    assert changed(project) == {"src/mine.py": True, "src/new.py": True} == changed(project, True)


def test_c5_gitignore_in_an_open_merge_is_the_hooks_over_either_side(project):
    P.write(project, ".gitignore", "*.pyc\n" + HOOKS)
    committed(project, "chore: what the hooks ignore")
    main_moves(project, "src/theirs.py")
    P.git(project, "checkout", "-q", "main")
    P.write(project, ".gitignore", "*.log\n*.pyc\n")
    committed(project, "chore: the logs")
    P.git(project, "checkout", "-q", "chore/it")
    P.git(project, "merge", "-q", "--no-commit", "--no-ff", "main")
    assert (project / ".gitignore").read_text() == "*.log\n*.pyc\n" + HOOKS
    assert changed(project) == {}
    P.write(project, ".gitignore", "*.log\n*.pyc\nsrc/\n" + HOOKS)
    assert changed(project) == {".gitignore": True}


# ── C3, the hooks: an edge and a marker moved by hand ────────────────────────

def test_both_hooks_ask_the_edge_out_of_code(project):
    old = in_code(project, gates={"tests": True, "sast": True})
    assert lands(project, dict(old, gates={})) == ""
    sensitive(project)
    for why in (S.pre(project, old, S.moved(old, "VERIFY")),
                lands(project, S.moved(old, "VERIFY"))):
        assert "DEFINE->PLAN was taken" in why and "owes `change`" in why and LOGIN in why, why


def test_both_hooks_ask_the_block_marker(project):
    reviewed(project)
    old = in_code(project)
    one, two = dict(old, block="1/2"), dict(old, block="2/2")
    assert S.pre(project, old, one) == lands(project, old) == lands(project, one) == ""
    sensitive(project)
    # A tool call that leaves the marker where it was is asked nothing.
    assert S.pre(project, one, dict(one, title="another")) == lands(project, one) == ""
    for said in (S.pre(project, one, two), lands(project, two)):
        for word in ("the block marker does not move: ", "owes `change`", "[%s]" % LOGIN,
                     "Go back to DEFINE"):
            assert word in said, said


def test_the_way_back_is_never_refused_for_the_step_it_earns(project):
    """A phase back, by hand, with the marker cleared on the same write."""
    reviewed(project)
    old = in_code(project)
    assert lands(project, old) == lands(project, dict(old, block="1/2")) == ""
    sensitive(project)
    back = S.moved(old, "PLAN")
    assert "owes `change`" in vt.added_refusal(str(project), back, vt.graph_for(S.GRAPH, back))
    assert lands(project, back) == ""


def test_the_helper_moves_no_marker_over_a_step_that_came_up(repo):
    steps()
    reviewed(repo)
    graph = vt.graph_for(S.GRAPH, V.state(repo))
    assert vt.added_refusal(str(repo), V.state(repo), graph) is None
    P.ok(P.transition(repo, "--block", "1/2", "--write"))
    sensitive(repo)
    before = V.state(repo)
    for args in (("--block", "2/2"), ("--block", "2/2", "--claim", "tests")):
        r = P.transition(repo, *args, "--write")
        assert r.returncode == 2 and "the block marker does not move: PLAN->CODE" in r.stderr
        assert "owes `threat`" in r.stderr and "[%s]" % LOGIN in r.stderr, r.stderr
        assert V.state(repo) == before
    # The same value moves nothing, and is asked nothing.
    P.ok(P.transition(repo, "--block", "1/2", "--write"))


def test_a_ticket_of_version_1_is_asked_nothing_new(project):
    old = S.state("CODE", ticket="FEAT-001", tier="FEATURE", history=[
        S.entry("IDLE", "CLASSIFY", ticket="FEAT-001"),
        S.entry("PLAN", "CODE", ticket="FEAT-001", tier="FEATURE")])
    sensitive(project)
    assert vt.added_refusal(str(project), old, vt.graph_for(S.GRAPH, old)) is None


# ── `changed`: which files, and whose ────────────────────────────────────────

def test_changed_reads_the_tree_the_index_and_what_git_would_take(project):
    assert changed(project) == {} == changed(project, True)
    shell(project, "echo 'y = 2' >> src/list.py; git add src/list.py; git checkout -q HEAD -- "
                   "src/list.py; git mv src/old.py src/new.py; echo 'z' > src/left.py; "
                   "echo 'z' > src/left.pyc")
    assert changed(project) == {"src/old.py": True, "src/new.py": True, "src/left.py": False}
    # Undone in the tree and kept in the index, and the other way round.
    shell(project, "echo 'y = 2' >> src/list.py; git add src/list.py; "
                   "git show HEAD:src/list.py > src/list.py")
    assert changed(project)["src/list.py"] is True
    shell(project, "git reset -q; echo 'y = 2' >> src/list.py")
    assert changed(project) == {"src/old.py": True, "src/new.py": False, "src/left.py": False,
                                "src/list.py": True}
    # Of the commits alone, nothing yet; and then all of it.
    assert changed(project, True) == {}
    committed(project)
    there = {"src/old.py": True, "src/new.py": True, "src/left.py": True, "src/list.py": True}
    assert changed(project, True) == there == changed(project)
    shell(project, "git checkout -q main -- src/list.py; echo 'z' > more.py")
    assert changed(project, True) == there
    assert set(changed(project)) == set(there) - {"src/list.py"} | {"more.py"}


def test_changed_names_a_path_as_git_has_it(project):
    """A name to confuse who reads it, and a repository inside the folder asked of."""
    for name in ("a\nb.py", "caf\u00e9.md"):
        P.write(project, "sub/" + name, "x\n")
    # One that is no UTF-8 goes into the index alone: macOS creates no such file.
    subprocess.run(["git", "-C", str(project), "update-index", "--index-info"], check=True,
                   text=True, input='100644 %s\t"sub/\\377.py"\n' % P.git(
                       project, "rev-parse", "HEAD:src/old.py"))
    names = {"a\nb.py": False, "caf\u00e9.md": False, os.fsdecode(b"\xff.py"): True}
    assert changed(project) == {"sub/" + name: held for name, held in names.items()}
    assert changed(project / "sub") == names
    P.git(project, "add", "sub/a\nb.py", "sub/caf\u00e9.md")
    P.git(project, "commit", "-q", "-m", "feat: names")
    assert set(changed(project, True)) == {"sub/" + name for name in names}
    assert changed(project / "sub", True) == dict.fromkeys(names, True)


def test_changed_sees_a_submodule_the_repository_says_to_ignore(project):
    here = P.git(project, "rev-parse", "HEAD")
    P.git(project, "checkout", "-q", "main")
    P.write(project, ".gitmodules", "[submodule \"lib\"]\n\tpath = lib\n\turl = ../lib\n"
                                    "\tignore = all\n")
    P.git(project, "add", ".gitmodules")
    P.git(project, "update-index", "--add", "--cacheinfo", "160000,%s,lib" % here)
    P.git(project, "commit", "-q", "-m", "a library")
    P.git(project, "checkout", "-q", "-b", "chore/another")
    assert "lib" not in changed(project, True)
    P.git(project, "update-index", "--cacheinfo",
          "160000,%s,lib" % P.git(project, "rev-parse", "HEAD"))
    P.git(project, "commit", "-q", "-m", "another library")
    assert changed(project, True) == {"lib": True}


OWN = ["daw/tickets/TASK-007/journal.jsonl", "docs/daw/specs/spec-TASK-007.md",
       "docs/daw/family-catalog.md", "openspec/changes/task-007-it/proposal.md",
       "openspec/changes/task-007-it/.openspec.yaml", "openspec/specs/list/spec.md",
       "openspec/changes/archive/2026-01-02-task-007-it/.openspec.yaml",
       ".daw-sessions/turn", ".daw-work/a.txt", ".daw-paused/TASK-001.json", ".daw-journal.jsonl"]
THEIRS = ["docs/daw/build.py", "docs/guide.md", "openspec/config.yaml", "openspec/specs/a.yaml",
          "openspec/changes/a/b/.openspec.yaml", ".daw/config.yml", "daw/other.py",
          "src/docs/daw/a.md", "src/.gitignore", "docs/daw/a\nb.md"]


def test_changed_leaves_out_what_daw_writes_and_nothing_beside_it(project):
    import daw_state
    for rel in OWN + [daw_state.LEGACY_STATE] + THEIRS:
        P.write(project, rel, "x\n")
    assert changed(project) == dict.fromkeys(THEIRS, False)
    committed(project)
    assert changed(project, True) == dict.fromkeys(THEIRS, True) == changed(project)


HOOKS = ".daw-sessions/\n.daw-work/\n"


@pytest.mark.parametrize("text, counts", [
    ("*.pyc\n" + HOOKS, False), (HOOKS, True), ("*.pyc\n" + HOOKS + "src/\n", True),
    ("*.pyc\n.daw-work/\rsrc/\n", True), ("", True)])
def test_changed_leaves_out_gitignore_only_for_the_lines_a_hook_appends(project, text, counts):
    with open(project / ".gitignore", "w", newline="", encoding="utf-8") as fh:
        fh.write(text)
    wanted = {".gitignore": True} if counts else {}
    assert changed(project) == wanted and changed(project, True) == {}
    P.git(project, "add", ".gitignore")
    # Put back in the tree, and staged still.
    with open(project / ".gitignore", "w", encoding="utf-8") as fh:
        fh.write("*.pyc\n")
    assert changed(project) == wanted
    P.git(project, "commit", "-q", "-m", "ignore it")
    assert changed(project, True) == wanted


@pytest.mark.parametrize("text, counts", [(HOOKS, False), (HOOKS + "src/\n", True)])
def test_changed_reads_a_gitignore_nobody_committed(project, text, counts):
    P.git(project, "checkout", "-q", "main")
    P.git(project, "rm", "-q", ".gitignore")
    P.git(project, "commit", "-q", "-m", "none")
    P.git(project, "checkout", "-q", "-b", "chore/new")
    P.write(project, ".gitignore", text)
    assert changed(project) == ({".gitignore": False} if counts else {})
    os.unlink(project / ".gitignore")
    P.write(project, ".daw-work/list", HOOKS)
    os.symlink(".daw-work/list", project / ".gitignore")
    assert changed(project) == {".gitignore": False}


def test_the_lines_a_hook_appends_are_read_once(project, monkeypatch):
    """Every edge asks for them, and `session-boot.py` is a whole module to run."""
    daw_steps, real, ran = steps(), importlib.util.spec_from_file_location, []
    monkeypatch.setattr(importlib.util, "spec_from_file_location",
                        lambda name, *rest: ran.append(name) or real(name, *rest))
    daw_steps._hooks_lines.cache_clear()
    P.write(project, ".gitignore", "*.pyc\n" + HOOKS)
    assert changed(project) == {} == changed(project)
    assert ran == ["daw_session_boot"]


def test_changed_that_git_does_not_answer_is_no_empty_answer(project, monkeypatch):
    import ask
    real, old = ask._start, in_code(project)
    given = owed(project, old)

    def refuses(word):
        monkeypatch.setattr(ask, "_start", lambda argv, *rest: (
            (None, None, None, "it was made to fail") if word in argv else real(argv, *rest)))

    for word in ("merge-base", "diff", "ls-files"):
        refuses(word)
        for commits in (False,) if word == "ls-files" else (False, True):
            with pytest.raises(ask.CouldNotAsk, match="it was made to fail"):
                changed(project, commits)
        rows = owed(project, old)
        assert set(rows) > set(given) and list(rows) == S.S.every("TASK")
        for row in rows.values():
            assert "every step is owed: " in row["rule"] and "made to fail" in row["rule"]
        if word != "ls-files":
            with pytest.raises(ask.CouldNotAsk):
                owed(project, old, commits=True)
    monkeypatch.setattr(ask, "_start", real)
    P.git(project, "branch", "-q", "-D", "main")
    with pytest.raises(ask.CouldNotAsk, match="no merge base with the default branch"):
        changed(project)
    assert "no merge base" in owed(project, old)["threat"]["rule"]


# ── `of_ticket`: from CODE on, and it only adds ──────────────────────────────

def test_before_code_only_the_named_files_count(project):
    sensitive(project)
    for phase in ("DEFINE", "PLAN"):
        assert list(owed(project, in_code(project, phase))) == ["test-first", "sast", "commit",
                                                                 "pr"]
    old = in_code(project)
    assert "threat" in owed(project, old)
    # It went back with its code written; and a run opened again starts anew.
    for back in ("PLAN", "DEFINE"):
        old = S.moved(old, back)
        assert owed(project, old)["threat"]["path"] == LOGIN
    given = dict(ticket=old["ticket"], tier="TASK", graph="2", steps=old["steps"])
    again = dict(old, history=old["history"] + [
        S.entry("DEFINE", "IDLE", "abandon: it", **given),
        S.entry("IDLE", "CLASSIFY", ticket=old["ticket"]), S.entry("CLASSIFY", "DEFINE", **given)])
    assert "threat" not in owed(project, again)
    # Nor does it count what another ticket of the same history did.
    child = dict(old, ticket="TASK-007a", history=old["history"] + [
        S.entry("IDLE", "PLAN", "split: one", **dict(given, ticket="TASK-007a"))])
    assert not steps()._entered_code(child) and steps()._entered_code(old)


@pytest.mark.parametrize("type_, step, rule, path", [
    ("FEAT", "change", "every FEAT, unless it only touches documentation", "src/a.py"),
    ("BUG", "spec", "a BUG over 4 files", "src/a.py")])
def test_a_step_the_type_asks_for_names_a_file_that_brought_it(project, type_, step, rule, path):
    files = {"FEAT": ["docs/a.md"], "BUG": ["src/list.py", "src/old.py"]}[type_]
    old = S.standing(project, type_, "CODE", *files)
    assert step not in owed(project, old)
    for rel in ("docs/b.md", "src/a.py", "src/b.py", "a_test/test_a.py", "tests/test_a.py"):
        P.write(project, rel, "x\n")
    row = owed(project, old)[step]
    assert row["rule"].startswith(rule) and row["path"] == path, row
    for rel in ("src/a.py", "src/b.py"):
        os.unlink(project / rel)
    if type_ == "FEAT":
        assert owed(project, old)[step]["path"] == "a_test/test_a.py"


def test_the_blocks_say_which_step_wants_the_spec_that_is_not_there(project, monkeypatch):
    import daw_blocks
    steps()
    monkeypatch.setattr(daw_blocks, "limit", lambda wt: 3)
    monkeypatch.setattr(daw_blocks.daw_run, "_state", lambda wt, ticket: in_code(project))
    blocks, why = daw_blocks.plan(str(project), "TASK-007")
    assert blocks is None and "owes no Spec by the files it names and changes" in why, why
    sensitive(project)
    with pytest.raises(daw_blocks.Refused) as why:
        daw_blocks.plan(str(project), "TASK-007")
    for word in ("spec-TASK-007.md", "owes `spec`", "[%s]" % LOGIN, "Go back to PLAN"):
        assert word in str(why.value), why.value
