"""#156 (P1, #265; P2, #266): a ticket is split by part, and each part is worked.

`daw split <ID> --from plan.json` writes a record whose rows are parts, each a
ticket of its own (`FEAT-009a`) with its criteria, what the parts share and
the reasons, and copies the PRD beside it, in one commit on the registry
branch. A part is then worked as a ticket: it leaves CLASSIFY, waits on the
merge of each part it depends on, and is listed, parked and verified by its own
ID. Every test runs on local bare repositories and the fake `gh` of
`fakecli.py`, with no model and no network.
"""
import importlib.util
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


FLOW = {"part": "c", "test": "tests/test_shop.py::test_buy"}


def plan_of_eleven():
    return {"why": "11 criteria, over the 7 of a ticket", "flow": dict(FLOW),
            "parts": [part("a", ac(1, 2, 3, 4)),
                      part("b", ac(5, 6, 7, 8), ["a"], ["catalog api"]),
                      part("c", ac(9, 10, 11), ["a", "b"], ["catalog api"])],
            "contracts": [dict(CONTRACT)]}


def write_plan(root, plan):
    write(root, {".daw-work/plan.json": plan if isinstance(plan, str) else json.dumps(plan)})
    return ".daw-work/plan.json"


def daw(root, *args):
    return subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True,
                          cwd=str(root))


def split(root, plan, *more):
    return daw(root, "split", TICKET, "--from", write_plan(root, plan), *more)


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

# One from before #282, whose `b` and `c` are ready at once and that names no test of the whole flow.
SPLIT_RECORD = """# FEAT-009: the ticket FEAT-009

- Tier: FEAT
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
# What `plan_of_eleven` is written as.
OF_ELEVEN = SPLIT_RECORD.replace("of a ticket\n", "of a ticket\n- Flow: c: %s\n" % FLOW["test"]).replace(
    "AC-11 | a |", "AC-11 | a, b |")


def test_c1_eleven_criteria_in_one_repository_become_parts_each_with_its_ticket(shop):
    before = registry_tip(shop)
    r = split(shop, plan_of_eleven())
    assert r.returncode == 0, r.stderr
    assert registry_text(shop, TICKET) == OF_ELEVEN

    rec = loaded(shop)
    assert [(p["part"], p["repo"], p["ticket"]) for p in rec["parts"]] == [
        ("a", HERE, "FEAT-009a"), ("b", HERE, "FEAT-009b"), ("c", HERE, "FEAT-009c")]
    # Each criterion in exactly one part, with the parent's number.
    assert sorted(c for p in rec["parts"] for c in p["criteria"]) == ac(*range(1, 12))
    assert [p["depends"] for p in rec["parts"]] == [[], ["a"], ["a", "b"]]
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
    assert "| c | acme/shop | FEAT-009c | AC-09, AC-10, AC-11 | a, b | pending |" in r.stdout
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


def test_281_c2_notes_of_a_part_say_the_reasons_about_it_and_of_no_other(shop):
    plan = plan_of_eleven()
    plan["parts"][0]["reason"], plan["parts"][1]["reason"] = "it ships together", "it is one page"
    assert split(shop, plan).returncode == 0
    r = daw(shop, "notes", "FEAT-009a")
    assert r.returncode == 0, r.stderr
    assert "\n## Reasons\n\n| About | Reason | By |\n" in r.stdout
    assert "| a | it ships together | " in r.stdout and "it is one page" not in r.stdout
    # A part with none has no such table.
    r = daw(shop, "notes", "FEAT-009c")
    assert r.returncode == 0 and "## Reasons" not in r.stdout, r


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


def test_c1_what_the_copy_holds_cannot_drive_the_terminal(shop):
    """Another clone pushed the copy: what it prints is text and no more."""
    path = "%s/specs/catalog/spec.md" % CHANGE
    text = change_files(11)["specs/catalog/spec.md"]
    write(shop, {path: text.replace("the shop answers 1\n", "the shop answers \x1b[2J1\n")})
    assert split(shop, plan_of_eleven()).returncode == 0
    r = daw(shop, "notes", "FEAT-009a")
    assert r.returncode == 0 and "\x1b" not in r.stdout
    assert "- **THEN** the shop answers ?[2J1\n" in r.stdout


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
    plan = {"why": "two ships", "contracts": [], "flow": dict(FLOW, part="b"),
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
    assert reasons in written and "\n| catalog api | GET /catalog" in written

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


@pytest.mark.parametrize("kind, ticket", [("FEAT", "FEAT-012"), ("BUG", "FIX-012"),
                                          ("DOC", "DOC-012"), ("TASK", "TASK-012")])
def test_c1_a_ticket_of_each_type_is_split_and_its_parts_are_found(shop, kind, ticket):
    """#259's types: each has its own prefix, and a part has its letter under it."""
    dt = tickets()
    raw(shop, ticket, dt.render({
        "id": ticket, "title": "one of its type", "tier": kind,
        "created-by": "Tess T <tess@example.test>", "created": "2026-01-01T00:00:00Z",
        "parts": [{"repo": "shop", "depends": [], "status": "active"}]}))
    write(shop, {"openspec/changes/%s-more/%s" % (ticket.lower(), path): text
                 for path, text in change_files(11).items()})
    r = daw(shop, "split", ticket, "--from", write_plan(shop, plan_of_eleven()))
    assert r.returncode == 0, r.stderr
    dt.fetch(str(shop))
    rec, row = dt.part_of(str(shop), ticket + "b")
    assert rec["id"] == ticket and row["ticket"] == ticket + "b"
    notes = daw(shop, "notes", ticket + "b")
    assert notes.returncode == 0 and "AC-05 case 5" in notes.stdout, notes.stderr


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
        {"phase": "DEFINE", "tier": "FEAT", "ticket": ticket, "autonomy": autonomy,
         "history": []})})
    r = split(shop, plan_of_eleven())
    assert r.returncode == 0, r.stderr
    assert how(shop).startswith(said + ": ")


@pytest.mark.parametrize("path,text", [(".daw-state.json", "{"),
                                       (".daw-sessions/classify.json", '{"phase": "NOWHERE"}')])
def test_c1_a_state_that_cannot_be_read_stops_the_split(shop, path, text):
    write(shop, {path: text})
    before = registry_tip(shop)
    r = split(shop, plan_of_eleven())
    assert r.returncode == 2 and path in r.stderr, r.stderr
    assert registry_tip(shop) == before


def test_c1_a_run_says_headless_and_splits_only_its_own_ticket(shop, monkeypatch):
    before = registry_tip(shop)
    monkeypatch.setenv("DAW_RUN_TICKET", "FEAT-001")
    r = split(shop, plan_of_eleven())
    assert r.returncode == 2 and "FEAT-001" in r.stderr and "its own ticket" in r.stderr
    monkeypatch.setenv("DAW_RUN_TICKET", TICKET)
    monkeypatch.setenv("DAW_RUN_BLOCK", "1")
    r = split(shop, plan_of_eleven())
    assert r.returncode == 2 and "block" in r.stderr
    assert registry_tip(shop) == before
    monkeypatch.delenv("DAW_RUN_BLOCK")
    r = split(shop, plan_of_eleven())
    assert r.returncode == 0, r.stderr
    assert how(shop).startswith("headless: ")


def test_c1_a_part_over_the_ceiling_is_written_with_its_reason(shop):
    plan = plan_of_eleven()
    plan["parts"] = [part("a", ac(*range(1, 9)), reason="the eight are one screen"),
                     part("b", ac(9, 10, 11), ["a"], ["catalog api"])]
    plan["flow"]["part"] = "b"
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
    assert registry_text(shop, TICKET) == OF_ELEVEN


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
                        os.path.join(str(clone), CHANGE), "--tier", "FEAT", "--check"],
                       capture_output=True, text=True, cwd=str(clone))
    row = [ln for ln in r.stdout.splitlines() if "F-PRD-05" in ln]
    assert row and ("no AC-NN id" not in row[0]) == passes, r.stdout


# ── C2: a faulty split is refused naming the fault, and nothing is pushed ────

def faulty(**change):
    """The plan of eleven with one thing wrong: `a`, `b` and `c` change those
    parts, `contract` the contract, and anything else the plan's own keys."""
    plan = plan_of_eleven()
    for key, value in change.items():
        if key in ("a", "b", "c"):
            plan["parts"]["abc".index(key)].update(value)
        elif key == "contract":
            plan["contracts"][0].update(value)
        else:
            plan[key] = value
    return plan


def without(plan, *path):
    """`plan` with the key at `path` taken out."""
    at = plan
    for key in path[:-1]:
        at = at[key]
    del at[path[-1]]
    return plan


FAULTS = {
    "a criterion left out": (faulty(c={"criteria": ac(9, 10)}), "AC-11 is in no part"),
    "a criterion in two parts": (faulty(b={"criteria": ac(4, 5, 6, 7, 8)}),
                                 "`AC-04` is in the part `a` and in the part `b`"),
    "a criterion twice in one part": (faulty(c={"criteria": ac(9, 10, 11, 11)}),
                                      "`AC-11` is in the part `c` and in the part `c`"),
    "a criterion the PRD does not have": (faulty(c={"criteria": ac(9, 10, 11, 12)}),
                                          "AC-12, which the PRD does not have"),
    "a part with no criterion": (
        faulty(parts=plan_of_eleven()["parts"] + [part("d", [], ["c"])], flow=dict(FLOW, part="d")),
        "the part `d` takes no criterion"),
    "a cycle": (faulty(a={"depends": ["b"]}), "the dependencies are a cycle, `a -> b -> a`"),
    "a part that waits on itself": (faulty(a={"depends": ["a"]}), "`a` depends on `a`"),
    "a missing part": (faulty(b={"depends": ["d"]}), "`b` depends on `d`"),
    "a single part": (faulty(parts=[part("a", ac(*range(1, 12)), reason="whole")]),
                      "a split has two parts or more, and this one has 1"),
    "no part": (faulty(parts=[]), "a split has two parts or more, and this one has 0"),
    "a use no contract offers": (faulty(c={"uses": ["orders api"]}),
                                 "the part `c` uses `orders api`, which no contract offers"),
    "a use when there is no contract": (faulty(contracts=[]), "uses `catalog api`"),
    "a contract offered twice": (faulty(contracts=[CONTRACT, CONTRACT]),
                                 "the contract `catalog api` is written twice"),
    "an owner that is no part": (faulty(contract={"owner": "z"}),
                                 "the contract `catalog api` is owned by `z`"),
    "a contract's test that names none": (faulty(contract={"test": "tests/test_catalog.py"}),
                                          "`tests/test_catalog.py` is not `path::name`"),
    "letters out of order": (faulty(b={"part": "c"}, c={"part": "b"}),
                             "the parts are `a`, `b`, `c`, in that order, and not `a`, `c`, `b`"),
    "a letter twice": (faulty(c={"part": "b"}), "not `a`, `b`, `b`"),
    "a part that is no letter": (faulty(a={"part": "api"}), "not `api`, `b`, `c`"),
    "a repository that is no slug": (faulty(b={"repo": "shop"}), "`shop` is not a repository slug"),
    "a part over the ceiling with no reason": (
        faulty(parts=[part("a", ac(*range(1, 9))), part("b", ac(9, 10, 11))]),
        "the part `a` takes 8 criteria, over the 7 of `split.criteria`"),
    "a `|` in a text": (faulty(contract={"shape": "a | b"}), "`shape` of contract 1 of the plan has"),
    "a newline in a text": (faulty(why="big\n\n## Reasons"), "`why` of the plan has"),
    "a control character in a text": (faulty(a={"reason": "red\x1b[31m"}),
                                      "`reason` of part 1 of the plan has"),
    "a part that ships nothing": (faulty(b={"ships": " "}), "`ships` of part 2 of the plan is empty"),
    "a split with no why": (faulty(why=""), "`why` of the plan is empty"),
    "a key no plan has": (faulty(approved=True), "the plan has the key `approved`"),
    "a key no part has": (faulty(a={"status": "done"}), "part 1 of the plan has the key `status`"),
    "a plan with no contracts key": (without(plan_of_eleven(), "contracts"),
                                     "the plan has no `contracts`"),
    "a part with no uses key": (without(plan_of_eleven(), "parts", 2, "uses"),
                                "part 3 of the plan has no `uses`"),
    "a text that is a number": (faulty(a={"ships": 7}), "`ships` of part 1 of the plan is not a text"),
    "a list that is a text": (faulty(b={"depends": "a"}), "`depends` of part 2 of the plan is not a list"),
    "a criterion that is a number": (faulty(a={"criteria": [1]}),
                                     "a value of `criteria` of part 1 of the plan is not a text"),
    "a part that is a text": (faulty(parts=["a", "b"]), "part 1 of the plan is not an object"),
    "a plan that is a list": ("[]", "the plan is not an object"),
    "a plan that is not JSON": ("{'why'", "is not JSON"),
    "a plan nested past reading": ("[" * 60000, "is not JSON"),
    "a key written twice": ('{"why": "x", "why": "y"}', "writes the key `why` twice"),
}


