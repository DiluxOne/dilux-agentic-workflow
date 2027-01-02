#!/usr/bin/env python3
"""DAW's sanctioned FSM transition primitive.

Builds the COMPLETE JSON of the next state for ONE phase transition and, with
`--write`, lands it: the one writer of a ticket's `daw/tickets/<ID>/state.json`
(#102), which it commits on the ticket's branch until the pull request opens.
Without `--write` it only prints the state (a legacy ticket's file is still
written by the model's `Write`, which the PreToolUse hook validates).

It builds the transition deterministically (reads the state from disk, appends
{timestamp, from, to, action} at the END of history, sets phase + gates) and
SELF-VALIDATES with the same validate() the hook uses before printing: if the
transition is illegal (an edge outside the graph, a missing gate, etc.) it exits
2 with the reason on stderr — the model sees the problem BEFORE writing, and no
JSON is emitted.

`from` = the phase read from disk (pre-mutation); `to` = --to. Run it ONCE per
edge: IDLE→CLASSIFY and CLASSIFY→DEFINE are separate runs (a direct IDLE→DEFINE
is not in the graph and gets rejected).

The only metadata the helper sets is `--tier` and `--autonomy` (both enums —
shell-safe, and the two things chosen once in CLASSIFY that the rest of the run
is routed by). The other fields
(ticket/title/tracker, and the discovery object) are NOT handled here:
the model fills them in in the SAME Write where it pastes this output. Passing
free text (e.g. a title with spaces) through shell args broke the quoting, so
`--set` was removed.
"""
import argparse
import atexit
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))   # <repo>/.daw/scripts
_DAW  = os.path.dirname(_HERE)                       # <repo>/.daw   (the method)
_REPO = os.path.dirname(_DAW)                        # <repo>        (the root)
_VALIDATOR = os.path.join(_HERE, "validate-transition.py")
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_lease  # noqa: E402  (the push, the owner and the lease, #104)
import daw_receipt  # noqa: E402  (the one clock, and the author)
import daw_state  # noqa: E402  (where the state is, #102)
import daw_worker  # noqa: E402  (no credential in what a run writes, #111)
_DEFAULT_GRAPH = os.path.join(_DAW, "rules", "transition-graph.json")

def _tiers():
    """The tiers and the types that exist, read from the graphs that define them.

    Typed here once, as a tuple, while `daw_receipt` derived the same list from
    the graph — two sources of truth for the same fact, and the day a tier was
    added to the graph the validators accepted it and this helper refused it
    with "invalid choice", from the sanctioned path, naming the four it knew.
    The graphs are the authority for which tiers exist, as they are for every
    edge between them, and `daw_receipt` is their one reader. FREE is added for
    the case where version 1 cannot be read: it has no document to validate.
    """
    return tuple(sorted(set(daw_receipt.TIERS) | {"FREE"}))


def _graph_or_exit(vt, load, *asked):
    """The graph `load` (`vt.graph_for`, `vt.graph_of_edge`) answers, or exit 2
    with its refusal."""
    try:
        return load(*asked)
    except vt.Block as exc:
        print("daw-transition: %s" % exc, file=sys.stderr)
        sys.exit(2)


def _default_state():
    """The state this checkout's next transition reads (#102).

    The state is **runtime of the target repo**, never of the method, and the
    resolver in `daw_state.py` says where it is: the ticket's file on its
    branch, the CLASSIFY file, an open legacy ticket's file, or — at IDLE — the
    CLASSIFY file a new ticket starts in. The root is $CLAUDE_PROJECT_DIR, else
    the first directory above the cwd holding `.daw/` or `.git` (a file in a
    worktree). We do NOT guess from this script's location: in plugin mode
    that would write the state inside the plugin.
    """
    root = daw_state.find_root()
    if root:
        return daw_state.state_path(root)
    raise SystemExit(
        "Could not determine the repo root. Run the helper from inside the "
        "repository, or pass --state <path> explicitly."
    )


# ── Git: the ticket's branch and DAW's commits (#102) ────────────────────────

# Every step here returns None, or why it did not happen: a question git could
# not be asked is that reason too, and what was done before it is taken back.

@daw_lease._why_not
def signing_blocked(root):
    """Why a signed commit cannot be made here without a prompt, or None.

    Asked before anything is written. When the repository's git config signs
    commits, a throwaway commit of the empty tree is signed with stdin closed,
    no terminal prompt and a timeout; if that fails, so would DAW's commit. The
    signing is never turned off: the transition stops instead.
    """
    if ask.git(root, "config", "--bool", "commit.gpgsign", no=(1,)).line != "true":
        return None
    tree = ask.git(root, "mktree", act=True)
    if not tree.asked:
        return "git could not build the empty tree to try the signature: %s" % tree.failure
    signed = ask.git(root, "commit-tree", "-S", "-m", "daw: signing probe", tree.line, act=True,
                     timeout=20)
    if signed.asked:
        return None
    return ("this repository signs commits (commit.gpgsign), and signing one now fails without "
            "a prompt DAW can show: %s. Unlock the key (gpg-agent, ssh-agent) or sign from a "
            "terminal that can ask, then run the transition again. DAW never turns signing off."
            % str(signed.failure).rstrip("."))


@daw_lease._why_not
def _commit_folder(root, ticket, frm, to):
    """Commit `daw/tickets/<ID>/` and nothing else. None, or git's reason."""
    rel = "%s/%s/" % (daw_state.TICKETS, ticket)
    done = ask.git(root, "add", "--", rel, act=True)
    if not done.asked:
        return str(done.failure)
    changed = ask.git(root, "diff", "--cached", "--quiet", "HEAD", "--", rel, no=(1,))
    if changed.asked and changed.yes:
        return None                      # nothing of DAW's changed
    msg = "\U0001f527 chore(daw): %s \u2192 %s (%s)" % (frm, to, ticket)
    done = changed if not changed.asked else ask.git(
        root, "commit", "--only", "-m", msg, "--", rel, act=True, timeout=120)
    if not done.asked:
        # The refused state leaves the index too, or a plain commit records it.
        daw_lease.undo_index(root, rel)
        return str(done.failure)
    return None


@daw_lease._why_not
def _commit_and_push(root, ticket, frm, to):
    """Commit the folder and push the ticket branch to origin (#104). None, or
    the reason it did not land; a push origin rejected leaves no commit behind."""
    # What the push needs to know is asked before there is a commit to take back.
    before = ask.head(root)
    note = daw_lease.no_origin(root)
    branch = None if note else daw_state.current_branch(root)
    reason = _commit_folder(root, ticket, frm, to)
    if reason:
        return reason
    try:
        after = ask.head(root)
    except ask.CouldNotAsk:
        daw_lease._undo(root, ticket, before)
        raise
    if after is None or after == before:
        return None                      # nothing committed, nothing to push
    if note:
        print(note, file=sys.stderr)
        return None
    reason = daw_lease.push(root, branch, after) if branch else None
    if reason is None:
        return None
    # Rejected: the commit is undone, so the folder is what it held before.
    daw_lease._undo(root, ticket, before, after)
    return "the push to origin was rejected: " + reason


@daw_lease._why_not
def _settle_closed_folders(root):
    """Before switching branches: DAW's uncommitted writes in `daw/tickets/`.

    From the `pr` claim on DAW stops committing (C9), so a ticket closed after
    its pull request leaves its folder modified in the working tree, and git
    would refuse to switch branches over it. A closed ticket's record is the
    journal's; its working copy goes back to what its branch holds. A ticket
    that is not closed keeps its writes, and the switch stops with the reason.
    None, or the reason.
    """
    if ask.head(root) is None:
        return None                      # no commit yet: nothing of DAW's to set aside
    changed = ask.git(root, "diff", "--name-only", "HEAD", "--", daw_state.TICKETS + "/")
    if not changed.asked:
        return "git could not tell whether DAW's folder is clean: %s" % changed.failure
    tickets = set()
    for path in changed.out.splitlines():
        parts = path.strip().split("/")
        if len(parts) >= 3 and "/".join(parts[:2]) == daw_state.TICKETS:
            tickets.add(parts[2])
    for ticket in sorted(tickets):
        if not (daw_state.ticket_id_ok(ticket)
                and (daw_state.closed_in_journal(root, ticket)
                     or daw_state.closed_in_state(root, ticket))):
            return ("ticket %s has state DAW wrote after its pull request opened, which is not "
                    "committed and would be lost by leaving its branch. Resume and close it "
                    "first." % ticket)
        rel = "%s/%s/" % (daw_state.TICKETS, ticket)
        back = ask.git(root, "checkout", "HEAD", "--", rel, act=True)
        if not back.asked:
            return "git could not set aside %s's closed state: %s" % (ticket, back.failure)
    return None


def _default_branch(root):
    """(remote ref, local name) of the default branch, fetched; (None, None)
    when origin has none. Raises when it cannot be fetched: a branch would
    start from a default that may be old."""
    import ticket_worktree
    there = daw_lease.has_origin(root)   # with none, what is here is all there is
    fetch = lambda *name: there and ask.git(root, "fetch", "--quiet", "origin", *name, act=True,
                                            timeout=180).must()
    ref = ticket_worktree._default_ref(root)
    if ref is None:
        fetch()
        ref = ticket_worktree._default_ref(root)
    if ref is None:
        return None, None
    name = ref.split("/", 1)[1]
    fetch(name)
    return ref, name


@daw_lease._why_not
def _open_branch(root, branch):
    """Check out the ticket's branch: created from the fetched default when new.
    None, or the reason."""
    settled = _settle_closed_folders(root)
    if settled:
        return settled
    if ask.commit(root, "refs/heads/" + branch) is not None:
        done = ask.git(root, "checkout", "--quiet", branch, act=True)
        return None if done.asked else "git could not check out %s: %s" % (branch, done.failure)
    ref, _ = _default_branch(root)
    if ref is None:
        return ("there is no origin/<default> to start %s from: add the remote `origin` and "
                "fetch it, then run the transition again." % branch)
    done = ask.git(root, "checkout", "--quiet", "--no-track", "-b", branch, ref, act=True)
    return None if done.asked else "git could not create %s from %s: %s" % (branch, ref,
                                                                           done.failure)


def _ticket_branch(root, ticket):
    """The local branch that names `ticket`, or None."""
    return daw_lease.ticket_branch(root, ticket, remote=False)


def _commits(old_state, new_state):
    """Does DAW commit this write? Not from the claim of the `pr` gate on, so its
    bookkeeping never moves the head CI and the reviewers saw (C9)."""
    held = lambda st: isinstance(st, dict) and (st.get("gates") or {}).get("pr") is True
    return not (held(old_state) or held(new_state))


