"""What a green run on `main` measured is kept, and the next plans weigh with it (#275).

`scripts/suite_costs.txt` moves only when somebody writes it, so the suite's shards
were planned with minutes that were no longer true, and one reached the job's limit in
the merge queue. Now the `costs` job of `verify.yml` saves what the macOS shards of a
green push to `main` took in the GitHub Actions cache; the plan of every run restores
the newest save, and the shards and the gate of that run read the one the plan used.

The workflow's own `run:` steps are what runs here, over reports written by the test:
what GitHub gives them (the event, the artifacts, the cache) is played by the test.
"""
import os
import re
import shutil
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
SHARDS = os.path.join(SCRIPTS, "suite_shards.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "verify.yml")
KEPT = ".suite-costs/suite_costs.txt"
REPO = "https://github.com/DiluxOne/dilux-agentic-workflow"
RUN = REPO + "/actions/runs/4242"
KEY = "suite-costs-4242-1"


def jobs():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.safe_load(fh)["jobs"]


def steps_using(job, action):
    return [s for s in job.get("steps") or [] if str(s.get("uses", "")).startswith(action + "@")]


def steps_running(job, text):
    return [s for s in job.get("steps") or [] if text in str(s.get("run", ""))]


def filled(text, values):
    """TEXT with every `${{ name }}` GitHub would fill in, from VALUES; one that is not
    there fails the test."""
    return re.sub(r"\$\{\{\s*([^}]+?)\s*\}\}", lambda m: str(values[m.group(1)]), str(text))


def run_step(step, cwd, values, **env):
    """The step's own script, as GitHub runs it, with its `env:` filled from VALUES."""
    given = {k: filled(v, values) for k, v in (step.get("env") or {}).items()}
    return subprocess.run(["bash", "-e", "-c", filled(step["run"], values)], cwd=str(cwd),
                          env=dict(os.environ, **given, **env), capture_output=True, text=True,
                          timeout=120)


def cli(*argv, script=SHARDS):
    return subprocess.run([sys.executable, str(script), *map(str, argv)], capture_output=True,
                          text=True, timeout=120)


# ── C1: a green push to main keeps what its macOS shards measured ───────────

def costs_job():
    found = jobs().get("costs")
    assert found, "verify.yml keeps the costs of no run: it has no `costs` job"
    return found


def holds(condition, event, ref):
    """What the job's `if:` says: only `==` between the two names and a literal, and `&&`."""
    said = {"github.event_name": event, "github.ref": ref}
    answers = []
    for part in condition.split("&&"):
        m = re.fullmatch(r"\s*(github\.\w+) == '([^']+)'\s*", part)
        assert m, "the condition says more than an event and a branch: %r" % part
        answers.append(said[m.group(1)] == m.group(2))
    return all(answers)


@pytest.mark.parametrize("event,ref,kept", [
    ("push", "refs/heads/main", True),
    ("pull_request", "refs/pull/271/merge", False),
    ("merge_group", "refs/heads/gh-readonly-queue/main/pr-271-abc", False),
    ("workflow_dispatch", "refs/heads/main", False),
    ("push", "refs/heads/other", False)])
def test_c1_only_a_push_to_main_keeps_its_costs(event, ref, kept):
    assert holds(str(costs_job()["if"]), event, ref) is kept


def test_c1_a_run_that_is_not_green_keeps_nothing():
    """GitHub skips a job whose needs did not all succeed, unless its `if:` names a
    status function; and the gates are red unless every other job passed."""
    job = costs_job()
    needs = job["needs"] if isinstance(job["needs"], list) else [job["needs"]]
    assert "suite" in needs, needs
    assert not re.search(r"always|failure|cancelled|success", str(job["if"])), job["if"]
    assert not any(s.get("continue-on-error") or "if" in s for s in job["steps"]), job["steps"]


def test_c1_nothing_else_saves_a_cache():
    saving = [(name, s["uses"]) for name, job in jobs().items() for s in job.get("steps") or []
              if re.match(r"actions/cache(/save)?@", str(s.get("uses", "")))]
    assert [name for name, _ in saving] == ["costs"], saving


def report(path, units, tests, guards="g=6"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("shard: 1/1\nunits ran: gate=1\nunit seconds: %s\ntests ran: %s\n"
                    "test seconds: %s\nguards ran: %s\njob seconds: 90\n" % (
                        units, " ".join(t.split("=")[0] + "=1" for t in tests.split()), tests,
                        guards))


def measure(tmp_path, run_id="4242"):
    """The job's own step over the artifacts of two Pythons, whose files have one name."""
    job = costs_job()
    step, = steps_running(job, "suite_shards.py --measure")
    shutil.copytree(SCRIPTS, tmp_path / "scripts", ignore=shutil.ignore_patterns("node_modules"))
    values = {"github.server_url": "https://github.com", "github.run_attempt": "1",
              "github.repository": "DiluxOne/dilux-agentic-workflow", "github.run_id": run_id}
    return job, values, run_step(step, tmp_path, values)


def test_c1_it_keeps_the_slower_python_of_each_item_under_the_runs_key_and_address(tmp_path):
    down, = steps_using(costs_job(), "actions/download-artifact")
    assert down["with"]["pattern"] == "suite-report-macos-*"
    assert not down["with"].get("merge-multiple"), "two Pythons' reports have the same name"
    folder = tmp_path / down["with"]["path"]
    report(folder / "suite-report-macos-latest-3.11-1" / "suite-report-1.txt",
           "gate=60", "tests/test_a.py=120 tests/test_b.py=6")
    report(folder / "suite-report-macos-latest-3.12-1" / "suite-report-1.txt",
           "gate=90", "tests/test_a.py=60 tests/test_b.py=12")
    job, values, out = measure(tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    save, = steps_using(job, "actions/cache/save")
    assert save["with"]["path"] == KEPT
    assert filled(save["with"]["key"], values) == KEY
    lines = (tmp_path / KEPT).read_text().splitlines()
    assert [ln for ln in lines if not ln.startswith("#")] == [
        "run " + RUN, "unit gate 1.50", "test tests/test_a.py 2.00", "test tests/test_b.py 0.20",
        "guard g 0.10"]
    # The save comes after the step that reads the file back.
    assert job["steps"].index(save) > job["steps"].index(
        steps_running(job, "suite_shards.py --read-costs")[0])


def test_c1_what_does_not_read_back_is_not_saved(tmp_path):
    """A unit over the job's limit is no measurement: the step fails, and the save with it."""
    report(tmp_path / "reports" / "a" / "suite-report-1.txt", "gate=6000", "tests/test_a.py=60")
    _job, _values, out = measure(tmp_path)
    assert out.returncode != 0 and "unit gate 100.00" in out.stderr, out.stdout + out.stderr


def test_c1_the_folder_of_the_costs_is_not_committed():
    with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
        assert ".suite-costs/" in fh.read().splitlines()
