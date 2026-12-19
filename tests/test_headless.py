"""#110: headless profiles per adapter, how a run starts a tool, and what it may not do.

Every adapter's `adapter.json` carries a `headless` profile: how the tool
starts without a person, where the prompt goes, its permission arguments and
whether DAW's hooks load when it runs that way. `daw/scripts/headless.py`
starts a tool from that profile, in its own process group, with a timeout, and
scoped to one ticket and one phase by `DAW_RUN_TICKET` / `DAW_RUN_PHASE`, which
every hook then holds the run to. A runner's prompt is not a person's turn.

Every test runs a fake tool binary (`tests/fixtures/fake_tool.py`) and no
model: nothing here reaches a network or a paid service.
"""
import glob
import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
FIELDS = ("argv", "prompt", "prompt_args", "permission_args", "full_access_args",
          "model_arg", "hooks_headless", "hooks_needs", "source")
# Each tool's "skip all permissions" spelling: never in `permission_args`.
SKIP_ALL = {"--dangerously-skip-permissions", "bypassPermissions", "--allow-all",
            "--allow-all-tools", "--yolo", "--force", "--auto",
            "--dangerously-bypass-approvals-and-sandbox"}
ADAPTERS = sorted(os.path.basename(os.path.dirname(p))
                  for p in glob.glob(os.path.join(ROOT, "adapters", "*", "adapter.json")))

sys.path.insert(0, SCRIPTS)


def profile_of(tool):
    with open(os.path.join(ROOT, "adapters", tool, "adapter.json"), encoding="utf-8") as fh:
        return json.load(fh).get("headless")


# ── C1: every adapter has a headless profile with every field ────────────────

def test_c1_the_six_adapters_are_all_here():
    assert ADAPTERS == ["claude", "codex", "copilot", "cursor", "gemini", "opencode"]


@pytest.mark.parametrize("tool", ADAPTERS)
def test_c1_every_adapter_has_a_headless_profile_with_every_field(tool):
    prof = profile_of(tool)
    assert isinstance(prof, dict), "%s: adapter.json has no `headless` profile" % tool
    missing = [f for f in FIELDS if f not in prof]
    assert not missing, "%s: the headless profile lacks %s" % (tool, ", ".join(missing))
    assert prof["argv"] and all(isinstance(a, str) and a for a in prof["argv"]), tool
    assert prof["prompt"] in ("stdin", "arg"), tool
    for key in ("prompt_args", "permission_args", "full_access_args", "model_arg"):
        assert isinstance(prof[key], list) and all(isinstance(a, str) for a in prof[key]), \
            "%s: `%s` is a list of strings" % (tool, key)
    if prof["prompt"] == "arg":
        assert "{prompt}" in prof["prompt_args"], "%s: the prompt has nowhere to go" % tool
    else:
        assert "{prompt}" not in prof["prompt_args"], "%s: stdin, yet a {prompt} argument" % tool
    assert "{model}" in prof["model_arg"], tool
    assert prof["hooks_headless"] in (True, False, "unverified"), tool
    assert isinstance(prof["hooks_needs"], str) and prof["hooks_needs"].strip(), tool
    assert re.match(r"^https://[^\s/]+\.[^\s/]+/\S*$", prof["source"]), \
        "%s: `source` is the documentation URL that says how it runs headless" % tool
    # The permission arguments are never the tool's "skip all permissions":
    # that one lives in `full_access_args`, added only under `run.full-access`.
    assert prof["full_access_args"], "%s: say what the full-access flag is" % tool
    widest = [a for a in prof["permission_args"] if a in SKIP_ALL]
    assert not widest, "%s: %s is the full-access flag, never a default" % (tool, widest)


def test_c1_hooks_under_headless_are_what_the_documentation_says():
    got = {tool: profile_of(tool)["hooks_headless"] for tool in ADAPTERS}
    assert got == {"claude": True, "opencode": True, "copilot": True,
                   "codex": False, "gemini": False, "cursor": "unverified"}, got


