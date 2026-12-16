"""Two gates, one matcher (#95).

The family gate, the `pr` gate and the index's row update each decide whether
a branch names a ticket. When two of them answered that question differently,
T-1 closed on T-11's merge at one gate and not at the other. This holds them
to one function, and that function to the expected answers.
"""
import importlib.util
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")

TABLE = ["feat/T-1-x", "feat/T-11-x", "chore/T-1-row-x", "fix/t-1-x", "T-1"]
EXPECTED = {
    "T-1": [True, False, False, True, True],
    "T-11": [False, True, False, False, False],
}


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _matchers():
    assert os.path.exists(os.path.join(SCRIPTS, "daw_branch.py")), \
        "there is no shared matcher module: each gate still keeps its own"
    vt = _load("vt_branch_match", "daw/scripts/validate-transition.py")
    fip = _load("fip_branch_match", "daw/scripts/family_index_pr.py")
    assert hasattr(vt, "_branch"), "validate-transition.py does not use the shared matcher"
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    import daw_branch
    return vt._branch.ticket_names_branch, fip._ticket_names_branch, daw_branch.ticket_names_branch


def test_c5_both_gates_use_the_one_matcher():
    gate, index, shared = _matchers()
    assert gate is shared and index is shared, \
        "the gate's matcher and _ticket_names_branch are not the one in daw_branch"


@pytest.mark.parametrize("ticket", sorted(EXPECTED))
def test_c5_both_matchers_agree_on_the_table(ticket):
    gate, index, _ = _matchers()
    got_gate = [gate(ticket, b) for b in TABLE]
    got_index = [index(ticket, b) for b in TABLE]
    assert got_gate == got_index, (ticket, TABLE, got_gate, got_index)
    assert got_gate == EXPECTED[ticket], (ticket, TABLE, got_gate)
