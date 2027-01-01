#!/usr/bin/env python3
"""daw-validate-spec, the mechanical half — run by the skill, never re-derived.

Why a script, when the skill already printed a box: because a box a model renders
is a box a model can compress. It happened in a live run — nineteen rules, a
PASSED verdict, and two lines of chat with the rule names squeezed out. Nothing
lied; the reader simply never saw what was checked.

`validate_prd.py` answered that for the PRD and left the spec where it started:
the largest rule family in the catalog (F-SPEC-01…19, W-SPEC-01…03) judged
entirely by the model, with no artifact on disk and nothing binding the verdict
to the bytes that earned it. This file closes that gap the same way, so the two
read alike and the `spec` gate can rest on a receipt instead of a boolean.

What stays with the model is what a parser cannot honestly answer: whether the
design CONTRADICTS the PRD (F-SPEC-12) and whether the terminology DIVERGES from
it (F-SPEC-13). Both are printed as MANUAL lines so their absence is visible
rather than silent — the same contract validate_prd.py uses.

Rules mirror `.daw/rules/validation-rules.instructions.md` §2 — the catalog is
the source of truth; this file implements, it does not redefine.

Exit: 0 = PASSED (warnings allowed) · 2 = FAILED · 3 = cannot read/parse.
"""

import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_config  # noqa: E402 — the one reader of the settings
import daw_levels  # noqa: E402 — the one reader of the test levels and their mark (#251)
import daw_receipt  # noqa: E402 — same directory, resolved above
import daw_change  # noqa: E402 — the one reader of a ticket's FR/NFR/AC
import daw_park  # noqa: E402 — the counters and the limits (#109)
import daw_specs  # noqa: E402 — whose change DAW applies (#207)
import daw_state  # noqa: E402 — where the ticket's state is
import check_facts  # noqa: E402 — the one parser of `Facts about the code` (#150)
import block_graph  # noqa: E402 — the one reader of `Depends on:` (#118)

# A block opens with `## Block N — name`; a fix-plan's unit is a numbered step
# under `## Solution — steps`. Both are what the create-spec templates emit.
BLOCK_HEAD = re.compile(r"^##\s+Block\s+(\d+)\s*[—\-:]?\s*(.*)$", re.MULTILINE)

# The template labels every part of a block in bold. Parsing on the label rather
# than on position is what lets a spec add prose without the parser losing the
# thread.
LABELS = ("Files", "Logic", "Runs it", "New piece", "API contract", "Data model",
          "Input validation", "Error handling", "Required tests", "Completion criterion")

# Vocabulary, in both languages the templates are written in. A spec written in
# Spanish is not a spec with no error handling, and a matcher that only knows
# English says it is.
ENDPOINT = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\b\s+/|endpoint|ruta\s+http", re.IGNORECASE)
SCHEMA = re.compile(r"\b(schema|esquema|migration|migraci[oó]n|table|tabla|entity|entidad|"
                    r"model[oa]?s?|column|columna)\b", re.IGNORECASE)
CONSTRAINT = re.compile(r"\b(nullable|unique|[uú]nico|foreign key|fk|primary key|pk|default|"
                        r"index|[ií]ndice|not null|no nulo|check)\b", re.IGNORECASE)
INPUT_SURFACE = re.compile(r"\b(input|entrada|form|formulario|request body|payload|par[aá]metros|"
                           r"params|query string|upload|campo del usuario)\b", re.IGNORECASE)
# The stems take `\w*` because a stem followed by `\b` is a word that does not
# exist: `rechaz\b` matched no Spanish form ever written, and round 5 watched a
# spec swap "rechazado" for "error" just to please this list — the gate was
# legislating vocabulary, and the artifact deformed to fit it.
SAD_PATH = re.compile(r"\b(invalid\w*|inv[aá]lid\w*|error\w*|fail\w*|falla\w*|fallos?|missing|"
                      r"faltantes?|reject\w*|rechaz\w*|duplicate[sd]?|duplicad\w*|unauthor\w*|"
                      r"no autorizad\w*|forbidden|prohibid\w*|timeouts?|conflict\w*|"
                      r"sad[ -]path|camino triste|"
                      r"400|401|403|404|409|422|429|500)\b", re.IGNORECASE)
# The one thing a block with no error conditions of its own is allowed to say.
# Round 6 measured what its absence cost: a static-render block wrote the truth
# as prose and F-SPEC-10 refused it (prose is not a bullet); written as a bullet
# instead, F-SPEC-16 counted it as an error and demanded a sad-path test for it.
# The truth was unwritable in both directions, so the spec grew a 404 belonging
# to another block, with its test, to please the gate.
#
# Anchored at the start of the bullet and immediately followed by what is
# absent: `- Sin conexión a la DB → error 500` is a real error-handling entry
# that a looser pattern read as a declaration of absence, which would have
# exempted the block from F-SPEC-16 — failing open, in the rule whose whole job
# is to notice a missing test.
NO_ERRORS = re.compile(r"^[ \t]*(?:"
                       r"(?:none|n/?a)\b"
                       r"|(?:no|sin|ninguna|ning[uú]n)\b[\s:,.—–-]*"
                       r"(?:errors?|errores|failure modes?|fallos?|fallas?|"
                       r"condici[oó]n(?:es)?\s+de\s+error|error conditions?)\b"
                       r")", re.IGNORECASE)
# W-SPEC-03, widened by #152: what reverting the pull request does not undo
# (data written, a format others read, something already sent), in both
# languages, and the section that says how to go back instead.
NO_UNDO = re.compile(r"\b(migrations?|migraci[oó]n(?:es)?|persist\w*|writes?|written|writing|"
                     r"escrib\w*|formats?|formatos?|schemas?|esquemas?|send\w*|sent|"
                     r"env[ií]\w*|publish\w*|publica\w*|notif\w*|webhooks?|e-?mails?|"
                     r"correos?)\b", re.IGNORECASE)
GOING_BACK = ("going back", "rollback", "volver atr", "vuelta atr", "reversa")
REGRESSION = re.compile(r"\bregression|regresi[oó]n\b", re.IGNORECASE)
ROLLBACK = re.compile(r"\brollback|revert|reversa|reverse migration|migraci[oó]n inversa\b",
                      re.IGNORECASE)

# ── Facts about the code (#152, F-SPEC-20…26) ─────────────────────────────────
#
# A Spec states what it rests on in the code, in check_facts's syntax, under
# one heading. The section is parsed by check_facts itself, never by a second
# reader here, and checked against the checkout's HEAD before the receipt is
# written. A Spec that rests on no fact says so in one line, in the shape
# NO_ERRORS accepts for a block with no error conditions.
FACTS_TITLE = check_facts.DEFAULT_SECTION
NO_FACTS = re.compile(r"^[ \t]*(?:[-*][ \t]+)?(?:none|n/?a|ninguno|ninguna|ning[uú]n)\b"
                      r"[ \t]*[—–:-]", re.IGNORECASE)
# What check_facts says when it cannot read the section: the Spec's form, which
# is F-SPEC-20. Every other code is about the code at HEAD, which is F-SPEC-21.
FACTS_FORM = ("E-SECTION", "E-FORMAT", "E-ID", "E-QUOTE", "E-ASSUMPTION", "E-SECRET")


def _approved_at(repo, ticket):
    """The commit the ticket's facts were checked at when its Spec was
    approved, from its record `facts-<ticket>.json`, or None.

    `daw verify` re-runs this validator with `--check` at the branch tip, where
    CODE has rewritten the code the facts quote: read at HEAD, every fact a
    block changed would refute a receipt that passed. Under `--check` the facts
    are read at this commit instead; what the default branch changed since is
    daw_facts.stale_facts's question, at the merge base."""
    if not ticket:
        return None
    import daw_facts  # same directory
    try:
        with open(daw_facts.record_path(repo, ticket), encoding="utf-8") as fh:
            commit = json.load(fh).get("commit")
    except (OSError, ValueError, AttributeError):
        return None
    if isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
        return commit
    return None


