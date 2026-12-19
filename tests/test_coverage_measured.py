"""#155: coverage is measured from the report the project's own command writes.

`tests.coverage` (beside `tests.local`) names the report the command writes and
its format, LCOV or Cobertura XML. `daw test green <block>` reads it after the
whole suite ran and records, in a witnessed receipt, the lines the change adds
or changes against its merge base with the default branch, covered or not, and
the total against the merge base's own run. VERIFY's F-VER-08 judges that
receipt, and F-VER-03 and F-TEST-04 use its numbers instead of the model's.

Every test builds a small project in a temporary directory: a bare remote, so
`origin/HEAD` and the merge base exist, a ticket's branch with its folder, and a
fake test command that copies a fixture report (`cov-fixture.info` or
`cov-fixture.xml`) to where a coverage tool would write it. No real coverage
tool, no network, no paid model.
"""
import importlib.util
import json
import os
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")
VERIFY = os.path.join(SCRIPTS, "validate_verify.py")
TESTS = os.path.join(SCRIPTS, "validate_tests.py")
TICKET = "FEAT-001"
BRANCH = "feat/FEAT-001-coverage"
REPORT = "docs/daw/reports/verify-%s.md" % TICKET
TEST_REPORT = "docs/daw/reports/tests-%s.md" % TICKET

SPEC = """# Spec FEAT-001

## Block 1 — the parser

**Files**
- `src/parser.py` — parses the input
- `tests/test_parser.py` (new) — its tests

**Required tests**
- [ ] `tests/test_parser.py::test_parses` — validates AC-01
"""

# The fake runner: runs every `def test_*` of `tests/*.py` (all pass unless
# `outcomes.json` says "fail"), then, as a coverage tool would, writes the
# report: `cov-fixture.info` to `coverage/lcov.info`, `cov-fixture.xml` to
# `coverage.xml`.
RUNNER = r'''
import json, os, re, shutil, sys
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
    if outcomes.get(tid) == "fail":
        print("FAILED %s" % tid)
        failed += 1
for src, dst in (("cov-fixture.info", "coverage/lcov.info"), ("cov-fixture.xml", "coverage.xml")):
    if os.path.exists(src):
        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        shutil.copyfile(src, dst)
if os.path.exists("runner-fails"):
    sys.exit(1)
sys.exit(1 if failed else 0)
'''

BASE_PARSER = "def parse(x):\n    return x\n"
# Lines 3-10 are the change: 5, 7, 8, 9 and 10 can be covered; 3, 4 (blank)
# and 6 (a comment) cannot.
HEAD_PARSER = BASE_PARSER + ("\n\ndef strip(x):\n    # a comment\n    y = x\n    z = y\n"
                             "    w = z\n    return w.strip()\n")
CHANGED = (5, 7, 8, 9, 10)


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def write(repo, rel, text):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def lcov(files, branches=(), functions=((1, "parse", 1),)):
    """An LCOV report: `files` is {path: {line: hits}}; `branches` is
    [(line, taken)] and `functions` [(line, name, hits)], given for each file."""
    out = ["TN:"]
    for path, lines in files.items():
        out.append("SF:%s" % path)
        for ln, name, _ in functions:
            out.append("FN:%d,%s" % (ln, name))
        for _, name, hits in functions:
            out.append("FNDA:%d,%s" % (hits, name))
        out.append("FNF:%d" % len(functions))
        out.append("FNH:%d" % sum(1 for f in functions if f[2]))
        for i, (ln, taken) in enumerate(branches):
            out.append("BRDA:%d,0,%d,%s" % (ln, i, taken))
        for n, hits in sorted(lines.items()):
            out.append("DA:%d,%d" % (n, hits))
        out.append("LF:%d" % len(lines))
        out.append("LH:%d" % sum(1 for h in lines.values() if h))
        out.append("end_of_record")
    return "\n".join(out) + "\n"


