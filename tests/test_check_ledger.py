"""Every check of the suite is some fault's catcher, or the ledger says why not (#233).

`kill_map_ledger.py` asked it of a map that took a whole run of the suite per
fault. It reads the lines of `scripts/catchers.d/` now: a `bad` that no line names
and the ledger does not list is red, and one in both is red too.
"""
import os
import shutil
import subprocess
import sys

import fault_kit as kit

LEDGER = "docs/CHECKS-THAT-CANNOT-FAIL.md"
UNITS = {"alpha": [("a", "the flag a is broken"), ("b", "the flag b is broken: $SEEN")],
         "beta": [("c", "the flag c is broken"), ("d", "$SEEN lost the flag d")]}
LINES = [kit.check_line("a breaks", "alpha", "the flag a is broken"),
         kit.check_line("b breaks", "alpha", "the flag b is broken: $SEEN"),
         kit.check_line("c breaks", "beta", "the flag c is broken"),
         # A message that starts with a variable may be written as it is printed.
         kit.check_line("d breaks", "beta", "a=1 b=1 c=1 d=0 lost the flag d"),
         kit.test_line("a breaks", "test_a")]
FAULTS = [(f + " breaks", kit.fault(f)) for f in "abcd"]
# The kit's suite carries the real one's account of a unit, which nothing in the
# small tree provokes.
SHARED = ("a unit this run owes never ran: $u — nothing reached its boundary",
          "unit $u ran $got checks and is pinned to $want — declare it in "
          "scripts/totals.d/<issue>.txt, or find what it skipped")


def entry(text, reason="**Environment.** No fault of the tree reaches it."):
    return "- [ ] `%s`\n      %s\n" % (text, reason)


def ledger(tree, entries):
    kit.write(tree, LEDGER, "# Checks that cannot fail\n\n" + "".join(entries))
    shutil.copy(os.path.join(kit.ROOT, "scripts", "kill_map_ledger.py"), str(tree / "scripts"))
    r = subprocess.run([sys.executable, str(tree / "scripts" / "kill_map_ledger.py"),
                        "--ledger", str(tree / LEDGER)], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr


def test_c9_every_check_is_in_one_of_the_two_and_it_is_green(tmp_path):
    tree = kit.make(tmp_path, FAULTS, LINES, units=UNITS)
    code, said = ledger(tree, [entry(t) for t in SHARED])
    assert code == 0, said
    assert "4 of 6 `bad`s are the catcher of some fault" in said and "2 entry(ies)" in said, said


def test_c9_a_check_in_neither_is_red_and_named(tmp_path):
    tree = kit.make(tmp_path, FAULTS, LINES[:2] + LINES[3:], units=UNITS)
    code, said = ledger(tree, [entry(t) for t in SHARED])
    assert code == 1 and "· the flag c is broken" in said, said
    assert "no fault provokes and the ledger does not carry" in said, said
    assert "the flag a is broken" not in said, said
    # A test that catches the same fault does not measure the check.
    kit.write(tree, "scripts/catchers.d/2.txt", kit.test_line("c breaks", "test_b") + "\n")
    assert ledger(tree, [entry(t) for t in SHARED])[0] == 1
    # Carried, with its reason, it is green.
    assert ledger(tree, [entry(t) for t in SHARED + ("the flag c is broken",)])[0] == 0


def test_c9_a_check_in_both_is_red_and_named(tmp_path):
    tree = kit.make(tmp_path, FAULTS, LINES, units=UNITS)
    code, said = ledger(tree, [entry(t) for t in SHARED + ("the flag b is broken: $SEEN",)])
    assert code == 1 and "· the flag b is broken: $SEEN" in said, said
    assert "take them out of the ledger" in said, said


def test_c9_an_entry_with_no_reason_or_of_no_check_is_red(tmp_path):
    tree = kit.make(tmp_path, FAULTS, LINES[:2] + LINES[3:], units=UNITS)
    code, said = ledger(tree, [entry(t) for t in SHARED] + ["- [ ] `the flag c is broken`\n"])
    assert code == 1 and "with no reason" in said, said
    code, said = ledger(tree, [entry(t) for t in SHARED + ("the flag c is broken", "the flag z")])
    assert code == 1 and "the suite does not have" in said and "· the flag z" in said, said


def test_c9_the_trees_own_ledger_describes_its_suite():
    r = subprocess.run([sys.executable, os.path.join(kit.ROOT, "scripts", "kill_map_ledger.py"),
                        "--ledger", os.path.join(kit.ROOT, LEDGER)], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
