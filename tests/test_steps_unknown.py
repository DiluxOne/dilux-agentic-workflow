"""#258, C5: a path nobody can judge owes every step, and the reason names it.

The contract of `daw_steps.owed` (`daw/scripts/daw_steps.py`): the order of the
steps; every step for a path that no rule knows, that is absolute, that holds
`..` or that is unreadable, with `cause` and `bug-test` only for a BUG; and
that it is pure. What the disk says of a path (a folder, a link) is a fact the
command gives, `facts_of`.
"""
import builtins
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
MODULE = os.path.join(SCRIPTS, "daw_steps.py")
RULES = os.path.join(ROOT, "daw", "rules", "path-rules.json")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

TYPES = ("FEAT", "BUG", "DOC", "TASK")
ORDER = ["cause", "change", "spec", "threat", "test-first", "bug-test", "sast", "verify",
         "commit", "pr"]
EVERY = {type_: [s for s in ORDER if type_ == "BUG" or s not in ("cause", "bug-test")]
         for type_ in TYPES}


@pytest.fixture(scope="module")
def steps():
    assert os.path.isfile(MODULE), "daw/scripts/daw_steps.py is not there"
    assert os.path.isfile(RULES), "daw/rules/path-rules.json is not there"
    import daw_steps
    return daw_steps


@pytest.fixture(scope="module")
def rules(steps):
    return steps.rules_of(None)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    home, r = tmp_path / "home", tmp_path / "proj"
    home.mkdir()
    r.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return r


def owes_everything(steps, rows, type_, path, why):
    """Every step of `type_`, each row with the path and the reason."""
    assert [r["step"] for r in rows] == EVERY[type_]
    for row in rows:
        assert row["path"] == path
        assert "`%s`" % steps.shown(path) in row["rule"] and why in row["rule"], row


def test_the_rule_and_its_data_are_there():
    for path in (MODULE, RULES):
        assert os.path.isfile(path), path


@pytest.mark.parametrize("type_", TYPES)
@pytest.mark.parametrize("path", ["infra/main.tf", "package.json", "Dockerfile", "docs/logo.png"])
def test_c5_a_path_no_rule_knows_owes_every_step(steps, rules, type_, path):
    rows = steps.owed(type_, [path], rules, {}, [])
    owes_everything(steps, rows, type_, path, "no rule knows it")


@pytest.mark.parametrize("type_", TYPES)
@pytest.mark.parametrize("path, why", [
    ("/etc/passwd.md", "absolute"), ("~/notes.md", "absolute"), ("~me/notes.md", "absolute"),
    ("~", "absolute"), ("C:\\docs\\a.md", "absolute"), ("c:a.md", "absolute"),
    ("\\\\host\\a.md", "absolute"),
    ("docs/../src/auth.py", "`..`"), ("../a.md", "`..`"), ("docs\\..\\a.md", "`..`"),
    ("docs/..", "`..`"),
    ("", "empty"), (" ", "empty"),
    ("docs/a\nb.md", "unreadable"), ("docs/\x1b[2Ja.md", "unreadable"),
    ("docs/\u202ea.md", "unreadable"), ("docs/\udcff.md", "unreadable"),
    ("docs/", "a folder"), ("docs/" + "a" * 4096 + ".md", "unreadable"),
    ("./docs/a.md", "as git writes it"), ("docs//a.md", "as git writes it"),
    ("docs/./a.md", "as git writes it"), ("docs\\a.md", "as git writes it"),
])
def test_a_path_that_cannot_be_judged_owes_every_step(steps, rules, type_, path, why):
    owes_everything(steps, steps.owed(type_, [path], rules, {}, []), type_, path, why)


def test_a_name_with_dots_a_tilde_or_a_space_is_a_path_like_any_other(steps, rules):
    for path in ("docs/a..b.md", "docs/...md", "docs/~a.md", "~a.md", ".github/a guide.md",
                 "docs/gu\u00eda.md"):
        assert [r["step"] for r in steps.owed("BUG", [path], rules, {}, [])] == ["commit", "pr"]


def test_one_path_nobody_can_judge_is_enough(steps, rules):
    rows = steps.owed("FEAT", ["README.md", "src/app.py", "main.tf"], rules, {}, [])
    owes_everything(steps, rows, "FEAT", "main.tf", "no rule knows it")
    rows = steps.owed("FEAT", ["main.tf"], rules, {}, ["cause"])
    assert [r["step"] for r in rows] == ["cause"] + EVERY["FEAT"]


