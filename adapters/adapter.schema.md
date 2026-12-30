# Adapter recipe — adding support for a new tool

DAW keeps **one copy of everything**. The orchestrator, the rules, the 22 skills and the 5 agents
live once, under `daw/`, written in no tool's dialect. An adapter is not a copy of the framework —
it is a **recipe** that says where this particular tool looks for things and what frontmatter it
speaks. The installer transpiles at install time.

Supporting a new tool means adding one directory. No code changes: `install.sh` discovers targets by
globbing `adapters/*/adapter.json`, and `scripts/install_target.py` is a generic engine that knows
nothing about any specific tool.

```
adapters/<id>/
├── adapter.json          the recipe (this document)
└── <whatever wiring>/    only that tool's hook scripts / plugin
```

## Before writing the recipe

Answer four questions from the tool's own documentation. Do not guess — a wrong path means the tool
silently ignores half the framework:

1. **Where does it look for skills — its OWN location?** Several tools also search `.claude/skills`
   as a compatibility path. Do not use that. DAW never makes one tool depend on another tool's
   directory: OpenCode gets `.opencode/skills`, Copilot gets `.github/skills`. Installing for
   several tools writes the payload into each of their directories, which is what generation *is* —
   the single source stays `skills/`.
2. **Where does it look for subagents, and what filename convention?**
3. **What frontmatter does a subagent need?** Some want a tool allowlist, others express permissions.
4. **How does it run hooks, and which file wires them?**

## Fields