@pytest.mark.parametrize("name", sorted(FAULTS))
def test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed(shop, name):
    plan, said = FAULTS[name]
    before = registry_tip(shop)
    for more in ((), ("--check",)):
        r = split(shop, plan, *more)
        assert r.returncode == 2 and said in r.stderr, "%s: %s" % (more, r.stdout + r.stderr)
        assert r.stdout == "" and "Traceback" not in r.stderr
    assert registry_tip(shop) == before


def test_c2_every_fault_of_the_plan_is_named_at_once(shop):
    r = split(shop, faulty(c={"criteria": ac(9, 10), "uses": ["orders api"]}))
    assert r.returncode == 2
    assert "AC-11 is in no part" in r.stderr and "`orders api`, which no contract" in r.stderr


def test_c2_more_parts_than_letters_are_refused(tmp_path, env):
    clone = repo(tmp_path, "shop")
    born(clone)
    write(clone, {"%s/%s" % (CHANGE, path): text for path, text in change_files(27).items()})
    letters = "abcdefghijklmnopqrstuvwxyz{"
    plan = {"why": "many", "contracts": [],
            "parts": [part(letter, ac(n)) for n, letter in enumerate(letters, 1)]}
    r = split(clone, plan)
    assert r.returncode == 2 and "at most 26 parts" in r.stderr, r.stderr


def test_c2_the_ceiling_is_the_organizations(tmp_path, env):
    clone = repo(tmp_path, "shop", config="version: 2\nsplit:\n  criteria: 3\n")
    born(clone)
    write(clone, {"%s/%s" % (CHANGE, path): text for path, text in change_files(11).items()})
    before = registry_tip(clone)
    r = split(clone, plan_of_eleven())
    assert r.returncode == 2 and "the part `a` takes 4 criteria, over the 3 of" in r.stderr
    assert "the part `c`" not in r.stderr and registry_tip(clone) == before


def test_c2_the_old_part_flag_is_refused_naming_from(shop):
    before = registry_tip(shop)
    r = daw(shop, "split", TICKET, "--part", "acme/api", "--part", "acme/web:acme/api")
    assert r.returncode == 2 and "--from" in r.stderr and "--part" in r.stderr
    r = daw(shop, "split", TICKET)
    assert r.returncode == 2 and "--from" in r.stderr
    assert registry_tip(shop) == before


def test_c2_a_split_is_written_once(shop):
    assert split(shop, plan_of_eleven()).returncode == 0
    before = registry_tip(shop)
    for more in ((), ("--check",)):
        r = split(shop, plan_of_eleven(), *more)
        assert r.returncode == 2 and "already split (a, b, c)" in r.stderr, r.stderr
    assert registry_tip(shop) == before


@pytest.mark.parametrize("ticket", ["FEAT-000", "FEAT-009a", "PROJ-9", "../x"])
def test_c2_what_is_no_ticket_is_not_split(shop, ticket):
    r = daw(shop, "split", ticket, "--from", write_plan(shop, plan_of_eleven()))
    assert r.returncode == 2 and "is not a ticket ID" in r.stderr, r.stderr
    for prefix in tickets().PREFIX.values():
        assert prefix + "-" in r.stderr, r.stderr


def test_c2_the_plan_is_a_file_this_checkout_would_publish(shop, tmp_path):
    before = registry_tip(shop)
    text = json.dumps(plan_of_eleven())
    write(shop, {".daw-work/plan.json": text, ".git/plan.json": text, "secret.json": text,
                 ".daw-work/big.json": json.dumps(faulty(why="w" * 70000))})
    with open(os.path.join(str(shop), ".gitignore"), "a") as fh:
        fh.write("secret.json\n")
    (tmp_path / "out.json").write_text(text)
    os.symlink("plan.json", os.path.join(str(shop), ".daw-work", "link.json"))
    for path, said in ((str(tmp_path / "out.json"), "outside this checkout"),
                       (".git/plan.json", ".git directory"), ("secret.json", "ignored by git"),
                       (".daw-work/link.json", "is a symlink"), (".daw-work", "not a regular file"),
                       (".daw-work/none.json", "not a regular file"),
                       (".daw-work/big.json", "is over 65536 bytes")):
        r = daw(shop, "split", TICKET, "--from", path)
        assert r.returncode == 2 and said in r.stderr, "%s: %s" % (path, r.stderr)
    assert registry_tip(shop) == before


def test_c2_a_ticket_with_no_prd_or_no_criterion_is_not_split(tmp_path, env):
    clone = repo(tmp_path, "shop")
    born(clone)
    r = split(clone, plan_of_eleven())
    assert r.returncode == 2 and "FEAT-009 has no PRD in this checkout" in r.stderr, r.stderr
    write(clone, {"docs/daw/prd/prd-%s.md" % TICKET: "# PRD\n\n- FR-01: it SHALL be.\n"})
    r = split(clone, plan_of_eleven())
    assert r.returncode == 2 and "has no acceptance criterion" in r.stderr, r.stderr
    write(clone, {"%s/%s" % (CHANGE, path): text for path, text in change_files(2, 1).items()})
    write(clone, {"openspec/changes/feat-009-other/proposal.md": "## Why\n"})
    os.unlink(os.path.join(str(clone), "docs", "daw", "prd", "prd-%s.md" % TICKET))
    r = split(clone, plan_of_eleven())
    assert r.returncode == 2 and "2 OpenSpec changes" in r.stderr, r.stderr


def test_c2_a_prd_behind_a_symlink_is_not_copied(shop, tmp_path):
    """The copy goes to every clone: what a link points at is never read."""
    before = registry_tip(shop)
    (tmp_path / "private.md").write_text("- AC-01 (FR-01): a key\n- AC-02 (FR-01): another\n")
    spec = os.path.join(str(shop), CHANGE, "specs", "orders", "spec.md")
    os.rename(spec, str(tmp_path / "spec.md"))
    os.symlink(str(tmp_path / "spec.md"), spec)
    r = split(shop, plan_of_eleven())
    assert r.returncode == 2 and "symlink" in r.stderr, r.stderr
    prd = os.path.join(str(shop), "docs", "daw", "prd", "prd-%s.md" % TICKET)
    os.makedirs(os.path.dirname(prd))
    os.symlink(str(tmp_path / "private.md"), prd)
    two = {"why": "x", "contracts": [], "parts": [part("a", ac(1)), part("b", ac(2))]}
    r = split(shop, two)
    assert r.returncode == 2 and "symlink" in r.stderr, r.stderr
    # And a folder on the way to it.
    os.unlink(prd)
    os.rename(os.path.dirname(prd), str(tmp_path / "prds"))
    (tmp_path / "prds" / ("prd-%s.md" % TICKET)).write_text((tmp_path / "private.md").read_text())
    os.symlink(str(tmp_path / "prds"), os.path.dirname(prd))
    r = split(shop, two)
    assert r.returncode == 2 and "symlink" in r.stderr, r.stderr
    assert registry_tip(shop) == before


def test_c2_a_copy_that_would_lose_a_criterion_is_not_written(shop):
    """A file that carries another file's mark would be cut in two: what the
    copy says is compared with what DEFINE reads."""
    path = "%s/specs/orders/spec.md" % CHANGE
    with open(os.path.join(str(shop), path)) as fh:
        text = fh.read()
    write(shop, {path: text.replace("#### Scenario: AC-09", "<!-- %s/proposal.md -->\n"
                                    "#### Scenario: AC-09" % CHANGE)})
    before = registry_tip(shop)
    r = split(shop, plan_of_eleven())
    assert r.returncode == 2 and "only in one of the two: AC-09, AC-10, AC-11" in r.stderr, r.stderr
    assert registry_tip(shop) == before


# The same rules hold for a record somebody pushed by hand: it is read by every
# clone, and a split the reader would refuse is never written.

def by_hand(old, new, count=1):
    assert SPLIT_RECORD.count(old) >= 1, old
    return SPLIT_RECORD.replace(old, new, count) + "\n"


