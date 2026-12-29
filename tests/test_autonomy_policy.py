"""An accepted issue here merges on its own up to the lane's ceiling (#129).

`.github/autonomy.yml` is this repository's own autonomy file: it raises the
`human-issue` and `delegated` lanes' `merge` to `high/high`, the most the
organisation's policy (DiluxOne/.github, `policy/autonomy.yml`) lets a
repository raise it, and sets nothing else. This reads the file itself and,
where a checkout of DiluxOne/.github is at hand (DX_CENTRAL, or `.dx-central`
beside this repository, as `tests/test_issue_flow.py` finds it), merges it
with the organisation's policy through `scripts/autonomy.py` and asks
`scripts/autopilot.py decide()` what merges on its own. Since #1391 and #1397
the engine holds its controls (`.github/autonomy.yml`,
`.github/review-policy.yml`, the `dx:org` block of `AGENTS.md`, a workflow
that widens a permission or a secret) until the second review finds that the
accepted issue asks for them (#1421), and sends them back as "widening not
asked" otherwise; everything else merges once its
evidence is there (`Test first` green at the head, and a second review by
another model where one of the four reasons or a Critical issue asks for
it), so each test gives decide() that evidence or leaves one piece of it
out on purpose. Without that checkout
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


# The engine's decision -------------------------------------------------------
#
# Since #1391/#1397, in a product the engine leaves to a person only its own
# controls; everything else merges on its own once its evidence is there:
# `Test first` green at the head and, where one of the four reasons (or a
# Critical issue) asks for it, a second review by another model that does not
# block. decide() below gives the engine every piece of that evidence, and
# each test leaves one out on purpose when it needs to.

TEST = "tests/test_greeting.py"
ACCESS_TEST = "tests/test_access.py"
CHECK = "verify / pytest"
TEST_FIRST = "test-first / Test first"
DECL = {"tests": [{"paths": ["tests/**"], "check": CHECK}]}
HEAD = "0123456789abcdef0123456789abcdef01234567"
GREEN = {CHECK: "success", TEST_FIRST: "success"}
SECOND = {"sha": HEAD, "blocking": False}
SECOND_ACCESS = {"sha": HEAD, "blocking": False, "proves": {"access": True}, "tests": {"access": [ACCESS_TEST]}}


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


def decide(policy, text=None, files=("daw/scripts/greeting.py",), labels=(), widening=(), checks=None, second=None, tests=()):
    """The engine's verdict, (ok, why), on a pull request of an accepted issue
    under the `human-issue` lane, rated high risk and high complexity. By
    default it has `Test first` and the criterion's check green at HEAD and no
    second review; CHECKS, SECOND (the second review's record) and TESTS (the
    other tests it changes) give or take evidence away."""
    autopilot = engine("autopilot")
    assert autopilot is not None
    changed = list(files) + [TEST] + list(tests)
    return autopilot.decide(policy, text or body(), "high", "high", "false", "true", changed, changed, "",
                            lane_name="human-issue", issue_type="Task", criteria_verdict={"C1": True},
                            issue_labels=list(labels), sensitive=[], widening=list(widening),
                            head_checks=dict(GREEN if checks is None else checks), required_checks=[CHECK], decl=DECL,
                            pr_type="feat", head_sha=HEAD, second_review=second)


def with_engine():
    """The file's own check, then the organisation's autonomy.py, or None."""
    raised(repo_file())
    return engine("autonomy")


def test_c1_a_high_risk_high_complexity_accepted_issue_merges_on_its_own():
    autonomy = with_engine()
    if autonomy is None:
        return
    ok, why = decide(merged_policy(autonomy, repo_file()))
    assert ok is True, why


def test_c1_without_the_file_the_organisations_own_caps_decide():
    """Without this file the lane's caps are the organisation's own: the
    engine merges the high/high pull request only when they reach high, and
    otherwise, since #1496, asks for the evidence of the cap it is above (a
    second review by another model, named by Risk or Complexity)
    (DiluxOne/.github raised `human-issue` itself to high/high after #1391)."""
    autonomy = with_engine()
    if autonomy is None:
        return
    policy = merged_policy(autonomy, {})
    caps = policy["lanes"]["human-issue"].get("merge") or {}
    ok, why = decide(policy)
    if caps.get("max-risk") == "high" and caps.get("max-complexity") == "high":
        assert ok is True, why
    elif caps.get("max-risk") != "high":
        assert ok is False and why.startswith("evidence missing: ") and "(Risk)" in why, why
    else:
        assert ok is False and why.startswith("evidence missing: ") and "(Complexity)" in why, why


# C2 -------------------------------------------------------------------------

AGENTS_ORG = "AGENTS.md: a line of the organisation's block (between its dx:org markers) changed"
WIDENS_PERMISSION = ".github/workflows/x.yml: job a gets contents: write it did not have"
WIDENS_SECRET = ".github/workflows/x.yml: job a reads or passes secrets.X"

# #1391's controls and widenings: each merges only when the second review
# finds that the accepted issue asks for it (#1421); otherwise the engine
# sends it back as "widening not asked". (The path it changes, what
# no-widening.py reads in it, what the engine's reason names.) A `security`
# issue is not one of them: with its evidence it merges on its own in a
# product (#1391, docs/model.md, G7), so it is a C3 case, and C4 holds it
# without that evidence (the maintainer's answer on #186, 2026-12-21).
PERSONS = {
    "autonomy-yml": (".github/autonomy.yml", (), "Controls: .github/autonomy.yml"),
    "review-policy-yml": (".github/review-policy.yml", (), "Controls: .github/review-policy.yml"),
    "agents-md-dx-org": ("AGENTS.md", (AGENTS_ORG,), f"Widens: {AGENTS_ORG}"),
    "workflow-widens-a-permission": (".github/workflows/x.yml", (WIDENS_PERMISSION,), f"Widens: {WIDENS_PERMISSION}"),
    "workflow-widens-a-secret": (".github/workflows/x.yml", (WIDENS_SECRET,), f"Widens: {WIDENS_SECRET}"),
}


@pytest.mark.parametrize("case", sorted(PERSONS))
def test_c2_the_engines_controls_do_not_merge_unless_the_issue_asks_for_them(case):
    autonomy = with_engine()
    if autonomy is None:
        return
    path, widening, named = PERSONS[case]
    ok, why = decide(merged_policy(autonomy, repo_file()), files=("daw/scripts/greeting.py", path),
                     widening=widening, second=SECOND)
    assert ok is False, f"{case}: {why}"
    assert why.startswith("widening not asked: ") and named in why, f"{case}: {why}"


# C3 -------------------------------------------------------------------------

# What no longer needs a person: each case with the evidence it asks for.
# (decide()'s keyword arguments; C4 takes one piece of each away.)
MERGES = {
    "high-risk-high-complexity": {},
    "workflow-widens-nothing": {"files": ("daw/scripts/greeting.py", ".github/workflows/x.yml"), "widening": ()},
    "critical": {"text": "critical", "second": SECOND},
    "security": {"labels": ("security",), "second": SECOND_ACCESS, "tests": (ACCESS_TEST,)},
}


def asked(case, **change):
    """decide()'s arguments for MERGES' CASE, with CHANGE over them."""
    kwargs = dict(MERGES[case], **change)
    if kwargs.get("text") == "critical":
        kwargs["text"] = body("Critical")
    return kwargs


@pytest.mark.parametrize("case", sorted(MERGES))
def test_c3_with_its_evidence_it_merges_on_its_own(case):
    autonomy = with_engine()
    if autonomy is None:
        return
    ok, why = decide(merged_policy(autonomy, repo_file()), **asked(case))
    assert ok is True, f"{case}: {why}"
    assert why.startswith("merges by policy"), f"{case}: {why}"


# C4 -------------------------------------------------------------------------

# Each one a C3 case with one piece of its evidence taken away: (the case,
# what changes, what the engine's reason names as missing).
NOT_TESTED = {CHECK: "success"}
MISSING = {
    "no-test-first": ("high-risk-high-complexity", {"checks": NOT_TESTED}, ["`test-first / Test first` did not run"]),
    "test-first-failed": ("high-risk-high-complexity", {"checks": dict(GREEN, **{TEST_FIRST: "failure"})},
                          ["`test-first / Test first` concluded failure"]),
    "workflow-no-test-first": ("workflow-widens-nothing", {"checks": NOT_TESTED}, ["`test-first / Test first` did not run"]),
    "critical-no-second-review": ("critical", {"second": None},
                                  ["a second review, by another model, has not judged it", "(Critical)"]),
    "critical-no-test-first": ("critical", {"checks": NOT_TESTED}, ["`test-first / Test first` did not run"]),
    "security-no-second-review": ("security", {"second": None},
                                  ["a second review, by another model, has not judged it", "(Security)"]),
    # Since #1624 a blocking record with no summary is a review that never
    # answered, so the one that blocks says why.
    "second-review-blocks": ("critical", {"second": dict(SECOND, blocking=True, summary="a hole")},
                             ["the second review blocks it"]),
    "second-review-of-another-head": ("critical", {"second": dict(SECOND, sha="f" * 40)}, ["has not judged it"]),
    "security-test-not-proven": ("security", {"second": dict(SECOND_ACCESS, proves={"access": False})},
                                 ["the second review does not find that its test shows an unauthorised user is refused"]),
}


@pytest.mark.parametrize("missing", sorted(MISSING))
def test_c4_without_its_evidence_it_does_not_merge_and_says_what_is_missing(missing):
    autonomy = with_engine()
    if autonomy is None:
        return
    case, change, named = MISSING[missing]
    ok, why = decide(merged_policy(autonomy, repo_file()), **asked(case, **change))
    assert ok is False, f"{missing}: {why}"
    assert why.startswith("evidence missing: "), f"{missing}: {why}"
    for piece in named:
        assert piece in why, f"{missing}: {piece!r} not in {why!r}"


def test_c4_every_case_that_merges_has_a_twin_without_its_evidence():
    """The pairing is what keeps C3 honest: a case that merges with no twin
    proving the evidence is asked for would hide an engine that stops
    asking."""
    assert set(MERGES) <= {case for case, _, _ in MISSING.values()}


# C5 -------------------------------------------------------------------------

def autonomy_mutations():
    """scripts/mutate.py's faults in .github/autonomy.yml, as (name, apply)."""
    spec = importlib.util.spec_from_file_location("daw_mutate", os.path.join(ROOT, "scripts", "mutate.py"))
    mutate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate)
    return [(name, apply) for name, apply in mutate.MUTATIONS
            if getattr(apply, "probe", (None, None))[1] == ".github/autonomy.yml"]


