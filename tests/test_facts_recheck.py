"""#152 C3: a Spec's facts are checked again when the branch takes the default
branch, and a fact that no longer holds is named as `unverified` by the next
gate (any edge out of CODE or VERIFY) and by `daw verify`.

Each test approves a Spec with `validate_spec.py` on a work branch of a small
git repository, moves `main` on, merges it into the work branch, and asks the
gate directly. No network, no model.
"""
import importlib.util
import json
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SF = _load("spec_facts_fixtures", "tests/test_spec_facts.py")
vt = _load("vt_recheck", "daw/scripts/validate-transition.py")
gitenv = SF.gitenv
git = SF.git

EVIDENCE = os.path.join(".daw-work", "facts-T-1.json")


def facts_mod():
    return _load("daw_facts_t", "daw/scripts/daw_facts.py")


def approved(tmp_path, facts=None):
    repo = SF.make_repo(tmp_path)
    git(repo, "checkout", "-q", "-b", "work")
    r, refused = SF.validate(repo, SF.spec(facts or SF.QUOTE_OK))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    return repo


def main_moves_on(repo, body, merge=True):
    git(repo, "checkout", "-q", "main")
    (repo / "app" / "main.py").write_text(body, encoding="utf-8")
    git(repo, "commit", "-q", "-am", "main moves on")
    git(repo, "checkout", "-q", "work")
    if merge:
        git(repo, "merge", "-q", "--no-edit", "main")


def edge(src, dst, ticket="T-1"):
    hist = [{"from": "IDLE", "to": "CLASSIFY", "tier": "FEATURE", "ticket": ticket,
             "at": "2026-01-01T00:00:00Z"}]
    old = {"phase": src, "tier": "FEATURE", "ticket": ticket, "gates": {}, "history": hist}
    new = json.loads(json.dumps(old))
    new["phase"] = dst
    new["history"].append({"from": src, "to": dst, "tier": "FEATURE", "ticket": ticket,
                           "at": "2026-01-01T00:00:01Z"})
    return old, new


def test_c3_approval_records_the_facts_and_the_merge_base(tmp_path, gitenv):
    repo = approved(tmp_path)
    data = json.loads((repo / EVIDENCE).read_text(encoding="utf-8"))
    assert data["base"] == git(repo, "merge-base", "HEAD", "main")
    assert data["spec"] == "docs/daw/specs/spec-T-1.md"
    assert [f["id"] for f in data["facts"]] == ["FACT-01"]


def test_c3_a_quote_the_default_branch_changed_is_named_unverified(tmp_path, gitenv):
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE.replace("def main(argv=None):", "def run(argv):"))
    stale = facts_mod().stale_facts(str(repo), "T-1")
    assert [s["id"] for s in stale] == ["FACT-01"], stale
    assert stale[0]["code"] == "E-NO-TEXT"
    data = json.loads((repo / EVIDENCE).read_text(encoding="utf-8"))
    assert [f["state"] for f in data["facts"] if f["id"] == "FACT-01"] == ["unverified"]
    assert data["stale"] == [{"id": "FACT-01", "code": "E-NO-TEXT"}]


@pytest.mark.parametrize("src,dst", [("CODE", "VERIFY"), ("VERIFY", "CLOSEOUT")])
def test_c3_the_next_gate_asks_for_it_by_name(tmp_path, gitenv, src, dst):
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE.replace("def main(argv=None):", "def run(argv):"))
    why = vt.facts_recheck_missing(str(repo), *edge(src, dst))
    assert why and "FACT-01" in why and "unverified" in why, why
    assert "PLAN" in why, "the refusal does not say how to settle it: " + why


def test_c3_going_back_to_plan_is_not_refused(tmp_path, gitenv):
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE.replace("def main(argv=None):", "def run(argv):"))
    assert vt.facts_recheck_missing(str(repo), *edge("CODE", "PLAN")) is None


def test_c3_a_new_base_where_the_fact_still_holds_passes(tmp_path, gitenv):
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE + "\n\ndef other():\n    return 1\n")
    assert facts_mod().stale_facts(str(repo), "T-1") == []
    assert vt.facts_recheck_missing(str(repo), *edge("CODE", "VERIFY")) is None


def test_c3_the_same_base_is_not_checked_again(tmp_path, gitenv):
    """A line the branch's own commits moved is the branch's business: with
    no new merge base, nothing is checked again."""
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE.replace("def main(argv=None):", "def run(argv):"), merge=False)
    (repo / "app" / "main.py").write_text(SF.CODE.replace("def main(argv=None):", "def go():"),
                                          encoding="utf-8")
    git(repo, "commit", "-q", "-am", "the branch's own change")
    assert vt.facts_recheck_missing(str(repo), *edge("CODE", "VERIFY")) is None


def test_c3_the_branch_rewriting_a_quoted_line_is_not_stale_when_it_takes_main(tmp_path, gitenv):
    """The facts are about the code before the change: on a new base they are
    read at that base (the default branch the branch took), never at HEAD,
    so a line the branch itself rewrote is not drift."""
    repo = approved(tmp_path)
    (repo / "app" / "main.py").write_text(SF.CODE.replace("def main(argv=None):", "def go():"),
                                          encoding="utf-8")
    git(repo, "commit", "-q", "-am", "the branch's own change")
    git(repo, "checkout", "-q", "main")
    (repo / "app" / "other.py").write_text("X = 1\n", encoding="utf-8")
    git(repo, "add", "app/other.py")
    git(repo, "commit", "-q", "-m", "main moves on elsewhere")
    git(repo, "checkout", "-q", "work")
    git(repo, "merge", "-q", "--no-edit", "main")
    assert facts_mod().stale_facts(str(repo), "T-1") == []
    assert vt.facts_recheck_missing(str(repo), *edge("CODE", "VERIFY")) is None