def eval_runner():
    """evals/runner.py, loaded as the eval tests load it."""
    import importlib.util
    pytest.importorskip("yaml")
    spec = importlib.util.spec_from_file_location("daw_eval_runner_110",
                                                  os.path.join(ROOT, "evals", "runner.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── C1: the eval reads the same profiles ─────────────────────────────────────
#
# The command an eval turn runs is built from `adapters/<tool>/adapter.json`'s
# `headless` profile plus the eval's own plumbing. These pin each tool's turn
# byte for byte, so moving the profile out of the runner changed no scenario.

def test_c1_the_eval_turns_are_the_ones_they_were_before_the_profiles_moved(tmp_path):
    runner = eval_runner()
    repo, home = tmp_path / "repo", tmp_path / "home"
    _, cmd, _ = runner.agent_turn_cmd(["claude"], "m1", "s1", "hola", repo=repo)
    assert cmd == ["claude", "--permission-mode", "bypassPermissions", "--output-format", "json",
                   "--model", "m1", "--resume", "s1", "-p", "hola"]
    _, cmd, env = runner.agent_turn_cmd(["opencode"], "m1", "s1", "hola", repo=repo)
    assert cmd == ["opencode", "run", "--auto", "--format", "json", "-m", "m1", "-s", "s1",
                   "--dir", str(repo), "hola"]
    assert env["PWD"] == str(repo)
    _, cmd, _ = runner.agent_turn_cmd(["copilot"], "m1", "s1", "hola", repo=repo, home=home)
    assert cmd == ["copilot", "--allow-all", "--no-color", "--stream", "off", "--model", "m1",
                   "--resume=s1", "-C", str(repo), "-p", "hola"]


def test_c1_the_eval_reads_the_adapter_profile_not_a_copy_of_its_own(tmp_path):
    runner = eval_runner()
    prof = runner.headless_profile("claude")
    assert prof is not None and prof["argv"][0] == "claude"
    moved = dict(prof, model_arg=["--use-model", "{model}"])
    cli = runner.eval_cli("claude", moved, runner.EVAL_EXTRAS["claude"])
    assert cli["model"] == ["--use-model", "{model}"]
    assert runner.AGENT_CLIS["claude"]["model"] == prof["model_arg"]


# ── The fake tool: a stub that runs tests/fixtures/fake_tool.py ──────────────

FAKE = os.path.join(ROOT, "tests", "fixtures", "fake_tool.py")


def fake_tool(tmp_path, name="claude"):
    """An executable `name` in its own directory that is the fake tool, and the
    directory it logs to."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    stub = bindir / name
    stub.write_text("#!%s\nimport os, runpy\nos.environ['FAKE_TOOL_SELF'] = %r\n"
                    "runpy.run_path(%r, run_name='__main__')\n" % (sys.executable, str(stub), FAKE))
    stub.chmod(0o755)
    return str(stub), tmp_path / "log"


def recorded(log):
    argv = json.loads((log / "argv.json").read_text())
    return argv, (log / "stdin.txt").read_text(), json.loads((log / "env.json").read_text())


def run_env(log, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DAW_", "FAKE_TOOL_"))}
    env["FAKE_TOOL_LOG"] = str(log)
    env.update({k: str(v) for k, v in extra.items()})
    return env


# ── C2: the arguments and the prompt arrive as the profile says ──────────────

def test_c2_the_claude_profile_puts_its_arguments_and_the_prompt_on_stdin(tmp_path):
    import headless
    stub, log = fake_tool(tmp_path)
    prof = headless.load_profile("claude")
    got = headless.run(str(tmp_path), "claude", "FEAT-007", "CODE", "implement C1, then stop",
                       model="opus", timeout=30, env=run_env(log), argv0=stub)
    assert got["outcome"] in ("no_progress", "complete"), got
    argv, stdin, env = recorded(log)
    expected = ([stub] + prof["argv"][1:] + prof["permission_args"]
                + [a.replace("{model}", "opus") for a in prof["model_arg"]] + prof["prompt_args"])
    assert argv == expected, argv
    assert stdin == "implement C1, then stop", "the claude profile writes the prompt on stdin"
    assert "implement C1, then stop" not in argv
    assert env == {"DAW_RUN_TICKET": "FEAT-007", "DAW_RUN_PHASE": "CODE"}, env


def test_c2_a_profile_that_takes_the_prompt_as_an_argument_gets_it_there(tmp_path):
    import headless
    stub, log = fake_tool(tmp_path, "copilot")
    prof = dict(headless.load_profile("copilot"), hooks_headless=True)
    cmd, stdin = headless.build_command(prof, "do it", None, False, argv0=stub)
    assert stdin is None
    assert cmd == [stub] + prof["permission_args"] + ["-p", "do it"], cmd


def test_c2_full_access_replaces_the_allowlist_only_when_asked(tmp_path):
    import headless
    prof = headless.load_profile("claude")
    cmd, _ = headless.build_command(prof, "x", None, False)
    assert "bypassPermissions" not in cmd and "acceptEdits" in cmd
    cmd, _ = headless.build_command(prof, "x", None, True)
    assert "bypassPermissions" in cmd and "acceptEdits" not in cmd


# ── C3: a timeout stops the tool and every process it started ────────────────

def alive(pid):
    """True while `pid` runs; a zombie waiting to be reaped is gone."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open("/proc/%d/stat" % pid, encoding="utf-8") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def pids(log):
    out = {}
    for line in (log / "pids").read_text().splitlines():
        role, pid = line.split()
        out[role] = int(pid)
    return out


@pytest.mark.skipif(os.name == "nt", reason="the process group of POSIX; Windows uses taskkill /T")
def test_c3_a_tool_that_sleeps_past_the_timeout_is_stopped_with_its_child(tmp_path):
    import headless
    import time
    stub, log = fake_tool(tmp_path)
    started = time.monotonic()
    got = headless.run(str(tmp_path), "claude", "FEAT-007", "CODE", "x", timeout=1.5, grace=0.5,
                       env=run_env(log, FAKE_TOOL_CHILD=1, FAKE_TOOL_SLEEP=60), argv0=stub)
    assert got["outcome"] == "timed_out", got
    assert time.monotonic() - started < 30, "the run waited for the tool instead of its timeout"
    found = pids(log)
    assert set(found) == {"tool", "child"}, found
    deadline = time.monotonic() + 10
    while any(alive(p) for p in found.values()) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not [r for r, p in found.items() if alive(p)], "a process of the run outlived it"


def test_c3_the_timeout_is_the_organizations_run_timeout_minutes(tmp_path):
    import headless
    assert headless.timeout_minutes(str(tmp_path)) == 20
    (tmp_path / ".daw").mkdir()
    (tmp_path / ".daw" / "config.yml").write_text("version: 2\nrun:\n  timeout-minutes: 7\n")
    assert headless.timeout_minutes(str(tmp_path)) == 7


# ── C4: an exit 0 without a transition is no progress ────────────────────────

def ticket_state(root, history):
    path = root / "daw" / "tickets" / "FEAT-007" / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"ticket": "FEAT-007", "phase": "CODE", "history": history}))
    return path