def mutated(apply, tmp_path):
    """The autonomy file as APPLY leaves it, in a copy under TMP_PATH."""
    os.makedirs(tmp_path / ".github", exist_ok=True)
    with open(REPO_FILE, encoding="utf-8") as fh:
        (tmp_path / ".github" / "autonomy.yml").write_text(fh.read(), encoding="utf-8")
    assert apply(str(tmp_path)) is None, "the mutation no longer applies"
    return yaml.safe_load((tmp_path / ".github" / "autonomy.yml").read_text(encoding="utf-8")) or {}


# The faults scripts/mutate.py injects in the file, by their names there.
FAULTS = (
    "the autonomy file lowers what the human-issue lane merges on its own to medium",
    "the autonomy file drops the delegated lane",
    "the autonomy file lowers the human-issue lane's max-complexity",
)


def test_c5_the_autonomy_file_has_its_mutations():
    names = [name for name, _ in autonomy_mutations()]
    assert set(FAULTS) <= set(names), names


@pytest.mark.parametrize("name", FAULTS)
def test_c5_each_mutation_of_the_autonomy_file_is_caught(name, tmp_path):
    apply = dict(autonomy_mutations()).get(name)
    assert apply is not None, f"scripts/mutate.py has no mutation {name!r}"
    data = mutated(apply, tmp_path)
    with pytest.raises(AssertionError):
        raised(data)
    autonomy = engine("autonomy")
    if autonomy is None:
        return
    # With the engine, a lowered human-issue lane no longer merges the
    # high-risk, high-complexity issue the file exists for (C1, C3) without
    # the evidence its lowered cap asks for (#1496).
    if "human-issue" in name:
        ok, why = decide(merged_policy(autonomy, data))
        cap = "(Complexity)" if "max-complexity" in name else "(Risk)"
        assert ok is False and why.startswith("evidence missing: ") and cap in why, f"{name}: {why}"
