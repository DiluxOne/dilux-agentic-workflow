"""`/daw-init` asks whether the repository works alone or in a family (#100).

`daw_init.py --family family --workspace <slug>` records the workspace in the
`## Repo family` section of AGENTS.md and prints how to protect the
workspace's `.daw/config.yml`: a CODEOWNERS line on GitHub, the steps of a
required-reviewer branch policy on Azure DevOps. It prints the proposal and
changes nothing on either forge: the fake `gh` and `az` record no call.
"""
import os
import subprocess
import sys

import pytest

try:
    from fakecli import FakeCLI
except ImportError:            # before #100: no fakes, and each test says so
    FakeCLI = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
INIT = os.path.join(SCRIPTS, "daw_init.py")
sys.path.insert(0, SCRIPTS)

try:
    import daw_workspace  # noqa: E402
except ImportError:
    daw_workspace = None


def need():
    assert FakeCLI is not None, "tests/fakecli.py is missing"
    assert daw_workspace is not None, "daw/scripts/daw_workspace.py is missing"


@pytest.fixture()
def fakes(tmp_path, monkeypatch):
    return FakeCLI(tmp_path, monkeypatch).add("gh", {}).add("az", {}) if FakeCLI else None


def init(repo, *args):
    return subprocess.run([sys.executable, INIT, "--repo", str(repo), *args],
                          capture_output=True, text=True)


def member(tmp_path):
    d = tmp_path / "alpha"
    d.mkdir()
    (d / "AGENTS.md").write_text("# alpha\n\nWhat this repository is.\n")
    return d


def test_c8_a_github_workspace_gets_the_codeowners_line(tmp_path, fakes):
    need()
    alpha = member(tmp_path)
    r = init(alpha, "--family", "family", "--workspace", "acme/ws", "--owners", "@acme/leads")
    assert r.returncode == 0, r.stderr
    assert "/.daw/config.yml @acme/leads" in r.stdout
    assert "CODEOWNERS" in r.stdout
    assert "az repos policy" not in r.stdout
    agents = (alpha / "AGENTS.md").read_text()
    assert agents.startswith("# alpha\n\nWhat this repository is.\n")
    assert daw_workspace.declared(agents) == {"provider": "github", "slug": "acme/ws"}
    assert fakes.calls("gh") == [] and fakes.calls("az") == []


def test_c8_an_azure_workspace_gets_the_branch_policy_steps(tmp_path, fakes):
    need()
    alpha = member(tmp_path)
    r = init(alpha, "--family", "family", "--workspace", "acme/Shop/ws")
    assert r.returncode == 0, r.stderr
    assert "Required reviewers" in r.stdout
    assert "/.daw/config.yml" in r.stdout
    assert "az repos policy required-reviewer create" in r.stdout
    assert "--path-filter /.daw/config.yml" in r.stdout
    assert "--repository-id" in r.stdout and "--project Shop" in r.stdout
    assert "CODEOWNERS" not in r.stdout
    assert daw_workspace.declared((alpha / "AGENTS.md").read_text())["slug"] == "acme/Shop/ws"
    assert fakes.calls("gh") == [] and fakes.calls("az") == []


def test_c8_the_owners_are_a_placeholder_when_not_given(tmp_path, fakes):
    need()
    r = init(member(tmp_path), "--family", "family", "--workspace", "acme/ws")
    assert r.returncode == 0, r.stderr
    assert "/.daw/config.yml <owners>" in r.stdout


def test_c8_an_existing_family_section_is_kept_unless_forced(tmp_path, fakes):
    need()
    alpha = member(tmp_path)
    assert init(alpha, "--family", "family", "--workspace", "acme/ws").returncode == 0
    r = init(alpha, "--family", "family", "--workspace", "other/ws")
    assert r.returncode == 1 and "--force" in r.stderr
    assert daw_workspace.declared((alpha / "AGENTS.md").read_text())["slug"] == "acme/ws"
    r = init(alpha, "--family", "family", "--workspace", "other/ws", "--force")
    assert r.returncode == 0, r.stderr
    text = (alpha / "AGENTS.md").read_text()
    assert daw_workspace.declared(text)["slug"] == "other/ws"
    assert text.count("## Repo family") == 1


@pytest.mark.parametrize("args", [
    ["--family", "family"],
    ["--family", "family", "--workspace", "ws"],
    ["--family", "family", "--workspace", "acme/ws", "--owners", "a;rm"],
])
def test_c8_a_family_without_a_valid_workspace_is_refused(tmp_path, fakes, args):
    need()
    alpha = member(tmp_path)
    r = init(alpha, *args)
    assert r.returncode == 1, r.stdout
    assert (alpha / "AGENTS.md").read_text() == "# alpha\n\nWhat this repository is.\n"


def test_c8_alone_records_nothing_and_proposes_nothing(tmp_path, fakes):
    need()
    alpha = member(tmp_path)
    r = init(alpha, "--family", "alone")
    assert r.returncode == 0, r.stderr
    assert "organization level" in r.stdout
    assert (alpha / "AGENTS.md").read_text() == "# alpha\n\nWhat this repository is.\n"
    assert fakes.calls("gh") == [] and fakes.calls("az") == []
