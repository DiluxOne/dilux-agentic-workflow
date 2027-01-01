#!/usr/bin/env python3
"""Whether a ticket waits on another ticket (#154): every rule of it, in one place.

`blocked(root, ticket)` answers, and nothing else does: `transition.py`,
`daw run` and `daw list` call it and add no rule of their own. Its verdict is

    {"ticket", "state", "blockers": [{"id", "state", "reason", "remove"}],
     "notes": [{"state", "reason"}], "reasons"}

- **state** is `clear`, `blocked`, `unknown` or `refused`, and only `clear`
  lets an unattended session go on. When several apply the order is `refused`,
  `blocked`, `unknown`, `clear`, and `reasons` lists them all.
- **blockers** are the tickets it was told to wait on, each with its own state
  (those four, or `dropped`), why, and the command that removes the link (None
  for a part another part depends on: no command takes that out).
- **notes** are what is wrong with the ticket itself and no one blocker: its
  links are a cycle, or could not be read.

Nothing is stored, so an `unknown` is asked again at the next call.

**Where the links are.** Under `tickets.id-source: counter`, in the header of
the ticket's record, `- Blocked by: FEAT-001, FEAT-003`, written by `daw block`
and taken out by `daw unblock`. Under `issue`, in the forge's own relation:
"blocked by" on GitHub, predecessor on Azure DevOps (`forge.issue_blockers`).
The other source is never read nor merged with it: a record that carries the
field under `issue` is refused, and DAW never writes a relation on the forge.

**When a blocker stops blocking.** Two things hold: every part of it is
`dropped` or merged, as the forge says (`forge.merged_pr_for`), whatever the
row says; and it is closed. Under `issue`, its issue is closed on the forge.
Under `counter`, origin has no branch of it, or its state there is in CLOSEOUT
with nobody owning it (what the closeout's release pushes) or in IDLE by an
edge that is not a pause. A blocker whose parts are all `dropped`, or whose
issue was closed as not planned, keeps blocking, and a person removes the link.

**A part of a split ticket** (#156, `FEAT-009a`) has no record of its own: it
waits on what its parent waits on, and on each part its row depends on, until
the forge names that part's own merge. A ticket that waits on a parent split by
part waits for the merge and the end of every part that was not dropped, each
under its own ID; the parent's branch, paused for good, is not asked.

**Refused**: a blocker with no record, a ticket that waits on itself, and a
cycle, which is named. The same rules hold when `daw block` writes a link,
judged on the registry's tip that the write lands on, and when the function
reads one, wherever it is.

What cannot be read (the registry, a clone, origin, the forge) is `unknown`
with the reason, never `clear`.

Standard library only, like every script the hooks run.
"""
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_lease  # noqa: E402
import daw_state  # noqa: E402
import daw_tickets  # noqa: E402

CLEAR, BLOCKED, UNKNOWN, REFUSED = "clear", "blocked", "unknown", "refused"
DROPPED = "dropped"                  # a blocker's own state: it blocks, with its own reason
# The verdict's state is the first of these that any of its reasons has.
_ORDER = (REFUSED, BLOCKED, UNKNOWN)
_BROKEN = re.compile(r"^%s/([^/:]+)\.md\b" % re.escape(daw_tickets.FOLDER))
_OUTSIDE = 600                       # a question, why it failed, and how to go on


def _o(text):
    """Text from outside (origin, the forge, git), safe to print, and cut."""
    return daw_lease._clean("" if text is None else text, _OUTSIDE)


def _said(state, reason):
    return {"state": state, "reason": reason}


def _verdict(ticket, blockers=(), notes=()):
    """The verdict over `blockers` and the reasons of the ticket itself, `notes`."""
    blockers, notes = list(blockers), list(notes)
    said = notes + [b for b in blockers if b["state"] != CLEAR]
    states = {BLOCKED if s["state"] == DROPPED else s["state"] for s in said}
    return {"ticket": ticket, "blockers": blockers, "notes": notes,
            "reasons": [s["reason"] for s in said],
            "state": next((s for s in _ORDER if s in states), CLEAR)}


def lines(verdict):
    """The verdict as sentences for a person, one per reason, each with the
    command that removes its link."""
    out = ["%s: %s" % (verdict["ticket"], note["reason"]) for note in verdict["notes"]]
    for b in waiting(verdict):
        out.append("%s waits on %s (%s): %s.%s"
                   % (verdict["ticket"], b["id"], b["state"], b["reason"],
                      " A person removes the link with: %s" % b["remove"] if b["remove"] else ""))
    return out


