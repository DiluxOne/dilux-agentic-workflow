#!/usr/bin/env python3
"""How the suite is split across CI jobs, asked of the suite (#137).

`scripts/verify_install.sh` ran whole in one job per (os, python) under a
15-minute limit it had grown into: 13–14 minutes on macOS, and a pull request
that broke nothing was cancelled at 15. It runs in units now, each pinned to
the checks it owes in `scripts/totals.d/` (read by `suite_totals.py`), and this file
holds the arithmetic once, the way `mutate.py --plan-shards` holds it for the
mutation list (#130):

  --plan            how many shards, as `$GITHUB_OUTPUT` lines
                    (`suite-shards=[1,…,N]`, `suite-count=N`)
  --slice I/N       the units shard I of N runs, in the suite's order
  --cover REPORT…   every unit ran in exactly one shard, with its pinned count

Always asked of the whole table, so a pull request runs in the shards main
runs, and a shard's slice is the same on every machine.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")

# What a check costs, measured: the whole suite took 13–14 minutes on a macOS
# runner for 734 checks with the steps that are not the suite on top, about a
# minute and a half per hundred checks once those left the job.
MINUTES_PER_CHECK = 1.5 / 100
# What every shard pays before its first check: the checkout, Python, Node, the
# Claude CLI and pyyaml, and the fixtures a unit builds on first use.
PREFLIGHT_MINUTES = 2.5
# What a shard should take. The job's limit is 15 minutes; a shard aimed at six
# stays under two fifths of it, so a slower runner or a few more checks never
# reach it. Growth adds shards, never minutes.
SHARD_TARGET_MINUTES = 6
# GitHub starts at most 256 jobs from a matrix, and the shard matrix runs over
# two systems and two Pythons.
MAX_SHARDS = 256 // 4


def units(suite=SUITE):
    """[(id, pinned checks)] the suite owes, in its order: the pins
    `suite_totals.py` adds up from `totals.d/` beside the suite (#144), base's
    units in base's order, then the units issues added in the order their
    `if unit <id>` appears in the suite."""
    reader = os.path.join(os.path.dirname(os.path.abspath(suite)), "suite_totals.py")
    r = subprocess.run([sys.executable, reader], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("%s refused the declared totals: %s" % (reader, r.stderr.strip()))
    base, new = [], []
    for line in r.stdout.splitlines():
        parts = line.split()
        if not parts or parts[0] != "unit":
            continue
        if len(parts) not in (3, 4) or not parts[2].isdigit() or parts[3:] not in ([], ["new"]):
            raise SystemExit("%s: %r is not `unit <id> <checks> [new]`" % (reader, line))
        (new if parts[3:] else base).append((parts[1], int(parts[2])))
    if not base and not new:
        raise SystemExit("%s declares no unit" % reader)
    with open(suite, encoding="utf-8") as fh:
        text = fh.read()

    def where(uid):
        m = re.search(r"^if unit %s;" % re.escape(uid), text, re.M)
        return m.start() if m else len(text)
    out = base + sorted(new, key=lambda u: where(u[0]))
    ids = [u for u, _ in out]
    dup = sorted({u for u in ids if ids.count(u) > 1})
    if dup:
        raise SystemExit("the totals pin these units twice: %s" % ", ".join(dup))
    return out


def estimate(checks):
    """Minutes a shard of `checks` checks takes, its preflight included."""
    return PREFLIGHT_MINUTES + checks * MINUTES_PER_CHECK


def assign(table, n):
    """The units of each of `n` shards: the heaviest unit first into the
    lightest shard (the lowest-numbered on a tie), each shard in the suite's
    order. Deterministic: the same table gives the same shards everywhere."""
    order = {u: i for i, (u, _) in enumerate(table)}
    shards = [[] for _ in range(n)]
    load = [0] * n
    for uid, pin in sorted(table, key=lambda u: (-u[1], order[u[0]])):
        k = min(range(n), key=lambda i: (load[i], i))
        shards[k].append(uid)
        load[k] += pin
    return [sorted(s, key=order.get) for s in shards]


def loads(table, n):
    pins = dict(table)
    return [sum(pins[u] for u in s) for s in assign(table, n)]


def plan(table):
    """The fewest shards whose heaviest one stays under the target time."""
    for n in range(1, MAX_SHARDS + 1):
        if estimate(max(loads(table, n))) <= SHARD_TARGET_MINUTES:
            return n
    heaviest = max(table, key=lambda u: u[1])
    raise SystemExit("no plan of at most %d shards keeps every shard under %d minutes: unit %s "
                     "alone owes %d checks. Split the unit." % (
                         MAX_SHARDS, SHARD_TARGET_MINUTES, heaviest[0], heaviest[1]))


def parse_shard(spec):
    try:
        i, n = (int(x) for x in spec.split("/"))
    except ValueError:
        raise SystemExit("--shard %s: expected I/N, as in 2/3" % spec)
    if not 1 <= i <= n <= MAX_SHARDS:
        raise SystemExit("--shard %s: I has to be between 1 and N, and N at most %d"
                         % (spec, MAX_SHARDS))
    return i, n


def read_report(path):
    """(shard spec, [(unit, count)]) from a report `verify_install.sh --report` wrote."""
    shard, ran = None, None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            key, _, value = line.partition(":")
            if key == "shard":
                shard = value.strip()
            elif key == "units ran":
                ran = []
                for item in value.split():
                    uid, _, count = item.partition("=")
                    if not count.isdigit():
                        raise SystemExit("%s: %r is not unit=count" % (path, item))
                    ran.append((uid, int(count)))
    if shard is None or ran is None:
        raise SystemExit("%s is not a suite report (no `shard:` or `units ran:` line)" % path)
    return shard, ran


def cover(table, reports):
    """Every unit ran in exactly one report, with its pinned count, and every
    shard ran the slice the table assigns it. Returns the problems found."""
    pins = dict(table)
    seen, problems, shards = {}, [], {}
    for path in reports:
        if not os.path.isfile(path):
            problems.append("%s: no such report" % path)
            continue
        shard, ran = read_report(path)
        print("%s (%s): %s" % (path, shard, " ".join("%s=%d" % r for r in ran)))
        if shard != "whole":
            i, n = parse_shard(shard)
            if shard in shards:
                problems.append("shard %s reported twice (%s and %s)" % (shard, shards[shard], path))
            shards[shard] = path
            want = assign(table, n)[i - 1]
            got = [u for u, _ in ran]
            if got != want:
                problems.append("shard %s ran %s, and the plan assigns it %s"
                                % (shard, " ".join(got) or "nothing", " ".join(want)))
        for uid, count in ran:
            if uid not in pins:
                problems.append("unit %s ran and is declared in no file of totals.d" % uid)
                continue
            if uid in seen:
                problems.append("unit %s ran twice (%s and %s)" % (uid, seen[uid], path))
            seen.setdefault(uid, path)
            if count != pins[uid]:
                problems.append("unit %s ran %d checks and is pinned to %d (%s)"
                                % (uid, count, pins[uid], path))
    counts = {s.split("/")[1] for s in shards}
    if len(counts) > 1:
        problems.append("the reports come from plans of different sizes: %s" % ", ".join(sorted(counts)))
    for uid, _ in table:
        if uid not in seen:
            problems.append("unit %s ran in no shard" % uid)
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--suite", default=SUITE, help="the suite whose units to plan (its totals are the suite_totals.py beside it)")
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--plan", action="store_true", help="print the shard count for $GITHUB_OUTPUT")
    what.add_argument("--slice", metavar="I/N", help="print the units shard I of N runs")
    what.add_argument("--cover", nargs="+", metavar="REPORT", help="check the shards' reports add up")
    args = ap.parse_args(argv)
    table = units(args.suite)
    if args.plan:
        n = plan(table)
        print("suite-shards=%s" % json.dumps(list(range(1, n + 1)), separators=(",", ":")))
        print("suite-count=%d" % n)
        return 0
    if args.slice:
        i, n = parse_shard(args.slice)
        print(" ".join(assign(table, n)[i - 1]))
        return 0
    problems = cover(table, args.cover)
    for p in problems:
        print("✗ %s" % p)
    if problems:
        return 1
    print("✓ every one of %d units ran once, with the %d checks pinned to them"
          % (len(table), sum(p for _, p in table)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
