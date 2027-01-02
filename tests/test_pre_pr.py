"""`make pre-pr` runs the pull request's suites, in their order, and stops at
the first failure (DiluxOne/.github#552).

The commands are read from the workflows themselves, so a step added to
verify.yml or mutations.yml and not to the Makefile fails here. What CI alone
runs is named and left out: the shards that inject the faults the change selects
(`mutations`: the whole list for a change to how they are judged, longer than an
autopilot run, #78; as many as `mutate.py --plan-shards` computes, required
before a merge), the runs of tests/ under load (`load`), what joins the lines a
whole run found (`catchers`, never on a pull request), and what keeps the costs a
green push to `main` measured (`costs`, #275).
"""
import os
import re
import shutil
import subprocess
import sys

import pytest

import fault_kit as kit

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")
CI_ONLY_JOBS = {"mutations", "load", "catchers", "costs"}
# What only a run in CI has: the shard of its matrix, and the costs its plan restored
# from the cache. Here the suite runs whole, and weighs with the tree's list (#275).
CI_ONLY_FLAGS = {"--shard", "--costs", "--costs-key"}
COMMAND = re.compile(r"^(python3|bash) ((?:scripts|evals)/\S+)(.*)$")

if not shutil.which("make"):
    pytest.skip("make is not installed", allow_module_level=True)


def shape(line):
    """A command as (script, its flags): the values are the runner's (a ref,
    a shard), the flags are what the step asks."""
    m = COMMAND.match(line.strip())
    if not m:
        return None
    flags = [t for t in m.group(3).split() if t.startswith("--") and t not in CI_ONLY_FLAGS]
    return (m.group(2), tuple(flags))


def run_lines(script):
    """The lines a step runs, its pull request branch only: in `if [ ... ];
    then A; else B; fi`, what a pull request runs is A."""
    out = []
    for line in script.splitlines():
        line = line.split(" #", 1)[0].strip()
        if line.startswith(("elif", "else")):
            break
        out.append(line)
    return out


def workflow_commands(name):
    with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    found = []
    for job, body in data["jobs"].items():
        if job in CI_ONLY_JOBS:
            continue
        for step in body.get("steps") or []:
            for line in run_lines(step.get("run") or ""):
                if (s := shape(line)) and s not in found:
                    found.append(s)
    return found


def triggers(name):
    with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data.get("on", data.get(True)) or {}


def make_commands(npm="npm"):
    """What `make pre-pr` runs in CI (#270), on a machine with npm or without it (#212)."""
    out = subprocess.run(["make", "-n", "pre-pr", "CI=true", "NPM=" + npm], cwd=ROOT, capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return [s for line in out.stdout.splitlines() if (s := shape(line))]


def test_pre_pr_runs_the_pull_requests_suites_in_their_order():
    want = workflow_commands("verify.yml") + workflow_commands("mutations.yml")
    assert len(want) >= 9, want
    have = [s for s in make_commands() if s in want]
    assert have == want, "make -n pre-pr:\n  %s\nthe workflows:\n  %s" % (have, want)


def test_212_the_openspec_validator_runs_where_npm_is_and_is_said_where_it_is_not(tmp_path):
    validator = ("scripts/check_openspec.py", ())
    assert validator in workflow_commands("verify.yml"), "verify.yml does not run the validator"
    with_npm, without = make_commands(), make_commands(npm="")
    assert validator in with_npm and [c for c in with_npm if c != validator] == without
    # Found on PATH, and with none there it says so and goes on.
    shutil.copyfile(os.path.join(ROOT, "Makefile"), tmp_path / "Makefile")
    (tmp_path / "dx.mk").write_text(".PHONY: pre-pr\n")
    (tmp_path / "scripts").mkdir()
    for script, _flags in with_npm:
        (tmp_path / script).parent.mkdir(exist_ok=True)
        (tmp_path / script).write_text("" if script != validator[0] else "print('validated')\n")
    empty, npm = tmp_path / "empty", tmp_path / "npm"
    for folder in (empty, npm):
        folder.mkdir()
        for name in ("bash", "sh", "python3", "sed"):
            os.symlink(shutil.which(name), folder / name)
    (npm / "npm").write_text("#!/bin/sh\n")
    (npm / "npm").chmod(0o755)
    for folder, said in ((npm, "validated"), (empty, "openspec: skipped, there is no npm here; "
                                                     "verify.yml runs it")):
        out = subprocess.run([shutil.which("make"), "verify"], cwd=tmp_path, capture_output=True,
                             text=True, timeout=60, env=dict(os.environ, PATH=str(folder)))
        assert out.returncode == 0, out.stdout + out.stderr
        assert said in out.stdout.splitlines(), out.stdout


# The merge queue runs the suites (#65), but not the mutations: a group's pull
# request already ran them, and a second run of about 370 shards per merge held
# the organisation's shared runners for nothing (#192).
def test_the_merge_queue_still_runs_the_suites():
    for name in ("verify.yml", "plugin-checks-ai.yml"):
        assert "merge_group" in triggers(name), "%s does not run in the merge queue" % name


def test_the_merge_queue_runs_the_suites_but_not_the_mutations():
    on = triggers("mutations.yml")
    assert sorted(on) == sorted(["pull_request", "schedule", "workflow_dispatch"]), on
    for job, body in workflow("mutations.yml")["jobs"].items():
        for step in body.get("steps") or []:
            text = yaml.safe_dump({"run": step.get("run"), "env": step.get("env"),
                                   "if": step.get("if")})
            for word in ("merge_group", "QUEUE_BASE"):
                assert word not in text, "a step of %s in mutations.yml reads %s" % (job, word)


def workflow(name):
    with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# The organisation's runners are shared by every repository: one run of about
# 370 shards once held 363 of them at once and kept other repositories queued
# (#192). 50 + 25 caps a run at 75 jobs: the shards of the list, and the runs of
# tests/ under load, a job of their own (#233).
def test_the_mutation_matrices_run_a_limited_number_of_shards_at_once():
    jobs = workflow("mutations.yml")["jobs"]
    assert jobs["mutations"]["strategy"].get("max-parallel") == 50, jobs["mutations"]["strategy"]
    assert jobs["load"]["strategy"].get("max-parallel") == 25, jobs["load"]["strategy"]


# Each of the three facts above has its fault in mutate.py, and the tests above
# go red on a copy of the workflows where that fault is applied (#192, C4).
QUEUE_AND_LIMIT_FAULTS = {
    "the mutations matrix goes back to taking every shared runner at once":
        "test_the_mutation_matrices_run_a_limited_number_of_shards_at_once",
    "the runs of tests/ under load take every shared runner at once":
        "test_the_mutation_matrices_run_a_limited_number_of_shards_at_once",
    "the merge queue goes back to running the mutations its pull request ran":
        "test_the_merge_queue_runs_the_suites_but_not_the_mutations",
}


@pytest.mark.parametrize("label", sorted(QUEUE_AND_LIMIT_FAULTS))
def test_each_limit_and_the_queue_have_a_fault_the_tests_catch(label, tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "mutate_192", os.path.join(ROOT, "scripts", "mutate.py"))
    mutate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate)
    faults = dict(mutate.MUTATIONS)
    assert label in faults, "scripts/mutate.py has no fault %r" % label
    copy = tmp_path / ".github" / "workflows"
    shutil.copytree(WORKFLOWS, copy)
    assert faults[label](str(tmp_path)) is None, "the fault %r no longer applies" % label
    test = globals()[QUEUE_AND_LIMIT_FAULTS[label]]
    test()  # the copy before the swap: green
    monkeypatch.setattr(sys.modules[__name__], "WORKFLOWS", str(copy))
    with pytest.raises(AssertionError):
        test()


