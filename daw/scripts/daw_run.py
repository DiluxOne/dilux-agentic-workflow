#!/usr/bin/env python3
"""`daw run <ID>` (#112): take a ticket, run its phases headless, release it.

    python3 .daw/scripts/daw.py run <ID> [--tool <adapter>] [--until <PHASE>] [--repo .]

The runner holds no rule of its own about the ticket: it calls the ones that
exist and adds the loop between them.

1. **The tool** is `--tool`, else `run.tool` (organization, repository or
   user), and must be one of the organization's `run.tools`. A tool whose
   hooks do not load headless (`headless.refuse_reason`), or full access
   without isolation (`daw_worker.full_access_allowed`), is refused before
   anything is taken.
   So is a ticket that waits on another (`daw_blockers`, #154): only `clear`
   starts, and an `unknown` is asked again by the next `daw run`.
2. **The reservation.** The run is a session of its own, `run-<host>-<pid>-…`,
   and takes the ticket with `daw_lease.take`. A ticket another live session
   owns is refused with the sentence that names its owner, and no tool starts.
   A ticket nobody classified (no state, IDLE or CLASSIFY) is refused: autonomy
   is chosen there, by a person, never by a run.
3. **Each phase** gets a fixed prompt built here: the ticket, the phase, the
   rule file to follow and how to ask for an approval. Nothing in it comes
   from the model or from the ticket's text. `headless.run` starts the tool
   with its output captured, and asks every `poll` seconds whether to stop.
   The session starts on the model of its phase's role (`daw_models.for_run`,
   #115), or on the tool's own when none is chosen. In CODE, with
   `parallel.blocks` above 1, the spec's blocks run first, several at once
   (`daw_blocks`, #118), and the session only closes the phase. DEFINE's prompt
   says to split a ticket too big for one with no question (#156); the run ends
   then, because its work is its parts'.
4. **Each run** is journaled by `daw_park.record_run` (an `attempt` with its
   outcome, duration and model), which parks `no-progress`, `stopped`,
   `error` or `time-limit`. Under `step-by-step`, an arrow taken parks `approval` before
   the next phase; under `autopilot`, only the gates that need a seal (the
   go-back, the merge) stop it, as in a session.
5. **Stops**: a park, a limit, `timed_out`, `failed`, a lost reservation or
   `.daw-stop` at the repository root (checked between runs and at every
   poll) end the run, the reason left in `parked`.
6. **Credentials**: the tool's output is written to
   `.daw-work/runs/<ID>-<n>.log` through `daw_worker.redact`, and the files
   the run changed are passed through `redact_bytes`. When anything was
   replaced, the ticket is parked `error`, naming where and never the value.
7. **The end**, whatever it is: the reservation is released. A reservation
   another session took over is never released here: only this run's own
   heartbeat stops.

Standard library only, like every script the hooks run.
"""
import os
import secrets
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_blockers  # noqa: E402
import daw_lease  # noqa: E402
import daw_models  # noqa: E402
import daw_park  # noqa: E402
import daw_receipt  # noqa: E402
import daw_split  # noqa: E402  (when a ticket is too big for one, #156)
import daw_state  # noqa: E402
import daw_tickets  # noqa: E402
import daw_verify  # noqa: E402  (it loads the hooks' judge once)
import daw_whole  # noqa: E402  (what a split ticket waits on once its parts are over, #157)
import daw_worker  # noqa: E402
import headless  # noqa: E402

STOP_FILE = ".daw-stop"
PHASES = ("DEFINE", "PLAN", "CODE", "VERIFY", "CLOSEOUT", "IDLE")
NOT_CLASSIFIED = ("IDLE", "CLASSIFY")
TOOL_KEY, TOOLS_KEY = "run.tool", "run.tools"
TOOL_DEFAULT = "claude"
POLL_SECONDS = 2
OWNER_EVERY_SECONDS = 30
RUN_BY = "DAW_RUN_BY"
CLASSIFY_FIRST = ("classify it with a person first: autonomy is chosen there, and a run never "
                  "chooses it")
