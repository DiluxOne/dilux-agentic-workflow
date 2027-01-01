#!/usr/bin/env python3
"""The single enforcement entry point every tool's hook calls.

Each tool speaks its own dialect twice over: the shape of the event it hands a
hook, and the way that hook says "deny". Everything in between — is this write
touching the state file, is the transition legal, which gate is missing, may
this phase write source at all — is the same question, and it is answered once,
in `validate-transition.py`, by `decide_pre()` and `decide_post()`.

**This file contains no policy.** It translates an envelope in and a verdict
out. That rule is not tidiness: two copies of the same decision drift, and the
copy that runs is not necessarily the copy that gets reasoned about — or tested.
Anything this file decides for itself is a second implementation of the FSM.

    hook-gate.py --dialect copilot --mode pre --state … --graph … --repo …

`--mode post` ignores the event entirely and revalidates the state on disk,
which is how the Bash/jq bypass gets caught on every tool, not just one.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_receipt  # noqa: E402  (the one clock every record is stamped with)
import daw_state  # noqa: E402  (where the state is, #102)


def _touch_marker(repo, session_id):
    """Refresh this session's liveness marker, and never fail over it.

    Best effort in the strongest sense: a hook whose job is to allow or refuse a
    write must not turn a full disk, a read-only checkout or a session id the
    harness declined to send into a verdict. Anything that goes wrong here
    leaves the count stale, which is what it was before.
    """
    if not repo or not session_id:
        return
    try:
        path = os.path.join(_HERE, "session-boot.py")
        spec = importlib.util.spec_from_file_location("daw_session_boot", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.refresh_marker(repo, str(session_id))
    except Exception:                                         # noqa: BLE001
        pass


def _load_validator():
    path = os.path.join(_HERE, "validate-transition.py")
    spec = importlib.util.spec_from_file_location("daw_validate_transition", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── Dialects ─────────────────────────────────────────────────────────────────
#
# `name`/`args`: where (tool_name, tool_input) hide in that tool's envelope.
# `args_is_json_string`: some tools hand external command hooks the arguments
#   double-encoded — a JSON string, not an object. GitHub documents this for
#   Copilot CLI verbatim ("Because toolArgs is a JSON string, your script must
#   parse it before reading fields"). Read as an object it comes out empty, so
#   there is no path to judge and the write is allowed.
#
# Exit 2 with the reason on stderr is honoured by every tool documented so far;
# the ones that also read a JSON verdict get it, because the JSON carries the
# reason back to the model as a tool error instead of console noise.
DIALECTS = {
    # Claude Code, Codex CLI, Gemini CLI, Cursor: snake_case envelope.
    # OpenCode's patch tool (`apply_patch` in V1, `patch` in V2) speaks it too,
    # with its paths inside a `patchText` program rather than in a field.
    "standard": {"name": "tool_name", "args": "tool_input", "patch_text": True},
    # Codex hides the path inside an apply_patch program, not in a field.
    "codex": {"name": "tool_name", "args": "tool_input", "apply_patch": True},
    # Copilot CLI: camelCase envelope, and toolArgs arrives as a JSON string.
    "copilot": {"name": "toolName", "args": "toolArgs", "args_is_json_string": True},
    # Cursor and Gemini send the same snake_case envelope and differ only in how
    # a refusal is written, which `deny` handles. They are spelled out rather
    # than left to the fallback: reaching the generic spec because nothing
    # matched is indistinguishable from reaching it because someone decided it
    # should, and the day either tool changes its envelope the difference is the
    # whole finding.
    "cursor": {"name": "tool_name", "args": "tool_input"},
    "gemini": {"name": "tool_name", "args": "tool_input"},
}

# The whole file a Write carries. `new_str`/`newString` are deliberately NOT here:
# they are the second half of an EDIT, and treating one as content reconstructs
# the state as just that fragment — which then fails to parse, so every legal
# edit is refused for being unreadable.
CONTENT_KEYS = ("content", "contents", "text", "patchText")

# Codex's `apply_patch` carries the file it touches inside its `command`, in the
# patch program's own header lines. There is no path field to read.
_PATCH_MARKERS = ("*** Add File: ", "*** Update File: ", "*** Delete File: ",
                  "*** Move to: ")


def _paths_from_patch(program):
    out = []
    for line in (program or "").splitlines():
        line = line.strip()
        for marker in _PATCH_MARKERS:
            if line.startswith(marker):
                out.append(line[len(marker):].strip())
    return out


def normalize(event, dialect):
    """Turn any tool's envelope into (tool_name, tool_input, paths)."""
    spec = DIALECTS.get(dialect, DIALECTS["standard"])
    tool_name = event.get(spec["name"]) or event.get("tool_name") or ""
    tool_name = str(tool_name) if tool_name is not None else ""

    args = event.get(spec["args"])
    raw_args = args if isinstance(args, str) else None
    if spec.get("args_is_json_string") and isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = None
    if not isinstance(args, dict):
        fallback = event.get("tool_input")
        args = fallback if isinstance(fallback, dict) else {}

    vt = _VALIDATOR
    paths = [args.get(k) for k in vt.PATH_KEYS]
    paths = [p for p in paths if isinstance(p, str) and p]

    # A path key that is present but not a string is not a permitted path — it
    # is an unreadable one, and unreadable is not permitted.
    typed_but_wrong = any(
        k in args and args[k] is not None and not isinstance(args[k], str)
        for k in vt.PATH_KEYS
    )

    if spec.get("apply_patch") and not paths:
        paths = _paths_from_patch(args.get("command"))
    # OpenCode's patch names its files only inside the program: read from
    # there, a write to product source in a phase that forbids it reached the
    # gate with no path and was allowed unjudged. Always read, never only as a
    # fallback: a decoy `path` beside the program would be judged alone while
    # the program wrote the real file.
    if spec.get("patch_text") and isinstance(args.get("patchText"), str):
        paths = paths + [p for p in _paths_from_patch(args["patchText"]) if p not in paths]

    # Copilot's INTERACTIVE writes arrive as `apply_patch` with toolArgs being
    # the raw patch PROGRAM — not a JSON string. json.loads failed, no path
    # survived, and every interactive write sailed past the gate unjudged while
    # the documented `create`+JSON envelope kept the suite green. Captured live
    # (M4: src/probe3.ts landed in DEFINE). The patch names its own files.
    patch_add_content = None
    if not paths and raw_args and "*** Begin Patch" in raw_args:
        paths = _paths_from_patch(raw_args)
        # A single-file Add patch IS its file: the + lines are the whole
        # content. Without this, a LEGAL state creation through the same
        # envelope was refused for carrying no content, and the refusal pushed
        # the model to a shell heredoc — the one write path that only gets
        # detected. Updates stay unreconstructable (no base to apply onto);
        # for the state, the refusal now names transition.py --write instead.
        if (len(paths) == 1 and "*** Add File: " in raw_args
                and "*** Update File: " not in raw_args):
            body, in_body = [], False
            for ln in raw_args.splitlines():
                if ln.startswith("*** Add File: "):
                    in_body = True
                    continue
                if ln.startswith("*** End Patch"):
                    break
                if in_body and ln.startswith("+"):
                    body.append(ln[1:])
            if body:
                patch_add_content = "\n".join(body) + "\n"

    out = dict(args)
    if "content" not in out:
        for k in CONTENT_KEYS:
            if isinstance(args.get(k), str):
                out["content"] = args[k]
                break
    # OpenCode names the edit pair in camelCase.
    if "old_string" not in out and isinstance(args.get("oldString"), str):
        out["old_string"] = args["oldString"]
    if "new_string" not in out and isinstance(args.get("newString"), str):
        out["new_string"] = args["newString"]
    if paths:
        out["file_path"] = paths[0]
    if patch_add_content is not None and not isinstance(out.get("content"), str):
        out["content"] = patch_add_content

    # A tool the validator cannot reconstruct fails CLOSED on the state file.
    # Normalizing the verb is what keeps that from refusing every legal write:
    # `apply_patch`, `edit`, `str_replace` and friends all mean one of the two
    # things it knows.
    verb = tool_name.lower()
    if out.get("content") is not None:
        canonical = "Write"
    elif "old_string" in out or "new_string" in out:
        canonical = "Edit"
    elif any(w in verb for w in ("write", "create", "apply_patch", "notebook")):
        canonical = "Write"
    else:
        canonical = "Edit"

    # The canonical verb is for RECONSTRUCTING the state file, and it deliberately
    # falls through to "Edit" so an unrecognised tool aimed at the state fails
    # closed. But it also ERASES what the tool was — and `decide_pre` needs that
    # to tell a read from a write. Handed a canonical "Edit", it saw the word
    # "edit" and judged a `Read` as a write: on Copilot, whose hook has no
    # matcher, the agent was refused permission to read DAW's own rules.
    #
    # So the original name travels alongside. Fixing the decision without fixing
    # what reaches it changed nothing, and the check missed it by calling
    # decide_pre directly — testing the layer under the defect.
    return canonical, out, paths, typed_but_wrong, tool_name


