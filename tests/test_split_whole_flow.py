"""#157 (P4, #282): the test of the whole flow, from the plan of a split to its close.

The parts of a ticket may each pass their own tests and not fit together. So its plan names one
more test, `flow`, and the last part that carries it: `daw split` writes both in the record,
`daw whole` runs that test too, and the parent closes only once it is met. When it alone fails,
what its part took opens again. Here the four parts of #157 are walked as one: a split, its parts
merged, the check, the part it opens and the close. Every test runs on local bare repositories and
the fake `gh` of `fakecli.py`, with no model and no network.
"""
import json
import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from blockers_kit import DAW, env, git, raw, record, registry_tip, repo  # noqa: E402,F401
from fakecli import FakeCLI  # noqa: E402
from test_split_whole import (CONFIG, HERE, PYTEST, REASON, THERE, TICKET, WHOLE,  # noqa: E402
                              Shop, change, module, on_forge, opened, parts_record, row, walk,
                              write)

FLOW = "tests/test_flow.py::test_buy"
A, B, C = ("tests/test_catalog.py::test_price", "tests/test_orders.py::test_total",
           "tests/test_mail.py::test_mail")
PRD = "openspec/changes/feat-009-shop"
PRICE = "def price():\n    return %s\n"
# What each part ships, with its own test, which is green on its own branch and on `main`: the
# catalog gives a text and the orders add up numbers, and only who buys finds out.
SHIPS = {
    "a": {"catalog.py": PRICE % "'10'",
          "tests/test_catalog.py": "from catalog import price\n\n\ndef test_price():\n"
                                   "    assert int(price()) == 10\n"},
    "b": {"orders.py": "def total(price, many):\n    return price * many\n",
          "tests/test_orders.py": "from orders import total\n\n\ndef test_total():\n"
                                  "    assert total(10, 2) == 20\n"},
    "c": {"mail.py": "def mail(total):\n    return 'you owe %s' % total\n",
          "tests/test_mail.py": "from mail import mail\n\n\ndef test_mail():\n"
                                "    assert mail(20) == 'you owe 20'\n",
          "tests/test_flow.py": "from catalog import price\nfrom mail import mail\n"
                                "from orders import total\n\n\ndef test_buy():\n"
                                "    assert mail(total(price(), 2)) == 'you owe 20'\n"}}
OF = {"a": {"AC-01": A}, "b": {"AC-02": B}, "c": {"AC-03": C}}


def part(letter, criteria, depends=(), **more):
    return dict({"part": letter, "repo": HERE, "criteria": list(criteria), "uses": [],
                 "depends": list(depends), "ships": "what %s ships" % letter}, **more)


def plan(**more):
    """`c` is the last one: it waits on `b`, which waits on `a`."""
    return dict({"why": "too big", "contracts": [], "flow": {"part": "c", "test": FLOW},
                 "parts": [part("a", ["AC-01"]), part("b", ["AC-02"], "a"),
                           part("c", ["AC-03"], "b")]}, **more)


