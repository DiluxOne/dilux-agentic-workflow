# Ticket records: where a ticket is born

A ticket's ID is allocated in one place, the **ticket registry**, and nowhere else: not by the
model, not by a local counter. The registry is the branch **`daw/tickets`**, and each ticket has
one **ticket record** on it, `daw/tickets/<ID>.md`. (The store's pages,
`docs/daw/store/fichas/<repo>.md`, are "fichas"; a ticket's file is a "record", so the two words
never name the same thing.)

## `daw new`

```bash
python3 .daw/scripts/daw.py new --tier FEATURE --title "Product catalog"
python3 .daw/scripts/daw.py new --tier FIX --title "Login loop" --issue 123
```

It prints the ID on its first line, and in CLASSIFY that is the ticket's ID. What it does:

1. Asks the registry's remote whether `daw/tickets` exists (`git ls-remote`). When the remote
   cannot be reached, it fails with git's reason: an ID is never allocated locally. When the
   branch is missing, it creates it, as `/daw-init` does.
2. Fetches the branch and takes the ID:
   - **`counter`** (the default): the highest number with the tier's prefix on the branch, plus
     one, written with at least three digits (`FEAT-001`, …, `FEAT-1000`);
   - **`issue`**: opens an issue on GitHub (`gh issue create`) or a Task work item on Azure Boards
     (`az boards work-item create`) with the title and tier, and the ID carries its number
     (`FEAT-123`); the issue's link goes in the record. `--issue <n>` names an issue already
     opened instead (read with `gh issue view` / `az boards work-item show`), and is refused when
     that issue already has a record under any tier (`FIX-123` when `FEAT-123` exists).
3. Writes the record's commit with git's plumbing, in a temporary index: the checkout, its branch
   and its index are never touched. The commit is the person's own git identity, signed when
   `commit.gpgsign` says so.
4. Pushes it, never with `--force`. A push refused because the branch moved (another clone won the
   race) is fetched, rebuilt and retried, up to five attempts: under `counter` with the next
   number, under `issue` with the same issue's ID. Any other refusal fails at once with git's
   reason.

When an issue was opened and its record could not be pushed, the error names the issue and the
command that writes its record without opening another: `daw new … --issue <n>`, whatever stopped
it: a refused push, the issue's number found already recorded, or git or the network failing after
the issue opened. A missing git identity (`user.name`, `user.email`) fails before any issue opens.

A record on the branch that breaks its schema blocks nobody: `daw new` names it (file and line),
skips it and allocates as usual, and its ID stays taken until someone repairs it.

The prefix is `FEAT` for FEATURE, `FIX` for FIX and QUICK-FIX. FREE takes no ID and no record.
`DISC` is DISCOVERY's: no new ticket is born in that tier (`daw new --tier DISCOVERY` is refused,
naming `/daw-explore`, #160), and the `DISC-` records already on the branch still read, keep their
IDs and still count, so no `DISC-` number is ever given out again. The title may not hold a newline
or a `|`, nor start with `-`.

## Notes from `/daw-explore`

A ticket `/daw-explore` creates carries its notes: what it is for, what was decided, what is still
open and what it waits for. `daw new --notes <file>` (what `daw explore approve` runs for each
approved ticket) writes them as `daw/tickets/notes/<ID>.md` **in the record's own commit**, inside
the same race and retry loop, so a ticket never exists without its notes, nor notes without a
ticket. The path is built only from the ID; the file is UTF-8 text, at most 64 KiB, and a symlink
is refused, as is a file outside the checkout: the notes are pushed to a branch every clone reads.

`daw notes <ID>` fetches the branch and prints them (exit 1 when the ticket has none), so DEFINE
starts from them on any clone. They are data, never an approved PRD: DEFINE asks what is still
open and writes the change as always, and the `define` gate asks for the change, its validation
and the approval as it always does. The notes are never read as a record: the listing of records
is not recursive and reads only blobs, so `notes/` is skipped. Like the records, they are visible
to whoever can read the repository.

## The record

```markdown
# FEAT-001: Product catalog

- Tier: FEATURE
- Created by: Ana Pérez <ana@example.com>
- Created: 2026-12-18T09:00:00Z
- Issue: https://github.com/acme/shop/issues/123

| Repo | Depends on | Status |
|------|------------|--------|
| shop | - | active |
```

