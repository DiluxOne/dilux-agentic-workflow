"""#102 C11: the legacy state file is named in one place.

Every hook, script, adapter and document asks `daw_state.resolve(root)` where
the state is, so the legacy file's name appears only in the resolver, in the
legacy handling and in the legacy documentation. A stray literal is a path that
judges the wrong file once a ticket's state lives on its branch.
"""
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LITERAL = ".daw-" + "state.json"
MARK = "daw:legacy-state"
SHIPPED = ("daw/", "adapters/", "skills/", "agents/", "docs/", "install.sh", "uninstall.sh")
ALLOWED = {
    "daw/scripts/daw_state.py",
    "daw/scripts/migrate_legacy.py",
    "docs/LEGACY-STATE.md",
}


def tracked():
    out = subprocess.run(["git", "-C", ROOT, "ls-files", "-z", "--", *SHIPPED],
                         capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p]


def strays(files):
    found = []
    for rel in files:
        if rel in ALLOWED:
            continue
        path = os.path.join(ROOT, rel)
        try:
            with open(path, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        for n, line in enumerate(lines, 1):
            if LITERAL in line and MARK not in line:
                found.append("%s:%d: %s" % (rel, n, line.strip()))
    return found


def test_no_stray_legacy_literal():
    found = strays(tracked())
    assert not found, ("the legacy state file is named outside the resolver, the "
                       "legacy handling and its documentation:\n" + "\n".join(found))


def test_the_legacy_documentation_exists():
    assert os.path.isfile(os.path.join(ROOT, "docs", "LEGACY-STATE.md"))


def test_the_check_sees_a_stray(tmp_path):
    """The check is not vacuous: an unmarked literal in a shipped file is found."""
    probe = os.path.join("docs", "PROBE-LITERAL.md")
    full = os.path.join(ROOT, probe)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write("reads %s\n" % LITERAL)
    try:
        assert strays([probe]) == ["%s:1: reads %s" % (probe, LITERAL)]
    finally:
        os.remove(full)
    assert strays(["daw/scripts/daw_state.py"]) == []
