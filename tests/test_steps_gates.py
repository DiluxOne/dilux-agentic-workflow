"""#260, C8: an edge asks for the gates a ticket owes, and says which it passed.

On an edge of version 2 of the transition graph, `transition.py` writes in the
history entry, in `passed`, one `{gate, reason}` for each gate the ticket does
not owe by the files it names. The write hook, the post hook and `daw verify`
compute it again. `steps`, what the box named, is in the state from the edge
out of CLASSIFY until IDLE, as `graph` is.

The walks go through the real scripts; the refusals of the hooks, through
`decide_pre` and `decide_post`. No model, no forge.
"""
import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_gates_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


G = _load("test_graph_version")         # a type opened through the real scripts
S = _load("test_steps")                 # its documents
vt, helper, GRAPH = G.vt, G.helper, G.GRAPH
entry, state = G.entry, G.state
D = _load("test_daw_verify")
DOC, TASK = "DOC-007", "TASK-007"
GUIDE = ["--file", "docs/guide.md"]


def whys(type_, *gates):
    """`passed` for `gates`, as the contract words each reason."""
    steps = {"define": "`change`", "spec": "`spec`", "threat": "`threat`", "tests": "`test-first`",
             "sast": "`sast`", "verify": "`verify`"}
    if type_ == "BUG":
        steps.update(define="`cause` or `change`", tests="`test-first` or `bug-test`")
    return [{"gate": g, "reason": "a %s owes no %s for the files it names" % (type_, steps[g])}
            for g in gates]


def opened(P, repo, type_, *args):
    ticket = G.TYPES[type_][1]
    r = G.step(P, repo, "--to", "DEFINE", "--type", type_, "--ticket", ticket, "--title",
               "the list", "--branch-name", "the-list", "--action", "classified: it", *args)
    return ticket, r


def edge(P, repo, to, *args):
    return P.transition(repo, "--to", to, "--action", "on: " + to, "--write", *args)


def last(repo, ticket):
    return G.saved_state(repo, ticket)["history"][-1]


def documents(P, repo, ticket):
    """What an edge asks for that is no gate, as today."""
    P.write(repo, "docs/daw/specs/decisions-%s.md" % ticket,
            "No decisions were approved outside the spec during this ticket.\n")


# ── C8: a phase that owes nothing is passed, and the history says so ─────────

PASSED = [("DEFINE", "PLAN", ["define"]), ("PLAN", "CODE", ["spec", "threat"]),
          ("CODE", "VERIFY", ["tests", "sast"]), ("VERIFY", "CLOSEOUT", ["verify"])]


@pytest.fixture(scope="module")
def closed(tmp_path_factory):
    """A DOC over a guide, walked from IDLE to its close, its branch pushed."""
    base = tmp_path_factory.mktemp("doc")
    with pytest.MonkeyPatch.context() as mp:
        P = G.opener()
        repo = G.in_classify(base, mp, P, DOC)
        _load("test_specs_flow").stand_ins(base, mp, (G.TYPES["DOC"][2],))
        opened(P, repo, "DOC", *GUIDE)
        boxes = []
        for _, to, _ in PASSED:
            if to == "VERIFY":
                P.write(repo, "docs/guide.md", "# The guide\n")
                documents(P, repo, DOC)
                P.commit_docs(repo, "docs: the guide")
            boxes.append(P.ok(edge(P, repo, to)).stderr)
            G.hooks_pass(repo)
        P.git(repo, "commit", "-q", "-m", "chore: what the hooks ignore", "--", ".gitignore")
        P.ok(P.transition(repo, "--claim", "commit", "--write"))
        P.git(repo, "push", "-q", "origin", "HEAD")
        r = edge(P, repo, "IDLE")
        assert r.returncode == 2 and "pr" in r.stderr, r.stderr
        P.ok(P.transition(repo, "--claim", "pr", "--write"))
        P.ok(edge(P, repo, "IDLE"))
        G.hooks_pass(repo)
    return base, boxes


