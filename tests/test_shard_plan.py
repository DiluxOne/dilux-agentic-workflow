"""The mutation run computes its own shard count (#130).

`.github/workflows/mutations.yml` used to write how many shards it runs in its
own text, three times per job: the matrix list, the job's name and the
`--shard I/N` argument. Every pull request that added enough faults had to edit
a workflow, the one file the autopilot cannot push, and two of them at once
conflicted with `main` and stalled. The count now comes from
`mutate.py --plan-shards`, in a first job the matrix reads, and `--cover`
follows the matrix to that job and adds the slices back up with the same
arithmetic.
"""
import functools
import json
import os
import re
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUTATE = os.path.join(ROOT, "scripts", "mutate.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "mutations.yml")
SHARDED = ("mutations", "kill-map")


def mutate(*argv):
    return subprocess.run([sys.executable, MUTATE, *argv], capture_output=True, text=True,
                          cwd=ROOT, timeout=120)


def workflow():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def shard_runs(job):
    return [s["run"] for s in job.get("steps", []) if "--shard" in str(s.get("run", ""))]


# ── C1: no shard count is written in the workflow ───────────────────────────

def test_the_sharded_jobs_read_their_matrix_and_count_from_the_plan():
    jobs = workflow()["jobs"]
    assert "plan" in jobs, "mutations.yml has no `plan` job to read the shard count from"
    assert any("scripts/mutate.py --plan-shards" in str(s.get("run", ""))
               for s in jobs["plan"].get("steps", [])), "the plan job does not run --plan-shards"
    for name in SHARDED:
        job = jobs[name]
        needs = job.get("needs", [])
        needs = [needs] if isinstance(needs, str) else needs
        assert "plan" in needs, "%s does not need the plan job" % name
        matrix = job["strategy"]["matrix"]["shard"]
        assert isinstance(matrix, str), "%s writes its shard list: %r" % (name, matrix)
        assert not re.search(r"\d", matrix), "%s's matrix carries a number: %s" % (name, matrix)
        assert "needs.plan.outputs." in matrix, "%s's matrix is not the plan's output" % name
        runs = shard_runs(job)
        assert runs, "%s runs no sharded step" % name
        for run in runs:
            args = re.findall(r"--shard\s+((?:\$\{\{.*?\}\}|[^\s/$]+)/(?:\$\{\{.*?\}\}|\S+))", run)
            assert args, "%s's step names --shard with no I/N: %s" % (name, run)
            for arg in args:
                assert not re.search(r"\d", arg), "%s writes a count: --shard %s" % (name, arg)
                assert "needs.plan.outputs." in arg, "%s's --shard does not read the plan" % name
        assert not re.search(r"\d", str(job.get("name", ""))), \
            "%s's name carries a count: %s" % (name, job.get("name"))


def _doctored(tmp_path, old, new, name):
    text = open(WORKFLOW, encoding="utf-8").read()
    assert old in text, "the probe's anchor is gone from the workflow: %r" % old
    path = tmp_path / name
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return mutate("--cover", str(path))


def test_cover_accepts_the_real_workflow():
    r = mutate("--cover", WORKFLOW)
    assert r.returncode == 0, r.stdout + r.stderr


def test_cover_refuses_a_literal_shard_list(tmp_path):
    n = mutate_module().shard_plan(len(mutate_module().MUTATIONS))["mutations"]
    r = _doctored(tmp_path, "shard: ${{ fromJSON(needs.plan.outputs.mutations-shards) }}",
                  "shard: %s" % json.dumps(list(range(1, n + 1))), "literal-list.yml")
    assert r.returncode != 0 and "literal" in r.stdout, r.stdout + r.stderr


def test_cover_refuses_a_literal_count(tmp_path):
    n = mutate_module().shard_plan(len(mutate_module().MUTATIONS))["mutations"]
    text = open(WORKFLOW, encoding="utf-8").read()
    path = tmp_path / "literal-count.yml"
    doctored = text.replace("/${{ needs.plan.outputs.mutations-count }}", "/%d" % n)
    assert doctored != text
    path.write_text(doctored, encoding="utf-8")
    r = mutate("--cover", str(path))
    assert r.returncode != 0 and "literal" in r.stdout, r.stdout + r.stderr


def test_cover_refuses_a_matrix_from_a_job_that_does_not_plan(tmp_path):
    r = _doctored(tmp_path, "python3 scripts/mutate.py --plan-shards",
                  "python3 scripts/mutate.py --list", "no-planner.yml")
    assert r.returncode != 0 and "--plan-shards" in r.stdout, r.stdout + r.stderr


@functools.lru_cache(maxsize=None)
def mutate_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("daw_mutate_shard_plan", MUTATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
