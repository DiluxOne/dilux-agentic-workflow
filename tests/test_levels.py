"""#250: a project declares its test levels, `tests.levels` in `.daw/config.yml`.

`unit`, `integration` and `e2e`, beside `tests.local`: where each level's tests
are, which files ask for one, how it runs, or why it is not needed (`none`). An
organization asks for a level with `asks`, and a repository may add to what is
asked and never drop it: the `unasked` rule of `daw/scripts/daw_config.py`.
`daw/scripts/daw_levels.py` is the one reader of the declared levels,
`daw_tests.settings` counts their files as tests, and `/daw-init` proposes them
and writes them on `--levels yes`.

Every test builds its files in a temporary directory with a HOME of its own.
Nothing here runs a test command: a level's `command` is only declared.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import daw_config  # noqa: E402

ORG = "/ws/.daw/config.yml"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A HOME of its own, so a real ~/.daw/config.yml never takes part."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


@pytest.fixture()
def repo(tmp_path, home):
    r = tmp_path / "proj"
    r.mkdir()
    return r


def write(repo, text):
    path = repo / ".daw" / "config.yml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    return path


def resolved(repo, organization, repository):
    """`(effective, origin)` of a member's file under its organization's, both
    read as they are at the edge that leaves CLASSIFY."""
    write(repo, repository)
    return daw_config.resolve(daw_config.levels_for(str(repo), organization=(ORG, organization)))


def e2e(effective):
    return effective["tests"]["levels"]["e2e"]


ASKED = """\
version: 2
tests:
  levels:
    e2e:
      asks: ["src/web/**", "src/api/**"]
      blocks: true
"""


# ── C5: a repository may not drop a level its organization asks for ──────────

@pytest.mark.parametrize("level,key,said", [
    ("none: \"it is slow\"", "none", ["it is slow", "src/web/**", "`unasked`"]),
    ("asks: [\"src/web/**\"]", "asks", ["src/api/**", "`superset`"]),
    ("asks: []", "asks", ["src/web/**", "src/api/**", "`superset`"]),
])
def test_c5_a_repository_that_drops_an_asked_level_is_refused(repo, level, key, said):
    with pytest.raises(daw_config.Invalid) as exc:
        resolved(repo, ASKED, "version: 2\ntests:\n  levels:\n    e2e:\n      %s\n" % level)
    why = str(exc.value)
    for part in ["`tests.levels.e2e.%s`" % key, ORG, daw_config.CONFIG, "(repository)",
                 "(organization)"] + said:
        assert part in why, why


def test_c5_what_drops_nothing_is_resolved(repo):
    """Not naming the level, adding to what is asked, and saying how it runs."""
    effective, origin = resolved(repo, ASKED, "version: 1\n")
    assert e2e(effective) == {"asks": ["src/web/**", "src/api/**"], "blocks": True}
    assert origin["tests.levels.e2e.asks"] == "organization"
    effective, origin = resolved(repo, ASKED, """\
version: 2
tests:
  levels:
    unit:
      none: "a generated client, with no logic of its own"
    e2e:
      asks: ["src/web/**", "src/api/**", "src/jobs/**"]
      paths: ["e2e/**"]
      command: "npx playwright test"
""")
    assert e2e(effective) == {"asks": ["src/web/**", "src/api/**", "src/jobs/**"],
                              "blocks": True, "paths": ["e2e/**"],
                              "command": "npx playwright test"}
    assert origin["tests.levels.e2e.blocks"] == "organization"
    assert origin["tests.levels.e2e.paths"] == "repository"
    # `unit` is asked by nobody, so a repository may say why it has none.
    assert list(effective["tests"]["levels"]["unit"]) == ["none"]


def test_c5_blocks_only_moves_towards_true(repo):
    with pytest.raises(daw_config.Invalid) as exc:
        resolved(repo, ASKED, "version: 2\ntests:\n  levels:\n    e2e:\n      blocks: false\n")
    assert "`tests.levels.e2e.blocks`" in str(exc.value) and "`stricter-enum`" in str(exc.value)


def test_a_persons_file_sets_no_level(repo, home):
    write(home, "version: 2\ntests:\n  levels:\n    e2e:\n      none: \"not on my machine\"\n")
    with pytest.raises(daw_config.Invalid) as exc:
        resolved(repo, ASKED, "version: 1\n")
    assert "cannot be set at the user level" in str(exc.value)


# ── `none` stands alone, in a file and in the effective config ───────────────

@pytest.mark.parametrize("level,said", [
    ("none: \"no web\"\n      paths: [\"e2e/**\"]", "`tests.levels.e2e.none` stands alone"),
    ("none: \"no web\"\n      asks: [\"src/**\"]", "`tests.levels.e2e.none` stands alone"),
    ("none: \"\"", "`tests.levels.e2e.none` needs its reason"),
    ("none: \"  \"", "`tests.levels.e2e.none` needs its reason"),
])
def test_none_stands_alone_in_its_file_with_a_reason(repo, level, said):
    write(repo, "version: 2\ntests:\n  levels:\n    e2e:\n      %s\n" % level)
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load(str(repo))
    assert said in str(exc.value), str(exc.value)


SET_UP = """\
version: 2
tests:
  levels:
    e2e:
      paths: ["e2e/**"]
      command: "npx playwright test"
"""
NONE = "version: 2\ntests:\n  levels:\n    e2e:\n      none: \"no web\"\n"


def test_the_lower_file_decides_the_form_of_a_level(repo):
    """`none` over a level nobody asks for, and a level set up over a `none`."""
    effective, origin = resolved(repo, SET_UP, NONE)
    assert e2e(effective) == {"none": "no web"}
    assert [k for k in origin if k.startswith("tests.levels")] == ["tests.levels.e2e.none"]
    effective, origin = resolved(repo, NONE, SET_UP)
    assert e2e(effective) == {"paths": ["e2e/**"], "command": "npx playwright test"}
    assert "tests.levels.e2e.none" not in origin
    effective, origin = resolved(repo, NONE, NONE.replace("no web", "a library"))
    assert e2e(effective) == {"none": "a library"}
    assert origin["tests.levels.e2e.none"] == "repository"


def test_a_config_with_no_levels_is_the_same_as_before(repo):
    """No key has a default, so a ticket's recorded config still verifies."""
    write(repo, "version: 2\ntests:\n  local:\n    command: \"make test\"\n")
    assert daw_config.load(str(repo))["tests"] == {"local": {"command": "make test"}}


