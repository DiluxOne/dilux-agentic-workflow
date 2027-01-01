"""#258: the steps a change owes, `daw steps`, by its type and by its paths.

`daw/scripts/daw_steps.py` holds the rule (`owed`, pure) and
`daw/rules/path-rules.json` the kinds of a path. C4: a skill's `SKILL.md` and
`AGENTS.md` are not documentation, and a guide for people owes only the commit
and the pull request. Around it: what each type and each kind owes, that `spec`
and `verify` go together, that nothing takes a step away, and what the command
prints. What nobody can judge is `tests/test_steps_unknown.py`'s, and the keys
of `.daw/config.yml` are `tests/test_steps_config.py`'s.
"""
import fnmatch
import importlib.util
import itertools
import json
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
ALWAYS = ["commit", "pr"]
LATER = "decided when the Spec or the cause names the files"


@pytest.fixture(scope="module")
def steps():
    assert os.path.isfile(MODULE), "daw/scripts/daw_steps.py is not there"
    assert os.path.isfile(RULES), "daw/rules/path-rules.json is not there"
    import daw_steps
    return daw_steps


@pytest.fixture(scope="module")
def built_in(steps):
    return steps.rules_of(None)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """An empty repository, and a HOME and a project of its own."""
    home, r = tmp_path / "home", tmp_path / "proj"
    home.mkdir()
    r.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return r


def owed(steps, type_, files, rules, added=(), facts=None):
    return steps.owed(type_, files, rules, facts or {}, added)


def names(rows):
    return [row["step"] for row in rows]


def by_step(rows):
    return {row["step"]: row for row in rows}


def with_added(rules, **kinds):
    return {"built-in": rules["built-in"], "added": kinds}


def in_order(*wanted):
    return [s for s in ORDER if s in wanted]


def test_the_rule_its_data_and_the_command_are_there():
    for path in (MODULE, RULES):
        assert os.path.isfile(path), path
    with open(os.path.join(SCRIPTS, "daw.py"), encoding="utf-8") as fh:
        assert "daw_steps.main(args)" in fh.read()


# ── C4 ───────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["skills/daw-help/SKILL.md", "AGENTS.md", "docs/x/AGENTS.md",
                                  "SKILL.md", "Skills/Help/skill.MD"])
def test_c4_what_an_agent_obeys_is_not_documentation(steps, built_in, path):
    rows = by_step(owed(steps, "DOC", [path], built_in))
    assert set(rows) == {"spec", "test-first", "sast", "verify", "commit", "pr"}
    assert "instructions" in rows["spec"]["rule"] and rows["spec"]["path"] == path


@pytest.mark.parametrize("type_", TYPES)
@pytest.mark.parametrize("path", ["docs/guide.md", "README.md", "docs/API/Users.MD", "LICENSE",
                                  "docs/setup.rst"])
def test_c4_a_guide_for_people_owes_the_commit_and_the_pull_request(steps, built_in, type_, path):
    assert names(owed(steps, type_, [path], built_in)) == ALWAYS


# ── The kinds ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path, kind, more", [
    ("src/app.py", "code", []),
    ("skills/daw-help/SKILL.md", "instructions", ["spec", "verify"]),
    ("proto/user.proto", "interface", ["spec", "verify", "change"]),
    ("src/auth.py", "sensitive", ["spec", "verify", "change", "threat"]),
])
def test_each_kind_owes_what_the_one_below_it_owes_and_more(steps, built_in, path, kind, more):
    rows = owed(steps, "TASK", [path], built_in)
    assert names(rows) == in_order("test-first", "sast", "commit", "pr", *more)
    first = by_step(rows)["test-first"]
    assert kind in first["rule"] and first["path"] == path
    assert any("`%s`" % glob in first["rule"] for glob in built_in["built-in"][kind])


@pytest.mark.parametrize("path, kind", [
    (".claude/hooks/x.sh", "instructions"), ("agents/reviewer.md", "instructions"),
    ("commands/ship.md", "instructions"), ("skills/x/reference/table.md", "instructions"),
    ("CLAUDE.md", "instructions"), ("GEMINI.md", "instructions"),
    ("AGENTS.override.md", "instructions"), ("daw/rules/code.instructions.md", "instructions"),
    (".github/copilot-instructions.md", "instructions"),
    ("docs/build.sh", "code"), ("types/index.d.ts", "interface"),
    ("api/openapi.yaml", "sensitive"), ("openapi.yaml", "interface"),
    (".github/workflows/ci.yml", "sensitive"),
])
def test_the_built_in_kinds(steps, built_in, path, kind):
    assert kind in by_step(owed(steps, "DOC", [path], built_in))["sast"]["rule"]


