"""#118: the blocks of a FEATURE spec say what they depend on, in a line code
reads, and `validate_spec.py` checks the order they make.

Every test writes a Spec and its PRD to a temporary git repository and runs the
validator as a subprocess, the way the skill runs it. No network, no model.
"""
import glob
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "daw", "scripts", "validate_spec.py")

PRD = """# PRD T-1

## Functional Requirements
- FR-01: El sistema debe exponer una entrada.

## Acceptance Criteria
- AC-01 (FR-01): WHEN un usuario la llama, THE sistema SHALL responder.
"""

HEAD = """# Spec T-1: Demo

| Field | Value |
|-------|-------|
| Ticket | T-1 |
| Tier | FEATURE |

## Coverage: PRD → blocks
| Requirement | Covered by |
|---|---|
| FR-01 | Block 1 |

## Facts about the code
None — nothing here rests on existing code.
"""

BLOCK = """
## Block {n} — part {n}

{depends}

**Files**
{files}

**Logic**
Implements FR-01.

**Error handling**
- None — this block has no failure of its own.

**Required tests**
- [ ] test_part_{n} — validates AC-01

**Completion criterion**
Its test passes.
"""

PROSE = "\n## Dependencies between blocks\nBlock 2 goes after Block 1.\n"

FIX = """# Fix-plan T-1: Demo

| Field | Value |
|-------|-------|
| Ticket | T-1 |
| Tier | FIX |

## Problem
It fails.

## Root cause
A missing guard.

## Solution — steps
1. `src/a.py:4` — add the guard.
2. `src/a.py:9` — use it.

{deps}
## Facts about the code
None — the example's code is not here.

## Error handling
- the value is missing — the guard refuses it.

## Tests
- [ ] **Regression test** — a missing value is refused: fails before, passes after.

## Rollback plan
- Steps: trivial: revert the commit
"""


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = tmp_path / "repo"
    (root / "docs" / "daw" / "prd").mkdir(parents=True)
    (root / "docs" / "daw" / "specs").mkdir()
    (root / "docs" / "daw" / "prd" / "prd-T-1.md").write_text(PRD, encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "fixture")):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    return root


def block(n, depends="none", files=None, line="**Depends on:** %s"):
    listed = ["src/part%d.py" % n] if files is None else files
    return BLOCK.format(n=n, depends="" if depends is None else line % depends,
                        files="\n".join("- `%s` — what it does" % f for f in listed))


def spec(*blocks, tail=""):
    return HEAD + "".join(blocks) + tail


def validate(repo, text, *extra, tier="FEATURE"):
    name = "spec-T-1.md" if tier == "FEATURE" else "fix-T-1.md"
    path = repo / "docs" / "daw" / "specs" / name
    path.write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, SCRIPT, str(path), "--tier", tier, "--prd",
                           str(repo / "docs" / "daw" / "prd" / "prd-T-1.md"), *extra],
                          capture_output=True, text=True, cwd=str(repo))


def row(r, rule, mark="❌"):
    """The one row of `rule` that carries `mark`, or None."""
    rows = [ln for ln in r.stdout.splitlines() if ln.strip().startswith(mark) and rule + ":" in ln]
    assert len(rows) <= 1, rows
    return rows[0] if rows else None


def refused(r):
    return [ln for ln in r.stdout.splitlines() if ln.strip().startswith("❌")]


def receipts(repo):
    return sorted(glob.glob(str(repo / ".daw-sessions" / "spec-validated-*")))


