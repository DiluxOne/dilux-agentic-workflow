#!/usr/bin/env python3
"""`daw split`: a ticket's PRD in parts, checked whole before it is written (#156).

A plan, a JSON file of the checkout, says which part takes each criterion, in
which repository, what it waits on and what the parts share. `split` checks it
against the PRD and writes, in one commit on the registry branch:

- the record by part, `daw/tickets/<ID>.md`: one row per part, each a ticket of
  its own (`FEAT-009a`), then `## Contracts` and `## Reasons`;
- the PRD's copy, `daw/tickets/prd/<ID>.md`, which `daw notes <ID><letter>`
  reads in any clone, where the change of DEFINE is not.

`--check` does all of it but the commit. The record itself is `daw_tickets`',
its one reader and writer, and this module imports it, never the other way.

Whether a ticket is too big is said here, once: `limits` are the two of the
organization, `over` says which are passed, and the validator, the gate on
DEFINE to PLAN, the box and `keep` ask them. `keep` (`daw split <ID> --keep
"<why>"`) is a person's answer that the ticket stays whole: a line of its
proposal, witnessed by a record of its journal.

What corrects a split is here too, each written through `daw_tickets._rewrite`,
so its rules are asked again on the tip the write lands on: `drop` (`daw part
<ID> <letter> --status "dropped: <why>"`), which needs a destination for each
criterion of the part, and `correct` (`daw contract`), which changes what the
parts share in the one row they all read.

The plan:

    {"why": "11 criteria, over the 7 of a ticket",
     "parts": [{"part": "a", "repo": "owner/api", "criteria": ["AC-01"],
                "depends": [], "uses": [], "ships": "what a person can do with it",
                "reason": "only when it is over split.criteria"},
               {"part": "b", "repo": "owner/web", "criteria": ["AC-02"],
                "depends": ["a"], "uses": ["catalog api"], "ships": "the page that lists it"}],
     "contracts": [{"name": "catalog api", "shape": "GET /catalog -> [...]",
                    "owner": "a", "test": "tests/test_catalog.py::test_shape"}],
     "flow": {"part": "b", "test": "tests/test_shop.py::test_buy"}}

`flow` is the test that walks what every part ships, which no part's own criteria
ask for (#157), and the last part, which carries it: the one that waits, directly or
through others, on every other. `daw whole` runs it with the parts together. A DOC
ticket may have none. When its part is dropped, another takes it over.

Standard library only, like every script the hooks run.
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
from collections import OrderedDict

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git, #236)
import daw_change  # noqa: E402
import daw_receipt  # noqa: E402
import daw_state  # noqa: E402
import daw_tickets  # noqa: E402
import daw_worker  # noqa: E402
from daw_tickets import Failed, Invalid  # noqa: E402

LETTERS = "abcdefghijklmnopqrstuvwxyz"
MAX_PLAN = 64 * 1024
MAX_PRD = 512 * 1024
# The keys of the plan and the type of each: one is a text, [one] a list of them.
_PLAN = {"why": str, "parts": list, "contracts": list}
_FLOW = {"part": str, "test": str}
_PART = {"part": str, "repo": str, "criteria": [str], "depends": [str], "uses": [str],
         "ships": str}
_CONTRACT = {"name": str, "shape": str, "owner": str, "test": str}


# ── The plan ─────────────────────────────────────────────────────────────────

def _once(pairs):
    """An object of the plan whose keys are all different: of two, JSON would
    keep the last and say nothing."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise Failed("the plan writes the key `%s` twice" % key)
        out[key] = value
    return out


def _text(value, at):
    """`value` as a cell of the record, or `Failed` naming where it is."""
    if not isinstance(value, str):
        raise Failed("%s is not a text" % at)
    why = daw_tickets.cell_problem(value)
    if why:
        raise Failed("%s %s" % (at, why))
    return value.strip()


def _object(data, keys, at, **optional):
    """`data` with exactly `keys` (and, where it has them, `optional`), each of
    its type, its texts ready for the record. An object in it is as it came."""
    if not isinstance(data, dict):
        raise Failed("%s is not an object" % at)
    for key in data:
        if key not in keys and key not in optional:
            raise Failed("%s has the key `%s`, which a plan does not have (%s)"
                         % (at, key, ", ".join(list(keys) + list(optional))))
    out = {}
    for key in list(keys) + [k for k in optional if k in data]:
        if key not in data:
            raise Failed("%s has no `%s`" % (at, key))
        kind, value, where = dict(optional, **keys)[key], data[key], "`%s` of %s" % (key, at)
        if kind is str:
            out[key] = _text(value, where)
        elif kind is dict:
            out[key] = value
        elif not isinstance(value, list):
            raise Failed("%s is not a list" % where)
        else:
            out[key] = value if kind is list else [_text(v, "a value of " + where) for v in value]
    return out


def read_plan(path_root, path):
    """The plan at `path`, its shape checked: a file this checkout would publish
    (or one of `.daw-work/`), as `daw new --notes` takes one, for the record it
    makes goes to every clone."""
    if not daw_tickets.inside_checkout(path_root, path):
        raise Failed("--from: %s is outside this checkout; what the plan says is pushed to the "
                     "registry branch, so name a file of the repository" % path)
    why = daw_tickets.unpublished(path_root, path)
    if why:
        raise Failed("--from: %s is not for the registry branch: %s; name a tracked file, or "
                     "one in .daw-work/" % (path, why))
    text = daw_tickets.read_text(path, "--from", MAX_PLAN)
    try:
        data = json.loads(text, object_pairs_hook=_once)
    except (ValueError, RecursionError) as why:
        raise Failed("--from: %s is not JSON (%s)" % (path, why))
    plan = _object(data, _PLAN, "the plan", flow=dict)
    if "flow" in plan:
        plan["flow"] = _object(plan["flow"], _FLOW, "`flow` of the plan")
    plan["parts"] = [_object(p, _PART, "part %d of the plan" % n, reason=str)
                     for n, p in enumerate(plan["parts"], 1)]
    plan["contracts"] = [_object(c, _CONTRACT, "contract %d of the plan" % n)
                         for n, c in enumerate(plan["contracts"], 1)]
    return plan


