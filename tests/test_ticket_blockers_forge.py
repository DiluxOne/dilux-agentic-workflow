"""#154: a ticket waits on another, under `tickets.id-source: issue`.

The links are the forge's own relation ("blocked by" on GitHub, predecessor on
Azure DevOps), asked of the fake `gh` and `az` of `fakecli.py`, and the record
never stands in for it. Local bare repositories, no network, no model.
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import family_kit  # noqa: E402
from blockers_kit import (DAW, NONE_MERGED, blocked, branch, daw, env, git, merged, on_forge,  # noqa: E402,F401
                          raw, record, registry_text, registry_tip, repo)
from fakecli import FakeCLI  # noqa: E402

CONFIG = "version: 2\ntickets:\n  id-source: issue\n"
SHOP = "pr list --repo acme/shop"
WEB = "https://github.com/acme/shop/issues/%d"


def relation(number):
    return ("api repos/{owner}/{repo}/issues/%d/dependencies/blocked_by?per_page=100" % number)


def issue(number, state="open", reason=None, url=None):
    """An issue in the shape GitHub's REST API answers with."""
    return {"id": 9000 + number, "number": number, "state": state, "state_reason": reason,
            "title": "issue %d" % number, "html_url": url or WEB % number}


def answers(cli, by, merges=NONE_MERGED, **more):
    """`gh` answering the relation of each issue in `by`, and the merges."""
    routes = {relation(n): {"out": json.dumps(got)} for n, got in by.items()}
    routes[SHOP] = {"out": merges}
    routes.update(more)
    cli.add("gh", routes)


@pytest.fixture()
def shop(tmp_path, env, monkeypatch):
    """FEAT-3 and FEAT-5, each its issue's number, in a registry of issues."""
    clone = repo(tmp_path, "shop", CONFIG)
    for n in (3, 5):
        record(clone, "FEAT-%d" % n, issue=WEB % n)
    cli = FakeCLI(tmp_path, monkeypatch)
    return clone, cli


# ── C2: GitHub's "blocked by", and nothing else ──────────────────────────────

def test_c2_the_answer_is_the_relation_github_has(shop):
    clone, cli = shop
    answers(cli, {5: [issue(3)], 3: []})
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "blocked", got
    [b] = got["blockers"]
    assert b["id"] == "FEAT-3" and "open" in b["reason"] and WEB % 3 in b["reason"], b
    assert relation(5).split() in cli.calls("gh"), cli.calls("gh")
    assert set(cli.cwds("gh")) == {os.path.realpath(str(clone))}

    # Closed, and not merged; closed and merged, whatever its branch says.
    branch(clone, "FEAT-3", "CODE")
    answers(cli, {5: [issue(3, "closed", "completed")]})
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "blocked" and "no merged pull request" in got["reasons"][0], got
    answers(cli, {5: [issue(3, "closed", "completed")]}, merged("FEAT-3"))
    assert blocked(clone, "FEAT-5")["state"] == "clear"
    answers(cli, {5: []})
    assert blocked(clone, "FEAT-5")["state"] == "clear"


def test_c2_a_record_that_carries_the_field_is_refused_and_never_merged(shop):
    clone, cli = shop
    record(clone, "FEAT-5", issue=WEB % 5, by=("FEAT-3",))
    answers(cli, {5: []})
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "refused", got
    assert "FEAT-3" in got["reasons"][0] and "Blocked by" in got["reasons"][0], got
    assert "daw unblock FEAT-5 --by FEAT-3" in got["blockers"][0]["remove"], got
    assert cli.calls("gh") == [], "the two sources were read together"
    # `daw unblock` takes the stray field out, and the relation decides.
    r = daw(clone, "unblock", "FEAT-5", "--by", "FEAT-3")
    assert r.returncode == 0, r.stderr
    assert "Blocked by" not in registry_text(clone, "FEAT-5")
    assert blocked(clone, "FEAT-5")["state"] == "clear"


def test_c2_daw_block_writes_nothing_and_names_the_forges_command(shop):
    clone, cli = shop
    answers(cli, {5: []})
    tip = registry_tip(clone)
    r = daw(clone, "block", "FEAT-5", "--by", "FEAT-3")
    assert r.returncode == 2 and registry_tip(clone) == tip, r.stderr
    assert "gh api -X POST repos/acme/shop/issues/5/dependencies/blocked_by" in r.stderr, r.stderr
    assert "repos/acme/shop/issues/3" in r.stderr, r.stderr
    r = daw(clone, "unblock", "FEAT-5", "--by", "FEAT-3")
    assert r.returncode == 2 and registry_tip(clone) == tip, r.stderr
    assert "gh api -X DELETE repos/acme/shop/issues/5/dependencies/blocked_by/" in r.stderr, r
    assert not [c for c in cli.calls("gh") if "-X" in c], "DAW wrote the relation itself"


