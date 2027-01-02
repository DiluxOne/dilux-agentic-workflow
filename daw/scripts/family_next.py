#!/usr/bin/env python3
"""DAW — the walk's conductor: what is the initiative's next step, per the forge.

The launch plan told the developer to walk the family by hand — cd, prompt,
wait, cd again — and the walk stalled at every handoff, because "what now?"
had to be reconstructed from a table and a set of pull requests. This script
IS that reconstruction, deterministic and fresh: it reads the ticket's record
on the registry branch (#107: its parts, written by `daw split`), or, for an
initiative opened before, the index at the workspace's origin; asks the forge
which children actually merged (`forge.merged_pr_for`), and hands back
exactly one verdict:

  next     — the first row whose every dependency is MERGED at the forge and
             whose own work is not: the repo to walk to, with the command.
  waiting  — no row is unblocked: each pending row named with the dependency
             it waits on and that dependency's forge state.
  update   — a row's child PR IS merged but the index still says otherwise:
             the truthful next step is the row update, and it is named first
             (an index behind the forge misleads every later question).
  unchecked — every part is over, and nobody checked them together (#157): what
             is missing, by name, with the command.
  all-done — every row done or declared out: the initiative is ready to close.

The decision is a pure function over (rows, forge answers) — tested and
mutated as such. The forge is asked, never trusted from the index: a row's
`Status` says what somebody recorded; a MERGED pull request says what
happened. Where the two disagree, the forge wins and the index is the bug.

A ticket split by part (#156) is walked by letter: each part is asked of the
forge by its own ticket (`FEAT-009a`), so the merge of one never answers for
another in the same repository.

Usage:
  python3 family_next.py <TICKET> [--root .]
  python3 family_next.py --ticket <TICKET> [--root .]
"""
import argparse
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import importlib.util as _ilu                                 # noqa: E402

_here = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    spec = _ilu.spec_from_file_location(name, os.path.join(_here, filename))
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_vt = _load("daw_vt", "validate-transition.py")
_fip = _load("daw_fip", "family_index_pr.py")


def decide(rows, merged, closed=True):
    """The verdict, as a pure function.

    `rows`: parse_family_rows output, in index order. `merged`: {short_name:
    pr_number_or_None} — the forge's answer per row's repo. `closed`: whether
    nothing is owed once the rows are over; False for a ticket split by part
    that nobody checked with its parts together. Returns a dict with `kind` in
    (next | update | waiting | unchecked | all-done) and its payload.

    Order of questions, and why:
      1. An index row behind the forge (child merged, row not done) is
         answered FIRST — every other verdict computed over a stale index
         inherits its lie.
      2. Then the first not-done row whose dependencies are all MERGED at
         the forge — dependencies are satisfied by MERGES, never by another
         row's recorded status.
      3. Nothing unblocked → waiting, each blocker named.
      4. Nothing pending at all → all-done, or unchecked when not `closed`.
    """
    def short(name):
        return name.rsplit("/", 1)[-1]

    def out_of_play(r):
        return r["done"] or r["status"].startswith(("dropped", "descartado"))

    stale = [r for r in rows if not out_of_play(r) and merged.get(short(r["repo"]))]
    if stale:
        r = stale[0]
        return {"kind": "update", "repo": r["repo"], "ticket": r["ticket"],
                "pr": merged[short(r["repo"])]}

    pending = [r for r in rows if not out_of_play(r)]
    if not pending:
        return {"kind": "all-done" if closed else "unchecked"}

    for r in pending:
        blockers = [d for d in r["deps"] if not merged.get(short(d))]
        if not blockers:
            return {"kind": "next", "repo": r["repo"], "ticket": r["ticket"],
                    "scope": r["scope"]}
    waits = [{"repo": r["repo"],
              "on": [d for d in r["deps"] if not merged.get(short(d))]}
             for r in pending]
    return {"kind": "waiting", "waits": waits}


