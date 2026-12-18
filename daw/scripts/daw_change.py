#!/usr/bin/env python3
"""The what of a FEATURE, read from the OpenSpec change DEFINE wrote.

DEFINE writes the what of a FEATURE as an OpenSpec change,
`openspec/changes/<ticket-lowercase>-<short-name>/`: `proposal.md` (why, goals,
what changes, out of scope, dependencies, risks, impact) and
`specs/<capability>/spec.md`, whose requirements carry the FR/NFR ids and whose
scenarios carry the AC ids. Three validators read those ids — the PRD's, the
spec's coverage (F-SPEC-01/02/03…) and VERIFY's (F-VER-01) — and each of them
used to parse the PRD with its own copy of one regex. Three copies of one
reading is how they come to count different requirements, so the reading is
here, once, and `what_of` is the one accessor every caller goes through.

The parser is ours: no OpenSpec CLI runs, nothing leaves the machine. It reads
Markdown line by line with bounded patterns, like every other validator here.

No CLI: this module is imported, the way `daw_receipt` and `daw_config` are.
"""
import glob
import os
import re

CHANGES = ("openspec", "changes")
CHANGE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")

PROPOSAL_SECTIONS = [
    ("Why", ("why", "context and problem")),
    ("Goals", ("goals",)),
    ("What Changes", ("what changes",)),
    ("Out of Scope", ("out of scope",)),
    ("Dependencies", ("dependencies",)),
    ("Risks and Mitigations", ("risks",)),
    ("Impact", ("impact",)),
]

_DELTA = re.compile(r"^##[ \t]+(ADDED|MODIFIED|REMOVED|RENAMED)[ \t]+Requirements\b", re.I)
_REQ = re.compile(r"^###[ \t]+Requirement:[ \t]*(.*?)[ \t]*$")
_SCN = re.compile(r"^####[ \t]+Scenario:[ \t]*(.*?)[ \t]*$")
_REQ_ID = re.compile(r"^((?:FR|NFR)-\d+)\b[ \t:.-]*(.*)$")
_AC_ID = re.compile(r"^(AC-\d+)\b[ \t:.-]*(.*)$")
_BULLET = re.compile(r"^[ \t]*[-*][ \t]+(.*)$")
_KEYWORD = re.compile(r"^\**[ \t]*(WHEN|THEN|AND|IF|WHILE|WHERE)[ \t]*\**[ \t]*[:,]?[ \t]*(.*)$",
                      re.I)


class ChangeError(ValueError):
    """The ticket's change cannot be told apart, and this says why."""


def _ticket_prefix(ticket):
    return (ticket or "").strip().lower() + "-"


def find_change(root, ticket):
    """`openspec/changes/<ticket-lower>-<name>` for this ticket, or None.

    Bound by the `<ticket-lower>-` prefix, so a folder some other process put
    under `openspec/changes/` is never taken for the ticket's. Two or more
    raise ChangeError: which of them is the what is a question for a person,
    never a guess. `archive/` is OpenSpec's own and is never a candidate.
    """
    if not ticket:
        return None
    prefix = _ticket_prefix(ticket)
    base = os.path.join(root, *CHANGES)
    if not os.path.isdir(base):
        return None
    found = []
    for path in sorted(glob.glob(os.path.join(glob.escape(base), glob.escape(prefix) + "*"))):
        name = os.path.basename(path)
        if not os.path.isdir(path) or not CHANGE_NAME.match(name) or len(name) <= len(prefix):
            continue
        found.append("/".join(CHANGES + (name,)))
    if len(found) > 1:
        raise ChangeError("ticket %s has %d OpenSpec changes (%s); it has exactly one, so "
                          "remove or rename the others" % (ticket, len(found), ", ".join(found)))
    return found[0] if found else None


