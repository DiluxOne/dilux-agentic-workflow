# The worker's own identity

DAW's unattended worker acts as an identity of its own: its commits name it as their author, and
it pushes and opens pull requests with its own credentials, never with the login of the person
whose machine it runs on. This page says how to create that identity on each forge, what it may
do, and how the tool a run starts logs in.

**What is here today, and what comes later.** This version brings the pieces: the settings, the
check that a worker may start, the environment of its git and forge commands, and the redaction of
its credentials. `daw run` ([HEADLESS.md](HEADLESS.md#daw-run)) uses the redaction and the
full-access check today; `daw worker`, which acts as this identity, comes in a later version, and
there is no `daw worker` or `--as-worker` to call yet.

## The settings

Both keys are set only by the organization (`fixed`, [INSTALL.md](INSTALL.md#the-workers-identity-workeridentity-and-runfull-access)):

```yaml
version: 2
worker:
  identity:
    name: DAW Worker
    email: daw-worker@example.org
    github: your-org-daw[bot]
    azure: daw-worker@your-org
run:
  full-access: false
```

- `worker.identity.name` and `email` are the author and committer of every commit the worker makes
  (folder commits, checkpoints, ticket records). A worker refuses to start without them, naming
  `worker.identity`.
- `github` and `azure` name the account the worker acts as on each forge, for the people reading
  the settings; the credential itself is never in the file.
- The person whose approval let a step through is recorded in the ticket's journal, in `by`, and is
  not the commit's author.
- Interactive sessions keep using your own git identity and your own forge login.

## Credentials

The worker's forge credentials come from one of two places, and only from them:

- **The environment**: `DAW_GITHUB_TOKEN` (handed to `gh` as `GH_TOKEN`) and `DAW_AZURE_TOKEN`
  (handed to `az` as `AZURE_DEVOPS_EXT_PAT`), in the environment of the worker's own processes.
  Whatever fills the environment (a secret manager, a CI secret, a service's unit file) is yours to
  choose.
- **The forge CLI's own login** of the operating-system account the worker runs as (`gh auth
  login`, `az login`), when the variable is not set.

Any `GH_TOKEN`, `GITHUB_TOKEN` or `AZURE_DEVOPS_EXT_PAT` already in the shell is dropped from the
worker's forge commands, so a person's token cannot act as the worker. DAW never writes a credential
to disk, never passes one on a command line, and never prints one. Every text it writes from a run
(the journal, the evidence in the ticket's folder, the state, `daw report`) is scanned for the
values of `DAW_GITHUB_TOKEN` and `DAW_AZURE_TOKEN` first, and a match is replaced by
`[redacted: <variable>]`.

## Creating the identity on GitHub

Either of these:

- **A GitHub App** installed on the repositories the worker works in (and on the workspace, in a
  family). Its installation token goes in `DAW_GITHUB_TOKEN`; the commits name the App's bot
  account (`<app>[bot]`) as `worker.identity`.
- **A machine user**: a GitHub account of its own, a member of the organization, with a
  fine-grained personal access token limited to those repositories.

Its permissions, and no more:

- **Contents: write**, used on ticket branches, on `refs/daw/*` (the heartbeat and the lease) and on
  the registry branch `daw/tickets`.
- **Pull requests: write**, to open and update the ticket's pull request.
- **Issues: write**, only when `tickets.id-source: issue`. What a ticket waits on is read with it too
  ([TICKET-RECORDS.md](TICKET-RECORDS.md#a-ticket-that-waits-on-another-154)): no other permission.
- **No bypass** of the default branch's protection or rulesets: the worker's pull requests are
  reviewed and merged like anyone's.

## Creating the identity on Azure DevOps

Either of these:

- **A service principal** (a managed identity or an app registration) added to the organization
  and to the project.
- **A dedicated account** with a personal access token scoped to the organization.

Its permissions: **Code (read and write)** on the repositories, used on ticket branches,
`refs/daw/*` and `daw/tickets`; **Contribute to pull requests**; **Work items (read and write)**
only when `tickets.id-source: issue`; and **no "Bypass policies"** on the default branch. The token
goes in `DAW_AZURE_TOKEN`.

## The tool's own login

The tool a run starts (Claude Code, Codex, Copilot, …) logs in its own way, and DAW does not handle
that credential. For unattended runs:

- **Claude Code on your own machine**: `claude setup-token` creates a long-lived token for your
  subscription.
- **Claude Code on a shared server**: an organization API key (`ANTHROPIC_API_KEY`), not a person's
  subscription. Read the [terms of use](https://www.anthropic.com/legal/consumer-terms) before
  sharing one person's subscription with a server others use.
- **Other tools**: their own login for unattended use (an organization key where they offer one).

Which tools can run unattended at all, and what each needs before its hooks load without a person,
is in [HEADLESS.md](HEADLESS.md).

## Isolation: `run.full-access`

`run.full-access: true` starts the tool in its widest permission mode. A run with it starts only
when `DAW_ISOLATED=1` is in its environment, and is refused naming the variable otherwise. Set
`DAW_ISOLATED=1` only inside a container or a virtual machine that holds nothing but the work: DAW
cannot check isolation, and the variable is your statement that it holds.
