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
                          merged, module, record, repo)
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
    """The two graphs with no gate asked: what the gates want is not what this is
    about, and with them no edge past DEFINE could be taken here. The path of
    version 1, whose version 2 is beside it."""
    for name in ("transition-graph-2.json", "transition-graph.json"):
        path = gateless(tmp_path, name)
    return path


def gateless(tmp_path, name):
    with open(os.path.join(os.path.dirname(GRAPH), name), encoding="utf-8") as fh:
        graph = json.load(fh)
    for edges in graph["tiers"].values():
        for edge in edges.values():
            if isinstance(edge, dict) and "clears" not in edge:
                edge["gates"] = []
    path = tmp_path / name
    path.write_text(json.dumps(graph))
    return path


def classify(clone, env=None):
    """FEAT-7 out of CLASSIFY into DEFINE."""
    r = transition(clone, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (clone / ".daw-work").mkdir(exist_ok=True)
    (clone / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text("Nothing to report.\n")
    return transition(clone, "--to", "DEFINE", "--type", "FEAT", "--ticket", TICKET,
                      "--title", "the ticket", "--branch-name", "product-catalog",
                      "--action", "classified: a feature", "--write", env=env)


def state(clone):
    return json.loads((clone / STATE).read_text())


def move_to(clone, phase, action="moved for the test"):
    """The ticket at `phase` as a transition leaves it, committed and pushed."""
    st = state(clone)
    st["history"].append({"timestamp": "2026-01-01T00:00:00Z", "from": st["phase"], "to": phase,
                          "action": action, "ticket": TICKET, "tier": "FEAT",
                          "graph": st["graph"], "steps": st["steps"]})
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


@pytest.mark.parametrize("fails", [False, True])
def test_c4_where_the_links_are_is_asked_once_for_a_whole_listing(shop, monkeypatch, fails):
    """In a family the settings are the workspace's, which may be read from
    the forge: a listing asks once, whether it answered or not."""
    import daw_tickets as dt
    clone, cli = shop
    asker, asked = module().Asker(str(clone)), []

    def id_source(root):
        asked.append(root)
        if fails:
            raise dt.Failed("the config cannot be read: the workspace did not answer")
        return "counter"
    monkeypatch.setattr(dt, "id_source", id_source)
    record(clone, "FEAT-21", by=("FEAT-22",))
    record(clone, "FEAT-22", by=("FEAT-23",))
    record(clone, "FEAT-23", by=("FEAT-22",))
    got = [asker.blocked("FEAT-2%d" % n) for n in (1, 2, 3)]
    if fails:
        assert [g["state"] for g in got] == ["unknown"] * 3, got
        assert all("the workspace did not answer" in " ".join(g["reasons"]) for g in got), got
    else:
        assert "unknown" not in [g["state"] for g in got], got
    assert len(asked) == 1, "the settings were read %d times" % len(asked)


def test_c4_an_error_nobody_expected_is_unknown_never_clear(shop, monkeypatch):
    clone, _ = shop

    def broke(*args):
        raise RuntimeError("the disk went away")
    monkeypatch.setattr(module().Asker, "_load", broke)
    got = blocked(clone, TICKET)
    assert got["state"] == "unknown" and "the disk went away" in got["reasons"][0], got


def test_c4_what_the_forge_says_is_printed_without_its_control_characters(shop):
    clone, cli = shop
    record(clone, TICKET, by=("FEAT-3",))
    cli.add("gh", {SHOP: {"rc": 1, "err": "bad \x1b[2Jcredentials\x07\n"}})
    r = transition(clone, "--to", "PLAN", "--action", "defined", "--write", env=RUN)
    assert r.returncode == 2 and "credentials" in r.stderr, r.stderr
    assert "\x1b" not in r.stderr and "\x07" not in r.stderr, repr(r.stderr)


@pytest.mark.parametrize("source", ["issue", "counter"])
def test_c4_the_forge_is_asked_in_the_environment_it_is_given(tmp_path, env, monkeypatch, source):
    """A run hands its own: a credential travels there and nowhere else."""
    clone = repo(tmp_path, "shop", ISSUES if source == "issue" else None)
    cli = FakeCLI(tmp_path, monkeypatch)
    record(clone, "FEAT-3")
    record(clone, TICKET, **({"issue": WEB % 7} if source == "issue" else {"by": ("FEAT-3",)}))
    gh = os.path.join(cli.bin, "gh")
    with open(gh, "w") as fh:
        fh.write('#!/bin/sh\n[ "$RUNS_OWN" = yes ] || { echo "no login" >&2; exit 1; }\n'
                 "case \"$1\" in api) echo '[]';; *) echo '%s';; esac\n" % merged("FEAT-3"))
    os.chmod(gh, 0o755)
    assert blocked(clone, TICKET)["state"] == "unknown"
    assert blocked(clone, TICKET, env=dict(os.environ, RUNS_OWN="yes"))["state"] == "clear"


# ── C6: a blocked ticket's move forward, from any phase ──────────────────────

@pytest.fixture()
def waiting(shop):
    """FEAT-7 in DEFINE, waiting on FEAT-3, which is in CODE."""
    clone, cli = shop
    git(clone, "checkout", "-q", "main")
    branch(clone, "FEAT-3", "CODE")
    git(clone, "checkout", "-q", NAME)
    record(clone, TICKET, by=("FEAT-3",))
    return clone, cli


def warned(r):
    return ("FEAT-7 waits on FEAT-3" in r.stderr and "in CODE" in r.stderr
            and "daw unblock FEAT-7 --by FEAT-3" in r.stderr)


FORWARD = [("DEFINE", "PLAN"), ("PLAN", "CODE"), ("CODE", "VERIFY"), ("VERIFY", "CLOSEOUT"),
           ("CLOSEOUT", "IDLE")]


@pytest.mark.parametrize("src, dst", FORWARD)
def test_c6_from_any_phase_a_session_is_warned_and_goes_on_and_a_run_is_refused(
        waiting, tmp_path, src, dst):
    clone, _ = waiting
    graph = open_graph(tmp_path)
    decided = clone / "docs" / "daw" / "specs" / ("decisions-%s.md" % TICKET)
    decided.parent.mkdir(parents=True)
    decided.write_text("Nothing was decided outside the approved documents.\n")
    git(clone, "add", "-A")
    move_to(clone, src)
    before = snapshot(clone)
    r = transition(clone, "--to", dst, "--action", "done", "--write", graph=graph,
                   env=dict(RUN, DAW_RUN_PHASE=src))
    assert r.returncode == 2 and warned(r), r.stderr
    untouched(clone, before)
    r = transition(clone, "--to", dst, "--action", "done", "--write", graph=graph)
    assert warned(r), r.stderr
    assert r.returncode == 0 and state(clone)["phase"] == dst, r.stderr


def test_c6_leaving_classify_is_a_start(tmp_path, env, monkeypatch):
    clone = repo(tmp_path, "shop")
    FakeCLI(tmp_path, monkeypatch).add("gh", {SHOP: {"out": NONE_MERGED}})
    record(clone, "FEAT-3")
    branch(clone, "FEAT-3", "CODE")
    record(clone, TICKET, by=("FEAT-3",))
    r = classify(clone, env=RUN)
    assert r.returncode == 2 and warned(r), r.stderr
    assert git(clone, "branch", "--show-current") == "main"
    assert not git(clone, "for-each-ref", "refs/heads/feat/")
    assert not (clone / "daw" / "tickets").exists()
    r = classify_again(clone)
    assert r.returncode == 0 and warned(r), r.stderr
    assert state(clone)["phase"] == "DEFINE"


def classify_again(clone):
    """The same edge as `classify`, from the CLASSIFY the refusal left."""
    return transition(clone, "--to", "DEFINE", "--type", "FEAT", "--ticket", TICKET,
                      "--title", "the ticket", "--branch-name", "product-catalog",
                      "--action", "classified: a feature", "--write")


def test_c6_a_refused_resume_puts_the_checkout_back_and_a_warned_one_goes_on(waiting):
    clone, _ = waiting
    r = transition(clone, "--to", "IDLE", "--action", "pause: later", "--write", env=RUN)
    assert r.returncode == 0 and "FEAT-3" not in r.stderr, "a pause is no start: " + r.stderr
    assert git(clone, "branch", "--show-current") == "main"
    before = snapshot(clone)
    r = transition(clone, "--resume", TICKET, "--write", env=RUN)
    assert r.returncode == 2 and warned(r), r.stderr
    assert git(clone, "branch", "--show-current") == "main", "the checkout moved"
    untouched(clone, before)
    r = transition(clone, "--resume", TICKET, "--write")
    assert r.returncode == 0 and warned(r), r.stderr
    assert state(clone)["phase"] == "DEFINE"


def test_c6_going_back_an_abandon_and_a_preview_ask_nothing(waiting):
    clone, cli = waiting
    move_to(clone, "PLAN")
    asked = len(cli.calls("gh"))
    r = transition(clone, "--to", "CODE", "--action", "planned")            # no --write
    assert "FEAT-3" not in r.stderr, r.stderr
    r = transition(clone, "--to", "DEFINE", "--action", "back: a gap", "--write", env=RUN)
    assert "FEAT-3" not in r.stderr, r.stderr
    r = transition(clone, "--to", "IDLE", "--action", "abandon: a wrong idea", "--write", env=RUN)
    assert r.returncode == 0 and "FEAT-3" not in r.stderr, r.stderr
    assert len(cli.calls("gh")) == asked, "the forge was asked for an edge that starts nothing"


def test_c6_autopilot_is_a_session_a_person_started_so_it_is_warned(waiting, tmp_path):
    clone, _ = waiting
    st = state(clone)
    st["autonomy"] = "autopilot"
    (clone / STATE).write_text(json.dumps(st, indent=2) + "\n")
    move_to(clone, "PLAN")
    r = transition(clone, "--to", "CODE", "--action", "planned", "--write",
                   graph=open_graph(tmp_path))
    assert r.returncode == 0 and warned(r), r.stderr


def test_c6_daw_run_refuses_a_blocked_ticket_before_it_takes_it(waiting, tmp_path):
    clone, _ = waiting
    before = snapshot(clone)
    r, starts = daw_run(clone, tmp_path)
    assert r.returncode == 2 and starts == 0 and warned(r), r.stdout + r.stderr
    untouched(clone, before)
    assert not git(clone, "ls-remote", "origin", "refs/daw/heartbeat/*")


def test_c6_a_ticket_nothing_blocks_moves_in_silence(shop):
    clone, cli = shop
    r = transition(clone, "--to", "IDLE", "--action", "pause: later", "--write")
    assert r.returncode == 0, r.stderr
    r = transition(clone, "--resume", TICKET, "--write", env=RUN)
    assert r.returncode == 0, r.stderr
    assert "waits on" not in r.stderr and "blocked" not in r.stderr, r.stderr
    assert cli.calls("gh") == []
