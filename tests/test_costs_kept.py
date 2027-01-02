"""What a green run on `main` measured is kept, and the next plans weigh with it (#275).

`scripts/suite_costs.txt` moves only when somebody writes it, so the suite's shards
were planned with minutes that were no longer true, and one reached the job's limit in
the merge queue. Now the `costs` job of `verify.yml` saves what the macOS shards of a
green push to `main` took in the GitHub Actions cache; the plan of every run restores
the newest save, and the shards and the gate of that run read the one the plan used.

The workflow's own `run:` steps are what runs here, over reports written by the test:
what GitHub gives them (the event, the artifacts, the cache) is played by the test.
"""
import os
import re
import shutil
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
SHARDS = os.path.join(SCRIPTS, "suite_shards.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "verify.yml")
KEPT = ".suite-costs/suite_costs.txt"
REPO = "https://github.com/DiluxOne/dilux-agentic-workflow"
RUN = REPO + "/actions/runs/4242"
KEY = "suite-costs-4242-1"


def jobs():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.safe_load(fh)["jobs"]


def steps_using(job, action):
    return [s for s in job.get("steps") or [] if str(s.get("uses", "")).startswith(action + "@")]


def steps_running(job, text):
    return [s for s in job.get("steps") or [] if text in str(s.get("run", ""))]


def filled(text, values):
    """TEXT with every `${{ name }}` GitHub would fill in, from VALUES; one that is not
    there fails the test."""
    return re.sub(r"\$\{\{\s*([^}]+?)\s*\}\}", lambda m: str(values[m.group(1)]), str(text))


def run_step(step, cwd, values, **env):
    """The step's own script, as GitHub runs it, with its `env:` filled from VALUES."""
    given = {k: filled(v, values) for k, v in (step.get("env") or {}).items()}
    return subprocess.run(["bash", "-e", "-c", filled(step["run"], values)], cwd=str(cwd),
                          env=dict(os.environ, **given, **env), capture_output=True, text=True,
                          timeout=120)


def cli(*argv, script=SHARDS):
    return subprocess.run([sys.executable, str(script), *map(str, argv)], capture_output=True,
                          text=True, timeout=120)


# ── C1: a green push to main keeps what its macOS shards measured ───────────

def costs_job():
    found = jobs().get("costs")
    assert found, "verify.yml keeps the costs of no run: it has no `costs` job"
    return found


def holds(condition, event, ref):
    """What the job's `if:` says: only `==` between the two names and a literal, and `&&`."""
    said = {"github.event_name": event, "github.ref": ref}
    answers = []
    for part in condition.split("&&"):
        m = re.fullmatch(r"\s*(github\.\w+) == '([^']+)'\s*", part)
        assert m, "the condition says more than an event and a branch: %r" % part
        answers.append(said[m.group(1)] == m.group(2))
    return all(answers)


@pytest.mark.parametrize("event,ref,kept", [
    ("push", "refs/heads/main", True),
    ("pull_request", "refs/pull/271/merge", False),
    ("merge_group", "refs/heads/gh-readonly-queue/main/pr-271-abc", False),
    ("workflow_dispatch", "refs/heads/main", False),
    ("push", "refs/heads/other", False)])
def test_c1_only_a_push_to_main_keeps_its_costs(event, ref, kept):
    assert holds(str(costs_job()["if"]), event, ref) is kept


def test_c1_a_run_that_is_not_green_keeps_nothing():
    """GitHub skips a job whose needs did not all succeed, unless its `if:` names a
    status function; and the gates are red unless every other job passed."""
    job = costs_job()
    needs = job["needs"] if isinstance(job["needs"], list) else [job["needs"]]
    assert "suite" in needs, needs
    assert not re.search(r"always|failure|cancelled|success", str(job["if"])), job["if"]
    assert not any(s.get("continue-on-error") or "if" in s for s in job["steps"]), job["steps"]


def test_c1_nothing_else_saves_a_cache():
    saving = [(name, s["uses"]) for name, job in jobs().items() for s in job.get("steps") or []
              if re.match(r"actions/cache(/save)?@", str(s.get("uses", "")))]
    assert [name for name, _ in saving] == ["costs"], saving


def report(path, units, tests, guards="g=6"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("shard: 1/1\nunits ran: gate=1\nunit seconds: %s\ntests ran: %s\n"
                    "test seconds: %s\nguards ran: %s\njob seconds: 90\n" % (
                        units, " ".join(t.split("=")[0] + "=1" for t in tests.split()), tests,
                        guards))


def measure(tmp_path, run_id="4242"):
    """The job's own step over the artifacts of two Pythons, whose files have one name."""
    job = costs_job()
    step, = steps_running(job, "suite_shards.py --measure")
    shutil.copytree(SCRIPTS, tmp_path / "scripts", ignore=shutil.ignore_patterns("node_modules"))
    values = {"github.server_url": "https://github.com", "github.run_attempt": "1",
              "github.repository": "DiluxOne/dilux-agentic-workflow", "github.run_id": run_id}
    return job, values, run_step(step, tmp_path, values)


def test_c1_it_keeps_the_slower_python_of_each_item_under_the_runs_key_and_address(tmp_path):
    down, = steps_using(costs_job(), "actions/download-artifact")
    assert down["with"]["pattern"] == "suite-report-macos-*"
    assert not down["with"].get("merge-multiple"), "two Pythons' reports have the same name"
    folder = tmp_path / down["with"]["path"]
    report(folder / "suite-report-macos-latest-3.11-1" / "suite-report-1.txt",
           "gate=60", "tests/test_a.py=120 tests/test_b.py=6")
    report(folder / "suite-report-macos-latest-3.12-1" / "suite-report-1.txt",
           "gate=90", "tests/test_a.py=60 tests/test_b.py=12")
    job, values, out = measure(tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    save, = steps_using(job, "actions/cache/save")
    assert save["with"]["path"] == KEPT
    assert filled(save["with"]["key"], values) == KEY
    lines = (tmp_path / KEPT).read_text().splitlines()
    assert [ln for ln in lines if not ln.startswith("#")] == [
        "run " + RUN, "unit gate 1.50", "test tests/test_a.py 2.00", "test tests/test_b.py 0.20",
        "guard g 0.10"]
    # The save comes after the step that reads the file back.
    assert job["steps"].index(save) > job["steps"].index(
        steps_running(job, "suite_shards.py --read-costs")[0])


def test_c1_what_does_not_read_back_is_not_saved(tmp_path):
    """A unit over the job's limit is no measurement: the step fails, and the save with it."""
    report(tmp_path / "reports" / "a" / "suite-report-1.txt", "gate=6000", "tests/test_a.py=60")
    _job, _values, out = measure(tmp_path)
    assert out.returncode != 0 and "unit gate 100.00" in out.stderr, out.stdout + out.stderr


def test_c1_the_folder_of_the_costs_is_not_committed():
    with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
        assert ".suite-costs/" in fh.read().splitlines()


# ── C2: a plan weighs with the kept costs and names their run ───────────────

TESTS = ["tests/test_%s.py" % c for c in "abcdef"]
TREE_COSTS = "run seed:the-tree\nunit gate 0.50\n" + "".join("test %s 0.20\n" % t for t in TESTS)


def kept_text(run=RUN, **minutes):
    """Kept costs where each file took what MINUTES says, by its letter, or 0.20."""
    return "# measured\nrun %s\nunit gate 0.50\nguard g 0.10\n" % run + "".join(
        "test tests/test_%s.py %.2f\n" % (c, minutes.get(c, 0.2)) for c in "abcdef")


def small_suite():
    """The suite's own lines (its totals, its units, how it runs a part of `tests/`) over
    one unit of one check, the parts of `tests/` and a guard."""
    with open(os.path.join(SCRIPTS, "verify_install.sh"), encoding="utf-8") as fh:
        real = fh.read()

    def block(name):
        start = real.index("# ── %s: begin ──" % name)
        return real[start:real.index("# ── %s: end ──" % name, start)]
    parts = block("parts")
    return "\n".join([
        "#!/usr/bin/env bash", "set -uo pipefail",
        'SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"', block("totals"),
        'export WORK="$(mktemp -d)"; trap \'rm -rf "$WORK"\' EXIT', "FAILS=0; CHECKS=0",
        'ok()  { CHECKS=$((CHECKS+1)); echo "ok $1"; }',
        'bad() { CHECKS=$((CHECKS+1)); FAILS=$((FAILS+1)); echo "bad $1"; }',
        'SUITE_SHARDS="$SELF/scripts/suite_shards.py"', block("units"), parts,
        "suite_guards() {",
        'ask_shards --guards "$1" --record "$WORK/parts.txt" -- "$SELF" <<\'PYMETA\'',
        "import sys", "# ── guard: g ──", "assert sys.argv[1]", "PYMETA", "}",
        "if unit gate; then", "ok gate", "fi",
        real[real.index("_part=1\nwhile "):real.index("\nif unit unexecuted-hooks;")],
        "if unit guards-1; then", "suite_guards 1/1 && ok guards || bad guards", "fi",
        "settle_units", "exit $(( FAILS > 0 ))", ""])


def small_tree(tmp_path, costs=TREE_COSTS):
    """A tree the real `suite_shards.py` plans: one unit, `tests/` in its parts, one guard."""
    scripts = tmp_path / "scripts"
    (scripts / "totals.d").mkdir(parents=True)
    for name in ("suite_shards.py", "suite_totals.py"):
        shutil.copy(os.path.join(SCRIPTS, name), scripts / name)
    (scripts / "totals.d" / "base.txt").write_text(
        "mutations 0\nchecks gate 1\nchecks tests 1\nchecks guards-1 1\n")
    (scripts / "verify_install.sh").write_text(small_suite())
    (scripts / "suite_costs.txt").write_text(costs)
    for rel in TESTS:
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        (tmp_path / rel).write_text("def test_one():\n    pass\n")
    return scripts / "suite_shards.py"


def keep(tmp_path, text):
    path = tmp_path / KEPT
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


def outputs(text):
    return dict(line.split("=", 1) for line in text.splitlines())


def plan_step(tmp_path, key):
    """The plan job's own step, after a restore that matched KEY."""
    step, = steps_running(jobs()["plan"], "suite_shards.py --plan")
    out = tmp_path / "github-output"
    out.write_text("")
    done = run_step(step, tmp_path, {"steps.kept.outputs.cache-matched-key": key},
                    GITHUB_OUTPUT=str(out))
    return done, outputs(out.read_text())


def test_c2_the_plan_restores_the_newest_save_by_the_prefix():
    plan = jobs()["plan"]
    restore, = steps_using(plan, "actions/cache/restore")
    given = restore["with"]
    assert given["path"] == KEPT and restore["id"] == "kept"
    assert given["restore-keys"].split() == ["suite-costs-"]
    # Its own key is one no run has saved yet, so what matches is the newest of main's.
    save, = steps_using(jobs()["costs"], "actions/cache/save")
    assert given["key"] == save["with"]["key"] and given["path"] == save["with"]["path"]
    assert plan["steps"].index(restore) < plan["steps"].index(
        steps_running(plan, "suite_shards.py --plan")[0])
    assert plan["outputs"]["suite-costs-key"] == "${{ steps.plan.outputs.suite-costs-key }}"


def test_c2_the_plan_weighs_with_the_kept_costs_and_names_their_run(tmp_path):
    small_tree(tmp_path)
    before, by_list = plan_step(tmp_path, "")
    assert before.returncode == 0, before.stderr
    # By the list everything fits one shard; by what was measured, each part needs its own.
    keep(tmp_path, kept_text(a=2.9, b=2.9))
    after, by_kept = plan_step(tmp_path, KEY)
    assert after.returncode == 0, after.stderr
    assert by_list["suite-count"] == "1" and by_kept["suite-count"] == "3", (by_list, by_kept)
    assert RUN in after.stderr and KEY in after.stderr, after.stderr
    assert "planned with scripts/suite_costs.txt" not in after.stderr, after.stderr
    assert by_kept["suite-costs-key"] == KEY


def test_c2_the_costs_are_arguments_and_no_variable_of_the_suites_own_runs():
    """The suite's tests start this script again: what they ask must not weigh with the
    run's costs because the run has some."""
    with open(SHARDS, encoding="utf-8") as fh:
        source = fh.read()
    read = re.findall(r"environ(?:\.get\(|\[)\s*[\"'](\w+)", source)
    assert set(read) <= {"PYTHONPATH", "WORK"}, read


# ── C3: kept costs that are not there, or cannot be read, never stop a plan ─

BROKEN = {
    "empty": ("", "holds no cost"),
    "only its run": ("run %s\n" % RUN, "holds no cost"),
    "not text": (b"\xff\xfe\x00run", "can't decode"),
    "a malformed line": (kept_text() + "test tests/test_a.py\n", "suite_costs.txt:11"),
    "a line twice": (kept_text() + "unit gate 0.60\n", "suite_costs.txt:11"),
    "a second run": (kept_text() + "run %s\n" % RUN, "suite_costs.txt:11"),
    "a name that is an option": (kept_text() + "test --help 0.10\n", "suite_costs.txt:11"),
    "a name that is a command": (kept_text() + "test ::error::x 0.10\n", "suite_costs.txt:11"),
    "a negative number": (kept_text() + "unit x -1\n", "suite_costs.txt:11"),
    "no number": (kept_text() + "unit x lots\n", "suite_costs.txt:11"),
    "not a number": (kept_text() + "unit x nan\n", "suite_costs.txt:11"),
    "an endless one": (kept_text() + "unit x inf\n", "suite_costs.txt:11"),
    "one over the job's limit": (kept_text() + "unit x 15.01\n", "suite_costs.txt:11"),
    "no run": (kept_text().replace("run " + RUN + "\n", ""), "measured by no run"),
    "another run": (kept_text(RUN + "1"), "its key names run 4242"),
    "a run elsewhere": (kept_text("https://example.test/o/r/actions/runs/4242"), "example.test"),
}


def uses_the_list(done, out, said):
    assert done.returncode == 0, done.stderr
    assert "planned with scripts/suite_costs.txt (seed:the-tree)" in done.stderr, done.stderr
    assert said in done.stderr, done.stderr
    assert "Traceback" not in done.stderr, done.stderr
    assert out["suite-count"] == "1" and out["suite-costs-key"] == "", out


@pytest.mark.parametrize("what", sorted(BROKEN))
def test_c3_costs_that_cannot_be_read_leave_the_plan_to_the_trees_list(tmp_path, what):
    text, said = BROKEN[what]
    small_tree(tmp_path)
    keep(tmp_path, text)
    uses_the_list(*plan_step(tmp_path, KEY), said)


def test_c3_with_nothing_kept_the_plan_uses_the_trees_list_and_says_so(tmp_path):
    small_tree(tmp_path)
    uses_the_list(*plan_step(tmp_path, ""), "no run on main has kept its costs")
    # A key that matched and a file that is not there: the restore failed half way.
    uses_the_list(*plan_step(tmp_path, KEY), "no file was restored")


@pytest.mark.parametrize("key", ["suite-costs-4242", "suite-costs-x-1", "other-4242-1",
                                 "suite-costs-4242-1\nsuite-count=1", "suite-costs-4242-1 "])
def test_c3_a_key_of_another_form_is_never_an_output(tmp_path, key):
    small_tree(tmp_path)
    keep(tmp_path, kept_text(a=2.9, b=2.9))
    done, out = plan_step(tmp_path, key)
    uses_the_list(done, out, "is not a key of kept costs")
    assert sorted(out) == ["suite-costs-key", "suite-count", "suite-shards"]


def test_c3_kept_costs_no_plan_comes_out_of_leave_it_to_the_trees_list(tmp_path):
    """More than the matrix holds: eighty units of five minutes each."""
    small_tree(tmp_path)
    units = ["u%d" % i for i in range(80)]
    with open(tmp_path / "scripts" / "totals.d" / "base.txt", "a") as fh:
        fh.write("".join("checks %s 1\n" % u for u in units))
    keep(tmp_path, kept_text() + "".join("unit %s 3.40\n" % u for u in units))
    done, out = plan_step(tmp_path, KEY)
    uses_the_list(done, out, "no plan of at most 64 shards")


def test_c3_the_trees_own_list_still_has_to_be_right(tmp_path):
    """It is part of the change: nobody should merge one the next plan cannot read."""
    small_tree(tmp_path, costs=TREE_COSTS + "unit gate 0.60\n")
    done, _out = plan_step(tmp_path, "")
    assert done.returncode != 0 and "suite_costs.txt:9" in done.stderr, done.stderr


# ── C4: the plan, the shards and the gate of a run weigh with the same costs ─

def shard_step():
    step, = steps_running(jobs()["shard"], "scripts/verify_install.sh")
    return step


def cover_step():
    step, = steps_running(jobs()["suite"], "suite_shards.py --cover")
    return step


def planned_by(out, i=1):
    return {"matrix.shard": i, "needs.plan.outputs.suite-count": out["suite-count"],
            "needs.plan.outputs.suite-costs-key": out["suite-costs-key"]}


@pytest.fixture(autouse=True)
def pytest_is_found_from_another_folder(monkeypatch):
    """The steps run in a small tree: a relative PYTHONPATH would point nowhere there."""
    if os.environ.get("PYTHONPATH"):
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join(
            os.path.abspath(p) for p in os.environ["PYTHONPATH"].split(os.pathsep) if p))


def whole_run(tmp_path, key):
    """Every shard of the plan made with KEY, then the gate. What each shard ran."""
    done, out = plan_step(tmp_path, key)
    assert done.returncode == 0, done.stderr
    (tmp_path / "reports").mkdir(exist_ok=True)
    ran = {}
    for i in range(1, int(out["suite-count"]) + 1):
        shard = run_step(shard_step(), tmp_path, planned_by(out, i))
        assert shard.returncode == 0, shard.stdout + shard.stderr
        report = "suite-report-%d.txt" % i
        text = (tmp_path / report).read_text()
        ran[i] = re.findall(r"(tests/\w+\.py)=1\b", " ".join(
            ln for ln in text.splitlines() if ln.startswith("tests ran:")))
        os.replace(tmp_path / report, tmp_path / "reports" / report)
    return out, ran, run_step(cover_step(), tmp_path, planned_by(out))


@pytest.mark.parametrize("key", ["", KEY])
def test_c4_every_test_file_runs_in_one_shard_of_a_run_and_the_gate_agrees(tmp_path, key):
    small_tree(tmp_path)
    # The unit `gate` is the heaviest here and not in the tree's list, so the guard goes to
    # another shard: a job that weighed with the other list would not agree.
    keep(tmp_path, kept_text(b=2.9, e=2.9).replace("gate 0.50", "gate 3.40"))
    out, ran, gate = whole_run(tmp_path, key)
    assert out["suite-costs-key"] == key and int(out["suite-count"]) == (3 if key else 1)
    assert sorted(f for files in ran.values() for f in files) == TESTS, ran
    assert gate.returncode == 0, gate.stdout + gate.stderr
    # By the kept costs the two heavy files are apart: the shards did weigh with them.
    if key:
        assert not any({"tests/test_b.py", "tests/test_e.py"} <= set(f) for f in ran.values()), ran


def test_c4_the_shards_and_the_gate_restore_the_recorded_key_and_never_the_newest():
    for name in ("shard", "suite"):
        job = jobs()[name]
        assert "plan" in job["needs"], name
        restore, = steps_using(job, "actions/cache/restore")
        assert restore["with"] == {
            "path": KEPT, "key": "${{ needs.plan.outputs.suite-costs-key }}"}, (name, restore)
        assert restore["if"] == "needs.plan.outputs.suite-costs-key != ''", (name, restore)
        user = shard_step() if name == "shard" else cover_step()
        assert job["steps"].index(restore) < job["steps"].index(user)
        assert "--costs %s " % KEPT in user["run"] and '--costs-key "$COSTS_KEY"' in user["run"]


@pytest.mark.parametrize("found", [None, kept_text(RUN + "1", b=2.9, e=2.9), "run x\n"],
                         ids=["nothing", "another run's", "broken"])
def test_c4_a_shard_or_a_gate_that_cannot_read_the_recorded_costs_stops_and_says_so(
        tmp_path, found):
    small_tree(tmp_path)
    keep(tmp_path, kept_text(b=2.9, e=2.9))
    out, _ran, _gate = whole_run(tmp_path, KEY)
    (tmp_path / KEPT).unlink()
    if found is not None:
        keep(tmp_path, found)
    shard = run_step(shard_step(), tmp_path, planned_by(out))
    gate = run_step(cover_step(), tmp_path, planned_by(out))
    for done in (shard, gate):
        assert done.returncode != 0, done.stdout
        assert KEY in done.stderr and "cannot be read here" in done.stderr, done.stderr
    assert "ok " not in shard.stdout, shard.stdout


@pytest.mark.parametrize("ask", [("--slice", "1/2"), ("--tests", "1/2"), ("--run-tests", "1/2"),
                                 ("--guards", "1/1")])
def test_c4_every_question_a_shard_asks_is_strict(tmp_path, ask):
    script = small_tree(tmp_path)
    out = cli(*ask, "--costs", tmp_path / KEPT, "--costs-key", KEY, script=script)
    assert out.returncode != 0 and KEY in out.stderr and not out.stdout, out.stdout + out.stderr


def test_c4_costs_with_no_key_are_refused(tmp_path):
    """Whose costs they are is what the key says."""
    script = small_tree(tmp_path)
    out = cli("--slice", "1/1", "--costs", keep(tmp_path, kept_text()), script=script)
    assert out.returncode != 0 and "--costs needs --costs-key" in out.stderr, out.stderr


# ── A kept cost stops nothing, and the parts of tests/ follow from it ───────

def test_a_file_past_ten_minutes_by_the_kept_costs_is_a_warning_and_has_its_shard(tmp_path):
    """Refusing would stop every pull request at once, the one that splits it included."""
    small_tree(tmp_path)
    keep(tmp_path, kept_text(c=8.0))
    done, out = plan_step(tmp_path, KEY)
    assert done.returncode == 0 and out["suite-costs-key"] == KEY, done.stderr
    said = [ln for ln in done.stderr.splitlines() if ln.startswith("::warning::")]
    assert len(said) == 1 and "(tests/test_c.py) is planned at 10.5 minutes" in said[0], done.stderr
    assert "::" not in "".join(out), out
    # The same cost in the tree's own list is the change's to fix, and is refused.
    (tmp_path / "scripts" / "suite_costs.txt").write_text(kept_text(c=8.0))
    done, _out = plan_step(tmp_path, "")
    assert done.returncode != 0 and "Split the unit" in done.stderr, done.stderr


def test_the_parts_of_a_run_are_as_many_as_its_kept_costs_ask(tmp_path):
    """Three heavy files are three parts by the kept costs and one by the tree's list."""
    small_tree(tmp_path)
    keep(tmp_path, kept_text(a=3.2, b=3.2, c=3.2))
    _out, ran, gate = whole_run(tmp_path, KEY)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert len([files for files in ran.values() if files]) == 3, ran


# ── C8: each rule has a fault, with the test that catches it ────────────────

RULES_275 = {
    "keep: a merge queue run keeps its costs",
    "keep: a run that is not green keeps its costs",
    "keep: the key of a save does not carry its run",
    "keep: one Python's reports overwrite the other's",
    "keep: costs that do not read back are saved",
    "keep: the last Python of an item is kept and not the slower",
    "plan: the kept costs are not looked for by their prefix",
    "plan: the kept costs are restored and nobody weighs with them",
    "plan: the log does not say which run the costs came from",
    "list: kept costs that cannot be read stop the plan",
    "list: kept costs no plan comes out of stop every run",
    "list: with nothing kept nobody is told",
    "list: a cost given twice is taken",
    "list: a cost over the job's limit is taken",
    "list: a number with a sign is taken",
    "list: a name that could be an option or a command is taken",
    "list: a list with no cost is read as one",
    "list: the costs of another run pass for the key's",
    "list: a key of any end is an output of the plan",
    "list: the tree's list goes back to a seed nobody measured",
    "same: a shard takes the newest costs when the recorded ones are gone",
    "same: the gate takes the newest costs when the recorded ones are gone",
    "same: a shard that cannot read the recorded costs runs another split",
    "same: the gate adds up the shards by the tree's costs",
    "same: a shard asks for its slice without the plan's costs",
    "same: costs with no key are weighed with",
    "shard: two heavy units share a shard past the target",
    "shard: a unit past the target refuses the plan again",
    "shard: a unit past ten minutes by measure is planned",
    "shard: a unit past ten minutes by the kept costs refuses the plan",
    "parts: tests/ runs in a number of parts somebody wrote",
    "parts: a part past the target gets no part more",
    "parts: the suite does not reach the last part of tests/",
    "split: a step of the guards is in no file",
    "split: a function that protects is in no file's share",
    "split: a file says nothing of a function whose question never failed",
    "mutations: each file nobody measured costs the whole suite the largest",
}


def test_c8_every_rule_has_a_fault_that_applies_and_the_test_that_catches_it():
    import importlib.util

    def script(name):
        spec = importlib.util.spec_from_file_location("kept_" + name, os.path.join(
            SCRIPTS, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    mutate, catchers, shards = map(script, ("mutate", "catchers", "suite_shards"))
    labels = [label for label, _ in mutate.MUTATIONS]
    mine = {label[len("#275 "):] for label in labels if label.startswith("#275 ")}
    assert mine == RULES_275, "only in one of the two lists: %s" % (mine ^ RULES_275)
    with open(os.path.join(SCRIPTS, "verify_install.sh"), encoding="utf-8") as fh:
        suite = fh.read()
    # `read` refuses a line whose fault or whose test is not there.
    lines = catchers.read(labels, suite, [u for u, _ in shards.units()])
    assert not [rule for rule in RULES_275 if not lines.get("#275 " + rule)]
