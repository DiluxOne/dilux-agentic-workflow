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
    """The shipped files: git's list when this is a checkout, else a walk of
    the same paths (the test also runs in a tree that is not a repository)."""
    r = subprocess.run(["git", "-C", ROOT, "ls-files", "-z", "--", *SHIPPED],
                       capture_output=True, text=True)
    if r.returncode == 0 and r.stdout:
        return [p for p in r.stdout.split("\0") if p]
    found = []
    for top in SHIPPED:
        full = os.path.join(ROOT, top)
        if os.path.isfile(full):
            found.append(top)
            continue
        for base, dirs, files in os.walk(full):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            found += [os.path.relpath(os.path.join(base, f), ROOT).replace(os.sep, "/")
                      for f in files]
    return found


def test_the_list_holds_the_shipped_files():
    files = tracked()
    assert "install.sh" in files and "daw/scripts/daw_state.py" in files


def strays(files, root=ROOT):
    found = []
    for rel in files:
        if rel in ALLOWED:
            continue
        path = os.path.join(root, rel)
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
    """The check is not vacuous: an unmarked literal in a shipped file is found,
    a marked one and the resolver are not. Written in a scratch tree, never in
    this checkout (which may be read-only)."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "daw" / "scripts").mkdir(parents=True)
    (tmp_path / "docs" / "PROBE.md").write_text("reads %s\n" % LITERAL)
    (tmp_path / "install.sh").write_text("X=%s  # %s\n" % (LITERAL, MARK))
    (tmp_path / "daw" / "scripts" / "daw_state.py").write_text("L = %r\n" % LITERAL)
    files = ["docs/PROBE.md", "install.sh", "daw/scripts/daw_state.py"]
    assert strays(files, str(tmp_path)) == ["docs/PROBE.md:1: reads %s" % LITERAL]
