# Measuring where a ticket's time goes

DAW records when things happen and who did them, so that `daw report` can say
where a ticket's time went: how long each phase took, how much of it was the
agent working and how much was the agent waiting for a person, how often each
subagent ran and for how long, and how many times the work went back.

It is a measurement, not an enforcement: no gate reads any of it. Everything it
says comes from what the hooks recorded, and what a tool's hooks cannot see is
said to be not measured, never shown as zero.

## What is recorded

Every record the journal (`.daw-journal.jsonl`, beside the state) holds,
except the transitions, carries `at`: the moment it was written, ISO-8601 UTC
to the second (`2026-03-02T09:40:00Z`), from the same clock the transitions use
(`daw_receipt.now_iso`).

| Record | Written by | Says |
|---|---|---|
| transition (`from`, `to`) | `transition.py`, copied by the post hook | the edge, its `timestamp`, and `by`: the session's git identity, `user.name <user.email>` as git reports it (`unknown` when git has none) |
| `block`, `gates`, `spent` | the post hook | the block being worked on, the gates held, and the gates a corrective loop took back |
| `step-added` | `transition.py` and both hooks | a file (`path`) made `steps` owed after the edges of their phases passed them: the `rule` that asks for them and the `phase` it came up in, once for each file |
| `receipt` | every document validator | that a validator wrote this receipt |
| `notice` | the post hook | a shell write to product source in a phase that forbids it |
| `session` | the session-start hook | the tool, the model its hook input names (`unknown` otherwise) and what its hooks can measure (`measures`) |
| `turn` | the user-prompt hook | the person spoke at `at`; the agent had been idle since `idle_since`, as seen by `idle_from` |
| `subagent` | the subagent hook | a subagent call named `name` started or ended (`event`); for DAW's own, the start says on what: `tool`, `role`, `size`, `model`, the `block` and `attempt` in CODE, `escalated_from` when the attempt climbed, and `why` when the model is `inherit`; the end, the `resolved_model` the tool says it ran |
| `attempt` of scope `run` | `daw run` | a headless run: its phases, outcome and seconds, and the `role`, `size`, `model` and `why` of its own session; the `block` when it implemented or reviewed one of several at once |
| `block-ready`, `block-integrated`, `block-reopened` | `daw_blocks.py` | a block passed its reviews (its `commit`, `base` and `attempt`), is on the ticket's branch (its `commit`), or goes back (`why`); `digest` is the block's text in the spec, so a block whose text changed since is done again |

`by` and the model are **self-declared**: git's identity is whatever the
session configured, and the model is whatever the tool's hook says. They are
recorded as said and trusted for nothing. The git e-mail is written to the
state and the journal, in their usual local, gitignored places.

Records written before this existed have no `at`. They are not guessed at:
the report counts them as untimed and leaves them out.

### Human wait

The end of the agent's turn is written to `.daw-sessions/last-activity`:

- by the tool's **end-of-turn event**, where it has one (`hook-gate.py --mode
  stop`; `idle_from: stop`);
- otherwise by **every post hook** (`idle_from: last-tool`). This overstates
  the wait by the time the agent spent on its final reply after its last tool
  call. On Claude Code, `Stop` fires after the turn's last post hook, so a turn
  interrupted before `Stop` honestly says `last-tool`.

When the person sends the next prompt, the turn hook appends a `turn` record
with that moment as `idle_since` and consumes the file, so two prompts with
nothing in between are not one wait counted twice. The turn hook still prints
nothing.

### Subagents

`hook-gate.py --mode subagent --event start|end` runs before and after the
tool's subagent call. It names the run by `subagent_type` (else the call's
description, else `unknown`), and it **never refuses**: it has no deny path,
and it allows on any error. With `--tool <adapter>`, the call of one of DAW's
own agents starts on its role's model where the tool lets a hook set it
([INSTALL.md](INSTALL.md#a-model-for-each-role-models)); it changes nothing else
in the call and approves nothing.

## What each tool measures

Each adapter declares it in `adapters/<tool>/adapter.json` under `measures`
(`adapters/adapter.schema.md`), and its session-start hook writes it into the
`session` record, which is where the report reads it.

| Tool | Human wait | Subagents | Model | Events wired |
|---|---|---|---|---|
| Claude Code | `stop` | yes | yes | `Stop`, `UserPromptSubmit`, `PreToolUse`/`PostToolUse` on `Agent\|Task`, `SessionStart`'s `model` ([hooks](https://docs.claude.com/en/docs/claude-code/hooks)) |
| OpenCode | `last-tool` | yes | no | the plugin's user-turn and post hooks, `tool.execute.before`/`after` on `task` ([plugins](https://opencode.ai/docs/plugins/)) |
| Codex CLI | not measured | not measured | not measured | none yet |
| Cursor | not measured | not measured | not measured | none yet |
| Gemini CLI | not measured | not measured | not measured | none yet |
| Copilot CLI | not measured | not measured | not measured | none yet |

Codex, Cursor, Gemini and Copilot are not wired for these events yet: each is
wired once its own hook documentation is confirmed to name a user-prompt event
(and an end-of-turn event, or the wait is `last-tool`) and the subagent call.
Until then their figures are reported as not measured.

## Reading `daw report`

    python3 .daw/scripts/daw.py report FEAT-001
    python3 .daw/scripts/daw.py report FEAT-001 --json
    python3 .daw/scripts/daw.py report FEAT-001 --repo path/to/repo

It only reads the ticket's state (as the resolver finds it) and
`.daw-journal.jsonl`, and writes nothing.
A ticket with no transition exits 2 with `daw report: no ticket <ID> in
<state>`.

```
daw report FEAT-001 (FEAT)

