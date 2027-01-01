# How a request flows

You ask for something in plain language. You never invoke a phase by hand.

1. **CLASSIFY** — works out what you are asking for, reads your stack, opens a ticket and a branch.
   *You confirm the classification.*
2. **DEFINE** — the what and the why: the PRD. *Gate: the PRD validates.*
3. **PLAN** — the how, and what could go wrong: the spec and a threat model.
   🔒 *Gate enforced by a hook: no approved spec, no code. Not a convention — a refusal.*
4. **CODE** — implemented block by block, each with its tests. *Gate: suite green, SAST clean.*
5. **VERIFY** — cross-checked by an agent that did **not** write the code, against the PRD and the
   spec, and the verdict written to a report. If it fails, back to CODE. Never patched here.
6. **CLOSEOUT** — CHANGELOG, PR, ticket, closeout.

Every arrow needs your explicit approval — unless you asked for `autopilot` autonomy when the work was
classified, in which case the arrows stop asking and nothing else changes (see *Autopilot*,
below). The machine closes the phase, shows you a summary, and
waits.

**Each phase commits what it produced, as it closes it.** The PRD lands before the spec, the spec
before the code — so the history says what happened in what order instead of asserting it, and a
ticket that gets dropped still leaves its thinking behind on the branch.

The canonical tables — every phase, every type, every gate — are in
[`daw/rules/README.md`](../daw/rules/README.md). This page is the why.

## Not every request deserves all of that

Fixing a typo cannot cost you a PRD. A process that expensive is a process people quietly stop
using. So CLASSIFY says what the work is, a feature, a bug, documents or another task, and what it
owes follows from that and from the files it changes: a question gets an answer, a bug in one file
nobody calls sensitive owes its cause, its test, SAST, the commit and the pull request, and a feature
or a change to how people sign in gets the full run. Nobody estimates its size. An idea that is not
yet a change gets no ticket at all: `/daw-explore` thinks it through without
touching your source or the state, and creates only the tickets you approve, each with notes its
DEFINE starts from. (It replaced the DISCOVERY tier; a DISCOVERY ticket opened before goes on and
closes by its own rules.)

It is asked again each time the work learns more. When the cause or the Spec names a file that asks
for more, the ticket owes more from there on: it is the same ticket, and nobody starts over. Each step
it did not owe is in its history, with the reason.

## And a way of not using any of it

**No product code is written with no ticket open.** That is the promise, and until 0.20.0 it was a
promise the agent kept out of good manners: `IDLE` — where every session starts and where a
repository with nothing open sits — was not covered by the rule that stops source writes. Asked
plainly for a file, an agent classified the request and refused, exactly as the rules say. Told *"no
ticket, just write it"*, it wrote the file, both hooks green, nothing recorded anywhere.

Making that impossible outright would have been the wrong fix. A pipeline you cannot step out of is
one people uninstall, and an uninstalled pipeline enforces nothing at all. The problem was never
that code gets written without gates — it is that it was written **without anybody deciding to**.

So there is a tier for deciding to: **`FREE`**. Classify into it and nothing is asked of the work —
no gates, no artifacts, no reviews — and every session start says, in the first line it prints,
`ESTÁS TRABAJANDO SIN WORKFLOW`, with the way back on the same line. Both ends are transitions, so
the history says when you stepped out and why.

Three things it is not. It is not a way out of a ticket already in flight: no working phase has an
edge into it, and the tier cannot change outside CLASSIFY, so gates already asked for cannot be shed
by relabelling the work. It is not a licence to disarm the pipeline: DAW's own files, the journal and
the state are as sealed in `FREE` as anywhere else. And it is not quiet.

What a repository at rest still writes with nothing open: everything under `docs/`, your context
files, the CHANGELOG, and each tool's wiring — so installing, ejecting, reading and writing documents
never need a ticket. `RATIONALE.md` decision 20 has the reasoning and what it costs.

And you can always **walk away**. Abandon a ticket, or pause it for later, from any phase, owing
nothing — as long as you say which one it is. The one exception is CLOSEOUT, where nothing is left to
decide and only steps remain: an exit there is a closeout and owes its gates, or the word "abandon"
would be a skeleton key. Everywhere else, bailing out is allowed; doing it silently is not, because
the history is what someone reads six months from now to find out why this was dropped.