def _load_validator():
    """Import the hook's validator (its filename has a dash) — single source of truth."""
    spec = importlib.util.spec_from_file_location("daw_validate_transition", _VALIDATOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _now_iso():
    # The clock lives in daw_receipt, where the journal's writers read it too,
    # so a transition and a journal record are two readings of ONE clock.
    return daw_receipt.now_iso()


def _author():
    """Who took the step, as the session's git identity says: recorded, not trusted."""
    return daw_receipt.author()


def _resumed_from(old_state, field):
    """What the PAUSED run was carrying, for the edge that picks it back up.

    A resume starts at IDLE, where the header's `tier` and `ticket` are null by
    definition — so the entry that re-enters the work came out stamped with
    neither, and `daw/rules/state.instructions.md` says every entry carries both.
    An unattributable entry is the one thing the history cannot afford: the
    closeout wipes the header, so nothing later can supply what this entry left
    out. Read from the pause the resume is answering, and only there: at
    IDLE→CLASSIFY for a NEW ticket, inheriting the previous one's stamp would be
    a lie of exactly the same kind.
    """
    if old_state.get("phase", "IDLE") != "IDLE":
        return None
    for entry in reversed(old_state.get("history") or []):
        if not isinstance(entry, dict):
            continue
        action = entry.get("action")
        if isinstance(action, str) and action.strip().lower().split(":", 1)[0].strip() in (
                "pause", "paused") and entry.get("to") == "IDLE":
            return entry.get(field)
        if entry.get("to") == "IDLE":
            return None                 # the run before this one closed or was abandoned
    return None


def _keep(state, field, value):
    """Write `graph` or `steps`, with no key for a ticket that never had it: one
    of version 1, and, for `steps`, a type's opened before #260."""
    if value is not None or field in state:
        state[field] = value


def build_next_state(old_state, to_phase, action, gates, tier, clear_gates=(),
                     autonomy=None, edge_clears=(), ticket=None, title=None, tracker=None,
                     in_folder=True, files=(), owe=()):
    """The complete state for the next step. Read-only over old_state (deep copy).

    `files` and `owe` are what the box names on the edge out of CLASSIFY, kept
    in `steps` (#260). `in_folder` is False for a ticket in the legacy state
    file, which has no folder for the receipt `specs` asks for."""
    new_state = json.loads(json.dumps(old_state))  # deep copy
    from_phase = old_state.get("phase", "IDLE")

    if to_phase == "IDLE":
        # Reset: clean metadata, gates {}, history preserved (--gate/--tier ignored).
        new_state["tier"] = None
        # `autonomy` resets with the ticket, for the reason tier and gates do:
        # otherwise the next request inherits a decision to stop asking that
        # nobody made for it. The hook refuses an IDLE state that keeps it.
        # `what`, the method version the ticket was classified under, ends
        # with the ticket too: the next one records its own when it leaves
        # CLASSIFY.
        for key in ("ticket", "title", "tracker", "block", "discovery", "autonomy", "what"):
            new_state[key] = None
        new_state["specs"] = None        # as `what` does, for the same reason
        # The version of the graph (#259) and the steps (#260) too; an old
        # ticket's file never had the keys, and gains nothing.
        for key in ("graph", "steps"):
            if key in new_state:
                new_state[key] = None
        # The recorded config ends with the ticket too (#100).
        new_state["config"] = None
        # …and so does its owner (#104): a pause and the closeout release it.
        if new_state.get("owner") is not None:
            new_state["owner"] = None
        # …and why it waited (#109): closed or abandoned, it waits on nothing.
        # A pause keeps it: setting a ticket aside answers nothing, so a
        # pause and a resume is no way past a limit or a question.
        _pause = isinstance(action, str) and action.strip().lower().split(":", 1)[0].strip() in (
            "pause", "paused")
        if new_state.get("parked") is not None and not _pause:
            new_state["parked"] = None
        new_state["gates"] = {}
    else:
        if tier is not None:
            new_state["tier"] = tier
        # The method version, recorded once, on the edge out of CLASSIFY: a
        # new ticket's what is an OpenSpec change. A state with no `what` is a
        # ticket classified before this field existed, and keeps the PRD path
        # until its CLOSEOUT. The hook refuses it removed or changed later.
        if from_phase == "CLASSIFY":
            new_state["what"] = "openspec"
            # Beside it, who keeps `openspec/specs/` true: the ticket's change
            # is applied and archived by DAW on the edge into CLOSEOUT (#207),
            # and a FIX or a QUICK-FIX with none says why (#211). A state with
            # no `specs` is a ticket classified before, whose change a person
            # archives.
            vt = _load_validator()
            if in_folder and vt.specs_owed(new_state.get("tier")):
                new_state["specs"] = "daw"
            # And the version of the graph the ticket walks until it closes
            # (#259): only a type has one; an old tier is version 1, no key.
            _keep(new_state, "graph", vt.graph_of_type(new_state.get("tier")))
            # Beside it, what the box named, each once: the files and the steps
            # somebody added (#260). Empty lists are an answer too.
            if new_state.get("graph") is not None:
                new_state["steps"] = {"files": list(dict.fromkeys(files)),
                                      "added": list(dict.fromkeys(owe))}
        # A stored name before #161 that already means the mode asked for is
        # kept: naming the same mode again changes nothing, and the hook
        # compares the stored text.
        _stored = old_state.get("autonomy")
        if autonomy is not None and not (
                isinstance(_stored, str) and daw_state.autonomy_mode(_stored) == autonomy):
            new_state["autonomy"] = autonomy
        # The ticket a gate is earned for. `--write` lands the state on disk with
        # nothing after it, so without a flag the only way to name the ticket was
        # a separate hand-written edit — and until it happened the gates were
        # claimed against a null ticket, which is the name every receipt is
        # resolved through. The hook now refuses that state; this is how the
        # sanctioned helper satisfies it.
        if ticket is not None:
            new_state["ticket"] = ticket
        # …and the two fields that travelled with it. The comment above says the
        # ticket needed a flag because `--write` lands the state with nothing
        # after it; `title` and `tracker` were left out of that same fix and had
        # the same fate. Measured live: a FEATURE reached DEFINE with
        # `"title": null`, and every status line, report and PR title after it
        # was the model re-inventing the name from context — while the state,
        # which is what survives the session, did not have one.
        if title is not None:
            new_state["title"] = title
        if tracker is not None:
            new_state["tracker"] = tracker
        merged = dict(new_state.get("gates") or {})
        # What the graph says this edge gives up. Going back a phase takes away
        # what that phase granted: the work from here on has to be earned again
        # against the artifacts as they now are. The validator REFUSES a backward
        # write that still holds them, so this is convenience, not enforcement —
        # the rule lives where the hook can see it.
        for gate in edge_clears:
            merged.pop(gate, None)
        for gate in clear_gates:
            merged.pop(gate, None)
        for gate in gates:
            merged[gate] = True
        new_state["gates"] = merged
        # Stepping back out of CODE means you are not implementing a block any
        # more, and a stale block name outlives the thing it named.
        if from_phase == "CODE" and to_phase != "CODE" and edge_clears:
            new_state["block"] = None

    new_state["phase"] = to_phase
    history = list(new_state.get("history") or [])
    # The stamp, and never EARLIER than the previous entry's.
    #
    # The wall clock goes backwards. Measured on this machine — WSL2, which
    # resyncs with the host — six one-second backward jumps in 33,465 samples
    # taken over 75 seconds under load. A jump between two pipeline steps
    # leaves the new entry stamped before the previous one, and the
    # monotonicity guard — which exists so a hand-edited history cannot be
    # reordered — refuses a legal transition the helper just built.
    #
    # With no way out, on top of it: the refusal says the history goes
    # backwards, and the only thing that would fix it is editing the history,
    # which the hook also refuses. A refusal that cannot be acted on is the
    # worst kind there is.
    #
    # The guard stays as it is: it protects against a reordered history,
    # which is what it was written to catch. What changes is that the
    # sanctioned path cannot produce the case. Equality is still allowed —
    # two transitions in the same second are ordinary — so clamping to the
    # last stamp invents no order, it only refuses to lose it.
    _stamp = _now_iso()
    _last = next((e.get("timestamp") for e in reversed(history)
                  if isinstance(e, dict) and isinstance(e.get("timestamp"), str)), None)
    if _last and _stamp < _last:
        _stamp = _last
    entry = {"timestamp": _stamp, "from": from_phase, "to": to_phase, "action": action,
             "by": _author()}
    # The tier the edge was taken under, stamped on the edge itself.
    #
    # Reaching IDLE wipes `tier` — that is what closing a ticket means. But the
    # post-write check replays the run that just closed, and with the tier gone
    # it could only look up edges in the empty `null` graph, so it declared EVERY
    # legitimate closeout an illegal state and then fired on every subsequent
    # tool call. The history is the audit trail; the tier is part of what
    # happened, so it belongs in the record rather than only in the header that
    # the closeout resets.
    run_tier = old_state.get("tier") or new_state.get("tier") or _resumed_from(old_state, "tier")
    if run_tier:
        entry["tier"] = run_tier
        # …and in the header too, when the header carries none. Resuming out of
        # IDLE is the only edge where the two can differ: `_resumed_from`
        # recovers the paused run's tier for the entry, and leaving the header
        # null emitted a state that contradicted its own newest edge. Post mode
        # reads a run's tier off the entries, so it saw FEATURE against a null
        # header and condemned as corrupt the exact bytes this helper had just
        # written with exit 0 — and the refusal it prints forbids repairing, so
        # one missing --tier bricked the pipeline and only the user could undo
        # it. Only IDLE clears a tier, and that branch cleared it above.
        if to_phase != "IDLE" and new_state.get("tier") is None:
            new_state["tier"] = run_tier
    # And the ticket, for the same reason: the entry is what answers "what
    # happened to which ticket", and the session boot reads it to work out which
    # sub-tickets of a split still have no closeout. The header's ticket is wiped
    # by the closeout, so an unstamped entry is unattributable forever after.
    # The fallback to the paused ticket now reaches only a `resume:`, which is
    # the edge it was written for: `main` refuses every other way out of IDLE
    # that does not name its ticket, instead of guessing. It used to guess, and a
    # sub-ticket of a split came out stamped with its parent's ID — two writes
    # later post mode found one run naming two tickets and condemned the state.
    run_ticket = (new_state.get("ticket") or old_state.get("ticket")
                  or _resumed_from(old_state, "ticket"))
    if run_ticket:
        entry["ticket"] = run_ticket
        # And in the header, for the reason the tier is: a resume restores the
        # run it is picking back up, and a header that names no ticket while its
        # newest edge names one is the same self-contradiction post mode reads as
        # corruption.
        if to_phase != "IDLE" and new_state.get("ticket") is None:
            new_state["ticket"] = run_ticket
    # And the mode the edge was taken under, stamped on the edge itself, when it
    # was taken without anyone being asked. A history that reads identically for
    # a run somebody watched and one that had nobody to watch it is a record that
    # lies by omission — and this is the only place that distinction can live,
    # because the header resets when the ticket closes.
    # Stamped with the name the ticket stores, as it is: a ticket that chose
    # the mode before #161 keeps its old name until it closes (#161).
    run_auto = new_state.get("autonomy") or old_state.get("autonomy")
    if daw_state.is_autopilot(run_auto):
        entry["autonomy"] = run_auto
    # A resume or a split child re-enters the work from IDLE, where `what` is
    # null by definition: it gets back the method version of the run it picks
    # up, read from that run's own pause, which is what the hook demands too.
    _verb = (action or "").strip().lower().split(":", 1)[0].strip()
    if (from_phase == "IDLE" and to_phase not in ("IDLE", "CLASSIFY")
            and _verb in ("resume", "split")):
        vt = _load_validator()
        new_state["what"] = vt.reentry_what(history, len(history), entry)
        new_state["specs"] = vt.reentry_specs(history, len(history), entry)
        _keep(new_state, "graph", vt.reentry_graph(history, len(history), entry))
        _keep(new_state, "steps", vt.reentry_steps(history, len(history), entry))
    # …and the method version is stamped on the edge, for the reason the tier
    # is: the pause that resets the header must still say which path it left.
    run_what = new_state.get("what") or old_state.get("what")
    if run_what:
        entry["what"] = run_what
    run_specs = new_state.get("specs") or old_state.get("specs")
    if run_specs:
        entry["specs"] = run_specs
    run_graph = new_state.get("graph") or old_state.get("graph")
    if run_graph:
        entry["graph"] = run_graph
    run_steps = new_state.get("steps") or old_state.get("steps")
    if run_steps:
        entry["steps"] = run_steps
    history.append(entry)
    new_state["history"] = history
    return new_state


_LOCK_FH = None      # held for the life of the process; released when it exits


def _config_modules():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_config
    import daw_workspace
    return daw_config, daw_workspace


def config_for_edge(root, old_state, new_state):
    """The state's `config` for this edge, or None when the edge records none.

    Leaving CLASSIFY (to anything but IDLE) records the config now. Resuming a
    paused ticket out of IDLE takes back the record it left CLASSIFY with, so a
    pause does not trade it for the live files. Exits 2 with the reason and the
    remedies when the config cannot be read.
    """
    from_phase = old_state.get("phase", "IDLE")
    to_phase = new_state.get("phase", "IDLE")
    ticket = new_state.get("ticket") or old_state.get("ticket")
    if to_phase in ("IDLE", "FREE") or not ticket:
        return None
    daw_config, daw_workspace = _config_modules()
    if from_phase == "IDLE" and to_phase != "CLASSIFY":
        try:
            with open(daw_config.record_path(root, ticket), encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError, daw_config.Invalid):
            return None
        ws = rec.get("workspace") if isinstance(rec, dict) else None
        if not isinstance(rec, dict) or not isinstance(rec.get("digest"), str):
            return None
        return {"workspace_sha": ws.get("sha") if isinstance(ws, dict) else None,
                "digest": rec["digest"]}
    if from_phase != "CLASSIFY":
        return None
    try:
        return daw_config.record(root, ticket)
    except daw_workspace.Unreachable as why:
        print("daw-transition: the organization's config cannot be read, so %s does not leave "
              "CLASSIFY and nothing was recorded: %s" % (ticket, why), file=sys.stderr)
        sys.exit(2)
    except daw_config.Invalid as why:
        print("daw-transition: the config %s would use does not resolve, so it does not leave "
              "CLASSIFY and nothing was recorded: %s" % (ticket, why), file=sys.stderr)
        sys.exit(2)


def _take_state_lock(state_path, vt):
    """Hold the state across read → validate → write, so two runs cannot interleave.

    The model is actively encouraged to issue parallel tool calls, and two
    `transition.py --write` runs in one turn is the ordinary case, not the
    exotic one. Read and write were not one critical section: both runs read the
    same phase, both validated against it, both wrote — and the second `replace`
    dropped the first one's edge on the floor while both reported success. A
    transition that exits 0 and is not there afterwards is the one failure this
    file exists to make impossible.

    The lock lives under `.daw-sessions/`, which git already ignores and the
    uninstaller already removes; a sidecar next to the state file would be an
    untracked file in every repo instead. It is advisory and best-effort — a
    filesystem without flock gets a no-op, which is why `_emit` also refuses to
    write over a state that changed since it was read.
    """
    global _LOCK_FH
    try:
        sess = os.path.join(daw_state.root_of(state_path), ".daw-sessions")
        os.makedirs(sess, exist_ok=True)
        _LOCK_FH = open(os.path.join(sess, "state.lock"), "a+", encoding="utf-8")
        vt._lock(_LOCK_FH)
    except OSError:
        _LOCK_FH = None


def define_artifact(root, state):
    """Where the ticket's what is, repo-relative, or None.

    The OpenSpec change DEFINE wrote for the ticket. For a legacy ticket (no
    `what` in its state) the PRD wins when there is one, as it does at the
    gate. FIX's RCA and QUICK-FIX's brief are not a what and are not shown.
    Never raises: a status line never breaks a write.
    """
    ticket = state.get("ticket")
    if not ticket or daw_receipt.rules_tier(state.get("tier")) in ("FIX", "QUICK-FIX"):
        return None
    prd = "docs/daw/prd/prd-%s.md" % ticket
    if state.get("what") is None and os.path.isfile(os.path.join(root, *prd.split("/"))):
        return prd
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import daw_change
        change = daw_change.find_change(root, ticket)
        return daw_change.change_folder(root, change) + "/" if change else None
    except Exception:
        return None


def _unchanged(state, root):
    """Why a fix left the descriptions as they are (#211), from the receipt of
    the step into CLOSEOUT, or None. Never raises, as `define_artifact`."""
    try:
        import daw_specs
        return daw_specs.unchanged_said(root, state.get("ticket"))
    except Exception:                    # noqa: BLE001 — a status line never breaks a write
        return None


def _added(vt, args, state, graph, block):
    """Why the marker may not move to `block`, for a step that what CODE changed
    brought (#284), or None: the question both hooks ask. The file that brought
    it is recorded first (#285): only `--write` asks."""
    if block == state.get("block"):
        return None
    try:
        vt.record_added(args.state, state, graph)
        return vt.added_refusal(daw_state.root_of(args.state), state, graph)
    except vt.Block as why:
        return str(why)


def _gates_owed(vt, state, root):
    """The gates the ticket owes by its files (#260), or None for every one: a
    ticket of version 1, and a state no repository is given for."""
    if root is None or state.get("graph") is None:
        return None
    import daw_steps
    owed = {row["step"] for row in vt._owes(root, state)}
    return {gate for gate, steps in daw_steps.OF_GATE.items() if owed & set(steps)}


def _status_box(state, vt, graph, root=None):
    """Where the run stands, printed by the tool that just moved it.

    The status line lived in prose — the orchestrator was to compose it after
    every transition — and two general runs measured it at roughly zero: the
    least obedient models are exactly the ones that skip decoration, and the
    users of those models are exactly the ones who most need to know where the
    pipeline stands. A line the TOOLING prints appears on every transition, on
    every harness, at zero obedience cost — the model can relay it or not, but
    it is in the transcript either way. The prose keeps asking for the richer
    version; this is the floor, not the ceiling.
    """
    phase = state.get("phase", "IDLE")
    ticket = state.get("ticket")
    title = state.get("title")
    who = (" · %s" % ticket if ticket else "") + (" — %s" % title if title else "")
    gates = state.get("gates") or {}
    earned = " ".join(sorted(g for g, v in gates.items() if v is True)) or "none yet"
    nxt = []
    try:
        edges = vt._effective_edges(graph, state.get("tier"))
        owed = _gates_owed(vt, state, root)
        for key in sorted(edges):
            cfg = edges.get(key)
            frm, to = key.split("->", 1)
            if frm != phase:
                continue
            need = [g for g in (cfg or {}).get("gates") or []
                    if owed is None or g in owed] if isinstance(cfg, dict) else None
            back = isinstance(cfg, dict) and cfg.get("clears")
            label = to + (" (needs %s)" % ", ".join(need) if need else "") \
                       + (" (back)" if back else "")
            nxt.append(label)
    except Exception:                    # a status line never breaks a write
        pass
    lines = ["── DAW ─ %s%s" % (phase, who),
             "   tier %s · autonomy %s · block %s" % (
                 state.get("tier") or "—",
                 daw_state.autonomy_mode(state.get("autonomy")) or state.get("autonomy"),
                 state.get("block") or "—"),
             "   gates earned: %s" % earned]
    what = define_artifact(root, state) if root else None
    if what:
        lines.append("   what: %s" % what)
    why = _unchanged(state, root) if root and phase == "CLOSEOUT" else None
    if why:
        lines.append("   described behaviour: unchanged — %s" % why)
    if nxt:
        lines.append("   next: %s" % " · ".join(nxt))
    return "\n".join(lines)


def _specs_step(root, ticket, old_state, new_state):
    """What this edge does to `openspec/` (`daw_specs`, #207), and its undo.

    Into CLOSEOUT from the phase before it, the ticket's change is applied and
    archived, or a fix's receipt says why there is none; back to VERIFY (a
    QUICK-FIX, to CODE), that is taken back. A resume into CLOSEOUT is not
    the step again: it ran before the pause. Exits 2 with the reason, with
    nothing written, when it cannot be done.
    """
    frm, to = old_state.get("phase", "IDLE"), new_state.get("phase", "IDLE")
    if to == "CLOSEOUT" and frm not in ("IDLE", "CLOSEOUT"):
        name = "run_step"
    elif frm == "CLOSEOUT" and to not in ("IDLE", "CLOSEOUT"):
        name = "revert_step"
    else:
        return None
    if new_state.get("specs") is None:
        return None
    import daw_specs
    try:
        return getattr(daw_specs, name)(root, ticket, new_state)
    except (daw_specs.SpecsRefused, daw_specs.SpecsUnknown) as why:
        print("daw-transition: nothing was written: %s: %s." % (
            "openspec/specs/ could not be left as the ticket says" if name == "run_step" else
            "what the edge into CLOSEOUT did to openspec/ could not be taken back", why),
            file=sys.stderr)
        sys.exit(2)


def _claimed_late(vt, graph, old_state, new_state):
    """The gates this step claims after their phase, which an edge passed (#285):
    what that edge does when it asks for one is done now."""
    fresh = (new_state.get("history") or [])[len(old_state.get("history") or []):]
    return {gate for entry in fresh for gate in vt.added_gates(new_state, graph, entry)}


def _specs_approval(root, ticket, old_state, new_state, late=()):
    """The journal line that says what the ticket's change was approved against
    (`daw_specs`, #208), on the edge that approves it, or on the claim of a
    `define` that edge passed (`late`, #285); None on any other. Exits 2 with
    the reason, with nothing written, when it cannot be made."""
    if ((old_state.get("phase"), new_state.get("phase")) != ("DEFINE", "PLAN")
            and "define" not in late):
        return None
    if new_state.get("specs") is None:
        return None
    import daw_specs
    try:
        return daw_specs.approval_line(root, ticket, new_state)
    except (daw_specs.SpecsRefused, daw_specs.SpecsUnknown) as why:
        print("daw-transition: nothing was written: what the ticket's OpenSpec change is approved "
              "against could not be recorded: %s." % why, file=sys.stderr)
        sys.exit(2)


def _undo_all(held):
    """Every undo of a transition that did not land, the newest first."""
    while held:
        left = held.pop()()
        if left:
            print("daw-transition: %s." % left, file=sys.stderr)


def _emit(args, state, seen=None, vt=None, graph=None, old_state=None):
    """Print the state, and land it when asked, with what its edge does to
    `openspec/`: a transition that does not land, whatever stopped it, leaves
    neither."""
    held = []
    try:
        _land(args, state, seen, vt, graph, old_state, held)
    except BaseException:
        _undo_all(held)
        raise


def _land(args, state, seen, vt, graph, old_state, held):
    """`_emit`'s work. One writer, so `--claim` and a transition cannot drift on
    atomicity. `held` gets the undo of each thing done until the commit lands."""
    # Redacted like its journal copy, so history and journal stay equal (#111).
    emitted = daw_worker.scrub(json.dumps(state, indent=2, ensure_ascii=False))
    root = daw_state.root_of(args.state)
    kind, _ = daw_state.kind_of(args.state)
    dest, after = _destination(args, root, kind, old_state or {}, state)
    if args.write:
        # Compare-and-write. The lock above serialises the ordinary case; this
        # answers the case where there is no lock to take — an NFS mount, a
        # filesystem without flock — by refusing rather than by overwriting work
        # that landed while this run was thinking. `seen` is the exact text the
        # state was read from.
        if seen is not None:
            try:
                with open(args.state, encoding="utf-8") as fh:
                    current = fh.read()
            except OSError:
                current = ""
            if current.strip() != (seen or "").strip():
                print("daw-transition: the state changed on disk while this transition was being "
                      "built, so writing it would drop whatever landed in between. Nothing was "
                      "written. Re-read %s and run the helper again."
                      % daw_state.display(args.state), file=sys.stderr)
                sys.exit(2)
        # Before anything is written: a commit that would need a signing prompt
        # nobody can answer stops the transition here, with git's reason (C8).
        if after is not None:
            blocked = signing_blocked(root)
            if blocked:
                print("daw-transition: nothing was written: " + blocked, file=sys.stderr)
                sys.exit(2)
            reason = after("prepare")
            if reason:
                print("daw-transition: nothing was written: " + reason, file=sys.stderr)
                sys.exit(2)
        try:
            with open(dest, encoding="utf-8") as fh:
                previous = fh.read()
        except OSError:
            previous = None
        approval, late = None, _claimed_late(vt, graph, old_state or {}, state) if vt else ()
        if daw_state.kind_of(dest)[0] == "ticket":
            approval = _specs_approval(root, daw_state.kind_of(dest)[1], old_state or {}, state,
                                       late)
            step = _specs_step(root, daw_state.kind_of(dest)[1], old_state or {}, state)
            if step is not None:
                held += [step, lambda: _restore(dest, previous)]
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        # Atomic on purpose: the state is read by hooks between any two shell
        # commands, and a half-written file reads as corruption. The temp name
        # carries the pid because two writers sharing one `.tmp` can splice their
        # halves into a single file that parses and says something neither wrote.
        tmp = "%s.%d.tmp" % (dest, os.getpid())
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(emitted + "\n")
            os.replace(tmp, dest)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        # A ticket's proof rides along in the commit of the step that earned
        # it (#103): the transition goes into the ticket's journal (and its
        # local mirror), `history.md` is rendered from it, and the evidence
        # this edge's gates accepted is copied into the folder. Undone with
        # the state when the commit is refused.
        undo = None
        if vt is not None and daw_state.kind_of(dest)[0] == "ticket":
            undo = _record_proof(root, dest, vt, old_state or {}, state, approval, late)
            if held:
                held.append(undo)
        if after is not None:
            reason = after("commit")
            if reason:
                # The commit failed (a repository hook refused it, say): the
                # state goes back to what it was, and the reason is named.
                if undo is not None:
                    undo()
                _restore(dest, previous)
                print("daw-transition: the state was not changed, because DAW's commit of its "
                      "folder did not land: %s" % reason, file=sys.stderr)
                sys.exit(2)
        held.clear()                     # it landed: nothing after this takes it back
        if after is not None:
            after("done")
        _clear_parked_row(root, old_state or {}, state)
    print(emitted)
    if args.write and vt is not None:
        # On stderr, like every note here: stdout is the state, and the box is
        # for whoever is reading the run — printed by the tool so it exists on
        # every harness, whatever the model does with its prose.
        print(_status_box(state, vt, graph, root), file=sys.stderr)
    if not args.write and kind != "legacy":
        print("daw-transition: PREVIEW — nothing was written. A ticket's state is written by "
              "this helper alone: run the same command again with --write.", file=sys.stderr)
        return
    if not args.write:
        # The helper PRINTS by design: the state has to land through a `Write`,
        # because that is the door PreToolUse guards. What it did not do was say
        # so, and its stdout is a complete, valid state file — indistinguishable
        # from one that landed.
        #
        # Measured live on Copilot: the model ran the documented command, read
        # back a state saying `"phase": "CLASSIFY"`, told the user the pipeline
        # had advanced, and went on classifying. On disk the phase was still
        # IDLE, `history` was empty and no journal line existed. Exit 0, DAW's
        # own JSON, and a transition that never happened — the failure that
        # looks exactly like success.
        #
        # On stderr so nothing that parses stdout has to change, and next to the
        # output it governs, which is the only place a rule is certain to be
        # read.
        print("daw-transition: PREVIEW — nothing was written. The JSON above is the state to "
              "write; the write itself goes through a `Write` of the legacy state file on purpose, "
              "because that is the door PreToolUse guards. It has NOT been written yet: copy "
              "the JSON into that Write. A shell redirect (`>`, tee, sed -i) bypasses the guard "
              "and is refused.", file=sys.stderr)


def _clear_parked_row(root, old_state, new_state):
    """An edge that clears `parked` without `daw unpark` (an abandon, #109)
    clears the ticket record's row too, best effort: a dead ticket's row must
    not say it waits on a person. A notice, never a failed transition."""
    if not isinstance(old_state.get("parked"), dict) or new_state.get("parked") is not None:
        return
    ticket = old_state.get("ticket")
    if not daw_state.ticket_id_ok(ticket):
        return
    try:
        import daw_tickets
        said = daw_tickets.set_parked(root, ticket, None, None)
    except Exception as exc:                  # noqa: BLE001 — bookkeeping
        said = "the ticket record's row was not updated (%s)" % exc
    if said:
        print("daw-transition: %s" % said, file=sys.stderr)


def _snapshot(paths):
    """What each file held, so a refused commit can put it back."""
    out = {}
    for path in paths:
        try:
            with open(path, "rb") as fh:
                out[path] = fh.read()
        except OSError:
            out[path] = None
    return out


def _put_back(saved):
    for path, data in saved.items():
        try:
            if data is None:
                if os.path.lexists(path):
                    os.unlink(path)
            else:
                with open(path, "wb") as fh:
                    fh.write(data)
        except OSError:
            pass


# The drafts the agent writes in `.daw-work/` that a gate reads, copied byte
# for byte into the ticket's `evidence/` by the move whose gate read them
# (#103, B1): later checks, and a clone, read the copy. The agent never writes
# the folder; DAW does, here. Each name is copied only on the move that used
# it, so a draft left in `.daw-work/` is not re-copied at every later step.
# The go-back proposal is not copied: its gate is about this session's turn
# (its seal lives in `.daw-sessions/`), and no gate would read the copy.
def _evidence_for_edge(root, vt, old_state, new_state, late=()):
    old_h = old_state.get("history") or []
    new_h = new_state.get("history") or []
    fresh = [e for e in new_h[len(old_h):] if isinstance(e, dict)]
    ticket = new_state.get("ticket") or old_state.get("ticket")
    work = os.path.join(root, ".daw-work")
    names = []
    for entry in fresh:
        if entry.get("from") == "CLASSIFY":
            names.append("context-check-%s.md" % ticket)
            if entry.get("to") == "DEFINE":
                # The one edge `impact_receipt_missing` reads the verdict on.
                names.append("impact-%s.md" % ticket)
        if entry.get("from") == "PLAN" and entry.get("to") == "CODE":
            # The impact scanner's result (#152), which
            # `impact_scan_receipt_missing` reads on this edge.
            names.append("impact-scan-%s.md" % ticket)
    if "spec" in late:
        names.append("impact-scan-%s.md" % ticket)      # what `claim_refusal` read
    # Moving the block marker inside CODE spends the finished block's reviews
    # (`block_review_missing`): `--block N/M` is an in-phase update, with no
    # history entry, and the file is named by the block number alone.
    if old_state.get("phase") == new_state.get("phase"):
        finished = vt.finished_block(old_state.get("block"), new_state.get("block"))
        if finished is not None:
            names.append("review-block-%s.md" % finished)
    return [n for n in dict.fromkeys(names) if os.path.isfile(os.path.join(work, n))]


def _digest_of_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return daw_receipt.digest_of(fh.read())
    except (OSError, UnicodeDecodeError):
        return "unreadable"


def _record_proof(root, dest, vt, old_state, new_state, approval=None, late=()):
    """Journal the step (with its `approval` line, when it has one), render
    `history.md` and copy the edge's evidence into the ticket's folder. Returns
    the undo for a refused commit."""
    ticket = daw_state.kind_of(dest)[1]
    evidence = daw_state.evidence_dir(root, ticket)
    names = _evidence_for_edge(root, vt, old_state, new_state, late)
    names_and_receipts = names + ["impact-validated-%s" % _digest_of_file(
        os.path.join(root, ".daw-work", n)) for n in names if n.startswith("impact-")]
    saved = _snapshot([daw_state.ticket_journal_path(root, ticket),
                       daw_state.journal_path(root),
                       daw_state.history_path(root, ticket)]
                      + [os.path.join(evidence, n) for n in names_and_receipts])
    copied = []
    for name in names:
        src = os.path.join(root, ".daw-work", name)
        try:
            with open(src, "rb") as fh:
                data = daw_worker.redact_bytes(fh.read())[0]
            os.makedirs(evidence, exist_ok=True)
            with open(os.path.join(evidence, name), "wb") as fh:
                fh.write(data)
        except OSError:
            continue
        copied.append({"record": "evidence", "name": name, "ticket": ticket,
                       "digest": hashlib.sha256(data).hexdigest()[:12]})
        if name.startswith("impact-"):
            # …and the receipt its validation earned, written in CLASSIFY,
            # where nothing had a folder yet: DAW puts it beside the verdict.
            receipt = "impact-validated-%s" % _digest_of_file(src)
            held = os.path.join(daw_state.receipts_dir(root, None), receipt)
            if os.path.isfile(held):
                shutil.copyfile(held, os.path.join(evidence, receipt))
    vt.record_journal(dest)
    if copied or approval:
        vt._journal_append(dest, copied + ([approval] if approval else []))
    return lambda: _put_back(saved)


def _drop_unborn_folder(root, ticket):
    """A ticket's folder whose `state.json` never landed: the edge out of
    CLASSIFY was refused after its config was recorded. Nothing of it stays."""
    if not os.path.exists(daw_state.ticket_path(root, ticket)):
        shutil.rmtree(daw_state.ticket_dir(root, ticket), ignore_errors=True)
        for empty in (os.path.join(root, *daw_state.TICKETS.split("/")),
                      os.path.join(root, daw_state.TICKETS.split("/")[0])):
            try:
                os.rmdir(empty)          # only when nothing else is in it
            except OSError:
                break


def _restore(path, previous):
    try:
        if previous is None:
            os.unlink(path)
            try:
                os.rmdir(os.path.dirname(path))
            except OSError:
                pass
        else:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(previous)
    except OSError:
        pass


def _destination(args, root, kind, old_state, new_state):
    """(path to write, step callback or None) for this write (#102).

    A legacy state is written where it is, with no git. The CLASSIFY file is
    written in place until the edge that leaves CLASSIFY, which opens the
    ticket's branch, writes `daw/tickets/<ID>/state.json` there, removes the
    CLASSIFY file and commits. A ticket's file is written and committed, until
    the `pr` gate is claimed. The callback is called with "prepare" (before any
    write; returns a reason to stop), "commit" (after the write; returns a
    reason to restore) and "done".
    """
    if kind == "legacy":
        return args.state, None
    frm = old_state.get("phase", "IDLE")
    to = new_state.get("phase", "IDLE")
    if kind == "classify":
        if to in ("IDLE", "CLASSIFY") or frm != "CLASSIFY":
            if to == "IDLE":
                # Walking away from CLASSIFY: no ticket, no branch, no file.
                return args.state, lambda step: _drop_classify(args.state) if step == "done" else None
            return args.state, None
        ticket = new_state.get("ticket")
        branch = daw_state.branch_name(new_state.get("tier"), ticket, args.branch_name)

        def leave(step):
            if step == "prepare":
                return _open_branch(root, branch)
            if step == "commit":
                return _commit_and_push(root, ticket, frm, to)
            _drop_classify(args.state)
            return None
        return daw_state.ticket_path(root, ticket), leave
    ticket = daw_state.kind_of(args.state)[1]
    # Reaching IDLE releases the ticket (#104): `owner` is null in the state it
    # writes, the heartbeat stops and its ref goes from origin.
    releasing = to == "IDLE" and bool(old_state.get("owner"))
    if not _commits(old_state, new_state):
        if to == "IDLE" and daw_lease.owner_at(root, "HEAD", ticket):
            # The one commit after the `pr` claim (#104, C1): the committed
            # state with `owner` null, nothing else.
            def release(step):
                if step == "commit":
                    return daw_lease.release_committed(root, ticket)
                if step == "done":
                    _end_heartbeat(root, ticket)
                return None
            return args.state, release
        return args.state, None
    verb = str(new_state.get("history", [{}])[-1].get("action") or "").strip().lower()
    kind_said, _, why = verb.partition(":")
    pausing = to == "IDLE" and kind_said.strip() in ("pause", "paused")
    # A run that split its ticket (#156) is not over: `daw run` reads the state this
    # leaves, on the ticket's branch, to say how it ended and to release the ticket.
    splits_alone = daw_state.run_scope() is not None and why.strip().startswith("split into")

    def record(step):
        if step == "commit":
            return _commit_and_push(root, ticket, frm, to)
        if step == "done" and releasing:
            _end_heartbeat(root, ticket)
        if step == "done" and pausing and not splits_alone:
            _back_to_default(root)
        return None
    return args.state, record


def _back_to_default(root):
    """After a pause, whose state stays on the branch: the checkout goes back to
    the default one. The pause is made by now, so what stops this is said."""
    try:
        _, name = _default_branch(root)
        if name:
            ask.git(root, "checkout", "--quiet", name, act=True).must()
    except ask.CouldNotAsk as why:
        print("daw-transition: the pause is committed on its branch, and the checkout stays "
              "there: %s" % why, file=sys.stderr)


def _end_heartbeat(root, ticket):
    why = daw_lease.end(root, ticket)
    if why:
        print("daw-transition: %s is released, but %s." % (ticket, why), file=sys.stderr)


def _resume_checkout(args):
    """`--resume <ID>`: back on the paused ticket's branch, whose committed state
    the resume entry is appended to (C6)."""
    root = daw_state.find_root()
    if not root:
        _default_state()
    if not daw_state.ticket_id_ok(args.resume):
        print("daw-transition: %r is not a ticket ID." % args.resume, file=sys.stderr)
        sys.exit(2)
    if daw_state.branch_ticket(root) != args.resume:
        branch = _ticket_branch(root, args.resume)
        if branch is None:
            print("daw-transition: no single local branch names %s, so there is nothing to "
                  "resume here." % args.resume, file=sys.stderr)
            sys.exit(2)
        # The branch, or the commit of a detached checkout.
        left = ask.branch(root) or ask.head(root)
        done = ask.git(root, "checkout", "--quiet", branch, act=True)
        if not done.asked:
            print("daw-transition: git could not check out %s: %s" % (branch, done.failure),
                  file=sys.stderr)
            sys.exit(2)
        # Where a refused resume puts the checkout back (#167).
        _RESUMED.append((root, left))
    path = daw_state.ticket_path(root, args.resume)
    if not os.path.isfile(path):
        print("daw-transition: %s has no state on its branch." % args.resume, file=sys.stderr)
        sys.exit(2)
    args.state = path


_RESUMED = []           # where a `--resume` under way found the checkout


def _undo_resume_checkout():
    """A refused `--resume` leaves the checkout where it found it: the branch
    `_resume_checkout` left, when it moved at all (#167). Whatever refuses it,
    this is called once, where the program ends."""
    back = _RESUMED.pop() if _RESUMED else None
    if not back or not back[1]:
        return
    done = ask.git(back[0], "checkout", "--quiet", back[1], act=True)
    if not done.asked:
        print("daw-transition: the checkout stays on the ticket's branch: git could not go "
              "back to %s: %s" % (back[1], done.failure), file=sys.stderr)


def _check_blockers(root, ticket):
    """What the ticket waits on (#154), asked of `daw_blockers`, the one place
    that knows, before a forward edge records or writes anything. Nobody reads
    a warning in a run, so there only `clear` goes on: False when it stops."""
    import daw_blockers
    verdict = daw_blockers.blocked(root, ticket)
    if verdict["state"] == daw_blockers.CLEAR:
        return True
    unattended = daw_state.run_scope() is not None
    for line in daw_blockers.lines(verdict):
        print("daw-transition: %s" % line, file=sys.stderr)
    if unattended:
        print("daw-transition: whether %s may go on is `%s`, and a run goes on only when it is "
              "`clear`. Nothing was written." % (ticket, verdict["state"]), file=sys.stderr)
    return not unattended


def _from_its_parent(root, ticket, args, old_state, vt):
    """Fill `args` with the tier (`vt.part_tier`), the title and the autonomy of a
    part's parent (#156), where neither the command line nor the state says one. A
    part that cannot be read fills nothing: `_check_ticket_registered` says why."""
    import daw_tickets
    try:
        found = daw_tickets.part_of(root, ticket)
    except (daw_tickets.Failed, daw_tickets.Invalid):
        return
    its = dict(found[0], tier=vt.part_tier(found[0])) if found else {}
    for name in ("tier", "title", "autonomy") if found else ():
        if getattr(args, name) is None and old_state.get(name) is None:
            setattr(args, name, its.get(name))


def _pre_pause_header(root, ticket):
    """The ticket's state as its branch last committed it outside IDLE: what the
    pause set aside. {} when git has no such version. Raises when git cannot
    say: a resume with less than the ticket held would lose its gates."""
    rel = "%s/%s/%s" % (daw_state.TICKETS, ticket, daw_state.STATE_FILE)
    if ask.head(root) is None:
        return {}
    for sha in ask.git(root, "log", "--format=%H", "--", rel).out.splitlines():
        data = daw_lease.state_at(root, sha, ticket)
        if isinstance(data, dict) and data.get("phase", "IDLE") != "IDLE":
            return data
    return {}


def _drop_classify(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser(description="Emit (and with --write, land) the next state for an FSM transition.")
    ap.add_argument("--to", default=None, help="Destination phase (CLASSIFY, DEFINE, PLAN, CODE, VERIFY, CLOSEOUT, IDLE; DISCOVERY only for a ticket opened before /daw-explore replaced it). Omit only with --claim.")
    ap.add_argument("--action", default=None, help="Description of the transition, for the history entry.")
    ap.add_argument("--claim", action="append", default=[],
                    help="Mark a gate true WITHOUT moving phase (repeatable). This is how a gate is "
                         "earned: in the phase that owns it, before the edge that demands it; or, in "
                         "CODE, VERIFY or CLOSEOUT, one an earlier edge passed and the ticket owes "
                         "now (`daw steps <ID>`). Without "
                         "it the helper could not close a ticket in ANY tier — CLOSEOUT->IDLE wants "
                         "`commit` and `pr`, reaching IDLE wipes the gates, so --gate on that edge was "
                         "silently discarded and the only way through was a hand-written Write."),
    ap.add_argument("--gate", action="append", default=[], help="Gate to set to true (repeatable).")
    ap.add_argument("--clear-gate", dest="clear_gates", action="append", default=[],
                    help="Gate to drop (repeatable). The corrective loop VERIFY->CODE clears "
                         "tests and sast: the fix has to re-earn them.")
    ap.add_argument("--type", "--tier", dest="tier", choices=_tiers(), default=None,
                    help="Type of the work: FEAT, BUG, DOC or TASK (enum). The only metadata the "
                         "FSM needs to route the graph. The tiers before them (FEATURE, FIX, "
                         "QUICK-FIX) open no new ticket; only one already open walks with one. "
                         "`--tier` is the same flag.")
    ap.add_argument("--file", dest="files", action="append", default=[], metavar="PATH",
                    help="A file the ticket will change, from the repository's root (repeatable). "
                         "Only on the edge out of CLASSIFY, with a type: what the ticket owes is "
                         "computed from it (`daw steps <ID>`).")
    ap.add_argument("--owe", action="append", default=[], metavar="STEP",
                    help="A step the ticket owes besides the ones its type and its files ask for, "
                         "by the name `daw steps` prints (repeatable). On the same edge. Nothing "
                         "takes a step away.")
    ap.add_argument("--ticket", default=None,
                    help="The ticket this run belongs to. Set it on the edge that classifies the "
                         "request; a gate cannot be claimed without one, because the ticket is "
                         "how every receipt finds its document.")
    ap.add_argument("--title", default=None,
                    help="The ticket's one-line name, set on the same edge as --ticket. Without "
                         "it the state names no work and every line the user reads afterwards is "
                         "the model remembering it.")
    ap.add_argument("--tracker", default=None,
                    help="The tracker ticket this run belongs to, when there is one.")
    ap.add_argument("--autonomy", default=None, metavar="{step-by-step,autopilot}",
                    help="How much of the run waits for the user: step-by-step or autopilot. Set "
                         "in CLASSIFY, with the user looking at the box; the hook refuses a "
                         "change anywhere else. Absent leaves whatever the state carries, and "
                         "absent there means step-by-step. The names before #161 are taken too, "
                         "and the new one is stored.")
    ap.add_argument("--block", default=None,
                    help='CODE progress: "N/M" after finishing block N of M, or "none" once the '
                         "last block is done. An in-phase update: no history entry, no phase "
                         "change. The flag exists because the phase rules order this field "
                         "updated once per block and the helper had no operation for it — the "
                         "paths left were a hand Edit the reconstruction guard fails closed on, "
                         "or the shell the method forbids. Measured live, both, same day.")
    # --set was removed (free text through shell args broke the quoting). It is
    # kept registered and hidden only so we can return an actionable message.
    ap.add_argument("--set", dest="sets", action="append", default=[], help=argparse.SUPPRESS)
    ap.add_argument("--state", default=None,
                    help="Path of the state (found by daw_state.resolve if omitted).")
    ap.add_argument("--branch-name", dest="branch_name", default=None,
                    help="The short name of the ticket's branch, 2-4 kebab-case words: required "
                         "on the edge that leaves CLASSIFY, which creates "
                         "<prefix>/<ID>-<short-name> from origin/<default>.")
    ap.add_argument("--resume", default=None, metavar="ID",
                    help="Check out the paused ticket's branch and append the `resume:` entry to "
                         "the state committed there (the phase it was paused in).")
    ap.add_argument("--session", default=None, metavar="ID",
                    help="This session's id, as the session start printed it: the same flag "
                         "`daw take` and `daw release` take. A ticket somebody owns is written "
                         "only by its owner's session (#167); a ticket nobody owns needs none.")
    ap.add_argument("--graph", default=_DEFAULT_GRAPH, help="Path of transition-graph.json.")
    ap.add_argument("--write", action="store_true",
                    help="Write the validated state to --state atomically (temp file + rename) "
                         "instead of only printing it. Shell redirection onto the state file "
                         "truncates it BEFORE this script can read it — measured live — so "
                         "never redirect onto the state; use this flag.")
    args = ap.parse_args()
    # The mode, checked here rather than by `choices`, so the refusal names
    # only the two modes that exist (#161).
    if args.autonomy is not None and daw_state.autonomy_mode(args.autonomy) is None:
        print("daw-transition: --autonomy takes %s, got %r."
              % (daw_state.modes_named(), args.autonomy), file=sys.stderr)
        sys.exit(2)
    # A name before #161 is taken, and the new one is stored: said on stderr,
    # because stdout is the state the caller pastes.
    if args.autonomy is not None and daw_state.autonomy_mode(args.autonomy) != args.autonomy:
        _mode = daw_state.autonomy_mode(args.autonomy)
        print('daw-transition: autonomy: "%s" is now "%s" (stored as %s)'
              % (args.autonomy, _mode, _mode), file=sys.stderr)
        args.autonomy = _mode
    explicit_state = args.state is not None
    if args.resume is not None:
        _resume_checkout(args)
    if args.state is None:
        args.state = _default_state()

    block_given = args.block is not None
    block_val = None
    if block_given:
        raw = args.block.strip().lower()
        if raw in ("none", "null", "-"):
            block_val = None
        elif re.fullmatch(r"[1-9]\d*/[1-9]\d*", args.block.strip()):
            block_val = args.block.strip()
        else:
            print('daw-transition: --block takes "N/M" (e.g. 2/5) or "none".', file=sys.stderr)
            sys.exit(2)
    if block_given and args.to:
        print("daw-transition: --block is an in-phase update and does not go with --to — the "
              "edges that move phase manage the field themselves (leaving CODE backwards "
              "clears it; reaching IDLE parks it). Update it on its own, or with --claim.",
              file=sys.stderr)
        sys.exit(2)

    if args.sets:
        print(
            "daw-transition: --set was removed (free text through shell args broke the "
            "quoting). Use --type <TYPE> for the type and --ticket <ID> for the ticket; "
            "fill in title/tracker in the SAME Write where you paste the helper's output.",
            file=sys.stderr,
        )
        sys.exit(2)

    vt = _load_validator()
    # The SAME reader the hook uses, and refusing where it refuses. `_load_disk_state`
    # answers a truncated or unparseable file with a fresh IDLE — which is exactly
    # right for the hook (it has another check for that) and catastrophic here,
    # because `--write` then lands that fresh IDLE ON TOP of the file. The one
    # thing the whole product exists to protect, destroyed by the tool the method
    # tells the model to reach for first, in precisely the situation where the
    # orchestrator says STOP and report (rule 4). Two readers of one file with
    # opposite failure modes is the shape this project keeps finding.
    _take_state_lock(args.state, vt)
    try:
        old_text, old_state = vt._read_state_or_refuse(args.state)
    except vt.Block as exc:
        print("daw-transition: %s" % exc, file=sys.stderr)
        sys.exit(2)
    # The version the ticket walks (#259), which the state on disk names. The
    # edge out of CLASSIFY and the way back from a pause name it below, once the
    # next state holds it. Exits 2 with a message if the graph will not load.
    graph = _graph_or_exit(vt, vt.graph_for, args.graph, old_state)
    _kind = daw_state.kind_of(args.state)[0]
    if (_kind == "ticket" and args.resume is None and args.to == "CLASSIFY"
            and old_state.get("phase", "IDLE") == "IDLE"):
        # A new ticket from a paused ticket's branch: it starts in the CLASSIFY
        # file, never in the paused ticket's folder.
        args.state = daw_state.classify_path(daw_state.root_of(args.state))
        _kind = "classify"
        try:
            old_text, old_state = vt._read_state_or_refuse(args.state)
        except vt.Block as exc:
            print("daw-transition: %s" % exc, file=sys.stderr)
            sys.exit(2)
    if args.resume is not None:
        if old_state.get("phase", "IDLE") != "IDLE":
            print("daw-transition: %s is not paused: its state is in %s."
                  % (args.resume, old_state.get("phase")), file=sys.stderr)
            sys.exit(2)
        _at = vt._paused_at(old_state.get("history") or [], len(old_state.get("history") or []),
                            args.resume)
        if not _at:
            print("daw-transition: %s has no pause to resume." % args.resume, file=sys.stderr)
            sys.exit(2)
        args.to = args.to or _at
        args.action = args.action or "resume: %s" % args.resume
        args.ticket = args.ticket or args.resume

    # A block's run (#118) moves no ticket, whatever its phase allows.
    if args.write:
        _block = daw_state.run_block_reason("`transition.py --write`")
        if _block:
            print("daw-transition: " + _block, file=sys.stderr)
            sys.exit(2)

    # Only the owner's session writes a taken ticket (#167): checked here, by
    # the script itself, so it holds with or without the hooks and whatever the
    # shell line looked like, before any file, commit or push.
    if args.write and _kind == "ticket":
        _owned = daw_lease.write_refusal(daw_state.root_of(args.state),
                                         daw_state.kind_of(args.state)[1], args.session)
        if _owned:
            print("daw-transition: " + _owned, file=sys.stderr)
            sys.exit(2)

    # A run (#110) moves only its own ticket, and only out of its own phase;
    # outside a run this asks nothing.
    _phase = old_state.get("phase", "IDLE")
    _scope = (daw_state.run_scope_reason(
        daw_state.root_of(args.state),
        transition=(old_state.get("ticket") or args.ticket, _phase, args.to))
        if args.to else daw_state.run_scope_reason(daw_state.root_of(args.state), phase=_phase))
    if _scope:
        print("daw-transition: " + _scope, file=sys.stderr)
        sys.exit(2)

    # A legacy ticket still open in this checkout keeps it (C7): a new ticket
    # starts only once it closes.
    if (args.to == "CLASSIFY" and not explicit_state
            and daw_state.resolve(daw_state.root_of(args.state))[0] == "legacy"):
        print("daw-transition: a ticket opened before DAW kept state on branches is still open "
              "here, in the legacy state file, and it keeps it until it closes "
              "(docs/LEGACY-STATE.md). Finish or pause it before starting a new ticket.",
              file=sys.stderr)
        sys.exit(2)

    if args.files or args.owe:
        _type = args.tier or old_state.get("tier")
        if (_phase != "CLASSIFY" or args.to in (None, "IDLE", "CLASSIFY")
                or vt.graph_of_type(_type) is None):
            print("daw-transition: --file and --owe go on the edge out of CLASSIFY, with --type "
                  "FEAT, BUG, DOC or TASK: they are what the box names, and they hold until the "
                  "ticket closes. The cause and the Spec name the files that come up later.",
                  file=sys.stderr)
            sys.exit(2)
        import daw_steps
        try:
            daw_steps.known(_type, args.owe)
        except ValueError as exc:
            print("daw-transition: --owe: %s" % exc, file=sys.stderr)
            sys.exit(2)

    if args.claim:
        if args.to or args.action:
            print("daw-transition: --claim marks gates in the CURRENT phase and takes no edge, so "
                  "it does not go with --to/--action. Claim first, then transition.", file=sys.stderr)
            sys.exit(2)
        bad = [g for g in args.claim if g not in vt.GATE_EVIDENCE]
        if bad:
            print("daw-transition: unknown gate(s) %s. Known: %s"
                  % (", ".join(bad), ", ".join(sorted(vt.GATE_EVIDENCE))), file=sys.stderr)
            sys.exit(2)
        claimed = json.loads(json.dumps(old_state))
        if block_given:
            if args.write:
                _reason = vt.block_review_missing(
                    daw_state.root_of(args.state),
                    old_state.get("block"), block_val) or _added(vt, args, old_state, graph,
                                                                 block_val)
                if _reason:
                    print("daw-transition: " + _reason, file=sys.stderr)
                    sys.exit(2)
            claimed["block"] = block_val
        gates = dict(claimed.get("gates") or {})
        gates.update({g: True for g in args.claim})
        claimed["gates"] = gates
        # The claim is an EVENT: it appends its own history entry, so the audit
        # trail records where the gate was (re-)earned and the post replay reads
        # THAT instead of re-litigating whatever edge happened to be newest.
        # Before this, an in-phase claim was invisible — and after a corrective
        # edge the replay condemned the re-earned gate; two live runs wedged
        # exactly there, through this very branch.
        phase = old_state.get("phase", "IDLE")
        stamp = _now_iso()
        hist = list(claimed.get("history") or [])
        last_ts = next((e.get("timestamp") for e in reversed(hist)
                        if isinstance(e, dict) and isinstance(e.get("timestamp"), str)), None)
        if last_ts and stamp < last_ts:
            stamp = last_ts
        event = {"timestamp": stamp, "from": phase, "to": phase,
                 "action": "claim: " + ", ".join(sorted(set(args.claim))),
                 "by": _author()}
        if old_state.get("tier"):
            event["tier"] = old_state["tier"]
        if old_state.get("graph"):
            event["graph"] = old_state["graph"]
        if old_state.get("steps"):
            event["steps"] = old_state["steps"]
        if old_state.get("ticket"):
            event["ticket"] = old_state["ticket"]
        hist.append(event)
        claimed["history"] = hist
        try:
            reason = vt.claim_refusal(daw_state.root_of(args.state), claimed, graph, [event])
        except vt.Block as exc:
            reason = str(exc)
        reason = reason or vt.gate_evidence_missing(daw_state.root_of(args.state),
                                                    claimed, args.claim)
        if reason:
            print("daw-transition: " + reason, file=sys.stderr)
            sys.exit(2)
        try:
            vt.validate(old_state, claimed, graph, state_path=args.state)
        except vt.Block as exc:
            print("daw-transition: %s" % exc, file=sys.stderr)
            sys.exit(2)
        _emit(args, claimed, seen=old_text, vt=vt, graph=graph, old_state=old_state)
        if phase == "CLOSEOUT" and "define" in vt.added_gates(claimed, graph, event):
            print("daw-transition: the edge into CLOSEOUT applies the ticket's OpenSpec change, and "
                  "it was taken before this claim. Go back to VERIFY and take that edge again, or "
                  "`daw verify` fails the change as not applied.", file=sys.stderr)
        return

    if block_given and not args.to:
        updated = json.loads(json.dumps(old_state))
        if block_val is not None and updated.get("phase") != "CODE":
            print("daw-transition: --block names implementation progress, and %s is not CODE. "
                  "Clearing it (--block none) is fine anywhere; setting it only means "
                  "something while the blocks are being implemented."
                  % updated.get("phase", "IDLE"), file=sys.stderr)
            sys.exit(2)
        if args.write:
            # The marker means block N FINISHED, and finishing includes the two
            # reviews on disk — the same check the hook runs on a hand-written
            # state, at the entry the measured runs actually use.
            _reason = vt.block_review_missing(
                daw_state.root_of(args.state),
                old_state.get("block"), block_val) or _added(vt, args, old_state, graph, block_val)
            if _reason:
                print("daw-transition: " + _reason, file=sys.stderr)
                sys.exit(2)
        updated["block"] = block_val
        try:
            vt.validate(old_state, updated, graph, state_path=args.state)
        except vt.Block as exc:
            print("daw-transition: %s" % exc, file=sys.stderr)
            sys.exit(2)
        _emit(args, updated, seen=old_text, vt=vt, graph=graph, old_state=old_state)
        return

    if not args.to or not args.action:
        print("daw-transition: --to and --action are required (or use --claim / --block for an "
              "in-phase update).", file=sys.stderr)
        sys.exit(2)

    if args.to == "IDLE" and args.gate:
        # Silently dropping it is how the sanctioned helper came to be unable to
        # close a ticket in any tier: the flag was accepted, ignored, and the
        # refusal that followed blamed the tier.
        print("daw-transition: --gate is not read on --to IDLE — reaching IDLE clears the "
              "gates, so a gate claimed there would be erased by the same write. Claim it "
              "first, in the phase that owns it: --claim %s" % " --claim ".join(args.gate),
              file=sys.stderr)
        sys.exit(2)
    # Leaving IDLE with a pause behind it is the one edge whose ticket cannot be
    # inferred: it is either resuming the paused ticket or opening a new one —
    # a sub-ticket of a split is the ordinary case — and the two want opposite
    # stamps. The helper used to guess, and inherited the paused ticket onto an
    # edge that was about a different one; two writes later post mode found a run
    # naming two tickets and condemned the state, which is how a split lost a
    # pipeline to a flag nobody knew was needed. A guess that lands in the audit
    # trail is worse than a question: the record has to say which ticket the work
    # was for, and only the caller knows.
    #
    # A `resume:` is exempt, and is the reason this is not a blanket rule: that
    # word says which ticket is meant — the paused one — so there is nothing to
    # guess and the entry inherits it correctly. Every other action leaving IDLE
    # is about a ticket only the caller can name.
    _verb = (args.action or "").strip().lower().split(":", 1)[0].strip()
    if (args.to != "IDLE" and old_state.get("phase", "IDLE") == "IDLE"
            and args.ticket is None and _verb not in ("resume", "resumed")):
        paused = _resumed_from(old_state, "ticket")
        if paused:
            print("daw-transition: this edge needs --ticket. The history has a paused %s, so "
                  "leaving IDLE is either resuming it or opening a different ticket (a "
                  "sub-ticket of a split, say) — and the helper cannot tell, while the entry it "
                  "writes claims one of them forever. Pass --ticket %s to resume it, or "
                  "--ticket <ID> for the new one."
                  % (paused, paused), file=sys.stderr)
            sys.exit(2)

    # Leaving CLASSIFY opens the ticket's branch and folder (#102): it needs the
    # ID and the branch's short name, and the history CLASSIFY kept moves into
    # the ticket's file stamped with the ticket it belongs to.
    if (_kind == "classify" and old_state.get("phase") == "CLASSIFY"
            and args.to not in ("IDLE", "CLASSIFY")):
        _tid = args.ticket or old_state.get("ticket")
        if not daw_state.ticket_id_ok(_tid):
            print("daw-transition: leaving CLASSIFY opens the ticket's branch and its folder "
                  "daw/tickets/<ID>/, so it needs --ticket <ID> (letters, digits, dots, dashes, "
                  "underscores).", file=sys.stderr)
            sys.exit(2)
        if not daw_state.short_name_ok(args.branch_name):
            print("daw-transition: leaving CLASSIFY creates the branch <prefix>/%s-<short-name>, "
                  "so it needs --branch-name <short-name>: 2 to 4 kebab-case words, e.g. "
                  "--branch-name product-catalog." % _tid, file=sys.stderr)
            sys.exit(2)
        # The ID is a ticket born in the registry (#106): `daw new` wrote its
        # record on `daw/tickets`. Fetched here, once, so the hook's offline
        # check reads what the remote holds; a remote that cannot be read stops
        # the edge, because what was fetched last may be old.
        if args.to != "FREE" and (args.tier or old_state.get("tier")) != "FREE":
            _root = daw_state.root_of(args.state)
            import daw_tickets
            _fetched = None
            try:
                _remote, _ref = daw_tickets.registry(_root)
                # With no `origin` there is nothing newer to read than what is here.
                if _remote != daw_lease.REMOTE or daw_lease.has_origin(_root):
                    daw_tickets.fetch(_root, _remote, _ref)
            except daw_tickets.NoClone as _why:
                _fetched = str(_why)
            except daw_tickets.Failed as _why:
                print("daw-transition: whether %s has a ticket record is not known, so it does not "
                      "leave CLASSIFY and nothing was written: %s" % (_tid, _why), file=sys.stderr)
                sys.exit(2)
            _from_its_parent(_root, _tid, args, old_state, vt)
            _probe = dict(old_state, history=list(old_state.get("history") or []))
            _leaving = dict(_probe, ticket=_tid, tier=args.tier or old_state.get("tier"),
                            autonomy=args.autonomy or old_state.get("autonomy"),
                            history=_probe["history"] + [{"from": "CLASSIFY", "to": args.to}])
            _reason = vt._check_ticket_registered(_root, _probe, _leaving)
            if _reason:
                print("daw-transition: %s%s" % (
                    _reason, (" The registry could not be fetched: %s." % _fetched)
                    if _fetched else ""), file=sys.stderr)
                sys.exit(2)
        old_state = json.loads(json.dumps(old_state))
        for _e in old_state.get("history") or []:
            if isinstance(_e, dict) and not _e.get("ticket"):
                _e["ticket"] = _tid

    # The edge decides what it gives up, and the graph is where that is written.
    _edges = vt._effective_edges(graph, args.tier or old_state.get("tier"))
    _cfg = _edges.get("%s->%s" % (old_state.get("phase", "IDLE"), args.to)) or {}
    _clears = _cfg.get("clears", []) if isinstance(_cfg, dict) else []
    new_state = build_next_state(old_state, args.to, args.action, args.gate, args.tier,
                                 args.clear_gates, autonomy=args.autonomy, edge_clears=_clears,
                                 ticket=args.ticket, title=args.title,
                                 tracker=args.tracker, in_folder=_kind != "legacy",
                                 files=args.files, owe=args.owe)
    # Only now is the version known on the two edges that bring one: the next
    # state has the type's, or its pause's. On any other it is the same graph.
    graph = _graph_or_exit(vt, vt.graph_of_edge, args.graph, old_state, new_state)
    _edges = vt._effective_edges(graph, args.tier or old_state.get("tier"))
    _cfg = _edges.get("%s->%s" % (old_state.get("phase", "IDLE"), args.to)) or {}

    _appended = (new_state.get("history") or [])[len(old_state.get("history") or []):]
    # A parked ticket waits (#109): said first, before any gate asks for its
    # evidence, because no evidence moves it. `validate()` below refuses the
    # same edge with the same words; this only says it before the rest.
    try:
        vt._check_not_parked(old_state, new_state,
                             _appended, graph)
    except vt.Block as exc:
        print("daw-transition: %s" % exc, file=sys.stderr)
        sys.exit(2)

    # So does one that waits on another ticket (#154), whatever the phase. A
    # legacy ticket was born in no registry, so nothing blocks it.
    if (args.write and _kind != "legacy"
            and vt.forward_edges(old_state, new_state, _appended, graph)
            and not _check_blockers(daw_state.root_of(args.state),
                                    new_state.get("ticket") or old_state.get("ticket"))):
        sys.exit(2)

    # A ticket split by part (#156) has no work but its parts': asked after the
    # blockers, whose answer fetched the registry this reads.
    _reason = vt.split_parent_held(daw_state.root_of(args.state), old_state, new_state, args.state)
    if _reason:
        print("daw-transition: " + _reason, file=sys.stderr)
        sys.exit(2)

    # A resume takes back what the ticket held when it was paused: the header
    # its branch committed last in the phase it was paused in (C6).
    if args.resume is not None:
        try:
            _held = _pre_pause_header(daw_state.root_of(args.state), args.resume)
        except ask.CouldNotAsk as why:
            print("daw-transition: what %s held when it was paused is not known, so nothing was "
                  "written: %s." % (args.resume, why), file=sys.stderr)
            sys.exit(2)
        for _key in ("gates", "block", "autonomy", "title", "tracker", "discovery"):
            if _key in _held:
                new_state[_key] = _held[_key]

    # The config this ticket will use, read once, when it leaves CLASSIFY
    # (#100): the workspace's file from the forge or a sibling clone, recorded
    # in `.daw-sessions/` and named by the state's `config`. Only this helper
    # reads the network; the hook verifies the record. Fail closed: a workspace
    # that cannot be read, or files that do not resolve, refuse the edge and
    # write no record.
    _cfg_root = daw_state.root_of(args.state)
    _cfg_ticket = new_state.get("ticket") or old_state.get("ticket")
    if (old_state.get("phase") == "CLASSIFY" and daw_state.ticket_id_ok(_cfg_ticket)
            and not os.path.exists(daw_state.ticket_dir(_cfg_root, _cfg_ticket))):
        # The record is the folder's first file (#103), written before the
        # edge is judged: an edge refused after it leaves no folder behind.
        atexit.register(_drop_unborn_folder, _cfg_root, _cfg_ticket)
    _rec = config_for_edge(_cfg_root, old_state, new_state)
    if _rec is not None:
        new_state["config"] = _rec

    # A gate that rests on evidence is asked for it here too — the same function
    # the hook calls, never a second copy. This helper used to hold the only
    # implementation, which is how the hook came to allow what the helper
    # refused; two implementations of one rule drift, and the one that drifts is
    # always the one nobody is watching.
    #
    # Asking here as well is not redundancy: the model that runs this gets the
    # reason before it composes a write, instead of a refusal afterwards.
    #
    # Asked for what this EDGE requires, not only for what this run happens to
    # name on the command line. The closing edge is the one write in a ticket
    # that claims nothing — CLOSEOUT→IDLE spends `commit` and `pr` and wipes the
    # gates in the same write — so a helper that only asked about `--gate` asked
    # about nothing exactly where the evidence matters most, and a ticket closed
    # over uncommitted work with exit 0. The hook's `decide_pre` learned this
    # first; the helper the method actually tells the model to run had not.
    #
    # Of the gates the edge has, the ticket's own (#260): the ones it does not
    # owe are written in the entry, in `passed`, by the function the hook asks
    # again. It names the ticket's files, so it waits for the config above.
    _root, _entry = daw_state.root_of(args.state), _appended[-1]
    try:
        if args.write:
            vt.record_edge(args.state, old_state, new_state, graph, _appended)
        _passed = vt.passed_on(_root, new_state, graph, _entry)
        if _passed:
            _entry["passed"] = _passed
        reason = vt.passed_refusal(_root, new_state, graph, _appended)
    except vt.Block as exc:
        reason = str(exc)
    if reason:
        print("daw-transition: " + reason, file=sys.stderr)
        sys.exit(2)
    _asked = [g for g in _cfg.get("gates") or [] if g not in vt._passing(_entry)]
    _owed = sorted(set(list(args.gate or []) + _asked))
    reason = vt.gate_evidence_missing(
        daw_state.root_of(args.state),
        {**new_state, "ticket": new_state.get("ticket") or old_state.get("ticket")},
        _owed)
    if reason:
        print("daw-transition: " + reason, file=sys.stderr)
        sys.exit(2)

    if args.write:
        # The go-back gate, at the sanctioned entry too: the hook judges Write
        # and Edit, and every measured run takes its edges through THIS command
        # — a gate only the unused path enforces is decoration. The context
        # check and the decisions record ride the same reasoning: they are
        # edge gates, and the edges land here.
        _root = daw_state.root_of(args.state)
        _reason = vt.goback_gate(_root, old_state, new_state, graph)
        if _reason:
            print("daw-transition: " + _reason, file=sys.stderr)
            sys.exit(2)
        _reason = (vt.context_check_missing(_root, old_state, new_state)
                   or vt.impact_receipt_missing(_root, old_state, new_state)
                   or vt.decisions_record_missing(_root, old_state, new_state)
                   or vt.family_split_pause_missing(_root, old_state, new_state))
        # #152: the impact scan on PLAN -> CODE, the facts out of CODE and VERIFY.
        _reason = _reason or vt.impact_scan_receipt_missing(_root, old_state, new_state)
        _reason = _reason or vt.facts_recheck_missing(_root, old_state, new_state)
        _reason = _reason or vt.config_record_missing(_root, old_state, new_state)
        _reason = _reason or vt.specs_missing(_root, old_state, new_state, args.state)
        # #156: over a limit, a ticket leaves DEFINE split or kept whole by a person.
        _reason = _reason or vt.scope_undecided(_root, old_state, new_state)
        if _reason:
            print("daw-transition: " + _reason, file=sys.stderr)
            sys.exit(2)

    try:
        vt.validate(old_state, new_state, graph, state_path=args.state)
    except vt.Block as exc:
        # validate()'s message is the truth (single source of truth — we do not
        # duplicate the graph's logic), but we add an actionable hint from the
        # context the helper ALREADY knows (phase on disk, --to, --tier). The
        # cryptic "is not in the graph" alone does not tell the model what to do.
        disk_phase = old_state.get("phase", "IDLE")
        history = old_state.get("history") or []
        action_kind = (args.action or "").strip().lower().split(":", 1)[0].strip()
        if disk_phase == "IDLE" and args.to != "CLASSIFY":
            # "The only transition out of IDLE is CLASSIFY" is false, and the
            # suite's own happy path is the counterexample: a paused ticket
            # re-enters the phase it was paused in, and `--to DEFINE --action
            # "resume: …"` exits 0 over the very state this hint was printed
            # for. A reader who believed it would abandon a ticket that was one
            # flag away from continuing — which is the advice the pause exists
            # to make unnecessary.
            paused_at = vt._paused_at(history, len(history), old_state.get("ticket"))
            if paused_at == args.to and action_kind != "resume":
                hint = (
                    "This ticket was paused in %s, so the edge you want exists — as a resume, "
                    "and only the action says so: --action \"resume: <why now>\"." % paused_at
                )
            elif paused_at:
                hint = (
                    "Out of IDLE there are two edges, and %s is neither: --to CLASSIFY starts a "
                    "ticket, and the paused ticket in this history goes back to where it stopped "
                    "(--to %s --action \"resume: <why now>\")." % (args.to, paused_at)
                )
            else:
                hint = (
                    "From IDLE the only transition is --to CLASSIFY: a resume is proven by the "
                    "pause it picks up, and nothing in this history is paused. Run CLASSIFY "
                    "first, then --to <phase> (one run per edge)."
                )
        elif args.to == "IDLE":
            # Closing the ticket wipes the gates, so `new_state["tier"]` is
            # ALWAYS None here and the tier hint below fired on every refused
            # closeout — sending the reader to a flag this edge ignores. What is
            # actually missing is a gate, and it is claimed before the edge, not
            # on it.
            #
            # But "run --claim commit --claim pr first" was pasted onto EVERY
            # refused edge to IDLE, including the ones where no such edge
            # exists. From CODE both claims succeed, exit 0, and the retry
            # prints this same refusal word for word: a fixed point, and the
            # only conclusion left to the reader is that the tool is broken. The
            # gates are the answer where the graph asks for them, and the graph
            # is where that is written.
            owed = _asked
            if action_kind in ("pause", "abandon"):
                # A pause and an abandon reach IDLE without an edge, and every
                # way they are refused — `no_walkaway`, a pause with nothing
                # committed — is refused by a message that already names its own
                # way out.
                hint = ""
            elif owed:
                hint = (
                    "Gates are earned in the phase that owns them, not on the edge out of it: "
                    "`--gate` is not read on --to IDLE, because reaching IDLE clears the gates. "
                    "Run `--claim %s` first (one run, no phase change), then take this edge."
                    % " --claim ".join(owed)
                )
            else:
                froms = sorted({p.split("->", 1)[0] for p in _edges if p.endswith("->IDLE")})
                closes = ", ".join(froms) if froms else "no phase in this tier"
                # The tier comes from the flag or from disk, never from
                # `new_state`: reaching IDLE clears it, so the state being built
                # here has none by construction.
                tier = args.tier or old_state.get("tier")
                hint = (
                    "There is no %s→IDLE edge%s — the closeout is taken from %s. Claiming gates "
                    "here changes nothing: it is the edge that is missing, not the evidence."
                    % (disk_phase, " in tier %s" % tier if tier else "", closes)
                )
        elif new_state.get("tier") is None and args.tier is None:
            hint = (
                "The type is missing: pass --type <" + "|".join(
                    t for t in _tiers() if t not in vt.RETIRED_TIERS) + "> (it is set on the "
                "edge out of CLASSIFY)."
            )
        elif "is no longer a tier" in str(exc):
            hint = ""                        # it names the type: no edge is missing
        elif str(exc).startswith("gate "):
            # The validator's own message already names the gate, the validator
            # that earns it and the command that claims it. Appending "check the
            # graph" here sent the reader to a file with nothing wrong in it —
            # the graph is right, the evidence is missing.
            hint = ""
        else:
            hint = (
                "Transitions are one per edge; check the graph in "
                ".daw/rules/transition-graph.json."
            )
        # A space between two sentences and no full stop read as one sentence
        # that ran on: "…is not true Transitions are one per edge".
        joined = f"{exc} {hint}".strip() if hint else str(exc)
        print(f"daw-transition: illegal transition, nothing emitted: {joined}", file=sys.stderr)
        sys.exit(2)

    if (old_state.get("phase") == "CLASSIFY" and new_state.get("tier") in ("DOC", "TASK")
            and not args.files):
        print("daw-transition: no --file names what this %s changes, so it will owe every step "
              "unless a Spec names the files later." % new_state["tier"], file=sys.stderr)
    _emit(args, new_state, seen=old_text, vt=vt, graph=graph, old_state=old_state)


if __name__ == "__main__":
    # Fail closed, and with a sentence rather than a stack. The module's own
    # contract says "exits 2 with the reason on stderr", and anything main() did
    # not anticipate — a graph whose `common` is a string, a state whose `gates`
    # is a list — came out as a traceback and exit 1. Exit 1 is what a shell
    # reads as an ordinary error and a caller may well continue past; 2 is the
    # verdict this tool speaks in.
    try:
        main()
    except SystemExit as end:
        if end.code == 2:                # refused, so nothing of it stays
            _undo_resume_checkout()
        raise
    except ask.CouldNotAsk as why:
        print("daw-transition: nothing was written: %s." % why, file=sys.stderr)
        _undo_resume_checkout()
        sys.exit(2)
    except Exception as exc:                      # noqa: BLE001 — the point is breadth
        print("daw-transition: could not reach a verdict (%s: %s). Nothing was emitted and "
              "nothing was written." % (type(exc).__name__, exc), file=sys.stderr)
        sys.exit(2)
