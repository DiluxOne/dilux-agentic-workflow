#!/usr/bin/env bash
# suite_tools.sh — what the suite needs and a CI runner may lack, in one list
# (#270). `make pre-pr` runs it first when `CI` is set, and so does each job of
# verify.yml that runs the suite; neither installs any of these by itself.
#
#   bash scripts/suite_tools.sh
#
# Why each is here: without pytest the fast layer over the enforcement core does
# not run, without pyyaml nothing reads the agents' frontmatter, and without the
# Claude CLI no manifest is checked against the real schema. Each was once a
# skip summed into "N/N passed", so none of them had ever run in CI. A skip
# fails the run now, which makes these installs load-bearing.
#
# It is for a runner, never for a person's machine: there, the suite says what
# is missing.
set -euo pipefail

# A line per tool: what installs it, its package, its fixed version, and the
# module or the command the suite asks for. Nothing moves a version but a person
# editing it here.
TOOLS='
pip pyyaml 6.0.5 yaml
pip pytest 9.2.0 pytest
npm @anthropic-ai/claude-code 2.1.358 claude
'

# One folder the user can write to, for what cannot go to the system's. Its
# `bin/` is last on the PATH, so nothing in it hides a tool of the machine.
BASE="${PYTHONUSERBASE:-$HOME/.local}"
export PYTHONUSERBASE="$BASE" PATH="$PATH:$BASE/bin"

present() {  # <installer> <the module or the command>
  case "$1" in
    pip) python3 -c "import $2" >/dev/null 2>&1 ;;
    npm) command -v "$2" >/dev/null 2>&1 ;;
  esac
}

install() {  # <installer> <package> <version>
  case "$1" in
    # No --user: pip writes to Python's own folder when it can (setup-python, a
    # virtual environment, where --user is refused) and by itself to the user's
    # when it cannot. The variable lets it, for this command alone, on a Python
    # the system manages.
    pip) PIP_BREAK_SYSTEM_PACKAGES=1 python3 -m pip install --quiet "$2==$3" ;;
    npm) npm install --global --prefix "$BASE" "$2@$3" ;;
  esac
}

while read -r INSTALLER PACKAGE VERSION ASKED; do
  [ -n "$INSTALLER" ] || continue
  # Any version that is there will do: only what is missing is installed.
  if present "$INSTALLER" "$ASKED"; then continue; fi
  printf 'suite tools: installing %s (%s %s)\n' "$ASKED" "$PACKAGE" "$VERSION"
  # Asked again after: an install that exits 0 and leaves no tool has failed.
  if ! install "$INSTALLER" "$PACKAGE" "$VERSION" </dev/null || ! present "$INSTALLER" "$ASKED"; then
    printf 'suite_tools.sh: %s is missing and could not be installed (%s %s, with %s), so nothing else ran\n' \
      "$ASKED" "$PACKAGE" "$VERSION" "$INSTALLER" >&2
    exit 1
  fi
done <<< "$TOOLS"

# What runs after this has to look there too. make does it for `make pre-pr`; in
# GitHub Actions each step is a process of its own, and these two files tell them.
# Said even when nothing was installed: a tool may be there because this folder
# has it, and a step that looks for Python's packages elsewhere would not find it.
if [ -n "${GITHUB_PATH:-}" ]; then printf '%s\n' "$BASE/bin" >> "$GITHUB_PATH"; fi
if [ -n "${GITHUB_ENV:-}" ]; then printf 'PYTHONUSERBASE=%s\n' "$BASE" >> "$GITHUB_ENV"; fi
