---
applyTo: '**'
version: 2.17.0
---

# Phase 3: CODE (Implementation)

**Goal:** implement the solution per the approved spec/fix-plan.

Read the state's `tier` to determine your behavior.

---

## NON-NEGOTIABLE RULE — Gates run through the Skill tool

The CODE gates (`daw-validate-arch`, `daw-test`, `daw-security-sast`) run **EXCLUSIVELY by invoking
the Skill tool** with `skill="<name>"`. **Running them by hand with Bash is FORBIDDEN.**

- ❌ NEVER run the test runner directly (`npx jest`, `npm test`, `pytest`, `go test`, `gradle test`,
  `xcodebuild test`, etc.). That skips what `daw-test` encapsulates: scope detection, generating
  missing tests, the auto-fix loop (max 3 attempts), and updating `gates.tests` in the state.
- ❌ NEVER run linters/architecture analysis by hand instead of `daw-validate-arch`.
- ❌ NEVER run SAST tools by hand instead of `daw-security-sast`.
- ✅ ALWAYS `Skill(skill="daw-test")`, `Skill(skill="daw-validate-arch")`,
  `Skill(skill="daw-security-sast")`.

Having Bash available is NOT authorization to reimplement a gate manually. If the skill uses Bash
internally, that is the skill's business — the main agent invokes the skill, not the runner.

**Single exception:** the project's type checker / linter (closeout step #2) IS run with Bash
directly, because no skill encapsulates it. Everything else goes through the Skill tool.

**What is enforced, said plainly.** No hook can tell a test run inside the skill's protocol from
one outside it, and a measured run acknowledged this rule and then ran the runner directly six
times — so pretending the sentence above is a gate would be the gap that reads as coverage. What
the FSM actually holds is downstream and cannot be talked past: `gates.tests` opens only on the
validated run report's receipt (`validate_tests.py`), and the block marker only on the reviews.
A direct runner invocation earns nothing and its numbers are not the record — the run that counts
is the one the report describes. The rule stands as the protocol's discipline; the receipt is its
enforcement.

---

## Self-check before running tests (MANDATORY in every block and closeout)

**Before ANY Bash command that runs tests** (`jest`, `npx jest`, `npm test`, `npm run test*`,
`pytest`, `go test`, `gradle test`, `xcodebuild test`, etc.), STOP and verify internally:

1. Am I in the CODE phase? → Yes: tests go through `Skill(skill="daw-test")`, not through Bash.
2. Have I already invoked `Skill(skill="daw-test")` for THIS specific block/closeout?
   - **NO** → STOP. Invoke `Skill(skill="daw-test")` first. The skill handles execution (detects
     scope, generates missing tests, auto-fix loop, updates `gates.tests`).
   - **YES** → is the command I am about to run part of the protocol the skill loaded, or a shortcut
     of my own? If it is a shortcut → STOP.

**If it fails → STOP:** `⚠️ Test self-check failed: I was about to run [command] without invoking
Skill(test) in this block.`

### Known ANTI-PATTERN (do NOT repeat it)

The most common failure mode: invoking `Skill(skill="daw-test")` in Block 1, then in Blocks 2..N
running `npx jest` / `npm test` directly "because I already did it before". **FORBIDDEN.** Every
block and every closeout (including the re-closeout after a fix) ALWAYS starts by invoking
`Skill(skill="daw-test")`. There is no "already ran it, skipping". The reflex "tests = jest" is NOT
authorization.

---

## Session Recovery

If this is a new session (the agent just started and `phase` was already `CODE`):
1. Read the spec/fix-plan from `docs/daw/specs/` (derived from the ticket).
2. Read `block` from the state to know which block we are on (e.g. `"2/5"`).
3. Report the current state to the user before continuing.

---

## Mandatory FIRST Action

**Before writing the first line of code:**
1. Invoke `Skill(skill="daw-validate-arch")` over the current codebase.
2. If it reports violations:
   - Show the report to the user.
   - **BLOCKED** until the existing violations are resolved, or documented as accepted technical
     debt.
3. If it passes → continue with the implementation.

---

## If the type is FEAT (or DOC or TASK, with a Spec)

### Block-by-block implementation — a subagent per block + two-stage review

**Each block is implemented by a fresh subagent, and you — the orchestrator — review it when it
comes back.** Do not implement the block yourself in the main context.

