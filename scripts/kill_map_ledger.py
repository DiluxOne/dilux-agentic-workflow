#!/usr/bin/env python3
"""The ledger of the checks no fault ever provokes.

`scripts/mutate.py --kill-map` records, for every fault, WHICH suite check
caught it. Crossed against every `bad` that `scripts/verify_install.sh` knows
how to say, what remains are the checks no fault provokes. Of those, nobody
knows whether they CAN fail — and a check that cannot fail reports green
because it has nothing else to say, not because it looked at anything. Five
shipped in this repository: they were finding themselves, and they surfaced by
accident while running mutations.

This file is NOT a report. A generated report that gets committed and never
regenerated is lying within two weeks, and an unbacked claim is exactly what
the rest of this repository hunts down. It is an EXPECTATION: the list somebody
already looked at, with the reason beside each line, and CI compares it against
reality.

  · One appears that is not on the list  → red. Write down why, or write it
    a fault.
  · One on the list disappears           → red. It can be measured now; out.

It is the language of SAST suppressions, for the same reason: it forbids
nothing, it forces it to be said out loud.

    python3 scripts/kill_map_ledger.py --parts <dir> --ledger docs/CHECKS-THAT-CANNOT-FAIL.md
    python3 scripts/kill_map_ledger.py --parts <dir> --ledger <f> --write   # regenerate
    python3 scripts/kill_map_ledger.py --parts <dir> --measure --run <url>  # the plan's figure

Every run also names each shard that took more than two thirds of its limit,
without failing for it (#181): the plan aims a shard at two thirds, so a shard
past it says the measured figure has fallen behind the suite, before a shard
reaches the limit and the ledger stops meaning anything. `--run` (the run the
parts came from) writes `kill_map_minutes.txt` from the parts, the slowest
minutes a fault over the shards, ready to commit to `scripts/` when it drifts.
"""
import argparse
import importlib.util
import json
import math
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")
HEAD = """# Checks that cannot fail

Generated against the suite by `scripts/kill_map_ledger.py`, and **compared** by
CI rather than trusted: this file is what somebody has already looked at, not a
report nobody regenerates.

Every line is a `bad "…"` of `scripts/verify_install.sh` that **no fault in
`scripts/mutate.py` provokes**. That does not prove it cannot fail — it proves
nothing measures whether it can. Either write a fault that makes it fire, or say
here why there is not one.

A check that cannot fail reports green because it has no other thing to say.

"""


MEASURED = "kill_map_minutes.txt"
RUN_URL = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/actions/runs/\d+$")