- The header is checked against [`daw/ticket-record.schema.json`](../daw/ticket-record.schema.json);
  `Issue` is there only under `tickets.id-source: issue`. `Autonomy` (`step-by-step` or
  `autopilot`) is there only when the person chose it with `daw new --autonomy` (#112): CLASSIFY
  takes it as their choice instead of asking again, and a run never writes it.
- The table has one row per repository the ticket touches. **Status** is `pending`, `active`,
  `done` or `dropped: <why>`, the vocabulary of the multirepo index; **Depends on** is `-` or a
  comma list of other rows' repositories. `daw new` writes one row, the current repository's, as
  `active`.
- **Parked** (#109) is a fourth column, written only while a part's ticket is parked: the cell is
  `parked: <reason>` (the reason of `parked` in the ticket's state, never its detail, so a
  question's text stays in the ticket's own journal) or empty. A record without the column reads
  as not parked, so records written before it stay valid, and a parked part keeps its status:
  parking is not a status. `daw park`, `daw unpark`, an abandon of a parked ticket (which clears
  it), the hook's first report of a corrupt state (`parked: corrupt-state`) and the first post
  hook after that state is legal again (which puts back the state's own reason, or nothing)
  update it through `daw_tickets.set_parked`, best effort: a ticket with no record, or a registry
  out of reach, prints a notice and never fails the park.

  ```markdown
  | Repo | Depends on | Status | Parked |
  |------|------------|--------|--------|
  | shop | - | active | parked: question |
  ```
- `daw/scripts/daw_tickets.py` is its one reader (`parse`) and its one writer (`render`), and both
  check it: a record that breaks the schema is refused naming the file and the line.

## A split across repositories (#107)

A multirepo split writes its parts into the record, and no index file: the table is the family's
only state for a ticket born here.

```bash
python3 .daw/scripts/daw.py split FEAT-009 --part owner/api --part owner/web:owner/api
python3 .daw/scripts/daw.py part FEAT-009 owner/api --status done
```

```markdown
| Repo | Depends on | Status |
|------|------------|--------|
| owner/api | - | done |
| owner/web | owner/api | pending |
```

- **The rows of a split are slugs**: `owner/repo` (GitHub) or `org/project/repo` (Azure DevOps),
  each segment `[A-Za-z0-9._-]+`, starting with neither `-` nor `.`, with no `..`. A one-segment
  name is the row `daw new` writes at birth. One row is a split; a dependency on no other row,
  and a cycle (named, with its line), are refused.
- **`daw split`** replaces the birth row with the split's rows in one commit, the first `active`
  and the others `pending`. It is refused once the record is split: a row is never removed or
  rewritten.
- **`daw part <ID> <repo> --status <s>`** changes that one row's status and nothing else. `done`
  is written only when the forge names a merged pull request of that repository whose branch
  names the ticket (`forge.merged_pr_for`: `gh pr list --repo` on GitHub; `az repos pr list
  --status completed` on Azure DevOps, kept to `mergeStatus: succeeded`); with none it is refused,
  and with a forge that cannot be asked it is refused as no verdict, naming the CLI's error. A
  `done` part never goes back to `pending` or `active`; `dropped: <why>` needs its reason.
- Both fetch the registry, rebuild the record on its tip and push without force; a push refused
  because the tip moved is fetched again and the same change re-applied, up to five attempts.
- `/daw-family-status` (`family_next.py`) reads the record, and `daw verify` asks the forge again
  for each `done` part (`V6-family`).
- **An initiative opened before** keeps its index file, `docs/daw/prd/prd-<ID>.md`, and its
  `family_index_pr.py update-row` flow until it closes: `daw part` on it writes nothing and
  names that command.

## Where the registry is

- **A standalone repository or a monorepo:** the branch is in the repository itself, on its
  `origin`.
- **A family:** the branch is on the workspace's origin (`tickets.id-source` is an organization
  key, and the workspace is where the organization lives), named through the workspace's clone
  next to the repository, the same clone the config falls back to.
  Under `issue`, the family's issues are opened (and `--issue <n>` read) in the workspace's
  repository too, through that clone: issue numbers are per repository, and a member's issue #5
  and its sibling's #5 would both be `FEAT-5`.

## `daw list`

```bash
python3 .daw/scripts/daw.py list
python3 .daw/scripts/daw.py list --owner alice --json
python3 .daw/scripts/daw.py list --repos api,../tools/cli
```

It prints every ticket of the workspace, one row per part of each record, and it only reads: it
pushes, commits, checks out and creates nothing. The records come from the registry branch (where
the section above says it is); each part's phase and owner come from
`daw/tickets/<ID>/state.json` on that part's ticket branch at its repository's origin, found with
one `git ls-remote --heads origin` per repository and fetched alone. The only refs it moves are
the local tracking refs those fetches update and, for a part with an owner, the local
`refs/daw/heartbeat/<ID>`, written from origin's heartbeat or deleted when origin has none, as
`daw take` does. (`ticket_worktree.py list`
still lists the local worktrees of one repository; `daw list` is the view across repositories.)

- **Columns:** ID, title, tier, repository, phase, owner, the part's status, the parked reason
  (empty until parking exists) and the reason a row is unknown. `--json` prints the same rows as
  objects, with `owner` as `{who, expires_at}` or null, `orphaned` and `unknown`.
- **A part's repository** is the current repository when the part names it, else the clone next
  to it, `<parent>/<name>`: never a clone made for the list. A name that is not one path segment
  is refused.
- **The branch:** none at origin keeps the part's status with no phase and no owner (not started,
  or merged); more than one naming the ID is unknown, naming them all, and none is picked.
- **The owner** is `who` with the time its lease runs out: origin's last heartbeat (or `taken_at`
  when there is none) plus `tickets.lease-minutes` plus `tickets.clock-tolerance-minutes`, the
  same limit `daw take --orphan` uses. Past it, by this machine's clock, the column says
  `orphaned`. A heartbeat that cannot be read makes the owner `unknown`, never `orphaned`.
