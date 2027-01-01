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
ARCHIVE = "archive"
CHANGE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# An archived change's folder, as OpenSpec names it: its date and its name.
ARCHIVED_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-([a-z0-9][a-z0-9-]*)$")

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
_REQ_ID = re.compile(r"^((?:FR|NFR)-\d+)\b[ \t:.\u2013\u2014-]*(.*)$")
_AC_ID = re.compile(r"^(AC-\d+)\b[ \t:.\u2013\u2014-]*(.*)$")
_PURPOSE = re.compile(r"^##[ \t]+Purpose[ \t]*$", re.I)
_HEADING = re.compile(r"^#{1,3}[ \t]")
# OpenSpec's rename, two bullets: "- FROM: `### Requirement: <old>`" and
# "- TO: `### Requirement: <new>`". The backticks and the marks are optional.
_RENAME = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\**(FROM|TO)\**:\**[ \t]*(.*?)[ \t]*$", re.I)
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_BULLET = re.compile(r"^[ \t]*[-*][ \t]+(.*)$")
_KEYWORD = re.compile(r"^\**[ \t]*(WHEN|THEN|AND|IF|WHILE|WHERE)[ \t]*\**[ \t]*[:,]?[ \t]*(.*)$",
                      re.I)
# The test of a scenario (#210): `- **TEST** <file>::<name>`, written by PLAN.
# `_TEST_MARK` is a bullet that means to be one; `_TEST` is one.
_TEST_MARK = re.compile(r"^[ \t]*[-*][ \t]+\*\*TEST:?\*\*", re.I)
_TEST = re.compile(r"^- \*\*TEST\*\* (.{1,300}?)::(.{1,300})$")
# What a FIX or a QUICK-FIX says of `openspec/specs/` (#211), in its approved
# document. `_DESCRIBED` is a line that means to say it; `_UNCHANGED` says it.
DESCRIBED_LINE = "**Described behaviour:** unchanged — <why>"
_DESCRIBED = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\*\*Described behaviou?r\b", re.I)
_UNCHANGED = re.compile(r"^(?:[-*][ \t]+)?\*\*Described behaviour:\*\*[ \t]+unchanged[ \t]+—(.*)$")
_PLACEHOLDER = re.compile(r"\{[^{}]*\}|\[[^\[\]]*\]|<[^<>]*>")
# What a proposal's `## Impact` says of the size of the ticket (#156): the
# modules it touches, and why a person keeps it whole over a limit.
MODULES_LINE = "- Modules: <name>, <name>"
KEPT_LINE = "- Kept whole: %s"
_SCOPE = re.compile(r"^([ \t]*)(?:[-*][ \t]+)?\**(Modules|Kept whole)\**[ \t]*:\**(.*)$", re.I)


class ChangeError(ValueError):
    """The ticket's change cannot be told apart, and this says why."""


def _ticket_prefix(ticket):
    return (ticket or "").strip().lower() + "-"


def find_change(root, ticket):
    """`openspec/changes/<ticket-lower>-<name>` for this ticket, or None.

    Bound by the `<ticket-lower>-` prefix, so a folder some other process put
    under `openspec/changes/` is never taken for the ticket's. Two or more
    raise ChangeError: which of them is the what is a question for a person,
    never a guess.

    A change that was archived (`archive/<YYYY-MM-DD>-<name>`) is still the
    ticket's, and it is returned by its open path, the change's name for the
    rest of its life: the receipts, the spec's line and the attempt counters
    are keyed by it. `change_folder` says where its files are.
    """
    if not ticket:
        return None
    prefix = _ticket_prefix(ticket)
    base = os.path.join(root, *CHANGES)
    if not os.path.isdir(base):
        return None
    names = set()
    for path in glob.glob(os.path.join(glob.escape(base), glob.escape(prefix) + "*")):
        name = os.path.basename(path)
        if os.path.isdir(path) and CHANGE_NAME.match(name) and len(name) > len(prefix):
            names.add(name)
    for entry, name in _archived(root):
        if name.startswith(prefix) and len(name) > len(prefix):
            names.add(name)
    found = ["/".join(CHANGES + (name,)) for name in sorted(names)]
    if len(found) > 1:
        raise ChangeError("ticket %s has %d OpenSpec changes (%s); it has exactly one, so "
                          "remove or rename the others" % (ticket, len(found), ", ".join(found)))
    return found[0] if found else None


