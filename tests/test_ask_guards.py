"""#236 C3: a step that protects something refuses when a question it asks fails.

Here are the steps `tests/ask_guards_kit.py` marks `GUARDS`, which says how each is asked:
the hooks, the gates, a run, its worktrees and its blocks. The steps of a ticket are in
`test_ask_guards_tickets.py`, and those of the descriptions and the family in
`test_ask_guards_specs.py` (#275). Then what these guards do beside refusing: how long a
hook waits, the fact check, and what never blocks.

No model and no network: the forge is a stand-in.
"""
import json
import os
import subprocess
import sys

import pytest

import ask_guards_kit as kit
from ask_guards_kit import (FOLDER, GRAPH, REAL, SCRIPTS, TICKET, WHY, gate, git, home,  # noqa: F401
                            in_define, names_it, vt, worlds)
import ask
import check_facts
import daw_coverage
import daw_facts

ME = kit.GUARDS


@pytest.mark.parametrize("build, step, moved", **kit.steps_of(ME))
def test_c3_each_question_that_fails_refuses_the_step(worlds, monkeypatch, build, step, moved):
    kit.fails_each_question(ME, worlds, monkeypatch, build, step, moved)


def test_c3_every_function_of_its_share_had_a_question_fail_above():
    kit.none_left_out(ME)


def test_a_hooks_own_guards_wait_no_longer_than_ten_seconds_for_git(worlds, monkeypatch):
    # Codex and Gemini end a hook at 15 seconds, and one that was ended refuses
    # nothing: a git that hangs has to be given up on, and refused, before that.
    root, waited = str(worlds(in_define) / "repo"), []

    def start(argv, cwd, env, data, to, timeout):
        waited.append((argv[3:5], timeout))
        return REAL(argv, cwd, env, data, to, timeout)
    monkeypatch.setattr(ask, "_start", start)
    proposal = gate._paths(root)[0]
    os.makedirs(os.path.dirname(proposal), exist_ok=True)
    with open(proposal, "w", encoding="utf-8") as fh:
        fh.write("a commit")
    import forge
    for step in (lambda: gate.staged_ticket_folder_altered(root),
                 lambda: gate.consume_spent_proposal(root),
                 lambda: vt._branch_insertions(root),
                 lambda: forge.resolve(root), lambda: forge.known(root),
                 lambda: forge.slug_of(root)):
        before = len(waited)
        step()
        assert len(waited) > before, "a step asked nothing"
    assert not [one for one in waited if one[1] > 10], waited


# ── The fact check starts git by itself (its EXCEPTIONS row), by the same rule ─

FACTS = """# Spec

## Facts about the code

- FACT-01 quote supports: C1
  file: README.md
  line: 1
  text: `# project`
"""


def test_c3_the_fact_check_vouches_for_nothing_it_could_not_read(worlds, monkeypatch, tmp_path):
    root, text = worlds(in_define) / "repo", tmp_path / "spec.md"
    text.write_text(FACTS)
    look = lambda: check_facts.run(str(text), str(root), check_facts.DEFAULT_SECTION)
    assert look().exit_code() == 0, check_facts.render(look())
    real, asked = subprocess.run, []
    for nth in range(1, 5):
        asked.clear()

        def run(argv, nth=nth, **how):
            asked.append(argv)
            if len(asked) == nth:
                raise subprocess.TimeoutExpired(argv, 120)
            return real(argv, **how)
        monkeypatch.setattr(check_facts.subprocess, "run", run)
        report = look()
        monkeypatch.setattr(check_facts.subprocess, "run", real)
        assert len(asked) == nth and report.exit_code() == 2, check_facts.render(report)
        said = check_facts.render(report)
        assert "could not be asked: it did not finish in 120 s" in said and "try again" in said, said
        assert "`git %s" % asked[-1][5] in said, said