# ── `daw_levels.settings`: the one reader of the declared levels ─────────────

def levels(repo):
    """`daw_levels.settings` of `repo`; imported here, so the tests above say
    what they say where the module is not there."""
    import daw_levels
    return daw_levels.settings(str(repo))


def test_the_levels_are_none_when_nobody_declares_one(repo):
    assert levels(repo) is None, "no config at all"
    write(repo, "version: 2\ntests:\n  local:\n    command: \"make test\"\n")
    assert levels(repo) is None


def test_each_declared_level_has_all_its_keys(repo):
    write(repo, """\
version: 2
tests:
  levels:
    unit:
      paths: ["tests/unit/**"]
      command: "python3 -m pytest"
      select: "{tests}"
      blocks: true
    integration:
      none: "it talks to nothing"
    e2e:
      asks: ["src/web/**"]
      command: " "
      ticket: "FEAT-012"
""")
    empty = {"paths": [], "asks": [], "command": None, "select": None, "ticket": None,
             "blocks": False, "none": None}
    assert levels(repo) == {
        "unit": dict(empty, paths=["tests/unit/**"], command="python3 -m pytest",
                     select="{tests}", blocks=True),
        "integration": dict(empty, none="it talks to nothing"),
        # Asked for, and not set up yet: no `paths`, and the ticket that sets it up.
        "e2e": dict(empty, asks=["src/web/**"], ticket="FEAT-012"),
    }


def test_only_the_declared_levels_are_there(repo):
    write(repo, NONE)
    assert list(levels(repo)) == ["e2e"]


def test_an_invalid_level_is_refused_naming_its_key(repo):
    write(repo, "version: 2\ntests:\n  levels:\n    e2e:\n      paths: \"e2e/**\"\n")
    with pytest.raises(daw_config.Invalid) as exc:
        levels(repo)
    assert "`tests.levels.e2e.paths` must be an array" in str(exc.value)
    write(repo, "version: 2\ntests:\n  levels:\n    smoke:\n      paths: [\"smoke/**\"]\n")
    with pytest.raises(daw_config.Invalid) as exc:
        levels(repo)
    assert "`tests.levels.smoke` is not a setting" in str(exc.value)


# ── `daw_tests.settings`: a level's files are test files ─────────────────────

LOCAL = """\
version: 2
tests:
  local:
    command: "python3 -m pytest"
    paths: ["tests/**"]
"""
E2E = """\
  levels:
    unit:
      paths: ["tests/**", "src/**/*.test.js"]
    e2e:
      paths: ["e2e/**"]
"""
TICKET = "FEAT-001"
SPEC = """# Spec FEAT-001

## Block 1 — the login

**Files**
- `src/login.py` (new) — logs in
- `e2e/login.spec.js` (new) — its test

**Required tests**
- [ ] `e2e/login.spec.js::logs in` — validates AC-01
"""


def test_the_test_paths_are_those_of_every_level_too(repo):
    import daw_tests
    write(repo, LOCAL + E2E)
    assert daw_tests.settings(str(repo)) == {
        "command": "python3 -m pytest", "paths": ["tests/**", "src/**/*.test.js", "e2e/**"]}
    # A project with only levels' paths, and one whose levels have none.
    write(repo, LOCAL.replace('    paths: ["tests/**"]\n', "") + E2E)
    assert daw_tests.settings(str(repo))["paths"] == ["tests/**", "src/**/*.test.js", "e2e/**"]
    for same in ("", "  levels:\n    e2e:\n      asks: [\"src/**\"]\n",
                 "  levels:\n    e2e:\n      none: \"no web\"\n"):
        write(repo, LOCAL + same)
        assert daw_tests.settings(str(repo)) == {"command": "python3 -m pytest",
                                                 "paths": ["tests/**"]}
    # With no `tests.local.command` DAW still runs nothing.
    write(repo, "version: 2\ntests:\n" + E2E)
    assert daw_tests.settings(str(repo)) is None


def test_widening_the_paths_leaves_the_config_it_read_as_it_was(repo, monkeypatch):
    import daw_tests
    data = {"tests": {"local": {"command": "make test", "paths": ["tests/**"]},
                      "levels": {"e2e": {"paths": ["e2e/**"]}}}}
    before = json.dumps(data)
    monkeypatch.setattr(daw_tests.daw_config, "load", lambda root: data)
    assert daw_tests.settings(str(repo))["paths"] == ["tests/**", "e2e/**"]
    assert json.dumps(data) == before


def test_the_hook_and_red_take_an_e2e_file_for_a_test(repo, monkeypatch):
    """The e2e file of a block is written before its red receipt, its
    production file is not, and `daw test red` finds the test there."""
    import daw_tests
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "daw_vt_levels", os.path.join(SCRIPTS, "validate-transition.py"))
    vt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vt)
    root = os.path.realpath(str(repo))
    path = repo / "docs" / "daw" / "specs" / ("spec-%s.md" % TICKET)
    path.parent.mkdir(parents=True)
    path.write_text(SPEC)
    state = {"phase": "CODE", "ticket": TICKET}

    def hook(rel):
        return vt.red_receipt_missing(os.path.join(root, *rel.split("/")), root, state)
    write(repo, LOCAL)
    assert hook("e2e/login.spec.js"), "without the level it is a production file"
    write(repo, LOCAL + E2E)
    assert hook("e2e/login.spec.js") is None
    assert "Block 1" in hook("src/login.py")

    block = daw_tests.read_blocks(root, TICKET)[0]
    monkeypatch.setattr(daw_tests, "_context", lambda r, n: (
        root, daw_tests.settings(root), TICKET, block))
    with pytest.raises(daw_tests.Refused) as exc:
        daw_tests.red(root, 1)
    assert "e2e/login.spec.js::logs in" in str(exc.value)
    assert "`tests.levels`" in str(exc.value), "it does not say a level's paths count"
    (repo / "e2e").mkdir()
    (repo / "e2e" / "login.spec.js").write_text("test('logs in', () => {})\n")
    assert daw_tests.missing_tests(root, block, daw_tests.settings(root)["paths"]) == []


