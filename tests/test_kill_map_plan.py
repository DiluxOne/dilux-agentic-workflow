"""The kill-map plan sizes its shards from a measured figure (#181).

`shard_plan` used the `mutations` job's two minutes a run for both jobs. The
`mutations` job stops at the first failing check; `kill-map` pays the whole
suite for every fault (`--no-fast`), so every one of its shards reached its
75 minutes and the ledger that reads them meant nothing. The `kill-map` figure
is now measured, written with the run it came from in
`scripts/kill_map_minutes.txt`, and the plan keeps a shard at or under two
thirds of the job's limit; the ledger names a shard that took more.
"""
import functools
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUTATE = os.path.join(ROOT, "scripts", "mutate.py")
LEDGER = os.path.join(ROOT, "scripts", "kill_map_ledger.py")
MINUTES = os.path.join(ROOT, "scripts", "kill_map_minutes.txt")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "mutations.yml")
RUN = "https://github.com/DiluxOne/dilux-agentic-workflow/actions/runs/123456789"


@functools.lru_cache(maxsize=None)
def mod():
    spec = importlib.util.spec_from_file_location("daw_mutate_kill_map_plan", MUTATE)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for name in ("read_kill_map_minutes", "suite_minutes", "KILL_MAP_LIMIT_MINUTES", "WARN_FRACTION"):
        assert hasattr(m, name), "mutate.py has no %s: the kill-map plan is not measured" % name
    return m


def workflow():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def kill_map_limit():
    return int(workflow()["jobs"]["kill-map"]["timeout-minutes"])


def tree_minutes():
    """The figure of the tree's file, read here and not through the plan."""
    text = open(MINUTES, encoding="utf-8").read()
    m = re.search(r"^minutes\s+(\S+)\s*$", text, re.M)
    assert m, "kill_map_minutes.txt has no `minutes` line:\n" + text
    return float(m.group(1))


def planned(count, minutes=None):
    """The plan of `count` faults. A list it refuses is a failed test, not a SystemExit."""
    refusal = ""
    try:
        return mod().shard_plan(count, minutes)
    except SystemExit as exc:
        refusal = str(exc)
    assert not refusal, "the plan refuses a list of %d faults: %s" % (count, refusal)


def estimates(count, minutes):
    """Each kill-map shard's estimate: (one baseline + its faults) x the minutes a run."""
    n = planned(count, minutes)["kill-map"]
    return [(1 + len(mod().slice_of("%d/%d" % (i, n), count))) * minutes
            for i in range(1, n + 1)]


# ── C1: no kill-map shard is estimated over two thirds of its limit ──────────

def test_c1_every_kill_map_shard_of_the_tree_fits_two_thirds_of_its_limit():
    ceiling = kill_map_limit() * 2 / 3
    count = len(mod().MUTATIONS)
    minutes = tree_minutes()
    # The plan the workflow runs, from the file itself and not a figure handed in.
    assert planned(count)["kill-map"] == planned(count, minutes)["kill-map"]
    worst = max(estimates(count, minutes))
    assert worst <= ceiling + 1e-9, (
        "a kill-map shard is estimated at %.1f minutes, over two thirds (%.0f) of its limit"
        % (worst, ceiling))


def test_c1_it_holds_for_any_figure_from_one_to_ten_minutes():
    # Past 9.2 the measured figure decides the plan, not the floor's 12 faults:
    # a range that ends before it never sees the baseline forgotten. Not past
    # 10.0, 11 faults a shard: a higher figure refuses the real list before the
    # plan itself does, at 2816, and this test would stop the pull request.
    ceiling = kill_map_limit() * 2 / 3
    count = len(mod().MUTATIONS)
    for tenths in range(10, 101):
        minutes = tenths / 10
        worst = max(estimates(count, minutes))
        assert worst <= ceiling + 1e-9, (minutes, worst, ceiling)
        for small in (1, 7, 100):
            assert max(estimates(small, minutes)) <= ceiling + 1e-9, (small, minutes)


def test_227_c1_a_limit_of_180_holds_twelve_faults_a_shard_and_the_list_fits(monkeypatch):
    """#227: the measured 9.0 minutes a fault, and the floor's 15 a whole run after a baseline of 25."""
    m = mod()
    assert (kill_map_limit(), m.KILL_MAP_LIMIT_MINUTES) == (180, 180)
    monkeypatch.setattr(m, "WHOLE_SUITE_MINUTES", 15)
    monkeypatch.setattr(m, "KILL_MAP_BASELINE_MINUTES", 25)
    count = len(m.MUTATIONS)
    n = planned(count, 9.0)["kill-map"]
    most = max(len(m.slice_of("%d/%d" % (i, n), count)) for i in range(1, n + 1))
    assert n <= 256, n
    assert most <= 12, most
    assert m.shard_minutes("kill-map", most, 9.0) <= 120, (most, m.shard_minutes("kill-map", most, 9.0))


