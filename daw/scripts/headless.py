#!/usr/bin/env python3
"""How a run starts an agent tool without a person (#110).

Each adapter's `adapter.json` carries a `headless` profile: the command, where
the prompt goes, the permission arguments, the full-access arguments, how a
model is named, whether DAW's hooks load headless and the documentation that
says so (`adapters/adapter.schema.md`). This module starts a tool from it, and
`daw run` (#112) and the worker (#113) call it; it has no command line of its
own.

- `refuse_reason` refuses a tool whose hooks do not load headless
  (`hooks_headless: false` or `unverified`): an unattended run without hooks
  is an agent nothing judges.
- `build_command` puts the profile's arguments and the prompt where the
  profile says. The tool's "skip all permissions" flag is added only when
  the organization sets `run.full-access: true` and the operator stated
  isolation with `DAW_ISOLATED=1` (`daw_worker.full_access_allowed`).
- `run` starts the tool in its own process group with `DAW_RUN_TICKET` and
  `DAW_RUN_PHASE` in its environment, which every hook then holds the run to,
  stops the whole group on timeout (`run.timeout-minutes`), and says what
  came of it: `complete` (the ticket's history grew), `no_progress`,
  `timed_out`, `failed` (with the exit code), `stopped` (its `should_stop`
  asked for it) or `refused`. With `capture`, the tool's output comes back
  in the result instead of going to this process's own.

The command is an argument list and never goes through a shell; the profile
comes from the method's own adapters (never the project's), never from the prompt. Standard
library only, like every script the hooks run.
"""
import json
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)

FIELDS = ("argv", "prompt", "prompt_args", "permission_args", "full_access_args",
          "model_arg", "hooks_headless", "hooks_needs", "source")
RUN_TICKET = "DAW_RUN_TICKET"
RUN_PHASE = "DAW_RUN_PHASE"
RUN_BLOCK = "DAW_RUN_BLOCK"
TIMEOUT_KEY = "run.timeout-minutes"
TIMEOUT_DEFAULT = 20
# How long the group has between SIGTERM and SIGKILL.
GRACE_SECONDS = 5


INSTALLED_METHOD = ".daw"


def _adapters_dirs(here=HERE):
    """Where the profiles are. A drop-in install has them in the method,
    `.daw/adapters/<tool>/adapter.json` (install.sh copies them there), and
    looks nowhere else: the project's own `adapters/` is the project's, and a
    file there must never supply the command a run executes. The source tree
    and a plugin keep `daw/` and `adapters/` side by side."""
    method = os.path.dirname(here)
    own = os.path.join(method, "adapters")
    if os.path.basename(method) == INSTALLED_METHOD:
        return [own]
    return [own, os.path.join(os.path.dirname(method), "adapters")]


def load_recipe(tool, adapters=None):
    """`tool`'s `adapter.json`, from the method's own adapters; None when the
    tool has none. `load_profile` and `daw_models` (#115) read it from here."""
    if not isinstance(tool, str) or not tool or "/" in tool or "\\" in tool or ".." in tool:
        return None
    for base in ([adapters] if adapters else _adapters_dirs()):
        path = os.path.join(base, tool, "adapter.json")
        try:
            with open(path, encoding="utf-8") as fh:
                recipe = json.load(fh)
        except (OSError, ValueError):
            continue
        return recipe if isinstance(recipe, dict) else None
    return None


def load_profile(tool, adapters=None):
    """The `headless` profile of `tool`'s `adapter.json`, with its `label`
    added; None when the tool has no adapter or no profile."""
    recipe = load_recipe(tool, adapters) or {}
    prof = recipe.get("headless")
    return dict(prof, label=recipe.get("label") or tool) if isinstance(prof, dict) else None


