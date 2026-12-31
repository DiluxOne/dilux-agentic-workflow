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


# ── #251: a test says its level, and F-SPEC-27 judges it ─────────────────────
#
# The validator runs as a subprocess, the way the skill runs it, on a Spec of
# this repository's `docs/`. No network, no model.

VALIDATOR = os.path.join(SCRIPTS, "validate_spec.py")
DECLARED = """\
version: 2
tests:
  levels:
    unit:
      paths: ["tests/**"]
    e2e:
      paths: ["e2e/**"]
      asks: ["src/web/**"]
"""
PRD = """# PRD FEAT-001

## Functional Requirements
- FR-01: El sistema debe exponer una entrada.

## Acceptance Criteria
- AC-01 (FR-01): WHEN un usuario la llama, THE sistema SHALL responder.
"""
SPEC_HEAD = """# Spec FEAT-001: Demo

| Field | Value |
|-------|-------|
| Ticket | FEAT-001 |
| Tier | FEATURE |

## Coverage: PRD → blocks
| Requirement | Covered by |
|---|---|
| FR-01 | Block 1 |

## Facts about the code
None — nothing here rests on existing code.
"""
SPEC_BLOCK = """
## Block {n} — part {n}

**Depends on:** {after}

**Files**
{files}

**Logic**
Implements FR-01.

**Error handling**
- None — this block has no failure of its own.

**Required tests**
{tests}

**Completion criterion**
Its tests pass.
"""
PLAN = """# Fix-plan FEAT-001: Demo

| Field | Value |
|-------|-------|
| Ticket | FEAT-001 |
| Tier | FIX |

## Problem
It fails.

## Root cause
A missing guard.

## Solution — steps
{steps}

## Dependencies between steps
None.

## Facts about the code
None — the example's code is not here.

## Error handling
- the value is missing — the guard refuses it.

## Tests
{tests}

## Rollback plan
- Steps: trivial: revert the commit
"""
UNIT = "`tests/test_a.py::test_a` (unit)"
WEB = "`e2e/web.spec.js::opens` (e2e)"


def a_spec(*blocks):
    """The text of a Spec with a block for each `(files, tests)`."""
    return SPEC_HEAD + "".join(SPEC_BLOCK.format(
        n=n, after=n - 1 or "none", files="\n".join("- `%s` — what it does" % f for f in files),
        tests="\n".join("- [ ] %s — validates AC-01" % t for t in tests))
        for n, (files, tests) in enumerate(blocks, 1))


def a_plan(steps, tests):
    return PLAN.format(steps="\n".join("%d. %s" % s for s in enumerate(steps, 1)),
                       tests="\n".join("- [ ] %s — the regression test: missing" % t
                                       for t in tests))


def judged(repo, text, *extra, tier="FEATURE"):
    """`validate_spec.py` over `text`, as the Spec or the fix-plan of FEAT-001."""
    docs = repo / "docs" / "daw"
    for folder in ("specs", "prd"):
        (docs / folder).mkdir(parents=True, exist_ok=True)
    (docs / "prd" / "prd-FEAT-001.md").write_text(PRD, encoding="utf-8")
    path = docs / "specs" / ("spec-FEAT-001.md" if tier == "FEATURE" else "fix-FEAT-001.md")
    path.write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, VALIDATOR, str(path), "--tier", tier, *extra],
                          capture_output=True, text=True, cwd=str(repo))


def rows(r, mark):
    """The rows of F-SPEC-27 that carry `mark`."""
    return [ln.strip() for ln in r.stdout.splitlines()
            if ln.strip().startswith(mark) and "F-SPEC-27" in ln]


def refused(r):
    """The one refusal of F-SPEC-27, which is the only one of the Spec."""
    every = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("❌")]
    assert r.returncode == 2 and len(every) == 1 and rows(r, "❌"), r.stdout + r.stderr
    assert not receipts(r_repo(r)), "a refused Spec earned a receipt"
    return rows(r, "❌")[0]


def passed(r):
    assert r.returncode == 0 and not rows(r, "❌"), r.stdout + r.stderr
    return r


