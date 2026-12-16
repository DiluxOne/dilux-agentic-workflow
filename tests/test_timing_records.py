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