def test_c8_a_phase_that_owes_nothing_is_passed_and_the_history_says_so(closed):
    repo = closed[0] / "first"
    saved = G.saved_state(repo, DOC)
    assert G.phases(saved) == G.FULL
    moves = {(e["from"], e["to"]): e for e in saved["history"] if e["from"] != e["to"]}
    for frm, to, gates in PASSED:
        assert moves[frm, to]["passed"] == whys("DOC", *gates)
    for frm, to in (("IDLE", "CLASSIFY"), ("CLASSIFY", "DEFINE"), ("CLOSEOUT", "IDLE")):
        assert "passed" not in moves[frm, to], "%s->%s owes all it asks for" % (frm, to)
    # The journal records it, and history.md reads it out.
    folder = repo / "daw" / "tickets" / DOC
    with open(folder / "journal.jsonl", encoding="utf-8") as fh:
        recorded = [e for e in map(json.loads, fh) if "from" in e and "to" in e]
    assert [e.get("passed") for e in recorded] == [e.get("passed") for e in saved["history"]]
    lines = [ln for ln in (folder / "history.md").read_text(encoding="utf-8").splitlines()
             if ln.startswith("- ")]
    assert [ln for ln in lines if "DEFINE → PLAN" in ln][0].endswith(
        " · passed: define (a DOC owes no `change` for the files it names)")
    assert [ln for ln in lines if "PLAN → CODE" in ln][0].endswith(
        " · passed: spec (a DOC owes no `spec` for the files it names); "
        "threat (a DOC owes no `threat` for the files it names)")
    assert "passed" not in lines[1] and "passed" not in lines[-1]


def test_c8_the_step_into_closeout_leaves_the_descriptions_and_says_why(closed):
    repo = closed[0] / "first"
    receipt = json.loads((repo / "daw/tickets" / DOC / "receipts/specs-applied.json").read_text())
    why = whys("DOC", "define")[0]["reason"]
    assert receipt["unchanged"] == why and receipt["change"] is None
    assert not (repo / "openspec").exists()
    assert "described behaviour: unchanged — " + why in closed[1][-1]


def test_c8_the_status_box_lists_only_the_gates_owed(closed):
    nexts = [re.search(r"^   next: (.*)$", box, re.M).group(1) for box in closed[1]]
    assert nexts == ["CODE · DEFINE (back)", "PLAN (back) · VERIFY", "CLOSEOUT · CODE (back)",
                     "IDLE (needs commit, pr) · VERIFY (back)"]


@pytest.fixture()
def pushed(closed, tmp_path, monkeypatch):
    """The branch as CI checks it out, and what `daw verify` says of it."""
    D._set_env(closed[0] / "home", monkeypatch)
    there = tmp_path / "ci"
    D.P.git(tmp_path, "clone", "-q", "--branch", G.TYPES["DOC"][2], str(closed[0] / "origin.git"),
            str(there))
    return there


def verdict(repo, branch=G.TYPES["DOC"][2]):
    r = D.verify(repo, branch=branch, today=None)
    bad = [ln for ln in r.stdout.splitlines() if ln.startswith(("FAIL ", "NO VERDICT "))]
    assert (r.returncode == 0) is (bad == []), r.stdout + r.stderr
    return bad


def test_c8_daw_verify_passes_it_open_and_closed(closed, pushed):
    assert verdict(pushed) == []
    r = D.verify(closed[0] / "first", branch=G.TYPES["DOC"][2], today=None)
    assert [ln for ln in D.lines(r, "PASS") if "V3-journal" in ln], r.stdout[-2000:]


def rewritten(path, change, journal=True):
    """`change(entry)` on the edge DEFINE -> PLAN of the state, and of its journal;
    a change of `steps` is one of every entry that carries them."""
    def asked(e):
        return e.get("steps") if change is CHANGES["another"] else e.get("to") == "PLAN"
    folder = path / "daw/tickets" / DOC
    held = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    for e in held["history"] + [held]:
        if asked(e):
            change(e)
    (folder / "state.json").write_text(json.dumps(held), encoding="utf-8")
    if journal:
        out = []
        for line in (folder / "journal.jsonl").read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if asked(rec):
                change(rec)
            out.append(json.dumps(rec))
        (folder / "journal.jsonl").write_text("\n".join(out) + "\n", encoding="utf-8")
        text = vt.render_history(str(folder / "state.json"))
        (folder / "history.md").write_text(text, encoding="utf-8")


CHANGES = {"removed": lambda e: e.pop("passed"),
           "altered": lambda e: e["passed"][0].update(reason="nothing to define"),
           "another": lambda e: e.update(steps={"files": ["src/api/a.py"], "added": []})}


@pytest.mark.parametrize("how", sorted(CHANGES))
def test_daw_verify_refuses_what_the_journal_records_differently(pushed, how):
    rewritten(pushed, CHANGES[how], journal=False)
    bad = [ln for ln in verdict(pushed) if "V3-journal" in ln]
    assert len(bad) == 1, bad
    assert ("`steps`" if how == "another" else "`passed`") in bad[0], bad


@pytest.mark.parametrize("how, said", [("removed", "`define`"), ("altered", "reason"),
                                       ("another", "owes `change`")])