# ── The PRD, its copy and its criteria ───────────────────────────────────────

_MARK = re.compile(r"^<!-- (openspec/changes/[a-z0-9-]+/\S.*) -->$")
_PRD_CRITERION = re.compile(r"\s*[-*]\s+\**(AC-\d+)\**\s*[:.(]")
_BULLET = re.compile(r"(\s*)([-*]|\d+[.)])\s")


def _change_copy(root, change):
    """The change's proposal and its spec files, each under a comment with its
    path. The files are read as a receipt seals them: no symlink, its caps."""
    try:
        files = daw_receipt.change_files(root, change)
    except daw_receipt.SealError as why:
        raise Failed("the PRD cannot be copied: %s" % why)
    chosen = []
    for path, text in files:
        inside = path[len(change) + 1:].split("/")
        if inside == ["proposal.md"]:
            chosen.insert(0, (path, text))
        elif (inside[0] == "specs" and inside[-1] == "spec.md"
                and not any(name.startswith(".") for name in inside)):
            chosen.append((path, text))
    return "\n\n".join("<!-- %s -->\n\n%s" % (path, text.strip()) for path, text in chosen) + "\n"


def prd_copy(root, ticket):
    """`(the text to copy, its criteria)` of the ticket's what: the document
    `daw_change` says it is. Raises `Failed` when there is none, when it has no
    criterion, or when its copy would not say the same ones."""
    try:
        what, source = daw_change.what_of(root, ticket)
    except daw_change.ChangeError as why:
        raise Failed("the PRD of %s cannot be read: %s" % (ticket, why))
    if source is None:
        raise Failed("%s has no PRD in this checkout: neither a change openspec/changes/%s-<name> "
                     "nor docs/daw/prd/prd-%s.md is its what. Split it where DEFINE wrote it"
                     % (ticket, ticket.lower(), ticket))
    if source.startswith("openspec/changes/"):
        copy = _change_copy(root, source)
    else:
        if os.path.realpath(source) != os.path.join(
                os.path.realpath(root), "docs", "daw", "prd", "prd-%s.md" % ticket):
            raise Failed("the PRD of %s is reached through a symlink; the file itself is copied"
                         % ticket)
        copy = daw_tickets.read_text(source, "the PRD", MAX_PRD)
    if not what["AC"]:
        raise Failed("%s has no acceptance criterion (AC-<n>) in %s: there is nothing to give to "
                     "its parts" % (ticket, os.path.relpath(source, root)
                                    if os.path.isabs(source) else source))
    criteria = criteria_in(copy)
    if set(criteria) != {c["id"] for c in what["AC"]}:
        raise Failed("the copy of the PRD of %s does not say the criteria DEFINE reads in it "
                     "(only in one of the two: %s)" % (ticket, ", ".join(sorted(
                         set(criteria) ^ {c["id"] for c in what["AC"]}))))
    return copy, criteria


def criteria_in(copy):
    """{criterion: its text} of a PRD's copy, in its order: each scenario of a
    change, or each bullet of a PRD in one file. The one reader of a copy."""
    lines = copy.split("\n")
    if not _MARK.match(lines[0]):
        return _criteria_of_prd(copy.splitlines())
    out, files = OrderedDict(), []
    for line in lines:
        m = _MARK.match(line)
        if m:
            files.append((m.group(1), []))
        else:
            files[-1][1].append(line)
    for path, body in files:
        if not path.endswith("/proposal.md"):
            _criteria_of_spec(body, out)
    return OrderedDict((name, "\n".join(text).rstrip()) for name, text in out.items())


def _criteria_of_spec(lines, out):
    """Adds to `out` the lines of each numbered scenario of a requirement."""
    requirement, current = False, None
    for line, (kind, head) in zip(lines, daw_change.headings(lines)):
        if kind in ("requirement", "heading"):
            requirement, current = kind == "requirement", None
        elif kind == "scenario":
            m = re.match(r"^(AC-\d+)\b", head) if requirement else None
            current = m.group(1) if m and m.group(1) not in out else None
            if current:
                out[current] = [line]
        elif current:
            out[current].append(line)


def _criteria_of_prd(lines):
    """Each bullet `daw_change.what_from_prd` takes for a criterion, with the
    lines that go on with it."""
    out, current, depth = OrderedDict(), None, 0
    for line in lines:
        m, bullet = _PRD_CRITERION.match(line), _BULLET.match(line)
        if m:
            current = m.group(1) if m.group(1) not in out else None
            depth = len(bullet.group(1))
            if current:
                out[current] = [line]
        elif (not line.strip() or line.startswith("#")
                or (bullet and len(bullet.group(1)) <= depth)):
            current = None
        elif current:
            out[current].append(line)
    return OrderedDict((name, "\n".join(text).rstrip()) for name, text in out.items())


# ── What is wrong with a plan ────────────────────────────────────────────────

def waited_on(parts, letter):
    """The letters of `parts` that `letter` waits on, directly or through others."""
    depends, found, left = {p["part"]: p["depends"] for p in parts}, set(), [letter]
    while left:
        new = set(depends.get(left.pop(), ())) - found
        found |= new
        left += new
    return found


