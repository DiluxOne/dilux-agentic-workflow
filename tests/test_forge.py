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


class _NoForge:
    """Stands for daw/scripts/forge.py where it does not exist (before #84):
    every name looked up on it fails an assert, so each test that needs the
    layer fails on an assertion of its absence, not on the import."""

    def __getattr__(self, name):
        raise AssertionError("daw/scripts/forge.py is missing: no forge.%s" % name)


try:
    import forge  # noqa: E402
except ImportError:
    forge = _NoForge()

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


# ── C2: an active or completed Azure DevOps PR passes the gate ────────────────

def az_pr(number=7, status="active", merge=None, branch="feat/T-1-x", repo="checkout",
          project="Shop", **extra):
    pr = {"pullRequestId": number, "status": status,
          "sourceRefName": "refs/heads/" + branch,
          "repository": {"name": repo, "project": {"name": project}}}
    if merge:
        pr["mergeStatus"] = merge
    pr.update(extra)
    return pr


@pytest.mark.parametrize("status,merge", [("active", None), ("completed", "succeeded")])
def test_c2_a_live_azure_pr_passes_on_the_branch_and_writes_the_receipt(
        fakes, monkeypatch, status, merge):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(41, status, merge)]))
    assert gate(repo) is None
    with open(os.path.join(repo, ".daw-sessions", "pr-T-1.json")) as fh:
        assert json.load(fh) == {"number": 41, "head": "feat/T-1-x"}
    argv = calls(fakes, "az")[0]
    assert argv == ["repos", "pr", "list", "--org", "https://dev.azure.com/acme",
                    "--project", "Shop", "--repository", "checkout",
                    "--source-branch", "refs/heads/feat/T-1-x", "--status", "all",
                    "--top", "100", "--detect", "false", "-o", "json"], argv


@pytest.mark.parametrize("status,merge", [("active", None), ("completed", "succeeded")])
def test_c2_the_receipt_path_asks_az_pr_show_and_passes(fakes, monkeypatch, status, merge):
    repo = make_repo(fakes, AZURE, branch="main")
    write_receipt(repo, 41)
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(41, status, merge)))
    monkeypatch.setenv("AZ_LIST_OUT", "[]")
    assert gate(repo) is None
    assert calls(fakes, "az")[0] == ["repos", "pr", "show", "--id", "41",
                                     "--org", "https://dev.azure.com/acme",
                                     "--detect", "false", "-o", "json"]


def test_c2_refs_heads_is_stripped_before_the_ticket_check(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE, branch="main")
    write_receipt(repo, 41)
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(41, branch="feat/T-1-x")))
    assert forge.pr_view(repo, 41) == {"number": 41, "state": "OPEN", "head": "feat/T-1-x"}
    # A branch `refs/heads/T-1` would name the ticket even unstripped; this one
    # only matches once the prefix is gone and the head is compared whole.
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(41, branch="feat/T-1-x")]))
    assert forge.pr_list_by_head(repo, "feat/T-1-x") == [
        {"number": 41, "state": "OPEN", "head": "feat/T-1-x"}]


def test_c2_the_mapping_of_every_state(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    cases = [(az_pr(1, "active"), "OPEN"),
             (az_pr(2, "completed", "succeeded"), "MERGED"),
             (az_pr(4, "completed", "conflicts"), None),
             (az_pr(5, "completed"), None),
             (az_pr(6, "notSet"), None)]
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([pr for pr, _ in cases]))
    got = forge.pr_list_by_head(repo, "feat/T-1-x")
    assert [p["state"] for p in got] == [want for _, want in cases]


def test_c2_an_azure_repo_asks_az_and_never_gh(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(41)]))
    assert gate(repo) is None
    assert calls(fakes, "gh") == []
    assert calls(fakes, "az"), "an Azure DevOps repository never asked az"


def test_c2_a_visualstudio_remote_asks_its_org(fakes, monkeypatch):
    repo = make_repo(fakes, "https://acme.visualstudio.com/Shop/_git/checkout")
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(41)]))
    assert gate(repo) is None
    argv = calls(fakes, "az")[0]
    assert argv[argv.index("--org") + 1] == "https://dev.azure.com/acme", argv


# ── C3: an abandoned Azure DevOps PR refuses, as a closed GitHub one does ─────

def test_c3_abandoned_maps_to_closed(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(41, "abandoned")]))
    assert forge.pr_list_by_head(repo, "feat/T-1-x") == [
        {"number": 41, "state": "CLOSED", "head": "feat/T-1-x"}]


def test_c3_an_abandoned_pr_refuses_on_the_branch(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(41, "abandoned")]))
    why = gate(repo)
    assert why and "the forge has none" in why and "CLOSED one" in why, why
    assert not os.path.exists(os.path.join(repo, ".daw-sessions", "pr-T-1.json"))


def test_c3_an_abandoned_pr_refuses_on_the_receipt(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE, branch="main")
    write_receipt(repo, 41)
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(41, "abandoned")))
    why = gate(repo)
    assert why and "PR #41" in why and "CLOSED" in why, why


def test_c3_the_wording_is_the_github_one(fakes, monkeypatch):
    gh_repo = make_repo(fakes / "gh", GITHUB, branch="main")
    write_receipt(gh_repo, 41)
    monkeypatch.setenv("GH_VIEW_OUT", '{"state":"CLOSED","headRefName":"feat/T-1-x"}')
    az_repo = make_repo(fakes / "az", AZURE, branch="main")
    write_receipt(az_repo, 41)
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(41, "abandoned")))
    assert gate(az_repo) == gate(gh_repo)


# ── C4: a failing az is no verdict, never "no PR" or "not merged" ─────────────

CANNOT = "could not check your open pull requests"
PAT = "pat-that-must-never-be-printed"

# Each way az can fail, as the env of the fake: (name, env for the route).
FAILURES = [
    ("unauthenticated", {"RC": "1", "ERR": "ERROR: Before you can run Azure DevOps commands, "
                                           "you need to run the login command (az login)\n"}),
    ("extension missing", {"RC": "2", "ERR": "az: 'repos' is misspelled or not recognized\n"}),
    ("failed with output", {"RC": "1", "OUT": "[]", "ERR": "ERROR: TF400813: not authorized\n"}),
    ("unparseable", {"OUT": "<html>proxy says no</html>"}),
    ("wrong shape", {"OUT": '{"value": "not a list"}'}),
    ("timeout", {"SLEEP": "3", "OUT": "[]"}),
]


def _fail(monkeypatch, route, env):
    for k, v in env.items():
        monkeypatch.setenv("AZ_%s_%s" % (route, k), v)
    if "SLEEP" in env:
        monkeypatch.setattr(forge, "TIMEOUT", 1)


def refused(said, question):
    """#236: a forge DAW knows that could not be asked is no verdict, and the
    gate does not pass on it: it names the question and how to go on."""
    assert said and "nothing was decided" in said and "could not be asked" in said, said
    assert question in said and "Claim the gate again" in said, said
    assert "the forge has none" not in said, said


@pytest.mark.parametrize("name,env", FAILURES, ids=[n for n, _ in FAILURES])
def test_c4_a_failing_list_is_no_verdict(fakes, monkeypatch, name, env):
    repo = make_repo(fakes, AZURE)
    _fail(monkeypatch, "LIST", env)
    assert forge.pr_list_by_head(repo, "feat/T-1-x") is forge.NO_VERDICT
    refused(gate(repo), "az repos pr list")
    assert not os.path.exists(os.path.join(repo, ".daw-sessions", "pr-T-1.json"))


@pytest.mark.parametrize("name,env", FAILURES, ids=[n for n, _ in FAILURES])
def test_c4_a_failing_show_is_no_verdict(fakes, monkeypatch, name, env):
    repo = make_repo(fakes, AZURE, branch="main")
    _fail(monkeypatch, "SHOW", env)
    assert vt._pr_by_number_missing(repo, "T-1", {"number": 41}) is vt._NO_VERDICT, \
        f"az {name} on the receipt's PR was read as a verdict"


@pytest.mark.parametrize("item", [{"status": "active"},
                                  {"pullRequestId": "41", "status": "active",
                                   "sourceRefName": "refs/heads/feat/T-1-x"},
                                  "41"])
def test_c4_a_list_with_an_item_of_the_wrong_shape_is_no_verdict(fakes, monkeypatch, item):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([item]))
    assert forge.pr_list_by_head(repo, "feat/T-1-x") is forge.NO_VERDICT
    refused(gate(repo), "az repos pr list")


def test_c4_az_not_installed_is_no_verdict(fakes, monkeypatch, tmp_path):
    repo = make_repo(fakes, AZURE)
    only_git = tmp_path / "only-git"
    only_git.mkdir()
    import shutil
    os.symlink(shutil.which("git"), str(only_git / "git"))
    monkeypatch.setenv("PATH", str(only_git))
    assert forge.pr_list_by_head(repo, "feat/T-1-x") is forge.NO_VERDICT
    assert forge.pr_view(repo, 41) is forge.NO_VERDICT
    refused(gate(repo), "`az` is not installed")
    said = sb.awaiting_review(repo, timeout=5)
    assert said and CANNOT in said[0] and "`az` is not installed" in said[0], said


def test_c4_an_unknown_state_is_no_verdict_never_closed(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(41, "abandoned"),
                                                  az_pr(42, "completed", "conflicts")]))
    assert gate(repo) is None, "a merge that did not succeed was read as 'the forge has none'"
    write_receipt(repo, 42)
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(42, "completed", "rejectedByPolicy")))
    assert vt._pr_by_number_missing(repo, "T-1", {"number": 42}) is vt._NO_VERDICT


def test_c4_forge_azure_on_a_github_remote_is_no_verdict(fakes, monkeypatch):
    repo = make_repo(fakes, GITHUB)
    write_config(repo, "version: 1\nforge: azure\n")
    assert forge.pr_list_by_head(repo, "feat/T-1-x") is forge.NO_VERDICT
    assert forge.pr_view(repo, 41) is forge.NO_VERDICT
    assert calls(fakes, "az") == [] and calls(fakes, "gh") == []


