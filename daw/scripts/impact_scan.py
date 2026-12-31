#!/usr/bin/env python3
"""The impact scanner's result, checked before PLAN ends (#152).

`daw-impact-scanner` gets the Spec file, never the conversation, tries to
refute each fact and assumption it declares, adds the claims the Spec relies on
and does not declare, and judges each `writers` search. It writes its result to
`.daw-work/impact-scan-<ticket>.md`, in a fixed form:

    Spec: docs/daw/specs/spec-T-1.md sha256:<digest of the sealed Spec>
    FACT-01: holds — app/main.py:4 still reads `def main(argv=None):`
    ASSUME-01: refuted — app/cli.py:12 calls main() with no argument
    Undeclared:
    - IMP-01: the CLI is the only caller of main — not declared as a writers fact
    Writers:
    - FACT-02: right
    - FACT-03: too narrow — search `save(` under src/ as well (IMP-02)

This checks that file against the Spec:

    python3 impact_scan.py --validate .daw-work/impact-scan-T-1.md --spec docs/daw/specs/spec-T-1.md

- the digest is the one of the Spec as it is sealed now (`daw_receipt.sealed_text`);
- every FACT and ASSUME the Spec declares has its line, `holds` or `refuted`;
- no line is `refuted`; every undeclared claim (`IMP-NN`) has a reply in the
  Spec, a line `IMP-NN → …`; every `writers` fact is judged, and one judged
  anything but `right` names an `IMP-NN` the Spec replies to.

A reply edits the Spec, which changes its digest, so the scan runs again. On a
pass it writes the receipt `impact-scan-validated-<digest>` of the scan's own
content, as `family_impact.py --validate` does for the family's verdict, and
the PLAN → CODE gate (`impact_scan_receipt_missing`) asks for it.

What nothing mechanical can tell is who wrote the file: a model can write it
without running the scanner. What stops an invented scan is that it must
answer every declared ID against the current digest; the file and its receipt
are evidence a person reviews on the pull request.

Exit: 0 passed (receipt written), 1 failed, 2 cannot read its input.
"""
import argparse
import hashlib
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)

import check_facts  # noqa: E402 — the one parser of the facts section (#150)
import daw_receipt  # noqa: E402 — the one receipt writer

PREFIX = "impact-scan"
HEADER = re.compile(r"^Spec:[ \t]+(\S+)[ \t]+sha256:([0-9a-f]{64})[ \t]*$")
VERDICT = re.compile(r"^[ \t]*(?:[-*][ \t]+)?((?:FACT|ASSUME)-\d{2,}):[ \t]*(holds|refuted)\b(.*)$")
LIST_HEAD = re.compile(r"^[ \t]*(Undeclared|Writers):[ \t]*(.*?)[ \t]*$")
ITEM = re.compile(r"^[ \t]*[-*][ \t]+(.*?)[ \t]*$")
IMP = re.compile(r"\bIMP-\d{2,}\b")
WRITERS_ITEM = re.compile(r"^((?:FACT)-\d{2,}):[ \t]*(\S.*)$")
NONE_ITEM = re.compile(r"^(?:none|ninguno|ninguna|n/?a)\b", re.IGNORECASE)
REPLY = re.compile(r"^[ \t]*(?:[-*][ \t]+)?`?(IMP-\d{2,})`?[ \t]*(?:→|->)[ \t]*\S", re.MULTILINE)


def scan_name(ticket):
    return "impact-scan-%s.md" % ticket


SPEC_DIR = "docs/daw/specs"


def own_specs(ticket):
    """The two paths a ticket's Spec has: `spec-` for FEATURE, `fix-` for FIX."""
    return tuple("%s/%s-%s.md" % (SPEC_DIR, stem, ticket) for stem in ("spec", "fix"))


def ticket_of(scan_path):
    """The ticket a scan file is named for (`impact-scan-<ticket>.md`), or None."""
    m = re.match(r"^%s-(.+)\.md$" % re.escape(PREFIX), os.path.basename(scan_path))
    return m.group(1) if m else None


def not_own_spec(rel, ticket):
    """Why a scan whose header names `rel` is not of `ticket`'s Spec, or None.

    A digest only says the scan is of the file it names: a scan of some other
    file, validated against that file, would carry a genuine receipt and say
    nothing about the facts of this ticket's Spec."""
    if rel in own_specs(ticket):
        return None
    return ("the scan is of %s, and the Spec of %s is %s: scan the ticket's own Spec"
            % (rel, ticket, " or ".join(own_specs(ticket))))


def receipt_name(content):
    return "%s-validated-%s" % (PREFIX, daw_receipt.digest_of(content))


def inside(path, root):
    """The path resolved (links followed) when it stays inside `root`, else None."""
    full = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    top = os.path.realpath(root)
    return full if full == top or full.startswith(top + os.sep) else None


def spec_digest(spec_path, text, root):
    """sha256 of the Spec as its receipt seals it, in full."""
    sealed = daw_receipt.sealed_text(spec_path, text, root)
    return hashlib.sha256(sealed.encode("utf-8")).hexdigest()


def parse(content):
    """`{header, verdicts, undeclared, writers}` of a scan file."""
    out = {"header": None, "verdicts": {}, "undeclared": [], "writers": []}
    current = None
    for line in content.splitlines():
        if out["header"] is None and line.strip():
            m = HEADER.match(line.strip())
            out["header"] = (m.group(1), m.group(2)) if m else False
            continue
        head = LIST_HEAD.match(line)
        if head:
            current = head.group(1).lower()
            if head.group(2) and not NONE_ITEM.match(head.group(2)):
                out[current].append(head.group(2))
            continue
        item = ITEM.match(line)
        if current and item:
            if not NONE_ITEM.match(item.group(1)):
                out[current].append(item.group(1))
            continue
        v = VERDICT.match(line)
        if v:
            current = None
            out["verdicts"].setdefault(v.group(1), v.group(2))
    return out


