"""#156 (P3, #267): DEFINE decides the size of a ticket, once, with its PRD.

Over `split.criteria` or `split.modules`, the split is shown in the box that
approves the PRD. The person takes it, corrects it or keeps the ticket whole
with `daw split <ID> --keep "<why>"`; a run splits alone and writes why. The
edge DEFINE to PLAN is refused until one of the two is there, by the helper and
by the hook. One test walks the whole flow of #156, from DEFINE to the end
of the parent. Every test runs on local bare repositories, with the fake `gh`
and `az` of `fakecli.py` and the fake tool of `tests/fixtures/`: no model, no network.
"""
import hashlib
import json
import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from blockers_kit import (ROOT, SCRIPTS, branch, env, git, raw,  # noqa: E402,F401
                          registry_text, registry_tip, repo)
from fakecli import FakeCLI  # noqa: E402
from test_split_parts import (CHANGE, HERE, TICKET, ac, born, classify, daw, family_next,  # noqa: E402
                              forge, judge, loaded, part, plan_of_eleven, split, state_of, write,
                              write_plan)

RULES = os.path.join(ROOT, "daw", "rules", "define.instructions.md")
PROPOSAL = CHANGE + "/proposal.md"
WHY = "the catalog and its orders go live on one day"


# ── What DEFINE writes, and the edges out of it ──────────────────────────────

def proposal(modules="- Modules: catalog, orders", more=""):
    return """# Change FEAT-009: the catalog

| Field | Value |
|-------|-------|
| Ticket | FEAT-009 |
| Define loops | 0 |
| Loops since last human decision | 0 |

## Why
The shop has no catalog, and its orders are taken by phone.

## Goals
- A person buys with no call.

## What Changes
- The shop shows its products and takes orders.

## Out of Scope
- The payments.

## Dependencies
- None.

## Risks and Mitigations
- A product can run out: the order says so.

## Impact
- Affected specs: catalog, orders
%s
%s""" % (modules, more)


def requirements(count, name="catalog", first=1):
    """A capability whose `count` criteria start at AC-<first>, five for each
    requirement, with its NFR."""
    out = ["## ADDED Requirements", ""]
    for n in range(first, first + count):
        if (n - first) % 5 == 0:
            out += ["### Requirement: FR-%02d list %d" % ((n - first) // 5 + 1, n),
                    "THE shop SHALL list the products of page %d." % n, ""]
        out += ["#### Scenario: AC-%02d page %d" % (n, n),
                "- **%s** a person asks for page %d" % ("IF" if n == first else "WHEN", n),
                "- **THEN** THE shop SHALL show %d products" % n, ""]
    return "\n".join(out + [
        "### Requirement: NFR-01 speed", "THE shop SHALL show a page in under 2 seconds.", ""])


def defined(root, count=11, ticket=TICKET, change=CHANGE, first=1, **said):
    write(root, {change + "/proposal.md": proposal(**said).replace(TICKET, ticket),
                 change + "/specs/catalog/spec.md": requirements(count, first=first)})


def validated(root, change=CHANGE, *more):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate_prd.py"), change,
                           "--tier", "FEAT", *more], capture_output=True, text=True,
                          cwd=str(root))


def rows(r, rule):
    return [line for line in r.stdout.splitlines() if rule + ":" in line]


def transition(root, *args):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "transition.py"), "--graph",
                           os.path.join(ROOT, "daw", "rules", "transition-graph.json"), "--write",
                           *args], capture_output=True, text=True, cwd=str(root))


def to_plan(root):
    return transition(root, "--to", "PLAN", "--gate", "define", "--action", "defined: approved")


def in_define(tmp_path, config=None, autonomy=None):
    clone = repo(tmp_path, "shop", config=config)
    born(clone)
    r = classify(clone, TICKET, "--tier", "FEAT", "--title", "the catalog",
                 *(["--autonomy", autonomy] if autonomy else []))
    assert r.returncode == 0, r.stderr
    return clone


@pytest.fixture()
def shop(tmp_path, env):
    """FEAT-009 in DEFINE on its branch, with no change yet."""
    return in_define(tmp_path)


def reason_of(root):
    """The reason the proposal says, as its one reader reads it."""
    import daw_change
    with open(os.path.join(str(root), PROPOSAL), encoding="utf-8") as fh:
        return daw_change.scope_of(fh.read())["kept"]


def journal(root, kind):
    with open(os.path.join(str(root), "daw", "tickets", TICKET, "journal.jsonl")) as fh:
        return [rec for rec in map(json.loads, fh) if rec.get("record") == kind]


