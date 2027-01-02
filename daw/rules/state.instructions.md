---
applyTo: '**'
version: 2.23.0
---

# State — Schema and Management of `daw/tickets/<ID>/state.json`

> **This file is loaded ALWAYS, regardless of the phase.**

---

## Where the state is

A ticket's state lives **on its branch**, in `daw/tickets/<ID>/state.json`, and DAW commits it.
`.daw/scripts/daw_state.py` is the one resolver every script and hook asks; it answers, in order:

| The checkout | The state |
|--------------|-----------|
| A ticket opened before this layout is still open | the legacy file at the root, with the rules it started under (`docs/LEGACY-STATE.md`) |
| On a branch `<prefix>/<ID>-<short-name>` whose `daw/tickets/<ID>/state.json` exists, and not closed | that file |
| In CLASSIFY (no ID or branch yet) | `.daw-sessions/classify.json`, local and ignored |
| Anything else | **no state file: IDLE** |

- **`transition.py --write` is the only writer.** The pre hook refuses any edit inside
  `daw/tickets/` — Write, Edit, or a shell redirect — as it refused hand edits of the state file.
- **Leaving CLASSIFY** (`--branch-name <short-name>` is required, 2–4 kebab-case words): the helper
  fetches `origin/<default>`, creates `<prefix>/<ID>-<short-name>` from it (or checks it out if it
  exists), writes `daw/tickets/<ID>/state.json`, removes the CLASSIFY file and commits. Every tier
  gets its branch and folder; FREE's prefix is `free/`.
- **Each step is a commit** of `daw/tickets/<ID>/` and nothing else:
  `🔧 chore(daw): <from> → <to> (<ID>)`, signed or not as the repository's git config says, with the
  repository's own git hooks. If signing would need a prompt that cannot be shown, the step stops
  with that reason before anything is written; if the commit fails, the state is restored and the
  reason named. DAW never turns signing off.
- **Each commit is pushed** to origin's ticket branch, never forced. A push origin rejects (another
  session or machine moved the branch) stops the step with the reason: the commit is undone, the
  folder is what it was, and nothing is retried. A repository with no `origin` keeps its commits
  local and says so.
- **From the claim of the `pr` gate on, DAW stops committing**, so its bookkeeping never moves the
  head CI and the reviewers saw. The closing records stay in the working tree and the local
  journal. The one exception is the closeout freeing its owner: when the ticket has one, it commits the
  committed state with `owner` null, and nothing else, and pushes it.
- **Who works the ticket: `owner`.** `{who, session, host, pid, pid_started, taken_at}` or null,
  only in `state.json`, and only the copy on origin counts. `daw.py take <ID> --session <id>` writes
  it (the session start prints the id), commits and pushes it, and starts the heartbeat:
  `refs/daw/heartbeat/<ID>` on origin moves every `tickets.heartbeat-minutes`. Two takers at once:
  one push lands, the other is told who has it. `daw.py release <ID> --session <S>`, a pause and the closeout set
  `owner` to null, push it and delete the heartbeat ref. While a ticket has an owner, the hooks
  refuse `transition.py --write` and `daw.py release` (or the closeout) by any other session, naming the owner, the
  last heartbeat and the remedies: wait, ask the owner, or `daw.py take --orphan <ID>` once it is
  orphaned. `transition.py --write` checks the same itself, hook or no hook: on a ticket somebody
  owns it takes `--session <id>` and refuses, before any file, commit or push, a write that names
  no session or another session than the owner on origin. A ticket nobody owns moves as before,
  with no session.
- **Orphans.** A reservation is orphaned when its heartbeat is older than `tickets.lease-minutes`
  plus `tickets.clock-tolerance-minutes` by the taker's clock, or, on the owner's own host, when its
  session's process is gone or its pid names another process. `daw.py take --orphan <ID>` takes it
  over: it commits what its worktree of the ticket left as a checkpoint
  (`chore(daw): checkpoint of <ID> left by <session>`) and records an `attempt` in the journal. On
  the owner's own host a dead process is taken over without `--orphan`.
- **The agent's commits may carry the folder as DAW left it** (`git add -A` is fine): the commit gate
  does not count it as the agent's work, and refuses a staged copy that differs from DAW's.
- **Pause and resume.** A pause commits the folder and checks out the default branch; the state stays
  on the ticket's branch. `transition.py --resume <ID> --write` checks the branch out and appends the
  `resume:` entry. `.daw-paused/` is used only for legacy tickets.