def test_daw_verify_computes_what_was_passed_again(pushed, how, said):
    """The state and the journal agree, and the files of the ticket do not."""
    rewritten(pushed, CHANGES[how])
    bad = [ln for ln in verdict(pushed) if "V3-journal" in ln]
    assert len(bad) == 1 and said in bad[0], bad


def test_daw_verify_refuses_a_gate_passed_that_the_ticket_owes_now(pushed):
    S.spec(pushed, "DOC", "src/api/list.py")
    bad = [ln for ln in verdict(pushed) if "V3-journal" in ln]
    assert len(bad) == 1 and "DEFINE->PLAN" in bad[0] and "owes `change`" in bad[0], bad


# ── C8: a step that is owed, and its gate refuses as today ───────────────────

@pytest.fixture()
def P():
    return G.opener()


def test_c8_an_owed_gate_refuses_as_today(tmp_path, monkeypatch, P):
    repo = G.in_classify(tmp_path, monkeypatch, P, TASK)
    opened(P, repo, "TASK", "--file", "src/list.py")
    box = P.ok(edge(P, repo, "PLAN")).stderr
    assert last(repo, TASK)["passed"] == whys("TASK", "define") and "next: CODE · " in box
    box = P.ok(edge(P, repo, "CODE")).stderr
    assert last(repo, TASK)["passed"] == whys("TASK", "spec", "threat")
    assert "VERIFY (needs tests, sast)" in box
    documents(P, repo, TASK)
    before = G.saved_state(repo, TASK)
    r = edge(P, repo, "VERIFY")
    assert r.returncode == 2 and G.saved_state(repo, TASK) == before
    assert "the sast gate is being claimed for ticket TASK-007" in r.stderr, r.stderr
    # And the validator alone says what it always said.
    assert G.refused(before, moved(before, "VERIFY")).startswith(
        "gate 'tests' required for CODE->VERIFY is not true. Earn it first: run "
        "`.daw/scripts/validate_tests.py`")


@pytest.mark.parametrize("files, owes", [("src/auth/login.py", True), ("src/list.py", False)])
def test_c3_plan_to_code_asks_a_bug_for_the_threat_model_its_cause_owes(tmp_path, monkeypatch, P,
                                                                        files, owes):
    """C3 on the edge: the file is in the cause alone, and in no Spec."""
    repo = G.in_classify(tmp_path, monkeypatch, P, "FIX-007")
    opened(P, repo, "BUG")
    F = _load("test_specs_fix")
    rca = "docs/daw/specs/rca-FIX-007.md"
    P.write(repo, rca, F.with_line(F.RCA_TEXT.replace("FIX-001", "FIX-007"))
            + "\n## Files\n- %s\n" % files)
    P.ok(P.run(repo, os.path.join(SCRIPTS, "validate_prd.py"), rca, "--tier", "BUG"))
    P.commit_docs(repo, "docs: the cause")
    P.ok(P.transition(repo, "--claim", "define", "--write"))
    P.ok(edge(P, repo, "PLAN"))
    assert "passed" not in last(repo, "FIX-007")
    r = edge(P, repo, "CODE")
    if owes:
        assert r.returncode == 2 and "the spec gate" in r.stderr, r.stderr
        now = dict(G.saved_state(repo, "FIX-007"), gates={"define": True, "spec": True})
        assert G.refused(now, moved(now, "CODE")).startswith(
            "gate 'threat' required for PLAN->CODE is not true.")
    else:
        assert r.returncode == 0, r.stderr
        assert last(repo, "FIX-007")["passed"] == whys("BUG", "spec", "threat")


def test_a_ticket_opened_before_steps_owes_every_gate(tmp_path, monkeypatch, P):
    """Version 2 and no `steps`: #259's tickets keep today's path and gain nothing."""
    repo = G.in_classify(tmp_path, monkeypatch, P, DOC)
    opened(P, repo, "DOC", *GUIDE)
    path = repo / "daw/tickets" / DOC
    for name in ("state.json", "journal.jsonl"):
        text = (path / name).read_text(encoding="utf-8")
        held = [json.loads(text)] if name == "state.json" else list(
            map(json.loads, text.splitlines()))
        for one in held:
            for e in [one] + one.get("history", []):
                e.pop("steps", None)
        (path / name).write_text("\n".join(map(json.dumps, held)) + "\n", encoding="utf-8")
    P.git(repo, "commit", "-q", "-a", "-m", "as #259 left it")
    G.hooks_pass(repo)
    r = edge(P, repo, "PLAN")
    assert r.returncode == 2 and "the define gate is being claimed" in r.stderr, r.stderr
    P.ok(P.transition(repo, "--to", "IDLE", "--action", "pause: later", "--write"))
    P.ok(P.transition(repo, "--resume", DOC, "--write"))
    assert '"steps"' not in (path / "state.json").read_text(encoding="utf-8")
    G.hooks_pass(repo)


