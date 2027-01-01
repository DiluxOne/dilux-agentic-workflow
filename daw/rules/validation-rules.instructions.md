---
applyTo: '**'
version: 1.36.0
---

# Validation Rules — Central Catalog

This file defines EVERY validation rule applied by the DAW pipeline's validation skills. Each rule
has a unique ID, a precise description, a severity (FAIL or WARNING) and a basis in industry
standards or best practices.

**The validation skills (`daw-validate-prd`, `daw-validate-spec`, `daw-threat-modeling`,
`daw-security-sast`, `daw-test`, `daw-verify-module`) MUST evaluate these rules
mechanically. There is no room for subjective interpretation.**

> **Requirement identifiers.** Functional requirements are `FR-xx`, non-functional requirements are
> `NFR-xx`, acceptance criteria are `AC-xx`. These prefixes are what the rules match on — keep them
> as written even when the PRD's prose is in another language.

---

## Guiding Principle: FAIL vs WARNING

```
FAIL = The absence of this element affects the artifact's coverage,
       completeness, correctness, traceability or security.
       → Blocks progress. Must be resolved before continuing.

WARNING = The artifact serves its purpose without this element, but
          could be improved in quality, clarity or maintainability.
          → Reported, does not block. Stays as an optional improvement.

When in doubt → FAIL.
A false FAIL costs one conversation.
A false WARNING costs rework, bugs or security incidents.
```

### What can NEVER be a WARNING

- A PRD requirement with no coverage in the spec.
- An acceptance criterion with no test.
- An attack surface with no mitigation.
- A confirmed security vulnerability (any severity ≥ Medium).
- An undocumented security finding (not even false positives).

---

## Tier Modifier: QUICK-FIX (only a ticket opened before the types)

