"""A fault is judged by what is known to catch it, not by the whole suite (#233).

Each fault of `scripts/mutate.py` paid for the whole suite, about 345 hours a
run, and which check caught it was thrown away with the run. Its catchers are
lines of `scripts/catchers.d/` now, and only they run in the mutated copy. These
drive the real runner over the small tree of `tests/fault_kit.py`.
"""
import os

import pytest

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


# ── C3: when no catcher goes red, the whole suite answers ────────────────────

def test_c3_the_whole_suite_catches_it_and_the_run_prints_the_line_to_write(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a")), ("c breaks", kit.fault("c"))],
                    [kit.test_line("a breaks", "test_b"), kit.test_line("c breaks", "test_b")])
    r = kit.run(tree)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "2/2 faults caught" in r.stdout
    # The first a test catches, the second only a check of the suite does.
    for line in (kit.test_line("a breaks", "test_a"),
                 kit.check_line("c breaks", "beta", "the flag c is broken")):
        assert line in r.stdout.splitlines(), r.stdout
        with open(str(tree / "scripts" / "catchers.d" / "1.txt"), "a") as fh:
            fh.write(line + "\n")
    # …and the lines work: with them the whole suite is not asked again.
    r = kit.run(tree)
    assert r.returncode == 0 and "2/2 faults caught" in r.stdout, r.stdout
    assert "whole suite" not in r.stdout, r.stdout


def test_c3_what_nothing_catches_survived_and_the_run_is_red(tmp_path):
    tree = kit.make(tmp_path, [("d breaks", kit.fault("d"))], [kit.test_line("d breaks", "test_a")])
    r = kit.run(tree)
    assert r.returncode == 1, r.stdout
    assert "← SURVIVED" in r.stdout and "0/1 faults caught" in r.stdout, r.stdout
    assert {"alpha", "beta", "test_a", "test_b"} <= set(kit.ran(tree, injected=True))


def test_c3_a_suite_already_red_answers_nothing(tmp_path):
    # c is broken in the tree itself: the catcher is green, and so is its baseline,
    # and the whole suite would go red for every fault it is asked about.
    tree = kit.make(tmp_path, [("d breaks", kit.fault("d"))], [kit.test_line("d breaks", "test_a")])
    kit.write(tree, "product/flags.txt", "a=1\nb=1\nc=0\nd=1\n")
    r = kit.run(tree)
    assert r.returncode == 1, r.stdout
    assert "does not pass on an UNMUTATED copy" in r.stdout and "0/0 faults caught" in r.stdout, r.stdout



def test_c3_a_line_that_does_not_work_alone_is_not_proposed(tmp_path):
    # test_b goes red only after test_a ran: alone it says nothing of the fault.
    tree = kit.make(tmp_path, [("d breaks", kit.fault("d"))])
    kit.write(tree, "tests/test_flags.py", kit.TESTS.replace(
        'def test_b():\n', 'def test_b():\n    assert "d=1" in flags("x") or not SEEN\n').replace(
        'def test_a():\n', 'SEEN = []\n\n\ndef test_a():\n    SEEN.append(1)\n'))
    r = kit.run(tree)
    assert r.returncode == 0 and "1/1 faults caught" in r.stdout, r.stdout
    assert "no single check of it goes red alone" in r.stdout and "The line to write" not in r.stdout
    r = kit.run(tree, "--write-catchers", "--issue", "7")
    assert r.returncode == 1 and "no single check of it goes red alone" in r.stdout, r.stdout

def test_c3_the_whole_suites_baseline_is_paid_only_where_its_answer_is_used(tmp_path):
    faults = [("a breaks", kit.fault("a")), ("b breaks", kit.fault("b"))]
    tree = kit.make(tmp_path, faults, [kit.test_line("a breaks", "test_a")])
    assert kit.run(tree, "--only", "1").returncode == 0
    assert "beta" not in kit.ran(tree, injected=False)
    r = kit.run(tree, "--only", "2")   # no line: the whole suite, and first with no fault
    assert r.returncode == 0 and kit.test_line("b breaks", "test_b") in r.stdout.splitlines(), r.stdout
    assert "beta" in kit.ran(tree, injected=False)


