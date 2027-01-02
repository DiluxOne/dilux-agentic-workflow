"""The suite runs split across jobs whose number follows its size (#137).

`scripts/verify_install.sh` ran whole in one job per (os, python), under a
15-minute limit it had grown into: on macOS it took 13–14 minutes, and a pull
request that added nothing wrong was cancelled at 15 (#136). It now runs in
units, a shard of them per job, and the number of shards is asked of the suite
(`scripts/suite_shards.py --plan`), the way `mutate.py --plan-shards` asks the
mutation list (#130). The required checks keep their names: a gate job per
(os, python) that waits for every shard and adds their reports back up.
"""
import os
import re
import shutil
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")
SHARDS = os.path.join(ROOT, "scripts", "suite_shards.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "verify.yml")
SHARD_ARG = "--shard ${{ matrix.shard }}/${{ needs.plan.outputs.suite-count }}"


def workflow():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def suite_shards(*argv, cwd=ROOT):
    return subprocess.run([sys.executable, SHARDS, *argv], capture_output=True, text=True,
                          cwd=cwd, timeout=120)


def suite_steps(jobs):
    """(job, run) for every step that runs the suite."""
    return [(name, str(s.get("run", ""))) for name, job in jobs.items()
            for s in job.get("steps") or [] if "scripts/verify_install.sh" in str(s.get("run", ""))]


def needs_of(job):
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


# ── C1: no job runs the whole suite on one runner ───────────────────────────

def test_no_job_runs_the_whole_suite():
    runs = suite_steps(workflow()["jobs"])
    assert runs, "verify.yml no longer runs scripts/verify_install.sh at all"
    for job, run in runs:
        for line in run.splitlines():
            if "scripts/verify_install.sh" in line:
                assert SHARD_ARG in line, (
                    "job %r runs the whole suite on one runner: %s" % (job, line.strip()))


def test_the_shards_come_from_a_plan_computed_from_the_suite():
    jobs = workflow()["jobs"]
    assert "plan" in jobs, "verify.yml has no `plan` job to read the shard count from"
    plan = jobs["plan"]
    assert any("scripts/suite_shards.py --plan" in str(s.get("run", ""))
               for s in plan.get("steps", [])), "the plan job does not run suite_shards.py --plan"
    outputs = plan.get("outputs", {})
    for key in ("suite-shards", "suite-count"):
        assert "steps." in str(outputs.get(key, "")), "the plan job does not output %s" % key
    for name in {job for job, _run in suite_steps(jobs)}:
        job = jobs[name]
        assert "plan" in needs_of(job), "%s does not need the plan job" % name
        matrix = job["strategy"]["matrix"]["shard"]
        assert isinstance(matrix, str), "%s writes its shard list: %r" % (name, matrix)
        assert not re.search(r"\d", matrix), "%s's matrix carries a number: %s" % (name, matrix)
        assert matrix.replace(" ", "") == "${{fromJSON(needs.plan.outputs.suite-shards)}}", (
            "%s's matrix is not the plan's list: %s" % (name, matrix))


def test_a_literal_shard_list_or_count_is_refused():
    text = open(WORKFLOW, encoding="utf-8").read()
    assert not re.search(r"--shard\s+[^\s$]*\d", text.replace(SHARD_ARG, "")), (
        "verify.yml writes a shard count by hand")
    assert not re.search(r"shard:\s*\[", text), "verify.yml writes a shard list by hand"


def test_the_plan_prints_what_the_workflow_reads():
    out = suite_shards("--plan")
    assert out.returncode == 0, out.stderr
    lines = dict(line.split("=", 1) for line in out.stdout.split())
    n = int(lines["suite-count"])
    assert n >= 2, "the suite still fits one shard: %s" % out.stdout
    assert lines["suite-shards"] == "[%s]" % ",".join(str(i) for i in range(1, n + 1))


# ── C2: every check runs exactly once per system ────────────────────────────

def load_shards():
    assert os.path.isfile(SHARDS), "scripts/suite_shards.py, which holds the split, does not exist"
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        import suite_shards
    finally:
        sys.path.pop(0)
    return suite_shards


def test_every_unit_is_in_exactly_one_shard_of_every_plan():
    ss = load_shards()
    table = ss.units()
    ids = [u for u, _ in table]
    for n in range(1, ss.MAX_SHARDS + 1):
        shards = ss.assign(table, n)
        assert len(shards) == n
        flat = [u for s in shards for u in s]
        assert sorted(flat) == sorted(ids), "a plan of %d shards drops or repeats a unit" % n


def test_the_pins_add_up_to_the_pinned_total():
    ss = load_shards()
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "suite_totals.py")],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    total = int(re.search(r"^checks (\d+)$", out.stdout, re.M).group(1))
    # `tests` is declared once, with what each of its parts owes, and runs as its parts (#275).
    parts = [p for u, p in ss.units() if u.startswith("tests-")]
    assert parts and len(set(parts)) == 1, parts
    assert sum(p for _, p in ss.units()) == total + sum(parts[1:]), (
        "the unit pins do not add up to the check total")


