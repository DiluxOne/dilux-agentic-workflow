#!/usr/bin/env bash
# Hook Stop — DAW.
#
# The agent's turn ended. Records the moment in .daw-sessions/last-activity so
# the next UserPromptSubmit can say how long the person took to answer (the
# human wait `daw report` shows; docs/MEASURING.md).
#
# Decides nothing, prints nothing and fails OPEN in every direction: a Stop hook
# that blocked or printed would keep the agent talking, and a wait that went
# unrecorded costs one figure in a report.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$HERE/lib/guard.sh"
daw_guard

DAW="$(daw_method)" || exit 0
command -v python3 >/dev/null 2>&1 || exit 0
[ -f "$DAW/scripts/hook-gate.py" ] || exit 0

python3 "$DAW/scripts/hook-gate.py" --mode stop \
  --state "${CLAUDE_PROJECT_DIR}/.daw-state.json" \
  --graph "$DAW/rules/transition-graph.json" \
  --repo "${CLAUDE_PROJECT_DIR}" >/dev/null 2>&1 </dev/null || true
exit 0
