# Legacy state: tickets opened before #102

Since #102 a ticket's state lives on its own branch, in `daw/tickets/<ID>/state.json`, written
and committed by `transition.py` ([`state.instructions.md`](../daw/rules/state.instructions.md)).
Before that, every repository kept one state file at its root, `.daw-state.json`, gitignored. This
page is the one place in the documentation that names that file.

## What happens to a ticket opened before the update

- **It keeps its file until it closes.** A `.daw-state.json` whose phase is not `IDLE` is an open
  legacy ticket. The resolver (`daw/scripts/daw_state.py`) returns it before anything else, and
  every hook judges it by the rules it started under: the IDLE template and invariant, the
  multi-ticket history with its IDLE resets, and the cross-ticket replay of receipts against the
  journal.
- **Its pause and resume use `.daw-paused/`**, as they always did. A ticket on its branch never
  does: it pauses by committing its folder and leaving its branch.
- **No new ticket starts beside it.** `IDLE → CLASSIFY` is refused in a checkout whose legacy
  ticket is open. Close it (or pause it) first.
- **Its proof stays where it is** (#103): receipts in `.daw-sessions/`, its journal in
  `.daw-journal.jsonl`, the recorded config in `.daw-sessions/config-<ticket>.json` and the
  evidence in `.daw-work/`. A ticket on its branch keeps all of them in `daw/tickets/<ID>/`.
- **Nothing is migrated.** Once the legacy ticket reaches `IDLE`, the file is left where it is; a
  legacy file at `IDLE`, or an empty one, is ignored by the resolver, and the next ticket starts on
  its own branch.

## What stays ignored

The `.gitignore` block that `install.sh` and the session start write keeps ignoring
`.daw-state.json`, `.daw-paused/`, `.daw-sessions/`, `.daw-work/` and `.daw-journal.jsonl`. It
never ignores `daw/tickets/`: that folder is committed on each ticket's branch and reaches the
default branch with its pull request.

## Where the name may appear

`tests/test_state_literal.py` fails when `.daw-state.json` is written as a literal in a shipped file
(`daw/`, `adapters/`, `skills/`, `agents/`, `docs/`, `install.sh`, `uninstall.sh`) outside
`daw/scripts/daw_state.py`, `daw/scripts/migrate_legacy.py`, this page and the lines marked
`daw:legacy-state` (the `.gitignore` entries). Anything else asks the resolver.