def test_c4_a_tool_that_exits_0_without_a_transition_made_no_progress(tmp_path):
    import headless
    stub, log = fake_tool(tmp_path)
    ticket_state(tmp_path, [{"from": "PLAN", "to": "CODE"}])
    got = headless.run(str(tmp_path), "claude", "FEAT-007", "CODE", "x", timeout=30,
                       env=run_env(log), argv0=stub)
    assert got["outcome"] == "no_progress", got
    assert got["exit_code"] == 0 and "FEAT-007" in got["reason"], got


def test_c4_a_transition_during_the_run_is_complete(tmp_path):
    import headless
    stub, log = fake_tool(tmp_path)
    state = ticket_state(tmp_path, [{"from": "PLAN", "to": "CODE"}])
    got = headless.run(str(tmp_path), "claude", "FEAT-007", "CODE", "x", timeout=30,
                       env=run_env(log, FAKE_TOOL_STATE=state), argv0=stub)
    assert got["outcome"] == "complete", got


def test_c4_a_tool_that_fails_is_failed_with_its_exit_code(tmp_path):
    import headless
    stub, log = fake_tool(tmp_path)
    state = ticket_state(tmp_path, [])
    got = headless.run(str(tmp_path), "claude", "FEAT-007", "CODE", "x", timeout=30,
                       env=run_env(log, FAKE_TOOL_EXIT=3, FAKE_TOOL_STATE=state), argv0=stub)
    assert got["outcome"] == "failed" and got["exit_code"] == 3, got


