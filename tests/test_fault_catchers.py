"""A fault is judged by what is known to catch it, not by the whole suite (#233).

Each fault of `scripts/mutate.py` paid for the whole suite, about 345 hours a
run, and which check caught it was thrown away with the run. Its catchers are
lines of `scripts/catchers.d/` now, and only they run in the mutated copy. These
drive the real runner over the small tree of `tests/fault_kit.py`.
"""
import os

import fault_kit as kit


def test_c1_only_the_test_the_line_names_runs_in_the_mutated_copy(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a")), ("b breaks", kit.fault("b"))],
                    [kit.test_line("a breaks", "test_a"), kit.test_line("b breaks", "test_b")])
    r = kit.run(tree, "--only", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1/1 faults caught  (100%)" in r.stdout, r.stdout
    assert kit.ran(tree, injected=True) == ["test_a"], "more than the catcher ran"
    # And with no fault: the catcher's own baseline, not the suite's.
    assert kit.ran(tree, injected=False) == ["test_a"]


def test_c1_a_fault_may_name_several_catchers_and_one_red_is_a_kill(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a"))],
                    [kit.test_line("a breaks", "test_a"), kit.test_line("a breaks", "test_b")])
    r = kit.run(tree, "--only", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1/1 faults caught" in r.stdout
    assert sorted(kit.ran(tree, injected=True)) == ["test_a", "test_b"]
    stale = [ln for ln in r.stdout.splitlines() if "stale" in ln]
    assert len(stale) == 1 and stale[0].endswith("test_flags.py::test_b"), r.stdout


def test_c1_a_line_that_says_nothing_usable_is_refused_with_its_place(tmp_path):
    good = kit.test_line("a breaks", "test_a")
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a"))], [good])
    for bad, why in (
            (kit.test_line("nobody's fault", "test_a"), "no fault of scripts/mutate.py"),
            (kit.test_line("a breaks", "test_gone"), "has no `def test_gone`"),
            ("a breaks\ttest\ttests/../tests/test_flags.py::test_a", "is not a pytest id"),
            ("a breaks\ttest\t--collect-only", "is not a pytest id"),
            ("a breaks\ttest\ttests/test_none.py::test_a", "there is no test file"),
            (kit.check_line("a breaks", "gamma", "the flag a is broken"), "not a unit"),
            (kit.check_line("a breaks", "beta", "the flag a is broken"), "has no check that says"),
            ("a breaks test_a", "is not `<fault>"), (good, "already in")):
        kit.write(tree, "scripts/catchers.d/2.txt", bad + "\n")
        r = kit.run(tree, "--check-anchors")
        assert r.returncode == 1 and why in r.stdout and "catchers.d/2.txt" in r.stdout, (bad, r.stdout)
    os.remove(str(tree / "scripts" / "catchers.d" / "2.txt"))
    kit.write(tree, "scripts/catchers.d/notes.md", "x\n")
    assert "only <issue>.txt" in kit.run(tree, "--check-anchors").stdout