def _archived(root):
    """Every archived change as (its folder's name, the change's name), sorted."""
    base = os.path.join(root, *CHANGES, ARCHIVE)
    try:
        entries = sorted(os.listdir(base))
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as exc:
        raise ChangeError("%s cannot be read (%s), so whether a change was archived is unknown"
                          % ("/".join(CHANGES + (ARCHIVE,)), type(exc).__name__))
    out = []
    for entry in entries:
        m = ARCHIVED_NAME.match(entry)
        if m and os.path.isdir(os.path.join(base, entry)):
            out.append((entry, m.group(1)))
    return out


def change_folder(root, change):
    """Where the files of `change` are now, repo-relative: the open path
    `openspec/changes/<name>` itself, or `openspec/changes/archive/<date>-<name>`
    once it was archived. The one answer to "where is it": whoever opens a
    change's files goes through here, and whoever names the change keeps the
    open path.

    Raises ChangeError when it is in both places, archived twice, or in none:
    which copy is the ticket's what is never a guess.
    """
    name = change.rsplit("/", 1)[-1]
    if change != "/".join(CHANGES + (name,)) or not CHANGE_NAME.match(name) or name == ARCHIVE:
        raise ChangeError("`%s` is not `openspec/changes/<name>`" % change)
    places = ["/".join(CHANGES + (ARCHIVE, entry))
              for entry, archived in _archived(root) if archived == name]
    if os.path.lexists(os.path.join(root, *CHANGES, name)):
        places.insert(0, change)
    if not places:
        raise ChangeError("%s is not a folder in this repository, open or archived" % change)
    if len(places) > 1:
        raise ChangeError("%s is in %d places (%s); a change is open or archived once, so remove "
                          "the others" % (change, len(places), ", ".join(places)))
    return places[0]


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
    """(root, `openspec/changes/<name>`) when `path` is a change folder, open or
    archived, or a file directly inside one (its `proposal.md`), else None. An
    open path answers for a change that was archived since."""
    ab = os.path.abspath(path)
    for folder in (ab, os.path.dirname(ab)):
        parent, name = os.path.split(folder)
        if os.path.basename(parent) == ARCHIVE:
            m = ARCHIVED_NAME.match(name)
            if not m:
                continue
            parent, name = os.path.dirname(parent), m.group(1)
        if (os.path.basename(parent) == CHANGES[1]
                and os.path.basename(os.path.dirname(parent)) == CHANGES[0]
                and CHANGE_NAME.match(name) and name != ARCHIVE):
            return os.path.dirname(os.path.dirname(parent)), "/".join(CHANGES + (name,))
    return None


def ticket_of(change):
    """The ticket a change belongs to, from its `<ticket>-` prefix: upper-cased,
    but for the letter of a part (`FEAT-009a`)."""
    m = re.match(r"^([a-z]+-\d+)([a-z]?)-", change.rsplit("/", 1)[-1])
    return m.group(1).upper() + m.group(2) if m else None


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


def fenced(lines):
    """For each line, whether it is inside a code fence (its marks included).

    A `# comment` in an example is not a heading, and read as one it would cut
    the requirement it is in. A fence that is never closed fences nothing, so
    one missing mark cannot hide the rest of a file.
    """
    out = [False] * len(lines)
    open_ended = {}           # mark -> the shortest fence found never closed
    i = 0
    while i < len(lines):
        m = _FENCE.match(lines[i])
        if (m and not (m.group(1)[0] == "`" and "`" in m.group(2))
                and len(m.group(1)) < open_ended.get(m.group(1)[0], len(m.group(1)) + 1)):
            mark = m.group(1)
            for j in range(i + 1, len(lines)):
                end = _FENCE.match(lines[j])
                if (end and end.group(1)[0] == mark[0] and len(end.group(1)) >= len(mark)
                        and not end.group(2).strip()):
                    out[i:j + 1] = [True] * (j + 1 - i)
                    i = j
                    break
            else:
                # Nothing after closes this one, nor a longer one: not looked
                # for again, or a file of them would be read once for each.
                open_ended[mark[0]] = len(mark)
        i += 1
    return out


