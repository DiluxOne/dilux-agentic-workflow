"""#285: a step that came up halfway is earned where the ticket stands.

An edge passed a gate because no file the ticket named owed its step. Then CODE
goes to write a sensitive file: the write hook refuses it, naming the step and
its commands, until the threat model is made. `transition.py --claim` earns the
gate in CODE, VERIFY or CLOSEOUT, and nothing else of the ticket moves. The
journal and `history.md` say which step, when and which file.

The tickets are walked by the real scripts, in repositories with a bare `origin`,
and `daw verify` runs on a clone, as CI does. No model and no forge.
"""
import importlib.util
import json
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_added_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load("test_steps_real")            # a ticket walked by hand, and what changed in it
F = _load("test_specs_fix")             # a BUG's documents, its scan and its reports
S, G, vt = R.S, R.S.G, R.vt
P, V, D = F.P, F.V, F.D
TICKET, BRANCH, CODE, LOGIN = F.TICKET, F.BRANCH, "app/export.py", "src/auth/login.py"
THREAT = "docs/daw/security/threat-%s.md" % TICKET
VERDICT = """# Verify FIX-001

## Criteria
- AC-01: PASSED
- AC-02: PASSED

## Steps
- Step 1: PASSED
- Step 2: PASSED

## Tests
- Test 1 (test_header): passed
- Test 2 (test_empty, a missing file): passed
- Test 3 (sad path, an invalid byte): passed

## Lint
No linter is configured in this project.

## Coverage
- Line: 91%
- Branch: 85%
- Function: 88%

## Security
Medium: 0, High: 0, Critical: 0

## Verdict
PASSED
"""


def writes(repo, rel):
    """What the write hook says of a write of `rel`: "" when it goes through."""
    r = P.hook(repo, "pre", rel)
    assert r.returncode in (0, 2), r.stderr
    return r.stderr if r.returncode else ""


def added(repo):
    """The `step-added` records of the ticket's journal."""
    return [e for e in P.journal(repo) if e.get("record") == "step-added"]


def claim(repo, *gates):
    return P.transition(repo, *[word for gate in gates for word in ("--claim", gate)], "--write")


def to(repo, phase):
    return P.transition(repo, "--to", phase, "--action", "on: " + phase, "--write")


def threat_model(repo):
    """The model of the login, made and validated. The ticket has no Spec, so it
    is checked against the files of its cause, and names one of them."""
    P.write(repo, THREAT, P._fixture('cat > "$VTM/threat-FEAT-001.md" <<\'TMEOF\'', "TMEOF")
            .replace("FEAT-001", TICKET).replace("app/routes/public.py", LOGIN)
            .replace("docs/daw/specs/spec-%s.md" % TICKET, F.RCA)
            .replace("| Block 1 |", "| `%s` calls it |" % CODE))
    P.ok(F.validate(repo, "validate_threat.py", THREAT))


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """A BUG in CODE whose cause names plain code, so it passed `spec` and
    `threat`, with its fix committed and the gates of CODE earned."""
    def walk(repo):
        F.to_define(repo, "BUG")
        P.write(repo, F.RCA, F.with_line(F.RCA_TEXT) + "\n## Files\n- %s\n- %s\n" % (CODE, F.TEST))
        F.approve_define(repo)
        P.ok(to(repo, "CODE"))
        F.reports(repo, "BUG")
        G.hooks_pass(repo)
    return F.built(tmp_path_factory, "steps-added", walk)


@pytest.fixture()
def bug(built, tmp_path, monkeypatch):
    return V.copy_of(built, tmp_path, monkeypatch)


# ── C1: the write is stopped, and goes on once the threat model is made ──────