# ── C2: the ledger job compares as it was built to ──────────────────────────

def test_c2_the_ledger_job_gates_on_every_shard_and_compares_the_ledger():
    job = workflow()["jobs"]["kill-map-ledger"]
    needs = job.get("needs")
    assert needs == "kill-map" or "kill-map" in needs, needs
    first = job["steps"][0]
    assert "needs.kill-map.result" in json.dumps(first) and "test " in first.get("run", ""), first
    runs = [s for s in job["steps"] if "kill_map_ledger.py" in str(s.get("run", ""))]
    assert len(runs) == 1, runs
    step = runs[0]
    run = step["run"]
    assert "--ledger docs/CHECKS-THAT-CANNOT-FAIL.md" in run, run
    assert "--write" not in run and "--measure" not in run, run
    assert "--run" in run, "the ledger step does not pass the run's URL: %s" % run
    url = json.dumps(step.get("env", {})) + run
    for part in ("github.server_url", "github.repository", "github.run_id"):
        assert part in url or part.upper().replace(".", "_") in url, (part, step)
    # The comparison runs whenever the gate passed, and its exit code is the job's.
    assert "if" not in step, step
    assert "shell" not in step, step
    for s in job["steps"]:
        assert not s.get("continue-on-error"), s
        assert "|| true" not in str(s.get("run", "")), s
        assert "set +e" not in str(s.get("run", "")), s


def test_c2_the_measured_file_is_uploaded_with_the_merged_map():
    job = workflow()["jobs"]["kill-map-ledger"]
    uploads = [json.dumps(s.get("with", {})) for s in job["steps"]
               if str(s.get("uses", "")).startswith("actions/upload-artifact")]
    assert any("kill-map-merged.json" in u and "kill_map_minutes.txt" in u for u in uploads), uploads


# ── C3: the figure is measured, written with its run, and read by the plan ──

def test_c3_the_tree_file_has_a_run_url_and_a_positive_figure():
    minutes, run = mod().read_kill_map_minutes()
    assert minutes > 0 and minutes == tree_minutes()
    assert re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/actions/runs/\d+", run), run


def test_227_c4_the_figure_is_the_one_measured_in_run_52726883953():
    minutes, run = mod().read_kill_map_minutes()
    assert (minutes, run) == (
        9.0, "https://github.com/DiluxOne/dilux-agentic-workflow/actions/runs/52726883953")


def test_c3_the_plan_changes_when_the_figure_changes():
    count = len(mod().MUTATIONS)
    # 9.0 is the floor's 12 faults a shard; at 10.0 the measured figure holds 11.
    assert planned(count, 9.0)["kill-map"] < planned(count, 10.0)["kill-map"]


def _tree_with(tmp_path, text):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(MUTATE, scripts / "mutate.py")
    if text is not None:
        (scripts / "kill_map_minutes.txt").write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, str(scripts / "mutate.py"), "--plan-shards"],
                          capture_output=True, text=True, cwd=tmp_path, timeout=120)


@pytest.mark.parametrize("text", [None, "minutes 3.0\n", "run seed:guess\nminutes 3.0\n",
                                  "run %s\nminutes 0\n" % RUN, "run %s\nminutes x\n" % RUN,
                                  "run %s\n" % RUN])
def test_c3_a_missing_or_url_less_file_makes_the_plan_fail(tmp_path, text):
    r = _tree_with(tmp_path, text)
    assert r.returncode != 0, r.stdout
    assert "kill_map_minutes.txt" in r.stdout + r.stderr, r.stdout + r.stderr


def test_c3_a_good_file_plans(tmp_path):
    mod()
    r = _tree_with(tmp_path, "run %s\nminutes 4.0\n" % RUN)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "kill-map-count=" in r.stdout


def _part(path, seconds=None, faults=None, per_fault=None, kills=None):
    part = {"kills": kills if kills is not None else {"1": ["some check"]},
            "never_fired": [], "declared": 1, "fired": 1}
    for key, value in (("seconds", seconds), ("faults", faults),
                       ("minutes_per_fault", per_fault)):
        if value is not None:
            part[key] = value
    path.write_text(json.dumps(part), encoding="utf-8")


def ledger(cwd, *argv):
    return subprocess.run([sys.executable, LEDGER, *argv], capture_output=True, text=True,
                          cwd=cwd, timeout=120)


