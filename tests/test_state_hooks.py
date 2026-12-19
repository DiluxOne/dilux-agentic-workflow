"""#102: every adapter's hook passes the repository root and the gate resolves
the state: the ticket's `daw/tickets/<ID>/state.json` on its branch, or IDLE.

Each adapter's own hook script runs here against a temporary git repository
with a bare `origin`, the method coming from this checkout as a plugin would.
No model, no network.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from registry_seed import seed  # noqa: E402  (#106: a ticket is born in the registry)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GATE = os.path.join(SCRIPTS, "hook-gate.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
TICKET = "FEAT-007"
BRANCH = "feat/FEAT-007-x"


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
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
    origin = tmp_path / "origin.git"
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
    seed(repo, TICKET)
    return repo


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


@pytest.fixture()
def ticket_repo(tmp_path, env):
    """A checkout on feat/FEAT-007-x whose ticket is at DEFINE."""
    repo = make_repo(tmp_path)
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text("Nothing to report.\n")
    r = transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", TICKET,
                   "--title", "the ticket", "--branch-name", "the-x", "--action", "classified",
                   "--write")
    assert r.returncode == 0, r.stderr
    # C2's branch is `feat/FEAT-007-x`: a short name of one word, which the
    # helper does not create, so the branch is renamed to it.
    git(repo, "branch", "-m", BRANCH)
    assert git(repo, "symbolic-ref", "--short", "HEAD") == BRANCH
    return repo


def write_event(path, content="print('hi')\n"):
    return json.dumps({"tool_name": "Write", "session_id": "s-1",
                       "tool_input": {"file_path": path, "content": content}})


def _hook_env(repo, extra=None):
    e = dict(os.environ, CLAUDE_PROJECT_DIR=str(repo), CLAUDE_PLUGIN_ROOT=ROOT,
             DAW_PLUGIN_ROOT=ROOT, CODEX_PLUGIN_ROOT=ROOT)
    e.update(extra or {})
    return e


SHELL_HOOKS = {
    "claude": "adapters/claude/hooks/validate-state-transition.sh",
    "codex": "adapters/codex/hooks/pre-tool-use.sh",
    "cursor": "adapters/cursor/hooks/pre-tool-use.sh",
    "gemini": "adapters/gemini/hooks/pre-tool-use.sh",
    "copilot": "adapters/copilot/scripts/pre-tool-use.sh",
}

OPENCODE = """
import { DawPlugin } from %s
const plugin = await DawPlugin({ directory: %s })
try {
  await plugin["tool.execute.before"]({ tool: "write" }, { args: %s })
  console.log("ALLOWED")
} catch (e) { console.log(String(e.message)) }
"""


def run_hook(adapter, repo, event):
    if adapter == "opencode":
        node = shutil.which("node")
        if node is None:
            pytest.skip("node is not installed")
        args = json.loads(event)["tool_input"]
        src = OPENCODE % (json.dumps("file://" + os.path.join(ROOT, "adapters", "opencode",
                                                                "plugin", "daw.js")),
                          json.dumps(str(repo)), json.dumps(args))
        r = subprocess.run([node, "--input-type=module", "-e", src], capture_output=True,
                           text=True, cwd=str(repo), env=_hook_env(repo))
        out = r.stdout + r.stderr
        return (0 if "ALLOWED" in out else 2), out
    r = subprocess.run(["bash", os.path.join(ROOT, SHELL_HOOKS[adapter])], input=event,
                       capture_output=True, text=True, cwd=str(repo), env=_hook_env(repo))
    return r.returncode, r.stdout + r.stderr


ADAPTERS = sorted(SHELL_HOOKS) + ["opencode"]


# ── C2: every hook reads the ticket's state on its branch, IDLE on main ──────

@pytest.mark.parametrize("adapter", ADAPTERS)
def test_c2_on_the_ticket_branch_every_hook_judges_the_tickets_state(adapter, ticket_repo):
    code, out = run_hook(adapter, ticket_repo, write_event("src/app.py"))
    assert code != 0, out
    assert "DEFINE" in out, out          # the phase it read is the ticket's


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_c2_on_main_with_no_classify_file_every_hook_treats_it_as_idle(adapter, ticket_repo):
    git(ticket_repo, "checkout", "-q", "main")
    assert not (ticket_repo / "daw").exists()
    assert not (ticket_repo / ".daw-sessions" / "classify.json").exists()
    code, out = run_hook(adapter, ticket_repo, write_event("src/app.py"))
    assert code != 0, out
    assert "DEFINE" not in out and "IDLE" in out, out
    # And a document is still writable at IDLE, as it always was.
    code, out = run_hook(adapter, ticket_repo, write_event("docs/notes.md", "# notes\n"))
    assert code == 0, out


def test_c2_the_resolver_names_the_ticket_on_its_branch_and_nothing_on_main(ticket_repo):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    kind, path, ticket = daw_state.resolve(str(ticket_repo))
    assert (kind, ticket) == ("ticket", TICKET)
    assert path == str(ticket_repo / "daw" / "tickets" / TICKET / "state.json")
    git(ticket_repo, "checkout", "-q", "main")
    assert daw_state.resolve(str(ticket_repo)) == ("none", None, None)


def test_c2_a_branch_that_names_a_longer_id_is_not_this_ticket(ticket_repo):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    git(ticket_repo, "checkout", "-q", "-b", "feat/FEAT-0071-x")
    assert daw_state.resolve(str(ticket_repo))[0] == "none"


# ── C3: the agent never writes the ticket's folder ───────────────────────────

@pytest.mark.parametrize("adapter", ADAPTERS)
def test_c3_a_write_of_the_tickets_state_is_refused_by_every_pre_hook(adapter, ticket_repo):
    rel = "daw/tickets/%s/state.json" % TICKET
    current = (ticket_repo / rel).read_text()
    # Even the bytes that are already there: the folder is DAW's to write.
    code, out = run_hook(adapter, ticket_repo, write_event(rel, current))
    assert code != 0, out
    assert rel in out, out
    assert (ticket_repo / rel).read_text() == current


def test_c3_an_edit_anywhere_in_the_folder_is_refused(ticket_repo):
    for rel, tool_input in (
            ("daw/tickets/%s/state.json" % TICKET,
             {"old_string": '"DEFINE"', "new_string": '"CODE"'}),
            ("daw/tickets/%s/notes.md" % TICKET, {"content": "x\n"})):
        event = json.dumps({"tool_name": "Edit" if "old_string" in tool_input else "Write",
                            "tool_input": dict(tool_input, file_path=rel)})
        code, out = run_hook("claude", ticket_repo, event)
        assert code == 2 and rel in out, out


@pytest.mark.parametrize("command", [
    "echo '{}' > daw/tickets/FEAT-007/state.json",
    "sed -i 's/DEFINE/CODE/' daw/tickets/FEAT-007/state.json",
    "rm -rf daw/tickets/FEAT-007",
])
def test_c3_a_shell_write_into_the_folder_is_refused(command, ticket_repo):
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    r = subprocess.run(["bash", os.path.join(ROOT, "adapters/claude/hooks/confirm-commit.sh")],
                       input=event, capture_output=True, text=True, cwd=str(ticket_repo),
                       env=_hook_env(ticket_repo))
    assert r.returncode == 2 and "daw/tickets/" in r.stderr, r.stderr
    code, out = run_hook("copilot", ticket_repo, json.dumps(
        {"toolName": "bash", "toolArgs": json.dumps({"command": command})}))
    assert code == 2 and "daw/tickets/" in out, out


def _post_hook(repo):
    r = subprocess.run(["bash", os.path.join(ROOT, "adapters/claude/hooks/validate-state-postwrite.sh")],
                       input="{}", capture_output=True, text=True, cwd=str(repo),
                       env=_hook_env(repo))
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_deleted_ticket_file_runs_the_erase_check_not_idle(adapter, ticket_repo):
    # The Spec's threat model: deleting the ticket's file is caught by the
    # per-ticket journal comparison, so it never reads as a fresh IDLE. The
    # post hook that follows the writer's command journals the transition.
    _post_hook(ticket_repo)
    assert TICKET in (ticket_repo / ".daw-journal.jsonl").read_text()
    shutil.rmtree(str(ticket_repo / "daw" / "tickets" / TICKET))
    sys.path.insert(0, SCRIPTS)
    import daw_state
    kind, path, ticket = daw_state.resolve(str(ticket_repo))
    assert (kind, ticket) == ("ticket", TICKET)
    assert path == str(ticket_repo / "daw" / "tickets" / TICKET / "state.json")
    code, out = run_hook(adapter, ticket_repo, write_event("docs/notes.md", "# notes\n"))
    assert code != 0, out
    assert "is gone" in out and TICKET in out, out


def test_a_deleted_file_of_a_closed_ticket_is_idle(ticket_repo):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    _post_hook(ticket_repo)
    journal = ticket_repo / ".daw-journal.jsonl"
    with open(str(journal), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ticket": TICKET, "from": "CLOSEOUT", "to": "IDLE",
                             "action": "closed"}) + "\n")
    shutil.rmtree(str(ticket_repo / "daw" / "tickets" / TICKET))
    assert daw_state.resolve(str(ticket_repo)) == ("none", None, None)


def test_c3_reading_and_committing_the_folder_stay_allowed(ticket_repo):
    for command in ("cat daw/tickets/FEAT-007/state.json", "git add daw/tickets/FEAT-007/",
                    "git log -- daw/tickets"):
        event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        r = subprocess.run(["bash", os.path.join(ROOT, "adapters/claude/hooks/confirm-commit.sh")],
                           input=event, capture_output=True, text=True, cwd=str(ticket_repo),
                           env=_hook_env(ticket_repo))
        assert r.returncode == 0, (command, r.stderr)


# ── C4: DAW's folder rides along with the agent's commit ─────────────────────

def _validator():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "vt_state_hooks", os.path.join(SCRIPTS, "validate-transition.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _daw_writes(repo):
    """What DAW leaves in the working tree once it stops committing (#102 C9):
    a newer state, written by DAW, not yet committed."""
    path = repo / "daw" / "tickets" / TICKET / "state.json"
    state = json.loads(path.read_text())
    state["block"] = None
    state["title"] = "the ticket, renamed by DAW"
    path.write_text(json.dumps(state, indent=2) + "\n")


def _commit_hook(repo, command):
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run(["bash", os.path.join(ROOT, "adapters/claude/hooks/confirm-commit.sh")],
                          input=event, capture_output=True, text=True, cwd=str(repo),
                          env=_hook_env(repo))


def _approve(repo, message):
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / "commit-message.txt").write_text(message)
    r = subprocess.run(["bash", os.path.join(ROOT, "adapters/claude/hooks/user-turn.sh")],
                       input="{}", capture_output=True, text=True, cwd=str(repo),
                       env=_hook_env(repo))
    assert r.returncode == 0, r.stderr


def test_c4_git_add_all_with_daws_folder_changed_is_allowed_and_not_the_agents_work(
        ticket_repo):
    vt = _validator()
    _daw_writes(ticket_repo)
    (ticket_repo / "src").mkdir()
    (ticket_repo / "src" / "app.py").write_text("print('block 1')\n")
    git(ticket_repo, "add", "-A")
    _approve(ticket_repo, "✨ feat(app): block 1 (FEAT-007)\n\nAI-assisted: yes\n")

    r = _commit_hook(ticket_repo, "git commit -F .daw-work/commit-message.txt")
    assert r.returncode == 0, r.stderr
    git(ticket_repo, "commit", "-q", "-F", ".daw-work/commit-message.txt")
    files = git(ticket_repo, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert sorted(files) == ["daw/tickets/FEAT-007/state.json", "src/app.py"]

    # The commit gate does not count DAW's folder as the agent's work: with
    # only DAW's file changed, the work is committed.
    _daw_writes(ticket_repo)
    path = ticket_repo / "daw" / "tickets" / TICKET / "state.json"
    path.write_text(path.read_text().replace("renamed by DAW", "renamed again by DAW"))
    assert vt._commit_evidence_missing(str(ticket_repo), {}) is None
    # …while a change of the agent's still is.
    (ticket_repo / "src" / "app.py").write_text("print('changed')\n")
    assert "src/app.py" in vt._commit_evidence_missing(str(ticket_repo), {})


def test_c4_a_staged_copy_that_is_not_what_daw_wrote_is_refused(ticket_repo):
    _daw_writes(ticket_repo)
    path = ticket_repo / "daw" / "tickets" / TICKET / "state.json"
    honest = path.read_text()
    path.write_text(honest.replace('"DEFINE"', '"CODE"'))
    git(ticket_repo, "add", "-A")
    path.write_text(honest)                 # what DAW wrote is back in the tree
    _approve(ticket_repo, "✨ feat(app): block 1 (FEAT-007)\n\nAI-assisted: yes\n")
    r = _commit_hook(ticket_repo, "git commit -F .daw-work/commit-message.txt")
    assert r.returncode == 2, r.stderr
    assert "daw/tickets/FEAT-007/state.json" in r.stderr


def test_c4_daws_folder_is_not_product_source_in_a_no_source_phase(ticket_repo):
    vt = _validator()
    _daw_writes(ticket_repo)
    assert vt.source_changed_in_no_source_phase(str(ticket_repo), "DEFINE") is None


# ── C10: a state.json that breaks the schema is corrupt state ────────────────

def _break_schema(repo):
    path = repo / "daw" / "tickets" / TICKET / "state.json"
    state = json.loads(path.read_text())
    state["phase"] = "SHIPPING"              # not a phase
    state["history"] = "rewritten"           # not a list
    path.write_text(json.dumps(state, indent=2) + "\n")


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_c10_every_pre_hook_reports_a_schema_violation_as_corrupt_state(adapter, ticket_repo):
    _break_schema(ticket_repo)
    code, out = run_hook(adapter, ticket_repo, write_event("docs/notes.md", "# notes\n"))
    assert code != 0, out
    assert "state.schema.json" in out and "corrupt state" in out, out


def test_c10_the_post_hook_and_the_writer_stop_on_it_too(ticket_repo):
    _break_schema(ticket_repo)
    r = subprocess.run(["bash", os.path.join(ROOT, "adapters/claude/hooks/validate-state-postwrite.sh")],
                       input="{}", capture_output=True, text=True, cwd=str(ticket_repo),
                       env=_hook_env(ticket_repo))
    assert r.returncode == 2 and "state.schema.json" in r.stderr, r.stderr
    r = transition(ticket_repo, "--to", "IDLE", "--action", "pause: later", "--write")
    assert r.returncode == 2 and "state.schema.json" in r.stderr, r.stderr


def test_c10_the_schema_accepts_what_the_writer_writes(ticket_repo):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    state = json.loads((ticket_repo / "daw" / "tickets" / TICKET / "state.json").read_text())
    assert daw_state.validate_schema(state) == []
    assert any("phase" in e for e in daw_state.validate_schema(dict(state, phase="SHIPPING")))
    assert any("history" in e for e in daw_state.validate_schema(dict(state, history={})))
