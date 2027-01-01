"""DEFINE writes the what of a FEATURE as an OpenSpec change (#99).

`openspec/changes/<ticket-lowercase>-<short-name>/` holds `proposal.md` and
`specs/<capability>/spec.md`. `validate_prd.py` judges it with the rules that
judged the PRD (same ids), its receipt seals every file of the change, the
`define` gate reads that receipt, and the spec and VERIFY validators read the
FR/NFR/AC ids through one accessor, `daw_change.what_of`.

Every test runs the real scripts on a temporary repository: no model runs.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
VALIDATE_PRD = os.path.join(SCRIPTS, "validate_prd.py")
VALIDATE_SPEC = os.path.join(SCRIPTS, "validate_spec.py")
VALIDATE_VERIFY = os.path.join(SCRIPTS, "validate_verify.py")
TICKET = "FEAT-001"
CHANGE = "openspec/changes/feat-001-invoice-export"
CAPABILITY = "specs/invoices/spec.md"

sys.path.insert(0, SCRIPTS)
import daw_receipt  # noqa: E402


def _change_module():
    """`daw_change`, asserted present: at a tree without it the test fails on
    that assertion, not on an ImportError that says nothing about the feature."""
    assert importlib.util.find_spec("daw_change") is not None, "daw/scripts/daw_change.py is missing"
    return importlib.import_module("daw_change")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vt = _load("vt_define", "daw/scripts/validate-transition.py")

# The change exactly as `daw-create-prd`'s template shapes it.
PROPOSAL = """# Change FEAT-001: Invoice export

| Field | Value |
|-------|-------|
| Ticket | FEAT-001 |
| Define loops | 0 |
| Loops since last human decision | 0 |

## Why
Customers file their invoices with their accountant and today copy them by hand, one by one.

## Goals
- An owner gets every invoice of a period in one file their accountant can open.

## What Changes
- The invoice list gains an export to CSV that keeps the filters the screen shows.

## Out of Scope
- Exporting to PDF or to an accounting package.

## Dependencies
- The invoice list and its filters, as they are today.

## Risks and Mitigations
- A very large export could time out: it is capped and streamed.

## Impact
- Affected specs: invoices.
- Modules: invoices
"""

SPEC_MD = """## ADDED Requirements

### Requirement: FR-01 Export the filtered list
THE system SHALL export the filtered invoice list as a CSV file when the owner asks for it.

#### Scenario: AC-01 Owner exports the filtered list
- **WHEN** the owner asks for an export of a filtered list
- **THEN** THE system SHALL return a CSV with one row per invoice the filter shows

#### Scenario: AC-02 Export of an empty list
- **IF** the filter shows no invoice
- **THEN** THE system SHALL return a CSV holding only the header row

### Requirement: FR-02 Keep the columns of the screen
THE system SHALL write the columns in the order the screen shows them.

#### Scenario: AC-03 Columns in screen order
- **WHEN** the owner exports a list
- **THEN** THE system SHALL write the CSV's columns in the order of the screen's columns

### Requirement: NFR-01 Export time
THE system SHALL return an export of 10000 invoices in under 5 seconds at p95.

