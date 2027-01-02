"""#157 (P1, #279; P2, #280; P3, #281): `daw whole <ID>` asks a split ticket's PRD of the
parts together.

On the default branch, with every part merged, it runs the test of each criterion,
writes what came of it in `## Whole` of the record and, when every criterion has a
result that is met, `Closed`. `--close` closes from what is recorded, and until then
the ticket is merged, not checked yet, for the gate, the walk and `daw run`. What is
not met opens one more part, twice at most, and then the ticket is parked. Every test
runs on local bare repositories and the fake `gh` of `fakecli.py`, with no model and
no network.
"""
import importlib
import io
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from blockers_kit import (DAW, SCRIPTS, branch, env, git, on_forge, raw, record,  # noqa: E402,F401
                          registry_text, registry_tip, repo)
from fakecli import FakeCLI  # noqa: E402

TICKET = "FEAT-009"
HERE, THERE = "acme/shop", "acme/web"
A, B = "tests/test_catalog.py::test_list", "tests/test_orders.py::test_order"
A2 = "tests/test_catalog.py::test_empty"
CONFIG = """version: 2
tests:
  local:
    command: %s
    select: "{tests}"
    timeout-minutes: 1
    paths: ["tests/**"]
"""
PYTEST = "%s -m pytest -q -p no:cacheprovider" % sys.executable
OK = "def %s():\n    assert True\n"
BAD = "def %s():\n    assert 'the secret' == 'another'\n"


def module(name="daw_whole"):
    """A module of `daw/scripts/`: without it a failed assertion that says so."""
    assert os.path.isfile(os.path.join(SCRIPTS, name + ".py")), \
        "daw/scripts/%s.py does not exist: nothing looks at the PRD with the parts together" % name
    return importlib.import_module(name)


def write(root, files):
    for path, text in files.items():
        full = os.path.join(str(root), *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)


def change(folder, criteria):
    """The OpenSpec change of a part: `criteria` is `{"AC-01": its test, or None}`."""
    spec = ["## ADDED Requirements", "", "### Requirement: FR-01 the shop", "",
            "The shop SHALL answer.", ""]
    for name, test in criteria.items():
        spec += ["#### Scenario: %s a case" % name, "", "- **WHEN** it is asked",
                 "- **THEN** it answers"] + (["- **TEST** %s" % test] if test else []) + [""]
    return {"openspec/changes/%s/proposal.md" % folder: "## Why\n\nThe shop needs it.\n",
            "openspec/changes/%s/specs/shop/spec.md" % folder: "\n".join(spec)}


def parts_record(*rows, more="", said=""):
    """A record by part: a row is `(letter, repo, criteria, depends, status)`, and
    `said` the header lines under `Split`."""
    count = sum(len([c for c in r[2].split(", ") if c != "-"]) for r in rows)
    return ("# FEAT-009: the shop\n\n- Tier: FEAT\n- Created by: Tess T <tess@example.test>\n"
            "- Created: 2026-01-01T00:00:00Z\n- Criteria: %d\n- Split: approved: too big\n%s\n"
            "| Part | Repo | Ticket | Criteria | Depends on | Status |\n"
            "|------|------|--------|----------|------------|--------|\n" % (count, said)
            + "".join("| %s | %s | FEAT-009%s | %s | %s | %s |\n" % (r[0], r[1], r[0], *r[2:])
                      for r in rows) + more)


DONE = (("a", HERE, "AC-01, AC-02", "-", "done"), ("b", HERE, "AC-03", "a", "done"))
WHOLE = ("\n## Whole\n\n| Criterion | Test | Result | Repo | Commit | Merges |\n"
         "|-----------|------|--------|------|--------|--------|\n")


REASON = "\n## Reasons\n\n| About | Reason | By |\n|-------|--------|----|\n"


def opened(letter, commit, *why):
    """The reason of a part `daw whole` opened: `why` is each criterion and what came of it."""
    return "| %s | not met with the parts together at %s: %s | daw whole |\n" % (
        letter, commit[:12], "; ".join(why))


def row(criterion, test, result, commit, merges="a#40, b#41", slug=HERE):
    return "| %s | %s | %s | %s | %s | %s |\n" % (criterion, test, result, slug, commit, merges)