def last_of(parts, among):
    """The last of the parts `among`, which are letters: the one no other of them
    waits on, and of several, the last letter. None of none."""
    waited = {name for other in among for name in waited_on(parts, other)}
    return max((name for name in among if name not in waited), default=None)


def faults(plan, criteria, limit, owes_flow=True):
    """Every fault of the plan that only the plan and the PRD can show, as
    sentences; empty when there is none. What a record by part promises by
    itself (one part for each criterion, no cycle, owners that are parts) is
    `daw_tickets`' to check, on the rows this plan makes. `owes_flow` is whether
    the plan has to name the test of the whole flow."""
    parts, out = plan["parts"], []
    letters, order = [p["part"] for p in parts], list(LETTERS[:len(parts)])
    if len(parts) < 2:
        out.append("a split has two parts or more, and this one has %d: with one, the ticket is "
                   "what it was" % len(parts))
    if len(parts) > len(LETTERS):
        out.append("a split has at most %d parts, one for each letter, and this one has %d"
                   % (len(LETTERS), len(parts)))
    elif letters != order:
        out.append("the parts are %s, in that order, and not %s"
                   % tuple(", ".join("`%s`" % n for n in names) for names in (order, letters)))
    taken = {c for p in parts for c in p["criteria"]}
    left = [c for c in criteria if c not in taken]
    if left:
        out.append("%s %s in no part, and each criterion of the PRD is in one"
                   % (", ".join(left), "is" if len(left) == 1 else "are"))
    offered = {c["name"] for c in plan["contracts"]}
    for p in parts:
        alien = [c for c in p["criteria"] if c not in criteria]
        if alien:
            out.append("the part `%s` takes %s, which the PRD does not have"
                       % (p["part"], ", ".join(alien)))
        for name in p["uses"]:
            if name not in offered:
                out.append("the part `%s` uses `%s`, which no contract offers" % (p["part"], name))
        if len(p["criteria"]) > limit and "reason" not in p:
            out.append("the part `%s` takes %d criteria, over the %d of `split.criteria`: split "
                       "it, or write in its `reason` why no smaller part ships"
                       % (p["part"], len(p["criteria"]), limit))
    flow = plan.get("flow")
    if owes_flow and not flow:
        out.append("the plan has no `flow`: name the test that walks what every part ships and the "
                   "last part, which carries it, `\"flow\": {\"part\": \"<letter>\", \"test\": "
                   "\"<path::name>\"}`")
    if flow and flow["part"] in letters:
        before = [n for n in letters if n not in waited_on(parts, flow["part"]) | {flow["part"]}]
        if before:
            out.append("the part `%s` carries the test of the whole flow and does not wait on %s: "
                       "the last part carries it, the one that waits on every other, directly or "
                       "through others" % (flow["part"], ", ".join("`%s`" % n for n in before)))
    return out


# ── Too big for one ticket ───────────────────────────────────────────────────

LIMITS = ("criteria", "modules")
KEPT = "kept"                            # the journal's record of a person's reason


def sized(ticket, state):
    """Is the size of `ticket` asked in DEFINE? That of a ticket of the registry
    whose what is an OpenSpec change judged by FEATURE's rules. A part's was
    approved with the split that made it."""
    return bool(daw_tickets._ID.match(ticket or "") and isinstance(state, dict)
                and state.get("what") == daw_receipt.WHAT_OPENSPEC
                and daw_receipt.rules_tier(state.get("tier")) == "FEATURE")


def limits(root):
    """`{"criteria": n, "modules": n}`: `split.criteria` and `split.modules` as
    the config the ticket recorded has them, or the schema's defaults. Offline.
    Raises `Failed` for a config that cannot be read: never a default then."""
    import daw_config
    try:
        said = (daw_config.load(root) or {}).get("split") or {}
        default = daw_config._defaults(daw_config.load_schema(), "", {})
    except (daw_config.Invalid, OSError, ValueError, ask.CouldNotAsk) as why:
        raise Failed("the limits of a ticket's size (`split.criteria`, `split.modules`) cannot be "
                     "read: %s" % why)
    return {key: said.get(key, default["split." + key]) for key in LIMITS}


def over(criteria, modules, limit):
    """Which of the limits `criteria`, a count, and `modules`, their names or None
    when nobody says them, pass: a sentence for each, empty when none is."""
    out = []
    if criteria > limit["criteria"]:
        out.append("%d acceptance criteria, over the %d of `split.criteria`"
                   % (criteria, limit["criteria"]))
    if len(modules or ()) > limit["modules"]:
        out.append("%d modules (%s), over the %d of `split.modules`"
                   % (len(modules), ", ".join(modules), limit["modules"]))
    return out


def size_of(root, ticket):
    """`{"path": the proposal, "modules", "kept", "at", "criteria": how many,
    "over": the limits passed}` of the ticket's change in this checkout. Raises
    `Failed` when it has none, when its modules are not said, or when any of it
    cannot be read."""
    try:
        change = daw_change.define_change(root, ticket)
        if change is None:
            raise Failed("%s has no OpenSpec change in this checkout (openspec/changes/%s-<name>)"
                         % (ticket, ticket.lower()))
        parsed = daw_change.parse_change(root, change)
        said = daw_change.scope_of(parsed["proposal"])
        place = daw_change.change_folder(root, change) + "/proposal.md"
    except daw_change.ChangeError as why:
        raise Failed("the size of %s is not known: %s" % (ticket, why))
    except (OSError, UnicodeDecodeError) as why:
        raise Failed("the change of %s cannot be read: %s" % (ticket, why))
    if said["modules"] is None:
        raise Failed("%s does not say which modules the ticket touches: add `%s` to its Impact"
                     % (place, daw_change.MODULES_LINE))
    criteria = len(daw_change.what_from_change(parsed)["AC"])
    return dict(said, path=place, criteria=criteria,
                over=over(criteria, said["modules"], limits(root)))


