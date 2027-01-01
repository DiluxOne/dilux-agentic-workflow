"""The config's three levels: organization, repository and user (#98).

One reader, `daw/scripts/daw_config.py`, now reads nested files (version 2),
refuses a schema key that does not say who may change it, and resolves the
levels so that a lower one may only move a value the way the organization
allows. Every refusal here has its fault in `scripts/mutate.py`.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")

# The schema's defaults every effective config carries (#104's and #106's `tickets.*`).
TICKETS = {"tickets": {"id-source": "counter", "heartbeat-minutes": 5, "lease-minutes": 30, "clock-tolerance-minutes": 5},
           # #109's limits, where a ticket parks on its own.
           "limits": {"gate-attempts": 3, "review-rounds": 3, "ticket-minutes": 180},
           "parallel": {"blocks": 1},
           # #156's limits of a ticket's size.
           "split": {"criteria": 7, "modules": 3}}
# The default #111 added (`run.full-access`), and #112's tool and tools: `load` carries them.
RUN_DEFAULTS = {"run": {"full-access": False, "timeout-minutes": 20, "tool": "claude",
                        "tools": ["claude", "codex", "copilot", "cursor", "gemini", "opencode"]}}
SHOWN = {"tickets.id-source": {"value": "counter", "level": "default"},
         "tickets.heartbeat-minutes": {"value": 5, "level": "default"},
         "tickets.lease-minutes": {"value": 30, "level": "default"},
         "tickets.clock-tolerance-minutes": {"value": 5, "level": "default"},
         "limits.gate-attempts": {"value": 3, "level": "default"},
         "limits.review-rounds": {"value": 3, "level": "default"},
         "limits.ticket-minutes": {"value": 180, "level": "default"},
         "parallel.blocks": {"value": 1, "level": "default"},
         "split.criteria": {"value": 7, "level": "default"},
         "split.modules": {"value": 3, "level": "default"},
         "run.timeout-minutes": {"value": 20, "level": "default"}}
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "config", "levels.schema.json")


# The defaults #105 added (`verify.*`): `load` and `config show` carry them.
VERIFY_DEFAULTS = {"verify": {"allow-no-ticket": False, "allow-legacy": True}}
SHOWN_DEFAULTS = {"run.full-access": {"value": False, "level": "default"},
                  "run.tool": {"value": "claude", "level": "default"},
                  "run.tools": {"value": ["claude", "codex", "copilot", "cursor", "gemini",
                                          "opencode"], "level": "default"},
                  "verify.allow-legacy": {"value": True, "level": "default"},
                  "verify.allow-no-ticket": {"value": False, "level": "default"}}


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
    write(repo, "version: 1\nforge: azure\n")
    levels = daw_config.levels_for(str(repo))
    assert [lv for lv, _, _ in levels] == ["organization"]
    effective, origin = daw_config.resolve(levels)
    assert effective["forge"] == "azure"
    assert origin["forge"] == "organization"
    assert daw_config.forge(str(repo)) == "azure"
    assert daw_config.load(str(repo)) == {"version": 1, "forge": "azure", **VERIFY_DEFAULTS, **TICKETS, **RUN_DEFAULTS}


def test_a_missing_value_comes_from_the_schema_default(repo, monkeypatch):
    # The bundled schema has no default left since `spec-format` retired
    # (#101): the fixture's `kind` carries one, read through the real loader.
    monkeypatch.setattr(daw_config, "SCHEMA", FIXTURE)
    write(repo, "version: 1\n")
    effective, origin = daw_config.resolve(daw_config.levels_for(str(repo)))
    assert effective["kind"] == "daw" and origin["kind"] == "default"


def test_no_file_at_any_level_is_still_none(repo):
    assert daw_config.levels_for(str(repo)) == []
    assert daw_config.load(str(repo)) is None
    assert daw_config.forge(str(repo)) is None


def test_the_bundled_schema_declares_both_keywords(repo):
    props = daw_config.load_schema()["properties"]
    assert props["version"]["enum"] == [1, 2]
    assert props["forge"]["x-daw-levels"] == ["organization", "repository"]
    assert props["forge"]["x-daw-merge"] == "own"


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
    assert daw_config.load_schema()["properties"]["forge"]["x-daw-merge"] == "own"


def test_the_bundled_schema_is_checked_when_it_loads(tmp_path, monkeypatch):
    bad = json.load(open(daw_config.SCHEMA))
    del bad["properties"]["forge"]["x-daw-levels"]
    path = tmp_path / "config.schema.json"
    path.write_text(json.dumps(bad))
    monkeypatch.setattr(daw_config, "SCHEMA", str(path))
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load_schema()
    assert "`forge`" in str(exc.value)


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
    ("suite.none", {"type": "integer"}, "`unasked` needs type: string"),
    ("suite.command", {"type": None, "x_daw_merge": "unasked", "enum": ["a"]},
     "`unasked` needs type: string"),
    ("editor", {"x_daw_merge": "unasked"}, "an array `asks` beside it"),
])
def test_a_key_whose_daw_keywords_do_not_fit_fails_to_load(dotted, change, why):
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.check_schema(_with(dotted, **change))
    assert "`%s`" % dotted in str(exc.value) and why in str(exc.value), str(exc.value)


def test_unasked_fits_only_beside_the_list_that_asks():
    for change in ({"x_daw_merge": "own"}, {"x_daw_merge": "subset"}):
        with pytest.raises(daw_config.Invalid) as exc:
            daw_config.check_schema(_with("suite.asks", **change))
        assert "`suite.none`" in str(exc.value) and "`superset`" in str(exc.value)
    # At the top of the file nothing can stand alone: `version` is always there.
    rules = schema()
    rules["properties"].update(rules["properties"].pop("suite")["properties"])
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.check_schema(rules)
    assert "`none`" in str(exc.value) and "`unasked`" in str(exc.value)


def _narrowed(levels, how="subset"):
    """The test schema with `size`'s list one that other levels may set too."""
    rules = _with("sizes", x_daw_levels=levels, x_daw_merge=how)
    assert rules["properties"]["size"]["x-daw-allowed-in"] == "sizes"
    return rules


