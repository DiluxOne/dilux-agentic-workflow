#!/usr/bin/env python3
"""The ledger of the checks no fault ever provokes.

Every `bad` that `scripts/verify_install.sh` knows how to say is either the
catcher of some fault, named by a line of `scripts/catchers.d/` (#233), or in
`docs/CHECKS-THAT-CANNOT-FAIL.md` with the reason why none is. Of a check that is
in neither, nobody knows whether it CAN fail — and a check that cannot fail
reports green because it has nothing else to say, not because it looked at
anything. Five shipped in this repository: they were finding themselves, and they
surfaced by accident while running mutations.

The ledger is NOT a report. A generated report that gets committed and never
regenerated is lying within two weeks, and an unbacked claim is exactly what
the rest of this repository hunts down. It is an EXPECTATION: the list somebody
already looked at, with the reason beside each line, and CI compares it against
the lines.

  · A `bad` in neither  → red. Write it a fault, with its line, or the reason.
  · A `bad` in both     → red. A fault provokes it now: out of the ledger.

It reads the tree and runs nothing. It took a whole run of the suite for every
fault, until a line said which check catches it; that the line is true is what
`mutate.py` asks when it judges the fault.

    python3 scripts/kill_map_ledger.py --ledger docs/CHECKS-THAT-CANNOT-FAIL.md
"""
import argparse
import importlib.util
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")


def _mutate():
    """`mutate.py`, for its list and for the one reader of the faults' lines."""
    spec = importlib.util.spec_from_file_location(
        "daw_mutate_for_ledger", os.path.join(ROOT, "scripts", "mutate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def declared_bads(text):
    """Every `bad "…"` the suite knows how to say."""
    catchers = _mutate()._sibling("catchers")
    return {bad for bads in catchers.declared(text).values() for bad in bads}


def named(declared, texts, names):
    """The DECLARED checks that one of TEXTS, the words of the faults' lines, names."""
    texts = set(texts)
    return {bad for bad in declared if bad in texts or any(names(t, bad) for t in texts)}


def _key(msg):
    """The shape an entry is compared by.

    The file is markdown and entries sit between backticks, so a message that
    CARRIES backticks cannot be written verbatim — they become single quotes.
    Read back, it no longer matches the declared one, and seven entries showed
    up at once as "new" and as "already measurable": the ledger contradicted
    itself. Both sides compare through this key.
    """
    return msg.replace("`", "'").replace("\\", "").strip()


ENTRY = re.compile(r"^- \[( |x)\] `(.+?)`\s*$")


def reasons_from(path):
    """{entry: the reason written under it, or None}."""
    out, current = {}, None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            m = ENTRY.match(line.rstrip())
            if m:
                current = _key(m.group(2))
                out[current] = None
            elif current and line.startswith("      ") and line.strip():
                out[current] = line.strip()
                current = None
    return out


def read_ledger(path):
    """The entries of the ledger, by their shape."""
    return set(reasons_from(path))


def compare(declared, caught, ledger):
    """[(what is wrong, the checks it is wrong with, how it is put right)]."""
    keyed = {_key(m): m for m in declared}
    caught = {_key(m) for m in caught}
    return [(what, sorted(which), fix) for what, which, fix in (
        ("no fault provokes and the ledger does not carry",
         [keyed[k] for k in set(keyed) - caught - set(ledger)],
         "Write each a fault, with its line in scripts/catchers.d/, or the reason in the ledger."),
        ("the ledger carries and a line of scripts/catchers.d/ names",
         set(ledger) & caught, "A fault provokes them now: take them out of the ledger."),
        ("the ledger carries and the suite does not have", set(ledger) - set(keyed),
         "Take them out of the ledger, or write them as the suite says them."),
        ("the ledger carries with no reason", [k for k, why in ledger.items() if not why],
         "Say under each why no fault provokes it.")) if which]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ledger", required=True)
    args = ap.parse_args()
    if not os.path.isfile(args.ledger):
        raise SystemExit("%s does not exist" % args.ledger)
    mutate = _mutate()
    with open(SUITE, encoding="utf-8") as fh:
        declared = declared_bads(fh.read())
    lines = mutate.read_catchers()
    caught = named(declared, [c.what for asked in lines.values() for c in asked if c.kind == "check"],
                   mutate._sibling("catchers").names)
    print("%d of %d `bad`s are the catcher of some fault." % (len(caught), len(declared)))
    ledger = reasons_from(args.ledger)
    problems = compare(declared, caught, ledger)
    for what, which, fix in problems:
        print("\n%d check(s) %s. %s" % (len(which), what, fix), file=sys.stderr)
        for m in which:
            print("  · %s" % m, file=sys.stderr)
    if not problems:
        print("the ledger describes the rest: %d entry(ies), each with its reason." % len(ledger))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
