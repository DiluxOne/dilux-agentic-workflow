#!/usr/bin/env python3
"""DAW — where a checkout's state is, and the one reader of it (#102).

A ticket's state lives on its branch, in `daw/tickets/<ID>/state.json`, written
and committed by `transition.py`. Before the ticket has an ID or a branch, the
CLASSIFY phase keeps it in `.daw-sessions/classify.json`, local and ignored. A
checkout with neither is IDLE: there is no state file at all.

Tickets opened before this change keep their state in the legacy file at the
repository root until they close, judged by the rules they started under. This
module is the one place outside the legacy handling that names that file, so
every hook, script and adapter asks `resolve(root)` instead of joining a path.

Standard library only, like every script the hooks run.
"""
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git, #236)
import daw_branch  # noqa: E402  (the one answer to "does this branch name this ticket")

# The legacy state file: open tickets started before #102 keep it (docs/LEGACY-STATE.md).
LEGACY_STATE = ".daw-state.json"
TICKETS = "daw/tickets"
STATE_FILE = "state.json"
CLASSIFY_FILE = os.path.join(".daw-sessions", "classify.json")
JOURNAL = ".daw-journal.jsonl"
SCHEMA = os.path.join(os.path.dirname(_HERE), "state.schema.json")
IDLE = "IDLE"

# The branch prefix of each tier, as `daw/rules/branches.instructions.md` tables it.
PREFIX = {"FEATURE": "feat", "FIX": "fix", "QUICK-FIX": "fix", "DISCOVERY": "discovery",
          "FREE": "free", "FEAT": "feat", "BUG": "fix", "DOC": "docs", "TASK": "chore"}

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHORT = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+){1,3}$")


class Corrupt(ValueError):
    """A state file that cannot be read, or that breaks the schema."""


def ticket_id_ok(ticket):
    """Can this ID name a folder and a branch segment? (no `/`, no `..`)."""
    return isinstance(ticket, str) and bool(_ID.match(ticket)) and ".." not in ticket


def short_name_ok(short):
    """The branch's short name: 2 to 4 kebab-case words (`branches.instructions.md`)."""
    return isinstance(short, str) and bool(_SHORT.match(short))


def branch_name(tier, ticket, short):
    return "%s/%s-%s" % (PREFIX.get(tier or "", "feat"), ticket, short)


def legacy_path(root):
    return os.path.join(root, LEGACY_STATE)


def classify_path(root):
    return os.path.join(root, CLASSIFY_FILE)


def ticket_dir(root, ticket):
    return os.path.join(root, *TICKETS.split("/"), ticket)


def ticket_path(root, ticket):
    return os.path.join(ticket_dir(root, ticket), STATE_FILE)


def journal_path(root):
    """The worktree's own journal, at its root: the records that have no
    ticket yet, a legacy ticket's, and one local mirror line per transition
    of a ticket (#103), which is what tells this machine a folder was erased."""
    return os.path.join(root, JOURNAL)


# ── Where a ticket's proof lives (#103) ──────────────────────────────────────
#
# A ticket's receipts, journal, evidence, recorded config and history live in
# its folder and ride along in DAW's commits, so a clone of the branch judges
# its gates on the same files. Everything else (legacy, CLASSIFY, IDLE) keeps
# today's places: `.daw-sessions/`, `.daw-journal.jsonl` and `.daw-work/`.
SESSIONS = ".daw-sessions"
WORK = ".daw-work"
RECEIPTS = "receipts"
TICKET_JOURNAL = "journal.jsonl"
EVIDENCE = "evidence"
HISTORY = "history.md"
CONFIG = "config.json"
# What only DAW's scripts write in a ticket's folder (the pre hook names it).
DAW_ONLY = (RECEIPTS + "/", TICKET_JOURNAL, HISTORY)


_DAW_ONLY = re.compile(r"(?:^|[\s'\"=/>])(?:\./)?(daw/tickets/[^/\s'\"]+/"
                       r"(?:receipts(?:/|\b)|journal\.jsonl\b|history\.md\b))")


