"""The family map, proposed from cited lines: `family_catalog.py --propose-map` (#294).

A membership comes from a line that needs something and the line that offers it,
both read again at their commit, and never from two names that look alike. The
forge is a fake `gh` or `az` on PATH; what `--write` pushes goes to a bare
repository of the test's own.
"""
import base64
import importlib.util
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "daw", "scripts", "family_catalog.py")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "daw", "scripts"))
import families  # noqa: E402
import forge  # noqa: E402
from fakecli import FakeCLI  # noqa: E402

spec = importlib.util.spec_from_file_location("fc_propose", SCRIPT)
fc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fc)

SHA = "a" * 40
NOT_FOUND = {"err": "gh: Not Found (HTTP 404)\n", "rc": 1}

NPM_API = '{\n  "name": "@acme/orders-sdk",\n  "version": "1.0.0"\n}\n'
NPM_WEB = ('{\n  "name": "checkout",\n  "description": "uses @acme/orders-sdk",\n'
           '  "dependencies": {\n    "@acme/orders-sdk": "^1.0.0"\n  }\n}\n')


def needed(name):
    assert hasattr(fc, name), "family_catalog.%s is missing" % name
    return getattr(fc, name)


def served(repos, sha=SHA):
    """The routes of a `gh` that has `repos` ({slug: {path: text}}) at `sha`."""
    routes = {}
    for slug, files in repos.items():
        routes["api repos/" + slug] = {"out": json.dumps({"private": True, "fork": False})}
        routes["api repos/%s/commits/%s --jq .sha" % (slug, sha)] = {"out": sha + "\n"}
        for path, text in files.items():
            routes["api repos/%s/contents/%s?ref=%s" % (slug, path, sha)] = {"out": json.dumps(
                {"type": "file", "encoding": "base64",
                 "content": base64.b64encode(text.encode()).decode()})}
    return routes


def line_of(text, part):
    return next(n for n, line in enumerate(text.split("\n"), 1) if part in line)


def row(repos, family, repo, needs, kind, name, at, provided_at):
    """A membership; `at` and `provided_at` are (path, a part of the line)."""
    cite = lambda slug, where: "%s:%d@%s" % (
        where[0], line_of(repos[slug][where[0]], where[1]), SHA)
    return {"family": family, "repo": repo, "needs": needs, "kind": kind, "name": name,
            "at": cite(repo, at), "provided_at": cite(needs, provided_at)}


def propose(tmp_path, evidence, *more):
    path = tmp_path / "evidence.json"
    path.write_text(evidence if isinstance(evidence, str) else json.dumps(evidence),
                    encoding="utf-8")
    return subprocess.run([sys.executable, SCRIPT, "--propose-map", str(path), *more],
                          capture_output=True, text=True, cwd=str(tmp_path))


def read(text, holder="acme/.families"):
    got, errors = families.read(text, holder=holder)
    assert not errors, errors
    return {f["name"]: f["repos"] for f in got["families"]}


# ── C8: a name is never a reason ─────────────────────────────────────────────

def lookalikes():
    """`shop-api` and `shop-api-client` name each other everywhere a name can be
    written, and neither needs the other; `checkout` does need `orders`."""
    return {
        "acme/shop-api": {
            "package.json": '{\n  "name": "shop-api",\n  "description": "not shop-api-client",\n'
                            '  "keywords": ["shop"]\n}\n',
            "README.md": "# shop-api\n\nSee shop-api-client.\n",
            "src/app.js": "// shop-api-client calls shop-api\nconst name = 'shop-api'\n"},
        "acme/shop-api-client": {
            "package.json": '{\n  "name": "shop-api-client",\n  "description": "like shop-api",\n'
                            '  "keywords": ["shop"]\n}\n',
            "README.md": "# shop-api-client\n\nNo relation to shop-api.\n",
            "src/app.js": "// unlike shop-api\nconst other = 'shop-api'\n"},
        "acme/orders": {"package.json": NPM_API},
        "acme/checkout": {"package.json": NPM_WEB}}


def lookalike_rows(repos):
    client, api = "acme/shop-api-client", "acme/shop-api"
    both = lambda kind, name, at, offered: row(repos, "shop", client, api, kind, name, at, offered)
    return [
        # their names: in a manifest, in a document, in a comment and in the code
        both("dependency", "shop-api", ("package.json", "description"), ("package.json", '"name"')),
        both("use", "shop-api", ("package.json", "description"), ("package.json", '"name"')),
        both("use", "shop-api", ("README.md", "relation"), ("README.md", "# shop-api")),
        both("use", "shop-api", ("src/app.js", "unlike"), ("src/app.js", "// shop")),
        both("use", "shop-api", ("src/app.js", "const"), ("src/app.js", "const")),
        both("use", "acme/shop-api", ("src/app.js", "const"), ("src/app.js", "const")),
        # a part of both names, on a line of each that says what it is about
        both("use", "shop", ("package.json", "keywords"), ("package.json", "keywords")),
        both("dependency", "shop", ("package.json", "keywords"), ("package.json", "keywords"))]