def on_branch(root, ticket=TICKET):
    """The state of `ticket` as its branch has it on origin: a pause leaves the
    branch, and the checkout with it."""
    origin = git(root, "config", "remote.origin.url")
    return json.loads(git(origin, "show", "feat/%s-the-page:daw/tickets/%s/state.json"
                          % (ticket, ticket)))


def refused(r, *said):
    assert r.returncode == 2 and r.stdout == "" and "Traceback" not in r.stderr, r.stdout + r.stderr
    for text in said:
        assert text in r.stderr, "%r is not in: %s" % (text, r.stderr)


# ── C3: the split is part of the PRD's approval, with no second question ─────

def boxes():
    with open(RULES, encoding="utf-8") as fh:
        text = fh.read()
    return text, re.findall(r"```\n(┌.*?┘)\n```", text, re.S)


def test_c3_the_split_is_in_the_box_that_approves_the_prd_and_nothing_else_asks():
    text, drawn = boxes()
    assert "Scope Check" not in text and "Do you want to split it" not in text
    approval, = [b for b in drawn if "DEFINE — PRD Approved" in b]
    assert "Split:" in approval and "daw split --check" in approval
    assert approval.count("?") == 1, "the box asks more than once:\n" + approval
    # Over a limit the same one line asks for both, and offers the other two answers.
    both, = re.findall(r"```\n(│  → Do you approve.*?)```", text, re.S)
    assert both.count("?") == 1 and "correct" in both and "keep it whole" in both, both
    scope = text[text.index("### For FEAT — mandatory assessment"):text.index(
        "### Split Protocol")]
    for command in ("--from .daw-work/plan.json --check", '--keep "<their reason>"',
                    "no further question"):
        assert command in scope, command
    assert "┌" not in scope, "the size has a box of its own"


@pytest.mark.parametrize("count,modules,said,silent", [
    (11, "catalog, orders", "Limits passed: 11 acceptance criteria, over the 7 of `split.criteria`\n",
     "split.modules"),
    (4, "catalog, orders, stock, mail", "Limits passed: 4 modules (catalog, orders, stock, mail), "
     "over the 3 of `split.modules`\n", "split.criteria"),
    (4, "catalog", "Limits passed: none\n", "over the")])
def test_c3_the_box_of_a_split_says_which_limits_are_passed(shop, count, modules, said, silent):
    defined(shop, count, modules="- Modules: " + modules)
    before = registry_tip(shop)
    plan = {"why": "two ships", "contracts": [],
            "flow": {"part": "b", "test": "tests/test_shop.py::test_buy"},
            "parts": [part("a", ac(*range(1, 3))), part("b", ac(*range(3, count + 1)), ["a"],
                                                        reason="they are one screen")]}
    r = split(shop, plan, "--check")
    assert r.returncode == 0 and said in r.stdout, r.stdout + r.stderr
    assert silent not in r.stdout, r.stdout
    assert registry_tip(shop) == before


def test_c3_the_box_says_when_the_prd_does_not_name_its_modules(shop):
    defined(shop, modules="")
    r = split(shop, plan_of_eleven(), "--check")
    assert r.returncode == 0 and "does not say which modules it touches" in r.stdout, r.stderr


def test_c3_the_split_of_an_approved_prd_ends_with_the_pause_to_take(shop):
    defined(shop)
    assert validated(shop).returncode == 0
    r = split(shop, plan_of_eleven())
    assert r.returncode == 0, r.stderr
    last = r.stdout.splitlines()[-1]
    action = re.search(r'--to IDLE --action "([^"]+)" --write', last).group(1)
    assert action == "pause: split into FEAT-009a, FEAT-009b, FEAT-009c", last
    # Once split it goes to no PLAN, whatever the limits say: its parts do.
    refused(to_plan(shop), "FEAT-009a, FEAT-009b, FEAT-009c")
    r = transition(shop, "--to", "IDLE", "--action", action)
    assert r.returncode == 0, r.stderr
    assert on_branch(shop)["phase"] == "IDLE"


# The size, as DEFINE says it and the validator counts it

@pytest.mark.parametrize("modules,said", [
    ("", "does not say which modules"), ("- Modules:", "says nothing"),
    ("- Modules: [module, …]", "still the template's"), ("- Modules: catalog, , mail", "empty name"),
    ("- Modules: catalog, [module]", "empty name"), ("- Modules: catalog, `Catalog`", "twice"),
    ("- Modules: catalog\n- Modules: mail", "two `Modules:` lines"),
    ("- Modules: catalog,\n  orders", "goes on over the next one"),
    ("- Modules:\n  - catalog\n  - orders", "goes on over the next one"),
    ("```\n- Modules: catalog\n```", "does not say which modules"),
    ("\n## Notes\n- Modules: catalog", "does not say which modules")])
