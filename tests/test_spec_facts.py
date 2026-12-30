"""#152: a new Spec lists its facts about the code, and `validate_spec.py`
checks them with `check_facts.py` before it writes the `spec` receipt.

Every test builds a small git repository in `tmp_path` (the global and system
git config isolated), writes a Spec and its PRD under `docs/daw/`, and runs the
validator as a subprocess, the way the skill runs it. No network, no model.
"""
import glob
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "daw", "scripts", "validate_spec.py")

CODE = "import os\n\n\ndef main(argv=None):\n    return 0\n"

PRD = """# PRD T-1: Demo

## Context and Problem
Contexto minimo.

## Goals
- Reducir 30% el tiempo.

## Functional Requirements
- FR-01: El sistema debe exponer una entrada.

## Non-Functional Requirements
- NFR-01: Responde en < 3 s p95.

## Acceptance Criteria
- AC-01 (FR-01): WHEN un usuario la llama, THE sistema SHALL responder.
- AC-02 (FR-01): IF falta el argumento, THEN THE sistema SHALL decirlo.

## Out of Scope
- Login.

## Dependencies
- Ninguna.

## Risks and Mitigations
- Riesgo: ninguno relevante.
"""

HEAD = """# Spec T-1: Demo

| Field | Value |
|-------|-------|
| Ticket | T-1 |
| PRD | docs/daw/prd/prd-T-1.md |
| Tier | FEATURE |

## Summary
Una entrada.

## Coverage: PRD → blocks
| Requirement | Covered by |
|---|---|
| FR-01 | Block 1 |
| NFR-01 | Strategy: una sola llamada sin red, medida p95 bajo 3 s |

## Dependencies between blocks
Block 1 no depende de nadie.
"""

BLOCK = """
## Block 1 — Entry

**Depends on:** none

**Files**
- `app/main.py` — the entry it changes

**Logic**
Implements FR-01 on `main` ({cites}).

**Error handling**
- 400 when the argument is missing.

**Required tests**
- [ ] test_main_runs — validates AC-01{tests_extra}
- [ ] test_missing_argument_returns_400 — validates AC-02, missing argument

**Completion criterion**
Both tests pass.
"""

QUOTE_OK = ("- FACT-01 quote supports: Block-1\n  file: app/main.py\n  line: 4\n"
            "  text: `def main(argv=None):`")
QUOTE_GONE = ("- FACT-01 quote supports: Block-1\n  file: app/main.py\n  line: 4\n"
              "  text: `def run(argv):`")


@pytest.fixture()
def gitenv(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var, value in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@t"),
                       ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@t")):
        monkeypatch.setenv(var, value)
    return home


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def make_repo(tmp_path, files=None):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for rel, body in (files or {"app/main.py": CODE}).items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fixture")
    prd = repo / "docs" / "daw" / "prd" / "prd-T-1.md"
    prd.parent.mkdir(parents=True)
    prd.write_text(PRD, encoding="utf-8")
    (repo / "docs" / "daw" / "specs").mkdir(parents=True)
    return repo


def spec(facts, cites="FACT-01", tests_extra="", blocks=None, tail=""):
    body = HEAD
    if facts is not None:
        body += "\n## Facts about the code\n\n%s\n" % facts
    body += blocks if blocks is not None else BLOCK.format(cites=cites, tests_extra=tests_extra)
    return body + tail


def validate(repo, text, name="spec-T-1.md", *extra):
    path = repo / "docs" / "daw" / "specs" / name
    path.write_text(text, encoding="utf-8")
    r = subprocess.run([sys.executable, SCRIPT, str(path), "--tier", "FEATURE",
                        "--prd", str(repo / "docs" / "daw" / "prd" / "prd-T-1.md"), *extra],
                       capture_output=True, text=True, cwd=str(repo))
    refused = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("❌")]
    return r, refused


def receipts(repo):
    return sorted(glob.glob(str(repo / ".daw-sessions" / "spec-validated-*")))


def refused_by(refused, rule):
    return [ln for ln in refused if rule in ln]


# ── C1: a refuted fact fails the Spec, and no receipt is written ────────────

def test_c1_a_spec_whose_facts_hold_passes_and_its_receipt_counts_them(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(QUOTE_OK))
    assert r.returncode == 0 and not refused, r.stdout[-1500:] + r.stderr[-500:]
    assert any("F-SPEC-21" in ln and "✅" in ln for ln in r.stdout.splitlines()), r.stdout
    got = receipts(repo)
    assert len(got) == 1, got
    assert "facts: 1\n" in open(got[0], encoding="utf-8").read()