def write_reports(tmp_path, n, drop=None, dup=None, off=None):
    ss = load_shards()
    table = ss.units()
    pins = dict(table)
    assert hasattr(ss, "part_items"), "suite_shards.py cannot say what each part of tests/ runs"
    items = ss.part_items(table)
    paths = []
    for i, units in enumerate(ss.assign(table, n), 1):
        ran = list(units)
        if drop in ran:
            ran.remove(drop)
        if dup and i == 1 and dup not in ran:
            ran.append(dup)
        # What the parts of tests/ and of the guards ran, as the suite writes it (#173).
        tests = [t for u in units if u.startswith("tests-") for t in items[u]]
        guards = [g for u in units if u.startswith("guards-") for g in items[u]]
        p = tmp_path / ("r%d.txt" % i)
        p.write_text("shard: %d/%d\nunits ran: %s\ntests ran: %s\nguards ran: %s\n" % (
            i, n, " ".join("%s=%d" % (u, pins[u] + (1 if u == off else 0)) for u in ran),
            " ".join("%s=1" % t for t in tests), " ".join("%s=0.1" % g for g in guards)))
        paths.append(str(p))
    return paths


def test_cover_passes_on_the_full_set_of_reports(tmp_path):
    ss = load_shards()
    n = ss.plan(ss.units())
    out = suite_shards("--cover", *write_reports(tmp_path, n))
    assert out.returncode == 0, out.stdout + out.stderr


def test_cover_fails_when_a_shards_report_is_left_out(tmp_path):
    ss = load_shards()
    table = ss.units()
    n = ss.plan(table)
    reports = write_reports(tmp_path, n)
    out = suite_shards("--cover", *reports[1:])
    assert out.returncode != 0
    for unit in ss.assign(table, n)[0]:
        assert "unit %s ran in no shard" % unit in out.stdout, out.stdout


def test_cover_fails_when_a_unit_runs_twice(tmp_path):
    ss = load_shards()
    table = ss.units()
    n = ss.plan(table)
    twice = ss.assign(table, n)[1][0]
    out = suite_shards("--cover", *write_reports(tmp_path, n, dup=twice))
    assert out.returncode != 0
    assert "unit %s ran twice" % twice in out.stdout, out.stdout


def test_cover_fails_when_a_units_count_differs_from_its_pin(tmp_path):
    ss = load_shards()
    n = ss.plan(ss.units())
    out = suite_shards("--cover", *write_reports(tmp_path, n, off="fsm"))
    assert out.returncode != 0
    assert "unit fsm ran" in out.stdout and "pinned to" in out.stdout, out.stdout


