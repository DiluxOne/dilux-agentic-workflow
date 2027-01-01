"""What the suite needs and a CI runner may lack is in one list,
`scripts/suite_tools.sh`, and `make pre-pr` installs it first, in CI only (#270).

Nothing here reaches the network: `make pre-pr` runs in a small tree, the real
Makefile and the real script over stand-ins of every check, with a `python3`
(and so its `pip`) and an `npm` that write down what they are asked and install
an empty file. Every stand-in writes down which of the tools it finds.
"""
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join("scripts", "suite_tools.sh")
# A line of the script's list: what installs it, its package, its version, and
# the module or the command the suite asks for.
LINE = re.compile(r"^(pip|npm) (\S+) (\S+) (\S+)$", re.M)
ALL = ["claude", "pytest", "yaml"]

if not shutil.which("make"):
    pytest.skip("make is not installed", allow_module_level=True)

# `python3 -c "import X"` finds what pip put in Python's own folder or in the
# user's; `python3 -m pip install` is pip on a Python the system manages; any
# other call is a check, which says what it finds from another HOME, as the
# tests that give a process one do.
PYTHON = r'''#!/bin/sh
user="${PYTHONUSERBASE:-$HOME/.local}/site"
case "$1" in
  -c) [ -e "$FAKE/system/${2#import }" ] || [ -e "$user/${2#import }" ]; exit ;;
  -m) for spec; do :; done
      echo "$2 $spec" >> "$FAKE/log"
      [ "$2 $3" = "pip install" ] || { echo "not an install: $*" >&2; exit 1; }
      [ "${PIP_BREAK_SYSTEM_PACKAGES:-}" = 1 ] || { echo "externally-managed-environment" >&2; exit 1; }
      case "$spec" in "${FAKE_FAILS:-none}"*) exit 1 ;; "${FAKE_EMPTY:-none}"*) exit 0 ;; esac
      module="${spec%%=*}"; [ "$module" = pyyaml ] && module=yaml
      if [ -n "${FAKE_ROOT:-}" ]; then into="$FAKE/system"; else into="$user"; fi
      mkdir -p "$into" && : > "$into/$module"; exit ;;
esac
found=""
for module in yaml pytest; do
  HOME=/nowhere "$0" -c "import $module" && found="$found $module"
done
command -v claude >/dev/null && found="$found claude"
echo "check $1$found" >> "$FAKE/log"
'''
# Without a prefix npm writes to the system's folder, which only root can.
NPM = r'''#!/bin/sh
for spec; do :; done
echo "npm $spec" >> "$FAKE/log"
[ -z "${PIP_BREAK_SYSTEM_PACKAGES:-}" ] || { echo "pip's permission reached npm" >&2; exit 1; }
prefix=""; global=""; before=""
for arg; do
  [ "$before" = --prefix ] && prefix="$arg"
  case "$arg" in -g|--global) global=yes ;; esac
  before="$arg"
done
[ "$1" = install ] && [ -n "$global" ] || { echo "not a global install: $*" >&2; exit 1; }
case "$spec" in "${FAKE_FAILS:-none}"*) exit 1 ;; "${FAKE_EMPTY:-none}"*) exit 0 ;; esac
[ -n "$prefix" ] || { echo "EACCES: permission denied" >&2; exit 243; }
mkdir -p "$prefix/bin" && echo "#!/bin/sh" > "$prefix/bin/claude" && chmod +x "$prefix/bin/claude"
'''


def script():
    path = os.path.join(ROOT, SCRIPT)
    assert os.path.isfile(path), "there is no %s: nothing installs what the suite needs" % SCRIPT
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def tools():
    """The script's list: [(installer, package, version, what the suite asks for)]."""
    return LINE.findall(script())