def test_236_on_a_host_no_forge_answers_for_the_gate_passes_and_says_so(fakes, monkeypatch, capsys):
    repo = make_repo(fakes, "https://gitlab.example/acme/checkout.git")
    monkeypatch.setenv("GH_LIST_RC", "1")
    assert gate(repo) is None
    said = capsys.readouterr().err
    assert "rests on the record alone" in said and "gh pr list" in said, said
    # `forge: github` (a GitHub Enterprise host) holds the same host to it.
    write_config(repo, "version: 1\nforge: github\n")
    refused(gate(repo), "gh pr list")


def test_236_the_receipts_pull_request_that_cannot_be_asked_about_is_no_pass(fakes, monkeypatch):
    # The list answers, and says the branch has none: the receipt's own pull
    # request is still the one the gate was earned on, and it was not read.
    repo = make_repo(fakes, AZURE)
    write_receipt(repo, 41)
    monkeypatch.setenv("AZ_SHOW_RC", "1")
    monkeypatch.setenv("AZ_LIST_OUT", "[]")
    refused(gate(repo), "az repos pr show")


@pytest.mark.parametrize("url,view,listed,err,live", [
    (GITHUB, "GH_VIEW", "GH_LIST", "GraphQL: Could not resolve to a PullRequest with the number "
     "of 41. (repository.pullRequest)\n", [{"number": 7, "state": "OPEN"}]),
    (AZURE, "AZ_SHOW", "AZ_LIST", "ERROR: TF401180: The requested pull request was not found.\n",
     [{"pullRequestId": 7, "status": "active", "sourceRefName": "refs/heads/feat/T-1-x"}]),
], ids=["github", "azure"])
def test_236_a_receipt_whose_number_the_forge_has_nothing_under_asks_by_the_branch(
        fakes, monkeypatch, url, view, listed, err, live):
    # The forge answered: there is no such pull request. Refusing until it
    # "answers" would lock the ticket for good, and the branch's own decides.
    repo = make_repo(fakes, url)
    write_receipt(repo, 41)
    monkeypatch.setenv(view + "_RC", "1")
    monkeypatch.setenv(view + "_ERR", err)
    monkeypatch.setenv(listed + "_OUT", "[]")
    said = gate(repo)
    assert said and "the forge has none" in said, said
    monkeypatch.setenv(listed + "_OUT", json.dumps(live))
    assert gate(repo) is None


def test_c4_an_invalid_config_asks_nothing(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    write_config(repo, "version: 1\nforge: gitlab\n")
    assert forge.pr_list_by_head(repo, "feat/T-1-x") is forge.NO_VERDICT
    refused(gate(repo), ".daw/config.yml is invalid")
    said = sb.awaiting_review(repo, timeout=5)
    assert said and CANNOT in said[0], said
    assert calls(fakes, "az") == [] and calls(fakes, "gh") == []


@pytest.mark.parametrize("name,env", FAILURES, ids=[n for n, _ in FAILURES])
def test_c4_the_boot_says_it_could_not_look(fakes, monkeypatch, name, env):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZURE_DEVOPS_EXT_PAT", PAT)
    monkeypatch.setenv("AZ_ME_OUT", "dev@acme.example\n")
    if "SLEEP" in env:
        monkeypatch.setenv("AZ_LIST_SLEEP", env["SLEEP"])
        said = sb.awaiting_review(repo, timeout=1)
        assert said and "did not finish in 1 s" in said[0], said
        return
    _fail(monkeypatch, "LIST", env)
    said = sb.awaiting_review(repo, timeout=5)
    assert said and CANNOT in said[0], f"az {name} at boot read as no pull requests: {said}"
    assert "az" in said[0], f"the line does not name the CLI that failed: {said}"
    assert not any(PAT in line for line in said)


def test_c4_the_boot_cannot_say_who_you_are(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZURE_DEVOPS_EXT_PAT", PAT)
    monkeypatch.setenv("AZ_ME_RC", "1")
    monkeypatch.setenv("AZ_ME_ERR", "ERROR: Please run 'az login' to setup account.\n")
    monkeypatch.setenv("AZ_LIST_OUT", "[]")
    said = sb.awaiting_review(repo, timeout=5)
    assert said and CANNOT in said[0] and "az account show" in said[0], said
    assert not any(PAT in line for line in said)
    assert [c[:3] for c in calls(fakes, "az")] == [["account", "show", "--query"]], \
        "the list ran without knowing whose pull requests to ask for"


def test_c4_the_boot_lists_and_reads_the_votes(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_ME_OUT", "dev@acme.example\n")
    prs = [az_pr(1, branch="feat/a", title="a",
                 reviewers=[{"vote": 10, "isRequired": True}, {"vote": -10}]),
           az_pr(2, branch="feat/b", title="b",
                 reviewers=[{"vote": 10, "isRequired": True}, {"vote": 0}]),
           az_pr(3, branch="feat/c", title="c",
                 reviewers=[{"vote": 5, "isRequired": True}, {"vote": 0, "isRequired": True}]),
           az_pr(4, branch="feat/d", title="d", reviewers=[]),
           az_pr(5, branch="feat/e", title="e", reviewers=[{"vote": 0}])]
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps(prs))
    said = sb.awaiting_review(repo, timeout=5)
    text = "\n".join(said)
    assert "5 open pull request(s)" in text, said
    line = {n: next(l for l in said if "#%d " % n in l) for n in range(1, 6)}
    assert "changes requested" in line[1]
    assert "approved" in line[2]
    assert "approved" not in line[3] and "changes" not in line[3]
    assert "approved" not in line[4] and "approved" not in line[5]
    assert calls(fakes, "az")[1] == [
        "repos", "pr", "list", "--org", "https://dev.azure.com/acme", "--project", "Shop",
        "--repository", "checkout", "--creator", "dev@acme.example", "--status", "active",
        "--top", "30", "--detect", "false", "-o", "json"]


# The shape of what `gh` returns is checked once, in `forge.py` (the one place
# that reads the CLI's answer); the boot trusts what the forge hands it. These
# reach that check through a fake `gh`, end to end, so the line the boot prints
# is the one a forge.py that stopped checking would break.

def test_c4_the_boot_refuses_an_answer_that_is_not_a_list(fakes, monkeypatch):
    repo = make_repo(fakes, GITHUB)
    monkeypatch.setenv("GH_LIST_OUT", '{"number": 4, "headRefName": "feat/x"}')
    prs, why = forge.open_prs_by_me(repo, timeout=5)
    assert prs is None and why and "not a list" in why, (prs, why)
    said = sb.awaiting_review(repo, timeout=5)
    assert said and CANNOT in said[0] and "not a list" in said[0], \
        f"an object from gh was read as pull requests: {said}"


def test_c4_the_boot_skips_entries_that_are_not_pull_requests(fakes, monkeypatch):
    repo = make_repo(fakes, GITHUB)
    monkeypatch.setenv("GH_LIST_OUT", '["feat/x", 3, {"number": 4, "headRefName": "feat/y"}]')
    prs, why = forge.open_prs_by_me(repo, timeout=5)
    assert why is None and prs == [{"number": 4, "headRefName": "feat/y"}], (prs, why)
    said = sb.awaiting_review(repo, timeout=5)
    assert said and "1 open pull request(s)" in said[0], said
    assert any("#4 feat/y" in line for line in said), said


def test_c4_gh_timeouts_keep_their_own_sentence(fakes, monkeypatch):
    repo = make_repo(fakes, GITHUB)
    monkeypatch.setenv("GH_LIST_SLEEP", "3")
    said = sb.awaiting_review(repo, timeout=1)
    assert said and "did not finish in 1 s" in said[0] and "gh pr list" in said[0], said


def test_c4_no_write_to_the_forge_and_no_policy_bypass():
    path = os.path.join(SCRIPTS, "forge.py")
    assert os.path.isfile(path), "daw/scripts/forge.py is missing"
    src = open(path, encoding="utf-8").read()
    assert "bypass" not in src, "forge.py names a policy bypass"
    # The one write is #106's: `create_issue` opens the ticket's issue or work
    # item for `daw new`. Nothing else in the module may build a write.
    start = src.index("def create_issue(")
    end = src.index("\ndef ", start + 1)
    issue = src[start:end]
    assert '"issue", "create"' in issue and '"work-item", "create"' in issue
    rest = src[:start] + src[end:]
    for verb in ('"update"', '"create"', '"merge"', '"set-vote"', '"complete"'):
        assert verb not in rest, f"forge.py builds a command that writes: {verb}"
        assert verb == '"create"' or verb not in issue


# ── C5: the slug is org/project/repo on Azure DevOps, owner/repo on GitHub ───

@pytest.mark.parametrize("url,org,project,repo", [
    ("git@ssh.dev.azure.com:v3/o/p/r", "o", "p", "r"),
    ("https://dev.azure.com/o/p/_git/r", "o", "p", "r"),
    ("https://o@dev.azure.com/o/My%20Proj/_git/r.git", "o", "My Proj", "r"),
    ("https://o.visualstudio.com/DefaultCollection/p/_git/r", "o", "p", "r"),
    ("https://o.visualstudio.com/p/_git/r", "o", "p", "r"),
    ("o@vs-ssh.visualstudio.com:v3/o/p/r", "o", "p", "r"),
    ("ssh://git@ssh.dev.azure.com/v3/o/p/r", "o", "p", "r"),
    ("https://dev.azure.com/o/p/_git/web.app", "o", "p", "web.app"),
    ("https://dev.azure.com/o/p/_git/r/", "o", "p", "r"),
    # A repository named like its project: Azure DevOps leaves the project out.
    ("https://dev.azure.com/o/_git/r", "o", "r", "r"),
    ("https://o@dev.azure.com/o/_git/r.git", "o", "r", "r"),
    ("https://o.visualstudio.com/_git/r", "o", "r", "r"),
    ("https://o.visualstudio.com/DefaultCollection/_git/r", "o", "r", "r"),
])
def test_c5_azure_remotes_name_org_project_and_repo(url, org, project, repo):
    got = forge.parse_remote(url)
    assert got == {"provider": "azure", "org": org, "project": project, "repo": repo,
                   "slug": "%s/%s/%s" % (org, project, repo)}, got


@pytest.mark.parametrize("url", [
    "https://dev.azure.com/o/p/r",                    # no _git
    "git@ssh.dev.azure.com:v2/o/p/r",                 # not v3
    "git@ssh.dev.azure.com:v3/o/p",                   # two parts
    "https://dev.azure.com/o/p/_git/r/extra",
])
def test_c5_a_malformed_azure_remote_is_no_slug(url):
    assert forge.parse_remote(url) is None, url


@pytest.mark.parametrize("url,slug", [
    ("https://github.com/a/next.js.git", "a/next.js"),
    ("https://github.com/a/next.js", "a/next.js"),
    ("git@github.com:acme/ws.git", "acme/ws"),
    ("ssh://git@github.com/acme/ws.git", "acme/ws"),
    ("https://github.com/acme/ws/", "acme/ws"),
])
def test_c5_a_github_slug_keeps_its_two_parts(url, slug):
    got = forge.parse_remote(url)
    assert got == {"provider": "github", "owner": slug.split("/")[0],
                   "repo": slug.split("/")[1], "slug": slug}, got
    fip = _load("fip_forge", "daw/scripts/family_index_pr.py")
    assert fip._slug_from_url(url) == slug, "family_index_pr's GitHub slug moved"


def test_c5_the_family_slug_stays_github_only_until_stage_2():
    fip = _load("fip_forge2", "daw/scripts/family_index_pr.py")
    assert fip._slug_from_url("https://dev.azure.com/o/p/_git/r") is None


def test_c4_a_value_that_reads_as_a_flag_never_reaches_az(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_LIST_OUT", "[]")
    assert forge.pr_list_by_head(repo, "--help") is forge.NO_VERDICT
    assert forge.pr_view(repo, "-1") is forge.NO_VERDICT
    assert calls(fakes, "az") == []


@pytest.mark.parametrize("number", ["\u00b2", "\u0664\u0661"])
def test_c4_az_pr_show_takes_only_an_ascii_number(fakes, monkeypatch, number):
    # `str.isdigit()` says yes to a superscript or an Arabic-Indic digit too.
    repo = make_repo(fakes, AZURE, branch="main")
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(41)))
    assert forge.pr_view(repo, number) is forge.NO_VERDICT
    assert calls(fakes, "az") == []
    assert forge.pr_view(repo, 41)["number"] == 41


def test_c4_a_pr_of_another_repository_is_no_verdict(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE, branch="main")
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(41, repo="payments")))
    assert forge.pr_view(repo, 41) is forge.NO_VERDICT


