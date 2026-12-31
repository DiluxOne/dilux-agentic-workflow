"""The baseline names the test that failed, and the noise is measured (#139).

The suite failed now and then on an unchanged tree, in the fast-layer check of
`verify_install.sh`, and the baseline of `mutate.py` kept only that check's
`✗` line and the last 25 lines of the whole suite: pytest's own words were
lost, and nobody could tell which test it was.
"""
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUTATE = os.path.join(ROOT, "scripts", "mutate.py")


def _mutate():
    spec = importlib.util.spec_from_file_location("daw_mutate_baseline", MUTATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _suite_stdout():
    """A full run whose fast layer went red, far from the end of the output."""
    lines = ["", "\x1b[1mFast layer\x1b[0m",
             "  \x1b[32m✓\x1b[0m the instruction evals pass",
             "  \x1b[31m✗\x1b[0m tests/ fails, collects nothing, or no longer runs",
             "      FAILED tests/test_x.py::test_y - AssertionError: boom"]
    lines += ["      unrelated line %d of pytest's output" % i for i in range(30)]
    lines += ["  \x1b[32m✓\x1b[0m a later check %d" % i for i in range(40)]
    lines += ["", "1 of 900 checks failed"]
    return "\n".join(lines) + "\n"


def test_c1_baseline_names_the_failing_test_and_its_error(tmp_path, monkeypatch, capsys):
    mutate = _mutate()
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    monkeypatch.setattr(mutate, "ROOT", str(tree))
    monkeypatch.setattr(mutate, "HAVE_PYTEST", False)

    def fake_run(argv, **kw):
        return types.SimpleNamespace(returncode=1, stdout=_suite_stdout(), stderr="")

    monkeypatch.setattr(mutate.subprocess, "run", fake_run)
    assert mutate.baseline() == 1
    out = capsys.readouterr().out
    assert "does not pass on an UNMUTATED copy" in out
    assert "test_x.py::test_y" in out, out
    assert "AssertionError: boom" in out, out
    assert "\x1b[" not in out


def test_c1_failure_report_keeps_each_mark_with_its_lines():
    mutate = _mutate()
    assert hasattr(mutate, "failure_report"), "the baseline has no way to keep a ✗ with its lines"
    report = mutate.failure_report(_suite_stdout())
    assert report[0] == "✗ tests/ fails, collects nothing, or no longer runs"
    assert report[1].strip() == "FAILED tests/test_x.py::test_y - AssertionError: boom"
    assert len(report) == 32
    assert not any("later check" in ln for ln in report)
    assert mutate.failure_report("  ✓ fine\n  — skipped\n") == []


def test_c1_fast_layer_prints_pytests_failed_lines_before_its_tail():
    with open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8") as fh:
        src = fh.read()
    start = src.index('    bad "tests/ fails, collects nothing')
    block = src[start:src.index("\n  fi\n", start)]
    pytest_out = "\n".join(["FAILED tests/test_x.py::test_y - AssertionError: boom"]
                           + ["filler %d" % i for i in range(20)] + ["1 failed, 40 passed"])
    script = "bad() { printf '  ✗ %s\\n' \"$1\"; }\n" + block + "\n"
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                       env=dict(os.environ, PYTEST_OUT=pytest_out), timeout=30)
    assert r.returncode == 0, r.stderr
    assert "      FAILED tests/test_x.py::test_y - AssertionError: boom" in r.stdout, r.stdout


# ── C3: the fast layer run N times under a shard's load ──────────────────────

_FLAKY = '''import os

COUNTER = {counter!r}


def test_sometimes():
    with open(COUNTER, "a") as fh:
        fh.write("x")
    assert os.path.getsize(COUNTER) != {bad}, "boom: the run that goes red"


def test_steady():
    assert True
'''


def _tree(tmp_path, bad):
    """A copy of mutate.py with a two-test `tests/` and a quick stand-in suite."""
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    (tree / "tests").mkdir()
    with open(MUTATE, encoding="utf-8") as fh:
        (tree / "scripts" / "mutate.py").write_text(fh.read(), encoding="utf-8")
    (tree / "scripts" / "verify_install.sh").write_text(
        "#!/usr/bin/env bash\necho load >> %s\nsleep 1\n" % shlex.quote(str(tmp_path / "load")),
        encoding="utf-8")
    (tree / "tests" / "test_flaky.py").write_text(
        _FLAKY.format(counter=str(tmp_path / "counter"), bad=bad), encoding="utf-8")
    return tree


