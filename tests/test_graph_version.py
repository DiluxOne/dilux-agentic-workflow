"""#259: each ticket keeps the version of the transition graph it was opened under.

Version 1 (`transition-graph.json`) has the old tiers and is never edited;
version 2 (`transition-graph-2.json`) has the types FEAT, BUG, DOC and TASK,
each with today's FEATURE path. A ticket's state says which one it walks, in
`graph`, from the edge out of CLASSIFY until IDLE; a state with no `graph` is a
ticket of version 1. The hook, `transition.py` and `daw verify` ask
`validate-transition.graph_for`, and every reader of `tier` knows the types.

The tickets are the ones `test_specs_verify.py` (a FEATURE) and
`test_specs_fix.py` (a FIX and a QUICK-FIX) walk, with the real scripts. No
model, no forge.
"""
import functools
import hashlib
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
RULES = os.path.join(ROOT, "daw", "rules")
GRAPH = os.path.join(RULES, "transition-graph.json")
GRAPH_2 = os.path.join(RULES, "transition-graph-2.json")
DAW = os.path.join(SCRIPTS, "daw.py")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import legacy_tiers  # noqa: E402
from registry_seed import seed  # noqa: E402

# type -> (the tier whose rules judge it, its ID, its branch)
TYPES = {"FEAT": ("FEATURE", "FEAT-007", "feat/FEAT-007-the-list"),
         "BUG": ("FIX", "FIX-007", "fix/FIX-007-the-list"),
         "DOC": ("FEATURE", "DOC-007", "docs/DOC-007-the-list"),
         "TASK": ("FEATURE", "TASK-007", "chore/TASK-007-the-list")}
FULL = ["IDLE", "CLASSIFY", "DEFINE", "PLAN", "CODE", "VERIFY", "CLOSEOUT", "IDLE"]
PATHS = {"FEATURE": FULL, "FIX": FULL,
         "QUICK-FIX": ["IDLE", "CLASSIFY", "DEFINE", "CODE", "CLOSEOUT", "IDLE"]}