class Shop:
    """A clone at the tip of its default branch, with the merge of each part."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.mp = tmp_path, monkeypatch
        # The project's runner is pytest itself, wherever this Python has it.
        monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(pytest.__file__)))
        self.root = repo(tmp_path, "shop", CONFIG % json.dumps(PYTEST))
        write(self.root, {".gitignore": ".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n"
                                        "__pycache__/\n"})
        self.merges = {HERE: []}
        # One part's change was archived, and the other's is open yet.
        self.land("feat/FEAT-009a-catalog", dict(
            change("archive/2026-12-20-feat-009a-catalog", {"AC-01": A, "AC-02": A2}),
            **{"tests/test_catalog.py": OK % "test_list" + "\n\n" + OK % "test_empty"}))
        self.land("feat/FEAT-009b-orders", dict(
            change("feat-009b-orders", {"AC-03": B}), **{"tests/test_orders.py": OK % "test_order"}))
        raw(self.root, TICKET, parts_record(*DONE))
        self.cli = FakeCLI(tmp_path, monkeypatch)
        on_forge(self.cli, "https://github.com/acme/")
        self.forge()

    def commit(self, files, message="a change"):
        write(self.root, files)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", message)
        git(self.root, "push", "-q", "origin", "HEAD")
        return self.head

    def land(self, branch, files, slug=HERE):
        """Merge `files` from `branch` into main, as the forge does."""
        git(self.root, "checkout", "-q", "-b", branch)
        self.commit(files)
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "-m", "merge %s" % branch, branch)
        git(self.root, "push", "-q", "origin", "main")
        self.merged(branch, self.head, slug)

    def merged(self, branch, sha, slug=HERE):
        listed = self.merges.setdefault(slug, [])
        listed.append({"number": 40 + len(listed), "headRefName": branch, "state": "MERGED",
                       "mergeCommit": {"oid": sha}})

    @property
    def head(self):
        return git(self.root, "rev-parse", "HEAD")

    def forge(self, **instead):
        """What `gh` answers now; `instead` changes an answer: `repo`, `tip` or `merges`."""
        routes = {"api repos/acme/shop": instead.get(
                      "repo", {"out": json.dumps({"default_branch": "main"})}),
                  "api repos/acme/shop/commits/main": instead.get("tip", {"out": self.head + "\n"})}
        for slug, listed in self.merges.items():
            routes["pr list --repo %s --state merged" % slug] = instead.get(
                "merges", {"out": json.dumps(listed)})
        self.cli.add("gh", routes)

    def whole(self, ticket=TICKET, *more):
        """`daw whole`, as a person runs it; `more` is `--close`."""
        return subprocess.run([sys.executable, DAW, "whole", ticket, *more], capture_output=True,
                              text=True, cwd=str(self.root))

    def here(self, **how):
        """The same, in this process: `(exit code, stdout, stderr)`."""
        out, err = io.StringIO(), io.StringIO()
        code = module().main_whole(str(self.root), TICKET, out=out, err=err, **how)
        return code, out.getvalue(), err.getvalue()

    def refused(self, *said, ticket=TICKET, more=()):
        """It is exit 2, it says each of `said`, and the registry did not move."""
        before = registry_tip(self.root)
        r = self.whole(ticket, *more)
        assert r.returncode == 2 and r.stdout == "", r
        for words in said:
            assert words in r.stderr, "%r is not in: %s" % (words, r.stderr)
        assert registry_tip(self.root) == before
        return r.stderr

    def ends(self, letter, files, criteria):
        """The part `letter` is worked: merged with its change and `files`, and done."""
        ticket = TICKET.lower() + letter
        self.land("feat/%s%s-again" % (TICKET, letter),
                  dict(change("archive/2026-12-30-%s-again" % ticket, criteria), **files))
        self.forge()
        r = subprocess.run([sys.executable, DAW, "part", TICKET, letter, "--status", "done"],
                           capture_output=True, text=True, cwd=str(self.root))
        assert r.returncode == 0, r

    def text(self):
        return registry_text(self.root, TICKET) + "\n"


@pytest.fixture()
def shop(tmp_path, env, monkeypatch):
    return Shop(tmp_path, monkeypatch)


# ── C1: every part merged, every test green: the parent closes ───────────────

def test_c1_every_criterion_met_closes_the_parent_and_records_each(shop):
    before, origin = registry_tip(shop.root), git(shop.root, "config", "remote.origin.url")
    r = shop.whole()
    assert r.returncode == 0, r.stderr
    text = shop.text()
    closed = re.search(r"^- Closed: (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)$", text, re.M)
    assert closed, text
    assert text.replace(closed.group(0) + "\n", "") == parts_record(*DONE) + WHOLE + (
        row("AC-01", A, "met", shop.head) + row("AC-02", A2, "met", shop.head)
        + row("AC-03", B, "met", shop.head))
    # One commit over the tip, in the record alone.
    assert git(origin, "rev-list", "--count", "%s..daw/tickets" % before) == "1"
    assert git(origin, "diff", "--name-only", before, "daw/tickets") == "daw/tickets/FEAT-009.md"
    for said in ("AC-01: met (%s)" % A, "AC-03: met", shop.head[:12], "FEAT-009 is closed"):
        assert said in r.stdout, r.stdout

    # Closed once: it runs nothing and asks the forge nothing any more.
    shop.commit({"tests/test_orders.py": BAD % "test_order"})
    shop.cli.add("gh", {})
    before, asked = registry_tip(shop.root), len(shop.cli.calls("gh"))
    r = shop.whole()
    assert r.returncode == 0 and closed.group(1) in r.stdout, r
    assert registry_tip(shop.root) == before and len(shop.cli.calls("gh")) == asked


def test_c1_a_criterion_that_fails_is_recorded_and_the_parent_stays_open(shop):
    at = shop.commit({"tests/test_orders.py": BAD % "test_order"})
    shop.forge()
    r = shop.whole()
    assert r.returncode == 1, r
    assert shop.text().endswith(WHOLE + (
        row("AC-01", A, "met", at) + row("AC-02", A2, "met", at)
        + row("AC-03", B, "not met: failed", at)))
    # Why is for the terminal, and never for a branch that every clone reads.
    assert "the secret" in r.stdout and "the secret" not in shop.text()
    assert "FEAT-009 stays open" in r.stdout and "AC-03 is not met in acme/shop" in r.stdout
    assert "Closed" not in shop.text()

    # Repaired by the part it opened: the next run replaces its rows, with what it
    # merged since, and closes.
    shop.ends("c", {"tests/test_orders.py": OK % "test_order"}, {"AC-03": B})
    r = shop.whole()
    assert r.returncode == 0, r
    assert shop.text().endswith(WHOLE + "".join(
        row(c, t, "met", shop.head, "a#40, b#41, c#42")
        for c, t in (("AC-01", A), ("AC-02", A2), ("AC-03", B))))
    assert "\n- Closed: " in shop.text()


def test_c1_a_dropped_part_is_asked_nothing_and_its_criteria_are_who_took_thems(shop):
    shop.land("feat/FEAT-009b-more", change("archive/2026-12-21-feat-009b-orders", {
        "AC-01": A, "AC-02": A2, "AC-03": B}))
    git(shop.root, "rm", "-rq", "openspec/changes/feat-009b-orders",
        "openspec/changes/archive/2026-12-20-feat-009a-catalog")
    shop.commit({})
    shop.merges[HERE].pop(0)                     # `a` merged nothing
    shop.forge()
    raw(shop.root, TICKET, parts_record(("a", HERE, "-", "-", "dropped: no time"),
                                        ("b", HERE, "AC-01, AC-02, AC-03", "-", "done")))
    r = shop.whole()
    assert r.returncode == 0, r
    assert row("AC-01", A, "met", shop.head, "b#41, b#42") in shop.text()
    assert "\n- Closed: " in shop.text()


def test_c1_the_rows_of_criteria_no_part_has_go(shop):
    raw(shop.root, TICKET, parts_record(
        *DONE, more=WHOLE + row("AC-01", "x.py::old", "met", "1" * 40)
        + row("AC-03", "x.py::theirs", "met", "1" * 40, slug=THERE)
        + row("AC-07", "x.py::gone", "met", "1" * 40, slug=THERE)))
    assert shop.whole().returncode == 0
    assert "x.py::" not in shop.text() and shop.text().count(shop.head) == 3


# ── With parts in other repositories it records its own rows, and says what is missing

ACROSS = (("a", HERE, "AC-01, AC-02", "-", "done"), ("b", HERE, "AC-03", "a", "done"),
          ("c", THERE, "AC-04", "a", "done"))


def test_c1_with_a_part_in_another_repository_it_records_its_own_and_does_not_close(shop):
    raw(shop.root, TICKET, parts_record(*ACROSS))
    shop.merged("feat/FEAT-009c-page", "c" * 40, THERE)
    shop.forge()
    r = shop.whole()
    assert r.returncode == 0, r
    mine = "".join(row(c, t, "met", shop.head, "a#40, b#41, c#40")
                   for c, t in (("AC-01", A), ("AC-02", A2), ("AC-03", B)))
    assert shop.text() == parts_record(*ACROSS) + WHOLE + mine
    assert "FEAT-009 stays open" in r.stdout and "AC-04" in r.stdout and THERE in r.stdout


def test_c1_the_repository_is_compared_without_case(shop):
    raw(shop.root, TICKET, parts_record(*[(r[0], "Acme/Shop") + r[2:] for r in DONE]))
    shop.merges = {"Acme/Shop": shop.merges[HERE]}
    shop.forge()
    assert shop.whole().returncode == 0
    assert row("AC-03", B, "met", shop.head, slug="Acme/Shop") in shop.text()
    assert "\n- Closed: " in shop.text()


# ── What is refused before a test runs ───────────────────────────────────────

def test_c1_what_has_no_parts_here_is_refused(shop):
    shop.refused("FEAT-010", "no record", ticket="FEAT-010")
    shop.refused("FEAT-009a", "a part", ticket="FEAT-009a")
    shop.refused("not a ticket ID", ticket="../x")
    record(shop.root, "FEAT-008", parts=[("shop", "active")])
    shop.refused("FEAT-008", "not split by part", ticket="FEAT-008")
    raw(shop.root, TICKET, parts_record(*[(r[0], THERE) + r[2:] for r in DONE]))
    shop.refused("no part", HERE, THERE)


@pytest.mark.parametrize("status", ["pending", "active"])
def test_c1_an_open_part_is_refused_with_the_commands_that_end_it(shop, status):
    raw(shop.root, TICKET, parts_record(DONE[0], DONE[1][:4] + (status,)))
    shop.refused("`b`", status, "daw part FEAT-009 b --status done", "family_next.py FEAT-009")


def test_c1_a_part_with_no_merge_is_refused(shop):
    shop.merges[HERE].pop()
    shop.forge()
    shop.refused("no merged pull request names FEAT-009b in acme/shop")


def test_c1_a_part_merged_only_into_another_branch_is_refused(shop):
    git(shop.root, "checkout", "-q", "-b", "side", "HEAD~1")
    side = shop.commit({"side.txt": "x\n"})
    git(shop.root, "checkout", "-q", "main")
    shop.merges[HERE][1]["mergeCommit"]["oid"] = side
    shop.forge()
    shop.refused("FEAT-009b", "#41", "`main`")
    # One of its merges there is enough: a part may have several.
    shop.merged("feat/FEAT-009b-again", shop.head)
    shop.forge()
    assert shop.whole().returncode == 0


def test_c1_a_checkout_that_is_not_the_tip_or_not_clean_is_refused(shop):
    write(shop.root, {"tests/test_orders.py": OK % "test_order" + "\n"})
    shop.refused("tests/test_orders.py", "git stash")
    git(shop.root, "checkout", "-q", "--", ".")
    # A file git does not know is no less an edit, whatever git's own settings show.
    git(shop.root, "config", "status.showUntrackedFiles", "no")
    write(shop.root, {"tests/conftest.py": ""})
    shop.refused("tests/conftest.py")
    os.unlink(os.path.join(str(shop.root), "tests", "conftest.py"))
    write(shop.root, {".daw-work/plan.json": "{}"})          # ignored: no edit
    behind = shop.head
    shop.commit({"README.md": "# on\n"})
    shop.forge()
    git(shop.root, "checkout", "-q", "--detach", behind)
    shop.refused(behind[:12], "git fetch origin", "git checkout main")
    git(shop.root, "checkout", "-q", "main")
    assert shop.whole().returncode == 0


# ── What moves while the tests run ───────────────────────────────────────────

def meanwhile(shop, act):
    """`act()` runs while the first test does."""
    whole, done = module(), []
    real = whole.result_of

    def result_of(*args):
        if not done:
            done.append(1)
            act()
        return real(*args)
    shop.mp.setattr(whole, "result_of", result_of)


@pytest.mark.parametrize("rows, said", [
    ((DONE[0], ("b", HERE, "AC-03", "-", "done")), "its parts changed"),
    (DONE + (("c", HERE, "AC-04", "-", "pending"),), "its parts changed"),
    ((DONE[0][:4] + ("dropped: no",), DONE[1]), "its parts changed"),
])
def test_c1_rows_that_changed_while_the_tests_ran_are_not_written_over(shop, rows, said):
    text = parts_record(*rows)
    if "dropped" in text:
        text = text.replace("AC-01, AC-02 |", "- |").replace("| AC-03 |", "| AC-01, AC-02, AC-03 |")
    meanwhile(shop, lambda: raw(shop.root, TICKET, text))
    code, out, err = shop.here()
    assert (code, out) == (2, "") and said in err, err
    assert shop.text() == text


def test_c1_what_another_wrote_beside_the_rows_is_kept(shop):
    """A reason written meanwhile changes no row: it stays, with the result beside it."""
    reasons = ("\n## Reasons\n\n| About | Reason | By |\n|-------|--------|----|\n"
               "| b | it ships alone | Tess T <tess@example.test> |\n")
    meanwhile(shop, lambda: raw(shop.root, TICKET, parts_record(*DONE, more=reasons)))
    code, _, err = shop.here()
    assert code == 0, err
    assert reasons + WHOLE in shop.text() and "\n- Closed: " in shop.text()


def test_c1_a_record_closed_meanwhile_is_left_as_it_is(shop):
    text = parts_record(*DONE).replace("too big\n", "too big\n- Closed: 2026-12-30T00:00:00Z\n")
    meanwhile(shop, lambda: raw(shop.root, TICKET, text))
    code, out, err = shop.here()
    assert (code, out) == (2, "") and "closed" in err, err
    assert shop.text() == text


def test_c1_a_checkout_that_moved_while_the_tests_ran_proves_nothing(shop):
    before = registry_tip(shop.root)
    meanwhile(shop, lambda: git(shop.root, "checkout", "-q", "--detach", "HEAD~1"))
    code, out, err = shop.here()
    assert (code, out) == (2, "") and "moved" in err, err
    assert registry_tip(shop.root) == before


# ── Which test a criterion has, and how it runs ──────────────────────────────

RUNNER = """import sys
open(".daw-work/ran", "a").write(" ".join(sys.argv[1:]) + "\\n")
"""


def ran(shop):
    with open(os.path.join(str(shop.root), ".daw-work", "ran"), encoding="utf-8") as fh:
        return fh.read().splitlines()


def test_c1_a_criterion_with_no_test_line_is_missing_and_never_passed_over(shop):
    """A part whose files are all documentation may have such a criterion, or no change."""
    shop.commit(change("feat-009b-orders", {"AC-03": None}))
    shop.forge()
    r = shop.whole()
    assert r.returncode == 1 and row("AC-03", "-", "not met: missing", shop.head) in shop.text(), r
    raw(shop.root, TICKET, parts_record(*DONE))
    git(shop.root, "rm", "-rq", "openspec/changes/feat-009b-orders")
    shop.commit({})
    shop.forge()
    r = shop.whole()
    assert r.returncode == 1 and row("AC-03", "-", "not met: missing", shop.head) in shop.text(), r


def test_c1_each_test_runs_once_and_alone_and_two_criteria_share_it(shop):
    write(shop.root, {".daw-work/ran": ""})
    shop.commit(dict(change("archive/2026-12-20-feat-009a-catalog", {"AC-01": A, "AC-02": A}),
                     **{"runner.py": RUNNER,
                        ".daw/config.yml": CONFIG % json.dumps("%s runner.py" % sys.executable)}))
    shop.forge()
    assert shop.whole().returncode == 0
    assert ran(shop) == [A, B]
    assert row("AC-02", A, "met", shop.head) in shop.text()


SPEC = """# Spec

## Block 1 — orders

