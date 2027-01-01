"""#156 (P1, #265): a ticket is split by part, checked before it is written.

`daw split <ID> --from plan.json` writes a record whose rows are parts, each a
ticket of its own (`FEAT-009a`) with its criteria, what the parts share and
the reasons, and copies the PRD beside it, in one commit on the registry
branch. Every test runs on local bare repositories and the fake `gh` of
`fakecli.py`, with no model and no network.
"""
import json
import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from blockers_kit import (DAW, SCRIPTS, branch, env, git, raw, record,  # noqa: E402,F401
                          registry_text, registry_tip, repo)
from fakecli import FakeCLI  # noqa: E402

TICKET = "FEAT-009"
HERE = "acme/shop"
CHANGE = "openspec/changes/feat-009-catalog"
COPY = "daw/tickets/prd/%s.md" % TICKET


def ac(*numbers):
    return ["AC-%02d" % n for n in numbers]


def change_files(count, first_file=6):
    """The change DEFINE writes, with `count` criteria over two capabilities."""
    def spec(name, fr, numbers):
        out = ["## ADDED Requirements", "", "### Requirement: FR-%02d %s" % (fr, name), "",
               "The shop SHALL do %s." % name, ""]
        for n in numbers:
            out += ["#### Scenario: AC-%02d case %d" % (n, n), "",
                    "- **WHEN** the person asks for case %d" % n,
                    "- **THEN** the shop answers %d" % n, ""]
        return "\n".join(out)
    return {"proposal.md": "## Why\n\nThe shop needs a catalog.\n",
            "specs/catalog/spec.md": spec("catalog", 1, range(1, first_file + 1)),
            "specs/orders/spec.md": spec("orders", 2, range(first_file + 1, count + 1))}


def write(root, files):
    for path, text in files.items():
        full = os.path.join(str(root), *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)


def part(letter, criteria, depends=(), uses=(), repo=HERE, **more):
    return dict({"part": letter, "repo": repo, "criteria": list(criteria),
                 "depends": list(depends), "uses": list(uses),
                 "ships": "what %s ships" % letter}, **more)


CONTRACT = {"name": "catalog api", "shape": "GET /catalog -> [{id, name}]", "owner": "a",
            "test": "tests/test_catalog.py::test_shape"}


def plan_of_eleven():
    return {"why": "11 criteria, over the 7 of a ticket",
            "parts": [part("a", ac(1, 2, 3, 4)),
                      part("b", ac(5, 6, 7, 8), ["a"], ["catalog api"]),
                      part("c", ac(9, 10, 11), ["a"], ["catalog api"])],
            "contracts": [dict(CONTRACT)]}


def write_plan(root, plan):
    write(root, {".daw-work/plan.json": plan if isinstance(plan, str) else json.dumps(plan)})
    return ".daw-work/plan.json"


def daw(root, *args, env=None):
    return subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True,
                          cwd=str(root), env=dict(os.environ, **(env or {})))


def split(root, plan, *more, **kw):
    return daw(root, "split", TICKET, "--from", write_plan(root, plan), *more, **kw)


def tickets():
    """`daw_tickets`, with the record by part in it: without it a failed
    assertion that says so."""
    import daw_tickets
    assert hasattr(daw_tickets, "part_of"), "daw_tickets reads no record by part"
    return daw_tickets


def loaded(root, ticket=TICKET):
    dt = tickets()
    dt.fetch(str(root))
    return dt.load(str(root), ticket)


def born(clone):
    """FEAT-009's record with its birth row, as `daw new` writes it."""
    record(clone, TICKET, parts=[("shop", "active")])


@pytest.fixture()
def shop(tmp_path, env):
    """A repository with FEAT-009 born in its registry and its change, of 11
    criteria, in the checkout."""
    clone = repo(tmp_path, "shop")
    born(clone)
    write(clone, {"%s/%s" % (CHANGE, path): text for path, text in change_files(11).items()})
    return clone


# ── C1: the approved split is a record by part ───────────────────────────────

