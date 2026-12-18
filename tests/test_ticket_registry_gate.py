"""#106 C6: leaving CLASSIFY needs a ticket born in the registry.

`transition.py` fetches the registry branch `daw/tickets` and refuses an ID
with no record there, naming the ID and `daw new`; the gate
(`_check_ticket_registered`) asks the same of the local remote-tracking ref,
offline. Local bare repositories only; no model, no network.
"""
import importlib.util
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
DAW = os.path.join(SCRIPTS, "daw.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
sys.path.insert(0, HERE)
sys.path.insert(0, SCRIPTS)

from registry_seed import seed  # noqa: E402


def git(cwd, *args, check=True):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return home


def make_repo(tmp_path):
    origin = tmp_path / "project-origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    (repo / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "fetch", "-q", "origin")
    return repo


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def leave_classify(repo, ticket, tier="FEATURE", to="DEFINE"):
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % ticket)).write_text("Nothing to report.\n")
    return transition(repo, "--to", to, "--tier", tier, "--ticket", ticket,
                      "--title", "the ticket", "--branch-name", "product-catalog",
                      "--action", "classified: a feature", "--write")


def test_c6_an_id_with_no_record_cannot_leave_classify(tmp_path, env):
    repo = make_repo(tmp_path)
    r = leave_classify(repo, "FEAT-007")
    assert r.returncode == 2
    assert "FEAT-007" in r.stderr and "daw new" in r.stderr
    assert "no ticket record" in r.stderr
    # Nothing moved: no branch, no folder, the CLASSIFY file is where it was.
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert not (repo / "daw").exists()
    assert (repo / ".daw-sessions" / "classify.json").is_file()


def test_c6_a_tracker_id_is_not_a_ticket(tmp_path, env):
    repo = make_repo(tmp_path)
    r = leave_classify(repo, "PROJ-123")
    assert r.returncode == 2 and "PROJ-123" in r.stderr and "daw new" in r.stderr


def test_c6_a_record_from_daw_new_leaves_classify(tmp_path, env):
    repo = make_repo(tmp_path)
    r = subprocess.run([sys.executable, DAW, "new", "--tier", "FEATURE", "--title", "x"],
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 0, r.stderr
    ticket = r.stdout.splitlines()[0]
    # The clone forgets the registry: transition.py fetches it again.
    git(repo, "update-ref", "-d", "refs/remotes/origin/daw/tickets")
    r = leave_classify(repo, ticket)
    assert r.returncode == 0, r.stderr
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "feat/%s-product-catalog" % ticket


def test_c6_a_record_pushed_by_another_clone_is_fetched(tmp_path, env):
    repo = make_repo(tmp_path)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "project-origin.git"), str(other))
    seed(other, "FEAT-007")
    assert not git(repo, "for-each-ref", "refs/remotes/origin/daw")
    r = leave_classify(repo, "FEAT-007")
    assert r.returncode == 0, r.stderr


def test_c6_free_takes_no_id(tmp_path, env):
    repo = make_repo(tmp_path)
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    r = transition(repo, "--to", "FREE", "--tier", "FREE", "--ticket", "FREE-1",
                   "--title", "a question", "--branch-name", "a-question",
                   "--action", "classified: free", "--write")
    assert "no ticket record" not in r.stderr


# ── The gate: the same rule, offline, at the remote-tracking ref ─────────────

def _vt():
    spec = importlib.util.spec_from_file_location(
        "vt_registry", os.path.join(SCRIPTS, "validate-transition.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _edge(ticket, tier="FEATURE", frm="CLASSIFY", to="DEFINE"):
    old = {"phase": frm, "tier": None, "ticket": None, "history": [{"from": "IDLE", "to": frm}]}
    new = dict(old, phase=to, tier=tier, ticket=ticket,
               history=old["history"] + [{"from": frm, "to": to}])
    return old, new


def test_c6_the_gate_reads_the_local_ref_and_names_the_id(tmp_path, env):
    vt = _vt()
    repo = make_repo(tmp_path)
    reason = vt._check_ticket_registered(str(repo), *_edge("FEAT-007"))
    assert reason and "FEAT-007" in reason and "daw new" in reason
    seed(repo, "FEAT-007")
    assert vt._check_ticket_registered(str(repo), *_edge("FEAT-007")) is None
    # Offline: the origin gone, the fetched ref still answers.
    git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    assert vt._check_ticket_registered(str(repo), *_edge("FEAT-007")) is None
    assert vt._check_ticket_registered(str(repo), *_edge("FEAT-008")) is not None


def test_c6_the_gate_asks_only_the_edge_out_of_classify(tmp_path, env):
    vt = _vt()
    repo = make_repo(tmp_path)
    # A ticket already past CLASSIFY (legacy, paused, resumed) never meets it.
    assert vt._check_ticket_registered(str(repo), *_edge("FEAT-007", frm="DEFINE",
                                                         to="PLAN")) is None
    assert vt._check_ticket_registered(str(repo), *_edge("FEAT-007", frm="IDLE",
                                                         to="DEFINE")) is None
    assert vt._check_ticket_registered(str(repo), *_edge("X", tier="FREE", to="FREE")) is None
    assert vt._check_ticket_registered(str(repo), *_edge("FEAT-007", to="IDLE")) is None
    legacy = str(repo / ".daw-state.json")
    assert vt._check_ticket_registered(str(repo), *_edge("FEAT-007"), state_path=legacy) is None
    classify = str(repo / ".daw-sessions" / "classify.json")
    assert vt._check_ticket_registered(str(repo), *_edge("FEAT-007"),
                                       state_path=classify) is not None


def test_c6_the_hook_refuses_a_write_that_leaves_classify_unregistered(tmp_path, env):
    """The same rule through `decide_pre`, the Write tool's path: the state the
    helper would write, written by hand, with the registry's ref gone."""
    import json
    vt = _vt()
    repo = make_repo(tmp_path)
    seed(repo, "FEAT-007")
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / "context-check-FEAT-007.md").write_text("Nothing to report.\n")
    r = transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", "FEAT-007",
                   "--title", "the ticket", "--branch-name", "product-catalog",
                   "--action", "classified: a feature")             # a preview: nothing written
    assert r.returncode == 0, r.stderr
    new = r.stdout[r.stdout.index("{"):r.stdout.rindex("}") + 1]
    json.loads(new)
    # A preview leaves no folder behind (#103), so the config record the edge
    # names is written here, as `--write` would, before the hand-made Write.
    import daw_config
    assert daw_config.record(str(repo), "FEAT-007") == json.loads(new)["config"]
    sp =str(repo / ".daw-sessions" / "classify.json")
    # The helper stamps the ticket onto CLASSIFY's entries as it leaves; the
    # state on disk carries them stamped, so the Write appends one entry.
    with open(sp, encoding="utf-8") as fh:
        held = json.load(fh)
    held["history"] = json.loads(new)["history"][:-1]
    with open(sp, "w", encoding="utf-8") as fh:
        json.dump(held, fh)

    def pre():
        try:
            return vt.decide_pre(sp, GRAPH, "Write", {"file_path": sp, "content": new}, [sp],
                                 repo=str(repo))
        except vt.Block as exc:
            return str(exc)

    assert pre() is None
    git(repo, "update-ref", "-d", "refs/remotes/origin/daw/tickets")
    why = pre()
    assert why and "FEAT-007" in why and "no ticket record" in why, why