def bare(head):
    """A requirement's or a scenario's heading with its FR, NFR or AC number
    off: the numbers start again in every ticket, so they name nothing
    outside it."""
    m = _REQ_ID.match(head) or _AC_ID.match(head)
    return m.group(2).strip() if m else head


def headings(lines):
    """For each line, `(kind, name)`: `requirement` or `scenario` with the text
    after its colon, `heading` for any other of levels 1 to 3 with the line
    itself, or (None, None). What is inside a code fence is no heading."""
    for ln, inside in zip(lines, fenced(lines)):
        for kind, pattern in (("requirement", _REQ), ("scenario", _SCN)):
            m = None if inside else pattern.match(ln)
            if m:
                yield kind, m.group(1)
                break
        else:
            yield ("heading", ln) if not inside and _HEADING.match(ln) else (None, None)


def test_line(line):
    """A `**TEST**` bullet as `{"text", "file", "name"}`, or None for any other
    line. `file` and `name` are None when it is not exactly
    `- **TEST** <file>::<name>` with a repo-relative file: an absolute path,
    `..`, `.`, an empty segment, a backslash or a character that does not print
    is never handed on as a path."""
    if not _TEST_MARK.match(line):
        return None
    line = line.rstrip(" \t")
    m = _TEST.match(line) if line.isprintable() and "`" not in line else None
    file, name = m.groups() if m else ("", "")
    if (file != file.strip() or name != name.strip() or "\\" in file
            or re.match(r"[A-Za-z]:", file) or not all(name.split("::"))
            or any(part in ("", ".", "..") for part in file.split("/"))):
        file = name = None
    return {"text": "".join(c if c.isprintable() else "?" for c in line.strip()),
            "file": file, "name": name}


def test_lines(text):
    """Every `**TEST**` bullet of a spec.md that is inside a scenario of a
    requirement and outside a code fence, as (its line's index, the scenario's
    heading, `test_line`). The one answer to which lines those are: what the
    `define` seal leaves out, what F-SPEC-OS-03 judges and what the step into
    CLOSEOUT looks up are the same ones."""
    lines = text.split("\n")
    requirement, scenario = False, None
    for i, (ln, inside, (kind, head)) in enumerate(zip(lines, fenced(lines), headings(lines))):
        if kind in ("requirement", "heading"):
            requirement, scenario = kind == "requirement", None
        elif kind == "scenario":
            scenario = head if requirement else None
        elif scenario is not None and not inside:
            mark = test_line(ln)
            if mark:
                yield i, scenario, mark


def without_test_lines(text):
    """The spec.md with its well-formed TEST lines left out, every other byte
    as it is."""
    out = {i for i, _, mark in test_lines(text) if mark["file"]}
    return "\n".join(ln for i, ln in enumerate(text.split("\n")) if i not in out) if out else text


def unchanged_reason(text):
    """The reason of the document's one line `**Described behaviour:** unchanged
    — <why>`, outside a code fence, or None when it has no such line. The one
    reader of it: F-PRD-14, the step into CLOSEOUT and its receipt ask here.

    Raises ChangeError for two lines, for one that says anything else, and for
    a reason that is empty or still the template's placeholder."""
    lines = text.split("\n")
    said = [ln.strip() for ln, inside in zip(lines, fenced(lines))
            if not inside and _DESCRIBED.match(ln)]
    if not said:
        return None
    if len(said) > 1:
        raise ChangeError("it has %d `**Described behaviour:**` lines, and it says it once"
                          % len(said))
    m = _UNCHANGED.match(said[0])
    if not m:
        raise ChangeError("its line is not `%s`: %s" % (DESCRIBED_LINE, said[0][:200]))
    if not any(c.isalnum() for c in _PLACEHOLDER.sub("", m.group(1))):
        raise ChangeError("its line `%s` gives no reason: say why the behaviour described stays "
                          "as it is" % DESCRIBED_LINE)
    return m.group(1).strip()


