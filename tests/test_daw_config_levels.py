"""The config's three levels: organization, repository and user (#98).

One reader, `daw/scripts/daw_config.py`, now reads nested files (version 2),
refuses a schema key that does not say who may change it, and resolves the
levels so that a lower one may only move a value the way the organization
allows. Every refusal here has its fault in `scripts/mutate.py`.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "config", "levels.schema.json")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


daw_config = _load("daw_config_levels", "daw/scripts/daw_config.py")


def schema():
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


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
    (r / ".daw").mkdir(parents=True)
    return r


def write(base, text):
    (base / ".daw").mkdir(parents=True, exist_ok=True)
    path = base / ".daw" / "config.yml"
    path.write_text(text)
    return str(path)


# ── C1: a version 1 file means what it meant ──────────────────────────────────

def test_a_version_1_file_resolves_as_today(repo):
    write(repo, "version: 1\nspec-format: openspec\n")
    levels = daw_config.levels_for(str(repo))
    assert [lv for lv, _, _ in levels] == ["organization"]
    effective, origin = daw_config.resolve(levels)
    assert effective["spec-format"] == "openspec"
    assert origin["spec-format"] == "organization"
    assert daw_config.spec_format(str(repo)) == "openspec"
    assert daw_config.load(str(repo)) == {"version": 1, "spec-format": "openspec"}


def test_a_missing_value_comes_from_the_schema_default(repo):
    write(repo, "version: 1\n")
    effective, origin = daw_config.resolve(daw_config.levels_for(str(repo)))
    assert effective["spec-format"] == "daw" and origin["spec-format"] == "default"


def test_no_file_at_any_level_is_still_none(repo):
    assert daw_config.levels_for(str(repo)) == []
    assert daw_config.load(str(repo)) is None
    assert daw_config.spec_format(str(repo)) == "daw"


def test_the_bundled_schema_declares_both_keywords(repo):
    props = daw_config.load_schema()["properties"]
    assert props["version"]["enum"] == [1, 2]
    assert props["spec-format"]["x-daw-levels"] == ["organization"]
    assert props["spec-format"]["x-daw-merge"] == "fixed"


# ── C2: version 2 reads nesting and lists, and still refuses the rest ─────────

NESTED = """\
version: 2  # nested
models:
  sizes:
    claude:
      small: haiku
      large: "opus"
  parallel: 3
tools:
  - a
  - 'b'
