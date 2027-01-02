# Ticket records: where a ticket is born

A ticket's ID is allocated in one place, the **ticket registry**, and nowhere else: not by the
model, not by a local counter. The registry is the branch **`daw/tickets`**, and each ticket has
one **ticket record** on it, `daw/tickets/<ID>.md`. (The store's pages,
`docs/daw/store/fichas/<repo>.md`, are "fichas"; a ticket's file is a "record", so the two words
never name the same thing.)

## `daw new`

```bash
python3 .daw/scripts/daw.py new --type FEAT --title "Product catalog"
python3 .daw/scripts/daw.py new --title "Login loop" --issue 123      # the issue says the type
```

It prints the ID on its first line, and in CLASSIFY that is the ticket's ID. What it does:

1. Asks the registry's remote whether `daw/tickets` exists (`git ls-remote`). When the remote
   cannot be reached, it fails with git's reason: an ID is never allocated locally. When the
   branch is missing, it creates it, as `/daw-init` does.
2. Fetches the branch and takes the ID:
   - **`counter`** (the default): the highest number with the type's prefix on the branch, plus
     one, written with at least three digits (`FEAT-001`, …, `FEAT-1000`);
   - **`issue`**: opens an issue on GitHub (`gh issue create`) or a Task work item on Azure Boards
     (`az boards work-item create`) with the title and the type, and the ID carries its number
     (`FEAT-123`); the issue's link goes in the record. `--issue <n>` names an issue already
     opened instead (read with `gh issue view` / `az boards work-item show`), and is refused when
     that issue already has a record under any type (`FIX-123` when `FEAT-123` exists). **The
     ticket takes the issue's type**, below.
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

