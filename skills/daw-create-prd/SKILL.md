---
name: daw-create-prd
description: >
  Creates or updates a FEAT's what, as an OpenSpec change: proposal and capability specs with
  functional and non-functional requirements, acceptance criteria, scope and risks (and the
  change of a BUG that alters what is described). Trigger: /daw-create-prd, during DAW's DEFINE phase.
---

# Skill: /daw-create-prd

> **Sequencing — this skill runs ALONE.** Do not load or invoke
> `daw-validate-prd` until the change's files are WRITTEN TO DISK and complete.
> Loading both as reading material and "validating" from memory is not
> validation — the validator is a script that reads the file, and its receipt
> is a hash of the final content: create first, validate after, always.

## Description
Creates a FEAT's what, or updates it: an OpenSpec change,
`openspec/changes/{ticket-lowercase}-{short-name}/`, that defines WHAT will be built — functional
requirements, non-functional requirements, acceptance criteria, scope and risks. The skill keeps
its name from when the what was a PRD; a ticket whose state has no `what` was
classified before 0.58.0 and keeps its PRD, written from `.daw/LEGACY-PRD.md`.

### What the what is, and what it is not

**The what says what the software has to do and why, and never how it is built.** Its sentences are
about behaviour someone can observe from outside: what a person does, what the system answers, what
must still hold when things go wrong. Every requirement carries an acceptance criterion, because a
requirement nobody can test is an opinion with a number on it.

It is not a design. No file names, no libraries, no schemas, no endpoints. If a sentence of yours
names a technology, it belongs in the spec — and putting it here freezes a decision before the
phase that weighs the alternatives has run, which is how a what comes to dictate an architecture
nobody chose.

It is not a plan either: no blocks, no order of work, no estimates. Those are the spec's.

The test, when unsure: could this requirement still be true if the whole thing were rebuilt in
another language? If yes it is a requirement. If no it is design.

## Inputs
- The user's request (a description of the feature or change)
- Existing changes in `openspec/changes/` and specs in `openspec/specs/` (to detect duplicates or
  to update)
- `daw/tickets/<ID>/state.json` (ticket, tier)
- The project's stack: the "Stack" section of `AGENTS.md`

## Execution Protocol

### Branch: tier = QUICK-FIX (only a ticket opened before the types)

No new ticket is a QUICK-FIX. If `daw/tickets/<ID>/state.json` has `tier == "QUICK-FIX"`, do NOT produce a change. Produce a **4-line
fix-brief** and mark the `define` gate:

- **Path:** `docs/daw/prd/fix-{ticket}.md` (the convention is defined in
  `.daw/rules/branches.instructions.md`).
- **Template:**

```markdown
# Fix {ticket}: {title}

- **Bug**: {one descriptive line}
- **Change**: {file}:{line} — {description of the modification}
- **Regression test**: {name of the test that reproduces the bug BEFORE and passes AFTER}
- **Risk**: none / {explain it if there is one}
- **Described behaviour:** unchanged — {why what `openspec/specs/` says stays as it is}
```

- **The last line** (`F-PRD-14`, when the state has `specs: "daw"`): exactly those words, with the
  reason on the same line, for the person who approves it: *"the message had a typo; nothing describes
  its text"*. `openspec/specs/` then stays as it is and the reason goes in the ticket's receipt. A fix
  that has to alter what is described there is not a QUICK-FIX: abandon the ticket and classify it as a
  BUG, which writes a change.
- Validation: the 4 sections present and non-empty, and that line → verdict **PASS**. Do NOT run the
  other `F-PRD-*` rules (see "Tier Modifier: QUICK-FIX" in `.daw/rules/validation-rules.instructions.md`).
- Set `gates.define = true` on the DEFINE→CODE transition.
- Do NOT invoke `daw-validate-prd` with FEAT rules.

### Branch: type = BUG

A BUG's document is its RCA, `docs/daw/specs/rca-{ticket}.md`, which DEFINE writes
(`.daw/rules/define.instructions.md`, "Root Cause Analysis"), and it says what the fix does to what
`openspec/specs/` describes, one of the two:

- `**Described behaviour:** unchanged — <why>`, on a line of its own, when the fix restores what is
  described or nothing describes it. There is no change to write.
- An OpenSpec change, when the fix alters what is described: write it here, from the templates below,
  with no line in the RCA nor in the proposal. Its `proposal.md` needs no Out of Scope and it needs no
  `NFR`: write one only if the fix is about it. Run `daw-validate-prd` on the RCA, never on the change's
  folder: it judges both, and one receipt seals both.