class Walked(Shop):
    """A shop with its PRD in the checkout, a ticket born in its registry, and nothing merged."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.mp, self.merges = tmp_path, monkeypatch, {HERE: []}
        monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(pytest.__file__)))
        self.root = repo(tmp_path, "shop", CONFIG % json.dumps(PYTEST))
        write(self.root, {".gitignore": ".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n"
                                        "__pycache__/\n"})
        self.commit(change("feat-009-shop", {"AC-01": None, "AC-02": None, "AC-03": None}))
        record(self.root, TICKET, parts=[("shop", "active")])
        self.cli = FakeCLI(tmp_path, monkeypatch)
        on_forge(self.cli, "https://github.com/acme/")
        self.forge()

    def daw(self, *args):
        return subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True,
                              cwd=str(self.root))

    def split(self, what, *more, ticket=TICKET):
        write(self.root, {".daw-work/plan.json": json.dumps(what)})
        return self.daw("split", ticket, "--from", ".daw-work/plan.json", *more)

    def works(self, letter):
        """The part is merged with what it ships and its own change, and it is done."""
        self.ends(letter, SHIPS[letter], OF[letter])

    def rec(self):
        return module("daw_tickets").parse(self.text(), "r.md")


@pytest.fixture()
def walked(tmp_path, env, monkeypatch):
    return Walked(tmp_path, monkeypatch)


# ── C3: the parts' own tests pass and the whole flow's fails: it does not close ──────────────

def test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent(walked):
    """From the plan to the close, by the commands a person runs."""
    shown = walked.split(plan(), "--check")
    assert shown.returncode == 0 and FLOW in shown.stdout, shown.stdout + shown.stderr
    done = walked.split(plan())
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[:-1] == shown.stdout.splitlines()[:-1]
    assert "\n- Flow: c: %s\n" % FLOW in walked.text()
    for letter in "abc":
        walked.works(letter)

    # Nobody checked it yet, and what is missing says the flow as it says a criterion.
    err = walked.refused("AC-03 has no result", "flow has no result from acme/shop yet",
                         more=["--close"])
    assert len([line for line in err.splitlines() if line.startswith("- ")]) == 4, err
    assert "flow has no result from acme/shop yet" in walk(walked).stdout

    # Each part's own test is green, and together they do not sell.
    at = walked.head
    r = walked.whole()
    assert r.returncode == 1, r
    assert "- flow: not met: failed (%s)" % FLOW in r.stdout and "'you owe 1010'" in r.stdout, r
    assert "FEAT-009 stays open" in r.stdout and "flow is not met in acme/shop" in r.stdout
    text, merges = walked.text(), "a#40, b#41, c#42"
    assert text.endswith(REASON + opened("d", at, "flow failed (%s)" % FLOW) + WHOLE + "".join(
        row(what, test, result, at, merges) for what, test, result in (
            ("AC-01", A, "met"), ("AC-02", B, "met"), ("AC-03", C, "met"),
            ("flow", FLOW, "not met: failed")))), text
    assert "\n- Closed: " not in text and "1010" not in text
    # What the last part took opens again, with the flow, and nothing else does.
    assert "| b | acme/shop | FEAT-009b | AC-02 | a | done |\n" in text
    assert ("| c | acme/shop | FEAT-009c | - | b | done |\n"
            "| d | acme/shop | FEAT-009d | AC-03 | - | active |\n") in text
    assert "\n- Flow: d: %s\n- Opened by the check: d\n" % FLOW in text
    walked.refused("`d` is active", more=["--close"])

    # The part it opened mends it: the next check closes the parent.
    walked.ends("d", {"catalog.py": PRICE % "10"}, OF["c"])
    r = walked.whole()
    assert r.returncode == 0 and "FEAT-009 is closed" in r.stdout, r
    assert row("flow", FLOW, "met", walked.head, merges + ", d#43") in walked.text()
    assert "\n- Closed: " in walked.text() and "ready to close" in walk(walked).stdout


def test_c3_the_whole_flow_that_keeps_failing_stops_as_a_criterion_does(walked):
    """The third time no part opens: the record says why, and the parent is asked to be parked."""
    assert walked.split(plan()).returncode == 0
    for letter in "abc":
        walked.works(letter)
    for letter in "de":
        r = walked.whole()
        assert r.returncode == 1 and "the part `%s`" % letter in r.stdout, r
        assert "takes AC-03, and carries the test of the whole flow." in r.stdout, r.stdout
        walked.ends(letter, {letter + ".txt": "it mends nothing\n"}, OF["c"])
    assert walked.whole().returncode == 1
    text = walked.text()
    assert "- Opened by the check: d, e\n- Stopped: the check opened 2 parts already (d, e), and no " \
        "more: not met with the parts together at %s: flow failed (%s)\n" % (
            walked.head[:12], FLOW) in text, text
    assert "\n- Flow: e: %s\n" % FLOW in text and "FEAT-009f" not in text
    # Nothing else is not met, and it stays open for the flow alone.
    err = walked.refused("flow is not met in acme/shop: failed (%s)" % FLOW, "FEAT-009 is stopped",
                         more=["--close"])
    assert "AC-0" not in err, err

    walked.commit({"catalog.py": PRICE % "10"})
    walked.forge()
    assert walked.whole().returncode == 0
    assert "\n- Closed: " in walked.text() and "Stopped" not in walked.text()


def test_c3_a_flow_nobody_wrote_is_missing_and_keeps_it_open(walked):
    assert walked.split(plan()).returncode == 0
    for letter in "abc":
        walked.ends(letter, {k: v for k, v in SHIPS[letter].items() if "flow" not in k}, OF[letter])
    at = walked.head
    assert walked.whole().returncode == 1
    assert row("flow", FLOW, "not met: missing", at, "a#40, b#41, c#42") in walked.text()
    assert opened("d", at, "flow missing (%s)" % FLOW) in walked.text()


# The plan names it, and the last part carries it

LAST = "does not wait on %s: the last part carries it"
PLANS = {
    "no flow": ({"flow": None}, "`flow` of the plan is not an object"),
    "a flow with no part": ({"flow": {"test": FLOW}}, "`flow` of the plan has no `part`"),
    "a flow with a key of its own": ({"flow": {"part": "c", "test": FLOW, "why": "x"}},
                                     "`flow` of the plan has the key `why`"),
    "a flow of no part": ({"flow": {"part": "z", "test": FLOW}}, "`Flow` is `<part>: <path::name>`, "
                                                                 "and `z` is not a part"),
    "a test that names none": ({"flow": {"part": "c", "test": "tests/test_flow.py"}},
                               "the test of `Flow`, `tests/test_flow.py`, is not `path::name`"),
    "a test that writes a row": ({"flow": {"part": "c", "test": FLOW + "\n| d |"}},
                                 "`test` of `flow` of the plan has a `|`, a newline"),
    "the first part carries it": ({"flow": {"part": "a", "test": FLOW}}, LAST % "`b`, `c`"),
    "one in the middle carries it": ({"flow": {"part": "b", "test": FLOW}}, LAST % "`c`"),
    "the last letter does not wait": ({"parts": [part("a", ["AC-01"]), part("b", ["AC-02"]),
                                                 part("c", ["AC-03"], "b")]}, LAST % "`a`"),
}


@pytest.mark.parametrize("name", PLANS)
def test_c3_a_plan_whose_flow_is_not_the_last_parts_is_refused(walked, name):
    more, said = PLANS[name]
    before = registry_tip(walked.root)
    r = walked.split(plan(**more))
    assert r.returncode == 2 and said in r.stderr and "Traceback" not in r.stderr, r
    assert registry_tip(walked.root) == before


def test_c3_only_a_doc_ticket_is_split_with_no_test_of_the_whole_flow(walked):
    without = plan()
    del without["flow"]
    before = registry_tip(walked.root)
    r = walked.split(without)
    assert r.returncode == 2 and "the plan has no `flow`" in r.stderr and "last part" in r.stderr, r
    assert registry_tip(walked.root) == before

    dt = module("daw_tickets")
    for ticket in ("DOC-012", "DOC-013"):
        raw(walked.root, ticket, dt.render({
            "id": ticket, "title": "a manual", "tier": "DOC", "created": "2026-01-01T00:00:00Z",
            "created-by": "T <t@t>", "parts": [{"repo": "shop", "depends": [], "status": "active"}]}))
        write(walked.root, {path.replace("feat-009", ticket.lower()): text for path, text in change(
            "feat-009-shop", {"AC-01": None, "AC-02": None, "AC-03": None}).items()})
    assert walked.split(without, ticket="DOC-012").returncode == 0
    # One that names it is held to the same rules.
    first = plan(flow={"part": "a", "test": FLOW})
    r = walked.split(first, ticket="DOC-013")
    assert r.returncode == 2 and LAST % "`b`, `c`" in r.stderr, r
    assert walked.split(plan(), ticket="DOC-013").returncode == 0


def test_c3_the_notes_of_the_part_that_carries_it_say_its_test_and_no_others_do(walked):
    assert walked.split(plan()).returncode == 0
    r = walked.daw("notes", "FEAT-009c")
    assert r.returncode == 0 and "\n## Flow\n\nFEAT-009c carries the test of the whole flow, `%s`" \
        % FLOW in r.stdout, r
    assert r.stdout.index("## Flow") < r.stdout.index("## Criteria")
    assert "Flow" not in walked.daw("notes", "FEAT-009b").stdout


# A part that is dropped hands it on

def said(part, test=FLOW):
    return "- Flow: %s: %s\n" % (part, test)


def handed(rows, letter, *gone, whole=""):
    """The record by part of `rows` once its part `letter`, which takes one criterion that is
    given up, or every one to the part `gone` names, is dropped."""
    dt, split = module("daw_tickets"), module("daw_split")
    assert hasattr(dt, "FLOW"), "the record names no test of the whole flow"
    rec = dt.parse(parts_record(*rows, said=said(letter), more=whole), "r.md")
    row, = [p for p in rec["parts"] if p["part"] == letter]
    to = {c: gone[0] for c in row["criteria"]} if gone else {}
    new = split._dropped_from(rec, letter, "dropped: no time", to,
                              {} if gone else {c: "no use" for c in row["criteria"]}, None, 7, "T")
    return dt.parse(dt.render(new, "r.md"), "r.md"), split._drop_said(rec, new, letter)


NEXT = {
    # The last of the open ones: no other waits on it, directly or through a part that is over.
    "the last open part": ((("a", HERE, "AC-01", "-", "pending"), ("b", HERE, "AC-02", "a", "pending"),
                            ("c", HERE, "AC-03", "b", "pending")), ["a"], "b", ["a"]),
    "the one that waits, whatever its letter": (
        (("a", HERE, "AC-01", "b", "pending"), ("b", HERE, "AC-02", "-", "pending"),
         ("c", HERE, "AC-03", "a, b", "pending")), ["b"], "a", ["b"]),
    "and it does not wait twice": (
        (("a", HERE, "AC-01", "-", "pending"), ("b", HERE, "AC-02", "a", "pending"),
         ("c", HERE, "AC-03", "d", "pending"), ("d", HERE, "AC-04", "b", "pending")),
        ["a"], "d", ["b"]),
    # Through one that is over, which merged before the one it waited on: `a` has to wait by itself.
    "through one that is over": (
        (("a", HERE, "AC-01", "b", "pending"), ("b", HERE, "AC-02", "d", "done"),
         ("c", HERE, "AC-03", "a", "pending"), ("d", HERE, "AC-04", "-", "active")),
        ["d"], "a", ["b", "d"]),
    # Of several the last letter, which waits on the others from then on.
    "of several the last letter": (
        (("a", HERE, "AC-01", "-", "active"), ("b", THERE, "AC-02", "-", "pending"),
         ("c", HERE, "AC-03", "a, b", "pending")), ["a"], "b", ["a"]),
    "an open part before a done one": (
        (("a", HERE, "AC-01", "-", "active"), ("b", HERE, "AC-02", "-", "done"),
         ("c", HERE, "AC-03", "a, b", "pending")), ["a"], "a", []),
    # With none open, a done one that takes a criterion, where the test is if there is one there.
    "a done part of the same repository": (
        (("a", "Acme/Shop", "AC-01", "-", "done"), ("b", THERE, "AC-02", "-", "done"),
         ("c", HERE, "AC-03", "a, b", "pending")), [], "a", []),
    "a done part of another": (
        (("a", HERE, "-", "-", "dropped: no"), ("b", THERE, "AC-02", "-", "done"),
         ("c", HERE, "AC-03", "b", "pending")), [], "b", []),
}


@pytest.mark.parametrize("name", NEXT)
def test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left(name):
    rows, gives, taker, depends = NEXT[name]
    rec, lines = handed(rows, "c", *gives)
    assert rec["flow"] == {"part": taker, "test": FLOW}
    assert [p["depends"] for p in rec["parts"] if p["part"] == taker] == [depends]
    assert "the part `%s` carries the test of the whole flow now, %s" % (taker, FLOW) in lines


def test_c3_a_done_part_left_with_no_criterion_does_not_take_the_flow_over():
    rows = (("a", HERE, "AC-01", "-", "done"), ("b", HERE, "-", "a", "done"),
            ("c", HERE, "AC-02", "-", "active"))
    dt, split = module("daw_tickets"), module("daw_split")
    rec = dt.parse(parts_record(*rows, said=said("c") + "- Opened by the check: c\n"), "r.md")
    new = split._dropped_from(rec, "c", "dropped: no", {}, {"AC-02": "no use"}, None, 7, "T")
    assert new["flow"]["part"] == "a"


def test_c3_with_no_part_left_to_carry_it_the_flow_goes_with_what_came_of_it():
    results = WHOLE + row("AC-01", A, "met", "1" * 40, "b#41") + row(
        "flow", FLOW, "not met: failed", "1" * 40, "b#41")
    rec, lines = handed((("a", HERE, "-", "-", "dropped: no"), ("b", HERE, "AC-01", "-", "done")),
                        "b", whole=results)
    assert "flow" not in rec and [r["criterion"] for r in rec["whole"]] == ["AC-01"]
    assert "the test of the whole flow, %s, goes with it: no part is left to carry it" % FLOW in lines


def test_c3_the_part_that_carries_it_is_the_last_one_after_any_drop(walked):
    """`c` waited on `a` through `b` alone: with `b` dropped, it waits on `a` by itself."""
    assert walked.split(plan()).returncode == 0
    r = walked.daw("part", TICKET, "b", "--status", "dropped: no time", "--drop", "AC-02=no use")
    assert r.returncode == 0 and "the part `c` waits on a now" in r.stdout, r
    assert "whole flow" not in r.stdout
    rec = walked.rec()
    assert rec["flow"] == {"part": "c", "test": FLOW} and rec["parts"][2]["depends"] == ["a"]
    # And the last one: the one that is left carries it, with a command.
    r = walked.daw("part", TICKET, "c", "--status", "dropped: no time", "--give", "AC-03=a")
    assert r.returncode == 0 and "the part `a` carries the test of the whole flow now" in r.stdout, r
    assert walked.rec()["flow"]["part"] == "a"


# Where it runs, and with which command

ROWS = (("a", HERE, "AC-01", "-", "done"), ("b", HERE, "AC-02", "a", "done"))
ACROSS = ROWS + (("c", THERE, "AC-03", "b", "done"),)
MERGED = "a#40, b#41, c#40"


@pytest.fixture()
def shop(walked):
    """`a` and `b` merged here, with the flow's test, and `c` merged in the other repository."""
    for letter in "ab":
        walked.land("feat/FEAT-009%s-it" % letter, dict(
            change("archive/2026-12-2%s-feat-009%s-it" % ("ab".index(letter), letter), OF[letter]),
            **SHIPS[letter]))
    walked.commit(dict(SHIPS["c"], **{"catalog.py": PRICE % "10"}))
    walked.merged("feat/FEAT-009c-it", "c" * 40, THERE)
    walked.forge()
    return walked


