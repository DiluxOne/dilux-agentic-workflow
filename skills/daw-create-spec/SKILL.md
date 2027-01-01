---
name: daw-create-spec
description: >
  Creates a new spec or fix-plan from an approved OpenSpec change or a fix diagnosis.
  Trigger: /daw-create-spec, during DAW's PLAN phase.
---

# Skill: /daw-create-spec

## Description
Creates a new spec or fix-plan from an approved OpenSpec change or a fix diagnosis, or updates an
existing one.

### What a spec is, and what it is not

**A spec says how the thing in the change gets built, and everything in it traces back to something
the change asked for.** Components, files, data structures, endpoints, the order of the work, split
into blocks that can each be verified on their own. Where the change is technology-free on purpose,
this is where the technology is chosen and the reasons are written down.

**It does not introduce requirements.** If building the design reveals something the product has to
do that the change never said — a rule, a limit, a behaviour — that is not a line to add here. It is a
corrective loop back to DEFINE, and the loop exists precisely so that requirements keep coming from
one place. A requirement smuggled into a spec is a requirement no acceptance criterion covers, and
VERIFY checks the criteria.

It is binding, unlike an ADR: what it says is what CODE implements, and the blocks it declares are
what the implementation is judged against.

## Inputs
- The OpenSpec change DEFINE wrote, `openspec/changes/{ticket-lowercase}-{short-name}/` (for
  FEATURE, once `gates.define` is true)
- The ticket info in `daw/tickets/<ID>/state.json` (for FIX)
- The `tier` from `daw/tickets/<ID>/state.json`
- The project's architecture conventions (`AGENTS.md`)

## Execution Protocol

### Creation mode — FEATURE (full spec)
1. Read the change DEFINE wrote and the `define` gate sealed:
   `openspec/changes/{ticket-lowercase}-{short-name}/proposal.md` and its
   `specs/{capability}/spec.md`. Its `### Requirement: FR-NN` / `NFR-NN` headings are the
   requirements, its `#### Scenario: AC-NN` headings the acceptance criteria. Step 7 adds its TEST
   lines and nothing else: a change to the what goes back to DEFINE.
2. Read the architecture conventions.
3. Put the one link in the header: `**OpenSpec change:** openspec/changes/<name>`, naming that
   change, the ticket's, and no other (`F-SPEC-OS-01`).
4. Extract tasks by category: schema/model, business logic, endpoints/API, views/UI, testing,
   scaffolding.
5. Produce the document from the template below: header, summary, numbered blocks with atomic
   tasks, execution order, final verification — never a `### Requirement:`, a `#### Scenario:` or a
   line copied from the proposal (`F-SPEC-OS-02`). Every FR, NFR and AC of the change is covered, by
   its ID.
6. Every block carries: files to create/modify, logic, required tests, completion criterion. List
   the test files under **Files** too. **Each test says its level** in parentheses, right after its
   name in backticks: `` `<file>::<name>` (unit) ``, or `(integration)`, or `(e2e)`, exactly one. When
   `.daw/config.yml` sets `tests.levels`, F-SPEC-27 refuses a test with no level or with two, one whose
   file is not under its level's `paths`, and a listed file that matches a level's `asks` when no test
   of the spec is of that level. A level with `asks` and no `paths` is not set up yet: it warns with
   the ticket that sets it up, and refuses when it has `blocks: true`. Never mark a test with a level it
   is not of to pass. CODE runs each test with its level's command before the block's code, and it has to
   fail there (F-VER-09): put an e2e test in a block that adds code it needs, not in one of tests alone.
7. **Name each scenario's test in the change** (`F-SPEC-OS-03`), when the state has `specs: "daw"`:
   one line right after the last bullet of every `#### Scenario:` under ADDED or MODIFIED, with a
   Required test of the spec, and no other edit, not even a blank line:

   ```markdown
   #### Scenario: AC-01 Owner exports the filtered list
   - **WHEN** the owner asks for an export of a filtered list
   - **THEN** THE system SHALL return a CSV with one row per invoice the filter shows
   - **TEST** tests/test_export.py::test_export_filtered
   ```

   The file is relative to the repository. The spec names the same test, as
   `` `tests/test_export.py::test_export_filtered` `` or by its name in a block whose **Files** list
   `tests/test_export.py`. A MODIFIED requirement repeats all its scenarios, so each needs its test in
   this spec, also one whose behaviour stays; a REMOVED one owes none. Do it before
   `validate_spec.py` and before the impact scan: both seal the change with these lines. The test
   itself is CODE's to write, with that name in that file: a scenario whose test does not exist stops
   the ticket on its way into CLOSEOUT.