def test_the_strictest_kind_of_a_path_counts(steps, built_in):
    """`src/auth.py` is code and sensitive; a skill about secrets is both too."""
    for path in ("src/auth.py", "skills/secrets/SKILL.md"):
        assert "sensitive" in by_step(owed(steps, "DOC", [path], built_in))["threat"]["rule"]


def test_case_does_not_count(steps, built_in):
    rows = by_step(owed(steps, "TASK", ["SRC/Auth/Login.PY"], built_in))
    assert "sensitive" in rows["threat"]["rule"]
    added = with_added(built_in, sensitive=["Src/Pay/**"])
    rows = by_step(owed(steps, "TASK", ["src/pay/run.py"], added))
    assert "`Src/Pay/**`" in rows["threat"]["rule"]


def test_a_document_for_people_is_sensitive_only_by_an_added_rule(steps, built_in):
    path = "docs/auth.md"
    assert names(owed(steps, "TASK", [path], built_in)) == ALWAYS
    rows = by_step(owed(steps, "TASK", [path], with_added(built_in, sensitive=["docs/auth*"])))
    assert "threat" in rows
    assert "steps.paths.sensitive" in rows["threat"]["rule"]
    assert "`docs/auth*`" in rows["threat"]["rule"] and rows["threat"]["path"] == path


def test_an_added_documentation_rule_takes_nothing_from_a_stricter_one(steps, built_in):
    added = with_added(built_in, documentation=["**"])
    for path in ("src/auth.py", "src/app.py", "AGENTS.md", "proto/user.proto"):
        assert owed(steps, "TASK", [path], added) == owed(steps, "TASK", [path], built_in)
    # It reaches only what no rule knew.
    assert names(owed(steps, "FEAT", ["art/logo.xcf"], added)) == ALWAYS


def test_the_built_in_rules_are_the_five_kinds(steps):
    with open(RULES, encoding="utf-8") as fh:
        rules = json.load(fh)
    assert list(rules) == ["sensitive", "interface", "instructions", "code", "documentation"]
    for kind, globs in rules.items():
        assert globs and all(isinstance(g, str) and g for g in globs), kind
        assert globs == [g.lower() for g in globs], kind


def _quickfix_sensitive():
    spec = importlib.util.spec_from_file_location(
        "validate_transition_258", os.path.join(SCRIPTS, "validate-transition.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.QUICKFIX_SENSITIVE


def test_what_the_short_lane_stops_is_sensitive_here_too(steps, built_in):
    """The two lists do not drift until the short lane goes: for each pattern
    of `QUICKFIX_SENSITIVE`, paths it stops, in a name and in a folder."""
    for pattern in _quickfix_sensitive():
        inside = pattern.strip("*").strip("/")
        paths = ["%s/x.py" % inside, "src/%s/x.py" % inside, "src/a%s" % inside,
                 "src/%s" % inside, "src/a%sb.py" % inside, "src/a%sb/c.py" % inside,
                 "src/a%s/b.py" % inside]
        stopped = [p for p in paths if fnmatch.fnmatch("/" + p, pattern)]
        assert stopped, pattern
        for path in stopped:
            rows = by_step(owed(steps, "TASK", [path], built_in))
            assert "sensitive" in rows["threat"]["rule"], (pattern, path)


# ── The type, `spec` with `verify`, and what is added ────────────────────────

@pytest.mark.parametrize("type_, wanted", [
    ("FEAT", ["change", "spec", "verify"]), ("BUG", ["cause", "bug-test"]),
    ("DOC", []), ("TASK", []),
])
def test_what_each_type_owes(steps, built_in, type_, wanted):
    assert names(owed(steps, type_, [], built_in)) == in_order("commit", "pr", *wanted)
    rows = owed(steps, type_, ["src/app.py"], built_in)
    assert names(rows) == in_order("commit", "pr", "test-first", "sast", *wanted)
    for step in wanted:
        if step != "verify":
            assert type_ in by_step(rows)[step]["rule"] and by_step(rows)[step]["path"] is None


def test_one_file_that_is_not_documentation_brings_the_type_back(steps, built_in):
    assert "cause" in names(owed(steps, "BUG", ["README.md", "src/app.py"], built_in))


def test_verify_is_owed_exactly_when_spec_is(steps, built_in):
    paths = ["README.md", "src/app.py", "AGENTS.md", "proto/a.proto", "src/auth.py"]
    for type_, path, added in itertools.product(TYPES, paths, [[]] + [[s] for s in ORDER]):
        got = names(owed(steps, type_, [path], built_in, added))
        assert ("spec" in got) == ("verify" in got), (type_, path, added)
    rows = by_step(owed(steps, "TASK", ["AGENTS.md"], built_in))
    assert rows["verify"]["path"] == "AGENTS.md"


def test_owe_adds_its_step_and_verify_brings_spec(steps, built_in):
    assert names(owed(steps, "DOC", ["README.md"], built_in, ["threat"])) == ["threat"] + ALWAYS
    for one in ("spec", "verify"):
        rows = owed(steps, "DOC", ["README.md"], built_in, [one])
        assert names(rows) == ["spec", "verify"] + ALWAYS
        assert "--owe" in by_step(rows)[one]["rule"]


def test_a_file_more_or_a_step_more_never_takes_one_away(steps, built_in):
    paths = ["README.md", "src/app.py", "AGENTS.md", "proto/a.proto", "src/auth.py"]
    for type_, one, two in itertools.product(TYPES, paths, paths):
        before = set(names(owed(steps, type_, [one], built_in)))
        assert before <= set(names(owed(steps, type_, [one, two], built_in)))
        assert before <= set(names(owed(steps, type_, [two, one], built_in)))
        for step in ORDER:
            assert before | {step} <= set(names(owed(steps, type_, [one], built_in, [step])))


def test_a_type_or_a_step_nobody_knows_is_refused(steps, built_in):
    with pytest.raises(ValueError, match="CHORE"):
        owed(steps, "CHORE", [], built_in)
    with pytest.raises(ValueError, match="nap"):
        owed(steps, "TASK", [], built_in, ["nap"])


# ── The command ──────────────────────────────────────────────────────────────

def command(repo, *args):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "daw.py"), "steps", *args,
                           "--repo", str(repo)], capture_output=True, text=True, timeout=60)