# ── /daw-init proposes the levels, and writes them only when confirmed ───────

INIT = os.path.join(SCRIPTS, "daw_init.py")
PLAYWRIGHT = {"paths": ["e2e/**"], "command": "npx playwright test", "select": "--grep={tests}"}


def init(repo, *argv):
    return subprocess.run([sys.executable, INIT, "--repo", str(repo), *argv],
                          capture_output=True, text=True, cwd=str(repo))


def files(repo, *names):
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")


def declared(repo):
    return ((daw_config.load(str(repo)) or {}).get("tests") or {}).get("levels")


def test_init_proposes_the_levels_it_finds_and_writes_them_on_yes(repo):
    files(repo, "pyproject.toml", "tests/unit/test_a.py", "test/integration/test_b.py",
          "e2e/a.spec.js", "playwright.config.ts")
    r = init(repo)
    assert r.returncode == 0, r.stderr
    assert "--levels yes" in r.stdout and "npx playwright test" in r.stdout
    assert "`asks`" in r.stdout and "`none`" in r.stdout, "it does not say what it leaves out"
    assert declared(repo) is None, "the proposal was written without a yes"
    r = init(repo, "--levels", "yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert declared(repo) == {
        "unit": {"paths": ["tests/unit/**"], "command": "python3 -m pytest", "select": "{tests}"},
        "integration": {"paths": ["test/integration/**"], "command": "python3 -m pytest",
                        "select": "{tests}"},
        "e2e": PLAYWRIGHT}
    # The file /daw-init wrote was `version: 1`, which is flat.
    assert daw_config.load(str(repo))["version"] == 2


def test_init_proposes_a_level_only_from_its_folder(repo):
    files(repo, "pyproject.toml", "tests/test_a.py", "playwright.config.ts")
    r = init(repo)
    assert "No test level proposed" in r.stdout and "tests.levels" in r.stdout
    r = init(repo, "--levels", "yes")
    assert r.returncode == 1 and "nothing written" in r.stderr
    assert declared(repo) is None


def test_init_writes_a_level_with_no_command_it_does_not_know(repo):
    """No runner recognised, and pytest-cov's flags are the whole suite's."""
    files(repo, "tests/e2e/a.txt", "e2e/b.txt")
    assert init(repo, "--levels", "yes").returncode == 0
    assert declared(repo) == {"e2e": {"paths": ["tests/e2e/**", "e2e/**"]}}


def test_init_writes_both_tests_first(repo):
    files(repo, "tests/unit/test_a.py")
    (repo / "pyproject.toml").write_text("[project]\ndependencies = ['pytest-cov']\n")
    r = init(repo, "--tests", "yes", "--levels", "yes")
    assert r.returncode == 0, r.stdout + r.stderr
    tests = daw_config.load(str(repo))["tests"]
    assert "--cov" in tests["local"]["command"] and tests["coverage"]["floor"] == 90
    assert tests["levels"]["unit"]["command"] == "python3 -m pytest"


def test_init_stops_at_the_first_that_fails(repo):
    files(repo, "tests/unit/test_a.py")
    r = init(repo, "--tests", "yes", "--levels", "yes")
    assert r.returncode == 1 and "no test command" in r.stderr
    assert not (repo / ".daw").exists(), "it went on to write the levels"


@pytest.mark.parametrize("text,after", [
    # Its own indentation, a comment, a key after the block, and no last newline.
    ("version: 2\ntests:   # ours\n    # how\n    local:\n        command: \"make test\"\n\n"
     "# where\nforge: github\n",
     "version: 2\ntests:   # ours\n    # how\n    local:\n        command: \"make test\"\n"
     "    levels:\n      unit:\n        paths: [\"tests/unit/**\"]\n\n"
     "# where\nforge: github\n"),
    ("version: 2\ntests:\n  local:\n    command: \"make test\"",
     "version: 2\ntests:\n  local:\n    command: \"make test\"\n"
     "  levels:\n    unit:\n      paths: [\"tests/unit/**\"]\n"),
    ("version: 1   # flat\nforge: github\n",
     "version: 2   # flat\nforge: github\n"
     "tests:\n  levels:\n    unit:\n      paths: [\"tests/unit/**\"]\n"),
])
def test_init_writes_the_levels_where_the_file_has_its_tests(repo, text, after):
    files(repo, "tests/unit/a.txt")
    path = write(repo, text)
    r = init(repo, "--levels", "yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert path.read_text() == after


def test_init_never_writes_over_a_level_already_set(repo):
    files(repo, "tests/unit/a.txt")
    path = write(repo, NONE)
    r = init(repo, "--levels", "yes")
    assert r.returncode == 1 and "already sets `tests.levels`" in r.stderr
    assert path.read_text() == NONE


def test_init_restores_the_file_when_the_levels_do_not_validate(repo, home):
    """The person's file breaks the config, so what was written cannot be read back."""
    files(repo, "tests/unit/a.txt")
    path = write(repo, "version: 1\r\nforge: github\r\n")
    path.write_bytes(b"version: 1\r\nforge: github\r\n")
    write(home, "version: 1\nforge: azure\n")
    r = init(repo, "--levels", "yes")
    assert r.returncode == 2 and "left as it was" in r.stderr, r.stdout + r.stderr
    assert path.read_bytes() == b"version: 1\r\nforge: github\r\n"
    path.unlink()
    write(home, "version: 1\nforge: [azure]\n")
    assert init(repo, "--levels", "yes").returncode == 2
    assert not path.exists()


def test_init_writes_no_level_over_a_file_that_is_already_invalid(repo):
    files(repo, "tests/unit/a.txt")
    path = write(repo, "version: 2\ntests: yes\n")
    r = init(repo, "--levels", "yes")
    assert r.returncode == 2 and "left as it was" in r.stderr
    assert path.read_text() == "version: 2\ntests: yes\n"


def test_init_writes_no_level_through_a_symlink_or_under_a_ticket(repo, tmp_path):
    files(repo, "tests/unit/a.txt")
    real = tmp_path / "elsewhere.yml"
    real.write_text("version: 1\n")
    (repo / ".daw").mkdir()
    os.symlink(real, repo / ".daw" / "config.yml")
    r = init(repo, "--levels", "yes")
    assert r.returncode == 1 and "symlink" in r.stderr
    assert real.read_text() == "version: 1\n"
    (repo / ".daw" / "config.yml").unlink()
    (repo / ".daw-state.json").write_text(json.dumps({"phase": "CODE", "ticket": "FEAT-001"}))
    r = init(repo, "--levels", "yes")
    assert r.returncode == 1 and "CODE" in r.stderr
    assert not (repo / ".daw" / "config.yml").exists()


# ── #252: VERIFY refuses a test this change lost ─────────────────────────────

VERIFY = os.path.join(SCRIPTS, "validate_verify.py")
LEVELS = """\
version: 2
tests:
  levels:
    unit:
      paths: ["tests/**"]
    e2e:
      asks: ["src/web/**"]
"""
PRD = "# PRD\n\n## Acceptance Criteria\n\n- AC-01: Given a user, when they log in, then %s\n"
VERDICT = """# Verification FEAT-001

- ✅ AC-01
- ✅ Block 1: `test_new`
- ✅ Step 1, Step 2, Step 3 and Test 1
- ✅ Sad-path tests: an invalid password

Line coverage 95%, branch coverage 95%, function coverage 95%. Lint: `ruff check .` clean.
"""
FIX_PLAN = """# Fix FEAT-001

## Solution — steps
1. `src/login.py`: read the password once
2. %s
3. `src/login.py`: log the attempt

## Tests
- [ ] the bug, reproduced
"""
LOGIN = """\
import pytest


class TestLogin:
    def test_ok(self):
        assert True

    def test_bad_password(self):
        assert True


def test_locks_after_three():
    assert True
"""


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def put(repo, rel, text):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(repo):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "change")