def refuse_reason(tool, profile):
    """None when an unattended run may start `tool` with `profile`, else the
    sentence that says why not, naming the tool."""
    if not isinstance(profile, dict):
        return "DAW: `%s` has no headless profile in its adapter.json, so no run starts it" % tool
    missing = [f for f in FIELDS if f not in profile]
    if missing:
        return ("DAW: the headless profile of `%s` lacks %s, so no run starts it"
                % (tool, ", ".join(missing)))
    hooks = profile.get("hooks_headless")
    if hooks is not True:
        shown = {False: "false", True: "true"}.get(hooks, str(hooks))
        return ("DAW: `%s` (`%s`): hooks do not load headless (`hooks_headless: %s`): %s. An "
                "unattended run would have no gates, so it is refused (%s)."
                % (profile.get("label") or tool, tool, shown,
                   profile.get("hooks_needs") or "not documented", profile.get("source") or ""))
    return None


def build_command(profile, prompt, model=None, full_access=False, argv0=None):
    """`(argv, stdin)`: the command that starts a run of `profile` with
    `prompt`, and the text for its standard input (None when the prompt is an
    argument). `full_access` puts `full_access_args` in the place of
    `permission_args`; `argv0` replaces the binary (a test's fake tool)."""
    argv = list(profile["argv"])
    if argv0:
        argv[0] = argv0
    argv += list(profile["full_access_args"] if full_access else profile["permission_args"])
    if model:
        argv += [a.replace("{model}", model) for a in profile["model_arg"]]
    if profile["prompt"] == "arg":
        argv += [prompt if a == "{prompt}" else a for a in profile["prompt_args"]]
        return argv, None
    argv += list(profile["prompt_args"])
    return argv, prompt


def timeout_minutes(root):
    """`run.timeout-minutes` as the settings resolve it for `root`, or the
    default when they set none or cannot be read."""
    try:
        import daw_config
        data = daw_config.load(root)
    except Exception as why:                                  # noqa: BLE001
        if isinstance(why, ask.CouldNotAsk):
            ask.notice("the run's time limit could not be read, so it is the default, %d minutes"
                       % TIMEOUT_DEFAULT, why)
        return TIMEOUT_DEFAULT
    value = ((data or {}).get("run") or {}).get("timeout-minutes")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return TIMEOUT_DEFAULT


def _full_access(root, env):
    """True when the run starts the tool in its widest mode: the organization
    sets `run.full-access: true` and `daw_worker.full_access_allowed` agrees."""
    try:
        import daw_config
        data = daw_config.load(root)
    except Exception:                                         # noqa: BLE001
        return False, None
    if ((data or {}).get("run") or {}).get("full-access") is not True:
        return False, None
    import daw_worker
    ok, why = daw_worker.full_access_allowed(root, env)
    return ok, why


def history_length(root, ticket):
    """How many arrows the ticket's state records; 0 when it has none."""
    try:
        import daw_state
        with open(daw_state.ticket_path(root, ticket), encoding="utf-8") as fh:
            history = json.load(fh).get("history")
    except Exception:                                         # noqa: BLE001
        return 0
    return len(history) if isinstance(history, list) else 0


def kill_group(proc, grace=GRACE_SECONDS):
    """Stop `proc` and every process it started: SIGTERM to its group, then,
    after `grace` seconds, SIGKILL to it (`taskkill /T /F` on Windows)."""
    if os.name == "nt":                                       # pragma: no cover
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       capture_output=True, check=False)
        proc.wait()
        return
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = proc.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except OSError:
        pass
    deadline = time.monotonic() + grace
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    # Once more, to the whole group, whether the leader went or not: a child
    # that ignored SIGTERM outlives its parent otherwise.
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        pass
    proc.wait()


def _result(outcome, exit_code=None, reason=None, output=None):
    out = {"outcome": outcome, "exit_code": exit_code, "reason": reason}
    if output is not None:
        out["output"] = output
    return out