# ── `passed` is computed again, whoever wrote it ─────────────────────────────

def standing(repo, type_, phase, *files, **more):
    """A ticket in the state file of before #102, which a Write still reaches."""
    import daw_config
    tier, ticket = type_, G.TYPES[type_][1]
    given = {"ticket": ticket, "tier": tier, "graph": "2",
             "steps": {"files": list(files), "added": []}}
    order = ["CLASSIFY", "DEFINE", "PLAN", "CODE", "VERIFY", "CLOSEOUT"]
    hist = [entry("IDLE", "CLASSIFY", ticket=ticket)]
    for frm, to in zip(order, order[1:order.index(phase) + 1]):
        hist.append(entry(frm, to, **given))
    # It is open before its config is recorded, so the root's journal witnesses it.
    (repo / ".daw-state.json").write_text(json.dumps(state(phase, ticket=ticket, history=hist)))
    return state(phase, what="openspec", history=hist,
                 config=daw_config.record(str(repo), ticket), **dict(given, **more))


def moved(old, to, **more):
    """The write that takes `old` to `to`, as a hand would write it."""
    given = {k: old[k] for k in ("ticket", "tier", "graph", "steps")}
    return dict(old, phase=to, history=old["history"] + [
        entry(old["phase"], to, timestamp=old["history"][-1]["timestamp"], **given, **more)])