def test_c8_two_similar_names_with_no_dependency_enter_no_family(tmp_path, monkeypatch):
    repos = lookalikes()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", served(repos)).add("az", {})
    alike = lookalike_rows(repos)
    holds = row(repos, "sales", "acme/checkout", "acme/orders", "dependency", "@acme/orders-sdk",
                ("package.json", '": "^1'), ("package.json", '"name"'))
    got = propose(tmp_path, {"families": {"shop": "The shop", "sales": "Orders and checkout"},
                             "memberships": alike + [holds]})
    assert got.returncode == 0, got.stderr
    assert read(got.stdout) == {"sales": ["acme/checkout", "acme/orders"]}, got.stdout
    assert "shop" not in got.stdout, "a likeness put a repository in the map: " + got.stdout
    for one in alike:
        assert one["at"] in got.stderr, "a row left out is not named: " + got.stderr
    assert got.stderr.count("does not hold") == len(alike), got.stderr
    assert fakes.calls("az") == []


def test_c8_with_likenesses_alone_there_is_no_map(tmp_path, monkeypatch):
    repos = lookalikes()
    FakeCLI(tmp_path, monkeypatch).add("gh", served(repos))
    got = propose(tmp_path, {"families": {"shop": ""}, "memberships": lookalike_rows(repos)})
    assert got.returncode == 3 and got.stdout == "", got.stdout + got.stderr


# ── what holds: the two texts go in, the reason comes out ────────────────────

def judged(kind, name, at, provided_at, repo="acme/web", needs="acme/orders"):
    """`why_not` of a row: `at` and `provided_at` are (path, text, a part of the line)."""
    cite = lambda path, text, part: {"path": path, "line": line_of(text, part), "sha": SHA,
                                     "said": path}
    return needed("why_not")({"family": "f", "repo": repo, "needs": needs, "kind": kind,
                              "name": name, "at": cite(*at), "provided_at": cite(*provided_at)},
                             at[1], provided_at[1])


TOML = ('[build-system]\nrequires = ["builder>=1"]\n\n[project]\nname = "lib"\ndescription = """\n'
        'dependencies = ["quoted"]\n"""\nkeywords = ["topic"]\ndependencies = [\n  "first>=1",  # "noted"\n'
        '  \'second[extra] ; python_version > "3"\',\n]\n\n[project.optional-dependencies]\n'
        'dev = ["third"]\n\n[tool.poetry.group.x.dependencies]\nfourth = "^1"\n\n'
        '[dependency-groups]\nall = ["fifth", {include-group = "grouped"}]\n\n'
        '[tool.other]\nsixth = "1"\n')
CARGO = ('[package]\nname = "crate-a"\ndescription = "crate-b"\n\n[dependencies]\ncrate-b = "1"\n'
         'alias = { package = "crate-c", version = "1" }\ndotted.workspace = true\n\n'
         '[target.\'cfg(unix)\'.dev-dependencies]\ncrate-d = "1"\n\n[dependencies.crate-e]\n'
         'version = "1"\n\n[dependencies.renamed]\npackage = "crate-f"\n\n[features]\ncrate-g = []\n')
GO = ('module acme.dev/orders // acme.dev/noted\n\ngo 1.22\n\nrequire acme.dev/one v1.0.0\n\n'
      'require (\n\tacme.dev/two v1.0.0 // indirect\n)\n\nreplace acme.dev/three => ../three\n\n'
      'exclude (\n\tacme.dev/four v1.0.0\n)\n')
POM = ('<?xml version="1.0"?>\n<project>\n  <parent>\n    <groupId>dev.acme</groupId>\n'
       '    <artifactId>base</artifactId>\n  </parent>\n  <artifactId>orders</artifactId>\n'
       '  <dependencies>\n    <!--\n    <dependency><artifactId>noted</artifactId></dependency>\n    -->\n'
       '    <dependency>\n      <groupId>${project.groupId}</groupId>\n      <artifactId>stock</artifactId>\n'
       '      <exclusions>\n        <exclusion>\n          <artifactId>left-out</artifactId>\n'
       '        </exclusion>\n      </exclusions>\n    </dependency>\n    <dependency>\n'
       '      <groupId>${other.group}</groupId>\n      <artifactId>unsaid</artifactId>\n    </dependency>\n'
       '  </dependencies>\n  <build><plugins><plugin>\n    <groupId>dev.acme</groupId>\n'
       '    <artifactId>checker</artifactId>\n  </plugin></plugins></build>\n</project>\n')
GRADLE = ("group = 'dev.acme'\narchivesBaseName = 'billing'\n\ndependencies {\n"
          "    implementation 'dev.acme:stock:1.0'\n    // implementation 'dev.acme:noted:1.0'\n"
          "    api(\"dev.acme:base:1.0\") {\n        exclude group: 'dev.acme', module: 'left-out'\n    }\n"
          "    testImplementation group: 'dev.acme', name: 'mapped', version: '1'\n}\n\n"
          "task x { println 'dev.acme:outside:1.0' }\n")
