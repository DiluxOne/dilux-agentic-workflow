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

# 2048: the longest list the plan still takes, 256 kill-map shards of 8 faults
# at the figure below.
GROWING = (1, 2, 10, 11, 12, 31, 32, 33, 100, 500, 1008, 1009, 2000, 2048)
# The kill-map's minutes a run are measured (#181); the growth list asks the
# plan with a fixed figure, so it tests the arithmetic and not the file's day.
KILL_MAP_MINUTES = 4.0


def test_the_plan_grows_with_the_list():
    mod = mutate_module()
    previous = None
    for n in GROWING:
        plan = mod.shard_plan(n, KILL_MAP_MINUTES)
        assert set(plan) == set(SHARDED), plan
        for job, count in plan.items():
            assert 1 <= count <= n, (n, plan)
            if previous is not None:
                assert count >= previous[job], "%s shrank from %d to %d at %d faults" % (
                    job, previous[job], count, n)
        previous = plan
    small, large = mod.shard_plan(100, KILL_MAP_MINUTES), mod.shard_plan(2000, KILL_MAP_MINUTES)
    assert all(large[j] > small[j] for j in SHARDED), (small, large)


def test_a_shard_stays_under_its_target_time():
    mod = mutate_module()
    for n in GROWING:
        for job, count in mod.shard_plan(n, KILL_MAP_MINUTES).items():
            faults = -(-n // count)
            assert mod.shard_minutes(job, faults, KILL_MAP_MINUTES) <= \
                mod.SHARD_TARGET_MINUTES[job], (job, n, count)


def suite_cost_minutes():
    """What `scripts/suite_costs.txt` says one whole run of the suite costs."""
    total = 0.0
    with open(os.path.join(ROOT, "scripts", "suite_costs.txt"), encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) == 3 and parts[0] == "unit":
                total += float(parts[2])
    assert total > 0, "scripts/suite_costs.txt prices no unit"
    return total


def test_a_kill_map_fault_is_priced_at_a_whole_run_of_the_suite():
    """Every shard of #178's kill map ran to its 75 minutes: each fault was
    priced at the two minutes of the fast layer, when it pays the whole suite."""
    mod = mutate_module()
    assert mod.WHOLE_SUITE_MINUTES >= suite_cost_minutes(), (
        "a kill-map fault is priced at %s minutes, and scripts/suite_costs.txt says a whole run "
        "of the suite costs %.2f: measure a whole run again and raise WHOLE_SUITE_MINUTES"
        % (mod.WHOLE_SUITE_MINUTES, suite_cost_minutes()))
    assert mod.WHOLE_SUITE_MINUTES > mod.SUITE_RUN_MINUTES
    assert mod.KILL_MAP_BASELINE_MINUTES > mod.WHOLE_SUITE_MINUTES, \
        "the baseline is a whole run alone, before the pool, and is priced with room"


def test_a_kill_map_shard_of_the_real_list_fits_its_timeout():
    mod = mutate_module()
    count = mod.shard_plan(len(mod.MUTATIONS))["kill-map"]
    faults = -(-len(mod.MUTATIONS) // count)
    timeout = int(workflow()["jobs"]["kill-map"]["timeout-minutes"])
    minutes = mod.shard_minutes("kill-map", faults)
    assert minutes <= mod.SHARD_TARGET_MINUTES["kill-map"] < timeout, (faults, minutes, timeout)
    # Two whole runs at a time: a shard of 32 faults, what the old arithmetic
    # gave, is about two hours, and is refused here.
    assert mod.shard_minutes("kill-map", 32) > timeout


def test_every_shard_target_keeps_a_third_of_its_timeout_as_margin():
    """#178: at a kill-map target of 66 under a 75-minute timeout, 13 of 116
    shards were still cancelled. The estimate is a mean, and the runners spread."""
    mod = mutate_module()
    jobs = workflow()["jobs"]
    for job, target in mod.SHARD_TARGET_MINUTES.items():
        timeout = int(jobs[job]["timeout-minutes"])
        assert target * 3 <= timeout * 2, (
            "`%s` aims a shard at %d minutes under a timeout of %d: keep a third of it as margin"
            % (job, target, timeout))


# The plan's own arithmetic can agree with itself and still not fit: this asks
# a kill-map shard the way it actually runs (#152). The whole suite was
# measured on ubuntu-latest's machine (a four-core AMD EPYC 7763) on
# 21-Dec-2026: one run alone took 618 seconds and two at once 641, because the
# suite already shards itself over the cores. The baseline runs alone, then the
# faults two at a time (an odd one last, alone), with a quarter in hand for the
# suite's growth and the setup every shard pays first. The suite's measured
# costs are macOS minutes, a Linux run doubled (`scripts/suite_costs.txt`).
KILL_MAP_FAULTS_AT_ONCE = 2
MACOS_OVER_LINUX = 2
TWO_AT_ONCE_OVER_ONE = 641 / 618
ROOM_TO_GROW = 1.25
# Checkout, Python, Node and the Claude CLI's install, before the first run.
SHARD_SETUP_MINUTES = 3


def test_a_kill_map_shard_of_the_real_list_fits_its_timeout_at_the_measured_suite():
    mod = mutate_module()
    timeout = int(workflow()["jobs"]["kill-map"]["timeout-minutes"])
    alone = suite_cost_minutes() / MACOS_OVER_LINUX
    n = mod.shard_plan(len(mod.MUTATIONS))["kill-map"]
    faults = -(-len(mod.MUTATIONS) // n)
    rounds = -(-faults // KILL_MAP_FAULTS_AT_ONCE)
    minutes = (alone + rounds * alone * TWO_AT_ONCE_OVER_ONE) * ROOM_TO_GROW + SHARD_SETUP_MINUTES
    assert minutes <= timeout, (
        "a kill-map shard of %d faults (%d shards) runs the baseline alone and %d rounds of two: "
        "about %.0f minutes with room to grow, against a timeout of %d. It will be cancelled."
        % (faults, n, rounds, minutes, timeout))


def test_every_fault_runs_in_exactly_one_shard_of_every_plan():
    mod = mutate_module()
    for n in GROWING:
        for job, count in mod.shard_plan(n, KILL_MAP_MINUTES).items():
            seen = []
            for i in range(1, count + 1):
                seen.extend(mod.slice_of("%d/%d" % (i, count), n))
            assert sorted(seen) == list(range(1, n + 1)), (job, n, count)


def test_a_plan_past_the_matrix_limit_is_refused():
    mod = mutate_module()
    per_shard = mod.faults_per_shard("mutations")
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
