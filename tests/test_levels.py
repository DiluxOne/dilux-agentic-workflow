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