def test_an_allowed_list_may_be_one_a_repository_only_narrows():
    assert daw_config.check_schema(_narrowed(["organization", "repository"]))
    for rules in (_narrowed(["organization", "repository", "user"]),
                  _narrowed(["repository"]),
                  _narrowed(["organization", "repository"], "superset"),
                  _narrowed(["organization", "repository"], "own")):
        with pytest.raises(daw_config.Invalid) as exc:
            daw_config.check_schema(rules)
        assert "`size`" in str(exc.value) and "x-daw-allowed-in" in str(exc.value)


def test_a_subset_list_may_be_held_to_an_allowed_list():
    rules = _with("tools", x_daw_allowed_in="sizes")
    top = {"version": 2, "sizes": ["small", "medium"]}
    got, _ = daw_config.resolve([("organization", ORG, dict(top, tools=["small"]))], rules)
    assert got["tools"] == ["small"]
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.resolve([("organization", ORG, dict(top, tools=["small", "large"]))], rules)
    said = str(exc.value)
    assert "`tools`" in said and '"large"' in said and "`allowed-in`" in said, said
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.check_schema(_with("tools", x_daw_allowed_in="size"))
    assert "`tools`" in str(exc.value) and "x-daw-allowed-in" in str(exc.value)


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


def test_an_unasked_reason_may_not_cover_what_a_higher_level_asks_for():
    """Between the repository and a person too: the rule is of any two levels."""
    asked = ("organization", ORG, {"version": 2, "suite": {"asks": ["src/**"]}})
    reason = {"version": 2, "suite": {"none": "slow"}}
    for below in ([("repository", REPO, reason)],
                  [("repository", REPO, {"version": 2}), ("user", USER, reason)]):
        with pytest.raises(daw_config.Invalid) as exc:
            resolve(asked, *below)
        said = str(exc.value)
        for part in ("`suite.none`", "`suite.asks`", '"slow"', "src/**", ORG, below[-1][1]):
            assert part in said, said
    # Asked by nobody, an empty list included, the reason is all that is left.
    effective, origin = resolve(
        ("organization", ORG, {"version": 2, "suite": {"asks": [], "command": "make"}}),
        ("repository", REPO, reason))
    assert effective["suite"] == {"none": "slow"}
    assert [k for k in origin if k.startswith("suite")] == ["suite.none"]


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
        resolve(("repository", REPO, {"version": 2, "kind": "openspec"}))
    assert "`kind`" in str(exc.value) and REPO in str(exc.value)
    effective, origin = resolve(("user", USER, {"version": 2, "editor": "vim",
                                                "models": {"names": ["m"]}}))
    assert effective["models"]["names"] == ["m"] and origin["models.names"] == "user"
    assert origin["editor"] == "user"