PROMPT = (
    "You are running ticket {ticket} of DAW, headless, in its phase {phase}.\n"
    "Follow {rules}, and the method's other rules it names, for this phase only.\n"
    "Work on {ticket} and nothing else; when the phase's work is done, take its arrow with "
    "the transition helper and stop.\n"
    "When a step needs a person's approval (the next arrow, a commit, a merge), ask for it "
    "with `daw park {ticket} --approval arrow|commit|merge` and stop: nobody answers you here.\n"
)
# Added to CODE's prompt once its blocks ran on their own (`daw_blocks`, #118).
BLOCKS_DONE = (
    "The blocks of the spec are implemented, reviewed and integrated on this branch already, one "
    "commit each. Implement none of them: do the phase's closeout. Each block's report is in "
    ".daw-work/blocks/{ticket}/block-<N>-report.md: record from them the assumptions the rules "
    "ask for.\n")
# Added to DEFINE's prompt when the size of the ticket is asked (#156): nobody reads
# the box that would show its split, and the gate on DEFINE to PLAN holds it anyway.
SPLIT_ALONE = (
    "When the change is over `split.criteria` or `split.modules` (W-PRD-06 of its validation names "
    "the limit), split the ticket with no question: write the plan, {plan}, whose `why` says the "
    "limit passed and how the parts were cut, run `daw split {ticket} --from {plan}`, take the pause "
    "its last line prints, adding `--session {session}`, and stop. Neither the split nor its pause "
    "waits for an approval, whatever the ticket's autonomy. Commit the change only when that needs "
    "none: its copy is on the registry branch. `--keep` is a person's, and a run is refused it.\n")
PLAN_FILE = ".daw-work/plan.json"


class Refused(Exception):
    """A run that does not start, or stops, with the reason."""


class NotParked(Exception):
    """A park the run needed (an approval, a credential found) did not land:
    the run ends with the reason, and never as if the ticket were parked."""


# ── Settings ─────────────────────────────────────────────────────────────────

def _setting(root, key):
    """`run.<key>` as the settings resolve it for `root`, or the schema's default."""
    import daw_config
    data = daw_config.load(root)
    if data is None:
        return daw_config._defaults(daw_config.load_schema(), "", {}).get(key)
    value = data
    for part in key.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def resolve_tool(root, tool=None):
    """`(tool, None)`, the adapter this run starts, or `(None, sentence)`."""
    try:
        allowed = _setting(root, TOOLS_KEY)
        chosen = tool or _setting(root, TOOL_KEY) or TOOL_DEFAULT
    except Exception as why:                                  # noqa: BLE001
        return None, "the settings cannot be read, so the run's tool cannot be: %s" % why
    if not isinstance(allowed, list) or chosen not in allowed:
        return None, ("`%s` is not one of the tools the organization allows (`%s`: %s)"
                      % (chosen, TOOLS_KEY, ", ".join(map(str, allowed or [])) or "none"))
    return chosen, None


# ── The prompt ───────────────────────────────────────────────────────────────

def method_path(wt, *parts):
    """A file of the method, relative to the checkout when the method is in it
    (`.daw/…`), else where the method is."""
    path = os.path.join(os.path.dirname(_HERE), *parts)
    rel = os.path.relpath(path, wt)
    return path if rel.startswith("..") else rel.replace(os.sep, "/")


def rules_path(wt, phase):
    """The rule file of `phase` (`method_path`)."""
    return method_path(wt, "rules", "%s.instructions.md" % phase.lower())


def build_prompt(wt, ticket, phase):
    """The run's prompt: fixed text, the ticket's ID, the phase, its rule file."""
    if not daw_state.ticket_id_ok(ticket) or phase not in PHASES:
        raise Refused("a run's prompt names a ticket and a phase, and got %r, %r"
                      % (ticket, phase))
    return PROMPT.format(ticket=ticket, phase=phase, rules=rules_path(wt, phase))


