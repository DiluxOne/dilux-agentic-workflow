"""A pull request runs the faults its change can alter the answer of (#233).

`--changed` ran the whole list for any change to `scripts/mutate.py`, so every
pull request that added a fault paid for all of them. `--select` compares the
list with the base branch's one by one, over a git repository made here from the
small tree of `tests/fault_kit.py`.
"""
import pytest

import fault_kit as kit

FAULTS = [("a breaks", kit.fault("a")),
          ("b breaks", kit.fault("b")),
          ("c breaks", 'edit("product/other.txt", "c", "x")'),
          ("no line", 'edit("product/third.txt", "d", "x")'),
          ("the runner breaks", 'edit("scripts/mutate.py", "def judge(", "def judge_(")'),
          ("a file goes", 'multi(delete("product/fourth.txt"), delete("product/folder"))'),
          ("the helper's", 'json_edit("product/fifth.json", _drop_gate)')]
LINES = [kit.test_line("a breaks", "test_a"), kit.check_line("b breaks", "alpha", "the flag a is broken"),
         kit.check_line("c breaks", "beta", "the flag c is broken"),
         kit.test_line("the runner breaks", "test_b"), kit.test_line("a file goes", "test_b"),
         kit.test_line("the helper's", "test_b")]
A, B, C, BARE, RUNNER, GONE, HELPER = range(1, 8)
ALL = list(range(1, len(FAULTS) + 1))


@pytest.fixture
def tree(tmp_path):
    tree = kit.make(tmp_path, FAULTS, LINES)
    kit.write(tree, "tests/test_other.py", "def test_nothing():\n    pass\n")
    for rel in ("other.txt", "third.txt", "fourth.txt", "fifth.json", "folder/in.txt"):
        kit.write(tree, "product/" + rel, "c d\n")
    kit.base_branch(tree)
    return tree


def selected(tree, base="base"):
    r = kit.run(tree, "--select", "--base", base)
    assert r.returncode == 0, r.stdout + r.stderr
    return [int(n) for n in r.stdout.splitlines()]


def change(tree, rel, *swaps):
    text = kit.read(tree, rel)
    for old, new in swaps:
        assert text.count(old) >= 1, (rel, old)
        text = text.replace(old, new, 1)
    kit.write(tree, rel, text)
    kit.commit(tree)


def set_list(tree, faults):
    kit.write(tree, "scripts/mutate.py", kit.with_list(kit.read(tree, "scripts/mutate.py"), faults))


def test_c6_adding_a_fault_and_its_line_selects_exactly_that_one(tree):
    # First in the list, so every number moves: the comparison is by description.
    set_list(tree, [("d breaks", kit.fault("d"))] + FAULTS)
    kit.write(tree, "scripts/catchers.d/2.txt", kit.test_line("d breaks", "test_a") + "\n")
    kit.commit(tree)
    assert selected(tree) == [1]


def test_c6_a_test_file_selects_the_faults_it_catches(tree):
    change(tree, "tests/test_flags.py", ("def test_a():\n", "def test_a():\n    # touched\n"))
    assert selected(tree) == [A, RUNNER, GONE, HELPER]


def test_c6_nothing_a_fault_names_selects_none(tree):
    assert selected(tree) == []
    change(tree, "tests/test_other.py", ("pass", "assert True"))
    assert selected(tree) == []


def test_c6_a_file_selects_every_fault_that_breaks_it_whatever_the_piece(tree):
    change(tree, "product/other.txt", ("c d", "c e"))
    assert selected(tree) == [C]
    change(tree, "product/folder/in.txt", ("c d", "c e"))   # the second piece of a multi()
    assert selected(tree) == [C, GONE]
    change(tree, "product/third.txt", ("c d", "d"))
    assert selected(tree) == [C, BARE, GONE]


def test_c6_a_unit_selects_what_it_catches_and_the_shared_code_every_units(tree):
    suite = "scripts/verify_install.sh"
    change(tree, suite, ('ok "c holds"', 'ok "c still holds"'))
    assert selected(tree) == [C]
    change(tree, suite, ("FAILS=0; CHECKS=0", "FAILS=0;  CHECKS=0"))
    assert selected(tree) == [B, C]


