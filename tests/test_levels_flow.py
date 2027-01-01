"""#253: each test runs and is proven at its level, from the config to VERIFY.

The whole flow of `tests.levels`: the Spec marks each test with its level and
F-SPEC-27 judges it, `daw test red` and `daw test green` run each test with its
level's command and record it under that level, and F-VER-09 refuses a test
outside its level's paths or with no witnessed red and green at it.

Every test builds a small project in a temporary directory. The suite and each
level have a runner of their own, a Python script of that directory that writes
down what it was asked. No real runner, no network, no model.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
for folder in (SCRIPTS, os.path.dirname(os.path.abspath(__file__))):
    if folder not in sys.path:
        sys.path.insert(0, folder)
from test_levels import (a_plan, a_spec, commit, git, home, judged, passed, put,  # noqa: E402,F401
                         repo, rows, write)

DAW = os.path.join(SCRIPTS, "daw.py")
VERIFY = os.path.join(SCRIPTS, "validate_verify.py")
TICKET = "FEAT-001"
UNIT = "tests/test_login.py::test_login"
WEB = "e2e/login.spec.js::logs_in"

# `<runner> [<file>::<name>…]` or `<runner> --grep=<name>|<name>`, and every test
# with neither. A test passes once the files of `src/` its file names are there.
RUNNER = r'''
import glob, json, os, re, sys
who, asked = os.path.basename(sys.argv[0])[:-3], sys.argv[1:]
with open("runs.log", "a") as log:
    log.write(json.dumps([who] + asked) + "\n")
files = {path: open(path).read() for path in glob.glob("tests/*") + glob.glob("e2e/*")}
names = [n for a in asked for n in a.replace("--grep=", "").split("|") if n != "-run"]
bad = []
for name in names or files:
    path, sep, alone = name.partition("::")
    held = [t for p, t in files.items() if (p == path if sep or not names else name in t)]
    needs = [f for t in held for f in re.findall(r"src/\w+\.\w+", t)]
    if not held or not all(map(os.path.exists, needs)):
        bad.append(name)
print("\n".join("FAILED %s %s" % (who, name) for name in bad))
sys.exit(1 if bad else 0)
'''
SUITE, AT_UNIT, AT_E2E = "suite", "at_unit", "at_e2e"
CONFIG = """\
version: 2
tests:
  local:
    command: "python3 suite.py"
    select: "-run {tests}"
    paths: ["tests/**"]
  levels:
    unit:
      paths: ["tests/**"]
      command: "python3 at_unit.py"
    e2e:
      paths: ["e2e/**"]
      command: "python3 at_e2e.py"
      select: "--grep={tests}"
"""
REQUIRED = CONFIG.replace("  local:\n", "  local:\n    required: true\n")
NO_LEVELS = (CONFIG.split("  levels:\n")[0].replace("-run ", "")
             .replace('["tests/**"]', '["tests/**", "e2e/**"]'))
UNSTARTED = ("python3 at_e2e.py", "daw-no-such-runner-253")
REPORT = """# Verification FEAT-001

- ✅ AC-01
- ✅ Block 1: `test_login`, `logs_in`, `test_bare`
- ✅ Step 1 and Test 1
- ✅ Sad-path tests: an invalid password

Line coverage 95%, branch coverage 95%, function coverage 95%. Lint: `ruff check .` clean.
"""
FILES = ("src/login.py", "tests/test_login.py", "e2e/login.spec.js")


def spec(*tests, files=FILES):
    """The Spec of one block that requires `tests`, written as its bullets say them."""
    return a_spec((list(files), ["`%s`%s" % (name, " (%s)" % level if level else "")
                                 for name, level in tests]))


BOTH = ((UNIT, "unit"), (WEB, "e2e"))


@pytest.fixture()
def project(repo):  # noqa: F811
    """A project in CODE with two levels set up, and both tests of its one
    block written, before the block's code."""
    git(repo, "init", "-q", "-b", "main")
    write(repo, CONFIG)
    for who in (SUITE, AT_UNIT, AT_E2E):
        put(repo, who + ".py", RUNNER)
    commit(repo)
    git(repo, "checkout", "-q", "-b", "feat/FEAT-001-login")
    put(repo, "daw/tickets/%s/state.json" % TICKET, json.dumps(
        {"phase": "CODE", "tier": "FEATURE", "ticket": TICKET, "gates": {}, "history": []}))
    approve(repo, spec(*BOTH))
    put(repo, "tests/test_login.py", "def test_login():\n    assert open('src/login.py')\n")
    put(repo, "e2e/login.spec.js", "test('logs_in', () => {});  // of src/login.py\n")
    return repo


