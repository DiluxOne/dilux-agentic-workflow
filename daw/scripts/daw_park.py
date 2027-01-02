#!/usr/bin/env python3
"""Why a ticket waits, and the counters that make it wait (#109).

The stops that were prose (an open question, a go-back that needs approval, a
review or a validation that keeps failing, a run that went nowhere) are one
field of the ticket's state, `parked: {reason, detail, at, by, needs}` or
null, and records in its journal:

- **Parking.** `park()` writes `parked` and a `park` record, commits only the
  ticket's folder and pushes it the way `daw take` does (`daw_lease`'s
  helpers, and the same undo on a rejected push). With no origin the commit
  stays local. `unpark()` journals the answer (`answer` record), clears
  `parked`, commits and pushes. While a ticket is parked, `validate()` in
  validate-transition.py refuses every forward transition naming the reason.
- **Counters.** Each attempt is one journal record, `{"record": "attempt",
  "scope": "gate"|"review"|"run", "key", "outcome", ...}`; the take-over
  record `daw_lease` writes has no `scope`. `failures()` counts the failed
  ones since the last unpark of the matching reason, so an unpark resets a
  counter and nothing is ever deleted from the append-only journal.
- **Limits** are `limits.*` of the config, read through `daw_config`, the one
  reader: `gate-attempts`, `review-rounds`, `ticket-minutes`.
- **Reading.** `parked_of()` is the one reader: the state's `parked`, or
  `corrupt-state` when the state fails its validation (never written).
- **The record's row.** `park` and `unpark` ask `daw_tickets.set_parked` to
  show the reason in the ticket record's row, best effort: a ticket with no
  record, or a workspace out of reach, is a notice, never a failed park.

Standard library only, like every script the hooks run.
"""
import datetime
import hashlib
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_lease  # noqa: E402
import daw_receipt  # noqa: E402
import daw_state  # noqa: E402

REASONS = ("question", "approval", "gate-limit", "review-limit", "go-back", "waiting-ci",
           "time-limit", "no-progress", "stopped", "lost-reservation", "corrupt-state", "error")
OUTCOMES = ("running", "complete", "failed", "timed_out", "no_progress", "stopped")
SCOPES = ("gate", "review", "run")
# The reason whose unpark starts a scope's counter again at zero.
RESETS = {"gate": "gate-limit", "review": "review-limit", "run": "time-limit"}
# The reason a run's outcome parks with; an outcome not here parks nothing.
RUN_PARKS = {"no_progress": "no-progress", "stopped": "stopped", "failed": "error"}
LIMIT_DEFAULTS = {"gate-attempts": 3, "review-rounds": 3, "ticket-minutes": 180}
DETAIL_MAX = 500
# What a run's attempt keeps of its model's choice (`daw_models`, #115).
CHOSEN = ("role", "size", "model", "why", "block", "escalated_from")
GOBACK = os.path.join(".daw-work", "goback-proposal.txt")
# A review line that is a failure: `verifier:` or `arch:` followed by one of these.
_REVIEW_LINE = re.compile(r"^[ \t]*[-*]?[ \t]*(verifier|arch)[ \t]*:(.*)$", re.IGNORECASE | re.MULTILINE)
# The verdict is the value's first word: `FAIL`, `FAILED`, `REJECTED` or ❌.
# A whole word: `failover covered` or `rejects bad input` is no verdict.
_FAILED_VERDICT = re.compile(r"^[\s*_`>\[(]*(❌|(?:fail|failed|failure|reject|rejected)\b)",
                             re.IGNORECASE)
_REVIEW_FILE = re.compile(r"^review-block-([0-9]+)\.md$")


class Refused(Exception):
    """A park or an unpark that stops, with the reason."""


def _clean(text, limit=DETAIL_MAX):
    """Text safe to store and print: no control characters, at most `limit`."""
    text = "" if text is None else str(text)
    return "".join(c if (c.isprintable() or c == " ") else " " for c in text).strip()[:limit]


def _now():
    return daw_receipt.now_iso()


