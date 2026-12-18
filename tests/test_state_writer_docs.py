"""#102: the always-loaded method names the one writer of a ticket's state.

The pre hook refuses every Write or Edit inside `daw/tickets/`, so a rule that
still tells the model to copy the helper's output into a `Write` (or to compose
one by hand as a fallback) sends it into a refusal on every transition. Such an
instruction may remain only where it is scoped to the legacy file.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = ("daw/orchestrator.md", "docs/DEVELOPMENT.md")
# The instructions that make the model write the state itself.
HAND_WRITE = re.compile(
    r"stdout into a `Write`"
    r"|`Write`\s*\(fallback\)"
    r"|Fallback:[^.]{0,60}`Write`"
    r"|in a single `Write`"
    r"|actual write is done by the model",
    re.IGNORECASE)


def blocks(text):
    """Paragraphs and list items, so a sentence is judged with its scope."""
    out, cur = [], []
    for line in text.splitlines():
        if not line.strip() or re.match(r"\s*(\d+\.|[-*])\s", line):
            if cur:
                out.append("\n".join(cur))
            cur = [line] if line.strip() else []
        else:
            cur.append(line)
    if cur:
        out.append("\n".join(cur))
    return out


def hand_writes(text):
    return [b for b in blocks(text)
            if HAND_WRITE.search(b) and "legacy" not in b.lower()]


def test_no_unscoped_instruction_to_write_the_state_by_hand():
    found = []
    for rel in DOCS:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            found += ["%s: %s" % (rel, b.strip()[:120]) for b in hand_writes(fh.read())]
    assert not found, "\n".join(found)


def test_the_orchestrator_names_the_writer():
    with open(os.path.join(ROOT, "daw/orchestrator.md"), encoding="utf-8") as fh:
        text = fh.read()
    assert "--write" in text


def test_the_check_sees_an_unscoped_hand_write():
    bad = ("4. Transitioning? Run transition.py and copy its\n"
           "   stdout into a `Write`. Fallback: a full-file `Write`.\n")
    assert hand_writes(bad)
    assert not hand_writes(bad.replace("Transitioning?", "Transitioning a legacy ticket?"))
