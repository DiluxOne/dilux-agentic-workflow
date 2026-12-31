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