| Field | Required | What it does |
|---|---|---|
| `$schema` | no | Relative pointer to this document, so an editor can offer it while the recipe is written. |
| `id` | yes | Must equal the directory name. This is what `--target` takes. |
| `label` | yes | Human name, shown in the installer's menu. |
| `plugin_install` | yes | `true` when a plugin install procedure exists and is driven by `install.sh`; `false` when the tool is drop-in only. Shipping a plugin manifest is not the same as having a procedure — Codex and Cursor carry one and answer `false`, because nothing puts it in place. The installer reads this instead of a list of tool names typed into it. |
| `docs` | no | Link to the documentation the recipe was derived from. Put it in — it is what the next person checks when the tool changes. |
| `hooks_note` | no | Why this tool's hook wiring is shaped the way it is, when the recipe alone would read as an omission. Copilot's is the only one: its scripts land in the repo and the manifest that points at them does not, because Copilot loads repository hooks only in a folder the user has trusted — and trust cannot be answered in `-p`. |
| `skills.dir` | no | This tool's **own** skills directory, repo-relative. Omit the whole `skills` block if the tool has no skill mechanism. |
| `skills.note` | no | Why that directory. Worth writing down. |
| `skills_are_slash` | no | `true` when the tool already exposes every skill as `/name` by itself. It suppresses the generated commands below — without it Claude Code ships each skill twice, once as a skill and once as a command that only says to use the skill. |
| `commands` | no | `{dir, filename, frontmatter, body, note}` — for a tool that discovers skills but does not surface them as `/name`. The installer writes one thin command per skill whose body points at the skill. OpenCode needs it: the installer's own closing line told the user to type `/daw-status` and the TUI answered that no such command exists. |
| `agents.dir` | no | Repo-relative directory for subagents. Omit the block if the tool has no subagents. |
| `agents.filename` | no | Filename template, default `{name}.md`. E.g. Copilot uses `{name}.agent.md`. |
| `agents.frontmatter` | yes, if `agents` | The tool's dialect. Keys are emitted as YAML; values may be literals or templates over the neutral fields. **Either it carries `model` or the `agents` block carries `_model_note` saying why not** — an omission with no note is how one tool's subagents silently ran on a model the user never chose while three other recipes carried the field (measured live). |
| `agents._model_note` | no | The written reason a recipe does not emit `model` (no inherit value in that tool, or no verified key). For the reader AND for the suite: the model-coverage check accepts a note where it would otherwise demand the field, so the omission is a decision on file, not a hole. |
| `agents.format` | no | `yaml` (default) or `toml`. Codex declares subagents as TOML files, prompt and all — not markdown with frontmatter. |
| `agents.when_readonly` | no | Extra frontmatter merged in for agents declaring `writes: false`. For tools that deny by permission instead of by tool list. |
| `wiring[]` | no | `{from, to, chmod}` — copy `adapters/<id>/<from>` to `<repo>/<to>`. `chmod: "+x"` makes `.sh` files executable. |
| `settings_merge` | no | `{from, to, merge_key}` — merge one key into an existing JSON config rather than overwriting the user's file. |
| `settings_merge.base` | no | Top-level keys to seed when the installer is the one creating that file (Cursor's `hooks.json` carries a schema `version` beside the hooks). |
| `trust_note` | no | Anything the user must do by hand before enforcement is live. Codex and Gemini both fingerprint project hooks and quarantine them until approved — a recipe that stays silent about that ships a pipeline that looks installed and enforces nothing. |
| `context_file` | no | The file the activation snippet is appended to (`CLAUDE.md`, `AGENTS.md`, …). |
| `snippet` | no | Only when the tool needs special syntax. Omit it and the shared, tool-neutral `daw/activation.snippet.md` is used. |
| `choice_prompt` | no | `{tool, note}` — what this tool calls the thing that turns a question into options the user picks from. All six have one and each calls it something different, which is exactly the kind of difference this file exists to absorb: the rule that a choice is offered as a choice is written once, in `daw/orchestrator.md`, and only the name lives here. Omit it and the fallback is a numbered list, which every terminal can render. |
| `measures` | yes | What `daw report` can measure on this tool, written into the `session` record at each session start (the session-start shim passes it to `session-boot.py --measures`, and the suite keeps the two equal). A figure the tool cannot measure is reported as "not measured", never as zero. See `docs/MEASURING.md`. |
| `measures.human_wait` | yes | `"stop"` when the tool has an end-of-turn event wired to `hook-gate.py --mode stop` and a user-prompt event wired to `--mode turn`; `"last-tool"` when only the user-prompt event is wired and the wait runs from the last post hook (it overstates the wait by the agent's final reply); `false` when no user-prompt event is wired. |
| `measures.subagents` | yes | `true` when the tool's hooks see the subagent call and run `hook-gate.py --mode subagent --tool <id>` before and after it. |
| `measures.model` | yes | `true` when the tool's session-start hook input names the model and the shim passes it (`--hook-input`). Never read from credentials or the tool's private files. |
| `_measures_note` | no | Why this tool measures what it does, in a sentence: which events are wired, or why none is. |
| `models` | yes | What this tool lets DAW choose about models (#115), read by `daw/scripts/daw_models.py`. How a headless run is given one is `headless.model_arg`. |
| `models.subagent` | yes | How the hook gives one subagent call its model, or `false` when it cannot: the call then keeps the session's model, the journal records `inherit` with that reason and `daw report` lists it under "Not chosen". |
| `models.subagent.via` | yes, if not `false` | `"updatedInput"`: the hook before the call prints the call's own input, changed, as `hookSpecificOutput.updatedInput`. The only way this version knows; any other value reads as `false`. |
| `models.subagent.field` | yes, if not `false` | The field of that input the model goes in (`"model"`). |
| `models.subagent.values` | yes, if not `false` | The values the field takes. A person's mapping outside them is not passed: the journal says `inherit`, and which values the tool takes. |
| `_models_note` | yes | Why this tool can or cannot choose, in a sentence. |
| `headless` | yes | How the tool runs without a person (#110), read by `daw/scripts/headless.py` and by the eval runner: `{argv, prompt, prompt_args, permission_args, full_access_args, model_arg, hooks_headless, hooks_needs, source}`. The table of every tool is `docs/HEADLESS.md`. |
| `headless.argv` | yes | The command that starts a headless run, binary first (`["claude", "-p"]`, `["codex", "exec"]`, `["opencode", "run"]`). |
| `headless.prompt` | yes | `"stdin"` when the prompt is written to the tool's standard input, `"arg"` when it is an argument. |
| `headless.prompt_args` | yes | The arguments that close the command: with `"arg"`, where `{prompt}` goes (`["-p", "{prompt}"]`); with `"stdin"`, the marker the tool wants for it, if any (Codex's `["-"]`). |
| `headless.permission_args` | yes | The tool's allowlist or permission mode for a run. Never its "skip all permissions" flag. Empty only when the tool takes its allowlist from a project file instead of a flag, said in `_headless_note`. |
| `headless.full_access_args` | yes | That flag, added in place of `permission_args` only when the organization sets `run.full-access: true` and the run has `DAW_ISOLATED=1`. DAW never adds it on its own. |
| `headless.model_arg` | yes | How a model is named, with `{model}` (`["--model", "{model}"]`). |
| `headless.hooks_headless` | yes | `true` when DAW's hooks load in a headless run on a fresh checkout, `false` when the documentation says they do not (a quarantine only a person lifts), `"unverified"` when nobody has driven it. A run is refused on anything but `true`. |
| `headless.hooks_needs` | yes | What the tool needs before its hooks load headless: folder trust, a login, a `/hooks` approval. It is the reason a refused run prints. |
| `headless.source` | yes | The documentation URL that says how the tool runs headless and whether its hooks load. |
| `_headless_note` | no | Why a profile looks the way it does, when the recipe alone would read as an omission (an empty `permission_args`). |

## Template placeholders

Available inside `agents.frontmatter` values, taken from the neutral frontmatter of
`agents/*.md`:

| Placeholder | Source |
|---|---|
| `{name}` | the agent's id, e.g. `daw-implementer` |
| `{description}` | when the orchestrator should spawn it |
| `{tools}` | the tool list, e.g. `Read, Grep, Glob, Bash` |
| `{model}` | the model policy, `inherit` in every source agent — one source of truth, where three recipes used to repeat the literal and a fourth lost the field |

`writes: true|false` is not a placeholder and is not declared by hand: the installer derives it from
the agent's tool list (anything holding `Write`/`Edit`/`NotebookEdit` writes). It selects whether
`when_readonly` is merged in.

## Worked example

`agents/daw-arch-auditor.md` declares, once and for every tool:

```yaml
name: daw-arch-auditor
description: Read-only architecture auditor. …
tools: Read, Grep, Glob, Bash
writes: false
```

Claude's recipe asks for a tool allowlist:

```json
"agents": {
  "dir": ".claude/agents",
  "frontmatter": { "name": "{name}", "description": "{description}",
                   "model": "{model}", "tools": "{tools}" }
}
```

OpenCode's expresses the same restriction as a permission, because that is its dialect:

```json
"agents": {
  "dir": ".opencode/agents",
  "frontmatter": { "description": "{description}", "mode": "subagent" },
  "when_readonly": { "permission": { "edit": "deny", "write": "deny" } }
}
```

Same body, same guarantee, two dialects — and the auditor's prompt exists once.

## What does NOT belong in an adapter

- **Copies of skills or agents.** If you find yourself pasting one into an adapter, the recipe is
  wrong. Fix the recipe.
- **Method rules.** Phases, gates and the transition graph are `daw/`'s job and are identical
  everywhere. An adapter that changes the method is not an adapter, it is a fork.
- **A language.** The method is written in English but answers in whatever language the user writes
  in — see the Language directive in `daw/AGENTS.template.md`.

## Enforcement is the part you have to actually write

The recipe wires files; it cannot invent a deny mechanism. Every tool spells "block this write"
differently — Claude Code uses `exit 2` from a PreToolUse hook, OpenCode throws from a plugin,
Copilot CLI returns a deny-JSON. That script is the real work of a new adapter, and it is the one
piece that must be tested against a live session before you claim the target is supported.

Every adapter calls the same entry point, `.daw/scripts/hook-gate.py`, which parses that tool's
event shape, asks `validate-transition.py` the one question worth asking, and answers in that tool's
refusal dialect. Nothing about the FSM is reimplemented per tool.

**This is not a style preference.** Two adapters once carried their own copy of that glue, and both
got it wrong the same way: they read the event off stdin before the validator could, so the
validator saw an empty envelope, exited 0, and every illegal write went through. Both tools looked
installed and enforce nothing, while a test suite that exercises the validator directly
and stayed green. A new adapter's enforcement is not "supported" until `verify_install.sh` drives
that tool's own hook, with that tool's own envelope, and sees it refuse.