def ready(rows, merged):
    """The PARALLEL set: every row that may run right now, in index order.

    A row is ready when it is still in play, its own child has not merged
    (a merged child is a stale row — decide() answers that first), and every
    dependency is MERGED at the forge. Two ready rows are independent by
    construction — each child runs standing in its OWN clone, so the only
    thing they could ever share is the workspace index, and every write to
    that travels through the forge. Ready-ness is the forge's word, never
    the index's: same law as decide(), stated twice because this set is what
    a parallel launch trusts."""
    out = []
    for r in rows:
        if r["done"] or r["status"].startswith(("dropped", "descartado")):
            continue
        if merged.get(r["repo"].rsplit("/", 1)[-1]):
            continue
        deps_short = [d.rsplit("/", 1)[-1] for d in r["deps"]]
        if all(merged.get(d2) for d2 in deps_short):
            out.append(r)
    return out


def parallel_block(listos, siblings, ticket):
    """The `∥ EN PARALELO` offer as text, or None when only one part is
    ready — pure, so the offer's existence and its per-clone lines are
    pinned by tests instead of trusted."""
    if len(listos) < 2:
        return None
    out = ["\n∥ EN PARALELO — %d partes tienen todas sus dependencias "
           "mergeadas y pueden correr a la vez, cada una PARADA en su "
           "propio clon:" % len(listos)]
    for r in listos:
        s = r["repo"].rsplit("/", 1)[-1]
        out.append("  · cd %s   →   Implementá mi parte de %s"
                   % (os.path.join(siblings, s), r["ticket"] or ticket))
    out.append("  (en paralelo solo si tu herramienta orquesta subprocesos; "
               "si no, en este orden — el conductor re-consultado tras cada "
               "merge da lo mismo)")
    return "\n".join(out)


def _dup_shorts(rows):
    """Short names two rows share — the collision that would cross their
    forge answers, refused before any verdict is computed over it."""
    shorts = [r["repo"].rsplit("/", 1)[-1] for r in rows]
    return sorted({s for s in shorts if shorts.count(s) > 1})


def _read_index(root, ticket):
    """The index at the workspace's origin — fetched, then read from the ref.
    A clone beside this repository that is another one's is refused
    (`daw_family`) before it is fetched."""
    import daw_family
    slug = _fip._ws_slug(root)
    if not slug:
        return None, None, "cannot resolve the workspace repository from here"
    own = _fip._ws_map(root)
    ws = root if own else daw_family.beside(root, slug)
    try:
        if not (os.path.isdir(os.path.join(ws, ".git")) if own
                else daw_family.checked(ws, slug)):
            return None, None, "the workspace clone %s is not there: clone %s there" % (ws, slug)
        # What is here may be older than the index: the next step is never
        # told from it as if it were today's.
        if ask.remote_url(ws) is not None:
            ask.git(ws, "fetch", "--quiet", "origin", act=True, timeout=120).must()
        # The workspace's OWN default branch — a master-default workspace made
        # a hardcoded origin/main fail every read with a misleading error.
        default = ask.default_branch(ws) or "main"
        text = ask.file_at(ws, "refs/remotes/origin/" + default,
                           "docs/daw/prd/prd-%s.md" % ticket, timeout=60)
    except daw_family.Refused as why:
        return None, None, str(why)
    except ask.CouldNotAsk as why:
        return None, None, "the index of %s could not be read: %s" % (slug, why)
    if text is None:
        return None, None, ("no docs/daw/prd/prd-%s.md at %s's origin/%s — is "
                            "%s the initiative's id, and is its index merged?"
                            % (ticket, slug, default, ticket))
    return slug, text, None


def _read_record(root, ticket):
    """`ticket`'s record from the registry branch (#107): fetched, then read
    from its tracking ref. `(record or None, note or None)`; a registry that
    cannot be fetched is read at the local ref, and the note says so."""
    import daw_tickets
    note = None
    try:
        daw_tickets.fetch(root)
    except daw_tickets.Failed as why:
        note = "the registry could not be fetched, so it is read at the local ref: %s" % why
    try:
        return daw_tickets.load(root, ticket), note
    except daw_tickets.Invalid as why:
        return None, "the ticket record breaks its schema: %s" % why
    except daw_tickets.Failed as why:
        return None, "the ticket record could not be read: %s" % why