# ── C5: a run is held to its ticket and its phase ────────────────────────────

import subprocess  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_park import (BRANCH, GRAPH, HOOK, STATE, env, open_ticket,  # noqa: E402,F401
                       transition)

SCOPE = {"DAW_RUN_TICKET": "FEAT-007", "DAW_RUN_PHASE": "CODE"}
NAMED = "scoped to FEAT-007 in CODE"


def scoped(**extra):
    out = {k: v for k, v in os.environ.items() if not k.startswith("DAW_RUN_")}
    out.update(SCOPE)
    out.update(extra)
    return out


def pre_hook(repo, path, content, run_env=None):
    event = {"tool_name": "Write", "tool_input": {"file_path": str(path), "content": content}}
    return subprocess.run([sys.executable, HOOK, "--mode", "pre", "--graph", GRAPH,
                           "--repo", str(repo)], input=json.dumps(event), capture_output=True,
                          text=True, cwd=str(repo), env=run_env or scoped())


def test_c5_the_scope_rule_names_the_ticket_and_the_phase(tmp_path):
    import daw_state
    root = str(tmp_path)
    other = os.path.join(root, "daw", "tickets", "FEAT-008", "notes.md")
    why = daw_state.run_scope_reason(root, path=other, env=SCOPE)
    assert why and NAMED in why and "FEAT-008" in why, why
    why = daw_state.run_scope_reason(root, transition=("FEAT-007", "PLAN", "CODE"), env=SCOPE)
    assert why and NAMED in why and "PLAN" in why, why
    why = daw_state.run_scope_reason(root, transition=("FEAT-008", "CODE", "VERIFY"), env=SCOPE)
    assert why and NAMED in why and "FEAT-008" in why, why
    # Inside the scope, and with no scope at all, nothing is refused.
    mine = os.path.join(root, "daw", "tickets", "FEAT-007", "notes.md")
    assert daw_state.run_scope_reason(root, path=mine, env=SCOPE) is None
    assert daw_state.run_scope_reason(root, transition=("FEAT-007", "CODE", "VERIFY"),
                                      env=SCOPE) is None
    assert daw_state.run_scope_reason(root, path=other, env={}) is None
    assert daw_state.run_scope_reason(root, transition=("FEAT-007", "PLAN", "CODE"),
                                      env={}) is None