def waiting(verdict):
    """The blockers that are not clear."""
    return [b for b in verdict["blockers"] if b["state"] != CLEAR]


def issue_number(ticket):
    """The number of a ticket's issue under `issue`: the one of its ID."""
    return int(ticket.rsplit("-", 1)[-1])


def cycle_reason(cycle):
    return "the links are a cycle, `%s`: none of these tickets could start" % " -> ".join(cycle)


def unblock_command(ticket, by):
    return "daw unblock %s --by %s" % (ticket, by)


# What the forge says of one repository, issue or work item, which is no word on
# the next one: it is not there, or its answer has another shape. Any other
# failure (no CLI, no login, no network) is the forge's own.
_ONE = re.compile(r"HTTP 404|Could not resolve to|TF401232|TF401019|TF200016|\banswered\b"
                  r"|is not owner/repo|cannot be handed to az")


class Asker:
    """Answers `blocked` for the tickets of one registry, and keeps what it
    read (the records, each repository's branches, each issue and pull request
    asked about) for as long as it lives: one command, never longer. A forge
    that failed once is not waited for again: the rest get the same reason."""

    def __init__(self, root, env=None, own=False, repos=None):
        """`own`: `root`'s own registry and issues, whatever family it is of
        (`daw list --repos`). `repos`: what the caller already read of each
        repository's branches (`daw_list._Repos`)."""
        self.root = os.path.abspath(root)
        self.env, self.own = env, own
        self.records = self.broken = None
        self._repos = repos
        self._source = None                   # `_id_source`'s answer, once it was asked
        self._down = None                     # why the forge does not answer, once it did not
        self._verdicts, self._merged, self._items, self._links = {}, {}, {}, {}

    def blocked(self, ticket):
        if ticket not in self._verdicts:
            try:
                got = self._judge(ticket)
            except Exception as exc:          # noqa: BLE001 — not known is never `clear`
                got = _verdict(ticket, notes=[_said(UNKNOWN, "what blocks it could not be read "
                                                    "(%s: %s)" % (type(exc).__name__, _o(exc)))])
            self._verdicts[ticket] = got
        return self._verdicts[ticket]

    # ── The registry ─────────────────────────────────────────────────────────

    def _load(self):
        """The registry's records, fetched once: `records` by ID, and `broken`,
        why each record that breaks its schema does. Raises `daw_tickets.Failed`."""
        if self.records is not None:
            return
        remote, ref = daw_tickets.registry(self.root)
        records, broken = {}, []
        if self._has_registry(remote, ref):
            tip = daw_tickets.fetch(self.root, remote, ref)
            records = daw_tickets.load_all(self.root, tip, broken)
        self.take(records, broken)

    def take(self, records, broken):
        """The registry as somebody else already read it (`daw list`)."""
        self.records, self.broken = records, {}
        for reason in broken:
            m = _BROKEN.match(reason)
            if m:
                self.broken[m.group(1)] = reason

    def _has_registry(self, remote, ref):
        """False only for a repository with no `origin` that never fetched a
        registry: it has none, and so no link."""
        return (remote != daw_lease.REMOTE or daw_lease.has_origin(self.root)
                or ask.commit(self.root, ref) is not None)

    def _id_source(self):
        """(where the links are, None) or (None, why it could not be read),
        asked once: in a family it is the workspace's setting, which may have
        to be read from the forge."""
        if self._source is None:
            try:
                self._source = daw_tickets.id_source(self.root), None
            except daw_tickets.Failed as why:
                self._source = None, str(why) or "no reason was given"
        return self._source

    # ── The question ─────────────────────────────────────────────────────────

    def _judge(self, ticket):
        named = ticket if isinstance(ticket, str) else ""
        part = daw_tickets.PART_ID.match(named)
        if not part and not daw_tickets._ID.match(named):
            return _verdict(ticket)           # born in no registry: it has no record
        try:
            self._load()
        except (daw_tickets.Failed, daw_tickets.Invalid, ask.CouldNotAsk) as why:
            return _verdict(ticket, notes=[_said(
                UNKNOWN, "the ticket registry could not be read, so what blocks it is not "
                "known: %s" % _o(why))])
        born = part.group(1) if part else ticket
        if born in self.broken:
            return _verdict(ticket, notes=[_said(
                REFUSED, "its record breaks its schema, so what blocks it cannot be read: %s"
                % _o(self.broken[born]))])
        if part:
            return self._of_part(ticket, daw_tickets.part_in(ticket, self.records.get))
        rec = self.records.get(ticket)
        if rec is None or not (rec.get("blocked-by") or rec.get("issue")):
            return _verdict(ticket)           # no field and no issue: no source has a link
        source, why = self._id_source()
        if why:
            return _verdict(ticket, notes=[_said(
                UNKNOWN, "`tickets.id-source` could not be read, so where its links are is not "
                "known: %s" % _o(why))])
        if source == "issue":
            return self._by_issue(ticket, rec)
        return self._by_record(ticket, rec)

    def _of_part(self, ticket, found):
        """A part's verdict: what its parent waits on, then each part it depends on."""
        if found is None:
            return _verdict(ticket)           # a part of no record: nothing says what it waits on
        rec, row = found
        parent = self.blocked(rec["id"])
        return _verdict(ticket, parent["blockers"] + [
            dict(self._before(dep, ticket), id=dep["ticket"], remove=None)
            for dep in rec["parts"] if dep["part"] in row["depends"]], parent["notes"])

    def _before(self, dep, ticket):
        """The state of `dep`, a part `ticket` depends on: its own merge, whatever its row says."""
        if daw_tickets.is_dropped(dep):
            return _said(DROPPED, "%s was dropped, and the record still makes %s depend on it: a "
                         "person corrects its `Depends on`" % (dep["ticket"], ticket))
        merged, why = self._merge(dep["ticket"], dep["repo"])
        if merged:
            return _said(CLEAR, "%s is merged" % dep["ticket"])
        return _said(BLOCKED if merged is False else UNKNOWN, why)

    def _by_record(self, ticket, rec):
        """`counter`: the links are the record's own."""
        blockers = [dict(self._linked(ticket, by), id=by, remove=unblock_command(ticket, by))
                    for by in rec.get("blocked-by") or []]
        cycle = self.cycle(ticket)
        return _verdict(ticket, blockers, [_said(REFUSED, "%s. Take one of its links out: %s" % (
            cycle_reason(cycle), unblock_command(*cycle[:2])))] if cycle else [])

    def wrong(self, ticket, by):
        """Why no link may say that `ticket` waits on `by`, or None: `by` is
        the ticket itself, or has no record that can be read."""
        if by == ticket:
            return "%s is blocked by itself, so it could never start" % ticket
        if by in self.broken:
            return ("%s is blocked by %s, whose record breaks its schema: %s"
                    % (ticket, by, _o(self.broken[by])))
        if by not in self.records:
            return ("%s is blocked by %s, which has no record on `%s`"
                    % (ticket, by, daw_tickets.BRANCH))
        return None

    def cycle(self, ticket):
        """The cycle `ticket`'s links lead to in the registry, or None. A link
        to itself is `wrong`'s to say."""
        return daw_tickets.cycle_in(
            lambda t: [by for by in (self.records.get(t) or {}).get("blocked-by") or []
                       if by != t], [ticket])

    def _by_issue(self, ticket, rec):
        """`issue`: the links are the forge's relation of the ticket's issue,
        and nothing the record says."""
        stray = rec.get("blocked-by")
        if stray:
            return _verdict(ticket, [dict(_said(
                REFUSED, "the record of %s carries `Blocked by: %s`, and under "
                "`tickets.id-source: issue` the links are the forge's: the field has to come out"
                % (ticket, by)), id=by, remove=unblock_command(ticket, by)) for by in stray])
        links, why = self._relation(ticket)
        if links is None:
            return _verdict(ticket, notes=[_said(
                UNKNOWN, "the forge could not say what blocks its issue: %s" % _o(why))])
        blockers = [dict(self._issue_state(ticket, link), remove=self._remove(ticket, link),
                         id=self._born_from(link) or _o(link["url"])) for link in links]
        notes = []
        cycle = daw_tickets.cycle_in(lambda t: self._open_blockers(t, notes), [ticket])
        if cycle:
            first = next(l for l in self._relation(cycle[0])[0]
                         if self._born_from(l) == cycle[1])
            notes.append(_said(REFUSED, "%s. Take one of its links out: %s"
                               % (cycle_reason(cycle), self._remove(cycle[0], first))))
        return _verdict(ticket, blockers, notes)

    def _relation(self, ticket):
        """(the issues that block `ticket`'s, None) or (None, why), asked once."""
        import forge
        if ticket not in self._links:
            try:
                home = self._home()
            except daw_tickets.Failed as why:
                return None, str(why)
            if self._down:
                return None, self._down
            self._links[ticket] = links, why = forge.issue_blockers(
                home, issue_number(ticket), self.records[ticket].get("issue"), env=self.env,
                seen=self._items)
            if links is None:
                self._failed(why)
        return self._links[ticket]

    def _home(self):
        """The repository whose forge numbers the issues."""
        return self.root if self.own else daw_tickets.issue_home(self.root)

    def _failed(self, why):
        """Keep `why` for whatever is asked next, unless it is of one thing alone."""
        if not _ONE.search(why):
            self._down = why

    def _open_blockers(self, ticket, notes):
        """The tickets `ticket`'s issue waits on that are still open: the walk
        that finds a cycle goes on through these. A closed one ends it, and so
        does one whose record cannot be read, which `wrong` refuses."""
        links, why = self._relation(ticket)
        if links is None:
            notes.append(_said(UNKNOWN, "whether the links are a cycle is not known: the forge "
                               "could not say what blocks %s: %s" % (ticket, _o(why))))
        found = [self._born_from(link) for link in links or [] if link["state"] == "open"]
        return [by for by in found if by in self.records and by != ticket]

    def _remove(self, ticket, link):
        """The forge's command that takes `link` out of `ticket`'s issue."""
        import forge
        return forge.link_commands(self._home(), issue_number(ticket), link["number"],
                                   self.records[ticket].get("issue"), link["id"])[1]

    def _born_from(self, link):
        """The ticket whose issue `link` is, its record readable or not, or None."""
        known = sorted(set(self.records) | set(self.broken))
        return None if link["elsewhere"] else next(
            (t for t in known if daw_tickets._ID.match(t) and issue_number(t) == link["number"]),
            None)

    def _issue_state(self, ticket, link):
        """The state of the blocker one issue of the relation is."""
        url, by = _o(link["url"]), self._born_from(link)
        if link["elsewhere"]:
            return _said(REFUSED, "its issue is blocked by %s, of another repository: a ticket "
                         "waits only on tickets of its own registry" % url)
        if by is None:
            return _said(REFUSED, "its issue is blocked by %s, which has no ticket record here"
                         % url)
        wrong = self.wrong(ticket, by)
        if wrong:
            return _said(REFUSED, wrong)
        parts = self._live_parts(by)
        if link["state"] == "dropped" or not parts:
            return self._dropped(by)
        if link["state"] == "open":
            return _said(BLOCKED, "%s is not closed: its issue %s is in state `%s`"
                         % (by, url, _o(link["said"])))
        if daw_tickets.by_part(self.records[by]):
            return self._over(by, parts)      # its issue says nothing of each part's work
        return self._landed(by, parts, [])

    def _linked(self, ticket, by):
        """The state of the blocker `by`, named by `ticket`'s record."""
        wrong = self.wrong(ticket, by)
        if wrong:
            return _said(REFUSED, wrong)
        parts = self._live_parts(by)
        return self._over(by, parts) if parts else self._dropped(by)

    def _over(self, by, parts):
        """Is the work of every one of `parts` closed on origin, and then merged?"""
        still, unknown = [], []
        for part in parts:
            closed, why = self._closed(part.get("ticket", by), part["repo"])
            if closed is False:
                still.append(why)
            elif closed is None:
                unknown.append(why)
        if still:                             # open on origin: no merge is asked about
            return _said(BLOCKED, "; ".join(still))
        return self._landed(by, parts, unknown)

    # ── When a blocker stops blocking ────────────────────────────────────────

    def _live_parts(self, by):
        """The parts of `by` that were not dropped."""
        return [p for p in self.records[by]["parts"] if not daw_tickets.is_dropped(p)]

    @staticmethod
    def _dropped(by):
        return _said(DROPPED, "%s was dropped, and a dropped ticket unblocks nothing by itself: "
                     "a person decides whether the work can go on without it" % by)

    def _landed(self, by, parts, unknown):
        """`clear` once the forge names the merge of every one of `parts`;
        `unknown` holds what could not be read before this."""
        still, unknown = [], list(unknown)
        for part in parts:
            merged, why = self._merge(part.get("ticket", by), part["repo"])
            if merged is False:
                still.append(why)
            elif merged is None:
                unknown.append(why)
        if still:
            return _said(BLOCKED, "; ".join(still))
        if unknown:
            return _said(UNKNOWN, "; ".join(unknown))
        return _said(CLEAR, "%s is closed and its parts are merged" % by)

    def _heads(self, repo):
        """(clone, origin's branches, None) of a part's repository, or
        (None, None, why): the reader `daw list` uses, one call per repository."""
        if self._repos is None:
            import daw_list                   # it imports this module
            self._repos = daw_list._Repos(self.root, None, None, None)
        return self._repos.heads(repo)

    def _closed(self, by, repo):
        """Is `by` closed in `repo`, as origin has it: True, (False, why) or
        (None, why) when it cannot be read."""
        clone, names, why = self._heads(repo)
        if clone is None:
            return None, "whether %s is closed is not known: %s" % (by, _o(why))
        found = daw_lease.matching_branches(names, by)
        if not found:
            return True, None                 # not started, or its branch went with the merge
        if len(found) > 1:
            return None, ("whether %s is closed is not known: %d branches on origin of %s name "
                          "it (%s)" % (by, len(found), _o(repo), _o(", ".join(sorted(found)))))
        try:
            tip = daw_lease.fetch_branch(clone, found[0])
            state = daw_lease.state_at(clone, tip, by) if tip else None
        except ask.CouldNotAsk as could_not:  # of this part alone: the others still count
            return None, "whether %s is closed is not known: %s" % (by, _o(could_not))
        phase = state.get("phase") if state else None
        if not isinstance(phase, str) or not phase:
            return None, ("whether %s is closed is not known: %s on origin of %s has no readable "
                          "%s/%s/%s" % (by, _o(found[0]), _o(repo), daw_state.TICKETS, by,
                                        daw_state.STATE_FILE))
        if phase == daw_state.IDLE and not _paused(state):
            return True, None
        if phase == "CLOSEOUT" and state.get("owner") is None:
            return True, None                 # the closeout's release, once its PR is open
        return False, "%s is not closed: %s on origin of %s is %s" % (
            by, _o(found[0]), _o(repo),
            "paused" if phase == daw_state.IDLE else "in %s" % _o(phase))

    def _merge(self, by, repo):
        """Did a pull request naming `by` merge in `repo`: (True, None),
        (False, why), or (None, why) when the forge cannot say."""
        key = (by, repo)
        if key not in self._merged:
            self._merged[key] = self._ask_merge(by, repo)
        return self._merged[key]

    def _ask_merge(self, by, repo):
        import forge
        why = []
        slug = repo if daw_tickets.is_slug(repo) else self._slug(repo, why)
        if slug is None:
            return None, "whether %s merged is not known: %s" % (by, _o(why[0]))
        pr = forge.NO_VERDICT
        if self._down:
            why.append(self._down)
        else:
            with forge._using(self.env):
                pr = forge.merged_pr_for(slug, by, cwd=self.root, why=why)
            if pr is forge.NO_VERDICT and why:
                self._failed(why[0])
        if pr is forge.NO_VERDICT:
            return None, ("whether a pull request naming %s merged in %s is not known: %s"
                          % (by, slug, _o(why[0] if why else "no reason given")))
        if pr is None:
            return False, "no merged pull request names %s in %s" % (by, slug)
        return True, None

    def _slug(self, repo, why):
        """The forge's name of a part written by its bare name (the row `daw
        new` writes): the origin of its clone. None, with the reason in `why`."""
        import daw_list
        import forge
        clone, reason = daw_list.clone_of(self.root, repo)
        if clone is None:
            why.append(reason)
            return None
        slug = forge.slug_of(clone, why)
        if slug is None and not why:
            why.append("the origin of %s names no repository of a forge DAW knows" % repo)
        return slug


