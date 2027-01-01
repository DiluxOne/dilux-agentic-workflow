---
applyTo: '**'
version: 2.13.0
---

# Phase 5: CLOSEOUT (Commit, PR and Closeout)

**Goal:** close out what the earlier phases already committed — the CHANGELOG, the PR, the tracker
and the ticket itself.

> Each phase commits its own artifacts as it closes them (the PRD in DEFINE, the spec and the threat
> model in PLAN, code and tests in CODE). By the time you get here, the branch already holds the
> whole trail; CLOSEOUT commits what is left.

Read the state's `tier` to determine your behavior.

> **The change is applied already (`specs: "daw"` in the state).** The edge into this phase applied
> the ticket's OpenSpec change to `openspec/specs/`, moved it to
> `openspec/changes/archive/<date>-<name>/`, wrote `receipts/specs-applied.json` and staged those
> paths. Never run `openspec archive`, and never edit those files by hand: they go in this phase's
> commit as they are, with the code and the CHANGELOG. If the edge refused, nothing was written and
> its message names the file or the requirement: a change that does not apply is corrected in DEFINE,
> through the return edges. A scenario whose test does not exist is refused too, by its name and its
> `<file>::<name>`: write the test in CODE, or correct the line in PLAN. Going back to VERIFY takes the step back. A ticket with no `specs` was
> classified before: its change stays open, and the user archives it after the merge.
>
> **A BUG with no change, and a QUICK-FIX opened before, leaves `openspec/specs/` as it is.** The edge writes why in
> `receipts/specs-applied.json`, from the approved document's `**Described behaviour:** unchanged —
> <why>`, and prints it. It refuses when a description was edited by hand, committed or not, naming
> the file and the command that puts it back: a BUG that alters what is described goes back to
> DEFINE and writes it as an OpenSpec change. Never edit a description to make the edge pass.

---

## Mandatory Sequence — CLOSEOUT Gates

**EVERY step is blocking. Resetting to IDLE without completing ALL the gates is FORBIDDEN.**

| # | Step | Gate | Mandatory |
|---|------|------|-----------|
| 1 | CHANGELOG | — | Yes |
| 2 | `daw-commit` | `commit` | Yes |
| 3 | `daw-create-pr` | `pr` | Yes |
| 4 | Integration — where does this branch land? | — | Yes. A mandatory step, not a gate: whether anyone merges depends on people and pipelines outside this repo |
| 5 | Tracker update | — | If there is a tracker ticket. A mandatory step, not a gate: it depends on a system outside the repo, and the graph carries no `tracker` condition |
| 6 | Closeout + IDLE | — | Yes |

**Non-negotiable rule:** you cannot run step N+1 without having completed step N. You cannot reset
to IDLE without going through step 6 — and that is enforced by the FSM, not just written here:
`CLOSEOUT → IDLE` is a declared edge requiring the `commit` and `pr` gates. Abandoning a ticket from
an earlier phase is always allowed; abandoning from CLOSEOUT is not, because at this point there is
nothing left to decide, only steps to finish.

**The PR is mandatory for every tier** — but "mandatory" means *the step gets resolved in front of
the user*, not *a PR always exists*. If the repo has no remote, no `gh`, or is not on GitHub,
`daw-create-pr` says so, offers the options, and records the outcome. What it must never do is skip
the step in silence.

---

## Step 1: Update the CHANGELOG

1. Check whether `CHANGELOG.md` exists at the project root.
2. If it exists → add an entry under the current version or "Unreleased":
   - Format: `- [ticket] [short description of the change]`
   - Group by type: Added, Changed, Fixed, Removed (following Keep a Changelog).
3. If it does not exist → propose creating it to the user.

---

## Step 2: Commit

1. Run `daw-commit` following the conventions in `.daw/rules/commits.instructions.md`.
   - The message includes the `ticket` and the gitmoji for its type.
   - BUG → the fix prefix. DOC → `docs:`.
   - FEAT and TASK → `feat:`, `refactor:`, `chore:` or whichever applies.
   - Include the CHANGELOG changes in the same commit.
   - Include everything DAW staged under `openspec/` (`specs: "daw"`): the descriptions and the
     archived change go in this same commit, and nobody is asked which of them. The `commit` gate
     refuses while anything under `openspec/` is uncommitted, new files included.
   - **If the working tree is clean** — everything was already committed by the earlier phases —
     the `commit` gate is satisfied by the commits already on the branch. Verify them with
     `git log main..HEAD --oneline` and show them to the user. **Never create an empty commit just
     to tick the gate:** the gate asks for the work to be on the record, not for one more commit.
2. Ask the user to confirm before running the commit.
3. If the user asks for changes to the message → adjust and ask for confirmation again.

---

## Step 3: Pull Request (MANDATORY)

**First, the drift** (checkpoint 3 of "Staying current" in `.daw/rules/branches.instructions.md`). If
the user takes the default branch now and the state has `specs: "daw"`, run
`python3 .daw/scripts/daw.py specs apply` right after, and before `git merge --continue` in a merge
that stopped: it applies this ticket's change again over what the other tickets wrote, updates the
receipt and stages both. Commit what it staged before the pull request.

- **After the pull request is open** it writes only `openspec/specs/`: commit only that, and push.
- **Exit 2 with two versions of a requirement:** nothing was written. `git merge --abort` if a merge
  is open, go back to DEFINE through the return edges, take the default branch there, write the
  requirement over the text that is there now, and have it approved again. A closed ticket has no
  edge back: the correction is a new ticket. Never settle a description by hand.

1. Run `daw-create-pr`. **It checks first whether this repo can host a PR** (remote, `gh`,
   authentication). If it cannot, it reports why and offers the options — it does not fail silently
   and does not leave the ticket stranded in CLOSEOUT.
   - The title includes the `ticket`.
   - The body includes:
     - A link to the spec/fix-plan (derived path: `docs/daw/specs/spec-{ticket}.md` or
       `docs/daw/specs/fix-{ticket}.md`).
     - A link to the PRD if there is one (derived path: `docs/daw/prd/prd-{ticket}.md`).
     - A summary of the changes.
     - For BUG: the root cause, from `docs/daw/specs/rca-{ticket}.md`.
   - The PR is created **ready for review, not a draft**: every gate is green by now, and step 4
     immediately asks whether this PR waits for feedback or merges — a draft can do neither.
2. Ask the user to confirm before creating the PR.
3. Add the `pr` gate to the state's `gates`.

---

## Step 4: Integration — where does this branch land? (MANDATORY)

A closed ticket whose branch never reaches the base branch is work that exists and that nobody can
build on. It shows up one ticket later: the next sub-ticket branches off a base that does not have
its predecessor's code, and someone has to work that out by hand.

**Before deciding, measure the drift** (checkpoint 3 of "Staying current" in
`.daw/rules/branches.instructions.md`): `git fetch origin` and
`git rev-list --count HEAD..origin/{base}`. A branch that is far behind should be updated before it
merges, not after.

Then resolve, out loud:

```
┌─────────────────────────────────────────────────────────┐
│  CLOSEOUT — Integration                                  │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  Branch: [branch]                                        │
│  Base:   [base] — [N commits ahead of this branch]       │
│  PR:     [url or "none"]                                 │
│                                                          │
│  Every gate is green. Are you waiting for feedback on    │
│  this PR, or do we merge it into [base] now?             │
│    1. Waiting for feedback — it merges when reviewers    │
│       approve it; nothing else to do now                 │
│    2. Merge it now (gh pr merge — gated: the merge       │
│       proposal below, then your answer)                  │
│    3. Leave the branch; the next ticket branches off it  │
│    4. Leave it — you will handle the integration         │
│                                                          │
└─────────────────────────────────────────────────────────┘
```

- **Option 2** → merge only after the user confirms **with a message**, and never force. Choosing
  the destination may go through the picker — that is a content decision — but EXECUTING the merge
  is the one act in this pipeline that leaves the repository and that nobody here can revert, and
  the hook that holds it counts the user's messages, which no picker answer moves. The sequence is
  fixed: write `merge PR #<n> into <base>` with the PR's title to `.daw-work/merge-proposal.txt`,
  show it, END YOUR TURN with the banner, and run `gh pr merge` only after their answer — the hook
  refuses it otherwise, in `step-by-step` AND in `autopilot` alike. If it conflicts, stop and hand it
  back: a conflict resolved by an agent nobody is watching is worse than a conflict.
