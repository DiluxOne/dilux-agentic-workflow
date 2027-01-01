---
name: daw-validate-prd
description: >
  Validates a PRD against the catalog's PRD rules and the project's architecture. Produces a
  disambiguation question for every FAIL, so gaps get resolved before approval.
  Trigger: /daw-validate-prd, during DAW's DEFINE phase.
---

# Skill: /daw-validate-prd

> **Sequencing — invoke this AFTER the PRD file exists on disk, never
> alongside `daw-create-prd`.** The validator reads the file; against a file
> that is not written yet it can only fail or, worse, look like it ran.

## Description
Validates a PRD against the rules in section 1 of `.daw/rules/validation-rules.instructions.md`, and
against the project's architecture. Produces a concrete disambiguation question for every FAIL, so
gaps get resolved before the PRD is approved.

## Inputs
- The path to the PRD (an argument, or the last PRD created/modified)
- `.daw/rules/validation-rules.instructions.md` (the rule catalog)
- The project's conventions (`AGENTS.md`), if available

## The rules live in the catalog, not here

**`.daw/rules/validation-rules.instructions.md` §1 is the single source of truth**: F-PRD-01 to
F-PRD-14 (FAIL) and W-PRD-01 to W-PRD-07 (WARNING). Do not re-derive criteria from memory and do not
duplicate them in this file — read the catalog and evaluate its rules mechanically, citing each
rule's ID in the report.

Summary of what each ID covers, so you know what you are looking for:

| ID | Fails when |
|---|---|
| F-PRD-01 | An FR has no AC validating it |
| F-PRD-02 | An AC is not binary (unmeasurable adjectives, no verifiable outcome) |
| F-PRD-03 | An NFR has no quantitative value |
| F-PRD-04 | "Out of Scope" is missing or empty (FEAT) |
| F-PRD-05 | Duplicate or missing FR/NFR/AC IDs — a split child (a sibling `prd-{TICKET}.md` with `Status: Split` and a row for it) carries exactly the ACs its row assigns, not AC-01 onwards, and so does a part of a ticket split by part (`FEAT-009a`), whose row is in its parent's record |
| F-PRD-06 | A requirement uses "should"/"could"/"ideally" instead of "must" |
| F-PRD-07 | A cross-reference is not declared under "Dependencies" |
| F-PRD-08 | A mandatory structural section is missing, or, in DEFINE, the Impact's `- Modules:` line |
| F-PRD-09 | An AC matches none of the five EARS patterns (not DISCOVERY, kept for tickets opened before `/daw-explore`; not QUICK-FIX) |
| F-PRD-13 | The change does not apply to `openspec/specs/`, tried in DEFINE: it names a requirement that is not there, or adds one that is |
| F-PRD-14 | A BUG says neither `**Described behaviour:** unchanged — <why>` nor has a change, or has both; a QUICK-FIX opened before has no such line, or has a change; a FEAT has the line |

**An OpenSpec change.** A FEAT's what is the change
`openspec/changes/{ticket-lowercase}-{short-name}/` (`proposal.md` and `specs/{capability}/spec.md`).
A ticket whose state has no `what` was classified before 0.58.0 and keeps its PRD,
`docs/daw/prd/prd-{ticket}.md` (its format is in `.daw/LEGACY-PRD.md`), judged by the rules above. Give the script the change's folder (or its `proposal.md`, or the PRD path that does not
exist — it then finds the ticket's change itself): the same rules run, with the same IDs, on the
change's elements (the table in the catalog's §1 says which: an FR is a `### Requirement: FR-NN`, an
AC a `#### Scenario: AC-NN`, and F-PRD-06 asks for `SHALL` or `MUST`). The report is
`proposal.validation.md` inside the change, and the receipt seals every other file of it.