def needs_for(reason, role=None):
    """Who may unpark a ticket parked for `reason`: the owner, or for an
    approval or a go-back the role the edge's approval names (`role`)."""
    if reason in ("approval", "go-back") and role:
        return _clean(role, 100)
    return "owner"


# ── Settings ─────────────────────────────────────────────────────────────────

def limits(root, err=None):
    """`limits.*` as `daw_config`, the one reader, resolves them for `root`.

    A config the reader refuses (a level that raises a limit it may not, a
    recorded config edited after it was written) is not the schema's
    defaults: each limit is then the lowest that the default or any level
    that can still be read sets, so no failure leaves a looser limit than
    one above it, and stderr says so."""
    import daw_config
    try:
        data = daw_config.load(root)
    except Exception as why:                # noqa: BLE001 — the strictest readable value
        out = _strictest(root, daw_config)
        print("daw: the config of %s was refused (%s); the limits are the lowest any level "
              "sets: %s" % (root, _clean(why, 300),
                            ", ".join("%s %d" % kv for kv in sorted(out.items()))),
              file=err or sys.stderr)
        return out
    if data is None:
        try:
            defaults = daw_config._defaults(daw_config.load_schema(), "", {})
        except Exception:                   # noqa: BLE001
            defaults = {}
        data = {"limits": {k[len("limits."):]: v for k, v in defaults.items()
                           if k.startswith("limits.")}}
    return _limits_of([data.get("limits") if isinstance(data, dict) else None])


def _limits_of(sets, lowest=False):
    """LIMIT_DEFAULTS, each replaced by the value `sets` give it (the last
    valid one), or with `lowest` by the lowest of the default and them all."""
    out = dict(LIMIT_DEFAULTS)
    for got in sets:
        if not isinstance(got, dict):
            continue
        for key in LIMIT_DEFAULTS:
            value = got.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
                out[key] = min(out[key], value) if lowest else value
    return out


def _strictest(root, daw_config):
    """The lowest limits the schema's defaults and every level that can be
    read set: the live files and, inside a ticket, its recorded config's
    texts. A file is read without the schema, so a refused key still counts
    when it is lower."""
    texts = []
    try:
        texts.extend(t for _, _, t in daw_config.level_texts(root))
    except Exception:                       # noqa: BLE001 — a level out of reach sets nothing
        pass
    try:
        held = daw_config._ticket_config(root)
        if held is not None:
            with open(daw_config.record_path(root, held[0]), encoding="utf-8") as fh:
                rec = json.load(fh)
            for level in ("organization", "repository", "user"):
                entry = rec.get(level) if isinstance(rec, dict) else None
                if isinstance(entry, dict):
                    texts.append(entry.get("text"))
    except Exception:                       # noqa: BLE001
        pass
    sets = []
    for text in texts:
        if not isinstance(text, str):
            continue
        try:
            data = daw_config.parse(text)
        except Exception:                   # noqa: BLE001 — unreadable, so it sets nothing
            continue
        sets.append(data.get("limits") if isinstance(data, dict) else None)
    return _limits_of(sets, lowest=True)


# ── The journal ──────────────────────────────────────────────────────────────

def records(root, ticket):
    """The ticket's journal records, in the order they were written."""
    out = []
    try:
        with open(daw_state.ticket_journal_path(root, ticket), "rb") as fh:
            raw = fh.read()
    except OSError:
        return out
    for line in raw.split(b"\n"):
        try:
            rec = json.loads(line.decode("utf-8")) if line.strip() else None
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _append(root, ticket, record):
    path = daw_state.ticket_journal_path(root, ticket)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def _since_reset(recs, scope):
    """The records after the last unpark that resets `scope`'s counter."""
    reset = RESETS[scope]
    last = -1
    for i, rec in enumerate(recs):
        if rec.get("record") == "answer" and rec.get("reason") == reset:
            last = i
    return recs[last + 1:]


def _attempts(recs, scope, key=None):
    return [r for r in recs if r.get("record") == "attempt" and r.get("scope") == scope
            and (key is None or r.get("key") == key)]


def failures(root, ticket, scope, key):
    """Failed attempts of `scope` on `key` since the last unpark of the
    reason that resets it."""
    return sum(1 for r in _attempts(_since_reset(records(root, ticket), scope), scope, key)
               if r.get("outcome") == "failed")