def daw_only_reason(text):
    """The refusal for a write that reaches a ticket's receipts, journal or
    history (a repo-relative path, or a shell command naming one), or None.

    The whole folder is DAW's (#102); these three are the proof the gates and
    a clone read, written only by the validators and `transition.py`, so the
    refusal says so by name (#103).
    """
    m = _DAW_ONLY.search((text or "").replace(os.sep, "/"))
    if not m:
        return None
    return ("`%s` is the ticket's proof: only DAW's validators and transition.py write it. "
            "A receipt is earned by running the validator on the document "
            "(`python3 .daw/scripts/validate_<kind>.py <file> --tier <tier>`), and the "
            "journal and its history by moving the ticket with "
            "`.daw/scripts/transition.py --write`." % m.group(1).rstrip("/"))


def receipts_dir(root, ticket):
    if ticket:
        return os.path.join(ticket_dir(root, ticket), RECEIPTS)
    return os.path.join(root, SESSIONS)


def ticket_journal_path(root, ticket):
    if ticket:
        return os.path.join(ticket_dir(root, ticket), TICKET_JOURNAL)
    return journal_path(root)


def evidence_dir(root, ticket):
    if ticket:
        return os.path.join(ticket_dir(root, ticket), EVIDENCE)
    return os.path.join(root, WORK)


def history_path(root, ticket):
    return os.path.join(ticket_dir(root, ticket), HISTORY) if ticket else None


def config_path(root, ticket):
    """The recorded config of #100: `config.json` in the ticket's folder when
    its proof lives there, else `.daw-sessions/config-<ticket>.json` (legacy)."""
    legacy = os.path.join(root, SESSIONS, "config-%s.json" % ticket)
    if record_in_folder(root, ticket):
        folder = os.path.join(ticket_dir(root, ticket), CONFIG)
        # A ticket that left CLASSIFY before #103 recorded its config in
        # `.daw-sessions/`, and its folder has none: that record stays its own.
        # Only a folder that already holds the ticket's `state.json` is one: a
        # new ticket leaves CLASSIFY with none, so a stale file left by an
        # abandoned run of the same id never takes its record.
        if (not os.path.lexists(folder) and os.path.lexists(legacy)
                and os.path.lexists(ticket_path(root, ticket))):
            return legacy
        return folder
    return legacy


# ── A run's scope (#110) ─────────────────────────────────────────────────────
#
# A run (`daw/scripts/headless.py`) starts the tool with the ticket and the
# phase it was given in its environment. Every hook holds it to them: a write
# under another ticket's folder, a write while the ticket is in another
# phase, and a transition of another ticket or out of another phase are
# refused. An interactive session never sets the variables, and then nothing
# here applies.
RUN_TICKET = "DAW_RUN_TICKET"
RUN_PHASE = "DAW_RUN_PHASE"


# The block of the spec a run implements or reviews (#118): set by
# `daw_blocks.py`, and never by a person's session.
RUN_BLOCK = "DAW_RUN_BLOCK"


def run_block(env=None):
    """`DAW_RUN_BLOCK` as it is set, or None outside a block's run."""
    return (os.environ if env is None else env).get(RUN_BLOCK) or None


def block_number(value):
    """The number `value` names, or None when it is not one of a block."""
    return int(value) if re.fullmatch(r"[1-9][0-9]{0,5}", value or "") else None


def run_block_reason(what, env=None):
    """Why a block's run may not do `what`, which moves a ticket, or None
    outside one: the ticket is moved by the run that started it."""
    block = run_block(env)
    if block is None:
        return None
    return ("this run works on block %s alone (DAW_RUN_BLOCK) and moves no ticket: %s is for "
            "whoever started it. Do your block, say what you found, and end." % (block, what))


def run_scope(env=None):
    """`(ticket, phase)` of the run this process belongs to (`phase` None when
    the run sets none), or None outside a run."""
    env = os.environ if env is None else env
    ticket = env.get(RUN_TICKET)
    if not ticket:
        return None
    return ticket, (env.get(RUN_PHASE) or None)


