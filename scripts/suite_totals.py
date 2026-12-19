#!/usr/bin/env python3
"""The suite's declared totals, added up (#144).

Every pull request that added a check or a mutation used to edit the same lines
at the top of `scripts/verify_install.sh` (`EXPECT_MUTATIONS=`,
`EXPECT_CHECKS=`, the `UNITS` table), so any two open at once conflicted there,
and neither side of the conflict was ever the right number. The totals are
declared in `scripts/totals.d/` instead, the way `changelog.d/<issue>.md` holds
the changelog, and this file is their one reader:

  base.txt        the totals once, written once and never edited again:
                    mutations <n>
                    checks <unit> <n>          (one per unit, in the suite's order)
  <issue>.txt     what one issue changed, one change per line:
                    mutations +<n>
                    checks <unit> +<n>         (a unit not in base is a new unit)
                    mutations -1 "<the mutation's description>": <why>
                    checks <unit> -<n> "<what the checks asserted>": <why>
                  `#` comments and blank lines are allowed.

It prints the totals for the suite and for `suite_shards.py`:

  mutations <n>
  checks <n>                 the sum of the pins
  unit <id> <n>              base's units, in base's order
  unit <id> <n> new          then the units issues added, in the order declared

and refuses (exit 2, naming the file and the line) a malformed line, a file
named other than `base.txt` or `<digits>.txt`, a removal that does not say what
it removed and why, a total that goes below zero, and a removed mutation whose
description is still in `mutate.py --list`.

It reads no environment variable and takes no argument: the directory is fixed
next to this file. A total the environment could set is not a pinned total; a
run of 43 of 523 checks once exited 0 because one could (#144, and before it
the reason `EXPECT_CHECKS` was made a constant).
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOTALS_DIR = os.path.join(HERE, "totals.d")
MUTATE = os.path.join(HERE, "mutate.py")

FILE_NAME = re.compile(r"^(?:base|[0-9]+)\.txt$")
UNIT = r"([a-z0-9][a-z0-9-]*)"
BASE_LINE = re.compile(r"^(?:mutations ([0-9]+)|checks %s ([0-9]+))$" % UNIT)
ADD_LINE = re.compile(r"^(?:mutations|checks %s) \+([1-9][0-9]*)$" % UNIT)
# A removal names WHAT, in quotes, and WHY, after the colon. Both are required:
# a declaration that only moves a number is how a deleted check hides.
REMOVE_LINE = re.compile(r'^(?:mutations|checks %s) -([1-9][0-9]*) "(.*)":(.*)$' % UNIT)


class Refused(Exception):
    pass


def declaration_files(directory):
    """base.txt first, then every <issue>.txt in the issues' numeric order."""
    if not os.path.isdir(directory):
        raise Refused("%s: no such directory" % directory)
    names = sorted(os.listdir(directory))
    stray = [n for n in names if not FILE_NAME.match(n)
             or not os.path.isfile(os.path.join(directory, n))]
    if stray:
        raise Refused("%s: %s is not base.txt or <issue>.txt, and nothing else is read here; "
                      "a stray file adding numbers is a total nobody declared"
                      % (directory, ", ".join(stray)))
    if "base.txt" not in names:
        raise Refused("%s: base.txt is missing" % directory)
    issues = sorted((n for n in names if n != "base.txt"), key=lambda n: int(n[:-len(".txt")]))
    return ["base.txt"] + issues


