"""A FEATURE, a FIX or a QUICK-FIX opened before #259, for the tests that need one.

A ticket opened with one of the old tiers keeps its path until it closes, and a
later version of the method may stop opening them. To stand in for "opened
before the update", `leave_classify` takes the one edge out of CLASSIFY with
`transition.py` from a copy of the method in which no tier is retired: the two
places that retire one (`RETIRED_TIERS` of the validator and `RETIRED` of
`daw_tickets.py`) are empty there. Nothing in the product switches anything.
Everything after that edge runs on the method as it is.
"""
import ast
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIERS = ("FEATURE", "FIX", "QUICK-FIX")
RETIRES = (("validate-transition.py", "RETIRED_TIERS"), ("daw_tickets.py", "RETIRED"))


def set_table(path, name, value):
    """Write `name = value` in place of the module-level assignment of `name`."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    node = [n for n in ast.parse(text).body if isinstance(n, ast.Assign)
            and [getattr(t, "id", None) for t in n.targets] == [name]]
    assert len(node) == 1, "%s no longer has its one `%s`" % (path, name)
    lines = text.splitlines(keepends=True)
    lines[node[0].lineno - 1:node[0].end_lineno] = ["%s = %r\n" % (name, value)]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(lines))


def legacy_method(tmp_path, source=None):
    """A copy of `daw/` (or of `source`) where no tier is retired."""
    dest = os.path.join(str(tmp_path), "daw-before-259")
    if not os.path.isdir(dest):
        shutil.copytree(source or os.path.join(ROOT, "daw"), dest,
                        ignore=shutil.ignore_patterns("__pycache__"))
        for script, name in RETIRES:
            set_table(os.path.join(dest, "scripts", script), name, {})
    return dest


def legacy_argv(tmp_path, source=None):
    """What runs that copy's `transition.py`, before its own arguments."""
    dest = legacy_method(tmp_path, source)
    return (os.path.join(dest, "scripts", "transition.py"),
            "--graph", os.path.join(dest, "rules", "transition-graph.json"))


def leave_classify(tmp_path, repo, tier, ticket, *args, source=None):
    """`ticket` out of CLASSIFY as it left it before #259; its state.

    `repo` holds it in CLASSIFY. `args` are the edge's own: `--title`,
    `--branch-name`, `--action`."""
    assert tier in TIERS, tier
    r = subprocess.run([sys.executable, *legacy_argv(tmp_path, source), "--to", "DEFINE",
                        "--tier", tier, "--ticket", ticket, *args, "--write"],
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    path = os.path.join(str(repo), "daw", "tickets", ticket, "state.json")
    with open(path, encoding="utf-8") as fh:
        state = json.load(fh)
    assert state["tier"] == tier and "graph" not in state, state
    assert not any("graph" in e for e in state["history"]), state["history"]
    return state