def approve(repo, text, tier="FEATURE"):  # noqa: F811
    """PLAN's validator on `text`, the ticket's one document: its Spec or its fix-plan."""
    specs = repo / "docs" / "daw" / "specs"
    for old in specs.glob("*.md") if specs.is_dir() else ():
        old.unlink()
    return judged(repo, text, tier=tier)


def daw_test(repo, kind, block=1):  # noqa: F811
    return subprocess.run([sys.executable, DAW, "test", kind, str(block), "--repo", str(repo)],
                          capture_output=True, text=True, cwd=str(repo))


def earned(repo, *kinds):  # noqa: F811
    """`red`, the block's code, and `green`; or the ones of them asked for."""
    for kind in kinds or ("red", "green"):
        if kind == "green":
            put(repo, "src/login.py", "def login():\n    return True\n")
        r = daw_test(repo, kind)
        assert r.returncode == 0, r.stdout + r.stderr


def ran(repo):  # noqa: F811
    """What each runner was asked since the last time, in order."""
    log = repo / "runs.log"
    lines = log.read_text().splitlines() if log.exists() else []
    log.write_text("")
    return [json.loads(line) for line in lines]


def receipt_path(repo, kind, block=1):  # noqa: F811
    return repo / "daw" / "tickets" / TICKET / "receipts" / ("test-%s-%d.json" % (kind, block))


def receipt(repo, kind, block=1):  # noqa: F811
    return json.loads(receipt_path(repo, kind, block).read_text())


def closes(repo, tier="FEATURE"):  # noqa: F811
    """`(exit, F-VER-09's rows)` of VERIFY's validator."""
    put(repo, "docs/daw/reports/verify-FEAT-001.md", REPORT)
    r = subprocess.run([sys.executable, VERIFY, "docs/daw/reports/verify-FEAT-001.md",
                        "--tier", tier], capture_output=True, text=True, cwd=str(repo))
    assert r.returncode in (0, 2) and "Result:" in r.stdout, r.stdout + r.stderr
    return r.returncode, [ln.strip() for ln in r.stdout.splitlines() if " F-VER-09: " in ln]


def refused(repo, *said, **how):  # noqa: F811
    """The one refusal of F-VER-09, which says each of `said`."""
    code, found = closes(repo, **how)
    bad = [ln for ln in found if ln.startswith("❌")]
    assert code == 2 and len(bad) == 1, found
    for part in said:
        assert part in bad[0], bad
    return bad[0]


def warned(repo, *said, **how):  # noqa: F811
    """F-VER-09 refuses nothing, and its one warning says each of `said`."""
    _, found = closes(repo, **how)
    (row,) = found
    assert row.startswith("⚠️"), found
    for part in said:
        assert part in row, row
    return row


# ── The whole flow ───────────────────────────────────────────────────────────

def test_each_test_runs_and_is_proven_at_its_level(project):
    passed(approve(project, spec(*BOTH)))
    earned(project, "red")
    assert ran(project) == [[AT_UNIT, UNIT], [AT_E2E, "--grep=logs_in"]]
    red = receipt(project, "red")
    assert red["result"] == "red" and red["levels"] == {
        "unit": {"command": "python3 at_unit.py", "tests": [UNIT], "failing": [UNIT]},
        "e2e": {"command": "python3 at_e2e.py", "tests": [WEB], "failing": ["logs_in"]}}
    assert [(r["test"], r["level"]) for r in red["runs"]] == [(UNIT, "unit"), ("logs_in", "e2e")]
    assert red["selection"] == red["failing"] == [UNIT, "logs_in"]

    earned(project, "green")
    assert ran(project) == [[AT_UNIT, UNIT], [AT_E2E, "--grep=logs_in"], [SUITE]]
    green = receipt(project, "green")
    assert green["result"] == "green" and "block_run" not in green
    assert sorted(green["levels"]) == ["e2e", "unit"]
    for level, command, test, asked in (("unit", "python3 at_unit.py", UNIT, UNIT),
                                        ("e2e", "python3 at_e2e.py", WEB, "--grep=logs_in")):
        got = green["levels"][level]
        assert got.pop("duration_s") >= 0
        assert got == {"command": command, "tests": [test], "exit_code": 0,
                       "argv": command.split() + [asked]}
    assert green["full_run"]["argv"] == ["python3", "suite.py"]

    commit(project)
    code, (row,) = closes(project)
    assert code == 0 and row.startswith("✅"), row
    assert "`unit` 1" in row and "`e2e` 1" in row, row


# ── C2: a test that is not where its level's tests are ───────────────────────