def write(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


@pytest.fixture
def tree(tmp_path):
    """The Makefile and the script over stand-ins, on a machine with none of the tools."""
    top = tmp_path / "tree"
    with open(os.path.join(ROOT, "Makefile"), encoding="utf-8") as fh:
        write(top / "Makefile", fh.read())
    write(top / "dx.mk", ".PHONY: pre-pr\n")
    write(top / "scripts" / "verify_install.sh", 'exec python3 "$0"\n')
    if os.path.isfile(os.path.join(ROOT, SCRIPT)):
        write(top / SCRIPT, script())
    for name in ("bash", "sh", "make", "sed", "paste", "mkdir", "chmod"):
        (tmp_path / "bin").mkdir(exist_ok=True)
        os.symlink(shutil.which(name), tmp_path / "bin" / name)
    write(tmp_path / "bin" / "python3", PYTHON, 0o755)
    write(tmp_path / "bin" / "npm", NPM, 0o755)
    for folder in ("home", "system", "tmp"):
        (tmp_path / folder).mkdir()
    (tmp_path / "log").touch()
    return tmp_path


def have(tree, *names):
    """The machine has NAMES already."""
    for name in names:
        if name == "claude":
            write(tree / "bin" / "claude", "#!/bin/sh\n", 0o755)
        else:
            write(tree / "system" / name, "")


def run(tree, *command, **env):
    """COMMAND (`make pre-pr`) in the tree: (its result, the lines of the log)."""
    drop = ("CI", "PYTHONUSERBASE", "OPENCODE_API_KEY", "MAKEFLAGS", "MAKELEVEL", "MFLAGS",
            "PIP_BREAK_SYSTEM_PACKAGES", "GITHUB_PATH", "GITHUB_ENV")
    full = {k: v for k, v in os.environ.items() if k not in drop}
    full.update(PATH=str(tree / "bin"), HOME=str(tree / "home"), TMPDIR=str(tree / "tmp"),
                FAKE=str(tree), **env)
    out = subprocess.run(list(command) or ["make", "pre-pr"], cwd=str(tree / "tree"), env=full,
                         capture_output=True, text=True, timeout=60)
    return out, (tree / "log").read_text().splitlines()


def asked(log):
    return [line for line in log if not line.startswith("check ")]


def checks(log):
    return [line for line in log if line.startswith("check ")]


# ── C1: in CI, each tool that is missing is installed first, at its version ───

def test_c1_the_list_has_each_tool_at_a_fixed_version():
    assert {(i, p, a) for i, p, _v, a in tools()} == {
        ("pip", "pyyaml", "yaml"), ("pip", "pytest", "pytest"),
        ("npm", "@anthropic-ai/claude-code", "claude")}, tools()
    for _installer, package, version, _asked in tools():
        assert re.fullmatch(r"\d+\.\d+\.\d+", version), "%s has no fixed version: %s" % (package, version)


def test_c1_in_ci_each_missing_tool_is_installed_at_its_version_before_the_first_check(tree):
    out, log = run(tree, CI="true")
    want = ["%s %s%s%s" % (i, p, {"pip": "==", "npm": "@"}[i], v) for i, p, v, _a in tools()]
    assert out.returncode == 0, out.stdout + out.stderr
    assert log[:3] == want, log
    assert asked(log) == want, log
    assert log[3].startswith("check scripts/lint_method.py"), log


# ── C2: what is there is left as it is ────────────────────────────────────────

def test_c2_in_ci_with_the_three_present_nothing_is_installed(tree):
    have(tree, *ALL)
    out, log = run(tree, CI="true")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "scripts/suite_tools.sh" in out.stdout, "in CI the script was not asked:\n" + out.stdout
    assert asked(log) == [] and checks(log), log


@pytest.mark.parametrize("missing", ALL)
def test_c2_only_the_one_that_is_missing_is_installed(tree, missing):
    have(tree, *[name for name in ALL if name != missing])
    out, log = run(tree, CI="true")
    assert out.returncode == 0, out.stdout + out.stderr
    package = {asks: p for _i, p, _v, asks in tools()}[missing]
    assert len(asked(log)) == 1 and package in asked(log)[0], log


# ── C3: on a person's machine nothing is installed, and the suite says what is missing ─

@pytest.mark.parametrize("unset", [{}, {"CI": ""}], ids=["not set", "empty"])
def test_c3_with_no_ci_nothing_is_installed(tree, unset):
    script()
    out, log = run(tree, **unset)
    assert out.returncode == 0, out.stdout + out.stderr
    assert SCRIPT not in out.stdout, out.stdout
    assert asked(log) == [] and checks(log), log


def test_c3_the_suite_says_which_one_is_missing(tmp_path):
    # The real suite, one unit at a time: no `claude` on the PATH, and a
    # python3 that sees no package but its own.
    write(tmp_path / "python3", '#!/bin/sh\nexec "%s" -S "$@"\n' % sys.executable, 0o755)
    path = [d for d in os.environ["PATH"].split(os.pathsep)
            if d and not os.path.exists(os.path.join(d, "claude"))]
    drop = ("PYTHONPATH", "DAW_STOP_ON_FIRST_FAILURE")
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env["PATH"] = os.pathsep.join([str(tmp_path)] + path)
    for unit, missing in (("preflight", ("claude is missing", "pyyaml is missing")),
                          ("tests-1", ("pytest is not installed",))):
        out = subprocess.run([shutil.which("bash"), "scripts/verify_install.sh", "--unit", unit],
                             cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        assert out.returncode == 1, out.stdout + out.stderr
        for words in missing:
            assert words in out.stdout, out.stdout + out.stderr