def split_note(ticket, phase, state, session):
    """What DEFINE's prompt says of splitting `ticket` alone; empty in another
    phase, and for a ticket whose size is not asked (`daw_split.sized`)."""
    if phase != "DEFINE" or not daw_split.sized(ticket, state):
        return ""
    return SPLIT_ALONE.format(ticket=ticket, plan=PLAN_FILE, session=session)


# ── The ticket as this checkout has it ───────────────────────────────────────

def _state(wt, ticket):
    try:
        st = daw_state.load(daw_state.ticket_path(wt, ticket))
    except Exception:                                         # noqa: BLE001
        return None
    return st if isinstance(st, dict) else None


def _phase(wt, ticket):
    st = _state(wt, ticket)
    return st.get("phase") if st else None


def ended(wt, ticket):
    """How a run that finds its ticket in IDLE says it ended: split by part, its
    work is its parts' and goes on, or waits for the check of them together
    (`daw_whole.unchecked`); any other is closed."""
    try:
        rec = daw_tickets.load(wt, ticket)
    except (daw_tickets.Failed, daw_tickets.Invalid) as why:
        return ("%s is in IDLE; the run ends. Whether it is split by part is not known: %s"
                % (ticket, why))
    if not daw_tickets.by_part(rec):
        return "%s is closed; the run ends." % ticket
    said = daw_whole.unchecked(rec)
    if said:
        return "%s The run ends." % said
    return ("%s is split by part (%s), and its work is theirs; the run ends. "
            "`python3 .daw/scripts/family_next.py %s` says which part is next."
            % (ticket, ", ".join(p["part"] for p in rec["parts"]), ticket))


def stop_file(root, wt):
    """`.daw-stop` at the repository root, or at the ticket's checkout."""
    return any(os.path.exists(os.path.join(base, STOP_FILE)) for base in {root, wt})


def new_session():
    host = daw_lease.safe_session(daw_lease.here())[:40]
    return daw_lease.safe_session("run-%s-%d-%s" % (host, os.getpid(), secrets.token_hex(4)))


def approver(env):
    """Who approves this run's steps: the person who started it."""
    return env.get(RUN_BY) or "owner"


# ── Credentials ──────────────────────────────────────────────────────────────

def scrub_changes(wt, env):
    """Every file the run changed (tracked and changed, or new and not
    ignored), rewritten with its credentials replaced. `[(path, variables)]`
    of the files it rewrote. Raises `Refused` when git cannot say which those
    are: a credential in one of them could then be anywhere."""
    try:
        listed = [ask.git(wt, *args, "-z").out for args in (
            ("diff", "--name-only", "HEAD"), ("ls-files", "--others", "--exclude-standard"))]
    except ask.CouldNotAsk as why:
        raise Refused("which files the run changed is not known, so whether it left a credential "
                      "in one is not either, and nothing of it is committed: %s" % why)
    names = {name for out in listed for name in out.split("\0") if name}
    found = []
    for name in sorted(names):
        path = os.path.join(wt, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            clean, replaced = daw_worker.redact_bytes(data, env)
            if replaced:
                with open(path, "wb") as fh:
                    fh.write(clean)
                found.append((name, _variables(clean.decode("utf-8", "replace"))))
        except OSError:
            continue
    return found


def _variables(text):
    """The credential variables named in a redacted text."""
    return sorted({var for var, _ in daw_worker.CREDENTIALS
                   if daw_worker.REDACTED % var in (text or "")})


def write_log(wt, ticket, n, output, env):
    """The run's output, redacted, in `.daw-work/runs/<ID>-<n>.log` (`n` is a
    number, or a block's attempt and role, #118). The
    streams that held a credential, with the variables named."""
    leaked = []
    parts = []
    for stream in ("stdout", "stderr"):
        text, replaced = daw_worker.redact((output or {}).get(stream) or "", env)
        if replaced:
            leaked.append((stream, _variables(text)))
        parts.append("── %s ──\n%s" % (stream, text))
    path = os.path.join(wt, ".daw-work", "runs", "%s-%s.log" % (ticket, n))
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(parts) + "\n")
    except OSError:
        pass
    return leaked


