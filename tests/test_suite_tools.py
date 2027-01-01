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


# ── C4: with no right to the system's folders, in the user's, and the rest finds it ─

FOUND = " yaml pytest claude"


def test_c4_the_checks_that_follow_find_what_went_to_the_users_folder(tree):
    out, log = run(tree, CI="true")
    assert out.returncode == 0, out.stdout + out.stderr
    assert not os.listdir(tree / "system"), "something was written to the system's folder"
    assert sorted(os.listdir(tree / "home" / ".local")) == ["bin", "site"]
    assert len(checks(log)) >= 9 and all(line.endswith(FOUND) for line in checks(log)), log


def test_c4_what_python_can_take_in_its_own_folder_goes_there(tree):
    out, log = run(tree, CI="true", FAKE_ROOT="1")
    assert out.returncode == 0, out.stdout + out.stderr
    assert sorted(os.listdir(tree / "system")) == ["pytest", "yaml"]
    assert all(line.endswith(FOUND) for line in checks(log)), log


def test_c4_a_folder_the_user_chose_is_the_one_used(tree):
    chosen = tree / "chosen"
    out, log = run(tree, CI="true", PYTHONUSERBASE=str(chosen))
    assert out.returncode == 0, out.stdout + out.stderr
    assert sorted(os.listdir(chosen)) == ["bin", "site"] and not os.listdir(tree / "home")
    assert all(line.endswith(FOUND) for line in checks(log)), log


def test_c4_nothing_in_the_users_folder_hides_a_tool_of_the_machine(tree):
    write(tree / "home" / ".local" / "bin" / "python3", "#!/bin/sh\nexit 1\n", 0o755)
    out, _log = run(tree, CI="true")
    assert out.returncode == 0, out.stdout + out.stderr


@pytest.mark.parametrize("present", [(), ALL], ids=["installed", "already there"])
def test_c4_the_steps_that_follow_in_github_actions_are_told_the_folder(tree, present):
    have(tree, *present)
    told = {"GITHUB_PATH": tree / "path", "GITHUB_ENV": tree / "env"}
    for path in told.values():
        path.write_text("before\n")
    out, _log = run(tree, "bash", SCRIPT, **{k: str(v) for k, v in told.items()})
    assert out.returncode == 0, out.stdout + out.stderr
    base = tree / "home" / ".local"
    assert told["GITHUB_PATH"].read_text() == "before\n%s\n" % (base / "bin")
    assert told["GITHUB_ENV"].read_text() == "before\nPYTHONUSERBASE=%s\n" % base


# ── C5: an install that fails stops it there, and says which tool ─────────────

@pytest.mark.parametrize("how", ["FAKE_FAILS", "FAKE_EMPTY"], ids=["fails", "leaves no tool"])
@pytest.mark.parametrize("n", [0, 1, 2], ids=["pyyaml", "pytest", "claude"])
def test_c5_an_install_that_fails_names_the_tool_and_no_check_runs(tree, n, how):
    listed = tools()
    _installer, package, version, asks = listed[n]
    out, log = run(tree, CI="true", **{how: package})
    assert out.returncode != 0, out.stdout
    assert checks(log) == [], log
    assert len(asked(log)) == n + 1, "it went on after the failure: %s" % log
    last = [line for line in out.stderr.splitlines() if line.startswith("suite_tools.sh: ")]
    assert len(last) == 1 and asks in last[0] and "%s %s" % (package, version) in last[0], out.stderr


def test_c5_with_no_installer_it_names_the_tool_too(tree):
    (tree / "bin" / "npm").unlink()
    out, log = run(tree, CI="true")
    assert out.returncode != 0 and checks(log) == [], log
    assert "suite_tools.sh: claude " in out.stderr, out.stderr


def test_c5_the_steps_that_follow_are_told_nothing(tree):
    out, _log = run(tree, "bash", SCRIPT, FAKE_FAILS="pytest", GITHUB_ENV=str(tree / "env"))
    assert out.returncode == 1 and not (tree / "env").exists()