# Tools whose POST hook cannot refuse anything. GitHub documents Copilot CLI's
# postToolUse as able to "modify the tool result or inject additional context"
# and nothing more: `permissionDecision` is exclusive to preToolUse, and a
# non-zero exit is "logged and skipped — agent execution continues".
#
# So on Copilot the post-write net cannot stop a turn. Sending it a refusal it
# ignores is worse than useless: the check reads as covered and nothing happens.
# What it CAN do is put the finding in front of the model, which is enough for
# the one thing this net is for — the orchestrator's rule is to STOP and report
# on a corrupt state, and a model that has been told will follow it. That is a
# promise where Claude has a guarantee, and the difference is recorded rather
# than smoothed over.
POST_CANNOT_BLOCK = {"copilot"}


# `git … commit`, not crossing a shell separator — so `git log … | grep commit`
# is not a commit and `git -C sub commit` still is. It over-matches rather than
# under-matches on purpose: an extra prompt costs a keystroke, a missed one is
# the whole defect this gate exists for. `--dry-run` writes nothing, so it is
# the one spelling that is let through.
# A shell write whose target is inside DAW's tickets folder: a redirect onto it,
# or a command that writes the files it names (#102). Git is not here: the
# agent's commits may carry the folder as DAW left it.
_TICKET_FOLDER_WRITE = re.compile(
    r"(?:>>?|\btee\b|\bsed\s+-\S*i|\bperl\s+-\S*i|\b(?:rm|mv|cp|truncate|dd|install|ln|"
    r"touch|chmod|python3?\s+-c|jq\b[^|;&]*--in-place)\b)[^|;&]*?(?:^|[\s'\"=/>])(?:\./)?"
    r"daw/tickets(?:/|\b)")


def staged_ticket_folder_altered(repo):
    """The refusal when the index holds a copy of `daw/tickets/` that is not
    what DAW wrote (the working tree, which only DAW writes), or None. Raises
    `ask.CouldNotAsk` when git cannot say what the commit would hold."""
    def names(*extra):
        # Outside a repository `git diff` compares two files, and there is no
        # commit to hold anything: that is an answer, asked first.
        return set(ask.git(repo, "diff", "--name-only", *extra, "--", daw_state.TICKETS + "/",
                           timeout=10).out.split())
    if ask.toplevel(repo or ".", timeout=10) is None:
        return None
    altered = sorted(names("--cached") & names())
    if not altered:
        return None
    return ("DAW: the commit stages %s with content DAW did not write: the copy in the index "
            "differs from the one DAW left in the working tree. The ticket's folder may ride "
            "along with your commit only as DAW wrote it. Run `git add -- %s/` (or `git restore "
            "--staged` it) and commit again." % (", ".join(altered), daw_state.TICKETS))


# A shell command that writes the ticket registry branch `daw/tickets` (#106)
# instead of `daw new`: a push to it, a checkout, switch or worktree of it, a
# forced move or deletion of it, and `update-ref` or a fetch into it or into
# the remote-tracking ref the gate reads offline. `daw new` is a Python script
# and is not matched; reading the branch (`log`, `show`, `fetch origin`) is not.
# A quote before the ref (`"daw/tickets"`, `'HEAD:daw/tickets'`) is matched too,
# and so are git's shorthands (`heads/daw/tickets`, `remotes/origin/daw/tickets`).
_REGISTRY_REF = r"[\"']?(?:\+?[^\s:]*:)?(?:(?:refs/)?heads/|(?:refs/)?remotes/[^\s/]+/|origin/)?daw/tickets(?![\w/.-])"
_REGISTRY_WRITE = re.compile(
    r"\bgit\b[^|;&]*?\s(?:"
    r"push\b[^|;&]*\s" + _REGISTRY_REF + r"|"
    r"(?:checkout|switch)\b[^|;&]*\s" + _REGISTRY_REF + r"|"
    r"worktree\s+add\b[^|;&]*\s" + _REGISTRY_REF + r"|"
    r"branch\b[^|;&]*\s-(?:-force|-delete|-move|[A-Za-z]*[fdDmM])\b[^|;&]*\s" + _REGISTRY_REF + r"|"
    r"update-ref\b[^|;&]*\s[\"']?(?:refs/)?(?:heads|remotes/[^\s/]+)/daw/tickets(?![\w/.-])|"
    r"fetch\b[^|;&]*:[\"']?(?:(?:refs/)?(?:heads|remotes/[^\s/]+)/)?daw/tickets(?![\w/.-])"
    r")")


def shell_writes_registry(command):
    """Does this shell command write the registry branch `daw/tickets`?"""
    return bool(_REGISTRY_WRITE.search(command or ""))


def shell_writes_ticket_folder(command):
    """Does this shell command write inside `daw/tickets/`?"""
    return bool(_TICKET_FOLDER_WRITE.search(command or ""))


# The agent's shell running `daw unpark` (#109): its CLI (`daw unpark`,
# `daw.py unpark`) and the module's function (`daw_park.unpark(`, an import of
# it). An unpark is a person's answer, and `--approve` stands in for the turn
# seal of the go-back gate, so the agent that parked cannot be the one that
# answers: a person runs it in their own terminal, or the engine between runs.
# Over-matches on purpose, like the registry's check: a refused read costs a
# rewording, an agent approving its own go-back is the defect.
_UNPARK_RUN = re.compile(
    r"\bdaw(?:\.py)?[\"']?\s+unpark\b|\bunpark\s*\(|\bimport\b[^\n|;&]*\bunpark\b")


