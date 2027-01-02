# DAW — The Method

## What DAW is

DAW is a **structured development pipeline for AI agents** (Claude Code, Codex CLI, Copilot CLI,
Cursor, Gemini CLI, OpenCode). It defines a
state machine that walks the agent step by step through a complete development cycle: from
understanding what has to be done, to shipping the code with a commit, a PR and a closed ticket.

### The problem it solves

AI agents have three recurring problems when working on code:

1. **They skip steps** — straight to writing code, without understanding requirements or planning.
2. **They lose context** — in long sessions they forget earlier decisions or the state of the work.
3. **They get overloaded** — give them every rule at once and they follow some and ignore the rest.

### The solution

DAW implements three mechanisms:

- **A state machine**: the agent can only be in one phase at a time, with explicit allowed and
  blocked actions.
- **Lazy loading**: each phase loads only the relevant instructions, avoiding context overload.
- **Blocking gates**: you cannot advance a phase without meeting verifiable conditions (tests
  passing, clean SAST, the user's approval).

---

## Work Classification

When the user makes a request, CLASSIFY sorts it into one of two families:

**Stateless** — `QUERY` (an informational question, read-only). It is resolved inside IDLE: it
does **not** modify `daw/tickets/<ID>/state.json`, does not start a phase, and is not recorded in the `tier`
field. A request that has nothing to do with the repo's code is not classified at all: DAW governs
what happens to the code, not everything you are asked for.

**Stateful** — the four types, `FEAT`, `BUG`, `DOC` and `TASK`. They record their type in the state
(`tier`) and advance through the phases, each asking only for the gates the ticket owes.

**An idea, not a change** — `/daw-explore`. A request to think about something rather than change
it gets no ticket: the skill talks it through, writes no state, and ends with a list of proposed
tickets; only the ones the user approves are created, each with notes that DEFINE reads first. It
replaced the DISCOVERY tier (#160): no new ticket enters DISCOVERY, and one opened before goes on
and closes by its own rules (`DISCOVERY → IDLE`).

### Types (canonical table)

| Type | What it is | ID and branch | Notes |
|---|---|---|---|
| `QUERY` | An informational question | none (stateless) | Read-only. Does not touch the state. |
| `FEAT` | Something new | `FEAT-`, `feat/` | An OpenSpec change + a spec with blocks + scope control. |
| `BUG` | Something broke, including a live production bug | `FIX-`, `fix/` | An RCA that names its files, and a regression test. A fix-plan with its rollback plan when its files ask for a Spec. The RCA says why `openspec/specs/` stays as it is, or the ticket has a change that alters it. |
| `DOC` | Only documents | `DOC-`, `docs/` | Judged by the rules of a FEAT, for the steps it owes. |
| `TASK` | Any other work | `TASK-`, `chore/` | The same. |
| `FREE` | Work with no pipeline, when the user asks for it | none | See `classify.instructions.md`. |

The type says what the work is, never its size. **What a ticket owes is computed** from its type and
from the files it changes: `daw steps --type <TYPE> --file <path>` before it is opened, `daw steps
<ID>` after, and it is asked again when the cause or the Spec names more files, and from CODE on with
every file the branch really changed. A gate nobody owes is passed, and the history says so. One that
comes to be owed later is earned where the ticket stands, and a sensitive file is not written before
its threat model. The path is in `transition-graph-2.json`, version 2 of the graph,
and the ticket's state says so in `graph`.

**Tickets opened before the types (#261).** `FEATURE`, `FIX` and `QUICK-FIX` open no new ticket: what
replaces each is FEAT, BUG, and BUG (or TASK or DOC, when nothing is broken). One already open walks
version 1, `transition-graph.json`, with every gate of it, until it closes: FEATURE and FIX the full
pipeline, QUICK-FIX a short one (`CLASSIFY → DEFINE → CODE → CLOSEOUT`: a 4-line fix-brief, tests
and SAST, guarded by the shared gate against sensitive paths and more than 10 lines). `DISCOVERY` is
older still (`DISCOVERY → IDLE`): one open closes with its `commit` and `pr`.

> ℹ️ Type names are written to the state as **enum identifiers** — they are what the FSM and
> the two graphs validate against, not display text.

---

## Pipeline

```
CLASSIFY → DEFINE → PLAN → CODE → VERIFY → CLOSEOUT → IDLE
```

Every `→` transition requires the user's explicit approval. **Unless the ticket was classified `autonomy: "autopilot"`**, where the arrows stop waiting and nothing else changes — see `.daw/orchestrator.md` § Autonomy.

Six phases. CLASSIFY is not numbered in the status line, so the numbering the agent shows you
runs over the other five: DEFINE(1) → PLAN(2) → CODE(3) → VERIFY(4) → CLOSEOUT(5).

| Phase | What it does | Exit gate |
|-------|--------------|-----------|
| **CLASSIFY** | Classifies the type, reads the stack, assigns a ticket and creates the branch | The user confirms the classification |
| **DEFINE** | Writes/reviews the PRD, controls scope | The user approves the PRD |
| **PLAN** | Designs the technical solution, writes the spec/fix-plan to disk | Spec approved + threat model |
| **CODE** | Implements block by block, writes tests | Tests pass + clean SAST |
| **VERIFY** | Cross-verification against the PRD and the spec, written to a report | verify-module passes |
| **CLOSEOUT** | Commit, PR, tracker update | The user confirms the closeout |

### Behavior by type in each phase, when the ticket owes it

| Phase | FEAT | BUG |
|-------|---------|-----|
| **CLASSIFY** | Classifies, assigns FEAT-NNN | Classifies, assigns FIX-NNN |
| **DEFINE** | Full PRD + scope control | Root cause analysis + reviews PRDs, gate if there is a gap |
| **PLAN** | Spec with blocks + threat modeling | Fix-plan + rollback plan + threat modeling |
| **CODE** | Block by block from the spec | Steps from the fix-plan, stability first |
| **VERIFY** | verify-module | verify-module |
| **CLOSEOUT** | Commit + PR + tracker | Commit + PR + tracker |

> A DOC and a TASK do what a FEAT does, for each step they owe.

---

## Control Mechanisms

### 1. Lazy loading
The router (the "Phase Router" section of `orchestrator.md`) defines which instruction files load in
each phase. The agent **never** loads instructions from a phase other than the current one.

### 2. Blocking gates
- **SAST** (CODE phase): `daw-security-sast` must pass before advancing to VERIFY.
- **Tests**: the full suite must pass before leaving CODE.
- **User approval**: every phase transition is confirmed by the user. Under `autopilot`, only the acts that leave the repository are (a merge, a tracker ticket).

### 3. Multi-session persistence
The state is stored in `daw/tickets/<ID>/state.json`. If a session is interrupted, the next one picks up where
it left off. Block-by-block progress is tracked in the state's `block` field.

### 4. Self-check
The agent verifies its own state before every write action. If it detects an inconsistency between
what it is doing and the current phase, it stops and reports.

---

## File Layout

```
.daw/                        ← THE METHOD (tool-agnostic)
  orchestrator.md                   The state machine and the phase router
  rules/
    classify.instructions.md          Phase: classifying the request
    define.instructions.md            Phase: requirements and PRD
    plan.instructions.md              Phase: technical planning and specs
    code.instructions.md              Phase: implementation
    verify.instructions.md            Phase: verification
    closeout.instructions.md          Phase: commit, PR and the closeout itself
    discovery.instructions.md         Tier: DISCOVERY tickets opened before /daw-explore
    state.instructions.md             The state schema (always loaded)
    validation-rules.instructions.md  The central catalog of validation rules
    testing.instructions.md           Convention: testing and coverage
    commits.instructions.md           Convention: Gitmoji + Conventional Commits
    security.instructions.md          Convention: security and SAST
    tracker.instructions.md           Convention: tracker integration
    branches.instructions.md          Convention: branching and naming
    transition-graph.json             Legal transitions + required gates, for a ticket of a tier
    transition-graph-2.json           The same, for a ticket of a type (FEAT, BUG, DOC, TASK)
    path-rules.json                   The kinds of a path, which `daw steps` reads
  scripts/
    transition.py                     Builds the next state (the sanctioned write)
    validate-transition.py            The FSM: what a transition may do, and the source guard
    hook-gate.py                      The one entry point every tool's hook calls
    session-boot.py                   Materialises the state, warns about concurrent sessions
    validate_prd.py                   Writes the receipt the `define` gate asks for
    validate_spec.py                  Writes the receipt the `spec` gate asks for
    validate_threat.py                Writes the receipt the `threat` gate asks for
    validate_tests.py                 Writes the receipt the `tests` gate asks for
    validate_sast.py                  Writes the receipt the `sast` gate asks for
    validate_verify.py                Writes the receipt the `verify` gate asks for
    check_facts.py                    Checks a text's facts about the code against HEAD
    daw_facts.py                      Checks a Spec's facts again once the branch takes main
    impact_scan.py                    Validates the impact scanner's result before PLAN ends
    daw_split.py                      Splits a ticket by part from a checked plan (`daw split`)
    daw_whole.py                      Runs a split ticket's criteria and its whole flow with its parts together, and closes it (`daw whole`)
    daw_steps.py                      The steps a change or a ticket owes, and the gates it passes

.claude/                     ← THE WIRING (one of these per tool)
  settings.json                     Which hooks run and when
  skills/*/                         17 pipeline skills (invoked as `daw-<name>`)
  agents/*.md                       5 specialized agents (spawned as `daw-<name>`)
  hooks/                            The enforcement scripts

AGENTS.md                    ← The project's context — you fill this in
daw/tickets/<ID>/state.json  ← The ticket's state, on its branch (DAW writes and commits it)

docs/
  daw/                              Everything the pipeline produces, namespaced
    prd/                            Generated PRDs and fix-briefs
    specs/                          Specs, fix-plans, RCAs
    discovery/                      Discovery concepts
    security/                       Threat models and SAST reports
    reports/                        Verification reports
  adr/                              Architecture Decision Records — deliberately
                                    OUTSIDE docs/daw/: the decision belongs to
                                    the project, not to the tool that recorded it
```

---

## Version

The method does not carry a number of its own. There is **one** product version —
`CHANGELOG.md` states it and every manifest repeats it — and each rule file
carries its own in its frontmatter, bumped when that file changes.

A third number here said `2.2.0` while the product said `1.0.0`, and nothing
compared them, so it drifted for as long as it existed. `CONTRIBUTING.md` has the
rule and `scripts/check_versions.py` enforces it.

## Rule files — Phases

- [classify.instructions.md](classify.instructions.md) — Classifying the request
- [define.instructions.md](define.instructions.md) — Requirements definition and the PRD
- [plan.instructions.md](plan.instructions.md) — Technical planning and specs
- [code.instructions.md](code.instructions.md) — Implementation
- [verify.instructions.md](verify.instructions.md) — Verification
- [closeout.instructions.md](closeout.instructions.md) — Commit, PR, tracker and closeout
- [discovery.instructions.md](discovery.instructions.md) — The DISCOVERY tier, for tickets opened before `/daw-explore`

## Rule files — Conventions

- **Architecture conventions** — defined in the target project's `AGENTS.md` (not a DAW file; the
  user fills it in)
- [state.instructions.md](state.instructions.md) — The `daw/tickets/<ID>/state.json` schema and how to write it
- [validation-rules.instructions.md](validation-rules.instructions.md) — The 109 validation rules
- [testing.instructions.md](testing.instructions.md) — Testing and coverage conventions
- [commits.instructions.md](commits.instructions.md) — Gitmoji + Conventional Commits and PRs
- [security.instructions.md](security.instructions.md) — Security practices and SAST
- [tracker.instructions.md](tracker.instructions.md) — Tracker integration
- [branches.instructions.md](branches.instructions.md) — Branching conventions

## Examples

- [before-after-1.md](examples/before-after-1.md) — A complete BUG flow
- [before-after-2.md](examples/before-after-2.md) — A FEAT flow with scope control
