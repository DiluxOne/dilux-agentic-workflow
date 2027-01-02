# Installing DAW

Two ways in, and the difference is **where the method lives**.

| | Plugin | Drop-in |
|---|---|---|
| The method sits | outside your repo, in the tool | inside your repo, in `.daw/` |
| Your repo gets | your `AGENTS.md`, the artifacts, the state file | that, plus `.daw/` and a wiring directory |
| Upgrading | the tool's plugin update | re-run `install.sh` |
| Editing the method | not until you eject | open the file and change it |
| Your teammates | install the plugin too | get it on clone |

**Start with the plugin.** Drop-in is the right answer once you want to change how the method
works — and `/daw-eject` walks you through it when that day comes, after which plugin updates stop
reaching that repo. That is the trade.

The eject itself is a command **you** run, not something the agent does for you:

```bash
bash "<plugin root>/install.sh" . --method-only
```

Not a limitation of the skill — a consequence of the rule underneath it. Every write into `.daw/` is
refused in every phase, because that seal is what stops a pipeline editing the rules that stop it,
and it cannot tell installing the method apart from disarming it: a fresh `.daw/` with weaker rules
is the same write. So ejecting is what installing and uninstalling already are — something done from
outside the ticket, with the hooks looking on. `--method-only` copies the method, records it in the
manifest so the drift check can see it change afterwards, and touches no wiring.

---

## As a plugin

### Let the installer do it

```
bash install.sh . --mode plugin --target claude,copilot,opencode
```

It calls each tool's own plugin CLI rather than writing that tool's cache layout
itself, and for Copilot it also wires the user-level hooks that the plugin
manifest cannot carry — the step that, skipped, leaves an install looking alive
and enforcing nothing. The marketplace it registers is the organisation's catalog,
`DiluxOne/diluxone-plugins-ai`, so what lands is the version released there; a
change not released yet is tried with `--mode dropin`.

Nothing here needs administrator rights on any platform: every path written is
under `$HOME` or inside the repo you named. Run it before you open the tool and
there is nothing to restart; OpenCode's first launch is slower because that is
when it clones the plugin.

Without `--mode` the installer always asks which of the two you want, whether or
not you named a tool: those are different questions, and the answers leave very
different repositories behind.

`--mode plugin` covers Claude Code, Copilot CLI and OpenCode. For Codex, Cursor
and Gemini it says so and stops — a manifest exists for them in this repository,
but no install procedure for one has been written or driven, and running
something plausible would be worse than saying nothing.

The manual equivalents are below, and are what the installer runs.

### Claude Code

```
/plugin marketplace add DiluxOne/diluxone-plugins-ai
/plugin install daw@diluxone-plugins-ai --scope user
```

DAW is published in the organisation's catalog, `diluxone-plugins-ai`, from this repository; this
repository is not a marketplace of its own. **Added the `dilux` marketplace before?** Remove it
first, `/plugin marketplace remove dilux` (which uninstalls what came from it), then add the
catalog as above.

`--scope user` installs the method to your profile, once: every repo you open has it, and each repo
decides its own behavior from its own context files — a `## Repo family` section makes it part of a
family, no section leaves it standalone, and `claude plugin disable daw` standing in a repo switches
it off there. `--scope project` (recorded in the repo's `.claude/settings.json`, so teammates get it
on clone) and `--scope local` remain the tool's own options for teams that want per-repo activation.

### Copilot CLI and OpenCode