def test_c1_the_write_is_stopped_and_goes_on_in_the_same_ticket_and_branch(bug):
    before = V.state(bug)
    assert before["history"][-2]["passed"] == S.whys("BUG", "spec", "threat")
    assert writes(bug, CODE) == ""
    said = writes(bug, LOGIN)
    for word in ("`%s` owes a threat model (the step `threat`)" % LOGIN,
                 "sensitive: the built-in rule `**/*auth*/**`",
                 "`python3 .daw/scripts/validate_threat.py %s --tier BUG`" % THREAT,
                 "`python3 .daw/scripts/transition.py --claim threat --write`",
                 "earn it here, in CODE", "It owes `spec` too"):
        assert word in said, said or "the write of %s went through" % LOGIN
    # Stopped again for as long as nobody makes it, and the state did not move.
    assert writes(bug, LOGIN) == said and V.state(bug) == before
    r = claim(bug, "threat")
    assert r.returncode == 2 and "there is no threat model to claim it for" in r.stderr, r.stderr
    threat_model(bug)
    assert writes(bug, LOGIN) == said
    P.ok(claim(bug, "threat"))
    G.hooks_pass(bug)
    assert writes(bug, LOGIN) == ""
    now = V.state(bug)
    event = now["history"].pop()
    assert (event["from"], event["to"], event["action"]) == ("CODE", "CODE", "claim: threat")
    assert now == dict(before, gates=dict(before["gates"], threat=True))
    assert P.git(bug, "branch", "--show-current") == BRANCH


PATCH = "*** Begin Patch\n*** Add File: %s\n+x = 1\n*** End Patch\n" % LOGIN
WRITE = {"file_path": LOGIN, "content": "x = 1\n"}
# The write of the login as each tool's hook gets it; OpenCode's has no dialect of its own.
ENVELOPES = {
    "standard": {"tool_name": "Write", "tool_input": WRITE},
    "copilot": {"toolName": "create", "toolArgs": json.dumps({"path": LOGIN, "content": "x = 1"})},
    "cursor": {"tool_name": "Write", "tool_input": WRITE},
    "gemini": {"tool_name": "write_file", "tool_input": WRITE},
    "codex": {"tool_name": "apply_patch", "tool_input": {"command": PATCH}},
    "opencode": {"tool_name": "apply_patch", "tool_input": {"patchText": PATCH}}}


@pytest.mark.parametrize("tool", sorted(ENVELOPES))
def test_each_tool_is_stopped_through_the_one_hook(bug, tool):
    r = P.run(bug, P.GATE, "--dialect", "standard" if tool == "opencode" else tool, "--mode", "pre",
              "--graph", P.GRAPH, "--repo", str(bug), stdin=json.dumps(ENVELOPES[tool]))
    assert r.returncode == 2 and "owes a threat model" in r.stderr, r.stderr
    assert "--claim threat --write" in r.stderr, r.stderr
    assert [e["path"] for e in added(bug)] == [LOGIN]


# ── C2: what was done before it stays, and the record names the file ─────────

def receipts(repo):
    folder = P.folder(repo) / "receipts"
    return {name: (folder / name).read_bytes() for name in P.receipt_names(repo)}


def committed(repo):
    return P.git(repo, "rev-list", "--reverse", "HEAD").split()


def the_spec(repo):
    """The fix-plan of the login, validated and scanned."""
    P.write(repo, F.PLAN, F.fix_plan().replace("src/config/loader.ts", LOGIN))
    P.ok(F.validate(repo, "validate_spec.py", F.PLAN))
    F.scan(repo)


