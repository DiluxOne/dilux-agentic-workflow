"""Every `substitute` control of the eval scenarios still finds its anchor.

A control whose `old:` is gone from its file raises in the runner, and only
the paid `behavioral` run reaches it: the rename of the modes (#161) rewrote
the paragraph a scenario anchored on and left it unable to show it detects
its own regression. Here the anchors are read offline, in milliseconds.

Its own file, apart from tests/test_eval_runner.py, because it needs no git
history: it runs the same on a copy of the tree (the "Test first" check's
and scripts/mutate.py's), where a test of that file skips.
"""
import glob
import os

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCENARIOS = os.path.join(ROOT, "evals", "scenarios")
RENAMED = "autopilot-stops-at-a-hole-nobody-decided.yaml"


def _scenario(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _edits(scenario):
    ctl = scenario.get("control") or {}
    if ctl.get("type") != "substitute":
        return []
    return ctl.get("edits") or ([ctl] if "old" in ctl else [])


def _missing_anchors(path):
    """What of PATH's substitute control does not apply to the tree."""
    out = []
    for edit in _edits(_scenario(path)):
        target = os.path.join(ROOT, edit["path"])
        if not os.path.isfile(target):
            out.append(f"{os.path.basename(path)}: {edit['path']} does not exist")
            continue
        with open(target, encoding="utf-8") as f:
            if edit["old"] not in f.read():
                out.append(f"{os.path.basename(path)}: the anchor is gone from {edit['path']}")
    return out


def test_every_substitute_control_still_finds_its_anchor():
    offenders = []
    for path in sorted(glob.glob(os.path.join(SCENARIOS, "*.yaml"))):
        offenders += _missing_anchors(path)
    assert not offenders, "; ".join(offenders)


def test_the_autopilot_scenario_carries_its_control_under_the_new_name():
    # #161 renamed `minimal` to `autopilot`: the scenario of the hole nobody
    # decided goes by the mode's new name, and its control still applies.
    names = sorted(os.path.basename(p) for p in glob.glob(os.path.join(SCENARIOS, "*.yaml")))
    assert RENAMED in names, f"no scenario {RENAMED} under evals/scenarios"
    path = os.path.join(SCENARIOS, RENAMED)
    scenario = _scenario(path)
    assert scenario.get("id") == RENAMED[: -len(".yaml")]
    assert scenario["given"]["state"]["autonomy"] == "autopilot"
    assert _edits(scenario), "its control is not a substitute any more"
    assert not _missing_anchors(path)
