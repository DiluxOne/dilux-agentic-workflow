"""A closed pull request ends its own run of the mutations (#205).

A close is not a push, so the run of `mutations.yml` a merged pull request
left behind kept up to 150 of the organisation's shared runners for hours,
for a result nobody reads. `mutations-cancel.yml` runs when a pull request
closes and joins that run's `concurrency` group, which cancels it.

GitHub does the cancelling, so what a test can hold is the configuration: each
group is worked out here from the workflow's own text, over the events GitHub
sends, with `github.ref` as GitHub sets it on each.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")
MUTATIONS = "mutations.yml"


def workflows():
    """Every workflow of the repository, parsed, by its file's name."""
    out = {}
    for name in sorted(os.listdir(WORKFLOWS)):
        if name.endswith((".yml", ".yaml")):
            with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as fh:
                out[name] = yaml.safe_load(fh)
    return out


def triggers(workflow):
    on = workflow.get("on", workflow.get(True)) or {}  # PyYAML reads a bare `on:` as True
    if isinstance(on, str):
        on = [on]
    return on if isinstance(on, dict) else dict.fromkeys(on)


# ── The events, as GitHub sends them ─────────────────────────────────────────

def pull_request(action, number=205, ref=None, merged=False):
    return {"event_name": "pull_request", "ref": ref or "refs/pull/%d/merge" % number,
            "event": {"action": action, "pull_request": {"number": number, "merged": merged}}}


def on_main(event_name):
    return {"event_name": event_name, "ref": "refs/heads/main", "event": {}}


MERGED = pull_request("closed", ref="refs/heads/main", merged=True)
CLOSED_UNMERGED = pull_request("closed")
# What `pull_request` means with no `types:`.
DEFAULT_TYPES = ["opened", "synchronize", "reopened"]


def runs_on(workflow, github):
    """Whether the event starts the workflow, by its name and its action."""
    on = triggers(workflow)
    if github["event_name"] not in on:
        return False
    if github["event_name"] != "pull_request":
        return True
    types = (on["pull_request"] or {}).get("types", DEFAULT_TYPES)
    return github["event"]["action"] in ([types] if isinstance(types, str) else types)


# ── The expressions a `concurrency` uses, and nothing else ───────────────────

def _operand(text, github):
    text = text.strip()
    if re.fullmatch(r"'[^']*'", text):
        return text[1:-1]
    assert re.fullmatch(r"github(\.\w+)+", text), "an expression this test cannot read: %r" % text
    value = {"github": github}
    for key in text.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def evaluate(expression, github):
    """`a || b == 'c'` as GitHub reads it: a missing value is empty, `==` binds first."""
    value = None
    for part in expression.split("||"):
        sides = [_operand(side, github) for side in part.split("==")]
        assert len(sides) <= 2, "an expression this test cannot read: %r" % expression
        value = sides[0] if len(sides) == 1 else sides[0] == sides[1]
        if value:
            break
    return value


def concurrency(workflow, github):
    """(the group's text, whether it cancels what runs in it) for one event."""
    github = dict(github, workflow=workflow["name"])
    block = workflow["concurrency"]

    def text(match):
        value = evaluate(match.group(1), github)
        return "" if value is None else str(value)
    group = re.sub(r"\$\{\{(.*?)\}\}", text, block["group"])
    cancel = block.get("cancel-in-progress", False)
    if isinstance(cancel, str):
        inner = re.fullmatch(r"\$\{\{(.*?)\}\}", cancel.strip())
        assert inner, "cancel-in-progress is text: %r" % cancel
        cancel = evaluate(inner.group(1), github)
    assert isinstance(cancel, bool), "cancel-in-progress is not a yes or a no: %r" % (cancel,)
    return group, cancel


def that_run_on_a_close():
    return {name: w for name, w in workflows().items() if runs_on(w, CLOSED_UNMERGED)}


def that_cancel_on_a_close():
    """The workflows a close starts that take a group: what ends the run."""
    found = {name: w for name, w in that_run_on_a_close().items() if "concurrency" in w}
    assert found, "no workflow joins a `concurrency` group when a pull request closes"
    return found


