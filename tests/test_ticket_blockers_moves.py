"""#154: a blocked ticket and its moves: `transition.py --write` and `daw run`.

An interactive session is warned and goes on; a run (`DAW_RUN_TICKET`) is
refused, and only `clear` lets it start. Local bare repositories, the fake
`gh` of `fakecli.py` and the fake tool of `tests/fixtures/fake_tool.py`: no
network, no model.
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from blockers_kit import (NONE_MERGED, ROOT, SCRIPTS, DAW, blocked, branch, env, git,  # noqa: E402,F401
                          merged, record, repo)
from fakecli import FakeCLI  # noqa: E402

TRANSITION = os.path.join(SCRIPTS, "transition.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
FAKE = os.path.join(ROOT, "tests", "fixtures", "fake_tool.py")
TICKET = "FEAT-7"
STATE = "daw/tickets/FEAT-7/state.json"
NAME = "feat/FEAT-7-product-catalog"
ISSUES = "version: 2\ntickets:\n  id-source: issue\n"
WEB = "https://github.com/acme/shop/issues/%d"
SHOP = "pr list --repo acme/shop"
RUN = {"DAW_RUN_TICKET": TICKET}


def transition(clone, *args, env=None, graph=GRAPH):
    return subprocess.run([sys.executable, TRANSITION, "--graph", str(graph), *args],
                          capture_output=True, text=True, cwd=str(clone),
                          env=dict(os.environ, **(env or {})))


def open_graph(tmp_path):
    """The graph with no gate asked: what the gates want is not what this is
    about, and with them no edge past DEFINE could be taken here."""
    graph = json.load(open(GRAPH, encoding="utf-8"))
    for edges in graph["tiers"].values():
        for edge in edges.values():
            if isinstance(edge, dict) and "clears" not in edge:
                edge["gates"] = []
    path = tmp_path / "graph.json"
    path.write_text(json.dumps(graph))
    return path


def classify(clone, env=None):
    """FEAT-7 out of CLASSIFY into DEFINE."""
    r = transition(clone, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (clone / ".daw-work").mkdir(exist_ok=True)
    (clone / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text("Nothing to report.\n")
    return transition(clone, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", TICKET,
                      "--title", "the ticket", "--branch-name", "product-catalog",
                      "--action", "classified: a feature", "--write", env=env)


def state(clone):
    return json.loads((clone / STATE).read_text())


def move_to(clone, phase, action="moved for the test"):
    """The ticket at `phase` as a transition leaves it, committed and pushed."""
    st = state(clone)
    st["history"].append({"timestamp": "2026-01-01T00:00:00Z", "from": st["phase"], "to": phase,
                          "action": action, "ticket": TICKET, "tier": "FEATURE"})
    st["phase"] = phase
    st.pop("specs", None)              # no OpenSpec change to apply: not what this is about
    (clone / STATE).write_text(json.dumps(st, indent=2) + "\n")
    git(clone, "add", STATE)
    git(clone, "commit", "-q", "-m", "move to %s" % phase)
    git(clone, "push", "-q", "origin", NAME)


def daw_run(clone, tmp_path, *args):
    """`daw run FEAT-7` with the fake tool first on PATH; (result, tool starts)."""
    stub = tmp_path / "bin" / "claude"
    stub.parent.mkdir(exist_ok=True)
    stub.write_text("#!%s\nimport os, runpy\nos.environ['FAKE_TOOL_SELF'] = %r\n"
                    "runpy.run_path(%r, run_name='__main__')\n" % (sys.executable, str(stub), FAKE))
    stub.chmod(0o755)
    log = tmp_path / "log"
    r = subprocess.run([sys.executable, DAW, "run", TICKET, *args, "--repo", str(clone)],
                       capture_output=True, text=True, cwd=str(clone), timeout=120,
                       env=dict(os.environ, FAKE_TOOL_LOG=str(log), FAKE_TOOL_TRANSITION="next",
                                PATH=str(stub.parent) + os.pathsep + os.environ["PATH"]))
    pids = log / "pids"
    return r, len(pids.read_text().splitlines()) if pids.exists() else 0


def untouched(clone, before):
    """Nothing was written: no commit, no file, no owner, no branch moved."""
    assert (git(clone, "rev-parse", "HEAD"), git(clone, "status", "--porcelain"),
            git(clone, "for-each-ref", "refs/heads")) == before


def snapshot(clone):
    return (git(clone, "rev-parse", "HEAD"), git(clone, "status", "--porcelain"),
            git(clone, "for-each-ref", "refs/heads"))


@pytest.fixture()
def shop(tmp_path, env, monkeypatch):
    """FEAT-7 in DEFINE, and FEAT-3, closed, with a `gh` that lists its merge."""
    clone = repo(tmp_path, "shop")
    cli = FakeCLI(tmp_path, monkeypatch)
    cli.add("gh", {SHOP: {"out": merged("FEAT-3")}})
    record(clone, "FEAT-3")
    record(clone, TICKET)
    assert classify(clone).returncode == 0
    return clone, cli


# ── C4: a forge that cannot be asked is `unknown`, and starts nothing alone ──

@pytest.mark.parametrize("gh, said", [
    ({"rc": 1, "err": "HTTP 401: Bad credentials\n"}, "HTTP 401: Bad credentials"),
    (None, "gh"),                                       # not installed
])
def test_c4_a_forge_that_does_not_answer_is_unknown_and_an_unattended_start_is_refused(
        tmp_path, env, monkeypatch, gh, said):
    clone = repo(tmp_path, "shop", ISSUES)
    cli = FakeCLI(tmp_path, monkeypatch)
    relation = "api repos/{owner}/{repo}/issues/7/dependencies/blocked_by?per_page=100"
    cli.add("gh", {relation: {"out": "[]"}})
    record(clone, TICKET, issue=WEB % 7)
    assert classify(clone).returncode == 0
    assert blocked(clone, TICKET)["state"] == "clear"

    if gh is None:                                      # a PATH with git and python alone
        os.unlink(os.path.join(cli.bin, "gh"))
        os.symlink(cli.real_git, os.path.join(cli.bin, "git"))
        monkeypatch.setenv("PATH", cli.bin)
    else:
        cli.add("gh", {relation: gh})
    got = blocked(clone, TICKET)
    assert got["state"] == "unknown" and said in " ".join(got["reasons"]), got

    before = snapshot(clone)
    r, starts = daw_run(clone, tmp_path)
    assert r.returncode == 2 and starts == 0, r.stdout + r.stderr
    assert said in r.stderr and TICKET in r.stderr, r.stderr
    untouched(clone, before)
    assert state(clone).get("owner") is None
    r = transition(clone, "--to", "PLAN", "--action", "defined", "--write", env=RUN)
    assert r.returncode == 2 and said in r.stderr and "unknown" in r.stderr, r.stderr
    untouched(clone, before)

    # Nothing was kept: once the forge answers, it is asked again.
    if gh is not None:
        cli.add("gh", {relation: {"out": "[]"}})
        assert blocked(clone, TICKET)["state"] == "clear"
        r, starts = daw_run(clone, tmp_path, "--until", "PLAN")
        assert r.returncode == 0 and starts == 1, r.stdout + r.stderr


def test_c4_a_merge_the_forge_cannot_confirm_is_unknown(shop, tmp_path):
    clone, cli = shop
    record(clone, TICKET, by=("FEAT-3",))
    assert blocked(clone, TICKET)["state"] == "clear"
    cli.add("gh", {SHOP: {"rc": 1, "err": "error connecting to api.github.com\n"}})
    got = blocked(clone, TICKET)
    assert got["state"] == "unknown", got
    assert "error connecting to api.github.com" in got["reasons"][0], got
    r, starts = daw_run(clone, tmp_path)
    assert r.returncode == 2 and starts == 0, r.stdout + r.stderr


def test_c4_a_forge_that_failed_once_is_not_waited_for_again(shop):
    clone, cli = shop
    cli.add("gh", {"pr list": {"rc": 1, "err": "error connecting to api.github.com\n"}})
    for n in (4, 5, 6):
        record(clone, "FEAT-%d" % n)
    record(clone, TICKET, by=("FEAT-4", "FEAT-5", "FEAT-6"))
    got = blocked(clone, TICKET)
    assert got["state"] == "unknown" and len(got["reasons"]) == 3, got
    assert all("error connecting" in why for why in got["reasons"]), got
    assert len(cli.calls("gh")) == 1, cli.calls("gh")
    # What the forge says of one repository is no word on the others.
    record(clone, "FEAT-4", parts=(("acme/gone", "active"),))
    gone = "GraphQL: Could not resolve to a Repository with the name 'acme/gone'.\n"
    cli.add("gh", {"pr list --repo acme/gone": {"rc": 1, "err": gone},
                   SHOP: {"out": NONE_MERGED}})
    repo(clone.parent.parent, "gone")
    got = blocked(clone, TICKET)
    assert [b["state"] for b in got["blockers"]] == ["unknown", "blocked", "blocked"], got