**Tier modifier:** if `tier == "QUICK-FIX"` (only a ticket opened before the types), none of `F-PRD-*` applies. Require only the
fix-brief's 4 sections (Bug, Change, Regression test, Risk) present and non-empty → PASS. The one
exception is `F-PRD-14`: a new ticket's brief also has the line `**Described behaviour:** unchanged —
<why>`.

**A BUG** is validated on its RCA, `docs/daw/specs/rca-{ticket}.md`, also when it has an OpenSpec change:
the script judges the change with it (the rows that say `the change:`) and one receipt seals both. On the
change's folder it exits 3 and names the RCA.

## Execution Protocol

1. **Run the validator — do not re-derive its rules yourself:**
   `python3 .daw/scripts/validate_prd.py <prd-path> --tier <tier>`
   (under a plugin install, resolve `.daw/scripts/` at the plugin's method path).
   **Paste its output VERBATIM** as the body of your report. A run of this
   skill that shows no script output did not validate anything: the script is
   the validation, and a PASSED run writes the content-hashed receipt that the
   `define` gate demands — without it, the DEFINE→PLAN transition refuses.
2. The script marks F-PRD-02 (binary ACs) and F-PRD-07 (undeclared
   cross-references) as MANUAL: judge those two yourself, against the PRD and
   `AGENTS.md`, and state each verdict explicitly under the pasted output.
3. **Fix and re-run, before asking anything.** Every ❌ is a mandatory loop:
   correct the PRD, run the script again, repeat until zero FAILs. Attempt the
   ⚠️ too. Fix only what the rule names — inventing a requirement or a criterion
   to clear a check is a worse defect than the one it silences, and editing the
   catalog or the script to make a check pass is never a correction.
4. **Then, for whatever survived the loop because it needs a human decision,
   produce a concrete disambiguation question** with 2–4 options and what
   choosing each one means, in the user's language and not the repo's.
5. Show the whole table, the totals, the verdict and **the link to the full
   report** the script wrote next to the PRD, and ask for approval. **Every
   run, including a re-validation of a PRD that has not changed** — the receipt
   matching says the bytes are the same, not that anyone read what was checked.
6. If the PRD is edited after validating, run the script again: the receipt is
   bound to the content, and a stale one does not open the gate.

## Output Format

```
┌─────────────────────────────────────────────────────────────┐
│  /daw-validate-prd [name] — [PASSED | FAILED (N questions)]  │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  Structure:                                                  │
│    ✅/❌ [ID]: [what was checked]                            │
│                                                              │
│  Requirement quality:                                        │
│    ✅/❌/⚠️ [ID]: [what was checked]                          │
│       → [what is missing and how to fix it]                  │
│                                                              │
│  Traceability and dependencies:                              │
│    ✅/❌/⚠️ [ID]: [what was checked]                          │
│                                                              │
│  Disambiguation questions:      (only if there are FAILs)    │
│                                                              │
│    Q1: [concrete question derived from the FAIL]             │
│        Options: a) ... b) ... c) ...                         │
│                                                              │
│    Q2: [concrete question derived from the FAIL]             │
│        Options: a) ... b) ... c) ...                         │
│                                                              │
│  ────────────────────────────────────────────────────────────│
│  Total: X passed, Y failed, Z warnings                       │
│  Result: [PASSED if Y == 0 | FAILED if Y > 0]                │
│  Full report: docs/daw/prd/prd-[ticket].validation.md        │
│  Next: [recommended action]                                  │
└─────────────────────────────────────────────────────────────┘
```

For a change, that row is `openspec/changes/[name]/proposal.validation.md`.

The **Full report** row is the path the script printed, always, so the user can
read the complete checklist instead of asking for it again.

## Result Rules

- **The order is fixed: create → validate → THEN ask the user for approval,
  presenting the script's output.** Asking for approval before the validation
  ran puts the user's signature on an unvalidated document; a live run did
  exactly that. The gate backs this: DEFINE cannot be left without the receipt
  a PASSED run writes.
- **PASSED:** 0 FAILs. It may have WARNINGs.
- **FAILED (N questions):** 1+ FAILs. Each FAIL produces a disambiguation question.
- Questions must be concrete, with options where possible (a/b/c).
- The user answers → the answers are folded into the PRD (via `daw-create-prd` in update mode) →
  re-validate.
- A PRD in the FAILED state cannot be approved.

## Updating the ticket's state
- Does not modify flags directly (the user's approval is what sets `gates.define`).

## Language

Write the report in the language the user is working in, citing the rule IDs verbatim.