def _paused(state):
    """Did the state reach IDLE by a pause, which comes back?"""
    history = state.get("history")
    last = history[-1] if isinstance(history, list) and history else None
    verb = str(last.get("action") or "") if isinstance(last, dict) else ""
    return verb.strip().lower().split(":", 1)[0].strip() in ("pause", "paused")


def blocked(root, ticket, env=None):
    """Whether `ticket` waits on another ticket, as the verdict this module's
    docstring describes. `env` is the environment the forge's CLI runs in."""
    return Asker(root, env).blocked(ticket)


# ── `daw block` and `daw unblock` ────────────────────────────────────────────

class Refused(Exception):
    """A link that is not written, with the reason."""


def _may_write(ticket, by, env=None):
    """Raises `Refused` for what neither command takes: an ID that is not one,
    and a run, whose links are a person's to decide."""
    for name in (ticket, by):
        m = daw_tickets._ID.match(name or "")
        if not m or int(m.group(2)) == 0:
            raise Refused("`%s` is not a ticket ID (FEAT-, FIX-, DOC-, TASK- or DISC- and a number)"
                          % _o(name))
    if daw_state.run_scope(env):
        raise Refused("this is a run, and what a ticket waits on is a person's to decide: say "
                      "what you found, and end")


def _forge_commands(root, ticket, by):
    """`forge.link_commands` of the two tickets' issues."""
    import forge
    rec = daw_tickets.load(root, ticket) or {}
    return forge.link_commands(daw_tickets.issue_home(root), issue_number(ticket),
                               issue_number(by), rec.get("issue"))