def test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact(shop, modules, said):
    defined(shop, 4, modules=modules)
    row, = rows(validated(shop, CHANGE), "F-PRD-08")
    assert "❌" in row and said in row and "- Modules: <name>, <name>" in row, row


def test_c3_the_modules_are_read_as_a_person_writes_them(shop):
    import daw_change
    for line in ("- Modules: the catalog, `orders`, mail.", "* **Modules:** the  catalog, orders, mail",
                 "- modules : the catalog, orders, mail\n\n- Risk: none"):
        said = daw_change.scope_of(proposal(modules=line))
        assert said["modules"] == ["the catalog", "orders", "mail"], line
    assert daw_change.scope_of("## Why\n\n- Modules: catalog\n")["modules"] is None


def test_c3_only_define_asks_for_the_modules_and_never_of_a_fix(shop):
    """`daw verify` validates again a ticket long past DEFINE: its answer stays."""
    defined(shop, 4, modules="")
    path = os.path.join(str(shop), "daw", "tickets", TICKET, "state.json")
    state = state_of(shop, TICKET)
    for phase, mark in (("DEFINE", "❌"), ("CODE", "✅")):
        write(shop, {"daw/tickets/%s/state.json" % TICKET: json.dumps(dict(state, phase=phase))})
        assert mark in rows(validated(shop, CHANGE, "--check"), "F-PRD-08")[0], phase
    write(shop, {"daw/tickets/%s/state.json" % TICKET: "{"})
    assert "❌" in rows(validated(shop, CHANGE, "--check"), "F-PRD-08")[0], "unknown is no CODE"
    os.unlink(path)
    import validate_prd
    said = []
    parsed = {"proposal": proposal(modules=""), "sections": {}, "requirements": [], "files": []}
    parsed["sections"] = {name: "- x" for name in validate_prd.CHANGE_REQUIRED}
    validate_prd._judge_change(parsed, "FIX", lambda *row: said.append(row), lambda *row: None,
                               lambda *row: None, [], str(shop), "FIX-001")
    assert "Modules" not in str(said), said


def test_c3_a_change_of_no_ticket_and_a_prd_in_one_file_are_judged(shop):
    alone = "openspec/changes/tidy-up"
    defined(shop, 8, change=alone, modules="")
    r = validated(shop, alone)
    assert "✅" in rows(r, "F-PRD-08")[0] and "over the 7" in warning(r), r.stdout + r.stderr
    for name, said in (("FEAT-090", "the PRD's approval shows the split"),
                       ("FEAT-090a", "the split of its parent decided")):
        prd = "docs/daw/prd/prd-%s.md" % name
        write(shop, {prd: "# PRD\n" + "".join("- AC-%02d (FR-01): WHEN asked, THE shop SHALL answer.\n"
                                              % n for n in range(1, 9))})
        assert "8 acceptance criteria" in warning(validated(shop, prd)), name
        assert said in warning(validated(shop, prd)), name


def warning(r):
    found = rows(r, "W-PRD-06")
    return found[0] if found else None


def test_c3_the_validator_names_the_limit_passed_and_the_persons_reason(shop):
    defined(shop, 7, modules="- Modules: catalog, orders, mail")
    r = validated(shop)
    assert r.returncode == 0 and warning(r) is None, r.stdout
    defined(shop, 8, modules="- Modules: catalog, orders, mail, stock")
    r = validated(shop)
    assert r.returncode == 0, "the size is no FAIL: the PRD is shown as passed beside its split"
    assert "8 acceptance criteria, over the 7 of `split.criteria`" in warning(r), warning(r)
    assert "4 modules (catalog, orders, mail, stock), over the 3 of `split.modules`" in warning(r)
    assert "the PRD's approval shows the split" in warning(r)
    assert daw(shop, "split", TICKET, "--keep", WHY).returncode == 0
    assert "a person keeps the ticket whole: " + WHY in warning(validated(shop))
    defined(shop, 8, more="- Kept whole: nobody said this")
    assert "opens nothing" in warning(validated(shop)), warning(validated(shop))


def test_c3_the_limits_are_the_organizations(tmp_path, env):
    shop = in_define(tmp_path, config="version: 2\nsplit:\n  criteria: 20\n  modules: 1\n")
    defined(shop)
    r = validated(shop)
    assert "split.criteria" not in warning(r) and "over the 1 of `split.modules`" in warning(r)
    refused(to_plan(shop), "2 modules (catalog, orders), over the 1 of `split.modules`")
    defined(shop, modules="- Modules: catalog")
    assert warning(validated(shop)) is None
    assert to_plan(shop).returncode == 0