def test_c1_a_refuted_fact_fails_naming_it_and_writes_no_receipt(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(QUOTE_GONE))
    assert r.returncode == 2, r.stdout
    rows = refused_by(refused, "F-SPEC-21")
    assert rows, "a refuted fact was not refused: " + r.stdout[-1500:]
    assert "FACT-01" in rows[0] and "E-NO-TEXT" in rows[0], rows
    assert receipts(repo) == [], "a Spec with a refuted fact earned a receipt"
    assert "Receipt:" not in r.stdout


def test_c1_the_fact_is_read_at_head_not_in_the_working_tree(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    (repo / "app" / "main.py").write_text(CODE.replace("main(argv=None)", "run(argv)"),
                                          encoding="utf-8")
    r, refused = validate(repo, spec(QUOTE_GONE))
    assert refused_by(refused, "F-SPEC-21") and receipts(repo) == [], r.stdout[-1500:]


def test_c1_a_spec_with_no_facts_section_fails_f_spec_20(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(None, cites="no fact"))
    assert r.returncode == 2 and refused_by(refused, "F-SPEC-20"), r.stdout[-1500:]
    assert receipts(repo) == []


def test_c1_a_section_check_facts_cannot_read_fails_f_spec_20_with_its_code(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec("- FACT-01 nonsense supports: Block-1"))
    rows = refused_by(refused, "F-SPEC-20")
    assert r.returncode == 2 and rows and "E-FORMAT" in rows[0], r.stdout[-1500:]
    assert receipts(repo) == []


@pytest.mark.parametrize("line", ["None — this Spec rests on no fact about the code.",
                                  "Ninguno — esta Spec no se apoya en ningún hecho del código."])
def test_c1_a_spec_that_rests_on_no_fact_says_so_in_one_line(tmp_path, gitenv, line):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(line, cites="no fact"))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    got = receipts(repo)
    assert len(got) == 1 and "facts: none\n" in open(got[0], encoding="utf-8").read()


# ── C2: false and unverified assumptions, mitigations, and citations ────────

def assume(aid, state, text="the caller passes argv", fact=None, supports="Block-1"):
    head = "- %s %s%s supports: %s" % (aid, state, " fact: %s" % fact if fact else "", supports)
    return head + "\n  text: `%s`" % text