def test_the_real_user_file_is_read_from_home(repo, home):
    write(repo, "version: 1\nforge: azure\n")
    user = write(home, "version: 1\nforge: github\n")
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.forge(str(repo))
    assert "`forge`" in str(exc.value) and user in str(exc.value)


def test_a_broken_user_file_is_named(repo, home):
    write(repo, "version: 1\n")
    user = write(home, "version: 1\nforge: &x github\n")
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load(str(repo))
    assert user in str(exc.value) and "line 2" in str(exc.value)
    assert "(the user level)" in str(exc.value)


def test_a_symlinked_user_file_is_refused(repo, home, tmp_path):
    write(repo, "version: 1\n")
    real = tmp_path / "elsewhere.yml"
    real.write_text("version: 1\n")
    (home / ".daw").mkdir()
    os.symlink(real, home / ".daw" / "config.yml")
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.load(str(repo))
    assert "not a regular file" in str(exc.value)
    # The path alone does not say which level it is; the refusal does.
    assert "(the user level)" in str(exc.value)


def test_a_repository_in_home_is_not_read_twice(home, monkeypatch):
    write(home, "version: 1\nforge: azure\n")
    assert [lv for lv, _, _ in daw_config.levels_for(str(home))] == ["organization"]
    assert daw_config.forge(str(home)) == "azure"


def test_a_user_file_alone_applies(repo, home):
    write(home, "version: 1\n")
    assert [lv for lv, _, _ in daw_config.levels_for(str(repo))] == ["user"]
    assert daw_config.load(str(repo)) == {"version": 1, **VERIFY_DEFAULTS, **TICKETS, **RUN_DEFAULTS}


# ── C7: `daw config show` says what is in force and who set it ────────────────

DAW = os.path.join(SCRIPTS, "daw.py")


def daw(home, *args):
    env = dict(os.environ, HOME=str(home))
    return subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True, env=env)


def test_config_show_json_prints_each_value_with_its_level(tmp_path, home):
    ws, repo = tmp_path / "ws", tmp_path / "ws" / "repo"
    write(ws, "version: 1\nforge: azure\n")
    write(repo, "version: 2\n")
    out = daw(home, "config", "show", "--json", "--repo", str(repo), "--workspace", str(ws))
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"forge": {"value": "azure", "level": "organization"}, **SHOWN_DEFAULTS, **SHOWN}
    levels = daw_config.levels_for(str(repo), workspace=str(ws))
    assert [lv for lv, _, _ in levels] == ["organization", "repository"]