def run_seconds(root, ticket):
    """The seconds of the ticket's run attempts since it was last unparked
    from `time-limit`. Only `scope: run` counts: an interactive session
    writes none."""
    total = 0
    for r in _attempts(_since_reset(records(root, ticket), "run"), "run"):
        secs = r.get("seconds")
        if isinstance(secs, (int, float)) and not isinstance(secs, bool) and secs > 0:
            total += secs
    return total


def record_attempt(root, ticket, scope, key, outcome, detail="", **extra):
    """Append one attempt to the ticket's journal; the record."""
    if scope not in SCOPES:
        raise ValueError("scope %r is not one of %s" % (scope, ", ".join(SCOPES)))
    if outcome not in OUTCOMES:
        raise ValueError("outcome %r is not one of %s" % (outcome, ", ".join(OUTCOMES)))
    rec = {"record": "attempt", "ticket": ticket, "scope": scope, "key": _clean(key, 200),
           "outcome": outcome, "detail": _clean(detail), "at": _now()}
    rec.update(extra)
    _append(root, ticket, rec)
    return rec


def answers(root, ticket):
    """The answers journaled by `daw unpark`, oldest first."""
    return [r for r in records(root, ticket) if r.get("record") == "answer"]


def latest_answer(root, ticket):
    """The newest answer recorded since the ticket's last transition, or None:
    what the next session or run reads before it goes on."""
    last = None
    for rec in records(root, ticket):
        if "from" in rec and "to" in rec:
            last = None
        elif rec.get("record") == "answer":
            last = rec
    return last


# ── Reading the state ────────────────────────────────────────────────────────

def parked_of(root, ticket):
    """The ticket's `parked` as its state holds it, `{"reason":
    "corrupt-state", "detail": <why>}` when the state fails its validation
    (computed, never written into the broken file), or None."""
    if not daw_state.ticket_id_ok(ticket):
        return None
    path = daw_state.ticket_path(root, ticket)
    try:
        st = daw_state.load(path)
    except daw_state.Corrupt as why:
        return corrupt(why)
    if not isinstance(st, dict):
        return None
    parked = st.get("parked")
    return parked if isinstance(parked, dict) else None


def corrupt(why):
    return {"reason": "corrupt-state", "detail": _clean(why), "at": None, "by": None,
            "needs": "owner"}


def describe(ticket, parked):
    """`<ID> is parked: <reason> — <detail>`."""
    detail = _clean(parked.get("detail"), 300)
    return "%s is parked: %s%s" % (ticket, parked.get("reason"),
                                    (" — " + detail) if detail else "")


def remedy(ticket, parked):
    """How to unpark it, for a refusal's second sentence."""
    reason = parked.get("reason")
    if reason == "corrupt-state":
        return "The state must be restored by a person before anything moves."
    if reason in ("go-back", "approval"):
        how = "daw unpark %s --approve" % ticket
    else:
        how = 'daw unpark %s --answer "…"' % ticket
    return ("A person unparks it with `%s` in their own terminal (who may: %s); the agent's "
            "shell is refused it, so say what is parked and wait."
            % (how, parked.get("needs") or "owner"))


# ── Writing the folder ───────────────────────────────────────────────────────

def _where(root, ticket):
    """(worktree, branch, pushes) of the ticket: located on origin and caught
    up when there is one, else this checkout as it is."""
    if not daw_state.ticket_id_ok(ticket):
        raise Refused("%r is not a ticket ID" % (ticket,))
    try:
        if daw_lease.has_origin(root):
            wt, branch, _ = daw_lease._locate(root, ticket)
            return wt, branch, True
        if not os.path.isfile(daw_state.ticket_path(root, ticket)):
            raise Refused("%s has no state in this checkout" % ticket)
        return root, daw_state.current_branch(root), False
    except (daw_lease.Refused, ask.CouldNotAsk) as why:
        raise Refused(str(why))