# ── The run ──────────────────────────────────────────────────────────────────

def _park(wt, ticket, reason, detail, env, **kw):
    """Park, with the detail redacted; None, or why it could not."""
    if daw_park.parked_of(wt, ticket):
        return None
    try:
        daw_park.park(wt, ticket, reason, daw_worker.redact(detail, env)[0], **kw)
    except daw_park.Refused as why:
        return str(why)
    return None


def _must_park(wt, ticket, reason, detail, env, **kw):
    """Park, or raise NotParked: a park the next run relies on is never
    reported as made when it did not land."""
    why = _park(wt, ticket, reason, detail, env, **kw)
    if why is not None:
        raise NotParked("%s is NOT parked (%s): %s; the next `daw run` would not stop for it, "
                        "so park it by hand before running it again"
                        % (ticket, reason, daw_worker.redact(why, env)[0]))


def check_tool(root, tool, env):
    """The adapter the run starts (`resolve_tool`); raises Refused for one whose
    hooks do not load headless, or for full access without isolation."""
    chosen, why = resolve_tool(root, tool)
    why = why or headless.refuse_reason(chosen, headless.load_profile(chosen))
    why = why or headless._full_access(root, env)[1]
    if why:
        raise Refused(why)
    return chosen


def run(root, ticket, tool=None, until=None, env=None, poll=POLL_SECONDS,
        owner_every=OWNER_EVERY_SECONDS, say=None):
    """`daw run`: returns the sentence that says how it ended; raises Refused
    when it does not start."""
    say = say or (lambda line: print(line, file=sys.stderr))
    env = dict(os.environ if env is None else env)
    if not daw_state.ticket_id_ok(ticket):
        raise Refused("%r is not a ticket ID" % (ticket,))
    if until is not None and until not in PHASES:
        raise Refused("--until takes a phase (%s), not %r" % (", ".join(PHASES), until))
    chosen = check_tool(root, tool, env)
    try:
        branch = daw_lease.ticket_branch(root, ticket) if daw_lease.has_origin(root) else None
    except ask.CouldNotAsk as why:
        raise Refused("whether %s has a branch is not known: %s" % (ticket, why))
    if branch is None:
        raise Refused("%s has no branch here or on origin: %s" % (ticket, CLASSIFY_FIRST))
    waits = daw_blockers.blocked(root, ticket, env)
    if waits["state"] != daw_blockers.CLEAR:
        raise Refused("whether %s may start is `%s`, and a run starts only when it is `clear`. %s"
                      % (ticket, waits["state"], " ".join(daw_blockers.lines(waits))))
    parent = daw_verify._vt().split_parent_reason(root, ticket)
    if parent:
        raise Refused(parent)
    session = new_session()
    daw_lease.record_live(root, session, os.getpid())
    try:
        daw_lease.take(root, ticket, session)
    except daw_lease.Refused as why:
        _forget(root, session)
        raise Refused(str(why))
    except BaseException:
        _forget(root, session)
        raise
    wt = root
    lost = {}
    try:
        wt, _, _ = daw_lease._locate(root, ticket)
        phase = _phase(wt, ticket)
        if phase is None or phase in NOT_CLASSIFIED:
            raise Refused("%s is in %s: %s" % (ticket, phase or "no phase", CLASSIFY_FIRST))
        env.setdefault(RUN_BY, daw_receipt.author(root))
        return _loop(root, wt, ticket, chosen, until, session, env, poll, owner_every, lost,
                     say)
    finally:
        _end(root, wt, ticket, session, lost, say)


def _forget(root, session):
    try:
        os.unlink(daw_lease.live_path(root, session))
    except OSError:
        pass


def _end(root, wt, ticket, session, lost, say):
    """Release the reservation, unless another session holds it now."""
    try:
        if lost.get("owner"):
            daw_lease.stop_heartbeat(wt, ticket)
            say("daw run: %s is %s's now; this run stopped its own heartbeat and released "
                "nothing." % (ticket, daw_lease.describe_owner(lost["owner"])))
        else:
            try:
                daw_lease.release(root, ticket, session)
            except daw_lease.Refused as why:
                say("daw run: the reservation of %s was not released: %s" % (ticket, why))
    finally:
        _forget(root, session)