def cobertura(files, source="."):
    """A Cobertura report: `files` is {path: {line: hits}}."""
    classes = []
    for path, lines in files.items():
        rows = "".join('<line number="%d" hits="%d"/>' % (n, h) for n, h in sorted(lines.items()))
        classes.append('<class name="%s" filename="%s"><methods/><lines>%s</lines></class>'
                       % (os.path.basename(path), path, rows))
    return ('<?xml version="1.0" ?>\n<coverage version="7.4" line-rate="1" branch-rate="1">'
            "<sources><source>%s</source></sources><packages><package name=\"src\"><classes>"
            "%s</classes></package></packages></coverage>\n" % (source, "".join(classes)))


def config_text(fmt="lcov", floor=None, coverage=True, command=None):
    command = command or "%s runner.py" % sys.executable
    lines = ["version: 2", "tests:", "  local:",
             "    command: %s" % json.dumps(command),
             '    select: "{tests}"',
             "    timeout-minutes: 1",
             '    paths: ["tests/**"]']
    if coverage:
        lines += ["  coverage:",
                  "    report: %s" % ("coverage/lcov.info" if fmt == "lcov" else "coverage.xml"),
                  "    format: %s" % ("lcov" if fmt == "lcov" else "cobertura")]
        if floor is not None:
            lines.append("    floor: %d" % floor)
    return "\n".join(lines) + "\n"


def full(lines, uncovered=()):
    return {n: (0 if n in uncovered else 1) for n in lines}


BASE_LINES = (1, 2)
HEAD_LINES = (1, 2) + CHANGED


@pytest.fixture()
def project(tmp_path, monkeypatch):
    """A project on its ticket's branch, cut from `origin/main`, with
    `tests.local` set to the fake runner and `tests.coverage` to its LCOV."""
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write(repo, "README.md", "# project\n")
    write(repo, "runner.py", RUNNER)
    write(repo, "src/parser.py", BASE_PARSER)
    write(repo, "tests/test_parser.py", "def test_old():\n    assert True\n")
    write(repo, "cov-fixture.info", lcov({"src/parser.py": full(BASE_LINES)}))
    write(repo, ".gitignore", "coverage/\ncoverage.xml\n")
    write(repo, ".daw/config.yml", config_text())
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    git(repo, "checkout", "-q", "-b", BRANCH)
    write(repo, "docs/daw/specs/spec-%s.md" % TICKET, SPEC)
    write(repo, "daw/tickets/%s/state.json" % TICKET, json.dumps(
        {"phase": "CODE", "tier": "FEATURE", "ticket": TICKET, "gates": {}, "history": []}))
    write(repo, "src/parser.py", HEAD_PARSER)
    write(repo, "tests/test_parser.py",
          "def test_old():\n    assert True\n\n\ndef test_parses():\n    assert True\n")
    return repo


def head_report(repo, uncovered=(), fmt="lcov", lines=HEAD_LINES, **kw):
    files = {"src/parser.py": full(lines, uncovered)}
    if fmt == "lcov":
        write(repo, "cov-fixture.info", lcov(files, **kw))
    else:
        (repo / "cov-fixture.info").unlink(missing_ok=True)
        write(repo, "cov-fixture.xml", cobertura(files))
        write(repo, ".daw/config.yml", config_text("cobertura"))


def daw(repo, *argv):
    return subprocess.run([sys.executable, DAW, *argv, "--repo", str(repo)],
                          capture_output=True, text=True, cwd=str(repo))


