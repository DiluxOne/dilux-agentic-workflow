"""#152 C4: a new Spec leaves PLAN only with the impact scanner's result,
validated by `impact_scan.py`, whose receipt the PLAN → CODE gate asks for.

The scanner is a model; here a fixture file stands in for what it writes. Each
test approves a Spec with `validate_spec.py` in a small git repository, writes
the scan, validates it as a subprocess and asks the gate directly. No network,
no model.
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "daw", "scripts", "impact_scan.py")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SF = _load("spec_facts_fixtures_scan", "tests/test_spec_facts.py")
vt = _load("vt_scan", "daw/scripts/validate-transition.py")
gitenv = SF.gitenv

SPEC_REL = "docs/daw/specs/spec-T-1.md"
SCAN_REL = ".daw-work/impact-scan-T-1.md"

WRITERS = ("- FACT-02 writers supports: Block-1\n  search: `def main(`\n  in: app/\n"
           "  files: app/main.py")
FACTS = SF.QUOTE_OK + "\n" + WRITERS


def approved(tmp_path, tail=""):
    repo = SF.make_repo(tmp_path)
    r, refused = SF.validate(repo, SF.spec(FACTS, cites="FACT-01, FACT-02", tail=tail))
    assert r.returncode == 0 and not refused, r.stdout[-1500:]
    return repo


def digest(repo):
    text = (repo / SPEC_REL).read_text(encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def scan(repo, lines=None, undeclared=("none",), writers=("FACT-02: right",), sha=None):
    body = ["Spec: %s sha256:%s" % (SPEC_REL, sha or digest(repo))]
    body += lines if lines is not None else [
        "FACT-01: holds — app/main.py:4 reads `def main(argv=None):`",
        "FACT-02: holds — app/main.py is the only file under app/ that defines main"]
    body += ["Undeclared:"] + ["- " + u for u in undeclared]
    body += ["Writers:"] + ["- " + w for w in writers]
    path = repo / SCAN_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    return path


def validate(repo):
    r = subprocess.run([sys.executable, SCRIPT, "--validate", SCAN_REL, "--spec", SPEC_REL],
                       capture_output=True, text=True, cwd=str(repo))
    return r


def plan_to_code(ticket="T-1"):
    hist = [{"from": "IDLE", "to": "CLASSIFY", "tier": "FEATURE", "ticket": ticket,
             "at": "2026-01-01T00:00:00Z"}]
    old = {"phase": "PLAN", "tier": "FEATURE", "ticket": ticket, "gates": {}, "history": hist}
    new = json.loads(json.dumps(old))
    new["phase"] = "CODE"
    new["history"].append({"from": "PLAN", "to": "CODE", "tier": "FEATURE", "ticket": ticket,
                           "at": "2026-01-01T00:00:01Z"})
    return old, new


def test_c4_a_new_spec_with_no_scan_cannot_leave_plan(tmp_path, gitenv):
    repo = approved(tmp_path)
    why = vt.impact_scan_receipt_missing(str(repo), *plan_to_code())
    assert why, "PLAN ended with no result of the impact scanner"
    assert "daw-impact-scanner" in why and "impact_scan.py --validate" in why, why
    assert "impact-scan-T-1.md" in why, why


def test_c4_a_scan_nobody_validated_cannot_leave_plan(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo)
    why = vt.impact_scan_receipt_missing(str(repo), *plan_to_code())
    assert why and "receipt" in why, why


def test_c4_a_validated_scan_opens_the_edge_and_editing_it_closes_it(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo)
    r = validate(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "impact-scan-validated-" in r.stdout
    assert vt.impact_scan_receipt_missing(str(repo), *plan_to_code()) is None
    with open(repo / SCAN_REL, "a", encoding="utf-8") as fh:
        fh.write("edited after\n")
    why = vt.impact_scan_receipt_missing(str(repo), *plan_to_code())
    assert why and "receipt" in why, why


def test_c4_a_scan_of_another_version_of_the_spec_is_refused(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo, sha="0" * 64)
    r = validate(repo)
    assert r.returncode == 1 and "another version" in r.stdout, r.stdout


def test_c4_the_spec_edited_after_the_scan_closes_the_edge(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo)
    assert validate(repo).returncode == 0
    with open(repo / SPEC_REL, "a", encoding="utf-8") as fh:
        fh.write("\nOne more line.\n")
    why = vt.impact_scan_receipt_missing(str(repo), *plan_to_code())
    assert why and "another version" in why, why


def test_c4_a_scan_of_another_spec_does_not_open_the_edge(tmp_path, gitenv):
    """A genuine receipt for a scan of some other file is not the scan of
    this ticket's Spec: the header must name the ticket's own Spec."""
    repo = approved(tmp_path)
    other = "notes/spec-elsewhere.md"
    (repo / "notes").mkdir()
    (repo / other).write_text("# Spec\n\n## Facts about the code\nNone — nothing.\n",
                              encoding="utf-8")
    sha = hashlib.sha256((repo / other).read_bytes()).hexdigest()
    path = repo / SCAN_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Spec: %s sha256:%s\nUndeclared:\n- none\nWriters:\n- none\n"
                    % (other, sha), encoding="utf-8")
    r = subprocess.run([sys.executable, SCRIPT, "--validate", SCAN_REL, "--spec", other],
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 1 and "spec-T-1.md" in r.stdout, r.stdout
    receipt = "impact-scan-validated-" + hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    receipts = vt._receipts_dir(str(repo), "T-1")
    os.makedirs(receipts, exist_ok=True)
    with open(os.path.join(receipts, receipt), "w", encoding="utf-8") as fh:
        fh.write("a receipt for the other file's scan\n")
    why = vt.impact_scan_receipt_missing(str(repo), *plan_to_code())
    assert why and "spec-T-1.md" in why and other in why, why


def test_c4_daw_verify_refuses_a_scan_of_another_spec(tmp_path, gitenv):
    dv = _load("daw_verify_scan_other", "daw/scripts/daw_verify.py")
    repo = tmp_path / "repo"
    evidence = repo / "daw" / "tickets" / "T-1" / "evidence"
    evidence.mkdir(parents=True)
    content = "Spec: notes/spec-elsewhere.md sha256:%s\nUndeclared:\n- none\n" % ("a" * 64)
    (evidence / "impact-scan-T-1.md").write_text(content, encoding="utf-8")
    good = "impact-scan-validated-" + hashlib.sha256(content.encode()).hexdigest()[:12]
    run = dv.Run(True)
    dv._check_scan_receipt(run, str(repo), "T-1", good, "r/" + good)
    assert [c["verdict"] for c in run.checks] == [dv.FAIL], run.checks
    assert "spec-T-1.md" in run.checks[0]["reason"], run.checks


def test_c4_a_declared_id_with_no_line_fails_naming_it(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo, lines=["FACT-01: holds — app/main.py:4"])
    r = validate(repo)
    assert r.returncode == 1 and "FACT-02" in r.stdout, r.stdout


def test_c4_a_refuted_fact_fails_naming_it(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo, lines=["FACT-01: refuted — app/cli.py calls run() instead",
                      "FACT-02: holds — only app/main.py"])
    r = validate(repo)
    assert r.returncode == 1 and "refuted FACT-01" in r.stdout, r.stdout


def test_c4_an_undeclared_claim_needs_a_reply_in_the_spec(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo, undeclared=["IMP-01: the CLI is the only caller of main"])
    r = validate(repo)
    assert r.returncode == 1 and "IMP-01" in r.stdout, r.stdout
    (tmp_path / "two").mkdir()
    repo2 = approved(tmp_path / "two", tail="\n## Decisions\n- IMP-01 → the CLI is the only "
                                            "caller; nothing else changes.\n")
    scan(repo2, undeclared=["IMP-01: the CLI is the only caller of main"])
    r = validate(repo2)
    assert r.returncode == 0, r.stdout


def test_c4_a_writers_search_judged_wrong_needs_a_reply(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo, writers=["FACT-02: too narrow — search `main(` under scripts/ too (IMP-02)"])
    r = validate(repo)
    assert r.returncode == 1 and "FACT-02" in r.stdout and "IMP-02" in r.stdout, r.stdout


def test_c4_every_writers_search_is_judged(tmp_path, gitenv):
    repo = approved(tmp_path)
    scan(repo, writers=["none"])
    r = validate(repo)
    assert r.returncode == 1 and "FACT-02" in r.stdout, r.stdout


def test_c4_a_path_outside_the_repository_is_refused(tmp_path, gitenv):
    repo = approved(tmp_path)
    (tmp_path / "outside.md").write_text("Spec: %s sha256:%s\nFACT-01: holds — x\n"
                                         % (SPEC_REL, digest(repo)), encoding="utf-8")
    r = subprocess.run([sys.executable, SCRIPT, "--validate", "../outside.md", "--spec", SPEC_REL,
                        "--root", str(repo)], capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 2, r.stdout + r.stderr


def test_c4_other_edges_are_not_asked(tmp_path, gitenv):
    repo = approved(tmp_path)
    old, new = plan_to_code()
    new["phase"] = "DEFINE"
    new["history"][-1]["to"] = "DEFINE"
    assert vt.impact_scan_receipt_missing(str(repo), old, new) is None


def test_c4_the_hook_refuses_the_write_that_leaves_plan_with_no_scan(tmp_path, gitenv, monkeypatch):
    repo = approved(tmp_path)
    why = SF.hook_refusal(vt, repo, "PLAN", "CODE", monkeypatch)
    assert why and "impact_scan.py --validate" in why, why
    scan(repo)
    assert validate(repo).returncode == 0
    assert SF.hook_refusal(vt, repo, "PLAN", "CODE", monkeypatch) is None


def test_c4_daw_verify_recomputes_the_scan_receipt_from_the_evidence(tmp_path, gitenv):
    dv = _load("daw_verify_scan", "daw/scripts/daw_verify.py")
    repo = tmp_path / "repo"
    evidence = repo / "daw" / "tickets" / "T-1" / "evidence"
    evidence.mkdir(parents=True)
    content = "Spec: docs/daw/specs/spec-T-1.md sha256:%s\nUndeclared:\n- none\n" % ("a" * 64)
    (evidence / "impact-scan-T-1.md").write_text(content, encoding="utf-8")
    good = "impact-scan-validated-" + hashlib.sha256(content.encode()).hexdigest()[:12]
    run = dv.Run(True)
    dv._check_scan_receipt(run, str(repo), "T-1", good, "r/" + good)
    dv._check_scan_receipt(run, str(repo), "T-1", "impact-scan-validated-000000000000", "r/bad")
    assert [c["verdict"] for c in run.checks] == [dv.PASS, dv.FAIL], run.checks


def test_c4_the_helper_refuses_to_leave_plan_with_no_scan(tmp_path, gitenv, monkeypatch, capsys):
    repo = approved(tmp_path)
    why = SF.helper_refusal(repo, "PLAN", "CODE", monkeypatch, capsys)
    assert why and "impact_scan.py --validate" in why, why