MISPLACED = ((UNIT, "e2e"),)
SAYS = ("`%s`" % UNIT, "(e2e)", "`tests.levels.e2e.paths`", "e2e/**")


@pytest.mark.parametrize("config", [CONFIG, CONFIG.replace('    command: "python3 suite.py"\n', "")])
def test_c2_a_test_outside_its_levels_paths_is_refused_at_verify(project, config):
    """Whether or not there is a command to run: it needs no run to be seen."""
    write(project, config)
    approve(project, spec(*MISPLACED))
    refused(project, "Block 1", *SAYS)


def test_c2_a_fix_plans_test_outside_its_levels_paths_is_refused_at_verify(project):
    approve(project, a_plan(["`src/login.py` — guard it."], ["`%s` (e2e)" % UNIT]), tier="FIX")
    refused(project, *SAYS, tier="FIX")


def test_c2_plan_and_verify_refuse_the_same_test_with_the_same_words(project):
    row = rows(approve(project, spec(*MISPLACED)), "❌")[0]
    sentence = row.split("F-SPEC-27: ", 1)[1].split(". Move", 1)[0]
    assert sentence in refused(project)


# ── What is not proven at its level ──────────────────────────────────────────

def test_a_test_with_no_red_run_is_refused(project):
    earned(project, "green")
    bad = refused(project, "Block 1", "red", "`%s`" % UNIT, "`%s`" % WEB, "`unit`", "`e2e`",
                  "daw.py test red 1", "aside")
    assert "test green" not in bad, bad


def test_a_test_with_no_green_run_is_refused(project):
    earned(project, "red")
    bad = refused(project, "Block 1", "green", "`%s`" % WEB, "`e2e`", "daw.py test green 1")
    assert "test red" not in bad, bad


def test_a_run_at_another_level_proves_nothing(project):
    """The receipts are true, and their run was at the level the Spec said then."""
    approve(project, spec((UNIT, "unit"), (WEB, "integration")))
    earned(project)
    # `integration` is not declared, so nothing of its own runs it.
    assert [who for who, *_ in ran(project)] == [AT_UNIT, SUITE, AT_UNIT, SUITE, SUITE]
    assert receipt(project, "red")["levels"]["integration"]["command"] == "python3 suite.py"
    code, (row,) = closes(project)
    assert row.startswith("✅") and "`integration` 1" in row, row
    approve(project, spec(*BOTH))
    code, found = closes(project)
    assert code == 2 and [ln[0] for ln in found] == ["❌", "❌"], found
    for kind, row in zip(("red", "green"), found):
        assert "`%s`" % WEB in row and "test %s 1" % kind in row and UNIT not in row, row


@pytest.mark.parametrize("kind", ["red", "green"])
def test_a_receipt_written_by_hand_proves_no_level(project, kind):
    approve(project, spec((UNIT, "unit"), (WEB, "integration")))
    earned(project)
    approve(project, spec(*BOTH))
    body = receipt(project, kind)
    body["levels"]["e2e"] = body["levels"].pop("integration")
    receipt_path(project, kind).write_text(json.dumps(body))
    _, found = closes(project)
    assert any(ln.startswith("❌") and "test %s 1" % kind in ln for ln in found), found


@pytest.mark.parametrize("kind", ["red", "green"])
def test_a_receipt_that_says_another_result_proves_no_level(project, kind):
    import daw_tests
    earned(project)
    daw_tests.write_receipt(str(project), TICKET, "test-%s-1.json" % kind,
                            dict(receipt(project, kind), result="unknown"))
    assert "test %s 1" % kind in refused(project)


def test_a_receipt_from_before_the_levels_ran_is_refused(project):
    write(project, NO_LEVELS)
    earned(project)
    write(project, CONFIG)
    code, found = closes(project)
    assert code == 2 and [ln[0] for ln in found] == ["❌", "❌"], found


# ── A runner that cannot start, and what is not proven ───────────────────────

@pytest.mark.parametrize("config,mark", [(CONFIG, "⚠️"), (REQUIRED, "❌")])
def test_a_level_whose_runner_cannot_start_is_not_proven(project, config, mark):
    write(project, config.replace(*UNSTARTED))
    for kind in ("red", "green"):
        r = daw_test(project, kind)
        assert r.returncode == 3, r.stdout + r.stderr
        got = receipt(project, kind)
        assert got["result"] == "skipped" and "levels" not in got, got
        assert "`e2e`" in got["reason"] and UNSTARTED[1] in got["reason"], got
        put(project, "src/login.py", "x = 1\n")
    _, found = closes(project)
    assert len(found) == 1 and found[0].startswith(mark), found
    for part in ("not proven", "Block 1", "red", "green", UNSTARTED[1]):
        assert part in found[0], found
    assert ("`tests.local.required` is true" in found[0]) == (config == REQUIRED), found


