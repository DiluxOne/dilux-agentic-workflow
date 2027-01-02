---
applyTo: '**'
version: 2.8.0
---

# Phase 4: VERIFY

**Goal:** verify that the complete implementation does what the spec said it would.

Read the state's `tier` to determine your behavior.

---

## Step 1: Module Verification

1. Run `daw-verify-module`, applying **every rule in section 5 of
   `.daw/rules/validation-rules.instructions.md`** (F-VER-01 to F-VER-10, W-VER-01 to W-VER-03).
   This skill verifies:
   - Every AC in the PRD has a passing test (F-VER-01 — FAIL if missing). On BUG with no PRD for
     the ticket, the fix-plan's steps and tests are the contract, and F-VER-01 says so; a PRD that
     exists is checked as for any tier.
   - Every task in the spec is implemented (F-VER-02 — FAIL if missing). On BUG, every numbered
     step under the fix-plan's `## Solution — steps` is done, named in the report as `Step N`.
   - Test coverage ≥ 80% lines, ≥ 80% branches and ≥ 80% functions over new/modified code
     (F-VER-03 — FAIL if any of the three is below). With `tests.coverage` set, the numbers are
     the ones DAW measured, not the report's, and a figure the format does not carry is not asked.
   - With `tests.coverage` set, the coverage `daw test green` measured from the report the
     command wrote (F-VER-08): the change's lines reach `tests.coverage.floor` (90 by default),
     the total is not lower than the merge base's, and the report is still true of the files it
     measured — otherwise FAIL, "not measured" when it cannot be read. Without it, a WARNING that
     coverage is the model's report, not measured.
   - With `tests.levels` set, no test that was there at the merge base is removed or newly skipped
     (F-VER-10 — FAIL naming each), unless a criterion of the ticket names the test and asks for
     it. Put the test back, or go back to DEFINE for that criterion: never write it yourself to pass.
   - With `tests.levels` set, each test of the spec is under its level's `paths` and failed first and
     passed after at that level (F-VER-09 — FAIL naming the test and the level), as the receipts of
     `daw test red <N>` and `daw test green <N>` record it. A missing green is earned by running it. A
     missing red is earned in CODE: set the block's code aside, run `daw test red <N>`, put the code
     back. Never change a test's level in the spec to pass. A run that could not start, and a
     fix-plan's, are a WARNING, not proven (the first FAILs under `tests.local.required: true`). Without
     `tests.levels`, a WARNING that the levels were not checked.
   - Every endpoint/function taking input has at least one sad-path test (F-VER-04 — FAIL if only
     happy path).
   - Lint/type checker passes with no errors (F-VER-05 — FAIL on errors).
   - Every test listed in the spec exists and passes (F-VER-06 — FAIL if any is missing). On BUG,
     every bullet under the fix-plan's `## Tests`: by its `test_x` name when it has one, otherwise
     by its position, `Test N` (`Test 1` is the regression test).
   - Dead code, unused imports (W-VER-01 — WARNING).
   - Business-logic coverage between 80–90% (W-VER-02 — WARNING, recommend raising to 90%+).
   - Fragile tests: order dependencies, global state, hardcoded values (W-VER-03 — WARNING).
2. If it FAILS:
   - Show the report with the failing items.
   - **Go back to the CODE phase:** update `daw/tickets/<ID>/state.json` with `phase` → `"CODE"`. Clear the
     invalidated gates with
     `.daw/scripts/transition.py --to CODE --action "corrective loop: <reason>" --clear-gate tests
     --clear-gate sast --clear-gate verify` — the fix has to re-earn them. Tell the user:
     "Verification found problems. Going back to CODE to fix them."
   - After fixing in CODE and passing its gates (tests + SAST), transition back to VERIFY.
3. If it PASSES → `gates.verify` = `true`.

Spawn an agent via the Agent tool with `subagent_type="daw-module-verifier"` for detailed
cross-verification (do NOT read AGENT.md as a file). This independent review is owed by every ticket
that owes VERIFY, a BUG included, and a PASSED receipt does not replace it: the receipt says the verdict is complete,
not that an agent that did not write the code has looked at it.

---