def shell_runs_unpark(command):
    """Does this shell command run `daw unpark`?"""
    return bool(_UNPARK_RUN.search(command or ""))


# …and `daw unblock` (#154), for the same reason: what a ticket waits on is a
# person's to lift, and the agent whose ticket waits is the one it stops.
_UNBLOCK_RUN = re.compile(
    r"\bdaw(?:\.py)?[\"']?\s+unblock\b|\bunblock\s*\(|\bimport\b[^\n|;&]*\bunblock\b")


def shell_runs_unblock(command):
    """Does this shell command run `daw unblock`?"""
    return bool(_UNBLOCK_RUN.search(command or ""))


_IS_COMMIT = re.compile(r"\bgit\b(?![^|&;]*--dry-run)[^|&;]*\bcommit\b")

# `gh … pr … merge`, same matching bargain. The merge is the ONE act in the
# pipeline the method itself calls irreversible-and-outward — and it shipped
# with less protection than the local, revertible commit: no hook saw it at
# all. Measured on the first end-to-end run: the user chose "merge" in a
# picker, no hook receives a picker answer, and the merge ran mid-turn.
_IS_PR_MERGE = re.compile(r"\bgh\b[^|&;]*\bpr\b[^|&;]*\bmerge\b")


# What a corrupt state is: an incident to report, never a task to take on.
#
# The two halves of this net used to say opposite things. The reporting path
# (Copilot, which cannot refuse) said stop and do not repair. The BLOCKING path —
# the one that runs on every tool that can refuse, which is most of them — said
# "Fix the state and redo the transition", and blamed Bash/jq/sed for a write the
# model had made with `Write`.
#
# Both halves were wrong in the way that matters. The accusation is a guess
# printed as a fact, so the model looks for a shell command it never ran. And the
# order to repair cannot be carried out: restoring the header without a history
# entry is refused for missing the entry, and adding the entry is refused because
# that edge is not in the graph. Told to fix it, a model tried eight times and
# then found the one thing that does work — `rm <the state file>` — which is
# precisely the outcome this net exists to prevent.
STOP_AND_REPORT = (
    "\n\nSTOP. Do not continue the pipeline, do not repair the state, and do not delete it. "
    "Report this to the user in your next message and wait for them.\n"
    "Repairing it is not yours to do: it erases the evidence of what wrote it, and the graph "
    "may have no edge back from where the file now claims to be — which is how an attempt to "
    "help turns into a loop that ends in deleting the history.\n"
    "The user's recovery is restoring their own backup, or `.daw/scripts/transition.py` from "
    "the last state the history actually supports. `git checkout` is not a recovery here: the "
    "install gitignores the state, so git has no copy of it.\n"
    "You cannot write the fix yourself — while the state is corrupt the gate refuses YOUR "
    "writes to it, by design, including the correct one. If you can compute the corrected "
    "content, save it to a scratch file outside the repo and give the user one copy command to "
    "run; do not offer to write the state."
)


def corrupt_state_reason(exc, ticket=None):
    """One sentence of finding, one instruction, on every dialect. A ticket's
    corrupt state is the reason it is parked (#109), said first."""
    lead = "%s is parked: corrupt-state. " % ticket if ticket else ""
    return (lead + "DAW FSM found an ILLEGAL state file on disk: "
            f"{str(exc).rstrip('.')}. This can come from a Bash/jq/sed write, which bypasses "
            "the pre-write hook, or from a write that was legal when it was made and is not "
            "legal now." + STOP_AND_REPORT)


def already_reported(state_path, reason):
    """Has this exact finding, about this exact file, been said already?

    The post net revalidates the state on EVERY tool call, so one corrupt file
    printed the same eight-line finding on `git status`, on `git log`, on every
    Read. That is not eight findings, it is one — and burying the instruction to
    stop under twenty repetitions of itself is what pushes a model to start
    manoeuvring instead of reporting.

    Keyed on the state's content: the moment the file changes, this is a new
    finding and is said in full again. Failing to record it only costs a repeat,
    so any IO problem here falls back to saying it.
    """
    try:
        with open(state_path, "rb") as fh:
            key = hashlib.sha256(fh.read() + reason.encode()).hexdigest()
        marker = os.path.join(daw_state.root_of(state_path),
                              ".daw-sessions", "corrupt-reported")
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        if os.path.exists(marker):
            with open(marker, encoding="utf-8") as fh:
                if fh.read().strip() == key:
                    return True
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write(key)
    except OSError:
        pass
    return False


def _corrupt_row_marker(state_path, ticket):
    return os.path.join(daw_state.root_of(state_path), ".daw-sessions",
                        "corrupt-row-%s" % ticket)


def record_corrupt_row(state_path, ticket):
    """`parked: corrupt-state` in the ticket record's row (#109), through
    `daw_tickets`, the one writer. Bookkeeping: it never fails the hook. A
    row that now says it leaves a marker, so the repair clears it again."""
    try:
        import daw_tickets
        said = daw_tickets.set_parked(daw_state.root_of(state_path), ticket, None,
                                      "corrupt-state")
        if said is None:
            marker = _corrupt_row_marker(state_path, ticket)
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write("corrupt-state\n")
    except Exception:                                         # noqa: BLE001
        pass


def clear_corrupt_row(state_path, ticket):
    """The state is legal again: the row this hook set to `corrupt-state`
    shows what the state says now (its `parked` reason, or nothing). Once,
    best effort: the marker goes whether or not the registry answered, so an
    offline repository is not fetched on every tool call."""
    marker = _corrupt_row_marker(state_path, ticket)
    if not os.path.exists(marker):
        return
    try:
        os.unlink(marker)
    except OSError:
        return
    try:
        with open(state_path, encoding="utf-8") as fh:
            parked = json.load(fh).get("parked")
        reason = parked.get("reason") if isinstance(parked, dict) else None
        import daw_tickets
        daw_tickets.set_parked(daw_state.root_of(state_path), ticket, None, reason)
    except Exception:                                         # noqa: BLE001
        pass


def count_review_rounds(state_path):
    """The post hook's count of block review rounds (#109): the sentence of
    the park when one round too many parked the ticket, else None."""
    try:
        kind, ticket = daw_state.kind_of(state_path)
        if kind != "ticket" or not os.path.isfile(state_path):
            return None
        root = daw_state.root_of(state_path)
        import daw_park
        with open(os.devnull, "w") as quiet:
            if daw_park.record_reviews(root, ticket, err=quiet) is None:
                return None
        parked = daw_park.parked_of(root, ticket)
        return (daw_park.describe(ticket, parked) + ". " + daw_park.remedy(ticket, parked)
                if parked else None)
    except ask.CouldNotAsk as why:
        ask.notice("the review rounds of this block were not counted", why)
        return None
    except Exception:                                         # noqa: BLE001
        return None


def report_post(dialect, reason):
    """Say it where a refusal is not available. Exits 0 on purpose."""
    if dialect == "copilot":
        print(json.dumps({"additionalContext": "DAW: " + reason}))
    print(reason, file=sys.stderr)
    sys.exit(0)