- **Option 3** → this is the honest answer for a chain of sub-tickets in a repo with no PR flow. Say
  it plainly, because the next ticket's branch check reads it as its base.

**The answer is recorded in the closeout summary and — for a sub-ticket — in the parent PRD's
index.** Recording it is the whole point: no gate can verify WHO merged at the forge, but the hook
above does verify that a person saw and answered for this merge — and nobody should have to guess
afterwards whether anyone did.

**If this tree is a ticket worktree** (its directory name carries `--wt-`), the merge is also the
moment to offer its removal: `python3 .daw/scripts/ticket_worktree.py close --ticket <TICKET>` —
it asks the forge for the MERGED PR itself and refuses on anyone's word alone, and it never
removes a tree with uncommitted work. Offer, not execute: deleting a working directory is the
user's call.

---

## Step 5: Tracker Update

If there is an associated tracker ticket (check the state's `tracker`):

1. Propose a transition for the ticket in the tracker per `.daw/rules/tracker.instructions.md`:
   - BUG → propose transitioning to "Done" or "Resolved".
   - FEAT, DOC and TASK → propose transitioning to "Done" or "In Review".
2. Propose a closing comment with:
   - A reference to the commit/PR.
   - A reference to the spec/fix-plan.
   - A summary of what was implemented.
3. Ask the user to confirm before taking any action in the tracker.
4. If there is no direct tracker integration → show the proposed text so the user can paste it
   manually.

If there is no tracker ticket:
- Report: "No tracker ticket associated. Continuing to closeout."

---

## Step 6: Closeout

**Precondition:** verify that ALL the mandatory CLOSEOUT gates are present in
the state's `gates`: `commit` and `pr`. If any is missing → STOP and complete the corresponding step.

**And the `Integration` line below must not be blank.** It is not a gate — the FSM cannot see
whether anyone merged anything — so what keeps it honest is that the closeout does not get presented
without it. If you cannot fill it in, step 4 did not happen; go back and do it.

Closing the ticket (`--to IDLE`) also frees it: `owner` becomes null on origin and the
heartbeat ref `refs/daw/heartbeat/<ID>` is deleted. After the `pr` claim this is the one commit DAW
still makes, the committed state with `owner` null and nothing else.

Present the final summary:

```
┌─────────────────────────────────────────────────────────┐
│  CLOSEOUT — Closeout                                     │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  Ticket: [ticket] — [title]                              │
│  Tier: [tier]                                            │
│  Commit: [short hash]                                    │
│  Described behaviour: [BUG and QUICK-FIX: "unchanged —   │
│                <why>", as transition.py printed it, or   │
│                the change it applied]                     │
│  PR: [url or "not created"]                              │
│  Integration: [merged into X | on the PR | next ticket   │
│                branches off this one | left to you]      │
│  Tracker: [updated status or "no ticket"]                │
│                                                          │
│  Do you confirm closing this ticket?                     │
└─────────────────────────────────────────────────────────┘
```

> **Under `autonomy: "autopilot"` this arrow does not wait.** The state is still
> written, the gates are still owed and still refused by the hook, and the
> closing box is still shown — what goes away is the pause for a confirmation of
> something a receipt already attests. Three things stop the run anyway, in
> either mode: a decision nobody wrote down, a corrective loop at its ceiling,
> and a corrupt state. See `.daw/orchestrator.md` § Autonomy.

Only after the user confirms:

1. **If this was a sub-ticket of a split PRD** (`docs/daw/prd/prd-{PARENT}.md` exists and indexes
   it): update that index — this sub-ticket's row to `done`, with the integration answer from step 4
   beside it, and the next one in the order to `active`. **Then re-validate it**
   (`python3 .daw/scripts/validate_prd.py docs/daw/prd/prd-{PARENT}.md --tier <parent tier>`): the
   edit just changed the index's bytes, and its receipt is a digest of them — skipped, the parent
   PRD is left as the one validated artifact whose receipt no longer matches the disk, and the next
   sub-ticket opens on evidence a forensic pass flags as stale (measured on a live run's audit).
   Commit index and re-validation with the CHANGELOG. The index is the human-readable half of
   "what is left"; the machine derives the same thing from the history, and the two should not be
   allowed to disagree.
   **Then push the branch.** Any commit made here was born AFTER the PR: without a push the PR
   never shows it, and the ticket closes with work its reviewer cannot see — measured live, a
   closeout left its own index commit stranded on the machine and the branch a commit ahead of the
   PR it had just presented. If there is no remote, say so; if the push fails, say so and stop —
   IDLE can wait one push.
2. Add an entry to `history`: transition CLOSEOUT → IDLE, **stamped with this `ticket` and `tier`**
   (see `.daw/rules/state.instructions.md`). The reset on the next line wipes `ticket`, so this
   entry is where the finished ticket's name survives — and what stops the session boot from
   offering work that is already done.
3. Take the edge to IDLE with `transition.py --write --session <id>` (the ticket is still taken, and
   only its owner's session writes it; it resets the header; see
   `.daw/rules/state.instructions.md`). **`history` is NOT reset** — it is preserved as an audit
   log. The pull request is open, so DAW no longer commits its folder: the closing record stays in
   the working tree and the local journal, and the head the reviewers saw does not move.
4. Report: "Ticket completed. System back to IDLE." If sub-tickets remain, name them.

---

**FORBIDDEN in this phase:**
- Writing new code
- Modifying the PRD
- Modifying the spec/fix-plan
- Running tests
- Merging PRs without the user's approval
- Closing tracker tickets without the user's approval
