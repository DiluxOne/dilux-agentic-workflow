"""#275: `test_ask_guards.py` runs as three files, and together they ask all it asked.

It was the heaviest test file of the suite, six minutes on macOS, in a shard whose job ends at
fifteen. The steps, the worlds and the shares are in `tests/ask_guards_kit.py`; here is the
proof that the split lost nothing: every step and every other test there was before is run by
exactly one of the three, and the functions they answer for are all the ones that protect.
"""
import importlib
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FILES = ["test_ask_guards.py", "test_ask_guards_specs.py", "test_ask_guards_tickets.py"]
STEP = "test_c3_each_question_that_fails_refuses_the_step"

# What `pytest --collect-only tests/test_ask_guards.py` named before the split: the steps of
# STEP, and the other tests. The one that asked for every function is each file's own now.
STEPS_BEFORE = '''
the-hook,-before-a-write
the-hook,-before-a-commit
the-hook,-before-a-taken-ticket-moves
the-hook,-with-no-local-branch
the-hook,-after-a-command
a-claim
a-pause
leaving-CLASSIFY
a-resume
the-commit-gate
the-pr-gate,-by-its-branch
the-pr-gate,-by-its-receipt
a-take
a-take-over
a-take-from-another-branch
a-take-with-no-local-branch
a-release
the-release-at-the-closeout
a-new-ticket-with-its-notes
a-ticket's-notes
the-PRD's-copy-of-a-split-ticket
what-blocks-a-ticket
what-blocks-a-ticket,-with-no-origin
the-parts-of-a-split,-verified
the-workspace's-rules
the-workspace's-registry
the-workspace-itself
the-coverage
the-coverage's-floor
the-tests-a-change-lost
the-credentials-a-run-left
a-run's-start
a-park
a-worktree-opened
a-worktree-opened-again
a-worktree-dropped
a-worktree-closed
the-members'-sections
a-family's-first-map
the-index,-published
the-index,-merged
a-row-of-the-index
the-descriptions,-into-CLOSEOUT
the-descriptions,-taken-back
the-descriptions,-undone
the-descriptions,-edited-after
the-descriptions,-approved
the-descriptions,-in-a-merge
the-descriptions,-verified
the-descriptions-of-a-fix
the-descriptions-of-a-fix,-staged
the-blocks
a-block's-commit
a-block's-attempt
a-block-in-conflict
a-session's-blocks
'''
OTHERS_BEFORE = '''
test_a_hooks_own_guards_wait_no_longer_than_ten_seconds_for_git
test_c3_the_fact_check_vouches_for_nothing_it_could_not_read
test_c3_the_facts_of_a_spec_are_not_vouched_for_with_no_merge_base
test_a_hook_that_only_records_goes_on_and_says_it_on_stderr[turn]
test_a_hook_that_only_records_goes_on_and_says_it_on_stderr[stop]
test_a_hook_that_only_records_goes_on_and_says_it_on_stderr[subagent]
test_after_a_command_it_says_it_could_not_look_never_that_the_state_is_corrupt
test_a_repository_that_does_not_use_daw_is_not_stopped_by_a_broken_git
test_the_author_and_the_source_notice_say_it_and_block_nothing
test_a_spent_proposal_that_could_not_be_checked_stays
'''


def kit():
    for name in FILES + ["ask_guards_kit.py"]:
        assert os.path.isfile(os.path.join(HERE, name)), (
            "tests/%s is not there: test_ask_guards.py is not split" % name)
    return importlib.import_module("ask_guards_kit")


def test_275_c7_the_three_files_run_every_test_there_was_each_in_one_of_them():
    kit()
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                          "--collect-only", "--rootdir", ROOT,
                          *(os.path.join("tests", f) for f in FILES)], cwd=ROOT,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    found = [ln.split("::", 1) for ln in out.stdout.splitlines() if "::" in ln]
    where = {}
    for path, name in found:
        where.setdefault(name, []).append(path)
    before = ["%s[%s]" % (STEP, s) for s in STEPS_BEFORE.strip().splitlines()]
    before += OTHERS_BEFORE.strip().splitlines()
    assert len(before) == 66, len(before)
    lost = [name for name in before if len(where.get(name, [])) != 1]
    assert not lost, "not in exactly one of the three files: %s" % lost


def test_275_c7_every_step_is_in_exactly_one_file():
    k = kit()
    assert sorted(k.FILES) == FILES
    assert {s[0] for s in k.STEPS} == set(FILES), "a file runs no step, or a step has no file"
    names = [s[1] for s in k.STEPS]
    assert len(names) == len(set(names)), "two steps have one name"
    for name in FILES:
        with open(os.path.join(HERE, name), encoding="utf-8") as fh:
            source = fh.read()
        # Each file runs its own steps and asks for its own share, and no other's.
        mark = next(c for c in ("GUARDS", "TICKETS", "SPECS") if getattr(k, c) == name)
        assert re.findall(r"^ME = (.*)$", source, re.M) == ["kit." + mark], name
        assert "**kit.steps_of(ME))\ndef %s(" % STEP in source, name
        assert "    kit.none_left_out(ME)\n" in source, name


def test_275_c7_the_shares_are_every_function_that_protects_each_once():
    k = kit()
    shares = [who for name in FILES for who in k.shared(name)]
    protects = {who for who, kind in k.rule.ASKS.items() if kind == k.rule.PROTECTS}
    assert set(shares) == protects, "in one of the two lists only: %s" % sorted(
        set(shares) ^ protects)
    assert len(shares) == len(set(shares)), "a function is in two shares"


def test_275_c7_a_function_whose_question_nobody_failed_is_named(monkeypatch):
    k = kit()
    steps = {s[3] for s in k.STEPS if s[0] == k.SPECS}
    monkeypatch.setattr(k, "RAN", steps)
    monkeypatch.setattr(k, "FAILED", {k.SPECS: set(k.shared(k.SPECS)) - {("daw_specs.py", "_stage")}})
    try:
        k.none_left_out(k.SPECS)
    except AssertionError as err:
        assert "daw_specs.py: _stage" in str(err) and k.SPECS in str(err), err
    else:
        raise AssertionError("a function of the share was never asked and nobody says so")