WP = ("<?php\n/**\n * Plugin Name: Shop\n * Requires Plugins: wc-core, acme-stock\n"
      " * Text Domain: acme-shop\n */\n")


@pytest.mark.parametrize("path, text, requires, names", [
    ("package.json", NPM_WEB, {"@acme/orders-sdk"}, {"checkout"}),
    ("web/package.json", '{"a": {"dependencies": {"deep": "1"}}, "bundledDependencies": ["b"],\n'
     '"peerDependencies": {"peer": {"name": "x"}}, "devDependencies": {"dev": "1"}}',
     {"peer", "dev"}, set()),
    ("composer.json", '{"name": "acme/a", "require": {"acme/b": "1"}, "suggest": {"acme/c": "x"}}',
     {"acme/b"}, {"acme/a"}),
    ("pyproject.toml", TOML, {"builder", "first", "second", "third", "fourth", "fifth"}, {"lib"}),
    ("requirements-dev.txt", "# noted\n-r other.txt\none==1  # two\nthree[x]>=1\n./four\n",
     {"one", "three"}, set()),
    ("Cargo.toml", CARGO, {"crate-b", "crate-c", "dotted", "crate-d", "crate-e", "crate-f"},
     {"crate-a"}),
    ("go.mod", GO, {"acme.dev/one", "acme.dev/two"}, {"acme.dev/orders"}),
    ("pom.xml", POM, {"base", "stock", "unsaid", "checker"}, {"orders"}),
    ("build.gradle", GRADLE, {"stock", "base", "mapped"}, {"billing"}),
    ("shop.php", WP, {"wc-core", "acme-stock"}, {"acme-shop"}),
], ids=lambda v: v if isinstance(v, str) and "\n" not in v and len(v) < 30 else "")
def test_each_manifest_says_what_it_requires_and_what_it_is(path, text, requires, names):
    got = needed("_manifest")(path, text)
    assert [{name for _, name in one if name} for one in got] == [requires, names]
    for one in got:
        for line, name in one:
            assert not name or name in text.split("\n")[line - 1], (line, name)


def test_every_manifest_the_sweep_reads_has_a_reader():
    assert set(fc.MANIFESTS) == set(needed("_MANIFEST_READERS"))


def test_a_dependency_holds_when_one_requires_what_the_other_says_it_is():
    web, api = ("package.json", NPM_WEB, '": "^1'), ("package.json", NPM_API, '"name"')
    assert judged("dependency", "@acme/orders-sdk", web, api) is None
    about = ("package.json", NPM_WEB, "description")
    assert "not one that requires it" in judged("dependency", "@acme/orders-sdk", about, api)
    assert "its own package" in judged("dependency", "@acme/orders-sdk", web, web)
    setup = ("setup.py", 'name="@acme/orders-sdk"', "name")
    assert "not a manifest this reads" in judged("dependency", "@acme/orders-sdk", web, setup)
    broken = ("package.json", '{"name": "@acme/orders-sdk",', "name")
    assert "cannot be read" in judged("dependency", "@acme/orders-sdk", web, broken)
    copied = ("node_modules/sdk/package.json", NPM_API, '"name"')
    assert "another's" in judged("dependency", "@acme/orders-sdk", web, copied)


def test_one_name_in_two_ecosystems_or_two_groups_is_two_packages():
    needs = ("package.json", '{"dependencies": {"lib": "1"}}', "lib")
    assert "two packages" in judged("dependency", "lib", needs,
                                    ("pyproject.toml", TOML, 'name = "lib"'))
    own = lambda group: ("pom.xml", "<project>\n%s\n<artifactId>stock</artifactId>\n</project>"
                         % group, "stock")
    for at in (("pom.xml", POM, "stock"), ("build.gradle", GRADLE, "stock")):
        assert judged("dependency", "stock", at, own("<groupId>dev.acme</groupId>")) is None
        assert "two packages" in judged("dependency", "stock", at, own("<groupId>org.x</groupId>"))
        assert "group" in judged("dependency", "stock", at, own(""))


JS = "// orders.created, noted\nbus.on('orders.created', go) /* then\n orders.created */\n"


