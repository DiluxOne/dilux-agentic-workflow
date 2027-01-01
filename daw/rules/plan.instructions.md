---
applyTo: '**'
version: 1.26.0
---

# Phase 2: PLAN (Technical Planning)

**Goal:** design the technical solution and write it to disk as a spec or fix-plan.

**Do NOT use Claude's Plan Mode (EnterPlanMode) in this phase.** Design here is conversational:
read, analyze, present to the user, iterate, and write the spec/fix-plan to disk once they approve.

Read the state's `tier` to determine your behavior.

---

## Rules for this Phase

- "go ahead", "approved", "go", "run it" or any variant of approval means **WRITE THE SPEC/FIX-PLAN
  DOCUMENT TO DISK**. It does not mean writing source code.
- After writing to disk: run `daw-validate-spec`, present the summary, and **STOP**. Do not write
  code.
- If the user says "run the code" or "implement it": answer "We are in the PLAN phase. First I write
  the spec to disk, then we move to CODE to implement. Shall I save the spec?"
- **NEVER modify the PRD in this phase.** If the design reveals the PRD needs changes, apply the
  corrective loop protocol (see the section below).

---

## Corrective loop back to DEFINE (when the PRD needs changes)

**Trigger:** during technical design you discover the PRD needs modification. This can happen
because:
- A technical decision changes a requirement (e.g. dropping a field, changing an entity).
- The design reveals an FR is incomplete or contradictory.
- The user asks for a change during the conversation that impacts the requirements.

**Protocol:**

