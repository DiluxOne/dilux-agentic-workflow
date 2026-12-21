"""The baseline names the test that failed, and the noise is measured (#139).

The suite failed now and then on an unchanged tree, in the fast-layer check of
`verify_install.sh`, and the baseline of `mutate.py` kept only that check's
`✗` line and the last 25 lines of the whole suite: pytest's own words were
lost, and nobody could tell which test it was.
"""
import importlib.util
import os
import shlex
import subprocess
import sys
import types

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
    # A narrow terminal and no `CI` (a sandbox has neither a terminal nor the
    # runner's variables): pytest cuts its FAILED lines to that width, unless
    # `CI` or `BUILD_NUMBER` is set, and the error must still come through whole.
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "BUILD_NUMBER")}
    env["COLUMNS"] = "40"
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


# ── C3: the 50 runs in CI, split across shards, inside the job's time limit ──

def _flake_step():
    import yaml
    with open(os.path.join(ROOT, ".github", "workflows", "mutations.yml"), encoding="utf-8") as fh:
        job = yaml.safe_load(fh)["jobs"]["mutations"]
    steps = [s for s in job["steps"] if "--fast-layer" in str(s.get("run", ""))]
    return job, steps


def test_c3_ci_runs_the_fast_layer_50_times_in_all_split_across_shards():
    """50 runs in all, never 50 in each shard, and the job keeps its limit."""
    import re
    job, steps = _flake_step()
    assert len(steps) == 1, "the mutations job has %d --fast-layer steps, not one" % len(steps)
    step = steps[0]
    runs = re.findall(r"--flake-check\s+(\d+)", step["run"])
    assert len(runs) == 1, step["run"]
    per_shard = int(runs[0])
    cond = str(step.get("if", ""))
    shards = re.findall(r"matrix\.shard\s*<=\s*(\d+)", cond)
    assert shards, "the step runs in every shard, not a few: if: %r" % cond
    assert "pull_request" in cond, "the step runs outside a pull request: if: %r" % cond
    assert int(shards[0]) * per_shard == 50, (shards, per_shard)
    mutate = _mutate()
    assert int(shards[0]) <= mutate.shard_plan(len(mutate.MUTATIONS))["mutations"]
    assert job["timeout-minutes"] == 75, "the job's time limit moved"
    # Two at a time (the default --jobs on a 4-core runner), each run of
    # tests/ well under five minutes even under load, on top of the shard's
    # own target: it has to fit the 75 minutes, or it is split further.
    waves = -(-per_shard // 2)
    assert mutate.SHARD_TARGET_MINUTES["mutations"] + waves * 5 <= 75 - 15


# ── The kill map's baseline asks only what its faults will be asked (#152) ──
#
# The baseline runs tests/ alone after the whole suite because `run_one` takes
# a kill from the fast layer. The kill map never does (`--kill-map` and
# `--no-fast` both skip it), and the whole suite already runs tests/ inside it
# (#173), so that second pass was about five minutes of every kill-map shard
# spent on a question no fault in the shard is asked, and the shards ran into
# their 75 minutes.

def _recording_run(calls):
    def fake_run(argv, **kw):
        calls.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    return fake_run


def test_a_baseline_without_the_fast_layer_does_not_run_tests_alone(tmp_path, monkeypatch):
    mutate = _mutate()
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    monkeypatch.setattr(mutate, "ROOT", str(tree))
    monkeypatch.setattr(mutate, "HAVE_PYTEST", True)
    calls = []
    monkeypatch.setattr(mutate.subprocess, "run", _recording_run(calls))
    assert mutate.baseline(fast=False) == 0
    assert len(calls) == 1 and calls[0][0] == "bash", calls
    calls.clear()
    assert mutate.baseline() == 0
    assert any("pytest" in argv for argv in calls), (
        "the mutations job's baseline no longer asks tests/, and its faults take kills from it")


def _baseline_asked(monkeypatch, tmp_path, *argv):
    mutate = _mutate()
    monkeypatch.setattr(mutate, "HAVE_PYTEST", True)
    monkeypatch.setattr(mutate, "check_anchors", lambda: 0)
    asked = []

    def fake_baseline(fast=True):
        asked.append(fast)
        return 1

    monkeypatch.setattr(mutate, "baseline", fake_baseline)
    monkeypatch.setattr(sys, "argv", ["mutate.py", "--only", "1", *argv])
    assert mutate.main() == 1
    assert len(asked) == 1, asked
    return asked[0]


def test_the_kill_maps_baseline_skips_the_fast_layer_its_faults_skip(monkeypatch, tmp_path):
    kill_map = str(tmp_path / "kill-map.json")
    assert _baseline_asked(monkeypatch, tmp_path, "--no-fast", "--kill-map", kill_map) is False
    assert _baseline_asked(monkeypatch, tmp_path, "--kill-map", kill_map) is False
    assert _baseline_asked(monkeypatch, tmp_path, "--no-fast") is False
    assert _baseline_asked(monkeypatch, tmp_path) is True


# ── The fast layer's pytest finds pytest where its caller did ────────────────
#
# The Test first sandbox installs pytest in `build/dx-py` and puts it on a
# relative PYTHONPATH. The fast layer runs pytest from a copy of the tree in a
# temporary folder, where that relative path names nothing: every run said
# "No module named pytest" and the copy looked red on an unchanged tree.

def test_the_fast_layers_pytest_gets_an_absolute_pythonpath(tmp_path, monkeypatch):
    mutate = _mutate()
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    (tree / "tests").mkdir()
    monkeypatch.setattr(mutate, "ROOT", str(tree))
    here = tmp_path / "caller"
    here.mkdir()
    monkeypatch.chdir(here)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(["build/dx-py", "src", str(tmp_path / "abs")]))
    envs = []

    def fake_run(argv, **kw):
        envs.append(kw.get("env") or dict(os.environ))
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    class FakePopen:
        pid = 0

        def __init__(self, *a, **kw):
            pass

        def poll(self):
            return 0

        def wait(self):
            return 0

    monkeypatch.setattr(mutate.subprocess, "run", fake_run)
    monkeypatch.setattr(mutate.subprocess, "Popen", FakePopen)
    mutate.flake_check_fast(1, 1)
    assert len(envs) == 1, envs
    got = envs[0]["PYTHONPATH"].split(os.pathsep)
    assert got == [str(here / "build" / "dx-py"), str(here / "src"), str(tmp_path / "abs")], got
    assert envs[0]["COLUMNS"] == "100000"