def _lost(wt, ticket, session):
    """The owner origin names when it is not this session, else None."""
    try:
        owner = daw_lease.owner_on_origin(wt, ticket)
    except ask.CouldNotAsk as why:        # not known is not a loss
        ask.notice("whether %s is still this run's is not known" % ticket, why)
        return None
    if owner is None or owner.get("session") != session:
        return owner or {"who": "nobody", "session": "none", "host": "-"}
    return None


def _loop(root, wt, ticket, tool, until, session, env, poll, owner_every, lost, say):
    n = len(daw_park._attempts(daw_park.records(wt, ticket), "run"))
    took_arrow = False
    stepwise = not daw_state.is_autopilot((_state(wt, ticket) or {}).get("autonomy"))
    while True:
        phase = _phase(wt, ticket)
        if phase is None:
            return "%s's state cannot be read here; the run ends." % ticket
        if until and phase == until:
            return "%s is in %s, where this run was told to stop." % (ticket, until)
        if phase == "IDLE":
            return ended(wt, ticket)
        if daw_park.parked_of(wt, ticket):
            return "%s." % daw_park.describe(ticket, daw_park.parked_of(wt, ticket))
        if stop_file(root, wt):
            _park(wt, ticket, "stopped", "%s was found before the run of %s; remove it to run "
                  "again" % (STOP_FILE, phase), env)
            return "%s stopped: %s is there." % (ticket, STOP_FILE)
        owner = _lost(wt, ticket, session)
        if owner:
            return _lose(wt, ticket, owner, lost, env)
        if took_arrow and stepwise:
            _must_park(wt, ticket, "approval", "approve the next arrow of %s, from %s "
                       "(step-by-step)" % (ticket, phase), env,
                       needs=daw_park.needs_for("approval", approver(env)))
            return "%s waits for the approval of its next arrow, from %s." % (ticket, phase)
        note = split_note(ticket, phase, _state(wt, ticket), session)
        if phase == "CODE":
            how, why = _blocks(root, wt, ticket, tool, session, env, poll, owner_every, lost, say)
            if how == "done":
                note = BLOCKS_DONE.format(ticket=ticket)
            elif how is not None:
                return why
        n += 1
        said = _one(root, wt, ticket, tool, phase, n, session, env, poll, owner_every, lost, note)
        if said:
            say("daw run: " + said)
        if lost.get("owner"):
            return "%s was taken by another session during the run." % ticket
        after = _phase(wt, ticket)
        if after == phase or daw_park.parked_of(wt, ticket):
            return "%s ended its run of %s%s." % (
                ticket, phase, (": " + daw_park.describe(ticket, daw_park.parked_of(wt, ticket)))
                if daw_park.parked_of(wt, ticket) else "")
        took_arrow = True


def _lose(wt, ticket, owner, lost, env):
    lost["owner"] = owner if owner.get("session") != "none" else None
    if lost["owner"] is None:
        _park(wt, ticket, "lost-reservation", "the run's reservation was released by "
              "another session", env)
    return "%s's reservation is lost: %s." % (ticket, daw_lease.describe_owner(owner))


def _blocks(root, wt, ticket, tool, session, env, poll, owner_every, lost, say):
    """The blocks of the spec, several at once (`daw_blocks`, #118), before
    CODE's own session: `(None, _)` when that session implements them, as with
    `parallel.blocks` at 1; `("done", _)` when they are all integrated; else
    how they ended, with the sentence that ends the run."""
    import daw_blocks
    watch = stopper(root, wt, ticket, session, "CODE's blocks", owner_every)
    try:
        how, why = daw_blocks.in_code(root, wt, ticket, tool, session, env, watch, poll,
                                      lambda line: say("daw run: " + line))
    except daw_blocks.Refused as exc:
        raise Refused("the blocks of %s do not start: %s" % (ticket, exc))
    if how is None and why.startswith("the spec was approved"):
        say("daw run: CODE implements the blocks of %s one by one: %s" % (ticket, why))
    if how == "lost":
        return how, _lose(wt, ticket, watch.seen["owner"], lost, env)
    if how == "approval":
        try:
            daw_park.park_approval(wt, ticket, "commit", env=env)
        except daw_park.Refused as exc:
            raise NotParked("%s is NOT parked for its commit's approval: %s" % (ticket, exc))
    return how, why