def _save(root, ticket, change, message):
    """Apply `change(wt)` (which writes the folder and returns the saved
    `(path, text)` pairs to put back), commit the folder and push it. The
    worktree; raises Refused with everything put back. Never from a block's
    run (#118), whose validators would park the ticket under its siblings."""
    refusal = daw_state.run_block_reason("parking %s" % ticket)
    if refusal:
        raise Refused(refusal)
    wt, branch, pushes = _where(root, ticket)
    saved = []
    try:
        saved = change(wt)
    except (OSError, ValueError) as exc:
        daw_lease._put_back(saved)
        raise Refused("%s's state could not be written: %s" % (ticket, exc))
    try:
        before, after = daw_lease._commit(wt, ticket, message)
    except daw_lease.Refused as why:
        daw_lease._put_back(saved)
        raise Refused(str(why))
    if pushes and branch:
        why = daw_lease.push(wt, branch, after)
        if why:
            daw_lease._undo(wt, ticket, before, after)
            daw_lease._put_back(saved)
            raise Refused("it did not land: " + why)
    return wt


def _set_parked(wt, ticket, parked):
    path, text = daw_lease._read_state(wt, ticket)
    st = json.loads(text)
    st["parked"] = parked
    daw_lease._write(path, json.dumps(st, indent=2, ensure_ascii=False) + "\n")
    return path, text


def _journal_saved(wt, ticket, record):
    path, before = daw_lease._journal(wt, ticket, record)
    return path, before


def _record_row(root, ticket, reason, err=None):
    """The ticket record's row, best effort: a notice, never a failure."""
    err = err or sys.stderr
    try:
        import daw_tickets
        said = daw_tickets.set_parked(root, ticket, None, reason)
    except Exception as exc:                  # noqa: BLE001 — a notice, never a failed park
        said = "the ticket record's row was not updated (%s)" % _clean(exc, 200)
    if said:
        print("daw: %s" % said, file=err)


def park(root, ticket, reason, detail, by=None, needs=None, now=None, digest=None,
         record_row=True, approval=None):
    """Park the ticket: `parked` and a `park` record, committed and pushed.
    Returns the sentence to print; raises Refused."""
    if reason not in REASONS or reason == "corrupt-state":
        raise Refused("%r is not a reason a ticket is parked with" % (reason,))
    by = by or daw_receipt.author(root)
    at = now or _now()
    parked = {"reason": reason, "detail": _clean(detail), "at": at, "by": _clean(by, 200),
              "needs": needs or needs_for(reason)}
    rec = {"record": "park", "ticket": ticket, "reason": reason, "detail": parked["detail"],
           "needs": parked["needs"], "by": parked["by"], "at": at}
    if digest:
        rec["digest"] = digest
    if approval:
        rec["approval"] = approval

    def change(wt):
        saved = [_journal_saved(wt, ticket, rec)]
        saved.append(_set_parked(wt, ticket, parked))
        return saved

    try:
        note = daw_lease.no_origin(root)     # asked before there is a park to take back
    except ask.CouldNotAsk as why:
        raise Refused(str(why))
    wt = _save(root, ticket, change, "\U0001f527 chore(daw): park %s (%s)" % (ticket, reason))
    if record_row:
        _record_row(wt, ticket, reason)
    return describe(ticket, parked) + "." + (" " + note if note else "")


def park_apart(root, ticket, reason, detail):
    """Park `ticket` from a worktree of its own branch, so this checkout stays where
    it is. `(True, what park says)`, or `(False, why it was parked already)` with
    nothing written. No row of a record shows it: whoever parks this way wrote there
    already. Raises Refused."""
    try:
        with daw_lease.apart(root, ticket) as there:
            wt = _where(there, ticket)[0]      # as origin has it now
            parked = parked_of(wt, ticket)
            if parked:
                return False, describe(ticket, parked).split("is parked: ", 1)[1]
            return True, park(wt, ticket, reason, detail, record_row=False)
    except (daw_lease.Refused, ask.CouldNotAsk) as why:
        raise Refused(str(why))


def _last_park(root, ticket):
    for rec in reversed(records(root, ticket)):
        if rec.get("record") == "park":
            return rec
    return None


