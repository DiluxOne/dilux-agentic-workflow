#!/usr/bin/env python3
"""`daw list` (#108): every ticket of a workspace, one row per part, read from origin.

It only reads. The records come from the registry branch `daw/tickets`
(`daw_tickets`, the one reader of a record); each part's phase and owner come
from `daw/tickets/<ID>/state.json` on that part's ticket branch at origin
(`daw_lease`, the one reader of a branch, an owner, a heartbeat and a lease).
It adds no reader and no rule of its own:

- **The repository of a part** is the current repository when the part names
  it, else the sibling clone next to it, `<parent>/<name>`: never a clone made
  for the list. A name that is not one path segment is refused, and so is the
  clone of another repository when the part is written `owner/repo` (#293).
- **A part of a split ticket** (#156) is a ticket of its own: its row has its own
  ID (`FEAT-009a`), and the phase, the owner and the blockers of that ticket's
  branch. Its parent has no row.
- **The branch** is found with one `git ls-remote --heads origin` per
  repository and the matcher of ticket branches (`FEAT-1` never matches
  `FEAT-11`). No branch: the part's status from the record, no phase, no
  owner (not started, or merged). More than one: `unknown`, naming them.
- **The owner** is `owner.who` of the state at origin, with the time its
  lease runs out (`daw_lease.lease_expiry`), or `orphaned` when
  `daw_lease.orphaned` says so by this machine's clock. A heartbeat that
  cannot be read is `unknown`, never `orphaned`.
- **Blocked by** (#154): what each ticket waits on, as `daw_blockers`, the one
  place that knows, answers. It is asked through one object per listing, so
  nothing is asked twice; a ticket whose parts are all recorded `done` or
  `dropped` is finished and is not asked about.
- **Unknown**: a part whose repository, branch or state cannot be read is a
  row with the reason, never left out and never shown with a phase.

`--owner` and `--mine` filter on a recorded identity nobody checked: they are
for reading and grant nothing.

The clock, the process table and the host are parameters of `rows` with real
defaults, so the suite passes fakes.
"""
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_blockers  # noqa: E402
import daw_family  # noqa: E402
import daw_lease  # noqa: E402
import daw_state  # noqa: E402
import daw_tickets  # noqa: E402

UNKNOWN = "unknown"
COLUMNS = ("ID", "Title", "Tier", "Repository", "Phase", "Owner", "Status", "Parked",
           "Blocked by", "Reason")
_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")
_BROKEN = re.compile(r"^%s/([^/:]+)\.md\b" % re.escape(daw_tickets.FOLDER))


class Failed(Exception):
    """The list cannot be printed: the reason, for a person."""


def _c(text):
    return daw_lease._clean("" if text is None else text)


_OUTSIDE = 120


def _o(text):
    """A part of a reason that comes from outside (a path, a name, git's
    error): cleaned, and when long cut from its start, so its end stays. The
    words DAW writes around it are never cut."""
    text = daw_lease._clean("" if text is None else text, None)
    return text if len(text) <= _OUTSIDE else "..." + text[-(_OUTSIDE - 3):]


def _row(ticket, rec, repo, status):
    return {"id": _c(ticket), "title": _c(rec.get("title")), "tier": _c(rec.get("tier")),
            "repo": _c(repo), "phase": "", "owner": None, "orphaned": False,
            "status": _c(status), "parked": "", "blocked": None, "blocked_by": [],
            "unknown": None}


def _unknown(row, reason):
    row["phase"] = UNKNOWN
    row["unknown"] = daw_lease._clean(reason, None)    # its outside parts went through _o
    return row


def clone_of(root, repo):
    """(the local clone of the part's repository, None) or (None, the reason).
    A part written as a slug says whose repository it is, so a clone of another
    one of the same name is no clone of it; a bare name says nobody's."""
    name = (repo or "").rsplit("/", 1)[-1]
    if not _SEGMENT.match(name) or name in (".", ".."):
        return None, "`%s` is not a repository name DAW can look for next to this one" % _o(repo)
    try:
        if name == daw_tickets.repo_name(root):
            return root, None
        path = os.path.join(os.path.dirname(os.path.abspath(root)), name)
        if not is_clone(path):
            return None, "there is no clone of %s at %s to read it from" % (_o(repo), _o(path))
        if "/" in repo:
            daw_family.checked(path, repo)
        if not daw_lease.has_origin(path):
            return None, "the clone of %s at %s has no remote `origin`" % (_o(repo), _o(path))
    except daw_family.Refused as why:
        return None, str(why)                  # whole: its end is how to fix it
    except (daw_tickets.Failed, ask.CouldNotAsk) as why:
        return None, "whether there is a clone of %s to read it from is not known: %s" % (
            _o(repo), _o(why))
    return path, None


