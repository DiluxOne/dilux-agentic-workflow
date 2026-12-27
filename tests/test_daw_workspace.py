"""One way to find the workspace (#100): `daw/scripts/daw_workspace.py`.

`find` reads the `## Repo family` section of the committed AGENTS.md and says
the workspace (in the forge's own form), that the repository has no family
(standalone, or the workspace itself), or that the section is invalid (not a
slug, or two families). The family scripts use the same parser. The catalog
and the legacy index refuse an Azure DevOps workspace, naming #90, instead of
reaching `gh`; the impact read asks the forge layer, on either forge (#90).
"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
sys.path.insert(0, SCRIPTS)

try:
    import daw_workspace  # noqa: E402
except ImportError:
    daw_workspace = None


def need():
    assert daw_workspace is not None, "daw/scripts/daw_workspace.py is missing"

FAMILY = "## Repo family\n\n| Field | Value |\n|---|---|\n| Family | fam |\n| Workspace | %s |\n"


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


def _repo(tmp_path, agents, remote="https://github.com/acme/alpha.git", commit=True):
    d = tmp_path / "alpha"
    d.mkdir()
    (d / "AGENTS.md").write_text(agents)
    _git(d, "init", "-q", "-b", "main", ".")
    _git(d, "remote", "add", "origin", remote)
    if commit:
        _git(d, "add", "-A")
        _git(d, "commit", "-q", "-m", "init")
    return d


@pytest.mark.parametrize("value,expected", [
    ("acme/ws", {"provider": "github", "slug": "acme/ws"}),
    ("acme/ws (the map)", {"provider": "github", "slug": "acme/ws"}),
    ("`acme/ws`", {"provider": "github", "slug": "acme/ws"}),
    ("acme/Shop/ws", {"provider": "azure", "slug": "acme/Shop/ws"}),
])
def test_find_names_the_workspace_in_the_forges_form(tmp_path, value, expected):
    need()
    assert daw_workspace.find(str(_repo(tmp_path, FAMILY % value))) == expected


def test_a_repository_without_a_family_has_none(tmp_path):
    need()
    assert daw_workspace.find(str(_repo(tmp_path, "# alpha\n"))) == daw_workspace.NO_FAMILY


def test_the_workspace_itself_has_no_family_above_it(tmp_path):
    need()
    root = _repo(tmp_path, FAMILY % "acme/alpha")
    assert daw_workspace.find(str(root)) == daw_workspace.NO_FAMILY


@pytest.mark.parametrize("name", ["daw-family.md", "familia.md"])
def test_a_repository_holding_the_map_is_the_workspace(tmp_path, name):
    need()
    root = _repo(tmp_path, FAMILY % "acme/ws")
    (root / name).write_text("# map\n")
    _git(root, "add", name)
    _git(root, "commit", "-q", "-m", "map")
    assert daw_workspace.find(str(root)) == daw_workspace.NO_FAMILY


@pytest.mark.parametrize("name", ["daw-family.md", "familia.md"])
def test_an_untracked_map_does_not_make_a_member_the_workspace(tmp_path, name):
    need()
    root = _repo(tmp_path, FAMILY % "acme/ws")
    (root / name).write_text("# planted\n")
    assert daw_workspace.find(str(root)) == {"provider": "github", "slug": "acme/ws"}


def test_with_no_commit_a_map_in_the_working_tree_makes_the_workspace(tmp_path):
    need()
    root = _repo(tmp_path, FAMILY % "acme/ws", commit=False)
    (root / "familia.md").write_text("# map\n")
    assert daw_workspace.find(str(root)) == daw_workspace.NO_FAMILY


def test_an_uncommitted_workspace_row_does_not_choose_the_workspace(tmp_path):
    need()
    root = _repo(tmp_path, "# alpha\n")
    (root / "AGENTS.md").write_text(FAMILY % "evil/ws")
    assert daw_workspace.find(str(root)) == daw_workspace.NO_FAMILY


def test_with_no_commit_the_working_tree_is_read(tmp_path):
    need()
    root = _repo(tmp_path, FAMILY % "acme/ws", commit=False)
    assert daw_workspace.find(str(root))["slug"] == "acme/ws"


@pytest.mark.parametrize("agents,words", [
    (FAMILY % "ws", "is not a slug"),
    (FAMILY % "a/b/c/d", "is not a slug"),
    (FAMILY % "-x/ws", "is not a slug"),
    (FAMILY % "acme/ws, other/ws", "two families"),
    ((FAMILY % "acme/ws") + "| Workspace | other/ws |\n", "two families"),
    ((FAMILY % "acme/ws") + "\n" + (FAMILY % "other/ws"), "two families"),
])
def test_an_invalid_section_is_refused(tmp_path, agents, words):
    need()
    with pytest.raises(daw_workspace.Invalid) as exc:
        daw_workspace.find(str(_repo(tmp_path, agents)))
    assert words in str(exc.value)


def test_the_catalog_and_the_index_refuse_an_azure_workspace_naming_90(tmp_path):
    need()
    root = _repo(tmp_path, FAMILY % "acme/Shop/ws")
    for script, args in (("family_catalog.py", ["--root", str(root)]),):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args],
                           capture_output=True, text=True, cwd=str(root))
        assert r.returncode == 2, script + r.stderr
        assert "Azure DevOps" in r.stderr and "#90" in r.stderr, script + r.stderr
    sys.path.insert(0, SCRIPTS)
    import family_index_pr
    assert family_index_pr._ws_slug(str(root)) is None
    root2 = tmp_path / "beta"
    root2.mkdir()
    (root2 / "AGENTS.md").write_text(FAMILY % "acme/ws")
    assert family_index_pr._ws_slug(str(root2)) == "acme/ws"


def test_family_impact_no_longer_refuses_an_azure_workspace(tmp_path, monkeypatch):
    # #90: the impact read goes through the forge layer, which asks az. With
    # no az that answers, the workspace is unreachable, never refused.
    need()
    sys.path.insert(0, os.path.join(ROOT, "tests"))
    from fakecli import FakeCLI
    FakeCLI(tmp_path, monkeypatch).git().add("gh", {}).add("az", {})
    root = _repo(tmp_path, FAMILY % "acme/Shop/ws")
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "family_impact.py"),
                        "--ticket", "T-1", "--root", str(root)],
                       capture_output=True, text=True, cwd=str(root))
    assert r.returncode == 2, r.stderr
    assert "#90" not in r.stderr and "acme/Shop/ws" in r.stderr, r.stderr
    assert "cannot reach the workspace" in r.stderr, r.stderr