def run_scope_reason(root, path=None, transition=None, phase=None, env=None):
    """None when what is asked stays inside the run's scope (or there is no
    run), else the refusal, naming the scope.

    `path` is a write's target; `phase` the phase the ticket is in when the
    write lands; `transition` a `(ticket, from, to)` about to be recorded."""
    scope = run_scope(env)
    if scope is None:
        return None
    ticket, run_phase = scope
    head = ("DAW: this run is scoped to %s (DAW_RUN_TICKET/DAW_RUN_PHASE)"
            % ("%s in %s" % (ticket, run_phase) if run_phase else ticket))
    if path is not None:
        full = path if os.path.isabs(path) else os.path.join(root, path)
        rel = os.path.relpath(os.path.abspath(full), os.path.abspath(root)).replace(os.sep, "/")
        parts = rel.split("/")
        if parts[:2] == TICKETS.split("/") and len(parts) >= 4 and parts[2] != ticket:
            return (head + ", and `%s` is in %s's folder: a run writes only its own ticket's. "
                    "Another ticket is another run's." % (rel, parts[2]))
    if phase is not None and run_phase and phase != run_phase:
        return (head + ", and the ticket is in %s: a run writes only in its own phase. The "
                "next phase is the next run's." % phase)
    if transition is not None:
        moved, src, dst = transition
        if moved != ticket:
            return (head + ", and this transition moves %s (%s → %s): a run moves only its "
                    "own ticket." % (moved, src, dst))
        if run_phase and src != run_phase:
            return (head + ", and this transition leaves %s (%s → %s): a run moves its ticket "
                    "only out of its own phase. The next phase is the next run's."
                    % (src, src, dst))
    return None


def proof_ticket(root):
    """The ticket whose folder holds this checkout's proof, or None.

    Only `resolve()` saying `ticket` moves the proof into the folder; a legacy
    ticket, CLASSIFY and IDLE keep today's places (C8).
    """
    kind, _, ticket = resolve(root)
    return ticket if kind == "ticket" else None


def proof_ticket_for(root, ticket):
    """`ticket` when its proof lives in its folder here, else None.

    A gate knows the ticket it judges from the state it is handed; the
    validators that write the receipts know only the checkout. Both ask
    `resolve()`, so they agree: the folder when the checkout is on that
    ticket (its branch, its `state.json`), today's places otherwise.
    """
    if not ticket_id_ok(ticket):
        return None
    kind, _, current = resolve(root)
    return ticket if kind == "ticket" and current == ticket else None


def record_in_folder(root, ticket):
    """Does the record `transition.py` writes when `ticket` leaves CLASSIFY
    (its config, and the journal line that witnesses it) go in its folder?

    Yes in every checkout but one whose legacy ticket is still open: the
    record is written before the branch exists, and it is the folder's first
    file, committed with the ticket's first commit.
    """
    return ticket_id_ok(ticket) and not _legacy_open(os.path.abspath(root))


def proof_location(root):
    """Where this checkout's proof is written and read: a dict with the
    `ticket` (or None), `receipts`, `journal` and `evidence`."""
    ticket = proof_ticket(root)
    return {"ticket": ticket, "receipts": receipts_dir(root, ticket),
            "journal": ticket_journal_path(root, ticket),
            "evidence": evidence_dir(root, ticket)}


def kind_of(path):
    """What a state path is: ("ticket", ID), ("classify", None) or ("legacy", None).

    Any other name is read as the legacy kind, which is what every caller that
    passed an explicit `--state` before #102 meant.
    """
    parts = os.path.abspath(path).replace(os.sep, "/").split("/")
    if (len(parts) >= 4 and parts[-1] == STATE_FILE and parts[-3] == "tickets"
            and parts[-4] == "daw" and ticket_id_ok(parts[-2])):
        return "ticket", parts[-2]
    if len(parts) >= 2 and parts[-1] == "classify.json" and parts[-2] == ".daw-sessions":
        return "classify", None
    return "legacy", None


def root_of(path):
    """The worktree root a state path belongs to."""
    p = os.path.abspath(path)
    kind, _ = kind_of(p)
    if kind == "ticket":
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(p))))
    if kind == "classify":
        return os.path.dirname(os.path.dirname(p))
    return os.path.dirname(p)


def display(path):
    """The state's name in a sentence: relative to its root."""
    try:
        return os.path.relpath(os.path.abspath(path), root_of(path)).replace(os.sep, "/")
    except ValueError:
        return os.path.basename(path)


# The branch a DETACHED checkout stands for (#105). CI checks a pull request out
# detached, so no branch names its ticket; `daw verify --branch` sets this for
# itself and the validators it runs. Read only when HEAD names no branch: on a
# branch, the branch is the answer, whatever the environment says.
DETACHED_BRANCH_ENV = "DAW_BRANCH"
_BRANCH_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,254}$")