def _flake(tree):
    # Its own temporary directory: the logs it keeps have fixed names, and one
    # another user left in /tmp cannot be written over. And PYTHONPATH made
    # absolute: it runs pytest from another directory, where the relative path
    # of the "Test first" sandbox finds none.
    env = dict(os.environ, TMPDIR=str(tree.parent))
    if env.get("PYTHONPATH"):
        env["PYTHONPATH"] = os.pathsep.join(
            os.path.abspath(p) for p in env["PYTHONPATH"].split(os.pathsep))
    return subprocess.run([sys.executable, str(tree / "scripts" / "mutate.py"),
                           "--flake-check", "3", "--fast-layer", "--jobs", "1"],
                          capture_output=True, text=True, timeout=300, env=env)


def test_c3_fast_layer_names_the_test_that_fails_one_run_in_three(tmp_path):
    r = _flake(_tree(tmp_path, bad=2))
    out = r.stdout + r.stderr
    assert r.returncode != 0, out
    assert "1/3" in out and "tests/test_flaky.py::test_sometimes" in out, out
    assert "boom: the run that goes red" in out, out
    assert "test_steady" not in out, out
    assert (tmp_path / "load").exists(), "no unmutated suite ran alongside: there was no load"


def test_c3_fast_layer_on_a_green_copy_says_every_run_passed(tmp_path):
    r = _flake(_tree(tmp_path, bad=-1))
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "3/3" in out, out


# ── The 50 runs in CI, in a job of their own (#214, #233) ───────────────────────

WORKFLOW = os.path.join(ROOT, ".github", "workflows", "mutations.yml")

# Measured, not estimated, in shard 8 of
# https://github.com/DiluxOne/dilux-agentic-workflow/actions/runs/52661625959:
# the second round of tests/ ended 13 minutes after the first. A round is two
# runs, the default --jobs on GitHub's runners.
ROUND_MINUTES = 13
RUNS_A_ROUND = 2
SPARE_MINUTES = 15


def _load_job(path=WORKFLOW):
    """`(jobs, runs of each, the job)`: the one job that runs the fast layer."""
    import yaml
    with open(path, encoding="utf-8") as fh:
        jobs = yaml.safe_load(fh)["jobs"]
    under = [j for j in jobs.values() if any("--fast-layer" in str(s.get("run", ""))
                                             for s in j["steps"])]
    assert len(under) == 1, "%d jobs run the fast layer, not one" % len(under)
    text = "\n".join(str(s.get("run", "")) for s in under[0]["steps"])
    runs = re.findall(r"--flake-check\s+(\d+)", text)
    assert len(runs) == 1 and "--jobs" not in text, text
    (entries,) = under[0]["strategy"]["matrix"].values()
    return len(entries), int(runs[0]), under[0]


def _check_fits_the_limit(runs, job):
    """2 runs are one round, and what is left of the limit is for a slow runner."""
    total = -(-runs // RUNS_A_ROUND) * ROUND_MINUTES
    assert total <= job["timeout-minutes"] - SPARE_MINUTES, (
        "%d runs of tests/ take %d minutes, of a limit of %d" % (runs, total, job["timeout-minutes"]))


def test_214_the_jobs_times_the_runs_of_each_are_50_and_one_fits_its_limit():
    jobs, runs, job = _load_job()
    assert jobs * runs == 50, "%d jobs of %d runs are not 50 runs" % (jobs, runs)
    _check_fits_the_limit(runs, job)
    assert _mutate().RUNNER_JOBS == RUNS_A_ROUND, "mutate.py's default --jobs in CI moved"


OLD_SPLIT_FAULT = "the fast layer's 50 runs in CI go back to 5 in each of 10 jobs"


def test_214_the_fault_that_puts_the_old_split_back_applies_and_is_caught(tmp_path):
    jobs, runs, job = _load_job()
    if (jobs, runs) == (10, 5):
        # The fault is in this tree already, so its anchors are gone, and a red
        # for that would be the fault catching itself: the test above catches it.
        # What is left to ask is asked of the tree as it is, never skipped,
        # because "Test first" takes a skipped test for a broken run.
        with pytest.raises(AssertionError, match="take 39 minutes"):
            _check_fits_the_limit(runs, job)
        return
    faults = [fault for label, fault in _mutate().MUTATIONS if label == OLD_SPLIT_FAULT]
    assert len(faults) == 1, "%d faults put the old split back, not one" % len(faults)
    copy = tmp_path / ".github" / "workflows" / "mutations.yml"
    copy.parent.mkdir(parents=True)
    shutil.copy(WORKFLOW, str(copy))
    assert faults[0](str(tmp_path)) is None
    jobs, runs, job = _load_job(str(copy))
    assert (jobs, runs) == (10, 5)
    # Its runs still add up to 50; what they no longer do is fit.
    with pytest.raises(AssertionError, match="take 39 minutes"):
        _check_fits_the_limit(runs, job)
