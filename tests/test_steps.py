"""#260, C1: what a ticket owes, from the files it names and from nothing else.

`daw_steps.of_ticket(root, state)` gathers what `owed` is given: the files of
the box (`state.steps.files`), of the cause (the RCA's `## Files`, a BUG's) and
of the Spec; the steps added in the box; and the rules of the config the ticket
recorded. A doubt about any of them owes every step, and the reason says which.
`daw steps <ID>` prints it. What a BUG's cause says is `tests/test_steps_bug.py`'s,
and what the edges do with it is `tests/test_steps_gates.py`'s.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

ORDER = ["cause", "change", "spec", "threat", "test-first", "bug-test", "sast", "verify",
         "commit", "pr"]
ONLY_BUG = ("cause", "bug-test")
IDS = {"FEAT": "FEAT-007", "BUG": "FIX-007", "DOC": "DOC-007", "TASK": "TASK-007"}
LATER = "decided when the Spec or the cause names the files"


def every(type_):
    return [s for s in ORDER if type_ == "BUG" or s not in ONLY_BUG]


def steps():
    """The module, asked for inside a test: without it the test fails an assertion."""
    import daw_steps
    assert hasattr(daw_steps, "of_ticket"), "daw_steps has no `of_ticket`"
    return daw_steps


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    home, r = tmp_path / "home", tmp_path / "proj"
    home.mkdir()
    r.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    return r


def write(repo, rel, text):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def ticket(repo, type_, phase, files=(), added=(), **more):
    """A ticket of `type_` in `phase`, in its folder, with the config recorded."""
    import daw_config
    id_ = IDS[type_]
    state = {"phase": phase, "tier": type_, "ticket": id_, "graph": "2", "gates": {},
             "config": daw_config.record(str(repo), id_), "history": [],
             "steps": {"files": list(files), "added": list(added)}, **more}
    write(repo, "daw/tickets/%s/state.json" % id_, json.dumps(state))
    return state


def spec(repo, type_, *files):
    write(repo, "docs/daw/specs/spec-%s.md" % IDS[type_],
          "# Spec\n\n## Block 1: It\n\n**Files**\n%s\n**Required tests**\n- [ ] test_it\n"
          % "".join("- `%s` (new): it\n" % f for f in files))


def of(repo, state):
    return steps().of_ticket(str(repo), state)


def names(rows):
    return [row["step"] for row in rows]


def by_step(rows):
    return {row["step"]: row for row in rows}


def owes_everything(rows, type_, *why):
    assert names(rows) == every(type_), rows
    for row in rows:
        assert row["path"] is None and "every step is owed" in row["rule"], row
        for word in why:
            assert word in row["rule"], row


# ── C1: the steps of the table, each with its rule ───────────────────────────

def test_c1_a_feat_owes_what_its_type_owes_until_its_spec_names_the_files(repo):
    rows = of(repo, ticket(repo, "FEAT", "DEFINE"))
    assert names(rows) == ["change", "spec", "verify", "commit", "pr"]
    said = by_step(rows)
    for step in ("change", "spec"):
        assert said[step]["rule"] == "every FEAT, unless it only touches documentation"
    assert said["verify"]["rule"] == "goes with `spec`"
    assert {said[s]["rule"] for s in ("commit", "pr")} == {"every change"}


@pytest.mark.parametrize("files, owes, kind", [
    (["src/list.py"], ["change", "spec", "test-first", "sast", "verify", "commit", "pr"], "code"),
    (["src/auth/login.py"],
     ["change", "spec", "threat", "test-first", "sast", "verify", "commit", "pr"], "sensitive"),
    (["docs/guide.md", "README.md"], ["commit", "pr"], None)])
def test_c1_once_the_spec_names_its_files_the_table_says_what_it_owes(repo, files, owes, kind):
    state = ticket(repo, "FEAT", "PLAN")
    spec(repo, "FEAT", *files)
    rows = of(repo, state)
    assert names(rows) == owes
    for row in rows:
        assert row["rule"]
        if row["step"] in ("threat", "test-first", "sast"):
            assert row["rule"].startswith(kind + ": the built-in rule `"), row
            assert row["path"] == files[0]
    # The same input, the same answer.
    assert of(repo, state) == rows == of(repo, json.loads(json.dumps(state)))
    assert rows == steps().owed("FEAT", files, steps().rules_of(None), {}, [])


def test_c1_the_box_the_cause_and_the_spec_are_added_together(repo):
    state = ticket(repo, "BUG", "PLAN", files=["docs/a.md", "src/one.py"], added=["threat"])
    write(repo, "docs/daw/specs/rca-FIX-007.md",
          "# RCA\n\n## Files\n\n- src/two.py\n- `src/one.py`\n\n## Goals\n- It works.\n")
    write(repo, "docs/daw/specs/fix-FIX-007.md",
          "# Fix-plan\n\n## Solution — steps\n1. In `src/three.py:12`, keep it.\n"
          "2. In `src/four.py`, drop it.\n\n## Tests\n- `tests/test_it.py::test_a`\n")
    rows = of(repo, state)
    # Four files of code, and a BUG over three owes the Spec.
    assert names(rows) == [s for s in ORDER if s != "change"]
    said = by_step(rows)
    assert "a BUG over 4 files" in said["spec"]["rule"]
    assert "--owe" in said["threat"]["rule"]
    # Only a BUG has a cause: another ticket's file of that name adds nothing.
    other = ticket(repo, "TASK", "DEFINE", files=["docs/a.md"])
    write(repo, "docs/daw/specs/rca-TASK-007.md", "# RCA\n\n## Files\n- src/auth.py\n")
    assert names(of(repo, other)) == ["commit", "pr"]


def test_the_config_is_the_one_the_ticket_recorded_and_not_the_live_one(repo):
    write(repo, ".daw/config.yml", "version: 2\nsteps:\n  paths:\n    sensitive:\n      - core/**\n")
    state = ticket(repo, "TASK", "DEFINE", files=["core/sum.py"])
    write(repo, ".daw/config.yml", "version: 2\n")
    said = by_step(of(repo, state))
    assert "`core/**` of `steps.paths.sensitive`" in said["threat"]["rule"]


# ── What nobody can tell owes every step, and the reason says so ─────────────

@pytest.mark.parametrize("type_, phase, names_it", [
    ("DOC", "DEFINE", "--file"), ("TASK", "DEFINE", "--file"), ("BUG", "DEFINE", "## Files"),
    ("FEAT", "PLAN", "Spec"), ("TASK", "CODE", "--file")])
def test_a_ticket_whose_files_should_be_named_by_now_owes_every_step(repo, type_, phase, names_it):
    owes_everything(of(repo, ticket(repo, type_, phase)), type_, "no file is named", names_it)


@pytest.mark.parametrize("type_", sorted(IDS))
def test_a_ticket_with_no_steps_owes_every_step(repo, type_):
    state = ticket(repo, type_, "DEFINE", files=["docs/a.md"])
    spec(repo, type_, "docs/a.md")
    for given in (dict(state, steps=None), {k: v for k, v in state.items() if k != "steps"},
                  dict(state, steps={"files": "docs/a.md", "added": []}),
                  dict(state, steps={"files": ["docs/a.md"], "added": ["nap"]})):
        owes_everything(of(repo, given), type_, "`steps`")


def test_a_spec_that_names_no_file_or_cannot_be_read_owes_every_step(repo):
    state = ticket(repo, "FEAT", "PLAN", files=["docs/a.md"])
    assert names(of(repo, state)) == ["commit", "pr"]
    path = repo / "docs/daw/specs/spec-FEAT-007.md"
    write(repo, "docs/daw/specs/spec-FEAT-007.md", "# Spec\n\nNothing yet.\n")
    owes_everything(of(repo, state), "FEAT", "docs/daw/specs/spec-FEAT-007.md", "names no file")
    path.write_bytes(b"\xff\xfe## Block 1")
    owes_everything(of(repo, state), "FEAT", "spec-FEAT-007.md", "cannot be read")
    path.unlink()
    path.symlink_to(repo / "elsewhere.md")
    owes_everything(of(repo, state), "FEAT", "spec-FEAT-007.md", "cannot be read")
    path.unlink()
    path.mkdir()
    owes_everything(of(repo, state), "FEAT", "spec-FEAT-007.md", "cannot be read")


def test_a_config_that_is_not_the_recorded_one_owes_every_step(repo):
    write(repo, ".daw/config.yml", "version: 2\nsteps:\n  paths:\n    sensitive:\n      - docs/**\n")
    state = ticket(repo, "DOC", "DEFINE", files=["docs/a.md"])
    assert "threat" in names(of(repo, state))
    path = repo / "daw/tickets/DOC-007/config.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    level = next(lv for lv in ("organization", "repository") if record[lv])
    path.write_text(json.dumps(dict(record, **{level: dict(record[level], text="version: 2\n")})),
                    encoding="utf-8")
    owes_everything(of(repo, state), "DOC", "config")
    path.unlink()
    owes_everything(of(repo, state), "DOC", "config")
    owes_everything(of(repo, dict(state, config=None)), "DOC", "config")


def test_built_in_rules_nobody_can_read_owe_every_step(repo, monkeypatch):
    state = ticket(repo, "DOC", "DEFINE", files=["docs/a.md"])
    monkeypatch.setattr(steps(), "RULES", str(repo / "gone.json"))
    owes_everything(of(repo, state), "DOC", "gone.json")


def test_what_was_added_by_name_is_still_owed_with_every_step(repo):
    """`--owe` only adds, also where a TASK owes every step but those of a BUG."""
    rows = of(repo, ticket(repo, "TASK", "DEFINE", added=["cause"]))
    assert names(rows) == [s for s in ORDER if s != "bug-test"]


def test_a_paused_and_a_closed_ticket_are_read_from_their_last_entry(repo):
    for left, files in (("DEFINE", ["docs/a.md"]), ("CLOSEOUT", ["src/auth.py"])):
        open_ = ticket(repo, "TASK", left, files=files)
        rows = of(repo, open_)
        last = {"from": left, "to": "IDLE", "action": "pause: later", "ticket": "TASK-007",
                "tier": "TASK", "graph": "2", "steps": open_["steps"]}
        idle = {"phase": "IDLE", "tier": None, "ticket": None, "graph": None, "steps": None,
                "config": None, "gates": {}, "history": [last]}
        assert of(repo, idle) == rows and len(rows) < len(every("TASK")) + (left == "CLOSEOUT")
    # Its record is the one the journal witnessed, or it is no record at all: one
    # that is whole, and that nobody witnessed, is another.
    import daw_config
    write(repo, ".daw/config.yml", "version: 2\nsteps:\n  bug-files: 2\n")
    write(repo, "daw/tickets/TASK-007/config.json",
          json.dumps(daw_config.build_record(str(repo), "TASK-007")))
    owes_everything(of(repo, idle), "TASK", "config")


def test_a_gate_is_owed_when_one_of_its_steps_is():
    """`passed`, in the order of the edge; a gate nobody knows is owed."""
    every_gate = ["define", "spec", "threat", "tests", "sast", "verify", "commit", "pr", "release"]

    def left(type_, *owes):
        rows = [{"step": step, "rule": "", "path": None} for step in owes]
        return [row["gate"] for row in steps().passed(type_, every_gate, rows)]
    for step, gate in (("cause", "define"), ("change", "define"), ("spec", "spec"),
                       ("threat", "threat"), ("test-first", "tests"), ("bug-test", "tests"),
                       ("sast", "sast"), ("verify", "verify"), ("commit", "commit"), ("pr", "pr")):
        for type_ in IDS:
            assert left(type_, step) == [g for g in every_gate if g not in (gate, "release")]
    assert left("DOC", *ORDER) == []


def test_a_ticket_of_an_old_tier_has_no_steps(repo):
    for tier in ("FEATURE", "QUICK-FIX", None):
        with pytest.raises(ValueError):
            of(repo, {"phase": "DEFINE", "tier": tier, "ticket": "FEAT-007", "history": []})


# ── `daw steps <ID>` ─────────────────────────────────────────────────────────

def command(repo, *args):
    steps()
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "daw.py"), "steps", *args,
                           "--repo", str(repo)], capture_output=True, text=True, timeout=60)


def printed(got):
    assert got.returncode == 0, got.stderr
    return [line.split(None, 1) for line in got.stdout.splitlines()]


def test_the_command_prints_what_a_ticket_owes(repo):
    ticket(repo, "FEAT", "DEFINE")
    rows = printed(command(repo, "FEAT-007"))
    now = [step for step, said in rows if LATER not in said]
    later = [step for step, said in rows if LATER in said]
    assert now == ["change", "spec", "verify", "commit", "pr"]
    assert later == ["threat", "test-first", "sast"]
    spec(repo, "FEAT", "src/auth.py")
    got = command(repo, "FEAT-007")
    rows = dict(printed(got))
    assert list(rows) == every("FEAT") and "[src/auth.py]" in rows["threat"]
    assert LATER not in got.stdout


def test_the_command_says_why_everything_is_owed_and_decides_nothing_later(repo):
    ticket(repo, "TASK", "DEFINE")
    got = command(repo, "TASK-007")
    rows = printed(got)
    assert [r[0] for r in rows] == every("TASK") and LATER not in got.stdout
    assert all("no file is named" in said for _, said in rows)


def test_the_command_refuses_a_ticket_it_cannot_answer_for(repo):
    got = command(repo, "FEAT-009")
    assert got.returncode == 2 and got.stdout == "" and "FEAT-009 has no state here" in got.stderr
    got = command(repo, "../FEAT-009")
    assert got.returncode == 2 and got.stdout == "" and "no state here" in got.stderr
    state = ticket(repo, "FEAT", "PLAN")
    write(repo, "daw/tickets/FEAT-007/state.json", json.dumps(dict(
        {k: v for k, v in state.items() if k not in ("graph", "steps")}, tier="FEATURE")))
    got = command(repo, "FEAT-007")
    assert got.returncode == 2 and got.stdout == "" and "version 1" in got.stderr
    write(repo, "daw/tickets/FEAT-007/state.json", "{")
    got = command(repo, "FEAT-007")
    assert got.returncode == 2 and got.stdout == "" and "cannot be read" in got.stderr


@pytest.mark.parametrize("more", [["--type", "FEAT"], ["--file", "a.md"], ["--owe", "threat"]])
def test_an_id_goes_with_no_question_of_its_own(repo, more):
    ticket(repo, "FEAT", "DEFINE")
    got = command(repo, "FEAT-007", *more)
    assert got.returncode == 2 and "usage: daw steps" in got.stderr and got.stdout == ""