**Files**:
- `tests/test_orders.py`
- `e2e/other.py`

**Required tests**:
- %s
"""


@pytest.mark.parametrize("path, mark", [
    ("spec-FEAT-009b.md", "`%s` (e2e)" % B), ("fix-FEAT-009b.md", None),
    ("spec-FEAT-009b.md", "`test_order` (e2e)")])
def test_c1_a_test_runs_with_the_command_of_the_level_its_spec_marks(shop, path, mark):
    write(shop.root, {".daw-work/ran": ""})
    spec = SPEC % mark if mark else "# Fix\n\n## Tests\n\n- `%s` (e2e)\n" % B
    shop.commit({"runner.py": RUNNER, "docs/daw/specs/" + path: spec,
                 ".daw/config.yml": CONFIG % json.dumps("%s runner.py local" % sys.executable)
                 + "  levels:\n    e2e:\n      paths: [\"tests/**\"]\n      command: %s\n"
                 % json.dumps("%s runner.py e2e" % sys.executable)
                 + "      select: \"--grep={tests}\"\n"})
    shop.forge()
    assert shop.whole().returncode == 0
    assert ran(shop) == ["local " + A, "local " + A2, "e2e --grep=test_order"]


# ── `result_of`: what came of one test ───────────────────────────────────────

def one(shop, code, output):
    """`result_of` of a test whose runner prints `output` and exits with `code`."""
    write(shop.root, {"say.py": "import sys\nsys.stdout.write(%r)\nsys.exit(%d)\n"
                                % (output, code)})
    local = {"command": "%s say.py" % sys.executable, "timeout-minutes": 1}
    return module().result_of(str(shop.root), local, A)


PRINTED = [
    # An exit 0 that hides that nothing ran, by what each runner prints.
    ("pytest skips it", 0, "s                [100%]\n1 skipped in 0.01s\n", "skipped"),
    ("pytest skips it, in colour", 0,
     "\x1b[33m=== \x1b[33m\x1b[1m1 skipped\x1b[0m\x1b[33m in 0.01s\x1b[0m ===\n", "skipped"),
    ("pytest finds none", 5, "no tests ran in 0.01s\n", "nothing ran"),
    ("pytest finds none and says 0", 0, "=== no tests ran in 0.01s ===\n", "nothing ran"),
    ("pytest leaves it out", 0, "3 deselected, 1 warning in 0.10s\n", "nothing ran"),
    ("unittest skips it", 0, "Ran 1 test in 0.000s\n\nOK (skipped=1)\n", "skipped"),
    ("unittest finds none", 0, "Ran 0 tests in 0.000s\n\nOK\n", "nothing ran"),
    ("go finds none", 0, "ok  \tacme/shop\t0.002s [no tests to run]\n"
                         "?   \tacme/shop/cmd\t[no test files]\n", "nothing ran"),
    ("go skips it", 0, "=== RUN   TestList\n--- SKIP: TestList (0.00s)\nPASS\n"
                       "ok  \tacme/shop\t0.002s\n", "skipped"),
    ("jest skips it", 0, "Tests:       5 skipped, 5 total\n", "skipped"),
    ("jest finds none", 0, "No tests found, exiting with code 0\n", "nothing ran"),
    ("vitest skips it", 0, "      Tests  2 skipped (2)\n", "skipped"),
    ("vitest finds none", 0, "No test files found, exiting with code 0\n", "nothing ran"),
    # And the same runners when one ran, or what no summary says.
    ("pytest", 0, ".    [100%]\n1 passed, 3 skipped, 2 warnings in 0.01s\n", None),
    ("unittest", 0, "Ran 2 tests in 0.000s\n\nOK (skipped=1)\n", None),
    ("go", 0, "ok  \tacme/shop\t0.002s [no tests to run]\nok  \tacme/shop/api\t0.1s\n", None),
    ("go, and a subtest", 0, "--- PASS: TestList (0.00s)\n    --- SKIP: TestList/x (0.00s)\n"
                             "ok  \tacme/shop\t0.002s\n", None),
    ("jest", 0, "Tests:       5 skipped, 1 passed, 6 total\n", None),
    ("vitest", 0, "      Tests  1 passed | 2 skipped (3)\n", None),
    ("two runners", 0, "1 skipped in 0.01s\n1 passed in 0.01s\n", None),
    ("one nobody knows", 0, "all good\n", None),
    ("nothing said", 0, "", None),
    # Any other exit is a failure, whatever it prints.
    ("it fails", 1, "FAILED the test\n1 passed in 0.01s\n", "failed"),
    ("it is killed", 9, "", "failed"),
]


@pytest.mark.parametrize("code, output, why", [p[1:] for p in PRINTED], ids=[p[0] for p in PRINTED])
def test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran(shop, code, output, why):
    result, tail = one(shop, code, output)
    assert result == ("not met: " + why if why else "met")
    assert not output or tail


def test_c1_a_test_that_is_not_there_or_is_skipped_is_never_run(shop, tmp_path):
    whole, root = module(), str(shop.root)
    (tmp_path / "out.py").write_text(OK % "test_out")
    os.symlink(str(tmp_path / "out.py"), os.path.join(root, "tests", "test_link.py"))
    write(root, {"tests/test_skips.py": "import pytest\n\n\n@pytest.mark.skip\n" + OK % "test_off"})
    local = {"command": "false"}                  # run, each of these would be `failed`
    for test, result in (("tests/gone.py::test_x", "missing"),
                         ("tests/test_orders.py::test_gone", "missing"),
                         ("../../out.py::test_out", "missing"),
                         ("tests/test_link.py::test_out", "missing"),
                         ("tests/test_skips.py::test_off", "skipped")):
        got, tail = whole.result_of(root, local, test)
        assert got == "not met: " + result and tail, test
    assert whole.result_of(root, local, B)[0] == "not met: failed"


def test_c1_a_test_that_does_not_end_is_timed_out(shop):
    daw_tests = module("daw_tests")
    shop.mp.setattr(daw_tests, "run", lambda *_: {
        "argv": [], "exit_code": None, "timeout": True, "output": "timed out after 1 minute(s)"})
    assert module().result_of(str(shop.root), {"command": "x"}, B) == (
        "not met: timed out", "timed out after 1 minute(s)")


def test_c1_what_a_test_prints_cannot_drive_the_terminal(shop):
    shop.commit({"say.py": "print('FAILED \\x1b[2J it')\nraise SystemExit(1)\n",
                 ".daw/config.yml": CONFIG % json.dumps("%s say.py" % sys.executable)})
    shop.forge()
    r = shop.whole()
    assert r.returncode == 1 and "FAILED ?[2J it" in r.stdout and "\x1b" not in r.stdout


# ── `standing`: what keeps the parent open ───────────────────────────────────

def test_c1_standing_says_what_is_missing_and_what_is_not_met():
    dt, whole = module("daw_tickets"), module()
    rec = dt.parse(parts_record(*ACROSS), "r.md")
    merges = {"a": [40], "b": [41], "c": [40]}
    got = whole.standing(rec, merges)
    assert [(s["kind"], s["what"], s["repo"]) for s in got] == [
        ("missing", "AC-01", HERE), ("missing", "AC-02", HERE), ("missing", "AC-03", HERE),
        ("missing", "AC-04", THERE)]
    assert all(s["what"] in s["text"] and s["repo"] in s["text"] for s in got)

    def rows(*results):
        return [{"criterion": c, "test": A, "result": r, "repo": s, "commit": "1" * 40,
                 "merges": merges} for c, r, s in results]
    met = [("AC-01", "met", HERE), ("AC-02", "met", HERE), ("AC-03", "met", HERE)]
    rec["whole"] = rows(*met, ("AC-04", "not met: timed out", THERE))
    (one,) = whole.standing(rec, merges)
    assert (one["kind"], one["what"], one["repo"]) == ("not-met", "AC-04", THERE)
    assert "timed out" in one["text"]
    # A row of another repository is not that part's answer, nor is a dropped part's missing.
    rec["whole"] = rows(*met, ("AC-04", "met", HERE))
    assert [s["kind"] for s in whole.standing(rec, merges)] == ["missing"]
    rec["whole"] = rows(*met)
    rec["parts"][2].update(status="dropped: no", criteria=[])
    assert whole.standing(rec, merges) == []


def test_282_standing_asks_the_flow_of_the_repository_of_the_part_that_carries_it():
    dt, whole = module("daw_tickets"), module()
    rec = dt.parse(parts_record(*ACROSS, said=FLOW_LINE % "c"), "r.md")
    merges = {"a": [40], "b": [41], "c": [40]}

    def row_of(what, result="met", repo=HERE, had=merges):
        return {"criterion": what, "test": A, "result": result, "repo": repo, "commit": "1" * 40,
                "merges": had}

    def left(*flow):
        rec["whole"] = [row_of("AC-0%d" % n) for n in (1, 2, 3)] + [
            row_of("AC-04", repo=THERE)] + list(flow)
        return [(s["kind"], s["what"], s["repo"]) for s in whole.standing(rec, merges)]
    assert left() == [("missing", "flow", THERE)]
    assert left(row_of("flow")) == [("missing", "flow", THERE)]
    assert left(row_of("flow", "not met: failed", THERE)) == [("not-met", "flow", THERE)]
    assert left(row_of("flow", had={"a": [40]}, repo=THERE)) == [("old", "flow", THERE)]
    assert left(row_of("flow", repo=THERE)) == []
    # Said after every criterion, and before why it is stopped.
    rec.update(whole=[], stopped="it failed")
    assert [s["what"] for s in whole.standing(rec, merges)][-2:] == ["flow", TICKET]


# ── The record: `## Whole` and `Closed` ──────────────────────────────────────

REASONS = ("\n## Reasons\n\n| About | Reason | By |\n|-------|--------|----|\n"
           "| b | it ships alone | Tess T <tess@example.test> |\n")
RESULTS = ("met", "not met: missing", "not met: skipped", "not met: failed", "not met: timed out",
           "not met: nothing ran")
FULL = (parts_record(*DONE, more=REASONS + WHOLE
                     + row("AC-01", A, "met", "1" * 40, "a#40, a#43, b#41")
                     + row("AC-03", "-", "not met: missing", "2" * 40, slug="org/project/api"))
        .replace("too big\n", "too big\n- Closed: 2026-12-30T10:20:30Z\n"))


def test_c1_the_record_reads_and_writes_the_same_text():
    dt = module("daw_tickets")
    rec = dt.parse(FULL, "r.md")
    assert rec["closed"] == "2026-12-30T10:20:30Z"
    assert rec["whole"][0] == {"criterion": "AC-01", "test": A, "result": "met", "repo": HERE,
                               "commit": "1" * 40, "merges": {"a": [40, 43], "b": [41]}}
    assert dt.render(rec, "r.md") == FULL
    for result in RESULTS:
        assert dt.parse(FULL.replace("| met |", "| %s |" % result))["whole"][0]["result"] == result
    # One with neither keeps its text, and says it is not closed.
    rec = dt.parse(parts_record(*DONE), "r.md")
    assert rec["closed"] is None and not rec.get("whole")
    assert dt.render(rec, "r.md") == parts_record(*DONE)


FLOW_LINE = "- Flow: %s: tests/test_flow.py::test_buy\n"
FLOW_ROW = row("flow", "tests/test_flow.py::test_buy", "met", "1" * 40)
WITH_FLOW = parts_record(*DONE, said=FLOW_LINE % "b", more=WHOLE + row(
    "AC-01", A, "met", "1" * 40) + FLOW_ROW)
FLOW_FAULTS = {
    "carried by no part": ("Flow: b:", "Flow: z:", "`z` is not a part"),
    "with no part": ("Flow: b: ", "Flow: ", "is not a part"),
    "an empty line": (FLOW_LINE[:-1] % "b", "- Flow: ", "`` is not a part"),
    "with no test": ("Flow: b: tests/test_flow.py::test_buy", "Flow: b", "the test of `Flow` is empty"),
    "a test that names none": ("Flow: b: tests/test_flow.py::test_buy", "Flow: b: tests/test_flow.py",
                               "the test of `Flow`, `tests/test_flow.py`, is not `path::name`"),
    "a test that is a cell more": ("Flow: b: tests/", "Flow: b: a | tests/",
                                   "the test of `Flow` has a `|`"),
    "a test that drives the terminal": ("Flow: b: tests/", "Flow: b: \x1b[2Jtests/",
                                        "control character"),
    "a part that was dropped": ("| AC-03 | a | done |", "| - | a | dropped: no |", "which was dropped"),
    "a part with no criterion": ("| AC-03 | a | done |", "| - | a | done |", "takes no criterion"),
    "two lines": (FLOW_LINE % "b", FLOW_LINE % "b" + FLOW_LINE % "a", "`Flow` is written twice"),
    "two results": (FLOW_ROW, FLOW_ROW + FLOW_ROW, "`flow` has two rows"),
    "a result and no line": (FLOW_LINE % "b", "", "the record has no `Flow`"),
}


@pytest.mark.parametrize("name", FLOW_FAULTS)
def test_282_a_flow_that_breaks_a_rule_is_refused(name):
    dt = module("daw_tickets")
    rec = dt.parse(WITH_FLOW, "r.md")
    assert rec["flow"] == {"part": "b", "test": "tests/test_flow.py::test_buy"}
    assert rec["whole"][1]["criterion"] == "flow" and dt.render(rec, "r.md") == WITH_FLOW
    old, new, said = FLOW_FAULTS[name]
    assert old in WITH_FLOW
    text = WITH_FLOW.replace(old, new, 1)
    if "| - | a |" in new:                       # what it took is another's, as the count says
        text = text.replace("| AC-01, AC-02 |", "| AC-01, AC-02, AC-03 |").replace(
            FLOW_LINE % "b", FLOW_LINE % "b" + "- Opened by the check: b\n")
    with pytest.raises(dt.Invalid) as why:
        dt.parse(text, "r.md")
    assert said in str(why.value) and "r.md" in str(why.value), why.value


@pytest.mark.parametrize("flow", [{"part": "b", "test": "x.py::y\n## Reasons"},
                                  {"part": "z", "test": "x.py::y"}])
def test_282_nothing_writes_a_flow_that_breaks_a_rule(flow):
    dt = module("daw_tickets")
    with pytest.raises(dt.Invalid, match="`Flow`"):
        dt.render(dict(dt.parse(WITH_FLOW), flow=flow), "r.md")


W1 = row("AC-01", A, "met", "1" * 40, "a#40, a#43, b#41")
FAULTS = {
    "a criterion twice": (W1, W1 + W1.replace("AC-01", "AC-1"), "AC-1"),
    "no criterion": ("| AC-01 | " + A, "| AC-x | " + A, "`AC-x` is not a criterion"),
    "a flow with no line": ("| AC-01 | " + A, "| flow | " + A, "flow"),
    "another result": ("| met |", "| maybe |", "maybe"),
    "a result with no why": ("| met |", "| not met |", "not met"),
    "a short commit": ("1" * 40, "1" * 39, "commit"),
    "a commit in capitals": ("1" * 40, "A" * 40, "commit"),
    "no repository": ("| met | acme/shop |", "| met | shop |", "slug"),
    "a test that names none": (A, "tests/test_catalog.py", "path::name"),
    "a test that drives the terminal": (A, A + "\x1b[2J", "control character"),
    "merges of no part": ("a#40, a#43", "z#40", "`z`"),
    "merges with no number": ("a#40, a#43", "a#", "Merges"),
    "merges of nothing": ("a#40, a#43, b#41", "-", "Merges"),
    "a closed that is no stamp": ("2026-12-30T10:20:30Z", "yesterday", "Closed"),
    "an empty closed": ("2026-12-30T10:20:30Z", "", "Closed"),
    "the tables in another order": (REASONS, "", None),
}


@pytest.mark.parametrize("name", FAULTS)
def test_c1_a_whole_that_breaks_a_rule_is_refused_by_line(name):
    dt = module("daw_tickets")
    old, new, said = FAULTS[name]
    assert old in FULL
    text = FULL.replace(old, new, 1) + (REASONS if said is None else "")
    with pytest.raises(dt.Invalid) as why:
        dt.parse(text, "r.md")
    assert (said or "in that order") in str(why.value) and "r.md" in str(why.value), why.value


def test_c1_only_a_record_by_part_has_them():
    dt = module("daw_tickets")
    plain = ("# FEAT-008: a title\n\n- Tier: FEAT\n- Created by: T <t@t>\n"
             "- Created: 2026-01-01T00:00:00Z\n%s\n| Repo | Depends on | Status |\n"
             "|------|------------|--------|\n| shop | - | active |\n")
    rec = dt.parse(plain % "")
    with pytest.raises(dt.Invalid, match="only a record by part has `Closed`"):
        dt.parse(plain % "- Closed: 2026-12-30T10:20:30Z\n")
    with pytest.raises(dt.Invalid, match="only a record by part has `Opened by the check`"):
        dt.parse(plain % "- Opened by the check: c\n")
    with pytest.raises(dt.Invalid, match="only a record by part has `Flow`"):
        dt.parse(plain % (FLOW_LINE % "a"))
    with pytest.raises(dt.Invalid, match="only a record by part has `Stopped`"):
        dt.parse(plain % "- Stopped: it failed\n")
    with pytest.raises(dt.Invalid, match="only a record by part has `## Whole`"):
        dt.render(dict(rec, whole=dt.parse(FULL)["whole"]))


def test_c1_every_other_writer_keeps_them(shop):
    """`daw part`, a drop, `daw contract`, a park and `daw block` go through the one writer."""
    record(shop.root, "FEAT-001")
    contracts = ("\n## Contracts\n\n| Contract | Shape | Owner | Test | Used by |\n"
                 "|----------|-------|-------|------|---------|\n"
                 "| api | GET / | b | tests/test_api.py::test_api | - |\n")
    rows = (DONE[0], DONE[1][:4] + ("active",), ("c", HERE, "AC-04", "-", "pending"))
    whole = WHOLE + row("AC-01", A, "met", "1" * 40) + row("AC-04", B, "met", "1" * 40) + row(
        "flow", B, "met", "1" * 40)
    lines = FLOW_LINE % "b" + "- Opened by the check: c\n- Stopped: it failed\n- Closed: 2026-12-30T10:20:30Z\n"
    raw(shop.root, TICKET, parts_record(*rows, more=contracts + whole, said=lines))

    def daw(*args):
        r = subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True,
                           cwd=str(shop.root))
        assert r.returncode == 0, r
        assert "\n" + lines in shop.text()
        assert shop.text().endswith(whole), shop.text()
    daw("part", TICKET, "c", "--status", "active")
    daw("contract", TICKET, "api", "--shape", "GET /all", "--reason", "it lists")
    daw("block", TICKET, "--by", "FEAT-001")
    assert module("daw_tickets").set_parked(str(shop.root), "FEAT-009b", None, "question") is None
    daw("part", TICKET, "c", "--status", "dropped: no time", "--give", "AC-04=b")


# ── C5: parts in two repositories and one checked: refused, naming the other ─

ALL = "a#40, b#41, c#40"


def theirs(result="met", merges=ALL):
    """The row of the part that is in the other repository."""
    return row("AC-04", "web.test.js::page", result, "d" * 40, merges, THERE)


def ours(commit, merges=ALL):
    return "".join(row(c, t, "met", commit, merges)
                   for c, t in (("AC-01", A), ("AC-02", A2), ("AC-03", B)))


@pytest.fixture()
def across(shop):
    """The shop with its part `c` merged in the other repository, and no result yet."""
    shop.merged("feat/FEAT-009c-page", "c" * 40, THERE)
    shop.forge()
    raw(shop.root, TICKET, parts_record(*ACROSS))
    return shop


def seed(shop, rows, parts=ACROSS):
    raw(shop.root, TICKET, parts_record(*parts) + (WHOLE + rows if rows else ""))


def all_dropped():
    """The record of a ticket every part of which was dropped, each criterion with its reason."""
    parts = [(r[0], r[1], "-", "-", "dropped: no time") for r in ACROSS]
    why = "".join("| AC-0%d | nobody asked | T <t@t> |\n" % n for n in (1, 2, 3, 4))
    return parts_record(*parts).replace("Criteria: 0", "Criteria: 4") + (
        "\n## Reasons\n\n| About | Reason | By |\n|-------|--------|----|\n" + why)


def stamp(text):
    """`text` without its `Closed`, and the stamp."""
    closed = re.search(r"^- Closed: (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\n", text, re.M)
    assert closed, text
    return text.replace(closed.group(0), ""), closed.group(1)


def test_c5_a_close_is_refused_naming_the_repository_with_no_result(across):
    assert across.whole().returncode == 0
    before = across.text()
    err = across.refused("FEAT-009 stays open", "AC-04 has no result from acme/web yet",
                         "`daw whole FEAT-009` there", "Nothing was written", more=["--close"])
    assert "AC-01" not in err and HERE not in err, err
    assert across.text() == before

    # Nobody checked either: every criterion is named, one line each.
    seed(across, "")
    err = across.refused("AC-01 has no result from acme/shop", "AC-04 has no result from acme/web",
                         more=["--close"])
    assert len([line for line in err.splitlines() if line.startswith("- AC-")]) == 4, err


def test_c5_a_close_from_what_is_recorded_runs_nothing(across):
    """Each repository answered: it closes from the rows, on a checkout it does not look at."""
    seed(across, ours("1" * 40) + theirs())
    write(across.root, {"tests/test_orders.py": BAD % "test_order"})
    before, origin = registry_tip(across.root), git(across.root, "config", "remote.origin.url")
    r = across.whole(TICKET, "--close")
    assert r.returncode == 0 and "FEAT-009 is closed" in r.stdout, r
    text, closed = stamp(across.text())
    assert text == parts_record(*ACROSS) + WHOLE + ours("1" * 40) + theirs()
    assert git(origin, "rev-list", "--count", "%s..daw/tickets" % before) == "1"
    # Of each part, in its own repository: what merged is asked again.
    asked = [c for c in across.cli.calls("gh") if c[:2] == ["pr", "list"]]
    assert {c[3] for c in asked} == {HERE, THERE}, asked

    # Closed once: the forge is asked nothing more.
    across.cli.add("gh", {})
    before, asked = registry_tip(across.root), len(across.cli.calls("gh"))
    r = across.whole(TICKET, "--close")
    assert r.returncode == 0 and closed in r.stdout, r
    assert registry_tip(across.root) == before and len(across.cli.calls("gh")) == asked


def test_c5_the_last_repository_checked_closes_it(across):
    seed(across, theirs())
    r = across.whole()
    assert r.returncode == 0 and "FEAT-009 is closed" in r.stdout, r
    assert stamp(across.text())[0] == (
        parts_record(*ACROSS) + WHOLE + ours(across.head) + theirs())


def test_c5_a_result_of_the_other_repository_that_is_not_met_keeps_it_open(across):
    seed(across, theirs("not met: failed"))
    r = across.whole()
    assert r.returncode == 0 and "AC-04 is not met in acme/web: failed" in r.stdout, r
    assert "- Closed:" not in across.text()
    across.refused("AC-04 is not met in acme/web: failed", more=["--close"])


def test_c5_it_may_be_closed_from_a_repository_with_no_part(across):
    parts = [("a", THERE, "AC-04", "-", "done")]
    across.merged("feat/FEAT-009a-page", "a" * 40, THERE)
    across.forge()
    seed(across, theirs(merges="a#41"), parts)
    assert across.whole(TICKET, "--close").returncode == 0
    assert stamp(across.text())[0] == parts_record(*parts) + WHOLE + theirs(merges="a#41")


def test_c5_a_close_takes_off_why_it_was_stopped(across):
    """What stopped it was given up by a person, who dropped the part: nothing is not met any more,
    and the row the drop left behind is of a criterion nobody has."""
    def record(*said):
        return parts_record(*ACROSS, ("d", HERE, "-", "-", "dropped: no time"),
                            said="".join(said)).replace("Criteria: 4", "Criteria: 5") + (
            REASON + "| AC-05 | no time | T <t@t> |\n") + WHOLE + ours("1" * 40) + theirs() + row(
            "AC-05", B, "not met: failed", "1" * 40, ALL)
    raw(across.root, TICKET, record("- Opened by the check: b, d\n", "- Stopped: it failed\n"))
    r = across.whole(TICKET, "--close")
    assert r.returncode == 0, r
    assert stamp(across.text())[0] == record("- Opened by the check: b, d\n")


def test_c5_what_has_nothing_to_close_is_refused(across):
    for status in ("pending", "active"):
        seed(across, ours("1" * 40) + theirs(), ACROSS[:2] + (ACROSS[2][:4] + (status,),))
        across.refused("`c` is %s" % status, "daw part FEAT-009 c --status done", more=["--close"])
    raw(across.root, TICKET, all_dropped())
    across.refused("every part of FEAT-009 was dropped", more=["--close"])
    across.refused("no record", ticket="FEAT-010", more=["--close"])
    seed(across, ours("1" * 40) + theirs())
    across.merges[THERE] = []
    across.forge()
    across.refused("no merged pull request names FEAT-009c in acme/web", more=["--close"])


def test_c5_a_forge_that_does_not_answer_closes_nothing(across):
    seed(across, ours("1" * 40) + theirs())
    across.forge(merges={"rc": 1, "err": "HTTP 502\n"})
    across.refused("no verdict", "HTTP 502", more=["--close"])
    assert "- Closed:" not in across.text()


@pytest.mark.parametrize("moved, said", [
    (lambda text: text.replace("| a | done |\n\n", "| b | done |\n\n"), "its parts changed"),
    (lambda text: text.replace("too big\n", "too big\n- Closed: 2026-12-30T00:00:00Z\n"),
     "was closed by another run"),
    (lambda text: text.replace(theirs(), theirs("not met: failed")), "AC-04 is not met"),
])
def test_c5_a_record_that_changed_while_the_forge_was_asked_is_not_closed(across, moved, said):
    """What keeps it open is asked of the record the write lands on."""
    seed(across, ours("1" * 40) + theirs())
    whole, text = module(), across.text()
    real, after = whole._merges, moved(text)
    assert after != text

    def merges(*args):
        raw(across.root, TICKET, after)
        return real(*args)
    across.mp.setattr(whole, "_merges", merges)
    code, out, err = across.here(close=True)
    assert (code, out) == (2, "") and said in err, err
    assert across.text() == after


# Until it is closed, whoever is asked says so: the gate, the walk and `daw run`

UNCHECKED = "FEAT-009 is merged, not checked yet"


def walk(shop):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "family_next.py"), TICKET,
                           "--root", str(shop.root)], capture_output=True, text=True)


def judge(shop, to=None):
    """What the gate says of the parent going to `to`, or to work at all."""
    return module("daw_verify")._vt().split_parent_reason(str(shop.root), TICKET, to)


def test_c5_until_it_is_closed_every_reader_says_what_is_missing(across):
    daw_run = module("daw_run")
    seed(across, ours("1" * 40))
    missing = "AC-04 has no result from acme/web yet"
    r = walk(across)
    assert r.returncode == 0 and "ready to close" not in r.stdout, r
    says = [r.stdout, daw_run.ended(str(across.root), TICKET)]
    says += [judge(across, to) for to in (None, "IDLE", "DEFINE", "PLAN", "CODE")]
    for said in says:
        assert said and UNCHECKED in said and missing in said, said
        assert "daw.py whole FEAT-009`, in acme/web" in said, said
        assert "daw.py whole FEAT-009 --close`" in said, said

    # Every result is there and met: what is left is the close.
    seed(across, ours("1" * 40) + theirs())
    for said in (walk(across).stdout, daw_run.ended(str(across.root), TICKET), judge(across)):
        assert UNCHECKED in said and "AC-0" not in said, said
        assert "daw.py whole FEAT-009 --close`" in said, said

    # Closed: what it always said.
    assert across.whole(TICKET, "--close").returncode == 0
    assert "ready to close" in walk(across).stdout
    assert UNCHECKED not in daw_run.ended(str(across.root), TICKET)
    assert judge(across, "DEFINE") is None and judge(across, "IDLE") is None
    assert "its work was theirs" in judge(across, "PLAN")


def test_c5_the_walk_says_a_part_the_forge_has_no_merge_of(across):
    seed(across, ours("1" * 40) + theirs())
    across.merges[THERE] = []
    across.forge()
    r = walk(across)
    assert r.returncode == 0 and UNCHECKED in r.stdout, r
    assert "- no merged pull request names FEAT-009c in acme/web" in r.stdout, r.stdout


def test_c5_the_walk_gives_no_verdict_when_the_merges_cannot_be_read(across):
    """One merge has no commit: that there is one is known, and not what it left."""
    seed(across, ours("1" * 40) + theirs())
    across.merges[THERE][0]["mergeCommit"] = None
    across.forge()
    r = walk(across)
    assert r.returncode == 2 and "no verdict" in r.stderr and "#40" in r.stderr, r
    assert UNCHECKED not in r.stdout


def test_c5_only_a_ticket_whose_parts_are_over_waits_for_its_check():
    dt, whole = module("daw_tickets"), module()
    for text, waits in ((parts_record(*ACROSS), True), (all_dropped(), False),
                        (parts_record(*ACROSS).replace("| a | done |", "| a | active |"), False)):
        rec = dt.parse(text, "r.md")
        assert (whole.unchecked(rec) is not None) == waits, text
        assert whole.unchecked(dict(rec, closed="2026-12-30T00:00:00Z")) is None


def test_c5_a_reason_of_no_repository_names_none(monkeypatch):
    """Whoever says it prints each text as it is, whatever its kind."""
    dt, whole = module("daw_tickets"), module()
    monkeypatch.setattr(whole, "standing", lambda *_: [
        {"kind": "another", "what": "FEAT-009", "repo": None, "text": "it was stopped"},
        {"kind": "missing", "what": "AC-04", "repo": THERE, "text": "AC-04 has none"}])
    said = whole.unchecked(dt.parse(parts_record(*ACROSS), "r.md"))
    assert "\n- it was stopped\n- AC-04 has none\n" in said
    assert "`, in acme/web, checks it" in said and "None" not in said, said


# ── C6: a later merge of a part makes a result old, and it is asked again ────

def test_c6_a_close_is_refused_for_what_was_checked_before_a_later_merge(across):
    """`c` merged again once both were checked: no result is of the code of today."""
    seed(across, ours("1" * 40) + theirs())
    across.merged("fix/FEAT-009c-again", "e" * 40, THERE)
    across.forge()
    err = across.refused("FEAT-009 stays open", "AC-01 was checked in acme/shop before c#41 merged",
                         "AC-04 was checked in acme/web before c#41 merged",
                         "`daw whole FEAT-009` there again", more=["--close"])
    assert len([line for line in err.splitlines() if line.startswith("- AC-")]) == 4, err
    # The walk asks the forge, and says the same.
    r = walk(across)
    assert r.returncode == 0 and UNCHECKED in r.stdout, r
    assert "AC-04 was checked in acme/web before c#41 merged" in r.stdout, r.stdout

    # Asked again here, the results of this repository are of today, and the other's still old.
    r = across.whole()
    again = "a#40, b#41, c#40, c#41"
    assert r.returncode == 0 and "AC-04 was checked in acme/web before c#41" in r.stdout, r
    assert across.text() == (parts_record(*ACROSS) + WHOLE + ours(across.head, again) + theirs())
    err = across.refused("AC-04", "c#41", more=["--close"])
    assert "AC-01" not in err, err

    # And once it is asked there too, it closes.
    seed(across, ours(across.head, again) + theirs(merges=again))
    assert across.whole(TICKET, "--close").returncode == 0


def test_c6_standing_says_each_merge_a_result_did_not_have():
    dt, whole = module("daw_tickets"), module()
    rec = dt.parse(parts_record(*ACROSS) + WHOLE + ours("1" * 40) + theirs("not met: failed"), "r.md")
    had = {"a": [40], "b": [41], "c": [40]}
    assert [s["kind"] for s in whole.standing(rec, had)] == ["not-met"]
    # One entry for each criterion: what an older code answered says nothing of today's.
    got = whole.standing(rec, {"a": [40, 42], "b": [41], "c": [40, 43, 44]})
    assert [(s["kind"], s["what"], s["repo"]) for s in got] == [
        ("old", "AC-01", HERE), ("old", "AC-02", HERE), ("old", "AC-03", HERE),
        ("old", "AC-04", THERE)]
    assert all("a#42, c#43, c#44 merged" in s["text"] for s in got), got
    # A merge the row has and the forge no longer names takes nothing from it, and a part
    # the row knew nothing of is all news.
    assert [s["kind"] for s in whole.standing(rec, {"a": [40]})] == ["not-met"]
    rec["whole"][0]["merges"] = {"a": [40]}
    assert [(s["kind"], s["what"]) for s in whole.standing(rec, had)] == [
        ("old", "AC-01"), ("not-met", "AC-04")]
    # Who did not ask the forge gives no merges, and nothing reads as old.
    assert [s["kind"] for s in whole.standing(rec, {})] == ["not-met"]


# ── C2: what is not met opens one more part, with that and no more ───────────

@pytest.mark.parametrize("files, why", [
    ({"tests/test_orders.py": BAD % "test_order"}, "failed"),
    ({"tests/test_orders.py": "import pytest\n\n\n@pytest.mark.skip\n" + OK % "test_order"},
     "skipped"),
    ({"tests/test_orders.py": OK % "test_another"}, "missing"),
], ids=["fails", "is skipped", "is not there"])
def test_c2_a_criterion_not_met_opens_one_more_part_with_it_alone(shop, files, why):
    at = shop.commit(files)
    shop.forge()
    before, origin = registry_tip(shop.root), git(shop.root, "config", "remote.origin.url")
    r = shop.whole()
    assert r.returncode == 1, r
    # `a` keeps what is met, `b` is done and has nothing left, and the parent is open.
    assert shop.text() == parts_record(
        DONE[0], ("b", HERE, "-", "a", "done"), ("c", HERE, "AC-03", "-", "active"),
        said="- Opened by the check: c\n",
        more=REASON + opened("c", at, "AC-03 %s (%s)" % (why, B)) + WHOLE
        + row("AC-01", A, "met", at) + row("AC-02", A2, "met", at)
        + row("AC-03", B, "not met: " + why, at))
    # The part, its reason and the results are one commit.
    assert git(origin, "rev-list", "--count", "%s..daw/tickets" % before) == "1"
    for said in ("FEAT-009 stays open", "part `c`, FEAT-009c", "takes AC-03",
                 "daw notes FEAT-009c", "family_next.py FEAT-009"):
        assert said in r.stdout, r.stdout
    # It is a part like any other: it is next, and the parts are not together until it is over.
    shop.refused("`c` is active", "daw part FEAT-009 c --status done")
    walk = subprocess.run([sys.executable, os.path.join(SCRIPTS, "family_next.py"), TICKET],
                          capture_output=True, text=True, cwd=str(shop.root))
    assert "FEAT-009c" in walk.stdout, walk


def test_c2_every_criterion_not_met_goes_to_the_one_part_in_order(shop):
    at = shop.commit({"tests/test_orders.py": BAD % "test_order",
                      "tests/test_catalog.py": OK % "test_list"})
    shop.forge()
    assert shop.whole().returncode == 1
    text = shop.text()
    assert "| a | acme/shop | FEAT-009a | AC-01 | - | done |" in text
    assert "| c | acme/shop | FEAT-009c | AC-02, AC-03 | - | active |" in text
    assert opened("c", at, "AC-02 missing (%s)" % A2, "AC-03 failed (%s)" % B) in text
    assert "FEAT-009d" not in text


def test_c2_what_fails_again_opens_a_second_part(shop):
    shop.commit({"tests/test_orders.py": BAD % "test_order"})
    shop.forge()
    assert shop.whole().returncode == 1
    shop.ends("c", {"tests/test_orders.py": BAD % "test_order" + "\n"}, {"AC-03": B})
    r = shop.whole()
    assert r.returncode == 1 and "part `d`, FEAT-009d" in r.stdout, r
    text = shop.text()
    assert "\n- Opened by the check: c, d\n" in text
    assert "| c | acme/shop | FEAT-009c | - | - | done |" in text
    assert "| d | acme/shop | FEAT-009d | AC-03 | - | active |" in text
    assert opened("d", shop.head, "AC-03 failed (%s)" % B) in text


def test_c2_with_a_part_in_another_repository_the_new_one_is_in_this(shop):
    theirs = row("AC-04", "web.test.js::page", "met", "d" * 40, "a#40, b#41, c#40", THERE)
    raw(shop.root, TICKET, parts_record(*ACROSS) + WHOLE + theirs)
    shop.merged("feat/FEAT-009c-page", "c" * 40, THERE)
    shop.commit({"tests/test_orders.py": BAD % "test_order"})
    shop.forge()
    assert shop.whole().returncode == 1
    assert "| c | acme/web | FEAT-009c | AC-04 | a | done |" in shop.text()
    assert "| d | acme/shop | FEAT-009d | AC-03 | - | active |" in shop.text()
    assert shop.text().endswith(theirs)


def test_c2_a_push_that_lost_its_race_opens_it_on_the_new_tip(shop):
    """Another clone pushed while this one did: nothing of it is lost, and one part opens."""
    at = shop.commit({"tests/test_orders.py": BAD % "test_order"})
    shop.forge()
    dt = module("daw_tickets")
    real, lost = dt._push, []

    def push(root, remote, sha):
        if not lost:
            lost.append(1)
            raw(shop.root, TICKET, parts_record(*DONE, more=REASON + "| b | alone | Tess T |\n"))
        return real(root, remote, sha)
    shop.mp.setattr(dt, "_push", push)
    code, out, err = shop.here()
    assert code == 1 and lost, err
    assert REASON + "| b | alone | Tess T |\n" + opened("c", at, "AC-03 failed (%s)" % B) \
        + WHOLE in shop.text()
    assert shop.text().count("FEAT-009c") == 1 and "part `c`" in out


def test_c2_notes_of_the_part_say_why_it_was_opened(shop):
    at = shop.commit({"tests/test_orders.py": BAD % "test_order"})
    shop.forge()
    dt = module("daw_tickets")
    remote, ref = dt.registry(str(shop.root))
    (path, spec), = [one for one in change("x", {"AC-01": A, "AC-02": A2, "AC-03": B}).items()
                     if one[0].endswith("spec.md")]
    copy = "<!-- %s -->\n\n%s" % (path, spec)
    sha = dt._commit(str(shop.root), dt.fetch(str(shop.root), remote, ref),
                     {dt.prd_path(TICKET): copy, "daw/tickets/FEAT-009.md": parts_record(
                         *DONE, more=REASON + "| b | alone | Tess T |\n")}, "the copy")
    assert dt._push(str(shop.root), remote, sha) is None
    assert shop.whole().returncode == 1
    r = subprocess.run([sys.executable, DAW, "notes", "FEAT-009c"], capture_output=True, text=True,
                       cwd=str(shop.root))
    assert r.returncode == 0, r
    assert REASON + opened("c", at, "AC-03 failed (%s)" % B) + "\n## Criteria\n" in r.stdout
    assert "#### Scenario: AC-03 a case" in r.stdout and "AC-01" not in r.stdout


def reopened(rows, failed, said=""):
    """`reopen` on a record of `rows`: what it was given, and what it answers."""
    dt, whole = module("daw_tickets"), module()
    assert hasattr(whole, "reopen"), "what is not met opens no part"
    rec = dt.parse(parts_record(*rows, said=said), "r.md")
    before = json.dumps(rec)
    new, letter = whole.reopen(rec, failed, "1" * 40)
    assert json.dumps(rec) == before, "the record it was given changed"
    if letter:
        assert dt.parse(dt.render(new, "r.md"), "r.md")["opened"] == new["opened"]
    return rec, new, letter


def test_c2_reopen_takes_the_letter_after_the_last_and_waits_on_nobody():
    rows = (("a", HERE, "AC-01, AC-02", "-", "done"), ("b", HERE, "-", "-", "dropped: no time"),
            ("d", HERE, "AC-10, AC-9", "a", "done"))
    _, new, letter = reopened(rows, {"AC-10": "failed (x.py::y)", "AC-02": "missing (-)"})
    assert letter == "e" and new["opened"] == ["e"]
    assert new["parts"][-1] == {"part": "e", "repo": HERE, "ticket": "FEAT-009e",
                                "criteria": ["AC-02", "AC-10"], "depends": [], "status": "active"}
    assert [p["criteria"] for p in new["parts"][:-1]] == [["AC-01"], [], ["AC-9"]]
    assert new["reasons"] == [{"about": "e", "by": "daw whole", "reason":
                               "not met with the parts together at 111111111111: AC-02 missing (-); "
                               "AC-10 failed (x.py::y)"}]


def test_282_reopen_moves_the_criteria_not_met_and_else_those_of_the_part_with_the_flow():
    why = {"AC-01": "failed (x.py::y)", "flow": "timed out (f.py::g)"}
    rows = (DONE[0], ("b", HERE, "AC-03, AC-04", "a", "done"), ("c", THERE, "AC-05", "b", "done"))

    def moved(carrier, *failed):
        _, new, letter = reopened(rows, {what: why[what] for what in failed}, FLOW_LINE % carrier)
        assert letter == "d"
        part = new["parts"][-1]
        return part["criteria"], part["repo"], new["flow"]["part"], new["reasons"][0]["reason"].partition(": ")[2]
    # A criterion beside it: that one and no other moves, and the reason says both.
    assert moved("b", "AC-01", "flow") == (
        ["AC-01"], HERE, "d", "AC-01 failed (x.py::y); flow timed out (f.py::g)")
    # The flow alone: what its part took.
    assert moved("b", "flow") == (["AC-03", "AC-04"], HERE, "d", "flow timed out (f.py::g)")
    # A new part is the last to merge, so it carries a flow that was met too.
    assert moved("b", "AC-01") == (["AC-01"], HERE, "d", "AC-01 failed (x.py::y)")
    # Its test is in the other repository, and it stays there.
    assert moved("c", "AC-01") == (["AC-01"], HERE, "c", "AC-01 failed (x.py::y)")
    assert moved("c", "flow") == (["AC-05"], THERE, "d", "flow timed out (f.py::g)")


OPENED = parts_record(("a", HERE, "AC-01, AC-02, AC-03", "-", "done"), ("b", HERE, "-", "a", "done"),
                      ("c", HERE, "AC-04", "-", "active"), ("d", HERE, "AC-05", "-", "active"),
                      said="- Opened by the check: c, d\n")
OPENED_FAULTS = {
    "a third": ("check: c, d", "check: b, c, d", "at most 2"),
    "one twice": ("check: c, d", "check: c, c", "`c`"),
    "no part": ("check: c, d", "check: c, e", "`e`"),
    "none": ("check: c, d", "check: ", "not a part"),
    "a hole": ("check: c, d", "check: c,, d", "not a part"),
    "a done part with no criterion and none opened":
        ("- Opened by the check: c, d\n", "", "the part `b` takes no criterion"),
    "a pending part with no criterion": ("| - | a | done |", "| - | a | pending |",
                                         "the part `b` takes no criterion"),
    "an active part with no criterion": ("| - | a | done |", "| - | a | active |",
                                         "the part `b` takes no criterion"),
}


@pytest.mark.parametrize("name", OPENED_FAULTS)
def test_c2_a_record_with_opened_parts_that_breaks_a_rule_is_refused(name):
    dt = module("daw_tickets")
    rec = dt.parse(OPENED, "r.md")
    assert rec["opened"] == ["c", "d"] and dt.render(rec, "r.md") == OPENED
    old, new, said = OPENED_FAULTS[name]
    assert old in OPENED
    with pytest.raises(dt.Invalid) as why:
        dt.parse(OPENED.replace(old, new, 1), "r.md")
    assert said in str(why.value) and "r.md" in str(why.value), why.value


# ── C4: a third failure opens nothing, and the parent is parked with why ─────

TWICE = (DONE[0], ("b", HERE, "-", "a", "done"), ("c", HERE, "-", "-", "done"),
         ("d", HERE, "AC-03", "-", "done"))
WHY_TWICE = REASON + opened("c", "1" * 40, "AC-03 failed (%s)" % B) \
    + opened("d", "2" * 40, "AC-03 failed (%s)" % B)
MERGED4 = "a#40, b#41, c#42, d#43"


def stopped(commit, *why):
    return "the check opened 2 parts already (c, d), and no more: not met with the parts " \
        "together at %s: %s" % (commit[:12], "; ".join(why))


class Twice:
    """A shop whose check opened two parts, both done, and what the last took fails still."""

    def __init__(self, shop, parent=True):
        self.shop, self.root = shop, shop.root
        self.spare = shop.tmp / "spare"
        self.spare.mkdir()
        shop.mp.setenv("TMPDIR", str(self.spare))
        if parent:
            self.parent()
        shop.land("feat/FEAT-009c-again", {"c.txt": "c\n"})
        shop.land("feat/FEAT-009d-again", dict(
            change("archive/2026-12-31-feat-009d-again", {"AC-03": B}),
            **{"tests/test_orders.py": BAD % "test_order"}))
        shop.forge()
        raw(self.root, TICKET, parts_record(*TWICE, said="- Opened by the check: c, d\n",
                                            more=WHY_TWICE))
        self.at = shop.head
        self.line = stopped(self.at, "AC-03 failed (%s)" % B)

    def parent(self):
        """The branch of the parent, paused by its split, on origin alone."""
        self.branch = branch(self.root, TICKET, "IDLE",
                             action="pause: split into FEAT-009a, FEAT-009b")

    def folder(self, name):
        origin = git(self.root, "config", "remote.origin.url")
        return git(origin, "show", "%s:daw/tickets/%s/%s" % (self.branch, TICKET, name))

    def parked(self):
        return json.loads(self.folder("state.json")).get("parked")

    def checkout(self):
        """What of this checkout must not move, and the worktrees there are."""
        return (git(self.root, "symbolic-ref", "HEAD"), self.shop.head,
                git(self.root, "status", "--porcelain"),
                re.findall("^worktree .*", git(self.root, "worktree", "list", "--porcelain"), re.M),
                os.listdir(str(self.spare)))

    def record(self, result="not met: failed"):
        at = self.shop.head
        return parts_record(*TWICE, said="- Opened by the check: c, d\n- Stopped: %s\n" % self.line,
                            more=WHY_TWICE + WHOLE + row("AC-01", A, "met", at, MERGED4)
                            + row("AC-02", A2, "met", at, MERGED4)
                            + row("AC-03", B, result, at, MERGED4))


@pytest.mark.parametrize("where", ["on origin alone", "here too", "in another worktree"])
def test_c4_a_third_failure_opens_nothing_and_parks_the_parent_with_why(shop, where):
    twice = Twice(shop)
    if where == "on origin alone":               # and this clone never fetched it
        git(shop.root, "update-ref", "-d", "refs/remotes/origin/" + twice.branch)
    else:
        git(shop.root, "branch", "-q", "--no-track", twice.branch, "origin/" + twice.branch)
    if where == "in another worktree":
        git(shop.root, "worktree", "add", "-q", str(shop.tmp / "parent"), twice.branch)
    before = twice.checkout()
    r = shop.whole()
    assert r.returncode == 1 and r.stderr == "", r
    assert shop.text() == twice.record()
    parked = twice.parked()
    assert (parked["reason"], parked["detail"], parked["needs"]) == ("gate-limit", twice.line, "owner")
    last = json.loads(twice.folder("journal.jsonl").splitlines()[-1])
    assert (last["record"], last["reason"], last["detail"]) == ("park", "gate-limit", twice.line)
    # This checkout is where it was, and nothing is left of the worktree it used.
    assert twice.checkout() == before
    for said in ("FEAT-009 stays open", twice.line, "FEAT-009 is parked with `gate-limit`",
                 "daw whole FEAT-009", "daw unpark FEAT-009"):
        assert said in r.stdout, r.stdout
    assert r.stdout.count(twice.line) == 1 and "FEAT-009e" not in r.stdout


def test_c4_asked_again_it_writes_nothing_and_leaves_the_park_there_is(shop):
    twice = Twice(shop)
    assert shop.whole().returncode == 1
    before, parent = registry_tip(shop.root), twice.folder("journal.jsonl")
    r = shop.whole()
    assert r.returncode == 1 and "was parked already: gate-limit" in r.stdout, r
    assert registry_tip(shop.root) == before and twice.folder("journal.jsonl") == parent


def test_c4_a_parent_parked_for_something_else_stays_so(shop):
    """It was parked in another clone: what origin says counts, not this clone's copy."""
    twice = Twice(shop)
    other = os.path.join(str(shop.tmp), "other")
    git(shop.tmp, "clone", "-q", git(shop.root, "config", "remote.origin.url"), other)
    git(shop.root, "branch", "-q", "--no-track", twice.branch, "origin/" + twice.branch)
    assert "parked: question" in module("daw_park").park(other, TICKET, "question", "which shop?",
                                                         record_row=False)
    r = shop.whole()
    assert r.returncode == 1 and "was parked already: question" in r.stdout, r
    assert twice.parked()["detail"] == "which shop?"
    assert shop.text() == twice.record()