def _facts_form_and_head(spec_path, text, repo, fail, ok, rows, at=None):
    """F-SPEC-20 and F-SPEC-21: the section is there and readable, and every
    fact it states holds at HEAD, or at `at` (the commit of approval, under
    `--check`). Returns `(value, report)`: the receipt's `facts:` value
    (`none`, or how many facts and assumptions it states) and check_facts's
    report, or `(None, report)` when the section failed."""
    where = "HEAD" if at is None else "the commit of approval"
    body, why = check_facts.find_section(text.split("\n"), FACTS_TITLE)
    if body is None:
        fail("F-SPEC-20", "E-SECTION: %s. A new Spec carries `## %s`: the facts it rests "
                          "on, in check_facts's form, or one line `None — <why>` when it "
                          "rests on none" % (why, FACTS_TITLE))
        return None, None
    content = [ln for _, ln in body if ln.strip()]
    if len(content) == 1 and NO_FACTS.match(content[0]):
        ok("F-SPEC-20", "the Spec says, in one line, that it rests on no fact about the code")
        rows.append("  ·  F-SPEC-21: no fact to check against %s" % where)
        return "none", None
    if at is None:
        report = check_facts.run(spec_path, repo, FACTS_TITLE)
    else:
        import daw_facts  # same directory
        report = daw_facts.run_at(spec_path, repo, at)
    form = [e for e in report.errors if e["code"] in FACTS_FORM]
    if form:
        fail("F-SPEC-20", "check_facts cannot read the section: " + "; ".join(
            "%s %s" % (e["code"], e["message"]) for e in form[:5]))
        rows.append("  ·  F-SPEC-21: not run, the section is not readable")
        return None, report
    ok("F-SPEC-20", "the section states %d fact(s) and %d assumption(s) check_facts reads"
       % (len(report.facts), len(report.assumptions)))
    held = True
    if report.commit is None:
        held = False
        fail("F-SPEC-21", "the facts could not be checked against %s: " % where + "; ".join(
            e["message"] for e in report.errors if e["code"] == "E-PATH") +
            ". A fact nobody checked is not a fact that holds")
    else:
        bad = [f for f in report.facts if f["state"] in ("refuted", "unverified")]
        if bad:
            held = False
            msgs = {(e["id"], e["code"]): e["message"] for e in report.errors}
            fail("F-SPEC-21", "a fact does not hold at %s %s: %s. Correct the fact, or "
                              "the design that rests on it" % (where, report.commit[:12], "; ".join(
                                  "%s %s (%s)" % (f["id"], f["code"] or f["state"],
                                                  msgs.get((f["id"], f["code"]), f["state"]))
                                  for f in bad)))
        else:
            ok("F-SPEC-21", "every fact holds at %s %s" % (where, report.commit[:12]))
    return (len(report.facts) + len(report.assumptions)) if held else None, report


FACT_REF = re.compile(r"\b(?:FACT|ASSUME)-\d{2,}\b")
DECISION = re.compile(r"^[ \t]*(?:[-*][ \t]+)?`?(ASSUME-\d{2,})`?[ \t]*(?:→|->)[ \t]*(.*?)[ \t]*$",
                      re.MULTILINE)
DECIDED = re.compile(r"^decisi(?:on|ón)\s*:\s*\S", re.IGNORECASE)
CHANGES_PRD = re.compile(r"^(?:changes the PRD|cambia el PRD)\b", re.IGNORECASE)
# Whole words (#152 review): a heading such as "Risky inputs" or "Brisk path" is
# not where a mitigation lives.
MITIGATION = re.compile(r"\b(?:mitigations?|risks?|rollbacks?|riesgos?|mitigaci[oó]n(?:es)?)\b",
                        re.IGNORECASE)
# F-SPEC-26: what a block adds that something must run, and the test that
# enters the way it will be entered.
NEW_FILE = re.compile(r"\((?:new|nuevo|nueva)\)", re.IGNORECASE)
TEST_FILE = re.compile(r"(?:^|[/`\s])(?:tests?|__tests__|spec)/|(?:^|[/`\s])test_[\w.-]*|"
                       r"_test\.\w+|\.(?:test|spec)\.\w+", re.IGNORECASE)
NEW_PIECE = re.compile(r"^[ \t]*\*\*New piece\*\*", re.MULTILINE | re.IGNORECASE)
RUN_BY = re.compile(r"^[ \t]*[-*][ \t]+run by[ \t]*:[ \t]*\S", re.MULTILINE | re.IGNORECASE)
DEAD_IF = re.compile(r"^[ \t]*[-*][ \t]+dead if[ \t]*:[ \t]*\S", re.MULTILINE | re.IGNORECASE)
ENTRY_POINT = re.compile(r"\bentry[ -]point\b|\bpunto de entrada\b", re.IGNORECASE)


def _new_piece_missing(body, files, tests):
    """What a block that adds a piece leaves unsaid, or [] (F-SPEC-26)."""
    added = [f for f in files if NEW_FILE.search(f) and not TEST_FILE.search(f)]
    if not added and not NEW_PIECE.search(body):
        return []
    runs = _part(body, "Runs it")
    missing = []
    if not runs:
        missing.append("no **Runs it** part (`run by: …`, `dead if: …`)")
    else:
        if not RUN_BY.search(runs):
            missing.append("no `run by: …` (what calls or starts it)")
        if not DEAD_IF.search(runs):
            missing.append("no `dead if: …` (what could leave it dead with no error)")
    if not any(ENTRY_POINT.search(t) for t in tests):
        missing.append("no Required test marked `entry point`")
    return missing


HEADING_LINE = re.compile(r"^[ \t]*(#{1,6})[ \t]+(.*?)[ \t]*$")


def _outside_facts(text):
    """The Spec's lines, as (number, line), with the facts section left out:
    where a block, a step or a mitigation cites what the section declares."""
    lines = text.split("\n")
    body, _ = check_facts.find_section(lines, FACTS_TITLE)
    inside = {n for n, _ in body or []}
    for i, ln in enumerate(lines, 1):
        if HEADING_LINE.match(ln) and ln.strip().lstrip("#").strip() == FACTS_TITLE:
            inside.add(i)
    return [(i, ln) for i, ln in enumerate(lines, 1) if i not in inside]


