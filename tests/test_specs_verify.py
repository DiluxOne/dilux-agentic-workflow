"""#207: a FEATURE's own commit carries its updated descriptions and its archived change.

A FEATURE classified since #207 has `specs: "daw"` in its state. On the edge
VERIFY -> CLOSEOUT, `transition.py --write` applies the ticket's OpenSpec change
to `openspec/specs/`, archives the change and writes the witnessed receipt
`specs-applied.json`; the agent's CLOSEOUT commit then holds the code, the
descriptions and the archive together, and nobody ran `openspec archive`.

One ticket is walked once, from IDLE to VERIFY, with the real `transition.py`
and the real validators; every case copies that repository. No model, no forge.
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")


def _load(name, rel=None):
    spec = importlib.util.spec_from_file_location(
        "specs_fixture_" + name.replace("-", "_"),
        os.path.join(ROOT, rel or os.path.join("tests", name + ".py")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


P = _load("test_ticket_proof")          # the ticket walk, read rather than copied
D = _load("test_daw_verify")            # its settings for a repository that is copied whole
TICKET, BRANCH, CHANGE = P.TICKET, P.BRANCH, P.CHANGE
NAME = CHANGE.rsplit("/", 1)[-1]
DESCRIPTION = "openspec/specs/invoices/spec.md"
RECEIPT = "daw/tickets/%s/receipts/specs-applied.json" % TICKET
CODE = "app/export.py"
TESTS = P.TESTS
git, ok, transition = P.git, P.ok, P.transition


def validator(repo, script, rel):
    ok(P.run(repo, os.path.join(SCRIPTS, script), rel, "--tier", "FEATURE"))


def commit_mine(repo, message):
    """The agent's own commit of what it wrote outside DAW's folder."""
    git(repo, "add", "-A", "--", ":(exclude)daw")
    git(repo, "commit", "-q", "-m", message)


def scan(repo):
    """The impact scanner's result for the Spec, as a model would write it."""
    impact = _load("impact_scan", "daw/scripts/impact_scan.py")
    text = (repo / P.SPEC).read_text(encoding="utf-8")
    digest = impact.spec_digest(str(repo / P.SPEC), text, str(repo))
    rel = ".daw-work/impact-scan-%s.md" % TICKET
    P.write(repo, rel, "Spec: %s sha256:%s\nUndeclared:\n- none\nWriters:\n- none\n"
            % (P.SPEC, digest))
    ok(P.run(repo, os.path.join(SCRIPTS, "impact_scan.py"), "--validate", rel, "--spec", P.SPEC))