def test_c4_a_fix_merged_after_closes_it_and_stopped_goes(shop):
    twice = Twice(shop)
    assert shop.whole().returncode == 1
    shop.commit({"tests/test_orders.py": OK % "test_order"})
    shop.forge()
    r = shop.whole()
    assert r.returncode == 0, r
    # The count stays: it is of the ticket's whole life.
    assert "\n- Opened by the check: c, d\n- Closed: " in shop.text()
    assert "Stopped" not in shop.text() and "stopped" not in r.stdout
    assert twice.parked()["reason"] == "gate-limit"        # to unpark it is a person's


def test_c4_a_park_that_cannot_be_made_never_hides_what_was_written(shop):
    twice = Twice(shop, parent=False)
    before = twice.checkout()
    r = shop.whole()
    assert r.returncode == 1 and shop.text() == twice.record(), r
    for said in ("FEAT-009 could not be parked", "no single branch", "the record is written",
                 "daw whole FEAT-009"):
        assert said in r.stderr, r.stderr
    assert "Nothing was written" not in r.stderr and "is parked" not in r.stdout
    assert twice.checkout() == before

    # Its branch is there, and origin takes no push of it: nothing of the park stays.
    twice.parent()
    hook = os.path.join(git(shop.root, "config", "remote.origin.url"), "hooks", "pre-receive")
    with open(hook, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\nexit 1\n")
    os.chmod(hook, 0o755)
    before = twice.checkout()
    r = shop.whole()
    assert r.returncode == 1 and "could not be parked: it did not land" in r.stderr, r
    assert twice.checkout() == before and twice.parked() is None
    assert git(shop.root, "rev-parse", twice.branch) == git(shop.root, "rev-parse",
                                                            "origin/" + twice.branch)

    # Nor can it from a worktree whose folder somebody deleted.
    os.unlink(hook)
    git(shop.root, "worktree", "add", "-q", str(shop.tmp / "gone"), twice.branch)
    shutil.rmtree(str(shop.tmp / "gone"))
    r = shop.whole()
    assert r.returncode == 1 and "could not be parked" in r.stderr, r
    assert "Traceback" not in r.stderr and twice.parked() is None
    git(shop.root, "worktree", "prune")

    # The next one tries the park again.
    r = shop.whole()
    assert r.returncode == 1 and r.stderr == "" and twice.parked()["reason"] == "gate-limit", r


def test_c4_reopen_stops_after_two_or_with_no_letter_left():
    failed = {"AC-03": "failed (x.py::y)"}
    for status in ("done", "dropped: no time"):          # a dropped one counts too
        rows = TWICE[:2] + (("c", HERE, "AC-03", "-", "done"), ("d", HERE, "-", "-", status))
        rec, new, letter = reopened(rows, failed, "- Opened by the check: c, d\n")
        assert letter is None and new == dict(
            rec, stopped=stopped("1" * 40, "AC-03 failed (x.py::y)"))
    rows = (DONE[0], ("z", HERE, "AC-03", "-", "done"))
    rec, new, letter = reopened(rows, failed)
    assert letter is None and new["parts"] == rec["parts"] and "opened" not in new
    assert new["stopped"] == ("no letter is left after `z`: not met with the parts together at "
                              "111111111111: AC-03 failed (x.py::y)")


def test_c4_with_what_another_repository_did_not_meet_it_is_stopped_still(shop):
    """Every criterion here is met, and the one that stopped it is another repository's."""
    theirs = row("AC-04", "web.test.js::page", "not met: failed", "d" * 40, slug=THERE)
    said = "- Opened by the check: b, c\n- Stopped: it failed there\n"
    raw(shop.root, TICKET, parts_record(*ACROSS, said=said) + WHOLE + theirs)
    shop.merged("feat/FEAT-009c-page", "c" * 40, THERE)
    shop.forge()
    r = shop.whole()
    assert r.returncode == 0 and "is stopped: it failed there" in r.stdout, r
    assert "parked" not in r.stdout and r.stderr == ""
    assert "\n" + said in shop.text()


def test_c4_standing_says_it_is_stopped_last_and_never_alone():
    dt, whole = module("daw_tickets"), module()
    rec = dict(dt.parse(parts_record(*DONE), "r.md"), stopped="it failed")
    merges = {"a": [40], "b": [41]}
    got = whole.standing(rec, merges)
    assert [s["kind"] for s in got] == ["missing"] * 3 + ["stopped"]
    assert got[-1] == {"kind": "stopped", "what": TICKET, "repo": None,
                       "text": "FEAT-009 is stopped: it failed"}
    rec["whole"] = [{"criterion": c, "test": A, "result": "met", "repo": HERE, "commit": "1" * 40,
                     "merges": merges} for c in ("AC-01", "AC-02", "AC-03")]
    assert whole.standing(rec, merges) == []


@pytest.mark.parametrize("line", ["", "a | b", "a \x1b[2J b"])
def test_c4_a_stopped_that_is_not_one_plain_line_is_refused(line):
    dt = module("daw_tickets")
    good = parts_record(*DONE, said="- Stopped: AC-03 failed\n- Closed: 2026-12-30T10:20:30Z\n")
    rec = dt.parse(good, "r.md")                 # beside `Closed` too: it never blocks alone
    assert rec["stopped"] == "AC-03 failed" and dt.render(rec, "r.md") == good
    with pytest.raises(dt.Invalid, match="`Stopped`"):
        dt.parse(good.replace("AC-03 failed", line), "r.md")
    with pytest.raises(dt.Invalid, match="`Stopped`"):
        dt.render(dict(rec, stopped=line or "a\nb"), "r.md")


# ── C7: what cannot be asked is no verdict, and the parent does not close ────

def no_verdict(shop, *said):
    """Exit 2, `no verdict` and why, with the registry where it was."""
    err = shop.refused("no verdict", "Nothing was written", *said)
    assert "- Closed:" not in shop.text() and "## Whole" not in shop.text()
    return err


def configured(shop, text):
    shop.commit({".daw/config.yml": text})
    shop.forge()


def test_c7_with_no_test_command_there_is_no_verdict(shop):
    configured(shop, "version: 2\n")
    no_verdict(shop, "`tests.local.command` is not set", ".daw/config.yml")


def test_c7_a_config_nobody_can_read_is_no_verdict(shop):
    configured(shop, "version: 2\ntests:\n  local: {command: 7}\n")
    no_verdict(shop, ".daw/config.yml is invalid")


@pytest.mark.parametrize("command, said", [
    ("daw-no-such-runner-279", "could not start"),
    ("sh -c 'exit 127'", "could not start"),
    ("sh 'unclosed", "No closing quotation"),
])
def test_c7_a_command_that_cannot_start_is_no_verdict(shop, command, said):
    configured(shop, CONFIG % json.dumps(command))
    no_verdict(shop, said, A)


def test_c7_a_test_handed_as_an_option_is_no_verdict(shop):
    shop.commit(dict(change("feat-009b-orders", {"AC-03": "tests/test_orders.py::-x"}),
                     **{"tests/test_orders.py": "'-x'\n",
                        ".daw/config.yml": (CONFIG % json.dumps("true")).replace(
                            '"{tests}"', '"-k {tests}"')}))
    shop.forge()
    no_verdict(shop, "'-x' is refused")


def test_c7_one_test_nobody_can_answer_leaves_out_the_ones_that_were_met(shop):
    """The last one cannot start: the two before it were met, and neither is written."""
    shop.commit({"run.py": "import sys\nsys.exit(127 if 'orders' in sys.argv[1] else 0)\n",
                 ".daw/config.yml": CONFIG % json.dumps("%s run.py" % sys.executable)})
    shop.forge()
    no_verdict(shop, B, "could not start")


@pytest.mark.parametrize("answer, fails, said", [
    ("repo", {"rc": 1, "err": "HTTP 502\n"}, "default branch of acme/shop"),
    ("tip", {"rc": 1, "err": "HTTP 502\n"}, "default branch of acme/shop"),
    ("merges", {"rc": 1, "err": "HTTP 502\n"}, "what merged for FEAT-009a in acme/shop"),
    ("merges", {"out": json.dumps([{"number": 40, "headRefName": "feat/FEAT-009a-x",
                                    "state": "MERGED", "mergeCommit": None}])}, "#40"),
])
def test_c7_a_forge_that_cannot_be_asked_is_no_verdict(shop, answer, fails, said):
    shop.forge(**{answer: fails})
    no_verdict(shop, said, *(["HTTP 502"] if "rc" in fails else []))


def test_c7_a_forge_silent_about_another_repository_is_no_verdict(shop):
    raw(shop.root, TICKET, parts_record(*ACROSS))
    shop.forge()                                 # no answer for acme/web
    no_verdict(shop, "FEAT-009c in acme/web")


def test_c7_an_origin_on_no_forge_is_no_verdict(shop):
    on_forge(shop.cli, "/srv/git/")
    no_verdict(shop, "which repository this is")


def test_c7_a_registry_that_cannot_be_read_is_refused(shop):
    origin = git(shop.root, "config", "remote.origin.url")
    os.rename(origin, origin + ".away")
    r = shop.whole()
    os.rename(origin + ".away", origin)
    assert r.returncode == 2 and "cannot be reached" in r.stderr, r
    assert shop.text() == parts_record(*DONE)


def test_c7_a_shallow_clone_does_not_say_that_a_part_did_not_merge(shop):
    shop.commit({"README.md": "# on\n"})
    origin = git(shop.root, "config", "remote.origin.url")
    shallow = os.path.join(str(shop.tmp), "work", "shallow", "shop")
    git(shop.tmp, "clone", "-q", "--depth", "1", "--branch", "main", "file://" + origin, shallow)
    git(shallow, "remote", "set-url", "origin", origin)
    shop.forge()
    full, shop.root = shop.root, shallow
    err = no_verdict(shop, "shallow", "git fetch --unshallow")
    assert "not into" not in err
    shop.root = full
    assert shop.whole().returncode == 0


def test_c7_a_change_nobody_can_read_is_no_verdict(shop):
    shop.commit({"openspec/changes/feat-009b-again/proposal.md": "## Why\n"})
    shop.forge()
    no_verdict(shop, "FEAT-009b", "has 2 OpenSpec changes")
    git(shop.root, "rm", "-rq", "openspec/changes/feat-009b-again",
        "openspec/changes/feat-009b-orders/proposal.md")
    shop.commit({})
    shop.forge()
    no_verdict(shop, "the OpenSpec change of FEAT-009b cannot be read")


def test_c7_a_spec_nobody_can_read_says_no_level(shop):
    path = os.path.join(str(shop.root), "docs", "daw", "specs", "spec-FEAT-009b.md")
    os.makedirs(os.path.dirname(path))
    with open(path, "wb") as fh:
        fh.write(b"\xff\xfe")
    configured(shop, CONFIG % json.dumps("true") + "  levels:\n    e2e:\n      paths: [\"e2e/**\"]\n"
               "      command: \"true\"\n")
    no_verdict(shop, "spec-FEAT-009b.md cannot be read")


def test_c7_a_criterion_that_names_two_tests_or_one_no_cell_holds_is_no_verdict(shop):
    both = change("feat-009b-orders", {"AC-03": "%s\n- **TEST** %s" % (A, B)})
    shop.commit(both)
    shop.forge()
    no_verdict(shop, "AC-03 names 2 tests", A, B)
    shop.commit(change("feat-009b-orders", {"AC-03": "tests/test_orders.py::a | b"}))
    shop.forge()
    no_verdict(shop, "AC-03", "cannot be written in the record")


def test_c7_a_test_file_nobody_can_read_is_no_verdict_and_never_missing(shop):
    daw_tests, whole = module("daw_tests"), module()

    def unreadable(path, *args, **how):
        raise PermissionError(13, "Permission denied", path)
    shop.mp.setattr(daw_tests, "open", unreadable, raising=False)
    with pytest.raises(whole.NoVerdict, match="could not be read"):
        whole.result_of(str(shop.root), {"command": "true"}, B)
    # Nor does `daw verify` say of a contract's test that it is not there.
    verify = module("daw_verify")
    assert verify._test_there(str(shop.root), B) == (
        verify.NO_VERDICT, "could not be read (PermissionError)")


def test_c7_no_identity_to_write_as_stops_it_before_a_test_runs(shop):
    shop.commit({"runner.py": RUNNER,
                 ".daw/config.yml": CONFIG % json.dumps("%s runner.py" % sys.executable)})
    shop.forge()
    with open(os.environ["GIT_CONFIG_GLOBAL"], "w", encoding="utf-8") as fh:
        fh.write("[user]\n\tuseConfigOnly = true\n")
    write(shop.root, {".daw-work/ran": ""})
    shop.refused("no identity")
    assert ran(shop) == []
