---
name: daw-status
description: >
  Reads the ticket's state (daw/tickets/<ID>/state.json) and prints a formatted summary of where the pipeline is. Read-only — it
  modifies no file.
  Trigger: /daw-status, available in any DAW phase.
---

# Skill: /daw-status

## Description
Reads `daw/tickets/<ID>/state.json` and prints a formatted summary of the current state. Read-only — it modifies
no file.

## Inputs
- `daw/tickets/<ID>/state.json`
- `docs/daw/prd/` — the directory listing only, to work out what is still unfinished

## Execution Protocol

1. Read `daw/tickets/<ID>/state.json` in full.
2. Derive the artifact paths from the ticket (they are not stored in the state).
3. **Work out the unfinished sub-tickets.** List `docs/daw/prd/`: a file named `prd-{TICKET}{letter}.md`
   is a sub-ticket of a split PRD. It is finished if `history` holds an entry with that `ticket`
   reaching `IDLE` by anything other than a pause. Everything else is still owed. Derived on the
   spot from two things already on disk — nothing about this is stored, and nothing needs to be.
4. Format and print the summary.

## Output Format

```
┌─────────────────────────────────────────────────────────┐
│  /daw-status — Current State                             │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  Phase: [phase]                                          │
│  Tier: [tier or "—"]                                     │
│  Ticket: [ticket] — [title]                              │
│  Tracker: [tracker or "—"]                               │
│  Block: [block or "—"]  (FEAT, during CODE)           │
│  Autonomy: [step-by-step | autopilot]                    │
│                                                          │
│  Gates:                                                  │
│    [✅/⬜] define                                        │
│    [✅/⬜] spec                                          │
│    [✅/⬜] threat                                        │
│    [✅/⬜] tests                                         │
│    [✅/⬜] sast                                          │
│    [✅/⬜] verify                                        │
│    [✅/⬜] commit                                        │
│    [✅/⬜] pr                                            │
│                                                          │
│  (every gate rests on a receipt, git, or the forge —     │
│   `/daw-help` or RATIONALE 16 for which is which)        │
│                                                          │
│  Artifacts (derived from the ticket):                    │
│    PRD:   docs/daw/prd/prd-{ticket}.md                   │
│    Spec:  docs/daw/specs/spec-{ticket}.md                │
│    RCA:   docs/daw/specs/rca-{ticket}.md    (BUG)        │
│    Branch: feat|fix|docs|chore|discovery/{ticket}-name   │
│                                                          │
│  History: [N] transitions recorded                       │
│                                                          │
│  Unfinished sub-tickets of [PARENT]:  (only if any)      │
│    ✅ [TICKET]a — closed                                 │
│    ▶️ [TICKET]b — in progress                            │
│    ⬜ [TICKET]c — PRD written, never run                 │
└─────────────────────────────────────────────────────────┘
```

**Omit that last section entirely when there is no split PRD.** A panel that shows an empty block
every time teaches the reader to skip the place where the answer will eventually be.

Show only the gates the ticket owes (`daw steps <ID>`, and the box `transition.py` prints). The names
are the ones in the transition graphs — `define`, `spec`, `threat`, `tests`, `sast`, `verify`, `commit`, `pr` —
and nothing else is ever written to `gates`: a status panel that prints a gate no edge asks for
stays empty forever and teaches you to ignore the panel. A ticket opened before the types owes every gate of its
path: a QUICK-FIX, `define`, `tests`, `sast`, `commit` and `pr`; a DISCOVERY ticket (opened before `/daw-explore` replaced the tier) has only
`commit` and `pr` (report the concept and the PRDs instead).

## PASS/FAIL criteria
- N/A — this skill is informational; it has no verdict.

## Updating the ticket's state
- NONE. This skill is strictly read-only.

## Language

Write the summary in the language the user is working in.
The autonomy mode too: `step-by-step` and `autopilot` are the names the state stores, and the
summary shows them in that language ("paso a paso", "piloto automático"). A state that still
carries a name from before these two shows the mode it means, and absent or null shows
`step-by-step`.