def r_repo(r):
    """The repository of a run, from the Spec it was handed."""
    return r.args[2].split(os.sep + "docs" + os.sep)[0]


def receipts(repo):
    folder = os.path.join(str(repo), ".daw-sessions")
    names = os.listdir(folder) if os.path.isdir(folder) else []
    return {n: open(os.path.join(folder, n), encoding="utf-8").read()
            for n in names if n.startswith("spec-validated-")}


# ── C1: a file that asks for a level no test has ─────────────────────────────

def test_c1_a_path_that_asks_for_e2e_with_only_a_unit_test_is_refused(repo):
    write(repo, DECLARED)
    said = refused(judged(repo, a_spec((["src/web/page.js", "tests/test_a.py"], [UNIT]))))
    assert "`src/web/page.js`" in said and "`e2e`" in said, said
    assert "`tests/test_a.py`" not in said and "`unit`" not in said, said


def test_c1_a_test_of_the_level_anywhere_in_the_spec_is_enough(repo):
    """An e2e test arrives when the whole path exists, in a later block."""
    write(repo, DECLARED)
    r = passed(judged(repo, a_spec((["src/web/page.js", "tests/test_a.py"], [UNIT]),
                                   (["src/api.py", "e2e/web.spec.js"], [WEB]))))
    assert rows(r, "✅") and not rows(r, "⚠️"), r.stdout


def test_c1_a_fix_plan_that_changes_an_asked_file_is_held_to_it_too(repo):
    write(repo, DECLARED)
    steps = ["`load()` in `src/web/page.js:41` — add the guard.", "`src/api.py:9` — use it."]
    said = refused(judged(repo, a_plan(steps, [UNIT]), tier="FIX"))
    assert "`src/web/page.js`" in said and "`e2e`" in said, said
    passed(judged(repo, a_plan(steps, [UNIT, WEB]), tier="FIX"))


@pytest.mark.parametrize("written", ["./src//web/page.js", "src/api/../web/page.js"])
def test_c1_another_spelling_of_the_path_asks_the_same(repo, written):
    write(repo, DECLARED)
    said = refused(judged(repo, a_spec(([written], [UNIT, "`tests/test_a.py::test_b` (unit)"]))))
    assert "`src/web/page.js`" in said, said


# ── C4: a level that is asked for and not set up yet ─────────────────────────

NOT_SET_UP = DECLARED.replace('      paths: ["e2e/**"]\n', "")
TICKET_NAMED = '      ticket: "FEAT-012"\n'
BLOCKS = "      blocks: true\n"


@pytest.mark.parametrize("ticket,said", [(TICKET_NAMED, "FEAT-012"),
                                         ("", "`tests.levels.e2e.ticket` names no ticket")])
def test_c4_a_level_not_set_up_is_reported_and_refused_only_when_it_blocks(repo, ticket, said):
    """The Spec that needs it goes on with a warning, or stops with `blocks`:
    the same words, with the file, the level and who sets it up."""
    text = a_spec((["src/web/page.js", "tests/test_a.py"], [UNIT]))
    write(repo, NOT_SET_UP + ticket + BLOCKS)
    stopped = refused(judged(repo, text))
    write(repo, NOT_SET_UP + ticket)
    r = passed(judged(repo, text))
    warned = rows(r, "⚠️")
    assert len(warned) == 1 and "0 failed, 1 warnings" in r.stdout, r.stdout
    assert not rows(r, "✅"), "it says the level it warns about has its test"
    assert len(receipts(repo)) == 1, "the ticket does not go on"
    for row in (warned[0], stopped):
        assert "`src/web/page.js`" in row and "`e2e`" in row and said in row, row
    assert stopped.replace("❌", "⚠️").startswith(warned[0]), (stopped, warned[0])


def test_c4_a_test_of_a_level_not_set_up_does_not_answer_for_it(repo):
    """Nothing says where such a test is, so it cannot be held to its level."""
    text = a_spec((["src/web/page.js", "tests/test_a.py"], [UNIT, WEB]))
    write(repo, NOT_SET_UP + BLOCKS)
    assert "`e2e`" in refused(judged(repo, text))
    write(repo, NOT_SET_UP)
    assert rows(passed(judged(repo, text)), "⚠️")