def header_problem(root, content, ticket=None):
    """Why the scan is not of the Spec as it is now (of `ticket`'s own Spec
    when a ticket is given), or None."""
    data = parse(content)
    if not data["header"]:
        return "the scan has no first line `Spec: <path> sha256:<digest>`"
    rel, digest = data["header"]
    if ticket:
        why = not_own_spec(rel, ticket)
        if why:
            return why
    path = inside(rel, root)
    if path is None:
        return "the scan names a Spec outside the repository: %s" % rel
    try:
        text = open(path, encoding="utf-8").read()
        now = spec_digest(path, text, root)
    except (OSError, UnicodeDecodeError, daw_receipt.SealError) as exc:
        return "the Spec the scan names, %s, cannot be read (%s)" % (rel, type(exc).__name__)
    if now != digest:
        return ("the scan is of another version of %s (sha256 %s…, and it is %s… now): the "
                "Spec changed after the scan, so the scan runs again" % (rel, digest[:12], now[:12]))
    return None


def problems(root, scan_path, spec_path):
    """Every reason the scan does not pass, in the order the checks run."""
    content = open(scan_path, encoding="utf-8").read()
    text = open(spec_path, encoding="utf-8").read()
    data = parse(content)
    out = []
    rel = os.path.relpath(os.path.realpath(spec_path), os.path.realpath(root)).replace(os.sep, "/")
    if not data["header"]:
        out.append("the scan has no first line `Spec: <path> sha256:<digest>`")
    else:
        if data["header"][0] != rel:
            out.append("the scan names %s, and the Spec is %s" % (data["header"][0], rel))
        else:
            why = header_problem(root, content, ticket_of(scan_path))
            if why:
                out.append(why)
    body, why = check_facts.find_section(text.split("\n"), check_facts.DEFAULT_SECTION)
    report = check_facts.Report()
    facts, assumptions = check_facts.parse(body or [], report)
    declared = [f["id"] for f in facts] + [a["id"] for a in assumptions]
    missing = [i for i in declared if i not in data["verdicts"]]
    if missing:
        out.append("no line for a declared ID: %s (each one gets `ID: holds|refuted — "
                   "<evidence>`)" % ", ".join(missing))
    refuted = [i for i, v in sorted(data["verdicts"].items()) if v == "refuted"]
    if refuted:
        out.append("the scanner refuted %s: correct the Spec (the fact, or the design that "
                   "rests on it), validate it again, and run the scan again" % ", ".join(refuted))
    replied = set(REPLY.findall(text))
    for item in data["undeclared"]:
        ids = IMP.findall(item)
        if not ids:
            out.append("an undeclared claim carries no `IMP-NN`: %s" % item[:80])
        elif not set(ids) & replied:
            out.append("the undeclared claim %s has no reply in the Spec (`%s → …`)"
                       % (ids[0], ids[0]))
    writers = [f["id"] for f in facts if f["kind"] == "writers"]
    judged = {}
    for item in data["writers"]:
        m = WRITERS_ITEM.match(item)
        if not m:
            out.append("a Writers line is not `FACT-NN: right|too narrow — …`: %s" % item[:80])
            continue
        judged[m.group(1)] = m.group(2)
        if re.match(r"^right\b", m.group(2), re.IGNORECASE):
            continue
        ids = IMP.findall(m.group(2))
        if not ids:
            out.append("%s's search is judged wrong with no `IMP-NN` to answer" % m.group(1))
        elif not set(ids) & replied:
            out.append("%s's search is judged wrong and %s has no reply in the Spec (`%s → …`)"
                       % (m.group(1), ids[0], ids[0]))
    unjudged = [w for w in writers if w not in judged]
    if unjudged:
        out.append("no judgement of the `writers` search of %s (`FACT-NN: right`, or `too "
                   "narrow — <the search that should replace it> (IMP-NN)`)" % ", ".join(unjudged))
    return out, content


def validate(root, scan_path, spec_path):
    scan = inside(scan_path, root)
    spec = inside(spec_path, root)
    if scan is None or spec is None:
        print("impact_scan: --validate and --spec are paths inside the repository",
              file=sys.stderr)
        return 2
    try:
        found, content = problems(root, scan, spec)
    except (OSError, UnicodeDecodeError) as exc:
        print("impact_scan: cannot read the scan or the Spec (%s)" % type(exc).__name__,
              file=sys.stderr)
        return 2
    if found:
        print("impact_scan --validate: FAILED")
        for p in found:
            print("  ❌ " + p)
        return 1
    name = daw_receipt.write(scan, PREFIX, content, root=root)
    print("impact_scan --validate: PASSED — every declared fact and assumption answered, "
          "every undeclared claim and writers search replied to.")
    print("Receipt: %s" % name)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check the impact scanner's result against the Spec.")
    ap.add_argument("--validate", required=True, metavar="SCAN_MD",
                    help="the scan file, .daw-work/impact-scan-<ticket>.md")
    ap.add_argument("--spec", required=True, help="the Spec the scan answers")
    ap.add_argument("--root", default=None, help="the repository (default: from the Spec)")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root or daw_receipt.repo_root(args.spec))
    return validate(root, args.validate, args.spec)


if __name__ == "__main__":
    sys.exit(ask.answered("impact_scan", main))
