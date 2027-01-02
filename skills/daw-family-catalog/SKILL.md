---
name: daw-family-catalog
description: >
  Regenerates the workspace's family catalog from each member repo's own
  `## Repo family` declaration — derived, never hand-edited, so it cannot rot.
  Trigger: /daw-family-catalog, standing in a family's workspace repo.
---

# Skill: /daw-family-catalog

## What it is

The consolidated answer to "what does each repo of this family do", built the
only way a catalog survives: **derived from the declarations that travel with
each repo's own code**, on demand, with every row recording exactly which
version of which file it came from. Hand-maintained catalogs rot the week
after they are written; a derived one cannot drift further than one re-run.

Membership is self-declared: a repo is in the catalog if and only if its
`AGENTS.md` carries a `## Repo family` section whose `Workspace` names this
repo. Joining is adding the section; leaving is removing it — and a departure
is annotated in the block on the next run, never silent.

## Execution

Standing in the workspace repo:

```bash
python3 .daw/scripts/family_catalog.py            # derive and write
python3 .daw/scripts/family_catalog.py --check    # fresh? exit 0/3, writes nothing
```

(Under a plugin install the script lives in the plugin's method tree; resolve
it the way every DAW script is resolved — the repo's `.daw/` first, the plugin
root second.)

- Enumeration: the workspace owner's repos via the **user's own `gh`** (no
  credential is ever stored by DAW), or `--repos a,b,c` explicit, or
  `--local <dir>` to read sibling clones offline.

## The mechanical sweep — the half a script owns

```bash
python3 .daw/scripts/family_catalog.py --sweep --org ACME    # facts, no prose
python3 .daw/scripts/family_catalog.py --sweep --repos a,b,c [--facts-out FILE]
```

The catalog above reads what each repo DECLARES about itself. The sweep reads
the repo itself: every tree pulled from its **tarball**, never a clone —
looking at a repository needs its files, not its history, and at organisation
scale the history is the whole cost.

It writes facts, not prose: the top-level layout, the manifests, the README's
head, and every path that matches a structural pattern (routes, controllers,
events, migrations, schemas, API descriptions, workflows) — **each fact
carrying the path it came from**, and each repo carrying the SHA it was read
at. No model runs here.

The path is not decoration. It is what a later row of prose must CITE, and it
is what makes the refresh cheap: a repo is re-read when one of the paths its
row cites has moved, not on every commit.

Every repo lands in the file, readable or not: one that could not be read is a
row with a reason. A sweep that drops what it could not read reports a smaller
organisation in green, which is the one outcome this method spends its checks
preventing.
- Output: the managed block in `docs/daw/family-catalog.md`
  (`BEGIN/END DAW CATALOG`). Outside the markers the file is the user's;
  inside, no hand writes — the header says so.
- A member whose `AGENTS.md` cannot be fetched is kept and marked
  `(unreachable: …)`: "the forge fell over" and "no longer a member" must
  never read the same.

**Print the script's output VERBATIM.** A run without the script's own lines
catalogued nothing, whatever the prose around it says.

## After a run that changed the file

Show the diff and offer the ordinary commit (`daw-commit` conventions). The
catalog is a derived document: committing it is bookkeeping, and a `--pr`
detour is only worth it where branch protection demands one.

## The other direction: propagating the map

```bash
python3 .daw/scripts/family_catalog.py --write-members --local ~/repos [--push]
```