def test_c4_a_pr_of_a_same_named_repository_in_another_project_is_no_verdict(
        fakes, monkeypatch):
    repo = make_repo(fakes, AZURE, branch="main")
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(41, project="Payments")))
    assert forge.pr_view(repo, 41) is forge.NO_VERDICT
    monkeypatch.setenv("AZ_SHOW_OUT", json.dumps(az_pr(41)))
    assert forge.pr_view(repo, 41)["number"] == 41


def test_c4_the_boot_does_not_drop_a_pr_of_the_wrong_shape(fakes, monkeypatch):
    repo = make_repo(fakes, AZURE)
    monkeypatch.setenv("AZ_ME_OUT", "dev@acme.example\n")
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(1, branch="feat/a", title="a"),
                                                  {"pullRequestId": "2"}]))
    said = sb.awaiting_review(repo, timeout=5)
    assert said and CANNOT in said[0] and "shape" in said[0], \
        f"a malformed PR was dropped and the count printed anyway: {said}"


@pytest.mark.parametrize("number", ["feat/T-1-x", "-R", "https://github.com/a/b/pull/1",
                                    "\u00b2", "\u0664\u0661"])
def test_c4_gh_pr_view_takes_only_a_number(fakes, monkeypatch, number):
    repo = make_repo(fakes, GITHUB, branch="main")
    monkeypatch.setenv("GH_VIEW_OUT", json.dumps({"state": "OPEN", "headRefName": "feat/T-1-x"}))
    assert forge.pr_view(repo, number) is forge.NO_VERDICT
    assert calls(fakes, "gh") == []
    assert forge.pr_view(repo, 41)["state"] == "OPEN"


# ── `forge: azure` on a remote whose host is not Azure's ─────────────────────

@pytest.mark.parametrize("url", [
    "https://git.corp.example/mirror/acme/Shop/_git/checkout",
    "git@proxy.corp.example:v3/acme/Shop/checkout",
])
def test_forge_azure_on_a_mirror_reads_the_coordinates_in_its_path(fakes, monkeypatch, url):
    repo = make_repo(fakes, url)
    write_config(repo, "version: 1\nforge: azure\n")
    monkeypatch.setenv("AZ_LIST_OUT", json.dumps([az_pr(41)]))
    assert gate(repo) is None
    argv = calls(fakes, "az")[0]
    assert argv[:9] == ["repos", "pr", "list", "--org", "https://dev.azure.com/acme",
                        "--project", "Shop", "--repository", "checkout"], argv
    assert calls(fakes, "gh") == []


def test_forge_azure_on_a_mirror_without_the_coordinates_says_why(fakes, monkeypatch):
    repo = make_repo(fakes, "https://git.corp.example/checkout.git")
    write_config(repo, "version: 1\nforge: azure\n")
    assert forge.pr_list_by_head(repo, "feat/T-1-x") is forge.NO_VERDICT
    said = sb.awaiting_review(repo, timeout=5)
    assert said and CANNOT in said[0] and "Azure DevOps" in said[0], said
    assert calls(fakes, "az") == [] and calls(fakes, "gh") == []


# ── C6: every Azure path has a mutation the suite is measured against ────────

# One mutation of `forge.py` for each Azure path: host detection (one per host
# form), each state mapping, the `refs/heads/` strip, failure → no verdict, the
# three-part slug and the config override. Each must name its path in its label.
AZURE_PATHS = [
    "dev.azure.com https remote", "ssh.dev.azure.com remote", "vs-ssh.visualstudio.com remote",
    "*.visualstudio.com remote", "host matched as a substring",
    "`active`", "`completed`", "`abandoned`", "unknown state",
    "`refs/heads/`", "gate: az exits non-zero", "az cannot run", "az answers the wrong shape",
    "three-part slug", "percent-encoded", "DefaultCollection",
    "`forge:` override", "invalid .daw/config.yml",
    "a GitHub remote", "a value starting with `-`", "another repository",
    "boot: az exits non-zero", "boot: votes",
]


def test_c6_the_azure_tests_run_with_no_azure_devops_reachable(fakes):
    # The fake az is the only az on PATH: nothing above reached a network.
    import shutil
    assert shutil.which("az") == str(fakes / "bin" / "az")


def test_c6_mutate_names_one_mutation_per_azure_path():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    mut = _load("mutate_forge", "scripts/mutate.py")
    on_forge = [label for label, apply in mut.MUTATIONS
                if getattr(apply, "probe", (None, None))[1] == "daw/scripts/forge.py"
                and label.startswith("Azure DevOps")]
    for path in AZURE_PATHS:
        hits = [label for label in on_forge if path in label]
        assert len(hits) == 1, f"the Azure path {path!r} has {len(hits)} mutations: {hits}"
        assert hits[0] in out.stdout, f"--list does not name {hits[0]!r}"


def test_c1_an_empty_gh_answer_still_reads_as_it_did(fakes, monkeypatch):
    # Before the forge layer, `gh pr list` printing nothing read as `[]`: the
    # branch has no pull request, and the gate refused. GitHub keeps that.
    repo = make_repo(fakes, GITHUB)
    monkeypatch.setenv("GH_LIST_OUT", "")
    assert forge.pr_list_by_head(repo, "feat/T-1-x") == []
    assert gate(repo) and "the forge has none" in gate(repo)


# ── file_at_default: a file of another repository (#100) ─────────────────────

try:
    from fakecli import FakeCLI  # noqa: E402
except ImportError:
    FakeCLI = None


def need():
    assert FakeCLI is not None, "tests/fakecli.py is missing"
    assert hasattr(forge, "file_at_default"), "forge.file_at_default is missing"

_SHA_A = "a" * 40
_TEXT = "version: 1\nspec-format: openspec\n"


def _gh_routes(content=None, file_out=None, file_err=None):
    import base64
    content = _TEXT if content is None else content
    out = file_out if file_out is not None else json.dumps(
        {"type": "file", "encoding": "base64",
         "content": base64.b64encode(content.encode()).decode()})
    route = {"out": out} if file_err is None else {"err": file_err, "rc": 1}
    return {"api repos/acme/ws": {"out": json.dumps({"default_branch": "main"})},
            "api repos/acme/ws/commits/main --jq .sha": {"out": _SHA_A + "\n"},
            "api repos/acme/ws/contents/.daw/config.yml?ref=" + _SHA_A: route}


_AZ_INVOKE = ("devops invoke --area git --resource items --route-parameters project=Shop "
              "repositoryId=ws --query-parameters path=/.daw/config.yml "
              "versionDescriptor.version=main versionDescriptor.versionType=branch "
              "includeContent=true --org https://dev.azure.com/acme --detect false -o json")
_AZ_SHOW = ("repos show --repository ws --project Shop --org https://dev.azure.com/acme "
            "--detect false -o json")


def _az_routes(item=None):
    item = item if item is not None else {"out": json.dumps(
        {"content": _TEXT, "commitId": _SHA_A, "path": "/.daw/config.yml"})}
    return {_AZ_SHOW: {"out": json.dumps({"defaultBranch": "refs/heads/main"})},
            _AZ_INVOKE: item,
            "repos ref list": {"out": json.dumps(
                [{"name": "refs/heads/main", "objectId": _SHA_A}])}}