def define_change(root, ticket):
    """The change that IS the ticket's what, or None: `find_change`, unless a
    FIX's RCA (`docs/daw/prd/fix-<ticket>.md`) is on disk, or a PRD
    (`prd-<ticket>.md`) is and the ticket is a legacy one.

    The define gate's own rule. A ticket classified with `what: openspec`
    (`daw_receipt.ticket_what`, the one reader) has the change as its only
    what, and a PRD beside it is read by nothing; its RCA still wins for a
    FIX, which the gate seals instead of a change. A ticket with no `what` was
    classified before: there a PRD on disk wins, and the gate seals the PRD,
    not the change. Every reader of the what (`what_of`, the spec's and the
    verdict's coverage) decides through this, so a document no gate sealed
    cannot take over coverage. A state nobody can read raises: unknown is
    never the legacy path.
    """
    if not ticket:
        return None
    import daw_receipt  # same directory; imported here so this module stays light
    what = daw_receipt.ticket_what(root)
    if what == daw_receipt.WHAT_UNKNOWN:
        import daw_state  # same directory; names the file the resolver read
        raise ChangeError("the state of ticket %s (%s) cannot be read, so which method it was "
                          "classified under is unknown; repair the state"
                          % (ticket, daw_state.display(daw_state.state_path(root))))
    # A FIX's RCA wins whatever `what` says: it is the ticket's what, and the
    # define gate seals it, not a change folder beside it.
    stems = ("fix",) if what == daw_receipt.WHAT_OPENSPEC else ("prd", "fix")
    for stem in stems:
        if os.path.isfile(os.path.join(root, "docs", "daw", "prd",
                                       "%s-%s.md" % (stem, ticket))):
            return None
    return find_change(root, ticket)


def change_of(path):
    """(root, `openspec/changes/<name>`) when `path` is a change folder or a
    file directly inside one (its `proposal.md`), else None."""
    ab = os.path.abspath(path)
    folder = ab if os.path.isdir(ab) else os.path.dirname(ab)
    parent = os.path.dirname(folder)
    if (os.path.basename(parent) == CHANGES[1]
            and os.path.basename(os.path.dirname(parent)) == CHANGES[0]
            and CHANGE_NAME.match(os.path.basename(folder))):
        return os.path.dirname(os.path.dirname(parent)), "/".join(
            CHANGES + (os.path.basename(folder),))
    return None


def ticket_of(change):
    """The ticket a change belongs to, upper-cased, from its `<ticket>-` prefix."""
    m = re.match(r"^([a-z]+-\d+[a-z]?)-", change.rsplit("/", 1)[-1])
    return m.group(1).upper() if m else None


def _section(text, names):
    body, inside = [], False
    for ln in text.splitlines():
        if re.match(r"[ \t]*#{1,3}[ \t]", ln):
            title = re.sub(r"[ \t]*#{1,3}[ \t]*", "", ln).strip().lower()
            inside = any(title.startswith(n) for n in names)
            continue
        if inside:
            body.append(ln)
    return "\n".join(body).strip()


def _clean(line):
    return " ".join(line.replace("**", "").split())


def _scenario_parts(lines):
    """A scenario's bullets as [(KEYWORD, rest)], and its sentence."""
    parts = []
    for ln in lines:
        m = _BULLET.match(ln)
        if not m:
            if parts and ln.strip():
                kw, rest = parts[-1]
                parts[-1] = (kw, (rest + " " + ln.strip()).strip())
            continue
        k = _KEYWORD.match(m.group(1).strip())
        if k:
            parts.append((k.group(1).upper(), _clean(k.group(2))))
        else:
            parts.append(("", _clean(m.group(1))))
    sentence = " ".join(("%s %s" % (kw, rest)).strip() for kw, rest in parts)
    return parts, sentence


def parse_change(root, change):
    """Everything the validators need from a change, as a dict.

    `proposal`: its text and `sections` (pretty name → body). `requirements`:
    one dict per `### Requirement:` of every `specs/**/spec.md`, with `id`
    (FR-NN / NFR-NN, or None when the header carries none), `name`, `kind`
    (FR / NFR / None), `delta` (ADDED / MODIFIED / REMOVED / RENAMED), `file`,
    `statement` and `scenarios`; each scenario has `id` (AC-NN or None),
    `name`, `parts` [(KEYWORD, text)], `sentence` and `then`.

    Raises OSError / UnicodeDecodeError when the proposal cannot be read, so
    a caller that cannot read the what never reads it as empty.
    """
    folder = os.path.join(root, *change.split("/"))
    with open(os.path.join(folder, "proposal.md"), encoding="utf-8") as fh:
        proposal = fh.read()
    sections = {pretty: _section(proposal, names) for pretty, names in PROPOSAL_SECTIONS}
    requirements = []
    files = sorted(glob.glob(os.path.join(glob.escape(folder), "specs", "**", "spec.md"),
                             recursive=True))
    for path in files:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        delta, req, scn = "ADDED", None, None

        def close_scn():
            nonlocal scn
            if scn is not None and req is not None:
                parts, sentence = _scenario_parts(scn.pop("_lines"))
                scn.update(parts=parts, sentence=sentence,
                           then=" ".join(t for k, t in parts if k == "THEN"))
                req["scenarios"].append(scn)
            scn = None

        def close_req():
            nonlocal req
            close_scn()
            if req is not None:
                req["statement"] = " ".join(
                    _clean(ln) for ln in req.pop("_lines") if ln.strip()).strip()
                requirements.append(req)
            req = None

        for ln in text.splitlines():
            m = _DELTA.match(ln)
            if m:
                close_req()
                delta = m.group(1).upper()
                continue
            m = _REQ.match(ln)
            if m:
                close_req()
                head = m.group(1)
                mid = _REQ_ID.match(head)
                rid = mid.group(1) if mid else None
                req = {"id": rid, "name": mid.group(2).strip() if mid else head,
                       "kind": rid.split("-")[0] if rid else None, "delta": delta,
                       "file": rel, "header": head, "_lines": [], "scenarios": []}
                continue
            m = _SCN.match(ln)
            if m:
                close_scn()
                if req is None:
                    continue
                head = m.group(1)
                mid = _AC_ID.match(head)
                scn = {"id": mid.group(1) if mid else None,
                       "name": mid.group(2).strip() if mid else head, "header": head,
                       "fr": req["id"], "_lines": []}
                continue
            if re.match(r"^#{1,3}[ \t]", ln):
                close_req()
                continue
            if scn is not None:
                scn["_lines"].append(ln)
            elif req is not None:
                req["_lines"].append(ln)
        close_req()
    return {"change": change, "proposal": proposal, "sections": sections,
            "requirements": requirements, "files": [os.path.relpath(p, root).replace(os.sep, "/")
                                                    for p in files]}


