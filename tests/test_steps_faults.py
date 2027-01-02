"""Every rule of the steps a ticket owes by what it really changed has a fault.

`RULES` names them, by the issue that brought each: #284, #285 and #286, the
three parts of #163. A fault is labelled
`#<issue> <rule>: <what breaks>` in `scripts/mutate.py`, and its line in
`scripts/catchers.d/<issue>.txt` names a test of `tests/`. That the test goes red
is what `mutate.py` measures; here nothing runs it, and nothing asks a network
or a model.
"""
import importlib.util
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

RULES = {
    "#284": {"changed": "a file counts wherever it differs from the merge base",
             "own": "what DAW writes by itself is left out, and nothing beside it",
             "code": "what changed counts from the entry into CODE on",
             "adds": "what changed adds steps, and never takes or moves one",
             "doubt": "when git does not answer, every step is owed or there is no verdict",
             "file": "a step what changed brought names a file that brought it",
             "merge": "what an open merge brings is not the ticket's, and its own changes are",
             "marker": "the block marker does not move over a step that came up",
             "verify": "`daw verify` asks the commits alone",
             "blocks": "a Spec that came to be owed is asked for by its step and its file"},
    "#285": {"stop": "a file that owes a threat model nobody made is not written",
             "record": "the journal says once which file added which step, and it counts from then on",
             "claim": "only a gate an edge passed and the ticket owes now is claimed after its phase",
             "earned": "a gate is earned late by its claim and its state, after its edge",
             "history": "`history.md` says each step added, in its place and on one line"},
    "#286": {"screen": "a screen is a changed file the `asks` of `e2e` matches, and no test",
             "test": "an e2e test is one added, edited or marked, that is there and not skipped",
             "setup": "only a level with `asks` and `paths`, as the ticket recorded it, asks",
             "edge": "the edge that closes VERIFY asks it, last, and no other does",
             "verify": "`daw verify` asks it of the commits alone, and doubt is no verdict"},
}


def _script(name):
    spec = importlib.util.spec_from_file_location(
        "steps_faults_" + name, os.path.join(ROOT, "scripts", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _faults():
    """`{label: (issue, rule)}` of the faults of the issues of `RULES`; the rule
    is None in a label that does not name one."""
    out = {}
    for label, _ in _script("mutate").MUTATIONS:
        issue = re.match(r"#\d+(?=[ :])", label)
        if issue and issue.group() in RULES:
            rule = re.match(r"#\d+ ([^:]+): \S", label)
            out[label] = (issue.group(), rule and rule.group(1))
    return out


def test_every_rule_has_a_fault_and_every_fault_a_rule():
    wanted = {(issue, rule) for issue, rules in RULES.items() for rule in rules}
    have = set(_faults().values())
    assert have == wanted, "with no fault: %s; with no rule here: %s" % (
        sorted(wanted - have), sorted(have - wanted, key=str))


def test_every_fault_names_a_test_that_is_there():
    catchers, shards = _script("catchers"), _script("suite_shards")
    with open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8") as fh:
        suite = fh.read()
    faults = _faults()
    assert faults
    # `read` refuses a line whose test is not there.
    lines = catchers.read([label for label, _ in _script("mutate").MUTATIONS], suite,
                          [unit for unit, _ in shards.units(shards.SUITE)])
    for label in faults:
        tests = [one for one in lines.get(label, ()) if one.kind == "test"]
        assert tests, "no test of tests/ is named to catch: " + label
