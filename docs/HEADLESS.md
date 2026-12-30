# Running a tool without a person

A run (`daw run`, and `daw worker` in a later version) starts an agent tool with no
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
tool exited 0 without a transition, `timed_out`, `failed` with the exit code, `stopped` when it was
asked to stop, or `refused` with the reason.

## `daw run`

    python3 .daw/scripts/daw.py run <ID> [--tool <adapter>] [--until <PHASE>] [--repo .]

`daw run` takes a ticket, runs its phases one after the other, and releases it at the end
(`daw/scripts/daw_run.py`).

- **The tool** is `--tool`, else `run.tool` (organization, repository or user; default `claude`),
  and must be one of the organization's `run.tools` (default: the six adapters). A tool whose hooks
  do not load headless, or `run.full-access` without `DAW_ISOLATED=1`, is refused before anything
  is taken.
- **The reservation.** The run is a session of its own (`run-<host>-<pid>-…`) and takes the ticket
  as `daw take` does. A ticket another live session owns is refused, naming the owner, and no tool
  starts. A ticket nobody classified (IDLE or CLASSIFY) is refused: autonomy is chosen there by a
  person (or with `daw new --autonomy`), never by a run.
- **Each phase** gets a short fixed prompt, built in code: the ticket, the phase, the phase's rule
  file (`daw/rules/<phase>.instructions.md`) and how to ask for an approval. Nothing in it comes from
  the model or from the ticket's text. The tool's output is captured and written, redacted, to
  `.daw-work/runs/<ID>-<n>.log`.
- **The model** is the one of the phase's role, when the organization gives the role a size and the
  person who runs it maps the size to a model for this tool
  ([INSTALL.md](INSTALL.md#a-model-for-each-role-models)): it is passed with the profile's
  `model_arg`, as one argument of the command. DEFINE is `define`, PLAN `plan` and VERIFY `verify`.
  CODE is `implement`, and climbs its ladder, only on a tool that cannot choose a model per subagent:
  on Claude Code the implementer has its own, and the session that coordinates the blocks keeps the
  tool's. CLOSEOUT has no role. With none chosen, the tool starts on its own default.
- **Each run is journaled**: an `attempt` record of scope `run`, with the phases before and after,
  the outcome, the seconds, and the role, size and model it started on (`inherit` and `why` when none
  was chosen). `daw report <ID>` lists them under "Runs" (and `--json` under
  `runs`). A run that moved nothing parks `no-progress`, a failed one `error`, a stopped one
  `stopped`, and the runs' minutes park `time-limit` at `limits.ticket-minutes`.
- **Approvals.** Under `step-by-step`, every arrow, every commit and the merge wait for a person:
  the tool asks with `daw park <ID> --approval arrow|commit|merge`, and the runner itself parks
  `approval` after an arrow, before the next phase. The park's `needs` names the person who started
  the run (`DAW_RUN_BY`). Under `autopilot` the arrows do not park; the go-back and the merge still
  do, because their gates need a person's seal. `daw unpark <ID> --approve`, in the person's own
  terminal, records the approval and writes the person's turn the gates read, in the ticket's
  checkout: the turn counter goes up by one, and a commit's, a merge's or a go-back's seal is
  written only while its proposal still has the digest its park recorded. The next `daw run` goes
  on from there.
  A commit or merge proposal longer than the park's detail can show (500 characters with its
  `approve the …:` prefix) is refused by `daw park --approval`: the seal covers the whole
  proposal, so the person is shown all of it. A park the runner needs that does not land (its
  push refused, for example) ends the run with exit 1, saying the ticket is not parked, never as
  if it were.
- **Stops.** A park, a limit, `timed_out`, `failed`, a lost reservation or a stop file end the run
  and release the reservation, with the reason in `parked`. The stop file is `.daw-stop` at the
  repository root: it is checked before each phase and every 2 seconds while the tool runs, and
  stops the tool's whole process group (`stopped`). Whether the reservation is still this run's is
  checked before each phase and at most every 30 seconds during one (it fetches): a ticket another
  session took over stops the run, which then writes nothing more and releases nothing, and only
  stops its own heartbeat (`lost-reservation` when the reservation was released instead).
- **Credentials.** Every text the run writes goes through the redaction of
  [worker.md](worker.md#credentials): the tool's output, every park's detail, every journal record,
  and the files the run changed. When something was replaced, the ticket is parked `error`, naming
  the variable and where it was found (the stream or the file), never the value.