No new ticket is a QUICK-FIX (#261); one that was open keeps these rules until it closes. When
`tier == "QUICK-FIX"`, the DEFINE artifact is a **4-line fix-brief**, not a PRD. This
catalog's rules apply with the following conditionality:

| Family | Behavior with QUICK-FIX |
|---|---|
| `F-PRD-*` / `W-PRD-*` (PRD validation) | **Do not apply.** `daw-validate-prd` for QUICK-FIX requires ONLY the fix-brief's 4 sections: **Bug**, **Change**, **Regression test**, **Risk**. If all 4 are present and non-empty → PASS. **One exception, `F-PRD-14`:** with `specs: "daw"` in the state the brief also carries the line `**Described behaviour:** unchanged — <why>`. |
| `F-SPEC-*` / `W-SPEC-*` (spec/fix-plan) | **Do not apply.** QUICK-FIX has no PLAN phase, so it has no spec, no rollback plan and no RCA — it is too small for any of the three to be worth writing. The regression test is declared in the fix-brief (the "Regression test" field). |
| `F-TM-*` / `W-TM-*` (threat model) | **Skipped** if the diff does NOT touch security-sensitive paths (backed by the shared gate's QUICK-FIX scope guard, which is a path/LOC denylist, not a proof that no attack surface exists; SAST runs regardless). They are replaced by the automatic entry: "No new attack surface — diff confined to `{paths}`, ≤ 10 LOC, no auth/API/schema/input-validation". |
| `F-SAST-*` (SAST) | **Apply in full.** SAST is QUICK-FIX's only security validation and it is a blocking gate (the `sast` gate). It is NOT relaxed. |
| `F-VER-*` (verify-module) | **Do not apply.** QUICK-FIX has no VERIFY phase. |

Guiding rule: QUICK-FIX reduces validation noise (it does not demand NFRs, an "Out of Scope"
section, or PRD↔spec traceability for a typo) **without** touching the security floor: a regression
test + a clean SAST remain mandatory.

---

## 1. PRD Validation (`daw-validate-prd`)

**Applies in:** the DEFINE phase.
**Basis:** IEEE 830 (Software Requirements Specification), INVEST (Independent, Negotiable,
Valuable, Estimable, Small, Testable), EARS (Easy Approach to Requirements Syntax).

A new FEAT's what is an OpenSpec change, and these rules judge it with their IDs (the table under
"On an OpenSpec change" below). As written, on a PRD, they apply to a ticket whose state
has no `what`: one classified before 0.58.0, which keeps its PRD until its CLOSEOUT (its format is
in `.daw/LEGACY-PRD.md`), and to the split and multirepo index files.

### FAIL rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-PRD-01 | FR with no AC | Every functional requirement (FR-xx) must have at least one acceptance criterion (AC-xx) validating it, and the AC must **name** it — the check looks for the FR's own identifier inside the criterion's text, because "validates it" is not something a script can read any other way. Write `- AC-01 (FR-01): …`. If an FR is named by no AC → FAIL. | IEEE 830 §4.3.1: every requirement must be verifiable. INVEST: Testable. If you cannot verify it, you cannot ship it. |
| F-PRD-02 | Non-binary AC | Every acceptance criterion must be evaluable as PASS or FAIL without ambiguity: its response names an observable, measurable result. Its shape is EARS (F-PRD-09); this rule judges what the shape holds. If an AC says "works correctly", "behaves appropriately" or uses any unmeasurable adjective → FAIL. | Acceptance criteria are verifiable contracts. An ambiguous AC produces divergent implementations. |
| F-PRD-03 | NFR with no metric | Every non-functional requirement (NFR-xx) must include a quantitative value. Valid examples: "< 500ms p95", "99.9% uptime", "≥ 80% coverage". Invalid examples: "fast", "secure", "scalable", "highly available". | IEEE 830 §3.4: NFRs must be measurable. "Fast" is not a requirement, it is a wish. Without a number there is no possible acceptance criterion. |
| F-PRD-04 | Empty "Out of Scope" | For a FEAT, a DOC or a TASK: the "Out of Scope" section must exist and contain at least one explicit item. If the section is missing or empty → FAIL. | The #1 cause of scope creep is not defining what is NOT included. Whatever is not explicitly excluded is assumed to be included. |
| F-PRD-05 | Non-unique IDs | Every FR, NFR and AC must have a unique identifier (FR-01, NFR-01, AC-01). If there are duplicate or missing IDs → FAIL. A **split child** (`prd-{TICKET}{letter}.md` with a sibling `prd-{TICKET}.md` that has `\| Status \| Split \|` and a row for it) keeps the global AC ids its index assigns (F-PRD-11), so its ACs are checked against exactly that row instead of from AC-01: an assigned AC absent, or an AC the row does not assign → FAIL, naming it. Its FR and NFR still count from 01. A **part of a ticket split by part** (`FEAT-009a`, #156) is held the same way to its row of the parent's record on `daw/tickets`, in its change or its PRD: a record that cannot be read → FAIL with the reason, and a checkout with no clone of its workspace → WARN, because it has no registry to name. | Without unique IDs there is no traceability. You cannot link PRD → spec → test → code. |
| F-PRD-06 | Ambiguous verb | Requirements must use defined imperative verbs: "must", "must not". If a requirement uses "should", "could", "may", "ideally", "it is recommended" → FAIL. | IEEE 830 §3.1: "shall" for mandatory; "should" is forbidden in requirements because it creates contractual ambiguity. A requirement that "should" be met is a requirement that can be ignored. |
| F-PRD-07 | Undeclared dependencies | If an FR references another module, an external service, or an existing feature, that dependency must be listed in the "Dependencies" section. If there are undeclared cross-references → FAIL. | Undeclared dependencies cause implementation blockers and integration errors. |
| F-PRD-08 | Missing structural section | The PRD must contain ALL of these sections: Context and Problem, Goals, Functional Requirements, Non-Functional Requirements, Acceptance Criteria, Out of Scope (FEAT), Dependencies. If any is missing → FAIL. | A structurally incomplete PRD cannot be validated. Missing sections are requirements nobody thought about. |
| F-PRD-LOOP | Corrective loop at its ceiling | The PRD header's `Loops since last human decision` reached `limits.gate-attempts` of the config (3 unless the organization or the repository lowers it, #109) (falling back to `PRD loops` when a document predates the second counter). **Two numbers on purpose:** `PRD loops` is the running total, never reset, so six months on the document can say what it cost; the ceiling measures rounds since a person last decided something, because a round the model drove and a round a reviewer asked for are not the same event — and a review comment is already the decision this ceiling exists to provoke. The loop is mandatory while it converges; three rounds without converging means what is missing is a decision nobody wrote down, not another pass. → FAIL, and the way past it is a human answering, with the counter reset and their answer recorded. | Under `autonomy: autopilot` this is one of the three stops that have no mode. A counter incremented and compared to nothing is a tally, not a stop. The same number counts each validation that is not `--check`: at that many failures of one artifact the ticket is parked with `gate-limit` until `daw.py unpark`. |
| F-PRD-10 | Split that does not partition the original | **Only for a split index** (`Status: Split`). The index must declare `Acceptance criteria to cover` and each sub-ticket row must list the ACs it takes. An AC taken by nobody, by two, or handed out above the declared count, → FAIL. The count is everything the parts must cover — the source document's criteria plus whatever DEFINE added with the user — and it is checked against the rows beneath it, which is what it was not: an index declared 22 where its source had 17 and the receipt vouched for "the 22 of the original". The index is judged by this rule alone. | The split protocol REPLACES the parent with the index, so the original AC list is gone the moment it lands and "did the parts cover the whole?" stops being answerable from anything. This is the only place it can be asked. |
| F-PRD-12 | Family table that cannot be held to | **Only for a multirepo index** (`Status: Multirepo split`). Every row is `\| owner/repo \| TICKET \| scope \| depends on \| status \|`: at least one well-formed row, every row naming a full `owner/repo` (or `org/project/repo`) slug and a child ticket id, every dependency resolving to another listed repo, every `Status` cell speaking the fixed vocabulary (`active`, `pending`, `done`, `dropped: <why>`, `done (unverified: <why>)`), and a `dropped:` carrying its reason. A row the parser cannot read → FAIL, quoted. | The rows are promises the family write gate reads — a row may say `done` only when the forge confirms that repo's child PR merged. A row the gate cannot parse is a part of the initiative the gate cannot hold, so shape is coverage here, not style. |
| F-PRD-11 | Sub-PRD renumbers its index's criteria | **Only for a split index**, and only for sub-PRD files that already exist next to it. AC ids are global across a split: a part assigned AC-09..AC-17 carries those ids, it does not restart at AC-01. A sub-PRD on disk that never names an AC its index assigns it → FAIL, naming both numberings. | Measured on a live split: the index said "b takes AC-09..AC-17", the sub-PRD restarted at AC-01, and every cross-reference between the two documents had two possible answers. F-PRD-10 forces the partition onto the index; this holds the parts to the same names, because a convention enforced on one side of a seam is a defect factory on the other. |
| F-PRD-09 | AC not in EARS form | Every acceptance criterion must match one of the five EARS patterns (see below). An AC that matches none → FAIL, quoting it and naming the pattern it most likely wants. **Does not apply to DISCOVERY**, whose PRDs are exploratory, or to QUICK-FIX, whose artifact is the 4-line fix-brief. | EARS (Easy Approach to Requirements Syntax, Rolls-Royce) turns a criterion into a shape a reader can check rather than a sentence they have to interpret. It is what AWS's Kiro adopted for spec-driven work with agents, for the same reason: a template makes an *absent* case visible, and free prose does not. |
| F-PRD-13 | Change that does not apply | **Only while a ticket with `specs: "daw"` is in DEFINE** and has an OpenSpec change. The change is applied in memory over the descriptions the branch rests on (the merge base with the default branch, or what an open merge brings, with the changes of the tickets under it), and nothing is written. A MODIFIED, REMOVED or RENAMED requirement whose name `openspec/specs/` does not have, an ADDED one it has already, or a capability with nothing to apply → FAIL naming the capability and the requirement. When git cannot say what the base is, it is a warning with the reason: the edge into CLOSEOUT refuses while it cannot. Outside DEFINE it is not run, and says so. | The step into CLOSEOUT refuses the same change four phases later, when the way back costs the whole pipeline. A wrong name is a DEFINE mistake, so it shows in DEFINE. |
| F-PRD-14 | What the ticket does to what is described | **Only when the ticket's state has `specs: "daw"`**; a state that cannot be read → FAIL, never read as one that owes nothing. A BUG's RCA carries exactly one line `**Described behaviour:** unchanged — <why>`, outside a code fence, or the ticket has an OpenSpec change: both or neither → FAIL (a line in the change's `proposal.md` counts as the line). A QUICK-FIX's brief has the line, and a change beside it → FAIL: a fix that alters what is described is a BUG. A FEAT owes no line, and one in its `proposal.md` → FAIL. Two lines, any other wording, or a reason that is empty or still a placeholder → FAIL. | A fix either restores what `openspec/specs/` says or alters it, and in silence nobody can tell which. The reason goes in the receipt and the closing box, and the edge into CLOSEOUT refuses a description edited with no change that says so. |

### WARNING rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| W-PRD-01 | FR with no rationale | An FR has no context for why it exists. The requirement is clear, but the motivation is not explained. | IEEE 830 §2.4: rationale makes trade-off decisions easier. Does not block, because the requirement is executable without it. |
| W-PRD-02 | Too many ACs per FR | An FR has more than 5 acceptance criteria. It may indicate the requirement should be split. | INVEST: Small. Does not block, because it can be legitimate (a complex requirement), but it flags a possible granularity problem. |
| W-PRD-03 | Passive voice | A requirement uses the passive voice ("the data is validated" instead of "the system must validate the data"). The passive voice hides the responsible actor. | Clarity. Does not block, because the meaning may be inferable from context. |
| W-PRD-04 | No unwanted-behaviour AC | **No acceptance criterion uses the EARS unwanted-behaviour pattern** (`IF … THEN … SHALL`). Count them: zero → WARNING naming the FRs whose failure modes nobody wrote down. | Completeness, made checkable. Phrased as "an FR does not mention what happens if it fails" this was a judgement the reader had to make and could quietly not make; as a count of a pattern it is either there or it is not. Still does not block at PRD level — a feature can legitimately have no error path, and the rule that *does* block is F-SPEC-16, one phase later, where the answer is actionable. |
| W-PRD-05 | Empty "Risks and Mitigations" | The section exists but has no content, or does not exist. | Planning. Does not block, because technical risks are explored further in the spec and threat model. |
| W-PRD-06 | Over the size of one ticket | A FEAT PRD with more acceptance criteria than `split.criteria` (7 by default) or, in a change, more modules in its Impact than `split.modules` (3). It names which limit is passed and, when a person keeps the ticket whole, their reason (`- Kept whole: <why>`, which counts only when `daw split <ID> --keep` wrote it). Reported, never blocking here: the edge DEFINE → PLAN is refused until the ticket is split or kept whole. On a part of a split ticket it decides nothing. | The person has to see a PRD that passed together with its split, so the size is not a FAIL. But a split into four that left children of 11, 12, 16 and 12 ACs was reported as "4 sub-tickets" and approved, because the number that would have said the split changed nothing was on nobody's screen. |
| W-PRD-07 | Dropped scenario | A MODIFIED requirement of the change leaves out a scenario the described one has (names compared without their numbers, through a rename in the same change). It names the capability, the requirement and the scenario. A REMOVED requirement drops nothing: it says it goes. Run with F-PRD-13. | A MODIFIED text replaces the one described whole, so a scenario nobody copied is behaviour nobody described any more. Does not block, because dropping it can be the point. |

### The five EARS patterns (for F-PRD-09 and W-PRD-04)

| # | Pattern | Template | For |
|---|---|---|---|
| 1 | Ubiquitous | `THE <system> SHALL <response>` | Always true, no trigger |
| 2 | Event-driven | `WHEN <trigger>, THE <system> SHALL <response>` | A response to something happening |
| 3 | State-driven | `WHILE <precondition>, THE <system> SHALL <response>` | True for as long as a state holds |
| 4 | Optional feature | `WHERE <feature is included>, THE <system> SHALL <response>` | Only in variants that have it |
| 5 | **Unwanted behaviour** | `IF <trigger>, THEN THE <system> SHALL <response>` | **Faults, failures, errors, misuse** |

They compose: `WHILE <precondition>, WHEN <trigger>, THE <system> SHALL <response>`.

**Pattern 5 is the one that earns the notation its place here.** The other four describe what the
system does when things go as expected, and those get written without being asked for. The failure
cases are the ones that get left out — and in free prose, leaving them out looks exactly like a
requirement that has none. Given a template, their absence is countable.

```
AC-03  WHEN a ticket is submitted, THE system SHALL classify it and store the draft reply.
AC-04  IF the classifier is unavailable, THEN THE system SHALL queue the ticket and
       notify the operator within 30 seconds.
```

`SHALL` and not "should": F-PRD-06 already forbids the ambiguous verbs, and EARS uses the one it
demands.

### On an OpenSpec change

A FEAT's what is the OpenSpec change
`openspec/changes/{ticket-lowercase}-{short-name}/` (`proposal.md` and `specs/{capability}/spec.md`). The rules below move onto it **with their IDs**, so everything that cites them
holds; each judges, in the change:

| Rule | Judges, in the change |
|---|---|
| `F-PRD-01` | every `FR` requirement (`### Requirement: FR-NN <name>`) has at least one `AC` scenario (`#### Scenario: AC-NN <name>`) under it |
| `F-PRD-02` | every scenario's THEN names an observable, measurable result |
| `F-PRD-09` | every scenario, its bullets read as one sentence, matches one of the five EARS patterns; on a failure it names the closest pattern |
| `F-PRD-03` | every `NFR` requirement's statement states a quantitative value |
| `F-PRD-04` | `proposal.md` has a non-empty Out of Scope |
| `F-PRD-05` | FR, NFR and AC identifiers are unique across the change |
| `F-PRD-06` | requirement statements bind with SHALL, MUST, SHALL NOT or MUST NOT, never should, could or may |
| `F-PRD-07` | what a requirement depends on is listed under the proposal's Dependencies |
| `F-PRD-08` | the proposal's sections (Why, Goals, What Changes, Out of Scope, Dependencies, Impact) and at least one requirement exist; while the ticket is in DEFINE, and not for a BUG, its Impact also has one line `- Modules: <name>, <name>`: none, two, a module named twice or an empty name → FAIL |
| F-PRD-LOOP | the validation-round counter, the same ceiling, read from `proposal.md`'s header (`Define loops`, `Loops since last human decision`) |
| W-PRD-01 to 06 | the same warnings, on the same elements; W-PRD-04's unwanted-behaviour check runs on the scenarios, where the ACs are |
| `F-PRD-13`, W-PRD-07 | the change, tried over `openspec/specs/` as the branch rests on it |

**A BUG that has a change** (F-PRD-14) is validated through its RCA: `validate_prd.py` on
`docs/daw/specs/rca-{ticket}.md` judges the RCA and, in rows that say `the change:`, the change by the
rules above, and the RCA's receipt seals both. No NFR is asked of a BUG's change (`F-PRD-05`) nor an
Out of Scope: made up for the fix, they would stay in the descriptions for good. On the change's own
folder the script gives no verdict and names the RCA.

F-PRD-10, 11 and 12 stay on DAW's split and multirepo index files, unchanged: each sub-ticket of a
split, or of a family, gets its own change. The report is `proposal.validation.md` inside the change,
and the `define` receipt seals every other file of the change, so an edit to any of them drops the
gate. For a ticket with no `what` in its state, the rules judge its PRD exactly as written above.

---

## 2. Spec and Fix-Plan Validation (`daw-validate-spec`)

**Applies in:** the PLAN phase.
**Basis:** bidirectional traceability (IEEE 830 §2.6), OWASP ASVS (security in design), the
completeness principle (every design decision must be documented).

### 2.1 PRD → Spec coverage (FAIL = incomplete coverage)

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-SPEC-01 | FR with no coverage | **Every FR in the PRD must map to at least one block of the spec.** If an FR-xx from the PRD is not referenced in any block → FAIL. No exceptions. If the FR was deliberately deferred → it must first be removed from the PRD (with the user's approval), not ignored in the spec. | This is the fundamental rule of the PRD→Spec contract. An approved FR nobody implements is a broken promise. If the scope changed, the PRD must reflect it. |
| F-SPEC-02 | AC with no test | **Every AC in the PRD must map to at least one test described in the spec.** If an AC-xx has no associated test in any block → FAIL. | IEEE 830 verifiability. If no test is planned for an AC, that AC will not be verified. What is not verified, does not work. |
| F-SPEC-03 | NFR with no strategy | **Every NFR in the PRD must have a documented technical strategy in the spec.** If the PRD says "< 500ms p95" and the spec does not explain how that is achieved → FAIL. | NFRs with no strategy are discovered as problems in production. The strategy may be "the framework handles it by default", but it has to be written down. |

### 2.2 Spec → PRD traceability

| ID | Check | Precise description | Basis |
|---|---|---|---|
| W-SPEC-01 | Block with no FR | A block of the spec references no FR from the PRD. It may be gold-plating (unapproved scope) or a legitimate technical enabler. Report it for review. | Bidirectional traceability. A block with no FR may be necessary (infra, setup) but must be justified. WARNING because there are legitimate technical blocks with no direct FR. |

### 2.3 Per-block completeness

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-SPEC-04 | Block with no files | Every block must explicitly list which files are created and/or modified, with relative paths. If a block has no file list → FAIL. | A block with no files is not actionable. The implementer does not know where to work. |
| F-SPEC-05 | Block with no completion criterion | Every block must have a verifiable completion criterion (not "it is done" but "tests X, Y, Z pass and the endpoint returns 200"). If missing → FAIL. | Without a completion criterion, you cannot determine when a block is ready. Causes infinite "is it done yet?" loops. |
| F-SPEC-06 | Block with no tests | Every block must list at least one required test, with a description of what it validates. If a block has no tests → FAIL. | Code with no planned tests = code with no verification. Tests are not optional. |
| F-SPEC-07 | API with no contract | Every block that creates or modifies an endpoint must specify: HTTP method, path, request body/params (with types), response body (with types), error codes, and authentication/authorization requirements. If any is missing → FAIL. | An endpoint without a complete contract produces: trial-and-error integration, runtime type errors, and authentication vulnerabilities. OWASP ASVS V13: API Security. |
| F-SPEC-08 | Data model with no constraints | Every block that creates or modifies a model/schema must specify: entity name, fields with types, constraints (nullable, unique, FK, default), and indexes where applicable. If any is missing → FAIL. | A schema without constraints = data corruption. A field that "should" be unique but has no constraint will end up with duplicates. |
| F-SPEC-09 | Input with no validation | Every block that receives user input must specify validation rules: type, maximum length, format, allowed values. If the block accepts input and does not document validation → FAIL. | OWASP Top 10 A03 (Injection). Input with no documented validation = input with no implemented validation = a vulnerability. |
| F-SPEC-10 | No error handling | Every block must document which errors can occur and how they are handled (error code, message, action). If a block has no error-handling section → FAIL. **A block with no error conditions of its own says so, in one bullet** ("Sin condiciones de error propias: …", "None — …"), and that declaration satisfies this rule and counts as zero errors for F-SPEC-16. It is refused where it cannot be true: a block that takes input or touches a schema has at least one way to receive that data wrong. Round 6 measured the cost of not accepting it — the truth fit nowhere (prose fails this rule, a bullet fails F-SPEC-16), so a static-render block grew a 404 belonging to another block, with its test, to please the gate. | Undocumented error handling gets implemented ad hoc: every developer invents their own format, errors get swallowed, and the user sees inconsistent messages or stack traces. |
| F-SPEC-11 | Undocumented dependencies between blocks/steps | **FEAT:** every `## Block N` carries one line, `**Depends on:** none` or `**Depends on:** 1, 3` (block numbers). A block with none, with two, or with anything else in it → FAIL naming the block and the line to add. **BUG, and a spec approved before #118** (its ticket's `spec` receipts carry no `depends:` line): a dependencies section in prose, for the whole document. Absent → FAIL. | Without a dependency order, parallel implementation causes merge conflicts and integration errors; an order written in prose is one no code can follow. |
| F-SPEC-17 | Dependency on a missing block | FEAT: every number a `Depends on:` line names is a block of this spec, declared once. A dependency on a block the spec does not have, or a block number declared twice → FAIL naming both. | A block that waits for one nobody will implement never starts, and one number with two blocks says nothing about which to wait for. |
| F-SPEC-18 | Dependency cycle | FEAT: the `Depends on:` lines have no cycle. One, of any length (a block that depends on itself is one) → FAIL printing it, `1 → 2 → 1`. | In a cycle no block can be first, so none can start. |
| F-SPEC-19 | One file in two blocks that may run at once | FEAT: two blocks where neither depends on the other, directly or through others, list no path in common (`./a.py` and `a.py` are one path). Otherwise → FAIL naming both blocks and the file. It holds whatever `parallel.blocks` is, and prints a `·` row while the order is not sound (F-SPEC-11, 17 or 18 failed). | Two implementers writing one file at once lose one of the two versions, or meet in a merge nobody planned. |
| F-SPEC-LOOP | Corrective loop at its ceiling | The spec header's `Loops since last human decision` reached `limits.gate-attempts` (3 by default). Same rule and same reason as `F-PRD-LOOP`. | Same. |
| F-SPEC-16 | Documented error with no test | **Every error a block documents under F-SPEC-10 must appear in that block's test list (F-SPEC-06).** Count them: fewer tests naming an error condition than errors documented → FAIL, naming which ones are unaccounted for. | This is the same standard F-VER-04 already applies — every input path needs a sad-path test — moved to the phase where it can still be met. F-SPEC-10 makes the errors *written down*; without this rule nothing makes them *tested*, so a spec passes PLAN with a full error section and a happy-path-only test list. VERIFY then catches it two phases later, when the code exists and the test can no longer be written first: a test added to cover an error path that already works documents the status quo, which is exactly what Rule #-1 in `testing.instructions.md` says proves nothing. The gap is not in CODE. It is here. |
| F-SPEC-27 | A test's level | Only when `tests.levels` is set (`docs/INSTALL.md`); with none declared it prints one `·` row. **The mark:** every test of a **Required tests** list, or of a fix-plan's `## Tests`, says exactly one level in parentheses right after its name in backticks, `` `<file>::<name>` (unit) ``, `(integration)` or `(e2e)`. None, or more than one → FAIL naming the block and the test. **The place:** a test whose level has `paths` is in a file under them (one that names no file, in a file its block's **Files** lists; in a fix-plan it names it whole). Otherwise → FAIL. **The level a file asks for:** a file of **Files**, or the path a fix-plan's numbered step names first, that matches a level's `asks` needs a test of that level anywhere in the Spec. None → FAIL naming the file and the level. A test file asks for nothing. **A level not set up yet** (`asks` and no `paths`): the same file is a ⚠️ under this ID, with the level's `ticket`, and the Spec can pass; with `blocks: true` it is a FAIL. A setting that cannot be read → FAIL. It does not apply to a Spec approved before (its ticket's `spec` receipts carry no `levels:` line), whose receipt stays as it was. | F-SPEC-06 asks for a test and not for which kind, so a change to a page passed with unit tests alone, and what only a browser shows was seen after the merge. |

### 2.4 Spec ↔ PRD consistency

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-SPEC-12 | Contradicts the PRD | The spec must not contradict any requirement in the PRD. If the PRD says "response < 200ms" and the spec designs a synchronous chain of 5 external calls with no cache → FAIL (the design cannot meet the requirement). | The spec is the HOW for the PRD's WHAT. If the HOW cannot satisfy the WHAT, one of the two has to change — you do not ignore the contradiction. |
| F-SPEC-13 | Inconsistent terminology | The spec must use the same terminology as the PRD. If the PRD says "Product" and the spec says "Item" or "Article" for the same entity → FAIL. | Divergent terminology causes divergent implementations. If the name changes, there must be an explicit mapping. |

### 2.5 Fix-Plan (tier BUG)

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-SPEC-14 | Fix with no regression test | Every fix-plan must include at least one test reproducing the original bug. If there is no regression test → FAIL. | A fix with no regression test will break again. The test must fail BEFORE the fix and pass AFTER. Standard practice in every engineering team. |
| F-SPEC-15 | Fix-plan with no rollback plan | For tier BUG: the fix-plan must include rollback steps and the indicators for when to apply them. If reverting really is trivial, the section still has to exist and say so explicitly. Absent → FAIL. | A fix that reaches production with no thought about reverting it can end up worse than the defect. Standard in incident management (ITIL, Google SRE). If a change is too small to deserve a rollback plan, it is a QUICK-FIX, not a BUG. |

### 2.5b Facts about the code and new pieces (#152)

They hold every new Spec and fix-plan: one whose ticket holds no `spec` receipt approved before
#152 (a receipt with no `facts:` line). For a ticket approved before, the seven print one `·` row
and do not apply, and neither do the PLAN-exit impact scan and the re-check below. The section is
parsed by `check_facts.py` (#150), never by a second reader; F-SPEC-17 to F-SPEC-19 (#118) are in §2.3.

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-SPEC-20 | Facts section | The Spec carries `## Facts about the code`, readable by `check_facts.py`, or one line saying it rests on no fact (`None — …` / `Ninguno — …`). Missing, or a form `check_facts` refuses (`E-SECTION`, `E-FORMAT`, `E-ID`, `E-QUOTE`, `E-ASSUMPTION`, `E-SECRET`) → FAIL with its code. | A claim about the code nobody wrote down is a claim nobody can check. |
| F-SPEC-21 | A fact that does not hold | Every fact is checked against the checkout's HEAD before the receipt is written; under `--check` (what `daw verify` runs at the branch tip, where CODE has rewritten the code the facts quote) against the commit they were approved at, from the ticket's `facts-<ticket>.json`. A `refuted` fact (or one that could not be checked) → FAIL naming its ID and code, and no receipt. | A design that rests on a line that is not there is implemented on a claim nobody read. |
| F-SPEC-22 | False assumption with no decision | Each `false` assumption (also one `confirmed` on a fact that does not hold) has a line `ASSUME-NN → decision: …` under `## Decisions`. None → FAIL. `ASSUME-NN → changes the PRD` → FAIL that sends the ticket back to DEFINE with the go-back (`goback-proposal.txt`, `daw park --go-back`); the validator never moves the phase. | A false assumption left standing is a design that knows it is wrong. |
| F-SPEC-23 | Unverified assumption with no test | Each `unverified` assumption is named by some block's (or step's) **Required tests**. None → FAIL naming it. | What nobody could check before the code exists is checked by the test that settles it. |
| F-SPEC-24 | Mitigation on what was not verified | No line under a heading containing the word Mitigation, Risk, Rollback, Riesgo or Mitigación (whole words, plural too) cites an `unverified` assumption or a fact the check left `unverified`. Otherwise → FAIL naming the line and the ID. | A mitigation is what is left when things go wrong; resting it on a guess makes it a hope. |
| F-SPEC-25 | Cited and declared | Every `FACT-`/`ASSUME-` ID cited outside the section is declared in it, and every declared one is cited by a block, step or mitigation. Otherwise → FAIL naming the ID. | A fact no block rests on is decoration; a cited ID nobody declared was never checked. |
| F-SPEC-26 | New piece with nothing that runs it | A block whose **Files** marks a file that is not a test `(new)`/`(nuevo)`, or that carries a **New piece** label, has a **Runs it** part with `run by: …` (what calls or starts it) and `dead if: …` (what could leave it dead with no error), and a **Required tests** item marked `entry point`. Otherwise → FAIL naming the block and what is missing. | A new piece nothing calls passes every unit test and does nothing; only a test through the real entry point notices. |

**Before PLAN ends.** For a new Spec, `daw-impact-scanner` writes `.daw-work/impact-scan-<ticket>.md`
(the ticket's own Spec, `docs/daw/specs/spec-<ticket>.md` or `fix-<ticket>.md`, and its digest,
one `holds|refuted` line per declared ID, `Undeclared:` and `Writers:`), and
`impact_scan.py --validate` writes its receipt; the PLAN → CODE edge refuses without it, or with a
scan of any other file (`impact_scan_receipt_missing`). **After.** On every edge forward out of CODE or VERIFY, and in
`daw verify` (`V6-facts`), the facts are checked again when the branch's merge base with the default
branch moved, against that new merge base (never HEAD, whose code the branch's own blocks rewrite); a fact that no longer holds is named `unverified` until the Spec is corrected in PLAN
and validated again (`daw_facts.py`).

### 2.6 The OpenSpec bridge

Like `F-SPEC-LOOP`, these sit outside the numbered rules and the summary below. They hold every
FEAT spec of a ticket whose state records `what: openspec`, and the fix-plan of a BUG with
`specs: "daw"` that has a change (F-PRD-14). Any other BUG fix-plan answers to an RCA, not to a change,
and a ticket with no `what` (classified before 0.58.0) to its PRD: each is held to them only when its
spec names a change itself. A state that cannot be read fails
`F-SPEC-OS-01`; it is never read as the legacy path. A change that was archived
(`openspec/changes/archive/<date>-<name>/`) is still named by its open path, and its files are read
where they are now: the seal hashes them under the open path, so archiving drops no approval, and a
change both open and archived is refused.

`F-SPEC-OS-03` holds only a FEAT, or a BUG with a change, whose state has `specs: "daw"`. A fix-plan
has no blocks, so its `## Tests` name each test whole, `<file>::<name>`, and what DEFINE approved is its
RCA and its change together. Its receipt then carries
`tests: <n>`, how many scenarios name their test. A ticket whose `spec` receipts have no such line was
approved before: neither this rule nor the step into CLOSEOUT asks it for its tests.

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-SPEC-OS-01 | One OpenSpec change, named and present | The spec carries exactly one line `**OpenSpec change:** openspec/changes/<name>`, `<name>` matches `^[a-z0-9][a-z0-9-]*$`, and the folder exists in this repository with its `proposal.md`. None, two, a bad name, a missing folder, a symlink anywhere in the change (inside the repository or out), a non-UTF-8 file or a folder past the seal's caps → FAIL. | The receipt seals the spec AND the change it names (`daw_receipt.sealed_text`), so an approval covers both. A spec that names no change, or two, has nothing definite to seal; a name that is a path (`../../x`) never reaches the filesystem. |
| F-SPEC-OS-02 | The spec does not copy the what | The spec has no `### Requirement:` or `#### Scenario:` heading, and no line of 40 or more characters (whitespace-normalised) that is a line of the change's `openspec/changes/<name>/proposal.md` or `openspec/changes/<name>/specs/**`. Otherwise → FAIL. | The what lives in the change and the how in the spec. Two copies of a requirement drift, and the one the code follows is whichever the reader opened. |
| F-SPEC-OS-03 | Each scenario names its test, and nothing else of the change moved | Every `#### Scenario:` of an ADDED or MODIFIED requirement has exactly one line `- **TEST** <file>::<name>`, outside a code fence, with `<file>` relative to the repository (no absolute path, `..`, `.`, backslash or empty segment). It names a Required test of the spec: one written `<file>::<name>`, or one written by its name in a block whose **Files** list `<file>`. A REMOVED requirement owes none. With those lines left out, the change is the one DEFINE approved: the last `prd-validated-*` receipt of the change the ticket's journal has before its last DEFINE → PLAN edge. None, two, another shape, another test, any other edit (a blank line included), or no such receipt → FAIL. | The line goes into `openspec/specs/` with its scenario, so what the product does says which test shows it. Validating the change again from PLAN writes a receipt nobody approved, so it does not count. |

### 2.7 Spec warnings

| ID | Check | Precise description | Basis |
|---|---|---|---|
| W-SPEC-02 | Large block | A block modifies more than 5 files or has more than 500 words of description. It may indicate it should be split. | Maintainability. Does not block, because some blocks (refactoring, infra) legitimately touch many files. |
| W-SPEC-03 | No way back (FEAT) | For tier FEAT: the spec includes no rollback or reverse-migration considerations while it changes a schema; or (#152) it writes data, changes a format others read or sends something (`migration`, `persist`, `write`, `format`, `schema`, `send`, `publish`, `notify`, `webhook`, `email`, in both languages) and has no `Going back` / `Rollback` section saying how to go back when reverting the pull request is not enough. | Good practice. Reverting the code does not unwrite data, unsend a message or un-change what a consumer already parsed. A WARNING: some changes legitimately need nothing beyond the revert, and saying so is the section. |

---

## 3. Threat Model Validation (`daw-threat-modeling`)

**Applies in:** the PLAN phase.
**Basis:** STRIDE (Microsoft), OWASP Threat Modeling, OWASP ASVS, ISO 27001 (security risk
management).

### FAIL rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-TM-01 | Component with no STRIDE analysis | Every component or service the spec introduces or modifies must be evaluated against the 6 STRIDE categories (Spoofing, Tampering, Repudiation, Information Disclosure, DoS, Elevation of Privilege). If a component has no analysis → FAIL. | STRIDE is the de facto standard for threat modeling. An unanalyzed component is an invisible attack surface. Microsoft SDL requires it for every new feature. |
| F-TM-02 | Unidentified trust boundary | Every interface between components with different trust levels must be identified as a trust boundary (e.g. client→server, server→DB, API→external service). If there are interfaces between trust zones with none declared → FAIL. | Vulnerabilities happen at trust boundary crossings. If you do not identify them, you do not protect them. OWASP Threat Modeling Cheat Sheet. |
| F-TM-03 | Threat with no mitigation | Every identified threat must have a documented mitigation OR an accepted risk with formal approval. If a threat is listed with neither mitigation nor acceptance → FAIL. | An identified but untreated threat is worse than an unidentified one: it proves the risk was known and ignoring it was a choice. ISO 27001 §6.1.2: risk treatment. |
| F-TM-04 | Accepted risk with no approval | If a threat is marked "accepted risk", it must include: (1) who accepted it, (2) the justification, (3) the conditions under which it will be reviewed. If any of the three is missing → FAIL. | ISO 27001 §6.1.3: accepting risk requires approval from the person with authority. A developer cannot self-accept a security risk without the user/owner validating it. |
| F-TM-05 | Sensitive data with no classification | If the spec handles user data, credentials, tokens, or financial information, the threat model must classify it (PII, credentials, financial, public). If there is unclassified sensitive data → FAIL. | You cannot protect what you have not classified. GDPR Art. 32, OWASP ASVS V8: Data Protection. The classification determines the required controls (encryption, access, retention). |
| F-TM-06 | Generic threat model | The threat model must reference the spec's real architecture (components, endpoints, specific data flows). If the threat model is a generic template unrelated to the concrete design → FAIL. **On a BUG** with no Spec, or whose model names the RCA in its `Spec` row, the model must name at least one of the files under the RCA's `## Files`; an RCA that names none → FAIL. | A threat model that does not reflect the real system is security theater. It protects nothing. |
| F-TM-07 | Sensitive data with no encryption | If the threat model identifies data classified as PII or credentials, it must specify encryption at rest and in transit. If it does not → FAIL. | OWASP ASVS V6: Cryptography. GDPR Art. 32: appropriate technical measures. Storing PII unencrypted is a regulatory violation in most jurisdictions. |

### WARNING rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| W-TM-01 | No dependency analysis | The threat model does not analyze supply chain risks (third-party dependencies). | Relevant but not always applicable if no new dependencies are added. OWASP A06: Vulnerable Components. |
| W-TM-02 | No availability analysis | The threat model does not analyze DoS vectors for services that are non-critical or internal-only. | DoS is part of STRIDE, but for low-traffic internal services it may be a minor risk. |

---

## 4. SAST Validation (`daw-security-sast`)

**Applies in:** the CODE phase (blocking gate).
**Basis:** OWASP Top 10 (2021), CWE Top 25, OWASP ASVS v4, NIST SP 800-53.

### 4.1 Finding Severity Classification

SAST findings are classified by severity. The severity determines the disposition:

| Severity | Disposition | Can be suppressed | Condition for suppression |
|---|---|---|---|
| **Critical** | **FAIL — always blocks** | No | None. It must be fixed. |
| **High** | **FAIL — always blocks** | No | None. It must be fixed. |
| **Medium** | **FAIL — blocks by default** | Yes, with documentation | A false positive documented with justification + reviewer, OR an accepted risk with the user's approval. |
| **Low** | **WARNING** | N/A (does not block) | Reported and documented. Does not block. |
| **Informational** | **WARNING** | N/A (does not block) | Reported. Does not block. |

### 4.2 Categories that are ALWAYS FAIL

Regardless of tool or context, these findings are ALWAYS FAIL (Critical/High):

| ID | Category | CWE | Severity | Basis |
|---|---|---|---|---|
| F-SAST-01 | Hardcoded secrets | CWE-798 | Critical | Credentials in source code persist in git history forever. OWASP A07. |
| F-SAST-02 | SQL injection | CWE-89 | Critical | Direct database compromise. OWASP A03. |
| F-SAST-03 | OS command injection | CWE-78 | Critical | Remote code execution on the server. OWASP A03. |
| F-SAST-04 | Insecure deserialization | CWE-502 | Critical | Remote code execution vector. OWASP A08. |
| F-SAST-05 | Path traversal | CWE-22 | High | Access to system files outside the allowed directory. OWASP A01. |
| F-SAST-06 | XSS (Reflected or Stored) | CWE-79 | High | Code execution in other users' browsers. OWASP A03. |
| F-SAST-07 | SSRF | CWE-918 | High | Access to the internal network and cloud metadata. OWASP A10. |
| F-SAST-08 | Broken cryptography | CWE-327 | High | MD5, SHA1 for passwords, DES, ECB mode. Passwords compromisable in a breach. OWASP A02. |
| F-SAST-09 | Debug mode in production | CWE-489 | High | Exposes stack traces, internal configuration, and possibly code execution. OWASP A05. |
| F-SAST-10 | Logging sensitive data | CWE-532 | High | Passwords, tokens, PII in logs = a data breach via logs. OWASP A09. |
| F-SAST-11 | Unrestricted upload | CWE-434 | High | Uploading executables, webshells. OWASP A04. |
| F-SAST-12 | Missing CSRF protection | CWE-352 | High | State-changing operations without CSRF protection in web apps. OWASP A01. |
| F-SAST-13 | Critical/High CVE in a dependency | — | Critical/High | A public exploit is available. OWASP A06. |

### 4.3 Medium categories (FAIL, suppressible with documentation)

| ID | Category | Example | Basis |
|---|---|---|---|
| F-SAST-14 | Incomplete input validation | Input accepted without validating type/length/format. | CWE-20. Depends on context: internal vs external input. |
| F-SAST-15 | Insecure error handling | A generic catch that exposes internal details. | CWE-209. The impact depends on what information is exposed. |
| F-SAST-16 | Medium CVE in a dependency | Known vulnerability, non-trivial exploit. | OWASP A06. Assess whether the vulnerable function is used. |
| F-SAST-17 | Unsafe function | Use of `eval()`, `exec()`, deserialization functions without context. | CWE-95. Depends on whether the input is controlled. |

### 4.4 Finding Suppression Protocol

**Every finding, including false positives, must be documented.** An undocumented finding is an
unreviewed finding.

To suppress a Medium finding as a false positive or an accepted risk:

```markdown
### Suppression: [finding ID]

| Field | Value |
|---|---|
| File | [path:line] |
| Category | [finding category] |
| Disposition | FALSE_POSITIVE / ACCEPTED_RISK |
| Reviewer | [name of the user who reviewed it] |
| Date | [review date] |
| Justification | [1–3 sentences explaining why it is not exploitable, or why it is accepted] |
| Compensating control | [ACCEPTED_RISK only: which other control mitigates the risk] |
| Review by | [latest date to re-evaluate, at most 6 months out] |
```

**Suppression rules:**

| ID | Check | Severity |
|---|---|---|
| F-SAST-SEVERITY | Severity downgraded by marker | A Critical or High category filed under `⚠️`. The catalog fixes the severity per category; a marker does not change it, and *What can NEVER be a WARNING* names a confirmed vulnerability explicitly. → FAIL, and it still owes a location, a BLOCKED verdict and (never) a suppression. | It was the cheapest bypass in the script: a warning marker exempted a Critical from every other rule at once. |
| F-SAST-SUPPRESS | Critical or High suppressed | §4.1 says Critical and High cannot be suppressed. A suppression block naming one → FAIL. | Nothing enforced it, so the seven fields were being validated for a finding the catalog says has to be fixed. |
| F-SAST-COVERAGE | A catalogued category with no verdict | Every mandatory category above has to carry a ✅ / ⚠️ / ❌ on its own line, with its ID. A category the report never judged is a category nobody scanned, and it used to be indistinguishable from a clean one. → FAIL, naming each missing ID. |
| F-SAST-LOCATION | A finding with no file and line | Any ❌ or ⚠️ has to name `file:line`. A finding nobody can navigate to is a finding nobody will fix, and it is what a report says when it is describing a category rather than reporting a scan. → FAIL. |
| F-SAST-MEDIUM | A Medium neither fixed nor suppressed | §4.1 makes Medium a FAIL by default, suppressible only with the seven fields of §4.4. A Medium listed and then left alone is the disposition the catalog does not have. → FAIL. |
| F-SAST-VERDICT | The stated result contradicts the findings | The report says PASSED (or does not say BLOCKED) while listing a Critical or High. The verdict line is what the state reads; a report whose summary disagrees with its own body is the one shape a receipt must never attest. → FAIL. |
| F-SAST-18 | Every suppression must have all 7 fields filled in. If any is missing → FAIL. | FAIL |
| F-SAST-19 | Suppressions must be reviewed when SAST is re-run. If a suppression is more than 6 months old → FAIL (it must be re-evaluated). | FAIL |
| W-SAST-01 | Low or Informational finding left undocumented. | WARNING |

---

## 5. Module Verification (`daw-verify-module`)

**Applies in:** the VERIFY phase.
**Basis:** requirements traceability, test coverage, the principle of independent verification.

### FAIL rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-VER-01 | AC with no passing test | **Every AC in the PRD must have at least one test validating it, and that test must be passing.** If an AC has no test, or the test exists but fails → FAIL. **On BUG** with no PRD passed or found for the ticket, there is no AC to check: the row passes and says that the fix-plan's steps and tests are the contract (F-VER-02 and F-VER-06 hold the report to them). A PRD that exists is checked as for any tier. | The AC is the contract with the user. Without a test validating it, there is no evidence it works. |
| F-VER-02 | Spec task not implemented | **Every task/block in the spec, or step in the fix-plan, must be implemented.** If a whole block or a fix-plan step has no corresponding code → FAIL. **On BUG** the steps are the numbered items under the fix-plan's `## Solution — steps`, and the report names each as `Step N`; a step it does not name, or names on a failing line (`❌`, `fail`), is a FAIL that names it. A fix-plan with no numbered step is a FAIL, never "all 0". | The spec is the approved plan. Partial implementation = an incomplete feature = a bug. |
| F-VER-03 | Test coverage below the floor | **Line, branch and function coverage must each be at or above the project's floor**, read from `AGENTS.md` §Testing. Where the project states none, `.daw/rules/testing.instructions.md` supplies 80/80/80 as the default. If any is below → FAIL. **With `tests.coverage` set and a measured receipt that holds (F-VER-08), the numbers are the measured totals and the report's are ignored**; a figure the format does not carry (Cobertura's functions) is not asked for and is said to be not measured. Without it, the numbers are the report's, and the row says they were reported by the model, not measured. | The floor belongs to the project, which is what F-TEST-05 says in the same catalog: a report that chooses its own floor passes itself, and a rule that hardcodes one calls a project with a 70% floor both PASS and FAIL depending on which of the two rules you read. Verify the numbers are met, not just that "there are tests". |
| F-VER-04 | No sad-path tests | **Every endpoint or function accepting input must have at least one test with invalid input.** If there are only happy-path tests → FAIL. | The worst bugs live in edge cases and sad paths. Testing only the happy path tests only 20% of the real behavior. |
| F-VER-05 | Lint/type checker fails | If the project has a linter or type checker configured and there are errors → FAIL. | Lint/type errors indicate code that can fail at runtime. You cannot verify code that does not compile or pass lint. |
| F-VER-06 | Spec tests not implemented | **Every test listed in the spec must exist and pass.** If the spec says "test: creating a product with an empty name returns 400" and that test does not exist → FAIL. The names are read **only from the spec's `Required tests`**, and only names: a path is not a test. Reading the whole document counted `tests/fakes.py` — which holds no test — among the promises, and round 6 watched the FAIL be closed by adding the file names to the report, which is what the rule had misread. **On BUG** the tests are the bullets under the fix-plan's `## Tests`: one that opens with a `test_x` name is held to that name, and one that is only a description is held to its position, `Test N` (`Test 1` is the regression test the template lists first), not on a failing line. A sentence has no stable name, and matching its words would break on any rewording. A missing or failing test is a FAIL that names it. | The spec's tests are quality commitments the user approved. Not implementing them is breaching the spec. |
| F-VER-07 | Block tests not proven by a run | **Every block of the spec needs a green receipt that `daw test green <block>` wrote** (`daw/tickets/<ID>/receipts/test-green-<N>.json`, witnessed in the ticket's journal): it ran the block's Required tests and then the whole suite with `tests.local.command`, and both passed. The receipt records the sha256 of every production file of every block; a file whose bytes changed since makes it **stale** → FAIL naming the file, until `daw test green` runs again. A block with no receipt, or one the journal does not witness → FAIL. A `skipped` receipt (the command could not start) or no `tests.local.command` at all is **not proven**: FAIL under `tests.local.required: true`, a warning otherwise. | The other rules read the model's report of its run; this one reads a run DAW made with the command the project declared. Bytes rather than times, so a write through the shell, which the pre hook cannot stop (`docs/RATIONALE.md` decision 11), still makes the receipt stale. |
| F-VER-08 | Coverage not measured, under the floor on the change, or lower than the merge base | **With `tests.coverage` set** (`report`, `format` `lcov` or `cobertura`, `floor`, 90 when unset), `daw test green <block>` reads the report the whole suite's run wrote (older than the run's start, missing, empty, malformed, with a DOCTYPE or an ENTITY, over 64 MB, outside the repository or through a symlink: **not measured**) and writes the receipt `test-coverage.json`, witnessed in the journal: the report's sha256, the sha256 of every file it measures, the totals, the lines the change adds or changes against its merge base with the default branch (`git diff -U0 --no-renames`, counted only where the report lists the line as coverable), and the merge base's total line coverage, measured once per merge base by the same command in a temporary worktree (`test-coverage-base.json`). No receipt, one the journal does not witness, one that measured nothing, or one whose measured files' bytes changed since → FAIL as **not measured**, never as 0% or 100%. The change's lines covered under `floor` → FAIL naming each file and its uncovered lines. Total line coverage lower than the merge base's → FAIL with both numbers; a merge base that could not be measured is a warning, and only the floor on the change is judged. A `floor` lower than the merge base's `.daw/config.yml` → FAIL. A change with no coverable line passes and says so. A pass gives the measured numbers and names the ones the format does not report. **Without `tests.coverage`**: a warning that coverage is the model's report, not measured. | The coverage numbers were the model's account until #155: this reads the report the project's own command wrote, at the moment DAW ran it, and holds it to the bytes it measured. The floor is on the change, so a legacy codebase is not refused for its past, and the total against the merge base is what "never lower coverage" means. |
| F-VER-09 | Test outside its level, or not proven at it | **With `tests.levels` set** in `.daw/config.yml`, for each test of the Spec that says one level: its file is under that level's `paths`, the question F-SPEC-27 asks at PLAN → otherwise FAIL naming the test, the level and its `paths`, on a fix-plan too; and both receipts of its block, `test-red-<N>.json` and `test-green-<N>.json`, witnessed in the journal, record it under `levels.<its level>`: `daw test red <N>` saw it fail and `daw test green <N>` saw it pass with that level's command. Missing in either, or recorded at another level → FAIL naming the block, the test, the level, which of the two and the command that earns it (for a red, with the block's code set aside). A `skipped` receipt (a level's command could not start), or no `tests.local.command` at all, is **not proven**: FAIL under `tests.local.required: true`, a warning otherwise. A fix-plan has no blocks, so its runs are a warning, not proven. A test with no single level (a Spec approved before F-SPEC-27) is a warning that names it. Whether the green run is still true of the production files is F-VER-07's question. **With none set**: one warning that the levels were not checked, F-VER-10 is not asked, and nothing that passed before is refused. A config that cannot be read → FAIL. | An e2e test that a unit runner was asked for, or that nobody ran, looks the same in a report as one that passed. A verdict that says nothing of the levels reads as one that checked them. |
| F-VER-10 | Test removed or newly skipped | **With `tests.levels` set**, the project's test files (`tests.local.paths` and the `paths` of every level) are compared with the merge base with the default branch: the ones the change touches, committed or not, untracked ones included. Counted over all of them by the test's name, fewer definitions than there → **removed**; as many, and fewer that are not skipped → **newly skipped**. Either is a FAIL that names each as `file::name`, up to 20 and then how many more. A test that moves to another test file is not lost, one renamed is removed, and one this branch added already skipped was never there. **A criterion excuses it** when the same criterion holds the test's name (as a whole word; a plain word or a title with spaces only between quotes or backticks; after `file::`, only in that file) and, outside quotes, a word that asks for it: to remove (`remove`, `delete`, `drop`, `retire`, `replace`, `rename`, `no longer`; `quitar`, `eliminar`, `borrar`, `retirar`, `reemplazar`, `renombrar`), or to skip (`skip`, `disable`; `omitir`, `saltar`, `desactivar`). The criteria are the ticket's ACs, as F-VER-01 reads them (of a PRD, the line of the AC's bullet) or, on a BUG with no PRD, the fix-plan's numbered steps; an AC that only names the test is the one it validates, and a spec's block excuses nothing. An excused test is in a passing row with its criterion's ID. **What is read**, without running or importing anything: Python with its own parser, and by pattern JavaScript and TypeScript (`it`, `test`, `specify`), Go, Java and Kotlin (JUnit, TestNG), C# (xUnit, NUnit, MSTest), Rust, Ruby (minitest, RSpec) and PHP (PHPUnit, Pest), each with its own words for a skip; a skip on a class or a group covers the tests in it, and a conditional one counts. A changed test file in another language, or that does not parse at the merge base, is a warning that names it; one that parsed there and does not now → FAIL. No merge base, or a question git could not answer → FAIL. No test path declared → a warning. **Not seen**: a skip made by the runner's configuration or by an `.only`, a test whose title is not a literal, and one replaced by another of the same name. A ticket stacked on one that has not merged is told of that one's removals too, until it merges. | #114 proves that the ticket's own tests failed first and pass after. The test that gets lost is the one that was there before, which no document of this ticket names, and a suite with one test fewer is as green as it was. |

### WARNING rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| W-VER-01 | Dead code | Unused imports, unreferenced functions, declared-but-unused variables. | Cleanliness. Does not affect functionality but reduces maintainability. |
| W-VER-02 | Business-logic coverage < 90% | Core business logic (services, domain) has coverage between 80–90%. It does not fail (it is above the minimum) but it should be higher. | `.daw/rules/testing.instructions.md` recommends 90%+ for business logic. |
| W-VER-03 | Fragile test | A test depending on execution order, global state, or hardcoded values (timestamps, IDs). | Test maintainability. Does not block but causes future flakiness. |

---
## 6. Test Run Report (`daw-test`)

**Applies in:** the CODE phase, before the `tests` gate is claimed.
**Artifact:** `docs/daw/reports/tests-{ticket}.md`.

**This section judges the model's report, not a run DAW made.** DAW runs the project's tests itself
only through the command the project declares (`tests.local`: `daw test red|green <block>`, read by
the pre hook and by F-VER-07 in §5). The counts below are still the model's account of a run it
did, and so is coverage unless `tests.coverage` is set, when F-TEST-04 reads the figures
`daw test green` measured from the coverage report (F-VER-08 in §5): guessing a runner, a directory or an environment in somebody
else's repository is what `docs/RATIONALE.md` decision 2 refuses.

What stops being optional is the account. `tests: true` used to be a sentence — no runner, no
command, no numbers, no names, nothing anyone could reproduce or act on. These rules make the report
a document; whether it is a true document remains the reader's judgement, and every run says so.

### The runs DAW makes (`daw test`, #114)

With `tests.local.command` set in `.daw/config.yml`, DAW runs the tests itself, as an argument list
with no shell and `tests.local.timeout-minutes` as its limit. A **test file** is one that matches
`tests.local.paths` or the `paths` of a level of `tests.levels` (`unit`, `integration`, `e2e`); any
other is production. F-SPEC-27 (§2.3) judges the level of each test a Spec names, F-VER-09 that it was
proven there, and F-VER-10 that no test of a test file is lost. **With `tests.levels` set**, each
Required test runs with the command of the level it says: the level's `command` with its `select`
(`{tests}` when it sets none), or `tests.local.command` where the level sets no command. A test that says no
single level runs with `tests.local.command`, and so does the whole suite, always. The runs:

- **`daw test red <N>`**, before Block N's code: every test the block's **Required tests** names
  (the bullet's first token in backticks, e.g. `` `tests/test_x.py::test_y` ``) must exist (its
  file is a test file, is on disk and holds the test's name) and, run alone, must
  fail. A missing test exits 2 naming it and writes no receipt; a test that already passes, or
  one that times out, is refused. A bare name (`` `test_y` ``) is looked for in the block's test
  files and, when `select` hands `{tests}` over as positional arguments (pytest's `{tests}`, not
  go's `-run {tests}`), is passed as `path::name` of the file that holds it, so the runner never
  reads it as a path it cannot find. Under an option (`-run {tests}`, or the npm proposal's
  `--testNamePattern={tests}`) the runner selects by name, so `path::name` reaches it as the name
  alone. The receipt `test-red-<N>.json` records the command, the selection, the exit code,
  the duration and the failing tests and, with `tests.levels` set, `levels`: for each one its command,
  its tests as the Spec names them and the failing ones.
- **The pre hook**, in CODE: a write to a production file of the block in progress (a file the
  block lists that is not a test file; the block after the last `block` record of
  the journal) is refused, naming the block and `daw test red <N>`, until that red receipt
  exists and the journal witnesses it.
- **`daw test green <N>`**, before the block is marked done: the block's tests together, then the
  whole command with no selection, must pass; a failure exits 2 quoting the runner's lines that
  name it, and the level whose run failed. Its receipt is what F-VER-07 reads and, with `tests.levels`
  set, its `levels` hold each level's command, tests and run, which F-VER-09 reads.
- **Skipped**: a command that cannot start (not found, not executable, exit 126 or 127) leaves a
  `skipped` receipt and exit 3. When it is one level's command, the reason names the level, and the
  other levels and the whole suite still run: a test that already passes is refused at red, and a failure at
  green is a failure. Skipped is not proven: the pre hook and F-VER-07 refuse it under
  `tests.local.required: true` and report it otherwise.

### FAIL rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-TEST-01 | Run not reproducible | The report must name the **runner** and the **exact command**. Missing either → FAIL. | A result nobody can re-run is an anecdote. This is also the only verification available to a human in ten seconds, which is the whole point of writing it down. |
| F-TEST-02 | Counts absent or impossible | Total, passed and failed must be present, and `passed + failed + skipped` must equal `total`. Missing or contradictory → FAIL. | Arithmetic is the one thing a report cannot get wrong quietly. A count that does not add up is a report about two different runs. |
| F-TEST-03 | Failure with no name | Every reported failure must be identified by its test ID. A count with no names → FAIL. | The corrective loop needs something to work from. "3 failed" tells nobody which three. |
| F-TEST-04 | Coverage incomplete or under the floor | Line, branch and function coverage must each be stated as a number, and each must be at or above the floor. Missing one, or under → FAIL. With a measured receipt (`tests.coverage`, F-VER-08), the measured figures replace the report's, and a figure the format does not carry (Cobertura's functions) is not asked for: the row says it is not measured. Without one, the row says the numbers were reported by the model, not measured. | One coverage number hides the other two: a suite can touch every line and no branch. Under the floor is the condition the loop exists for. |
| F-TEST-05 | Floor not stated or not sourced | The report must state the coverage floor and where it comes from (`AGENTS.md`, the spec). Absent → FAIL; stated without a source → WARNING. | A report that chooses its own floor passes itself. The floor belongs to the project. |
| F-TEST-07 | More than one run in one report | A count or coverage field appearing twice (a per-suite breakdown). Every rule reads the first value it finds, so a second suite is not checked at all → FAIL. | A green unit suite above a red integration suite was read as the unit suite alone, with five failures on the page nobody counted. |
| F-TEST-08 | A red run earning the gate | `Failed` greater than zero → FAIL. `daw-test`'s own criterion is 0 failing tests, and the validator that writes the gate's receipt was not checking it. | A report of a red run does not earn the tests gate, however complete the report is. |
| F-TEST-06 | Silent skip | Every skipped test must carry a reason. Skips with no explanation → FAIL. | A silent skip is the cheapest way to make a suite green, and it looks identical to a test that exists. |

### WARNING rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| W-TEST-01 | No lint or type-check result | The report does not state the linter or type checker's result. | VERIFY asks for it under F-VER-05, so this is a reminder rather than a block — but a CODE phase that never ran the linter will find out two phases later. |


---


## 7. Architecture Decision Record (`daw-create-adr`)

**Applies in:** the PLAN and CODE phases, whenever a decision is recorded.
**Artifact:** `docs/adr/adr-NNN-title.md` — outside `docs/daw/`, because the decision belongs to the
project rather than to the tool that helped write it.

**No gate reads this one.** An ADR is written only when a decision warrants it, so demanding one per
ticket would fill `docs/adr/` with filler — worse than the gap it closes. `validate_adr.py` is run by
the skill that writes the ADR, and its verdict is for the person reading it.

It exists because every other artifact here has a validator pinning its genre and this one had none.
An ADR **explains a decision already taken and binds nobody**; requirements live in the PRD and
binding design lives in the spec, both machine-checked. Nothing was catching an ADR that issued
orders instead — a document no gate reads, competing with the spec for authority over the code.

### FAIL rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| F-ADR-01 | Sections missing or empty | Context, Options considered, Decision and Consequences must all be present and written in. Missing, empty or still a placeholder → FAIL. | The four together are what makes it a record rather than a note. Consequences is the one that gets dropped, and it is the one the future reader needs. |
| F-ADR-02 | Fewer than two options | At least two options under `### ` headings. One or none → FAIL. | One option is a preference. Recording it as a decision is how a preference acquires the authority of one. |
| F-ADR-03 | Normative language | No `must` / `shall` / `should` / `debe` / `tiene que` (and their forms) in **Decision** or **Consequences**. Quoted text and code are exempt. → FAIL. | This is the rule that makes it an ADR. An obligation written here is a requirement that no acceptance criterion covers and no gate reads, competing with the spec for authority over the implementation. |
| F-ADR-04 | Status not actionable | `Status` must be `Accepted` or `Superseded by ADR-NNN`. Anything else → FAIL. | A decision is live or it was replaced by a named one. "Obsolete" with no successor leaves the reader no thread to pull. |
| F-ADR-05 | Number missing or taken | The filename must be `adr-NNN-title.md` and NNN must be unused in `docs/adr/`. → FAIL. | The number is the document's identity: it is how a successor names what it supersedes. Two decisions on one number make every reference ambiguous. |

### WARNING rules

| ID | Check | Precise description | Basis |
|---|---|---|---|
| W-ADR-01 | Longer than it should be | More than ~45 lines of prose against the skill's ceiling of about 30. | A long ADR stops being read, and an ADR nobody reads is a decision nobody can find. What belongs to the design belongs in the spec. |
| W-ADR-02 | No ticket | The header names no ticket. | Some decisions predate any ticket, so this is a reminder — but without it nothing connects the decision to the work that caused it. |


---


## Quantitative Summary

| Area | FAIL rules | WARNING rules | Total |
|---|---|---|---|
| PRD | 14 | 7 | 21 |
| Spec / Fix-Plan | 27 | 3 | 30 |
| Threat Model | 7 | 2 | 9 |
| SAST | 19 | 1 | 20 |
| Test Run Report | 8 | 1 | 9 |
| Module Verify | 10 | 3 | 13 |
| ADR | 5 | 2 | 7 |
| **Total** | **90** | **19** | **109** |

---

## Operational Skills (no rules in this catalog)

The following skills perform operational checks (direct pass/fail) and have NO rules enumerated in
this catalog. Their behavior is defined in their respective instruction files:

| Skill | Phase | Behavior | Defined in |
|---|---|---|---|
| `daw-validate-arch` | CODE | Validates the project's architecture conventions. The rules depend on the target project (`AGENTS.md`). If it reports violations → BLOCKED. | `.daw/rules/code.instructions.md` |
| `daw-test` | CODE | **Moved to §6.** Its run report has `F-TEST-01`…`08` and `W-TEST-01`, and the `tests` gate refuses without the receipt they write. This row said it was a runner with no rules in this catalog while the catalog carried eight of them. | Runs the test suite. If it fails → BLOCKED. It is a runner, not an artifact validator. | `.daw/rules/code.instructions.md`, `.daw/rules/testing.instructions.md` |

These skills are operational gates: they run and report pass/fail. Test quality rules (coverage,
traceability, sad paths) are evaluated in the VERIFY phase by `daw-verify-module` (section 5 of this
catalog).

---

## How a validation runs — the same four steps every time

This section is the protocol. Every skill in this catalog follows it, and a skill that skips a step
has not validated anything, whatever its box says.

### 1. Run the script. It IS the validation.

| Skill | Script | Receipt it writes on PASSED |
|---|---|---|
| `daw-validate-prd` | `.daw/scripts/validate_prd.py <artifact> --tier <tier>` | `.daw-sessions/prd-validated-<hash>` |
| `daw-validate-spec` | `.daw/scripts/validate_spec.py <artifact> --tier <tier>` | `.daw-sessions/spec-validated-<hash>` |
| `daw-threat-modeling` | `.daw/scripts/validate_threat.py <artifact> --tier <tier>` | `.daw-sessions/threat-validated-<hash>` |
| `daw-verify-module` | `.daw/scripts/validate_verify.py <artifact> --tier <tier>` | `.daw-sessions/verify-validated-<hash>` |
| `daw-security-sast` | `.daw/scripts/validate_sast.py <artifact> --tier <tier>` | `.daw-sessions/sast-validated-<hash>` |
| `daw-test` | `.daw/scripts/validate_tests.py <artifact> --tier <tier>` | `.daw-sessions/tests-validated-<hash>` |

The hash is of the artifact's **current bytes**, and the gate the phase needs asks for exactly that
receipt. So the incentive points the right way: there is no route to the next phase that goes around
the checklist, and editing the artifact afterwards costs another run rather than nothing.

`daw-security-sast`'s receipt is the newest and the one whose scope is easiest to overread. **It
attests the REPORT, never the code.** DAW does not scan anything: the finding is a model reading
source, and no file will make that a proof. What the validator answers is structural — every
catalogued category carrying a verdict, every finding naming a file and a line, the stated result
consistent with the severities listed, every Medium fixed or suppressed, every suppression carrying
its fields and inside its review window.

That distinction is the whole of it, and it is the same one `validate_verify.py` already makes: the
numbers stay the model's, the completeness stops being optional. What went unguarded while the
distinction was being argued about was the report itself — nineteen rules catalogued here, none of
them ever executed, and a `sast` gate that turned true because the model said the reading went well.

### 2. Fix what the script found — the loop, before anyone is asked anything

- **❌ FAIL — the loop is mandatory.** Correct the artifact and run the script again. Repeat until
  zero FAILs or until a fix would require deciding something nobody has written down. Fix **only
  what the rule names**: a rule about a missing test list is not permission to invent requirements,
  and an invented requirement is a worse defect than the one it silenced.
- **⚠️ WARNING — attempt it.** Same restriction. If clearing it needs a decision, leave it and carry
  it to step 3. Warnings never block.
- **Never edit the rules, the catalog, or the script to make a check pass.** That is the one
  correction that is always wrong.

### 3. Ask, only about what is genuinely undecided

Whatever survives the loop because it needs a human decision becomes a question — asked **after** the
loop, never instead of it. Each question carries: what is missing, **2–4 concrete options** with what
choosing each one means, and the option of the user answering in their own words. Ask in plain
language: the user is deciding about their product, not about this pipeline's vocabulary.

### 4. Show the whole table, then ask for approval

Paste the script's output **verbatim**. Not a summary, not the IDs with the descriptions dropped, not
"7 checks passed" — every row, with its ✅ / ⚠️ / ❌, its rule ID and what was checked. Then the
totals, the verdict, and **always the link to the full report on disk**, which every script writes
next to the artifact as `<artifact>.validation.md`.

A run that shows the user no checklist did not validate anything they can act on. The user is the one
approving; approval on a summary is approval of a summary.

**A re-validation is a validation, and it shows the whole table too.** Running the script again on an
artifact that has not changed — reopening a ticket, resuming after a split, being asked to advance a
second time — ends in the same paste, in full. The temptation to compress it is specific and it is
wrong twice over: *"you already saw this"* is a claim about a previous screen, in a session that may
not be this one, and *"the receipt already matches"* answers a different question — the receipt says
the bytes are unchanged, not that anyone read what was checked. Measured live: the first run of five
PRDs printed five complete tables, and the re-validation of the same artifact minutes later collapsed
to `Validación: ✅ PASSED (7 checks)`. Same script, same output, half of it withheld at exactly the
moment the user was asked to approve.

---

## Validation Report Format

Every validation skill must produce a report in this format:

```
┌─────────────────────────────────────────────────────────────┐
│  /daw-validate-[type] [artifact] — [PASSED | FAILED]         │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  [Section 1: category name]                                  │
│    ✅ [ID]: [check description] (if it passed)               │
│    ❌ [ID]: [check description] (if it failed)               │
│       → [explanation of what is missing and how to fix it]   │
│    ⚠️  [ID]: [check description] (if warning)                 │
│       → [improvement suggestion]                             │
│                                                              │
│  [Section 2: category name]                                  │
│    ...                                                       │
│                                                              │
│  ────────────────────────────────────────────────────────────│
│  Total: [N] passed, [M] failed, [K] warnings                 │
│  Result: [PASSED if M == 0 | FAILED if M > 0]                │
│  Full report: [path to <artifact>.validation.md]             │
│  Next: [what to do based on the result]                      │
└─────────────────────────────────────────────────────────────┘
```

The **Full report** row is mandatory and never a placeholder: it is the path the script printed, and
it is what lets the user read the whole checklist without asking for it again.

**Result rule:**
- If there is at least 1 FAIL → result = **FAILED**. Gate blocked.
- If there are 0 FAILs → result = **PASSED** (with or without warnings).
- Warnings are reported but never block.
