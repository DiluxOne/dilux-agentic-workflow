#!/usr/bin/env bash
# DAW — cursor · session start: materialize the state and boot the pipeline.
set -uo pipefail

REPO="$([ -n "${CURSOR_PROJECT_DIR:-}" ] && printf "%s" "$CURSOR_PROJECT_DIR" || git rev-parse --show-toplevel 2>/dev/null || pwd)"
# Repo first, plugin second — the order every adapter resolves in. A `.daw/` in
# the project is the copy the user can read and edit, so it wins; under a plugin
# there is none, and a hook that looks only there allows every write it was
# installed to judge while the skills load and the pipeline looks installed.
PLUGIN_ROOT="${DAW_PLUGIN_ROOT:-${CURSOR_PLUGIN_ROOT:-}}"
DAW="$REPO/.daw"
if [ ! -f "$DAW/scripts/session-boot.py" ] && [ -n "$PLUGIN_ROOT" ] && [ -d "$PLUGIN_ROOT/daw" ]; then
  DAW="$PLUGIN_ROOT/daw"
fi
BOOT="$DAW/scripts/session-boot.py"
[ -f "$BOOT" ] || exit 0
command -v python3 >/dev/null 2>&1 || exit 0

IN="$(cat 2>/dev/null || true)"
SID="$(printf '%s' "$IN" | python3 -c "
import json,sys
try: print(json.load(sys.stdin).get('conversation_id') or '')
except Exception: print('')" 2>/dev/null || true)"
[ -n "$SID" ] || SID="cursor-$$"

exec python3 "$BOOT" --repo "$REPO" --session-id "$SID" --format cursor --method "$DAW" \
  --tool cursor --measures '{"human_wait": false, "subagents": false, "model": false}'