def scope_of(proposal):
    """What the `## Impact` of a proposal says of the ticket's size:
    `{"modules": [name, …] or None, "kept": why or None, "at": {"modules": line,
    "kept": line}}`, a line counted from 0. The one reader of both lines: the
    validator, the gate on DEFINE to PLAN, the split's box and `daw split
    --keep` ask here. A line inside a code fence or in another section says
    nothing.

    Raises ChangeError for two lines of one name, a module named twice, a value
    that is empty or still the template's placeholder, and one that goes on over
    the next line: what is not read would be a module nobody counts."""
    lines = proposal.splitlines()
    found, inside = {}, False
    for n, (ln, code) in enumerate(zip(lines, fenced(lines))):
        if code:
            continue
        if re.match(r"[ \t]*#{1,3}[ \t]", ln):
            inside = ln.strip().lstrip("#").strip().lower().startswith("impact")
            continue
        m = _SCOPE.match(ln) if inside else None
        if not m:
            continue
        name = m.group(2).capitalize()
        if name in found:
            raise ChangeError("its Impact has two `%s:` lines, and it says it once" % name)
        after = lines[n + 1] if n + 1 < len(lines) else ""
        bullet = re.match(r"([ \t]*)(?:[-*+][ \t]|#{1,6}[ \t]|[`~]{3})", after)
        if after.strip() and not (bullet and len(bullet.group(1)) <= len(m.group(1))):
            raise ChangeError("its `%s:` line goes on over the next one, which is not read: write "
                              "it on one line" % name)
        value = m.group(3).strip()
        if not any(c.isalnum() for c in _PLACEHOLDER.sub("", value)):
            raise ChangeError("its `%s:` line says nothing, or is still the template's" % name)
        found[name] = (n, value)
    at = {key: found[name][0] for key, name in (("modules", "Modules"), ("kept", "Kept whole"))
          if name in found}
    modules, seen = None, set()
    if "modules" in at:
        modules = [" ".join(name.split()).strip("`* ").rstrip(".")
                   for name in found["Modules"][1].split(",")]
        for name in modules:
            if not any(c.isalnum() for c in _PLACEHOLDER.sub("", name)):
                raise ChangeError("its `Modules:` line has an empty name; it is `%s`" % MODULES_LINE)
            if name.casefold() in seen:
                raise ChangeError("its `Modules:` line names `%s` twice" % name)
            seen.add(name.casefold())
    return {"modules": modules, "kept": found["Kept whole"][1] if "kept" in at else None,
            "at": at}


def _rename_name(value):
    m = _REQ.match(value.strip("`").strip())
    return (m.group(1) if m else value.strip("`").strip())