def test_cover_fails_when_a_shard_ran_other_than_its_slice(tmp_path):
    ss = load_shards()
    n = ss.plan(ss.units())
    reports = write_reports(tmp_path, n)
    first, second = (open(p).read() for p in reports[:2])
    open(reports[0], "w").write(first.replace("shard: 1/", "shard: 2/"))
    open(reports[1], "w").write(second.replace("shard: 2/", "shard: 1/"))
    out = suite_shards("--cover", *reports)
    assert out.returncode != 0
    assert "and the plan assigns it" in out.stdout, out.stdout


# A small suite over the suite's own machinery: the lines between its
# `units: begin` and `units: end` markers, and three units of fake checks.
FIXTURE_UNITS = [("alpha", 2), ("beta", 3), ("gamma", 1)]


def fixture_suite(tmp_path, pins=None, ran=None, base=None):
    text = open(SUITE, encoding="utf-8").read()
    for marker in ("# ── units: begin ──", "# ── units: end ──",
                   "# ── totals: begin ──", "# ── totals: end ──"):
        assert marker in text, "the suite has no unit machinery between its markers (%s)" % marker
    machinery = text[text.index("# ── units: begin ──"):text.index("# ── units: end ──")]
    totals = text[text.index("# ── totals: begin ──"):text.index("# ── totals: end ──")]
    pins = pins or dict(FIXTURE_UNITS)
    ran = ran or dict(FIXTURE_UNITS)
    scripts = tmp_path / "scripts"
    (scripts / "totals.d").mkdir(parents=True)
    shutil.copy(os.path.join(ROOT, "scripts", "suite_totals.py"), scripts / "suite_totals.py")
    (scripts / "totals.d" / "base.txt").write_text(
        base if base is not None else
        "mutations 0\n" + "".join("checks %s %d\n" % (u, pins[u]) for u, _ in FIXTURE_UNITS))
    body = ["#!/usr/bin/env bash", "set -uo pipefail",
            'SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"',
            totals,
            "SUITE_SHARDS=%r" % SHARDS,
            "FAILS=0; CHECKS=0",
            'ok()  { CHECKS=$((CHECKS+1)); echo "ok $1"; }',
            'bad() { CHECKS=$((CHECKS+1)); FAILS=$((FAILS+1)); echo "bad $1"; }',
            machinery]
    for k, (u, _) in enumerate(FIXTURE_UNITS):
        body.append(("" if k == 0 else "fi\n") + "if unit %s; then" % u)
        body += ['ok "%s-%d"' % (u, j) for j in range(ran[u])]
    body += ["fi", "settle_units", "exit $(( FAILS > 0 ))", ""]
    path = scripts / "verify_install.sh"
    path.write_text("\n".join(body))
    return path