def _digest(reason):
    return hashlib.sha256(reason.encode("utf-8")).hexdigest()


def kept_by_person(root, ticket, reason):
    """Did a person say `reason` with `daw split --keep`? The ticket's journal
    does: the line of the proposal alone is one anybody can write."""
    import daw_park
    return any(rec.get("record") == KEPT and rec.get("digest") == _digest(reason)
               for rec in daw_park.records(root, ticket))


def _replaced(root, path, data):
    """Write `data`, bytes, over the file `path`, whole or not at all: first in
    DAW's own ignored folder, so a run killed half way leaves nothing in the
    change, whose every file its receipt seals."""
    tmp = os.path.join(root, daw_state.SESSIONS, "proposal.tmp")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "wb") as fh:
        fh.write(data)
    shutil.copymode(path, tmp)
    os.replace(tmp, path)


def keep(root, ticket, reason):
    """Write in the ticket's proposal that a person keeps it whole, and why, with
    the journal's record of it. `(what `size_of` says, the reason)`. Raises
    `Failed` with the reason it is not written, and nothing changes then."""
    root = os.path.abspath(root)
    if daw_state.run_scope():
        raise Failed("this is a run, and to keep a ticket whole over a limit is a person's to "
                     "decide: split it with `daw split %s --from <plan.json>`" % ticket)
    if daw_tickets.PART_ID.match(ticket or ""):
        raise Failed("%s is a part of a split ticket: its size was approved with the split"
                     % ticket)
    _may_split(ticket)
    reason = _text(reason, "the reason of --keep")
    try:
        state = daw_state.load(daw_state.ticket_path(root, ticket)) or {}
    except (ValueError, OSError) as why:
        raise Failed("the state of %s cannot be read: %s" % (ticket, why))
    if state.get("phase") != "DEFINE":
        raise Failed("%s is not in DEFINE in this checkout (%s), and its size is decided there"
                     % (ticket, state.get("phase") or "it has no state here"))
    if not sized(ticket, state):
        raise Failed("the size of %s is not asked: only a ticket whose what is an OpenSpec change, "
                     "judged as a FEATURE, is split or kept whole" % ticket)
    if daw_tickets.is_split(daw_tickets.load(root, ticket)):
        raise Failed("%s is split already, so it is not kept whole" % ticket)
    size = size_of(root, ticket)
    if not size["over"]:
        raise Failed("%s is under both limits (%d criteria, %d modules): there is nothing to decide"
                     % (ticket, size["criteria"], len(size["modules"])))
    path = os.path.join(root, *size["path"].split("/"))
    if os.path.realpath(path) != os.path.join(os.path.realpath(root), *size["path"].split("/")):
        raise Failed("%s is reached through a symlink, so it is not written" % size["path"])

    with open(path, "rb") as fh:
        before = fh.read()
    lines = before.decode("utf-8").splitlines(keepends=True)
    line, at = daw_change.KEPT_LINE % reason, size["at"]
    if "kept" in at:
        lines[at["kept"]] = line + _ending(lines[at["kept"]])
    else:
        mark = lines[at["modules"]]
        end = _ending(mark) or _ending(lines[0]) or "\n"
        lines[at["modules"]:at["modules"] + 1] = [mark.rstrip("\r\n") + end, line + end]
    after = "".join(lines)
    try:
        said = daw_change.scope_of(after)["kept"]
    except daw_change.ChangeError as why:
        raise Failed("the reason of --keep cannot be written in %s: %s" % (size["path"], why))
    record = {"record": KEPT, "ticket": ticket, "digest": _digest(said),
              "by": daw_tickets._author(root), "at": daw_receipt.now_iso()}
    try:
        _replaced(root, path, after.encode("utf-8"))
    except OSError as why:
        raise Failed("%s cannot be written: %s" % (size["path"], why))
    try:
        with open(daw_state.ticket_journal_path(root, ticket), "a", encoding="utf-8") as fh:
            fh.write(daw_worker.journal_line(record) + "\n")
    except OSError as why:
        _replaced(root, path, before)
        raise Failed("the journal of %s cannot be written, so its proposal stays as it was: %s"
                     % (ticket, why))
    return dict(size, tier=state["tier"]), said


def _ending(line):
    return line[len(line.rstrip("\r\n")):]


# ── The split ────────────────────────────────────────────────────────────────

def ceiling(root):
    """`split.criteria`: how many criteria a part takes with no reason."""
    return (daw_tickets.effective_config(root, "split").get("split") or {}).get("criteria", 7)


def _may_split(ticket):
    """Raises `Failed` for what no split takes: an ID that is not one, and a run
    that is not this ticket's own, or is one of its blocks'."""
    m = daw_tickets._ID.match(ticket or "")
    if not m or int(m.group(2)) == 0:
        raise Failed("`%s` is not a ticket ID (FEAT-, FIX-, DOC-, TASK- or DISC- and a number)" % (ticket,))
    scope = daw_state.run_scope()
    if scope and scope[0] != ticket:
        raise Failed("this run is scoped to %s, and a run splits only its own ticket, not %s"
                     % (scope[0], ticket))
    why = daw_state.run_block_reason("a split")
    if why:
        raise Failed(why)


