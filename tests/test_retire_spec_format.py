"""OpenSpec is the only format for a new ticket's what (#101).

The method version moved from the project's config (`spec-format`) to the
ticket's state (`what`). A ticket that leaves CLASSIFY records
`what: openspec`, and DEFINE accepts only an OpenSpec change for it; a ticket
whose state has no `what` was classified before, and keeps the PRD path, its
rules and its receipts until CLOSEOUT. `spec-format` left the schema: a config
that still has it loads with a warning. `/daw-init` asks nothing.

Every test runs the real scripts on a temporary repository or reads the
installed files: no model runs.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GRAPH_PATH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
VALIDATE_PRD = os.path.join(SCRIPTS, "validate_prd.py")
VALIDATE_SPEC = os.path.join(SCRIPTS, "validate_spec.py")
TICKET = "FEAT-001"
CHANGE = "openspec/changes/feat-001-invoice-export"

sys.path.insert(0, SCRIPTS)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vt = _load("vt_retire", os.path.join(SCRIPTS, "validate-transition.py"))
with open(GRAPH_PATH, encoding="utf-8") as _fh:
    GRAPH = json.load(_fh)
# The change and the spec fixtures #99's tests were written on, reused rather
# than copied: one fixture, so the two suites judge the same documents.
OSD = _load("osd_retire", os.path.join(ROOT, "tests", "test_openspec_define.py"))


def entry(src, dst, action="x", **extra):
    return {"timestamp": "2026-08-06T10:00:00Z", "from": src, "to": dst, "action": action,
            **extra}


def state(phase, ticket=TICKET, what=None, history=None, tier="FEATURE", **extra):
    s = {"phase": phase, "tier": tier, "ticket": ticket, "title": "ticket %s" % ticket,
         "gates": {}, "history": history or []}
    if what is not None:
        s["what"] = what
    s.update(extra)
    return s


def refusal(old, new, **kw):
    try:
        vt.validate(old, new, GRAPH, **kw)
        return None
    except vt.Block as exc:
        return str(exc)


def step(state_path, *args):
    args = list(args)
    if "--ticket" in args and "--title" not in args:
        args += ["--title", "a test ticket"]
    return subprocess.run([sys.executable, TRANSITION, "--state", state_path,
                           "--graph", GRAPH_PATH, *args, "--write"],
                          capture_output=True, text=True, cwd=os.path.dirname(state_path))


def classified(tmp_path):
    """IDLE → CLASSIFY → DEFINE through the sanctioned helper."""
    p = str(tmp_path / ".daw-state.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"phase": "IDLE", "tier": None, "ticket": None, "gates": {},
                   "history": []}, fh)
    r = step(p, "--to", "CLASSIFY", "--tier", "FEATURE", "--ticket", TICKET,
             "--action", "classify")
    assert r.returncode == 0, r.stderr[-400:]
    assert json.load(open(p, encoding="utf-8")).get("what") is None, \
        "the method version is recorded when the ticket LEAVES CLASSIFY, not on the way in"
    (tmp_path / ".daw-work").mkdir(exist_ok=True)
    (tmp_path / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text(
        "Nothing to report: the context file matches the repo.\n", encoding="utf-8")
    r = step(p, "--to", "DEFINE", "--action", "define")
    assert r.returncode == 0, r.stderr[-400:]
    return p


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "proj"
    for sub in ("prd", "specs", "reports"):
        (r / "docs" / "daw" / sub).mkdir(parents=True)
    OSD.write_change(r)
    return r


def write_state(repo, what=None, phase="DEFINE"):
    (repo / ".daw-state.json").write_text(json.dumps(state(phase, what=what)))


def define_gate(repo, what=None):
    s = {"ticket": TICKET, "tier": "FEATURE"}
    if what is not None:
        s["what"] = what
    return vt._prd_receipt_missing(os.path.realpath(str(repo)), s)


def validate_change(repo):
    return subprocess.run([sys.executable, VALIDATE_PRD, str(repo / CHANGE), "--tier", "FEATURE"],
                          capture_output=True, text=True, cwd=str(repo))


def validate_spec(repo, text, tier="FEATURE", name=None):
    path = repo / "docs" / "daw" / "specs" / (name or "spec-%s.md" % TICKET)
    path.write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, VALIDATE_SPEC, str(path), "--tier", tier],
                          capture_output=True, text=True, cwd=str(repo))


def failed(out, rule):
    return [ln for ln in out.stdout.splitlines() if "❌" in ln and rule in ln]


# ── C1: a new FEATURE records `what: openspec` and DEFINE takes only a change ──

def test_c1_leaving_classify_records_what_openspec(tmp_path):
    p = classified(tmp_path)
    d = json.load(open(p, encoding="utf-8"))
    assert d["phase"] == "DEFINE"
    assert d.get("what") == "openspec", d
    assert d["history"][-1].get("what") == "openspec", \
        "the edge carries the method version, so a pause and its resume can restore it"


def test_c1_idle_resets_what_and_a_resume_restores_it(tmp_path):
    p = classified(tmp_path)
    r = step(p, "--to", "IDLE", "--action", "pause: back tomorrow")
    assert r.returncode == 0, r.stderr[-400:]
    assert json.load(open(p, encoding="utf-8")).get("what") is None
    r = step(p, "--to", "DEFINE", "--action", "resume: picking it up")
    assert r.returncode == 0, r.stderr[-400:]
    assert json.load(open(p, encoding="utf-8")).get("what") == "openspec", \
        "a paused ticket came back on the legacy path"


def test_c1_the_hook_refuses_what_removed_or_changed_mid_ticket():
    hist = [entry("IDLE", "CLASSIFY", ticket=TICKET), entry("CLASSIFY", "DEFINE", ticket=TICKET)]
    old = state("DEFINE", what="openspec", history=hist)
    for bad in (None, "daw"):
        new = json.loads(json.dumps(old))
        new["what"] = bad
        if bad is None:
            del new["what"]
        why = refusal(old, new)
        assert why and "what" in why, (bad, why)


def test_c1_the_hook_refuses_what_set_outside_classify():
    hist = [entry("IDLE", "CLASSIFY", ticket=TICKET), entry("CLASSIFY", "DEFINE", ticket=TICKET)]
    old = state("DEFINE", history=hist)
    new = state("DEFINE", what="openspec", history=hist)
    why = refusal(old, new)
    assert why and "what" in why, why


def test_c1_the_hook_lets_what_be_recorded_on_the_edge_out_of_classify():
    hist = [entry("IDLE", "CLASSIFY", ticket=TICKET)]
    old = state("CLASSIFY", history=hist)
    new = state("DEFINE", what="openspec",
                history=hist + [entry("CLASSIFY", "DEFINE", ticket=TICKET)])
    assert "`what`" not in (refusal(old, new) or ""), refusal(old, new)


def test_c1_the_hook_refuses_what_at_idle():
    new = {"phase": "IDLE", "tier": None, "ticket": None, "gates": {}, "history": [],
           "what": "openspec"}
    why = refusal(dict(new, what=None), new)
    assert why and "what" in why, why


def test_c1_the_define_gate_opens_on_the_change_and_ignores_a_prd_beside_it(repo):
    write_state(repo, what="openspec")
    out = validate_change(repo)
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr
    (repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text("# PRD\n")
    assert define_gate(repo, what="openspec") is None, \
        "a PRD on disk still wins over the change for a ticket with what: openspec"


def test_c1_the_define_gate_refuses_a_prd_and_asks_for_the_change(repo, tmp_path):
    r = tmp_path / "prdonly"
    (r / "docs" / "daw" / "prd").mkdir(parents=True)
    (r / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text("# PRD\n")
    why = define_gate(r, what="openspec")
    assert why and "OpenSpec change" in why and "daw-create-prd" in why, why


def test_c1_the_spec_of_a_new_feature_is_held_to_the_openspec_bridge(repo):
    write_state(repo, what="openspec", phase="PLAN")
    out = validate_spec(repo, OSD.SPEC_FEAT)
    assert failed(out, "F-SPEC-OS-01"), out.stdout[-2000:] + out.stderr
    out = validate_spec(repo, OSD.linked(OSD.SPEC_FEAT))
    assert not failed(out, "F-SPEC-OS-01"), out.stdout[-2000:]
    assert "✅ F-SPEC-OS-01" in out.stdout, out.stdout[-2000:]


def test_c1_an_unreadable_state_is_never_read_as_the_legacy_path(repo):
    (repo / ".daw-state.json").write_text("{not json")
    out = validate_spec(repo, OSD.linked(OSD.SPEC_FEAT))
    assert out.returncode != 0
    rows = failed(out, "F-SPEC-OS")
    assert rows and ".daw-state.json" in rows[0], out.stdout[-2000:] + out.stderr
