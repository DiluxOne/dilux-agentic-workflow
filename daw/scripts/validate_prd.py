#!/usr/bin/env python3
"""daw-validate-prd, the mechanical half — run by the skill, never re-derived.

Why a script: the skill's box template was already exact, and a live Copilot
run loaded create-prd and validate-prd together as background reading and
"validated" in free prose — theater with a green tint. A report a model renders
is a report a model can skip; a report a script prints is either there or the
command failed. The judgement rules (F-PRD-02 non-binary wording, F-PRD-07
undeclared cross-references, W-PRD-01/03) stay with the model and are printed
as MANUAL lines so their absence is visible instead of silent.

Rules mirror `.daw/rules/validation-rules.instructions.md` §1 — the catalog is
the source of truth; this file implements, it does not redefine.

Exit: 0 = PASSED (warnings allowed) · 2 = FAILED · 3 = cannot read/parse.
"""

import argparse
import hashlib
import importlib.util
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_receipt  # noqa: E402 — same directory, resolved above
import daw_change  # noqa: E402 — the change model, beside it
import daw_park  # noqa: E402 — the counters and the limits (#109)
import daw_split  # noqa: E402 — when a ticket is too big for one (#156)
import daw_specs  # noqa: E402 — what a ticket does to `openspec/specs/` (#207, #211)
import daw_state  # noqa: E402 — which names can be a ticket's
import daw_tickets  # noqa: E402 — the criteria a part takes (#156)


def _familia_members(mapa_path):
    """The member names the family map's table declares — short names, or None."""
    try:
        text = open(mapa_path, encoding="utf-8").read()
    except OSError:
        return None
    names, headers = set(), None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        low = [c.lower() for c in cells]
        if headers is None:
            if any("repo" in c for c in low):
                headers = low
            continue
        if set(c.strip("-: ") for c in low) <= {""}:
            continue
        idx = next((i for i, h in enumerate(headers) if "repo" in h), None)
        if idx is None or idx >= len(cells):
            continue
        name = re.sub(r"[`*]", "", cells[idx]).strip().rsplit("/", 1)[-1]
        if name:
            names.add(name)
    return names or None