def run_fixture(path, *argv):
    return subprocess.run(["bash", str(path), *argv], capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("n", [1, 2, 3])
def test_a_shard_runs_exactly_its_slice(tmp_path, n):
    ss = load_shards()
    suite = fixture_suite(tmp_path)
    slices = ss.assign(FIXTURE_UNITS, n)
    reports = []
    for i in range(1, n + 1):
        report = tmp_path / ("r%d.txt" % i)
        out = run_fixture(suite, "--shard", "%d/%d" % (i, n), "--report", str(report))
        assert out.returncode == 0, out.stdout + out.stderr
        ran = re.findall(r"^ok (\w+)-\d+$", out.stdout, re.M)
        assert list(dict.fromkeys(ran)) == slices[i - 1], (i, n, out.stdout)
        reports.append(str(report))
    out = suite_shards("--suite", str(suite), "--cover", *reports)
    assert out.returncode == 0, out.stdout


def test_with_no_flag_every_unit_runs_in_order(tmp_path):
    out = run_fixture(fixture_suite(tmp_path))
    assert out.returncode == 0, out.stdout + out.stderr
    ran = re.findall(r"^ok (\w+)-\d+$", out.stdout, re.M)
    assert list(dict.fromkeys(ran)) == [u for u, _ in FIXTURE_UNITS]


def test_a_unit_that_runs_other_than_its_pin_fails_its_shard(tmp_path):
    suite = fixture_suite(tmp_path, ran={"alpha": 2, "beta": 2, "gamma": 1})
    for argv in ((), ("--shard", "1/1")):
        out = run_fixture(suite, *argv)
        assert out.returncode != 0, out.stdout
        assert "bad unit beta ran 2 checks and is pinned to 3" in out.stdout, out.stdout


def test_a_table_the_reader_refuses_does_not_start(tmp_path):
    suite = fixture_suite(tmp_path, base="mutations 0\nchecks alpha 2\nchecks beta two\n")
    out = run_fixture(suite)
    assert out.returncode == 2, out.stdout + out.stderr
    assert "totals.d/base.txt:3" in out.stderr, out.stderr
    assert "ok alpha-0" not in out.stdout


# ── C3: each job finishes in under two thirds of its time limit ─────────────

def shard_job_limit():
    jobs = workflow()["jobs"]
    limits = {job.get("timeout-minutes") for _job, _run in suite_steps(jobs)
              for job in [jobs[_job]]}
    assert len(limits) == 1 and None not in limits, "the shard jobs carry no single time limit: %r" % limits
    return limits.pop()


# The target is held by measured time, here and below: a test file nobody has
# measured yet weighs a guess, which the plan names and never refuses (#246).
def test_every_planned_shard_fits_two_thirds_of_its_limit():
    ss = load_shards()
    table = ss.units()
    limit = shard_job_limit()
    weights = ss.unit_weights(table, guesses=False)
    n = ss.plan(table, weights)
    for i, load in enumerate(ss.loads(table, n, weights), 1):
        minutes = ss.estimate(load)
        assert minutes <= limit * 2 / 3, (
            "shard %d/%d: %d checks, about %.1f minutes with its preflight, against a %d-minute "
            "limit" % (i, n, load, minutes, limit))
        # Past the target only a unit that is alone: no number of shards makes it lighter (#275).
        assert minutes <= ss.SHARD_TARGET_MINUTES or len(ss.assign(table, n, weights)[i - 1]) == 1


def over_target(ss, table, n, weights):
    """The shards of more than one unit that N shards leave past the target."""
    return [s for s in ss.assign(table, n, weights)
            if len(s) > 1 and ss.estimate(sum(weights[u] for u in s)) > ss.SHARD_TARGET_MINUTES]


def test_the_plan_is_the_fewest_shards_that_fit():
    ss = load_shards()
    table = ss.units()
    weights = ss.unit_weights(table, guesses=False)
    n = ss.plan(table, weights)
    assert n == 1 or over_target(ss, table, n - 1, weights), (
        "a plan one shard shorter already fits: the plan is not asked of the suite")


def test_checks_added_grow_the_number_of_shards_not_their_time():
    ss = load_shards()
    table = ss.units()
    limit = shard_job_limit()
    first = last = ss.plan(table, ss.unit_weights(table, guesses=False))
    for extra in (100, 400, 1600, 6400):
        grown = table + [("added-%d" % k, 20) for k in range(extra // 20)]
        weights = ss.unit_weights(grown, guesses=False)
        m = ss.plan(grown, weights)
        assert m >= last, "%d checks more and fewer shards: %d, then %d" % (extra, last, m)
        assert not over_target(ss, grown, m, weights) and ss.SHARD_TARGET_MINUTES < limit * 2 / 3
        last = m
    assert last > first, "6400 checks more and the same shards: the time grew instead"


# ── C4: the required checks keep their names and follow the suite ───────────

REQUIRED = "suite (${{ matrix.os }}, python ${{ matrix.python }})"


def gate_jobs():
    jobs = workflow()["jobs"]
    gates = {k: j for k, j in jobs.items() if j.get("name") == REQUIRED}
    assert len(gates) == 1, "verify.yml has %d jobs named %r" % (len(gates), REQUIRED)
    return jobs, next(iter(gates.items()))


def test_the_required_checks_exist_over_the_same_matrix_and_never_name_n():
    jobs, (_key, gate) = gate_jobs()
    matrix = gate["strategy"]["matrix"]
    assert set(matrix) == {"os", "python"}, "the gate's matrix is not os × python: %r" % matrix
    for name in {job for job, _run in suite_steps(jobs)}:
        shard = jobs[name]["strategy"]["matrix"]
        assert matrix["os"] == shard["os"] and matrix["python"] == shard["python"], (
            "the gate and the shards run over different systems or Pythons")
    assert matrix["os"] == ["ubuntu-latest", "macos-latest"] and matrix["python"] == ["3.11", "3.12"]
    assert "shard" not in REQUIRED and "needs." not in str(gate.get("strategy"))


def test_the_gate_runs_always_and_needs_the_shards_and_the_prose():
    jobs, (_key, gate) = gate_jobs()
    assert str(gate.get("if", "")).replace(" ", "") == "always()", (
        "without always() a failed shard makes the required check SKIPPED, which reads as passed")
    needs = needs_of(gate)
    shard_jobs = {job for job, _run in suite_steps(jobs)}
    assert shard_jobs and shard_jobs <= set(needs), "the gate does not wait for the shards"
    assert "prose" in needs and "plan" in needs, needs
    assert "openspec" in needs, "the descriptions DAW writes could be no OpenSpec and merge (#212)"
    for step in gate["steps"]:
        assert not step.get("continue-on-error"), step
        assert "|| true" not in str(step.get("run", "")), step


def results_step(gate):
    for step in gate["steps"]:
        env = step.get("env") or {}
        if any("needs." in str(v) and ".result" in str(v) for v in env.values()):
            return step
    raise AssertionError("the gate never reads the results of the jobs it needs")


@pytest.mark.parametrize("failed", [None, "plan", "shard", "prose", "openspec"])
@pytest.mark.parametrize("how", ["failure", "cancelled", "skipped"])
def test_the_gate_is_red_unless_every_needed_job_succeeded(failed, how):
    _jobs, (_key, gate) = gate_jobs()
    step = results_step(gate)
    env = {}
    for var, expr in step["env"].items():
        job = re.search(r"needs\.([\w-]+)\.result", expr).group(1)
        env[var] = how if job == failed else "success"
    assert {re.search(r"needs\.([\w-]+)\.result", e).group(1) for e in step["env"].values()} >= set(
        needs_of(gate)), "the gate reads the result of only some of the jobs it needs"
    out = subprocess.run(["bash", "-euo", "pipefail", "-c", step["run"]], env=dict(os.environ, **env),
                         capture_output=True, text=True, timeout=30)
    assert (out.returncode == 0) == (failed is None), (failed, how, out.stdout)


def test_the_gate_adds_up_this_systems_reports_and_fails_with_the_cover():
    _jobs, (_key, gate) = gate_jobs()
    steps = gate["steps"]
    downloads = [s for s in steps if "download-artifact" in str(s.get("uses", ""))]
    assert downloads, "the gate never downloads the shards' reports"
    pattern = downloads[0]["with"]["pattern"]
    assert "${{ matrix.os }}" in pattern and "${{ matrix.python }}" in pattern, pattern
    import fnmatch
    for name in {job for job, _run in suite_steps(_jobs)}:
        uploads = [s["with"]["name"] for s in _jobs[name]["steps"]
                   if "upload-artifact" in str(s.get("uses", ""))]
        assert uploads and all(fnmatch.fnmatch(u, pattern) for u in uploads), (uploads, pattern)
    covers = [s for s in steps if "scripts/suite_shards.py --cover" in str(s.get("run", ""))]
    assert covers, "the gate never runs suite_shards.py --cover"
    assert steps.index(results_step(gate)) < steps.index(covers[0])
    # The step is the command, so its exit is the cover's.
    assert str(covers[0]["run"]).strip().startswith("python3 scripts/suite_shards.py --cover")


# ── What the first review found (#138) ──────────────────────────────────────

def test_every_action_the_workflow_uses_is_pinned_to_a_full_commit():
    """A tag can be moved to other code; a commit cannot. The shard job installs
    packages on two systems and decides the required check, so every `uses:` in
    `verify.yml` names a full commit SHA."""
    loose = [(name, s["uses"]) for name, job in workflow()["jobs"].items()
             for s in job.get("steps") or [] if "uses" in s
             and not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", str(s["uses"]))]
    assert not loose, "verify.yml uses actions not pinned to a commit: %r" % loose


def test_a_shard_rerun_overwrites_its_own_report():
    """A re-run of a failed shard uploads the same artifact name in the same run;
    without `overwrite` that upload fails, and the shard cannot go green."""
    jobs = workflow()["jobs"]
    for name in {job for job, _run in suite_steps(jobs)}:
        uploads = [s for s in jobs[name]["steps"] if "upload-artifact" in str(s.get("uses", ""))]
        assert uploads, name
        for up in uploads:
            assert (up.get("with") or {}).get("overwrite") is True, (name, up)


def test_a_plan_that_fails_fails_its_step(tmp_path):
    """The plan is piped into `tee`: the step has to fail with the plan, not
    with `tee`, or the shards read an empty plan from a green job."""
    plan = [s for s in workflow()["jobs"]["plan"]["steps"] if "suite_shards.py --plan" in str(s.get("run", ""))]
    assert plan, "the plan job never runs suite_shards.py --plan"
    run = str(plan[0]["run"]).replace("python3 scripts/suite_shards.py --plan", "false")
    # GitHub runs `run:` with `bash -e {0}` when no shell is named: no pipefail.
    shell = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c"] if plan[0].get("shell") == "bash" \
        else ["bash", "-e", "-c"]
    out = subprocess.run(shell + [run], env=dict(os.environ, GITHUB_OUTPUT=str(tmp_path / "out")),
                         capture_output=True, text=True, timeout=30)
    assert out.returncode != 0, "a failed plan leaves its step green"


# ── #173: the two slow checks run in parts, balanced by measured time ───────

def test_c2_a_macos_shard_is_planned_and_warned_under_ten_minutes():
    """The plan aims every shard at SHARD_TARGET_MINUTES by the minutes measured
    on macOS, the slowest system, and a unit past it has a shard of its own (#275); the gate warns past two thirds of the shard
    job's limit, which is ten minutes: a macOS shard over ten is named in the
    run, and the pull request links its `verify` run as the measurement."""
    ss = load_shards()
    limit = shard_job_limit()
    for name in ("JOB_LIMIT_MINUTES", "WARN_FRACTION", "unit_weights"):
        assert hasattr(ss, name), "suite_shards.py has no %s: shards are not weighed in minutes" % name
    assert ss.JOB_LIMIT_MINUTES == limit == 15
    assert limit * ss.WARN_FRACTION == 10
    table = ss.units()
    weights = ss.unit_weights(table, guesses=False)
    n = ss.plan(table, weights)
    worst = max(ss.estimate(x) for x in ss.loads(table, n, weights))
    assert not over_target(ss, table, n, weights) and worst <= 10 > ss.SHARD_TARGET_MINUTES, worst
    with open(os.path.join(ROOT, "scripts", "suite_costs.txt"), encoding="utf-8") as fh:
        head = fh.read()
    assert "macOS" in head, "the costs do not say they are for macOS"
    run = re.search(r"^run (\S+)$", head, re.M)
    assert run, "the costs do not say their run"
    # The run is a real `verify` run's URL, or the file says openly that it is
    # a seed not yet measured on macOS: no other word passes for a measurement.
    real = re.fullmatch(r"https://github\.com/DiluxOne/dilux-agentic-workflow/actions/runs/\d+(/attempts/\d+)?",
                        run.group(1))
    seed = run.group(1).startswith("seed:") and "A seed" in head and "Linux" in head
    assert real or seed, "run %r is neither a verify run's URL nor a declared seed" % run.group(1)
    jobs = workflow()["jobs"]
    gate = jobs["suite"]
    measure = [s for s in gate["steps"] if "suite_shards.py --measure" in str(s.get("run", ""))]
    assert measure, "the gate does not print what this run measured"
    assert "github.run_id" in str(measure[0].get("env", {}).get("RUN_URL", ""))


def totals_without(tmp_path, *issues):
    """suite_totals.py's output with the `totals.d/<issue>.txt` of ISSUES taken out."""
    scripts = tmp_path / ("-".join(map(str, issues))) / "scripts"
    shutil.copytree(os.path.join(ROOT, "scripts", "totals.d"), scripts / "totals.d")
    shutil.copy(os.path.join(ROOT, "scripts", "suite_totals.py"), scripts / "suite_totals.py")
    shutil.copy(os.path.join(ROOT, "scripts", "mutate.py"), scripts / "mutate.py")
    for issue in issues:
        declared = scripts / "totals.d" / ("%s.txt" % issue)
        assert declared.is_file(), "scripts/totals.d/%s.txt declares nothing" % issue
        os.remove(declared)
    out = subprocess.run([sys.executable, str(scripts / "suite_totals.py")], capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


def unit_pins(text):
    return {m.group(1): int(m.group(2)) for m in re.finditer(r"^unit (\S+) (\d+)", text, re.M)}


def test_c7_the_whole_run_reports_the_same_checks_or_173_declares_the_difference(tmp_path):
    # #275 retired the numbered parts of tests/ that #173 declared: both sides are without it.
    before, after = totals_without(tmp_path, 173, 275), totals_without(tmp_path, 275)
    total = lambda t: int(re.search(r"^checks (\d+)$", t, re.M).group(1))
    parts = ["tests-%d" % i for i in range(1, 5)] + ["guards-%d" % i for i in range(1, 4)]
    old, new = unit_pins(before), unit_pins(after)
    assert total(after) - total(before) == len(parts) - 2, (total(before), total(after))
    assert new["corrupt-state"] == old["corrupt-state"] - 1
    assert new["blocked-phase"] == old["blocked-phase"] - 1
    for uid in parts:
        assert uid not in old and new[uid] == 1, uid
    assert {u: p for u, p in new.items() if u not in parts and u not in (
        "corrupt-state", "blocked-phase")} == {u: p for u, p in old.items() if u not in (
            "corrupt-state", "blocked-phase")}
    declared = open(os.path.join(ROOT, "scripts", "totals.d", "173.txt"), encoding="utf-8").read()
    assert '"the fast layer over the enforcement core passes"' in declared
    assert "the suite's own guards against measuring nothing" in declared


def test_c7_the_whole_run_runs_every_part_of_both_checks():
    """With no --shard every unit runs: every part of tests/, as many as there are
    (#275), in one loop, and all three of the guards, each once, at its own boundary,
    and nothing else runs them."""
    text = open(SUITE, encoding="utf-8").read()
    assert re.findall(r"^if unit \"?tests.*$", text, re.M) == ['if unit "tests-$_part"; then']
    assert re.findall(r"^suite_tests .*$", text, re.M) == ['suite_tests "$_part/$TESTS_PARTS"']
    for i in range(1, 4):
        assert len(re.findall(r"^if unit guards-%d; then$" % i, text, re.M)) == 1
        assert len(re.findall(r"^suite_guards %d/3 && ok " % i, text, re.M)) == 1
    assert 'python3 -m pytest "$SELF/tests"' not in text, "tests/ still runs whole as well"
    assert text.count("<<'PYMETA'") == 1



# ── #194: the shards declare how many of them run at once ───────────────────
# The organisation's merge queue limits a run to a number of jobs at once (150
# here), and its script cannot count a matrix computed at run time unless the
# job declares `max-parallel`. 40: the last four green runs had 24 shards and
# at most 28 jobs at once, so nothing waits today and the suite has room.

SHARD_LIMIT = 40


def test_194_c1_the_shards_declare_how_many_run_at_once():
    strategy = workflow()["jobs"]["shard"]["strategy"]
    assert strategy.get("max-parallel") == SHARD_LIMIT, strategy


def test_194_c2_the_queue_trigger_the_jobs_and_their_matrices_stay():
    doc = workflow()
    on = doc.get("on", doc.get(True))  # YAML 1.1 reads a bare `on` as true
    assert "merge_group" in on, "verify.yml no longer runs in the merge queue: %r" % on
    jobs = doc["jobs"]
    assert sorted(jobs) == ["costs", "openspec", "plan", "prose", "shard", "suite"], sorted(jobs)
    systems = {"os": ["ubuntu-latest", "macos-latest"], "python": ["3.11", "3.12"]}
    for name in ("plan", "openspec", "costs"):
        assert "strategy" not in jobs[name], jobs[name].get("strategy")
    for name in ("prose", "suite"):
        assert jobs[name]["strategy"]["matrix"] == systems, (name, jobs[name]["strategy"])
    assert jobs["shard"]["strategy"]["matrix"] == dict(
        systems, shard="${{ fromJSON(needs.plan.outputs.suite-shards) }}"), jobs["shard"]["strategy"]


# The limit has its fault in mutate.py, and the C1 test goes red on a copy of
# the workflows where that fault is applied (#194, C3).
LIMIT_FAULTS = {
    "the suite shards stop declaring how many run at once, and the merge queue cannot count them":
        "test_194_c1_the_shards_declare_how_many_run_at_once",
}


@pytest.mark.parametrize("label", sorted(LIMIT_FAULTS))
def test_194_c3_the_limit_has_a_fault_the_test_catches(label, tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "mutate_194", os.path.join(ROOT, "scripts", "mutate.py"))
    mutate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate)
    faults = dict(mutate.MUTATIONS)
    assert label in faults, "scripts/mutate.py has no fault %r" % label
    copy = tmp_path / ".github" / "workflows"
    shutil.copytree(os.path.dirname(WORKFLOW), copy)
    assert faults[label](str(tmp_path)) is None, "the fault %r no longer applies" % label
    test = globals()[LIMIT_FAULTS[label]]
    test()  # the real workflow, before the swap: green
    monkeypatch.setattr(sys.modules[__name__], "WORKFLOW", str(copy / "verify.yml"))
    with pytest.raises(AssertionError):
        test()


# The section on CI says how many suite shards run at once and why, with the
# number the workflow holds (#194, C5).
def test_194_c5_the_docs_say_how_many_suite_shards_run_at_once_and_why():
    with open(os.path.join(ROOT, "docs", "DEVELOPMENT.md"), encoding="utf-8") as fh:
        text = fh.read()
    start = text.index("### 5. CI")
    end = text.find("\n### ", start + 1)
    section = " ".join(text[start:end if end != -1 else len(text)].split())
    words = "at most %d suite shards of `verify.yml` run at once" % SHARD_LIMIT
    assert words in section, "docs/DEVELOPMENT.md, section 5, does not say: %s" % words
    assert "merge queue" in section[section.index(words):], (
        "docs/DEVELOPMENT.md, section 5, does not say why: the merge queue counts them")
    assert workflow()["jobs"]["shard"]["strategy"]["max-parallel"] == SHARD_LIMIT


# The same section says which jobs the required checks wait for: every one the
# gate needs, so a job added to the gate is added there too (#212).
def test_212_the_docs_name_every_job_the_gate_needs():
    with open(os.path.join(ROOT, "docs", "DEVELOPMENT.md"), encoding="utf-8") as fh:
        text = " ".join(fh.read().split())
    said = re.search(r"are gates: `if: always\(\)`, red unless (.+?) succeeded", text)
    assert said, "docs/DEVELOPMENT.md does not say what the required checks need"
    _jobs, (_key, gate) = gate_jobs()
    missing = [job for job in needs_of(gate) if not re.search(r"\b%s\b" % job, said.group(1))]
    assert not missing, "docs/DEVELOPMENT.md leaves out what the gate needs: %s" % missing
