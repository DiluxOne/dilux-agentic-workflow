"""The suite's two slow checks run in parts, balanced by measured time (#173).

`scripts/suite_shards.py` gave every check the same cost, so the pytest run of
`tests/` and the suite's own guards (one check each) fell whole into one shard
and took it to 10–15 minutes on macOS, against a limit of 15. Each now runs in
parts, units of their own (`tests-1`, `tests-2`…, as many as the files need since #275,
and `guards-1` … `guards-3`), whose items are computed (nobody lists a file), and the plan weighs every unit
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


# What the parts and the costs are asked through; each test asserts it exists
# before it asks, so a tree without them fails on what it lacks.
API = ("read_costs", "unit_weights", "part_items", "test_files", "guard_names", "GUARD_MARK",
       "JOB_LIMIT_MINUTES", "WARN_FRACTION", "MINUTES_PER_CHECK", "SHARD_TARGET_MINUTES")


def load_shards():
    sys.path.insert(0, SCRIPTS)
    try:
        import suite_shards
    finally:
        sys.path.pop(0)
    missing = [name for name in API if not hasattr(suite_shards, name)]
    assert not missing, "scripts/suite_shards.py has no %s: the suite is not split by measured " \
        "time" % ", ".join(missing)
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

def test_c1_no_shard_of_several_units_is_estimated_over_half_the_jobs_limit():
    ss = load_shards()
    table = ss.units()
    # By measured time: a file nobody has measured yet weighs a guess (#246).
    weights = ss.unit_weights(table, guesses=False)
    n = ss.plan(table, weights)
    limit = shard_job_limit()
    shards = ss.assign(table, n, weights)
    for i, load in enumerate(ss.loads(table, n, weights), 1):
        # A unit alone may take more, up to the gate's warning (#275).
        most = limit / 2 if len(shards[i - 1]) > 1 else limit * ss.WARN_FRACTION
        assert ss.estimate(load) <= most, (
            "shard %d/%d is estimated at %.1f minutes with its preflight, over %.1f of the "
            "%d-minute limit" % (i, n, ss.estimate(load), most, limit))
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
    assert weights["alpha"] == 3250 and weights["beta"] == 100, weights


def test_c1_a_part_weighs_the_sum_of_its_items(tmp_path):
    costs = ("run r\n" + "".join("test %s 1.5\n" % t for t in FIXTURE_TESTS)
             + "".join("guard %s 0.75\n" % g for g in FIXTURE_GUARDS))
    suite, _script, _ = fixture_tree(tmp_path, costs=costs)
    ss = load_shards()
    weights = ss.unit_weights(FIXTURE_UNITS, str(suite))
    assert weights["tests-1"] == weights["tests-2"] == 3000, weights
    assert sorted([weights["guards-1"], weights["guards-2"]]) == [750, 1500], weights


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


def test_c1_every_weight_is_an_int_so_every_python_plans_the_same(tmp_path):
    """0.1 + 0.2 + 0.3 is 0.6000000000000001 added left to right, as `sum()`
    does on Python 3.11, and 0.6 with the compensation 3.12's `sum()` adds: a
    part of those three files and a unit measured at 0.6 tie on one Python and
    not on the other, and the shards split differently. In thousandths they
    are 600 and 600 on every Python, and the tie goes to the suite's order."""
    tests = ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]
    units = [("alpha", 1), ("tests-1", 1), ("beta", 1)]
    costs = ("run r\nunit alpha 0.6\nunit beta 0.6\ntest tests/test_a.py 0.1\n"
             "test tests/test_b.py 0.2\ntest tests/test_c.py 0.3\n")
    suite, _script, _ = fixture_tree(tmp_path, units=units, tests=tests, costs=costs, guards=[])
    ss = load_shards()
    weights = ss.unit_weights(units, str(suite))
    for uid, w in weights.items():
        assert type(w) is int, "unit %s weighs %r, not a whole number of thousandths" % (uid, w)
    assert weights == {"alpha": 600, "tests-1": 600, "beta": 600}, weights
    assert ss.assign(units, 2, weights) == [["alpha", "beta"], ["tests-1"]]
    assert all(type(x) is int for x in ss.loads(units, 2, weights))


def test_c1_a_malformed_costs_line_is_refused(tmp_path):
    suite, script, _ = fixture_tree(tmp_path, costs="run r\nunit alpha lots\n")
    out = shards_cli("--suite", str(suite), "--plan", script=str(script))
    assert out.returncode != 0 and "suite_costs.txt:2" in (out.stdout + out.stderr)


# ── C3: a test file or a guard that ran in no part, or in two, fails --cover ─

def cover(paths, suite=SUITE, script=SHARDS):
    return shards_cli("--suite", str(suite), "--cover", *paths, script=str(script))