def _watch(proc, stdin, timeout, should_stop, poll, grace, tool):
    """Wait for `proc` the way `run` does under `should_stop` or `capture`:
    `communicate` in slices of `poll` seconds, asking `should_stop` between
    them. `(result or None, stdout, stderr)`: a result when the run was
    stopped or timed out, None when the process ended by itself."""
    deadline = time.monotonic() + timeout
    pending = stdin
    while True:
        left = deadline - time.monotonic()
        wait = min(left, poll) if should_stop else left
        try:
            out, err = proc.communicate(input=pending, timeout=max(0.01, wait))
            return None, out, err
        except subprocess.TimeoutExpired:
            pending = None              # what was not sent yet, communicate keeps
        if time.monotonic() >= deadline:
            kill_group(proc, grace)
            out, err = _drain(proc, grace)
            return _result("timed_out", reason="DAW: the run of `%s` passed its %d seconds "
                           "and was stopped with every process it started"
                           % (tool, timeout)), out, err
        why = should_stop() if should_stop else None
        if why:
            kill_group(proc, grace)
            out, err = _drain(proc, grace)
            return _result("stopped", reason=why), out, err


def _drain(proc, grace):
    """What a stopped process left in its pipes, without waiting on a
    descendant that escaped its group and still holds them."""
    try:
        return proc.communicate(timeout=grace)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None, None


def run(root, tool, ticket, phase, prompt, model=None, timeout=None, env=None, argv0=None,
        grace=GRACE_SECONDS, should_stop=None, capture=False, poll=2, block=None,
        settings=None):
    """Start `tool` headless on `ticket` in `phase` with `prompt`, in `root`,
    and wait for it. `timeout` is in seconds (default `run.timeout-minutes`);
    `env` is the environment to start from (the process's by default).
    Returns `{outcome, exit_code, reason}`.

    `should_stop` (#112), a callable, is asked every `poll` seconds while the
    tool runs: when it returns a reason, the tool's whole process group is
    stopped and the outcome is `stopped`, with that reason. `capture` sends
    the tool's standard output and error to pipes instead of this process's,
    and the result then carries them as `output: {stdout, stderr}`. Without
    either, the tool is started and waited for exactly as before.

    `block` (#118) is the number of the spec's block this run implements or
    reviews: it goes in the environment as `DAW_RUN_BLOCK`, and the hooks hold
    the run to that block's files. `settings` is the checkout the timeout and
    `run.full-access` are read from (`root` when not given): a block runs in a
    detached worktree, and its settings are the ones its ticket recorded."""
    for name, value in (("ticket", ticket), ("phase", phase)):
        if not isinstance(value, str) or not value:
            return _result("refused", reason="DAW: a run needs its %s, and got %r, so it "
                           "does not start" % (name, value))
    profile = load_profile(tool)
    why = refuse_reason(tool, profile)
    if why:
        return _result("refused", reason=why)
    base = dict(os.environ if env is None else env)
    settings = settings or root
    full, why = _full_access(settings, base)
    if why:
        return _result("refused", reason="DAW: %s" % why)
    argv, stdin = build_command(profile, prompt, model, full, argv0)
    base[RUN_TICKET] = ticket
    base[RUN_PHASE] = phase
    if block is not None:
        base[RUN_BLOCK] = str(block)
    if timeout is None:
        timeout = timeout_minutes(settings) * 60
    before = history_length(root, ticket)
    kwargs = {}
    if os.name == "nt":                                       # pragma: no cover
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    if capture:
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
    try:
        proc = subprocess.Popen(argv, cwd=root, env=base, text=True,
                                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                **kwargs)
    except OSError as err:
        return _result("failed", reason="DAW: `%s` could not start: %s" % (argv[0], err))
    output = None
    if should_stop is None and not capture:
        try:
            proc.communicate(input=stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_group(proc, grace)
            return _result("timed_out", reason="DAW: the run of `%s` passed its %d seconds and "
                           "was stopped with every process it started" % (tool, timeout))
    else:
        ended, out, err = _watch(proc, stdin, timeout, should_stop, poll, grace, tool)
        if capture:
            output = {"stdout": out or "", "stderr": err or ""}
        if ended is not None:
            if output is not None:
                ended["output"] = output
            return ended
    if proc.returncode != 0:
        return _result("failed", proc.returncode,
                       "DAW: `%s` exited with %d" % (tool, proc.returncode), output)
    if history_length(root, ticket) > before:
        return _result("complete", 0, output=output)
    return _result("no_progress", 0, "DAW: `%s` exited without recording a transition of %s"
                   % (tool, ticket), output)
