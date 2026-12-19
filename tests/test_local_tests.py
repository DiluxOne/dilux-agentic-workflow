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
    r = daw(project, "test", "red", "1")
    assert r.returncode == 2
    assert "--collect-only" in r.stderr
    assert not (receipts(project) / "test-red-1.json").exists()