def _facts_citations(text, report, units, is_fix, fail, ok):
    """F-SPEC-22…25: what the Spec does with what its section declares.

    `report` is check_facts's report, or None for a Spec that rests on no
    fact, which declares nothing and so may cite nothing."""
    facts = report.facts if report else []
    assumptions = report.assumptions if report else []
    declared = {f["id"] for f in facts} | {a["id"] for a in assumptions}
    outside = _outside_facts(text)

    # F-SPEC-22: a false assumption owes the decision that replaces it.
    false = [a["id"] for a in assumptions if a["state"] == "false"]
    decisions = _section_body(text, ("decisions", "decisiones"))
    said = {}
    for m in DECISION.finditer(decisions):
        said.setdefault(m.group(1), m.group(2))
    undecided, back = [], []
    for aid in false:
        answer = said.get(aid, "")
        if CHANGES_PRD.match(answer):
            back.append(aid)
        elif not DECIDED.match(answer):
            undecided.append(aid)
    if back:
        fail("F-SPEC-22", "%s is false and changes what the PRD asks for: the ticket goes back "
                          "to DEFINE with the go-back (write `goback-proposal.txt`, then `daw park "
                          "--go-back`); this validator does not move the phase"
             % ", ".join(back))
    if undecided:
        fail("F-SPEC-22", "false assumption with no decision: %s. Write `ASSUME-NN → decision: "
                          "<what replaces it>` under `## Decisions`" % ", ".join(undecided))
    if not back and not undecided:
        ok("F-SPEC-22", "every false assumption has its decision (%d)" % len(false))

    # F-SPEC-23: an unverified assumption is settled by a block's test.
    unverified = [a["id"] for a in assumptions if a["state"] == "unverified"]
    tests = []
    for _, body in units:
        tests.append(_part(body, "Required tests"))
        if is_fix:
            tests.append(_section_body(body, ("tests", "pruebas")))
    pool = "\n".join(tests)
    unsettled = [aid for aid in unverified if not re.search(r"\b%s\b" % aid, pool)]
    if unsettled:
        fail("F-SPEC-23", "unverified assumption no block's Required tests name: %s. Name the "
                          "test that settles it" % ", ".join(unsettled))
    else:
        ok("F-SPEC-23", "every unverified assumption is named by a block's test (%d)"
           % len(unverified))

    # F-SPEC-24: a mitigation never rests on what nobody checked.
    shaky = set(unverified) | {f["id"] for f in facts if f["state"] == "unverified"}
    in_mitigation, bad = False, []
    for number, ln in outside:
        h = HEADING_LINE.match(ln)
        if h and len(h.group(1)) >= 2:
            in_mitigation = bool(MITIGATION.search(h.group(2)))
            continue
        if in_mitigation:
            for ref in sorted(set(FACT_REF.findall(ln)) & shaky):
                bad.append("line %d \"%s\" cites %s" % (number, ln.strip()[:80], ref))
    if bad:
        fail("F-SPEC-24", "a mitigation rests on what was not verified: %s" % "; ".join(bad))
    else:
        ok("F-SPEC-24", "no mitigation rests on an unverified fact or assumption")

    # F-SPEC-25: what is cited is declared, and what is declared is cited.
    cited = set()
    for _, ln in outside:
        cited |= set(FACT_REF.findall(ln))
    undeclared = sorted(cited - declared)
    uncited = sorted(declared - cited)
    if undeclared:
        fail("F-SPEC-25", "cited and not declared in `%s`: %s" % (FACTS_TITLE,
                                                                  ", ".join(undeclared)))
    if uncited:
        fail("F-SPEC-25", "declared and cited by no block, step or mitigation: %s. Cite the ID "
                          "where the design rests on it" % ", ".join(uncited))
    if not undeclared and not uncited:
        ok("F-SPEC-25", "every cited ID is declared, and every declared one is cited (%d)"
           % len(declared))


def _section_body(text, names):
    """The body under a `##`/`###` heading whose title starts with one of `names`."""
    body, inside = [], False
    for ln in text.splitlines():
        m = re.match(r"\s*(#{2,4})\s+(.*)$", ln)
        if m:
            title = m.group(2).strip().lower()
            inside = any(title.startswith(n) or n in title for n in names)
            continue
        if inside:
            body.append(ln)
    return "\n".join(body).strip()


def _blocks(text):
    """Every `## Block N` with its body, as (label, body)."""
    heads = list(BLOCK_HEAD.finditer(text))
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        name = (m.group(2) or "").strip()
        label = f"Block {m.group(1)}" + (f" ({name})" if name else "")
        out.append((label, text[m.end():end]))
    return out


def _part(block_body, label):
    """A bold-labelled part of a block, up to the next bold label or the end.

    Returns "" when the label is absent, which is what every completeness rule
    below is really asking about.
    """
    m = re.search(r"^[ \t]*\*\*" + re.escape(label) + r"\*\*.*$", block_body,
                  re.MULTILINE | re.IGNORECASE)
    if not m:
        return ""
    rest = block_body[m.end():]
    nxt = re.search(r"^[ \t]*\*\*(?:" + "|".join(re.escape(x) for x in LABELS) + r")\*\*",
                    rest, re.MULTILINE | re.IGNORECASE)
    return (rest[:nxt.start()] if nxt else rest).strip()


def _bullets(body):
    """Bullet items, with the template's placeholder rows dropped.

    A spec that still carries `- [test name] — validates AC-xx` has not been
    written, it has been copied, and counting the placeholder as content is how
    an empty block passes a completeness check.
    """
    out = []
    for ln in body.splitlines():
        m = re.match(r"\s*(?:[-*]|\d+\.)\s+(?:\[[ x]\]\s*)?(.+)$", ln)
        if not m:
            # A wrapped bullet carries its tail on an indented, marker-less
            # line. Cut there, the tail's words never reach the rules that read
            # items whole: F-SPEC-16 counted a sad-path test as happy because
            # its keyword sat on the second line. Measured in round 5.
            cont = re.match(r"[ \t]+([^-*\s].*)$", ln)
            if cont and out:
                out[-1] += " " + cont.group(1).strip()
            continue
        item = m.group(1).strip()
        if re.fullmatch(r"\[.*\]", item):      # a bare placeholder, nothing else
            continue
        if item:
            out.append(item)
    return out


def _repo_relative(path):
    """The path as the reader will type it: anchored at the repo, not at
    whatever directory the validator happened to be invoked from.

    `os.path.relpath` against the cwd produced `../../../../tmp/...` — a correct
    path nobody can use as a link, which is the whole point of printing it.
    """
    ab = os.path.abspath(path)
    idx = ab.rfind(os.sep + "docs" + os.sep)
    if idx > 0:
        return ab[idx + 1:]
    try:
        rel = os.path.relpath(ab)
        return rel if not rel.startswith(os.pardir) else ab
    except ValueError:
        return ab


def _find_prd(spec_path, spec_text, explicit):
    """The PRD this spec answers to: the flag, else the header table, else the
    conventional path for the ticket named in the filename."""
    if explicit:
        return explicit
    m = re.search(r"^\|\s*PRD\s*\|\s*([^|]+?)\s*\|", spec_text, re.MULTILINE | re.IGNORECASE)
    root = os.path.dirname(os.path.abspath(spec_path))
    if m:
        cand = m.group(1).strip().strip("`")
        for base in (os.getcwd(), os.path.abspath(os.path.join(root, "..", "..", ".."))):
            p = cand if os.path.isabs(cand) else os.path.join(base, cand)
            if os.path.exists(p):
                return p
    m = re.match(r"(?:spec|fix)-(.+)\.md$", os.path.basename(spec_path))
    if m:
        p = os.path.join(root, "..", "prd", "prd-%s.md" % m.group(1))
        if os.path.exists(p):
            return os.path.normpath(p)
    return None



# ── The corrective loop has a ceiling, and it is a number ─────────────────────
#
# `PRD loops` / `Spec loops` were incremented by the skills and compared to
# nothing. Four documents named them as one of the three things that stop an
# unattended run, so the ceiling was asserted in prose and unreachable in fact:
# a counter with no limit is a tally, not a stop.
#
# The ceiling is not a wall. It fails, which shuts the gate, which forces the one
# thing the loop cannot produce for itself — a person deciding. Three rounds of a
# model correcting its own document without converging is the signal that what is
# missing is a decision, not another pass.
#
# The ceiling is `limits.gate-attempts` of the config (#109), the same number
# that parks the ticket after that many failed validations: one ceiling, not
# two. Its default, 3, is the ceiling this rule always had.


def _loop_count(text, label):
    m = re.search(rf"^[ \t]*\|\s*{label}\s*\|\s*(\d+)", text, re.IGNORECASE | re.MULTILINE)
    return int(m.group(1)) if m else 0