def test_c3_write_catchers_finds_the_missing_lines_and_writes_them(tmp_path):
    faults = [("a breaks", kit.fault("a")), ("c breaks", kit.fault("c")), ("b breaks", kit.fault("b"))]
    tree = kit.make(tmp_path, faults, [kit.test_line("b breaks", "test_b")])
    assert kit.run(tree, "--write-catchers").returncode != 0, "it wrote with no --issue"
    r = kit.run(tree, "--write-catchers", "--issue", "7")
    assert r.returncode == 0, r.stdout + r.stderr
    assert kit.read(tree, "scripts/catchers.d/7.txt").splitlines() == [
        kit.test_line("a breaks", "test_a"), kit.check_line("c breaks", "beta", "the flag c is broken")]
    r = kit.run(tree)
    assert r.returncode == 0 and "whole suite" not in r.stdout, r.stdout
    assert "nothing to write" in kit.run(tree, "--write-catchers", "--issue", "7").stdout


def test_c3_the_lines_the_shards_found_are_joined_by_the_same_reader(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a")), ("c breaks", kit.fault("c"))])
    parts = tree.parent / "parts"
    parts.mkdir()
    for i in ("2", "1"):
        r = kit.run(tree, "--only", i, "--found", str(parts / (i + ".txt")))
        assert r.returncode == 0, r.stdout + r.stderr
    r = kit.run(tree, "--join-catchers", str(parts))
    assert r.returncode == 0 and r.stdout.splitlines() == [
        kit.test_line("a breaks", "test_a"),
        kit.check_line("c breaks", "beta", "the flag c is broken")], r.stdout + r.stderr
    (parts / "3.txt").write_text("a breaks\ttest\ttests/test_flags.py::test_gone\n")
    r = kit.run(tree, "--join-catchers", str(parts))
    assert r.returncode != 0 and "3.txt:1" in r.stderr, r.stderr


def test_c3_a_catcher_that_hangs_answers_nothing_and_the_run_goes_on(tmp_path):
    """A test, and a unit, still running at the limit. It is no kill, since nothing
    looked and said no, and the faults beside it keep their answer."""
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a")), ("c breaks", kit.fault("c")),
                               ("d breaks", kit.fault("d"))],
                    [kit.test_line("a breaks", "test_a"), kit.test_line("d breaks", "test_b"),
                     kit.check_line("c breaks", "beta", "the flag c is broken")])

    def swap(rel, old, new):
        text = kit.read(tree, rel)
        assert text.count(old) == 1, (rel, old)
        kit.write(tree, rel, text.replace(old, new))
    # What hangs is a child of the unit's shell, which holds its output open.
    swap("scripts/verify_install.sh", 'echo "beta $SEEN" >> "$KIT_LOG"',
         'case "$SEEN" in *c=0*) sleep 60 ;; esac')
    swap("tests/test_flags.py", "def test_b():\n",
         'def test_b():\n    if "d=0" in flags("test_b"):\n        __import__("time").sleep(60)\n')
    swap("scripts/mutate.py", "\nANSWER_LIMIT_MINUTES = 40\n", "\nANSWER_LIMIT_MINUTES = 0.2\n")
    r = kit.run(tree)
    assert r.returncode == 1 and "1/1 faults caught" in r.stdout, r.stdout + r.stderr
    said = r.stdout[r.stdout.index("These have no answer:"):]
    assert "2. c breaks: verify_install.sh --unit beta did not answer in 0.2 minutes" in said, said
    assert "3. d breaks: pytest tests/test_flags.py::test_b did not answer in 0.2 minutes" in said, said
    # And with no fault, it is refused by its name before anything is injected.
    kit.write(tree, "product/flags.txt", "a=1\nb=1\nc=0\nd=0\n")
    kit.write(tree, "scripts/mutate.py", kit.read(tree, "scripts/mutate.py").replace(
        '"c=1", "c=0"', '"c=0", "c=2"').replace('"d=1", "d=0"', '"d=0", "d=2"').replace(
            "\nANSWER_LIMIT_MINUTES = 0.2\n", "\nANSWER_LIMIT_MINUTES = 0.05\n"))
    r = kit.run(tree)
    assert r.returncode == 1 and "Injecting" not in r.stdout, r.stdout + r.stderr
    assert r.stdout.count("with no fault injected, ") == 3, r.stdout
    assert "beta: the flag c is broken" in r.stdout and "test_flags.py::test_b" in r.stdout, r.stdout