def approved_by(root, ticket, rec):
    """How the split is approved, as the run or the ticket says it and never as
    the plan does: `headless` in a run, `autopilot` when the ticket is in it,
    else `approved`, by the person who was asked."""
    if daw_state.run_scope():
        return "headless"
    try:
        state = daw_state.load(daw_state.state_path(root)) or {}
    except (ValueError, OSError, ask.CouldNotAsk) as why:
        raise Failed("how the split was approved is not known: %s" % why)
    modes = [rec.get("autonomy")]
    if state.get("ticket") == ticket:
        modes.append(state.get("autonomy"))
    return "autopilot" if any(daw_state.is_autopilot(m) for m in modes) else "approved"


def rows_of(ticket, plan):
    """The plan's parts as rows of the record: the first that waits on no other
    is `active`, and the rest `pending`."""
    first = next((p["part"] for p in plan["parts"] if not p["depends"]), None)
    return [{"part": p["part"], "repo": p["repo"], "ticket": ticket + p["part"],
             "criteria": p["criteria"], "depends": p["depends"],
             "status": "active" if p["part"] == first else "pending"} for p in plan["parts"]]


def split(root, ticket, plan_path, check=False):
    """Write the plan's parts into `ticket`'s record, with the PRD's copy, or
    with `check` only say that they could be. `(record, plan)`. Raises `Failed`
    or `Invalid` naming the fault, with nothing pushed."""
    root = os.path.abspath(root)
    _may_split(ticket)
    plan = read_plan(root, plan_path)
    copy, criteria = prd_copy(root, ticket)
    # What a DOC ticket changes may have no test, and neither does its whole.
    wrong = faults(plan, criteria, ceiling(root), owes_flow=not ticket.startswith("DOC-"))
    if wrong:
        raise Failed("; ".join(wrong))
    parts = rows_of(ticket, plan)
    contracts = [dict(c, used=[p["part"] for p in plan["parts"] if c["name"] in p["uses"]])
                 for c in plan["contracts"]]
    who = daw_tickets._author(root)
    reasons = [{"about": p["part"], "reason": p["reason"], "by": who}
               for p in plan["parts"] if "reason" in p]
    made = {"parts": parts, "criteria": len(criteria), "contracts": contracts, "reasons": reasons}
    if "flow" in plan:
        made["flow"] = plan["flow"]
    # Asked here too, so that a fault names the plan and no line of a record
    # that is not written yet.
    daw_tickets._check_parts(parts, range(1, len(parts) + 1), "the plan", ticket=ticket)
    daw_tickets._check_split(dict(made, split="approved: " + plan["why"]), "the plan")

    def change(rec):
        if daw_tickets.is_split(rec):
            raise Failed("%s is already split (%s): a split is written once, and a part's status "
                         "changes with `daw part %s <part> --status <s>`"
                         % (ticket, ", ".join(daw_tickets.key_of(p) for p in rec["parts"]), ticket))
        return dict(rec, **made, split="%s: %s" % (approved_by(root, ticket, rec), plan["why"]))

    rec = daw_tickets._rewrite(
        root, ticket, change, "daw: %s split into %s" % (ticket, ", ".join(
            p["ticket"] for p in parts)),
        also={daw_tickets.prd_path(ticket): copy}, check=check)
    return rec, plan


def passed_by(root, ticket, criteria, limit):
    """Which limits the ticket of `criteria` criteria passes, for the box. What
    its PRD does not say of its modules is said here, and refuses no split."""
    try:
        modules = size_of(root, ticket)["modules"]
    except Failed:
        modules = None
    return "%s%s" % ("; ".join(over(criteria, modules, limit)) or "none", "" if modules else
                     " (its PRD does not say which modules it touches)")


def box(rec, plan, passed):
    """The split as the person who approves it reads it, in the one box that
    approves the PRD. `passed` is `passed_by`'s."""
    def count(names):
        return "%d criteri%s" % (len(names), "on" if len(names) == 1 else "a")

    out = ["%s: %s" % (rec["id"], rec["title"]),
           "%d criteria in %d parts. Split: %s" % (rec["criteria"], len(rec["parts"]),
                                                   rec["split"]),
           "Limits passed: %s" % passed]
    for row, planned in zip(rec["parts"], plan["parts"]):
        out += ["", "%s. %s in %s (%s)" % (row["part"], row["ticket"], row["repo"], row["status"]),
                "   %s: %s" % (count(row["criteria"]), ", ".join(row["criteria"])),
                "   depends on: %s" % (", ".join(row["depends"]) or "none"),
                "   ships: %s" % planned["ships"]]
    if rec["contracts"]:
        out += ["", "Contracts:"]
    for c in rec["contracts"]:
        out += ["- %s (owner %s, used by %s)" % (c["name"], c["owner"],
                                                 ", ".join(c["used"]) or "none"),
                "  shape: %s" % c["shape"], "  test: %s" % c["test"]]
    if rec.get("flow"):
        out += ["", "The whole flow: %(test)s, carried by %(part)s" % rec["flow"]]
    if rec["reasons"]:
        out += ["", "Reasons:"]
    out += ["- %s: %s (%s)" % (r["about"], r["reason"], r["by"]) for r in rec["reasons"]]
    return "\n".join(out) + "\n"