def to_verify(repo, classified=None):
    """The ticket from IDLE to VERIFY with its verify gate claimed, all of it
    committed. `classified(repo)` runs once the ticket has left CLASSIFY."""
    fx = P._fixture
    ok(transition(repo, "--to", "CLASSIFY", "--action", "classify: the catalog", "--write"))
    P.write(repo, ".daw-work/context-check-%s.md" % TICKET, "Nothing to report.\n")
    ok(transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", TICKET,
                  "--title", "the catalog", "--branch-name", "product-catalog",
                  "--action", "classified: a feature", "--write"))
    if classified:
        classified(repo)
    P._OS.write_change(repo)
    validator(repo, "validate_prd.py", CHANGE)
    commit_mine(repo, "docs: the change")
    ok(transition(repo, "--claim", "define", "--write"))
    ok(transition(repo, "--to", "PLAN", "--action", "approved", "--write"))
    P.earn_spec(repo)
    P.write(repo, "docs/daw/security/threat-%s.md" % TICKET,
            fx('cat > "$VTM/threat-FEAT-001.md" <<\'TMEOF\'', "TMEOF"))
    validator(repo, "validate_threat.py", "docs/daw/security/threat-%s.md" % TICKET)
    commit_mine(repo, "docs: the threat model")
    ok(transition(repo, "--claim", "threat", "--write"))
    scan(repo)
    ok(transition(repo, "--to", "CODE", "--action", "approved", "--write"))
    P.write(repo, CODE, "def export(rows):\n    return rows\n")
    P.write(repo, TESTS, "".join("def %s():\n    pass\n\n\n" % name
                                 for name in P.SCENARIO_TESTS.values()))
    P.write(repo, "docs/daw/reports/tests-%s.md" % TICKET,
            fx('cat > "$VP/docs/daw/reports/tests-FEAT-001.md" <<\'TSTEOF\'', "TSTEOF")
            .replace("80% (AGENTS.md)", "80% (default)"))
    P.write(repo, D.SAST, D.V._worked("daw-security-sast", D.V.TESTS_DOC, TICKET))
    P.write(repo, "docs/daw/specs/decisions-%s.md" % TICKET,
            "No decisions were approved outside the spec during this ticket.\n")
    validator(repo, "validate_tests.py", "docs/daw/reports/tests-%s.md" % TICKET)
    validator(repo, "validate_sast.py", D.SAST)
    commit_mine(repo, "feat: the export")
    ok(transition(repo, "--claim", "tests", "--claim", "sast", "--write"))
    ok(transition(repo, "--to", "VERIFY", "--action", "implemented", "--write"))
    P.write(repo, "docs/daw/reports/verify-%s.md" % TICKET,
            fx('cat > "$VRP/verify-FEAT-001.md" <<\'VEREOF\'', "VEREOF").replace(
                "\n## Blocks", "- AC-03 — test_columnas: PASSED\n"
                "- AC-04 — test_export_grande: PASSED\n\n## Blocks").replace(
                "\n## Coverage", "- test_columnas: passed\n- test_export_grande: passed\n"
                "\n## Coverage"))
    validator(repo, "validate_verify.py", "docs/daw/reports/verify-%s.md" % TICKET)
    commit_mine(repo, "docs: the verdict")
    ok(transition(repo, "--claim", "verify", "--write"))
    assert git(repo, "status", "--porcelain") == ""


def build(base, classified=None):
    home = base / "home"
    home.mkdir()
    with pytest.MonkeyPatch.context() as mp:
        D._set_env(home, mp)
        to_verify(P.make_repo(base), classified)
    return base


def copy_of(built, tmp_path, monkeypatch):
    """A copy of a built repository and its origin, on the ticket's branch."""
    work = tmp_path / "w"
    shutil.copytree(str(built), str(work), symlinks=True)
    D._set_env(work / "home", monkeypatch)
    repo = work / "first"
    git(repo, "remote", "set-url", "origin", str(work / "origin.git"))
    return repo


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return build(tmp_path_factory.mktemp("specs-verify"))


@pytest.fixture()
def repo(built, tmp_path, monkeypatch):
    return copy_of(built, tmp_path, monkeypatch)


def to_closeout(repo):
    return transition(repo, "--to", "CLOSEOUT", "--action", "verified", "--write")


def state(repo):
    return json.loads((P.folder(repo) / "state.json").read_text(encoding="utf-8"))


def archived(repo):
    """The archived folder of the ticket's change, repo-relative."""
    where = repo / "openspec" / "changes" / "archive"
    assert where.is_dir(), "the change was not archived"
    names = sorted(os.listdir(where))
    assert len(names) == 1 and re.match(r"^\d{4}-\d\d-\d\d-" + re.escape(NAME) + "$", names[0]), names
    return "openspec/changes/archive/" + names[0]


# ── C1: one commit has the code, the descriptions and the archived change ────

