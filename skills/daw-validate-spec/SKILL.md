---
name: daw-validate-spec
description: >
  Validates that a spec/fix-plan is complete, coherent and consistent with its PRD, against the
  catalog's spec rules. Produces a disambiguation question for every FAIL.
  Trigger: /daw-validate-spec, during DAW's PLAN phase.
---

# Skill: /daw-validate-spec

## Description
Validates that a spec/fix-plan is complete, coherent and consistent with its PRD, against the rules
in section 2 of `.daw/rules/validation-rules.instructions.md`. Produces a concrete disambiguation
question for every FAIL.

## Inputs
- The path to the spec/fix-plan (an argument, or derived from the ticket:
  `docs/daw/specs/spec-{ticket}.md` / `docs/daw/specs/fix-{ticket}.md`)
- The PRD at `docs/daw/prd/prd-{ticket}.md` (if `gates.define` is true and the tier is FEATURE)
- The `tier` from `daw/tickets/<ID>/state.json`
- `.daw/rules/validation-rules.instructions.md` (the rule catalog)

## The rules live in the catalog, not here

**`.daw/rules/validation-rules.instructions.md` §2 is the single source of truth**: F-SPEC-01 to
F-SPEC-27 (FAIL) and W-SPEC-01 to W-SPEC-03 (WARNING). Do not re-derive criteria from memory and do
not duplicate them here — read the catalog and evaluate its rules mechanically, citing each rule's
ID in the report.

Summary of what each ID covers:

| ID | Fails when | Applies to |
|---|---|---|
| F-SPEC-01 | A PRD FR maps to no block | FEATURE |
| F-SPEC-02 | A PRD AC maps to no test in the spec | FEATURE |
| F-SPEC-03 | A PRD NFR has no technical strategy | FEATURE |
| F-SPEC-04 | A block lists no files | FEATURE |
| F-SPEC-05 | A block has no verifiable completion criterion | FEATURE |
| F-SPEC-06 | A block lists no tests | FEATURE |
| F-SPEC-07 | An endpoint has an incomplete contract | any |
| F-SPEC-08 | A schema has no constraints | any |
| F-SPEC-09 | Input with no documented validation | any |
| F-SPEC-10 | No error handling documented | all tiers |
| F-SPEC-11 | A block has no readable `Depends on:` line (FEATURE), or a fix-plan has no dependencies section | all tiers |
| F-SPEC-17 | A block depends on a block the spec does not have, or a block number is declared twice | FEATURE |
| F-SPEC-18 | The dependencies between blocks are a cycle | FEATURE |
| F-SPEC-19 | Two blocks that may run at once (neither depends on the other) list the same file | FEATURE |
| F-SPEC-16 | A block documents an error that appears in no test of that block | all tiers |
| F-SPEC-12 | The spec contradicts the PRD | FEATURE |
| F-SPEC-13 | Terminology diverges from the PRD | FEATURE |
| F-SPEC-14 | A fix-plan has no regression test | FIX |
| F-SPEC-15 | A fix-plan has no rollback plan | FIX |
| F-SPEC-20 | `## Facts about the code` is missing or `check_facts.py` cannot read it | new specs |
| F-SPEC-21 | A fact does not hold at HEAD (no receipt is written) | new specs |
| F-SPEC-22 | A false assumption has no `ASSUME-NN → decision: …`, or changes the PRD | new specs |
| F-SPEC-23 | An unverified assumption is named by no block's test | new specs |
| F-SPEC-24 | A mitigation cites an unverified fact or assumption | new specs |
| F-SPEC-25 | An ID is cited and not declared, or declared and not cited | new specs |
| F-SPEC-26 | A block adds a piece and does not say what runs it | new specs |
| F-SPEC-27 | A test says no level or two, or is outside its level's paths; or a file asks for a level no test has | FEATURE and FIX, with `tests.levels` set |

