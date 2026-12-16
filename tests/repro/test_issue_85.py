"""Issue #85: F-PRD-02 must not prescribe Given/When/Then while F-PRD-09 enforces EARS."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "daw" / "rules" / "validation-rules.instructions.md"
GWT = re.compile(r"given\b.{0,80}\bwhen\b.{0,80}\bthen\b", re.I)


def _row(rule_id):
    for line in RULES.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"| {rule_id} |"):
            return line
    raise AssertionError(f"{rule_id} row not found")


def test_f_prd_02_names_f_prd_09_for_the_shape_and_prescribes_no_given_when_then():
    row = _row("F-PRD-02")
    assert "F-PRD-09" in row, row
    assert not GWT.search(row), row


def test_no_installed_rule_skill_or_agent_prescribes_given_when_then_for_an_ac():
    found = []
    for folder in ("daw", "skills", "agents"):
        for path in (ROOT / folder).rglob("*.md"):
            for line in path.read_text(encoding="utf-8").splitlines():
                if (
                    GWT.search(line)
                    and re.search(r"\b(AC|acceptance criteri)", line, re.I)
                    and re.search(r"\b(must|pattern|follow)", line, re.I)
                ):
                    found.append(f"{path.relative_to(ROOT)}: {line[:120]}")
    assert not found, found