# The gate on DEFINE to PLAN

def test_c3_a_prd_under_both_limits_goes_to_plan_as_before(shop):
    defined(shop, 7, modules="- Modules: catalog, orders, mail")
    assert validated(shop).returncode == 0
    r = to_plan(shop)
    assert r.returncode == 0 and state_of(shop, TICKET)["phase"] == "PLAN", r.stderr


@pytest.mark.parametrize("count,modules,said", [
    (8, "catalog", "8 acceptance criteria, over the 7 of `split.criteria`"),
    (4, "catalog, orders, mail, stock", "over the 3 of `split.modules`")])
def test_c3_over_either_limit_the_helper_refuses_plan_naming_both_answers(shop, count, modules, said):
    defined(shop, count, modules="- Modules: " + modules)
    assert validated(shop).returncode == 0
    refused(to_plan(shop), said, "daw.py split FEAT-009 --from <plan.json>",
            "daw.py split FEAT-009 --keep")
    assert state_of(shop, TICKET)["phase"] == "DEFINE"


def planned(root, **more):
    """(old, new) of the edge DEFINE to PLAN of the ticket in `root`."""
    old = state_of(root, TICKET)
    entry = dict({"timestamp": "2099-01-01T00:00:00Z", "from": "DEFINE", "to": "PLAN",
                  "tier": old["tier"], "ticket": TICKET, "action": "defined", "what": "openspec",
                  "specs": "daw", "graph": old["graph"], "steps": old["steps"]}, **more)
    return old, dict(old, phase="PLAN", gates={"define": True}, history=old["history"] + [entry])


def test_c3_over_a_limit_the_hook_refuses_plan_too(shop):
    defined(shop)
    assert validated(shop).returncode == 0
    path = os.path.join(str(shop), "daw", "tickets", TICKET, "state.json")
    # The hook refuses the write of a ticket's state first; what it asks of the
    # edge has to hold without that.
    vt = judge()
    vt.ticket_folder_write_denied = lambda *args: None
    graph = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
    old, new = planned(shop)

    def hook():
        return vt.decide_pre(path, graph, "Write", {"file_path": path, "content": json.dumps(new)},
                             [path], repo=str(shop))
    assert "over the 7 of `split.criteria`" in (hook() or ""), hook()
    assert daw(shop, "split", TICKET, "--keep", WHY).returncode == 0
    assert validated(shop).returncode == 0
    assert hook() is None, hook()


def test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides(shop):
    defined(shop)
    vt = judge()

    def gate(**more):
        old, new = planned(shop)
        entry = new["history"][-1]
        for key, value in more.items():
            (entry if key in ("to", "passed") else new)[key] = value
        return vt.scope_undecided(str(shop), old, new)
    for tier in ("FEATURE", "FEAT", "DOC", "TASK"):
        assert gate(tier=tier), tier
    for other in ({"tier": "FIX"}, {"tier": "BUG"}, {"tier": "DISCOVERY"}, {"what": None},
                  {"ticket": "FEAT-009a"}, {"ticket": "PROJ-12"}, {"to": "IDLE"}, {"gates": {}},
                  {"passed": [{"gate": "define", "reason": "it owes none"}]}):
        assert gate(**other) is None, other
    # What is not known is no ticket under the limits.
    defined(shop, 4, modules="")
    assert "does not say which modules" in gate()
    defined(shop, 4)
    assert gate() is None
    record = os.path.join(str(shop), "daw", "tickets", TICKET, "config.json")
    os.unlink(record)
    assert "cannot be read" in gate()


# The person keeps it whole

def test_c3_the_persons_reason_is_in_the_prd_and_opens_plan_once_validated(shop):
    defined(shop)
    assert validated(shop).returncode == 0
    before = registry_tip(shop)
    r = daw(shop, "split", TICKET, "--keep", WHY)
    assert r.returncode == 0, r.stderr
    assert "validate_prd.py %s --tier FEAT` again before PLAN" % CHANGE in r.stdout, r.stdout
    with open(os.path.join(str(shop), PROPOSAL), encoding="utf-8") as fh:
        text = fh.read()
    assert text == proposal(modules="- Modules: catalog, orders\n- Kept whole: " + WHY)
    kept, = journal(shop, "kept")
    assert kept["digest"] == hashlib.sha256(WHY.encode()).hexdigest()
    assert kept["by"] == "Tess T <tess@example.test>" and kept["at"] and kept["ticket"] == TICKET
    assert registry_tip(shop) == before, "it is written in the checkout only"
    # The approval was of the text before it.
    refused(to_plan(shop), "define")
    assert validated(shop).returncode == 0
    r = to_plan(shop)
    assert r.returncode == 0 and state_of(shop, TICKET)["phase"] == "PLAN", r.stderr


