# Running a tool without a person

A run (`daw run` and `daw worker`, which come in later versions) starts an agent tool with no
person at the keyboard. How each tool does that, and whether DAW's hooks load when it does, is the
`headless` profile in the tool's `adapters/<tool>/adapter.json` (the fields are in
[adapter.schema.md](../adapters/adapter.schema.md)). `daw/scripts/headless.py` starts a run from it,
and the eval runner builds its turns from the same profiles. A drop-in install carries every
profile in the method, `.daw/adapters/<tool>/adapter.json`, and its runner reads them from there
and from nowhere else: the project's own `adapters/` never supplies a run's command.

## The tools

| Tool | Starts headless with | Prompt | Allowlist | Hooks under headless | What it needs |
|---|---|---|---|---|---|
| Claude Code | `claude -p` | stdin | `--permission-mode acceptEdits --allowedTools …` | yes | A login (`claude login`, or `ANTHROPIC_API_KEY` on a shared server). The project's hooks load in `-p` with no trust dialog. |
| OpenCode | `opencode run` | argument | the `permission` block of the project's `opencode.json` | yes | A login (`opencode auth login`). The plugin in `.opencode/plugins` loads in `run`; `PWD` names the project. |
| GitHub Copilot CLI | `copilot -p` | argument | `--allow-tool write --allow-tool shell` | yes | A login, and the user-level `~/.copilot/hooks/daw.json` that `install.sh` writes: repository hooks load only in a trusted folder, and `-p` cannot ask for trust. |
| OpenAI Codex CLI | `codex exec -` | stdin | `--sandbox workspace-write` | **no** | A login, and a person approving DAW's project hooks with `/hooks` in an interactive Codex session on that checkout. Until then `codex exec` runs with no gates. |
| Google Gemini CLI | `gemini -p` | argument | `--allowed-tools …` | **no** | A login, and a person approving DAW's project hooks with `/hooks` in an interactive Gemini session on that checkout. |
| Cursor | `cursor-agent -p` | argument | the `permissions` of `.cursor/cli.json` | unverified | A login (`CURSOR_API_KEY`). Whether `.cursor/hooks.json` loads under `-p` has not been driven against the live tool. |

Each profile's `source` is the documentation it was written from. The first tools DAW runs unattended
are the ones whose hooks load headless: today, as far as is known, Claude Code, OpenCode and Copilot.
A fresh checkout of Codex or Gemini has its hooks quarantined until a person approves them, so a run
there would be an agent nothing judges.

## What a run may do

- **No hooks, no run.** A tool whose profile says `hooks_headless: false` or `unverified` is refused
  before anything starts, with the tool's name and what its hooks need.
- **Never full access on its own.** A run gets the profile's allowlist. The tool's "skip all
  permissions" flag (`full_access_args`) takes its place only when the organization sets
  `run.full-access: true` and the run has `DAW_ISOLATED=1` ([worker.md](worker.md#isolation-runfull-access)),
  and the hooks still judge every write.
- **One ticket, one phase.** The tool starts with `DAW_RUN_TICKET` and `DAW_RUN_PHASE` in its
  environment. Every hook then refuses a write under another ticket's folder, a write while the
  ticket is in another phase, and a transition of another ticket or out of another phase, naming the
  scope. The variables belong to runs: a person who exports them in their own shell is held to them
  too, and loses their own turns (below).
- **A runner's prompt is not a person's turn.** Under `DAW_RUN_TICKET` the turn hook seals no
  proposal and counts no turn, and journals the turn with `"by": "run"`. One arrow per turn, the
  go-back, the commit and the merge stay unapproved until a person gives the approval with
  `daw unpark --approve`, which records who did.
- **A time limit.** The run stops after `run.timeout-minutes` (organization, default 20; a
  repository may only lower it), with every process the tool started: `SIGTERM` to its process
  group, then `SIGKILL` (`taskkill /T /F` on Windows).

The outcome is `complete` when the ticket's history grew during the run, `no_progress` when the
tool exited 0 without a transition, `timed_out`, `failed` with the exit code, or `refused` with the
reason.