REASON = "\n\n## Reasons\n\n| About | Reason | By |\n|-------|--------|----|\n"
BROKEN = {
    "a criterion in two rows": (by_hand("| AC-05, AC-06", "| AC-04, AC-06"), "r.md:12",
                                "`AC-04` is in the part `a` and in the part `b`"),
    "one that is no criterion": (by_hand("AC-05", "FR-05"), "r.md:12", "`FR-05` is not a criterion"),
    "fewer criteria than the header says": (by_hand("AC-10, ", ""), "r.md", "says 11 criteria"),
    "more criteria than the header says": (by_hand("Criteria: 11", "Criteria: 10"), "r.md",
                                           "says 10 criteria"),
    "no count of criteria": (by_hand("- Criteria: 11\n", ""), "r.md", "has no `Criteria`"),
    "a count that is no number": (by_hand("Criteria: 11", "Criteria: many"), "r.md", "criteria"),
    "no word on how it was split": (by_hand("- Split: approved: 11 criteria, over the 7 of a ticket\n",
                                            ""), "r.md", "has no `Split`"),
    "another word on how it was split": (by_hand("Split: approved", "Split: waved through"), "r.md",
                                         "`approved`, `autopilot` or `headless`"),
    "a ticket that is another part's": (by_hand("FEAT-009b", "FEAT-009c"), "r.md:12", "FEAT-009b"),
    "a letter in capitals": (by_hand("| b | acme", "| B | acme"), "r.md:12", "one lowercase letter"),
    "a letter twice": (by_hand("| b | acme/shop | FEAT-009b", "| a | acme/shop | FEAT-009a"),
                       "r.md:12", "has two rows"),
    "a repository that is no slug": (by_hand("| b | acme/shop", "| b | shop"), "r.md:12", "`shop`"),
    "a status nobody knows": (by_hand("| a | pending", "| a | merged"), "r.md:12", "`merged`"),
    "a cycle": (by_hand("AC-04 | - |", "AC-04 | c |"), "r.md:13", "cycle"),
    "a part with no criterion": (by_hand("AC-09, AC-10, AC-11", "-"), "r.md:13",
                                 "the part `c` takes no criterion"),
    "an owner that is no part": (by_hand("| a | tests/", "| z | tests/"), "r.md:19", "owned by `z`"),
    "an owner that was dropped": (by_hand("| - | active |", "| - | dropped: no time |"), "r.md:19",
                                  "owned by `a`, which was dropped"),
    "a use by no part": (by_hand("| b, c |", "| b, z |"), "r.md:19", "used by `z`"),
    "a test that names none": (by_hand("py::test_shape", "py"), "r.md:19", "`path::name`"),
    "a contract with an empty cell": (by_hand("| GET /catalog -> [{id, name}] |", "| |"), "r.md:19",
                                      "is empty"),
    "a contract twice": (by_hand("test_shape | b, c |", "test_shape | b, c |\n"
                                 "| catalog api | x | a | t::n | - |"), "r.md:20", "written twice"),
    "a criterion dropped and taken": (SPLIT_RECORD + REASON + "| AC-09 | no use | T <t@t> |\n",
                                      "r.md:25", "`AC-09` is dropped"),
    "a reason about nothing here": (SPLIT_RECORD + REASON + "| d | why | T <t@t> |\n", "r.md:25",
                                    "`d`"),
    "a reason with no reason": (SPLIT_RECORD + REASON + "| b | | T <t@t> |\n", "r.md:25", "is empty"),
    "the tables the other way round": (
        SPLIT_RECORD.split("\n\n## Contracts")[0] + REASON + "| b | why | T <t@t> |\n\n## Contracts"
        + SPLIT_RECORD.split("\n\n## Contracts")[1] + "\n", "r.md:21", "in that order"),
    "text after its tables": (SPLIT_RECORD + "\n\nAnd more.\n", "r.md:21", "ends with"),
    "a row short of a cell": (by_hand("| a | pending |\n| c", "| a |\n| c"), "r.md:12", "a row"),
    "a table with no separator": (by_hand("|------|------|--------|----------|------------|--------|\n",
                                          ""), "r.md:10", "separator"),
    "a parked cell that is no reason": (
        by_hand("| Status |", "| Status | Parked |").replace("|--------|\n| a", "|--------|---|\n| a")
        .replace("| active |", "| active | a while |").replace("| pending |", "| pending | |"),
        "r.md:11", "Parked"),
}


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line(name):
    text, at, said = BROKEN[name]
    dt = tickets()
    with pytest.raises(dt.Invalid) as why:
        dt.parse(text, "r.md")
    assert str(why.value).startswith(at + ":") and said in str(why.value), why.value


def test_c2_a_dropped_part_gives_its_criteria_away_and_a_dropped_criterion_has_its_reason():
    """What a drop writes: the count still adds up, so nothing of the
    PRD is lost in silence."""
    dt = tickets()
    text = by_hand("| c | acme/shop | FEAT-009c | AC-09, AC-10, AC-11 | a | pending |",
                   "| c | acme/shop | FEAT-009c | - | a | dropped: no time |").replace(
        "AC-07, AC-08", "AC-07, AC-08, AC-09, AC-10") + REASON[1:] + (
        "| AC-11 | nobody asked for it | T <t@t> |\n| catalog api | it lists ids too | T <t@t> |\n")
    rec = dt.parse(text, "r.md")
    assert rec["parts"][2]["criteria"] == [] and dt.render(rec, "r.md") == text


@pytest.mark.parametrize("change,said", [
    ({"criteria": 12}, "says 12 criteria"), ({"split": "waved: x"}, "`approved`"),
    ({"contracts": [{"name": "a|b", "shape": "s", "owner": "a", "test": "t::n", "used": []}]}, "`|`"),
    ({"reasons": [{"about": "b", "reason": "x\n## Contracts", "by": "T"}]}, "newline")])
def test_c2_nothing_writes_a_record_by_part_that_breaks_a_rule(change, said):
    dt = tickets()
    rec = dt.parse(SPLIT_RECORD + "\n", "r.md")
    with pytest.raises(dt.Invalid) as why:
        dt.render(dict(rec, **change), "r.md")
    assert said in str(why.value), why.value


@pytest.mark.parametrize("change", [{"criteria": 1}, {"split": "approved: x"},
                                    {"contracts": [dict(CONTRACT, used=[])]},
                                    {"reasons": [{"about": "a", "reason": "x", "by": "T"}]}])
def test_c2_a_record_by_repository_takes_nothing_of_one_by_part(change):
    dt = tickets()
    rec = {"id": TICKET, "title": "t", "tier": "FEAT", "created-by": "T <t@t>",
           "created": "2026-01-01T00:00:00Z",
           "parts": [{"repo": HERE, "depends": [], "status": "active"}]}
    text = dt.render(rec, "r.md")
    with pytest.raises(dt.Invalid) as why:
        dt.render(dict(rec, **change), "r.md")
    assert "only a record by part" in str(why.value)
    for key, label in (("criteria", "Criteria"), ("split", "Split")):
        if key in change:
            with pytest.raises(dt.Invalid) as why:
                dt.parse(text.replace("\n\n| Repo", "\n- %s: %s\n\n| Repo" % (label, change[key])),
                         "r.md")
            assert "only a record by part" in str(why.value)


@pytest.mark.parametrize("name", [HERE, "d", "FEAT-009b"])
def test_c2_daw_part_names_the_letters_when_it_is_given_another_name(shop, name):
    assert split(shop, plan_of_eleven()).returncode == 0
    before = registry_tip(shop)
    r = daw(shop, "part", TICKET, name, "--status", "active")
    assert r.returncode == 2 and "`%s`" % name in r.stderr and "a, b, c" in r.stderr, r.stderr
    assert registry_tip(shop) == before


# ── C7: what was written before is read as before ────────────────────────────

BY_REPOSITORY = """# FEAT-009: split across repositories

- Tier: FEAT
- Created by: t <t@t>
- Created: 2026-01-01T00:00:00Z
- Blocked by: FEAT-001

| Repo | Depends on | Status |
|------|------------|--------|
| acme/shop | - | active |
| acme/web | acme/shop | pending |
"""
ONE_PARKED = BY_REPOSITORY.replace("| Status |\n", "| Status | Parked |\n").replace(
    "|--------|\n", "|--------|--------|\n").replace(
    "| active |", "| active | parked: question |").replace("| pending |", "| pending |  |")


def family_next(root, ticket=TICKET):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "family_next.py"), "--ticket",
                           ticket, "--root", str(root)], capture_output=True, text=True)


def listed(root, ticket):
    r = daw(root, "list", "--json")
    assert r.returncode == 0, r.stderr
    return [row for row in json.loads(r.stdout) if row["id"] == ticket]


def judge():
    """`validate-transition.py`, the hooks' judge."""
    spec = importlib.util.spec_from_file_location(
        "vt_split_parts", os.path.join(SCRIPTS, "validate-transition.py"))
    vt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vt)
    return vt


def family_checks(root, ticket):
    """What `V6-family` of `daw verify` says of `ticket`, as (verdict, reason)."""
    import daw_verify
    run = daw_verify.Run(False)
    daw_verify._check_family(run, str(root), ticket)
    return [(c["verdict"], c["reason"]) for c in run.checks]


@pytest.mark.parametrize("text", [BY_REPOSITORY, ONE_PARKED])
def test_c7_a_record_of_107_is_the_same_text_after_a_read_and_a_write(text):
    import daw_tickets as dt
    rec = dt.parse(text, "r.md")
    assert sorted(rec) == ["blocked-by", "created", "created-by", "id", "parts", "tier", "title"]
    assert [sorted(set(p) - {"parked"}) for p in rec["parts"]] == [["depends", "repo", "status"]] * 2
    assert dt.render(rec, "r.md") == text and dt.is_split(rec)
    assert hasattr(dt, "by_part") and not dt.by_part(rec), "a record of #107 is not one by part"


def test_c7_every_reader_of_a_record_of_107_answers_as_before(shop, tmp_path, monkeypatch):
    raw(shop, TICKET, BY_REPOSITORY.replace("- Blocked by: FEAT-001\n", ""))
    record(shop, "FEAT-002", by=[TICKET])
    cli = FakeCLI(tmp_path, monkeypatch)
    cli.add("gh", {"pr list --repo acme/shop": {"out": merged("feat/FEAT-009-x")},
                   "pr list --repo acme/web": {"out": "[]"}})
    r = daw(shop, "part", TICKET, HERE, "--status", "done")
    assert r.returncode == 0, r.stderr
    assert daw(shop, "part", TICKET, "acme/web", "--status", "dropped: no time").returncode == 0
    assert daw(shop, "part", TICKET, "acme/web", "--status", "pending").returncode == 0
    r = family_next(shop)
    assert r.returncode == 0 and "NEXT: `acme/web`" in r.stdout, r.stdout + r.stderr
    import daw_blockers
    import daw_tickets as dt
    dt.fetch(str(shop))
    assert [(row["repo"], row["status"]) for row in listed(shop, TICKET)] == [
        (HERE, "done"), ("acme/web", "pending")]
    assert listed(shop, TICKET)[0]["unknown"] is None
    assert family_checks(shop, TICKET) == [("PASS", "`done`, and the forge names its merge, #40")]
    assert dt.set_parked(str(shop), TICKET, "acme/web", "question") is None
    assert "| acme/web | acme/shop | pending | parked: question |" in registry_text(shop, TICKET)
    got = daw_blockers.blocked(str(shop), "FEAT-002")["blockers"][0]
    assert got["state"] != "refused", got
    assert dt.part_of(str(shop), "FEAT-009a") is None


INDEX = """# Parent PRD: Catalog

| Metric | Value |
|--------|-------|
| Ticket | FEAT-009 |
| Status | Split |
| Acceptance criteria to cover | 2 |

## Sub-tickets

| Sub-ticket | Title | PRD | ACs | Dependencies | Status |
|---|---|---|---|---|---|
| FEAT-009a | list | prd-FEAT-009a.md | AC-01 | none | active |
| FEAT-009b | page | prd-FEAT-009b.md | AC-02 | depends on a | pending |
"""
FAMILY_INDEX = """# Parent PRD: Catalog

| Metric | Value |
|--------|-------|
| Ticket | FEAT-009 |
| Status | Multirepo split |

## Repos

| Repo | Ticket | Scope | Depends on | Status |
|---|---|---|---|---|
| acme/shop | FEAT-009 | the api | none | active |
| acme/web | FEAT-009 | the page | acme/shop | pending |
"""


@pytest.mark.parametrize("index,rule", [(INDEX, "F-PRD-10"), (FAMILY_INDEX, "F-PRD-12")])
def test_c7_an_open_index_is_judged_as_before_and_no_split_is_written_over_it(
        tmp_path, env, index, rule):
    clone = repo(tmp_path, "shop")
    born(clone)
    prd = "docs/daw/prd/prd-%s.md" % TICKET
    write(clone, {prd: index})
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate_prd.py"),
                        prd, "--tier", "FEAT", "--check"],
                       capture_output=True, text=True, cwd=str(clone))
    assert r.returncode == 0 and rule in r.stdout, r.stdout + r.stderr
    before = registry_tip(clone)
    r = split(clone, plan_of_eleven())
    assert r.returncode == 2 and "has no acceptance criterion" in r.stderr, r.stderr
    assert registry_tip(clone) == before


