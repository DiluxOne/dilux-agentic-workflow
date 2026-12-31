"""#234: `tests/live.py`, the one way a test starts, waits for and reads a
program that is still running.

The programs here are Python or shell one-liners that end when they are told to
or never: nothing waits a fixed time. `LIMIT` is lowered where a test has to
reach it.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live  # noqa: E402


# ── C1: a last line that is half written waits for the next read ─────────────

def test_c1_a_half_written_last_line_is_left_for_the_next_read(tmp_path):
    path = tmp_path / "records.jsonl"
    assert live.records(path) == [], "a file nobody wrote yet holds no record"
    path.write_bytes(b'{"n": 1}\n\n{"n": 2}\n{"n": ')
    assert live.records(path) == [{"n": 1}, {"n": 2}]
    with open(path, "ab") as fh:
        fh.write(b'3}\n')
    assert live.records(path) == [{"n": 1}, {"n": 2}, {"n": 3}]


@pytest.mark.parametrize("last", [b'{"n": "\xc3', b'{"n": 2}', b'{'],
                         ids=["cut inside a character", "whole but for its line break", "cut short"])
def test_c1_only_a_line_break_makes_the_last_line_whole(tmp_path, last):
    path = tmp_path / "records.jsonl"
    path.write_bytes(b'{"n": 1}\n' + last)
    assert live.records(path) == [{"n": 1}]
    path.write_bytes(last)
    assert live.records(path) == [], "the only line is not whole either"