compact:
- x
- y
flow: [one, "two, three", 4, true]
empty: []
"""


def test_a_nested_mapping_and_a_block_list_parse_into_structure():
    assert daw_config.parse(NESTED) == {
        "version": 2,
        "models": {"sizes": {"claude": {"small": "haiku", "large": "opus"}}, "parallel": 3},
        "tools": ["a", "b"],
        "compact": ["x", "y"],
        "flow": ["one", "two, three", 4, True],
        "empty": [],
    }


def _line(text, needle):
    return text.splitlines().index(needle) + 1


@pytest.mark.parametrize("old,new,why", [
    ("models:", "models: &m", "does not read"),
    ("      small: haiku", "      small: !!str haiku", "does not read"),
    ("      small: haiku", "      small: *alias", "does not read"),
    ("      small: haiku", "\tsmall: haiku", "tab"),
    ("      small: haiku", "    \tsmall: haiku", "tab"),
    ('      large: "opus"', "      small: opus", "written twice"),
    ("  parallel: 3", "  sizes: 3", "written twice"),
    ("  - 'b'", "   - 'b'", "indent"),
    ("  parallel: 3", "   parallel: 3", "indent"),
    ("  - 'b'", "  - key: value", "list of"),
    ("  - 'b'", "  - [x]", "list of"),
    ("  - 'b'", "  -", "list of"),
    ("      small: haiku", "      small: |", "does not read"),
    ("      small: haiku", "      small: {a: 1}", "does not read"),
    ("flow: [one, \"two, three\", 4, true]", "flow: [one, [two]]", "list of"),
    ("flow: [one, \"two, three\", 4, true]", "flow: [one, two", "never closed"),
    ("empty: []", "---", "second document"),
])
def test_what_version_2_still_refuses_names_the_line(old, new, why):
    text = NESTED.replace(old, new, 1)
    assert text != NESTED
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.parse(text)
    said = str(exc.value)
    assert why in said, said
    assert ("line %d:" % _line(text, new)) in said, said


def test_nesting_deeper_than_four_levels_is_refused():
    text = "version: 2\na:\n  b:\n    c:\n      d: 1\n"
    assert daw_config.parse(text) == {"version": 2, "a": {"b": {"c": {"d": 1}}}}
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.parse("version: 2\na:\n  b:\n    c:\n      d:\n        e: 1\n")
    assert "line 6:" in str(exc.value) and "four levels" in str(exc.value)


def test_a_key_with_nothing_under_it_is_refused():
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.parse("version: 2\nmodels:\nother: 1\n")
    assert "line 2:" in str(exc.value) and "no value" in str(exc.value)


def test_a_document_marker_before_any_content_is_still_read():
    assert daw_config.parse("---\nversion: 1\n") == {"version": 1}


@pytest.mark.parametrize("text,why", [
    ("version: 1\nmodels:\n  parallel: 3\n", "line 2:"),
    ("version: 1\ntools:\n  - a\n", "line 2:"),
    ("version: 1\ntools: [a]\n", "line 2:"),
])
def test_a_version_1_file_stays_flat(repo, text, why):
    write(repo, text)
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load(str(repo))
    assert why in str(exc.value) and "version 1 is flat; write `version: 2`" in str(exc.value)


def test_the_validator_reads_nested_objects_items_and_bounds():
    rules = schema()
    ok = {"version": 2, "limit": 5, "tools": ["a"], "models": {"parallel": 2}}
    assert daw_config.validate(ok, rules) == []
    said = " ".join(daw_config.validate(
        {"version": 2, "limit": 101, "floor": True, "tools": ["a", 3],
         "models": {"parallel": "2", "other": 1}}, rules))
    for part in ("`limit` must be at most 100", "`floor` must be an integer",
                 "`tools[1]` must be a string", "`models.parallel` must be an integer",
                 "`models.other` is not a setting"):
        assert part in said, said
    assert "`limit` must be at least 0" in " ".join(
        daw_config.validate({"version": 2, "limit": -1}, rules))
    assert "`tools` must be an array" in " ".join(
        daw_config.validate({"version": 2, "tools": "a"}, rules))


# ── C3: a schema key that does not say who may change it does not load ────────

def _without(dotted, keyword):
    rules = schema()
    node = rules
    for part in dotted.split("."):
        node = node["properties"][part]
    del node[keyword]
    return rules


@pytest.mark.parametrize("dotted", ["limit", "models.parallel", "models"])
@pytest.mark.parametrize("keyword", ["x-daw-levels", "x-daw-merge"])
def test_a_key_missing_a_daw_keyword_fails_to_load_naming_it(dotted, keyword):
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.check_schema(_without(dotted, keyword))
    assert "`%s`" % dotted in str(exc.value) and keyword in str(exc.value), str(exc.value)


def test_the_test_schema_and_the_bundled_one_load():
    assert daw_config.check_schema(schema())["properties"]["limit"]["x-daw-merge"] == "lower"
    assert daw_config.load_schema()["properties"]["spec-format"]["x-daw-merge"] == "fixed"


def test_the_bundled_schema_is_checked_when_it_loads(tmp_path, monkeypatch):
    bad = json.load(open(daw_config.SCHEMA))
    del bad["properties"]["spec-format"]["x-daw-levels"]
    path = tmp_path / "config.schema.json"
    path.write_text(json.dumps(bad))
    monkeypatch.setattr(daw_config, "SCHEMA", str(path))
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load_schema()
    assert "`spec-format`" in str(exc.value)


def _with(dotted, **change):
    rules = schema()
    node = rules
    for part in dotted.split("."):
        node = node["properties"][part]
    for k, v in change.items():
        k = k.replace("_", "-")
        if v is None:
            node.pop(k, None)
        else:
            node[k] = v
    return rules


@pytest.mark.parametrize("dotted,change,why", [
    ("limit", {"x_daw_levels": []}, "x-daw-levels"),
    ("limit", {"x_daw_levels": ["team"]}, "x-daw-levels"),
    ("limit", {"x_daw_levels": ["user", "user"]}, "x-daw-levels"),
    ("limit", {"x_daw_merge": "sideways"}, "x-daw-merge"),
    ("limit", {"type": "string"}, "`lower` needs type: integer"),
    ("floor", {"type": "string"}, "`higher` needs type: integer"),
    ("tools", {"type": "string", "items": None}, "`subset` needs type: array"),
    ("checks", {"type": "string", "items": None}, "`superset` needs type: array"),
    ("review", {"enum": None, "type": "string"}, "`stricter-enum` needs an enum"),
    ("size", {"x_daw_allowed_in": None}, "x-daw-allowed-in"),
    ("size", {"x_daw_allowed_in": "nothing"}, "x-daw-allowed-in"),
    ("size", {"x_daw_allowed_in": "tools"}, "x-daw-allowed-in"),
    ("size", {"x_daw_allowed_in": "limit"}, "x-daw-allowed-in"),
    ("limit", {"x_daw_allowed_in": "sizes"}, "x-daw-allowed-in"),
    ("models", {"x_daw_merge": "lower"}, "an object"),
    ("models.names", {"x_daw_levels": ["user", "team"]}, "x-daw-levels"),
    ("editor", {"x_daw_merge": "fixed"}, "`fixed`"),
])
def test_a_key_whose_daw_keywords_do_not_fit_fails_to_load(dotted, change, why):
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.check_schema(_with(dotted, **change))
    assert "`%s`" % dotted in str(exc.value) and why in str(exc.value), str(exc.value)


def test_a_leaf_may_not_be_set_where_its_parent_may_not():
    rules = _with("models", x_daw_levels=["organization", "repository"])
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.check_schema(rules)
    assert "`models.names`" in str(exc.value) and "`models`" in str(exc.value)


def test_an_unknown_schema_keyword_is_still_refused():
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.check_schema(_with("limit", pattern="x"))
    assert "pattern" in str(exc.value)


# ── C4: a number moves only the way its key allows ────────────────────────────

ORG, REPO, USER = "/ws/.daw/config.yml", "/ws/repo/.daw/config.yml", "/home/me/.daw/config.yml"


def resolve(*levels):
    return daw_config.resolve(list(levels), schema())


def test_a_limit_raised_below_is_refused_naming_key_files_and_values():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "limit": 4}),
                ("repository", REPO, {"version": 2, "limit": 6}))
    said = str(exc.value)
    for part in ("`limit`", ORG, REPO, "4", "6"):
        assert part in said, said


def test_a_limit_lowered_below_is_the_effective_value():
    effective, origin = resolve(("organization", ORG, {"version": 2, "limit": 4}),
                                ("repository", REPO, {"version": 2, "limit": 2}))
    assert effective["limit"] == 2 and origin["limit"] == "repository"
    effective, origin = resolve(("organization", ORG, {"version": 2, "limit": 4}),
                                ("repository", REPO, {"version": 2, "limit": 4}))
    assert effective["limit"] == 4 and origin["limit"] == "repository"


def test_a_floor_moves_only_up():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "floor": 3}),
                ("user", USER, {"version": 2, "floor": 2}))
    assert "`floor`" in str(exc.value) and USER in str(exc.value)
    effective, origin = resolve(("organization", ORG, {"version": 2, "floor": 3}),
                                ("user", USER, {"version": 2, "floor": 5}))
    assert effective["floor"] == 5 and origin["floor"] == "user"


def test_a_nested_number_follows_its_own_rule_and_the_default_fills_in():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "models": {"parallel": 2}}),
                ("repository", REPO, {"version": 2, "models": {"parallel": 3}}))
    assert "`models.parallel`" in str(exc.value)
    effective, origin = resolve(("organization", ORG, {"version": 2}))
    assert effective["models"] == {"parallel": 1} and origin["models.parallel"] == "default"


def test_a_value_set_only_below_is_taken_from_there():
    effective, origin = resolve(("organization", ORG, {"version": 2}),
                                ("repository", REPO, {"version": 2, "limit": 9}))
    assert effective["limit"] == 9 and origin["limit"] == "repository"


# ── C5: lists, allowed values and ordered enums ───────────────────────────────

def test_a_subset_list_may_only_lose_items():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "tools": ["a", "b", "c"]}),
                ("user", USER, {"version": 2, "tools": ["a", "d"]}))
    said = str(exc.value)
    assert "`tools`" in said and "`d`" in said and USER in said, said
    effective, origin = resolve(("organization", ORG, {"version": 2, "tools": ["a", "b", "c"]}),
                                ("user", USER, {"version": 2, "tools": ["c", "a"]}))
    assert effective["tools"] == ["c", "a"] and origin["tools"] == "user"


def test_a_superset_list_may_only_gain_items():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "checks": ["a"]}),
                ("repository", REPO, {"version": 2, "checks": ["b"]}))
    said = str(exc.value)
    assert "`checks`" in said and "`a`" in said and REPO in said, said
    effective, _ = resolve(("organization", ORG, {"version": 2, "checks": ["a"]}),
                           ("repository", REPO, {"version": 2, "checks": ["b", "a"]}))
    assert effective["checks"] == ["b", "a"]


def test_an_allowed_in_value_must_be_in_the_organizations_list():
    org = ("organization", ORG, {"version": 2, "sizes": ["small", "medium"]})
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(org, ("repository", REPO, {"version": 2, "size": "large"}))
    said = str(exc.value)
    assert "`size`" in said and "large" in said and REPO in said and ORG in said, said
    with pytest.raises(daw_config.Invalid):
        resolve(("organization", ORG, {"version": 2, "sizes": ["small"], "size": "medium"}))
    effective, origin = resolve(org, ("repository", REPO, {"version": 2, "size": "medium"}))
    assert effective["size"] == "medium" and origin["size"] == "repository"
    effective, _ = resolve(("repository", REPO, {"version": 2, "size": "large"}))
    assert effective["size"] == "large", "no list declared, so nothing restricts it"


def test_a_stricter_enum_moves_only_towards_strict():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "review": "normal"}),
                ("repository", REPO, {"version": 2, "review": "loose"}))
    assert "`review`" in str(exc.value) and "loose" in str(exc.value)
    effective, _ = resolve(("organization", ORG, {"version": 2, "review": "normal"}),
                           ("repository", REPO, {"version": 2, "review": "strict"}))
    assert effective["review"] == "strict"


def test_an_own_value_is_the_lowest_levels():
    effective, origin = resolve(("organization", ORG, {"version": 2, "test-command": "make"}),
                                ("repository", REPO, {"version": 2, "test-command": "npm t"}))
    assert effective["test-command"] == "npm t" and origin["test-command"] == "repository"


# ── C6: a level sets only the keys its x-daw-levels allows ────────────────────

def test_a_user_file_setting_an_organization_key_is_refused():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2}),
                ("user", USER, {"version": 2, "sizes": ["large"]}))
    said = str(exc.value)
    assert "`sizes`" in said and USER in said and "user" in said, said


def test_a_level_check_reaches_nested_keys_and_the_lower_levels():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("user", USER, {"version": 2, "models": {"parallel": 2}}))
    assert "`models.parallel`" in str(exc.value) and USER in str(exc.value)
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "editor": "vim"}))
    assert "`editor`" in str(exc.value) and ORG in str(exc.value)
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("repository", REPO, {"version": 2, "spec-format": "openspec"}))
    assert "`spec-format`" in str(exc.value) and REPO in str(exc.value)
    effective, origin = resolve(("user", USER, {"version": 2, "editor": "vim",
                                                "models": {"names": ["m"]}}))
    assert effective["models"]["names"] == ["m"] and origin["models.names"] == "user"
    assert origin["editor"] == "user"


def test_the_real_user_file_is_read_from_home(repo, home):
    write(repo, "version: 1\nspec-format: openspec\n")
    user = write(home, "version: 1\nspec-format: daw\n")
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.spec_format(str(repo))
    assert "`spec-format`" in str(exc.value) and user in str(exc.value)


def test_a_broken_user_file_is_named(repo, home):
    write(repo, "version: 1\n")
    user = write(home, "version: 1\nspec-format: &x daw\n")
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load(str(repo))
    assert user in str(exc.value) and "line 2" in str(exc.value)


def test_a_symlinked_user_file_is_refused(repo, home, tmp_path):
    write(repo, "version: 1\n")
    real = tmp_path / "elsewhere.yml"
    real.write_text("version: 1\n")
    (home / ".daw").mkdir()
    os.symlink(real, home / ".daw" / "config.yml")
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load(str(repo))
    assert "not a regular file" in str(exc.value)


def test_a_repository_in_home_is_not_read_twice(home, monkeypatch):
    write(home, "version: 1\nspec-format: openspec\n")
    assert [lv for lv, _, _ in daw_config.levels_for(str(home))] == ["organization"]
    assert daw_config.spec_format(str(home)) == "openspec"


def test_a_user_file_alone_applies(repo, home):
    write(home, "version: 1\n")
    assert [lv for lv, _, _ in daw_config.levels_for(str(repo))] == ["user"]
    assert daw_config.spec_format(str(repo)) == "daw"


# ── C7: `daw config show` says what is in force and who set it ────────────────

DAW = os.path.join(SCRIPTS, "daw.py")


def daw(home, *args):
    env = dict(os.environ, HOME=str(home))
    return subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True, env=env)


def test_config_show_json_prints_each_value_with_its_level(tmp_path, home):
    ws, repo = tmp_path / "ws", tmp_path / "ws" / "repo"
    write(ws, "version: 1\nspec-format: openspec\n")
    write(repo, "version: 2\n")
    out = daw(home, "config", "show", "--json", "--repo", str(repo), "--workspace", str(ws))
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"spec-format": {"value": "openspec",
                                                      "level": "organization"}}
    levels = daw_config.levels_for(str(repo), workspace=str(ws))
    assert [lv for lv, _, _ in levels] == ["organization", "repository"]


def test_config_show_reads_the_repository_level_against_the_organization(tmp_path, home):
    ws, repo = tmp_path / "ws", tmp_path / "ws" / "repo"
    write(ws, "version: 1\nspec-format: openspec\n")
    write(repo, "version: 1\nspec-format: daw\n")
    out = daw(home, "config", "show", "--json", "--repo", str(repo), "--workspace", str(ws))
    assert out.returncode == 2 and "`spec-format`" in out.stderr, out.stderr
    assert str(repo / ".daw" / "config.yml") in out.stderr


def test_config_show_prints_lines_and_defaults(repo, home):
    out = daw(home, "config", "show", "--repo", str(repo))
    assert out.returncode == 0 and "none" in out.stdout, out.stdout + out.stderr
    write(repo, "version: 1\n")
    out = daw(home, "config", "show", "--repo", str(repo))
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "spec-format: daw  (default)"
    out = daw(home, "config", "show", "--json", "--repo", str(repo), "--workspace", str(repo))
    assert json.loads(out.stdout) == {"spec-format": {"value": "daw", "level": "default"}}


def test_config_show_exits_2_on_a_config_it_cannot_read(repo, home):
    write(repo, "version: 1\nspec-format: markdown\n")
    out = daw(home, "config", "show", "--json", "--repo", str(repo))
    assert out.returncode == 2 and "markdown" in out.stderr and out.stdout == ""