SPLIT_RECORD = """# FEAT-009: the ticket FEAT-009

- Tier: FEATURE
- Created by: Tess T <tess@example.test>
- Created: 2026-01-01T00:00:00Z
- Criteria: 11
- Split: approved: 11 criteria, over the 7 of a ticket

| Part | Repo | Ticket | Criteria | Depends on | Status |
|------|------|--------|----------|------------|--------|
| a | acme/shop | FEAT-009a | AC-01, AC-02, AC-03, AC-04 | - | active |
| b | acme/shop | FEAT-009b | AC-05, AC-06, AC-07, AC-08 | a | pending |
| c | acme/shop | FEAT-009c | AC-09, AC-10, AC-11 | a | pending |

## Contracts

| Contract | Shape | Owner | Test | Used by |
|----------|-------|-------|------|---------|
| catalog api | GET /catalog -> [{id, name}] | a | tests/test_catalog.py::test_shape | b, c |"""


def test_c1_eleven_criteria_in_one_repository_become_parts_each_with_its_ticket(shop):
    before = registry_tip(shop)
    r = split(shop, plan_of_eleven())
    assert r.returncode == 0, r.stderr
    assert registry_text(shop, TICKET) == SPLIT_RECORD

    rec = loaded(shop)
    assert [(p["part"], p["repo"], p["ticket"]) for p in rec["parts"]] == [
        ("a", HERE, "FEAT-009a"), ("b", HERE, "FEAT-009b"), ("c", HERE, "FEAT-009c")]
    # Each criterion in exactly one part, with the parent's number.
    assert sorted(c for p in rec["parts"] for c in p["criteria"]) == ac(*range(1, 12))
    assert [p["depends"] for p in rec["parts"]] == [[], ["a"], ["a"]]
    assert [p["status"] for p in rec["parts"]] == ["active", "pending", "pending"]
    assert rec["criteria"] == 11

    # One commit, over the tip, with the record and the PRD's copy, and no more.
    origin = git(shop, "config", "remote.origin.url")
    assert git(origin, "rev-list", "%s..daw/tickets" % before).count("\n") == 0
    assert git(origin, "diff", "--name-only", before, "daw/tickets").splitlines() == [
        "daw/tickets/%s.md" % TICKET, COPY]


def test_c1_check_prints_the_split_and_writes_nothing(shop):
    before = registry_tip(shop)
    plan = plan_of_eleven()
    plan["parts"][1]["reason"] = "the orders and the catalog page ship together"
    r = split(shop, plan, "--check")
    assert r.returncode == 0, r.stderr
    assert registry_tip(shop) == before
    for said in ("11 criteria in 3 parts", "FEAT-009a", "acme/shop", "4 criteria: AC-01, AC-02",
                 "3 criteria: AC-09, AC-10, AC-11", "depends on: a", "ships: what c ships",
                 "catalog api", "owner a, used by b, c", "GET /catalog -> [{id, name}]",
                 "tests/test_catalog.py::test_shape",
                 "b: the orders and the catalog page ship together",
                 "over the 7 of a ticket", "nothing was written"):
        assert said in r.stdout, "%r is not in:\n%s" % (said, r.stdout)
    # What is written shows the same split.
    done = split(shop, plan)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[:-1] == r.stdout.splitlines()[:-1]


def test_c1_the_first_part_that_waits_on_none_is_active(shop):
    plan = plan_of_eleven()
    plan["parts"][0]["depends"], plan["parts"][1]["depends"] = ["b"], []
    assert split(shop, plan).returncode == 0
    assert [p["status"] for p in loaded(shop)["parts"]] == ["pending", "active", "pending"]


def test_c1_the_copy_is_the_change_as_it_is_and_notes_reads_each_part_from_it(shop):
    assert split(shop, plan_of_eleven()).returncode == 0
    origin = git(shop, "config", "remote.origin.url")
    copy = git(origin, "show", "daw/tickets:" + COPY)
    for path, text in change_files(11).items():
        assert "<!-- %s/%s -->\n\n%s" % (CHANGE, path, text.strip()) in copy

    # From another clone, where the change is not.
    other = os.path.join(os.path.dirname(str(shop)), "other")
    git(shop, "clone", "-q", "-b", "main", origin, other)
    r = daw(other, "notes", "FEAT-009c")
    assert r.returncode == 0, r.stderr
    assert "| c | acme/shop | FEAT-009c | AC-09, AC-10, AC-11 | a | pending |" in r.stdout
    assert "| catalog api | GET /catalog -> [{id, name}] | a |" in r.stdout
    for n in (9, 10, 11):
        assert "#### Scenario: AC-%02d case %d" % (n, n) in r.stdout
        assert "- **THEN** the shop answers %d\n" % n in r.stdout
    assert "AC-08" not in r.stdout and "case 1\n" not in r.stdout
    # The parent's notes are its own, as before.
    r = daw(other, "notes", TICKET)
    assert r.returncode == 1 and "FEAT-009 has no notes" in r.stdout
    # A part shows only the contracts it owns or uses.
    plan_b = daw(other, "notes", "FEAT-009a")
    assert "| catalog api |" in plan_b.stdout


