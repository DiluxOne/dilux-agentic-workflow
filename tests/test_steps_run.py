"""#261: a ticket is opened with a type, walks what it owes, and every rule holds.

C2 is the whole flow: a bug in one plain file, from an issue typed Bug on the
forge to its close, through the real scripts. Nobody names its type on the
command line, nothing asks it for a Spec, and the history says so.

C9 is the list of every rule of #258 to #261: each has a fault in
`scripts/mutate.py` that still applies, and a line in `scripts/catchers.d/`
that names a test which is there. That the test goes red is what `mutate.py`
measures; here nothing runs it, and nothing needs a network or a model.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_run_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── C2: a bug in one plain file, from the issue to its close ─────────────────

ISSUE = 12
TICKET, BRANCH = "FIX-12", "fix/FIX-12-export-header"
URL = "https://github.com/o/first/issues/12"
CODE, TEST = "app/export.py", "tests/test_export.py"
RCA = "docs/daw/specs/rca-FIX-12.md"
OWED = ["cause", "test-first", "bug-test", "sast", "commit", "pr"]


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args], cwd=str(repo), capture_output=True,
                          text=True, timeout=300)


def steps(printed):
    """The steps `daw steps` says are owed, in its order."""
    return re.findall(r"^([a-z][a-z-]*) {2,}(?!decided)\S", printed, re.M)


@pytest.fixture(scope="module")
def bug(tmp_path_factory):
    """`(its folder, the helpers that walked it, what each command printed)`."""
    base = tmp_path_factory.mktemp("bug")
    F = _load("test_specs_fix")
    V, P = F.V, F.P
    said = {}
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as mp:
        V.D._set_env(base / "home", mp)
        repo = P.make_repo(base)
        F.TICKET = P.TICKET = V.TICKET = V.D.TICKET = TICKET
        fakes, routes = _load("test_specs_flow").stand_ins(base, mp, (BRANCH,))
        answers = {r: {"out": json.dumps([{"number": 1, "state": "OPEN"}])}
                   if r.startswith("pr list") else
                   {"out": json.dumps({"state": "OPEN", "headRefName": BRANCH})} for r in routes}
        answers["issue view 12"] = {"out": json.dumps({"number": ISSUE, "url": URL})}
        answers["api --hostname github.com repos/o/first/issues/12"] = {
            "out": json.dumps({"number": ISSUE, "html_url": URL, "type": {"name": "Bug"}})}
        fakes.add("gh", answers)

        said["new"] = daw(repo, "new", "--title", "the header", "--issue", str(ISSUE))
        assert said["new"].returncode == 0, said["new"].stderr
        said["box"] = daw(repo, "steps", "--type", "BUG", "--file", CODE)
        P.ok(P.transition(repo, "--to", "CLASSIFY", "--action", "classify: the header", "--write"))
        P.write(repo, ".daw-work/context-check-%s.md" % TICKET, "Nothing to report.\n")
        P.ok(P.transition(repo, "--to", "DEFINE", "--type", "BUG", "--ticket", TICKET, "--title",
                          "the header", "--branch-name", "export-header", "--file", CODE,
                          "--action", "classified: a bug", "--write"))
        # DEFINE: the cause, which names the file.
        P.write(repo, RCA, F.with_line(F.RCA_TEXT.replace("FIX-001", TICKET))
                + "\n## Files\n- %s\n- %s\n" % (CODE, TEST))
        P.ok(F.validate(repo, "validate_prd.py", RCA, "BUG"))
        V.commit_mine(repo, "docs: the root cause")
        P.ok(P.transition(repo, "--claim", "define", "--write"))
        P.ok(P.transition(repo, "--to", "PLAN", "--action", "approved", "--write"))
        # PLAN owes nothing: it is passed.
        P.ok(P.transition(repo, "--to", "CODE", "--action", "nothing to plan", "--write"))
        said["steps"] = daw(repo, "steps", TICKET)
        # CODE: its test and SAST are owed, and each gate refuses until it is earned.
        said["early"] = P.transition(repo, "--to", "VERIFY", "--action", "done", "--write")
        F.reports(repo, "BUG")
        P.ok(P.transition(repo, "--to", "VERIFY", "--action", "implemented", "--write"))
        P.ok(P.transition(repo, "--to", "CLOSEOUT", "--action", "nothing to verify", "--write"))
        said["open"] = P.transition(repo, "--to", "IDLE", "--action", "closed", "--write")
        if P.git(repo, "status", "--porcelain"):
            P.git(repo, "commit", "-q", "-a", "-m", "fix: the header")
        P.ok(P.transition(repo, "--claim", "commit", "--write"))
        P.git(repo, "push", "-q", "origin", "HEAD")
        P.ok(P.transition(repo, "--claim", "pr", "--write"))
        P.ok(P.transition(repo, "--to", "IDLE", "--action", "closed", "--write"))
        said["asked"] = fakes.calls("gh")
    return base, V, said


def test_c2_the_issue_says_it_is_a_bug_and_nobody_else_has_to(bug):
    base, V, said = bug
    assert said["new"].stdout.splitlines()[0] == TICKET
    record = V.git(base, "--git-dir", "origin.git", "show", "daw/tickets:daw/tickets/FIX-12.md")
    assert "- Tier: BUG" in record.splitlines() and "- Issue: " + URL in record.splitlines()


def test_c2_it_owes_its_cause_its_test_sast_the_commit_and_the_pull_request(bug):
    base, V, said = bug
    assert said["steps"].returncode == 0, said["steps"].stderr
    assert steps(said["steps"].stdout) == OWED, said["steps"].stdout
    assert steps(said["box"].stdout) == OWED, said["box"].stdout
    repo = base / "first"
    with open(repo / "daw/tickets" / TICKET / "state.json", encoding="utf-8") as fh:
        saved = json.load(fh)
    moved = [e for e in saved["history"] if e["from"] != e["to"]]
    assert [e["to"] for e in moved] == ["CLASSIFY", "DEFINE", "PLAN", "CODE", "VERIFY",
                                        "CLOSEOUT", "IDLE"]
    assert {e["to"]: [p["gate"] for p in e["passed"]] for e in moved if "passed" in e} == {
        "CODE": ["spec", "threat"], "CLOSEOUT": ["verify"]}
    # What it owes, it was asked for.
    assert said["early"].returncode == 2 and "gate" in said["early"].stderr
    assert said["open"].returncode == 2 and "commit" in said["open"].stderr
    claimed = {g for e in saved["history"] for g in e.get("gates") or ()}
    assert not claimed & {"spec", "threat", "verify"}, claimed


def test_c2_it_has_no_spec_and_daw_verify_passes_it(bug, monkeypatch, tmp_path):
    base, V, said = bug
    written = [n for _, _, names in os.walk(base / "first" / "docs") for n in names]
    assert "rca-FIX-12.md" in written
    assert not [n for n in written if n.startswith(("spec-", "fix-", "threat-", "verify-"))], written
    V.D._set_env(base / "home", monkeypatch)
    pushed = tmp_path / "ci"
    V.git(tmp_path, "clone", "-q", "--branch", BRANCH, str(base / "origin.git"), str(pushed))
    r = V.D.verify(pushed, branch=BRANCH, today=None)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]


def test_c2_the_forge_is_asked_twice_about_the_issue_and_told_nothing(bug):
    asked = [c for c in bug[2]["asked"] if c[0] != "pr"]
    assert asked == [["issue", "view", "12", "--json", "number,url"],
                     ["api", "--hostname", "github.com", "repos/o/first/issues/12"]]


# ── What a person is told when nothing opens with what they said ─────────────

def test_the_helper_offers_only_what_opens_a_ticket(tmp_path):
    """No type named: the ones it lists open a ticket. An old tier: the refusal
    names its type, and sends nobody to a graph with nothing wrong in it."""
    P = _load("test_ticket_proof")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    state = str(tmp_path / ".daw-state.json")
    P.ok(P.transition(tmp_path, "--state", state, "--to", "CLASSIFY", "--action", "x", "--write"))
    os.makedirs(tmp_path / ".daw-work")
    for name in ("context-check.md", "context-check-T-1.md"):
        (tmp_path / ".daw-work" / name).write_text("Nothing to report.\n")
    edge = ("--state", state, "--to", "DEFINE", "--action", "x", "--title", "x")
    r = P.transition(tmp_path, *edge)
    offered = re.search(r"pass --type <([^>]*)>", r.stderr)
    assert r.returncode == 2 and offered, r.stderr
    assert set(offered.group(1).split("|")) == {"FEAT", "BUG", "DOC", "TASK", "FREE"}
    r = P.transition(tmp_path, *edge, "--ticket", "T-1", "--tier", "QUICK-FIX")
    assert r.returncode == 2 and "`--type BUG`" in r.stderr, r.stderr
    assert "check the graph" not in r.stderr, r.stderr


# ── The words: what the lint holds of them ───────────────────────────────────

def _script(name):
    spec = importlib.util.spec_from_file_location("steps_run_" + name.replace("-", "_"),
                                                  os.path.join(ROOT, *name.split("/")) + ".py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _linted(root):
    lint = _script("scripts/lint_method")
    lint.check_no_ticket_opens_with_an_old_tier(str(root))
    lint.check_the_classify_box_shows_the_steps(str(root))
    return lint.FINDINGS


def test_the_lint_holds_what_this_tree_says():
    assert _linted(ROOT) == []


BOX = ("Run `python3 .daw/scripts/daw.py steps --type <TYPE>`.\n\n"
       "│  CLASSIFY — Classification │\n│  Type: [FEAT] │\n│  Steps: [each one] │\n└──┘\n")
CLASSIFY = "daw/rules/classify.instructions.md"
SAYS = {
    "command": ("docs/A.md", "Run `daw new --tier FEATURE --title x`.\n", "as FEATURE"),
    "two-lines": ("daw/rules/a.md", "transition.py --to DEFINE \\\n   --ticket T-1 --type FIX\n",
                  "as FIX"),
    "proposal": ("skills/daw-explore/SKILL.md", '{"tier": "QUICK-FIX"}\n', "as QUICK-FIX"),
    "eval": ("evals/scenarios/a.yaml", 'argv: ["--to", "DEFINE", "--tier", "FIX"]\n', "as FIX"),
    "adapter": ("adapters/x/hook.sh", 'case "$T" in BUG) exit 0 ;; esac\n', "names BUG"),
    "box": (CLASSIFY, BOX.replace("Steps", "Notes"), "no `Steps:` line"),
    "no-box": (CLASSIFY, "Run `daw.py steps --type <TYPE>`.\n", "no classification box"),
    "guess": (CLASSIFY, BOX.replace("steps --type", "list --tier"), "would be a guess"),
}


@pytest.mark.parametrize("what", sorted(SAYS))
def test_the_lint_refuses(tmp_path, what):
    where, text, said = SAYS[what]
    for path, body in ((CLASSIFY, BOX), (where, text)):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(body, encoding="utf-8")
    found = _linted(tmp_path)
    assert len(found) == 1 and found[0][0].startswith(where) and said in found[0][1], found


def test_the_lint_lets_an_old_ticket_be_validated(tmp_path):
    for path, body in ((CLASSIFY, BOX), ("docs/A.md", "Run `validate_spec.py x --tier FIX`, or "
                                         "`daw new --type BUG`, whose ID is FIX-001.\n")):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(body, encoding="utf-8")
    assert _linted(tmp_path) == []


# ── C9: each rule has a fault the suite catches ──────────────────────────────

GATES = {"define": {"cause", "change"}, "spec": {"spec"}, "threat": {"threat"},
         "tests": {"test-first", "bug-test"}, "sast": {"sast"}, "verify": {"verify"},
         "commit": {"commit"}, "pr": {"pr"}}


def test_c9_a_gate_is_passed_only_when_none_of_its_steps_is_owed():
    steps_of = _script("daw/scripts/daw_steps")
    for gate, its in GATES.items():
        for step in steps_of.STEPS:
            left = [p["gate"] for p in steps_of.passed("BUG", [gate], [{"step": step}])]
            assert left == ([] if step in its else [gate]), (gate, step)


# The rules no table of the code holds, each by the faults that break it: what
# comes after the issue in a fault's description, up to its `:`.
RULES = {
    "#258": {"every change": "the commit and the pull request are owed by every change",
             "type": "each type owes its steps, and nothing of them for documents alone",
             "bug-files": "a BUG over the limit of files owes a Spec",
             "owe": "a step added by name is owed",
             "verify": "verify is owed exactly when the Spec is",
             "order": "the steps come in one order",
             "kinds": "the strictest kind of a path counts, in any case",
             "unknown": "a path no rule knows owes every step",
             "path": "a path nobody can judge owes every step",
             "disk": "what is no regular file cannot be judged",
             "print": "the answer names each rule, and what is decided later",
             "rules": "a rule that matches nothing is refused",
             "config": "a lower level only adds"},
    "#259": {"graph_for": "a version with no file is refused and never replaced",
             "version": "every reader judges a ticket by its own version",
             "state": "the version is written, stamped, reset and restored",
             "guard": "it holds from CLASSIFY to IDLE",
             "rules": "a type is judged by the rules of its tier",
             "names": "each type has its ID, its branch and its flag",
             "schema": "the schemas know the types",
             "lint": "each type is documented",
             "versions": "the format of each graph is checked",
             "graph 1": "version 1 is never edited",
             "graph 2": "version 2 has the whole path"},
    "#260": {"files": "the files come from the box, the cause and the Spec",
             "doubt": "when nobody can tell, every step is owed",
             "config": "the settings are the ones the ticket recorded",
             "carried": "a closed or paused ticket is read from its last entry",
             "cause": "a cause names its files, or every step is owed",
             "gates": "a gate is owed when one of its steps is",
             "command": "`daw steps <ID>` answers for a ticket with steps",
             "steps": "what the box named holds from CLASSIFY to IDLE",
             "box": "the box goes on the edge out of CLASSIFY",
             "passed": "the history says what was passed, and it is computed again",
             "standing": "an edge that stands is asked again",
             "journal": "the journal and the state agree",
             "verify": "`daw verify` computes it again",
             "openspec": "a ticket that owes no change closes without one",
             "blocks": "a ticket that owes no Spec has no blocks",
             "threat": "a BUG with no Spec is modelled on its cause",
             "schema": "the state takes no other shape"},
    "#261": {"retired": "no new ticket is opened with an old tier",
             "explore": "`/daw-explore` proposes only types",
             "forge": "an issue's type is the ticket's, and is never guessed",
             "new": "with no issue the type is asked for",
             "box": "the box shows the type and its steps",
             "rules": "nobody is told to open an old tier",
             "lint": "the lint holds the words",
             "gates": "each gate is for its step"},
}


def _of_the_tables():
    """{an entry of a table of the code: how the fault that breaks it starts}."""
    steps_of = _script("daw/scripts/daw_steps")
    tickets, vt = _script("daw/scripts/daw_tickets"), _script("daw/scripts/validate-transition")
    out = {"OF_KIND %s" % k: "#258 kind %s: it owes" % k for k in steps_of.OF_KIND}
    out.update({"the files of %s" % k: "#258 kind %s: no built-in glob" % k
                for k in steps_of.OF_KIND})
    out.update({"OF_TYPE %s" % t: "#258 type: a %s owes" % t for t in steps_of.OF_TYPE})
    out.update({"OF_GATE %s" % g: "#260 gates: `%s` is" % g if g in ("define", "tests")
                else "#261 gates: `%s` is" % g for g in steps_of.OF_GATE})
    by_step = {"cause": "#258 type: a BUG owes no cause", "bug-test": "#258 type: a BUG owes no",
               "change": "#258 type: a FEAT owes no change", "spec": "#258 type: a FEAT owes no",
               "threat": "#258 kind sensitive: it owes no threat", "verify": "#258 verify: a spec",
               "test-first": "#258 kind code: it owes no test", "sast": "#258 kind code: it owes",
               "commit": "#258 every change: the commit", "pr": "#258 every change: the commit"}
    out.update({"STEPS %s" % s: by_step.get(s, "no fault for the step " + s)
                for s in steps_of.STEPS})
    out.update({"RETIRED %s" % t: "#261 retired: `daw new` opens a %s" % t
                for t in tickets.RETIRED})
    out.update({"RETIRED_TIERS %s" % t: "#261 retired: a %s leaves CLASSIFY" % t
                for t in vt.RETIRED_TIERS})
    out.update({"RETIRED DISCOVERY": "daw new lets a new ticket into DISCOVERY",
                "RETIRED_TIERS DISCOVERY": "the validator lets a new ticket enter DISCOVERY"})
    out.update({"FORGE_TYPES %s" % n: "#261 forge: `%s` is no type" % n
                for n in tickets.FORGE_TYPES})
    return out


def _faults():
    return [label for label, _ in _script("scripts/mutate").MUTATIONS]


def _group(label):
    """`("#258", "kind code")` of `#258 kind code: it owes no test`, None of another issue."""
    m = re.match(r"(#26[01]|#25[89]) ([^:]+): ", label)
    return m and (m.group(1), m.group(2))


def test_c9_every_rule_has_a_fault_that_still_applies():
    faults = _faults()
    assert len(set(faults)) == len(faults)
    for entry, start in sorted(_of_the_tables().items()):
        assert [f for f in faults if f.startswith(start)], "%s: no fault `%s…`" % (entry, start)
    groups = {g for g in map(_group, faults) if g}
    for issue, rules in RULES.items():
        for name, rule in rules.items():
            assert (issue, name) in groups, "no fault breaks the rule: " + rule
    # And no fault is for a rule this list does not have: it is the whole list.
    listed = {(issue, name) for issue, rules in RULES.items() for name in rules}
    kinds = {("#258", "kind " + k) for k in _script("daw/scripts/daw_steps").KINDS}
    assert groups - listed == kinds
    _load("fault_kit").every_fault_applies()


def test_c9_every_fault_names_a_test_that_is_there_and_asks_nobody():
    """The line of each fault, in `scripts/catchers.d/`: `mutate.py` breaks the
    rule and asks for that test, or that check of the suite, to go red. What
    runs them is handed no key, so neither a model nor a forge can answer."""
    catchers, shards = _script("scripts/catchers"), _script("scripts/suite_shards")
    with open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8") as fh:
        suite = fh.read()
    faults = _faults()
    # `read` refuses a line whose test, or whose check, is not there.
    lines = catchers.read(faults, suite, [u for u, _ in shards.units(shards.SUITE)])
    for label in filter(_group, faults):
        assert lines.get(label), "nothing is named to catch: " + label
    with open(os.path.join(ROOT, ".github", "workflows", "mutations.yml"), encoding="utf-8") as fh:
        assert "secrets." not in fh.read()