#### Scenario: AC-04 Large export
- **WHEN** the owner exports 10000 invoices
- **THEN** THE system SHALL return the file in under 5 seconds at p95
"""


def write_change(repo, proposal=PROPOSAL, spec=SPEC_MD, change=CHANGE):
    ch = repo / change
    (ch / os.path.dirname(CAPABILITY)).mkdir(parents=True, exist_ok=True)
    (ch / "proposal.md").write_text(proposal, encoding="utf-8")
    (ch / CAPABILITY).write_text(spec, encoding="utf-8")
    return ch


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "proj"
    (r / "docs" / "daw" / "prd").mkdir(parents=True)
    (r / "docs" / "daw" / "specs").mkdir(parents=True)
    (r / "docs" / "daw" / "reports").mkdir(parents=True)
    write_change(r)
    (r / ".daw-state.json").write_text(json.dumps(
        {"phase": "DEFINE", "tier": "FEATURE", "ticket": TICKET, "gates": {}, "history": []}))
    return r


def validate(repo, target=None, tier="FEATURE"):
    target = target or str(repo / CHANGE)
    return subprocess.run([sys.executable, VALIDATE_PRD, str(target), "--tier", tier],
                          capture_output=True, text=True, cwd=str(repo))


def failed(out, rule):
    return [ln for ln in out.stdout.splitlines() if "❌" in ln and rule in ln]


def define_gate(repo, tier="FEATURE"):
    root = os.path.realpath(str(repo))
    return vt._prd_receipt_missing(root, {"ticket": TICKET, "tier": tier})


# ── C1: the change as the template writes it passes, is sealed whole, opens the gate ──

def test_c1_the_template_change_passes_and_its_receipt_seals_every_file(repo):
    out = validate(repo)
    assert out.returncode == 0, out.stdout[-2500:] + out.stderr
    for rule in ("F-PRD-01", "F-PRD-02", "F-PRD-03", "F-PRD-04", "F-PRD-05", "F-PRD-06",
                 "F-PRD-08", "F-PRD-09", "F-PRD-LOOP"):
        assert "✅ " + rule in out.stdout, (rule, out.stdout[-2500:])
    root = os.path.realpath(str(repo))
    sealed = daw_receipt.change_sealed(root, CHANGE)
    for rel in ("proposal.md", CAPABILITY):
        assert "%s/%s\0" % (CHANGE, rel) in sealed, rel
    assert "proposal.validation.md" not in sealed, "the report would break its own seal"
    name = "prd-validated-" + daw_receipt.digest_of(sealed)
    receipt = repo / ".daw-sessions" / name
    assert receipt.is_file(), os.listdir(repo / ".daw-sessions")
    lines = receipt.read_text().splitlines()
    assert "tier: FEATURE" in lines and "openspec: %s" % CHANGE in lines, lines
    assert (repo / CHANGE / "proposal.validation.md").is_file()
    records = [json.loads(ln) for ln in open(repo / ".daw-journal.jsonl")]
    assert any(r.get("name") == name and r.get("openspec") == CHANGE for r in records)
    assert define_gate(repo) is None, "the define gate does not open on the change's receipt"


def test_c1_the_change_s_table_goes_out_with_the_demand_to_show_it(repo):
    out = validate(repo)
    assert out.returncode == 0, out.stdout[-2500:] + out.stderr
    assert "Show the user this table IN FULL" in out.stdout, out.stdout[-1500:]


def test_c1_the_validator_finds_the_change_from_the_prd_path_it_was_given(repo):
    out = validate(repo, target=repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET))
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr
    assert CHANGE in out.stdout
    assert define_gate(repo) is None


def test_c1_the_gate_refuses_a_change_never_validated_and_names_its_path(repo):
    why = define_gate(repo)
    assert why and CHANGE in why, why


def test_c1_two_changes_for_one_ticket_are_refused_never_picked(repo):
    write_change(repo, change="openspec/changes/feat-001-other")
    out = validate(repo, target=repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET))
    assert out.returncode == 3, out.stdout[-800:] + out.stderr
    why = define_gate(repo)
    assert why and "exactly one" in why, why


def test_c1_a_folder_of_another_ticket_is_not_this_tickets_change(repo):
    daw_change = _change_module()
    write_change(repo, change="openspec/changes/feat-0011-other")
    assert daw_change.find_change(str(repo), TICKET) == CHANGE


def test_c1_the_transition_summary_names_the_change(repo):
    tr = _load("tr_define", "daw/scripts/transition.py")
    root = os.path.realpath(str(repo))
    assert hasattr(tr, "define_artifact"), "transition.py names no define artifact"
    assert CHANGE in tr.define_artifact(root, {"ticket": TICKET, "tier": "FEATURE"})


def without_scenario(spec, ac):
    """The spec with one scenario (heading and bullets) removed."""
    head = "#### Scenario: %s" % ac
    start = spec.index(head)
    end = spec.find("\n###", start + len(head))
    return spec[:start] + (spec[end + 1:] if end != -1 else "")


# ── C2: an FR requirement with no scenario fails F-PRD-01, named ──────────────

def test_c2_an_fr_with_no_scenario_fails_f_prd_01_naming_it(repo):
    write_change(repo, spec=without_scenario(SPEC_MD, "AC-03"))
    out = validate(repo)
    assert out.returncode == 2, out.stdout[-1500:]
    rows = failed(out, "F-PRD-01")
    assert rows and "FR-02" in rows[0] and "FR-01" not in rows[0], out.stdout[-1500:]
    assert not list((repo / ".daw-sessions").glob("prd-validated-*")) \
        if (repo / ".daw-sessions").exists() else True


# ── C3: "should" fails F-PRD-06, quoted; a non-EARS scenario names its closest pattern ──

def test_c3_a_statement_with_should_fails_f_prd_06_quoting_it(repo):
    loose = "The system should write the columns in the order the screen shows them."
    write_change(repo, spec=SPEC_MD.replace(
        "THE system SHALL write the columns in the order the screen shows them.", loose))
    out = validate(repo)
    assert out.returncode == 2, out.stdout[-1500:]
    rows = failed(out, "F-PRD-06")
    assert rows and "FR-02" in rows[0] and '"%s"' % loose in rows[0], out.stdout[-1500:]


def test_c3_a_statement_with_no_binding_verb_fails_f_prd_06(repo):
    write_change(repo, spec=SPEC_MD.replace(
        "THE system SHALL write the columns in the order the screen shows them.",
        "The columns follow the order the screen shows them."))
    out = validate(repo)
    rows = failed(out, "F-PRD-06")
    assert out.returncode == 2 and rows and "FR-02" in rows[0], out.stdout[-1500:]


def test_c3_a_scenario_matching_no_ears_pattern_fails_f_prd_09_naming_the_closest(repo):
    write_change(repo, spec=SPEC_MD.replace(
        "- **THEN** THE system SHALL write the CSV's columns in the order of the screen's columns",
        "- **THEN** the CSV's columns follow the order of the screen's columns"))
    out = validate(repo)
    assert out.returncode == 2, out.stdout[-1500:]
    rows = failed(out, "F-PRD-09")
    assert rows and "AC-03" in rows[0], out.stdout[-1500:]
    assert "closest: event-driven" in rows[0] and "no SHALL" in rows[0], rows[0]
    assert "AC-01" not in rows[0]


def test_c3_an_if_scenario_without_shall_is_told_it_wants_unwanted_behaviour(repo):
    write_change(repo, spec=SPEC_MD.replace(
        "- **THEN** THE system SHALL return a CSV holding only the header row",
        "- **THEN** a CSV holding only the header row comes back"))
    rows = failed(validate(repo), "F-PRD-09")
    assert rows and "AC-02" in rows[0] and "closest: unwanted behaviour" in rows[0], rows


def test_c3_the_prd_branch_names_the_closest_pattern_too(tmp_path):
    prd = tmp_path / "docs" / "daw" / "prd" / "prd-FEAT-009.md"
    prd.parent.mkdir(parents=True)
    suite = open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8").read()
    marker = 'cat > "$VP/docs/daw/prd/prd-FEAT-001.md" <<\'PRDEOF\''
    at = suite.index(marker)
    body = suite[suite.index("\n", at) + 1:suite.index("\nPRDEOF", at)]
    import re
    first_ac = re.search(r"^- AC-01 .*$", body, re.M).group(0)
    prd.write_text(body.replace(first_ac, "- AC-01 (FR-01): WHEN the user logs in, the "
                                          "dashboard opens."), encoding="utf-8")
    out = subprocess.run([sys.executable, VALIDATE_PRD, str(prd), "--tier", "FEATURE"],
                         capture_output=True, text=True, cwd=str(tmp_path))
    rows = failed(out, "F-PRD-09")
    assert rows and "AC-01 (closest: event-driven" in rows[0], out.stdout[-1500:]


# ── C4: the change's template teaches EARS, and #87's check still finds no Gherkin ──

def _read(rel):
    return open(os.path.join(ROOT, rel), encoding="utf-8").read()


def _fences(text):
    import re
    return re.findall(r"```markdown\n(.*?)\n```", text, re.S)


def _change_template():
    """The two fenced files of daw-create-prd's change template: proposal, capability spec."""
    blocks = _fences(_read("skills/daw-create-prd/SKILL.md"))
    proposal = [b for b in blocks if b.startswith("# Change {ticket}")]
    spec = [b for b in blocks if b.startswith("## ADDED Requirements")]
    assert len(proposal) == 1 and len(spec) == 1, "daw-create-prd has no change template"
    return proposal[0], spec[0]


