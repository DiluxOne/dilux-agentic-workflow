# DAW — Internals

How DAW works on the inside. To install and use it, see **[README.md](../README.md)**.

DAW separates **the method** from **the wiring**:

- `daw/` in this repo installs into your project as `.daw/` — the tool-agnostic method (orchestrator,
  rules, scripts). It never changes between tools.
- `adapters/<tool>/` is the wiring — hooks, skills, agents and settings for one specific harness.
  `install.sh` copies the one you pick.

**Plugin mode.** `.claude-plugin/plugin.json` declares the packaging, the
organisation's catalog (DiluxOne/diluxone-plugins-ai) is what makes it
installable at all, listing it from this repository, which is no marketplace of
its own, and
`adapters/claude/plugin-hooks.json` carries the same five hooks resolved from the
plugin root rather than the project.

Every hook resolves the method through `daw_method` in `adapters/claude/hooks/lib/guard.sh`:
**the repo's `.daw/` first, the plugin second.** That sentence used to be here
and was false — two of the five hooks did it, the other three looked only in the
repo, and `session-start.sh` was one of them. Installed as a plugin, DAW loaded
its skills and its agents and enforced nothing, which is the failure
`scripts/acceptance.md` opens by naming. It read as working because the drop-in
path, which is what anyone tested, never exercised the other branch.

Two consequences of the method being outside the repo:

- **The session-start hook is not defence in depth any more, it is the only
  channel.** There is no context file to write an `@.daw/orchestrator.md` import
  into, so its stdout is the one thing that puts the orchestrator in front of the
  model. It passes `--method` for that reason: a nudge naming a relative `.daw/`
  points at a file that is not there.
- **Nothing is written until a pipeline exists.** A plugin at user scope loads in
  every repository you open, including one cloned to read for five minutes.
  `session-boot.py` writes the gitignore block only when the repo is a drop-in
  or already has a ticket's state (see [Pipeline state](#pipeline-state)).
  Otherwise it reports and writes nothing.

`/daw-eject` copies the method into the repo when you want to edit it, after
which the repo's copy is the one that runs — see the skill for the trade.

## Activation flow (drop-in, Claude adapter)

```
1. bash install.sh <repo> --target claude   ← copies daw/ → .daw/, adapters/claude/ → .claude/,
                                              wires the hooks, adds the import to CLAUDE.md
2. Open Claude Code in the repo             ← CLAUDE.md imports @AGENTS.md and @.daw/orchestrator.md
3. The orchestrator enters the context      ← no approval gate (it is an internal import)
4. The state machine boots                  ← resolves the state, applies the phase router,  
                                              emits the status line (IDLE if there is no state)
```

`--target` also accepts `codex`, `copilot`, `cursor`, `gemini`, `opencode`, several separated by
commas, or `all`. Omit it and the installer asks.

The installer is idempotent and records what it wrote in `.daw-installed.json`. That record is what
lets it tell its own older copy of a file (→ upgrade it on the next run) from a file you have made
yours (→ leave it alone and report it). Without it, every difference read as "the user's", and a DAW
update quietly left the repo running a mix of two versions.

## The orchestrator

`.daw/orchestrator.md` is a strict state machine. Its boot sequence (silent, every turn):

1. Read the state the resolver names (below). If there is none → `phase: IDLE`.
2. Load `.daw/rules/state.instructions.md` (the state schema).
3. Find the "Router: Phase `{phase}`" section and load **only** the files listed there.

Every file reference uses repo-relative paths (`.daw/...`), which the model resolves with the Read
tool from the project root.

## Pipeline state