def test_c2_daw_block_reads_the_settings_from_a_folder_below_the_root(shop):
    clone, cli = shop
    answers(cli, {5: []})
    below = clone / "src"
    below.mkdir()
    tip = registry_tip(clone)
    r = subprocess.run([sys.executable, DAW, "block", "FEAT-5", "--by", "FEAT-3"],
                       capture_output=True, text=True, cwd=str(below))
    assert r.returncode == 2 and "id-source: issue" in r.stderr, r.stdout + r.stderr
    assert registry_tip(clone) == tip


def test_c2_an_issue_closed_as_not_planned_is_a_dropped_blocker(shop):
    clone, cli = shop
    answers(cli, {5: [issue(3, "closed", "not_planned")]}, merged("FEAT-3"))
    got = blocked(clone, "FEAT-5")
    [b] = got["blockers"]
    assert got["state"] == "blocked" and b["state"] == "dropped", got
    assert b["remove"] == "gh api -X DELETE repos/acme/shop/issues/5/dependencies/blocked_by/9003"


@pytest.mark.parametrize("url, number", [
    ("https://github.com/acme/other/issues/3", 3),      # its number is a ticket's here
    ("https://github.com/acme/shop/issues/77", 77),     # no ticket was born from it
])
def test_c2_a_blocking_issue_that_is_no_ticket_here_is_refused_naming_it(shop, url, number):
    clone, cli = shop
    answers(cli, {5: [issue(number, "closed", "completed", url)]}, merged("FEAT-3"))
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "refused" and url in got["reasons"][0], got


@pytest.mark.parametrize("out", [
    json.dumps([issue(n) for n in range(100, 200)]),    # a full page: there may be more
    json.dumps({"message": "?"}),
    json.dumps([{"number": 3}]),
    "not json",
])
def test_c2_an_answer_that_is_not_the_whole_relation_is_unknown(shop, out):
    clone, cli = shop
    cli.add("gh", {relation(5): {"out": out}})
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "unknown" and got["reasons"], got


def test_c2_under_counter_the_forges_relation_is_never_read(tmp_path, env, monkeypatch):
    clone = repo(tmp_path, "shop")
    cli = FakeCLI(tmp_path, monkeypatch)
    answers(cli, {5: [issue(3)]})
    record(clone, "FEAT-3", issue=WEB % 3)
    record(clone, "FEAT-5", issue=WEB % 5)
    assert blocked(clone, "FEAT-5")["state"] == "clear"
    assert cli.calls("gh") == []


def test_c2_a_familys_issues_are_asked_in_the_workspace(tmp_path, env, monkeypatch):
    ws = repo(tmp_path, "ws", CONFIG)
    family_kit.repoint(ws, "acme/ws", tmp_path / "origins" / "ws.git")
    api = repo(tmp_path, "api")
    (api / "AGENTS.md").write_text("# api\n\n## Repo family\n\n| Field | Value |\n"
                                   "|---|---|\n| Workspace | acme/ws |\n")
    git(api, "add", "AGENTS.md")
    git(api, "commit", "-q", "-m", "agents")
    url = "https://github.com/acme/ws/issues/%d"
    for n in (3, 5):
        record(ws, "FEAT-%d" % n, parts=(("acme/api", "active"),), issue=url % n)
    cli = FakeCLI(tmp_path, monkeypatch)
    cli.add("gh", {relation(5): {"out": json.dumps([issue(3, url=url % 3)])},
                   relation(3): {"out": "[]"}})
    got = blocked(api, "FEAT-5")
    assert got["state"] == "blocked" and got["blockers"][0]["id"] == "FEAT-3", got
    where = [d for c, d in zip(cli.calls("gh"), cli.cwds("gh")) if "dependencies" in c[-1]]
    assert where and set(where) == {os.path.realpath(str(ws))}, where


# ── C2: Azure DevOps' predecessor ────────────────────────────────────────────

AZ_ITEM = "https://dev.azure.com/acme/_apis/wit/workItems/%d"
REVERSE, FORWARD = "System.LinkTypes.Dependency-Reverse", "System.LinkTypes.Dependency-Forward"


def item(number, state="Active", before=(), after=()):
    """A work item in the shape `az boards work-item show --expand relations` prints."""
    links = [{"rel": REVERSE, "url": AZ_ITEM % n, "attributes": {}} for n in before]
    links += [{"rel": FORWARD, "url": AZ_ITEM % n, "attributes": {}} for n in after]
    return {"id": number, "fields": {"System.State": state, "System.Title": "t"},
            "relations": links or None, "url": AZ_ITEM % number}


def boards(cli, *items, merges="[]"):
    routes = {"boards work-item show --id %d" % i["id"]: {"out": json.dumps(i)} for i in items}
    routes["repos pr list"] = {"out": merges}
    cli.add("az", routes)


@pytest.fixture()
def azure(tmp_path, env, monkeypatch):
    clone = repo(tmp_path, "shop", CONFIG)
    for n in (3, 5):
        record(clone, "FEAT-%d" % n, parts=(("acme/Shop/shop", "active"),),
               issue="https://dev.azure.com/acme/Shop/_workitems/edit/%d" % n)
    cli = FakeCLI(tmp_path, monkeypatch)
    on_forge(cli, "https://dev.azure.com/acme/Shop/_git/")
    return clone, cli