@pytest.fixture()
def project(repo):
    """A project on a ticket's branch, with its Spec and its PRD, its levels
    declared, and three tests at the merge base with `main`."""
    git(repo, "init", "-q", "-b", "main")
    write(repo, LEVELS)
    put(repo, "tests/test_login.py", LOGIN)
    put(repo, "tests/test_other.py", "def test_other():\n    assert True\n")
    commit(repo)
    git(repo, "checkout", "-q", "-b", "feat/FEAT-001-login")
    put(repo, "docs/daw/specs/spec-FEAT-001.md", SPEC.replace(
        "`e2e/login.spec.js::logs in`", "`tests/test_new.py::test_new`"))
    asked(repo, "they are in")
    put(repo, "tests/test_new.py", "def test_new():\n    assert True\n")
    return repo


def asked(repo, criterion):
    put(repo, "docs/daw/prd/prd-FEAT-001.md", PRD % criterion)


def verdict(repo, tier="FEATURE"):
    """`(exit, F-VER-09's rows, F-VER-10's rows)` of VERIFY's validator."""
    put(repo, "docs/daw/reports/verify-FEAT-001.md", VERDICT)
    r = subprocess.run([sys.executable, VERIFY, "docs/daw/reports/verify-FEAT-001.md",
                        "--tier", tier], capture_output=True, text=True, cwd=str(repo))
    rows = [ln.strip() for ln in r.stdout.splitlines()]
    assert r.returncode in (0, 2) and "Result:" in r.stdout, r.stdout + r.stderr
    return (r.returncode, *([ln for ln in rows if " %s: " % rule in ln]
                            for rule in ("F-VER-09", "F-VER-10")))


def refused(repo, *said, **how):
    code, _, rows = verdict(repo, **how)
    bad = " ".join(r for r in rows if r.startswith("❌"))
    assert code == 2 and bad, rows
    for part in said:
        assert part in bad, rows
    return bad


def passes(repo, *said, **how):
    code, _, rows = verdict(repo, **how)
    assert code == 0 and rows and not any(r.startswith("❌") for r in rows), rows
    for part in said:
        assert part in " ".join(r for r in rows if r.startswith("✅")), rows
    return " ".join(rows)


def without(name):
    """`LOGIN` with one of its tests gone."""
    head, rest = LOGIN.split("def %s" % name)
    return head.rstrip(" ") + "x = 1\n" + rest.split("assert True\n", 1)[1]


GONE = {
    "deleted": (without("test_locks_after_three"), "`tests/test_login.py::test_locks_after_three`"),
    "commented out": (LOGIN.replace("def test_locks_after_three():\n    assert True",
                                    "# def test_locks_after_three():\n#     assert True"),
                      "`tests/test_login.py::test_locks_after_three`"),
    "in a string": (LOGIN.replace("def test_locks_after_three", 'OLD = """\ndef test_locks_after_'
                                  "three") + '"""\n', "`tests/test_login.py::test_locks_after_three`"),
    "its file": (None, "`tests/test_login.py::test_bad_password`"),
}


@pytest.mark.parametrize("committed", [True, False])
@pytest.mark.parametrize("how", sorted(GONE))
def test_c3_a_removed_test_is_refused_by_name(project, how, committed):
    text, named = GONE[how]
    if text is None:
        (project / "tests" / "test_login.py").unlink()
    else:
        put(project, "tests/test_login.py", text)
    if committed:
        commit(project)
    said = refused(project, "removed since the merge base", "(main)", named, "put it back")
    assert "test_other" not in said and "skipped" not in said


@pytest.mark.parametrize("committed", [True, False])
@pytest.mark.parametrize("old,new", [
    ("def test_locks", "@pytest.mark.skip(reason='slow')\ndef test_locks"),
    ("def test_locks", "@pytest.mark.skipif(True, reason='slow')\ndef test_locks"),
    ("def test_locks_after_three():\n", "def test_locks_after_three():\n    pytest.skip('slow')\n"),
    ("import pytest\n", "import pytest\npytestmark = pytest.mark.skip(reason='slow')\n"),
    ("import pytest\n", "import pytest\npytest.importorskip('nothing')\n"),
    ("import pytest\n", "import pytest\nslow = pytest.mark.skipif(True, reason='x')\n"),
])
def test_c3_a_newly_skipped_test_is_refused_by_name(project, old, new, committed):
    text = LOGIN.replace(old, new)
    if "slow = " in text:
        text = text.replace("def test_locks", "@slow\ndef test_locks")
    put(project, "tests/test_login.py", text)
    if committed:
        commit(project)
    said = refused(project, "newly skipped since the merge base",
                   "`tests/test_login.py::test_locks_after_three`")
    assert "removed since" not in said
    assert ("test_ok" in said) == ("pytestmark" in new or "importorskip" in new), said


