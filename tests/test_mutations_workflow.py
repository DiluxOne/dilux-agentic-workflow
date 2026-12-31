"""When `mutations.yml` runs, and what its jobs are (#233).

A complete run is every fault of the list. It used to start on each merge, and on
each push of a pull request that added a fault; the workflow is read here as
GitHub reads it.
"""
import os
import re
import subprocess

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "mutations.yml")


def workflow():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def triggers():
    w = workflow()
    return w.get("on", w.get(True))   # PyYAML reads a bare `on:` as True


# ── C8: a push to main does not start it ─────────────────────────────────────

def test_c8_a_push_does_not_start_it_and_the_schedule_and_a_person_do():
    on = triggers()
    assert sorted(on) == ["pull_request", "schedule", "workflow_dispatch"], sorted(on)
    # Once a week: one entry, at one minute of one day.
    (entry,) = on["schedule"]
    minute, hour, month_day, month, week_day = entry["cron"].split()
    assert all(re.fullmatch(r"\d+", field) for field in (minute, hour, week_day)), entry
    assert (month_day, month) == ("*", "*"), entry


def run_plan_step(tmp_path, event, files="", selected="", fail=None):
    """The `plan` step's own script, over a stand-in git and a stand-in mutate.py:
    what it printed, what it asked, and how it ended."""
    (step,) = [s for s in workflow()["jobs"]["plan"]["steps"] if s.get("id") == "plan"]
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    asked, output = tmp_path / "asked", tmp_path / "output"
    output.write_text("")
    (bin_ / "git").write_text("#!/bin/sh\necho \"git $*\" >> '%s'\nprintf '%%b' '%s'\n" % (asked, files))
    (bin_ / "python3").write_text(
        "#!/bin/sh\necho \"$*\" >> '%s'\ncase \"$*\" in *'%s'*) exit 1 ;; esac\n"
        "case \"$*\" in *--select*) printf '%s' ;; *) echo mutations-shards=[1]; echo mutations-count=1 ;; esac\n"
        % (asked, fail or "nothing fails here", selected))
    for tool in ("git", "python3"):
        (bin_ / tool).chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (bin_, os.environ["PATH"]), GITHUB_OUTPUT=str(output),
               EVENT=event, BASE_REF="main" if event == "pull_request" else "")
    # As GitHub runs a step with no `shell:`.
    r = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=str(tmp_path), env=env,
                       capture_output=True, text=True, timeout=60)
    out = dict(ln.split("=", 1) for ln in output.read_text().splitlines())
    return r.returncode, out, asked.read_text().splitlines()


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_c8_the_schedule_and_a_person_run_the_whole_list(tmp_path, event):
    code, out, asked = run_plan_step(tmp_path, event)
    assert code == 0 and out["faults"] == "all" and out["load"] == "false", out
    assert asked == ["scripts/mutate.py --plan-shards --faults all"], asked


# ── What a pull request runs is what --select says ───────────────────────────

def test_c8_a_pull_request_runs_what_its_change_can_alter(tmp_path):
    code, out, asked = run_plan_step(tmp_path, "pull_request", selected="3\\n17\\n")
    assert code == 0 and out["faults"] == "3,17", out
    assert asked[0] == "scripts/mutate.py --select --base origin/main", asked
    assert asked[-1] == "scripts/mutate.py --plan-shards --faults 3,17", asked


@pytest.mark.parametrize("fail", ["--select", "--plan-shards"])
def test_c8_a_selection_or_a_plan_that_fails_fails_the_step(tmp_path, fail):
    code, out, _ = run_plan_step(tmp_path, "pull_request", selected="3\\n", fail=fail)
    assert code != 0 and "faults" not in out, out


def test_c8_every_shard_and_the_cover_take_the_plans_own_selection():
    jobs = workflow()["jobs"]
    assert jobs["plan"]["outputs"]["faults"] == "${{ steps.plan.outputs.faults }}"
    for name, flag in (("mutations", "--shard"), ("coverage", "--cover")):
        (step,) = [s for s in jobs[name]["steps"] if flag in str(s.get("run", ""))]
        assert '--faults "$FAULTS"' in step["run"], step
        assert step["env"]["FAULTS"] == "${{ needs.plan.outputs.faults }}", step


# ── C10: no job runs the whole suite once per fault, and the load is its own ─

def flat(job):
    return "\n".join(str(s.get("run", "")) for s in job["steps"])


def needs_of(job):
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else needs