AZ_MERGED = json.dumps([{"pullRequestId": 8, "status": "completed", "mergeStatus": "succeeded",
                         "sourceRefName": "refs/heads/feat/FEAT-3-work"}])


def test_c2_azures_predecessor_blocks_and_its_successor_does_not(azure):
    clone, cli = azure
    boards(cli, item(5, before=(3,)), item(3, after=(5,)))
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "blocked" and [b["id"] for b in got["blockers"]] == ["FEAT-3"], got
    assert "Active" in got["reasons"][0], got
    show = [c for c in cli.calls("az") if c[:3] == ["boards", "work-item", "show"]]
    assert show and all(c[c.index("--expand") + 1] == "relations" for c in show), show
    assert blocked(clone, "FEAT-3")["state"] == "clear", "a successor blocked its predecessor"


@pytest.mark.parametrize("state, merges, verdict, blocker", [
    ("Closed", AZ_MERGED, "clear", "clear"),
    ("Done", AZ_MERGED, "clear", "clear"),
    ("Closed", "[]", "blocked", "blocked"),
    ("Resolved", AZ_MERGED, "blocked", "blocked"),
    ("Shipped", AZ_MERGED, "blocked", "blocked"),
    ("Removed", AZ_MERGED, "blocked", "dropped"),
])
def test_c2_which_work_item_states_close_a_blocker(azure, state, merges, verdict, blocker):
    clone, cli = azure
    boards(cli, item(5, before=(3,)), item(3, state), merges=merges)
    got = blocked(clone, "FEAT-5")
    assert (got["state"], got["blockers"][0]["state"]) == (verdict, blocker), got
    if state in ("Resolved", "Shipped"):
        assert state in got["reasons"][0], got
    if verdict != "clear":
        assert got["blockers"][0]["remove"] == (
            "az boards work-item relation remove --id 5 --relation-type predecessor "
            "--target-id 3 --org https://dev.azure.com/acme"), got


@pytest.mark.parametrize("broken", [
    {"id": 5, "fields": {}, "relations": None},
    {"id": 6, "fields": {"System.State": "Active"}, "relations": None},
    {"id": 5, "fields": {"System.State": "Active"}, "relations": "none"},
    {"id": 5, "fields": {"System.State": "Active"},
     "relations": [{"rel": REVERSE, "url": "https://dev.azure.com/acme/somewhere"}]},
])
def test_c2_a_work_item_of_another_shape_is_unknown(azure, broken):
    clone, cli = azure
    cli.add("az", {"boards work-item show --id 5": {"out": json.dumps(broken)}})
    assert blocked(clone, "FEAT-5")["state"] == "unknown"


# ── C3: the forge's relation is held to the same rules ───────────────────────

def test_c3_a_cycle_on_the_forge_is_named_and_each_issue_is_asked_once(shop):
    clone, cli = shop
    record(clone, "FEAT-7", issue=WEB % 7)
    answers(cli, {5: [issue(3)], 3: [issue(7)], 7: [issue(5)]})
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "refused", got
    said = " ".join(got["reasons"])
    assert "FEAT-5 -> FEAT-3 -> FEAT-7 -> FEAT-5" in said, said
    assert "issues/5/dependencies/blocked_by/9003" in said, said
    asked = [c for c in cli.calls("gh") if "dependencies" in c[-1]]
    assert len(asked) == 3, asked


def test_c3_the_walk_stops_at_a_closed_blocker(shop):
    clone, cli = shop
    answers(cli, {5: [issue(3, "closed", "completed")]}, merged("FEAT-3"))
    assert blocked(clone, "FEAT-5")["state"] == "clear"
    assert [c for c in cli.calls("gh") if "dependencies" in c[-1]] == [relation(5).split()]


def test_c3_an_open_blocker_whose_record_is_broken_is_refused_naming_it(shop):
    clone, cli = shop
    raw(clone, "FEAT-3", "# FEAT-3\n\nnot a record\n")
    answers(cli, {5: [issue(3)]})
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "refused", got
    assert "FEAT-3, whose record breaks its schema" in " ".join(got["reasons"]), got


def test_c3_an_issue_that_blocks_itself_is_refused(shop):
    clone, cli = shop
    answers(cli, {5: [issue(5)]})
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "refused" and "itself" in got["reasons"][0], got


def test_c3_daw_block_names_no_command_for_a_link_it_would_refuse(shop):
    clone, cli = shop
    answers(cli, {})
    for by, said in (("FEAT-77", "FEAT-77"), ("FEAT-5", "itself")):
        r = daw(clone, "block", "FEAT-5", "--by", by)
        assert r.returncode == 2 and said in r.stderr and "gh api" not in r.stderr, r.stderr


def test_c3_azures_cycle_is_named(azure):
    clone, cli = azure
    boards(cli, item(5, before=(3,)), item(3, before=(5,)))
    got = blocked(clone, "FEAT-5")
    assert got["state"] == "refused" and "FEAT-5 -> FEAT-3 -> FEAT-5" in " ".join(got["reasons"])
    assert len([c for c in cli.calls("az") if "work-item" in c]) == 2, "an item was asked twice"
