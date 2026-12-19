"""A DISCOVERY ticket opened before #160, for the tests that need one.

No new ticket enters DISCOVERY any more (`/daw-explore` took its place), and
one already open goes on and closes by its own rules. To stand in for "opened
before the update", `legacy_transition` runs `transition.py` from a copy of
the method in which the validator does not refuse the entry: the one edge
CLASSIFY → DISCOVERY is taken the way it was before. Everything after it runs
on the method as it is.
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFUSAL = "    _check_retired_tier(appended, skip_edges)\n"


def legacy_method(tmp_path):
    """A copy of `daw/` whose validator lets a ticket enter DISCOVERY, and its
    graph with the edge it had."""
    import json
    dest = os.path.join(str(tmp_path), "daw-before-160")
    if not os.path.isdir(dest):
        shutil.copytree(os.path.join(ROOT, "daw"), dest,
                        ignore=shutil.ignore_patterns("__pycache__"))
        vt = os.path.join(dest, "scripts", "validate-transition.py")
        with open(vt, encoding="utf-8") as fh:
            text = fh.read()
        assert REFUSAL in text, "the refusal moved: update tests/legacy_discovery.py"
        with open(vt, "w", encoding="utf-8") as fh:
            fh.write(text.replace(REFUSAL, ""))
        graph = os.path.join(dest, "rules", "transition-graph.json")
        with open(graph, encoding="utf-8") as fh:
            g = json.load(fh)
        g["tiers"]["DISCOVERY"]["CLASSIFY->DISCOVERY"] = {"gates": []}
        with open(graph, "w", encoding="utf-8") as fh:
            json.dump(g, fh, indent=2)
    return dest


def legacy_transition(tmp_path, repo, *args):
    """`transition.py *args` as the method ran it before #160."""
    dest = legacy_method(tmp_path)
    return subprocess.run([sys.executable, os.path.join(dest, "scripts", "transition.py"),
                           "--graph", os.path.join(dest, "rules", "transition-graph.json"),
                           *args], capture_output=True, text=True, cwd=str(repo))