def _loops_since_human(text):
    """Rounds since a person last decided something, which is what the ceiling
    is about. Absent, it falls back to the running total — an older document has
    no second number, and reading its total is the safe direction to be wrong
    in: it stops sooner, never later."""
    m = re.search(r"^[ \t]*\|\s*Loops since (?:the )?last human decision\s*\|\s*(\d+)",
                  text, re.IGNORECASE | re.MULTILINE)
    return int(m.group(1)) if m else None

# What only the OpenSpec change may say: its requirements and their scenarios.
OPENSPEC_WHAT = re.compile(r"^[ \t]*#{2,6}[ \t]+(Requirement|Scenario):", re.MULTILINE)
COPY_MIN = 40


def _norm(line):
    return " ".join(line.split())


def _copied_lines(text, files):
    """The spec's lines of 40+ characters that are lines of the change's what.

    The what is `proposal.md` and `specs/**`; `tasks.md` and `design.md` are
    the change's own how, and the spec may well agree with them. Whitespace is
    normalised, nothing else: a line rewritten in the spec's own words is not a
    copy, and saying it is would be a judgement a parser cannot defend.
    """
    what = set()
    for relp, body in files:
        tail = relp.split("/", 3)[3] if relp.count("/") >= 3 else relp
        if tail == "proposal.md" or tail.startswith("specs/"):
            what |= {_norm(ln) for ln in body.splitlines() if len(_norm(ln)) >= COPY_MIN}
    return [_norm(ln) for ln in text.splitlines() if _norm(ln) in what]


def _openspec_rules(text, repo, fail, ok, expected=None):
    """F-SPEC-OS-01/02, run for a new FEATURE and for any spec naming a change.

    `expected` is the change DEFINE wrote for this ticket, when it wrote one:
    the spec has to name that one. A spec answering to another ticket's change
    is a how for a what nobody approved for this ticket."""
    named = daw_receipt.openspec_named(text)
    change, files = None, []
    if not named:
        fail("F-SPEC-OS-01", "the spec names no OpenSpec change. A FEATURE classified with "
                             "`what: openspec`, and a FIX that has a change, carries one line, "
                             "`**OpenSpec change:** openspec/changes/<name>`")
    else:
        try:
            change = daw_receipt.openspec_change(text)
            try:
                place = daw_change.change_folder(repo, change)
            except daw_change.ChangeError as why:
                raise daw_receipt.SealError(str(why))
            if not os.path.isfile(os.path.join(repo, *place.split("/"), "proposal.md")):
                raise daw_receipt.SealError("%s has no proposal.md (does the folder exist?)"
                                            % change)
            if expected and change != expected:
                raise daw_receipt.SealError(
                    "the spec names %s, and this ticket's change — the one DEFINE wrote and "
                    "the define gate sealed — is %s. Name that one" % (change, expected))
            files = daw_receipt.change_files(repo, change)
        except daw_receipt.SealError as why:
            fail("F-SPEC-OS-01", str(why))
            change = None
        else:
            ok("F-SPEC-OS-01", f"the spec names one OpenSpec change, {change}, and it has its "
                               "proposal.md")
    heads = [m.group(0).strip() for m in OPENSPEC_WHAT.finditer(text)]
    copied = _copied_lines(text, files) if change else []
    if heads:
        fail("F-SPEC-OS-02", "the spec writes the what that belongs to the OpenSpec change: "
                             + ", ".join(heads[:3]) + " — keep requirements and scenarios there")
    elif copied:
        fail("F-SPEC-OS-02", "the spec copies %d line(s) of the change's proposal or specs, "
                             "first: \"%s\" — link the change, write only the how"
             % (len(copied), copied[0][:80]))
    elif change:
        ok("F-SPEC-OS-02", "the spec writes only the how: no requirement or scenario, and no line "
                           "of the change's proposal or specs")
    return change


def _order_rules(text, fail, ok, rows):
    """F-SPEC-11, 17, 18 and 19 for a spec whose blocks declare `Depends on:`
    (#118). Returns the receipt's `depends:` value, how many blocks it has."""
    blocks = block_graph.read(text)
    if not blocks:
        rows.append("  ·  F-SPEC-11, 17…19: the spec declares no block to put in an order")
        return 0
    unread = block_graph.unreadable(blocks)
    if unread:
        fail("F-SPEC-11", "a block does not say what it waits for: %s. Under its heading, each "
                          "block carries one line, `%s none` or `%s 1, 3` (block numbers)"
             % ("; ".join("Block %d (%s)" % u for u in unread), block_graph.LABEL,
                block_graph.LABEL))
    else:
        ok("F-SPEC-11", "every block declares what it depends on")

    lost = ["Block %d depends on Block %d, which the spec does not have" % m
            for m in block_graph.missing(blocks)]
    lost += ["Block %d is declared more than once, so what depends on it is ambiguous" % n
             for n in block_graph.repeated(blocks)]
    if lost:
        fail("F-SPEC-17", "; ".join(lost))
    else:
        ok("F-SPEC-17", "every dependency names a block of the spec")

    loop = block_graph.cycle(blocks)
    if loop:
        fail("F-SPEC-18", "the dependencies are a cycle, %s: none of those blocks could start"
             % " → ".join(map(str, loop)))
    else:
        ok("F-SPEC-18", "the dependencies have no cycle")

    if not block_graph.sound(blocks):
        rows.append("  ·  F-SPEC-19: not run, the blocks have no sound order yet")
    else:
        shared = block_graph.shared_files(blocks)
        if shared:
            fail("F-SPEC-19", "%s. Neither block waits for the other, so both may be writing it "
                              "at once: make one depend on the other, or give the file to one"
                 % "; ".join("Block %d and Block %d both list `%s`" % s for s in shared))
        else:
            ok("F-SPEC-19", "no two blocks that may run at once list the same file")
    return len(blocks)


STEP = re.compile(r"^[ \t]*\d+[.)][ \t]+", re.MULTILINE)
LINE_NUMBER = re.compile(r"(?::\d+(?:[-,]\d+)*)+$")


def _changed_files(text, blocks):
    """The files the Spec changes, each once and normalised: the first token of
    each **Files** bullet, or, in a fix-plan, the path each numbered step names
    first, without its line. A name with no folder (`loader.ts`, but
    `config.load` too) is that path only when the step names none with one."""
    files = [f for b in blocks for f in b["files"]]
    if not blocks:
        for step in STEP.split(_section_body(text, ("solution", "soluci")))[1:]:
            named = [LINE_NUMBER.sub("", t.strip()) for t in re.findall(r"`([^`]+)`", step)]
            named = [t for t in named if not re.search(r"""\s|://|^/|\w\(|["']""", t)]
            files += ([t for t in named if "/" in t]
                      or [t for t in named if re.search(r"\w\.\w{1,5}$", t)])[:1]
    return list(dict.fromkeys(block_graph.normal(f) for f in files))