def test_c3_the_flow_of_another_repository_is_asked_there_and_kept(shop):
    """It is not run here: this checkout may not have its test."""
    raw(shop.root, TICKET, parts_record(*ACROSS, said=said("c")))
    r = shop.whole()
    assert r.returncode == 0 and "- flow:" not in r.stdout, r
    assert "AC-03 has no result from acme/web" in r.stdout
    assert "flow has no result from acme/web yet" in r.stdout and "| flow |" not in shop.text()

    # Once it answered, its row is kept, and what is not met there keeps the parent open.
    theirs = row("AC-03", C, "met", "d" * 40, MERGED, THERE)
    for result in ("not met: failed", "met"):
        flow = row("flow", FLOW, result, "d" * 40, MERGED, THERE)
        raw(shop.root, TICKET, parts_record(*ACROSS, said=said("c")) + WHOLE + theirs + flow)
        r = shop.whole()
        assert r.returncode == 0 and shop.text().endswith(theirs + flow), r
        assert ("\n- Closed: " in shop.text()) == (result == "met")
        assert ("flow is not met in acme/web: failed" in r.stdout) == (result != "met")


def test_c3_the_flow_carried_here_is_asked_here_whatever_another_answered(shop):
    """It was handed on from the other repository: its answer is not this part's."""
    rows = ROWS + (("c", THERE, "AC-03", "-", "done"),)
    raw(shop.root, TICKET, parts_record(*rows, said=said("b")) + WHOLE
        + row("AC-03", C, "met", "d" * 40, MERGED, THERE)
        + row("flow", FLOW, "not met: failed", "d" * 40, MERGED, THERE))
    shop.refused("flow has no result from acme/shop yet", more=["--close"])
    r = shop.whole()
    assert r.returncode == 0 and "FEAT-009 is closed" in r.stdout, r
    assert shop.text().count("| flow |") == 1
    assert shop.text().endswith(row("flow", FLOW, "met", shop.head, MERGED))