def test_c3_a_skipped_class_skips_its_own_tests_only(project):
    put(project, "tests/test_login.py", LOGIN.replace(
        "class TestLogin", "@pytest.mark.skip(reason='slow')\nclass TestLogin"))
    said = refused(project, "::test_ok`", "::test_bad_password`")
    assert "test_locks_after_three" not in said


@pytest.mark.parametrize("criterion,change,named", [
    ("`test_locks_after_three` is removed, nothing locks any more", "removed", "removed"),
    ("se elimina tests/test_login.py::test_locks_after_three", "removed", "removed"),
    ("the suite no longer has test_locks_after_three", "removed", "removed"),
    ("`test_locks_after_three` is skipped until the clock is mocked", "skipped", "newly skipped"),
    ("`tests/test_login.py::test_locks_after_three` se omite", "skipped", "newly skipped"),
])
def test_c3_a_criterion_that_asks_for_it_lets_it_pass_and_is_named(project, criterion, change, named):
    asked(project, criterion)
    lose(project, change)
    passes(project, "AC-01 asks for `tests/test_login.py::test_locks_after_three` %s" % named)


def lose(repo, change):
    put(repo, "tests/test_login.py", without("test_locks_after_three") if change == "removed" else
        LOGIN.replace("def test_locks", "@pytest.mark.skip(reason='slow')\ndef test_locks"))


@pytest.mark.parametrize("criterion,change", [
    # It names the test, as the one that validates it.
    ("they are locked out (`test_locks_after_three`)", "removed"),
    # It asks for the other thing.
    ("`test_locks_after_three` is skipped until the clock is mocked", "removed"),
    ("`test_locks_after_three` is removed, nothing locks any more", "skipped"),
    # It asks for another test, or for the one of another file.
    ("`test_locks_after_three_tries` is removed", "removed"),
    ("`tests/test_other.py::test_locks_after_three` is removed", "removed"),
    # The word is only in a name between quotes.
    ("`remove` still works, by `test_locks_after_three`", "removed"),
    ("they see a page that is removed after a day", "removed"),
])
def test_c3_a_criterion_that_does_not_ask_for_it_excuses_nothing(project, criterion, change):
    asked(project, criterion)
    lose(project, change)
    refused(project, "`tests/test_login.py::test_locks_after_three`", "No criterion")


@pytest.mark.parametrize("name,criterion,asks", [
    ("works", "what works today is removed", False),
    ("works", "the test `works` is removed", True),
    ("logs in", "a user who logs in is removed from the queue", False),
    ("logs in", 'the test "logs in" is removed', True),
    ("logs in", "`tests/a.test.js::logs in` is removed", True),
    ("deletes 100% of them", "`deletes 100% of them` passes", False),
    ("deletes 100% of them", "`deletes 100% of them` is dropped", True),
])
def test_c3_a_title_that_is_plain_words_counts_only_between_quotes(project, name, criterion, asks):
    git(project, "checkout", "-q", "main")
    put(project, "tests/a.test.js", "it(%s, () => {});\nit('stays', () => {});\n" % json.dumps(name))
    git(project, "add", "tests/a.test.js")
    git(project, "commit", "-q", "-m", "a js test")
    git(project, "checkout", "-q", "feat/FEAT-001-login")
    git(project, "merge", "-q", "main")
    put(project, "tests/a.test.js", "it('stays', () => {});\n")
    asked(project, criterion)
    if asks:
        passes(project, "AC-01 asks for `tests/a.test.js::%s` removed" % name)
    else:
        refused(project, "`tests/a.test.js::%s`" % name)


def test_c3_on_a_fix_with_no_prd_a_step_of_the_fix_plan_asks_for_it(project):
    for doc in ("specs/spec", "prd/prd"):
        (project / "docs" / "daw" / ("%s-FEAT-001.md" % doc)).unlink()
    lose(project, "removed")
    plan = "docs/daw/specs/fix-FEAT-001.md"
    put(project, plan, FIX_PLAN % "`tests/test_login.py`: cover `test_locks_after_three`")
    refused(project, "`tests/test_login.py::test_locks_after_three`", tier="FIX")
    put(project, plan, FIX_PLAN % "`tests/test_login.py`: remove the one that pins the bug,\n"
                                  "   `test_locks_after_three`")
    passes(project, "Step 2 asks for `tests/test_login.py::test_locks_after_three` removed",
           tier="FIX")


def test_c3_criteria_nobody_can_read_excuse_nothing(project, monkeypatch):
    import daw_change
    import daw_levels

    def unknown(*_):
        raise daw_change.ChangeError("two changes for one ticket")
    monkeypatch.setattr(daw_change, "what_of", unknown)
    lose(project, "removed")
    said = [m for _, level, m in daw_levels.verify_findings(str(project), "FEAT-001", "")
            if level == "fail"]
    assert len(said) == 2 and "two changes for one ticket" in said[0], said
    assert "test_locks_after_three" in said[1], said


def test_c3_a_test_that_moves_to_another_test_file_is_not_lost(project):
    put(project, "tests/test_login.py", without("test_locks_after_three"))
    put(project, "tests/deep/test_locks.py", "def test_locks_after_three():\n    assert True\n")
    passes(project, "no test removed or newly skipped")
    # Skipped where it went, and gone to where no test is read.
    put(project, "tests/deep/test_locks.py", "import pytest\n@pytest.mark.skip\n"
                                             "def test_locks_after_three():\n    assert True\n")
    refused(project, "newly skipped", "`tests/deep/test_locks.py::test_locks_after_three`")
    (project / "tests" / "deep" / "test_locks.py").rename(project / "locks.py")
    refused(project, "removed since", "`tests/test_login.py::test_locks_after_three`")