def _level_rules(text, repo, name, fail, ok, warn, rows):
    """F-SPEC-27 (#251): with `tests.levels` set, each test says its one level
    and is in that level's paths, and a changed file that asks for a level has
    a test of it. A level that is asked for and not set up yet (no `paths`)
    warns, or refuses under its `blocks`. Returns the receipt's `levels:`
    value, how many tests were judged, or None when the rule does not apply."""
    import daw_tests  # same directory; it reads the blocks with this module's parsing
    try:
        levels = daw_levels.settings(repo)
        if levels is None:
            rows.append("  ·  F-SPEC-27 does not apply: the project declares no `tests.levels`")
            return None
        local = daw_tests.settings(repo) or {}
    except daw_config.Invalid as why:
        fail("F-SPEC-27", "the project's test levels cannot be read, so no test was judged by "
                          "its level: %s" % why)
        return None
    if daw_receipt.approved_before_levels(repo, name):
        rows.append("  ·  F-SPEC-27 does not apply: the Spec was approved before its tests "
                    "had to say their level (#251)")
        return None
    tests, blocks = daw_levels.tests_of(text), daw_tests.blocks(text)
    where = {}
    for b in blocks:
        where.setdefault(b["number"], []).extend(b["files"])

    def under(file, paths):
        return daw_tests.is_test_file(block_graph.normal(file), paths)

    def said(t):
        return "%s`%s`" % ("" if t["block"] is None else "Block %d: " % t["block"], t["test"])

    unmarked = ["%s has %s" % (said(t), "%d levels (%s)" % (len(t["levels"]), ", ".join(
        t["levels"])) if t["levels"] else "no level") for t in tests if len(t["levels"]) != 1]
    if not tests:
        unmarked = ["no test can be read under %s" % ("**Required tests**" if blocks
                                                       else "`## Tests`")]
    if unmarked:
        fail("F-SPEC-27", "%s. Each test says its one level in parentheses, right after its name "
                          "in backticks: `` `<file>::<name>` (unit) ``, or (integration), or (e2e)"
             % "; ".join(unmarked))

    outside = []
    for t in tests:
        level = t["levels"][0] if len(t["levels"]) == 1 else None
        paths = levels[level]["paths"] if level in levels else []
        if not paths:
            continue
        if t["file"]:
            why = None if under(t["file"], paths) else "its file is not"
        elif t["block"] is None:
            why = "it names no file (write it whole, `<file>::<name>`), so nothing says it is"
        else:
            why = None if any(under(f, paths) for f in where[t["block"]]) else (
                "it names no file, and none its block lists is")
        if why:
            outside.append("%s is marked (%s) and %s under `tests.levels.%s.paths` (%s)"
                           % (said(t), level, why, level, ", ".join(paths)))
    if outside:
        fail("F-SPEC-27", "%s. Move the test, or mark the level it is of" % "; ".join(outside))

    # A test file is no change to what its level asks for: a unit test beside
    # the page is not the page.
    test_paths = (local.get("paths") or []) + [p for v in levels.values() for p in v["paths"]]
    changed = [f for f in _changed_files(text, blocks) if not under(f, test_paths)]
    marked = {level for t in tests for level in t["levels"]}
    untested, missing = [], False
    for level, given in levels.items():
        asking = ["`%s`" % f for f in changed if under(f, given["asks"])]
        needs = "%s asks for a test of the level `%s` (`tests.levels.%s.asks`)" % (
            ", ".join(asking), level, level)
        if asking and not given["paths"]:
            # Whatever the Spec names: nothing says where a test of it would be.
            missing = True
            why = "%s, which is not set up yet: %s" % (needs, (
                "%s sets it up" % given["ticket"]) if given["ticket"] else (
                "`tests.levels.%s.ticket` names no ticket that sets it up" % level))
            if given["blocks"]:
                fail("F-SPEC-27", "%s. `tests.levels.%s.blocks` stops a ticket until then"
                     % (why, level))
            else:
                warn("F-SPEC-27", why)
        elif asking and level not in marked:
            untested.append(needs)
    if untested:
        fail("F-SPEC-27", "%s, and no test of the Spec is marked with it" % "; ".join(untested))

    if not (unmarked or outside or untested or missing):
        ok("F-SPEC-27", "every test says its one level and is in its paths (%d), and every file "
                        "that asks for a level has a test of it" % len(tests))
    return len(tests)


def _plan_tests(text):
    """The tests a fix-plan names whole, `<file>::<name>`, in backticks or
    not: it has no block, so nothing else says which file a test is in."""
    out = []
    for item in _bullets(_section_body(text, ("tests", "pruebas"))):
        out += re.findall(r"`([^`]+)`", item) + [t.strip(",;:.()*") for t in item.split()]
    return [t for t in out if "::" in t]


def _tests_named(parsed, blocks):
    """F-SPEC-OS-03's findings on the TEST lines of a change, and how many
    scenarios have theirs: exactly one for each scenario the change adds or
    modifies, naming a Required test of the Spec. A removed requirement owes
    none, and one written there is judged like any other."""
    whole = {t for b in blocks for t in b["tests"]}
    bare = {(f, t) for b in blocks for f in b["files"] for t in b["tests"]}
    bad, count = [], 0
    for req in parsed["requirements"]:
        for scn in req["scenarios"]:
            marks, why = scn["tests"], None
            if not marks:
                if req["delta"] in ("REMOVED", "RENAMED"):
                    continue
                why = "it has no TEST line"
            elif len(marks) > 1:
                why = "it has %d TEST lines, and a scenario names one test" % len(marks)
            elif not marks[0]["file"]:
                why = ("`%s` is not `- **TEST** <file>::<name>` with a file of this repository"
                       % marks[0]["text"][:200])
            else:
                file, name = marks[0]["file"], marks[0]["name"]
                if "%s::%s" % (file, name) not in whole and (file, name) not in bare:
                    why = ("`%s::%s` is no Required test of the Spec: name it there as "
                           "`<file>::<name>`, or by its name in a block whose **Files** list "
                           "the file" % (file, name))
            if why:
                bad.append("scenario `%s`: %s" % (scn["header"], why))
            else:
                count += 1
    return bad, count