def test_c10_no_job_runs_the_whole_suite_once_per_fault():
    jobs = workflow()["jobs"]
    assert sorted(jobs) == ["anchors", "catchers", "coverage", "kill-map-ledger", "load",
                            "mutations", "plan"], sorted(jobs)
    for name, job in jobs.items():
        for gone in ("--kill-map", "--no-fast", "--changed", "verify_install.sh"):
            assert gone not in flat(job), (name, gone)
    # The one matrix that follows the list injects each fault once.
    assert [n for n, j in jobs.items() if "--shard " in flat(j)] == ["mutations"]
    ledger = jobs["kill-map-ledger"]
    assert ledger["name"] == "does the ledger still describe the suite?"
    assert not needs_of(ledger) and "if" not in ledger, "the ledger's check waits on another job"
    assert "mutate.py" not in flat(ledger), "the ledger's check runs faults"


def test_c10_the_runs_under_load_are_50_in_a_job_of_their_own():
    jobs = workflow()["jobs"]
    under = [n for n, j in jobs.items() if "--fast-layer" in flat(j)]
    assert under == ["load"], under
    job = jobs["load"]
    (runs,) = re.findall(r"mutate\.py --flake-check (\d+) --fast-layer$", flat(job), re.M)
    (entries,) = job["strategy"]["matrix"].values()
    assert entries == list(range(1, 26)), "the jobs are not a fixed list of 25"
    assert len(entries) * int(runs) == 50
    assert "load" not in needs_of(jobs["coverage"]), "the coverage waits on the load"
    assert jobs["coverage"]["name"] == "did every fault get injected?"
    # Where a shard's time went: nothing of it is left in the shards.
    assert "--flake-check" not in flat(jobs["mutations"])
    # A round of two takes about 13 minutes under load (#214); the limit holds two.
    assert job["timeout-minutes"] >= 2 * 13


@pytest.mark.parametrize("files, load", [
    ("tests/test_x.py\\n", "true"), ("docs/CI.md\\nscripts/mutate.py\\n", "true"),
    ("daw/scripts/session-boot.py\\n", "true"),
    ("docs/tests/x.md\\nscripts/mutate.pyc\\n", "false"), ("", "false")])
def test_c10_the_load_runs_only_where_a_new_flaky_test_could_come_from(tmp_path, files, load):
    code, out, _ = run_plan_step(tmp_path, "pull_request", files=files)
    assert code == 0 and out["load"] == load, out
    assert workflow()["jobs"]["load"]["if"] == "needs.plan.outputs.load == 'true'"


def test_c10_what_a_whole_run_found_is_kept_on_a_red_run_too():
    jobs = workflow()["jobs"]
    (upload,) = [s for s in jobs["mutations"]["steps"] if "upload-artifact" in str(s.get("uses"))]
    assert upload["if"] == jobs["catchers"]["if"] == "always() && github.event_name != 'pull_request'"
    assert '--found "found-${{ matrix.shard }}.txt"' in flat(jobs["mutations"])
    assert upload["with"]["path"] == "found-${{ matrix.shard }}.txt"
    assert "--join-catchers found" in flat(jobs["catchers"])


def test_c10_the_workflow_asks_for_nothing_more_than_reading_the_code():
    w = workflow()
    assert w["permissions"] == {"contents": "read"}
    assert not [n for n, j in w["jobs"].items() if "permissions" in j or "secrets." in yaml.safe_dump(j)]
    for name, job in w["jobs"].items():
        for step in job["steps"]:
            assert "github.base_ref" not in str(step.get("run", "")), "%s writes a branch's name in a command" % name


def test_c10_the_artifact_actions_are_pinned_to_the_commits_verify_uses():
    """A tag can be moved to other code; a commit cannot. What these hand on is what
    `--join-catchers` reads, so they are the commits `verify.yml` already runs."""
    def artifact_actions(path):
        with open(path, encoding="utf-8") as fh:
            jobs = yaml.safe_load(fh)["jobs"]
        return [s["uses"] for j in jobs.values() for s in j.get("steps") or []
                if "-artifact@" in str(s.get("uses"))]
    mine = artifact_actions(WORKFLOW)
    assert len(mine) == 3, mine
    loose = [u for u in mine if not re.fullmatch(r"actions/(up|down)load-artifact@[0-9a-f]{40}", u)]
    assert not loose, "mutations.yml uses actions not pinned to a commit: %r" % loose
    verify = artifact_actions(os.path.join(os.path.dirname(WORKFLOW), "verify.yml"))
    assert set(mine) == set(verify), (mine, verify)
