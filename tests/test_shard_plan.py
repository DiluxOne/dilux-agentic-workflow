"""The mutation run computes its own shard count (#130), from what catches each fault (#233).

`.github/workflows/mutations.yml` used to write how many shards it runs in its
own text, three times per job: the matrix list, the job's name and the
`--shard I/N` argument. Every pull request that added enough faults had to edit
a workflow, the one file the autopilot cannot push, and two of them at once
conflicted with `main` and stalled. The count now comes from
`mutate.py --plan-shards`, in a first job the matrix reads, and `--cover`
follows the matrix to that job and adds the shards back up with the same
arithmetic. Since #233 a fault costs what its catchers cost, read from
`scripts/suite_costs.txt`, and not one figure for all of them.
"""
import functools
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

import fault_kit as kit

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUTATE = os.path.join(ROOT, "scripts", "mutate.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "mutations.yml")
SHARDED = ("mutations",)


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
    n = len(planned_list())
    r = _doctored(tmp_path, "shard: ${{ fromJSON(needs.plan.outputs.mutations-shards) }}",
                  "shard: %s" % json.dumps(list(range(1, n + 1))), "literal-list.yml")
    assert r.returncode != 0 and "literal" in r.stdout, r.stdout + r.stderr


def test_cover_refuses_a_literal_count(tmp_path):
    n = len(planned_list())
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


def test_cover_refuses_a_shard_that_is_not_handed_the_plans_selection(tmp_path):
    for old, new in ((' --faults "$FAULTS" --found', " --found"),
                     ("FAULTS: ${{ needs.plan.outputs.faults }}", "FAULTS: all")):
        r = _doctored(tmp_path, old, new, "another-list.yml")
        assert r.returncode != 0 and "slice another list" in r.stdout, r.stdout + r.stderr


# ── C2: the count follows the list, and every fault runs in exactly one shard ─

GROWING = (1, 2, 10, 33, 100, 500, 1008, 1888)


def timeout():
    return int(workflow()["jobs"]["mutations"]["timeout-minutes"])


def some_lines(mod, faults):
    """Lines for FAULTS of the real list: a check of the suite and a test file, by turns."""
    catchers = mod._sibling("catchers")
    checks, tests = every_catcher(mod)
    out = {}
    for i in faults:
        pool = checks if i % 2 else tests
        out[mod.MUTATIONS[i - 1][0]] = [catchers.Catcher(*pool[i % len(pool)])]
    return out


def every_catcher(mod):
    """What a line could name: every check of the suite's units, and a test of each file."""
    with open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8") as fh:
        bads = mod._sibling("catchers").declared(fh.read())
    checks = [("check", text, unit) for unit, texts in bads.items() if unit for text in texts]
    tests = []
    for rel in mod._sibling("suite_shards").test_files():
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            m = re.search(r"^def (test_\w+)", fh.read(), re.M)
        if m:
            tests.append(("test", "%s::%s" % (rel, m.group(1)), None))
    return checks, tests


def test_every_fault_runs_in_exactly_one_shard_of_every_plan():
    mod = mutate_module()
    previous = 0
    for n in GROWING:
        faults = list(range(1, n + 1))
        # Two in three have a line: both kinds of shard are in the plan.
        lines = some_lines(mod, [f for f in faults if f % 3])
        shards = mod.shard_plan(faults, lines)
        assert sorted(f for s in shards for f in s.faults) == faults, n
        assert len(shards) >= previous, "the plan shrank to %d at %d faults" % (len(shards), n)
        assert max(s.minutes() for s in shards) <= timeout() * 2 / 3, n
        previous = len(shards)
    assert previous > 1


def test_the_faults_with_no_line_pay_the_whole_suite_in_shards_of_their_own():
    mod = mutate_module()
    faults = list(range(1, 61))
    lined = [f for f in faults if f % 2]
    lines = some_lines(mod, lined)
    shards = mod.shard_plan(faults, lines)
    for shard in shards:
        assert len({f in lined for f in shard.faults}) == 1, shard.faults
    costs = mod.Costs()
    for shard in shards:
        if shard.faults[0] not in lined:
            # The suite's baseline once, then the faults two at a time.
            rounds = -(-len(shard.faults) // mod.RUNNER_JOBS)
            assert round(shard.minutes() * 1000) == (costs.setup + costs.whole_baseline
                                              + rounds * (costs.whole + costs.fault))


def cost(kind, name):
    """What `suite_costs.txt` says, in minutes of macOS."""
    with open(os.path.join(ROOT, "scripts", "suite_costs.txt"), encoding="utf-8") as fh:
        return float(re.search(r"^%s %s (\S+)$" % (kind, re.escape(name)), fh.read(), re.M).group(1))


# How many minutes of macOS are one of Linux, measured (#275). Written here and not read from
# `mutate.py`: a test that took the plan's own factor would pass with any.
MACOS_TO_LINUX = 4


def on_linux(minutes):
    """Minutes of macOS as the thousandths of Linux the plan weighs, rounded up."""
    return -(-round(minutes * 1000) // MACOS_TO_LINUX)


def largest_cost(kind):
    """The largest `suite_costs.txt` says of its kind, whichever it is today."""
    with open(os.path.join(ROOT, "scripts", "suite_costs.txt"), encoding="utf-8") as fh:
        return max(float(m) for m in re.findall(r"^%s \S+ (\S+)$" % kind, fh.read(), re.M))


def test_a_catcher_costs_its_unit_or_its_file_and_an_unmeasured_one_the_largest():
    mod = mutate_module()
    costs = mod.Costs()
    assert costs.of(("unit", "gate")) == on_linux(cost("unit", "gate"))
    assert costs.of(("test", "tests/test_park.py")) == on_linux(cost("test", "tests/test_park.py"))
    for kind, name in (("test", "tests/test_new.py"), ("unit", "new-unit")):
        assert costs.of((kind, name)) == on_linux(largest_cost(kind)) > 0, kind
    # A part of tests/ costs its files, and the whole suite every unit.
    assert costs.whole > costs.of(("unit", "tests-1")) > costs.of(("test", "tests/test_forge.py")) > 0


def test_275_a_file_nobody_measured_costs_the_whole_suite_the_mean_and_not_the_largest(monkeypatch):
    """`suite_costs.txt` is not edited by hand for a new test file, so there is always one
    it does not know. Each used to add the largest cost of all to what the faults with no
    line pay for, and four of them took the plan past the jobs of a matrix."""
    mod = mutate_module()
    before, shards = mod.Costs(), mod._sibling("suite_shards")
    new, real = ["tests/test_new_%d.py" % i for i in range(4)], shards.test_files
    monkeypatch.setattr(shards, "test_files", lambda suite=shards.SUITE: sorted(real(suite) + new))
    monkeypatch.setattr(mod, "_sibling", lambda name: shards if name == "suite_shards" else None)
    after, tests = mod.Costs(), before.costs["test"]
    mean = -(-sum(tests.values()) // (len(tests) * MACOS_TO_LINUX))
    assert after.whole - before.whole == 4 * mean
    assert after.whole_baseline - before.whole_baseline == 8 * mean
    # Alone, as the catcher of a fault, it still takes the largest.
    assert after.of(("test", new[0])) == on_linux(largest_cost("test")) > mean


def test_a_shard_pays_the_baseline_of_each_catcher_once():
    mod = mutate_module()
    Catcher, costs = mod._sibling("catchers").Catcher, mod.Costs()
    gate, fsm = Catcher("check", "x", "gate"), Catcher("check", "y", "fsm")
    shard = mod.Shard(costs)
    for fault, asked in ((1, [gate]), (2, [gate]), (3, [gate, fsm])):
        shard.add(fault, asked)
    g, f = costs.of(("unit", "gate")), costs.of(("unit", "fsm"))
    assert round(shard.minutes() * 1000) == costs.setup + (g + f) + (g + costs.fault) + (g + f + costs.fault)



def test_the_faults_of_one_catcher_sit_together():
    """Scattered, every shard would pay every baseline."""
    mod = mutate_module()
    Catcher = mod._sibling("catchers").Catcher
    units = [u for u in sorted(mod.Costs().costs["unit"]) if u != "preflight"]
    faults = list(range(1, 1201))
    lines = {mod.MUTATIONS[f - 1][0]: [Catcher("check", "x", units[f % len(units)])] for f in faults}
    shards = mod.shard_plan(faults, lines)
    assert len(shards) > 3
    assert sum(len(s.baselines) for s in shards) < len(units) + len(shards), (
        [len(s.baselines) for s in shards])

def test_the_plans_limit_is_the_jobs_and_a_target_keeps_a_third_of_it():
    """At a target of 66 under a limit of 75, 13 of 116 shards were cancelled
    (#178), and at half of 90 shards that broke nothing were (#227)."""
    mod = mutate_module()
    assert mod.JOB_LIMIT_MINUTES == timeout()
    assert sorted(mod.SHARD_TARGETS) == list(mod.SHARD_TARGETS)
    assert mod.SHARD_TARGETS[-1] * 3 <= timeout() * 2, mod.SHARD_TARGETS
    # A question that hangs at the end of the longest shard is stopped before the job is.
    assert mod.SHARD_TARGETS[-1] + mod.ANSWER_LIMIT_MINUTES < timeout()
    r = mutate("--plan-shards")
    longest = int(re.search(r"the longest takes about (\d+) of", r.stderr).group(1))
    assert longest <= timeout() * 2 / 3, r.stderr


def test_a_plan_past_the_matrix_limit_is_refused(monkeypatch):
    mod = mutate_module()
    monkeypatch.setattr(mod, "MAX_SHARDS", 3)
    with pytest.raises(SystemExit) as exc:
        mod.shard_plan(list(range(1, 401)), {})
    assert "do not fit 3 shards" in str(exc.value) and "--write-catchers" in str(exc.value)


def test_plan_shards_prints_what_github_output_reads():
    r = mutate("--plan-shards")
    assert r.returncode == 0, r.stdout + r.stderr
    n = len(planned_list())
    assert r.stdout.splitlines() == ["mutations-shards=%s" % json.dumps(
        list(range(1, n + 1)), separators=(",", ":")), "mutations-count=%d" % n]


# ── #233, C11: three times today's list ──────────────────────────────────────

def tripled(tmp_path, catcher_of):
    """`--plan-shards` over a copy whose list is three times today's, each fault
    with the line CATCHER_OF gives it, and the tree's own costs."""
    mod = mutate_module()
    tree = tmp_path / "tree"
    ignore = shutil.ignore_patterns("__pycache__", "catchers.d")
    for folder in ("scripts", "tests"):
        shutil.copytree(os.path.join(ROOT, folder), str(tree / folder), ignore=ignore)
    labels = ["fault %d" % i for i in range(1, 3 * len(mod.MUTATIONS) + 1)]
    kit.write(tree, "scripts/mutate.py", kit.with_list(
        kit.read(tree, "scripts/mutate.py"), [(label, 'delete("README.md")') for label in labels]))
    line_of = mod._sibling("catchers").line_of
    kit.write(tree, "scripts/catchers.d/1.txt", "".join(
        line_of(label, catcher_of(i)) + "\n" for i, label in enumerate(labels)))
    r = kit.run(tree, "--plan-shards")
    assert r.returncode == 0, r.stdout + r.stderr
    count = int(re.search(r"^mutations-count=(\d+)$", r.stdout, re.M).group(1))
    said = re.search(r"^(\d+) fault\(s\), (\d+) with no line, in (\d+) shard\(s\); the longest "
                     r"takes about (\d+) of its (\d+)", r.stderr, re.M)
    assert said, r.stderr
    faults, bare, shards, longest, limit = (int(g) for g in said.groups())
    assert (faults, bare, shards, limit) == (len(labels), 0, count, timeout())
    return count, longest


def test_c11_three_times_the_list_fits_the_matrix_and_two_thirds_of_the_limit(tmp_path):
    mod = mutate_module()
    Catcher = mod._sibling("catchers").Catcher
    checks, tests = every_catcher(mod)
    pool = [Catcher(*c) for pair in zip(checks, (tests * len(checks))) for c in pair]
    count, longest = tripled(tmp_path, lambda i: pool[i % len(pool)])
    assert count <= 256 and longest <= timeout() * 2 / 3, (count, longest)


def test_c11_it_fits_even_when_the_dearest_check_catches_every_one(tmp_path):
    mod = mutate_module()
    Catcher, costs = mod._sibling("catchers").Catcher, mod.Costs()
    checks, _ = every_catcher(mod)
    dearest = Catcher(*max(checks, key=lambda c: (not c[2].startswith(("tests-", "guards-")))
                           * costs.of(("unit", c[2]))))
    count, longest = tripled(tmp_path, lambda i: dearest)
    assert count <= 256 and longest <= timeout() * 2 / 3, (count, longest)


def test_both_ways_back_to_a_written_count_are_faults_in_the_list():
    labels = [label for label, _ in mutate_module().MUTATIONS]
    for fault in ("the plan names one shard fewer than the list needs",
                  "`--shard` goes back to a written count"):
        assert fault in labels, "the fault is gone from mutate.py: %s" % fault


# ── C3: the coverage check runs on the computed count ───────────────────────

def planned_faults():
    """The faults of each shard of the real list's plan."""
    mod = mutate_module()
    return [sorted(s.faults) for s in
            mod.shard_plan(list(range(1, len(mod.MUTATIONS) + 1)), mod.read_catchers())]


def planned_list():
    return list(range(1, len(planned_faults()) + 1))


def test_cover_and_each_shard_take_the_same_selection():
    mod = mutate_module()
    chosen = list(range(1, len(mod.MUTATIONS) + 1, 40))
    text = ",".join(str(f) for f in chosen)
    count = len(mod.shard_plan(chosen, mod.read_catchers()))
    r = mutate("--cover", WORKFLOW, "--faults", text, "--shards", json.dumps(list(range(1, count + 1))))
    assert r.returncode == 0 and "all %d mutations selected" % len(chosen) in r.stdout, r.stdout
    assert mod.parse_faults(text) == chosen and mod.parse_faults("") == []
    sliced = [mod.shard_faults("%d/%d" % (i, count), chosen, mod.read_catchers())
              for i in range(1, count + 1)]
    assert sorted(f for s in sliced for f in s) == chosen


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
    shards = planned_list()
    gone = shards.pop(len(shards) // 2)
    r = cover_with(shards)
    assert r.returncode != 0, r.stdout
    total, named = _in_no_shard(r.stdout)
    lost = planned_faults()[gone - 1]
    assert total == len(lost) and named == lost[:len(named)] and named, (lost, r.stdout)


def test_cover_fails_when_the_list_is_one_shard_short_of_its_count():
    shards = planned_list()[:-1]
    r = cover_with(shards)
    assert r.returncode != 0, r.stdout
    total, named = _in_no_shard(r.stdout)
    lost = planned_faults()[-1]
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


def test_the_required_gate_runs_and_goes_red_when_what_it_reads_failed():
    # The shards' names follow the count, so branch protection requires this one
    # instead; a skipped required check reads as passed, hence `always()` and a
    # step that is red unless every job it needs succeeded. The ledger's, the other
    # required one, needs no job at all (tests/test_mutations_workflow.py).
    job = workflow()["jobs"]["coverage"]
    assert str(job.get("if", "")).strip() in ("always()", "${{ always() }}"), job.get("if")
    first = job["steps"][0]
    for need in ("plan", "anchors", "mutations"):
        assert "needs.%s.result" % need in json.dumps(first), "it does not read %s's result" % need
    assert str(first.get("run", "")).count("test ") == 3, first