Both need steps of their own, and the reason is worth knowing before you start. Copilot reads the
plugin manifest for its skills and **ignores the hooks in it**, so the gates ride user-level hooks
instead — install the skills and stop, and it looks alive while enforcing nothing. OpenCode
registers the plugin in `opencode.json`, under `plugin` (the key V1 reads and V2's schema still
carries; V2's own `plugins` is ignored by V1), and needs a permission for the directory the method
lives in: V2 as well as V1 asks before an agent reads outside the project.

Both are written out as steps to hand to your agent:
[`.github/INSTALL.md`](../.github/INSTALL.md) · [`.opencode/INSTALL.md`](../.opencode/INSTALL.md)

### Codex CLI and Cursor

Both ship a plugin manifest in this repository and the test suite installs and drives them in that
mode. Nobody has run a full session against either one yet, which is what the README's status
section means by *verified at the boundary*.

### What a plugin install does not do

**The method is never copied into your repo, and no pipeline artifact appears until one starts.**
Clone something to read for five minutes and you get no state file and no edited `.gitignore`. Under
the installer's user-scope activation nothing of DAW is written into the repo at all — Claude,
Copilot and OpenCode all register in your profile. (If you choose Claude's `--scope project`
yourself, the activation lands untracked in the repo's `.claude/settings.json`; commit it when you
want your teammates to have it.)

**The repo always wins.** Every hook looks for `.daw/` in the project first and the plugin second, so
a repo that wants its own version just has one.

**No `AGENTS.md` is created either**, and that file is where DAW reads your stack. Under a drop-in
install the installer copies a template when it finds none; under a plugin no content of DAW's is
copied anywhere in your tree. The first CLASSIFY offers to create it, from what it
can detect in the repo and with none of DAW's own content in it — or you write it yourself first.
Either way the file is yours: DAW never puts its blocks, phases or boilerplate in it under a plugin.

---

## Or into your repository

```bash
cd /path/to/your/project
curl -fsSL https://raw.githubusercontent.com/DiluxOne/dilux-agentic-workflow/main/install.sh | bash -s -- . --target claude
```

The installer copies the method out of its own tree, so pasted from a URL it has no tree: it
fetches one into a temporary directory, runs itself from there and removes it on the way out. It
still asks its questions — every read goes to your terminal, not to the pipe it arrived down.

`DAW_REF` picks what gets fetched (a branch or a tag; `main` by default). If you already have the
repository, run the same script out of it and nothing is downloaded:

```bash
git clone https://github.com/DiluxOne/dilux-agentic-workflow.git

cd /path/to/your/project
bash /path/to/dilux-agentic-workflow/install.sh . --target claude
```

Drop `--target` and it asks. Valid values: `claude`, `codex`, `copilot`, `cursor`, `gemini`,
`opencode`, several separated by commas, or `all`.

Installing **is** activating — there is no separate enable step.

**OpenCode, dropped in:** `--target opencode` writes the plugin to `.opencode/plugins/daw.js` and
nothing to `opencode.json`. Open OpenCode in the project and that one file loads under V1 and V2
alike, and points the model at `.daw/orchestrator.md`. The steps are in
[`.opencode/INSTALL.md`](../.opencode/INSTALL.md), under "Drop-in".

**If the repo is git-tracked, a fresh install asks — before writing a byte —
where the installation lands:**

1. **A new setup branch** (`daw-setup-` + 6 random hex, recommended): created
   on the spot, installed and committed there, your branches untouched. After
   the commit it asks whether to push the branch and open a pull request — not
   a draft one, because it has to be merged before the first ticket; say no and
   the branch stays local, with the merge command printed.
2. **The current branch**, named out loud: installed and committed right there.
3. **Files only**: everything lands, nothing is committed, git stays yours.

Either committing path offers to commit the installation as exactly the paths
its manifest says it wrote, nothing of yours: a file that already had
uncommitted changes before the run is left out and named, for you to review.
The reason the offer exists: an installation that is never committed surfaces
at the first ticket's closeout, whose commit gate demands a clean tree — and
that ticket's pull request ends up carrying the whole framework alongside its
own change. Measured: 68 files of DAW inside a PR about a web form.

A repo with no commits yet skips the branch question (there is no base to
branch from) and offers the installation as the repository's first commit.
Updates skip it too — a refresh is committed where the branch already lives.
Without a terminal the installer asks nothing and touches git not at all; set
`DAW_GIT_FLOW=setup|current|none` (and `DAW_GIT_PUSH=y|n`) to answer the
questions from a script. Not a git repository at all? One warning, dropin
only: the pipeline branches, commits and opens PRs, so `git init` before the
first ticket.

### What lands in your repo

```
.daw/                      THE METHOD — identical for every tool
├── orchestrator.md          the state machine and the phase router
├── rules/                   per-phase instructions + the two transition graphs
├── scripts/                 the transition validator and the shared hook gate
└── ci/                      the `daw verify` pull request check, for GitHub and Azure DevOps

.claude/  .codex/  …       THE WIRING — one per tool you install
├── skills/                  the actions: create-spec, test, security-sast, commit…
├── agents/                  the auditors: architecture, security, verification
└── hooks/                   the enforcement scripts

AGENTS.md                  your project's context — you fill this in
docs/daw/                  everything the pipeline produces, committed
daw/tickets/<ID>/          each ticket's state, committed on the ticket's branch
```

That split is the point. **`.daw/` is byte-identical across tools.** Supporting a new one means
writing a recipe that says where that tool looks for things — never translating the framework. See
[`adapters/adapter.schema.md`](../adapters/adapter.schema.md).

### Upgrading

Pull, re-run the same command. The installer is idempotent, replaces DAW's own files, and **never
overwrites something you made yours**: if one of your skills shares a name with one of DAW's, it says
so and leaves yours alone. Your state, your artifacts under `docs/daw/` and your stack are untouched.

Two things decide what "yours" means:

- **The activation block.** DAW writes a block delimited by `<!-- BEGIN DAW -->` / `<!-- END DAW -->`
  into your tool's context file and refreshes it on every upgrade — that block is what loads the
  orchestrator, so a stale one would quietly run an old method. **Only what is between the markers is
  touched.** Anything you wrote outside it is not read, moved or reformatted.
- **It is always `AGENTS.md`.** DAW's instructions live in that one file whatever tool you installed,
  so it holds both your stack and a managed block. Claude and Gemini read `CLAUDE.md`/`GEMINI.md`
  instead, so those get a four-line pointer and nothing else. Nothing is duplicated, so nothing can
  drift.

### Upgrading from the old name

The product, its plugin and every internal name changed at once (the [CHANGELOG](../CHANGELOG.md)
says from what). A project set up under the old name needs no step of its own:

- **Installed as a plugin:** the first session of the upgraded plugin moves it. It says so once.
- **Copied into the repository:** re-run the installer, as for any upgrade. It moves the project
  first, then upgrades what the old installer put there as its own older copy.

What moves: the state, the paused tickets, the session receipts, the scratch, the journal, the
method's copy, the install record and the artifacts, each to its `.daw-*` or `docs/daw/` name; the
`BEGIN/END` blocks of `.gitignore`, `AGENTS.md`, `CLAUDE.md` and `GEMINI.md`; and, in each tool's
settings, the hook entries that run a file DAW installed. A hook of your own is not touched. The
state keeps its phase, its tier and its gates, and a gate earned before keeps its receipt: a page the
move rewrites (the markers of a managed block) is sealed again, but only on a receipt the journal
shows a validator wrote. The journal gets one line naming what moved.

When a file exists under both names it refuses and changes nothing, because which of the two is the
pipeline is not something to guess: keep one of each pair and run it again,
`python3 <the plugin or .daw>/scripts/migrate_legacy.py --repo .`. Interrupted, the next run
finishes it: every move is a rename, and the state goes last.

### Taking it out

```bash
bash /path/to/dilux-agentic-workflow/uninstall.sh .        # shows the plan, then asks
bash /path/to/dilux-agentic-workflow/uninstall.sh . --plan # just the plan, changes nothing
```

It removes the method, the runtime, each installed tool's wiring, the activation block and the
`.gitignore` rules — **and nothing else**. What is DAW's is read from the manifest, not guessed from
directory names: `.claude/` is Claude Code's directory and your own skills live there too, so they
stay. Your hooks in `settings.json` stay while DAW's are unwired, which matters more than tidiness —
hooks left pointing at deleted scripts fail on every session afterwards.

**`docs/` is never removed.** The PRDs, specs, threat models and verification reports are the record
of what was decided and why. Uninstalling the tool is not a reason to lose them.

A DAW file you have edited since installing is kept and reported; `--force` removes those too.
The project's own settings, `.daw/config.yml`, are kept as well: they are the project's, not DAW's.

---

## Set the project up: `/daw-init`

A project's DAW settings live in **`.daw/config.yml`**, committed with the project and validated
against [`daw/config.schema.json`](../daw/config.schema.json). The plugin stays the same on every
machine and for every project; this file is what makes one project different. When DAW starts in a
repository without it, it offers **`/daw-init`**, which asks nothing and writes the file:

```yaml
version: 1
```

Where the repository has no `openspec/` folder, `/daw-init` also lays out OpenSpec's:
`openspec/project.md`, `openspec/specs/` and `openspec/changes/`. A new ticket's what is an OpenSpec
change, `openspec/changes/<ticket>-<name>/`, and the ticket's state records that (`what: openspec`)
when it leaves CLASSIFY; there is no format to choose. Running `openspec init`, for the OpenSpec
CLI's own agent files, stays your step: `/daw-init` only suggests it, and never reaches the network.

`openspec/specs/` says what the product does today, and DAW keeps it true: on the way into CLOSEOUT a
new FEAT's change is applied to it and archived, in the ticket's own commit, with no OpenSpec CLI
and no step of yours. A new BUG that restores what is described leaves it as it is, and its
approved document says why in one line, `**Described behaviour:** unchanged — <why>`, which the ticket's
receipt keeps; a BUG that alters it writes a change, as a FEAT does. Nobody edits `openspec/specs/` by
hand: a fix that did is refused on the way into CLOSEOUT, naming the file. When the branch takes the default branch, `python3 .daw/scripts/daw.py specs
apply` writes the change again over what the other tickets left: both stay when they touch different
requirements, and when they touch the same one it stops and shows both versions. `openspec/` must not
be in `.gitignore`. A ticket under way when DAW was updated (its state has no `specs`) works as before:
it owes no line, and you archive its change with `openspec archive` after the merge.

**A new ticket is opened with a type, `FEAT`, `BUG`, `DOC` or `TASK`, and nothing else.** `FEATURE`, `FIX`
and `QUICK-FIX` are refused, naming the type that replaces each: a script that calls
`daw new` with one of them has to pass the type instead (`--type FEAT` where it said FEATURE). Nothing changes for a ticket that is already open: its journal is what says it was open before. If that journal was lost, restore it from a backup, or the hook refuses the ticket as a new one.

A ticket keeps the path it was opened under. One opened with a tier goes on and closes as it would
have before the update, and `daw verify` still passes the ones already closed. A ticket opened with a type
(`--type FEAT`, `BUG`, `DOC` or `TASK`) walks `.daw/rules/transition-graph-2.json`: update `.daw/` whole,
because its scripts without that file refuse the ticket and name it.

Skipping it keeps today's flow: a project that sets nothing runs on the schema's defaults. The file
is written at IDLE only, so the settings do not change under a ticket that is running.

**`spec-format` is retired (0.58.0).** It used to choose between DAW's own PRD and an OpenSpec
change. A file that still sets it loads, with a warning on stderr naming the file and the key, and
the key is ignored. A ticket classified before 0.58.0 has no `what` in its state and keeps the PRD
path until its CLOSEOUT; the format of its PRD is described in [`.daw/LEGACY-PRD.md`](../daw/LEGACY-PRD.md).

### Version 2: nested settings

`version: 1` stays flat `key: value` lines and means what it always meant. `version: 2` also reads
mappings nested up to four levels deep and lists of scalars, written `- item` under their key or
`[a, b]` on one line. It is still a subset of YAML, read without PyYAML: anchors, aliases, tags,
block scalars, flow mappings, a second document, a key written twice at any depth and a tab in the
indentation are refused, each naming its line. A version 1 file that nests or holds a list is
refused with "version 1 is flat; write `version: 2`". Never put a credential in the file: it is
committed, and DAW prints its values.

### Three levels

The same file can be written at three levels, and where it is decides its level, never what it says:

| Level | The file | Who writes it |
|---|---|---|
| `organization` | in a member of a family, the workspace's `.daw/config.yml`; in the workspace itself, and in a repository with no family (a standalone repository or a monorepo), the repository's own file | whoever sets the policy |
| `repository` | a member's own `.daw/config.yml` (there is none in the workspace or a repository with no family) | the repository |
| `user` | `~/.daw/config.yml` (`HOME` decides where) | you, for every repository you open |

A repository is the workspace itself when its `origin` remote is the Workspace slug, or when its
committed tree holds the family map (`daw-family.md` or `familia.md`). A map that is only in the
working tree, untracked, does not count; the `origin` remote is the clone's own git config, trusted
like the rest of it.

Every key of the schema says which levels may set it (`x-daw-levels`); a file that sets a key its
level may not, such as a user file setting `forge`, is refused naming the key and the file.
And every key says how a lower level may move what a higher one set (`x-daw-merge`):

| Direction | What a lower level may do | For example |
|---|---|---|
| `lower` | only lower a number | the organization allows 4 parallel tickets; a repository may set 2, not 6 |
| `higher` | only raise a number | a coverage floor of 80 may become 90, never 70 |
| `subset` | only drop items from a list | of the tools `[a, b, c]` a person may keep `[a, c]`, not add `d` |
| `superset` | only add items to a list | the checks that must pass, `[lint]`, may become `[lint, test]` but never lose `lint` |
| `allowed-in` | pick one of a list the organization declares beside it, which a repository may at most narrow | a role's model size must be one of the organization's `[small, medium]` |
| `stricter-enum` | move an ordered value only towards its strict end | a review level `normal` may become `strict`, not `loose` |
| `unasked` | write a reason that stands alone, unless a higher level's `asks` asks for it | the organization asks for `e2e` tests of `src/web/**`; a repository may not say `none` |
| `fixed` | nothing: only the organization sets it | a policy no repository may override |
| `own` | set its own value, which wins | a repository's test command, a person's model names |

A move against its direction is refused, naming the key, the file that tried, the file that set it
and both values. Nothing is silently clamped: fix one of the two files. To see what is in force and
which level set each value:

```bash
python3 .daw/scripts/daw.py config show          # key: value  (level)
python3 .daw/scripts/daw.py config show --json   # {"key": {"value": …, "level": …}}
```

A value that comes from the schema's default shows the level `default`. Under a plugin install, run
`daw.py` from the plugin's `daw/scripts/`.

### Where the organization's config lives, and when it is read

A repository is in a family when the `## Repo family` section of its committed `AGENTS.md` names a
`Workspace`: `owner/repo` on GitHub, `org/project/repo` on Azure DevOps (`/daw-init` asks, and
writes the section). A repository in two families is refused until that is decided.

The workspace's file is read **once per ticket, when the ticket leaves CLASSIFY**, by
`transition.py`, at the commit the workspace's default branch points at: through the forge first
(`gh api` on GitHub, `az repos show` and `az devops invoke` on Azure DevOps), then from a clone of
the workspace next to this repository (`../<workspace>`), fetched first. DAW never clones it. The
effective config is recorded in `.daw-sessions/config-<ticket>.json`, with the workspace's commit,
how it was read, and a digest of the organization and repository files (your user file is
recorded too, and left out of the digest: it holds no key a gate reads); the state's `config`
names that digest. For the rest of the ticket every reader of the config reads the record, so a
change in the workspace reaches the next ticket, never the one under way. A record edited after
CLASSIFY is refused as tampered.

It fails closed. When neither the forge nor a sibling clone answers, the ticket does not leave
CLASSIFY, and the refusal says how to fix it: log in (`gh auth login` or `az login`), run
`git fetch` in the sibling clone, or clone the workspace next to this repository. An older copy is
never used. A repository's file that relaxes a rule the workspace set is refused at the same
moment, naming the key, both files and both values.

### Where tickets are born: `tickets.id-source`

A ticket's ID comes from `daw new`, which pushes its ticket record to the registry branch
`daw/tickets` ([TICKET-RECORDS.md](TICKET-RECORDS.md)). Where the number comes from is the
organization's choice, `fixed` like `spec-format`:

```yaml
version: 2
tickets:
  id-source: counter   # the default: FEAT-001, FEAT-002, …; or `issue`: the issue's number
```

With `issue`, `daw new` opens the ticket's issue (GitHub, through `gh`) or a Task work item (Azure
Boards, through `az`), and the ID is `FEAT-<its number>`. In a family the issue is opened in the
workspace's repository, so every member shares one numbering. Changing the key on an organization that
already has tickets is not supported.