@pytest.fixture(scope="module")
def closed(built, tmp_path_factory):
    """The BUG walked to its close: the login asked for, in CODE, a threat model
    and then a Spec. With what it held before the step came up."""
    base = tmp_path_factory.mktemp("steps-added-closed")
    with pytest.MonkeyPatch.context() as mp:
        repo = V.copy_of(built, base, mp)
        _load("test_specs_flow").stand_ins(base, mp, (BRANCH,))
        P.write(repo, ".daw-work/review-block-1.md", "verifier: PASS\narch: PASS\n")
        P.ok(P.transition(repo, "--block", "1/2", "--write"))
        before = {"state": V.state(repo), "commits": committed(repo), "receipts": receipts(repo),
                  "journal": P.journal(repo)}
        assert "owes a threat model" in writes(repo, LOGIN)
        threat_model(repo)
        P.ok(claim(repo, "threat"))
        P.write(repo, LOGIN, "def login():\n    return 1\n")
        V.commit_mine(repo, "fix: the login")
        before["asked"] = to(repo, "VERIFY")
        the_spec(repo)
        P.ok(claim(repo, "spec"))
        before["after"] = V.state(repo)
        G.hooks_pass(repo)
        V.commit_mine(repo, "docs: the fix-plan")
        P.ok(to(repo, "VERIFY"))
        P.write(repo, "docs/daw/reports/verify-%s.md" % TICKET, VERDICT)
        P.ok(F.validate(repo, "validate_verify.py", "docs/daw/reports/verify-%s.md" % TICKET))
        V.commit_mine(repo, "docs: the verdict")
        P.ok(claim(repo, "verify"))
        P.ok(to(repo, "CLOSEOUT"))
        if P.git(repo, "status", "--porcelain"):
            P.git(repo, "commit", "-q", "-a", "-m", "fix: the header")
        P.ok(claim(repo, "commit"))
        P.git(repo, "push", "-q", "origin", "HEAD")
        P.ok(claim(repo, "pr"))
        P.ok(to(repo, "IDLE"))
        G.hooks_pass(repo)
        P.git(repo, "push", "-q", "origin", "HEAD")
    return base, before


def test_c2_its_earlier_commits_receipts_and_marker_are_the_same_ones(closed):
    base, before = closed
    repo = base / "w" / "first"
    assert V.state(repo)["phase"] == "IDLE"
    assert committed(repo)[:len(before["commits"])] == before["commits"]
    held = receipts(repo)
    assert before["receipts"] and {n: held[n] for n in before["receipts"]} == before["receipts"]
    assert P.journal(repo)[:len(before["journal"])] == before["journal"]
    assert not [e for e in P.journal(repo) if e.get("record") == "spent"]
    # It never went back, and the claims moved the gates and nothing else.
    saved = V.state(repo)
    assert G.phases(saved) == G.FULL
    was, now = before["state"], dict(before["after"])
    assert now.pop("history")[:len(was["history"])] == was["history"] and was["block"] == "1/2"
    assert now == dict({k: v for k, v in was.items() if k != "history"},
                       gates=dict(was["gates"], spec=True, threat=True))


def test_c2_the_record_says_which_file_asked_for_it(closed):
    base, before = closed
    repo = base / "w" / "first"
    record, = added(repo)
    at = record.pop("at")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", at)
    assert record == {"record": "step-added", "steps": ["spec", "threat"], "path": LOGIN,
                      "rule": "sensitive: the built-in rule `**/*auth*/**`", "phase": "CODE",
                      "ticket": TICKET}
    lines = [ln for ln in (P.folder(repo) / "history.md").read_text(encoding="utf-8").splitlines()
             if ln.startswith("- ")]
    line = "- %s · step added in CODE · spec, threat · %s [%s]" % (at, record["rule"], LOGIN)
    assert line in lines
    # In its place: after the edge that passed it, and before the claim that earned it.
    edge, = [i for i, ln in enumerate(lines) if " · PLAN → CODE · " in ln]
    claims = [i for i, ln in enumerate(lines) if " · CODE → CODE · " in ln]
    assert edge < claims[0] < lines.index(line) < claims[1], lines
    assert "· passed: spec (" in lines[edge]
    # The edge out of CODE asked for the Spec, and said how to earn it there.
    asked = before["asked"]
    assert asked.returncode == 2
    for word in ("PLAN->CODE was taken", "owes `spec`", "[%s]" % LOGIN, "Earn it in CODE",
                 "validate_spec.py %s --tier BUG" % F.PLAN, "impact_scan.py --validate",
                 "--claim spec --write", "Go back to PLAN"):
        assert word in asked.stderr, asked.stderr