# ── C1: closing joins the group of the pull request's own run ────────────────

def test_c1_a_close_cancels_the_group_of_the_pull_requests_own_run():
    mutations = workflows()[MUTATIONS]
    for number in (1, 205):
        running, _ = concurrency(mutations, pull_request("synchronize", number))
        for closed in (pull_request("closed", number),
                       pull_request("closed", number, "refs/heads/main", merged=True)):
            joined = [name for name, w in that_cancel_on_a_close().items()
                      if concurrency(w, closed) == (running, True)]
            assert len(joined) == 1, "no single workflow cancels %r on a close: %s" % (running, joined)


def test_c1_every_close_ends_the_run_whatever_the_pull_request_changes():
    # A `paths:` or `branches:` filter would leave some closed pull requests' runs alive.
    for name, w in that_cancel_on_a_close().items():
        assert set(triggers(w)["pull_request"]) == {"types"}, (name, triggers(w))


# ── C2: and never the group of `main` ────────────────────────────────────────

def test_c2_a_merged_close_whose_ref_is_main_does_not_join_the_group_of_main():
    mutations = workflows()[MUTATIONS]
    main, _ = concurrency(mutations, on_main("schedule"))
    assert MERGED["ref"] == on_main("schedule")["ref"]
    own, _ = concurrency(mutations, pull_request("synchronize"))
    assert own != main
    for name, w in that_cancel_on_a_close().items():
        group, _ = concurrency(w, MERGED)
        assert group == own, "%s joins %r, not the group of its pull request" % (name, group)
        assert group != main, "%s joins the group of main" % name


def test_c2_two_pull_requests_never_share_a_group():
    for name, w in dict(that_cancel_on_a_close(), **{MUTATIONS: workflows()[MUTATIONS]}).items():
        groups = {concurrency(w, pull_request("closed", number, "refs/heads/main", merged=True))[0]
                  for number in (1, 20, 205)}
        assert len(groups) == 3, (name, groups)


# ── C3: closing starts no shard, runs no code and needs no permission ────────

def test_c3_nothing_that_runs_on_a_close_starts_a_shard_or_checks_out_the_code():
    running = that_run_on_a_close()
    assert MUTATIONS not in running, "a close starts the mutations again"
    for name, w in running.items():
        for job, body in w["jobs"].items():
            for step in body.get("steps") or []:
                for script in ("mutate.py", "kill_map_ledger.py"):
                    assert script not in str(step.get("run", "")), (name, job, script)
                assert "actions/checkout" not in str(step.get("uses", "")), (name, job)


def wider_than_reading_the_code(permissions):
    """What a `permissions:` block grants past `contents: read`. Left out, it
    is the token's default, which can write."""
    if not isinstance(permissions, dict):
        return "nothing declared" if permissions is None else permissions
    return {scope: level for scope, level in permissions.items()
            if level != "none" and (scope, level) != ("contents", "read")}


def test_c3_closing_needs_no_permission():
    for name, w in that_run_on_a_close().items():
        assert not wider_than_reading_the_code(w.get("permissions")), (name, w.get("permissions"))
    # Down to its jobs for what ends the run; issues.yml, the organisation's,
    # gives each of its jobs what it needs.
    for name, w in that_cancel_on_a_close().items():
        for job, body in w["jobs"].items():
            assert not wider_than_reading_the_code(body.get("permissions", {})), (name, job)
            assert "secrets" not in body and "secrets." not in yaml.safe_dump(body), (name, job)
            # Fixed text only: nothing of the pull request reaches a shell.
            for step in body.get("steps") or []:
                assert "${{" not in str(step.get("run", "")), (name, job, step)


# ── C4: what worked before stays ─────────────────────────────────────────────

@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_c4_on_main_a_run_still_waits_for_the_one_in_progress(event):
    mutations = workflows()[MUTATIONS]
    assert runs_on(mutations, on_main(event)), "%s no longer starts the mutations" % event
    group, cancel = concurrency(mutations, on_main(event))
    assert cancel is False, "%s cancels the run in progress on main" % event
    assert group == concurrency(mutations, on_main("schedule"))[0], "%s does not wait for main's run" % event