def test_c1_the_closeout_commit_has_the_code_the_descriptions_and_the_archive(repo):
    # The last of the code, staged by the agent and not committed yet.
    P.write(repo, CODE, "def export(rows):\n    return list(rows)\n")
    git(repo, "add", "--", CODE)
    ok(to_closeout(repo))
    # No step by a person: a plain commit, of what is staged already.
    git(repo, "commit", "-q", "-m", "feat: the export")
    place = archived(repo)
    changed = git(repo, "show", "--no-renames", "--name-status", "--format=", "HEAD").splitlines()
    assert "M\t" + CODE in changed, changed
    assert "A\t" + DESCRIPTION in changed, changed
    for name in ("proposal.md", "proposal.validation.md", "specs/invoices/spec.md"):
        assert "A\t%s/%s" % (place, name) in changed, changed
        assert "D\t%s/%s" % (CHANGE, name) in changed, changed
    assert not [ln for ln in changed if "daw/tickets/" in ln], changed
    assert git(repo, "status", "--porcelain") == ""
    assert not (repo / CHANGE).exists()
    text = (repo / DESCRIPTION).read_text(encoding="utf-8")
    assert "### Requirement: Export the filtered list\n" in text
    assert "#### Scenario: Owner exports the filtered list\n" in text
    assert not re.search(r"\b(FR|NFR|AC)-\d", text), text
    # The commit gate takes it.
    ok(transition(repo, "--claim", "commit", "--write"))