- **The history is the ticket's own**, compared with the journal entries that carry its `ticket`.
- **The schema** is `.daw/state.schema.json`. A file that breaks it is corrupt state.
- **After closing**, a branch whose ticket closed (its file, or the local journal, says so)
  resolves to IDLE; the checkout is never moved by the closing.

---

## `daw/tickets/<ID>/state.json` Schema

```json
{
  "tier": "string | null",
  "phase": "string",
  "ticket": "string | null",
  "title": "string | null",
  "tracker": "string | null",
  "autonomy": "string | null",
  "gates": {},
  "block": "string | null",
  "discovery": "object | null",
  "config": "object | null",
  "specs": "string | null",
  "graph": "string | null",
  "steps": "object | null",
  "history": []
}
```

### Fields

| Field | Type | Valid values | Description |
|-------|------|--------------|-------------|
| `tier` | `string \| null` | `"FEAT"`, `"BUG"`, `"DOC"`, `"TASK"`, `"FREE"`, `"FEATURE"`, `"FIX"`, `"QUICK-FIX"`, `"DISCOVERY"`, `null` | The type of the current work, or `"FREE"`. `null` in IDLE. No new ticket takes one of the last four: the types replaced the first three (#261) and `/daw-explore` replaced `"DISCOVERY"` (#160), and only a ticket opened before goes on with one. |
| `phase` | `string` | `"IDLE"`, `"CLASSIFY"`, `"DEFINE"`, `"PLAN"`, `"CODE"`, `"VERIFY"`, `"CLOSEOUT"`, `"DISCOVERY"`, `"FREE"` | Current phase of the state machine. |
| `ticket` | `string \| null` | An ID with a ticket record on the registry branch `daw/tickets` (e.g. `"FIX-001"`, `"FEAT-001"`, `"DISC-001"`, `"FEAT-123"`), given by `daw new` (`docs/TICKET-RECORDS.md`) | The ticket identifier. Leaving CLASSIFY with an ID that has no record is refused; a ticket already past CLASSIFY keeps its ID. `null` in IDLE. |
| `title` | `string \| null` | Free text | Descriptive title of the ticket. `null` in IDLE. |
| `tracker` | `string \| null` | The tracker's ID (e.g. `"PROJ-123"`) | Set when the work also has a tracker ticket. A tracker's ID is never the `ticket`. `null` when there is none. |
| `autonomy` | `string \| null` | `"step-by-step"`, `"autopilot"`, `null` | How much of the pipeline runs without being asked. Set in CLASSIFY, alongside the tier. **Absent or `null` means `step-by-step`** — a state written before this field existed is not a state that opted into anything. |
| `gates` | `object` | `{"spec": true, …}` | The gates earned in the current phase. A transition reads them; it never trusts a promise. |
| `block` | `string \| null` | Free text | Which block of the spec is being implemented (CODE phase). |
| `discovery` | `object \| null` | Free object | DISCOVERY's working notes, for a DISCOVERY ticket opened before `/daw-explore`. `/daw-explore` writes no state: the notes of a ticket it creates live on the registry branch (`daw notes <ID>`). |
| `config` | `object \| null` | `{"workspace_sha": "<sha> \| null", "digest": "<sha256>"}` | The config this ticket recorded when it left CLASSIFY, written by `transition.py` with `.daw-sessions/config-<ticket>.json` (the workspace's commit and the digest of the organization and repository files). Every reader of `.daw/config.yml` reads that record for the rest of the ticket; it cannot change after CLASSIFY, an edited record is refused as tampered, and it is `null` in IDLE. Never write it by hand. |
| `specs` | `string \| null` | `"daw"`, `null` | Who keeps `openspec/specs/` true. `"daw"`: the edge into CLOSEOUT applies the ticket's OpenSpec change to the descriptions, archives it and writes `receipts/specs-applied.json`; a fix with no change leaves them as they are, and that receipt says why. The edge back out of CLOSEOUT takes it back. Written by `transition.py` when a ticket of any tier but DISCOVERY and FREE leaves CLASSIFY, kept through a pause, a resume and a split, and `null` in IDLE; the hook refuses it dropped or changed. Absent or `null`: a ticket classified before, or of another tier, with no step and a change the user archives. Never write it by hand. |
| `graph` | `string \| null` | `"2"`, `null` | The version of the transition graph this ticket walks (#259). `"2"` is `transition-graph-2.json`, for a ticket opened with a type; absent or `null` is version 1, `transition-graph.json`, for one opened with a tier. Written by `transition.py` when a type leaves CLASSIFY, stamped on every history entry from there, kept through a pause, a resume and a split, and `null` in IDLE; the hook refuses it dropped or changed, and a version whose file is missing. Never write it by hand. |
| `steps` | `object \| null` | `{"files": [path], "added": [step]}`, `null` | What the box named when a type left CLASSIFY (#260): the files it changes (`--file`) and the steps added to the ones it owes (`--owe`). `daw steps <ID>` computes what the ticket owes from it, from the cause of a BUG, from the Spec and, once the ticket entered CODE, from the files the branch changed against the default one (#284) and the ones a `step-added` record of the journal names (#285); what is computed is never stored. Written by `transition.py`, stamped, kept and reset as `graph` is; the hook refuses it changed. Absent or `null` in a type's ticket opened before it, which owes every step. Never write it by hand. |
| `history` | `array` | Append-only | One entry per transition — plus claim events (`from == to`, `action: "claim: <gates>"`) recording gates earned in phase: `{timestamp, from, to, action, ticket, tier}`, and `graph` and `steps` on a type's, with `passed` when its edge passed a gate. Entries are **only ever appended at the end** — editing or reordering one invalidates the whole chain. |

### The history entry

A type's forward edge asks for the gates the ticket owes by the files it names and, from `PLAN → CODE`
on, by the ones the branch changed. Its entry says which it passed: `"passed": [{"gate": "define",
"reason": "a DOC owes no `change` for the files it names"}]`. `transition.py` writes it, and the hooks
and `daw verify` compute it again and refuse one that differs. No `passed` means that every gate of the edge was owed. An edge that passed a gate the
ticket owes now refuses the next edge and the next move of `block`, and names the phase to go back to.

```json
{ "timestamp": "2026-07-28T14:02:11Z", "from": "CODE", "to": "VERIFY",
  "action": "implementation complete", "ticket": "FEAT-001a", "tier": "FEAT" }
```

`ticket` and `tier` are stamped on **every** entry. Without them the history says a transition
happened but not what it happened *to*, and a log of anonymous moves cannot answer the one question
worth asking six months later: what became of this piece of work.

They also carry weight now. A closeout resets `ticket` to `null`, so **the entry is the only place
the finished ticket's name survives** — which is what lets the session boot work out that a split
PRD has sub-tickets nobody has run yet, without inventing a second place to store it.

**A stamped `ticket` must be the ticket in hand** — the state's value before the write, or after it.
The FSM refuses anything else: an entry free to name any ticket could credit a closeout to work that
never happened. Entries with no `ticket` remain legal so histories written before this stay valid;
what cannot be attributed is treated as unfinished.

---

## Three ways a ticket reaches IDLE

They look identical in the `phase` field and owe completely different things:

| | What it means | Gates owed | Declared as |
|---|---|---|---|
| **Closeout** | The work is finished and handed over | The edge's gates — no `commit` and `pr`, no close | any `action` |
| **Abandon** | The work will never ship | none | `action: "abandon: <reason>"` |
| **Pause** | Set aside, to be resumed | none | `action: "pause: <reason>"` |

Walking away — abandon or pause — is allowed from any phase **except the ones listed in the graph's
`no_walkaway`**, which today means CLOSEOUT. At CLOSEOUT nothing is left to decide, only steps to
finish, so an exit there is a closeout and owes its gates. Without that rule the word `"abandon"`
would be a skeleton key: relabel the exit and ship without a commit or a PR.

**One exception, and it is narrow.** A **pause** at CLOSEOUT is allowed once `commit` and `pr` are
both true. The work is committed, the pull request is open, and what you are waiting for is another
person — refusing there protects nothing and leaves the ticket sitting in CLOSEOUT for two days while
you cannot start anything else, because there is one state per directory. An **abandon** at CLOSEOUT
is still refused, which is what the skeleton key was about, and both gates are read from the state
*before* the write, so the same write cannot grant them and spend them.

**Resuming at CLOSEOUT gives `commit` and `pr` back false.** Days passed: the pull request may have
been closed, the branch may have been force-pushed. A gate already true is never re-asked, so
without this the closeout would be satisfied by evidence earned before the wait. Both questions are
instant — one to git, one to the forge.

```json
{ "timestamp": "…", "from": "DISCOVERY", "to": "IDLE",
  "action": "abandon: the idea does not survive its own cost analysis" }
```

The marker is matched **anchored** — the first word, on its own or before a colon. `"abandonware
cleanup"` is a title, not a decision.

An exit to IDLE that declares none of the three, on an edge the graph does not carry, is refused.
Bailing out is always allowed; doing it silently is not — the history is the audit trail of what
happened to each ticket, and "this was dropped, and why" is exactly the kind of thing worth being
able to read six months later.

### Going back

**Where the graph declares a backward edge, taking it gives up what that phase granted** — and the
graph is the authority for both halves. It is not "always": DEFINE has no way back in any tier, and
FREE and DISCOVERY have none either. Under FEAT: `PLAN→DEFINE` gives up `define`, `CODE→PLAN`
gives up `spec` and `threat`, `VERIFY→CODE` gives up `tests` and `sast`, and `CLOSEOUT→VERIFY` gives
up **`verify`, `commit` and `pr`** — three, because the commit and the pull request describe a world
that moves while you are away. Under a QUICK-FIX opened before the types the two edges are `CODE→DEFINE` (gives up `define`)
and `CLOSEOUT→CODE` (gives up `tests`, `sast`, `commit` and `pr`).

Keeping a gate the edge clears is refused, so a write built from a shorter list than the graph's is
rejected — this paragraph named one gate for `CLOSEOUT→VERIFY` where the graph names three, and the
model that believed it had its write bounced with no idea why. Read `clears` from
the graph the ticket walks rather than from here if the two ever disagree again:
`transition-graph-2.json` for a type, `transition-graph.json` for a ticket opened before.

**Under `step-by-step`, the question comes BEFORE the edge.** A backward edge exists because something
already approved turned out to be wrong — and what there is to ask is never permission to correct
a known defect (that is a rubber stamp; the corrective loop is mandatory everywhere the catalog
describes one, `validation-rules.instructions.md` §2) but the decision that MOTIVATES the
correction: which of two contradicting stacks stands, whether the too-big scope splits, the answer
nobody wrote down. Measured on a live run: the helper took `PLAN→DEFINE` first and asked which
stack should prevail after, so a user answering "neither — drop the ticket" would have answered
into a phase already re-entered and a gate already spent. Where such a decision exists, announce
the reason, put the question to the user, and take the edge WITH their answer in hand. Where
nothing is theirs to decide before the fix — CODE finding a block that names the wrong file has no
question in it, only a correction (`code.instructions.md` § When the spec is the thing that is
wrong) — announce with the flag up and go; inventing a question there is the rubber stamp again.
Under `autopilot` the pause goes away like every other arrow's, and the move is announced with its
reason.

**The lane is enforced, not promised — through a file.** Before taking a backward edge under
`step-by-step`, write its reason to `.daw-work/goback-proposal.txt`, naming the edge and opening with
the lane: `correction: <the defect a validator or review named>`, or `ask: <the question>`. A
`correction:` announces and goes, with the file as its durable record. An `ask:` is held by the
hook until the sealed copy of that exact question matches — which can only be true if it was on
screen before the user answered — so executing the loop first and asking after now bounces instead
of landing (this paragraph alone did not stop it; the fix that introduced it touched only prose,
and a later run took the edge first anyway). Where no turn hook is wired, the gate stands down and
says so here rather than reading as coverage. In both modes what waits at the far end is unchanged:
the corrected artifact re-earning the gate the edge just cleared, from a banner that says where it
came back from — an approval
that does not know it is a re-approval is the same rubber stamp one document later.

**An `ask:` that has to wait is parked (#109).** When the question cannot be answered in this
turn (nobody is there, or the run is headless), record it with
`python3 .daw/scripts/daw.py park <ID> --go-back`: the proposal becomes the ticket's `parked:
go-back` with its digest in the journal, and every forward transition waits. Whoever may approve
it runs `daw.py unpark <ID> --approve` in their own terminal; the go-back gate then takes that
exact proposal (an approval of one question never passes another), as it takes the turn's seal.
**`daw unpark` is a person's command, never yours:** the hook refuses it in the agent's shell,
because an approval the agent could give itself is no approval. Say what is parked, and end the
turn.

**Under `daw run` (#112), every approval is a park.** A headless run's prompt is no person's turn,
so under `step-by-step` the next arrow, a commit and the merge are asked with
`python3 .daw/scripts/daw.py park <ID> --approval arrow|commit|merge` (a commit's or a merge's
proposal written first, as in a session), and the run ends there. `daw unpark <ID> --approve`, run
by the person, writes the turn and the seal those gates read; the next run goes on. Under
`autopilot` only the go-back and the merge wait. A run never chooses or changes `autonomy`.

**`parked` is written by `daw park` and `daw unpark` alone.** A write of the state that clears,
sets or changes it is refused, in-phase or not: the answer has to be journaled. A pause keeps it
(the resume waits for the unpark); only the closeout and an abandon clear it.

**A ticket can wait on another ticket (#154).** `transition.py --write` asks on every forward edge and
prints each reason with the command that removes the link. In a session the edge goes on: tell the
user what the ticket waits on. In a run it is refused: end, saying what it waits on. When the user says that one ticket has to wait for another,
write it with `python3 .daw/scripts/daw.py block <ID> --by <ID>`. **`daw unblock` is a person's command,
never yours:** the hook refuses it in the agent's shell.

**A claim is an event.** `--claim` appends its own history entry — `from == to`, `action:
"claim: <gates>"` — so the audit trail records where every gate was (re-)earned, and after a
corrective edge the replay reads the claim event instead of re-litigating the backward edge. Two
live runs wedged before this existed: the in-phase claim was invisible to history, the backward
edge stayed newest, and the post net condemned the re-earned gate. State that changes without an
event was the defect; the event is the fix. A claim entry in the history is held to the same
standard as an edge — outside the journal-blessed window, every gate it names must have its
receipt on disk, or a hand-written history could launder a gate no validator ever saw.

**A gate is claimed in the phase that owns it, with one exception (#285).** In CODE, VERIFY or CLOSEOUT,
`--claim` takes a gate that an edge the ticket stands on passed and that the ticket owes now, with its
usual receipt and, for `spec`, the impact scan. It sets the gate and adds the event, and nothing else
moves. The event and the gate together say that it was earned: one of them written alone does not.

Stepping out of CODE backwards also clears `block` — you are not implementing one any more.

To go from CLOSEOUT back to DEFINE you take four steps, and each one is a history entry saying why.
That is the record of how far back a review sent you.

**The validator refuses a backward write that still holds those gates**, and that is not tidiness.
Clearing them in the helper alone left a hand-written state able to step back, keep the gates,
rewrite the artifact and step forward again — with no receipt asked for, because evidence is owed
only when a gate is claimed for the *first* time. That is a rewritten PRD laundered through the
pipeline's own recovery path, and it was reachable until this rule existed.

Going back is never a shortcut: it is strictly more expensive than going forward, because everything
from there on has to be earned again against the artifacts as they now are.

**Reaching IDLE resets the ticket:** `tier` back to `null`, `gates` back to `{}`. This is enforced,
not merely expected. Leaving them behind let the NEXT ticket inherit gates the previous one paid
for, and walk the whole pipeline having earned none of them. `history` is the exception — it is the
audit trail, and it only ever grows.

### `autonomy`, and what it does not change

`step-by-step` is the default and is what DAW has always done: every arrow waits for the user.

The mode is shown in the person's language ("paso a paso", "piloto automático") and may be named in
it; the state stores the English name. `daw_state.autonomy_mode` is the one reader of the stored
value: null reads as `step-by-step`, the names before these two are read as their modes for good,
and anything else is refused.

`autopilot` stops asking for the arrows and keeps everything else. It does **not** relax a single
gate: the same eight receipts and answers are required, refused by the same hook, over the same
bytes. What it removes is the confirmation on a transition whose evidence is already on disk —
because asking a person to approve what a receipt already attests is asking them to rubber-stamp,
and a rubber stamp teaches people that approvals mean nothing.

**Three things stop the pipeline in `autopilot` anyway, and they are not configurable:**

1. **A decision nobody wrote down.** A ❌ the script names is a defect to fix; a question that comes
   from missing information is not. Inventing a requirement to clear a check is a worse defect than
   the one it silenced, and that rule does not have a mode.
2. **The corrective loop hitting its ceiling.** `PRD loops`, `Spec loops` and the CODE phase's three
   attempts are the counters; reaching one means the automatic path has been tried and did not
   converge, and the run stops with what it tried in the record.
3. **A corrupt state.** Already true in both modes, for the reasons decision 14 gives.

The CLASSIFY box says these to the person as *a decision nobody wrote down* and *a limit reached*,
and adds what leaves the repository — a merge, a tracker ticket closed — which waits for a person
in both modes because it is not an arrow (orchestrator § Asking). A backward edge is not on that
list: under `autopilot` it is announced with its reason and taken (§ Going back).

Every transition taken without a human carries `"autonomy": "autopilot"` in its history entry (a
ticket opened before these names keeps its old name there, and `history.md` renders it as written:
nothing already recorded is rewritten). Six
months later the record has to distinguish a run somebody watched from one that went through at
three in the morning, and a `history` that reads identically for both is a record that lies by
omission.