def test_a_runner_that_cannot_start_hides_no_other_levels_answer(project):
    """A test that already passes is no red one, and a failure is no skip."""
    write(project, CONFIG.replace(*UNSTARTED))
    put(project, "tests/test_login.py", "def test_login():\n    pass\n")
    r = daw_test(project, "red")
    assert r.returncode == 2 and "already passes" in r.stderr and UNIT in r.stderr, r.stderr
    put(project, "tests/test_login.py", "def test_login():\n    assert open('src/none.py')\n")
    r = daw_test(project, "green")
    assert r.returncode == 2 and "`unit`" in r.stderr, r.stdout + r.stderr
    put(project, "tests/test_login.py", "def test_login():\n    pass\n")
    put(project, "tests/test_other.py", "def test_other():\n    assert open('src/none.py')\n")
    r = daw_test(project, "green")
    assert r.returncode == 2 and "the whole suite" in r.stderr, r.stdout + r.stderr
    assert not receipt_path(project, "red").exists() and not receipt_path(project, "green").exists()


def test_with_no_command_the_runs_are_not_proven(project):
    config = CONFIG.replace('    command: "python3 suite.py"\n', "")
    write(project, config)
    warned(project, "`unit`, `e2e`", "not proven", "`tests.local.command`")
    write(project, config.replace("  local:\n", "  local:\n    required: true\n"))
    refused(project, "`unit`, `e2e`", "not proven", "`tests.local.required` is true")


def test_a_fix_plans_runs_are_reported_as_not_proven(project):
    approve(project, a_plan(["`src/login.py` — guard it."], ["`%s` (unit)" % UNIT]), tier="FIX")
    warned(project, "not proven", "fix-plan", tier="FIX")
    # It is never refused for it: nobody can earn what has no block.
    write(project, REQUIRED)
    warned(project, "not proven", tier="FIX")


# ── A test with no level, and a project with none ────────────────────────────

@pytest.mark.parametrize("mark", [None, "e2e) (unit"])
def test_a_test_with_no_single_level_runs_with_the_projects_command_and_is_named(project, mark):
    """Only a Spec approved before the mark was asked for gets here with one."""
    approve(project, spec((UNIT, "unit"), (WEB, mark)))
    earned(project)
    assert ran(project) == [[AT_UNIT, UNIT], [SUITE, "-run", "logs_in"],
                            [AT_UNIT, UNIT], [SUITE, "-run", "logs_in"], [SUITE]]
    assert [r["level"] for r in receipt(project, "red")["runs"]] == ["unit", None]
    green = receipt(project, "green")
    assert list(green["levels"]) == ["unit"] and green["block_run"]["argv"][-1] == "logs_in"
    row = warned(project, "`%s`" % WEB, "level")
    assert UNIT not in row, row
    commit(project)
    assert closes(project)[0] == 0


def test_with_no_levels_the_receipts_are_the_ones_they_were(project):
    write(project, NO_LEVELS)
    earned(project)
    assert ran(project) == [[SUITE, UNIT], [SUITE, WEB], [SUITE, UNIT, WEB], [SUITE]]
    red, green = receipt(project, "red"), receipt(project, "green")
    assert sorted(red) == ["at", "block", "command", "duration_s", "exit_code", "failing", "result",
                           "runs", "selection"]
    assert [sorted(r) for r in red["runs"]] == [["duration_s", "exit_code", "test"]] * 2
    assert sorted(green) == ["at", "block", "block_run", "command", "full_run", "production",
                             "result", "selection"]
    warned(project, "not checked")


# ── How each level's tests are asked for ─────────────────────────────────────

def test_a_missing_test_of_any_level_stops_red_before_anything_runs(project):
    (project / "e2e" / "login.spec.js").unlink()
    r = daw_test(project, "red")
    assert r.returncode == 2 and WEB in r.stderr and "missing" in r.stderr, r.stderr
    assert ran(project) == [] and not receipt_path(project, "red").exists()


def test_a_name_that_reads_as_an_option_stops_red_before_anything_runs(project):
    put(project, "e2e/login.spec.js", "test('--reporter', () => {});  // of src/login.py\n")
    approve(project, spec((UNIT, "unit"), ("--reporter", "e2e")))
    r = daw_test(project, "red")
    assert r.returncode == 2 and "option" in r.stderr, r.stderr
    assert ran(project) == []