def _load(name, as_="graph"):
    spec = importlib.util.spec_from_file_location(
        "%s_fixture_%s" % (as_, name.replace("-", "_")),
        os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Contract:
    """A module, and a name it does not have is a failed assertion: on a method
    with no versions of the graph these tests fail, and never break."""

    def __init__(self, module):
        self._module = module

    def __getattr__(self, name):
        assert hasattr(self._module, name), "%s has no `%s`" % (self._module.__name__, name)
        return getattr(self._module, name)


def _script(name):
    spec = importlib.util.spec_from_file_location(
        "graph_script_" + name.replace("-", "_"), os.path.join(SCRIPTS, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _module(name):
    return Contract(importlib.import_module(name))


def _json(path):
    assert os.path.isfile(path), "%s is not there" % path
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


vt = Contract(_script("validate-transition"))
helper = Contract(_script("transition"))
R = _load("test_retire_spec_format")     # a state and an entry, as the hook judges them
entry, state = R.entry, R.state
RECORD = _json(os.path.join(ROOT, "daw", "ticket-record.schema.json"))


# ── The walks: the ticket of each tier, from IDLE to the close ───────────────

def walk_of(tier):
    """`(the module that walks it, its ticket, its branch, its walk until the
    edge into CLOSEOUT, where it closes)`, in modules of its own."""
    V = _load("test_specs_verify", "walk_" + tier)
    if tier in ("FEATURE", "FEAT"):
        return V, V.TICKET, V.BRANCH, lambda base: V.to_verify(V.P.make_repo(base))
    F = _load("test_specs_fix", "walk_" + tier)
    to = F.to_the_end_of_code if tier == "QUICK-FIX" else F.to_verify
    return F.V, F.TICKET, F.BRANCH, lambda base: to(F.make_repo(base))


def rewritten(mp, P, rewrite):
    """Every script the walk runs, with its arguments through `rewrite`."""
    real = P.run
    mp.setattr(P, "run", lambda repo, *argv, **more: real(repo, *rewrite(list(argv)), **more))


def opened_before(tier, base, argv):
    """The edge out of CLASSIFY by the method of before, with its tier; the rest,
    as it is."""
    argv = typed(tier, argv)
    if "--to" in argv and argv[argv.index("--to") + 1] == "DEFINE" and "--type" in argv:
        return [*legacy_tiers.legacy_argv(base), *argv[3:]]
    return argv


def whole_before(tier, base, argv):
    """Every script of the walk, by the method of before."""
    dest = legacy_tiers.legacy_method(base)
    return [a.replace(os.path.join(ROOT, "daw") + os.sep, dest + os.sep)
            for a in typed(tier, argv)]


def typed(type_, argv):
    """The same walk by a ticket of `type_`: the flag is the only difference."""
    for flag in ("--tier", "--type"):
        if flag in argv:
            at = argv.index(flag)
            argv[at:at + 2] = ["--type" if argv[0].endswith("transition.py") else "--tier", type_]
    return argv


def closed_by(base, tier, rewrite):
    """A ticket of `tier` walked from IDLE to its close, its branch pushed."""
    V, ticket, branch, to_the_end = walk_of(tier)
    (base / "home").mkdir()
    flow = _load("test_specs_flow", "walk_" + tier)
    with pytest.MonkeyPatch.context() as mp:
        V.D._set_env(base / "home", mp)
        flow.stand_ins(base, mp, (branch,))
        rewritten(mp, V.P, functools.partial(rewrite, base))
        to_the_end(base)
        flow.closes(V, base / "first")
    return ticket, branch, V


def verifies(V, base, branch, monkeypatch):
    """`daw verify` passes the branch the ticket closed on, as CI checks it out,
    and replays the closed state the closing edge left in the checkout."""
    V.D._set_env(base / "home", monkeypatch)
    pushed = base / "ci"
    V.git(base, "clone", "-q", "--branch", branch, str(base / "origin.git"), str(pushed))
    V.git(pushed, "checkout", "-q", "--detach")
    r = V.D.verify(pushed, branch=branch, today=None)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
    r = V.D.verify(base / "first", branch=branch, today=None)
    assert [ln for ln in V.D.lines(r, "PASS") if "V3-journal" in ln], r.stdout[-2000:]


def folder_text(repo, ticket):
    """Every file of the ticket's folder, as one text."""
    out = []
    for base, _, names in os.walk(repo / "daw" / "tickets" / ticket):
        for name in sorted(names):
            with open(os.path.join(base, name), encoding="utf-8") as fh:
                out.append(fh.read())
    return "\n".join(out)


def phases(saved):
    """The phases a history goes through, in order; a claim moves none."""
    moved = [e for e in saved["history"] if e["from"] != e["to"]]
    return [moved[0]["from"]] + [e["to"] for e in moved]


def saved_state(repo, ticket):
    return _json(repo / "daw" / "tickets" / ticket / "state.json")


def hooks_pass(repo):
    """Neither hook finds anything to refuse in what is on the disk."""
    event = {"tool_name": "Bash", "tool_input": {"command": "true"}}
    for mode in ("pre", "post"):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook-gate.py"), "--mode", mode,
                            "--graph", GRAPH, "--repo", str(repo)], input=json.dumps(event),
                           capture_output=True, text=True, cwd=str(repo))
        assert r.returncode == 0, mode + ": " + r.stderr[-1500:]


# ── C7: what was opened before the update keeps its path and its verdict ─────

@pytest.mark.parametrize("when", ["opened", "closed"])
@pytest.mark.parametrize("tier", legacy_tiers.TIERS)
def test_c7_a_ticket_opened_before_the_update_keeps_its_path_and_verifies(
        tmp_path, monkeypatch, tier, when):
    """`opened`: out of CLASSIFY before the update, and the method as it is takes
    it to the close. `closed`: whole before it, and only judged by this one."""
    ticket, branch, V = closed_by(tmp_path, tier,
                                  functools.partial(opened_before if when == "opened"
                                                    else whole_before, tier))
    repo = tmp_path / "first"
    saved = saved_state(repo, ticket)
    assert phases(saved) == PATHS[tier], saved["history"]
    assert {e["tier"] for e in saved["history"] if "tier" in e} == {tier}
    # Its files gain nothing, and it is judged by version 1, whole and unedited.
    assert '"graph"' not in folder_text(repo, ticket)
    assert vt.graph_for(GRAPH, {"graph": vt.run_graph(saved)}) == _json(GRAPH)
    hooks_pass(repo)
    verifies(V, tmp_path, branch, monkeypatch)


@pytest.mark.parametrize("tier", legacy_tiers.TIERS)
@pytest.mark.parametrize("retired", [False, True])
def test_c7_legacy_tiers_opens_it_whether_or_not_the_product_still_does(
        tmp_path, monkeypatch, tier, retired):
    """The helper of the tests holds on a product that retires the old tiers."""
    source = None
    if retired:
        source = str(tmp_path / "product")
        shutil.copytree(os.path.join(ROOT, "daw"), source,
                        ignore=shutil.ignore_patterns("__pycache__"))
        for script, name in legacy_tiers.RETIRES:
            legacy_tiers.set_table(os.path.join(source, "scripts", script), name,
                                   dict.fromkeys(legacy_tiers.TIERS, "its type"))
    P = opener()
    repo = in_classify(tmp_path, monkeypatch, P, "FIX-007")
    opened = legacy_tiers.leave_classify(tmp_path, repo, tier, "FIX-007", "--title", "the list",
                                         "--branch-name", "the-list", "--action", "classified",
                                         source=source)
    assert opened["phase"] == "DEFINE" and opened["specs"] == "daw"
    step(P, repo, "--to", "IDLE", "--action", "pause: later")
    hooks_pass(repo)
    r = P.transition(repo, "--resume", "FIX-007", "--write")
    assert r.returncode == 0, r.stderr
    back = saved_state(repo, "FIX-007")
    assert (back["tier"], back["phase"]) == (tier, "DEFINE") and "graph" not in back
    hooks_pass(repo)


# ── A ticket in CLASSIFY, for the cases that need no whole walk ──────────────

def opener():
    return _load("test_ticket_proof", "open")


def in_classify(tmp_path, monkeypatch, P, *tickets):
    (tmp_path / "home").mkdir()
    _load("test_daw_verify", "env")._set_env(tmp_path / "home", monkeypatch)
    repo = P.make_repo(tmp_path)
    seed(repo, *tickets)
    step(P, repo, "--to", "CLASSIFY", "--action", "classify: the list")
    for ticket in tickets:
        P.write(repo, ".daw-work/context-check-%s.md" % ticket, "Nothing to report.\n")
    return repo


def step(P, repo, *args):
    return P.ok(P.transition(repo, *args, "--write"))


def opened_as(P, repo, type_, flag="--type"):
    ticket = TYPES[type_][1]
    step(P, repo, "--to", "DEFINE", flag, type_, "--ticket", ticket, "--title", "the list",
         "--branch-name", "the-list", "--action", "classified: it")
    return ticket


# ── The two graphs ───────────────────────────────────────────────────────────

def test_version_1_is_the_file_it_was():
    """`transition-graph.json` is never edited again: a ticket of version 1 may be
    open anywhere, and this is the path it walks."""
    with open(GRAPH, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    assert digest == "565b2af2d658d2e02b4e0e89f55eb79a5da5d9859e7c47dabc5f10bf5bd12e6a"


def test_version_2_gives_each_type_the_edges_of_a_feature():
    one, two = _json(GRAPH), _json(GRAPH_2)
    assert set(two["tiers"]) == set(TYPES)
    for key in ("format_version", "common", "no_walkaway"):
        assert two[key] == one[key], key
    for type_ in TYPES:
        assert vt._effective_edges(two, type_) == vt._effective_edges(one, "FEATURE"), type_


@pytest.mark.parametrize("value, name", [({}, "transition-graph.json"),
                                         ({"graph": None}, "transition-graph.json"),
                                         ({"graph": "2"}, "transition-graph-2.json")])
def test_graph_for_loads_the_version_the_state_names(value, name):
    assert vt.graph_for(GRAPH, value) == _json(os.path.join(RULES, name))


@pytest.mark.parametrize("value, named", [
    ("3", "transition-graph-3.json"), ("../transition-graph", "transition-graph"),
    ("", "transition-graph"), (2, "transition-graph"), ("02", "transition-graph"),
    ("2\n", "transition-graph"), ("٢", "transition-graph"), (False, "transition-graph")])
def test_a_version_with_no_file_is_refused_and_never_replaced(value, named):
    with pytest.raises(vt.Block) as why:
        vt.graph_for(GRAPH, {"graph": value})
    assert named in str(why.value) and repr(value) in str(why.value)


def without_graph_2(tmp_path):
    """The rules of an install whose scripts were updated and whose rules were not."""
    rules = tmp_path / "rules"
    rules.mkdir()
    shutil.copy(GRAPH, rules)
    return str(rules / "transition-graph.json")


def test_a_missing_graph_file_stops_only_the_tickets_of_that_version(tmp_path):
    graph = without_graph_2(tmp_path)
    assert vt.graph_for(graph, {}) == _json(GRAPH)
    path = tmp_path / ".daw-state.json"
    for graph_of, tier, code in (({}, "FEATURE", 0), ({"graph": "2"}, "FEAT", 2)):
        path.write_text(json.dumps(state("CODE", tier=tier, ticket="FEAT-007", history=[
            entry("IDLE", "CLASSIFY"), entry("CLASSIFY", "DEFINE"), entry("DEFINE", "PLAN"),
            entry("PLAN", "CODE")], **graph_of)), encoding="utf-8")
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "transition.py"), "--state",
                            str(path), "--graph", graph, "--block", "1/2"],
                           capture_output=True, text=True, cwd=str(tmp_path))
        assert r.returncode == code, r.stderr
        assert ("transition-graph-2.json" in r.stderr) is bool(code), r.stderr


