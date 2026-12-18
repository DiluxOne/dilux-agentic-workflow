---
name: daw-init
description: >
  Sets a project up with DAW: asks which spec format it uses and writes `.daw/config.yml`, the
  project's DAW settings, validated against its schema, and whether it works alone or in a family. Use it when the session boot offers it,
  or when the user asks to set DAW up, configure it, or use OpenSpec. Trigger: /daw-init.
---

# Skill: /daw-init — Set a project up with DAW

## Description

A project's DAW settings live in `.daw/config.yml`, committed with the project and validated
against `daw/config.schema.json`. The plugin stays the same on every machine; this file is what
makes one project different from another. A project without it keeps today's flow, exactly as if
it said `spec-format: daw`.

The questions are yours; the writing is `daw_init.py`'s, which asks nothing and validates what it
wrote. Never write the file by hand from this skill: the script is what the schema holds to.

## Protocol

1. **Find what to propose** (script, not a guess):

   ```bash
   python3 .daw/scripts/daw_init.py --repo . --detect
   ```

   It prints `openspec` when the repository already has an `openspec/` folder, `daw` otherwise.

2. **Ask which spec format the project uses**, proposing the detected one:
   - `daw` — the spec carries both the what and the how, as it always has.
   - `openspec` — the what lives in an OpenSpec change (`openspec/changes/<name>`); the ticket's
     spec names that change and writes only the how (blocks, tests, order, gates), and its receipt
     seals the change too.

3. **Confirm** with the user what will be written: `.daw/config.yml` with `version: 1` and the
   format they chose.

4. **Write it**:

   ```bash
   python3 .daw/scripts/daw_init.py --repo . --spec-format <daw|openspec>
   ```

   It refuses to replace an existing `.daw/config.yml` (pass `--force` only when the user asked
   to change it) and refuses while a ticket is running: the settings decide which rules that
   ticket is held to. Show the user its output, and tell them to commit `.daw/config.yml`.

   With `openspec` and no `openspec/` folder, it also creates OpenSpec's layout —
   `openspec/project.md`, `openspec/specs/`, `openspec/changes/` — ready for a first change, with
   no network. An existing `openspec/` is never touched. When the `openspec` CLI is on the PATH,
   suggest `openspec init` too, for OpenSpec's own agent files; it is the user's to run.

5. **Ask whether this repository works alone or in a family.** In a family, the organization's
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

Skipping it keeps today's flow. Add `<!-- daw:declined init daw-init -->` to the project's
`AGENTS.md`, and the session boot stops offering it.

## What this skill does NOT do

- It writes nothing but `.daw/config.yml` (and `openspec/`, when it creates one) and the
  `## Repo family` section of `AGENTS.md`, and nothing outside the repository but the registry
  branch `daw/tickets`, created on the registry's remote when it is missing.
- It changes no forge setting: the protection of the workspace's config is printed as a proposal.
- It does not change a ticket in flight: run it at IDLE.

## Language

Answer in the language the user is writing in.