def notice_post(dialect, reason):
    """A finding that is not a refusal, said where the tool actually listens.

    This used to be a bare print to stderr next to an exit 0 — and stderr on
    an allowed call reaches no model in any harness. Measured live (Copilot
    CLI 1.0.80, 2026-08-25): source written through a shell in IDLE, the note
    composed and printed, and the session's own probe read "no hook output".
    The suite missed it for the same reason it existed: its check captured
    `2>&1`, so it proved the note was computed, never that it arrived.

    Where a tool documents a context channel for a non-blocking hook, the note
    rides it. Where none is documented (codex, cursor, gemini), stderr is all
    there is, and this comment says so rather than inventing a schema — a
    guess that parses wrong can turn a note into a discarded hook.
    """
    if dialect == "copilot":
        print(json.dumps({"additionalContext": reason}))
    elif dialect == "standard":
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": reason}}))
    print(reason, file=sys.stderr)
    sys.exit(0)


def deny(dialect, reason):
    """Refuse the write in the dialect this tool understands."""
    if dialect == "copilot":
        # GitHub's preToolUse schema. `decision`/`reason` belong to agentStop;
        # sending those meant the refusal only landed by virtue of exit 2, and
        # the reason never reached the model through the documented channel.
        print(json.dumps({"permissionDecision": "deny",
                          "permissionDecisionReason": reason}))
    elif dialect == "cursor":
        print(json.dumps({"permission": "deny", "agent_message": reason,
                          "user_message": "DAW blocked this write."}))
    elif dialect == "gemini":
        print(json.dumps({"decision": "deny", "reason": reason}))
    elif dialect == "codex":
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason}}))
    print(reason, file=sys.stderr)
    sys.exit(2)


# Where the message being proposed lives, and the proof that a human saw it.
#
# `daw-commit` writes the message it is showing to PROPOSAL. The turn hook —
# which runs when the user speaks, and only then — stamps SEAL with a digest of
# whatever PROPOSAL held at that moment. A commit is allowed when the digest of
# the message it is about to write matches the sealed one, which can only be
# true if that exact text was on screen before the user answered.
#
# The first design refused the FIRST attempt and allowed the second, counting
# turns. It enforced the same thing and cost a round trip every time: a model
# that had done exactly the right thing — shown the message, waited, been told
# to go — still had its attempt refused, because it was the first attempt the
# gate had seen. Sealing at proposal time instead of at attempt time removes
# that, and buys something the counter never had: the bytes are compared, so
# showing one message and committing another is no longer possible.
def _paths(repo):
    """The proposal the model writes, and the seal only a hook writes.

    They are deliberately in different places. `.daw-sessions/` holds the
    receipts six of the eight gates read, so every write into it is refused in
    every phase — a model that could write there could forge a gate. The first
    version of this put the proposal there, and DAW's own painted-door eval
    caught it in one run: a skill ordering a write the guard refuses is the
    defect this repository has spent the most time removing.
    `.daw-work/` is the runtime that IS writable, in every phase, by design.
    """
    base = repo or "."
    return (os.path.join(base, ".daw-work", "commit-message.txt"),
            os.path.join(base, ".daw-sessions", "commit-seen"))


def _goback_paths(repo):
    """The go-back reason the model writes, and the seal only a hook writes.

    Same split as the commit pair, for the same measured reason: the proposal
    lives in the runtime that is writable in every phase, the seal where no
    model can write."""
    base = repo or "."
    return (os.path.join(base, ".daw-work", "goback-proposal.txt"),
            os.path.join(base, ".daw-sessions", "goback-seen"))


def _digest(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read().strip()).hexdigest()
    except OSError:
        return None


def seal_proposal(repo):
    """The user just spoke: whatever is being proposed, they have now seen it.

    Both proposals — the commit message and the merge. Each seal binds the
    exact bytes that were on screen when the user answered.
    """
    for proposal, seal in (_paths(repo), _merge_paths(repo), _goback_paths(repo)):
        digest = _digest(proposal)
        if digest is None:
            continue
        try:
            os.makedirs(os.path.dirname(seal), exist_ok=True)
            with open(seal, "w", encoding="utf-8") as fh:
                fh.write(digest)
        except OSError:
            pass                     # never fail a turn over bookkeeping


def commit_verdict(repo, command, require_seal=True):
    """None to allow, or the reason to refuse.

    `require_seal=False` is Copilot's lane: that tool has no UserPromptSubmit
    equivalent, so the seal — proof the user's turn happened — cannot exist
    there, and demanding it would refuse every commit forever. What CAN be held
    everywhere is the rest: the message comes from the file the skill shows
    (`-F`, never `-m` through shell quoting), the file exists, and its trailers
    are the method's. A partial gate that says it is partial beats a gap that
    reads as coverage — same sentence as POST_CANNOT_BLOCK.
    """
    proposal, seal = _paths(repo)
    rel = os.path.join(".daw-work", "commit-message.txt")
    howto = (
        "\nHow this works: write the message you are about to show — gitmoji, type, scope, body "
        "and trailers, exactly as it will be committed — to `%s`, show it to the user, and END "
        "YOUR TURN. When they answer, commit it with:\n"
        "    git commit -F %s\n"
        "The file is what gets committed, so what they read and what lands are the same bytes." % (rel, rel))
    # The message has to come from the file, so no comparison of shell-quoted
    # text is needed — and none can be got wrong. `-m` through the shell is the
    # same quoting problem that took `--set` out of the transition helper.
    if not re.search(r"(?:^|\s)(?:-F|--file)[=\s]+\S*\.daw-work/commit-message\.txt", command):
        return ("DAW (step-by-step): a commit takes its message from the file the user was shown."
                + howto)
    digest = _digest(proposal)
    if digest is None:
        return ("DAW (step-by-step): `%s` does not exist, so nothing says the user has seen this "
                "message." % rel) + howto
    try:
        with open(seal, encoding="utf-8") as fh:
            sealed = fh.read().strip()
    except OSError:
        sealed = ""
    if require_seal and sealed != digest:
        return (
            "DAW (step-by-step): this message has not been in front of the user yet — it was written "
            "during the turn you are still in.\n"
            "`daw-commit` step 7 is to present it and step 8 is to commit only after they "
            "approve, and `step-by-step` means every step waits for a person. Show it, end your turn, "
            "and run the same command once they have answered. Do NOT reach for a different "
            "command: the refusal is the pause, not an obstacle to route around.\n"
            "If the user wants commits to stop waiting, that is `autonomy: autopilot`, decided in "
            "CLASSIFY with the cost stated, not something to infer from impatience.")
    # The trailers, which is the only part of the message a gate can judge.
    #
    # `commits.instructions.md` says it in capitals — NEVER `Co-Authored-By`;
    # DAW discloses with `AI-assisted: yes` — and nothing read the file it was
    # written about. Measured live on Copilot: the model composed the message,
    # the user approved it, and it carried
    # `Co-authored-by: Copilot <…@users.noreply.github.com>`, which is the tool's
    # own default doing what the rule forbids. Every commit in the repository's
    # history then carries an attribution its own method rejects.
    #
    # Only the trailer is judged. What the body SAYS is the model's to write and
    # the user's to approve; who it claims wrote the code is not.
    try:
        with open(proposal, encoding="utf-8") as fh:
            body = fh.read()
    except OSError:
        body = ""
    bad = [m.group(0) for m in re.finditer(
        r"^[ \t]*(Co-Authored-By|Signed-off-by-AI|🤖 Generated with[^\n]*)\s*:?[^\n]*$",
        body, re.IGNORECASE | re.MULTILINE)]
    if bad:
        return (
            "DAW: the message carries a trailer the method does not use: %s.\n"
            "Disclosure in DAW is `AI-assisted: yes` (or `AI-full: yes`) and nothing else — "
            "`Co-Authored-By` is your tool's default, not this repository's convention, and it "
            "attributes authorship the project did not agree to. Take the line out of `%s`, show "
            "the corrected message to the user, and commit that."
            % (", ".join(sorted({b.strip().split(":")[0] for b in bad})), rel))

    # NOT consumed here. This runs before `git commit` does, and the first
    # version unlinked proposal and seal at this point — so a commit that the
    # gate allowed and git then refused (GPG signing with no TTY, a pre-commit
    # hook, an empty index) had already lost both files. The model found
    # `.daw-work/` empty, rewrote the same approved bytes, and was refused as
    # never-seen: the gate ate the approval and then blamed the user for its
    # absence. Measured, on the first manual run that reached this gate. The
    # permission is spent by the commit EXISTING — `consume_spent_proposal`,
    # from the post hook — not by the gate agreeing.
    return None