def test_the_run_of_a_closed_ticket_names_its_version():
    closed = [entry("CLOSEOUT", "IDLE", tier="FEAT", graph="2")]
    idle = {"phase": "IDLE", "graph": None}
    assert vt.run_graph(dict(idle, history=closed)) == "2"
    # Only the run that ends there: the one before it may be of another version.
    assert vt.run_graph(dict(idle, history=closed + [entry("CLOSEOUT", "IDLE")])) is None
    assert vt.run_graph({"phase": "CODE", "graph": "2", "history": []}) == "2"


# ── The state's `graph`, from CLASSIFY to IDLE ───────────────────────────────

@pytest.mark.parametrize("type_", sorted(TYPES))
def test_a_type_leaves_classify_with_its_id_its_branch_and_version_2(tmp_path, monkeypatch, type_):
    P = opener()
    assert type_ in RECORD["properties"]["tier"]["enum"]
    ticket, branch = TYPES[type_][1:]
    repo = in_classify(tmp_path, monkeypatch, P, ticket)
    opened_as(P, repo, type_, "--tier" if type_ == "DOC" else "--type")
    assert P.git(repo, "rev-parse", "--abbrev-ref", "HEAD") == branch
    now = saved_state(repo, ticket)
    assert (now["tier"], now["graph"], now["specs"]) == (type_, "2", "daw")
    assert [e.get("graph") for e in now["history"]] == [None, "2"]
    hooks_pass(repo)
    # The pause resets it and keeps it on its entry; the resume gives it back.
    step(P, repo, "--to", "IDLE", "--action", "pause: later")
    paused = json.loads(P.git(repo, "show", "%s:daw/tickets/%s/state.json" % (branch, ticket)))
    assert paused["graph"] is None and paused["history"][-1]["graph"] == "2"
    hooks_pass(repo)
    step(P, repo, "--resume", ticket)
    back = saved_state(repo, ticket)
    assert (back["tier"], back["graph"], back["phase"]) == (type_, "2", "DEFINE")
    assert back["history"][-1]["graph"] == "2"
    hooks_pass(repo)
    assert not [e for e in back["history"][1:] if e.get("graph") != "2"]