def what_from_change(parsed):
    """`{"FR": [...], "NFR": [...], "AC": [...]}` from a parsed change, each
    item `{"id", "text"}` (an AC also carries `fr`, the requirement it sits
    under). Ids are listed once, in the order they appear."""
    out = {"FR": [], "NFR": [], "AC": []}
    seen = set()
    for req in parsed["requirements"]:
        if req["id"] and req["id"] not in seen:
            seen.add(req["id"])
            out[req["kind"]].append({"id": req["id"],
                                     "text": ("%s %s" % (req["name"], req["statement"])).strip()})
        for scn in req["scenarios"]:
            if scn["id"] and scn["id"] not in seen:
                seen.add(scn["id"])
                out["AC"].append({"id": scn["id"], "text": scn["sentence"], "fr": req["id"]})
    return out


def what_from_prd(text):
    """The same shape from a PRD: the ids that OPEN a bullet, the one rule
    every validator used for the PRD, now written once."""
    out = {"FR": [], "NFR": [], "AC": []}
    seen = set()
    for ln in text.splitlines():
        m = re.match(r"\s*[-*]\s+\**((FR|NFR|AC)-\d+)\**\s*[:.(]", ln)
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            out[m.group(2)].append({"id": m.group(1), "text": ln.strip()})
    return out


def what_of(root, ticket, prd_path=None):
    """THE accessor: a ticket's FRs, NFRs and ACs, with their text.

    `prd_path`, when given and readable, wins: it is what `--prd` names, and
    whoever passed it chose it. Otherwise `docs/daw/prd/prd-<ticket>.md`
    when it is on disk (the define gate's rule, `define_change`), else the
    ticket's change, else nothing — tickets classified before
    DEFINE wrote changes keep their PRD; a `what: openspec` ticket with no
    change reads nothing, never a PRD. Returns `(what, source)` with source
    the repo-relative path read, or `(None, None)` when there is nothing to
    read. ChangeError is raised for two changes for one ticket, and for a
    change whose files cannot be read: unknown is never empty.
    """
    if prd_path:
        try:
            with open(prd_path, encoding="utf-8") as fh:
                return what_from_prd(fh.read()), prd_path
        except (OSError, UnicodeDecodeError):
            return None, None
    change = define_change(root, ticket)
    if change:
        try:
            return what_from_change(parse_change(root, change)), change
        except (OSError, UnicodeDecodeError) as exc:
            raise ChangeError("%s cannot be read (%s: %s), so its requirements are unknown, "
                              "never empty" % (change, type(exc).__name__, exc))
    import daw_receipt  # same directory, as in `define_change`
    if daw_receipt.ticket_what(root) == daw_receipt.WHAT_OPENSPEC:
        # Its change is its only what: a PRD beside it was sealed by no gate.
        return None, None
    prd = os.path.join(root, "docs", "daw", "prd", "prd-%s.md" % ticket)
    try:
        with open(prd, encoding="utf-8") as fh:
            return what_from_prd(fh.read()), prd
    except (OSError, UnicodeDecodeError):
        return None, None