def _merge_paths(repo):
    """The merge proposal and its seal — the commit gate's shape, second act."""
    base = repo or "."
    return (os.path.join(base, ".daw-work", "merge-proposal.txt"),
            os.path.join(base, ".daw-sessions", "merge-seen"))


def merge_verdict(repo, command, require_seal=True):
    """None to allow a `gh pr merge`, or the reason to refuse.

    Unlike the commit gate, this one applies under BOTH autonomy modes — the
    method has said so in prose from the day `autopilot` existed ("merging a pull
    request keeps its confirmation in both modes") and this is the hook that
    makes the sentence true. And nothing is consumed here: the commit gate
    taught that lesson — the permission is spent by the act EXISTING, which for
    a merge means the forge saying MERGED, read by the post hook.
    """
    proposal, seal = _merge_paths(repo)
    rel = os.path.join(".daw-work", "merge-proposal.txt")
    howto = (
        "\nHow this works: write what is about to happen — `merge PR #<n> into <base>` and the "
        "PR's title — to `%s`, show it to the user, and END YOUR TURN. When they answer, run "
        "the same `gh pr merge` again. A merge leaves the repository and nobody here can "
        "revert it, so it waits for a person in EVERY autonomy mode: `autopilot` removes the "
        "pauses on arrows, not this. A picker choice is not the answer — no hook receives "
        "one; the message is." % rel)
    digest = _digest(proposal)
    if digest is None:
        return ("DAW: a merge runs only after the user has seen, in this conversation, exactly "
                "what will be merged." + howto)
    try:
        with open(seal, encoding="utf-8") as fh:
            sealed = fh.read().strip()
    except OSError:
        sealed = ""
    if require_seal and sealed != digest:
        return (
            "DAW: this merge proposal has not been in front of the user yet — it was written "
            "during the turn you are still in. Show it, end your turn, and run the same "
            "command once they have answered. The refusal is the pause, not an obstacle to "
            "route around." + howto)
    return None


def consume_spent_merge(repo):
    """Unlink the merge proposal and seal once the forge says MERGED.

    Reads the PR number out of the proposal itself — the text the user approved
    names the act — and asks `gh`. No answer, no consumption: a failed or
    still-pending merge leaves the approval standing, and the same command
    retries without costing another turn. A question nobody could ask is said,
    and asked again at the next call.
    """
    proposal, seal = _merge_paths(repo)
    try:
        with open(proposal, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return
    m = re.search(r"#(\d+)", text)
    if not m:
        return
    out = ask.gh(repo or ".", "pr", "view", m.group(1), "--json", "state", timeout=10)
    if not out.asked:
        ask.notice("the approved merge proposal stays, because whether it is merged is not known",
                   out.failure)
        return
    try:
        state = json.loads(out.out or "{}").get("state")
    except (ValueError, AttributeError):
        return
    if str(state).upper() != "MERGED":
        return
    for path in (proposal, seal):
        try:
            os.unlink(path)
        except OSError:
            pass


def consume_spent_goback(repo):
    """Unlink the go-back proposal and seal once the edge it names has landed.

    Read from the state on disk — post mode fires right after the write — and
    only when the LAST history entry is the named edge: an unconsumed proposal
    for an edge still pending keeps its approval, and the same transition can
    be retried without costing another turn."""
    proposal, seal = _goback_paths(repo)
    try:
        with open(proposal, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return
    try:
        with open(daw_state.state_path(repo or "."), encoding="utf-8") as fh:
            history = (json.load(fh) or {}).get("history") or []
    except ask.CouldNotAsk as why:
        ask.notice("the approved go-back proposal stays, because whether it landed is not known",
                   why)
        return
    except (OSError, ValueError, AttributeError):
        return
    last = history[-1] if history and isinstance(history[-1], dict) else {}
    frm, to = last.get("from"), last.get("to")
    if not (frm and to):
        return
    if ("%s -> %s" % (frm, to)) not in text and ("%s->%s" % (frm, to)) not in text:
        return
    for path in (proposal, seal):
        try:
            os.unlink(path)
        except OSError:
            pass


def consume_spent_proposal(repo):
    """Unlink proposal and seal once the commit they approved is on HEAD.

    Called from `--mode post`, which fires after every tool call — so right
    after the `git commit` that used them. Compares HEAD's message to the
    proposal the same way the seal does (stripped bytes), and touches nothing
    unless they match: a failed commit leaves the approval standing, and the
    same `git commit -F` can be retried without costing the user another turn.
    """
    proposal, seal = _paths(repo)
    digest = _digest(proposal)
    if digest is None:
        return
    try:
        if ask.head(repo or ".", timeout=10) is None:
            return                   # no repo or no commit yet: nothing was spent
        head = ask.git(repo, "log", "-1", "--format=%B", timeout=10).out
    except ask.CouldNotAsk as why:
        ask.notice("the approved commit proposal stays, because whether it landed is not known",
                   why)
        return
    if hashlib.sha256(head.strip().encode("utf-8")).hexdigest() != digest:
        return
    for path in (proposal, seal):    # spent: the next commit is proposed afresh
        try:
            os.unlink(path)
        except OSError:
            pass


# ── Time, recorded and never judged ──────────────────────────────────────────
#
# What `daw report` measures as human wait is the gap between the end of the
# agent's turn and the person's next prompt. The end is written to
# `.daw-sessions/last-activity` by the tool's end-of-turn event where it has one
# (`--mode stop`, idle_from "stop"), and by every post hook otherwise (idle_from
# "last-tool", which overstates the wait by the agent's final reply). The turn
# hook reads it and appends a `turn` record. None of this decides anything, and
# every write is best effort: bookkeeping must never fail a hook.

def _last_activity_path(repo):
    return os.path.join(repo or ".", ".daw-sessions", "last-activity")


def _pipeline_started(repo, state=None):
    """Whether this project has a DAW pipeline: a state file, or a drop-in
    install. The same test as `started` in session-boot.py. A plugin's hooks
    load in every repository the person opens, and DAW stays read-only in one
    with no pipeline, so the timing bookkeeping writes nothing there."""
    root = repo or (daw_state.root_of(state) if state else ".")
    try:
        if not state:
            state = daw_state.state_path(root)
        found = os.path.exists(state) or daw_state.resolve(root)[0] != "none"
    except ask.CouldNotAsk as why:
        # Timing only: what is not known to be a pipeline is not timed.
        ask.notice("this moment is not timed, because the ticket here is not known", why)
        return False
    return (found
            or os.path.exists(daw_state.legacy_path(root))
            or os.path.isdir(os.path.join(root, *daw_state.TICKETS.split("/")))
            or os.path.isfile(os.path.join(root, ".daw", "orchestrator.md")))


def mark_activity(repo, idle_from):
    if not _pipeline_started(repo):
        return
    try:
        path = _last_activity_path(repo)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"at": daw_receipt.now_iso(), "idle_from": idle_from}, fh)
    except Exception:                                         # noqa: BLE001
        pass