def test_c1_notes_of_a_part_leaves_out_the_contracts_of_others(shop):
    plan = plan_of_eleven()
    plan["parts"][2]["uses"] = []
    assert split(shop, plan).returncode == 0
    r = daw(shop, "notes", "FEAT-009c")
    assert r.returncode == 0 and "catalog api" not in r.stdout, r.stdout


@pytest.mark.parametrize("ticket,said", [("FEAT-009z", "no part"), ("FEAT-010a", "no part")])
def test_c1_notes_of_what_is_no_part_is_refused(shop, ticket, said):
    assert split(shop, plan_of_eleven()).returncode == 0
    r = daw(shop, "notes", ticket)
    assert r.returncode == 2 and ticket in r.stderr and said in r.stderr, r.stderr


def test_c1_notes_says_when_the_copy_lacks_a_criterion_of_the_part(shop):
    assert split(shop, plan_of_eleven()).returncode == 0
    dt = tickets()
    remote, ref = dt.registry(str(shop))
    tip = dt.fetch(str(shop), remote, ref)
    copy = git(shop, "show", "%s:%s" % (ref, COPY)).replace("Scenario: AC-09", "Scenario: gone")
    assert dt._push(str(shop), remote, dt._commit(str(shop), tip, {COPY: copy}, "by hand")) is None
    r = daw(shop, "notes", "FEAT-009c")
    assert r.returncode == 2 and "AC-09" in r.stderr and COPY in r.stderr, r.stderr


PRD = """# PRD: Catalog

## Functional requirements

- FR-01: the shop SHALL list the catalog.

## Acceptance criteria

- **AC-01** (FR-01): WHEN the person opens the catalog, THEN it lists
  every product, each with:
  - its name
  - its price
- AC-02 (FR-01): WHEN the catalog is empty, THEN it says so.

## Out of scope

- the cart
"""


def test_c1_a_prd_in_one_file_is_copied_as_it_is(tmp_path, env):
    clone = repo(tmp_path, "shop")
    born(clone)
    write(clone, {"docs/daw/prd/prd-%s.md" % TICKET: PRD})
    plan = {"why": "two ships", "contracts": [],
            "parts": [part("a", ac(1)), part("b", ac(2), ["a"])]}
    r = split(clone, plan)
    assert r.returncode == 0, r.stderr
    origin = git(clone, "config", "remote.origin.url")
    assert git(origin, "show", "daw/tickets:" + COPY) == PRD.strip()
    r = daw(clone, "notes", "FEAT-009a")
    assert "- **AC-01** (FR-01): WHEN the person opens the catalog, THEN it lists\n" \
           "  every product, each with:\n  - its name\n  - its price\n" in r.stdout
    assert "AC-02" not in r.stdout and "the cart" not in r.stdout


def test_c1_a_record_by_part_reads_and_writes_the_same_text():
    dt = tickets()
    text = SPLIT_RECORD.replace("| a | acme/shop |", "| a | org/project/api |") + (
        "\n\n## Reasons\n\n| About | Reason | By |\n|-------|--------|----|\n"
        "| b | it ships whole or not at all | Tess T <tess@example.test> |\n")
    rec = dt.parse(text, "r.md")
    assert dt.by_part(rec) and dt.is_split(rec)
    assert rec["contracts"] == [{"name": "catalog api", "shape": "GET /catalog -> [{id, name}]",
                                 "owner": "a", "test": "tests/test_catalog.py::test_shape",
                                 "used": ["b", "c"]}]
    assert rec["reasons"] == [{"about": "b", "reason": "it ships whole or not at all",
                               "by": "Tess T <tess@example.test>"}]
    assert dt.render(rec, "r.md") == text
    # One part parked: the column is there while it is.
    rec["parts"][1]["parked"] = "question"
    parked = dt.render(rec, "r.md")
    assert "| Depends on | Status | Parked |" in parked
    assert "| b | acme/shop | FEAT-009b | AC-05, AC-06, AC-07, AC-08 | a | pending | " \
           "parked: question |" in parked
    assert dt.parse(parked, "r.md") == rec