def _record_rows(rec, ticket):
    """The record's parts in the shape `decide()` reads."""
    return [{"repo": p["repo"], "ticket": ticket, "scope": "", "deps": list(p["depends"]),
             "status": p["status"], "done": p["status"] == "done", "raw": ""}
            for p in rec["parts"]]


def walk_record(root, ticket, rec, note=None):
    """The walk over a split record: each slug part asked of the forge with
    `forge.merged_pr_for`, then the same verdict as the index's. Exit code."""
    import forge
    rows = _record_rows(rec, ticket)
    dup = _dup_shorts(rows)
    if dup:
        print("family_next: two parts share the short name %s — the walk keys the forge's "
              "answers by short name, and a collision crosses their merges."
              % ", ".join(dup), file=sys.stderr)
        return 2
    if note:
        print("family_next: " + note, file=sys.stderr)
    merged = {}
    for r in rows:
        short = r["repo"].rsplit("/", 1)[-1]
        if r["status"].startswith("dropped"):
            merged[short] = None             # out of play: nothing to ask
            continue
        why = []
        pr = forge.merged_pr_for(r["repo"], ticket, cwd=root, why=why)
        if pr is forge.NO_VERDICT:
            # A failed question is not "not merged": that false answer would
            # steer the walk off finished work. No word, no verdict.
            print("family_next: no verdict: the forge could not say whether a pull request "
                  "naming %s merged in %s: %s"
                  % (ticket, r["repo"], (why[0] if why else "no reason given")[:300]),
                  file=sys.stderr)
            return 2
        merged[short] = pr

    print("Ticket %s — %d part(s), per the forge:" % (ticket, len(rows)))
    for r in rows:
        pr = merged[r["repo"].rsplit("/", 1)[-1]]
        print("  · %-28s record: %-24s forge: %s"
              % (r["repo"], r["status"], ("PR #%s merged" % pr) if pr else "no merge"))

    verdict = decide(rows, merged)
    siblings = os.path.dirname(os.path.abspath(root))
    if verdict["kind"] == "update":
        print("\n➡ FIRST the record's truth: `%s` merged (PR #%s) and its row does not say so."
              % (verdict["repo"], verdict["pr"]))
        print("  python3 .daw/scripts/daw.py part %s %s --status done"
              % (ticket, verdict["repo"]))
    elif verdict["kind"] == "next":
        short = verdict["repo"].rsplit("/", 1)[-1]
        print("\n➡ NEXT: `%s` (its dependencies are merged)." % verdict["repo"])
        print("  cd %s   →   Implement my part of %s" % (os.path.join(siblings, short), ticket))
        block = parallel_block(ready(rows, merged), siblings, ticket)
        if block:
            print(block)
    elif verdict["kind"] == "waiting":
        print("\n⏳ Nothing is unblocked:")
        for w in verdict["waits"]:
            print("  · %s waits for the merge of %s" % (w["repo"], ", ".join(w["on"])))
    else:
        print("\n✅ Every part is done or dropped: the ticket is ready to close.")
    return 0


def _where(row, siblings, apart):
    """How to stand where a part is worked: its repository's clone, or, when
    another part is ready in that repository too, a checkout of its own."""
    clone = shlex.quote(os.path.join(siblings, row["slug"].rsplit("/", 1)[-1]))
    if not apart:
        return "cd %s" % clone
    return "cd %s && python3 .daw/scripts/ticket_worktree.py open --ticket %s" % (
        clone, row["ticket"])