def test_a_bare_name_is_looked_for_under_its_own_levels_paths(project):
    """Both files hold the name, and the one of its level reaches the runner."""
    for path in ("tests/test_login.py", "e2e/login.spec.js"):
        put(project, path, "def test_bare():  # of src/login.py\n")
    write(project, CONFIG.replace('      select: "--grep={tests}"\n', ""))
    approve(project, spec(("test_bare", "e2e")))
    earned(project, "red")
    assert ran(project) == [[AT_E2E, "e2e/login.spec.js::test_bare"]]
    assert receipt(project, "red")["levels"]["e2e"]["tests"] == ["test_bare"]


@pytest.mark.parametrize("level,command,select", [
    # Its own command never takes the other runner's `select`.
    ({"command": "npx playwright test"}, "npx playwright test", "{tests}"),
    ({"command": "npx playwright test", "select": "--grep={tests}"}, "npx playwright test",
     "--grep={tests}"),
    ({"select": "-m e2e {tests}"}, "make test", "-m e2e {tests}"),
    ({}, "make test", "-run {tests}"),
])
def test_the_settings_a_level_runs_with(level, command, select):
    import daw_levels
    import daw_tests
    local = {"command": "make test", "select": "-run {tests}", "paths": ["tests/**", "e2e/**"],
             "timeout-minutes": 7, "required": True}
    block = {"number": 1, "files": [], "tests": ["a", "b", "c"], "levels": ["e2e", "unit", None]}
    levels = daw_levels.levels_of({"tests": {"levels": {"e2e": dict(level, paths=["e2e/**"])}}})
    parts = daw_tests.groups(block, local, levels)
    assert [(at, part["tests"]) for at, _, part in parts] == [
        ("unit", ["b"]), ("e2e", ["a"]), (None, ["c"])]
    assert parts[0][1] == parts[2][1] == local, "a level nobody declares has nothing of its own"
    assert parts[1][1] == dict(local, command=command, select=select, paths=["e2e/**"])
    assert daw_tests.groups(block, local, None) == [(None, local, block)]


def test_a_failure_at_green_names_its_level(project):
    earned(project, "red")
    put(project, "tests/test_login.py", "def test_login():\n    pass\n")
    r = daw_test(project, "green")
    assert r.returncode == 2 and "`e2e`" in r.stderr and "logs_in" in r.stderr, r.stderr
    assert not receipt_path(project, "green").exists()


# ── C7: every rule has a fault the suite catches ─────────────────────────────

CATALOG = os.path.join(ROOT, "daw", "rules", "validation-rules.instructions.md")
# What holds of the levels and is no row of the catalog: how an organization's
# `asks` is merged, and the runs the receipts record.
BESIDE_THE_CATALOG = ["unasked", "red", "green"]


def rules_of_the_levels():
    """Each rule of the catalog whose row names `tests.levels`, and the ones beside it."""
    with open(CATALOG, encoding="utf-8") as fh:
        return re.findall(r"^\| ([FW]-[A-Z-]+-\d+) \|.*`tests\.levels`", fh.read(),
                          re.M) + BESIDE_THE_CATALOG


def caught(rule, catchers):
    """The tests that catch the faults of `rule`, `#<issue> <rule>: <what breaks>`."""
    return [c.what for label, lines in catchers.items()
            if re.match(r"#\d+ %s: " % re.escape(rule), label)
            for c in lines if c.kind == "test"]


@pytest.fixture(scope="module")
def catchers():
    """`{fault: its catchers}`, of the faults in `scripts/mutate.py` alone: the
    reader refuses a line that names another, or a test that is not there."""
    loader = importlib.util.spec_from_file_location(
        "daw_mutate_levels_flow", os.path.join(ROOT, "scripts", "mutate.py"))
    mutate = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(mutate)
    return mutate.read_catchers()


def test_c7_each_rule_of_the_levels_has_a_fault_a_test_catches(catchers):
    rules = rules_of_the_levels()
    assert {"F-SPEC-27", "F-VER-09", "F-VER-10"} <= set(rules), rules
    assert [rule for rule in rules if not caught(rule, catchers)] == []
    assert caught("F-VER-99", catchers) == [], "a rule with no fault would pass"


def test_c7_what_catches_them_asks_no_network_and_no_model(catchers):
    """A test of `tests/`, whose runners are scripts it wrote."""
    files = {what.split("::")[0] for rule in rules_of_the_levels()
             for what in caught(rule, catchers)}
    assert "tests/test_levels_flow.py" in files
    for path in files:
        with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
            above = fh.read().split("# ── C7: every rule has a fault")[0].lower()
        for word in ("anthropic", "openai", "claude -p", "api_key", "urlopen", "requests."):
            assert word not in above, "%s: %s" % (path, word)