1. **Announce it, and put the motivating question FIRST.** A corrective loop is mandatory
   everywhere else in this method (`validation-rules.instructions.md` §2: "the loop is
   mandatory"), so permission to correct a known defect is never what gets asked — that is a
   rubber stamp. What IS asked is the decision that motivates the loop (the box below, plus the
   question under it), and under `step-by-step` it is asked BEFORE the edge is taken
   (`state.instructions.md` § Going back) — **and the hook holds the edge to it**: write the
   question to `.daw-work/goback-proposal.txt` as `ask: <the question> — PLAN -> DEFINE`, show
   it, end your turn, and the edge passes only once the user's turn sealed that exact text.
   Measured on a live run: the loop was taken first and the user was asked which stack should
   prevail after — into a phase already re-entered and a gate already spent, when their answer
   could have been "neither, drop the ticket". Same shape as CODE's return to PLAN
   (`code.instructions.md`).

   ```
   ┌─────────────────────────────────────────────────────────┐
   │  PLAN — Going back to DEFINE (corrective loop)           │
   ├─────────────────────────────────────────────────────────┤
   │                                                          │
   │  Reason: [description of the change impacting the PRD]   │
   │  FRs affected: [list of FR-xx that change]               │
   │  ACs affected: [list of AC-xx that change]               │
   │                                                          │
   │  The PRD is DEFINE's to change, so that is where this    │
   │  goes: apply the change, re-validate, and come back.     │
   │  The `define` gate comes off and is earned again — your  │
   │  approval of the corrected PRD is what pays for it.      │
   └─────────────────────────────────────────────────────────┘
   ```

   **What is still the user's, and is asked — before step 2 takes the loop:** WHAT the
   requirement becomes. A loop back does not authorise inventing the new wording — that is a
   decision nobody wrote down, and it stops the run in either autonomy mode.

2. **Taking the loop:**
   - Update `daw/tickets/<ID>/state.json`:
     - `phase` → `"DEFINE"`
     - Remove `define` from `gates` (it will be re-validated)
     - Add an entry to `history`: corrective loop PLAN → DEFINE (reason in `action`), **stamped with `ticket` and `tier`** (see `.daw/rules/state.instructions.md`)
   - **Do not delete the PLAN artifacts** (if there is a partial spec on disk, leave it — it will be
     picked up on return).

3. **In DEFINE (re-entry):**
   - Apply the modifications to the PRD.
   - **The banner that asks for the approval says what brought it back** — an approval that does
     not know it is a re-approval is a rubber stamp: `🙋 TU TURNO — ¿Aprobás el PRD corregido?
     Volvimos de PLAN: [la razón]. Cambió: [qué dice ahora que antes no decía]`.
   - Increment `PRD loops` in the header, and reset `Loops since last human decision` to 0: coming
     back from PLAN is a decision a person made, which is exactly what the ceiling waits for.
   - Run `daw-validate-prd` (MANDATORY — no exceptions).
   - The user approves the updated PRD.
   - Transition back to PLAN: `phase` → `"PLAN"`, `gates.define` → `true`.

4. **On returning to PLAN:**
   - Resume designing the spec, taking the PRD changes into account.
   - If there was a partial spec on disk, update it to reflect the changes.
   - Continue the normal PLAN flow.

---

## If the type is FEAT (or DOC or TASK, when it owes a Spec)

### Inputs
- The PRD at `docs/daw/prd/prd-{ticket}.md` (if `gates.define` is true)
- The project's stack: the "Stack" section of `AGENTS.md`
- The project's architecture conventions ("Architecture conventions" section of `AGENTS.md`)

### Design Process
1. Read the complete PRD.
2. Read the architecture conventions.
3. Design the technical solution:
   - Components affected
   - Schema/API changes
   - New files to create
   - Existing files to modify
   - New dependencies
4. Split it into numbered implementation blocks. Each block must be independently verifiable, and
   says what it waits for in one line, `**Depends on:** none` or `**Depends on:** 1, 3` (F-SPEC-11):
   the numbers of blocks this spec has (F-SPEC-17), with no cycle (F-SPEC-18). Declare only what the
   block really needs to be there first: CODE may run at once the blocks that do not wait for each
   other (`parallel.blocks`), so two blocks that list the same file declare an order (F-SPEC-19).
   Each test a block requires says its level right after its name, `` `<file>::<name>` (unit) ``,
   `(integration)` or `(e2e)`: with `tests.levels` set, a file that asks for a level needs a test of it
   somewhere in the spec (F-SPEC-27). CODE runs each test at its level before the block's code, where it
   has to fail, and VERIFY refuses one with no such run (F-VER-09): put each test, an e2e one too, in a
   block that adds code it needs, never in a last block that only lists tests.
   **Then ask what step 3 decided that a reader six months from now could not reconstruct**, and
   write an ADR for each one through the `daw-create-adr` skill (`docs/adr/adr-NNN-title.md`,
   outside `docs/daw/`, because the decision belongs to the project and not to the tool that helped
   record it). Its own triggers are: choosing between two or more valid technical approaches,
   changing a data structure or a schema, and renaming entities, tables or modules. Choosing an
   in-process rate limit over a CAPTCHA is one; picking a library over another is one; "we used
   FastAPI because AGENTS.md says so" is not.

   The skill validates what it writes with `validate_adr.py`, applying **every rule in section 7 of
   `.daw/rules/validation-rules.instructions.md`** (`F-ADR-01` to `F-ADR-05`, `W-ADR-01` to
   `W-ADR-02`). No gate reads that verdict — an ADR is written only when a decision warrants one,
   and a gate would demand one per ticket — so closing its loop is part of this step.

   This is asked here, in the phase, because it used to be asked only inside the skill — which the
   model reads only after deciding to invoke it, so the condition for writing an ADR lived behind
   the decision it was meant to trigger. Measured on a real run: the design chose a rate limit over
   a CAPTCHA, explained the trade-off well, and wrote no ADR. Nobody had told it to look.
5. **Impact check against the codebase (MANDATORY before presenting).**
6. Present the plan to the user for iteration (include the impact report).
7. Spawn an agent via the Agent tool with `subagent_type="daw-arch-auditor"` to validate the
   proposed architecture (do NOT read AGENT.md as a file). Accept its report only with its
   closing line (`HALLAZGOS: <N> — lista completa`, count matching what it lists) — a report
   without it was cut mid-write: relaunch, never fill the gap yourself.

### Impact Check (Step 5 — mandatory)

**Before presenting the plan to the user, systematically verify that the plan is complete.** You
cannot present a plan without this step.

**Delegate this check to the `daw-impact-scanner` subagent** via the Agent tool with
`subagent_type="daw-impact-scanner"`, passing it the path of the spec file and the conventions —
the file, never a summary of the conversation. Do
not run it inline: these are exhaustive searches across the whole codebase, and its intermediate
work — dozens of files read — would pollute the context right before the part that needs the most
reasoning. The subagent returns only the verdict.

The scanner runs these 6 checks (the sixth is #152's):

1. **File existence:** for every file listed in every block, verify it exists in the codebase (or is
   marked "new"). If a file does not exist → the plan has an error.

2. **Siblings / parallel implementations:** if the plan modifies a concrete implementation (e.g.
   `sqlite.py`), search for ALL the other implementations of the same protocol/interface/abstract
   class (e.g. `rest.py`, `graphql.py`). If there are uncovered siblings → add them to the plan or
   explicitly justify why they are not touched.

3. **Callers / call sites:** for every function or method whose signature the plan changes (adds
   parameters, changes types, etc.), find ALL the call sites in the codebase. If there are callers
   not covered by the plan → add them.

4. **Exports / imports:** if the plan adds new functions or classes to a module, check whether there
   is an `__init__.py` or barrel file that needs updating. If exports are missing → add them to the
   plan.

5. **Similar patterns:** if the plan modifies a pattern in one file (e.g. adding a permission check
   in `routes/users.py`), look for other files with the same pattern that also need the change (e.g.
   `routes/people.py`, `routes/auth.py`). Search with grep/glob, not from memory.

6. **The Spec's facts:** it tries to refute every `FACT-NN` and `ASSUME-NN` the spec declares in
   `## Facts about the code`, adds the claims the spec relies on and does not declare (`IMP-NN`), and
   judges each `writers` search (right, or too narrow with the search that should replace it).

**For a new spec, PLAN does not end without the scan's file and its receipt.** The scanner writes
its result to `.daw-work/impact-scan-{ticket}.md` (the spec's digest, one `holds|refuted` line per
declared ID, `Undeclared:` and `Writers:`). Validate it:

```bash
python3 .daw/scripts/impact_scan.py --validate .daw-work/impact-scan-{ticket}.md --spec docs/daw/specs/spec-{ticket}.md
```

It passes when the header names the ticket's own spec (`docs/daw/specs/spec-<ticket>.md` or
`fix-<ticket>.md`), the digest is that spec's as sealed now, every declared ID has its line, nothing is
refuted, and every undeclared claim and every writers search judged wrong has its reply in the spec
(`IMP-NN → …`, under `## Decisions`). A reply edits the spec, so validate the spec again and run the
scanner again. The PLAN → CODE edge refuses a new spec with no receipt for the scan's current content
(`impact_scan_receipt_missing`). A spec approved before #152 is not asked.

**Format of the report the scanner returns (include it when presenting the plan):**

```
┌─────────────────────────────────────────────────────────┐
│  PLAN — Impact Check                                     │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  ✅ Existence: [N] files verified                        │
│  ✅ Siblings: [N] parallel implementations reviewed      │
│  ✅ Callers: [N] call sites verified                     │
│  ✅ Exports: [N] modules verified                        │
│  ✅ Patterns: [N] files with a similar pattern reviewed  │
│                                                          │
│  Total files affected: [N]                               │
│  [complete file list]                                    │
│                                                          │
│  Gaps found and corrected: [N]                           │
│  [list of files added to the plan after the check that   │
│   were not in the original design]                       │
│                                                          │
└─────────────────────────────────────────────────────────┘
```

**If gaps are found:** fold them into the plan BEFORE presenting. Do not present a plan with known
gaps.

### Threat Modeling (MANDATORY when the ticket owes it)

Run `daw-threat-modeling` on the proposed design, applying **every rule in section 3 of
`.daw/rules/validation-rules.instructions.md`** (F-TM-01 to F-TM-07, W-TM-01 to W-TM-02):
- STRIDE analysis per component (F-TM-01).
- Trust boundary identification (F-TM-02).
- Every threat with a mitigation or a formally accepted risk (F-TM-03, F-TM-04).
- Sensitive data classification (F-TM-05).
- Reference to the spec's actual architecture, not generic boilerplate (F-TM-06).
- Encryption specified for PII/credentials (F-TM-07).
- If it finds CRITICAL/HIGH risks → fold the mitigations into the spec before writing it.

**Write the model here; validate it after the spec exists.** The threat model is written before the
spec on purpose — it is the last step that can still add files to the plan, and it regularly does.
But F-TM-06 checks the model against the spec's real architecture, so running the validator before
the spec has been written fails it every time, by construction: the document it compares against is
not there yet. That red is the documented path producing a failure nobody can act on, which is worse
than no check at all — it teaches the reader to discount a rule that is doing its job.

So the order within this phase is: write the model → fold its mitigations into the spec → write the
spec → run `validate_threat.py --spec docs/daw/specs/spec-{ticket}.md`. Nothing is skipped and
nothing is softened: F-TM-06 still has to pass against the real design, and it now can.

Result: `gates.threat` = `true`. The report is saved to `docs/daw/security/threat-{ticket}.md` — in the
template `daw-threat-modeling` defines, because `validate_threat.py` parses that structure and a
model nothing can parse is a model nothing can check. A PASSED run of that script writes
`.daw-sessions/threat-validated-<hash>`, and **the `threat` gate asks for it**: the boolean alone no
longer opens PLAN→CODE, and editing the model afterwards costs another run.

### Creating / updating the Spec

**NON-NEGOTIABLE RULE:** generating or modifying the spec is done EXCLUSIVELY through the
`daw-create-spec` skill. **Writing the spec inline from the agent is forbidden** — the skill
encapsulates the template, naming, location, `Spec loops` handling, update mode (which preserves
completed blocks) and output format.

- **New spec** (`docs/daw/specs/spec-{ticket}.md` does not exist): invoke the skill via the Skill tool
  with `skill="daw-create-spec"` in FEAT creation mode (do NOT write inline, do NOT read SKILL.md
  as a file). The skill generates `docs/daw/specs/spec-{ticket}.md` with the standard template and the
  data from the state.
- **Existing spec needing changes** (a FAILED loop, a PLAN ↔ DEFINE corrective loop, new
  requirements from the PRD): invoke the skill via the Skill tool with `skill="daw-create-spec"` in
  update mode (do NOT modify inline, do NOT read SKILL.md as a file). The skill reads the existing
  spec, appends new blocks at the end with sequential numbering, preserves completed blocks (`[x]`),
  and increments `Spec loops`.

### The what is an OpenSpec change
For a FEAT, the what is the OpenSpec change DEFINE wrote, `openspec/changes/{ticket-lowercase}-{short-name}/` (its `proposal.md` and
`specs/{capability}/spec.md`, validated and sealed by the `define` gate), and the spec writes only
the how: the blocks, their tests, the order between them and the gates. The spec carries one line,
`**OpenSpec change:** openspec/changes/<name>`, naming that change and no other (`F-SPEC-OS-01`), and
never copies a requirement, a scenario or a line of the proposal (`F-SPEC-OS-02`). Create the spec
with `daw-create-spec`, whose template names the change. The spec covers every
`FR-NN`, `NFR-NN` and `AC-NN` of the change, read from its `### Requirement:` and `#### Scenario:`
headings (F-SPEC-01, 02, 03, 12, 13, and F-VER-01 in VERIFY). If PLAN shows the what is wrong, go
back to DEFINE and change it there, through `daw-create-prd`. A ticket whose state has
no `what` was classified before 0.58.0 and keeps its PRD: its spec covers the PRD, from the PRD
variant of the template in `.daw/LEGACY-PRD.md`.

**Each scenario names its test (`F-SPEC-OS-03`).** With `specs: "daw"` in the state, PLAN writes one
line in every `#### Scenario:` of an ADDED or MODIFIED requirement of the change, right after its last
bullet:

    - **TEST** <file>::<name>

`<file>` is relative to the repository and `<name>` is a Required test of the spec, which names it as
`<file>::<name>` or lists the file in that block's **Files**. A MODIFIED requirement repeats all its
scenarios, so each needs its test there, also one whose behaviour stays. It is the only edit PLAN
makes in the change: any other one, a blank line included, fails, and validating the change again
from here does not approve it. Write these lines before `validate_spec.py` and before the impact
scan, which both seal the change with them, and commit the change with the spec. CODE writes the
tests: on the way into CLOSEOUT DAW looks each one up and refuses a scenario whose test does not
exist.

**A BUG.** One whose RCA says `**Described behaviour:** unchanged — <why>` is held to none of this: its
fix-plan answers to the RCA. One that has a change (it alters what is described) names it in its
fix-plan (`**OpenSpec change:**`, `F-SPEC-OS-01/02`), and each scenario of the change names its test as
above; a fix-plan has no blocks, so its `## Tests` name them whole, `<file>::<name>`. Beside those
lines PLAN edits neither the change nor the RCA, which DEFINE approved together. A BUG with no
`specs` in its state was classified before: its fix-plan owes no change, and one it names is held to
`F-SPEC-OS-01/02` alone.

The spec's receipt seals the change with it. **Editing the change after the spec is approved drops
the approval**: the spec gate refuses until `daw-validate-spec` passes again and the user approves
again. Never archive the change in this phase: with `specs: "daw"` in the state, DAW applies it to
`openspec/specs/` and archives it on the way into CLOSEOUT, and the seals hold, because a change is
sealed by its open path wherever its folder is. For a ticket with no `specs` (classified before),
the user runs `openspec archive` after the merge.

### Canonical template
The spec's template is defined by the `daw-create-spec` skill. **It is not duplicated here**, to
avoid drift between sources. The path is `docs/daw/specs/spec-{ticket}.md` (defined in
`.daw/rules/branches.instructions.md`).

### Post-write validation
- The skill automatically runs `daw-validate-spec` at the end of its execution, applying **every
  rule in section 2 of `.daw/rules/validation-rules.instructions.md`** (F-SPEC-01 to F-SPEC-27,
  W-SPEC-01 to W-SPEC-03). The rules are evaluated mechanically — no subjective interpretation.
  **100% coverage of the PRD's FRs is mandatory (F-SPEC-01): if an FR is not covered by any block →
  FAIL, not WARNING.**
- **If FAILED (there are FAILs):**
  - Present the FAILs to the user with options: (a) fix the spec to cover what is missing, (b)
    modify the PRD to remove/defer the requirement (requires re-approving the PRD).
  - Wait for the user's decision.
  - If they fix the spec → re-invoke the skill via the Skill tool with `skill="daw-create-spec"` in
    update mode to fold in the corrections (do NOT modify inline; the skill increments `Spec loops`
    and re-runs `daw-validate-spec`).
  - If they modify the PRD → corrective loop back to DEFINE (see the protocol).
  - Repeat until PASSED (0 FAILs).
- Count the spec's blocks so you can set `block` in the state on transition.

---

## If the type is BUG

### Inputs
- The fix description from the state's `title`
- The related PRD (if any) at `docs/daw/prd/prd-{ticket}.md`
- The project's stack: the "Stack" section of `AGENTS.md`

### Design Process
1. Analyze the problem in the code.
2. Identify the root cause.
3. Identify the files affected.
4. Design the correction.
5. **Impact check** (apply the same 6 checks as FEAT — see the section above). For BUG, the most
   relevant checks are: siblings (other implementations), callers (functions with a modified
   signature), and similar patterns.
6. Run `daw-threat-modeling` on the proposed design.
7. Present it to the user for approval (include the impact report).

> **Stability over elegance.** A BUG resolves a defect; it is not the moment to refactor. If it is
> a live production bug, prioritize the minimal correction and leave the cleanup for its own ticket.

### Creating / updating the Fix-Plan

**NON-NEGOTIABLE RULE:** generating or modifying the fix-plan is done EXCLUSIVELY through the
`daw-create-spec` skill. **Writing the fix-plan inline from the agent is forbidden** — the skill
encapsulates the template, naming, location and format.

- **New fix-plan:** invoke the skill via the Skill tool with `skill="daw-create-spec"` in BUG
  creation mode (do NOT write inline, do NOT read SKILL.md as a file). The skill generates
  `docs/daw/specs/fix-{ticket}.md` from the fix-plan template, which includes the **Rollback plan**
  section and a reference to the RCA written in DEFINE.
- **Existing fix-plan needing changes** (a FAILED loop, new findings from the analysis): invoke the
  skill via the Skill tool with `skill="daw-create-spec"` in update mode (do NOT modify inline, do
  NOT read SKILL.md as a file). The skill reads the existing fix-plan and applies the changes.

### Canonical template
The fix-plan's template is defined by the `daw-create-spec` skill. **It is not duplicated here.** The
path is `docs/daw/specs/fix-{ticket}.md`.

### Post-write validation
- The skill automatically runs `daw-validate-spec`, applying the applicable rules from section 2 of
  `.daw/rules/validation-rules.instructions.md` (F-SPEC-10, F-SPEC-11, F-SPEC-14 and F-SPEC-15 are
  mandatory for fix-plans, and F-SPEC-27 where the project sets `tests.levels`).
- **If FAILED:** present the FAILs and re-invoke the skill via the Skill tool with
  `skill="daw-create-spec"` in update mode to fold in the corrections (do NOT modify inline). Repeat
  until PASSED.
- There are no blocks in a fix-plan, so `block` stays `null`.

---

## Transition (applies to all tiers)

Requirements to advance:
1. The spec/fix-plan file exists on disk.
2. `daw-validate-spec` returned **PASSED** (0 FAILs per rules F-SPEC-01 to F-SPEC-27 of
   `.daw/rules/validation-rules.instructions.md`), which leaves
   `.daw-sessions/spec-validated-<hash>` — and the `spec` gate asks for a receipt matching the
   spec's **current** bytes, so an edit after validating means validating again.
3. `daw-threat-modeling` has run → `gates.threat` == `true`, with its own receipt.
4. The user approved the spec/fix-plan, **having seen the validator's whole checklist** — every rule
   ID with its ✅ / ⚠️ / ❌ — and the link to `<artifact>.validation.md`. An approval given on a
   summary is an approval of the summary.

## Re-entry from CODE (the spec was wrong)

CODE does not rewrite the spec — the write gate refuses it while the `spec` gate stands — so a spec
error found during implementation comes back here. `.daw/rules/code.instructions.md` owns the trip;
this is the half that happens on arrival.

- **`block` is not yours.** It stays exactly as CODE left it: the return is to the same block, and
  resetting it turns a corrective loop into a restart.
- **Correct only what the discrepancy is about.** Coming back with a spec that also grew three
  improvements nobody asked for makes the re-approval meaningless — the user cannot tell what they
  are agreeing to.
- **Re-validate** with `daw-validate-spec` (and the threat model if the change touches it — its gate
  came off too and is re-earned the same way). `Spec loops` goes up; `Loops since last human
  decision` resets only when a person decides something, and returning from CODE is the model's
  finding, not theirs.
- **The banner says where it came from.** An approval that does not know it is a re-approval is a
  rubber stamp, so the ask carries the origin and the reason:

  ```
  🙋 TU TURNO — ¿Aprobás la spec corregida?
     Volvimos de CODE (Block 2): [the discrepancy, in one line]
     Cambió: [what the spec says now that it did not say before]
     Al confirmar: PLAN → CODE, se re-ganan `spec` y `threat`, y sigue el Block 2
  ```

---

### Transition summary (MANDATORY before asking for confirmation)

Present to the user:

```
┌─────────────────────────────────────────────────────────┐
│  PLAN — Spec Ready                                       │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  Ticket: [ticket] — [title]                              │
│  Tier: [tier]                                            │
│                                                          │
│  Spec summary:                                           │
│    Implementation blocks: [N]                            │
│    Files to create: [list]                               │
│    Files to modify: [list]                               │
│    Tests planned: [N]                                    │
│                                                          │
│  Validation: ✅ PASSED ([N] checks, [N] warnings)        │
│  Threat model: ✅ docs/daw/security/threat-[ticket].md    │
│                                                          │
│  📄 You can review the full spec here:                   │
│     docs/daw/specs/spec-[ticket].md                      │
│                                                          │
│  → Shall we move on to the CODE phase?                   │
└─────────────────────────────────────────────────────────┘
```

For BUG (no blocks):

```
┌─────────────────────────────────────────────────────────┐
│  PLAN — Fix-Plan Ready                                   │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  Ticket: [ticket] — [title]                              │
│  Tier: [tier]                                            │
│                                                          │
│  Fix-plan summary:                                       │
│    Files to modify: [list]                               │
│    Correction steps: [N]                                 │
│    Tests planned: [N]                                    │
│    Regression risk: [Low/Medium/High]                    │
│                                                          │
│  Validation: ✅ PASSED ([N] checks, [N] warnings)        │
│  Threat model: ✅ docs/daw/security/threat-[ticket].md    │
│                                                          │
│  📄 You can review the full fix-plan here:               │
│     docs/daw/specs/fix-[ticket].md                       │
│                                                          │
│  → Shall we move on to the CODE phase?                   │
└─────────────────────────────────────────────────────────┘
```

Wait for the user's explicit confirmation.
> **Under `autonomy: "autopilot"` this arrow does not wait.** The state is still
> written, the gates are still owed and still refused by the hook, and the
> closing box is still shown — what goes away is the pause for a confirmation of
> something a receipt already attests. Three things stop the run anyway, in
> either mode: a decision nobody wrote down, a corrective loop at its ceiling,
> and a corrupt state. See `.daw/orchestrator.md` § Autonomy.

### On confirmation:

1. **Commit this phase's artifacts** with `Skill(skill="daw-commit")`: the spec/fix-plan, the threat
   model, the change with its TEST lines (`F-SPEC-OS-03`), and the ADR if one was written. Documentation commit — `📝 docs`, no source code. The
   design is on the record before a single line gets written against it.
2. Update `daw/tickets/<ID>/state.json`:
- `phase` → `"CODE"`
- Add `"spec": true` and `"threat": true` to `gates`
- `block` → `"1/{total}"` (for FEAT with blocks, indicating the current block) or `null` (for
  BUG)
- Add an entry to `history`: transition PLAN → CODE, **stamped with `ticket` and `tier`** (see `.daw/rules/state.instructions.md`)

---

**FORBIDDEN in this phase:**
- Writing product source code
- Modifying the PRD
- Committing anything other than this phase's own artifacts (never source code)
- Creating PRs
- Running code tests