def _judge_link(root, ticket, by, new=None):
    """Raises `Refused` for a link from `ticket` to `by` that the registry, as
    last fetched, does not allow: a ticket with no record, the ticket itself,
    or, with `new` (the record that would be written), a cycle."""
    broken = []
    asker = Asker(root)
    records = daw_tickets.load_all(root, daw_tickets.tracking_ref(root), broken)
    asker.take(dict(records, **({ticket: new} if new else {})), broken)
    if ticket not in asker.records:
        raise Refused("%s has no record on `%s`: a ticket is born with `daw new`"
                      % (ticket, daw_tickets.BRANCH))
    wrong = asker.wrong(ticket, by)
    if wrong:
        raise Refused("nothing was written: with this link, " + wrong)
    cycle = asker.cycle(ticket)
    if cycle:
        raise Refused("nothing was written: with this link, " + cycle_reason(cycle))


def block(root, ticket, by):
    """Write the link in `ticket`'s record. True when it was written, False
    when it was there. Raises `Refused`, or `daw_tickets`' own errors. Under
    `issue` nothing is written: the refusal names the forge's command."""
    _may_write(ticket, by)
    if daw_tickets.id_source(root) == "issue":
        daw_tickets.fetch(root)
        _judge_link(root, ticket, by)
        raise Refused("under `tickets.id-source: issue` the links are the forge's, so nothing "
                      "was written here. Write it there: %s" % _forge_commands(root, ticket, by)[0])
    wrote = {}

    def change(rec):
        links = list(rec.get("blocked-by") or [])
        wrote["now"] = by not in links
        if not wrote["now"]:
            return rec
        # On the tip this write lands on, again after a push that lost its
        # race: two clones cannot write the two halves of a cycle.
        new = dict(rec, **{"blocked-by": links + [by]})
        _judge_link(root, ticket, by, new)
        return new

    daw_tickets._rewrite(root, ticket, change, "daw: %s blocked by %s" % (ticket, by))
    return wrote["now"]