@pytest.mark.parametrize("path, text, part, why", [
    ("src/bus.js", JS, "bus.on", None),
    ("src/bus.js", JS, "// orders", "comment"),
    ("src/bus.js", JS, " orders.created */", "comment"),
    ("src/url.ts", 'get("https://x/orders.created")', "get", None),
    ("src/re.js", "s.split(/\\'/) // it's orders.created\n", "split", "comment"),
    ("a.py", 'x = 1  # orders.created\n', "x =", "comment"),
    ("a.py", 'def f():\n    """On orders.created."""\n', "On", "comment"),
    ("a.py", 'run(\n    """\n    orders.created\n    """)\n', "orders", None),
    ("a.py", 'on("#1", "orders.created")\n', "on", None),
    ("a.rs", "fn f<'a>() {} // it's orders.created\n", "fn", "comment"),
    ("a.go", "a := `\n// orders.created`\n", "orders", None),
    ("a.sql", "select 1 -- orders.created\n", "select", "comment"),
    ("a.yml", "note: don't # it's orders.created\n", "note", "comment"),
    ("a.yml", "topic: orders.created\n", "topic", None),
    ("Dockerfile", "# orders.created\nENV T=orders.created\n", "# ", "comment"),
    ("a.rb", "=begin\norders.created\n=end\n", "orders", "comment"),
    ("a.php", "# orders.created\n", "orders", "comment"),
    ("a.vue", "<!-- orders.created -->\n", "orders", "comment"),
    ("a.unknown", "x; -- orders.created\n", "x;", "comment"),
    ("a.unknown", "get https://x/orders.created\n", "get", None),
    ("docs/a.md", "orders.created\n", "orders", "document"),
    ("LICENSE", "orders.created\n", "orders", "document"),
    ("package-lock.json", '"orders.created"', "orders", "lists packages"),
    ("package.json", '{"keywords": ["orders.created"]}', "orders", "lists packages"),
    ("src/bus.js", "on('orders.created-v2')", "on", "does not say that name"),
    ("src/bus.js", "on('pre_orders.created')", "on", "does not say that name"),
])
def test_a_use_is_code_on_both_sides(path, text, part, why):
    good = ("src/emit.js", "emit('orders.created')", "emit")
    for got in (judged("use", "orders.created", (path, text, part), good),
                judged("use", "orders.created", good, (path, text, part))):
        assert got is None if why is None else got and why in got, got


@pytest.mark.parametrize("name, likeness", [
    ("shop-api", True), ("Shop_API", True), ("acme/shop-api", True), ("api", True), ("/", True),
    ("https://github.com/acme/shop-api.git", True), ("/v1/prices", False)])
def test_a_repositorys_name_or_a_part_of_it_is_no_use(name, likeness):
    code = ("a.js", "x('%s')" % name, "x(")
    for repos in (("acme/shop-api", "acme/web-front"), ("acme/web-front", "acme/shop-api")):
        got = judged("use", name, code, code, *repos)
        assert ("likeness" in got if likeness else got is None), got


def test_a_line_or_a_file_that_is_not_there_does_not_hold():
    row_ = {"family": "f", "repo": "acme/a", "needs": "acme/b", "kind": "use", "name": "x",
            "at": {"path": "a.js", "line": 3, "sha": SHA}, "provided_at": {"path": "b.js", "line": 1}}
    assert "no line 3" in needed("why_not")(row_, "x\nx", "x")
    assert "not there" in fc.why_not(row_, None, "x")


def test_a_file_written_to_be_slow_is_read_in_no_time():
    """The cited files are another repository's, and up to 64 KiB."""
    import time
    began = time.monotonic()
    for path, unit in (("a.js", '\\"'), ("a.py", "\\'"), ("build.gradle", "a"), ("a.js", "\\`"),
                       ("build.gradle", "'\\"), ("pom.xml", "<project "), ("pom.xml", "<!"),
                       ("pyproject.toml", '"'), ("Cargo.toml", "a = {"), ("a.py", '"""\n')):
        text = unit * (64 * 1024 // len(unit))
        needed("_code")(path, text)
        try:
            fc._manifest(path, text)
        except ValueError:
            pass
    assert time.monotonic() - began < 20, "a file of 64 KiB takes longer the more it is written to"


# ── the evidence: a bad shape is exit 2 and names the row ────────────────────

def good_row(**other):
    return dict({"family": "f", "repo": "acme/a", "needs": "acme/b", "kind": "use", "name": "x",
                 "at": "a.js:1@" + SHA, "provided_at": "b.js:1@" + SHA}, **other)


@pytest.mark.parametrize("evidence, said", [
    ("{", "not JSON"), pytest.param("[" * 200000, "not JSON", id="nested without end"), ([], "`families` and `memberships`"),
    ('{"families": {"f": ""}, "families": {"g": ""}, "memberships": []}', "written twice"),
    ({"families": {}, "memberships": [good_row()]}, "families"),
    ({"families": {"f": ""}, "memberships": []}, "at least one"),
    ({"families": {"f": ""}, "memberships": [good_row()], "more": 1}, "no other"),
    ({"families": {"-f": ""}, "memberships": [good_row()]}, "not a name"),
    ({"families": {"f": "a\nb"}, "memberships": [good_row()]}, "one line"),
] + [({"families": {"f": ""}, "memberships": [good_row(), other]}, "membership 2: " + said)
     for other, said in [
         ("x", "it is not an object"), (good_row(more=1), "a membership does not know the key"),
         ({k: v for k, v in good_row().items() if k != "at"}, "a membership needs the key 'at'"),
         (good_row(family="g"), "its `family`"), (good_row(repo="a"), "its `repo`"),
         (good_row(needs="acme/b\n"), "its `needs`"), (good_row(needs="-x/b"), "its `needs`"),
         (good_row(needs="Acme/A"), "its `repo` and its `needs`"), (good_row(kind=[]), "its `kind`"),
         (good_row(name=""), "its `name`"), (good_row(name="a\nb"), "its `name`"),
         (good_row(name="x" * 201), "its `name`"), (good_row(at="../a.js:1@" + SHA), "its `at`"),
         (good_row(at="-a.js:1@" + SHA), "its `at`"), (good_row(at="a.js:0@" + SHA), "its `at`"),
         (good_row(at="a.js:1@" + "A" * 40), "its `at`"), (good_row(at="a.js:1"), "its `at`"),
         (good_row(provided_at="a.js:1@%s\n" % SHA), "its `provided_at`")]])
def test_evidence_of_a_bad_shape_asks_nothing_and_names_what_is_wrong(tmp_path, monkeypatch,
                                                                      evidence, said):
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {}).add("az", {})
    got = propose(tmp_path, evidence)
    assert (got.returncode, got.stdout) == (2, ""), got.stdout + got.stderr
    assert said in got.stderr and "Traceback" not in got.stderr, got.stderr
    assert fakes.calls("gh") == [] and fakes.calls("az") == []