def is_clone(path):
    """Is `path` a repository of its own? Raises when git cannot say."""
    return os.path.isdir(path) and ask.git(path, "rev-parse", "--git-dir").yes


class _Repos:
    """One `ls-remote --heads` per repository, shared by all its rows."""

    def __init__(self, root, now, proc, host):
        self.root = root
        self.now, self.proc, self.host = now, proc, host
        self.seen = {}
        self.cfg = {}

    def settings(self, clone):
        """`tickets.*` of the part's repository, as `daw_lease` reads them."""
        if clone not in self.cfg:
            self.cfg[clone] = daw_lease.settings(clone)
        return self.cfg[clone]

    def heads(self, repo):
        """(clone, branch names, None) or (None, None, the reason)."""
        if repo not in self.seen:
            path, why = clone_of(self.root, repo)
            names = None
            if path is not None:
                try:
                    names = daw_lease.remote_heads(path)
                except ask.CouldNotAsk as could_not:
                    why = "origin of %s cannot be read: %s" % (_o(repo), _o(could_not))
                    path = None
            self.seen[repo] = (path, names, why)
        return self.seen[repo]


def _part(repos, ticket, rec, part):
    ticket = part.get("ticket", ticket)            # a part of a split is its own ticket (#156)
    row = _row(ticket, rec, part.get("repo"), part.get("status"))
    clone, names, why = repos.heads(part.get("repo"))
    if clone is None:
        return _unknown(row, why)
    found = daw_lease.matching_branches(names, ticket)
    if not found:
        return row                    # not started, or merged: no phase, no owner
    if len(found) > 1:
        return _unknown(row, "%d branches on origin name %s (%s): none is picked"
                        % (len(found), _o(ticket), _o(", ".join(sorted(found)))))
    try:
        tip = daw_lease.fetch_branch(clone, found[0])
        state = daw_lease.state_at(clone, tip, ticket) if tip else None
    except ask.CouldNotAsk as could_not:
        return _unknown(row, "origin's %s could not be read: %s" % (_o(found[0]), _o(could_not)))
    phase = state.get("phase") if state else None
    if not isinstance(phase, str) or not phase:
        return _unknown(row, "%s on origin has no readable %s/%s/%s"
                        % (_o(found[0]), daw_state.TICKETS, _o(ticket), daw_state.STATE_FILE))
    row["phase"] = _c(phase)
    holder = state.get("owner")
    if isinstance(holder, dict):
        _owner(repos, clone, ticket, holder, row)
    return row


def _owner(repos, clone, ticket, holder, row):
    """The owner column: who and when the lease runs out, or orphaned, or
    unknown when origin's heartbeat cannot be read."""
    row["owner"] = {"who": _c(holder.get("who")), "expires_at": None}
    try:
        hb_time = daw_lease.fetch_heartbeat(clone, ticket)[1]
        cfg = repos.settings(clone)
    except ask.CouldNotAsk as why:
        row["unknown"] = ("origin's heartbeat of %s could not be read, so whether its owner "
                          "is still working it is unknown: %s" % (_o(ticket), _o(why)))
        return
    lease, tolerance = cfg["lease-minutes"], cfg["clock-tolerance-minutes"]
    expiry = daw_lease.lease_expiry(holder, hb_time, lease, tolerance)
    row["owner"]["expires_at"] = daw_lease.iso(expiry) if expiry is not None else None
    row["orphaned"] = daw_lease.orphaned(holder, hb_time, repos.now(), repos.proc, repos.host,
                                         lease, tolerance) is not None


def _waits(asker, records, listed):
    """Each row's `blocked`, the state of `daw_blockers`' verdict on its ticket
    (None: a finished ticket, not asked about), and `blocked_by`: each blocker,
    then what is wrong with the ticket's links themselves, with no `id`."""
    for row in listed:
        part = daw_tickets.part_in(row["id"], records.get)       # a ticket of its own (#156)
        parts = [part[1]] if part else records[row["id"]].get("parts") or []
        if all(p["status"] == "done" or daw_tickets.is_dropped(p) for p in parts):
            continue
        verdict = asker.blocked(row["id"])
        row["blocked"] = verdict["state"]
        row["blocked_by"] = verdict["blockers"] + [
            dict(note, id=None, remove=None) for note in verdict["notes"]]