def test_file_at_default_reads_github_through_gh(tmp_path, monkeypatch):
    need()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", _gh_routes()).add("az", {})
    got = forge.file_at_default("acme/ws", ".daw/config.yml", str(tmp_path))
    assert got == {"text": _TEXT, "sha": _SHA_A}
    assert [c[:2] for c in fakes.calls("gh")] == [
        ["api", "repos/acme/ws"], ["api", "repos/acme/ws/commits/main"],
        ["api", "repos/acme/ws/contents/.daw/config.yml?ref=" + _SHA_A]]
    assert fakes.calls("az") == []


def test_file_at_default_reads_azure_through_az(tmp_path, monkeypatch):
    need()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", _az_routes()).add("gh", {})
    got = forge.file_at_default("acme/Shop/ws", ".daw/config.yml", str(tmp_path))
    assert got == {"text": _TEXT, "sha": _SHA_A}
    assert [" ".join(c) for c in fakes.calls("az")] == [_AZ_SHOW, _AZ_INVOKE]
    assert fakes.calls("gh") == []


@pytest.mark.parametrize("routes", [
    {"api": {"err": "HTTP 401: Bad credentials\n", "rc": 1}},
    dict(_gh_routes(file_err="HTTP 500: boom\n")),
    dict(_gh_routes(file_out="not json")),
    dict(_gh_routes(file_out=json.dumps({"type": "dir"}))),
    dict(_gh_routes(), **{"api repos/acme/ws/commits/main --jq .sha": {"out": "\n"}}),
], ids=["auth", "server-error", "not-json", "not-a-file", "no-sha"])
def test_a_failing_gh_is_no_verdict_never_an_empty_file(tmp_path, monkeypatch, routes):
    need()
    FakeCLI(tmp_path, monkeypatch).add("gh", routes)
    assert forge.file_at_default("acme/ws", ".daw/config.yml", str(tmp_path)) \
        is forge.NO_VERDICT


def test_a_slow_gh_is_no_verdict(tmp_path, monkeypatch):
    need()
    FakeCLI(tmp_path, monkeypatch).add("gh", {"api": {"sleep": 3}})
    monkeypatch.setattr(forge, "TIMEOUT", 1)
    assert forge.file_at_default("acme/ws", ".daw/config.yml", str(tmp_path)) \
        is forge.NO_VERDICT


def test_gh_404_is_an_absent_file_at_that_commit(tmp_path, monkeypatch):
    need()
    FakeCLI(tmp_path, monkeypatch).add(
        "gh", _gh_routes(file_err="gh: Not Found (HTTP 404)\n"))
    assert forge.file_at_default("acme/ws", ".daw/config.yml", str(tmp_path)) == \
        {"text": None, "sha": _SHA_A}


@pytest.mark.parametrize("item", [
    {"err": "ERROR: TF400813: not authorized\n", "rc": 1},
    {"out": "not json"},
    {"out": json.dumps({"content": _TEXT})},
    {"out": json.dumps({"content": _TEXT, "commitId": "nope"})},
], ids=["refused", "not-json", "no-commit", "bad-commit"])
def test_a_failing_az_is_no_verdict_never_an_empty_file(tmp_path, monkeypatch, item):
    need()
    FakeCLI(tmp_path, monkeypatch).add("az", _az_routes(item))
    assert forge.file_at_default("acme/Shop/ws", ".daw/config.yml", str(tmp_path)) \
        is forge.NO_VERDICT


def test_a_slow_az_is_no_verdict(tmp_path, monkeypatch):
    need()
    FakeCLI(tmp_path, monkeypatch).add("az", {"repos": {"sleep": 3}})
    monkeypatch.setattr(forge, "TIMEOUT", 1)
    assert forge.file_at_default("acme/Shop/ws", ".daw/config.yml", str(tmp_path)) \
        is forge.NO_VERDICT


def test_az_tf401174_is_an_absent_file_at_that_commit(tmp_path, monkeypatch):
    need()
    FakeCLI(tmp_path, monkeypatch).add("az", _az_routes(
        {"err": "ERROR: TF401174: The item '/.daw/config.yml' could not be found\n", "rc": 1}))
    assert forge.file_at_default("acme/Shop/ws", ".daw/config.yml", str(tmp_path)) == \
        {"text": None, "sha": _SHA_A}


@pytest.mark.parametrize("slug,path", [
    ("acme", ".daw/config.yml"), ("a/b/c/d", ".daw/config.yml"), ("-x/ws", ".daw/config.yml"),
    ("acme/ws", "../secret"), ("acme/ws", "/etc/passwd"), ("acme/ws", "a b"),
    ("acme/-p/ws", ".daw/config.yml"), ("../ws", ".daw/config.yml"), ("acme/..", ".daw/config.yml"),
])
def test_a_slug_or_path_of_the_wrong_shape_asks_nothing(tmp_path, monkeypatch, slug, path):
    need()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", _gh_routes()).add("az", _az_routes())
    assert forge.file_at_default(slug, path, str(tmp_path)) is forge.NO_VERDICT
    assert fakes.calls("gh") == [] and fakes.calls("az") == []


# ── file_at_commit: a file of another repository at a commit (#105) ──────────
#
# `daw verify` asks the forge for the workspace commit a ticket recorded. A
# commit the forge says it does not have is NO_COMMIT, an answer; anything
# the forge cannot say is NO_VERDICT, never a pass and never "no commit".

_AZ_AT = ("devops invoke --area git --resource items --route-parameters project=Shop "
          "repositoryId=ws --query-parameters path=/.daw/config.yml "
          "versionDescriptor.version=%s versionDescriptor.versionType=commit "
          "includeContent=true --org https://dev.azure.com/acme --detect false -o json" % _SHA_A)


def need_at():
    assert FakeCLI is not None, "tests/fakecli.py is missing"
    assert hasattr(forge, "file_at_commit"), "forge.file_at_commit is missing"


def _gh_at(commit=None, contents=None, repo=None):
    import base64
    return {"api repos/acme/ws": repo if repo is not None else {"out": json.dumps(
                {"full_name": "acme/ws", "default_branch": "main"})},
            "api repos/acme/ws/commits/%s --jq .sha" % _SHA_A:
                commit if commit is not None else {"out": _SHA_A + "\n"},
            "api repos/acme/ws/contents/.daw/config.yml?ref=" + _SHA_A:
                contents if contents is not None else {"out": json.dumps(
                    {"type": "file", "encoding": "base64",
                     "content": base64.b64encode(_TEXT.encode()).decode()})}}


def test_file_at_commit_reads_github_at_that_commit(tmp_path, monkeypatch):
    need_at()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", _gh_at()).add("az", {})
    got = forge.file_at_commit("acme/ws", ".daw/config.yml", _SHA_A, str(tmp_path))
    assert got == {"text": _TEXT, "sha": _SHA_A}
    assert [c[:2] for c in fakes.calls("gh")] == [
        ["api", "repos/acme/ws"],
        ["api", "repos/acme/ws/commits/" + _SHA_A],
        ["api", "repos/acme/ws/contents/.daw/config.yml?ref=" + _SHA_A]]


@pytest.mark.parametrize("err", ["gh: No commit found for SHA: %s (HTTP 422)\n" % _SHA_A,
                                 "gh: Not Found (HTTP 404)\n"])
def test_a_commit_github_does_not_have_is_no_commit(tmp_path, monkeypatch, err):
    need_at()
    FakeCLI(tmp_path, monkeypatch).add("gh", _gh_at(commit={"err": err, "rc": 1}))
    assert forge.file_at_commit("acme/ws", ".daw/config.yml", _SHA_A, str(tmp_path)) \
        is forge.NO_COMMIT


def test_a_workspace_repo_the_token_cannot_read_is_no_verdict_not_no_commit(
        tmp_path, monkeypatch):
    # GitHub answers 404 for a private repository the token cannot see, on the
    # repository and on its commits alike: that says nothing about the commit.
    need_at()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", _gh_at(
        repo={"err": "gh: Not Found (HTTP 404)\n", "rc": 1},
        commit={"err": "gh: Not Found (HTTP 404)\n", "rc": 1}))
    assert forge.file_at_commit("acme/ws", ".daw/config.yml", _SHA_A, str(tmp_path)) \
        is forge.NO_VERDICT
    assert [c[:2] for c in fakes.calls("gh")] == [["api", "repos/acme/ws"]]


@pytest.mark.parametrize("commit", [{"err": "gh: HTTP 401: Bad credentials\n", "rc": 1},
                                    {"out": "b" * 40 + "\n"}, {"sleep": 3}])
def test_a_github_that_cannot_say_is_no_verdict(tmp_path, monkeypatch, commit):
    FakeCLI(tmp_path, monkeypatch).add("gh", _gh_at(commit=commit))
    monkeypatch.setattr(forge, "TIMEOUT", 1)
    assert forge.file_at_commit("acme/ws", ".daw/config.yml", _SHA_A, str(tmp_path)) \
        is forge.NO_VERDICT


def test_file_at_commit_reads_azure_at_that_commit(tmp_path, monkeypatch):
    need_at()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_AT: {"out": json.dumps(
        {"content": _TEXT, "commitId": _SHA_A})}}).add("gh", {})
    got = forge.file_at_commit("acme/Shop/ws", ".daw/config.yml", _SHA_A, str(tmp_path))
    assert got == {"text": _TEXT, "sha": _SHA_A}
    assert [" ".join(c) for c in fakes.calls("az")] == [_AZ_AT]


@pytest.mark.parametrize("answer,expected", [
    ({"err": "ERROR: TF401175: The version descriptor could not be resolved\n", "rc": 1},
     "no-commit"),
    ({"err": "ERROR: TF401174: The item '/.daw/config.yml' could not be found\n", "rc": 1},
     "absent"),
    ({"err": "ERROR: TF400813: not authorized\n", "rc": 1}, "no-verdict"),
    ({"out": json.dumps({"content": _TEXT, "commitId": "b" * 40})}, "no-verdict"),
])
def test_azure_at_a_commit_tells_no_commit_absent_and_no_verdict_apart(
        tmp_path, monkeypatch, answer, expected):
    need_at()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_AT: answer})
    got = forge.file_at_commit("acme/Shop/ws", ".daw/config.yml", _SHA_A, str(tmp_path))
    want = {"no-commit": forge.NO_COMMIT, "no-verdict": forge.NO_VERDICT}.get(expected)
    if want is None:
        assert got == {"text": None, "sha": _SHA_A}
    else:
        assert got is want