The owner's decision (2026-08-26): the family's map is AUTHORED once,
centrally, in the workspace's `daw-family.md`, and the routine PROPAGATES it —
creating or updating each member clone's `## Repo family` section and
committing IN that clone under the user's own git identity. This is the user
administering their own repositories with their own credentials — the
installer's class of act; what stays forbidden is a pipeline SESSION writing
across repos. Only the section is touched (the rest of each `AGENTS.md` is
its repo's own), an unchanged map writes nothing, and pushes are listed
rather than taken unless `--push`.

## The prose half, and the gate it must pass

The sweep gathers facts. The **renglón** (one line per repo, so a question can
pick which repos matter) and the **ficha** (half a page, for a repo that was
picked) are prose, and prose is the model's half. Write them against the facts
file, never against memory, and then submit them:

```bash
python3 .daw/scripts/family_catalog.py --admit docs/daw/store [--facts FILE]
```

**The store's shape** — two files, both managed blocks:

`renglones.md`

```
<!-- BEGIN DAW ROWS -->
| Repo | SHA | Renglón |
|---|---|---|
| rewards-api | 89abcde | Motor de promociones legacy; resuelve el tope por usuario en el camino de pago. |
<!-- END DAW ROWS -->
```

`fichas/<repo>.md`

```
<!-- BEGIN DAW FICHA --><!-- repo: acme/rewards-api · sha: 89abcde -->
| Afirmación | Archivo |
|---|---|
| Publica cashback.start | events/publisher.js |
<!-- END DAW FICHA -->
```

**Every claim names the file it comes from.** That is the rule the gate
enforces and the reason the ficha is worth anything: a sentence with a file
beside it can be checked by the next reader, and a repo can be re-read when
that file moves rather than on every commit.

**What the gate checks** — the three things a script can:

1. **Coverage.** Every repo the sweep read has a row. A store that omits
   repos answers "who do I hit?" over a smaller organisation, in green.
2. **No invention.** No row names a repo the sweep never saw.
3. **Citations resolve.** Every claim's file is one the sweep actually found
   in that repo, and the ficha's stamped SHA is the one it was read at.

**What it does NOT check, and says so on every run: that a claim is TRUE.** A
file that exists is not a claim that holds. What the gate buys is that every
claim points at something real in a real commit, that the whole sweep is
accounted for, and that a ficha written against an older commit cannot pass as
current. The truth of the sentence stays a human reading — and the store says
which commit to read it against.

Exit 3 refuses the store and **names every problem**, not the first: a gate
people walk once per defect is a gate people route around.

## The refresh — which rows actually have to be re-read

```bash
python3 .daw/scripts/family_catalog.py --stale docs/daw/store [--org ACME]
```

At organisation scale the sweep is affordable once and unaffordable on a
schedule: a thousand repositories move every week, and re-reading all of them
because their SHA changed costs what never having indexed anything costs.

So the SHA is not the question. "Did this repo move" is almost always yes and
is worthless on its own; **"did it move where a row leans"** is the question,
and the citations make it answerable. A row is stale when the diff since it was
read:

- **adds or removes a file** — a new file is cited by nobody, precisely because
  it did not exist when the row was written, so this is the filter that catches
  a seam added after the sweep;
- **touches a file its ficha cites**;
- **lands on a structural path** (routes, controllers, events, migrations,
  schemas, API descriptions).

Anything else leaves the row true and the repo is not re-read. A comparison the
forge could not make counts as **stale**, never as fresh: the failure of a
freshness check must not read as freshness.

Exit 3 when something is stale, and the run prints the exact re-sweep to run —
only the repos that need it. What closes the gap the three filters leave is the
full re-sweep run cold now and then, plus the fact that every row carries the
commit it was read at, so "this row is behind" is always answerable.

## The family map, proposed from cited lines

`families.yml` ([the format](https://github.com/DiluxOne/dilux-agentic-workflow/blob/main/docs/FAMILY-FORMAT.md))
says which repositories change together. Nothing in DAW reads it in a ticket
yet: this prepares it.

```bash
python3 .daw/scripts/family_catalog.py --propose-map evidence.json    # prints families.yml
python3 .daw/scripts/family_catalog.py --propose-map evidence.json --map-repo acme/.families --write
```

You write the evidence from the sweep's facts and from the files themselves,
one membership for each pair of repositories where one needs the other:

```json
{
  "families": {"shop": "Catalogue and checkout"},
  "memberships": [
    {"family": "shop", "repo": "acme/shop-web", "needs": "acme/orders", "kind": "dependency",
     "name": "@acme/orders-sdk",
     "at": "package.json:12@<40 hex>", "provided_at": "sdk/package.json:2@<40 hex>"},
    {"family": "shop", "repo": "acme/shop-web", "needs": "acme/prices", "kind": "use",
     "name": "/v1/prices",
     "at": "src/prices.ts:40@<40 hex>", "provided_at": "src/routes.ts:8@<40 hex>"}
  ]
}
```

- `at` is the line of `repo` that needs the thing; `provided_at` the line of
  `needs` that offers it. Each one is `path:line@commit`, the commit whole.
- `name` is what joins them, written the same on both lines: the package, or
  the route, event, hook or table.
- `dependency`: `at` is the line of a manifest that requires the package, and
  `provided_at` the line where the other's manifest says it is that package.
- `use`: both lines are code. A document, a comment, a list of packages and a
  repository's own name are no use.

**Never write a row because two names look alike.** The script reads every line
again at its commit and leaves out each row that does not hold, naming it with
the reason. A file it cannot read is exit 2, with no map: a smaller family
would look whole.

**What it does NOT check: that two lines of code that use one name mean the same
thing.** A library both import, or a common word, can look like a use. Read both
lines before you write the row, and show the person the map and the rows left
out before `--write`.

`--write` opens a pull request that adds the file to `--map-repo`. Ask the
person which repository that is, and run it only when they say so. It is refused
when that repository is public or its visibility is not known, because the map
names private repositories, when it is not there, and when it holds a
`families.yml` already. It never merges.

Exit 0 printed, 2 something could not be read, 3 refused or nothing held.

## What it never does

- Never feeds a gate: the catalog is a report. Enforcement stays where it
  lives — the multirepo index's rows, held to the forge.
- Never stores a credential, never runs on a schedule by itself. Scheduling
  the command is the user's cron/CI to set up, if they want it.