def _records(root, own=False):
    """(records by ID, broken rows, why each is broken) of the registry `root` reads: with `own`,
    origin's own `daw/tickets`, whatever family `root` names."""
    try:
        if own:
            tip = daw_tickets.fetch(root, "origin", "refs/remotes/origin/" + daw_tickets.BRANCH)
        else:
            tip = daw_tickets.fetch(root)
    except daw_tickets.Failed as why:
        raise Failed(str(why))
    broken = []
    try:
        records = daw_tickets.load_all(root, tip, broken)
    except (daw_tickets.Failed, daw_tickets.Invalid) as why:
        raise Failed(str(why))
    bad = []
    for reason in broken:
        m = _BROKEN.match(reason)
        bad.append(_unknown(_row(m.group(1) if m else "?", {}, "", ""),
                            "the record breaks its schema: %s" % _o(reason)))
    return records, bad, broken


def rows(root, now=None, proc=None, host=None, own=False):
    """Every part of every record of the registry `root` reads, as rows.
    Raises `Failed` when the registry cannot be read."""
    root = os.path.abspath(root)
    records, out, broken = _records(root, own)
    repos = _Repos(root, now or daw_lease.real_clock, proc or daw_lease.ProcessTable(),
                   host or daw_lease.here())
    listed = []
    for ticket in sorted(records):
        rec = records[ticket]
        for part in rec.get("parts") or []:
            listed.append(_part(repos, ticket, rec, part))
    asker = daw_blockers.Asker(root, own=own, repos=repos)
    asker.take(records, broken)
    _waits(asker, records, listed)
    return listed + out


_FIX = ("clone it there, or give its path (an entry is a local clone; a forge's "
        "owner/repo is not accepted yet)")


def entry_clone(root, entry):
    """(the clone `--repos` names by `entry`, None) or (None, the reason and its
    fix). A bare name is the sibling of `root`, as a part's repository is;
    anything else is a path. Nothing is cloned."""
    entry = entry.strip()
    bare = _SEGMENT.match(entry) and entry not in (".", "..")
    try:
        if bare and entry == daw_tickets.repo_name(root):
            return root, None
        if bare:
            path = os.path.join(os.path.dirname(os.path.abspath(root)), entry)
        else:
            path = os.path.abspath(os.path.expanduser(entry))
        if not is_clone(path):
            return None, "there is no clone of %s at %s: %s" % (_o(entry), _o(path), _FIX)
        if not daw_lease.has_origin(path):
            return None, "the clone of %s at %s has no remote `origin`" % (_o(entry), _o(path))
    except (daw_tickets.Failed, ask.CouldNotAsk) as why:
        return None, "whether there is a clone of %s is not known: %s" % (_o(entry), _o(why))
    return path, None


def rows_of_repos(root, entries, now=None, proc=None, host=None):
    """`--repos`: the rows of each entry's own registry, one after another. An
    entry with no clone, or whose registry cannot be read, is one `unknown`
    row naming it; it never stops the others. It writes nothing."""
    listed = []
    for entry in entries:
        path, why = entry_clone(root, entry)
        if path is not None:
            try:
                listed += rows(path, now=now, proc=proc, host=host, own=True)
                continue
            except Failed as failed:
                why = "the registry of %s cannot be read: %s" % (_o(entry), _o(failed))
        listed.append(_unknown(_row("", {}, entry, ""), why))
    return listed


def _cell(row, key):
    if key == "owner":
        return owner_cell(row)
    if key == "unknown":
        return row["unknown"] or ""
    if key == "blocked_by":
        return blocked_cell(row)
    return row[key]


def _still(row):
    """What still holds the row's ticket: every blocker that is not `clear`."""
    return [b for b in row["blocked_by"] if b["state"] != daw_blockers.CLEAR]


def blocked_cell(row):
    """The tickets it waits on, by ID; one that was dropped with the command
    that removes the link, and what is `unknown` or `refused` with its reason."""
    cells = []
    for b in _still(row):
        if b["state"] == daw_blockers.DROPPED:
            cells.append("%s (dropped%s)" % (b["id"], "; a person removes the link with: %s"
                                             % b["remove"] if b["remove"] else ""))
        elif b["state"] == daw_blockers.BLOCKED:
            cells.append(b["id"])
        else:
            cells.append("%s%s: %s" % (b["id"] + " " if b["id"] else "", b["state"], b["reason"]))
    return daw_lease._clean("; ".join(cells), None)