def test_c4_daw_create_prd_writes_the_change_for_a_feature():
    skill = _read("skills/daw-create-prd/SKILL.md")
    assert "spec-format" not in skill  # retired (#101): the change is the only what
    assert "openspec/changes/{ticket-lowercase}-{short-name}/" in skill
    assert "tasks.md" in skill  # it says DEFINE writes none
    proposal, spec = _change_template()
    for heading in ("Why", "Goals", "What Changes", "Out of Scope", "Dependencies",
                    "Risks and Mitigations", "Impact"):
        assert ("\n## %s\n" % heading) in proposal, heading
    assert "| Define loops | 0 |" in proposal
    assert "### Requirement: FR-01 " in spec and "### Requirement: NFR-01 " in spec
    assert "#### Scenario: AC-01 " in spec
    assert "- **WHEN** " in spec and "- **THEN** " in spec and "- **IF** " in spec
    assert "SHALL" in spec


def test_c4_the_template_has_the_shape_the_validator_was_tested_on():
    import re
    proposal, _ = _change_template()
    heads = lambda t: re.findall(r"^## (.+)$", t, re.M)  # noqa: E731
    assert heads(proposal) == heads(PROPOSAL)


def test_c4_the_template_filled_in_passes_the_validator(tmp_path):
    import re
    proposal, spec = _change_template()

    def fill(text):
        text = text.replace("{ticket}", TICKET)
        return re.sub(r"\[([^\[\]]*)\]", lambda m: "the app" if m.group(1) == "system"
                      else "the " + re.sub(r"[^a-z ]", "", m.group(1).lower())[:30] + " 5", text)

    r = tmp_path / "proj"
    r.mkdir()
    write_change(r, proposal=fill(proposal), spec=fill(spec))
    out = validate(r)
    assert out.returncode == 0, out.stdout[-2500:] + out.stderr
    assert not failed(out, "F-PRD-")


