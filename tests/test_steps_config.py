"""#258, C6: `steps.paths.<kind>` and `steps.bug-files` of `.daw/config.yml`.

A repository adds to its organization's rules and lowers its limit; one that
takes a glob away or raises the limit is refused when the config is resolved,
naming the key and both files. A glob that can never match is refused when the
rules are read. Nothing has a schema default, so a config that sets no `steps`
is what it was.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
MODULE = os.path.join(SCRIPTS, "daw_steps.py")
SCHEMA = os.path.join(ROOT, "daw", "config.schema.json")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import daw_config  # noqa: E402

ORG = "/ws/.daw/config.yml"
KINDS = ("sensitive", "interface", "instructions", "code", "documentation")


def steps():
    """The module, asked for inside a test: without it the test fails an assertion."""
    assert os.path.isfile(MODULE), "daw/scripts/daw_steps.py is not there"
    import daw_steps
    return daw_steps


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    home, r = tmp_path / "home", tmp_path / "proj"
    home.mkdir()
    r.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return r


def write(repo, text):
    """The repository's config; `steps` has to be a setting, or the test fails
    here, on an assertion."""
    with open(SCHEMA, encoding="utf-8") as fh:
        assert "steps" in json.load(fh)["properties"], "`steps` is not a setting"
    path = repo / ".daw" / "config.yml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)


def resolved(repo, organization, repository):
    write(repo, repository)
    return daw_config.resolve(daw_config.levels_for(str(repo), organization=(ORG, organization)))


def paths(kind, *globs):
    return "version: 2\nsteps:\n  paths:\n    %s: %s\n" % (kind, json.dumps(list(globs)))


def limit(n):
    return "version: 2\nsteps:\n  bug-files: %s\n" % n


def names(rows):
    return [row["step"] for row in rows]


def test_the_keys_are_in_the_schema():
    with open(SCHEMA, encoding="utf-8") as fh:
        top = json.load(fh)["properties"]
    assert "steps" in top, "`steps` is not a setting"
    keys = top["steps"]["properties"]
    assert sorted(keys["paths"]["properties"]) == sorted(KINDS)
    for rule in [keys["bug-files"], *keys["paths"]["properties"].values()]:
        assert rule["x-daw-levels"] == ["organization", "repository"]
        assert "default" not in rule


# ── C6 ───────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_c6_a_repository_that_takes_a_rule_away_is_refused(repo, kind):
    with pytest.raises(daw_config.Invalid) as why:
        resolved(repo, paths(kind, "src/pay/**", "src/id/**"), paths(kind, "src/pay/**", "x/**"))
    for said in ("`steps.paths.%s`" % kind, ORG, ".daw/config.yml", "superset", "`src/id/**`"):
        assert said in str(why.value)


@pytest.mark.parametrize("kind", KINDS)
def test_a_repository_adds_to_the_rules_of_its_organization(repo, kind):
    effective, origin = resolved(repo, paths(kind, "src/pay/**"),
                                 paths(kind, "src/pay/**", "src/id/**"))
    assert effective["steps"]["paths"][kind] == ["src/pay/**", "src/id/**"]
    assert origin["steps.paths.%s" % kind] == "repository"
    # One it says nothing of stays as the organization set it.
    effective, _ = resolved(repo, paths(kind, "src/pay/**"), "version: 2\n")
    assert effective["steps"]["paths"] == {kind: ["src/pay/**"]}


def test_c6_a_repository_that_raises_the_limit_is_refused(repo):
    with pytest.raises(daw_config.Invalid) as why:
        resolved(repo, limit(2), limit(3))
    for said in ("`steps.bug-files`", ORG, ".daw/config.yml", "lower"):
        assert said in str(why.value)
    assert resolved(repo, limit(2), limit(0))[0]["steps"]["bug-files"] == 0


@pytest.mark.parametrize("text", [limit(-1), limit("many"), paths("secret", "x"),
                                  "version: 2\nsteps:\n  paths:\n    code: src\n"])
def test_a_value_that_is_no_rule_is_refused(repo, text):
    write(repo, text)
    with pytest.raises(daw_config.Invalid, match="steps"):
        daw_config.load(str(repo))


def test_a_config_with_no_steps_resolves_as_before(repo):
    write(repo, "version: 2\nforge: github\n")
    assert "steps" not in daw_config.load(str(repo))


# ── What the rules take from the config ──────────────────────────────────────

def of(repo, type_, files):
    data = daw_config.load(str(repo))
    module = steps()
    return module.owed(type_, files, module.rules_of(data),
                       module.facts_of(str(repo), data, files), [])


@pytest.mark.parametrize("kind, wanted", [
    ("sensitive", ["change", "spec", "threat", "test-first", "sast", "verify", "commit", "pr"]),
    ("interface", ["change", "spec", "test-first", "sast", "verify", "commit", "pr"]),
    ("instructions", ["spec", "test-first", "sast", "verify", "commit", "pr"]),
    ("code", ["test-first", "sast", "commit", "pr"]),
    ("documentation", ["commit", "pr"]),
])
def test_an_added_rule_says_what_a_path_is(repo, kind, wanted):
    write(repo, paths(kind, "infra/*.tf"))
    rows = of(repo, "TASK", ["infra/main.tf"])
    assert names(rows) == wanted
    for row in rows:
        if row["path"] and row["step"] != "verify":
            assert "`infra/*.tf` of `steps.paths.%s`" % kind in row["rule"]


@pytest.mark.parametrize("glob, why", [
    ("", "empty"), ("/src/**", "absolute"), ("~/src/**", "absolute"), ("src/../x/**", "`..`"),
    ("./src/**", "as git writes it"), ("src/pay/", "a folder"),
])
def test_a_glob_that_can_never_match_is_refused(repo, glob, why):
    write(repo, paths("sensitive", "src/id/**", glob))
    with pytest.raises(steps().Unreadable) as said:
        steps().rules_of(daw_config.load(str(repo)))
    assert "`steps.paths.sensitive`" in str(said.value) and why in str(said.value)
    got = command(repo, "--type", "TASK", "--file", "README.md")
    assert got.returncode == 2 and got.stdout == "" and "steps.paths.sensitive" in got.stderr


def test_a_built_in_glob_that_can_never_match_is_refused(repo, monkeypatch):
    rules = repo / "rules.json"
    rules.write_text(json.dumps(dict.fromkeys(KINDS, ["/x"])))
    monkeypatch.setattr(steps(), "RULES", str(rules))
    with pytest.raises(steps().Unreadable, match=r"rules\.json"):
        steps().rules_of(None)


# ── `steps.bug-files` ────────────────────────────────────────────────────────

FOUR = ["a.py", "b.py", "c.py", "d.py"]


def test_a_bug_over_the_limit_owes_the_spec(repo):
    """3 when nobody sets it: the fourth file is one too many."""
    assert "spec" not in names(of(repo, "BUG", FOUR[:3]))
    rows = {row["step"]: row for row in of(repo, "BUG", FOUR)}
    assert "`steps.bug-files` (3)" in rows["spec"]["rule"] and "verify" in rows
    for type_ in ("DOC", "TASK"):
        assert "spec" not in names(of(repo, type_, FOUR))
    # The same with no facts at all: the default is `owed`'s own.
    rules = steps().rules_of(None)
    assert "spec" in names(steps().owed("BUG", FOUR, rules, {}, []))
    assert "spec" not in names(steps().owed("BUG", FOUR[:3] + ["a.py"], rules, {}, []))


def test_the_limit_is_the_one_the_config_sets(repo):
    write(repo, limit(1))
    assert "spec" not in names(of(repo, "BUG", FOUR[:1]))
    assert "spec" in names(of(repo, "BUG", FOUR[:2]))
    write(repo, limit(0))
    assert "spec" in names(of(repo, "BUG", FOUR[:1]))


def test_tests_and_documentation_do_not_count(repo):
    write(repo, "version: 2\ntests:\n  local:\n    paths: [\"checks/**\"]\n"
                "  levels:\n    e2e:\n      paths: [\"browser/**\"]\n")
    free = ["README.md", "docs/a.md", "tests/a.py", "src/test_b.py", "src/a.test.js",
            "checks/a.py", "browser/a.ts"]
    assert "spec" not in names(of(repo, "BUG", FOUR[:3] + free))
    assert "spec" in names(of(repo, "BUG", FOUR + free))


# ── The command ──────────────────────────────────────────────────────────────

def command(repo, *args):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "daw.py"), "steps", *args,
                           "--repo", str(repo)], capture_output=True, text=True, timeout=60)


def test_the_command_reads_the_config(repo):
    write(repo, paths("sensitive", "docs/pay*"))
    got = command(repo, "--type", "DOC", "--file", "docs/payments.md")
    assert got.returncode == 0, got.stderr
    assert "threat      sensitive: `docs/pay*` of `steps.paths.sensitive`  [docs/payments.md]" \
        in got.stdout.splitlines()


def test_a_config_nobody_can_read_is_no_answer(repo):
    write(repo, limit("many"))
    got = command(repo, "--type", "DOC")
    assert got.returncode == 2 and got.stdout == "" and "steps.bug-files" in got.stderr
