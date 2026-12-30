"""#207 C8: a ticket classified before the update closes as it did before.

`specs: "daw"` is written in the state on the edge out of CLASSIFY, for a FEATURE
and, since #211, for a FIX and a QUICK-FIX, and it is what makes the edge into
CLOSEOUT apply and archive the ticket's change, or keep why a fix has none. A
ticket classified before has no such field: no step, no new refusal, and a
person archives its change, as before. The same ticket is walked with the field
and without it, and the guards of the field are asked directly: it is kept
through a pause, and nobody drops it, changes it or leaves CLASSIFY without it.
No model, no forge.
"""
import importlib.util
import json
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name):
    spec = importlib.util.spec_from_file_location("upgrade_fixture_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


V = _load("test_specs_verify")
R = _load("test_retire_spec_format")    # a state and an entry, and the hook's `validate()`
P, git, ok, transition = V.P, V.git, V.ok, V.transition
TICKET, CHANGE = V.TICKET, V.CHANGE


def _without_specs(value):
    if isinstance(value, dict):
        return {k: _without_specs(v) for k, v in value.items() if k != "specs"}
    return [_without_specs(v) for v in value] if isinstance(value, list) else value


def before_the_update(repo):
    """The ticket as the version before #207 left it out of CLASSIFY."""
    path = P.folder(repo) / "state.json"
    path.write_text(json.dumps(_without_specs(json.loads(path.read_text(encoding="utf-8"))),
                               indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for journal in (P.folder(repo) / "journal.jsonl", repo / ".daw-journal.jsonl"):
        journal.write_text("".join(
            json.dumps(_without_specs(json.loads(ln)), ensure_ascii=False) + "\n"
            for ln in journal.read_text(encoding="utf-8").splitlines()), encoding="utf-8")
    git(repo, "add", "--", "daw")
    if git(repo, "status", "--porcelain"):
        git(repo, "commit", "-q", "-m", "chore(daw): as the version before left it")
        git(repo, "push", "-q", "origin", V.BRANCH)


@pytest.fixture(scope="module")
def built_old(tmp_path_factory):
    return V.build(tmp_path_factory.mktemp("specs-old"), before_the_update)


@pytest.fixture()
def old(built_old, tmp_path, monkeypatch):
    return V.copy_of(built_old, tmp_path, monkeypatch)


@pytest.fixture(scope="module")
def built_new(tmp_path_factory):
    return V.build(tmp_path_factory.mktemp("specs-new"))


@pytest.fixture()
def new(built_new, tmp_path, monkeypatch):
    (tmp_path / "new").mkdir()
    return V.copy_of(built_new, tmp_path / "new", monkeypatch)


def openspec(repo):
    return {str(p.relative_to(repo)): p.read_bytes()
            for p in sorted((repo / "openspec").rglob("*")) if p.is_file()}


def close(repo):
    """CLOSEOUT's gates and the edge to IDLE."""
    ok(transition(repo, "--claim", "commit", "--write"))
    ok(transition(repo, "--claim", "pr", "--write"))
    return ok(transition(repo, "--to", "IDLE", "--action", "closed", "--write"))


# ── C8: the same ticket, classified before and after ─────────────────────────

def test_c8_a_ticket_classified_before_closes_as_before_and_a_new_one_does_not(old, new):
    assert V.state(new).get("specs") == "daw", "a new FEATURE does not record `specs`"
    assert "specs" not in V.state(old) or V.state(old)["specs"] is None
    was = openspec(old)
    r = ok(V.to_closeout(old))
    # No step: the change is open, no description was written, no receipt.
    assert openspec(old) == was and (old / CHANGE / "proposal.md").is_file()
    assert not (old / V.RECEIPT).exists()
    assert "what: %s/" % CHANGE in r.stderr
    # No new refusal: the commit gate goes on reading tracked files only.
    P.write(old, "openspec/specs/draft/spec.md", "# a draft nobody committed\n")
    close(old)
    assert V.state(old)["phase"] == "IDLE" and openspec(old).keys() - was.keys() == {
        "openspec/specs/draft/spec.md"}
    # The new one, over the same work, is applied and archived.
    ok(V.to_closeout(new))
    assert (new / V.DESCRIPTION).is_file() and V.archived(new)
    git(new, "commit", "-q", "-m", "feat: the export")
    close(new)
    assert V.state(new)["phase"] == "IDLE" and V.state(new)["specs"] is None


def test_c8_a_change_archived_by_hand_after_the_merge_still_verifies(old):
    ok(V.to_closeout(old))
    ok(transition(old, "--claim", "commit", "--write"))
    os.makedirs(old / "openspec" / "changes" / "archive")
    os.rename(old / CHANGE, old / "openspec" / "changes" / "archive" / ("2026-04-01-" + V.NAME))
    V.D.commit_all(old, "chore: openspec archive")
    git(old, "checkout", "-q", "--detach")
    r = V.D.verify(old, today=None)
    assert r.returncode == 0, r.stdout[-2500:] + r.stderr[-1000:]
    assert not [ln for ln in r.stdout.splitlines() if "specs-applied" in ln]


def test_c8_going_back_from_closeout_does_as_before(old):
    was = openspec(old)
    ok(V.to_closeout(old))
    ok(transition(old, "--to", "VERIFY", "--action", "correction: a typo", "--write"))
    assert openspec(old) == was and V.state(old)["phase"] == "VERIFY"


@pytest.mark.parametrize("which, value", [("old", None), ("new", "daw")])
def test_c8_a_pause_and_a_resume_keep_what_the_ticket_was_classified_with(
        which, value, request):
    repo = request.getfixturevalue(which)
    ok(transition(repo, "--to", "IDLE", "--action", "pause: back tomorrow", "--write"))
    ok(transition(repo, "--resume", TICKET, "--write"))
    assert V.state(repo)["phase"] == "VERIFY" and V.state(repo).get("specs") == value
    ok(V.to_closeout(repo))
    assert (repo / V.RECEIPT).exists() is (value == "daw")


def approved_before_210(repo):
    """The ticket's Spec as the version before #210 approved it: a change with
    no TEST line, and a receipt and its record with no `tests`."""
    path = repo / CHANGE / P._OS.CAPABILITY
    path.write_text("\n".join(ln for ln in path.read_text(encoding="utf-8").split("\n")
                              if "**TEST**" not in ln), encoding="utf-8")
    receipts = P.folder(repo) / "receipts"
    old, = [n for n in os.listdir(receipts) if n.startswith("spec-validated-")]
    sealed = V._load("daw_receipt", "daw/scripts/daw_receipt.py")
    new = "spec-validated-" + sealed.digest_of(sealed.sealed_text(
        str(repo / P.SPEC), (repo / P.SPEC).read_text(encoding="utf-8"), str(repo)))
    text = (receipts / old).read_text(encoding="utf-8")
    assert "tests: 4\n" in text
    (receipts / new).write_text(text.replace("tests: 4\n", ""), encoding="utf-8")
    os.unlink(receipts / old)
    for journal in (P.folder(repo) / "journal.jsonl", repo / ".daw-journal.jsonl"):
        journal.write_text(journal.read_text(encoding="utf-8").replace(old, new).replace(
            '"tests": "4", ', ""), encoding="utf-8")
    V.D.commit_all(repo, "chore: as the version before left it")
    git(repo, "push", "-q", "origin", V.BRANCH)


def test_a_spec_approved_before_its_scenarios_named_tests_closes_as_before(new):
    approved_before_210(new)
    os.unlink(new / V.TESTS)
    git(new, "commit", "-q", "-am", "test: gone")
    ok(V.to_closeout(new))
    assert "**TEST**" not in (new / V.DESCRIPTION).read_text(encoding="utf-8")
    git(new, "commit", "-q", "-m", "feat: the export")
    ok(transition(new, "--claim", "commit", "--write"))
    git(new, "checkout", "-q", "--detach")
    r = V.D.verify(new, today=None)
    assert r.returncode == 0, r.stdout[-2500:] + r.stderr[-1000:]


# ── The field: who gets it, and nobody else writes it ────────────────────────

def test_a_ticket_in_the_legacy_state_file_records_none(tmp_path):
    with open(R.classified(tmp_path), encoding="utf-8") as fh:
        state = json.load(fh)
    assert state["what"] == "openspec" and state.get("specs") is None


@pytest.mark.parametrize("tier, folder, value", [
    ("FEATURE", True, "daw"), ("FIX", True, "daw"), ("QUICK-FIX", True, "daw"),
    ("DISCOVERY", True, None), ("FIX", False, None)])
def test_a_feature_and_a_fix_leave_classify_with_it(tier, folder, value):
    helper = V._load("transition", "daw/scripts/transition.py")
    was = R.state("CLASSIFY", tier=tier, history=[R.entry("IDLE", "CLASSIFY", ticket=TICKET)])
    state = helper.build_next_state(was, "DEFINE", "classified", [], tier, in_folder=folder)
    assert state.get("specs") == value and state["history"][-1].get("specs") == value


@pytest.mark.parametrize("tier", ["FIX", "QUICK-FIX"])
def test_a_fix_under_way_stays_without_it(tier):
    helper = V._load("transition", "daw/scripts/transition.py")
    was = R.state("DEFINE", tier=tier, what="openspec",
                  history=[R.entry("CLASSIFY", "DEFINE", ticket=TICKET, tier=tier)])
    state = helper.build_next_state(was, "CODE", "approved", ["define"], None)
    assert state.get("specs") is None and "specs" not in state["history"][-1]


HIST = [R.entry("IDLE", "CLASSIFY", ticket=TICKET), R.entry("CLASSIFY", "DEFINE", ticket=TICKET)]


@pytest.mark.parametrize("was, now", [("daw", None), ("daw", "openspec"), (None, "daw"),
                                      (None, True)])
def test_the_hook_refuses_specs_dropped_or_changed_mid_ticket(was, now):
    before = R.state("DEFINE", what="openspec", history=HIST, specs=was)
    why = R.refusal(before, dict(before, specs=now))
    assert why and "`specs`" in why, why
    # On an edge too, not only on an in-phase write.
    after = dict(before, specs=now, phase="PLAN", gates={},
                 history=HIST + [R.entry("DEFINE", "PLAN", ticket=TICKET)])
    why = R.refusal(before, after)
    assert why and "`specs`" in why, why


def test_the_hook_lets_specs_be_recorded_on_the_edge_out_of_classify():
    before = R.state("CLASSIFY", history=HIST[:1])
    after = R.state("DEFINE", what="openspec", history=HIST, specs="daw")
    assert "`specs`" not in (R.refusal(before, after) or "")


def test_the_hook_refuses_specs_at_idle():
    idle = {"phase": "IDLE", "tier": None, "ticket": None, "gates": {}, "history": []}
    why = R.refusal(idle, dict(idle, specs="daw"))
    assert why and "`specs`" in why, why


@pytest.mark.parametrize("carried, back, fine", [
    ("daw", "daw", True), ("daw", None, False), (None, None, True), (None, "daw", False)])
@pytest.mark.parametrize("verb, ticket", [("resume", TICKET), ("split", TICKET + "a")])
def test_a_resume_and_a_split_child_come_back_with_the_pauses_value(
        carried, back, fine, verb, ticket):
    pause = R.entry("DEFINE", "IDLE", "pause: split into two", ticket=TICKET, tier="FEATURE",
                    what="openspec", **({"specs": carried} if carried else {}))
    hist = HIST + [pause]
    idle = {"phase": "IDLE", "tier": None, "ticket": None, "gates": {}, "history": hist}
    entry = R.entry("IDLE", "DEFINE", verb + ": it", ticket=ticket, tier="FEATURE")
    assert R.vt.reentry_specs(hist, len(hist), entry) == carried
    after = R.state("DEFINE", ticket=ticket, what="openspec", history=hist + [entry], specs=back)
    why = R.refusal(idle, after) or ""
    assert ("`specs`" not in why) is fine, why
    helper = V._load("transition", "daw/scripts/transition.py")
    built = helper.build_next_state(idle, "DEFINE", verb + ": it", [], None, ticket=ticket)
    assert built.get("specs") == carried


@pytest.mark.parametrize("change, asked", [
    ({}, True), ({"tier": "FIX"}, True), ({"tier": "QUICK-FIX"}, True), ({"specs": "daw"}, False),
    ({"tier": "FIX", "specs": "daw"}, False), ({"tier": "DISCOVERY"}, False),
    ({"ticket": None}, False)])
def test_no_ticket_that_changes_the_product_leaves_classify_without_it(tmp_path, change, asked):
    before = R.state("CLASSIFY", history=HIST[:1])
    after = dict(R.state("DEFINE", what="openspec", history=HIST), **change)
    mine = str(tmp_path / "daw" / "tickets" / TICKET / "state.json")
    why = R.vt.specs_missing(str(tmp_path), before, after, mine)
    assert bool(why) is asked, why
    assert not why or "transition.py" in why
    # The legacy state file has no folder for the receipt.
    assert R.vt.specs_missing(str(tmp_path), before, after,
                              str(tmp_path / ".daw-state.json")) is None


def test_the_hook_asks_for_it_on_a_real_write(tmp_path, monkeypatch):
    """`decide_pre` asks `specs_missing` of the edge, with the file it writes."""
    path = R.classified(tmp_path)
    with open(path, encoding="utf-8") as fh:
        state = json.load(fh)
    before = dict(state, phase="CLASSIFY", tier=None, what=None, config=None,
                  history=state["history"][:1])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(before, fh)
    monkeypatch.setattr(R.vt, "specs_missing", lambda *asked: "asked of " + asked[3])
    why = R.vt.decide_pre(path, R.GRAPH_PATH, "Write",
                          {"file_path": path, "content": json.dumps(state)}, [path],
                          repo=str(tmp_path))
    assert why == "asked of " + path, why


def test_the_schema_knows_specs_and_only_its_values():
    state = {"phase": "PLAN", "history": []}
    check = R.vt.daw_state.validate_schema
    assert check(dict(state, specs="daw")) == check(dict(state, specs=None)) == check(state) == []
    assert check(dict(state, specs="openspec"))