def _gwt_check():
    """#87's check, as the suite runs it: the Python between <<'PYGWT' and PYGWT."""
    suite = _read("scripts/verify_install.sh")
    at = suite.index("<<'PYGWT'")
    return suite[suite.index("\n", at) + 1:suite.index("\nPYGWT", at)]


def test_c4_gwt_check_finds_no_given_when_then_in_anything_installed():
    out = subprocess.run([sys.executable, "-c", _gwt_check(), ROOT],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr


def test_c4_gwt_check_would_catch_gherkin_in_the_change_template(tmp_path):
    import shutil
    for top in ("daw", "skills"):
        shutil.copytree(os.path.join(ROOT, top), str(tmp_path / top))
    skill = tmp_path / "skills" / "daw-create-prd" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8").replace(
        "- **WHEN** [trigger]",
        "- Given [context], when [trigger], then [result]", 1), encoding="utf-8")
    out = subprocess.run([sys.executable, "-c", _gwt_check(), str(tmp_path)],
                         capture_output=True, text=True)
    assert out.returncode != 0 and "daw-create-prd" in out.stderr, out.stderr


def test_c4_the_rules_and_skills_say_where_the_what_is():
    for rel in ("skills/daw-validate-prd/SKILL.md", "daw/rules/define.instructions.md",
                "daw/rules/plan.instructions.md", "skills/daw-create-spec/SKILL.md"):
        text = _read(rel)
        assert "openspec/changes/" in text and "proposal.md" in text, rel
    assert "DEFINE and the PRD are unchanged" not in _read("daw/rules/plan.instructions.md")
    rules = _read("daw/rules/validation-rules.instructions.md")
    assert "| Rule | Judges, in the change |" in rules
    table = rules[rules.index("| Rule | Judges, in the change |"):]
    for rule in ("F-PRD-01", "F-PRD-02", "F-PRD-03", "F-PRD-04", "F-PRD-05", "F-PRD-06",
                 "F-PRD-07", "F-PRD-08", "F-PRD-09", "F-PRD-LOOP", "W-PRD-01 to 06"):
        assert ("| `%s` |" % rule in table[:4000]) or ("| %s |" % rule in table[:4000]), rule
    assert os.path.exists(os.path.join(ROOT, "changelog.d", "99.md"))


