"""A fake agent CLI for #110: it records how it was started and does what it is told.

The tests point `headless.run(..., argv0=<a stub that runs this>)` at it, so no
real tool and no model is ever started. What it does comes from its
environment, never from its arguments (those are what is being recorded):

- `FAKE_TOOL_LOG`: a directory. It writes `argv.json` (its arguments, after
  the path it was started as: `FAKE_TOOL_SELF` when a stub set it),
  `stdin.txt` (what arrived on standard input), `env.json` (the `DAW_RUN_*`
  variables it saw) and appends one line per process to `pids`.
- `FAKE_TOOL_CHILD=1`: it starts a child that sleeps, and records its pid.
- `FAKE_TOOL_SLEEP=<seconds>`: it sleeps that long before it exits.
- `FAKE_TOOL_STATE=<path>`: it appends one entry to that state file's
  `history`, the way a transition would.
- `FAKE_TOOL_EXIT=<code>`: its exit code (0 by default).

For `daw run` (#112), which starts it from `PATH` in the ticket's checkout,
with `DAW_RUN_TICKET` and `DAW_RUN_PHASE` set:

- `FAKE_TOOL_PRINT=<text>`: it writes that text to its standard output.
- `FAKE_TOOL_WRITE=<path>=<text>`: it writes that text to that file of the
  checkout, as a change of the ticket's work.
- `FAKE_TOOL_PARK=arrow|commit|merge`: it asks for approval with
  `daw park <ticket> --approval <what>`, as the prompt says.
- `FAKE_TOOL_TRANSITION=next`: it moves the ticket to the next phase, the way
  the transition helper leaves the state (`phase` and one `history` entry),
  only when nothing has parked it: the gates are not what it fakes.
- `FAKE_TOOL_TOUCH_STOP=1`: it creates `.daw-stop` in the checkout, then
  sleeps (`FAKE_TOOL_SLEEP`, 60 seconds by default) until it is stopped.

For the blocks of a spec, several at once (#118): with `FAKE_TOOL_BLOCKS=<dir>`,
a run whose environment names a block does only what `<dir>/plan.json` says of
it, `{"<N>": {"attempts": [{...}], "verifier": [...], "arch": [...]}}`:

- It appends `{block, role, head, cwd, …, prompt, feedback, patch}` to
  `<dir>/starts.jsonl`, one line per start.
- As the implementer, its k-th attempt (the last one, past the end) writes the
  files of `write` (`{path: text}`), runs `daw test red <N>` first when `red`
  is set, waits for `<dir>/go-<N>` when `hold` is set, and prints `print`. It
  waits longer than any test does (`FAKE_TOOL_HOLD=<seconds>` says how long),
  and fails when nobody lets it go: it never goes on by itself.
- As a reviewer, it writes the files of its `write`, and its k-th verdict is
  the line it ends with: `<role>: PASS — fine` when the plan has none.

For the model per role (#115), in a project with DAW installed for Claude Code:

- `FAKE_TOOL_HOOKED_WRITE=<path>=<text>`: it writes that text to that file as
  its `Write` tool, and runs the project's `PostToolUse` hooks on it.
- `FAKE_TOOL_AGENT=<name>`: it starts that subagent as its `Agent` tool: it
  runs the project's own `PreToolUse` hooks, applies the `updatedInput` they
  print, appends `{asked, said, input}` to `agents.jsonl` (the call, what the
  hooks printed and the input the subagent starts with), and then runs the
  `PostToolUse` hooks, naming `FAKE_TOOL_RESOLVED` as the model that ran.
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import live  # noqa: E402


def main():
    log = os.environ.get("FAKE_TOOL_LOG")
    if os.environ.get("FAKE_TOOL_ROLE") == "child":
        with open(os.path.join(log, "pids"), "a", encoding="utf-8") as fh:
            fh.write("child %d\n" % os.getpid())
        time.sleep(float(os.environ.get("FAKE_TOOL_SLEEP") or 60))
        return 0
    data = sys.stdin.read() if not sys.stdin.isatty() else ""
    if log:
        os.makedirs(log, exist_ok=True)
        with open(os.path.join(log, "argv.json"), "w", encoding="utf-8") as fh:
            json.dump([os.environ.get("FAKE_TOOL_SELF", sys.argv[0])] + sys.argv[1:], fh)
        with open(os.path.join(log, "stdin.txt"), "w", encoding="utf-8") as fh:
            fh.write(data)
        with open(os.path.join(log, "env.json"), "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in os.environ.items() if k.startswith("DAW_RUN_")}, fh)
        with open(os.path.join(log, "pids"), "a", encoding="utf-8") as fh:
            fh.write("tool %d\n" % os.getpid())
    if os.environ.get("FAKE_TOOL_CHILD") == "1":
        env = dict(os.environ, FAKE_TOOL_ROLE="child")
        subprocess.Popen([sys.executable, os.path.abspath(__file__)], env=env,
                         stdin=subprocess.DEVNULL)
        # The child has written its pid before the parent goes to sleep.
        for _ in range(200):
            with open(os.path.join(log, "pids"), encoding="utf-8") as fh:
                if "child" in fh.read():
                    break
            time.sleep(0.02)
    state = os.environ.get("FAKE_TOOL_STATE")
    if state:
        with open(state, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc.setdefault("history", []).append({"from": "CODE", "to": "VERIFY"})
        with open(state, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
    if os.environ.get("FAKE_TOOL_BLOCKS") and os.environ.get("DAW_RUN_BLOCK"):
        run_block(os.environ["FAKE_TOOL_BLOCKS"], os.environ["DAW_RUN_BLOCK"], data)
    else:
        run_actions()
    if os.environ.get("FAKE_TOOL_SLEEP"):
        time.sleep(float(os.environ["FAKE_TOOL_SLEEP"]))
    return int(os.environ.get("FAKE_TOOL_EXIT") or 0)


def run_block(folder, block, prompt):
    """One run of a block (#118), as its implementer or one of its reviewers."""
    role = {"implementer": "implementer", "module verifier": "verifier",
            "architecture auditor": "arch"}[
                re.match(r"You are DAW's ([a-z ]+) \(", prompt).group(1)]
    with open(os.path.join(folder, "plan.json"), encoding="utf-8") as fh:
        plan = json.load(fh).get(block) or {}
    log = os.path.join(folder, "starts.jsonl")
    seen = sum(1 for one in live.records(log) if (one["block"], one["role"]) == (block, role))
    named = re.search(r"Read why in (\S+) first", prompt)
    feedback = None
    if named:
        with open(named.group(1), encoding="utf-8") as fh:
            feedback = fh.read()
    patch = re.search(r"`(\S+\.patch)`", feedback or "")
    if patch:
        with open(patch.group(1), encoding="utf-8") as fh:
            patch = fh.read()
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()
    line = json.dumps({"block": block, "role": role, "head": head, "cwd": os.getcwd(),
                       "branch": os.environ.get("DAW_BRANCH"), "argv": sys.argv[1:],
                       "project": os.environ.get("CLAUDE_PROJECT_DIR"),
                       "pwd": os.environ.get("PWD"), "prompt": prompt, "feedback": feedback,
                       "patch": patch})
    # In one write: another block's run may be writing its own line.
    with open(log, "ab", buffering=0) as fh:
        fh.write((line + "\n").encode("utf-8"))
    if role != "implementer":
        for path, text in (plan.get("write") or {}).items():
            put(path, text)
        said = plan.get(role) or []
        print(said[min(seen, len(said) - 1)] if said else "%s: PASS \u2014 fine" % role)
        return
    steps = plan.get("attempts") or [{}]
    step = steps[min(seen, len(steps) - 1)]
    if step.get("red"):
        for path, text in step["write"].items():
            if path.startswith("tests/"):
                put(path, text)
        subprocess.run([sys.executable, DAW, "test", "red", block], check=True,
                       stdin=subprocess.DEVNULL)
    for path, text in (step.get("write") or {}).items():
        put(path, text)
    held = float(os.environ.get("FAKE_TOOL_HOLD") or live.FOREVER)
    deadline = time.monotonic() + held
    while step.get("hold") and not os.path.exists(os.path.join(folder, "go-%s" % block)):
        if time.monotonic() > deadline:
            sys.exit("block %s was held for %s seconds and no test let it go" % (block, held))
        time.sleep(0.05)
    print(step.get("print") or "Done: the block's files are written.")


def put(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


ORDER = ("CLASSIFY", "DEFINE", "PLAN", "CODE", "VERIFY", "CLOSEOUT")
DAW = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                   "daw", "scripts", "daw.py")


def project_hooks(event, tool, tool_input, **more):
    """What the project's hooks on `event` print for this call of `tool`: the
    commands of `.claude/settings.json` whose matcher takes it, each run with
    the event on its standard input, as Claude Code runs them."""
    with open(os.path.join(".claude", "settings.json"), encoding="utf-8") as fh:
        blocks = json.load(fh)["hooks"].get(event, [])
    envelope = json.dumps(dict({"hook_event_name": event, "cwd": os.getcwd(),
                                "tool_name": tool, "tool_input": tool_input}, **more))
    said = []
    for block in blocks:
        if not re.fullmatch(block.get("matcher") or ".*", tool):
            continue
        for hook in block["hooks"]:
            r = subprocess.run(["bash", "-c", hook["command"]], input=envelope, text=True,
                               capture_output=True,
                               env=dict(os.environ, CLAUDE_PROJECT_DIR=os.getcwd()))
            if r.returncode:
                sys.exit("the fake tool's %s hook refused %s: %s" % (event, tool, r.stderr))
            said.append(r.stdout)
    return "".join(said)


def start_agent(name):
    asked = {"description": "the block", "prompt": "line one\nl\u00ednea dos \u2705",
             "subagent_type": name}
    said = project_hooks("PreToolUse", "Agent", asked)
    given = json.loads(said) if said.strip() else {}
    started = (given.get("hookSpecificOutput") or {}).get("updatedInput", asked)
    with open(os.path.join(os.environ["FAKE_TOOL_LOG"], "agents.jsonl"), "a",
              encoding="utf-8") as fh:
        fh.write(json.dumps({"asked": asked, "said": said, "input": started}) + "\n")
    project_hooks("PostToolUse", "Agent", started,
                  tool_response={"status": "completed",
                                 "resolvedModel": os.environ.get("FAKE_TOOL_RESOLVED")})


def run_actions():
    """What `daw run`'s tests ask of it (#112), in the checkout it runs in."""
    ticket = os.environ.get("DAW_RUN_TICKET")
    if os.environ.get("FAKE_TOOL_PRINT"):
        sys.stdout.write(os.environ["FAKE_TOOL_PRINT"] + "\n")
        sys.stdout.flush()
    if os.environ.get("FAKE_TOOL_WRITE"):
        path, _, text = os.environ["FAKE_TOOL_WRITE"].partition("=")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    if os.environ.get("FAKE_TOOL_HOOKED_WRITE"):
        path, _, text = os.environ["FAKE_TOOL_HOOKED_WRITE"].partition("=")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        project_hooks("PostToolUse", "Write", {"file_path": os.path.abspath(path),
                                               "content": text + "\n"})
    if os.environ.get("FAKE_TOOL_AGENT"):
        start_agent(os.environ["FAKE_TOOL_AGENT"])
    if os.environ.get("FAKE_TOOL_PARK") and ticket:
        subprocess.run([sys.executable, DAW, "park", ticket, "--approval",
                        os.environ["FAKE_TOOL_PARK"], "--repo", "."], check=True,
                       stdin=subprocess.DEVNULL)
    if os.environ.get("FAKE_TOOL_TRANSITION") == "next" and ticket:
        path = os.path.join("daw", "tickets", ticket, "state.json")
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        if not doc.get("parked"):
            src = doc["phase"]
            dst = ORDER[ORDER.index(src) + 1]
            doc["phase"] = dst
            doc.setdefault("history", []).append({
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "from": src,
                "to": dst, "action": "the fake tool's arrow", "ticket": ticket,
                "tier": doc.get("tier"),
                **{k: doc[k] for k in ("graph", "steps") if doc.get(k) is not None}})
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
    if os.environ.get("FAKE_TOOL_TOUCH_STOP") == "1":
        open(".daw-stop", "w").close()
        time.sleep(float(os.environ.get("FAKE_TOOL_SLEEP") or 60))


if __name__ == "__main__":
    sys.exit(main())