def _journal_record(state, record):
    """Append one record to the journal through the validator's one writer,
    which stamps `at`. Best effort."""
    try:
        vt = _VALIDATOR or _load_validator()
        vt._journal_append(state, [record])
    except Exception:                                         # noqa: BLE001
        pass


def record_turn(repo, state):
    """The person spoke: how long had the agent been idle, and since what."""
    if not _pipeline_started(repo, state):
        return
    try:
        with open(_last_activity_path(repo), encoding="utf-8") as fh:
            last = json.load(fh)
        since, source = last.get("at"), last.get("idle_from")
    except Exception:                                         # noqa: BLE001
        return
    # Consumed: the next turn's wait starts from the next activity, never again
    # from this one, so two prompts with nothing between them are not one wait
    # counted twice.
    try:
        os.unlink(_last_activity_path(repo))
    except OSError:
        pass
    if not isinstance(since, str) or source not in ("stop", "last-tool"):
        return
    _journal_record(state, {"record": "turn", "at": daw_receipt.now_iso(),
                            "idle_since": since, "idle_from": source})


def record_run_turn(repo, state):
    """A run's prompt arrived: journal it as the run's turn, never a person's."""
    if not _pipeline_started(repo, state):
        return
    try:
        _journal_record(state, {"record": "turn", "by": "run", "at": daw_receipt.now_iso(),
                                "ticket": daw_state.run_scope()[0]})
    except Exception:                                         # noqa: BLE001
        pass


def record_subagent(state, dialect, event_name, raw, tool=None):
    """A subagent call started or ended: journal it, by name.

    The name is what the orchestrator dispatched (`subagent_type`), else the
    call's description, else `unknown`. With `tool`, the adapter's id, a
    subagent of DAW's starts on its role's model (#115, `daw_models`): the
    record says which, and what is returned is the hook's output that sets it.
    None otherwise. This has no refusal path: whatever goes wrong, the call
    goes ahead as it came, untimed.
    """
    if not _pipeline_started(None, state):
        return None
    output = None
    try:
        try:
            event = json.loads(raw) if raw.strip() else {}
        except ValueError:
            event = {}
        if not isinstance(event, dict):
            event = {}
        _, tool_input, _, _, _ = normalize(event, dialect)
        name = tool_input.get("subagent_type") or tool_input.get("description")
        name = name.strip() if isinstance(name, str) and name.strip() else "unknown"
        record = {"record": "subagent", "name": name[:200],
                  "event": event_name, "at": daw_receipt.now_iso()}
        if tool:
            more, output = _subagent_model(state, tool, event_name, event,
                                           tool_input.get("subagent_type"))
            record.update(more)
        _journal_record(state, record)
    except Exception:                                         # noqa: BLE001
        pass
    return output


def _subagent_model(state, tool, event_name, event, agent):
    """`(what the record gains, the hook's output or None)`: the model of the
    agent's role at its start, the model the tool says it ran at its end, and
    nothing for a subagent that is not DAW's."""
    try:
        import daw_models
        try:
            with open(state, encoding="utf-8") as fh:
                ticket = json.load(fh)
        except (OSError, ValueError):
            ticket = None
        ticket = ticket if isinstance(ticket, dict) else {}
        if daw_models.role_of_agent(agent, ticket.get("phase")) is None:
            return {}, None
        if event_name == "end":
            ran = daw_models.resolved(event)
            return ({"resolved_model": ran} if ran else {}), None
        chosen = daw_models.for_subagent(daw_state.root_of(state), ticket, tool, agent)
        return dict(chosen, tool=tool), daw_models.start_output(tool, event, chosen)
    except Exception:                                         # noqa: BLE001
        return {}, None


def allow(dialect):
    # Tools that read a JSON verdict want a well-formed one; the rest treat any
    # stdout on an allow as noise, so they get silence. Cursor is explicit
    # because an empty object there reads as "no decision", and a hook that
    # declines to decide is not the same as one that approves.
    if dialect == "cursor":
        print(json.dumps({"permission": "allow"}))
    elif dialect in ("copilot", "gemini", "codex"):
        print("{}")
    sys.exit(0)


_VALIDATOR = None

# The modes that record and never judge: the call goes on whatever they find.
NEVER_REFUSES = ("subagent", "turn", "stop")


def _argument(name, default):
    """`--name X` or `--name=X` of this command line, before argparse read it."""
    argv = sys.argv[1:]
    for i, word in enumerate(argv):
        if word == name and i + 1 < len(argv):
            return argv[i + 1]
        if word.startswith(name + "="):
            return word[len(name) + 1:]
    return default


def could_not_look(why):
    """What a mode that judges does when a question it needs cannot be asked:
    it refuses, and says that it could not look, never that something is wrong
    with the state. On a tool whose post hook cannot refuse, it says it."""
    mode, dialect = _argument("--mode", "pre"), _argument("--dialect", "standard")
    if mode in NEVER_REFUSES:
        ask.notice("nothing was recorded of this moment", why)
        sys.exit(0)
    if mode == "post":
        reason = ("DAW could not look at this ticket after the last command, so whether its state "
                  "is right is not known, and nothing was changed: %s." % why)
        (report_post if dialect in POST_CANNOT_BLOCK else deny)(dialect, reason)
    deny(dialect, "DAW refused this, because it could not look: %s." % why)