# The lines this change took out of mutations.yml held no fault's anchor, and
# the faults anchored beside them still find what they break (#192, C5). The
# same holds for the lines #194 changed in verify.yml, mutate.py and
# DEVELOPMENT.md: every mutation still applies to the changed tree (#194, C4).
# A copy of the tree asks nothing, as `every_fault_applies` says, and is no skip:
# "Test first" runs this file in one, where a skipped case is no verdict (#270).
def test_every_mutation_still_finds_what_it_breaks():
    kit.every_fault_applies()


# The section on CI says where mutations.yml runs and how many of its shards
# run at once, with the numbers the workflow holds (#192, C6).
def test_the_docs_say_where_the_mutations_run_and_their_limit():
    with open(os.path.join(ROOT, "docs", "DEVELOPMENT.md"), encoding="utf-8") as fh:
        text = fh.read()
    start = text.index("### 5. CI")
    section = text[start:text.index("\n### ", start + 1)]
    section = " ".join(section.split())
    for words in ("`mutations.yml` runs on pull requests",
                  "once a week and by hand, the whole list; never on a push to `main`, nor in the "
                  "merge queue",
                  "at most 50 `mutations` shards and 25 `load` jobs run at once"):
        assert words in section, "docs/DEVELOPMENT.md, section 5, does not say: %s" % words
    jobs = workflow("mutations.yml")["jobs"]
    assert (jobs["mutations"]["strategy"]["max-parallel"],
            jobs["load"]["strategy"]["max-parallel"]) == (50, 25)


def test_the_first_failure_stops_it(tmp_path):
    # The Makefile over stand-ins of every script: each says it ran, and the
    # first check fails.
    for name in ("Makefile", "dx.mk"):
        shutil.copyfile(os.path.join(ROOT, name), tmp_path / name)
    log = tmp_path / "ran.log"
    for script, _flags in make_commands():
        path = tmp_path / script
        path.parent.mkdir(parents=True, exist_ok=True)
        fail = "exit 1" if script == "scripts/lint_method.py" else ""
        if script.endswith(".py"):
            fail = "raise SystemExit(1)" if fail else ""
            path.write_text("open(%r, 'a').write(%r + '\\n')\n%s\n" % (str(log), script, fail))
        else:
            path.write_text("echo %s >> %s\n%s\n" % (script, log, fail))
    out = subprocess.run(["make", "pre-pr", "CI=true"], cwd=tmp_path, capture_output=True, text=True,
                         timeout=60)
    assert out.returncode != 0
    assert log.read_text().split() == ["scripts/suite_tools.sh", "scripts/lint_method.py"], log.read_text()