def test_c3_a_catcher_that_hangs_does_not_undo_a_red_already_given(tmp_path):
    """One red is a kill: a test that hangs after it says nothing against it, and
    neither does a check found by the whole suite that hangs when it is asked alone."""
    both = "multi(%s, %s)" % (kit.fault("a"), kit.fault("d"))
    tree = kit.make(tmp_path, [("a and d break", both), ("c breaks", kit.fault("c"))],
                    [kit.test_line("a and d break", "test_a"),
                     kit.test_line("a and d break", "test_b")])
    for rel, old, new in (
            ("tests/test_flags.py", "def test_b():\n",
             'def test_b():\n    if "d=0" in flags("test_b"):\n        __import__("time").sleep(60)\n'),
            ("scripts/verify_install.sh", 'echo "beta $SEEN" >> "$KIT_LOG"',
             'case "${DAW_STOP_ON_FIRST_FAILURE:-}$SEEN" in 1*) ;; *c=0*) sleep 60 ;; esac'),
            ("scripts/mutate.py", "\nANSWER_LIMIT_MINUTES = 40\n", "\nANSWER_LIMIT_MINUTES = 0.2\n")):
        text = kit.read(tree, rel)
        assert text.count(old) == 1, (rel, old)
        kit.write(tree, rel, text.replace(old, new))
    r = kit.run(tree)
    assert r.returncode == 0 and "2/2 faults caught" in r.stdout, r.stdout + r.stderr
    # Said, and not as a line that stayed green: nobody knows what it would answer.
    assert "pytest tests/test_flags.py::test_b did not answer in 0.2 minutes" in r.stdout, r.stdout
    assert "stale:" not in r.stdout, r.stdout
    assert "no single check of it goes red alone" in r.stdout and "The line to write" not in r.stdout


def test_c3_no_test_goes_red_for_the_anchor_the_fault_itself_replaced(tmp_path):
    """Four tests asked `--check-anchors` of the tree they ran in. In a mutated copy
    it is red whatever the fault is, so `tests/` caught them all and none survived."""
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a"))])
    (tree / ".git").mkdir()
    assert kit.every_fault_applies(tree) is True
    kit.write(tree, "product/flags.txt", "a=0\n")
    with pytest.raises(AssertionError, match="no longer apply"):
        kit.every_fault_applies(tree)
    # The copy `mutate.py` makes: the same tree, with no `.git`.
    (tree / ".git").rmdir()
    assert kit.every_fault_applies(tree) is False
    # And nothing in tests/ asks it another way: here it is asked of small trees.
    here = os.path.dirname(os.path.abspath(__file__))
    asking = []
    for name in sorted(os.listdir(here)):
        if name.endswith(".py"):
            with open(os.path.join(here, name), encoding="utf-8") as fh:
                asking += [name] if '"--check-anchors"' in fh.read() else []
    assert asking == ["fault_kit.py", "test_fault_catchers.py"], asking


# ── C4: a catcher that is red with no fault ──────────────────────────────────

def test_c4_a_test_already_red_stops_its_shard_before_anything_is_injected(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a")), ("b breaks", kit.fault("b"))],
                    [kit.test_line("a breaks", "test_a"), kit.test_line("b breaks", "test_b")])
    kit.write(tree, "product/flags.txt", "a=1\nb=2\nc=1\nd=1\n")
    kit.write(tree, "scripts/mutate.py", kit.read(tree, "scripts/mutate.py").replace('"b=1"', '"b=2"'))
    r = kit.run(tree, "--shard", "1/1")
    assert r.returncode == 1, r.stdout
    assert "tests/test_flags.py::test_b" in r.stdout and "Nothing was injected" in r.stdout, r.stdout
    assert "tests/test_flags.py::test_a" not in r.stdout, "it names a catcher that is green"
    assert "Injecting" not in r.stdout and "caught  (" not in r.stdout, r.stdout