# ── the map it prints ────────────────────────────────────────────────────────

SHOP = {"acme/web": {"a.js": "on('orders.created')\nget('/v1/prices')\n", "b.js": "'stock.low'"},
        "acme/orders": {"a.js": "emit('orders.created')\n"},
        "acme/prices": {"a.js": "route('/v1/prices')\n"},
        "acme/stock": {"a.js": "emit('stock.low')"}, "acme/alerts": {"a.js": "on('stock.low')"}}


def use(repo, needs, name, family="shop", repos=SHOP):
    return row(repos, family, repo, needs, "use", name, ("a.js", name), ("a.js", name))


def test_the_map_is_read_back_whole_and_says_what_is_not_joined(tmp_path, monkeypatch):
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", served(SHOP))
    rows = [use("acme/web", "acme/orders", "orders.created"),
            use("acme/web", "acme/prices", "/v1/prices"),
            use("acme/alerts", "acme/stock", "stock.low")]
    got = propose(tmp_path, {"families": {"shop": "It's the shop # all of it", "none": ""},
                             "memberships": rows})
    assert got.returncode == 0, got.stderr
    assert got.stdout == (
        "version: 1\nfamilies:\n  shop:\n    description: \"It's the shop # all of it\"\n    repos:\n"
        "      - acme/alerts\n      - acme/orders\n      - acme/prices\n      - acme/stock\n"
        "      - acme/web\n"), got.stdout
    assert "acme/alerts, acme/stock" in got.stderr and "not all joined" in got.stderr, got.stderr
    assert "none: no membership" in got.stderr, got.stderr
    asked = [c[1] for c in fakes.calls("gh") if "/contents/" in c[1]]
    assert len(asked) == len(set(asked)) == 5, "a file is asked for once: %s" % asked
    joined = propose(tmp_path, {"families": {"shop": ""}, "memberships": rows[:2]})
    assert "not all joined" not in joined.stderr, joined.stderr


@pytest.mark.parametrize("families_, rows, said", [
    ({"shop": "", "other": ""}, [use("acme/web", "acme/orders", "orders.created"),
                                 use("acme/web", "acme/prices", "/v1/prices", "other")],
     ("`other`", "`shop`", "acme/web")),
    ({"shop": "both \" and '"}, [use("acme/web", "acme/orders", "orders.created")],
     ("cannot be written",)),
], ids=["a repository in two families", "a description it cannot quote"])
def test_a_map_the_reader_refuses_is_not_printed(tmp_path, monkeypatch, families_, rows, said):
    FakeCLI(tmp_path, monkeypatch).add("gh", served(SHOP))
    got = propose(tmp_path, {"families": families_, "memberships": rows})
    assert (got.returncode, got.stdout) == (3, ""), got.stdout + got.stderr
    assert all(part in got.stderr for part in said), got.stderr


def contents(slug, path="a.js"):
    return "api repos/%s/contents/%s?ref=%s" % (slug, path, SHA)


@pytest.mark.parametrize("route, answer, said", [
    (contents("acme/prices"), {"err": "gh: boom (HTTP 500)\n", "rc": 1}, "64 KiB"),
    (contents("acme/prices"), {"out": json.dumps(
        {"type": "file", "encoding": "base64",
         "content": base64.b64encode(b"x" * (64 * 1024 + 1)).decode()})}, "64 KiB"),
    ("api repos/acme/prices", NOT_FOUND, "cannot see it"),
    ("api repos/acme/prices", {"err": "gh: Bad credentials (HTTP 401)\n", "rc": 1},
     "Bad credentials")],
    ids=["no answer", "over the limit", "not seen", "no login"])
