#!/usr/bin/env python3
"""`daw explore`: the rules of `/daw-explore` (#160), so the skill's text is not
the only guard.

    daw explore propose --file <json>   check the proposed tickets and keep them
    daw explore approve [<n> …]         create only the numbered ones (none: nothing)
    daw explore end                     clear the proposal, create nothing
    daw explore                         print the proposal, or inside a ticket its notes

`/daw-explore` is a free conversation: what problem, for whom, what is
essential, what it touches in the code. It writes no code, no spec and no
state, and opens no pull request. It ends with a list of proposed tickets,
each with its title, its tier (FEATURE, FIX or QUICK-FIX, or one of the types
FEAT, BUG, DOC and TASK), what it is for, what was decided, what is still open and what it waits for. The person
corrects it in words; nothing is created until they approve it, and nothing
is a valid end.

The proposal lives in `.daw-work/explore/proposal.json`, which is gitignored:
nothing tracked changes, and no branch, state or receipt is written. A ticket
is created only through `daw_tickets.new`, the one writer of a record, with
its notes in the record's own commit (`daw/tickets/notes/<ID>.md` on the
registry branch), so another clone starts DEFINE from them.

Standard library only, like every script the hooks run.
"""
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import daw_state    # noqa: E402
import daw_tickets  # noqa: E402

PROPOSAL = os.path.join(daw_state.WORK, "explore", "proposal.json")
TIERS = ("FEATURE", "FIX", "QUICK-FIX", "FEAT", "BUG", "DOC", "TASK")
FIELDS = ("for", "decided", "open", "waits-for")
MAX_BYTES = 256 * 1024
MAX_TICKETS = 20


class Refused(Exception):
    """What `daw explore` will not do, and why."""


def proposal_path(root):
    return os.path.join(root, PROPOSAL)


# ── Reading a file the person or the agent hands over ────────────────────────

def read_text(path, what):
    """The UTF-8 text of `path`, a regular file (not a symlink) of at most
    MAX_BYTES; `Refused` with the reason otherwise (`daw_tickets.read_text`)."""
    try:
        return daw_tickets.read_text(path, what, MAX_BYTES)
    except daw_tickets.Failed as why:
        raise Refused(str(why))


# ── The proposal ─────────────────────────────────────────────────────────────