The reason is twofold. First, **isolation**: the implementer starts clean, with the spec and its
block, dragging in neither the earlier conversation nor the noise of previous blocks — which ties it
to the written contract instead of to what was said in passing. Second, **honest review**: whoever
reviews is not whoever wrote, which is the only way a review is worth anything.

**Several at once.** When `parallel.blocks` is above 1 (`daw.py config show` prints it; 1 unless the
organization or the person raised it) and the spec's blocks carry `Depends on:`, do not dispatch the
blocks yourself. After the mandatory first action, run

`python3 .daw/scripts/daw.py blocks <ID> --session <id>`

in the background, or with the longest time limit your shell takes: it runs for as long as the blocks
take, and started again it goes on from what is integrated. It does steps 1 to 5, 7 and 8 below for
every block, each in a headless run and a worktree of its own, up to `parallel.blocks` at once and in
the order the spec declares: the implementer, the two reviews by runs of their own, the tests with
`tests.local` set, one commit per block and the marker. What it exits with says what is left:

- **0**: every block is integrated. Read each `.daw-work/blocks/<ID>/block-<N>-report.md` and do step
  6 with the assumptions they declare, then the closeout.
- **1**: it ended before, and says why. Parked: say what the ticket waits for, and wait. Stopped with
  the command that ran it (a shell's time limit): run it again, it goes on where it was. Under
  `step-by-step` a reviewed block's commit waits for its approval: show the message in
  `.daw-work/commit-message.txt`, end your turn, and run the same command once they have answered.
- **2**: refused, with the reason (work not committed in the checkout, say): settle it and run it
  again.
- **3**: `parallel.blocks` is 1, or the spec was approved before its blocks declared an order: go on
  below.

Never implement, review or commit a block by hand beside it, and never touch its worktrees
(`<repository>--wt-<id>-block-<N>`).

For each block of the spec (starting from the one indicated in the state's `block`, or 1 at the
start):

1. **Announce:** "Implementing Block N of M: [name]".

2. **Dispatch the implementer.** Spawn via the Agent tool with `subagent_type="daw-implementer"`,
   passing it: the spec, **which block is theirs** (number, name and description), and the
   conventions from `AGENTS.md`. One subagent **per block** — not one for all of them.

   **With `tests.local` set** (`.daw/config.yml`), the implementer writes the block's Required
   tests first and runs `python3 .daw/scripts/daw.py test red <N>`: DAW runs each with the
   project's command and records that it exists and fails. Until that red receipt exists, the pre
   hook refuses a write to the block's production files (the files it lists that do not match
   `tests.local.paths` or the `paths` of a level of `tests.levels`). A command that cannot start leaves a `skipped` receipt: let through with a
   notice, refused under `tests.local.required: true`.

   **With `tests.levels` set**, `daw test` runs each test with the command of the level the spec marks it
   with, and VERIFY refuses one with no red run at its level (F-VER-09). An e2e test needs that run
   too: write it with the block's other tests, before the code. One that passes already is in the
   wrong block: a corrective loop back to PLAN moves it to the block whose code it needs.

   **A Required test keeps the file and the name the change gives it.** With `specs: "daw"` in the
   state, each scenario of the ticket's change names its test (`- **TEST** <file>::<name>`), and the
   edge into CLOSEOUT refuses one that does not exist. A test that has to be called something else, or
   live somewhere else, is a corrective loop back to PLAN: never edit the change here.

3. **Receive its report** and read it. It carries the status, the files touched, the tests, **the
   assumptions it made** and findings outside its scope. If it returned `BLOCKED`, do not push:
   resolve whatever stopped it (this may require a corrective loop back to PLAN) and dispatch again.