def green(repo):
    r = daw(repo, "test", "green", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    return r


def receipts(repo):
    return repo / "daw" / "tickets" / TICKET / "receipts"


def receipt(repo, name="test-coverage.json"):
    with open(receipts(repo) / name, encoding="utf-8") as fh:
        return json.load(fh)


MODEL_SAYS = "Line coverage 95%, branch coverage 95%, function coverage 95%.\n"


def verify(repo, model=MODEL_SAYS):
    """VERIFY's validator on a report; returns (exit, F-VER-08 rows, F-VER-03 rows)."""
    write(repo, REPORT, "# Verify %s\n\nBlock 1: pass.\n\n%s" % (TICKET, model))
    r = subprocess.run([sys.executable, VERIFY, str(repo / REPORT), "--tier", "FEATURE"],
                       capture_output=True, text=True, cwd=str(repo))
    rows = r.stdout.splitlines()
    return (r.returncode, [ln for ln in rows if "F-VER-08:" in ln],
            [ln for ln in rows if "F-VER-03:" in ln])


def passed(rows):
    return rows and all("❌" not in r for r in rows) and any("✅" in r for r in rows)


# ── C1: the changed lines reach the floor, and VERIFY passes on the measured numbers ──

def test_c1_measured_coverage_passes_whatever_the_model_says(project):
    head_report(project, branches=((5, 1), (7, 1)))
    green(project)
    _, rows, cov = verify(project, model="Line coverage 20%, branch 20%, function 20%.\n")
    assert passed(rows), rows
    text = " ".join(rows)
    assert "100" in text and "5/5" in text, rows
    # F-VER-03 judges the measured numbers, not the model's 20%.
    assert passed(cov), cov
    assert "measured" in " ".join(cov), cov


def test_c1_the_receipt_names_the_report_and_the_files_it_measures(project):
    head_report(project)
    green(project)
    got = receipt(project)
    import hashlib
    want = hashlib.sha256((project / "src" / "parser.py").read_bytes()).hexdigest()
    assert got["result"] == "measured"
    assert got["files"] == {"src/parser.py": want}
    assert got["report"]["sha256"] == hashlib.sha256(
        (project / "coverage" / "lcov.info").read_bytes()).hexdigest()
    assert got["change"]["covered"] == 5 and got["change"]["coverable"] == 5
    assert got["totals"]["line"] == 100.0
    assert got["base"]["line"] == 100.0 and len(got["base"]["sha"]) == 40
    # Witnessed in the ticket's journal, as #114's receipts are.
    journal = (project / "daw" / "tickets" / TICKET / "journal.jsonl").read_text()
    assert "test-coverage.json" in journal


def test_c1_cobertura_says_functions_are_not_reported(project):
    head_report(project, fmt="cobertura")
    green(project)
    assert receipt(project)["totals"]["function"] is None
    _, rows, cov = verify(project, model="Line coverage 95%, branch coverage 95%.\n")
    assert passed(rows), rows
    text = " ".join(rows)
    assert "function not measured (cobertura does not report it)" in text, rows
    # F-VER-03 does not ask for a figure the format does not carry.
    assert passed(cov), cov
    assert "function" in " ".join(cov) and "not measured" in " ".join(cov), cov


def test_c1_an_absolute_path_in_the_report_is_read_as_the_repository_s_file(project):
    files = {str(project / "src" / "parser.py"): full(HEAD_LINES)}
    write(project, "cov-fixture.info", lcov(files))
    green(project)
    assert list(receipt(project)["files"]) == ["src/parser.py"]


# ── C2: the model says 95%, the report 60%: refused, naming the lines ────────

def test_c2_measured_60_against_a_model_s_95_is_refused_naming_the_lines(project):
    head_report(project, uncovered=(9, 10))
    green(project)
    code, rows, _ = verify(project, model=MODEL_SAYS)
    assert code == 2
    refused = [r for r in rows if "❌" in r]
    assert refused, rows
    text = refused[0]
    assert "60%" in text and "3/5" in text and "90%" in text, rows
    assert "src/parser.py: 9-10" in text, rows
    assert "95" not in text, rows


def test_c2_the_floor_is_the_project_s_when_it_sets_one(project):
    head_report(project, uncovered=(9, 10))
    write(project, ".daw/config.yml", config_text(floor=95))
    green(project)
    _, rows, _ = verify(project)
    assert any("❌" in r and "floor of 95%" in r for r in rows), rows
    # A floor the change reaches passes.
    write(project, ".daw/config.yml", config_text(floor=60))
    assert not any("❌" in r and "under the floor" in r for r in verify(project)[1])


def test_c2_uncovered_lines_outside_the_change_do_not_count_against_it(project):
    # Line 2 existed at the base: not covered now, but the change's lines are.
    head_report(project, uncovered=(2,))
    green(project)
    got = receipt(project)
    assert got["change"]["covered"] == 5 and got["change"]["coverable"] == 5
    assert got["change"]["uncovered"] == {}


# ── C3: a change that lowers the total against the merge base is refused ─────

def test_c3_a_lower_total_than_the_merge_base_is_refused_with_both_numbers(project):
    # Every changed line is covered, and line 2, covered at the base, no longer is.
    head_report(project, uncovered=(2,))
    green(project)
    code, rows, _ = verify(project)
    assert code == 2
    down = [r for r in rows if "❌" in r and "goes down" in r]
    assert down, rows
    assert "100% there" in down[0] and "85.71% now" in down[0], rows
    base = receipt(project, "test-coverage-base.json")
    assert base["line"] == 100.0 and base["sha"] == receipt(project)["change"]["base"]


def test_c3_the_merge_base_is_measured_once_and_its_worktree_removed(project):
    head_report(project)
    green(project)
    first = receipt(project, "test-coverage-base.json")
    green(project)
    assert receipt(project, "test-coverage-base.json") == first
    journal = (project / "daw" / "tickets" / TICKET / "journal.jsonl").read_text()
    witnessed = [ln for ln in journal.splitlines() if '"name": "test-coverage-base.json"' in ln]
    assert len(witnessed) == 1, journal
    listed = git(project, "worktree", "list", "--porcelain")
    assert listed.count("worktree ") == 1, listed


def test_c3_a_base_that_cannot_be_measured_is_said_and_the_change_still_judged(project):
    # The command is a file the merge base does not have, so it fails there.
    write(project, "runner2.py", RUNNER)
    write(project, ".daw/config.yml",
          config_text(command="%s runner2.py" % sys.executable))
    head_report(project, uncovered=(9, 10))
    green(project)
    base = receipt(project)["base"]
    assert base.get("line") is None
    assert "failed at the merge base" in base["not_measured"]
    _, rows, _ = verify(project)
    assert any("⚠" in r and "merge base was not measured" in r for r in rows), rows
    assert any("❌" in r and "src/parser.py: 9-10" in r for r in rows), rows
    assert not any("goes down" in r for r in rows), rows


def test_c3_a_floor_lowered_against_the_merge_base_is_refused(project):
    head_report(project)
    write(project, ".daw/config.yml", config_text(floor=80))
    green(project)
    _, rows, _ = verify(project)
    assert any("❌" in r and "80% here and 90% at the merge base" in r for r in rows), rows


# ── C4: a report of files changed since, malformed or missing is not measured ──

def _module():
    """`daw_coverage`, asserted before it is imported: at a tree without it this
    test fails on the assertion, never on an ImportError."""
    assert os.path.isfile(os.path.join(SCRIPTS, "daw_coverage.py")), \
        "daw/scripts/daw_coverage.py, the one reader of coverage reports, is missing"
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    import daw_coverage
    return daw_coverage


def not_measured(rows):
    refused = [r for r in rows if "❌" in r and "not measured" in r]
    assert refused, rows
    for r in refused:
        assert "0%" not in r and "100%" not in r, r
    return refused[0]


def test_c4_a_file_changed_since_the_report_is_not_measured(project):
    head_report(project)
    green(project)
    write(project, "src/parser.py", HEAD_PARSER + "\n\ndef more():\n    return 1\n")
    code, rows, cov = verify(project)
    assert code == 2
    assert "src/parser.py" in not_measured(rows) and "changed since" in not_measured(rows)
    # F-VER-03 falls back to the model's numbers and says they were not measured.
    assert "not measured" in " ".join(cov), cov


@pytest.mark.parametrize("body", ["this is not lcov\n", "SF:src/parser.py\nDA:x,1\n", "",
                                  "TN:\nend_of_record\n"])
def test_c4_a_malformed_or_empty_report_is_not_measured(project, body):
    write(project, "cov-fixture.info", body)
    green(project)
    got = receipt(project)
    assert got["result"] == "not-measured" and got["reason"]
    assert "totals" not in got
    not_measured(verify(project)[1])


def test_c4_a_missing_report_is_not_measured(project):
    (project / "cov-fixture.info").unlink()
    r = green(project)
    assert "NOT measured" in r.stdout
    assert "missing" in receipt(project)["reason"]
    not_measured(verify(project)[1])


def test_c4_a_report_older_than_the_run_is_not_measured(project):
    # A report left by an earlier run, which this run did not write.
    (project / "cov-fixture.info").unlink()
    write(project, "coverage/lcov.info", lcov({"src/parser.py": full(HEAD_LINES)}))
    old = time.time() - 3600
    os.utime(project / "coverage" / "lcov.info", (old, old))
    green(project)
    assert "not written by this run" in receipt(project)["reason"]


def test_c4_no_receipt_is_not_measured(project):
    head_report(project)
    assert "no coverage receipt" in not_measured(verify(project)[1])


def test_c4_a_coverage_receipt_edited_by_hand_is_not_one(project):
    head_report(project, uncovered=(9, 10))
    green(project)
    path = receipts(project) / "test-coverage.json"
    body = json.loads(path.read_text())
    body["change"].update(covered=5, pct=100.0, uncovered={})
    path.write_text(json.dumps(body))
    not_measured(verify(project)[1])


def test_c4_cobertura_with_a_doctype_or_bad_xml_is_not_measured(tmp_path):
    dc = _module()
    write(tmp_path, "src/a.py", "x = 1\n")
    good = cobertura({"src/a.py": {1: 1}})
    # Without the refusal, the first one would parse, and be read as 100%.
    for body in (good.replace("<coverage ", '<!DOCTYPE coverage [<!ENTITY e "x">]><coverage ', 1),
                 "<coverage><packages>", "<other/>"):
        write(tmp_path, "coverage.xml", body)
        with pytest.raises(dc.NotMeasured):
            dc.read_report(str(tmp_path), {"report": "coverage.xml", "format": "cobertura"})


@pytest.mark.parametrize("rel", ["/etc/passwd", "../outside.info", "link/lcov.info"])
def test_c4_a_report_path_outside_the_repository_or_through_a_symlink_is_refused(tmp_path, rel):
    dc = _module()
    repo = tmp_path / "repo"
    write(repo, "real/lcov.info", lcov({"src/a.py": {1: 1}}))
    write(tmp_path, "outside.info", lcov({"src/a.py": {1: 1}}))
    os.symlink(str(repo / "real"), str(repo / "link"))
    with pytest.raises(dc.NotMeasured):
        dc.read_report(str(repo), {"report": rel, "format": "lcov"})


def test_c4_paths_in_the_report_outside_the_repository_are_ignored(tmp_path):
    dc = _module()
    repo = tmp_path / "repo"
    write(repo, "src/a.py", "x = 1\n")
    write(repo, "lcov.info", lcov({"src/a.py": {1: 1}, "../elsewhere.py": {1: 0},
                                   "/etc/hosts": {1: 0}}))
    got, _ = dc.read_report(str(repo), {"report": "lcov.info", "format": "lcov"})
    assert list(got["files"]) == ["src/a.py"] and got["totals"]["line"] == 100.0


def test_c4_an_unknown_format_is_not_measured(tmp_path):
    dc = _module()
    write(tmp_path, "c.out", "mode: set\n")
    with pytest.raises(dc.NotMeasured):
        dc.read_report(str(tmp_path), {"report": "c.out", "format": "gocover"})


# ── C5: a change with no line that can be covered passes, and says so ────────

def test_c5_a_change_with_no_coverable_line_passes_and_says_so(project):
    write(project, "src/parser.py", BASE_PARSER + "\n# a note, no code\n")
    write(project, "docs/notes.md", "# notes\n")
    head_report(project, lines=BASE_LINES)
    green(project)
    got = receipt(project)
    assert got["change"]["coverable"] == 0 and got["change"]["pct"] is None
    _, rows, _ = verify(project)
    assert passed(rows), rows
    assert "no line that can be covered" in " ".join(rows), rows


# ── C6: with no setting, today's flow, and the verdict says it was not measured ──

def test_c6_no_setting_works_as_today_and_says_not_measured(project):
    write(project, ".daw/config.yml", config_text(coverage=False))
    head_report(project)
    r = green(project)
    assert "coverage" not in r.stdout.lower()
    assert not (receipts(project) / "test-coverage.json").exists()
    assert not (receipts(project) / "test-coverage-base.json").exists()
    _, rows, cov = verify(project)
    assert rows and all("⚠" in r for r in rows), rows
    assert "not measured" in rows[0] and "model's report" in rows[0], rows
    # F-VER-03 judges the model's numbers, as before, and says whose they are.
    assert passed(cov) and "reported by the model, not measured" in cov[0], cov
    _, _, low = verify(project, model="Line coverage 20%, branch 20%, function 20%.\n")
    assert any("❌" in r for r in low), low


TEST_REPORT_TEXT = """# Tests FEAT-001

- Runner: fake
- Command: python3 runner.py
- Total: 2
- Passed: 2
- Failed: 0
%s- Coverage floor: 80%% (testing.instructions.md)
- Lint: clean
"""


def validate_tests(repo, coverage):
    write(repo, TEST_REPORT, TEST_REPORT_TEXT % coverage)
    r = subprocess.run([sys.executable, TESTS, str(repo / TEST_REPORT), "--check"],
                       capture_output=True, text=True, cwd=str(repo))
    return r, [ln for ln in r.stdout.splitlines() if "F-TEST-04:" in ln]


def test_c6_f_test_04_without_a_setting_says_the_model_reported_it(project):
    write(project, ".daw/config.yml", config_text(coverage=False))
    r, rows = validate_tests(project, "- Line coverage: 95%\n- Branch coverage: 95%\n"
                                      "- Function coverage: 95%\n")
    assert r.returncode == 0, r.stdout
    assert passed(rows) and "reported by the model, not measured" in rows[0], rows
    assert "DAW does NOT run your suite" not in r.stdout


def test_c6_f_test_04_uses_the_measured_figures_when_there_are_some(project):
    head_report(project, fmt="cobertura")
    green(project)
    # The model states no function figure, which Cobertura cannot measure, and a
    # line figure under the floor, which the measured 100% replaces.
    r, rows = validate_tests(project, "- Line coverage: 20%\n- Branch coverage: 20%\n")
    assert r.returncode == 0, r.stdout
    assert passed(rows), rows
    assert "measured" in rows[0] and "function not measured" in rows[0], rows


INIT = os.path.join(SCRIPTS, "daw_init.py")


def init(repo, *argv):
    return subprocess.run([sys.executable, INIT, "--repo", str(repo), *argv],
                          capture_output=True, text=True, cwd=str(repo))


def _load(repo):
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    import daw_config
    return daw_config.load(str(repo))


@pytest.mark.parametrize("files,flag,report,fmt", [
    ({"pyproject.toml": "[project]\nname = 'x'\n[project.optional-dependencies]\n"
                        "test = ['pytest', 'pytest-cov']\n"},
     "--cov-report=xml:coverage.xml", "coverage.xml", "cobertura"),
    ({"requirements-dev.txt": "pytest\npytest-cov==5.0\n", "conftest.py": ""},
     "--cov-report=xml:coverage.xml", "coverage.xml", "cobertura"),
    ({"package.json": json.dumps({"scripts": {"test": "vitest run"},
                                  "devDependencies": {"@vitest/coverage-v8": "1"}})},
     "--coverage", "coverage/lcov.info", "lcov"),
    ({"package.json": json.dumps({"scripts": {"test": "jest"}, "devDependencies": {"jest": "29"},
                                  "jest": {"collectCoverage": True}})},
     "--coverage", "coverage/lcov.info", "lcov"),
])
def test_c6_init_proposes_tests_coverage_and_writes_it_on_yes(tmp_path, monkeypatch, files, flag,
                                                              report, fmt):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "p"
    repo.mkdir()
    for rel, text in files.items():
        write(repo, rel, text)
    r = init(repo)
    assert r.returncode == 0, r.stderr
    assert "coverage:" in r.stdout and report in r.stdout and flag in r.stdout
    assert "tests" not in (_load(repo) or {}), "the proposal was written without a yes"
    r = init(repo, "--tests", "yes")
    assert r.returncode == 0, r.stdout + r.stderr
    tests = _load(repo)["tests"]
    assert tests["coverage"] == {"report": report, "format": fmt, "floor": 90}
    assert flag in tests["local"]["command"]


@pytest.mark.parametrize("files", [
    {"pyproject.toml": "[project]\nname = 'x'\n"},
    {"go.mod": "module x\n"},
    {"package.json": json.dumps({"scripts": {"test": "jest"}})},
])
def test_c6_init_proposes_no_coverage_for_a_tool_it_does_not_recognise(tmp_path, monkeypatch,
                                                                       files):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "p"
    repo.mkdir()
    for rel, text in files.items():
        write(repo, rel, text)
    assert "coverage:" not in init(repo).stdout
    assert init(repo, "--tests", "yes").returncode == 0
    assert "coverage" not in _load(repo)["tests"]


# ── C7: every rule has a fault the suite catches ─────────────────────────────

def _mutations():
    spec = importlib.util.spec_from_file_location(
        "daw_mutate_coverage", os.path.join(ROOT, "scripts", "mutate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MUTATIONS


# (file, a piece of the anchor) of each rule #155 added: the fault that undoes
# it must be in `scripts/mutate.py`, and this file is what catches it.
GUARDED = [
    # the change's floor (C2)
    ("daw/scripts/daw_coverage.py", "        if pct < floor:\n"),
    # the total against the merge base (C3), measured once per merge base
    ("daw/scripts/daw_coverage.py", 'total < base["line"]:'),
    ("daw/scripts/daw_coverage.py", '    if cached and cached.get("sha") == base'),
    # a floor lowered against the merge base's config (C3)
    ("daw/scripts/daw_coverage.py", "    if before is not None and floor < before:\n"),
    # stale digests (C4)
    ("daw/scripts/daw_coverage.py", "    if changed:\n        return cov, None, ("),
    # a malformed or missing report is not measured, never a number (C4)
    ("daw/scripts/daw_coverage.py", '        body.update(result="not-measured", reason=str(why))\n'),
    ("daw/scripts/daw_coverage.py", "    if mtime + MTIME_SLACK_S < started:\n"),
    ("daw/scripts/daw_coverage.py", "        if os.path.islink(walk):\n"),
    ("daw/scripts/daw_coverage.py", '    if b"<!doctype" in lowered or b"<!entity" in lowered:\n'),
    # the format's unmeasured metric (C1)
    ("daw/scripts/daw_coverage.py", 'CARRIES = {"lcov": METRICS, "cobertura": ("line", "branch")}'),
    ("daw/scripts/validate_verify.py",
     '        unmeasured = [k for k in ("line", "branch", "function") if measured[k] is None]\n'),
    ("daw/scripts/validate_tests.py",
     '        unmeasured = [n for n in ("line", "branch", "function") if measured[n] is None]\n'),
    # the measured numbers win over the model's (C1)
    ("daw/scripts/validate_verify.py", "    if measured:\n        cov = {k: measured[k]"),
    ("daw/scripts/validate_tests.py", "    if measured:\n        line, branch, func"),
    # no coverable lines (C5)
    ("daw/scripts/daw_coverage.py", '    if change.get("coverable"):\n'),
    ("daw/scripts/daw_coverage.py",
     "            lines.setdefault(cur, set()).update(range(start, start + count))\n"),
    # no setting (C6)
    ("daw/scripts/daw_coverage.py", '        return [("warn", "`tests.coverage` is not set: coverage'),
    ("daw/scripts/daw_init.py", 'PYTEST_COV = " --cov --cov-branch --cov-report=xml:coverage.xml"'),
    # the wiring: green reads the report, VERIFY asks F-VER-08
    ("daw/scripts/daw_tests.py", "    if cov is not None:\n        # #155"),
    ("daw/scripts/validate_verify.py",
     "        for level, msg in daw_coverage.verify_findings(_root, _tk):\n"),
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


def test_c7_the_suite_runs_a_fake_command_and_no_model_or_network():
    """Every run above is the fake runner in the test's own directory, and the
    reader of reports imports nothing that reaches a network."""
    with open(__file__, encoding="utf-8") as fh:
        text = fh.read()
    above = text[:text.index("# ── C7")]
    assert "runner.py" in above and "remote.git" in above
    for word in ("anthropic", "openai", "claude -p", "api_key", "http://", "https://"):
        assert word not in above.lower()
    path = os.path.join(SCRIPTS, "daw_coverage.py")
    assert os.path.isfile(path), "daw/scripts/daw_coverage.py is missing"
    with open(path, encoding="utf-8") as fh:
        module = fh.read()
    for word in ("urllib", "http.client", "socket", "requests", "import forge"):
        assert word not in module, word