def _plan_constants():
    """The kill-map job's limit and the fraction the plan aims at, from mutate.py: one source."""
    spec = importlib.util.spec_from_file_location(
        "daw_mutate_for_ledger", os.path.join(ROOT, "scripts", "mutate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.KILL_MAP_LIMIT_MINUTES, mod.WARN_FRACTION


def read_parts(parts_dir):
    """Every shard's part, as (shard name, the part's JSON), in file order."""
    out = []
    for name in sorted(f for f in os.listdir(parts_dir) if f.endswith(".json")):
        with open(os.path.join(parts_dir, name), encoding="utf-8") as fh:
            part = json.load(fh)
        m = re.fullmatch(r"kill-map-(\d+)\.json", name)
        out.append(("shard %s" % m.group(1) if m else name, part))
    return out


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None


def slow_shards(parts, limit, fraction):
    """Name every shard that took more than `fraction` of `limit` minutes. Never fails the run.

    A part without a usable `seconds` is noted and skipped: the warning is a
    warning, and it does not get to crash the comparison it rides along with.
    """
    threshold = limit * fraction
    slow = []
    for shard, part in parts:
        seconds = _number(part.get("seconds")) if isinstance(part, dict) else None
        if seconds is None:
            print("note: %s records no `seconds`, so its time is not checked against the limit"
                  % shard)
            continue
        if seconds / 60 > threshold:
            slow.append((shard, seconds / 60))
    for shard, minutes in slow:
        line = ("%s took %.1f minutes, more than two thirds (%.0f) of its limit of %d minutes. "
                "The plan's measured figure has fallen behind the suite: commit the "
                "kill_map_minutes.txt this run measured." % (shard, minutes, threshold, limit))
        print("::warning::" + line)
        print(line)
    return slow


def measure(parts, run, margin=0.0):
    """The text of kill_map_minutes.txt: the slowest minutes a fault over the parts, with the run."""
    if not RUN_URL.match(run or ""):
        raise SystemExit("kill_map_ledger: --run %r is not a run's URL "
                         "(https://github.com/<owner>/<repo>/actions/runs/<id>)" % run)
    figures = [f for f in (_number(p.get("minutes_per_fault")) for _, p in parts
                           if isinstance(p, dict)) if f is not None and f > 0]
    if not figures:
        raise SystemExit("kill_map_ledger: no part records `minutes_per_fault`, so there is "
                         "nothing to measure")
    slowest = max(figures)
    minutes = math.ceil(round(slowest * (1 + margin) * 10, 6)) / 10
    note = ("# The minutes one fault (a whole `--no-fast` run of the suite) costs a kill-map "
            "shard, at the shard's own concurrency.\n"
            "# Written by `scripts/kill_map_ledger.py --measure --run <url>`: never edit it by "
            "hand. `scripts/mutate.py` sizes the kill-map shards from it.\n"
            "# The slowest of %d part(s): %.3f minutes a fault%s, rounded up to 0.1.\n"
            % (len(figures), slowest,
               ", plus a margin of %g%% for a sample smaller than a shard" % (margin * 100)
               if margin else ""))
    return note + "run %s\nminutes %.1f\n" % (run, minutes)


def declared_bads(text):
    """Every `bad "…"` the suite knows how to say."""
    return {m.group(1).strip() for m in re.finditer(r'\bbad\s+"((?:[^"\\]|\\.)*)"', text)}


def fired_from(parts_dir):
    """The checks that caught something, merging every shard's partials."""
    fired, seen_faults = set(), 0
    files = sorted(f for f in os.listdir(parts_dir) if f.endswith(".json"))
    if not files:
        raise SystemExit("kill_map_ledger: no partials in %s — a run that examined "
                         "nothing is not a pass" % parts_dir)
    for name in files:
        with open(os.path.join(parts_dir, name), encoding="utf-8") as fh:
            part = json.load(fh)
        for killers in (part.get("kills") or {}).values():
            seen_faults += 1
            fired |= set(killers if isinstance(killers, list) else [killers])
    if seen_faults == 0:
        raise SystemExit("kill_map_ledger: the partials record not a single fault")
    return fired, seen_faults, len(files)


def _longest_literal(msg):
    """The longest literal stretch of a declared message.

    Comparing the WHOLE message does not work, and not because of the
    variables: the shell eats pieces. `bad "inventing a 'pause:' entry…"`
    prints as "inventing a  entry…", without the quoted part. Demanding the
    full text counted that check as never fired while fault 454 fires it —
    the third time in one session that a number sounded like a finding and
    was measuring the formatting.

    The longest stretch is distinctive without being fragile: it survives the
    shell eating a piece for either of its two causes, and it is not so short
    that it matches anything at all.
    """
    # `$(...)` too, not only `$VAR`. Without it, "expected $EXPECT_SKILLS
    # skills, found $(n "$SELF/skills/*/SKILL.md")" left the glob's path as the
    # longest stretch — which never appears in the output — and the four pinned
    # counts read as never fired RIGHT after the fault that fires them was
    # written. The fourth version of the same class of error.
    # …and the UNCLOSED `$(`. `declared_bads` extracts the message with an
    # expression that ends at the first double quote, so "found $(n "$SELF/…")"
    # is cut at `found $(n `. That remainder glued to the literal made the
    # longest stretch something that never appears — and the four pinned counts
    # read as never fired with the kill recorded two lines below in the same
    # file.
    # …and the stretches between BACKTICKS. An unescaped `bad "… \`mkdir
    # .daw\` …"` is command substitution to bash: the message prints WITHOUT
    # that part, so the declared literal cannot match the output. Three entries
    # sat here because of that and not because of a hole — the very ✗ that
    # fires them was on the map, with the gap in the middle.
    parts = re.split(
        r"\$\([^)]*\)|\$\(|\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*|\$\d+|'[^']*'|`[^`]*`|\\?\"",
        msg)
    best = max((p.strip() for p in parts), key=len, default="")
    return best if len(best) >= 12 else ""


def _as_pattern(msg):
    """The declared message as an expression: each `$VAR` is whatever it interpolates.

    Comparing by the prefix up to the first `$` sounds reasonable and is not:
    a message that STARTS with a variable — "$label blocks…", and there are
    many — has an empty prefix, and every empty-prefix message counted as
    never fired. The first real run said 92 and part of it was this: another
    number that sounds like a finding and measures the formatting. The
    variable is a wildcard now, and what gets compared is the whole shape.
    """
    parts = re.split(r"\$\([^)]*\)|\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*|\$\d+", msg)
    rx = ".*".join(re.escape(p) for p in parts if p != "")
    return re.compile(rx if rx else r"(?!x)x")   # no literals, matches nothing


def never_fired(declared, fired):
    """The `bad`s that no observed ✗ line satisfies."""
    out = []
    for msg in sorted(declared):
        pat = _as_pattern(msg)
        if any(pat.search(f) for f in fired):
            continue
        lit = _longest_literal(msg)
        if lit and any(lit in f for f in fired):
            continue
        out.append(msg)
    return out


def _key(msg):
    """The shape an entry is compared by.

    The file is markdown and entries sit between backticks, so a message that
    CARRIES backticks cannot be written verbatim — they become single quotes.
    Read back, it no longer matches the declared one, and seven entries showed
    up at once as "new" and as "already measurable": the ledger contradicted
    itself. Both sides compare through this key.
    """
    return msg.replace("`", "'").replace("\\", "").strip()


def read_ledger(path):
    if not os.path.exists(path):
        return None
    entries = set()
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^- \[( |x)\] `(.+?)`\s*$", line.rstrip())
        if m:
            entries.add(_key(m.group(2)))
    return entries


def render(entries, previous_reasons, faults, shards):
    lines = [HEAD, "<!-- %d fault(s) across %d shard(s) -->\n" % (faults, shards)]
    for msg in sorted(entries):
        lines.append("- [ ] `%s`\n" % _key(msg))
        reason = previous_reasons.get(_key(msg))
        lines.append("      %s\n" % (reason or "**Unjustified.** Write it a fault in "
                                               "`scripts/mutate.py`, or say here why it has "
                                               "none."))
    return "".join(lines)


def reasons_from(path):
    out, current = {}, None
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^- \[( |x)\] `(.+?)`\s*$", line.rstrip())
        if m:
            current = m.group(2)
        elif current and line.startswith("      "):
            out[_key(current)] = line.strip()
            current = None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts", required=True, help="directory holding the kill-map-*.json")
    ap.add_argument("--ledger")
    ap.add_argument("--write", action="store_true", help="regenerate instead of comparing")
    ap.add_argument("--run", help="the URL of the run the parts came from: also writes "
                                  "%s, the plan's measured figure" % MEASURED)
    ap.add_argument("--measure", action="store_true",
                    help="only write %s (with --run), and compare nothing" % MEASURED)
    ap.add_argument("--margin", type=float, default=0.0,
                    help="with --run: add this fraction to the figure (a sample smaller than "
                         "a shard), and say so in the file")
    args = ap.parse_args()
    if args.measure and not args.run:
        ap.error("--measure writes the figure with the run it came from: give --run <url>")
    if not args.measure and not args.ledger:
        ap.error("--ledger is required, unless --measure")
    if not 0 <= args.margin <= 1:
        ap.error("--margin is a fraction between 0 and 1")

    parts = read_parts(args.parts) if os.path.isdir(args.parts) else []
    slow_shards(parts, *_plan_constants())
    if args.run:
        try:
            text = measure(parts, args.run, args.margin)
        except SystemExit as exc:
            if args.measure:
                raise
            # Riding along with the comparison, a measurement that cannot be
            # taken is said and does not decide the comparison's result.
            print("::warning::%s" % exc)
        else:
            with open(MEASURED, "w", encoding="utf-8") as fh:
                fh.write(text)
            print("wrote %s:\n%s" % (MEASURED, text))
    if args.measure:
        return 0

    suite = open(SUITE, encoding="utf-8").read()
    declared = declared_bads(suite)
    fired, faults, shards = fired_from(args.parts)
    dead = set(never_fired(declared, fired))

    with open("kill-map-merged.json", "w", encoding="utf-8") as fh:
        json.dump({"declared": len(declared), "fired": sorted(fired),
                   "never_fired": sorted(dead), "faults": faults, "shards": shards},
                  fh, indent=2)

    print("%d of %d `bad`s fired under some fault; %d did not."
          % (len(declared) - len(dead), len(declared), len(dead)))

    if args.write:
        os.makedirs(os.path.dirname(args.ledger) or ".", exist_ok=True)
        with open(args.ledger, "w", encoding="utf-8") as fh:
            fh.write(render(dead, reasons_from(args.ledger), faults, shards))
        print("wrote %s with %d entry(ies)" % (args.ledger, len(dead)))
        return 0

    known = read_ledger(args.ledger)
    if known is None:
        print("\n%s does not exist. Generate it with --write and justify every line." % args.ledger,
              file=sys.stderr)
        return 1

    keyed = {_key(m): m for m in dead}
    new = sorted(keyed[k] for k in set(keyed) - known)
    gone = sorted(known - set(keyed))
    if not new and not gone:
        print("the ledger describes the suite: %d entry(ies)." % len(known))
        return 0
    if new:
        print("\n%d check(s) no fault provokes and the ledger does not carry. Write them "
              "a fault, or the reason:" % len(new), file=sys.stderr)
        for m in new:
            print("  + %s" % m[:110], file=sys.stderr)
    if gone:
        print("\n%d ledger entry(ies) that CAN be measured now. Take them out:" % len(gone),
              file=sys.stderr)
        for m in gone:
            print("  - %s" % m[:110], file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
