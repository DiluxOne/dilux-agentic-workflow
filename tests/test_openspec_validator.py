"""#212: the descriptions DAW writes are asked of the pinned OpenSpec validator.

`scripts/check_openspec.py` applies a change with the four operations with DAW's
own code and hands the result to OpenSpec, in a job of its own of `verify.yml`.
Here it runs against stand-ins of `npm`, `node` and the validator, first on
PATH, so that nothing is installed and nothing reaches the network: what is
asked is that it applies what it says, that it installs the pin and nothing
else, and that no answer but the right one passes.
"""
import importlib.util
import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "check_openspec.py")
PIN = os.path.join(ROOT, "scripts", "openspec")
CHANGE = "feat-001-invoice-export"

NPM = """#!%(python)s
import json, os, shutil, sys
here = %(here)r
with open(os.path.join(here, "npm.json"), "w") as fh:
    json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ),
               "files": {n: open(n).read() for n in os.listdir(".")}}, fh)
if os.path.exists(os.path.join(here, "npm-fails")):
    sys.exit("npm error ENOTFOUND registry.npmjs.org \\x1b[2J")
os.makedirs("node_modules/.bin")
shutil.copy(os.path.join(here, "openspec"), "node_modules/.bin/openspec")
"""
NODE = """#!/bin/sh
cat %(here)s/node-version
"""
# The validator: valid is what has a scenario under each requirement, which is
# the one rule the check's control rests on. `mode` makes it answer otherwise.
OPENSPEC = """#!%(python)s
import glob, json, os, re, sys, time
here = %(here)r
mode = open(os.path.join(here, "mode")).read()
kind = "change" if "--changes" in sys.argv else "spec"
seen = []
for path in sorted(glob.glob("openspec/changes/*" if kind == "change" else "openspec/specs/*")):
    files = {f: open(f).read() for f in sorted(glob.glob(path + "/**/*.md", recursive=True))}
    text = "\\n".join(files.values())
    valid = kind == "change" or all("#### Scenario:" in part
                                    for part in text.split("### Requirement:")[1:])
    seen.append({"id": os.path.basename(path), "type": kind, "valid": valid, "issues": [],
                 "files": files})
with open(os.path.join(here, "calls.jsonl"), "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "items": seen}) + "\\n")
bad = any(not i["valid"] for i in seen)
if mode == "hangs":
    time.sleep(30)
if mode == "refuses the change" and kind == "change" or mode == "refuses the specs" and kind == "spec":
    seen[-1].update(valid=False, issues=[{"message": "no \\x1b[2J purpose"}])
    bad = True
if mode == "lists nothing":
    seen, bad = [], False
if mode == "leaves one out" and kind == "spec":
    seen = seen[1:]
if mode == "takes anything":
    bad = False
    for item in seen:
        item["valid"] = True
if mode == "says valid and exits 1":
    bad = True
if mode == "says invalid and exits 0":
    bad = False
if mode == "no result":
    sys.exit("TypeError: it broke")
print(json.dumps({"items": [{k: v for k, v in i.items() if k != "files"} for i in seen]}))
sys.exit(1 if bad else 0)
"""