def main():
    global _VALIDATOR
    ap = argparse.ArgumentParser()
    # The choices come off the table itself, so the two cannot disagree: a name
    # the table does not carry is a mistake, not a quiet fall back to generic.
    ap.add_argument("--dialect", choices=tuple(DIALECTS), default="standard")
    ap.add_argument("--mode", choices=("pre", "post", "commit", "turn", "stop", "subagent"),
                    default="pre")
    ap.add_argument("--event", choices=("start", "end"), default="start",
                    help="--mode subagent: the call is starting or has ended")
    ap.add_argument("--tool", default=None,
                    help="--mode subagent: the adapter's id, so the call starts on its role's "
                         "model (daw_models.py)")
    ap.add_argument("--state", default=None,
                    help="the state file; omitted, daw_state.resolve finds it from --repo (#102)")
    ap.add_argument("--graph", required=True)
    ap.add_argument("--repo", default=None,
                    help="repo root; relative paths in the event resolve against it")
    # Where the method itself lives, which under a plugin install is NOT inside
    # the repo — and every guard on DAW's own files was written as "is this path
    # under the repo root?". So the graph, this file and the validator were all
    # writable, and the plugin root is shared, so one write disarmed DAW in every
    # repository using it. The hooks already resolve this path to find the gate;
    # passing it costs nothing and is the only thing that knows where the method
    # is when it is not in the repo.
    ap.add_argument("--method", default=None,
                    help="the method root (.daw, or the plugin's copy); no phase writes inside it")
    args = ap.parse_args()
    if args.state is None:
        # Every adapter passes the repository root and lets the resolver say
        # where the state is: the ticket's file on its branch, the CLASSIFY
        # file, an open legacy ticket's, or none (IDLE).
        try:
            args.state = daw_state.state_path(args.repo or daw_state.find_root() or ".")
        except ask.CouldNotAsk as why:
            if args.mode not in NEVER_REFUSES:
                raise                    # refused below, saying what could not be asked
            ask.notice("this moment is not timed, because the ticket here is not known", why)

    if args.mode == "subagent":
        # Timing and the role's model, separate from the write gate: it
        # records, may set the model the call starts with, and always allows.
        # There is no deny on this path, so it cannot be used to block a
        # subagent, and it fails open on anything (see the guard at the bottom).
        try:
            _VALIDATOR = _load_validator()
        except Exception:                                     # noqa: BLE001
            _VALIDATOR = None
        try:
            raw = sys.stdin.read()
        except Exception:                                     # noqa: BLE001
            raw = ""
        output = record_subagent(args.state, args.dialect, args.event, raw, args.tool)
        if output:
            print(json.dumps(output))
            sys.exit(0)
        allow(args.dialect)

    if args.mode == "stop":
        # The agent's turn ended. Recorded, and nothing else: no verdict, no
        # output, exit 0 whatever happens.
        mark_activity(args.repo, "stop")
        sys.exit(0)

    if args.mode == "turn":
        # The user just spoke. Two things follow from that and nothing else
        # does: whatever was being proposed to them has now been seen, and a
        # turn has passed — which is the only signal a hook has that the run is
        # allowed to take its next arrow. This decides nothing and prints
        # nothing: whatever a hook on this event writes to stdout is prepended
        # to the user's own message.
        if daw_state.run_scope() is not None:
            # A run (#110) wrote this prompt, not a person: it seals no
            # proposal and counts no turn, so every approval that waits on a
            # person's turn (one arrow per turn, the go-back, the commit, the
            # merge) stays unmet until a person gives it (`daw unpark
            # --approve`). The turn is journalled as the run's.
            record_run_turn(args.repo, args.state)
            sys.exit(0)
        record_turn(args.repo, args.state)
        seal_proposal(args.repo)
        try:
            counter = os.path.join(args.repo or ".", ".daw-sessions", "turn")
            os.makedirs(os.path.dirname(counter), exist_ok=True)
            try:
                with open(counter, encoding="utf-8") as fh:
                    n = int(fh.read().strip())
            except (OSError, ValueError):
                n = 0
            with open(counter, "w", encoding="utf-8") as fh:
                fh.write(str(n + 1))
        except OSError:
            pass                     # never fail a turn over bookkeeping
        sys.exit(0)

    _VALIDATOR = vt = _load_validator()

    if args.mode == "post":
        # The last thing the agent did, for the human-wait measure on tools with
        # no end-of-turn event. Before judgment, and it never fails the hook.
        mark_activity(args.repo, "last-tool")
        # Bookkeeping before judgment: if the commit the user approved now
        # exists on HEAD — or the merge they approved is MERGED at the forge —
        # its proposal and seal are spent. This decides nothing about the state
        # and never fails the hook.
        consume_spent_proposal(args.repo)
        consume_spent_merge(args.repo)
        consume_spent_goback(args.repo)
        # Not every tool's post hook can refuse. On the ones that cannot, saying
        # it is all there is — and saying it is still worth doing.
        _refuse = report_post if args.dialect in POST_CANNOT_BLOCK else deny

        _kind, _ticket = daw_state.kind_of(args.state)
        _ticket = _ticket if _kind == "ticket" else None

        def refuse(dialect, reason, corrupt=False):
            """Still refuses every time; says the whole finding only the first."""
            if already_reported(args.state, reason):
                reason = ("DAW: the state file is still the corrupt one reported above. "
                          "STOP and wait for the user — nothing here is yours to repair.")
                if corrupt and _ticket:
                    reason = "%s is parked: corrupt-state. %s" % (_ticket, reason)
            elif corrupt and _ticket:
                # The first report only: the ticket record's row says it too,
                # best effort, and never more than once per finding.
                record_corrupt_row(args.state, _ticket)
            _refuse(dialect, reason)

        try:
            reason = vt.decide_post(args.state, args.graph)
        except vt.Block as exc:
            # `{exc}.` doubled the full stop on every reason that already ended
            # in one — which is most of them, and it is the first thing a user
            # sees when the net catches something.
            refuse(args.dialect, corrupt_state_reason(exc, _ticket), corrupt=True)
        if reason:
            refuse(args.dialect, reason + STOP_AND_REPORT)
        # Legal again: a row this hook said `corrupt-state` on says the
        # state's own `parked` again (#109, review of #149).
        if _ticket:
            clear_corrupt_row(args.state, _ticket)
        # Block review rounds (#109): each new content of a failing
        # `.daw-work/review-block-N.md` is one round, and at
        # `limits.review-rounds` the ticket is parked. Bookkeeping: it never
        # fails the hook, and says only a park.
        _parked = count_review_rounds(args.state)
        if _parked:
            notice_post(args.dialect, "DAW: " + _parked)
        # Detection, not prevention, and deliberately not a refusal: the shell
        # bypasses the pre-write guard, and DAW cannot tell the agent's shell
        # from the user's own editing in another terminal. See
        # `source_changed_in_no_source_phase` and decision 12 in RATIONALE.md.
        if args.repo:
            try:
                phase = json.load(open(args.state, encoding="utf-8")).get("phase")
            except (OSError, ValueError, AttributeError):
                phase = None
            if phase:
                note = vt.source_changed_in_no_source_phase(args.repo, phase)
                if note:
                    # Journal first, then say it: on the tools that swallow the
                    # context channel the record is all that remains, and "did
                    # the detection fire?" has to have an answer after the run.
                    vt.record_notice(args.state, note)
                    notice_post(args.dialect, f"DAW notices: {note}")
        allow(args.dialect)

    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except ValueError:
        allow(args.dialect)          # unreadable envelope: not ours to judge
    if not isinstance(event, dict):
        allow(args.dialect)

    # Housekeeping, not policy — the rule at the top of this file is about
    # DECISIONS, and this decides nothing: it says "still here" on behalf of a
    # session that is plainly still here, since it is asking for a verdict. The
    # marker expires after two hours, and only the Claude adapter had a second
    # PreToolUse shim to refresh it from; in the other five tools every session
    # longer than that was swept off disk and the concurrency guard went quiet
    # for exactly the sessions worth warning about. The write itself lives in
    # session-boot.py, so there is still one definition of what a marker is.
    _touch_marker(args.repo, event.get("session_id") or event.get("sessionId"))

    tool_name, tool_input, paths, typed_but_wrong, raw_name = normalize(event, args.dialect)

    # A shell command that writes inside DAW's tickets folder (#102). The
    # write tools are judged by decide_pre on their path; a shell has no path
    # field, so the spellings that write a named file are read off the command.
    # Partial, like every reading of shell, and said to be: post mode still
    # replays the state that lands.
    if args.mode in ("pre", "commit"):
        _shell = tool_input.get("command")
        if isinstance(_shell, str) and shell_writes_registry(_shell):
            deny(args.dialect, "DAW blocked this command: it writes the ticket registry, the "
                 "branch `daw/tickets`, which `daw new` writes and the agent never does. A "
                 "ticket's ID and its record come from `python3 .daw/scripts/daw.py new --type "
                 "<TIER> --title \"<title>\"`; the branch is never checked out, moved, merged or "
                 "force-pushed.")
        if isinstance(_shell, str) and shell_runs_unpark(_shell):
            deny(args.dialect, "DAW blocked this command: `daw unpark` is a person's answer to "
                 "a parked ticket, never the agent's. Its `--approve` stands in for the user "
                 "having seen the go-back question, and its `--answer` lifts a limit, so the "
                 "agent that parked the ticket cannot be the one that unparks it. Say what is "
                 "parked and why, and END YOUR TURN: the person runs `daw unpark` in their own "
                 "terminal (or answers here, and the go-back gate takes their turn's seal).")
        if isinstance(_shell, str) and shell_runs_unblock(_shell):
            deny(args.dialect, "DAW blocked this command: `daw unblock` is a person's, never the "
                 "agent's. A ticket waits on another because somebody said so, and the agent "
                 "that is stopped by it cannot be the one that lifts it. Say what it waits on "
                 "and why, and END YOUR TURN: the person runs `daw unblock` in their own "
                 "terminal.")
        if isinstance(_shell, str) and shell_writes_ticket_folder(_shell):
            _proof = daw_state.daw_only_reason(_shell)
            if _proof:
                deny(args.dialect, "DAW blocked this command: " + _proof)
            deny(args.dialect, "DAW blocked this command: it writes inside `daw/tickets/`, the "
                 "ticket's state, which DAW writes and the agent never edits. Move the ticket "
                 "with `.daw/scripts/transition.py --write` (with `--session <id>` while the ticket is "
                 "taken).")
        # A ticket's move by a session that is not its owner (#104): the
        # decision is the validator's; the hook passes the event's session.
        if isinstance(_shell, str):
            _owner = vt.owner_refusal(args.repo or daw_state.find_root() or ".", _shell,
                                      event.get("session_id") or event.get("sessionId"))
            if _owner:
                deny(args.dialect, "DAW blocked this command: " + _owner)

    if args.mode == "commit":
        # Anything that is not a commit or a merge is not this gate's business.
        # The matcher fires on every shell call, so silence on the rest is the
        # point.
        command = tool_input.get("command")
        if not isinstance(command, str):
            allow(args.dialect)
        # The merge first, and OUTSIDE the autonomy exemption below: a merge
        # keeps its confirmation in both modes, which is the method's own
        # sentence — this is the hook that makes it true.
        if _IS_PR_MERGE.search(command):
            reason = merge_verdict(args.repo, command)
            if reason:
                deny(args.dialect, reason)
            allow(args.dialect)
        if not _IS_COMMIT.search(command):
            allow(args.dialect)
        # DAW's folder may ride along with the agent's commit, as DAW wrote it
        # (#102) — and only so: a staged copy that differs from the one in the
        # working tree is not DAW's. Held in both autonomy modes.
        reason = staged_ticket_folder_altered(args.repo)
        if reason:
            deny(args.dialect, reason)
        # `autopilot` was opted into with the cost stated out loud, and what it
        # removes is the asking, not the showing. A commit is local and
        # reversible, so it is not one of the acts that keep their confirmation
        # in both modes — those are the ones that leave the repository. The
        # mode is daw_state's answer, so a ticket that chose it under its old
        # name is read the same (#161).
        try:
            with open(args.state, encoding="utf-8") as fh:
                autonomy = (json.load(fh) or {}).get("autonomy")
        except (OSError, ValueError, AttributeError):
            autonomy = None              # unreadable reads as step-by-step, like absent
        if daw_state.is_autopilot(autonomy):
            allow(args.dialect)
        reason = commit_verdict(args.repo, command)
        if reason:
            deny(args.dialect, reason)
        allow(args.dialect)

    # Copilot's partial commit/merge gate. That tool wires no UserPromptSubmit
    # equivalent, so the full gate — whose seal is proof the user's turn
    # happened — cannot run there, and for a long time NOTHING ran: a `git
    # commit -m` in a Copilot session was gated by nobody (measured live: the
    # probe committed straight from IDLE, exit 0). What its preToolUse CAN
    # hold, it now holds: the message comes from the shown file, its trailers
    # are the method's, and a merge does not run before its proposal exists on
    # disk. Partial, and said to be partial — the seal's guarantee is Claude's,
    # and the difference is recorded rather than smoothed over.
    if args.mode == "pre" and args.dialect == "copilot":
        _cmd = tool_input.get("command")
        if isinstance(_cmd, str) and _cmd.strip():
            if _IS_PR_MERGE.search(_cmd):
                reason = merge_verdict(args.repo, _cmd, require_seal=False)
                if reason:
                    deny(args.dialect, reason)
            elif _IS_COMMIT.search(_cmd):
                try:
                    with open(args.state, encoding="utf-8") as fh:
                        _autonomy = (json.load(fh) or {}).get("autonomy")
                except (OSError, ValueError, AttributeError):
                    _autonomy = None
                if not daw_state.is_autopilot(_autonomy):
                    reason = commit_verdict(args.repo, _cmd, require_seal=False)
                    if reason:
                        deny(args.dialect, reason)

    if typed_but_wrong:
        deny(args.dialect,
             "the event names a file path that is not a string, so this write cannot be "
             "judged. A path DAW cannot read is not a path it can allow.")

    try:
        reason = vt.decide_pre(args.state, args.graph, tool_name, tool_input, paths,
                               repo=args.repo, raw_tool=raw_name, method=args.method)
    except vt.Block as exc:
        deny(args.dialect, f"DAW FSM blocked the write to the state: {exc}")
    if reason:
        deny(args.dialect, f"DAW blocked this write: {reason}")
    allow(args.dialect)


if __name__ == "__main__":
    # Fail CLOSED on anything unexpected. An uncaught exception exits 1, and 1 is
    # not a refusal — every harness reads it as "the hook errored" and lets the
    # write through.
    try:
        main()
    except SystemExit:
        raise
    except ask.CouldNotAsk as why:
        could_not_look(why)
    except Exception as exc:                                  # noqa: BLE001
        if _argument("--mode", None) == "subagent":
            # The timing hook fails OPEN: it has no verdict to give, and a
            # subagent refused over bookkeeping would be the bigger fault.
            sys.exit(0)
        deny(_argument("--dialect", "standard"), f"DAW could not reach a verdict ({type(exc).__name__}: {exc}). Refusing the "
                 "write — a state it cannot read is a state it cannot vouch for.")