def test_c7_an_open_family_index_is_moved_by_its_own_command(tmp_path, env):
    clone = repo(tmp_path, "shop")
    born(clone)
    write(clone, {"docs/daw/prd/prd-%s.md" % TICKET: FAMILY_INDEX})
    before = registry_tip(clone)
    r = daw(clone, "part", TICKET, HERE, "--status", "active")
    assert r.returncode == 2 and "family_index_pr.py update-row" in r.stderr, r.stderr
    assert registry_tip(clone) == before


def test_c7_the_pause_of_a_split_takes_either_record_as_its_proof(shop):
    vt = judge()
    hist = [{"timestamp": "2026-08-06T10:00:00Z", "from": "CLASSIFY", "to": "DEFINE",
             "action": "x", "tier": "FEAT", "ticket": TICKET}]
    old = {"phase": "DEFINE", "tier": "FEAT", "ticket": TICKET, "gates": {}, "history": hist}
    new = dict(old, phase="IDLE", tier=None, ticket=None, history=hist + [
        {"timestamp": "2026-08-06T10:02:00Z", "from": "DEFINE", "to": "IDLE", "tier": "FEAT",
         "ticket": TICKET, "action": "pause: multirepo split into acme/api, acme/web"}])
    assert vt.family_split_pause_missing(str(shop), old, new) is not None
    assert split(shop, plan_of_eleven()).returncode == 0
    assert vt.family_split_pause_missing(str(shop), old, new) is None


# ── C5: a part is worked as a ticket, next only after the merges it waits on ──

def record_by_part(root, *changes):
    """The record of eleven on the registry, as if its parts had moved on:
    each of `changes` is a text of it and what it is now."""
    text = SPLIT_RECORD
    for old, new in changes:
        assert old in text, old
        text = text.replace(old, new, 1)
    raw(root, TICKET, text + "\n")


A_DONE = ("| - | active |", "| - | done |")
B_ACTIVE = ("| a | pending |", "| a | active |")
C_DROPPED = ("| AC-09, AC-10, AC-11 | a | pending |", "| - | a | dropped: no time |")
C_GAVE = ("AC-05, AC-06, AC-07, AC-08", "AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11")
B_ALONE = (C_DROPPED, C_GAVE)                # `c` was dropped, and `b` took what it had
C_AFTER_B = ("| AC-09, AC-10, AC-11 | a |", "| AC-09, AC-10, AC-11 | b |")
CLOSED = ("of a ticket\n\n", "of a ticket\n- Closed: 2026-12-30T00:00:00Z\n\n")
ALL_DONE = (A_DONE, ("| a | pending |", "| a | done |"), ("| a | pending |", "| a | done |"))


# Every part dropped, each criterion with its reason.
NO_PART_LEFT = re.sub(r"\| (acme/shop \| FEAT-009[abc]) \| .*", r"| \1 | - | - | dropped: no time |",
                      SPLIT_RECORD.split("\n\n## Contracts")[0]) + REASON + "".join(
    "| AC-%02d | nobody asked | T <t@t> |\n" % n for n in range(1, 12))


def forge(tmp_path, monkeypatch, *heads, **more):
    """The fake `gh`, whose acme/shop merged the pull requests of `heads`, and
    another repository those `more` names, as `web=[heads]`."""
    routes = {ASKED: {"out": merged(*heads)}}
    for name, those in more.items():
        routes["pr list --repo acme/" + name] = {"out": merged(*those)}
    return FakeCLI(tmp_path, monkeypatch).add("gh", routes)


def silent(tmp_path, monkeypatch):
    return FakeCLI(tmp_path, monkeypatch).add("gh", {"pr list": {"rc": 1, "err": "HTTP 502\n"}})


def test_c5_the_next_part_waits_for_the_one_before_its_own_merge(shop, tmp_path, monkeypatch):
    record_by_part(shop, C_AFTER_B)
    # The parent's merge, and another part's, are not `a`'s.
    forge(tmp_path, monkeypatch, "feat/FEAT-009-x", "feat/FEAT-009ab-x")
    r = family_next(shop)
    assert r.returncode == 0 and "NEXT: part `a`, FEAT-009a in acme/shop" in r.stdout, r.stdout
    assert "FEAT-009b in" not in r.stdout.split("NEXT:")[1], r.stdout

    # `a` merged: its row says it first, and the merge is not `b`'s.
    cli = forge(tmp_path, monkeypatch, "feat/FEAT-009a-api")
    r = family_next(shop)
    assert r.returncode == 0 and "part `a` merged (PR #40)" in r.stdout, r.stdout
    assert "daw.py part FEAT-009 a --status done" in r.stdout and "NEXT" not in r.stdout
    assert re.search(r"· b +FEAT-009b .*forge: no merge", r.stdout), r.stdout
    asked = {c[c.index("--search") + 1] for c in cli.calls("gh") if "--search" in c}
    assert asked == {"head:FEAT-009a", "head:FEAT-009b", "head:FEAT-009c"}

    assert daw(shop, "part", TICKET, "a", "--status", "done").returncode == 0
    r = family_next(shop)
    assert r.returncode == 0 and "NEXT: part `b`, FEAT-009b in acme/shop" in r.stdout, r.stdout
    assert "FEAT-009c" not in r.stdout.split("NEXT:")[1], r.stdout


def test_c5_the_record_says_done_and_the_forge_says_what_is_next(shop, tmp_path, monkeypatch):
    record_by_part(shop, A_DONE, C_AFTER_B)
    forge(tmp_path, monkeypatch)
    r = family_next(shop)
    assert r.returncode == 0 and "NEXT" not in r.stdout, r.stdout
    assert "b waits for the merge of a" in r.stdout and "c waits for the merge of b" in r.stdout


def test_c5_two_parts_ready_in_one_repository_have_a_checkout_each(shop, tmp_path, monkeypatch):
    record_by_part(shop, A_DONE)
    forge(tmp_path, monkeypatch, "feat/FEAT-009a-api")
    r = family_next(shop)
    assert r.returncode == 0, r.stderr
    for ticket in ("FEAT-009b", "FEAT-009c"):
        assert "cd %s && python3 .daw/scripts/ticket_worktree.py open --ticket %s\n" % (
            shop, ticket) in r.stdout, r.stdout
    assert "--ticket FEAT-009a" not in r.stdout


def test_c5_two_parts_ready_in_two_repositories_have_their_clones(shop, tmp_path, monkeypatch):
    record_by_part(shop, A_DONE, ("| c | acme/shop |", "| c | acme/web |"))
    cli = forge(tmp_path, monkeypatch, "feat/FEAT-009a-api", web=["feat/FEAT-009b-other"])
    r = family_next(shop)
    web = os.path.join(os.path.dirname(str(shop)), "web")
    assert r.returncode == 0 and "FEAT-009c in acme/web: cd %s\n" % web in r.stdout, r.stdout
    assert "FEAT-009b in acme/shop: cd %s\n" % shop in r.stdout, r.stdout
    assert "ticket_worktree" not in r.stdout
    assert ["pr", "list", "--repo", "acme/web"] in [c[:4] for c in cli.calls("gh")]


@pytest.mark.parametrize("args", [(TICKET,), ("--ticket", TICKET), ("FEAT-009b",)])
def test_c5_the_walk_takes_the_id_both_ways_and_a_parts_too(shop, tmp_path, monkeypatch, args):
    record_by_part(shop)
    forge(tmp_path, monkeypatch)
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "family_next.py"), *args, "--root",
                        str(shop)], capture_output=True, text=True)
    assert r.returncode == 0 and "Ticket FEAT-009" in r.stdout and "part `a`" in r.stdout, r.stderr


def test_c5_the_walk_gives_no_verdict_when_the_forge_does_not_answer(shop, tmp_path, monkeypatch):
    record_by_part(shop)
    silent(tmp_path, monkeypatch)
    r = family_next(shop)
    assert r.returncode == 2 and "no verdict" in r.stderr and "HTTP 502" in r.stderr, r.stderr
    assert r.stdout == ""


def test_c5_the_walk_ends_when_every_part_is_done_or_dropped(shop, tmp_path, monkeypatch):
    over = (A_DONE, ("| a | pending |", "| a | done |"), *B_ALONE)
    record_by_part(shop, CLOSED, *over)
    cli = forge(tmp_path, monkeypatch, "feat/FEAT-009a-x", "feat/FEAT-009b-x")
    r = family_next(shop)
    assert r.returncode == 0 and "ready to close" in r.stdout, r.stdout
    assert "head:FEAT-009c" not in [a for c in cli.calls("gh") for a in c], "a dropped part is asked"

    # Not closed yet, its PRD is still to check, and the dropped part is asked no more than before.
    record_by_part(shop, *over)
    heads = ("feat/FEAT-009a-x", "feat/FEAT-009b-x")
    cli = FakeCLI(tmp_path, monkeypatch).add("gh", {ASKED: {"out": json.dumps(
        [dict(pr, mergeCommit={"oid": "a" * 40}) for pr in json.loads(merged(*heads))])}})
    r = family_next(shop)
    assert r.returncode == 0 and "merged, not checked yet" in r.stdout, r.stdout + r.stderr
    assert "ready to close" not in r.stdout
    assert "head:FEAT-009c" not in [a for c in cli.calls("gh") for a in c], "a dropped part is asked"


def test_c5_the_walk_of_a_ticket_whose_parts_were_all_dropped_ends(shop, tmp_path, monkeypatch):
    """Nothing was left to check together."""
    raw(shop, TICKET, NO_PART_LEFT)
    forge(tmp_path, monkeypatch)
    r = family_next(shop)
    assert r.returncode == 0 and "ready to close" in r.stdout, r.stdout + r.stderr


# What a part waits on

def waits(root, ticket):
    import daw_blockers
    return daw_blockers.blocked(str(root), ticket)


def test_c5_a_part_waits_on_the_merge_of_each_part_it_depends_on(shop, tmp_path, monkeypatch):
    record_by_part(shop, A_DONE)
    forge(tmp_path, monkeypatch, "feat/FEAT-009-x", "feat/FEAT-009b-x")
    got = waits(shop, "FEAT-009b")
    assert got["state"] == "blocked", "the row's `done` is no merge: %s" % got
    assert [b["id"] for b in got["blockers"]] == ["FEAT-009a"]
    assert "no merged pull request names FEAT-009a in acme/shop" in got["reasons"][0]
    import daw_blockers
    said, = daw_blockers.lines(got)
    assert "FEAT-009b waits on FEAT-009a (blocked)" in said and "removes the link" not in said
    assert waits(shop, "FEAT-009a")["state"] == "clear"

    forge(tmp_path, monkeypatch, "feat/FEAT-009a-x")
    assert waits(shop, "FEAT-009b")["state"] == "clear"
    silent(tmp_path, monkeypatch)
    got = waits(shop, "FEAT-009b")
    assert got["state"] == "unknown" and "HTTP 502" in got["reasons"][0], got


def test_c5_a_part_waits_on_what_its_parent_waits_on(shop, tmp_path, monkeypatch):
    record(shop, "FEAT-001")
    record_by_part(shop, ("- Criteria:", "- Blocked by: FEAT-001\n- Criteria:"))
    forge(tmp_path, monkeypatch)
    got = waits(shop, "FEAT-009a")
    assert got["state"] == "blocked" and [b["id"] for b in got["blockers"]] == ["FEAT-001"], got
    assert got["blockers"][0]["remove"] == "daw unblock FEAT-009 --by FEAT-001"
    assert got["ticket"] == "FEAT-009a"