@pytest.mark.parametrize("slug,path,sha", [
    ("acme/ws", ".daw/config.yml", "abc"), ("acme/ws", ".daw/config.yml", "A" * 40),
    ("acme/ws", ".daw/config.yml", _SHA_A + ";rm"), ("acme/ws", "../x", _SHA_A),
    ("acme", ".daw/config.yml", _SHA_A), ("acme/-p/ws", ".daw/config.yml", _SHA_A),
])
def test_a_sha_slug_or_path_of_the_wrong_shape_asks_nothing_at_a_commit(
        tmp_path, monkeypatch, slug, path, sha):
    need_at()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {}).add("az", {})
    assert forge.file_at_commit(slug, path, sha, str(tmp_path)) is forge.NO_VERDICT
    assert fakes.calls("gh") == [] and fakes.calls("az") == []


# ── #139: a slow local git is not the forge's timeout ────────────────────────

def test_a_slow_local_git_is_not_spent_from_the_forges_budget(tmp_path, monkeypatch):
    """Under a mutation shard's load the real `git remote` took more than the
    forge's 1 s, and the boot said git could not read the remotes instead of
    the forge's own sentence. Forced here: git waits 1.5 s, the forge 3 s."""
    need()
    repo = make_repo(tmp_path, GITHUB)
    FakeCLI(tmp_path, monkeypatch).git(sleep={"remote": 1.5}).add(
        "gh", {"pr list": {"sleep": 3, "out": "[]"}}).add("az", {})
    said = sb.awaiting_review(repo, timeout=1)
    # Both programs' limits read the same since #236: the question says whose it is.
    assert said and "did not finish in 1 s" in said[0] and "gh pr list" in said[0], said


# ── #107: merged_pr_for, a merged pull request of another repository ─────────

def need_merged():
    assert FakeCLI is not None, "tests/fakecli.py is missing"
    assert hasattr(forge, "merged_pr_for"), "forge.merged_pr_for is missing"


_AZ_LIST = ("repos pr list --org https://dev.azure.com/org --project proj --repository api "
            "--status completed --top 1000 --detect false -o json")


def _az_completed(number, head, merge):
    return {"pullRequestId": number, "status": "completed", "mergeStatus": merge,
            "sourceRefName": "refs/heads/" + head,
            "repository": {"name": "api", "project": {"name": "proj"}}}


def test_c3_azure_counts_only_the_completed_pr_whose_merge_succeeded(tmp_path, monkeypatch):
    need_merged()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_LIST: {"out": json.dumps([
        _az_completed(41, "feat/FEAT-009-y", "failed"),
        _az_completed(42, "feat/FEAT-009-x", "succeeded")])}}).add("gh", {})
    assert forge.merged_pr_for("org/proj/api", "FEAT-009", str(tmp_path)) == 42
    calls = fakes.calls("az")
    assert len(calls) == 1 and "--source-branch" not in calls[0]
    assert calls[0] == _AZ_LIST.split(" ")
    assert fakes.calls("gh") == []


def test_c3_azure_a_completed_pr_that_did_not_merge_is_none(tmp_path, monkeypatch):
    need_merged()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_LIST: {"out": json.dumps([
        _az_completed(41, "feat/FEAT-009-y", "failed"),
        _az_completed(43, "feat/FEAT-009-z", "conflicts")])}})
    assert forge.merged_pr_for("org/proj/api", "FEAT-009", str(tmp_path)) is None


def test_c3_azure_a_branch_that_names_another_ticket_is_none(tmp_path, monkeypatch):
    need_merged()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_LIST: {"out": json.dumps([
        _az_completed(42, "feat/FEAT-0091-y", "succeeded"),
        _az_completed(44, "chore/FEAT-009-row-api", "succeeded")])}})
    assert forge.merged_pr_for("org/proj/api", "FEAT-009", str(tmp_path)) is None


@pytest.mark.parametrize("route", [
    {"rc": 1, "err": "ERROR: TF400813: not authorized\n"},
    {"out": "{\"not\": \"a list\"}"},
    {"out": json.dumps([{"pullRequestId": "42", "status": "completed",
                         "sourceRefName": "refs/heads/feat/FEAT-009-x"}])},
    {"out": "not json"},
])
def test_c3_azure_a_failure_or_a_wrong_shape_is_no_verdict(tmp_path, monkeypatch, route):
    need_merged()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_LIST: route})
    why = []
    assert forge.merged_pr_for("org/proj/api", "FEAT-009", str(tmp_path), why) \
        is forge.NO_VERDICT
    assert why and why[0]
    if route.get("rc"):
        assert "TF400813" in why[0]


@pytest.mark.parametrize("slug,ticket", [
    ("org/-proj/api", "FEAT-009"), ("org/proj/..", "FEAT-009"), ("org", "FEAT-009"),
    ("a/b/c/d", "FEAT-009"), ("org/proj/api", "-FEAT-009"), ("owner/api", "FEAT 009"),
])
def test_c3_a_slug_or_ticket_of_the_wrong_shape_asks_nothing(tmp_path, monkeypatch, slug,
                                                              ticket):
    need_merged()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {}).add("gh", {})
    assert forge.merged_pr_for(slug, ticket, str(tmp_path)) is forge.NO_VERDICT
    assert fakes.calls("az") == [] and fakes.calls("gh") == []


def test_c3_github_never_reads_a_substring_or_a_row_branch_as_the_merge(tmp_path, monkeypatch):
    need_merged()
    heads = [{"number": 7, "headRefName": "feat/FEAT-0091-y", "state": "MERGED"},
             {"number": 8, "headRefName": "chore/FEAT-009-row-api", "state": "MERGED"}]
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {
        "pr list --repo owner/api --state merged": {"out": json.dumps(heads)}})
    assert forge.merged_pr_for("owner/api", "FEAT-009", str(tmp_path)) is None
    # Narrowed first, then asked once more over the last 1000.
    calls = fakes.calls("gh")
    assert len(calls) == 2 and "head:FEAT-009" in calls[0] and "1000" in calls[1]


# ── #157: merges_of, every merge of a ticket with the commit it left ─────────

_ONE, _TWO, _THREE = "1" * 40, "2" * 40, "3" * 40
_GH_MERGES = "pr list --repo owner/api --state merged"
_GH_NAMED = _GH_MERGES + " --search head:FEAT-009a --limit 100"
_GH_LAST = _GH_MERGES + " --limit 1000"


def need_merges():
    assert hasattr(forge, "merges_of"), "forge.merges_of is missing"


def _gh_pr(number, head, commit, state="MERGED"):
    return {"number": number, "headRefName": head, "state": state,
            "mergeCommit": commit if commit is None else {"oid": commit}}


def _az_done(number, head, commit, merge="succeeded"):
    return dict(_az_completed(number, head, merge),
                lastMergeCommit=commit if commit is None else {"commitId": commit})


def test_157_github_lists_every_merge_of_the_ticket_from_both_pages(tmp_path, monkeypatch):
    need_merges()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {}).add("gh", {
        _GH_NAMED: {"out": json.dumps([_gh_pr(44, "fix/FEAT-009a-again", _TWO),
                                       _gh_pr(45, "feat/FEAT-009ab-x", _THREE),
                                       _gh_pr(46, "feat/FEAT-009-x", _THREE)])},
        _GH_LAST: {"out": json.dumps([_gh_pr(44, "fix/FEAT-009a-again", _TWO),
                                      _gh_pr(41, "feat/FEAT-009a-x", _ONE),
                                      _gh_pr(47, "feat/FEAT-009a-y", None, "CLOSED"),
                                      _gh_pr(48, "feat/FEAT-010-x", None)])}})
    assert forge.merges_of("owner/api", "FEAT-009a", str(tmp_path)) == [
        {"number": 41, "commit": _ONE}, {"number": 44, "commit": _TWO}]
    calls = fakes.calls("gh")
    assert [c[-1] for c in calls] == ["number,headRefName,state,mergeCommit"] * 2
    assert fakes.calls("az") == []


def test_157_azure_lists_every_merge_that_succeeded(tmp_path, monkeypatch):
    need_merges()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {}).add("az", {_AZ_LIST: {
        "out": json.dumps([_az_done(43, "fix/FEAT-009-y", _TWO), _az_done(42, "feat/FEAT-009-x", _ONE),
                           _az_done(41, "feat/FEAT-009-z", None, "conflicts"),
                           _az_done(40, "feat/FEAT-0091-z", None)])}})
    assert forge.merges_of("org/proj/api", "FEAT-009", str(tmp_path)) == [
        {"number": 42, "commit": _ONE}, {"number": 43, "commit": _TWO}]
    assert len(fakes.calls("az")) == 1 and fakes.calls("gh") == []


def test_157_none_is_an_answer_on_both_forges(tmp_path, monkeypatch):
    need_merges()
    FakeCLI(tmp_path, monkeypatch).add("gh", {_GH_MERGES: {"out": "[]"}}).add(
        "az", {_AZ_LIST: {"out": "[]"}})
    why = []
    assert forge.merges_of("owner/api", "FEAT-009", str(tmp_path), why) == []
    assert forge.merges_of("org/proj/api", "FEAT-009", str(tmp_path), why) == []
    assert why == []


_A_MERGE = {"out": json.dumps([_gh_pr(41, "feat/FEAT-009a-x", _ONE)])}


