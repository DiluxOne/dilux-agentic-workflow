---
name: daw-init
description: >
  Sets a project up with DAW: writes `.daw/config.yml`, the project's DAW settings, validated
  against its schema, and lays out `openspec/` where there is none. Use it when the session boot
  offers it, or when the user asks to set DAW up, configure it, or use OpenSpec. Trigger: /daw-init.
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

## If the user declines

Skipping it changes nothing for the flow. Add `<!-- daw:declined init daw-init -->` to the
project's `AGENTS.md`, and the session boot stops offering it.

## What this skill does NOT do

- It writes nothing but `.daw/config.yml` (and `openspec/`, when it creates one), and nothing
  outside the repository.
- It does not run `openspec init` or anything else that reaches the network.
- It does not change a ticket in flight: run it at IDLE.

## Language

Answer in the language the user is writing in.
