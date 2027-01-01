# The PRD format (legacy)

**Retired in 0.58.0; valid only for a ticket whose state has no `what`.** It is removed in 0.59.0.

Until 0.58.0 a FEATURE's what could be a PRD, `docs/daw/prd/prd-{ticket}.md`, chosen per project by
the `spec-format` setting of `.daw/config.yml`. Since 0.58.0 a new ticket records `what: openspec`
in its state (`daw/tickets/<ID>/state.json`) when it leaves CLASSIFY, and its what is an OpenSpec change,
`openspec/changes/{ticket-lowercase}-{short-name}/` (`skills/daw-create-prd/SKILL.md` has its
templates). The setting is gone: a config that still has it loads with a warning, and nothing reads
it.

A ticket classified before 0.58.0 has no `what` in its state. It keeps the PRD path until its
CLOSEOUT, with the rules and the validators it had: `validate_prd.py` judges its PRD with the
`F-PRD-*` rules of `.daw/rules/validation-rules.instructions.md`, the `define` gate opens on that
PRD's receipt (a PRD on disk wins over a change beside it), and its spec is validated against the
PRD and sealed as it always was. This page is where its two templates live now; the skills point a
legacy ticket here.

FIX, QUICK-FIX and DISCOVERY artifacts, and the split and multirepo indexes, were never this format
and are unchanged.

## PRD Template

The PRD of a legacy FEATURE, at `docs/daw/prd/prd-{ticket}.md`.

```markdown
# PRD {ticket}: [Title]

| Field | Value |
|-------|-------|
| Ticket | [ticket] |
| Tracker | [tracker ticket or "none"] |
| Date | [timestamp] |
| PRD loops | 0 |
| Loops since last human decision | 0 |

## Context and Problem
[Describe the problem being solved]

## Goals
[What we want to achieve]

## Functional Requirements
- FR-01: [atomic requirement]
- FR-02: [atomic requirement]

## Non-Functional Requirements
- NFR-01: [performance, security, etc. — always with a number]

## Acceptance Criteria
*(EARS — see `.daw/rules/validation-rules.instructions.md` §1 for the five patterns)*

**Every AC names the FR it validates, in parentheses.** `F-PRD-01` looks for the FR's own
identifier inside the criterion, so an AC that validates FR-01 without naming it reads as an FR
nothing validates — and the template used to produce exactly that, which failed the first PRD of
every new install.
- AC-01 (FR-01): WHEN [trigger], THE [system] SHALL [response].
- AC-02 (FR-01): IF [failure or misuse], THEN THE [system] SHALL [response].
- AC-03 (FR-02): WHILE [state], THE [system] SHALL [response].

## Out of Scope
- [what is explicitly NOT included, one item per line]

## Risks and Mitigations
[Identified risks and how to mitigate them]

## Dependencies
[Other modules, services or features this depends on]
```

> The `FR-`/`NFR-`/`AC-` prefixes and the section names are what `daw-validate-prd` matches on
> (rules F-PRD-01 to F-PRD-14). Write the *content* in the user's language, but keep the identifiers
> and the structure as written here — **including the EARS keywords** (`WHEN`, `WHILE`, `WHERE`,
> `IF … THEN`, `SHALL`), which stay in English in every language, exactly as the section headings do.
> They are the shape the validator matches on; translated, the criterion still reads fine to a human
> and matches nothing.

## Spec Template (FEATURE, PRD variant)

The spec of a legacy FEATURE, which answers to its PRD (`| PRD |` in the header) instead of naming
an OpenSpec change.

```markdown
# Spec {ticket}: [Title]

| Field | Value |
|-------|-------|
| Ticket | [ticket] |
| PRD | docs/daw/prd/prd-{ticket}.md |
| Tier | FEATURE |
| Date | [timestamp] |
| Spec loops | 0 |
| Loops since last human decision | 0 |

## Summary
[The technical approach in 3–5 lines: what gets built and how.]

## Coverage: PRD → blocks
| Requirement | Covered by |
|---|---|
| FR-01 | Block 1 |
| FR-02 | Block 2, Block 3 |
| NFR-01 | Strategy: [how it is met] |

## Block 1 — [name]

**Depends on:** none
[The blocks this one waits for, by number: `none`, or `1, 3`. The line is read by code
(F-SPEC-11, 17, 18): CODE starts a block when every block it names is integrated. Two blocks that
list the same file declare an order between them (F-SPEC-19).]

**Files**
- `path/to/file.ts` (new) — [what it does]
- `path/to/other.ts` (modified) — [what changes]

**Logic**
[What this block implements.]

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
[One bullet per test: `<file>::<name>`, then its level, `(unit)`, `(integration)` or `(e2e)`
(F-SPEC-27).]
- [ ] `path/to/file.test.ts::[test name]` (unit) — validates AC-xx
- [ ] `path/to/file.test.ts::[sad path test]` (unit) — invalid input

**Completion criterion**
[Verifiable, e.g. "tests X and Y pass and the endpoint returns 201 with the created id".]

## Block 2 — [name]
[Same structure.]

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

| Field | Value |
|-------|-------|
| Ticket | {ticket} |
| PRD | docs/daw/prd/prd-{ticket}.md |
| Tier | FEATURE |
| Date | 2026-08-24 |
| Spec loops | 0 |
| Loops since last human decision | 0 |

## Summary
Un endpoint público recibe el alta de un ticket, la valida y la persiste. Un solo bloque: el
formulario y su ruta.

## Coverage: PRD → blocks
| Requirement | Covered by |
|---|---|
| FR-01 | Block 1 |
| NFR-01 | Strategy: render server-side sin bundle JS, p95 medido bajo 3 s |

## Block 1 — Formulario público de alta

**Depends on:** none

**Files**
- `app/routes/public.py` (new) — las rutas del formulario

**Logic**
Implements FR-01: the anonymous form posts a ticket and receives its id.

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
- [ ] `tests/test_public.py::test_alta_devuelve_id` (unit) — validates AC-01
- [ ] `tests/test_public.py::test_titulo_faltante_400` (unit) — the missing field is refused (sad path)
- [ ] `tests/test_public.py::test_email_invalido_422` (unit) — the malformed email is refused (sad path)

**Completion criterion**
The three tests pass and `POST /tickets` returns 201 with the created id.

## Block 3 — [a block that reuses Block 2's schema]
**Files**
- `app/routes/listing.py` (new) — el listado protegido

**Logic**
Implements FR-02: the listing reads the tickets Block 2 persists.

**Data model**
- Reuses `ticket` from Block 2 — no schema change; constraints as declared there: NOT NULL,
  default "Pendiente", index on estado.

**Input validation**
- estado (query): one of the fixed states, optional.

**Error handling**
- estado desconocido — 422; the list is not computed.

**Required tests**
- [ ] `tests/test_listing.py::test_listado_por_estado` (unit) — validates AC-02
- [ ] `tests/test_listing.py::test_estado_invalido_422` (unit) — the unknown state is refused (sad path)

**Completion criterion**
Both tests pass and the listing filters by estado.

## Final verification
`validate_spec.py --tier FEATURE` passes on this document and the endpoint answers as contracted.
```

Name every sad-path test with the failure word its error bullet uses — `faltante`, `inválido`,
`rechazado` (or `missing`, `invalid`, `rejected`) — because F-SPEC-16 pairs errors to tests by
those words, and a test called `test_post_sin_email` names none of them. Block 3 above is not
decoration: the block that reuses an earlier schema is where two different models failed
F-SPEC-08 three times, and its Data model sentence is the accepted shape, verbatim.
