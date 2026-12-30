"""The moment and the author on every record DAW writes (issue #97).

What `daw report` measures is only as good as what the hooks wrote down: a
journal record with no moment cannot be placed in a phase, and a transition
with no author cannot say who took it. These tests ask the writers directly —
the validator's journal, the receipt writer, the transition helper and the
hook gate — so a writer that stops stamping fails here, not in a report weeks
later.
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
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GATE = os.path.join(SCRIPTS, "hook-gate.py")

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import daw_receipt  # noqa: E402  (the one clock every writer shares)

AT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vt = _load("daw_vt_timing", "daw/scripts/validate-transition.py")
tr = _load("daw_tr_timing", "daw/scripts/transition.py")


def _journal(repo):
    p = os.path.join(str(repo), ".daw-journal.jsonl")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _git_identity(tmp_path):
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\n\tname = Ada Lovelace\n\temail = ada@example.org\n")
    return dict(os.environ, GIT_CONFIG_GLOBAL=str(cfg), GIT_CONFIG_NOSYSTEM="1",
                HOME=str(tmp_path))


# ── C1: `at` on every journal record ─────────────────────────────────────────

def test_block_gates_and_spent_records_carry_their_moment(tmp_path):
    sp = tmp_path / ".daw-state.json"
    sp.write_text(json.dumps({"phase": "CODE", "tier": "FEATURE", "ticket": "T-1",
                              "block": "B1", "gates": {"define": True, "spec": True},
                              "history": []}))
    vt.record_journal(str(sp))
    sp.write_text(json.dumps({"phase": "CODE", "tier": "FEATURE", "ticket": "T-1",
                              "block": "B2", "gates": {"define": True},
                              "history": []}))
    vt.record_journal(str(sp))
    kinds = {}
    for rec in _journal(tmp_path):
        kinds.setdefault(rec["record"], []).append(rec)
    assert set(kinds) >= {"block", "gates", "spent"}, kinds
    for rec in sum(kinds.values(), []):
        assert AT.match(rec.get("at", "")), "a %s record has no moment: %r" % (rec["record"], rec)


def test_a_repeated_snapshot_is_not_written_again_because_its_moment_moved(tmp_path, monkeypatch):
    sp = tmp_path / ".daw-state.json"
    sp.write_text(json.dumps({"phase": "CODE", "tier": "FEATURE", "ticket": "T-1",
                              "block": "B1", "gates": {"define": True}, "history": []}))
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: "2026-01-01T10:00:00Z")
    vt.record_journal(str(sp))
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: "2026-01-01T10:05:00Z")
    vt.record_journal(str(sp))
    recs = _journal(tmp_path)
    assert len([r for r in recs if r["record"] == "gates"]) == 1, recs
    assert len([r for r in recs if r["record"] == "block"]) == 1, recs


def test_a_notice_carries_its_moment_and_a_repeat_is_written_once(tmp_path, monkeypatch):
    sp = tmp_path / ".daw-state.json"
    sp.write_text("{}")
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: "2026-01-01T10:00:00Z")
    vt.record_notice(str(sp), "src/a.py changed in DEFINE")
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: "2026-01-01T10:01:00Z")
    vt.record_notice(str(sp), "src/a.py changed in DEFINE")
    notes = [r for r in _journal(tmp_path) if r["record"] == "notice"]
    assert len(notes) == 1, notes
    assert notes[0]["at"] == "2026-01-01T10:00:00Z"


def test_a_receipt_carries_its_moment_and_a_repeat_differing_only_in_it_is_written_once(
        tmp_path, monkeypatch):
    art = tmp_path / "docs" / "daw" / "prd" / "prd-T-1.md"
    art.parent.mkdir(parents=True)
    art.write_text("# PRD\n")
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: "2026-01-01T10:00:00Z")
    daw_receipt.write(str(art), "prd", "# PRD\n", tier="FEATURE")
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: "2026-01-01T10:00:42Z")
    daw_receipt.write(str(art), "prd", "# PRD\n", tier="FEATURE")
    recs = [r for r in _journal(tmp_path) if r["record"] == "receipt"]
    assert len(recs) == 1, "a re-validation that only moved the clock wrote a second line: %r" % recs
    assert recs[0]["at"] == "2026-01-01T10:00:00Z"


def test_the_clock_is_utc_to_the_second():
    assert AT.match(daw_receipt.now_iso())


# ── C1: `by` on every transition ─────────────────────────────────────────────

def test_author_is_the_git_identity_as_git_reports_it(tmp_path, monkeypatch):
    env = _git_identity(tmp_path)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert daw_receipt.author(cwd=str(tmp_path)) == "Ada Lovelace <ada@example.org>"


def test_author_is_unknown_when_git_has_no_identity(tmp_path, monkeypatch):
    empty = tmp_path / "empty-gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert daw_receipt.author(cwd=str(tmp_path)) == "unknown"


def test_every_edge_the_helper_builds_names_its_author(monkeypatch):
    monkeypatch.setattr(daw_receipt, "author", lambda cwd=None: "Ada <ada@example.org>")
    new = tr.build_next_state({"phase": "IDLE", "tier": None, "ticket": None, "gates": {},
                               "history": []}, "CLASSIFY", "start", {}, None, ticket="T-1")
    assert new["history"][-1]["by"] == "Ada <ada@example.org>"


def test_a_claim_event_names_its_author(tmp_path):
    repo = tmp_path / "r"
    (repo / "docs" / "daw" / "prd").mkdir(parents=True)
    body = "# PRD T-1\n"
    (repo / "docs" / "daw" / "prd" / "prd-T-1.md").write_text(body)
    name = "prd-validated-" + daw_receipt.digest_of(body)
    (repo / ".daw-sessions").mkdir()
    (repo / ".daw-sessions" / name).write_text("prd-T-1.md\n")
    with open(repo / ".daw-journal.jsonl", "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"record": "receipt", "name": name, "file": "prd-T-1.md"}) + "\n")
    hist = [{"timestamp": "2026-01-01T09:00:00Z", "from": "IDLE", "to": "CLASSIFY",
             "action": "start", "tier": "FEATURE", "ticket": "T-1"},
            {"timestamp": "2026-01-01T09:01:00Z", "from": "CLASSIFY", "to": "DEFINE",
             "action": "classified", "tier": "FEATURE", "ticket": "T-1"}]
    sp = repo / ".daw-state.json"
    sp.write_text(json.dumps({"phase": "DEFINE", "tier": "FEATURE", "ticket": "T-1",
                              "gates": {}, "history": hist}))
    with open(repo / ".daw-journal.jsonl", "a", encoding="utf-8") as fh:
        for e in hist:
            fh.write(json.dumps(e) + "\n")
    env = _git_identity(tmp_path)
    env["CLAUDE_PROJECT_DIR"] = str(repo)
    r = subprocess.run([sys.executable, TRANSITION, "--state", str(sp), "--graph", GRAPH,
                        "--claim", "define", "--write"],
                       capture_output=True, text=True, cwd=str(repo), env=env)
    assert r.returncode == 0, r.stderr[-400:]
    last = json.loads(sp.read_text())["history"][-1]
    assert last["action"].startswith("claim:")
    assert last.get("by") == "Ada Lovelace <ada@example.org>", last


def test_the_validator_accepts_by_on_history_entries_and_refuses_a_non_string(tmp_path):
    vt._check_entry_shape({"timestamp": "2026-01-01T09:00:00Z", "from": "IDLE",
                           "to": "CLASSIFY", "by": "Ada <ada@example.org>"})
    with pytest.raises(vt.Block):
        vt._check_entry_shape({"timestamp": "2026-01-01T09:00:00Z", "from": "IDLE",
                               "to": "CLASSIFY", "by": 42})


# ── C2: human wait, from the end of the agent's turn to the person's next one ─

DAW_PY = os.path.join(SCRIPTS, "daw.py")
BOOT = os.path.join(SCRIPTS, "session-boot.py")
CLAUDE_MEASURES = {"human_wait": "stop", "subagents": True, "model": True}
OPENCODE_MEASURES = {"human_wait": "last-tool", "subagents": True, "model": False}


def _gate(monkeypatch, at, *argv, stdin=""):
    """Run hook-gate.py in this process, its clock pinned to `at`."""
    import io
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: at)
    mod = _load("daw_gate_timing", "daw/scripts/hook-gate.py")
    monkeypatch.setattr(sys, "argv", ["hook-gate.py", *argv])
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    with pytest.raises(SystemExit) as exc:
        mod.main()
    return exc.value.code


def _idle_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".daw-state.json").write_text(json.dumps(
        {"phase": "IDLE", "tier": None, "ticket": None, "gates": {}, "history": []}))
    return repo


def _args(repo, mode, *extra):
    return ("--mode", mode, "--state", str(repo / ".daw-state.json"), "--graph", GRAPH,
            "--repo", str(repo)) + extra


def _report_json(repo, ticket):
    r = subprocess.run([sys.executable, DAW_PY, "report", ticket, "--repo", str(repo), "--json"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _ticket_around(repo, turn, measures, tool):
    """The turn the hooks wrote, inside a CLASSIFY that runs 09:50 → 10:20."""
    hist = [{"timestamp": "2026-01-01T09:50:00Z", "from": "IDLE", "to": "CLASSIFY",
             "action": "start", "tier": "FEATURE", "ticket": "FEAT-001"},
            {"timestamp": "2026-01-01T10:20:00Z", "from": "CLASSIFY", "to": "DEFINE",
             "action": "classified", "tier": "FEATURE", "ticket": "FEAT-001"}]
    (repo / ".daw-state.json").write_text(json.dumps(
        {"phase": "DEFINE", "tier": "FEATURE", "ticket": "FEAT-001", "gates": {},
         "history": hist}))
    with open(repo / ".daw-journal.jsonl", "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"record": "session", "at": "2026-01-01T09:49:00Z", "tool": tool,
                             "model": "unknown", "measures": measures}) + "\n")
        fh.write(json.dumps(hist[0]) + "\n")
        fh.write(json.dumps(turn) + "\n")
        fh.write(json.dumps(hist[1]) + "\n")


def test_claude_a_prompt_after_the_stop_records_the_wait_since_the_stop(tmp_path, monkeypatch):
    repo = _idle_repo(tmp_path)
    assert _gate(monkeypatch, "2026-01-01T09:59:58Z", *_args(repo, "post")) == 0
    assert _gate(monkeypatch, "2026-01-01T10:00:00Z", *_args(repo, "stop")) == 0
    assert _gate(monkeypatch, "2026-01-01T10:07:30Z", *_args(repo, "turn")) == 0
    turns = [r for r in _journal(repo) if r.get("record") == "turn"]
    assert turns == [{"record": "turn", "at": "2026-01-01T10:07:30Z",
                      "idle_since": "2026-01-01T10:00:00Z", "idle_from": "stop"}], turns

    _ticket_around(repo, turns[0], CLAUDE_MEASURES, "claude")
    report = _report_json(repo, "FEAT-001")
    classify = next(p for p in report["phases"] if p["phase"] == "CLASSIFY")
    assert classify["human_wait"] == 450, classify
    assert classify["wall"] == 1800 and classify["agent"] == 1350, classify
    text = subprocess.run([sys.executable, DAW_PY, "report", "FEAT-001", "--repo", str(repo)],
                          capture_output=True, text=True).stdout
    assert "7m30s" in text, text


def test_opencode_a_prompt_after_the_last_tool_records_the_wait_since_that_tool(
        tmp_path, monkeypatch):
    repo = _idle_repo(tmp_path)
    assert _gate(monkeypatch, "2026-01-01T10:00:00Z",
                 *_args(repo, "post", "--dialect", "standard")) == 0
    assert _gate(monkeypatch, "2026-01-01T10:07:30Z", *_args(repo, "turn")) == 0
    turns = [r for r in _journal(repo) if r.get("record") == "turn"]
    assert turns == [{"record": "turn", "at": "2026-01-01T10:07:30Z",
                      "idle_since": "2026-01-01T10:00:00Z", "idle_from": "last-tool"}], turns

    _ticket_around(repo, turns[0], OPENCODE_MEASURES, "opencode")
    classify = next(p for p in _report_json(repo, "FEAT-001")["phases"]
                    if p["phase"] == "CLASSIFY")
    assert classify["human_wait"] == 450, classify


def test_a_turn_with_no_recorded_activity_writes_no_turn_record(tmp_path, monkeypatch):
    repo = _idle_repo(tmp_path)
    assert _gate(monkeypatch, "2026-01-01T10:07:30Z", *_args(repo, "turn")) == 0
    assert [r for r in _journal(repo) if r.get("record") == "turn"] == []
    counter = repo / ".daw-sessions" / "turn"
    assert counter.read_text() == "1", "the turn counter stopped counting"


def test_the_stop_and_turn_modes_print_nothing(tmp_path, monkeypatch, capsys):
    repo = _idle_repo(tmp_path)
    _gate(monkeypatch, "2026-01-01T10:00:00Z", *_args(repo, "stop"))
    _gate(monkeypatch, "2026-01-01T10:07:30Z", *_args(repo, "turn"))
    out = capsys.readouterr()
    assert out.out == "", "a turn hook's stdout is prepended to the user's message: %r" % out.out


def _claude_project(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    os.symlink(os.path.join(ROOT, "daw"), str(repo / ".daw"))
    (repo / ".daw-state.json").write_text(json.dumps(
        {"phase": "IDLE", "tier": None, "ticket": None, "gates": {}, "history": []}))
    return repo, dict(os.environ, CLAUDE_PROJECT_DIR=str(repo))


def test_claude_wires_a_stop_hook_that_records_the_end_of_the_turn(tmp_path):
    for rel, root in (("adapters/claude/settings.json", "${CLAUDE_PROJECT_DIR}/.claude/hooks/"),
                      ("adapters/claude/plugin-hooks.json",
                       "${CLAUDE_PLUGIN_ROOT}/adapters/claude/hooks/")):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            hooks = json.load(fh)["hooks"]
        commands = [h["command"] for block in hooks.get("Stop", []) for h in block["hooks"]]
        assert any(root + "stop.sh" in c for c in commands), (rel, commands)
    repo, env = _claude_project(tmp_path)
    hook = os.path.join(ROOT, "adapters", "claude", "hooks")
    r = subprocess.run(["bash", os.path.join(hook, "stop.sh")], input="{}", env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == "", (r.returncode, r.stdout, r.stderr)
    with open(repo / ".daw-sessions" / "last-activity", encoding="utf-8") as fh:
        last = json.load(fh)
    assert last["idle_from"] == "stop" and AT.match(last["at"]), last
    r = subprocess.run(["bash", os.path.join(hook, "user-turn.sh")], input="{}", env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == ""
    turn = [x for x in _journal(repo) if x.get("record") == "turn"]
    assert len(turn) == 1 and turn[0]["idle_from"] == "stop" \
        and turn[0]["idle_since"] == last["at"], turn


def test_opencode_wires_the_turn_and_the_post_hook_it_is_measured_by():
    with open(os.path.join(ROOT, "adapters", "opencode", "plugin", "daw.js"),
              encoding="utf-8") as fh:
        js = fh.read()
    assert '"--mode", "turn"' in js and 'runGate("post"' in js


# ── The session record: which tool, which model, what it measures ───────────

def _adapter(tool):
    with open(os.path.join(ROOT, "adapters", tool, "adapter.json"), encoding="utf-8") as fh:
        return json.load(fh)


def test_every_adapter_declares_what_it_measures():
    for tool in ("claude", "codex", "copilot", "cursor", "gemini", "opencode"):
        m = _adapter(tool).get("measures")
        assert isinstance(m, dict), tool
        assert m.get("human_wait") in ("stop", "last-tool", False), (tool, m)
        assert isinstance(m.get("subagents"), bool) and isinstance(m.get("model"), bool), (tool, m)
    assert _adapter("claude")["measures"] == CLAUDE_MEASURES
    assert _adapter("opencode")["measures"]["human_wait"] == "last-tool"


def test_each_adapter_passes_the_measures_its_adapter_json_declares():
    """The hook that boots the session hands session-boot the measures; they
    must be the ones adapter.json documents, or the report says the wrong thing."""
    shims = {"claude": "adapters/claude/hooks/session-start.sh",
             "codex": "adapters/codex/hooks/session-start.sh",
             "copilot": "adapters/copilot/scripts/session-start.sh",
             "cursor": "adapters/cursor/hooks/session-start.sh",
             "gemini": "adapters/gemini/hooks/session-start.sh",
             "opencode": "adapters/opencode/plugin/daw.js"}
    for tool, rel in shims.items():
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            text = fh.read()
        m = re.search(r"--measures['\"]?,?\s*['\"]?(\{[^']*?\})['\"]", text)
        assert m, "%s passes no --measures to the session boot" % rel
        assert json.loads(m.group(1)) == _adapter(tool)["measures"], (tool, m.group(1))
        assert re.search(r"--tool['\"]?,?\s*['\"]?%s\b" % tool, text), (tool, rel)


def test_the_session_record_names_the_tool_the_model_and_what_it_measures(tmp_path):
    repo, _ = _claude_project(tmp_path)
    r = subprocess.run([sys.executable, BOOT, "--repo", str(repo), "--session-id", "s1",
                        "--tool", "claude", "--measures", json.dumps(CLAUDE_MEASURES),
                        "--hook-input"],
                       input=json.dumps({"session_id": "s1", "model": "claude-opus-5-5"}),
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    sessions = [x for x in _journal(repo) if x.get("record") == "session"]
    assert len(sessions) == 1, sessions
    s = sessions[0]
    assert s["tool"] == "claude" and s["model"] == "claude-opus-5-5", s
    assert s["measures"] == CLAUDE_MEASURES and AT.match(s["at"]), s


def test_a_session_whose_hook_names_no_model_records_unknown(tmp_path):
    repo, _ = _claude_project(tmp_path)
    subprocess.run([sys.executable, BOOT, "--repo", str(repo), "--session-id", "s1",
                    "--tool", "codex", "--measures", '{"human_wait": false}', "--hook-input"],
                   input="{}", capture_output=True, text=True)
    s = [x for x in _journal(repo) if x.get("record") == "session"][0]
    assert s["model"] == "unknown", s


# ── C3: subagent runs, timed and never refused ───────────────────────────────

def _subagent_event(**tool_input):
    return json.dumps({"tool_name": "Agent", "tool_input": tool_input, "session_id": "s1"})


def test_claude_dispatching_daw_implementer_journals_its_start_and_end(tmp_path, monkeypatch, capsys):
    repo = _idle_repo(tmp_path)
    ev = _subagent_event(subagent_type="daw-implementer", description="implement block B1",
                         prompt="…")
    assert _gate(monkeypatch, "2026-01-01T10:00:00Z",
                 *_args(repo, "subagent", "--event", "start"), stdin=ev) == 0
    assert _gate(monkeypatch, "2026-01-01T10:04:10Z",
                 *_args(repo, "subagent", "--event", "end"), stdin=ev) == 0
    subs = [r for r in _journal(repo) if r.get("record") == "subagent"]
    assert subs == [
        {"record": "subagent", "name": "daw-implementer", "event": "start",
         "at": "2026-01-01T10:00:00Z"},
        {"record": "subagent", "name": "daw-implementer", "event": "end",
         "at": "2026-01-01T10:04:10Z"}], subs
    out = capsys.readouterr().out
    assert "deny" not in out and "block" not in out, out


def test_the_subagent_name_falls_back_to_the_description_then_unknown(tmp_path, monkeypatch):
    repo = _idle_repo(tmp_path)
    _gate(monkeypatch, "2026-01-01T10:00:00Z", *_args(repo, "subagent", "--event", "start"),
          stdin=_subagent_event(description="look around"))
    _gate(monkeypatch, "2026-01-01T10:00:01Z", *_args(repo, "subagent", "--event", "start"),
          stdin="not json")
    names = [r["name"] for r in _journal(repo) if r.get("record") == "subagent"]
    assert names == ["look around", "unknown"], names


@pytest.mark.parametrize("dialect", ["standard", "codex", "cursor", "gemini", "copilot"])
def test_the_subagent_hook_never_refuses_even_when_it_cannot_record(tmp_path, dialect):
    """The journal's directory does not exist, the envelope is garbage: still
    an allow, in every dialect, never a refusal."""
    missing = tmp_path / "nowhere" / ".daw-state.json"
    for stdin in (_subagent_event(subagent_type="daw-implementer"), "{{{", ""):
        r = subprocess.run([sys.executable, GATE, "--dialect", dialect, "--mode", "subagent",
                            "--event", "start", "--state", str(missing), "--graph", GRAPH,
                            "--repo", str(tmp_path / "nowhere")],
                           input=stdin, capture_output=True, text=True)
        assert r.returncode == 0, (dialect, r.returncode, r.stdout, r.stderr)
        assert "deny" not in r.stdout and "block" not in r.stdout.lower(), r.stdout
        assert "DAW" not in r.stderr, r.stderr


def test_claude_wires_the_subagent_call_before_and_after(tmp_path):
    for rel, root in (("adapters/claude/settings.json", "${CLAUDE_PROJECT_DIR}/.claude/hooks/"),
                      ("adapters/claude/plugin-hooks.json",
                       "${CLAUDE_PLUGIN_ROOT}/adapters/claude/hooks/")):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            hooks = json.load(fh)["hooks"]
        for event, arg in (("PreToolUse", "start"), ("PostToolUse", "end")):
            wired = [h["command"] for block in hooks[event] if block.get("matcher") == "Agent|Task"
                     for h in block["hooks"]]
            assert wired == ['bash "%ssubagent.sh" %s' % (root, arg)], (rel, event, wired)
    repo, env = _claude_project(tmp_path)
    hook = os.path.join(ROOT, "adapters", "claude", "hooks", "subagent.sh")
    ev = _subagent_event(subagent_type="daw-implementer")
    for arg in ("start", "end"):
        r = subprocess.run(["bash", hook, arg], input=ev, env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout == "", (arg, r.returncode, r.stdout, r.stderr)
    subs = [(x["name"], x["event"]) for x in _journal(repo) if x.get("record") == "subagent"]
    assert subs == [("daw-implementer", "start"), ("daw-implementer", "end")], subs


def test_opencode_times_its_task_tool():
    with open(os.path.join(ROOT, "adapters", "opencode", "plugin", "daw.js"),
              encoding="utf-8") as fh:
        js = fh.read()
    assert 'SUBAGENT_TOOLS = new Set(["task"])' in js
    assert js.count('subagent("start"') == 2 and js.count('subagent("end"') == 2, \
        "both of OpenCode's interfaces time the task tool before and after"


def test_a_wait_is_counted_once_two_prompts_with_nothing_between(tmp_path, monkeypatch):
    repo = _idle_repo(tmp_path)
    _gate(monkeypatch, "2026-01-01T10:00:00Z", *_args(repo, "stop"))
    _gate(monkeypatch, "2026-01-01T10:07:30Z", *_args(repo, "turn"))
    _gate(monkeypatch, "2026-01-01T10:09:00Z", *_args(repo, "turn"))
    turns = [r for r in _journal(repo) if r.get("record") == "turn"]
    assert len(turns) == 1, "the same idle stretch was counted again: %r" % turns


def test_the_timing_hooks_write_nothing_in_a_repo_with_no_pipeline(tmp_path, monkeypatch):
    """A plugin's hooks load in every repository; DAW stays read-only in one
    with no state file and no drop-in install, so no turn, stop, post or
    subagent call leaves a journal or a last-activity file there."""
    repo = tmp_path / "unrelated"
    repo.mkdir()
    ev = _subagent_event(subagent_type="daw-implementer")
    assert _gate(monkeypatch, "2026-01-01T10:00:00Z",
                 *_args(repo, "subagent", "--event", "start"), stdin=ev) == 0
    assert _gate(monkeypatch, "2026-01-01T10:00:01Z", *_args(repo, "stop")) == 0
    assert _gate(monkeypatch, "2026-01-01T10:07:30Z", *_args(repo, "turn")) == 0
    _gate(monkeypatch, "2026-01-01T10:08:00Z", *_args(repo, "post"))
    assert not (repo / ".daw-journal.jsonl").exists()
    assert not (repo / ".daw-sessions" / "last-activity").exists()


def test_a_drop_in_install_with_no_state_yet_is_timed(tmp_path, monkeypatch):
    """A drop-in install (`.daw/orchestrator.md`) is a pipeline before its
    first ticket, as session-boot counts it: its turns are measured."""
    repo = tmp_path / "dropped"
    (repo / ".daw").mkdir(parents=True)
    (repo / ".daw" / "orchestrator.md").write_text("# orchestrator\n")
    assert _gate(monkeypatch, "2026-01-01T10:00:00Z", *_args(repo, "stop")) == 0
    assert (repo / ".daw-sessions" / "last-activity").exists()


# ── C9: every change to a hook or a record has a fault the suite catches ─────

def _mutations():
    spec = importlib.util.spec_from_file_location(
        "daw_mutate_timing", os.path.join(ROOT, "scripts", "mutate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MUTATIONS


# (file, a piece of the anchor) for each record or hook #97 added: the fault
# that undoes it must be in the list, so `scripts/mutate.py` proves this file
# and test_daw_report.py catch it.
GUARDED = [
    ("daw/scripts/validate-transition.py", "line = dict(line, at=_now_at())"),
    ("daw/scripts/daw_receipt.py", "if without_at(last) != without_at(json.loads(line)):"),
    ("daw/scripts/daw_receipt.py", 'record["at"] = at'),
    ("daw/scripts/transition.py", '"by": _author()}'),
    ("daw/scripts/transition.py", '"by": _author()}'),
    ("daw/scripts/hook-gate.py", "record_subagent(args.state, args.dialect, args.event, raw, args.tool)"),
    ("daw/scripts/hook-gate.py", "record_turn(args.repo, args.state)"),
    ("daw/scripts/hook-gate.py", 'mark_activity(args.repo, "stop")'),
    ("daw/scripts/hook-gate.py", 'mark_activity(args.repo, "last-tool")'),
    ("daw/scripts/hook-gate.py", "os.unlink(_last_activity_path(repo))"),
    ("daw/scripts/hook-gate.py", '"idle_since": since, "idle_from": source}'),
    ("daw/scripts/hook-gate.py", "return (os.path.exists(state) or daw_state.resolve(root)"),
    ("daw/scripts/session-boot.py", "record_session(repo, args.tool, args.measures, event)"),
    ("daw/scripts/daw.py", 'row["human_wait"] = NOT_MEASURED'),
    ("daw/scripts/daw.py", "untimed += 1"),
    ("daw/scripts/daw.py", "phases[phase][\"human_wait\"] += _overlap(a0, a1, t0, t1)"),
    ("adapters/claude/settings.json", "stop.sh"),
    ("adapters/claude/settings.json", "subagent.sh"),
]


def test_each_timing_change_has_a_mutation_in_the_list():
    probes = []
    for _, fault in _mutations():
        probe = getattr(fault, "probe", None)
        parts = getattr(fault, "parts", None) or [fault]
        for f in parts:
            p = getattr(f, "probe", None) or probe
            if p and p[0] == "text":
                probes.append((p[1], p[2]))
    for rel, anchor in GUARDED:
        hits = [old for r, old in probes if r == rel and anchor in old]
        assert hits, "no mutation in scripts/mutate.py undoes %s in %s" % (anchor, rel)
    # Two `by` faults: the edge and the claim.
    assert len([1 for r, old in probes
                if r == "daw/scripts/transition.py" and '"by": _author()}' in old]) >= 2
