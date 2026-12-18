"""An accepted issue here merges on its own up to the lane's ceiling (#129).

`.github/autonomy.yml` is this repository's own autonomy file: it raises the
`human-issue` and `delegated` lanes' `merge` to `high/high`, the most the
organisation's policy (DiluxOne/.github, `policy/autonomy.yml`) lets a
repository raise it, and sets nothing else. This reads the file itself and,
where a checkout of DiluxOne/.github is at hand (DX_CENTRAL, or `.dx-central`
beside this repository, as `tests/test_issue_flow.py` finds it), merges it
with the organisation's policy through `scripts/autonomy.py`.
"""
import copy
import importlib.util
import os
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CENTRAL = os.environ.get("DX_CENTRAL") or os.path.join(ROOT, ".dx-central")
REPO_FILE = os.path.join(ROOT, ".github", "autonomy.yml")
REPOSITORY = "DiluxOne/dilux-agentic-workflow"
RAISED = ("human-issue", "delegated")
HIGH = {"max-risk": "high", "max-complexity": "high"}


def repo_file():
    assert os.path.isfile(REPO_FILE), ".github/autonomy.yml is missing"
    with open(REPO_FILE, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def engine(name):
    script = os.path.join(CENTRAL, "scripts", f"{name}.py")
    if not os.path.isfile(script):
        pytest.skip(f"no checkout of DiluxOne/.github (DX_CENTRAL): {name}.py is not here to ask")
    scripts = os.path.join(CENTRAL, "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    spec = importlib.util.spec_from_file_location(f"dx_{name}", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def org_policy(autonomy):
    path = os.path.join(CENTRAL, "policy", "autonomy.yml")
    if not os.path.isfile(path):
        pytest.skip("no checkout of DiluxOne/.github (DX_CENTRAL): policy/autonomy.yml is not here")
    return autonomy.load(path)


# C1 -------------------------------------------------------------------------

def test_c1_the_file_raises_the_two_lanes_merge_and_sets_nothing_else():
    data = repo_file()
    assert set(data) == {"lanes"}, f"it sets more than the lanes: {sorted(data)}"
    assert set(data["lanes"]) == set(RAISED), sorted(data["lanes"])
    for name in RAISED:
        assert data["lanes"][name] == {"merge": HIGH}, (name, data["lanes"][name])


def test_c1_merged_with_the_organisations_policy_the_two_lanes_merge_high(capsys):
    autonomy = engine("autonomy")
    org = org_policy(autonomy)
    before = copy.deepcopy(org)
    capsys.readouterr()
    merged = autonomy.merge(org, repo_file(), REPOSITORY)
    assert "::warning::" not in capsys.readouterr().err, "merge() ignored part of the file"
    for name in RAISED:
        assert merged["lanes"][name]["merge"] == HIGH, (name, merged["lanes"][name].get("merge"))
    for name, lane in before.get("lanes", {}).items():
        if name in RAISED:
            continue
        want = dict(lane)
        want.setdefault("enabled", True)
        assert merged["lanes"][name] == want, f"lane {name} changed"
