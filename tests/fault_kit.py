"""A small tree `scripts/mutate.py` runs whole in a second (#233).

The real runner, its readers and the suite's own machinery (`--unit`, the pins,
`ok` and `bad`), over a product of a few flags, two units of checks and one test
file. Everything that looks at the product writes who it is, and the flags it
saw, to a log outside the tree, so a test can say what ran in the mutated copy.
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLAGS = ("a", "b", "c", "d")
UNITS = {"alpha": [("a", "the flag a is broken"), ("b", "the flag b is broken: $SEEN")],
         "beta": [("c", "the flag c is broken")]}
TESTS = '''import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def flags(who):
    seen = open(os.path.join(HERE, "product", "flags.txt")).read().split()
    with open(os.environ["KIT_LOG"], "a") as fh:
        fh.write("%s %s\\n" % (who, " ".join(seen)))
    return seen


def test_a():
    assert "a=1" in flags("test_a")


def test_b():
    assert "b=1" in flags("test_b")
'''


def fault(flag, value="0"):
    """The source of the edit that breaks FLAG."""
    return 'edit("product/flags.txt", "%s=1", "%s=%s")' % (flag, flag, value)


def test_line(label, test):
    return "\t".join((label, "test", "tests/test_flags.py::" + test))


def check_line(label, unit, text):
    return "\t".join((label, "check", unit, text))


def list_source(faults):
    return "MUTATIONS = [\n%s]\n" % "".join("    (%r,\n     %s),\n" % f for f in faults)


def with_list(text, faults):
    """TEXT, a `mutate.py`, with FAULTS, (description, source of the fault), for its list."""
    start = text.index("MUTATIONS = [\n")
    return text[:start] + list_source(faults) + text[text.index("\n]\n", start) + 3:]


def _between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


def suite_source(units):
    with open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8") as fh:
        real = fh.read()
    body = ["#!/usr/bin/env bash", "set -uo pipefail",
            'SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"',
            _between(real, "# ── totals: begin ──", "# ── totals: end ──"),
            'FAILS=0; CHECKS=0; FAILED_NAMES=""',
            _between(real, "ok()   {", "skip() {"),
            'SUITE_SHARDS="$SELF/scripts/suite_shards.py"',
            _between(real, "# ── units: begin ──", "# ── units: end ──"),
            'SEEN="$(tr "\\n" " " < "$SELF/product/flags.txt")"']
    for k, (unit, checks) in enumerate(units.items()):
        body.append("%sif unit %s; then" % ("fi\n" if k else "", unit))
        body.append('echo "%s $SEEN" >> "$KIT_LOG"' % unit)
        for flag, text in checks:
            body.append('case " $SEEN" in *" %s=1 "*) ok "%s holds" ;; *) bad "%s" ;; esac'
                        % (flag, flag, text))
    return "\n".join(body + ["fi", "", "# ── The units' account ──", "settle_units",
                             "exit $(( FAILS > 0 ))", ""])


def write(tree, rel, text):
    path = os.path.join(str(tree), rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(tree, rel):
    with open(os.path.join(str(tree), rel), encoding="utf-8") as fh:
        return fh.read()


def make(tmp_path, faults, lines=(), units=None):
    """The tree, with FAULTS for its list and LINES in `catchers.d/1.txt`."""
    tree = tmp_path / "tree"
    units = units or UNITS
    with open(os.path.join(ROOT, "scripts", "mutate.py"), encoding="utf-8") as fh:
        write(tree, "scripts/mutate.py", with_list(fh.read(), faults))
    for name in ("catchers.py", "suite_shards.py", "suite_totals.py"):
        shutil.copy(os.path.join(ROOT, "scripts", name), str(tree / "scripts" / name))
    write(tree, "scripts/verify_install.sh", suite_source(units))
    write(tree, "scripts/totals.d/base.txt", "mutations %d\n%s" % (
        len(faults), "".join("checks %s %d\n" % (u, len(c)) for u, c in units.items())))
    write(tree, "scripts/suite_costs.txt", "run seed:kit\n%stest tests/test_flags.py 0.20\n"
          % "".join("unit %s 0.40\n" % u for u in units))
    if lines:
        write(tree, "scripts/catchers.d/1.txt", "# the kit's lines\n" + "\n".join(lines) + "\n")
    write(tree, "tests/test_flags.py", TESTS)
    write(tree, "product/flags.txt", "".join("%s=1\n" % f for f in FLAGS))
    return tree


def log_of(tree):
    return os.path.join(os.path.dirname(str(tree)), "ran.log")


def run(tree, *argv, **env):
    """`mutate.py ARGV` in TREE. The log starts empty."""
    open(log_of(tree), "w").close()
    full = {k: v for k, v in os.environ.items()
            if k not in ("GITHUB_BASE_REF", "DAW_STOP_ON_FIRST_FAILURE")}
    full.update(KIT_LOG=log_of(tree), **env)
    if full.get("PYTHONPATH"):
        full["PYTHONPATH"] = os.pathsep.join(os.path.abspath(p) for p in
                                             full["PYTHONPATH"].split(os.pathsep) if p)
    return subprocess.run([sys.executable, os.path.join(str(tree), "scripts", "mutate.py"), *argv],
                          cwd=str(tree), capture_output=True, text=True, timeout=300, env=full,
                          stdin=subprocess.DEVNULL)


def ran(tree, injected):
    """Who looked at the product, in copies with a fault or in copies with none."""
    with open(log_of(tree), encoding="utf-8") as fh:
        rows = [ln.split() for ln in fh]
    return [r[0] for r in rows if any(not f.endswith("=1") for f in r[1:]) == injected]


def git(tree, *argv):
    out = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                          "commit.gpgsign=false", "-C", str(tree), *argv],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def commit(tree, message="change"):
    git(tree, "add", "-A")
    git(tree, "commit", "-q", "--allow-empty", "-m", message)


def base_branch(tree):
    """Everything so far is the branch `base`, and what comes next is the change."""
    git(tree, "init", "-q", "-b", "base")
    write(tree, ".gitignore", "__pycache__/\n")
    commit(tree, "base")
    git(tree, "checkout", "-q", "-b", "change")


def every_fault_applies(root=ROOT, env=None):
    """`mutate.py --check-anchors` on the tree at ROOT: every fault finds what it breaks.

    Not asked in a copy `mutate.py` made, which leaves `.git` out: the fault under
    test has just replaced its own anchor there, so this would go red for every
    fault of the list and hand each one a kill no check earned. Says whether it
    asked. No other test asks it of the tree.
    """
    if not os.path.exists(os.path.join(str(root), ".git")):
        return False
    r = subprocess.run([sys.executable, os.path.join(str(root), "scripts", "mutate.py"),
                        "--check-anchors"], cwd=str(root), capture_output=True, text=True,
                       timeout=300, env=env)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    return True