def pre(repo, old, new):
    path = str(repo / ".daw-state.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(old, fh)
    try:
        return vt.decide_pre(path, GRAPH, "Write", {"file_path": path, "content": json.dumps(new)},
                             [path], repo=str(repo)) or ""
    except vt.Block as why:
        return str(why)


def post(repo, old, new):
    path = str(repo / ".daw-state.json")
    for now, out in ((old, None), (new, "said")):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(now, fh)
        try:
            said = vt.decide_post(path, GRAPH) or ""
        except vt.Block as why:
            said = str(why)
        assert out or said == "", said
    return said


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """`test_steps.py`'s, with a default branch: in CODE, what differs from it
    counts too (#284)."""
    made = S.repo.__wrapped__(tmp_path, monkeypatch)
    for args in (("checkout", "-q", "-b", "main"),
                 ("commit", "-q", "--allow-empty", "-m", "init"), ("checkout", "-q", "-b", "it")):
        subprocess.run(["git", "-C", str(made), "-c", "user.name=t", "-c", "user.email=t@t",
                        *args], check=True)
    return made


DEFINE_ROW = whys("DOC", "define")
OWED = [{"gate": "define", "reason": "a TASK owes no `change` for the files it names"}]
REFUSED = {
    "a gate that is owed": ("TASK", "src/api/list.py", OWED, "owes `change`"),
    "a reason of its own": ("DOC", "docs/a.md", [dict(DEFINE_ROW[0], reason="no need")], "reason"),
    "a gate of another edge": ("DOC", "docs/a.md", DEFINE_ROW + whys("DOC", "spec"), "at most once"),
    "a gate twice": ("DOC", "docs/a.md", DEFINE_ROW * 2, "at most once"),
    "no gate": ("DOC", "docs/a.md", [], "is not `[{gate, reason}]`"),
    "a name": ("DOC", "docs/a.md", ["define"], "is not `[{gate, reason}]`"),
    "one key more": ("DOC", "docs/a.md", [dict(DEFINE_ROW[0], by="me")], "is not `[{gate, reason}]`"),
}


@pytest.mark.parametrize("hook", [pre, post])
@pytest.mark.parametrize("case", sorted(REFUSED))
def test_what_an_edge_passes_is_refused_when_it_is_not_what_the_files_say(repo, hook, case):
    type_, file_, passed, said = REFUSED[case]
    old = standing(repo, type_, "DEFINE", file_)
    why = hook(repo, old, moved(old, "PLAN", passed=passed))
    assert said in why and "`passed`" in why, why


@pytest.mark.parametrize("hook", [pre, post])
def test_what_the_files_say_is_taken(repo, hook):
    old = standing(repo, "DOC", "DEFINE", "docs/a.md")
    assert hook(repo, old, moved(old, "PLAN", passed=DEFINE_ROW)) == ""


@pytest.mark.parametrize("hook", [pre, post])
def test_an_edge_that_does_not_say_what_it_passed_is_refused(repo, hook):
    old = standing(repo, "DOC", "DEFINE", "docs/a.md")
    why = hook(repo, old, moved(old, "PLAN"))
    assert "gate 'define' required for DEFINE->PLAN is not true" in why, why
    # Held without being owed: the edge still says that it did not ask for it.
    why = vt.passed_refusal(str(repo), moved(dict(old, gates={"define": True}), "PLAN"),
                            vt.graph_for(GRAPH, old), moved(old, "PLAN")["history"][-1:])
    assert "it passes no gate, and it should pass `define`" in why, why


@pytest.mark.parametrize("change", [{"passed": None}, {"passed": whys("DOC", "spec")}])
def test_post_mode_refuses_an_entry_edited_after_it_landed(repo, change):
    old = standing(repo, "DOC", "DEFINE", "docs/a.md")
    new = moved(old, "PLAN", passed=DEFINE_ROW)
    assert post(repo, old, new) == ""
    edited = json.loads(json.dumps(new))
    edited["history"][-1].update(change)
    if change["passed"] is None:
        del edited["history"][-1]["passed"]
        edited["gates"] = {"define": True}
    path = str(repo / ".daw-state.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(edited, fh)
    with pytest.raises(vt.Block, match="`passed`"):
        vt.decide_post(path, GRAPH)


@pytest.mark.parametrize("frm, to, action", [
    ("DEFINE", "DEFINE", "claim: define"), ("PLAN", "DEFINE", "back: it"),
    ("DEFINE", "IDLE", "pause: later"), ("IDLE", "DEFINE", "resume: it"),
    ("CLASSIFY", "DEFINE", "classified"), ("CLOSEOUT", "IDLE", "pause: the review")])
def test_only_a_forward_edge_of_version_2_passes_a_gate(frm, to, action):
    graph = vt.graph_for(GRAPH, {"graph": "2"})
    for tier, which in (("DOC", graph), ("FEATURE", vt.graph_for(GRAPH, {}))):
        with pytest.raises(vt.Block, match="asks for no gate a ticket could pass"):
            vt._check_passed(which, tier, entry(frm, to, action, passed=DEFINE_ROW))
    with pytest.raises(vt.Block, match="asks for no gate a ticket could pass"):
        vt._check_passed(vt.graph_for(GRAPH, {}), "FEATURE",
                         entry("DEFINE", "PLAN", passed=DEFINE_ROW))


# ── A Spec that makes an earlier pass wrong, and the way back ────────────────

def test_a_spec_that_brings_back_a_step_sends_the_ticket_back_to_its_phase(tmp_path, monkeypatch,
                                                                          P):
    repo = G.in_classify(tmp_path, monkeypatch, P, TASK)
    opened(P, repo, "TASK", "--file", "src/list.py")
    P.ok(edge(P, repo, "PLAN"))
    S.spec(repo, "TASK", "src/api/list.py")
    r = edge(P, repo, "CODE")
    assert r.returncode == 2, r.stderr
    assert "DEFINE->PLAN" in r.stderr and "owes `change`" in r.stderr
    assert "[src/api/list.py]" in r.stderr and "Go back to DEFINE" in r.stderr
    # Going back is no edge that passes anything, and the edge taken again asks.
    now = G.saved_state(repo, TASK)
    graph = vt.graph_for(GRAPH, now)
    assert list(vt.standing_edges(now, graph)) == ["DEFINE->PLAN"]
    back = dict(now, phase="DEFINE", history=now["history"] + [
        entry("PLAN", "DEFINE", "back: the change", ticket=TASK, tier="TASK", graph="2",
              steps=now["steps"], timestamp=now["history"][-1]["timestamp"])])
    assert G.refused(now, back) == "" and vt.standing_edges(back, graph) == {}
    assert vt.passed_refusal(str(repo), back, graph, back["history"][-1:]) is None
    again = moved(back, "PLAN")
    assert vt.passed_on(str(repo), again, graph, again["history"][-1]) == []
    assert G.refused(back, again).startswith("gate 'define' required for DEFINE->PLAN")
    # With the gate earned, the edge that stands is the new one, and it passed nothing.
    earned = dict(again, gates={"define": True})
    assert vt.passed_refusal(str(repo), earned, graph, again["history"][-1:]) is None
    assert vt.standing_unearned(earned, graph) is None
    assert "`define`" in vt.standing_unearned(again, graph)
    # An open ticket is asked for what it holds; a paused one has its gates reset.
    assert vt.standing_unearned(dict(again, phase="IDLE"), graph) is None


def test_knowing_more_files_may_lift_a_step_and_what_was_done_stands(repo):
    """A FEAT owes its change until its Spec names only documentation."""
    old = standing(repo, "FEAT", "PLAN", gates={"define": True})
    S.write(repo, "docs/daw/specs/spec-FEAT-007.md",
            "# Spec\n\n## Block 1: It\n\n**Files**\n- `docs/a.md` (new): it\n")
    graph = vt.graph_for(GRAPH, old)
    new = moved(old, "CODE", passed=whys("FEAT", "spec", "threat"))
    assert vt.passed_refusal(str(repo), new, graph, new["history"][-1:]) is None
    assert vt.standing_unearned(new, graph) is None
    assert G.refused(old, new) == ""


def test_the_edges_of_a_split_parent_are_not_its_childs(repo):
    old = standing(repo, "TASK", "PLAN", "src/list.py")
    old["history"][-1]["passed"] = whys("TASK", "define")
    graph = vt.graph_for(GRAPH, old)
    child = dict(old, ticket="TASK-007a", history=old["history"] + [
        entry("PLAN", "IDLE", "pause: split into two", ticket=TASK, tier="TASK", graph="2"),
        entry("IDLE", "PLAN", "split: the first", ticket="TASK-007a", tier="TASK", graph="2")])
    assert list(vt.standing_edges(old, graph)) == ["DEFINE->PLAN"]
    assert vt.standing_edges(child, graph) == {}
    # Nor are those of a run the ticket was abandoned in and classified again after.
    again = dict(old, phase="DEFINE", history=old["history"] + [
        entry("PLAN", "IDLE", "abandon: another way", ticket=TASK, tier="TASK", graph="2"),
        entry("IDLE", "CLASSIFY", ticket=TASK),
        entry("CLASSIFY", "DEFINE", ticket=TASK, tier="TASK", graph="2")])
    assert vt.standing_edges(again, graph) == {}


def test_the_replay_judges_the_last_edge_by_what_it_passed(tmp_path, monkeypatch, P):
    repo = G.in_classify(tmp_path, monkeypatch, P, DOC)
    opened(P, repo, "DOC", *GUIDE)
    P.ok(edge(P, repo, "PLAN"))
    G.hooks_pass(repo)
    path = repo / "daw/tickets" / DOC / "state.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["gates"] == {}
    graph = vt.graph_for(GRAPH, saved)
    assert vt.replay_run(str(path), graph, saved) is not None
    del saved["history"][-1]["passed"]
    with pytest.raises(vt.Block, match="gate 'define' required"):
        vt.replay_run(str(path), graph, saved)


# ── The state's `steps`, from CLASSIFY to IDLE ───────────────────────────────

def test_the_box_is_written_kept_reset_and_given_back(tmp_path, monkeypatch, P):
    repo = G.in_classify(tmp_path, monkeypatch, P, TASK)
    box = {"files": ["src/list.py", "docs/a.md"], "added": ["threat"]}
    _, r = opened(P, repo, "TASK", "--file", "src/list.py", "--file", "docs/a.md", "--file",
                  "src/list.py", "--owe", "threat", "--owe", "threat")
    assert "owe every step" not in r.stderr
    saved = G.saved_state(repo, TASK)
    assert saved["steps"] == box
    assert [e.get("steps") for e in saved["history"]] == [None, box]
    printed = subprocess.run([sys.executable, G.DAW, "steps", TASK, "--repo", str(repo)],
                             capture_output=True, text=True)
    assert [ln.split()[0] for ln in printed.stdout.splitlines()] == [
        "threat", "test-first", "sast", "commit", "pr"], printed.stderr
    P.ok(P.transition(repo, "--to", "IDLE", "--action", "pause: later", "--write"))
    branch = G.TYPES["TASK"][2]
    paused = json.loads(P.git(repo, "show", "%s:daw/tickets/%s/state.json" % (branch, TASK)))
    assert paused["steps"] is None and paused["history"][-1]["steps"] == box
    P.ok(P.transition(repo, "--resume", TASK, "--write"))
    back = G.saved_state(repo, TASK)
    assert back["steps"] == back["history"][-1]["steps"] == box
    G.hooks_pass(repo)
    P.ok(edge(P, repo, "PLAN"))
    P.ok(edge(P, repo, "DEFINE"))
    assert G.saved_state(repo, TASK)["steps"] == box and "passed" not in last(repo, TASK)
    G.hooks_pass(repo)


@pytest.mark.parametrize("type_, said", [("DOC", True), ("TASK", True), ("FEAT", False),
                                         ("BUG", False)])
def test_a_type_whose_files_only_the_box_names_is_told_when_it_names_none(
        tmp_path, monkeypatch, P, type_, said):
    repo = G.in_classify(tmp_path, monkeypatch, P, G.TYPES[type_][1])
    ticket, r = opened(P, repo, type_)
    assert ("no --file names what this %s changes" % type_ in r.stderr) is said, r.stderr
    assert G.saved_state(repo, ticket)["steps"] == {"files": [], "added": []}


@pytest.mark.parametrize("args", [
    ("--to", "IDLE", "--action", "abandon: it", "--type", "DOC", "--file", "a.md"),
    ("--to", "DEFINE", "--action", "classified", "--tier", "FEATURE", "--file", "a.md"),
    ("--to", "DEFINE", "--action", "classified", "--owe", "threat"),
    ("--claim", "define", "--file", "a.md"),
    ("--to", "DEFINE", "--action", "classified", "--type", "DOC", "--owe", "nap")])
def test_the_box_goes_on_the_edge_out_of_classify_with_a_type(tmp_path, args):
    path = tmp_path / ".daw-state.json"
    path.write_text(json.dumps(state("CLASSIFY", tier=None, ticket=DOC, history=[
        entry("IDLE", "CLASSIFY", ticket=DOC)])), encoding="utf-8")
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "transition.py"), "--state",
                        str(path), "--graph", GRAPH, *args], capture_output=True, text=True,
                       cwd=str(tmp_path))
    assert r.returncode == 2 and r.stdout == "", r.stderr
    assert ("--owe: `nap` is not a step" if "nap" in args else "--file and --owe go on the edge out of CLASSIFY") in r.stderr