HIST = [entry("IDLE", "CLASSIFY", ticket="FEAT-007"),
        entry("CLASSIFY", "DEFINE", ticket="FEAT-007", tier="FEAT", graph="2")]
IDLE = {"phase": "IDLE", "tier": None, "ticket": None, "gates": {}, "history": []}


def refused(old, new):
    """Why the hook refuses the write `old` -> `new`, or ""."""
    try:
        vt.validate(old, new, vt.graph_of_edge(GRAPH, old, new))
    except vt.Block as why:
        return str(why)
    return ""


def in_define(tier="FEAT", graph="2", **more):
    given = {} if graph is None else {"graph": graph}
    return state("DEFINE", tier=tier, ticket="FEAT-007", what="openspec", specs="daw",
                 history=HIST, **given, **more)


def test_the_edge_out_of_classify_records_it():
    before = state("CLASSIFY", tier=None, ticket="FEAT-007", history=HIST[:1])
    assert refused(before, in_define()) == ""
    assert refused(before, in_define("FEATURE", None)) == ""
    # A type without it has no path, and an old tier with it is no ticket of version 2.
    assert "`graph`" in refused(before, in_define("FEAT", None))
    assert "`graph`" in refused(before, in_define("FEATURE", "2"))
    # In CLASSIFY nothing has it yet.
    assert "`graph`" in refused(before, dict(before, graph="2"))


@pytest.mark.parametrize("tier, was, now", [("FEAT", "2", None), ("FEATURE", None, "2"),
                                            ("FEAT", "2", "1"), ("FEAT", "2", True)])
def test_it_is_refused_dropped_or_changed_mid_ticket(tier, was, now):
    before = in_define(tier, was)
    after = dict(before, graph=now)
    with pytest.raises(vt.Block) as raised:
        vt.validate(before, after, _json(GRAPH_2))
    said = "outside CLASSIFY" if now in (None, "2") else 'must be null or "2"'
    assert "`graph`" in str(raised.value) and said in str(raised.value), str(raised.value)
    edge = dict(after, phase="PLAN", gates={"define": True},
                history=HIST + [entry("DEFINE", "PLAN", ticket="FEAT-007", tier=tier)])
    with pytest.raises(vt.Block) as raised:
        vt.validate(dict(before, gates={"define": True}), edge, _json(GRAPH_2))
    assert "`graph`" in str(raised.value)


def test_it_is_refused_at_idle():
    assert "`graph`" in refused(IDLE, dict(IDLE, graph="2"))


def test_a_ticket_dropped_to_version_1_and_reclassified_in_two_writes_is_refused():
    """Dropped first and the tier changed after: neither write lands."""
    before = in_define()
    assert "`graph`" in refused(before, dict(before, graph=None))
    assert refused(before, dict(before, tier="QUICK-FIX", graph=None))