def test_config_show_reads_the_repository_level_against_the_organization(tmp_path, home):
    ws, repo = tmp_path / "ws", tmp_path / "ws" / "repo"
    # No bundled key is `fixed` since `spec-format` retired (#101): `forge` is
    # `own`, so the repository's value is the one in force, and show says so.
    write(ws, "version: 1\nforge: azure\n")
    write(repo, "version: 1\nforge: github\n")
    out = daw(home, "config", "show", "--json", "--repo", str(repo), "--workspace", str(ws))
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"forge": {"value": "github", "level": "repository"}, **SHOWN_DEFAULTS, **SHOWN}
    write(home, "version: 1\nforge: azure\n")
    out = daw(home, "config", "show", "--json", "--repo", str(repo), "--workspace", str(ws))
    assert out.returncode == 2 and "`forge`" in out.stderr, out.stderr
    assert str(home / ".daw" / "config.yml") in out.stderr


def test_config_show_prints_lines_and_defaults(repo, home):
    out = daw(home, "config", "show", "--repo", str(repo))
    assert out.returncode == 0 and "none" in out.stdout, out.stdout + out.stderr
    write(repo, "version: 1\nforge: github\n")
    out = daw(home, "config", "show", "--repo", str(repo))
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "\n".join(
        ["forge: github  (organization)"]
        + sorted(["run.full-access: false  (default)", "run.tool: claude  (default)",
                  'run.tools: ["claude", "codex", "copilot", "cursor", "gemini", "opencode"]'
                  "  (default)"]
                 + ["%s: %s  (default)" % (k, v["value"]) for k, v in SHOWN.items()])
        + ["verify.allow-legacy: true  (default)", "verify.allow-no-ticket: false  (default)"])
    out = daw(home, "config", "show", "--json", "--repo", str(repo), "--workspace", str(repo))
    assert json.loads(out.stdout) == {"forge": {"value": "github", "level": "organization"}, **SHOWN_DEFAULTS, **SHOWN}


def test_config_show_exits_2_on_a_config_it_cannot_read(repo, home):
    write(repo, "version: 1\nforge: markdown\n")
    out = daw(home, "config", "show", "--json", "--repo", str(repo))
    assert out.returncode == 2 and "markdown" in out.stderr and out.stdout == ""


# ── C8: every refusal is tested and has its fault in scripts/mutate.py ────────

@pytest.mark.parametrize("text,why", [
    ("version: 2\nflow: [a] b\n", "line 2: text after the closing `]`"),
    ("version: 2\nflow: [a, , b]\n", "line 2: an empty item"),
    ("version: 2\n...\nflow: 1\n", "line 3: text after the end of the document"),
    ("version: 2\ntools:\n  - a\n  b: 1\n", "line 4: expected a list item"),
    ("- a\n", "line 1: a list item where `key: value` was expected"),
    ("version: 2\nmodels:\n", "line 2: `models` has no value"),
    ("version: 2\nmodels:\n  - a: 1\n", "line 3: a list of anything other than scalars"),
])
def test_the_rest_of_what_the_parser_refuses(text, why):
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.parse(text)
    assert why in str(exc.value), str(exc.value)


@pytest.mark.parametrize("rules,why", [
    ([], "the schema is not an object"),
    ({"type": "object", "pattern": "x", "properties": {}}, "the schema uses pattern"),
    ({"type": "object", "properties": {"k": 1}}, "`k` is not an object"),
    ({"type": "object", "properties": {"k": {
        "type": "array", "items": {"type": "string", "pattern": "x"},
        "x-daw-levels": ["organization"], "x-daw-merge": "own"}}}, "`k` items use pattern"),
])
def test_what_the_schema_check_refuses_at_the_top(rules, why):
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.check_schema(rules)
    assert why in str(exc.value), str(exc.value)


def test_a_type_the_validator_does_not_know_is_refused():
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.validate({"version": 2, "limit": 1.5}, _with("limit", type="number"))
    assert "type 'number'" in str(exc.value)


