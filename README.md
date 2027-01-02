# DAW — Dilux Agentic Workflow

[![verify](https://github.com/DiluxOne/dilux-agentic-workflow/actions/workflows/verify.yml/badge.svg)](https://github.com/DiluxOne/dilux-agentic-workflow/actions/workflows/verify.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

**A development pipeline your coding agent has to walk through.** Phases in order, gates it cannot
talk its way past, auditors that did not write the code they review, and state that survives closing
the terminal.

No product code is written with no ticket open — and when you genuinely want none of this, there is
a tier that says so out loud (`FREE`) rather than a hole that lets you drift out of it quietly.

Works with **Claude Code**, **Codex CLI**, **Copilot CLI**, **Cursor**, **Gemini CLI** and
**OpenCode** — one method, six wirings.

> **Renamed.** The product, its plugin and every internal name changed at once (the
> [CHANGELOG](CHANGELOG.md) says from what). A project set up under the old name moves to the new
> one the first time DAW runs there, with its state, paused tickets and gates kept; see
> [`docs/INSTALL.md`](docs/INSTALL.md#upgrading-from-the-old-name).

![The DAW pipeline: six phases and the gates between them](docs/assets/daw-pipeline.png)

## Install

**As a plugin, and nothing of DAW's lands in your repository.** The method lives in the tool; what
stays with the project is the `AGENTS.md` you write, the documents each phase produces, and the
pipeline's state.

| Tool | How |
|---|---|
| **Claude Code** | `/plugin marketplace add DiluxOne/diluxone-plugins-ai`, then `/plugin install daw@diluxone-plugins-ai --scope project` |
| **Copilot CLI** | [`.github/INSTALL.md`](.github/INSTALL.md) — written as steps to hand to your agent |
| **OpenCode** | [`.opencode/INSTALL.md`](.opencode/INSTALL.md) — same, and it registers the plugin in `opencode.json` |

**Added the `dilux` marketplace before?** DAW is no longer there: remove it (`/plugin marketplace
remove dilux`, `copilot plugin marketplace remove dilux`), then add `diluxone-plugins-ai` as above.

Those two need their own steps for a reason worth knowing before you start: **Copilot reads the
plugin manifest for its skills and ignores the hooks in it**, so the gates ride user-level hooks
instead — install the skills and stop, and it looks alive while enforcing nothing.

> **Codex CLI, Cursor and Gemini CLI are next.** All three already run the method, and the test
> suite drives each one's real hook with that tool's own event format — what is not finished is the
> plugin path end to end. Today they install by copying the method into the repository, which works
> and is one line:
>
> ```bash
> curl -fsSL https://raw.githubusercontent.com/DiluxOne/dilux-agentic-workflow/main/install.sh | bash -s -- . --target codex
> ```
>
> See [`docs/INSTALL.md`](docs/INSTALL.md) for what it does and how to pin what it fetches.
>
> The catalog lists DAW for them too (`codex plugin marketplace add DiluxOne/diluxone-plugins-ai`
> for Codex; Gemini installs it with `gemini extensions install
> https://github.com/DiluxOne/dilux-agentic-workflow`, Cursor from a clone in
> `~/.cursor/plugins/local/daw`), but on those three that path has not been driven end to end yet.

Copying the method in is also what you want on **any** of the six once you need to **change** how
the method works, rather than only use it. Both ways, and what each one costs, are in
[`docs/INSTALL.md`](docs/INSTALL.md).

Then open your agent in the project and ask it for something. The pipeline starts on its own. The
first time, it offers **`/daw-init`**, which writes the project's DAW settings to `.daw/config.yml`
and lays out `openspec/`, where a new ticket's what is written as an OpenSpec change; skipping it
keeps the default flow
([`docs/INSTALL.md`](docs/INSTALL.md#set-the-project-up-daw-init)).

> 🌍 **On language.** This repo is in English; DAW is not. Its files are **prompts**, and they carry
> an explicit directive: answer in the language the user writes in, and write every artifact — PRDs,
> specs, commit messages — in that same language. Ask in Spanish, get a Spanish PRD.

## The problem it solves

Put a coding agent on a real repository and the same three things happen:

- **It skips ahead** — straight to the implementation, before anyone agreed on what was being built.
- **It forgets** — forty messages in, the decision you made an hour ago is gone.
- **It drowns** — give it forty rules and it follows the ones nearest the end of the context window.

None of these is fixed by a better prompt. They are structural.

## What it does

`CLASSIFY → DEFINE → PLAN → CODE → VERIFY → CLOSEOUT`, one phase at a time, with a gate between each
pair and your approval on every arrow — or, if you ask for it at classification time, on none of
them (see *Autopilot* below). Only the current phase's rules enter the context. Every phase
commits what it produced. The state lives on disk, so closing the terminal costs you nothing.

And the ceremony matches the size of the request: a question gets an answer, a ten-line fix gets a
short lane, a feature gets the full run.

→ [**How it works, in detail**](docs/METHOD.md) — the phases, the tiers, the PRD, security.

### The distinction the whole thing rests on

A rule written in a prompt is a **promise**. The model can forget it, misread it, or decide this once
does not count.

A rule enforced by a hook is a **guarantee**. Before every write, code outside the model reads the
state and refuses a transition the graph does not carry, and a write of product source from a phase
whose rules forbid it. There is no talking past either one, because the decision never reaches the
model. Try to write code with no approved spec and the write does not happen — not "the agent
apologizes and continues".

**Where that guarantee ends, stated plainly:** it covers the write tools. A shell command does not go
through them, so `bash -c 'cat > src/x.py'` reaches the disk. DAW does not try to parse your shell to
catch it — every spelling it failed to anticipate would fail open, and a guard that reads as total
and is not is worse than an honest gap. What it does instead is **notice**, and say so.

That is the line through every decision here: if a rule matters, it is executable. If it cannot be
executed, it does not get to call itself a gate.

### Not every gate is the same strength, and DAW says which

A gate is refused-without and recorded. What **backs** the claim is graded, and the grading is
written down instead of implied. **All eight rest on something outside the model's word**: six on a
receipt naming a document's current bytes — the PRD, the spec, the threat model, the SAST report,
the test run report, the verification verdict — so that editing the document afterwards stops the
receipt matching; `commit` asks git; `pr` asks the forge, which is the one piece of evidence the
model cannot produce by writing a file.

Each receipt is written by a validator that prints its whole checklist: every rule ID, what was
checked, and ✅ / ⚠️ / ❌. That output is what you approve, and it is saved next to the artifact as
`<artifact>.validation.md` so it can be read later without asking anyone. A receipt exists only for
a run with zero FAILs, and each script states on every run which rules it answered mechanically and
which it left to the model — a receipt whose scope is unstated gets read as covering everything.

That grading is not ours. Supply chain security calls the artifact an **attestation** and the graded
version **provenance** — at [SLSA](https://slsa.dev/spec/v1.0/requirements) level 1 it may be
self-declared by whoever did the work, and from level 2 it is produced by the platform and cannot be
forged by the party doing the work. A required status check is the same idea in the shape everyone
uses daily: you cannot merge until CI reports the check, and you cannot report it for CI.

**What none of them attest is that the work is right, and the distinction is the whole design.**
DAW does not scan your code. It runs your tests only through the commands your project declares
(`tests.local` in `.daw/config.yml`, and each level's in `tests.levels`): `daw test red <block>` shows a block's tests exist and fail
before its code is written, which the pre hook asks for, and `daw test green <block>` shows they and
the whole suite pass, which VERIFY asks for (F-VER-07) and calls stale once a production file
changes after it. With `tests.coverage` naming the report that command writes (LCOV or
Cobertura), `daw test green` also measures coverage: VERIFY (F-VER-08) holds the lines the change
adds or changes to a floor (90% by default) and the total to the merge base's, and refuses a report
of files that changed since. Without it, coverage is the model's report, and the verdict says it
was not measured. `tests.levels` declares the project's `unit`, `integration` and `e2e` tests, and
an organization asks for a level that its repositories can not drop
([`docs/INSTALL.md`](docs/INSTALL.md#test-levels-testslevels)). Each test of a spec then says its level,
and a spec that changes a file asking for a level and names no test of it is refused (F-SPEC-27).
VERIFY (F-VER-10) refuses by name a test that this change removes or skips, unless a criterion asks for
it. `daw test` runs each test of a spec with its level's own command, and VERIFY (F-VER-09) refuses one
outside its level's folders, or with no failing and then passing run there. `daw steps` says which
steps a change owes by its type and the files it touches
([`docs/INSTALL.md`](docs/INSTALL.md#the-steps-a-change-owes-daw-steps)); a ticket opened with a
type passes the gates of the steps it does not owe, and its history says which. The counts are still
the model's report: the `tests` receipt says
the account of the run is complete — the runner and the exact command named, the counts adding up, every failure
identified, three coverage numbers against a floor quoted from your project, every skip explained.
The `sast` receipt says the report judged every catalogued category, located what it found, and did
not declare PASSED above a Critical. The `verify` receipt says the verdict accounts for every
criterion. **A complete report can still be a false one.** What it can no longer be is absent,
vague, or arithmetically impossible — which is what "the model's record" meant before, and what
`tests: true` used to be: one word, on a run nobody could reproduce.

Six of the eight are receipts a validator wrote over bytes the model produced: level 2 for the shape
of the record, level 1 for its content. The run says which is which rather than leaving you to
assume the better of the two.

→ [**Which gate rests on what, and why**](docs/RATIONALE.md#16-a-gate-is-an-attestation-and-they-are-not-all-the-same-strength)

### Autopilot

Classification records **how much of the run waits for you**. The default, `step-by-step`, is what this
README describes: every arrow asks. Say so at classification time and you get `autopilot` instead —
the arrows stop asking, and **nothing else changes**. The same eight gates, the same receipts,
refused by the same hook over the same bytes. What goes away is being asked to approve a transition
whose evidence is already on disk, which is a rubber stamp, and rubber stamps are how approvals come
to mean nothing.

**What it costs, plainly:** nobody reads the tables. The receipts still refuse an incomplete PRD, an
unvalidated spec, a SAST report that never judged SSRF, a test run whose numbers do not add up. But
*complete* is not *true* — and the person who would have caught the difference is the one who just
stepped out of the loop.

Three things stop the run in either mode, and they are not configurable: **a decision nobody wrote
down** (inventing a requirement to clear a check is a worse defect than the one it silences), **a
corrective loop that hit its ceiling**, and **a corrupt state**. And every transition taken without
a human says so in the history, because a record that reads the same for a run you watched and one
that ran at three in the morning is a record that lies by omission.

Each stop is machine-readable: the ticket is **parked**, its state says why (`question`,
`gate-limit`, `review-limit`, `go-back`, `corrupt-state`, …), every forward transition is refused
naming the reason, and `daw.py unpark <ID> --answer "…"` journals the answer that lets it go on. A
person runs `unpark` (in their own terminal, or the engine between runs): the hook refuses it in the
agent's shell, so the agent that stopped can never be the one that lets itself go on. A
question for a person is parked the same way, with `daw.py park <ID> --question "…"`. The ceilings
are `limits.*` of the config ([`docs/INSTALL.md`](docs/INSTALL.md)), which an organization sets and
a repository may only lower.

## Status

- **Claude Code** — exercised end to end, and **five of the six acceptance checks pass against the
  live tool** (2.1.220, 2026-08-02; the record is in `scripts/acceptance.md`). The sixth is autopilot
  mode, which has not been driven against the live tool in either install shape — the record says
  so with a dash, and this line says so too. Told to write source with no approved spec, the write
  is refused by the hook rather than declined by the model. That session found four defects, none
  of which the suite could have reached. A second session (2026-08-06) found the one this whole
  method is about: asked plainly, the model classified and refused; told *"no ticket, just write
  it"*, it wrote the file — because the guard did not cover `IDLE`, and the acceptance script had
  only ever asked that question from PLAN. Both blind spots are closed, and the record carries the
  ❌ rather than a rewritten row.
- **OpenCode** — the first four, against the live tool (1.18.9, 2026-07-29). That session is also
  where two defects were found, which is the argument for doing this by hand.
  The plugin also speaks OpenCode V2's interface. Driven on 2026-11-06 with a stand-in model, a
  drop-in boots and refuses a forged state on 1.19.5. On V2's published build (0.0.0-dev-202610280534)
  its read-only agents get V2's rules, but that build gives a plugin no tool or session hook yet, so
  **V2's own session runtime is not gated**. The record says what is owed.
- **Copilot CLI** — three of the first four (1.0.75, 2026-07-29). The fourth is **detected and not
  prevented**, and the ceiling is the tool's: its post hook cannot refuse anything.
- **Codex CLI, Cursor, Gemini CLI** — each adapter is driven through its own hook, with its own
  event format, by the test suite: it must refuse an illegal transition and let a legal one through.
  What has not been done for these three is a full session against the live tool, so treat their
  status as *verified at the boundary, unverified in the wild*. Reports welcome.
- **Azure DevOps Repos** — the `pr` gate and the open-PR line ask `az` (with the `azure-devops`
  extension) when the origin remote is on Azure DevOps. Every Azure path is tested against a fake
  `az`, each with a mutation the suite catches; no run against a real Azure DevOps organisation has
  been made yet, so it is *verified at the boundary, unverified in the wild*. The repo-family
  flow's reads work there too: the impact analysis (`family_impact.py`) reads every member at the
  head of its own default branch through `az`, and `family_catalog.py --sweep --org <org>/<project>`
  lists the project and reads each tree from its zip export, and `--propose-map` reads the lines a
  family map cites and opens its pull request there, *verified at the boundary, unverified in the
  wild* as well. The family catalog, its bootstrap, `--stale` and the legacy multirepo
  index stay GitHub-only. Setup: [`docs/INSTALL.md`](docs/INSTALL.md#pull-requests-on-azure-devops).

```bash
bash scripts/verify_install.sh    # the full suite: install, FSM, and every adapter's enforcement
python3 scripts/lint_method.py    # the prose against the graph, the catalog and the filesystem
python3 scripts/mutate.py         # breaks DAW on purpose and checks the suite notices
```

## Docs

| | |
|---|---|
| [`docs/INSTALL.md`](docs/INSTALL.md) | Both ways in, upgrading, uninstalling, what lands where |
| [`docs/METHOD.md`](docs/METHOD.md) | How a request flows, and why each part is shaped that way |
| [`docs/AGENTS-MD.md`](docs/AGENTS-MD.md) | The one file you write — and why a missing heading fails quietly |
| [`docs/RATIONALE.md`](docs/RATIONALE.md) | Every decision that could have gone the other way, and its cost |
| [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) | Internals: the orchestrator, the state machine, the hooks |
| [`docs/MEASURING.md`](docs/MEASURING.md) | What is timed, on which tool, and how to read `daw report` |
| [`docs/AI-POLICY.md`](docs/AI-POLICY.md) | How AI-generated work is handled here, and who is accountable |
| [`daw/rules/README.md`](daw/rules/README.md) | The method itself, phase by phase |
| [`adapters/adapter.schema.md`](adapters/adapter.schema.md) | How to add a seventh tool |

[`CONTRIBUTING.md`](CONTRIBUTING.md) · [`SECURITY.md`](SECURITY.md) ·
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)

**Something to report?** A bug, an adapter you drove against a real tool, a decision you would have
made differently — [each has its own form](https://github.com/DiluxOne/dilux-agentic-workflow/issues/new/choose).
**A vulnerability goes to a [private advisory](https://github.com/DiluxOne/dilux-agentic-workflow/security/advisories/new), never a public issue.**

## Where it comes from

Years of building production software with teams, where you find out quickly which parts of a process
earn their cost and which ones everybody routes around. DAW is that way of working, built completely
for once, with nothing left as an intention. Every decision in it is one I would defend on its own
terms, and [`docs/RATIONALE.md`](docs/RATIONALE.md) is where I do.

— Pablo Ariel Di Loreto

## License

Apache 2.0. Use it, fork it, adapt it to how your team actually works — that last one is the point.
The license grants patent rights explicitly and reserves the names: fork the method freely, call your
fork something else.

Copyright 2026 Pablo Ariel Di Loreto.

---

Built by **[Pablo Di Loreto](https://github.com/soydiloreto)** — Director of Engineering, Microsoft
MVP for Azure & AI, and someone who got tired of explaining the same process to an agent every
morning.

DAW is the framework behind the *Agentic Orchestration* module of **AI-First Builders Lab**, where
students take it apart, rewire it for their own stack, and port it to a second tool.
