"""The forge layer: which forge a repository lives on, and what it says.

The `pr` gate and the boot's open-PR line ask the forge through
`daw/scripts/forge.py`. On GitHub that is `gh`, with today's argv byte for byte;
on Azure DevOps it is `az` with the `azure-devops` extension. No Azure DevOps
organisation is reachable from here: every Azure path runs against a fake `az`
on PATH, which records its argv and answers from the environment, as `_gh_stub`
does for `gh` in `test_validate_transition.py`.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vt = _load("vt_forge", "daw/scripts/validate-transition.py")
sb = _load("sb_forge", "daw/scripts/session-boot.py")
# The same module object the gate and the boot import, so a sentinel compared
# here is the one they return.
sys.path.insert(0, SCRIPTS)
import forge  # noqa: E402

GITHUB = "https://github.com/example/example.git"
AZURE = "https://dev.azure.com/acme/Shop/_git/checkout"

# A fake CLI: it appends its argv (as JSON) to $<NAME>_CALLS, then answers with
# the env vars of the first matching route: <NAME>_<ROUTE>_OUT / _RC / _ERR /
# _SLEEP. Python, so the argv it records is exactly the one it was given.
_STUB = r'''#!{py}
import json, os, sys, time
name = {name!r}
args = sys.argv[1:]
calls = os.environ.get(name + "_CALLS")
if calls:
    with open(calls, "a") as fh:
        fh.write(json.dumps(args) + "\n")
routes = {routes!r}
route = "OTHER"
for key, words in routes:
    if args[:len(words)] == words:
        route = key
        break
env = lambda k, d="": os.environ.get("%s_%s_%s" % (name, route, k), d)
if env("SLEEP"):
    time.sleep(float(env("SLEEP")))
sys.stdout.write(env("OUT"))
sys.stderr.write(env("ERR"))
sys.exit(int(env("RC", "0")))
'''

_ROUTES = {
    "GH": [("LIST", ["pr", "list"]), ("VIEW", ["pr", "view"])],
    "AZ": [("LIST", ["repos", "pr", "list"]), ("SHOW", ["repos", "pr", "show"]),
           ("ME", ["account", "show"])],
}


@pytest.fixture()
def fakes(tmp_path, monkeypatch):
    """A bin dir holding a fake `gh` and a fake `az`, first on PATH."""
    b = tmp_path / "bin"
    b.mkdir()
    for cli, name in (("gh", "GH"), ("az", "AZ")):
        p = b / cli
        p.write_text(_STUB.format(py=sys.executable, name=name, routes=_ROUTES[name]))
        p.chmod(0o755)
        monkeypatch.setenv(name + "_CALLS", str(tmp_path / (cli + "-calls")))
    monkeypatch.setenv("PATH", str(b) + os.pathsep + os.environ["PATH"])
    return tmp_path


def calls(tmp_path, cli):
    p = tmp_path / (cli + "-calls")
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines()]


def make_repo(tmp_path, url, branch="feat/T-1-x"):
    r = str(tmp_path / "repo")
    os.makedirs(r)
    subprocess.run(["git", "-C", r, "init", "-q"], check=True)
    subprocess.run(["git", "-C", r, "-c", "user.email=t@t", "-c", "user.name=t",
                    "-c", "commit.gpgsign=false", "commit", "-q",
                    "--allow-empty", "-m", "base"], check=True)
    if url:
        subprocess.run(["git", "-C", r, "remote", "add", "origin", url], check=True)
    subprocess.run(["git", "-C", r, "checkout", "-q", "-b", branch], check=True)
    return r


def write_config(repo, text):
    os.makedirs(os.path.join(repo, ".daw"), exist_ok=True)
    with open(os.path.join(repo, ".daw", "config.yml"), "w") as fh:
        fh.write(text)


def write_receipt(repo, number, head="feat/T-1-x"):
    os.makedirs(os.path.join(repo, ".daw-sessions"), exist_ok=True)
    with open(os.path.join(repo, ".daw-sessions", "pr-T-1.json"), "w") as fh:
        json.dump({"number": number, "head": head}, fh)


def gate(repo):
    return vt._pr_evidence_missing(repo, {"ticket": "T-1"})


# ── C1: the provider follows the origin remote ───────────────────────────────

@pytest.mark.parametrize("url", [
    "https://dev.azure.com/acme/Shop/_git/checkout",
    "git@ssh.dev.azure.com:v3/acme/Shop/checkout",
    "https://acme.visualstudio.com/Shop/_git/checkout",
    "acme@vs-ssh.visualstudio.com:v3/acme/Shop/checkout",
])
def test_c1_azure_hosts_resolve_to_azure(tmp_path, url):
    assert forge.parse_remote(url)["provider"] == "azure"
    assert forge.resolve(make_repo(tmp_path, url)) == "azure"


@pytest.mark.parametrize("url", [
    "https://github.com/example/example.git",
    "git@github.com:example/example.git",
    "ssh://git@github.com/example/example.git",
])
def test_c1_github_hosts_resolve_to_github(tmp_path, url):
    assert forge.parse_remote(url)["provider"] == "github"
    assert forge.resolve(make_repo(tmp_path, url)) == "github"


@pytest.mark.parametrize("url", [
    "https://evil.example/dev.azure.com/acme/Shop/_git/checkout",
    "https://dev.azure.com.evil.example/acme/Shop/_git/checkout",
    "https://evilvisualstudio.com/Shop/_git/checkout",
    "https://gitlab.com/acme/shop.git",
    "/srv/git/shop.git",
])
def test_c1_a_host_is_matched_at_the_authority_never_as_a_substring(url):
    p = forge.parse_remote(url)
    assert p is None or p["provider"] != "azure", f"{url} was read as Azure DevOps: {p}"


def test_c1_the_config_override_wins_over_the_url(tmp_path):
    repo = make_repo(tmp_path, GITHUB)
    write_config(repo, "version: 1\nforge: azure\n")
    assert forge.resolve(repo) == "azure"
    repo2 = make_repo(tmp_path / "b", AZURE)
    write_config(repo2, "version: 1\nforge: github\n")
    assert forge.resolve(repo2) == "github"


def test_c1_an_invalid_config_is_no_provider(tmp_path):
    repo = make_repo(tmp_path, AZURE)
    write_config(repo, "version: 1\nforge: gitlab\n")
    assert forge.resolve(repo) is None


def test_c1_github_keeps_todays_argv_and_never_asks_az(fakes, monkeypatch):
    repo = make_repo(fakes, GITHUB)
    monkeypatch.setenv("GH_LIST_OUT", '[{"number":7,"state":"OPEN"}]')
    assert gate(repo) is None
    monkeypatch.setenv("GH_LIST_OUT", "[]")
    monkeypatch.setenv("GH_VIEW_OUT", '{"state":"MERGED","headRefName":"feat/T-1-x"}')
    assert gate(repo) is None
    monkeypatch.setenv("GH_LIST_OUT", '[{"number":4,"headRefName":"feat/x"}]')
    said = sb.awaiting_review(repo, timeout=5)
    assert any("#4" in line for line in said), said
    assert calls(fakes, "gh") == [
        ["pr", "list", "--head", "feat/T-1-x", "--state", "all", "--json", "number,state"],
        ["pr", "view", "7", "--json", "state,headRefName"],
        ["pr", "list", "--author", "@me", "--state", "open", "--limit", "30",
         "--json", "number,title,headRefName,reviewDecision,updatedAt"],
    ]
    assert calls(fakes, "az") == [], "a GitHub repository asked az"


def test_c1_an_azure_repo_never_asks_gh(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_LIST_OUT", "[]")
    gate(repo)
    sb.awaiting_review(repo, timeout=5)
    assert calls(fakes, "gh") == [], "an Azure DevOps repository asked gh"
