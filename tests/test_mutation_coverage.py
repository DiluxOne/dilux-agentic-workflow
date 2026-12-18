"""Every refusal of #100 has a fault the suite catches, and no test of it
reaches a real forge (C9).

`scripts/mutate.py` injects one fault per refusal; this pins that each one is
in its list, so deleting a fault is a red test rather than a smaller
measurement. And the tests of #100 ask `gh`, `az` and `git fetch` only through
the fakes of `tests/fakecli.py`, put first on PATH: none of them runs a forge
CLI itself, so none needs a login, a network or a paid model.
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REFUSALS = (
    "any gh error reads as a workspace with no config file",
    "any az error reads as a workspace with no config file",
    "a path climbing out with `..` is asked of the forge",
    "gh's answer is read as a file whatever its shape",
    "az's item is read whatever commit it names",
    "two `## Repo family` sections read as the first",
    "two Workspace rows read as the first",
    "a Workspace row naming two slugs is not refused as two families",
    "a Workspace field that is not a slug names a workspace",
    "an uncommitted Workspace row chooses where the organization's rules come from",
    "the workspace reads itself as a member of its own family",
    "an unreachable workspace reads as one with no config",
    "a sibling clone that cannot be fetched is read stale",
    "the family scripts hand an Azure DevOps workspace to gh",
    "a repository file relaxing the organization's rule does not name both files",
    "a ticket name that climbs out of .daw-sessions/ names a recorded config",
    "a recorded config whose texts were edited is read",
    "a recorded config whose effective was edited is read",
    "a ticket past CLASSIFY reads the live config instead of its record",
    "an unreachable workspace lets the ticket leave CLASSIFY",
    "a config that does not resolve lets the ticket leave CLASSIFY",
    "the edge out of CLASSIFY needs no recorded config",
    "the hook lets a Write leave CLASSIFY with no recorded config",
    "a recorded config the journal does not witness is honoured",
    "an edited recorded config is not refused as tampered by the gate",
    "`config` may change after the ticket left CLASSIFY",
    "`config` may appear mid-ticket",
    "`config` may be anything but `{workspace_sha, digest}`",
    "an idle state keeps the last ticket's recorded config",
    "/daw-init replaces an existing `## Repo family` section without --force",
    "/daw-init records a workspace that is not a slug",
    "/daw-init prints any --owners value into the proposal",
)

# The tests of #100, and the ones that reach a forge's CLI through the code.
NEW_TESTS = ("test_config_record.py", "test_daw_init.py", "test_daw_workspace.py",
             "test_mutation_coverage.py")
FORGE_TESTS = ("test_config_record.py", "test_daw_init.py")


def test_every_refusal_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in REFUSALS if r not in listed]
    assert not missing, "refusals of #100 with no fault in scripts/mutate.py: %s" % missing


def _source(name):
    path = os.path.join(ROOT, "tests", name)
    assert os.path.isfile(path), "tests/%s is missing" % name
    with open(os.path.join(ROOT, "tests", name), encoding="utf-8") as fh:
        return fh.read()


def test_no_new_test_runs_a_forge_cli_itself():
    for name in NEW_TESTS + ("test_forge.py",):
        src = _source(name)
        assert not re.search(r"""\[\s*["'](gh|az)["']""", src), \
            "%s runs gh or az itself instead of a fake on PATH" % name


def test_the_tests_that_reach_a_forge_put_the_fakes_first_on_path():
    for name in FORGE_TESTS:
        src = _source(name)
        assert "from fakecli import FakeCLI" in src, name
        assert "FakeCLI(tmp_path, monkeypatch)" in src, name
    fake = _source("fakecli.py")
    # The fake answers only the routes a test gave it; anything else fails.
    assert 'sys.stderr.write("no route for: %s\\n" % line)' in fake
    assert "if \"fetch\" in args:" in fake, "the fake git lets a fetch reach the network"