def parse_change(root, change):
    """Everything the validators need from a change, as a dict.

    `proposal`: its text and `sections` (pretty name → body). `requirements`:
    one dict per `### Requirement:` of every `specs/**/spec.md`, with `id`
    (FR-NN / NFR-NN, or None when the header carries none), `name`, `kind`
    (FR / NFR / None), `delta` (ADDED / MODIFIED / REMOVED / RENAMED), `file`,
    `statement`, `capability` (the folder under `specs/` its file is in),
    `body` (its raw lines, the heading left out) and `scenarios`; each scenario
    has `id` (AC-NN or None), `name`, `parts` [(KEYWORD, text)], `sentence`,
    `then` and `tests`, its `**TEST**` bullets as `test_line` reads them; a
    well-formed one is no part of the sentence. `capabilities`: every capability
    with a file, sorted. `renames`: one dict per FROM/TO pair of a `RENAMED Requirements` section, `{capability,
    file, from, to}`, with None for the half that is missing (both, for a
    section with no pair). `purposes`: a file's own `## Purpose`, by capability.

    The files are read where `change_folder` says they are, and named so.

    Raises ChangeError when the change is in no one place, and OSError /
    UnicodeDecodeError when the proposal cannot be read, so a caller
    that cannot read the what never reads it as empty.
    """
    folder = os.path.join(root, *change_folder(root, change).split("/"))
    with open(os.path.join(folder, "proposal.md"), encoding="utf-8") as fh:
        proposal = fh.read()
    sections = {pretty: _section(proposal, names) for pretty, names in PROPOSAL_SECTIONS}
    requirements, renames, purposes, capabilities = [], [], {}, []
    files = sorted(glob.glob(os.path.join(glob.escape(folder), "specs", "**", "spec.md"),
                             recursive=True))
    for path in files:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        capability = os.path.relpath(os.path.dirname(path),
                                     os.path.join(folder, "specs")).replace(os.sep, "/")
        capability = "" if capability == "." else capability
        capabilities.append(capability)
        delta, req, scn = "ADDED", None, None
        pairs, purpose = None, None        # of the RENAMED section, of ## Purpose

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

        def close_section():
            nonlocal pairs, purpose
            close_req()
            if pairs is not None:
                renames.extend(dict(p, capability=capability, file=rel)
                               for p in (pairs or [{"from": None, "to": None}]))
            if purpose is not None and "\n".join(purpose).strip():
                purposes[capability] = "\n".join(purpose).strip()
            pairs = purpose = None

        lines = text.split("\n")
        tests = {i: mark for i, _, mark in test_lines(text)}
        for i, (ln, inside) in enumerate(zip(lines, fenced(lines))):
            m = None if inside else _DELTA.match(ln)
            if m:
                close_section()
                delta = m.group(1).upper()
                pairs = [] if delta == "RENAMED" else None
                continue
            if not inside and _PURPOSE.match(ln):
                close_section()
                purpose = []
                continue
            m = None if inside else _REQ.match(ln)
            if m:
                close_req()
                head = m.group(1)
                mid = _REQ_ID.match(head)
                rid = mid.group(1) if mid else None
                req = {"id": rid, "name": mid.group(2).strip() if mid else head,
                       "kind": rid.split("-")[0] if rid else None, "delta": delta,
                       "file": rel, "header": head, "_lines": [], "scenarios": [],
                       "capability": capability, "body": []}
                continue
            if not inside and _HEADING.match(ln):
                if re.match(r"^#{1,2}[ \t]", ln):
                    close_section()
                close_req()
                continue
            if req is not None:
                req["body"].append(ln)
            elif purpose is not None:
                purpose.append(ln)
            elif pairs is not None:
                m = None if inside else _RENAME.match(ln)
                if m:
                    side, name = m.group(1).lower(), _rename_name(m.group(2)) or None
                    if side == "to" and pairs and pairs[-1]["to"] is None:
                        pairs[-1]["to"] = name
                    else:
                        pairs.append({"from": None, "to": None, side: name})
                continue
            m = None if inside else _SCN.match(ln)
            if m:
                close_scn()
                if req is None:
                    continue
                head = m.group(1)
                mid = _AC_ID.match(head)
                scn = {"id": mid.group(1) if mid else None,
                       "name": mid.group(2).strip() if mid else head, "header": head,
                       "fr": req["id"], "_lines": [], "tests": []}
                continue
            if scn is not None:
                if i in tests:
                    scn["tests"].append(tests[i])
                    if tests[i]["file"]:
                        continue
                scn["_lines"].append(ln)
            elif req is not None:
                req["_lines"].append(ln)
        close_section()
    return {"change": change, "proposal": proposal, "sections": sections,
            "requirements": requirements, "renames": renames, "purposes": purposes,
            "capabilities": sorted(set(capabilities)),
            "files": [os.path.relpath(p, root).replace(os.sep, "/") for p in files]}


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