# ── C5: a THEN that says "works correctly" fails F-PRD-02, quoted ─────────────

def test_c5_a_then_that_works_correctly_fails_f_prd_02_quoting_it(repo):
    vague = "THE system SHALL make sure the export works correctly"
    write_change(repo, spec=SPEC_MD.replace(
        "THE system SHALL return a CSV with one row per invoice the filter shows", vague))
    out = validate(repo)
    assert out.returncode == 2, out.stdout[-1500:]
    rows = failed(out, "F-PRD-02")
    assert rows and "AC-01" in rows[0] and '"%s"' % vague in rows[0], out.stdout[-1500:]


def test_c5_a_scenario_with_no_then_fails_f_prd_02(repo):
    write_change(repo, spec=SPEC_MD.replace(
        "- **THEN** THE system SHALL write the CSV's columns in the order of the screen's columns\n",
        ""))
    rows = failed(validate(repo), "F-PRD-02")
    assert rows and "AC-03 has no THEN" in rows[0], rows


# ── C6: an NFR with no number fails F-PRD-03; an empty Out of Scope fails F-PRD-04 ──

def test_c6_an_nfr_with_no_number_fails_f_prd_03(repo):
    write_change(repo, spec=SPEC_MD.replace(
        "THE system SHALL return an export of 10000 invoices in under 5 seconds at p95.",
        "THE system SHALL return a large export quickly."))
    out = validate(repo)
    rows = failed(out, "F-PRD-03")
    assert out.returncode == 2 and rows and "NFR-01" in rows[0], out.stdout[-1500:]


def test_c6_the_nfr_label_alone_is_not_a_number(repo):
    # `NFR-01` carries digits; the rule asks the statement, never the label.
    write_change(repo, spec=SPEC_MD.replace(
        "### Requirement: NFR-01 Export time\nTHE system SHALL return an export of 10000 "
        "invoices in under 5 seconds at p95.",
        "### Requirement: NFR-01 Export time 2\nTHE system SHALL return a large export quickly."))
    assert failed(validate(repo), "F-PRD-03")


def test_c6_an_empty_out_of_scope_fails_f_prd_04(repo):
    write_change(repo, proposal=PROPOSAL.replace(
        "- Exporting to PDF or to an accounting package.\n", ""))
    out = validate(repo)
    assert out.returncode == 2 and failed(out, "F-PRD-04"), out.stdout[-1500:]


# ── C7: an edit to any file of an approved change drops the define gate ───────

def test_c7_editing_the_capability_spec_drops_the_gate_until_validated_again(repo):
    assert validate(repo).returncode == 0
    assert define_gate(repo) is None
    spec = repo / CHANGE / CAPABILITY
    spec.write_text(spec.read_text(encoding="utf-8").replace("10000", "20000"), encoding="utf-8")
    why = define_gate(repo)
    assert why and CHANGE in why and "validate" in why, why
    out = validate(repo)
    assert out.returncode == 0, out.stdout[-1500:]
    assert define_gate(repo) is None