def test_c1_the_receipt_is_the_contracts_and_the_journal_witnesses_its_bytes(repo):
    before = {rel: (repo / rel).read_text(encoding="utf-8")
              for rel in (CHANGE + "/proposal.md", CHANGE + "/specs/invoices/spec.md")}
    ok(to_closeout(repo))
    data = (repo / RECEIPT).read_bytes()
    body = json.loads(data)
    place = archived(repo)
    assert sorted(body) == ["archived", "base", "change", "change_sha256", "specs", "unchanged"]
    assert body["change"] == CHANGE and body["archived"] == place and body["unchanged"] is None
    assert body["base"] == git(repo, "merge-base", "HEAD", "origin/main")
    sealed = "".join("%s\0%s\0" % item for item in sorted(before.items()))
    assert body["change_sha256"] == hashlib.sha256(sealed.encode("utf-8")).hexdigest()
    after = hashlib.sha256((repo / DESCRIPTION).read_bytes()).hexdigest()
    assert body["specs"] == {DESCRIPTION: {"before": None, "after": after}}
    seen = [r for r in P.journal(repo) if r.get("name") == "specs-applied.json"]
    assert [r["sha256"] for r in seen] == [hashlib.sha256(data).hexdigest()], seen
    assert "at" not in body, "the receipt holds a moment, so a second run would differ"
    # DAW's own commit carries its folder and nothing of the agent's.
    paths = git(repo, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert RECEIPT in paths and all(p.startswith("daw/tickets/") for p in paths), paths


def test_c1_the_status_box_names_where_the_change_is_now(repo):
    r = ok(to_closeout(repo))
    assert "what: %s/" % archived(repo) in r.stderr, r.stderr


def test_the_hooks_take_the_state_and_the_tree_the_step_leaves(repo):
    ok(to_closeout(repo))
    for mode in ("pre", "post"):
        r = P.hook(repo, mode, rel="CHANGELOG.md")
        assert r.returncode == 0, mode + ": " + r.stdout + r.stderr


# ── The commit gate: nothing of openspec/ is left out ────────────────────────

@pytest.mark.parametrize("left, how", [
    (DESCRIPTION, "untracked"), (DESCRIPTION, "staged"), ("archive", "untracked"),
    ("openspec/project.md", "modified")])
def test_the_commit_gate_refuses_what_the_commit_left_of_openspec(repo, left, how):
    P.write(repo, "openspec/project.md", "# Project\n")
    git(repo, "add", "--", "openspec/project.md")
    git(repo, "commit", "-q", "-m", "docs: the project")
    ok(to_closeout(repo))
    rel = archived(repo) if left == "archive" else left
    if how == "modified":
        git(repo, "commit", "-q", "-m", "feat: the export")
        P.write(repo, rel, "# Project\n\nEdited.\n")
    else:
        git(repo, "reset", "-q", "--", rel)
        git(repo, "commit", "-q", "-m", "feat: the export")
        if how == "staged":
            git(repo, "add", "--", rel)
    r = transition(repo, "--claim", "commit", "--write")
    assert r.returncode == 2 and rel in r.stderr and "openspec" in r.stderr, r.stderr
    git(repo, "add", "--", "openspec")
    git(repo, "commit", "-q", "-m", "docs: the rest")
    ok(transition(repo, "--claim", "commit", "--write"))


def test_the_commit_gate_does_not_count_an_untracked_file_elsewhere(repo):
    ok(to_closeout(repo))
    git(repo, "commit", "-q", "-m", "feat: the export")
    P.write(repo, "build/out.txt", "x\n")
    ok(transition(repo, "--claim", "commit", "--write"))


# ── V1: `daw verify` takes the receipt the step wrote, and only it ───────────

@pytest.fixture(scope="module")
def built_closed(built, tmp_path_factory):
    """The ticket at CLOSEOUT with its commit made."""
    base = tmp_path_factory.mktemp("specs-closed")
    with pytest.MonkeyPatch.context() as mp:
        repo = copy_of(built, base, mp)
        ok(to_closeout(repo))
        git(repo, "commit", "-q", "-m", "feat: the export")
        ok(transition(repo, "--claim", "commit", "--write"))
    return base / "w"


@pytest.fixture()
def closed(built_closed, tmp_path, monkeypatch):
    return copy_of(built_closed, tmp_path, monkeypatch)


def v1(repo, verdict):
    git(repo, "checkout", "-q", "--detach")          # as CI checks it out
    r = D.verify(repo, today=None)
    return r, [ln for ln in D.lines(r, verdict) if "V1-receipt" in ln and RECEIPT in ln]


def test_verify_passes_the_ticket_and_every_receipt_of_its_archived_change(closed):
    r, passed = v1(closed, "PASS")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
    assert len(passed) == 1, r.stdout[-2000:]
    assert any("prd-validated-" in ln and "/archive/" in ln for ln in D.lines(r, "PASS"))
    assert any("spec-validated-" in ln for ln in D.lines(r, "PASS")), r.stdout[-2000:]


def _edited(repo, change):
    body = json.loads((repo / RECEIPT).read_text(encoding="utf-8"))
    change(body)
    (repo / RECEIPT).write_text(json.dumps(body, indent=2, sort_keys=True) + "\n",
                                encoding="utf-8")


@pytest.mark.parametrize("change, said", [
    (lambda b: b.update(note="x"), "keys"),
    (lambda b: b.update(base="main"), "commit"),
    (lambda b: b.update(specs=[]), "specs"),
    (lambda b: b["specs"].update({"openspec/specs/../../x/spec.md": {"before": None,
                                                                     "after": None}}), "specs"),
    (lambda b: b.update(change=None), "change is " + CHANGE),
    (lambda b: b.update(change="openspec/changes/feat-002-other"), "change is " + CHANGE),
    (lambda b: b.update(archived="openspec/changes/archive/2020-01-01-" + NAME), "archived at"),
    (lambda b: b.update(change_sha256="0" * 64), "edited"),
    (lambda b: b["specs"][DESCRIPTION].update(after="0" * 64), "journal"),
], ids=["extra-key", "base", "specs", "specs-path", "no-change", "other-change", "archived",
        "digest", "unwitnessed"])
def test_verify_refuses_a_receipt_the_step_did_not_write(closed, change, said):
    _edited(closed, change)
    why = _load("daw_specs", "daw/scripts/daw_specs.py").receipt_problem(str(closed), TICKET)
    assert why and said in why, why


def test_verify_fails_the_ticket_on_such_a_receipt(closed):
    _edited(closed, lambda b: b.update(base="0" * 40))
    D.commit_all(closed, "chore: the receipt, edited")
    r, failed = v1(closed, "FAIL")
    assert r.returncode == 1 and len(failed) == 1 and "journal" in failed[0], r.stdout[-2500:]


@pytest.mark.parametrize("key, count", [("tests", 4), ("depends", 1)])
def test_verify_compares_what_the_specs_receipt_counts(closed, key, count):
    receipts = P.folder(closed) / "receipts"
    name, = [n for n in os.listdir(receipts) if n.startswith("spec-validated-")]
    text = (receipts / name).read_text(encoding="utf-8")
    line = "\n%s: %d\n" % (key, count)
    assert line in text, text
    (receipts / name).write_text(text.replace(line, "\n%s: %d\n" % (key, count + 1)),
                                 encoding="utf-8")
    D.commit_all(closed, "chore: the receipt, edited")
    git(closed, "checkout", "-q", "--detach")
    r = D.verify(closed, today=None)
    failed = [ln for ln in D.lines(r, "FAIL") if "V1-receipt" in ln and name in ln]
    assert r.returncode == 1 and len(failed) == 1 and "`%s`" % key in failed[0], r.stdout[-2500:]


def test_verify_refuses_a_test_line_changed_after_the_spec_was_approved(closed):
    path = closed / archived(closed) / "specs" / "invoices" / "spec.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("::test_columnas", "::test_export_grande"), encoding="utf-8")
    D.commit_all(closed, "docs: another test")
    git(closed, "checkout", "-q", "--detach")
    r = D.verify(closed, today=None)
    failed = D.lines(r, "FAIL")
    assert r.returncode == 1 and any("spec-validated-" in ln for ln in failed), r.stdout[-2500:]
    assert not any("V2-gate define" in ln for ln in failed), "DEFINE approved no TEST line"


def test_verify_refuses_an_archived_change_edited_after_it_was_applied(closed):
    with open(closed / archived(closed) / "specs" / "invoices" / "spec.md", "a",
              encoding="utf-8") as fh:
        fh.write("\nOne more line nobody approved.\n")
    D.commit_all(closed, "docs: the archive, edited")
    r, failed = v1(closed, "FAIL")
    assert r.returncode == 1 and len(failed) == 1 and "edited" in failed[0], r.stdout[-2500:]
    # The approvals seal it by its open path, wherever it is, so they drop too.
    assert any("V2-gate define" in ln for ln in D.lines(r, "FAIL")), r.stdout[-2500:]


# ── #209, C2: V7 recomputes the descriptions and the archived change ─────────

def v7(repo, *extra):
    """`daw verify` on the checkout CI makes, and its V7 rows as (verdict, subject, reason)."""
    git(repo, "checkout", "-q", "--detach")
    r = D.verify(repo, "--json", today=None)
    return r, [(c["verdict"], c["subject"], c["reason"])
               for c in json.loads(r.stdout)["checks"] if c["rule"] == "V7-specs"]


def reword(repo, rel, old, new):
    text = (repo / rel).read_text(encoding="utf-8")
    assert old in text, rel + ": " + text[:1500]
    (repo / rel).write_text(text.replace(old, new, 1), encoding="utf-8")


def test_c2_that_commit_passes(closed):
    before = git(closed, "status", "--porcelain")
    r, rows = v7(closed)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
    assert [(verdict, subject) for verdict, subject, _ in rows] == [("PASS", TICKET)], rows
    assert git(closed, "status", "--porcelain") == before, "V7 wrote something"


@pytest.mark.parametrize("name", ["", "proposal.md", "specs/invoices/spec.md"],
                         ids=["description", "archived-proposal", "archived-delta"])
def test_c2_one_edited_word_fails_naming_the_file(closed, name):
    rel = "%s/%s" % (archived(closed), name) if name else DESCRIPTION
    reword(closed, rel, *(("export", "exports") if name == "proposal.md" else ("SHALL", "MAY")))
    D.commit_all(closed, "docs: one word")
    r, rows = v7(closed)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-1500:]
    assert [(verdict, subject) for verdict, subject, _ in rows] == [("FAIL", rel)], rows
    assert "edited" in rows[0][2], rows
    if not name:
        assert "daw.py specs apply" in rows[0][2], rows


