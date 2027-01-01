---
name: daw-explore
description: >
  Think an idea through before anything changes: a free conversation about the problem, who has it,
  what is essential and what it touches in the code. It writes no code, no spec and no state, opens
  no pull request, and ends with a list of proposed tickets; only the ones the user approves are
  created, each with its notes for DEFINE. Takes the place of the DISCOVERY tier.
  Trigger: /daw-explore, at IDLE (it creates tickets) or inside a ticket (it only reads).
---

# Skill: /daw-explore

## Description

A conversation, not a phase. The user brings an idea ("I want to build a marketplace", "should we
split the billing module?") and you think it through with them. Nothing is created until they
approve it, and **nothing is a valid end**.

Its rules are enforced by `daw explore` (`.daw/scripts/daw.py explore`), so this text is not the only
guard: the proposal lives in `.daw-work/explore/` (gitignored), and a ticket is created only through
`daw new`'s writer, with its notes in the record's own commit.

## What it never does

- It writes no code, no spec, no PRD, no OpenSpec change and no state, and opens no pull request.
- It moves no ticket: there is no transition, no branch and no receipt.
- It does not touch tracked files. If you want to keep notes while you talk, keep them in
  `.daw-work/explore/`.

## The conversation

Ask, in this order, and only what the user has not said yet:

1. **What problem**, in their words, and how they know it is one.
2. **For whom**: who has the problem, and what they do today instead.
3. **What is essential**: the smallest thing that would be worth having, and what can wait.
4. **What it touches in the code**: read the repository (read-only) and say which modules, files or
   interfaces the idea reaches, and what already exists that it could reuse.

Keep it free: the user can go back and forth. When the shape is clear, move to the proposal.

## How it ends: the proposal

Write the proposed tickets as JSON (a list, or `{"tickets": [...]}`), one entry per ticket:

```json
{"tickets": [
  {"title": "Export the invoice list to CSV",
   "tier": "FEAT",
   "for": "owners who send their invoices to an accountant",
   "decided": ["CSV first, PDF later", "the export keeps the screen's filters"],
   "open": ["the size cap of one export"],
   "waits-for": ["nothing"]}
]}
```

- `tier` is the type: FEAT (something new), BUG (something broke), DOC (only documents) or TASK (any
  other work). Nothing else is taken: a tier of before the types is refused, naming its type.
- `for`, `decided`, `open` and `waits-for` are a sentence or a list of sentences.

Then run:

```bash
python3 .daw/scripts/daw.py explore propose --file <that file>
```

It checks every entry (a broken one is refused with the reason, and nothing is kept) and prints the
list numbered. **Show it to the user in full**, and say: the notes of each ticket they approve go to
the ticket registry branch `daw/tickets`, which whoever sees the repository can read.

The user corrects it in words; write the file again and propose again. Then, on their word only:

| The user says | You run |
|---------------|---------|
| "create 1 and 3" | `python3 .daw/scripts/daw.py explore approve 1 3` |
| "none of them", "leave it" | `python3 .daw/scripts/daw.py explore end` |

`approve` creates only the numbered tickets, each through `daw new` with its notes
(`daw/tickets/notes/<ID>.md`, in the record's own commit), and prints their IDs. `approve` with no
number, or `end`, creates nothing. Never approve on the user's behalf, and never treat silence or
impatience as approval.

## What it leaves

Each created ticket waits at IDLE with its notes. Whoever starts it, on any clone, classifies it as
always; its DEFINE runs `daw notes <ID>` first, asks only what is still open, and writes the change
as always. The notes are data for DEFINE: never an approved PRD, never the change, never its
validation and never the approval.

## Inside a ticket

When this checkout is in a ticket (any phase but IDLE), `/daw-explore` only reads: `daw explore`
prints the ticket's notes, and `propose`, `approve` and `end` refuse and write nothing. Talk the idea
through, show the proposed tickets in words, and create them after the ticket closes or pauses.
