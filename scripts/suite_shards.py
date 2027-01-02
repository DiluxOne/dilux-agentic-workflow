#!/usr/bin/env python3
"""How the suite is split across CI jobs, asked of the suite (#137).

`scripts/verify_install.sh` ran whole in one job per (os, python) under a
15-minute limit it had grown into: 13–14 minutes on macOS, and a pull request
that broke nothing was cancelled at 15. It runs in units now, each pinned to
the checks it owes in `scripts/totals.d/` (read by `suite_totals.py`), and this file
holds the arithmetic once, the way `mutate.py --plan-shards` holds it for the
mutation list (#130):

  --plan            how many shards, as `$GITHUB_OUTPUT` lines
                    (`suite-shards=[1,…,N]`, `suite-count=N`, `suite-costs-key=K`)
  --slice I/N       the units shard I of N runs, in the suite's order
  --cover REPORT…   every unit ran in exactly one shard, with its pinned count,
                    every test file and guard in exactly one part; a shard past
                    two thirds of its limit is a `::warning::`, never a failure

The two checks that outgrew a shard run in parts, units of their own (#173):

  --parts                   P, how many parts `tests/` needs by what its files cost
  --tests I/P               the test files of part I of `tests/`
  --run-tests I/P           run them with pytest (`--record FILE`: what ran)
  --guards I/M -- ARGS…     run part I of the guards the suite hands on stdin
  --measure --run URL R…    `suite_costs.txt` from a run's macOS reports

The units are weighed in minutes, measured on macOS and kept in
`suite_costs.txt`; a unit with no measured cost takes what its checks cost
today, and is named on stderr. A test file or a guard with no measured cost
takes the largest of its kind: that guess may add shards, and never refuses the
plan (#246). Every weight is a whole number of thousandths of a minute: a sum
of floats differs between Python versions (3.12 sums with compensation, 3.11
does not), and a tie the plan breaks one way on one Python and the other way on
another runs a split the gate refuses.

`--costs FILE --costs-key KEY` weighs with what a green run on `main` kept
instead (#275). `--plan` reads it as data, and uses `suite_costs.txt` when it
cannot; everything else a run asks reads the one its plan used, or stops.

Always asked of the whole table, so a shard's slice is the same on every
machine that weighs with the same costs.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")

# What a check costs, measured: the whole suite took 13–14 minutes on a macOS
# runner for 734 checks with the steps that are not the suite on top, about a
# minute and a half per hundred checks once those left the job. It is what a
# unit costs today, and a unit with no measured cost never costs less (#173).
MINUTES_PER_CHECK = 1.5 / 100
# The plan's unit of weight: a thousandth of a minute, so every weight is an
# int and every sum the same on every Python (#173).
MILLI = 1000


def milli(minutes):
    """`minutes` as a whole number of thousandths of a minute."""
    return int(round(minutes * MILLI))


MILLI_PER_CHECK = milli(MINUTES_PER_CHECK)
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
# The unit that stands for `tests/` in `totals.d/`: one pin, which each of its
# parts owes, and no number of parts, because that follows from the costs (#275).
TESTS_UNIT = "tests"
# The shard job's `timeout-minutes` in verify.yml (a test keeps them equal), and
# the share of it past which the gate says so, naming the shard, its slowest
# unit and their times, without failing (#173).
JOB_LIMIT_MINUTES = 15
WARN_FRACTION = 2 / 3
# What a unit alone in its shard may take, its preflight included, before the
# plan is refused: the same two thirds, in whole minutes. Under the six of the
# target nothing is said; between the two it has a shard of its own (#275).
ALONE_LIMIT_MINUTES = JOB_LIMIT_MINUTES * 2 // 3
# What a test file or a guard costs when nothing of its kind was measured.
UNMEASURED_ITEM_MINUTES = 0.5
# The measured costs, beside the suite: `run <url>`, then `unit <id> <minutes>`,
# `test <path> <minutes>` and `guard <name> <minutes>` (#173).
COSTS_NAME = "suite_costs.txt"
# A test path or a guard name reaches a `::warning::` line and pytest's argument
# list: nothing that could carry a newline, `::` or an option.
SAFE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")
# A number of minutes as `--measure` writes it: no sign, exponent, `inf` or `nan`.
MINUTES = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")
# The key a green `verify` on `main` saves its costs under in the GitHub Actions
# cache, and the address of a run, which has to be the key's own (#275).
COSTS_KEY = re.compile(r"^suite-costs-([1-9][0-9]*)-[1-9][0-9]*\Z")
RUN_ADDRESS = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/actions/runs/"
                         r"([1-9][0-9]*)\Z")
PART_UNIT = re.compile(r"^(tests|guards)-([1-9][0-9]*)$")
GUARD_MARK = re.compile(r"^# ── guard: (\S+) ──$", re.M)


def units(suite=SUITE, costs=None):
    """[(id, pinned checks)] the suite owes, in its order: the pins
    `suite_totals.py` adds up from `totals.d/` beside the suite (#144), base's
    units in base's order, then the units issues added in the order their
    `if unit <id>` appears in the suite. The unit `tests` is its parts,
    `tests-1` … `tests-P`, as many as its files need by `costs` (the tree's when
    None), each with the pin `tests` declares (#275)."""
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
    out = []
    for uid, pin in base + sorted(new, key=lambda u: where(u[0])):
        if uid == TESTS_UNIT:
            costs = read_costs(suite) if costs is None else costs
            out += [("%s-%d" % (uid, i), pin)
                    for i in range(1, parts_needed("test", test_files(suite), costs) + 1)]
        else:
            out.append((uid, pin))
    ids = [u for u, _ in out]
    dup = sorted({u for u in ids if ids.count(u) > 1})
    if dup:
        raise SystemExit("the totals pin these units twice: %s" % ", ".join(dup))
    return out


# ── Costs: measured minutes, and the estimate when there is none (#173) ──────

class Unreadable(Exception):
    """A list of costs that cannot be weighed with, and why."""


def no_costs():
    return {"run": None, "unit": {}, "test": {}, "guard": {}}


def parse_costs(path):
    """The costs in the file `path`, in the form of `read_costs`. `Unreadable`,
    naming the line, for one that is malformed or repeated, a name that is not
    `SAFE_NAME`, or a number that is negative, not finite or over the job's
    limit, which no item of a job that ended can have taken."""
    costs = no_costs()
    with open(path, encoding="utf-8") as fh:
        for no, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if parts[0] == "run" and len(parts) == 2 and costs["run"] is None:
                costs["run"] = parts[1]
                continue
            if parts[0] in ("unit", "test", "guard") and len(parts) == 3 \
                    and SAFE_NAME.match(parts[1]) and MINUTES.match(parts[2]) \
                    and parts[1] not in costs[parts[0]]:
                minutes = float(parts[2])
                if minutes <= JOB_LIMIT_MINUTES:
                    costs[parts[0]][parts[1]] = milli(minutes)
                    continue
            raise Unreadable("%s:%d: %r is not `run <url>`, or `unit|test|guard <name> <minutes>`, "
                             "each once and of at most %d minutes"
                             % (path, no, raw.rstrip("\n")[:200], JOB_LIMIT_MINUTES))
    return costs


def read_costs(suite=SUITE):
    """{"run": url, "unit": {id: w}, "test": {path: w}, "guard": {name: w}}
    from `suite_costs.txt` beside the suite, each weight `w` in thousandths of
    a minute (an int); empty when there is no file."""
    path = os.path.join(os.path.dirname(os.path.abspath(suite)), COSTS_NAME)
    if not os.path.isfile(path):
        return no_costs()
    try:
        return parse_costs(path)
    except Unreadable as err:
        raise SystemExit(str(err))


def kept_costs(path, key):
    """The costs a green run on `main` kept under `key` (#275), from the file
    the cache restored at `path`. They come from outside the tree, so they are
    data: `Unreadable` unless the key has the form every save has, the file
    reads back and its `run` line is the address of the run the key names."""
    named = COSTS_KEY.match(key)
    if not named:
        raise Unreadable("%r is not a key of kept costs (suite-costs-<run id>-<attempt>)" % key[:200])
    if not path or not os.path.isfile(path):
        raise Unreadable("no file was restored at %s" % (path or "--costs"))
    try:
        costs = parse_costs(path)
    except (OSError, UnicodeDecodeError) as err:
        raise Unreadable("%s: %s" % (path, err))
    if not costs["unit"] and not costs["test"] and not costs["guard"]:
        raise Unreadable("%s holds no cost" % path)
    run = RUN_ADDRESS.match(costs["run"] or "")
    if not run or run.group(1) != named.group(1):
        raise Unreadable("%s says it was measured by %s, and its key names run %s"
                         % (path, costs["run"] or "no run", named.group(1)))
    return costs


def recorded_costs(suite, path, key):
    """What a shard or the gate weighs with: the costs its plan recorded, by
    their `key`, or the tree's list when it recorded none (#275). With a key
    and no costs to read it stops: weighing with any others is another split,
    where a test file runs twice or nowhere."""
    if not key:
        return read_costs(suite)
    try:
        return kept_costs(path, key)
    except Unreadable as err:
        raise SystemExit("the plan of this run weighed with the costs kept as %s, and they cannot "
                         "be read here: %s. Any other costs give another split, so nothing runs: "
                         "run the whole workflow again, which plans again." % (key, err))


def item_cost(kind, name, costs, notes):
    """What one test file or guard weighs, in thousandths of a minute: measured,
    or the largest measured cost of its kind (a fixed half minute when none
    is), named in `notes`."""
    if name in costs[kind]:
        return costs[kind][name]
    known = costs[kind].values()
    weight = max(known) if known else milli(UNMEASURED_ITEM_MINUTES)
    notes.append("%s %s has no measured cost: it takes %.2f minutes" % (kind, name, weight / MILLI))
    return weight


def greedy(items, n):
    """`items` [(name, weight)] in their order, into `n` lists: the heaviest
    first into the lightest list (the lowest-numbered on a tie), each list in
    the items' order. Deterministic: the same items give the same lists."""
    order = {name: i for i, (name, _) in enumerate(items)}
    out = [[] for _ in range(n)]
    load = [0] * n
    for name, weight in sorted(items, key=lambda it: (-it[1], order[it[0]])):
        k = min(range(n), key=lambda i: (load[i], i))
        out[k].append(name)
        load[k] += weight
    return [sorted(s, key=order.get) for s in out]


def test_files(suite=SUITE):
    """Every file pytest collects by default under `tests/` beside the suite's
    tree (`test_*.py` and `*_test.py`, at any depth), as `tests/…` paths, sorted.
    Nobody lists them: a new file is in a part the moment it exists (#173)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(suite)))
    top = os.path.join(root, "tests")
    found = []
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames[:] = sorted(d for d in dirnames
                             if not d.startswith((".", "_")) and d not in (
                                 "build", "dist", "node_modules", "venv", "CVS", "{arch}")
                             and not d.endswith(".egg"))
        for f in filenames:
            if f.endswith(".py") and (f.startswith("test_") or f.endswith("_test.py")):
                rel = os.path.relpath(os.path.join(dirpath, f), root).replace(os.sep, "/")
                if not SAFE_NAME.match(rel):
                    raise SystemExit("%s: a test file whose name is not [A-Za-z0-9_./-]+ "
                                     "cannot be handed to a part" % rel)
                found.append(rel)
    return sorted(found)


def guard_names(text):
    """The guards of a heredoc, in their order, from its `# ── guard: <name> ──`
    markers."""
    names = GUARD_MARK.findall(text)
    for name in names:
        if not SAFE_NAME.match(name):
            raise SystemExit("guard %r: a guard's name is [A-Za-z0-9_./-]+" % name)
    dup = sorted({g for g in names if names.count(g) > 1})
    if dup:
        raise SystemExit("guards named twice: %s" % ", ".join(dup))
    return names


def part_count(table, kind):
    """How many parts of `kind` (`tests` or `guards`) the table declares."""
    return sum(1 for u, _ in table if PART_UNIT.match(u) and PART_UNIT.match(u).group(1) == kind)


def parts_needed(kind, names, costs):
    """The fewest parts of `names` in which each one fits a shard, or holds a
    single item, which no number of parts makes lighter."""
    for p in range(1, len(names) + 1):
        if all(len(items) <= 1 or fits(sum(item_cost(kind, i, costs, []) for i in items))
               for items in parts_of(kind, names, p, costs, [])):
            return p
    return 1


def parts_of(kind, names, count, costs, notes):
    """The items of each of `count` parts of `kind` (`test` or `guard`)."""
    if count < 1:
        return []
    return greedy([(n, item_cost(kind, n, costs, notes)) for n in names], count)


def unit_weights(table, suite=SUITE, notes=None, guesses=True, costs=None):
    """{unit: thousandths of a minute, an int}. A measured unit costs what it
    was measured at; one with no measured cost takes what its checks cost today,
    `pins × MILLI_PER_CHECK`,
    and is named in `notes`; a part of `tests/` or of the guards costs the sum of
    its items, never less than its checks cost today.

    With `guesses` False the test files and guards with no measured cost are
    left out of the parts: these are the weights `plan` may refuse for (#246).
    `costs` are the kept ones a run weighs with (#275); the tree's when None."""
    notes = [] if notes is None else notes
    costs = read_costs(suite) if costs is None else costs
    weights = {}
    parts = {}
    for kind, names in (("tests", lambda: test_files(suite)),
                        ("guards", lambda: guard_names(open(suite, encoding="utf-8").read()))):
        n = part_count(table, kind)
        if n:
            parts[kind] = [[i for i in items if guesses or i in costs[kind[:-1]]]
                           for items in parts_of(kind[:-1], names(), n, costs, notes)]
    for uid, pin in table:
        today = pin * MILLI_PER_CHECK
        m = PART_UNIT.match(uid)
        if m and m.group(1) in parts and int(m.group(2)) <= len(parts[m.group(1)]):
            kind = m.group(1)[:-1]
            items = parts[m.group(1)][int(m.group(2)) - 1]
            weights[uid] = max(today, sum(item_cost(kind, i, costs, []) for i in items))
        elif uid in costs["unit"]:
            weights[uid] = costs["unit"][uid]
        else:
            weights[uid] = today
            notes.append("unit %s has no measured cost: it takes the estimate, %.2f minutes "
                         "(%d checks)" % (uid, today / MILLI, pin))
    return weights


def part_items(table, suite=SUITE, costs=None):
    """{tests-I or guards-I: the test files or the guards that part runs}."""
    costs, out = read_costs(suite) if costs is None else costs, {}
    for kind, names in (("tests", lambda: test_files(suite)),
                        ("guards", lambda: guard_names(open(suite, encoding="utf-8").read()))):
        n = part_count(table, kind)
        for i, items in enumerate(parts_of(kind[:-1], names(), n, costs, []) if n else [], 1):
            out["%s-%d" % (kind, i)] = items
    return out


def estimate(load):
    """Minutes a shard whose units weigh `load` thousandths takes, its
    preflight included."""
    return (milli(PREFLIGHT_MINUTES) + load) / MILLI


def assign(table, n, weights=None, suite=SUITE, costs=None):
    """The units of each of `n` shards, by their minutes: the heaviest unit first
    into the lightest shard (the lowest-numbered on a tie), each shard in the
    suite's order."""
    w = weights if weights is not None else unit_weights(table, suite, costs=costs)
    return greedy([(u, w[u]) for u, _ in table], n)


def loads(table, n, weights=None, suite=SUITE):
    """The thousandths of a minute of units each of `n` shards runs."""
    w = weights if weights is not None else unit_weights(table, suite)
    return [sum(w[u] for u in s) for s in assign(table, n, w)]


def fits(load):
    """Whether a shard whose units weigh `load` thousandths stays within the
    target. In thousandths, as ints: the same answer on every Python."""
    return milli(PREFLIGHT_MINUTES) + load <= SHARD_TARGET_MINUTES * MILLI


def too_heavy(load):
    """Whether a unit that weighs `load` thousandths is refused even alone."""
    return milli(PREFLIGHT_MINUTES) + load > ALONE_LIMIT_MINUTES * MILLI


def plan(table, weights=None, suite=SUITE, measured=None, refuse=True):
    """The fewest shards in which each one stays within the target time, or
    holds a single unit: no number of shards makes one lighter. A unit past
    `ALONE_LIMIT_MINUTES` by `measured` (`unit_weights` with no guesses) is
    refused, and one that only a guess puts there never is (#246); `weights`
    given alone are taken as measured. With `refuse` False no unit is: the costs
    come from outside the change (#275)."""
    if weights is None:
        weights, measured = unit_weights(table, suite), unit_weights(table, suite, guesses=False)
    elif measured is None:
        measured = weights
    heaviest = max((u for u, _ in table), key=lambda u: measured[u])
    if refuse and too_heavy(measured[heaviest]):
        raise SystemExit("no plan keeps every shard under %d minutes: unit %s alone takes %.1f "
                         "minutes, and %.1f with its preflight. Split the unit." % (
                             ALONE_LIMIT_MINUTES, heaviest, measured[heaviest] / MILLI,
                             estimate(measured[heaviest])))
    for n in range(1, MAX_SHARDS + 1):
        if all(len(s) <= 1 or fits(sum(weights[u] for u in s))
               for s in assign(table, n, weights)):
            return n
    raise SystemExit("no plan of at most %d shards keeps every shard under %d minutes: the %d "
                     "units take %.1f minutes without their preflight" % (
                         MAX_SHARDS, SHARD_TARGET_MINUTES, len(table),
                         sum(weights.values()) / MILLI))


def say(line):
    """A line of the log. On stderr: stdout is `$GITHUB_OUTPUT`, and a name is
    never an output line."""
    print("suite_shards.py: %s" % line, file=sys.stderr)


def planned(suite, costs, refuse=True):
    """(how many shards, the lines to log of it) of the plan that weighs with
    `costs`. With `refuse` False a unit past the limit of one alone is a
    warning of the run, and has its shard all the same."""
    table, said, heavy = units(suite, costs), [], []
    weights = unit_weights(table, suite, said, costs=costs)
    measured = unit_weights(table, suite, guesses=False, costs=costs)
    n = plan(table, weights, measured=measured, refuse=refuse)
    said = ["suite_shards.py: %s" % line for line in said]
    items = part_items(table, suite, costs)
    for uid, _ in table:
        if fits(weights[uid]):
            continue
        named = uid if len(items.get(uid, [])) != 1 else "%s (%s)" % (uid, items[uid][0])
        line = "unit %s is planned at %.1f minutes with its preflight, over the %d-minute target" % (
            named, estimate(weights[uid]), SHARD_TARGET_MINUTES)
        if fits(measured[uid]):
            said.append("suite_shards.py: %s, only because of what has no measured cost" % line)
        elif too_heavy(measured[uid]):
            heavy.append("::warning::%s and the %d of a unit alone: split it, before it reaches the "
                         "job's %d" % (line, ALONE_LIMIT_MINUTES, JOB_LIMIT_MINUTES))
        else:
            said.append("suite_shards.py: %s: it has a shard of its own" % line)
    return n, said + heavy


def print_plan(suite, path=None, key=None):
    """The plan, as `$GITHUB_OUTPUT` lines: with the costs kept under `key` and
    restored at `path`, or with the tree's list when there are none, they cannot
    be read or no plan comes out of them (#275). Kept costs never fail a plan:
    they come from outside the change, and every pull request would stop at
    once. `suite-costs-key` is what the shards and the gate of the run have to
    weigh with: empty for the tree's list."""
    why, n = "", None
    if key:
        try:
            costs = kept_costs(path, key)
            n, said = planned(suite, costs, refuse=False)
            say("planned with the costs kept by %s (%s)" % (costs["run"], key))
        except (Unreadable, SystemExit) as err:
            why = ": the kept ones are not used, %s" % err
    elif key is not None:
        why = ": no run on main has kept its costs"
    if n is None:
        key, costs = "", read_costs(suite)
        say("planned with scripts/%s (%s)%s" % (COSTS_NAME, costs["run"] or "no run named", why))
        n, said = planned(suite, costs)
    for line in said:
        print(line, file=sys.stderr)
    print("suite-shards=%s" % json.dumps(list(range(1, n + 1)), separators=(",", ":")))
    print("suite-count=%d" % n)
    print("suite-costs-key=%s" % key)
    return 0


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
    """{"shard", "units ran", "unit seconds", "tests ran", "test seconds",
    "guards ran", "job seconds"} from a report `verify_install.sh --report`
    wrote. A key written more than once (a whole run writes a line per part)
    adds up; `units ran` keeps its order."""
    rep = {"shard": None, "units ran": None, "unit seconds": {}, "tests ran": {},
           "test seconds": {}, "guards ran": {}, "job seconds": None}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            key, _, value = line.partition(":")
            if key == "shard":
                rep["shard"] = value.strip()
            elif key == "job seconds":
                try:
                    rep["job seconds"] = float(value.strip())
                except ValueError:
                    raise SystemExit("%s: job seconds %r is not a number" % (path, value.strip()))
            elif key in ("units ran", "unit seconds", "tests ran", "test seconds", "guards ran"):
                pairs = []
                for item in value.split():
                    name, _, count = item.partition("=")
                    try:
                        number = float(count) if key != "units ran" else int(count)
                    except ValueError:
                        number = None
                    if number is None or number < 0 or not SAFE_NAME.match(name):
                        raise SystemExit("%s: %r is not name=number in `%s:`" % (path, item, key))
                    pairs.append((name, number))
                if key == "units ran":
                    rep[key] = (rep[key] or []) + pairs
                else:
                    for name, number in pairs:
                        if key == "tests ran" and name in rep[key]:
                            raise SystemExit("%s: test file %s is reported twice" % (path, name))
                        rep[key][name] = rep[key].get(name, 0) + number
    if rep["shard"] is None or rep["units ran"] is None:
        raise SystemExit("%s is not a suite report (no `shard:` or `units ran:` line)" % path)
    return rep


def items_cover(kind, expected, ran_in, problems):
    """Every item of `expected` ran in exactly one report, and nothing else did."""
    for name in expected:
        where = ran_in.get(name, [])
        if not where:
            problems.append("%s %s ran in no part" % (kind, name))
        elif len(where) > 1:
            problems.append("%s %s ran in %d parts (%s)" % (kind, name, len(where), ", ".join(where)))
    for name in sorted(set(ran_in) - set(expected)):
        problems.append("%s %s ran, and the tree has no such %s" % (kind, name, kind))


def cover(table, reports, suite=SUITE, warnings=None, costs=None):
    """Every unit ran in exactly one report, with its pinned count, every shard
    ran the slice the table assigns it, and every test file of `tests/` and
    every guard ran in exactly one part (#173). Returns the problems found; a
    shard past two thirds of its limit goes to `warnings`, never to them."""
    warnings = [] if warnings is None else warnings
    pins = dict(table)
    weights = unit_weights(table, suite, costs=costs)
    seen, problems, shards = {}, [], {}
    tests_in, guards_in = {}, {}
    for path in reports:
        if not os.path.isfile(path):
            problems.append("%s: no such report" % path)
            continue
        rep = read_report(path)
        shard, ran = rep["shard"], rep["units ran"]
        print("%s (%s): %s" % (path, shard, " ".join("%s=%d" % r for r in ran)))
        if shard != "whole":
            i, n = parse_shard(shard)
            if shard in shards:
                problems.append("shard %s reported twice (%s and %s)" % (shard, shards[shard], path))
            shards[shard] = path
            want = assign(table, n, weights)[i - 1]
            got = [u for u, _ in ran]
            # The same units, in any order: the plan lists a shard's units in
            # the table's order, where the parts come last, and the suite runs
            # them in its own, where they sit in the middle. A unit missing,
            # extra or run twice still differs.
            if sorted(got) != sorted(want):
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
        for name, count in rep["tests ran"].items():
            tests_in.setdefault(name, []).append(path)
            if count < 1:
                problems.append("test file %s ran no test (%s)" % (name, path))
        for name in rep["guards ran"]:
            guards_in.setdefault(name, []).append(path)
        warn_slow(shard, rep, warnings)
    counts = {s.split("/")[1] for s in shards}
    if len(counts) > 1:
        problems.append("the reports come from plans of different sizes: %s" % ", ".join(sorted(counts)))
    for uid, _ in table:
        if uid not in seen:
            problems.append("unit %s ran in no shard" % uid)
    if part_count(table, "tests"):
        items_cover("test file", test_files(suite), tests_in, problems)
    if part_count(table, "guards"):
        items_cover("guard", guard_names(open(suite, encoding="utf-8").read()), guards_in, problems)
    return problems


def warn_slow(shard, rep, warnings):
    """A shard that took more than two thirds of the job's limit, named with its
    slowest unit and their times. A warning: the run does not fail for it."""
    took = rep["job seconds"]
    # A whole run (`make pre-pr`) is no job of the matrix, and has no limit.
    if shard == "whole" or took is None or took <= JOB_LIMIT_MINUTES * 60 * WARN_FRACTION:
        return
    slow = max(rep["unit seconds"].items(), key=lambda kv: kv[1], default=("none", 0))
    warnings.append("shard %s took %dm%02ds, more than two thirds of the %d-minute limit; its "
                    "slowest unit is %s (%dm%02ds)" % (
                        shard, took // 60, took % 60, JOB_LIMIT_MINUTES,
                        slow[0], slow[1] // 60, slow[1] % 60))


def measure(run, reports):
    """`suite_costs.txt` from the reports of one run: each item's minutes, the
    slower of the reports that ran it (the two Pythons of one system)."""
    if not SAFE_NAME.match(run.replace(":", "_")):
        raise SystemExit("--run %r: a URL of letters, digits and [_./:-]" % run)
    worst = {"unit": {}, "test": {}, "guard": {}}
    for path in reports:
        rep = read_report(path)
        for kind, key in (("unit", "unit seconds"), ("test", "test seconds"),
                          ("guard", "guards ran")):
            for name, secs in rep[key].items():
                if kind == "unit" and PART_UNIT.match(name):
                    continue
                worst[kind][name] = max(worst[kind].get(name, 0), secs)
    lines = ["# The suite's costs in minutes, measured on macOS (suite_shards.py --measure).",
             "run %s" % run]
    for kind in ("unit", "test", "guard"):
        for name in sorted(worst[kind]):
            lines.append("%s %s %.2f" % (kind, name, worst[kind][name] / 60))
    return "\n".join(lines) + "\n"


# ── The parts, as the suite runs them (#173) ─────────────────────────────────

def run_tests(spec, suite, record, costs=None):
    """Run part I of P of `tests/` with pytest, its files as an argument list,
    and append what ran to `record`. 0 when no test failed or errored and every
    file of the part reported at least one test. A skipped test counts as
    reported: a file that skips at module level where its tool is missing
    (`tests/test_manifests_agree.py` without DiluxOne/.github) passes, as it
    did in the one pytest run; a file pytest collected nothing from fails."""
    i, p = parse_shard(spec)
    root = os.path.dirname(os.path.dirname(os.path.abspath(suite)))
    costs = read_costs(suite) if costs is None else costs
    files = parts_of("test", test_files(suite), p, costs, [])[i - 1]
    if not files:
        print("part %s of tests/ holds no test file" % spec)
        return 1
    # pytest runs from the tree's root: a relative PYTHONPATH (where pytest
    # itself may be installed) is made absolute first, or it points nowhere.
    env = dict(os.environ)
    if env.get("PYTHONPATH"):
        env["PYTHONPATH"] = os.pathsep.join(os.path.abspath(p) if p else p
                                            for p in env["PYTHONPATH"].split(os.pathsep))
    with tempfile.TemporaryDirectory(dir=os.environ.get("WORK") or None) as tmp:
        xml = os.path.join(tmp, "junit.xml")
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                            "--rootdir", root, "-o", "junit_family=xunit1", "--junitxml", xml,
                            "--", *files], cwd=root, capture_output=True, text=True, env=env)
        unreadable = None
        try:
            cases = list(ET.parse(xml).iter("testcase")) if os.path.isfile(xml) else []
        except ET.ParseError as err:
            cases, unreadable = [], err
    sys.stdout.write(r.stdout + r.stderr)
    if unreadable is not None:
        # A JUnit file cut short (pytest killed or crashed) says nothing of what ran.
        print("part %s of tests/: pytest's JUnit file is unreadable (%s)" % (spec, unreadable))
        return 1
    ran, secs, bad = {f: 0 for f in files}, {f: 0.0 for f in files}, 0
    if cases:
        for case in cases:
            name = (case.get("file") or "").replace(os.sep, "/")
            if name not in ran:
                continue
            secs[name] += float(case.get("time") or 0)
            if case.find("failure") is not None or case.find("error") is not None:
                bad += 1
            else:
                # Passed or skipped: pytest reported the file, so it ran.
                ran[name] += 1
    if record:
        with open(record, "a", encoding="utf-8") as fh:
            fh.write("tests ran: %s\n" % " ".join("%s=%d" % (f, ran[f]) for f in files))
            fh.write("test seconds: %s\n" % " ".join("%s=%.1f" % (f, secs[f]) for f in files))
    empty = [f for f in files if ran[f] < 1]
    for f in empty:
        print("%s ran no test in part %s" % (f, spec))
    print("part %s of tests/ ran %d tests in %d files" % (spec, sum(ran.values()), len(files)))
    # pytest exits 5 when it collected no test: a part whose files all skip at
    # module level. Each of them reported its skip, so nothing went unrun.
    passed = r.returncode == 0 or (r.returncode == 5 and bool(cases))
    return 0 if passed and not bad and not empty else 1


def run_guards(spec, suite, record, argv, source, costs=None):
    """Run part I of M of the guards in `source`: the text before the first
    marker, then the guards of the part, in their order, in one namespace, as
    `python3 - ARGV` ran the whole heredoc. Appends their seconds to `record`."""
    i, m = parse_shard(spec)
    pieces = GUARD_MARK.split(source)
    preamble, names, bodies = pieces[0], pieces[1::2], pieces[2::2]
    guard_names(source)
    if not names:
        print("the guards carry no `# ── guard: <name> ──` marker")
        return 1
    costs = read_costs(suite) if costs is None else costs
    mine = parts_of("guard", names, m, costs, [])[i - 1]
    if not mine:
        print("part %s of the guards holds no guard" % spec)
        return 1
    sys.argv = ["-"] + list(argv)
    ns = {"__name__": "__main__", "__builtins__": __builtins__}
    took = []
    try:
        exec(compile(preamble, "<guards: preamble>", "exec"), ns)
        for name, body in zip(names, bodies):
            if name not in mine:
                continue
            t0 = time.time()
            # The marker's line stays a line, so a traceback names the line of the heredoc.
            exec(compile("\n" * (preamble.count("\n") + 1) + body, "<guard: %s>" % name, "exec"), ns)
            took.append((name, time.time() - t0))
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        if record:
            with open(record, "a", encoding="utf-8") as fh:
                fh.write("guards ran: %s\n" % " ".join("%s=%.1f" % t for t in took))
    print("guards ran: %s" % " ".join("%s=%.1f" % t for t in took))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    rest = []
    if "--" in argv:
        rest = argv[argv.index("--") + 1:]
        argv = argv[:argv.index("--")]
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--suite", default=SUITE, help="the suite whose units to plan (its totals are the suite_totals.py beside it)")
    ap.add_argument("--record", help="with --run-tests or --guards: the file to append what ran to")
    ap.add_argument("--costs", metavar="FILE", help="the costs a run on main kept, as the cache restored them")
    ap.add_argument("--costs-key", metavar="KEY", help="the key --costs was restored from; empty for none")
    ap.add_argument("--run", help="with --measure: the run the reports come from")
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--plan", action="store_true", help="print the shard count for $GITHUB_OUTPUT")
    what.add_argument("--slice", metavar="I/N", help="print the units shard I of N runs")
    what.add_argument("--cover", nargs="+", metavar="REPORT", help="check the shards' reports add up")
    what.add_argument("--parts", action="store_true", help="print how many parts tests/ runs in")
    what.add_argument("--tests", metavar="I/P", help="print the test files of part I of P")
    what.add_argument("--run-tests", metavar="I/P", help="run part I of P of tests/ with pytest")
    what.add_argument("--guards", metavar="I/M", help="run part I of M of the guards read on stdin")
    what.add_argument("--read-costs", action="store_true", help="check that --costs reads back as the costs of --costs-key")
    what.add_argument("--measure", action="store_true", help="print suite_costs.txt from the macOS reports named after it")
    ap.add_argument("reports", nargs="*", metavar="REPORT", help="with --measure: the reports")
    args = ap.parse_args(argv)
    if args.reports and not args.measure:
        ap.error("unexpected arguments: %s" % " ".join(args.reports))
    if args.costs and args.costs_key is None:
        ap.error("--costs needs --costs-key, the key it was restored from")
    if args.measure:
        if not args.run or not args.reports:
            ap.error("--measure needs --run <url> and the reports")
        sys.stdout.write(measure(args.run, args.reports))
        return 0
    if args.read_costs:
        try:
            costs = kept_costs(args.costs, args.costs_key or "")
        except Unreadable as err:
            raise SystemExit("these costs are not kept: %s" % err)
        print("%d costs measured by %s read back" % (
            sum(len(costs[kind]) for kind in ("unit", "test", "guard")), costs["run"]))
        return 0
    if args.plan:
        return print_plan(args.suite, args.costs, args.costs_key)
    costs = recorded_costs(args.suite, args.costs, args.costs_key)
    if args.tests:
        i, p = parse_shard(args.tests)
        print("\n".join(parts_of("test", test_files(args.suite), p, costs, [])[i - 1]))
        return 0
    if args.run_tests:
        return run_tests(args.run_tests, args.suite, args.record, costs)
    if args.guards:
        return run_guards(args.guards, args.suite, args.record, rest, sys.stdin.read(), costs)
    table = units(args.suite, costs)
    if args.parts:
        print(part_count(table, TESTS_UNIT))
        return 0
    notes = []
    weights = unit_weights(table, args.suite, notes, costs=costs)
    if args.slice:
        for note in notes:
            say(note)
        i, n = parse_shard(args.slice)
        print(" ".join(assign(table, n, weights)[i - 1]))
        return 0
    warnings = []
    problems = cover(table, args.cover, args.suite, warnings, costs)
    for w in warnings:
        print("::warning::%s" % w)
    for p in problems:
        print("✗ %s" % p)
    if problems:
        return 1
    print("✓ every one of %d units ran once, with the %d checks pinned to them"
          % (len(table), sum(p for _, p in table)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