def unpark(root, ticket, answer=None, approve=False, by=None, now=None, record_row=True):
    """Clear `parked`, journaling the answer (or the approval of a go-back or
    of a run's step). An approval is also the person's turn the gates expect
    (`persons_turn`), journaled as a `turn` record naming them. Returns the
    sentence to print; raises Refused."""
    if bool(answer) == bool(approve):
        raise Refused("give the answer (--answer \"…\") or, for a go-back, --approve: one of them")
    by = by or daw_receipt.author(root)
    at = now or _now()
    holder = {}

    def change(wt):
        path, text = daw_lease._read_state(wt, ticket)
        st = json.loads(text)
        parked = st.get("parked")
        if not isinstance(parked, dict):
            raise Refused("%s is not parked" % ticket)
        if approve and parked.get("reason") not in ("go-back", "approval"):
            raise Refused("--approve answers a go-back or an approval, and %s is parked for "
                             "%s: answer it with --answer" % (ticket, parked.get("reason")))
        holder["parked"] = parked
        rec = {"record": "answer", "ticket": ticket, "reason": parked.get("reason"),
               "by": _clean(by, 200), "at": at}
        saved = []
        if approve:
            rec["approved"] = True
            park_rec = _last_park(wt, ticket) or {}
            if park_rec.get("digest"):
                rec["digest"] = park_rec["digest"]
            what = park_rec.get("approval") or (
                "go-back" if parked.get("reason") == "go-back" else "arrow")
            holder["turn"] = (what, park_rec.get("digest"))
        else:
            rec["answer"] = _clean(answer, 2000)
        rec["asked"] = _clean(parked.get("detail"))
        saved.append(_journal_saved(wt, ticket, rec))
        if approve:
            saved.append(_journal_saved(wt, ticket, {
                "record": "turn", "ticket": ticket, "by": _clean(by, 200),
                "approved": holder["turn"][0], "at": at}))
        saved.append(_set_parked(wt, ticket, None))
        return saved

    wt = _save(root, ticket, change, "\U0001f527 chore(daw): unpark %s" % ticket)
    if "turn" in holder:
        persons_turn(wt, *holder["turn"])
    if record_row:
        _record_row(wt, ticket, None)
    parked = holder.get("parked") or {}
    return "%s is unparked (it was parked: %s); the answer is in its journal." % (
        ticket, parked.get("reason"))


def boot_lines(root):
    """What the session start says about the ticket here: why it is parked,
    and the answer recorded since its last transition."""
    kind, _, ticket = daw_state.resolve(root)
    if kind != "ticket":
        return []
    lines = []
    parked = parked_of(root, ticket)
    if parked:
        lines.append("⏸ DAW: %s. %s" % (describe(ticket, parked), remedy(ticket, parked)))
    said = latest_answer(root, ticket)
    if said:
        what = ("approved" if said.get("approved") else '"%s"' % _clean(said.get("answer"), 300))
        lines.append("💬 DAW: %s was answered %s by %s, at %s (it was parked: %s%s). Go on "
                     "with that answer: it is in the ticket's journal."
                     % (ticket, what, _clean(said.get("by"), 100) or "unknown",
                        said.get("at") or "?", said.get("reason"),
                        (" — " + _clean(said.get("asked"), 200)) if said.get("asked") else ""))
    return lines


def park_go_back(root, ticket, by=None, role=None):
    """`daw park <ID> --go-back`: the proposal on disk is the detail, and its
    digest is what `daw unpark --approve` approves."""
    path = os.path.join(root, GOBACK)
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        raise Refused("there is no go-back proposal at %s: write it first, naming the edge "
                      "and opening with 'ask:'" % GOBACK)
    if not text.strip():
        raise Refused("the go-back proposal at %s is empty" % GOBACK)
    return park(root, ticket, "go-back", text.strip(), by=by,
                needs=needs_for("go-back", role), digest=proposal_digest(text))


# What each approval approves: the proposal the model wrote, and the seal the
# gate reads (hook-gate.py's `_paths`, `_merge_paths`, `_goback_paths`). An
# arrow has no proposal: its approval is the turn alone.
PROPOSALS = {"commit": (os.path.join(".daw-work", "commit-message.txt"),
                        os.path.join(".daw-sessions", "commit-seen")),
             "merge": (os.path.join(".daw-work", "merge-proposal.txt"),
                       os.path.join(".daw-sessions", "merge-seen")),
             "go-back": (GOBACK, os.path.join(".daw-sessions", "goback-seen"))}
