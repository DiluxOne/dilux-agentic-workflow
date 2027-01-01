"""#114: DAW runs the project's own tests, and the receipts record those runs.

`tests.local` in `.daw/config.yml` names the command; `daw test red <block>`
runs a block's tests before its code exists (each has to exist and fail),
`daw test green <block>` runs them and the whole suite after, and the pre hook
and VERIFY read the receipts those runs leave.

Every test builds a small project in a temporary directory, on a ticket's
branch with its folder, and a fake test command written there: a Python script
that "collects" `def test_*` from `tests/*.py` and fails the ones `outcomes.json`
names. No real runner, no forge, no paid model.
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")
VERIFY = os.path.join(SCRIPTS, "validate_verify.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
TICKET = "FEAT-001"
BRANCH = "feat/FEAT-001-local-tests"

SPEC = """# Spec FEAT-001

## Block 1 — the parser

**Files**
- `src/parser.py` (new) — parses the input
- `tests/test_parser.py` (new) — its tests

**Required tests**
- [ ] `tests/test_parser.py::test_parses` — validates AC-01

## Block 2 — the printer

**Files**
- `src/printer.py` (new) — prints the result
- `tests/test_printer.py` (new) — its tests

**Required tests**
- [ ] `tests/test_printer.py::test_prints` — validates AC-02
"""

# The fake runner: `runner.py [ids...]`. An id is `path::name`; with no id it
# runs every `def test_*` of `tests/*.py`. A test `outcomes.json` marks "fail"
# fails; every other one passes. An id whose test is not there is an error.
RUNNER = r'''
import json, os, re, sys
try:
    outcomes = json.load(open("outcomes.json"))
except OSError:
    outcomes = {}
ids = sys.argv[1:]
if not ids:
    for name in sorted(os.listdir("tests")) if os.path.isdir("tests") else []:
        if name.endswith(".py"):
            text = open(os.path.join("tests", name)).read()
            ids += ["tests/%s::%s" % (name, t) for t in re.findall(r"def (test_\w+)", text)]
failed = 0
for tid in ids:
    path, _, name = tid.partition("::")
    try:
        text = open(path).read()
    except OSError:
        text = ""
    if ("def %s(" % name) not in text:
        print("ERROR not found: %s" % tid)
        failed += 1
    elif outcomes.get(tid) == "fail":
        print("FAILED %s - assert False" % tid)
        failed += 1
    else:
        print("PASSED %s" % tid)
print("%d failed, %d run" % (failed, len(ids)))
sys.exit(1 if failed else 0)
'''


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def config_text(command=None, required=None):
    command = command or "%s runner.py" % sys.executable
    lines = ["version: 2", "tests:", "  local:",
             "    command: %s" % json.dumps(command),
             '    select: "{tests}"',
             "    timeout-minutes: 1",
             "    paths: [\"tests/**\"]"]
    if required is not None:
        lines.append("    required: %s" % ("true" if required else "false"))
    return "\n".join(lines) + "\n"


@pytest.fixture()
def project(tmp_path, monkeypatch):
    """A project on its ticket's branch, in CODE, with `tests.local` set to the fake runner."""
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "checkout", "-q", "-b", BRANCH)
    write(repo, "runner.py", RUNNER)
    write(repo, ".daw/config.yml", config_text())
    write(repo, "docs/daw/specs/spec-%s.md" % TICKET, SPEC)
    write(repo, "daw/tickets/%s/state.json" % TICKET, json.dumps(
        {"phase": "CODE", "tier": "FEATURE", "ticket": TICKET, "gates": {}, "history": []}))
    return repo


def write(repo, rel, text):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def daw(repo, *argv):
    return subprocess.run([sys.executable, DAW, *argv, "--repo", str(repo)],
                          capture_output=True, text=True, cwd=str(repo))


def receipts(repo):
    return repo / "daw" / "tickets" / TICKET / "receipts"


def receipt(repo, name):
    with open(receipts(repo) / name, encoding="utf-8") as fh:
        return json.load(fh)


def journal(repo):
    path = repo / "daw" / "tickets" / TICKET / "journal.jsonl"
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]


# ── C1: a test that does not exist yet earns no red receipt ──────────────────