def test_c3_the_commit_of_the_check_counts_the_criteria_and_not_the_flow(shop):
    raw(shop.root, TICKET, parts_record(*ROWS, said=said("b")))
    shop.commit({"catalog.py": PRICE % "'10'"})
    shop.forge()
    assert shop.whole().returncode == 1
    origin = git(shop.root, "config", "remote.origin.url")
    assert "FEAT-009 whole: 2 of 2 criteria met" in git(origin, "log", "-1", "--format=%s",
                                                       "daw/tickets")


def test_c3_a_flow_that_changed_while_the_tests_ran_is_not_written_over(shop):
    """What ran is not the test the record names any more."""
    raw(shop.root, TICKET, parts_record(*ROWS, said=said("b")))
    whole, after = module(), parts_record(*ROWS, said=said("b", A))
    real = whole.result_of

    def result_of(*args):
        raw(shop.root, TICKET, after)
        return real(*args)
    shop.mp.setattr(whole, "result_of", result_of)
    code, out, err = shop.here()
    assert (code, out) == (2, "") and "its parts changed" in err, err
    assert shop.text() == after


RUNNER = """import sys
open(".daw-work/ran", "a").write(" ".join(sys.argv[1:]) + "\\n")
"""
SPEC = "# Spec\n\n## Block 1 — the shop\n\n**Required tests**:\n- `%s` (%s)\n"