### Branch: type = FEAT, or a DOC or a TASK that owes a change

The proposal never has a `**Described behaviour:**` line: its requirements say what changes. The what is an OpenSpec change, `openspec/changes/{ticket-lowercase}-{short-name}/` (e.g.
`openspec/changes/feat-001-invoice-export/`), holding:

- `proposal.md`, from the proposal template below;
- `specs/{capability}/spec.md`, one per capability the feature touches, from the capability
  template below.

Write **no `tasks.md`**: the how stays in DAW's spec, written in PLAN. Ask the questions before
writing (the Socratic protocol in `.daw/rules/define.instructions.md`) and keep to Scope Control:
name in the Impact's `- Modules:` line every module the change touches, on one line, because the size of
the ticket is decided from it. Never write a `- Kept whole:` line: `daw split <ID> --keep` does, with the
person's reason.
A question that has to wait on a person is parked through DAW, never left in the conversation:
`python3 .daw/scripts/daw.py park <ID> --question "<the question>"`, answered with
`daw.py unpark <ID> --answer "<the answer>"`, which the next session reads from the journal.
The change is the only what a ticket with `what: openspec` in its state has: a PRD beside
it opens nothing. A ticket whose state has no `what` was classified before 0.58.0 and keeps its
PRD, written from `.daw/LEGACY-PRD.md`, until its CLOSEOUT.

The folder's name starts with the ticket in lower case and a hyphen: that prefix is how the
validator, the `define` gate and PLAN find it, and two folders for one ticket are refused, never
picked. Run `daw-validate-prd` on the folder; its receipt seals every file of the change, so an edit
to any of them, after the approval, drops the `define` gate until it is validated and approved again.

The rules carry the IDs they had on the PRD, on the elements of the change (the table in
`.daw/rules/validation-rules.instructions.md` §1): every `FR` requirement has at least one `AC`
scenario, every scenario reads as one EARS sentence, every statement binds with `SHALL` or `MUST`,
every `NFR` states a number.

### Creation mode (new change)

1. Search `openspec/changes/` and `openspec/specs/` for a change or a spec covering this
   functionality.
   - If one exists and covers it partially → switch to update mode.
   - If one exists and covers it fully → tell the user; do not duplicate.
2. Talk with the user to disambiguate requirements. This phase is **exploratory and
   conversational** — do not use plan mode.
3. Write the change from the templates below.
4. The folder is derived from the ticket: `openspec/changes/{ticket-lowercase}-{short-name}/`.
5. Run `daw-validate-prd` on the folder automatically.
6. If there are FAILs → fix them and increment **both** `Define loops` and `Loops since last
   human decision`. The first is the running total and nobody ever resets it; the second is what
   the ceiling measures, and it goes back to 0 only when a human decides something.
7. Present it to the user for approval.

### Update mode (existing change)

1. Read the existing change in full.
2. Identify which files and sections need changes.
3. Update in place — preserve whatever does not change.
4. Increment `Define loops` in the proposal's header — and `Loops since last human decision` too,
   unless this update is applying an answer a human just gave, in which case that one resets to 0
   and their answer is recorded in the proposal.
5. Run `daw-validate-prd` automatically.
6. Present the diff to the user for approval.

## OpenSpec Change Templates

For a FEAT, and for a BUG that alters what is described (the branches above).

### Proposal template (`proposal.md`)

```markdown
# Change {ticket}: [Title]

| Field | Value |
|-------|-------|
| Ticket | [ticket] |
| Tracker | [tracker ticket or "none"] |
| Date | [timestamp] |
| Define loops | 0 |
| Loops since last human decision | 0 |

## Why
[Context and problem: what is wrong today, for whom]

## Goals
- [What we want to achieve]

## What Changes
- [What the user will see or be able to do, one item per line — behaviour, never design]

## Out of Scope
- [what is explicitly NOT included, one item per line]

## Dependencies
- [Other modules, services or features a requirement depends on]

## Risks and Mitigations
- [Identified risk]: [how it is mitigated]

## Impact
- Affected specs: [capability, …]
- Modules: [module, …]
```

### Capability template (`specs/{capability}/spec.md`)

`MODIFIED Requirements` and `REMOVED Requirements` follow the same shape, when the feature changes
or removes behaviour that exists. Requirement and scenario IDs are unique across the whole change.