def walk_parts(root, rec, note=None):
    """The walk over a record split by part (#156): the rows `decide()` and
    `ready()` read are keyed by letter, and each part not dropped is asked of the
    forge by its repository and its own ticket. Exit code."""
    import daw_tickets
    import daw_whole
    import forge
    ticket = rec["id"]
    rows = [{"repo": p["part"], "ticket": p["ticket"], "slug": p["repo"], "scope": "",
             "deps": list(p["depends"]), "status": p["status"], "done": p["status"] == "done",
             "raw": ""} for p in rec["parts"]]
    if note:
        print("family_next: " + note, file=sys.stderr)
    merged = {}
    for r, part in zip(rows, rec["parts"]):
        if daw_tickets.is_dropped(part):
            merged[r["repo"]] = None         # out of play: nothing to ask
            continue
        why = []
        pr = forge.merged_pr_for(r["slug"], r["ticket"], cwd=root, why=why)
        if pr is forge.NO_VERDICT:
            # As in `walk_record`: no word of the forge, no verdict.
            print("family_next: no verdict: the forge could not say whether a pull request "
                  "naming %s merged in %s: %s"
                  % (r["ticket"], r["slug"], (why[0] if why else "no reason given")[:300]),
                  file=sys.stderr)
            return 2
        merged[r["repo"]] = pr
    verdict = decide(rows, merged, closed=daw_whole.unchecked(rec) is None)
    said = None
    if verdict["kind"] == "unchecked":
        try:
            merges, unmerged = daw_whole.asked(root, rec)
        except daw_whole.NoVerdict as why:
            print("family_next: no verdict: %s" % why, file=sys.stderr)
            return 2
        said = daw_whole.unchecked(rec, daw_whole.numbers_of(merges), unmerged)

    print("Ticket %s — %d part(s), per the forge:" % (ticket, len(rows)))
    for r in rows:
        print("  · %s  %-12s %-28s record: %-24s forge: %s" % (
            r["repo"], r["ticket"], r["slug"], r["status"],
            "PR #%s merged" % merged[r["repo"]] if merged[r["repo"]] else "no merge"))

    by_letter = {r["repo"]: r for r in rows}
    siblings = os.path.dirname(os.path.abspath(root))
    if verdict["kind"] == "update":
        print("\n➡ FIRST the record's truth: part `%s` merged (PR #%s) and its row does not say so."
              % (verdict["repo"], verdict["pr"]))
        print("  python3 .daw/scripts/daw.py part %s %s --status done" % (ticket, verdict["repo"]))
    elif verdict["kind"] == "next":
        able = ready(rows, merged)
        clones = [r["slug"].rsplit("/", 1)[-1] for r in able]
        where = {r["repo"]: _where(r, siblings, clones.count(clone) > 1)
                 for r, clone in zip(able, clones)}
        first = by_letter[verdict["repo"]]
        print("\n➡ NEXT: part `%s`, %s in %s (its dependencies are merged)."
              % (first["repo"], first["ticket"], first["slug"]))
        print("  %s   →   Implement %s" % (where[first["repo"]], first["ticket"]))
        if len(able) > 1:
            print("\n∥ IN PARALLEL — %d parts have every dependency merged, and may be worked at "
                  "the same time, each in its own checkout:" % len(able))
            for r in able:
                print("  · %s in %s: %s" % (r["ticket"], r["slug"], where[r["repo"]]))
            print("  (only when your tool runs sessions side by side; if not, in this order)")
    elif verdict["kind"] == "waiting":
        print("\n⏳ Nothing is unblocked:")
        for w in verdict["waits"]:
            print("  · %s waits for the merge of %s" % (w["repo"], ", ".join(w["on"])))
    elif verdict["kind"] == "unchecked":
        print("\n⏳ " + said)
    else:
        print("\n✅ Every part is done or dropped: the ticket is ready to close.")
    return 0


def _parent_of(root, ticket, rec, note):
    """`(the record by part, note)` when `ticket` is the ID of one of its parts:
    the walk is its parent's, whoever asks. Else `rec` and `note` as they are."""
    import daw_tickets
    if rec is not None:
        return rec, note
    try:
        found = daw_tickets.part_of(root, ticket)
    except (daw_tickets.Invalid, daw_tickets.Failed) as why:
        return rec, "the record of the ticket %s is a part of could not be read: %s" % (ticket, why)
    return (found[0] if found else rec), note


