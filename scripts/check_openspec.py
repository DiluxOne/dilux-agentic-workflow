#!/usr/bin/env python3
"""The descriptions DAW writes are valid OpenSpec, asked of OpenSpec itself (#212).

    python3 scripts/check_openspec.py

`scripts/openspec/example/` is a small repository's `openspec/`: descriptions,
and one change with an ADDED, a MODIFIED, a REMOVED and a RENAMED requirement.
This copies it to a temporary folder, applies the change with DAW's own code
(`daw_specs.apply_change`) and runs the OpenSpec validator over the change and
over the descriptions that come out. The validator has to name each of them,
and only them, as valid: with nothing to validate it exits 0 too. Then it is
given a description it has to refuse, or a validator that refuses nothing would
pass for one that found nothing.

The validator is the one `scripts/openspec/package-lock.json` pins, each package
by its hash, installed in the temporary folder with no install script run. It is
third-party code, so it gets none of this process's environment but what finds
the programs and the network. DAW itself needs no npm and no OpenSpec: this is a
check of this repository, which `verify.yml` runs in a job of its own and
`make pre-pr` runs where npm is.

Exit: 0 valid, 1 not valid, 2 it could not be asked.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "daw", "scripts"))

import daw_change  # noqa: E402
import daw_specs  # noqa: E402

PIN = os.path.join(HERE, "openspec")
EXAMPLE = os.path.join(PIN, "example")
PACKAGE = "@fission-ai/openspec"
OPERATIONS = {"ADDED", "MODIFIED", "REMOVED", "RENAMED"}
INSTALL = ("ci", "--ignore-scripts", "--no-audit", "--no-fund")
VALIDATE = ("validate", "--strict", "--json", "--no-interactive")
INSTALL_SECONDS, VALIDATE_SECONDS = 300, 60
# What of this process's environment the validator and npm are given: how to
# find the programs, and how to reach the registry from behind a proxy.
KEPT = ("PATH", "LANG", "TMPDIR", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "HTTPS_PROXY",
        "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")
QUIET = {"DO_NOT_TRACK": "1", "OPENSPEC_TELEMETRY": "0", "OPENSPEC_NO_UPDATE_CHECK": "1"}
NO_SCENARIO = "\n### Requirement: One with no scenario\nTHE system SHALL be refused.\n"


class NotAsked(Exception):
    """The validator could not be asked, and this says why."""


def run(argv, cwd, home, seconds):
    """(exit, stdout, the last lines of stderr) of a program."""
    env = dict({k: os.environ[k] for k in KEPT if k in os.environ}, HOME=home, **QUIET)
    try:
        r = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, errors="replace", timeout=seconds)
    except (OSError, subprocess.SubprocessError) as exc:
        raise NotAsked("%s did not run (%s)" % (os.path.basename(argv[0]), type(exc).__name__))
    return r.returncode, r.stdout, "\n".join(r.stderr.strip().splitlines()[-5:])


def installed(work, home):
    """The pinned validator, installed in `work`: the path of its program."""
    for name in ("npm", "node"):
        if not shutil.which(name):
            raise NotAsked("there is no %s here" % name)
    with open(os.path.join(PIN, "package-lock.json"), encoding="utf-8") as fh:
        needs = json.load(fh)["packages"]["node_modules/" + PACKAGE]["engines"]["node"]
    has = run([shutil.which("node"), "--version"], work, home, VALIDATE_SECONDS)[1].strip()
    if _numbers(has) < _numbers(needs):
        raise NotAsked("%s needs Node %s, and here it is %s" % (PACKAGE, needs, has or "unknown"))
    for name in ("package.json", "package-lock.json"):
        shutil.copy(os.path.join(PIN, name), work)
    code, _, err = run([shutil.which("npm"), *INSTALL], work, home, INSTALL_SECONDS)
    if code != 0:
        raise NotAsked("npm could not install the pinned %s:\n%s" % (PACKAGE, err))
    return os.path.join(work, "node_modules", ".bin", "openspec")


def _numbers(version):
    return [int(n) for n in re.findall(r"\d+", version)[:3]]


def problems(answer, want, refused=()):
    """What is wrong with what the validator answered: it names each of `want`,
    `(type, id)`, once and nothing else, each valid but the ones in `refused`,
    and its exit says the same."""
    code, out, err = answer
    try:
        items = [(i["type"], i["id"], i["valid"], i.get("issues")) for i in json.loads(out)["items"]]
    except (ValueError, KeyError, TypeError):
        return ["it gave no result (exit %d): %s" % (code, (err or out)[-500:])]
    found = []
    if sorted(i[:2] for i in items) != sorted(want):
        found.append("it was given %s, and it validated %s" % (
            _named(want), _named(i[:2] for i in items)))
    for kind, name, valid, issues in items:
        if (kind, name) in refused:
            if valid is not False:
                found.append("it takes the %s `%s`, which has a requirement with no scenario"
                             % (kind, name))
        elif valid is not True:
            found.append("the %s `%s` is not valid: %s" % (kind, name, json.dumps(issues)[:1000]))
    if not found and (code != 0) != bool(refused):
        found.append("it exits %d over that" % code)
    return found


def _named(items):
    return ", ".join("%s `%s`" % item for item in sorted(items)) or "nothing"


def example(work):
    """The example copied into `work`: `(its change, parsed, its descriptions)`."""
    shutil.copytree(EXAMPLE, work, dirs_exist_ok=True)
    names = [n for n in os.listdir(os.path.join(work, *daw_change.CHANGES))]
    if len(names) != 1:
        raise NotAsked("the example has %d changes, and it has one" % len(names))
    change = "/".join(daw_change.CHANGES + (names[0],))
    parsed = daw_change.parse_change(work, change)
    has = {req["delta"] for req in parsed["requirements"]}
    has |= {"RENAMED" for pair in parsed["renames"] if pair["from"] and pair["to"]}
    if has != OPERATIONS:
        raise NotAsked("the example's change has no %s requirement, so nothing would say that "
                       "DAW writes one well" % " and no ".join(sorted(OPERATIONS - has)))
    texts = dict.fromkeys(parsed["capabilities"])
    for capability in os.listdir(os.path.join(work, "openspec", "specs")):
        with open(_path(work, capability), encoding="utf-8") as fh:
            texts[capability] = fh.read()
    return names[0], parsed, texts


def _path(work, capability):
    return os.path.join(work, *daw_specs.description_path(capability).split("/"))


def write(work, texts):
    """The descriptions `texts`, and no other, under `work`."""
    shutil.rmtree(os.path.join(work, "openspec", "specs"))
    for capability, text in texts.items():
        if text is not None:
            os.makedirs(os.path.dirname(_path(work, capability)))
            with open(_path(work, capability), "w", encoding="utf-8") as fh:
                fh.write(text)


def check(work, home, tools):
    """The problems found, each with what was being validated."""
    change, parsed, before = example(work)
    after = daw_specs.apply_change(before, parsed)
    specs = [("spec", capability) for capability, text in after.items() if text is not None]
    program = installed(tools, home)

    def ask(kind):
        return run([program, *VALIDATE, kind], work, home, VALIDATE_SECONDS)
    found = ["the change: " + p for p in problems(ask("--changes"), [("change", change)])]
    write(work, after)
    found += ["the descriptions DAW wrote: " + p for p in problems(ask("--specs"), specs)]
    broken = specs[0][1]
    write(work, dict(after, **{broken: after[broken] + NO_SCENARIO}))
    found += ["the control: " + p for p in problems(ask("--specs"), specs, refused=specs[:1])]
    return found, len(specs)


def main():
    with tempfile.TemporaryDirectory(prefix="daw-openspec-") as tmp:
        work, home, tools = (os.path.join(tmp, name) for name in ("repo", "home", "tools"))
        for folder in (work, home, tools):
            os.mkdir(folder)
        try:
            found, count = check(work, home, tools)
        except NotAsked as why:
            print("check_openspec: not checked: %s" % daw_specs.shown(str(why)), file=sys.stderr)
            return 2
        except (daw_specs.SpecsRefused, daw_change.ChangeError) as why:
            found = ["DAW does not apply the example's change: %s" % why]
    for problem in found:
        print("check_openspec: %s" % daw_specs.shown(problem), file=sys.stderr)
    if found:
        return 1
    print("check_openspec: the change and the %d descriptions DAW writes of it are valid OpenSpec, "
          "and one with no scenario is refused." % count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