def test_c3_a_cleared_list_does_not_hide_a_stale_fact(tmp_path, gitenv):
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE.replace("def main(argv=None):", "def run(argv):"))
    assert facts_mod().stale_facts(str(repo), "T-1")
    path = repo / EVIDENCE
    data = json.loads(path.read_text(encoding="utf-8"))
    data["stale"] = []
    path.write_text(json.dumps(data), encoding="utf-8")
    why = vt.facts_recheck_missing(str(repo), *edge("CODE", "VERIFY"))
    assert why and "FACT-01" in why, why


def test_c3_with_no_default_branch_the_refusal_says_so(tmp_path, gitenv):
    repo = approved(tmp_path)
    git(repo, "branch", "-m", "main", "trunk")
    why = vt.facts_recheck_missing(str(repo), *edge("CODE", "VERIFY"))
    assert why and "could not be checked again" in why, why


def test_c3_the_record_removed_is_refused_not_skipped(tmp_path, gitenv):
    repo = approved(tmp_path)
    os.remove(repo / EVIDENCE)
    why = vt.facts_recheck_missing(str(repo), *edge("CODE", "VERIFY"))
    assert why and "facts-T-1.json" in why, why


def test_c3_daw_verify_reads_the_same_answer(tmp_path, gitenv):
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE.replace("def main(argv=None):", "def run(argv):"))
    dv = _load("daw_verify_t", "daw/scripts/daw_verify.py")
    run = dv.Run(True)
    dv._check_facts(run, str(repo), "T-1")
    rows = [c for c in run.checks if c["rule"] == "V6-facts"]
    assert rows and rows[0]["verdict"] == dv.FAIL and "FACT-01" in rows[0]["reason"], run.checks


def test_c3_a_ticket_with_no_facts_receipt_is_not_asked(tmp_path, gitenv):
    repo = SF.make_repo(tmp_path)
    assert vt.facts_recheck_missing(str(repo), *edge("CODE", "VERIFY")) is None


def test_c3_the_hook_refuses_the_write_that_leaves_code(tmp_path, gitenv, monkeypatch):
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE.replace("def main(argv=None):", "def run(argv):"))
    decisions = repo / "docs" / "daw" / "specs" / "decisions-T-1.md"
    decisions.write_text("No decisions were approved outside the spec.\n", encoding="utf-8")
    why = SF.hook_refusal(vt, repo, "CODE", "VERIFY", monkeypatch)
    assert why and "FACT-01" in why, why


def test_c3_the_helper_refuses_to_leave_code(tmp_path, gitenv, monkeypatch, capsys):
    repo = approved(tmp_path)
    main_moves_on(repo, SF.CODE.replace("def main(argv=None):", "def run(argv):"))
    decisions = repo / "docs" / "daw" / "specs" / "decisions-T-1.md"
    decisions.write_text("No decisions were approved outside the spec.\n", encoding="utf-8")
    why = SF.helper_refusal(repo, "CODE", "VERIFY", monkeypatch, capsys)
    assert why and "FACT-01" in why, why


def test_c3_daw_verify_recomputes_the_spec_receipt_after_code_rewrote_a_quoted_line(
        tmp_path, gitenv):
    """`daw verify` re-runs `validate_spec.py --check` at the branch tip, where
    CODE has rewritten the code the facts quote. The facts are judged where
    they were approved, never at HEAD, so the receipt recomputes and passes."""
    import datetime
    repo = approved(tmp_path)
    (repo / "app" / "main.py").write_text(SF.CODE.replace("def main(argv=None):", "def go():"),
                                          encoding="utf-8")
    git(repo, "commit", "-q", "-am", "CODE rewrites the quoted line")
    rel = os.path.relpath(SF.receipts(repo)[0], str(repo)).replace(os.sep, "/")
    dv = _load("daw_verify_v1", "daw/scripts/daw_verify.py")
    run = dv.Run(True)
    dv._check_receipt(run, str(repo), "T-1", "work", "FEATURE", datetime.date.today(),
                      os.path.basename(rel), rel)
    rows = [c for c in run.checks if c["rule"] == "V1-receipt"]
    assert rows and rows[0]["verdict"] == dv.PASS, run.checks


def test_c3_the_check_still_refuses_a_fact_that_did_not_hold_at_approval(tmp_path, gitenv):
    """Under `--check` the facts are read at the commit the record says they
    were approved at: a fact that does not hold there still fails F-SPEC-21."""
    repo = approved(tmp_path)
    path = repo / "docs" / "daw" / "specs" / "spec-T-1.md"
    path.write_text(SF.spec(SF.QUOTE_GONE), encoding="utf-8")
    r = subprocess.run([SF.sys.executable, SF.SCRIPT, str(path), "--check", "--tier", "FEATURE",
                        "--prd", str(repo / "docs" / "daw" / "prd" / "prd-T-1.md")],
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 2 and "❌ F-SPEC-21" in r.stdout, r.stdout[-1500:]