def test_c5_a_part_that_waits_on_a_dropped_one_says_who_repairs_it(shop, tmp_path, monkeypatch):
    """Only a record written by hand: the drop moves what waited on the part."""
    record_by_part(shop, ("| a | pending |", "| c | pending |"), *B_ALONE)
    forge(tmp_path, monkeypatch)
    got = waits(shop, "FEAT-009b")
    assert got["state"] == "blocked" and "FEAT-009c was dropped" in got["reasons"][0], got
    row, = listed(shop, "FEAT-009b")
    assert row["blocked"] == "blocked"
    assert "None" not in daw(shop, "list").stdout


def test_c5_a_part_of_a_record_that_cannot_be_read_is_refused(shop):
    raw(shop, TICKET, "# FEAT-009: broken\n\nnot a header\n")
    got = waits(shop, "FEAT-009b")
    assert got["state"] == "refused" and "breaks its schema" in got["reasons"][0], got
    assert waits(shop, "FEAT-001a")["state"] == "clear", "an ID of no record waits on nothing"


def test_c5_a_ticket_waits_on_every_part_of_the_one_it_waits_on(shop, tmp_path, monkeypatch):
    record(shop, "FEAT-002", by=[TICKET])
    record_by_part(shop, *B_ALONE)
    branch(shop, TICKET, "IDLE", action="pause: split into a/b")      # the parent's, for good
    branch(shop, "FEAT-009b", "CODE")
    both = ("feat/FEAT-009a-x", "feat/FEAT-009b-x")
    forge(tmp_path, monkeypatch, "feat/FEAT-009-x", both[0])
    got = waits(shop, "FEAT-002")
    assert got["state"] == "blocked" and "FEAT-009b is not closed" in got["reasons"][0], got
    branch(shop, "FEAT-009b", "CLOSEOUT")
    got = waits(shop, "FEAT-002")
    assert got["state"] == "blocked", got
    assert "no merged pull request names FEAT-009b in acme/shop" in got["reasons"][0], got
    forge(tmp_path, monkeypatch, *both)
    assert waits(shop, "FEAT-002")["state"] == "clear"
    record(shop, "FEAT-003")
    assert daw(shop, "block", "FEAT-003", "--by", TICKET).returncode == 0


def test_c5_under_issue_the_parents_issue_is_closed_and_so_is_each_part(shop, tmp_path,
                                                                        monkeypatch):
    import daw_blockers
    record_by_part(shop, *B_ALONE)
    branch(shop, "FEAT-009b", "CODE")
    forge(tmp_path, monkeypatch, "feat/FEAT-009a-x", "feat/FEAT-009b-x")

    def state(said):
        asker = daw_blockers.Asker(str(shop))
        asker._load()
        return asker._issue_state("FEAT-002", {"number": 9, "elsewhere": False, "state": said,
                                               "url": "issue 9", "said": said, "id": 1})["state"]
    assert state("open") == "blocked"
    assert state("closed") == "blocked", "a part is still worked"
    branch(shop, "FEAT-009b", "CLOSEOUT")
    assert state("closed") == "clear" and state("open") == "blocked"


# Leaving CLASSIFY

def classify(root, ticket, *more):
    """The ticket's run from CLASSIFY into DEFINE, with its context check."""
    gate = [sys.executable, os.path.join(SCRIPTS, "transition.py"), "--graph",
            os.path.join(os.path.dirname(SCRIPTS), "rules", "transition-graph.json"), "--write"]
    r = subprocess.run(gate + ["--to", "CLASSIFY", "--action", "classify: it"],
                       capture_output=True, text=True, cwd=str(root))
    assert r.returncode == 0, r.stderr
    write(root, {".daw-work/context-check-%s.md" % ticket: "Nothing to report.\n"})
    r = subprocess.run(gate + ["--to", "DEFINE", "--ticket", ticket, "--branch-name", "the-page",
                               "--action", "classified: a part", *more],
                       capture_output=True, text=True, cwd=str(root))
    if r.returncode:
        os.unlink(os.path.join(str(root), ".daw-sessions", "classify.json"))
    return r


def state_of(root, ticket):
    with open(os.path.join(str(root), "daw", "tickets", ticket, "state.json")) as fh:
        return json.load(fh)


def test_c5_a_part_leaves_classify_with_its_parents_tier_title_and_autonomy(shop, tmp_path,
                                                                            monkeypatch):
    record_by_part(shop, ("- Criteria:", "- Autonomy: autopilot\n- Criteria:"))
    forge(tmp_path, monkeypatch)
    for more, said in ((("--tier", "BUG"), "its tier is FEAT,"),
                       (("--autonomy", "step-by-step"), "its autonomy is autopilot")):
        r = classify(shop, "FEAT-009a", *more)
        assert r.returncode == 2 and said in r.stderr and "FEAT-009" in r.stderr, r.stderr
    r = classify(shop, "FEAT-009a")
    assert r.returncode == 0, r.stderr
    st = state_of(shop, "FEAT-009a")
    assert (st["phase"], st["ticket"], st["tier"], st["title"], st["autonomy"]) == (
        "DEFINE", "FEAT-009a", "FEAT", "the ticket FEAT-009", "autopilot")
    assert git(shop, "rev-parse", "--abbrev-ref", "HEAD") == "feat/FEAT-009a-the-page"


def test_c5_a_part_that_waits_is_said_to_a_person_and_stops_a_run(shop, tmp_path, monkeypatch):
    record_by_part(shop)
    forge(tmp_path, monkeypatch)
    monkeypatch.setenv("DAW_RUN_TICKET", "FEAT-009b")
    import daw_blockers
    vt = os.path.join(SCRIPTS, "transition.py")
    monkeypatch.syspath_prepend(SCRIPTS)
    spec = importlib.util.spec_from_file_location("transition_split_parts", vt)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    assert helper._check_blockers(str(shop), "FEAT-009b") is False
    assert daw_blockers.blocked(str(shop), "FEAT-009a")["state"] == "clear"
    monkeypatch.delenv("DAW_RUN_TICKET")
    r = classify(shop, "FEAT-009b", "--title", "the page")
    assert r.returncode == 0 and "FEAT-009b waits on FEAT-009a (blocked)" in r.stderr, r.stderr
    assert state_of(shop, "FEAT-009b")["title"] == "the page"


@pytest.mark.parametrize("ticket,said", [
    ("FEAT-009a", "the part `a` of FEAT-009 is `done`"),
    ("FEAT-009c", "the part `c` of FEAT-009 is `dropped: no time`"),
    ("FEAT-009z", "FEAT-009z has no ticket record"), ("FEAT-010a", "has no ticket record")])
def test_c5_what_is_no_open_part_does_not_leave_classify(shop, ticket, said):
    record_by_part(shop, A_DONE, *B_ALONE)
    r = classify(shop, ticket, "--tier", "FEAT")
    assert r.returncode == 2 and said in r.stderr, r.stderr
    assert not os.path.exists(os.path.join(str(shop), "daw", "tickets", ticket))


def leaving(ticket, **more):
    """(old, new) of the edge that takes `ticket` out of CLASSIFY."""
    old = {"phase": "CLASSIFY", "history": []}
    return old, dict({"phase": "DEFINE", "ticket": ticket, "tier": "FEAT", "history": [
        {"from": "CLASSIFY", "to": "DEFINE", "ticket": ticket, "action": "classified"}]}, **more)


def test_c5_the_hook_holds_a_part_to_its_parents_record_too(shop):
    record_by_part(shop, ("- Criteria:", "- Autonomy: autopilot\n- Criteria:"))
    gate = judge()._check_ticket_registered
    assert gate(str(shop), *leaving("FEAT-009a", autonomy="autopilot")) is None
    # The mode's name before #161 is the same mode, and none at all is step-by-step.
    assert gate(str(shop), *leaving("FEAT-009a", autonomy="minimal")) is None
    assert "its autonomy is autopilot" in gate(str(shop), *leaving("FEAT-009a"))
    assert "its tier is FEAT," in gate(str(shop), *leaving("FEAT-009a", tier="BUG",
                                                          autonomy="autopilot"))
    raw(shop, TICKET, "# FEAT-009: broken\n\nnot a header\n")
    assert "breaks its schema" in gate(str(shop), *leaving("FEAT-009a"))


@pytest.mark.parametrize("tier,kind,parent", [
    ("FEATURE", "FEAT", "FEAT-009"), ("FIX", "BUG", "FIX-009"), ("QUICK-FIX", "BUG", "FIX-009")])
def test_261_a_part_of_a_ticket_of_before_the_types_takes_the_type_that_replaces_its_tier(
        shop, tmp_path, monkeypatch, tier, kind, parent):
    """Its parent's tier opens no ticket any more, and a part leaves CLASSIFY as one."""
    raw(shop, parent, SPLIT_RECORD.replace("FEAT-009", parent).replace(
        "- Tier: FEAT", "- Tier: " + tier) + "\n")
    forge(tmp_path, monkeypatch)
    part, other = parent + "a", "BUG" if kind == "FEAT" else "FEAT"
    gate = judge()._check_ticket_registered
    assert gate(str(shop), *leaving(part, tier=kind)) is None
    for wrong in (tier, other):
        said = gate(str(shop), *leaving(part, tier=wrong))
        assert said and "its tier is %s, which replaces the %s of %s," % (
            kind, tier, parent) in said, said
    r = classify(shop, part)
    assert r.returncode == 0, r.stderr
    assert state_of(shop, part)["tier"] == kind


# The list, the park

def test_c5_the_list_has_a_row_for_each_part_with_its_own_phase(shop, tmp_path, monkeypatch):
    record_by_part(shop, A_DONE)
    forge(tmp_path, monkeypatch)
    branch(shop, TICKET, "IDLE", action="pause: split into a/b/c")
    branch(shop, "FEAT-009b", "CODE", owner={"who": "Ana <ana@example.test>", "session": "s",
                                             "host": "h", "at": "2026-01-01T00:00:00Z"})
    rows = [r for t in ("FEAT-009a", "FEAT-009b", "FEAT-009c") for r in listed(shop, t)]
    assert [(r["id"], r["repo"], r["status"], r["phase"]) for r in rows] == [
        ("FEAT-009a", HERE, "done", ""), ("FEAT-009b", HERE, "pending", "CODE"),
        ("FEAT-009c", HERE, "pending", "")]
    assert [r["blocked"] for r in rows] == [None, "blocked", "blocked"], rows
    assert rows[1]["owner"]["who"].startswith("Ana") and rows[2]["owner"] is None
    assert listed(shop, TICKET) == [], "the parent has no row of its own"
    r = daw(shop, "list", "--blocked-by", "FEAT-009a", "--json")
    assert [row["id"] for row in json.loads(r.stdout)] == ["FEAT-009b", "FEAT-009c"]


def test_c5_a_parked_part_is_marked_in_its_row_of_the_parents_record(shop):
    dt = tickets()
    record_by_part(shop)
    assert dt.set_parked(str(shop), "FEAT-009b", None, "question") is None
    text = registry_text(shop, TICKET)
    assert "| FEAT-009b | AC-05, AC-06, AC-07, AC-08 | a | pending | parked: question |" in text
    assert text.count("parked: ") == 1 and "| catalog api |" in text
    assert dt.set_parked(str(shop), "FEAT-009b", None, None) is None
    assert registry_text(shop, TICKET) == SPLIT_RECORD
    before = registry_tip(shop)
    for ticket, said in ((TICKET, "FEAT-009 is split by part (a, b, c)"),
                         ("FEAT-009z", "FEAT-009z has no ticket record")):
        assert said in dt.set_parked(str(shop), ticket, None, "question")
    assert registry_tip(shop) == before