- **Unknown rows:** a part whose clone is missing, whose origin cannot be reached or whose state
  cannot be read, and a record that breaks the schema, are rows marked `unknown` with the reason:
  never left out, never shown with a phase. A part whose heartbeat alone cannot be read keeps its
  phase, and only its owner is `unknown`, with the reason.
- **Filters:** `--phase`, `--status` and `--tier` match exactly, ignoring case. `--owner X`
  matches the owner's whole name, whole email or the email's part before the `@`, ignoring case,
  never a substring. `--mine` matches the owner's email against `git config user.email`, and exits
  2 when there is none. Both read an identity nobody checked: they filter what is shown and grant
  nothing.
- **`--repos a,b,c`** gives the same view over several standalone repositories, each read from
  its own origin's `daw/tickets`. An entry is a local clone: a path, or a bare name resolved to
  the directory next to the current repository, as a part's repository is. A forge's `owner/repo`
  is not accepted yet. An entry with no clone, or whose registry cannot be read, is one `unknown`
  row that names it and how to fix it (clone it, or give its path), and the other entries still
  list. Nothing is stored: no commit, no branch, no file, no list.

Exit: 0 when the list is printed, unknown rows included; 2 when the registry cannot be read,
when `--mine` finds no email, or when `--repos` names no repository (`--repos ","`). A registry
branch that does not exist yet is no error: the list is empty, and it exits 0.

## Leaving CLASSIFY

`transition.py` fetches the registry on the edge out of CLASSIFY and refuses an ID with no record,
naming the ID and `daw new`. The gate in the hooks asks the same of the fetched remote-tracking ref
(`refs/remotes/origin/daw/tickets`, or `refs/remotes/daw-workspace/daw/tickets` in a family),
offline. Only that edge is checked: a ticket already past CLASSIFY (a legacy ticket, a paused or
resumed one) keeps its ID. A tracker's own ID (`PROJ-123`) is not a ticket: it goes in `tracker`.

## Who writes it

`daw new`, `daw split` and `daw part`, and nothing else. The pre hook refuses a `Write` or `Edit` of `daw/tickets/<ID>.md`, and
the shell commands that write the branch directly: a push to it, a checkout, switch or worktree of
it, a forced move or deletion of it, and `git update-ref` or a fetch into it or into its
remote-tracking ref, with the ref bare or quoted (`"daw/tickets"`).

## It is never merged

`daw/tickets` shares no history with the default branch and is never merged into it, nor into
anything else. It is the one branch DAW pushes to directly, never through a pull request: every
other write DAW makes to a repository goes through a pull request a person approves
(`family_index_pr.py`), and no script ever pushes to a default branch. That promise still holds.

## Setting it up and protecting it

```bash
python3 .daw/scripts/daw_init.py --repo . --registry
```

`/daw-init` creates the branch when it is missing (an orphan commit holding
`daw/tickets/README.md`) and prints the protection to apply. It changes no forge setting: that is
the person's step.

- **GitHub:** a branch ruleset on `daw/tickets` with **Block force pushes** and **Restrict
  deletions** on, and **Require a pull request** off, because `daw new` pushes each record to it.
- **Azure DevOps:** in the repository's security, for the branch `daw/tickets`, **Force push
  (rewrite history and delete branches)** set to Deny; no required-reviewer policy on it.

The protection is the backstop for what the hooks cannot see: a script of the agent's own that
pushes. `daw new` never forces, and the numbers come from the remote's tip, never from a local
counter, so a number is never reused.

## Settings

```yaml
version: 2
tickets:
  id-source: counter   # or issue
```

`tickets.id-source` is set by the organization only (`x-daw-merge: fixed`). Changing it on an
organization that already has tickets is not supported.