def test_c1_red_refuses_a_missing_test_and_writes_no_receipt(project):
    r = daw(project, "test", "red", "1")
    assert r.returncode == 2, r.stdout + r.stderr
    out = r.stdout + r.stderr
    assert "missing" in out
    assert "tests/test_parser.py::test_parses" in out
    assert not (receipts(project) / "test-red-1.json").exists()
    assert not [e for e in journal(project) if e.get("name") == "test-red-1.json"]


def test_c1_a_test_file_without_the_named_test_is_missing(project):
    write(project, "tests/test_parser.py", "def test_other():\n    assert False\n")
    r = daw(project, "test", "red", "1")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "tests/test_parser.py::test_parses" in r.stdout + r.stderr
    assert not (receipts(project) / "test-red-1.json").exists()


def test_c1_a_test_outside_the_test_paths_is_missing(project):
    """A file under `paths` is a test file; one elsewhere is production, and no test lives there."""
    spec = SPEC.replace("`tests/test_parser.py::test_parses`", "`src/check.py::test_parses`")
    write(project, "docs/daw/specs/spec-%s.md" % TICKET, spec)
    write(project, "src/check.py", "def test_parses():\n    assert False\n")
    r = daw(project, "test", "red", "1")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "src/check.py::test_parses" in r.stdout + r.stderr


# ── C2: a test that exists and fails earns the red receipt ───────────────────

def failing_parser_test(repo):
    write(repo, "tests/test_parser.py", "def test_parses():\n    assert False\n")
    write(repo, "outcomes.json", json.dumps({"tests/test_parser.py::test_parses": "fail"}))