BOX = {"files": ["docs/a.md"], "added": []}
HIST = [entry("IDLE", "CLASSIFY", ticket=DOC),
        entry("CLASSIFY", "DEFINE", ticket=DOC, tier="DOC", graph="2", steps=BOX)]


def in_define(steps=BOX, **more):
    return state("DEFINE", what="openspec", history=HIST,
                 **dict({"tier": "DOC", "ticket": DOC, "graph": "2", "steps": steps}, **more))


@pytest.mark.parametrize("now", [None, {"files": [], "added": []},
                                 {"files": ["docs/a.md"], "added": ["sast"]}])
def test_it_is_refused_changed_mid_ticket(now):
    before = in_define()
    assert "`steps` changed" in G.refused(before, dict(before, steps=now))
    edge_ = dict(before, steps=now, phase="PLAN", history=HIST + [
        entry("DEFINE", "PLAN", ticket=DOC, tier="DOC", graph="2", steps=now, passed=DEFINE_ROW)])
    assert "`steps` changed" in G.refused(before, edge_)
    # In the header alone, or in the entry alone, is no better.
    kept = dict(edge_, steps=BOX)
    assert "an entry of this run carries" in G.refused(before, kept)


@pytest.mark.parametrize("value", [[], {"files": []}, {"files": "a", "added": []},
                                   {"files": [1], "added": []}, {"files": [], "added": ["nap"]},
                                   {"files": [], "added": [], "owed": []}])