@pytest.mark.parametrize("named, last, said", [
    ({"rc": 1, "err": "HTTP 502\n"}, _A_MERGE, "HTTP 502"),
    # One page is not every merge, whatever it found.
    (_A_MERGE, {"rc": 1, "err": "HTTP 502\n"}, "HTTP 502"),
    (_A_MERGE, {"out": "not json"}, "not JSON"),
    (_A_MERGE, {"out": "{}"}, "not a list"),
    (_A_MERGE, {"out": json.dumps([_gh_pr(42, "feat/FEAT-009a-x", None)])}, "#42"),
    (_A_MERGE, {"out": json.dumps([_gh_pr(42, "feat/FEAT-009a-x", "abc")])}, "#42"),
    (_A_MERGE, {"out": json.dumps([_gh_pr("42", "feat/FEAT-009a-x", _ONE)])}, "no number"),
])
def test_157_github_a_failure_or_a_merge_with_no_commit_is_no_verdict(tmp_path, monkeypatch, named,
                                                                      last, said):
    need_merges()
    FakeCLI(tmp_path, monkeypatch).add("gh", {_GH_NAMED: named, _GH_LAST: last})
    why = []
    assert forge.merges_of("owner/api", "FEAT-009a", str(tmp_path), why) is forge.NO_VERDICT
    assert said in why[0], why


@pytest.mark.parametrize("route, said", [
    ({"rc": 1, "err": "ERROR: TF400813: not authorized\n"}, "TF400813"),
    ({"out": "not json"}, "not JSON"), ({"out": "{}"}, "not a list"),
    ({"out": json.dumps([_az_done(42, "feat/FEAT-009-x", _ONE), {"pullRequestId": "43"}])}, "shape"),
    ({"out": json.dumps([_az_done(42, "feat/FEAT-009-x", None)])}, "#42"),
])
def test_157_azure_a_failure_or_a_merge_with_no_commit_is_no_verdict(tmp_path, monkeypatch, route,
                                                                     said):
    need_merges()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_LIST: route})
    why = []
    assert forge.merges_of("org/proj/api", "FEAT-009", str(tmp_path), why) is forge.NO_VERDICT
    assert said in why[0], why


@pytest.mark.parametrize("slug,ticket", [
    ("org/-proj/api", "FEAT-009"), ("org", "FEAT-009"), ("owner/api", "-FEAT-009"), (None, "FEAT-9")])
def test_157_a_slug_or_ticket_of_the_wrong_shape_asks_nothing(tmp_path, monkeypatch, slug, ticket):
    need_merges()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {}).add("gh", {})
    why = []
    assert forge.merges_of(slug, ticket, str(tmp_path), why) is forge.NO_VERDICT and why
    assert fakes.calls("az") == [] and fakes.calls("gh") == []


# ── #90: a repository's head, an owner's repositories, a whole tree ──────────
#
# The family's reads on Azure DevOps, checked against the fake `az` (and the
# fake `gh` for GitHub's side) with no forge reachable.

_SHA_B = "b" * 40
_AZ_T = "--org https://dev.azure.com/acme --detect false"


def need_90():
    assert FakeCLI is not None, "tests/fakecli.py is missing"
    for name in ("head_at_default", "repos_of", "tree_at"):
        assert hasattr(forge, name), "forge.%s is missing" % name


def _az_head_routes(branch="trunk", sha=_SHA_B, repo="api"):
    return {"repos show --repository %s --project Shop %s -o json" % (repo, _AZ_T):
            {"out": json.dumps({"defaultBranch": "refs/heads/" + branch})},
            "repos ref list --repository %s --project Shop --filter heads/%s %s -o json"
            % (repo, branch, _AZ_T):
            {"out": json.dumps([{"name": "refs/heads/" + branch, "objectId": sha}])}}


def test_c6_azure_head_is_the_commit_of_the_branch_az_names(tmp_path, monkeypatch):
    need_90()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", _az_head_routes()).add("gh", {})
    assert forge.head_at_default("acme/Shop/api", str(tmp_path)) == \
        {"sha": _SHA_B, "branch": "trunk"}
    calls = [" ".join(c) for c in fakes.calls("az")]
    assert calls == list(_az_head_routes()), calls
    assert fakes.calls("gh") == []


def test_c6_github_head_is_the_commit_of_the_branch_gh_names(tmp_path, monkeypatch):
    need_90()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {
        "api repos/acme/api": {"out": json.dumps({"default_branch": "trunk"})},
        "api repos/acme/api/commits/trunk --jq .sha": {"out": _SHA_B + "\n"}}).add("az", {})
    assert forge.head_at_default("acme/api", str(tmp_path)) == \
        {"sha": _SHA_B, "branch": "trunk"}
    assert [c[:2] for c in fakes.calls("gh")] == [
        ["api", "repos/acme/api"], ["api", "repos/acme/api/commits/trunk"]]


@pytest.mark.parametrize("slug,patch", [
    ("acme/Shop/api", {"repos show": {"err": "ERROR: TF400813: denied\n", "rc": 1}}),
    ("acme/Shop/api", {"repos show": {"out": "{not json"}}),
    ("acme/Shop/api", {"repos show": {"out": json.dumps({"name": "api"})}}),
    ("acme/Shop/api", {"repos ref list": {"out": json.dumps([])}}),
    ("acme/Shop/api", {"repos ref list": {"out": json.dumps(
        [{"name": "refs/heads/trunk", "objectId": "nope"}])}}),
    ("acme/api", {}), ("acme/-p/api", {}), ("acme/Shop/..", {}), ("a/b/c/d", {}),
], ids=["az-exits", "az-not-json", "no-default-branch", "no-ref", "bad-sha",
        "gh-no-route", "flag", "dotdot", "four-parts"])
def test_c6_a_head_the_forge_cannot_name_is_no_verdict_with_a_reason(
        tmp_path, monkeypatch, slug, patch):
    need_90()
    routes = _az_head_routes()
    for prefix, route in patch.items():
        for key in list(routes):
            if key.startswith(prefix):
                routes[key] = route
    FakeCLI(tmp_path, monkeypatch).add("az", routes).add("gh", {})
    why = []
    assert forge.head_at_default(slug, str(tmp_path), why=why) is forge.NO_VERDICT
    assert why and why[0], why


_AZ_LIST_REPOS = "repos list --project Shop %s -o json" % _AZ_T


def test_c6_azure_lists_every_repository_of_the_project(tmp_path, monkeypatch):
    need_90()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_LIST_REPOS: {"out": json.dumps(
        [{"name": "web"}, {"name": "api"}, {"name": "jobs"}])}}).add("gh", {})
    assert forge.repos_of("acme/Shop", str(tmp_path)) == ["api", "jobs", "web"]
    assert [" ".join(c) for c in fakes.calls("az")] == [_AZ_LIST_REPOS]
    assert fakes.calls("gh") == []


def test_c6_azure_leaves_a_disabled_repository_out_of_the_listing(tmp_path, monkeypatch):
    need_90()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_LIST_REPOS: {"out": json.dumps(
        [{"name": "web"}, {"name": "old", "isDisabled": True},
         {"name": "api", "isDisabled": False}])}}).add("gh", {})
    assert forge.repos_of("acme/Shop", str(tmp_path)) == ["api", "web"]


def test_c6_github_lists_an_org_and_falls_back_to_a_user(tmp_path, monkeypatch):
    need_90()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {
        "api orgs/solo/repos": {"err": "gh: Not Found (HTTP 404)\n", "rc": 1},
        "api users/solo/repos --paginate --jq .[].name": {"out": "b\na\n"}}).add("az", {})
    assert forge.repos_of("solo", str(tmp_path)) == ["a", "b"]
    assert [c[1] for c in fakes.calls("gh")] == ["orgs/solo/repos", "users/solo/repos"]
    assert fakes.calls("az") == []


@pytest.mark.parametrize("route", [
    {"err": "ERROR: TF400813: denied\n", "rc": 1}, {"out": "{not json"},
    {"out": json.dumps({"value": []})},
    {"out": json.dumps([{"name": "api"}, {"id": "nameless"}])},
    {"out": json.dumps([{"name": "api"}, "web"])},
    {"out": json.dumps([{"name": "api"}, {"name": ""}])},
], ids=["exits", "not-json", "not-a-list", "no-name", "not-a-dict", "empty-name"])
def test_c6_a_malformed_azure_listing_is_no_verdict_never_a_shorter_list(
        tmp_path, monkeypatch, route):
    need_90()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_LIST_REPOS: route})
    why = []
    assert forge.repos_of("acme/Shop", str(tmp_path), why=why) is forge.NO_VERDICT
    assert why and "acme/Shop" in why[0], why


@pytest.mark.parametrize("owner", ["acme/Shop/api", "", "-acme", "acme/-Shop", None])
def test_c6_an_owner_of_the_wrong_shape_asks_nothing(tmp_path, monkeypatch, owner):
    need_90()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {}).add("gh", {})
    assert forge.repos_of(owner, str(tmp_path)) is forge.NO_VERDICT
    assert fakes.calls("az") == [] and fakes.calls("gh") == []


def _zip(tmp_path, files, links=(), name="export.zip"):
    import zipfile
    p = tmp_path / name
    with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, body in files.items():
            zf.writestr(rel, body)
        for rel, target in links:
            info = zipfile.ZipInfo(rel)
            info.external_attr = 0o120777 << 16
            zf.writestr(info, target)
    return str(p)


_AZ_EXPORT = ("devops invoke --area git --resource items --route-parameters project=Shop "
              "repositoryId=api --query-parameters path=/ recursionLevel=full "
              "versionDescriptor.version=%s versionDescriptor.versionType=commit "
              "$format=zip download=true --accept-media-type application/zip --out-file"
              % _SHA_B)


def _tree(tmp_path, monkeypatch, archive, slug="acme/Shop/api"):
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_EXPORT: {"out_file": archive}})
    dest = tmp_path / "dest"
    dest.mkdir()
    why = []
    return forge.tree_at(slug, _SHA_B, str(dest), str(tmp_path), why=why), dest, why, fakes


def test_c6_azure_tree_is_the_zip_export_at_that_commit(tmp_path, monkeypatch):
    need_90()
    got, dest, why, fakes = _tree(tmp_path, monkeypatch, _zip(tmp_path, {
        "README.md": "# api\n", "src/app.py": "print(1)\n"}))
    assert got == os.path.realpath(str(dest)), why
    assert (dest / "src" / "app.py").read_text() == "print(1)\n"
    call = fakes.calls("az")[0]
    assert " ".join(call).startswith(_AZ_EXPORT), call
    assert call[call.index("--detect") + 1] == "false", call
    out_file = call[call.index("--out-file") + 1]
    assert not out_file.startswith(str(dest)), "the archive was written into its own tree"
    assert not os.path.exists(out_file), "the archive was left behind"


