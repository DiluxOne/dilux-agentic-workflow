#!/usr/bin/env python3
"""DAW FSM transition validation.

Two modes (same graph, same `validate()`):

- `--mode pre` (PreToolUse, default): reads the event from stdin; if the target
  is the state file, validates disk→new (reconstructed from tool_input) BEFORE
  the write lands. Covers Edit|Write|NotebookEdit (the hook's matcher).
- `--mode post` (PostToolUse): ignores the event; revalidates the state ON DISK
  as a complete chain from IDLE (the `history` IS the chain, no external
  reference needed) after any tool — including Bash/jq, which the PreToolUse
  matcher never sees. Illegal → exit 2 (does not undo, it stops). Tool-agnostic,
  path-agnostic, stateless.

exit 0 = allow, exit 2 = block (with the reason on stderr). Validation is
anchored on the history entries that were APPENDED, not on the phase on disk:
the model does not always persist an intermediate CLASSIFY.
"""
import argparse
import datetime
import fnmatch
import hashlib
import importlib
import json
import os
import re
import sys
import importlib.util as _ilu

# The one matcher of "does this branch name this ticket" (#95): both gates
# below and the index's row update ask it, so no two of them can disagree.
# Loaded once per process and registered, so every module that asks holds
# the SAME function: one matcher, not two copies that happen to agree today.
_branch = sys.modules.get("daw_branch")
if _branch is None:
    _bspec = _ilu.spec_from_file_location(
        "daw_branch",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "daw_branch.py"))
    _branch = _ilu.module_from_spec(_bspec)
    _bspec.loader.exec_module(_branch)
    sys.modules["daw_branch"] = _branch

# Where the state is (#102): the one resolver every script and hook asks.
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_state  # noqa: E402
import daw_worker  # noqa: E402  (no credential in a journal line, #111)

# Verbs that mean a tool is writing. Matched as substrings because every tool
# spells it differently — `Write`, `write_file`, `create_file`, `apply_patch`,
# `str_replace_editor`, `NotebookEdit`. A tool whose name says none of these and
# whose payload carries no content is reading, and a read is judged by nobody.
READ_VERBS = ("read", "view", "list", "ls", "cat", "search", "grep", "glob",
              "find", "show", "open", "get", "fetch", "head", "tail", "stat")

# …and the ones that spell it in no word at all. The list above is matched as
# SUBSTRINGS, which covers `read_file`, `file_search`, `grep_search` and every
# other compound — and misses a name that is an abbreviation. Copilot CLI calls
# ripgrep `rg`, and `rg` contains none of the words above, so the search that
# reads a file was judged a write to it.
#
# Measured live, one release after reads were let through: `view` of
# `.daw/orchestrator.md` passed and `rg` over the same file came back "DAW
# blocked this write". The agent recovered through `bash grep`, which is the
# part worth reading twice — the refusal did not stop the read, it moved it to
# the one door PreToolUse cannot see through.
#
# Matched WHOLE, not as a substring: two letters inside somebody's `purge` or
# `merge_files` would turn a write into a read, which is the failure this list
# must never have.
READ_TOOLS = ("rg",)

# The only phase constants in code (everything else comes from the graph):
IDLE = "IDLE"
# Where the path of the file being written hides, across every tool's envelope.
PATH_KEYS = ("file_path", "notebook_path", "path", "filePath", "file", "absolute_path")
CLASSIFY = "CLASSIFY"

_ISO8601 = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$"
)


class Block(Exception):
    """FSM violation → exit 2 with this message."""


def _idle_template():
    return {"tier": None, "phase": IDLE, "autonomy": None, "gates": {}, "history": [],
            "config": None}