The key also says where "this ticket waits on that one" is written: in the ticket's record with
`counter` (`daw block`, `daw unblock`), in the forge's own relation with `issue`
([TICKET-RECORDS.md](TICKET-RECORDS.md#a-ticket-that-waits-on-another-154)).

Set the registry up once per repository (or once in the workspace, for a family):

```bash
python3 .daw/scripts/daw_init.py --repo . --registry
```

It creates the branch when it is missing and prints its protection: on GitHub a ruleset that
blocks force pushes and deletion and requires no pull request; on Azure DevOps a deny on "Force
push (rewrite history and delete branches)" and no required-reviewer policy. `daw new` creates the
branch too when it is missing, so skipping this step loses only the printed protection.

### How big a ticket may be: `split.criteria` and `split.modules`

A PRD with more acceptance criteria than `split.criteria`, or that touches more modules than
`split.modules` (the `- Modules: <name>, <name>` line of its proposal's Impact), is too big for one
ticket. DEFINE shows its split in the box that approves it, and the ticket does not go to PLAN until it
is split or a person keeps it whole, with their reason in the PRD
([TICKET-RECORDS.md](TICKET-RECORDS.md#when-a-ticket-is-split)). `split.criteria` is also how many
criteria one part takes with no written reason in the plan, which the record keeps.

```yaml
version: 2
split:
  criteria: 7   # the default; any number from 1
  modules: 3    # the default; any number from 1
```

Only the organization sets them (`fixed`): a repository cannot raise its own ceiling. They are asked in
DEFINE, from the config the ticket recorded when it left CLASSIFY, and when a split is written, and never
when one is read, so lowering them breaks no split already made and sends no ticket back from PLAN.

### The worker's identity: `worker.identity` and `run.full-access`

DAW's unattended worker (`daw worker` and `daw run`, which come in later versions) acts as an
identity of its own, never as the person whose machine it runs on. Both keys are the
organization's, `fixed`:

```yaml
version: 2
worker:
  identity:
    name: DAW Worker                 # the author and committer of the worker's commits
    email: daw-worker@example.org
    github: your-org-daw[bot]        # the GitHub App or machine user it acts as
    azure: daw-worker@your-org       # the service principal or account on Azure DevOps
run:
  full-access: false                 # true: the tool's widest permission mode, only with DAW_ISOLATED=1
  timeout-minutes: 20                # how long one run may last; a repository may only lower it
```

A worker refuses to start without `worker.identity`. Its forge credentials never go in the file:
they come from `DAW_GITHUB_TOKEN` and `DAW_AZURE_TOKEN` in its environment, or from the forge
CLI's login of the account it runs as. Interactive sessions keep your own identity.
[worker.md](worker.md) says how to create the identity on each forge, the permissions it needs, and
the tool's own login for unattended runs. [HEADLESS.md](HEADLESS.md) says how each tool runs
without a person, whether its hooks load then, and what a run may do.

### Protecting the workspace's config

The workspace's `.daw/config.yml` decides the rules of every member, so changing it should need
the review of whoever owns the policy. `/daw-init` prints the proposal; it changes no forge
setting.

- **GitHub:** in the workspace, add `/.daw/config.yml @your-org/your-team` to `.github/CODEOWNERS`
  and require a code owner's review in the default branch's protection.
- **Azure DevOps:** in the workspace, add a **Required reviewers** branch policy on the default
  branch with the path filter `/.daw/config.yml`
  (`az repos policy required-reviewer create … --path-filter /.daw/config.yml`).

## Pull requests on Azure DevOps

The `pr` gate and the open-PR line at session start ask the forge. On GitHub that is `gh`; on
**Azure DevOps Services** (`dev.azure.com`) it is the Azure CLI, `az`, with its `azure-devops`
extension. DAW reads which forge from the `origin` remote: `github.com` is GitHub, and
`dev.azure.com`, `ssh.dev.azure.com` and `*.visualstudio.com` are Azure DevOps. What it needs there:

```bash
az extension add --name azure-devops   # the `az repos` commands
az login                               # or: export AZURE_DEVOPS_EXT_PAT=<a personal access token>
```

DAW never reads, prints or passes the token; `az` reads it from the environment. It only reads from
the forge (`az repos pr list`, `az repos pr show`, `az account show`), and never asks `az` to bypass
a branch policy. Listing *your* open pull requests needs the signed-in account `az account show`
names: with a PAT alone, the session start says it could not check, instead of saying you have none.
When `az` or `gh` is missing, signed out, offline or failing, the gate refuses: it says that the forge
could not be asked, why, and to claim it again when it answers, never "there is no pull request". So on
GitHub and on Azure DevOps a ticket cannot close without its CLI.

A remote whose host is neither `github.com` nor Azure DevOps' own (a mirror, a proxy, GitHub Enterprise)
is asked through `gh`, unless `.daw/config.yml` says otherwise. When `gh` cannot answer there, no forge DAW
can ask is behind that origin (GitLab, say): the gate rests on the model's record, and says so. Name the
forge to hold such a remote to it, as a GitHub Enterprise repository does with `forge: github`:

```yaml
version: 1
forge: azure   # or github
```

`az` still needs the organisation, project and repository, and DAW reads them from the remote's path:
its last parts must be `<org>/<project>/_git/<repo>` (`https://git.example/mirror/acme/Shop/_git/checkout`)
or `v3/<org>/<project>/<repo>`, as on Azure DevOps itself. A remote whose path does not carry them
has nothing to hand to `az`: the gate refuses with that reason, and the session start says it too.

Azure DevOps Server (on-premises) is not supported.

### The repo family on Azure DevOps

A family whose workspace and members live in one Azure DevOps project is read through `az` too
([#90](https://github.com/DiluxOne/dilux-agentic-workflow/issues/90)): its `Workspace` field names
`<org>/<project>/<repo>`, and the members are the project's repositories.

- `family_impact.py` reads the map and each member at the head of its own default branch, whatever
  its name, with `az repos show`, `az repos ref list` and the `items` endpoint through
  `az devops invoke`, without cloning. A member `az` cannot read is reported unreachable and named,
  never an empty file.
- `family_catalog.py --sweep --org <org>/<project>` lists the project (`az repos list`) and reads
  each repository's tree from its zip export at the head it records. An archive member whose path
  escapes the scratch directory fails the extraction, links are never unpacked, and an archive
  declaring more than 2 GiB is refused.
- `family_catalog.py --propose-map` reads each cited file at its commit through the `items` endpoint,
  and with `--write` asks the `repositories` endpoint whether the map's project is public, clones and
  pushes with git's own login for `https://dev.azure.com`, and opens the pull request with
  `az repos pr create`, with no auto-complete ([`docs/FAMILY-FORMAT.md`](FAMILY-FORMAT.md#proposing-the-file)).

Every call passes `--detect false`, so `az` never infers an organisation from the directory it runs
in. As with the `pr` gate, this is *verified at the boundary* (against a fake `az`), *unverified in
the wild*. The family catalog (`family_catalog.py` without `--sweep` or `--propose-map`), its
`--org` bootstrap, `--stale` and the legacy multirepo index still talk to `gh` only, and refuse an
Azure DevOps workspace. A family whose members live on different forges is not supported.

## Running your tests: `tests.local`

DAW runs your project's tests itself only through the command you declare. `/daw-init` proposes one
from your files (pytest for `pyproject.toml`, `pytest.ini`, `setup.cfg` or `conftest.py`; `go test`
for `go.mod`; `npm test -- --testNamePattern=…`, which jest and vitest read as names, for a
`package.json` with a `test` script) and writes it when you confirm (`daw_init.py --tests yes`):

```yaml
version: 2
tests:
  local:
    command: "python3 -m pytest"        # the whole suite, run as an argument list, never a shell
    select: "{tests}"                   # added to run some tests: {tests} is their identifiers
    paths: ["tests/**", "**/test_*.py"] # test files; every other file a block lists is production
    timeout-minutes: 10                 # the default; a run killed is a failure
    required: false                     # true: a run that could not start is refused, not reported
```

All five are set at the `organization` and `repository` levels; `required` only moves towards
`true` (`stricter-enum`), and the rest are `own`. A block's Required tests are named by the first
token in backticks of each bullet (`` `tests/test_x.py::test_y` ``). Then
`python3 .daw/scripts/daw.py test red <block>` (before the block's code: each test exists and
fails) and `python3 .daw/scripts/daw.py test green <block>` (after: the block's tests and the whole
suite pass) leave receipts in `daw/tickets/<ID>/receipts/`. In CODE the pre hook refuses a write
to a block's production files before its red receipt, and VERIFY (F-VER-07) refuses a block with
no green receipt or one a production file changed after. Without `tests.local`, VERIFY reports the
tests as not proven. DAW does not set up environments or services for the tests: a command that
cannot start is recorded as `skipped`.

### Measured coverage: `tests.coverage`

Beside `tests.local`, `tests.coverage` names the coverage report your command writes, so coverage
is measured instead of reported by the model. `/daw-init` proposes it when it recognises the tool
(pytest-cov: `--cov --cov-branch --cov-report=xml:coverage.xml` on the command; a jest or vitest
coverage provider, c8 or nyc: `coverage/lcov.info`), and installs nothing:

```yaml
tests:
  coverage:
    report: coverage.xml    # relative to the repository; never absolute, `..` or a symlink
    format: cobertura       # or lcov
    floor: 90               # the default; a lower level may only raise it
```

`daw test green <block>` then reads the report its whole-suite run wrote and records, in the
receipt `test-coverage.json`, the lines the change adds or changes against its merge base with the
default branch (covered or not, where the report lists them), the totals, and the merge base's own
total, measured once per merge base by running the same command in a temporary worktree. VERIFY
(F-VER-08) refuses the change's lines under the floor, naming the lines; a total lower than the merge
base's, with both numbers; a floor lowered against the merge base's config; and, as **not
measured**, a report that is missing, malformed, older than the run, or of files that changed
since. Cobertura carries no function figure, so functions are not measured with it. Without
`tests.coverage`, VERIFY says the coverage is the model's report, not measured.

### Test levels: `tests.levels`

Also beside `tests.local`, `tests.levels` says which levels of tests the project has: `unit`,
`integration` and `e2e`. Each is either set up or, alone, not needed and why:

```yaml
version: 2
tests:
  levels:
    unit:
      paths: ["tests/unit/**"]           # this level's test files
      command: "python3 -m pytest"       # how it runs, as in tests.local
      select: "{tests}"
    integration:
      none: "it talks to nothing else"   # why it needs none: no other key beside it, never empty
    e2e:
      asks: ["src/web/**"]               # the files whose change asks for a test of this level
      ticket: "FEAT-012"                 # asks and no paths: not set up yet, and what sets it up
      blocks: true                       # false when unset
```

All are set at the `organization` and `repository` levels. An organization asks for a level with
`asks`, and a repository can not drop it: it may add globs to `asks` and never take one out
(`superset`), it may move `blocks` only towards `true` (`stricter-enum`), and it may not write
`none` over a level whose `asks` is not empty (`unasked`). A repository that does not name the
level drops nothing: what is asked stays in force. The rest are `own`. Where nobody asks for a
level, the lower file decides its form: its `none` takes out what the higher file set for that
level, and a level it sets up takes out the higher file's `none`.

The `paths` of every level count as test files beside `tests.local.paths`: the pre hook lets an
e2e file be written before the block's red receipt, `daw test red|green` finds a block's tests
under the `paths` of the level each one says, and one that changes after the green run does not make its receipt stale.

`/daw-init` proposes a level for each folder it finds: `tests/<level>/` or `test/<level>/`, and
`e2e/` for `e2e`, with the command it proposes for `tests.local`, or `npx playwright test` for
`e2e` when there is a `playwright.config.*`. It proposes no `asks` and no `none`, which are yours
to say (until you write the `asks` of `e2e`, no changed screen is asked for its test, below), and writes the rest when you confirm (`daw_init.py --levels yes`, with `--tests yes` in the
same run to write both).

**What a spec owes once a level is declared** (F-SPEC-27). Each test of a spec's **Required tests**,
or of a fix-plan's `## Tests`, says its one level right after its name in backticks:

```markdown
- [ ] `tests/unit/test_total.py::test_rounds_half_up` (unit) — validates AC-01
- [ ] `e2e/checkout.spec.ts::pays with a card` (e2e) — validates AC-02
```

`validate_spec.py` then refuses, naming what is wrong:

- a test with no level, or with more than one;
- a test whose file is not under the `paths` of its level (a level that is not declared, or has
  `none`, has no `paths` to be under);
- a file the spec changes that matches a level's `asks`, when no test of the whole spec is of that
  level. A test file asks for nothing.

A level with `asks` and no `paths` is **not set up yet**. A spec that changes a file asking for it gets
a warning with the file, the level and its `ticket`, and goes on; with `blocks: true` it is refused
until the level has its `paths`. That holds for every ticket, the one that sets the level up too, so
that one should change no file that asks for it. A ticket keeps the levels recorded when it left
CLASSIFY, and a spec approved before the project declared any is not asked for the mark.

**A changed screen owes an e2e test before VERIFY closes.** DAW does not guess what a screen is: it is
a file the `asks` of `e2e` matches and that is no test file. Where `e2e` has both its `asks` and its
`paths`, the edge VERIFY → CLOSEOUT is refused, naming the screens, when the ticket really changed one
(it differs from the merge base with the default branch, a removed or renamed one too) and no e2e test
goes with it. It asks every ticket opened with a type, with a spec or without one. What counts, under
the `paths` of `e2e`, is a test that is there and is not skipped:

- in a file the ticket added or edited. In a language DAW does not read (the list is below), the file
  being there is enough;
- or marked `(e2e)` in the spec or in the fix-plan: a test that was there already and covers the
  screen. The mark of a test nobody wrote does not count.

DAW looks the test up and does not run it here, nor can it say that it exercises that screen: that is
for who reviews. `daw verify` asks the same of the commits alone (`V9-screen`). A level with no
`asks`, or with no `paths` yet, asks for nothing here. The levels are the ones the ticket recorded when it left
CLASSIFY.

**No test is lost without a criterion that asks for it.** With `tests.levels` set, VERIFY
(F-VER-10) compares the test files with the merge base with the default branch and refuses, by
name, a test that is removed or newly skipped. A test that moves to another test file is not lost;
a renamed one is removed. An acceptance criterion excuses it when it names the test and says so
("`test_old_login` is removed"); on a BUG with no PRD, a step of the fix-plan does. It reads Python,
JavaScript, TypeScript, Go, Java, Kotlin, C#, Rust, Ruby and PHP, runs nothing, and names a changed
test file in any other language as not checked. The comparison needs the merge base: a shallow
clone, or one with no `origin/HEAD`, `main` or `master`, is refused with what to run. Without
`tests.levels`, nothing is refused, and the verdict says that the levels were not checked
(F-VER-09).

**Each test runs, and is proven, at its level.** `daw test red <block>`, `daw test green <block>` and
`daw blocks` run each test with the command of the level the spec marks it with:

- the level's `command`, with its own `select` or, when it sets none, `{tests}` (never
  `tests.local.select`, which is another runner's);
- a level with no `command`: `tests.local.command`, with the level's `select` if it has one;
- a test with no single level: `tests.local`, as without levels.

`timeout-minutes` and `required` are always `tests.local`'s, and `tests.local.command` has to be set: after
the block's tests, green runs the whole suite with it, once. Name there what you want every block to
pay for; a level's whole command is never run. The receipts keep, under `levels`, each level's
command, tests and result, and VERIFY (F-VER-09) refuses, naming the block, the test and the level:

- a test whose file is not under its level's `paths`, in a spec or a fix-plan;
- a test with no red run, or no green run, recorded at its level. A green is earned by running it. A
  red needs the block's code away: set it aside, run `daw test red <block>`, put it back.

So put each test in a block that adds code it needs, and run red before that code: an e2e test in a
last block that only lists tests passes from the start, and never earns its red. A level whose command cannot
start (the runner is not installed) leaves a `skipped` receipt that names the level: a warning that
the tests are not proven, a refusal under `tests.local.required: true`. The other levels and the
whole suite run all the same, and a failure there is a failure. A fix-plan has no blocks, so the
verdict warns that its runs are not proven. Without `tests.levels`, nothing of this applies.

With `parallel.blocks` above 1, a level's command may run in two worktrees at the same time. One that
opens a fixed port, as many e2e runners do, can clash with itself: let the command pick a free
port, or leave `parallel.blocks` at 1.

A ticket already in CODE when DAW is updated to this version has receipts with no `levels`, which
F-VER-09 refuses: run green again, and red with the block's code set aside.

## The steps a change owes: `daw steps`

```bash
python3 .daw/scripts/daw.py steps --type BUG --file src/auth.py --file docs/guide.md
python3 .daw/scripts/daw.py steps --type FEAT --owe threat
python3 .daw/scripts/daw.py steps FEAT-007          # what that ticket owes
```

It prints each step the change owes, with the rule that asks for it and, when a path does, that path
in brackets. `--type` is `FEAT`, `BUG`, `DOC` or `TASK`; `--file` is a path from the repository's
root, once per file; `--owe` adds a step, and no flag takes one away. An ID goes alone: the ticket's
state says the rest ([What a ticket owes](#what-a-ticket-owes)). Exit 0 = printed, 2 = the ticket, the
settings or the built-in rules cannot be read, or an argument is wrong (the reason on stderr).

The steps, in their order: `cause`, `change`, `spec`, `threat`, `test-first`, `bug-test`, `sast`,
`verify`, `commit`, `pr`. What asks for each:

| What | Owes |
|---|---|
| every change | `commit`, `pr` |
| a `FEAT` | `change`, `spec` |
| a `BUG` | `cause`, `bug-test`; and `spec` when it names more files than `steps.bug-files` |
| a `DOC` or a `TASK` | nothing more by itself |
| a path of kind `documentation` | nothing more |
| a path of kind `code` | `test-first`, `sast` |
| a path of kind `instructions` (what an agent obeys: `SKILL.md`, `AGENTS.md`, `.claude/`…) | `spec`, `test-first`, `sast` |
| a path of kind `interface` (what others depend on: `*.proto`, `openapi*`, `cli/`…) | `change`, `spec`, `test-first`, `sast` |
| a path of kind `sensitive` (`*auth*`, `api/`, `migrations/`, `.github/workflows/`…) | `change`, `spec`, `threat`, `test-first`, `sast` |
| a path nobody can judge | every step (`cause` and `bug-test` only in a `BUG`) |

`verify` is owed exactly when `spec` is. A change whose every file is documentation owes only
`commit` and `pr`, whatever its type. With no `--file`, the steps a file could still ask for are
listed as "decided when the Spec or the cause names the files".

A path takes every kind it matches and the strictest counts. A document for people, such as
`docs/auth.md`, is sensitive only by a rule you add. A path nobody can judge is one that no rule
knows, that is absolute, that holds `..`, that is not written as git writes it (`./a`, `a//b`,
`a\b`), or that is unreadable: a folder, a link, a control character. A file that does not exist yet
is fine.

The built-in rules are in [`daw/rules/path-rules.json`](../daw/rules/path-rules.json). They know no
`package.json`, `Dockerfile` or `*.tf`, so each of those owes every step until you say what it is:

```yaml
version: 2
steps:
  paths:                              # globs, added to the built-in ones
    sensitive: ["src/billing/**"]
    code: ["infra/**/*.tf"]
    documentation: ["docs/**/*.png"]  # only where nothing stricter matches
  bug-files: 3                        # 3 when unset; tests and documentation do not count
```

`paths` takes `sensitive`, `interface`, `instructions`, `code` and `documentation`. A glob goes from
the repository's root and ignores case: `**` is any number of folders, `*` and `?` stay inside one,
and there is no `[ab]`, `{a,b}` or `!`. One that can never match (empty, absolute, with `..`) is
refused. Both keys are set at the `organization` and `repository` levels: a repository may add globs
and never take one out (`superset`), and may only lower `bug-files` (`lower`). Outside a ticket the
command reads the files on this disk, so in a member of a family it does not see the workspace's
rules; inside one it reads the settings the ticket recorded.

### What a ticket owes

A ticket opened with a type (`FEAT`, `BUG`, `DOC`, `TASK`) is asked for the gates whose steps it
owes, and passes the others. A ticket opened before, with a tier (`QUICK-FIX`, `FIX`, `FEATURE`) or
with a type when DAW had no steps, is asked for every gate of its path, as before.

| Gate | Its steps |
|---|---|
| `define` | `change`; in a `BUG`, `cause` too |
| `spec`, `threat`, `sast`, `verify`, `commit`, `pr` | the step of that name |
| `tests` | `test-first`; in a `BUG`, `bug-test` too |

Its files come from four places, added together:

- **The box**: `transition.py --to DEFINE --type DOC --file docs/guide.md …`, once per file, and
  `--owe <step>` for a step you want besides. They go on the edge out of CLASSIFY and hold until the
  ticket closes, in the state's `steps`.
- **The cause of a `BUG`**: in `docs/daw/specs/rca-<ID>.md`, a `## Files` heading and under it one
  line per file, `- <path>`, and nothing else.
- **The Spec**: the **Files** of its blocks, or the path each step of a fix-plan names.
- **What the branch really changed**, once the ticket entered CODE: every file that differs from the
  merge base with the default branch, in the working tree or staged, and the new ones git would take.
  A rename is its two paths, and a deletion counts. These only add: a file that was named and never
  touched still owes its steps. What the default branch brings in a merge is not the ticket's.

It owes every step, and `daw steps <ID>` says why, when nobody can tell which files it changes: a
`DOC` or a `TASK` with no `--file`, a `BUG` whose cause names none, a `FEAT` past DEFINE with no
Spec; a cause or a Spec that is there and names no file or cannot be read; a recorded config that was
edited; or, from CODE on, a git that does not say what changed (a clone with no default branch, say).

On each edge, the gates the ticket passed are in the history entry, in the journal and in
`history.md`, with the reason: `passed: define (a DOC owes no `change` for the files it names)`. The
hooks and `daw verify` compute them again, so an entry written by hand is refused. When a Spec names,
or the branch changes, a file that makes an earlier step owed, the next edge is refused, and so is the
next move of the block marker (`--block`): the refusal names the step, the rule and the file. `daw
verify` asks the same of the commits alone, so what no hook saw fails the pull request by name.

**A sensitive file is not written before its threat model.** When the ticket passed that step, the
write hook refuses the first write of the file, in CODE or CLOSEOUT, and names the step and its
commands. No other step stops a write.

**The step is earned where the ticket stands**, in CODE, VERIFY or CLOSEOUT, with its document, its
validator and the claim:

```bash
python3 .daw/scripts/validate_threat.py docs/daw/security/threat-<ID>.md --tier <TYPE>
python3 .daw/scripts/transition.py --claim threat --write
```

The ticket, its branch, its commits, its receipts and its block marker stay as they were. Any gate an
earlier edge passed and the ticket owes now is claimed so; `spec` needs the impact scan too. Going back
to the phase of the step, one phase at a time, earns it as well.

`history.md` says which file asked for it, once for each file:
`- <when> · step added in CODE · spec, threat · <rule> [src/auth/login.py]`. It is written when a write
is refused, and when the marker or an edge finds a file git tracks. From then on the step is owed,
also if the file is put back or was never written.

What DAW writes by itself is not the ticket's: its folder `daw/tickets/`, its runtime, the `.md`
documents under `docs/daw/`, `openspec/changes/` and `openspec/specs/`, and the lines its hooks add to
`.gitignore`. Anything else there counts, a script under `docs/daw/` too.

Four limits, on purpose:

- **A file no rule knows owes every step**, named or changed: a `package.json`, or a coverage report
  nobody ignores. Before the ticket is opened, say what it is in `steps.paths`, or ignore what nobody
  commits: `.gitignore` is such a file too, and the settings are the ones the ticket recorded.
- A `DOC` or a `TASK` that owes `spec` and not `change` (a `SKILL.md`, say) still needs an OpenSpec
  change, because the Spec's validator asks for one.
- A threat model is checked against the Spec. Only a `BUG` with no Spec has it checked against the
  files of its cause: a `TASK` with `--owe threat` and no Spec cannot earn that gate. So when a
  sensitive file comes up in a ticket of another type, its Spec is claimed first.
- The write hook does not see a file that a shell command writes. The block marker, the next edge and
  `daw verify` ask for its steps.

## A required pull request check: `daw verify`

A ticket's proof is committed in `daw/tickets/<ID>/`, so CI can check it. `daw verify` recomputes
every receipt with its validator on the committed artifacts, replays the journal and checks the
recorded config, and fails naming what was edited after DAW wrote it. The install ships a GitHub
Actions workflow and an Azure Pipelines definition in `.daw/ci/`; DAW changes no forge setting, and
[`CI.md`](CI.md) says what each rule checks and how to make the check required (a ruleset or branch
protection on GitHub, a build validation policy on Azure DevOps).

## The file you have to write

`AGENTS.md` is the one part of the install you own — your stack, your architecture conventions, your
domain glossary. **Read [`AGENTS-MD.md`](AGENTS-MD.md) before you edit it.** DAW manages exactly one
block inside that file, and a heading the method looks up and does not find fails **quietly**: the
pipeline runs on, knowing nothing about your project.

## Requirements

- **Python 3** on your PATH — the transition validator and the hook gate.
- **Git.** The pipeline assumes a real repository.
- **`gh`** (GitHub) or **`az` with the `azure-devops` extension** (Azure DevOps), signed in, for the
  `pr` gate, which closing a ticket needs. With an origin on any other host the gate rests on the
  model's record, and says so.
- One of the six supported tools.

> **Codex and Gemini quarantine project hooks.** Both fingerprint what a repo brings and refuse to
> run it until you approve it. Run `/hooks` in either after installing, or the gates are decoration.
> A headless run on a checkout whose hooks were never approved has no gates, so DAW refuses to run
> either unattended ([HEADLESS.md](HEADLESS.md)).

## Tickets on origin: the push, the heartbeat and the lease

Every step of a ticket is committed on its branch and pushed to `origin` (never forced), and a
ticket can be reserved by one session with `daw.py take <ID> --session <id>`
([`docs/METHOD.md`](METHOD.md#tickets-on-origin)). Three settings, set only by the organization
level of `.daw/config.yml` (a `version: 2` file):

```yaml
version: 2
tickets:
  heartbeat-minutes: 5         # how often the owner's heartbeat moves (fixed)
  lease-minutes: 30            # a silent owner is orphaned after this… (only goes down)
  clock-tolerance-minutes: 5   # …plus this, for clock drift (fixed)
```

- **Keep the machines' clocks synchronised** (NTP). The taker measures the owner's last heartbeat
  with its own clock; the tolerance absorbs drift, not a clock that is hours off.
- **Origin must accept these pushes.** The ticket's branch (`feat/<ID>-…`, `fix/…`, never the
  default branch) and the refs `refs/daw/heartbeat/*` are pushed by the person's or the worker's
  git identity, as plain fast-forwards. Branch protection or a ruleset that refuses them stops
  every transition with the reason. Do not allow force pushes on them: a forced push is the one
  thing DAW cannot see.
- **What goes to origin**: the owner's git identity, hostname, process id and its start time, in
  the ticket's `state.json`. No secrets and no paths.
- **No `origin`**: DAW commits locally, says so, and `daw.py take` refuses: there is nothing to
  reserve against.

## Where a ticket stops on its own: the limits

A ticket that keeps failing, or runs too long, is **parked** (#109): `parked` in its state names the
reason, every forward transition is refused naming it, and `daw.py unpark <ID> --answer "…"` (or
`--approve` for a go-back) lets it go on, starting that limit's count again. Three settings, set by
the organization or the repository level of `.daw/config.yml` (a `version: 2` file), each of which
a lower level may only lower:

```yaml
version: 2
limits:
  gate-attempts: 3     # failed validations of one artifact; also F-PRD-LOOP's and F-SPEC-LOOP's ceiling
  review-rounds: 3     # failed review rounds of one block
  ticket-minutes: 180  # minutes of headless runs (`daw run`); an interactive session never counts
```

`daw.py park <ID> --question "…"` parks a question for a person, `daw.py report <ID>` shows why a
ticket is parked, and the ticket record's row says `parked: <reason>`
([`docs/TICKET-RECORDS.md`](TICKET-RECORDS.md)).

`unpark` is a person's command: the hook refuses it in the agent's shell, so a stop waits for
someone. That refusal reads the command's text (`daw unpark`, `daw.py unpark`, `unpark(`, an
import of it), so it is a guard, not a sandbox: a script file written first and then run, or a
spelling split across variables, is not matched. A `parked` cleared or set by hand, with no
`daw unpark` or `daw park` in the journal, is still reported by the post hook.

## Several blocks at once: `parallel.blocks`

CODE implements a FEAT's blocks one by one. One setting lets the ones that do not wait for each
other run at the same time (#118), each in a headless run and a worktree of its own:

```yaml
version: 2
parallel:
  blocks: 3     # at most three blocks at work; 1 when unset, and then nothing changes
```

The organization sets the most, and a person may lower it in `~/.daw/config.yml`, or raise their own
when the organization sets none. A repository cannot set it. The order is the spec's: every block says
what it waits for, `**Depends on:** none` or `**Depends on:** 1, 3`, and two blocks that list the same
file must declare an order. Past CLASSIFY a ticket keeps the value it recorded. It needs a tool whose
hooks load headless, and DAW committed in the repository (or installed as a plugin). What happens, what
it costs and when to leave it at 1 are in [HEADLESS.md](HEADLESS.md#several-blocks-at-once-parallelblocks).

## A model for each role: `models`

By default DAW names no model: a subagent runs on what the tool gives it, the session's on most
tools. Two settings change that (#115), each at its own level of `.daw/config.yml` (a `version: 2`
file). The organization says how large a model each role gets, never which one:

```yaml
version: 2
models:
  roles:
    implement:
      size: small                  # what the role starts on
      allowed: [small, medium]     # what a repository may pick for `size` and `escalate`
      escalate: [medium]           # in CODE, the larger sizes a failing block climbs to
      after: 2                     # failed review rounds of a block for each step (2 when unset)
    audit:
      size: large
```

And you say which model each size is on the tool you use, in **your** file, `~/.daw/config.yml`:

```yaml
version: 2
models:
  sizes:
    claude:
      small: haiku
      medium: sonnet
      large: opus
```

| Role | Who runs on it |
|---|---|
| `define`, `plan` | the phase's own session, in a headless run (`daw run`) |
| `implement` | the implementer subagent, or the implementer's own run with `parallel.blocks` above 1; in a headless run of CODE on a tool that cannot choose a model per subagent, the run's own session |
| `review` | the module verifier in CODE |
| `audit` | the architecture and security auditors, and PLAN's impact scan |
| `verify` | the module verifier outside CODE; VERIFY's own session in a headless run |

- **Who may move what.** A repository may pick another `size` among `allowed`, drop items from
  `allowed` and `escalate`, and lower `after`. Anything else is refused, never moved to the nearest
  value. With no `allowed`, nothing narrows `size`: declare it when the limit matters.
  `models.roles` in your own file is refused, and so is `models.sizes` in a repository's.
- **The ladder.** After `after` failed review rounds of a block, its next attempt gets the next
  larger size of `escalate`, from the smallest up, and stays at the last. With the example, attempts
  one and two run on `small` and the third on `medium`. The rounds are the ones
  `limits.review-rounds` counts, so with its default of 3 the ticket parks after that third attempt
  fails too, and `daw unpark` starts both counts again. Only CODE climbs: `escalate` does nothing
  for a role outside it.
- **When nothing is chosen** (no size for the role, no model for the size, a value the tool does not
  take, a tool that cannot choose, a config that cannot be read), the call goes on as it came, on
  the session's model, and the journal records `inherit` with the reason. `daw report` lists it
  ([MEASURING.md](MEASURING.md)).
- **An interactive session keeps its own model**: it is yours to set in the tool.
- **What is recorded.** The model names you write go into the ticket's journal, which is committed;
  nothing else of your file does through this. Past CLASSIFY the roles are the ones the ticket
  recorded, and the names always come from your file as it is now, so a ticket you take over runs
  on your models.

| Tool | A model per subagent | A headless run's own model |
|---|---|---|
| Claude Code | yes: `haiku`, `sonnet`, `opus` or `fable`. Its subagent call takes an alias, not a full model ID, so a size mapped to a full ID stays on `inherit` there | yes, an alias or a full ID |
| OpenCode | no: `inherit`, journaled for each subagent | yes (`provider/model`) |
| Codex CLI, Copilot CLI, Cursor, Gemini CLI | no: and their hooks do not see the subagent, so the report names the tool once | yes, wherever `daw run` starts the tool ([HEADLESS.md](HEADLESS.md)) |

On Claude Code the model is set when the subagent starts, by the hook on its call, and not in
`.claude/agents/`: those files are committed, so one person's models would become everybody's, a
plugin install writes none, and a file cannot change between two attempts. The agent files keep
`model: inherit`. A project installed before this version gets the hook when you reinstall it.

## Working in parallel

State is **one per directory**, so two sessions on the same folder will step on each other whichever
tools they are running. Every adapter registers its session and warns you when it sees another one
alive. For real parallelism, give each ticket a worktree — each gets its own state:

```bash
git worktree add ../myapp-FEAT-002 -b feat/FEAT-002
```
