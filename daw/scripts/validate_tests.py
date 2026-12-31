#!/usr/bin/env python3
"""daw-test, the mechanical half — run by the skill, never re-derived.

**What this attests, and what it cannot.** This script runs nothing. Since #114
DAW runs the project's tests itself through the command the project declares
(`tests.local`, `daw_tests.py`: `daw test red|green <block>`), and those receipts
are what the pre hook and F-VER-07 read. This one attests the model's REPORT of
its run: the counts and the failures named stay the model's account, and so does
coverage unless `tests.coverage` is set, when F-TEST-04 reads the figures
`daw test green` measured from the coverage report (#155, `daw_coverage.py`).
Nothing here runs a suite, because guessing a runner, a directory or an environment in somebody else's
repository is the failure `docs/RATIONALE.md` decision 2 refuses.

What stops being optional is the account itself: which runner, the exact command,
how many tests ran and how many passed, every failure named, coverage stated as
three numbers against a floor that is quoted rather than invented, and every skip
carrying a reason. A run reported as "tests pass" is not a report — it is the
sentence a gate used to turn true on, and this is the artifact that replaces it.

The distinction matters more here than anywhere else in the catalog, so the
script prints it on every run: a complete report can be a complete fiction. What
it cannot be any more is absent, vague, or arithmetically impossible.

Rules mirror `.daw/rules/validation-rules.instructions.md` §6 — the catalog is
the source of truth; this file implements, it does not redefine.

Exit: 0 = PASSED (warnings allowed) · 2 = FAILED · 3 = cannot read/parse.
"""

import argparse
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_receipt  # noqa: E402 — same directory, resolved above

# `| Runner | pytest |`, `Runner: pytest`, `**Runner:** pytest` — the shape the
# model reaches for varies and the field is what matters.
def _field(text, *names):
    for name in names:
        # `| Total | 42 |`, `Total: 42`, `- Total: 42`, `**Total:** 42`. The
        # bullet form was rejected, and `daw-test`'s skill gives no table
        # template, so a first draft in bullets failed four rules at once.
        m = re.search(rf"^[ \t]*(?:[-*][ \t]*)?\|?[ \t]*\*{{0,2}}{name}\*{{0,2}}[ \t]*[:|][ \t]*(.+?)[ \t]*\|?[ \t]*$",
                      text, re.IGNORECASE | re.MULTILINE)
        if m:
            val = m.group(1).strip().strip("`*|").strip()
            if val and not val.startswith("[") and val not in ("-", "—", "N/A", "TBD"):
                return val
    return ""


def _number(text, *names):
    """A field's leading number, or None. `12 (3 skipped)` is 12."""
    raw = _field(text, *names)
    # `1,204` is a thousands separator far more often than a decimal comma, and
    # reading it as `1.204` turned 1204 tests into 1 — which passed, silently,
    # whenever failed and skipped were zero.
    raw = re.sub(r"(\d),(\d{3})\b", r"\1\2", raw)
    m = re.match(r"(\d+(?:[.,]\d+)?)", raw)
    return float(m.group(1).replace(",", ".")) if m else None


def _repo_relative(path):
    p = os.path.abspath(path)
    idx = p.rfind(os.sep + "docs" + os.sep)
    return p[idx + 1:].replace(os.sep, "/") if idx > 0 else p