def test_two_organization_files_cannot_both_set_a_fixed_key():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "kind": "openspec"}),
                ("organization", REPO, {"version": 2, "kind": "daw"}))
    assert "`fixed`" in str(exc.value) and "`kind`" in str(exc.value)


def test_resolve_refuses_an_unknown_level_and_an_invalid_file():
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("team", ORG, {"version": 2}))
    assert "'team' is not a level" in str(exc.value)
    with pytest.raises(daw_config.Invalid) as exc:
        resolve(("organization", ORG, {"version": 2, "limit": "many"}))
    assert ORG in str(exc.value) and "`limit` must be an integer" in str(exc.value)


# Each refusal: a piece of its message in daw_config.py, and a piece of the
# label of the fault in scripts/mutate.py that takes it away.
REFUSALS = [
    ("is YAML this reader does not read", "anchors, aliases and tags are read"),
    ("a list of anything other than scalars is not read\" % lineno)",
     "a flow list may hold a list"),
    ("text after the closing `]`", "text after a flow list"),
    ("an empty item in the list", "an empty flow list item"),
    ("the list is never closed", "a flow list never closed"),
    ("a tab in the indentation", "a tab in the indentation"),
    ("a second document", "a second document"),
    ("text after the end of the document", "text after `...`"),
    ("nested deeper than four levels", "nesting deeper than four levels"),
    ("`%s` has no value\" % (pline", "a key with nothing under it"),
    ("`%s` has no value\" % (pending", "a last key with nothing under it"),
    ("does not match any level above it", "uneven indentation"),
    ("expected a list item", "a mapping line inside a block list"),
    ("a list of anything other than scalars is not read\"\n", "a block list may hold"),
    ("a list item where `key: value` was expected", "a list item where a key belongs"),
    ("is written twice", "a nested key written twice"),
    ("version 1 is flat", "a version 1 file may nest"),
    ("the schema is not an object", "a schema that is not an object"),
    ("the schema's `%s` is not an object", "a schema key that is not an object"),
    ("the schema's `%s` uses %s, which this reader does not check\"\n                          % (dotted",
     "a schema key with an unknown keyword"),
    ("has no x-daw-levels", "a schema key without x-daw-levels"),
    ("it must list some of", "a schema key with wrong x-daw-levels"),
    ("has no x-daw-merge", "a schema key without x-daw-merge"),
    ("it must be one of %s\"", "a schema key with an unknown x-daw-merge"),
    ("where its parent `%s` may not", "a leaf settable where its parent is not"),
    ("is `fixed`, which only the organization sets", "a `fixed` key other levels may set"),
    ("items use %s", "list items with an unknown keyword"),
    ("is an object, so its x-daw-merge", "an object that merges like a leaf"),
    ("needs type: integer", "`lower` or `higher` on a non-integer"),
    ("needs type: array", "`subset` or `superset` on a non-array"),
    ("needs an \"", "`stricter-enum` without an enum"),
    ("so its x-daw-allowed-in", "`allowed-in` without its organization list"),
    ("which only an `allowed-in`", "x-daw-allowed-in on another key"),
    ("which this reader does not check\"\n                      % (name, rule[\"type\"])",
     "a type the validator does not know"),
    ("must be at least", "a value under its minimum"),
    ("must be at most", "a value over its maximum"),
    ("\"%s[%d]\"", "list items unchecked"),
    ("only the organization sets it (`fixed`)", "a second organization file moves a `fixed`"),
    ("a lower level may only lower it", "a lower level raises a `lower` number"),
    ("a lower level may only raise it", "a lower level lowers a `higher` number"),
    ("may only drop items", "a lower level adds to a `subset` list"),
    ("may only add items", "a lower level drops from a `superset` list"),
    ("may only move it towards", "a lower level loosens a `stricter-enum`"),
    ("which is not in `%s`", "an `allowed-in` value outside the organization's list"),
    ("is not a level", "an unknown level"),
    ("raise Invalid(\"%s: %s\" % (path", "a file that breaks the schema is resolved"),
    ("cannot be set at the %s level", "a level sets a key its x-daw-levels leaves out"),
    ("is not a regular file", "a symlinked config file is read"),
    ("(the user level)", "a broken user file is not named"),
]


