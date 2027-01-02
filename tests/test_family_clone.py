"""#293: a clone is used only when it is the repository that was declared.

A family is declared by slug and its clones are looked for by name, so a clone
of another organisation's repository of the same name used to pass for it. Here
a repository declares `other/a-ws` with a clone of `acme/a-ws` beside it, and
every command that reads such a clone refuses it, naming both and the `git
remote set-url` that fixes it, before it fetches, reads or pushes.

No network and no forge: the clones are `family_kit.clone`'s, `gh` is
`fakecli.py`'s. What is new is asked for with an assertion, never at import.
"""
import base64
import json
import os
import re
import shlex
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "daw", "scripts")
for folder in (SCRIPTS, HERE):
    sys.path.insert(0, folder)
import family_kit as kit  # noqa: E402
from fakecli import FakeCLI  # noqa: E402

FAMILY = ("# a\n\n## Repo family\n\n| Field | Value |\n|---|---|\n| Family | fam |\n"
          "| Workspace | %s |\n| Provides | api |\n")
MAP = ("# fam\n\n| Repo | Provides | Consumed by | Consumes |\n|---|---|---|---|\n"
       "| alpha | api | beta | none |\n| beta | ui | none | alpha |\n")
CONFIG = "version: 2\ntickets:\n  id-source: %s\n"
SHA = "a" * 40
DOWN = {"api": {"err": "gh: could not resolve host api.github.com\n", "rc": 1}}


