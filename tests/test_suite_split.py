"""The suite runs split across jobs whose number follows its size (#137).

`scripts/verify_install.sh` ran whole in one job per (os, python), under a
15-minute limit it had grown into: on macOS it took 13–14 minutes, and a pull
request that added nothing wrong was cancelled at 15 (#136). It now runs in
units, a shard of them per job, and the number of shards is asked of the suite
(`scripts/suite_shards.py --plan`), the way `mutate.py --plan-shards` asks the
mutation list (#130). The required checks keep their names: a gate job per
(os, python) that waits for every shard and adds their reports back up.
"""
import os
import re
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")
SHARDS = os.path.join(ROOT, "scripts", "suite_shards.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "verify.yml")
SHARD_ARG = "--shard ${{ matrix.shard }}/${{ needs.plan.outputs.suite-count }}"


def workflow():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def suite_shards(*argv, cwd=ROOT):
    return subprocess.run([sys.executable, SHARDS, *argv], capture_output=True, text=True,
                          cwd=cwd, timeout=120)


def suite_steps(jobs):
    """(job, run) for every step that runs the suite."""
    return [(name, str(s.get("run", ""))) for name, job in jobs.items()
            for s in job.get("steps") or [] if "scripts/verify_install.sh" in str(s.get("run", ""))]


def needs_of(job):
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


# ── C1: no job runs the whole suite on one runner ───────────────────────────

def test_no_job_runs_the_whole_suite():
    runs = suite_steps(workflow()["jobs"])
    assert runs, "verify.yml no longer runs scripts/verify_install.sh at all"
    for job, run in runs:
        for line in run.splitlines():
            if "scripts/verify_install.sh" in line:
                assert SHARD_ARG in line, (
                    "job %r runs the whole suite on one runner: %s" % (job, line.strip()))


def test_the_shards_come_from_a_plan_computed_from_the_suite():
    jobs = workflow()["jobs"]
    assert "plan" in jobs, "verify.yml has no `plan` job to read the shard count from"
    plan = jobs["plan"]
    assert any("scripts/suite_shards.py --plan" in str(s.get("run", ""))
               for s in plan.get("steps", [])), "the plan job does not run suite_shards.py --plan"
    outputs = plan.get("outputs", {})
    for key in ("suite-shards", "suite-count"):
        assert "steps." in str(outputs.get(key, "")), "the plan job does not output %s" % key
    for name in {job for job, _run in suite_steps(jobs)}:
        job = jobs[name]
        assert "plan" in needs_of(job), "%s does not need the plan job" % name
        matrix = job["strategy"]["matrix"]["shard"]
        assert isinstance(matrix, str), "%s writes its shard list: %r" % (name, matrix)
        assert not re.search(r"\d", matrix), "%s's matrix carries a number: %s" % (name, matrix)
        assert matrix.replace(" ", "") == "${{fromJSON(needs.plan.outputs.suite-shards)}}", (
            "%s's matrix is not the plan's list: %s" % (name, matrix))


def test_a_literal_shard_list_or_count_is_refused():
    text = open(WORKFLOW, encoding="utf-8").read()
    assert not re.search(r"--shard\s+[^\s$]*\d", text.replace(SHARD_ARG, "")), (
        "verify.yml writes a shard count by hand")
    assert not re.search(r"shard:\s*\[", text), "verify.yml writes a shard list by hand"


def test_the_plan_prints_what_the_workflow_reads():
    out = suite_shards("--plan")
    assert out.returncode == 0, out.stderr
    lines = dict(line.split("=", 1) for line in out.stdout.split())
    n = int(lines["suite-count"])
    assert n >= 2, "the suite still fits one shard: %s" % out.stdout
    assert lines["suite-shards"] == "[%s]" % ",".join(str(i) for i in range(1, n + 1))