def test_a_receipt_forged_with_its_journal_line_fails_v7_only(closed):
    _edited(closed, lambda b: b["specs"][DESCRIPTION].update(after="0" * 64))
    path = P.folder(closed) / "journal.jsonl"
    kept = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines()]
    for rec in kept:
        if rec.get("name") == "specs-applied.json":
            rec["sha256"] = hashlib.sha256((closed / RECEIPT).read_bytes()).hexdigest()
    path.write_text("".join(json.dumps(r) + "\n" for r in kept), encoding="utf-8")
    D.commit_all(closed, "chore: the receipt and its witness")
    r, rows = v7(closed)
    assert r.returncode == 1
    assert [row[:2] for row in rows] == [("FAIL", RECEIPT)] and DESCRIPTION in rows[0][2], rows
    assert not [c for c in json.loads(r.stdout)["checks"]
                if c["rule"] == "V1-receipt" and c["verdict"] != "PASS"], r.stdout[-2500:]


def test_removing_the_receipt_does_not_switch_v7_off(closed):
    os.unlink(closed / RECEIPT)
    D.commit_all(closed, "chore: no receipt")
    r, rows = v7(closed)
    assert r.returncode == 1 and [row[:2] for row in rows] == [("FAIL", RECEIPT)], rows


@pytest.mark.parametrize("phase", ["CLOSEOUT", "IDLE"])
def test_a_ticket_without_specs_gets_no_v7_row(closed, phase):
    """One classified before #207: nothing of V7 is said of it, open or closed."""
    held = dict(state(closed), specs=None, phase=phase)
    for entry in held["history"]:
        entry.pop("specs", None)
    P.write(closed, "daw/tickets/%s/state.json" % TICKET, json.dumps(held))
    reword(closed, DESCRIPTION, "SHALL", "MAY")
    D.commit_all(closed, "chore: classified before")
    assert v7(closed)[1] == []


