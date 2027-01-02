---
name: daw-family-status
description: >
  The initiative's next step across the family, answered from ANY member repo: reads the ticket
  record's parts on the registry branch (or, for an initiative opened before, the index at the
  workspace's origin), asks the forge which children actually merged, and puts exactly one
  verdict on screen — the stale row to correct first, the next repo to walk to with its command,
  the blockers by name, merged and not checked yet, or all-done. A ticket split by part is walked part by part, also in one
  repository. Read-only on every repo. Trigger: /daw-family-status
  [TICKET], in any repo that declares `## Repo family`.
---

# Skill: /daw-family-status

## Description

Standing anywhere in a family, mid-initiative, the question is always the same: "¿cómo sigo?".
This skill is that answer, deterministic and fresh. Its whole engine is `family_next.py` — the
conductor — and the skill adds only what a script cannot: finding the ticket when the user did
not name it, and walking to the repo the verdict points at.

It writes NOTHING, in this repo or any other. When the verdict is a row update, the way back is
`daw.py part <TICKET> <part|repo> --status done` for a ticket whose record holds its parts, or
`family_index_pr.py update-row` for an initiative opened before (its index) — every write
travels through the registry branch or the forge.

## Protocol

1. **Resolve the initiative's ticket.** The user's argument wins. Without one: the standing
   repo's `daw/tickets/<ID>/state.json` ticket, or the parent named in its PRD's family row. Two candidates
   → ask, one line. The ID of a part (`FEAT-009a`) answers for its parent's walk.

2. **Ask the conductor** (script, not memory):

   ```bash
   python3 .daw/scripts/family_next.py --ticket <TICKET>
   ```

   It reads the ticket's record from the registry branch `daw/tickets` (fetched first) and,
   when its rows are the split's repositories, asks the forge for each part's merged pull request
   (`gh` for `owner/repo`, `az` for `org/project/repo`). For an initiative opened before the
   record held its parts, it reads the index from the workspace's **origin/main** (fetched
   first, never a stale local copy) as it always did. A dependency is satisfied by a merge,
   never by another row's recorded status. A record split by part is asked part by part, each by its
   own ticket (`FEAT-009a`) in its repository, so the merge of one never counts as another's. Where the record or index and the forge disagree, the
   forge wins and the row is the bug; a forge that cannot be asked is no verdict, never "not
   merged".

3. **Put the one verdict on screen**, verbatim in meaning:
   - **update** — the record (or index) is behind the forge. Offer the exact command the
     conductor prints: `daw.py part <TICKET> <part|repo> --status done` for a record, which pushes the
     row to the registry branch; `family_index_pr.py update-row … --status done` for a legacy
     index, whose row lands as a workspace PR merged by the one-approve leash. Run it with the
     user's ok.
   - **next** — name the repo and its scope, and offer the move: `cd` to the sibling clone and
     open the child's run THERE (`Implementá mi parte de <TICKET>`). Each repository's own
     state, hooks and gates rule in its own directory. When the conductor also prints the
     `∥ EN PARALELO` block, relay it: those parts may run at the same time, each in its own
     clone — in a tool that cannot orchestrate subprocesses, walk them in the printed order.
     Of a ticket split by part, name the part and its ticket, and open THAT ticket's run
     (`classify.instructions.md` § Step 3). Two parts ready in one repository come with a
     `ticket_worktree.py open` line each: run it, and work each part in its own checkout.
   - **waiting** — every blocker by name, and whose merge each part waits on. Nothing to force;
     the answer is a fact.
   - **unchecked** — every part of a ticket split by part is over, and its PRD was not checked with
     them together: "merged, not checked yet". Name what is missing and its repository, and offer
     the command it prints: `daw.py whole <TICKET>` in each repository it names, on its default
     branch, or `daw.py whole <TICKET> --close` when nothing is missing. Run it with the user's ok.
   - **all-done** — the initiative is ready to close in the workspace.

4. **Never improvise a verdict.** If the script cannot answer (no workspace clone, no index at
   origin/main), its stderr says what is missing and how to get it — relay that, fix that, and
   ask again. A next-step reconstructed from memory is the stall this skill exists to end.
   The conductor itself writes nothing: the commands it prints are offered, never run by it.

## PASS/FAIL criteria
- N/A — this skill is informational; it has no verdict of its own. The conductor's exit code 2
  means "could not answer", never "the initiative is stuck".

## Updating the ticket's state
- NONE. This skill is strictly read-only.

## Language

Write the summary in the language the user is working in.