def read(directory=TOTALS_DIR, mutate=MUTATE):
    """(mutations, [(unit, pin, is_new)]) from the declarations in `directory`."""
    mutations = None
    pins = {}
    order = []
    base_units = set()
    last_touch = {}
    removed_mutations = []
    for name in declaration_files(directory):
        path = os.path.join(directory, name)
        rel = os.path.join(os.path.basename(directory), name)
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        for no, raw in enumerate(lines, 1):
            where = "%s:%d" % (rel, no)
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if name == "base.txt":
                m = BASE_LINE.match(line)
                if not m:
                    raise Refused("%s: %r is not `mutations <n>` or `checks <unit> <n>`" % (where, raw))
                if m.group(1) is not None:
                    if mutations is not None:
                        raise Refused("%s: the mutations are declared twice in base" % where)
                    mutations = int(m.group(1))
                    continue
                unit, pin = m.group(2), int(m.group(3))
                if unit in pins:
                    raise Refused("%s: unit %s is pinned twice in base" % (where, unit))
                pins[unit] = pin
                order.append(unit)
                base_units.add(unit)
                continue
            m = ADD_LINE.match(line)
            if m:
                delta = int(m.group(2))
                unit = m.group(1)
            else:
                m = REMOVE_LINE.match(line)
                if not m:
                    if re.match(r"^(?:mutations|checks \S+) -", line):
                        raise Refused('%s: a removal names what it removed and why: '
                                      '`mutations -1 "<description>": <why>` or '
                                      '`checks <unit> -<n> "<what it asserted>": <why>` (%r)'
                                      % (where, raw))
                    raise Refused("%s: %r is not `mutations +<n>`, `checks <unit> +<n>` or a "
                                  "removal with its name and reason" % (where, raw))
                unit, what, why = m.group(1), m.group(3).strip(), m.group(4).strip()
                if not what:
                    raise Refused("%s: a removal with no name: say what was removed, in quotes"
                                  % where)
                if not why:
                    raise Refused("%s: a removal with no reason: say why after the colon" % where)
                delta = -int(m.group(2))
                if unit is None:
                    if delta != -1:
                        raise Refused("%s: a mutation is removed one per line, each by its "
                                      "description" % where)
                    removed_mutations.append((where, what))
            if unit is None:
                if mutations is None:
                    raise Refused("%s: base.txt declares no mutations" % rel)
                mutations += delta
                last_touch[None] = where
            else:
                if unit not in pins:
                    pins[unit] = 0
                    order.append(unit)
                pins[unit] += delta
                last_touch[unit] = where
    if mutations is None:
        raise Refused("%s: base.txt declares no mutations"
                      % os.path.join(os.path.basename(directory), "base.txt"))
    if mutations < 0:
        raise Refused("%s: the mutations go below zero (%d)" % (last_touch[None], mutations))
    for unit in order:
        if pins[unit] < 0:
            raise Refused("%s: unit %s goes below zero (%d)" % (last_touch[unit], unit, pins[unit]))
    if removed_mutations:
        listed = listed_mutations(mutate)
        for where, what in removed_mutations:
            if what in listed:
                raise Refused("%s: the mutation %r is declared removed and is still in "
                              "mutate.py --list" % (where, what))
    # A unit an issue brought to zero by a removal is retired: its checks are
    # gone, and so is its boundary. A unit pinned to zero in base stays.
    table = [(u, pins[u], u not in base_units) for u in order
             if pins[u] > 0 or u not in last_touch]
    return mutations, table


def listed_mutations(mutate):
    r = subprocess.run([sys.executable, mutate, "--list"], capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused("%s --list failed, so a declared removal cannot be checked: %s"
                      % (mutate, (r.stdout + r.stderr).strip()[-300:]))
    return {m.group(1) for m in re.finditer(r"^ *[0-9]+\. (.*)$", r.stdout, re.M)}


def main():
    if len(sys.argv) > 1:
        print("suite_totals.py takes no argument: the declarations are %s" % TOTALS_DIR,
              file=sys.stderr)
        return 2
    try:
        mutations, table = read()
    except Refused as e:
        print("suite_totals.py: %s" % e, file=sys.stderr)
        return 2
    print("mutations %d" % mutations)
    print("checks %d" % sum(p for _, p, _ in table))
    for unit, pin, new in table:
        print("unit %s %d%s" % (unit, pin, " new" if new else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