def unblock(root, ticket, by):
    """Take the link out of `ticket`'s record. Raises `Refused` when it is not
    there."""
    _may_write(ticket, by)

    def change(rec):
        links = list(rec.get("blocked-by") or [])
        if by not in links:
            there = ""
            if daw_tickets.id_source(root) == "issue":
                there = (". Under `tickets.id-source: issue` the links are the forge's; take it "
                         "out there: %s" % _forge_commands(root, ticket, by)[1])
            raise Refused("the record of %s has no link to %s, so there is nothing to take out "
                          "(blocked by: %s)%s" % (ticket, by, ", ".join(links) or "nothing", there))
        links.remove(by)
        return dict(rec, **{"blocked-by": links})

    daw_tickets._rewrite(root, ticket, change, "daw: %s no longer blocked by %s" % (ticket, by))


def main(cmd, root, ticket, by, out=None, err=None):
    """`daw block` and `daw unblock`: exit 0, or 2 with the reason and nothing
    written."""
    out, err = out or sys.stdout, err or sys.stderr
    # The root, never the folder it was called from: the settings are read there.
    root = os.path.abspath(root) if root != "." else (
        daw_state.find_root() or os.path.abspath("."))
    try:
        if cmd == "block":
            wrote = block(root, ticket, by)
            said = ("%s is blocked by %s now, on `%s`" if wrote else
                    "%s was already blocked by %s on `%s`; nothing was written")
        else:
            unblock(root, ticket, by)
            said = "%s is no longer blocked by %s, on `%s`"
    except (Refused, daw_tickets.Failed, daw_tickets.Invalid) as why:
        print("daw %s: %s" % (cmd, why), file=err)
        return 2
    out.write("daw %s: %s.\n" % (cmd, said % (ticket, by, daw_tickets.BRANCH)))
    return 0