## About that PRD

Most organisations write the PRD before anyone opens an editor, and DAW does not ask you to write it
twice. It **takes the one you have** — a ticket, a document, a paragraph in a chat — validates it
against the codebase it is about to be built in, and materialises it in the repo next to the code.

That last part is deliberate. An agent cannot read your wiki in the middle of a session, and a
requirement it cannot read is a requirement it will invent. The same goes for everything else the
pipeline produces: the spec, the threat model, the SAST report, the verification report. They live
under `docs/daw/` because that is the only place the agent is certain to find them at the moment it
needs them.

**Where they live is a convention, not a law.** One table defines every artifact path
(`daw/rules/branches.instructions.md`), and a fork that wants them somewhere else changes them there.
If you do mirror them out, generate the mirror and keep the repo as the source of truth. Inverted,
the copy in the repo ages, and the agent builds against a PRD that stopped being true.

What is not negotiable is that work **starts** from one. A feature, a bug, a one-line change: if
nobody can say what "done" means, there is nothing for the pipeline to gate.

## Security is a phase, not a footnote

Two controls, at two moments, each catching what the other cannot:

| Control | Looks at | Phase | Blind to |
|---|---|---|---|
| **Threat modeling** | The design, before it exists | PLAN | Implementation bugs |
| **SAST** | The code, without running it | CODE | Business logic, authorization |

Both produce a **report**, not just a flag — including what you dismissed and why.

There is deliberately no dynamic scan in the pipeline. Running one properly needs a live environment
with credentials and data, which a tool inside your repo cannot honestly promise. A gate that cannot
be satisfied gets marked satisfied anyway, and one gate you can lie to is enough to make every other
gate a suggestion.

## What a gate is actually worth

A gate is a condition the state machine refuses to move past. That refusal is real: the transition is
rejected in code, outside the model, and so is a write of product source from a phase that forbids
it.

What each gate rests on is not uniform, and the difference is graded on purpose:

| Gate | What backs it |
|---|---|
| `define`, `spec`, `threat`, `sast`, `tests`, `verify` | A **receipt** naming that document's current bytes, written only by a validation run with zero FAILs |
| `commit` | **git**, asked directly — tracked changes still in the working tree contradict the claim |
| `pr` | **the forge**, asked through `gh` or `az` — the branch has a pull request or it does not |

None of these can be produced by saying so, and the check runs in the hook, so writing the state by
hand does not get around it. Edit the document after validating and its receipt stops matching: the
hash is of the bytes, not of the filename.