APPROVALS = ("arrow", "commit", "merge")
TURN = os.path.join(".daw-sessions", "turn")


def park_approval(root, ticket, what, by=None, role=None, env=None):
    """`daw park <ID> --approval arrow|commit|merge` (#112): a run asks a
    person for the step only their turn allows. A commit or a merge parks
    with its proposal as the detail and its digest, which `unpark --approve`
    seals only while the proposal still has it. `needs` is the edge's role,
    else the person who started the run (`DAW_RUN_BY`)."""
    if what not in APPROVALS:
        raise Refused("--approval takes %s, not %r" % (", ".join(APPROVALS), what))
    env = os.environ if env is None else env
    needs = needs_for("approval", role or env.get("DAW_RUN_BY"))
    if what == "arrow":
        st = daw_state.load(daw_state.ticket_path(root, ticket)) if \
            os.path.isfile(daw_state.ticket_path(root, ticket)) else {}
        return park(root, ticket, "approval", "approve the next arrow of %s, from %s"
                    % (ticket, (st or {}).get("phase") or "its phase"), by=by, needs=needs,
                    approval=what)
    rel = PROPOSALS[what][0]
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        raise Refused("there is no %s proposal at %s: write it first, as it will be used"
                      % (what, rel))
    if not text.strip():
        raise Refused("the %s proposal at %s is empty" % (what, rel))
    # The digest seals the whole proposal, so the person must be shown all of
    # it: a detail `_clean` would cut is refused, never approved half-read.
    head = "approve the %s: " % what
    if len(head) + len(text.strip()) > DETAIL_MAX:
        raise Refused("the %s proposal at %s is %d characters, and an approval shows at most "
                      "%d: shorten it, or ask for this %s in a session with a person"
                      % (what, rel, len(text.strip()), DETAIL_MAX - len(head), what))
    return park(root, ticket, "approval", head + text.strip(), by=by,
                needs=needs, digest=proposal_digest(text), approval=what)


def persons_turn(wt, what, digest):
    """What a person's turn leaves for the gates, written by `unpark
    --approve` in the ticket's checkout, as the turn hook writes it in a
    session: the turn counter goes up by one, and the proposal's seal is
    written only while the proposal on disk has the digest the park recorded.
    Never fails the unpark: what it cannot write, the gate still refuses."""
    try:
        path = os.path.join(wt, TURN)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(path, encoding="utf-8") as fh:
                n = int(fh.read().strip())
        except (OSError, ValueError):
            n = 0
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(str(n + 1))
    except OSError:
        pass
    if what not in PROPOSALS or not digest:
        return
    proposal, seal = (os.path.join(wt, p) for p in PROPOSALS[what])
    try:
        with open(proposal, encoding="utf-8") as fh:
            now = proposal_digest(fh.read())
    except OSError:
        return
    if now != digest:
        return
    try:
        with open(seal, "w", encoding="utf-8") as fh:
            fh.write(digest)
    except OSError:
        pass


def proposal_digest(text):
    """The digest of a go-back proposal, as the turn hook seals it."""
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def approved(root, ticket, text):
    """Did `daw unpark --approve` approve exactly this go-back proposal?"""
    want = proposal_digest(text)
    return any(r.get("approved") is True and r.get("digest") == want
               for r in answers(root, ticket))


# ── The counters at their limits ─────────────────────────────────────────────

def _currently_parked(root, ticket):
    try:
        st = daw_state.load(daw_state.ticket_path(root, ticket))
    except daw_state.Corrupt:
        return True
    return isinstance(st, dict) and isinstance(st.get("parked"), dict)


def _park_quietly(root, ticket, reason, detail, err):
    try:
        said = park(root, ticket, reason, detail)
    except Refused as why:
        print("daw: %s reached its limit, and it could not be parked: %s" % (ticket, why),
              file=err)
        return None
    print("daw: " + said, file=err)
    return reason