def test_c3_measure_writes_the_slowest_figure_with_the_run(tmp_path):
    parts = tmp_path / "parts"
    parts.mkdir()
    _part(parts / "kill-map-1.json", 1800, 6, 3.21)
    _part(parts / "kill-map-2.json", 2400, 6, 4.04)
    r = ledger(tmp_path, "--parts", str(parts), "--measure", "--run", RUN)
    assert r.returncode == 0, r.stdout + r.stderr
    text = (tmp_path / "kill_map_minutes.txt").read_text(encoding="utf-8")
    assert re.search(r"^run %s$" % re.escape(RUN), text, re.M), text
    assert re.search(r"^minutes 4\.1$", text, re.M), text
    assert mod().read_kill_map_minutes(str(tmp_path / "kill_map_minutes.txt")) == (4.1, RUN)


def test_c3_measure_refuses_a_run_that_is_not_a_run_url(tmp_path):
    assert "--measure" in open(LEDGER, encoding="utf-8").read(), "the ledger cannot measure"
    parts = tmp_path / "parts"
    parts.mkdir()
    _part(parts / "kill-map-1.json", 1800, 6, 3.21)
    r = ledger(tmp_path, "--parts", str(parts), "--measure", "--run", "https://example.com/x")
    assert r.returncode != 0
    assert not (tmp_path / "kill_map_minutes.txt").exists()


def test_c3_a_kill_map_shard_records_its_time():
    src = open(MUTATE, encoding="utf-8").read()
    for key in ('"seconds"', '"faults"', '"minutes_per_fault"'):
        assert key in src, "the --kill-map part no longer records %s" % key


# ── C4: a slow shard is named, and the run does not fail for it ─────────────

def _compare(tmp_path, slow_minutes):
    parts = tmp_path / ("parts-%s" % slow_minutes)
    parts.mkdir()
    _part(parts / "kill-map-1.json", slow_minutes * 60, 6, 5.0)
    _part(parts / "kill-map-2.json", 40 * 60, 6, 4.0)
    # A ledger written for these very parts, so the comparison itself passes
    # and the exit code says only what the slow shard did to it.
    book = tmp_path / ("ledger-%s.md" % slow_minutes)
    w = ledger(tmp_path, "--parts", str(parts), "--ledger", str(book), "--write")
    assert w.returncode == 0, w.stdout + w.stderr
    return ledger(tmp_path, "--parts", str(parts), "--ledger", str(book))


def test_c4_a_shard_past_two_thirds_is_named_with_its_time_and_fails_nothing(tmp_path):
    assert mod().KILL_MAP_LIMIT_MINUTES == 180 and abs(mod().WARN_FRACTION - 2 / 3) < 1e-9
    slow = _compare(tmp_path, 121)
    quiet = _compare(tmp_path, 119)
    out = slow.stdout + slow.stderr
    assert re.search(r"::warning::shard 1 took 121\.0 minutes", out), out
    assert re.search(r"^shard 1 took 121\.0 minutes", out, re.M), out
    assert "shard 2 took" not in out, out
    assert "shard 2 took" not in quiet.stdout + quiet.stderr
    assert "shard 1 took" not in quiet.stdout + quiet.stderr
    assert quiet.returncode == 0, quiet.stdout + quiet.stderr
    assert slow.returncode == quiet.returncode, (slow.returncode, quiet.returncode)


def test_c4_a_part_without_its_time_is_noted_and_never_crashes_the_comparison(tmp_path):
    parts = tmp_path / "parts"
    parts.mkdir()
    _part(parts / "kill-map-1.json")
    _part(parts / "kill-map-2.json", "soon", 6, 4.0)
    r = ledger(tmp_path, "--parts", str(parts), "--ledger",
               os.path.join(ROOT, "docs", "CHECKS-THAT-CANNOT-FAIL.md"))
    assert "Traceback" not in r.stderr, r.stderr
    assert "shard 1 records no `seconds`" in r.stdout, r.stdout
    assert (tmp_path / "kill-map-merged.json").exists()


# ── C5: the mutations job keeps its shard count ─────────────────────────────

# 2816: the longest list the mutations job's 256 shards hold, so its count is
# asked of every list the plan takes.
GROWING = (1, 2, 10, 11, 12, 31, 32, 33, 100, 500, 1008, 1009, 1366, 2000, 2200, 2816)