def test_c1_every_other_write_keeps_the_contracts_and_the_reasons(shop):
    record(shop, "FEAT-001")
    plan = plan_of_eleven()
    plan["parts"][0]["reason"] = "the api and its page"
    assert split(shop, plan).returncode == 0
    reasons = "| a | the api and its page | Tess T <tess@example.test> |"
    written = registry_text(shop, TICKET)
    assert reasons in written

    assert daw(shop, "block", TICKET, "--by", "FEAT-001").returncode == 0
    assert daw(shop, "part", TICKET, "b", "--status", "active").returncode == 0
    now = registry_text(shop, TICKET)
    assert now == written.replace("| a | pending |\n| c", "| a | active |\n| c").replace(
        "- Criteria:", "- Blocked by: FEAT-001\n- Criteria:")


def test_c1_part_of_is_the_record_and_the_row_of_a_parts_ticket(shop):
    dt = tickets()
    assert split(shop, plan_of_eleven()).returncode == 0
    dt.fetch(str(shop))
    rec, row = dt.part_of(str(shop), "FEAT-009b")
    assert rec["id"] == TICKET and row["part"] == "b" and row["criteria"] == ac(5, 6, 7, 8)
    for ticket in (TICKET, "FEAT-009z", "FEAT-001a", "FEAT-009ab", "PROJ-1a", "", None):
        assert dt.part_of(str(shop), ticket) is None, ticket
    raw(shop, TICKET, "# FEAT-009: broken\n\nnot a header\n")
    with pytest.raises(dt.Invalid):
        dt.part_of(str(shop), "FEAT-009b")


def test_c1_part_of_raises_when_the_registry_cannot_be_named(tmp_path, env):
    """A family member with no clone of its workspace has nowhere to ask, and
    that is not `no part`."""
    dt = tickets()
    clone = repo(tmp_path, "api")
    (clone / "AGENTS.md").write_text(
        "# api\n\n## Repo family\n\n| Field | Value |\n|---|---|\n| Workspace | acme/ws |\n")
    git(clone, "add", "AGENTS.md")
    git(clone, "commit", "-q", "-m", "docs: family")
    with pytest.raises(dt.Failed):
        dt.part_of(str(clone), "FEAT-009b")


# ── `daw part` by letter ─────────────────────────────────────────────────────

ASKED = "pr list --repo acme/shop"


def merged(*heads):
    return json.dumps([{"number": 40 + n, "headRefName": h, "state": "MERGED"}
                       for n, h in enumerate(heads)])


def test_c1_daw_part_moves_one_letter_and_done_needs_its_own_merge(shop, tmp_path, monkeypatch):
    assert split(shop, plan_of_eleven()).returncode == 0
    cli = FakeCLI(tmp_path, monkeypatch)
    # The parent's merge, and another part's, are not this part's.
    cli.add("gh", {ASKED: {"out": merged("feat/FEAT-009-x", "feat/FEAT-009b-y")}})
    r = daw(shop, "part", TICKET, "a", "--status", "done")
    assert r.returncode == 2 and "no merged pull request names FEAT-009a in acme/shop" in r.stderr
    assert [p["status"] for p in loaded(shop)["parts"]] == ["active", "pending", "pending"]

    cli.add("gh", {ASKED: {"out": merged("feat/FEAT-009a-x")}})
    r = daw(shop, "part", TICKET, "a", "--status", "done")
    assert r.returncode == 0 and "#40" in r.stdout, r.stderr
    assert daw(shop, "part", TICKET, "b", "--status", "active").returncode == 0
    assert [p["status"] for p in loaded(shop)["parts"]] == ["done", "active", "pending"]
    r = daw(shop, "part", TICKET, "a", "--status", "active")
    assert r.returncode == 2 and "does not go back" in r.stderr


# ── How the split was approved, and the ceiling ──────────────────────────────

def how(root):
    return re.search(r"^- Split: (.*)$", registry_text(root, TICKET), re.M).group(1)


