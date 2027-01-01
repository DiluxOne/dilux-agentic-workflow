"""The verdict of `scripts/verify_install.sh` names what failed and what did not
run right before its counts (#270): a log cut to its end, which is what the
engine quotes on a pull request, says which check it was.

The suite here is the real one's `ok`, `bad` and `skip`, its units' account and
its verdict, over checks of its own; the real suite says it too, one unit alone.
"""
import importlib.util
import os
import re
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")
COLOUR = re.compile(r"\033\[[0-9;]*m")


def between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


def module(name):
    spec = importlib.util.spec_from_file_location(
        "%s_270" % name, os.path.join(ROOT, "scripts", name + ".py"))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def verdict(tmp_path, *checks):
    """(exit code, the lines printed) of a suite that runs CHECKS, as many as it owes."""
    with open(SUITE, encoding="utf-8") as fh:
        real = fh.read()
    path = tmp_path / "suite.sh"
    path.write_text("\n".join([
        "set -uo pipefail", 'SELF="$1"', 'UNITS="only:%d"' % len(checks),
        between(real, "FAILS=0\n", "have() {"), "set --",
        between(real, "# ── units: begin ──", "# ── units: end ──"),
        "if unit only; then", ":", *checks, "fi", "settle_units",
        real[real.index("\n# ── Verdict ──"):]]), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "DAW_STOP_ON_FIRST_FAILURE"}
    out = subprocess.run([shutil.which("bash"), str(path), ROOT], capture_output=True, text=True,
                         timeout=60, env=env)
    assert not out.stderr, out.stderr
    return out.returncode, COLOUR.sub("", out.stdout).splitlines()


def test_c7_what_failed_and_what_did_not_run_are_named_right_before_the_counts(tmp_path):
    code, lines = verdict(tmp_path, 'bad "claude is missing"', 'skip "pytest is not installed"',
                          *['ok "check %d"' % n for n in range(60)])
    assert code == 1
    assert lines[-4:] == ["  did not run: pytest is not installed", "  FAILED: claude is missing",
                          "1 of 62 checks did not run.", "1 of 62 checks FAILED."], lines[-8:]


def test_c7_each_one_has_its_line(tmp_path):
    _code, lines = verdict(tmp_path, 'bad "first"', 'skip "second"', 'ok "third"', 'bad "fourth"',
                           'skip "second"')
    assert lines[-6:-2] == ["  did not run: second", "  did not run: second", "  FAILED: first",
                            "  FAILED: fourth"], lines[-8:]


def test_c7_only_what_there_is_is_listed(tmp_path):
    for check, line in (('bad "x"', "  FAILED: x"), ('skip "x"', "  did not run: x")):
        code, lines = verdict(tmp_path, check, 'ok "y"')
        assert code == 1 and [ln for ln in lines if ": " in ln] == [line], lines


def test_c7_a_name_of_several_lines_gives_its_first(tmp_path):
    _code, lines = verdict(tmp_path, "bad $'the name\\nand what it printed: 100%s'")
    assert lines[-2:] == ["  FAILED: the name", "1 of 1 checks FAILED."], lines[-5:]


def test_c7_a_run_with_neither_prints_no_list(tmp_path):
    code, lines = verdict(tmp_path, 'ok "one"', 'ok "two"')
    assert code == 0
    assert lines[-2].startswith("────") and lines[-1] == "2/2 checks passed.", lines
    assert not [ln for ln in lines if "FAILED" in ln or "did not run" in ln], lines


def test_c7_a_check_named_in_the_verdict_is_not_read_as_a_second_one(tmp_path):
    # Every ✗ of a run is a check that went red to these two readers.
    _code, lines = verdict(tmp_path, 'bad "claude is missing — the checks would skip"')
    printed = "\n".join(lines)
    red = [first for first, _whole in module("catchers").reds(printed)]
    assert red == ["claude is missing — the checks would skip"], red
    red = [line for line in module("mutate").failure_report(printed) if line.startswith("✗")]
    assert red == ["✗ claude is missing — the checks would skip"], red