def test_c3_the_facts_of_a_spec_are_not_vouched_for_with_no_merge_base(monkeypatch, tmp_path):
    record = tmp_path / "facts.json"
    record.write_text(json.dumps({"facts": [{"id": "FACT-01"}], "base": "1" * 40}))
    monkeypatch.setattr(daw_facts, "record_path", lambda *_: str(record))
    monkeypatch.setattr(daw_facts, "applies", lambda *_: True)

    def cannot(root):
        raise ask.CouldNotAsk("git merge-base", WHY, "Run it, then try again")
    monkeypatch.setattr(daw_coverage, "merge_base", cannot)
    assert names_it(daw_facts.refusal(str(tmp_path), TICKET), ["git", "merge-base"])


# ── What never blocks goes on, and says that it could not look ───────────────

@pytest.fixture
def broken(worlds):
    """A ticket's checkout whose git answers nothing: its HEAD is gone."""
    root = worlds(in_define) / "repo"
    (root / ".daw-work").mkdir(exist_ok=True)
    (root / ".git" / "HEAD").unlink()
    return root


@pytest.mark.parametrize("mode", ["turn", "stop", "subagent"])
def test_a_hook_that_only_records_goes_on_and_says_it_on_stderr(broken, mode):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook-gate.py"), "--mode", mode,
                        "--graph", GRAPH, "--repo", str(broken)], input="{}",
                       capture_output=True, text=True, cwd=str(broken))
    assert (r.returncode, r.stdout) == (0, ""), r
    assert r.stderr.count("could not be asked: fatal: not a git repository") == 1, r.stderr
    assert mode != "turn" or (broken / ".daw-sessions" / "turn").read_text() == "1"


def test_after_a_command_it_says_it_could_not_look_never_that_the_state_is_corrupt(broken):
    before = (broken / FOLDER / "state.json").read_bytes()
    for dialect, code in (("standard", 2), ("copilot", 0)):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook-gate.py"), "--mode", "post",
                            "--dialect", dialect, "--graph", GRAPH, "--repo", str(broken)],
                           input="{}", capture_output=True, text=True, cwd=str(broken))
        assert r.returncode == code, r
        assert "could not look" in r.stderr and "then try again" in r.stderr, r.stderr
        assert "corrupt" not in r.stderr and "parked" not in r.stderr, r.stderr
    assert (broken / FOLDER / "state.json").read_bytes() == before


def test_a_repository_that_does_not_use_daw_is_not_stopped_by_a_broken_git(worlds, tmp_path):
    root = tmp_path / "other"
    git(tmp_path, "init", "-q", str(root))
    (root / ".git" / "HEAD").unlink()
    for mode in ("pre", "commit", "post"):
        event = json.dumps({"tool_name": "Write", "tool_input": {
            "file_path": str(root / "docs" / "a.md"), "content": "x"}})
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook-gate.py"), "--mode", mode,
                            "--graph", GRAPH, "--repo", str(root)], input=event,
                           capture_output=True, text=True, cwd=str(root))
        assert r.returncode == 0, r


def test_the_author_and_the_source_notice_say_it_and_block_nothing(broken, monkeypatch, capsys):
    monkeypatch.setattr(ask, "_NOTICED", set())
    monkeypatch.setattr(ask, "_start", lambda *_: (None, None, None, WHY))
    import daw_receipt
    assert daw_receipt.author(str(broken)) == "unknown"
    said = capsys.readouterr().err
    assert "`git config --get user.name` could not be asked: " + WHY in said, said
    note = vt.source_changed_in_no_source_phase(str(broken), "PLAN")
    assert "could not be looked at" in note and "git status" in note, note


def test_a_spent_proposal_that_could_not_be_checked_stays(broken, monkeypatch, capsys):
    monkeypatch.setattr(ask, "_NOTICED", set())
    for path, text in zip(gate._paths(str(broken)) + gate._merge_paths(str(broken)),
                          ("a commit", "s", "merge #7", "s")):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    monkeypatch.setattr(ask, "_start", lambda *_: (None, None, None, WHY))
    gate.consume_spent_proposal(str(broken))
    gate.consume_spent_merge(str(broken))
    said = capsys.readouterr().err
    assert said.count("proposal stays") == 2 and "gh pr view 7" in said, said
    assert all(os.path.exists(p) for p in gate._paths(str(broken)) + gate._merge_paths(str(broken)))
