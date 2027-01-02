"""The organization's config comes from the workspace, recorded at CLASSIFY (#100).

A member repository's organization level is its workspace's `.daw/config.yml`,
read at the workspace's default branch through the forge (a fake `gh` here) or
a sibling clone. When a ticket leaves CLASSIFY, the effective config is
written to `daw/tickets/<ticket>/config.json` (#103) with the workspace commit SHA
and a digest that goes into the state; every reader of the config, for the
rest of that ticket, reads that record. No real forge is asked: `gh`, `az` and
`git fetch` are fakes on PATH (`tests/fakecli.py`).
"""
import base64
import importlib.util
import json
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
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
LEVELS_SCHEMA = os.path.join(ROOT, "tests", "fixtures", "config", "levels.schema.json")
sys.path.insert(0, SCRIPTS)

import daw_config  # noqa: E402
import family_kit  # noqa: E402

SHA = "a" * 40
SHA2 = "b" * 40
FAMILY = ("## Repo family\n\n| Field | Value |\n|---|---|\n| Family | fam |\n"
          "| Workspace | %s |\n| Provides | api |\n| Consumed by | none |\n"
          "| Consumes | none |\n")


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t",
                    "-c", "commit.gpgsign=false", *args],
                   check=True, capture_output=True, text=True)


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


@pytest.fixture()
def fakes(tmp_path, monkeypatch):
    return FakeCLI(tmp_path, monkeypatch) if FakeCLI else None


def need():
    """What #100 adds, asked as an assertion: before it, every test here fails
    on this line, not on an import or a missing attribute."""
    assert FakeCLI is not None, "tests/fakecli.py is missing"
    assert hasattr(daw_config, "record"), "daw_config.record is missing"


def repo(tmp_path, name="alpha", workspace="acme/ws", own=None,
         remote="https://github.com/acme/%s.git"):
    """A committed repository; `workspace` None makes it standalone."""
    d = tmp_path / name
    d.mkdir()
    agents = "# %s\n\n" % name + (FAMILY % workspace if workspace else "")
    (d / "AGENTS.md").write_text(agents, encoding="utf-8")
    if own is not None:
        (d / ".daw").mkdir()
        (d / ".daw" / "config.yml").write_text(own, encoding="utf-8")
    _git(d, "init", "-q", "-b", "main", ".")
    _git(d, "remote", "add", "origin", remote % name if "%s" in remote else remote)
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "init")
    return d


def gh_workspace(text, sha=SHA, slug="acme/ws"):
    """The routes of a fake `gh` that serves `text` as the workspace's file."""
    content = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return {
        "api repos/%s" % slug: {"out": json.dumps({"default_branch": "main"})},
        "api repos/%s/commits/main --jq .sha" % slug: {"out": sha + "\n"},
        "api repos/%s/contents/.daw/config.yml?ref=%s" % (slug, sha): {
            "out": json.dumps({"type": "file", "encoding": "base64", "content": content})},
    }


def recorded(root, ticket="T-1"):
    # Where `transition.py` writes it: the ticket's folder, or `.daw-sessions/`
    # while a legacy ticket is open (#103).
    with open(daw_config.record_path(str(root), ticket)) as fh:
        return json.load(fh)


# ── C1: a member repository reads its workspace's rule ───────────────────────

def test_c1_member_gets_the_workspace_rule_at_organization_level(tmp_path, home, fakes):
    need()
    fakes.add("gh", gh_workspace("version: 1\nforge: azure\n"))
    alpha = repo(tmp_path)
    config = daw_config.record(str(alpha), "T-1")
    rec = recorded(alpha)
    assert rec["effective"]["forge"] == "azure"
    assert rec["origin"]["forge"] == "organization"
    assert rec["workspace"]["slug"] == "acme/ws"
    assert rec["workspace"]["sha"] == SHA
    assert rec["workspace"]["how"] == "forge"
    assert rec["organization"]["label"] == "acme/ws@%s:.daw/config.yml" % SHA
    assert config == {"workspace_sha": SHA, "digest": rec["digest"]}


def write_state(root, phase, ticket, config):
    state = {"tier": "FEAT" if phase != "CLASSIFY" else None, "phase": phase,
             "ticket": ticket, "gates": {}, "history": [], "config": config}
    (root / ".daw-state.json").write_text(json.dumps(state), encoding="utf-8")


# ── C2: the ticket keeps the config it left CLASSIFY with ────────────────────