def record_gate(root, ticket, key, failed, detail="", err=None):
    """A validator's run that is not `--check`: one `gate` attempt, and at
    `limits.gate-attempts` failures the ticket is parked with `gate-limit`.
    The reason it parked with, or None."""
    err = err or sys.stderr
    record_attempt(root, ticket, "gate", key, "failed" if failed else "complete", detail)
    if not failed:
        return None
    limit = limits(root)["gate-attempts"]
    if failures(root, ticket, "gate", key) < limit or _currently_parked(root, ticket):
        return None
    return _park_quietly(root, ticket, "gate-limit",
                         "%s failed validation %d times: %s" % (key, limit, _clean(detail)), err)


def review_failed(text):
    """The first `verifier:` or `arch:` line of a review that is a failure, or None."""
    for m in _REVIEW_LINE.finditer(text or ""):
        if _FAILED_VERDICT.search(m.group(2)):
            return _clean(m.group(0), 300)
    return None


def _began(root, ticket):
    """When the ticket began, in epoch seconds: its first history entry, or
    None when that cannot be read (then every review file counts)."""
    try:
        st = daw_state.load(daw_state.ticket_path(root, ticket))
        first = (st.get("history") or [{}])[0].get("timestamp")
        when = datetime.datetime.fromisoformat(first.replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=datetime.timezone.utc)
        return when.timestamp()
    except Exception:                                         # noqa: BLE001
        return None