def test_another_shape_is_refused(value):
    before = state("CLASSIFY", tier=None, ticket=DOC, history=HIST[:1])
    leaving = dict(HIST[1], steps=value)
    why = G.refused(before, dict(in_define(value), history=[HIST[0], leaving]))
    assert "`steps`" in why and "--file" in why, why


def test_it_belongs_to_version_2_and_to_a_ticket():
    before = state("CLASSIFY", tier=None, ticket=DOC, history=HIST[:1])
    assert G.refused(before, in_define()) == ""
    old = in_define(tier="FEATURE", graph=None)
    old["history"] = [HIST[0], entry("CLASSIFY", "DEFINE", ticket=DOC, tier="FEATURE", steps=BOX)]
    # One opened before the types, in a later phase: none opens with a tier any more.
    later = dict(old, history=old["history"] + [entry("DEFINE", "PLAN", ticket=DOC,
                                                      tier="FEATURE", steps=BOX)], phase="PLAN")
    assert "`steps` belongs to a ticket opened with a type" in G.refused(old, later)
    assert "`steps`" in G.refused(before, dict(before, steps=BOX))
    assert "at IDLE `steps` must be null" in G.refused(G.IDLE, dict(G.IDLE, steps=BOX))


def test_the_closing_entry_carries_what_the_run_was_walked_with():
    """It is the one the ticket is read from once its header is reset."""
    before = in_define()
    for steps, said in ((BOX, False), ({"files": ["README.md"], "added": []}, True)):
        gone = dict(G.IDLE, history=HIST + [
            entry("DEFINE", "IDLE", "pause: later", ticket=DOC, tier="DOC", graph="2", steps=steps)])
        assert ("an entry of this run carries" in G.refused(before, gone)) is said