def main_split(root, ticket, plan_path, check=False, by_repo=None, whole=None, out=None,
               err=None):
    """`daw split`: exit 0 once the record holds the parts (with `check`, once
    they could be written; with `whole`, a person's reason, once the ticket is
    kept whole), or 2 with the fault and nothing pushed."""
    out, err = out or sys.stdout, err or sys.stderr
    try:
        if by_repo:
            raise Failed("`--part` is gone: a split is written from a plan that gives each part "
                         "its criteria. Write it and run `daw split %s --from <plan.json>`"
                         % ticket)
        if whole is not None:
            if plan_path or check:
                raise Failed("--keep says that %s is not split, so it goes with no --from and no "
                             "--check" % ticket)
            size, why = keep(root, ticket, whole)
            out.write("daw split: %s stays whole, over %s: %s\n"
                      "daw split: written in %s. Run `python3 .daw/scripts/validate_prd.py %s "
                      "--tier %s` again before PLAN: its receipt sealed the text before.\n"
                      % (ticket, " and ".join(size["over"]), why, size["path"],
                         size["path"].rsplit("/", 1)[0], size["tier"]))
            return 0
        if not plan_path:
            raise Failed("name the plan: `daw split %s --from <plan.json>`" % ticket)
        limit = limits(root)             # before anything is pushed: it may not be readable
        rec, plan = split(root, ticket, plan_path, check)
    except (Failed, Invalid) as why:
        print("daw split: %s" % why, file=err)
        return 2
    out.write(box(rec, plan, passed_by(root, ticket, rec["criteria"], limit)))
    out.write("daw split: the plan can be written; nothing was written.\n" if check else
              "daw split: %s is split on `%s`, with its PRD at %s. Pause it now, its work is its "
              "parts': `python3 .daw/scripts/transition.py --to IDLE --action \"pause: split into "
              "%s\" --write`\n"
              % (ticket, daw_tickets.BRANCH, daw_tickets.prd_path(ticket),
                 ", ".join(p["ticket"] for p in rec["parts"])))
    return 0


# ── `daw part <ID> <letter> --status "dropped: <why>"` ───────────────────────

DROPPED = "dropped: "


def _destinations(give, away):
    """`({criterion: the letter that takes it}, {criterion: why it is dropped})`
    from the values of `--give` and `--drop`. Each criterion once."""
    to, gone = {}, {}
    for values, into, what in ((give, to, "part"), (away, gone, "reason")):
        for value in values or []:
            name, sign, rest = value.partition("=")
            name, rest = name.strip(), rest.strip()
            if not name or not sign or (what == "part" and not rest):
                raise Failed("`%s` is not `<criterion>=<%s>`" % (value, what))
            if name in to or name in gone:
                raise Failed("%s is given twice: a criterion has one destination" % name)
            if what == "reason":
                _text(rest, "the reason of %s" % name)
            into[name] = rest
    return to, gone


def _dropped_from(rec, letter, status, to, gone, reason, limit, who):
    """The record by part `rec` with the part `letter` dropped, each of its
    criteria where `to` or `gone` says, or `Failed` naming what is missing. The
    test of the whole flow goes to another part (`_handed_on`)."""
    ticket, rows = rec["id"], {p["part"]: p for p in rec["parts"]}
    row = rows.get(letter)
    if row is None:
        raise Failed("%s has no part `%s`: its parts are %s" % (ticket, letter, ", ".join(rows)))
    alien = [c for c in list(to) + list(gone) if c not in row["criteria"]]
    if alien:
        raise Failed("%s, which the part `%s` does not take (it takes %s)"
                     % (", ".join(alien), letter, ", ".join(row["criteria"]) or "none"))
    able = [p["part"] for p in daw_tickets.open_parts(rec) if p["part"] != letter]
    for name, other in to.items():
        if other not in able:
            raise Failed("%s is given to `%s`, which is not another open part of %s (%s)"
                         % (name, other, ticket, ", ".join(able) or "there is none"))
    left = [c for c in row["criteria"] if c not in to and c not in gone]
    if left:
        raise Failed("the part `%s` takes %s, and each criterion needs a destination before it is "
                     "dropped: another open part, `--give %s=<part>`, or a person's reason, "
                     "`--drop \"%s=<reason>\"`" % (letter, ", ".join(left), left[0], left[0]))
    lost = []
    for contract in rec.get("contracts") or []:
        if contract["owner"] != letter:
            continue
        users = [u for u in contract["used"] if u in able]
        if users:
            raise Failed("the part `%s` owns the contract `%s`, which open parts use (%s): give it "
                         "another owner first, `daw contract %s %s --owner <part> --reason "
                         "\"<why>\"`" % (letter, contract["name"], ", ".join(users), ticket,
                                         shlex.quote(contract["name"])))
        lost.append(contract["name"])

    takers = [p for p in able if p in to.values()]
    parts, over = [], []
    said = {r["about"] for r in rec.get("reasons") or []}
    for part in rec["parts"]:
        part = dict(part)
        name = part["part"]
        if name == letter:
            part.update(status=status, criteria=[])
            part.pop("parked", None)
        elif name in able:
            if name in takers:
                part["criteria"] = sorted(part["criteria"] + [c for c in to if to[c] == name],
                                          key=lambda c: int(c.split("-")[1]))
                if len(part["criteria"]) > limit and name not in said:
                    over.append(part)
            if letter in part["depends"]:
                # Nobody will merge the dropped part: who took its criteria will.
                part["depends"] = [d for d in rows if d != name and d != letter
                                   and (d in part["depends"] or d in takers)]
        parts.append(part)
    if over and not reason:
        raise Failed("the part `%s` would take %d criteria, over the %d of `split.criteria`: give "
                     "some to another, or say why no smaller part ships with `--reason \"<why>\"`"
                     % (over[0]["part"], len(over[0]["criteria"]), limit))
    if reason and not over:
        raise Failed("--reason says why a part goes over `split.criteria`, and no part that takes "
                     "a criterion here needs one")
    reasons = [r for r in rec.get("reasons") or [] if r["about"] in rows or r["about"] not in lost]
    reasons += [{"about": p["part"], "reason": reason, "by": who} for p in over]
    reasons += [{"about": name, "reason": why, "by": who} for name, why in gone.items()]
    return _handed_on(dict(rec, parts=parts, reasons=reasons, contracts=[
        c for c in rec.get("contracts") or [] if c["name"] not in lost]), letter)