def test_a_cited_file_nobody_gives_prints_no_map(tmp_path, monkeypatch, route, answer, said):
    FakeCLI(tmp_path, monkeypatch).add("gh", dict(served(SHOP), **{route: answer}))
    got = propose(tmp_path, {"families": {"shop": ""}, "memberships": [
        use("acme/web", "acme/orders", "orders.created"),
        use("acme/web", "acme/prices", "/v1/prices")]})
    assert (got.returncode, got.stdout) == (2, ""), got.stdout + got.stderr
    assert said in got.stderr and "a.js:1@" in got.stderr, got.stderr


@pytest.mark.parametrize("route, said", [
    (contents("acme/prices"), "not there"),
    ("api repos/acme/prices/commits/%s --jq .sha" % SHA, "no such commit in acme/prices")])
def test_a_file_or_a_commit_the_forge_does_not_have_does_not_hold(tmp_path, monkeypatch, route,
                                                                  said):
    FakeCLI(tmp_path, monkeypatch).add("gh", dict(served(SHOP), **{route: NOT_FOUND}))
    got = propose(tmp_path, {"families": {"shop": ""}, "memberships": [
        use("acme/web", "acme/orders", "orders.created"),
        use("acme/web", "acme/prices", "/v1/prices")]})
    assert got.returncode == 0 and said in got.stderr, got.stderr
    assert read(got.stdout) == {"shop": ["acme/orders", "acme/web"]}


def test_what_a_cited_line_says_is_in_no_output(tmp_path, monkeypatch):
    repos = {"acme/web": {"a.js": "on('orders.created', 'hunter2')\n// orders.created hunter2\n"},
             "acme/orders": {"a.js": "emit('orders.created', 'hunter2')\n"}}
    FakeCLI(tmp_path, monkeypatch).add("gh", served(repos))
    good = use("acme/web", "acme/orders", "orders.created", repos=repos)
    got = propose(tmp_path, {"families": {"shop": ""}, "memberships": [
        good, dict(good, at=good["at"].replace(":1@", ":2@"))]})
    assert got.returncode == 0 and "comment" in got.stderr, got.stderr
    assert "hunter2" not in got.stdout + got.stderr


@pytest.mark.parametrize("more, said", [
    (["--write"], "--map-repo"), (["--sweep"], "take --sweep out"), (["--org", "acme"], "--org"),
    (["--write-members"], "--write-members"), (["--stale", "x"], "--stale")])
def test_it_goes_alone_and_write_needs_the_maps_repository(tmp_path, monkeypatch, more, said):
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {})
    got = propose(tmp_path, {"families": {"f": ""}, "memberships": [good_row()]}, *more)
    assert got.returncode == 2 and said in got.stderr and got.stdout == "", got.stderr
    assert fakes.calls("gh") == []


def test_the_maps_repository_is_named_in_full_and_only_for_the_map(tmp_path, monkeypatch):
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {})
    got = propose(tmp_path, {"families": {"f": ""}, "memberships": [good_row()]},
                  "--map-repo", "families")
    assert got.returncode == 2 and "in full" in got.stderr, got.stderr
    alone = subprocess.run([sys.executable, SCRIPT, "--map-repo", "acme/x"], capture_output=True,
                           text=True, cwd=str(tmp_path))
    assert alone.returncode == 2 and "--propose-map" in alone.stderr, alone.stderr
    assert fakes.calls("gh") == []


# ── the pull request that adds it ────────────────────────────────────────────

MAP = "version: 1\nfamilies:\n  shop:\n    repos:\n      - acme/web\n      - acme/orders\n"
AZ_MAP = MAP.replace("acme/", "acme/Shop/")
HEAD = "b" * 40
GH_MAP, AZ_SLUG = "acme/.families", "acme/Shop/families"
AZ_ORG = "--org https://dev.azure.com/acme --detect false -o json"


def git(where, *args):
    return subprocess.run(["git", "-c", "safe.bareRepository=all", "-C", str(where), *args],
                          capture_output=True, text=True, check=True).stdout


