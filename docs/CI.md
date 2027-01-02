# `daw verify`: a required pull request check

A ticket's proof is committed with it, in `daw/tickets/<ID>/` on its branch: its receipts, its
journal, `history.md`, the evidence its gates read and the config it recorded. `daw verify` reads
that folder on the pull request's checkout and asks each file the question the hooks asked when it
was written, with the same code. A pull request whose proof was produced by DAW and not edited
passes; one whose artifact, receipt, journal or config was changed afterwards fails, naming what.

```bash
python3 .daw/scripts/daw.py verify --branch <the pull request's branch>   # tables, checks, PASSED
python3 .daw/scripts/daw.py verify --branch <branch> --json               # the same, for machines
```

`--branch` defaults to the current branch. CI passes it, because a CI checkout is detached and
names no branch of its own. Exit: 0 passed, 1 failed, 2 no verdict (or input it cannot use).

This is about the CI of a repository that uses DAW. This repository's own (the suite, the mutations and
which of them a pull request runs) is in [`DEVELOPMENT.md`](DEVELOPMENT.md#5-ci--on-two-operating-systems).

## What it checks

It prints every validator's table in full, then one line per check, `PASS`, `FAIL` or
`NO VERDICT`, then `PASSED` or `FAILED (n)`. Each line carries its rule:

| Rule | What it checks |
|---|---|
| `V0-no-ticket` | The branch names a ticket with a folder in `daw/tickets/`. A branch that names none fails, unless the organization sets `verify.allow-no-ticket: true`. |
| `V1-receipt` | Every receipt in `receipts/` is the one its validator computes now. Each validator runs with `--check` on the committed artifact (the OpenSpec change, the spec, the threat model, the reports) under the state's tier, and the receipt it would write must have the same name (the digest), file, tier and OpenSpec seal, and, for a spec, the same count of facts (`facts:`), of scenarios that name their test (`tests:`) and of tests held to their level (`levels:`). The moment (`at:`) is never compared, so a receipt earned last week passes. SAST runs against today, so a suppression past its review date fails here, named by the validator's own F-SAST-19. `specs-applied.json` (#207), the receipt of the change DAW applied on the way into CLOSEOUT, is held to its own shape: it names the ticket's change, the folder it is archived in and the digest of its files as they are now, and the journal's last record of it names its bytes. A BUG or a QUICK-FIX that leaves the descriptions as they are has one that names no change, whose reason is the one its approved document gives (#211); a type that owes none has one too, and it fails once the files it names or its commits change owe a change. Whether `openspec/specs/` still holds what it wrote is `V7-specs`'s question. A document edited and validated again leaves its first receipt behind: that one passes as `superseded by <name>` when the receipt the validator computes now is in the folder and the journal witnessed it later (the impact scan's receipts too). `test-red-<n>.json`, `test-green-<n>.json`, `test-coverage.json` and `test-coverage-base.json`, which `daw test` writes, pass when the journal's last record of each names its bytes. The `pr-` and `commit` caches of a session are not receipts CI has, and are skipped. |
| `V2-gate` | Every receipt gate the state holds true (`define`, `spec`, `threat`, `tests`, `sast`, `verify`) has a receipt for its artifact's current content, asked through the gates' own `GATE_EVIDENCE`; and every receipt is witnessed by the ticket's journal and was not spent by a corrective loop (a superseded one is not asked the second). `commit` and `pr` are not checked: their evidence is the pull request CI runs on. |
| `V3-journal` | The transitions in `journal.jsonl` are the state's history, entry by entry, from the ticket's first record on: a removed or added transition is named by its index and `from → to`. The run then replays through `validate()` as post mode replays it, and `history.md` must be what the journal renders. For a ticket opened with a type (#260), what each edge passed is computed again from the files the ticket names now and, once it entered CODE, the ones its commits change against the merge base with the default branch (#284) and the ones a `step-added` record of the journal names: an edge it stands on that passed a gate it owes and that no later claim earned (#285), one whose gate was neither passed nor earned while the ticket is open, and a `steps` or `passed` the journal recorded otherwise, all fail. The line names the step, the rule and the file. A file a build left in the checkout counts for nothing, and a checkout with no merge base (a shallow clone) is `NO VERDICT`. |
| `V4-config` | `config.json` is the config the state recorded when the ticket left CLASSIFY (its digest, its texts and what they resolve to). When it names a workspace, the forge is asked for that commit: a commit the forge says it does not have fails naming the SHA, an organization file that differs there fails, and a forge that cannot be asked is `NO VERDICT`, which fails. The user level is not checked: it holds no key a gate reads. |
| `V5-legacy` | A ticket whose state is outside its folder (a legacy ticket, opened before #102: [`LEGACY-STATE.md`](LEGACY-STATE.md)) is reported as not verifiable. It passes while `verify.allow-legacy` is true, the default until the legacy path is removed, and fails where the organization or the repository sets it to false. |
| `V6-family` | Each part a split ticket's record (#107) says is `done` has a merged pull request at the forge whose branch names the ticket, asked through `forge.merged_pr_for`. The record is read from the registry branch `daw/tickets` after a fetch: a record pushed by hand that claims a merge fails here. A record with no split passes (not a family). Of a ticket split by part (#156), each part is asked by its own ticket, `FEAT-009a`. On a part's branch, each part it depends on must have its own merge. On the parent's branch, each `done` part is asked, and it fails while a part is still open. A repository with no registry remote passes as not applicable: one with no `origin`, or a family member with no clone of its workspace beside the checkout, which is what a CI checkout is unless the workflow clones it (see [A family member](#a-family-member)). A registry or forge that cannot be asked is `NO VERDICT`. |
| `V7-specs` | Only for a ticket whose state has `specs: "daw"` (every ticket classified since #211), open or closed; any other gets no such line. From CLOSEOUT on, `receipts/specs-applied.json` is there, the archived change is the one it was made of (an edited, added or removed file is named, found in git's history; the whole folder is, when the history no longer has the applied one), and DAW's own computation at the receipt's base gives the receipt's digests. `openspec/specs/` is then compared with what the changes make of it at today's merge base with the default branch, and each description that differs fails by name, with the reason: *stale* (the default branch moved: run `python3 .daw/scripts/daw.py specs apply`), *edited* after DAW wrote it, a requirement another ticket changed too, or *no change behind it*. A test a description names (`- **TEST** <file>::<name>`) and the branch removed or renamed fails too (#212), on the line of its `spec.md`, naming the scenario and the test: put it back under that name, or say in an OpenSpec change where it is now (a MODIFIED requirement with the new line, or a REMOVED one whose test goes with it). A test the merge base had lost already does not fail, nor does one the ticket's own change names and is still to write before CLOSEOUT. Changes that older tickets left open are named in a line that passes: archiving them is still those tickets' step. It needs the full history, which the CI definitions below check out; what git cannot read is `NO VERDICT`. |
| `V8-contracts` | Only on the branch of a part of a ticket split by part (#156). The test of each contract the part owns (`path::name` in the record) is in the checkout, its file holding that name, and is not skipped where DAW can read the language. So is the test of each contract it uses whose owner is in the same repository and is `done`, or is a part it depends on. One of another repository, or whose owner has not merged, is named in a line that passes. The test is looked up and never run: your own CI runs it. |
| `V9-screen` | Only for a ticket opened with a type, in any phase. Where the config the ticket recorded sets both `asks` and `paths` of `tests.levels.e2e` ([`INSTALL.md`](INSTALL.md#test-levels-testslevels)), a screen (a file `asks` matches that is no test) that its commits change against the merge base with the default branch has an e2e test in HEAD that is not skipped: one they add or edit under `paths`, or one the Spec or the fix-plan marks `(e2e)`. The edge out of VERIFY asked the same of the working tree (#286), so a test nobody committed passes there and fails here. The line names the screens and the two ways out. With no merge base to compare with, it is `NO VERDICT`. |

It only reads the ticket. Nothing in the working tree is written; the one write is `V6-family`'s `git fetch` of the registry branch `daw/tickets` into its tracking ref, which adds refs and objects under `.git` and nothing else. The validators run with `--check`, which runs the same rules and prints the same
table and writes no receipt, no journal line and no report. It asks nothing beyond the forge's
CLI (`gh`, or `az` on Azure DevOps) for the workspace commit, and runs no model and no tool CLI.
Anything it cannot judge (a forge that does not answer, a validator that crashes, a file it cannot
read) is `NO VERDICT` and the run fails: nothing defaults to pass.

**What it proves, and what it does not.** It proves the ticket's folder is consistent: every
receipt is earned by its artifact as committed, the journal and the state tell the same history,
and the config is the one recorded. It does not prove who did the work. Someone who edits an
artifact and then runs DAW again, honestly, produces a ticket that passes; signing and attestation
are outside what this check does.

It also runs the pull request's own code: the workflow, `.daw/scripts/` and the validators come
from the checkout it verifies. A pull request that edits them can make the check pass, so a change
under `.daw/` or to the workflow file needs a reviewer's eye of its own (a code owner for those
paths, for instance); the check is no defence against it.

## The settings

Both live under `verify:` in `.daw/config.yml` (version 2, nested), read through `daw_config`:

```yaml
version: 2
verify:
  allow-no-ticket: false   # organization only (fixed)
  allow-legacy: true       # organization or repository; a repository may only set false
```

## Making it required

DAW ships the CI definitions and changes no forge setting: making the check required is a choice
for whoever administers the repository.

### GitHub

1. Copy `.daw/ci/github-actions.yml` to `.github/workflows/daw-verify.yml` and commit it. It runs on
   `pull_request`, checks the pull request out with its full history, and runs `daw verify` with the
   workflow's own token, read-only (`contents: read`, `pull-requests: read`). No secret is needed
   unless a ticket names a workspace in a private repository other than this one: the workflow's
   token cannot read it, GitHub answers that as it answers a repository that is not there, and
   `V4-config` is `NO VERDICT` (never "no such commit"). There, give `GH_TOKEN` a token that can
   read the workspace repository (a fine-grained token or a GitHub App token, `contents: read` on
   it) from a secret of your own.
2. Require the check named `daw verify` on the default branch: a **ruleset** (Settings → Rules →
   Rulesets → "Require status checks to pass") or **branch protection** (Settings → Branches →
   "Require status checks to pass before merging").

### Azure DevOps

1. Create a pipeline from `.daw/ci/azure-pipelines.yml`. It checks the pull request out with its
   full history and runs `daw verify` with the build's own token (`System.AccessToken`), which `az`
   reads from `AZURE_DEVOPS_EXT_PAT`; the agent needs the Azure CLI with its `azure-devops`
   extension when a ticket names a workspace.
2. Require it with a **build validation** branch policy on the default branch (Repos → Branches →
   the branch's policies → Build validation), or
   `az repos policy build create --branch main --build-definition-id <id> --blocking true …`.

### A family member

In a repository that declares `## Repo family` in its AGENTS.md, the ticket records live on the workspace's branch `daw/tickets`, and `daw verify` names that remote through a clone of the workspace beside the checkout (`../<workspace repository>`, the same clone `daw new` uses). A CI checkout has none, so there `V6-family` passes as not applicable, saying so, and the parts a record says are `done` are not asked of the forge. To have them checked, add a step before `daw verify` that clones the workspace beside the checkout, for example `git clone --filter=blob:none --no-checkout https://github.com/<workspace>.git ../<workspace repository>`, with a token that can read it when it is private. `daw verify` then fetches `daw/tickets` from it, and a registry it cannot fetch is `NO VERDICT`, as is a clone there whose `origin` is not the workspace's ([why](TICKET-RECORDS.md#a-clone-is-used-only-when-it-is-the-declared-repository)).

In both, the branch name comes from the pull request and reaches the script through an environment
variable, never interpolated into it.