def test_c4_a_level_nobody_needs_says_nothing(repo):
    write(repo, NOT_SET_UP + BLOCKS)
    r = passed(judged(repo, a_spec((["src/a.py", "tests/test_a.py"], [UNIT, WEB]))))
    assert rows(r, "✅") and not rows(r, "⚠️"), r.stdout


@pytest.mark.parametrize("step", ["`config.load` reads it: `src/web/page.js` — add it.",
                                  "`t.replace(/a/,\"b\")` in `src/web/page.js:4-9`.",
                                  "For `see src/a`, `/pages`, `https://x.y/z`:\n"
                                  "   - `src/web/page.js`"])
def test_a_step_changes_the_path_it_names_first(repo, step):
    write(repo, DECLARED)
    said = refused(judged(repo, a_plan([step, "`Makefile` — nothing."], [UNIT]), tier="FIX"))
    assert "`src/web/page.js`" in said, said


def test_a_test_file_asks_for_nothing(repo):
    """The unit test beside the page is no change to the page, whichever
    setting says that it is a test."""
    write(repo, DECLARED.replace('["tests/**"]', '["src/**/*.test.js"]'))
    beside = a_spec((["src/web/page.test.js"], ["`src/web/page.test.js::renders` (unit)"]))
    passed(judged(repo, beside))
    write(repo, DECLARED.replace('    unit:\n      paths: ["tests/**"]\n', "").replace(
        "  levels:", "  local:\n    command: \"make test\"\n    paths: [\"src/**/*.test.js\"]\n"
        "  levels:"))
    passed(judged(repo, beside))


# ── The mark and `daw_levels.tests_of`, its one reader ───────────────────────

def marks(text):
    import daw_levels
    return [(t["block"], t["test"], t["file"], t["levels"]) for t in daw_levels.tests_of(text)]


@pytest.mark.parametrize("after,levels", [
    (" (e2e) — validates AC-01", ["e2e"]),
    ("(integration)", ["integration"]),
    (" ( unit )", ["unit"]),
    (" (unit) (see the notes)", ["unit"]),
    ("", []),
    (" — an (e2e) test", []),
    (" (end to end)", []),
    (" (e2e, slow)", []),
    (" (E2E)", []),
    (" ()", []),
    (" (e2e", []),
    (" (unit) (e2e)", ["unit", "e2e"]),
    (" (unit, e2e)", ["unit", "e2e"]),
    (" (unit/e2e)", ["unit", "e2e"]),
    (" (e2e) (e2e)", ["e2e", "e2e"]),
])
def test_the_mark_is_what_stands_right_after_the_name(after, levels):
    for text, block in ((a_spec((["src/a.py"], ["`tests/a.py::test_a`" + after])), 1),
                        (a_plan(["`src/a.py` — it."], ["`tests/a.py::test_a`" + after]), None)):
        assert marks(text) == [(block, "tests/a.py::test_a", "tests/a.py", levels)], after


def test_the_tests_of_a_spec_are_those_daw_test_runs(repo):
    """One entry a bullet, with the same name `daw test` and VERIFY read."""
    import daw_tests
    import validate_verify
    text = a_spec((["src/a.py"], ["`./tests/a.py::test_a` (unit), not `b::c` (e2e)",
                                  "`test_b`\n      (unit)", "test_c (unit)"]),
                  (["src/b.py"], ["`test_d` (e2e)", "`::test_e` (e2e)"]))
    assert marks(text) == [
        (1, "./tests/a.py::test_a", "tests/a.py", ["unit"]), (1, "test_b", None, ["unit"]),
        (1, "test_c", None, []), (2, "test_d", None, ["e2e"]), (2, "::test_e", None, ["e2e"])]
    assert [t for b in daw_tests.blocks(text) for t in b["tests"]] == [m[1] for m in marks(text)]
    assert validate_verify._promised_tests(text) == [
        "test_a", "test_b", "test_c", "test_d", "test_e"]


