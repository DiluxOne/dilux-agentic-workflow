"""#154: a ticket waits on another, under `tickets.id-source: counter`.

The link is a field of the ticket's record on the registry branch, written by
`daw block` and `daw unblock`; one function, `daw_blockers.blocked`, says
whether a ticket is blocked. Every test runs on local bare repositories with
the fake `gh` of `fakecli.py`: no network, no model.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from blockers_kit import (NONE_MERGED, blocked, branch, daw, env, git, merged, module,  # noqa: E402,F401
                          raw, record, registry_text, registry_tip, repo)
from fakecli import FakeCLI  # noqa: E402

SHOP = "pr list --repo acme/shop"


@pytest.fixture()
def shop(tmp_path, env, monkeypatch):
    """A standalone repository with FEAT-001 and FEAT-002 born in its registry,
    and a `gh` that lists no merged pull request."""
    clone = repo(tmp_path, "shop")
    record(clone, "FEAT-001")
    record(clone, "FEAT-002")
    cli = FakeCLI(tmp_path, monkeypatch)
    cli.add("gh", {SHOP: {"out": NONE_MERGED}})
    clone_cli = (clone, cli)
    return clone_cli


# ── C1: the link in the record, and blocked until closed and merged ──────────

def test_c1_daw_block_writes_the_link_in_the_registrys_record(shop):
    clone, _ = shop
    r = daw(clone, "block", "FEAT-002", "--by", "FEAT-001")
    assert r.returncode == 0, r.stderr
    assert "- Blocked by: FEAT-001" in registry_text(clone, "FEAT-002").splitlines()
    assert "Blocked by" not in registry_text(clone, "FEAT-001")
    # The commit names both tickets, as the person's own.
    origin = git(clone, "config", "remote.origin.url")
    said = git(origin, "log", "-1", "--format=%an %s", "daw/tickets")
    assert "Tess T" in said and "FEAT-002" in said and "FEAT-001" in said, said
    # Asked again, it writes nothing and exits 0.
    tip = registry_tip(clone)
    r = daw(clone, "block", "FEAT-002", "--by", "FEAT-001")
    assert r.returncode == 0, r.stderr
    assert registry_tip(clone) == tip


def test_c1_blocked_until_the_blocker_is_closed_with_its_parts_merged(shop):
    clone, cli = shop
    assert blocked(clone, "FEAT-002")["state"] == "clear"
    assert daw(clone, "block", "FEAT-002", "--by", "FEAT-001").returncode == 0

    # Not started: no branch, nothing merged.
    got = blocked(clone, "FEAT-002")
    assert got["state"] == "blocked", got
    assert [b["id"] for b in got["blockers"]] == ["FEAT-001"]
    assert "no merged pull request" in " ".join(got["reasons"]), got
    assert "daw unblock FEAT-002 --by FEAT-001" in got["blockers"][0]["remove"], got

    # Merged, and still open: in CODE, in a CLOSEOUT somebody owns, paused.
    cli.add("gh", {SHOP: {"out": merged("FEAT-001")}})
    for phase, owner, action, said in (
            ("CODE", None, "planned", "CODE"),
            ("CLOSEOUT", {"who": "Al <a@a>", "session": "s"}, "verified", "CLOSEOUT"),
            ("IDLE", None, "pause: later", "paused")):
        branch(clone, "FEAT-001", phase, owner=owner, action=action)
        got = blocked(clone, "FEAT-002")
        assert got["state"] == "blocked" and said in " ".join(got["reasons"]), (phase, got)

    # Closed, and nothing merged.
    branch(clone, "FEAT-001", "CLOSEOUT", action="verified")
    cli.add("gh", {SHOP: {"out": NONE_MERGED}})
    got = blocked(clone, "FEAT-002")
    assert got["state"] == "blocked" and "acme/shop" in " ".join(got["reasons"]), got

    # Closed and merged: the closeout released it, it reached IDLE, or no branch is left.
    cli.add("gh", {SHOP: {"out": merged("FEAT-001")}})
    assert blocked(clone, "FEAT-002")["state"] == "clear"
    name = branch(clone, "FEAT-001", "IDLE", action="closed")
    assert blocked(clone, "FEAT-002")["state"] == "clear"
    git(clone, "push", "-q", "origin", ":" + name)
    assert blocked(clone, "FEAT-002")["state"] == "clear"


def test_c1_the_forge_decides_whatever_the_rows_say(shop):
    clone, cli = shop
    record(clone, "FEAT-003", parts=(("acme/shop", "done"),))
    record(clone, "FEAT-004", by=("FEAT-003",))
    got = blocked(clone, "FEAT-004")
    assert got["state"] == "blocked", "a row that says done stood in for the merge: %s" % got
    cli.add("gh", {SHOP: {"out": merged("FEAT-003")}})
    assert blocked(clone, "FEAT-004")["state"] == "clear"


def test_c1_every_part_has_to_merge_and_a_dropped_part_does_not_count(shop, tmp_path):
    clone, cli = shop
    repo(tmp_path, "web")
    record(clone, "FEAT-005", parts=(("acme/shop", "active"), ("acme/web", "pending")))
    record(clone, "FEAT-006", parts=(("acme/shop", "active"), ("acme/web", "dropped: not now")))
    record(clone, "FEAT-007", by=("FEAT-005",))
    record(clone, "FEAT-008", by=("FEAT-006",))
    cli.add("gh", {SHOP: {"out": merged("FEAT-005", "FEAT-006")},
                   "pr list --repo acme/web": {"out": NONE_MERGED}})
    got = blocked(clone, "FEAT-007")
    assert got["state"] == "blocked" and "acme/web" in " ".join(got["reasons"]), got
    assert blocked(clone, "FEAT-008")["state"] == "clear"


def test_c1_an_unsplit_ticket_is_asked_in_the_repository_its_clone_comes_from(
        shop, tmp_path, monkeypatch):
    clone, cli = shop
    record(clone, "FEAT-003", parts=(("shop", "active"),))
    record(clone, "FEAT-004", by=("FEAT-003",))
    # Origin is a local path here, so no forge knows the repository: no word.
    got = blocked(clone, "FEAT-004")
    assert got["state"] == "unknown" and "shop" in " ".join(got["reasons"]), got
    # …and a `git` that says what origin's URL is on GitHub names it.
    wrapper = os.path.join(cli.bin, "git")
    with open(wrapper, "w") as fh:
        fh.write('#!/bin/sh\ncase "$*" in *"remote get-url origin") '
                 'echo https://github.com/acme/shop.git;; *) exec %s "$@";; esac\n' % cli.real_git)
    os.chmod(wrapper, 0o755)
    assert blocked(clone, "FEAT-004")["state"] == "blocked"
    cli.add("gh", {SHOP: {"out": merged("FEAT-003")}})
    assert blocked(clone, "FEAT-004")["state"] == "clear"


def test_c1_a_branch_or_a_state_that_cannot_be_read_is_unknown(shop, tmp_path):
    clone, cli = shop
    cli.add("gh", {SHOP: {"out": merged("FEAT-001")},
                   "pr list --repo acme/gone": {"out": merged("FEAT-003")}})
    record(clone, "FEAT-002", by=("FEAT-001",))
    branch(clone, "FEAT-001", "CLOSEOUT")
    branch(clone, "FEAT-001", "CLOSEOUT", name="fix/FEAT-001-other")
    got = blocked(clone, "FEAT-002")
    assert got["state"] == "unknown" and "fix/FEAT-001-other" in " ".join(got["reasons"]), got
    # A part whose repository has no clone here.
    record(clone, "FEAT-003", parts=(("acme/gone", "active"),))
    record(clone, "FEAT-004", by=("FEAT-003",))
    got = blocked(clone, "FEAT-004")
    assert got["state"] == "unknown" and "gone" in " ".join(got["reasons"]), got
    # A branch whose state is not one.
    record(clone, "FEAT-005")
    record(clone, "FEAT-006", by=("FEAT-005",))
    git(clone, "push", "-q", "origin", "main:refs/heads/feat/FEAT-005-work")
    cli.add("gh", {SHOP: {"out": merged("FEAT-005")}})
    got = blocked(clone, "FEAT-006")
    assert got["state"] == "unknown" and "state.json" in " ".join(got["reasons"]), got


def test_c1_daw_unblock_takes_the_link_out_and_says_when_there_is_none(shop):
    clone, _ = shop
    record(clone, "FEAT-003")
    before = registry_text(clone, "FEAT-002")
    for other in ("FEAT-001", "FEAT-003"):
        assert daw(clone, "block", "FEAT-002", "--by", other).returncode == 0
    assert "- Blocked by: FEAT-001, FEAT-003" in registry_text(clone, "FEAT-002").splitlines()
    r = daw(clone, "unblock", "FEAT-002", "--by", "FEAT-001")
    assert r.returncode == 0, r.stderr
    assert "- Blocked by: FEAT-003" in registry_text(clone, "FEAT-002").splitlines()
    tip = registry_tip(clone)
    r = daw(clone, "unblock", "FEAT-002", "--by", "FEAT-001")
    assert r.returncode == 2 and "FEAT-001" in r.stderr and "FEAT-002" in r.stderr, r.stderr
    assert registry_tip(clone) == tip
    # The last one gone, the record is byte for byte what it was.
    assert daw(clone, "unblock", "FEAT-002", "--by", "FEAT-003").returncode == 0
    assert registry_text(clone, "FEAT-002") == before


def test_c1_the_link_survives_every_other_write_of_the_record(shop):
    import daw_tickets as dt
    clone, _ = shop
    record(clone, "FEAT-003", parts=(("shop", "active"),), by=("FEAT-001",))
    assert dt.set_parked(str(clone), "FEAT-003", "shop", "question") is None
    dt.split(str(clone), "FEAT-003", ["acme/shop", "acme/web:acme/shop"])
    dt.part(str(clone), "FEAT-003", "acme/web", "active")
    text = registry_text(clone, "FEAT-003")
    assert "- Blocked by: FEAT-001" in text.splitlines(), text
    assert dt.parse(text)["blocked-by"] == ["FEAT-001"]


@pytest.mark.parametrize("value", ["FEAT-001, FEAT-001", "PROJ-1", "FEAT-001,", "FEAT-000", "-",
                                   "acme/shop#3"])
def test_c1_the_field_is_a_list_of_ids_none_twice(value):
    import daw_tickets as dt
    text = ("# FEAT-002: a title\n\n- Tier: FEATURE\n- Created by: t <t@t>\n"
            "- Created: 2026-01-01T00:00:00Z\n- Blocked by: %s\n\n"
            "| Repo | Depends on | Status |\n|---|---|---|\n| shop | - | active |\n")
    assert dt.parse(text % "FEAT-001, FIX-12")["blocked-by"] == ["FEAT-001", "FIX-12"]
    with pytest.raises(dt.Invalid) as why:
        dt.parse(text % value, "the-file")
    assert "the-file:6" in str(why.value) and "Blocked by" in str(why.value), why.value


def test_c1_a_ticket_with_no_record_or_no_registry_is_clear(shop, tmp_path):
    clone, cli = shop
    for ticket in ("FEAT-099", "PROJ-7", None):
        got = blocked(clone, ticket)
        assert got["state"] == "clear" and not got["reasons"], got
    alone = tmp_path / "work" / "alone"
    alone.mkdir()
    git(alone, "init", "-q", "-b", "main")
    got = blocked(alone, "FEAT-001")
    assert got["state"] == "clear" and not got["reasons"], got
    assert cli.calls("gh") == [], "a ticket with no link asked the forge"


def test_c1_a_registry_that_cannot_be_fetched_is_unknown(shop):
    clone, _ = shop
    git(clone, "remote", "set-url", "origin", "/nowhere/shop.git")
    got = blocked(clone, "FEAT-001")
    assert got["state"] == "unknown" and "/nowhere/shop.git" in " ".join(got["reasons"]), got
    git(clone, "remote", "remove", "origin")
    record_ref = "refs/remotes/origin/daw/tickets"
    git(clone, "update-ref", record_ref, git(clone, "rev-parse", "main"))
    assert blocked(clone, "FEAT-001")["state"] == "unknown", "a registry fetched before is one"


def test_c1_both_commands_are_a_persons_never_a_runs(shop):
    clone, _ = shop
    tip = registry_tip(clone)
    for cmd in ("block", "unblock"):
        r = daw(clone, cmd, "FEAT-002", "--by", "FEAT-001", env={"DAW_RUN_TICKET": "FEAT-002"})
        assert r.returncode == 2 and "run" in r.stderr, r.stderr
        r = daw(clone, cmd, "FEAT-002", "--by", "../FEAT-001")
        assert r.returncode == 2 and "../FEAT-001" in r.stderr, r.stderr
    assert registry_tip(clone) == tip


@pytest.mark.parametrize("command", [
    "python3 .daw/scripts/daw.py unblock FEAT-002 --by FEAT-001",
    "daw unblock FEAT-002 --by FEAT-001",
    "python3 -c 'import daw_blockers; daw_blockers.unblock(\".\", \"FEAT-002\", \"FEAT-001\")'",
    "cd .daw/scripts && python3 -c 'from daw_blockers import unblock'",
])
def test_c1_the_agents_shell_cannot_unblock_its_ticket(shop, command):
    import json
    import subprocess
    from blockers_kit import ROOT, SCRIPTS
    clone, _ = shop

    def hook(line):
        return subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "hook-gate.py"), "--mode", "commit",
             "--dialect", "standard", "--graph",
             os.path.join(ROOT, "daw", "rules", "transition-graph.json"), "--repo", str(clone)],
            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": line}}),
            capture_output=True, text=True, cwd=str(clone))

    r = hook(command)
    assert "daw unblock" in r.stdout + r.stderr and "person" in r.stdout + r.stderr, r
    allowed = hook("python3 .daw/scripts/daw.py block FEAT-002 --by FEAT-001")
    assert "daw unblock" not in allowed.stdout + allowed.stderr, allowed