A ticket is opened with a type, `--type <FEAT|BUG|DOC|TASK>` (`--tier` is another name of the same
flag). The prefix is `FEAT`, `FIX` for a BUG, `DOC` and `TASK`. FREE takes no ID and no record.
FEATURE, FIX and QUICK-FIX open no ticket any more (#261): each is refused, naming the type that
replaces it, and the records written with one still read, with their IDs. They share the prefixes and
their counters, so no ID is given twice.

With `--issue`, `--type` may be left out, and only there: the ticket takes the type the issue has on
the forge.

| On the forge, in any case | The ticket |
|---|---|
| Bug | `BUG` |
| Feature, User Story, Product Backlog Item, Requirement | `FEAT` |
| Docs, Documentation | `DOC` |
| Task | `TASK`; on Azure DevOps it says nothing, because `daw new` opens every item there as a Task |

- A `--type` the issue contradicts is refused, naming both, before anything is written: change the
  issue's type, or leave the flag out.
- An issue with no type, or with a name that is not in the table, needs `--type`, and it is taken.
- A type that could not be read stops the command with the reason; it is never taken for "no type".

On GitHub this is one more question, `gh api repos/<owner>/<repo>/issues/<n>`; on Azure DevOps it is
in the answer `daw new` already had.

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

- Tier: FEAT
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
  takes it as their choice instead of asking again, and a run never writes it. `Blocked by` is
  there only while the ticket waits on another one
  ([below](#a-ticket-that-waits-on-another-154)).
- The table has one row per repository the ticket touches, or one per part once it is split
  ([below](#a-ticket-split-by-part-156)). **Status** is `pending`, `active`,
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

## A ticket split by part (#156)

A PRD too big for one ticket, or whose work is in several repositories, is split in parts. Each part
is a ticket of its own, the ID and a letter (`FEAT-009a`), and takes some of the PRD's criteria under
the numbers they have there.

```bash
python3 .daw/scripts/daw.py split FEAT-009 --from .daw-work/plan.json --check
python3 .daw/scripts/daw.py split FEAT-009 --from .daw-work/plan.json
python3 .daw/scripts/daw.py notes FEAT-009a
python3 .daw/scripts/daw.py part FEAT-009 a --status done
```

### When a ticket is split

In DEFINE, once, with the approval of its PRD. A FEATURE, FEAT, DOC or TASK is too big for one ticket
when its PRD has more criteria than `split.criteria` or touches more modules than `split.modules`
([INSTALL.md](INSTALL.md#how-big-a-ticket-may-be-splitcriteria-and-splitmodules)). Its proposal says the
modules in one line of its Impact, and `validate_prd.py` fails a change in DEFINE without it (`F-PRD-08`)
and names the limits passed (`W-PRD-06`):

```markdown
## Impact
- Affected specs: catalog, orders
- Modules: catalog, orders, mail, stock
```

- **A person sees the split in the box that approves the PRD**: what `daw split --check` prints, with the
  limits passed. One question takes both. They may correct it, and the box is shown again.
- **Or they keep the ticket whole**, and say why:

  ```bash
  python3 .daw/scripts/daw.py split FEAT-009 --keep "the catalog and its orders go live on one day"
  ```

  It writes `- Kept whole: <why>` in the Impact and a `kept` record in the ticket's journal, and pushes
  nothing. Validate the change again after it. It is refused in a run, outside DEFINE, for a part, for a
  ticket already split, for one under both limits, with no change, and with a reason that is empty or
  holds a `|` or a newline. The line written by hand counts for nothing: the journal is asked.
- **A run splits alone** ([HEADLESS.md](HEADLESS.md#daw-run)), and the record says `headless` and why.
- **The edge DEFINE to PLAN is refused**, by the helper and by the hook, until one of the two is there. So
  it is when the modules are not said or the limits cannot be read. The size holds no pause and no abandon.
- **Once split, the parent is paused** with the action `daw split` prints, `pause: split into FEAT-009a,
  FEAT-009b`. That action is refused while the record does not hold the split.

### The plan and the record

**The plan** is a JSON file:

```json
{"why": "the API ships before its page",
 "parts": [
   {"part": "a", "repo": "owner/shop", "criteria": ["AC-01", "AC-02"], "depends": [], "uses": [],
    "ships": "the catalog, as an API", "reason": "the catalog and its search ship together"},
   {"part": "b", "repo": "owner/shop", "criteria": ["AC-03"], "depends": ["a"], "uses": ["catalog api"],
    "ships": "the page that lists it"}],
 "contracts": [
   {"name": "catalog api", "shape": "GET /catalog -> [{id, name}]", "owner": "a",
    "test": "tests/test_catalog.py::test_shape"}],
 "flow": {"part": "b", "test": "tests/test_shop.py::test_buy"}}
```

Every key but `reason` is required, `contracts`, `depends` and `uses` as an empty list when there is
nothing to say, and `flow` except in a `DOC-` ticket. The file is inside the checkout, at most 64 KiB, and one the
repository publishes or one of `.daw-work/`: what it says goes to a branch every clone reads. No text
holds a `|`, a newline or a control character, because each one becomes a cell of the record.

**`flow` is the test of the whole flow**: it walks what every part ships, which the criteria of no part
ask for, because parts whose own tests pass may still not fit together. The last part carries it, the one
that waits, directly or through others, on every other, so nothing merges after it. `daw whole` runs it
with the parts [together](#when-the-parts-are-together).

**`daw split` refuses**, naming the fault and pushing nothing: a criterion of the PRD in no
part or in two, or one the PRD does not have; no `flow`, or one carried by a part that does not wait on
every other, which it names; fewer than two parts, or letters that are not `a`, `b`,
`c`… in order; a dependency on no other part, or a cycle; the use of something no contract offers, or a
contract whose owner is not a part; a repository that is not a slug; and a part with more criteria than
`split.criteria` ([INSTALL.md](INSTALL.md#how-big-a-ticket-may-be-splitcriteria-and-splitmodules)) with no
`reason`.
`--check` runs the same checks and prints the split without writing it. A split is written once.

**The record** it writes, in one commit:

```markdown
- Criteria: 3
- Split: approved: the API ships before its page
- Flow: b: tests/test_shop.py::test_buy

| Part | Repo | Ticket | Criteria | Depends on | Status |
|------|------|--------|----------|------------|--------|
| a | owner/shop | FEAT-009a | AC-01, AC-02 | - | active |
| b | owner/shop | FEAT-009b | AC-03 | a | pending |

## Contracts

| Contract | Shape | Owner | Test | Used by |
|----------|-------|-------|------|---------|
| catalog api | GET /catalog -> [{id, name}] | a | tests/test_catalog.py::test_shape | b |

## Reasons

| About | Reason | By |
|-------|--------|----|
| a | the catalog and its search ship together | Ana Pérez <ana@example.com> |
```

- **`Criteria`** is how many the PRD has: those of the parts, and any `## Reasons` names as dropped, add
  up to it. **`Split`** says how it was approved and why it was made: `headless` in a run, `autopilot`
  when the ticket is in that mode, else `approved`. It is a record, never a gate.
- **`Flow`** is the part that carries the test of the whole flow, and that test. The part is there, was not
  dropped and takes a criterion, and a record that says otherwise is refused. One split before this has no
  such line, and is checked and closed by its criteria alone.
- **`Status`** and **`Parked`** are those of every record. The first part that waits on no other is born
  `active`. `## Contracts`, `## Reasons` and `## Whole` are there only with something in them, in that
  order. `## Whole` and the lines `Opened by the check`, `Stopped` and `Closed` are `daw whole`'s,
  [below](#when-the-parts-are-together).
- **The PRD is copied** to `daw/tickets/prd/FEAT-009.md` in the same commit: the change's `proposal.md`
  and its `spec.md` files, each under a comment with its path, or the PRD's one file as it is. It is as
  visible as the records. `daw notes FEAT-009a` reads it in any clone and prints the part's row, the
  contracts it owns or uses, the reasons about it, the test of the whole flow when it carries it, and the
  text of its criteria.
- **`daw part <ID> <letter> --status <s>`** changes that one row: `pending`, `active`, or `done`, which
  needs a merged pull request of its repository whose branch names `FEAT-009a`. `dropped: <why>` needs
  more, [below](#to-drop-a-part).
- **In a run** (`daw run`) a split is taken of the run's own ticket only, and never in a block's run.

A DAW from before a split by part refuses the record itself, naming its table, so a team updates
before it splits.

### A part is worked as a ticket

`FEAT-009a` has no record of its own: its row of the parent's record is what every reader asks.

- **It leaves CLASSIFY** while it is `pending` or `active`, with the type, the title and the autonomy
  of the parent's record. `transition.py` takes them from there, and another type or autonomy is
  refused. A parent opened with a tier from before the types (#261) gives its parts the type that
  replaces it: `FEAT` for FEATURE, `BUG` for FIX and QUICK-FIX.
- **It waits** on what its parent waits on, and on each part of its `Depends on` until the forge names
  that part's own merge, whatever its row says. The merge of `a` never counts as `b`'s, also in one
  repository. A person is told and decides; a run stops ([below](#a-ticket-that-waits-on-another-154)).
- **`family_next.py FEAT-009`** (`/daw-family-status`) says which part is next. Two parts ready in one
  repository get a `ticket_worktree.py open` line each; in two, the clone of each.
- **`daw list`** has a row for each part, with its own ID, phase and owner, and none for the parent.
  **The Parked column** marks the part's row; the parent's own park works, and says that no row
  shows it.
- **Its PRD has exactly the criteria of its row** (F-PRD-05), and `daw verify` asks the merge of each
  part it depends on and the tests of its contracts ([CI.md](CI.md#what-it-checks), `V6-family` and
  `V8-contracts`).
- **A ticket that waits on `FEAT-009`** waits until every part that was not dropped has merged and is
  closed. The parent's branch, paused for good, is not asked; its issue is, under `issue`.

**The parent has no code and stays open.** While a part is open, every move of its state but a pause is
refused, by the helper and by the hook, and `daw run` does not start on it. Once none is, it is "merged,
not checked yet", and only its pause is taken still, until its parts are checked
[together](#when-the-parts-are-together) and the record has `Closed`. Then it may be resumed and
abandoned, and never goes to PLAN or CODE. One whose parts were all dropped has nothing to check, and
ends with no `Closed`.

### When the parts are together

```bash
python3 .daw/scripts/daw.py whole FEAT-009
python3 .daw/scripts/daw.py whole FEAT-009 --close
```

VERIFY checks a part against its own criteria, on its own branch. Once every part is merged, `daw whole`
asks the PRD of all of them together: on the default branch, it runs the test of each criterion of this
repository's parts, once and alone, and that of the whole flow, and writes what came of it in the record.

```markdown
- Closed: 2027-01-02T10:20:30Z

## Whole

| Criterion | Test | Result | Repo | Commit | Merges |
|-----------|------|--------|------|--------|--------|
| AC-01 | tests/test_catalog.py::test_list | met | owner/shop | 5f0c…40 characters | a#41, b#42 |
| AC-02 | tests/test_catalog.py::test_empty | met | owner/shop | 5f0c…40 characters | a#41, b#42 |
| AC-03 | tests/test_page.py::test_list | met | owner/shop | 5f0c…40 characters | a#41, b#42 |
| flow | tests/test_shop.py::test_buy | met | owner/shop | 5f0c…40 characters | a#41, b#42 |
```

- **The test** is the `- **TEST** <file>::<name>` line of the criterion's scenario, in the OpenSpec change of
  its part, open or archived. It runs with `tests.local`, or with the command of the level the part's Spec
  marks it with.
- **The whole flow** is the row `flow`, with the test the line `Flow` names, in the repository of the part
  that carries it. It is held to all a criterion is: with each criterion met and the flow not met, missing or
  old, the ticket stays open. Its level is the one its part's Spec marks it with, or else that of the last
  part of this repository that marks it.
- **The result** is `met`, or `not met:` and why: `missing` (no such test, a file outside the checkout, or no
  TEST line, and then the test is `-`), `skipped`, `failed`, `timed out` or `nothing ran`. The exit code says
  it; an exit 0 is asked too whether a test ran, by the summary of pytest, unittest, go, jest or vitest.
  What a failing test printed is shown in the terminal, and never written in the record.
- **`Commit`** is the one that was looked at, and **`Merges`** every merge of every part, in any repository.
- **`Closed`** is written once every criterion of the ticket, and its flow, have a result that is met and is
  not old. A
  closed record runs nothing again.
- **With parts in other repositories** it writes the rows of its own, keeps theirs and says what is
  missing: run it in each, and the last one closes the ticket.
- **A result is old** when a part, of any repository, has a merge its `Merges` lacks. It is no answer about
  the code of today, met or not: it keeps the ticket open until `daw whole` runs there again.
- **`--close`** runs no test, and looks at no checkout: any clone will do. It asks the forge again what
  merged and closes from the results recorded, or is refused naming each criterion that is missing, old
  or not met, and its repository. It takes `Stopped` off.

**Until it is closed** the ticket is "merged, not checked yet", and so say, with what is missing and the
command: `family_next.py` (`/daw-family-status`), which asks the forge for later merges; and the gate and
`daw run`, which are offline, so they say what this clone has of the record. A ticket another clone closed
is fetched by `--close`, which says since when it is closed.

**A ticket that cannot be checked stays open**, and may only be paused: a criterion with no test, or a
repository with no `tests.local.command`. Give the criterion its test, in a pull request of its part, or
set the command. A ticket split before this needs its check too, in each of its repositories.

| Exit | What it means |
|---|---|
| 0 | Every criterion of this repository is met, and the flow when it is carried here. It says whether the ticket closed, or what is missing. With `--close`: it is closed |
| 1 | One is not met, and it is recorded. It says which part opened, or that it stopped. Never with `--close` |
| 2 | Refused, or no verdict. Nothing is written, not even the criteria that were met |

**It refuses** a ticket with no record, not split by part, or with no part here; a part still `pending` or
`active`; a part with no merge, or merged only into another branch; a checkout that is not at the tip the
forge names for the default branch, or that has edits, files git does not know included; and a record whose
parts changed while the tests ran. `--close` refuses a part still open or with no merge, a ticket whose
parts were all dropped, and the same change of the record meanwhile. Each refusal says what to do.

**It is no verdict** when something could not be asked: no `tests.local.command`, a command that cannot
start, a change, a Spec or a test file that cannot be read, a shallow clone without the merge, or a forge
that does not answer. That never reads as met, nor as failed.

A DAW from before this refuses a record with `Flow`, `Opened by the check`, `Stopped`, `Closed` or
`## Whole`, naming the line, so a team updates before it splits a ticket or runs `daw whole`.

#### What is not met

**One more part opens**, in the same commit as the results. It takes the criteria that are not met and no
other, under the next letter, in this repository, `active` and waiting on nobody:

```markdown
- Opened by the check: c

| Part | Repo | Ticket | Criteria | Depends on | Status |
|------|------|--------|----------|------------|--------|
| a | owner/shop | FEAT-009a | AC-01 | - | done |
| b | owner/shop | FEAT-009b | - | a | done |
| c | owner/shop | FEAT-009c | AC-02 | - | active |

## Reasons

| About | Reason | By |
|-------|--------|----|
| c | not met with the parts together at 5f0c1a2b3c4d: AC-02 failed (tests/test_catalog.py::test_empty) | daw whole |
```

- It is worked as any other part. `daw notes FEAT-009c` prints why it was opened, and `daw whole` is refused
  until it is over.
- Each criterion is still in one part, so a part that is `done` may be left with none. That is so only in a
  record with `Opened by the check`.
- **When the flow alone is not met**, the part takes the criteria of the one that carries it. With a criterion
  not met beside it, only that criterion moves, and the reason names both.
- The new part is the last to merge, so it carries the flow from then on. A flow carried in another repository
  stays there: its test is not in this one.

**Two parts at most**, in the ticket's whole life: one that is dropped counts too, and so do those from
before an unpark. When a third would be needed, or no letter is left after `z`, no part opens:

- The record says `- Stopped: <the criteria and why, in one line>`. It goes once nothing is `not met`.
- The ticket is parked with `gate-limit` and that line, its first 500 characters. The park is written on the ticket's own branch, in the
  worktree that has it or in a temporary one, so your checkout stays where it was. A ticket that is parked
  already stays as it is.
- When it cannot be parked (its branch is not in this repository, or origin refuses the push), the command
  says why and exits 1. The record is written all the same, and the next `daw whole` tries the park again.
- To go on, merge a fix into the default branch and run `daw whole` again. To unpark the ticket is a person's:
  `daw unpark FEAT-009 --answer "…"`.

### To drop a part

```bash
python3 .daw/scripts/daw.py part FEAT-009 c --status "dropped: no time" \
    --give AC-09=b --give AC-10=b --drop "AC-11=nobody asked for it"
```

- **Each criterion of the part needs one destination**, or nothing is written and the ones left are
  named: `--give`, another open part, whose row takes it under its number, or `--drop`, a person's
  reason, written in `## Reasons`. A run may give, and may not drop.
- A part that goes over `split.criteria` with what it takes, and has no reason yet, needs `--reason`.
- It is refused while the part owns a contract an open part uses. A contract no open part uses leaves
  the record with its reasons.
- A part that waited on the dropped one waits now on the parts that took its criteria, or on nobody.
- **The part that carries the test of the whole flow hands it on**, and the command says to whom: to the last
  open part, the one no other open part waits on, and of several the last letter. With none open, to a part
  that is done and takes a criterion, in the same repository first. With no such part, the line `Flow` and
  its result go. An open part that carries it waits, after any drop, on every other open part.

### To correct a contract

```bash
python3 .daw/scripts/daw.py contract FEAT-009 "catalog api" --shape "GET /catalog -> [{id}]" \
    --reason "the name is the page's"
```

`--shape`, `--owner` (an open part) and `--test` say what changes, in the one row every part reads. The
reason goes in `## Reasons`, and the command prints the parts that own or use it, the ones that are
done marked. It is a person's: a run says what it found and ends.

## A split across repositories (#107)

The form before: one row per repository, with no criteria. `daw split --part` wrote it and is refused
now, naming `--from`; the records it wrote keep working as they did, and no index file goes with them.

```bash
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
- A record already split, in either form, is not split again: a row is never removed or rewritten.
- **`daw part <ID> <repo> --status <s>`** changes that one row's status and nothing else. `done`
  is written only when the forge names a merged pull request of that repository whose branch
  names the ticket (`forge.merged_pr_for`: `gh pr list --repo` on GitHub; `az repos pr list
  --status completed` on Azure DevOps, kept to `mergeStatus: succeeded`); with none it is refused,
  and with a forge that cannot be asked it is refused as no verdict, naming the CLI's error. A
  `done` part never goes back to `pending` or `active`; `dropped: <why>` needs its reason.
- `daw split` and `daw part` fetch the registry, rebuild the record on its tip and push without force; a push refused
  because the tip moved is fetched again and the same change re-applied, up to five attempts.
- `/daw-family-status` (`family_next.py`) reads the record, and `daw verify` asks the forge again
  for each `done` part (`V6-family`).
- **An initiative opened before** keeps its index file, `docs/daw/prd/prd-<ID>.md`, and its
  `family_index_pr.py update-row` flow until it closes: `daw part` on it writes nothing and
  names that command.

## A ticket that waits on another (#154)

`Depends on` orders the parts of one ticket. A ticket that waits on **another ticket** says so in one
place, which `tickets.id-source` decides:

- **`counter`**: the field `- Blocked by: FEAT-001, FEAT-003` of its record.

  ```bash
  python3 .daw/scripts/daw.py block FEAT-002 --by FEAT-001
  python3 .daw/scripts/daw.py unblock FEAT-002 --by FEAT-001
  ```

  `block` of a link that is there writes nothing and exits 0; `unblock` of one that is not exits 2.
- **`issue`**: the forge's own relation of the ticket's issue, "blocked by" on GitHub, predecessor on
  Azure DevOps. DAW only reads it: `daw block` writes nothing, exits 2 and prints the forge's command.

The other source is never read nor merged with it. A record that carries the field under `issue` is
refused until `daw unblock` takes it out.

**One function answers**, `daw_blockers.blocked(root, ticket)`: `clear`, `blocked`, `unknown` or
`refused`, with every reason and the command that removes each link. Nothing is stored, so each
question is asked again.

- **A blocker stops blocking** when it is closed and every part of it is merged or `dropped`. The
  forge is asked about each merge, whatever the part's row says. Closed means, under `issue`, that its
  issue is closed (a work item in `Closed` or `Done`; any other state counts as open and is named).
  Under `counter` it is read from origin: no branch of the ticket is left, or its state there is in
  CLOSEOUT with no owner, or in IDLE by an edge that is not a pause.
- **`unknown`**: the registry, a clone, origin or the forge could not be read. It never reads as
  "nothing blocks it".
- **`refused`**: a blocker with no record, a ticket that waits on itself, a cycle (named), and, under
  `issue`, a blocking issue of another repository or with no ticket. `daw block` writes none of
  these, and what is already there keeps the ticket waiting until someone takes it out.
- **A dropped blocker** (its parts all `dropped`, its issue closed as not planned, its work item
  `Removed`) keeps blocking, and says so. A person decides whether the work can go on without it, and
  removes the link.

**What it stops.** Every forward transition asks, whatever the phase it leaves: the exit of CLASSIFY, a
resume and the closing edge too. A session is warned and goes on, under `autopilot` as well, because a
person started it. A run is refused with nothing written, and `daw run` does not start
([HEADLESS.md](HEADLESS.md#daw-run)). A pause, an abandon and a step back ask nothing. A ticket with no
record, a legacy one say, is never blocked.

**Who writes it.** Both commands refuse inside a run. In a session the agent may write a link with
`daw block`, and only a person removes one: the hook refuses `daw unblock` in the agent's shell, as it
does `daw unpark`, by reading the command's text. It does not look for the forge's own command that
removes a relation.

**Known limits.** Some blockers stay `unknown`: one with a part whose repository has no clone next to
this one (under `counter`), and an unsplit ticket whose origin names no repository DAW knows, a GitHub
Enterprise host say. An abandoned ticket whose parts nobody marked `dropped` still blocks. An Azure
DevOps process with a completed state of its own blocks too, naming that state. A DAW from before this
version refuses a record that has the field, so a team updates before it uses `daw block`.

## Where the registry is

- **A standalone repository or a monorepo:** the branch is in the repository itself, on its
  `origin`.
- **A family:** the branch is on the workspace's origin (`tickets.id-source` is an organization
  key, and the workspace is where the organization lives), named through the workspace's clone
  next to the repository, the same clone the config falls back to.
  Under `issue`, the family's issues are opened (and `--issue <n>` read) in the workspace's
  repository too, through that clone: issue numbers are per repository, and a member's issue #5
  and its sibling's #5 would both be `FEAT-5`.

### A clone is used only when it is the declared repository

A family is declared by slug (`owner/repo`, `org/project/repo`), and its clones are looked for by
name, `../<repo>`. So before DAW fetches, reads, commits or pushes in one, it asks whose it is
(`daw_family.py`): the clone's `origin`, as it is written or as git resolves it (`insteadOf`), has to
be the declared repository, over HTTPS or SSH and in any case. When it is another organisation's
repository of the same name, the command is refused, naming the clone, its `origin` and the
repository declared, and how to go on:

```bash
git -C ../a-ws remote set-url origin https://github.com/other/a-ws.git
```

or, when that folder really is another repository, move it away and clone the declared one there.
DAW never changes an `origin` itself.

- **Who asks it:** the registry (`daw new`, `daw part`, `daw split`, `daw block`, the edge out of
  CLASSIFY, the hooks; `daw verify` has no verdict), the config when the forge does not answer, and
  `family_impact.py`, `family_catalog.py --local`, `daw list` and `family_next.py`.
- **Also refused:** a clone whose `origin` is a fork, the name from before a rename or a transfer, or
  a local path; one with no `origin`; and a plain folder, which has no repository of its own.
- **On a host DAW does not know** (GitHub Enterprise, an SSH alias, a proxy) the end of the path is
  compared and the host is not: a slug names no host.
- **No folder at all** is no clone, and each command says so as it always did.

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
  (empty until parking exists), what the ticket waits on and the reason a row is unknown. `--json`
  prints the same rows as objects, with `owner` as `{who, expires_at}` or null, `orphaned`,
  `blocked`, `blocked_by` and `unknown`.
- **Blocked by** ([above](#a-ticket-that-waits-on-another-154)): the tickets that still hold this one,
  a dropped one with the command that removes the link, and what is `unknown` or `refused` with its
  reason. In `--json`, `blocked` is the answer's state and `blocked_by` a list of `{id, state, reason,
  remove}`, one per blocker, those that no longer block included; an entry with no `id` is about the
  links themselves, a cycle say. A ticket whose parts are all recorded `done` or `dropped` is not
  asked about: its `blocked` is null. A forge that fails is waited for once, and the rest of the
  listing gives the same reason.
- **A part's repository** is the current repository when the part names it, else the clone next
  to it, `<parent>/<name>`: never a clone made for the list. A name that is not one path segment
  is refused. A part written `owner/repo` is read only in
  [a clone of that repository](#a-clone-is-used-only-when-it-is-the-declared-repository); a bare name,
  as `daw new` writes it, says no owner, and the clone of that name is read.
- **The branch:** none at origin keeps the part's status with no phase and no owner (not started,
  or merged); more than one naming the ID is unknown, naming them all, and none is picked.
- **The owner** is `who` with the time its lease runs out: origin's last heartbeat (or `taken_at`
  when there is none) plus `tickets.lease-minutes` plus `tickets.clock-tolerance-minutes`, the
  same limit `daw take --orphan` uses. Past it, by this machine's clock, the column says
  `orphaned`. A heartbeat that cannot be read makes the owner `unknown`, never `orphaned`.
- **Unknown rows:** a part whose clone is missing or is another repository's, whose origin cannot be reached or whose state
  cannot be read, and a record that breaks the schema, are rows marked `unknown` with the reason:
  never left out, never shown with a phase. A part whose heartbeat alone cannot be read keeps its
  phase, and only its owner is `unknown`, with the reason.
- **Filters:** `--phase`, `--status` and `--tier` match exactly, ignoring case. `--owner X`
  matches the owner's whole name, whole email or the email's part before the `@`, ignoring case,
  never a substring. `--mine` matches the owner's email against `git config user.email`, and exits
  2 when there is none. Both read an identity nobody checked: they filter what is shown and grant
  nothing. `--blocked` keeps the tickets that wait, those nobody could judge included, and
  `--blocked-by <ID>` the ones that still wait on that ticket.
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
offline. A registry that cannot be fetched stops the edge, with git's reason: what this clone fetched
last may be old. Only that edge is checked: a ticket already past CLASSIFY (a legacy ticket, a paused or
resumed one) keeps its ID. A tracker's own ID (`PROJ-123`) is not a ticket: it goes in `tracker`.

## Who writes it

`daw new`, `daw split`, `daw part`, `daw contract`, `daw block`, `daw unblock` and the parking commands (the Parked
column alone), and nothing else. The pre hook refuses a `Write` or `Edit` of `daw/tickets/<ID>.md`, and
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
split:
  criteria: 7          # what one part takes with no reason
```

`tickets.id-source` is set by the organization only (`x-daw-merge: fixed`). Changing it on an
organization that already has tickets is not supported.
