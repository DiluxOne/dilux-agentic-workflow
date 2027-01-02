"""What the suite needs and a CI runner may lack is in one list,
`scripts/suite_tools.sh`, and `make pre-pr` installs it first, in CI only (#270).

Nothing here reaches the network: `make pre-pr` runs in a small tree, the real
Makefile and the real script over stand-ins of every check, with a `python3`
(and so its `pip`) and an `npm` that write down what they are asked and install
an empty file. Every stand-in writes down which of the tools it finds.
"""
import functools
import importlib.util
import inspect
import itertools
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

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
    return machine(tmp_path)


def machine(tmp_path):
    """The Makefile and the script over stand-ins, on a machine with none of the tools."""
    top = tmp_path / "tree"
    with open(os.path.join(ROOT, "Makefile"), encoding="utf-8") as fh:
        write(top / "Makefile", fh.read())
    # With a recipe, as the real one: it is what makes the order of the
    # prerequisites depend on the version of make.
    write(top / "dx.mk", ".PHONY: pre-pr\npre-pr:\n\t@:\n")
    write(top / "scripts" / "verify_install.sh", 'exec python3 "$0"\n')
    if os.path.isfile(os.path.join(ROOT, SCRIPT)):
        write(top / SCRIPT, script())
    for name in ("bash", "sh", "sed", "paste", "mkdir", "chmod"):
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
    script()
    drop = ("CI", "PYTHONUSERBASE", "OPENCODE_API_KEY", "MAKEFLAGS", "MAKELEVEL", "MFLAGS",
            "PIP_BREAK_SYSTEM_PACKAGES", "GITHUB_PATH", "GITHUB_ENV")
    full = {k: v for k, v in os.environ.items() if k not in drop}
    full.update(PATH=str(tree / "bin"), HOME=str(tree / "home"), TMPDIR=str(tree / "tmp"),
                FAKE=str(tree), **env)
    out = subprocess.run(list(command) or [shutil.which("make"), "pre-pr"], cwd=str(tree / "tree"),
                         env=full, capture_output=True, text=True, timeout=60)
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