def test_c3_cover_passes_on_a_complete_run(tmp_path):
    out = cover(full_reports(tmp_path, load_shards()))
    assert out.returncode == 0, out.stdout + out.stderr


def in_suite_order(paths, extra=None):
    """The reports with each shard's units in the order the suite runs them,
    where the parts of tests/ and of the guards sit in the middle, not last as
    in the plan; `extra` {report index: unit} adds a unit to that report."""
    text = open(SUITE, encoding="utf-8").read()

    def where(uid):
        m = re.search(r"^if unit %s;" % re.escape(uid), text, re.M)
        return m.start() if m else len(text)
    for k, path in enumerate(paths):
        lines = open(path, encoding="utf-8").read().splitlines()
        for j, line in enumerate(lines):
            key, _, value = line.partition(": ")
            if key in ("units ran", "unit seconds"):
                items = value.split()
                ordered = sorted(items, key=lambda it: where(it.split("=")[0]))
                if extra and k in extra and key == "units ran":
                    ordered.append(next(it for it in items if it.startswith(extra[k] + "=")))
                lines[j] = "%s: %s" % (key, " ".join(ordered))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


def test_c3_cover_passes_when_a_shard_ran_its_units_in_the_suites_order(tmp_path):
    ss = load_shards()
    paths = full_reports(tmp_path, ss)
    in_suite_order(paths)
    # Whichever split the costs give today, one shard's units run in another order than the
    # plan's: the ones of the first that has several, turned round.
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        ran = lines[1].split(": ")[1].split()
        if lines[1].startswith("units ran: ") and len(ran) > 1:
            lines[1] = "units ran: " + " ".join(reversed(ran))
            break
    else:
        raise AssertionError("no shard runs more than one unit")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    out = cover(paths)
    assert out.returncode == 0, out.stdout + out.stderr