def test_a_fact_that_says_unreadable_is_a_reason_too(steps, rules):
    rows = steps.owed("BUG", ["README.md"], rules, {"unreadable": {"README.md": "it is a link"}},
                      [])
    owes_everything(steps, rows, "BUG", "README.md", "it is a link")


def test_the_steps_are_in_their_order_whatever_asks_for_them(steps, rules):
    assert list(steps.STEPS) == ORDER
    for path in ("main.tf", "README.md", "src/auth.py"):
        rows = steps.owed("BUG", [path], rules, {}, list(reversed(ORDER)))
        assert [r["step"] for r in rows] == ORDER
    assert all(set(r) == {"step", "rule", "path"} for r in rows)


def test_owed_is_pure(steps, rules, monkeypatch):
    """It opens nothing, asks the system nothing, and leaves what it was given
    as it was."""
    files, facts, added = ["src/app.py", "main.tf", "src/app.py"], {"unreadable": {}}, ["cause"]
    before = repr((files, rules, facts, added))
    wanted = steps.owed("BUG", files, rules, facts, added)

    def never(*_args, **_kwargs):
        raise AssertionError("`owed` asked the system")

    with monkeypatch.context() as patched:
        patched.setattr(builtins, "open", never)
        for name in ("lstat", "stat", "listdir", "getcwd", "popen", "system"):
            patched.setattr(os, name, never)
        patched.setattr(subprocess, "Popen", never)
        assert steps.owed("BUG", files, rules, facts, added) == wanted
    assert repr((files, rules, facts, added)) == before


# ── What the disk says ───────────────────────────────────────────────────────

def test_what_the_disk_says_of_a_path(steps, repo):
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.md").write_text("x")
    (repo / "secret.py").write_text("x")
    (repo / "docs" / "link.md").symlink_to("../secret.py")
    (repo / "docs" / "gone.md").symlink_to("nowhere")
    (repo / "manual").symlink_to("docs")
    (repo / "folder.md").mkdir()
    os.mkfifo(repo / "docs" / "pipe.md")
    fine = ["docs/guide.md", "docs/to-write.md", "new/folder/a.md"]
    wrong = {"docs/link.md": "link", "docs/gone.md": "link", "manual/guide.md": "link",
             "folder.md": "a folder", "docs/pipe.md": "not a regular file",
             "docs/guide.md/x.md": "unreadable", "docs/" + "a" * 300 + ".md": "unreadable"}
    said = steps.facts_of(str(repo), None, fine + list(wrong) + ["../a.md", "a\0b"])["unreadable"]
    assert set(said) == set(wrong)
    for path, why in wrong.items():
        assert why in said[path], path


def test_a_repository_reached_through_a_link_is_no_reason(steps, repo, tmp_path):
    (repo / "README.md").write_text("x")
    (tmp_path / "way").symlink_to(repo)
    assert steps.facts_of(str(tmp_path / "way"), None, ["README.md"])["unreadable"] == {}


def command(repo, *args):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "daw.py"), "steps", *args,
                           "--repo", str(repo)], capture_output=True, text=True, timeout=60)


def test_the_command_says_which_path_and_why(repo):
    (repo / "src.py").write_text("x")
    (repo / "guide.md").symlink_to("src.py")
    for path, why in (("main.tf", "no rule knows it"), ("guide.md", "link")):
        got = command(repo, "--type", "DOC", "--file", path)
        assert got.returncode == 0, got.stderr
        rows = got.stdout.splitlines()
        assert [row.split()[0] for row in rows] == EVERY["DOC"]
        assert all("`%s`" % path in row and why in row for row in rows)


def test_a_path_cannot_forge_a_row_or_drive_the_terminal(repo):
    got = command(repo, "--type", "DOC", "--file", "a.md\ncommit  forged\x1b[2J")
    assert got.returncode == 0, got.stderr
    assert "\x1b" not in got.stdout and "\\x1b[2J" in got.stdout
    assert [row.split()[0] for row in got.stdout.splitlines()] == EVERY["DOC"]


def test_a_repository_that_is_not_there_is_no_answer(tmp_path):
    got = command(tmp_path / "nowhere", "--type", "DOC")
    assert got.returncode == 2 and got.stdout == "" and "nowhere" in got.stderr
