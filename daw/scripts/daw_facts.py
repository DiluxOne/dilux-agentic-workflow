#!/usr/bin/env python3
"""A Spec's facts, checked again when the branch takes the default branch (#152).

`validate_spec.py` checks a new Spec's facts against HEAD before it writes the
`spec` receipt, and records what it found, with the merge base it found them
at, as the ticket's evidence `facts-<ticket>.json`. Code moves after that: the
branch takes the default branch, and a line the Spec quoted may be gone.

This module is the one answer to "do the facts still hold", and it has two
callers, the transition gate (any edge forward out of CODE or VERIFY) and
`daw verify`, so the two cannot disagree:

- the merge base the same as at approval: nothing came from the default
  branch, and only what the record already lists as stale is stale (a fact
  the branch's own commits moved is the branch's business, never re-judged);
- a new merge base: check_facts runs again on the Spec, against that merge
  base (the default branch the branch took, never HEAD, whose code the
  branch's own blocks rewrite), and every fact that held at approval and no
  longer holds is written back into the record as `unverified`, with its ID
  and code, and returned;
- no default branch to compare with: the facts could not be checked again,
  which is a refusal, never a pass.

The record is never the verdict by itself: on a new base the list is
recomputed from the Spec at that base, so clearing it by hand clears nothing.

A ticket whose Spec was approved before #152 (its `spec` receipts carry no
`facts:` line) is not asked, nor one that never had a `spec` receipt with one
(QUICK-FIX has no PLAN).
"""
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)

import check_facts  # noqa: E402 — the one checker (#150)
import daw_receipt  # noqa: E402
import daw_state  # noqa: E402

HELD = ("confirmed", "moved")


class CannotCheck(Exception):
    """The facts could not be checked again, and this says why."""


def record_name(ticket):
    return "facts-%s.json" % ticket


def record_path(root, ticket):
    """Where the record of `ticket` is: its evidence folder on its branch
    (#103), `.daw-work/` for a legacy ticket and outside a ticket."""
    return os.path.join(daw_state.evidence_dir(root, daw_state.proof_ticket_for(root, ticket)),
                        record_name(ticket))


def merge_base(root):
    """`(sha, against)` of HEAD with the default branch, found the way the
    coverage gate finds it (`daw_coverage.merge_base`), or `(None, why)`."""
    import daw_coverage  # the one lookup of the merge base
    return daw_coverage.merge_base(root)


def run_at(spec_path, root, commit):
    """check_facts's run of the Spec's facts against `commit`, not HEAD.

    The facts describe the code before the change, and CODE rewrites that
    code: read at HEAD, a line the branch itself rewrote would read as drift.
    Read at the new merge base, they see what the default branch changed and
    nothing the branch did. check_facts reads its tree through `read_head`,
    its one seam, which this points at `commit` for the one run."""
    real = check_facts.read_head

    def read_commit(checkout):
        head, entries = real(checkout)
        if head is None:
            return head, entries
        try:
            return commit, check_facts.read_tree(checkout, commit)
        except check_facts.CouldNotRead as why:
            return None, "git could not list %s: %s" % (commit[:12], why)

    check_facts.read_head = read_commit
    try:
        return check_facts.run(spec_path, root, check_facts.DEFAULT_SECTION)
    finally:
        check_facts.read_head = real


def write_record(root, ticket, spec_rel, report, none=False, path=None):
    """The record validate_spec.py writes on a pass: check_facts's JSON, the
    Spec it read, and the merge base with the default branch, or None."""
    data = report.as_dict() if report is not None else {
        "format": check_facts.FORMAT, "commit": None, "ok": True, "facts": [],
        "assumptions": [], "errors": []}
    data["none"] = bool(none)
    data["spec"] = spec_rel
    data["base"] = merge_base(root)[0]
    data["stale"] = []
    path = path or record_path(root, ticket)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return path


