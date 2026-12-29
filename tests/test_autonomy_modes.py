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


def _translator():
    """daw_state's translator, asserted present: a tree without it has no
    single place that says what a stored mode means."""
    assert hasattr(daw_state, "autonomy_mode") and hasattr(daw_state, "is_autopilot"), \
        "daw_state has no autonomy_mode/is_autopilot: no one translator for the modes"
    return daw_state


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
    assert _translator().autonomy_mode(state["autonomy"]) == mode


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



# What `autopilot` still asks is said in five places, and the gate is the one
# that decides it: `goback_gate` holds no backward edge under `autopilot`, so
# no copy may list going back among what it asks (#161's review found four
# that did, against the gate and `state.instructions.md` § Going back).
STILL_ASKS = [
    ("daw/rules/classify.instructions.md", "Autopilot still asks:", "Stack:"),
    ("daw/rules/classify.instructions.md", "**Say what `autopilot` still asks", "**Shown in their language"),
    ("daw/orchestrator.md", "The CLASSIFY box says it where `autopilot` is chosen", "**Every transition"),
    ("docs/METHOD.md", "The box where `autopilot` is chosen says", "Every transition"),
    ("skills/daw-help/SKILL.md", "What `autopilot` still asks", "The modes are shown"),
    ("daw/rules/state.instructions.md", "**Three things stop the pipeline in `autopilot`", "Every transition"),
]
ASKED = ("a decision nobody wrote down", "leaves the repository")


def _between(rel, start, end):
    text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
    assert start in text, "%s lost its list (%r)" % (rel, start)
    body = text[text.index(start):]
    assert end in body, "%s: %r is not followed by %r" % (rel, start, end)
    return " ".join(body[:body.index(end)].replace("│", " ").split())


@pytest.mark.parametrize("rel,start,end", STILL_ASKS)
def test_c1_what_autopilot_still_asks_matches_the_gate(tmp_path, rel, start, end):
    said = _between(rel, start, end).lower()
    for item in ASKED:
        assert item in said, "%s does not say autopilot still asks %r: %s" % (rel, item, said)
    assert "limit reached" in said or "ceiling" in said, "%s leaves out the limit: %s" % (rel, said)
    assert _goback(tmp_path, "autopilot") is None, "the gate now holds going back: say so here"
    assert "going back" not in said.replace("§ going back", ""), (
        "%s lists going back among what autopilot asks, and goback_gate holds no backward edge "
        "under autopilot: %s" % (rel, said))


def test_c1_state_rules_say_autopilot_announces_a_backward_edge_and_takes_it():
    said = _between("daw/rules/state.instructions.md", "### Going back", "**The lane is enforced")
    assert "Under `autopilot` the pause goes away" in said, said

# ── C2: a ticket under way with `minimal` goes on and closes as autopilot ───

DAW = os.path.join(SCRIPTS, "daw.py")
DISC = "DISC-001"
DISC_BRANCH = "discovery/DISC-001-market-research"


def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def gitenv(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("DAW_BRANCH", raising=False)
    return home


def _ticket_repo(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "tests"))
    from registry_seed import seed
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "project"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    (repo / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "fetch", "-q", "origin")
    seed(repo, DISC)
    return repo


def _walk(repo, *args):
    r = subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH_PATH, *args, "--write"],
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
    return r


def _walk_into_discovery(tmp_path, repo, *args):
    """CLASSIFY → DISCOVERY as a ticket opened before #160 took it: no new
    ticket enters DISCOVERY any more, one already open goes on (#175)."""
    from legacy_discovery import legacy_transition
    r = legacy_transition(tmp_path, repo, "--to", "DISCOVERY", "--tier", "DISCOVERY",
                          "--ticket", DISC, "--title", "the research",
                          "--branch-name", "market-research", *args, "--write")
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
    return r


def _folder(repo):
    return repo / "daw" / "tickets" / DISC


def _lines(path):
    with open(path, "rb") as fh:
        return fh.read().splitlines(keepends=True)