def family():
    assert os.path.isfile(os.path.join(SCRIPTS, "daw_family.py")), "daw_family.py is not there"
    import daw_family
    return daw_family


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    top = tmp_path / "home"
    top.mkdir()
    (top / ".gitconfig").write_text("[user]\n\tname = Tess T\n\temail = tess@example.test\n"
                                    "[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(top))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(top / ".gitconfig"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    """The forge does not answer, unless a test says what it does."""
    return FakeCLI(tmp_path, monkeypatch).add("gh", DOWN)


def member(tmp_path, workspace="other/a-ws", slug="other/alpha", **files):
    return kit.clone(tmp_path, slug, dict({"AGENTS.md": FAMILY % workspace}, **files))


def run(name, *args, cwd):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, name), *map(str, args)],
                          capture_output=True, text=True, cwd=str(cwd))


def refs(tmp_path):
    """Every ref of every repository behind a clone: what a push would move."""
    return {str(path): kit.git(path, "for-each-ref", "--format=%(refname) %(objectname)")
            for path in sorted((tmp_path / "origins").glob("*/*.git"))}


def refused(said, path, origin="https://github.com/acme/a-ws.git", slug="other/a-ws"):
    """It names the clone, its origin, what was declared, and the way out."""
    said = " ".join(said.split())
    assert str(path) in said and origin in said and slug in said, said
    assert ("git -C %s remote set-url origin https://github.com/%s.git"
            % (shlex.quote(str(path)), slug)) in said, said
    return True


def raised(error, step, *args):
    """What `step` was refused with: asked with an assertion, as the rest."""
    try:
        got = step(*args)
    except error as why:
        return why
    raise AssertionError("%s went on with %r" % (step.__name__, got))


# ── C4: `daw new`, with a clone of another organisation's repository ─────────

def forge_config(slug, text):
    """The routes of a `gh` that serves `text` as the config of `slug`."""
    content = base64.b64encode(text.encode()).decode()
    return {"api repos/%s" % slug: {"out": json.dumps({"default_branch": "main"})},
            "api repos/%s/commits/main --jq .sha" % slug: {"out": SHA + "\n"},
            "api repos/%s/contents/.daw/config.yml?ref=%s" % (slug, SHA): {"out": json.dumps(
                {"type": "file", "encoding": "base64", "content": content})}}


@pytest.mark.parametrize("source", ("counter", "issue"))
@pytest.mark.parametrize("config", ("forge", "clone"))
def test_c4_daw_new_refuses_the_clone_of_another_organisation(tmp_path, cli, config, source):
    wrong = kit.clone(tmp_path, "acme/a-ws", {".daw/config.yml": CONFIG % source})
    repo = member(tmp_path)
    routes = forge_config("other/a-ws", CONFIG % source) if config == "forge" else DOWN
    cli.add("gh", dict(routes, **{
        "issue create": {"out": "https://github.com/acme/a-ws/issues/7\n"}}))
    before, here = refs(tmp_path), kit.git(wrong, "for-each-ref")
    assert len(before) == 2

    r = run("daw.py", "new", "--type", "FEAT", "--title", "x", cwd=repo)

    assert r.returncode == 2, "it was not refused: " + r.stdout + r.stderr
    assert refused(r.stderr, wrong)
    assert "FEAT-" not in r.stdout
    assert refs(tmp_path) == before, "something was pushed"
    assert kit.git(wrong, "for-each-ref") == here, "the clone was fetched"
    assert not any(c[:1] == ["issue"] for c in cli.calls("gh")), "an issue was opened"


def test_c4_daw_new_by_the_number_of_an_issue_is_refused_too(tmp_path, cli):
    wrong, repo = kit.clone(tmp_path, "acme/a-ws"), member(tmp_path)
    before = refs(tmp_path)
    r = run("daw.py", "new", "--title", "x", "--type", "FEAT", "--issue", "7", cwd=repo)
    assert r.returncode == 2 and refused(r.stderr, wrong)
    assert refs(tmp_path) == before and cli.calls("gh") == []


def test_c4_the_declared_clone_takes_the_record(tmp_path, cli):
    kit.clone(tmp_path, "other/a-ws", {".daw/config.yml": CONFIG % "counter"})
    r = run("daw.py", "new", "--type", "FEAT", "--title", "x", cwd=member(tmp_path))
    assert r.returncode == 0, r.stderr
    assert "daw/tickets/FEAT-001.md" in kit.git(
        kit.bare(tmp_path, "other/a-ws"), "ls-tree", "-r", "--name-only", "daw/tickets")


# ── `family_kit.clone`, the contract ─────────────────────────────────────────

def test_the_kits_clone_is_written_as_github_and_reached_with_no_network(tmp_path):
    root = kit.clone(tmp_path, "acme/ws", {"docs/a.md": "one\n"})
    origin = kit.bare(tmp_path, "acme/ws")
    assert root == tmp_path / "ws" and origin.is_dir()
    assert kit.git(root, "config", "--get-all", "remote.origin.url") == \
        "https://github.com/acme/ws.git"
    assert kit.git(root, "remote", "get-url", "origin") == str(origin)
    assert kit.git(origin, "show", "main:docs/a.md") == "one"
    kit.git(root, "commit", "-q", "--allow-empty", "-m", "two")
    kit.git(root, "push", "-q", "origin", "main")
    head = kit.git(root, "rev-parse", "HEAD")
    assert kit.git(origin, "rev-parse", "main") == head
    kit.git(root, "update-ref", "-d", "refs/remotes/origin/main")
    kit.git(root, "fetch", "-q", "origin")
    assert kit.git(root, "rev-parse", "origin/main") == head


# ── `daw_family.clone_of`, the contract ──────────────────────────────────────

def beside(tmp_path, origin, name="ws", *config):
    """(a repository, the clone beside it whose origin is written `origin`)."""
    root, clone = tmp_path / "repo", tmp_path / name
    root.mkdir()
    kit.git(tmp_path, "init", "-q", str(clone))
    if origin is not None:
        kit.git(clone, "remote", "add", "origin", origin)
    for key, value in config:
        kit.git(clone, "config", key, value)
    return str(root), str(clone)


def test_no_folder_is_no_clone(tmp_path):
    assert family().clone_of(str(tmp_path / "repo"), "acme/ws") is None


@pytest.mark.parametrize("origin", (
    "https://github.com/acme/ws.git",
    "https://github.com/acme/ws",
    "https://github.com/acme/ws/",
    "https://GitHub.com/ACME/Ws.git",
    "https://tess:s3cret@github.com/acme/ws.git",
    "git@github.com:acme/ws.git",
    "ssh://git@github.com:22/acme/ws.git",
    "git@github-work:acme/ws.git",                  # an alias of ~/.ssh/config
    "https://ghe.example.test/acme/ws.git",         # GitHub Enterprise
    "https://proxy.example.test/github.com/acme/ws.git",
))
def test_the_declared_repository_is_known_however_it_is_written(tmp_path, origin):
    root, clone = beside(tmp_path, origin)
    assert family().clone_of(root, "acme/ws") == clone


@pytest.mark.parametrize("origin", (
    "https://dev.azure.com/acme/My%20Shop/_git/ws",
    "https://tess@dev.azure.com/acme/My%20Shop/_git/ws",
    "git@ssh.dev.azure.com:v3/acme/My%20Shop/ws",
    "https://acme.visualstudio.com/DefaultCollection/My%20Shop/_git/ws",
    "https://proxy.example.test/acme/My%20Shop/_git/ws",
    "git@azure-work:v3/acme/My%20Shop/ws",
    "https://proxy.example.test/acme/My%20Shop/ws",
))
def test_an_azure_devops_repository_is_known_by_its_three_parts(tmp_path, origin):
    root, clone = beside(tmp_path, origin)
    df = family()
    assert df.clone_of(root, "acme/my shop/ws") == clone
    for other in ("acme/other/ws", "other/my shop/ws"):
        with pytest.raises(df.Refused) as why:
            df.clone_of(root, other)
        assert "set-url origin https://dev.azure.com/%s/_git/ws`" % "/".join(
            other.replace(" ", "%20").split("/")[:2]) in str(why.value)


@pytest.mark.parametrize("origin", (
    "https://github.com/other/ws.git",              # another owner
    "git@github.com:other/ws.git",
    "https://github.com/acme/ws-old.git",           # another name, in a folder of this one
    "https://github.com/x/acme/ws.git",             # no repository of GitHub's
    "https://dev.azure.com/acme/ws",                # nor of Azure DevOps
    "https://x.visualstudio.com/acme/ws",
    "git@ssh.dev.azure.com:acme/ws",
    "https://ghe.example.test/other/ws.git",
    "git@github-work:other/ws.git",
    "https://ghe.example.test/ws.git",              # it says nobody's
    "/srv/git/acme/ws.git",                         # a folder is nobody's
    "file:///srv/git/acme/ws.git",
    "../acme/ws.git",
    "C:/work/acme/ws.git",
))
def test_another_repository_is_refused_naming_both_and_the_fix(tmp_path, origin):
    root, clone = beside(tmp_path, origin)
    df = family()
    with pytest.raises(df.Refused) as why:
        df.clone_of(root, "acme/ws")
    assert refused(str(why.value), clone, origin, "acme/ws")
    assert "clone acme/ws at %s" % clone in str(why.value)
    assert "\n" not in str(why.value)


def test_insteadof_counts_in_both_directions(tmp_path):
    df, url = family(), "https://github.com/acme/ws.git"
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir(), (tmp_path / "c").mkdir()
    # Written as the repository, and reached somewhere else.
    root, clone = beside(tmp_path / "a", url, "ws", ("url./srv/mirror.git.insteadOf", url))
    assert df.clone_of(root, "acme/ws") == clone
    # Written with a prefix of the person's own, which git turns into the repository.
    root, clone = beside(tmp_path / "b", "ours:ws.git", "ws",
                         ("url.https://github.com/acme/.insteadOf", "ours:"))
    assert df.clone_of(root, "acme/ws") == clone
    # Neither of the two is it: both are named.
    root, clone = beside(tmp_path / "c", "gh:x/ws.git", "ws",
                         ("url.https://github.com/other/.insteadOf", "gh:x/"))
    with pytest.raises(df.Refused, match="gh:x/ws.git") as why:
        df.clone_of(root, "acme/ws")
    assert "https://github.com/other/ws.git for git" in str(why.value)


def test_only_the_first_url_of_an_origin_is_read(tmp_path):
    """A second one is pushed to and never fetched from: it vouches for nothing."""
    root, clone = beside(tmp_path, "https://github.com/other/ws.git")
    kit.git(clone, "remote", "set-url", "--add", "origin", "https://github.com/acme/ws.git")
    df = family()
    with pytest.raises(df.Refused):
        df.clone_of(root, "acme/ws")
    assert df.clone_of(root, "other/ws") == clone


def test_a_credential_in_the_origin_is_never_shown(tmp_path):
    root, _ = beside(tmp_path, "https://tess:s3cret@github.com/other/ws.git")
    df = family()
    with pytest.raises(df.Refused) as why:
        df.clone_of(root, "acme/ws")
    assert "s3cret" not in str(why.value) and "tess" not in str(why.value)
    assert "https://github.com/other/ws.git" in str(why.value)


def test_a_clone_with_no_origin_is_refused_and_told_how_to_name_it(tmp_path):
    root, clone = beside(tmp_path, None)
    df = family()
    with pytest.raises(df.Refused) as why:
        df.clone_of(root, "acme/ws")
    assert "no remote `origin`" in str(why.value)
    fix = re.search(r"`(git -C [^`]+)`", str(why.value)).group(1)
    subprocess.run(shlex.split(fix), check=True)
    assert df.clone_of(root, "acme/ws") == clone


def test_the_command_it_names_fixes_it_whatever_the_folder_is_called(tmp_path):
    top = tmp_path / "my 100%s work"
    top.mkdir()
    root, clone = beside(top, "https://github.com/other/ws.git")
    df = family()
    with pytest.raises(df.Refused) as why:
        df.clone_of(root, "acme/ws")
    fix = re.search(r"`(git -C [^`]+)`", str(why.value)).group(1)
    subprocess.run(shlex.split(fix), check=True)
    assert df.clone_of(root, "acme/ws") == clone


@pytest.mark.parametrize("outer", (True, False))
def test_a_plain_folder_is_no_clone_even_inside_the_repository_declared(tmp_path, outer):
    """Git answers for a plain folder with the repository around it: its origin
    is not the folder's, and a `set-url` there would change that one."""
    if outer:
        kit.git(tmp_path, "init", "-q")
        kit.git(tmp_path, "remote", "add", "origin", "https://github.com/acme/ws.git")
    (tmp_path / "ws").mkdir()
    df = family()
    with pytest.raises(df.Refused) as why:
        df.clone_of(str(tmp_path / "repo"), "acme/ws")
    assert "no repository of its own" in str(why.value) and "set-url" not in str(why.value)
    assert "clone acme/ws at %s" % (tmp_path / "ws") in str(why.value)


def test_a_clone_git_cannot_read_is_no_answer(tmp_path):
    import ask
    (tmp_path / "ws" / ".git").mkdir(parents=True)
    with pytest.raises(ask.CouldNotAsk):
        family().clone_of(str(tmp_path / "repo"), "acme/ws")


def test_a_bare_name_declares_nobodys_repository():
    import forge
    assert hasattr(forge, "names"), "forge.names is not there"
    assert not forge.names("https://github.com/acme/ws.git", "ws")
    assert not forge.names("https://ghe.example.test/acme/ws.git", "ws")
    assert not forge.names(None, "acme/ws")


# ── Every reader of a clone asks it ──────────────────────────────────────────

def test_the_registry_is_never_named_through_the_wrong_clone(tmp_path):
    import daw_tickets as dt
    wrong, repo = kit.clone(tmp_path, "acme/a-ws"), str(member(tmp_path))
    for ask_it in (dt.registry, dt.issue_home, dt.tracking_ref, dt.fetch):
        why = raised(dt.Failed, ask_it, repo)
        assert not isinstance(why, dt.NoClone), "a wrong clone read as no clone"
        assert refused(str(why), wrong)


def test_with_no_clone_the_registry_says_so_as_before(tmp_path):
    import daw_tickets as dt
    with pytest.raises(dt.NoClone, match="no clone of the workspace at %s"
                       % re.escape(str(tmp_path / "a-ws"))):
        dt.registry(str(member(tmp_path)))


def test_the_config_is_never_read_from_the_wrong_clone(tmp_path, cli):
    import daw_workspace
    wrong = kit.clone(tmp_path, "acme/a-ws", {".daw/config.yml": CONFIG % "issue"})
    repo, before = str(member(tmp_path)), kit.git(wrong, "for-each-ref")
    why = raised(daw_workspace.Unreachable, daw_workspace.read_config, repo,
                 {"provider": "github", "slug": "other/a-ws"})
    assert refused(str(why), wrong)
    assert any("remote set-url origin" in remedy for remedy in why.remedies)
    assert not any("git fetch" in remedy for remedy in why.remedies)
    assert kit.git(wrong, "for-each-ref") == before


def test_the_config_of_the_declared_clone_is_read(tmp_path, cli):
    import daw_workspace
    clone = kit.clone(tmp_path, "other/a-ws", {".daw/config.yml": CONFIG % "issue"})
    got = daw_workspace.read_config(str(member(tmp_path)),
                                    {"provider": "github", "slug": "other/a-ws"})
    assert got == {"text": CONFIG % "issue", "how": "clone at %s" % clone,
                   "sha": kit.git(clone, "rev-parse", "HEAD")}


def test_the_impact_analysis_stops_at_the_wrong_workspace(tmp_path, cli):
    wrong = kit.clone(tmp_path, "acme/a-ws", {"daw-family.md": MAP})
    repo = member(tmp_path)
    r = run("family_impact.py", "--ticket", "T-1", cwd=repo)
    assert r.returncode == 2, r.stdout + r.stderr
    assert refused(r.stderr, wrong)
    assert not (repo / ".daw-work" / "impact-data-T-1.json").exists()


def test_the_impact_analysis_names_a_wrong_member_and_reads_nothing_of_it(tmp_path, cli):
    kit.clone(tmp_path, "other/a-ws", {"daw-family.md": MAP})
    wrong = kit.clone(tmp_path, "acme/beta", {"AGENTS.md": FAMILY % "acme/x"})
    repo = member(tmp_path)
    r = run("family_impact.py", "--ticket", "T-1", "--siblings", tmp_path, cwd=repo)
    assert r.returncode == 0, r.stdout + r.stderr
    data = json.loads((repo / ".daw-work" / "impact-data-T-1.json").read_text())
    alpha, beta = data["members"]
    assert alpha["sha"] and alpha["state"].startswith("clone at ")
    assert beta["sha"] is None and beta["provides"] == "ui"
    [problem] = [p for p in data["problems"] if p.startswith("beta: ")]
    assert refused(problem, wrong, "https://github.com/acme/beta.git", "other/beta")


def catalogue(tmp_path, alpha="acme/alpha", beta="other/beta"):
    ws = kit.clone(tmp_path, "acme/a-ws", {"AGENTS.md": FAMILY % "acme/a-ws",
                                           "daw-family.md": MAP})
    return ws, [kit.clone(tmp_path, slug, {"AGENTS.md": "# %s\n" % slug})
                for slug in (alpha, beta)]


@pytest.mark.parametrize("names", ("alpha,beta", "alpha"))
def test_the_catalogue_writes_no_member_when_one_clone_is_wrong(tmp_path, names):
    """`beta` is the wrong one and `alpha` comes first, so it would be written."""
    ws, clones = catalogue(tmp_path)
    before, heads = refs(tmp_path), [kit.git(c, "rev-parse", "HEAD") for c in clones]
    r = run("family_catalog.py", "--local", tmp_path, "--repos", names, "--write-members",
            "--push", cwd=ws)
    assert r.returncode == 2, r.stdout + r.stderr
    assert refused(r.stderr, clones[1], "https://github.com/other/beta.git", "acme/beta")
    assert refs(tmp_path) == before
    assert [kit.git(c, "rev-parse", "HEAD") for c in clones] == heads
    assert [kit.git(c, "status", "--porcelain") for c in clones] == ["", ""]
    assert not (ws / "docs").exists()


def test_a_wrong_clone_outside_the_map_stops_the_members_too(tmp_path):
    """The catalogue is derived in the same run, and it reads that one."""
    ws, clones = catalogue(tmp_path, beta="acme/beta")
    wrong = kit.clone(tmp_path, "other/gamma")
    before = refs(tmp_path)
    r = run("family_catalog.py", "--local", tmp_path, "--repos", "gamma", "--write-members",
            "--push", cwd=ws)
    assert r.returncode == 2, r.stdout + r.stderr
    assert refused(r.stderr, wrong, "https://github.com/other/gamma.git", "acme/gamma")
    assert refs(tmp_path) == before


def test_the_catalogue_derives_nothing_from_a_wrong_clone(tmp_path):
    ws, clones = catalogue(tmp_path)
    (clones[1] / "AGENTS.md").write_text(FAMILY % "acme/a-ws")
    r = run("family_catalog.py", "--local", tmp_path, "--repos", "alpha,beta", cwd=ws)
    assert r.returncode == 2, r.stdout + r.stderr
    assert refused(r.stderr, clones[1], "https://github.com/other/beta.git", "acme/beta")
    assert not (ws / "docs").exists()


def test_the_catalogue_reads_the_declared_clones_a_plain_folder_and_itself(tmp_path):
    """The workspace is who asks: its own `origin` (a fork's, here) is not."""
    ws, clones = catalogue(tmp_path, beta="acme/beta")
    kit.git(ws, "remote", "set-url", "origin", "https://github.com/tess/a-ws.git")
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain" / "AGENTS.md").write_text(FAMILY % "acme/a-ws")
    r = run("family_catalog.py", "--local", tmp_path, "--repos", "a-ws,alpha,beta,plain",
            "--write-members", "--push", cwd=ws)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "| Workspace | acme/a-ws |" in kit.git(
        kit.bare(tmp_path, "acme/alpha"), "show", "main:AGENTS.md")
    text = (ws / "docs" / "daw" / "family-catalog.md").read_text()
    assert all("| %s |" % name in text for name in ("alpha", "beta", "plain"))


def test_daw_list_shows_the_part_unknown_with_the_whole_refusal(tmp_path):
    import daw_list
    wrong = kit.clone(tmp_path, "acme/a-ws")
    root = str(kit.clone(tmp_path, "other/alpha"))
    clone, why = daw_list.clone_of(root, "other/a-ws")
    assert clone is None and refused(why, wrong)
    row = daw_list._unknown(daw_list._row("FEAT-1", {}, "other/a-ws", "active"), why)
    assert row["phase"] == "unknown" and refused(row["unknown"], wrong)
    # A bare name says nobody's repository, and the clone it names is read.
    assert daw_list.clone_of(root, "a-ws") == (str(wrong), None)
    assert daw_list.clone_of(root, "acme/a-ws") == (str(wrong), None)


INDEX = "docs/daw/prd/prd-FEAT-1.md"


def test_family_next_never_reads_the_index_of_the_wrong_clone(tmp_path):
    import family_next
    wrong, repo = kit.clone(tmp_path, "acme/a-ws", {INDEX: "theirs\n"}), str(member(tmp_path))
    before = kit.git(wrong, "for-each-ref")
    slug, text, why = family_next._read_index(repo, "FEAT-1")
    assert (slug, text) == (None, None) and refused(why, wrong)
    assert kit.git(wrong, "for-each-ref") == before
    r = run("family_next.py", "FEAT-1", cwd=repo)
    assert r.returncode == 2 and refused(r.stderr, wrong), r.stderr


def test_family_next_reads_the_declared_clone_and_the_workspaces_own(tmp_path):
    import family_next
    ws = kit.clone(tmp_path, "other/a-ws", {
        INDEX: "ours\n", "daw-family.md": MAP, "AGENTS.md": FAMILY % "other/a-ws"})
    repo = str(member(tmp_path))
    assert family_next._read_index(repo, "FEAT-1") == ("other/a-ws", "ours\n", None)
    # Standing in the workspace there is no clone beside it to ask about.
    os.rename(ws, tmp_path / "work")
    assert family_next._read_index(str(tmp_path / "work"), "FEAT-1")[1] == "ours\n"
    assert "is not there" in family_next._read_index(repo, "FEAT-1")[2]