def test_c1_the_order_does_not_depend_on_the_version_of_make():
    # The test above runs whichever make is there. macOS's, 3.81, reorders what
    # two rules ask of a target that has a recipe (dx.mk gives `pre-pr` one), and
    # a newer one does not, so on Linux two rules would pass it.
    with open(os.path.join(ROOT, "Makefile"), encoding="utf-8") as fh:
        rules = re.findall(r"^pre-pr\s*:(.*)$", fh.read(), re.M)
    assert len(rules) == 1, "`pre-pr` gets its prerequisites from %d rules: %s" % (len(rules), rules)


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
    # The real suite, one unit alone with its preflight: no `claude` on the PATH,
    # and a python3 that sees no package but its own.
    write(tmp_path / "python3", '#!/bin/sh\nexec "%s" -S "$@"\n' % sys.executable, 0o755)
    path = [d for d in os.environ["PATH"].split(os.pathsep)
            if d and not os.path.exists(os.path.join(d, "claude"))]
    drop = ("PYTHONPATH", "DAW_STOP_ON_FIRST_FAILURE")
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env["PATH"] = os.pathsep.join([str(tmp_path)] + path)
    out = subprocess.run([shutil.which("bash"), "scripts/verify_install.sh", "--unit", "tests-1"],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 1, out.stdout + out.stderr
    for words in ("claude is missing", "pyyaml is missing", "pytest is not installed"):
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


# ── C6: the script's list is the only one ─────────────────────────────────────

def names():
    """Every name one of the tools is installed by, in lower case."""
    found = set()
    for _installer, package, _version, asks in tools():
        package = package.lower()
        found |= {package, package.split("/")[-1], "python3-" + package, "python3-" + asks}
    return found


def own_installs(text):
    """The commands of TEXT, shell, that install one of the tools, whatever
    installs it (pip, npm, brew, a variable of make): after a word that says
    install, a word that is one of their names, its version apart."""
    found = []
    text = re.sub(r"\\\n\s*", " ", text)
    for line in text.splitlines():
        line = re.sub(r"(^|\s)#.*$", "", line)
        for command in re.split(r"&&|\|\||[;|&()`]", line):
            words = [w.strip("'\"") for w in command.split()]
            verbs = [n for n, w in enumerate(words) if w in ("install", "add", "i")]
            after = words[verbs[0] + 1:] if verbs else []
            if any(re.split(r"[=<>~!\[,]|(?<=.)@", w.lower())[0] in names() for w in after):
                found.append(" ".join(command.split()))
    return found


def jobs(root=ROOT):
    yaml = pytest.importorskip("yaml")
    with open(os.path.join(root, ".github", "workflows", "verify.yml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)["jobs"]


def lists_of_their_own(root=ROOT):
    """{file: the commands by which it installs one of the tools itself}."""
    steps = [str(s.get("run") or "") for job in jobs(root).values() for s in job.get("steps") or []]
    with open(os.path.join(root, "Makefile"), encoding="utf-8") as fh:
        found = {"Makefile": own_installs(fh.read()), ".github/workflows/verify.yml":
                 [c for run in steps for c in own_installs(run)]}
    return {name: commands for name, commands in found.items() if commands}


def the_list_is_the_only_one(root=ROOT):
    """The check itself: red, naming each file that installs one of them by itself."""
    found = lists_of_their_own(root)
    assert not found, "; ".join("%s installs by a line of its own, not by %s: %s" % (
        name, SCRIPT, ", ".join(commands)) for name, commands in found.items())


def test_c6_neither_the_workflow_nor_the_makefile_installs_one_by_itself():
    the_list_is_the_only_one()


def test_c6_each_job_that_runs_the_suite_or_the_linter_runs_the_script_first():
    asks = [name for name, job in jobs().items() for s in job.get("steps") or []
            if (s.get("run") or "").strip() == "bash scripts/suite_tools.sh"]
    assert asks == ["prose", "shard"], "the jobs of verify.yml that run %s: %s" % (SCRIPT, asks)
    for name in asks:
        runs = [str(s.get("run") or "") for s in jobs()[name]["steps"]]
        first = next(n for n, run in enumerate(runs) if "scripts/" in run)
        assert SCRIPT in runs[first], "%s runs %r before the tools are there" % (name, runs[first])


@pytest.mark.parametrize("line", [
    "python3 -m pip install --quiet pyyaml pytest",
    "pip3 install 'PyYAML>=6'",
    "pip install \"pytest==9.2.0\"",
    "pip install \\\n  --quiet \\\n  pytest",
    "echo ready && npm install -g @anthropic-ai/claude-code",
    "npm i -g @anthropic-ai/claude-code@2.1.358",
    "sudo apt-get install -y python3-yaml",
    "brew install --cask claude-code",
    "$(PIP) install pytest",
])
def test_c6_a_line_that_installs_one_turns_the_check_red_naming_its_file(tmp_path, line):
    # LINE in a copy of one of the two files: the check the suite runs is red,
    # and names that file and not the other.
    for name in ("Makefile", os.path.join(".github", "workflows", "verify.yml")):
        root = tmp_path / os.path.basename(name)
        for rel in ("Makefile", os.path.join(".github", "workflows", "verify.yml")):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                text = fh.read()
            if rel == name == "Makefile":
                text += "\nmore:\n\t" + line.replace("\n", "\n\t") + "\n"
            elif rel == name:
                text += "  more:\n    steps:\n      - run: |\n          %s\n" % line.replace(
                    "\n", "\n          ")
            write(root / rel, text)
        with pytest.raises(AssertionError) as red:
            the_list_is_the_only_one(str(root))
        named = re.findall(r"(\S+) installs by a line of its own", str(red.value))
        assert named == [name.replace(os.sep, "/")], "%s: %s" % (line, red.value)


@pytest.mark.parametrize("line", [
    "bash scripts/suite_tools.sh",
    "command -v rsync >/dev/null || brew install rsync",
    "python3 -m pytest tests",
    "# pip install pytest is the script's",
    "pip install pytest-xdist",
    "brew install rsync && python3 -m pytest",
])
def test_c6_a_line_that_installs_none_of_them_is_left_alone(line):
    assert own_installs(line) == []


# ── C8: each rule has a fault in scripts/mutate.py, and the test that catches it ─

TOOLS, VERDICT = "tests/test_suite_tools.py::", "tests/test_suite_verdict.py::"
RULES_270 = {
    "#270 list: pytest is not in it":
        TOOLS + "test_c1_the_list_has_each_tool_at_a_fixed_version",
    "#270 list: a version may move by itself":
        TOOLS + "test_c1_the_list_has_each_tool_at_a_fixed_version",
    "#270 install: pip takes whatever is newest":
        TOOLS + "test_c1_in_ci_each_missing_tool_is_installed_at_its_version_before_the_first_check",
    "#270 install: npm takes whatever is newest":
        TOOLS + "test_c1_in_ci_each_missing_tool_is_installed_at_its_version_before_the_first_check",
    "#270 make: the script runs after the first checks":
        TOOLS + "test_c1_in_ci_each_missing_tool_is_installed_at_its_version_before_the_first_check",
    "#270 make: the order is left to the version of make":
        TOOLS + "test_c1_the_order_does_not_depend_on_the_version_of_make",
    "#270 make: nothing is installed in CI":
        TOOLS + "test_c1_in_ci_each_missing_tool_is_installed_at_its_version_before_the_first_check",
    "#270 install: what is there is installed again":
        TOOLS + "test_c2_in_ci_with_the_three_present_nothing_is_installed",
    "#270 make: a person's machine is written to":
        TOOLS + "test_c3_with_no_ci_nothing_is_installed",
    "#270 folder: npm writes to the system's":
        TOOLS + "test_c4_the_checks_that_follow_find_what_went_to_the_users_folder",
    "#270 folder: pip is refused on a Python the system manages":
        TOOLS + "test_c4_the_checks_that_follow_find_what_went_to_the_users_folder",
    "#270 folder: its bin is not on the PATH of the checks":
        TOOLS + "test_c4_the_checks_that_follow_find_what_went_to_the_users_folder",
    "#270 folder: Python looks for it under the HOME of the moment":
        TOOLS + "test_c4_the_checks_that_follow_find_what_went_to_the_users_folder",
    "#270 folder: its bin hides a tool of the machine":
        TOOLS + "test_c4_nothing_in_the_users_folder_hides_a_tool_of_the_machine",
    "#270 folder: its bin hides a tool from the script":
        TOOLS + "test_c4_nothing_in_the_users_folder_hides_a_tool_of_the_machine",
    "#270 folder: the next step's PATH is not told":
        TOOLS + "test_c4_the_steps_that_follow_in_github_actions_are_told_the_folder",
    "#270 folder: the next step's Python is not told":
        TOOLS + "test_c4_the_steps_that_follow_in_github_actions_are_told_the_folder",
    "#270 failure: it goes on":
        TOOLS + "test_c5_an_install_that_fails_names_the_tool_and_no_check_runs",
    "#270 failure: the tool is not named":
        TOOLS + "test_c5_an_install_that_fails_names_the_tool_and_no_check_runs",
    "#270 failure: an install that leaves no tool passes":
        TOOLS + "test_c5_an_install_that_fails_names_the_tool_and_no_check_runs",
    "#270 one list: verify.yml installs one by itself":
        TOOLS + "test_c6_neither_the_workflow_nor_the_makefile_installs_one_by_itself",
    "#270 one list: the Makefile installs one by itself":
        TOOLS + "test_c6_neither_the_workflow_nor_the_makefile_installs_one_by_itself",
    "#270 one list: the prose job does not take it":
        TOOLS + "test_c6_each_job_that_runs_the_suite_or_the_linter_runs_the_script_first",
    "#270 verdict: what failed is not named":
        VERDICT + "test_c7_what_failed_and_what_did_not_run_are_named_right_before_the_counts",
    "#270 verdict: what did not run is not named":
        VERDICT + "test_c7_what_failed_and_what_did_not_run_are_named_right_before_the_counts",
    "#270 verdict: the names come after the counts":
        VERDICT + "test_c7_what_failed_and_what_did_not_run_are_named_right_before_the_counts",
    "#270 verdict: a name brings every line it printed":
        VERDICT + "test_c7_a_name_of_several_lines_gives_its_first",
    "#270 verdict: a list with nothing in it is printed":
        VERDICT + "test_c7_a_run_with_neither_prints_no_list",
    "#270 verdict: a name is read as a second check that failed":
        VERDICT + "test_c7_a_check_named_in_the_verdict_is_not_read_as_a_second_one",
}


# An older fault, anchored on a line #270 took out and aimed at the shard job's
# step: the suite still has to catch it.
AIMED_AGAIN = {
    "CI stops installing the CLI the manifest checks need, so they skip":
        TOOLS + "test_c6_each_job_that_runs_the_suite_or_the_linter_runs_the_script_first",
}
CAUGHT_BY = dict(RULES_270, **AIMED_AGAIN)


@functools.lru_cache(maxsize=None)
def mutate():
    spec = importlib.util.spec_from_file_location(
        "mutate_270", os.path.join(ROOT, "scripts", "mutate.py"))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def test_c8_every_rule_has_a_fault_and_the_line_that_names_the_test_that_catches_it():
    mine = {label for label, _fault in mutate().MUTATIONS if label.startswith("#270 ")}
    assert mine == set(RULES_270), "only in one of the two lists: %s" % (mine ^ set(RULES_270))
    # The reader refuses a line whose test is not in the tree.
    lines = mutate().read_catchers()
    for label, test in CAUGHT_BY.items():
        assert [c.what for c in lines.get(label, ())] == [test], label


# What the tests above read, and the two files they are in.
READ = ("Makefile", ".github/workflows/verify.yml", "scripts/suite_tools.sh",
        "scripts/verify_install.sh", "scripts/suite_shards.py", "scripts/suite_totals.py",
        "scripts/totals.d", "scripts/catchers.py", "scripts/mutate.py",
        "tests/test_suite_tools.py", "tests/test_suite_verdict.py")


def copied(top):
    for rel in READ:
        source, copy = os.path.join(ROOT, rel), top / rel
        copy.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if os.path.isdir(source) else shutil.copyfile)(source, copy)
    return top


def cases(top, test):
    """TEST, `<file>::<name>`, of the copy at TOP, as pytest would call it: a call
    for each of its parameters, each with a folder of its own. The file is loaded
    from the copy, so its ROOT is the copy."""
    path, name = test.split("::")
    spec = importlib.util.spec_from_file_location("%s_%s" % (top.name, name), str(top / path))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    asked_for = getattr(loaded, name)
    marks = [m.args for m in getattr(asked_for, "pytestmark", []) if m.name == "parametrize"]
    for n, values in enumerate(itertools.product(*[values for _names, values in marks])):
        given = dict(zip([names for names, _values in marks], values))
        folder = top / ("case%d" % n)
        folder.mkdir()
        for fixture, build in (("tmp_path", lambda f: f), ("tree", loaded.__dict__.get("machine"))):
            if fixture in inspect.signature(asked_for).parameters:
                given[fixture] = build(folder)
        yield functools.partial(asked_for, **given)


def is_red(top, test):
    for case in cases(top, test):
        try:
            case()
        except AssertionError:
            return True
    return False


def test_c8_each_fault_turns_its_test_red_and_with_no_fault_it_passes(tmp_path):
    # Each fault in a copy of its own, put there as scripts/mutate.py does, and
    # the test its line names, called in that copy. The same tests in copies with
    # no fault, to show that the red is the fault's.
    faults, asked = dict(mutate().MUTATIONS), {}
    for n, (label, test) in enumerate(sorted(CAUGHT_BY.items())):
        top = copied(tmp_path / ("fault%d" % n))
        assert faults[label](str(top)) is None, "the fault no longer applies: " + label
        asked[label] = (top, test)
    for n, test in enumerate(sorted(set(CAUGHT_BY.values()))):
        asked["no fault: " + test] = (copied(tmp_path / ("none%d" % n)), test)
    # Side by side: one after the other they would cost the suite several times
    # the rest of this file, and every fault with no catcher line pays for it.
    with ThreadPoolExecutor(4) as pool:
        red = dict(zip(asked, pool.map(lambda pair: is_red(*pair), asked.values())))
    missed = [label for label in CAUGHT_BY if not red[label]]
    assert not missed, "faults their test does not catch: %s" % missed
    wrong = [label for label in asked if label not in CAUGHT_BY and red[label]]
    assert not wrong, "red in a copy with no fault in it: %s" % wrong