def _open_with_minimal(tmp_path, repo):
    """A ticket classified before #161 chose `minimal`: its CLASSIFY state
    carries the old name, and every record after it was written with it."""
    _walk(repo, "--to", "CLASSIFY", "--action", "classify: the research")
    classify = repo / ".daw-sessions" / "classify.json"
    state = json.loads(classify.read_text(encoding="utf-8"))
    state["autonomy"] = "minimal"
    classify.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % DISC)).write_text("Nothing to report.\n")
    _walk_into_discovery(tmp_path, repo, "--action", "classified: a discovery")


def _commit_gate(repo, command='git commit -m "x"'):
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, GATE, "--mode", "commit", "--graph", GRAPH_PATH,
                           "--repo", str(repo)], input=event, capture_output=True, text=True,
                          cwd=str(repo))


def test_c2_a_ticket_under_way_with_minimal_goes_on_and_closes_as_autopilot(tmp_path, gitenv):
    repo = _ticket_repo(tmp_path)
    _open_with_minimal(tmp_path, repo)
    state = json.loads((_folder(repo) / "state.json").read_text(encoding="utf-8"))
    assert state["autonomy"] == "minimal", state
    assert _translator().autonomy_mode(state["autonomy"]) == "autopilot"
    journal_before = _lines(_folder(repo) / "journal.jsonl")
    history_before = _lines(_folder(repo) / "history.md")
    assert any(b"\xc2\xb7 minimal" in ln for ln in history_before), history_before

    # It behaves as autopilot: a commit does not wait for a person.
    r = _commit_gate(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    # …and a merge still does.
    assert _commit_gate(repo, "gh pr merge 7 --squash").returncode == 2

    _walk(repo, "--claim", "commit")
    _walk(repo, "--claim", "pr")
    state = json.loads((_folder(repo) / "state.json").read_text(encoding="utf-8"))
    assert state["autonomy"] == "minimal", "the ticket's value was rewritten: %r" % state
    # The earlier records, byte for byte, and `daw verify` on the branch.
    assert _lines(_folder(repo) / "journal.jsonl")[:len(journal_before)] == journal_before
    assert _lines(_folder(repo) / "history.md")[:len(history_before)] == history_before
    _git(repo, "checkout", "-q", "--detach")
    v = subprocess.run([sys.executable, DAW, "verify", "--repo", str(repo),
                        "--branch", DISC_BRANCH], capture_output=True, text=True,
                       cwd=str(repo), timeout=300)
    assert v.returncode == 0, v.stdout[-3000:] + v.stderr[-2000:]
    _git(repo, "checkout", "-q", DISC_BRANCH)

    # It closes: the last edge is stamped with the name the ticket kept.
    _walk(repo, "--to", "IDLE", "--action", "done: the discovery closed")
    journal = _lines(_folder(repo) / "journal.jsonl")
    assert journal[:len(journal_before)] == journal_before
    closing = [json.loads(ln) for ln in journal
               if b'"to": "IDLE"' in ln or b'"to":"IDLE"' in ln]
    assert closing and closing[-1].get("autonomy") == "minimal", closing
    history = _lines(_folder(repo) / "history.md")
    assert history[:len(history_before)] == history_before
    assert history[-1].rstrip().endswith(b"\xc2\xb7 minimal"), history[-1]


# ── C3: the old names are taken and stored new; an unknown one is refused ───

@pytest.mark.parametrize("old, new", [("minimal", "autopilot"), ("assisted", "step-by-step")])
def test_c3_an_old_name_stores_the_new_one_and_says_so(tmp_path, old, new):
    repo = _repo(tmp_path)
    r = _transition(repo, "--to", "CLASSIFY", "--tier", "FEATURE", "--ticket", "F-1",
                    "--title", "a test ticket", "--autonomy", old, "--action", "classify")
    assert r.returncode == 0, r.stderr[-500:]
    assert json.loads(r.stdout)["autonomy"] == new, r.stdout
    said = 'autonomy: "%s" is now "%s" (stored as %s)' % (old, new, new)
    assert said in r.stderr, r.stderr[-800:]


@pytest.mark.parametrize("mode", MODES)
def test_c3_a_new_name_is_stored_as_it_is_with_no_notice(tmp_path, mode):
    repo = _repo(tmp_path)
    r = _transition(repo, "--to", "CLASSIFY", "--tier", "FEATURE", "--ticket", "F-1",
                    "--title", "a test ticket", "--autonomy", mode, "--action", "classify")
    assert r.returncode == 0, r.stderr[-500:]
    assert json.loads(r.stdout)["autonomy"] == mode
    assert "is now" not in r.stderr


def test_c3_an_unknown_name_is_refused_naming_the_two_modes(tmp_path):
    repo = _repo(tmp_path)
    r = _transition(repo, "--to", "CLASSIFY", "--tier", "FEATURE", "--ticket", "F-1",
                    "--title", "a test ticket", "--autonomy", "banana", "--action", "classify")
    assert r.returncode != 0
    assert '"step-by-step"' in r.stderr and '"autopilot"' in r.stderr, r.stderr
    assert "assisted" not in r.stderr and "minimal" not in r.stderr, r.stderr
    assert _state(repo)["phase"] == "IDLE"


def test_c3_a_state_written_with_an_unknown_name_is_refused_naming_the_two(tmp_path):
    old = {"phase": "IDLE", "tier": None, "ticket": None, "autonomy": None,
           "gates": {}, "history": []}
    new = dict(old, phase="CLASSIFY", tier="FEATURE", ticket="F-1", title="t",
               autonomy="banana",
               history=[{"timestamp": "2026-08-06T10:00:00Z", "from": "IDLE", "to": "CLASSIFY",
                         "action": "c", "ticket": "F-1"}])
    with pytest.raises(vt.Block) as exc:
        vt._check_autonomy(old, new, new["history"])
    assert '"step-by-step"' in str(exc.value) and '"autopilot"' in str(exc.value), exc.value
    for name in MODES + ("assisted", "minimal"):
        vt._check_autonomy(old, dict(new, autonomy=name), new["history"])


# ── C4: no value reads as step-by-step ──────────────────────────────────────

def test_c4_the_translator_reads_null_as_step_by_step_and_unknown_as_none():
    assert _translator().autonomy_mode(None) == "step-by-step"
    assert _translator().autonomy_mode("step-by-step") == "step-by-step"
    assert _translator().autonomy_mode("autopilot") == "autopilot"
    assert _translator().autonomy_mode("assisted") == "step-by-step"
    assert _translator().autonomy_mode("minimal") == "autopilot"
    for unknown in ("banana", "", "Autopilot", "paso a paso", 1, ["minimal"], {"a": 1}):
        assert _translator().autonomy_mode(unknown) is None, unknown
        assert _translator().is_autopilot(unknown) is False, unknown
    assert _translator().is_autopilot(None) is False


@pytest.mark.parametrize("drop", [True, False], ids=["absent", "null"])
def test_c4_a_state_without_a_mode_holds_the_commit_and_the_second_arrow(tmp_path, drop):
    repo = _in_define(tmp_path, None, _drop_autonomy=drop)
    assert ("autonomy" in _state(repo)) is not drop
    r = _bash(repo, 'git commit -m "x"')
    assert r.returncode == 2, r.stdout + r.stderr
    assert "DAW (step-by-step)" in r.stdout + r.stderr
    old = _state(repo)
    new = dict(old, phase="PLAN")
    _turn(repo)
    vt._record_arrow(repo)
    reason = vt.second_arrow_in_one_turn(repo, old, new)
    assert reason and "`step-by-step`" in reason, reason


def test_c4_the_status_line_shows_the_mode_of_what_is_stored(tmp_path):
    tr = _load("transition_autonomy_modes", "daw/scripts/transition.py")
    for stored, shown in ((None, "step-by-step"), ("minimal", "autopilot"),
                          ("assisted", "step-by-step"), ("autopilot", "autopilot")):
        box = tr._status_box({"phase": "DEFINE", "tier": "FEATURE", "autonomy": stored,
                              "gates": {}, "history": []}, vt, GRAPH, None)
        assert "autonomy %s " % shown in box, (stored, box)


# ── C5: an edge nobody attended is still told apart, old name or new ────────

def test_c5_the_history_marker_names_an_unattended_edge_by_its_stamp():
    assert vt._mode_of({"from": "A", "to": "B", "autonomy": "autopilot"}) == "autopilot"
    assert vt._mode_of({"from": "A", "to": "B", "autonomy": "minimal"}) == "minimal"
    assert vt._mode_of({"from": "A", "to": "B"}) == "attended"
    for odd in ("step-by-step", "assisted", "banana", None, 7):
        assert vt._mode_of({"from": "A", "to": "B", "autonomy": odd}) == "attended", odd


@pytest.mark.parametrize("mode, stamp", [("step-by-step", None), ("autopilot", "autopilot")])
def test_c5_an_edge_is_stamped_only_when_nobody_was_asked(tmp_path, mode, stamp):
    repo = _repo(tmp_path)
    _arrow(repo, "--to", "CLASSIFY", "--tier", "FEATURE", "--ticket", "F-1",
           "--autonomy", mode, "--action", "classify")
    _turn(repo)
    _arrow(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", "F-1", "--action", "define")
    for entry in _state(repo)["history"]:
        assert entry.get("autonomy") == stamp, entry


def test_c5_history_md_marks_autopilot_edges_and_attended_ones(tmp_path, gitenv):
    repo = _ticket_repo(tmp_path)
    _walk(repo, "--to", "CLASSIFY", "--action", "classify: the research")
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % DISC)).write_text("Nothing to report.\n")
    _walk_into_discovery(tmp_path, repo, "--autonomy", "autopilot",
                         "--action", "classified: a discovery")
    lines = [ln for ln in (_folder(repo) / "history.md").read_text(encoding="utf-8").splitlines()
             if ln.startswith("- ")]
    assert lines[0].endswith(" · attended"), lines
    assert lines[-1].endswith(" · autopilot"), lines