def current_branch(root):
    """The branch checked out here, or None on a detached HEAD and outside a
    repository. Raises `ask.CouldNotAsk` when git cannot say."""
    branch = ask.branch(root)
    if branch:
        return branch
    named = os.environ.get(DETACHED_BRANCH_ENV) or ""
    return named if _BRANCH_NAME.match(named) and ".." not in named else None


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return None
    if not text.strip():
        return None                     # an empty file is the install's IDLE, not a ticket
    try:
        data = json.loads(text)
    except ValueError:
        return {"phase": "?"}           # unreadable is open: the reader reports it
    return data if isinstance(data, dict) else {"phase": "?"}


def _legacy_open(root):
    data = _read_json(legacy_path(root))
    return data is not None and data.get("phase", IDLE) != IDLE


def branch_ticket(root, branch=None):
    """The ticket the current branch names whose folder exists here, or None.

    The ID is matched whole (`daw_branch.ticket_names_branch`, #120): a branch
    `feat/FEAT-0071-x` does not name FEAT-007. When two folders match, the
    longest ID wins, so `FEAT-007a` is not read as `FEAT-007`.

    git is asked for the branch only when a folder is there to match it with: in
    a repository with no ticket, one that cannot answer stops nothing.
    """
    base = os.path.join(root, *TICKETS.split("/"))
    try:
        names = sorted(os.listdir(base), key=len, reverse=True)
    except OSError:
        return None
    names = [n for n in names if ticket_id_ok(n) and os.path.isfile(ticket_path(root, n))]
    return _named(names, root, branch)


def _named(names, root, branch):
    """The first of `names` the branch names (the current one when None is
    given), or None: git is asked only when there is a name to match."""
    if names and branch is None:
        branch = current_branch(root)
    if not names or not branch or "/" not in branch:
        return None
    return next((n for n in names if daw_branch.ticket_names_branch(n, branch)), None)


def journal_tickets(root):
    """The tickets this checkout's journal recorded a transition for."""
    try:
        with open(journal_path(root), "rb") as fh:
            raw = fh.read()
    except OSError:
        return set()
    out = set()
    for line in raw.split(b"\n"):
        try:
            e = json.loads(line.decode("utf-8")) if line.strip() else None
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(e, dict) and "from" in e and "to" in e and ticket_id_ok(e.get("ticket")):
            out.add(e["ticket"])
    return out


def erased_ticket(root, branch=None):
    """The open ticket the current branch names whose file is gone, or None.

    The journal outlives the file: a ticket it recorded and did not close, on
    the branch that names it, with no `state.json`, was deleted, not finished.
    It resolves to its own (missing) path so the erase check runs on it, as
    the Spec's threat model says, instead of reading as a fresh IDLE.
    """
    names = sorted((n for n in journal_tickets(root)
                    if not os.path.isfile(ticket_path(root, n))
                    and not closed_in_journal(root, n)), key=len, reverse=True)
    return _named(names, root, branch)


def closed_in_journal(root, ticket):
    """Did this checkout's journal record the ticket's closing (to IDLE, not a pause)?"""
    try:
        with open(journal_path(root), "rb") as fh:
            raw = fh.read()
    except OSError:
        return False
    closed = False
    for line in raw.split(b"\n"):
        try:
            e = json.loads(line.decode("utf-8")) if line.strip() else None
        except (ValueError, UnicodeDecodeError):
            continue
        if not (isinstance(e, dict) and e.get("ticket") == ticket and "from" in e and "to" in e):
            continue
        if e.get("to") == IDLE and e.get("from") != IDLE:
            verb = str(e.get("action") or "").strip().lower().split(":", 1)[0].strip()
            closed = verb not in ("pause", "paused")
        elif e.get("from") == IDLE and e.get("to") != IDLE:
            closed = False
    return closed


def closed_in_state(root, ticket):
    """Is the ticket's own file at IDLE by an edge that is not a pause (closed)?"""
    data = _read_json(ticket_path(root, ticket))
    if not data or data.get("phase") != IDLE:
        return False
    history = data.get("history") or []
    last = history[-1] if history and isinstance(history[-1], dict) else {}
    verb = str(last.get("action") or "").strip().lower().split(":", 1)[0].strip()
    return verb not in ("pause", "paused")