def test_c3_a_test_of_the_same_name_does_not_stand_for_the_one_that_goes(project):
    """One name in two files: each is counted, one gone and the other skipped."""
    git(project, "checkout", "-q", "main")
    put(project, "tests/test_two.py", "def test_ok():\n    assert True\n")
    git(project, "add", "tests/test_two.py")
    git(project, "commit", "-q", "-m", "two")
    git(project, "checkout", "-q", "feat/FEAT-001-login")
    git(project, "merge", "-q", "main")
    (project / "tests" / "test_two.py").unlink()
    refused(project, "`tests/test_two.py::test_ok`")
    asked(project, "`test_ok` is removed")
    put(project, "tests/test_login.py", LOGIN.replace(
        "    def test_ok", "    @pytest.mark.skip\n    def test_ok"))
    said = refused(project, "newly skipped", "`tests/test_login.py::test_ok`")
    assert "test_two.py" not in said


def test_c3_a_test_this_branch_added_skipped_and_one_already_skipped_pass(project):
    git(project, "checkout", "-q", "main")
    put(project, "tests/test_old.py", "import pytest\n@pytest.mark.skip\ndef test_old():\n    pass\n")
    git(project, "add", "tests/test_old.py")
    git(project, "commit", "-q", "-m", "old")
    git(project, "checkout", "-q", "feat/FEAT-001-login")
    git(project, "merge", "-q", "main")
    put(project, "tests/test_old.py", "import pytest\n@pytest.mark.skip\ndef test_old():\n    1\n")
    put(project, "tests/test_new.py", "import pytest\n@pytest.mark.skip\ndef test_new():\n    pass\n")
    passes(project, "no test removed or newly skipped")


def test_c3_what_git_drops_and_the_disk_keeps_is_removed(project):
    """Out of the index and ignored, the file is still there for whoever looks."""
    git(project, "rm", "-q", "--cached", "tests/test_login.py")
    put(project, ".gitignore", "tests/test_login.py\n")
    refused(project, "`tests/test_login.py::test_ok`")


def test_c3_a_symlink_in_the_place_of_a_test_file_is_not_followed(project, tmp_path):
    (tmp_path / "elsewhere.py").write_text(LOGIN)
    (project / "tests" / "test_login.py").unlink()
    os.symlink(tmp_path / "elsewhere.py", project / "tests" / "test_login.py")
    refused(project, "`tests/test_login.py::test_ok`")


def test_c3_up_to_twenty_are_named_and_the_rest_counted(project):
    git(project, "checkout", "-q", "main")
    put(project, "tests/test_many.py", "".join("def test_n%02d(): pass\n" % n for n in range(23)))
    git(project, "add", "tests/test_many.py")
    git(project, "commit", "-q", "-m", "many")
    git(project, "checkout", "-q", "feat/FEAT-001-login")
    git(project, "merge", "-q", "main")
    (project / "tests" / "test_many.py").unlink()
    said = refused(project, "test_n19`", "and 3 more")
    assert "test_n20" not in said


def test_c3_with_no_merge_base_nothing_is_taken_for_kept(project):
    git(project, "branch", "-q", "-m", "main", "trunk")
    refused(project, "not known", "git remote set-head origin -a")


def test_c3_a_question_git_could_not_answer_is_refused(project, monkeypatch):
    import ask
    import daw_levels

    def broken(*_, **__):
        raise ask.CouldNotAsk("git show", "it did not finish in time")
    put(project, "tests/test_login.py", LOGIN + "\n")
    monkeypatch.setattr(ask, "file_at", broken)
    (_, level, said), = [f for f in daw_levels.verify_findings(str(project), "FEAT-001", "")
                         if f[0] == "F-VER-10"]
    assert level == "fail" and "did not finish in time" in said


def test_c3_in_a_folder_of_a_repository_its_own_files_are_compared(repo):
    """The project is not the top of its repository."""
    top = repo.parent / "mono"
    app = top / "app"
    app.mkdir(parents=True)
    git(top, "init", "-q", "-b", "main")
    write(app, LEVELS)
    put(app, "tests/test_login.py", LOGIN)
    commit(top)
    git(top, "checkout", "-q", "-b", "feat/x")
    lose(app, "removed")
    import daw_levels
    said = [m for _, level, m in daw_levels.verify_findings(str(app), None, "") if level == "fail"]
    assert len(said) == 1 and "`tests/test_login.py::test_locks_after_three`" in said[0], said


def test_c3_a_file_that_is_not_read_is_said(project):
    git(project, "checkout", "-q", "main")
    put(project, "tests/flow.robot", "*** Test Cases ***\nLogs In\n    No Operation\n")
    put(project, "tests/test_py2.py", "def test_py2():\n    print 'x'\n")
    git(project, "add", "tests")
    git(project, "commit", "-q", "-m", "others")
    git(project, "checkout", "-q", "feat/FEAT-001-login")
    git(project, "merge", "-q", "main")
    assert "⚠️" not in passes(project), "neither changed, so neither is named"
    (project / "tests" / "flow.robot").unlink()
    put(project, "tests/test_py2.py", "def test_py2():\n    print 'y'\n")
    put(project, "tests/data.json", "{}")
    code, _, rows = verdict(project)
    warned = " ".join(r for r in rows if r.startswith("⚠️"))
    assert code == 0 and "`tests/flow.robot`, `tests/test_py2.py`" in warned, rows
    assert "data.json" not in warned, "a new file can lose no test"


def test_c3_a_file_that_no_longer_parses_is_refused(project):
    put(project, "tests/test_login.py", LOGIN + "\ndef (\n")
    refused(project, "tests/test_login.py (line ", "not known")


def test_c3_the_paths_are_every_test_path_and_with_none_it_is_said(project):
    write(project, LEVELS.replace("tests:\n", "tests:\n  local:\n    command: \"true\"\n"
                                              "    paths: [\"checks/**\"]\n", 1)
          .replace('["tests/**"]', '["unit/**"]'))
    lose(project, "removed")
    # With a command, F-VER-07 has its own say: only F-VER-10's row is read here.
    (row,) = verdict(project)[2]
    assert row.startswith("✅") and "in 0 changed test file(s)" in row, row
    git(project, "checkout", "-q", "main", "--", "tests")
    git(project, "mv", "tests/test_other.py", "tests/test_moved.py")
    write(project, LEVELS.replace('["tests/**"]', '["tests/test_o*"]'))
    refused(project, "`tests/test_other.py::test_other`")
    write(project, NONE)
    code, _, rows = verdict(project)
    assert code == 0 and len(rows) == 1 and rows[0].startswith("⚠️"), rows
    assert "was not checked" in rows[0]