def _handed_on(rec, letter):
    """`rec`, whose part `letter` was just dropped, with the test of the whole flow in
    the last part that may carry it: of those open, or else of the done ones that take a
    criterion, in the repository of `letter` first. With none the flow goes, and what came
    of it too. An open part that carries it waits on every other that is open."""
    if not rec.get("flow"):
        return rec
    parts, flow = [dict(p) for p in rec["parts"]], dict(rec["flow"])
    rows, able = {p["part"]: p for p in parts}, [p["part"] for p in daw_tickets.open_parts(rec)]
    if flow["part"] == letter:
        done = [p["part"] for p in parts if p["criteria"] and p["part"] not in able]
        near = [n for n in done if rows[n]["repo"].lower() == rows[letter]["repo"].lower()]
        flow["part"] = last_of(parts, able) or max(near or done, default=None)
    if flow["part"] is None:
        rec = dict(rec, whole=[r for r in rec.get("whole") or []
                               if r["criterion"] != daw_tickets.FLOW])
        del rec["flow"]
        return rec
    if flow["part"] in able:
        # Only through what is open: nobody waits any more on what a part that is over waited on.
        still = [p for p in parts if p["part"] in able]
        row, before = rows[flow["part"]], waited_on(still, flow["part"]) | {flow["part"]}
        row["depends"] = [n for n in rows if n in row["depends"] or n in able and n not in before]
    return dict(rec, parts=parts, flow=flow)


def drop(root, ticket, letter, status, give, away, reason):
    """Write that the part `letter` of `ticket` is dropped, with the destination of
    each of its criteria. `(the record before, the record written)`. Raises
    `Failed` or `Invalid` with the reason, and nothing is written then."""
    root = os.path.abspath(root)
    _text(status, "the status")
    if away and daw_state.run_scope():
        raise Failed("this is a run, and to drop a criterion of the PRD is a person's to decide: "
                     "give each one to an open part, or say what you found, and end")
    to, gone = _destinations(give, away)
    reason = None if reason is None else _text(reason, "--reason")
    limit, who, seen = ceiling(root), daw_tickets._author(root), {}

    def change(rec):
        if not daw_tickets.by_part(rec):
            raise Failed("%s is not split by part" % ticket)
        seen["before"] = rec
        return _dropped_from(rec, letter, status, to, gone, reason, limit, who)

    rec = daw_tickets._rewrite(root, ticket, change, "daw: %s%s -> %s" % (ticket, letter, status))
    return seen["before"], rec


def _drop_said(before, rec, letter):
    """What a drop changed, as sentences."""
    was, now = ({p["part"]: p for p in r["parts"]} for r in (before, rec))
    out = []
    for name in was[letter]["criteria"]:
        taker = next((p["part"] for p in rec["parts"] if name in p["criteria"]), None)
        out.append("%s is the part `%s`'s now" % (name, taker) if taker else "%s is dropped: %s" % (
            name, next(r["reason"] for r in rec["reasons"] if r["about"] == name)))
    for part in rec["parts"]:
        if part["depends"] != was[part["part"]]["depends"]:
            out.append("the part `%s` waits on %s now"
                       % (part["part"], ", ".join(part["depends"]) or "no other part"))
    flow, had = rec.get("flow"), before.get("flow")
    if had and not flow:
        out.append("the test of the whole flow, %s, goes with it: no part is left to carry it"
                   % had["test"])
    elif had and had["part"] != flow["part"]:
        out.append("the part `%(part)s` carries the test of the whole flow now, %(test)s" % flow)
    kept = [c["name"] for c in rec.get("contracts") or []]
    return out + ["the contract `%s` goes with it: no open part uses it" % c["name"]
                  for c in before.get("contracts") or [] if c["name"] not in kept]


def _splits_by_part(root, ticket):
    """Is the record of `ticket`, fetched now, one by part? What is no ticket, or
    has no record, is `daw_tickets.part`'s to refuse."""
    root = os.path.abspath(root)
    if not daw_tickets._ID.match(ticket or ""):
        return False
    remote, ref = daw_tickets.registry(root)
    return bool(daw_tickets.fetch(root, remote, ref)
                and daw_tickets.by_part(daw_tickets.load(root, ticket, ref)))


def main_part(root, ticket, name, status, give=None, away=None, reason=None, out=None, err=None):
    """`daw part`: exit 0 once the row's status is pushed, or 2 with the reason."""
    out, err = out or sys.stdout, err or sys.stderr
    status = (status or "").strip()
    flags = bool(give or away or reason is not None)
    try:
        drops = status.startswith(DROPPED) and _splits_by_part(root, ticket)
        if flags and not drops:
            raise Failed("--give, --drop and --reason say where the criteria of a part go when its "
                         "status is `dropped: <why>`, in a ticket split by part")
        if drops:
            before, rec = drop(root, ticket, name, status, give, away, reason)
    except (Failed, Invalid) as why:
        print("daw part: %s" % why, file=err)
        return 2
    if not drops:
        return daw_tickets.main_part(root, ticket, name, status, out=out, err=err)
    out.write("daw part: %s's part %s is `%s` on `%s`.\n"
              % (ticket, name, status, daw_tickets.BRANCH))
    out.write("".join("- %s.\n" % line for line in _drop_said(before, rec, name)))
    return 0


# ── `daw contract <ID> "<name>"` ─────────────────────────────────────────────