@pytest.mark.parametrize("verb, ticket", [("resume", "FEAT-007"), ("split", "FEAT-007a")])
@pytest.mark.parametrize("tier, carried", [("FEAT", "2"), ("FEATURE", None)])
def test_a_resume_and_a_split_child_take_the_version_of_the_pause(verb, ticket, tier, carried):
    stamped = {"graph": carried} if carried else {}
    hist = [HIST[0], entry("CLASSIFY", "DEFINE", ticket="FEAT-007", tier=tier, **stamped),
            entry("DEFINE", "IDLE", "pause: split into two", ticket="FEAT-007", tier=tier,
                  what="openspec", specs="daw", **stamped)]
    idle = dict(IDLE, history=hist)
    back = entry("IDLE", "DEFINE", verb + ": it", ticket=ticket, tier=tier, **stamped)
    assert vt.reentry_graph(hist, len(hist), back) == carried

    def returned(graph):
        given = {} if graph is None else {"graph": graph}
        return state("DEFINE", tier=tier, ticket=ticket, what="openspec", specs="daw",
                     history=hist + [back], **given)
    assert refused(idle, returned(carried)) == ""
    why = refused(idle, returned(None if carried else "2"))
    assert "`graph`" in why and "on the way back in" in why, why
    built = helper.build_next_state(idle, "DEFINE", verb + ": it", [], None, ticket=ticket)
    assert built.get("graph") == carried and built["history"][-1].get("graph") == carried
    assert ("graph" in built) is bool(carried), "an old ticket's file gained a key"
    assert refused(idle, built) == ""


def test_a_hand_written_state_cannot_change_it_through_the_hooks(tmp_path, monkeypatch):
    """The disk, as the post hook reads it after a shell wrote it."""
    P = opener()
    repo = in_classify(tmp_path, monkeypatch, P, "FEAT-007")
    opened_as(P, repo, "FEAT")
    path = repo / "daw" / "tickets" / "FEAT-007" / "state.json"
    good = _json(path)
    r = P.hook(repo, "pre")
    assert r.returncode == 0, r.stderr
    for forged in (dict(good, graph=None), dict(good, graph="3"),
                   {k: v for k, v in good.items() if k != "graph"}):
        path.write_text(json.dumps(forged, indent=2), encoding="utf-8")
        r = P.hook(repo, "post")
        assert r.returncode == 2 and "graph" in r.stderr, r.stderr
        r = P.transition(repo, "--to", "PLAN", "--action", "approved", "--write")
        assert r.returncode == 2, r.stderr
    path.write_text(json.dumps(good, indent=2), encoding="utf-8")
    hooks_pass(repo)


def test_a_write_through_the_hook_is_judged_by_the_tickets_version(tmp_path):
    """`decide_pre`: an edge only version 2 has for the type, on a real Write."""
    path = str(tmp_path / ".daw-state.json")
    before = state("DEFINE", tier="FEAT", ticket="FEAT-007", graph="2", what="openspec",
                   history=HIST)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(before, fh)

    def write(graph):
        after = dict(before, phase="PLAN", gates={}, graph=graph, history=HIST + [
            entry("DEFINE", "PLAN", ticket="FEAT-007", tier="FEAT", graph="2")])
        with pytest.raises(vt.Block) as why:
            vt.decide_pre(path, GRAPH, "Write", {"file_path": path, "content": json.dumps(after)},
                          [path], repo=str(tmp_path))
        return str(why.value)
    assert "gate 'define' required for DEFINE->PLAN" in write("2")
    assert "`graph`" in write(None)


def test_what_lands_on_the_disk_is_judged_by_the_tickets_version(tmp_path):
    """`decide_post`: an edge the journal has not seen yet, and what it owes."""
    path = str(tmp_path / ".daw-state.json")

    def refusal_of(now):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(now, fh)
        try:
            return vt.decide_post(path, GRAPH) or ""
        except vt.Block as why:
            return str(why)
    assert refusal_of(in_define()) == ""
    (tmp_path / ".daw-journal.jsonl").unlink()
    why = refusal_of(dict(in_define(), phase="PLAN", gates={"define": True}, history=HIST + [
        entry("DEFINE", "PLAN", ticket="FEAT-007", tier="FEAT", graph="2")]))
    assert "the define gate" in why, why


# ── A new type, whole: every gate of today's path, and the close ─────────────

@pytest.mark.parametrize("type_", ["FEAT", "BUG"])
def test_a_type_owes_todays_path_and_closes(tmp_path, monkeypatch, type_):
    ticket, branch, V = closed_by(tmp_path, type_, lambda base, argv: typed(type_, argv))
    repo = tmp_path / "first"
    saved = saved_state(repo, ticket)
    assert phases(saved) == FULL
    assert saved["graph"] is None
    assert [e for e in saved["history"] if e.get("graph") != "2"] == saved["history"][:1]
    assert {e["tier"] for e in saved["history"][1:]} == {type_}
    claimed = {g for e in saved["history"] if e["from"] == e["to"]
               for g in e["action"].split(": ", 1)[1].split(", ")}
    assert claimed == {"define", "spec", "threat", "tests", "sast", "verify", "commit", "pr"}
    # The receipts say the type, never the tier whose rules judged it.
    receipts = repo / "daw" / "tickets" / ticket / "receipts"
    tiers = {ln for name in os.listdir(receipts)
             for ln in (receipts / name).read_text(encoding="utf-8").splitlines()
             if ln.startswith("tier: ")}
    assert tiers == {"tier: " + type_}
    hooks_pass(repo)
    verifies(V, tmp_path, branch, monkeypatch)
    # `daw verify` replays it on version 2: with no journal entry blessed, an
    # edge looked up in version 1 would be in no graph.
    daw_verify_py = _script("daw_verify")
    asked = []
    judge = daw_verify_py._vt()
    monkeypatch.setattr(judge, "replay_run", lambda path, graph, disk: asked.append(graph))
    daw_verify_py._check_journal(daw_verify_py.Run(True), str(repo), ticket, saved,
                                 str(repo / "daw/tickets" / ticket / "state.json"))
    assert asked == [_json(GRAPH_2)]