def _facts_receipt(root, ticket):
    """Does this ticket hold a `spec` receipt that carries `facts:`?"""
    folder = daw_state.receipts_dir(root, daw_state.proof_ticket_for(root, ticket))
    names = {"spec-%s.md" % ticket, "fix-%s.md" % ticket}
    try:
        listed = os.listdir(folder)
    except OSError:
        return False
    for entry in listed:
        if not entry.startswith(daw_receipt.SPEC_RECEIPT):
            continue
        try:
            with open(os.path.join(folder, entry), encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        if lines and lines[0] in names and any(ln.startswith("facts:") for ln in lines[1:]):
            return True
    return False


def applies(root, ticket):
    """True when the ticket's Spec was approved under #152's rules."""
    return bool(ticket) and _facts_receipt(root, ticket)


def stale_facts(root, ticket):
    """The facts that held at approval and no longer hold, as `[{id, code}]`.

    Raises CannotCheck when the record is missing or unreadable, when there is
    no default branch to compare with, or when check_facts cannot read the
    Spec's facts at the new merge base."""
    path = record_path(root, ticket)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or not isinstance(data.get("facts"), list):
            raise ValueError("not a facts record")
    except (OSError, ValueError) as exc:
        raise CannotCheck("the record of the facts at approval, %s, cannot be read (%s): "
                          "validate the Spec again to write it"
                          % (record_name(ticket), type(exc).__name__))
    listed = [s for s in data.get("stale") or [] if isinstance(s, dict) and s.get("id")]
    if data.get("none") or not data["facts"]:
        return listed            # a Spec that states no fact has none to go stale
    try:
        base, why = merge_base(root)
    except ask.CouldNotAsk as could_not:
        raise CannotCheck("the facts could not be checked again: %s" % could_not)
    if base is None:
        raise CannotCheck("the facts could not be checked again: %s" % why)
    if base == data.get("base"):
        return listed
    spec = data.get("spec") or ""
    if not check_facts.valid_path(spec):
        raise CannotCheck("the record names no Spec inside the checkout")
    report = run_at(os.path.join(root, *spec.split("/")), root, base)
    form = [e for e in report.errors if e["code"] in check_facts.UNCHECKED
            and e["code"] != "E-PATH"]
    if form or report.commit is None:
        raise CannotCheck("the facts could not be checked again: check_facts cannot read %s "
                          "at the merge base %s (%s)" % (spec, base[:12], "; ".join(
                              # Of its own errors, only what git said: the
                              # others may quote a text the Spec searches for.
                              "%s, %s" % (e["code"], e["message"].rstrip("."))
                              if e["code"] == "E-PATH" and e["id"] is None else e["code"]
                              for e in (form or report.errors)) or "no commit"))
    # Every fact held at approval (F-SPEC-21 refuses a receipt otherwise), so
    # every one of the sealed Spec's facts that does not hold at the new base
    # is stale: read from a new run, never from the record's own states.
    stale = [{"id": f["id"], "code": f["code"] or f["state"]} for f in report.facts
             if f["state"] not in HELD]
    for s in listed:
        if s["id"] not in {x["id"] for x in stale}:
            stale.append(s)
    for f in data["facts"]:
        if isinstance(f, dict) and f.get("id") in {s["id"] for s in stale}:
            f["state"] = "unverified"
            f["code"] = next(s["code"] for s in stale if s["id"] == f["id"])
    data["stale"] = stale
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
    except OSError:
        pass                 # the record is a record: the verdict is the list returned
    return stale


SETTLE = ("Go back to PLAN with the go-back (`.daw-work/goback-proposal.txt`, `correction: "
          "<the fact> — CODE -> PLAN`), correct the fact in `## Facts about the code` and the "
          "design that rests on it, and validate the Spec again, which rewrites the record "
          "with the new merge base")


def refusal(root, ticket):
    """Why the ticket cannot go on with its facts as they are, or None.

    The one sentence both callers print."""
    if not applies(root, ticket):
        return None
    try:
        stale = stale_facts(root, ticket)
    except CannotCheck as why:
        return "%s. %s." % (why, SETTLE)
    if not stale:
        return None
    return ("a fact the Spec of %s rests on no longer holds since the branch took the default "
            "branch, and is now unverified: %s. %s." % (
                ticket, ", ".join("%s (%s)" % (s["id"], s.get("code") or "?") for s in stale),
                SETTLE))
