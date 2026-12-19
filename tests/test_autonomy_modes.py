"""#161: the two modes say what they are, `step-by-step` and `autopilot`.

A ticket stores the English name of its mode; the names before #161
(`assisted`, `minimal`) are read for good, in any state, history or journal,
and never rewritten. One translator, `daw_state.autonomy_mode`, says what a
stored value means, and every reader asks it.

Every test runs the real scripts in a temporary repository: no model, no
network.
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
GATE = os.path.join(SCRIPTS, "hook-gate.py")
GRAPH_PATH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
with open(GRAPH_PATH, encoding="utf-8") as _fh:
    GRAPH = json.load(_fh)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import daw_state  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vt = _load("vt_autonomy_modes", "daw/scripts/validate-transition.py")
MODES = ("step-by-step", "autopilot")


# ── helpers: a legacy-file repository the hooks judge, as tests/test_validate_transition.py does

def _repo(tmp_path, autonomy=None, phase="IDLE", **fields):
    d = tmp_path
    (d / ".daw-sessions").mkdir(exist_ok=True)
    state = {"phase": phase, "tier": None, "ticket": None, "autonomy": autonomy,
             "gates": {}, "history": []}
    state.update(fields)
    if autonomy is None and fields.get("_drop_autonomy"):
        del state["autonomy"]
    state.pop("_drop_autonomy", None)
    (d / ".daw-state.json").write_text(json.dumps(state), encoding="utf-8")
    return str(d)


def _state(repo):
    with open(os.path.join(repo, ".daw-state.json"), encoding="utf-8") as fh:
        return json.load(fh)


def _turn(repo):
    """The user speaks: the turn hook moves the counter and stamps the seals."""
    subprocess.run([sys.executable, GATE, "--mode", "turn",
                    "--state", os.path.join(repo, ".daw-state.json"),
                    "--graph", GRAPH_PATH, "--repo", repo],
                   input="{}", capture_output=True, text=True)


def _transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--state",
                           os.path.join(repo, ".daw-state.json"), "--graph", GRAPH_PATH,
                           *args], capture_output=True, text=True, cwd=repo)


def _arrow(repo, *args):
    """One arrow through the sanctioned path, with the one-arrow-per-turn guard
    asked before it lands. The refusal's text, or None when it landed."""
    args = list(args)
    if "--ticket" in args and "--title" not in args:
        args += ["--title", "a test ticket"]
    r = _transition(repo, *args)
    assert r.returncode == 0, r.stderr[-500:]
    old = _state(repo)
    new = json.loads(r.stdout)
    reason = vt.second_arrow_in_one_turn(repo, old, new)
    if reason is None:
        with open(os.path.join(repo, ".daw-state.json"), "w", encoding="utf-8") as fh:
            fh.write(r.stdout)
        vt._record_arrow(repo)
    return reason


def _bash(repo, command):
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, GATE, "--mode", "commit",
                           "--state", os.path.join(repo, ".daw-state.json"),
                           "--graph", GRAPH_PATH, "--repo", repo],
                          input=event, capture_output=True, text=True)


def _in_define(tmp_path, autonomy, **extra):
    return _repo(tmp_path, autonomy=autonomy, phase="DEFINE", tier="FEATURE", ticket="F-1",
                 title="a test ticket",
                 history=[{"from": "IDLE", "to": "CLASSIFY", "action": "c",
                           "tier": "FEATURE", "ticket": "F-1"}], **extra)


def _goback(tmp_path, autonomy):
    """PLAN→DEFINE, a backward edge, judged with a turn signal and no reason on disk."""
    repo = _repo(tmp_path)
    _turn(repo)
    hist = [{"from": "IDLE", "to": "CLASSIFY", "action": "c", "ticket": "F-1"},
            {"from": "CLASSIFY", "to": "DEFINE", "action": "d", "ticket": "F-1"},
            {"from": "DEFINE", "to": "PLAN", "action": "p", "ticket": "F-1"}]
    old = {"phase": "PLAN", "tier": "FEATURE", "ticket": "F-1", "autonomy": autonomy,
           "gates": {"define": True}, "history": hist}
    new = dict(old, phase="DEFINE", gates={},
               history=hist + [{"from": "PLAN", "to": "DEFINE", "action": "back", "ticket": "F-1"}])
    return vt.goback_gate(repo, old, new, GRAPH)


# ── C1: a new ticket in each mode stores its new name, under today's gates ──

@pytest.mark.parametrize("mode", MODES)
def test_c1_a_new_ticket_stores_the_new_name_when_it_leaves_classify(tmp_path, mode):
    repo = _repo(tmp_path)
    _turn(repo)
    assert _arrow(repo, "--to", "CLASSIFY", "--tier", "FEATURE", "--ticket", "F-1",
                  "--autonomy", mode, "--action", "classify") is None
    assert _state(repo)["autonomy"] == mode
    _turn(repo)
    assert _arrow(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", "F-1",
                  "--action", "define") is None
    state = _state(repo)
    assert state["phase"] == "DEFINE" and state["autonomy"] == mode, state
    assert daw_state.autonomy_mode(state["autonomy"]) == mode


def test_c1_step_by_step_refuses_a_second_arrow_in_one_turn_and_autopilot_does_not(tmp_path):
    for mode, refused in (("step-by-step", True), ("autopilot", False)):
        (tmp_path / mode).mkdir()
        repo = _repo(tmp_path / mode)
        _turn(repo)
        assert _arrow(repo, "--to", "CLASSIFY", "--tier", "FEATURE", "--ticket", "F-1",
                      "--autonomy", mode, "--action", "classify") is None
        reason = _arrow(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", "F-1",
                        "--action", "define")
        if refused:
            assert reason and "already landed in this turn" in reason, reason
            assert "`step-by-step`" in reason and "autonomy: autopilot" in reason, reason
        else:
            assert reason is None, "autopilot got caught by the one-arrow rule: %r" % reason


@pytest.mark.parametrize("mode, code", [("step-by-step", 2), ("autopilot", 0)])
def test_c1_the_commit_gate_holds_under_step_by_step_and_not_under_autopilot(tmp_path, mode, code):
    repo = _in_define(tmp_path, mode)
    r = _bash(repo, 'git commit -m "x"')
    assert r.returncode == code, r.stdout + r.stderr
    if code:
        assert "DAW (step-by-step)" in r.stdout + r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("mode", MODES)
def test_c1_the_merge_is_held_in_both_modes(tmp_path, mode):
    repo = _in_define(tmp_path, mode)
    r = _bash(repo, "gh pr merge 7 --squash")
    assert r.returncode == 2, "%s exempted a merge: %s" % (mode, r.stdout + r.stderr)


def test_c1_an_unreasoned_backward_edge_is_refused_under_step_by_step_only(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    why = _goback(tmp_path / "a", "step-by-step")
    assert why and "under `step-by-step`" in why, why
    assert _goback(tmp_path / "b", "autopilot") is None