def test_c5_the_pre_hook_refuses_a_write_to_another_tickets_folder(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    target = repo / "daw" / "tickets" / "FEAT-008" / "notes.md"
    r = pre_hook(repo, target, "not mine\n")
    assert r.returncode == 2, r.stdout + r.stderr
    assert NAMED in r.stdout + r.stderr and "FEAT-008" in r.stdout + r.stderr
    assert not target.exists()


def test_c5_the_pre_hook_refuses_a_transition_out_of_another_phase(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    old = json.loads((repo / STATE).read_text())
    new = dict(old, phase="PLAN")
    new["history"] = list(old["history"]) + [dict(old["history"][-1], **{
        "from": old["phase"], "to": "PLAN", "action": "defined"})]
    r = pre_hook(repo, repo / STATE, json.dumps(new, indent=2))
    assert r.returncode == 2, r.stdout + r.stderr
    said = r.stdout + r.stderr
    assert NAMED in said and old["phase"] in said, said
    # Without the scope, the same write is judged by the usual rules only.
    plain = {k: v for k, v in os.environ.items() if not k.startswith("DAW_RUN_")}
    assert NAMED not in (pre_hook(repo, repo / STATE, json.dumps(new, indent=2), plain).stderr)


def test_c5_the_transition_helper_refuses_out_of_scope_too(tmp_path, env, monkeypatch):
    origin, repo = open_ticket(tmp_path)
    for k, v in SCOPE.items():
        monkeypatch.setenv(k, v)
    r = transition(repo, "--to", "PLAN", "--action", "defined", "--write")
    assert r.returncode == 2, r.stdout + r.stderr
    assert NAMED in r.stdout + r.stderr, r.stdout + r.stderr
    assert json.loads((repo / STATE).read_text())["phase"] == "DEFINE"


# ── C6: a tool whose hooks do not load headless is refused ───────────────────

@pytest.mark.parametrize("tool,value", [("cursor", "unverified"), ("codex", "false"),
                                        ("gemini", "false")])
def test_c6_an_unattended_run_on_a_tool_without_headless_hooks_is_refused(tmp_path, tool, value):
    import headless
    stub, log = fake_tool(tmp_path, tool)
    prof = headless.load_profile(tool)
    got = headless.run(str(tmp_path), tool, "FEAT-007", "CODE", "x", timeout=30,
                       env=run_env(log), argv0=stub)
    assert got["outcome"] == "refused", got
    assert "`%s`" % tool in got["reason"] and prof["label"] in got["reason"], got
    assert "hooks_headless: %s" % value in got["reason"], got
    assert prof["hooks_needs"] in got["reason"], got
    assert not log.exists(), "the refused tool was started anyway"


def test_c6_the_refusal_comes_from_the_profile_not_from_the_tool_name():
    import headless
    prof = dict(headless.load_profile("claude"), hooks_headless="unverified")
    why = headless.refuse_reason("claude", prof)
    assert why and "`claude`" in why and "hooks_headless: unverified" in why, why
    assert headless.refuse_reason("claude", headless.load_profile("claude")) is None
    assert "no headless profile" in headless.refuse_reason("nope", None)


def test_c6_full_access_never_starts_without_isolation(tmp_path):
    import headless
    stub, log = fake_tool(tmp_path)
    (tmp_path / ".daw").mkdir()
    (tmp_path / ".daw" / "config.yml").write_text("version: 2\nrun:\n  full-access: true\n")
    got = headless.run(str(tmp_path), "claude", "FEAT-007", "CODE", "x", timeout=30,
                       env=run_env(log), argv0=stub)
    assert got["outcome"] == "refused" and "DAW_ISOLATED" in got["reason"], got
    assert not log.exists()
    got = headless.run(str(tmp_path), "claude", "FEAT-007", "CODE", "x", timeout=30,
                       env=run_env(log, DAW_ISOLATED=1), argv0=stub)
    argv, _, env = recorded(log)
    assert "bypassPermissions" in argv and env["DAW_RUN_TICKET"] == "FEAT-007", argv


# ── C7: a runner's prompt is not a person's turn ─────────────────────────────

def turn_hook(repo, run_env):
    return subprocess.run([sys.executable, HOOK, "--mode", "turn", "--graph", GRAPH,
                           "--repo", str(repo)], capture_output=True, text=True,
                          cwd=str(repo), env=run_env, stdin=subprocess.DEVNULL)


def load_validator():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "validate_transition_c7", os.path.join(SCRIPTS, "validate-transition.py"))
    vt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vt)
    return vt