@pytest.mark.parametrize("action", ["synchronize", "reopened"])
def test_c4_a_new_push_or_a_reopen_runs_and_cancels_the_old_run(action):
    mutations = workflows()[MUTATIONS]
    assert runs_on(mutations, pull_request(action)), "%s no longer starts the mutations" % action
    group, cancel = concurrency(mutations, pull_request(action))
    assert cancel is True, "%s leaves the old run going" % action
    assert group == concurrency(mutations, pull_request("opened"))[0], group


# ── C5: it cannot come off quietly ───────────────────────────────────────────

NEW_FAULTS = {
    "a merged pull request's run of the mutations goes on, on the shared runners":
        test_c1_a_close_cancels_the_group_of_the_pull_requests_own_run,
    "closing a pull request cancels the group of its ref, which may be main's":
        test_c2_a_merged_close_whose_ref_is_main_does_not_join_the_group_of_main,
}


def in_a_copy(tmp_path, monkeypatch):
    """The facts above, asked from here on of a copy of the workflows."""
    copy = tmp_path / ".github" / "workflows"
    shutil.copytree(WORKFLOWS, copy)
    monkeypatch.setattr(sys.modules[__name__], "WORKFLOWS", str(copy))
    return copy


@pytest.mark.parametrize("label", sorted(NEW_FAULTS))
def test_c5_each_way_back_is_a_fault_this_file_catches(label, tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "mutate_205", os.path.join(ROOT, "scripts", "mutate.py"))
    mutate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate)
    faults = dict(mutate.MUTATIONS)
    assert label in faults, "scripts/mutate.py has no fault %r" % label
    in_a_copy(tmp_path, monkeypatch)
    NEW_FAULTS[label]()  # the copy before the fault: green
    assert faults[label](str(tmp_path)) is None, "the fault %r no longer applies" % label
    with pytest.raises(AssertionError):
        NEW_FAULTS[label]()


def test_c5_this_file_catches_the_cancelling_workflow_gone(tmp_path, monkeypatch):
    copy = in_a_copy(tmp_path, monkeypatch)
    for name in that_cancel_on_a_close():
        (copy / name).unlink()
    for fact in NEW_FAULTS.values():
        with pytest.raises(AssertionError):
            fact()


# ── C6: every mutation still finds what it breaks ────────────────────────────

def test_c6_every_mutation_still_finds_what_it_breaks():
    # A copy `mutate.py` made carries a fault that replaced its own anchor, so
    # asked there this goes red for the fault's own footprint and hands it a
    # kill no check earned. Those copies leave `.git` out.
    if not os.path.exists(os.path.join(ROOT, ".git")):
        pytest.skip("a copy of the tree: the anchors are asked of the tree itself")
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"),
                          "--check-anchors"], cwd=ROOT, capture_output=True, text=True,
                         timeout=300)
    assert out.returncode == 0, (out.stdout + out.stderr)[-2000:]


# ── C7: the words agree ──────────────────────────────────────────────────────

def test_c7_the_docs_say_a_close_cancels_the_run_and_the_weekly_one_measures_main():
    with open(os.path.join(ROOT, "docs", "DEVELOPMENT.md"), encoding="utf-8") as fh:
        text = fh.read()
    start = text.index("### 5. CI")
    section = " ".join(text[start:text.index("\n### ", start + 1)].split())
    with open(os.path.join(WORKFLOWS, MUTATIONS), encoding="utf-8") as fh:
        text = fh.read()
    comment = " ".join(line.lstrip("# ") for line in
                       text[text.index("\npermissions:"):text.index("\nconcurrency:")].splitlines())
    for where, said, words in (
            ("docs/DEVELOPMENT.md, section 5,", section,
             ("Closing or merging a pull request cancels its run of `mutations.yml`",
              "the weekly run on `main` measures the merged code")),
            ("the comment on `concurrency`", " ".join(comment.split()),
             ("Closing or merging a pull request cancels its run",
              "the weekly run on `main` measures the merged code"))):
        for phrase in words:
            assert phrase in said, "%s does not say: %s" % (where, phrase)