def test_c3_cover_in_any_order_still_refuses_a_unit_run_twice_or_missing(tmp_path):
    ss = load_shards()
    table = ss.units()
    first = ss.assign(table, ss.plan(table))[0]
    paths = full_reports(tmp_path, ss)
    in_suite_order(paths, extra={0: first[0]})
    out = cover(paths)
    assert out.returncode != 0
    assert re.search(r"shard 1/\d+ ran .*, and the plan assigns it", out.stdout), out.stdout
    missing = tmp_path / "missing"
    missing.mkdir()
    paths = full_reports(missing, ss)
    with open(paths[0], encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    lines = [" ".join(w for w in ln.split() if not w.startswith(first[-1] + "="))
             if ln.startswith("units ran:") else ln for ln in lines]
    with open(paths[0], "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    in_suite_order(paths)
    out = cover(paths)
    assert out.returncode != 0
    assert "unit %s ran in no shard" % first[-1] in out.stdout, out.stdout


def test_c3_a_test_file_that_ran_in_no_part_fails_naming_it(tmp_path):
    ss = load_shards()
    victim = ss.test_files()[-1]
    out = cover(full_reports(tmp_path, ss, drop_test=victim))
    assert out.returncode != 0
    assert "test file %s ran in no part" % victim in out.stdout, out.stdout


def test_c3_a_test_file_that_ran_in_two_parts_fails_naming_it(tmp_path):
    ss = load_shards()
    table = ss.units()
    items = ss.part_items(table)
    first = ss.assign(table, ss.plan(table))[0]
    victim = next(t for u, ts in items.items() if u.startswith("tests-") and u not in first
                  for t in ts)
    out = cover(full_reports(tmp_path, ss, twice_test=victim))
    assert out.returncode != 0
    assert re.search(r"test file %s ran in 2 parts" % re.escape(victim), out.stdout), out.stdout


def test_c3_a_guard_that_ran_in_no_part_fails_naming_it(tmp_path):
    ss = load_shards()
    victim = ss.guard_names(open(SUITE, encoding="utf-8").read())[0]
    out = cover(full_reports(tmp_path, ss, drop_guard=victim))
    assert out.returncode != 0
    assert "guard %s ran in no part" % victim in out.stdout, out.stdout


def test_c3_a_guard_that_ran_in_two_parts_fails_naming_it(tmp_path):
    ss = load_shards()
    table = ss.units()
    items = ss.part_items(table)
    first = ss.assign(table, ss.plan(table))[0]
    victim = next(g for u, gs in items.items() if u.startswith("guards-") and u not in first
                  for g in gs)
    out = cover(full_reports(tmp_path, ss, twice_guard=victim))
    assert out.returncode != 0
    assert "guard %s ran in 2 parts" % victim in out.stdout, out.stdout


def test_c3_a_test_file_the_tree_does_not_have_fails(tmp_path):
    paths = full_reports(tmp_path, load_shards())
    with open(paths[0], "a") as fh:
        fh.write("tests ran: tests/test_ghost.py=3\n")
    out = cover(paths)
    assert out.returncode != 0 and "tests/test_ghost.py ran, and the tree has no such" in out.stdout


def test_c3_a_part_runs_every_guard_once_across_its_parts(tmp_path):
    suite, script, heredoc = fixture_tree(tmp_path)
    ran = []
    for i in (1, 2):
        record = tmp_path / ("guards-%d.txt" % i)
        out = shards_cli("--suite", str(suite), "--guards", "%d/2" % i, "--record", str(record),
                         "--", "arg", script=str(script), stdin=heredoc)
        assert out.returncode == 0, out.stdout + out.stderr
        line = record.read_text().strip()
        assert line.startswith("guards ran: "), line
        ran += [item.split("=")[0] for item in line[len("guards ran: "):].split()]
    assert sorted(ran) == sorted(FIXTURE_GUARDS), ran


def test_c3_a_guard_that_fails_fails_its_part(tmp_path):
    body = {"g-two": "assert sys.argv[1] == 'right', 'the guard measured nothing'"}
    suite, script, heredoc = fixture_tree(tmp_path, guard_body=body)
    outs = [shards_cli("--suite", str(suite), "--guards", "%d/2" % i, "--", "wrong",
                       script=str(script), stdin=heredoc) for i in (1, 2)]
    assert sorted(o.returncode != 0 for o in outs) == [False, True]
    assert any("the guard measured nothing" in o.stdout + o.stderr for o in outs)


def test_c3_the_suites_guards_are_marked_and_split_without_losing_a_line():
    text = open(SUITE, encoding="utf-8").read()
    m = re.search(r"<<'PYMETA'\n(.*?)\nPYMETA\n", text, re.S)
    assert m, "the suite's guards are gone"
    ss = load_shards()
    names = ss.guard_names(m.group(1))
    assert len(names) >= 3, names
    pieces = ss.GUARD_MARK.split(m.group(1))
    # The parts are the heredoc's own text: nothing between two markers is lost.
    assert "".join([pieces[0]] + pieces[2::2]) == ss.GUARD_MARK.sub("", m.group(1))
    assert len(pieces[2::2]) == len(names) and all(b.strip() for b in pieces[2::2])
    units = [u for u, _ in ss.units()]
    assert [u for u in units if u.startswith("guards-")] == ["guards-1", "guards-2", "guards-3"]
    for i in (1, 2, 3):
        assert re.search(r"^if unit guards-%d; then\n(?:.*\n)*?suite_guards %d/3 && ok " % (i, i),
                         text, re.M), "unit guards-%d does not run its part" % i


def test_c3_a_test_part_fails_on_a_failing_test_and_names_it(tmp_path):
    suite, script, _ = fixture_tree(tmp_path)
    (tmp_path / "tests" / "test_b.py").write_text("def test_broken():\n    assert 1 == 2\n")
    record = tmp_path / "rec.txt"
    outs = {i: shards_cli("--suite", str(suite), "--run-tests", "%d/2" % i, "--record",
                          str(record), script=str(script)) for i in (1, 2)}
    failed = [i for i, o in outs.items() if o.returncode != 0]
    assert len(failed) == 1, {i: o.stdout for i, o in outs.items()}
    assert "FAILED tests/test_b.py::test_broken" in outs[failed[0]].stdout
    text = record.read_text()
    ran = dict(i.split("=") for line in text.splitlines() if line.startswith("tests ran: ")
               for i in line.split()[2:])
    assert sorted(ran) == sorted(FIXTURE_TESTS), text
    assert ran["tests/test_b.py"] == "0" and ran["tests/test_a.py"] == "2", text
    assert "test seconds: " in text


def test_c3_a_test_part_with_a_file_that_runs_no_test_fails(tmp_path):
    suite, script, _ = fixture_tree(tmp_path)
    (tmp_path / "tests" / "test_a.py").write_text("X = 1\n")
    outs = [shards_cli("--suite", str(suite), "--run-tests", "%d/2" % i, script=str(script))
            for i in (1, 2)]
    assert sum(o.returncode != 0 for o in outs) == 1
    assert any("tests/test_a.py ran no test" in o.stdout for o in outs)


MODULE_SKIP = ("import pytest\n"
               "pytest.skip('no checkout of the tool', allow_module_level=True)\n\n\n"
               "def test_never():\n    assert False\n")


def test_c3_a_file_that_skips_at_module_level_passes_its_part(tmp_path):
    """A file that skips at module level where its tool is missing
    (tests/test_manifests_agree.py without DiluxOne/.github, as in CI's shards)
    reported its skip: the part passes, as the one pytest run did."""
    suite, script, _ = fixture_tree(tmp_path)
    (tmp_path / "tests" / "test_a.py").write_text(MODULE_SKIP)
    record = tmp_path / "rec.txt"
    outs = [shards_cli("--suite", str(suite), "--run-tests", "%d/2" % i, "--record",
                       str(record), script=str(script)) for i in (1, 2)]
    for o in outs:
        assert o.returncode == 0, o.stdout + o.stderr
        assert "ran no test" not in o.stdout, o.stdout
    ran = dict(i.split("=") for line in record.read_text().splitlines()
               if line.startswith("tests ran: ") for i in line.split()[2:])
    assert ran["tests/test_a.py"] == "1", ran


def test_c3_a_part_whose_every_file_skips_at_module_level_passes(tmp_path):
    """pytest exits 5 when it collected no test; a part whose files all
    skipped at module level is no part that ran nothing."""
    suite, script, _ = fixture_tree(tmp_path)
    for rel in FIXTURE_TESTS:
        (tmp_path / rel).write_text(MODULE_SKIP)
    outs = [shards_cli("--suite", str(suite), "--run-tests", "%d/2" % i, script=str(script))
            for i in (1, 2)]
    for o in outs:
        assert o.returncode == 0, o.stdout + o.stderr


def test_c3_a_part_whose_junit_file_is_cut_short_fails_with_pytests_output(tmp_path):
    """A JUnit file cut short (a killed or crashed pytest) is no report of what
    ran: the part fails naming it, after printing what pytest said, never with
    a traceback of the XML parser."""
    suite, script, _ = fixture_tree(tmp_path)
    (tmp_path / "tests" / "conftest.py").write_text(
        "def pytest_unconfigure(config):\n"
        "    path = getattr(config.option, 'xmlpath', None)\n"
        "    if path:\n"
        "        open(path, 'w').write('<testsuite><testcase')\n"
        "    print('PYTEST-SAID-THIS')\n")
    outs = [shards_cli("--suite", str(suite), "--run-tests", "%d/2" % i, script=str(script))
            for i in (1, 2)]
    for o in outs:
        assert o.returncode == 1, o.stdout + o.stderr
        assert "Traceback" not in o.stderr, o.stderr
        assert "PYTEST-SAID-THIS" in o.stdout, o.stdout
        assert "JUnit" in o.stdout, o.stdout


# ── C4: a new test file is in one part, with no list edited by hand ─────────

def parts_cli(suite, script, p):
    return [shards_cli("--suite", str(suite), "--tests", "%d/%d" % (i, p),
                       script=str(script)).stdout.split() for i in range(1, p + 1)]


def test_c4_every_test_file_of_the_tree_is_in_exactly_one_part():
    ss = load_shards()
    parts = parts_cli(SUITE, SHARDS, 4)
    flat = [f for part in parts for f in part]
    assert sorted(flat) == ss.test_files(), "the parts drop or repeat a test file"
    assert len(flat) == len(set(flat))
    assert all(parts), "a part of tests/ holds no file"
    found = sorted(os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/")
                   for d, _dirs, files in os.walk(os.path.join(ROOT, "tests"))
                   if "__pycache__" not in d
                   for f in files if re.fullmatch(r"test_.*\.py|.*_test\.py", f))
    assert flat and sorted(flat) == found


def test_c4_a_new_test_file_lands_in_one_part_by_itself(tmp_path):
    suite, script, _ = fixture_tree(tmp_path)
    before = parts_cli(suite, script, 2)
    new = tmp_path / "tests" / "deeper" / "test_new.py"
    new.parent.mkdir(parents=True)
    new.write_text("def test_it():\n    assert True\n")
    after = parts_cli(suite, script, 2)
    holding = [p for p in after if "tests/deeper/test_new.py" in p]
    assert len(holding) == 1, after
    assert sorted(f for p in after for f in p) == sorted(
        [f for p in before for f in p] + ["tests/deeper/test_new.py"])
    assert "test_new" not in suite.read_text()


def test_c4_the_suite_lists_no_test_file():
    text = open(SUITE, encoding="utf-8").read()
    assert "# ── parts: begin ──" in text and "# ── parts: end ──" in text, "the suite has no parts"
    block = text[text.index("# ── parts: begin ──"):text.index("# ── parts: end ──")]
    assert "--run-tests" in block
    assert not re.search(r"tests/test_\w+\.py", block), "the parts list test files by hand"


def test_c4_a_test_file_whose_name_could_carry_a_command_is_refused(tmp_path):
    suite, script, _ = fixture_tree(tmp_path, tests=FIXTURE_TESTS + ["tests/test_x::y.py"])
    out = shards_cli("--suite", str(suite), "--tests", "1/2", script=str(script))
    assert out.returncode != 0 and "test_x::y.py" in out.stdout + out.stderr


# ── C5: a unit with no measured cost takes the estimate, and is named ───────

def test_c5_an_unmeasured_unit_takes_the_estimate_and_is_named(tmp_path):
    suite, script, _ = fixture_tree(tmp_path, costs="run r\nunit beta 1.0\n")
    out = shards_cli("--suite", str(suite), "--plan", script=str(script))
    assert out.returncode == 0, out.stderr
    assert "unit alpha has no measured cost" in out.stderr, out.stderr
    assert "unit beta" not in out.stderr
    # stdout is $GITHUB_OUTPUT: the three lines and nothing else.
    assert [ln.split("=")[0] for ln in out.stdout.split()] == ["suite-shards", "suite-count",
                                                                "suite-costs-key"]
    ss = load_shards()
    w = ss.unit_weights(FIXTURE_UNITS, str(suite))
    assert w["alpha"] == 40 * ss.MILLI_PER_CHECK, w


def test_c5_the_estimate_is_never_lower_than_what_the_checks_cost_today(tmp_path):
    suite, _script, _ = fixture_tree(tmp_path, costs="run r\n" + "".join(
        "test %s 0.0\n" % t for t in FIXTURE_TESTS))
    ss = load_shards()
    w = ss.unit_weights(FIXTURE_UNITS, str(suite))
    for uid, pin in FIXTURE_UNITS:
        assert w[uid] >= pin * ss.MILLI_PER_CHECK, (uid, w[uid])
    assert ss.MINUTES_PER_CHECK == 1.5 / 100 and ss.MILLI_PER_CHECK == 15


def test_c5_an_unmeasured_test_file_or_guard_is_named_and_takes_the_largest_of_its_kind(tmp_path):
    suite, script, _ = fixture_tree(tmp_path, costs="run r\ntest tests/test_a.py 2.0\n"
                                    "test tests/test_b.py 0.5\n")
    out = shards_cli("--suite", str(suite), "--slice", "1/1", script=str(script))
    assert out.returncode == 0, out.stderr
    assert "test tests/d_test.py has no measured cost: it takes 2.00 minutes" in out.stderr
    assert "guard g-one has no measured cost: it takes 0.50 minutes" in out.stderr
    assert "tests/test_a.py" not in out.stderr


# ── #246: a guess may add shards, and never refuses the plan ────────────────

# Two parts of tests/ measured at 3.0 minutes each, of the 3.5 a shard has room for.
MEASURED_246 = "run r\nunit alpha 0.2\nunit beta 0.1\n" + "".join(
    "test %s 1.5\n" % t for t in FIXTURE_TESTS)


def plan_246(tmp_path, costs, **tree):
    suite, script, _ = fixture_tree(tmp_path, costs=costs, **tree)
    return suite, script, shards_cli("--suite", str(suite), "--plan", script=str(script))


def test_246_files_with_no_measured_cost_do_not_stop_the_plan_and_are_named(tmp_path):
    new = ["tests/test_new_%d.py" % i for i in range(8)]
    suite, script, out = plan_246(tmp_path, MEASURED_246, tests=FIXTURE_TESTS + new)
    assert out.returncode == 0, out.stderr
    assert [ln.split("=")[0] for ln in out.stdout.split()] == ["suite-shards", "suite-count",
                                                                "suite-costs-key"]
    for name in new:
        assert "test %s has no measured cost" % name in out.stderr, out.stderr
    # Twelve files at 1.5 minutes: 9.0 in each part, 2.5 of preflight on top, past the ten
    # a unit alone may take by measure.
    for uid, minutes in (("tests-1", "11.5"), ("tests-2", "11.5")):
        assert "unit %s is planned at %s minutes" % (uid, minutes) in out.stderr, out.stderr
    assert "unit guards-1 is planned" not in out.stderr, out.stderr
    # What only a guess puts over the target has a shard of its own.
    n = int(re.search(r"suite-count=(\d+)", out.stdout).group(1))
    slices = [shards_cli("--suite", str(suite), "--slice", "%d/%d" % (i, n),
                         script=str(script)).stdout.split() for i in range(1, n + 1)]
    assert ["tests-1"] in slices and ["tests-2"] in slices, slices


def test_246_a_plan_within_the_target_names_no_unit_over_it(tmp_path):
    _suite, _script, out = plan_246(tmp_path, MEASURED_246)
    assert out.returncode == 0, out.stderr
    assert "is planned at" not in out.stderr, out.stderr


# Since #275 what was measured is refused past ten minutes with its preflight, and no
# longer past the target of six: between the two it has a shard of its own.

def test_246_a_part_past_ten_minutes_by_measure_is_still_refused(tmp_path):
    # test_a.py fills a part by itself; the three files of the other add up to 1.5 minutes.
    costs = MEASURED_246.replace(" 1.5\n", " 0.5\n").replace("test_a.py 0.5", "test_a.py 7.6")
    _suite, _script, out = plan_246(tmp_path, costs)
    assert out.returncode != 0 and "suite-count" not in out.stdout, out.stdout
    assert re.search(r"unit tests-\d alone takes 7\.6 minutes, and 10\.1 with its preflight\. "
                     r"Split the unit", out.stderr), out.stderr


def test_246_a_unit_past_ten_minutes_by_its_checks_estimate_is_still_refused(tmp_path):
    units = [("huge", 501)] + FIXTURE_UNITS
    _suite, _script, out = plan_246(tmp_path, MEASURED_246, units=units)
    assert out.returncode != 0 and "suite-count" not in out.stdout, out.stdout
    assert "unit huge alone takes 7.5 minutes" in out.stderr, out.stderr


def shards_of(suite, script, out, *costs):
    n = int(re.search(r"suite-count=(\d+)", out.stdout).group(1))
    return [shards_cli("--suite", str(suite), "--slice", "%d/%d" % (i, n), *costs,
                       script=str(script)).stdout.split() for i in range(1, n + 1)]


@pytest.mark.parametrize("minutes", ["3.51", "7.50"])
def test_275_a_unit_between_the_target_and_ten_minutes_has_a_shard_of_its_own(tmp_path, minutes):
    costs = MEASURED_246.replace("alpha 0.2", "alpha " + minutes).replace("beta 0.1", "beta 3.4")
    suite, script, out = plan_246(tmp_path, costs)
    assert out.returncode == 0, out.stderr
    shards = shards_of(suite, script, out)
    assert ["alpha"] in shards, shards
    # Alone is what lets one past the target: two units together still have to fit it.
    ss = load_shards()
    weights = ss.unit_weights(FIXTURE_UNITS, str(suite))
    assert all(ss.fits(sum(weights[u] for u in s)) for s in shards if len(s) > 1), shards
    assert re.search(r"unit alpha is planned at \d+\.\d minutes with its preflight, over the "
                     r"6-minute target: it has a shard of its own", out.stderr), out.stderr


def test_275_ten_minutes_is_two_thirds_of_the_shard_jobs_limit():
    ss = load_shards()
    assert ss.ALONE_LIMIT_MINUTES == shard_job_limit() * ss.WARN_FRACTION == 10


def test_275_the_figures_of_the_lost_run_are_planned_apart_and_under_ten_minutes():
    """What #275 measured on macOS, in minutes: 51.8 for the files the list put at 26.6,
    and these three. Planned by the list, the first two shared a shard that never ended."""
    measured = {"tests/test_ask_guards.py": 6.01, "tests/test_parallel_blocks.py": 4.62,
                "tests/test_specs_merge.py": 4.37}
    ss = load_shards()
    costs = ss.read_costs()
    for name in costs["test"]:
        costs["test"][name] = ss.milli(0.5)
    costs["test"].update({name: ss.milli(minutes) for name, minutes in measured.items()})
    table = ss.units(costs=costs)
    weights, items = ss.unit_weights(table, costs=costs), ss.part_items(table, costs=costs)
    n = ss.plan(table, weights, measured=ss.unit_weights(table, guesses=False, costs=costs))
    of = {f: i for i, s in enumerate(ss.assign(table, n, weights))
          for u in s if u.startswith("tests-") for f in items[u]}
    assert len({of[name] for name in measured}) == 3, {name: of[name] for name in measured}
    assert max(ss.estimate(load) for load in ss.loads(table, n, weights)) <= 10


def test_275_c5_the_trees_own_list_is_measured_and_plans_every_shard_under_ten_minutes():
    """The committed `suite_costs.txt`, whatever a cache holds: written by `--measure` from a
    `verify` run and no longer a seed, it plans the real tree with no shard over ten minutes,
    the guesses for what it has not measured included, and the two heaviest files apart."""
    ss = load_shards()
    costs = ss.read_costs()
    assert re.fullmatch(r"https://github\.com/DiluxOne/dilux-agentic-workflow/actions/runs/\d+",
                        costs["run"] or ""), "the tree's list was not measured by a run: %s" % costs["run"]
    out = shards_cli("--plan")
    assert out.returncode == 0, out.stderr
    assert "planned with scripts/suite_costs.txt (%s)" % costs["run"] in out.stderr, out.stderr
    n = int(re.search(r"^suite-count=(\d+)$", out.stdout, re.M).group(1))
    table = ss.units()
    weights, items = ss.unit_weights(table), ss.part_items(table)
    shards = ss.assign(table, n, weights)
    minutes = {" ".join(s): ss.estimate(sum(weights[u] for u in s)) for s in shards}
    assert not {s: m for s, m in minutes.items() if m > 10}, minutes
    of = {f: i for i, s in enumerate(shards) for u in s if u.startswith("tests-") for f in items[u]}
    assert sorted(of) == ss.test_files()
    assert of["tests/test_ask_guards.py"] != of["tests/test_parallel_blocks.py"], shards


# ── #275: how many parts tests/ runs in follows from what its files cost ────

UNITS_275 = [("alpha", 40), ("tests", 1), ("guards-1", 1)]


def tree_275(tmp_path, costs, tests=FIXTURE_TESTS):
    return fixture_tree(tmp_path, units=UNITS_275, tests=tests, costs=costs)


def costs_275(**minutes):
    """Each file at 0.50 minutes, or at what MINUTES says of the letter in its name."""
    letters = {"tests/test_a.py": "a", "tests/test_b.py": "b", "tests/sub/test_c.py": "c",
               "tests/d_test.py": "d"}
    return "run r\nunit alpha 0.20\nguard g-one 0.10\n" + "".join(
        "test %s %.2f\n" % (t, minutes.get(x, 0.5)) for t, x in letters.items())


def parts_275(tmp_path, costs):
    suite, _script, _ = tree_275(tmp_path, costs)
    ss = load_shards()
    table = ss.units(str(suite))
    assert dict(table)["alpha"] == 40 and "tests" not in dict(table), table
    items = ss.part_items(table, str(suite))
    return [items[u] for u, pin in table if u.startswith("tests-") and pin == 1]


def test_275_c6_the_parts_grow_with_a_files_cost_and_nobody_edits_a_number(tmp_path):
    seen = []
    for k, a in enumerate((0.5, 2.1, 3.4, 6.0)):
        parts = parts_275(tmp_path / str(k), costs_275(a=a, b=1.5))
        assert sorted(f for p in parts for f in p) == sorted(FIXTURE_TESTS), parts
        seen.append(len(parts))
    # 3.0 minutes fit one part; 4.6 and 5.9 take two; and a file past the target is alone.
    assert seen == [1, 2, 2, 2], seen
    assert ["tests/test_a.py"] in parts, parts


def test_275_c6_they_are_the_fewest_that_fit_or_hold_a_single_file(tmp_path):
    parts = parts_275(tmp_path, costs_275(a=4.0, b=4.0, c=4.0, d=4.0))
    assert sorted(map(len, parts)) == [1, 1, 1, 1], parts


def test_275_c6_the_trees_own_number_of_parts_follows_from_its_costs(tmp_path):
    """The real tree, where one measured file grows until its part is past the target."""
    ss = load_shards()
    costs = ss.read_costs()
    before = [u for u, _ in ss.units(costs=costs) if u.startswith("tests-")]
    for name in sorted(costs["test"], key=costs["test"].get)[:3]:
        costs["test"][name] = ss.milli(7)
    after = [u for u, _ in ss.units(costs=costs) if u.startswith("tests-")]
    assert len(after) > len(before), (before, after)
    for path in (SUITE, WORKFLOW):
        text = open(path, encoding="utf-8").read()
        assert not re.search(r"^[^#\n]*(tests-\d|suite_tests \d)", text, re.M), path


def test_275_c6_the_suite_runs_as_many_parts_as_the_costs_ask(tmp_path):
    """`--parts` is what `verify_install.sh` asks; tests/test_costs_kept.py runs its loop."""
    suite, script, _ = tree_275(tmp_path, costs_275(a=3.0, b=3.0, c=3.0))
    out = shards_cli("--suite", str(suite), "--parts", script=str(script))
    assert out.stdout.strip() == "3" and out.returncode == 0, out.stdout + out.stderr


# ── C6: a shard past two thirds of its limit is named, and nothing fails ────

def test_c6_the_limit_is_the_shard_jobs_own():
    assert load_shards().JOB_LIMIT_MINUTES == shard_job_limit()


def test_c6_a_slow_shard_is_named_with_its_slowest_unit_and_the_run_passes(tmp_path):
    ss = load_shards()
    table = ss.units()
    first = ss.assign(table, ss.plan(table))[0]
    slow = first[-1]
    limit = ss.JOB_LIMIT_MINUTES * 60
    paths = full_reports(tmp_path, ss, job_seconds={1: int(limit * 2 / 3) + 1, 2: int(limit * 2 / 3)},
                         unit_seconds={slow: 400})
    out = cover(paths)
    assert out.returncode == 0, out.stdout
    warnings = [ln for ln in out.stdout.splitlines() if ln.startswith("::warning::")]
    assert len(warnings) == 1, out.stdout
    n = len(paths)
    assert "shard 1/%d took 10m01s" % n in warnings[0], warnings
    assert "slowest unit is %s (6m40s)" % slow in warnings[0], warnings


def test_c6_a_whole_run_is_not_a_shard_and_is_not_warned_of(tmp_path):
    ss = load_shards()
    paths = full_reports(tmp_path, ss)
    whole = tmp_path / "whole.txt"
    whole.write_text("shard: whole\nunits ran: " + " ".join(
        "%s=%d" % u for u in ss.units()) + "\n" + "".join(
        ln for p in paths for ln in open(p) if ln.startswith(("tests ran", "guards ran")))
        + "job seconds: 900\n")
    out = cover([str(whole)])
    assert out.returncode == 0, out.stdout
    assert "::warning::" not in out.stdout


def test_c6_a_slow_shard_does_not_hide_a_real_failure(tmp_path):
    ss = load_shards()
    paths = full_reports(tmp_path, ss, job_seconds={1: 800}, drop_guard=ss.guard_names(
        open(SUITE, encoding="utf-8").read())[0])
    out = cover(paths)
    assert out.returncode != 0 and "::warning::" in out.stdout


def test_c6_the_report_carries_the_jobs_seconds_and_each_units():
    text = open(SUITE, encoding="utf-8").read()
    machinery = text[text.index("# ── units: begin ──"):text.index("# ── units: end ──")]
    assert "unit seconds:" in machinery and "job seconds:" in machinery
    assert "SHARD_STARTED" in machinery


def test_c6_the_shard_job_starts_its_clock_first():
    with open(WORKFLOW, encoding="utf-8") as fh:
        jobs = yaml.safe_load(fh)["jobs"]
    shard = [j for j in jobs.values() for s in j.get("steps") or []
             if "scripts/verify_install.sh" in str(s.get("run", ""))][0]
    first = shard["steps"][0]
    assert "SHARD_STARTED=$(date +%s)" in str(first.get("run", "")) and "GITHUB_ENV" in str(
        first.get("run", "")), first


def test_c6_a_report_with_its_times_reads_back(tmp_path):
    p = tmp_path / "r.txt"
    p.write_text("shard: 1/2\nunits ran: a=1\nunit seconds: a=12\ntests ran: tests/t.py=3\n"
                 "test seconds: tests/t.py=1.5\nguards ran: g=0.2\njob seconds: 90\n")
    rep = load_shards().read_report(str(p))
    assert isinstance(rep, dict), "the report reads back as %r, without its times" % (rep,)
    assert rep["unit seconds"] == {"a": 12} and rep["job seconds"] == 90
    assert rep["tests ran"] == {"tests/t.py": 3} and rep["guards ran"] == {"g": 0.2}


def test_c6_measure_writes_the_costs_from_the_slower_report(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("shard: 1/2\nunits ran: x=1 tests-1=1\nunit seconds: x=60 tests-1=300\n"
                 "test seconds: tests/t.py=30\nguards ran: g=6\n")
    b.write_text("shard: 1/2\nunits ran: x=1\nunit seconds: x=120\ntest seconds: tests/t.py=15\n")
    # In the order the gate and `make pre-pr` write it.
    out = shards_cli("--measure", "--run", "https://github.com/o/r/actions/runs/1", str(a), str(b))
    assert out.returncode == 0, out.stderr
    lines = [ln for ln in out.stdout.splitlines() if not ln.startswith("#")]
    assert lines == ["run https://github.com/o/r/actions/runs/1", "unit x 2.00",
                     "test tests/t.py 0.50", "guard g 0.10"], out.stdout


# ── C8: each rule has a mutation the suite catches, offline ─────────────────

RULES_173 = [
    "a test file is left out of every part of tests/",
    "a test file is put in two parts of tests/",
    "a guard is left out of every part of the guards",
    "the estimate of an unmeasured unit goes under what its checks cost today",
    "an unmeasured unit is weighed and nobody is told",
    "the measured costs are ignored, and every unit weighs its checks again",
    "the warning waits for a shard to reach the job's limit",
    "a shard past two thirds of its limit fails the run",
    "the suite's cover reads past a test file that ran in no part",
    "the suite's cover reads past a guard that ran in two parts",
    "a part of tests/ passes with a file that ran no test",
    "the slow-shard warning loses the shard's slowest unit",
    "a part of tests/ reads a JUnit file cut short as a report of nothing, and says not why",
    "a part of tests/ fails on a file that skips at module level where its tool is missing",
    "a part of tests/ whose every file skips at module level fails on pytest's exit 5",
]


def test_c8_each_rule_has_a_mutation_whose_anchor_is_in_the_tree():
    import importlib.util
    spec = importlib.util.spec_from_file_location("daw_mutate_173", os.path.join(SCRIPTS, "mutate.py"))
    mutate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate)
    listed = {label: fn for label, fn in mutate.MUTATIONS}
    for rule in RULES_173:
        assert rule in listed, "no mutation for the rule: %s" % rule
        probe = getattr(listed[rule], "probe", None)
        assert probe and probe[0] == "text", rule
        _kind, rel, old, new, last, _ = probe
        text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        assert old in text and old != new, "the mutation for %r finds nothing in %s" % (rule, rel)


def test_c8_nothing_here_reaches_the_network_or_a_model():
    text = open(os.path.join(SCRIPTS, "suite_shards.py"), encoding="utf-8").read()
    for word in ("urllib", "http.client", "requests", "socket", "anthropic", "opencode"):
        assert word not in text, word
