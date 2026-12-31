"""The family file has one format and one reader (#151).

`daw/scripts/families.py` reads `families.yml`, the file that says which
repositories make up each family, and `docs/FAMILY-FORMAT.md` is its contract:
the directory of examples beside it gives, for each file, the JSON or the
errors expected of it, and `daw/family.schema.json` is the shape of the
normalised JSON. These tests hold the reader to all three.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest

import conftest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
READER = os.path.join(ROOT, "daw", "scripts", "families.py")
SCHEMA = os.path.join(ROOT, "daw", "family.schema.json")
EXAMPLES = os.path.join(ROOT, "docs", "family-format", "examples")
DEFAULT_HOLDER = "acme/factory"


def need(path):
    """An assertion, not a crash, when a file the feature adds is missing: the
    "Test first" check reads only a failed assertion as the feature missing."""
    assert os.path.exists(path), "%s is missing" % os.path.relpath(path, ROOT)


def load(path, name):
    need(path)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def families():
    return load(READER, "families_under_test")


def cases():
    """Every example: its name, its directory, and whether it is valid."""
    found = sorted(name for name in (os.listdir(EXAMPLES) if os.path.isdir(EXAMPLES) else [])
                   if os.path.isfile(os.path.join(EXAMPLES, name, "family.yml")))
    # With no example, one case that fails, rather than none that is skipped.
    return found or ["valid-the-examples-are-missing"]


def holder_args(case):
    """`--holder` for a case: `acme/factory`, or its `holder` file, where an
    empty file means no `--holder` at all."""
    path = os.path.join(EXAMPLES, case, "holder")
    holder = DEFAULT_HOLDER
    if os.path.isfile(path):
        holder = open(path, encoding="utf-8").read().strip()
    return ["--holder", holder] if holder else []


def run(argv, cwd=None, env=None, stdin=None):
    return subprocess.run(argv, capture_output=True, text=True, cwd=cwd, env=env, input=stdin,
                          timeout=60)


def run_reader(case, reader=READER, cwd=None, env=None, python=(sys.executable,)):
    need(reader)
    need(os.path.join(EXAMPLES, case, "family.yml"))
    return run(list(python) + [reader] + holder_args(case)
               + [os.path.join(EXAMPLES, case, "family.yml")], cwd=cwd, env=env)


def expected(case):
    need(os.path.join(EXAMPLES, case, "expected.json"))
    return json.load(open(os.path.join(EXAMPLES, case, "expected.json"), encoding="utf-8"))


# ── A small JSON Schema validator ─────────────────────────────────────────────
# CI does not install `jsonschema`, so the test carries the few keywords the
# schema uses, and refuses any other: a keyword this does not know would be a
# rule nobody checks.

KNOWN = {"$schema", "$id", "title", "description", "type", "properties", "required",
         "additionalProperties", "items", "pattern", "const", "enum", "minItems"}
TYPES = {"object": dict, "array": list, "string": str}


def schema_errors(value, schema, where="$"):
    unknown = set(schema) - KNOWN
    assert not unknown, "the schema uses %s, which this validator does not check" % sorted(unknown)
    out = []
    if "type" in schema and not isinstance(value, TYPES[schema["type"]]):
        return ["%s is not a %s" % (where, schema["type"])]
    if "const" in schema and (value != schema["const"] or type(value) is not type(schema["const"])):
        out.append("%s is not %r" % (where, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        out.append("%s is not one of %s" % (where, schema["enum"]))
    if "pattern" in schema and not re.search(schema["pattern"], value):
        out.append("%s (%r) does not match %s" % (where, value, schema["pattern"]))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                out.append("%s has no %s" % (where, key))
        props = schema.get("properties", {})
        for key, sub in value.items():
            if key in props:
                out += schema_errors(sub, props[key], "%s.%s" % (where, key))
            elif schema.get("additionalProperties") is False:
                out.append("%s has %s, which the schema does not allow" % (where, key))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append("%s has fewer than %d items" % (where, schema["minItems"]))
        for i, item in enumerate(value):
            if "items" in schema:
                out += schema_errors(item, schema["items"], "%s[%d]" % (where, i))
    return out


def validate(value):
    need(SCHEMA)
    schema = json.load(open(SCHEMA, encoding="utf-8"))
    errors = schema_errors(value, schema)
    try:
        import jsonschema
    except ImportError:
        return errors
    official = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(value)]
    assert bool(official) == bool(errors), (official, errors)
    return errors


# ── C1: every example gives what it says ──────────────────────────────────────


def test_c1_the_examples_are_there_both_valid_and_invalid():
    assert os.path.isdir(EXAMPLES), "%s is missing" % EXAMPLES
    found = [c for c in cases() if os.path.isdir(os.path.join(EXAMPLES, c))]
    assert [c for c in found if c.startswith("valid-")], "no valid example in %s" % EXAMPLES
    assert [c for c in found if c.startswith("invalid-")], "no invalid example in %s" % EXAMPLES
    for case in found:
        assert case.startswith(("valid-", "invalid-")), case
        assert os.path.isfile(os.path.join(EXAMPLES, case, "expected.json")), \
            "%s has no expected.json" % case


@pytest.mark.parametrize("case", cases())
def test_c1_each_example_gives_its_expected_result(case):
    r = run_reader(case)
    want = expected(case)
    got = json.loads(r.stdout)
    if case.startswith("valid-"):
        assert r.returncode == 0, r.stdout + r.stderr
        assert got == want
        assert validate(got) == []
    else:
        assert r.returncode == 1, r.stdout + r.stderr
        assert "errors" in want
        assert [{"code": e["code"], "line": e["line"]} for e in got["errors"]] == want["errors"]
        assert all(e["message"] for e in got["errors"])


def test_c1_every_error_code_has_an_example():
    codes = {e["code"] for case in cases() if case.startswith("invalid-")
             for e in expected(case)["errors"]}
    assert codes == set(families().CODES), codes


def test_c1_the_schema_refuses_what_is_not_the_normalised_form():
    good = expected("valid-minimal")
    assert validate(good) == []
    for broken in (
        dict(good, version=2),
        dict(good, provider="gitlab"),
        dict(good, holder="factory"),
        dict(good, families=[]),
        dict(good, extra=True),
        dict(good, families=[dict(good["families"][0], repos=["shop-api"])]),
        dict(good, families=[dict(good["families"][0], repos=["acme/.."])]),
        dict(good, families=[dict(good["families"][0], repos=["-x/y"])]),
        {k: v for k, v in good.items() if k != "tickets"},
    ):
        assert validate(broken), broken


def test_c1_read_is_a_pure_function_of_the_text():
    reader = families()
    need(os.path.join(EXAMPLES, "valid-minimal", "family.yml"))
    text = open(os.path.join(EXAMPLES, "valid-minimal", "family.yml"), encoding="utf-8").read()
    data, errors = reader.read(text, DEFAULT_HOLDER)
    assert errors == [] and data == expected("valid-minimal")
    data, errors = reader.read("version: 2\n", DEFAULT_HOLDER)
    assert data is None and [e["code"] for e in errors] == ["unknown-version"]


def test_c1_stdin_is_read_with_a_dash():
    need(READER)
    need(os.path.join(EXAMPLES, "valid-minimal", "family.yml"))
    text = open(os.path.join(EXAMPLES, "valid-minimal", "family.yml"), encoding="utf-8").read()
    r = run([sys.executable, READER, "--holder", DEFAULT_HOLDER, "-"], stdin=text)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == expected("valid-minimal")


def test_c1_a_file_it_cannot_read_exits_2(tmp_path):
    assert run([sys.executable, READER, str(tmp_path / "nothing.yml")]).returncode == 2
    big = tmp_path / "big.yml"
    big.write_text("version: 1\n" + "#" * (64 * 1024) + "\n", encoding="utf-8")
    assert run([sys.executable, READER, "--holder", DEFAULT_HOLDER, str(big)]).returncode == 2
    latin = tmp_path / "latin.yml"
    latin.write_bytes("version: 1\n# caf\xe9\n".encode("latin-1"))
    assert run([sys.executable, READER, "--holder", DEFAULT_HOLDER, str(latin)]).returncode == 2
    ok = os.path.join(EXAMPLES, "valid-minimal", "family.yml")
    assert run([sys.executable, READER, "--holder", "not a slug", ok]).returncode == 2
    assert run([sys.executable, READER]).returncode == 2


def test_c1_a_bare_name_with_no_holder_is_refused():
    reader = families()
    _, errors = reader.read("version: 1\nfamilies:\n  shop:\n    repos: [shop-api]\n")
    assert [(e["code"], e["line"]) for e in errors] == [("bad-shape", 4)]
    assert "--holder" in errors[0]["message"]


# The parser is a copy of daw_config's: both must read every input alike.
PARITY = [
    "a: 1\n",
    "a: [x, 'y, z', 3]\n",
    "a:\n  b:\n    c: true\n",
    "a:\n  - x\n  - \"y\"\n",
    "a:\n- x\n- y\nb: 2\n",
    "# c\n---\na: b # c\n...\n",
    "a: 'x' y\n",
    "a: \"never closed\n",
    "a: &x 1\n",
    "a: *x\n",
    "a: [x, [y]]\n",
    "a: [x,, y]\n",
    "a: [x\n",
    "a:\n\tb: 1\n",
    "a: 1\na: 2\n",
    "a:\n",
    "a:\n  b:\n    c:\n      d:\n        e: 1\n",
    "a:\n  - b: 1\n",
    "- x\n",
    "9a: 1\n",
    "a: 1\n---\nb: 2\n",
    "a: 1\n...\nb: 2\n",
    "a:\n  b: 1\n c: 2\n",
    "a: |\n  x\n",
    "a: -1\nb: false\nc: 'true'\n",
]


@pytest.mark.parametrize("text", PARITY)
def test_c1_the_copied_parser_reads_as_daw_config_does(text):
    reader = families()
    config = load(os.path.join(ROOT, "daw", "scripts", "daw_config.py"), "daw_config_parity")

    def outcome(module):
        try:
            return ("ok", module._parse(text))
        except module.Invalid as exc:
            return ("invalid", str(exc))
    assert outcome(reader) == outcome(config)


def test_c1_the_copied_parser_is_the_same_code():
    """The same functions, word for word: a fix made to one and not the other
    shows up here even for an input the list above does not try."""
    import ast
    import inspect
    reader = families()
    config = load(os.path.join(ROOT, "daw", "scripts", "daw_config.py"), "daw_config_source")
    for name in ("_scalar", "_flow", "_value", "_empty", "_parse"):
        ours = ast.dump(ast.parse(inspect.getsource(getattr(reader, name))))
        theirs = ast.dump(ast.parse(inspect.getsource(getattr(config, name))))
        assert ours == theirs, "%s differs from daw_config.%s" % (name, name)
    assert reader.KEY.pattern == config.KEY.pattern
    assert reader.MAX_DEPTH == config.MAX_DEPTH
    assert reader.MAX_BYTES == config.MAX_BYTES


# ── C2: a repository in two families ──────────────────────────────────────────


def read_file(tmp_path, text, holder=DEFAULT_HOLDER):
    path = tmp_path / "families.yml"
    path.write_text(text, encoding="utf-8")
    r = run([sys.executable, READER] + (["--holder", holder] if holder else []) + [str(path)])
    return r.returncode, json.loads(r.stdout) if r.stdout.strip() else None


def test_c2_a_repository_in_two_families_is_refused_naming_both(tmp_path):
    code, out = read_file(tmp_path, (
        "version: 1\n"
        "families:\n"
        "  shop:\n"
        "    repos:\n"
        "      - shop-api\n"
        "      - shop-web\n"
        "  blog:\n"
        "    repos:\n"
        "      - blog-api\n"
        "      - acme/SHOP-api\n"))
    assert code == 1
    [err] = out["errors"]
    assert err["code"] == "duplicate-repo"
    assert err["line"] == 10
    assert err["repo"].lower() == "acme/shop-api"
    assert err["families"] == ["shop", "blog"]
    assert err["lines"] == [5, 10]
    for word in ("shop", "blog", "SHOP-api", "10"):
        assert word in err["message"]


def test_c2_a_repository_twice_in_one_family_is_refused(tmp_path):
    code, out = read_file(tmp_path, (
        "version: 1\n"
        "families:\n"
        "  shop:\n"
        "    repos:\n"
        "      - shop-api\n"
        "      # the same one, spelled in full\n"
        "      - acme/shop-api\n"))
    assert code == 1
    [err] = out["errors"]
    assert (err["code"], err["line"]) == ("duplicate-repo", 7)
    assert err["repo"] == "acme/shop-api"
    assert err["families"] == ["shop", "shop"]
    assert err["lines"] == [5, 7]


def test_c2_every_duplicate_is_reported_and_distinct_repos_are_not(tmp_path):
    code, out = read_file(tmp_path, (
        "version: 1\n"
        "families:\n"
        "  a:\n"
        "    repos: [one, two]\n"
        "  b:\n"
        "    repos: [one]\n"
        "  c:\n"
        "    repos: [two, other/one]\n"))
    assert code == 1
    assert [(e["code"], e["line"], e["repo"]) for e in out["errors"]] == [
        ("duplicate-repo", 6, "acme/one"), ("duplicate-repo", 8, "acme/two")]


# ── C3: an unknown version is refused for its version, first ──────────────────


def test_c3_version_2_gives_unknown_version_with_its_line(tmp_path):
    code, out = read_file(tmp_path, "# later\nversion: 2\nfamilies:\n  shop:\n    repos: [a]\n")
    assert code == 1
    assert [(e["code"], e["line"]) for e in out["errors"]] == [("unknown-version", 2)]


@pytest.mark.parametrize("text, line", [
    # Unknown keys, a list of mappings, an anchor and a tab: all badly
    # written for version 1, and none of it is what is wrong.
    ("owners: &x [a]\nversion: 2\nfamilies:\n  shop:\n    members:\n      - name: a\n"
     "\tbad: yes\n", 2),
    ("families: [not, a, mapping]\nextra: 1\nversion: 2 # a later format\n", 3),
    ("families:\n  9shop:\n    repos: [../x]\nversion: 3\n", 4),
])
def test_c3_version_2_with_v1_invalid_content_gives_only_unknown_version(tmp_path, text, line):
    code, out = read_file(tmp_path, text)
    assert code == 1
    assert [(e["code"], e["line"]) for e in out["errors"]] == [("unknown-version", line)]


@pytest.mark.parametrize("value", ["true", "'1'", "1.0", "[1]", "v1", "0"])
def test_c3_only_the_integer_1_is_version_1(value):
    _, errors = families().read("version: %s\nfamilies:\n  shop:\n    repos: [a]\n" % value,
                                DEFAULT_HOLDER)
    assert [(e["code"], e["line"]) for e in errors] == [("unknown-version", 1)]


def test_c3_version_1_is_read_and_a_missing_version_is_bad_shape():
    reader = families()
    data, errors = reader.read("version: 1\nfamilies:\n  shop:\n    repos: [a]\n", DEFAULT_HOLDER)
    assert errors == [] and data["version"] == 1
    _, errors = reader.read("families:\n  shop:\n    repos: [a]\n", DEFAULT_HOLDER)
    assert [(e["code"], e["line"]) for e in errors] == [("bad-shape", 1)]


# ── C4: the reader alone, with only Python ────────────────────────────────────


def test_c4_the_reader_copied_alone_gives_the_same_results(tmp_path):
    import shutil
    need(READER)
    alone = tmp_path / "alone"
    alone.mkdir()
    copy = alone / "families.py"
    shutil.copy(READER, copy)
    env = conftest.only(PATH=os.environ.get("PATH", ""))
    found = cases()
    assert found, "no example to run"
    for case in found:
        here = run_reader(case)
        there = run_reader(case, reader=str(copy), cwd=str(alone), env=env,
                           python=(sys.executable, "-I"))
        assert (there.stdout, there.returncode) == (here.stdout, here.returncode), case
        assert here.returncode in (0, 1), case
    assert sorted(os.listdir(alone)) == ["families.py"], "the reader wrote beside itself"


def test_c4_every_import_is_from_the_standard_library():
    import ast
    need(READER)
    tree = ast.parse(open(READER, encoding="utf-8").read())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import"
            names.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "__import__":
            pytest.fail("the reader imports by __import__")
    assert names, "no import found: the check reads nothing"
    outside = sorted(n for n in names if n not in sys.stdlib_module_names)
    assert not outside, "imports outside the standard library: %s" % outside
    assert not names & {"socket", "urllib", "http", "subprocess", "os"}, sorted(names)


# ── C5: each rule has its fault in the mutation list ──────────────────────────
# Each fault below is an entry of `scripts/mutate.py`, which breaks one rule of
# the reader; the rules it breaks are named beside it. The test applies each
# to a copy of the reader and requires `reader_holds` to go red, so the suite
# provably kills it, and the mutation run in CI says the same of the whole
# suite.

FAULTS = {
    "the family reader parses before it reads the version": {"version-first"},
    "the family reader takes any version for version 1": {"version-first", "unknown-version"},
    "the family reader takes `version: true` for version 1": {"unknown-version"},
    "the family reader calls YAML it does not read a bad shape": {"not-yaml-subset"},
    "the family reader takes an unknown top-level key": {"unknown-key"},
    "the family reader takes an unknown key in a family": {"unknown-key"},
    "the family reader calls a family's bad name YAML it does not read": {"bad-name"},
    "the family reader takes `..` as part of a repository's name": {"bad-name"},
    "the family reader takes a name that starts with `-`": {"bad-name"},
    "the family reader takes a full name in the other forge's shape": {"bad-name"},
    "the family reader takes a repository in two families": {"duplicate-repo"},
    "the family reader compares repositories with their case": {"duplicate-repo"},
    "the family reader takes a file with no version": {"bad-shape"},
    "the family reader takes a family with no repositories": {"bad-shape"},
    "the family reader says nothing of a bare name with no holder": {"bad-shape"},
    "the family reader leaves a bare name bare": {"normalisation"},
    "the family reader prints the families in the file's order": {"normalisation"},
    "a family without tickets takes the holder, not the file's tickets": {"normalisation"},
    "the family reader exits 0 on an invalid file": {"exit codes"},
    "the family reader exits 1 on a file it cannot read": {"exit codes"},
    "the family reader reads a file over 64 KiB": {"exit codes"},
}
RULES = {"version-first", "normalisation", "exit codes"}


def reader_holds(reader, tmp):
    """Every rule of the reader at `reader`, by running it: the examples, the
    versions, the exit codes and a bare name with no holder."""
    for case in cases():
        r = run_reader(case, reader=reader)
        got = json.loads(r.stdout) if r.stdout.strip() else None
        want = expected(case)
        if case.startswith("valid-"):
            assert (r.returncode, got) == (0, want), case
        else:
            assert r.returncode == 1, case
            assert [{"code": e["code"], "line": e["line"]} for e in got["errors"]] \
                == want["errors"], case
    module = load(reader, "families_rule_%d" % abs(hash(reader)))
    for value in ("2", "true", "'1'"):
        _, errors = module.read("version: %s\nfamilies:\n  a:\n    repos: [b]\n" % value,
                                DEFAULT_HOLDER)
        assert [e["code"] for e in errors] == ["unknown-version"], value
    _, errors = module.read("version: 1\nfamilies:\n  shop:\n    repos: [shop-api]\n")
    assert [(e["code"], e["line"]) for e in errors] == [("bad-shape", 4)]
    os.makedirs(tmp, exist_ok=True)
    assert run([sys.executable, reader, os.path.join(tmp, "nothing.yml")]).returncode == 2
    big = os.path.join(tmp, "big.yml")
    with open(big, "w", encoding="utf-8") as fh:
        fh.write("version: 1\n" + "#" * (64 * 1024) + "\n")
    assert run([sys.executable, reader, "--holder", DEFAULT_HOLDER, big]).returncode == 2


def mutation_list():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        import mutate
    finally:
        sys.path.pop(0)
    return dict(mutate.MUTATIONS)


def test_c5_every_rule_has_a_fault_on_the_reader():
    covered = set().union(*FAULTS.values())
    missing = (set(families().CODES) | RULES) - covered
    assert not missing, "no fault breaks: %s" % sorted(missing)


def test_c5_every_fault_is_in_the_mutation_list_and_edits_the_reader():
    listed = run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"]).stdout
    labels = set(re.findall(r"^ *[0-9]+\. (.*)$", listed, re.M))
    missing = [label for label in FAULTS if label not in labels]
    assert not missing, "no fault in mutate.py --list for: %s" % missing
    known = mutation_list()
    for label in [label for label in FAULTS if label in known]:
        probe = known[label].probe
        assert probe[1] == "daw/scripts/families.py", (label, probe[1])


def test_c5_the_rules_hold_without_a_fault(tmp_path):
    reader_holds(READER, str(tmp_path))


@pytest.mark.parametrize("label", sorted(FAULTS))
def test_c5_each_fault_is_caught(tmp_path, label):
    import shutil
    need(READER)
    root = tmp_path / "copy"
    (root / "daw" / "scripts").mkdir(parents=True)
    shutil.copy(READER, root / "daw" / "scripts" / "families.py")
    known = mutation_list()
    assert label in known, "no fault in mutate.py for: %s" % label
    fault = known[label]
    assert fault(str(root)) is None, "the fault no longer applies"
    with pytest.raises((AssertionError, json.JSONDecodeError, KeyError, TypeError)):
        reader_holds(str(root / "daw" / "scripts" / "families.py"), str(tmp_path / "work"))