class Home:
    """The map's repository, a bare one of the test's own, and the forge in
    front of it. `gh` or `az` answers from `routes`; a clone, by gh or by the
    Azure DevOps address, takes the bare repository."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.patch = tmp_path, monkeypatch
        self.bare, seed, self.scratch = tmp_path / "map.git", tmp_path / "seed", tmp_path / "scratch"
        seed.mkdir()
        self.scratch.mkdir()
        config = tmp_path / "gitconfig"
        config.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                          "[init]\n\tdefaultBranch = main\n[protocol \"file\"]\n\tallow = always\n"
                          "[url \"%s\"]\n\tinsteadOf = https://dev.azure.com/acme/Shop/_git/families\n"
                          % self.bare)
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
        monkeypatch.setenv("TMPDIR", str(self.scratch))
        monkeypatch.setattr("tempfile.tempdir", None)
        git(seed, "init", "-q")
        (seed / "README.md").write_text("the families\n")
        git(seed, "add", "-A")
        git(seed, "commit", "-q", "-m", "first")
        subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(self.bare)], check=True)
        self.fakes = FakeCLI(tmp_path, monkeypatch)

    def github(self, private=True, held=None, **more):
        content = NOT_FOUND if held is None else {"out": json.dumps(
            {"type": "file", "encoding": "base64",
             "content": base64.b64encode(held.encode()).decode()})}
        self.fakes.add("gh", dict({
            "api repos/" + GH_MAP: {"out": json.dumps(
                {"private": private, "visibility": "private" if private else "public",
                 "fork": False, "default_branch": "main"})},
            "api repos/%s/commits/main --jq .sha" % GH_MAP: {"out": HEAD + "\n"},
            "api repos/%s/contents/families.yml?ref=%s" % (GH_MAP, HEAD): content,
            "pr create": {"out": "https://github.com/acme/.families/pull/3\n"}}, **more))
        folder = self.tmp / "fakebin"
        os.rename(folder / "gh", folder / "gh-says")
        (folder / "gh").write_text(
            '#!/bin/sh\nif [ "$1 $2" = "repo clone" ]; then\n  echo "$@" >> "%s/clones"\n'
            '  exec git clone -q "%s" "$4"\nfi\nexec "%s/gh-says" "$@"\n'
            % (self.tmp, self.bare, folder))
        (folder / "gh").chmod(0o755)
        return self

    def azure(self, **more):
        where = "--route-parameters project=Shop repositoryId=families --query-parameters "
        self.fakes.add("az", dict({
            "devops invoke --area git --resource repositories " + where + "includeParent=true "
            + AZ_ORG: {"out": json.dumps({"project": {"visibility": "private"}})},
            "repos show --repository families --project Shop " + AZ_ORG: {"out": json.dumps(
                {"defaultBranch": "refs/heads/main"})},
            "devops invoke --area git --resource items " + where + "path=/families.yml":
                {"err": "ERROR: TF401174: The item could not be found\n", "rc": 1},
            "repos ref list": {"out": json.dumps([{"name": "refs/heads/main", "objectId": HEAD}])},
            "repos pr create": {"out": json.dumps({"pullRequestId": 7})}}, **more))
        return self

    def branches(self):
        return git(self.bare, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()

    def untouched(self):
        assert self.branches() == ["main"], "a refused map was pushed"
        assert not (self.tmp / "clones").exists(), "it cloned before it knew"
        assert os.listdir(self.scratch) == []


@pytest.fixture()
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


def refused(*args):
    with pytest.raises(SystemExit) as why:
        needed("open_map_pr")(*args)
    assert isinstance(why.value.code, str), why.value.code
    return why.value.code


def pushed(home, text):
    main, branch = sorted(home.branches(), reverse=True)
    assert main == "main" and branch.startswith("chore/daw-families-"), home.branches()
    assert git(home.bare, "show", branch + ":families.yml") == text
    assert git(home.bare, "diff", "--name-only", main, branch).split() == ["families.yml"]
    assert os.listdir(home.scratch) == [], "the clone was left behind"
    return branch


def test_open_map_pr_pushes_one_branch_of_its_own_and_opens_it_on_github(home):
    home.github()
    main = git(home.bare, "rev-parse", "main")
    assert needed("open_map_pr")(GH_MAP, MAP, "docs: the map", "Why") == \
        "https://github.com/acme/.families/pull/3"
    branch = pushed(home, MAP)
    assert git(home.bare, "rev-parse", "main") == main
    assert home.fakes.calls("gh-says") == [] and home.fakes.calls("gh")[-1] == [
        "pr", "create", "--repo", GH_MAP, "--head", branch, "--title", "docs: the map",
        "--body", "Why"]
    assert not any("merge" in word for call in home.fakes.calls("gh") for word in call)


def test_open_map_pr_opens_it_on_azure_devops_and_never_completes_it(home):
    home.azure()
    assert needed("open_map_pr")(AZ_SLUG, AZ_MAP, "docs: the map", "x\n" * 4000) == \
        "https://dev.azure.com/acme/Shop/_git/families/pullrequest/7"
    branch = pushed(home, AZ_MAP)
    call = home.fakes.calls("az")[-1]
    body = call.pop(call.index("--description") + 1)
    assert call == ["repos", "pr", "create", "--org", "https://dev.azure.com/acme", "--project",
                    "Shop", "--repository", "families", "--source-branch", branch, "--title",
                    "docs: the map", "--description", "--detect", "false", "-o", "json"]
    assert len(body) <= 4000 and body.endswith("longer than the forge takes)"), body[-80:]


@pytest.mark.parametrize("how, said", [
    (dict(private=False), "is public"),
    ({"api repos/" + GH_MAP: NOT_FOUND}, "cannot see it"),
    ({"api repos/" + GH_MAP: {"out": '{"fork": false}'}}, "did not say whether it is public"),
    ({"api repos/" + GH_MAP: {"err": "gh: boom (HTTP 500)\n", "rc": 1}}, "boom"),
    ({"api repos/%s/commits/main --jq .sha" % GH_MAP:
      {"err": "gh: Git Repository is empty. (HTTP 409)\n", "rc": 1}}, "its first commit"),
    (dict(held="version: 1\nfamilies:\n  other:\n    repos: [acme/x]\n"), "a different families.yml"),
    (dict(held="not a map"), "a different families.yml"),
    (dict(held="# the same\n" + MAP.replace("acme/", "")), "this same families.yml"),
], ids=["public", "missing", "unknown", "no answer", "empty", "another map", "no map", "the same"])
def test_open_map_pr_refuses_before_it_clones_or_pushes(home, how, said):
    home.github(**how)
    assert said in refused(GH_MAP, MAP, "docs: the map", "Why")
    home.untouched()


@pytest.mark.parametrize("args, said", [
    ((GH_MAP, "families: no", "t", "b"), "not a family map"),
    (("families", MAP, "t", "b"), "not a family map"),
    ((GH_MAP, AZ_MAP, "t", "b"), "not a family map"),
    ((GH_MAP, MAP + "#" * 65536, "t", "b"), "64 KiB"),
    ((GH_MAP, MAP, "-t", "b"), "title"), ((GH_MAP, MAP, "a\nb", "b"), "title"),
    ((GH_MAP, MAP, "t", "@/etc/passwd"), "body"), ((GH_MAP, MAP, "t", " "), "body")])
def test_open_map_pr_reads_the_map_and_the_texts_before_it_asks(home, args, said):
    home.github()
    assert said in refused(*args)
    assert home.fakes.calls("gh") == []
    home.untouched()


@pytest.mark.parametrize("answer, said", [
    ({"err": "gh: no permission\n", "rc": 1}, "no permission"), ({"out": "done\n"}, "did not say")])
def test_a_pushed_branch_with_no_pull_request_is_named(home, answer, said):
    home.github(**{"pr create": answer})
    why = refused(GH_MAP, MAP, "docs: the map", "Why")
    assert said in why and "branch %s is pushed" % pushed(home, MAP) in why, why


def test_a_map_proposed_before_says_so_and_its_branch_is_left_alone(home):
    home.github()
    fc.open_map_pr(GH_MAP, MAP, "docs: the map", "Why")
    branch = pushed(home, MAP)
    other = git(home.bare, "-c", "user.name=t", "-c", "user.email=t@t", "commit-tree", "-p", "main",
                "-m", "another", "main^{tree}").strip()
    git(home.bare, "update-ref", "refs/heads/" + branch, other)
    why = refused(GH_MAP, MAP, "docs: the map", "Why")
    assert "proposed before" in why and branch in why, why
    assert git(home.bare, "rev-parse", branch).strip() == other, "it pushed over the branch"


def test_a_map_that_came_while_it_cloned_is_not_written_over(home):
    home.github()
    work = home.tmp / "late"
    subprocess.run(["git", "clone", "-q", str(home.bare), str(work)], check=True)
    (work / "families.yml").write_text("version: 1\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "late")
    git(work, "push", "-q", "origin", "main")
    assert "just now" in refused(GH_MAP, MAP, "docs: the map", "Why")
    assert home.branches() == ["main"] and os.listdir(home.scratch) == []


def test_a_clone_that_cannot_be_written_is_a_reason(home):
    home.github()
    home.patch.setattr("tempfile.tempdir", str(home.tmp / "not-there"))
    assert "could not be written here" in refused(GH_MAP, MAP, "docs: the map", "Why")
    home.untouched()


def test_write_prints_the_map_opens_it_and_cites_both_lines(home):
    home.github(**dict(served(SHOP)))
    one = use("acme/web", "acme/orders", "orders.created")
    evidence = {"families": {"shop": ""}, "memberships": [one]}
    got = propose(home.tmp, evidence, "--map-repo", GH_MAP, "--write")
    assert got.returncode == 0 and "/pull/3" in got.stderr, got.stderr
    pushed(home, got.stdout)
    call = home.fakes.calls("gh")[-1]
    body = call[call.index("--body") + 1]
    assert one["at"] in body and one["provided_at"] in body and "emit(" not in body, body
    home.github(private=False, **dict(served(SHOP)))
    got = propose(home.tmp, evidence, "--map-repo", GH_MAP, "--write")
    assert got.returncode == 3 and "is public" in got.stderr and read(got.stdout), got.stderr
    home.github(**dict(served(SHOP), **{"api repos/" + GH_MAP: {"err": "gh: no\n", "rc": 1}}))
    got = propose(home.tmp, evidence, "--map-repo", GH_MAP, "--write")
    assert got.returncode == 2 and "not known" in got.stderr, got.stderr