def test_c3_another_reason_takes_the_place_of_the_first(shop):
    defined(shop)
    for why in ("the first reason", WHY):
        assert daw(shop, "split", TICKET, "--keep", why).returncode == 0
        assert reason_of(shop) == why
    assert len(journal(shop, "kept")) == 2


def test_c3_the_rest_of_the_proposal_keeps_its_bytes(shop):
    defined(shop)
    path = os.path.join(str(shop), PROPOSAL)
    with open(path, "rb") as fh:
        text = fh.read().rstrip().replace(b"\n", b"\r\n")
    with open(path, "wb") as fh:
        fh.write(text)
    assert daw(shop, "split", TICKET, "--keep", WHY).returncode == 0
    with open(path, "rb") as fh:
        now = fh.read()
    assert now == text + b"\r\n- Kept whole: " + WHY.encode() + b"\r\n"


def test_c3_a_line_nobody_gave_opens_nothing(shop):
    """The line alone is one a run could write: the journal says who kept it."""
    defined(shop, more="- Kept whole: " + WHY)
    assert validated(shop).returncode == 0
    refused(to_plan(shop), "`Kept whole` line is not one `daw split --keep` wrote")
    assert daw(shop, "split", TICKET, "--keep", "another reason").returncode == 0
    defined(shop, more="- Kept whole: " + WHY)
    assert validated(shop).returncode == 0
    refused(to_plan(shop), "`Kept whole` line is not one")


@pytest.mark.parametrize("more,said", [
    (("--keep", " "), "the reason of --keep is empty"),
    (("--keep", "a\n- Modules: one"), "the reason of --keep has a `|`, a newline"),
    (("--keep", "a | b"), "the reason of --keep has a `|`"),
    (("--keep", "<why>"), "still the template's"),
    (("--keep", WHY, "--check"), "--keep says that FEAT-009 is not split"),
    (("--keep", WHY, "--from", ".daw-work/plan.json"), "--keep says that FEAT-009 is not split")])
def test_c3_a_reason_that_is_none_is_refused(shop, more, said):
    defined(shop)
    write_plan(shop, plan_of_eleven())
    refused(daw(shop, "split", TICKET, *more), said)
    assert reason_of(shop) is None and journal(shop, "kept") == []


def test_c3_what_cannot_be_kept_whole_is_refused(shop, tmp_path, monkeypatch):
    def no(*said, ticket=TICKET):
        refused(daw(shop, "split", ticket, "--keep", WHY), *said)
        assert journal(shop, "kept") == []
    no("has no OpenSpec change")
    defined(shop, 4)
    no("is under both limits (4 criteria, 2 modules)")
    defined(shop, 11, modules="")
    no("does not say which modules")
    defined(shop)
    no("is a part of a split ticket", ticket="FEAT-009a")
    no("is not a ticket ID", ticket="PROJ-9")
    no("FEAT-010 is not in DEFINE in this checkout", ticket="FEAT-010")
    monkeypatch.setenv("DAW_RUN_TICKET", TICKET)
    no("this is a run", "a person's")
    monkeypatch.delenv("DAW_RUN_TICKET")
    state = state_of(shop, TICKET)
    for change, said in (({"phase": "PLAN"}, "is not in DEFINE in this checkout (PLAN)"),
                         ({"tier": "FIX"}, "the size of FEAT-009 is not asked")):
        write(shop, {"daw/tickets/%s/state.json" % TICKET: json.dumps(dict(state, **change))})
        no(said)
    write(shop, {"daw/tickets/%s/state.json" % TICKET: json.dumps(state)})
    outside = tmp_path / "proposal.md"
    path = os.path.join(str(shop), PROPOSAL)
    os.rename(path, str(outside))
    os.symlink(str(outside), path)
    no("through a symlink")
    assert outside.read_text() == proposal()
    os.unlink(path)
    defined(shop)
    assert split(shop, plan_of_eleven()).returncode == 0
    no("is split already")


def test_c3_a_reason_the_journal_cannot_witness_is_not_in_the_prd(shop, monkeypatch):
    import daw_split
    defined(shop)
    real = daw_split.daw_state.ticket_journal_path
    monkeypatch.setattr(daw_split.daw_state, "ticket_journal_path",
                        lambda *args: os.path.join(real(*args), "not", "a", "folder"))
    with pytest.raises(daw_split.Failed) as why:
        daw_split.keep(str(shop), TICKET, WHY)
    assert "stays as it was" in str(why.value), why.value
    with open(os.path.join(str(shop), PROPOSAL), encoding="utf-8") as fh:
        assert fh.read() == proposal()


