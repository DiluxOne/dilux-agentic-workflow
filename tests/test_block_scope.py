"""#118: a block's run writes its block's files and nothing else, and moves no
ticket.

`daw_blocks` starts each run of a block with `DAW_RUN_BLOCK=<N>` in its
environment. These tests send write events to the gate every adapter calls,
`hook-gate.py`, with that variable set, on a temporary repository with a ticket
in CODE and a committed spec: no tool, no model, no network.
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_daw_run import (BRANCH, DAW, GRAPH, SCRIPTS, STATE, TICKET, TRANSITION,  # noqa: E402,F401
                          env, git, journal, move_to, open_ticket, state)
from test_parallel_blocks import LOCAL, ORG, SPEC, spec  # noqa: E402

HOOK = os.path.join(SCRIPTS, "hook-gate.py")
TWO = dict(b1=(["src/a.py", "./tests/test_a.py", "docs//notes.md"], "none"),
           b2=(["src/b.py"], "none"))


def in_code(tmp_path, config="", text=None):
    origin, repo = open_ticket(tmp_path, autonomy="autopilot", config=ORG % 2 + config)
    path = repo / SPEC
    path.parent.mkdir(parents=True)
    path.write_text(spec(**TWO) if text is None else text, encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "b.py").write_text("B = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the spec")
    move_to(repo, "CODE")
    return origin, repo


def scoped(block="1", **extra):
    out = {k: v for k, v in os.environ.items() if not k.startswith("DAW_")}
    if block is not None:
        out.update(DAW_RUN_TICKET=TICKET, DAW_RUN_PHASE="CODE", DAW_RUN_BLOCK=block)
    out.update(extra)
    return out


def write(repo, target, run_env=None, **more):
    """A write of `target`, as the gate answers it: `(allowed, what it said)`."""
    given = dict({"file_path": str(target), "content": "x = 1\n"}, **more)
    r = subprocess.run([sys.executable, HOOK, "--mode", "pre", "--graph", GRAPH, "--repo",
                        str(repo)], input=json.dumps({"tool_name": "Write", "tool_input": given}),
                       capture_output=True, text=True, cwd=str(repo), env=run_env or scoped())
    assert r.returncode in (0, 2), r.stderr
    return r.returncode == 0, r.stdout + r.stderr


# ── C4: a file outside the block's lists is refused, naming the block and it ─

def test_c4_a_blocks_run_writes_the_files_its_block_lists(tmp_path, env):
    _, repo = in_code(tmp_path)
    for path in ("src/a.py", "tests/test_a.py", "docs/notes.md"):
        assert write(repo, repo / path) == (True, ""), path
        assert write(repo, path)[0], "relative: %s" % path


@pytest.mark.parametrize("path", ["src/c.py", "src/b.py", "README.md", "src/a.py.bak", "src",
                                  "SRC/A.PY", SPEC, "docs/daw/specs/decisions-%s.md" % TICKET,
                                  ".daw-work/review-block-1.md"])
def test_c4_any_other_file_is_refused_naming_the_block_and_the_path(tmp_path, env, path):
    _, repo = in_code(tmp_path)
    allowed, said = write(repo, repo / path)
    assert not allowed, "%s was written by block 1's run" % path
    assert "block 1" in said and "`%s`" % path in said, said
    # The same write is another block's own, or an ordinary session's.
    if path == "src/b.py":
        assert write(repo, repo / path, scoped("2"))[0]
        assert write(repo, repo / path, scoped(None))[0]


def test_c4_a_path_outside_the_repository_is_refused_too(tmp_path, env):
    _, repo = in_code(tmp_path)
    for path in (tmp_path / "elsewhere.py", "%s--wt-feat-007-block-2/src/b.py" % repo,
                 str(repo / "src" / ".." / ".." / "up.py")):
        allowed, said = write(repo, path)
        assert not allowed and "block 1" in said, (path, said)
        assert os.path.basename(str(path)) in said, said
    # Outside a block's run, what is not in the repository is not DAW's.
    assert write(repo, tmp_path / "elsewhere.py", scoped(None))[0]


def test_c4_a_link_is_judged_by_where_it_leads_and_by_its_name(tmp_path, env):
    _, repo = in_code(tmp_path)
    (repo / "src" / "a.py").symlink_to("b.py")
    allowed, said = write(repo, repo / "src" / "a.py")
    assert not allowed and "`src/b.py`" in said, "block 1 wrote block 2's file through a link"
    (repo / "src" / "a.py").unlink()
    (repo / "src" / "a.py").write_text("A = 1\n")
    (repo / "src" / "alias.py").symlink_to("a.py")
    allowed, said = write(repo, repo / "src" / "alias.py")
    assert not allowed and "`src/alias.py`" in said, said


def test_c4_every_path_of_an_event_is_judged_and_a_read_is_not(tmp_path, env):
    _, repo = in_code(tmp_path)
    allowed, said = write(repo, repo / "src" / "a.py", path=str(repo / "src" / "c.py"))
    assert not allowed and "`src/c.py`" in said, said
    r = subprocess.run([sys.executable, HOOK, "--mode", "pre", "--graph", GRAPH, "--repo",
                        str(repo)], input=json.dumps({"tool_name": "Read", "tool_input": {
                            "file_path": str(repo / "README.md")}}),
                       capture_output=True, text=True, cwd=str(repo), env=scoped())
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("block, why", [("x", "not the number"), ("0", "not the number"),
                                        ("1 2", "not the number"), ("-1", "not the number"),
                                        ("9", "no Block 9")])
def test_c4_a_value_that_names_no_block_refuses_every_write(tmp_path, env, block, why):
    _, repo = in_code(tmp_path)
    for path in ("src/a.py", "src/b.py", "src/c.py"):
        allowed, said = write(repo, repo / path, scoped(block))
        assert not allowed and why in said, said


def test_c4_a_spec_that_cannot_be_read_refuses_every_write(tmp_path, env):
    _, repo = in_code(tmp_path)
    (repo / SPEC).unlink()
    allowed, said = write(repo, repo / "src" / "a.py")
    assert not allowed and "cannot be read" in said, said


def test_c4_in_a_blocks_worktree_the_ticket_is_the_branchs(tmp_path, env):
    _, repo = in_code(tmp_path)
    tree = tmp_path / "tree"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), "HEAD")
    given = scoped(DAW_BRANCH=BRANCH)
    assert write(tree, tree / "src" / "a.py", given) == (True, "")
    allowed, said = write(tree, tree / "src" / "b.py", given)
    assert not allowed and "`src/b.py`" in said, said
    assert not write(tree, repo / "src" / "a.py", given)[0], "it wrote the ticket's checkout"


def test_c4_the_red_receipt_asked_for_is_the_runs_own_blocks(tmp_path, env):
    _, repo = in_code(tmp_path, config=LOCAL)
    # Block 1 is the one in progress by the journal; this run is block 2's.
    allowed, said = write(repo, repo / "src" / "b.py", scoped("2"))
    assert not allowed and "Block 2 has no red receipt" in said, said


# ── A block's run moves no ticket ────────────────────────────────────────────

def test_a_blocks_run_moves_no_ticket(tmp_path, env):
    origin, repo = in_code(tmp_path)
    before = (state(repo), journal(repo), git(repo, "rev-parse", "HEAD"))
    for args in (("take", TICKET, "--session", "s"), ("release", TICKET, "--session", "s"),
                 ("park", TICKET, "--question", "why?"), ("unpark", TICKET, "--answer", "so"),
                 ("run", TICKET), ("blocks", TICKET, "--session", "s")):
        r = subprocess.run([sys.executable, DAW, *args, "--repo", str(repo)], capture_output=True,
                           text=True, cwd=str(repo), env=scoped())
        assert r.returncode == 2 and "block 1" in r.stderr, (args, r.stdout + r.stderr)
    for args in (("--block", "none"), ("--to", "VERIFY", "--action", "done")):
        r = subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args, "--write"],
                           capture_output=True, text=True, cwd=str(repo), env=scoped())
        assert r.returncode == 2 and "block 1" in r.stderr, (args, r.stdout + r.stderr)
    assert before == (state(repo), journal(repo), git(repo, "rev-parse", "HEAD"))


def test_a_validator_a_blocks_run_repeats_never_parks_the_ticket(tmp_path, env, monkeypatch):
    import daw_park
    _, repo = in_code(tmp_path)
    monkeypatch.setenv("DAW_RUN_BLOCK", "1")
    with pytest.raises(daw_park.Refused) as why:
        daw_park.park(str(repo), TICKET, "gate-limit", "again and again")
    assert "block 1" in str(why.value) and state(repo).get("parked") is None