def test_c2_a_false_assumption_with_no_decision_fails_naming_it(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    facts = QUOTE_OK + "\n" + assume("ASSUME-01", "false")
    r, refused = validate(repo, spec(facts, cites="FACT-01, ASSUME-01"))
    rows = refused_by(refused, "F-SPEC-22")
    assert r.returncode == 2 and rows and "ASSUME-01" in rows[0], r.stdout[-1500:]
    assert receipts(repo) == []


def test_c2_a_false_assumption_with_its_decision_passes(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    facts = QUOTE_OK + "\n" + assume("ASSUME-01", "false")
    tail = "\n## Decisions\n- ASSUME-01 → decision: the entry reads its argument itself.\n"
    r, refused = validate(repo, spec(facts, cites="FACT-01, ASSUME-01", tail=tail))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    assert "✅ F-SPEC-22" in r.stdout


def test_c2_a_false_assumption_that_changes_the_prd_sends_the_ticket_back(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    facts = QUOTE_OK + "\n" + assume("ASSUME-01", "false")
    tail = "\n## Decisions\n- ASSUME-01 → changes the PRD\n"
    r, refused = validate(repo, spec(facts, cites="FACT-01, ASSUME-01", tail=tail))
    rows = refused_by(refused, "F-SPEC-22")
    assert r.returncode == 2 and rows, r.stdout[-1500:]
    assert "ASSUME-01" in rows[0] and "DEFINE" in rows[0] and "go-back" in rows[0], rows


def test_c2_a_confirmed_assumption_on_a_refuted_fact_is_false_and_owes_a_decision(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    facts = QUOTE_GONE + "\n" + assume("ASSUME-01", "confirmed", fact="FACT-01")
    r, refused = validate(repo, spec(facts, cites="FACT-01, ASSUME-01"))
    rows = refused_by(refused, "F-SPEC-22")
    assert rows and "ASSUME-01" in rows[0], r.stdout[-1500:]


def test_c2_an_unverified_assumption_no_test_settles_fails_naming_it(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    facts = QUOTE_OK + "\n" + assume("ASSUME-01", "unverified")
    r, refused = validate(repo, spec(facts, cites="FACT-01, ASSUME-01"))
    rows = refused_by(refused, "F-SPEC-23")
    assert r.returncode == 2 and rows and "ASSUME-01" in rows[0], r.stdout[-1500:]
    assert receipts(repo) == []


def test_c2_an_unverified_assumption_a_block_test_settles_passes(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    facts = QUOTE_OK + "\n" + assume("ASSUME-01", "unverified")
    r, refused = validate(repo, spec(facts, cites="FACT-01", tests_extra=", settles ASSUME-01"))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    assert "✅ F-SPEC-23" in r.stdout


def test_c2_a_mitigation_on_an_unverified_assumption_fails_naming_line_and_id(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    facts = QUOTE_OK + "\n" + assume("ASSUME-01", "unverified")
    tail = ("\n## Risks and mitigations\n"
            "- A slow caller: mitigated because the caller passes argv (ASSUME-01).\n")
    r, refused = validate(repo, spec(facts, cites="FACT-01", tests_extra=", settles ASSUME-01",
                                     tail=tail))
    rows = refused_by(refused, "F-SPEC-24")
    assert r.returncode == 2 and rows, r.stdout[-1500:]
    assert "ASSUME-01" in rows[0] and "A slow caller" in rows[0], rows


def test_c2_a_mitigation_on_a_fact_that_holds_passes(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    tail = "\n## Rollback\n- Revert: `main` keeps its signature (FACT-01).\n"
    r, refused = validate(repo, spec(QUOTE_OK, tail=tail))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    assert "✅ F-SPEC-24" in r.stdout


def test_c2_a_heading_that_only_contains_risk_in_a_word_is_not_a_mitigation(tmp_path, gitenv):
    """F-SPEC-24 reads a heading's whole words: "Risky inputs" is not a
    mitigation section, and an unverified assumption a test settles may be
    cited there."""
    repo = make_repo(tmp_path)
    facts = QUOTE_OK + "\n" + assume("ASSUME-01", "unverified")
    tail = "\n## Risky inputs\n- A caller that passes argv (ASSUME-01).\n"
    r, refused = validate(repo, spec(facts, cites="FACT-01", tests_extra=", settles ASSUME-01",
                                     tail=tail))
    assert not refused_by(refused, "F-SPEC-24"), r.stdout[-1500:]
    assert "✅ F-SPEC-24" in r.stdout


def test_c2_an_id_cited_and_not_declared_fails_naming_it(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(QUOTE_OK, cites="FACT-01, FACT-07"))
    rows = refused_by(refused, "F-SPEC-25")
    assert r.returncode == 2 and rows and "FACT-07" in rows[0], r.stdout[-1500:]


def test_c2_a_declared_fact_no_block_cites_fails_naming_it(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    facts = QUOTE_OK + "\n" + QUOTE_OK.replace("FACT-01", "FACT-02")
    r, refused = validate(repo, spec(facts, cites="FACT-01"))
    rows = refused_by(refused, "F-SPEC-25")
    assert r.returncode == 2 and rows and "FACT-02" in rows[0], r.stdout[-1500:]


# ── C5: a block that adds a piece says what runs it ──────────────────────────

NEW_BLOCK = """
## Block 1 — Entry

**Depends on:** none

**Files**
- `app/cli.py` (new) — the command line entry
- `tests/test_cli.py` (new) — its tests

**Logic**
Implements FR-01 on top of `main` (FACT-01).
{runs}
**Error handling**
- 400 when the argument is missing.

**Required tests**
- [ ] test_cli_runs — validates AC-01{entry}
- [ ] test_missing_argument_returns_400 — validates AC-02, missing argument

**Completion criterion**
Both tests pass.
"""

RUNS = ("\n**Runs it**\n- run by: the `console_scripts` entry `demo = app.cli:run`.\n"
        "- dead if: the entry is not declared, and `demo` is not found with no error.\n")


def new_block(runs=RUNS, entry=", entry point: runs `demo` as installed"):
    return NEW_BLOCK.format(runs=runs, entry=entry)


def test_c5_a_new_piece_that_says_what_runs_it_passes(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(QUOTE_OK, blocks=new_block()))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    assert "✅ F-SPEC-26" in r.stdout


def test_c5_a_new_piece_that_does_not_say_what_runs_it_fails_naming_the_block(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(QUOTE_OK, blocks=new_block(runs="")))
    rows = refused_by(refused, "F-SPEC-26")
    assert r.returncode == 2 and rows, r.stdout[-1500:]
    assert "Block 1 (Entry)" in rows[0] and "Runs it" in rows[0], rows
    assert receipts(repo) == []


def test_c5_runs_it_owes_both_bullets(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    half = "\n**Runs it**\n- run by: the `console_scripts` entry.\n"
    r, refused = validate(repo, spec(QUOTE_OK, blocks=new_block(runs=half)))
    rows = refused_by(refused, "F-SPEC-26")
    assert rows and "dead if" in rows[0] and "run by" not in rows[0].split("Block 1")[1], rows


def test_c5_a_new_piece_owes_a_test_through_its_entry_point(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(QUOTE_OK, blocks=new_block(entry="")))
    rows = refused_by(refused, "F-SPEC-26")
    assert rows and "entry point" in rows[0], r.stdout[-1500:]


def test_c5_a_new_piece_label_counts_as_a_new_piece(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    block = BLOCK.format(cites="FACT-01", tests_extra="").replace(
        "**Logic**", "**New piece**\nA hook registered on start.\n\n**Logic**")
    r, refused = validate(repo, spec(QUOTE_OK, blocks=block))
    assert refused_by(refused, "F-SPEC-26"), r.stdout[-1500:]


def test_c5_a_new_test_file_alone_is_not_a_piece(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    block = BLOCK.format(cites="FACT-01", tests_extra="").replace(
        "- `app/main.py` — the entry it changes",
        "- `app/main.py` — the entry it changes\n- `tests/test_main.py` (new) — its test")
    r, refused = validate(repo, spec(QUOTE_OK, blocks=block))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]


# ── C6: a Spec approved before the update goes on as today ──────────────────

def approved_before(repo, name="spec-T-1.md"):
    """A `spec` receipt as validate_spec.py wrote it before #152: no `facts:`."""
    folder = repo / ".daw-sessions"
    folder.mkdir(exist_ok=True)
    (folder / "spec-validated-0123456789ab").write_text("%s\ntier: FEATURE\n" % name,
                                                        encoding="utf-8")


def _vt():
    import importlib.util
    spec_ = importlib.util.spec_from_file_location(
        "vt_c6", os.path.join(ROOT, "daw", "scripts", "validate-transition.py"))
    mod = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(mod)
    return mod


def _edge(src, dst):
    hist = [{"from": "IDLE", "to": "CLASSIFY", "tier": "FEATURE", "ticket": "T-1",
             "at": "2026-01-01T00:00:00Z"}]
    old = {"phase": src, "tier": "FEATURE", "ticket": "T-1", "gates": {}, "history": hist}
    new = dict(old, phase=dst, history=hist + [{"from": src, "to": dst, "tier": "FEATURE",
                                                "ticket": "T-1", "at": "2026-01-01T00:00:01Z"}])
    return old, new


def test_c6_a_spec_approved_before_passes_with_no_facts_section(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    approved_before(repo)
    old_spec = spec(None, cites="no fact", tail="\n## Risks\n- See ASSUME-09 in the old notes.\n")
    r, refused = validate(repo, old_spec)
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    assert "approved before #152" in r.stdout, r.stdout[-1500:]
    for rule in ("F-SPEC-20", "F-SPEC-21", "F-SPEC-22", "F-SPEC-23", "F-SPEC-24", "F-SPEC-25",
                 "F-SPEC-26"):
        assert "✅ %s" % rule not in r.stdout, rule
    written = [p for p in receipts(repo) if not p.endswith("0123456789ab")]
    assert len(written) == 1 and "facts:" not in open(written[0], encoding="utf-8").read()
    assert not (repo / ".daw-work" / "facts-T-1.json").exists()


def test_c6_it_stays_old_when_it_is_validated_again(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    approved_before(repo)
    assert validate(repo, spec(None, cites="no fact"))[0].returncode == 0
    r, refused = validate(repo, spec(None, cites="no fact", tail="\nOne more line.\n"))
    assert r.returncode == 0 and not refused and "approved before #152" in r.stdout


def test_c6_a_new_piece_in_an_old_spec_is_not_asked_what_runs_it(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    approved_before(repo)
    r, refused = validate(repo, spec(None, blocks=NEW_BLOCK.format(runs="", entry="").replace(
        " (FACT-01)", "")))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]


def test_c6_another_tickets_old_receipt_does_not_make_this_one_old(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    approved_before(repo, name="spec-T-2.md")
    r, refused = validate(repo, spec(None, cites="no fact"))
    assert r.returncode == 2 and refused_by(refused, "F-SPEC-20"), r.stdout[-1500:]


def test_c6_the_gates_after_plan_do_not_ask_an_old_ticket(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    approved_before(repo)
    assert validate(repo, spec(None, cites="no fact"))[0].returncode == 0
    vt = _vt()
    assert vt.impact_scan_receipt_missing(str(repo), *_edge("PLAN", "CODE")) is None
    assert vt.facts_recheck_missing(str(repo), *_edge("CODE", "VERIFY")) is None


# ── W-SPEC-03: how to go back when reverting is not enough ──────────────────

def test_w_spec_03_a_spec_that_sends_something_and_says_no_way_back_warns(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    r, refused = validate(repo, spec(QUOTE_OK, tail="\n## Notes\nThe entry sends a webhook.\n"))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    assert any("W-SPEC-03" in ln and "⚠️" in ln and "`sends`" in ln
               for ln in r.stdout.splitlines()), r.stdout[-1500:]


def test_w_spec_03_a_going_back_section_answers_it(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    tail = ("\n## Notes\nThe entry sends a webhook.\n\n## Going back\nA sent webhook stays sent: "
            "the receiver ignores a repeated id, so the revert is enough.\n")
    r, refused = validate(repo, spec(QUOTE_OK, tail=tail))
    assert r.returncode == 0 and "W-SPEC-03" not in r.stdout, r.stdout[-1500:]


def test_c6_a_new_spec_validated_again_is_still_new(tmp_path, gitenv):
    repo = make_repo(tmp_path)
    assert validate(repo, spec(QUOTE_OK))[0].returncode == 0
    r, refused = validate(repo, spec(None, cites="no fact"))
    assert r.returncode == 2 and refused_by(refused, "F-SPEC-20"), r.stdout[-1500:]


# ── Through the hook: the state written as a plain Write, judged by decide_pre ──

LADDER = [("IDLE", "CLASSIFY", []), ("CLASSIFY", "DEFINE", []), ("DEFINE", "PLAN", ["define"]),
          ("PLAN", "CODE", ["spec", "threat"]), ("CODE", "VERIFY", ["tests", "sast"]),
          ("VERIFY", "CLOSEOUT", ["verify"])]


def ladder_state(upto, ticket="T-1"):
    hist, gates = [], {}
    for i, (src, dst, owed) in enumerate(LADDER):
        entry = {"timestamp": "2026-07-29T20:0%d:00Z" % i, "from": src, "to": dst, "action": "s"}
        if i:
            entry.update(tier="FEATURE", ticket=ticket)
        hist.append(entry)
        gates.update({g: True for g in owed})
        if dst == upto:
            break
    return {"tier": "FEATURE", "phase": upto, "ticket": ticket, "title": None, "tracker": None,
            "gates": gates, "block": None, "discovery": None, "history": hist}


def hook_refusal(vt, repo, src, dst, monkeypatch):
    """What the pre-write hook says of a plain Write that takes `src -> dst`.

    The receipt gates of the edge (spec, threat, tests…) are judged before the
    edge gates and have their own tests; they are stood aside here so the
    answer is the edge gates'."""
    monkeypatch.setattr(vt, "gate_evidence_missing", lambda *a, **k: None)
    path = os.path.join(str(repo), ".daw-state.json")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(__import__("json").dumps(ladder_state(src)))
    graph = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
    try:
        return vt.decide_pre(path, graph, "Write", {"file_path": path, "content":
                                                   __import__("json").dumps(ladder_state(dst))},
                             [path], repo=str(repo))
    except vt.Block as exc:
        return str(exc)


def helper_refusal(repo, src, dst, monkeypatch, capsys):
    """What the sanctioned helper, `transition.py --write`, says of `src -> dst`,
    with the same receipt gates stood aside as in `hook_refusal`."""
    import importlib.util
    import json as _json
    path = os.path.join(ROOT, "daw", "scripts", "transition.py")
    spec_ = importlib.util.spec_from_file_location("transition_t152", path)
    tr = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(tr)
    real = tr._load_validator

    def validator():
        vt = real()
        vt.gate_evidence_missing = lambda *a, **k: None
        return vt
    monkeypatch.setattr(tr, "_load_validator", validator)
    state_path = os.path.join(str(repo), ".daw-state.json")
    with open(state_path, "w", encoding="utf-8") as fh:
        fh.write(_json.dumps(ladder_state(src)))
    monkeypatch.chdir(str(repo))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.setattr(sys, "argv", ["transition.py", "--state", state_path, "--graph",
                                      os.path.join(ROOT, "daw", "rules", "transition-graph.json"),
                                      "--to", dst, "--action", "x", "--write"])
    capsys.readouterr()
    try:
        tr.main()
        code = 0
    except SystemExit as exc:
        code = exc.code
    err = capsys.readouterr().err
    return err if code else None
