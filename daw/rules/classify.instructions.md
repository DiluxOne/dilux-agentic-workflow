---
applyTo: '**'
version: 2.28.0
---

# CLASSIFY Phase (Recognition and Classification)

**Goal:** understand the codebase, classify the user's request, and prepare the state for the
pipeline.

---

## Step 0: Enter the phase first

Write `IDLE → CLASSIFY` **before any classification work**, in the same response that answers the
user's request:

```bash
.daw/scripts/transition.py --to CLASSIFY --action "clasificar: <the request, in a few words>"
```

**Add `--write`: the helper is the only writer of the state.** Without it, it only PRINTS the next
state. Until the ticket has an ID and a branch, CLASSIFY keeps its state in
`.daw-sessions/classify.json`, local and ignored; the edge that leaves CLASSIFY creates the ticket's
branch `<prefix>/<ID>-<short-name>` from `origin/<default>`, writes `daw/tickets/<ID>/state.json`
there and commits it (see `.daw/rules/state.instructions.md`). Running the command without
`--write` and moving on leaves the phase where it was: measured live, a model read back a state
saying `"phase": "CLASSIFY"`, announced the pipeline had advanced, and on disk the phase was still
IDLE. The helper says so on stderr; this line is here because the phase rule is what gets loaded.

**A second ticket while one is in flight opens its own worktree, not a negotiation.** When the
state already carries a mid-phase ticket and the new request is not about it, the choice is never
"abandon or mix": run `python3 .daw/scripts/ticket_worktree.py open --ticket <NEW>` — a sibling
working tree, detached at the freshly fetched origin default, inheriting NO state (the standing
tree's half-done work is exactly what the new ticket must not build on) — and work the new ticket
THERE, where its own CLASSIFY starts from IDLE and names its branch as always. One state per
directory is the law that makes this safe, and the worktree is how the law scales to two tickets.
Consolidation needs no machinery: the parallel branches land as pull requests IN ORDER against
main. Closing the worktree obeys the same law as every close — the forge's MERGED PR, or a
declared `--drop "<why>"`; a dirty worktree is never removed.

Nothing here waits, in either autonomy mode: the user just spoke, and this arrow is what their
message asked for. What waits under `step-by-step` is the NEXT one — the ok that closes this phase pays
`CLASSIFY → DEFINE` and nothing else, which is also all the closing banner may promise. Classifying
while the state still says IDLE looks harmless and costs the user a turn: their ok then owes two
transitions, the hook (correctly) lands only one, and the second sits until an ok that decides
nothing. Measured on two consecutive manual runs, with the banner promising an arrow the
enforcement could not let it deliver.

---

## Step 1: Project stack

The stack lives in **`AGENTS.md`**, section "Stack". **That is the only place.** No derived file is
generated: duplicating the stack across two files guarantees that at some point they will say
different things.

**Protocol:**

1. **Read the "Stack" section of `AGENTS.md`.**
2. **If it is complete** → use it and skip to Step 2. There is nothing else to do.
3. **If `AGENTS.md` does not exist at all** — which is the ordinary state of a **plugin** install,
   where nothing was ever written into the repo — say so and offer to create it:

   ```
   This repo has no AGENTS.md. DAW reads the stack from there, and under a plugin install
   nothing has written one. Shall I create it with the headings the method reads —
   Stack, Commands, Conventions, Testing — filled in from what I can detect here?
   ```

   With the user's confirmation, create it with **the project's own content and nothing of DAW's**:
   no activation block, no phase references, no template boilerplate. `AGENTS.md` is the project's
   file whether or not DAW is what asked for it, and a plugin that leaves DAW content in a repo is
   the thing the plugin install exists to avoid. Then continue at point 3 below with what you wrote.

   If the user declines, **STOP** — the same stop as an empty stack. You cannot plan blind.
4. **If it is empty or still has unfilled placeholders:**
   - **If the repo has configuration files** (`package.json`, `pyproject.toml`, `go.mod`,
     `build.gradle`, `Gemfile`, etc.): scan them, detect language, framework, test runner, linter,
     ORM/DB and package manager, and **hand the user the finished text to paste into `AGENTS.md`**:

     ```
     Your AGENTS.md does not declare the stack. Here is what I detected in the repo:

     | Field | Value |
     |-------|-------|
     | Language | [detected] |
     | ...      | ...       |

     Shall I add this to the "Stack" section of your AGENTS.md?
     ```

     With the user's confirmation, write it **into `AGENTS.md`** and continue.
   - **If the repo has NO configuration files** (a new project, no code yet): **STOP**. There is
     nothing to detect, and you cannot plan or implement blind.

     ```
     I need the stack to work, and your AGENTS.md does not have it yet.
     Fill in the "Stack" section of AGENTS.md and we start over.
     ```

**Hard rule:** the stack is **written once, in `AGENTS.md`**, and the user always confirms it. DAW
can detect it and propose it — never assume it, never store it somewhere else.

### Step 1.1: Does the stack cover what this repo actually does?

A declared stack can be complete and still leave DAW running the wrong commands: the repo has a
linter DAW was never told about, or a CI job that runs something no gate will.

Invoke `Skill(skill="daw-context-check")`. Once per ticket, here, because this is the last moment
before the pipeline starts spending time on the wrong commands.

**It does not block.** It reports what the repo declares and the context file does not, with the
evidence and the line to add. The user accepts, declines, or ignores it, and the answer is recorded
so it is not asked again for this ticket. If there is nothing to report it says one line and gets out
of the way. Do not turn its findings into gates, and do not treat a decline as a reason to stop:
whether a project should run a linter is not DAW's call.

**What IS gated is that it ran.** Land what the skill found — or the line
`Nothing to report: the context file matches the repo.` — in
`.daw-work/context-check-<ID>.md`, where `<ID>` is the ticket this classification names. The
`CLASSIFY → DEFINE` edge refuses to open without that file (FREE is exempt — it
runs no stack commands, so there is nothing for the comparison to protect): this step was skipped, silently, on two
measured general runs, and a step only prose orders is a step the least obedient model decides
about. The file does not prove the comparison was good — it makes skipping it a deliberate act
that leaves no file where the record demands one.

### Step 1.2: Is this repo part of a family?

Read the **`## Repo family`** section of `AGENTS.md`. No section → the repo is standalone: skip
this step entirely, ask nothing, change nothing. That absence IS the mono/multi switch, and it is
the user's file that flips it — never the installation.

When the section exists, **the impact analysis is classification's first duty — from ANY repo of
the family, this one included**. It is a gate, not a suggestion: CLASSIFY→DEFINE refuses without
the validated verdict's receipt. The step (`/daw-family-impact` is the full protocol):

1. **Gather the facts by script**: `python3 .daw/scripts/family_impact.py --ticket <TICKET>`. It
   resolves the workspace and every member and **reads them at their default branch straight
   from the forge — nothing is cloned**: looking at the family is not a reason to put it on
   disk, and at a family of a thousand it is not affordable either. A sibling clone that
   already exists is the offline fallback, fetched first. Each repo is recorded at the SHA it
   was read AND with how it was read, so a stale disk and the forge never make the same claim.
   The standing repo is fast-forwarded only when clean and on its default branch; a diverged
   tree is reported, never merged over. **When the workspace carries a derived store**
   (`docs/daw/store/renglones.md`), each member also arrives with its renglón and the commit
   that row was written at: a row written against an older commit is REPORTED as behind, never
   hidden and never a blocker — the analysis still happens, over facts that say how old they
   are. No store → the analysis runs on the declared seams alone, exactly as before.
2. **Write the verdict** to `.daw-work/impact-<TICKET>.md`: EVERY member, impacted (with what
   part hits it) or `Sin impacto: <reason>` — the reason names the contract that stays intact.
   Walk `Consumed by` of everything the work touches: a consumer of a changing seam missing from
   the impacted list is the analysis failing at its one job.
3. **Validate it**: `family_impact.py --validate .daw-work/impact-<TICKET>.md` — every member
   accounted for, no invented repos. The PASS writes the content-hashed receipt the edge
   demands; editing the verdict afterwards kills the receipt.
4. **Classify with the verdict in hand:**
   - **Only this repo impacted** → an ordinary local ticket: classify normally, pipeline
     unchanged. Belonging to a family is not a toll on local work.
   - **Several repos impacted, and this repo is NOT the workspace** → the initiative's parent is
     a committed document and it lives in the workspace — this session cannot write it (nothing
     writes outside its own repo, ever). Name the move and stop: `cd <workspace clone>` and open
     the initiative there — the verdict travels with you (paste it; the workspace re-earns its
     own receipt).
   - **This repo IS the workspace** → classify the initiative as a FEAT that DEFINE **splits
     by part** (`define.instructions.md` § Split Protocol): at least one part per impacted repo,
     the order from the dependency chain, each part run in its own repository — and the parts
     must agree with the verdict: the same impacted set, and no excluded member.

A child ticket opened FROM a parent initiative (the request names it, or the PRD parent's row does)
reads the parent index from the workspace clone or the forge — **read-only** — and, when its row
depends on another repo, asks the forge whether that repo's child PR merged before entering CODE.
Building on a dependency that is not on main yet is a fact to put in front of the user, not a
detail to discover in integration.

**The walk continues from the session you are in.** When a child's closeout ends (its PR open or
merged), offer the initiative's next step instead of parking the user at a table: run
`python3 .daw/scripts/family_next.py --ticket <TICKET>` and put its one verdict on screen — the
stale row to correct, the next repo or part to walk to, the blockers by name, merged and not checked
yet (`daw whole`, for a ticket split by part), or all-done
(`/daw-family-status` is this step as a skill, callable from any member at any time). With the
user's ok, MOVE to the next child's sibling clone and open its run THERE: each repository's own
state, hooks and gates rule in its own directory, and the session carries nothing across but the
initiative's id. The pilgrimage was the design's cost, not its point — the conductor is how one
session walks the whole family without ever writing outside the repo it stands in.

**When the conductor prints more than one ready part, the walk may fork.** In a tool that can
orchestrate subprocesses (Claude Code: background tasks, subagents), offer — with the user's ok,
once — to run the ready children IN PARALLEL: each child launched as its OWN agent session
standing in its own sibling clone, so each repository's hooks, gates and state rule its run
exactly as in the sequential walk. The orchestrating session never edits a sibling's tree itself
— it launches, watches, and relays. Only the user's questions surface to the main screen
(approvals, disambiguations); a child that stops — an undocumented decision, a corrective
ceiling — is reported, never answered for. Each child ends at its own OPEN pull request, because
merging asks a human, always. As merges land: update-row through the forge, ask the conductor
again, launch what the merges unblocked. In a tool with no such orchestration the parallel offer
simply does not exist — the sequential walk IS the flow there, not a degraded copy of this one.

### Step 1.3: What does the organization already know?

Before classifying a request that **crosses family seams or names an initiative** (and only then —
a typo consults nothing), gather what the organization already knows about it: what each repo
does, what was decided before, what is open. Two channels, in order, degrading gracefully:

1. **The declared memory.** If `AGENTS.md` carries an `## Organizational memory` section naming an
   MCP server (any second brain — the section names the tool, the method never does), query it:
   prior decisions on these seams, the repos involved, open initiatives.
2. **The committed record, with no memory declared or the memory unreachable.** The family
   catalog, the workspace's initiative indexes, the sibling repos' `decisions-*.md` and ADRs.
   Slower than semantic search, same truth — the truth always lived in git; a memory service is
   the accelerator, never the source.

**Whatever the channel: cite the source of every finding** ("the back decided idempotent-by-key —
`decisions-TIENDA-88.md`" / "note *Webhook idempotente*, workspace tienda-demo"). A finding with
no source is not memory, it is a hunch, and it is not used. Surface what was found in the
classification box; found nothing → say "no relevant prior record" and classify anyway. **Never a
gate**: an absent section, an unreachable server or an empty answer change nothing about the
pipeline — this step informs the classification, it does not permit it.

---

## Step 2: The type of the work

Analyze the user's request. Work that changes the repository has one of four types, and a ticket is
opened with one of them and nothing else:

| Type | What it is | ID | Branch |
|------|-----------|----|--------|
| `BUG` | something broke: what exists does not do what it should | `FIX-` | `fix/` |
| `FEAT` | something new: what the product does changes, or grows | `FEAT-` | `feat/` |
| `DOC` | only documents change | `DOC-` | `docs/` |
| `TASK` | any other work: a refactor, a dependency, a build or a tool | `TASK-` | `chore/` |

**The type says what the work is, never how big it is.** Do not estimate lines or files to choose
it, and do not choose it for the steps it saves: what a ticket owes is computed from its type and
from the files it changes, again each time the cause or the Spec names more of them. Small work
pays little because its files ask for little, and work that turns out bigger owes more on the same
ticket: it is never abandoned and opened again for having grown.

- Two seem to fit: what broke is a `BUG`, even when the fix adds something; what a user had never
  had is a `FEAT`. Documents that come with a code change belong to the change's own type.
- **With a tracker issue, the type is the one the issue has.** `daw new --issue <n>` reads it from
  the forge (Bug, Feature, Docs, Task, and Azure DevOps' own names), and refuses a `--type` that
  contradicts it. Show that type in the box. When the person disagrees with it, they change the
  issue's type: you do not.

FEATURE, FIX and QUICK-FIX open no ticket any more: `daw new`, the helper and the hooks refuse them,
naming the type (FEATURE is FEAT; FIX is BUG; QUICK-FIX is BUG, or TASK or DOC when nothing is
broken). Only a ticket opened before walks with one, by its own path, until it closes.

### What it will owe

Before the box, name the files you expect the work to change and ask:

```bash
python3 .daw/scripts/daw.py steps --type <TYPE> --file <path> --file <another path>
```

It prints each step the ticket owes with the rule that asks for it, and the ones that are decided
when the Spec or the cause names the files. Put that answer in the box, and pass the same `--file`
on the edge out of CLASSIFY (Step 6). You do not work the steps out yourself, and no flag takes one
away: `--owe <step>` only adds, when the person wants more than the rules ask for. A `DOC` or a
`TASK` whose files nobody can name yet owes every step until they are.

### QUERY (Stateless)
The user asks something informational, without requesting code changes.
- Examples: "how does X work?", "where is the file that does Y?", "explain this function to me"
- **Action:** answer directly. Do not touch `daw/tickets/<ID>/state.json`. Do not change phase. Done.

> **Anything that is not about the repo's code is not classified at all.** Drafting an email,
> putting a deck together, summarizing a sprint: do it and move on, with no tier, no state and no
> tool restrictions. DAW governs what happens to the code, not everything you are asked for.

### An idea, not a change: `/daw-explore`, and no ticket
When the request is to **think** about something rather than to change it, it is not a tier:
- The user wants to explore an idea without implementing code yet
- The request is vague or broad and needs refining before it becomes tickets
- The goal is to plan how to split a large project into implementable pieces
- Examples: "I want to build a marketplace", "I need to define the features of a CRM", "I have this
  idea and want to think it through"

Offer `/daw-explore` and **create no ticket**: no `daw new`, no branch, no state. The conversation
ends with a list of proposed tickets, and only the ones the user approves are created (as FEAT, BUG,
DOC or TASK), each with its notes, which DEFINE reads first. Leave CLASSIFY without a ticket.

DISCOVERY is no longer a tier for a new ticket: `daw new --tier DISCOVERY` and the edge into it are
refused, naming `/daw-explore`. A DISCOVERY ticket opened before goes on and closes by its own rules
(`.daw/rules/discovery.instructions.md`).

### FREE

**Only when the user asks for it, in as many words.** Never propose it, never route to it because
the request is small, and never offer it as a way out of a refusal you just gave.

- The user says they want to work without the pipeline: "sin ticket", "no me armes workflow",
  "quiero probar algo", "es una prueba".
- What it means: no gates, no artifacts, no validations. Code can be written from the first turn.
- What it does NOT mean: DAW's own files stay sealed, the journal stays append-only, and the state
  is still the state.
- What it costs: nothing about that work is recorded except that it happened without a pipeline —
  no PRD, no spec, no threat model, no test report, no verdict.

Entering is a transition like any other (`CLASSIFY→FREE`), so the history says when it started and
why — and it carries **the user's own words**:

```bash
.daw/scripts/transition.py --to FREE --tier FREE --action 'free: "<the sentence in which they asked for it>"'
```

The gate refuses the arrow without them. That is not bookkeeping: this tier buys the absence of
every guarantee DAW makes, so the one thing that must survive it is the record of who asked. It
cannot tell a faithful quote from an invented one — nothing can — but it turns proposing FREE into
a sentence you had to write down and attribute. Measured live: a model read this very section and
then offered FREE, with "(Recomendado)" beside it, as the way to get past a refusal it had just
been given. Leaving is `FREE→IDLE`. A ticket already in flight cannot become FREE: there is no edge into
it from any working phase, and the tier cannot change outside CLASSIFY — otherwise FREE would be a
way to walk out of the gates a ticket has already been asked for.

### When in doubt
Ask the user: "Is something broken, or is this new? Or are you exploring an idea and want to think
it through before anything is changed?" (that last one is `/daw-explore`, not a type)

---

## Step 2.1: Stop for stateless classifications

If the classification is **QUERY**:
- Answer per the rule defined above.
- **Do NOT continue to Steps 3 through 6.** Those steps only apply to work with a
  state: the four types, and FREE.
- Do not touch `daw/tickets/<ID>/state.json`. Do not change phase. Done.

---

## Step 3: Ticket

### First: is this continuing a split PRD?

This is a ticket split in an index before its record held the parts. A ticket split by part is the
next section's.

Before asking anything, list `docs/daw/prd/`. A file named `prd-{TICKET}{letter}.md` whose ticket has
no closeout in `history` is work that was already defined and never run — and if the user just said
something like *"continue with the PRD"* or *"the next one"*, that is almost certainly what they
mean.

When there is one, **propose it instead of running the intake from scratch**:

```
This looks like FEAT-001b — "[title from its PRD]", the next sub-ticket of FEAT-001.
Its PRD is already written. Continue with it?
```

On confirmation: `ticket` = the sub-ticket ID, `title` from its PRD, `tracker` inherited from the
parent, and **the type is the parent's** — a split does not reclassify the work, it divides it. A
parent opened before the types hands over the type that replaces its tier: FEAT for a FEATURE, BUG
for a FIX or a QUICK-FIX. Then carry on with step 4.

**Before the box, look up its dependencies — the answer is already on file.** The sub-PRD names
the siblings it depends on, and the parent index's status column carries what CLOSEOUT recorded
for each one that closed ("done — PR #N pending review", "merged"). Read that, verify it against
git and the forge (`gh pr view`), and put the result in the box's `Depends on` line. This check
used to live only at branch creation (`branches.instructions.md` § Sub-tickets with dependencies),
three steps after the user had already confirmed — measured live: the classification box proposed
starting a sub-ticket whose dependency sat in an unmerged PR, the user had to interrupt to ask,
and the answer had been written in the index by the previous closeout all along. Where a
dependency is not merged, the box is where the user decides to wait or to branch from the
dependency's branch — not a surprise at step 5.

Two things not to do. Do not invent a fresh `FEAT-NNN` for work that already has a PRD: you end up
with two tickets for one deliverable and the parent index pointing at neither. And do not skip
DEFINE — the PRD gets re-validated there, always, for the reasons that phase gives.

If the user is clearly asking for something else, say what is pending in one line and get on with
what they asked. This is a proposal, not a redirection.

### Or a part of a ticket split by part (`FEAT-009a`)?

A ticket split by part (#156, `define.instructions.md` § Split Protocol) has a row per part in its
record, and each part is a ticket of its own, already born: never run `daw new` for it, in one
repository or in several.

1. `python3 .daw/scripts/family_next.py <TICKET>` says which part is next. When it prints a
   `ticket_worktree.py open` line, two parts are ready in one repository: each takes its own checkout.
2. `python3 .daw/scripts/daw.py notes <TICKET>a` prints the part: its row, its contracts and the text
   of its criteria. Show it with the box.
3. Leave CLASSIFY with `--ticket <TICKET>a`, the box's `--file` and `--owe`, and no `--type`,
   `--title` or `--autonomy`: they come from the parent's record, and another type or autonomy is
   refused. A parent opened before the types gives the type that replaces its tier: FEAT for a
   FEATURE, BUG for a FIX or a QUICK-FIX. A part that is `done` or `dropped` is refused too.
4. Mark it under way: `python3 .daw/scripts/daw.py part <TICKET> a --status active`.

A part waits on what its parent waits on and on **the own merge** of each part it depends on. You are
told when it still waits, and the person decides whether to go on; a run stops there.

### Then, for new work

For one of the four types, or for FREE, the ticket is resolved in
ONE stop — inside the Step 4 box — never in a chain of questions before it. Measured on a live
run: "is there a ticket?", then "do you want me to propose one?", then "shall we use FEAT-001?"
were three separate interruptions before the box asked a fourth, and every answer after the first
was derivable from it.

**You never make up a ticket ID.** A ticket is born in the registry (#106): its ID and its
**ticket record**, `daw/tickets/<ID>.md` on the branch `daw/tickets`, come from `daw new`, which
takes the next number (or the issue it opens, under `tickets.id-source: issue`) and pushes the
record. Leaving CLASSIFY with an ID that has no record is refused, by the helper and by the hook
(`docs/TICKET-RECORDS.md`).

1. Propose the type and a title yourself, in the Step 4 box. The ID is not proposed: it is the
   one `daw new` prints once the user confirms, **or** the ID of an existing record the user
   names (a ticket opened earlier with `daw new`, by them or a teammate).
2. On confirmation, unless the user named an existing record, run
   `python3 .daw/scripts/daw.py new --type <TYPE> --title "<title>"` and take the ID from the
   first line it prints. For an issue that is already open, add `--issue <n>` and leave `--type`
   out: the issue says it, and the command prints the type it took. If it asks for `--type`, the
   issue has none the method knows, and the one you confirmed in the box goes there. If it fails (origin or the forge cannot be reached), say why and stop:
   an ID is never allocated by hand. If it says an issue was opened and its record could not be
   pushed, run the `daw new … --issue <n>` it names, which writes that record without opening
   another issue.
3. A tracker's own ID (e.g. `PROJ-123`) is not a ticket: it goes in `tracker` (`--tracker`) and
   the ticket is still a record's ID. A ticket text they can file in their own tracker is
   `.daw/rules/tracker.instructions.md`'s format — hand it over at CLOSEOUT's tracker update or
   whenever they ask; it is never a second question here. FREE takes no record:
   `daw new` refuses it.

---

## Step 4: Presenting to the User

```
┌─────────────────────────────────────────────────────────┐
│  CLASSIFY — Classification                               │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  Type: [FEAT / BUG / DOC / TASK, or FREE]                │
│  Reason: [one line explaining why]                       │
│  Steps: [each step owed and its rule, as `daw steps`     │
│    printed them, e.g. "sast — code: src/list.py"; for    │
│    the rest, "decided when the Spec or the cause names   │
│    the files"]                                           │
│  Ticket: [new: `daw new` gives the ID / an existing ID]  │
│  Tracker: [PROJ-XXX, or none]                            │
│  Title: [tracker ticket title, or generated]             │
│  Autonomy: [step-by-step, the default, or autopilot —    │
│    shown in the person's language, e.g. "paso a paso",   │
│    "piloto automático"]                                  │
│    Autopilot still asks: a decision nobody wrote down,   │
│    a limit reached, and what leaves the repository,      │
│    such as a merge. A backward edge is announced with    │
│    its reason and taken, not asked.                      │
│  Stack: [reference to AGENTS.md ("Stack" section)]       │
│  Depends on: [sub-tickets only — each dependency and its │
│    verified state, e.g. "FEAT-001a — merged"; omit the   │
│    line when there are none]                             │
│                                                          │
│  Do you confirm this classification? On yes I run        │
│  `daw new`; if this work already has a ticket record,    │
│  answer with its ID and I will use that one.             │
└─────────────────────────────────────────────────────────┘
```

Wait for explicit confirmation **of this specific classification**. Generic phrases like "go ahead",
"next one", "continue" said in the context of ANOTHER ticket do NOT constitute approval of this
classification. The user has to answer THIS table.
> **Under `autonomy: "autopilot"` this arrow does not wait.** The mode was chosen
> in this very phase, one question earlier, so the answer that set it is the
> last one owed here: the table is still SHOWN and the classification still
> lands in the history, what goes away is the pause. Its four sibling phases
> already said this and this one did not — the only exit of the six that read
> as waiting in every mode. Three things stop the run anyway, in either mode: a
> decision nobody wrote down, a corrective loop at its ceiling, and a corrupt
> state. See `.daw/orchestrator.md` § Autonomy.

If the user objects:
1. Briefly explain your reasoning.
2. If they insist → accept the reclassification.

---

## Step 5: Create the Working Branch

Only after the user confirms, **BEFORE updating the state:**

1. Create the branch per `.daw/rules/branches.instructions.md` — including its
   two out-loud questions BEFORE the branch exists: a current branch that is
   not the base gets asked about, and local-only commits on the base
   (`git rev-list --count origin/{base}..{base}` ≠ 0) stop the creation until
   the user pushes them or owns carrying them into the ticket's PR.
   - FEAT → `feat/<ticket>-<short-name>`
   - BUG → `fix/<ticket>-<short-name>`
   - DOC → `docs/`, TASK → `chore/`, with the same rest
2. Confirm to the user: "Branch created: `[name]` from `[base]`"

**Reason:** starting in DEFINE, artifacts are written to disk (PRDs, RCAs). Everything must live on
the ticket's branch, never on `main`.

---

## Step 5b: How much of this runs without being asked

Along with the type, the classification records **`autonomy`**, and the CLASSIFY box shows it so the
user sees what they are agreeing to before anything is written.

**Showing the value is not telling them there is a choice.** A line reading `autonomy: step-by-step`
means nothing to somebody who does not already know the other mode exists — and one run that did
exactly that was following this section to the letter. So when the box goes up, offer both, the
way § *Asking* in the orchestrator says: the default, the alternative, and one sentence on what the
alternative costs. Once, here, before they agree. **Never infer `autopilot` from impatience**, and
never let it be chosen by someone who was not told what it removes.

- **`step-by-step`** — the default, and what DAW has always done: every arrow waits for the user. Use
  this unless the user asked otherwise, in those words or plainly equivalent ones ("no me preguntes
  en cada paso", "corré solo", "piloto automático", "autopilot"). **Never infer it from impatience.**
- **`autopilot`** — the arrows stop waiting. Nothing else changes: the same eight gates, the same
  receipts, refused by the same hook over the same bytes. What goes away is the confirmation on a
  transition whose evidence is already on disk.

**Say what it costs, once, here, before they agree:** in `autopilot` nobody reads the tables. The
receipts still refuse an incomplete PRD, an unvalidated spec, a SAST report that never judged SSRF
or a test run whose numbers do not add up — but *complete* is not *true*, and the person who would
have noticed the difference is the one who just stepped out of the loop.

**Say what `autopilot` still asks, in the same box where it is chosen**, so nobody picks it
believing it asks nothing. In either mode, and not configurable:

- **a decision nobody wrote down** — asking is the only correct move: inventing a requirement to
  clear a check is a worse defect than the one it silences;
- **a limit reached** — a corrective loop at its ceiling parks the ticket, with what was tried in
  the record (and a corrupt state stops it too);
- **what leaves the repository**, such as merging a pull request or closing a tracker ticket.

A backward edge is not on the list: under `autopilot` it is announced with its reason and taken, and
no hook holds it (`state.instructions.md` § Going back). Say so, so nobody picks the mode believing
a step back waits for them.

**Shown in their language, stored in English.** The box, the status line and every sentence about
the mode use the person's language ("paso a paso", "piloto automático" for a Spanish speaker), as
§ Language of the orchestrator says, and they may name it in theirs. What you pass to
`--autonomy` and what the state stores is always the English name, `step-by-step` or `autopilot`.
A ticket opened before these names keeps the value it has until it closes; the helper still takes
the old names and stores the new one, saying so.

**A choice already recorded is the person's.** When the ticket record (`daw/tickets/<ID>.md` on
`daw/tickets`) carries `- Autonomy: step-by-step` or `- Autonomy: autopilot`, the person chose it
with `daw new --autonomy` (#112): show it in the box as their choice and pass it to `--autonomy`,
without asking again. Only a person chooses it, here or with `daw new`: a run (`daw run`) never
does, and refuses a ticket that has not been through CLASSIFY with one.

`autopilot` is a mode of DAW: it is not the autopilot of DiluxOne's GitHub engine, which writes code
in a forge's runners. One decides whether DAW's arrows wait for a person; the other is who writes
the change.

Every transition taken without a human carries `"autonomy": "autopilot"` in its history entry (a
ticket opened before these names keeps its old name there), because six months later the record has
to distinguish a run somebody watched from one that did not have anyone to watch it.

---

## Step 6: Transition

1. Take the edge with the helper (`transition.py`, with `--write`), passing `--type`, `--ticket`, `--title`,
   each `--file` the box was computed from (and each `--owe` the person added)
   and `--branch-name <short-name>` (2–4 kebab-case words, see `.daw/rules/branches.instructions.md`).
   It creates and checks out the branch, then writes `daw/tickets/<ID>/state.json` with:
   - `tier` → the confirmed type (`"FEAT"`, `"BUG"`, `"DOC"` or `"TASK"`), which also writes
     `graph: "2"`, or `"FREE"`
   - `steps` → the files and the steps the box named, which is what the ticket owes until its cause
     or its Spec names more
   - `autonomy` → `"step-by-step"` unless the user asked for the other one (see below)
   - `phase`:
     - For every type → `"DEFINE"`
     - For `FREE` → `"FREE"`
   - `ticket` → the ID `daw new` printed, or the existing record's ID the user named (e.g.
     `"FIX-001"`, `"FEAT-123"`): one with a record on `daw/tickets`, which the
     helper fetches and checks
   - `title` → the tracker ticket's title if there is one, or the generated title
   - `tracker` → the tracker ID, or `null` when there is none
   - Append a `history` entry for the transition CLASSIFY → DEFINE (or → FREE), **stamped
     with `ticket` and `tier`** (see `.daw/rules/state.instructions.md`). This is the first entry
     that can carry a ticket — the one before it left IDLE, where there was none yet.

2. **Build that write with the helper**, do not hand-assemble it:

   ```bash
   .daw/scripts/transition.py --to DEFINE --type <TYPE> --ticket <ID> --file <path> \
       --title "<the ticket's name, one line>" --action "<why this type>"
   ```

   It prints the complete next state and self-validates against the graph first, so an illegal
   transition fails here rather than being refused by the hook afterwards. Paste its output in a
   single write.

   `--title` is not optional here and the FSM refuses this edge without it: the name is decided
   in CLASSIFY and nowhere else, and a state that names no work makes every status line, report
   header and PR title afterwards a reconstruction from context. It used to be left to the write
   — "fill in `title` and `tracker` in that same write" — from a time when the write was
   hand-assembled; once the helper became the way the state lands, that instruction had nowhere
   to land, and a ticket reached DEFINE with `"title": null`. `--tracker` joins it for the same
   reason, and stays optional because plenty of tickets have no tracker.

   For FREE, and only for FREE, the action carries the user's own words:

   ```bash
   .daw/scripts/transition.py --to FREE --tier FREE --ticket <ID> \
       --title "<the ticket's name, one line>" --action 'free: "<what the user actually said>"'
   ```

   You do not get to paraphrase that into existence. FREE is the tier the user has to ask for,
   and quoting them is what the edge costs.