A ticket whose state has no `what` was classified before 0.58.0 and keeps its PRD: its
spec answers to `docs/daw/prd/prd-{ticket}.md`, from the PRD variant in `.daw/LEGACY-PRD.md`.

### Creation mode — FIX (lightweight fix-plan)
1. Read the diagnosis of the problem.
2. Identify the root cause and the affected files.
3. Produce the document: problem, root cause, solution with steps, tests, regression risk.

**When the FIX has an OpenSpec change** (its RCA has no `**Described behaviour:**` line, because the fix
alters what is described), the fix-plan names it under its title, `**OpenSpec change:**
openspec/changes/<name>`, and writes only the how (`F-SPEC-OS-01/02`). Name each scenario's test in the
change as in step 7 above (`F-SPEC-OS-03`), and the same test in the fix-plan's `## Tests`, whole, since
it has no block to say the file: `` - [ ] `tests/test_export.py::test_header` (unit) — regression
test ``. Edit nothing else of the change, nor of the RCA. A FIX whose RCA says `unchanged` names no change.

The **Rollback plan** is mandatory for FIX (F-SPEC-15), and the fix-plan references the RCA that
DEFINE produced (`docs/daw/specs/rca-{ticket}.md`) — the reference is a convention of the tier, not
an F-SPEC rule. If
reverting really is trivial, the section still has to exist and say so — QUICK-FIX is the tier for
changes too small to deserve one, and it has no PLAN phase at all.

### Update mode (existing spec)
1. Read the existing spec and the change it names.
2. Identify already-completed tasks (`[x]`).
3. Identify new requirements not yet covered.
4. Append new blocks at the end with sequential numbering.
5. Preserve completed blocks — never modify them.
6. Increment `Spec loops` in the header — and `Loops since last human decision` too, unless this
   round is applying an answer a human just gave, in which case that one resets to 0 and their
   answer is recorded in the spec.

## Spec Template (FEATURE)

The what is the OpenSpec change DEFINE wrote and the `define` gate sealed; the spec names it in one
line and writes only the how. (A ticket whose state has no `what` was classified before 0.58.0 and
keeps its PRD: its spec takes the PRD variant in `.daw/LEGACY-PRD.md`.)