# ── C4: a run over a limit splits alone, and the record says how and why ─────

FAKE = os.path.join(ROOT, "tests", "fixtures", "fake_tool.py")


def headless(tmp_path, root, *commands):
    """`daw run FEAT-009` with a fake `claude`: the fake tool of
    `tests/fixtures/`, which records its prompt, and then each of `commands`,
    as the agent of DEFINE would run them. `SESSION` in one is the session its
    prompt names. What the run said, and its prompt."""
    bindir, log = tmp_path / "bin", tmp_path / "log"
    bindir.mkdir(exist_ok=True)
    stub = bindir / "claude"
    stub.write_text("""#!%s
import re, subprocess, sys
subprocess.run([sys.executable, %r], check=True)
said = re.search(r"--session (run-[A-Za-z0-9._-]+)", open(%r).read())
for argv in %r:
    argv = [said.group(1) if a == "SESSION" and said else a for a in argv]
    subprocess.run([sys.executable] + argv, stdin=subprocess.DEVNULL)
""" % (sys.executable, FAKE, str(log / "stdin.txt"), [list(c) for c in commands]))
    stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DAW_", "FAKE_TOOL_"))}
    env.update(PATH=str(bindir) + os.pathsep + env.get("PATH", ""), FAKE_TOOL_LOG=str(log))
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "daw.py"), "run", TICKET, "--repo",
                        str(root)], capture_output=True, text=True, cwd=str(root), env=env,
                       timeout=120)
    return r, (log / "stdin.txt").read_text()


def graph():
    return os.path.join(ROOT, "daw", "rules", "transition-graph.json")


SPLITS = ([os.path.join(SCRIPTS, "validate_prd.py"), CHANGE, "--tier", "FEAT"],
          [os.path.join(SCRIPTS, "daw.py"), "split", TICKET, "--from", ".daw-work/plan.json"],
          [os.path.join(SCRIPTS, "transition.py"), "--graph", graph(), "--write", "--session",
           "SESSION", "--to", "IDLE", "--action", "pause: split into FEAT-009a, FEAT-009b, FEAT-009c"])


@pytest.mark.parametrize("autonomy", ["step-by-step", "autopilot"])
def test_c4_a_run_over_a_limit_ends_split_and_paused_with_nothing_asked(tmp_path, env, autonomy):
    shop = in_define(tmp_path, autonomy=autonomy)
    defined(shop)
    write_plan(shop, plan_of_eleven())
    r, prompt = headless(tmp_path, shop, *SPLITS)
    assert r.returncode == 0, r.stdout + r.stderr
    text = registry_text(shop, TICKET)
    assert "- Split: headless: 11 criteria, over the 7 of a ticket\n" in text, text
    assert [p["ticket"] for p in loaded(shop)["parts"]] == ["FEAT-009a", "FEAT-009b", "FEAT-009c"]
    st = on_branch(shop)
    assert st["phase"] == "IDLE" and st.get("parked") is None and st.get("owner") is None, st
    assert st["history"][-1]["action"].startswith("pause: split into FEAT-009a")
    said = r.stdout + r.stderr
    assert "ended complete" in said and "parked" not in said, said
    assert "is split by part (a, b, c)" in r.stdout and "family_next.py FEAT-009" in r.stdout, said
    assert "is closed" not in r.stdout
    assert journal(shop, "park") == []


def test_c4_the_prompt_of_define_says_to_split_with_no_question(tmp_path, shop):
    defined(shop)
    _, prompt = headless(tmp_path, shop)
    for said in ("split.criteria", "split.modules", "split FEAT-009 --from .daw-work/plan.json",
                 "with no question", "--session run-", "`--keep`"):
        assert said in prompt, "%r is not in:\n%s" % (said, prompt)


def test_c4_only_a_ticket_whose_size_is_asked_is_told_to_split(monkeypatch, tmp_path):
    import daw_run
    told = {}
    for ticket, phase, tier in ((TICKET, "DEFINE", "FEAT"), ("TASK-001", "DEFINE", "TASK"),
                                ("FEAT-009a", "DEFINE", "FEAT"), ("FIX-001", "DEFINE", "FIX"),
                                (TICKET, "PLAN", "FEAT")):
        state = {"what": "openspec", "tier": tier, "phase": phase}
        told[ticket, phase] = bool(daw_run.split_note(ticket, phase, state, "run-1"))
    assert told == {(TICKET, "DEFINE"): True, ("TASK-001", "DEFINE"): True,
                    ("FEAT-009a", "DEFINE"): False, ("FIX-001", "DEFINE"): False,
                    (TICKET, "PLAN"): False}


