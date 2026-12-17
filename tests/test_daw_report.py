"""`daw report`: where a ticket's time went, read from what the hooks recorded.

The fixture under `tests/fixtures/report/feat-001/` is a FEATURE ticket whose
every moment is known (CLASSIFY → … → CLOSEOUT, one corrective VERIFY → CODE
loop, three subagents, four waits for the person, and a later ticket that
must not leak in), and `expected.json` is what the report must say about it,
worked out by hand. The fixture's state and journal are stored without their
leading dot (the repository ignores those names) and copied into a scratch
repository for each run, which is also how the tests check the report writes
nothing.
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAW_PY = os.path.join(ROOT, "daw", "scripts", "daw.py")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "report", "feat-001")


def _repo(tmp_path, journal=None):
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copy(os.path.join(FIXTURE, "state.json"), repo / ".daw-state.json")
    if journal is None:
        shutil.copy(os.path.join(FIXTURE, "journal.jsonl"), repo / ".daw-journal.jsonl")
    else:
        with open(repo / ".daw-journal.jsonl", "w", encoding="utf-8") as fh:
            for rec in journal:
                fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return repo


def _fixture_journal():
    with open(os.path.join(FIXTURE, "journal.jsonl"), encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _run(repo, *args):
    return subprocess.run([sys.executable, DAW_PY, "report", *args, "--repo", str(repo)],
                          capture_output=True, text=True)


def _expected():
    with open(os.path.join(FIXTURE, "expected.json"), encoding="utf-8") as fh:
        return json.load(fh)


def _dur(v):
    h, rest = divmod(v, 3600)
    m, s = divmod(rest, 60)
    return "%dh%02dm%02ds" % (h, m, s) if h else ("%dm%02ds" % (m, s) if m else "%ds" % s)


# ── C4: the fixture's figures, in --json and in text ─────────────────────────

def test_the_json_report_has_the_fixtures_figures_for_every_phase(tmp_path):
    r = _run(_repo(tmp_path), "FEAT-001", "--json")
    assert r.returncode == 0, r.stderr
    got, want = json.loads(r.stdout), _expected()
    assert [p["phase"] for p in got["phases"]] == [p["phase"] for p in want["phases"]]
    for g, w in zip(got["phases"], want["phases"]):
        assert g == w, "phase %s: %r != %r" % (w["phase"], g, w)
    for key in ("totals", "retries", "not_measured", "untimed", "models", "tier"):
        assert got[key] == want[key], (key, got[key], want[key])


def test_the_text_report_says_the_same_figures(tmp_path):
    r = _run(_repo(tmp_path), "FEAT-001")
    assert r.returncode == 0, r.stderr
    text = r.stdout
    for p in _expected()["phases"]:
        row = re.search(r"^%s\s+(\S+)\s+(\S+)\s+(\S+)\s+(\d+)$" % p["phase"], text, re.M)
        assert row, "no row for %s in:\n%s" % (p["phase"], text)
        assert row.groups() == (_dur(p["wall"]), _dur(p["agent"]), _dur(p["human_wait"]),
                                str(p["retries"])), (p["phase"], row.groups())
        for name, s in p["subagents"].items():
            line = "  subagent %s: %d run%s, %s" % (name, s["runs"], "" if s["runs"] == 1 else "s",
                                                   _dur(s["total"]))
            assert line in text, (line, text)
    t = _expected()["totals"]
    assert re.search(r"^total\s+%s\s+%s\s+%s\s+%d$" % (_dur(t["wall"]), _dur(t["agent"]),
                                                      _dur(t["human_wait"]), t["retries"]),
                     text, re.M), text
    assert "retries: 2 (1 backward edge, 1 spent)" in text
    assert "Not measured on this tool" not in text


def test_the_next_tickets_records_stay_out_of_this_one(tmp_path):
    got = json.loads(_run(_repo(tmp_path), "FEAT-001", "--json").stdout)
    code = next(p for p in got["phases"] if p["phase"] == "CODE")
    assert code["subagents"]["daw-implementer"]["runs"] == 2, \
        "FIX-002's implementer run, an hour after FEAT-001 closed, was counted in it"


def test_an_unmatched_start_is_a_run_with_no_duration(tmp_path):
    journal = [r for r in _fixture_journal()
               if not (r.get("record") == "subagent" and r.get("name") == "daw-reviewer"
                       and r.get("event") == "end")]
    got = json.loads(_run(_repo(tmp_path, journal), "FEAT-001", "--json").stdout)
    define = next(p for p in got["phases"] if p["phase"] == "DEFINE")
    assert define["subagents"]["daw-reviewer"] == {"runs": 1, "total": 0, "untimed_runs": 1}


# ── C5: what the tool cannot measure is said, never shown as zero ────────────

def _codex_journal():
    """The same ticket, worked on a tool whose hooks see no prompt and no
    subagent: its session record says so, and it wrote no turn or subagent."""
    out = []
    for r in _fixture_journal():
        if r.get("record") == "session":
            r = dict(r, tool="codex", model="unknown",
                     measures={"human_wait": False, "subagents": False, "model": False})
        if r.get("record") in ("turn", "subagent"):
            continue
        out.append(r)
    return out


def test_a_tool_with_no_prompt_or_subagent_event_lists_them_as_not_measured(tmp_path):
    repo = _repo(tmp_path, _codex_journal())
    got = json.loads(_run(repo, "FEAT-001", "--json").stdout)
    assert got["not_measured"] == ["human_wait", "subagents", "model"], got["not_measured"]
    for p in got["phases"]:
        assert p["human_wait"] == "not measured" and p["agent"] == "not measured", p
        assert p["subagents"] == "not measured", p
        assert isinstance(p["wall"], int), "wall time is always measured"
    assert got["totals"]["human_wait"] == "not measured"
    assert got["models"] == "not measured"

    text = _run(repo, "FEAT-001").stdout
    section = text.split("Not measured on this tool", 1)
    assert len(section) == 2, text
    for words in ("human wait", "subagents", "model"):
        assert words in section[1], (words, section[1])
    for p in got["phases"]:
        row = re.search(r"^%s\s+(\S+)\s+(.*)$" % p["phase"], text, re.M)
        assert row and "0s" not in row.group(2) and "not measured" in row.group(2), row


def test_no_session_record_at_all_is_nothing_measured_never_zero(tmp_path):
    journal = [r for r in _codex_journal() if r.get("record") != "session"]
    got = json.loads(_run(_repo(tmp_path, journal), "FEAT-001", "--json").stdout)
    assert got["not_measured"] == ["human_wait", "subagents", "model"]
    assert all(p["human_wait"] == "not measured" for p in got["phases"])


def test_one_measure_missing_leaves_the_others_reported(tmp_path):
    journal = []
    for r in _fixture_journal():
        if r.get("record") == "session":
            r = dict(r, measures={"human_wait": "last-tool", "subagents": False, "model": True})
        journal.append(r)
    got = json.loads(_run(_repo(tmp_path, journal), "FEAT-001", "--json").stdout)
    assert got["not_measured"] == ["subagents"]
    classify = got["phases"][0]
    assert classify["human_wait"] == 180 and classify["subagents"] == "not measured"


# ── C6: records written before `at` existed are untimed, and counted ────────

def test_records_without_a_moment_are_untimed_and_the_totals_say_how_many(tmp_path):
    journal, dropped = [], 0
    for r in _fixture_journal():
        # A gates, block, spent and receipt record from before #97: no `at`.
        if r.get("record") in ("gates", "block", "spent", "receipt") and r.get("at"):
            r = {k: v for k, v in r.items() if k != "at"}
            dropped += 1
        journal.append(r)
    # And two turns written by an older hook, also without a moment.
    old_turn = {"record": "turn", "idle_since": "2026-03-02T09:21:00Z", "idle_from": "stop"}
    at = next(i for i, r in enumerate(journal) if r.get("to") == "PLAN")
    journal[at:at] = [old_turn, dict(old_turn)]
    dropped += 2
    got = json.loads(_run(_repo(tmp_path, journal), "FEAT-001", "--json").stdout)
    assert got["untimed"] == dropped == 6, got["untimed"]
    assert got["totals"]["untimed"] == dropped
    define = next(p for p in got["phases"] if p["phase"] == "DEFINE")
    assert define["human_wait"] == 600, "an untimed turn was counted as some wait: %r" % define
    assert got["retries"]["spent"] == 0, "an untimed spent record was placed anyway"

    (tmp_path / "t").mkdir()
    text = _run(_repo(tmp_path / "t", journal), "FEAT-001").stdout
    assert "6 records untimed, left out" in text, text


def test_an_untimed_record_of_another_ticket_is_not_counted_here(tmp_path):
    journal = _fixture_journal() + [{"record": "gates", "gates": {}, "ticket": "FIX-002",
                                     "phase": "CLASSIFY"}]
    got = json.loads(_run(_repo(tmp_path, journal), "FEAT-001", "--json").stdout)
    assert got["untimed"] == 0


# ── C7: a ticket that does not exist ─────────────────────────────────────────

def test_a_ticket_with_no_transition_exits_non_zero_naming_it_and_writes_nothing(tmp_path):
    repo = _repo(tmp_path)
    before = {p: (repo / p).read_bytes() for p in os.listdir(repo)}
    r = _run(repo, "NOPE-404")
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert r.stdout == ""
    assert "daw report: no ticket NOPE-404 in " in r.stderr and ".daw-state.json" in r.stderr, \
        r.stderr
    after = {p: (repo / p).read_bytes() for p in os.listdir(repo)}
    assert after == before, "the report wrote to the repository"


def test_a_repo_with_no_state_at_all_names_the_ticket_too(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    r = _run(empty, "FEAT-001", "--json")
    assert r.returncode == 2 and "FEAT-001" in r.stderr and r.stdout == ""
    assert os.listdir(empty) == []


def test_the_report_never_writes_even_when_it_succeeds(tmp_path):
    repo = _repo(tmp_path)
    before = {p: (repo / p).read_bytes() for p in os.listdir(repo)}
    assert _run(repo, "FEAT-001").returncode == 0
    assert _run(repo, "FEAT-001", "--json").returncode == 0
    assert {p: (repo / p).read_bytes() for p in os.listdir(repo)} == before


# ── C8: the reference ticket, fixed so speed work measures the same thing ────

REFERENCE = os.path.join(ROOT, "evals", "reference", "feature-001")


def test_the_reference_ticket_has_its_files_and_they_are_well_formed():
    yaml = pytest.importorskip("yaml")
    for name in ("README.md", "request.md", "answers.yaml"):
        p = os.path.join(REFERENCE, name)
        assert os.path.isfile(p), "evals/reference/feature-001/%s is missing" % name
        with open(p, encoding="utf-8") as fh:
            assert fh.read().strip(), "%s is empty" % name
    with open(os.path.join(REFERENCE, "answers.yaml"), encoding="utf-8") as fh:
        answers = yaml.safe_load(fh)
    assert answers.get("ticket") == "FEAT-001" and answers.get("tier") == "FEATURE", answers
    steps = answers.get("answers")
    assert isinstance(steps, list) and steps, "no answer for any approval"
    for i, step in enumerate(steps):
        assert isinstance(step, dict), (i, step)
        assert isinstance(step.get("at"), str) and step["at"].strip(), (i, step)
        assert isinstance(step.get("answer"), str) and step["answer"].strip(), (i, step)
    # Every approval FEATURE asks for, in pipeline order, has its answer.
    order = [s["at"] for s in steps]
    for gate in ("classify", "prd", "spec", "commit", "pr"):
        assert gate in order, "no answer for the %s approval: %r" % (gate, order)

    fixture = os.path.join(REFERENCE, "fixture")
    assert os.path.isdir(fixture)
    files = [os.path.relpath(os.path.join(b, f), fixture)
             for b, _, fs in os.walk(fixture) for f in fs]
    assert any(f.endswith(".py") for f in files), "the starting repository holds no code"
    assert any(f.startswith("tests" + os.sep) for f in files), "the starting repository has no tests"
    for f in files:
        if f.endswith(".py"):
            with open(os.path.join(fixture, f), encoding="utf-8") as fh:
                compile(fh.read(), f, "exec")
    with open(os.path.join(REFERENCE, "README.md"), encoding="utf-8") as fh:
        readme = fh.read()
    assert "daw report FEAT-001" in readme and "paid" in readme.lower(), \
        "the README does not say how to run it by hand and what to record"


def test_no_ci_job_runs_the_reference_ticket():
    wf = os.path.join(ROOT, ".github", "workflows")
    named = []
    for name in sorted(os.listdir(wf)) if os.path.isdir(wf) else []:
        with open(os.path.join(wf, name), encoding="utf-8") as fh:
            if "evals/reference" in fh.read():
                named.append(name)
    assert named == [], "a workflow names evals/reference: %s" % named
    for rel in ("Makefile", "dx.mk"):
        p = os.path.join(ROOT, rel)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                assert "evals/reference" not in fh.read(), rel