def test_c7_adding_a_file_to_the_change_drops_the_gate(repo):
    assert validate(repo).returncode == 0
    (repo / CHANGE / "specs" / "billing").mkdir(parents=True)
    (repo / CHANGE / "specs" / "billing" / "spec.md").write_text("## ADDED Requirements\n")
    assert define_gate(repo), "a file added after the approval went unsealed"


def test_c7_the_report_beside_the_proposal_is_not_sealed(repo):
    assert validate(repo).returncode == 0
    (repo / CHANGE / "proposal.validation.md").write_text("rewritten\n")
    assert define_gate(repo) is None


def test_c7_a_symlink_in_the_change_is_refused_by_the_gate(repo, tmp_path):
    assert validate(repo).returncode == 0
    outside = tmp_path / "outside.md"
    outside.write_text("x\n")
    os.symlink(str(outside), str(repo / CHANGE / "notes.md"))
    why = define_gate(repo)
    assert why and "symlink" in why, why


def test_c7_a_prd_on_disk_still_wins_over_a_change(repo):
    assert validate(repo).returncode == 0
    (repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text("# PRD\n")
    why = define_gate(repo)
    assert why and ("prd-%s.md" % TICKET) in why, why


# ── C8: the spec's coverage reads the change's FR and AC ids ─────────────────

def _suite_fixture(marker, tag):
    suite = open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8").read()
    at = suite.index(marker)
    return suite[suite.index("\n", at) + 1:suite.index("\n" + tag, at)]


SPEC_FEAT = _suite_fixture('cat > "$VS/spec-FEAT-001.md" <<\'SPECEOF\'', "SPECEOF").replace(
    "| PRD | docs/daw/prd/prd-FEAT-001.md |\n", "").replace(
    "test_email_invalido_devuelve_422 — email con formato invalido",
    "test_email_invalido_devuelve_422 — validates AC-04")


def linked(spec, change=CHANGE):
    head, sep, rest = spec.partition("\n\n")
    return "%s\n\n**OpenSpec change:** `%s`\n%s%s" % (head, change, sep, rest)


def validate_spec(repo, text, *extra):
    path = repo / "docs" / "daw" / "specs" / ("spec-%s.md" % TICKET)
    path.write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, VALIDATE_SPEC, str(path), "--tier", "FEATURE"]
                          + list(extra), capture_output=True, text=True, cwd=str(repo))


def test_c8_a_spec_missing_fr_02_and_ac_03_of_the_change_fails_naming_them(repo):
    out = validate_spec(repo, linked(SPEC_FEAT))
    assert out.returncode == 2, out.stdout[-2000:]
    r01 = failed(out, "F-SPEC-01")
    assert r01 and "FR-02" in r01[0] and "FR-01" not in r01[0], out.stdout[-2000:]
    r02 = failed(out, "F-SPEC-02")
    assert r02 and "AC-03" in r02[0], out.stdout[-2000:]
    assert "AC-01" not in r02[0] and "AC-04" not in r02[0], r02[0]
    assert "✅ F-SPEC-OS-01" in out.stdout, out.stdout[-2000:]


def test_c8_covering_fr_02_and_ac_03_clears_both_rules(repo):
    full = SPEC_FEAT.replace("| FR-01 | Block 1 |", "| FR-01 | Block 1 |\n| FR-02 | Block 1 |") \
        .replace("- [ ] test_form_visible — validates AC-01",
                 "- [ ] test_form_visible — validates AC-01\n- [ ] test_columnas — validates AC-03")
    out = validate_spec(repo, linked(full))
    assert "✅ F-SPEC-01" in out.stdout and "✅ F-SPEC-02" in out.stdout, out.stdout[-2000:]


def test_c8_a_spec_naming_another_tickets_change_fails_f_spec_os_01(repo):
    write_change(repo, change="openspec/changes/feat-002-other")
    out = validate_spec(repo, linked(SPEC_FEAT, change="openspec/changes/feat-002-other"))
    rows = failed(out, "F-SPEC-OS-01")
    assert out.returncode == 2 and rows and CHANGE in rows[0], out.stdout[-2000:]