def test_c4_a_run_that_does_not_split_gets_no_plan_and_cannot_keep_it_whole(tmp_path, shop):
    """The gate holds when the tool does not do what its prompt says."""
    defined(shop)
    validate, _, _ = SPLITS
    keep = [os.path.join(SCRIPTS, "daw.py"), "split", TICKET, "--keep", WHY]
    plan = [os.path.join(SCRIPTS, "transition.py"), "--graph", graph(), "--write", "--session",
            "SESSION", "--to", "PLAN", "--gate", "define", "--action", "defined"]
    r, _ = headless(tmp_path, shop, validate, keep, plan)
    with open(os.path.join(str(shop), ".daw-work", "runs", TICKET + "-1.log")) as fh:
        log = fh.read()
    assert "this is a run, and to keep a ticket whole over a limit is a person's" in log, log
    refusal = log[log.index("daw-transition: "):]
    assert "over the 7 of `split.criteria`" in refusal and "daw.py split FEAT-009 --from" in refusal
    assert "--keep" not in refusal, refusal
    assert on_branch(shop)["phase"] == "DEFINE" and journal(shop, "kept") == []


def test_c4_a_run_that_finds_its_ticket_closed_says_so(tmp_path, shop, monkeypatch):
    import daw_run
    import daw_tickets
    assert daw_run.ended(str(shop), TICKET) == "FEAT-009 is closed; the run ends."
    defined(shop)
    assert split(shop, plan_of_eleven()).returncode == 0
    assert "family_next.py FEAT-009" in daw_run.ended(str(shop), TICKET)

    def cannot(*args, **kw):
        raise daw_tickets.Failed("git did not answer")
    monkeypatch.setattr(daw_tickets, "load", cannot)
    assert "git did not answer" in daw_run.ended(str(shop), TICKET)


# The pause that announces a split has the split as its proof

def paused(root, action, frm="DEFINE", ticket=TICKET, **more):
    vt = judge()
    old = dict(state_of(root, TICKET), phase=frm, ticket=ticket, **more)
    entry = {"timestamp": "2099-01-01T00:00:00Z", "from": frm, "to": "IDLE", "tier": old["tier"],
             "ticket": ticket, "action": action}
    new = dict(old, phase="IDLE", tier=None, ticket=None, what=None, gates={},
               history=old["history"] + [entry])
    return vt.family_split_pause_missing(str(root), old, new)


def test_c4_a_pause_that_announces_a_split_nobody_wrote_is_refused(shop, monkeypatch):
    action = "pause: split into FEAT-009a, FEAT-009b"
    refused(transition(shop, "--to", "IDLE", "--action", action), "does not have that split",
            "daw.py split FEAT-009 --from")
    assert paused(shop, action) and paused(shop, "Paused : Split into two")
    # Every other pause asks nothing, and so does a ticket with no such record.
    assert paused(shop, "pause: until Monday") is None
    assert paused(shop, "pause: split the work with Ana") is None
    assert paused(shop, action, frm="PLAN") is None
    assert paused(shop, action, what=None) is None
    assert paused(shop, action, ticket="PROJ-12") is None
    assert paused(shop, action, ticket="FEAT-009a") is None
    defined(shop)
    assert split(shop, plan_of_eleven()).returncode == 0
    assert paused(shop, action) is None
    import daw_tickets

    def cannot(*args, **kw):
        raise daw_tickets.Failed("git did not answer")
    monkeypatch.setattr(daw_tickets, "load", cannot)
    assert "git did not answer" in paused(shop, action)


# ── The whole flow of #156: one PRD, its parts, and the end of the parent ────

def worked(root, ticket, count, first):
    """A part from CLASSIFY to PLAN with the criteria of its row, and back on
    `main`. More modules than one ticket takes: its size was decided already."""
    r = classify(root, ticket)
    assert r.returncode == 0, r.stderr
    change = "openspec/changes/%s-page" % ticket.lower()
    defined(root, count, ticket=ticket, change=change, first=first,
            modules="- Modules: catalog, orders, mail, stock")
    r = validated(root, change)
    assert r.returncode == 0, r.stdout
    assert "the split of its parent decided the size" in rows(r, "W-PRD-06")[0]
    git(root, "add", "openspec")
    git(root, "commit", "-q", "-m", "docs: the change of %s" % ticket)
    r = to_plan(root)
    assert r.returncode == 0 and state_of(root, ticket)["phase"] == "PLAN", r.stderr
    git(root, "checkout", "-q", "main")