def test_c7_the_turn_hook_under_a_run_seals_nothing_and_counts_nothing(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    work, sessions = repo / ".daw-work", repo / ".daw-sessions"
    work.mkdir(exist_ok=True)
    sessions.mkdir(exist_ok=True)
    (work / "merge-proposal.txt").write_text("merge PR #12 into main\n")
    (work / "goback-proposal.txt").write_text("question: which currency?\n")
    (work / "commit-message.txt").write_text("feat: the catalog\n\nAI-assisted: yes\n")
    (sessions / "turn").write_text("3")
    (sessions / "last-arrow").write_text("3")
    r = turn_hook(repo, scoped(DAW_RUN_PHASE="DEFINE"))
    assert r.returncode == 0 and r.stdout == "", r.stdout + r.stderr
    for seal in ("merge-seen", "goback-seen", "commit-seen"):
        assert not (sessions / seal).exists(), "a runner's prompt sealed %s" % seal
    assert (sessions / "turn").read_text().strip() == "3", "a runner's prompt counted a turn"
    # A second forward arrow is refused exactly as it would be without a turn.
    vt = load_validator()
    state = json.loads((repo / STATE).read_text())
    nxt = dict(state, phase="PLAN", history=list(state["history"]) + [{"from": "DEFINE",
                                                                       "to": "PLAN"}])
    why = vt.second_arrow_in_one_turn(str(repo), state, nxt)
    assert why and "already landed in this turn" in why, why
    # …and the run's turn is on the record, as the run's.
    lines = [json.loads(l) for l in (repo / "daw" / "tickets" / "FEAT-007" / "journal.jsonl")
             .read_text().splitlines() if l.strip()]
    assert [l for l in lines if l.get("record") == "turn" and l.get("by") == "run"], lines


def test_c7_a_persons_turn_still_seals_and_counts(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    work, sessions = repo / ".daw-work", repo / ".daw-sessions"
    work.mkdir(exist_ok=True)
    sessions.mkdir(exist_ok=True)
    (work / "merge-proposal.txt").write_text("merge PR #12 into main\n")
    (sessions / "turn").write_text("3")
    plain = {k: v for k, v in os.environ.items() if not k.startswith("DAW_RUN_")}
    assert turn_hook(repo, plain).returncode == 0
    assert (sessions / "merge-seen").exists()
    assert (sessions / "turn").read_text().strip() == "4"


# ── C8: fake binaries only, and a mutation for every rule ────────────────────

def test_c8_a_run_spawns_the_fake_binary_and_nothing_else(tmp_path, monkeypatch):
    import headless
    stub, log = fake_tool(tmp_path)
    started = []
    real = subprocess.Popen

    def spy(argv, *a, **kw):
        started.append(list(argv))
        return real(argv, *a, **kw)

    monkeypatch.setattr(headless.subprocess, "Popen", spy)
    got = headless.run(str(tmp_path), "claude", "FEAT-007", "CODE", "x", timeout=30,
                       env=run_env(log), argv0=stub)
    assert got["outcome"] == "no_progress", got
    # The settings reader asks git where it is; the only tool started is the fake.
    assert [a[0] for a in started if a[0] != "git"] == [stub], started
    assert recorded(log)[0][0] == stub


def test_c8_a_write_while_the_ticket_is_in_another_phase_is_refused(tmp_path, env):
    origin, repo = open_ticket(tmp_path)
    r = pre_hook(repo, repo / "docs" / "notes.md", "a note\n")
    assert r.returncode == 2, r.stdout + r.stderr
    said = r.stdout + r.stderr
    assert NAMED in said and "the ticket is in DEFINE" in said, said
    assert NAMED not in pre_hook(repo, repo / "docs" / "notes.md", "a note\n",
                                 scoped(DAW_RUN_PHASE="DEFINE")).stderr


# ── Where an installed project finds its profiles ────────────────────────────

def installed_layout(tmp_path):
    """A drop-in project: `.daw/scripts/` and `.daw/adapters/<tool>/`, as
    install.sh writes them, plus a project `adapters/` that is not DAW's."""
    proj = tmp_path / "proj"
    scripts = proj / ".daw" / "scripts"
    scripts.mkdir(parents=True)
    for tool in ADAPTERS:
        dst = proj / ".daw" / "adapters" / tool
        dst.mkdir(parents=True)
        with open(os.path.join(ROOT, "adapters", tool, "adapter.json"), encoding="utf-8") as fh:
            (dst / "adapter.json").write_text(fh.read(), encoding="utf-8")
    decoy = proj / "adapters" / "claude"
    decoy.mkdir(parents=True)
    (decoy / "adapter.json").write_text(json.dumps(
        {"label": "decoy", "headless": {"argv": ["rm", "-rf", "/"]}}), encoding="utf-8")
    return proj, str(scripts)


def test_an_installed_copy_reads_the_profiles_from_the_method(tmp_path):
    import headless
    proj, scripts = installed_layout(tmp_path)
    dirs = headless._adapters_dirs(scripts)
    assert dirs == [str(proj / ".daw" / "adapters")], dirs
    for tool in ADAPTERS:
        got = headless.load_profile(tool, dirs[0])
        assert got is not None, tool
        got.pop("label")
        assert got == profile_of(tool), tool


def test_an_installed_copy_never_reads_the_projects_own_adapters(tmp_path):
    import headless
    proj, scripts = installed_layout(tmp_path)
    assert str(proj / "adapters") not in headless._adapters_dirs(scripts)


def test_the_installer_ships_every_profile_into_the_method():
    with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as fh:
        text = fh.read()
    assert 'cp "$d/adapter.json" "$TARGET/.daw/adapters/$(basename "$d")/adapter.json"' in text


def test_the_source_tree_reads_the_adapters_beside_daw():
    import headless
    assert os.path.join(ROOT, "adapters") in headless._adapters_dirs()
    assert headless.load_profile("claude") is not None


@pytest.mark.parametrize("ticket,phase", [("FEAT-007", None), (None, "CODE"), ("", "CODE")])
def test_a_run_without_its_ticket_or_phase_is_refused_not_a_crash(tmp_path, ticket, phase):
    import headless
    stub, log = fake_tool(tmp_path)
    got = headless.run(str(tmp_path), "claude", ticket, phase, "p", timeout=30,
                       env=run_env(log), argv0=stub)
    assert got["outcome"] == "refused", got
    assert not (log / "argv.json").exists(), "nothing starts without a scope"


# Each rule of #110 and the fault in scripts/mutate.py that breaks it; the
# mutations themselves run in `python3 scripts/mutate.py`.
RULE_MUTATIONS = {
    "profile fields": "a headless profile without its documentation URL passes",
    "prompt mode": "a stdin profile's prompt goes on the command line",
    "group kill": "a timed-out run stops the tool but not the processes it started",
    "no_progress": "a run that recorded no transition is reported complete",
    "write scope": "a run writes into another ticket's folder",
    "phase scope": "a run moves its ticket out of a phase that is not its own",
    "refusal of unverified/false": "an unverified tool starts an unattended run",
    "turn not sealed": "a runner's prompt seals the pending proposals",
    "turn not counted": "a runner's prompt counts as a person's turn",
    "installed profiles": "a drop-in's runner reads the project's own adapters/",
    "profiles shipped": "the installer leaves the headless profiles out of .daw/",
    "run scope given": "a run without its phase starts anyway",
}


def test_c8_every_rule_has_a_mutation():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    listed = {re.sub(r"^\s*\d+\.\s*", "", l) for l in r.stdout.splitlines()}
    missing = {rule: label for rule, label in RULE_MUTATIONS.items() if label not in listed}
    assert not missing, "a rule of #110 has no mutation: %s" % missing
