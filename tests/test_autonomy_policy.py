"""An accepted issue here merges on its own up to the lane's ceiling (#129).

`.github/autonomy.yml` is this repository's own autonomy file: it raises the
`human-issue` and `delegated` lanes' `merge` to `high/high`, the most the
organisation's policy (DiluxOne/.github, `policy/autonomy.yml`) lets a
repository raise it, and sets nothing else. This reads the file itself and,
where a checkout of DiluxOne/.github is at hand (DX_CENTRAL, or `.dx-central`
beside this repository, as `tests/test_issue_flow.py` finds it), merges it
with the organisation's policy through `scripts/autonomy.py` and asks
`scripts/autopilot.py decide()` what merges on its own. Without that checkout
(the "Test first" sandbox has none, and counts a skipped test as no verdict)
every test still asserts the file, and warns that the engine's part did not
run instead of skipping; `make pre-pr` always has it.
"""
import copy
import importlib.util
import os
import sys
import warnings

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


def raised(data):
    """The file raises the two lanes' merge to high/high and sets nothing else."""
    assert set(data) == {"lanes"}, f"it sets more than the lanes: {sorted(data)}"
    assert set(data["lanes"]) == set(RAISED), sorted(data["lanes"])
    for name in RAISED:
        assert data["lanes"][name] == {"merge": HIGH}, (name, data["lanes"][name])


def engine(name):
    """The organisation's script NAME, or None (with a warning) when there is
    no checkout of DiluxOne/.github to ask."""
    script = os.path.join(CENTRAL, "scripts", f"{name}.py")
    if not os.path.isfile(script) or not os.path.isfile(os.path.join(CENTRAL, "policy", "autonomy.yml")):
        warnings.warn(f"no checkout of DiluxOne/.github (DX_CENTRAL): {name}.py is not here to ask; only the file was checked")
        return None
    scripts = os.path.join(CENTRAL, "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    spec = importlib.util.spec_from_file_location(f"dx_{name}", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def org_policy(autonomy):
    return autonomy.load(os.path.join(CENTRAL, "policy", "autonomy.yml"))


# C1 -------------------------------------------------------------------------

def test_c1_the_file_raises_the_two_lanes_merge_and_sets_nothing_else():
    raised(repo_file())


def test_c1_merged_with_the_organisations_policy_the_two_lanes_merge_high(capsys):
    raised(repo_file())
    autonomy = engine("autonomy")
    if autonomy is None:
        return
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


# C2 -------------------------------------------------------------------------

TEST = "tests/test_greeting.py"
CHECK = "verify / pytest"
DECL = {"tests": [{"paths": ["tests/**"], "check": CHECK}]}


def body(criticality="Normal"):
    return f"""### Problem

The hook greets wrongly.

### Scope

- The hook's greeting.

### Out of scope

- Nothing else.

### Acceptance criteria

- C1: Given the hook, when it runs, then it greets.

### Criticality

{criticality}

### Spec: approach

Say hello in the hook.

### Spec: files

- `daw/scripts/greeting.py`

### Spec: tests

- C1 → {TEST}
"""


def merged_policy(autonomy, repo):
    org = org_policy(autonomy)
    return autonomy.merge(org, repo, REPOSITORY)


def decide(policy, text=None, files=("daw/scripts/greeting.py",), labels=()):
    autopilot = engine("autopilot")
    assert autopilot is not None
    changed = list(files) + [TEST]
    return autopilot.decide(policy, text or body(), "high", "high", "false", "true", changed, changed, "",
                            lane_name="human-issue", issue_type="Task", criteria_verdict={"C1": True},
                            issue_labels=list(labels), sensitive=[], widening=[],
                            head_checks={CHECK: "success"}, required_checks=[CHECK], decl=DECL, pr_type="feat")


def with_engine():
    """The file's own check, then the organisation's autonomy.py, or None."""
    raised(repo_file())
    return engine("autonomy")


def test_c2_a_high_risk_high_complexity_accepted_issue_merges_on_its_own():
    autonomy = with_engine()
    if autonomy is None:
        return
    ok, why = decide(merged_policy(autonomy, repo_file()))
    assert ok is True, why


def test_c2_without_the_file_the_lanes_medium_holds_it_for_a_person():
    autonomy = with_engine()
    if autonomy is None:
        return
    ok, why = decide(merged_policy(autonomy, {}))
    assert ok is False and "risk high is above the lane's medium" in why, why


# C3 -------------------------------------------------------------------------

def test_c3_an_issue_marked_critical_is_still_a_persons_merge():
    autonomy = with_engine()
    if autonomy is None:
        return
    policy = merged_policy(autonomy, repo_file())
    ok, why = decide(policy, text=body("Critical"))
    assert ok is False and "marked Critical" in why, why


@pytest.mark.parametrize("path", [".github/workflows/x.yml", ".github/autonomy.yml"])
def test_c3_a_protected_path_is_still_a_persons_merge(path):
    autonomy = with_engine()
    if autonomy is None:
        return
    policy = merged_policy(autonomy, repo_file())
    ok, why = decide(policy, files=("daw/scripts/greeting.py", path))
    assert ok is False and "a person merges it" in why and path in why, why


def test_c3_a_security_issue_is_still_a_persons_merge():
    autonomy = with_engine()
    if autonomy is None:
        return
    policy = merged_policy(autonomy, repo_file())
    ok, why = decide(policy, labels=("security",))
    assert ok is False and "labelled security" in why, why
