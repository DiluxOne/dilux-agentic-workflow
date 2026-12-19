"""The suite's two slow checks run in parts, balanced by measured time (#173).

`scripts/suite_shards.py` gave every check the same cost, so the pytest run of
`tests/` and the suite's own guards (one check each) fell whole into one shard
and took it to 10–15 minutes on macOS, against a limit of 15. Each now runs in
parts, units of their own (`tests-1` … `tests-4`, `guards-1` … `guards-3`),
whose items are computed (nobody lists a file), and the plan weighs every unit
by the minutes `scripts/suite_costs.txt` measured. `--cover` proves every test
file and every guard ran in exactly one part, and the gate warns, without
failing, of a shard past two thirds of its limit.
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
SUITE = os.path.join(SCRIPTS, "verify_install.sh")
SHARDS = os.path.join(SCRIPTS, "suite_shards.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "verify.yml")


def load_shards():
    sys.path.insert(0, SCRIPTS)
    try:
        import suite_shards
    finally:
        sys.path.pop(0)
    return suite_shards


def shards_cli(*argv, script=SHARDS, stdin=None, env=None):
    return subprocess.run([sys.executable, script, *argv], capture_output=True, text=True,
                          input=stdin, timeout=300, env=env)


FIXTURE_UNITS = [("alpha", 40), ("beta", 3), ("tests-1", 1), ("tests-2", 1),
                 ("guards-1", 1), ("guards-2", 1)]
FIXTURE_TESTS = ["tests/test_a.py", "tests/test_b.py", "tests/sub/test_c.py", "tests/d_test.py"]
FIXTURE_GUARDS = ["g-one", "g-two", "g-three"]


def fixture_tree(tmp_path, units=FIXTURE_UNITS, tests=FIXTURE_TESTS, costs=None,
                 guards=FIXTURE_GUARDS, guard_body=None):
    """A small tree: scripts/ with suite_shards.py and its totals, a suite with
    a unit boundary per unit and a heredoc of guards, and tests/."""
    scripts = tmp_path / "scripts"
    (scripts / "totals.d").mkdir(parents=True)
    for name in ("suite_shards.py", "suite_totals.py"):
        shutil.copy(os.path.join(SCRIPTS, name), scripts / name)
    (scripts / "totals.d" / "base.txt").write_text(
        "mutations 0\n" + "".join("checks %s %d\n" % u for u in units))
    heredoc = "import sys\nRAN = []\n" + "".join(
        "# ── guard: %s ──\n%s\n" % (g, (guard_body or {}).get(g, "RAN.append(%r)" % g))
        for g in guards)
    (scripts / "verify_install.sh").write_text(
        "".join("if unit %s; then\nfi\n" % u for u, _ in units)
        + "suite_guards() {\npython3 x <<'PYMETA'\n" + heredoc + "PYMETA\n}\n")
    for rel in tests:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_one():\n    assert True\n\n\ndef test_two():\n    assert True\n")
    if costs is not None:
        (scripts / "suite_costs.txt").write_text(costs)
    return scripts / "verify_install.sh", scripts / "suite_shards.py", heredoc


def full_reports(tmp_path, ss, table=None, suite=SUITE, drop_test=None, twice_test=None,
                 drop_guard=None, twice_guard=None, job_seconds=None, unit_seconds=None):
    """The reports of a complete run of the plan, one per shard, with what each
    part ran."""
    table = table or ss.units(suite)
    pins = dict(table)
    items = ss.part_items(table, suite)
    n = ss.plan(table, suite=suite)
    paths = []
    for i, shard in enumerate(ss.assign(table, n, suite=suite), 1):
        tests = [t for u in shard if u.startswith("tests-") for t in items[u] if t != drop_test]
        guards = [g for u in shard if u.startswith("guards-") for g in items[u] if g != drop_guard]
        if i == 1:
            tests += [twice_test] if twice_test and twice_test not in tests else []
            guards += [twice_guard] if twice_guard and twice_guard not in guards else []
        lines = ["shard: %d/%d" % (i, n),
                 "units ran: " + " ".join("%s=%d" % (u, pins[u]) for u in shard),
                 "unit seconds: " + " ".join("%s=%d" % (u, (unit_seconds or {}).get(u, 1))
                                             for u in shard)]
        if tests:
            lines.append("tests ran: " + " ".join("%s=1" % t for t in tests))
        if guards:
            lines.append("guards ran: " + " ".join("%s=0.1" % g for g in guards))
        if job_seconds and i in job_seconds:
            lines.append("job seconds: %d" % job_seconds[i])
        p = tmp_path / ("report-%d.txt" % i)
        p.write_text("\n".join(lines) + "\n")
        paths.append(str(p))
    return paths


def shard_job_limit():
    with open(WORKFLOW, encoding="utf-8") as fh:
        jobs = yaml.safe_load(fh)["jobs"]
    limits = {job.get("timeout-minutes") for job in jobs.values()
              for s in job.get("steps") or [] if "scripts/verify_install.sh" in str(s.get("run", ""))}
    assert len(limits) == 1 and None not in limits, limits
    return limits.pop()


# ── C1: no shard of main's suite is estimated over half the job's limit ─────

def test_c1_no_shard_is_estimated_over_half_the_jobs_limit():
    ss = load_shards()
    table = ss.units()
    weights = ss.unit_weights(table)
    n = ss.plan(table, weights)
    limit = shard_job_limit()
    for i, load in enumerate(ss.loads(table, n, weights), 1):
        assert ss.estimate(load) <= limit / 2, (
            "shard %d/%d is estimated at %.1f minutes with its preflight, over half of the "
            "%d-minute limit" % (i, n, ss.estimate(load), limit))
    assert ss.SHARD_TARGET_MINUTES <= limit / 2


def test_c1_the_costs_are_measured_and_say_which_run():
    ss = load_shards()
    costs = ss.read_costs()
    assert costs["run"], "scripts/suite_costs.txt does not name the run it was measured on"
    table = ss.units()
    measured = [u for u, _ in table if u in costs["unit"]]
    assert len(measured) > len(table) / 2, "most units of the suite carry no measured cost"
    assert set(costs["test"]) & set(ss.test_files()), "no test file of tests/ is measured"
    assert set(costs["guard"]) & set(ss.guard_names(open(SUITE, encoding="utf-8").read()))


def test_c1_a_unit_weighs_what_the_costs_file_measured(tmp_path):
    suite, _script, _ = fixture_tree(tmp_path, costs="run https://example.test/run/1\n"
                                     "unit alpha 3.25\nunit beta 0.10\n")
    ss = load_shards()
    weights = ss.unit_weights(FIXTURE_UNITS, str(suite))
    assert weights["alpha"] == 3.25 and weights["beta"] == 0.10, weights


def test_c1_a_part_weighs_the_sum_of_its_items(tmp_path):
    costs = ("run r\n" + "".join("test %s 1.5\n" % t for t in FIXTURE_TESTS)
             + "".join("guard %s 0.75\n" % g for g in FIXTURE_GUARDS))
    suite, _script, _ = fixture_tree(tmp_path, costs=costs)
    ss = load_shards()
    weights = ss.unit_weights(FIXTURE_UNITS, str(suite))
    assert weights["tests-1"] == weights["tests-2"] == 3.0, weights
    assert sorted([weights["guards-1"], weights["guards-2"]]) == [0.75, 1.5], weights


def test_c1_the_plan_balances_minutes_not_checks(tmp_path):
    # alpha owes 40 checks and is measured light; the parts owe one and weigh more.
    costs = ("run r\nunit alpha 0.2\nunit beta 0.1\n"
             + "".join("test %s 1.5\n" % t for t in FIXTURE_TESTS))
    suite, script, _ = fixture_tree(tmp_path, costs=costs)
    out = shards_cli("--suite", str(suite), "--plan", script=str(script))
    assert out.returncode == 0, out.stderr
    n = int(re.search(r"suite-count=(\d+)", out.stdout).group(1))
    # By checks the whole tree is 47 of them, a fraction of one shard.
    assert n >= 2, out.stdout
    slices = [shards_cli("--suite", str(suite), "--slice", "%d/%d" % (i, n),
                         script=str(script)).stdout.split() for i in range(1, n + 1)]
    assert not any({"tests-1", "tests-2"} <= set(s) for s in slices), slices


def test_c1_a_malformed_costs_line_is_refused(tmp_path):
    suite, script, _ = fixture_tree(tmp_path, costs="run r\nunit alpha lots\n")
    out = shards_cli("--suite", str(suite), "--plan", script=str(script))
    assert out.returncode != 0 and "suite_costs.txt:2" in (out.stdout + out.stderr)
