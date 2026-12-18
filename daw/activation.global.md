# DAW — Dilux Agentic Workflow (plugin install)

DAW is installed globally as an OpenCode plugin, so it governs THIS repo — the
one you are working in — even though no DAW files live here. This repo is a
normal project repo, not DAW's own; the method's files live with the plugin.

Before answering, run the Boot Sequence of the orchestrator, resolved repo-first:

- If this repo has `.daw/orchestrator.md`, read **that one** — the repo's copy
  always wins over the plugin's.
- Otherwise read `~/.config/opencode/daw/orchestrator.md`.

It is a strict state machine: it decides what you are allowed to do based on the
phase recorded in `daw/tickets/<ID>/state.json` on the ticket's branch. No state file means
IDLE — no ticket is open on this branch: work that touches the repo starts
by CLASSIFYING it into a ticket, not by writing code.