def body(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


# ── C1: a dependency on a block that is not there, and a cycle ───────────────

def test_c1_a_dependency_on_a_block_that_does_not_exist_fails_f_spec_17_naming_it(repo):
    r = validate(repo, spec(block(1), block(2, "5")))
    said = row(r, "F-SPEC-17")
    assert r.returncode == 2 and said, r.stdout[-1500:] + r.stderr[-500:]
    assert "Block 2" in said and "Block 5" in said, said
    assert row(r, "F-SPEC-18", "✅"), r.stdout[-1500:]
    assert receipts(repo) == [], "a spec with a lost dependency earned a receipt"


def test_c1_a_cycle_fails_f_spec_18_and_prints_it(repo):
    r = validate(repo, spec(block(1, "2"), block(2, "1")))
    said = row(r, "F-SPEC-18")
    assert r.returncode == 2 and said and "1 → 2 → 1" in said, r.stdout[-1500:]
    assert row(r, "F-SPEC-17", "✅"), r.stdout[-1500:]
    assert receipts(repo) == []


@pytest.mark.parametrize("depends, path", [
    (("1", "none", "none"), "1 → 1"),
    (("none", "3", "2"), "2 → 3 → 2"),
    (("2", "3", "1"), "1 → 2 → 3 → 1"),
    (("2, 3", "3", "1"), "1 → 3 → 1")])
def test_c1_a_cycle_of_any_length_is_named(repo, depends, path):
    r = validate(repo, spec(*(block(n, d) for n, d in enumerate(depends, 1))))
    said = row(r, "F-SPEC-18")
    assert said and (" %s:" % path) in said, r.stdout[-1500:]


def test_c1_a_block_number_declared_twice_fails_f_spec_17(repo):
    r = validate(repo, spec(block(1), block(1, files=["src/other.py"]), block(2, "1")))
    said = row(r, "F-SPEC-17")
    assert said and "Block 1" in said and "more than once" in said, r.stdout[-1500:]


@pytest.mark.parametrize("line", ["**Depends on:** %s", "Depends on: %s", "**Depends on**: %s"])
@pytest.mark.parametrize("value", ["1", "Block 1", "1, 2"])
def test_c1_a_sound_order_passes_and_the_receipt_counts_the_blocks(repo, line, value):
    r = validate(repo, spec(block(1, line=line), block(2, line=line), block(3, value, line=line)))
    assert r.returncode == 0 and not refused(r), r.stdout[-1500:] + r.stderr[-500:]
    for rule in ("F-SPEC-11", "F-SPEC-17", "F-SPEC-18"):
        assert row(r, rule, "✅"), rule
    got = receipts(repo)
    assert len(got) == 1 and "depends: 3\n" in body(got[0]), got


@pytest.mark.parametrize("value", [None, "", "the first one", "1 and 2", "none, 1", "-1"])
def test_c1_a_block_with_no_readable_line_fails_f_spec_11_naming_it(repo, value):
    r = validate(repo, spec(block(1), block(2, value), tail=PROSE))
    said = row(r, "F-SPEC-11")
    assert r.returncode == 2 and said, r.stdout[-1500:]
    assert "Block 2" in said and "Block 1 (" not in said and "**Depends on:** none" in said, said
    assert receipts(repo) == [], "the prose section still stands for the line"


def test_c1_two_lines_in_one_block_are_no_order(repo):
    r = validate(repo, spec(block(1), block(2, line="Depends on: none\n**Depends on:** %s",
                                            depends="1")))
    said = row(r, "F-SPEC-11")
    assert said and "Block 2" in said and "2 `Depends on:` lines" in said, r.stdout[-1500:]


def test_c1_a_line_after_the_block_is_not_the_blocks(repo):
    r = validate(repo, spec(block(1, None), tail="\n## Notes\n\nDepends on: none\n"))
    assert row(r, "F-SPEC-11"), r.stdout[-1500:]


def test_c1_a_fix_plan_keeps_its_prose_and_the_new_rules_do_not_apply(repo):
    r = validate(repo, FIX.format(deps="## Dependencies between steps\nNone.\n"), tier="FIX")
    assert r.returncode == 0 and row(r, "F-SPEC-11", "✅"), r.stdout[-1500:] + r.stderr[-300:]
    assert "F-SPEC-17…19 do not apply" in r.stdout, r.stdout[-1500:]
    got = receipts(repo)
    assert len(got) == 1 and "depends:" not in body(got[0])
    r = validate(repo, FIX.format(deps=""), tier="FIX")
    assert r.returncode == 2 and row(r, "F-SPEC-11"), r.stdout[-1500:]


def approved_before(repo, name="spec-T-1.md"):
    """A `spec` receipt as validate_spec.py wrote it before #118."""
    folder = repo / ".daw-sessions"
    folder.mkdir(exist_ok=True)
    path = folder / "spec-validated-0123456789ab"
    path.write_text("%s\ntier: FEATURE\nfacts: none\n" % name, encoding="utf-8")
    return str(path)


def test_c1_a_spec_approved_before_keeps_the_prose_rule_and_its_receipt(repo):
    old = approved_before(repo)
    text = spec(block(1, None), block(2, None), tail=PROSE)
    r = validate(repo, text)
    assert r.returncode == 0 and not refused(r), r.stdout[-1500:]
    assert "approved before its blocks declared" in r.stdout, r.stdout[-1500:]
    written = [p for p in receipts(repo) if p != old]
    assert len(written) == 1
    assert body(written[0]) == "spec-T-1.md\ntier: FEATURE\nfacts: none\n"
    # `daw verify` recomputes it with --check: the same receipt, field by field.
    r = validate(repo, text, "--check")
    line = next(l for l in r.stdout.splitlines() if l.startswith("Receipt-check: "))
    assert r.returncode == 0 and '"depends": null' in line and '"facts": "none"' in line, line
    r = validate(repo, spec(block(1, None)))
    assert row(r, "F-SPEC-11"), "an old spec no longer owes its prose section"


def test_c1_the_receipt_of_another_ticket_does_not_make_this_one_old(repo):
    approved_before(repo, name="spec-T-2.md")
    assert row(validate(repo, spec(block(1, None), tail=PROSE)), "F-SPEC-11")


def test_c1_a_new_spec_validated_again_stays_new(repo):
    assert validate(repo, spec(block(1))).returncode == 0
    r = validate(repo, spec(block(1, None), tail=PROSE))
    assert r.returncode == 2 and row(r, "F-SPEC-11"), r.stdout[-1500:]


# ── C2: two blocks that may run at once never list the same file ─────────────

def test_c2_two_independent_blocks_with_one_file_fail_naming_both_and_the_file(repo):
    r = validate(repo, spec(block(1, files=["src/a.py", "src/b.py"]), block(2, files=["src/a.py"])))
    said = row(r, "F-SPEC-19")
    assert r.returncode == 2 and said, r.stdout[-1500:] + r.stderr[-500:]
    assert "Block 1" in said and "Block 2" in said and "`src/a.py`" in said, said
    assert "src/b.py" not in said, said
    assert receipts(repo) == []


@pytest.mark.parametrize("other", ["./src/a.py", "src//a.py", "src/x/../a.py", "src\\a.py"])
def test_c2_another_spelling_of_the_path_is_the_same_file(repo, other):
    r = validate(repo, spec(block(1, files=["src/a.py"]), block(2, files=[other])))
    assert row(r, "F-SPEC-19") and "`src/a.py`" in row(r, "F-SPEC-19"), r.stdout[-1500:]


@pytest.mark.parametrize("second, third", [("1", "1"), ("1", "2")])
def test_c2_a_file_shared_in_order_passes_also_through_another_block(repo, second, third):
    files = (["src/a.py"], ["src/b.py"], ["src/a.py"])
    r = validate(repo, spec(block(1, files=files[0]), block(2, second, files=files[1]),
                            block(3, third, files=files[2])))
    assert r.returncode == 0 and row(r, "F-SPEC-19", "✅"), r.stdout[-1500:]


def test_c2_two_blocks_that_only_share_a_dependency_still_run_at_once(repo):
    r = validate(repo, spec(block(1), block(2, "1", files=["src/a.py"]),
                            block(3, "1", files=["src/a.py"])))
    said = row(r, "F-SPEC-19")
    assert said and "Block 2" in said and "Block 3" in said, r.stdout[-1500:]


@pytest.mark.parametrize("depends", [("none", "9"), ("2", "1"), ("none", None)])
def test_c2_with_no_sound_order_the_rule_says_it_was_not_run(repo, depends):
    r = validate(repo, spec(*(block(n, d, files=["src/a.py"]) for n, d in enumerate(depends, 1))))
    rows = [ln for ln in r.stdout.splitlines() if "F-SPEC-19" in ln]
    assert len(rows) == 1 and rows[0].strip().startswith("·") and "not run" in rows[0], rows
