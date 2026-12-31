"""Issue #245: a new test file with no measured cost must not stop the shard plan.

The reporter expects `python3 scripts/suite_shards.py --plan` to still answer a number of
shards and exit 0 when `tests/` holds a file `scripts/suite_costs.txt` has no line for, and
to name that file on stderr, instead of refusing with "Split the unit".
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ME = "tests/repro/test_issue_245.py"


def _tree(tmp_path):
    """A copy of the repository's `scripts/` and of the names under `tests/` (the plan only
    reads names), so a new test file can be added without touching the repository."""
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts",
                    ignore=shutil.ignore_patterns("node_modules"))
    for src in (ROOT / "tests").rglob("*.py"):
        rel = src.relative_to(ROOT).as_posix()
        if rel == ME or "__pycache__" in rel:
            continue
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("def test_x():\n    pass\n")
    return tmp_path


def _plan(tree):
    return subprocess.run([sys.executable, str(tree / "scripts" / "suite_shards.py"), "--plan"],
                          capture_output=True, text=True, cwd=str(tree))


def _add(tree, names):
    for name in names:
        (tree / "tests" / name).write_text("def test_x():\n    pass\n")


def test_plan_answers_a_number_of_shards_and_names_a_new_test_file_with_no_measured_cost(tmp_path):
    tree = _tree(tmp_path)
    before = _plan(tree)
    assert before.returncode == 0, before.stderr          # the tree as it is: planned
    _add(tree, ["test_otro.py"])
    after = _plan(tree)
    assert after.returncode == 0, after.stderr
    assert "suite-count=" in after.stdout
    assert "tests/test_otro.py" in after.stderr


def test_plan_answers_a_number_of_shards_with_ten_new_test_files_with_no_measured_cost(tmp_path):
    tree = _tree(tmp_path)
    _add(tree, ["test_otro_%d.py" % i for i in range(10)])
    after = _plan(tree)
    assert after.returncode == 0, after.stderr
    assert "suite-count=" in after.stdout