def test_going_back_is_judged_by_the_version_of_the_ticket(tmp_path):
    """`--to PLAN` from CODE gives up `spec` and `threat`, as version 2 says."""
    hist = HIST + [entry("DEFINE", "PLAN"), entry("PLAN", "CODE")]
    path = tmp_path / ".daw-state.json"
    path.write_text(json.dumps(state("CODE", tier="TASK", ticket="TASK-007", graph="2",
                                     gates={"define": True, "spec": True, "threat": True},
                                     history=hist)), encoding="utf-8")
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "transition.py"), "--state",
                        str(path), "--graph", GRAPH, "--to", "PLAN", "--action", "back: the spec"],
                       capture_output=True, text=True, cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["gates"] == {"define": True}


def test_the_status_box_says_what_comes_next_for_a_type(tmp_path):
    box = helper._status_box(state("PLAN", tier="DOC", ticket="DOC-007", graph="2"), vt,
                             vt.graph_for(GRAPH, {"graph": "2"}))
    assert "next: CODE (needs spec, threat)" in box and "DEFINE (back)" in box


# ── Which rules judge a type ─────────────────────────────────────────────────

def test_rules_tier():
    rules = _module("daw_receipt").rules_tier
    assert {t: rules(t) for t in TYPES} == {t: row[0] for t, row in TYPES.items()}
    for tier in ("FEATURE", "FIX", "QUICK-FIX", "DISCOVERY", "FREE", None, "", "feat"):
        assert rules(tier) == tier


def test_the_tiers_come_from_both_graphs(tmp_path):
    both = set(_json(GRAPH)["tiers"]) | set(_json(GRAPH_2)["tiers"])
    assert set(_module("daw_receipt").TIERS) == both
    assert set(helper._tiers()) == both
    # And the types whose rules are known are the ones version 2 has.
    assert set(_module("daw_receipt").RULES_TIER) == set(_json(GRAPH_2)["tiers"])


DOCUMENTS = [
    ("FEAT", "validate_prd.py", "docs/daw/prd/prd-FEAT-001.md",
     "# PRD FEAT-001\n\n## Problem Statement\nx\n\n## Out of Scope\n"),
    ("DOC", "validate_spec.py", "docs/daw/specs/spec-FEAT-001.md",
     "# Spec\n\n## Block 1\nThe list should work.\n"),
    ("BUG", "validate_spec.py", "docs/daw/specs/fix-FIX-001.md",
     "# Fix-plan\n\n## Solution\nThe list works.\n"),
    ("BUG", "validate_prd.py", "docs/daw/specs/rca-FIX-001.md",
     "# RCA\n\n## Root Cause\nIt was off by one.\n"),
    ("BUG", "validate_verify.py", "docs/daw/reports/verify-FIX-001.md", "# Verify\n"),
    ("TASK", "validate_verify.py", "docs/daw/reports/verify-FEAT-001.md", "# Verify\n"),
    ("TASK", "validate_threat.py", "docs/daw/security/threat-FEAT-001.md", "# Threats\n"),
]


@pytest.mark.parametrize("type_, script, rel, text", DOCUMENTS)
def test_a_validator_judges_a_type_by_the_rules_of_its_tier(tmp_path, type_, script, rel, text):
    path = tmp_path / rel
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    def table(tier):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), rel, "--check",
                            "--tier", tier], capture_output=True, text=True, cwd=str(tmp_path))
        assert r.returncode in (0, 2), r.stderr
        return r.stdout
    other = "FEATURE" if TYPES[type_][0] == "FIX" else "FIX"
    assert table(type_) == table(TYPES[type_][0])
    if script != "validate_threat.py":
        assert table(type_) != table(other), "the two sets of rules cannot be told apart here"


def test_the_tiers_are_known_with_no_graph_to_read(tmp_path, monkeypatch):
    """A validator whose install has no graph still takes every tier and type."""
    daw_receipt = importlib.import_module("daw_receipt")
    monkeypatch.setattr(daw_receipt, "__file__", str(tmp_path / "scripts" / "daw_receipt.py"))
    assert set(daw_receipt._tiers()) == set(TYPES) | {"DISCOVERY", "FEATURE", "FIX", "QUICK-FIX"}