@pytest.mark.parametrize("member", ["../escaped.txt", "a/../../escaped.txt", "/tmp/escaped.txt"])
def test_c6_a_zip_member_that_escapes_fails_before_anything_is_written(
        tmp_path, monkeypatch, member):
    need_90()
    got, dest, why, _ = _tree(tmp_path, monkeypatch, _zip(tmp_path, {
        "README.md": "# api\n", member: "owned\n"}))
    assert got is forge.NO_VERDICT and why == [forge.ESCAPE], why
    assert os.listdir(dest) == [], "something was written before the refusal"
    assert not (tmp_path / "escaped.txt").exists()


def test_c6_a_zip_link_is_never_unpacked(tmp_path, monkeypatch):
    need_90()
    got, dest, why, _ = _tree(tmp_path, monkeypatch, _zip(
        tmp_path, {"README.md": "# api\n"}, links=[("passwd", "/etc/passwd")]))
    assert got == os.path.realpath(str(dest)), why
    assert sorted(os.listdir(dest)) == ["README.md"], os.listdir(dest)


def test_c6_a_zip_declaring_more_than_the_cap_is_refused_unread(tmp_path, monkeypatch):
    need_90()
    # Small on disk, large unpacked: a bomb is refused by what it declares.
    monkeypatch.setattr(forge, "MAX_TREE_BYTES", 1000)
    archive = _zip(tmp_path, {"big.txt": "x" * 50000})
    assert os.path.getsize(archive) < 1000
    got, dest, why, _ = _tree(tmp_path, monkeypatch, archive)
    assert got is forge.NO_VERDICT and "declares more than 1000" in why[0], why
    assert os.listdir(dest) == [], os.listdir(dest)


def test_c6_a_failing_zip_export_is_no_verdict(tmp_path, monkeypatch):
    need_90()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_EXPORT: {
        "err": "ERROR: TF401175: no such version\n", "rc": 1}})
    dest = tmp_path / "dest"
    dest.mkdir()
    why = []
    assert forge.tree_at("acme/Shop/api", _SHA_B, str(dest), why=why) is forge.NO_VERDICT
    assert "TF401175" in why[0], why


def _tar(tmp_path, entries):
    import io
    import tarfile
    p = tmp_path / "export.tar.gz"
    with tarfile.open(p, "w:gz") as tf:
        for name, body, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == "sym":
                info.type, info.linkname = tarfile.SYMTYPE, body
                tf.addfile(info)
            else:
                data = body.encode()
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
    return str(p)


def _gh_tree(tmp_path, monkeypatch, archive):
    FakeCLI(tmp_path, monkeypatch).add("gh", {})
    # The fake answers text; a tarball is bytes, so this `gh` writes the file.
    stub = tmp_path / "fakebin" / "gh"
    stub.write_text("#!%s\nimport sys\nif sys.argv[1:] == ['api', 'repos/acme/api/tarball/%s']:\n"
                    "    sys.stdout.buffer.write(open(%r, 'rb').read())\n"
                    "else:\n    sys.exit(1)\n" % (sys.executable, _SHA_B, archive))
    dest = tmp_path / "dest"
    dest.mkdir()
    why = []
    return forge.tree_at("acme/api", _SHA_B, str(dest), why=why), dest, why


def test_c6_github_tree_is_the_tarball_at_that_commit_under_its_top(tmp_path, monkeypatch):
    need_90()
    got, dest, why = _gh_tree(tmp_path, monkeypatch, _tar(tmp_path, [
        ("acme-api-bbb/README.md", "# api\n", "file"),
        ("acme-api-bbb/link", "/etc/passwd", "sym")]))
    assert got == os.path.join(os.path.realpath(str(dest)), "acme-api-bbb"), why
    assert sorted(os.listdir(got)) == ["README.md"], os.listdir(got)


def test_c6_github_tarball_goes_to_the_file_and_never_through_memory(tmp_path, monkeypatch):
    need_90()
    real, seen = forge.ask.gh, []

    def spy(cwd, *args, **kw):
        if "/tarball/" in " ".join(args):
            seen.append(kw)
        return real(cwd, *args, **kw)

    monkeypatch.setattr(forge.ask, "gh", spy)
    got, _dest, why = _gh_tree(tmp_path, monkeypatch, _tar(tmp_path, [
        ("acme-api-bbb/README.md", "# api\n", "file")]))
    assert got is not forge.NO_VERDICT, why
    assert len(seen) == 1, seen
    assert hasattr(seen[0].get("to"), "write"), seen[0]


def test_c6_an_empty_github_tarball_is_no_verdict(tmp_path, monkeypatch):
    need_90()
    empty = tmp_path / "empty.tar"
    empty.write_bytes(b"")
    got, _dest, why = _gh_tree(tmp_path, monkeypatch, str(empty))
    assert got is forge.NO_VERDICT and why and "tarball" in why[0], why


def test_c6_a_tar_member_that_escapes_fails_the_extraction(tmp_path, monkeypatch):
    need_90()
    got, dest, why = _gh_tree(tmp_path, monkeypatch, _tar(tmp_path, [
        ("acme-api-bbb/README.md", "# api\n", "file"),
        ("acme-api-bbb/../../escaped.txt", "owned\n", "file")]))
    assert got is forge.NO_VERDICT and why == [forge.ESCAPE], why
    assert os.listdir(dest) == [] and not (tmp_path / "escaped.txt").exists()


@pytest.mark.parametrize("slug,sha", [("acme/Shop/api", "main"), ("acme/-x/api", _SHA_B),
                                      ("acme", _SHA_B), ("acme/api", _SHA_B + "0")])
def test_c6_a_tree_of_the_wrong_shape_asks_nothing(tmp_path, monkeypatch, slug, sha):
    need_90()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {}).add("gh", {})
    assert forge.tree_at(slug, sha, str(tmp_path), why=[]) is forge.NO_VERDICT
    assert fakes.calls("az") == [] and fakes.calls("gh") == []


# One mutation of the #90 Azure paths each, named by its label (all on
# forge.py but for the two that live in the family scripts).
AZURE_90_PATHS = {
    "daw/scripts/forge.py": [
        "the default branch `az repos show` names", "`az repos list` without --detect false",
        "a `repos list` entry with no name", "the zip export at the branch",
        "a zip member that escapes", "a zip link", "the zip's declared-size cap"],
    "daw/scripts/family_impact.py": ["a file read the forge could not make"],
    "daw/scripts/family_catalog.py": ["the sweep's Azure listing"],
}


def test_c6_mutate_names_one_mutation_per_azure_path_of_90():
    mut = _load("mutate_forge_90", "scripts/mutate.py")
    for rel, paths in AZURE_90_PATHS.items():
        labels = [label for label, apply in mut.MUTATIONS
                  if getattr(apply, "probe", (None, None))[1] == rel
                  and label.startswith("Azure DevOps")]
        for path in paths:
            hits = [label for label in labels if path in label]
            assert len(hits) == 1, f"the Azure path {path!r} has {len(hits)} mutations: {hits}"


def test_c6_an_azure_project_named_with_a_space_is_asked(tmp_path, monkeypatch):
    # Azure DevOps names may hold spaces; az takes them as one argv element.
    need_90()
    routes = {k.replace("--project Shop", "--project My Shop"): v
              for k, v in _az_head_routes().items()}
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", routes)
    assert forge.head_at_default("acme/My Shop/api", str(tmp_path)) == \
        {"sha": _SHA_B, "branch": "trunk"}
    assert fakes.calls("az")[0][fakes.calls("az")[0].index("--project") + 1] == "My Shop"


def test_c6_github_lists_reads_and_exports_a_leading_dot_repository(tmp_path, monkeypatch):
    # `.github` is a GitHub repository name most organisations hold: a forge
    # that lists it must also be able to read it, never turn the sweep into
    # NO_VERDICT for a name it listed itself (review of #178).
    need_90()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {
        "api orgs/acme/repos --paginate --jq .[].name": {"out": ".github\napi\n"},
        "api repos/acme/.github": {"out": json.dumps({"default_branch": "main"})},
        "api repos/acme/.github/commits/main --jq .sha": {"out": _SHA_B + "\n"}}).add("az", {})
    assert forge.repos_of("acme", str(tmp_path)) == [".github", "api"]
    assert forge.head_at_default("acme/.github", str(tmp_path)) == \
        {"sha": _SHA_B, "branch": "main"}
    assert fakes.calls("az") == []


@pytest.mark.parametrize("names", ["api\n..\n", "api\n.\n", "api\n-x\n", "api\na/b\n"],
                         ids=["dotdot", "dot", "flag", "slash"])
def test_c6_a_github_listing_with_a_name_it_cannot_hold_is_no_verdict(
        tmp_path, monkeypatch, names):
    need_90()
    FakeCLI(tmp_path, monkeypatch).add("gh", {
        "api orgs/acme/repos --paginate --jq .[].name": {"out": names}}).add("az", {})
    why = []
    assert forge.repos_of("acme", str(tmp_path), why=why) is forge.NO_VERDICT
    assert why, why


@pytest.mark.parametrize("slug", ["acme/..", "acme/.", ".x/api", "acme/-x"])
def test_c6_a_github_slug_that_is_no_repository_asks_nothing(tmp_path, monkeypatch, slug):
    need_90()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {}).add("az", {})
    assert forge.head_at_default(slug, str(tmp_path), why=[]) is forge.NO_VERDICT
    assert forge.tree_at(slug, _SHA_B, str(tmp_path), why=[]) is forge.NO_VERDICT
    assert fakes.calls("gh") == [] and fakes.calls("az") == []


# ── what a repository is, and the family map it holds (#294) ─────────────────
#
# The map names private repositories: an answer that does not say whether its
# repository is public is NO_VERDICT, and never "private".