**What they do not attest is that the work is right, and that distinction is the whole design.** DAW
does not scan your code, and runs your tests only through the commands `tests.local` and
`tests.levels` declare (`daw test red|green <block>`, read by the pre hook and VERIFY's F-VER-07), and measures coverage
only from the report that command writes, when `tests.coverage` names it (VERIFY's F-VER-08: the
change's lines against a floor, the total against the merge base). With `tests.levels`
set, each test runs with its level's command and VERIFY's F-VER-09 refuses one not proven there, and F-VER-10 reads the test files against the merge base, running nothing, and refuses a test removed or newly skipped that no criterion asks for. The `tests` receipt says the account of the run
is complete — runner, exact command, counts that add up, failures named, three coverage numbers
against a floor quoted from your project, skips explained. The `sast` receipt says the report judged
every catalogued category and did not declare PASSED above a Critical. **A complete report can still
be a false one.** What it can no longer be is absent, vague or arithmetically impossible — which is
what "the model's record" meant, and what `tests: true` used to be: one word, on a run nobody could
reproduce.

Where the line falls and what the industry calls this ladder is
[`RATIONALE.md` decision 16](RATIONALE.md#16-a-gate-is-an-attestation-and-they-are-not-all-the-same-strength).

---

## Autopilot

Classification records **how much of the run waits for you**, alongside the tier. `autopilot` here
is a mode of DAW, not the autopilot of DiluxOne's GitHub engine: it decides whether DAW's arrows
wait for a person, not who writes the change. Both modes are shown in your language ("paso a paso",
"piloto automático") and stored by their English name; a ticket opened under the names before these
keeps them until it closes.

**`step-by-step`** is the default and is everything above: every arrow asks.

**`autopilot`** stops the arrows asking. Nothing else changes — the same eight gates, the same
receipts, refused by the same hook over the same bytes. What goes away is being asked to approve a
transition whose evidence is already on disk, which is a rubber stamp, and rubber stamps are how
approvals come to mean nothing.

**What it costs:** nobody reads the tables. The receipts still refuse an incomplete PRD, an
unvalidated spec, a SAST report that never judged SSRF, a test run whose numbers do not add up — but
*complete* is not *true*, and the person who would have caught the difference is the one who stepped
out of the loop.

**Three things stop the run in either mode, and they are not configurable:**

1. **A decision nobody wrote down.** A ❌ the script names is a defect to fix; a question born of
   missing information is not. Inventing a requirement to clear a check is a worse defect than the
   one it silenced.
2. **A corrective loop at its ceiling** — `PRD loops`, `Spec loops`, CODE's three attempts.
3. **A corrupt state.**

The box where `autopilot` is chosen says what it still asks: a decision nobody wrote down, a limit
reached, and what leaves the repository, such as a merge. A backward edge is announced with its
reason and taken, not asked.

Every transition taken without a human carries `"autonomy": "autopilot"` in its history entry. A record
that reads the same for a run you watched and one that had nobody to watch it lies by omission.

## Tickets on origin

A ticket's state is on its branch, and every step DAW commits is pushed to origin, never forced.
That push is what serialises machines: if another session moved the branch first, origin rejects
the push, the step stops with the commit origin has instead (its subject and author), the local
commit is undone and nothing is retried. DAW reads that from git's exit status and a re-read of
origin, never from git's message.

**Who works it.** `daw.py take <ID> --session <id>` writes `owner` into the ticket's state
(`who`, the session, the host, the session's process and its start time, when) and pushes it.
Two sessions taking it at once: exactly one push lands, and the other is told who has it. The
owner exists in one place, `state.json` on origin: no label, no other file.

**The heartbeat.** While a session owns a ticket, a background process moves
`refs/daw/heartbeat/<ID>` on origin to a new empty commit, naming the session, every
`tickets.heartbeat-minutes`. It says only whether the owner is alive; the ticket branch gets no
keep-alive commits. It stops when the session's process ends, when origin names another owner,
or at the release.

**The lease and orphans.** A reservation is orphaned when its heartbeat is older than
`tickets.lease-minutes` plus `tickets.clock-tolerance-minutes`, by the clock of the machine that
wants the ticket, so machines are expected to keep their clocks synchronised. On the owner's own
host it is orphaned at once when the session's process is gone or its process id now names
another process (told apart by its start time). `daw.py take` refuses a live owner, naming it and
its last heartbeat however old the last commit is; `daw.py take --orphan <ID>` takes an orphan
over, committing what the worktree left as a checkpoint and recording an `attempt` in the
journal.

**The hooks** refuse a transition or a release by a session that is not the owner, with the
remedies: wait, ask the owner, or take it over once it is orphaned. `daw.py release <ID> --session <S>`, a
pause and the closeout clear `owner` and delete the heartbeat ref.

**The helper checks too.** The hooks guess the ticket and the write from the text of a shell
line, and a second clone without hooks has none, so `transition.py --write` checks the owner
itself: it reads `owner` from origin's branch and, on a ticket somebody owns, refuses a write
that names no `--session` or another session than the owner, before any file, commit or push. A
ticket nobody owns needs no session. A session id is a label, not a secret: this keeps two
cooperating sessions from colliding, it does not authenticate anyone. Under the hooks the
`--session` a command names must be the event's own session; without them, whoever runs the
command chooses to act as that session, as with `daw release --session`. Settings and what origin must
accept: [`docs/INSTALL.md`](INSTALL.md#tickets-on-origin-the-push-the-heartbeat-and-the-lease).

## Where the time went

Every transition names its author and every journal record its moment, so
`python3 .daw/scripts/daw.py report <TICKET>` can say, per phase, how long it
took, how much of it was the agent working and how much waiting for a person,
how each subagent ran, and how often the work went back. What a tool's hooks
cannot see is reported as not measured, never as zero:
[`docs/MEASURING.md`](MEASURING.md).