```markdown
# Spec {ticket}: [Title]

**OpenSpec change:** openspec/changes/{ticket-lowercase}-[name]

| Field | Value |
|-------|-------|
| Ticket | [ticket] |
| Tier | FEATURE |
| Date | [timestamp] |
| Spec loops | 0 |
| Loops since last human decision | 0 |

## Summary
[How the change is built, in 3–5 lines. What it is lives in the change, not here.]

## Coverage: change → blocks
| Requirement | Covered by |
|---|---|
| FR-01 | Block 1 |
| FR-02 | Block 2, Block 3 |
| NFR-01 | Strategy: [how it is met] |

## Facts about the code
[What this design rests on in today's code, each with an ID. `validate_spec.py` checks every one
against HEAD with `check_facts.py` before it writes the receipt (F-SPEC-20/21), and a refuted one
is a FAIL. One line, `None — <why>`, when the Spec rests on no fact.]
- FACT-01 quote supports: Block-1
  file: path/to/file.ts
  line: 42
  text: `export function loadConfig(`
- FACT-02 writers supports: Block-2
  search: `saveTicket(`
  in: src/
  files: src/routes/tickets.ts, src/jobs/import.ts
- FACT-03 absent supports: Block-1
  text: `legacyTicketForm`
  in: src/
  control: `export function`
- ASSUME-01 unverified supports: Block-1
  text: `the queue delivers each message at least once`

## Decisions
[One line per false assumption: `ASSUME-NN → decision: <what replaces it>` (F-SPEC-22). One whose
truth changes what the change asks for is `ASSUME-NN → changes the PRD`: that is a FAIL, and the
ticket goes back to DEFINE through the go-back. One line per reply to the impact scan:
`IMP-NN → <reply>`. "None" when there is nothing to decide.]

## Block 1 — [name]

**Depends on:** none
[The blocks this one waits for, by number: `none`, or `1, 3`. The line is read by code
(F-SPEC-11, 17, 18): CODE starts a block when every block it names is integrated. Two blocks that
list the same file declare an order between them (F-SPEC-19).]

**Files**
- `path/to/file.ts` (new) — [what it does]
- `path/to/other.ts` (modified) — [what changes]
- `path/to/file.test.ts` (new) — [the block's tests]

**Logic**
[What this block implements, citing the facts it rests on by ID (FACT-01).]

**Runs it** *(only if the block adds a piece: a file marked `(new)` that is not a test, or a
`**New piece**` label)*
- run by: [what calls or starts it — a route table, a hook, a scheduler, an import]
- dead if: [what could leave it dead with no error — an unregistered route, a wrong path]

**API contract** *(only if it creates/modifies an endpoint)*
- Method + path: `POST /api/...`
- Request: fields with types
- Response: fields with types
- Error codes: [list]
- Auth: [which authentication/authorization applies]

**Data model** *(only if it creates/modifies a schema — or reuses one)*
- Entity, fields with types, constraints (nullable, unique, FK, default), indexes.
- A block that only REUSES a schema an earlier block declared still fills this section, restating
  the constraints by name: *"Reuses `ticket` from Block 2 — no schema change; constraints as
  declared there: NOT NULL, default, index on estado."* The validator reads each block alone, so
  "same table as above" names no constraint and fails F-SPEC-08. Measured three times, by two
  different models, in the same place: this sentence is the shape that passes.

**Input validation** *(only if it accepts input)*
- Type, maximum length, format, allowed values.

**Error handling**
- [Which errors can occur, and how each is handled.]
- [If this block has none of its own, say exactly that in ONE bullet — "Sin condiciones de error
  propias: …" / "None — …" — and nothing else. Do not borrow an error from another block to fill
  the section. A block that takes input or touches a schema may not declare this: data that
  arrives can arrive wrong.]

**Required tests**
[One bullet per test: `<file>::<name>`, then its level, `(unit)`, `(integration)` or `(e2e)`.]
- [ ] `path/to/file.test.ts::[test name]` (unit) — validates AC-xx
- [ ] `path/to/file.test.ts::[sad path test]` (unit) — invalid input
- [ ] `path/to/file.test.ts::[a test that enters through the real entry point]` (integration) — entry point *(when the block adds a piece)*
- [ ] `path/to/file.test.ts::[the test that settles an unverified assumption]` (unit) — ASSUME-01

**Completion criterion**
[Verifiable, e.g. "tests X and Y pass and the endpoint returns 201 with the created id".]

## Block 2 — [name]
[Same structure.]

## Going back
[Mandatory when the change writes data, changes a format others read or sends something: how to
go back when reverting the pull request is not enough. "Reverting the pull request is enough" when
it is. W-SPEC-03 warns when a
Spec that writes, changes a format or sends something says nothing here.]

## Final verification
[What has to hold once every block is done.]
```

### The spec, in the shape the validator reads

The template above is a skeleton, and a skeleton cannot be validated: every bracketed row is a
placeholder the validator drops on purpose, so an unfilled document fails and should. This is the
same document filled in — one block, complete — and it is what `validate_spec.py --tier FEATURE`
is run against. It exists because the first live FEATURE run wrote a spec from the skeleton alone
and was refused by F-SPEC-07, F-SPEC-09 and F-SPEC-16, and the model's way out was reading the
validator's source to learn the shape — knowledge that belongs here. Three couplings are
load-bearing:

- **F-SPEC-07** looks inside `API contract` for all five items — method+path, request, response,
  error codes, auth. An endpoint block missing any one of them is refused by name.
- **F-SPEC-09**: a block whose surface takes input (a form, a payload, params) MUST carry
  `Input validation` — and may not declare "no error conditions of its own", because data that
  arrives can arrive wrong.
- **F-SPEC-16** COUNTS, per block: at least as many sad-path tests as `Error handling` bullets. A
  test counts as sad-path when its line names the failure — invalid/inválido, missing/faltante,
  rejected/rechazado, duplicate/duplicado, unauthorized/no autorizado, forbidden, timeout,
  conflict, error — in either language. Two error bullets with one sad-path test is a refusal,
  however good that test is.

```markdown
# Spec {ticket}: Alta pública de tickets

**OpenSpec change:** openspec/changes/{ticket-lowercase}-alta-publica

| Field | Value |
|-------|-------|
| Ticket | {ticket} |
| Tier | FEATURE |
| Date | 2026-08-24 |
| Spec loops | 0 |
| Loops since last human decision | 0 |

## Summary
Un endpoint público recibe el alta de un ticket, la valida y la persiste. Un solo bloque: el
formulario y su ruta.

## Coverage: change → blocks
| Requirement | Covered by |
|---|---|
| FR-01 | Block 1 |
| NFR-01 | Strategy: render server-side sin bundle JS, p95 medido bajo 3 s |

## Facts about the code
None — the form, its route and its table are new; nothing here rests on existing code.

## Block 1 — Formulario público de alta

**Depends on:** none

**Files**
- `app/routes/public.py` (new) — las rutas del formulario
- `tests/test_public.py` (new) — sus pruebas

**Logic**
Implements FR-01: the anonymous form posts a ticket and receives its id.

**Runs it**
- run by: the app's route table, which mounts `app/routes/public.py` at startup.
- dead if: the router is not mounted, and `POST /tickets` answers 404 with no error logged.

**API contract**
- Method + path: `POST /tickets`
- Request: titulo (str), email (str)
- Response: id (int), estado (str)
- Error codes: 400, 422
- Auth: public, no authentication

**Data model**
- Entity ticket: id (PK), titulo (not null), estado (default "Pendiente"), index on estado.

**Input validation**
- titulo: str, max 200, required.
- email: valid address format, max 254, required.

**Error handling**
- titulo ausente — 400 naming the field; nothing persisted.
- email malformado — 422; nothing persisted.

**Required tests**
- [ ] `tests/test_public.py::test_alta_devuelve_id` (unit) — validates AC-01, entry point: posts through the running app
- [ ] `tests/test_public.py::test_titulo_faltante_400` (unit) — the missing field is refused (sad path)
- [ ] `tests/test_public.py::test_email_invalido_422` (unit) — the malformed email is refused (sad path)

**Completion criterion**
The three tests pass and `POST /tickets` returns 201 with the created id.

## Block 2 — [a block that reuses Block 1's schema]

**Depends on:** 1

**Files**
- `app/routes/listing.py` (new) — el listado protegido
- `tests/test_listing.py` (new) — sus pruebas

**Logic**
Implements FR-02: the listing reads the tickets Block 1 persists.

**Runs it**
- run by: the same route table, which mounts `app/routes/listing.py`.
- dead if: the route is mounted under another prefix, and the listing is never reached.

**Data model**
- Reuses `ticket` from Block 1 — no schema change; constraints as declared there: NOT NULL,
  default "Pendiente", index on estado.

**Input validation**
- estado (query): one of the fixed states, optional.

**Error handling**
- estado desconocido — 422; the list is not computed.

**Required tests**
- [ ] `tests/test_listing.py::test_listado_por_estado` (unit) — validates AC-02, entry point: lists through the running app
- [ ] `tests/test_listing.py::test_estado_invalido_422` (unit) — the unknown state is refused (sad path)

**Completion criterion**
Both tests pass and the listing filters by estado.

## Going back
Mandatory here, because the change writes data. Reverting the pull request is not enough: the
tickets already written stay. The table is dropped
only after they are exported, and the export is kept for 30 days.

## Final verification
`validate_spec.py --tier FEATURE` passes on this document and the endpoint answers as contracted.
```

Name every sad-path test with the failure word its error bullet uses — `faltante`, `inválido`,
`rechazado` (or `missing`, `invalid`, `rejected`) — because F-SPEC-16 pairs errors to tests by
those words, and a test called `test_post_sin_email` names none of them. Block 2 above is not
decoration: the block that reuses an earlier schema is where two different models failed
F-SPEC-08 three times, and its Data model sentence is the accepted shape, verbatim.

The receipt `daw-validate-spec` writes seals this spec and every file of the change it names:
editing the change after approval drops the approval.

## Fix-Plan Template (FIX) — canonical

```markdown
# Fix-plan {ticket}: [Title]

| Field | Value |
|-------|-------|
| Ticket | [ticket] |
| Tier | FIX |
| RCA | docs/daw/specs/rca-{ticket}.md [FIX only] |
| Date | [timestamp] |
| Spec loops | 0 |
| Loops since last human decision | 0 |

## Problem
[What is failing, and how it manifests.]

## Root cause
[The technical cause, not the symptom.]

## Solution — steps
1. `path/to/file.ts:NN` — [what changes]
2. ...

## Dependencies between steps
[Order, if it matters. "None" if the steps are independent.]

## Facts about the code
[The same section as the FEATURE Spec's: each fact the fix rests on, checked against HEAD before
the receipt is written. One line, `None — <why>`, when it rests on none.]
- FACT-01 quote supports: step-1
  file: path/to/file.ts
  line: NN
  text: `the line the root cause names`

## Decisions
[`ASSUME-NN → decision: …` for each false assumption; "None" when there is nothing to decide.]

## Error handling
- [error condition] — [the code, the message, and what the caller does about it]

## Tests
[Each test whole, `<file>::<name>`, since no block says its file, then its level.]
- [ ] `path/to/file.test.ts::[test name]` (unit) — **Regression test**: reproduces the original bug:
      fails BEFORE the fix, passes AFTER.
- [ ] `path/to/file.test.ts::[test name]` (unit) — [one test per error condition above, naming it —
      F-SPEC-16 counts them]

## Regression risk
[Low/Medium/High + what could break.]

## Rollback plan *(mandatory)*
- Steps: [how to revert] — or "trivial: revert the commit", stated explicitly
- Indicators: [what tells you to apply it]
```

> The `FR-`/`NFR-`/`AC-` identifiers and these section names are what `daw-validate-spec` matches on
> (rules F-SPEC-01 to F-SPEC-27; F-SPEC-17 to 19 are the order between blocks, F-SPEC-20 to 26 the
> facts and the new pieces, F-SPEC-27 the level of each test). Write the *content* in the user's language, but keep the
> identifiers and the structure as written here.

### The fix-plan, in the shape the validator reads

The template above is a skeleton, and a skeleton cannot be validated: every bracketed row is a
placeholder the validator drops on purpose, so an unfilled document fails and should. This is the
same document filled in, and it is what `validate_spec.py --tier FIX` is run against — errors as a
list because F-SPEC-16 counts them against the tests that name them, and prose in the error section
counts as none.

```markdown
# Fix-plan {ticket}: The config loader eats the trailing newline

| Field | Value |
|-------|-------|
| Ticket | {ticket} |
| Tier | FIX |
| RCA | docs/daw/specs/rca-{ticket}.md |
| Date | 2026-08-05 |
| Spec loops | 0 |
| Loops since last human decision | 0 |

## Problem
`loadConfig()` returns the file without its final newline, so every rewrite of the config produces a
whole-file diff and three reviewers have now asked why.

## Root cause
`readText().rstrip()` was written to strip a BOM and takes the trailing newline with it.

## Solution — steps
1. `src/config/loader.ts:41` — strip the BOM only, with `replace(/^﻿/, "")`.
2. `src/config/loader.ts:58` — write back the text that was read, unmodified.

## Dependencies between steps
None; the two steps are independent.

## Facts about the code
None — the example's code is not in this repository; in a real fix-plan, the line the root cause names is a `quote` fact that step 1 cites.

## Error handling
- The file cannot be read — `ConfigUnreadable` naming the path; the caller falls back to defaults
  and logs once.
- The file is not valid UTF-8 — the same error, with the byte offset; the fallback is the same.

## Tests
- [ ] `src/config/loader.test.ts::keeps the trailing newline` (unit) — **Regression test**: a config
      with a BOM keeps its trailing newline: fails BEFORE the fix, passes AFTER.
- [ ] `src/config/loader.test.ts::falls back when unreadable` (unit) — an unreadable file surfaces the
      `ConfigUnreadable` error, and the defaults are used.
- [ ] `src/config/loader.test.ts::reports the invalid byte` (unit) — a file with an invalid UTF-8 byte
      reports the offset and falls back the same way.

## Regression risk
Low — the only caller is the config writer, and its output is asserted byte for byte.

## Rollback plan *(mandatory)*
- Steps: trivial: revert the commit
- Indicators: config rewrites start showing whole-file diffs again
```

## Granularity Rules
- At most ~200 lines of code per task.
- 2+ concrete, verifiable checkboxes per task.
- List EVERY file that gets created/modified.
- Explicit dependencies: one `**Depends on:**` line in every block, read by code.

## Output Format
```
┌─────────────────────────────────────────────────────────┐
│  /daw-create-spec — [Created | Updated]                  │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  File: [path]                                            │
│  Type: [spec | fix-plan]                                 │
│  Blocks: [N] (N new)                                     │
│  Tasks: [N]                                              │
│  Checkboxes: [N]                                         │
│  Spec loops: [N] (since last human decision: [N])        │
│                                                          │
│  Next: review and confirm to move on                     │
└─────────────────────────────────────────────────────────┘
```

## Updating the ticket's state
- `gates.spec` → `true` once the user approves the spec. The path is derived from the ticket:
  `docs/daw/specs/spec-{ticket}.md` or `docs/daw/specs/fix-{ticket}.md`.
- `block` → `"1/N"` where N is the number of blocks (FEATURE only, indicating the current block).
  `null` for a fix-plan (FIX have no blocks).

## Language

Write the spec's content in the language the user is working in, keeping the identifiers and section
names above.