def test_c4_the_whole_flow_from_one_prd_to_the_end_of_its_parent(shop, tmp_path, monkeypatch):
    defined(shop)
    assert validated(shop).returncode == 0
    refused(to_plan(shop), "over the 7 of `split.criteria`")
    plan = plan_of_eleven()
    plan["parts"][2]["depends"] = ["b"]
    shown = split(shop, plan, "--check")
    done = split(shop, plan)
    assert done.returncode == 0 and "used by b, c" in done.stdout, done.stderr
    assert done.stdout.splitlines()[:-1] == shown.stdout.splitlines()[:-1], "not what was approved"
    git(shop, "add", "openspec")
    git(shop, "commit", "-q", "-m", "docs: the change")
    action = re.search(r'--action "([^"]+)"', done.stdout).group(1)
    assert transition(shop, "--to", "IDLE", "--action", action).returncode == 0
    assert git(shop, "rev-parse", "--abbrev-ref", "HEAD") == "main"

    # `a` is next, and it is worked as a ticket, which asks its size no more.
    forge(tmp_path, monkeypatch)
    assert "NEXT: part `a`, FEAT-009a in %s" % HERE in family_next(shop).stdout
    worked(shop, "FEAT-009a", 4, first=1)
    said = family_next(shop).stdout
    assert "part `b`, FEAT-009b" not in said, "`a` has not merged:\n" + said

    # `a` merged: `b` is next, and `c` waits for it.
    forge(tmp_path, monkeypatch, "feat/FEAT-009a-the-page")
    assert daw(shop, "part", TICKET, "a", "--status", "done").returncode == 0
    said = family_next(shop).stdout.split("NEXT:")[1]
    assert "part `b`, FEAT-009b" in said and "FEAT-009c" not in said, said

    # `c` is dropped once `b` takes what it had, and `b` is worked with it.
    gone = ("part", TICKET, "c", "--status", "dropped: no time")
    refused(daw(shop, *gone), "AC-09, AC-10, AC-11")
    r = daw(shop, *gone, *[x for n in (9, 10, 11) for x in ("--give", "AC-%02d=b" % n)])
    assert r.returncode == 0, r.stderr
    worked(shop, "FEAT-009b", 7, first=5)

    # The parent ends with its last part, and not before.
    def resume():
        return transition(shop, "--resume", TICKET)
    refused(resume(), "FEAT-009b")
    forge(tmp_path, monkeypatch, "feat/FEAT-009a-the-page", "feat/FEAT-009b-the-page")
    assert daw(shop, "part", TICKET, "b", "--status", "done").returncode == 0
    # Merged, it waits for the check of its parts together (#280).
    refused(resume(), "merged, not checked yet", "daw.py whole FEAT-009")
    import daw_tickets
    daw_tickets._rewrite(str(shop), TICKET, lambda rec: dict(rec, closed="2026-12-30T00:00:00Z"),
                         "checked")
    assert "ready to close" in family_next(shop).stdout
    r = resume()
    assert r.returncode == 0 and state_of(shop, TICKET)["phase"] == "DEFINE", r.stderr
    refused(to_plan(shop), "its parts")
    r = transition(shop, "--to", "IDLE", "--action", "abandon: its parts are over")
    assert r.returncode == 0, r.stderr
    rec = loaded(shop)
    assert [(p["status"], len(p["criteria"])) for p in rec["parts"]] == [
        ("done", 4), ("done", 7), ("dropped: no time", 0)]


def test_c8_a_part_on_azure_devops_waits_for_its_own_merge_too(shop, tmp_path, monkeypatch):
    defined(shop)
    plan = plan_of_eleven()
    for row in plan["parts"]:
        row["repo"] = "acme/web/shop"
    assert split(shop, plan).returncode == 0

    def az(*heads):
        return FakeCLI(tmp_path, monkeypatch).add("gh").add("az", {"repos pr list": {
            "out": json.dumps([{"pullRequestId": 40 + n, "status": "completed",
                                "mergeStatus": "succeeded", "sourceRefName": "refs/heads/" + head}
                               for n, head in enumerate(heads)])}})
    az("feat/FEAT-009-the-page", "feat/FEAT-009b-the-page")
    refused(daw(shop, "part", TICKET, "a", "--status", "done"), "FEAT-009a")
    cli = az("feat/FEAT-009a-the-page")
    r = daw(shop, "part", TICKET, "a", "--status", "done")
    assert r.returncode == 0 and "#40" in r.stdout, r.stderr
    said = family_next(shop).stdout.split("NEXT:")[1]
    assert "part `b`, FEAT-009b" in said and cli.calls("gh") == [], said