phase      wall         agent        human wait   retries
CLASSIFY   10m00s       7m00s        3m00s        0
DEFINE     30m00s       20m00s       10m00s       0
  subagent daw-reviewer: 1 run, 5m00s
...
total      3h15m00s     2h47m00s     28m00s       2

retries: 2 (1 backward edge, 1 spent)
0 records untimed, left out
model: claude-opus-5-5

Models
  implement: small → claude-haiku-5-5 (asked: haiku), 2 runs
  implement: medium → claude-sonnet-5-5 (asked: sonnet), 1 run, 1 escalated
  audit: no size → claude-opus-5-5 (asked: inherit), 3 runs

Not chosen
  - audit: the config sets no size for `audit`, 3 runs
```

- **The ticket's records** are its transitions (from the state's history and
  the journal), the journal records tagged with its id, and the untagged ones
  whose `at` falls between its first and last transition (up to the newest
  record while the ticket is still open).
- **A phase** runs from the transition that enters it to the next transition;
  a phase entered twice (a corrective loop) adds both stretches.
- **Wall** is that interval. **Human wait** is the sum of the `turn` intervals
  `[idle_since, at]` clipped to the phase, so a wait across a transition is
  split between the two phases. **Agent** is wall minus human wait.
- **Subagents**, per name: runs are start/end pairs, and the total is their
  duration. A start with no end is a run with no duration, counted as untimed.
- **Retries** are the backward edges taken (the graph's edges that carry
  `clears`) plus the `spent` records: the gates a corrective loop took back.
- **"N records untimed, left out"** counts the ticket's records with no `at`.
- **Models** lists each role on each model it ran on: the size, the model the
  tool says it ran (else the one asked for), how many times, and how many of
  those were a step up after failed review rounds. The `model:` line is the
  session's, as the tool names it.
- **Not chosen** lists what ran on `inherit`, with why: no size for the role, no
  model for the size, a value the tool does not take, a tool that cannot choose
  a model per subagent, or a config that cannot be read. A tool whose hooks never
  see a subagent is named there once, from its session record, with no count.
- **Not measured on this tool** lists each figure the session records say the
  tool cannot measure (or all three, when there is no session record), and
  those figures read "not measured" in the table, never 0.

`--json` prints the same: `phases` (each with `wall`, `agent`, `human_wait`,
`retries` and `subagents`, durations in seconds or `"not measured"`),
`totals`, `retries`, `models` (the sessions'), `roles` (each with `role`,
`size`, `asked`, `model`, `runs` and `escalated`), `not_chosen`, `runs` (each
with its `model`), `not_measured` and `untimed`.

## The reference ticket

[`evals/reference/feature-001/`](../evals/reference/feature-001/README.md) is a
fixed FEAT ticket (the request, a starting repository and the person's
answer at each approval) so the speed work that follows is measured on the
same thing before and after. Running it is a manual step with a paid model; no
CI job runs it.
