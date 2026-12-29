"""Issue #198: tests/test_autonomy_policy.py must agree with the engine's current rules.

With a checkout of DiluxOne/.github in `.dx-central` (v7.66.4), the file's
tests asserted rules the engine's `decide()` no longer has ("a person merges
it" for a control or a widening, "above the lane's" for a cap), so
`make pre-pr` failed on main. The reporter expects every test of the file to
pass with the engine's current answers (and, with no checkout, to pass too).
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_autonomy_policy_tests_all_pass_with_the_engines_current_rules():
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_autonomy_policy.py"],
        cwd=ROOT, capture_output=True, text=True, timeout=600,
    )
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-1000:]
