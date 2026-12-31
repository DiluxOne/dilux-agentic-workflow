"""How the tests look at a program that is still running (#234).

A test that starts a program and looks at it while it works uses this module
and nothing else: it is the only file of `tests/` that sleeps between two looks
or starts a program it does not wait for (`tests/test_live_rule.py` holds that).

- `records(path)` reads a file of JSON lines somebody may still be writing.
"""
import json


def records(path):
    """The records of a file of one JSON per line; none when it is not there.

    A last line with no line break is not whole yet: it is left for the next
    read, even when what is there would parse."""
    try:
        with open(path, "rb") as fh:
            # Cut as bytes: the write may have stopped inside a character.
            whole = fh.read().rpartition(b"\n")[0]
    except FileNotFoundError:
        return []
    return [json.loads(line) for line in whole.split(b"\n") if line.strip()]