# ── With no `tests.levels` it works as before, and the verdict says so (C6) ──

@pytest.mark.parametrize("config", [None, "version: 2\ntests:\n  local:\n    paths: [\"tests/**\"]\n"])
def test_c6_with_no_levels_the_verdict_says_they_were_not_checked(project, config):
    if config is None:
        (project / ".daw" / "config.yml").unlink()
    else:
        write(project, config)
    lose(project, "removed")
    (project / "tests" / "test_other.py").unlink()
    code, runs, lost = verdict(project)
    assert code == 0 and lost == [], lost
    assert len(runs) == 1 and runs[0].startswith("⚠️"), runs
    assert "not checked" in runs[0] and "`tests.levels` is not set" in runs[0], runs


def test_c6_with_no_levels_the_receipt_is_the_one_a_ticket_with_them_gets(project):
    receipts = []
    for config in (LEVELS, "version: 2\n"):
        write(project, config)
        assert verdict(project)[0] == 0
        found = sorted(project.rglob("verify-validated-*"))
        receipts.append([(p.name, p.read_bytes()) for p in found])
        for p in found:
            p.unlink()
    assert receipts[0] and [n for n, _ in receipts[0]] == [n for n, _ in receipts[1]], receipts


def test_c6_with_no_levels_nothing_more_is_asked_of_git(project, monkeypatch):
    import ask
    import daw_levels
    write(project, "version: 2\n")
    monkeypatch.setattr(ask, "git", lambda *a, **_: pytest.fail("git was asked %r" % (a,)))
    (rule, level, said), = daw_levels.verify_findings(str(project), "FEAT-001", SPEC)
    assert (rule, level) == ("F-VER-09", "warn") and "not checked" in said


def test_with_levels_the_verdict_says_their_runs_are_not_proven_yet(project):
    code, runs, _ = verdict(project)
    assert code == 0 and len(runs) == 1 and runs[0].startswith("⚠️"), runs
    assert "`unit`, `e2e`" in runs[0] and "not proven" in runs[0], runs


def test_whether_levels_are_set_is_refused_when_it_cannot_be_asked(project, monkeypatch):
    """The ticket's recorded config is found through git."""
    import ask
    import daw_levels

    def unknown(_):
        raise ask.CouldNotAsk("git symbolic-ref", "it did not finish in time")
    monkeypatch.setattr(daw_config, "load", unknown)
    (rule, level, said), = daw_levels.verify_findings(str(project), "FEAT-001", SPEC)
    assert (rule, level) == ("F-VER-09", "fail") and "did not finish in time" in said


def test_levels_nobody_can_read_are_refused(project):
    write(project, LEVELS.replace("unit:", "smoke:"))
    code, runs, lost = verdict(project)
    assert code == 2 and lost == [], lost
    assert len(runs) == 1 and runs[0].startswith("❌") and "tests.levels.smoke" in runs[0], runs


# ── What each language's tests and skips look like ───────────────────────────