def test_c4_a_unit_already_red_names_the_check(tmp_path):
    tree = kit.make(tmp_path, [("c breaks", kit.fault("d"))],
                    [kit.check_line("c breaks", "beta", "the flag c is broken")])
    kit.write(tree, "product/flags.txt", "a=1\nb=1\nc=0\nd=1\n")
    r = kit.run(tree, "--shard", "1/1")
    assert r.returncode == 1 and "beta: the flag c is broken" in r.stdout, r.stdout
    assert "Injecting" not in r.stdout, r.stdout


def test_c4_a_test_that_does_not_run_catches_nothing(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a"))], [kit.test_line("a breaks", "test_a")])
    kit.write(tree, "tests/test_flags.py", "import pytest\n" + kit.TESTS.replace(
        "def test_a", '@pytest.mark.skip(reason="not here")\ndef test_a'))
    r = kit.run(tree, "--shard", "1/1")
    assert r.returncode == 1 and "test_flags.py::test_a" in r.stdout, r.stdout
    assert "Injecting" not in r.stdout, r.stdout


# ── C5: a new fault comes with its line ──────────────────────────────────────

def test_c5_a_fault_the_change_adds_with_no_line_is_red_and_says_the_command(tmp_path):
    old, new = ("a breaks", kit.fault("a")), ("c breaks", kit.fault("c"))
    tree = kit.make(tmp_path, [old])
    kit.base_branch(tree)
    r = kit.run(tree, "--check-anchors", "--base", "base")
    assert r.returncode == 0, "red for a fault the base already had with no line: " + r.stdout
    kit.write(tree, "scripts/mutate.py", kit.with_list(kit.read(tree, "scripts/mutate.py"), [new, old]))
    kit.commit(tree)
    r = kit.run(tree, "--check-anchors", "--base", "base")
    assert r.returncode == 1 and "c breaks" in r.stdout and "a breaks" not in r.stdout, r.stdout
    assert "scripts/mutate.py --write-catchers --issue" in r.stdout and "--only 1" in r.stdout, r.stdout
    # The command it says writes the line, and then it is green.
    assert kit.run(tree, "--write-catchers", "--issue", "7", "--only", "1").returncode == 0
    r = kit.run(tree, "--check-anchors", "--base", "base")
    assert r.returncode == 0, r.stdout


def test_c5_with_no_base_named_it_takes_the_pull_requests_or_main(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a"))])
    r = kit.run(tree, "--check-anchors")
    assert r.returncode == 0 and "no base branch to compare with" in r.stdout, r.stdout
    kit.base_branch(tree)
    kit.write(tree, "scripts/mutate.py", kit.with_list(
        kit.read(tree, "scripts/mutate.py"), [("c breaks", kit.fault("c"))]))
    kit.commit(tree)
    assert "no base branch to compare with" in kit.run(tree, "--check-anchors").stdout
    kit.git(tree, "update-ref", "refs/remotes/origin/release", "base")
    assert kit.run(tree, "--check-anchors", GITHUB_BASE_REF="release").returncode == 1
    kit.git(tree, "update-ref", "refs/remotes/origin/main", "base")
    assert kit.run(tree, "--check-anchors").returncode == 1
    r = kit.run(tree, "--check-anchors", "--base", "nowhere")
    assert r.returncode != 0 and "--base nowhere" in r.stderr, r.stdout + r.stderr


def test_c5_two_faults_with_one_description_are_refused(tmp_path):
    tree = kit.make(tmp_path, [("a breaks", kit.fault("a")), ("a breaks", kit.fault("b"))])
    r = kit.run(tree, "--check-anchors")
    assert r.returncode == 1 and "has the description of mutation 1" in r.stdout, r.stdout