@pytest.mark.parametrize("type_, same, other", [("FEAT", "FEATURE", "FIX"),
                                                ("TASK", "FEATURE", "FIX"),
                                                ("BUG", "FIX", "FEATURE")])
def test_the_change_of_a_type_is_judged_by_the_rules_of_its_tier(tmp_path, type_, same, other):
    """FEATURE's asks the change for an NFR and for its Out of Scope; FIX's does not."""
    change = "openspec/changes/feat-001-it"
    for rel, text in (("proposal.md", "# It\n\n## Why\nIt is slow.\n"),
                      ("specs/list/spec.md", "## ADDED Requirements\n\n### Requirement: FR-01 It\n"
                       "THE system SHALL list.\n\n#### Scenario: AC-01 A list\n- **WHEN** asked\n"
                       "- **THEN** THE system SHALL list\n")):
        path = tmp_path / change / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    def table(tier):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate_prd.py"), change,
                            "--check", "--tier", tier], capture_output=True, text=True,
                           cwd=str(tmp_path))
        assert r.returncode in (0, 2), r.stderr
        return r.stdout
    assert table(type_) == table(same) != table(other)


def test_a_bug_may_alter_what_is_described_with_a_change(tmp_path):
    """As a FIX may, and a QUICK-FIX may not (#211)."""
    specs = _module("daw_specs")
    change = "openspec/changes/fix-007-it"
    (tmp_path / change).mkdir(parents=True)
    (tmp_path / change / "proposal.md").write_text("# It\n", encoding="utf-8")

    def described(tier):
        try:
            return specs.described(str(tmp_path), "FIX-007", tier, "# RCA\n")
        except specs.SpecsRefused as why:
            return str(why)
    assert described("FIX") == described("BUG") == (None, change)
    assert "is a QUICK-FIX" in described("QUICK-FIX")


@pytest.mark.parametrize("type_", sorted(TYPES))
def test_a_type_owes_the_document_of_its_tier(type_):
    specs = _module("daw_specs")
    rules = TYPES[type_][0]
    assert specs.approved_document("X-1", type_) == specs.approved_document("X-1", rules)
    assert specs.is_fix(type_) is specs.is_fix(rules) is (rules == "FIX")


@pytest.mark.parametrize("type_, blocks", [("FEAT", True), ("DOC", True), ("TASK", True),
                                           ("BUG", False)])
def test_the_blocks_of_a_spec_run_for_every_type_that_writes_one(monkeypatch, type_, blocks):
    daw_blocks = importlib.import_module("daw_blocks")
    monkeypatch.setattr(daw_blocks.daw_run, "_state", lambda wt, ticket: {"tier": type_})
    monkeypatch.setattr(daw_blocks, "limit", lambda wt: 1)
    why = daw_blocks.plan("nowhere", "X-1")[1]
    assert ("has blocks" not in why) is blocks, why


def test_the_status_line_names_the_change_of_a_type_and_not_of_a_bug(tmp_path):
    for ticket in ("FEAT-007", "FIX-007"):
        (tmp_path / "openspec/changes" / (ticket.lower() + "-it")).mkdir(parents=True)
    what = {t: helper.define_artifact(str(tmp_path), {"ticket": i, "tier": t, "what": "openspec"})
            for t, i in (("FEAT", "FEAT-007"), ("BUG", "FIX-007"))}
    assert what == {"FEAT": "openspec/changes/feat-007-it/", "BUG": None}


@pytest.mark.parametrize("type_", sorted(TYPES))
def test_a_type_leaves_classify_with_specs(tmp_path, type_):
    before = state("CLASSIFY", tier=None, ticket="FEAT-007", history=HIST[:1])
    after = dict(in_define(type_), specs=None)
    why = vt.specs_missing(str(tmp_path), before, after,
                           str(tmp_path / "daw/tickets/FEAT-007/state.json"))
    assert why and type_ in why


def test_the_define_gate_names_the_command_with_the_type(tmp_path):
    why = vt._prd_receipt_missing(str(tmp_path), {"ticket": "DOC-007", "tier": "DOC",
                                                  "what": "openspec", "specs": "daw"})
    assert "no OpenSpec change" in why and "--tier DOC`" in why, why


# ── `daw new`, the record, `/daw-explore` and `daw report` ───────────────────