**Read `openspec/specs/{capability}/spec.md` first**, when it exists: DAW applies this change to it on
the way into CLOSEOUT (`specs: "daw"` in the state) and matches each requirement by its name, exactly,
the ID left out.

- `ADDED`: a name the description does not have.
- `MODIFIED`: the name as the description has it, after the ID, and the requirement **whole**, every
  scenario that stays included: its text replaces the one there.
- `REMOVED`: the name as the description has it, and why it goes.
- `RENAMED`: a pair of lines for each, with no requirement heading under it. To change its text too,
  add it under `MODIFIED` with the new name.

```markdown
## RENAMED Requirements

- FROM: `### Requirement: [the name in openspec/specs]`
- TO: `### Requirement: [the new name]`
```

The IDs are this ticket's: they are not written in `openspec/specs/`, so give every requirement and
scenario a name of its own, never only a number. Write no `- **TEST** …` line: PLAN names each
scenario's test, once the spec has its blocks. A scenario taken whole from `openspec/specs/` under
`MODIFIED` comes without the one it has there. `daw-validate-prd` tries the change over what is
described and refuses one that does not apply, naming the capability and the requirement (`F-PRD-13`);
it warns of a scenario a `MODIFIED` leaves out (`W-PRD-07`): write it again, unless it goes on purpose.

```markdown
## ADDED Requirements

### Requirement: FR-01 [short name]
THE [system] SHALL [atomic, observable behaviour].

#### Scenario: AC-01 [short name]
- **WHEN** [trigger]
- **THEN** THE [system] SHALL [observable, measurable result]

#### Scenario: AC-02 [short name]
- **IF** [failure or misuse]
- **THEN** THE [system] SHALL [observable, measurable result]

### Requirement: NFR-01 [short name]
THE [system] SHALL [quality, always with a number: "in under 500 ms at p95"].

#### Scenario: AC-03 [short name]
- **WHILE** [state]
- **THEN** THE [system] SHALL [result, with the same number]
```

> A scenario's bullets are read as one sentence — `WHEN …, THEN THE … SHALL …` — and that sentence
> is the AC F-PRD-09 holds to the five EARS patterns. Start the first bullet with `WHEN`, `WHILE`,
> `WHERE` or `IF`, or drop it for the ubiquitous `THE … SHALL …`. The keywords and the
> `### Requirement:` / `#### Scenario:` headings stay in English in every language.

## Quality Rules

- **Atomic requirements:** each FR must describe a single verifiable action.
- **Acceptance criteria in EARS form.** One of the five patterns, every time (F-PRD-09). And **at
  least one `IF … THEN`** wherever the feature can fail, be misused, or depend on something that
  might not answer — that pattern exists for exactly the cases everyone forgets, and W-PRD-04 counts
  them. What nobody writes here is what nobody tests three phases later.
  *(Exceptions: a DISCOVERY ticket opened before `/daw-explore`, which is exploratory, and a
  QUICK-FIX opened before the types, whose artifact is the fix-brief. Notes from `/daw-explore` are never the PRD: read
  them with `daw notes <ID>` and write the change as always.)*
- **No ambiguity:** avoid "fast", "efficient", "easy" without concrete metrics.
- **Explicit Out of Scope:** what is NOT included matters as much as what is.
- **Examples:** include concrete examples for endpoints, validations and user flows.
- **Pagination, errors, validations:** always specify them where APIs are involved.

## Output Format

```
┌─────────────────────────────────────────────────────────┐
│  /daw-create-prd — [Created | Updated]                   │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  File: openspec/changes/{ticket-lowercase}-{short-name}/ │
│  Mode: [new | update]                                    │
│  Functional requirements: [N]                            │
│  Non-functional requirements: [N]                        │
│  Acceptance criteria: [N]                                │
│  Define loops: [N] (since last human decision: [N])      │
│                                                          │
│  Next: review the change and confirm to move on          │
└─────────────────────────────────────────────────────────┘
```

## Updating the ticket's state
- `gates.define` → `true` once the user approves the change. The path is derived from the ticket:
  `openspec/changes/{ticket-lowercase}-*`.
- `gates.define` → `true` for a QUICK-FIX opened before the types, once the 4-section fix-brief is produced and
  validated. The path is derived from the ticket: `docs/daw/prd/fix-{ticket}.md`.

## Language

Write the change's content in the language the user is working in, keeping the identifiers and
section names above.