# ── C6: the old names are found only where old values are read ─────────────

import re  # noqa: E402

SCANNED = ("daw", "skills", "adapters", "agents", "docs", "evals", "README.md")
# The old names as MODES: backticked or quoted, after `autonomy:` or after
# `--autonomy`. `AI-assisted` (the disclosure label) and the English word
# "minimal" are not modes.
OLD_AS_MODE = re.compile(
    r"(?<![\w-])(?:`(?:assisted|minimal)`"
    r"|\"(?:assisted|minimal)\"|'(?:assisted|minimal)'"
    r"|autonomy[\"'`]?\s*[:=]\s*[\"'`]?(?:assisted|minimal)\b"
    r"|--autonomy[\s=]+[\"']?(?:assisted|minimal)\b)")
# Where old values are read: the translator's legacy map and the schema's enum.
ALLOWED = {
    ("daw/scripts/daw_state.py", 'LEGACY_MODES = {"assisted": STEP_BY_STEP, "minimal": AUTOPILOT}'),
    ("daw/state.schema.json",
     '"enum": ["step-by-step", "autopilot", "assisted", "minimal", null]},'),
}


def _scanned_files():
    for top in SCANNED:
        path = os.path.join(ROOT, top)
        if os.path.isfile(path):
            yield top
            continue
        for d, dirs, files in os.walk(path):
            dirs[:] = [x for x in dirs if x not in ("__pycache__", "node_modules")]
            for f in files:
                yield os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/")