def _family_parser():
    """`parse_family_rows`, borrowed from the enforcement core.

    One parser for the family table, and it lives where the gate lives: a row
    this validator blesses under one reading and the write gate judges under
    another is a receipt for a different document. The filename carries a
    dash, so it is loaded the way every caller of the validator loads it.
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "validate-transition.py")
    spec = importlib.util.spec_from_file_location("daw_validate_transition", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.parse_family_rows

# Headers as daw-create-prd emits them (English headers, prose in any language).
SECTIONS = [
    ("Context and Problem", ("context and problem", "contexto")),
    ("Goals", ("goals", "objetivos")),
    ("Functional Requirements", ("functional requirements", "requerimientos funcionales")),
    ("Non-Functional Requirements", ("non-functional requirements", "requerimientos no funcionales")),
    ("Acceptance Criteria", ("acceptance criteria", "criterios de aceptaci")),
    ("Out of Scope", ("out of scope", "fuera de alcance")),
    ("Dependencies", ("dependencies", "dependencias")),
]
FIX_BRIEF_SECTIONS = ("bug", "change", "regression test", "risk")

AMBIGUOUS = re.compile(
    r"\b(should|could|may|ideally|it is recommended|debería|deberia|podría|podria|"
    r"idealmente|se recomienda)\b", re.IGNORECASE)
# The five EARS patterns, composable; SHALL is the load-bearing word.
EARS = re.compile(
    r"\b(THE\s+.+?\s+SHALL|WHEN\s.+?SHALL|WHILE\s.+?SHALL|WHERE\s.+?SHALL|"
    r"IF\s.+?THEN\s.+?SHALL)\b", re.IGNORECASE | re.DOTALL)
UNWANTED = re.compile(r"\bIF\b.+?\bTHEN\b.+?\bSHALL\b", re.IGNORECASE | re.DOTALL)
REQ_ID = re.compile(r"\b(FR|NFR|AC)-(\d+)\b")


def _unfilled(value):
    """Is this still the template's placeholder rather than an answer?

    `[like this]` and `{like this}` both, because this repository ships both:
    the PRD template writes `[Title]` and the fix-brief writes `{one descriptive
    line}`. What is left once the placeholders are removed is what somebody
    actually wrote — `docs/api.md:41 — {describe it}` keeps its path and counts.
    """
    v = (value or "").strip().strip("*_`")
    if not v:
        return True
    return not re.search(r"[0-9A-Za-zÀ-ÿ]", re.sub(r"\[[^\[\]]*\]|\{[^{}]*\}", "", v))


def _after_label(text, label):
    """What the document says after `label:`, or "" if the label is absent.

    Not anchored to the start of a line. A fix-brief is four labelled facts and
    nothing says they must be four bullets — "bug: none. change: everything.
    regression test: none. risk: none." is one line and four answers, and
    demanding a line each refused it for its layout, which is the refusal this
    repository keeps having to take back out.

    The answer ends where the next label begins, so one label's answer is never
    read as the next one's.
    """
    m = re.search(r"\b%s\s*\**\s*:" % re.escape(label), text, re.IGNORECASE)
    if not m:
        return ""
    rest = text[m.end():]
    stops = [rest.find("\n")] + [
        mm.start() for other in FIX_BRIEF_SECTIONS if other != label
        for mm in [re.search(r"\b%s\s*\**\s*:" % re.escape(other), rest, re.IGNORECASE)] if mm]
    stops = [i for i in stops if i >= 0]
    return (rest[:min(stops)] if stops else rest).strip()


def _items(text, prefix):
    """Bullet items carrying an ID of the given prefix, as (id, full_text).

    A bullet whose text after the ID is the template's placeholder is not a
    requirement: `- FR-01: [atomic requirement]` says an FR exists and says
    nothing about what it is. Counting those is how a PRD of placeholders came
    out with three FRs, one NFR and three ACs, all of them traced to each other.
    """
    out = []
    current = None
    for line in text.splitlines():
        # The ID must open the bullet: an AC that CITES "(FR-01)" is not an FR.
        m = re.match(r"\s*[-*]\s+\**(" + prefix + r"-\d+)\**\s*[:.(]", line)
        if m:
            if current:
                out.append(current)
            current = (m.group(1), line)
        elif current and re.match(r"\s{2,}\S", line):
            current = (current[0], current[1] + " " + line.strip())
        else:
            if current:
                out.append(current)
            current = None
    if current:
        out.append(current)
    return out


SPLIT_INDEX = re.compile(r"^\|\s*Status\s*\|\s*Split\s*\|", re.MULTILINE | re.IGNORECASE)


def _split_rows(text):
    """The sub-ticket rows of a split index, as (sub-ticket, [AC ids]) in order.

    One reading for the index (F-PRD-10/11) and for its children (F-PRD-05),
    so the two can never disagree about who was handed which criterion.
    """
    out = []
    for row in re.findall(r"^\|.*$", text, re.MULTILINE):
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        sub = cells[0] if cells else ""
        if re.match(r"^[A-Z]+-\d+[a-z]$", sub):
            out.append((sub, re.findall(r"AC-\d+", " ".join(cells))))
    return out


def _split_parent(prd_path):
    """(index file name, the AC ids its row assigns) when this PRD is a split child.

    A child is `prd-{TICKET}{letter}.md` with `prd-{TICKET}.md` beside it, that
    file a split index (`| Status | Split |`) with a row for the child — what
    the Split Protocol produces, so no part has to declare its parent. None for
    anything else, which keeps the ordinary gap check from AC-01.
    """
    m = re.match(r"^prd-([A-Z]+-\d+[a-z])\.md$", os.path.basename(prd_path))
    if not m:
        return None
    sub = m.group(1)
    index = "prd-%s.md" % sub[:-1]
    try:
        text = open(os.path.join(os.path.dirname(os.path.abspath(prd_path)), index),
                    encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return None
    if not SPLIT_INDEX.search(text):
        return None
    for row_sub, acs in _split_rows(text):
        if row_sub == sub:
            return index, acs
    return None


def _part_row(root, ticket, fail, warn):
    """`(whose word it is, the criteria it gives)` when `ticket` is a part of a
    ticket split by part (#156), from its parent's record as last fetched; the
    criteria are None when nobody here can say them. None for any other ticket.

    A record that cannot be read is a FAIL: its criteria are never counted from
    AC-01 as if the part were a ticket of its own. A checkout with no clone of
    its workspace has no registry to name, and that is said as a warning."""
    try:
        found = daw_tickets.part_of(root, ticket)
    except daw_tickets.NoClone as why:
        warn("F-PRD-05", "which criteria %s takes is not known here, so they were not compared with "
                         "its row: %s" % (ticket, why))
        return ticket, None
    except (daw_tickets.Failed, daw_tickets.Invalid) as why:
        fail("F-PRD-05", "which criteria %s takes is not known: %s" % (ticket, why))
        return ticket, None
    return found and ("the record of %s" % found[0]["id"], found[1]["criteria"])


def _off_its_row(nums, sub, source, assigned):
    """What the numbers `nums` of a part's criteria leave out of the ones
    `source` gives `sub`, and what they add to them."""
    if assigned is None:
        return []
    want = {int(a.split("-")[1]) for a in assigned}
    lost = sorted(want - set(nums))
    return (["missing " + ", ".join("AC-%02d" % n for n in lost)] if lost else []) + [
        "AC-%02d is not assigned to %s by %s" % (n, sub, source) for n in sorted(set(nums) - want)]


def _after_id(item_id, text):
    """The requirement itself, with its identifier removed.

    `_items` keeps the whole bullet so a rule can quote it back to the reader.
    Any rule that then asks a question ABOUT THE CONTENT has to ask it of the
    content — `NFR-01` carries digits, `FR-03` carries digits, and a rule looking
    for a number found the label every time.
    """
    return re.sub(r"^[ \t]*[-*]\s+\**" + re.escape(item_id) + r"\**\s*[:.(]?", "", text, count=1)


def _repo_relative(path):
    """The path as the reader will type it: anchored at the repo, not at
    whatever directory the validator happened to be invoked from. A relpath
    against the cwd printed `../../../../tmp/...` — correct, and useless as the
    link the report line exists to be."""
    ab = os.path.abspath(path)
    idx = ab.rfind(os.sep + "docs" + os.sep)
    if idx > 0:
        return ab[idx + 1:]
    try:
        rel = os.path.relpath(ab)
        return rel if not rel.startswith(os.pardir) else ab
    except ValueError:
        return ab


def _section_body(text, names):
    lines = text.splitlines()
    body, inside = [], False
    for ln in lines:
        if re.match(r"\s*#{2,3}\s", ln):
            title = re.sub(r"\s*#{2,3}\s*", "", ln).strip().lower()
            inside = any(title.startswith(n) or n in title for n in names)
            continue
        if inside:
            body.append(ln)
    return "\n".join(body).strip()



# ── The corrective loop has a ceiling, and it is a number ─────────────────────
#
# `PRD loops` / `Spec loops` were incremented by the skills and compared to
# nothing. Four documents named them as one of the three things that stop an
# unattended run, so the ceiling was asserted in prose and unreachable in fact:
# a counter with no limit is a tally, not a stop.
#
# The ceiling is not a wall. It fails, which shuts the gate, which is what forces
# the one thing the loop cannot produce for itself — a person deciding. Getting
# past it means editing the artifact with them, which is the point: three rounds
# of the model correcting its own document without converging is the signal that
# what is missing is a decision, not another pass.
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


# ── The closest EARS pattern, named ───────────────────────────────────────────
#
# "matches no EARS pattern" tells the writer that the shape is wrong and not
# which shape they were reaching for. The leading keyword says it: a sentence
# that opens with IF wants the unwanted-behaviour pattern, one with WHEN the
# event-driven one. What is missing from that pattern is then named too, which
# is nearly always SHALL — the one word every pattern turns on.
EARS_PATTERNS = (
    ("IF", "unwanted behaviour (IF <trigger>, THEN THE <system> SHALL <response>)"),
    ("WHILE", "state-driven (WHILE <precondition>, THE <system> SHALL <response>)"),
    ("WHERE", "optional feature (WHERE <feature is included>, THE <system> SHALL <response>)"),
    ("WHEN", "event-driven (WHEN <trigger>, THE <system> SHALL <response>)"),
)
UBIQUITOUS = "ubiquitous (THE <system> SHALL <response>)"


def closest_ears(sentence):
    """The EARS pattern this sentence most likely wants, and what it lacks."""
    s = sentence or ""
    name = UBIQUITOUS
    if re.search(r"\bIF\b", s, re.IGNORECASE):
        name = EARS_PATTERNS[0][1]
    else:
        lead = re.match(r"\W*(\w+)", s)
        word = lead.group(1).upper() if lead else ""
        for kw, pretty in EARS_PATTERNS[1:]:
            if word == kw or re.search(r"\b%s\b" % kw, s, re.IGNORECASE):
                name = pretty
                break
    lacks = []
    if not re.search(r"\bSHALL\b", s, re.IGNORECASE):
        lacks.append("SHALL")
    if name == EARS_PATTERNS[0][1] and not re.search(r"\bTHEN\b", s, re.IGNORECASE):
        lacks.append("THEN")
    return name + (" — it has no " + " and no ".join(lacks) if lacks else "")


# F-PRD-02, read mechanically where the change makes it readable: a scenario's
# THEN is the result a test will look for, and these phrases name no result
# anyone can observe. The list is short on purpose: it catches the sentence
# the catalog names ("works correctly") and its siblings, and leaves the
# judgement of everything else to the reader, as the MANUAL line says.
UNMEASURABLE = re.compile(
    r"\b(works?|working|behaves?|functions?|runs?|performs?)\s+(correctly|properly|fine|well|"
    r"as expected|appropriately|as intended|normally)\b|\bas expected\b|\bappropriate(?:ly)?\b|"
    r"\bcorrectly\b|\bproperly\b|\buser[- ]friendly\b|\bseamless(?:ly)?\b|\bintuitive(?:ly)?\b|"
    r"\bfunciona(?:r)? (?:bien|correctamente)\b|\bcorrectamente\b", re.IGNORECASE)
BINDING = re.compile(r"\b(SHALL|MUST)\b", re.IGNORECASE)

# The proposal's sections, as `daw-create-prd` writes them. Risks and
# Mitigations is a WARNING (W-PRD-05) here as it was in the PRD.
CHANGE_REQUIRED = ("Why", "Goals", "What Changes", "Out of Scope", "Dependencies", "Impact")


def _quote(text, limit=200):
    text = " ".join((text or "").split())
    return "\"%s\"" % (text if len(text) <= limit else text[:limit - 1] + "…")


def _in_define(root, ticket):
    """Is `ticket` in DEFINE in this checkout? A state nobody can read is taken
    for one that is: what DEFINE owes is then asked, never passed over."""
    if not ticket:
        return False                    # a change of no ticket
    try:
        path = daw_state.ticket_path(root, ticket)
        if not os.path.lexists(path):
            path = daw_state.state_path(root)
        state = daw_state.load(path) or {}
    except (OSError, ValueError, ask.CouldNotAsk):
        return True
    return state.get("ticket") == ticket and state.get("phase") == "DEFINE"


def _size_rule(root, ticket, criteria, modules, warn, kept=None, part=False):
    """W-PRD-06: which limits of one ticket's size the document passes, and what
    decides it. A warning, because a person sees the PRD as passed beside its
    split; the gate on DEFINE to PLAN is what holds it."""
    try:
        passed = daw_split.over(criteria, modules, daw_split.limits(root))
    except daw_tickets.Failed as why:
        warn("W-PRD-06", str(why))
        return
    if not passed:
        return
    if part:
        end = "the split of its parent decided the size of this part"
    elif kept and daw_split.kept_by_person(root, ticket, kept):
        end = "a person keeps the ticket whole: %s" % kept
    elif kept:
        end = ("its `Kept whole` line opens nothing, because `daw split %s --keep` did not write "
               "it" % ticket)
    else:
        end = ("the PRD's approval shows the split (`daw split --check`), and the person takes it "
               "or keeps the ticket whole")
    warn("W-PRD-06", "%s: %s" % ("; ".join(passed), end))


def _judge_change(parsed, tier, fail, ok, warn, rows, root, ticket=None, row=None):
    """F-PRD-01…09 and W-PRD-01…06 on a parsed change — the PRD's rules, with
    their ids, on the elements that now carry what the PRD carried (the
    catalog's §1 table says which). `row` is `_part_row` of `ticket`, whose
    criteria keep the numbers of its parent's PRD."""
    reqs = parsed["requirements"]
    sections = parsed["sections"]
    live = [r for r in reqs if r["delta"] != "REMOVED"]
    frs = [r for r in reqs if r["kind"] == "FR"]
    nfrs = [r for r in reqs if r["kind"] == "NFR"]
    scenarios = [s for r in reqs for s in r["scenarios"]]

    # F-PRD-08: the proposal's sections, written in, and at least one requirement.
    needed = [n for n in CHANGE_REQUIRED if tier == "FEATURE" or n != "Out of Scope"]
    missing = [n for n in needed if not sections.get(n)]
    unwritten = [n for n in needed if n not in missing and _unfilled(sections.get(n))]
    size, unsaid = {"modules": None, "kept": None}, None
    try:
        size = daw_change.scope_of(parsed["proposal"])
        if size["modules"] is None:
            unsaid = "its Impact does not say which modules the ticket touches"
    except daw_change.ChangeError as why:
        unsaid = str(why)
    if missing:
        fail("F-PRD-08", "proposal.md is missing section(s): %s" % ", ".join(missing))
    elif unwritten:
        fail("F-PRD-08", "proposal.md section(s) still carrying the template's placeholder and "
                         "nothing else: " + ", ".join(unwritten))
    elif unsaid and tier == "FEATURE" and _in_define(root, ticket):
        fail("F-PRD-08", "proposal.md: %s. It is one line, `%s`, and the size of the ticket is "
                         "decided from it" % (unsaid, daw_change.MODULES_LINE))
    elif not reqs:
        fail("F-PRD-08", "the change has no `### Requirement:` under specs/<capability>/spec.md, "
                         "so it says nothing anyone can build or test")
    else:
        ok("F-PRD-08", "the proposal's sections are written in and %d requirement(s) exist in %s"
           % (len(reqs), ", ".join(parsed["files"]) or "specs/"))

    # F-PRD-05: unique, gapless ids across the whole change — of which there must BE some.
    problems = []
    unnamed = ["`%s` (%s)" % (r["header"], r["file"]) for r in reqs if not r["id"]]
    if unnamed:
        problems.append("requirement(s) with no FR-NN / NFR-NN id: " + ", ".join(unnamed))
    blank = ["`%s` under %s" % (s["header"], s["fr"] or "a requirement")
             for s in scenarios if not s["id"]]
    if blank:
        problems.append("scenario(s) with no AC-NN id: " + ", ".join(blank))
    groups = (("FR", [r["id"] for r in frs]), ("NFR", [r["id"] for r in nfrs]),
              ("AC", [s["id"] for s in scenarios if s["id"]]))
    # A fix's change is what it alters of what is described, and an NFR made up
    # for it would stay in the descriptions for good (#211).
    empty = [p for p, ids in groups if not ids and not (p == "NFR" and tier == "FIX")]
    if empty:
        problems.append("no %s in the change — a requirement is `### Requirement: FR-01 <name>` "
                        "or `NFR-01 <name>`, a criterion `#### Scenario: AC-01 <name>`, and a "
                        "battery that measured nothing must not pass" % ", ".join(empty))
    for prefix, ids in groups:
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            problems.append("duplicated " + ", ".join(dupes))
        nums = sorted(int(i.split("-")[1]) for i in set(ids))
        if prefix == "AC" and row:
            problems += _off_its_row(nums, ticket, *row)
            continue
        gaps = ["%s-%02d" % (prefix, n) for n in range(1, nums[-1] + 1) if n not in nums] \
            if nums else []
        if gaps:
            problems.append("missing " + ", ".join(gaps))
    if problems:
        fail("F-PRD-05", "; ".join(problems))
    elif row and row[1] is not None:
        ok("F-PRD-05", "%d FR, %d NFR, %d AC — unique across the change, FR/NFR gapless, the ACs "
           "exactly those %s assigns" % (len(frs), len(nfrs), len(scenarios), row[0]))
    elif not row:
        ok("F-PRD-05", "%d FR, %d NFR, %d AC — unique across the change, gapless"
           % (len(frs), len(nfrs), len(scenarios)))

    # F-PRD-01: every FR requirement carries at least one AC scenario.
    orphans = [r["id"] for r in frs if r["delta"] != "REMOVED" and not r["scenarios"]]
    if orphans:
        fail("F-PRD-01", "FR requirement with no `#### Scenario: AC-NN` under it: "
             + ", ".join(orphans))
    else:
        ok("F-PRD-01", "every FR requirement carries at least one AC scenario")

    # F-PRD-02: every scenario's THEN names an observable, measurable result.
    vague = []
    for s in scenarios:
        if not s["then"]:
            vague.append("%s has no THEN line — the result a test looks for" % (s["id"] or s["header"]))
        elif UNMEASURABLE.search(s["then"]):
            vague.append("%s: THEN %s names no observable result"
                         % (s["id"] or s["header"], _quote(s["then"])))
    if vague:
        fail("F-PRD-02", "; ".join(vague))
    elif scenarios:
        ok("F-PRD-02", "every scenario's THEN names a result (judge that it is measurable too)")

    # F-PRD-03: a number in every NFR's statement — the statement, never its label.
    unmetered = [r["id"] for r in nfrs if r["delta"] != "REMOVED"
                 and not re.search(r"\d", r["statement"])]
    if unmetered:
        fail("F-PRD-03", "NFR requirement with no quantitative value in its statement: "
             + ", ".join(unmetered))
    else:
        ok("F-PRD-03", "every NFR requirement states a quantitative value")

    # F-PRD-04: Out of Scope with explicit items (FEATURE).
    if tier == "FEATURE":
        if re.search(r"^[ \t]*[-*]\s+\S", sections.get("Out of Scope", ""), re.MULTILINE) \
                and not _unfilled(sections.get("Out of Scope")):
            ok("F-PRD-04", "proposal.md's Out of Scope has explicit items")
        else:
            fail("F-PRD-04", "proposal.md's Out of Scope is missing or has no explicit items")

    # F-PRD-06: a binding verb in every statement, and no ambiguous one anywhere.
    loose = []
    for r in live:
        if not r["statement"]:
            loose.append("%s has no statement under its heading" % (r["id"] or r["header"]))
        elif AMBIGUOUS.search(r["statement"]):
            loose.append("%s: %s" % (r["id"] or r["header"], _quote(r["statement"])))
        elif not BINDING.search(r["statement"]):
            loose.append("%s states no binding verb (SHALL, MUST, SHALL NOT, MUST NOT): %s"
                         % (r["id"] or r["header"], _quote(r["statement"])))
        for s in r["scenarios"]:
            if AMBIGUOUS.search(s["sentence"]):
                loose.append("%s: %s" % (s["id"] or s["header"], _quote(s["sentence"])))
    if loose:
        fail("F-PRD-06", "ambiguous or missing binding verb (should/could/may are never binding): "
             + "; ".join(loose))
    else:
        ok("F-PRD-06", "every requirement binds with SHALL or MUST, and nothing says should/could/may")

    # F-PRD-09: every scenario, read as one sentence, in one of the five EARS shapes.
    if tier == "DISCOVERY":
        ok("F-PRD-09", "not applied (DISCOVERY)")
    else:
        off = ["%s %s, closest: %s" % (s["id"] or s["header"], _quote(s["sentence"], 70),
                                       closest_ears(s["sentence"]))
               for s in scenarios if not EARS.search(s["sentence"])]
        if off:
            fail("F-PRD-09", "scenario matching no EARS pattern: " + "; ".join(off))
        else:
            ok("F-PRD-09", "every scenario, read as one sentence, matches an EARS pattern")

    # The warnings, on the same elements.
    heavy = [r["id"] for r in frs if len(r["scenarios"]) > 5]
    if heavy:
        warn("W-PRD-02", "more than 5 scenarios on: " + ", ".join(heavy))
    if not any(UNWANTED.search(s["sentence"]) for s in scenarios):
        warn("W-PRD-04", "no IF…THEN…SHALL scenario — nobody wrote the failure modes down")
    if tier == "FEATURE":
        _size_rule(root, ticket, len(scenarios), size["modules"], warn, size["kept"], bool(row))
    if not sections.get("Risks and Mitigations") or _unfilled(sections.get("Risks and Mitigations")):
        warn("W-PRD-05", "proposal.md's Risks and Mitigations missing or empty")

    rows.append("  👁  F-PRD-02 (is each THEN measurable, beyond the phrases this script knows),")
    rows.append("      F-PRD-07 (what a requirement depends on is under Dependencies),")
    rows.append("      W-PRD-01 (requirement with no rationale) and W-PRD-03 (passive voice) are")
    rows.append("      MANUAL: judge them and say so explicitly in your report.")
    rows.append("      A rule the script names and never prints is one nobody judges.")


def _change_target(path):
    """(root, change) when `path` names a change, or a PRD path that does not
    exist for a ticket that has one. None otherwise. ChangeError propagates."""
    hit = daw_change.change_of(path)
    if hit:
        try:
            folder = daw_change.change_folder(*hit)
        except daw_change.ChangeError:
            if os.path.lexists(path):
                raise              # it is there, and in more than one place
            folder = None
        if folder and os.path.isfile(os.path.join(hit[0], *folder.split("/"), "proposal.md")):
            return hit
    if os.path.exists(path):
        return None
    m = re.match(r"^prd-(.+)\.md$", os.path.basename(path))
    if not m:
        return None
    root = daw_receipt.repo_root(path)
    change = daw_change.find_change(root, m.group(1))
    return (root, change) if change else None


# ── What the ticket does to what is described (#211) ─────────────────────────

def _ticket_of_document(path):
    """(root, ticket) of a document DEFINE names for its ticket, else (root, None)."""
    m = re.match(r"^(?:prd|fix|rca)-(.+)\.md$", os.path.basename(path))
    ticket = m.group(1) if m and daw_state.ticket_id_ok(m.group(1)) else None
    return daw_receipt.repo_root(path), ticket


def _state_of(root, ticket, fail):
    """The ticket's state when DAW keeps the descriptions true for it, else
    None. A state nobody can read is a FAIL: it is never read as a ticket
    classified before, which owes nothing here."""
    try:
        state = daw_specs.ticket_state(root, ticket) if ticket else None
    except daw_specs.SpecsUnknown as why:
        fail("F-PRD-14", "what the ticket owes of what is described is unknown: %s" % why)
        return None
    return state if daw_specs.applies(state) else None


def _trial(root, ticket, state, fail, ok, warn, rows):
    """F-PRD-13 and W-PRD-07: the change, tried in DEFINE over the descriptions
    the branch rests on, in memory."""
    if state.get("phase") != "DEFINE":
        rows.append("  ·  F-PRD-13 not run: the ticket is out of DEFINE, and the receipts of the "
                    "step into CLOSEOUT say what is applied")
        return
    try:
        dropped = daw_specs.try_change(root, ticket)
    except daw_specs.SpecsUnknown as why:
        warn("F-PRD-13", "whether the change applies to openspec/specs/ is not known: %s. The "
                         "edge into CLOSEOUT refuses while it is not" % why)
        return
    except daw_specs.SpecsRefused as why:
        fail("F-PRD-13", "the change does not apply to openspec/specs/: %s" % why)
        return
    ok("F-PRD-13", "the change applies to the descriptions in openspec/specs/")
    if dropped:
        warn("W-PRD-07", "a MODIFIED requirement replaces the one described whole, and leaves out "
                         "a scenario it has: %s. Write it again if it still holds" % "; ".join(
                             "capability `%s`, requirement `%s`, scenario `%s`" % row
                             for row in dropped))


def _fix_rules(root, ticket, state, text, fail, ok, warn, rows):
    """F-PRD-14 on a FIX's RCA or a QUICK-FIX's brief, and the PRD's rules on
    the change a FIX has. Returns `(change, what the receipt seals)`."""
    try:
        reason, change = daw_specs.described(root, ticket, state["tier"], text)
    except daw_specs.SpecsRefused as why:
        fail("F-PRD-14", str(why))
        return None, text
    if change is None:
        ok("F-PRD-14", "the fix leaves what is described as it is: %s" % daw_specs.shown(reason))
        return None, text
    ok("F-PRD-14", "the fix alters what is described, and %s says how" % change)
    try:
        parsed = daw_change.parse_change(root, change)
        sealed = daw_receipt.fix_defined(root, text, change)
    except (OSError, UnicodeDecodeError, daw_change.ChangeError, daw_receipt.SealError) as exc:
        fail("F-PRD-08", "the change %s cannot be read: %s" % (change, exc))
        return None, text

    def of_the_change(add):
        return lambda rule, msg: add(rule, "the change: " + msg)
    # The rules the script leaves to the reader are printed once, with the RCA's.
    _judge_change(parsed, "FIX", of_the_change(fail), of_the_change(ok), of_the_change(warn), [],
                  root, ticket, _part_row(root, ticket, fail, warn))
    _trial(root, ticket, state, fail, ok, warn, rows)
    return change, sealed


def _loop_rule(text, fail, ok, label="PRD loops", ceiling=3):
    """F-PRD-LOOP, on whichever header carries the counters, held to
    `ceiling`: `limits.gate-attempts` of the config (#109)."""
    total_loops = _loop_count(text, label)
    since = _loops_since_human(text)
    loops = total_loops if since is None else since
    if since is not None and since > total_loops:
        # The running total counts every round; the second number counts a subset
        # of them. A "since" above the total means one of the two was not being
        # kept — and the one the ceiling reads is the one that would then let the
        # document loop forever, which is the failure this ceiling exists to stop.
        fail("F-PRD-LOOP", f"the header says {since} loop(s) since the last human decision but only "
             f"{total_loops} in total. The total counts every round and is never reset, so it "
             "cannot be the smaller of the two: one of the counters was not incremented.")
    if loops >= ceiling:
        fail("F-PRD-LOOP", f"this artifact has been through {loops} corrective loops "
                       f"(the ceiling is {ceiling}, `limits.gate-attempts`). Rounds of correcting a document "
                       "without converging is the signal that what is missing is a decision, not "
                       "another pass. Stop and put the open question to the user; getting past this "
                       "means editing it with them and resetting the counter with their answer "
                       "recorded. Under `autonomy: autopilot` this is one of the three stops that do "
                       "not have a mode.")
    else:
        ok("F-PRD-LOOP", f"{loops} loop(s) since a human decided, under the ceiling of "
                     f"{ceiling}; {total_loops} in total for this document")



def _main_change(args, root, change):
    """Validate the change DEFINE wrote; returns the exit code."""
    try:
        place = daw_change.change_folder(root, change)
        folder = os.path.join(root, *place.split("/"))
        proposal_path = os.path.join(folder, "proposal.md")
        parsed = daw_change.parse_change(root, change)
        # What the receipt seals, taken BEFORE the report is written: the
        # report is excluded from the seal, and everything else is the change
        # but the TEST lines PLAN writes in it later.
        sealed = daw_receipt.change_defined(root, change)
    except (OSError, UnicodeDecodeError, daw_change.ChangeError, daw_receipt.SealError) as exc:
        print(f"validate_prd: cannot read the change {change}: {exc}", file=sys.stderr)
        return 3
    owner = daw_change.ticket_of(change)
    rows, counts = [], {"fail": 0, "warn": 0}

    def fail(rule, msg):
        counts["fail"] += 1
        rows.append(f"  ❌ {rule}: {msg}")

    def ok(rule, msg):
        rows.append(f"  ✅ {rule}: {msg}")

    def warn(rule, msg):
        counts["warn"] += 1
        rows.append(f"  ⚠️ {rule}: {msg}")

    try:
        ticket = daw_specs.ticket_of(root, change)
    except daw_specs.SpecsUnknown as why:
        print(f"validate_prd: whose change {change} is cannot be told: {why}", file=sys.stderr)
        return 3
    state = _state_of(root, ticket, fail)
    if state and daw_specs.is_fix(state.get("tier")):
        # One receipt and one approval: the define gate reads the fix's document.
        doc = daw_specs.approved_document(ticket, state["tier"])
        print("validate_prd: %s is of ticket %s, a %s, and DEFINE approves its %s. Run "
              "`python3 .daw/scripts/validate_prd.py %s --tier %s`: %s"
              % (change, ticket, state["tier"], doc, doc, state["tier"],
                 "it judges the change too, and its receipt seals both"
                 if daw_receipt.rules_tier(state["tier"]) == "FIX"
                 else "a QUICK-FIX has no change"), file=sys.stderr)
        return 3
    _judge_change(parsed, daw_receipt.rules_tier(args.tier), fail, ok, warn, rows,
                  root, owner, _part_row(root, owner, fail, warn))
    if state:
        try:
            said = daw_change.unchanged_reason(parsed["proposal"]) is not None
        except daw_change.ChangeError:
            said = True
        if said:
            fail("F-PRD-14", "proposal.md has a `**Described behaviour:**` line, and its "
                             "requirements alter what is described: the line is of a FIX or a "
                             "QUICK-FIX that alters nothing. Take it out")
        else:
            ok("F-PRD-14", "the change says what it alters of what is described")
        _trial(root, ticket, state, fail, ok, warn, rows)
    # The counters live in the proposal's header now; `PRD loops` is still
    # read, so a header carried over from a PRD keeps counting.
    label = "Define loops" if re.search(r"^[ \t]*\|\s*Define loops\s*\|", parsed["proposal"],
                                         re.IGNORECASE | re.MULTILINE) else "PRD loops"
    _loop_rule(parsed["proposal"], fail, ok, label, daw_park.gate_limit(proposal_path))

    fails, warns = counts["fail"], counts["warn"]
    verdict = "PASSED" if fails == 0 else f"FAILED ({fails} FAIL{'S' if fails > 1 else ''})"
    report = [f"/daw-validate-prd {change} — {verdict} (OpenSpec change"
              + (f" of {owner})" if owner else ")"), "─" * 64]
    report += rows
    report.append("─" * 64)
    for line in report:
        print(line)
    passed = sum(1 for r in rows if r.strip().startswith("✅"))
    print(f"Total: {passed} passed, {fails} failed, {warns} warnings")
    print(f"Result: {verdict}")
    if not args.check:
        try:
            report_path = os.path.join(folder, "proposal.validation.md")
            with open(report_path, "w", encoding="utf-8") as fh:
                fh.write("```\n" + "\n".join(report) + "\n"
                         + f"Total: {passed} passed, {fails} failed, {warns} warnings\n"
                         + f"Result: {verdict}\n```\n")
            print(f"Report: {place}/proposal.validation.md")
        except OSError:
            pass
    # One attempt of the `gate` counter (#109), keyed by the change.
    daw_park.record_validation(proposal_path, rows, fails > 0, check=args.check, key=change)
    if fails == 0:
        # One receipt for the whole change, under the `prd-` prefix the define
        # gate reads, naming the change it seals.
        print(daw_receipt.receipt_line(
            proposal_path, "prd", sealed, args.tier, openspec=change, root=root))
        print("Seals: " + change)
    print("Show the user this table IN FULL — every rule ID, every ✅ / ⚠️ / ❌ — "
          "and the Report line above it.\n"
          "This applies to a re-validation of something unchanged too: they are "
          "approving what they can see, and\na summary is an approval of the "
          "summary. The receipt says the bytes are the same; it does not say "
          "anyone read this.")
    return 0 if fails == 0 else 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prd")
    ap.add_argument("--tier", default="FEATURE", choices=daw_receipt.TIERS)
    ap.add_argument("--check", action="store_true",
                    help="run the same rules and print the same table and the receipt it would "
                         "write, writing nothing (no receipt, no journal line, no report): "
                         "what `daw verify` runs")
    args = ap.parse_args()
    rules = daw_receipt.rules_tier(args.tier)       # the receipt keeps the real type
    daw_receipt.CHECK = args.check
    # The change DEFINE writes for a FEATURE: judged by the same rules, with
    # the same ids, on the elements that now carry them.
    try:
        target = _change_target(args.prd)
    except daw_change.ChangeError as why:
        print(f"validate_prd: {why}", file=sys.stderr)
        sys.exit(3)
    if target:
        sys.exit(_main_change(args, *target))
    try:
        text = open(args.prd, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"validate_prd: cannot read {args.prd}: {exc}", file=sys.stderr)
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

    # The RCA or the brief DEFINE approves for a new FIX or QUICK-FIX (#211),
    # by its name wherever it is: its receipt names no folder.
    root, ticket = _ticket_of_document(args.prd)
    state = _state_of(root, ticket, fail)
    fix = bool(state) and daw_specs.is_fix(state.get("tier")) and os.path.basename(
        args.prd) == os.path.basename(daw_specs.approved_document(ticket, state["tier"]))
    change, sealed = None, text

    # A split index is not a PRD and must not be judged as one: the protocol
    # REPLACES the parent with an index, and the AC list it used to hold is gone
    # the moment the split lands. So the one thing nobody could check afterwards
    # is whether the parts actually cover the whole — and nothing did. The index
    # now carries the mapping, and this is where it is counted.
    if SPLIT_INDEX.search(text) and not fix:
        # The header is a table here, like every other field of the index, so it
        # is read as one — `_after_label` reads `label:` prose and found nothing.
        m = re.search(r"^\|\s*Acceptance criteria to cover\s*\|\s*(\d+)",
                      text, re.MULTILINE | re.IGNORECASE)
        total = int(m.group(1)) if m else 0
        taken, dupes = {}, []
        for sub, row_acs in _split_rows(text):
            for ac in row_acs:
                if ac in taken:
                    dupes.append(f"{ac} is in {taken[ac]} and {sub}")
                taken[ac] = sub
        if not total:
            fail("F-PRD-10", "the index does not say how many acceptance criteria the parts have "
                             "to cover (`| Acceptance criteria to cover | N |`), so whether they "
                             "cover the whole cannot be answered — and the parent's own list is "
                             "gone the moment this index replaces it")
        else:
            want = {f"AC-{n:02d}" for n in range(1, total + 1)}
            lost = sorted(want - set(taken))
            # …and nothing above the declared number, which is the half that was
            # missing. The count is written by hand and was checked against
            # nothing — not even the rows under it. Measured: an index declared
            # 22 where the source document had 17, five having been added with
            # the user during DEFINE, and the receipt then vouched for "the 22
            # of the original". Either number can be the right one; the two
            # disagreeing is what nobody may pass, because whichever is wrong,
            # the reconciliation is a sentence somebody has to write.
            extra = sorted(set(taken) - want)
            problems = []
            if lost:
                problems.append("no sub-ticket takes " + ", ".join(lost))
            if extra:
                problems.append("the index declares %d criteria to cover and hands out %s — "
                                "raise the count or drop them, and say where they came from"
                                % (total, ", ".join(extra)))
            if dupes:
                problems.append("; ".join(dupes))
            if problems:
                fail("F-PRD-10", "the split does not partition the original: " + " · ".join(problems))
            else:
                ok("F-PRD-10", f"the {len(taken)} acceptance criteria the index puts up are "
                               f"taken by exactly one sub-ticket each "
                               f"({len(set(taken.values()))} sub-tickets)")
            # …and the parts speak the same numbers the index hands out. The AC
            # ids are GLOBAL across a split: measured on a live one, the index
            # said "b takes AC-09..AC-17" while prd-FEAT-001b.md restarted at
            # AC-01 — so every cross-reference between the two documents was a
            # translation exercise nobody performs, and "which AC-04?" had two
            # answers. The validator forced the global partition onto the index
            # and nothing held the sub-PRDs to it: a seam between two rules is
            # where this class of defect lives. Checked only where the sibling
            # file already exists — the index legitimately lands first.
            here = os.path.dirname(os.path.abspath(args.prd))
            renumbered = []
            for sub in sorted(set(taken.values())):
                try:
                    sib_text = open(os.path.join(here, "prd-%s.md" % sub),
                                    encoding="utf-8").read()
                except OSError:
                    continue
                have = set(re.findall(r"\bAC-\d+\b", sib_text))
                if not have:
                    continue
                missing = sorted(ac for ac, s in taken.items() if s == sub and ac not in have)
                if missing:
                    renumbered.append("%s is assigned %s and its file never names %s"
                                      % (sub, ", ".join(sorted(ac for ac, s in taken.items()
                                                               if s == sub)),
                                         ", ".join(missing)))
            if renumbered:
                fail("F-PRD-11", "a sub-PRD renumbers the criteria its index assigns it: "
                                 + " · ".join(renumbered)
                                 + ". AC ids are global across a split — a part carries the ids "
                                   "the index hands it (AC-09..AC-17 stays AC-09..AC-17), it "
                                   "does not restart at AC-01.")
            elif any(os.path.isfile(os.path.join(here, "prd-%s.md" % sub))
                     for sub in set(taken.values())):
                ok("F-PRD-11", "every sub-PRD on disk carries the AC ids its index assigns it")
        print(f"\n/daw-validate-prd {args.prd} — {'FAILED' if fails else 'PASSED'} (split index)")
        print("─" * 64)
        for row in rows:
            print(row)
        print("─" * 64)
        print(f"Result: {'FAILED' if fails else 'PASSED'}")
        sys.exit(2 if fails else 0)

    # A multirepo index is the other document that is not a PRD: the parent of
    # an initiative that spans repositories. One row per repo, and the rows are
    # everything — the family gate reads them to decide whether the initiative
    # may claim a repo's part is done, so a row the gate cannot parse is a part
    # the gate cannot hold, which is why the shape is a FAIL and not a style
    # note. Judged by these rules alone, like the split index above.
    if (re.search(r"^\|\s*Status\s*\|\s*Multirepo", text, re.MULTILINE | re.IGNORECASE)
            and not fix):
        rows_found = _family_parser()(text)
        problems = []
        # One row is a split (#107), as the ticket record's parts take it.
        if not rows_found:
            problems.append("a multirepo initiative names at least one repo; found no "
                            "well-formed row")
        listed = {r["repo"] for r in rows_found} | {r["repo"].rsplit("/", 1)[-1]
                                                    for r in rows_found}
        # The double close with the family map: when daw-family.md sits in this
        # repository (the index lives in the workspace, and the map is the
        # workspace's one job), every row must be a member the map knows, and
        # every member the map knows must appear in the index — impacted as a
        # row, or excluded in words. An index that schedules a repo the map
        # never heard of, or silently forgets a member, is the impact analysis
        # failing at DEFINE after passing at CLASSIFY.
        mapa_path = daw_receipt.find_family_map(args.prd)
        if mapa_path:
            mapa = _familia_members(mapa_path)
            if mapa:
                cortos = {r["repo"].rsplit("/", 1)[-1] for r in rows_found}
                fuera = sorted(c for c in cortos if c not in mapa)
                if fuera:
                    problems.append(
                        "row(s) %s are not in the family map — the split cannot schedule a "
                        "repo the map does not know" % ", ".join("`%s`" % f for f in fuera))
                perdidos = sorted(
                    m for m in mapa
                    if not re.search(r"\b%s\b" % re.escape(m), text))
                if perdidos:
                    problems.append(
                        "family-map member(s) %s appear nowhere in the index — impacted "
                        "as a row or excluded with a reason, every member of the map "
                        "gets a line" % ", ".join("`%s`" % m for m in perdidos))
        for r in rows_found:
            if not r["ticket"]:
                problems.append("row `%s` names no child ticket id" % r["repo"])
            for dep in r["deps"]:
                if dep not in listed:
                    problems.append(
                        "row `%s` depends on `%s`, which no row lists — a dependency on a "
                        "repo outside the table is one the order cannot schedule"
                        % (r["repo"], dep))
                if dep in (r["repo"], r["repo"].rsplit("/", 1)[-1]):
                    problems.append("row `%s` depends on itself" % r["repo"])
            if not r.get("status_ok", True):
                problems.append(
                    "row `%s` says %r, which is not the fixed vocabulary (`active`, "
                    "`pending`, `done`, `dropped: <why>`, `done (unverified: <why>)`) — a "
                    "status in other words asserts a state no gate reads: `merged` sounds "
                    "like done and is checked by nobody" % (r["repo"], r["status"]))
        malformed = [ln for ln in re.findall(r"^\|.*$", text, re.MULTILINE)
                     if re.match(r"^\|\s*[\w.-]+/[\w.-]+(?:/[\w.-]+)?\s*\|", ln)
                     and not any(r["raw"] == ln for r in rows_found)]
        if malformed:
            problems.append("unreadable repo row(s): " + " · ".join(m[:60] for m in malformed))
        if problems:
            fail("F-PRD-12", "the family table cannot be held to: " + " · ".join(problems))
        else:
            ok("F-PRD-12", "%d repos, every row carrying owner/repo, a child ticket and "
                           "resolvable dependencies" % len(rows_found))
        print(f"\n/daw-validate-prd {args.prd} — {'FAILED' if fails else 'PASSED'} (multirepo index)")
        print("─" * 64)
        for row in rows:
            print(row)
        print("─" * 64)
        print(f"Result: {'FAILED' if fails else 'PASSED'}")
        if not fails:
            # The receipt, like every artifact that earns a gate: the family
            # gate trusts rows only from an index a validator vouched for.
            print(daw_receipt.receipt_line(args.prd, "prd", text, args.tier))
        sys.exit(2 if fails else 0)

    if rules == "QUICK-FIX":
        low = text.lower()
        missing = [s for s in FIX_BRIEF_SECTIONS if s not in low]
        # …and each of them has to SAY something. The four labels were the whole
        # test, so the fix-brief exactly as `daw-create-prd` ships it — `**Bug**:
        # {one descriptive line}`, `**Change**: {file}:{line}` — passed and wrote
        # the receipt. Copy the template, run the validator, and the one gate
        # QUICK-FIX has before CODE was paid for a document that describes no
        # bug, names no file and promises no test. Measured, receipt and all.
        unwritten = [s for s in FIX_BRIEF_SECTIONS
                     if s not in missing and _unfilled(_after_label(text, s))]
        if missing:
            fail("QUICK-FIX", f"fix-brief incomplete, missing: {', '.join(missing)}")
        elif unwritten:
            fail("QUICK-FIX", "fix-brief still carrying the template's placeholder in: "
                              + ", ".join(unwritten))
        else:
            ok("QUICK-FIX", "the four fix-brief sections are present and filled in")
    else:
        frs = _items(text, "FR")
        nfrs = _items(text, "NFR")
        acs = _items(text, "AC")

        # F-PRD-08 first: structure gates everything else's meaning — and a
        # section is not present because its heading is.
        #
        # `_unfilled` was written for the QUICK-FIX brief and called from there
        # alone, so the big PRD — the document the `define` gate is FOR — passed
        # with every field still bracketed. Measured: the shipped template with
        # ONE line filled in (the NFR, which needs a number) came out
        # `PASSED — 8 passed, 0 failed` and wrote its receipt. Placeholders for
        # the problem, the goals, every FR, every AC, the scope, the
        # dependencies. The comment inside this file already described the bug
        # for the four-line brief; the twenty-line document had the same one and
        # nobody carried the fix across.
        missing = [pretty for pretty, names in SECTIONS
                   if not _section_body(text, names)]
        unwritten = [pretty for pretty, names in SECTIONS
                     if pretty not in missing and _unfilled(_section_body(text, names))]
        if rules != "FEATURE" and "Out of Scope" in missing:
            missing.remove("Out of Scope")
        if missing:
            fail("F-PRD-08", f"missing structural section(s): {', '.join(missing)}")
        elif unwritten:
            fail("F-PRD-08", "section(s) still carrying the template's placeholder and nothing "
                             "else: " + ", ".join(unwritten))
        else:
            ok("F-PRD-08", "all mandatory sections present and written in")

        # F-PRD-05: unique, gapless IDs — of which there must BE some. Zero
        # parsed used to read as "0 FR, 0 NFR, 0 AC — unique, gapless", a PASS,
        # and with it F-PRD-01/03/06/09 all passed over empty lists: a PRD whose
        # requirement lines miss the ID format cleared the whole battery having
        # had nothing measured. Emptiness the document contradicts is a FAIL.
        empty = [p for p, items in (("FR", frs), ("NFR", nfrs), ("AC", acs)) if not items]
        if empty:
            fail("F-PRD-05", "no %s parsed from the document. A PRD names its requirements as "
                             "`FR-01:` / `NFR-01:` / `AC-01 (FR-xx):` bullets; lines in any "
                             "other shape are invisible to every rule here, and a battery that "
                             "measured nothing must not pass" % ", ".join(empty))
        else:
            # A split child keeps the global AC ids its index hands it
            # (F-PRD-11), or its parent's record (#156), so AC-09..AC-17 has a
            # "gap" from AC-01 by design: its ACs are held to exactly that row
            # instead. FR and NFR are the child's own and still count from 1.
            parent = _split_parent(args.prd) or _part_row(root, ticket, fail, warn)
            dup_msgs = []
            for prefix, items in (("FR", frs), ("NFR", nfrs), ("AC", acs)):
                ids = [i for i, _ in items]
                dupes = sorted({i for i in ids if ids.count(i) > 1})
                if dupes:
                    dup_msgs.append(f"duplicated {', '.join(dupes)}")
                nums = sorted(int(i.split('-')[1]) for i in set(ids))
                if prefix == "AC" and parent:
                    dup_msgs += _off_its_row(nums, ticket, *parent)
                    continue
                gaps = [f"{prefix}-{n:02d}" for n in range(1, nums[-1] + 1)
                        if nums and n not in nums] if nums else []
                if gaps:
                    dup_msgs.append(f"missing {', '.join(gaps)}")
            if dup_msgs:
                fail("F-PRD-05", "; ".join(dup_msgs))
            elif parent and parent[1] is not None:
                ok("F-PRD-05", f"{len(frs)} FR, {len(nfrs)} NFR, {len(acs)} AC — unique, FR/NFR "
                               f"gapless, the ACs exactly those {parent[0]} assigns")
            elif not parent:
                ok("F-PRD-05", f"{len(frs)} FR, {len(nfrs)} NFR, {len(acs)} AC — unique, gapless")

        # F-PRD-01: every FR referenced by at least one AC.
        ac_text = " ".join(t for _, t in acs)
        orphans = [i for i, _ in frs if i not in ac_text]
        if orphans:
            fail("F-PRD-01", f"FR with no AC validating it: {', '.join(orphans)}")
        else:
            ok("F-PRD-01", "every FR is validated by at least one AC")

        # F-PRD-03: a number in every NFR — in the REQUIREMENT, not in its label.
        # `_items` returns the whole bullet, `NFR-01` included, so asking whether
        # the text contains a digit was asking whether the identifier does. It
        # always does. The rule was catalogued, implemented, printed a green row
        # on every run, and could not fail on any document: "the load should be
        # fast" passed as a measured requirement.
        unmetered = [i for i, t in nfrs if not re.search(r"\d", _after_id(i, t))]
        if unmetered:
            fail("F-PRD-03", f"NFR with no quantitative value: {', '.join(unmetered)}")
        else:
            ok("F-PRD-03", "every NFR carries a quantitative value")

        # F-PRD-04: Out of Scope non-empty (FEATURE).
        if rules == "FEATURE":
            oos = _section_body(text, ("out of scope", "fuera de alcance"))
            if re.search(r"^[ \t]*[-*]\s+\S", oos, re.MULTILINE):
                ok("F-PRD-04", "Out of Scope has explicit items")
            else:
                fail("F-PRD-04", "Out of Scope is missing or has no explicit items")

        # F-PRD-06: ambiguous verbs in requirement/criterion lines.
        loose = [i for i, t in frs + nfrs + acs if AMBIGUOUS.search(t)]
        if loose:
            fail("F-PRD-06", f"ambiguous verb (should/could/…): {', '.join(loose)}")
        else:
            ok("F-PRD-06", "no ambiguous verbs in requirements")

        # F-PRD-09: every AC in one of the five EARS shapes.
        non_ears = [i for i, t in acs if not EARS.search(t)]
        if rules == "DISCOVERY":
            ok("F-PRD-09", "not applied (DISCOVERY)")
        elif non_ears:
            fail("F-PRD-09", "AC matching no EARS pattern: " + "; ".join(
                "%s (closest: %s)" % (i, closest_ears(_after_id(i, t)))
                for i, t in acs if i in non_ears))
        else:
            ok("F-PRD-09", "every AC matches an EARS pattern")

        # W-PRD-02: more than 5 ACs on one FR.
        heavy = [i for i, _ in frs if len([1 for _, t in acs if i in t]) > 5]
        if heavy:
            warn("W-PRD-02", f"more than 5 ACs on: {', '.join(heavy)}")

        # W-PRD-04: zero unwanted-behaviour ACs.
        if not any(UNWANTED.search(t) for _, t in acs):
            warn("W-PRD-04", "no IF…THEN…SHALL criterion — nobody wrote the failure modes down")

        # W-PRD-06: over a limit of one ticket's size, on THIS document, so a part
        # of a split that is no smaller than the whole says so too.
        if rules == "FEATURE":
            _size_rule(root, ticket, len(acs), None, warn,
                       part=bool(_split_parent(args.prd) or daw_tickets.PART_ID.match(ticket or "")))

        # W-PRD-05: risks section empty.
        if not _section_body(text, ("risks", "riesgos")):
            warn("W-PRD-05", "Risks and Mitigations missing or empty")

        rows.append("  👁  F-PRD-02 (binary ACs), F-PRD-07 (undeclared cross-references),")
        rows.append("      W-PRD-01 (FR with no rationale) and W-PRD-03 (passive voice) are")
        rows.append("      MANUAL: judge them and say so explicitly in your report.")
        rows.append("      A rule the script names and never prints is one nobody judges.")

    if fix:
        change, sealed = _fix_rules(root, ticket, state, text, fail, ok, warn, rows)
    _loop_rule(text, fail, ok, ceiling=daw_park.gate_limit(args.prd))

    verdict = "PASSED" if fails == 0 else f"FAILED ({fails} FAIL{'S' if fails > 1 else ''})"
    report = [f"/daw-validate-prd {args.prd} — {verdict}", "─" * 64]
    report += rows
    report.append("─" * 64)
    for line in report:
        print(line)
    passed = sum(1 for r in rows if r.strip().startswith("✅"))
    print(f"Total: {passed} passed, {fails} failed, {warns} warnings")
    print(f"Result: {verdict}")

    # The report is an ARTIFACT, not narration. A live run validated for real,
    # then asked for approval without showing the user a single ✅ — the model
    # summarized the checklist away. Persisted next to the PRD, the result
    # exists whether or not the model deigns to paste it, and the approval can
    # point at a file instead of a claim.
    if not args.check:
        try:
            report_path = re.sub(r"\.md$", "", os.path.abspath(args.prd)) + ".validation.md"
            with open(report_path, "w", encoding="utf-8") as fh:
                fh.write("```\n" + "\n".join(report) + "\n"
                         + f"Total: {passed} passed, {fails} failed, {warns} warnings\n"
                         + f"Result: {verdict}\n```\n")
            print(f"Report: {_repo_relative(report_path)}")
        except OSError:
            pass

    # One attempt of the `gate` counter (#109): at `limits.gate-attempts`
    # failures the ticket is parked. Never under --check.
    daw_park.record_validation(args.prd, rows, fails > 0, check=args.check)

    if fails == 0:
        # The receipt is what makes "validated" a fact instead of a claim: it
        # is bound to THIS content, and the define gate demands it. Edit the
        # PRD after validating and the hash no longer matches — validate again.
        # One writer for all six receipts, so the rule cannot drift six ways —
        # and so that writing one is RECORDED in the journal the gate reads.
        print(daw_receipt.receipt_line(args.prd, "prd", sealed, args.tier, openspec=change))
        if change:
            print("Seals: %s, with %s" % (change, os.path.basename(args.prd)))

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
    sys.exit(ask.answered("validate_prd", main))