def test_c8_an_explicit_prd_still_wins(repo):
    prd = repo / "docs" / "daw" / "prd" / "other-FEAT-001.md"
    prd.write_text("- FR-01: x\n- AC-01 (FR-01): WHEN x, THE system SHALL y.\n"
                   "- AC-02 (FR-01): IF x, THEN THE system SHALL y.\n")
    out = validate_spec(repo, linked(SPEC_FEAT), "--prd", str(prd))
    assert "✅ F-SPEC-01" in out.stdout and "✅ F-SPEC-02" in out.stdout, out.stdout[-2000:]


def test_c8_what_of_reads_the_change_and_falls_back_to_the_prd(repo, tmp_path):
    daw_change = _change_module()
    what, source = daw_change.what_of(str(repo), TICKET)
    assert source == CHANGE
    assert [i["id"] for i in what["FR"]] == ["FR-01", "FR-02"]
    assert [i["id"] for i in what["NFR"]] == ["NFR-01"]
    assert [i["id"] for i in what["AC"]] == ["AC-01", "AC-02", "AC-03", "AC-04"]
    assert what["AC"][2]["fr"] == "FR-02"
    old = tmp_path / "old"
    (old / "docs" / "daw" / "prd").mkdir(parents=True)
    (old / "docs" / "daw" / "prd" / "prd-FEAT-007.md").write_text(
        "- FR-01: x\n- NFR-01: 3 s\n- AC-01 (FR-01): WHEN x, THE system SHALL y.\n")
    what, source = daw_change.what_of(str(old), "FEAT-007")
    assert source.endswith("prd-FEAT-007.md")
    assert [i["id"] for k in ("FR", "NFR", "AC") for i in what[k]] == ["FR-01", "NFR-01", "AC-01"]


# ── C9: VERIFY holds the report to the change's ACs ──────────────────────────

TWO_ACS = without_scenario(without_scenario(SPEC_MD, "AC-04"), "AC-03").replace(
    "### Requirement: FR-02 Keep the columns of the screen\n"
    "THE system SHALL write the columns in the order the screen shows them.\n\n", "")


def verify(repo, body, *extra):
    report = repo / "docs" / "daw" / "reports" / ("verify-%s.md" % TICKET)
    report.write_text(body, encoding="utf-8")
    return subprocess.run([sys.executable, VALIDATE_VERIFY, str(report), "--tier", "FEATURE"]
                          + list(extra), capture_output=True, text=True, cwd=str(repo))


REPORT = """# Verify FEAT-001

| AC | Test | Result |
|---|---|---|
| AC-01 | test_export_filtered | ✅ PASS |
"""


def test_c9_a_report_passing_only_ac_01_fails_f_ver_01_naming_ac_02(repo):
    write_change(repo, spec=TWO_ACS)
    daw_change = _change_module()
    what, _ = daw_change.what_of(str(repo), TICKET)
    assert [i["id"] for i in what["AC"]] == ["AC-01", "AC-02"]
    out = verify(repo, REPORT)
    rows = failed(out, "F-VER-01")
    assert rows and "AC-02" in rows[0] and "AC-01" not in rows[0], out.stdout[-2000:] + out.stderr


def test_c9_a_report_passing_both_clears_f_ver_01(repo):
    write_change(repo, spec=TWO_ACS)
    out = verify(repo, REPORT + "| AC-02 | test_export_empty | ✅ PASS |\n")
    assert "✅ F-VER-01" in out.stdout and "the change" in out.stdout, out.stdout[-2000:]


def test_c9_two_changes_for_the_ticket_are_not_read_as_no_criteria(repo):
    write_change(repo, change="openspec/changes/feat-001-other")
    out = verify(repo, REPORT)
    rows = failed(out, "F-VER-01")
    assert rows and "exactly one" in rows[0], out.stdout[-2000:]


# ── C11: every moved rule has a fault the suite catches, and the totals are pinned ──

