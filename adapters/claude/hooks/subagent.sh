#!/usr/bin/env bash
# Hook PreToolUse / PostToolUse on the subagent call (Agent, formerly Task) — DAW.
#
#   subagent.sh start   before the call
#   subagent.sh end     after it
#
# Journals a `subagent` record (name, start or end, moment) so `daw report` can
# say how many times each subagent ran and for how long (docs/MEASURING.md).
#
# Separate from the write gate, and never a refusal: it prints nothing, exits 0
# whatever happens, and a run that went unrecorded costs one figure in a report.
set -uo pipefail

EVENT="${1:-start}"
STDIN_JSON="$(cat 2>/dev/null || true)"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$HERE/lib/guard.sh"
daw_guard

DAW="$(daw_method)" || exit 0
command -v python3 >/dev/null 2>&1 || exit 0
[ -f "$DAW/scripts/hook-gate.py" ] || exit 0

python3 "$DAW/scripts/hook-gate.py" --mode subagent --event "$EVENT" \
  --state "${CLAUDE_PROJECT_DIR}/.daw-state.json" \
  --graph "$DAW/rules/transition-graph.json" \
  --repo "${CLAUDE_PROJECT_DIR}" <<<"$STDIN_JSON" >/dev/null 2>&1 || true
exit 0