def test_daw_new_gives_each_type_its_prefix(tmp_path, monkeypatch):
    N = _load("test_daw_new", "born")
    (tmp_path / "home").mkdir()
    _load("test_daw_verify", "born")._set_env(tmp_path / "home", monkeypatch)
    origin = N.make_origin(tmp_path)
    repo = N.clone(tmp_path, origin, "project")
    born = [("--type", "FEAT", "FEAT-001"), ("--type", "BUG", "FIX-001"),
            ("--tier", "BUG", "FIX-002"), ("--type", "DOC", "DOC-001"),
            ("--type", "TASK", "TASK-001"), ("--type", "FEAT", "FEAT-002")]
    tickets = importlib.import_module("daw_tickets")
    for flag, tier, ticket in born:
        r = N.daw_new(repo, flag, tier, "--title", "x")
        assert r.returncode == 0 and ticket in r.stdout, r.stdout + r.stderr
        assert tickets.parse(N.record_text(origin, ticket), ticket + ".md")["tier"] == tier
    r = N.daw_new(repo, "--type", "CHORE", "--title", "x")
    assert r.returncode != 0 and "FEAT, BUG, DOC or TASK" in r.stderr, r.stderr
    assert len(N.records(origin)) == len(born)


def test_a_record_refuses_a_type_under_another_prefix():
    tickets = importlib.import_module("daw_tickets")
    for tier, ticket in (("BUG", "FEAT-001"), ("DOC", "TASK-001"), ("TASK", "DOC-001"),
                         ("FEAT", "FIX-001")):
        with pytest.raises(tickets.Invalid):
            tickets._check_id(ticket, tier, "x")


def test_the_schemas_know_the_types_and_the_version():
    check = vt.daw_state.validate_schema
    for type_ in TYPES:
        assert check({"phase": "PLAN", "tier": type_, "graph": "2", "history": []}) == []
        assert type_ in RECORD["properties"]["tier"]["enum"]
    assert check({"phase": "PLAN", "graph": None, "history": []}) == []
    assert check({"phase": "PLAN", "graph": "3", "history": []})
    assert check({"phase": "PLAN", "tier": "CHORE", "history": []})


def test_daw_explore_proposes_the_types():
    explore = importlib.import_module("daw_explore")
    assert set(TYPES) == set(explore.TIERS)


def test_daw_report_counts_the_way_back_of_a_type(tmp_path):
    daw = _script("daw")
    hist = [dict(e, ticket="TASK-007", tier="TASK", graph="2", timestamp=stamp) for e, stamp in (
        (entry("PLAN", "CODE"), "2026-01-01T00:00:00Z"),
        (entry("CODE", "VERIFY"), "2026-01-01T00:01:00Z"),
        (entry("VERIFY", "CODE"), "2026-01-01T00:02:00Z"))]
    (tmp_path / ".daw-state.json").write_text(json.dumps(
        {"phase": "CODE", "history": hist}), encoding="utf-8")
    assert daw.build(str(tmp_path), "TASK-007")["retries"]["backward_edges"] == 1


# ── What the repository checks of its own graphs ─────────────────────────────

def _repo_script(name):
    spec = importlib.util.spec_from_file_location("graph_repo_" + name,
                                                  os.path.join(ROOT, "scripts", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("type_", sorted(TYPES))
def test_the_lint_asks_for_every_type_where_people_read_of_the_tiers(tmp_path, type_):
    lint = _repo_script("lint_method")
    assert set(lint.load_graph(ROOT)["tiers"]) == set(_json(GRAPH)["tiers"]) | set(TYPES)
    (first, one), (second, two) = lint.load_graphs(ROOT)
    assert (first, second) == ("daw/rules/transition-graph.json",
                               "daw/rules/transition-graph-2.json")
    assert (one, two) == (_json(GRAPH), _json(GRAPH_2))
    rules = tmp_path / "daw" / "rules"
    rules.mkdir(parents=True)
    for name in ("classify", "state"):
        with open(os.path.join(RULES, name + ".instructions.md"), encoding="utf-8") as fh:
            text = fh.read()
        (rules / (name + ".instructions.md")).write_text(text, encoding="utf-8")
    lint.check_tiers_documented(str(tmp_path), second, two)
    assert lint.FINDINGS == []
    # A word that only holds the type does not document it.
    (rules / "state.instructions.md").write_text(
        re.sub(r"\b%s\b" % type_, type_ + "S", text), encoding="utf-8")
    lint.check_tiers_documented(str(tmp_path), second, two)
    assert len(lint.FINDINGS) == 1 and type_ in str(lint.FINDINGS[0]), lint.FINDINGS


def test_the_format_of_every_version_is_checked(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(ROOT, str(repo), ignore=shutil.ignore_patterns(
        ".git", "__pycache__", ".dx-*", "tests", "node_modules", "evals", "docs"))
    path = repo / "daw" / "rules" / "transition-graph-2.json"

    def checked():
        r = subprocess.run([sys.executable, str(repo / "scripts" / "check_versions.py"), "--repo",
                            str(repo)], capture_output=True, text=True)
        return r.returncode, r.stdout
    assert checked()[0] == 0, checked()[1]
    graph = _json(GRAPH_2)
    for declared in (None, "2.0"):
        path.write_text(json.dumps(dict(graph, format_version=declared)), encoding="utf-8")
        code, out = checked()
        assert code == 1 and "transition-graph-2.json" in out, out