def _measured(report):
    """The coverage `daw test green` measured (#155) for the ticket in progress,
    or None. Only reads; never runs anything."""
    try:
        import daw_coverage  # same directory
        root = daw_receipt.repo_root(report)
        return daw_coverage.measured(root, daw_coverage.daw_tests.current_ticket(root))
    except ask.CouldNotAsk:
        raise                   # which ticket this is of is not known: no verdict
    except Exception:                                         # noqa: BLE001
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--tier", default="FEATURE", choices=daw_receipt.TIERS)
    ap.add_argument("--check", action="store_true",
                    help="run the same rules and print the same table and the receipt it would "
                         "write, writing nothing (no receipt, no journal line, no report): "
                         "what `daw verify` runs")
    ap.add_argument("--floor", type=float, default=80.0,
                    help="coverage floor when the report does not quote its own")
    args = ap.parse_args()
    daw_receipt.CHECK = args.check

    try:
        text = open(args.report, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"validate_tests: cannot read {args.report}: {exc}", file=sys.stderr)
        sys.exit(3)

    # A per-suite breakdown is an ordinary shape and `_field` takes the first
    # match, so a report with a green unit suite above a red integration suite
    # was read as the unit suite alone: 12 tests, 0 failures, 91% coverage, and
    # five failures on the page nobody counted.
    dupes = [n for n in ("Total", "Passed", "Failed", "Line coverage")
             if len(re.findall(rf"^[ \t]*(?:[-*][ \t]*)?\|?[ \t]*\*{{0,2}}{n}\*{{0,2}}[ \t]*[:|]",
                               text, re.IGNORECASE | re.MULTILINE)) > 1]

    rows, fails, warns = [], 0, 0

    def fail(rule, msg):
        nonlocal fails
        fails += 1
        rows.append(f"  ❌ {rule}: {msg}")

    def ok(rule, msg):
        rows.append(f"  ✅ {rule}: {msg}")

    def warn(rule, msg):
        nonlocal warns
        warns += 1
        rows.append(f"  ⚠️ {rule}: {msg}")

    if dupes:
        fail("F-TEST-07", "this report describes more than one run — " + ", ".join(dupes)
             + " appear(s) more than once. Every rule below reads the first value it finds, so a "
               "second suite is not checked at all. Report one run, or total them")
    else:
        ok("F-TEST-07", "the report describes one run")

    # F-TEST-01: which runner, and the exact command. A report nobody can re-run
    # is an anecdote — and this is the field that makes the rest checkable by a
    # human in ten seconds, which is the only verification DAW can offer here.
    runner = _field(text, "Runner", "Corredor")
    command = _field(text, "Command", "Comando")
    if runner and command:
        ok("F-TEST-01", f"runner and command named: {runner} — `{command[:48]}`")
    else:
        missing = ", ".join(n for n, v in (("Runner", runner), ("Command", command)) if not v)
        fail("F-TEST-01", f"the report does not say how the run was produced (missing: {missing}). "
                          "Nobody can reproduce it, which is the only check available here")

    # F-TEST-02: the counts exist and add up. Arithmetic is the one thing a
    # report cannot lie about without saying so.
    total = _number(text, "Total", "Tests", "Total tests")
    passed = _number(text, "Passed", "Pasaron", "Passing")
    failed = _number(text, "Failed", "Fallaron", "Failing")
    skipped = _number(text, "Skipped", "Omitidos", "Saltados") or 0
    if total is None or passed is None or failed is None:
        missing = ", ".join(n for n, v in (("Total", total), ("Passed", passed),
                                           ("Failed", failed)) if v is None)
        fail("F-TEST-02", f"missing count(s): {missing}. 'the tests pass' is the claim this "
                          "artifact exists to replace")
    elif abs((passed + failed + skipped) - total) > 0.5:
        fail("F-TEST-02", f"the counts do not add up: {passed:.0f} passed + {failed:.0f} failed "
                          f"+ {skipped:.0f} skipped ≠ {total:.0f} total")
    else:
        ok("F-TEST-02", f"{total:.0f} test(s): {passed:.0f} passed, {failed:.0f} failed, "
                        f"{skipped:.0f} skipped — and they add up")

    # The rule the script never had. `daw-test`'s own criterion is "0 failing
    # tests → gates.tests = true", and the validator that writes that gate's
    # receipt was not checking it: 7 failures, named, arithmetic consistent, and
    # the receipt was written.
    if failed is None:
        pass
    elif failed > 0:
        fail("F-TEST-08", f"{failed:.0f} test(s) failed. The tests gate is the claim that the "
                          "suite is green; a report of a red run does not earn it, however "
                          "complete the report is")
    else:
        ok("F-TEST-08", "no failing tests")

    # F-TEST-03: a failure is named or it is not reported. A count with no names
    # is a number nobody can act on, and the loop has nothing to work from.
    # Scoped to a failures section. Unscoped, the skip list and a coverage-by-file
    # table both satisfied it: `✅ F-TEST-03: 3 failure(s), each named` with zero
    # failures named anywhere on the page.
    fsec = re.search(r"^#{1,4}\s*(?:Fail\w*|Fallas?|Fallidos?)\b(.*?)(?=^#{1,4}\s|\Z)",
                     text, re.IGNORECASE | re.MULTILINE | re.DOTALL)
    scope = fsec.group(1) if fsec else ""
    # A pytest-style `path::name`, a file with a test after it, or the bare test
    # NAME — which is what most runners print and what a person writes down.
    # Requiring the fully qualified form refused a report that named every
    # failure the fix loop needs, for punctuation the runner never produced.
    named = re.findall(r"^[ \t]*[-*|]\s*(?:❌\s*)?`?([\w./:\[\]-]+::[\w.\[\]-]+|[\w./-]+\.\w+::?[\w.\[\]-]*"
                       r"|(?:test|it|should|spec)[_A-Z][\w.\[\]-]*|[\w.\[\]-]+_(?:test|spec)\b)",
                       scope, re.MULTILINE)
    if failed is None:
        pass                                          # already reported by F-TEST-02
    elif failed == 0:
        ok("F-TEST-03", "no failures to name")
    elif len(named) >= failed:
        ok("F-TEST-03", f"{failed:.0f} failure(s), each named")
    else:
        fail("F-TEST-03", f"{failed:.0f} failure(s) reported and {len(named)} named under a "
                          "failures heading. A count with no test IDs is a number the fix loop "
                          "cannot work from, and names scattered elsewhere are not a failure list")

    # F-TEST-04 / F-TEST-05: three coverage numbers, against a floor the report
    # quotes rather than invents. The floor belongs to the project — AGENTS.md or
    # the spec — and a report that picks its own passes itself.
    # `Line` and `Lines` both, because a report whose coverage is a two-column
    # table writes the metric name alone: `| Line | 100% |` is the shape every
    # coverage tool prints and the shape a first draft copies. Rejecting it read
    # as "coverage missing", which is not what was wrong with the document.
    #
    # Since #155, when `tests.coverage` is set and `daw test green` measured it,
    # the measured figures replace the report's, and a figure the format does
    # not carry (Cobertura's functions) is not asked for: it is not measured.
    measured = _measured(args.report)
    if measured:
        line, branch, func = measured["line"], measured["branch"], measured["function"]
        unmeasured = [n for n in ("line", "branch", "function") if measured[n] is None]
        whose = "measured from the coverage report"
    else:
        line = _number(text, "Line coverage", "Cobertura de l[ií]neas", "Lines", "Line")
        branch = _number(text, "Branch coverage", "Cobertura de ramas", "Branches", "Branch")
        func = _number(text, "Function coverage", "Cobertura de funciones", "Functions",
                       "Function")
        unmeasured = []
        whose = "stated (reported by the model, not measured)"
    have = [(n, v) for n, v in (("line", line), ("branch", branch), ("function", func))
            if n not in unmeasured]
    absent = [n for n, v in have if v is None]
    if absent:
        fail("F-TEST-04", "coverage missing for: " + ", ".join(absent)
                          + ". Three numbers, because one of them hides the other two")
    else:
        ok("F-TEST-04", "coverage %s: %s%s" % (
            whose, ", ".join("%s %.0f%%" % (n, v) for n, v in have),
            "".join("; %s not measured (the report does not carry it)" % n
                    for n in unmeasured)))

    floor_raw = _field(text, "Coverage floor", "Piso de cobertura", "Floor")
    floor_m = re.search(r"(\d+(?:\.\d+)?)", floor_raw)
    floor = float(floor_m.group(1)) if floor_m else None
    # `0.8` is eighty per cent written as a ratio, and reading it as 0.8% made
    # every comparison vacuous. Normalised, then held to the project's own
    # minimum: a report that picks a floor of 20% passes itself.
    if floor is not None and floor <= 1.0:
        floor *= 100
    if floor is not None and floor < args.floor:
        warn("F-TEST-05", f"the report quotes a floor of {floor:.0f}%, under the {args.floor:.0f}% "
                          "this pipeline treats as the minimum (F-VER-03). A report that chooses a "
                          "floor it can clear has not been measured against anything")
        floor = args.floor
    # The SOURCE is verified, not pattern-matched. The old check accepted any
    # line containing `AGENTS.md`, `spec-` or `docs/daw` as "sourced" — a
    # substring, not a source. Measured live (Copilot CLI, 2026-08-25): the
    # project's AGENTS.md declared no floor, and the report wrote
    # "80% (docs/daw — .daw/rules/testing.instructions.md)" — an attribution
    # built to contain the substring. It passed. That is the case this rule
    # names ("a report that chooses its own floor passes itself"), arriving
    # through the check's own front door.
    #
    # Now: a floor attributed to AGENTS.md is read back against AGENTS.md when
    # one can be found near the report — the number has to actually be there.
    # A floor of 80 attributed to the method (`testing.instructions.md`) is the
    # documented default and passes as itself; any OTHER number attributed to
    # the method is a floor the method never set. A repo where no AGENTS.md is
    # reachable keeps the old benefit of the doubt — every real install has
    # one, so that door is open only to synthetic fixtures, and saying so here
    # beats a guard that looks total and is not.
    if floor is None:
        fail("F-TEST-05", "the report states no coverage floor, so nothing decides whether these "
                          "numbers are good enough. Quote the project's, from AGENTS.md or the spec")
    elif re.search(r"testing\.instructions\.md|method default|default del m[eé]todo", floor_raw):
        if floor == 80.0:
            ok("F-TEST-05", "floor 80%, the method default (testing.instructions.md) — "
                            "the project declares none of its own")
        else:
            fail("F-TEST-05", f"the report attributes a floor of {floor:.0f}% to the method, whose "
                              "default is 80%. A floor above it belongs to the project: declare it "
                              "in AGENTS.md §Testing or the spec, then quote that")
    elif "AGENTS.md" in floor_raw:
        agents = daw_receipt.find_upward(args.report, "AGENTS.md")
        if agents is None:
            ok("F-TEST-05", f"floor {floor:.0f}%, quoted from AGENTS.md (no AGENTS.md reachable "
                            "from the report to read it back against)")
        elif re.search(r"\b%d\b" % round(floor), open(agents, encoding="utf-8",
                                                      errors="replace").read()):
            ok("F-TEST-05", f"floor {floor:.0f}%, quoted from AGENTS.md and read back: "
                            "the number is there")
        else:
            fail("F-TEST-05", f"the report attributes its {floor:.0f}% floor to AGENTS.md, and "
                              f"AGENTS.md does not state that number ({agents}). A source that "
                              "does not say what it is quoted for is a floor the report chose "
                              "for itself")
    elif re.search(r"\b(?:spec|fix)-[\w.-]+\.md\b", floor_raw):
        # No backslash lives inside an f-string expression: that is a 3.12
        # feature, and the suite's own 3.11 leg caught this file not compiling.
        named = re.search(r"(?:spec|fix)-[\w.-]+\.md", floor_raw).group(0)
        ok("F-TEST-05", f"floor {floor:.0f}%, quoted from {named}")
    else:
        warn("F-TEST-05", f"the floor ({floor:.0f}%) is stated but not sourced — say where it comes "
                          "from (AGENTS.md, the spec, or the method default), or it is a number "
                          "this report chose for itself")

    if floor is not None and not absent:
        under = [f"{n} {v:.0f}%" for n, v in have if v < floor]
        if under:
            fail("F-TEST-04", f"coverage under the floor of {floor:.0f}%: " + ", ".join(under))

    # F-TEST-06: a skip nobody explained is a test that does not exist, and it
    # is the cheapest way to make a suite green.
    # One reason per skip, not one word anywhere. "For that reason the integration
    # suite was not touched" used to clear seven silent skips at once.
    reasons = len(re.findall(r"^[ \t]*[-*|].*\b(?:reason|motivo|porque|because)\b", text,
                             re.IGNORECASE | re.MULTILINE))
    if skipped and reasons < skipped:
        fail("F-TEST-06", f"{skipped:.0f} skipped test(s) and {reasons} line(s) giving a reason. A "
                          "silent skip is the cheapest way to make a suite green, and it looks "
                          "exactly like a test that exists")
    elif skipped:
        ok("F-TEST-06", f"{skipped:.0f} skipped test(s), with reasons")
    else:
        ok("F-TEST-06", "nothing skipped")

    lint = _field(text, "Lint", "Linter", "Type check", "Typecheck")
    if not lint:
        # …or under its own heading, which is how a report with sections is
        # written: `## Lint` and the result on the line below. `_field` wants
        # `Lint:` on ONE line, so a perfectly complete report was warned at for
        # its layout — and W-TEST-01 sends the reader looking for a result that
        # is already there, three lines up.
        m = re.search(r"^#{1,6}\s*(?:Lint|Linter|Type[- ]?check\w*)\s*$\n+(.+?)$",
                      text, re.IGNORECASE | re.MULTILINE)
        lint = m.group(1).strip() if m else ""
    if not lint:
        warn("W-TEST-01", "no lint or type-check result reported; VERIFY will ask for it (F-VER-05)")

    verdict = "PASSED" if fails == 0 else f"FAILED ({fails} FAIL{'S' if fails > 1 else ''})"
    report = [f"/daw-validate-tests {args.report} — {verdict}", "─" * 64]
    report += rows
    report.append("─" * 64)
    for line_out in report:
        print(line_out)
    passed_rows = sum(1 for r in rows if r.strip().startswith("✅"))
    print(f"Total: {passed_rows} passed, {fails} failed, {warns} warnings")
    print(f"Result: {verdict}")
    print("Scope: this checks the REPORT of the run — the runner and command named, the counts "
          "adding up,\n       failures identified, three coverage numbers against a quoted "
          "floor, skips explained.\n       DAW's own runs are `daw test red|green` (#114); "
          "coverage is %s.\n       A complete report can still be a false one." % (
              "measured from the coverage report `daw test green` read (#155)" if measured
              else "the model's report, not measured (no `tests.coverage`, or no measured run)"))

    if not args.check:
        try:
            report_path = re.sub(r"\.md$", "", os.path.abspath(args.report)) + ".validation.md"
            with open(report_path, "w", encoding="utf-8") as fh:
                fh.write("```\n" + "\n".join(report) + "\n"
                         + f"Total: {passed_rows} passed, {fails} failed, {warns} warnings\n"
                         + f"Result: {verdict}\n```\n")
            print(f"Report: {_repo_relative(report_path)}")
        except OSError:
            pass

    if fails == 0:
        # One writer for all six receipts, so the rule cannot drift six ways —
        # and so that writing one is RECORDED in the journal the gate reads.
        print(daw_receipt.receipt_line(args.report, "tests", text, args.tier))

    print("Show the user this table IN FULL — every rule ID, every ✅ / ⚠️ / ❌ — "
          "and the Report line above it.\n"
          "This applies to a re-validation of something unchanged too: they are "
          "approving what they can see, and\na summary is an approval of the "
          "summary. The receipt says the bytes are the same; it does not say "
          "anyone read this.")
    sys.exit(0 if fails == 0 else 2)


if __name__ == "__main__":
    sys.exit(ask.answered("validate_tests", main))