def test_c5_the_parents_own_park_works_and_says_that_no_row_shows_it(tmp_path, env):
    import test_park as park
    _, clone = park.open_ticket(tmp_path)
    raw(clone, park.TICKET, SPLIT_RECORD.replace("FEAT-009", park.TICKET) + "\n")
    before = registry_tip(clone)
    r = park.daw(clone, "park", park.TICKET, "--question", "Which currency?")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FEAT-007 is split by part (a, b, c)" in r.stderr, r.stderr
    assert park.state(clone)["parked"]["reason"] == "question"
    assert registry_tip(clone) == before


# The criteria of a part's PRD

def prd_row(root, ticket, numbers, tier="FEAT", path=None):
    """What F-PRD-05 says of a part's change that carries the criteria `numbers`."""
    change = path or "openspec/changes/%s-page" % ticket.lower()
    text = ["## ADDED Requirements", "", "### Requirement: FR-01 the page", "",
            "The shop SHALL show the page.", ""]
    for n in numbers:
        text += ["#### Scenario: AC-%02d case %d" % (n, n), "", "- **WHEN** a person asks for %d" % n,
                 "- **THEN** the shop answers %d" % n, ""]
    text += ["### Requirement: NFR-01 speed", "", "The page SHALL load in 2 seconds.", ""]
    write(root, {change + "/proposal.md": "## Why\n\nThe page.\n",
                 change + "/specs/page/spec.md": "\n".join(text)})
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate_prd.py"),
                        os.path.join(str(root), change), "--tier", tier, "--check"],
                       capture_output=True, text=True, cwd=str(root))
    row, = [ln for ln in r.stdout.splitlines() if "F-PRD-05" in ln]
    return row


@pytest.mark.parametrize("numbers,said", [
    ((5, 6, 7, 8), None), ((5, 6, 8), "missing AC-07"),
    ((5, 6, 7, 8, 9), "AC-09 is not assigned to FEAT-009b by the record of FEAT-009"),
    ((5, 6, 7, 8, 8), "duplicated AC-08"), ((1, 2, 3, 4), "missing AC-05, AC-06, AC-07, AC-08")])
def test_c5_a_parts_prd_has_exactly_the_criteria_of_its_row(shop, numbers, said):
    record_by_part(shop)
    row = prd_row(shop, "FEAT-009b", numbers)
    if said is None:
        assert "✅" in row and "the ACs exactly those the record of FEAT-009 assigns" in row, row
    else:
        assert "❌" in row and said in row, row


def test_c5_a_parts_prd_in_one_file_is_held_to_its_row(shop):
    record_by_part(shop)
    prd = "docs/daw/prd/prd-FEAT-009b.md"

    def row(*numbers):
        write(shop, {prd: "# PRD\n\n- FR-01: the page SHALL be.\n- NFR-01: in 2 seconds.\n" + "".join(
            "- AC-%02d (FR-01): WHEN asked, THE shop SHALL answer.\n" % n for n in numbers)})
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate_prd.py"), prd, "--tier",
                            "FEAT", "--check"], capture_output=True, text=True, cwd=str(shop))
        return [ln for ln in r.stdout.splitlines() if "F-PRD-05" in ln][0]
    assert "✅" in row(5, 6, 7, 8) and "missing AC-08" in row(5, 6, 7)


def test_c5_a_ticket_that_is_no_part_still_counts_from_one(shop):
    record_by_part(shop)
    assert "missing AC-01" in prd_row(shop, "FEAT-010", (2, 3))
    assert "missing AC-01" in prd_row(shop, "FEAT-010a", (2, 3))


def test_c5_a_registry_nobody_can_read_passes_no_parts_prd(shop, tmp_path, env):
    raw(shop, TICKET, "# FEAT-009: broken\n\nnot a header\n")
    row = prd_row(shop, "FEAT-009b", (5, 6, 7, 8))
    assert "❌" in row and "is not a header field" in row, row
    # A member with no clone of its workspace names no registry: said, not failed.
    member = repo(tmp_path, "api")
    (member / "AGENTS.md").write_text(
        "# api\n\n## Repo family\n\n| Field | Value |\n|---|---|\n| Workspace | acme/ws |\n")
    git(member, "add", "AGENTS.md")
    git(member, "commit", "-q", "-m", "docs: family")
    row = prd_row(member, "FEAT-009b", (5, 6, 7, 8))
    assert "⚠️" in row and "acme/ws" in row, row


# `daw verify`

def test_c5_verify_asks_the_merge_of_each_part_a_part_depends_on(shop, tmp_path, monkeypatch):
    record_by_part(shop, A_DONE)
    forge(tmp_path, monkeypatch, "feat/FEAT-009-x")
    (verdict, reason), = family_checks(shop, "FEAT-009b")
    assert verdict == "FAIL" and "no merged pull request names FEAT-009a" in reason, reason
    (verdict, reason), = family_checks(shop, "FEAT-009a")
    assert verdict == "PASS" and "waits on no other part" in reason
    forge(tmp_path, monkeypatch, "feat/FEAT-009a-x")
    (verdict, reason), = family_checks(shop, "FEAT-009b")
    assert verdict == "PASS" and "#40" in reason, reason
    silent(tmp_path, monkeypatch)
    (verdict, reason), = family_checks(shop, "FEAT-009b")
    assert verdict == "NO VERDICT" and "HTTP 502" in reason, reason


def test_c5_verify_fails_the_parent_while_a_part_is_open(shop, tmp_path, monkeypatch):
    record_by_part(shop, A_DONE, B_ACTIVE)
    forge(tmp_path, monkeypatch, "feat/FEAT-009a-x", "feat/FEAT-009-x")
    got = family_checks(shop, TICKET)
    assert got[0][0] == "PASS" and "#40" in got[0][1], got
    assert got[1][0] == "FAIL" and "b, c" in got[1][1] and len(got) == 2, got
    # A `done` nobody merged, pushed by hand, is asked of the forge.
    record_by_part(shop, A_DONE, ("| a | pending |", "| a | done |"), *B_ALONE)
    got = family_checks(shop, TICKET)
    assert [v for v, _ in got] == ["PASS", "FAIL"] and "names FEAT-009b" in got[1][1], got


def contract_checks(root, ticket):
    """What `V8-contracts` says on the branch of `ticket`, as (verdict, reason)."""
    import daw_verify
    run = daw_verify.Run(False)
    tickets().fetch(str(root))
    daw_verify._check_contracts(run, str(root), ticket)
    return [(c["verdict"], c["reason"]) for c in run.checks if c["rule"] == "V8-contracts"]


SHAPE = "tests/test_catalog.py"


def test_c5_verify_wants_the_test_of_a_contract_where_it_is_owned_and_used(shop):
    record_by_part(shop)
    for ticket in ("FEAT-009a", "FEAT-009b"):
        (verdict, reason), = contract_checks(shop, ticket)
        assert verdict == "FAIL" and "tests/test_catalog.py::test_shape" in reason, reason
    for text, verdict, said in (("def test_other():\n    pass\n", "FAIL", "is not there"),
                                ("import pytest\n\n\n@pytest.mark.skip\ndef test_shape():\n"
                                 "    pass\n", "FAIL", "is skipped"),
                                ("def test_shape(:\n", "FAIL", "cannot be parsed"),
                                ("def test_shape():\n    assert True\n", "PASS", "is there")):
        write(shop, {SHAPE: text})
        for ticket in ("FEAT-009a", "FEAT-009b"):
            (got, reason), = contract_checks(shop, ticket)
            assert got == verdict and said in reason, (text, ticket, reason)
    assert contract_checks(shop, TICKET) == [] == contract_checks(shop, "FEAT-001")


def test_c5_verify_says_the_contract_of_another_repository_or_still_to_merge(shop):
    web = ("| a | acme/shop |", "| a | acme/web |")
    record_by_part(shop, web)
    (verdict, reason), = contract_checks(shop, "FEAT-009b")
    assert verdict == "PASS" and "acme/web" in reason, reason
    # `c` does not wait on `a`, which has not merged.
    free = ("| AC-09, AC-10, AC-11 | a |", "| AC-09, AC-10, AC-11 | - |")
    record_by_part(shop, free)
    (verdict, reason), = contract_checks(shop, "FEAT-009c")
    assert verdict == "PASS" and "has not merged" in reason, reason
    record_by_part(shop, free, A_DONE)
    (verdict, _), = contract_checks(shop, "FEAT-009c")
    assert verdict == "FAIL"


@pytest.mark.parametrize("path", ["../out.py", "/etc/passwd"])
def test_c5_verify_reads_no_test_outside_the_checkout(shop, path):
    write(os.path.dirname(str(shop)), {"out.py": "def test_shape():\n    pass\n"})
    record_by_part(shop, (SHAPE, path))
    (verdict, reason), = contract_checks(shop, "FEAT-009a")
    assert verdict == "FAIL" and "outside this checkout" in reason, reason


def test_c5_verify_on_a_parts_branch_runs_every_check_of_it(shop, tmp_path, monkeypatch):
    """The whole command, from a clone that never fetched the registry."""
    record_by_part(shop, A_DONE)
    forge(tmp_path, monkeypatch, "feat/FEAT-009a-x")
    name = branch(shop, "FEAT-009b", "DEFINE")
    git(shop, "checkout", "-q", "--detach", "origin/" + name)
    git(shop, "update-ref", "-d", "refs/remotes/origin/daw/tickets")
    r = daw(shop, "verify", "--branch", name, "--json")
    checks = {c["rule"]: c for c in json.loads(r.stdout)["checks"]}
    assert checks["V6-family"]["verdict"] == "PASS", checks["V6-family"]
    assert checks["V8-contracts"]["verdict"] == "FAIL", checks["V8-contracts"]


def test_c5_verify_reads_the_row_of_a_part_it_had_never_fetched(shop, tmp_path, monkeypatch):
    """F-PRD-05 reads the registry when a receipt is computed again: it is
    fetched before the first one."""
    import daw_state
    import daw_verify
    dt = tickets()
    record_by_part(shop)
    forge(tmp_path, monkeypatch)
    name = branch(shop, "FEAT-009a", "DEFINE")
    git(shop, "checkout", "-q", "--detach", "origin/" + name)
    write(shop, {"daw/tickets/FEAT-009a/receipts/prd-validated-000000000000": "proposal.md\n"})
    git(shop, "update-ref", "-d", "refs/remotes/origin/daw/tickets")
    seen = []
    monkeypatch.setattr(daw_verify, "_check_receipt", lambda run, root, ticket, *rest: seen.append(
        dt.part_of(root, ticket)))
    monkeypatch.setenv(daw_state.DETACHED_BRANCH_ENV, name)
    daw_verify.verify(str(shop), name, as_json=True)
    assert len(seen) == 1 and seen[0][1]["criteria"] == ac(1, 2, 3, 4), seen


# The parent, while a part is open and after

def edge_of(root, ticket, frm, to, action, stamped=None, kind="ticket"):
    """What holds the edge of the state file of `ticket`, or None."""
    vt = judge()
    import daw_state
    path = {"ticket": daw_state.ticket_path(str(root), ticket),
            "classify": daw_state.classify_path(str(root)),
            "legacy": daw_state.legacy_path(str(root))}[kind]
    named = stamped or ticket
    return vt.split_parent_held(
        str(root), {"phase": frm, "ticket": None if frm == "IDLE" else named, "history": []},
        {"phase": to, "ticket": None if to == "IDLE" else named, "history": [
            {"from": frm, "to": to, "ticket": named, "action": action}]}, path)


