"""Issue #230: the readers of the tests meet a last line that is half written.

While `daw run` goes on, it appends to the ticket's journal and the fake tool to
`starts.jsonl`. The reporter expects `journal()` (tests/test_daw_run.py) and
`Project.starts()` (tests/test_parallel_blocks.py) to leave out a last line with no
line break at its end and to return the whole records before it, instead of raising
`JSONDecodeError`.
"""
import json
import os
import sys

TESTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TESTS)

import test_daw_run as tdr  # noqa: E402
import test_parallel_blocks as tpb  # noqa: E402


def _read(reader):
    """What `reader()` returns, or the error it raised as a failed assertion."""
    try:
        return reader()
    except Exception as why:  # the bug: the reader raises on a line not whole yet
        raise AssertionError("the reader raised %s: %s" % (type(why).__name__, why))


def test_journal_leaves_out_a_last_line_that_is_half_written(tmp_path):
    whole = {"record": "attempt", "scope": "run", "outcome": "complete"}
    rest = json.dumps({"record": "attempt", "scope": "run", "note": "x" * 600})
    path = tmp_path / tdr.JOURNAL
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(whole) + "\n" + rest[:500])      # no line break at its end
    assert _read(lambda: tdr.journal(tmp_path)) == [whole]


def test_starts_leaves_out_a_last_line_that_is_half_written(tmp_path):
    whole = {"role": "implementer", "block": "1"}
    rest = json.dumps({"role": "implementer", "block": "2", "note": "x" * 600})
    project = object.__new__(tpb.Project)
    project.folder = tmp_path
    (tmp_path / "starts.jsonl").write_text(json.dumps(whole) + "\n" + rest[:500])
    assert _read(project.starts) == [whole]
