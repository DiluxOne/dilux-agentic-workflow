"""The baseline names the test that failed, and the noise is measured (#139).

The suite failed now and then on an unchanged tree, in the fast-layer check of
`verify_install.sh`, and the baseline of `mutate.py` kept only that check's
`✗` line and the last 25 lines of the whole suite: pytest's own words were
lost, and nobody could tell which test it was.
"""
import importlib.util
import os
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