def test_read_alone_refuses_a_file_that_breaks_the_schema(repo):
    path = write(repo, "version: 1\nforge: markdown\n")
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.read(path)
    assert "markdown" in str(exc.value)


def test_every_refusal_has_its_fault_in_mutate():
    source = open(os.path.join(SCRIPTS, "daw_config.py"), encoding="utf-8").read()
    mutate = _load("mutate_for_config", "scripts/mutate.py")
    labels = [label for label, fault in mutate.MUTATIONS
              if getattr(fault, "probe", (None, None))[1] == "daw/scripts/daw_config.py"]
    for message, label in REFUSALS:
        assert message in source, "the refusal %r is gone from daw_config.py" % message
        assert any(label in got for got in labels), \
            "no fault in scripts/mutate.py takes away %r (label with %r)" % (message, label)
    sites = len(re.findall(r"raise Invalid\(|\brefuse\(\"", source))
    assert len(labels) >= len(REFUSALS) >= 45, (len(labels), len(REFUSALS), sites)


# ── #118: `parallel.blocks` is the organization's and the person's ───────────

def blocks_of(org=None, project=None, user=None):
    """`parallel.blocks` as the bundled schema resolves it, from the levels given."""
    texts = [(level, "%s's file" % level, "version: 2\nparallel:\n  blocks: %d\n" % value)
             for level, value in (("organization", org), ("repository", project), ("user", user))
             if value is not None]
    effective, origin = daw_config.resolve(
        [(level, label, daw_config.parse(text)) for level, label, text in texts])
    return effective["parallel"]["blocks"], origin["parallel.blocks"]


def test_118_a_person_raises_their_own_and_never_past_the_organization():
    got = blocks_of
    assert got(org=1)[0] == 1 and got(user=4) == (4, "user")
    assert got(org=3, user=2) == (2, "user") and got(org=3) == (3, "organization")
    with pytest.raises(daw_config.Invalid) as why:
        got(org=2, user=3)
    assert "parallel.blocks" in str(why.value) and "lower" in str(why.value), why.value


def test_118_a_repository_cannot_set_how_many_blocks_run_at_once():
    with pytest.raises(daw_config.Invalid) as why:
        blocks_of(org=3, project=1)
    assert "parallel" in str(why.value) and "repository" in str(why.value), why.value


# ── #156: the limits of a ticket's size are the organization's alone ─────────

def size_limit(key="criteria", level=None, value=None):
    """`split.<key>` as the bundled schema resolves it, set at `level`."""
    texts = [] if level is None else [(level, daw_config.parse(
        "version: 2\nsplit:\n  %s: %s\n" % (key, value)))]
    effective, origin = daw_config.resolve([(lv, "%s's file" % lv, data) for lv, data in texts])
    return effective["split"][key], origin["split." + key]


def test_156_the_ceiling_of_a_part_is_seven_or_what_the_organization_says():
    assert size_limit() == (7, "default")
    assert size_limit("criteria", "organization", 12) == (12, "organization")


def test_156_a_ticket_touches_three_modules_or_what_the_organization_says():
    assert size_limit("modules") == (3, "default")
    assert size_limit("modules", "organization", 5) == (5, "organization")


@pytest.mark.parametrize("key", ["criteria", "modules"])
@pytest.mark.parametrize("level,value", [("repository", 5), ("user", 5), ("organization", 0),
                                         ("organization", "many")])
def test_156_no_other_level_sets_it_and_it_is_a_number_from_one(key, level, value):
    with pytest.raises(daw_config.Invalid) as why:
        size_limit(key, level, value)
    assert "split" in str(why.value), why.value