@pytest.mark.parametrize("marks, level", [
    ({"b": "e2e", "c": "integration"}, "e2e"),   # its own part says it first
    ({"a": "integration"}, "integration"),       # it took the flow over, and did not mark it again
    ({"a": "integration", "c": "e2e"}, "e2e"),   # then who marked it last
    ({}, "local")])
def test_c3_the_flow_runs_once_with_the_command_of_the_level_a_spec_marks(shop, marks, level):
    rows = ROWS + (("c", HERE, "AC-03", "-", "done"),)
    shop.merges[HERE] += [dict(shop.merges[HERE][1], number=42, headRefName="feat/FEAT-009c-it")]
    levels = "".join("    %s:\n      paths: [\"tests/**\"]\n      command: %s\n"
                     "      select: \"{tests}\"\n"
                     % (name, json.dumps("%s runner.py %s" % (sys.executable, name)))
                     for name in ("integration", "e2e"))
    shop.commit(dict({"docs/daw/specs/spec-FEAT-009%s.md" % p: SPEC % (FLOW, to)
                      for p, to in marks.items()}, **{
        "runner.py": RUNNER, ".daw/config.yml":
            CONFIG % json.dumps("%s runner.py local" % sys.executable) + "  levels:\n" + levels}))
    shop.forge()
    raw(shop.root, TICKET, parts_record(*rows, said=said("b")))
    write(shop.root, {".daw-work/ran": ""})
    r = shop.whole()
    assert row("flow", FLOW, "met", shop.head, "a#40, b#41, c#42") in shop.text(), r
    with open(os.path.join(str(shop.root), ".daw-work", "ran"), encoding="utf-8") as fh:
        ran = fh.read().splitlines()
    assert [line for line in ran if "buy" in line] == ["%s %s" % (level, FLOW)], ran


# What an agent reads to write a plan

def test_c3_the_documents_say_a_plan_that_daw_split_takes():
    split = module("daw_split")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def text(path):
        with open(os.path.join(root, *path.split("/")), encoding="utf-8") as fh:
            return fh.read()
    shown = json.loads(re.search(r"^\*\*The plan\*\* is a JSON file:\n\n```json\n(.*?)\n```$",
                                 text("docs/TICKET-RECORDS.md"), re.M | re.S).group(1))
    for what in (shown, json.loads(re.search(r"^The plan:\n\n(.*?)\n\n", split.__doc__,
                                             re.M | re.S).group(1))):
        taken = [c for p in what["parts"] for c in p["criteria"]]
        assert what["flow"] and split.faults(what, taken, 7) == []
    rule = re.search(r"^### Split Protocol\n(.*?)^### ", text("daw/rules/define.instructions.md"),
                     re.M | re.S).group(1)
    assert "**The test of the whole flow**" in rule and "`flow`" in rule
    assert "waits, directly or through others, on every other" in " ".join(rule.split())