def printed(got):
    assert got.returncode == 0, got.stderr
    return [line.split(None, 1) for line in got.stdout.splitlines()]


def test_the_command_prints_each_step_with_its_rule_and_its_path(repo):
    rows = printed(command(repo, "--type", "TASK", "--file", "src/auth.py", "--file", "README.md",
                           "--owe", "cause"))
    assert [r[0] for r in rows] == in_order("cause", "change", "spec", "threat", "test-first",
                                            "sast", "verify", "commit", "pr")
    said = dict(rows)
    assert "--owe" in said["cause"] and "src/auth.py" not in said["cause"]
    assert "sensitive" in said["threat"] and "src/auth.py" in said["threat"]
    assert "src/auth.py" not in said["commit"]
    assert os.listdir(repo) == []


def test_with_no_file_what_a_file_could_ask_for_is_decided_later(repo):
    rows = printed(command(repo, "--type", "BUG"))
    now = [step for step, said in rows if LATER not in said]
    later = [step for step, said in rows if LATER in said]
    assert now == in_order("cause", "bug-test", "commit", "pr")
    assert later == ["change", "spec", "threat", "test-first", "sast", "verify"]
    assert [r[0] for r in rows] == now + later
    feat = [step for step, said in printed(command(repo, "--type", "FEAT")) if LATER in said]
    assert feat == ["threat", "test-first", "sast"]
    assert LATER not in command(repo, "--type", "FEAT", "--file", "README.md").stdout


@pytest.mark.parametrize("args", [["--type", "CHORE"], ["--type", "TASK", "--owe", "nap"], []])
def test_the_command_refuses_what_it_does_not_know(repo, args):
    got = command(repo, *args)
    assert got.returncode == 2 and "usage: daw steps" in got.stderr and got.stdout == ""


def test_built_in_rules_nobody_can_read_are_never_an_empty_answer(steps, repo, monkeypatch,
                                                                  capsys):
    import daw
    broken = repo / "rules.json"
    for text in (None, "{", "[]", '{"code": ["**/*.py"]}',
                 json.dumps(dict.fromkeys(steps.KINDS, []))):
        if text is not None:
            broken.write_text(text)
        monkeypatch.setattr(steps, "RULES", str(broken))
        assert daw.main(["steps", "--type", "TASK", "--repo", str(repo)]) == 2, text
        out, err = capsys.readouterr()
        assert out == "" and "rules.json" in err, text
