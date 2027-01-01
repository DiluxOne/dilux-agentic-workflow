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

# One folder the user can write to, for what cannot go to the system's.
BASE="${PYTHONUSERBASE:-$HOME/.local}"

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
  install "$INSTALLER" "$PACKAGE" "$VERSION" </dev/null
done <<< "$TOOLS"