## Step 2: Write the Report

Write the verdict to `docs/daw/reports/verify-{ticket}.md`: every rule that was checked with its
result, the coverage numbers, the cross-verification's findings, and every WARNING — including the
ones that did not block. If this is a return trip after a corrective loop, append the new run rather
than overwriting the old one; how many rounds verification took is part of what happened.

Then run `.daw/scripts/validate_verify.py` over it. A PASSED run writes
`.daw-sessions/verify-validated-<hash>` and **the `verify` gate asks for it**, so VERIFY→CLOSEOUT no
longer rests on the boolean alone. What that receipt attests is that the verdict is **complete** —
no acceptance criterion missing, no block unaccounted for, the three coverage numbers stated and
above the floor, lint and the sad paths answered. The tests passing is attested only by F-VER-07,
which reads the green receipts `daw test green <block>` wrote by running `tests.local.command`, and
refuses one a production file changed after, and the coverage only by F-VER-08 when
`tests.coverage` is set, which reads the report the same run wrote; without it the coverage
numbers, and always the counts, stay your report of what you ran (`docs/RATIONALE.md` decisions 2 and 16).
F-VER-10 reads no run and no report: it compares the test files with the merge base. Say that to the user rather than letting the receipt imply more.

A gate whose only trace is `true` in the state cannot be read six months later. This is the
phase whose verdict is worth the most in writing, because it is the one that says whether what
shipped is what was asked for.

---

## Step 3: Summary and Approval

Present to the user:

```
┌─────────────────────────────────────────────────────────┐
│  VERIFY — Verification Summary                           │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  Ticket: [ticket] — [title]                              │
│  Tier: [tier]                                            │
│  PRD: [prd_path or N/A]                                  │
│  Spec: [spec_path]                                       │
│  Report: docs/daw/reports/verify-[ticket].md             │
│  Full checklist: verify-[ticket].validation.md           │
│                                                          │
│  Results:                                                │
│    ✅ /daw-verify-module: PASSED                         │
│    ✅ Tests: [X passed, Y total]                         │
│    ✅ SAST (CODE phase): PASSED                          │
│                                                          │
│  Files modified:                                         │
│    - [file list]                                         │
│                                                          │
│  Do you approve moving to the closeout phase?            │
└─────────────────────────────────────────────────────────┘
```

Wait for the user's explicit approval.
> **Under `autonomy: "autopilot"` this arrow does not wait.** The state is still
> written, the gates are still owed and still refused by the hook, and the
> closing box is still shown — what goes away is the pause for a confirmation of
> something a receipt already attests. Three things stop the run anyway, in
> either mode: a decision nobody wrote down, a corrective loop at its ceiling,
> and a corrupt state. See `.daw/orchestrator.md` § Autonomy.

---

## Transition

Only after the user approves:

1. **Commit this phase's artifact** with `Skill(skill="daw-commit")`: the verification report.
   Documentation commit — `📝 docs`, no source code. What was verified goes on the record before
   the closeout, not as part of it.
2. Update `daw/tickets/<ID>/state.json`:
   - `phase` → `"CLOSEOUT"`
   - **A changed screen owes an e2e test** (#286). Where the project sets both `asks` and `paths` of
     `tests.levels.e2e`, this edge is refused, for every ticket opened with a type, when a file `asks`
     matches changed and no e2e test goes with it: none added or edited, and none that is there marked
     `(e2e)` in the spec. Go back to CODE and write or edit one under `paths`, or, when one that is
     there already covers the screen, go back to PLAN and mark it. Never skip it, and never
     add an empty one to pass. `daw verify` asks the same of the commits (`V9-screen`).
   - Add an entry to `history`: transition VERIFY → CLOSEOUT, **stamped with `ticket` and `tier`** (see `.daw/rules/state.instructions.md`)

Report: "Moving on to the CLOSEOUT phase."

---

**FORBIDDEN in this phase:**
- Writing code (if fixes are needed, go back to the CODE phase)
- Modifying the PRD
- Modifying the spec/fix-plan
- Committing anything other than this phase's own report (never source code)
- Creating PRs
- Skipping the verification gate (`/daw-verify-module`)