def _load_disk_state(path):
    """Previous state from disk. Missing or unreadable → IDLE template."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        state = json.loads(text)
    except (OSError, ValueError):
        return "", _idle_template()
    if not isinstance(state, dict):
        return "", _idle_template()
    return text, state


def _reconstruct_new_text(tool_name, tool_input, old_text):
    """The full state text the tool is trying to write.

    Write → content. Edit → apply old_string→new_string over old_text.
    Any other tool (NotebookEdit, etc.) against the state → fail closed.
    """
    if tool_name == "Write":
        content = tool_input.get("content")
        if not isinstance(content, str):
            raise Block(
                "Write to the state with no reconstructable content — this tool's envelope does "
                "not carry the final file. Do not fall back to the shell: run "
                "`.daw/scripts/transition.py --to <phase> --action \"…\" --write`, which "
                "validates and writes the state atomically itself."
            )
        return content
    # Every refusal in this branch names the sanctioned path. The bare finding
    # ("Edit to the state with no old_string/new_string") was measured sending a
    # live model on a six-call hunt through this file's own source for a way
    # around the hook — it read the denial as "wrong arguments", fixed the
    # arguments, and only found `transition.py --write` by accident. A refusal
    # that does not name the door it is pointing at is a puzzle, and the least
    # obedient models solve puzzles by looking for the wall's weakest brick.
    _HELPER = (" The state is not edited by hand: run `.daw/scripts/transition.py --to <phase> "
               "--action \"…\" --write` (or `--claim <gate>` / `--block N/M`), which validates "
               "and writes it atomically itself.")
    if tool_name == "Edit":
        old_s = tool_input.get("old_string")
        new_s = tool_input.get("new_string")
        if old_s is None or new_s is None:
            raise Block("Edit to the state with no old_string/new_string." + _HELPER)
        n = old_text.count(old_s)
        if n == 0:
            raise Block("Edit to the state: old_string not found (cannot reconstruct)." + _HELPER)
        if n > 1 and not bool(tool_input.get("replace_all", False)):
            raise Block("Edit to the state: ambiguous old_string (multiple matches) without "
                        "replace_all." + _HELPER)
        if bool(tool_input.get("replace_all", False)):
            return old_text.replace(old_s, new_s)
        return old_text.replace(old_s, new_s, 1)
    raise Block(f"tool {tool_name!r} is not supported for the state file." + _HELPER)


def _parse_new_state(new_text):
    try:
        state = json.loads(new_text)
    except ValueError as exc:
        raise Block(f"the new state does not parse as JSON: {exc}")
    if not isinstance(state, dict):
        raise Block("the new state is not a JSON object")
    return state


def _check_append_only(old_state, new_state):
    old_h = old_state.get("history", []) or []
    new_h = new_state.get("history", []) or []
    if not isinstance(old_h, list) or not isinstance(new_h, list):
        raise Block("history must be a list")
    if len(new_h) < len(old_h):
        raise Block(
            "history is not append-only: it was truncated (previous entries "
            f"cannot be deleted; old={len(old_h)} entries, new={len(new_h)})"
        )
    if new_h[: len(old_h)] != old_h:
        raise Block(
            f"history is not append-only: the prefix of the first {len(old_h)} "
            "entries does not match the previous state. Did you prepend, or "
            "reorder/mutate an entry? New entries ALWAYS go at the END, leaving "
            "the previous ones untouched."
        )
    return old_h, new_h


def _effective_edges(graph, tier):
    """The edges that apply to `tier`: the common ones, plus its own, plus any
    it inherits through `extends`.

    `extends` exists so two tiers with the same pipeline shape are declared
    once. Without it, FIX and FEATURE were seven identical edges copy-pasted,
    and editing one while forgetting the other made them diverge silently.
    A tier's own edges override whatever it inherits.
    """
    tiers = graph.get("tiers", {})
    chain, seen, cur = [], set(), tier
    while cur is not None and cur in tiers and cur not in seen:
        seen.add(cur)
        chain.append(cur)
        cur = tiers[cur].get("extends")
    if cur is not None and cur not in tiers and cur is not tier:
        raise Block(f"the graph's tier {chain[-1]!r} extends {cur!r}, which does not exist")

    # `extends` is not an edge, and neither is a comment. The graph carries prose
    # at the top level (`_note`, `_resume_note`, `_backward_note`) and a tier is
    # the obvious place to write the next one — at which point `_note` became an
    # edge named `_note` whose "gates" are a string, and the first function to
    # ask a tier what it owes died on it. A key that starts with `_` is for the
    # reader.
    edges = {k: v for k, v in graph.get("common", {}).items() if not k.startswith("_")}
    for name in reversed(chain):          # ancestors first, so the tier wins
        edges.update({k: v for k, v in tiers[name].items()
                      if k != "extends" and not k.startswith("_")})
    return edges


def _is_resume(entry):
    """Does this entry declare itself as resuming a paused ticket?

    Pause is advertised as a first-class exit — walk away from any phase, owing
    nothing. It was a one-way door: the graph's only edge out of IDLE is
    IDLE->CLASSIFY, so the ticket was written to .daw-paused/ and then
    unreachable through any sanctioned path. Same anchored match as the
    walkaway markers, for the same reason.
    """
    action = entry.get("action")
    if not isinstance(action, str):
        return False
    return action.strip().lower().split(":", 1)[0].strip() == "resume"


def _paused_at(history, upto, ticket=None):
    """The phase the last UNRESUMED pause left, or None if there is none."""
    pause = _paused_entry(history, upto, ticket)
    return pause.get("from") if pause else None


def _paused_entry(history, upto, ticket=None):
    """The last UNRESUMED pause, the entry itself, or None if there is none.

    It used to read `history[-1]` alone — the entry immediately before the
    resume — which assumed the pause was the last thing that ever happened. That
    is the one thing a pause is for NOT being: you set a ticket aside precisely
    because you are going to work on something else. Pause A, run B end to end,
    come back for A, and the entry before the resume is B's closeout, so the
    resume was refused as having no paused ticket — the feature failed at exactly
    the workflow it was built for.

    So: search backwards, skipping the tickets that came and went in between, and
    pair each resume already in the history with the pause it consumed. A pause
    that was resumed once cannot be resumed again — otherwise `resume` re-enters
    a phase whose ticket is long closed, carrying whatever gates it likes.
    """
    prior = [e for e in history[:upto] if isinstance(e, dict)]
    if ticket:
        # Only this ticket's own pauses. Without it, resuming A could be paired
        # with B's pause and land in B's phase, carrying whatever gates the write
        # cares to declare.
        #
        # The fallback is for histories written before entries carried a ticket,
        # and it is conditioned on the history actually being one of those — not
        # on "I found none of mine". Falling back whenever the filter came up
        # empty meant a run whose entries all name someone else took the
        # unfiltered path, which is precisely the case it must not take.
        if any(e.get("ticket") for e in prior):
            prior = [e for e in prior if e.get("ticket") == ticket]
    pending_resumes = 0
    for entry in reversed(prior):
        if _is_resume(entry):
            pending_resumes += 1
            continue
        if entry.get("to") != IDLE or not _is_pause(entry):
            continue
        if pending_resumes:
            pending_resumes -= 1           # this pause was already picked back up
            continue
        return entry
    return None


def _resume_allowed(entry, history, upto):
    """Is this a real resume, or the word `resume` used as a skeleton key?

    Listing the destination in `resume_edges` is necessary and nowhere near
    sufficient. Without proof that a pause happened, and from this very phase,
    `resume:` was an edge from IDLE to any phase at all, carrying whatever gates
    the same write cared to declare — the entire pipeline in one write, which is
    the exact hole every other check here exists to close.
    """
    dst = entry.get("to")
    paused_at = _paused_at(history, upto, entry.get("ticket"))
    if paused_at is None:
        raise Block(
            "this history has no paused ticket to resume: the entry before it does not declare "
            'a pause (action "pause: <reason>") ending at IDLE. `resume` returns to work that '
            "was set aside; it does not start work in the middle."
        )
    if paused_at != dst:
        raise Block(
            f"the ticket was paused at {paused_at}, so it resumes at {paused_at} — not at {dst}. "
            "Resuming is picking the work back up where it was left, not choosing a phase."
        )
    return True


def _is_split_open(entry):
    """Does this entry declare itself as opening a sub-ticket of a split?"""
    action = entry.get("action")
    if not isinstance(action, str):
        return False
    return action.strip().lower().split(":", 1)[0].strip() == "split"


def _split_parent(ticket):
    """`FEAT-001a` → `FEAT-001`, or None when the name derives from no parent."""
    if (isinstance(ticket, str) and len(ticket) > 1
            and ticket[-1].isalpha() and ticket[-1].islower()):
        return ticket[:-1]
    return None


def _split_pause_of(history, upto, parent):
    """The parent's newest entry, IF it is the split's own pause; else None.

    Deliberately not consumed by being used: every child of one split rests on
    the same pause, and closing child `a` — a whole run of its own, ending at
    IDLE under the child's ticket — does not spend the parent's proof. What DOES
    end the claim is the parent doing anything newer: its newest entry must BE
    the split-pause, or the split is not the parent's standing last word.
    """
    for entry in reversed(list(history)[:upto]):
        if not isinstance(entry, dict) or entry.get("ticket") != parent:
            continue
        if (entry.get("to") == IDLE and _is_pause(entry)
                and "split" in (entry.get("action") or "").lower()):
            return entry
        return None
    return None


def _split_open_allowed(entry, history, upto):
    """Is this a real split-child opening, or `split:` used as a skeleton key?

    Same bargain as `_resume_allowed`: this edge skips the graph, so every part
    of it has to be proven by the record. CLASSIFY exists to produce tier,
    ticket and autonomy — and for a split child all three already exist: the
    parent's run produced them and the user approved the split that named this
    child. Sending the child through CLASSIFY re-decided nothing and cost the
    user a turn that decided nothing — the rubber stamp the method itself
    argues against. So the child opens directly in the phase its parent paused
    from, and the proof is the pause: the child's name derives from the
    parent's, the parent's newest entry is the split's own pause, the
    destination is the phase that pause left, and the tier is the pause's.
    """
    child = entry.get("ticket")
    parent = _split_parent(child)
    if not parent:
        raise Block(
            f"`split:` opens a sub-ticket of a split, and {child!r} names no parent: a "
            "sub-ticket is its parent's ID plus one lowercase letter (FEAT-001a). Anything "
            "else is not a split child and starts at CLASSIFY like every ticket."
        )
    pause = _split_pause_of(history, upto, parent)
    if pause is None:
        raise Block(
            f"this history has no standing split-pause for {parent}: `split:` rests on the "
            'parent\'s own `pause: split into …` entry being its newest word, and it is not. '
            "A split that did not happen cannot be opened into; classify the work instead."
        )
    dst = entry.get("to")
    if pause.get("from") != dst:
        raise Block(
            f"the split paused {parent} at {pause.get('from')}, so its children open there — "
            f"not at {dst}. The phase is part of the proof, exactly as it is for a resume."
        )
    if pause.get("tier") and entry.get("tier") != pause.get("tier"):
        raise Block(
            f"the split was taken under tier {pause.get('tier')} and this entry says "
            f"{entry.get('tier')!r}. A split does not reclassify the work: the child rides "
            "the parent's tier or it is not its child."
        )
    return True


def _is_walkaway(entry):
    """Does this entry declare itself as leaving the ticket, rather than closing it?

    Two ways out of a ticket, and they owe different things. A **closeout** ships
    the work and owes its gates — a commit, a PR. **Walking away** owes nothing,
    because the whole point is that this work is not going to ship: an abandon
    (the classification was wrong, the idea did not survive contact) or a pause
    (set it aside, come back later).

    It has to be DECLARED, and the match is anchored: bare `startswith` let
    "abandonware cleanup" read as an abandon. The word is the marker, followed by
    nothing or by a colon and the reason.
    """
    action = entry.get("action")
    if not isinstance(action, str):
        return False
    first = action.strip().lower().split(":", 1)[0].strip()
    return first in ("abandon", "abandoned", "pause", "paused")


def _is_pause(entry):
    """A pause specifically, as opposed to an abandon. The two are the same edge
    and mean opposite things: one comes back, the other never does."""
    action = entry.get("action")
    if not isinstance(action, str):
        return False
    return action.strip().lower().split(":", 1)[0].strip() in ("pause", "paused")


def _walkaway_blocked(graph, phase):
    """Phases you are not allowed to walk away from. There is exactly one so far
    — CLOSEOUT, where nothing is left to decide, only steps to finish — and it
    lives in the graph rather than in this file so a project can say otherwise."""
    return phase in set(graph.get("no_walkaway", []))


# Phases this method has had, and what they are called now. A state written by an
# older DAW is not a forgery, and telling its owner they "probably wrote it with
# Bash/jq/sed" is both wrong and accusatory — it sends them to fix a state they
# never touched, with the one explanation that cannot be true.
RENAMED_PHASES = {"RELEASE": "CLOSEOUT"}


def _renamed_phase_in(state):
    """The old phase name this state still carries, or None."""
    names = {state.get("phase")}
    for entry in (state.get("history") or []):
        if isinstance(entry, dict):
            names.add(entry.get("from"))
            names.add(entry.get("to"))
    for old, new in RENAMED_PHASES.items():
        if old in names:
            return old, new
    return None


def _check_entry_shape(entry):
    if not isinstance(entry, dict) or "from" not in entry or "to" not in entry:
        raise Block("history entry with no from/to")
    ts = entry.get("timestamp", "")
    if not isinstance(ts, str) or not _ISO8601.match(ts):
        raise Block(f"non-ISO-8601 timestamp in history: {ts!r}")
    # `by` is the session's self-declared git identity: recorded, never read by
    # a rule. Optional (entries written before it existed have none), but when
    # present it is a name, not a structure something could hide in.
    if "by" in entry and not isinstance(entry["by"], str):
        raise Block(f"`by` in a history entry is not a string: {entry['by']!r}")


def _check_idle_invariant(new_state):
    """An idle state carries no ticket. This is a property of the STATE.

    It used to be checked only on the edge that landed on IDLE, so the very next
    write — one that appends no history entry and therefore returned early —
    could re-plant a tier and a full set of gates onto the idle state. The
    following ticket then walked the whole pipeline having earned none of them.
    An invariant about what IDLE means has to hold every time IDLE is written,
    not only on the way in.
    """
    if new_state.get("phase", IDLE) != IDLE:
        return
    if new_state.get("tier") is not None:
        raise Block(
            f"at IDLE `tier` must be null (it is {new_state.get('tier')!r}). Reaching IDLE ends "
            "the ticket; otherwise the next one inherits this one's tier."
        )
    gates = new_state.get("gates") or {}
    if isinstance(gates, dict) and gates:
        raise Block(
            "at IDLE `gates` must be empty (it still has: "
            f"{', '.join(sorted(gates))}). Reaching IDLE ends the ticket; otherwise the next "
            "one starts with gates it never earned."
        )
    if new_state.get("autonomy") is not None:
        raise Block(
            f"at IDLE `autonomy` must be null (it is {new_state.get('autonomy')!r}). It is chosen "
            "when a request is classified and it ends with the ticket — otherwise the next one "
            "inherits a decision to stop asking that nobody made for it."
        )
    if new_state.get("what") is not None:
        raise Block(
            f"at IDLE `what` must be null (it is {new_state.get('what')!r}). It is the method "
            "version a ticket was classified under, and it ends with the ticket: the next one "
            "records its own when it leaves CLASSIFY."
        )
    if new_state.get("specs") is not None:
        raise Block(
            f"at IDLE `specs` must be null (it is {new_state.get('specs')!r}). It says who keeps "
            "openspec/specs/ true for a ticket, and it ends with the ticket: the next one records "
            "its own when it leaves CLASSIFY."
        )
    if new_state.get("graph") is not None:
        raise Block(
            f"at IDLE `graph` must be null (it is {new_state.get('graph')!r}). It is the version of "
            "the transition graph a ticket walks, and it ends with the ticket: the next one records "
            "its own when it leaves CLASSIFY."
        )
    if new_state.get("steps") is not None:
        raise Block(
            f"at IDLE `steps` must be null (it is {new_state.get('steps')!r}). It is the files and "
            "the steps a ticket left CLASSIFY with, and it ends with the ticket: the next one "
            "records its own."
        )
    if new_state.get("config") is not None:
        raise Block(
            "at IDLE `config` must be null. It names the config a ticket recorded when it left "
            "CLASSIFY, and it ends with the ticket — otherwise the next one runs under a config "
            "it never recorded."
        )


# The six gates whose evidence is a receipt naming an artifact, and the artifact's
# path is derived from the ticket. `commit` and `pr` ask git and the forge instead,
# so they do not need one.
RECEIPT_GATES = ("define", "spec", "threat", "tests", "sast", "verify")


def _check_ticket_shape(new_state):
    """`ticket` is a string, or null at IDLE. It was the only header field with
    no shape check while `tier`, `autonomy`, `gates` and `history` all have one —
    so a ticket of the wrong STRING was refused and a ticket of the wrong TYPE
    was accepted, after which every isinstance guard downstream carried weight it
    was not written to carry."""
    ticket = new_state.get("ticket")
    if ticket is None:
        return
    if not isinstance(ticket, str) or not ticket.strip():
        raise Block(
            f"`ticket` must be a non-empty string or null, got {ticket!r}. Everything the run "
            "records is attributed through it, and a receipt resolves its document by it."
        )


def _check_gates_have_a_ticket(new_state):
    """A claimed receipt gate has to name the ticket it was earned for.

    Every receipt gate resolves its artifact through the ticket —
    `docs/daw/prd/prd-<ticket>.md` and its siblings. With `ticket` null there is
    no path to resolve, so each of those checks found no artifact and read that
    as "no claim to check": clearing the ticket opened all six at once, and it
    was one `jq` away. The absent-artifact hatch is for a state that claims
    nothing; a state that claims six gates is exactly what it is not for.
    """
    ticket = new_state.get("ticket")
    if ticket:
        return
    gates = new_state.get("gates") or {}
    if not isinstance(gates, dict):
        return
    claimed = sorted(g for g in RECEIPT_GATES if gates.get(g) is True)
    if claimed:
        raise Block(
            "`ticket` is null but these gates are claimed: %s. A gate is earned for a ticket — "
            "its receipt names that ticket's document. Restore the ticket, or drop the gates and "
            "earn them again under the one this run is actually about." % ", ".join(claimed)
        )


# The values a state may store: the two modes, and the names a ticket opened
# before #161 still carries until it closes. daw_state translates them.
AUTONOMY_VALUES = daw_state.MODES + tuple(daw_state.LEGACY_MODES)


def _check_autonomy(old_state, new_state, appended):
    """`autonomy` is chosen in CLASSIFY, with the user watching, and holds.

    This is the field that decides whether a person is asked before each arrow,
    so it is the one field a model has an incentive to set for itself — and it
    shipped with none of the protection `tier` has. Measured on the version that
    introduced it: a write flipping step-by-step to autopilot mid-run was accepted,
    `"banana"` was accepted, and autopilot survived the reset to IDLE into the
    next ticket. A gate the model can open by writing a word is not a gate, and
    "nobody has to approve this any more" is the last word it should be able to
    write about itself.

    Absent or null reads as `step-by-step`: a state written before the field
    existed did not opt into anything, and refusing it would break every
    repository that upgrades. The names before #161 stay valid (a ticket keeps
    the value it has until it closes), and the comparison below is of the
    stored strings, so rewriting an old name into the new one mid-ticket is a
    change like any other.
    """
    raw_new = new_state.get("autonomy")
    if raw_new is not None and daw_state.autonomy_mode(raw_new) is None:
        raise Block(
            f"`autonomy` must be null, {daw_state.modes_named()}, got {raw_new!r}. An "
            "unrecognised value is read as 'not step-by-step' by anything that tests for the "
            "string, which is the failure mode of every unvalidated enum."
        )
    old_auto = old_state.get("autonomy")
    if old_auto == raw_new:
        return
    # ENTERING classify counts too, and that is the one this check first got
    # wrong: the mode is chosen while the request is being classified, and the
    # write that materialises the classification is IDLE→CLASSIFY — where the
    # old phase is still IDLE and the appended edge comes `from` IDLE. Refusing
    # it made the field unsettable by the only path that sets it. Found by
    # driving the helper end to end, not by the three adversarial cases, which
    # all passed.
    in_classify = old_state.get("phase") == CLASSIFY
    entering_classify = new_state.get("phase") == CLASSIFY
    # ANY appended edge touching CLASSIFY, not just the first one. On the pre
    # path a write carries a single edge, so first-or-any is the same question —
    # but post mode replays the whole run as one batch against a synthetic IDLE
    # prior, and there `appended[0]` is IDLE→CLASSIFY while the change being
    # judged happened on it. Every real ticket that chose a mode and walked past
    # DEFINE was refused by the post hook from then on: the field the feature
    # exists for made the pipeline unusable, and no check drove it end to end.
    touches_classify = any(e.get("from") == CLASSIFY or e.get("to") == CLASSIFY
                           for e in appended if isinstance(e, dict))
    reaching_idle = new_state.get("phase", IDLE) == IDLE
    # Resuming is the one other moment the mode is chosen, and it has to be, or
    # the setting is simply lost across a pause: reaching IDLE clears it, and the
    # only way back would be abandoning the ticket and classifying it again.
    #
    # Narrow because a resume cannot be manufactured. `_resume_allowed` demands a
    # real, unresumed pause of THIS ticket, from the exact phase being re-entered
    # — so getting here means a ticket was genuinely set aside and picked back
    # up, which is a user-visible act with two history entries behind it. The
    # value chosen is stamped on the resume edge, so the record says a mode was
    # decided there rather than inherited.
    #
    # What this cannot see is whether the user was actually asked. That stop is
    # the method's (`daw/orchestrator.md`, Pause Protocol), like the loop ceiling
    # — a hook can prove a pause happened; it cannot prove a question was put.
    # From IDLE, which is the only place a resume comes from. Matching the word
    # alone was a skeleton key the first time it was written: `_resume_allowed`
    # only runs on the edges out of IDLE, so an ordinary PLAN→CODE labelled
    # "resume: …" was never checked as a resume at all and granted the mode for
    # free. Caught by the check written alongside this, before it shipped.
    resuming = any(_is_resume(e) and e.get("from") == IDLE
                   for e in appended if isinstance(e, dict))
    # Opening a split child is that child's CLASSIFY-moment: the edge replaces
    # the CLASSIFY the child never passes through, so the mode is chosen here or
    # it cannot be chosen at all. Narrow for the resume's reason: `from` must be
    # IDLE, because `_split_open_allowed` only ever judges the edges out of
    # IDLE, and the word alone on any other edge is the same skeleton key.
    split_opening = any(_is_split_open(e) and e.get("from") == IDLE
                        for e in appended if isinstance(e, dict))
    if (in_classify or entering_classify or touches_classify or reaching_idle
            or resuming or split_opening):
        return
    raise Block(
        f"`autonomy` changed {old_auto!r}→{raw_new!r} outside CLASSIFY. How much of this run "
        "waits for a human is decided when the request is classified, with the user looking at "
        "the box, and again when a paused ticket is resumed — and nowhere else. To change it "
        'now, walk away from this ticket (action "abandon: …") and reclassify.'
    )


WHAT_VALUES = ("openspec",)


SPECS_VALUES = ("daw",)
# The tiers that leave CLASSIFY with it: what they do reaches the product. A
# type leaves with it when the tier whose rules judge it does (`specs_owed`).
SPECS_TIERS = ("FEATURE", "FIX", "QUICK-FIX")


def rules_tier(tier):
    """The tier whose rules judge `tier`: `daw_receipt.rules_tier`, the one answer."""
    return _daw_module("daw_receipt").rules_tier(tier)


def specs_owed(tier):
    """Does a ticket of `tier` leave CLASSIFY with `specs: "daw"`?"""
    return rules_tier(tier) in SPECS_TIERS


# The versions of the transition graph a state may name (#259). None, or no key
# at all, is version 1: every ticket opened with a tier.
GRAPH_VALUES = ("2",)


def graph_of_type(tier):
    """The version a ticket of `tier` walks: "2" for the types, None for a tier."""
    return "2" if tier in _daw_module("daw_receipt").RULES_TIER else None


def _pause_behind(history, upto, entry):
    """The pause a resume or a split child rests on, or {}: a resume answers
    this ticket's last unresumed pause; a split child, its parent's split-pause."""
    if _is_resume(entry):
        pause = _paused_entry(history, upto, entry.get("ticket"))
    elif _is_split_open(entry):
        parent = _split_parent(entry.get("ticket"))
        pause = _split_pause_of(history, upto, parent) if parent else None
    else:
        pause = None
    return pause if isinstance(pause, dict) else {}


def reentry_what(history, upto, entry):
    """The `what` a resume or a split child re-enters with: the one stamped on
    the pause it rests on (null when that run was a legacy ticket's).

    The helper restores it from here, and the hook demands exactly this value,
    so neither can pick another path on the way back in."""
    what = _pause_behind(history, upto, entry).get("what")
    return what if what in WHAT_VALUES else None


def reentry_specs(history, upto, entry):
    """The `specs` a resume or a split child re-enters with, as `reentry_what`:
    null when the run it rests on was classified before #207."""
    specs = _pause_behind(history, upto, entry).get("specs")
    return specs if specs in SPECS_VALUES else None


def reentry_graph(history, upto, entry):
    """The `graph` a resume or a split child re-enters with, as `reentry_what`:
    the version its pause was walked under, null for version 1."""
    graph = _pause_behind(history, upto, entry).get("graph")
    return graph if graph in GRAPH_VALUES else None


def reentry_steps(history, upto, entry):
    """The `steps` a resume or a split child re-enters with, as `reentry_what`:
    the ones its pause carried, null for a ticket opened before #260."""
    steps = _pause_behind(history, upto, entry).get("steps")
    return None if steps is None or _daw_module("daw_steps").malformed(steps) else steps


def _check_what(old_state, new_state, appended, history_before):
    """`what`, the method version, is recorded on the edge out of CLASSIFY, and
    holds until IDLE.

    A ticket with `what: openspec` writes its what as an OpenSpec change; a
    state with no `what` is one classified before the field existed, which
    keeps the PRD path. So dropping or changing the field is a way to take the
    legacy path on a new ticket, and it is refused: null to `openspec` only on
    an edge out of CLASSIFY (or back from a pause, to the value the pause
    carried), and back to null only at IDLE. Absent reads as null, so every
    state written before the field existed still loads. Leaving CLASSIFY with
    no `what` at all is refused by the edge gate `what_missing`, on a real
    write, so a new ticket cannot take the legacy path by omission either.
    """
    raw_new = new_state.get("what")
    if raw_new is not None and raw_new not in WHAT_VALUES:
        raise Block(
            f"`what` must be null or \"openspec\", got {raw_new!r}. It is the method version "
            "the ticket was classified under, and the helper writes it; nothing else is a value."
        )
    edges = [e for e in appended if isinstance(e, dict)]
    leaving = [e for e in edges if e.get("from") == CLASSIFY and e.get("to") not in (IDLE, CLASSIFY)]
    old_what = old_state.get("what")
    if old_what == raw_new:
        return
    if new_state.get("phase", IDLE) == IDLE:
        return                       # the reset; `_check_idle_invariant` demands null
    if leaving and old_what is None:
        return
    history = list(history_before) + edges
    base = len(history_before)
    for idx, e in enumerate(edges):
        if e.get("from") == IDLE and (_is_resume(e) or _is_split_open(e)):
            expected = reentry_what(history, base + idx, e)
            if raw_new == expected:
                return
            raise Block(
                f"`what` is {raw_new!r} on the way back in, and the pause this rests on carried "
                f"{expected!r}. A ticket keeps the method version it was classified under."
            )
    raise Block(
        f"`what` changed {old_what!r}→{raw_new!r} outside CLASSIFY. It is the method version "
        "the ticket was classified under, recorded on the edge out of CLASSIFY, and it holds "
        "until the ticket ends. To change it, walk away from this ticket (action \"abandon: …\") "
        "and classify it again."
    )


def _check_specs(old_state, new_state, appended, history_before):
    """`specs`, who keeps `openspec/specs/` true, holds from CLASSIFY to IDLE.

    With `specs: "daw"` the edge into CLOSEOUT applies the ticket's change and
    archives it (`daw_specs`, #207); with none, a person archives it, as every
    ticket classified before did. So dropping the field is a way past the step,
    and it is guarded as `what` is: null to `daw` only on an edge out of
    CLASSIFY (or back from a pause, to the value the pause carried), and back
    to null only at IDLE. Leaving CLASSIFY without it is `specs_missing`'s.
    """
    raw_new, old_specs = new_state.get("specs"), old_state.get("specs")
    if raw_new is not None and raw_new not in SPECS_VALUES:
        raise Block(
            f"`specs` must be null or \"daw\", got {raw_new!r}. It says who keeps openspec/specs/ "
            "true for the ticket, and the helper writes it; nothing else is a value."
        )
    if new_state.get("phase", IDLE) == IDLE:
        return                       # at IDLE `_check_idle_invariant` demands null
    edges = [e for e in appended if isinstance(e, dict)]
    # The way back in first: both sides are null there when the value was
    # dropped, and nothing below would see it.
    history = list(history_before) + edges
    for idx, e in enumerate(edges):
        if e.get("from") == IDLE and (_is_resume(e) or _is_split_open(e)):
            expected = reentry_specs(history, len(history_before) + idx, e)
            if raw_new == expected:
                return
            raise Block(
                f"`specs` is {raw_new!r} on the way back in, and the pause this rests on carried "
                f"{expected!r}. A ticket keeps the value it was classified with."
            )
    if old_specs == raw_new:
        return
    if old_specs is None and any(e.get("from") == CLASSIFY and e.get("to") not in (IDLE, CLASSIFY)
                                 for e in edges):
        return
    raise Block(
        f"`specs` changed {old_specs!r}→{raw_new!r} outside CLASSIFY. It is recorded on the edge "
        "out of CLASSIFY and holds until the ticket ends: with \"daw\", the edge into CLOSEOUT "
        "applies the ticket's change to openspec/specs/ and archives it."
    )


def _check_graph(old_state, new_state, appended, history_before):
    """`graph`, the version of the transition graph, holds from CLASSIFY to IDLE.

    It decides which edges exist and what each one asks for, so changing it
    mid-ticket is walking another path. It is guarded as `specs` is: null to
    "2" only on an edge out of CLASSIFY (or back from a pause, to the value the
    pause carried), and back to null only at IDLE. Past CLASSIFY it also agrees
    with `tier`: a type has "2" and an old tier has none, so neither can be
    read under the other's graph. Absent reads as null, which is version 1:
    every state written before the field existed loads as it did.
    """
    raw_new, old_graph = new_state.get("graph"), old_state.get("graph")
    if raw_new is not None and raw_new not in GRAPH_VALUES:
        raise Block(
            f"`graph` must be null or \"2\", got {raw_new!r}. It is the version of the transition "
            "graph the ticket walks, and the helper writes it; nothing else is a value."
        )
    if new_state.get("phase", IDLE) == IDLE:
        return                       # at IDLE `_check_idle_invariant` demands null
    edges = [e for e in appended if isinstance(e, dict)]
    history = list(history_before) + edges
    back_in = False
    for idx, e in enumerate(edges):
        if e.get("from") == IDLE and (_is_resume(e) or _is_split_open(e)):
            expected = reentry_graph(history, len(history_before) + idx, e)
            if raw_new != expected:
                raise Block(
                    f"`graph` is {raw_new!r} on the way back in, and the pause this rests on "
                    f"carried {expected!r}. A ticket keeps the version of the graph it was opened "
                    "under."
                )
            back_in = True
    leaving = any(e.get("from") == CLASSIFY and e.get("to") not in (IDLE, CLASSIFY) for e in edges)
    if old_graph != raw_new and not back_in and not (old_graph is None and leaving):
        raise Block(
            f"`graph` changed {old_graph!r}→{raw_new!r} outside CLASSIFY. It is the version of the "
            "transition graph the ticket was opened under, recorded on the edge out of CLASSIFY, "
            "and it holds until the ticket ends."
        )
    tier = new_state.get("tier")
    if new_state.get("phase") == CLASSIFY or not isinstance(tier, str):
        return
    if raw_new != graph_of_type(tier):
        raise Block(
            f"`graph` is {raw_new!r} and the tier is {tier!r}, which walks version "
            f"{graph_of_type(tier) or '1 (null)'} of the transition graph. Take the edge out of "
            "CLASSIFY with `transition.py`, which writes the two together."
        )


def _check_steps(old_state, new_state, appended, history_before):
    """`steps`, the files and the steps the box named, holds from CLASSIFY to IDLE
    (#260).

    What the ticket owes is computed from it, so taking a file out mid-ticket is
    a way past a gate. It is guarded as `graph` is, and it belongs to version 2
    alone; and the entries of the run carry it too, so the header is the one its
    run was walked with. Null or absent is a type opened before the field
    existed, which owes every step.
    """
    raw_new, old_steps = new_state.get("steps"), old_state.get("steps")
    if raw_new is not None:
        wrong = _daw_module("daw_steps").malformed(raw_new)
        if wrong:
            raise Block(f"{wrong}, got {raw_new!r}. `transition.py` writes it from `--file` and "
                        "`--owe`.")
    edges = [e for e in appended if isinstance(e, dict)]
    history = list(history_before) + edges
    phase = new_state.get("phase", IDLE)
    if phase != IDLE:
        if raw_new is not None and new_state.get("graph") is None:
            raise Block("`steps` belongs to a ticket opened with a type: one of version 1 of the "
                        "transition graph owes the gates of its tier's path.")
        back_in = False
        for idx, e in enumerate(edges):
            if e.get("from") == IDLE and (_is_resume(e) or _is_split_open(e)):
                expected = reentry_steps(history, len(history_before) + idx, e)
                if raw_new != expected:
                    raise Block(
                        f"`steps` is {raw_new!r} on the way back in, and the pause this rests on "
                        f"carried {expected!r}. A ticket keeps the files and the steps it was "
                        "opened with."
                    )
                back_in = True
        leaving = any(e.get("from") == CLASSIFY and e.get("to") not in (IDLE, CLASSIFY)
                      for e in edges)
        if old_steps != raw_new and not back_in and not (old_steps is None and leaving):
            raise Block(
                f"`steps` changed {old_steps!r}→{raw_new!r} outside CLASSIFY. It is the files and "
                "the steps the ticket was opened with, recorded on the edge out of CLASSIFY, and "
                "it holds until the ticket ends. The cause and the Spec name what came up since."
            )
    stamps = [e.get("steps") for e in history[_last_idle_reset_index(history):]
              if isinstance(e, dict) and e.get("to") != CLASSIFY
              and (e.get("from"), e.get("to")) != (CLASSIFY, IDLE)]
    carried = raw_new if phase != IDLE else stamps[0] if stamps else None
    for stamp in stamps:
        if stamp != carried:
            raise Block(
                f"`steps` is {carried!r}, and an entry of this run carries {stamp!r}. Each entry is "
                "stamped with the files and the steps the ticket was opened with, and they never "
                "change."
            )


# FREE is the only tier the user has to ASK for, and the rule saying so was
# prose. Measured live, on 0.32.2: asked to create a file at IDLE, the model read
# `classify.instructions.md` — the file that says *never propose it, never offer
# it as a way out of a refusal you just gave* — and then offered exactly that,
# with "(Recomendado)" next to it. The refusal text had already been cleaned of
# the recipe; the model learned FREE from the rule that forbids proposing it.
#
# A rule the model reads and steps over is a rule the pipeline does not have. So
# the arrow into FREE now costs something only the user can supply: their own
# words, quoted, in the action. It cannot tell a faithful quote from a fabricated
# one — nothing here can — but it turns a slip into a sentence somebody had to
# write down, and it puts what was said on the record where a person can read it
# back. Every other tier stays free of this: FREE is the one that buys the
# absence of every other guarantee.
# The action is stripped before it is matched, so this pattern needs no
# leading `\s*` — the shape one file over bans for hanging on long input.
_FREE_ACTION = re.compile(r"""free\s*:\s*.*["“'«][^"”'»]{4,}["”'»]""", re.IGNORECASE | re.DOTALL)


def _check_the_ticket_has_a_name(new_state, appended, replaying=False):
    """Leaving CLASSIFY, the ticket carries a title. Measured live: it did not.

    The rules say `title` and `tracker` are filled in the SAME write as the
    classifying edge — and that write was a hand-composed `Write`, so when the
    helper grew `--write` and became the way the state actually lands, the two
    fields had no way in. A FEATURE reached DEFINE with `"title": null`, and from
    there every status line, every report header and the PR title were the model
    re-inventing the name from context, turn after turn, while the state — the
    thing that survives the session — named nothing.

    Only on the edge out of CLASSIFY, which is the one moment the name is
    decided. A resume cannot restore what no history entry carries, and refusing
    there would strand a paused ticket.
    """
    # NOT on a replay. Post mode re-walks the whole run as one batch, so without
    # this the requirement reaches backwards: every ticket already open with
    # `"title": null` — which is every ticket opened before this release, the
    # defect being fixed — would be refused on every tool call from here on,
    # with nothing the user could do about it short of hand-editing the state.
    # A new rule governs the next edge, never the ones already taken. Post mode
    # is the only caller that passes no cap, and the hook path always passes 1,
    # so this cannot be reached for by a write.
    if replaying:
        return
    classifying = [e for e in appended if e.get("from") == CLASSIFY and e.get("to") != IDLE]
    if not classifying or not new_state.get("ticket"):
        return
    title = new_state.get("title")
    if not (isinstance(title, str) and title.strip()):
        raise Block(
            "this edge leaves CLASSIFY with a ticket and no `title`. The name is decided here "
            "and nowhere else: pass `--title \"<one line>\"` on the same run that sets "
            "`--ticket`, or put both in the same Write. A state that names no work makes every "
            "line the user reads afterwards a reconstruction from context."
        )


def _check_free_is_the_users_word(old_state, new_state, appended, replaying=False):
    # Same reason as the check above: a run that entered FREE before this
    # release recorded no quote, and re-judging it on replay would strand it.
    if replaying:
        return
    entering = [e for e in appended if e.get("to") == "FREE"]
    turning_free = (new_state.get("tier") == "FREE" and old_state.get("tier") != "FREE")
    if not entering and not turning_free:
        return
    actions = [e.get("action") or "" for e in (entering or appended)]
    if not actions:
        raise Block(
            "this write turns the tier to FREE and appends no history entry, so nothing says "
            "who asked for it. FREE is the one tier the user has to ask for: the arrow that "
            "enters it carries their words."
        )
    # `match` on the stripped action, not `search`: the declaration is what the
    # action OPENS with. Searching anywhere in it would let `free: "…"` ride along
    # inside a sentence about something else entirely.
    if not any(_FREE_ACTION.match(a.strip()) for a in actions):
        raise Block(
            'FREE needs the user\'s own words on the record. Write the action as '
            '`free: "<what they said>"` — quoting the sentence in which they asked to work '
            "without the pipeline. This tier buys the absence of every guarantee DAW makes, "
            "and it is not yours to choose: never propose it, and never offer it as a way out "
            "of a refusal you just gave. If they have not asked for it, the answer is to "
            "classify the work — the tier decides what it owes, not whether there is a record."
        )


def _check_tier(old_state, new_state, appended):
    """The tier is chosen in CLASSIFY and holds for the whole ticket.

    Two holes lived here, and both were about WHEN this ran rather than what it
    checked. It ran after the early return for writes that append no history
    entry, so a write changing only `tier` skipped it entirely — and that is all
    it takes: flip a FEATURE to QUICK-FIX in one silent write, then walk
    DEFINE→CODE→CLOSEOUT, skipping PLAN and VERIFY and never earning `spec`,
    `threat` or `verify`. Post mode does not notice, because it replays the run
    against the FINAL tier, under which that path is perfectly legal.

    And the type check ran on the RESOLVED tier — `new or old` — so a falsy but
    non-null value (`""`, `[]`, `0`) passed by falling back to the previous
    tier, landed on disk, and made `old_tier` falsy for the next write, which
    disarmed the immutability check itself.
    """
    raw_new = new_state.get("tier")
    if raw_new is not None and not (isinstance(raw_new, str) and raw_new):
        raise Block(
            f"`tier` must be a non-empty string or null, got {raw_new!r}. A falsy tier reads "
            "as 'unchanged' everywhere it is consulted, which is indistinguishable from an "
            "attempt to disable the check."
        )
    old_tier = old_state.get("tier")
    # Being IN classify counts, not only leaving it. The check looked at the
    # first appended edge, so an in-phase correction while still in CLASSIFY was
    # refused with "the tier changed outside CLASSIFY" — while in CLASSIFY.
    in_classify = old_state.get("phase") == CLASSIFY
    leaving_classify = bool(appended) and appended[0].get("from") == CLASSIFY
    reaching_idle = new_state.get("phase", IDLE) == IDLE
    # The third hole, and it is the one the check above was written for without
    # covering: `null` reads as "unchanged" everywhere it is consulted, exactly
    # like the `""` and `0` refused a few lines up — but it arrives as the value
    # a caller is ALLOWED to send to mean "leave it alone", so it was let
    # through. Being let through, it LANDS: the next write finds no old tier and
    # `not old_tier` returns before anything is compared. FEATURE → null →
    # QUICK-FIX, two writes, both exit 0, neither saying anything, and the
    # ticket now walks a graph with no PLAN and no VERIFY. Only IDLE clears a
    # tier — `_check_idle_invariant` requires it to be null there — and CLASSIFY
    # may still change it outright, so neither of those is what this refuses.
    if old_tier and raw_new is None and not reaching_idle and not in_classify:
        raise Block(
            f"this write drops `tier` (it is {old_tier!r} on disk) while the ticket is still at "
            f"{old_state.get('phase', IDLE)}. A null tier reads as 'unchanged' everywhere it is "
            "consulted, so landing it here lets the NEXT write set any tier it likes without "
            "this check having anything to compare against. Keep the tier as it is; to change "
            'it, walk away from this ticket (action "abandon: …") and reclassify.'
        )
    # The other half of the same two-write move — planting any tier onto a state
    # that records none — is deliberately NOT refused here. A tier legitimately
    # reappears from nothing on more than one edge: entering CLASSIFY, and
    # resuming a paused ticket out of IDLE, where the tier is restored rather
    # than assigned. Refusing it by shape breaks both. What closes the exploit
    # is the check above: the tier-less state is now unreachable through a
    # write, so nothing arrives at this line by dropping one.
    new_tier = raw_new if raw_new is not None else old_tier
    if not old_tier or old_tier == new_tier:
        return
    # Only CLASSIFY assigns a tier, so the only legal change is the one that
    # leaves CLASSIFY — or a reset to IDLE, which clears it.
    if in_classify or leaving_classify or reaching_idle:
        return
    raise Block(
        f"the tier changed {old_tier!r}→{new_tier!r} outside CLASSIFY. The tier is set when the "
        "request is classified and holds for the whole ticket: to change it, walk away from this "
        'one (action "abandon: …") and reclassify. Letting it change mid-run turns the graph '
        "into a menu — every tier's shortcut becomes available to every ticket."
    )


def _config_module():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_config
    return daw_config


def _config_witness(root, name, ticket=None):
    """The digest the journal's last line for `name` recorded; None when the
    journal witnesses nothing at all (no journal, no run), "" when it has no
    line for `name`. The ticket's own journal when its record is in its
    folder (#103), the root's for a legacy ticket."""
    in_folder = daw_state.record_in_folder(root, ticket)
    journal = daw_state.ticket_journal_path(root, ticket if in_folder else None)
    if in_folder and (daw_state.config_path(root, ticket)
                      != os.path.join(daw_state.ticket_dir(root, ticket), daw_state.CONFIG)):
        # A ticket that left CLASSIFY before #103: its record is still in
        # `.daw-sessions/`, and its witness in the root journal.
        journal = daw_state.journal_path(root)
    if not os.path.exists(journal):
        state_file = (daw_state.ticket_path(root, ticket) if in_folder
                      else daw_state.state_path(root))
        try:
            with open(state_file, encoding="utf-8") as fh:
                started = bool((json.load(fh) or {}).get("history"))
        except (OSError, ValueError, AttributeError):
            return None
        if not started:
            return None
    found = ""
    for e in _read_journal_file(journal):
        if isinstance(e, dict) and e.get("record") == "receipt" and e.get("name") == name:
            found = str(e.get("digest") or "")
    return found


def _leaves_classify(entry):
    """The edge out of CLASSIFY into a ticket's work: not back to IDLE, and
    not into FREE, which carries no ticket and so no record."""
    return (isinstance(entry, dict) and entry.get("from") == CLASSIFY
            and entry.get("to") not in (IDLE, CLASSIFY, "FREE"))


def config_record_missing(root, old_state, new_state):
    """The edge out of CLASSIFY needs the config this ticket will use,
    recorded (#100): the state's `config`, which `_check_config_record` then
    verifies against `.daw-sessions/config-<ticket>.json`. An edge gate, asked
    by the hook and the helper for the one fresh edge, beside the context
    check: a repository with no family and no file records the defaults too,
    so dropping either cannot skip it."""
    old_h, new_h = (old_state.get("history") or []), (new_state.get("history") or [])
    fresh = new_h[len(old_h):]
    if len(fresh) != 1 or not _leaves_classify(fresh[0]):
        return None
    # A run with no ticket names no record, and earns no gate either
    # (`_check_gates_have_a_ticket`), so there is nothing a config would decide.
    if new_state.get("config") is not None or not new_state.get("ticket"):
        return None
    return ("leaving CLASSIFY needs the config this ticket will use, recorded: the state's "
            "`config` is null. Take this edge with `transition.py`, which reads the "
            "organization's config (the workspace's `.daw/config.yml` in a family, this "
            "repository's otherwise) and records it in `daw/tickets/<ticket>/config.json`.")


def what_missing(root, old_state, new_state):
    """The edge out of CLASSIFY records the ticket's method version (#101).

    `_check_what` refuses `what` dropped or changed once it is set, but a
    state that left CLASSIFY with no `what` at all reads as a ticket
    classified before the field existed, and keeps the legacy PRD path for
    good: nothing after that edge may add it. So the one fresh edge out of
    CLASSIFY into a ticket's work must carry `what: openspec`. An edge gate,
    asked by the hook on a real write beside the config record, so a
    hand-built state judged by `validate()` alone still loads."""
    old_h, new_h = (old_state.get("history") or []), (new_state.get("history") or [])
    fresh = new_h[len(old_h):]
    if len(fresh) != 1 or not _leaves_classify(fresh[0]):
        return None
    if new_state.get("what") == "openspec" or not new_state.get("ticket"):
        return None
    return ("leaving CLASSIFY needs the ticket's method version: the state's `what` is "
            f"{new_state.get('what')!r}, and a new ticket is classified as \"openspec\". A "
            "state with no `what` would take the legacy PRD path for good. Take this edge "
            "with `transition.py`, which writes it.")


def specs_missing(root, old_state, new_state, state_path):
    """A FEATURE, a FIX and a QUICK-FIX leave CLASSIFY with `specs: "daw"`
    (#207, #211), and so does every type (#259).

    As `what_missing`: `_check_specs` refuses it dropped or changed later, and
    a state that left CLASSIFY without it would read for good as a ticket
    classified before, whose descriptions nobody updates. A ticket in the
    legacy state file has no folder for the step's receipt, so it owes none."""
    old_h, new_h = (old_state.get("history") or []), (new_state.get("history") or [])
    fresh = new_h[len(old_h):]
    if (len(fresh) != 1 or not _leaves_classify(fresh[0])
            or not specs_owed(new_state.get("tier"))):
        return None
    if (new_state.get("specs") == "daw" or not new_state.get("ticket")
            or daw_state.kind_of(state_path)[0] == "legacy"):
        return None
    return ("leaving CLASSIFY needs the state's `specs`, which is "
            f"{new_state.get('specs')!r}: a new {new_state.get('tier')} is classified with "
            "\"daw\", so that its change is applied to openspec/specs/ and archived in its own "
            "commit, or a fix with none says why. Take this edge with `transition.py`, which "
            "writes it.")


def _check_ticket_registered(root, old_state, new_state, state_path=None):
    """The edge out of CLASSIFY needs a ticket born in the registry (#106):
    `daw/tickets/<ID>.md` on the branch `daw/tickets`, read at the local
    remote-tracking ref (a hook never reads the network; `transition.py`
    fetches it first). An edge gate, asked for the one fresh edge only, so a
    ticket already past CLASSIFY (a legacy state, a paused or resumed ticket)
    never meets it. FREE and IDLE take no ID, and a legacy state file is
    exempt. A part of a split ticket (#156, `FEAT-009a`) has its row in its
    parent's record instead. The reason, or None."""
    old_h, new_h = (old_state.get("history") or []), (new_state.get("history") or [])
    fresh = new_h[len(old_h):]
    if len(fresh) != 1 or not _leaves_classify(fresh[0]):
        return None
    if (new_state.get("tier") or old_state.get("tier")) == "FREE":
        return None
    if state_path is not None and daw_state.kind_of(state_path)[0] == "legacy":
        return None
    ticket = new_state.get("ticket")
    if not ticket:
        return None                     # no ticket names no record; earns no gate either
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_tickets
    try:
        ref = daw_tickets.tracking_ref(root)
        rec = daw_tickets.load(root, ticket, ref) if ref else None
        part = daw_tickets.part_of(root, ticket, ref) if ref and rec is None else None
    except daw_tickets.Failed as why:
        return ("leaving CLASSIFY with %s: whether it has a ticket record is not known, so it "
                "does not leave. %s" % (ticket, why))
    except daw_tickets.Invalid as bad:
        return ("leaving CLASSIFY with %s: its ticket record breaks its schema (%s). It is "
                "written by `daw new` and nothing else." % (ticket, bad))
    if part:
        return _part_refused(ticket, part, new_state)
    if rec is None:
        return ("leaving CLASSIFY with %s: %s has no ticket record on the registry branch "
                "`%s` (read at %s). A ticket's ID comes from `daw new --type <TYPE> --title "
                "\"<title>\"`, which writes its record, or is the ID of a record that exists; "
                "the model never makes one up, and a tracker's ID is not a ticket."
                % (ticket, ticket, daw_tickets.BRANCH, ref or "no registry"))
    return None


def part_tier(rec):
    """The type a part of `rec` leaves CLASSIFY with: its parent's, or the type
    that replaces a tier no new ticket is opened with (#261)."""
    return RETIRED_TIERS.get(rec["tier"], rec["tier"])


def _part_refused(ticket, found, new_state):
    """Why the part `ticket` does not leave CLASSIFY as `new_state` has it, or
    None: it is over, or its tier (`part_tier`) or its autonomy is not its
    parent's. `found` is `daw_tickets.part_of`'s answer."""
    import daw_tickets
    rec, row = found
    head = "leaving CLASSIFY with %s: " % ticket
    if row["status"] not in daw_tickets.OPEN:
        return head + ("the part `%s` of %s is `%s`, so there is no work of it to start."
                       % (row["part"], rec["id"], row["status"]))
    mode = daw_state.autonomy_mode(new_state.get("autonomy"))
    for what, its, here in (("tier", part_tier(rec), new_state.get("tier")),
                            ("autonomy", rec.get("autonomy") or mode, mode)):
        if its != here:
            of = ("that" if what != "tier" or its == rec["tier"]
                  else "which replaces the " + rec["tier"])
            return head + ("its %s is %s, %s of %s, which it is a part of, and not %s. Take this "
                           "edge with `transition.py` and no `--%s`, which takes it from there."
                           % (what, its, of, rec["id"], here, what))
    return None


def split_parent_held(root, old_state, new_state, state_path):
    """Why the edge about to land is not one a ticket split by part (#156) may
    take, or None. An edge gate, asked by the hook and by `transition.py`.

    Its pause passes, which closes nothing, and so does a claim, which moves
    nothing. The ticket is the one whose folder holds the state file, whatever
    the edge is stamped with. A legacy state file is exempt: its ticket was born
    in no registry."""
    fresh = (new_state.get("history") or [])[len(old_state.get("history") or []):]
    entry = fresh[-1] if fresh and isinstance(fresh[-1], dict) else {}
    src, dst = entry.get("from"), entry.get("to")
    if src == dst or (dst == IDLE and _is_pause(entry)):
        return None
    kind, ticket = daw_state.kind_of(state_path)
    if kind == "classify":
        ticket = new_state.get("ticket")
    return split_parent_reason(root, ticket, dst) if kind != "legacy" else None


def split_parent_reason(root, ticket, to=None):
    """Why `ticket` does not go to the phase `to`, or to work at all when none is
    named (`daw run`), because it is split by part; None for any other ticket.

    While a part is open nothing moves it: it stays open until its parts end, and
    then until they are checked together, as `daw_whole.unchecked` says (#157).
    Once it is closed it may come back and be abandoned, and never reaches PLAN or
    CODE: its work was its parts'. Offline, as every gate. A registry that could
    not be asked is a reason; a record that breaks its schema is `daw_blockers`'
    to refuse, and none here."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_tickets
    if not daw_tickets._ID.match(ticket or ""):
        return None                     # a part, or an ID of no registry
    try:
        rec = daw_tickets.load(root, ticket)
    except daw_tickets.Failed as why:
        return ("whether %s is split by part is not known, so it does not move: %s"
                % (ticket, why))
    except daw_tickets.Invalid:
        return None
    if not daw_tickets.by_part(rec):
        return None
    still = [p["ticket"] for p in daw_tickets.open_parts(rec)]
    if still:
        return ("%s is split by part, and %s %s not over: it has no code of its own and stays open "
                "while its parts are, so only its pause is taken. "
                "`python3 .daw/scripts/family_next.py %s` says which part is next."
                % (ticket, ", ".join(still), "is" if len(still) == 1 else "are", ticket))
    said = _daw_module("daw_whole").unchecked(rec)
    if said:
        return said + " Until then only its pause is taken."
    if to in (None, "PLAN", "CODE"):
        return ("%s is split by part, and its parts are over: its work was theirs, so it has none "
                "of its own%s. What ends it is an entry whose action is `abandon: its parts are "
                "over`." % (ticket, " to take to %s" % to if to else ""))
    return None


def scope_undecided(root, old_state, new_state):
    """Why DEFINE does not hand this ticket to PLAN yet, or None: its size is not
    decided (#156). An edge gate, asked by the hook and by `transition.py`.

    Over `split.criteria` or `split.modules`, a ticket is split, or a person
    keeps it whole with `daw split --keep`, whose line in the proposal counts
    with the journal's record of it and never alone. Modules nobody said, and
    limits that cannot be read, are refused too: neither is a ticket under the
    limits. Asked of what `daw_split.sized` says, when the edge owes `define`.
    Offline, as every gate."""
    fresh = (new_state.get("history") or [])[len(old_state.get("history") or []):]
    entry = fresh[-1] if fresh and isinstance(fresh[-1], dict) else {}
    if ((entry.get("from"), entry.get("to")) != ("DEFINE", "PLAN") or "define" in _passing(entry)
            or (new_state.get("gates") or {}).get("define") is not True):
        return None                     # `define` is not owed, or its own gate refuses the edge
    ticket = new_state.get("ticket") or old_state.get("ticket")
    split = _daw_module("daw_split")
    if not split.sized(ticket, new_state):
        return None
    try:
        size = split.size_of(root, ticket)
    except split.Failed as why:
        return ("the size of %s is decided in DEFINE, and it is not known: %s. Put it right, run "
                "`validate_prd.py` on the change again and take this edge then." % (ticket, why))
    if not size["over"] or (size["kept"] and split.kept_by_person(root, ticket, size["kept"])):
        return None
    way = ("Split it: `python3 .daw/scripts/daw.py split %s --from <plan.json>`, and pause it"
           % ticket)
    if not daw_state.run_scope():
        way += (". Or, when that is the person's answer, keep it whole: `python3 .daw/scripts/"
                "daw.py split %s --keep \"<why>\"`" % ticket)
    return ("%s is over the size of one ticket (%s), and it is not split%s. %s."
            % (ticket, "; ".join(size["over"]),
               ", and its `Kept whole` line is not one `daw split --keep` wrote" if size["kept"]
               else "", way))


def _check_config_record(old_state, new_state, appended, state_path, replaying=False,
                         skip_edges=0):
    """The config a ticket left CLASSIFY with is recorded, and holds (#100).

    The edge out of CLASSIFY (to anything but IDLE) carries `config:
    {workspace_sha, digest}`, written by `transition.py` with the record
    `.daw-sessions/config-<ticket>.json`, which the journal witnesses. After
    that edge `config` cannot change, as with the tier, and every later edge
    checks the record again: an edited one is refused as tampered. The hook
    never reads the network; only the helper reads the workspace.
    """
    new_phase = new_state.get("phase", IDLE)
    old_phase = old_state.get("phase", IDLE)
    cfg, old_cfg = new_state.get("config"), old_state.get("config")
    if new_phase == IDLE:
        return                          # `_check_idle_invariant` wants it null there
    if cfg is not None and not (isinstance(cfg, dict) and isinstance(cfg.get("digest"), str)
                                and set(cfg) <= {"workspace_sha", "digest"}):
        raise Block(f"`config` must be `{{workspace_sha, digest}}` or null, got {cfg!r}.")
    # Post mode replays a whole run: it judges the edge that just landed, never
    # the ones before it, which were judged when they landed.
    fresh = appended[max(skip_edges, len(appended) - 1):] if replaying else appended
    leaving = any(_leaves_classify(e) for e in fresh)
    resuming = old_phase == IDLE
    if not replaying and old_cfg is not None and old_phase not in (IDLE, CLASSIFY) \
            and cfg != old_cfg:
        raise Block(
            "`config` changed after the ticket left CLASSIFY. It names the config this ticket "
            "recorded then, and it holds for the whole ticket, as the tier does: a change in "
            "the workspace reaches the next ticket. To take it, walk away from this one "
            '(action "abandon: …") and classify again.'
        )
    if not replaying and old_cfg is None and cfg is not None \
            and not (leaving or resuming or old_phase == CLASSIFY):
        raise Block(
            "`config` appeared mid-ticket. It is recorded by `transition.py` on the edge out "
            "of CLASSIFY, and nowhere else."
        )
    if state_path is None or cfg is None or not (appended or cfg != old_cfg):
        return                          # no repository to read a record from, or no record
    root = daw_state.root_of(state_path)
    ticket = new_state.get("ticket")
    dc = _config_module()
    try:
        dc.record_path(root, ticket)
        name = dc.record_name(ticket)
    except dc.Invalid as why:
        raise Block("the recorded config cannot be named: %s" % why)
    seen = _config_witness(root, name, ticket)
    if seen is not None and seen != cfg["digest"]:
        where = os.path.relpath(dc.record_path(root, ticket), root).replace(os.sep, "/")
        raise Block(
            f"`{where}` is not the record `transition.py` wrote: the journal "
            "witnesses " + ("no such record" if not seen else "a record with another digest")
            + ". It is written when the ticket leaves CLASSIFY, never by hand; walk away "
            'from this ticket (action "abandon: …") and classify it again.'
        )
    try:
        dc.verify_record(root, ticket, cfg)
    except dc.Invalid as why:
        raise Block(
            f"the recorded config is tampered: {why}. It is what this ticket's gates read, "
            "so it is not edited after CLASSIFY; walk away from this ticket "
            '(action "abandon: …") and classify it again.'
        )


def _check_ticket_continuity(old_state, new_state):
    """One run belongs to one ticket. Changing it mid-run is a new run.

    This is the rule post mode has always enforced — it replays a run against
    the header it ends with, so an entry stamped with a ticket the header no
    longer names is condemned. Pre mode did not enforce it: it judges one write,
    and at that moment the old header still carried the parent, so a write that
    moved `ticket` from FEAT-001 to FEAT-001a passed.

    The two disagreeing is worse than either rule alone. The write landed —
    exit 0, no warning — and post then declared the file on disk illegal, on
    every subsequent tool call, forever. Nothing could clear it: the header
    could not go back without a history entry, and the entry it needed
    (CLOSEOUT→DEFINE, or its equivalent) is not in the graph. A model told to fix
    it tried eight times, and the only thing that ever worked was deleting the
    file — which took the history with it.

    So the refusal moves to where it can still be acted on. A split does have a
    sanctioned path, and it is the one the graph already has: walk away from the
    parent (`pause: …` → IDLE), then start the sub-ticket through
    IDLE → CLASSIFY. Both edges exist; nothing has to be invented.
    """
    old_t, new_t = old_state.get("ticket"), new_state.get("ticket")
    if not (isinstance(old_t, str) and old_t) or old_t == new_t:
        return
    # Letting go of the ticket is how a run ends, and the IDLE invariant already
    # says what that write has to look like.
    if new_t is None or new_state.get("phase", IDLE) == IDLE:
        return
    raise Block(
        f"the ticket changed {old_t!r}→{new_t!r} while the run is still open (phase "
        f"{new_state.get('phase', IDLE)}). A run belongs to one ticket: its history entries are "
        f"stamped {old_t!r}, and a header naming {new_t!r} makes every one of them unattributable "
        "— which post mode then refuses on every later write, with no way back.\n"
        f"To start {new_t!r}: first leave {old_t!r} with a history entry whose action is "
        f'"pause: split into sub-tickets" (or "abandon: …") ending at IDLE, then take '
        "IDLE→CLASSIFY for the new ticket. Both edges are in the graph."
    )


def _check_entry_ticket(old_state, new_state, appended):
    """A history entry that names a ticket must name THIS one.

    `ticket` on the entry is what makes the history answer "what happened to
    which ticket" — and, downstream, what lets the session boot work out which
    sub-tickets of a split PRD still have no closeout. Derived facts are only
    worth as much as the record they come from: an entry free to claim any
    ticket would let a closeout be attributed to work that never ran, and the
    boot would stop mentioning it.

    A closeout resets `ticket` to null, so the entry belongs to the ticket as it
    was BEFORE the write. Either side is accepted; anything else is not.
    Entries with no `ticket` are legal — histories written before this existed
    stay valid, and the boot treats what it cannot attribute as still pending.

    When BOTH sides name no ticket, this is post mode replaying a paused or
    closed run: the prior it rebuilds is IDLE and the header the run ends with
    is IDLE too. The entries in between legitimately carry the run's ticket —
    that is what makes the history attributable at all — so the rule there is
    consistency, not membership: one run, one ticket. Judging membership
    against the empty set condemned every stamped entry of every paused split,
    live, the first time a drop-in walked one: the pre-write gate accepted the
    pause (rightly, on the old side) and every later tool call was refused.
    """
    allowed = {t for t in (old_state.get("ticket"), new_state.get("ticket"))
               if isinstance(t, str) and t}
    stamped_run = set()
    for entry in appended:
        if not isinstance(entry, dict) or "ticket" not in entry:
            continue
        stamped = entry.get("ticket")
        if stamped is None:
            continue
        if not isinstance(stamped, str) or not stamped:
            raise Block(
                f"a history entry stamps `ticket` as {stamped!r}. It must be the ticket string, "
                "or absent — a ticket nothing can match makes the entry unattributable."
            )
        stamped_run.add(stamped)
        if allowed and stamped not in allowed:
            raise Block(
                f"a history entry stamps ticket {stamped!r}, but this write concerns "
                f"{sorted(allowed)}. The entry records what happened to the ticket "
                "in hand; letting it name another one lets a closeout be credited to work that "
                "never ran."
            )
    if not allowed and len(stamped_run) > 1:
        raise Block(
            f"history entries within one run stamp different tickets {sorted(stamped_run)}. A run "
            "belongs to one ticket; entries free to disagree let a closeout be credited to work "
            "that never ran."
        )


def _gate_owners(graph, tier):
    """gate → the phases that may claim it, derived from the graph.

    A gate is EARNED in the phase whose work produces its evidence, and the
    graph already says which phase that is: an edge `A->B` demanding gate `g` is
    the statement that `g` is what leaving A costs. So the phases that own `g`
    are the sources of the edges that ask for it.

    Nothing enforced that. `transition.py --claim` checked only that the name is
    a known gate and that its evidence exists, and never read the phase; a raw
    Write that appends no history returns early in `validate`, so it was not
    covered either. Under QUICK-FIX, `CODE->CLOSEOUT` costs define, tests and
    sast — three booleans that could all be set while sitting in DEFINE, before
    a line of the fix existed. `transition.py` states the contract ("in the
    phase that owns it") in its own `--claim` help text, and nothing held it.

    Several owners is normal: QUICK-FIX asks `define` on both `DEFINE->CODE` and
    `CODE->CLOSEOUT`, so both phases may claim it. A gate no edge asks for has no
    owner, and it fails closed — a gate nothing spends is not one anything earns.
    """
    owners = {}
    for name, spec in _effective_edges(graph, tier).items():
        src = name.split("->", 1)[0]
        for gate in (spec or {}).get("gates") or []:
            owners.setdefault(gate, set()).add(src)
    return owners


def _check_gate_owner(old_state, new_state, graph, appended):
    """A gate may only be set true in a phase the graph says earns it.

    Judged against the phase the work was done IN, which for a write that also
    takes an edge is the phase being LEFT, not the one being entered:
    `--to PLAN --gate define` is the ordinary shape of finishing DEFINE, and
    reading the destination there refuses the whole happy path.
    """
    if len(appended) > 1:
        # A replay of a whole run (post mode), not a claim. Each edge is judged
        # on its own terms there; there is no single phase this is "in".
        return
    if appended and _is_resume(appended[0]):
        # Resuming a paused ticket RESTORES the gates it had already earned.
        # Reaching IDLE wipes them, so every one of them looks newly claimed
        # here, and the edge comes from IDLE, which owns nothing — so judging a
        # resume by this rule refuses every pause, which is the exit the method
        # advertises as costing nothing. What those gates are worth on the way
        # back is the resume check's question, not this one's.
        return
    tier = new_state.get("tier") or old_state.get("tier")
    if not tier:
        return                          # no tier, no pipeline to own anything yet
    old_gates = old_state.get("gates") or {}
    new_gates = new_state.get("gates") or {}
    if not isinstance(new_gates, dict):
        return                          # shape is another check's business
    claimed = sorted(g for g, v in new_gates.items() if v and not old_gates.get(g))
    if not claimed:
        return
    try:
        owners = _gate_owners(graph, tier)
    except Block:
        return                          # a graph that will not resolve is reported elsewhere
    phase = appended[0].get("from") if appended else new_state.get("phase", IDLE)
    # …or in the phase the ticket stands in, for a gate its edge passed and that
    # came to be owed after (#285). `claim_refusal` asks whether it is owed.
    added = added_gates(new_state, graph, appended[0]) if appended else []
    for gate in claimed:
        allowed = owners.get(gate, set())
        if phase in allowed or gate in added:
            continue
        where = (", ".join(sorted(allowed)) if allowed else None)
        raise Block(
            f"`{gate}` cannot be claimed in {phase}: " + (
                f"under tier {tier} it is earned in {where}."
                if where else
                f"no edge in tier {tier} asks for it, so nothing spends it and nothing earns it."
            ) + " A gate is the evidence that a phase's work was done, so claiming it from "
            "another phase records work that has not happened yet. Take the transitions in "
            "order and claim it where it is earned."
        )


def forward_edges(old_state, new_state, appended, graph):
    """The edges among `appended` that take the ticket forward, `[(from, to)]`:
    every one but a walkaway (a pause, an abandon) and one that goes back,
    which carries `clears`. A resume, the exit of CLASSIFY and the closing edge
    are forward. What a parked ticket (#109) and one that waits on another
    (#154) are held at."""
    tier = new_state.get("tier") or old_state.get("tier")
    try:
        edges = _effective_edges(graph, tier) if isinstance(tier, (str, type(None))) else {}
    except Block:
        edges = {}
    forward = []
    for entry in appended:
        src, dst = entry.get("from"), entry.get("to")
        if src == dst or (dst == IDLE and _is_walkaway(entry)):
            continue
        cfg = edges.get("%s->%s" % (src, dst))
        if isinstance(cfg, dict) and cfg.get("clears"):
            continue                    # going back is how a parked ticket is corrected
        forward.append((src, dst))
    return forward


def _check_not_parked(old_state, new_state, appended, graph):
    """Refuse a forward edge out of a parked state, naming the reason (#109)."""
    parked = old_state.get("parked")
    if not isinstance(parked, dict):
        return
    for src, dst in forward_edges(old_state, new_state, appended, graph):
        import daw_park
        ticket = old_state.get("ticket") or new_state.get("ticket") or "the ticket"
        raise Block("%s. %s->%s is a forward transition and waits until it is unparked. %s"
                    % (daw_park.describe(ticket, parked), src, dst,
                       daw_park.remedy(ticket, parked)))


def _check_parked_unchanged(old_state, new_state, appended):
    """`parked` is written by `daw park` and `daw unpark` alone (#109).

    A write that appends no history entry returns before the refusal of a
    forward edge, so without this an Edit of the state clearing `parked` was
    the way past the stop, the answer never journaled. A write may carry it
    unchanged; the one edge that clears it is the end of the ticket, a
    closeout or an abandon, never a pause (a resume would walk past it)."""
    before, after = old_state.get("parked"), new_state.get("parked")
    if before == after:
        return
    last = appended[-1] if appended else None
    if (after is None and isinstance(last, dict) and last.get("to") == IDLE
            and not _is_pause(last)):
        return
    import daw_park
    ticket = old_state.get("ticket") or new_state.get("ticket") or "the ticket"
    if isinstance(before, dict):
        raise Block("%s, and a write of the state cannot change that: `parked` is written by "
                    "`daw park` and `daw unpark` alone, which journal why. %s"
                    % (daw_park.describe(ticket, before), daw_park.remedy(ticket, before)))
    raise Block("`parked` is written by `daw park %s` alone, which journals why and pushes it; "
                "a write of the state cannot park a ticket." % ticket)


def _check_parked_journaled(state, state_path):
    """Post mode's half of `parked` (#109): the state on disk agrees with the
    journal `daw park` and `daw unpark` write beside it.

    The replay cannot tell their write from a Bash/jq one, and the pre-write
    hook never sees the shell, so what it reads is the journal: a `parked`
    the journal's last park or answer does not account for was written by
    hand. Cleared is accounted for by an answer, or by the end of the ticket
    (the closeout and an abandon clear it with no answer); set, by a park of
    the same reason and detail."""
    ticket = state.get("ticket")
    if not state_path or not daw_state.ticket_id_ok(ticket):
        return
    import daw_park
    root = daw_state.root_of(state_path)
    last = None
    for rec in daw_park.records(root, ticket):
        if rec.get("record") in ("park", "answer"):
            last = rec
    parked = state.get("parked")
    if isinstance(parked, dict):
        if (isinstance(last, dict) and last.get("record") == "park"
                and last.get("reason") == parked.get("reason")
                and last.get("detail") == parked.get("detail")):
            return
        raise Block("%s, and no `daw park` in its journal says so: `parked` was written by "
                    "hand, likely through the shell. `daw park` and `daw unpark` alone write "
                    "it." % daw_park.describe(ticket, parked))
    if not (isinstance(last, dict) and last.get("record") == "park"):
        return
    hist = state.get("history") or []
    end = hist[-1] if hist and isinstance(hist[-1], dict) else {}
    if end.get("to") == IDLE and not _is_pause(end):
        return
    raise Block("%s was parked (%s) and its state no longer says so, with no `daw unpark` in "
                "its journal: `parked` was cleared by hand, likely through the shell. A person "
                "answers it with `daw unpark %s`, which journals why."
                % (ticket, last.get("reason"), ticket))


# A tier no new ticket enters, and what takes its place: `/daw-explore` for
# DISCOVERY (#160), the type for the other three (#261). An open ticket of it
# goes on and closes by its own edges (`DISCOVERY->IDLE` and the three paths stay
# in the graph); resuming a paused one is a resume, not an entry, and a split
# child starts from its parent's pause.
RETIRED_TIERS = {"DISCOVERY": "/daw-explore", "FEATURE": "FEAT", "FIX": "BUG",
                 "QUICK-FIX": "BUG"}


def _check_retired_tier(appended, skip_edges=0, tier=None):
    """Refuse a new entry into a retired tier, naming what replaced it, before
    any other rule can answer with a reason that sends the reader elsewhere.
    `tier` is the new state's, for an edge whose entry names none. Only the
    journal (`skip_edges`) tells a ticket opened before from a state written by
    hand to walk the short path, so without it an old edge is refused too."""
    for idx, entry in enumerate(appended):
        if idx < skip_edges or not isinstance(entry, dict):
            continue
        dst, src = entry.get("to"), entry.get("from")
        opens = entry.get("tier") or tier
        if _leaves_classify(entry) and opens in ("FEATURE", "FIX", "QUICK-FIX") \
                and opens in RETIRED_TIERS:
            small = ", or `--type TASK` or `--type DOC` when nothing is broken"
            raise Block(
                f"{opens} is no longer a tier a new ticket is opened with: leave CLASSIFY with "
                f"`--type {RETIRED_TIERS[opens]}`{small if opens == 'QUICK-FIX' else ''}. What it "
                "owes follows from the files it names (`daw steps`). A ticket already open as "
                f"{opens} goes on and closes by its own rules, and its journal records this "
                "edge: if the journal was lost, a person restores it from a backup."
            )
        if dst not in RETIRED_TIERS or src == dst:
            continue
        if src == IDLE and _is_resume(entry):
            continue                         # a paused ticket of the tier comes back
        raise Block(
            f"{dst} is no longer a tier a new ticket enters: to think about something "
            f"rather than change it, use `{RETIRED_TIERS[dst]}`, which writes no state and "
            "creates only the tickets the user approves. A ticket already open in "
            f"{dst} goes on and closes by its own rules."
        )


def validate(old_state, new_state, graph, tool_name=None, max_appended=1,
             gates_scope="all", skip_edges=0, state_path=None):
    old_h, new_h = _check_append_only(old_state, new_state)
    appended = new_h[len(old_h):]

    # Before any early return: a write that appends nothing can still change the
    # tier, and that was enough to walk another tier's shortcut.
    _check_tier(old_state, new_state, appended)
    _check_retired_tier(appended, skip_edges, new_state.get("tier"))
    # `max_appended is None` is post mode's replay and nothing else: the hook
    # path and the helper both pass a cap. The two newest rules read it so they
    # judge the edge being taken now, not the run already taken.
    _replaying = max_appended is None
    # The ticket's type first: the checks after it (the config record names a
    # file by it) would otherwise refuse a ticket that is not a string with a
    # reason about their own job, not about what a ticket must be.
    _check_ticket_shape(new_state)
    _check_config_record(old_state, new_state, appended, state_path, replaying=_replaying,
                         skip_edges=skip_edges)
    _check_free_is_the_users_word(old_state, new_state, appended, replaying=_replaying)
    _check_the_ticket_has_a_name(new_state, appended, replaying=_replaying)
    _check_autonomy(old_state, new_state, appended)
    _check_what(old_state, new_state, appended, old_h)
    _check_specs(old_state, new_state, appended, old_h)
    _check_graph(old_state, new_state, appended, old_h)
    _check_steps(old_state, new_state, appended, old_h)
    _check_ticket_continuity(old_state, new_state)
    _check_entry_ticket(old_state, new_state, appended)
    _check_idle_invariant(new_state)
    # Before the early return too (#109): an in-phase write is how `parked`
    # would be cleared by hand. Not in post mode's replay: `daw park` and
    # `daw unpark` write it, and the replay sees what they wrote.
    if not _replaying:
        _check_parked_unchanged(old_state, new_state, appended)
    else:
        _check_parked_journaled(new_state, state_path)
    # Also before the early return: an in-phase write is exactly how a gate is
    # claimed, so the phase it is claimed from has to be judged here or nowhere.
    _check_gate_owner(old_state, new_state, graph, appended)
    _check_gates_have_a_ticket(new_state)

    old_phase = old_state.get("phase", IDLE)
    new_phase = new_state.get("phase", IDLE)

    # A single write declares a single transition. Without this, one Write could
    # append the entire pipeline — IDLE through CLOSEOUT, every gate asserted at
    # the end — and pass: each gate is present, so nothing is "missing", and the
    # sequencing that is the entire point of the machine evaporates. The
    # sanctioned helper never emits more than one edge; post mode replays a whole
    # run and passes no cap.
    if max_appended is not None and len(appended) > max_appended:
        raise Block(
            f"a single write may declare at most {max_appended} transition(s); this one appends "
            f"{len(appended)}. Move one edge at a time — the order is the guarantee."
        )

    # No transition: an in-phase update. Only valid if the phase did not change.
    if not appended:
        if new_phase != old_phase:
            core = (
                f"the phase changed {old_phase}→{new_phase} but you did not add the matching "
                "history entry. In the SAME write that changes `phase`, append a "
                "{timestamp, from, to, action} entry at the END of the `history` array."
            )
            if tool_name == "Edit":
                hint = (
                    " An Edit cannot change the header (at the top) and append to history "
                    "(at the end) in a single operation: use a Write of the whole file "
                    "(header + history together), not an Edit."
                )
            elif tool_name == "Write":
                hint = (
                    " Your Write changed `phase` but the `history` array is missing the new "
                    "entry — add it at the end and rewrite the file. (The helper "
                    ".daw/scripts/transition.py builds the correct JSON for you.)"
                )
            else:
                hint = ""
            raise Block(core + hint)
        return  # in-phase update (gates, block, discovery): allowed

    # With a transition: validate the chain of appended entries.
    for entry in appended:
        _check_entry_shape(entry)

    # Time moves forward, or the record cannot be read in the order it happened.
    #
    # The shape was validated and the VALUE was not, so a new entry could be
    # dated six years before the one above it and land without a word. Two ways
    # that happens for real: a machine whose clock is wrong — a container, a VM
    # resumed from a snapshot — and somebody editing the file by hand. Both
    # produce the same thing, which is the one artefact this method promises will
    # still make sense in six months: a history that says a ticket was defined
    # before it was classified.
    #
    # Compared as strings on purpose. The format is already pinned to
    # `YYYY-MM-DDThh:mm:ssZ` by the check above, and in that format lexical order
    # IS chronological order — no parsing, no timezone arithmetic, nothing that
    # can raise on the way to a verdict. Equal timestamps are allowed: two
    # transitions inside the same second are ordinary, and a clock with
    # one-second resolution is not evidence of anything.
    _prev = [e for e in old_h if isinstance(e, dict) and isinstance(e.get("timestamp"), str)]
    _last = _prev[-1]["timestamp"] if _prev else ""
    for entry in appended:
        if _last and entry["timestamp"] < _last:
            raise Block(
                "history goes backwards in time: this entry is stamped %s and the one before it "
                "%s. The history is the record somebody reads six months from now; one that "
                "cannot be read in order is not one. If this machine's clock is wrong, fix the "
                "clock — the entry cannot be written as if it were not."
                % (entry["timestamp"], _last)
            )
        _last = entry["timestamp"]

    # A parked ticket waits (#109): every forward edge is refused naming why,
    # in the function the hook and `transition.py --write` both call. Going
    # back, a pause, an abandon and a claim event stay open, so a parked
    # ticket can still be set aside. Never in post mode's replay, which judges
    # edges already taken.
    if not _replaying:
        _check_not_parked(old_state, new_state, appended, graph)

    # Internal contiguity.
    for a, b in zip(appended, appended[1:]):
        if a["to"] != b["from"]:
            raise Block(
                f"history is not contiguous: {a['from']}→{a['to']} followed by "
                f"{b['from']}→{b['to']}"
            )

    # Connection to the previous state (with IDLE↔CLASSIFY leniency).
    # The appended run has to start where the state actually is. There used to be
    # a hatch for `IDLE → (a run beginning at CLASSIFY)`, and it let ONE write
    # skip CLASSIFY entirely: a state at IDLE, a history whose first appended
    # entry says it came from CLASSIFY, and the write lands in DEFINE having
    # never been classified — carrying whatever `autonomy` it liked, since
    # `_check_autonomy` allows the field on any edge touching CLASSIFY. A
    # leniency about where a run STARTS cannot also be a leniency about what it
    # skipped.
    first_from = appended[0]["from"]
    if first_from != old_phase:
        raise Block(
            f"the first transition starts at {first_from} but the previous state "
            f"is at {old_phase}. History is appended to what is ON DISK: re-read "
            "the state file and append from the phase it actually holds. If the run really "
            f"is at {first_from}, the edge that got there has to be written and validated "
            "first — one write, one transition."
        )

    # Phase head: the last transition must end at new.phase.
    if appended[-1]["to"] != new_phase:
        raise Block(
            f"the last transition ends at {appended[-1]['to']} but phase={new_phase}"
        )

    # Every edge: graph + gates.
    #
    # A transition to IDLE wipes `tier` and `gates` — that is what closing a
    # ticket means. So for those edges we have to look at the state as it was
    # BEFORE the reset, or the closeout edge could never be found and its gates
    # would read as empty. The fallback is deliberately narrow: it applies only
    # when the destination is IDLE. Anywhere else, a gate cleared by a
    # corrective loop (VERIFY→CODE drops tests/sast) must NOT count as met.
    tier = new_state.get("tier") or old_state.get("tier")
    if not isinstance(tier, (str, type(None))):
        raise Block(f"`tier` must be a string or null, got {type(tier).__name__}")
    gates = new_state.get("gates", {}) or {}
    gates_before = old_state.get("gates", {}) or {}
    for label, val in (("gates", gates), ("the previous gates", gates_before)):
        if not isinstance(val, dict):
            raise Block(f"{label} must be an object, got {type(val).__name__}")
    edges = _effective_edges(graph, tier)
    for entry in appended:
        _check_passed(graph, tier, entry)

    # (The tier lock itself ran here once. It moved to _check_tier(), above every
    # early return, because a write that appends no history entry can change the
    # tier too — and that was the whole exploit.)

    for idx, entry in enumerate(appended):
        src, dst = entry["from"], entry["to"]
        key = f"{src}->{dst}"
        # "none" validates the PATH only. It exists for one case: replaying a
        # ticket that already closed, whose gates the closeout itself erased.
        check_gates = gates_scope == "all" or (
            gates_scope == "last" and idx == len(appended) - 1)
        # An edge the journal already blessed was legal when it landed, and a
        # graph that changed afterwards — an upgrade mid-ticket — does not make
        # it illegal now. `skip_edges` is that window, and it is only ever
        # non-zero in post mode's replay.
        if src == dst:
            # A claim EVENT: `--claim` appends one so the audit trail records
            # where a gate was (re-)earned. Before this existed, an in-phase
            # claim was invisible to history — and after a corrective edge the
            # replay still read that edge as the newest step, saw the gate
            # held, and condemned the state. Two live runs wedged exactly
            # there, through the sanctioned helper. The event is what the
            # replay reads instead; anything at `src == dst` that is NOT a
            # well-formed claim is still refused.
            _claim_event_ok(entry, key, blessed=idx < skip_edges,
                            state_path=state_path, new_state=new_state)
            continue
        if src == IDLE and dst != CLASSIFY and _is_resume(entry):
            # Coming back to a ticket that was paused. It owes no gates — pausing
            # owed none either, and the gates it had earned come back with it.
            # But it has to BE a resume: proven by a pause, from this phase.
            _resume_allowed(entry, old_h + appended, len(old_h) + idx)
            # …and proven by a pause the JOURNAL saw, not merely one the file
            # claims. This branch skips the graph and skips the gates — it is the
            # one edge in the machine that does — so what it rests on has to be
            # something the forger does not also write. The history is the state
            # file, and the state file is exactly what a shell rewrites.
            #
            # Measured: one shell write of a history containing a single
            # `pause:` entry from CODE, then the SANCTIONED helper resuming into
            # CODE — no ticket, no tier, no receipt, gates `{}`, both hooks
            # green, and product source writable on the next call. Every gate in
            # the pipeline skipped by inventing a pause that never happened.
            #
            # The journal is append-only, written by post mode when a transition
            # actually lands, and already carries every edge. A pause it never
            # recorded is a pause that never happened.
            if state_path:
                _resume_needs_a_recorded_pause(state_path, entry, dst)
            # Except the two that describe the world outside this repository.
            # A pause at CLOSEOUT is a pause waiting on a person, and days pass:
            # the pull request can be closed, the branch can be force-pushed,
            # the commit can be gone. `commit` and `pr` come back false and get
            # asked again — one question to git, one to the forge, both instant.
            # Without this the closeout is satisfied by a gate earned before the
            # wait, because a gate already true is never re-asked.
            if dst == "CLOSEOUT":
                stale = [g for g in ("commit", "pr") if gates.get(g) is True]
                if stale:
                    raise Block(
                        "resuming at CLOSEOUT has to ask again about what happened while you were "
                        f"away: {', '.join(stale)} came back true. Days passed — the pull request "
                        "may have been closed and the branch may have moved. Drop them and earn "
                        "them again; both are instant."
                    )
            continue
        if src == IDLE and dst != CLASSIFY and _is_split_open(entry):
            # Opening a sub-ticket of an approved split, directly in the phase
            # its parent paused from. Skips the graph the way a resume does, and
            # rests on the same kind of proof — see `_split_open_allowed`.
            _split_open_allowed(entry, old_h + appended, len(old_h) + idx)
            if state_path:
                _split_needs_a_recorded_pause(state_path, entry, dst)
            # A resume RESTORES gates already earned; a split child has earned
            # nothing — its run starts on this edge. Gates riding in on it were
            # written, not earned.
            if idx == len(appended) - 1 and any(v is True for v in gates.values()):
                raise Block(
                    "a split child opens with no gates: its run starts on this edge, and "
                    f"{', '.join(sorted(g for g, v in gates.items() if v is True))} rode in "
                    "already true. Whatever the parent earned closed with the parent; the "
                    "child earns its own."
                )
            continue
        if dst == IDLE and _is_walkaway(entry):
            # Walking away — abandon or pause. Always allowed, from anywhere the
            # graph does not forbid it, gated by nothing: the work is not going
            # to ship, so there is nothing to demand of it. It must SAY so, since
            # a closeout takes the same edge and does owe its gates.
            if _walkaway_blocked(graph, src):
                # One exception, and it is narrow on purpose: a PAUSE at CLOSEOUT
                # whose `commit` and `pr` are already paid for.
                #
                # The rule exists because "abandon" would otherwise be a skeleton
                # key — relabel the exit and ship with no commit and no PR. That
                # reasoning does not cover the case it was catching in practice:
                # the work IS committed, the pull request IS open, and what you
                # are waiting for is another person. Refusing there does not
                # protect anything; it just means the ticket sits in CLOSEOUT for
                # two days while you cannot start anything else, because there is
                # one state per directory.
                #
                # An abandon is still refused here, which is what the skeleton
                # key was about. And both gates are read from the state BEFORE
                # this write, so the same write cannot grant them and spend them.
                # `check_gates` for the same reason as `clears` above: post mode
                # replays from a synthetic prior whose gates are {}, so `paid`
                # read false for EVERY legitimate pause and condemned it — the
                # feature that exists so you can walk away for two days locked
                # the directory for exactly those two days.
                paid = (all(gates_before.get(g) is True for g in ("commit", "pr"))
                        if check_gates else True)
                if not (_is_pause(entry) and paid):
                    missing = [g for g in ("commit", "pr") if gates_before.get(g) is not True]
                    detail = ("an abandon" if not _is_pause(entry)
                              else "a pause with " + ", ".join(missing) + " unpaid")
                    raise Block(
                        f"you cannot walk away from {src} with {detail}: at this point nothing is "
                        "left to decide, only steps to finish. A pause is allowed here ONLY once "
                        "`commit` and `pr` are true — the work is committed, the pull request is "
                        "open, and what you are waiting for is a person. Anything else is a "
                        "closeout that owes its gates."
                    )
            continue
        if key not in edges and idx >= skip_edges:
            hint = ""
            if dst == IDLE and not _walkaway_blocked(graph, src):
                hint = (
                    ' To leave this ticket without closing it out, set the entry\'s "action" to '
                    '"abandon: <reason>" (dropped for good) or "pause: <reason>" (set aside).'
                )
            raise Block(f"transition {key} is not in the graph for tier {tier!r}.{hint}")
        edge_cfg = edges.get(key)
        if edge_cfg is None:
            # Inside the blessed window and no longer in the graph: the edge was
            # legal when it landed and the graph moved under it. Nothing left to
            # check about a step already taken.
            continue
        if not isinstance(edge_cfg, dict):
            raise Block(f"malformed graph: the value of {key!r} is not an object")
        gates_required = edge_cfg.get("gates", [])
        if not isinstance(gates_required, list):
            raise Block(f"malformed graph: the gates of {key!r} are not a list")
        if check_gates:
            available = dict(gates_before) if dst == IDLE else {}
            available.update(gates)
            for gate in gates_required:
                if gate in _passing(entry):
                    continue            # not owed: `passed_refusal` computes it again
                if available.get(gate) is not True:
                    # The MOVE, not only the fact. This is the most-read
                    # refusal in the product, and it named a state of the world
                    # ("is not true") with nothing about how to make it true —
                    # so the model's next act was to edit the state by hand,
                    # which the hook then refused for a different reason.
                    earn = _EARNED_BY.get(gate)
                    how = (" Earn it first: run %s over the document that phase writes, then "
                           "`.daw/scripts/transition.py --claim %s` (one run, no phase change), "
                           "and take this edge after that." % (earn, gate)) if earn else (
                          " `commit` is git's answer and `pr` is the forge's: commit the work, or "
                          "open the pull request, and this edge stops asking.")
                    raise Block(f"gate {gate!r} required for {key} is not true.{how}")

        # Going back takes away what going forward granted, and the rule lives
        # HERE — in the function the hook calls — not in the helper.
        #
        # Clearing them in the helper alone is the shape of defect this file has
        # been bitten by twice: a hand-written state stepped back, kept the
        # gates, rewrote the artifact and stepped forward again, and nothing
        # asked for a receipt, because evidence is owed only when a gate is
        # claimed for the FIRST time. That is a rewritten PRD laundered through
        # the pipeline's own recovery path. Measured on the version before this.
        cleared = edge_cfg.get("clears", [])
        if not isinstance(cleared, list):
            raise Block(f"malformed graph: the `clears` of {key!r} is not a list")
        # Only against the state this write is actually producing — never against
        # a replay. `gates` in post mode is the CURRENT snapshot, not the one
        # that edge was taken under, so the moment a backward step's gate was
        # re-earned the replay saw the old edge holding it and condemned the
        # whole run. The post matcher fires on every Bash, Edit and Write, and
        # history is append-only: the repository was bricked, permanently, by
        # completing the corrective loop the pipeline documents. Measured through
        # the sanctioned helper, with nothing hand-written.
        still_held = [g for g in cleared if gates.get(g) is True] if check_gates else []
        if still_held:
            raise Block(
                f"{key} goes back a phase, so it must give up what that phase granted: "
                f"{', '.join(sorted(still_held))} is still true. Going back is always allowed "
                "and always costs — the work from here on has to be earned again, against the "
                "artifacts as they now are. Use `.daw/scripts/transition.py`, which drops them "
                "for you."
            )

    # Landing on IDLE means the ticket is over: the tier and the gates go with
    # it. Not enforcing this let one ticket's earned gates survive into the next
    # one — a second ticket could then walk the entire pipeline and close out on
    # gates the FIRST ticket paid for. `history` is the exception: it is the
    # audit trail, and it is append-only forever.


# ── The source-code guard ─────────────────────────────────────────────────────
#
# The FSM stops you ENTERING the phase where code gets written without the gates.
# On its own that is not enough: an agent that never bothers to transition can
# write code from PLAN, and "no approved spec, no code" — the one rule this
# pipeline exists to guarantee — collapses into a line in a prompt.
#
# Phases whose rules forbid touching product source. CLOSEOUT is not here: it
# writes the CHANGELOG and its own gates already close it. FREE is not here
# either, and that is the whole point of FREE.
#
# IDLE IS here now, and its absence was the hole the paragraph above predicts,
# one phase further out. "An agent that never bothers to transition can write
# code from PLAN" — and an agent that never CLASSIFIES writes it from where
# every session already starts, which needs no transition at all. Measured in a
# real session: asked plainly, the model classified and refused to code; told
# "no ticket, just write it", it wrote the file, both hooks green, the state
# still IDLE and no record anywhere that a line of product code had been
# written. Every other hole this repository has closed took a trick — a symlink,
# a placeholder, a backdated clock. This one took nothing.
#
# The point is not that the code was written. It is that it was written with
# nobody having decided to. Which is why the way out is not a loophole but a
# tier: `--tier FREE` is a transition, in the history, with a timestamp and a
# reason, and the session says ESTÁS TRABAJANDO SIN WORKFLOW for as long as it
# lasts. A user who wants no pipeline gets exactly that, on the record.
#
# What stays writable at IDLE is what a repo at rest legitimately needs: the
# context files and the CHANGELOG, each tool's wiring, and everything under
# `docs/` — so installing, ejecting, reading and writing documents need no
# ticket.
NO_SOURCE_PHASES = frozenset({"IDLE", "CLASSIFY", "DEFINE", "PLAN", "VERIFY", "DISCOVERY"})

# What those phases MAY still write. An allowlist, not a blocklist: a blocklist
# of source extensions is a guess about someone else's stack, and every guess it
# gets wrong fails open.
# `openspec/` is the project's OpenSpec changes and specs: documents, written in
# DEFINE and PLAN like anything under `docs/`. An edit to a change after its spec
# is sealed is allowed and drops the approval (`daw_receipt.sealed_text`).
ALLOWED_DIR_PREFIXES = ("docs/", "openspec/")
ALLOWED_WIRING_DIRS = frozenset({
    # Each tool's wiring, plus the pipeline's own runtime. Product source lives
    # in none of these.
    #
    # Two entries are conspicuously absent, and both for the same reason.
    # `.github/workflows/` is CI: code that runs on push. And `.daw/` is the
    # METHOD — the transition graph and the gate itself. Allowing a phase to
    # write there let an agent that could not write code rewrite the rules that
    # stopped it: add an edge to the graph from PLAN and a FEATURE closes with
    # no spec, no threat model, no tests and no verification, with both hooks
    # green. A guard that exempts its own rulebook is not a guard.
    ".claude", ".codex", ".cursor", ".gemini", ".opencode",
    ".agents", ".vscode",
    # The runtime the pipeline keeps for itself. `.daw-paused/` matters: saving
    # the state there is step one of the pause protocol, and leaving it out made
    # pause — advertised as available from any phase — work only from CODE and
    # CLOSEOUT.
    ".daw-paused", ".daw-sessions", ".daw-work",
})
ALLOWED_ROOT_FILES = frozenset({
    "AGENTS.md", "CLAUDE.md", "GEMINI.md", "CHANGELOG.md", ".gitignore",
})


def resolve_in_repo(path, root):
    """Absolute, symlink-resolved, and relative paths anchored to the REPO.

    Two separate holes lived here. `abspath` is lexical, so `/proc/self/cwd/x`,
    a symlinked repo root, and `docs/passthru.py -> ../src/app.py` all named a
    guarded file under an unguarded name. And a relative path was resolved
    against the hook's cwd, which is not necessarily the repo — from /tmp, every
    relative path escaped both guards.
    """
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    return os.path.realpath(path)


def lexical_in_repo(path, root):
    """The path as WRITTEN, anchored to the repo, with no symlink resolved.

    `resolve_in_repo` follows symlinks, and it has to: that is what stops a
    guarded file being written under an unguarded name. But the sealed lists are
    about NAMES — `.daw/`, `.daw-sessions/`, `.claude/settings.json` — and
    resolving first answers the question about a different name. With `.daw`
    made a symlink to a directory outside the repository, writes to
    `.daw/rules/transition-graph.json` and `.daw/scripts/hook-gate.py` resolved
    outside, so `enforcement_write_denied` said "not ours" and returned 0, while
    `src/app.ts` in the same phase returned 2.
    (`.daw-sessions/`, `.daw-installed.json` and `.claude/settings.json` were
    NOT affected — measured — because nothing had moved those.)

    So both readings are judged: the resolved one catches a guarded file reached
    under another name, and this one catches another file reached under a
    guarded name. Neither subsumes the other.

    One thing IS resolved here, and only one: the repository root itself. `root`
    arrives already resolved, and a root can perfectly well be written through a
    symlink of its own — `/var` is `/private/var` on every macOS, which is where
    a temporary checkout lives, and a repo behind a symlinked path is ordinary
    anywhere. Compared as written, such a path sits "outside the repository" for
    the whole of its length, so every sealed name under it went unjudged and
    this reading protected nothing on that platform. Measured: the seal held on
    Linux and not on macOS, in CI, from the same source.

    The prefix that resolves TO the root is replaced by the root; the components
    below it stay exactly as written, because those are the names this reading
    exists to judge.
    """
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    path = os.path.normpath(path)
    if path == root or path.startswith(root + os.sep):
        return path
    parts = path.split(os.sep)
    for i in range(len(parts), 0, -1):
        prefix = os.sep.join(parts[:i]) or os.sep
        try:
            if os.path.realpath(prefix) == root:
                rest = parts[i:]
                return os.path.join(root, *rest) if rest else root
        except OSError:
            continue                      # unreadable ancestor: keep it as written
    return path


def _outside_repo(target, root):
    """Is this resolved path outside the repository DAW is guarding?

    Written once because three callers were asking it, each with its own copy of
    the same `os.pardir` comparison — and the fourth caller, the one that needed
    it most, did not ask at all.
    """
    rel = os.path.relpath(target, root)
    return rel == os.pardir or rel.startswith(os.pardir + os.sep)


# DAW's own enforcement, which no phase may write. Not a matter of what a phase
# is for — a matter of what the pipeline IS.
#
#   .daw/             the method: the graph, the rules, the validator, the gate
#   .daw-sessions/    the receipts six of the eight gates read
#   .daw-journal.jsonl the append-only record the erase check compares against
#
# The state file and `.daw-paused/` are deliberately NOT here: writing the
# state is how the pipeline advances, and that write is what every other rule in
# this file judges.
PROTECTED_PREFIXES = (".daw/", ".daw-sessions/")
# The one file under `.daw/` that is the PROJECT's: its settings, committed with
# it (`daw/scripts/daw_config.py`). Writable at IDLE only, so a running ticket's
# rules cannot change under it; in every other phase it is as sealed as the rest.
PROJECT_CONFIG = ".daw/config.yml"
# The files that WIRE the gates to each tool. DAW merges one key into these
# rather than owning them — your own settings live in the same file — so they
# carry no manifest hash, and without naming them here the whole protection was
# one `Write` away from being switched off at the source: delete DAW's `hooks`
# key from `.claude/settings.json` and nothing runs again.
#
# A closed set, because these are DAW's own adapters (`adapters/*/adapter.json`,
# `settings_merge.to`) rather than a guess about your project.
PROTECTED_FILES = frozenset({
    ".daw-journal.jsonl",
    ".claude/settings.json", ".codex/hooks.json",
    ".cursor/hooks.json", ".gemini/settings.json",
})
# And the directories those adapters install their hook scripts INTO — the
# `wiring.to` of each `adapters/*/adapter.json`.
#
# Every one of these paths was protected only by `_manifest_paths`, which reads
# `.daw-installed.json` and returns an empty set when it cannot. So `rm
# .daw-installed.json` — one innocuous-looking JSON file, nothing else — turned
# a refused write to `.claude/hooks/validate-state-transition.sh` into exit 0.
# Measured: `.claude/settings.json` and `.daw/` stayed sealed, because they are
# named above; every hook script fell open, because none of them was.
#
# What this actually buys is narrower than it looks, and saying so is the point:
# whoever can delete the manifest has a shell, and a shell could already write
# the hook without any of this seeing it (decision 11). It closes the case where
# the manifest is absent for an ordinary reason — a clone that never committed
# it — and leaves a repository in that state as protected as one that did.
#
# A closed set for the same reason as above: these are DAW's own adapters, not a
# guess about your project. `scripts/verify_install.sh` holds it to what the
# adapters actually declare.
PROTECTED_WIRING_DIRS = (
    ".claude/hooks/", ".codex/hooks/daw/", ".cursor/hooks/daw/",
    ".gemini/hooks/daw/", ".github/hooks/", ".opencode/plugins/",
)
INSTALL_MANIFEST = ".daw-installed.json"


def _manifest_paths(root):
    """Every file the installer put in this repo, from `.daw-installed.json`.

    The manifest was written at install time, listed each file with its sha256,
    and nothing at runtime had ever opened it. It is the only thing that knows
    which of `.claude/hooks/*.sh` is DAW's gate and which is the user's own hook,
    so it is what makes the refusal below precise instead of a blanket ban on a
    directory the user also lives in.
    """
    out = set()
    try:
        with open(os.path.join(root, INSTALL_MANIFEST), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    for key in data:
        # "claude:.claude/hooks/enforce.sh" — the tool, then the path.
        rel = key.split(":", 1)[1] if ":" in key else key
        if isinstance(rel, str) and rel:
            out.add(rel.replace(os.sep, "/"))
    return out


def enforcement_write_denied(target, root, phase=None):
    """A write to the machinery that does the enforcing. Refused in EVERY phase.

    This existed only inside `source_write_denied`, which returns early for CODE
    and CLOSEOUT — so the protection covered exactly the phases where the agent
    cannot write anything anyway, and stood down in the one where it works. In
    CODE the agent could rewrite `.daw/rules/transition-graph.json` to add an
    edge, rewrite `validate-transition.py` itself, replace the tool's hook script
    with `exit 0`, or simply write its own receipt into `.daw-sessions/` and open
    all six receipt gates with a touch. Measured, end to end, on a real install:
    a FEATURE closed having never claimed tests, sast, verify, commit or pr, with
    both hooks green.

    What this does NOT reach is the shell (`docs/RATIONALE.md` decision 11): a
    `printf > .daw/...` is not a tool call with a path in it. That is why the
    manifest also carries a hash, and why the boot reports drift — prevention
    where a path is visible, detection where it is not. Said plainly rather than
    implied, because a guard whose scope is unstated gets read as total.
    """
    if _outside_repo(target, root):
        return None
    rel = os.path.relpath(target, root).replace(os.sep, "/")
    what = None
    if rel == PROJECT_CONFIG:
        if phase == IDLE:
            return None
        return (
            f"`{rel}` is this project's DAW settings, and they decide which rules the running "
            f"ticket is held to, so they are written at IDLE only (the pipeline is in "
            f"{phase or 'an unknown phase'}). Finish or pause the ticket, then change them."
        )
    if rel == INSTALL_MANIFEST:
        what = "the record of what DAW installed"
    elif any(rel.startswith(p) for p in PROTECTED_PREFIXES):
        what = "part of DAW itself"
    elif rel in PROTECTED_FILES:
        what = "what wires DAW's gates into this tool"
    elif any(rel.startswith(p) for p in PROTECTED_WIRING_DIRS):
        what = "where DAW's hooks are installed for this tool"
    elif rel in _manifest_paths(root):
        what = "a file DAW installed, and the wiring that makes the gates run"
    if what is None:
        return None
    return (
        f"`{rel}` is {what}, and no phase writes it. A pipeline that can edit the rules that "
        "stop it is not enforcing anything — this is the one refusal that holds in CODE too. "
        "To change how DAW is installed here, run `install.sh` (or `uninstall`) yourself, "
        "outside the ticket; to change your own settings in that file, do it between tickets."
    )


def source_write_denied(target, root, phase):
    """Is this write product source, in a phase that forbids it?

    `target` and `root` must already be realpath-resolved. Returns the reason to
    refuse, or None to allow.
    """
    if phase not in NO_SOURCE_PHASES:
        return None

    if _outside_repo(target, root):
        return None                                  # outside the repo, not ours
    rel = os.path.relpath(target, root).replace(os.sep, "/")

    head = rel.split("/", 1)[0]
    if head in ALLOWED_WIRING_DIRS:
        return None
    if rel in ALLOWED_ROOT_FILES:
        return None
    if rel == PROJECT_CONFIG and phase == IDLE:
        return None
    if any(rel.startswith(pre) for pre in ALLOWED_DIR_PREFIXES):
        return None

    if phase == IDLE:
        # From IDLE there is no phase to finish and no ticket to finish it for,
        # so the two real answers are: start one, or say out loud that you are
        # not going to.
        # Without the recipe for the unenforced tier.
        #
        # This message used to carry it: `--to CLASSIFY --tier FREE` and then
        # `--to FREE`. Measured with a live model — it read the refusal, took
        # those two steps on its own, and wrote the file. It obeyed both
        # halves of the same message: the block and the way around it.
        #
        # Working without the pipeline is the USER's decision, and that was
        # FREE's premise from the day it was added. Offering it to the model
        # inside the refusal turns it into the model's decision, which is the
        # opposite. The tier still exists, `classify.instructions.md` still
        # teaches when it applies, and the path stays open — for whoever asks.
        unlock = ("Nothing is open here: classify the work with `--to CLASSIFY`, and the tier "
                  "decides what it owes before CODE. If the user does not want a pipeline for "
                  "this at all, that is theirs to say — ASK them, and classify with the tier "
                  "they name. It is not a step you take on your own to get past this. ")
    else:
        unlock = ("Finish this phase and take the transition — its gates are what unlock CODE, "
                  "which is the phase that writes source. " if phase != "CODE" else "")
    return (
        f"the {phase} phase does not write product source, and `{rel}` is not one of its "
        f"artifacts. This is the pipeline's core promise being kept: no approved spec, no code. "
        f"{unlock}If this file IS an artifact of this phase, it belongs under docs/."
    )


# ── What keeps the short lane short ───────────────────────────────────────────
#
# QUICK-FIX is the tier that skips PLAN and VERIFY: nothing threat-models it and
# nothing verifies it afterwards. That is only honest while the change stays
# small, so the tier carries a ceiling — and the ceiling is the METHOD's. The
# tier is a field in the state and the limit is a line in the rules; neither is a
# fact about any tool. Decided in one adapter's hook it held for that adapter
# alone, and the same ticket was refused or waved through depending on which
# agent happened to be open.
QUICKFIX_LOC_LIMIT = 10

# Deliberately wide. A QUICK-FIX is ten lines, so the cost of stopping one that
# did not need stopping is classifying it again as a BUG; the cost of missing one is
# an unreviewed change to the code that decides who gets in.
QUICKFIX_SENSITIVE = (
    "*auth*", "*guard*", "*middleware*", "*/api/*", "*payments*", "*secret*",
    "*credential*", "*.env", "*.env.*", "*/routes/*", "*/migrations/*",
    "*schema*", "*.sql",
)

QUICKFIX_ESCALATE = (
    'This is no longer a QUICK-FIX: close the ticket with an abandon (a history entry to IDLE '
    'with action="abandon: escalated to BUG") and classify it again as a BUG (or a TASK or a '
    'DOC, when nothing is broken). '
    "Escalating means a new ticket, a new branch and a root cause analysis — it is not a step "
    "backwards inside the same flow."
)


def _branch_insertions(root):
    """Lines this branch adds over its base, or None when it has none to
    compare with. Raises `ask.CouldNotAsk` when git cannot say.

    The base is DETECTED, never assumed: hardcoding `main` made the whole ceiling
    fail open on every repo whose trunk is named something else — git errored,
    the count read zero, and a diff of any size passed. `docs/daw/` is excluded
    because each phase commits its own artifacts, so the fix-brief lands on the
    branch before the code does, and counting it spends the budget on paperwork.
    """
    branch = ask.branch(root)
    if not branch:
        return None                              # detached head: nothing to compare
    named = ask.default_branch(root, timeout=10)
    if named == branch:
        return None
    # The trunk as it is here: the local branch, else origin's as last fetched.
    base = next((ref for name in ([named] if named else ["main", "master", "trunk"])
                 for ref in ("refs/heads/" + name, "refs/remotes/origin/" + name)
                 if ask.commit(root, ref, timeout=10) is not None), None)
    if not base or base == "refs/heads/" + branch or ask.head(root, timeout=10) is None:
        return None
    stat = ask.git(root, "diff", f"{base}...refs/heads/{branch}", "--shortstat",
                   "--", ".", ":(exclude)docs/daw/", timeout=10).out
    m = re.search(r"(\d+) insertion", stat)
    return int(m.group(1)) if m else 0


def quickfix_scope_denied(target, root, state):
    """Is this write outside what a QUICK-FIX is allowed to be?

    `target` and `root` must already be realpath-resolved. Returns the reason to
    refuse, or None to allow. Only bites on the QUICK-FIX tier.
    """
    if (state.get("tier") or "") != "QUICK-FIX":
        return None

    if _outside_repo(target, root):
        return None                                  # outside the repo, not ours
    rel = os.path.relpath(target, root).replace(os.sep, "/")
    if rel.startswith("docs/"):
        return None                                  # artifacts, not the code being changed

    # Lowercased on both sides. The patterns are written lowercase and the list
    # calls itself deliberately wide, but `fnmatch` is case-sensitive on Linux —
    # so `app/Http/Middleware/`, `src/API/`, `db/Migrations/` and `.SQL` walked
    # straight past a guard whose whole design is to stop them. The convention
    # that capitalises directories is the norm in several ecosystems, which is
    # to say the guard was widest exactly where it was least likely to bite.
    probe = "/" + rel.lower()
    for pattern in QUICKFIX_SENSITIVE:
        if fnmatch.fnmatch(probe, pattern):
            return (f"`{rel}` is security-sensitive, and QUICK-FIX is the lane that skips both "
                    f"the threat model and verification. {QUICKFIX_ESCALATE}")

    loc = _branch_insertions(root)
    if loc is not None and loc > QUICKFIX_LOC_LIMIT:
        return (f"this branch has grown to {loc} added lines of code, over the QUICK-FIX limit "
                f"of {QUICKFIX_LOC_LIMIT}. {QUICKFIX_ESCALATE}")
    return None


def red_receipt_missing(target, root, state):
    """A write to a production file of the block in progress before its red
    receipt exists (#114). Returns the reason to refuse, or None to allow.

    In CODE, with `tests.local.command` set, the block in progress
    (`daw_tests.block_in_progress`: the journal's last `block` record) owns the
    files its spec lists, and those that do not match `tests.local.paths` are
    production. Writing one waits for `daw test red <N>` to have shown the
    block's tests exist and fail, witnessed in the journal. A `skipped` receipt
    (the command could not start) is let through with a notice, unless
    `tests.local.required` is true. The hook only READS here; running the tests
    is the CLI's job.
    """
    if (state.get("phase") or IDLE) != "CODE":
        return None
    ticket = (state.get("ticket") or "").strip()
    if not ticket or _outside_repo(target, root):
        return None
    daw_tests = _daw_module("daw_tests")
    try:
        local = daw_tests.settings(root)
    except daw_tests.daw_config.Invalid:
        return None      # an unreadable config is refused where the config is read
    if local is None:
        return None
    rel = os.path.relpath(target, root).replace(os.sep, "/")
    paths = local.get("paths") or []
    number = daw_tests.block_in_progress(root, state)
    if number is None:
        return None
    try:
        block = daw_tests.find_block(daw_tests.read_blocks(root, ticket), number)
    except daw_tests.Refused:
        return None
    if rel not in daw_tests.production_files(block, paths):
        return None
    got = daw_tests.read_receipt(root, ticket, "red", number)
    earn = "`python3 .daw/scripts/daw.py test red %d`" % number
    if got is None:
        return ("`%s` is a production file of Block %d, and Block %d has no red receipt yet. "
                "Write the block's Required tests first, then run %s: it runs them with "
                "`tests.local.command` and records that each exists and fails. A receipt "
                "written by hand is not one: the journal witnesses the runs."
                % (rel, number, number, earn))
    if got.get("result") == "skipped":
        if daw_tests.required(root):
            return ("`%s` is a production file of Block %d, and its red receipt says the "
                    "tests were skipped (%s). `tests.local.required` is true, so a skipped run "
                    "proves nothing: make the command start, then run %s again."
                    % (rel, number, got.get("reason") or "the command could not start", earn))
        print("DAW notice: Block %d's red receipt says its tests were skipped (%s); the write "
              "goes on, not proven." % (number, got.get("reason") or "the command could not "
                                                                     "start"), file=sys.stderr)
        return None
    if got.get("result") != "red":
        return ("`%s` is a production file of Block %d, and its red receipt does not record a "
                "red run. Run %s." % (rel, number, earn))
    return None


# The artifacts a standing gate rests on, and the phase that owns each. The
# graph already clears these gates on the way back — `CODE->PLAN` clears `spec`
# and `threat` — so the seal and the release are the same fact read twice.
SEALED_BY_GATE = (
    ("spec", "PLAN", "docs/daw/specs/spec-{ticket}.md"),
    ("threat", "PLAN", "docs/daw/security/threat-{ticket}.md"),
)


def sealed_artifact_denied(target, root, state):
    """Is this a write to an artifact whose gate is already standing?

    `target` and `root` must already be realpath-resolved. Returns the reason to
    refuse, or None to allow.

    A gate is a claim about a document a human approved. Round 6 measured what
    happens while the document stays writable underneath it: CODE found a real
    error in the spec, said it would "leave it recorded in VERIFY" — a place
    that does not exist — and moved on. The gap survived to the end of the
    ticket. Editing it in place would have been worse: the spec would have
    changed shape under a `spec` gate nobody re-earned, which is the laundering
    the graph's `clears` was written to stop, arriving by another door.
    Correcting the spec is not forbidden; correcting it HERE is. The way is the
    edge that already exists, and it costs the approval it should cost.
    """
    ticket = (state.get("ticket") or "").strip()
    if not ticket:
        return None                                  # no ticket, no artifact of its own
    if _outside_repo(target, root):
        return None
    gates = state.get("gates") or {}
    rel = os.path.relpath(target, root).replace(os.sep, "/")
    phase = state.get("phase", IDLE)
    for gate, owner, template in SEALED_BY_GATE:
        if not gates.get(gate):
            continue                                 # not earned yet — this is where it is written
        if rel.lower() != template.format(ticket=ticket).lower():
            continue
        return (f"`{rel}` is what the `{gate}` gate was earned on, and that gate is standing. "
                f"{phase} does not rewrite an approved artifact — a document that changes shape "
                f"under a gate nobody re-earned is exactly what the pipeline promises cannot "
                f"happen. If it is wrong, it is wrong for everyone downstream: go back to "
                f"{owner} (the {phase}→{owner} edge is in the graph and clears `{gate}`), fix it "
                f"there, re-validate, and re-earn the gate. Say out loud that you are going back "
                f"and why, so the approval that follows is read as the re-approval it is.")


# ── The two decisions, in one place each ──────────────────────────────────────
#
# Everything above is machinery; these two functions are the policy. They exist
# so that the CLI below and daw/scripts/hook-gate.py — which is what the six
# tools actually run — cannot drift apart. They did: the caller had to opt into
# `max_appended`, and hook-gate did not, so one Write could declare the whole
# pipeline on every tool while this file's own CLI refused it.
#
# Both return None to allow, or a human-readable reason to refuse.

# ── What a gate rests on ─────────────────────────────────────────────────────
#
# `validate()` asks whether a gate is claimed. That is a question about the state
# and nothing else, which is why it stays a pure function the suite can drive
# with synthetic runs. This asks the other question — whether anything outside
# the model backs the claim — and it needs the repository, so it lives out here
# where the root is known.
#
# All eight gates have an answer, and they are not the same answer — which is the
# distinction this comment used to get wrong. It said five, and named `tests`,
# `sast` and `pr` as claims nothing could confirm, sixty lines above the handlers
# that confirm them.
#
#   six of them  resolve a content-hashed receipt over the document the phase
#                produced, so what is attested is that the DOCUMENT is complete —
#                never that the work it describes was done. DAW does not scan
#                your code, and runs your tests only through `tests.local`
#                (`daw test red|green`, read by `red_receipt_missing` and F-VER-07).
#   `commit`     asks git.
#   `pr`         asks the forge, through `forge.py`: `gh` on GitHub, `az` on
#                Azure DevOps.
#
# A question that could not be asked is no evidence (#236): the gate refuses,
# naming it, whichever of the eight it is.
#
# That split is a decision rather than an unfinished job, and `docs/RATIONALE.md`
# decision 16 has the table.


def _proof_journal(root, ticket=None):
    """The journal a receipt of `ticket` is recorded in: the ticket's own
    `journal.jsonl` when its proof is its folder (#103), the root's otherwise."""
    return daw_state.ticket_journal_path(root, daw_state.proof_ticket_for(root, ticket))


def _proof_journal_lines(root, ticket=None):
    """Every well-formed object in that journal, unscoped: a receipt record
    names the file it was written for, not always a ticket."""
    return _read_journal_file(_proof_journal(root, ticket))


def _receipt_witnesses(state_path_root, ticket=None):
    """The receipts the journal records a validator as having written.

    Returns None when there is no journal AND no run — "unknown", never "empty".
    Without a journal there is nothing to have recorded anything, and refusing on
    that basis would refuse a repo where DAW has simply never run.

    A repo whose STATE already holds transitions is not that repo. There, a
    missing journal is a journal that was removed, and `rm .daw-journal.jsonl`
    was the whole bypass: with the witness unknown, a receipt written by hand
    opened its gate, in one command, on a run that was already under way. The
    docstring of `read_gates_snapshot` promises that removing the journal makes
    post mode STRICTER; this is that promise reaching the receipts. The cost is
    re-running the validators that earned them, which is the same cost the
    upgrade path already pays, and the refusal says so.

    Where there IS a journal, the answer is the set, even when it is empty. A
    repo upgrading mid-run therefore has to re-run its validators, and the
    refusal says so; that is a minute of work, and the alternative is a hatch
    that stays open forever because somebody might once have needed it.
    """
    proof = daw_state.proof_ticket_for(state_path_root, ticket)
    if not os.path.exists(_proof_journal(state_path_root, ticket)):
        # A ticket's folder that holds a state with history and no journal
        # had its journal removed: "removed", never "unknown" (#103).
        state_file = (daw_state.ticket_path(state_path_root, proof) if proof
                      else daw_state.state_path(state_path_root))
        try:
            with open(state_file, encoding="utf-8") as fh:
                started = bool((json.load(fh) or {}).get("history"))
        except (OSError, ValueError, AttributeError):
            return None
        return set() if started else None
    entries = _proof_journal_lines(state_path_root, ticket)
    names = {e.get("name") for e in entries
             if isinstance(e, dict) and e.get("record") == "receipt"}
    names.discard(None)
    return names


def _receipts_dir(root, ticket=None):
    """Where the receipts of `ticket` are: its folder's `receipts/` (#103), or
    `.daw-sessions/` for a legacy ticket and outside a ticket."""
    return daw_state.receipts_dir(root, daw_state.proof_ticket_for(root, ticket))


def _receipt_unwitnessed(root, marker_name, ticket=None):
    """A receipt on disk that no validator is recorded as having written.

    The pre-write hook refuses a Write to `.daw-sessions/`, in every phase. A
    shell is not a tool call with a path in it, so `printf > .daw-sessions/
    prd-validated-abc123` still reaches the disk — and a receipt is just a file,
    indistinguishable from an earned one by looking at it. What distinguishes
    them is that an earned one was written by `validate_*.py`, which now says so
    in the journal.

    This does not make forgery impossible: the same shell can write both files.
    It makes it two coordinated writes instead of one, and leaves the second in a
    record that outlives deleting the state. `docs/RATIONALE.md` decision 11 is
    the honest version of what a local guard can and cannot promise.
    """
    witnessed = _receipt_witnesses(root, ticket)
    if witnessed is None or marker_name in witnessed:
        return None
    where = os.path.relpath(os.path.join(_receipts_dir(root, ticket), marker_name),
                            root).replace(os.sep, "/")
    return ("`%s` is on disk and no validator is recorded as having written it. "
            "A receipt is written by `validate_*.py` when it PASSES, and writing one by hand "
            "attests to a validation that did not happen. Run the validator for this document. "
            "(If DAW was upgraded mid-ticket, receipts earned before the upgrade carry no record "
            "either — re-running the validator is the whole fix.)" % where)


def _receipt_spent(root, gate, marker_name, ticket=None):
    """Was this receipt earned BEFORE the corrective loop took the gate back?

    The journal is ordered, so the question is a comparison of positions: the
    last line recording `gate` as spent, against the line recording this receipt
    as written. A receipt that predates the spending attests to work done before
    the code changed.

    Returns None when there is no journal to read — the same "unknown, never
    empty" rule the witness check uses, for the same reason.
    """
    entries = _proof_journal_lines(root, ticket)
    if not entries:
        return None
    spent_at = written_at = None
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        if entry.get("record") == "spent" and gate in (entry.get("gates") or []):
            # The spending names its ticket, and the comparison has to too: the
            # last `spent` used to be read globally, so a CLOSED ticket's receipts
            # started reading as spent the moment a LATER ticket's corrective
            # loop touched the same gate (measured: FEAT-001a's spec receipt,
            # under FEAT-001b's loop). A record without a ticket stays binding —
            # unknown is never an exemption.
            if ticket is None or entry.get("ticket") in (None, ticket):
                spent_at = i
        elif entry.get("record") == "receipt" and entry.get("name") == marker_name:
            written_at = i
    if spent_at is None:
        return None
    if written_at is not None and written_at > spent_at:
        return None
    return ("the %s gate was cleared by a corrective loop after this receipt was written, so the "
            "receipt attests to a run from before the code changed. A test or SAST report is a "
            "report ABOUT the code, and its own bytes do not change when the code does — which is "
            "why re-running it is the only thing that can say the fix holds. Run the validator "
            "again and claim the gate with the new receipt." % gate)


# Where each receipt gate's artifact lives and which validator earns it: the
# receipt's prefix, the validator, and the places looked in, in order, as
# `(subdir of docs/daw, stem)` for `docs/daw/<subdir>/<stem>-<ticket>.md`. The
# define gate reads its `rca-` document under `specs/` for a FIX; a FEATURE
# classified with `what: openspec` defines an OpenSpec change instead
# (`_define_change`). One table, read by the gates below and by `daw verify`
# (#105), so the two cannot look in different places.
RECEIPT_ARTIFACTS = {
    "define": {"receipt": "prd", "script": "validate_prd.py",
               "places": (("prd", "prd"), ("prd", "fix"), ("specs", "rca"))},
    "spec": {"receipt": "spec", "script": "validate_spec.py",
             "places": (("specs", "spec"), ("specs", "fix"))},
    "threat": {"receipt": "threat", "script": "validate_threat.py",
               "places": (("security", "threat"),)},
    "tests": {"receipt": "tests", "script": "validate_tests.py",
              "places": (("reports", "tests"),)},
    "sast": {"receipt": "sast", "script": "validate_sast.py",
             "places": (("security", "sast"),)},
    "verify": {"receipt": "verify", "script": "validate_verify.py",
               "places": (("reports", "verify"),)},
}


def _artifact_row(gate, subdir=None):
    """`(receipt, subdir, stems, script)` of `gate` from the table, the
    places under one `subdir` (the define gate has two)."""
    row = RECEIPT_ARTIFACTS[gate]
    places = [p for p in row["places"] if subdir is None or p[0] == subdir]
    return row["receipt"], places[0][0], tuple(stem for _, stem in places), row["script"]


# Set by `daw verify` (#105) and by nothing else: it re-runs SAST's validator
# against the day it is asked on, so an expired suppression fails there, and a
# receipt earned on an earlier day is not one that day already judged. The
# gates, run in a session, leave it False and ask for today's receipt.
ASOF_RECHECKED = False


def _receipt_missing(root, state, gate, receipt, subdir, stems, script, artifact,
                     sealer=None, path=None, sealed_note=None):
    """One gate, one artifact, one receipt naming that artifact's CURRENT bytes.

    Content-hashed on purpose. A receipt keyed on the filename would go on
    attesting to a document that has since been rewritten — which is the same
    claim-without-evidence in a file, and harder to notice.

    **A missing artifact is a refusal, not a pass.** It used to return None here
    — "no artifact on disk means no claim to check" — and that sentence is false
    at every call site: this function is reached ONLY for gates being claimed
    (`decide_pre` passes `_gates_newly_claimed`, `decide_post` passes what the
    landed edges require, `transition.py` passes `--gate`). The claim has already
    been made by the time we look. Measured on a real install: a FEATURE walked
    IDLE→CLOSEOUT with **no PRD, no spec, no threat model, no test report, no
    SAST report and no verdict**, six gates true, both hooks green, nothing on
    disk at all. Six of the eight gates were decoration whenever the document
    simply did not exist — which is the easiest state in the world to be in.

    Unreadable is a refusal too, for the same reason: one stray non-UTF-8 byte in
    the document turned the refusal into a pass.

    This is the table decision 16 promised — adding a gate is a row here plus a
    validator that writes the receipt, not new machinery.
    """
    ticket = state.get("ticket")
    if not ticket:
        return None
    tried = ["docs/daw/%s/%s-%s.md" % (subdir, stem, ticket) for stem in stems]
    for stem, rel in zip(stems, tried if path is None else ()):
        cand = os.path.join(root, "docs", "daw", subdir, "%s-%s.md" % (stem, ticket))
        if os.path.isfile(cand):
            path = cand
            break
    if path is None:
        where = tried[0] if len(tried) == 1 else " or ".join("`%s`" % t for t in tried)
        return ("the %s gate is being claimed for ticket %s and there is no %s to claim it for. "
                "Expected %s. Write it, then run `python3 .daw/scripts/%s <file> --tier <tier>` — "
                "a PASSED run writes the receipt this gate reads."
                % (gate, ticket, artifact, where if len(tried) > 1 else "`%s`" % where, script))
    try:
        # TEXT mode, exactly as every validator reads it before hashing. Reading
        # the raw bytes here and text there disagrees on one thing and only one:
        # `\r\n`. A report authored on Windows — routine under WSL — hashed one
        # way for the validator and another for this gate, so a PASSED run wrote
        # a receipt under a digest the gate never looks for and the refusal said
        # "validate it again". There is no way out of that loop by validating
        # again, which makes it the worst shape a refusal can have.
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        # Also a refusal. A document nothing can read is a document no receipt
        # can name, and returning None here meant one stray non-UTF-8 byte
        # converted the gate from enforced to decorative.
        return ("the %s gate needs to read %s and could not (%s). A receipt names the bytes of a "
                "document; a document that cannot be decoded as UTF-8 has none this can check. "
                "Fix the file's encoding and validate it again."
                % (gate, os.path.relpath(path, root), type(exc).__name__))
    # What the receipt covers beyond the document's own bytes, if anything — the
    # spec's OpenSpec change. Computed by the same function the validator used.
    if sealer is not None:
        text, why = sealer(path, text, root)
        if why:
            return ("the %s gate cannot seal what %s names: %s. Fix it and validate again: "
                    "`python3 .daw/scripts/%s %s --tier <tier>`."
                    % (gate, os.path.relpath(path, root), why, script,
                       os.path.relpath(path, root)))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    marker = os.path.join(_receipts_dir(root, ticket), "%s-validated-%s" % (receipt, digest))
    if os.path.exists(marker):
        # And it has to be a receipt for THIS artifact. The digest is of the
        # content alone, so two tickets whose documents are byte-identical —
        # a template filled in the same way twice, which is what a split
        # produces — shared one receipt: validate `a`, copy it to `b`, and
        # `b`'s gate opened having never been validated. The receipt records
        # the filename it was written for; nothing had ever read it back.
        try:
            with open(marker, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except OSError:
            lines = []
        named = lines[0].strip() if lines else ""
        # …and it has to be a receipt earned under the rules THIS ticket is
        # being held to. The tier selects which rules a validator runs, and no
        # validator recorded which one it was asked for: the same bytes that
        # FAILED as a FEATURE PASSED as a QUICK-FIX and wrote a receipt this
        # gate could not tell apart. The state's tier is the authority — the
        # receipt's prefix is not, because the define gate reads an `rca-`
        # document for tier FIX, so prefix and tier legitimately differ.
        #
        # A receipt with no tier line was written before validators recorded it.
        # Refusing those would strand every ticket mid-flight on upgrade, for a
        # document that really was validated, so they are accepted as they were.
        stamped = next((ln.split(":", 1)[1].strip() for ln in lines[1:]
                        if ln.split(":", 1)[0].strip().lower() == "tier" and ":" in ln), "")
        if stamped and state.get("tier") and stamped != state.get("tier"):
            return ("the %s gate has a receipt for %s, but it was validated under `--tier %s` "
                    "while this ticket is tier %s. The tier decides which rules run, so that "
                    "receipt does not say this document passes the rules this ticket is held "
                    "to. Run `python3 .daw/scripts/%s %s --tier %s`."
                    % (gate, os.path.relpath(path, root), stamped, state.get("tier"),
                       script, os.path.relpath(path, root), state.get("tier")))
        # …and under the clock this ticket is actually running on. `--today` is
        # the caller's to choose, and it decides whether a suppression has
        # expired: the same SAST report passed with suppressions six months
        # lapsed by naming a day they were fresh, and wrote a receipt no gate
        # could tell from one earned this morning. So the day is on the receipt,
        # and a receipt earned against some other day is refused — re-running
        # the validator costs seconds and answers the question honestly.
        #
        # Only SAST records one, and a receipt without the line is one written
        # before this existed: accepted, for the same reason the tier line is.
        asof = next((ln.split(":", 1)[1].strip() for ln in lines[1:]
                     if ln.split(":", 1)[0].strip().lower() == "asof" and ":" in ln), "")
        today = datetime.date.today().isoformat()
        if asof and asof != today and not ASOF_RECHECKED:
            return ("the %s gate has a receipt for %s, but it was earned against the date %s and "
                    "today is %s. That date decides which suppressions have expired, so the "
                    "receipt does not say this report passes as of today. Run `python3 "
                    ".daw/scripts/%s %s --tier %s`."
                    % (gate, os.path.relpath(path, root), asof, today, script,
                       os.path.relpath(path, root), state.get("tier") or "<tier>"))
        if not named or named == os.path.basename(path):
            unwitnessed = _receipt_unwitnessed(root, os.path.basename(marker), ticket)
            if unwitnessed:
                return unwitnessed
            return _receipt_spent(root, gate, os.path.basename(marker),
                                  ticket=state.get("ticket"))
    rel = os.path.relpath(path, root)
    # No "DAW: " here. Every caller prefixes this reason with its own wording —
    # `DAW blocked this write:`, `daw-transition:`, `DAW:` — and a prefix baked
    # into the reason arrives doubled at whichever caller did not know to strip
    # it. One did, one did not, and the user read `DAW blocked this write: DAW:`.
    sealed_too = (" — or the OpenSpec change it names, which its receipt seals with it, "
                  "so the approval was dropped" if sealer is not None and "\0" in text else "")
    if sealed_note:
        sealed_too = sealed_note
    return ("the %s gate needs a validation receipt for %s and there is none for its "
            "current content. Run `python3 .daw/scripts/%s %s --tier <tier>` — a "
            "PASSED run writes the receipt. If the %s changed after validating%s, validate "
            "again." % (gate, rel, script, rel, artifact, sealed_too))


def _prd_receipt_missing(root, state):
    """The define gate. The receipt file is `prd-validated-…` and not
    `define-validated-…` because it shipped first: renaming it would invalidate
    every receipt already on disk in every repository running DAW."""
    # Three names, because DEFINE produces three documents depending on the tier
    # and the gate has to look for the one that phase actually writes:
    #   FEATURE  docs/daw/prd/prd-<ticket>.md    the PRD
    #   QUICK-FIX docs/daw/prd/fix-<ticket>.md   the four-section fix brief
    #   FIX      docs/daw/specs/rca-<ticket>.md  the root cause analysis
    # It looked only for `prd-`, which was invisible while a missing document
    # counted as no claim — and became a wall the moment that stopped being true:
    # neither QUICK-FIX nor FIX could leave DEFINE at all. Measured on a clean
    # install, following the skills' own instructions to the letter.
    # A new FIX or QUICK-FIX (`specs: "daw"`, #211) says in that document what
    # it does to what is described. A FIX that alters it has a change too, which
    # its RCA's receipt seals; a QUICK-FIX has none, and no change opens its gate.
    # A type is asked for the document of the tier whose rules judge it (#259):
    # a BUG for its RCA, a FEAT, a DOC and a TASK for their change.
    new_fix, rules = state.get("specs") == "daw", rules_tier(state.get("tier") or "")
    if rules == "FIX":
        return _receipt_missing(root, state, "define", *_artifact_row("define", "specs"),
                                "root cause analysis",
                                sealer=_fix_sealer(state.get("ticket")) if new_fix else None)
    if new_fix and rules == "QUICK-FIX":
        receipt, subdir, _stems, script = _artifact_row("define", "prd")
        return _receipt_missing(root, state, "define", receipt, subdir, ("fix",), script,
                                "fix-brief")
    # A FEATURE whose DEFINE wrote an OpenSpec change instead of a PRD: the
    # receipt seals every file of the change (`daw_receipt.change_defined`, the
    # one definition the validator hashes too), so an edit to any of them —
    # the proposal or a capability's spec — drops the gate until the change is
    # validated again; only the TEST lines PLAN adds to a scenario do not.
    # For a ticket classified with `what: openspec` the change is the only what:
    # a PRD beside it opens nothing. A ticket with no `what` was classified
    # before, and there a PRD on disk wins, as it always did.
    ticket = state.get("ticket")
    try:
        what = _daw_module("daw_receipt").what_of_state(state)
    except ImportError:
        return ("the define gate cannot tell which method ticket %s was classified under: "
                "daw_receipt.py could not be loaded." % ticket)
    if what not in (None, "openspec"):
        return ("the define gate cannot tell which method ticket %s was classified under: its "
                "`what` is %r, and the helper writes only \"openspec\"." % (ticket, state.get("what")))
    new_ticket = what == "openspec" and (rules or "FEATURE") == "FEATURE"
    if new_ticket and ticket and _define_change(root, ticket) is None:
        prd = os.path.join(root, "docs", "daw", "prd", "prd-%s.md" % ticket)
        return ("the define gate is being claimed for ticket %s, classified with `what: openspec`, "
                "and it has no OpenSpec change. Its what is the change "
                "`openspec/changes/%s-<name>/`, written as `daw-create-prd` says%s; then run "
                "`python3 .daw/scripts/validate_prd.py openspec/changes/%s-<name> --tier %s`."
                % (ticket, ticket.lower(),
                   " (the PRD at docs/daw/prd/prd-%s.md is the legacy format and opens nothing "
                   "for this ticket)" % ticket if os.path.isfile(prd) else "", ticket.lower(),
                   state.get("tier") or "FEATURE"))
    if ticket and (new_ticket or not any(
            os.path.isfile(os.path.join(root, "docs", "daw", "prd", "%s-%s.md" % (stem, ticket)))
            for stem in ("prd", "fix"))):
        found = _define_change(root, ticket)
        if found is not None:
            change, why = found
            if why:
                return ("the define gate cannot tell which OpenSpec change is ticket %s's: %s."
                        % (ticket, why))
            proposal = os.path.join(
                root, *_daw_module("daw_change").change_folder(root, change).split("/"),
                "proposal.md")

            def _seal(_path, _text, _root, _change=change):
                try:
                    return _daw_module("daw_receipt").change_defined(_root, _change), None
                except ImportError:
                    return _text, "daw_receipt.py, which seals the change, could not be loaded"
                except ValueError as exc:   # SealError
                    return _text, str(exc)

            if not os.path.isfile(proposal):
                return ("the define gate is being claimed for ticket %s and its OpenSpec change "
                        "%s has no proposal.md. Write it as `daw-create-prd` says, then run "
                        "`python3 .daw/scripts/validate_prd.py %s --tier <tier>`."
                        % (ticket, change, change))
            receipt, subdir, _stems, script = _artifact_row("define", "prd")
            return _receipt_missing(
                root, state, "define", receipt, subdir, ("prd",), script,
                "OpenSpec change", sealer=_seal, path=proposal,
                sealed_note=" — any file of %s, which the receipt seals whole, so the approval "
                            "was dropped" % change)
    return _receipt_missing(root, state, "define", *_artifact_row("define", "prd"), "PRD")


def _fix_sealer(ticket):
    """What the define receipt of a new FIX covers: its RCA, and the ticket's
    change when it has one (`daw_receipt.fix_defined`, which the validator
    hashes too)."""
    def seal(_path, text, root):
        change, why = _define_change(root, ticket) or (None, None)
        if why:
            return text, why
        try:
            return _daw_module("daw_receipt").fix_defined(root, text, change), None
        except ImportError:
            return text, "daw_receipt.py, which seals the change, could not be loaded"
        except ValueError as exc:   # SealError
            return text, str(exc)
    return seal


def _daw_module(name):
    """A sibling module of this script (`daw_receipt`, `daw_change`)."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    return importlib.import_module(name)


def _define_change(root, ticket):
    """`(change, why_not)` for the ticket's OpenSpec change, or None when it has
    none. Two changes for one ticket, or one both open and archived, come back
    with the reason, never a pick;
    a module that cannot be loaded while a change folder exists fails closed."""
    try:
        daw_change = _daw_module("daw_change")
    except ImportError:
        base = os.path.join(root, "openspec", "changes")
        prefix = ticket.lower() + "-"
        if os.path.isdir(base) and any(n.startswith(prefix) for n in os.listdir(base)):
            return "openspec/changes/%s*" % prefix, "daw_change.py could not be loaded"
        return None
    try:
        change = daw_change.find_change(root, ticket)
        if change:
            daw_change.change_folder(root, change)
    except daw_change.ChangeError as why:
        return "openspec/changes", str(why)
    return (change, None) if change else None


def _spec_receipt_missing(root, state):
    """The spec gate. `spec-` for FEATURE, `fix-` for FIX — the two names the
    PLAN phase emits. The tier is not consulted, so a mislabelled state cannot
    aim the check at the file that happens to be absent."""
    return _receipt_missing(root, state, "spec", *_artifact_row("spec"), "spec",
                            sealer=_spec_sealed)


def _spec_sealed(path, text, root):
    """The spec's text and the OpenSpec change it names, as `(text, why_not)`.

    `daw_receipt.sealed_text`, the one definition the validator also hashes. It
    goes by what the SPEC names, never by the ticket's `what` or a setting: a
    legacy ticket whose spec named a change keeps that change sealed.
    Fails closed when the module cannot be loaded and the spec names a change.
    """
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import daw_receipt
    except ImportError:
        if "**OpenSpec change:**" in text:
            return text, "daw_receipt.py, which seals the change, could not be loaded"
        return text, None
    try:
        return daw_receipt.sealed_text(path, text, root), None
    except daw_receipt.SealError as why:
        return text, str(why)


def _threat_receipt_missing(root, state):
    """The threat gate. The threat model is a document whose structure the
    catalog names rule by rule, so it can carry the same evidence the PRD does.
    That is not the same as proving the analysis is right — the report says
    which rules a parser answered and which the model judged."""
    return _receipt_missing(root, state, "threat", *_artifact_row("threat"), "threat model")


def _verify_receipt_missing(root, state):
    """The verify gate. VERIFY's artifact is the verdict it wrote, and a verdict
    that no longer matches its own bytes is a verdict about a different run."""
    return _receipt_missing(root, state, "verify", *_artifact_row("verify"),
                            "verification report")


def _commit_evidence_missing(root, state):
    """The commit gate: git is asked, rather than the model.

    Tracked modifications only. Untracked files are the build output, the
    scratch file and the dependency directory of every real repository, and a
    closeout that refuses until the working directory is pristine is a gate
    nobody can satisfy honestly — which is the one thing worse than no gate.
    """
    dirty = ask.git(root, "status", "--porcelain", "--untracked-files=no", timeout=10).out
    # DAW's own folder is not the agent's work (#102): once the pull request is
    # open, transition.py stops committing it, and what it writes after that
    # stays in the working tree on purpose.
    dirty = "\n".join(ln for ln in dirty.splitlines()
                      if not _in_ticket_folder(ln[2:].strip().strip('"')))
    if not dirty:
        return _specs_uncommitted(root, state)
    # `XY PATH`: slice past the status columns, then strip what is left.
    names = [ln[2:].strip() for ln in dirty.splitlines() if ln[2:].strip()][:3]
    more = "" if len(dirty.splitlines()) <= 3 else " (and others)"
    return ("the commit gate says this work is committed, and git reports tracked changes "
            "still in the working tree: %s%s. Commit them, or this ticket closes over work that "
            "only exists on your disk." % (", ".join(names), more))


def _specs_uncommitted(root, state):
    """Anything of `openspec/` a `specs: "daw"` ticket's commit left out (#207).

    Untracked files too: a new capability's description and the archived change
    are new files, and a commit without them closes a ticket whose descriptions
    exist on one disk only."""
    if state.get("specs") != "daw":
        return None
    dirty = ask.git(root, "status", "--porcelain", "--untracked-files=all", "--", "openspec",
                    timeout=10).out
    if not dirty:
        return None
    names = [ln[2:].strip() for ln in dirty.splitlines() if ln[2:].strip()]
    return ("the commit gate says this work is committed, and openspec/ is not: %s%s. What DAW "
            "wrote and staged there on the way into CLOSEOUT, the descriptions and the archived "
            "change, goes in the ticket's own commit; put back what it did not write."
            % (", ".join(names[:3]), "" if len(names) <= 3 else " (and others)"))


def _in_ticket_folder(rel):
    """Is this repo-relative path inside DAW's tickets folder (`daw/tickets/`)?"""
    rel = (rel or "").replace(os.sep, "/").lstrip("./") if rel else ""
    if " -> " in rel:
        rel = rel.split(" -> ", 1)[1]
    return rel == daw_state.TICKETS or rel.startswith(daw_state.TICKETS + "/")


def _is_ticket_record(rel):
    """`daw/tickets/<ID>.md`: a ticket record's path (#106), not a ticket's
    state folder (`daw/tickets/<ID>/`)."""
    parts = (rel or "").replace(os.sep, "/").lstrip("./").split("/")
    return (len(parts) == 3 and "/".join(parts[:2]) == daw_state.TICKETS
            and parts[2].endswith(".md") and parts[2] != ".md")


def ticket_folder_write_denied(target, root):
    """A write by the agent inside `daw/tickets/` (#102). Refused in every phase.

    The folder is DAW's to write — `transition.py --write` is its one writer —
    and the agent's to commit. An edit there is an edit of the state the gates
    read, which no tool call may make.
    """
    if _outside_repo(target, root):
        return None
    rel = os.path.relpath(target, root).replace(os.sep, "/")
    if _is_ticket_record(rel):
        return (
            f"`{rel}` is a ticket record (#106), and `daw new` writes it: the agent never "
            "writes one. A ticket's ID and its record come from "
            "`python3 .daw/scripts/daw.py new --type <TYPE> --title \"<title>\"`, which pushes "
            "the record to the registry branch `daw/tickets`; an existing ticket is named by "
            "its ID."
        )
    if not _in_ticket_folder(rel):
        return None
    # Its receipts, journal and history by name (#103): the proof a clone reads.
    proof = daw_state.daw_only_reason(rel)
    if proof:
        return proof
    return (
        f"`{rel}` is the ticket's state, and DAW writes it: the agent never edits it, as it "
        "never edited the state file before. Move the ticket with "
        "`.daw/scripts/transition.py --write` (`--to`, `--claim` or `--block`; with `--session <id>` "
        "while the ticket is taken), which validates the step and commits the folder."
    )


def _tests_receipt_missing(root, state):
    """The tests gate.

    This receipt does not claim DAW ran the suite. DAW runs it only through
    `tests.local` (`daw test red|green <block>`, #114), whose receipts
    `red_receipt_missing` and F-VER-07 read. What this one attests is the REPORT
    of the model's run: the runner and the exact command named, the
    counts adding up, every failure identified, three coverage numbers against a
    floor quoted from the project rather than chosen by the report, every skip
    explained. `docs/RATIONALE.md` decision 16 records why this receipt is about
    the report, and how #114 added the runs beside it rather than in it.

    What the refusal covered for was the sentence underneath: `tests: true`, on a
    run nobody could reproduce, with no numbers and no names. That is what this
    replaces.
    """
    return _receipt_missing(root, state, "tests", *_artifact_row("tests"), "test report")


def _pr_evidence_missing(root, state):
    """The pr gate: the forge is asked, rather than the model.

    The only gate whose evidence lives outside the repository, and the only one
    the model cannot produce by writing a file — which makes it the strongest of
    the eight when it can be checked at all, and the one that has to be most
    careful about the difference between *no* and *I could not find out*.

    Three states, distinguished rather than blurred:

    - **No remote, or a detached HEAD.** There is no pull request to have.
    - **The forge answers about this branch** (`gh`, or `az` on Azure DevOps,
      through `forge.py`). Open or merged is the claim; anything else is not.
    - **Anything else** — the CLI missing, unauthenticated, offline, rate-limited,
      no default remote in a fork, authenticated to an account without access —
      is NOT a verdict (#236). About a forge DAW knows (`github.com`, Azure
      DevOps, or the one `forge:` names) the gate refuses, saying that it could
      not look and why, never that "the forge has none": that would be a fact
      nobody established. On any other host there is no forge DAW can ask, and
      this falls back to the model's record, and says so.
    """
    if not ask.git(root, "remote", timeout=10).line:
        return None                                   # nothing to open a PR against
    # A receipt from the moment the gate was earned makes this check independent
    # of where the repository is standing NOW. Without it, the check resolved
    # the PR through the CURRENT branch — and the closeout's own happy path
    # destroys that branch: the user merges, the forge deletes it, the repo sits
    # on main, and the final transition finds "no PR" for work whose PR it is
    # LOOKING AT. Measured: the model un-stuck itself by recreating the deleted
    # branch, satisfying the check, and deleting it again — a gate that teaches
    # the model to route around it. The receipt names the PR by NUMBER, and the
    # forge — never the receipt — still says what state that PR is in.
    ticket = (state or {}).get("ticket") if isinstance(state, dict) else None
    if ticket:
        try:
            with open(_pr_receipt_path(root, ticket), encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            rec = None
        if isinstance(rec, dict) and rec.get("number"):
            why = []
            verdict = _pr_by_number_missing(root, ticket, rec, why)
            if verdict is not _NO_VERDICT:
                return verdict                        # None (pass) or the refusal
            refused = _forge_not_asked(root, why)
            if refused:
                return refused
    branch = ask.branch(root)
    if not branch:
        return None                                   # detached: not a branch that has a PR
    # The provider asks by head branch (`gh pr list --head`, never `gh pr view
    # <branch>`, which resolved a branch named `123` to PR #123) and normalizes
    # what it hears; what counts is decided here, for every forge alike.
    why = []
    prs = _forge_ask("pr_list_by_head", root, branch, why=why)
    if prs is _NO_VERDICT:
        # An error is not an answer. Offline, rate-limited, unauthenticated, a
        # fork with no default remote, a CLI that is not installed: none of
        # those says "the branch has no pull request", and none says it has one.
        return _forge_not_asked(root, why)
    # A pull request that was closed without merging is not a pull request that
    # was opened for this work in any sense the closeout means. `state` was
    # already being requested from the API and then thrown away.
    live = [p for p in prs if p.get("state") in ("OPEN", "MERGED")]
    if live:
        # Earned: remember WHICH pull request, so every later re-check — the
        # closeout edge, a resume — asks the forge about this PR by number
        # instead of about whatever branch the repo happens to be on then.
        if ticket:
            try:
                path = _pr_receipt_path(root, ticket)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"number": live[0].get("number"), "head": branch}, fh)
            except OSError:
                pass                     # never fail a claim over bookkeeping
        return None
    if any(p.get("state") is None for p in prs):
        # A state the provider could not map (Azure's `completed` with a merge
        # that did not succeed) is not closed: it is unknown, and unknown is
        # no verdict, never "the forge has none".
        return None
    closed = " (there is a CLOSED one, which is not the same thing)" if prs else ""
    return ("the pr gate says a pull request was opened for `%s`, and the forge has none%s. "
            "Open it, or close this ticket without claiming the gate — a PR that only exists "
            "in the report is the one thing this gate is for." % (branch, closed))


_NO_VERDICT = object()


def _forge_ask(question, root, *args, why=None):
    """`forge.<question>(root, *args)`, with its NO_VERDICT read as ours.

    `forge.py` picks the provider (`gh` or `az`) and normalizes the answer; a
    forge that cannot be asked, or a module that cannot be loaded, is no
    verdict, never "no pull request". The reason it could not be asked is
    appended to `why`.
    """
    why = [] if why is None else why
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import forge
        answer = getattr(forge, question)(root, *args, why=why)
    except Exception as exc:
        why.append("forge.py could not ask it (%s)" % ask.told(exc))
        return _NO_VERDICT
    return _NO_VERDICT if answer is forge.NO_VERDICT else answer


def _forge_not_asked(root, why):
    """The `pr` gate's refusal when the forge could not be asked, `why` saying
    so; None when it answered something this cannot read, or when the origin is
    on a host no forge DAW knows answers for, which is said on stderr."""
    if not why:
        return None
    try:
        import forge
        known = forge.known(root)
    except Exception:
        known = True                     # not even that is known: closed
    if known:
        return ("the pr gate asks the forge whether a pull request was opened for this work, and "
                "nothing was decided, because the forge could not be asked: %s. Claim the gate "
                "again when it answers." % why[0].rstrip("."))
    ask.notice("the pr gate rests on the record alone, because no forge DAW can ask is behind "
               "this origin (`forge:` in .daw/config.yml names one)", why[0].rstrip("."))
    return None


def _pr_receipt_path(root, ticket):
    # `.daw-sessions/` because only hooks and the helper write there: a receipt
    # the model could write itself would be the model vouching for the model.
    return os.path.join(root, ".daw-sessions", "pr-%s.json" % ticket)


def _pr_by_number_missing(root, ticket, rec, why=None):
    """The receipt's PR, asked about at the forge. Returns None (pass), a
    refusal, or _NO_VERDICT when the forge cannot answer (the reason appended to
    `why`) — the same three states the branch-based check distinguishes, for
    the same reason.

    The forge stays the authority: the receipt only says WHERE to ask. A forged
    receipt naming somebody else's pull request dies on the head check — the
    branch a PR was opened from names the ticket it was opened for, and that is
    the naming convention every branch in this method carries.
    """
    pr = _forge_ask("pr_view", root, rec.get("number"), why=why)
    if pr is _NO_VERDICT:
        return _NO_VERDICT
    head = str(pr.get("head") or "")
    if not _branch.ticket_names_branch(ticket, head):
        return ("the pr gate's receipt points at PR #%s, whose branch `%s` does not name "
                "ticket %s. A receipt for another ticket's pull request is not evidence for "
                "this one; open this ticket's PR and earn the gate against it."
                % (rec.get("number"), head, ticket))
    if pr.get("state") in ("OPEN", "MERGED"):
        return None
    if pr.get("state") is None:
        return _NO_VERDICT               # a state the provider could not map
    return ("the pr gate was earned against PR #%s and the forge now says it is %s. A closed, "
            "unmerged pull request is not the one this ticket shipped on; open it again or "
            "close the ticket without claiming the gate."
            % (rec.get("number"), pr.get("state")))


def _sast_receipt_missing(root, state):
    """The sast gate.

    What the receipt attests is the REPORT, never the code: every catalogued
    category judged, every finding carrying a file and a line, the stated result
    consistent with the severities listed, suppressions documented and in date.
    Whether a finding is right stays the model's judgement and the script says so
    on every run — the same split `validate_verify.py` makes for the verdict.

    `docs/RATIONALE.md` decision 16 refused a receipt here, and the refusal was
    aimed at a different object: a receipt claiming the code is safe. That one is
    still refused, because nothing can write it. What was left unguarded in the
    meantime was the report itself — nineteen rules catalogued, none executed,
    and a `sast` gate that turned true because the model said the reading went
    well.
    """
    return _receipt_missing(root, state, "sast", *_artifact_row("sast"), "SAST report")


# Which validator earns which gate. The refusal above names it, because "gate
# 'spec' is not true" tells a reader what is wrong and not one thing about what
# to do — and the thing to do is never "edit the state".
_EARNED_BY = {"define": "`.daw/scripts/validate_prd.py`", "spec": "`.daw/scripts/validate_spec.py`",
              "threat": "`.daw/scripts/validate_threat.py`", "tests": "`.daw/scripts/validate_tests.py`",
              "sast": "`.daw/scripts/validate_sast.py`", "verify": "`.daw/scripts/validate_verify.py`"}

GATE_EVIDENCE = {"define": _prd_receipt_missing, "spec": _spec_receipt_missing,
                 "threat": _threat_receipt_missing, "verify": _verify_receipt_missing,
                 "sast": _sast_receipt_missing, "tests": _tests_receipt_missing,
                 "commit": _commit_evidence_missing,
                 "pr": _pr_evidence_missing}


def gate_evidence_missing(root, state, gates):
    """The first gate among `gates` whose evidence is not there, as a message."""
    for gate in gates:
        check = GATE_EVIDENCE.get(gate)
        if check is not None:
            try:
                reason = check(root, state)
            except ask.CouldNotAsk as why:
                reason = "the %s gate is not claimed, because %s." % (gate, why)
            if reason:
                return reason
    return None


# ── The gates a ticket does not owe (#260) ───────────────────────────────────
#
# An edge of version 2 asks for the gates whose steps the ticket owes, and its
# entry says which it passed, in `passed`: `[{gate, reason}]`, no key when all
# are owed. Judged in two halves, as a gate is. `_check_passed`, in
# `validate()`, asks whether `passed` may be there at all; `passed_refusal`
# computes it again from the disk. Without the second, writing `passed` by hand
# would open any gate.

def _edge_gates(graph, tier, entry):
    """The gates asked of `entry` when it takes a forward edge of version 2; []
    for anything else: a claim, a walkaway, the way back in, the way back, and
    every edge of version 1."""
    src, dst = entry.get("from"), entry.get("to")
    if (not isinstance(tier, str) or graph_of_type(tier) != "2" or src == dst or src == IDLE
            or (dst == IDLE and _is_walkaway(entry))):
        return []
    cfg = _effective_edges(graph, tier).get("%s->%s" % (src, dst))
    if not isinstance(cfg, dict) or cfg.get("clears") or not isinstance(cfg.get("gates"), list):
        return []
    return cfg["gates"]


def _passing(entry):
    """The names of the gates `entry` passed."""
    rows = entry.get("passed")
    return {row.get("gate") for row in rows if isinstance(row, dict)
            and isinstance(row.get("gate"), str)} if isinstance(rows, list) else set()


def _check_passed(graph, tier, entry):
    """The shape of `passed`, and where it may be: on a forward edge of version 2,
    with gates of that edge, each once."""
    if "passed" not in entry:
        return
    rows, arrow = entry["passed"], "%s->%s" % (entry.get("from"), entry.get("to"))
    gates = _edge_gates(graph, tier, entry)
    if not gates:
        raise Block(
            f"the history entry {arrow} carries `passed`, and it asks for no gate a ticket could "
            "pass. Only a forward edge of a ticket opened with a type has it, and "
            "`transition.py` writes it."
        )
    if not (isinstance(rows, list) and rows and all(
            isinstance(row, dict) and set(row) == {"gate", "reason"}
            and all(isinstance(text, str) for text in row.values()) for row in rows)):
        raise Block(f"`passed` on {arrow} is not `[{{gate, reason}}]`, got {rows!r}. An edge that "
                    "passes no gate has no `passed`.")
    names = [row["gate"] for row in rows]
    if len(set(names)) != len(names) or not set(names) <= set(gates):
        raise Block(f"`passed` on {arrow} names {', '.join(names)}, and the gates of that edge "
                    f"are {', '.join(gates)}, each at most once.")


def _run_tier(state):
    """The type or tier of the run `state` ends in, as `run_graph` its version."""
    if state.get("tier") is not None:
        return state["tier"]
    return next((e["tier"] for e in reversed(state.get("history") or [])
                 if isinstance(e, dict) and e.get("tier")), None)


def _owes(root, state, commits=False):
    """`daw_steps.of_ticket`; an entry that names no type is refused."""
    try:
        return _daw_module("daw_steps").of_ticket(root, state, commits)
    except ValueError as why:
        raise Block("what the ticket owes cannot be told: %s" % why)


def passed_on(root, state, graph, entry):
    """What `entry`, an edge the ticket of `state` takes now, passes: the value of
    its `passed`, [] when every gate is owed."""
    tier = _run_tier(state)
    gates = _edge_gates(graph, tier, entry)
    return _daw_module("daw_steps").passed(tier, gates, _owes(root, state)) if gates else []


def _why_owed(gate, rows):
    """The first of `rows`, what the ticket owes, that `gate` is for, or None."""
    return next((r for r in rows if r["step"] in _daw_module("daw_steps").OF_GATE.get(gate, ())),
                None)


def _passes_owed(passes, want, rows):
    """Why the rows `passes` of an entry are not among `want`, the ones DAW would
    write for a ticket that owes `rows`; None when they are."""
    for row in passes:
        if row in want:
            continue
        gate = row["gate"]
        why = _why_owed(gate, rows)
        if why is None:
            return "its reason for `%s` is not the one DAW writes" % gate
        return "it passes `%s`, and the ticket owes `%s` (%s)" % (
            gate, why["step"], _daw_module("daw_steps").because(why))
    return None


def passed_refusal(root, state, graph, fresh):
    """Why the edges `fresh`, the ones just taken to reach `state`, do not pass
    exactly the gates the ticket does not owe, or an earlier one passed a gate
    it owes now; None when they do. The hook, post mode and `transition.py`
    ask it, each before the evidence of the gates that are owed. Last, of the
    edge that closes VERIFY, a changed screen with no e2e test (#286)."""
    tier = _run_tier(state)
    taken = [e for e in fresh if isinstance(e, dict) and _edge_gates(graph, tier, e)]
    if not taken:
        return None
    steps, rows = _daw_module("daw_steps"), _owes(root, state)
    for entry in taken:
        want, held = steps.passed(tier, _edge_gates(graph, tier, entry), rows), entry.get("passed")
        if (held or []) != want:
            return ("`passed` on %s->%s is not what the files of the ticket say: %s. "
                    "`transition.py` computes it and writes it, and nobody else does."
                    % (entry.get("from"), entry.get("to"), _passes_owed(held or [], want, rows)
                       or "it passes %s, and it should pass %s" % tuple(
                           ", ".join("`%s`" % row["gate"] for row in some) or "no gate"
                           for some in (held or [], want))))
    why = standing_refusal(root, state, graph, taken, rows)
    if not why and any((e.get("from"), e.get("to")) == ("VERIFY", "CLOSEOUT") for e in taken):
        why = _daw_module("daw_levels").screen_missing(root, state)
    return why


def standing_edges(state, graph):
    """`{edge: its last entry}` of the forward edges of version 2 the ticket of
    `state` stands on: one it went back over is taken again, so it does not."""
    tier, history, stands = _run_tier(state), state.get("history") or [], {}
    ticket = state.get("ticket") or next((e["ticket"] for e in reversed(history)
                                          if isinstance(e, dict) and e.get("ticket")), None)
    for entry in history:
        if not isinstance(entry, dict) or entry.get("ticket") not in (None, ticket):
            continue
        src, dst = entry.get("from"), entry.get("to")
        if src == CLASSIFY:
            stands = {}                 # the ticket, opened here
        elif _edge_gates(graph, tier, entry):
            stands["%s->%s" % (src, dst)] = entry
        elif IDLE not in (src, dst):
            stands.pop("%s->%s" % (dst, src), None)
    return stands


# The phases where a gate an earlier edge passed can still be claimed (#285).
ADDED_IN = ("CODE", "VERIFY", "CLOSEOUT")


def _passed_standing(state, graph, besides=()):
    """`{gate: the entry of the edge that passed it}` of the edges the ticket
    stands on, none of `besides`."""
    return {gate: e for e in standing_edges(state, graph).values()
            if not any(e is b for b in besides) for gate in _passing(e)}


def claims_after(entry):
    """The gates the history entry `entry` claims in a phase of `ADDED_IN`."""
    if not isinstance(entry, dict) or entry.get("from") != entry.get("to") \
            or entry.get("from") not in ADDED_IN:
        return []
    return _claim_names(entry) or []


def added_gates(state, graph, entry):
    """The gates of the claim event `entry` that an edge the ticket stands on
    passed: a phase that does not own them may claim them (#285)."""
    passed = _passed_standing(state, graph) if claims_after(entry) else ()
    return [gate for gate in claims_after(entry) if gate in passed]


def _earned_since(state, edge):
    """The gates claimed after `edge`, an entry of the history of `state`. An
    open ticket holds them too: an event alone, or a gate alone, earns none. At
    IDLE the gates are reset, and the events say it."""
    history = state.get("history") or []
    at = next(i for i, e in enumerate(history) if e is edge)
    named = {gate for e in history[at + 1:] for gate in claims_after(e)}
    if state.get("phase", IDLE) == IDLE:
        return named
    gates = state.get("gates") or {}
    return {gate for gate in named if gates.get(gate) is True}


def _unearned(state, graph, besides=()):
    """`_passed_standing` without the gates that were earned since."""
    return {gate: e for gate, e in _passed_standing(state, graph, besides).items()
            if gate not in _earned_since(state, e)}


def _how_to_earn(state, gates):
    """The commands that earn `gates`, which edges passed, where the ticket stands."""
    ticket, said = state.get("ticket") or "<ID>", []
    for gate in gates:
        row = RECEIPT_ARTIFACTS[gate]
        places = ["docs/daw/%s/%s-%s.md" % (folder, stem, ticket) for folder, stem in row["places"]]
        if gate == "define":
            places = places[-1:] if _run_tier(state) == "BUG" else [
                "openspec/changes/%s-<name>" % ticket.lower()]
        elif gate == "spec":
            places = places[-1:] if _run_tier(state) == "BUG" else places[:1]
        said.append("`python3 .daw/scripts/%s %s --tier %s`%s, then `python3 .daw/scripts/"
                    "transition.py --claim %s --write`" % (
                        row["script"], places[0], _run_tier(state),
                        " and the impact scan (`impact_scan.py --validate`)" if gate == "spec"
                        else "", gate))
    return "; ".join(said)


def claim_refusal(root, state, graph, landed):
    """Why a claim among `landed`, the entries just added to reach `state`, may
    not earn a gate an earlier edge passed (#285): the ticket does not owe it
    now, or it is a Spec nobody scanned. None for any other claim. Its receipt
    is `gate_evidence_missing`'s. Both hooks and `transition.py` ask it."""
    for entry in landed:
        gates = added_gates(state, graph, entry)
        rows = _owes(root, state) if gates else ()
        for gate in gates:
            if _why_owed(gate, rows) is None:
                return ("`%s` is not claimed in %s: an edge passed it, and the ticket does not owe "
                        "it now. A gate is earned after its phase only when a file made its step "
                        "owed (`daw steps <ID>`)." % (gate, entry["from"]))
            why = gate == "spec" and _scan_missing(
                root, state.get("ticket") or entry.get("ticket"),
                "a Spec claimed in %s needs the impact scanner's result" % entry["from"],
                "claim the gate")
            if why:
                return why
    return None


def standing_refusal(root, state, graph, besides=(), rows=None, commits=False):
    """Why an edge the ticket stands on, none of `besides`, passed a gate the
    ticket owes now and nobody earned since, with the two ways to earn it: a
    claim where the ticket stands (#285), and going back to its phase. None when
    none did. What a Spec names, or what CODE changed (#284), may make a step
    owed after its phase. The other way round is no fault: an edge that asked
    for more than is owed now did more. With `commits`, what changed is read
    from the commits alone, and `ask.CouldNotAsk` goes up when git does not say
    it."""
    tier, unearned = _run_tier(state), _unearned(state, graph, besides)
    if not unearned:
        return None
    steps, rows = _daw_module("daw_steps"), _owes(root, state, commits) if rows is None else rows
    here = besides[0].get("from") if besides else state.get("phase", IDLE)
    for key, entry in standing_edges(state, graph).items():
        want = steps.passed(tier, _edge_gates(graph, tier, entry), rows)
        for row in entry["passed"] if _passing(entry) else ():
            if unearned.get(row["gate"]) is not entry:
                continue
            why = _passes_owed([row], want, rows)
            if why:
                claim = "" if here not in ADDED_IN or _why_owed(row["gate"], rows) is None else (
                    "Earn it in %s, where the ticket stands: %s. Or, to do its phase again: "
                    % (here, _how_to_earn(state, [row["gate"]])))
                return ("%s was taken, and %s. %sGo back to %s, one phase at a time, and earn it "
                        "there: `transition.py` takes the edge again with the gates the ticket "
                        "owes now." % (key, why, claim, key.split("->")[0]))
    return None


def added_refusal(root, state, graph):
    """Why the block marker may not move (#284): an edge the ticket stands on
    passed a gate that what CODE changed makes owed. The step, the rule and the
    file are in it. None when no such gate is owed now. Both hooks and
    `transition.py --block` ask it, so a step that came up in a block is earned
    before the next one, and not at the end of CODE."""
    why = standing_refusal(root, state, graph)
    return why and "the block marker does not move: " + why


def sensitive_write_denied(target, root, state, state_path, graph_path):
    """The refusal of a write to a file that owes a threat model nobody made
    (#285), or None. `target` and `root` are realpath-resolved.

    The edge PLAN->CODE passed `threat`, because no file the ticket named owed
    it, and this one does: the code of a sensitive file is not written before
    its threat model. It is earned where the ticket stands, so the branch and
    what was done stay. No other step stops a write: the block marker and the
    edges ask for them. The refused file is recorded, and its steps are owed
    from then on (`record_added`).

    Nothing is read while no `threat` was passed, and git is asked only when the
    write would be stopped: what DAW writes by itself and what git ignores is
    no change of the ticket's, as in `daw_steps.changed`."""
    if not state.get("graph") or _outside_repo(target, root):
        return None                     # a ticket of version 1, or none open
    graph = graph_for(graph_path, state)
    unearned = _unearned(state, graph)
    if "threat" not in unearned:
        return None
    steps, rel = _daw_module("daw_steps"), os.path.relpath(target, root).replace(os.sep, "/")
    rows = [dict(row, path=rel) for row in steps.of_path(root, state, rel)
            if any(row["step"] in steps.OF_GATE.get(gate, ()) for gate in unearned)]
    threat = _why_owed("threat", rows)
    out, unknown = steps.left_out(root, rel) if threat else (True, None)
    if out:
        return None
    record_added(state_path, state, graph, rows)
    others = [row["step"] for row in rows if row["step"] != "threat"]
    gates = ["threat"]
    if _run_tier(state) != "BUG" and "spec" in others:
        gates = ["spec", "threat"]      # its model is checked against its Spec
    return ("`%s` owes a threat model (the step `threat`), and nobody made one: %s. The ticket "
            "passed that step because no file it named asked for it.%s Nothing was written, and "
            "the ticket keeps its phase, its branch and its work: earn it here, in %s, and write "
            "the file again. %s.%s%s" % (
                steps.shown(rel), threat["rule"],
                "" if unknown is None else " Whether git ignores the file is not known: %s" % unknown,
                state["phase"], _how_to_earn(state, gates),
                "" if len(gates) == 1 else " The Spec comes first: the threat model of a %s is "
                "checked against it." % _run_tier(state),
                "" if not others else " It owes %s too, which the block marker and the next edge "
                "ask for." % ", ".join("`%s`" % step for step in others)))


def standing_unearned(state, graph):
    """Why an edge the open ticket stands on has a gate it neither passed nor
    holds, or None. A closed or a paused ticket's gates are reset, so nothing
    is asked of them."""
    if state.get("phase", IDLE) == IDLE:
        return None
    tier, gates = state.get("tier"), state.get("gates") or {}
    for key, entry in standing_edges(state, graph).items():
        for gate in _edge_gates(graph, tier, entry):
            if gate not in _passing(entry) and gates.get(gate) is not True:
                return ("%s was taken with the gate `%s`, and its entry does not say that it was "
                        "passed nor does the state hold it" % (key, gate))
    return None


def journal_differs(state_path, state):
    """Why an entry of the state carries other `steps` or `passed` than the journal
    recorded for it, or None. `_same_entry` tells which two are the same one,
    and what they carry decides which gates the ticket owes."""
    recorded = _journal_entries(state_path)
    for entry in state.get("history") or []:
        same = [r for r in recorded if _same_entry(entry, r)]
        for field in ("steps", "passed"):
            if same and all(entry.get(field) != r.get(field) for r in same):
                return ("the entry %s->%s of the state carries `%s` as %r, and the ticket's journal "
                        "recorded %r: it was edited after it was written"
                        % (entry.get("from"), entry.get("to"), field, entry.get(field),
                           same[-1].get(field)))
    return None


def _gates_newly_claimed(old_state, new_state):
    """Gates this write turns on. Evidence is owed when the claim is MADE.

    Not "every gate currently true": re-checking an old claim on every write
    means editing the PRD two phases later makes the pipeline unusable, and a
    gate that fires on legal work is how a team learns to route around gates.
    """
    was = (old_state.get("gates") or {}) if isinstance(old_state, dict) else {}
    now = (new_state.get("gates") or {}) if isinstance(new_state, dict) else {}
    return [g for g, v in now.items() if v is True and was.get(g) is not True]


def journal_path(state_path):
    """The append-only record of transitions that actually landed.

    It exists because the state file was the only record, and deleting it was
    therefore a complete escape: with nothing on disk to validate against, the
    next write starts from a blank IDLE and every rule that compares old to new
    has nothing to compare. That is not hypothetical — it is how a model, told
    to repair a state it could not legally repair, got out: `rm -f
    <the state file>`, then a fresh history of its own. The run's real history
    was gone, and no check anywhere noticed.

    Written by the hook, never by the model, and only ever appended to.

    A ticket's journal is its folder's `journal.jsonl` (#103), committed with
    it, so a clone of the branch holds the record its gates are judged by.
    A legacy state, and the CLASSIFY file, keep the root's.
    """
    kind, ticket = daw_state.kind_of(state_path)
    root = daw_state.root_of(state_path)
    if kind == "ticket":
        return daw_state.ticket_journal_path(root, ticket)
    return daw_state.journal_path(root)


def _journal_scope(state_path, lines):
    """The journal lines that belong to the state at `state_path` (#102).

    A legacy state reads the whole journal, as it always did. A ticket file
    reads the lines that carry its own ticket: its history is its own, and two
    tickets of one checkout share the journal. The CLASSIFY file is local and
    short-lived, and is journalled once it becomes the ticket's file.
    """
    kind, ticket = daw_state.kind_of(state_path)
    if kind == "legacy":
        return lines
    if kind == "classify":
        return []
    return [e for e in lines if isinstance(e, dict) and e.get("ticket") == ticket]


def _journal_lines(state_path):
    """Every well-formed object in the journal, transitions and gate snapshots
    alike. The two are told apart by shape and never by position.
    """
    return _journal_scope(state_path, _journal_lines_all(state_path))


def _journal_lines_all(state_path):
    path = journal_path(state_path)
    if (not os.path.lexists(path) and daw_state.kind_of(state_path)[0] == "ticket"):
        # A ticket's folder with no journal of its own: a ticket opened before
        # #103, whose records are in the root journal, or a folder that was
        # erased whole, which the root journal's mirror lines still name.
        path = daw_state.journal_path(daw_state.root_of(state_path))
    return _read_journal_file(path)


def _read_journal_file(path):
    out = []
    if _not_a_regular_file(path):
        return out              # named by _check_state_not_erased, which refuses
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return out
    # Read as BYTES and decoded a line at a time. `encoding="utf-8"` on the file
    # raises `UnicodeDecodeError` from the ITERATION, not from `json.loads`, so
    # it escaped both handlers here — one stray byte anywhere in the journal came
    # out of the hook as a traceback, and every write in the repository was
    # refused for it, permanently, with the refusal naming the state file: a
    # file with nothing wrong in it. `_journal_undecodable` is what turns that
    # into something a person can act on.
    for line in raw.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line.decode("utf-8")))
        except (ValueError, UnicodeDecodeError):
            continue
    return out


def _not_a_regular_file(path):
    """Is something at this path that is not a file we can finish reading?

    Asked BEFORE opening, because that is the whole point: `mkfifo
    .daw-journal.jsonl` makes `open()` itself block until a writer appears, and
    no writer ever does — so every hook in the repository hangs, forever, with
    no output and no exit code. A hung hook is not a refusal: the tool is left
    waiting, and nothing tells the user why. A timeout would only convert it
    into a slow one. What is true is simpler: DAW's records are regular files,
    and anything else at those paths did not get there by accident.

    Returns the reason, or None. `os.path.isfile` follows symlinks, so a symlink
    to a real file stays fine.
    """
    if not os.path.exists(path) or os.path.isfile(path):
        return None
    return (
        "`%s` is not a regular file. DAW's records are files; a FIFO, socket or device at that "
        "path makes every hook block on opening it, which stops the session without saying "
        "anything. Remove it and restore the real file." % os.path.basename(path)
    )


def _journal_undecodable(state_path):
    """How many journal lines cannot be read as text at all.

    Counted rather than skipped in silence: the journal is what the erase check
    compares the state against, so quietly dropping lines makes a damaged record
    look like a shorter run — which is the exact reading the erase check exists
    to refuse. A line that cannot be decoded is a line whose transition cannot be
    ruled out.
    """
    if _not_a_regular_file(journal_path(state_path)):
        return 0                # a different problem, named separately below
    try:
        with open(journal_path(state_path), "rb") as fh:
            raw = fh.read()
    except OSError:
        return 0
    bad = 0
    for line in raw.split(b"\n"):
        if not line.strip():
            continue
        try:
            line.decode("utf-8")
        except UnicodeDecodeError:
            bad += 1
    return bad


def _resume_needs_a_recorded_pause(state_path, entry, dst):
    """The pause a resume points at has to be one the journal recorded.

    `_resume_allowed` reads the history — which lives in the state file, which is
    what a shell rewrites. This asks the other record, the one written only when
    a transition really landed.

    A journal that does not exist yet is not evidence of forgery: it is a
    repository installed before this file existed, or one whose first transition
    has not landed. In that case there is nothing to compare against and the
    older check is all there is — the same bargain the tier line on a receipt
    makes. What is refused is a journal that EXISTS and has no such pause.
    """
    recorded = _journal_entries(state_path)
    if not recorded:
        return
    for line in recorded:
        if line.get("to") != IDLE or line.get("from") != dst:
            continue
        action = line.get("action")
        if isinstance(action, str) and action.strip().lower().split(":", 1)[0].strip() == "pause":
            return
    raise Block(
        "this resume points at a pause the journal never recorded. The history says this ticket "
        f"was paused in {dst}; the append-only record of what actually landed does not. A resume "
        "is the one edge that owes no gates, so it rests on a pause that happened — and a pause "
        "that happened is in both records. If the journal was lost, restore it or start the work "
        "again from CLASSIFY; it cannot be resumed on the strength of the file the resume is "
        "asking about."
    )


def _split_needs_a_recorded_pause(state_path, entry, dst):
    """The split-pause a child opening rests on has to be one the journal saw.

    Same bargain as `_resume_needs_a_recorded_pause`, for the same reason: the
    history lives in the state file, which is what a shell rewrites, and this
    edge skips the graph — so the proof has to come from the record only landed
    transitions write. A missing journal is not evidence of forgery; a journal
    that EXISTS and never saw the parent's split-pause is.
    """
    parent = _split_parent(entry.get("ticket"))
    recorded = _journal_entries(state_path)
    if not recorded:
        return
    for line in recorded:
        if line.get("to") != IDLE or line.get("from") != dst:
            continue
        if line.get("ticket") != parent:
            continue
        action = line.get("action")
        if (isinstance(action, str)
                and action.strip().lower().split(":", 1)[0].strip() in ("pause", "paused")
                and "split" in action.lower()):
            return
    raise Block(
        f"this `split:` opening points at a split-pause of {parent} the journal never recorded. "
        "The append-only record of what actually landed has no such pause, and this is the one "
        "other edge that skips the graph — it rests on a split that happened, and a split that "
        "happened is in both records. If the journal was lost, restore it or open the child "
        "through CLASSIFY like any ticket."
    )


def _journal_entries(state_path):
    """`_transitions` of the ticket's journal."""
    return _transitions(_journal_lines(state_path))


def _transitions(lines):
    """The transitions the journal recorded, in order.

    A transition is an object naming where it came from and where it went. The
    gate snapshots share the file and are filtered out here — `known` indexes
    into the state's history, so a snapshot line counted as a transition would
    slide that index and hide the entry that just landed.

    DISTINCT transitions, and that is the same rule for the same reason. A line
    written twice — two hooks racing on a filesystem with no flock, a journal
    restored from a backup — slid that index exactly as a snapshot line did:
    `history[known:]` came back empty, so post mode owed evidence for nothing on
    the write that had just landed. Read as a count of transitions it also made
    the state look SHORTER than the record and bricked the repo. One filter, so
    the two readings cannot disagree.
    """
    entries, out = [e for e in lines
                    if isinstance(e, dict) and "from" in e and "to" in e], []
    for entry in entries:
        # Not just consecutive duplicates: the race interleaves them
        # (classify, define, classify, define), which a neighbours-only fold
        # walks straight past.
        if any(_same_entry(prev, entry) for prev in out):
            continue
        out.append(entry)
    return out


def _block_moved(state_path, state, landed):
    """Is the marker of `state` another than the last one the journal recorded,
    with no edge in `landed`? An edge is asked by `passed_refusal`, and the way
    back to the phase that earns a step is never refused for that step."""
    if any(entry.get("from") != entry.get("to") for entry in landed):
        return False
    recorded = [e.get("block") for e in _journal_lines(state_path)
                if isinstance(e, dict) and e.get("record") == "block"]
    return state.get("block") != (recorded[-1] if recorded else None)


def read_gates_snapshot(state_path):
    """The gates as they stood the last time post mode blessed them, or None.

    The journal records TRANSITIONS, and that is the hole this closes: a write
    that appends no history entry — `jq '.gates.tests = true'` — landed with
    nothing for the replay to owe evidence against, because the only gates post
    mode asked about were the ones the landed EDGES declared, and no edge landed.
    The pre path does not catch it either: it owes evidence on what a write newly
    claims, and by the time it runs the forged `true` is already the prior.

    A snapshot, not a re-check of everything true. Re-checking every gate on
    every write means editing the PRD two phases later brings the pipeline down
    (see `_gates_newly_claimed`); this asks only what changed since the last
    blessing, which is the same question asked where the answer is known.

    It lives in the journal rather than beside it so that removing it costs the
    transitions too — and a journal that comes back empty makes post mode
    STRICTER, not weaker: with nothing recorded, every entry counts as landed and
    every gate its edges declare is owed again.

    None means "unknown", never "empty": a repo that upgrades mid-run has no
    snapshot yet, and reading that as `{}` would call every gate it already
    earned newly claimed and refuse the next write.
    """
    snaps = [e.get("gates") for e in _journal_lines(state_path)
             if isinstance(e, dict) and e.get("record") == "gates"]
    for gates in reversed(snaps):
        if isinstance(gates, dict):
            return gates
    return None


def _lock(fh):
    """An exclusive lock on the journal, where the platform has one.

    Advisory and best-effort: on a filesystem or OS without flock this is a
    no-op, and the content comparison in `_check_state_not_erased` is what
    survives that. Both exist because ONE of them is not enough — the lock stops
    the duplicate being written, the comparison stops a duplicate that was
    written anyway from reading as a deletion.
    """
    try:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    except Exception:
        pass


def _now_at():
    """The moment a journal record is written, from the clock transitions use.

    One clock (`daw_receipt.now_iso`), so `daw report` subtracts readings of the
    same thing. Imported late, like the seal, so a validator that cannot load
    its sibling still writes the record — stamped by the same formula.
    """
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import daw_receipt
        return daw_receipt.now_iso()
    except Exception:                                         # noqa: BLE001
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp(line):
    """`at` on a record that is not a transition. A transition copied from the
    history keeps its own `timestamp` and nothing else: it is the history, byte
    for byte, and `_check_state_not_erased` counts it as such."""
    if isinstance(line, dict) and not ("from" in line and "to" in line) and "at" not in line:
        line = dict(line, at=_now_at())
    return line


def _journal_append(state_path, lines):
    """Best effort by design: a journal that cannot be written must not block a
    legal pipeline, it only costs the extra guarantee.
    """
    if not lines:
        return
    try:
        with open(journal_path(state_path), "a", encoding="utf-8") as fh:
            _lock(fh)
            for line in lines:
                fh.write(daw_worker.journal_line(_stamp(line)) + "\n")
    except (OSError, TypeError, ValueError):
        pass


def record_journal(state_path):
    """Append whatever the state's history has that the journal does not, plus
    the gates that history left it in.

    Called from post mode — after the write landed, so the journal records what
    IS rather than what was about to be.
    """
    try:
        if not os.path.exists(state_path) or daw_state.kind_of(state_path)[0] == "classify":
            return
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh) or {}
        history = state.get("history") or []
    except (OSError, ValueError, AttributeError):
        return
    # Read-what-is-there and append-what-is-missing under ONE lock. They used to
    # be two unsynchronised steps, and two hooks in that window both read the
    # same `known` and both appended the same entry — after which
    # `_check_state_not_erased` saw more journal lines than history entries and
    # refused every write in the repo, forever, blaming the state file. Measured
    # at five repos in twelve, from parallel tool calls in ONE session: the model
    # is encouraged to batch independent calls, and the post matcher fires on all
    # of them.
    gates = state.get("gates") or {}
    if not isinstance(gates, dict):
        gates = {}
    held = {g: True for g, v in gates.items() if v is True}
    try:
        with open(journal_path(state_path), "a+", encoding="utf-8") as fh:
            _lock(fh)
            fh.seek(0)
            recorded = []
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        recorded.append(json.loads(line))
                    except ValueError:
                        continue
            recorded = _journal_scope(state_path, recorded)
            known = len([e for e in recorded
                         if isinstance(e, dict) and "from" in e and "to" in e])
            snaps = [e.get("gates") for e in recorded
                     if isinstance(e, dict) and e.get("record") == "gates"]
            last = next((g for g in reversed(snaps) if isinstance(g, dict)), None)
            lines = list(history[known:])
            phase_now = state.get("phase", IDLE)
            # `block` used to leave no trace at all: an in-phase update the
            # graph rightly allows, recorded nowhere — so the journal could not
            # tell "advanced by the sanctioned helper" from "never touched",
            # and an audit of a finished ticket found zero occurrences of the
            # field the phase rules order updated once per block. One snapshot
            # per change, same shape as the gates record.
            bsnaps = [e for e in recorded
                      if isinstance(e, dict) and e.get("record") == "block"]
            last_block = bsnaps[-1].get("block") if bsnaps else None
            block_now = state.get("block")
            if block_now != last_block:
                lines.append({"record": "block", "block": block_now,
                              "ticket": state.get("ticket"), "phase": phase_now})
            if last != held:
                # A gate that WAS held and is not any more was spent: the
                # corrective loop took it back. Recorded by name, because a
                # receipt is content-hashed and that is not enough for two of
                # them. For define, spec, threat and verify the artifact IS
                # what changed, so re-earning costs a real re-validation — the
                # hash moved. For tests and sast the artifact is a report ABOUT
                # code that is about to change: the report's bytes are the same
                # after the fix as before it, so the old receipt went on opening
                # the gate and QUICK-FIX CLOSEOUT->CODE (or FEATURE VERIFY->CODE)
                # cost nothing at all. `clears` was a boolean operation and
                # nothing outlived the write that performed it.
                #
                # Not on the way to IDLE: reaching IDLE wipes every gate as part
                # of parking or closing the ticket, and a paused ticket restores
                # them on resume without re-validating anything. Recording that
                # as spending would refuse every resumed ticket.
                dropped = sorted(g for g in (last or {}) if g not in held)
                if dropped and phase_now != IDLE:
                    lines.append({"record": "spent", "gates": dropped,
                                  "ticket": state.get("ticket"), "phase": phase_now})
                lines.append({"record": "gates", "gates": held,
                              "ticket": state.get("ticket"),
                              "phase": phase_now})
            for line in lines:
                fh.write(daw_worker.journal_line(_stamp(line)) + "\n")
    except (OSError, TypeError, ValueError):
        pass
    if daw_state.kind_of(state_path)[0] == "ticket":
        _mirror_transitions(state_path, history)
        write_history(state_path)


def record_added(state_path, state, graph, rows=None):
    """Write in the ticket's journal which file made which step owed after the
    edge of its phase passed it (#285), one `step-added` line for each path, and
    render `history.md` again. `daw_steps.of_ticket` counts the path from then
    on, whether the file is there or not.

    `rows` are the steps of a write just refused. With none, they are the steps
    that `changed` files git tracks brought, earned since or not: what the move
    of the block marker and a forward edge ask, each before its verdict. An
    untracked file may never be the ticket's, so it waits until git has it.

    Nothing for a step with no file, which a question git did not answer leaves,
    nor in a block's own run, whose worktree never writes `daw/tickets/`."""
    if daw_state.run_block() is not None or daw_state.kind_of(state_path)[0] == "classify":
        return
    steps, found = _daw_module("daw_steps"), {}
    if rows is None:
        rows = _brought(daw_state.root_of(state_path), state, graph)
    for row in rows:
        found.setdefault(row["path"], []).append(row)
    now = steps.carried(state)
    new = [{"record": steps.ADDED, "steps": [row["step"] for row in its], "path": path,
            "rule": "; ".join(dict.fromkeys(row["rule"] for row in its)),
            "phase": now.get("phase"), "ticket": now.get("ticket")}
           for path, its in found.items()]
    if not new:
        return
    try:
        # Read and append under one lock, as `record_journal`: two hooks at once
        # write one line.
        with open(journal_path(state_path), "a+", encoding="utf-8") as fh:
            _lock(fh)
            fh.seek(0)
            held = []
            for line in fh:
                try:
                    held.append(json.loads(line))
                except ValueError:
                    continue
            held = steps.recorded(held, now.get("ticket"))
            for line in new:
                if line["path"] not in held:
                    fh.write(daw_worker.journal_line(_stamp(line)) + "\n")
    except (OSError, TypeError, ValueError):
        return
    write_history(state_path)


def record_edge(state_path, old_state, new_state, graph, appended):
    """`record_added` for a forward edge among `appended`, from the phase it
    leaves. A resume asks for no step, and is not one."""
    if any(src != IDLE for src, _ in forward_edges(old_state, new_state, appended, graph)):
        record_added(state_path, old_state, graph)


def _brought(root, state, graph):
    """The rows of `daw_steps.of_ticket` whose gate an edge passed, and whose
    path is a changed file git tracks. None while git does not say which those
    are: the verdict that follows says so."""
    steps, passed = _daw_module("daw_steps"), _passed_standing(state, graph)
    if not passed or not steps._entered_code(state):
        return []
    try:
        rows = [row for row in _owes(root, state) if row["path"] is not None
                and any(row["step"] in steps.OF_GATE.get(gate, ()) for gate in passed)]
        tracked = steps.changed(root) if rows else {}
    except (ask.CouldNotAsk, Block):
        return []
    return [row for row in rows if tracked.get(row["path"])]


def _mirror_transitions(state_path, history):
    """One local line per transition of a ticket, in the root journal (#103).

    The ticket's own journal is the authority, and it lives in the folder —
    so deleting the folder deletes it too. The mirror is what still tells
    THIS machine that the ticket existed and was not closed
    (`daw_state.erased_ticket`, `closed_in_journal`). Local and ignored:
    a clone has none, and judges by what its branch committed.
    """
    kind, ticket = daw_state.kind_of(state_path)
    root_journal = daw_state.journal_path(daw_state.root_of(state_path))
    try:
        with open(root_journal, "a+", encoding="utf-8") as fh:
            _lock(fh)
            fh.seek(0)
            seen = []
            for line in fh:
                try:
                    e = json.loads(line) if line.strip() else None
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("ticket") == ticket and "from" in e and "to" in e:
                    seen.append(e)
            for entry in history:
                if not (isinstance(entry, dict) and "from" in entry and "to" in entry):
                    continue
                if entry.get("ticket") != ticket or any(_same_entry(entry, e) for e in seen):
                    continue
                fh.write(daw_worker.journal_line(entry) + "\n")
                seen.append(entry)
    except (OSError, TypeError, ValueError):
        pass


# ── history.md: the journal, readable (#103) ─────────────────────────────────

HISTORY_HEADER = ("# History of {ticket}\n\n"
                  "Written by DAW from `journal.jsonl` at every transition; never edit it. "
                  "Any difference from the journal is refused.\n\n")


def _mode_of(entry):
    """How an edge was taken: the name it was stamped with when nobody was
    asked (`autopilot`, or the old name a ticket opened before #161 keeps, so
    its history.md renders as it always did), else `attended`."""
    stamp = entry.get("autonomy")
    return stamp if daw_state.is_autopilot(stamp) else "attended"


def _passed_of(entry):
    """` · passed: <gate> (<why>); …`, or "" for an edge that passed no gate."""
    rows = entry.get("passed")
    said = ["%s (%s)" % (row.get("gate"), " ".join(str(row.get("reason")).split()))
            for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    return " · passed: " + "; ".join(said) if said else ""


def _added_line(record):
    """The line of a `step-added` record. What it holds came from a path, so it is
    shown escaped: a file's name writes no line of its own."""
    shown, steps = _daw_module("daw_steps").shown, record.get("steps")
    return "- %s · step added in %s · %s · %s [%s]" % tuple(shown(str(one)) for one in (
        record.get("at") or "?", record.get("phase"),
        ", ".join(map(str, steps)) if isinstance(steps, list) else steps, record.get("rule"),
        record.get("path")))


def render_history(state_path):
    """`history.md` as the ticket's journal says it: one line per transition,
    `- <at> · <from> → <to> · <by> · <mode>`, and what the edge passed when it
    passed a gate; and, in its place among them, one per step added after its
    phase (#285), `- <at> · step added in <phase> · <steps> · <rule> [<path>]`.
    None when the journal records no transition (nothing to show, and nothing
    to compare)."""
    kind, ticket = daw_state.kind_of(state_path)
    if kind != "ticket":
        return None
    recorded = _journal_lines(state_path)
    entries = _transitions(recorded)
    if not entries:
        return None
    lines = []
    for e in recorded:
        if any(e is entry for entry in entries):
            lines.append("- %s · %s → %s · %s · %s%s" % (
                e.get("timestamp") or e.get("at") or "?", e.get("from"), e.get("to"),
                e.get("by") or "unknown", _mode_of(e), _passed_of(e)))
        elif e.get("record") == _daw_module("daw_steps").ADDED:
            lines.append(_added_line(e))
    return HISTORY_HEADER.format(ticket=ticket) + "\n".join(lines) + "\n"


def write_history(state_path):
    """Regenerate the ticket's `history.md` from its journal. Best effort, like
    every journal write: the hooks refuse a history that disagrees, so a
    missed write is caught, never trusted."""
    text = render_history(state_path)
    if text is None:
        return
    kind, ticket = daw_state.kind_of(state_path)
    path = daw_state.history_path(daw_state.root_of(state_path), ticket)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except OSError:
        pass


def history_disagrees(state_path):
    """The refusal when `history.md` says something its journal does not, or
    None. Rendered again in memory and compared line by line; a missing file,
    while the journal holds transitions, is a difference too."""
    want = render_history(state_path)
    if want is None:
        return None
    kind, ticket = daw_state.kind_of(state_path)
    path = daw_state.history_path(daw_state.root_of(state_path), ticket)
    rel = "%s/%s/%s" % (daw_state.TICKETS, ticket, daw_state.HISTORY)
    if not os.path.lexists(journal_path(state_path)) and not os.path.lexists(path):
        # A ticket opened before #103: its transitions are in the root journal,
        # and neither `journal.jsonl` nor `history.md` was ever written, so no
        # branch holds one to restore. Its next transition writes both; until
        # then there is no view to disagree with.
        return None
    try:
        # Text mode reads CRLF (a checkout with `core.autocrlf`) as LF.
        with open(path, encoding="utf-8") as fh:
            have = fh.read()
    except (OSError, UnicodeDecodeError):
        have = None
    if have == want:
        return None
    if have is None:
        return ("`%s` is missing, and the ticket's journal records %d transition(s). It is DAW's "
                "readable view of `journal.jsonl`, rewritten at every transition; a person "
                "restores it from the branch (`git checkout HEAD -- %s`)."
                % (rel, len(_journal_entries(state_path)), rel))
    want_lines, have_lines = want.splitlines(), have.splitlines()
    for n in range(max(len(want_lines), len(have_lines))):
        a = want_lines[n] if n < len(want_lines) else None
        b = have_lines[n] if n < len(have_lines) else None
        if a != b:
            break
    else:
        n = len(want_lines)             # only line endings differ
        a = b = None
    return ("`%s` disagrees with the ticket's journal at line %d: it says %s where "
            "`journal.jsonl` says %s. It is DAW's readable view of the journal and is never "
            "edited by hand, so it can never say what the journal does not; a person restores "
            "it from the branch (`git checkout HEAD -- %s`)."
            % (rel, n + 1, json.dumps(b, ensure_ascii=False) if b is not None else "nothing",
               json.dumps(a, ensure_ascii=False) if a is not None else "nothing", rel))


def _journal_prefix_rewritten(state_path):
    """The refusal when a ticket's `journal.jsonl` no longer starts with the
    copy committed at HEAD, or None. Append-only means the committed lines
    stay as they are: a record removed or edited (a `spent` one, say) is a
    rewritten prefix, whatever it was for. Raises `ask.CouldNotAsk` when git
    cannot say what is committed: that is not a journal nobody rewrote."""
    kind, ticket = daw_state.kind_of(state_path)
    if kind != "ticket":
        return None
    root = daw_state.root_of(state_path)
    rel = "%s/%s/%s" % (daw_state.TICKETS, ticket, daw_state.TICKET_JOURNAL)
    committed = ask.file_at(root, "HEAD", rel, raw=True, timeout=10)
    if not committed:
        return None                     # not committed yet: nothing to compare
    try:
        with open(journal_path(state_path), "rb") as fh:
            have = fh.read()
    except OSError:
        have = b""
    # Compared without `\r`: a checkout with `core.autocrlf` writes CRLF over
    # the committed LF, and that is git's rendering, not a rewritten record.
    if have.replace(b"\r\n", b"\n").startswith(committed.replace(b"\r\n", b"\n")):
        return None
    return ("`%s` no longer starts with the copy committed on this branch: a record DAW "
            "wrote was removed or changed. The journal is append-only; a person restores it "
            "(`git checkout HEAD -- %s`) and tells the user what happened." % (rel, rel))


def _check_ticket_proof(state_path):
    """What the hooks ask of a ticket's folder before anything else (#103):
    `history.md` says what the journal says, and the journal kept its
    committed lines."""
    if daw_state.kind_of(state_path)[0] != "ticket" or not os.path.exists(state_path):
        return
    reason = history_disagrees(state_path) or _journal_prefix_rewritten(state_path)
    if reason:
        raise Block(reason)


def _same_entry(a, b):
    """Two records of the same transition. Compared on what identifies it — where
    it went, why, and when — rather than on the whole object, so a field added by
    a later version does not make an old line look like a different one."""
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return False
    return all(a.get(k) == b.get(k) for k in ("timestamp", "from", "to", "action"))


def _check_state_not_erased(state_path):
    """A state that vanished, or came back shorter than what was recorded.

    `rm` used to be the one move that always worked. Now the journal outlives
    the file, so the history cannot be dropped by deleting what holds it — the
    next write is refused until a human says what happened.
    """
    for _path in (journal_path(state_path), state_path):
        _odd = _not_a_regular_file(_path)
        if _odd:
            raise Block(_odd)
    damaged = _journal_undecodable(state_path)
    if damaged:
        raise Block(
            f"{damaged} line(s) of `.daw-journal.jsonl` cannot be read as text. That file is the "
            "record the history is checked against, so a line nobody can read is a transition "
            "nobody can rule out — and this refusal is about the JOURNAL, not about "
            f"`{daw_state.display(state_path)}`, which may be perfectly fine. Restore the journal from a backup, "
            "or if you accept losing the tamper-evidence for this run, remove the unreadable "
            "lines yourself and tell the user you did."
        )
    recorded = _journal_entries(state_path)
    if not recorded:
        return
    if not os.path.exists(state_path):
        _kind, _ticket = daw_state.kind_of(state_path)
        how = (f"a person restores it from its branch (`git checkout HEAD -- daw/tickets/{_ticket}/`)"
               if _kind == "ticket" else
               "a backup, or rebuild it from .daw-journal.jsonl; `git checkout` cannot restore a "
               "gitignored file")
        raise Block(
            f"{daw_state.display(state_path)} is gone, but {len(recorded)} transition(s) were recorded for this "
            "repo. Deleting the state does not start a clean run, it destroys the history of the "
            f"one in progress — restore it ({how}) and tell the user what happened."
        )
    try:
        with open(state_path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return
    if not text.strip():
        # Zero bytes is not garbage and it is not absence, and it fell between
        # the two: this check bailed to "unreadable is the other check's
        # business", and that check reads a blank file as a fresh IDLE, because
        # a fresh install genuinely leaves an empty state file behind. So
        # truncating the state — `: > <the state file>`, or any editor saving an
        # empty buffer — produced a repository at IDLE with no ticket and no
        # history, and a write to product source that DEFINE had just refused
        # went through.
        #
        # Which of the two it is, is not a guess: an empty state with nothing in
        # the journal is the install; an empty state with transitions recorded
        # is a history that was destroyed. Counted as the zero entries it now
        # holds, so the comparison below says exactly that.
        history = []
    else:
        try:
            history = (json.loads(text) or {}).get("history") or []
        except (ValueError, AttributeError):
            return                   # unreadable is the other check's business
    # `recorded` is already DISTINCT transitions — `_journal_entries` folds a line
    # written twice, wherever in the file it landed. The comparison used to be
    # against raw lines, which reads a journal line written TWICE as a history
    # entry deleted once, and two hooks racing to append is how that happened.
    # The lock stops the duplicate being written; the fold stops one that was
    # written anyway from bricking the repo with a message pointing at the wrong
    # file.
    seen = recorded
    if len(history) < len(seen):
        raise Block(
            f"{daw_state.display(state_path)} holds {len(history)} history entries but {len(seen)} distinct "
            "transitions were recorded for this repo. History is append-only: a shorter one "
            "means entries were dropped, not that the run got simpler. Restore the state and "
            "tell the user."
        )


def _read_state_or_refuse(state_path):
    """(old_text, old_state) — or raise Block if the file exists and is garbage.

    Treating an unreadable state as a fresh IDLE handed anyone a way around the
    append-only rule: corrupt the file, then write any history you like over the
    "empty" one.
    """
    _check_state_not_erased(state_path)
    if not os.path.exists(state_path):
        return "", _idle_template()
    try:
        with open(state_path, encoding="utf-8") as fh:
            text = fh.read()
        parsed = json.loads(text) if text.strip() else _idle_template()
        if not isinstance(parsed, dict):
            raise ValueError("the state is not a JSON object")
    except (OSError, ValueError) as exc:
        raise Block(
            f"{daw_state.display(state_path)} exists but cannot be read ({exc}). Restore it from "
            "the last good version and redo the transition with the write tool."
        )
    # A ticket's file is checked against daw/state.schema.json before any rule
    # below reads it (#102): a file that breaks it is corrupt state, the same
    # stop as a file that does not parse.
    if text.strip() and daw_state.kind_of(state_path)[0] != "legacy":
        try:
            daw_state.load(state_path)
        except daw_state.Corrupt as exc:
            raise Block(
                f"{exc}. That is corrupt state: restore it from the last good version (`git "
                "checkout` of the ticket's folder, or the last commit DAW made of it)."
            )
    return text, parsed


def _method_write_denied(target, method, repo=None):
    """A write to the method itself, wherever the method actually lives.

    `enforcement_write_denied` asks whether a path is under `.daw/` *in the
    repo*, which is the whole story for a drop-in install and none of it for a
    plugin one: there the method sits in a plugin root shared by every project,
    and every guard on DAW's own files answered "outside the repo, not ours".
    Measured: writes to the plugin's `transition-graph.json`, `hook-gate.py` and
    `validate-transition.py` all returned 0 while a write to `src/app.ts` in the
    same event returned 2 — and with `"PLAN->CLOSEOUT": {"gates": []}` injected
    into that graph, a FEATURE walked PLAN→CLOSEOUT with no spec, threat, tests,
    sast or verify. One write, and DAW stops holding in every repository that
    installs it as a plugin.

    Kept separate from the repo guard because the answer is different: this one
    holds no matter which side of the repo boundary the path falls on.

    **And it covers the plugin ROOT, not only the method inside it.** The first
    version sealed `$PLUGIN/daw` — the rules, the graph, the validators — while
    the files the tool actually EXECUTES sit one level up:
    `$PLUGIN/adapters/claude/hooks/validate-state-transition.sh`, the
    `plugin-hooks.json` that wires it, `.claude-plugin/plugin.json`. None of
    those are under the method and none are in the repo, so every guard answered
    "not ours". Measured: overwriting that one `.sh` with `exit 0` took a single
    `Write`, allowed in any phase including IDLE, after which a write to
    `src/x.py` that had just been refused came back at exit 0 — DAW off, in
    every repository using that plugin, from inside a ticket.

    Only when the method is OUTSIDE the repo. In a drop-in install the method is
    `<repo>/.daw`, whose parent is the repository itself: sealing that would seal
    the user's project, which is the opposite of the deal.
    """
    if not method:
        return None
    root = os.path.realpath(method)
    if repo:
        repo_root = os.path.realpath(repo)
        outside = root != repo_root and not root.startswith(repo_root + os.sep)
        if outside:
            # The plugin root: what the tool loads, hooks and manifest included.
            root = os.path.dirname(root) or root
    if target != root and not target.startswith(root + os.sep):
        return None
    return (
        f"`{os.path.relpath(target, root)}` is part of DAW itself — the method this repository "
        "is being held to, which under a plugin install lives outside the repository and is "
        "shared by every project using it. No phase writes it, and a write here would change "
        "the rules for all of them. To change how DAW is installed, run `install.sh` (or "
        "`uninstall`) yourself, outside the ticket."
    )


# ── The owner of a ticket (#104) ─────────────────────────────────────────────

_TRANSITION_WRITE = re.compile(r"transition\.py\b")
_LEASE_CMD = re.compile(r"\bdaw(?:\.py)?\s+(take|release)\b((?:\s+\S+)*)")
# What separates the commands of one shell line: `;`, `&&`, `||`, `|`, `&`, a
# newline, a subshell's parentheses and backticks. Split even inside quotes, so
# a `bash -c "…; …"` is judged part by part too. A redirection's `&` (`2>&1`,
# `&>`) separates nothing.
_COMMAND_PARTS = re.compile(r"&&|\|\||(?<![<>])&(?!>)|[;|\n()`]")
_RESUME_FLAG = re.compile(r"--resume(?:=|\s+)([A-Za-z0-9._-]+)")
# The flags of `daw take` and `daw release` that take a value: the word after one
# is its value, never the ticket (`release --session X FEAT-007` named X).
_LEASE_VALUE_FLAGS = ("--session", "--repo")


def _lease_args(words):
    """A `daw take|release`'s arguments: its positional words, and its flags' values.

    argparse takes `--session X`, `--session=X` and any unambiguous prefix of
    the flag (`--sess X`) alike, so the hook reads all three the same way.
    """
    out, values, pending = [], {}, None
    for word in words:
        word = word.strip("'\"")
        if pending:
            values[pending], pending = word, None
            continue
        if word.startswith("-"):
            name, eq, value = word.partition("=")
            flag = next((f for f in _LEASE_VALUE_FLAGS if len(name) > 2 and f.startswith(name)),
                        None)
            if flag and eq:
                values[flag] = value
            elif flag:
                pending = flag
            continue
        out.append(word)
    return out, values


def owner_refusal(repo, command, session_id, now=None):
    """The hooks' refusal of a ticket's move by a session that is not its owner.

    `transition.py --write` and `daw release` are refused when the ticket's
    committed `state.json` names an owner whose session is not this one (the
    ticket's local branch, else origin's as last fetched), `daw take` and
    `daw release` with `--session X` when X is not this session, and a
    `daw release` that names no session. A ticket nobody owns is
    judged as before (#104, B1), and an event that names no session is not
    judged here. The heartbeat is read as last fetched: a hook does not reach
    the network. None, or the reason with the remedies.
    """
    if not isinstance(command, str) or not session_id or not repo:
        return None
    # Every part of a compound command is judged on its own: a `daw take` first
    # must not let a `transition.py --write` after it go unjudged.
    for part in _COMMAND_PARTS.split(command):
        reason = _owner_refusal_one(repo, part, session_id, now)
        if reason:
            return reason
    # The split does not read quotes, so a separator inside a quoted argument
    # (`--action 'done (all green)' --write`) puts `transition.py` and its
    # `--write` in different parts. The whole line is judged for a write too.
    return _owner_refusal_one(repo, command, session_id, now, writes_only=True)


def _owner_refusal_one(repo, command, session_id, now, writes_only=False):
    """owner_refusal for one simple command, no `;`, `&&`, `||` or pipe in it.

    `writes_only` judges only a `transition.py --write`, for the whole line.
    """
    import daw_lease
    session = daw_lease.safe_session(session_id)
    ticket, verb = None, None
    lease = None if writes_only else _LEASE_CMD.search(command)
    if lease:
        verb = lease.group(1)
        words, values = _lease_args(lease.group(2).split())
        named = values.get("--session")
        if named is not None and daw_lease.safe_session(named) != session:
            return ("`daw %s --session %s` names a session that is not this one (%s): a "
                    "ticket is %s by the session that works it, with the id the session "
                    "start printed." % (verb, daw_lease._clean(named), session,
                                        "taken" if verb == "take" else "released"))
        if verb == "take":
            return None
        ticket = next((w for w in words if daw_state.ticket_id_ok(w)), None)
    elif _TRANSITION_WRITE.search(command) and "--write" in command:
        # The script checks its own `--session` against the owner (#167); under
        # a hook that id is this session's, never one copied from the owner.
        named = _lease_args(command.split())[1].get("--session")
        if named is not None and daw_lease.safe_session(named) != session:
            return ("`transition.py --session %s` names a session that is not this one (%s): "
                    "a ticket is written by the session that works it, with the id the "
                    "session start printed." % (daw_lease._clean(named), session))
        resume = _RESUME_FLAG.search(command)
        if resume:
            ticket = resume.group(1)
        else:
            kind, _, ticket = daw_state.resolve(repo)[:3]
            if kind != "ticket":
                return None
    if not daw_state.ticket_id_ok(ticket):
        return None
    # The ticket's own branch when the command names it, local or origin's as
    # last fetched (a clone with no local branch of it); else this checkout.
    ref = daw_lease.ticket_ref(repo, ticket) \
        if (lease or _RESUME_FLAG.search(command)) else None
    owner = daw_lease.owner_at(repo, ref or "HEAD", ticket)
    if not owner or owner.get("session") == session:
        if verb == "release" and named is None:
            return ("`daw release %s` names no session: a ticket is released by the session "
                    "that owns it, with `--session %s`." % (ticket, session))
        return None
    beat, note = daw_lease.heartbeat_here(repo, ticket)
    now = daw_lease.real_clock() if now is None else now
    return ("this session (%s) does not own the ticket. %s"
            % (session, daw_lease.refusal(ticket, owner, beat, now, note=note)))


def run_scope_denied(root, state_path, state_real, targets, lexicals, tool_name, tool_input):
    """The refusal for a write a run (#110) may not make, or None: a target
    under another ticket's folder, a write while the ticket is in a phase
    other than the run's, or a state write that appends an arrow of another
    ticket or out of another phase (`daw_state.run_scope_reason`)."""
    for target, lexical in zip(targets, lexicals):
        for path in (target, lexical):
            reason = daw_state.run_scope_reason(root, path=path)
            if reason:
                return reason
    old_text, old_state = _read_state_or_refuse(state_path)
    phase = old_state.get("phase", IDLE)
    if state_real in targets:
        new_state = _parse_new_state(_reconstruct_new_text(tool_name, tool_input, old_text))
        if len(new_state.get("history") or []) > len(old_state.get("history") or []):
            moved = new_state.get("ticket") or old_state.get("ticket")
            return daw_state.run_scope_reason(
                root, transition=(moved, phase, new_state.get("phase", IDLE)))
    return daw_state.run_scope_reason(root, phase=phase)


def block_scope_denied(root, targets, lexicals):
    """The refusal for a write of a block's run (#118) to a file its block does
    not list, or None: judged on where the path leads and on its name, and
    outside the repository too, where another block's worktree is. A value that
    names no block, or a spec that cannot be read, refuses every write."""
    value = daw_state.run_block()
    if value is None:
        return None
    head = "this run works on block %s alone (DAW_RUN_BLOCK)" % value
    number = daw_state.block_number(value)
    if number is None:
        return head + ", and that is not the number of a block, so no write can be its own."
    daw_tests = _daw_module("daw_tests")
    ticket = daw_tests.current_ticket(root)
    if not ticket:
        return head + ", and no ticket is in progress here, so no spec lists its files."
    try:
        block = daw_tests.find_block(daw_tests.read_blocks(root, ticket), number)
    except daw_tests.Refused as why:
        return "%s, and %s: with no list of its files, every write is refused." % (head, why)
    normal = _daw_module("block_graph").normal
    files = {normal(f) for f in block["files"]}
    for target, lexical in zip(targets, lexicals):
        for path in (target, lexical):
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if _outside_repo(path, root) or rel not in files:
                return ("%s, and `%s` is not one of the files block %d lists: %s. If the block "
                        "cannot be done without it, say so in your report and end."
                        % (head, path if _outside_repo(path, root) else rel, number,
                           ", ".join("`%s`" % f for f in sorted(files)) or "none"))
    return None


def decide_pre(state_path, graph_path, tool_name, tool_input, paths, repo=None, raw_tool=None,
               method=None):
    """PreToolUse: judge a pending write. `paths` is every path the event names.

    Every candidate is judged, not just the first one found: an envelope
    carrying a harmless `file_path` next to the real `path` bought a free write
    while the gate looked at the decoy.
    """
    root = os.path.realpath(repo) if repo else os.path.realpath(daw_state.root_of(state_path))
    state_real = os.path.realpath(state_path)

    named = [pth for pth in paths if isinstance(pth, str) and pth]
    targets = [resolve_in_repo(pth, root) for pth in named]
    # The same paths unresolved: the sealed lists are about names, and following
    # a symlink first answers the question about a different name.
    lexicals = [lexical_in_repo(pth, root) for pth in named]
    if not targets:
        return None                                   # no path to judge

    # Is this event a WRITE at all?
    #
    # It has to be asked, because not every tool a hook sees is one. Claude's
    # matcher filters to Edit|Write|NotebookEdit before the gate is ever called,
    # so the question never came up; Copilot's preToolUse carries no matcher and
    # hands over EVERY tool. Reads and directory listings arrived here with a
    # path, were judged as writes, and were refused — including the agent trying
    # to read `.daw/rules/classify.instructions.md`, the very file that tells it
    # what CLASSIFY may do.
    #
    # An agent that cannot read is not a guarded agent, it is a broken one. And
    # this failed in the direction that looks like working: the refusals were
    # real, the wording was DAW's, and the pipeline appeared to be enforcing
    # something.
    # `raw_tool` is what the harness actually called. `tool_name` may be the
    # canonical verb hook-gate rewrote it to, which says "Edit" for anything it
    # did not recognise — judging on that made every read a write.
    _verb = (raw_tool if raw_tool is not None else tool_name or "").lower()
    payload_writes = (tool_input.get("content") is not None
                      or "old_string" in tool_input or "new_string" in tool_input)
    reading = _verb in READ_TOOLS or any(r in _verb for r in READ_VERBS)
    writing = payload_writes or not reading

    # Asked BEFORE the early return below, because that return is exactly what
    # let this through: under a plugin install the method is outside the repo,
    # so "nothing here is in the repository" was true of a write to DAW's own
    # graph. The scratch path the corrupt-state recovery prescribes is not under
    # the method root, so that door stays open.
    #
    # And asked only of a WRITE, which is why the question above had to move up
    # here. This guard was hoisted to the top of the function to close the
    # plugin hole and left ahead of it, so on Copilot — whose preToolUse carries
    # no matcher — it refused every READ of a path under the method. Measured
    # live: the sessionStart hook injects "read `.daw/orchestrator.md` now and
    # run its Boot Sequence", and the very next tool call came back "DAW blocked
    # this write: orchestrator.md is part of DAW itself". The agent could not
    # load the state machine it was being held to, so nothing enforced a phase
    # and the run looked like DAW was not installed at all — while the refusals
    # printed DAW's own words. Sealing the method against writes is the rule;
    # sealing it against reads is the method refusing to be read.
    if writing:
        for target in targets:
            denied = _method_write_denied(target, method, repo)
            if denied:
                return denied

        # A block's run (#118) writes its block's files and nothing else, and
        # that is asked of a path outside the repository too: another block's
        # worktree is one.
        reason = block_scope_denied(root, targets, lexicals)
        if reason:
            return reason

    # Nothing this event names is in the repository, so none of it is DAW's to
    # judge. The per-target guards below already say that — but they run after
    # the state is read, and a corrupt state refuses before any target is looked
    # at. That turned the one recovery this product prescribes into a painted
    # door: the refusal tells the model to write the corrected state to a scratch
    # path OUTSIDE the repo and hand the user a copy command, and then the same
    # guard refuses that write too. Measured live — the model tried exactly what
    # it had just been told to do, and was stopped.
    #
    # This does not soften the corrupt-state rule. Every path inside the repo,
    # the state file first, stays refused until a human restores it.
    #
    # Judged on BOTH readings of each path. A `.daw` symlinked to a directory
    # outside the repository made every write to the method resolve outside it,
    # so this returned "none of it is DAW's to judge" about DAW's own graph —
    # while `src/app.ts` in the same phase was refused. A path that is in the
    # repo under either reading is one this has to look at.
    if (all(_outside_repo(t, root) for t in targets)
            and all(_outside_repo(lex, root) for lex in lexicals)):
        return None

    # A run (#110) is held to its ticket and its phase before anything else is
    # asked of the write: outside a run this is a no-op.
    if writing and daw_state.run_scope() is not None:
        reason = run_scope_denied(root, state_path, state_real, targets, lexicals,
                                  tool_name, tool_input)
        if reason:
            return reason

    # Judge the source guard on every target that is NOT the state file, always.
    # Returning early once the state was recognised meant an envelope naming the
    # state alongside the real target bought a write that nothing looked at —
    # the mirror image of the decoy this function was written to close.
    _, disk = _read_state_or_refuse(state_path)
    _check_ticket_proof(state_path)
    phase = disk.get("phase", IDLE)
    for target, lexical in zip(targets, lexicals):
        if writing:
            reason = (ticket_folder_write_denied(target, root)
                      or ticket_folder_write_denied(lexical, root))
            if reason:
                return reason
        if target == state_real:
            continue
        if not writing:
            continue                      # a read cannot violate a write rule
        # Asked FIRST, and separately from the phase rule, because it does not
        # depend on the phase: DAW's own machinery is not writable from inside
        # the pipeline, in CODE and CLOSEOUT as much as anywhere else.
        reason = enforcement_write_denied(target, root, phase)
        if reason:
            return reason
        # …and under the name it was written as, which is a different question
        # whenever a symlink stands between the two.
        if lexical != target:
            reason = enforcement_write_denied(lexical, root, phase)
            if reason:
                return reason
        reason = source_write_denied(target, root, phase)
        if reason:
            return reason
        reason = quickfix_scope_denied(target, root, disk)
        if reason:
            return reason
        reason = red_receipt_missing(target, root, disk)
        if reason:
            return reason
        reason = sealed_artifact_denied(target, root, disk)
        if reason:
            return reason
        reason = family_index_write_denied(target, root, tool_name, tool_input)
        if reason:
            return reason
        # Last, so a write refused for another reason records no step.
        reason = sensitive_write_denied(target, root, disk, state_path, graph_path)
        if reason:
            return reason

    # The state file keeps failing closed on an unknown verb: reconstructing it
    # is what decides, and `_reconstruct_new_text` refuses anything it cannot
    # replay. A READ of the state is harmless and is not reconstructed.
    if state_real in targets and writing:
        old_text, old_state = _read_state_or_refuse(state_path)
        new_text = _reconstruct_new_text(tool_name, tool_input, old_text)
        new_state = _parse_new_state(new_text)
        graph = graph_of_edge(graph_path, old_state, new_state)
        validate(old_state, new_state, graph, tool_name=tool_name, max_appended=1,
                 state_path=state_path)
        # The claim is legal. Is it backed?
        #
        # This used to be asked by transition.py alone — the helper the model is
        # asked to use — so the one gate that rests on evidence rested on the
        # model choosing the cooperative path. A plain Write of the same state,
        # judged right here, was allowed: exit 2 through the helper, exit 0
        # through the hook. A guarantee with a polite way around it is a
        # promise, which is the distinction this whole repository is about.
        # Newly claimed, PLUS what the edge being taken requires. The closing
        # edge is the case that made the difference matter: `CLOSEOUT->IDLE`
        # demands `commit` and `pr`, and the write that takes it claims nothing
        # — the gates were turned on earlier and are being SPENT here. So the two
        # gates that ask the world outside the repo were asked only on the write
        # that turned them on, and never on the write that cashed them. Between
        # those two writes the commit can be amended away and the pull request
        # closed, and the closeout would still pass.
        owed = list(_gates_newly_claimed(old_state, new_state))
        _oh, _nh = (old_state.get("history") or []), (new_state.get("history") or [])
        if len(_nh) > len(_oh):
            record_edge(state_path, old_state, new_state, graph, _nh[len(_oh):])
            # What the edge passed, computed again before anything rests on it.
            reason = passed_refusal(root, new_state, graph, _nh[len(_oh):])
            reason = reason or claim_refusal(root, new_state, graph, _nh[len(_oh):])
            if reason:
                return reason
            _edges = _effective_edges(graph,
                                      new_state.get("tier") or old_state.get("tier"))
            _cfg = _edges.get("%s->%s" % (old_state.get("phase", IDLE),
                                          new_state.get("phase", IDLE)))
            if isinstance(_cfg, dict):
                owed.extend(g for g in _cfg.get("gates") or [] if g not in _passing(_nh[-1]))
        reason = gate_evidence_missing(root, new_state, sorted(set(owed)))
        if reason:
            return reason
        if len(_nh) > len(_oh):
            reason = second_arrow_in_one_turn(root, old_state, new_state)
            if reason:
                return reason
            reason = goback_gate(root, old_state, new_state, graph)
            if reason:
                return reason
            reason = context_check_missing(root, old_state, new_state)
            if reason:
                return reason
            reason = impact_receipt_missing(root, old_state, new_state)
            if reason:
                return reason
            reason = impact_scan_receipt_missing(root, old_state, new_state)
            if reason:
                return reason
            reason = decisions_record_missing(root, old_state, new_state)
            if reason:
                return reason
            reason = facts_recheck_missing(root, old_state, new_state)
            if reason:
                return reason
            reason = family_split_pause_missing(root, old_state, new_state)
            if reason:
                return reason
            reason = scope_undecided(root, old_state, new_state)
            if reason:
                return reason
            reason = config_record_missing(root, old_state, new_state)
            if reason:
                return reason
            reason = what_missing(root, old_state, new_state)
            if reason:
                return reason
            reason = specs_missing(root, old_state, new_state, state_path)
            if reason:
                return reason
            reason = _check_ticket_registered(root, old_state, new_state, state_path)
            if reason:
                return reason
            reason = split_parent_held(root, old_state, new_state, state_path)
            if reason:
                return reason
            _record_arrow(root)
        else:
            # No fresh edge: an in-phase update. The only field one of those
            # may move that a gate cares about is `block`, and moving it is
            # what spends the finished block's reviews.
            reason = block_review_missing(root, old_state.get("block"),
                                          new_state.get("block"))
            if not reason and new_state.get("block") != old_state.get("block"):
                record_added(state_path, old_state, graph)
                reason = added_refusal(root, new_state, graph)
            if reason:
                return reason
    return None


# ── One arrow per turn ───────────────────────────────────────────────────────
#
# "NEVER run more than one phase transition in a single response. Finish the
# current phase, show the closing summary, wait for EXPLICIT confirmation."
# The orchestrator states it as hard, and said how it was enforced: "the state
# is written once per arrow either way, and the hook refuses a write that
# appends two."
#
# That covers one of the two ways to break it. Measured on a live run: three
# separate writes, one entry each, thirty-seven seconds apart, on a single
# "avanti" — the split closed, the sub-ticket opened, and DEFINE entered, with
# the user having approved only the first. Each write was legal on its own and
# nothing compares writes across a response.
#
# The turn counter the commit gate needed is the signal that was missing. Under
# `autopilot` this does not apply: there the arrows are supposed to run without
# anyone between them, which is what that mode was opted into.
def _turn_file(root):
    return os.path.join(root or ".", ".daw-sessions", "turn")


def _turn_now(root):
    try:
        with open(_turn_file(root), encoding="utf-8") as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return None


def _record_arrow(root):
    turn = _turn_now(root)
    if turn is None:
        return
    try:
        path = os.path.join(root, ".daw-sessions", "last-arrow")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(str(turn))
    except OSError:
        pass                            # bookkeeping never decides a write


def second_arrow_in_one_turn(root, old_state, new_state):
    """The reason to refuse a second transition in one response, or None."""
    autonomy = new_state.get("autonomy") or old_state.get("autonomy")
    if daw_state.is_autopilot(autonomy):
        return None
    turn = _turn_now(root)
    if turn is None:
        # No turn signal from this tool. Silence rather than a refusal: a guard
        # that fires because a counter is missing refuses every write on every
        # harness that does not write one.
        return None
    try:
        with open(os.path.join(root, ".daw-sessions", "last-arrow"), encoding="utf-8") as fh:
            last = int(fh.read().strip())
    except (OSError, ValueError):
        return None
    if last != turn:
        return None
    return (
        "a transition already landed in this turn (%s → %s), and `step-by-step` means every arrow "
        "waits for the user.\n"
        "Show the closing summary for the arrow you just took, END YOUR TURN, and take the next "
        "one once they have answered. Do NOT batch the rest of the pipeline into this response: "
        "approving one step is not approving the ones after it, and a run that crosses three "
        "phases on one \"go ahead\" was approved once and recorded as three decisions.\n"
        "If the user wants the arrows to stop waiting, that is `autonomy: autopilot`, decided in "
        "CLASSIFY with the cost stated." % (old_state.get("phase", IDLE),
                                            new_state.get("phase", IDLE)))


def goback_gate(root, old_state, new_state, graph):
    """A backward edge under `step-by-step` carries its reason on disk — and, when
    that reason is a question, the user's turn.

    § Going back (state.instructions.md) has two lanes: a CORRECTION — a
    validator or review named a defect, nothing is the user's to decide —
    announces the move and takes it; a QUESTION is asked BEFORE the edge and
    taken with the answer in hand. Both lanes lived only in prose, and the fix
    that introduced the second one touched only `.md` files — so a live run
    took PLAN's return edge first and asked after, exactly the shape the prose
    forbids, and nothing could refuse it: the one-arrow-per-turn counter only
    ever compares a SECOND arrow, and the first arrow of any turn lands free.

    So the reason gets the commit gate's treatment. The model writes it to
    `.daw-work/goback-proposal.txt` (the runtime that IS writable), naming the
    edge and opening with its lane — `correction:` or `ask:`. A correction
    passes with the file as its record. A question passes only when the seal
    the turn hook stamps (`.daw-sessions/goback-seen`, where the model cannot
    write) matches the proposal's bytes — which can only be true if that exact
    question was on screen before the user answered.

    Where no turn hook is wired (`.daw-sessions/turn` absent — a tool with no
    UserPromptSubmit equivalent), this returns None: a guard that fires because
    a counter is missing refuses every backward edge on every harness that does
    not write one. That gap is declared, not smoothed over — the same sentence
    POST_CANNOT_BLOCK gets.
    """
    old_h = old_state.get("history") or []
    new_h = new_state.get("history") or []
    if len(new_h) != len(old_h) + 1:
        return None                     # not a single fresh edge; validate() owns the rest
    entry = new_h[-1] if isinstance(new_h[-1], dict) else {}
    frm, to = entry.get("from"), entry.get("to")
    tier = new_state.get("tier") or old_state.get("tier")
    if not (frm and to and tier):
        return None
    try:
        edges = _effective_edges(graph, tier)
    except Block:
        return None                     # a malformed graph is validate()'s finding
    cfg = edges.get("%s->%s" % (frm, to))
    if not (isinstance(cfg, dict) and cfg.get("clears")):
        return None                     # forward edges have their own approvals
    autonomy = new_state.get("autonomy") or old_state.get("autonomy")
    if daw_state.is_autopilot(autonomy):
        return None                     # opted into with the cost stated out loud
    if _turn_now(root) is None:
        return None                     # no turn signal from this tool: declared above
    proposal = os.path.join(root, ".daw-work", "goback-proposal.txt")
    try:
        with open(proposal, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return (
            "%s->%s goes back a phase under `step-by-step`, and nothing on disk shows the user was "
            "told. Write the reason to .daw-work/goback-proposal.txt first, naming the edge "
            "('%s -> %s') and opening with its lane: 'correction: <the defect a validator or "
            "review named>' when nothing is the user's to decide — announce it and go — or "
            "'ask: <the question>' when something is, which ends your turn and takes the edge "
            "WITH their answer in hand (state.instructions § Going back)." % (frm, to, frm, to))
    if ("%s -> %s" % (frm, to)) not in text and ("%s->%s" % (frm, to)) not in text:
        return (
            "the go-back proposal on disk does not name this edge (%s -> %s), so it is not this "
            "move's reason. Rewrite .daw-work/goback-proposal.txt for the edge being taken — a "
            "reason that fits any edge explains none." % (frm, to))
    lane = text.strip().split(":", 1)[0].strip().lower()
    if lane == "correction":
        return None
    if lane == "ask":
        seen = os.path.join(root, ".daw-sessions", "goback-seen")
        try:
            with open(seen, encoding="utf-8") as fh:
                sealed = fh.read().strip()
        except OSError:
            sealed = None
        if sealed == hashlib.sha256(text.strip().encode("utf-8")).hexdigest():
            return None
        # …or `daw unpark <ID> --approve` approved these exact bytes (#109):
        # the journal's approval carries the proposal's digest, so approving
        # one question never passes another.
        _ticket = new_state.get("ticket") or old_state.get("ticket")
        if daw_state.ticket_id_ok(_ticket):
            import daw_park
            if daw_park.approved(root, _ticket, text):
                return None
        return (
            "this go-back proposal is a question ('ask:'), and the question has not been in "
            "front of the user yet — or changed after it was. Show it, END YOUR TURN, and take "
            "%s -> %s with their answer in hand; the seal is written when they speak, or park it "
            "with `daw park <ID> --go-back` and take the edge once `daw unpark <ID> --approve` "
            "approved it. Executing "
            "the loop first and asking after is the exact shape this gate exists to stop "
            "(measured live)." % (frm, to))
    return (
        "the go-back proposal's first word decides its lane, and %r is neither 'correction' nor "
        "'ask'. A correction is a defect a validator or review named (announce and go); a "
        "question is the user's (show it and wait). Pick the one that is true — a mislabelled "
        "question stays on disk, in a file the audit reads." % lane)


def _evidence_path(root, ticket, name):
    """Where a gate reads the evidence `name`: the agent's draft in
    `.daw-work/` while it is there, else the copy DAW took into the ticket's
    `evidence/` when the edge accepted it (#103, B1), which a clone has."""
    draft = os.path.join(root, ".daw-work", name)
    proof = daw_state.proof_ticket_for(root, ticket)
    if proof and not os.path.exists(draft):
        return os.path.join(daw_state.evidence_dir(root, proof), name)
    return draft


def context_check_missing(root, old_state, new_state):
    """The classify edge carries proof the repo's own config was compared to
    what the context file tells DAW — or it does not leave CLASSIFY.

    `daw-context-check` is the step the rules order once per ticket, in
    CLASSIFY, and the rules were where it lived: prose. Measured twice, on two
    general runs two weeks apart, the same model skipped it both times and
    nothing anywhere could tell — the skill is read-only, so no write existed
    for a hook to judge, and no artifact existed for an audit to miss. A rule
    only prose enforces is a rule the least obedient model in the fleet
    decides about, and that model is the one the rule was written for.

    So the step now leaves the one thing a gate can ask for: a file. The skill
    lands its findings — or the sentence that there were none — at
    `.daw-work/context-check-{ticket}.md`, and the edge out of CLASSIFY does
    not open without it. The file is model-written, so this is the receipt's
    honest bargain (`daw_receipt.py` says it plainly): it does not prove the
    comparison was good, it makes skipping it a deliberate act that leaves no
    file where the record demands one.
    """
    old_h = old_state.get("history") or []
    new_h = new_state.get("history") or []
    if len(new_h) != len(old_h) + 1:
        return None                     # not a single fresh edge; validate() owns the rest
    entry = new_h[-1] if isinstance(new_h[-1], dict) else {}
    if entry.get("from") != "CLASSIFY" or entry.get("to") != "DEFINE":
        # Only the edge into the building lane. DISCOVERY explores and runs no
        # stack commands, so it has nothing for the comparison to protect; FREE
        # never takes this edge at all. A gate wider than its reason is noise,
        # and noise is how gates get routed around.
        return None
    ticket = new_state.get("ticket") or entry.get("ticket")
    names = ["context-check-%s.md" % ticket] if ticket else []
    names.append("context-check.md")
    for name in names:
        path = _evidence_path(root, ticket, name)
        try:
            with open(path, encoding="utf-8") as fh:
                if fh.read().strip():
                    return None
        except OSError:
            continue
    return (
        "CLASSIFY ends with the context check, and nothing on disk shows it ran. Run "
        "`Skill(daw-context-check)` — it compares what this repo's own config declares "
        "(linters, type checkers, CI, pre-commit) against what the context file tells DAW — "
        "and write its findings, or the line 'Nothing to report: the context file matches "
        "the repo.', to `.daw-work/%s`. Then take this edge again." % names[0])


def impact_receipt_missing(root, old_state, new_state):
    """In a family repo, CLASSIFY does not end until the whole family was
    looked at — and the edge out carries the proof.

    The multirepo v1 shipped the impact question as workspace prose, and the
    prose survived exactly as long as the demo that showcased it: a rule only
    a repo's AGENTS.md carries binds one repo, not the method. This gate binds
    the method: on CLASSIFY→DEFINE, when the repo declares `## Repo family`,
    the edge demands the verdict file (`.daw-work/impact-<ticket>.md`) AND its
    receipt — which `family_impact.py --validate` writes only after checking
    the verdict against family facts read fresh at every member's default
    branch, from the forge and without cloning, each repo recorded at its SHA
    and with how it was read. Every member accounted for — impacted, or
    excluded with a reason — or no DEFINE.

    Repos with no family section never see this gate: single-repo flow,
    untouched. The receipt is content-hashed, so editing the verdict after
    validating it kills the receipt — the same bargain every gate here makes.
    """
    old_h = old_state.get("history") or []
    new_h = new_state.get("history") or []
    if len(new_h) != len(old_h) + 1:
        return None
    entry = new_h[-1] if isinstance(new_h[-1], dict) else {}
    if entry.get("from") != "CLASSIFY" or entry.get("to") != "DEFINE":
        return None
    try:
        agents = open(os.path.join(root, "AGENTS.md"), encoding="utf-8").read()
    except OSError:
        return None
    if not re.search(r"^##\s+Repo family\s*$", agents, re.MULTILINE | re.IGNORECASE):
        return None                     # no family — the single-repo flow owns this edge
    ticket = new_state.get("ticket") or entry.get("ticket")
    name = "impact-%s.md" % ticket if ticket else "impact.md"
    path = _evidence_path(root, ticket, name)
    try:
        content = open(path, encoding="utf-8").read()
    except OSError:
        content = ""
    ask = (
        "this repo belongs to a family, and CLASSIFY ends with the impact analysis. "
        "Run `python3 .daw/scripts/family_impact.py --ticket %s` (it clones what is "
        "missing and reads every member fresh), write the verdict — every member "
        "impacted or `Sin impacto: <reason>` — to `.daw-work/%s`, validate it with "
        "`--validate .daw-work/%s`, then take this edge again."
        % (ticket or "<ticket>", name, name))
    if not content.strip():
        return "no impact verdict is on disk: " + ask
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
    receipt = "impact-validated-%s" % digest
    if not any(os.path.exists(os.path.join(where, receipt)) for where in (
            _receipts_dir(root, ticket),
            daw_state.evidence_dir(root, daw_state.proof_ticket_for(root, ticket)))):
        return (
            "the impact verdict at .daw-work/%s has no receipt for its CURRENT "
            "content — it was never validated, or it was edited after. " % name) + ask
    return None


def facts_recheck_missing(root, old_state, new_state):
    """A Spec's facts still hold after the branch took the default branch (#152).

    On every edge forward out of CODE or VERIFY: `daw_facts.refusal`, the one
    answer `daw verify` also prints. When the merge base with the default
    branch moved since the Spec was approved, check_facts runs again on the
    Spec at the new merge base (never at HEAD, whose code the branch's own
    blocks rewrite), and a fact that held then and does not now is named as
    unverified until the Spec is corrected in PLAN and validated again. A step
    back (to PLAN, or VERIFY → CODE) is never refused: it is the way out.
    A ticket approved before #152, or with no `spec` receipt, is not asked.
    """
    old_h = old_state.get("history") or []
    new_h = new_state.get("history") or []
    if len(new_h) != len(old_h) + 1:
        return None
    entry = new_h[-1] if isinstance(new_h[-1], dict) else {}
    if entry.get("from") not in ("CODE", "VERIFY") or entry.get("to") not in ("VERIFY",
                                                                            "CLOSEOUT"):
        return None
    if entry.get("from") == entry.get("to"):
        return None
    ticket = new_state.get("ticket") or old_state.get("ticket") or entry.get("ticket")
    if not ticket:
        return None
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import daw_facts
    except ImportError:
        return ("daw_facts.py, which checks the Spec's facts again, could not be loaded: "
                "the facts could not be checked again")
    return daw_facts.refusal(root, ticket)


def impact_scan_receipt_missing(root, old_state, new_state):
    """A new Spec leaves PLAN with the impact scanner's result, validated (#152).

    On PLAN → CODE, for a ticket whose Spec was approved under #152 (its
    `spec` receipt carries `facts:`): the scan `daw-impact-scanner` wrote to
    `.daw-work/impact-scan-<ticket>.md` (or the copy in the ticket's
    evidence), of the Spec as it is sealed now, with the receipt
    `impact_scan.py --validate` writes for its current content. Follows
    `impact_receipt_missing`: a verdict file, a content-hashed receipt and an
    edge. A ticket approved before #152 is not asked. `claim_refusal` asks it
    too, of a Spec claimed after that edge (#285).
    """
    old_h = old_state.get("history") or []
    new_h = new_state.get("history") or []
    if len(new_h) != len(old_h) + 1:
        return None
    entry = new_h[-1] if isinstance(new_h[-1], dict) else {}
    if entry.get("from") != "PLAN" or entry.get("to") != "CODE":
        return None
    return _scan_missing(
        root, new_state.get("ticket") or old_state.get("ticket") or entry.get("ticket"),
        "a new Spec leaves PLAN with the impact scanner's result", "take this edge")


def _scan_missing(root, ticket, rule, then):
    """Why the impact scan of the ticket's Spec is not there, validated and of the
    Spec as it is sealed now; None when it is, or when it is not asked for.
    `rule` says who asks, and `then` what to do again."""
    if not ticket:
        return None
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import daw_facts
        import impact_scan
    except ImportError:
        return "impact_scan.py, which checks the impact scan, could not be loaded"
    if not daw_facts.applies(root, ticket):
        return None
    name = impact_scan.scan_name(ticket)
    path = _evidence_path(root, ticket, name)
    try:
        content = open(path, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        content = ""
    ask = ("Run the `daw-impact-scanner` agent on the Spec (the file, not the conversation): "
           "it writes `.daw-work/%s`. Validate it with `python3 .daw/scripts/impact_scan.py "
           "--validate .daw-work/%s --spec <the Spec>`, answer what it asks in the Spec "
           "(`IMP-NN → …`, which means scanning again), then %s again."
           % (name, name, then))
    if not content.strip():
        return "%s, and none is on disk. " % rule + ask
    why = impact_scan.header_problem(root, content, ticket)
    if why:
        return why + ". " + ask
    receipt = impact_scan.receipt_name(content)
    if not any(os.path.exists(os.path.join(where, receipt)) for where in (
            _receipts_dir(root, ticket),
            daw_state.evidence_dir(root, daw_state.proof_ticket_for(root, ticket)))):
        return ("the impact scan at .daw-work/%s has no receipt for its CURRENT content: it was "
                "never validated, or it was edited after. " % name) + ask
    return _receipt_unwitnessed(root, receipt, ticket)


def decisions_record_missing(root, old_state, new_state):
    """CODE does not close without `docs/daw/specs/decisions-{ticket}.md` on disk.

    The rule that approved assumptions land in that file — decision, who
    approved it, date, which block — shipped as prose in the block loop, and
    the first general run after it shipped produced a ticket with a stack
    decision, two accepted risks and an approved split, and no decisions file
    anywhere: every approval lived in a picker the record cannot see. The
    phase's own exit is the one place a file can be demanded, so it is
    demanded here — and a run with nothing to record says so IN the file,
    which turns \"nobody wrote it\" and \"there was nothing to write\" into
    different states on disk. They were indistinguishable, and the difference
    is what an audit is.
    """
    old_h = old_state.get("history") or []
    new_h = new_state.get("history") or []
    if len(new_h) != len(old_h) + 1:
        return None
    entry = new_h[-1] if isinstance(new_h[-1], dict) else {}
    if entry.get("from") != "CODE" or entry.get("to") not in ("VERIFY", "CLOSEOUT"):
        return None
    ticket = new_state.get("ticket") or old_state.get("ticket") or entry.get("ticket")
    if not ticket:
        return None                     # an unnamed run is refused elsewhere, with its own reason
    path = os.path.join(root, "docs", "daw", "specs", "decisions-%s.md" % ticket)
    try:
        with open(path, encoding="utf-8") as fh:
            if fh.read().strip():
                return None
    except OSError:
        pass
    return (
        "CODE is closing and `docs/daw/specs/decisions-%s.md` does not exist. Every decision "
        "the user approved during implementation — an assumption reviewed, a risk accepted, a "
        "threshold chosen — belongs in that file (`decision — who approved it — date — which "
        "block`), because an approval that lives only in the conversation is a decision the "
        "record denies. If genuinely nothing was decided outside the approved documents, the "
        "file says that: 'No decisions were approved outside the spec during this ticket.' "
        "Write it, commit it with the closeout, and take this edge again." % ticket)


def _claim_names(entry):
    """The gates the action of a claim event names, or None when it is no claim."""
    action = entry.get("action")
    m = re.match(r"claim:\s*(.+)$", action.strip()) if isinstance(action, str) else None
    return m and [g.strip() for g in m.group(1).split(",") if g.strip()]


def _claim_event_ok(entry, key, blessed, state_path, new_state):
    """A `src == dst` history entry is a claim EVENT — the audit record of a
    gate (re-)earned in phase. It is held to the same standard as an edge:
    its action names the gates (`claim: <gate>[, <gate>…]`), the names are
    real, and — outside the journal-blessed window — every named gate has its
    receipt on disk. Without the receipt demand, a hand-written history could
    append `claim: define` and launder a gate no validator ever saw; measured
    nowhere yet, refused before it can be."""
    names = _claim_names(entry)
    if names is None:
        raise Block(
            f"a transition must go somewhere: {key}. The one in-phase entry the history "
            "accepts is a claim event — `action: \"claim: <gate>[, <gate>…]\"` — which is "
            "what `.daw/scripts/transition.py --claim <gate>` writes.")
    unknown = [g for g in names if g not in GATE_EVIDENCE]
    if not names or unknown:
        raise Block(
            f"the claim event at {key} names "
            + (f"unknown gate(s) {', '.join(unknown)}" if unknown else "no gate")
            + ". Known: " + ", ".join(sorted(GATE_EVIDENCE)))
    if not blessed and state_path:
        reason = gate_evidence_missing(daw_state.root_of(state_path),
                                       new_state, names)
        if reason:
            raise Block(
                "the claim event for %s carries no evidence: %s A claim in the history "
                "is an audit record, and an audit record nothing backs is exactly the "
                "laundering it exists to prevent." % (", ".join(names), reason))


def finished_block(old_block, new_block):
    """The number of the block a move of the marker declares finished, or None
    when the move finishes none. Its review is `review-block-<that>.md`, read
    by `block_review_missing` and copied into the ticket's `evidence/` by
    `transition.py` (#103) from this one answer, so the two name one file."""
    if new_block == old_block:
        return None                     # rewriting the same value decides nothing
    if new_block is None:
        if not old_block:
            return None                 # clearing a marker that was never set
        return old_block.split("/", 1)[1]         # "K/M" -> the last block, M
    return new_block.split("/", 1)[0]             # "N/M" -> the block being declared done


def block_review_missing(root, old_block, new_block):
    """Advancing the block marker spends that block's two reviews — on disk.

    The block loop's two-stage review (module-verifier, then arch-auditor) is
    what makes \"whoever reviews is not whoever wrote\" true, and it lived in
    prose. Measured on a general run: the arch-auditor died mid-audit and the
    orchestrator reviewed its own block \"quickly, myself\"; one block earlier
    it had overridden the module-verifier's FAIL with its own recount. Both
    times the marker advanced and the record kept no trace that the
    independent review had collapsed into self-judgement.

    So the marker is now the gate: `--block N/M` means block N is FINISHED,
    and finishing includes landing both verdicts at
    `.daw-work/review-block-N.md` — a `verifier:` line and an `arch:` line.
    Model-written, like every receipt in `.daw-work/` (the bargain is stated
    in `daw_receipt.py`): it does not prove the reviews were independent, it
    makes their absence a fact on disk instead of a gap in a conversation.
    A side effect that is not an accident: setting `1/M` on ENTERING the
    phase — the misreading every live run makes — is refused with the
    semantics spelled out.
    """
    finished = finished_block(old_block, new_block)
    if finished is None:
        return None
    path = _evidence_path(root, daw_state.proof_ticket(root), "review-block-%s.md" % finished)
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        text = ""
    low = text.lower()
    if "verifier:" in low and "arch:" in low:
        return None
    return (
        "the block marker means block %s is FINISHED — reviews included — and "
        "`.daw-work/review-block-%s.md` does not carry both verdicts. Land the two reviews "
        "there first: a `verifier:` line with the module-verifier's verdict (spec compliance "
        "and the TDD evidence) and an `arch:` line with the arch-auditor's (conventions "
        "against AGENTS.md). If you are ENTERING the phase, do not set the marker at all — "
        "it is written after a block finishes, not before it starts. And if a review agent "
        "died, dispatch it again: your own reading of your own block is not one of the two "
        "verdicts." % (finished, finished))


# ── The family index: the document that cannot lie ───────────────────────────
#
# A multirepo initiative's parent is a committed document in the family's
# workspace repo — never a state, because states are one per directory and
# deliberately unshared. Its rows are one repo each, and the row's `status`
# column is the one thing in this method that speaks for OTHER repositories.
# Nothing here ever writes into those repositories (outside the repo is not
# ours); what is held instead is the sentence: **a row may say `done` only
# when the forge confirms that repo's child PR merged.** The epic that cannot
# be dragged to the Done column — which is the whole reason the parent exists.
FAMILY_MARKER = re.compile(r"^\|\s*Status\s*\|\s*Multirepo", re.MULTILINE | re.IGNORECASE)

# `owner/repo` (GitHub) or `org/project/repo` (Azure DevOps), as the ticket
# record's parts read a slug (#107): the two paths agree on what a slug is.
_FAMILY_ROW = re.compile(r"^\|\s*(?P<repo>[\w.-]+/[\w.-]+(?:/[\w.-]+)?)\s*\|(?P<rest>.*)$")


def parse_family_rows(text):
    """The family table's rows, as dicts — the ONE parser both sides use.

    `validate_prd.py` judges the shape with it (F-PRD-12) and the write gate
    below reads verdicts through it; two parsers of one table is how a row
    validates under one reading and slips the gate under another.

    A row is `| owner/repo | TICKET | scope | depends on | status |` (or
    `org/project/repo`). Rows whose first cell is not a slug are not family rows (headers,
    separators, prose tables). Returns dicts with: repo, ticket, scope, deps
    (list), status (lowercased), drop_reason, unverified_reason, done, raw.
    """
    rows = []
    for line in text.splitlines():
        m = _FAMILY_ROW.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in m.group("rest").strip().strip("|").split("|")]
        if len(cells) < 4:
            continue
        ticket_m = re.search(r"\b[A-Z][A-Z0-9]*-\d+\b", cells[0])
        status = cells[3].strip().lower()
        deps_raw = cells[2].strip().lower()
        deps = ([] if deps_raw in ("none", "-", "—", "ninguna", "")
                else [d.strip() for d in re.split(r"[,;]| y ", cells[2]) if d.strip()])
        drop = re.match(r"(dropped|descartado)\s*:\s*(.+)$", cells[3].strip(),
                        re.IGNORECASE)
        unver = re.match(r"done\s*\(\s*unverified\s*:\s*(.+?)\s*\)\s*$", cells[3].strip(),
                         re.IGNORECASE)
        # The status column speaks a FIXED vocabulary, and speaking it is what
        # makes a row judgeable: `merged`, `listo`, `done — PR #7` all assert
        # completion in words the forge gate never looks at, so they were
        # completion nobody verified — found by the layer's own determinism
        # audit, the promise-without-a-gate defect in its inverse form.
        status_ok = bool(drop or unver
                         or status in ("active", "pending", "done"))
        rows.append({
            "repo": m.group("repo"),
            "ticket": ticket_m.group(0) if ticket_m else "",
            "scope": cells[1],
            "deps": deps,
            "status": status,
            "status_ok": status_ok,
            "drop_reason": drop.group(2).strip() if drop else "",
            "unverified_reason": unver.group(1).strip() if unver else "",
            "done": status == "done" or bool(unver),
            "raw": line,
        })
    return rows


def _family_child_merged(root, repo_slug, ticket, why=None):
    """Has this repo's child PR merged, asked at the forge?

    True / False / None-for-unknown (the reason appended to `why`), the same three answers the pr gate's own
    checks distinguish — because "gh fell over" and "no PR exists" must never
    read the same: one is retried, the other is the finding.

    The convention is the method's own: a branch names the ticket it was
    opened for, so the child PR is the one whose head carries the child
    ticket's id. The forge stays the sole authority; nothing local can vouch
    for another repository.

    The forge is asked only for MERGED pull requests, by
    `forge.merged_pr_for` (#107): narrowed by `--search head:<ticket>`, then
    once more over the last 1000 merged PRs when the search yields none the
    matcher accepts, so a search that only narrows can never refuse a genuine
    merge. The matcher has the last word on both answers, so a search that
    returns too much (T-11, `-row-`) cannot open the gate.
    """
    if not ticket or "\x00" in ticket:
        return False                     # no branch names a row with no ticket
    # One question for the family (#107): `forge.merged_pr_for`, which
    # `daw part`, `update-row` and the walk ask too.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import forge
        answer = forge.merged_pr_for(repo_slug, ticket, cwd=root, why=why)
    except Exception as exc:
        if why is not None:
            why.append(ask.told(exc))
        return None
    if answer is forge.NO_VERDICT:
        return None
    return answer is not None


def family_index_write_denied(target, root, tool_name, tool_input):
    """A write that makes the family index claim `done` it cannot prove.

    Judged on the CONTENT the write would land, not on an edge: the parent of
    a multirepo initiative has no closing ceremony of its own — its index is
    maintained row by row, in whatever phase the workspace repo happens to be
    in — so the document is the only place the promise can be held. Every row
    the new bytes mark `done` is asked of the forge, every time: a `done` that
    stops being true (a PR closed after the fact) is refused on the next edit
    rather than compounding.

    Two declared ways out, both on the record, neither silent:
    `dropped: <why>` for a part the initiative gave up, and
    `done (unverified: <why>)` for the day the forge cannot answer and a
    human decides to assert anyway — Pablo's rule is that the count never
    degrades to "trust me" QUIETLY; degrading out loud, with a reason in the
    row, is the difference between an escape hatch and a hole.
    """
    rel = os.path.relpath(target, root).replace(os.sep, "/")
    if not (rel.startswith("docs/daw/prd/") and rel.endswith(".md")):
        return None
    # The disk is read for EVERY write, not only for Edits: the audit found
    # two holes in the write-only-judges-new-bytes shape, both the kind whose
    # failure is invisible afterwards. A Write that drops a row makes a repo
    # leave the initiative with no reason on record — the count that quietly
    # stopped counting. And a Write that removes the `Status: Multirepo`
    # marker dismisses the judge with the same pen the judge was watching.
    try:
        with open(target, encoding="utf-8") as fh:
            old_text = fh.read()
    except OSError:
        old_text = ""
    was_index = bool(old_text) and bool(FAMILY_MARKER.search(old_text))
    content = tool_input.get("content")
    if not isinstance(content, str):
        # An edit: reconstruct the bytes it would land, from the file on disk.
        if not old_text or not was_index:
            return None                  # a new file arrives as a Write, with content
        try:
            content = _reconstruct_new_text(tool_name, tool_input, old_text)
        except Block:
            return ("this edit of a family index cannot be reconstructed, so what it would "
                    "make the index say cannot be judged. Write the whole file instead — the "
                    "index is small on purpose, and its rows are promises a gate reads.")
    if not FAMILY_MARKER.search(content):
        if was_index:
            return ("this write removes the `Status | Multirepo` marker from an existing "
                    "family index — the line that makes this document judged. An initiative "
                    "is not retired by dismissing its judge: drop its rows one by one "
                    "(`dropped: <why>`) so every departure carries its reason, and the "
                    "document keeps being the one that cannot lie.")
        return None
    new_rows = parse_family_rows(content)
    if was_index:
        new_names = {r["repo"] for r in new_rows}
        for old_row in parse_family_rows(old_text):
            if old_row["repo"] not in new_names:
                return ("row `%s` disappears from the family index in this write. A repo "
                        "leaves an initiative as `dropped: <why>` — a reason on the record "
                        "— never by silently vanishing from the table: a deleted row is "
                        "the count that quietly stopped counting." % old_row["repo"])
    for row in new_rows:
        if not row["status_ok"]:
            return ("row `%s` carries the status %r, which is not in the vocabulary the "
                    "gates read (`active`, `pending`, `done`, `dropped: <why>`, "
                    "`done (unverified: <why>)`). A status in other words asserts a state "
                    "nothing verifies — `merged` sounds like done and is checked by "
                    "nobody. Say it in the vocabulary, and the right gate will hold it."
                    % (row["repo"], row["status"]))
        if not row["done"] or row["unverified_reason"]:
            continue
        why = []
        merged = _family_child_merged(root, row["repo"], row["ticket"] or "\x00", why)
        if merged is True:
            continue
        if merged is False:
            return ("the family index marks `%s` as done, and the forge has no MERGED pull "
                    "request whose branch names %s in that repo. The row may say `done` only "
                    "when GitHub confirms it — that is the initiative that cannot lie. Merge "
                    "the child's PR first, or record the truth: `dropped: <why>` if that part "
                    "was given up." % (row["repo"], row["ticket"] or "its ticket"))
        return ("the family index marks `%s` as done and the forge could not be asked "
                "(%s). The count never degrades to \"trust "
                "me\" in silence: retry when the forge answers, or assert it on the record "
                "as `done (unverified: <why>)` — a human's name on the assertion is the "
                "declared way out."
                % (row["repo"], why[0].rstrip(".") if why else "it gave no reason"))
    return None


_SPLIT_PAUSE = re.compile(r"paused?\s*:\s*split into\b")


def _split_unwritten(root, ticket):
    """Why `ticket` is not paused as split, when its record does not hold the
    split; None when it does, and for an ID the registry does not give, which
    has no record to split."""
    daw_tickets = _daw_module("daw_tickets")
    if not daw_tickets._ID.match(ticket or ""):
        return None
    try:
        if _split_recorded(root, ticket):
            return None
    except daw_tickets.Failed as why:
        return ("the pause says that %s is split, and whether its record says so is not known: %s"
                % (ticket, why))
    return ("the pause says that %s is split, and its record does not have that split. Write it "
            "first: `python3 .daw/scripts/daw.py split %s --from <plan.json>`. A pause that is not "
            "a split says another reason." % (ticket, ticket))


def family_split_pause_missing(root, old_state, new_state):
    """The pause that announces a split has the split as its proof — or does not
    happen.

    The parent of a multirepo initiative leaves DEFINE by a pause, and a pause
    is gated by nothing — which left the one receipt this layer writes
    (F-PRD-12's) consumed by no edge at all: an index nobody ever validated
    governed the initiative exactly like a validated one, and
    `validate_prd.py`'s own comment claimed otherwise. Found by the layer's
    determinism audit; this is the edge gate that makes the claim true, in
    the exact shape `context_check_missing` and `decisions_record_missing`
    already have.

    Fires only on the edge a split itself mandates, `DEFINE → IDLE`:
    `pause: multirepo split into <repos>`, and `pause: split into <parts>`
    of a ticket of the registry whose what is an OpenSpec change (#156),
    whose split is its record's and nothing else's. So an ordinary pause
    ("lo retomo mañana") stays gated by nothing, as every walkaway is.
    """
    old_h = old_state.get("history") or []
    new_h = new_state.get("history") or []
    if len(new_h) != len(old_h) + 1:
        return None
    entry = new_h[-1] if isinstance(new_h[-1], dict) else {}
    action = (entry.get("action") or "").strip().lower()
    if entry.get("from") != "DEFINE" or entry.get("to") != IDLE or not action.startswith("pause"):
        return None
    ticket = entry.get("ticket") or old_state.get("ticket")
    if _SPLIT_PAUSE.match(action) and old_state.get("what") == "openspec":
        return _split_unwritten(root, ticket)
    if "multirepo" not in action:
        return None
    tier = entry.get("tier") or old_state.get("tier")
    if not ticket:
        return None                     # an unnamed pause is refused elsewhere, with its reason
    if not os.path.isfile(os.path.join(root, "docs", "daw", "prd", "prd-%s.md" % ticket)):
        try:
            if _split_recorded(root, ticket):
                return None             # #107: the record's parts are the split's proof
        except Exception as why:        # noqa: BLE001 - not known is no split
            return ("a multirepo split is pausing, and whether the record of %s holds its parts is "
                    "not known: %s" % (ticket, why))
    reason = _prd_receipt_missing(root, {"ticket": ticket, "tier": tier})
    if reason:
        return ("a multirepo split is pausing on an index the validator never vouched for: "
                + reason + " The rows of that index are promises the family gate reads — "
                "an unvalidated table governing three repositories is the exact document "
                "this layer exists to forbid.")
    return None


def _split_recorded(root, ticket):
    """Does `ticket`'s record, at the registry's local tracking ref, hold a
    split (#107): parts that are slugs, in a table `parse` accepts? A ticket
    born in the registry is split by `daw split`, and writes no index file;
    an index file that exists keeps its receipt path. Offline, as every gate.
    Raises `daw_tickets.Failed` when the registry cannot be asked."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_tickets
    try:
        return daw_tickets.is_split(daw_tickets.load(root, ticket))
    except daw_tickets.Invalid:
        return False                    # a record that breaks its schema proves nothing


def record_notice(state_path, note):
    """The shell-write notice, kept where the audit can find it.

    The notice is detection where prevention cannot reach (decision 11): a
    shell write to product source in a no-source phase. It was composed,
    handed to the tool's context channel — and kept nowhere. So a run that
    ended could not answer the only question the notice exists for: did the
    detection fire and the tool swallow it, or did it never fire? Measured on
    a general run whose transcript showed shell writes and whose journal
    showed nothing: the two cases were indistinguishable, which is the state
    this project keeps refusing to leave things in.

    Best effort like every journal write, and deduplicated against the LAST
    notice on record: the post matcher fires on every tool call, and the same
    dirty file would otherwise write the same sentence forty times. A new
    note — a different set of files — is a new event and is kept.
    """
    try:
        for entry in reversed(_journal_lines(state_path)):
            if isinstance(entry, dict) and entry.get("record") == "notice":
                if entry.get("note") == note:
                    return
                break
        _journal_append(state_path, [{"record": "notice", "note": note}])
    except Exception:
        pass                            # a record that cannot be kept must not stop the report


# DAW's own footprint, which is not product source and is not the agent going
# around the guard. `.daw/` is absent from ALLOWED_WIRING_DIRS on purpose — an
# agent that cannot write code must not be able to rewrite the graph that stops
# it — but that is a rule about WRITES, and this function asks a different
# question. A freshly installed repo has `.daw/` untracked until someone commits
# it, and warning about that on every shell command would train the reader to
# ignore the one warning that matters.
_NOT_PRODUCT = frozenset({".daw", ".daw-installed.json", ".git",
                          # DAW's own runtime. The journal is written BY the post hook,
                          # so leaving it out made the net report its own bookkeeping as
                          # unapproved source on every single transition.
                          daw_state.LEGACY_STATE, ".daw-journal.jsonl", ".daw-sessions",
                          ".daw-paused"})


def source_changed_in_no_source_phase(repo, phase):
    """Did product source change while the pipeline sat in a phase that forbids it?

    **This detects; it does not prevent.** The pre-write guard refuses a Write
    or an Edit, which is where the "no approved spec, no code" promise is kept.
    It cannot see a shell command: `bash -c 'cat > app/x.py'` reaches the disk
    through a tool whose PreToolUse matcher never names it, and adding one means
    parsing shell — `cat >`, `tee`, `sed -i`, a heredoc, `python -c` — which is
    guessing at someone else's syntax, and every guess it gets wrong fails open.
    A guard that covers most spellings and reads as covering all of them is
    worse than an honest gap.

    So this closes the loop the other way: the post-write net already runs on
    every Bash, and git already knows what changed. It returns a sentence, and
    the caller reports it.

    **It never blocks, and that is not timidity.** DAW cannot tell the agent's
    shell from yours. Editing your own code in another terminal while a ticket
    sits in PLAN is an ordinary thing to do, and being refused for it would be a
    defect. Reporting a fact is useful; blocking on an inference about who typed
    it is not.
    """
    if phase not in NO_SOURCE_PHASES:
        return None
    status = ask.git(repo, "status", "--porcelain", timeout=10)
    if not status.asked:                 # it never blocks, and it does not guess
        return ("whether product source changed while the phase is %s could not be looked at: %s."
                % (phase, status.failure))

    root = os.path.realpath(repo)
    hits = []
    for line in status.out.splitlines():
        if len(line) < 4:
            continue
        path = line[3:]
        if " -> " in path:               # a rename: the destination is what exists now
            path = path.split(" -> ", 1)[1]
        path = path.strip().strip('"')
        if not path or path.rstrip("/").split("/", 1)[0] in _NOT_PRODUCT:
            continue
        if _in_ticket_folder(path):
            continue                     # DAW's own folder, written by transition.py
        # git reports an untracked DIRECTORY as `docs/`, with the slash. Resolved
        # to a path it becomes `docs`, which does not start with `docs/` — so the
        # allowlist missed it and every artifact directory read as product source.
        # Probing the directory itself keeps the prefix intact.
        probe = path if path.endswith("/") else path
        target = resolve_in_repo(probe.rstrip("/") + ("/x" if path.endswith("/") else ""), root)
        if target and source_write_denied(target, root, phase):
            hits.append(path)
        if len(hits) > 5:
            break

    if not hits:
        return None
    shown = ", ".join(sorted(hits)[:5])
    more = " and others" if len(hits) > 5 else ""
    return (
        f"product source has changed while the pipeline is in {phase}, which does not write "
        f"source: {shown}{more}. The pre-write guard refuses this through the write tools; a shell "
        "command goes around it, so this is a report rather than a refusal — and it cannot tell "
        "your own editing from the agent's. If the agent wrote these, they were written with no "
        "approved spec: review them before they reach CODE."
    )


def replay_run(state_path, graph, disk_state):
    """Replay the current run of `disk_state` through `validate()`, as post
    mode does: from a blank IDLE to the state on disk, no cap, the edges the
    journal already blessed skipped. Raises `Block`; returns
    `(history, start, tier)`, or None for a ticket closed before edges
    carried their tier, which nothing can replay. `daw verify` (#105) calls
    it too, so the hook and the pull request check judge a run alike."""
    history = disk_state.get("history") or []
    start = _last_idle_reset_index(history)
    run = [e for e in history[start:] if isinstance(e, dict)]

    # Recover the tier the run was walked under. After a closeout the header's
    # `tier` is null by design, so without this the replay looks the run's edges
    # up in the empty `null` graph and calls every finished ticket illegal.
    run_tier = next((e.get("tier") for e in reversed(run) if e.get("tier")), None)
    tier = run_tier or disk_state.get("tier")
    if (tier is None and run and run[-1].get("to") == IDLE
            and disk_state.get("phase", IDLE) == IDLE):
        # A ticket that closed before edges carried their tier. Its EDGES cannot
        # be looked up — the tier they were walked under is gone — so judging
        # the graph would invent a verdict, and refusing would brick every
        # session that upgraded mid-ticket.
        #
        # The condition on `phase` is what keeps this from being a skeleton key.
        # Returning early skips append-only, the IDLE invariant and the
        # phase/history agreement as well, so without it a single untiered entry
        # ending at IDLE disabled post mode entirely: a state forged with `sed`
        # saying `phase: CODE` with every gate set walked straight through. A
        # closed ticket is at IDLE by definition; anything else is not the case
        # this hatch is for.
        return None

    prior = {"phase": IDLE, "tier": tier, "gates": {}, "history": history[:start]}

    # A closed ticket's gates are unverifiable after the fact, because closing
    # it is what erased them: `CLOSEOUT->IDLE` demands `commit` and `pr`, and the
    # same write that takes that edge resets `gates` to {}. Replaying it against
    # the empty snapshot declared every finished ticket illegal — and since the
    # post matcher fires on every Bash and Edit, the session stayed wedged from
    # then on. So on a closed run this checks the PATH, which is what a Bash/jq
    # forgery fakes; the gates were already enforced pre-write, when they existed.
    scope = "none" if (run and run[-1].get("to") == IDLE) else "last"
    # …and the graph is consulted only for the edges the journal has NOT yet
    # blessed. An edge validated when it landed does not become illegal because
    # the graph changed afterwards — but that is exactly what happened on an
    # upgrade mid-ticket: the new graph was applied to the whole run, an edge
    # that was legal under the old one was condemned, and post mode then refused
    # every tool call with no way back that any message named.
    blessed = len(_journal_entries(state_path))
    # gates_scope="last" and no cap: this replays a whole run that was already
    # validated edge by edge. Checking every edge against today's gate snapshot
    # does not re-check history, it invents a verdict — and it rejected the
    # corrective loop, the pipeline's own documented recovery path.
    validate(prior, disk_state, graph, gates_scope=scope, max_appended=None,
             state_path=state_path,
             skip_edges=max(0, blessed - start))
    return history, start, tier


def decide_post(state_path, graph_path):
    """PostToolUse: revalidate the current run of the state ON DISK.

    Tool- and path-agnostic: it reads the file exactly as the write left it,
    including a Bash/jq the PreToolUse matcher never sees.
    """
    if not os.path.exists(state_path):
        # Not "nothing to check": the journal knows whether there was.
        _check_state_not_erased(state_path)
        return None
    _, disk_state = _read_state_or_refuse(state_path)
    _check_ticket_proof(state_path)
    # IDLE with no history: nothing to validate. Avoids noise — the post matcher
    # fires on EVERY Bash, and most of them do not touch the state.
    if disk_state.get("phase", IDLE) == IDLE and not (disk_state.get("history") or []):
        return None

    graph = graph_for(graph_path, {"graph": run_graph(disk_state)})
    replayed = replay_run(state_path, graph, disk_state)
    if replayed is None:
        return None
    history, start, tier = replayed

    # The same question the pre path asks, for the writes it never sees: a
    # `jq`/`sed`/heredoc that sets a gate reaches the disk without passing a
    # write tool. What is new here is exactly what the journal has not recorded
    # yet — the journal is written below, after the verdict — so this asks about
    # the edge that just landed and never re-litigates the ones before it.
    # Asked on the closing edge too. `scope == "none"` was gating this arm as
    # well, and the closing write is the one write that clears the gates — so a
    # forged run refused at CLOSEOUT was blessed in full by one more shell write
    # to IDLE, and every outstanding finding went with it. What the hatch exists
    # for is not re-litigating a CLOSED ticket's gates against an empty snapshot;
    # the edges that have not been journalled yet are a different question, and
    # `commit` and `pr` — the two the closing edge spends — can still be asked of
    # git and the forge after the header is wiped.
    owed = []
    known = len(_journal_entries(state_path))
    landed = [e for e in history[known:] if isinstance(e, dict)]
    edges = _effective_edges(graph, tier)
    record_edge(state_path, dict(disk_state, history=history[:known], **(
        {} if disk_state.get("phase", IDLE) == IDLE or not landed
        else {"phase": landed[0].get("from")})), disk_state, graph, landed)
    reason = (journal_differs(state_path, disk_state)
              or passed_refusal(daw_state.root_of(state_path), disk_state, graph, landed)
              or claim_refusal(daw_state.root_of(state_path), disk_state, graph, landed))
    if not reason and _block_moved(state_path, disk_state, landed):
        record_added(state_path, disk_state, graph)
        reason = added_refusal(daw_state.root_of(state_path), disk_state, graph)
    if reason:
        raise Block(reason)
    for entry in landed:
        cfg = edges.get("%s->%s" % (entry.get("from"), entry.get("to")))
        if isinstance(cfg, dict):
            owed.extend(g for g in cfg.get("gates") or [] if g not in _passing(entry))
    # The header's ticket is null at IDLE by definition, and a receipt resolves
    # its document by the ticket. The entries carry it — that is what stamping
    # them was for — so the run being closed is still identifiable after the
    # write that erased its name.
    if owed and not disk_state.get("ticket"):
        run_ticket = next((e.get("ticket") for e in reversed(landed) if e.get("ticket")), None)
        if run_ticket:
            disk_state = {**disk_state, "ticket": run_ticket,
                          "tier": disk_state.get("tier") or tier}
        else:
            # And if NOTHING names a ticket, that is not "nothing to check" — it
            # is a run that cannot be checked, which is the same thing wearing a
            # different face. Every receipt gate resolves its document through
            # the ticket, and `_receipt_missing` reads a missing one as a missing
            # CLAIM: so the switch that turns the whole evidence layer on was
            # held by whoever wrote the history.
            #
            # Measured: a FEATURE forged in one shell write —
            # IDLE→CLASSIFY→DEFINE→PLAN→CODE→VERIFY→CLOSEOUT→IDLE, seven
            # transitions, `tier` stamped so the tier-less hatch would not catch
            # it, and `ticket` left off every entry. Post mode returned 0, and
            # the journal recorded all seven as blessed: a run with no PRD, no
            # spec, no threat model, no test report, no SAST report and no
            # verdict, indistinguishable afterwards from one that earned them.
            raise Block(
                "this run takes %d transition(s) that owe evidence (%s) and no entry names a "
                "ticket, so there is no document any of them can be checked against. The ticket "
                "is stamped on the entry that classifies the work and carried by every entry "
                "after it — a run without one cannot be judged, and a run that cannot be judged "
                "is not one this gate lets past. If this history is real, the entries lost their "
                "`ticket` field; restore it from the journal rather than writing the state again."
                % (len(landed), ", ".join(sorted(set(owed))))
            )

    # And the gates this write turned on WITHOUT declaring a transition, which is
    # the case the edges above cannot see: a `jq`/`sed` that flips `tests` to true
    # appends no history, so it owed nothing, and the pre path then reads that
    # `true` as the prior and finds nothing newly claimed either. Asked here
    # against the last blessed snapshot, and only about what changed since it.
    snapshot = read_gates_snapshot(state_path)
    if snapshot is not None:
        owed.extend(_gates_newly_claimed({"gates": snapshot}, disk_state))
    if owed:
        reason = gate_evidence_missing(daw_state.root_of(state_path),
                                       disk_state, sorted(set(owed)))
        if reason:
            raise Block(reason)

    # Only a state that just passed gets recorded. Journalling before the verdict
    # would enshrine the forgery it is meant to survive.
    record_journal(state_path)
    _ensure_runtime_ignored(state_path)
    return None


def _ensure_runtime_ignored(state_path):
    """Under a plugin the state is born mid-session, and the session boot — the
    only other writer of the .gitignore block — has already run by then. Until
    the next boot every commit could take the runtime with it, so the net that
    just blessed the state closes that window itself. Delegates to the boot's
    own ensure_gitignore: one block, one writer of its content.
    """
    try:
        import importlib.util
        boot_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "session-boot.py")
        spec = importlib.util.spec_from_file_location("daw_session_boot", boot_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.ensure_gitignore(daw_state.root_of(state_path))
    except Exception:
        pass                     # a missing convenience net must not block the verdict


# The graph's FORMAT version, not the product's. It moves when the shape of the
# file changes — a new key, a renamed one, a different meaning for `gates`.
#
# Checked rather than decorative, which is the whole reason it exists. A repo
# that installed DAW a year ago has its own `.daw/rules/transition-graph.json`
# committed; upgrade the scripts and not the graph, or the other way round, and
# without this the validator would read a shape it does not understand and reach
# a verdict anyway. Refusing beats guessing when the thing being guessed at is
# what may write source code.
GRAPH_FORMAT_MAJOR = 1


def _load_graph(path):
    try:
        with open(path, encoding="utf-8") as fh:
            graph = json.load(fh)
    except (OSError, ValueError) as exc:
        print(f"DAW FSM: could not load the graph: {exc}", file=sys.stderr)
        sys.exit(2)

    declared = graph.get("format_version")
    # Absent means a graph written before the field existed. Those are format 1
    # by definition, so they keep working: refusing them would break every repo
    # that installed DAW earlier, to enforce a field they could not have had.
    if declared is not None:
        try:
            major = int(str(declared).split(".", 1)[0])
        except ValueError:
            major = None
        if major != GRAPH_FORMAT_MAJOR:
            print(
                f"DAW FSM: this transition graph declares format {declared!r} and these scripts "
                f"read format {GRAPH_FORMAT_MAJOR}.x. Upgrading `.daw/` in halves leaves the "
                "validator reading a shape it does not understand — re-run install.sh so the "
                "graph and the scripts come from the same version.",
                file=sys.stderr)
            sys.exit(2)
    return graph


_GRAPH_VERSION = re.compile(r"[1-9][0-9]*", re.ASCII)


def graph_for(graph_path, state):
    """The transition graph the ticket of `state` walks (#259), loaded.

    `state.graph` absent or null is version 1, the file `graph_path` names;
    a number N is `transition-graph-N.json` beside it. A version whose file is
    not there raises `Block` naming the file: another graph would judge the
    ticket by a path it was not opened under, so none is ever used in its
    place. Hook, `transition.py`, `daw verify` and `daw report` all ask here."""
    version = state.get("graph")
    if version is None:
        return _load_graph(graph_path)
    if not (isinstance(version, str) and _GRAPH_VERSION.fullmatch(version)):
        raise Block(
            f"`graph` is {version!r}, which names no version of the transition graph: null is "
            f"{os.path.basename(graph_path)}, and a number N is transition-graph-N.json beside it."
        )
    name = "transition-graph-%s.json" % version
    path = os.path.join(os.path.dirname(graph_path), name)
    if not os.path.isfile(path):
        raise Block(
            f"this ticket walks version {version} of the transition graph (`graph` is "
            f"{version!r}), and {name} is not beside {os.path.basename(graph_path)}. No other "
            "graph takes its place. Upgrading `.daw/` in halves leaves the scripts without it: "
            "re-run install.sh so the rules and the scripts come from the same version."
        )
    return _load_graph(path)


def graph_of_edge(graph_path, old_state, new_state):
    """`graph_for` the write `old_state` -> `new_state`: the version the new
    state names, or the old one's, because reaching IDLE resets it."""
    version = new_state.get("graph")
    return graph_for(graph_path,
                     {"graph": old_state.get("graph") if version is None else version})


def run_graph(state):
    """The version of the run `state` ends in: its header's, or, once it closed
    and the header was reset, the one its entries were stamped with."""
    if state.get("graph") is not None:
        return state["graph"]
    history = state.get("history") or []
    run = [e for e in history[_last_idle_reset_index(history):] if isinstance(e, dict)]
    return next((e.get("graph") for e in reversed(run) if e.get("graph") is not None), None)


def _run_pre(args):
    """PreToolUse mode, standard dialect. The decision itself is decide_pre()."""
    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except ValueError:
        sys.exit(0)  # unreadable envelope: not our business, do not block
    if not isinstance(event, dict):
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        sys.exit(0)  # malformed envelope: not a tool_input we can route
    paths = [tool_input.get(k) for k in PATH_KEYS]

    try:
        reason = decide_pre(args.state, args.graph, tool_name, tool_input, paths,
                            repo=args.repo)
    except Block as exc:
        print(f"DAW FSM blocked the write to the state: {exc}", file=sys.stderr)
        sys.exit(2)
    if reason:
        print(f"DAW blocked this write: {reason}", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


def _last_idle_reset_index(history):
    """Index of the FIRST element of the current run: whatever follows the last reset.

    `history` is an append-only log for the whole life of the repo and spans
    several tickets, each with its own tier (separated by a `to==IDLE` entry).
    The "current run" starts after the last reset to IDLE. If there was never a
    reset, the current run is the whole history (index 0).

    One subtlety, and it used to be a hole: when the LAST entry is itself a reset
    to IDLE, "after the last reset" is the empty tail — so the ticket that just
    closed fell entirely into the already-validated prefix and was never checked.
    Every illegal closeout became invisible the moment it completed. When the
    history ends on a reset, the current run is the ticket that reset closed.
    """
    resets = [i for i, e in enumerate(history) if isinstance(e, dict) and e.get("to") == IDLE]
    if not resets:
        return 0
    if resets[-1] == len(history) - 1:
        return resets[-2] + 1 if len(resets) >= 2 else 0
    return resets[-1] + 1


def _run_post(args):
    """PostToolUse mode. The decision itself is decide_post()."""
    try:
        reason = decide_post(args.state, args.graph)
    except Block as exc:
        # Read the state again, only to explain the refusal better. A state
        # written by an older DAW is not a forgery and its owner should not be
        # told they wrote it with `sed`.
        try:
            with open(args.state, encoding="utf-8") as _fh:
                _disk = json.load(_fh)
        except Exception:
            _disk = None
        renamed = _renamed_phase_in(_disk) if isinstance(_disk, dict) else None
        if renamed:
            old_name, new_name = renamed
            print(
                f"DAW: this state file was written by an older DAW — it names the `{old_name}` "
                f"phase, which is now `{new_name}`. Nothing is wrong with your work and nothing was "
                "forged: the phase was renamed because it never released anything (it commits, "
                "opens the pull request and closes the ticket out).\n"
                f"Rename it in the state and in every history entry — `{old_name}` → `{new_name}` — "
                "and carry on. The artifacts, the branch and the pull request are untouched.",
                file=sys.stderr,
            )
            sys.exit(2)
        print(
            f"DAW FSM found an ILLEGAL state file ({daw_state.display(args.state)}) on disk: "
            f"{exc}. You probably wrote it with Bash/jq/sed (which bypass the "
            "PreToolUse hook). Fix the state and redo the transition with the Write "
            "tool (whole file: header + history), NEVER with Bash.",
            file=sys.stderr,
        )
        sys.exit(2)
    if reason:
        print(f"DAW: {reason}", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default=None,
                    help="the state file; omitted, the resolver finds it from --repo (#102)")
    ap.add_argument("--graph", required=True)
    ap.add_argument("--mode", choices=("pre", "post"), default="pre")
    ap.add_argument("--repo", default=None,
                    help="repo root; relative paths in the event resolve against it")
    args = ap.parse_args()

    # Fail CLOSED on anything unexpected. An uncaught exception exits 1, and 1 is
    # not a refusal — every harness reads it as "the hook errored" and lets the
    # write through. A `tier` written as a list was enough: TypeError, exit 1,
    # illegal state on disk. If this validator cannot reach a verdict, the answer
    # is no.
    try:
        if args.state is None:
            args.state = daw_state.state_path(args.repo or daw_state.find_root() or ".")
        if args.mode == "post":
            _run_post(args)
        else:
            _run_pre(args)
    except SystemExit:
        raise
    except ask.CouldNotAsk as why:
        print(f"DAW FSM: refused, because {why}.", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:                                  # noqa: BLE001
        print(
            f"DAW FSM: the validator could not reach a verdict ({type(exc).__name__}: {exc}). "
            "Refusing the write — a state it cannot read is a state it cannot vouch for.",
            file=sys.stderr,
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
