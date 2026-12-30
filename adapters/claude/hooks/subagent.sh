#!/usr/bin/env bash
# Hook PreToolUse / PostToolUse on the subagent call (Agent, formerly Task) — DAW.
#
#   subagent.sh start   before the call
#   subagent.sh end     after it
#
# Journals a `subagent` record (name, start or end, moment, and the model of its
# role) so `daw report` can say how many times each subagent ran, for how long
# and on which model (docs/MEASURING.md).
#
# Before the call it prints the call's own input with the role's model set (#115,
# `updatedInput`), and nothing when DAW chose none. Separate from the write gate,
# and never a refusal or an approval: it exits 0 whatever happens, and a run that
# went unrecorded costs one figure in a report.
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

OUT="$(python3 "$DAW/scripts/hook-gate.py" --mode subagent --event "$EVENT" --tool claude \
  --graph "$DAW/rules/transition-graph.json" \
  --repo "${CLAUDE_PROJECT_DIR}" <<<"$STDIN_JSON" 2>/dev/null)" || exit 0
if [ "$EVENT" = "start" ] && [ -n "$OUT" ]; then
  printf '%s\n' "$OUT"
fi
exit 0