def test_a_fix_plan_names_each_test_whole(repo):
    text = a_plan(["`src/a.py` — it."], [
        "`load()` keeps it: `a.js::keeps it` (unit), `b.js::opens` (e2e)",
        "**Regression** of `load()` (unit)", "no name (unit)"])
    assert marks(text) == [(None, "a.js::keeps it", "a.js", ["unit"]),
                           (None, "b.js::opens", "b.js", ["e2e"]),
                           (None, "load()", None, ["unit"]), (None, "no", None, [])]


# ── The other branches of F-SPEC-27 ──────────────────────────────────────────

@pytest.mark.parametrize("test,said", [
    ("`tests/test_a.py::test_a`", "no level"),
    ("tests/test_a.py::test_a (unit)", "no level"),
    ("`tests/test_a.py::test_a` (unit, e2e)", "2 levels (unit, e2e)"),
])
def test_a_test_with_no_level_or_two_is_refused(repo, test, said):
    write(repo, DECLARED)
    r = refused(judged(repo, a_spec((["src/a.py", "tests/test_a.py"], [UNIT, test]))))
    assert "Block 1: `tests/test_a.py::test_a` has %s" % said in r, r
    assert "`<file>::<name>` (unit)" in r, "it does not say the form to write"
    r = refused(judged(repo, a_plan(["`src/a.py` — it."], [UNIT, test]), tier="FIX"))
    assert "`tests/test_a.py::test_a` has %s" % said in r, r


def test_a_fix_plan_with_no_test_to_read_is_refused(repo):
    """Its tests are in a part no rule of the levels reads."""
    write(repo, DECLARED)
    text = a_plan(["`src/a.py` — it."], [UNIT]).replace("## Tests", "**Required tests**")
    r = judged(repo, text, tier="FIX")
    assert r.returncode == 2, r.stdout
    assert "no test can be read under `## Tests`" in rows(r, "❌")[0], r.stdout


@pytest.mark.parametrize("files,test,why", [
    ([], "`tests/web.py::test_a` (e2e)", "its file is not"),
    ([], "`e2e/../tests/web.py::test_a` (e2e)", "its file is not"),
    (["tests/test_a.py"], "`test_a` (e2e)", "none its block lists is"),
])
def test_a_test_outside_its_levels_paths_is_refused(repo, files, test, why):
    write(repo, DECLARED)
    r = refused(judged(repo, a_spec((["src/a.py"] + files, [test]))))
    assert test.split(" ")[0] in r and why in r, r
    assert "`tests.levels.e2e.paths` (e2e/**)" in r, r


def test_a_bare_name_is_in_a_file_of_its_block(repo):
    write(repo, DECLARED)
    # A fix-plan has no block to look in.
    r = refused(judged(repo, a_plan(["`e2e/a.spec.js` — it."], ["`opens` (e2e)"]), tier="FIX"))
    assert "`opens` is marked (e2e) and it names no file" in r and "`<file>::<name>`" in r, r
    passed(judged(repo, a_spec((["src/a.py", "./e2e/a.spec.js"], ["`opens` (e2e)"]))))


@pytest.mark.parametrize("level", ["", '    unit:\n      none: "generated code"\n'])
def test_a_level_with_no_paths_holds_its_tests_to_none(repo, level):
    """Not declared, or declared as not needed: the mark is still owed."""
    write(repo, DECLARED.replace('    unit:\n      paths: ["tests/**"]\n', level))
    assert "no level" in refused(judged(repo, a_spec(
        (["src/a.py"], ["`anywhere/a.py::test_a`"]))))
    passed(judged(repo, a_spec((["src/a.py"], ["`anywhere/a.py::test_a` (unit)"]))))


def test_with_no_levels_the_rule_is_one_row_and_the_receipt_is_todays(repo):
    r = passed(judged(repo, a_spec((["src/web/page.js"], ["`test_a`", "`test_b` (e2e)"]))))
    assert len(rows(r, "·")) == 1 and "`tests.levels`" in rows(r, "·")[0], r.stdout
    assert not rows(r, "✅") and not rows(r, "⚠️"), r.stdout
    assert list(receipts(repo).values()) == [
        "spec-FEAT-001.md\ntier: FEATURE\nfacts: none\ndepends: 1\n"]