4. **Two-stage review** of what it returned. In this order, because they are different questions:
   - **(a) Does it meet the spec?** → `Agent(subagent_type="daw-module-verifier")` scoped to this
     block. Verifies that what got built is what the block asked for, no more and no less — **and
     that the TDD evidence is there**: the report must show the tests failing before implementation,
     with the assertions that broke. Missing or empty evidence = the block FAILS, however good the
     code looks. A test that never failed proves nothing.
   - **(b) Is it well built?** → `Agent(subagent_type="daw-arch-auditor")` over the files it
     touched. Verifies conventions and architecture against `AGENTS.md`.

   **An auditor's report is only a report with its closing line** — `HALLAZGOS: <N> — lista
   completa`, with `<N>` matching what it lists. A report without the line, or whose count does
   not match, is a report cut mid-write (measured live: thirteen findings, five delivered, and
   the user decided over five): relaunch the agent; never accept it, and never fill the gap
   yourself.

   If (a) fails → dispatch the implementer again with the correction. If (b) fails → same, with the
   violations pointed out. Either way, write the failing `.daw-work/review-block-N.md` **before** you
   dispatch the implementer again: that write is what counts the round, and with `models.roles` set
   the count decides the model the next attempt starts on. DAW sets that model on the call; you never
   choose or name one. The rounds are counted, not remembered: each content of
   `.daw-work/review-block-N.md` whose `verifier:` or `arch:` verdict is a failure is one round in
   the ticket's journal, and at `limits.review-rounds` (3 unless the config lowers it) the hook
   parks the ticket with `review-limit`, naming the block. Every forward transition then waits for
   `daw.py unpark <ID> --answer "…"`: raise it with the user, because the problem is probably in
   the spec, not in the code.

   **Land both verdicts on disk**: write `.daw-work/review-block-N.md` with a `verifier:` line
   (the module-verifier's verdict — spec compliance and the TDD evidence) and an `arch:` line
   (the arch-auditor's — conventions against `AGENTS.md`). Step 8's marker update refuses to
   advance without this file, because a measured run watched the auditor die mid-audit and the
   orchestrator review its own block "quickly, myself" — and the record kept no trace that the
   independent review had collapsed into self-judgement. If a review agent died, dispatch it
   again: your own reading of your own block is not one of the two verdicts, and writing it into
   the file as if it were is a false record, not a workaround.

5. **Mechanical gates for the block:** `Skill(skill="daw-test")` for the block's tests. **ALWAYS, in
   EVERY block** — do not assume that because you invoked it in the previous one you can run
   `jest`/`npm test` directly. See the self-check before running tests.
   - If it fails → go back to the implementer (max 3 attempts).
   - **Do NOT move to the next block while the tests fail.**

6. **Record the assumptions — on disk, not only in the conversation.** If the implementer
   declared assumptions, **show them to the user** before moving to the next block: an unreviewed
   assumption is a decision nobody made. And once reviewed, **append each one to
   `docs/daw/specs/decisions-{ticket}.md`** (`decision — who approved it — date — which block`),
   committed with the block. Not to the spec: while the `spec` gate stands, the spec is sealed
   against every write — the seal is what stops a pipeline editing an approved design — so a rule
   saying "add it to the spec" would be ordering a write the guard refuses. An approved assumption
   that lives only in the chat is a decision the record denies: measured on a live run, no
   document ever learned the rate limit was 60/min or why bcrypt was pinned — the user approved
   both, and a reader of the artifacts finds thresholds nobody chose. (A decision big enough to
   change the design is not an assumption — that is the corrective loop to PLAN, and it costs the
   re-approval.)

   And if implementing the block forced a decision the spec did not already make — a different data
   structure, a renamed module, one valid approach chosen over another — write it as an ADR through
   the `daw-create-adr` skill (`docs/adr/adr-NNN-title.md`) before committing, so the commit carries
   the decision and its reasons together. PLAN asks the same question about its own design; this is
   the half that only shows up once the code is being written.

   **Then, with `tests.local` set, run `python3 .daw/scripts/daw.py test green <N>`:** the block's
   tests and then the whole suite have to pass, and the receipt records the production files'
   bytes, which VERIFY's F-VER-07 compares. A failure names the failing test; fix it before the
   commit. Any later change to a production file makes the receipt stale: run `test green` again
   for every block F-VER-07 names before VERIFY.

7. **Commit the block** with `Skill(skill="daw-commit")`: its code and its tests, in one commit, with
   the tier's gitmoji. **One block = one commit** — the same rule
   `.daw/rules/commits.instructions.md` states for every other unit of work.

   The block has just passed the two reviews and its tests; that is a state worth keeping. Leaving
   three blocks uncommitted so they can share one commit at the end means a session that stops after
   the second one loses both — which is the exact loss the per-phase commit exists to prevent, one
   level down. **The commit goes before the state update**, so an interruption between the two leaves
   work committed and a block to redo, never a block marked done with nothing on disk.

   The `commit` gate stays untouched here: only the closeout edge's commit sets it (see the note in
   `.daw/rules/commits.instructions.md`).

8. **Update the block marker through the helper** — `python3 .daw/scripts/transition.py --block N/M --write
   --session <id>`, with the id the session start printed: the ticket is taken, and the helper refuses
   a write that names no session or another one (e.g. `--block 3/5`, or `--block none` if it was the last). This is an in-phase update: no
   history entry, no phase change, and the journal records the new value. The flag exists because
   this step used to say "update the state" with no sanctioned way to do it — the paths left were
   a hand Edit the reconstruction guard fails closed on, or the shell the method forbids, and a
   live run took each once.

   `--block N/M` means **block N is FINISHED** — reviews included. The helper and the hook both
   refuse the update while `.daw-work/review-block-N.md` (step 4) is missing its two verdicts.
   Do not set the marker on entering the phase: it is written after a block finishes, never
   before one starts. (A live run set `1/5` on arrival, which reads as "block 1 done" with no
   block implemented.)

   They refuse it too when a file the branch changed owes a step the ticket passed (a threat model, for
   a file in an authentication path no document named). The refusal names the step, the file and the
   commands that earn it here, in CODE: see "A step that comes up halfway", below.

9. **Report progress:** "Block N completed (N/M)."

> 🔎 **Why the implementer neither commits nor touches the state.** Its job is to write code inside a
> bounded scope and give an account of it. **The commit belongs to the orchestrator** — which commits
> once per block, at step 7, after the reviews it ran itself came back green — **and so does the
> state**. The invariant is who commits, not how often: if a subagent could move either, the state
> machine would break from the inside.

### When the spec is the thing that is wrong

Implementation is what finds the errors a spec could not: a block that names the wrong file, a
contract that contradicts the PRD, a test assigned to the block that cannot run it. **This is not a
question.** A failed validation never asks permission to be corrected — the corrective loop is
mandatory everywhere else in this method — and neither does this. What the loop is NOT allowed to be
is silent, and what it is NOT allowed to skip is the approval at the other end.

**The spec is not writable from CODE.** The write gate refuses it while the `spec` gate stands, and
the refusal is the point: a document that changes shape under a gate nobody re-earned is the one
thing the pipeline promises cannot happen. There is no version of this you fix in place.

So, on finding it:

1. **Stop the block.** Not at the end of the phase, not "noted for VERIFY" — there is no such place,
   and a deviation promised to a phase that has nowhere to put it is a deviation lost. Round 6
   measured exactly that: CODE found a real spec error, announced it would be recorded in VERIFY,
   and it never was.
2. **Say it out loud, with the flag up — and on disk.** Name the discrepancy, what the spec says,
   what the code needs, and that you are going back to PLAN because of it. Write that reason to
   `.daw-work/goback-proposal.txt` as `correction: <the discrepancy> — CODE -> PLAN`: the hook
   reads it before letting the edge through under `step-by-step`, and it is the move's durable record.
   (If what you found is a DECISION rather than a defect — two valid designs, an answer nobody
   wrote — that is the `ask:` lane, and the edge waits for the user's turn:
   `state.instructions.md` § Going back.) This is the signpost — the user is about to approve a
   spec for the second time, and an approval that does not know it is a re-approval is a rubber
   stamp.
3. **Take `CODE → PLAN`.** It is in the graph and it `clears` the `spec` and `threat` gates. Update
   the state through the helper like any other transition. **`block` stays where it is** — you are
   coming back to the same block, not restarting the phase.
4. **In PLAN: correct, re-validate, re-approve.** The spec's `Loops since last human decision`
   counter goes up like any other corrective loop, `F-SPEC-LOOP` caps it at 3, and the banner that
   asks for the approval says what brought you back:
   `🙋 TU TURNO — ¿Aprobás la spec corregida? (volvimos de CODE · Block 2: <la discrepancia>)`.
5. **Return to CODE** by the ordinary edge, re-earning `spec` and `threat`, and resume the block you
   left.

> **What does NOT come back here.** A block whose CODE is wrong against a spec that is right is a
> correction inside CODE — dispatch the implementer again (step 4). The trip to PLAN is for when the
> document is wrong, and the test of which one it is: after the change, does the spec say something
> different from what it said before? If yes, it is PLAN's.

### Session Rule
The user can say "stop here" or close the session between blocks. Progress is recorded in the
state's `block`. On resume, work continues from the last incomplete block.

---

## If the type is BUG

### Direct Implementation

1. Read the fix-plan from `docs/daw/specs/fix-{ticket}.md`.
2. Implement all the fix-plan's steps in sequence.
3. Write the specified tests. The **regression test comes first**: it must reproduce the bug and
   fail BEFORE the fix, then pass after it. That is the evidence the fix addresses the real cause.
4. **Verify the rollback plan:** confirm the fix-plan's rollback steps are still valid after the
   implementation.
5. Invoke `Skill(skill="daw-validate-arch")`.
   - If it fails → fix and re-run (max 3 attempts).
6. Invoke `Skill(skill="daw-test")`.
   - If it fails → fix and re-run (max 3 attempts).

> **Stability over elegance.** A BUG resolves a defect; it is not the moment to refactor.

---

## A step that comes up halfway

The ticket passed the gate of a step because no file it named owed it, and now a file does. Two things
stop you, and both give the commands:

- **The write of a sensitive file** (an authentication path, a migration, a secret) is refused until
  its threat model is made. Nothing is written. Do not look for another way to write the file: a shell
  that writes it is stopped at the marker and at the edge, and `daw verify` fails the pull request.
- **The block marker and the next edge** are refused for any other step too (a Spec, a change).

Earn it where you are, in CODE, VERIFY or CLOSEOUT: write the document, show it to the user as its
phase would, run its validator, and `python3 .daw/scripts/transition.py --claim <gate> --write`. The
ticket, the branch, the commits, the receipts and the block marker stay as they are. A `spec` needs the
impact scan too (`daw-impact-scanner`, then `impact_scan.py --validate`). Except in a BUG, the Spec
comes before the threat model, which is checked against it. Go back a phase instead only when what was
decided there has to change.

`history.md` says which file added which step, and it holds: from a refused write on, and for a file
git tracks from the marker or the edge on, putting the file back does not take the step away. A
`--claim define` in CLOSEOUT comes after the change was applied: go back to VERIFY and take the edge
again.

---

## Closeout Sequence (MANDATORY, every tier that reaches CODE)

> **Where it goes next.** Every type goes to **VERIFY**; a QUICK-FIX opened before has none: it
> transitions straight to **CLOSEOUT** (`CODE → CLOSEOUT`, gates `define`, `tests`,
> `sast`). The types take `CODE → VERIFY`, with the gates `tests` and `sast`
> when the ticket owes them (`daw steps <ID>`). What the branch really changed counts now, and not
> only what the documents named: run `daw steps <ID>` before the edge, and earn here a step it lists
> that an earlier edge passed ("A step that comes up halfway", below). The graph is the authority; taking the other edge is a refused write,
> not a detour.

Once the WHOLE implementation is complete (all blocks or all steps):

### 1. Full test suite
Invoke `Skill(skill="daw-test")` (the whole suite, not just the new tests).
- If it FAILS → fix. Do not advance. Max 3 attempts.
- If it PASSES → **write the run report** to `docs/daw/reports/tests-{ticket}.md` and validate it:
  `python3 .daw/scripts/validate_tests.py docs/daw/reports/tests-{ticket}.md --tier <tier>`.
  The rules are `F-TEST-01` to `F-TEST-08` and `W-TEST-01` in
  `.daw/rules/validation-rules.instructions.md` §6: the runner and the exact command, counts that
  add up, every failure named, three coverage numbers against a floor quoted from the project, every
  skip explained, one run per report, and zero failures. A PASSED run writes the receipt the `tests`
  gate demands.
- `gates.tests` = `true` only with that receipt on disk. That receipt is about your report, not a
  run DAW made — it says the report of the run you did is complete enough to be read and re-run by
  someone else. The runs DAW makes itself are `daw test red|green <block>` (with `tests.local`).
- **Re-closeout after a fix:** if you corrected something and need to revalidate the suite,
  **invoke `Skill(skill="daw-test")` again** — do NOT run `npm run test:all`/`npx jest` directly.
  The re-closeout is NOT an exception to the rule.

### 2. Type checker / Lint
Run the project's type checker and linter (if they are configured in `AGENTS.md`, "Stack" section).
- If it FAILS → fix. Max 3 attempts.
- If it PASSES → record the result in the test report (`W-TEST-01` asks for it there, and F-VER-05
  will ask for it again in VERIFY) and continue to SAST.

Report format:
```
┌─────────────────────────────────────────────────────────┐
│  Type checker / Lint — [PASSED | BLOCKED]                │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  [Errors found, with file:line — description]            │
│                                                          │
│  Total: [N] errors                                       │
│  Next: [fix N errors | continue to SAST]                 │
└─────────────────────────────────────────────────────────┘
```

### 3. SAST — Static Security Analysis
Invoke `Skill(skill="daw-security-sast")`.

**BLOCKING GATE.** If it finds vulnerabilities:
- Show the report to the user.
- Spawn an agent via the Agent tool with `subagent_type="daw-sec-auditor"` for triage (true positive
  vs false positive). Do NOT read AGENT.md as a file. Its report must end with the closing line
  (`HALLAZGOS: <N> — lista completa`, count matching) — without it, relaunch: a cut report and a
  finished one look identical, and that is exactly the trap.
- Fix the vulnerabilities confirmed as true positives.
- Re-invoke `Skill(skill="daw-security-sast")`. Max 3 attempts.
- Only when it PASSES: add `"sast": true` to `gates`.

If it finds no vulnerabilities:
- `gates.sast` = `true`.

### 4. The decisions record

**Before the edge out of CODE, `docs/daw/specs/decisions-{ticket}.md` must exist** — the FSM
refuses `CODE → VERIFY` (and the `CODE → CLOSEOUT` of a QUICK-FIX opened before) without it. Step 6 has been appending
to it block by block; if this ticket genuinely decided nothing outside its approved documents, the
file says exactly that:

```
No decisions were approved outside the spec during this ticket.
```

That sentence is not bureaucracy: it turns "nobody wrote the decisions down" and "there were no
decisions" into different states on disk. Measured on a general run, a ticket closed CODE carrying
a stack decision, two accepted risks and an approved split — every one approved in a picker, none
anywhere a reader of the artifacts could find. Commit the file with the closeout.

### 5. Transition

Only if `gates.tests` AND `gates.sast` are `true`:

Present the summary to the user:
```
┌─────────────────────────────────────────────────────────┐
│  CODE — Implementation complete                          │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  Ticket: [ticket] — [title]                              │
│  Tier: [tier]                                            │
│  Blocks: [completed]/[total] (or N/A for a fix)          │
│                                                          │
│  Results:                                                │
│    ✅ /daw-validate-arch: PASSED                         │
│    ✅ /daw-test: PASSED ([X] tests)                      │
│    ✅ /daw-security-sast: PASSED                         │
│                                                          │
│  Do you approve moving to the verification phase?        │
└─────────────────────────────────────────────────────────┘
```

> **Under `autonomy: "autopilot"` this arrow does not wait.** The state is still
> written, the gates are still owed and still refused by the hook, and the
> closing box is still shown — what goes away is the pause for a confirmation of
> something a receipt already attests. Three things stop the run anyway, in
> either mode: a decision nobody wrote down, a corrective loop at its ceiling,
> and a corrupt state. See `.daw/orchestrator.md` § Autonomy.

After the user approves:
1. **Commit whatever the closeout produced** with `Skill(skill="daw-commit")`: the fixes the full
   suite, the linter or SAST demanded, with the tier's gitmoji.
   - **FEAT:** each block was already committed at step 7 of its loop. This commit covers only
     what the closeout itself changed.
   - **BUG, and any ticket with no Spec:** there are no blocks, so this is the implementation's commit — code +
     tests, committed here because here is where it is green.
   - **If the working tree is clean**, commit nothing. The record is already on the branch; an empty
     commit to mark the phase is noise.
2. Update the state:
   - `phase` → `"VERIFY"`
   - Add an entry to `history`: transition CODE → VERIFY, **stamped with `ticket` and `tier`** (see `.daw/rules/state.instructions.md`)

---

## Active Conventions

Follow these strictly during implementation:
- The project's architecture conventions ("Architecture conventions" section of `AGENTS.md`) for
  structure and patterns.
- `.daw/rules/testing.instructions.md` for tests.
- `.daw/rules/security.instructions.md` for secure coding practices.

---

**FORBIDDEN in this phase:**
- Modifying the spec/fix-plan
- Modifying the PRD
- Committing a block before its two reviews and its tests came back green. **The implementer
  subagent never commits at all** — the orchestrator does, one commit per block, plus whatever the
  closeout changed
- Creating PRs
- Skipping the closeout sequence (tests + SAST)