def test_c2_daw_verify_passes_it_on_a_clone(closed, tmp_path, monkeypatch):
    base, _ = closed
    D._set_env(base / "w" / "home", monkeypatch)
    there = tmp_path / "ci"
    P.git(tmp_path, "clone", "-q", "--branch", BRANCH, str(base / "w" / "origin.git"), str(there))
    r = D.verify(there, branch=BRANCH, today=None)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
    # The scan that the claim of the Spec read is in its evidence, as its edge leaves it.
    assert (P.folder(there) / "evidence" / ("impact-scan-%s.md" % TICKET)).is_file()
    # A record nobody wrote in the journal is one `history.md` does not say.
    path = P.folder(there) / "journal.jsonl"
    path.write_text("".join(ln for ln in path.read_text(encoding="utf-8").splitlines(True)
                            if "step-added" not in ln), encoding="utf-8")
    r = D.verify(there, branch=BRANCH, today=None)
    assert r.returncode == 1 and "history.md" in r.stdout


# ── The record: once for a path, and only of what may be the ticket's ────────

def test_a_path_has_one_line_however_often_it_asks(bug):
    for _ in range(3):
        assert "owes a threat model" in writes(bug, LOGIN)
    record, = added(bug)
    # The file, the marker and the edge come after it, and it says so already.
    R.sensitive(bug)
    V.commit_mine(bug, "fix: the login")
    P.write(bug, ".daw-work/review-block-1.md", "verifier: PASS\narch: PASS\n")
    for r in (P.transition(bug, "--block", "1/2", "--write"), to(bug, "VERIFY")):
        assert r.returncode == 2 and "owes `spec`" in r.stderr, r.stderr
    assert added(bug) == [record]
    # Another file is another line, with the order they came in kept.
    assert "src/auth/session.py" in writes(bug, "src/auth/session.py")
    assert [e["path"] for e in added(bug)] == [LOGIN, "src/auth/session.py"]
    G.hooks_pass(bug)


@pytest.mark.parametrize("move", [("--block", "1/2"), ("--to", "VERIFY", "--action", "done")])
def test_the_marker_and_the_edge_record_a_tracked_file_and_a_preview_nothing(bug, move):
    P.write(bug, ".daw-work/review-block-1.md", "verifier: PASS\narch: PASS\n")
    R.sensitive(bug)
    # Git does not hold it yet: it is asked for, and may never be the ticket's.
    r = P.transition(bug, *move, "--write")
    assert r.returncode == 2 and "[%s]" % LOGIN in r.stderr, r.stderr
    assert added(bug) == []
    P.git(bug, "add", "--", LOGIN)
    P.transition(bug, *move)
    assert added(bug) == []
    r = P.transition(bug, *move, "--write")
    assert r.returncode == 2 and "[%s]" % LOGIN in r.stderr, r.stderr
    record, = added(bug)
    assert (record["path"], record["steps"], record["phase"]) == (LOGIN, ["spec", "threat"], "CODE")
    G.hooks_pass(bug)


def test_a_file_committed_after_its_step_was_earned_is_named_too(bug):
    R.sensitive(bug)
    threat_model(bug)
    the_spec(bug)
    P.ok(claim(bug, "spec", "threat"))
    assert added(bug) == []
    V.commit_mine(bug, "fix: the login")
    P.ok(to(bug, "VERIFY"))
    record, = added(bug)
    assert record["path"] == LOGIN and record["phase"] == "CODE"
    lines = (P.folder(bug) / "history.md").read_text(encoding="utf-8").splitlines()
    assert "step added in CODE" in lines[-2] and "CODE → VERIFY" in lines[-1], lines
    G.hooks_pass(bug)