def test_c5_the_parent_makes_no_move_but_its_pause_while_a_part_is_open(shop):
    record_by_part(shop, A_DONE, B_ACTIVE)
    for frm, to, action in (("IDLE", "DEFINE", "resume: FEAT-009"), ("DEFINE", "PLAN", "defined"),
                            ("DEFINE", "IDLE", "abandon: no"), ("CLOSEOUT", "IDLE", "closed")):
        said = edge_of(shop, TICKET, frm, to, action)
        assert said and "FEAT-009b, FEAT-009c" in said, (frm, to, said)
    assert edge_of(shop, TICKET, "DEFINE", "IDLE", "pause: split into a/b/c") is None
    assert edge_of(shop, TICKET, "DEFINE", "DEFINE", "claim: define") is None
    # A part's ID stamped on an edge of the parent's own file dodges nothing.
    assert edge_of(shop, TICKET, "IDLE", "DEFINE", "split: abrir FEAT-009a", stamped="FEAT-009a")
    # Nor is the parent classified again from another clone.
    assert edge_of(shop, TICKET, "CLASSIFY", "DEFINE", "classified", kind="classify")
    # The parts move, and so does a ticket opened before the registry.
    assert edge_of(shop, "FEAT-009b", "DEFINE", "PLAN", "defined") is None
    assert edge_of(shop, TICKET, "DEFINE", "PLAN", "defined", kind="legacy") is None


def test_c5_once_no_part_is_open_the_parent_ends_and_has_no_code(shop):
    record_by_part(shop, CLOSED, *ALL_DONE)
    assert edge_of(shop, TICKET, "IDLE", "DEFINE", "resume: FEAT-009") is None
    assert edge_of(shop, TICKET, "DEFINE", "IDLE", "abandon: its parts are done") is None
    for frm, to in (("DEFINE", "PLAN"), ("PLAN", "CODE"), ("DEFINE", "CODE")):
        said = edge_of(shop, TICKET, frm, to, "on")
        assert said and "its parts" in said, said


def test_c5_until_its_parts_are_checked_together_the_parent_takes_its_pause_alone(shop):
    """#280: with no `Closed` its parts are over, and its PRD is still to check."""
    record_by_part(shop, *ALL_DONE)
    for frm, to, action in (("IDLE", "DEFINE", "resume: FEAT-009"),
                            ("DEFINE", "IDLE", "abandon: its parts are over"),
                            ("DEFINE", "PLAN", "defined"), ("PLAN", "CODE", "on")):
        said = edge_of(shop, TICKET, frm, to, action)
        assert said and "merged, not checked yet" in said, (frm, to, said)
        assert "AC-11 has no result from acme/shop" in said, said
    assert edge_of(shop, TICKET, "DEFINE", "IDLE", "pause: split into a/b/c") is None
    # With every part dropped there is nothing to check, and it ends as it did.
    raw(shop, TICKET, NO_PART_LEFT)
    assert edge_of(shop, TICKET, "DEFINE", "IDLE", "abandon: its parts are over") is None


def test_c5_a_ticket_not_split_by_part_moves_as_before(shop, tmp_path, env, monkeypatch):
    assert edge_of(shop, TICKET, "DEFINE", "PLAN", "defined") is None
    raw(shop, TICKET, BY_REPOSITORY)
    assert edge_of(shop, TICKET, "DEFINE", "PLAN", "defined") is None
    assert edge_of(shop, "FEAT-001", "DEFINE", "PLAN", "defined") is None
    alone = repo(tmp_path, "alone")
    assert edge_of(alone, TICKET, "DEFINE", "PLAN", "defined") is None
    # A record that breaks its schema is `daw_blockers`' to refuse; a question
    # git did not answer is no "not split".
    raw(shop, TICKET, "# FEAT-009: broken\n\nnot a header\n")
    assert edge_of(shop, TICKET, "DEFINE", "PLAN", "defined") is None
    import daw_tickets as dt

    def cannot(*args, **kw):
        raise dt.Failed("git did not answer")
    monkeypatch.setattr(dt, "load", cannot)
    assert "git did not answer" in edge_of(shop, TICKET, "DEFINE", "PLAN", "defined")
    assert edge_of(shop, TICKET, "DEFINE", "IDLE", "pause: for today") is None


def test_c5_the_helper_and_the_hook_hold_the_parent(tmp_path, env):
    import test_park as park
    _, clone = park.open_ticket(tmp_path)
    raw(clone, park.TICKET, SPLIT_RECORD.replace("FEAT-009", park.TICKET) + "\n")
    r = park.transition(clone, "--to", "IDLE", "--action", "abandon: not now", "--write")
    assert r.returncode == 2 and "FEAT-007a, FEAT-007b, FEAT-007c" in r.stderr, r.stderr
    old = park.state(clone)
    new = dict(old, phase="IDLE", tier=None, ticket=None, title=None, gates={}, what=None,
               specs=None, config=None, owner=None, graph=None, steps=None, history=old["history"] + [
                   {"timestamp": "2099-01-01T00:00:00Z", "from": "DEFINE", "to": "IDLE",
                    "tier": "FEAT", "ticket": park.TICKET, "action": "abandon: not now",
                    "what": "openspec", "specs": "daw", "graph": old["graph"],
                    "steps": old["steps"]}])
    path = str(clone / park.STATE)
    # The hook refuses the write of a ticket's state first; what it asks of the edge
    # has to hold without that.
    vt = judge()
    vt.ticket_folder_write_denied = lambda *args: None
    said = vt.decide_pre(path, park.GRAPH, "Write", {
        "file_path": path, "content": json.dumps(new)}, [path], repo=str(clone))
    assert said and "FEAT-007a" in said, said
    r = park.transition(clone, "--to", "IDLE", "--action", "pause: split into a/b/c", "--write")
    assert r.returncode == 0, r.stderr
    r = park.transition(clone, "--resume", park.TICKET, "--write")
    assert r.returncode == 2 and "FEAT-007a" in r.stderr, r.stderr


def test_c5_no_run_starts_on_the_parent(shop, tmp_path, monkeypatch):
    import daw_run
    monkeypatch.setattr(daw_run, "check_tool", lambda root, tool, env: "claude")
    branch(shop, TICKET, "DEFINE")
    for changes, said in (((), "its parts"), (ALL_DONE, "merged, not checked yet"),
                          ((CLOSED,) + ALL_DONE, "its parts are over")):
        record_by_part(shop, *changes)
        with pytest.raises(daw_run.Refused) as why:
            daw_run.run(str(shop), TICKET)
        assert said in str(why.value), why.value


# ── C6: a part is dropped once each of its criteria has a part or a reason ───

def drop(root, letter, *more, why="no time"):
    return daw(root, "part", TICKET, letter, "--status", "dropped: " + why, *more)


def refused(root, r, *said):
    """`r` was refused naming each of `said`, and the registry did not move."""
    assert r.returncode == 2 and r.stdout == "" and "Traceback" not in r.stderr, r.stdout + r.stderr
    for text in said:
        assert text in r.stderr, "%r is not in: %s" % (text, r.stderr)
    return True


ME = "Tess T <tess@example.test>"


def test_c6_a_part_is_dropped_only_with_a_destination_for_each_criterion(shop):
    record_by_part(shop)
    before = registry_tip(shop)
    refused(shop, drop(shop, "c"), "AC-09, AC-10, AC-11", "--give", "--drop")
    r = drop(shop, "c", "--give", "AC-10=b")
    refused(shop, r, "AC-09, AC-11")
    assert "AC-10 " not in r.stderr, r.stderr
    refused(shop, drop(shop, "c", "--give", "AC-10=b", "--drop", "AC-09=nobody asked"), "AC-11")
    assert registry_tip(shop) == before

    r = drop(shop, "c", "--give", "AC-11=a", "--give", "AC-10=b", "--drop", "AC-09=nobody asked")
    assert r.returncode == 0, r.stderr
    for said in ("AC-11 is the part `a`'s now", "AC-10 is the part `b`'s now",
                 "AC-09 is dropped: nobody asked"):
        assert said in r.stdout, r.stdout
    assert registry_text(shop, TICKET) == SPLIT_RECORD.replace(
        "AC-04 |", "AC-04, AC-11 |").replace("AC-08 |", "AC-08, AC-10 |").replace(
        *C_DROPPED) + "\n\n## Reasons\n\n| About | Reason | By |\n|-------|--------|----|\n" \
        "| AC-09 | nobody asked | %s |" % ME
    # Written once: the same command again finds nothing left to give.
    refused(shop, drop(shop, "c", "--give", "AC-10=b"), "AC-10", "`c` does not take")


@pytest.mark.parametrize("more,said", [
    (("--give", "AC-09=b", "--give", "AC-09=a"), "AC-09 is given twice"),
    (("--give", "AC-09=b", "--drop", "AC-09=no use"), "AC-09 is given twice"),
    (("--give", "AC-09=b", "--give", "AC-05=b"), "AC-05, which the part `c` does not take"),
    (("--drop", "AC-12=no use"), "AC-12, which the part `c` does not take"),
    (("--give", "AC-09=c"), "`c`, which is not another open part of FEAT-009"),
    (("--give", "AC-09=d"), "`d`, which is not another open part of FEAT-009"),
    (("--give", "AC-09"), "`AC-09` is not `<criterion>=<part>`"),
    (("--give", "AC-09="), "`AC-09=` is not `<criterion>=<part>`"),
    (("--give", "=b"), "`=b` is not `<criterion>=<part>`"),
    (("--drop", "AC-09"), "`AC-09` is not `<criterion>=<reason>`"),
    (("--drop", "AC-09= "), "the reason of AC-09 is empty"),
    (("--drop", "AC-09=a | b"), "the reason of AC-09 has a `|`"),
    (("--drop", "AC-09=a\n## Contracts"), "the reason of AC-09 has a `|`, a newline")])
def test_c6_a_destination_that_is_none_is_refused(shop, more, said):
    record_by_part(shop)
    before = registry_tip(shop)
    full = ["--give", "AC-09=b", "--give", "AC-10=b", "--give", "AC-11=b"]
    rest = [a for n in range(0, 6, 2) if full[n + 1][:5] not in " ".join(more)
            for a in full[n:n + 2]]
    refused(shop, drop(shop, "c", *more, *rest), said)
    assert registry_tip(shop) == before


def test_c6_a_criterion_is_not_given_to_a_part_that_is_over(shop):
    record_by_part(shop, A_DONE, ("| AC-05, AC-06, AC-07, AC-08 | a | pending |",
                                  "| - | a | dropped: no time |"),
                   ("AC-09, AC-10, AC-11", ", ".join(ac(*range(5, 12)))))
    for letter in "ab":
        refused(shop, drop(shop, "c", "--give", "AC-09=" + letter),
                "`%s`, which is not another open part" % letter)