def main():
    ap = argparse.ArgumentParser()
    asked = ap.add_mutually_exclusive_group(required=True)
    asked.add_argument("id", nargs="?", metavar="TICKET")
    asked.add_argument("--ticket")
    ap.add_argument("--root", default=".")
    args = ap.parse_args()
    args.ticket = args.ticket or args.id
    root = os.path.abspath(args.root)

    # #107: a ticket born in the registry holds its parts in its record; an
    # initiative opened before keeps its index, read below as it always was.
    rec, note = _parent_of(root, args.ticket, *_read_record(root, args.ticket))
    import daw_tickets
    if daw_tickets.by_part(rec):
        return walk_parts(root, rec, note)
    if daw_tickets.is_split(rec):
        return walk_record(root, args.ticket, rec, note)
    if note:
        # The index answers below, and a record nobody could read may say more.
        print("family_next: " + note, file=sys.stderr)

    slug, text, err = _read_index(root, args.ticket)
    if err:
        print("family_next: " + err, file=sys.stderr)
        return 2
    rows = _vt.parse_family_rows(text)
    if not rows:
        print("family_next: the index carries no readable rows.", file=sys.stderr)
        return 2

    dup = _dup_shorts(rows)
    if dup:
        print("family_next: two rows share the short name %s — the walk keys "
              "the forge's answers by short name, and a collision crosses "
              "their merges. Make the rows distinct." % ", ".join(dup),
              file=sys.stderr)
        return 2

    # The forge's silence is not a "no merge": offline, every child reads as
    # unmerged and the conductor speaks confident, wrong verdicts. One probe;
    # if the forge cannot answer, neither can this tool.
    probe = ask.gh(root, "pr", "list", "--repo", slug, "--limit", "1", "--json", "number",
                   timeout=120)
    if not probe.asked:
        print("family_next: el forge no contesta (%s) — sin su palabra no hay "
              "veredicto." % str(probe.failure).rstrip("."), file=sys.stderr)
        return 2

    owner = slug.split("/", 1)[0]
    merged = {}
    for r in rows:
        short = r["repo"].rsplit("/", 1)[-1]
        child = r["repo"] if "/" in r["repo"] else "%s/%s" % (owner, short)
        pr, forge_err = _fip._merged_child_pr(child, r["ticket"] or args.ticket)
        if forge_err:
            # A failed question is not "sin merge": that false answer would
            # steer the walk off finished work. No word, no verdict.
            print("family_next: " + _fip._unasked(child, r["ticket"] or args.ticket,
                                                  forge_err), file=sys.stderr)
            return 2
        merged[short] = pr

    print("Iniciativa %s — %d parte(s), según el forge:" % (args.ticket, len(rows)))
    for r in rows:
        short = r["repo"].rsplit("/", 1)[-1]
        forge = ("PR #%s MERGEADO" % merged[short]) if merged[short] else "sin merge"
        print("  · %-28s índice: %-24s forge: %s" % (short, r["status"], forge))

    verdict = decide(rows, merged)
    siblings = os.path.dirname(os.path.abspath(root))
    if verdict["kind"] == "update":
        short = verdict["repo"].rsplit("/", 1)[-1]
        print("\n➡ PRIMERO la verdad del índice: `%s` ya mergeó (PR #%s) y su fila "
              "no lo dice." % (short, verdict["pr"]))
        print("  python3 .daw/scripts/family_index_pr.py update-row --ticket %s "
              "--repo-row %s --status done" % (args.ticket, short))
    elif verdict["kind"] == "next":
        short = verdict["repo"].rsplit("/", 1)[-1]
        print("\n➡ SIGUIENTE: `%s` — %s (dependencias mergeadas)."
              % (short, verdict["scope"]))
        print("  cd %s   →   Implementá mi parte de %s"
              % (os.path.join(siblings, short), verdict["ticket"] or args.ticket))
        block = parallel_block(ready(rows, merged), siblings, args.ticket)
        if block:
            print(block)
    elif verdict["kind"] == "waiting":
        print("\n⏳ Nada desbloqueado:")
        for w in verdict["waits"]:
            print("  · %s espera el merge de %s"
                  % (w["repo"].rsplit("/", 1)[-1], ", ".join(w["on"])))
    else:
        print("\n✅ Todas las partes cerradas o declaradas — la iniciativa está "
              "lista para cerrarse en el workspace.")
    return 0


if __name__ == "__main__":
    sys.exit(ask.answered("family_next", main))