def record_reviews(root, ticket, err=None):
    """The post hook's count of block review rounds: one `review` attempt for
    each content of `.daw-work/review-block-N.md` not seen before (its
    sha256), failed when its `verifier:` or `arch:` line is. At
    `limits.review-rounds` failures of one block the ticket is parked with
    `review-limit`. The reason it parked with, or None."""
    err = err or sys.stderr
    work = os.path.join(root, ".daw-work")
    try:
        names = sorted(os.listdir(work))
    except OSError:
        return None
    files = [(n, _REVIEW_FILE.match(n).group(1)) for n in names if _REVIEW_FILE.match(n)]
    if not files:
        return None
    # `.daw-work/` outlives a ticket: a review written before this ticket
    # began is an earlier ticket's round, never this one's.
    began = _began(root, ticket)
    recs = records(root, ticket)
    seen = {(r.get("key"), r.get("digest")) for r in _attempts(recs, "review")}
    parked = None
    for name, number in files:
        try:
            if began is not None and os.path.getmtime(os.path.join(work, name)) < began:
                continue
            with open(os.path.join(work, name), "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        key = "block %s" % number
        digest = hashlib.sha256(raw).hexdigest()
        if (key, digest) in seen:
            continue                     # the same content again is not a new round
        line = review_failed(raw.decode("utf-8", "replace"))
        parked = record_round(root, ticket, number, line, digest=digest, err=err) or parked
        seen.add((key, digest))
    return parked


def record_round(root, ticket, number, line, digest=None, err=None):
    """One round of block `number`: a `review` attempt, failed when `line` says
    why. At `limits.review-rounds` failures of the block the ticket is parked
    with `review-limit`. The reason it parked with, or None. `digest` is the
    review file's sha256, so the post hook does not count that file again."""
    key = "block %s" % number
    record_attempt(root, ticket, "review", key, "failed" if line else "complete", line or "",
                   **({"digest": digest} if digest else {}))
    if not line:
        return None
    limit = limits(root)["review-rounds"]
    if failures(root, ticket, "review", key) < limit or _currently_parked(root, ticket):
        return None
    return _park_quietly(root, ticket, "review-limit", "block %s failed its review %d rounds: %s"
                         % (number, limit, line), err or sys.stderr)


def record_run(root, ticket, outcome, seconds, phase_before, phase_after, err=None,
               chosen=None):
    """The end of one headless run (`daw run`, #112): one `run` attempt with
    its duration and what `daw_models` chose for it (`chosen`, #115; the keys
    are CHOSEN's). A clean exit that moved nothing is `no_progress`. The run's
    outcome parks (`no-progress`, `stopped`, `error`); the sum of the runs'
    minutes since the last `time-limit` unpark parks `time-limit` at
    `limits.ticket-minutes`, and that reason wins. Returns `{"outcome",
    "parked"}`."""
    err = err or sys.stderr
    if outcome not in OUTCOMES or outcome == "running":
        raise ValueError("a run ends complete, failed, timed_out, no_progress or stopped, "
                         "not %r" % (outcome,))
    if outcome == "complete" and phase_before == phase_after:
        outcome = "no_progress"
    try:
        seconds = max(0, int(seconds))
    except (TypeError, ValueError):
        seconds = 0
    detail = "%s → %s in %ds" % (phase_before, phase_after, seconds)
    record_attempt(root, ticket, "run", ticket, outcome, detail, seconds=seconds,
                   phase_before=phase_before, phase_after=phase_after,
                   **{k: v for k, v in (chosen or {}).items() if k in CHOSEN})
    reason, why = RUN_PARKS.get(outcome), "the run ended %s (%s)" % (outcome, detail)
    over = _over_time(root, ticket, outcome)
    if over:
        reason, why = "time-limit", over
    if reason and not _currently_parked(root, ticket):
        parked = _park_quietly(root, ticket, reason, why, err)
    else:
        parked = None
        try:
            _save(root, ticket, lambda wt: [], "\U0001f527 chore(daw): run of %s ended %s"
                  % (ticket, outcome))
        except Refused as why_not:
            print("daw: the run's record of %s stays local: %s" % (ticket, why_not), file=err)
    return {"outcome": outcome, "parked": parked}


def _over_time(root, ticket, outcome):
    """Why the ticket's runs are at `limits.ticket-minutes`, or None."""
    minutes = limits(root)["ticket-minutes"]
    spent = run_seconds(root, ticket)
    if spent < minutes * 60:
        return None
    return ("its runs took %d minutes, at or over the limit of %d (the last ended %s)"
            % (spent // 60, minutes, outcome))


def record_block_run(root, ticket, block, outcome, seconds, chosen=None, err=None):
    """The end of one run of a block (#118): a `run` attempt, whose seconds
    count towards `limits.ticket-minutes` like any other's and may park
    `time-limit`. A block's run moves no phase, so ending with none moved is
    `complete`; what a failed one means is the scheduler's to say. The reason
    it parked with, or None."""
    outcome = "complete" if outcome == "no_progress" else outcome
    seconds = max(0, int(seconds))
    record_attempt(root, ticket, "run", ticket, outcome, "block %d, %s, in %ds"
                   % (block, (chosen or {}).get("role") or "run", seconds), seconds=seconds,
                   phase_before="CODE", phase_after="CODE",
                   **dict({k: v for k, v in (chosen or {}).items() if k in CHOSEN}, block=block))
    over = _over_time(root, ticket, outcome)
    if over is None or _currently_parked(root, ticket):
        return None
    return _park_quietly(root, ticket, "time-limit", over, err or sys.stderr)


# ── The validators' side ─────────────────────────────────────────────────────

def gate_limit(path):
    """`limits.gate-attempts` for the repository `path` is in: the ceiling
    F-PRD-LOOP and F-SPEC-LOOP hold the header's loop counter to."""
    return limits(daw_receipt.repo_root(path))["gate-attempts"]


def record_validation(path, rows, failed, check=False, key=None, err=None):
    """A validator's verdict on `path`, counted (#109): nothing under
    `--check` (`daw verify` recomputes, it never counts) or outside a ticket's
    folder. The first ❌ row is the failure's detail. Never fails the
    validator: a counter that cannot be written is a notice."""
    err = err or sys.stderr
    if check:
        return None
    try:
        repo = daw_receipt.repo_root(path)
        ticket = daw_state.proof_ticket(repo)
        if not ticket:
            return None
        if key is None:
            key = os.path.relpath(os.path.abspath(path), repo).replace(os.sep, "/")
        detail = next((r.strip() for r in rows if "❌" in r), "") if failed else ""
        return record_gate(repo, ticket, key, failed, detail, err=err)
    except Exception as exc:                  # noqa: BLE001 — a notice, never a failed run
        print("daw: the validation attempt was not counted (%s)" % _clean(exc, 200), file=err)
        return None
