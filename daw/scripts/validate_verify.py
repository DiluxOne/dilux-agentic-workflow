#!/usr/bin/env python3
"""daw-verify-module, the mechanical half — run by the skill, never re-derived.

**Read this before assuming what the receipt means.** This script runs nothing.
The one rule about runs, F-VER-07, reads the receipts `daw test green <block>`
left when it ran the project's declared command (`tests.local`, #114): every
block has one, and no production file changed after it. F-VER-08 (#155) reads
the coverage receipt the same run wrote from the project's own coverage report
(`tests.coverage`), and F-VER-03 then judges those numbers, not the report's.
F-VER-09 and F-VER-10 (#252) read no run and no report: whether the project
declares its test levels (`tests.levels`) and, when it does, whether a test of
its test files was removed or newly skipped since the merge base.
Without `tests.local`,
or with a run that could not start, the tests are "not proven" (a refusal under
`tests.local.required: true`). Everything else verifies that **the verdict was
written and is complete** — that
every AC in the PRD is accounted for, every block of the spec (on FIX, every
step and test of the fix-plan) is accounted for,
the three coverage numbers are stated and meet the minimum the rules set, and
lint and the sad paths have an answer instead of a silence.

That is a smaller claim than "verified", and it is the whole claim. The other
numbers in the report are still the model's report of what it ran. What changes is that
a VERIFY phase can no longer close with a verdict that never mentions half the
acceptance criteria — which is what the `verify` boolean allowed, and what a
reader six months later would have had no way to notice.

Rules mirror `.daw/rules/validation-rules.instructions.md` §5 — the catalog is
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
import daw_change  # noqa: E402 — the one reader of a ticket's FR/NFR/AC

def _promised_tests(spec_text):
    """The test NAMES a spec promises — read only where it promises them.

    Two things are deliberate here, and both were paid for.

    **Where it looks.** Scanning the whole document for anything starting with
    `test` also read each block's **Files** — so `tests/fakes.py`, which holds
    no test at all, counted as one. Round 6 measured the result: "all 19 test(s)
    the spec promised are reported" over a spec promising 16 and a suite running
    16. Worse than the wrong number was what it taught: the FAIL before it was
    closed by adding the FILE NAMES to the report, which is precisely what this
    rule had misread. A count nobody can reproduce is the same defect as a count
    measured from nothing, one direction over.

    **What counts as a name.** A path is not a test. `tests/test_x.py::test_y`
    keeps the half after `::` — that IS a test — and what is left has to be an
    identifier, which no path can be. The optional backtick is not decoration
    either: the
    spec skill writes every name as `` `test_x` ``, and without it this rule
    once read 13 promised tests as zero and vouched for all of them.
    """
    names = []
    for body in _required_tests_parts(spec_text):
        for raw in re.findall(r"^[ \t]*[-*]\s+(?:\[[ x]\]\s*)?([^\s,]+)", body, re.MULTILINE):
            name = raw.strip("`").rsplit("::", 1)[-1].strip("`")
            # An identifier, which is what excludes the paths: `/` and `.` are
            # not word characters, so `tests/fakes.py` — a file holding no test
            # at all — cannot pass this and be counted as one.
            if re.fullmatch(r"test[\w-]+", name, re.IGNORECASE):
                names.append(name)
    return list(dict.fromkeys(names))


def _required_tests_parts(spec_text):
    """Every part of a spec where required tests are listed.

    Both shapes the templates use: the bold label inside a block, and the
    section heading a fix-plan writes instead. A fix-plan whose tests live under
    `## Tests` is not a spec that promised nothing — and reading it as one is
    how this rule would go green having looked in the wrong place.
    """
    parts = []
    for m in re.finditer(r"^[ \t]*\*\*\s*(?:required tests|tests? requeridos?)\s*\*\*.*$",
                         spec_text, re.MULTILINE | re.IGNORECASE):
        rest = spec_text[m.end():]
        nxt = re.search(r"^[ \t]*(?:\*\*|#{2,4}\s)", rest, re.MULTILINE)
        parts.append(rest[:nxt.start()] if nxt else rest)
    for m in re.finditer(r"^[ \t]*#{2,4}\s+(?:required tests|tests?|pruebas)\b.*$",
                         spec_text, re.MULTILINE | re.IGNORECASE):
        rest = spec_text[m.end():]
        nxt = re.search(r"^[ \t]*#{2,4}\s", rest, re.MULTILINE)
        parts.append(rest[:nxt.start()] if nxt else rest)
    return parts


def _fix_steps(spec_text):
    """The numbered steps under a fix-plan's `## Solution — steps`, in order.

    A fix-plan has no `## Block N`: what it promises to change is this list, so
    this is what F-VER-02 holds the report to on FIX. Only the numbers are
    kept, because the report names a step by its number (`Step 2`) and the
    text after it is a path and a sentence, both free to be reworded.
    """
    return list(dict.fromkeys(n for n, _ in _fix_step_texts(spec_text)))


def _fix_step_texts(spec_text):
    """`[(number, text)]` of the same steps, each with the lines under it: what
    F-VER-10 reads for a test the fix-plan asks to remove or to skip."""
    steps = []
    for m in re.finditer(r"^[ \t]*#{2,4}\s+(?:solution|soluci[oó]n)\b.*$",
                         spec_text, re.MULTILINE | re.IGNORECASE):
        rest = spec_text[m.end():]
        nxt = re.search(r"^[ \t]*#{1,4}\s", rest, re.MULTILINE)
        body = rest[:nxt.start()] if nxt else rest
        found = list(re.finditer(r"^[ \t]*(\d+)[.)]\s+\S", body, re.MULTILINE))
        ends = [m.start() for m in found[1:]] + [len(body)]
        steps += [(m.group(1), body[m.end() - 1:end]) for m, end in zip(found, ends)]
    return steps


def _fix_tests(spec_text):
    """Every test a fix-plan promises, as (how the report names it, label).

    A fix-plan's tests are mostly sentences — the template's first one is the
    regression test, described, not named — and reading them for `test_x` the
    way a spec is read finds none, which refused every FIX. So a bullet that
    opens with a test identifier is held to that name, as on a spec, and a
    bullet that is only a description is held to its position, `Test N`: a
    sentence has no stable name, and matching its words would break on the
    first rewording.
    """
    out = []
    for body in _required_tests_parts(spec_text):
        for raw in re.findall(r"^[ \t]*[-*]\s+(?:\[[ x]\]\s*)?(\S.*)$", body, re.MULTILINE):
            name = raw.split()[0].rstrip(",").strip("`").rsplit("::", 1)[-1].strip("`")
            if re.fullmatch(r"test[\w-]+", name, re.IGNORECASE):
                out.append((name, name))
                continue
            n = len(out) + 1
            desc = re.sub(r"\*\*|`", "", raw).strip()
            desc = desc if len(desc) <= 40 else desc[:40].rstrip() + "…"
            out.append(("Test %d" % n, 'Test %d — "%s"' % (n, desc)))
    return out


def _check_fix_plan(spec_text, spec_path, text, fail, ok):
    """F-VER-02 and F-VER-06 for a fix-plan: every step done, every test there.

    A step or a test counts only when the report names it on a line that does
    not mark it failing — the same reading F-VER-01 gives an AC. Naming a
    failed step is not doing it, and a verdict listing `Step 2 ❌` is a verdict
    that says the fix is incomplete.
    """
    lines = text.splitlines()

    def verdict(rx):
        hits = [ln for ln in lines if rx.search(ln)]
        if not hits:
            return "no verdict in the report"
        if any(FAILING.search(ln) for ln in hits):
            return "reported failing"
        return None

    steps = _fix_steps(spec_text)
    if not steps:
        # The emptiness every rule here refuses: a fix-plan with no numbered
        # step is not one this can hold a report to, and "all 0 steps done"
        # would say the fix was complete having looked at nothing.
        fail("F-VER-02", "the fix-plan names no steps under '## Solution — steps' (%s), so "
                         "there was nothing to check the report against. Point --spec at this "
                         "ticket's fix-plan" % _repo_relative(spec_path))
    else:
        undone = []
        for s in steps:
            why = verdict(re.compile(r"\b(?:step|paso)\s*%s\b" % s, re.IGNORECASE))
            if why:
                undone.append(f"Step {s} ({why})")
        if undone:
            fail("F-VER-02", f"fix-plan step not done: {', '.join(undone)}")
        else:
            ok("F-VER-02", f"all {len(steps)} fix-plan step(s) are done")

    tests = _fix_tests(spec_text)
    if not tests:
        fail("F-VER-06", "not one test could be read from the fix-plan's '## Tests'. A fix "
                         "promises at least its regression test, so this is a NO, not a pass "
                         "over nothing")
        return
    absent = []
    for key, label in tests:
        if key.startswith("Test "):
            why = verdict(re.compile(r"\b%s\b" % key.replace(" ", r"\s*"), re.IGNORECASE))
        else:
            why = verdict(re.compile(re.escape(key)))
        if why:
            absent.append(f"{label} ({why})")
    if absent:
        fail("F-VER-06", f"test promised by the fix-plan and absent or failing in the report: "
                         f"{', '.join(absent[:5])}{' (and others)' if len(absent) > 5 else ''}")
    else:
        ok("F-VER-06", f"all {len(tests)} test(s) the fix-plan promised are reported")


def _project_floor(report_path):
    """The project's coverage floor from AGENTS.md §Testing; 80 when it states none.

    The catalog (F-VER-03) reads: at or above THE PROJECT'S floor, from
    AGENTS.md §Testing, with testing.instructions.md supplying 80/80/80 only
    where the project states none. This used to be a constant — 80, always —
    so a project that raised its floor to 90 was verified against a number it
    never chose, and the prose and the code said different things about whose
    floor this is. Measured on a live run (2026-08-25).
    """
    agents = daw_receipt.find_upward(report_path, "AGENTS.md")
    if not agents:
        return 80.0
    try:
        text = open(agents, encoding="utf-8", errors="replace").read()
    except OSError:
        return 80.0
    sec = re.search(r"^#{1,3}[ \t]*Testing\b(.*?)(?=^#{1,3}[ \t]|\Z)", text,
                    re.MULTILINE | re.DOTALL | re.IGNORECASE)
    if not sec:
        return 80.0
    m = re.search(r"(\d+(?:\.\d+)?)[ \t]*%", sec.group(1))
    return float(m.group(1)) if m else 80.0


# `❌` is not a word character, so inside a `\b(...)\b` group it demanded a word
# character on BOTH sides of it — and every shape the verify skill tells the
# model to write (`- AC-01 ❌`, `| AC-01 | ❌ |`) has a space or a pipe there.
# Only `x❌y` ever matched. A report marking every criterion failed read as
# "all N AC carry a passing verdict", F-VER-01 passed, and the receipt was
# written. The mark carries its own boundary; it does not need one imposed.
FAILING = re.compile(r"(?:\b(?:fail|failed|falla|fallo|fallido|error)\b|❌|✗|✘)", re.IGNORECASE)
# `sad-path` as well as `sad path`: the hyphenated adjective is the ordinary
# English spelling in front of a noun ("sad-path tests"), and a rule that reads
# one and not the other refuses the report for a punctuation mark.
SAD_PATH = re.compile(r"\b(sad[ -]path|camino triste|invalid|inv[aá]lid|negative test|"
                      r"entrada inv[aá]lida|edge case|caso borde)\b", re.IGNORECASE)


def _repo_relative(path):
    ab = os.path.abspath(path)
    idx = ab.rfind(os.sep + "docs" + os.sep)
    if idx > 0:
        return ab[idx + 1:]
    try:
        rel = os.path.relpath(ab)
        return rel if not rel.startswith(os.pardir) else ab
    except ValueError:
        return ab


def _coverage(text):
    """The three numbers, however the report phrases them."""
    out = {}
    for key, pat in (("line", r"(?:line|l[ií]nea)s?"),
                     ("branch", r"(?:branch|rama)s?"),
                     ("function", r"(?:function|funci[oó]n|funciones)")):
        m = re.search(pat + r"[^\n%]{0,40}?(\d{1,3}(?:[.,]\d+)?)\s*%", text, re.IGNORECASE)
        if not m:
            m = re.search(r"(\d{1,3}(?:[.,]\d+)?)\s*%[^\n]{0,20}?" + pat, text, re.IGNORECASE)
        if m:
            out[key] = float(m.group(1).replace(",", "."))
    return out


def _find(path_of_report, name_pattern, subdir, stems):
    m = re.match(name_pattern, os.path.basename(path_of_report))
    if not m:
        return None
    here = os.path.dirname(os.path.abspath(path_of_report))
    for stem in stems:
        p = os.path.normpath(os.path.join(here, "..", subdir, "%s-%s.md" % (stem, m.group(1))))
        if os.path.exists(p):
            return p
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--tier", default="FEATURE", choices=daw_receipt.TIERS)
    ap.add_argument("--check", action="store_true",
                    help="run the same rules and print the same table and the receipt it would "
                         "write, writing nothing (no receipt, no journal line, no report): "
                         "what `daw verify` runs")
    ap.add_argument("--prd", default=None)
    ap.add_argument("--spec", default=None)
    args = ap.parse_args()
    rules = daw_receipt.rules_tier(args.tier)       # the receipt keeps the real type
    daw_receipt.CHECK = args.check

    if rules == "QUICK-FIX":
        print("validate_verify: tier QUICK-FIX has no VERIFY phase (catalog §Tier Modifier). "
              "Nothing to validate.", file=sys.stderr)
        sys.exit(3)

    try:
        text = open(args.report, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"validate_verify: cannot read {args.report}: {exc}", file=sys.stderr)
        sys.exit(3)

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

    prd_path = args.prd or _find(args.report, r"verify-(.+)\.md$", "prd", ("prd",))
    spec_path = args.spec or _find(args.report, r"verify-(.+)\.md$", "specs", ("spec", "fix"))
    # A fix-plan is read as a fix-plan: by the tier, or by the document the
    # ticket resolved to. Reading one as a spec asked it for `## Block N` and
    # `test_x` names it never has, and refused every correct FIX.
    is_fix = rules == "FIX" or bool(
        spec_path and os.path.basename(spec_path).startswith("fix-"))

    # `--prd` and `--spec` are chosen by whoever runs this, and nothing tied
    # them to the ticket the report is about — so the verdict for T-1 could be
    # checked against T-2's documents, or against any file at all. When the
    # report names its ticket, the documents have to name the same one. When it
    # does not (a scratch filename), there is nothing to compare and this says
    # nothing rather than guessing.
    _ticket = re.match(r"verify-(.+)\.md$", os.path.basename(args.report))
    if _ticket:
        want = _ticket.group(1)
        for flag, given in (("--prd", args.prd), ("--spec", args.spec)):
            if not given:
                continue
            stem = os.path.basename(given)
            if not re.search(r"-%s\.md$" % re.escape(want), stem):
                print("validate_verify: %s is %s, which is not a document for ticket %s. The "
                      "verdict for one ticket cannot be checked against another's documents; "
                      "pass this ticket's, or omit the flag and let it be resolved by name."
                      % (flag, stem, want), file=sys.stderr)
                sys.exit(3)

    # F-VER-01: every AC of the ticket's what accounted for, and none reported
    # failing — read through `daw_change.what_of`: the PRD when one is on disk
    # (the define gate's rule, `define_change`), else the change DEFINE wrote. `--prd` still wins when given.
    ticket = _ticket.group(1) if _ticket else None
    change, what, source, what_error = None, None, None, None
    try:
        if ticket and not args.prd:
            change = daw_change.define_change(daw_receipt.repo_root(args.report), ticket)
        if change:
            what, source = daw_change.what_of(daw_receipt.repo_root(args.report), ticket)
        elif prd_path:
            what, source = daw_change.what_of(daw_receipt.repo_root(args.report), ticket,
                                              prd_path)
    except daw_change.ChangeError as why:
        what_error = str(why)
    where = "the change" if change and not what_error else "the PRD"
    acs = [i["id"] for i in what["AC"]] if what else []
    if rules == "FIX" and not prd_path and not change and not what_error:
        # FIX's DEFINE writes an RCA, often no PRD, and the skill takes a PRD
        # only for FEATURE. With none passed and none found, the fix-plan IS
        # the contract, and F-VER-02/06 below hold the report to all of it. A
        # PRD that exists is still checked: only its absence is answered here.
        # The tier asked for, not the document found: the receipt records the
        # tier and the gate compares it, so a FEATURE whose spec resolved to a
        # fix-plan is not spared its criteria.
        ok("F-VER-01", "tier FIX: no PRD for this ticket — the fix-plan's steps and tests "
                       "are the contract")
    elif what_error:
        fail("F-VER-01", "AC coverage was NOT checked: " + what_error)
    elif not what:
        fail("F-VER-01", "the PRD could not be read, so AC coverage was NOT checked. "
                         "Pass --prd <path> and run again")
    elif not acs:
        # Zero criteria is not "every criterion accounted for". `--prd` is chosen
        # by whoever runs this, and pointing it at any file with no AC bullets
        # printed "all 0 AC from the PRD carry a passing verdict" and passed — a
        # green rule whose subject was empty, which is the same nothing-measured
        # this project refuses everywhere else. A PRD with no acceptance criteria
        # is not one this can check: either the wrong file was passed, or the PRD
        # has nothing to verify against yet.
        fail("F-VER-01", "%s names no acceptance criteria (%s), so there was nothing to "
                         "check the report against. Point --prd at this ticket's PRD, or write "
                         "the criteria before verifying against them"
             % (where, source if change else _repo_relative(source)))
    else:
        unmentioned = [a for a in acs if not re.search(r"\b%s\b" % a, text)]
        if unmentioned:
            fail("F-VER-01", f"AC with no verdict in the report: {', '.join(unmentioned)}")
        else:
            failing = [a for a in acs
                       for ln in text.splitlines()
                       if re.search(r"\b%s\b" % a, ln) and FAILING.search(ln)]
            if failing:
                fail("F-VER-01", f"AC reported as failing: {', '.join(sorted(set(failing)))}")
            else:
                ok("F-VER-01", f"all {len(acs)} AC from {where} carry a passing verdict")

    # F-VER-02 / F-VER-06: every block, and every test the spec promised.
    spec_text = ""
    if spec_path:
        try:
            spec_text = open(spec_path, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError):
            spec_text = ""
    if not spec_text:
        fail("F-VER-02/06", "the spec could not be read, so block and test coverage were NOT "
                            "checked. Pass --spec <path> and run again")
    elif is_fix:
        _check_fix_plan(spec_text, spec_path, text, fail, ok)
    else:
        blocks = re.findall(r"^##\s+Block\s+(\d+)", spec_text, re.MULTILINE)
        missing = [f"Block {b}" for b in blocks
                   if not re.search(r"block\s*%s\b" % b, text, re.IGNORECASE)]
        if not blocks:
            # Same emptiness as F-VER-01, one document over: a spec with no
            # `## Block` heading is not the spec for this ticket, and "all 0
            # spec block(s) are accounted for" said the work was covered.
            fail("F-VER-02", "the spec names no blocks (%s), so there was nothing to check the "
                             "report against. Point --spec at this ticket's spec"
                             % _repo_relative(spec_path))
        elif missing:
            fail("F-VER-02", f"spec block with no verdict in the report: {', '.join(missing)}")
        else:
            ok("F-VER-02", f"all {len(blocks)} spec block(s) are accounted for")

        promised = _promised_tests(spec_text)
        if not promised:
            fail("F-VER-06", "not one test name could be read from the spec's 'Required tests'. "
                             "Either the spec promises no tests — which F-SPEC-06 refuses — or "
                             "the names are in a format this rule cannot parse; both are a NO "
                             "from a rule that would otherwise pass having measured nothing")
        else:
            absent = [t for t in dict.fromkeys(promised) if t not in text]
            if absent:
                fail("F-VER-06", f"test promised by the spec and absent from the report: "
                                 f"{', '.join(absent[:5])}{' (and others)' if len(absent) > 5 else ''}")
            else:
                ok("F-VER-06", f"all {len(set(promised))} test(s) the spec promised are reported")

    # F-VER-03: the three numbers, and the floor they have to clear — the
    # PROJECT's floor, read from AGENTS.md §Testing, 80 when it states none.
    # Since #155 the numbers are the ones DAW measured, when `tests.coverage`
    # is set and its receipt holds: the model's are then ignored, and a figure
    # the format does not carry is not asked for.
    minimum = _project_floor(args.report)
    measured = None
    try:
        import daw_coverage  # same directory
        _croot = daw_receipt.repo_root(args.report)
        measured = daw_coverage.measured(_croot, ticket or daw_coverage.daw_tests.current_ticket(
            _croot))
    except ask.CouldNotAsk as why:
        fail("F-VER-03", "which ticket this is of is not known, so neither is what was measured: "
                         "%s" % why)
    except Exception:                                         # noqa: BLE001
        measured = None
    if measured:
        cov = {k: measured[k] for k in ("line", "branch", "function") if measured[k] is not None}
        unmeasured = [k for k in ("line", "branch", "function") if measured[k] is None]
        whose = "measured from the coverage report"
        note = ("; %s not measured (the report does not carry it)" % ", ".join(unmeasured)
                if unmeasured else "")
    else:
        cov = _coverage(text)
        unmeasured = []
        whose = "stated"
        note = " (the report's numbers: reported by the model, not measured)"
    absent = [k for k in ("line", "branch", "function") if k not in cov and k not in unmeasured]
    if absent:
        fail("F-VER-03", f"coverage not stated for: {', '.join(absent)} "
                         f"(the report has to carry all three){note}")
    else:
        below = [f"{k} {v:.0f}%" for k, v in cov.items() if v < minimum]
        if below:
            src = "AGENTS.md §Testing" if minimum != 80.0 else "the method default"
            fail("F-VER-03", f"coverage below the {minimum:.0f}% minimum ({src}): "
                             + ", ".join(below) + note)
        else:
            ok("F-VER-03", "%s coverage all %s and ≥ %.0f%%%s"
               % (", ".join(cov) or "no", whose, minimum, note))
        business = [f"{k} {v:.0f}%" for k, v in cov.items() if minimum <= v < 90]
        if business:
            warn("W-VER-02", f"between {minimum:.0f}% and 90% — business logic should be "
                             "higher: " + ", ".join(business))

    # F-VER-04 / F-VER-05: an answer, not a silence.
    if SAD_PATH.search(text):
        ok("F-VER-04", "the report names sad-path testing")
    else:
        fail("F-VER-04", "no sad-path test named: only the happy path was verified, or only the "
                         "happy path was reported")

    if re.search(r"\b(lint|ruff|eslint|mypy|tsc|type check|typecheck|pyright)\b", text, re.I):
        line = next((ln for ln in text.splitlines()
                     if re.search(r"\b(lint|ruff|eslint|mypy|tsc|typecheck)\b", ln, re.I)), "")
        if FAILING.search(line):
            fail("F-VER-05", "the report says the linter or type checker fails")
        else:
            ok("F-VER-05", "lint / type check reported and clean")
    else:
        fail("F-VER-05", "no lint or type-check result in the report — if the project has none "
                         "configured, the report has to say so")

    # F-VER-07 (#114): the runs DAW made itself, `daw test green <block>`, one
    # per block, and still true of the production files' current bytes.
    try:
        import daw_tests  # same directory
        _root = daw_receipt.repo_root(args.report)
        _tk = ticket or daw_tests.current_ticket(_root)
        for level, msg in daw_tests.verify_findings(_root, _tk, spec_text):
            {"fail": fail, "warn": warn, "ok": ok}[level]("F-VER-07", msg)
    except Exception as exc:                                  # noqa: BLE001
        fail("F-VER-07", "the test runs could not be judged (%s)" % ask.told(exc))

    # F-VER-08 (#155): the coverage DAW measured from the report the command
    # wrote at `daw test green`, against the floor and the merge base.
    try:
        import daw_coverage  # same directory
        _root = daw_receipt.repo_root(args.report)
        _tk = ticket or daw_coverage.daw_tests.current_ticket(_root)
        for level, msg in daw_coverage.verify_findings(_root, _tk):
            {"fail": fail, "warn": warn, "ok": ok}[level]("F-VER-08", msg)
    except Exception as exc:                                  # noqa: BLE001
        fail("F-VER-08", "the coverage could not be judged (%s)" % ask.told(exc))

    # F-VER-09 (#252, #253): each test is where the tests of its level are, and
    # the receipts of `daw test` record its red and its green run at that level.
    # F-VER-10 (#252): the tests that were there at the merge base and are gone,
    # or skipped, now.
    try:
        import daw_levels  # same directory
        _root = daw_receipt.repo_root(args.report)
        import daw_tests
        _tk = ticket or daw_tests.current_ticket(_root)
        for rule, level, msg in daw_levels.verify_findings(_root, _tk, spec_text):
            {"fail": fail, "warn": warn, "pass": ok}[level](rule, msg)
    except Exception as exc:                                  # noqa: BLE001
        fail("F-VER-09", "the test levels, and the tests removed or skipped, could not be judged "
                         "(%s)" % ask.told(exc))

    rows.append("  👁  F-VER-07, F-VER-08 and, with `tests.levels` set, F-VER-09 rest on runs DAW made")
    rows.append("      (`daw test`), and F-VER-10 on the test files against the merge base; the other")
    rows.append("      numbers are the report's. What else is checked is that the verdict is COMPLETE.")

    result = "PASSED" if fails == 0 else f"FAILED ({fails} FAIL{'S' if fails > 1 else ''})"
    out = [f"/daw-verify-module {args.report} — {result}", "─" * 64]
    out += rows
    out.append("─" * 64)
    passed = sum(1 for r in rows if r.strip().startswith("✅"))
    tail = [f"Total: {passed} passed, {fails} failed, {warns} warnings", f"Result: {result}"]
    for line in out + tail:
        print(line)

    if not args.check:
        try:
            report_path = re.sub(r"\.md$", "", os.path.abspath(args.report)) + ".validation.md"
            with open(report_path, "w", encoding="utf-8") as fh:
                fh.write("```\n" + "\n".join(out + tail) + "\n```\n")
            print(f"Report: {_repo_relative(report_path)}")
        except OSError:
            pass

    if fails == 0:
        # One writer for all six receipts, so the rule cannot drift six ways —
        # and so that writing one is RECORDED in the journal the gate reads.
        print(daw_receipt.receipt_line(args.report, "verify", text, args.tier))

    # The table above is for the USER, and it does not reach them by itself.
    #
    # Twice now, live, a model ran this script and showed the person a summary:
    # "PASSED (7 checks)". Both times the instruction not to existed — in the
    # skill and in the catalog — and both times the model had not loaded either,
    # because it ran the script directly. A rule in a file nobody opened is a
    # rule that is not in the room. This line is: it arrives attached to the very
    # output it governs, in the same context window, every single run.
    print("Show the user this table IN FULL — every rule ID, every ✅ / ⚠️ / ❌ — "
          "and the Report line above it.\n"
          "This applies to a re-validation of something unchanged too: they are "
          "approving what they can see, and\na summary is an approval of the "
          "summary. The receipt says the bytes are the same; it does not say "
          "anyone read this.")

    sys.exit(0 if fails == 0 else 2)


if __name__ == "__main__":
    sys.exit(ask.answered("validate_verify", main))