def stopper(root, wt, ticket, session, what, owner_every=OWNER_EVERY_SECONDS):
    """What a run asks while its tool works: why to stop, or None. Its `seen`
    keeps `why` (`stopped` or `lost`) and, when lost, the `owner`."""
    seen = {"at": time.monotonic(), "why": None}

    def should_stop():
        if stop_file(root, wt):
            seen["why"] = "stopped"
            return "DAW: %s was created during the run of %s" % (STOP_FILE, what)
        if time.monotonic() - seen["at"] >= owner_every:
            seen["at"] = time.monotonic()
            owner = _lost(wt, ticket, session)
            if owner:
                seen["why"] = "lost"
                seen["owner"] = owner
                return "DAW: another session took %s during the run" % ticket
        return None

    should_stop.seen = seen
    return should_stop


def _one(root, wt, ticket, tool, phase, n, session, env, poll, owner_every, lost, note=""):
    """One run of the tool on `phase`, journaled. A sentence to say, or None."""
    prompt = build_prompt(wt, ticket, phase) + note
    should_stop = stopper(root, wt, ticket, session, phase, owner_every)
    seen = should_stop.seen
    chosen = daw_models.for_run(wt, _state(wt, ticket), tool, phase)
    model = None if chosen["model"] == daw_models.INHERIT else chosen["model"]
    started = time.monotonic()
    got = headless.run(wt, tool, ticket, phase, prompt, model=model, env=env,
                       should_stop=should_stop, capture=True, poll=poll)
    seconds = time.monotonic() - started
    if got["outcome"] == "refused":
        raise Refused(got.get("reason") or "the tool was refused")
    leaked = write_log(wt, ticket, n, got.get("output"), env)
    files = scrub_changes(wt, env)
    if seen["why"] == "lost":
        lost["owner"] = seen["owner"] if seen["owner"].get("session") != "none" else None
        if lost["owner"]:
            return "%s was taken over during run %d; nothing of it is written." % (ticket, n)
    unparked = None
    if leaked or files:
        where = (["in %s" % stream for stream, _ in leaked]
                 + ["in the file %s" % name for name, _ in files])
        names = sorted({v for _, vs in leaked + files for v in vs}) or ["a worker credential"]
        detail = ("a credential (%s) was in the tool's output of run %d (%s), %s; it was "
                  "replaced before anything was written"
                  % (", ".join(names), n, phase, ", ".join(where)))
        if _park(wt, ticket, "error", detail, env) is not None:
            unparked = ("error", detail)
    if seen["why"] == "lost":
        _park(wt, ticket, "lost-reservation", "the run's reservation was released during run "
              "%d (%s)" % (n, phase), env)
    outcome = got["outcome"]
    record = daw_park.record_run(wt, ticket, outcome, seconds, phase,
                                 _phase(wt, ticket) or phase, chosen=chosen)
    if unparked:
        # The attempt is journaled; the park is tried once more, and when it
        # still does not land the run ends saying so, never as `complete`.
        _must_park(wt, ticket, unparked[0], unparked[1], env)
    if outcome in ("timed_out",) and not daw_park.parked_of(wt, ticket):
        _must_park(wt, ticket, "error", "run %d (%s) timed out: %s"
                   % (n, phase, got.get("reason") or ""), env)
    return "run %d of %s (%s) ended %s%s" % (
        n, ticket, phase, record["outcome"],
        (", parked: %s" % record["parked"]) if record.get("parked") else "")