def test_c6_the_old_names_are_read_only_where_old_values_are_read():
    found = []
    for rel in _scanned_files():
        try:
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                text = fh.read()
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if OLD_AS_MODE.search(line) and (rel, line.strip()) not in ALLOWED:
                found.append("%s:%d: %s" % (rel, n, line.strip()[:160]))
    assert not found, "the old names, outside where old values are read:\n" + "\n".join(found)


def test_c6_the_scan_sees_what_it_looks_for_and_not_the_label():
    for hit in ("under `minimal`", 'autonomy: "assisted"', "--autonomy minimal",
                "autonomy: minimal", "'assisted'"):
        assert OLD_AS_MODE.search(hit), hit
    for miss in ("AI-assisted: yes", "`AI-assisted`", "a minimal one", "minimal changes",
                 "`autopilot`", "step-by-step"):
        assert not OLD_AS_MODE.search(miss), miss


def test_c6_the_eval_scenario_carries_the_new_name():
    scenarios = os.listdir(os.path.join(ROOT, "evals", "scenarios"))
    assert "autopilot-stops-at-a-hole-nobody-decided.yaml" in scenarios
    assert "minimal-stops-at-a-hole-nobody-decided.yaml" not in scenarios


# ── C7: each rule has its fault in the mutation list, and the suite kills it ─