def correct(root, ticket, name, new, reason):
    """Change the contract `name` of `ticket` to what `new` says of its `shape`,
    `owner` or `test`, in the one row every part reads, with the reason beside
    it. The record written. Raises `Failed` or `Invalid`, with nothing written."""
    root = os.path.abspath(root)
    if daw_state.run_scope():
        raise Failed("this is a run, and a contract binds the tickets of the other parts, so a "
                     "person corrects it: say what is wrong with it, and end")
    new = {key: _text(value, "--" + key) for key, value in new.items() if value is not None}
    if not new:
        raise Failed("say what changes: --shape, --owner or --test")
    if reason is None:
        raise Failed("say why with --reason: the other parts read it")
    reason, who = _text(reason, "--reason"), daw_tickets._author(root)

    def change(rec):
        if not daw_tickets.by_part(rec):
            raise Failed("%s is not split by part, so it has no contract" % ticket)
        contracts = rec.get("contracts") or []
        old = next((c for c in contracts if c["name"] == name), None)
        if old is None:
            raise Failed("%s has no contract `%s` (it has: %s)"
                         % (ticket, name, ", ".join(c["name"] for c in contracts) or "none"))
        if all(old[key] == value for key, value in new.items()):
            raise Failed("the contract `%s` says so already" % name)
        able = [p["part"] for p in daw_tickets.open_parts(rec)]
        if "owner" in new and new["owner"] not in able:
            raise Failed("`%s` is not an open part of %s (%s), and the owner of a contract has it "
                         "to bring" % (new["owner"], ticket, ", ".join(able) or "there is none"))
        return dict(rec, contracts=[dict(c, **new) if c is old else c for c in contracts],
                    reasons=(rec.get("reasons") or []) + [
                        {"about": name, "reason": reason, "by": who}])

    return daw_tickets._rewrite(root, ticket, change,
                                "daw: %s contract %s corrected" % (ticket, name))


def main_contract(root, ticket, name, new, reason, out=None, err=None):
    """`daw contract`: exit 0 once the row is pushed, or 2 with the reason."""
    out, err = out or sys.stdout, err or sys.stderr
    try:
        rec = correct(root, ticket, name, new, reason)
    except (Failed, Invalid) as why:
        print("daw contract: %s" % why, file=err)
        return 2
    contract = next(c for c in rec["contracts"] if c["name"] == name)
    out.write("daw contract: `%s` of %s is corrected on `%s`. These parts read it:\n"
              % (name, ticket, daw_tickets.BRANCH))
    for part in rec["parts"]:
        does = [word for word, so in (("owns it", part["part"] == contract["owner"]),
                                      ("uses it", part["part"] in contract["used"])) if so]
        if does:
            over = part["status"].split(":")[0]
            out.write("- %s %s%s\n" % (part["ticket"], " and ".join(does), "" if over in
                                       daw_tickets.OPEN else ", and is %s" % over))
    return 0


# ── `daw notes <ID><letter>` ─────────────────────────────────────────────────

def part_notes(root, ticket, ref):
    """What whoever works on the part `ticket` reads first: its row, the
    contracts it owns or uses, the reasons the record has about it, and the text
    of its criteria from the PRD's copy. Raises `Failed` or `Invalid`."""
    found = daw_tickets.part_of(root, ticket, ref)
    if found is None:
        raise Failed("%s is no part of a ticket split by part on `%s`"
                     % (ticket, daw_tickets.BRANCH))
    rec, row = found
    path, copy = daw_tickets.prd_path(rec["id"]), daw_tickets.load_prd(root, rec["id"], ref)
    texts = criteria_in(copy) if copy else {}
    gone = [c for c in row["criteria"] if c not in texts]
    if gone:
        raise Failed("%s on `%s` does not have %s, which %s takes"
                     % (path, daw_tickets.BRANCH, ", ".join(gone), ticket))
    lines = ["# %s: part %s of %s, %s" % (ticket, row["part"], rec["id"], rec["title"]), ""]
    lines += daw_tickets.parts_table([row])
    shared = [c for c in rec.get("contracts") or []
              if row["part"] == c["owner"] or row["part"] in c["used"]]
    if shared:
        lines += ["", "## Contracts", ""] + daw_tickets.contracts_table(shared)
    why = [r for r in rec.get("reasons") or [] if r["about"] == row["part"]]
    if why:
        lines += ["", "## Reasons", ""] + daw_tickets.reasons_table(why)
    flow = rec.get("flow")
    if flow and flow["part"] == row["part"]:
        lines += ["", "## Flow", "", "%s carries the test of the whole flow, `%s`: it walks what "
                  "every part ships, and `daw whole %s` runs it once they are merged."
                  % (ticket, flow["test"], rec["id"])]
    lines += ["", "## Criteria"]
    for name in row["criteria"]:
        # Another clone pushed it: nothing in it may drive this terminal.
        lines += ["", "".join(c if c.isprintable() or c in "\n\t" else "?" for c in texts[name])]
    return "\n".join(lines) + "\n"


def main_notes(root, ticket, out=None, err=None):
    """`daw notes <ID><letter>`: exit 0 printed, or 2 with the reason."""
    out, err = out or sys.stdout, err or sys.stderr
    root = os.path.abspath(root)
    try:
        remote, ref = daw_tickets.registry(root)
        try:
            daw_tickets.fetch(root, remote, ref)
        except Failed as why:                # offline: what this clone fetched last
            print("daw notes: the registry could not be fetched (%s); reading the last copy "
                  "fetched here" % why, file=err)
        text = part_notes(root, ticket, ref)
    except (Failed, Invalid) as why:
        print("daw notes: %s" % why, file=err)
        return 2
    out.write(text)
    return 0
