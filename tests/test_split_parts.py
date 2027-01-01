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
        {"phase": "DEFINE", "tier": "FEATURE", "ticket": ticket, "autonomy": autonomy,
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
        faulty(parts=plan_of_eleven()["parts"] + [part("d", [])]), "the part `d` takes no criterion"),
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
    """What P2 writes when it drops: the count still adds up, so nothing of the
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
    rec = {"id": TICKET, "title": "t", "tier": "FEATURE", "created-by": "T <t@t>",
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


@pytest.mark.parametrize("status,said", [("dropped: no time", "cannot be dropped"),
                                         ("merged", "not pending, active, done")])
def test_c2_a_letter_is_not_dropped_and_takes_only_a_status(shop, status, said):
    assert split(shop, plan_of_eleven()).returncode == 0
    before = registry_tip(shop)
    r = daw(shop, "part", TICKET, "b", "--status", status)
    assert r.returncode == 2 and said in r.stderr, r.stderr
    assert registry_tip(shop) == before


@pytest.mark.parametrize("name", [HERE, "d", "FEAT-009b"])
def test_c2_daw_part_names_the_letters_when_it_is_given_another_name(shop, name):
    assert split(shop, plan_of_eleven()).returncode == 0
    before = registry_tip(shop)
    r = daw(shop, "part", TICKET, name, "--status", "active")
    assert r.returncode == 2 and "`%s`" % name in r.stderr and "a, b, c" in r.stderr, r.stderr
    assert registry_tip(shop) == before


# ── C7: what was written before is read as before ────────────────────────────

BY_REPOSITORY = """# FEAT-009: split across repositories

- Tier: FEATURE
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
                        prd, "--tier", "FEATURE", "--check"],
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


# ── Until P2, a reader by repository refuses a record by part, saying so ─────

NOT_YET = "FEAT-009 is split by part (a, b, c)"


def test_c7_the_walk_over_repositories_refuses_a_record_by_part(shop, tmp_path, monkeypatch):
    assert split(shop, plan_of_eleven()).returncode == 0
    cli = FakeCLI(tmp_path, monkeypatch).add("gh", {})
    r = family_next(shop)
    assert r.returncode == 2 and NOT_YET in r.stderr and r.stdout == "", r.stdout + r.stderr
    assert cli.calls("gh") == []


def test_c7_a_ticket_that_waits_on_one_split_by_part_keeps_waiting(shop, tmp_path, monkeypatch):
    record(shop, "FEAT-002", by=[TICKET])
    assert split(shop, plan_of_eleven()).returncode == 0
    FakeCLI(tmp_path, monkeypatch).add("gh", {ASKED: {"out": merged("feat/FEAT-009-x")}})
    import daw_blockers
    got = daw_blockers.blocked(str(shop), "FEAT-002")
    assert got["state"] == "refused" and NOT_YET in got["blockers"][0]["reason"], got
    # Nor is a new link to it written.
    record(shop, "FEAT-003")
    r = daw(shop, "block", "FEAT-003", "--by", TICKET)
    assert r.returncode == 2 and NOT_YET in r.stderr, r.stderr


def test_c7_the_list_says_unknown_for_its_rows_and_shows_every_other_ticket(shop):
    record(shop, "FEAT-002")
    assert split(shop, plan_of_eleven()).returncode == 0
    branch(shop, TICKET, "CODE")
    rows = listed(shop, TICKET)
    assert [(r["repo"], r["status"], r["phase"]) for r in rows] == [
        (HERE, "active", "unknown"), (HERE, "pending", "unknown"), (HERE, "pending", "unknown")]
    assert all(NOT_YET in r["unknown"] for r in rows), rows
    assert [r["unknown"] for r in listed(shop, "FEAT-002")] == [None]


def test_c7_verify_gives_no_verdict_on_it_and_judges_a_parts_branch_as_before(shop):
    assert split(shop, plan_of_eleven()).returncode == 0
    (verdict, reason), = family_checks(shop, TICKET)
    assert verdict == "NO VERDICT" and NOT_YET in reason
    assert family_checks(shop, "FEAT-009a") == [("PASS", "its record has no split: not a family")]


def test_c7_a_park_works_and_says_that_no_row_shows_it(tmp_path, env):
    import test_park as park
    _, clone = park.open_ticket(tmp_path)
    raw(clone, park.TICKET, SPLIT_RECORD.replace("FEAT-009", park.TICKET) + "\n")
    before = registry_tip(clone)
    r = park.daw(clone, "park", park.TICKET, "--question", "Which currency?")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FEAT-007 is split by part (a, b, c)" in r.stderr, r.stderr
    assert park.state(clone)["parked"]["reason"] == "question"
    assert registry_tip(clone) == before


def test_c7_the_pause_of_a_split_takes_either_record_as_its_proof(shop):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "vt_split_parts", os.path.join(SCRIPTS, "validate-transition.py"))
    vt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vt)
    hist = [{"timestamp": "2026-08-06T10:00:00Z", "from": "CLASSIFY", "to": "DEFINE",
             "action": "x", "tier": "FEATURE", "ticket": TICKET}]
    old = {"phase": "DEFINE", "tier": "FEATURE", "ticket": TICKET, "gates": {}, "history": hist}
    new = dict(old, phase="IDLE", tier=None, ticket=None, history=hist + [
        {"timestamp": "2026-08-06T10:02:00Z", "from": "DEFINE", "to": "IDLE", "tier": "FEATURE",
         "ticket": TICKET, "action": "pause: multirepo split into acme/api, acme/web"}])
    assert vt.family_split_pause_missing(str(shop), old, new) is not None
    assert split(shop, plan_of_eleven()).returncode == 0
    assert vt.family_split_pause_missing(str(shop), old, new) is None
