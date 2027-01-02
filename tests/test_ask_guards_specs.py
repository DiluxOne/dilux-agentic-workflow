"""#236 C3: the steps over the descriptions and the family refuse when a question fails.

The descriptions of a change, the workspace, its members and its index: the steps
`tests/ask_guards_kit.py` marks `SPECS`, which says how each is asked.
"""
import pytest

import ask_guards_kit as kit
from ask_guards_kit import home, worlds  # noqa: F401 (fixtures)

ME = kit.SPECS


@pytest.mark.parametrize("build, step, moved", **kit.steps_of(ME))
def test_c3_each_question_that_fails_refuses_the_step(worlds, monkeypatch, build, step, moved):
    kit.fails_each_question(ME, worlds, monkeypatch, build, step, moved)


def test_c3_every_function_of_its_share_had_a_question_fail_above():
    kit.none_left_out(ME)