@pytest.mark.parametrize("old, mode", [("assisted", "step-by-step"), ("minimal", "autopilot")])
def test_c7_an_old_name_is_gated_as_its_mode(tmp_path, old, mode):
    """A ticket under way that kept its old name gets its mode's gates: the
    commit, the second arrow of a turn and an unreasoned backward edge."""
    (tmp_path / "c").mkdir()
    (tmp_path / "a").mkdir()
    (tmp_path / "g").mkdir()
    held = mode == "step-by-step"
    r = _bash(_in_define(tmp_path / "c", old), 'git commit -m "x"')
    assert (r.returncode == 2) is held, r.stdout + r.stderr
    repo = _in_define(tmp_path / "a", old)
    _turn(repo)
    vt._record_arrow(repo)
    old_state = _state(repo)
    reason = vt.second_arrow_in_one_turn(repo, old_state, dict(old_state, phase="PLAN"))
    assert (reason is not None) is held, reason
    assert (_goback(tmp_path / "g", old) is not None) is held


# Each fault is an entry of `scripts/mutate.py`; beside it, the tests of this
# file that it breaks. The test applies each to a copy of `daw/` and requires
# those tests to go red there: the suite provably kills it, offline, with no
# model, and the mutation run in CI says the same of the whole suite.
FAULTS = {
    "the translator reads the old name of autopilot as step-by-step": "c4_the_translator",
    "the translator reads an unknown mode as autopilot": "c4_the_translator",
    "the translator reads no mode as autopilot": "c4_the_translator",
    "the commit gate compares the mode's text, so a ticket that kept the old name waits":
        "c7_an_old_name",
    "the one-arrow guard compares the mode's text, so the old name of autopilot waits":
        "c7_an_old_name",
    "a backward edge under autopilot waits for its reason like step-by-step": "backward_edge",
    "--autonomy stores the old name it was given": "c3_an_old_name",
    "the validator refuses a ticket under way that kept an old name": "c3_a_state",
    "history.md marks every edge attended": "c5_the_history_marker",
    "an edge of a ticket that kept the old name is stamped with the new one":
        "c2_a_ticket_under_way",
    "naming the mode a legacy ticket has again rewrites its stored name":
        "c3_the_same_mode_named_again",
}
# The rules of #161, and the faults that break each.
RULES = {
    "translator old→new": "the translator reads the old name of autopilot as step-by-step",
    "unknown refused": "the translator reads an unknown mode as autopilot",
    "null→step-by-step": "the translator reads no mode as autopilot",
    "commit-gate exemption by mode":
        "the commit gate compares the mode's text, so a ticket that kept the old name waits",
    "arrow exemption by mode":
        "the one-arrow guard compares the mode's text, so the old name of autopilot waits",
    "backward-edge exemption by mode":
        "a backward edge under autopilot waits for its reason like step-by-step",
    "--autonomy legacy mapping": "--autonomy stores the old name it was given",
    "old names stay valid": "the validator refuses a ticket under way that kept an old name",
    "history marker": "history.md marks every edge attended",
    "history stamp kept":
        "an edge of a ticket that kept the old name is stamped with the new one",
}


def _mutations():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        import mutate
    finally:
        sys.path.pop(0)
    return dict(mutate.MUTATIONS)


def test_c7_every_rule_has_a_named_fault_in_the_mutation_list():
    listed = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"),
                             "--list"], capture_output=True, text=True).stdout
    labels = set(re.findall(r"^ *[0-9]+\. (.*)$", listed, re.M))
    assert set(RULES.values()) <= set(FAULTS)
    missing = [label for label in FAULTS if label not in labels]
    assert not missing, "no fault in mutate.py --list for: %s" % missing
    known = _mutations()
    for label in FAULTS:
        assert known[label].probe[1].startswith("daw/scripts/"), (label, known[label].probe)