@pytest.mark.parametrize("verb, ticket", [("resume", DOC), ("split", DOC + "a")])
def test_a_resume_and_a_split_child_take_the_steps_of_the_pause(verb, ticket):
    hist = HIST + [entry("DEFINE", "IDLE", "pause: split into two", ticket=DOC, tier="DOC",
                         what="openspec", graph="2", steps=BOX)]
    idle = dict(G.IDLE, history=hist)
    built = helper.build_next_state(idle, "DEFINE", verb + ": it", [], None, ticket=ticket)
    assert built["steps"] == built["history"][-1]["steps"] == BOX
    assert G.refused(idle, built) == ""
    for other in (None, {"files": [], "added": []}):
        forged = dict(built, steps=other, history=hist + [dict(built["history"][-1], steps=other)])
        why = G.refused(idle, forged)
        assert "`steps`" in why and "on the way back in" in why, why


def test_the_schema_knows_steps_and_passed():
    check = vt.daw_state.validate_schema
    good = {"phase": "PLAN", "steps": BOX, "history": [dict(HIST[1], passed=DEFINE_ROW)]}
    assert check(good) == [] and check(dict(good, steps=None)) == []
    assert check(dict(good, steps={"files": []})) and check(dict(good, steps=dict(BOX, more=1)))
    assert check(dict(good, history=[dict(HIST[1], passed=["define"])]))


# ── `openspec/` and the blocks, for a ticket that owes no change and no Spec ─

def test_a_type_that_owes_a_change_has_no_way_past_it(repo):
    specs = importlib.import_module("daw_specs")
    old = dict(standing(repo, "TASK", "VERIFY", "src/list.py"), specs="daw")
    assert specs.owes_no_change(str(repo), TASK, old) == whys("TASK", "define")[0]["reason"]
    assert specs.approval_line(str(repo), TASK, old) is None
    owes = dict(old, steps={"files": ["src/api/list.py"], "added": []})
    assert specs.owes_no_change(str(repo), TASK, owes) is None
    with pytest.raises(specs.SpecsRefused):
        specs.approval_line(str(repo), TASK, owes)
    # A change that is there is applied, owed or not; and an old tier is as it was.
    (repo / "openspec/changes/task-007-it").mkdir(parents=True)
    assert specs.owes_no_change(str(repo), TASK, old) is None
    assert specs.owes_no_change(str(repo), "FEAT-001", {"phase": "PLAN", "tier": "FEATURE"}) is None


def test_a_description_edited_by_hand_is_refused_when_no_change_is_owed(tmp_path, monkeypatch, P):
    """`openspec/specs/` is documentation by its name, and DAW alone writes it."""
    repo = G.in_classify(tmp_path, monkeypatch, P, DOC)
    opened(P, repo, "DOC", *GUIDE)
    for to in ("PLAN", "CODE"):
        P.ok(edge(P, repo, to))
    documents(P, repo, DOC)
    P.ok(edge(P, repo, "VERIFY"))
    P.write(repo, "openspec/specs/list/spec.md", "# list\n\nEdited by hand.\n")
    r = edge(P, repo, "CLOSEOUT")
    assert r.returncode == 2 and "openspec/specs/list/spec.md" in r.stderr, r.stderr
    shutil.rmtree(repo / "openspec")
    P.ok(edge(P, repo, "CLOSEOUT"))
    # The receipt of no change, on a ticket that owes one, is refused.
    specs = importlib.import_module("daw_specs")
    assert specs.receipt_problem(str(repo), DOC) is None
    S.spec(repo, "DOC", "src/api/list.py")
    assert "has no change" in specs.receipt_problem(str(repo), DOC)


def test_the_blocks_of_a_ticket_that_owes_no_spec_are_none(repo, monkeypatch):
    daw_blocks = importlib.import_module("daw_blocks")
    monkeypatch.setattr(daw_blocks, "limit", lambda wt: 3)
    held = {}
    monkeypatch.setattr(daw_blocks.daw_run, "_state", lambda wt, ticket: held["state"])
    held["state"] = standing(repo, "TASK", "CODE", "src/list.py")
    blocks, why = daw_blocks.plan(str(repo), TASK)
    assert blocks is None and "owes no Spec" in why
    held["state"] = standing(repo, "TASK", "CODE", "src/api/list.py")
    with pytest.raises(daw_blocks.Refused):
        daw_blocks.plan(str(repo), TASK)
    held["state"] = {"tier": "FEATURE"}
    with pytest.raises(daw_blocks.Refused):
        daw_blocks.plan(str(repo), "FEAT-001")