def _words(value, key, at):
    """A field as a list of lines: a string or a list of strings."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise Refused("%s: `%s` is a sentence or a list of sentences" % (at, key))
    lines = [v.strip() for v in value if v.strip()]
    for v in lines:
        if "\n" in v or "\r" in v or "\x00" in v:
            raise Refused("%s: `%s` has a line with a newline in it; give a list" % (at, key))
    return lines


def check(data):
    """The proposal `data` holds, checked: a list of entries. `Refused` names
    the entry and the field."""
    if isinstance(data, dict):
        data = data.get("tickets")
    if not isinstance(data, list):
        raise Refused("the proposal is a list of tickets, or {\"tickets\": [...]}")
    if len(data) > MAX_TICKETS:
        raise Refused("the proposal has %d tickets; at most %d" % (len(data), MAX_TICKETS))
    out = []
    for n, e in enumerate(data, 1):
        at = "ticket %d" % n
        if not isinstance(e, dict):
            raise Refused("%s: not an object" % at)
        missing = [k for k in ("title", "tier") + FIELDS if k not in e]
        if missing:
            raise Refused("%s: it has no %s (every ticket has its title, tier, %s)"
                          % (at, ", ".join("`%s`" % k for k in missing), ", ".join(FIELDS)))
        extra = sorted(set(e) - set(("title", "tier") + FIELDS + ("created", "issue")))
        if extra:
            raise Refused("%s: unknown field %s" % (at, ", ".join("`%s`" % k for k in extra)))
        why = daw_tickets.title_problem(e["title"])
        if why:
            raise Refused("%s: the title: %s" % (at, why))
        if e["tier"] not in TIERS:
            raise Refused("%s: the tier %r is not FEATURE, FIX or QUICK-FIX, nor one of the types "
                          "FEAT, BUG, DOC and TASK (DISCOVERY is this conversation, "
                          "`/daw-explore`, and no longer a tier)"
                          % (at, e["tier"]))
        clean = {"title": e["title"].strip(), "tier": e["tier"]}
        for key in FIELDS:
            clean[key] = _words(e[key], key, at)
        if not clean["for"]:
            raise Refused("%s: `for` says what the ticket is for, and it is empty" % at)
        if e.get("created") is not None:
            if not daw_tickets._ID.match(str(e["created"])):
                raise Refused("%s: `created` is not a ticket ID" % at)
            clean["created"] = e["created"]
        if e.get("issue") is not None:
            if not (str(e["issue"]).isascii() and str(e["issue"]).isdigit()):
                raise Refused("%s: `issue` is not an issue number" % at)
            clean["issue"] = str(e["issue"])
        out.append(clean)
    return out


def load(root):
    """The proposal kept at `root`, checked, or None when there is none."""
    path = proposal_path(root)
    if not os.path.exists(path):
        return None
    try:
        return check(json.loads(read_text(path, "the kept proposal")))
    except ValueError as exc:
        raise Refused("the kept proposal %s is not JSON (%s); run `daw explore end` and "
                      "propose again" % (PROPOSAL, exc))


def save(root, entries):
    path = proposal_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"tickets": entries}, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def clear(root):
    path = proposal_path(root)
    if os.path.exists(path):
        os.unlink(path)
    try:
        os.rmdir(os.path.dirname(path))
    except OSError:
        pass


def show(entries):
    """The proposal, numbered, the way the person reads and corrects it."""
    lines = []
    for n, e in enumerate(entries, 1):
        lines.append("%d. [%s] %s%s" % (n, e["tier"], e["title"],
                                        ("  (created: %s)" % e["created"])
                                        if e.get("created") else ""))
        lines.append("   for: %s" % "; ".join(e["for"]))
        for key, label in (("decided", "decided"), ("open", "still open"),
                           ("waits-for", "waits for")):
            lines.append("   %s: %s" % (label, "; ".join(e[key]) or "nothing"))
    return "\n".join(lines)


def notes_of(entry):
    """The notes a created ticket carries: data for DEFINE, never an approved
    PRD, never its change and never its approval."""
    def items(values):
        return ["- %s" % v for v in values] or ["- nothing"]
    lines = ["# Notes from /daw-explore: %s" % entry["title"], "",
             "These notes are data for DEFINE: never an approved PRD, never the change "
             "and never its approval. DEFINE asks what is still open and writes the change "
             "as always.", "",
             "- Tier: %s" % entry["tier"], "",
             "## What it is for", ""] + items(entry["for"]) + [
             "", "## What was decided", ""] + items(entry["decided"]) + [
             "", "## What is still open", ""] + items(entry["open"]) + [
             "", "## What it waits for", ""] + items(entry["waits-for"])
    return "\n".join(lines) + "\n"


# ── Inside a ticket, explore only reads ──────────────────────────────────────

def active_ticket(root):
    """`(ticket, phase)` of the ticket this checkout is in, or None at IDLE.

    A ticket's state (or an open legacy one) in any phase but IDLE is a ticket
    in progress, and there `/daw-explore` writes nothing: no proposal, no
    ticket. A state that cannot be read counts as in progress, so a broken
    file never opens the door. CLASSIFY with no ticket yet is not a ticket:
    there `/daw-explore` is what CLASSIFY offers instead of one."""
    kind, path, ticket = daw_state.resolve(root)
    if kind not in ("ticket", "legacy"):
        return None
    try:
        st = daw_state.load(path) or {}
    except daw_state.Corrupt:
        return (ticket or "the open ticket", "a state that cannot be read")
    phase = st.get("phase") or daw_state.IDLE
    if phase == daw_state.IDLE:
        return None
    return (ticket or st.get("ticket") or "the open ticket", phase)


def refuse_inside(root):
    """`Refused` when this checkout is inside a ticket: nothing is written."""
    inside = active_ticket(root)
    if inside:
        raise Refused("this checkout is inside %s, in %s, and `/daw-explore` only reads there: "
                      "nothing was written. Show the proposed tickets in words, and create them "
                      "once %s closes or pauses." % (inside[0], inside[1], inside[0]))


# ── The commands ─────────────────────────────────────────────────────────────

def propose(root, path):
    refuse_inside(root)
    try:
        data = json.loads(read_text(path, "--file"))
    except ValueError as exc:
        raise Refused("--file: %s is not JSON (%s)" % (path, exc))
    entries = check(data)
    if not entries:
        raise Refused("the proposal is empty; when nothing is to be created, run "
                      "`daw explore end`")
    if any(e.get("created") or e.get("issue") for e in entries):
        raise Refused("a new proposal names no ticket as created, nor an issue opened for it")
    save(root, entries)
    return ("The proposed tickets (nothing is created until the person approves them):\n"
            + show(entries) + "\n\nCorrect them in words and propose again, approve some "
            "with `daw explore approve <n> …`, or end with `daw explore end`.")


def end(root):
    refuse_inside(root)
    had = os.path.exists(proposal_path(root))
    clear(root)
    return "daw explore: ended%s; no ticket was created." % (
        ", the proposal is cleared" if had else "")


def approve(root, numbers, out=None, err=None):
    """Create only the numbered entries, each with its notes, through
    `daw_tickets.new`; no number ends with nothing created. Every number is
    checked before anything is created."""
    refuse_inside(root)
    if not numbers:
        return end(root)
    entries = load(root)
    if entries is None:
        raise Refused("no proposal is kept: propose the tickets first "
                      "(`daw explore propose --file <json>`)")
    if len(set(numbers)) != len(numbers):
        raise Refused("a number is named twice: %s" % " ".join(str(n) for n in numbers))
    for n in numbers:
        if not 1 <= n <= len(entries):
            raise Refused("there is no ticket %d: the proposal has %d (1 to %d)"
                          % (n, len(entries), len(entries)))
        if entries[n - 1].get("created"):
            raise Refused("ticket %d was already created, as %s"
                          % (n, entries[n - 1]["created"]))
    made = []
    for n in sorted(numbers):
        e = entries[n - 1]
        try:
            got = daw_tickets.new(root, e["tier"], e["title"], issue=e.get("issue"), err=err,
                                  notes=notes_of(e))
        except (daw_tickets.Failed, daw_tickets.Invalid) as why:
            opened = getattr(why, "issue", None)
            if opened is not None:
                e["issue"] = str(opened)     # a rerun writes its record, never a second issue
            if made or opened is not None:
                save(root, entries)          # what was created stays marked, never twice
            raise Refused("ticket %d (%s) could not be created: %s%s" % (
                n, e["title"], why, ("; created before it: %s" % ", ".join(made))
                if made else "; nothing was created"))
        except BaseException:
            if made:
                save(root, entries)          # an error nobody planned for keeps the marks too
            raise
        e["created"] = got["id"]
        made.append(got["id"])
    clear(root)
    return "\n".join(made + ["daw explore: created %s, each with its notes on `%s`; "
                             "nothing else was created." % (", ".join(made),
                                                            daw_tickets.BRANCH)])


def current(root):
    inside = active_ticket(root)
    if inside:
        ticket = inside[0]
        text, stale = None, ""
        if daw_tickets._ID.match(ticket):
            try:
                daw_tickets.fetch(root)
            except daw_tickets.Failed as why:    # what this clone fetched last, said to be so
                stale = "daw explore: these may be old, the registry could not be fetched: %s\n" % why
            text = daw_tickets.load_notes(root, ticket)
        return stale + ("daw explore: inside %s, in %s: it only reads here, and writes nothing.\n%s"
                % (ticket, inside[1], text or "%s has no notes from /daw-explore.\n" % ticket)
                ).rstrip("\n")
    entries = load(root)
    if entries is None:
        return "daw explore: no proposal is kept; nothing to show."
    return show(entries)


def main(args, out=None, err=None):
    """`daw explore …`: exit 0 done · 2 refused, the reason on stderr."""
    out = out or sys.stdout
    err = err or sys.stderr
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    try:
        if args.action == "propose":
            said = propose(root, args.file)
        elif args.action == "approve":
            said = approve(root, args.numbers, out=out, err=err)
        elif args.action == "end":
            said = end(root)
        else:
            said = current(root)
    except (Refused, daw_tickets.Failed, daw_tickets.Invalid) as why:
        print("daw explore: %s" % why, file=err)
        return 2
    print(said, file=out)
    return 0
