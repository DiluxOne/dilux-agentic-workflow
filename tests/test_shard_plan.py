"""The mutation run computes its own shard count (#130).

`.github/workflows/mutations.yml` used to write how many shards it runs in its
own text, three times per job: the matrix list, the job's name and the
`--shard I/N` argument. Every pull request that added enough faults had to edit
a workflow, the one file the autopilot cannot push, and two of them at once
conflicted with `main` and stalled. The count now comes from
`mutate.py --plan-shards`, in a first job the matrix reads, and `--cover`
follows the matrix to that job and adds the slices back up with the same
arithmetic.
"""
import functools
import json
import os
import re
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUTATE = os.path.join(ROOT, "scripts", "mutate.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "mutations.yml")
SHARDED = ("mutations", "kill-map")


def mutate(*argv):
    return subprocess.run([sys.executable, MUTATE, *argv], capture_output=True, text=True,
                          cwd=ROOT, timeout=120)


def workflow():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def shard_runs(job):
    return [s["run"] for s in job.get("steps", []) if "--shard" in str(s.get("run", ""))]


# ── C1: no shard count is written in the workflow ───────────────────────────

def test_the_sharded_jobs_read_their_matrix_and_count_from_the_plan():
    jobs = workflow()["jobs"]
    assert "plan" in jobs, "mutations.yml has no `plan` job to read the shard count from"
    assert any("scripts/mutate.py --plan-shards" in str(s.get("run", ""))
               for s in jobs["plan"].get("steps", [])), "the plan job does not run --plan-shards"
    for name in SHARDED:
        job = jobs[name]
        needs = job.get("needs", [])
        needs = [needs] if isinstance(needs, str) else needs
        assert "plan" in needs, "%s does not need the plan job" % name
        matrix = job["strategy"]["matrix"]["shard"]
        assert isinstance(matrix, str), "%s writes its shard list: %r" % (name, matrix)
        assert not re.search(r"\d", matrix), "%s's matrix carries a number: %s" % (name, matrix)
        assert "needs.plan.outputs." in matrix, "%s's matrix is not the plan's output" % name
        runs = shard_runs(job)
        assert runs, "%s runs no sharded step" % name
        for run in runs:
            args = re.findall(r"--shard\s+((?:\$\{\{.*?\}\}|[^\s/$]+)/(?:\$\{\{.*?\}\}|\S+))", run)
            assert args, "%s's step names --shard with no I/N: %s" % (name, run)
            for arg in args:
                assert not re.search(r"\d", arg), "%s writes a count: --shard %s" % (name, arg)
                assert "needs.plan.outputs." in arg, "%s's --shard does not read the plan" % name
        assert not re.search(r"\d", str(job.get("name", ""))), \
            "%s's name carries a count: %s" % (name, job.get("name"))


def _doctored(tmp_path, old, new, name):
    text = open(WORKFLOW, encoding="utf-8").read()
    assert old in text, "the probe's anchor is gone from the workflow: %r" % old
    path = tmp_path / name
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return mutate("--cover", str(path))


def test_cover_accepts_the_real_workflow():
    r = mutate("--cover", WORKFLOW)
    assert r.returncode == 0, r.stdout + r.stderr


def test_cover_refuses_a_literal_shard_list(tmp_path):
    n = mutate_module().shard_plan(len(mutate_module().MUTATIONS))["mutations"]
    r = _doctored(tmp_path, "shard: ${{ fromJSON(needs.plan.outputs.mutations-shards) }}",
                  "shard: %s" % json.dumps(list(range(1, n + 1))), "literal-list.yml")
    assert r.returncode != 0 and "literal" in r.stdout, r.stdout + r.stderr


def test_cover_refuses_a_literal_count(tmp_path):
    n = mutate_module().shard_plan(len(mutate_module().MUTATIONS))["mutations"]
    text = open(WORKFLOW, encoding="utf-8").read()
    path = tmp_path / "literal-count.yml"
    doctored = text.replace("/${{ needs.plan.outputs.mutations-count }}", "/%d" % n)
    assert doctored != text
    path.write_text(doctored, encoding="utf-8")
    r = mutate("--cover", str(path))
    assert r.returncode != 0 and "literal" in r.stdout, r.stdout + r.stderr


def test_cover_refuses_a_matrix_from_a_job_that_does_not_plan(tmp_path):
    r = _doctored(tmp_path, "python3 scripts/mutate.py --plan-shards",
                  "python3 scripts/mutate.py --list", "no-planner.yml")
    assert r.returncode != 0 and "--plan-shards" in r.stdout, r.stdout + r.stderr


@functools.lru_cache(maxsize=None)
def mutate_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("daw_mutate_shard_plan", MUTATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert hasattr(mod, "shard_plan"), "mutate.py computes no shard plan: the count is written by hand"
    return mod


# ── C2: the count follows the list, and every fault runs in exactly one shard ─

SIZES = (1, 2, 10, 11, 12, 31, 32, 33, 100, 500, 1008, 1009, 2000, 2816)


def growing():
    """The sizes above, up to and including the most faults the tightest job can
    shard within GitHub's matrix limit: past that, the plan refuses, and
    `test_a_plan_past_the_matrix_limit_is_refused` asks that. The kill map, at
    seven faults a shard, is the tightest since #152."""
    mod = mutate_module()
    cap = min((mod.SHARD_TARGET_MINUTES[j] // mod.SUITE_RUN_MINUTES[j] - mod.BASELINE_RUNS[j])
              * mod.MAX_SHARDS for j in SHARDED)
    return tuple(n for n in SIZES if n < cap) + (cap,)


def test_the_plan_grows_with_the_list():
    mod = mutate_module()
    previous = None
    for n in growing():
        plan = mod.shard_plan(n)
        assert set(plan) == set(SHARDED), plan
        for job, count in plan.items():
            assert 1 <= count <= n, (n, plan)
            if previous is not None:
                assert count >= previous[job], "%s shrank from %d to %d at %d faults" % (
                    job, previous[job], count, n)
        previous = plan
    small, large = mod.shard_plan(100), mod.shard_plan(growing()[-1])
    assert all(large[j] > small[j] for j in SHARDED), (small, large)


def test_a_shard_stays_under_its_target_time():
    mod = mutate_module()
    for n in growing():
        for job, count in mod.shard_plan(n).items():
            per_shard = -(-n // count) + mod.BASELINE_RUNS[job]
            assert per_shard * mod.SUITE_RUN_MINUTES[job] <= mod.SHARD_TARGET_MINUTES[job], (
                job, n, count)


# The kill map pays the WHOLE suite for every fault (`--no-fast`, no stop at the
# first ✗), two faults at a time on ubuntu-latest's four cores (mutate.py runs
# half the cores). Its minutes a fault were the mutations job's two, written
# when the suite took ninety seconds; with tests/ inside the suite (#173) every
# one of its 45 shards was cancelled at 75 minutes (#152). Then five, the seed
# halved, and 16 of its 119 shards were cancelled at 75 minutes all the same.
# Measured on a four-core AMD EPYC 7763, ubuntu-latest's machine, on 21-Dec-2026:
# one whole run alone took 618 seconds and two at once 641, because the suite
# already shards itself over the cores. So the pair costs 1.04 runs, not one,
# and the baseline, which runs ALONE before the pool, costs two faults' minutes,
# not one. The suite's measured costs are macOS minutes, a Linux run doubled
# (`scripts/suite_costs.txt`). And the suite grows with nearly every pull
# request, so the plan keeps a quarter in hand: without it the next pull request
# that adds tests puts the shards back at their limit, with nothing to say so.
KILL_MAP_FAULTS_AT_ONCE = 2
MACOS_OVER_LINUX = 2
TWO_AT_ONCE_OVER_ONE = 641 / 618
ROOM_TO_GROW = 1.25
# Checkout, Python, Node and the Claude CLI's install, before the first run.
SHARD_SETUP_MINUTES = 3


def _whole_suite_linux_minutes():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "daw_suite_shards_plan", os.path.join(ROOT, "scripts", "suite_shards.py"))
    ss = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ss)
    return sum(ss.unit_weights(ss.units()).values()) / ss.MILLI / MACOS_OVER_LINUX


def test_the_kill_maps_minutes_a_fault_cover_the_measured_suite():
    mod = mutate_module()
    alone = _whole_suite_linux_minutes()
    a_fault = alone * TWO_AT_ONCE_OVER_ONE / KILL_MAP_FAULTS_AT_ONCE
    assert mod.SUITE_RUN_MINUTES["kill-map"] >= a_fault * ROOM_TO_GROW, (
        "the whole suite measures %.1f minutes alone on Linux, so a fault costs the kill map "
        "about %.1f minutes at %d at a time, %.1f with room for the suite to grow, and mutate.py "
        "plans it at %s: its shards will run into their timeout"
        % (alone, a_fault, KILL_MAP_FAULTS_AT_ONCE, a_fault * ROOM_TO_GROW,
           mod.SUITE_RUN_MINUTES["kill-map"]))
    assert mod.BASELINE_RUNS["kill-map"] * mod.SUITE_RUN_MINUTES["kill-map"] >= alone, (
        "the kill map's baseline runs the whole suite alone, before any fault, which is %.1f "
        "minutes, and the plan counts it at %d" % (
            alone, mod.BASELINE_RUNS["kill-map"] * mod.SUITE_RUN_MINUTES["kill-map"]))


def test_a_kill_map_shard_of_the_real_list_fits_its_timeout_at_the_measured_suite():
    # The plan's own arithmetic can agree with itself and still not fit: this
    # asks the shard the way it actually runs. The baseline alone, then the
    # faults two at a time (an odd one last, alone), then the room to grow.
    mod = mutate_module()
    timeout = int(workflow()["jobs"]["kill-map"]["timeout-minutes"])
    alone = _whole_suite_linux_minutes()
    n = mod.shard_plan(len(mod.MUTATIONS))["kill-map"]
    faults = -(-len(mod.MUTATIONS) // n)
    rounds = -(-faults // KILL_MAP_FAULTS_AT_ONCE)
    minutes = (alone + rounds * alone * TWO_AT_ONCE_OVER_ONE) * ROOM_TO_GROW + SHARD_SETUP_MINUTES
    assert minutes <= timeout, (
        "a kill-map shard of %d faults (%d shards) runs the baseline alone and %d rounds of two: "
        "about %.0f minutes with room to grow, against a timeout of %d. It will be cancelled."
        % (faults, n, rounds, minutes, timeout))
    assert mod.SUITE_RUN_MINUTES["kill-map"] > mod.SUITE_RUN_MINUTES["mutations"], (
        "the kill map runs the whole suite for every fault, and the mutations job stops at the "
        "first failure: a fault cannot cost them the same")


def test_every_fault_runs_in_exactly_one_shard_of_every_plan():
    mod = mutate_module()
    for n in growing():
        for job, count in mod.shard_plan(n).items():
            seen = []
            for i in range(1, count + 1):
                seen.extend(mod.slice_of("%d/%d" % (i, count), n))
            assert sorted(seen) == list(range(1, n + 1)), (job, n, count)


def test_a_plan_past_the_matrix_limit_is_refused():
    mod = mutate_module()
    per_shard = (mod.SHARD_TARGET_MINUTES["mutations"] // mod.SUITE_RUN_MINUTES["mutations"]
                 - mod.BASELINE_RUNS["mutations"])
    with pytest.raises(SystemExit) as exc:
        mod.shard_plan(per_shard * mod.MAX_SHARDS + 1)
    assert "256" in str(exc.value)


def test_plan_shards_prints_what_github_output_reads():
    mod = mutate_module()
    r = mutate("--plan-shards")
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert all(re.fullmatch(r"[a-z-]+=\S+", ln) for ln in lines), lines
    out = dict(ln.split("=", 1) for ln in lines)
    plan = mod.shard_plan(len(mod.MUTATIONS))
    assert set(out) == {"%s-%s" % (j, k) for j in SHARDED for k in ("shards", "count")}, out
    for job in SHARDED:
        assert int(out[job + "-count"]) == plan[job], (job, out, plan)
        assert json.loads(out[job + "-shards"]) == list(range(1, plan[job] + 1)), (job, out)


def test_both_ways_back_to_a_written_count_are_faults_in_the_list():
    labels = [label for label, _ in mutate_module().MUTATIONS]
    for fault in ("the plan names one shard fewer than the list needs",
                  "`--shard` goes back to a written count"):
        assert fault in labels, "the fault is gone from mutate.py: %s" % fault


# ── C3: the coverage check runs on the computed count ───────────────────────

def planned_list():
    mod = mutate_module()
    return list(range(1, mod.shard_plan(len(mod.MUTATIONS))["mutations"] + 1))


def cover_with(shards):
    return mutate("--cover", WORKFLOW, "--shards", json.dumps(shards))


def test_cover_passes_on_the_planned_list():
    r = cover_with(planned_list())
    assert r.returncode == 0, r.stdout + r.stderr
    assert "each exactly once" in r.stdout, r.stdout


def _in_no_shard(stdout):
    m = re.search(r"(\d+) mutations are in no shard: ([\d, …]+)", stdout)
    assert m, stdout
    return int(m.group(1)), [int(x) for x in re.findall(r"\d+", m.group(2))]


def test_cover_fails_and_names_the_faults_when_a_shard_is_left_out():
    mod = mutate_module()
    shards = planned_list()
    n = len(shards)
    gone = shards.pop(n // 2)
    r = cover_with(shards)
    assert r.returncode != 0, r.stdout
    total, named = _in_no_shard(r.stdout)
    lost = mod.slice_of("%d/%d" % (gone, n), len(mod.MUTATIONS))
    assert total == len(lost) and named == lost[:len(named)] and named, (lost, r.stdout)


def test_cover_fails_when_the_list_is_one_shard_short_of_its_count():
    mod = mutate_module()
    shards = planned_list()[:-1]
    r = cover_with(shards)
    assert r.returncode != 0, r.stdout
    total, named = _in_no_shard(r.stdout)
    lost = mod.slice_of("%d/%d" % (len(shards) + 1, len(shards) + 1), len(mod.MUTATIONS))
    assert total == len(lost) and named == lost[:len(named)] and named, (lost, r.stdout)


def test_cover_refuses_a_shards_value_that_is_not_a_list_of_shards():
    for bad in ("", "92", "[1, \"two\"]", "not json"):
        r = mutate("--cover", WORKFLOW, "--shards", bad)
        assert r.returncode != 0, (bad, r.stdout)


def test_the_coverage_job_checks_the_list_that_ran():
    jobs = workflow()["jobs"]
    cov = jobs["coverage"]
    needs = cov.get("needs", [])
    assert "plan" in needs and "mutations" in needs, needs
    runs = [str(s.get("run", "")) + json.dumps(s.get("env", {})) for s in cov["steps"]
            if "--cover" in str(s.get("run", ""))]
    assert runs and all("--shards" in r and "needs.plan.outputs.mutations-shards" in r
                        for r in runs), runs


def test_the_required_gates_run_and_go_red_when_what_they_read_failed():
    # The shards' names follow the count, so branch protection requires these
    # two instead; a skipped required check reads as passed, hence `always()`
    # and a step that is red unless every job it needs succeeded.
    jobs = workflow()["jobs"]
    for gate, needed in (("coverage", ("plan", "anchors", "mutations")),
                         ("kill-map-ledger", ("kill-map",))):
        job = jobs[gate]
        assert str(job.get("if", "")).strip() in ("always()", "${{ always() }}"), \
            "%s is skipped when a job it needs fails: if=%r" % (gate, job.get("if"))
        text = json.dumps(job["steps"])
        for need in needed:
            assert "needs.%s.result" % need in text, "%s does not read %s's result" % (gate, need)
        first = job["steps"][0]
        assert "test " in str(first.get("run", "")), \
            "%s's first step does not fail on a job that did not succeed" % gate