def test_c5_the_mutations_count_is_the_old_formulas():
    assert planned(1366)["mutations"] == 125
    for n in GROWING:
        old = max(1, -(-n // (24 // 2 - 1)))
        for minutes in (1.0, 2.5, 4.0):
            assert planned(n, minutes)["mutations"] == old, (n, minutes)


def test_c5_the_workflows_plan_prints_the_old_mutations_count():
    """What the `plan` job reads: `--plan-shards` over the tree's own list."""
    r = subprocess.run([sys.executable, MUTATE, "--plan-shards"], capture_output=True,
                       text=True, cwd=ROOT, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    count = len(mod().MUTATIONS)
    old = max(1, -(-count // (24 // 2 - 1)))
    assert "mutations-count=%d" % old in r.stdout.splitlines(), r.stdout


# ── C6: each rule has a fault the suite catches ─────────────────────────────

NEW_FAULTS = (
    "the kill-map plan goes back to the mutations job's two minutes",
    "the kill-map plan aims at the whole limit, not two thirds of it",
    "the plan forgets the baseline a kill-map shard pays",
    "a slow kill-map shard is not named",
    "a slow kill-map shard fails the ledger",
    "the plan falls back to a constant when the measured figure is missing",
    "the kill map's shard goes back to a ceiling it does not fit under",
    "the plan goes back to a 90-minute kill map the workflow no longer has",
)


def test_c6_the_limit_is_the_workflows_timeout():
    assert mod().KILL_MAP_LIMIT_MINUTES == kill_map_limit()


def test_c6_each_new_fault_is_in_the_list():
    labels = [label for label, _ in mod().MUTATIONS]
    for fault in NEW_FAULTS:
        assert fault in labels, "the fault is gone from mutate.py: %s" % fault


@pytest.mark.parametrize("fault, limits", [
    ("the kill map's shard goes back to a ceiling it does not fit under", (90, 180)),
    ("the plan goes back to a 90-minute kill map the workflow no longer has", (180, 90)),
])
def test_227_c5_each_fault_puts_90_back_in_only_one_of_the_two_places(tmp_path, fault, limits):
    """#227: (the workflow's, mutate.py's). The test above goes red for each, as the next one runs."""
    if os.environ.get("DAW_KILL_MAP_PLAN_INNER"):
        pytest.skip("inside a copy already")
    mutation = dict(mod().MUTATIONS).get(fault)
    assert mutation, "the fault is gone from mutate.py: %s" % fault
    os.makedirs(tmp_path / "scripts")
    os.makedirs(tmp_path / ".github" / "workflows")
    shutil.copy(MUTATE, tmp_path / "scripts" / "mutate.py")
    shutil.copy(WORKFLOW, tmp_path / ".github" / "workflows" / "mutations.yml")
    assert mutation(str(tmp_path)) is None, "the fault no longer applies: %s" % fault
    jobs = yaml.safe_load((tmp_path / ".github" / "workflows" / "mutations.yml")
                          .read_text(encoding="utf-8"))["jobs"]
    constant = re.findall(r"^KILL_MAP_LIMIT_MINUTES = (\d+)$",
                          (tmp_path / "scripts" / "mutate.py").read_text(encoding="utf-8"), re.M)
    assert (jobs["kill-map"]["timeout-minutes"], [int(n) for n in constant]) == (
        limits[0], [limits[1]])


@pytest.mark.parametrize("fault", NEW_FAULTS)
def test_c6_this_file_catches_each_new_fault(tmp_path, fault):
    """Applied to a copy of the tree, each fault turns this file red. No network, no model."""
    if os.environ.get("DAW_KILL_MAP_PLAN_INNER"):
        pytest.skip("inside a copy already")
    mutation = dict(mod().MUTATIONS).get(fault)
    assert mutation, "the fault is gone from mutate.py: %s" % fault
    repo = tmp_path / "daw"
    os.makedirs(repo / "scripts")
    os.makedirs(repo / "tests")
    os.makedirs(repo / ".github" / "workflows")
    os.makedirs(repo / "docs")
    for rel in ("scripts/mutate.py", "scripts/kill_map_ledger.py", "scripts/kill_map_minutes.txt",
                "scripts/verify_install.sh", "tests/test_kill_map_plan.py",
                ".github/workflows/mutations.yml", "docs/CHECKS-THAT-CANNOT-FAIL.md"):
        shutil.copy(os.path.join(ROOT, rel), repo / rel)
    assert mutation(str(repo)) is None, "the fault no longer applies: %s" % fault
    env = dict(os.environ, DAW_KILL_MAP_PLAN_INNER="1")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                        "tests/test_kill_map_plan.py"], capture_output=True, text=True,
                       cwd=repo, env=env, timeout=600)
    assert r.returncode != 0, "the suite does not catch: %s\n%s" % (fault, r.stdout[-2000:])
