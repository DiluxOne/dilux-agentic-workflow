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


# ── C2: a check, by its unit and its own words ───────────────────────────────

def test_c2_only_the_unit_of_the_check_runs(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a"))],
                    [kit.check_line("a breaks", "alpha", "the flag a is broken")])
    r = kit.run(tree, "--only", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1/1 faults caught" in r.stdout
    assert kit.ran(tree, injected=True) == ["alpha"], "more than the check's unit ran"
    assert kit.ran(tree, injected=False) == ["alpha"]


def test_c2_another_check_going_red_is_not_the_one_the_line_names(tmp_path):
    # The fault breaks a; the line says b, which is in the same unit and holds.
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a"))],
                    [kit.check_line("a breaks", "alpha", "the flag b is broken: $SEEN")])
    r = kit.run(tree, "--only", "1")
    assert "caught by the whole suite" in r.stdout, (
        "the unit went red for another check, and it was taken for the one named: " + r.stdout)


def test_c2_the_unit_does_not_stop_at_another_checks_red(tmp_path):
    # Both break, a first: the unit has to go on to b, whatever the environment says.
    both = "multi(%s, %s)" % (kit.fault("a"), kit.fault("b"))
    tree = kit.make(tmp_path, [("both break", both)],
                    [kit.check_line("both break", "alpha", "the flag b is broken: $SEEN")])
    r = kit.run(tree, "--only", "1", DAW_STOP_ON_FIRST_FAILURE="1")
    assert "1/1 faults caught" in r.stdout and "whole suite" not in r.stdout, r.stdout
    assert kit.ran(tree, injected=True) == ["alpha"]


def test_c2_a_shared_helpers_text_is_compared_as_it_is_printed():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "catchers_233", os.path.join(kit.ROOT, "scripts", "catchers.py"))
    catchers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(catchers)
    suite = ('have() { bad "${2:-$1} — MISSING"; }\n'
             'if unit one; then\nbad "the gate let $X in"\nbad "the gate let $X in twice"\n'
             'bad "found $(n "$SELF/x")"\nfi\nif unit two; then\nbad "other"\nfi\n')
    red = catchers.reds("  \x1b[31m✗\x1b[0m hooks.json — MISSING\n      why\n  ✓ fine ✗\n"
                        "  ✗ the gate let me\nand you in twice\n")
    assert [r[0] for r in red] == ["hooks.json — MISSING", "the gate let me"]
    assert catchers.says("hooks.json — MISSING", red[0], "one", suite)
    assert not catchers.says("rules.json — MISSING", red[0], "one", suite)
    assert not catchers.says("${2:-$1} — MISSING", red[0], "one", suite), "any label would do"
    # A message whose variable carries a line break, and the more exact of two.
    assert catchers.says("the gate let $X in twice", red[1], "one", suite)
    assert not catchers.says("the gate let $X in", red[1], "one", suite)
    assert not catchers.says("the gate let $X in twice", red[1], "two", suite)
    assert catchers.says("found $(n", ("found 3", "found 3"), "one", suite)
    assert catchers.text_for(red[0], "one", suite) == "hooks.json — MISSING"
    assert catchers.text_for(red[1], "one", suite) == "the gate let $X in twice"
    assert catchers.text_for(("nobody says this", "nobody says this"), "one", suite) is None


def test_c2_the_suite_runs_one_unit_and_refuses_one_it_does_not_pin(tmp_path):
    import subprocess
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a"))])
    suite = str(tree / "scripts" / "verify_install.sh")
    env = dict(os.environ, KIT_LOG=kit.log_of(tree))
    one = subprocess.run(["bash", suite, "--unit", "beta"], capture_output=True, text=True, env=env)
    assert one.returncode == 0 and "c holds" in one.stdout and "a holds" not in one.stdout, one.stdout
    for argv in (["--unit", "gamma"], ["--unit"], ["--unit", "beta", "--shard", "1/2"]):
        out = subprocess.run(["bash", suite, *argv], capture_output=True, text=True, env=env)
        assert out.returncode == 2, (argv, out.stdout)