def test_a_setting_that_cannot_be_read_is_never_no_setting(repo):
    write(repo, DECLARED.replace('["e2e/**"]', "e2e"))
    r = refused(judged(repo, a_spec((["src/a.py"], [UNIT]))))
    assert "`tests.levels.e2e.paths` must be an array" in r, r


def test_the_receipt_says_how_many_tests_were_judged(repo):
    """And `--check`, which `daw verify` compares field by field, says the same."""
    write(repo, DECLARED)
    text = a_spec((["src/a.py", "tests/test_a.py", "e2e/web.spec.js"], [UNIT, WEB]))
    passed(judged(repo, text))
    assert list(receipts(repo).values()) == [
        "spec-FEAT-001.md\ntier: FEATURE\nfacts: none\ndepends: 1\nlevels: 2\n"]
    journal = (repo / ".daw-journal.jsonl").read_text()
    assert json.loads(journal.splitlines()[-1])["levels"] == "2", journal
    r = passed(judged(repo, text, "--check"))
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("Receipt-check: "))
    assert json.loads(line.split(": ", 1)[1])["levels"] == "2", line
    # Its own receipt has the line, so the Spec is still held to the rule.
    r = judged(repo, a_spec((["src/a.py"], ["`tests/a.py::test_a`"])))
    assert r.returncode == 2 and "no level" in rows(r, "❌")[0], r.stdout


def test_daw_verify_compares_how_many_tests_were_judged(repo, monkeypatch):
    import daw_verify
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    write(repo, DECLARED)
    passed(judged(repo, a_spec((["src/a.py", "tests/test_a.py"], [UNIT]))))
    (name, body), = receipts(repo).items()

    def v1():
        run = daw_verify.Run(False)
        daw_verify._check_receipt(run, str(repo), "FEAT-001", "x", "FEATURE", None, name,
                                  ".daw-sessions/" + name)
        (check,) = run.checks
        return check["verdict"], check["reason"]
    assert v1()[0] == daw_verify.PASS, v1()
    (repo / ".daw-sessions" / name).write_text(body.replace("levels: 1", "levels: 2"))
    verdict, why = v1()
    assert verdict == daw_verify.FAIL and '`levels` is "2", the validator\'s "1"' in why, why


def test_a_spec_approved_before_is_not_asked_for_the_mark(repo):
    text = a_spec((["src/web/page.js"], ["`tests/a.py::test_a`"]))
    passed(judged(repo, text))
    before = receipts(repo)
    write(repo, DECLARED)
    for extra in ((), ("--check",)):
        r = passed(judged(repo, text, *extra))
        assert len(rows(r, "·")) == 1 and "approved before" in rows(r, "·")[0], r.stdout
    assert receipts(repo) == before, "its receipt is not the one it had"
    # Another ticket's receipt says nothing about this one.
    folder = repo / ".daw-sessions"
    for name, body in before.items():
        (folder / name).write_text(body.replace("FEAT-001", "FEAT-002"))
    assert judged(repo, text).returncode == 2


# ── What daw-create-spec teaches passes with the levels set ──────────────────

@pytest.mark.parametrize("heading,tier,count", [
    ("### The spec, in the shape the validator reads", "FEATURE", 5),
    ("### The fix-plan, in the shape the validator reads", "FIX", 3)])
def test_the_worked_documents_say_the_level_of_each_test(repo, heading, tier, count):
    with open(os.path.join(ROOT, "skills", "daw-create-spec", "SKILL.md"),
              encoding="utf-8") as fh:
        text = fh.read().split(heading, 1)[1]
    text = text.split("```markdown\n", 1)[1].split("\n```", 1)[0]
    text = text.replace("{ticket-lowercase}", "feat-001").replace("{ticket}", "FEAT-001")
    change = repo / "openspec" / "changes" / "feat-001-alta-publica"
    change.mkdir(parents=True)
    (change / "proposal.md").write_text("# Change FEAT-001\n")
    write(repo, DECLARED.replace('["tests/**"]', '["tests/**", "src/**/*.test.ts"]'))
    passed(judged(repo, text, tier=tier))
    assert ["levels: %d" % count in body for body in receipts(repo).values()] == [True]
