"""#260, C3: the cause of a BUG names the files, and what it owes follows from them.

`docs/daw/specs/rca-<ID>.md` has a `## Files` heading with one item per file,
`- <path>`. `daw_steps.of_ticket` reads it, so a BUG in an authentication path
owes the threat model also when it has no Spec; and then `validate_threat.py`
checks the model against that cause, by F-TM-06.
"""
import importlib.util
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
RCA = "docs/daw/specs/rca-FIX-007.md"
THREAT = "docs/daw/security/threat-FIX-007.md"


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_bug_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


S = _load("test_steps")                 # a ticket and its documents, read rather than copied
repo = S.repo


def cause(repo, *lines, heading="## Files"):
    S.write(repo, RCA, "# RCA FIX-007: It fails\n\n## Root cause\nAn empty name is taken.\n\n"
            "%s\n%s\n\n## Goals\n- It is refused.\n" % (heading, "\n".join(lines)))


# ── C3: a bug in an authentication path also owes the threat model ───────────

def test_c3_a_bug_whose_cause_names_an_authentication_path_owes_the_threat_model(repo):
    state = S.ticket(repo, "BUG", "DEFINE")
    cause(repo, "- src/auth/login.py", "- tests/test_login.py")
    rows = S.of(repo, state)
    assert S.names(rows) == S.every("BUG")
    threat = S.by_step(rows)["threat"]
    assert threat["path"] == "src/auth/login.py" and threat["rule"].startswith("sensitive: ")
    # The next phase asks again, and the answer is the same with no Spec to add to it.
    assert S.of(repo, dict(state, phase="PLAN")) == rows


def test_c3_a_bug_whose_cause_names_plain_code_does_not(repo):
    state = S.ticket(repo, "BUG", "PLAN")
    cause(repo, "- src/list.py", "- tests/test_list.py")
    assert S.names(S.of(repo, state)) == ["cause", "test-first", "bug-test", "sast", "commit", "pr"]


@pytest.mark.parametrize("lines, heading, why", [
    (["- src/list.py"], "## The files", "no file is named under `## Files` in " + RCA),
    (["- src/list.py"], "### Files", "no file is named under `## Files` in " + RCA),
    ([], "## Files", "no file is named under `## Files` in " + RCA),
    (["- src/list.py", "src/auth.py"], "## Files", "not `- <path>`: src/auth.py"),
    (["* src/list.py"], "## Files", "not `- <path>`: * src/list.py"),
    (["- src/list.py", "- `src/auth.py` and more"], "## Files", "not `- <path>`"),
    (["- src/list.py", "### Later", "- src/auth.py"], "## Files", "not `- <path>`: ### Later")])
def test_a_cause_that_does_not_say_its_files_owes_every_step(repo, lines, heading, why):
    # The box names a file of its own: it does not stand in for the cause's.
    state = S.ticket(repo, "BUG", "DEFINE", files=["docs/a.md"])
    cause(repo, *lines, heading=heading)
    S.owes_everything(S.of(repo, state), "BUG", why)


def test_a_path_of_the_cause_that_nobody_can_judge_owes_every_step_by_its_name(repo):
    state = S.ticket(repo, "BUG", "DEFINE")
    cause(repo, "- ../other/list.py")
    rows = S.of(repo, state)
    assert S.names(rows) == S.every("BUG")
    assert all("`../other/list.py` cannot be judged" in r["rule"] for r in rows)


# ── F-TM-06, against the cause when there is no Spec ─────────────────────────

def model(repo, *components, spec_row=None):
    """The threat model of `components`, filled in as the skill asks."""
    stride = "\n".join("### `%s`\n" % c + "\n".join("- **%s:** the name is checked first." % s for s in (
        "Spoofing", "Tampering", "Repudiation", "Information Disclosure", "Denial of Service",
        "Elevation of Privilege")) + "\n" for c in components)
    S.write(repo, THREAT, "# Threat model FIX-007\n\n| Field | Value |\n|---|---|\n"
            "| Ticket | FIX-007 |\n%s\n## Components\n| Component | Source |\n|---|---|\n%s\n\n"
            "## Trust boundaries\n- Browser → server: the name.\n\n## STRIDE analysis\n%s\n"
            "## Risks and mitigations\n| ID | Risk | Mitigation |\n|---|---|---|\n"
            "| R-01 | An empty name | It is refused |\n\n## Supply chain\nNo new dependency.\n"
            % ("| Spec | %s |\n" % spec_row if spec_row else "",
               "\n".join("| `%s` | the cause |" % c for c in components), stride))


def judged(repo, tier="BUG", *more):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate_threat.py"), THREAT,
                        "--tier", tier, "--check", *more], capture_output=True, text=True,
                       cwd=str(repo))
    row = re.search(r"^.*F-TM-06: .*$", r.stdout, re.M)
    assert row, r.stdout + r.stderr
    others = [ln for ln in r.stdout.splitlines() if "❌ F-" in ln and "F-TM-06" not in ln]
    assert others == [] and (r.returncode == 0) is ("✅" in row.group(0)), r.stdout
    return row.group(0)


@pytest.mark.parametrize("row", [None, RCA, "docs/daw/specs/fix-FIX-007.md"])
def test_the_model_of_a_bug_with_no_spec_is_checked_against_its_cause(repo, row):
    cause(repo, "- src/auth/login.py", "- src/auth/session.py")
    model(repo, "src/auth/login.py", spec_row=row)
    said = judged(repo)
    assert "✅" in said and "1 of the 2 file(s)" in said and RCA in said
    model(repo, "src/app.py", spec_row=row)
    said = judged(repo)
    assert "❌" in said and "src/auth/login.py" in said and RCA in said


def test_a_cause_that_names_no_file_checks_no_model(repo):
    cause(repo, "- src/auth/login.py", heading="## Scope")
    model(repo, "src/auth/login.py")
    said = judged(repo)
    assert "❌" in said and "no file is named under `## Files`" in said
    (repo / RCA).unlink()
    assert "❌" in judged(repo)


def test_with_a_spec_it_is_checked_against_the_spec_unless_it_names_the_cause(repo):
    """A model that passed against the cause is judged again once there is a Spec."""
    cause(repo, "- src/auth/login.py")
    model(repo, "src/auth/login.py")
    assert "✅" in judged(repo)
    plan = "docs/daw/specs/fix-FIX-007.md"
    S.write(repo, plan, "# Fix-plan\n\n## Solution\n1. In `src/auth/session.py`, check it.\n")
    said = judged(repo)
    assert "❌" in said and "cites nothing from the spec" in said
    model(repo, "src/auth/login.py", spec_row=RCA)
    assert "✅" in judged(repo)
    # A Spec given by name is the one it is checked against, whatever the row says.
    assert "❌" in judged(repo, "BUG", "--spec", plan)
    assert "the spec could not be read" in judged(repo, "BUG", "--spec", "docs/gone.md")


@pytest.mark.parametrize("tier", ["FIX", "TASK"])
def test_only_a_bug_falls_back_to_its_cause(repo, tier):
    """An old FIX, and the types whose files no cause names, are judged as before."""
    cause(repo, "- src/auth/login.py")
    model(repo, "src/auth/login.py")
    assert "the spec could not be read" in judged(repo, tier)