_GONE = {"err": "gh: Not Found (HTTP 404)\n", "rc": 1}
_AZ_FACTS = ("devops invoke --area git --resource repositories --route-parameters project=Shop "
             "repositoryId=families --query-parameters includeParent=true "
             "--org https://dev.azure.com/acme --detect false -o json")
_AZ_MAP_AT = ("devops invoke --area git --resource items --route-parameters project=Shop "
              "repositoryId=families --query-parameters path=/families.yml "
              "versionDescriptor.version=%s versionDescriptor.versionType=%s "
              "includeContent=true --org https://dev.azure.com/acme --detect false -o json")
_MAP = "version: 1\nfamilies:\n  shop:\n    repos: [api, web]\n"


def need_294():
    for name in ("repo_facts", "map_file"):
        assert hasattr(forge, name), "forge.%s is missing" % name


def _gh_repo(**says):
    return {"out": json.dumps(dict({"default_branch": "main", "fork": False}, **says))}


@pytest.mark.parametrize("says, want", [
    (dict(visibility="public", private=False), (True, False, None)),
    (dict(visibility="private", private=True), (False, False, None)),
    (dict(visibility="internal", private=True), (False, False, None)),
    (dict(private=False), (True, False, None)), (dict(private=True), (False, False, None)),
    (dict(private=True, fork=True, parent={"full_name": "up/api"}), (False, True, "up/api")),
    (dict(private=True, fork=True), (False, True, None))])
def test_repo_facts_on_github(tmp_path, monkeypatch, says, want):
    need_294()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {"api repos/acme/api": _gh_repo(**says)})
    fakes.add("az", {})
    assert forge.repo_facts("acme/api", str(tmp_path)) == dict(zip(("public", "fork", "parent"), want))
    assert fakes.calls("gh") == [["api", "repos/acme/api"]] and fakes.calls("az") == []


@pytest.mark.parametrize("answer", [
    _gh_repo(), _gh_repo(visibility="secret", private=True), _gh_repo(visibility=["public"]),
    _gh_repo(visibility="public", private=True), _gh_repo(visibility="private", private=False),
    _gh_repo(private=True, fork=None), _gh_repo(private=True, fork=True, parent={"full_name": "-x/a"}),
    {"out": "[]"}, {"out": "no"}, {"err": "gh: boom (HTTP 500)\n", "rc": 1}, {"sleep": 3}])
def test_repo_facts_a_github_that_does_not_say_is_no_verdict(tmp_path, monkeypatch, answer):
    need_294()
    FakeCLI(tmp_path, monkeypatch).add("gh", {"api repos/acme/api": answer})
    monkeypatch.setattr(forge, "TIMEOUT", 1)
    why = []
    assert forge.repo_facts("acme/api", str(tmp_path), why=why) is forge.NO_VERDICT
    assert len(why) == 1 and why[0], why


def _az_repo(visibility="private", **says):
    return {"out": json.dumps(dict({"name": "families", "project": {"name": "Shop",
                                                                  "visibility": visibility}}, **says))}


@pytest.mark.parametrize("answer, want", [
    (_az_repo(), (False, False, None)), (_az_repo("public", isFork=False), (True, False, None)),
    (_az_repo(isFork=True, parentRepository={"name": "up", "project": {"name": "My Base"}}),
     (False, True, "acme/My Base/up")), (_az_repo(isFork=True), (False, True, None))])
def test_repo_facts_on_azure(tmp_path, monkeypatch, answer, want):
    need_294()
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_FACTS: answer}).add("gh", {})
    assert forge.repo_facts("acme/Shop/families", str(tmp_path)) == \
        dict(zip(("public", "fork", "parent"), want))
    assert [" ".join(c) for c in fakes.calls("az")] == [_AZ_FACTS] and fakes.calls("gh") == []


@pytest.mark.parametrize("answer", [
    _az_repo("organization"), _az_repo(None), {"out": '{"project": "Shop"}'}, {"out": "no"}, {"out": "[]"},
    _az_repo(isFork="yes"), _az_repo(isFork=True, parentRepository={"name": "up"}),
    {"err": "ERROR: TF400813: not authorized\n", "rc": 1}])
def test_repo_facts_an_azure_that_does_not_say_is_no_verdict(tmp_path, monkeypatch, answer):
    need_294()
    FakeCLI(tmp_path, monkeypatch).add("az", {_AZ_FACTS: answer})
    why = []
    assert forge.repo_facts("acme/Shop/families", str(tmp_path), why=why) is forge.NO_VERDICT
    assert len(why) == 1 and why[0], why


@pytest.mark.parametrize("slug, cli, err", [
    ("acme/api", "gh", _GONE["err"]),
    ("acme/Shop/families", "az", "ERROR: TF401019: The Git repository does not exist\n"),
    ("acme/Shop/families", "az", "ERROR: TF200016: The following project does not exist: Shop\n")])
def test_a_repository_that_is_not_there_is_none_and_no_map(tmp_path, monkeypatch, slug, cli, err):
    need_294()
    FakeCLI(tmp_path, monkeypatch).add(cli, {"api": {"err": err, "rc": 1},
                                             "devops invoke": {"err": err, "rc": 1}})
    why = []
    assert forge.repo_facts(slug, str(tmp_path), why=why) is None and why == []
    assert forge.map_file(slug, cwd=str(tmp_path), why=why) == \
        {"status": "no-repo", "text": None, "sha": None, "public": None}


def _gh_map(answer, sha="b" * 40, **more):
    return dict({"api repos/acme/families": _gh_repo(private=True),
                 "api repos/acme/families/commits/main --jq .sha": {"out": "b" * 40 + "\n"},
                 "api repos/acme/families/commits/%s --jq .sha" % sha: {"out": sha + "\n"},
                 "api repos/acme/families/contents/families.yml?ref=" + sha: answer}, **more)


def _gh_text(text):
    import base64
    return {"out": json.dumps({"type": "file", "encoding": "base64",
                               "content": base64.b64encode(text.encode()).decode()})}


def test_map_file_reads_github_at_the_head_or_at_a_commit(tmp_path, monkeypatch):
    need_294()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", _gh_map(_gh_text(_MAP)))
    found = {"status": "found", "text": _MAP, "sha": "b" * 40, "public": False}
    assert forge.map_file("acme/families", cwd=str(tmp_path)) == found
    fakes.add("gh", _gh_map(_gh_text(_MAP), _SHA_A, **{
        "api repos/acme/families": _gh_repo(private=False)}))
    assert forge.map_file("acme/families", _SHA_A, str(tmp_path)) == \
        dict(found, sha=_SHA_A, public=True)
    fakes.add("gh", _gh_map(_GONE))
    assert forge.map_file("acme/families", cwd=str(tmp_path)) == \
        dict(found, status="no-file", text=None)


def test_map_file_reads_azure_at_the_head_or_at_a_commit(tmp_path, monkeypatch):
    need_294()
    item = {"out": json.dumps({"content": _MAP, "commitId": _SHA_A})}
    fakes = FakeCLI(tmp_path, monkeypatch).add("az", {
        _AZ_FACTS: _az_repo(), _AZ_MAP_AT % ("main", "branch"): item, _AZ_MAP_AT % (_SHA_A, "commit"): item,
        "repos show": {"out": json.dumps({"defaultBranch": "refs/heads/main"})}})
    found = {"status": "found", "text": _MAP, "sha": _SHA_A, "public": False}
    assert forge.map_file("acme/Shop/families", cwd=str(tmp_path)) == found
    assert forge.map_file("acme/Shop/families", _SHA_A, str(tmp_path)) == found
    gone = {"err": "ERROR: TF401174: The item could not be found\n", "rc": 1}
    fakes.add("az", {_AZ_FACTS: _az_repo(), _AZ_MAP_AT % (_SHA_A, "commit"): gone})
    assert forge.map_file("acme/Shop/families", _SHA_A, str(tmp_path)) == \
        dict(found, status="no-file", text=None)


@pytest.mark.parametrize("answer, more, sha, said", [
    (_gh_text("x" * (64 * 1024 + 1)), {}, None, "64 KiB"),
    ({"err": "gh: boom (HTTP 500)\n", "rc": 1}, {}, None, "did not give"),
    (_gh_text(_MAP), {"api repos/acme/families": _gh_repo()}, None, "whether it is public"),
    (_gh_text(_MAP), {"api repos/acme/families/commits/%s --jq .sha" % _SHA_A: _GONE}, _SHA_A,
     "no commit")])
def test_map_file_that_nobody_gives_is_no_verdict_with_its_reason(tmp_path, monkeypatch, answer, more,
                                                                  sha, said):
    need_294()
    FakeCLI(tmp_path, monkeypatch).add("gh", _gh_map(answer, **more))
    why = []
    assert forge.map_file("acme/families", sha, str(tmp_path), why=why) is forge.NO_VERDICT
    assert len(why) == 1 and said in why[0], why


@pytest.mark.parametrize("slug, sha", [
    ("acme", None), ("-x/api", None), ("a/b/c/d", None), ("acme/-p/ws", None), (None, None),
    ("acme/families", "main"), ("acme/families", "a" * 40 + "\n")])
def test_a_map_or_a_commit_of_the_wrong_shape_asks_nothing(tmp_path, monkeypatch, slug, sha):
    need_294()
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {}).add("az", {})
    why = []
    assert forge.map_file(slug, sha, str(tmp_path), why=why) is forge.NO_VERDICT and why
    assert fakes.calls("gh") == [] and fakes.calls("az") == []


def test_the_two_questions_run_in_the_environment_they_are_given(tmp_path, monkeypatch):
    need_294()
    FakeCLI(tmp_path, monkeypatch).add("gh", _gh_map(_gh_text(_MAP)))
    nowhere = dict(os.environ, PATH=str(tmp_path / "empty"))
    why = []
    for asked in (forge.repo_facts, forge.map_file):
        assert asked("acme/families", cwd=str(tmp_path), env=nowhere, why=why) is forge.NO_VERDICT
    assert len(why) == 2 and all("not installed" in one for one in why), why