def test_c2_the_recorded_config_holds_for_the_ticket_and_the_next_gets_the_new(
        tmp_path, home, fakes):
    need()
    fakes.add("gh", gh_workspace("version: 1\nforge: azure\n"))
    alpha = repo(tmp_path)
    write_state(alpha, "CLASSIFY", "T-1", None)
    config = daw_config.record(str(alpha), "T-1")
    # The workspace changes after T-1 left CLASSIFY.
    fakes.add("gh", gh_workspace("version: 1\nforge: github\n", sha=SHA2))
    for phase in ("DEFINE", "PLAN", "CODE"):
        write_state(alpha, phase, "T-1", config)
        assert daw_config.load(str(alpha))["forge"] == "azure", phase
    # A new ticket, classified after the change, gets the new one.
    write_state(alpha, "CLASSIFY", "T-2", None)
    second = daw_config.record(str(alpha), "T-2")
    assert second["workspace_sha"] == SHA2
    assert recorded(alpha, "T-2")["effective"]["forge"] == "github"
    write_state(alpha, "DEFINE", "T-2", second)
    assert daw_config.load(str(alpha))["forge"] == "github"
    # And T-1's record is still T-1's.
    assert recorded(alpha, "T-1")["workspace"]["sha"] == SHA


def transition(root, *args):
    return subprocess.run([sys.executable, TRANSITION, "--state",
                           str(root / ".daw-state.json"), "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(root))


def classify(root, ticket="T-1"):
    r = transition(root, "--to", "CLASSIFY", "--action", "classify: the request",
                   "--ticket", ticket, "--title", "the ticket", "--write")
    assert r.returncode == 0, r.stderr


def leave_classify(root):
    return transition(root, "--to", "DEFINE", "--type", "FEAT",
                      "--action", "classified: a feature", "--write")


# ── C3: a repository that relaxes the organization's rule is refused ─────────

def test_c3_a_relaxation_is_refused_naming_the_key_both_files_and_values(
        tmp_path, home, fakes, monkeypatch):
    need()
    # No bundled key is organization-only since `spec-format` retired (#101),
    # so the relaxation is asked against the fixture schema's `kind`, which is.
    monkeypatch.setattr(daw_config, "SCHEMA", LEVELS_SCHEMA)
    fakes.add("gh", gh_workspace("version: 1\nkind: openspec\n"))
    alpha = repo(tmp_path, own="version: 1\nkind: daw\n")
    with pytest.raises(daw_config.Invalid) as exc:
        daw_config.record(str(alpha), "T-1")
    why = str(exc.value)
    assert "`kind`" in why
    assert "acme/ws@%s:.daw/config.yml" % SHA in why
    assert os.path.join(str(alpha), ".daw", "config.yml") in why
    assert '"openspec"' in why and '"daw"' in why
    assert not os.path.exists(daw_config.record_path(str(alpha), "T-1"))


def test_c3_a_config_that_does_not_resolve_holds_the_ticket_at_classify(
        tmp_path, home, fakes):
    # The relaxation above is asked of `record`; this asks the helper, end to
    # end, that a config which does not resolve keeps the ticket at CLASSIFY.
    need()
    fakes.add("gh", gh_workspace("version: 1\nforge: azure\n"))
    alpha = repo(tmp_path, own="version: 1\nforge: nowhere\n")
    classify(alpha)
    r = leave_classify(alpha)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "does not resolve" in r.stderr and "forge" in r.stderr, r.stderr
    assert not os.path.exists(daw_config.record_path(str(alpha), "T-1"))
    with open(alpha / ".daw-state.json") as fh:
        state = json.load(fh)
    assert state["phase"] == "CLASSIFY" and not state.get("config")


# ── C4: an unreachable workspace refuses, with the remedies ──────────────────

def test_c4_an_unreachable_workspace_refuses_and_records_nothing(tmp_path, home, fakes):
    need()
    fakes.add("gh", {"api": {"err": "gh: could not resolve host api.github.com\n", "rc": 1}})
    alpha = repo(tmp_path)
    classify(alpha)
    r = leave_classify(alpha)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "acme/ws" in r.stderr and "no clone of it at %s" % (tmp_path / "ws") in r.stderr
    assert "gh auth login" in r.stderr
    assert "git fetch" in r.stderr
    assert "clone the workspace acme/ws next to this repository" in r.stderr
    assert not os.path.exists(daw_config.record_path(str(alpha), "T-1"))
    with open(alpha / ".daw-state.json") as fh:
        state = json.load(fh)
    assert state["phase"] == "CLASSIFY" and not state.get("config")
    assert fakes.calls("gh"), "the forge was never asked"


def test_c4_a_sibling_clone_that_cannot_be_fetched_refuses_too(tmp_path, home, fakes):
    need()
    fakes.add("gh", {"api": {"err": "HTTP 401: Bad credentials\n", "rc": 1}})
    alpha = repo(tmp_path)
    ws = repo(tmp_path, name="ws", workspace=None, own="version: 1\nforge: azure\n")
    fakes.git()
    import daw_workspace
    os.environ["FAKE_GIT_FETCH_RC"] = "1"
    try:
        with pytest.raises(daw_workspace.Unreachable) as exc:
            daw_config.record(str(alpha), "T-1")
    finally:
        del os.environ["FAKE_GIT_FETCH_RC"]
    assert "could not be fetched" in str(exc.value)
    assert str(ws) in str(exc.value)
    assert not os.path.exists(daw_config.record_path(str(alpha), "T-1"))


def test_c4_a_fetched_sibling_clone_is_the_fallback(tmp_path, home, fakes):
    need()
    fakes.add("gh", {"api": {"err": "HTTP 401: Bad credentials\n", "rc": 1}})
    alpha = repo(tmp_path)
    upstream = repo(tmp_path, name="upstream", workspace=None,
                    own="version: 1\nforge: azure\n")
    subprocess.run(["git", "clone", "-q", str(upstream), str(tmp_path / "ws")], check=True)
    family_kit.repoint(tmp_path / "ws", "acme/ws", upstream)
    sha = subprocess.run(["git", "-C", str(upstream), "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    fakes.git()
    config = daw_config.record(str(alpha), "T-1")
    rec = recorded(alpha)
    assert config["workspace_sha"] == sha
    assert rec["workspace"]["how"] == "clone at %s" % (tmp_path / "ws")
    assert rec["effective"]["forge"] == "azure"
    assert any("fetch" in c for c in fakes.calls("git"))


# ── C7: a standalone repository reads only its own file ──────────────────────

def _leaves_quietly(tmp_path, root, fakes):
    (root / ".daw-work").mkdir(exist_ok=True)
    (root / ".daw-work" / "context-check-T-1.md").write_text("Nothing to report.\n")
    classify(root)
    r = leave_classify(root)
    assert r.returncode == 0, r.stderr
    with open(root / ".daw-state.json") as fh:
        state = json.load(fh)
    assert state["phase"] == "DEFINE"
    assert fakes.calls("gh") == [] and fakes.calls("az") == []
    assert not any("fetch" in c for c in fakes.calls("git"))
    return state


def test_c7_a_standalone_repository_is_its_own_organization_level(tmp_path, home, fakes):
    need()
    fakes.add("gh", {}).add("az", {}).git()
    alpha = repo(tmp_path, workspace=None, own="version: 1\nforge: azure\n")
    state = _leaves_quietly(tmp_path, alpha, fakes)
    rec = recorded(alpha)
    assert rec["workspace"] is None and rec["repository"] is None
    assert rec["organization"]["label"] == os.path.join(str(alpha), ".daw", "config.yml")
    assert rec["origin"]["forge"] == "organization"
    assert state["config"] == {"workspace_sha": None, "digest": rec["digest"]}


def test_c7_the_workspace_itself_reads_only_its_own_file(tmp_path, home, fakes):
    need()
    fakes.add("gh", {}).add("az", {}).git()
    ws = repo(tmp_path, name="ws", workspace="acme/ws",
              own="version: 1\nforge: azure\n")
    # The impact gate holds a family repository at CLASSIFY; what is asked
    # here is what the record reads, so it is asked of `record` itself.
    assert daw_config.record(str(ws), "T-1")["workspace_sha"] is None
    assert fakes.calls("gh") == [] and fakes.calls("az") == []
    assert not any("fetch" in c for c in fakes.calls("git"))
    rec = recorded(ws)
    assert rec["workspace"] is None
    assert rec["effective"]["forge"] == "azure"


def test_c7_no_family_and_no_file_still_records_the_defaults(tmp_path, home, fakes):
    need()
    fakes.add("gh", {}).add("az", {}).git()
    alpha = repo(tmp_path, workspace=None)
    state = _leaves_quietly(tmp_path, alpha, fakes)
    rec = recorded(alpha)
    assert rec["effective"] is None and rec["organization"]["text"] is None
    assert state["config"]["digest"] == daw_config.digest(None, None)


@pytest.mark.parametrize("ticket", ["../x", "a/b", "", ".hidden", None])
def test_a_ticket_that_cannot_name_a_file_records_nothing(tmp_path, home, ticket):
    need()
    alpha = repo(tmp_path, workspace=None)
    with pytest.raises(daw_config.Invalid):
        daw_config.record(str(alpha), ticket)
    assert not os.path.exists(os.path.join(str(alpha), ".daw-sessions"))
    assert not os.path.exists(os.path.join(str(alpha), "daw"))