def resolve(root):
    """(kind, path, ticket) for the checkout at `root`.

    1. an open legacy ticket (`legacy`), which keeps today's paths and rules;
    2. the ticket the current branch names, with its folder (`ticket`), unless
       the journal here recorded its closing; also when its file is gone and
       the journal holds it open, so the erase check runs (`erased_ticket`);
    3. the CLASSIFY file (`classify`);
    4. nothing: IDLE (`none`, path None).
    """
    root = os.path.abspath(root)
    if _legacy_open(root):
        return "legacy", legacy_path(root), None
    ticket = branch_ticket(root)
    if ticket and not closed_in_journal(root, ticket) and not closed_in_state(root, ticket):
        # A paused ticket (its file at IDLE) yields to a CLASSIFY started on
        # its branch: the new request is the one in progress.
        paused = (_read_json(ticket_path(root, ticket)) or {}).get("phase") == IDLE
        if not (paused and os.path.isfile(classify_path(root))):
            return "ticket", ticket_path(root, ticket), ticket
    if not ticket:
        erased = erased_ticket(root)
        if erased:
            return "ticket", ticket_path(root, erased), erased
    if os.path.isfile(classify_path(root)):
        return "classify", classify_path(root), None
    return "none", None, None


def state_path(root):
    """The path the hooks read and judge: the resolved state, or — at IDLE — the
    CLASSIFY file a new ticket would start in, which does not exist yet and so
    reads as IDLE."""
    _, path, _ = resolve(root)
    return path or classify_path(root)


def find_root(start=None):
    """The worktree root above `start`: $CLAUDE_PROJECT_DIR, else the first
    directory holding `.daw/` or `.git` (a file in a worktree)."""
    base = os.environ.get("CLAUDE_PROJECT_DIR")
    if base:
        return base
    cur = os.path.abspath(start or os.getcwd())
    while True:
        if os.path.isdir(os.path.join(cur, ".daw")) or os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


# ── The two modes (#161) ─────────────────────────────────────────────────────
#
# How much of a run waits for a person. A ticket stores the English name, and
# the agent shows it in the person's language. The names before #161 are read
# for good, in any state, history or journal, and never rewritten: those
# records are compared and hashed. This is the one place that translates a
# stored value into its mode; every reader asks it, and none compares the text.
MODES = ("step-by-step", "autopilot")
STEP_BY_STEP, AUTOPILOT = MODES
LEGACY_MODES = {"assisted": STEP_BY_STEP, "minimal": AUTOPILOT}


def autonomy_mode(value):
    """The mode a stored `autonomy` value means: `step-by-step` for null or
    absent (a state that chose nothing opted into nothing), the mode for a new
    or an old name, and None for anything else, which every reader refuses and
    none reads as autopilot."""
    if value is None:
        return STEP_BY_STEP
    if not isinstance(value, str):
        return None
    if value in MODES:
        return value
    return LEGACY_MODES.get(value)


def is_autopilot(value):
    """Does this stored value mean that nobody is asked between the steps?"""
    return autonomy_mode(value) == AUTOPILOT


def modes_named():
    """The two modes, as a refusal names them."""
    return " or ".join('"%s"' % m for m in MODES)


def load_schema():
    with open(SCHEMA, encoding="utf-8") as fh:
        return json.load(fh)


def validate_schema(state):
    """The ways `state` breaks `daw/state.schema.json`; empty when it does not."""
    import daw_config
    return daw_config.validate(state, load_schema(), item_known=daw_config.OBJECT_ITEM_KEYWORDS)


def load(path):
    """The state at `path`, checked against the schema when it is a ticket file.

    Raises `Corrupt` with the reason when the file cannot be read or breaks the
    schema. A missing file is None.
    """
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        state = json.loads(text)
    except (OSError, ValueError) as exc:
        raise Corrupt("%s cannot be read (%s)" % (display(path), exc))
    if not isinstance(state, dict):
        raise Corrupt("%s is not a JSON object" % display(path))
    if kind_of(path)[0] != "legacy":
        errors = validate_schema(state)
        if errors:
            raise Corrupt("%s breaks daw/state.schema.json: %s"
                          % (display(path), "; ".join(errors[:5])))
        kind, ticket = kind_of(path)
        if kind == "ticket" and state.get("ticket") not in (None, ticket):
            raise Corrupt("%s names ticket %r, and its folder is %s"
                          % (display(path), state.get("ticket"), ticket))
    return state


if __name__ == "__main__":
    kind, path, ticket = resolve(sys.argv[1] if len(sys.argv) > 1 else (find_root() or "."))
    print(json.dumps({"kind": kind, "path": path, "ticket": ticket}))