A ticket's state lives on its own branch, in `daw/tickets/<ID>/state.json`, committed by
`transition.py` at each transition with `🔧 chore(daw): <from> → <to> (<ID>)` (signed as the
repository's git config says) until the pull request opens for review. Before the ticket has an ID,
CLASSIFY keeps it in `.daw-sessions/classify.json`, local and ignored. A checkout with neither is
IDLE: there is no state file. `daw/scripts/daw_state.py` is the one resolver every hook, script and
adapter asks; tickets opened before #102 keep the legacy file until they close
([`LEGACY-STATE.md`](LEGACY-STATE.md)). `.daw/scripts/session-boot.py` keeps the runtime files out
of git, and never ignores `daw/tickets/`. Schema in `.daw/rules/state.instructions.md`. Transitions are **append-only**
over `history` and atomic (phase + gate + history entry in a single write by the helper).

The `.daw/scripts/transition.py` helper builds the next state's JSON for a transition and
self-validates it with the same `validate()` the hook uses. With `--write` it is the only writer of a
ticket's state: it writes the file atomically and commits the ticket's folder; without `--write` it
only prints a preview. The pre hook refuses any `Write`, `Edit` or shell write inside
`daw/tickets/`. Only a legacy ticket is still written by the model, copying the helper's output
into a `Write` of the legacy file ([`LEGACY-STATE.md`](LEGACY-STATE.md)).

The ticket's proof lives in the same folder and rides along in DAW's commits (#103), so a fresh
clone of the branch judges every gate on the files the first machine wrote: `receipts/` (one file
per receipt, written by `daw_receipt.write` with an `at:` line), `journal.jsonl` (the ticket's
records, append-only; the hooks refuse a journal that no longer starts with the copy committed at
`HEAD`), `history.md` (rendered from the journal at every transition, one line per transition and one
per step added halfway; the
hooks refuse any difference), `evidence/` (the context check on the edge out of CLASSIFY, the impact
verdict and its receipt on CLASSIFY → DEFINE, and `review-block-<N>.md` on the `--block` update that
finishes block N, and the impact scan on PLAN → CODE or on the claim of a `spec` that edge passed, copied byte for byte from `.daw-work/` by the move whose gate reads them; the
gates read the copy where `.daw-work/` has no draft, and a go-back proposal, whose gate reads only
this session's proposal and seal, is not copied) and `config.json` (the config recorded on
leaving CLASSIFY). `daw_state` resolves every one of those paths (`proof_location`,
`receipts_dir`, `ticket_journal_path`, `evidence_dir`, `history_path`, `config_path`). The root
`.daw-journal.jsonl` keeps the records with no ticket yet and one local mirror line per ticket
transition, which is how this machine still notices a folder deleted whole. `.daw-sessions/` keeps
what only means something in this session: the lock, the turn counter, the last activity, the
CLASSIFY file and the pending commit, merge and go-back proposals. Legacy tickets keep every path
they started with.

A ticket's ID comes from `daw new` (`daw/scripts/daw_tickets.py`), which pushes its ticket record,
`daw/tickets/<ID>.md`, to the registry branch `daw/tickets`, never merged and never forced; the
edge out of CLASSIFY is refused for an ID with no record. The record, the branch and its protection
are in [`TICKET-RECORDS.md`](TICKET-RECORDS.md).

A split by part (#156) is written by `daw/scripts/daw_split.py`: the plan, its checks, the box and the
PRD's copy. The record is still `daw_tickets.py`'s alone, which never imports it: `_check_split` holds
what such a record promises on every read and write, and `part_in` is the one place an ID such as
`FEAT-009a` is resolved (`part_of` reads the record for it). Every reader that works a part as a ticket
asks one of the two, and none reads a letter off an ID by itself. What corrects a split, `drop` and
`correct` (`daw contract`), is in `daw_split.py` too, each rule inside the change `_rewrite` applies, so
it is asked again on the tip the write lands on. The parent's hold is `split_parent_held` in
`validate-transition.py`, an edge gate the hook and `transition.py` both call, and `daw run` asks its
`split_parent_reason`.

A split ticket's PRD with its parts together (#157) is `daw/scripts/daw_whole.py`'s: what is looked at, in
which order, and what each test answers (`result_of`). `standing` is the one answer to what keeps the parent
open, and it is pure: whoever asks it prints each `text` as it is and judges no kind by its name, so a new
kind needs no change in its callers. It compares a row with the merges it is given alone, so `old` is said
only by who asked the forge (`asked`). `unchecked` is the one answer to whether a ticket is merged and not
checked yet, and its words: `split_parent_reason`, `daw run` and `family_next.py` print it, and
`family_next.decide` takes the yes or no of it as `closed`. `Closed` is written in two places, `_write` and
`close_recorded`, each inside the change `_rewrite` applies, so `standing` is asked of the tip the write
lands on. What could not be asked raises `NoVerdict`, and nothing is written
then; silence is never read as met. What is not met goes to one more part, and `reopen` says which, or that
it stopped; it is pure too, and is asked inside the change `_rewrite` applies, on the tip the write lands on.
The park of a stopped ticket comes after the write and is never a reason to undo it: `daw_park.park_apart`
parks from a worktree of the ticket's branch that `daw_lease.apart` gives, so this checkout does not move.
`Flow`, `## Whole`, `Opened by the check`, `Stopped` and `Closed` are the record's, so `daw_tickets.py` reads,
writes and checks them (`_check_flow`, `_check_whole`, `_check_opened`), and every other writer keeps them.
The test of the whole flow is one more thing to ask beside the criteria, and never a kind of its own:
`_asked_of` lists both with the repository that answers each, and `standing`, `_write` and who calls them
take it from there, by the name `flow` in the place of a criterion. Which part carries it is the plan's
(`faults`), a drop's (`_handed_on`) and `reopen`'s to say, each pure and inside its own write. `forge.merges_of` lists the
merges, over the page reader it shares with `merged_pr_for`, and `daw_tests.looked_up` is the one look for a
test that is missing or skipped, for a criterion here and for a contract in `V8-contracts`. A summary of a
runner is read only to doubt an exit 0: one more runner is one more bounded pattern in `_nothing_passed`.

Whether a ticket is too big for one (#156) is `daw_split.py`'s to say: `limits` reads the two keys of the
config the ticket recorded, offline, and `over` says which are passed. The validator (`W-PRD-06`), the box
of `daw split`, `keep` and the gate `scope_undecided` in `validate-transition.py`, which the hook and
`transition.py` both call, ask them and add no number. `daw_change.scope_of` is the one reader of the
`Modules` and `Kept whole` lines of a proposal, and `kept_by_person` holds the second to its journal
record.

Whose repository the clone beside this one is, is `daw/scripts/daw_family.py`'s to say, and nobody
else's (#293): a script that reads one asks `clone_of(root, slug)`, or `checked(path, slug)` when it is
told where its clones are, before its first fetch, read or push, and turns `Refused` into its own
refusal. Comparing a URL with a slug is `forge.names`. A test that needs such a clone makes it with
`tests/family_kit.py`, whose `origin` is written as GitHub's and reached with no network.

Whether a ticket waits on another is `daw/scripts/daw_blockers.py`'s to say, and nobody else's (#154):
`transition.py`, `daw run` and `daw list` call `blocked` and add no rule. The record's field is read
and written in `daw_tickets.py`, the forge is asked in `forge.py`, and what counts as a forward edge
is `forward_edges` in `validate-transition.py`, shared with the refusal of a parked ticket.

## Hooks

Wired in `.claude/settings.json` with `${CLAUDE_PROJECT_DIR}/.claude/hooks/...` paths.

| Hook | Event | Description |
|---|---|---|
| `session-start.sh` | `SessionStart` | Nudges the model to run the boot sequence. Defense in depth over the `CLAUDE.md` import. |
| `enforce.sh` | `PreToolUse` (Edit/Write/NotebookEdit) | Housekeeping via `session-boot.py --quiet`: materializes the state, keeps `.gitignore` current, refreshes this session's marker. |
| `validate-state-transition.sh` | `PreToolUse` (Edit/Write/NotebookEdit) | Validates that every write to the state is a legal FSM transition (per-tier graph + gates + append-only). `exit 2` blocks. |
| `validate-state-postwrite.sh` | `PostToolUse` (Bash/Edit/Write/NotebookEdit) | Safety net: revalidates the state ON DISK after any tool (including Bash/jq, which PreToolUse cannot see). |
| `pre-compact.sh` | `PreCompact` | Reminds the model to re-run the boot sequence after compaction. |

### One nudge, six event names

Compaction throws away the middle of the conversation, and what it throws away is
what the boot sequence read: the phase router and the state. The model keeps
answering from a summary of the pipeline rather than the pipeline, which is the
one thing the orchestrator forbids inferring. Every one of the six tools compacts
and every one of them calls it something else:

| Tool | Event | Channel |
|---|---|---|
| Claude Code | `PreCompact` | stdout (the runtime rejects a JSON verdict here) |
| Codex CLI | `PreCompact` | `hookSpecificOutput.additionalContext` |
| Cursor | `preCompact` | `additional_context` |
| Gemini CLI | `PreCompress` | `hookSpecificOutput.additionalContext` |
| Copilot CLI | `preCompact` | `additionalContext` |
| OpenCode | `session.compacted` | the next user message's prefix — its plugin's stdout reaches the terminal, not the model |

The reminder itself is the method's, so it lives once in `session-boot.py
--compact`; the adapter supplies `--event` and `--format` and nothing else. All
six events are **advisory** — none of them can block, Claude's included — so this
is a nudge, not a gate, and it is documented as one.

### One gate, six dialects

Every adapter — Claude Code, Codex CLI, Copilot CLI, Cursor, Gemini CLI, OpenCode — calls the same
entry point, `.daw/scripts/hook-gate.py`. It parses that tool's event shape, asks
`validate-transition.py` the one question worth asking, and answers in that tool's refusal dialect
(exit 2 everywhere; a JSON verdict as well, where the harness reads one).

The ceiling of a QUICK-FIX opened before the types — sensitive paths, and ten added lines over the branch's base — is decided
there too, in `quickfix_scope_denied`. It was a Claude-only hook once, which meant the tier's budget
held for one tool and for nobody else: the same ticket was refused or waved through depending on
which agent was open. The tier is a field in the state and the limit is a line in the rules, so it
is the method's decision, and an adapter that decides it is a second copy of the method.

An adapter that carries its own copy of that glue can get it wrong in a way nothing notices: it
consumed the event before the validator could read it, so the validator saw an empty envelope,
exited 0, and every illegal write went through. Both tools looked installed and enforced nothing.
Hence the rule: **an adapter contains no logic, only the two facts that are true of its tool** —
where the repo root comes from, and how that harness spells "no".

### Shared guard (`hooks/lib/guard.sh`)

`daw_guard`: exits 0 (silently) if `CLAUDE_PROJECT_DIR` is unset or the directory is not a git repo.
There is no master switch: in drop-in mode DAW is active by virtue of its hooks being wired in
`settings.json`.

### The step into CLOSEOUT (`.daw/scripts/daw_specs.py`)

A ticket classified with `specs: "daw"` has its OpenSpec change applied by DAW (#207). On the edge
into CLOSEOUT, after every gate passed and before the state is written, `transition.py --write` calls
`run_step`: it reads the descriptions the change touches at the merge base with the default branch,
applies the change in the order RENAMED, REMOVED, MODIFIED, ADDED, each requirement matched by its
name with the ticket's number left out, writes `openspec/specs/`, moves the change to
`openspec/changes/archive/<date>-<name>/`, writes `receipts/specs-applied.json`, witnessed in the
journal by its sha256, and stages exactly those paths. DAW's own commit still takes only the ticket's
folder: the agent's CLOSEOUT commit carries the rest, and the `commit` gate refuses while anything of
`openspec/` is left out.

Every check comes before the first write, and a description that holds neither the base's text nor
the applied one is somebody's edit: the edge is refused, naming the file. Nothing records progress.
Each action is skipped when its result is there, so a run after a killed one ends with the same tree.
What a transition that does not land did (a refused commit, a rejected push) is undone, and
`CLOSEOUT → VERIFY` takes the step back (`revert_step`): the descriptions are read where the branch
rests today, so what the default branch brought since stays.

**When the branch takes the default branch** (#208), `daw specs apply` (`apply_again`) writes the
descriptions again: read at the new merge base, or at the commit an open merge brings, with the
change applied when the step already ran. It stages what it wrote, git's conflict on those files
included, renews the receipt until the `pr` gate is claimed, and commits nothing. It holds the lock a
transition holds. Two things decide what it writes over:

- `base_descriptions` is what the ticket's change rests on: the text at the base, with the changes of
  the tickets under this one (archived on the branch, not at the base) applied in the order of their
  witnessed receipts. A receipt of one of those that cannot be used stops it, naming its ticket. For
  a base older than today's, only what the branch had when it wrote its own receipt counts.
- The approval. The edge `DEFINE → PLAN` writes `{"record": "specs-approved", …}` in the ticket's
  journal, with HEAD, the digest of the change (`change_defined`, so the TEST lines PLAN adds later
  leave it standing) and the sha256 of each requirement the change touches. `compute` compares these
  with the new base by name, numbers left out. One that changed, or a name that both tickets added,
  is a `SpecsConflict`: it stops the command and the edge into CLOSEOUT, with both versions and
  nothing written. A ticket approved before this has no line: the commit its define receipt came
  with is read instead, and with neither the change is applied and stderr says so.

Git's text merge decides neither: it conflicts on two requirements added side by side, and joins two
edits of one requirement when their lines are apart.

Each scenario the change adds or modifies names its test, `- **TEST** <file>::<name>`, a line PLAN
writes (`F-SPEC-OS-03`, #210). `missing_tests` looks it up among the checks, before any write, and the
edge is refused naming the scenario and the test when the file is not there or does not hold the name:
the same question `daw test red` asks (`daw_tests.holds_test`), and nothing is run. A path that is not
well formed, goes through a symlink or is no regular file is missing, and is never opened.
Requirements the ticket does not touch are not asked, and neither is a ticket whose `spec` receipts
carry no `tests:` line, which was approved before (`daw_receipt.approved_before_tests`). A FIX with a
change is always asked: such a receipt is of its fix-plan before it had one.

`daw_change.test_lines` is the one reader of the line. DEFINE's receipt hashes `change_defined`, the
change without the well-formed ones, so PLAN adds them under a standing approval; the Spec's receipt
and `specs-applied.json` hash every byte. What DEFINE approved is read from the ticket's journal
(`define_approved`), never from the receipts on disk: validating again from PLAN writes one more.

**A FIX or a QUICK-FIX** says what it does to what is described (#211), and `described` is the one
answer: the reason of the line `**Described behaviour:** unchanged — <why>` in its approved document (the
RCA, or the brief; `daw_change.unchanged_reason` reads it), or, for a FIX, its change. Both or neither is
refused by F-PRD-14 in DEFINE and again by the step.

- With the line, `run_step` writes no description, archives nothing and stages nothing. The receipt has
  `change`, `change_sha256` and `archived` null, `specs` empty and the reason in `unchanged`;
  `transition.py` prints it in its box. `receipt_problem` takes such a receipt only for one of these
  two tiers, with no change, whose document gives that reason. Going back removes it.
- With a change, the RCA stays the approved document. `validate_prd.py` on the RCA judges the change
  too, and its receipt hashes both (`daw_receipt.fix_defined`, which the define gate hashes as well), so
  there is one approval. On the change's folder it exits 3 and names the RCA.
- `_not_by_hand` runs first, for both: every `spec.md` under `openspec/specs/` that differs from the
  merge base, on disk or in the index, new ones too, has to hold what the tickets under this one left
  there. What the ticket's own change touches keeps the check above. It compares content, so a shell or
  a commit passes it no more than a tool does. A FEATURE is not asked: that would refuse tickets under
  way. A FEATURE's, and one edited after the edge into CLOSEOUT, are for `V7-specs` to name.

`try_change` is F-PRD-13: in DEFINE, the change applied in memory over what the branch rests on, read
as `apply_again` reads it there, and the scenarios a MODIFIED requirement drops (W-PRD-07).

**What the pull request is asked** (#209) is `verify_findings`, the rule `V7-specs` of `daw verify`. It
writes nothing and trusts no text on disk: the receipt is recomputed at its own base, the descriptions
at today's merge base, and `openspec/specs/` is read only to be compared. Two things are worth knowing
before changing it:

- The receipt has one digest for the whole change. Which archived file was edited is found among the last
  50 commits that touch the change: the newest whose files seal to that digest is compared with the
  checkout. `_files_at` reads a commit's files in the order `daw_receipt.change_files` walks them on disk.
- After a rebase with the pull request open, the receipt keeps its old base and the commit that wrote it
  sits over tickets that landed later. The recompute is then asked again without the changes today's base
  has archived: first those whose receipt is younger than the ticket's, then all of them.

It also asks for the tests that are described (#212, `_removed_tests`): `missing_tests` over every
description as it should be, so a line taken out by hand still counts, and with the ticket's own change
in it before CLOSEOUT too, so the test of a requirement it removes may go in CODE. A missing test fails
when it is there at today's merge base (`daw_tests.names_test` over git's blob), or when a change applied
on this branch brought its line: the ticket's own once the step ran, or one under it, unless that Spec
was approved before #210. One the merge base had lost already is not this branch's. The step into
CLOSEOUT asks what the ticket writes, once; this asks what is described, on each pull request.

`tests/test_specs_flow.py` walks all of this in order: two FEATUREs on one description, their merges with
git's conflict between them, and a FIX, from CLASSIFY to `daw verify` on the default branch, with a
stand-in for every program that could reach the network or a model.

A change keeps one name for life, its open path `openspec/changes/<name>`:
`daw_change.change_folder` says where its files are, and `daw_receipt.change_files` hashes them under
the open path wherever that is, so archiving drops no approval.

### FSM validator (`.daw/scripts/validate-transition.py`)

Two modes over the same graph and the same `validate()`:

- `--mode pre` (PreToolUse): reconstructs the text the tool is about to write and validates
  disk→new **before** the write lands.
- `--mode post` (PostToolUse): revalidates the state's current run on disk as a complete chain from
  IDLE — tool-agnostic and path-agnostic, covering the Bash bypass. It checks the **path** for the
  whole run and the **gates on the last edge only**: all it has is a snapshot, and gates
  legitimately disappear along the way (the corrective loop `VERIFY → CODE` clears `tests` and
  `sast` on purpose). Replaying an earlier edge against today's gates would not re-check history, it
  would invent a verdict, and reject the pipeline's own recovery path as illegal.

`exit 0` allows, `exit 2` blocks with the reason on stderr.

### Gate evidence

`validate()` asks whether a gate is **claimed**, which is a question about the state and nothing
else — that is what keeps it a pure function the suite can drive with synthetic runs. Whether
anything outside the model **backs** the claim is a different question, it needs the repository, and
it lives in `GATE_EVIDENCE` next to `decide_pre`/`decide_post`.

All eight have an entry. Six want a receipt naming their artifact's current bytes — `define`,
`spec`, `threat`, `sast`, `tests`, `verify` — `commit` asks git whether tracked changes are still in
the working tree (and, for a ticket with `specs: "daw"`, anything of `openspec/`, new files included), and `pr` asks the forge through `daw/scripts/forge.py` (`gh` or `az`). Each runs on the write that makes the claim —
not on every later write, or editing a PRD two phases on would brick the session — and on both
paths: pre-write for the write tools, and in post mode for the edge the journal has not recorded
yet, which is how a `jq`/`sed` write is caught.

`transition.py` calls the same function rather than carrying its own copy. It used to hold the only
one, which is precisely how the hook came to allow what the helper refused.

Every gate has an entry now: six resolve a receipt, `commit` asks git, `pr` asks the forge. What
each receipt is *of* — the document, never the work it describes — is
[decision 16](RATIONALE.md#16-a-gate-is-an-attestation-and-they-are-not-all-the-same-strength),
and it is the part a reader will overreach on.

## One write, one transition

The pre-write mode caps a single write at **one** appended history entry. Without the cap, one
`Write` could append the whole pipeline — IDLE through CLOSEOUT, every gate asserted at the end — and
pass: no gate is missing, and the sequencing that is the entire point of a state machine evaporates.

## Agents

| Agent | Role |
|---|---|
| `daw-implementer` | Implements ONE block of the spec in an isolated context (CODE phase) |
| `daw-impact-scanner` | Runs the 6 impact checks over the codebase, the sixth on the Spec's facts, and writes `.daw-work/impact-scan-<ticket>.md` (PLAN phase) |
| `daw-arch-auditor` | Architecture auditor (PLAN and CODE phases) |
| `daw-sec-auditor` | Security auditor (CODE and VERIFY phases) |
| `daw-module-verifier` | Module verifier (VERIFY phase) |

They are spawned with the `Agent` tool (`subagent_type="<name>"`) and never read as files. They live
in `.claude/agents/`.

The division of labor is deliberate: `daw-implementer` writes; the other four never do. Reviewing is
worth something only when the reviewer is not the author.

With `parallel.blocks` above 1 the same three roles of CODE run headless, one run each, over several
blocks at once (#118). `daw/scripts/block_graph.py` is the one reader of the spec's `Depends on:`
lines, for `validate_spec.py` (F-SPEC-11, 17, 18, 19) and for the scheduler, so what was approved is
what runs; it is text in, answers out. `daw/scripts/daw_blocks.py` is the loop, and holds no rule of its
own: `headless.py` starts the runs, `daw_models.py` says on what, `daw_park.py` counts and parks,
`daw_tests.py` runs the tests, `transition.py` moves the marker. Its threads only wait on processes; the
main loop alone writes the journal, the state, the ticket's branch and git's list of worktrees. What it
does, seen from outside, is in [HEADLESS.md](HEADLESS.md#several-blocks-at-once-parallelblocks).

`daw/scripts/daw_levels.py` is the one reader of a project's test levels (#250, #251): `settings` reads
`tests.levels`, and `tests_of` reads the mark a test carries in a spec or a fix-plan, `(unit)`,
`(integration)` or `(e2e)` right after its name. `outside` says which tests are not where their
level's are, for F-SPEC-27 in `validate_spec.py` and for F-VER-09, so PLAN and VERIFY cannot disagree.
Whoever needs a test's level takes it from there, and matches a path with
`daw_tests.is_test_file`, the one glob matcher. It runs nothing: `daw_tests.groups` says with which
settings each test of a block runs, for `daw test` and `daw blocks`, `run` is the one place that starts a test
command, and `verify_findings` reads in the receipts what ran (#253). A rule of the levels you add
needs a fault named `#<issue> <rule>: …` that a test catches: `tests/test_levels_flow.py` asks it of every
rule of the catalog whose row names `tests.levels`.

## Rules

Per-phase instructions in `.daw/rules/`. The orchestrator loads them dynamically based on the
current phase.

**The transition graph has versions, and a ticket keeps its own** (#259). `transition-graph.json` is
version 1: the tiers' paths, never edited again, and a test holds its digest. `transition-graph-2.json`
is version 2: the types FEAT, BUG, DOC and TASK, each with FEATURE's path. The state's `graph` names
the version from the edge out of CLASSIFY until the ticket closes, and absent is version 1, so a
ticket opened before keeps its path with its files unedited. `graph_for` in `validate-transition.py`
is the one function that loads it, for the hooks, `transition.py`, `daw verify` and `daw report`: a
version whose file is missing is refused by name, never replaced. A change to what a path asks for is
a new version, in a file of its own. Before you revert or downgrade past #259, close the tickets
opened with a type, or abandon them: an older method refuses their type, their `graph` and their
record.

**No new ticket is opened with a tier of version 1** (#261). Two tables say so and what replaces
each: `RETIRED` in `daw_tickets.py`, for `daw new` and `daw explore`, and `RETIRED_TIERS` in
`validate-transition.py`, for the edge out of CLASSIFY however it is written. An edge the journal has
is not asked again, so a ticket open before the update goes on. A test that needs one opens it with
`tests/legacy_tiers.py`, which empties both tables in a copy of the method: keep each a single
assignment under its name. `FORGE_TYPES`, beside `RETIRED`, is what an issue's type on the forge
means for `daw new --issue`.

**`daw_receipt.rules_tier` says whose rules judge a type**: FIX's for a BUG, FEATURE's for the other
three. Ask it wherever a tier selects behaviour, never `== "FIX"`; the receipt, and a message that
prints a command, keep the real type.

## Language

The method's files are written in English, but they are **prompts**, not documentation. The
`AGENTS.template.md` that installs into the project carries the directive that the agent answers —
and writes every artifact — in the language the user writes in. A project can pin a fixed working
language in its own `AGENTS.md`, and that wins.

This means translating `daw/` is not required to work in another language. Do not hardcode a
language into the rules.

## How to add a new tier

A tier is **declarative**: the FSM validator indexes by tier generically (`_effective_edges` merges
`common` + `tiers[<tier>]`), so you do not touch its `.py`. Adding a tier means editing:

1. The newest `rules/transition-graph-<n>.json`: an entry under `tiers` with its edges and gates,
   and `RULES_TIER` in `daw_receipt.py`, `PREFIX` in `daw_state.py` and in `daw_tickets.py`, and the
   two schemas, which name it. Never `transition-graph.json`, which is the path of tickets already open.
2. `rules/classify.instructions.md` — the detection heuristic and the tier→phase mapping.
3. `daw/orchestrator.md` — emoji + status-line example + router section.
4. `rules/validation-rules.instructions.md` — the rules' conditionality for that tier.
5. The skill producing the DEFINE artifact (`skills/daw-create-prd`), if it uses an artifact other
   than the PRD.

**Three ways to reach IDLE.** A **closeout** finishes the work and hands it over and owes the edge's gates —
`CLOSEOUT → IDLE` requires `commit` and `pr`, so a ticket cannot be marked done without them.
**Abandoning** and **pausing** owe nothing, because the work is not going to ship, but they must be
declared: the history entry's `action` starts with `abandon` or `pause` (matched on the first word —
an unanchored prefix once made "abandonware cleanup" a valid exit).

Walking away is allowed from anywhere except the phases the graph lists under `no_walkaway`, which
today is `CLOSEOUT`: at that point nothing is left to decide, only steps to finish. Without that
rule the word `abandon` is a skeleton key — relabel the exit and ship with no commit and no PR.

Since closing resets `tier` and `gates`, the validator evaluates those edges against the state as it
was *before* the reset. That fallback is narrow on purpose — it applies only when the destination is
IDLE, so a gate cleared by a corrective loop can never count as still met. The reset itself is
**enforced**: reaching IDLE with a non-null `tier` or a non-empty `gates` is refused, because
otherwise the next ticket inherits gates this one paid for and can walk the whole pipeline having
earned nothing.

**`extends`.** A tier whose pipeline has the same shape as another declares
`"FIX": {"extends": "FEATURE"}` instead of repeating its edges. `_effective_edges` resolves the
chain (with a cycle guard) and a tier's own edges override what it inherits.

---

## The steps a change owes

`daw steps` (#258) says which steps a change owes by its type and its paths, and a ticket opened with
a type passes the gates of the steps it does not owe (#260). The tiers above are untouched.

- **The rule** is `owed(type, files, rules, facts, added)` in `daw/scripts/daw_steps.py`, and it is
  pure: no clock, file, network or model. What a type owes is its table `OF_TYPE`, what a kind of
  path owes is `OF_KIND`, and the order of the steps is `STEPS`.
- **The kinds of a path** are data, `daw/rules/path-rules.json`, strictest first. The matcher is
  `daw_tests._glob_re`, on lower case. The added globs (`steps.paths`) reach `owed` apart from the
  built-in ones, because a document for people is sensitive only by an added rule.
- **What the disk and the settings say** reaches it as `facts` (`facts_of`): a link or a folder, the
  limit of a BUG's files, the globs of the tests.
- **A ticket's** are `of_ticket(root, state, commits=False)`: it gathers the files of the box, of the RCA's `## Files`
  (`named_by`, its one reader) and of the Spec (`validate_spec._changed_files`), and the rules of the
  config the ticket recorded. A doubt owes every step. Nothing stores the answer: the state's `steps`
  holds only what the box named, and is guarded as `graph` is (`_check_steps`).
- **What really changed** is `changed(root, commits=False)` (#284), `{path: tracked}` against
  `daw_coverage.merge_base`; `commits=True` is `daw verify`'s, and reads HEAD's commits alone.
  `of_ticket` asks it once the history has an entry into CODE, and adds only the steps the named files
  do not owe. What DAW writes by itself is left out as narrowly as it can be told (`_daws_own`,
  `_only_daws_lines`): a file DAW starts to write in the repository goes there, or the hook right after
  `transition.py` computes another `passed`. Git not answering is `ask.CouldNotAsk`: every step is owed,
  and `daw verify` has no verdict.
- **A gate belongs to steps** by the table `OF_GATE`, and `passed` writes what an edge passes. The two
  halves are in `validate-transition.py`: `_check_passed`, inside `validate()`, says where `passed`
  may be and its shape; `passed_refusal`, which both hooks and `transition.py` ask before the
  evidence, computes it again. `daw verify` asks `standing_refusal` and `standing_unearned` of the
  edges the ticket stands on. An edge that asked for more than is owed now is not refused. The block
  marker asks `added_refusal`, in both hooks and in `transition.py --block`; the post hook only when the
  marker is not the last one the journal recorded, so no other tool call starts git for it.
- **A step that comes up halfway** (#285) is stopped by `sensitive_write_denied`, the last question
  `decide_pre` asks of a path: only for `threat`, only while an edge the ticket stands on passed it and
  nobody earned it (`_unearned`), and with no git until the write is about to be stopped. It asks
  `daw_steps.of_path`, what that path alone owes, and never `of_ticket`, which starts git several times.
  `record_added` writes the `step-added` line of the journal, one for a path, before the verdict, and
  renders `history.md`; `of_ticket` reads it back (`recorded`). `claim_refusal` and the exception in
  `_check_gate_owner` are the two halves of the late claim, as `passed` has two. What is earned is a
  claim event after the edge and the gate in the state (`_earned_since`).
- **A changed screen with no e2e test** (#286) is `daw_levels.screen_missing(root, state, commits=False)`,
  one line that says why, or None. What a screen is comes from `tests.levels.e2e.asks` alone: DAW has no
  list of its own. `passed_refusal` asks it last, of the edge VERIFY → CLOSEOUT, so the three callers of
  that function need nothing more, and `daw verify` asks it with `commits=True` (`V9-screen`). What really
  changed is `changed`'s, what a file defines and skips is `daw_test_names`', and `_no_test` says why one
  does not count. With the level not set up it answers before it starts git.
- **The three parts together** are walked by `tests/test_steps_flow.py`, with the real scripts.
- **A new rule** comes with its test in `tests/test_steps_paths.py` and its fault in
  `scripts/mutate.py`. One about what changed goes in `RULES` of `tests/test_steps_faults.py`, with
  its fault `#<issue> <rule>: <what breaks>`. A pattern added to `QUICKFIX_SENSITIVE` needs a `sensitive` glob too: a test
  holds the built-in rules to at least what the short lane stops.

## How this repo is kept honest

DAW is mostly prompts, and prompts do not crash. A rule that cites a gate which
no longer exists, a router that contradicts the phase it routes, an adapter
written against an envelope its tool does not send — none of these throw. The
model simply reads the wrong instruction and does the wrong thing, and every
test stays green because there is nothing to execute.

That is not a reason to test less. It is a reason to be specific about what each
layer can catch, because each of these was added the day something got through.

### 1. `scripts/verify_install.sh` — behaviour, through the real entry points

Installs DAW into throwaway repos and drives **the hooks each tool actually
runs**, with that tool's own envelope shape. The distinction is the whole point:
for a long time this suite called the validator as a Python library, so it was
green while two adapters consumed the event before the validator could read it
and enforced nothing at all.

The rules it works by:

- **A missing dependency is a failure, not a skip.** A skip prints as a green ✓
  and lowers the total, and nobody can eyeball a total they never memorised.
  In CI, `make pre-pr` and `verify.yml` first install what is missing from the one list in
  `scripts/suite_tools.sh`, whose fixed versions a person moves there; on your machine nothing is
  installed, and the verdict names each check that failed or did not run right before its counts.
- **The total is declared** (in `scripts/totals.d/`, see
  [Declaring a check or a mutation](#declaring-a-check-or-a-mutation)), and the
  last check settles the account. Several environment conditions can otherwise
  delete checks in silence.
- **Counts of the payload are pinned too.** Counting the source and comparing it
  to itself can never notice a deleted skill.
- **Drive the entry point, not the library.** If production calls it, the test
  calls it the same way, with the same arguments.

### 2. `scripts/lint_method.py` — the prose against the data

The graph, the rule catalog and the filesystem are the three places that hold
truth. This fails on any claim the prose makes that they do not support: a
`gates.X` no edge requires, a rule ID that is not in the catalog, a skill or
agent that does not exist, an artifact path outside `docs/daw/`, a stated count
that does not match what is on disk.

It is cheap and it covers a class nothing else can. A renamed gate outlives its
rename in prose, and a deleted control outlives its deletion, because neither
breaks anything loudly enough for a test to hear.

### 3. `scripts/mutate.py` — the meter

**Break the code on purpose, one fault at a time, and check that something goes
red.** A suite that always passes and a suite that cannot fail look identical
from outside; this is the only way to tell them apart.

Every mutation in the list is a defect that actually shipped, or one of its
family. The output is a number, and that number is the project's real coverage:

    python3 scripts/mutate.py

A first run of this meter lands far below 100%, and every survivor is a check
that does not exist yet. That is the point of running it: the number is the only
honest answer to "are we covered", and it is usually worse than it feels.

Three traps worth knowing about, because each produced a figure that was wrong in
the flattering direction:

- **A stale declared total makes everything look caught.** If the totals in
  `scripts/totals.d/` are out of date, every run fails on that check alone, so
  every mutation reads as killed. Declare the change before trusting a score.
- **A mutation can be refused for the wrong reason.** Replacing `realpath` with
  `abspath` survived because the test path was rejected by the source guard
  before path resolution mattered at all. A check has to fail for ONE reason,
  and the fixture has to be built so that reason is the only one available.
- **A test that asks the whole list goes red for every fault.** A fault replaces its
  own anchor, so `--check-anchors` is red in every mutated copy, and four tests that
  ran it there caught every fault of the list without looking at one (#233). A test
  asks it through `every_fault_applies` of `tests/fault_kit.py`, which does not ask it
  in a copy.

**A fault is judged by what is known to catch it** (#233). Its line in
`scripts/catchers.d/<issue>.txt` names the test of `tests/`, or the check of
`verify_install.sh` by its unit and its text, tab-separated; a fault caught by
several has several lines, and the key is the fault's description, because numbers
move with every merge:

    <the fault's description>⇥test⇥tests/test_forge.py::test_the_family_gate
    <the fault's description>⇥check⇥gate⇥PreToolUse should block a phase jump

Only those run in the mutated copy: the test alone, or the unit alone
(`verify_install.sh --unit <id>`), and one red is a kill. A check counts as red
when its own `✗` is printed, never because its unit went red for another. If none
goes red the whole suite is asked, as every fault was before: when it catches the
fault, the run counts it and prints the line to write; when it does not, the fault
survived. Before its faults, a run asks the catchers it will use of a copy with no
fault, and refuses to inject anything if one is red there. The whole suite pays the
same baseline, but only where its answer is used. What is still running after
`ANSWER_LIMIT_MINUTES` is stopped and has no answer: the run is red and names it, and
the other faults of the shard keep theirs. A catcher that went red before the one that
hangs is still a kill, and the run says which one hung. The whole suite's baseline has
no such limit.

A fault you add comes with its line, and `--check-anchors` is red without it. This
finds it and writes it, whatever the number of the fault is:

    python3 scripts/mutate.py --write-catchers --issue <the issue> --only <n>

The text of a check is its `bad "…"` as the suite declares it. One that starts
with a variable in a helper every unit shares (`have`, `$label blocks…`) is written
as it is printed. `scripts/catchers.py` reads the lines and refuses, with the file
and the line, one that names a fault, a test, a unit or a check that is not there.
A fault that has no line from before is judged by the whole suite until it has one;
the weekly run leaves the lines it found as the artifact `catchers`, one file to
commit under an issue's number.

**Every check is some fault's catcher, or says why not.** `scripts/kill_map_ledger.py`
compares each `bad` of `verify_install.sh` with those lines and with
[`CHECKS-THAT-CANNOT-FAIL.md`](CHECKS-THAT-CANNOT-FAIL.md): one that is in neither is
red, and so is one that is in both. It reads the tree and runs nothing. A `bad` you
add needs a fault whose line names it, or an entry there with its own reason.

Before a run, `python3 scripts/mutate.py --check-anchors` asks whether every
mutation still finds what it breaks, in seconds instead of after the whole run.
It asks every piece of a `multi()`, not only the first: a fault whose second
piece moved cannot be injected either, and it used to show up only as "the
worker died" at the end of the long run (#202).

And one honest exception to "never shrink a mutation": an **equivalent mutant**
— one that provably cannot change behaviour — is not a hole. `max_appended`'s
default is unreachable because both callers pass it explicitly, so mutating the
default proved nothing. That one was re-aimed at the call site, not deleted.

**When a mutation survives, the fix is a new check.** Never a smaller mutation
list, and never a narrower mutation. The list only grows: each bug that gets
past everything else earns its entry, so it can never come back unnoticed.

### 4. `check_versions.py` and `check_commits.py` — the claims outside the method

Two narrow checkers for two things that rot without breaking anything. The first
reads the version and the licence from the files that own them and compares every
copy — a manifest saying `UNLICENSED` next to an Apache-2.0 `LICENSE` is what npm
reads, and no test notices. The second holds a **range** of commits to
`commits.instructions.md`: `AI-assisted:` or `AI-full:` where a model helped, and
never `Co-Authored-By`, which credits the tool as an author and spreads
responsibility onto something that cannot hold it. Only a range, never the
history behind it — that cannot be rewritten without breaking every clone.

One exemption, and it is printed rather than assumed: a commit authored by a bot
is skipped by name. The rule asks a person whether a model helped write
something, and Dependabot bumping a pinned action is neither. Demanding the
trailer from it would make every dependency pull request red on arrival, and a
check that is red for a reason nobody can act on is a check people learn to click
past. Two mutations hold both halves of that — the exemption disappearing, and
the exemption going silent.

CI runs both on pull requests, which is where the range exists.

### 5. CI — on two operating systems

`.github/workflows/verify.yml`, on every push. The second OS is not ceremony: a
`find` without `-printf` deleted 41% of the checks on macOS and exited 0.

`.github/workflows/mutations.yml` is separate because it is slow by nature: it breaks DAW once per
fault of the list. In one process that does not finish inside any timeout worth setting, and a job
killed at its timeout reports *cancelled*, which is not an answer to the question it was asked. So it
runs in as many shards as `mutate.py --plan-shards` computes, `mutate.py --shard I/N`, one job each.
`make pre-pr` does not run them: they are CI's, required before a merge. (A job that has not finished
reports as *pending* whether it is running or waiting for a runner — the two are indistinguishable in
the checks list, and the only way to tell them apart is to compare each job's `startedAt` against the
run's creation.)

**What a pull request runs** (#233). `mutate.py --select --base <ref>` prints the numbers of the faults
whose answer the change can alter, and the `plan` job hands them to every shard. It compares the list
with the one at the merge base, fault by fault, and picks those the change adds or alters, those whose
line it alters, those whose file it touches, and those whose catcher's test file or unit it touches
(the code of `verify_install.sh` outside every unit is every unit's). Adding a fault therefore runs
that one. A change to how a fault is judged, which is anything `judge` reaches in `mutate.py` and all
of `catchers.py`, comments aside, runs the whole list, because each answer may have changed. A fault
with no line is not picked by a touched test or unit, since nothing says what catches it: the weekly
run covers it. When every fault paid for the whole suite, a push that added one took about 345 hours
of machine time ([run 52726883953](https://github.com/DiluxOne/dilux-agentic-workflow/actions/runs/52726883953)).

**Where it runs, and how much of it at once** (#192, #233). `mutations.yml` runs on pull requests,
the faults the change can alter the answer of (`mutate.py --select`); once a week and by hand, the
whole list; never on a push to `main`, nor in the merge queue: the pull request already asked what its
change could alter. The queue still runs `verify.yml` and `plugin-checks-ai.yml`. The organisation's
runners are shared by every repository, and one run once held 363 shards at once while other
repositories' jobs waited, so at most 50 `mutations` shards and 25 `load` jobs run at once
(`strategy.max-parallel`; GitHub has no limit across the jobs of a run). No shard is dropped, so a run
takes longer. `tests/test_pre_pr.py` holds both numbers, `tests/test_mutations_workflow.py` the
triggers, and `mutate.py` has a fault for each.

**The descriptions DAW writes are valid OpenSpec** (#212), and OpenSpec itself says so: the job
`openspec` of `verify.yml` runs `scripts/check_openspec.py`, and the required `suite (…)` jobs need it.
The script copies `scripts/openspec/example/`, applies its change (an ADDED, a MODIFIED, a REMOVED and a
RENAMED requirement) with `daw_specs.apply_change`, and runs `openspec validate --strict` over the change
and over the descriptions that come out. The validator has to name each of them and nothing else, since
it exits 0 with nothing to validate, and then has to refuse one with no scenario. It is installed in a
temporary folder from `scripts/openspec/package-lock.json`, which pins it and every package under it by
hash, with no install script run and none of the caller's environment. To move the pin, change the
version in `scripts/openspec/package.json`, run `npm install --package-lock-only --ignore-scripts` in
that folder and then the script. It needs Node 22.20 or newer. `make pre-pr` runs it where there is npm,
and says so where there is none: DAW needs neither npm nor OpenSpec, and the suite never runs the real
one (`tests/test_openspec_validator.py` runs the script over stand-ins).

**Closing or merging a pull request cancels its run of `mutations.yml`** (#205), queued or in
progress. Nothing reads that result any more, the weekly run on `main` measures the merged code, and
the old run would hold up to 75 shared runners for hours. A close is not a push, so the `concurrency`
of `mutations.yml` alone does not see it: `mutations-cancel.yml` runs on `pull_request: closed` and
joins the same group, `mutations-<the pull request's number>`, with `cancel-in-progress`. The group
is never built from `github.ref` there, which may be `refs/heads/main` once the pull request is
merged, and it needs no token and no checkout. On `main` a run still waits for the one in progress.
After a cancel, the gate with `if: always()` may still start, and fail at its first step.
`tests/test_mutations_cancel.py` holds this, and `mutate.py` has a fault for the cancelling and one
for the group.

**The shard count is computed, not written** (#130). It used to live in three places — the
matrix, the `--shard I/N` argument, and the arithmetic in `verify_install.sh` that keeps a shard
under the job's timeout — and every pull request that added enough faults had to edit the
workflow, the one file the autopilot cannot push; two at once conflicted with `main` and stalled.
Now `shard_plan` in `scripts/mutate.py` holds the arithmetic once, over the faults selected
(`--faults`). The workflow's first job, `plan`, prints it to `$GITHUB_OUTPUT`; the `mutations` matrix
is the `fromJSON` of that output, and `--shard` reads its N and its `--faults` from the same job.
`--cover` refuses a literal list, a literal `/N` or another selection, and `verify_install.sh` asks
`shard_plan` whether a shard fits its `timeout-minutes`.

**A fault costs what its catchers cost** (#233), read from `scripts/suite_costs.txt`: a check, its
unit; a test, its file; one with no measured cost, the largest of its kind; a fault with no line, the
whole suite, where a file with no measured cost counts as the mean of its kind (#275). Those are minutes of macOS, about four times Linux's, where the shards run (`MACOS_TO_LINUX`, measured). A shard's estimate is
its setup, the baseline of each catcher it uses, once, and its faults two at a time; faults with the
same catchers sit together, and those with no line get shards of their own, so only those pay the
whole suite's baseline. The plan aims a shard at 30 minutes, and at 120 when that needs more than the
256 jobs GitHub starts from a matrix, or a fault does not fit it. 120 is two thirds of the job's limit
of 180: the estimate is a mean, and with less margin shards that broke nothing were cancelled (#178,
#227). A plan past 256 shards even so is refused with the reason: write the missing lines.
`tests/test_shard_plan.py` holds the limit equal to the workflow's, and plans a list three times as long.

**`tests/` under load is a job of its own** (`load`): 25 jobs of 2 runs each, 50 in all, only on a pull
request that touches `tests/`, `scripts/mutate.py` or the boot, where a new flaky test could come from
(#139). No required check waits for it.

**Branch protection requires two names that never change.** It lists the required checks BY
NAME, and nothing in this repository can read that list — it is GitHub's, not the tree's. A shard
is named without its count (`can the suite fail? (shard 17)`), so its name would appear and
disappear as the count moves; the required checks are instead `did every fault get injected?`
(`coverage`), which reads every shard, and `does the ledger still describe the suite?`
(`kill-map-ledger`), which needs no other job. The first runs with `if: always()` and goes red unless
every job it needs succeeded, because a required check that was skipped reads as passed. Until the required contexts are
updated, branch protection still lists the old per-shard names, which no run reports any more, so
the pull request that introduces this and the merge queue stay blocked. A maintainer updates them
once, with the call that sets them (what it already required, without a single per-shard name,
and with both gates):

```bash
gh api -X PATCH repos/<owner>/<repo>/branches/main/protection/required_status_checks \
  --input contexts.json   # the four suites and both gates; no shard by name
```

Splitting a measurement is how a measurement goes quietly missing: drop a matrix
entry and every remaining job is still green while the faults in that slice are
never injected. A `coverage` job answers that separately — `mutate.py --cover`
reads the workflow the way GitHub reads it and adds the shards back up, so the
run has to prove it covered every fault selected instead of asserting it. It is the
pinned check count of `verify_install.sh`, one layer up.

**The suite itself runs in shards too** (#137). It ran whole in one job per system and Python,
under a 15-minute limit it grew into: 13–14 minutes on macOS, and a pull request that broke
nothing was cancelled at 15. It is cut into **units** now: each `section` of `verify_install.sh`
(the three that build one fixture while checking it, the shared gate, the steps prose and the
family index, are one unit, `gate`) sits behind `if unit <id>; then … fi`, and every unit is
pinned to the checks it owes in `scripts/totals.d/`; the check total is the sum of the pins.

- **Adding a check** means declaring it in its unit: `checks <unit> +1` in
  `scripts/totals.d/<issue>.txt`. A new section is a new unit: its own `if unit <id>; then`, and
  `checks <new-unit> +<n>` in the same file. See
  [Declaring a check or a mutation](#declaring-a-check-or-a-mutation).
- **A unit stands alone.** In a shard the units before it may not run, so anything a unit uses
  from another — an install, a repo, a helper — comes from a `need_*` fixture in the prelude
  (`need_fsm`, `need_all`, `need_vp_docs`, `need_sb2`), built once per run, on first use, and
  helpers live above the first unit. Run a unit alone to check it:
  `bash scripts/verify_install.sh --shard I/N` with N the number of units runs one unit per shard.
- **With no flag every unit runs, in order**, as before: `make pre-pr`, `mutate.py` and the kill
  map ask the whole suite.
- **The plan is computed, by measured time.** `scripts/suite_shards.py --plan` gives the number
  of shards, the fewest that keep every shard under six minutes with the setup every shard pays
  (`SHARD_TARGET_MINUTES`, `PREFLIGHT_MINUTES`), and `--slice I/N` the units of shard I (heaviest
  first into the lightest shard, so a pull request's shards are main's). Each unit weighs the
  minutes measured on macOS, the slowest system (#173): in CI the last ones a green run on `main`
  kept, and `scripts/suite_costs.txt` when there are none (next point); a unit with no
  measured cost takes what its checks cost today (`MINUTES_PER_CHECK`, a minute and a half per
  hundred), never less, and `--plan` names it on stderr. Add checks, and the count follows. A
  single unit over the six minutes has a shard of its own, since no number of shards makes it
  lighter, and `--plan` names it on stderr; past ten minutes with its setup (`ALONE_LIMIT_MINUTES`,
  two thirds of the job's limit), by the tree's measured time or by the estimate of its checks, it
  is refused with the reason: split it (#275). A test file or a guard with no measured cost weighs
  a guess, which may add shards and never refuses the plan (#246). Every weight is a
  whole number of thousandths of a minute: `sum()` of floats differs between Python 3.11 and
  3.12, and a plan that broke a tie differently on the shards' Python than on the gate's ran a
  split `--cover` refused. `--cover` compares each shard's units as a set (missing, extra or
  repeated still refused): the suite runs them in its own order, not the plan's.
- **Each green run on `main` keeps what it measured** (#275), and the next plans weigh with it. The
  job `costs` of `verify.yml` runs only on a push to `main` whose four gates are green: it measures
  the reports of both macOS gates, the slower Python for each item, and saves them in the GitHub
  Actions cache under `suite-costs-<run id>-<attempt>`. The `plan` job restores the newest save and
  hands it over as `--costs FILE --costs-key KEY`; its log names the list it used and the run behind
  it. Kept costs come from outside the tree, so they are data: with none, or with a list that is
  empty or malformed, holds a name or a number it does not admit, or is another run's than its key
  says, the plan uses `scripts/suite_costs.txt`, says why and goes on. They never refuse a plan
  either: a unit past ten minutes by them is a `::warning::`. The plan records the key it used
  (`suite-costs-key`), and every shard and gate of that run restores that key and never the newest,
  because `main` may save while the run goes on and other costs are another split. One that cannot
  read the recorded costs stops and names the key: run the workflow again, which plans again. To
  reproduce a run's split, hand `--costs` and `--costs-key` to `suite_shards.py` or to
  `verify_install.sh`; without them, as in `make pre-pr` and `mutate.py`, the tree's list is used.
- **The two checks that outgrew a shard run in parts** (#173). `tests/` is one unit in `totals.d/`,
  `tests`, pinned to what each part owes, and runs as units `tests-1` … `tests-P`. P is no number to
  raise (#275): it is the fewest parts in which each one fits a shard or holds a single file, and
  `--parts` prints it. `suite_shards.py --tests I/P` computes each part's files from every file pytest
  collects under `tests/`, by their measured cost, so a new test file is in a part the moment it
  exists and nobody keeps a list. A file too heavy for a shard is split, as
  `tests/test_ask_guards.py` was. The suite's own guards (the `PYMETA` heredoc, in the function
  `suite_guards`) run as units `guards-1` … `guards-3`: a `# ── guard: <name> ──` line starts
  each guard, and `--guards I/3` runs the text before the first marker and then the guards of
  part I. A new guard gets its own marker, unless it reads a variable of the guard above it.
- **The tree's list is written from a run, never by hand.** The `suite` gate prints
  `suite_shards.py --measure` over its reports, in the form of `suite_costs.txt` with the run it
  came from. Each gate sees one system and one Python, so the file is written by
  `suite_shards.py --measure --run <url>` over the reports of both macOS gates of one run (the
  `suite-report-macos-*` artifacts), which keeps the slower of the two Pythons for each item.
  Its `run` line is that run's address: the seed it began as, a Linux run with each time doubled,
  would fail `tests/test_suite_parts.py` (#275). `make verify` prints the same measurement of a local run. An item it has never measured takes the
  largest measured cost of its kind (half a minute when there is none), and is named: no line is
  added for a new test file, whose cost `main` measures on its first green run.
- **Every shard settles its own account**: each of its units ran the checks pinned to it, or the
  shard is red. `--report FILE` writes what ran (`units ran: id=count …`), what each unit took
  (`unit seconds:`), what each part ran (`tests ran:`, `test seconds:`, `guards ran:`), and what
  the job took since its first step (`job seconds:`).
- **The required checks keep their names.** In `verify.yml`, `plan` feeds the `shard` matrix
  (os × python × `fromJSON(needs.plan.outputs.suite-shards)`), the steps that are not the suite
  run in a `prose` job of their own, the OpenSpec validator in the `openspec` job (#212), and the
  four `suite (<os>, python <version>)` jobs are gates: `if: always()`, red unless the plan, every
  shard, the prose job and the `openspec` job succeeded, and then
  `suite_shards.py --cover` over that system's reports, which fails, naming the unit, when a unit
  ran in no shard, in two, or with a count other than its pin, or when a test file of `tests/` or
  a guard ran in no part or in two. A shard that took more than two thirds of the job's 15
  minutes is a `::warning::` naming it, its slowest unit and their times, and never a failure.
  Branch protection lists the same four names it always did, whatever N is.
- **How many run at once** (#194): at most 40 suite shards of `verify.yml` run at once
  (`strategy.max-parallel` on the `shard` job), because the organisation's merge queue limits a run to a number of jobs at
  once (150 here) and cannot count a matrix computed at run time unless the job declares its
  limit: without it the queue stays off, and two pull requests that pass on their own can break
  `main` together. The last four green runs had 24 shards and at most 28 jobs at once, so nothing
  waited then; past 40 the extra shards queue within the run, none is dropped. Since the costs are
  the ones measured on macOS a run has more shards than that and may go in two waves (#275): longer,
  and no shard near its limit. `tests/test_suite_split.py` holds the number, and `mutate.py` has a fault for it.

### Writing a test of a running program

A test that fails at random turns a good pull request red, and a shard of `mutations` whose baseline
is red injects nothing. The tests that failed so waited a fixed time, or assumed which of two things
ends first (#234). A test that looks at a program while it runs uses `tests/live.py`, and nothing else
of `tests/` may call or name `time.sleep`, `threading` or `subprocess.Popen`:

```python
with live.start([sys.executable, DAW, "run", TICKET], cwd=repo, env=env) as proc:
    proc.wait(lambda: len(starts(repo)) == 2, "two blocks at work")
    live.let_go(folder, 1)              # block 1 ends first, because the test says so
    proc.wait(lambda: integrated(repo) == [1], "block 1 integrated")
    live.let_go(folder, 2)
    done = proc.finish()
assert done.returncode == 0, done.stdout + done.stderr
```

- **Never wait a fixed time.** `proc.wait(met, what)` ends as soon as `met()` holds. It fails at once
  when the program ended first, and at `LIMIT` (180 seconds, one number for every wait) otherwise; the
  failure says `what`, the exit code and the output. `live.until(met, what)` is the same wait for a
  process the test did not start, a detached heartbeat say. To show that something waits, look at what
  it had to wait for: a note it leaves when it asks for a lock and another when it has it, never two
  seconds in which nothing happened.
- **Force the order, never assume it.** `live.held(step)` in the fake tool's plan keeps a block at work
  once it has written its files, and `live.let_go(folder, <N>)` lets it end. Where the order does not
  matter, the assertion takes either one.
- **Leave nothing running.** Leaving the `with` ends the program and every process it started, also
  when the test fails. A check that the program itself ended them goes inside the `with`. A stand-in
  that only the code under test should end sleeps `live.FOREVER`, longer than any wait.
- **Read what is still being written with `live.records(path)`.** A last line with no line break is left
  for the next read; any other line that is not JSON fails the test, naming the file and the line.

`tests/test_live_rule.py` reads the syntax tree of every file of `tests/` and names the file, the line
and what to use. A program that stands in for a tool may sleep: it goes in that file's `EXCEPTIONS`
with its reason, and comes out when it no longer needs to, or the same check is red.

### Running git in a test

`tests/conftest.py` turns git's own cleaning (`maintenance.auto`, `gc.auto`) off for every test and every process one starts (#248), so build a process's `env=` from `os.environ` or with `conftest.only(...)`: `tests/test_git_maintenance_rule.py` names the file and the line of a test that does not.

### Asking git or a forge

A script of `daw/scripts/` never starts `git`, `gh` or `az` by itself: it asks `daw/scripts/ask.py`
(#236). Twenty of them used to, and each decided on its own what a failure meant, so a question nobody
could ask passed for an answer: "not merged", "clean", "no origin".

```python
got = ask.git(root, "status", "--porcelain")   # or ask.gh(cwd, ...), ask.az(cwd, ...)
got.out                                        # raises CouldNotAsk when it could not be asked
got.asked, got.why, got.failure                # can always be read
ask.branch(root), ask.head(root), ask.remote_url(root), ask.file_at(root, rev, path)
```

A question has two outcomes. **An answer** is what the program printed, or a "no" it is known for: a
folder that is not a repository, no such remote, a detached HEAD, a file that is not in the commit. An
exit code that means "no" is named by the caller (`no=(1,)`), and the sentences are in `ask.py`
(`known=`). **Could not ask** is everything else: not installed, not finished in time, an error. An act
(`act=True`: a commit, a push, a checkout) is not read for its answer: its caller looks at `asked`, so it
can still undo what came before.

What a script does when it could not ask is one rule:

- **What protects something refuses**: a guard of a hook, a gate, a step that cleans or that checks
  before it writes. It names the question and how to go on, and never offers to skip the guard. The text
  of `CouldNotAsk` says both, so pass it on whole.
- **What reports something says that it could not look**, and never gives an old or an empty value as if
  it were today's.
- **What never blocked still does not**: it says that it could not look (`ask.notice`, on stderr) and
  goes on.

`tests/test_ask_rule.py` reads the syntax tree of every script and names the file, the line and what to
use. A program it cannot read from the source is refused too; the calls that stay are in its `EXCEPTIONS`,
each with its reason. Its list `ASKS` says of every function that asks whether it `protects`, `reports` or
is a `notice`. A new one that protects also needs a step in `tests/ask_guards_kit.py`, marked with the
file that runs it, and its name in that file's share: `tests/test_ask_guards.py`,
`test_ask_guards_tickets.py` and `test_ask_guards_specs.py` make each of its questions fail in turn and
check that nothing went on. They are three because one took six minutes on macOS (#275), and
`tests/test_ask_guards_split.py` fails when a step or a function is in none of them, or in two.

### Declaring a check or a mutation

The suite's totals (the checks each unit owes, and the length of the mutation list) are declared,
never counted from what is there: counting the source and comparing it to itself cannot notice a
deleted check. They used to be three lines at the top of `verify_install.sh` (`EXPECT_CHECKS=`,
`EXPECT_MUTATIONS=`, a `UNITS` table), and every pull request that added a check edited the same
lines, so any two open at once conflicted on a number neither side had right (#144). They live in
`scripts/totals.d/` now, the way `changelog.d/` holds the changelog:

- `base.txt` holds the totals of the day they moved there. Never edit it.
- `<issue>.txt`, one per issue, holds what that issue changed, one line each, and only that pull
  request writes it:

  ```text
  # #201: the gate refuses a stale receipt
  checks gate +2
  mutations +1
  checks new-unit +4
  checks gate -1 "a stale receipt is reported as missing": merged into the check above
  mutations -1 "the receipt's date is never read": the code it broke is gone
  ```

  An addition is `+<n>`. A removal is `-<n>` and must say **what** it removed, in quotes (for a
  mutation, its description as `mutate.py --list` printed it, one per line), and **why**, after the
  colon; a removal without both is refused, and so is a mutation declared removed that is still in
  the list. `#` comments and blank lines are allowed; any other line, or any file not named
  `base.txt` or `<digits>.txt`, stops the suite before its first check.

A mutation added this way also says what catches it, in `scripts/catchers.d/<issue>.txt`, and a check
added is named by such a line ([section 3](#3-scriptsmutatepy--the-meter)).

`scripts/suite_totals.py` adds them up and prints the totals; `verify_install.sh` and
`suite_shards.py` take them from it and from nowhere else. It reads no environment variable: a
total the environment could set is not a pinned total. If the suite finds a number other than the
one declared, per unit or in total, or a mutation list of another length, it fails and prints
both: declare the change, or find what went missing. A pull request written before #144 that
edits the old lines conflicts once more, on lines that are gone; keep `main`'s side and write its
numbers as its own file.

### What still cannot be automated

Driving each of the six tools for real. The suite proves an adapter refuses the
right event and lets the right one through; it cannot prove the tool sends that
event in the first place. That gap closes by hand, once, before publishing — see
the acceptance ritual — and it is the honest reason the README calls the tools
nobody has driven *verified at the boundary, unverified in the wild*. Which tools
those are is the record's answer, not this file's: `scripts/acceptance.md` holds
it, and a check compares the README's sentence to the table so that neither can
drift ahead of the other.