LANGUAGES = {
    "tests/a.test.ts": ("""\
import { test } from "x";
// it("commented", () => {});
/* it("in a block", () => {}); */
const globs = ["src/**/*.js", 'it("quoted", () => {})'];
const quote = /['"`]/;
it("runs", () => { expect(/it('x'/.test("a")).toBe(1); });
it(
  "on its own line",
  () => {},
);
it.each([
  [1, 2],
])("adds %i", (a, b) => {});
it.each<Case>`
  a | b
  ${1} | ${`x`}
`("tpl", () => {});
it('it\\'s', () => {});
it("not skipped", { skip: false }, () => {});
test(`plain`, () => {
  const s = `
it("in a template", () => {})
`;
});
describe("helpers", () => {
  const need = () => {
    test.skip();
  };
  it("beside a helper", () => {});
});
it.skip(title, () => {});
""", ["runs", "on its own line", "adds %i", "tpl", "it's", "not skipped", "plain",
      "beside a helper"], """\
it.skip("a", () => {});
xit("b", () => {});
test.todo("c");
it("d", { skip: "why" }, () => {});
describe.skip("g", () => {
  const s = `
zero`;
  it("e", () => {});
  it.each([
    [1],
  ])("f", () => {});
});
describe.skip.each([
  { a: 1 },
])("named by $a", ({ a }) => {
  it("g", () => {});
});
test.describe("p", () => {
  test.skip(({ browserName }) => browserName === "x", "why");
  test("h", async () => {});
});
describe("q", () => {
  beforeEach(function () {
    this.skip();
  });
  it("i", () => {});
});
it("j", (context) => {
  context.skip();
});
Deno.test({ name: "k", ignore: true, fn() {} });
"""),
    "tests/a_test.go": ("""\
package a

// func TestCommented(t *testing.T) {}
var s = `
func TestQuoted(t *testing.T) {
`

func TestRuns(t *testing.T) { r.Skip(3) }
func Testable()             {}
func TestMain(m *testing.M) {}
func helper(t *testing.T)   { t.Skip() }
func FuzzIt(f *testing.F)   {}
func (s *Suite) TestOfASuite() {}
""", ["TestRuns", "FuzzIt", "TestOfASuite"], """\
package a

func TestA(t *testing.T) {
	x := `
zero`
again:
	t.Skip("why")
}

func TestB(tt *testing.T) { tt.SkipNow() }

func (s *Suite) TestC() {
	s.T().Skipf("%d", 1)
}
"""),
    "tests/ATest.java": ("""\
class ATest {
    // @Test void commented() {}
    /* @Test void inABlock() {} */
    String s = "@Test void quoted() {}";
    @Rule public X x = X.none();
    @Test @DisplayName("x") public void runs() throws Exception { foo(); }
    @ParameterizedTest
    @ValueSource(ints = {1, 2})
    void eachOne(int x) {}
    public void testOld() {}
    void need() { Assumptions.assumeTrue(false); }
}
""", ["runs", "eachOne", "testOld"], """\
@Disabled("why {")
public class ATest
{
    @Test
    void a() {}
}
class B {
    @Test
    @DisabledOnOs(OS.MAC)
    void b() {}
    @Test(enabled = false) public void c() {}
    @Test void d() { assumeTrue(x > 1); }
    @Nested
    class N {
        @BeforeEach
        void start() { assumeTrue(false); }
        @Test
        void e() {}
    }
}
"""),
    "tests/ATest.kt": ("""\
class ATest(
    val x: Int
) {
    /* /* nested */ @Test fun commented() {} */
    @Test
    fun `a name with spaces`() = runTest { }
    @Test fun runs() { }
}
""", ["a name with spaces", "runs"], """\
class ATest {
    @Ignore @Test fun a() {}
}
@Disabled
class BTest(
    val x: Int
) {
    @Test
    fun b() {}
}
"""),
    "tests/ATests.cs": ("""\
public class ATests
{
    // [Fact] public void Commented() { }
    [Fact]
    public void Runs() { var a = b[1]; var s = @"c:\\"; }
    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public async Task EachOne(int x) { }
    [Test, Category("x")] public void OfNunit() { }
}
""", ["Runs", "EachOne", "OfNunit"], """\
public class ATests
{
    [Fact(Skip = "why")]
    public void A() { }
    [Test, Explicit] public void B() { }
    [TestMethod]
    public void C() { Assert.Inconclusive("x"); }
}
[Ignore("why")]
public class BTests
{
#if NET
    [TestMethod]
    public void D() { }
#endif
}
"""),
    "tests/a.rs": ("""\
// #[test] fn commented() {}
#[cfg(test)]
mod tests {
    #[test]
    fn runs() { let s: &'static str = r#"#[test] fn quoted() {}"#; }
    #[tokio::test(flavor = "x")]
    async fn waits() {}
    fn helper() {}
}
""", ["runs", "waits"], """\
#[test]
#[ignore = "slow"]
pub(crate) fn a() {}
#[cfg_attr(miri, ignore)]
#[test]
fn b() {}
"""),
    "tests/a_spec.rb": ("""\
class ATest < Minitest::Test
  # def test_commented
  def test_runs
    assert "#{x["a"]} # y"
  end
  def helper
    skip
  end
end
RSpec.describe Foo do
  it "is there" do
    x = <<~EOS
it "quoted" do
    EOS
  end
  it "not skipped", skip: false do
  end
end
""", ["test_runs", "is there", "not skipped"], """\
class ATest < Minitest::Test
  def setup
    skip "why"
  end
  def test_a
  end
end
RSpec.describe Foo do
  xit 'b' do
  end
  it 'c', skip: true do
  end
  it 'd'
  it 'e' do
    skip 'why' if x
  end
  skip 'f' do
  end
  context 'x', :skip do
    it('g') { x }
  end
end
"""),
    "tests/ATest.php": ("""\
<?php
class ATest extends TestCase
{
    # function testCommented() {}
    /** @test */
    public function byItsComment() { $x = "it's"; }
    #[Test]
    public function byItsAttribute(): void {}
    public function testRuns() { X::class; }
    protected function helper() { $this->markTestSkipped('x'); }
}
it('is there', function () {
    User::query()
        ->skip(10);
});
""", ["byItsComment", "byItsAttribute", "testRuns", "is there"], """\
<?php
class ATest extends TestCase
{
    public function testA() { $this->markTestSkipped('x'); }
    #[RequiresPhp('8')]
    #[Test]
    public function b() {}
}
class BTest extends TestCase
{
    protected function setUp(): void
    {
        $this->markTestIncomplete();
    }
    public function testC() {}
}
it('d', function () {
})->skip('why');
it('e', function () {
})
    ->skip('why');
describe('g', function () {
    it('f', function () {});
})->skip();
"""),
    "tests/test_a.py": ("""\
# def test_commented(): pass
OLD = "def test_quoted(): pass"
class TestA:
    def test_runs(self): reader.skip(3)
    @pytest.mark.parametrize("a", [pytest.param(1, marks=pytest.mark.skip)])
    async def test_each(self, a): pass
def helper():
    def test_inside(): pass
    pytest.skip("x")
try:
    def test_tried(): pass
except ImportError:
    pass
""", ["test_runs", "test_each", "test_tried"], """\
class A(TestCase):
    def test_a(self): self.skipTest("x")
    @unittest.skipUnless(x, "y")
    def test_b(self): pass
class B(TestCase):
    def setUp(self): raise unittest.SkipTest("x")
    def test_c(self): pass
class C:
    pytestmark = [pytest.mark.slow, pytest.mark.skipif(x, reason="y")]
    def test_d(self): pass
"""),
}


@pytest.mark.parametrize("path", sorted(LANGUAGES))
def test_c3_the_tests_of_each_language_and_its_words_for_a_skip(path):
    import daw_test_names
    there, names, skipped = LANGUAGES[path]
    assert daw_test_names.tests_of(path, there) == [(n, False) for n in names]
    got = daw_test_names.tests_of(path, skipped.replace("\n", "\r\n"))
    assert len(got) > 1 and all(skip for _, skip in got), got
    # Every one of the letters of the fixture is one of its tests.
    assert [n[-1].lower() for n, _ in got] == [chr(97 + i) for i in range(len(got))], got


def test_c3_a_language_that_is_not_read_says_so_and_a_broken_file_never_crashes():
    import daw_test_names
    assert daw_test_names.tests_of("tests/a.robot", "x") is None
    for text in ("def (", "x = 'a\0b'", "(" * 100000, "-" * 200000 + "1"):
        with pytest.raises(daw_test_names.Unreadable):
            daw_test_names.tests_of("tests/test_a.py", text)
    for path, text in (("a.js", "`${" * 20000), ("a.js", "it.each(" * 20000), ("a.rs", "/*" * 20000),
                       ("a.js", "\n" * 50000), ("a.cs", "[\n" * 20000), ("a.php", "'" * 20001)):
        assert daw_test_names.tests_of(path, text) == []