def test_c6_a_changed_fault_a_changed_line_and_a_changed_helper_are_selected(tree):
    faults = list(FAULTS)
    faults[BARE - 1] = ("no line", 'edit("product/third.txt", "d", "y")')
    set_list(tree, faults)
    kit.commit(tree)
    assert selected(tree) == [BARE]
    change(tree, "scripts/catchers.d/1.txt", (kit.test_line("a breaks", "test_a"),
                                              kit.test_line("a breaks", "test_b")))
    assert selected(tree) == [A, BARE]
    change(tree, "scripts/mutate.py", ('["VERIFY->CLOSEOUT"]["gates"] = []',
                                       '["VERIFY->CLOSEOUT"]["gates"] = [1]'))
    # The helper is code outside the list too, so what breaks the runner goes with it.
    assert selected(tree) == [A, BARE, RUNNER, HELPER]


def test_c6_a_base_git_does_not_find_is_refused(tree):
    r = kit.run(tree, "--select", "--base", "nowhere")
    assert r.returncode != 0 and not r.stdout and "--base nowhere" in r.stderr
    r = kit.run(tree, "--select", "--base", "--output=x")
    assert r.returncode != 0 and not r.stdout


def test_c6_a_selection_is_what_the_run_and_the_plan_take(tree):
    # An empty one is an answer, never a red run or an empty matrix (GitHub refuses it).
    r = kit.run(tree, "--plan-shards", "--faults", "")
    assert r.stdout.splitlines() == ["mutations-shards=[1]", "mutations-count=1"], r.stderr
    r = kit.run(tree, "--shard", "1/1", "--faults", "")
    assert r.returncode == 0 and "injects nothing" in r.stdout, r.stdout + r.stderr
    r = kit.run(tree, "--shard", "1/1", "--faults", "%d,%d" % (B, A))
    assert r.returncode == 0 and "Injecting 2 faults" in r.stdout, r.stdout + r.stderr
    for argv in (["--faults", "99"], ["--faults", "1,x"], ["--shard", "1/2", "--faults", "1"],
                 ["--shard", "2/1"], ["--only"], ["--only", "99"], ["--only", "1", "--faults", "1"]):
        r = kit.run(tree, *argv)
        assert r.returncode != 0 and "Injecting" not in r.stdout, argv


# ── C7: a change to how a fault is judged runs the whole list ────────────────

@pytest.mark.parametrize("rel, old, new", [
    ("scripts/mutate.py", "        if red:\n", "        if red or 0:\n"),
    ("scripts/mutate.py", "returncode not in (0, 5)", "returncode not in (0,)"),
    ("scripts/mutate.py", "        s = open(p, encoding=\"utf-8\").read()\n        if old not in s:",
     "        s = open(p, encoding=\"utf-8\").read()\n        if not s:"),
    ("scripts/catchers.py", "size > 0 and", "size >= 0 and"),
])
def test_c7_a_change_to_how_a_fault_is_judged_selects_the_whole_list(tree, rel, old, new):
    change(tree, rel, (old, new))
    assert selected(tree) == ALL


def test_c7_a_comment_or_code_that_does_not_judge_does_not(tree):
    change(tree, "scripts/mutate.py", ("\ndef judge(mutate", "\n# how\ndef judge(mutate"))
    assert selected(tree) == []
    change(tree, "scripts/mutate.py", ("def plan_shards(faults, lines):\n",
                                       "def plan_shards(faults, lines):\n    faults = list(faults)\n"))
    assert selected(tree) == [RUNNER], "the runner changed, and what breaks it was not asked again"


def test_c7_a_base_with_no_lines_at_all_selects_the_whole_list(tree):
    # The change that brought this in: the base judged a fault by the whole suite.
    kit.git(tree, "checkout", "-q", "base")
    kit.git(tree, "rm", "-q", "scripts/catchers.py")
    kit.commit(tree, "as it was")
    kit.git(tree, "checkout", "-q", "-b", "later")
    kit.git(tree, "checkout", "-q", "change", "--", "scripts/catchers.py")
    kit.commit(tree)
    assert selected(tree) == ALL