def test_a_recorded_path_counts_though_the_file_is_not_there(bug):
    state = V.state(bug)
    graph = vt.graph_for(S.GRAPH, state)
    assert "threat" not in R.owed(bug, state)
    assert "owes a threat model" in writes(bug, LOGIN)
    assert not (bug / LOGIN).exists() and LOGIN not in R.changed(bug)
    row = R.owed(bug, state)["threat"]
    assert row["path"] == LOGIN and row == R.owed(bug, state, commits=True)["threat"]
    assert "[%s]" % LOGIN in vt.added_refusal(str(bug), state, graph)
    # Nor does another ticket's count, nor one of a run that was opened again.
    steps = R.steps()
    lines = P.journal(bug)
    assert steps.recorded(lines, TICKET) == [LOGIN]
    assert steps.recorded(lines, "FIX-002") == []
    again = lines + [{"from": "CLASSIFY", "to": "DEFINE", "ticket": TICKET}]
    assert steps.recorded(again, TICKET) == []
    assert steps.recorded(again + lines[-1:], TICKET) == [LOGIN]


def test_a_path_cannot_write_a_line_of_its_own(bug):
    """A name with a line break is shown escaped, and the record keeps it as it is."""
    rel = "src/auth/a\n- 2026-01-01T00:00:00Z · CODE → VERIFY.py"
    said = writes(bug, rel)
    assert "src/auth/a\\n- 2026" in said, said
    assert [e["path"] for e in added(bug)] == [rel]
    text = (P.folder(bug) / "history.md").read_text(encoding="utf-8")
    line, = [ln for ln in text.splitlines() if "step added in" in ln]
    assert line.endswith("[src/auth/a\\n- 2026-01-01T00:00:00Z · CODE → VERIFY.py]")
    G.hooks_pass(bug)


# ── By hand: the hooks, and the limits of the stop ───────────────────────────

project = R.project