def test_c6_a_part_that_grows_over_the_ceiling_needs_its_reason(shop):
    record_by_part(shop, C_AFTER_B, B_ACTIVE)
    give = [x for n in range(5, 9) for x in ("--give", "AC-%02d=a" % n)]
    before = registry_tip(shop)
    refused(shop, drop(shop, "b", *give), "the part `a` would take 8 criteria, over the 7 of "
            "`split.criteria`", "--reason")
    refused(shop, drop(shop, "b", *give, "--reason", "a | b"), "--reason has a `|`")
    assert registry_tip(shop) == before
    r = drop(shop, "b", *give, "--reason", "the eight are one screen")
    assert r.returncode == 0, r.stderr
    rec = loaded(shop)
    assert rec["parts"][0]["criteria"] == ac(*range(1, 9))
    assert rec["reasons"] == [{"about": "a", "reason": "the eight are one screen", "by": ME}]
    # It has its reason: the next one it takes asks for no other, and takes none.
    more = [x for n in (9, 10, 11) for x in ("--give", "AC-%02d=a" % n)]
    refused(shop, drop(shop, "c", *more, "--reason", "again"), "--reason", "no part")
    assert drop(shop, "c", *more).returncode == 0
    assert loaded(shop)["reasons"] == rec["reasons"]


def test_c6_the_ceiling_of_a_drop_is_the_organizations(tmp_path, env):
    clone = repo(tmp_path, "shop", config="version: 2\nsplit:\n  criteria: 4\n")
    record_by_part(clone)
    refused(clone, drop(clone, "c", "--give", "AC-09=b", "--drop", "AC-10=x", "--drop", "AC-11=x"),
            "the part `b` would take 5 criteria, over the 4")


def test_c6_a_run_gives_a_criterion_to_a_part_and_drops_none(shop, monkeypatch):
    record_by_part(shop)
    monkeypatch.setenv("DAW_RUN_TICKET", TICKET)
    before = registry_tip(shop)
    give = ["--give", "AC-09=b", "--give", "AC-10=b"]
    refused(shop, drop(shop, "c", *give, "--drop", "AC-11=no use"), "a run", "a person's")
    assert registry_tip(shop) == before
    assert drop(shop, "c", *give, "--give", "AC-11=b").returncode == 0


def test_c6_a_part_that_owns_what_an_open_part_uses_is_not_dropped(shop, tmp_path, monkeypatch):
    record_by_part(shop)
    gone = [x for n in range(1, 5) for x in ("--drop", "AC-%02d=no use" % n)]
    before = registry_tip(shop)
    refused(shop, drop(shop, "a", *gone), "owns the contract `catalog api`", "b, c",
            "daw contract FEAT-009 'catalog api' --owner <part> --reason \"<why>\"")
    assert registry_tip(shop) == before
    r = daw(shop, "contract", TICKET, "catalog api", "--owner", "b", "--reason", "`a` is going")
    assert r.returncode == 0, r.stderr
    r = drop(shop, "a", *gone)
    assert r.returncode == 0, r.stderr
    rec = loaded(shop)
    assert rec["contracts"][0]["owner"] == "b"
    # What waited on `a` waits on nobody: it would wait for a merge that never comes.
    assert [p["depends"] for p in rec["parts"]] == [[], [], []]
    forge(tmp_path, monkeypatch)
    assert waits(shop, "FEAT-009b")["state"] == "clear"
    assert "NEXT: part `b`" in family_next(shop).stdout


def test_c6_a_contracts_name_cannot_run_in_the_command_it_is_named_in(shop):
    """Another clone pushed the record, and the command is there to be copied."""
    record_by_part(shop, ("| catalog api |", "| $(touch x) |"))
    gone = [x for n in range(1, 5) for x in ("--drop", "AC-%02d=no use" % n)]
    refused(shop, drop(shop, "a", *gone), "daw contract FEAT-009 '$(touch x)' --owner")


def test_c6_a_contract_nobody_open_uses_goes_with_its_owner_and_its_reasons(shop):
    done = [("AC-08 | a | pending |", "AC-08 | a | done |"), ("AC-11 | a | pending |",
                                                              "AC-11 | a | done |")]
    record_by_part(shop, *done)
    assert daw(shop, "contract", TICKET, "catalog api", "--shape", "GET /v2", "--reason",
               "it moved").returncode == 0
    gone = [x for n in range(1, 5) for x in ("--drop", "AC-%02d=no use" % n)]
    r = drop(shop, "a", *gone)
    assert r.returncode == 0 and "the contract `catalog api` goes with it" in r.stdout, r.stderr
    rec = loaded(shop)
    assert not rec.get("contracts") and [x["about"] for x in rec["reasons"]] == ac(1, 2, 3, 4)


def test_c6_what_waited_on_a_dropped_part_waits_on_who_took_its_criteria(shop):
    give = ["--give", "AC-05=a", "--give", "AC-06=c", "--drop", "AC-07=x", "--drop", "AC-08=x"]
    record_by_part(shop, C_AFTER_B)
    r = drop(shop, "b", *give)
    assert r.returncode == 0 and "the part `c` waits on a now" in r.stdout, r.stdout + r.stderr
    rec = loaded(shop)
    assert [p["depends"] for p in rec["parts"]] == [[], ["a"], ["a"]]
    assert rec["parts"][1]["criteria"] == [] and rec["parts"][1]["status"] == "dropped: no time"


def test_c6_a_drop_that_makes_a_cycle_is_refused(shop):
    # `a` waits on `c`, which waits on `b`: who takes what `b` had may not be `a`.
    record_by_part(shop, C_AFTER_B, ("AC-04 | - | active |", "AC-04 | c | pending |"),
                   ("AC-08 | a | pending |", "AC-08 | - | active |"))
    before = registry_tip(shop)
    give = [x for n in range(5, 8) for x in ("--give", "AC-%02d=a" % n)] + ["--drop", "AC-08=x"]
    refused(shop, drop(shop, "b", *give), "the dependencies are a cycle")
    assert registry_tip(shop) == before


@pytest.mark.parametrize("flag", [("--give", "AC-09=b"), ("--drop", "AC-09=x"), ("--reason", "x")])
def test_c6_the_flags_of_a_drop_go_with_nothing_else(shop, flag):
    record_by_part(shop)
    before = registry_tip(shop)
    refused(shop, daw(shop, "part", TICKET, "c", "--status", "active", *flag), "--give", "dropped: ")
    assert registry_tip(shop) == before
    raw(shop, TICKET, BY_REPOSITORY)
    before = registry_tip(shop)
    refused(shop, daw(shop, "part", TICKET, "acme/web", "--status", "dropped: x", *flag), "--give",
            "split by part")
    assert registry_tip(shop) == before


def test_c6_the_rules_are_asked_again_on_the_tip_the_drop_lands_on(shop, monkeypatch):
    """Another clone finishes `b` while this one gives it a criterion."""
    dt = tickets()
    import daw_split
    record_by_part(shop)
    real, moved = dt._push, []

    def push(root, remote, sha):
        if not moved:
            moved.append(sha)
            record_by_part(shop, ("| a | pending |", "| a | done |"))
        return real(root, remote, sha)
    monkeypatch.setattr(dt, "_push", push)
    with pytest.raises(dt.Failed) as why:
        daw_split.drop(str(shop), TICKET, "c", "dropped: no time",
                       ["AC-09=b", "AC-10=b", "AC-11=b"], [], None)
    assert moved and "not another open part" in str(why.value), why.value
    assert loaded(shop)["parts"][2]["status"] == "pending"


def test_c6_no_writer_drops_a_part_with_its_criteria_in_it(shop):
    """`daw_tickets.part` writes a status and nothing else, so it drops no part."""
    dt = tickets()
    record_by_part(shop)
    before = registry_tip(shop)
    with pytest.raises(dt.Failed) as why:
        dt.part(str(shop), TICKET, "b", "dropped: no time")
    assert "its criteria" in str(why.value) and registry_tip(shop) == before


@pytest.mark.parametrize("letter,status,said", [
    ("z", "dropped: x", "a, b, c"), ("FEAT-009b", "dropped: x", "a, b, c"),
    ("b", "dropped:", "not pending, active, done"), ("b", "merged", "not pending, active, done"),
    ("b", "dropped: a | b", "`|`")])
def test_c6_what_is_no_part_or_no_status_is_refused(shop, letter, status, said):
    record_by_part(shop)
    before = registry_tip(shop)
    refused(shop, daw(shop, "part", TICKET, letter, "--status", status), said)
    assert registry_tip(shop) == before


# One contract is corrected once, in the row every part reads

def correct(root, *more, name="catalog api"):
    return daw(root, "contract", TICKET, name, *more)


def test_c6_a_contract_is_corrected_in_the_one_row_every_part_reads(shop):
    record_by_part(shop, ("AC-08 | a | pending |", "AC-08 | a | done |"))
    r = correct(shop, "--shape", "GET /catalog -> [{id}]", "--test", "tests/test_api.py::test_ids",
                "--reason", "the name is the page's")
    assert r.returncode == 0, r.stderr
    for said in ("FEAT-009a owns it", "FEAT-009b uses it, and is done", "FEAT-009c uses it\n"):
        assert said in r.stdout, r.stdout
    assert registry_text(shop, TICKET) == SPLIT_RECORD.replace(
        "AC-08 | a | pending |", "AC-08 | a | done |").replace(
        "| GET /catalog -> [{id, name}] | a | tests/test_catalog.py::test_shape |",
        "| GET /catalog -> [{id}] | a | tests/test_api.py::test_ids |") + (
        "\n\n## Reasons\n\n| About | Reason | By |\n|-------|--------|----|\n"
        "| catalog api | the name is the page's | %s |" % ME)
    before = registry_tip(shop)
    refused(shop, correct(shop, "--shape", "GET /catalog -> [{id}]", "--reason", "again"),
            "says so already")
    assert registry_tip(shop) == before


def test_c6_each_part_reads_the_contract_as_it_was_corrected(shop):
    assert split(shop, plan_of_eleven()).returncode == 0
    assert correct(shop, "--shape", "GET /v2", "--reason", "it moved").returncode == 0
    for ticket in ("FEAT-009a", "FEAT-009b", "FEAT-009c"):
        r = daw(shop, "notes", ticket)
        assert r.returncode == 0 and "| catalog api | GET /v2 | a |" in r.stdout, r.stderr


@pytest.mark.parametrize("args,said", [
    (("--reason", "x"), "--shape, --owner or --test"), (("--shape", "s"), "--reason"),
    (("--shape", "s", "--reason", " "), "--reason is empty"),
    (("--shape", "a | b", "--reason", "x"), "--shape has a `|`"),
    (("--owner", "z", "--reason", "x"), "`z` is not an open part of FEAT-009"),
    (("--owner", "c", "--reason", "x"), "`c` is not an open part of FEAT-009"),
    (("--test", "tests/test_api.py", "--reason", "x"), "is not `path::name`")])
def test_c6_a_correction_that_says_nothing_or_breaks_the_record_is_refused(shop, args, said):
    record_by_part(shop, *B_ALONE)
    before = registry_tip(shop)
    refused(shop, correct(shop, *args), said)
    assert registry_tip(shop) == before


def test_c6_only_a_person_corrects_a_contract_that_is_there(shop, monkeypatch):
    record_by_part(shop)
    before = registry_tip(shop)
    new = ("--shape", "s", "--reason", "x")
    refused(shop, correct(shop, *new, name="orders api"), "no contract `orders api`", "catalog api")
    monkeypatch.setenv("DAW_RUN_TICKET", TICKET)
    refused(shop, correct(shop, *new), "a run", "a person")
    monkeypatch.delenv("DAW_RUN_TICKET")
    assert registry_tip(shop) == before
    raw(shop, TICKET, BY_REPOSITORY)
    refused(shop, correct(shop, *new), "is not split by part")