def test_c1_the_split_says_autopilot_when_the_ticket_is_in_it(shop):
    text = registry_text(shop, TICKET)
    raw(shop, TICKET, text.replace("\n\n| Repo", "\n- Autonomy: autopilot\n\n| Repo") + "\n")
    assert split(shop, plan_of_eleven()).returncode == 0
    assert how(shop) == "autopilot: 11 criteria, over the 7 of a ticket"


@pytest.mark.parametrize("ticket,autonomy,said", [
    (TICKET, "autopilot", "autopilot"), (TICKET, "minimal", "autopilot"),
    (TICKET, "step-by-step", "approved"), ("FEAT-001", "autopilot", "approved")])
def test_c1_the_split_reads_the_autonomy_of_its_own_tickets_state(shop, ticket, autonomy, said):
    write(shop, {".daw-state.json": json.dumps(
        {"phase": "DEFINE", "tier": "FEATURE", "ticket": ticket, "autonomy": autonomy,
         "history": []})})
    r = split(shop, plan_of_eleven())
    assert r.returncode == 0, r.stderr
    assert how(shop).startswith(said + ": ")


def test_c1_a_state_that_cannot_be_read_stops_the_split(shop):
    write(shop, {".daw-state.json": "{"})
    before = registry_tip(shop)
    r = split(shop, plan_of_eleven())
    assert r.returncode == 2 and ".daw-state.json" in r.stderr, r.stderr
    assert registry_tip(shop) == before


def test_c1_a_run_says_headless_and_splits_only_its_own_ticket(shop):
    before = registry_tip(shop)
    r = split(shop, plan_of_eleven(), env={"DAW_RUN_TICKET": "FEAT-001"})
    assert r.returncode == 2 and "FEAT-001" in r.stderr and "its own ticket" in r.stderr
    r = split(shop, plan_of_eleven(), env={"DAW_RUN_TICKET": TICKET, "DAW_RUN_BLOCK": "1"})
    assert r.returncode == 2 and "block" in r.stderr
    assert registry_tip(shop) == before
    r = split(shop, plan_of_eleven(), env={"DAW_RUN_TICKET": TICKET})
    assert r.returncode == 0, r.stderr
    assert how(shop).startswith("headless: ")


def test_c1_a_part_over_the_ceiling_is_written_with_its_reason(shop):
    plan = plan_of_eleven()
    plan["parts"] = [part("a", ac(*range(1, 9)), reason="the eight are one screen"),
                     part("b", ac(9, 10, 11), ["a"], ["catalog api"])]
    r = split(shop, plan)
    assert r.returncode == 0, r.stderr
    assert loaded(shop)["reasons"] == [{"about": "a", "reason": "the eight are one screen",
                                        "by": "Tess T <tess@example.test>"}]


def test_c1_a_push_that_loses_its_race_is_written_again_with_the_copy(shop, monkeypatch):
    dt = tickets()
    import daw_split
    real, moved = dt._push, []

    def push(root, remote, sha):
        if not moved:
            moved.append(sha)
            record(shop, "FEAT-001")
        return real(root, remote, sha)

    monkeypatch.setattr(dt, "_push", push)
    monkeypatch.chdir(shop)
    daw_split.split(str(shop), TICKET, write_plan(shop, plan_of_eleven()))
    origin = git(shop, "config", "remote.origin.url")
    names = git(origin, "ls-tree", "-r", "--name-only", "daw/tickets").splitlines()
    assert COPY in names and "daw/tickets/FEAT-001.md" in names
    assert registry_text(shop, TICKET) == SPLIT_RECORD


@pytest.mark.parametrize("scenario,passes", [("AC-01 case 1", True), ("case 1", False)])
def test_c1_define_takes_no_criterion_without_its_number(tmp_path, env, scenario, passes):
    """What the split rests on: every criterion DEFINE approves has its AC-<n>,
    so a part can take it by that number."""
    clone = repo(tmp_path, "shop")
    files = change_files(2, 1)
    files["specs/catalog/spec.md"] = files["specs/catalog/spec.md"].replace(
        "AC-01 case 1", scenario)
    write(clone, {"%s/%s" % (CHANGE, path): text for path, text in files.items()})
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate_prd.py"),
                        os.path.join(str(clone), CHANGE), "--tier", "FEATURE", "--check"],
                       capture_output=True, text=True, cwd=str(clone))
    row = [ln for ln in r.stdout.splitlines() if "F-PRD-05" in ln]
    assert row and ("no AC-NN id" not in row[0]) == passes, r.stdout