def stopped(project, state, rel, tool="Write"):
    """What `decide_pre` says of a write of `rel`, the ticket of `state` on the disk."""
    path = str(project / ".daw-state.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    try:
        return vt.decide_pre(path, S.GRAPH, tool, {"file_path": rel, **(
            {"content": "x"} if tool == "Write" else {})}, [rel], repo=str(project)) or ""
    except vt.Block as why:
        return str(why)


def records(project):
    path = project / ".daw-journal.jsonl"
    return [e for e in map(json.loads, path.read_text(encoding="utf-8").splitlines())
            if e.get("record") == "step-added"]


def test_what_the_stop_does_not_ask_about(project, monkeypatch):
    P.write(project, ".gitignore", "*.pyc\nbuild/\n")
    old = R.in_code(project)
    asked = "owes a threat model"
    assert asked in stopped(project, old, LOGIN)
    # What DAW writes by itself, what git ignores, plain code, a file that owes
    # a Spec and no threat model, another repository's file, and a read.
    for rel in (".daw-work/auth/draft.py", "docs/daw/specs/decisions-TASK-007.md",
                "build/auth/login.py", "src/list.py", "src/cli/run.py", "docs/auth.md",
                str(project.parent / "other" / "auth.py")):
        assert stopped(project, old, rel) == "", rel
    assert stopped(project, old, LOGIN, tool="Read") == ""
    # A file git holds is no ignored one, whatever `.gitignore` says.
    P.write(project, "build/auth/held.py", "x\n")
    P.git(project, "add", "-f", "build/auth/held.py")
    assert asked in stopped(project, old, "build/auth/held.py")
    assert [e["path"] for e in records(project)] == [LOGIN, "build/auth/held.py"]
    # A ticket whose edge asked for the model, which is asked no more than that,
    # and one of version 1.
    monkeypatch.setattr(R.steps(), "of_path", lambda *_: pytest.fail("it was asked"))
    for entry in old["history"]:
        if entry["to"] == "CODE":
            entry["passed"] = S.whys("TASK", "spec")
    assert stopped(project, old, LOGIN) == ""
    one = S.state("CODE", ticket="FEAT-001", tier="FEATURE", history=[
        S.entry("IDLE", "CLASSIFY", ticket="FEAT-001"),
        S.entry("PLAN", "CODE", ticket="FEAT-001", tier="FEATURE", passed=S.whys("TASK", "threat"))])
    assert stopped(project, one, LOGIN) == ""


@pytest.mark.parametrize("phase, stops", [("PLAN", False), ("CODE", True), ("CLOSEOUT", True),
                                          ("IDLE", False)])
def test_the_stop_is_for_a_ticket_past_the_edge_that_passed_it(project, phase, stops):
    """A file of `docs/` no phase forbids: only the step can stop it."""
    old = R.in_code(project, "CLOSEOUT" if phase == "IDLE" else phase)
    if phase == "IDLE":
        old = dict(S.moved(old, "IDLE"), ticket=None, tier=None, graph=None, steps=None,
                   config=None, what=None)
    said = stopped(project, old, "docs/auth/login.py")
    assert ("owes a threat model" in said) is stops, said


def test_a_type_with_no_cause_is_told_that_the_spec_comes_first(project):
    said = stopped(project, R.in_code(project), LOGIN)
    spec, threat = said.index("--claim spec --write"), said.index("--claim threat --write")
    assert spec < threat and "docs/daw/specs/spec-TASK-007.md --tier TASK" in said
    assert "The Spec comes first" in said and "It owes `change`, `spec` too" in said, said


def test_rules_nobody_can_read_stop_the_write(project):
    old = dict(R.in_code(project), config={"digest": "0" * 64, "workspace_sha": None})
    said = stopped(project, old, "src/list.py")
    assert "owes a threat model" in said and "so every step is owed" in said, said


def test_a_blocks_own_run_is_refused_and_writes_no_record(project, monkeypatch):
    old = R.in_code(project)
    path = str(project / ".daw-state.json")
    assert stopped(project, old, "src/list.py") == ""
    monkeypatch.setenv("DAW_RUN_BLOCK", "1")
    why = vt.sensitive_write_denied(str(project / LOGIN), str(project), old, path, S.GRAPH)
    assert "owes a threat model" in why and records(project) == []
    monkeypatch.delenv("DAW_RUN_BLOCK")
    vt.sensitive_write_denied(str(project / LOGIN), str(project), old, path, S.GRAPH)
    assert [e["path"] for e in records(project)] == [LOGIN]


def test_both_hooks_record_the_file_at_the_marker_and_at_the_edge(project):
    """A state written by hand: the hook that refuses it leaves the record."""
    R.reviewed(project)
    for hook, state in ((S.pre, "marker"), (S.pre, "edge"), ("post", "marker"), ("post", "edge")):
        journal = project / ".daw-journal.jsonl"
        if journal.exists():
            journal.unlink()
        P.git(project, "rm", "-q", "-f", "--ignore-unmatch", LOGIN)
        old = R.in_code(project, gates={"tests": True, "sast": True})
        new = dict(old, block="1/2") if state == "marker" else S.moved(old, "VERIFY")
        assert R.lands(project, dict(old, gates={})) == ""
        R.sensitive(project)
        for tracked in (False, True):
            if tracked:
                P.git(project, "add", "--", LOGIN)
            why = R.lands(project, new) if hook == "post" else S.pre(project, old, new)
            assert "[%s]" % LOGIN in why, (state, why)
            assert [(e["path"], e["phase"], e["steps"]) for e in records(project)] == (
                [(LOGIN, "CODE", ["change", "spec", "threat"])] if tracked else []), (state, tracked)


# ── The claim: only of a gate an edge passed and the ticket owes now ─────────

def test_the_helper_claims_only_what_was_passed_and_is_owed(bug):
    before = V.state(bug)
    for gate in ("spec", "threat"):
        r = claim(bug, gate)
        assert r.returncode == 2 and "the ticket does not owe it now" in r.stderr, r.stderr
    r = claim(bug, "verify")            # CODE's edge is still to be taken
    assert r.returncode == 2 and V.state(bug) == before
    assert "owes a threat model" in writes(bug, LOGIN)
    P.write(bug, F.PLAN, F.fix_plan().replace("src/config/loader.ts", LOGIN))
    P.ok(F.validate(bug, "validate_spec.py", F.PLAN))
    r = claim(bug, "spec")
    assert r.returncode == 2 and "needs the impact scanner's result" in r.stderr, r.stderr
    assert "then claim the gate again" in r.stderr and V.state(bug) == before
    F.scan(bug)
    P.ok(claim(bug, "spec"))
    G.hooks_pass(bug)


@pytest.fixture()
def receipts_given(monkeypatch):
    """Every gate has its receipt: what is left to ask is whether it may be claimed."""
    for gate in vt.GATE_EVIDENCE:
        monkeypatch.setitem(vt.GATE_EVIDENCE, gate, lambda *_: None)


def claimed(old, *gates, **more):
    """The write that claims `gates` in the phase of `old`, as a hand would write it."""
    given = {k: old[k] for k in ("ticket", "tier", "graph", "steps")}
    return dict(old, gates=dict(old["gates"], **dict.fromkeys(gates, True)),
                history=old["history"] + [S.entry(
                    old["phase"], old["phase"], "claim: " + ", ".join(gates),
                    timestamp=old["history"][-1]["timestamp"], **given)], **more)


@pytest.mark.parametrize("phase", ["CODE", "VERIFY", "CLOSEOUT"])
def test_both_hooks_take_the_claim_from_code_on(project, receipts_given, phase):
    for hook in (S.pre, S.post):
        old = R.in_code(project, phase, gates={"tests": True, "sast": True})
        if phase == "CLOSEOUT":
            old["history"][-1]["passed"] = S.whys("TASK", "verify")
        assert "the ticket does not owe it now" in hook(project, old, claimed(old, "define"))
        R.sensitive(project)
        assert hook(project, old, claimed(old, "define")) == ""
        os.unlink(project / LOGIN)
        os.unlink(project / ".daw-journal.jsonl")


def test_a_gate_is_claimed_late_only_from_code_on_and_if_an_edge_passed_it(project,
                                                                           receipts_given):
    R.sensitive(project)
    old = R.in_code(project, "PLAN")
    assert "`define` cannot be claimed in PLAN" in S.pre(project, old, claimed(old, "define"))
    # Nor does an event there earn it, however it got in.
    late = S.moved(claimed(old, "define"), "CODE", passed=S.whys("TASK", "spec", "threat"))
    assert "DEFINE->PLAN was taken" in vt.standing_refusal(
        str(project), late, vt.graph_for(S.GRAPH, late))
    old = R.in_code(project)
    assert "`verify` cannot be claimed in CODE" in S.pre(project, old, claimed(old, "verify"))
    # A gate written with no event, or on an edge, is no claim.
    for new in (dict(old, gates={"threat": True}),
                dict(S.moved(old, "VERIFY"), gates={"threat": True})):
        assert "`threat` cannot be claimed in CODE" in S.pre(project, old, new)


def test_the_hooks_ask_a_spec_for_its_scan(project, receipts_given, monkeypatch):
    asked = []
    monkeypatch.setattr(vt._module, "_scan_missing",
                        lambda *given: asked.append(given) or "no scan")
    old = R.in_code(project)
    assert R.lands(project, old) == ""
    R.sensitive(project)
    assert S.pre(project, old, claimed(old, "threat")) == "" and asked == []
    assert S.pre(project, old, claimed(old, "spec")) == "no scan"
    assert R.lands(project, claimed(old, "threat", "spec")) == "no scan" and len(asked) == 2


def test_an_event_or_a_gate_alone_earns_nothing(project, receipts_given):
    R.sensitive(project)
    old = R.in_code(project)
    graph = vt.graph_for(S.GRAPH, old)

    def owes(state):
        return vt.standing_refusal(str(project), state, graph) or ""
    whole = claimed(old, "define", "spec", "threat")
    assert owes(whole) == "" and "owes `change`" in owes(old)
    # The gates alone, the event alone, and an event of one gate.
    assert "owes `change`" in owes(dict(whole, history=old["history"]))
    assert "owes `change`" in owes(dict(whole, gates={}))
    assert "owes `spec`" in owes(claimed(old, "define"))
    assert "owes `threat`" in owes(claimed(old, "define", "spec"))
    # The write is stopped by what stands, and by nothing else.
    assert "owes a threat model" in stopped(project, dict(whole, gates={}), LOGIN)
    assert stopped(project, claimed(old, "threat"), LOGIN) == ""
    # At IDLE the gates are reset, and the events say what was earned.
    assert owes(dict(S.moved(whole, "IDLE"), gates={}, phase="IDLE")) == ""
    # An edge taken again after the claim is asked again.
    back = S.moved(S.moved(whole, "PLAN"), "CODE", passed=S.whys("TASK", "spec", "threat"))
    assert "PLAN->CODE was taken" in owes(back) and "owes `spec`" in owes(back)


def test_the_claim_is_offered_only_where_it_is_taken(project):
    """Out of CODE it is; back in PLAN there is only the phase before it."""
    R.sensitive(project)
    old = R.in_code(project, gates={"tests": True, "sast": True})
    back = S.moved(old, "PLAN")
    for before, after, offered in ((old, S.moved(old, "VERIFY"), True),
                                   (back, S.moved(back, "CODE"), False)):
        why = S.pre(project, before, after)
        if not offered:
            # An edge that says what the files owe now, for what stood before it.
            why = vt.passed_refusal(str(project), dict(after, gates={"spec": True, "threat": True}),
                                    vt.graph_for(S.GRAPH, old), after["history"][-1:])
        assert "DEFINE->PLAN was taken" in why and "Go back to DEFINE" in why, why
        assert ("Earn it in CODE, where" in why) is ("--claim define --write" in why) is offered, why


# ── A change claimed late: what its edge records, and what CLOSEOUT applied ──

def test_a_change_claimed_in_closeout_is_applied_by_the_edge_taken_again(tmp_path, monkeypatch):
    walk = G.opener()
    repo = G.in_classify(tmp_path, monkeypatch, walk, S.DOC)
    S.opened(walk, repo, "DOC", *S.GUIDE)
    for phase in ("PLAN", "CODE"):
        walk.ok(S.edge(walk, repo, phase))
    walk.write(repo, "docs/guide.md", "# The guide\n")
    S.documents(walk, repo, S.DOC)
    walk.commit_docs(repo, "docs: the guide")
    for phase in ("VERIFY", "CLOSEOUT"):
        walk.ok(S.edge(walk, repo, phase))
    said = writes(repo, LOGIN)
    assert "earn it here, in CLOSEOUT" in said and "`change`" in said, said
    change = "openspec/changes/doc-007-invoice-export"
    walk._OS.write_change(repo, *(text.replace("FEAT-001", S.DOC) for text in (
        walk._OS.PROPOSAL, walk._OS.SPEC_MD)), change=change)
    walk.ok(walk.run(repo, os.path.join(S.SCRIPTS, "validate_prd.py"), change, "--tier", "DOC"))
    walk.commit_docs(repo, "docs: the change")
    r = walk.ok(walk.transition(repo, "--claim", "define", "--write"))
    assert "Go back to VERIFY and take that edge again" in r.stderr, r.stderr
    with open(repo / "daw/tickets" / S.DOC / "journal.jsonl", encoding="utf-8") as fh:
        approved = [e for e in map(json.loads, fh) if e.get("record") == "specs-approved"]
    assert [e["change"] for e in approved] == [change], approved
    assert not (repo / "openspec/specs").exists()
    G.hooks_pass(repo)
