---
name: daw-init
description: >
  Sets a project up with DAW: writes `.daw/config.yml`, the project's DAW settings, validated
  against its schema, lays out `openspec/` where there is none, and records whether it works
  alone or in a family. Use it when the session boot offers it, or when the user asks to set DAW
  up, configure it, or use OpenSpec. Trigger: /daw-init.
---

# Skill: /daw-init — Set a project up with DAW

## Description

A project's DAW settings live in `.daw/config.yml`, committed with the project and validated
against `daw/config.schema.json`. The plugin stays the same on every machine; this file is what
makes one project different from another. A project without it gets the schema's defaults.

There is nothing to choose about the what: a new ticket defines it as an OpenSpec change
(`openspec/changes/<ticket>-<name>/`), and the ticket's state records that when it leaves
CLASSIFY. So this skill asks no question about a format.

The writing is `daw_init.py`'s, which asks nothing and validates what it wrote. Never write the
file by hand from this skill: the script is what the schema holds to.

## Protocol

1. **Confirm** with the user what will be written: `.daw/config.yml` with `version: 1`, and,
   when the repository has no `openspec/` folder, OpenSpec's layout: `openspec/project.md`,
   `openspec/specs/` and `openspec/changes/`.

2. **Write it**:

   ```bash
   python3 .daw/scripts/daw_init.py --repo .
   ```

   It refuses to replace an existing `.daw/config.yml` (pass `--force` only when the user asked
   to change it) and refuses while a ticket is running. An existing `openspec/` is never
   touched. It works offline and runs nothing else. Show the user its output, and tell them to
   commit `.daw/config.yml` (and `openspec/`, when it created it).

3. **Suggest `openspec init`** when it created `openspec/`: the OpenSpec CLI writes its own agent
   files that way. It is the user's step to run, never this skill's.

   **Ask the user to confirm the test command.** The output ends with the `tests.local` DAW
   proposes from the repository's files (pytest, `go test` or `npm test`: the command, the
   `select` that runs only some tests, and the `paths` of the test files), or says it found none.
   Show it and ask whether DAW should run the tests that way (`daw test red|green <block>`, whose
   receipts the pre hook and VERIFY read). Only on a yes:

   ```bash
   python3 .daw/scripts/daw_init.py --repo . --tests yes
   ```

   When it recognises the coverage tool (pytest-cov, `@vitest/coverage-*`, jest's
   `collectCoverage`, c8, nyc), the proposal also carries `tests.coverage`: the coverage flags added
   to the command, the report it then writes (`coverage.xml` in Cobertura, or `coverage/lcov.info`
   in LCOV) and `floor: 90`. Say that VERIFY then measures coverage from that report (F-VER-08)
   instead of taking the model's numbers, and that DAW installs no coverage tool. The same yes
   writes both.

   On a no, or with nothing proposed, write nothing: the user can set `tests.local` by hand later,
   and until then VERIFY reports the tests as not proven (and the coverage as the model's report,
   not measured).

   **Ask the user to confirm the test levels.** After the test command, the output proposes
   `tests.levels` from the folders that are there (`tests/<level>/` or `test/<level>/` for `unit`,
   `integration` and `e2e`, and `e2e/`), or says it found none. Show it and ask whether those are
   the project's levels. Only on a yes, and after `--tests yes` or in the same run with it:

   ```bash
   python3 .daw/scripts/daw_init.py --repo . --levels yes
   ```

   The proposal carries no `asks` (the files whose change asks for a test of the level) and no
   `none` (why the project needs none of that level, alone under it). Say so, and that both are
   theirs to add by hand: never make one up. Say too what declaring the
   levels does: their files count as test files, and from then on every test of a new spec says its
   level and is held to it (F-SPEC-27), with a file that matches an `asks` refused when no test is of
   that level. `daw test` runs each of those tests with its level's command, and VERIFY refuses one with no
   red and green run there (F-VER-09), so the command has to work on the machine CODE runs on.

4. **Ask whether this repository works alone or in a family.** In a family, the organization's
   rules live in the workspace's `.daw/config.yml`, which is read and recorded when each ticket
   leaves CLASSIFY; alone, this repository's own file is the organization level.
   - Alone:

     ```bash
     python3 .daw/scripts/daw_init.py --repo . --family alone
     ```

   - In a family, ask for the workspace (`owner/repo` on GitHub, `org/project/repo` on Azure
     DevOps) and, optionally, who owns its config (`@org/team`), then:

     ```bash
     python3 .daw/scripts/daw_init.py --repo . --family family --workspace <slug> [--owners <@team>]
     ```

     It records the workspace in the `## Repo family` section of `AGENTS.md` (refusing to replace
     one that exists unless the user asked, with `--force`) and prints how to protect the
     workspace's `.daw/config.yml`: a CODEOWNERS line on GitHub, a required-reviewer branch
     policy on Azure DevOps. Show the proposal to the user: applying it is theirs, on the forge;
     this skill changes no forge setting.

6. **Set up the ticket registry** (`docs/TICKET-RECORDS.md`), where `daw new` writes each
   ticket's record:

   ```bash
   python3 .daw/scripts/daw_init.py --repo . --registry
   ```

   It creates the branch `daw/tickets` on the registry's remote when it is missing (an orphan
   commit, pushed without force, never merged) and prints its protection on the forge: no force
   push, no deletion, no pull request required. Show it to the user: applying it is theirs.

## If the user declines

Skipping it changes nothing for the flow. Add `<!-- daw:declined init daw-init -->` to the
project's `AGENTS.md`, and the session boot stops offering it.

## What this skill does NOT do

- It writes `tests.local` only after the user confirmed the proposal (`--tests yes`), and
  `tests.levels` the same way (`--levels yes`).
- It writes nothing but `.daw/config.yml` (and `openspec/`, when it creates one) and the
  `## Repo family` section of `AGENTS.md`, and nothing outside the repository but the registry
  branch `daw/tickets`, created on the registry's remote when it is missing.
- It does not run `openspec init` or anything else that reaches the network.
- It changes no forge setting: the protection of the workspace's config is printed as a proposal.
- It does not change a ticket in flight: run it at IDLE.

## Language

Answer in the language the user is writing in.