@pytest.fixture()
def tool(tmp_path, monkeypatch):
    """The script, over stand-ins it cannot tell from the real ones."""
    assert os.path.isfile(SCRIPT), "scripts/check_openspec.py does not exist"
    here = tmp_path / "bin"
    here.mkdir()
    for name, body in (("npm", NPM), ("node", NODE), ("openspec", OPENSPEC)):
        (here / name).write_text(body % {"python": sys.executable, "here": str(here)})
        (here / name).chmod(0o755)
    (here / "node-version").write_text("v24.1.0\n")
    (here / "mode").write_text("")
    monkeypatch.setenv("PATH", "%s%s%s" % (here, os.pathsep, os.environ["PATH"]))
    monkeypatch.setenv("SOME_TOKEN", "s3cr3t-value")
    spec = importlib.util.spec_from_file_location("check_openspec", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.here = here
    return mod


def calls(tool):
    path = tool.here / "calls.jsonl"
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []


def test_the_change_and_what_daw_writes_of_it_are_what_is_validated(tool, capsys):
    assert tool.main() == 0, capsys.readouterr().err
    change, specs, control = calls(tool)
    for call, kind in ((change, "--changes"), (specs, "--specs"), (control, "--specs")):
        assert call["argv"] == ["validate", "--strict", "--json", "--no-interactive", kind]
    assert [i["id"] for i in change["items"]] == [CHANGE]
    # Each operation of the change, in the texts the validator was given.
    held = {i["id"]: "".join(i["files"].values()) for i in specs["items"]}
    assert sorted(held) == ["invoices", "reports"], "`legacy` ends with no requirement"
    names = re.findall(r"^### Requirement: (.*)$", held["invoices"], re.M)
    assert names == ["Show the list", "Export the list", "Print a document",
                     "Send an invoice by e-mail"]
    assert "of one month" in held["invoices"] and "Add up a month" in held["reports"]
    assert not re.search(r"\b(FR|NFR|AC)-\d", "".join(held.values()))
    # The control is one of them with a requirement that has no scenario.
    assert [i["id"] for i in control["items"] if not i["valid"]] == ["invoices"]


def test_the_example_has_the_four_operations_and_a_test_for_each_scenario(tool, tmp_path):
    _, parsed, before = tool.example(str(tmp_path / "x"))
    assert {r["delta"] for r in parsed["requirements"]} == {"ADDED", "MODIFIED", "REMOVED"}
    assert len(parsed["renames"]) == 1 and before["reports"] is None and before["legacy"]
    scenarios = [s for r in parsed["requirements"] for s in r["scenarios"]]
    assert scenarios and all(len(s["tests"]) == 1 and s["tests"][0]["file"] for s in scenarios)


@pytest.mark.parametrize("mode, said", [
    ("refuses the change", "the change `%s` is not valid" % CHANGE),
    ("refuses the specs", "the spec `reports` is not valid"),
    ("lists nothing", "it validated nothing"),
    ("leaves one out", "it validated spec `reports`"),
    ("takes anything", "it takes the spec `invoices`, which has a requirement with no scenario"),
    ("says valid and exits 1", "it exits 1"),
    ("says invalid and exits 0", "the control: it exits 0"),
    ("no result", "it gave no result (exit 1): TypeError: it broke")])
def test_no_answer_but_the_right_one_passes(tool, capsys, mode, said):
    (tool.here / "mode").write_text(mode)
    assert tool.main() == 1
    err = capsys.readouterr().err
    assert said in err and "\x1b" not in err, err


@pytest.mark.parametrize("operation, old, new", [
    ("RENAMED", "- TO:", "- NOT:"), ("REMOVED", "## REMOVED", "## ADDED"),
    ("MODIFIED", "## MODIFIED", "## ADDED"), ("ADDED", "## ADDED", "## MODIFIED")])
def test_an_example_without_the_four_operations_is_not_checked(tool, tmp_path, monkeypatch, capsys,
                                                               operation, old, new):
    import shutil
    copy = tmp_path / "example"
    shutil.copytree(tool.EXAMPLE, copy)
    for path in copy.glob("openspec/changes/*/specs/*/spec.md"):
        path.write_text(path.read_text().replace(old, new))
    monkeypatch.setattr(tool, "EXAMPLE", str(copy))
    assert tool.main() == 2
    assert "has no %s requirement" % operation in capsys.readouterr().err
    assert calls(tool) == [], "the validator was asked over an example that proves less"


def test_a_change_daw_refuses_is_no_valid_one(tool, monkeypatch, capsys):
    def refuses(before, change):
        raise tool.daw_specs.SpecsRefused("capability `invoices`: no")
    monkeypatch.setattr(tool.daw_specs, "apply_change", refuses)
    assert tool.main() == 1 and "does not apply" in capsys.readouterr().err


def test_the_pin_is_one_version_with_every_package_by_its_hash():
    with open(os.path.join(PIN, "package.json"), encoding="utf-8") as fh:
        package = json.load(fh)
    with open(os.path.join(PIN, "package-lock.json"), encoding="utf-8") as fh:
        locked = json.load(fh)["packages"]
    version = package["dependencies"]["@fission-ai/openspec"]
    assert re.match(r"^\d+\.\d+\.\d+$", version), "not one version: %s" % version
    assert list(package["dependencies"]) == ["@fission-ai/openspec"] and package["private"] is True
    assert locked["node_modules/@fission-ai/openspec"]["version"] == version
    assert locked[""]["dependencies"] == package["dependencies"]
    loose = [name for name, held in locked.items() if name and not (
        str(held.get("integrity", "")).startswith("sha512-")
        and held["resolved"].startswith("https://registry.npmjs.org/"))]
    assert not loose, "packages with no hash, or from elsewhere: %s" % loose


def test_it_installs_the_pin_apart_and_runs_no_install_script(tool, capsys):
    assert tool.main() == 0, capsys.readouterr().err
    npm = json.loads((tool.here / "npm.json").read_text())
    assert npm["argv"] == ["ci", "--ignore-scripts", "--no-audit", "--no-fund"]
    assert sorted(npm["files"]) == ["package-lock.json", "package.json"]
    for name, text in npm["files"].items():
        with open(os.path.join(PIN, name), encoding="utf-8") as fh:
            assert text == fh.read(), name
    assert not npm["cwd"].startswith(ROOT) and not os.path.exists(npm["cwd"])
    assert not os.path.exists(os.path.join(PIN, "node_modules"))


def test_what_it_runs_sees_no_secret_and_reports_nowhere(tool, capsys):
    assert tool.main() == 0, capsys.readouterr().err
    seen = [json.loads((tool.here / "npm.json").read_text())["env"]] + [
        call["env"] for call in calls(tool)]
    assert len(seen) == 4
    for env in seen:
        assert "s3cr3t-value" not in env.values() and env["HOME"] != os.environ.get("HOME")
        assert (env["DO_NOT_TRACK"], env["OPENSPEC_TELEMETRY"],
                env["OPENSPEC_NO_UPDATE_CHECK"]) == ("1", "0", "1")


@pytest.mark.parametrize("version, asked", [("v22.20.0", True), ("v24.0.0", True),
                                            ("v22.19.9", False), ("v9.99.0", False), ("", False)])
def test_an_older_node_is_refused_by_name(tool, capsys, version, asked):
    (tool.here / "node-version").write_text(version + "\n")
    assert tool.main() == (0 if asked else 2)
    err = capsys.readouterr().err
    assert asked or ("needs Node >=22.20.0" in err and (version or "unknown") in err), err


def test_an_install_that_fails_or_a_validator_that_hangs_is_no_pass(tool, monkeypatch, capsys):
    (tool.here / "mode").write_text("hangs")
    monkeypatch.setattr(tool, "VALIDATE_SECONDS", 4)
    assert tool.main() == 2 and "openspec did not run (TimeoutExpired)" in capsys.readouterr().err
    (tool.here / "npm-fails").write_text("")
    assert tool.main() == 2
    err = capsys.readouterr().err
    assert "npm could not install" in err and "ENOTFOUND" in err and "\x1b" not in err, err


@pytest.mark.parametrize("name", ["npm", "node"])
def test_with_no_npm_or_node_it_says_so_and_does_not_pass(tool, monkeypatch, capsys, name):
    which = tool.shutil.which
    monkeypatch.setattr(tool.shutil, "which", lambda n: None if n == name else which(n))
    assert tool.main() == 2 and "there is no %s here" % name in capsys.readouterr().err
