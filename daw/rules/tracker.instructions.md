---
applyTo: '**'
version: 3.4.0
---

# Ticket Tracker Conventions

> **Tool-agnostic.** "Tracker" means whatever ticket system the team uses: Jira, Linear, Azure
> Boards, GitHub Issues, Shortcut, Trello — or none at all. DAW assumes none and requires no
> integration: with no tracker, every ticket still gets its ID from `daw new` and the pipeline
> works exactly the same, in full.

---

## Integration with the Pipeline

The tracker is consulted in the **CLASSIFY** phase and updated in the **CLOSEOUT** phase.

A ticket's ID always comes from the ticket registry (#106, `docs/TICKET-RECORDS.md`): `daw new`
allocates it and pushes its record, `daw/tickets/<ID>.md`, to the branch `daw/tickets`, and
leaving CLASSIFY with an ID that has no record is refused. A tracker's own ID (`PROJ-123`) is
**not** accepted as a ticket any more: it goes in the state's `tracker` field, beside the
ticket, and every artifact, path, status line and branch uses the ticket's ID. (A tracker
outside the forge carried by the record itself is a later stage.)

With `tickets.id-source: issue` in the organization's config, `daw new` opens the ticket's issue
(GitHub) or work item (Azure Boards) and the ID carries its number (`FEAT-123`); the issue's link
is in the record. With `counter`, the default, the ID is the next number (`FEAT-001`,
`FIX-002`, `DISC-004`). **Either is the default path** — nothing is degraded by not using a
tracker.

---

## Ticket Lookup (CLASSIFY phase)

### Protocol

**One stop, not a chain.** The ticket is resolved inside CLASSIFY's confirmation box
(`classify.instructions.md`, Step 4): the box proposes a title and says `daw new` will give the
ID, and the same answer that confirms the classification can name an existing record's ID, or
a tracker ID for the `tracker` field, instead. Measured on
a live run, the previous protocol — "is there a ticket?", "do you want me to propose one?",
"shall we use the internal one?" — was three interruptions whose answers the box's single
question already carries.

1. Propose in the box: the tier and a title. Never an ID: the model does not make one up.
2. If the user answers with a tracker ID (e.g. `"PROJ-123"`, `"ENG-456"`, `"#789"`):
   - `tracker` = that ID, `title` = the tracker ticket's title.
   - The ticket is still born in the registry: run `daw new --type <TYPE> --title "<title>"`.
3. If the user names an existing record's ID, that is the ticket. Otherwise, on confirmation,
   run `daw new` and the ID it prints is the ticket; `tracker` = `null` without one. When they
   want a ticket to file in their tracker, this convention's format below is what to hand them —
   at CLOSEOUT's tracker update, or whenever they ask. It is never a second question in CLASSIFY.

**Do not insist.** If the user does not use a tracker or does not want to, carry on with the IDs
`daw new` gives and do not ask again for the rest of the flow.

---

## Format for Proposed Tickets

*(Adapt types, priorities and workflows to the team tracker's nomenclature. The names below are the
most widespread ones; if your tool calls them something else, translate.)*

### Title
Format: `[Area] Short description in the imperative`

Examples:
- `[Auth] Implement JWT login`
- `[Payments] Fix VAT calculation in billing`
- `[API] /users endpoint returns 500 in production`

### Ticket Type

| Type | In the tracker |
|------|----------------|
| FEAT | Story / Feature |
| DOC | Docs / Task |
| TASK | Task |
| BUG | Bug |

### Priority

| Severity | Suggested priority |
|----------|--------------------|
| BUG | Medium / Low / P3 |
| FEAT, DOC, TASK | Medium / P2 |

### Description

```markdown
## Context
[Description of the problem or requirement]

## Acceptance Criteria
- [ ] [criterion 1]
- [ ] [criterion 2]

## Technical Notes
[Information relevant to whoever implements it]
```

---

## Ticket Update (CLOSEOUT phase)

### Suggested Transitions

| Type | Transition |
|------|-----------|
| FEAT, DOC, TASK | → "Done" or "In Review" (if the PR is pending review) |
| BUG | → "Done" or "Resolved" |

### Closing Comment

Propose a comment with:

```
Resolved in commit [hash] / PR [url].

Artifacts:
- Spec/Fix-plan: [spec_path]
- PRD: [prd_path or "N/A"]

Summary: [brief description of what was implemented]

E2E evidence:
- [What was tested end to end, and the result]
- [Screenshots or logs if applicable]

Tests: [X passed, Y total]. Coverage: [XX% lines, XX% branches].

[AI-assisted]
```

**E2E evidence is mandatory in the closing comment.** "Tests pass" is not enough — you need
functional proof that the change works end to end.

### Protocol

1. Propose the transition and the comment to the user.
2. **Wait for explicit approval** before taking any action.
3. **If there is no direct tracker integration → show the text so the user can paste it manually.**
   This is the default mode: DAW installs no clients and asks for no tool's credentials.

---

## Notes for the Agent

- NEVER modify a tracker ticket without the user's approval.
- If the user has no tracker or does not want to use one, respect the decision and do not push.
- Include `Ticket: [id]` in commits and PRs when there is a tracker ticket.
- If the work reveals the ticket's scope needs updating → tell the user.
- **Do not assume a specific tool.** If the user mentions theirs, adapt the terminology to it; if
  not, use this document's generic terms.