MOVED = ("F-PRD-01", "F-PRD-02", "F-PRD-03", "F-PRD-04", "F-PRD-05", "F-PRD-06", "F-PRD-09",
         "F-PRD-LOOP", "W-PRD-04", "F-SPEC-OS-01", "F-VER-01")


def _mutations():
    mod = _load("mutate_osd", "scripts/mutate.py")
    return mod.MUTATIONS


def test_c11_every_moved_rule_has_a_mutation_and_a_suite_check():
    labels = [label for label, _ in _mutations() if "(#99)" in label]
    suite = open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8").read()
    assert "<<'PYOSD'" in suite and "osd ver && ok" in suite, "the suite has no #99 block"
    block = suite[suite.index("<<'PYOSD'"):suite.index("osd ver && ok")]
    for rule in MOVED:
        assert any(rule in label for label in labels), "no #99 mutation for " + rule
    for what in ("seal", "receipt", "two OpenSpec changes", "digits alone", "spec's coverage",
                 "takes over the what"):
        assert any(what in label for label in labels), "no #99 mutation for the " + what
    for rule in ("F-PRD-01", "F-PRD-02", "F-PRD-03", "F-PRD-04", "F-PRD-05", "F-PRD-06",
                 "F-PRD-09", "F-PRD-LOOP", "W-PRD-04"):
        assert ("osd %s" % {"F-PRD-LOOP": "loop", "W-PRD-04": "w04"}.get(
            rule, "f" + rule[-2:])) in suite, "no suite line for " + rule
    assert "validate_prd.py" in block and "validate_spec.py" in block and "validate_verify.py" in block


def test_c11_the_suite_pins_the_new_totals():
    import re
    suite = open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8").read()
    totals = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "suite_totals.py")],
                            capture_output=True, text=True).stdout
    pinned = int(re.search(r"^mutations (\d+)$", totals, re.M).group(1))
    assert pinned == len(_mutations()), (pinned, len(_mutations()))
    checks = int(re.search(r"^checks (\d+)$", totals, re.M).group(1))
    lines = re.findall(r"^osd \w+ && ok ", suite, re.M)
    assert len(lines) == 18 and checks >= 722, (len(lines), checks)


# The define gate gives a PRD on disk priority over a change; the what that
# PLAN and VERIFY read through `what_of` follows the same rule, so a change
# dropped in beside a sealed PRD cannot take over coverage.

BESIDE_PRD = ("- FR-01: x\n- FR-07: the one only the PRD has\n- NFR-01: 3 s\n"
              "- AC-01 (FR-01): WHEN x, THE system SHALL y.\n"
              "- AC-07 (FR-07): WHEN z, THE system SHALL w.\n")


def test_c8_a_prd_on_disk_wins_over_a_change_in_what_of(repo):
    (repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text(BESIDE_PRD)
    daw_change = _change_module()
    assert daw_change.define_change(str(repo), TICKET) is None
    what, source = daw_change.what_of(str(repo), TICKET)
    assert source.endswith("prd-%s.md" % TICKET), source
    assert [i["id"] for i in what["FR"]] == ["FR-01", "FR-07"]
    assert define_gate(repo) is not None and "PRD" in define_gate(repo)


def test_c8_a_prd_on_disk_wins_over_a_change_in_the_spec_s_coverage(repo):
    (repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text(BESIDE_PRD)
    out = validate_spec(repo, linked(SPEC_FEAT))
    rows = failed(out, "F-SPEC-01")
    assert rows and "FR-07" in rows[0] and "the PRD" in rows[0], out.stdout[-2000:]


def test_c9_a_prd_on_disk_wins_over_a_change_in_f_ver_01(repo):
    (repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text(BESIDE_PRD)
    out = verify(repo, REPORT + "".join("| AC-0%d | test_%d | ✅ PASS |\n" % (n, n)
                                        for n in (2, 3, 4)))
    rows = failed(out, "F-VER-01")
    assert rows and "AC-07" in rows[0], out.stdout[-2000:] + out.stderr