def test_c2_red_records_the_failing_test_and_the_exit_code(project):
    failing_parser_test(project)
    r = daw(project, "test", "red", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    got = receipt(project, "test-red-1.json")
    assert got["result"] == "red"
    assert got["block"] == 1
    assert got["failing"] == ["tests/test_parser.py::test_parses"]
    assert got["exit_code"] == 1
    assert got["selection"] == ["tests/test_parser.py::test_parses"]
    assert "runner.py" in got["command"]
    assert isinstance(got["duration_s"], (int, float)) and got["at"]
    # Witnessed in the ticket's journal, naming the receipt's bytes.
    data = (receipts(project) / "test-red-1.json").read_bytes()
    seen = [e for e in journal(project) if e.get("name") == "test-red-1.json"]
    assert seen and seen[-1]["sha256"] == hashlib.sha256(data).hexdigest()


def test_c2_red_refuses_a_test_that_already_passes(project):
    write(project, "tests/test_parser.py", "def test_parses():\n    assert True\n")
    r = daw(project, "test", "red", "1")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "tests/test_parser.py::test_parses" in r.stderr
    assert "already pass" in r.stderr
    assert not (receipts(project) / "test-red-1.json").exists()


def test_c2_a_test_id_that_reads_as_an_option_is_refused(project):
    spec = SPEC.replace("`tests/test_parser.py::test_parses`", "`--collect-only`")
    write(project, "docs/daw/specs/spec-%s.md" % TICKET, spec)
    # The name is in the block's test file, so only the option rule stops it.
    write(project, "tests/test_parser.py", "# --collect-only\ndef test_parses():\n    pass\n")
    r = daw(project, "test", "red", "1")
    assert r.returncode == 2
    assert "--collect-only" in r.stderr and "option" in r.stderr
    assert not (receipts(project) / "test-red-1.json").exists()


def bare_name_spec(repo):
    """Block 1's Required test written as a bare name, which decision 2 accepts."""
    spec = SPEC.replace("`tests/test_parser.py::test_parses`", "`test_parses`")
    write(repo, "docs/daw/specs/spec-%s.md" % TICKET, spec)


def test_c2_a_bare_name_reaches_a_positional_runner_with_its_file(project):
    """Under `select: "{tests}"` a runner reads each identifier as a path: a bare
    `test_parses` is not found (pytest exits 4), which a red run took for a failure."""
    bare_name_spec(project)
    write(project, "tests/test_parser.py", "def test_parses():\n    assert True\n")
    r = daw(project, "test", "red", "1")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "already pass" in r.stderr
    assert not (receipts(project) / "test-red-1.json").exists()
    failing_parser_test(project)
    r = daw(project, "test", "red", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    got = receipt(project, "test-red-1.json")
    assert got["selection"] == ["tests/test_parser.py::test_parses"]
    assert got["failing"] == ["tests/test_parser.py::test_parses"]


def test_c4_a_bare_name_can_go_green(project):
    bare_name_spec(project)
    passing_block_one(project)
    r = daw(project, "test", "green", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    got = receipt(project, "test-green-1.json")
    assert got["block_run"]["argv"][-1] == "tests/test_parser.py::test_parses"


def _daw_tests():
    """daw_tests, the module the rules share; its absence fails an assertion,
    not the import, so the test says what is missing."""
    assert os.path.isfile(os.path.join(SCRIPTS, "daw_tests.py")), \
        "DAW has no daw_tests module to run the project's tests"
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    import daw_tests
    return daw_tests


def test_c2_a_name_under_an_option_stays_as_written(project):
    """`-run {tests}` (go) selects by name: no file is put in front of it."""
    dt = _daw_tests()
    block = {"number": 1, "files": ["tests/test_parser.py"], "tests": ["test_parses"]}
    write(project, "tests/test_parser.py", "def test_parses():\n    pass\n")
    local = {"command": "go test ./...", "select": "-run {tests}", "paths": ["tests/**"]}
    assert dt.selection(str(project), block, local) == ["test_parses"]
    local["select"] = "{tests}"
    assert dt.selection(str(project), block, local) == ["tests/test_parser.py::test_parses"]


def test_c2_the_npm_proposal_selects_by_name_never_by_node_id(project):
    """jest and vitest read a positional argument as a path pattern: a pytest
    node id (`path::name`) matches no file, jest exits 1 "No tests found", and
    that passed for a red run (review of #143). The npm proposal selects by
    name, and a `path::name` reaches it as the name alone."""
    dt = _daw_tests()
    sys.path.insert(0, SCRIPTS)
    import daw_init
    local = dict(daw_init.NPM)
    write(project, "src/parser.test.js", "test('test_parses', () => {});\n")
    local["paths"] = ["**/*.test.*"]
    block = {"number": 1, "files": ["src/parser.test.js"], "tests": ["test_parses"]}
    ids = dt.selection(str(project), block, local)
    assert ids == ["test_parses"]
    block["tests"] = ["src/parser.test.js::test_parses", "test_other"]
    ids = dt.selection(str(project), block, local)
    assert ids == ["test_parses", "test_other"]
    argv = dt.argv_for(local, ids)
    assert argv == ["npm", "test", "--", "--testNamePattern=test_parses|test_other"]
    assert not any("::" in a for a in argv)


def test_c2_a_path_name_under_an_option_reaches_the_runner_as_its_name(project):
    """`-run {tests}` (go) matches names: `path::name` there is the name alone."""
    dt = _daw_tests()
    block = {"number": 1, "files": ["tests/test_parser.py"],
             "tests": ["tests/test_parser.py::test_parses"]}
    local = {"command": "go test ./...", "select": "-run {tests}", "paths": ["tests/**"]}
    assert dt.selection(str(project), block, local) == ["test_parses"]
    local["select"] = "{tests}"
    assert dt.selection(str(project), block, local) == ["tests/test_parser.py::test_parses"]


def test_c2_a_test_that_times_out_is_not_red(project, monkeypatch):
    dt = _daw_tests()
    failing_parser_test(project)
    monkeypatch.setattr(dt, "run", lambda root, local, ids=None: {
        "argv": ["x"], "exit_code": None, "duration_s": 60.0,
        "output": "timed out after 1 minute(s)", "timeout": True})
    with pytest.raises(dt.Refused, match="never finished"):
        dt.red(str(project), 1)
    assert not (receipts(project) / "test-red-1.json").exists()


# ── C3: no red receipt, no write to the block's production files ─────────────

def _vt():
    spec = importlib.util.spec_from_file_location(
        "daw_vt_local_tests", os.path.join(SCRIPTS, "validate-transition.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pre(repo, rel):
    """The pre hook's verdict on a Write of `rel`: the reason, or None."""
    vt = _vt()
    path = os.path.join(str(repo), rel)
    state = os.path.join(str(repo), "daw", "tickets", TICKET, "state.json")
    try:
        return vt.decide_pre(state, GRAPH, "Write", {"file_path": path, "content": "x = 1\n"},
                             [path], repo=str(repo))
    except vt.Block as exc:
        return str(exc)


def mark_block(repo, value):
    """The `block` record the journal keeps when the marker moves."""
    path = repo / "daw" / "tickets" / TICKET / "journal.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"record": "block", "block": value, "ticket": TICKET,
                             "phase": "CODE"}) + "\n")


def test_c3_the_pre_hook_refuses_production_code_before_the_red_receipt(project):
    why = pre(project, "src/parser.py")
    assert why, "a production file was written with no red receipt"
    assert "Block 1" in why
    assert "daw.py test red 1" in why


def test_c3_test_files_are_written_freely(project):
    assert pre(project, "tests/test_parser.py") is None


def test_c3_the_red_receipt_opens_the_block(project):
    failing_parser_test(project)
    assert daw(project, "test", "red", "1").returncode == 0
    assert pre(project, "src/parser.py") is None


def test_c3_a_red_receipt_no_run_witnessed_opens_nothing(project):
    failing_parser_test(project)
    assert daw(project, "test", "red", "1").returncode == 0
    path = receipts(project) / "test-red-1.json"
    body = json.loads(path.read_text())
    body["failing"] = []
    path.write_text(json.dumps(body))
    assert pre(project, "src/parser.py")


def test_c3_the_block_in_progress_is_read_from_the_journal(project):
    failing_parser_test(project)
    assert daw(project, "test", "red", "1").returncode == 0
    mark_block(project, "1/2")
    why = pre(project, "src/printer.py")
    assert why and "Block 2" in why and "daw.py test red 2" in why
    # Block 1 is done: its files are not the block in progress's.
    assert pre(project, "src/parser.py") is None


def test_c3_without_tests_local_nothing_is_asked(project):
    write(project, ".daw/config.yml", "version: 2\n")
    assert pre(project, "src/parser.py") is None


def test_c3_outside_code_the_rule_does_not_apply(project):
    vt = _vt()
    root = os.path.realpath(str(project))
    target = os.path.join(root, "src", "parser.py")
    rule = getattr(vt, "red_receipt_missing", None)
    assert callable(rule), "the pre hook has no red_receipt_missing rule"
    assert rule(target, root, {"phase": "VERIFY", "ticket": TICKET}) is None
    assert rule(target, root, {"phase": "CODE", "ticket": TICKET})


def test_c3_the_rule_fails_open_only_on_an_unreadable_config(project, monkeypatch):
    """An unreadable config is refused where it is read; any other fault of the
    rule is not a pass."""
    vt = _vt()
    assert callable(getattr(vt, "red_receipt_missing", None)), "the pre hook has no red_receipt_missing rule"
    dt = _daw_tests()
    root = os.path.realpath(str(project))
    target = os.path.join(root, "src", "parser.py")
    state = {"phase": "CODE", "ticket": TICKET}

    def invalid(_root):
        raise dt.daw_config.Invalid("broken")
    monkeypatch.setattr(dt, "settings", invalid)
    assert vt.red_receipt_missing(target, root, state) is None

    def broken(_root):
        raise RuntimeError("a bug in the rule")
    monkeypatch.setattr(dt, "settings", broken)
    with pytest.raises(RuntimeError):
        vt.red_receipt_missing(target, root, state)


# ── C4: green runs the whole suite, and names the test that breaks it ────────

def passing_block_one(repo):
    write(repo, "tests/test_parser.py", "def test_parses():\n    assert True\n")
    write(repo, "src/parser.py", "def parse(x):\n    return x\n")


def test_c4_green_fails_naming_another_failing_test(project):
    passing_block_one(project)
    write(project, "tests/test_legacy.py", "def test_old_behaviour():\n    assert False\n")
    write(project, "outcomes.json",
          json.dumps({"tests/test_legacy.py::test_old_behaviour": "fail"}))
    r = daw(project, "test", "green", "1")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "tests/test_legacy.py::test_old_behaviour" in r.stderr
    assert "whole suite" in r.stderr
    assert not (receipts(project) / "test-green-1.json").exists()


def test_c4_green_fails_when_the_block_test_fails(project):
    failing_parser_test(project)
    r = daw(project, "test", "green", "1")
    assert r.returncode == 2
    assert "tests/test_parser.py::test_parses" in r.stderr
    assert "block's tests" in r.stderr


def test_c4_green_records_both_runs_and_the_production_files(project):
    passing_block_one(project)
    r = daw(project, "test", "green", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    got = receipt(project, "test-green-1.json")
    assert got["result"] == "green"
    assert got["block_run"]["exit_code"] == 0 and got["full_run"]["exit_code"] == 0
    assert got["block_run"]["argv"][-1] == "tests/test_parser.py::test_parses"
    assert got["full_run"]["argv"][-1] == "runner.py"
    want = hashlib.sha256((project / "src" / "parser.py").read_bytes()).hexdigest()
    assert got["production"] == {"src/parser.py": want, "src/printer.py": None}


def test_c4_the_failure_tail_is_capped(project):
    passing_block_one(project)
    noisy = "".join("def test_n%d():\n    assert False\n" % i for i in range(400))
    write(project, "tests/test_noisy.py", noisy)
    write(project, "outcomes.json", json.dumps(
        {"tests/test_noisy.py::test_n%d" % i: "fail" for i in range(400)}))
    r = daw(project, "test", "green", "1")
    assert r.returncode == 2
    assert len(r.stderr.encode("utf-8")) < 4096 + 512


# ── C5: a command that cannot start is `skipped`, and `required` refuses it ──

REPORT = "docs/daw/reports/verify-%s.md" % TICKET


def verify(repo):
    """VERIFY's validator on a report; returns (exit, the F-VER-07 rows)."""
    write(repo, REPORT, "# Verify %s\n\nBlock 1: pass. Block 2: pass.\n" % TICKET)
    r = subprocess.run([sys.executable, VERIFY, str(repo / REPORT), "--tier", "FEATURE"],
                       capture_output=True, text=True, cwd=str(repo))
    rows = [ln for ln in r.stdout.splitlines() if "F-VER-07:" in ln]
    return r.returncode, rows


def not_installed(repo, required=None):
    write(repo, ".daw/config.yml", config_text("daw-no-such-runner-114 --flag", required))


def test_c5_red_with_a_command_not_installed_is_skipped(project):
    not_installed(project)
    write(project, "tests/test_parser.py", "def test_parses():\n    assert False\n")
    r = daw(project, "test", "red", "1")
    assert r.returncode == 3, r.stdout + r.stderr
    got = receipt(project, "test-red-1.json")
    assert got["result"] == "skipped"
    assert "daw-no-such-runner-114" in got["reason"] and "could not start" in got["reason"]
    assert [e for e in journal(project) if e.get("name") == "test-red-1.json"]


def test_c5_green_with_a_command_not_installed_is_skipped(project):
    not_installed(project)
    passing_block_one(project)
    r = daw(project, "test", "green", "1")
    assert r.returncode == 3, r.stdout + r.stderr
    got = receipt(project, "test-green-1.json")
    assert got["result"] == "skipped" and "could not start" in got["reason"]


def test_c5_exit_127_is_a_skip_and_a_failing_runner_is_not(project):
    write(project, ".daw/config.yml", config_text("%s -c 'raise SystemExit(127)'"
                                                  % sys.executable))
    passing_block_one(project)
    assert daw(project, "test", "green", "1").returncode == 3
    write(project, ".daw/config.yml", config_text("%s -c 'import no_such_module_114'"
                                                  % sys.executable))
    r = daw(project, "test", "green", "1")
    assert r.returncode == 2, r.stdout + r.stderr


def skipped_everywhere(repo, required):
    not_installed(repo, required)
    passing_block_one(repo)
    write(repo, "tests/test_printer.py", "def test_prints():\n    assert True\n")
    assert daw(repo, "test", "green", "1").returncode == 3
    assert daw(repo, "test", "green", "2").returncode == 3


def test_c5_verify_refuses_skipped_under_required(project):
    skipped_everywhere(project, required=True)
    code, rows = verify(project)
    assert code == 2
    assert any("❌" in r and "skipped" in r for r in rows), rows


def test_c5_verify_reports_skipped_as_not_proven_otherwise(project):
    skipped_everywhere(project, required=False)
    _, rows = verify(project)
    assert rows and all("❌" not in r for r in rows), rows
    assert any("⚠" in r and "not proven" in r for r in rows), rows


def test_c5_no_tests_local_refuses_only_under_required(project):
    write(project, ".daw/config.yml", "version: 2\n")
    _, rows = verify(project)
    assert any("⚠" in r and "not proven" in r for r in rows), rows
    write(project, ".daw/config.yml", "version: 2\ntests:\n  local:\n    required: true\n")
    code, rows = verify(project)
    assert code == 2 and any("❌" in r and "not proven" in r for r in rows), rows


def test_c5_the_hook_lets_a_skipped_red_through_unless_required(project):
    not_installed(project)
    write(project, "tests/test_parser.py", "def test_parses():\n    assert False\n")
    assert daw(project, "test", "red", "1").returncode == 3
    assert pre(project, "src/parser.py") is None
    not_installed(project, required=True)
    why = pre(project, "src/parser.py")
    assert why and "skipped" in why and "Block 1" in why


# ── C6: a production file changed after green makes the receipt stale ───────

def both_blocks_green(repo):
    passing_block_one(repo)
    write(repo, "tests/test_printer.py", "def test_prints():\n    assert True\n")
    write(repo, "src/printer.py", "def show(x):\n    print(x)\n")
    assert daw(repo, "test", "green", "1").returncode == 0
    assert daw(repo, "test", "green", "2").returncode == 0


def test_c6_fresh_green_receipts_pass_f_ver_07(project):
    both_blocks_green(project)
    _, rows = verify(project)
    assert rows and all("✅" in r for r in rows), rows


def test_c6_a_production_file_changed_after_green_is_stale(project):
    both_blocks_green(project)
    write(project, "src/parser.py", "def parse(x):\n    return x.strip()\n")
    code, rows = verify(project)
    assert code == 2
    stale = [r for r in rows if "❌" in r and "stale" in r]
    assert stale and "src/parser.py" in stale[0], rows
    # Earning it again clears it.
    assert daw(project, "test", "green", "1").returncode == 0
    assert daw(project, "test", "green", "2").returncode == 0
    _, rows = verify(project)
    assert all("✅" in r for r in rows), rows


def test_c6_a_block_with_no_green_receipt_is_refused(project):
    passing_block_one(project)
    assert daw(project, "test", "green", "1").returncode == 0
    code, rows = verify(project)
    assert code == 2
    assert any("❌" in r and "Block 2" in r and "no green receipt" in r for r in rows), rows


def test_c6_a_green_receipt_edited_by_hand_is_not_one(project):
    both_blocks_green(project)
    write(project, "src/parser.py", "def parse(x):\n    return 0\n")
    path = receipts(project) / "test-green-1.json"
    body = json.loads(path.read_text())
    body["production"]["src/parser.py"] = hashlib.sha256(
        (project / "src" / "parser.py").read_bytes()).hexdigest()
    path.write_text(json.dumps(body))
    code, rows = verify(project)
    assert code == 2 and any("❌" in r and "Block 1" in r for r in rows), rows


# ── /daw-init proposes `tests.local`, and writes it only when confirmed ─────

INIT = os.path.join(SCRIPTS, "daw_init.py")


def init(repo, *argv):
    return subprocess.run([sys.executable, INIT, "--repo", str(repo), *argv],
                          capture_output=True, text=True, cwd=str(repo))


def _load(repo):
    sys.path.insert(0, SCRIPTS)
    import daw_config
    return daw_config.load(str(repo))


@pytest.mark.parametrize("files,command,select,path", [
    ({"pyproject.toml": "[project]\nname = 'x'\n"}, "python3 -m pytest", "{tests}", "tests/**"),
    ({"go.mod": "module x\n"}, "go test ./...", "-run {tests}", "**/*_test.go"),
    ({"package.json": json.dumps({"scripts": {"test": "jest"}})}, "npm test --",
     "--testNamePattern={tests}", "**/*.test.*"),
])
def test_init_proposes_tests_local_and_writes_it_on_yes(tmp_path, monkeypatch, files, command,
                                                        select, path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "p"
    repo.mkdir()
    for rel, text in files.items():
        write(repo, rel, text)
    r = init(repo)
    assert r.returncode == 0, r.stderr
    assert command in r.stdout and "--tests yes" in r.stdout
    assert "tests" not in (_load(repo) or {}), "the proposal was written without a yes"
    r = init(repo, "--tests", "yes")
    assert r.returncode == 0, r.stdout + r.stderr
    local = _load(repo)["tests"]["local"]
    assert local["command"] == command and local["select"] == select
    assert path in local["paths"]


def test_init_proposes_nothing_without_a_known_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "p"
    repo.mkdir()
    write(repo, "package.json", json.dumps({"scripts": {"build": "tsc"}}))
    r = init(repo)
    assert r.returncode == 0
    assert "no test command" in r.stdout.lower()
    r = init(repo, "--tests", "yes")
    assert r.returncode == 1
    assert "tests" not in (_load(repo) or {})


# ── C7: every rule has a fault the suite catches ─────────────────────────────

def _mutations():
    spec = importlib.util.spec_from_file_location(
        "daw_mutate_local_tests", os.path.join(ROOT, "scripts", "mutate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MUTATIONS


# (file, a piece of the anchor) of each rule #114 added: the fault that undoes
# it must be in `scripts/mutate.py`, and this file is what catches it.
GUARDED = [
    # the pre hook's refusal (C3)
    ("daw/scripts/validate-transition.py", "reason = red_receipt_missing(target, root, disk)"),
    # red: each test has to exist (C1)
    ("daw/scripts/daw_tests.py", 'for t in missing_tests(root, part, how.get("paths") or [])]'),
    # red: each test has to fail (C2)
    ("daw/scripts/daw_tests.py", '(passing if got["exit_code"] == 0 else failing).append(tid)'),
    # red: a test id is never an option (threats)
    ("daw/scripts/daw_tests.py", 'if t.startswith("-") or "\\0" in t:'),
    # green: the whole suite runs (C4)
    ("daw/scripts/daw_tests.py", '"the whole suite", None, should_stop)'),
    # a receipt counts only when the journal witnesses its bytes (C3, C6)
    ("daw/scripts/daw_tests.py", 'seen[-1].get("sha256") != _sha(data)'),
    # a command that cannot start is skipped (C5)
    ("daw/scripts/daw_tests.py", "if proc.returncode in NOT_STARTED:"),
    # `required` turns skipped into a refusal, at VERIFY and at the hook (C5)
    ("daw/scripts/daw_tests.py", 'soft = "fail" if strict else "warn"'),
    ("daw/scripts/validate-transition.py", "if daw_tests.required(root):"),
    # F-VER-07: the digests are compared (C6)
    ("daw/scripts/daw_tests.py", "stale = [rel for rel in sorted(now)"),
    ("daw/scripts/validate_verify.py", "daw_tests.verify_findings(_root, _tk, spec_text)"),
    # a bare name carries its file to a positional runner (review of #143)
    ("daw/scripts/daw_tests.py", "    if not _positional(local):\n        return [_name_only(t) for t in ids]\n"),
    # a runner that selects by name gets names, never pytest's path::name (review of #143)
    ("daw/scripts/daw_tests.py", "        return [_name_only(t) for t in ids]\n"),
    ("daw/scripts/daw_init.py", '"select": "--testNamePattern={tests}",'),
    # a timeout is never red
    ("daw/scripts/daw_tests.py", '        if got.get("timeout"):\n'),
    # the hook fails open only on an unreadable config
    ("daw/scripts/validate-transition.py", "    except daw_tests.daw_config.Invalid:\n"),
]


def test_c7_each_rule_has_a_mutation_in_the_list():
    probes = []
    for _, fault in _mutations():
        for f in getattr(fault, "parts", None) or [fault]:
            p = getattr(f, "probe", None) or getattr(fault, "probe", None)
            if p and p[0] == "text":
                probes.append((p[1], p[2]))
    for rel, anchor in GUARDED:
        assert any(r == rel and anchor in old for r, old in probes), \
            "no mutation in scripts/mutate.py undoes %s in %s" % (anchor, rel)
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            assert anchor in fh.read(), "the anchor %s is gone from %s" % (anchor, rel)


def test_c7_the_suite_runs_a_fake_command_and_no_model():
    """Every run above is the fake runner in the test's own directory."""
    with open(__file__, encoding="utf-8") as fh:
        text = fh.read()
    above = text[:text.index("# ── C7")]
    assert "runner.py" in above
    for word in ("anthropic", "openai", "claude -p", "API_KEY"):
        assert word not in above.lower()