@pytest.mark.parametrize("label", sorted(FAULTS))
def test_c7_each_fault_is_caught(tmp_path, label):
    import shutil
    copy = tmp_path / "copy"
    shutil.copytree(os.path.join(ROOT, "daw"), copy / "daw",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "tests").mkdir()
    for name in ("test_autonomy_modes.py", "registry_seed.py"):
        shutil.copy(os.path.join(ROOT, "tests", name), copy / "tests" / name)
    known = _mutations()
    assert label in known, "no fault in mutate.py for: %s" % label
    fault = known[label]
    assert fault(str(copy)) is None, "the fault no longer applies"
    # The pytest this run imported, wherever it was installed: a sandbox that
    # puts it on its own path gives the interpreter no `pytest` module.
    where = os.path.dirname(os.path.dirname(os.path.abspath(pytest.__file__)))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(
        [where] + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]))
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                        "-k", FAULTS[label], str(copy / "tests" / "test_autonomy_modes.py")],
                       capture_output=True, text=True, cwd=str(copy), timeout=600, env=env)
    assert r.returncode == 1, "the fault survived %s:\n%s" % (FAULTS[label], r.stdout[-1500:])
    assert " passed" in r.stdout or " failed" in r.stdout, r.stdout[-1500:]


# ── review of #170: naming the same mode again on a legacy ticket is no change

tr = _load("tr_autonomy_modes", "daw/scripts/transition.py")


def _plan_edge(stored, given):
    old = {"phase": "DEFINE", "tier": "FEATURE", "ticket": "F-1", "title": "t",
           "autonomy": stored, "gates": {"define": True},
           "history": [{"from": "IDLE", "to": "CLASSIFY", "action": "c", "ticket": "F-1"},
                       {"from": "CLASSIFY", "to": "DEFINE", "action": "d", "ticket": "F-1"}]}
    new = tr.build_next_state(old, "PLAN", "plan", [], None, autonomy=given)
    return old, new, new["history"][len(old["history"]):]


@pytest.mark.parametrize("old", ["minimal", "assisted"])
def test_c3_the_same_mode_named_again_keeps_the_stored_legacy_name(old):
    """A ticket stored as `minimal` whose caller passes `--autonomy minimal`
    (taken as `autopilot`) asks for the mode it already has: the state keeps
    the stored name, so the hook does not refuse it as a change mid-ticket."""
    given = _translator().autonomy_mode(old)
    o, n, appended = _plan_edge(old, given)
    assert n["autonomy"] == old, n
    vt._check_autonomy(o, n, appended)


def test_c3_a_legacy_ticket_still_refuses_the_other_mode_mid_ticket():
    o, n, appended = _plan_edge("minimal", "step-by-step")
    assert n["autonomy"] == "step-by-step", n
    with pytest.raises(vt.Block):
        vt._check_autonomy(o, n, appended)


@pytest.mark.parametrize("given", MODES)
def test_c3_a_ticket_with_no_stored_mode_stores_the_new_name(given):
    _o, n, _a = _plan_edge(None, given)
    assert n["autonomy"] == given, n


# ── the ledger of checks that cannot fail, after #161

# The inverse guard of the review gate was in `docs/CHECKS-THAT-CANNOT-FAIL.md`
# as a check no fault reaches: "every mutation of that gate removes a refusal".
# #161's fault that refuses a ticket kept under an old name is the first that
# adds one: the guard's fixture is a state stored as `assisted`, so under that
# fault the advance with both verdicts on disk is refused and the guard fires.
# The kill map records it, and a ledger that still carried it turned
# `does the ledger still describe the suite?` red (#170).
PROVOKED = {
    "the review gate refuses the marker even with both verdicts on disk":
        "the validator refuses a ticket under way that kept an old name",
}


@pytest.mark.parametrize("check", sorted(PROVOKED))
def test_c7_a_check_a_fault_of_161_provokes_is_out_of_the_ledger(check):
    ledger = _load("kill_map_ledger_161", "scripts/kill_map_ledger.py")
    with open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8") as fh:
        suite = fh.read()
    assert check in ledger.declared_bads(suite), "the suite no longer says: %s" % check
    # The guard's fixture is what the fault reaches: a state under an old name.
    at = suite.index('bad "%s"' % check)
    assert '"autonomy": "assisted"' in suite[suite.rfind("PYPGC", 0, at) - 2000:at], \
        "the guard's fixture no longer stores an old name, so the fault cannot reach it"
    assert PROVOKED[check] in _mutations(), "no fault in mutate.py for: %s" % PROVOKED[check]
    carried = ledger.read_ledger(os.path.join(ROOT, "docs", "CHECKS-THAT-CANNOT-FAIL.md"))
    assert ledger._key(check) not in carried, \
        "the ledger carries a check a fault provokes; the ledger job reads it as gone: %s" % check