def test_closing_the_ticket_does_not_switch_v7_off(closed):
    held = state(closed)
    held.update(phase="IDLE", specs=None, tier=None, history=held["history"] + [
        {"from": "CLOSEOUT", "to": "IDLE", "action": "closed", "ticket": TICKET,
         "tier": "FEATURE", "specs": "daw"}])
    P.write(closed, "daw/tickets/%s/state.json" % TICKET, json.dumps(held))
    reword(closed, DESCRIPTION, "SHALL", "MAY")
    D.commit_all(closed, "chore: closed")
    assert [row[:2] for row in v7(closed)[1]] == [("FAIL", DESCRIPTION)]


def test_v7_that_cannot_run_is_no_verdict_and_never_a_pass(closed, monkeypatch):
    monkeypatch.syspath_prepend(SCRIPTS)
    import daw_specs
    import daw_verify

    assert hasattr(daw_specs, "verify_findings"), "daw_specs.verify_findings is missing"

    def broken(*_):
        raise RuntimeError("anything")
    monkeypatch.setattr(daw_specs, "verify_findings", broken)
    run = daw_verify.Run(True)
    daw_verify._check_specs(run, str(closed), TICKET, state(closed))
    assert [(c["rule"], c["verdict"]) for c in run.checks] == [("V7-specs", "NO VERDICT")]


# ── #212: a described test the branch removed ────────────────────────────────

def test_212_the_pull_request_that_removes_a_described_test_fails(closed):
    """The ticket's own, after CLOSEOUT, on the checkout CI makes."""
    reword(closed, TESTS, "def test_columnas(", "def test_otra(")
    D.commit_all(closed, "test: another name")
    r, rows = v7(closed)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-1500:]
    assert [row[:2] for row in rows] == [("FAIL", DESCRIPTION)], rows
    assert "%s::test_columnas" % TESTS in rows[0][2], rows
    for name in P.SCENARIO_TESTS.values():
        assert name == "test_columnas" or name not in rows[0][2], rows