_WHO = re.compile(r"(.*?)\s*<([^<>]*)>$")


def identity(who):
    """(name, email) of a recorded `Name <email>`; the email empty without one."""
    m = _WHO.match((who or "").strip())
    return (m.group(1), m.group(2).strip()) if m else ((who or "").strip(), "")


def owned_by(row, wanted):
    """Does the row's owner answer to `wanted`: its whole name, its whole email
    or the email's part before the `@`, ignoring case. Never a substring, and
    never an empty or unknown owner. A filter on a recorded identity: it
    grants nothing."""
    holder = row["owner"]
    wanted = (wanted or "").strip().lower()
    if holder is None or row["unknown"] or not wanted:
        return False
    name, email = identity(holder["who"])
    return wanted in {name.lower(), email.lower(), email.split("@", 1)[0].lower()} - {""}


def mine(row, email):
    """Is the row's owner's email `email`, ignoring case."""
    holder = row["owner"]
    if holder is None or row["unknown"] or not email:
        return False
    return identity(holder["who"])[1].lower() == email.strip().lower()


def filter_rows(listed, owner=None, email=None, phase=None, status=None, tier=None,
                blocked=False, blocked_by=None):
    """The rows every filter given keeps: `phase`, `status` and `tier` exact,
    ignoring case; `owner` by `owned_by`; `email` (`--mine`) by `mine`;
    `blocked` the tickets that are not `clear`, those that could not be judged
    included; `blocked_by` those that still wait on that ticket."""
    exact = (("phase", phase), ("status", status), ("tier", tier))
    kept = []
    for row in listed:
        if any(want is not None and row[key].lower() != want.strip().lower()
               for key, want in exact):
            continue
        if owner is not None and not owned_by(row, owner):
            continue
        if email is not None and not mine(row, email):
            continue
        if blocked and not _still(row):
            continue
        if blocked_by is not None and blocked_by.strip().lower() not in {
                b["id"].lower() for b in _still(row) if b["id"]}:
            continue
        kept.append(row)
    return kept


def owner_cell(row):
    """`who (until <expiry>)`, `orphaned`, `unknown`, or empty."""
    holder = row["owner"]
    if holder is None:
        return ""
    if row["orphaned"]:
        return "orphaned"
    if holder["expires_at"] is None:
        return UNKNOWN
    return "%s (until %s)" % (holder["who"], holder["expires_at"])


def render_table(listed):
    keys = ("id", "title", "tier", "repo", "phase", "owner", "status", "parked",
            "blocked_by", "unknown")
    table = [list(COLUMNS)] + [[_cell(r, k) for k in keys] for r in listed]
    widths = [max(len(line[i]) for line in table) for i in range(len(keys))]
    fmt = lambda line: " | ".join(c.ljust(w) for c, w in zip(line, widths)).rstrip()
    lines = [fmt(table[0]), "-+-".join("-" * w for w in widths)]
    lines += [fmt(line) for line in table[1:]]
    return "\n".join(lines) + "\n"


def main(args, out=None, err=None):
    """`daw list`: 0 = printed (unknown rows included) · 2 = nothing to print."""
    out = out or sys.stdout
    err = err or sys.stderr
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    email = None
    if args.mine:
        try:
            email = ask.git(root, "config", "user.email", no=(1,)).line
        except ask.CouldNotAsk as why:
            print("daw list: --mine compares each owner with your email, and %s" % why, file=err)
            return 2
        if not email:
            print("daw list: --mine compares each owner with `git config user.email`, and "
                  "this repository has none: set it, or use --owner.", file=err)
            return 2
    entries = [e for e in (args.repos or "").split(",") if e.strip()]
    if args.repos is not None and not entries:
        # An empty `--repos` used to list this registry instead, as if it had
        # not been given: a view of the wrong repositories, with no word of it.
        print("daw list: --repos \"%s\" names no repository: give it A,B,C, or leave it out "
              "for this workspace's registry." % _o(args.repos), file=err)
        return 2
    try:
        listed = rows_of_repos(root, entries) if entries else rows(root)
    except Failed as why:
        print("daw list: %s" % why, file=err)
        return 2
    listed = filter_rows(listed, owner=args.owner, email=email, phase=args.phase,
                         status=args.status, tier=args.tier, blocked=args.blocked,
                         blocked_by=args.blocked_by)
    if args.json:
        out.write(json.dumps(listed, indent=2) + "\n")
    else:
        out.write(render_table(listed))
    return 0