**New specs (#152).** F-SPEC-20 to F-SPEC-26 hold a spec whose ticket has no `spec` receipt from
before #152 (a receipt with no `facts:` line); for one approved before, they print one `·` row and
do not apply. The receipt of a new spec carries `facts: <n>|none`, and the validator records the
facts and the merge base as the ticket's evidence `facts-{ticket}.json`, which the gates out of CODE
and VERIFY read to check the facts again once the branch takes the default branch.

**Specs approved before #118.** F-SPEC-11 as a line per block, and F-SPEC-17 and up to F-SPEC-19, hold
a FEATURE spec whose ticket has no `spec` receipt from before #118 (one with no `depends:` line). For
one approved before, F-SPEC-11 asks for the prose section, the others print one `·` row, and the
receipt is the one it always had. The receipt of a new spec carries `depends: <number of blocks>`.

**Test levels (#251).** F-SPEC-27 holds a spec or a fix-plan where `.daw/config.yml` sets
`tests.levels`; with none set it prints one `·` row. A level that is asked for and not set up yet
(`asks` with no `paths`) is a ⚠️ naming its ticket, and a FAIL with `blocks: true`: show the user that
warning, because the spec goes on without the test. The receipt then carries `levels: <number of
tests>`; a ticket whose `spec` receipts have no such line was approved before, prints one `·` row and is
not asked. Clear a ❌ by writing the test that is missing, or by correcting a mark that is wrong: never
by marking a test with a level it is not of, nor by changing the setting.

**F-SPEC-01 has no exceptions:** an approved FR with no coverage is a FAIL, never a WARNING. If the
requirement was deliberately deferred, it has to come out of the PRD first (with the user's
approval), through a corrective loop back to DEFINE.

**Tier modifier:** if `tier == "QUICK-FIX"`, none of `F-SPEC-*` applies — that tier has no PLAN
phase and no spec.

## Execution Protocol

The four steps are the catalog's — `.daw/rules/validation-rules.instructions.md`, *How a validation
runs*. What follows is what they mean here.

1. **Run the validator — do not re-derive its rules yourself:**
   `python3 .daw/scripts/validate_spec.py <spec-path> --tier <tier>`
   (under a plugin install, resolve `.daw/scripts/` at the plugin's method path). Add
   `--prd <path>` if the spec's header table does not name its PRD.
   **Paste its output VERBATIM** as the body of your report — every row, every rule ID, nothing
   collapsed into a total. A run of this skill that shows no script output did not validate
   anything: the script is the validation, and a PASSED run writes the content-hashed receipt the
   `spec` gate demands — without it, the PLAN→CODE transition refuses.
2. The script marks F-SPEC-12 (contradicts the PRD) and F-SPEC-13 (terminology diverging from the
   PRD) as MANUAL: judge those two yourself, against the PRD, and state each verdict explicitly
   under the pasted output. For FIX, also judge whether the proposed solution addresses the declared
   root cause — a solution that does not is a FAIL.
3. **Fix and re-run, before asking anything.** Every ❌ is a mandatory loop: correct the spec, run
   the script again, repeat until zero FAILs. Attempt the ⚠️ too. Fix only what the rule names —
   inventing a requirement, a test or an endpoint to clear a check is a worse defect than the one it
   silences, and editing the catalog or the script to make a check pass is never a correction.
4. **Then ask about what is genuinely undecided**, with 2–4 concrete options and what each one
   means, in the user's language and not the repo's.
5. Show the whole table, the totals, the verdict and **the link to the full report** the script
   wrote next to the spec, and ask for approval. **Every run, including a re-validation of a spec
   that has not changed** — the receipt matching says the bytes are the same, not that anyone read
   what was checked.

If the spec is edited after validating, run the script again: the receipt is bound to the content,
and a stale one does not open the gate.

## Output Format

```
┌─────────────────────────────────────────────────────────────┐
│  /daw-validate-spec [name] — [PASSED | FAILED (N questions)] │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  PRD coverage: (FEATURE only)                                │
│    ✅/❌ [ID]: FR-xx → [block or "NOT COVERED"]              │
│                                                              │
│  Per-block completeness:                                     │
│    ✅/❌/⚠️ [ID]: [what was checked]                          │
│       → [what is missing and how to fix it]                  │
│                                                              │
│  Consistency with the PRD:                                   │
│    ✅/❌/⚠️ [ID]: [what was checked]                          │
│                                                              │
│  Disambiguation questions:      (only if there are FAILs)    │
│                                                              │
│    Q1: [concrete question derived from the FAIL]             │
│        Options: a) ... b) ... c) ...                         │
│                                                              │
│  ────────────────────────────────────────────────────────────│
│  Total: X passed, Y failed, Z warnings                       │
│  Result: [PASSED if Y == 0 | FAILED if Y > 0]                │
│  Full report: docs/daw/specs/spec-[ticket].validation.md     │
│  Next: [recommended action]                                  │
└─────────────────────────────────────────────────────────────┘
```

The **Full report** row is the path the script printed, always, so the user can read the complete
checklist instead of asking for it again.

## Result Rules

- **PASSED:** 0 FAILs. It may have WARNINGs.
- **FAILED (N questions):** 1+ FAILs. Each FAIL produces a disambiguation question.
- Questions must be concrete, with options where possible (a/b/c).
- The user answers → the answers are folded into the spec (via `daw-create-spec` in update mode) →
  re-validate.
- A spec in the FAILED state cannot be approved.

## Updating the ticket's state
- Does not modify flags directly (the user's approval is what sets `gates.spec`).

## Language

Write the report in the language the user is working in, citing the rule IDs verbatim.