def _scenario_tests(text, repo, ticket, change, fail, ok, is_fix=False):
    """F-SPEC-OS-03 (#210): each scenario names its test, and PLAN edited
    nothing else of the change DEFINE approved, with its RCA for a FIX (#211).
    Returns the receipt's `tests:` value, or None when it failed."""
    import daw_tests  # same directory; it reads the blocks with this module's parsing
    try:
        parsed = daw_change.parse_change(repo, change)
        defined = daw_receipt.change_defined(repo, change)
        if is_fix:
            with open(os.path.join(repo, *daw_specs.approved_document(ticket, "FIX").split("/")),
                      encoding="utf-8") as fh:
                defined = daw_receipt.fix_defined(repo, fh.read(), change)
        now = daw_receipt.DEFINE_RECEIPT + daw_receipt.digest_of(defined)
    except (OSError, UnicodeDecodeError, daw_change.ChangeError, daw_receipt.SealError) as why:
        fail("F-SPEC-OS-03", "%s cannot be read, so its tests are unknown: %s" % (change, why))
        return None
    blocks = daw_tests.blocks(text)
    if is_fix:
        blocks.append({"files": [], "tests": _plan_tests(text)})
    bad, count = _tests_named(parsed, blocks)
    if bad:
        fail("F-SPEC-OS-03", "%s. PLAN writes one line, `- **TEST** <file>::<name>`, after the "
                             "last bullet of each scenario the change adds or modifies"
             % "; ".join(bad))
    approved = daw_receipt.define_approved(repo, ticket, change)
    if approved is None:
        fail("F-SPEC-OS-03", "the ticket's journal has no receipt of DEFINE for %s, so what was "
                             "approved is unknown. Go back to DEFINE and validate it there" % change)
    elif approved != now:
        fail("F-SPEC-OS-03", "%s is not what DEFINE approved (%s; it is %s now)%s. Beside its TEST "
                             "lines PLAN changes nothing in it, a blank line included, and "
                             "validating it again from here does not approve it. Put the rest "
                             "back as it was, or go back to DEFINE to change it"
             % (change, approved, now, ", or its RCA is not" if is_fix else ""))
    if bad or approved != now:
        return None
    ok("F-SPEC-OS-03", "each scenario the change writes names its test (%d), a Required test of "
                       "the Spec, and the rest of the change is what DEFINE approved" % count)
    return count


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--tier", default="FEATURE", choices=daw_receipt.TIERS)
    ap.add_argument("--check", action="store_true",
                    help="run the same rules and print the same table and the receipt it would "
                         "write, writing nothing (no receipt, no journal line, no report): "
                         "what `daw verify` runs")
    ap.add_argument("--prd", default=None,
                    help="the PRD to check coverage against; found from the spec if omitted")
    args = ap.parse_args()
    rules = daw_receipt.rules_tier(args.tier)       # the receipt keeps the real type
    daw_receipt.CHECK = args.check
    try:
        text = open(args.spec, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"validate_spec: cannot read {args.spec}: {exc}", file=sys.stderr)
        sys.exit(3)

    # The method version of the ticket, through the one reader: `openspec` for a
    # ticket classified since #101, None for one classified before (it keeps
    # the PRD path), `unknown` for a state nobody can read, which is a FAIL
    # below and never quietly the legacy path.
    repo = daw_receipt.repo_root(args.spec)
    what_version = daw_receipt.ticket_what(repo)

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

    # QUICK-FIX has no PLAN phase, so it has no spec to validate. Saying so and
    # exiting 3 is not the same as passing: a run that produced no verdict must
    # not leave a receipt behind.
    if rules == "QUICK-FIX":
        print("validate_spec: tier QUICK-FIX has no PLAN phase and therefore no spec "
              "(catalog §Tier Modifier). Nothing to validate.", file=sys.stderr)
        sys.exit(3)

    is_fix = rules == "FIX"
    units = _blocks(text)
    if is_fix and not units:
        # A fix-plan's unit is the whole document: the template gives it one
        # Solution section rather than numbered blocks.
        units = [("Fix-plan", text)]

    # ── PRD → spec coverage (F-SPEC-01/02/03) ────────────────────────────────
    # Through the one accessor, `daw_change.what_of`: the ticket's PRD when one
    # is on disk (the define gate's rule, `define_change`), else its change. `--prd` still wins when given, and the
    # PRD the header names still answers for a ticket that has no change.
    m_ticket = re.match(r"(?:spec|fix)-(.+)\.md$", os.path.basename(args.spec))
    ticket = m_ticket.group(1) if m_ticket else None
    what, source, expected, what_error = None, None, None, None
    try:
        expected = daw_change.define_change(repo, ticket) if ticket else None
        if args.prd or not expected:
            prd_path = _find_prd(args.spec, text, args.prd)
            if prd_path:
                what, source = daw_change.what_of(repo, ticket, prd_path)
        else:
            what, source = daw_change.what_of(repo, ticket)
    except daw_change.ChangeError as why:
        what_error = str(why)
    from_change = bool(source) and source == expected and not args.prd
    where = "the change" if from_change else "the PRD"

    frs = nfrs = acs = None            # set only when the what parsed to something
    if is_fix:
        # The catalog scopes §2.1 to FEATURE: a fix-plan answers to an RCA, not
        # to a PRD's FR/NFR/AC. Demanding a PRD here failed every fix-plan for
        # the absence of a document its tier does not produce.
        rows.append("  ·  F-SPEC-01/02/03 do not apply to FIX (no PRD; the plan answers to the RCA)")
    elif what_error:
        fail("F-SPEC-01/02/03", "coverage was NOT checked: " + what_error)
    elif not what:
        # Reporting the three as unchecked is the honest move. Silently skipping
        # them is how a spec covering nothing passes coverage.
        fail("F-SPEC-01/02/03", "the PRD could not be read, so coverage was NOT checked. "
                                "Pass --prd <path> and run again")
    else:
        frs, nfrs, acs = ([i["id"] for i in what[p]] for p in ("FR", "NFR", "AC"))
        # A readable PRD that parses to zero IDs is the same emptiness as an
        # unreadable one, one step later: "all 0 FR are referenced" is a rule
        # that measured nothing vouching anyway. `validate_prd.py` refuses such
        # a document too (F-PRD-05), so getting here with empty lists means the
        # wrong file — or a format this parser cannot read. Both are a NO.
        if not frs or not acs:
            fail("F-SPEC-01/02/03", "%s at %s parses to %s, so coverage cannot be "
                                    "checked against it. Point --prd at this ticket's "
                                    "validated PRD" % (
                                        where, source if from_change else _repo_relative(source),
                                        " and ".join(p for p, i in (("no FR", frs), ("no AC", acs))
                                                     if not i)))
            frs = nfrs = acs = None    # sentinel: skip the three rules below

    if frs is not None and not is_fix:
        uncovered = [i for i in frs if not re.search(r"\b%s\b" % i, text)]
        if uncovered:
            fail("F-SPEC-01", f"FR from {where} covered by no block: {', '.join(uncovered)}")
        else:
            ok("F-SPEC-01", f"all {len(frs)} FR from {where} are referenced by a block")

        tests_text = " ".join(_part(b, "Required tests") for _, b in units) or text
        untested = [i for i in acs if not re.search(r"\b%s\b" % i, tests_text)]
        if untested:
            fail("F-SPEC-02", f"AC from {where} named by no test: {', '.join(untested)}")
        else:
            ok("F-SPEC-02", f"all {len(acs)} AC from {where} are named by at least one test")

        # A strategy is prose, not a mention: an NFR listed with nothing beside
        # it is the row that made this rule necessary.
        strategyless = []
        for i in nfrs:
            lines = [ln for ln in text.splitlines() if re.search(r"\b%s\b" % i, ln)]
            if not lines or max(len(re.sub(r"\b%s\b" % i, "", ln).strip(" |-—:")) for ln in lines) < 20:
                strategyless.append(i)
        if strategyless:
            fail("F-SPEC-03", f"NFR with no documented technical strategy: {', '.join(strategyless)}")
        else:
            ok("F-SPEC-03", f"all {len(nfrs)} NFR carry a technical strategy")

    # ── Per-unit completeness (F-SPEC-04/05/06/07/08/09/10/16, W-SPEC-01/02) ──
    if not units:
        fail("F-SPEC-04", "the spec declares no block: nothing here is actionable")
    else:
        # Informational, deliberately not a ✅: STRUCTURE is not a rule in the
        # catalog, and a row that counts toward "passed" while answering to no
        # rule ID is how a checklist starts inflating itself.
        rows.append(f"  ·  {len(units)} {'step group' if is_fix else 'block'}(s) found")

    no_files, no_criterion, no_tests, no_errors = [], [], [], []
    bad_api, bad_model, no_input_rules, untested_errors = [], [], [], []
    no_fr, oversized = [], []
    no_runner = []

    for label, body in units:
        files = _bullets(_part(body, "Files"))
        if is_fix and not files:
            files = _bullets(_part(body, "Solution")) or _bullets(
                _section_body(body, ("solution", "soluci")))
        tests = _bullets(_part(body, "Required tests"))
        if is_fix and not tests:
            tests = _bullets(_section_body(body, ("tests", "pruebas")))
        errors = _bullets(_part(body, "Error handling")) or _bullets(
            _section_body(body, ("error handling", "manejo de errores")))
        criterion = _part(body, "Completion criterion")

        # What this unit BUILDS, which is where an endpoint, a schema or an input
        # surface is actually introduced. Matching the whole body instead read
        # the rollback note "no toca el esquema" as a schema change and failed a
        # fix-plan for having no data model — a false FAIL, which costs more
        # than the rule saves.
        surface = _part(body, "Files") + "\n" + _part(body, "Logic")
        if is_fix and not surface.strip():
            surface = _part(body, "Solution") or _section_body(body, ("solution", "soluci"))

        if not any(("/" in f or "`" in f or re.search(r"\.\w{1,5}\b", f)) for f in files):
            no_files.append(label)
        if not criterion and not is_fix:
            no_criterion.append(label)
        if not tests:
            no_tests.append(label)

        # A block MAY have no error conditions of its own, and saying so is not
        # the same as saying nothing. It is judged here, once, so that F-SPEC-16
        # below is never handed a declaration of absence to demand a test for.
        #
        # And only where it can be true: a block that takes input or touches a
        # schema has at least one way to receive that data wrong, so there the
        # declaration is itself the failure — the block is claiming an exemption
        # its own surface contradicts.
        if len(errors) == 1 and NO_ERRORS.search(errors[0]):
            if INPUT_SURFACE.search(surface) or SCHEMA.search(surface):
                no_errors.append(f"{label} (declares no error conditions, yet it takes input "
                                 f"or touches a schema — data that arrives can arrive wrong)")
            errors = []
        elif not errors:
            no_errors.append(label)

        api = _part(body, "API contract")
        if api:
            missing = [k for k, pat in (
                ("method+path", r"(GET|POST|PUT|PATCH|DELETE)\b|m[eé]todo|method"),
                ("request", r"request|petici[oó]n|body|par[aá]metros"),
                ("response", r"response|respuesta"),
                ("error codes", r"error|c[oó]digo"),
                ("auth", r"auth|autenticaci|autorizaci"),
            ) if not re.search(pat, api, re.IGNORECASE)]
            if missing:
                bad_api.append(f"{label} (missing {', '.join(missing)})")
        elif ENDPOINT.search(surface):
            bad_api.append(f"{label} (an endpoint with no API contract section)")

        model = _part(body, "Data model")
        if model:
            if not CONSTRAINT.search(model):
                bad_model.append(f"{label} (fields with no constraints)")
        elif SCHEMA.search(surface):
            bad_model.append(f"{label} (touches a schema with no Data model section)")

        if INPUT_SURFACE.search(surface) and not _part(body, "Input validation"):
            no_input_rules.append(label)

        # F-SPEC-16: the errors this block wrote down against the tests that
        # name one. Counting is the rule's own wording, and it is the version a
        # parser can defend — which of the two lists a given test belongs to is
        # a judgement, how many there are is not.
        sad = [t for t in tests if SAD_PATH.search(t)]
        if errors and len(sad) < len(errors):
            untested_errors.append(f"{label} ({len(errors)} error(s), {len(sad)} test(s) naming one)")

        # W-SPEC-01 is PRD→spec traceability, and a fix-plan answers to an RCA
        # rather than to FRs. Warning about it there is noise the reader learns
        # to skip, which is how a real warning goes unread.
        # …and not when the coverage table already says which FR this block
        # carries. F-SPEC-01 reads that table and reports every FR covered; this
        # warning read only the block's own body, so one run printed "all 3 FR
        # are referenced by a block" and "block referencing no FR" about the same
        # block, three lines apart. A validator that contradicts itself in one
        # output teaches the reader to skip both rows.
        #
        # Matched on the block NUMBER, which is what a coverage row can be
        # expected to carry: the label also holds the block's name, and the row
        # says `Block 3`, never `Block 3 (the retry queue)`.
        num = re.match(r"Block (\d+)", label or "")
        covered_here = num and re.search(
            r"^[ \t]*\|\s*FR-\d+\s*\|[^|\n]*\bBlock\s*%s\b" % num.group(1),
            text, re.MULTILINE)
        if not is_fix and not re.search(r"\bFR-\d+\b", body) and not covered_here:
            no_fr.append(label)
        missing = _new_piece_missing(body, files, tests)
        if missing:
            no_runner.append("%s (%s)" % (label, "; ".join(missing)))
        if len(files) > 5 or len(body.split()) > 500:
            oversized.append(f"{label} ({len(files)} files, {len(body.split())} words)")

    def verdict(rule, bad, ok_msg, bad_msg):
        if bad:
            fail(rule, f"{bad_msg}: {', '.join(bad)}")
        else:
            ok(rule, ok_msg)

    verdict("F-SPEC-04", no_files, "every block lists the files it creates or modifies",
            "block with no file list")
    if not is_fix:
        verdict("F-SPEC-05", no_criterion, "every block has a verifiable completion criterion",
                "block with no completion criterion")
    verdict("F-SPEC-06", no_tests, "every block lists at least one required test",
            "block with no tests")
    verdict("F-SPEC-07", bad_api, "every endpoint carries a complete contract",
            "incomplete API contract")
    verdict("F-SPEC-08", bad_model, "every schema declares its constraints",
            "data model with no constraints")
    verdict("F-SPEC-09", no_input_rules, "every block taking input documents its validation",
            "input with no documented validation")
    verdict("F-SPEC-10", no_errors, "every block documents its error handling",
            "block with no error handling")
    verdict("F-SPEC-16", untested_errors, "every documented error is named by a test",
            "documented error that appears in no test")

    # F-SPEC-27 (#251): the level of each test, where the project declares its
    # levels. With none declared the receipt stays today's.
    levels_value = _level_rules(text, repo, os.path.basename(args.spec), fail, ok, warn,
                                rows)

    # F-SPEC-11: the ordering. A new FEATURE spec says it block by block, in a
    # line code reads (#118); a fix-plan, whose unit is a step, and a spec
    # approved before #118 say it once, in prose, for the whole document.
    depends_value = None
    if not is_fix and not daw_receipt.approved_before_depends(
            repo, os.path.basename(args.spec)):
        depends_value = _order_rules(text, fail, ok, rows)
    elif _section_body(text, ("dependencies", "dependencias")):
        ok("F-SPEC-11", "dependencies between blocks are declared")
    else:
        fail("F-SPEC-11", "no dependencies section: the execution order is undeclared")
    if depends_value is None:
        rows.append("  ·  F-SPEC-17…19 do not apply: %s" % (
            "a fix-plan's unit is the step" if is_fix else
            "the Spec was approved before its blocks declared `Depends on:` (#118)"))

    if is_fix:
        pool = " ".join(_part(b, "Required tests") + " " + b for _, b in units)
        if REGRESSION.search(pool):
            ok("F-SPEC-14", "the fix-plan declares a regression test")
        else:
            fail("F-SPEC-14", "no regression test: this bug has nothing stopping it from returning")
        rb = _section_body(text, ("rollback", "plan de rollback", "reversa"))
        if rb:
            ok("F-SPEC-15", "the fix-plan has a rollback plan")
        else:
            fail("F-SPEC-15", "no rollback plan (mandatory for FIX, even to say reverting is trivial)")

    # ── Facts about the code (F-SPEC-20…26, #152) ────────────────────────────
    # A Spec approved before #152 (its receipts carry no `facts:` line) goes
    # on under the rules it was approved under, and its receipt stays today's.
    facts_value, facts_report = None, None
    if daw_receipt.approved_before_facts(repo, filename=os.path.basename(args.spec)):
        rows.append("  ·  F-SPEC-20…26 do not apply: the Spec was approved before #152")
    else:
        facts_value, facts_report = _facts_form_and_head(
            args.spec, text, repo, fail, ok, rows,
            at=_approved_at(repo, ticket) if args.check else None)
        if facts_value == "none" or (facts_report is not None and not any(
                e["code"] in FACTS_FORM for e in facts_report.errors)):
            _facts_citations(text, facts_report, units, is_fix, fail, ok)
        verdict("F-SPEC-26", no_runner, "every block that adds a piece says what runs it, what "
                "could leave it dead, and tests it through its entry point",
                "a block adds a piece and does not say what runs it")

    if no_fr:
        warn("W-SPEC-01", f"block referencing no FR — enabler or gold-plating?: {', '.join(no_fr)}")
    if oversized:
        warn("W-SPEC-02", f"large block, consider splitting: {', '.join(oversized)}")
    if not is_fix and SCHEMA.search(text) and not ROLLBACK.search(text):
        warn("W-SPEC-03", "schema changes with no rollback or reverse-migration consideration")
    elif not is_fix and facts_value is not None and not _section_body(text, GOING_BACK):
        undo = NO_UNDO.search(text)
        if undo:
            warn("W-SPEC-03", "the Spec writes data, changes a format others read or sends "
                              "something (`%s`), and has no `Going back` section saying how to "
                              "go back when reverting the pull request is not enough"
                 % undo.group(0))

    # ── The OpenSpec bridge (F-SPEC-OS-01/02/03) ───────────────────────────────
    # A new FEATURE's spec (`what: openspec`) owes a change, and so does the
    # fix-plan of a new FIX that has one (`specs: "daw"`, #211). Any other FIX
    # answers to its RCA, and a legacy ticket (no `what`) to its PRD, so each is
    # held to the bridge only when its spec names a change itself.
    tests_value, fix_change = None, None
    if is_fix and ticket and what_version != daw_receipt.WHAT_UNKNOWN:
        try:
            if daw_specs.applies(daw_specs.ticket_state(repo, ticket)):
                fix_change = daw_change.find_change(repo, ticket)
        except (daw_specs.SpecsUnknown, daw_change.ChangeError) as why:
            fail("F-SPEC-OS-01", "whether the FIX has a change its fix-plan owes is unknown: %s"
                 % why)
    if what_version == daw_receipt.WHAT_UNKNOWN:
        fail("F-SPEC-OS-01", "the ticket's method version cannot be read: its state (%s) is "
                             % daw_state.display(daw_state.state_path(repo)) +
                             "unreadable or its `what` is not one the helper writes. It is not "
                             "read as the legacy path: repair the state, then validate again")
    elif ((what_version == daw_receipt.WHAT_OPENSPEC and not is_fix) or fix_change
          or daw_receipt.openspec_named(text)):
        change = _openspec_rules(text, repo, fail, ok, expected=fix_change or expected)
        # A Spec approved before #210 (its receipts carry no `tests:` line) goes
        # on as it was approved, as with the facts above.
        try:
            state = daw_state.load(daw_state.state_path(repo))
        except daw_state.Corrupt as why:
            state = None
            fail("F-SPEC-OS-03", "the state does not say whether DAW applies the change: %s" % why)
        if change and daw_specs.applies(state) and (not is_fix or change == fix_change):
            # A fix is never one of those: its change is of #211, and a receipt
            # with no `tests:` is of its fix-plan before it had one.
            if not is_fix and daw_receipt.approved_before_tests(
                    repo, filename=os.path.basename(args.spec)):
                rows.append("  ·  F-SPEC-OS-03 does not apply: the Spec was approved before #210")
            else:
                tests_value = _scenario_tests(text, repo, ticket, change, fail, ok, is_fix)

    # What the receipt will hash: the spec and the change it names, whatever the
    # config says — the seal goes by the spec. A change that cannot be sealed is
    # a FAIL, never a receipt over the spec alone.
    sealed = None
    try:
        sealed = daw_receipt.sealed_text(args.spec, text)
    except daw_receipt.SealError as why:
        if not any("F-SPEC-OS-01" in r for r in rows):
            fail("F-SPEC-OS-01", f"the OpenSpec change this spec names cannot be sealed: {why}")

    rows.append("  👁  F-SPEC-12 (contradicts the PRD) and F-SPEC-13 (terminology diverging from")
    rows.append("      the PRD) are MANUAL: judge them and say so explicitly in your report.")

    total_loops = _loop_count(text, "Spec loops")
    since = _loops_since_human(text)
    loops = total_loops if since is None else since
    if since is not None and since > total_loops:
        # The running total counts every round; the second number counts a subset
        # of them. A "since" above the total means one of the two was not being
        # kept — and the one the ceiling reads is the one that would then let the
        # document loop forever, which is the failure this ceiling exists to stop.
        fail("F-SPEC-LOOP", f"the header says {since} loop(s) since the last human decision but only "
             f"{total_loops} in total. The total counts every round and is never reset, so it "
             "cannot be the smaller of the two: one of the counters was not incremented.")
    ceiling = daw_park.gate_limit(args.spec)
    if loops >= ceiling:
        fail("F-SPEC-LOOP", f"this artifact has been through {loops} corrective loops "
                            f"(the ceiling is {ceiling}, `limits.gate-attempts`). Rounds of correcting a "
                            "document without converging is the signal that what is missing is a "
                            "decision, not another pass. Stop and put the open question to the "
                            "user; getting past this means editing it with them and resetting the "
                            "counter with their answer recorded. Under `autonomy: autopilot` this is "
                            "one of the three stops that do not have a mode.")
    else:
        ok("F-SPEC-LOOP", f"{loops} loop(s) since a human decided, under the ceiling of "
                     f"{ceiling}; {total_loops} in total for this document")

    result = "PASSED" if fails == 0 else f"FAILED ({fails} FAIL{'S' if fails > 1 else ''})"
    report = [f"/daw-validate-spec {args.spec} — {result}", "─" * 64]
    report += rows
    report.append("─" * 64)
    passed = sum(1 for r in rows if r.strip().startswith("✅"))
    tail = [f"Total: {passed} passed, {fails} failed, {warns} warnings",
            f"Result: {result}"]
    for line in report + tail:
        print(line)

    # The report is an ARTIFACT, not narration — same reasoning as the PRD's.
    # Persisted, the checklist exists whether or not the model pastes it, and
    # the approval the user gives can point at a file instead of a claim.
    report_path = None
    if not args.check:
        try:
            report_path = re.sub(r"\.md$", "", os.path.abspath(args.spec)) + ".validation.md"
            with open(report_path, "w", encoding="utf-8") as fh:
                fh.write("```\n" + "\n".join(report + tail) + "\n```\n")
            print(f"Report: {_repo_relative(report_path)}")
        except OSError:
            report_path = None

    # One attempt of the `gate` counter (#109): at `limits.gate-attempts`
    # failures the ticket is parked. Never under --check.
    daw_park.record_validation(args.spec, rows, fails > 0, check=args.check)

    if fails == 0:
        # One writer for all six receipts, so the rule cannot drift six ways —
        # and so that writing one is RECORDED in the journal the gate reads.
        change = daw_receipt.openspec_change(text)
        print(daw_receipt.receipt_line(args.spec, "spec", sealed, args.tier,
                                       openspec=change, facts=facts_value,
                                       tests=tests_value, depends=depends_value,
                                       levels=levels_value))
        if change:
            print(f"Seals: {change} — editing it after approval drops the approval")
        # The facts as approved, and the merge base they were found at (#152):
        # what the gates out of CODE and VERIFY check again once the branch
        # takes the default branch (daw_facts.stale_facts).
        if facts_value is not None and ticket and not args.check:
            import daw_facts  # same directory
            try:
                rel = os.path.relpath(os.path.abspath(args.spec), repo).replace(os.sep, "/")
                where = daw_facts.write_record(repo, ticket, rel, facts_report,
                                               none=facts_value == "none")
                print("Facts: %s" % _repo_relative(where))
            except OSError as why:
                print("Facts: not recorded (%s): the gates out of CODE and VERIFY will "
                      "refuse until the Spec is validated again" % why)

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
    sys.exit(ask.answered("validate_spec", main))
