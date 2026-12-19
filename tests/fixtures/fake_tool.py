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
"""
import json
import os
import subprocess
import sys
import time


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
    if os.environ.get("FAKE_TOOL_SLEEP"):
        time.sleep(float(os.environ["FAKE_TOOL_SLEEP"]))
    return int(os.environ.get("FAKE_TOOL_EXIT") or 0)


if __name__ == "__main__":
    sys.exit(main())
