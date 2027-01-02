#!/usr/bin/env python3
"""The ticket registry (#106): where a ticket is born, and the one reader of it.

A ticket's ID is allocated here and nowhere else. Its **ticket record**,
`daw/tickets/<ID>.md`, lives on the branch `daw/tickets` of the registry's
remote, which is never merged into anything. (The store's pages are "fichas";
this file is a "record", so the two words never name the same thing.)

The registry's remote is the repository's own `origin` for a standalone
repository or a monorepo. In a family it is the workspace's origin, read from
the sibling clone of the workspace `daw_workspace` names, because
`tickets.id-source` is an organization key and the workspace is where the
organization lives. For the same reason, under `tickets.id-source: issue` a
family's issues are opened and read in the workspace's repository: issue
numbers are per repository, and two members' issue #5 would both be `FEAT-5`.

`new` (what `daw new` runs) never checks out the registry branch and never
forces a push:

1. `git ls-remote --exit-code` the branch: exit 2 is "missing" (it is created,
   as `/daw-init` creates it), any other failure is "unreachable", and the
   command fails with git's reason; nothing is allocated locally, ever.
2. Fetch it into a remote-tracking ref, build the record's commit with git's
   plumbing in a temporary index (`read-tree`, `hash-object`, `update-index`,
   `write-tree`, `commit-tree -p <tip>`), as the person's own git identity,
   signed when `commit.gpgsign` says so.
3. `git push --porcelain <remote> <sha>:refs/heads/daw/tickets`. A push the
   remote refuses because its tip moved (non-fast-forward, "fetch first", a
   ref it could not lock) is fetched, rebuilt and retried, up to five attempts
   in all: under `counter` with the next number, under `issue` with the same
   issue's ID. Any other refusal fails at once with git's reason.

The record is Markdown, written only by `render` and read only by `parse`,
and both check it: the header against `daw/ticket-record.schema.json` (through
`daw_config.validate`), the table of parts in code. A violation raises
`Invalid` naming the file and the line.

Standard library only, like every script the hooks run.
"""
import contextlib
import json
import os
import re
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git, #236)

BRANCH = "daw/tickets"
REF = "refs/heads/" + BRANCH
FOLDER = "daw/tickets"           # the records' folder on the registry branch
README = FOLDER + "/README.md"
# A ticket's notes from `/daw-explore` (#160): `daw/tickets/notes/<ID>.md`,
# written in the record's own commit, never parsed as a record. The listing of
# records is not recursive and reads only blobs, so this subtree is skipped.
NOTES = FOLDER + "/notes"
# A split ticket's PRD, copied in the split's own commit (#156): skipped by the
# listing of records as the notes are.
PRD = FOLDER + "/prd"
MAX_NOTES = 64 * 1024
SCHEMA = os.path.join(os.path.dirname(_HERE), "ticket-record.schema.json")
WORKSPACE_REMOTE = "daw-workspace"
ATTEMPTS = 5
TIMEOUT = 60

# The ID's prefix for each tier and each type (#259). FREE takes no ID. Two that
# share a prefix share its counter, so no ID is given twice.
PREFIX = {"FEATURE": "FEAT", "FIX": "FIX", "QUICK-FIX": "FIX", "DISCOVERY": "DISC",
          "FEAT": "FEAT", "BUG": "FIX", "DOC": "DOC", "TASK": "TASK"}
# DISCOVERY keeps its prefix, so its records still read and its IDs are never
# given out again; no new ticket is born in it (#160).
# The three tiers of before the types (#261) keep theirs for the same reason: a
# ticket opened with one goes on, and a new one names the type that replaces it.
RETIRED = {"DISCOVERY": "DISCOVERY is no longer a tier for a new ticket: to think about "
                        "something rather than change it, run `/daw-explore`; it ends with "
                        "the tickets the user approves, created as FEAT, BUG, DOC or TASK",
           "FEATURE": "FEATURE no longer opens a ticket: use `--type FEAT`",
           "FIX": "FIX no longer opens a ticket: use `--type BUG`, whose ID is still FIX-",
           "QUICK-FIX": "QUICK-FIX no longer opens a ticket: use `--type BUG`, whose ID is still "
                        "FIX-, or `--type TASK` or `--type DOC` when nothing is broken. What a "
                        "small change owes follows from the files it names (`daw steps`)"}
# The type a ticket takes from its issue's (#261), by the forge's own name for
# it in lower case. Any other name is one DAW does not know: never a guess.
FORGE_TYPES = {"bug": "BUG", "feature": "FEAT", "user story": "FEAT",
               "product backlog item": "FEAT", "requirement": "FEAT",
               "docs": "DOC", "documentation": "DOC", "task": "TASK"}
TYPES = "FEAT, BUG, DOC or TASK"
ID_SOURCES = ("issue", "counter")
STATUSES = ("pending", "active", "done")
OPEN = ("pending", "active")
TABLE_HEAD = "| Repo | Depends on | Status |"
# The fourth column (#109): `parked: <reason>` while that part's ticket is
# parked, else empty. Written only when a part is parked; a record of three
# columns reads as not parked.
TABLE_HEAD_PARKED = "| Repo | Depends on | Status | Parked |"
_PARKED = re.compile(r"^parked: ([a-z][a-z-]{0,39})$")
# A record by part (#156): its rows are parts, each a ticket of its own, so one
# repository may have many. What the parts share, and why, follow its table.
PART_COLUMNS = ("Part", "Repo", "Ticket", "Criteria", "Depends on", "Status")
CONTRACT_COLUMNS = ("Contract", "Shape", "Owner", "Test", "Used by")
REASON_COLUMNS = ("About", "Reason", "By")
# What came of each criterion once the parts were together (#157), written by
# `daw whole` alone: its one result is `met`, or `not met: ` and why.
WHOLE_COLUMNS = ("Criterion", "Test", "Result", "Repo", "Commit", "Merges")
MET, NOT_MET = "met", "not met: "
WHY_NOT = ("missing", "skipped", "failed", "timed out", "nothing ran")
NO_TEST = "-"
# The row, and the key of a plan, of the one test that walks what every part ships (#157).
FLOW = "flow"
# How many parts `daw whole` may open for what is not met, in a ticket's life. Their
# letters stay in the header, which is the count.
OPENED_MAX = 2
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_MERGE = re.compile(r"^([a-z])#([1-9][0-9]{0,9})$")
_LETTER = re.compile(r"^[a-z]$")
_CRITERION = re.compile(r"^AC-([0-9]{1,6})$")
_HOW = re.compile(r"^(approved|autopilot|headless): \S")

_ID = re.compile(r"^(FEAT|FIX|DISC|DOC|TASK)-([0-9]+)$")
PART_ID = re.compile(r"^((?:FEAT|FIX|DISC|DOC|TASK)-[0-9]+)([a-z])$")
_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# A slug segment: what forge.py accepts of an owner or repository name, so a
# part the record takes is one `merged_pr_for` can ask about.
_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SEP = re.compile(r"^\|\s*:?-{3,}:?\s*\|\s*:?-{3,}:?\s*\|\s*:?-{3,}:?\s*\|$")
_SEP4 = re.compile(r"^\|(\s*:?-{3,}:?\s*\|){4}$")
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_URL = re.compile(r"^https?://\S+$")
_FIELDS = (("Tier", "tier"), ("Created by", "created-by"), ("Created", "created"),
           ("Issue", "issue"), ("Autonomy", "autonomy"), ("Blocked by", "blocked-by"),
           ("Criteria", "criteria"), ("Split", "split"), ("Flow", "flow"),
           ("Opened by the check", "opened"), ("Stopped", "stopped"), ("Closed", "closed"))
# What `daw new --autonomy` records (#112): the person's choice, which CLASSIFY
# then takes instead of asking again.
AUTONOMIES = ("step-by-step", "autopilot")
# What a push refused because the tip moved under it says: a retry rebuilds on
# the new tip. Anything else is a refusal a retry cannot change.
_MOVED = ("fetch first", "non-fast-forward", "stale info", "failed to update ref",
          "cannot lock ref", "failed to lock")

README_TEXT = """# The ticket registry

This branch, `daw/tickets`, holds one record per ticket, `daw/tickets/<ID>.md`,
written by `daw new` (docs/TICKET-RECORDS.md). An ID exists once its record is
pushed here, and never before.

It is never merged into any other branch, never checked out to be edited by
hand, and never force-pushed: protect it on the forge (no force push, no
deletion, no pull request required), as `/daw-init` prints.
"""


class Invalid(ValueError):
    """A record that breaks its schema, named by file and line."""


class Failed(Exception):
    """`daw new` could not allocate or write a ticket: the reason, for a person."""


class NoClone(Failed):
    """A family member with no clone of its workspace beside it: the registry
    has no remote this checkout can name (a CI checkout, as a rule)."""


# ── The record ───────────────────────────────────────────────────────────────

def load_schema():
    with open(SCHEMA, encoding="utf-8") as fh:
        return json.load(fh)


def _check_header(header, where):
    import daw_config
    errors = daw_config.validate(header, load_schema())
    if errors:
        raise Invalid("%s: %s" % (where, "; ".join(errors)))


def title_problem(title):
    """Why `title` cannot be a record's title, or None."""
    if not isinstance(title, str) or not title.strip():
        return "the title is empty"
    if "\n" in title or "\r" in title or "|" in title:
        return "the title has a newline or a `|`, which would break the record's header or table"
    if title.strip().startswith("-"):
        return "the title starts with `-`, which a forge CLI would read as a flag"
    if len(title) > 200:
        return "the title is over 200 characters"
    return None


def notes_problem(notes):
    """Why `notes` cannot travel with a ticket, or None."""
    if not isinstance(notes, str) or not notes.strip():
        return "the notes are empty"
    if "\x00" in notes:
        return "the notes are not text"
    if len(notes.encode("utf-8")) > MAX_NOTES:
        return "the notes are over %d bytes" % MAX_NOTES
    return None


def read_text(path, what, limit=MAX_NOTES):
    """The UTF-8 text of `path`, a regular file (not a symlink) of at most
    `limit` bytes; `Failed` with the reason otherwise. Here and not in
    `daw_explore`, which reads its files through it, so `daw new --notes`
    needs no import of the module that imports this one."""
    if not path:
        raise Failed("%s: no file named" % what)
    if os.path.islink(path):
        raise Failed("%s: %s is a symlink; name the file itself" % (what, path))
    if not os.path.isfile(path):
        raise Failed("%s: %s is not a regular file" % (what, path))
    if os.path.getsize(path) > limit:
        raise Failed("%s: %s is over %d bytes" % (what, path, limit))
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8")
    except UnicodeDecodeError:
        raise Failed("%s: %s is not UTF-8 text" % (what, path))
    except OSError as exc:
        raise Failed("%s: %s cannot be read (%s)" % (what, path, exc))


def notes_path(ticket):
    """The notes' path on the registry branch: built only from an ID that
    passed `_ID`, never from a person's text."""
    if not _ID.match(ticket or ""):
        raise Invalid("`%s` is not a ticket ID" % (ticket,))
    return "%s/%s.md" % (NOTES, ticket)


def prd_path(ticket):
    """The path of a split ticket's PRD on the registry branch: built only from
    an ID that passed `_ID`."""
    if not _ID.match(ticket or ""):
        raise Invalid("`%s` is not a ticket ID" % (ticket,))
    return "%s/%s.md" % (PRD, ticket)


def load_notes(root, ticket, ref=None):
    """The notes of `ticket` at the registry's tracking ref (or `ref`), as
    text, or None when it has none. Data for DEFINE, never a record. Raises
    `Failed` when git cannot say."""
    ref = ref or tracking_ref(root)
    if not ref or not _ID.match(ticket or ""):
        return None
    with _or_failed("the notes of %s could not be read" % ticket):
        text = ask.file_at(root, ref, notes_path(ticket), timeout=TIMEOUT)
    return None if text is None else text.strip() + "\n"


def load_prd(root, ticket, ref):
    """The PRD's copy of the split ticket `ticket` at `ref`, as text, or None
    when it has none. Raises `Failed` when git cannot say."""
    with _or_failed("the PRD's copy of %s could not be read" % ticket):
        return ask.file_at(root, ref, prd_path(ticket), timeout=TIMEOUT)


def _check_id(ticket, tier, where):
    m = _ID.match(ticket or "")
    if not m or int(m.group(2)) == 0:
        raise Invalid("%s: `%s` is not a ticket ID (FEAT-, FIX-, DOC-, TASK- or DISC- and a number)"
                      % (where, ticket))
    if tier in PREFIX and PREFIX[tier] != m.group(1):
        raise Invalid("%s: `%s` is a %s ID, and the tier is %s (its prefix is %s)"
                      % (where, ticket, m.group(1), tier, PREFIX[tier]))


def slug_problem(name):
    """Why `name` is not a forge slug (`owner/repo` on GitHub,
    `org/project/repo` on Azure DevOps), or None. Each segment is
    `[A-Za-z0-9._-]+` starting with a letter or a digit (never `-`, a flag to
    a CLI, nor `.` or `_`, which forge.py refuses), and never holding `..`."""
    segs = name.split("/") if isinstance(name, str) else []
    if len(segs) not in (2, 3) or len(name) > 200:
        return "`%s` is not a repository slug (owner/repo or org/project/repo)" % (name,)
    for seg in segs:
        if not _SEGMENT.match(seg) or ".." in seg:
            return ("`%s` is not a repository slug: its segment `%s` is not `[A-Za-z0-9._-]+` "
                    "starting with a letter or a digit, with no `..`" % (name, seg))
    return None


def is_slug(name):
    return slug_problem(name) is None


def is_split(rec):
    """Has this record been split: are its parts slugs? True for both forms,
    the rows by repository of #107 and the rows by part of #156."""
    return bool(rec and rec.get("parts")) and all(is_slug(p["repo"]) for p in rec["parts"])


def by_part(rec):
    """Are this record's rows parts with a letter (#156), and not one row per
    repository?"""
    return bool(rec) and any("part" in p for p in rec.get("parts") or [])


def open_parts(rec):
    """The parts of a record by part whose work is not over, `pending` or
    `active`. None of them in every other record."""
    return [p for p in rec["parts"] if p["status"] in OPEN] if by_part(rec) else []


def is_dropped(part):
    return part["status"].startswith("dropped: ")


def key_of(part):
    """What names a row in its table: its letter, or its repository."""
    return part["part"] if "part" in part else part["repo"]


def cell_problem(text):
    """Why `text` cannot be a cell of a table or a line of the header, or None:
    with a `|`, a newline or a control character it could write a row, a
    heading or a field of its own."""
    if not isinstance(text, str) or not text.strip():
        return "is empty"
    if "|" in text or not text.isprintable():
        return "has a `|`, a newline or a control character"
    return None


def _check_letter(part, before, ticket, at):
    """One row of a record by part: its letter, its ticket and its repository."""
    letter = part.get("part")
    if not isinstance(letter, str) or not _LETTER.match(letter):
        raise Invalid("%s: `%s` is not a part: a part is one lowercase letter" % (at, letter))
    if letter in before:
        raise Invalid("%s: the part `%s` has two rows" % (at, letter))
    if part.get("ticket") != "%s%s" % (ticket, letter):
        raise Invalid("%s: the ticket of the part `%s` is %s%s, not `%s`"
                      % (at, letter, ticket, letter, part.get("ticket")))
    why = slug_problem(part["repo"])
    if why:
        raise Invalid("%s: %s" % (at, why))


def _check_parts(parts, rows_at, where, ticket=None):
    """The table of parts, checked in code: the one checker every reader and
    writer of it goes through. A name with a `/` is a slug, checked segment
    by segment; a one-segment name is the birth row of `daw new`. Rows with a
    letter are the parts of `ticket`, told apart by it, and always slugs."""
    lettered = by_part({"parts": parts})
    names = [p.get("part") if lettered else p["repo"] for p in parts]
    if not parts:
        raise Invalid("%s: the table of parts has no row" % where)
    for n, (part, line) in enumerate(zip(parts, rows_at)):
        at = "%s:%d" % (where, line)
        if lettered:
            _check_letter(part, names[:n], ticket, at)
            _check_row(part, names, at)
            continue
        if "/" in part["repo"]:
            # A split's rows are slugs: the forge is asked about each by name.
            why = slug_problem(part["repo"])
            if why:
                raise Invalid("%s: %s; a split's rows are slugs, each the repository the "
                              "forge is asked about" % (at, why))
        elif not _REPO.match(part["repo"]) or ".." in part["repo"]:
            raise Invalid("%s: `%s` is not a repository name" % (at, part["repo"]))
        if part["repo"] in names[:n]:
            raise Invalid("%s: the repository `%s` has two rows" % (at, part["repo"]))
        _check_row(part, names, at)
    cycle = _cycle(parts)
    if cycle:
        line = max(rows_at[names.index(name)] for name in cycle)
        raise Invalid("%s:%d: the dependencies are a cycle, `%s`: no part could start"
                      % (where, line, " -> ".join(cycle)))


def _check_split(rec, where, rows_at=None, contracts_at=None, reasons_at=None, whole_at=None):
    """What a record by part promises about its PRD, checked on every read and
    every write: each criterion is in one part, or dropped with its reason, and
    they add up to the header's count; each contract is owned by a part that is
    not dropped and used by parts. `split.criteria` is never asked here: it may
    change after the split. `*_at` are the lines of each table's rows."""
    if rec.get("closed") is not None and not _STAMP.match(rec["closed"]):
        raise Invalid("%s: `Closed` is not a UTC ISO stamp (YYYY-MM-DDTHH:MM:SSZ)" % where)
    if rec.get("stopped") is not None and cell_problem(rec["stopped"]):
        raise Invalid("%s: `Stopped` %s" % (where, cell_problem(rec["stopped"])))
    if not by_part(rec):
        for key, label in (("criteria", "Criteria"), ("split", "Split"), ("closed", "Closed"),
                           ("opened", "Opened by the check"), ("stopped", "Stopped"),
                           ("contracts", "## Contracts"), ("reasons", "## Reasons"),
                           ("flow", "Flow"),
                           ("whole", "## Whole")):
            if rec.get(key):
                raise Invalid("%s: only a record by part has `%s`" % (where, label))
        return
    for key, label in (("criteria", "Criteria"), ("split", "Split")):
        if not rec.get(key):
            raise Invalid("%s: a record by part has no `%s`" % (where, label))
    if not _HOW.match(rec["split"]) or cell_problem(rec["split"]):
        raise Invalid("%s: `Split` is `approved`, `autopilot` or `headless`, a colon and why the "
                      "ticket was split, in one line with no `|`" % where)

    def rows(key, lines):
        found = rec.get(key) or []
        return [(row, "%s:%d" % (where, line))
                for row, line in zip(found, lines or range(1, len(found) + 1))]

    taken, letters = {}, {p["part"]: p for p in rec["parts"]}
    _check_opened(rec.get("opened") or [], letters, where)
    # Another part, opened by the check, took what a done one did not meet.
    emptied = ("done",) if rec.get("opened") else ()
    for part, at in rows("parts", rows_at):
        if not (part["criteria"] or is_dropped(part) or part["status"] in emptied):
            raise Invalid("%s: the part `%s` takes no criterion" % (at, part["part"]))
        for name in part["criteria"]:
            m = _CRITERION.match(name)
            if not m:
                raise Invalid("%s: `%s` is not a criterion (AC-<n>)" % (at, name))
            if int(m.group(1)) in taken:
                raise Invalid("%s: `%s` is in the part `%s` and in the part `%s`: each criterion "
                              "is in one" % (at, name, taken[int(m.group(1))], part["part"]))
            taken[int(m.group(1))] = part["part"]
    offered = []
    for contract, at in rows("contracts", contracts_at):
        for key in ("name", "shape", "owner", "test"):
            why = cell_problem(contract[key])
            if why:
                raise Invalid("%s: the `%s` of a contract %s" % (at, key, why))
        name, owner = contract["name"], contract["owner"]
        if name in offered:
            raise Invalid("%s: the contract `%s` is written twice" % (at, name))
        offered.append(name)
        if owner not in letters:
            raise Invalid("%s: the contract `%s` is owned by `%s`, which is not a part"
                          % (at, name, owner))
        if letters[owner]["status"].startswith("dropped: "):
            raise Invalid("%s: the contract `%s` is owned by `%s`, which was dropped: another "
                          "part has to offer it" % (at, name, owner))
        if not all(contract["test"].partition("::")[::2]):
            raise Invalid("%s: the test of the contract `%s`, `%s` is not `path::name`"
                          % (at, name, contract["test"]))
        for user in contract["used"]:
            if user not in letters:
                raise Invalid("%s: the contract `%s` is used by `%s`, which is not a part"
                              % (at, name, user))
    dropped = set()
    for reason, at in rows("reasons", reasons_at):
        for key in ("about", "reason", "by"):
            why = cell_problem(reason[key])
            if why:
                raise Invalid("%s: the `%s` of a reason %s" % (at, key, why))
        about = reason["about"]
        m = _CRITERION.match(about)
        if m and int(m.group(1)) in taken:
            raise Invalid("%s: `%s` is dropped here, and the part `%s` takes it"
                          % (at, about, taken[int(m.group(1))]))
        if m:
            dropped.add(int(m.group(1)))
        elif about not in letters and about not in offered:
            raise Invalid("%s: a reason is about a part, a dropped criterion or a contract, and "
                          "`%s` is none of them" % (at, about))
    if len(taken) + len(dropped) != rec["criteria"]:
        raise Invalid("%s: the header says %d criteria, and the parts take %d and %d were dropped"
                      % (where, rec["criteria"], len(taken), len(dropped)))
    _check_flow(rec.get("flow"), letters, where)
    _check_whole(rows("whole", whole_at), letters, rec.get("flow"))


def _check_flow(flow, letters, where):
    """The line `Flow`, where there is one: a part that takes a criterion carries the
    test of the whole flow, or no work on the record would be held to it."""
    if flow is None:
        return
    part, test = flow["part"], flow["test"]
    if part not in letters:
        raise Invalid("%s: `Flow` is `<part>: <path::name>`, and `%s` is not a part" % (where, part))
    if is_dropped(letters[part]) or not letters[part]["criteria"]:
        raise Invalid("%s: `Flow` is carried by the part `%s`, which %s: another part has to carry it"
                      % (where, part, "was dropped" if is_dropped(letters[part])
                         else "takes no criterion"))
    why = cell_problem(test)
    if why:
        raise Invalid("%s: the test of `Flow` %s" % (where, why))
    if not all(test.partition("::")[::2]):
        raise Invalid("%s: the test of `Flow`, `%s`, is not `path::name`" % (where, test))


def _check_opened(opened, letters, where):
    """The letters of `Opened by the check`: parts of the record, and no more of them
    than `daw whole` may open."""
    for n, letter in enumerate(opened):
        if letter not in letters:
            raise Invalid("%s: `Opened by the check` is a comma list of parts, and `%s` is not a "
                          "part" % (where, letter))
        if letter in opened[:n]:
            raise Invalid("%s: `Opened by the check` names `%s` twice" % (where, letter))
    if len(opened) > OPENED_MAX:
        raise Invalid("%s: `Opened by the check` names %d parts, and the check opens at most %d"
                      % (where, len(opened), OPENED_MAX))


def _check_whole(rows, letters, flow):
    """The rows of `## Whole`, each with its place. One of a criterion no part has
    any more is taken: a drop leaves it behind, until the next `daw whole`. One of the
    whole flow is there only beside `flow`, the line that says its test."""
    seen = set()
    for row, at in rows:
        for key in ("criterion", "test", "result", "repo", "commit"):
            why = cell_problem(row[key])
            if why:
                raise Invalid("%s: the `%s` of a row of `## Whole` %s" % (at, key, why))
        m = _CRITERION.match(row["criterion"])
        if row["criterion"] == FLOW:
            if not flow:
                raise Invalid("%s: `## Whole` has a result of `flow`, and the record has no `Flow`"
                              % at)
        elif not m:
            raise Invalid("%s: `%s` is not a criterion (AC-<n>)" % (at, row["criterion"]))
        what = int(m.group(1)) if m else FLOW
        if what in seen:
            raise Invalid("%s: `%s` has two rows in `## Whole`" % (at, row["criterion"]))
        seen.add(what)
        if row["test"] != NO_TEST and not all(row["test"].partition("::")[::2]):
            raise Invalid("%s: the test of `%s`, `%s`, is neither `path::name` nor `%s`"
                          % (at, row["criterion"], row["test"], NO_TEST))
        if row["result"] not in (MET,) + tuple(NOT_MET + why for why in WHY_NOT):
            raise Invalid("%s: the result `%s` is neither `%s` nor `%s<%s>`"
                          % (at, row["result"], MET, NOT_MET, "|".join(WHY_NOT)))
        why = slug_problem(row["repo"])
        if why:
            raise Invalid("%s: %s" % (at, why))
        if not _COMMIT.match(row["commit"]):
            raise Invalid("%s: `%s` is not a commit, 40 hex characters" % (at, row["commit"]))
        if not any(row["merges"].values()):
            raise Invalid("%s: `Merges` of `%s` names no merge" % (at, row["criterion"]))
        for letter in row["merges"]:
            if letter not in letters:
                raise Invalid("%s: `Merges` names a merge of `%s`, which is not a part"
                              % (at, letter))


def _check_row(part, names, at):
    """What a row of either form holds: its status, and what it depends on."""
    status = part["status"]
    if status not in STATUSES and not (status.startswith("dropped: ")
                                       and status[len("dropped: "):].strip()):
        raise Invalid("%s: the status `%s` is not pending, active, done or "
                      "`dropped: <why>`" % (at, status))
    for dep in part["depends"]:
        if dep not in names or dep == key_of(part):
            raise Invalid("%s: `%s` depends on `%s`, which is not another row of the table"
                          % (at, key_of(part), dep))


def cycle_in(waits_on, starts):
    """A cycle reached from `starts`, as the names along it with the first
    repeated at the end, or None. `waits_on(name)` is what `name` waits on,
    asked once of each name: the parts of one ticket here, the tickets of a
    registry in `daw_blockers`."""
    done = set()
    for start in starts:
        path = [] if start in done else [start]
        left = [iter(waits_on(name)) for name in path]
        while path:
            dep = next(left[-1], None)
            if dep is None:
                done.add(path.pop())
                left.pop()
            elif dep in path:
                return path[path.index(dep):] + [dep]
            elif dep not in done:
                path.append(dep)
                left.append(iter(waits_on(dep)))
    return None


def _cycle(parts):
    """A dependency cycle among `parts` (`cycle_in`), or None. Every
    dependency names a row by now."""
    deps = {key_of(p): p["depends"] for p in parts}
    return cycle_in(lambda name: deps.get(name, []), [key_of(p) for p in parts])


def blocked_ids(text, where):
    """The tickets a `Blocked by` field names, in its order (#154). Only its
    form is judged here: IDs, none twice. Whether each has a record, and
    whether the links are a cycle, is `daw_blockers`' to say over the whole
    registry, so a record that names a wrong ticket still loads and
    `daw unblock` can repair it."""
    ids = [part.strip() for part in text.split(",")]
    for n, ticket in enumerate(ids):
        m = _ID.match(ticket)
        if not m or int(m.group(2)) == 0:
            raise Invalid("%s: `Blocked by` is a comma list of ticket IDs, and `%s` is not one"
                          % (where, ticket))
        if ticket in ids[:n]:
            raise Invalid("%s: `Blocked by` names %s twice" % (where, ticket))
    return ids


def _row(cells):
    return "| %s |" % " | ".join(cells)


def _table_lines(columns, rows):
    return [_row(columns), "|%s|" % "|".join("-" * (len(c) + 2) for c in columns)] + [
        _row(cells) for cells in rows]


def parts_table(parts):
    """The table of a record by part, as its lines."""
    parked = any(p.get("parked") for p in parts)
    return _table_lines(PART_COLUMNS + (("Parked",) if parked else ()), [
        [p["part"], p["repo"], p["ticket"], ", ".join(p["criteria"]) or "-",
         ", ".join(p["depends"]) or "-", p["status"]]
        + ([("parked: " + p["parked"]) if p.get("parked") else ""] if parked else [])
        for p in parts])


def contracts_table(contracts):
    """What the parts share, as the lines of its table."""
    return _table_lines(CONTRACT_COLUMNS, [
        [c["name"], c["shape"], c["owner"], c["test"], ", ".join(c["used"]) or "-"]
        for c in contracts])


def reasons_table(reasons):
    return _table_lines(REASON_COLUMNS, [[r["about"], r["reason"], r["by"]] for r in reasons])


def whole_table(rows):
    """What came of each criterion, as the lines of its table."""
    return _table_lines(WHOLE_COLUMNS, [
        [r["criterion"], r["test"], r["result"], r["repo"], r["commit"],
         ", ".join("%s#%d" % (letter, number) for letter, numbers in r["merges"].items()
                   for number in numbers)] for r in rows])


def _merges(cell, at):
    """`{a part's letter: [a merged pull request's number, ...]}` of a cell."""
    out = {}
    for name in _listed(cell, at, "Merges"):
        m = _MERGE.match(name)
        if not m:
            raise Invalid("%s: `Merges` is a comma list of `<part>#<number>`, and `%s` is not one"
                          % (at, name))
        out.setdefault(m.group(1), []).append(int(m.group(2)))
    return out


def _by_part_lines(rec):
    """The body of a record by part: its table, and the three that may follow."""
    lines = [""] + parts_table(rec["parts"])
    if rec.get("contracts"):
        lines += ["", "## Contracts", ""] + contracts_table(rec["contracts"])
    if rec.get("reasons"):
        lines += ["", "## Reasons", ""] + reasons_table(rec["reasons"])
    if rec.get("whole"):
        lines += ["", "## Whole", ""] + whole_table(rec["whole"])
    return lines


def render(rec, where="the record"):
    """The record's text. Checked first: nothing writes a record that `parse`
    would refuse."""
    header = {"id": rec.get("id"), "title": rec.get("title"), "tier": rec.get("tier"),
              "created-by": rec.get("created-by"), "created": rec.get("created")}
    if rec.get("issue") is not None:
        header["issue"] = rec["issue"]
    if rec.get("autonomy") is not None:
        header["autonomy"] = rec["autonomy"]
    if rec.get("blocked-by"):
        header["blocked-by"] = ", ".join(rec["blocked-by"])
    if rec.get("opened"):
        header["opened"] = ", ".join(rec["opened"])
    if rec.get("flow"):
        header["flow"] = "%(part)s: %(test)s" % rec["flow"]
    for key in ("criteria", "split", "stopped", "closed"):
        if rec.get(key) is not None:
            header[key] = rec[key]
    _check_header(header, where)
    _check_id(header["id"], header["tier"], where)
    why = title_problem(header["title"])
    if why:
        raise Invalid("%s:1: %s" % (where, why))
    if not _STAMP.match(header["created"]):
        raise Invalid("%s: `Created` is not a UTC ISO stamp" % where)
    if "issue" in header and not _URL.match(header["issue"]):
        raise Invalid("%s: `Issue` is not a URL" % where)
    parts = rec.get("parts") or []
    for part in parts:
        for key in ("repo", "status"):
            if not isinstance(part.get(key), str) or "|" in part[key] or "\n" in part[key]:
                raise Invalid("%s: a part's `%s` is not a table cell" % (where, key))
    _check_parts(parts, range(1, len(parts) + 1), where, ticket=header["id"])
    for part in parts:
        if part.get("parked") and not _PARKED.match("parked: %s" % part["parked"]):
            raise Invalid("%s: a part's `parked` is not a reason" % where)
    _check_split(rec, where)
    lines = ["# %s: %s" % (header["id"], header["title"]), ""]
    for label, key in _FIELDS:
        if key in header:
            lines.append("- %s: %s" % (label, header[key]))
    if by_part(rec):
        lines += _by_part_lines(rec)
    elif any(part.get("parked") for part in parts):
        lines += ["", TABLE_HEAD_PARKED, "|------|------------|--------|--------|"]
        for part in parts:
            lines.append("| %s | %s | %s | %s |" % (
                part["repo"], ", ".join(part["depends"]) or "-", part["status"],
                ("parked: " + part["parked"]) if part.get("parked") else ""))
    else:
        lines += ["", TABLE_HEAD, "|------|------------|--------|"]
        for part in parts:
            lines.append("| %s | %s | %s |" % (part["repo"], ", ".join(part["depends"]) or "-",
                                                part["status"]))
    text = "\n".join(lines) + "\n"
    parse(text, where)                    # the writer and the reader agree, or nothing is written
    return text


def parse(text, where="the record"):
    """The record `text` holds, as a dict, or `Invalid` naming the line."""
    if not isinstance(text, str):
        raise Invalid("%s: not text" % where)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    m = re.match(r"^# ([A-Za-z0-9._-]+): (.+)$", lines[0] if lines else "")
    if not m:
        raise Invalid("%s:1: the first line is not `# <ID>: <title>`" % where)
    header = {"id": m.group(1), "title": m.group(2)}
    i = 1
    labels = dict(_FIELDS)
    while i < len(lines) and not lines[i].startswith("|"):
        line = lines[i]
        i += 1
        if not line.strip():
            continue
        f = re.match(r"^- ([A-Za-z ]+): (.*)$", line)
        if not f or f.group(1) not in labels:
            raise Invalid("%s:%d: `%s` is not a header field (docs/TICKET-RECORDS.md)"
                          % (where, i, line))
        key = labels[f.group(1)]
        if key in header:
            raise Invalid("%s:%d: `%s` is written twice" % (where, i, f.group(1)))
        header[key] = f.group(2).strip()
        if key == "blocked-by":
            blocked_at = i
        if key == "criteria" and re.match(r"^[1-9][0-9]{0,5}$", header[key]):
            header[key] = int(header[key])
    _check_header(header, where)
    _check_id(header["id"], header["tier"], "%s:1" % where)
    if "opened" in header:
        header["opened"] = [letter.strip() for letter in header["opened"].split(",")]
    if "flow" in header:
        part, _, test = header["flow"].partition(":")
        header["flow"] = {"part": part.strip(), "test": test.strip()}
    why = title_problem(header["title"])
    if why:
        raise Invalid("%s:1: %s" % (where, why))
    if not _STAMP.match(header["created"]):
        raise Invalid("%s: `Created` is not a UTC ISO stamp (YYYY-MM-DDTHH:MM:SSZ)" % where)
    if "issue" in header and not _URL.match(header["issue"]):
        raise Invalid("%s: `Issue` is not a URL" % where)
    head = lines[i].strip() if i < len(lines) else ""
    if head in (_row(PART_COLUMNS), _row(PART_COLUMNS + ("Parked",))):
        if "blocked-by" in header:
            header["blocked-by"] = blocked_ids(header["blocked-by"],
                                               "%s:%d" % (where, blocked_at))
        return _parse_by_part(header, lines, i, where)
    if head not in (TABLE_HEAD, TABLE_HEAD_PARKED):
        raise Invalid("%s:%d: the table of parts must start `%s`"
                      % (where, min(i, len(lines)) + 1, TABLE_HEAD))
    four = head == TABLE_HEAD_PARKED
    if i + 1 >= len(lines) or not (_SEP4 if four else _SEP).match(lines[i + 1].strip()):
        raise Invalid("%s:%d: the table's second line is not its separator" % (where, i + 2))
    if "blocked-by" in header:
        header["blocked-by"] = blocked_ids(header["blocked-by"], "%s:%d" % (where, blocked_at))
    parts, rows_at = [], []
    for n in range(i + 2, len(lines)):
        line = lines[n].strip()
        if not line:
            if any(l.strip() for l in lines[n:]):
                raise Invalid("%s:%d: the record ends with its table" % (where, n + 1))
            break
        cells = line.split("|")
        if len(cells) != (6 if four else 5) or cells[0] or cells[-1]:
            raise Invalid("%s:%d: a row of the table is `| <repo> | <depends on> | <status> |%s`"
                          % (where, n + 1, " <parked> |" if four else ""))
        repo, deps, status = (c.strip() for c in cells[1:4])
        parked = cells[4].strip() if four else ""
        if parked and not _PARKED.match(parked):
            raise Invalid("%s:%d: the Parked cell is empty or `parked: <reason>`"
                          % (where, n + 1))
        depends = [] if deps == "-" else [d.strip() for d in deps.split(",")]
        if any(not d for d in depends):
            raise Invalid("%s:%d: `Depends on` is `-` or a comma list of repositories"
                          % (where, n + 1))
        part = {"repo": repo, "depends": depends, "status": status}
        if parked:
            part["parked"] = _PARKED.match(parked).group(1)
        parts.append(part)
        rows_at.append(n + 1)
    _check_parts(parts, rows_at, where)
    header["parts"] = parts
    _check_split(header, where)
    return header


def _table(lines, at, columns, where):
    """The rows of the table that starts at `lines[at]`, as `(cells, line)`, and
    the index of the first line after it."""
    if at >= len(lines) or lines[at].strip() != _row(columns):
        raise Invalid("%s:%d: the table must start `%s`" % (where, at + 1, _row(columns)))
    if at + 1 >= len(lines) or not re.match(r"^\|(\s*:?-{3,}:?\s*\|){%d}$" % len(columns),
                                            lines[at + 1].strip()):
        raise Invalid("%s:%d: the table's second line is not its separator" % (where, at + 2))
    rows, at = [], at + 2
    while at < len(lines) and lines[at].strip():
        cells = lines[at].strip().split("|")
        if len(cells) != len(columns) + 2 or cells[0] or cells[-1]:
            raise Invalid("%s:%d: a row of the table is `| %s |`"
                          % (where, at + 1, " | ".join("<%s>" % c.lower() for c in columns)))
        rows.append(([c.strip() for c in cells[1:-1]], at + 1))
        at += 1
    return rows, at


def _listed(cell, at, what):
    """The names of a cell: `-` for none, or a comma list."""
    names = [] if cell == "-" else [name.strip() for name in cell.split(",")]
    if any(not name for name in names):
        raise Invalid("%s: `%s` is `-` or a comma list" % (at, what))
    return names


def _parse_by_part(header, lines, i, where):
    """The record by part whose table starts at `lines[i]`, over its `header`."""
    columns = PART_COLUMNS
    if lines[i].strip() != _row(columns):
        columns += ("Parked",)
    rows, i = _table(lines, i, columns, where)
    parts, rows_at = [], []
    for cells, line in rows:
        at = "%s:%d" % (where, line)
        part = {"part": cells[0], "repo": cells[1], "ticket": cells[2],
                "criteria": _listed(cells[3], at, "Criteria"),
                "depends": _listed(cells[4], at, "Depends on"), "status": cells[5]}
        if len(cells) > 6 and cells[6]:
            parked = _PARKED.match(cells[6])
            if not parked:
                raise Invalid("%s: the Parked cell is empty or `parked: <reason>`" % at)
            part["parked"] = parked.group(1)
        parts.append(part)
        rows_at.append(line)
    _check_parts(parts, rows_at, where, ticket=header["id"])
    header["parts"] = parts
    header.setdefault("closed", None)
    tables = (("## Contracts", "contracts", CONTRACT_COLUMNS,
               lambda c, at: {"name": c[0], "shape": c[1], "owner": c[2], "test": c[3],
                              "used": _listed(c[4], at, "Used by")}),
              ("## Reasons", "reasons", REASON_COLUMNS,
               lambda c, at: {"about": c[0], "reason": c[1], "by": c[2]}),
              ("## Whole", "whole", WHOLE_COLUMNS,
               lambda c, at: {"criterion": c[0], "test": c[1], "result": c[2], "repo": c[3],
                              "commit": c[4], "merges": _merges(c[5], at)}))
    lines_of = {}
    for heading, key, columns, read in tables:
        i = _skip_blank(lines, i)
        if i < len(lines) and lines[i].strip() == heading:
            rows, i = _table(lines, _skip_blank(lines, i + 1), columns, where)
            header[key] = [read(cells, "%s:%d" % (where, line)) for cells, line in rows]
            lines_of[key + "_at"] = [line for _, line in rows]
    i = _skip_blank(lines, i)
    if i < len(lines):
        raise Invalid("%s:%d: a record by part ends with its table, `## Contracts`, "
                      "`## Reasons` and `## Whole`, in that order" % (where, i + 1))
    _check_split(header, where, rows_at, **lines_of)
    return header


def _skip_blank(lines, at):
    while at < len(lines) and not lines[at].strip():
        at += 1
    return at


# ── Git ──────────────────────────────────────────────────────────────────────

@contextlib.contextmanager
def _or_failed(cannot):
    """A question that cannot be asked stops what is under way with `Failed`:
    `cannot`, then the question, why, and how to go on."""
    try:
        yield
    except ask.CouldNotAsk as why:
        raise Failed("%s: %s" % (cannot, why)) from None


def _workspace_clone(root):
    """`(sibling clone, its origin URL)` of the family's workspace, or None for
    a repository in no family. Raises `Failed` when it cannot be named, and
    when the clone there is another repository's (`daw_family`)."""
    import daw_family
    import daw_workspace
    try:
        with _or_failed("which workspace this repository belongs to is not known"):
            ws = daw_workspace.find(root)
    except daw_workspace.Invalid as why:
        raise Failed("AGENTS.md § Repo family: %s" % why)
    if ws == daw_workspace.NO_FAMILY:
        return None
    with _or_failed("the clone of the workspace %s could not name its remote" % ws["slug"]):
        try:
            sibling = daw_family.clone_of(root, ws["slug"])
        except daw_family.Refused as why:
            raise Failed("the ticket registry is the workspace %s's branch `%s`, and %s"
                         % (ws["slug"], BRANCH, why)) from None
        url = ask.remote_url(sibling) if sibling else None
    if not url:
        raise NoClone("the ticket registry is the workspace %s's branch `%s`, and there is no "
                     "clone of the workspace at %s to name its remote: clone it there"
                     % (ws["slug"], BRANCH, daw_family.beside(root, ws["slug"])))
    return sibling, url


def registry(root):
    """`(remote, tracking ref)`: where the registry branch is, and the local ref
    a fetch of it lands in. Raises `Failed` when it cannot be named."""
    ws = _workspace_clone(root)
    if ws is None:
        return "origin", "refs/remotes/origin/" + BRANCH
    return ws[1], "refs/remotes/%s/%s" % (WORKSPACE_REMOTE, BRANCH)


def issue_home(root):
    """The repository whose forge numbers the issues of `tickets.id-source:
    issue`: the workspace's clone in a family, so one numbering serves every
    member (a member's own issue #5 and its sibling's #5 would both be
    `FEAT-5`), else `root` itself. Raises `Failed` when it cannot be named."""
    ws = _workspace_clone(root)
    return root if ws is None else ws[0]


def tracking_ref(root):
    """The local ref the registry is read from, offline, or None when there is
    no clone of the workspace to read it in. Raises `Failed` when it cannot be
    named: that is not a registry with nothing in it."""
    try:
        return registry(root)[1]
    except NoClone:
        return None


def probe(root, remote):
    """True when the branch exists on `remote`, False when it does not; raises
    `Failed` when the remote cannot be reached."""
    with _or_failed("the registry's remote `%s` cannot be reached" % remote):
        return ask.git(root, "ls-remote", "--exit-code", remote, REF, no=(2,), timeout=TIMEOUT).yes


def fetch(root, remote=None, ref=None):
    """Fetch the registry branch into its tracking ref; its tip, or None when
    the branch does not exist. Raises `Failed` when the remote cannot be reached."""
    if remote is None:
        remote, ref = registry(root)
    if not probe(root, remote):
        return None
    with _or_failed("the registry branch could not be fetched from `%s`" % remote):
        ask.git(root, "fetch", "--quiet", "--no-tags", remote, "+%s:%s" % (REF, ref), act=True,
                timeout=180).must()
        sha = ask.commit(root, ref + "^{commit}")
    if sha is None:
        raise Failed("the registry branch was fetched and %s names no commit" % ref)
    return sha


def _refresh(root, remote, ref):
    """The local ref the gates read, after a push that landed: the record is
    there whatever this says, so a fetch that fails is said, and no failure."""
    try:
        fetch(root, remote, ref)
    except Failed as why:
        ask.notice("the record was written, and this clone's copy of the registry is older", why)


def names_at(root, tip):
    """The record file names at `tip` (`FEAT-001.md`, …)."""
    if not tip:
        return []
    with _or_failed("git could not list the registry at %s" % tip):
        out = ask.git(root, "ls-tree", "--name-only", tip, FOLDER + "/", timeout=TIMEOUT).out
    return [os.path.basename(p) for p in out.splitlines() if p.endswith(".md")
            and os.path.basename(p) != "README.md"]


def next_id(prefix, names):
    """The highest number with `prefix` among `names`, plus one, at least three digits."""
    rx = re.compile(r"^%s-(\d+)\.md$" % re.escape(prefix))
    nums = [int(m.group(1)) for m in (rx.match(n) for n in names) if m]
    return "%s-%03d" % (prefix, (max(nums) if nums else 0) + 1)


def load(root, ticket, ref=None):
    """The record of `ticket` at the registry's tracking ref (or `ref`), parsed:
    None when it has none. Raises `Invalid` for a record that breaks the
    schema, `Failed` when git cannot say what the registry holds."""
    ref = ref or tracking_ref(root)
    if not ref:
        return None
    import daw_state
    if not daw_state.ticket_id_ok(ticket):
        return None
    path = "%s/%s.md" % (FOLDER, ticket)
    with _or_failed("the record of %s could not be read" % ticket):
        text = ask.file_at(root, ref, path, timeout=TIMEOUT)
    return None if text is None else parse(text.strip() + "\n", path)


def part_of(root, ticket, ref=None):
    """`(the parent's record, the part's row)` for the ID of a part, such as
    `FEAT-009a`, at the registry's tracking ref (or `ref`), as `part_in` answers
    it. Raises `Failed` or `Invalid` when the registry or the record cannot be
    read."""
    return part_in(ticket, lambda parent: load(root, parent, ref or registry(root)[1]))


def part_in(ticket, lookup):
    """`(the parent's record, the part's row)` for the ID of a part, its parent's
    record being what `lookup(<the parent's ID>)` gives: the one place a part's
    ID is resolved. None when the ID is not a part's: it has no letter, or its
    parent has no record by part, or not that letter."""
    m = PART_ID.match(ticket or "")
    if not m:
        return None
    rec = lookup(m.group(1))
    if not by_part(rec):
        return None
    row = next((p for p in rec["parts"] if p["part"] == m.group(2)), None)
    return None if row is None else (rec, row)


def load_all(root, tip, broken=None):
    """Every record at `tip`, parsed, by ID: one `cat-file --batch` for the
    lot, never a process per record. Raises `Invalid` naming the file and line,
    or, given a list `broken`, appends that reason to it and skips the record."""
    if not tip:
        return {}
    with _or_failed("git could not list the registry at %s" % tip):
        out = ask.git(root, "ls-tree", tip, FOLDER + "/", timeout=TIMEOUT).out
    blobs = []
    for line in out.splitlines():
        meta, _, path = line.partition("\t")
        parts = meta.split()
        name = os.path.basename(path)
        if len(parts) == 3 and parts[1] == "blob" and name.endswith(".md") \
                and name != "README.md":
            blobs.append((parts[2], path))
    if not blobs:
        return {}
    with _or_failed("git could not read the registry's records"):
        data = ask.git(root, "cat-file", "--batch", data="".join(sha + "\n" for sha, _ in blobs),
                       raw=True, timeout=TIMEOUT).out
    at, records = 0, {}
    for sha, path in blobs:
        end = data.index(b"\n", at)
        size = int(data[at:end].split()[2])
        body = data[end + 1:end + 1 + size]
        at = end + 1 + size + 1
        try:
            records.update(_one(body, path))
        except Invalid as bad:
            if broken is None:
                raise
            broken.append(str(bad))
    return records


def _one(body, path):
    """{ID: record} for one record's bytes at `path`, or `Invalid`."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise Invalid("%s: not UTF-8 text" % path)
    rec = parse(text, path)
    if "%s.md" % rec["id"] != os.path.basename(path):
        raise Invalid("%s:1: the record names %s, and its file is %s"
                      % (path, rec["id"], os.path.basename(path)))
    return {rec["id"]: rec}


def _author(root):
    none = "git has no identity to write the record as (set user.name and user.email)"
    with _or_failed(none):
        out = ask.git(root, "var", "GIT_AUTHOR_IDENT", timeout=TIMEOUT).line
    if ">" not in out:
        raise Failed(none)
    return out[:out.index(">") + 1]


def _signs(root):
    with _or_failed("whether commits are signed here is not known"):
        return ask.git(root, "config", "--bool", "commit.gpgsign", no=(1,),
                       timeout=TIMEOUT).line == "true"


def _commit(root, tip, files, message):
    """A commit on `tip` (None: an orphan) that adds `files` ({path: text});
    its sha. The checkout and its index are never touched."""
    fd, index = tempfile.mkstemp(prefix="daw-registry-index-")
    os.close(fd)
    os.unlink(index)
    act = {"act": True, "timeout": TIMEOUT}
    apart = dict(act, env=dict(os.environ, GIT_INDEX_FILE=index))
    signs = _signs(root)
    try:
        with _or_failed("git could not read the registry's tree"):
            ask.git(root, "read-tree", tip or "--empty", **apart).must()
        for path, text in files.items():
            with _or_failed("git could not store %s" % path):
                blob = ask.git(root, "hash-object", "-w", "--stdin", data=text, **act).must()
                ask.git(root, "update-index", "--add", "--cacheinfo",
                        "100644,%s,%s" % (blob, path), **apart).must()
        with _or_failed("git could not write the registry's tree"):
            tree = ask.git(root, "write-tree", **apart).must()
    finally:
        if os.path.exists(index):
            os.unlink(index)
    argv = ["commit-tree", tree, "-m", message]
    if tip:
        argv += ["-p", tip]
    if signs:
        argv.insert(1, "-S")
    with _or_failed("git could not make the record's commit"):
        return ask.git(root, *argv, **act).must()


def _push(root, remote, sha):
    """None when it landed, "moved" when the tip moved under it, or git's reason.
    Never forced."""
    # Exit 1 is the remote's answer, a refusal; any other is no answer at all.
    got = ask.git(root, "push", "--porcelain", remote, "%s:%s" % (sha, REF), act=True, no=(1,),
                  timeout=180)
    if not got.asked:
        return str(got.failure)
    if got.yes:
        return None
    said = (got.out + "\n" + got.err).lower()
    if any(m in said for m in _MOVED):
        return "moved"
    lines = [l for l in got.out.splitlines() if l.startswith("!")]
    return lines[0].split("\t")[-1].strip() if lines else got.said


def ensure(root, remote, ref):
    """The registry branch exists on `remote`: created as an orphan commit
    holding README.md when it is missing. Its tip. Raises `Failed`."""
    tip = fetch(root, remote, ref)
    if tip:
        return tip
    sha = _commit(root, None, {README: README_TEXT}, "daw: the ticket registry")
    why = _push(root, remote, sha)
    if why not in (None, "moved"):
        raise Failed("the registry branch could not be created on `%s`: %s" % (remote, why))
    tip = fetch(root, remote, ref)           # ours, or the clone's that created it first
    if not tip:
        raise Failed("the registry branch was pushed to `%s` and is not there" % remote)
    return tip


# ── `daw new` ────────────────────────────────────────────────────────────────

def effective_config(root, asker):
    """The config in force, the organization's included. Raises `Failed`."""
    import daw_config
    import daw_workspace
    try:
        with _or_failed("the config cannot be read"):
            return daw_config.build_record(root, asker)["effective"] or {}
    except (daw_config.Invalid, daw_workspace.Unreachable) as why:
        raise Failed("the config cannot be read: %s" % why)


def id_source(root):
    """`issue` or `counter`, from the organization's config. Raises `Failed`."""
    tickets = effective_config(root, "new").get("tickets") or {}
    return tickets.get("id-source", "counter")


def repo_name(root):
    """This repository's row in the table: its name on the forge, else the
    origin URL's last segment. Raises `Failed` when git cannot say its origin."""
    import forge
    with _or_failed("the name of this repository is not known"):
        url = (ask.remote_url(root) if os.path.isdir(root) else None) or ""
    remote = forge.parse_remote(url)
    if remote:
        return remote["repo"]
    name = re.split(r"[/:\\]", url.rstrip("/"))[-1]
    name = name[:-4] if name.lower().endswith(".git") else name
    if not name:
        name = os.path.basename(os.path.abspath(root))
    return name


def _record(root, ticket, tier, title, issue_url, author, autonomy=None):
    import daw_receipt
    rec = {"id": ticket, "title": title, "tier": tier, "created-by": author,
           "created": daw_receipt.now_iso(),
           "parts": [{"repo": repo_name(root), "depends": [], "status": "active"}]}
    if issue_url:
        rec["issue"] = issue_url
    if autonomy:
        rec["autonomy"] = autonomy
    return rec


def issue_taken(names, number):
    """The record file among `names` that already holds the issue `number`,
    under any tier's prefix (`FEAT-123.md` for `FIX-123`), else None."""
    for prefix in sorted(set(PREFIX.values())):
        if "%s-%s.md" % (prefix, number) in names:
            return "%s-%s.md" % (prefix, number)
    return None


class _NotPushed(Failed):
    """The record's push was refused, or lost its race on every attempt."""


def _opened_but(opened, why, tier, title):
    """The failure once an issue was opened: it names the issue and the remedy,
    and carries its number (`.issue`), so a caller that retries passes it as
    `issue` instead of opening another."""
    failed = Failed("the issue #%s (%s) was opened, and its record could not be written to "
                  "`%s`: %s. Run `daw new --type %s --title \"%s\" --issue %s` to write its "
                  "record without opening another."
                  % (opened["number"], opened["url"], BRANCH, why, tier, title,
                     opened["number"]))
    failed.issue = opened["number"]
    return failed


def type_from_issue(got, tier, err=None):
    """The type of the ticket of the issue `got` (`forge.issue_view`'s answer),
    where `tier` is the one the person gave, or None. What the issue says and the
    person's word never differ in silence: a contradiction is `Failed`, and so is
    an issue that says nothing when nobody else did."""
    said = got.get("type")
    known = None if said == got.get("given") else FORGE_TYPES.get((said or "").lower())
    name = ascii(said)[1:-1][:60] if said else ""
    if known and tier and known != tier:
        raise Failed("issue %s has the type %s on the forge, which is %s, and `--type %s` says otherwise: "
                     "change the issue's type, or leave `--type` out to take it. No ID was "
                     "allocated" % (got["number"], name, known, tier))
    if known or tier:
        if said and not known and said != got.get("given"):
            print("daw new: issue %s has the type %s on the forge, which DAW does not know; it is "
                  "opened as %s, as `--type` says" % (got["number"], name, tier),
                  file=err or sys.stderr)
        return known or tier
    raise Failed("issue %s %s: say it with `--type` (%s). No ID was allocated"
                 % (got["number"], "has no type on the forge" if not said else
                    "has the type %s, which DAW opens every item with on this forge" % name
                    if said == got.get("given") else
                    "has the type %s on the forge, which DAW does not know" % name, TYPES))


def new(root, tier, title, issue=None, out=None, err=None, notes=None, autonomy=None):
    """Allocate a ticket and push its record; `{"id", "path", "issue", "tier"}`.
    `tier` is the type, and None only with `issue`, whose type it then takes.
    `notes` (text, from `/daw-explore`) are written beside it, in the same
    commit: a ticket never exists without them, nor they without it.
    Raises `Failed` with the reason; nothing is ever allocated locally. A
    record that breaks its schema is named on `err` and skipped: it blocks
    nobody's new ticket (its own ID stays taken)."""
    root = os.path.abspath(root)
    if tier == "FREE":
        raise Failed("FREE takes no ticket ID: a FREE request has no record")
    if tier in RETIRED:
        raise Failed(RETIRED[tier])
    if tier is None and issue is None:
        raise Failed("`--type` says what the ticket is (%s); only with `--issue` may it be left "
                     "out, and the issue's own type is taken" % TYPES)
    if tier is not None and tier not in PREFIX:
        raise Failed("%r is not a type a ticket is opened with: %s" % (tier, TYPES))
    why = title_problem(title)
    if why:
        raise Failed(why)
    if autonomy is not None and autonomy not in AUTONOMIES:
        raise Failed("--autonomy takes %s, not %r" % (" or ".join(AUTONOMIES), autonomy))
    if notes is not None:
        why = notes_problem(notes)
        if why:
            raise Failed(why)
    if issue is not None and not (str(issue).isascii() and str(issue).isdigit()
                                  and int(issue) > 0):
        raise Failed("--issue takes the issue's number, digits only")
    source = "issue" if issue is not None else id_source(root)
    remote, ref = registry(root)
    author = _author(root)                   # a missing git identity fails before anything
    tip = ensure(root, remote, ref)          # reachable, or Failed: before any issue opens
    broken = []
    load_all(root, tip, broken)
    for bad in broken:
        print("daw new: skipped a record that breaks its schema (repair it on `%s`): %s"
              % (BRANCH, bad), file=err or sys.stderr)
    import forge
    opened = None
    if source == "issue":
        home = issue_home(root)              # a family's issues are the workspace's
        if issue is not None:
            got, why = forge.issue_view(home, str(issue))
            if why:
                raise Failed("issue %s could not be read from the forge: %s" % (issue, why))
            tier = type_from_issue(got, tier, err)
        else:
            body = "Opened by `daw new` for a %s ticket; its record is `daw/tickets/%s-<n>.md` " \
                   "on the branch `%s`." % (tier, PREFIX[tier], BRANCH)
            got, why = forge.create_issue(home, title, body)
            if why:
                raise Failed("the forge could not open the issue, so no ID was allocated: %s"
                             % why)
            opened = got
        number, url = got["number"], got["url"]
    else:
        number, url = None, None
    try:
        return _push_record(root, remote, ref, tip, source, PREFIX[tier], tier, title, number,
                            url, author, notes, autonomy)
    except (Failed, Invalid) as why:         # any failure once the issue exists names it
        if opened is not None:
            raise _opened_but(opened, str(why), tier, title) from None
        if isinstance(why, _NotPushed):
            raise Failed("the record could not be pushed to `%s`, so no ID was allocated: %s"
                         % (BRANCH, why)) from None
        raise


def _push_record(root, remote, ref, tip, source, prefix, tier, title, number, url, author,
                 notes=None, autonomy=None):
    """The retry loop of `new`: the record pushed, `{"id", "path", "issue", "tier"}`.
    Raises `Failed` with the bare reason; `new` names the issue it opened."""
    if source == "issue":
        ticket = "%s-%s" % (prefix, number)
        taken = issue_taken(names_at(root, tip), number)
        if taken:
            raise Failed("issue %s already has a record on `%s`, %s" % (number, BRANCH, taken))
    last = None
    for attempt in range(1, ATTEMPTS + 1):
        names = names_at(root, tip)
        if source == "counter":
            ticket = next_id(prefix, names)
        elif issue_taken(names, number):
            raise Failed("%s was given a record by someone else while this one was being pushed"
                         % issue_taken(names, number)[:-3])
        path = "%s/%s.md" % (FOLDER, ticket)
        text = render(_record(root, ticket, tier, title, url, author, autonomy), path)
        files = {path: text}
        if notes is not None:
            files[notes_path(ticket)] = notes
        sha = _commit(root, tip, files, "daw: %s %s" % (ticket, title))
        last = _push(root, remote, sha)
        if last is None:
            _refresh(root, remote, ref)
            return {"id": ticket, "path": path, "issue": url, "tier": tier}
        if last != "moved":
            break
        tip = fetch(root, remote, ref)
    raise _NotPushed("the remote's tip moved on each of %d attempts" % ATTEMPTS
                     if last == "moved" else "the push was refused: %s" % last)


# ── The Parked column (#109) ─────────────────────────────────────────────────

def set_parked(root, ticket, repo, reason):
    """Show `parked: <reason>` (None: nothing) in this repository's row of the
    ticket's record, or in the row of its parent's record when the ticket is a
    part (#156), committed and pushed the way `daw new` pushes, with the
    same retry when the branch moved. The part keeps its status: parking is
    not one. Returns None when the row says it, else the notice to print;
    never raises for a ticket with no record or a registry out of reach."""
    if reason is not None and not _PARKED.match("parked: %s" % reason):
        return "`%s` is not a reason the record can show" % (reason,)
    try:
        remote, ref = registry(root)
        name = repo or repo_name(root)
        last = None
        for _ in range(ATTEMPTS):
            tip = fetch(root, remote, ref)
            rec, row = load(root, ticket, ref) if tip else None, None
            if tip and rec is None:
                rec, row = part_of(root, ticket, ref) or (None, None)
            if rec is None:
                return "%s has no ticket record on `%s`, so no row shows it parked" % (
                    ticket, BRANCH)
            if by_part(rec) and row is None:
                return ("%s is split by part (%s): each row is a part's, so none shows %s itself "
                        "parked" % (ticket, ", ".join(key_of(p) for p in rec["parts"]), ticket))
            row = row or next((p for p in rec["parts"] if p["repo"] == name), None)
            if row is None:
                return "the record of %s has no row for %s, so no row shows it parked" % (
                    ticket, name)
            if (row.get("parked") or None) == (reason or None):
                return None
            if reason:
                row["parked"] = reason
            else:
                row.pop("parked", None)
            path = "%s/%s.md" % (FOLDER, rec["id"])
            text = render(rec, path)
            message = ("daw: %s parked: %s" % (ticket, reason) if reason
                       else "daw: %s unparked" % ticket)
            last = _push(root, remote, _commit(root, tip, {path: text}, message))
            if last is None:
                _refresh(root, remote, ref)
                return None
            if last != "moved":
                break
    except (Failed, Invalid) as why:
        return "the ticket record's row was not updated: %s" % why
    return ("the ticket record's row was not updated: %s"
            % ("the registry moved on each of %d attempts" % ATTEMPTS if last == "moved"
               else "the push was refused: %s" % last))


def inside_checkout(root, path):
    """Is `path` a file inside the working tree of `root`? `daw new --notes`
    pushes the file's text to the registry branch, which every clone reads,
    so a path out of the checkout (a key in the home, a file of another
    project) is refused before it is read."""
    with _or_failed("where this checkout ends is not known"):
        top = os.path.realpath(ask.toplevel(root) or root)
    where = os.path.realpath(path)
    return os.path.commonpath([top, where]) == top and where != top


def unpublished(root, path):
    """Why a file of the checkout is not for the registry branch, or None.
    `.git/` (the config, a remote's credentials) and a gitignored file (a
    `.env`) are what the repository keeps out of every clone; the notes go to
    every clone. `.daw-work/`, ignored too, is the pipeline's scratch, where
    `/daw-explore` keeps its notes, and stays taken."""
    where = os.path.realpath(path)
    with _or_failed("whether the repository publishes %s is not known" % path):
        for flag in ("--absolute-git-dir", "--git-common-dir"):
            gd = ask.git(root, "rev-parse", "--path-format=absolute", flag, timeout=TIMEOUT).line
            gd = os.path.realpath(gd) if gd else None
            if gd and os.path.commonpath([gd, where]) == gd:
                return "it is in the repository's .git directory"
        rel = os.path.relpath(where, os.path.realpath(ask.toplevel(root) or root))
        if rel.split(os.sep, 1)[0] == ".daw-work":
            return None
        if ask.git(root, "check-ignore", "-q", "--no-index", "--", where, no=(1,),
                   timeout=TIMEOUT).yes:
            return "it is ignored by git, so the repository keeps it unpublished"
    return None


def main_new(root, tier, title, issue=None, out=None, err=None, notes_file=None,
             autonomy=None):
    """`daw new`: exit 0 with the ID, or 2 with the reason."""
    out = out or sys.stdout
    err = err or sys.stderr
    try:
        notes = None
        if notes_file is not None:
            if not inside_checkout(root, notes_file):
                raise Failed("--notes: %s is outside this checkout; the notes are pushed to "
                             "the registry branch, so name a file of the repository" % notes_file)
            why = unpublished(root, notes_file)
            if why:
                raise Failed("--notes: %s is not for the registry branch: %s; name a tracked "
                             "file, or one in .daw-work/" % (notes_file, why))
            notes = read_text(notes_file, "--notes")
        got = new(root, tier, title, issue, err=err, notes=notes, autonomy=autonomy)
    except (Failed, Invalid) as why:
        print("daw new: %s" % why, file=err)
        return 2
    out.write("%s\n" % got["id"])
    out.write("daw new: %s is recorded at %s on `%s`%s%s.\n"
              % (got["id"], got["path"], BRANCH,
                 (", issue %s" % got["issue"]) if got["issue"] else "",
                 (", type %s from its issue" % got["tier"]) if tier is None else ""))
    return 0


def main_notes(root, ticket, out=None, err=None):
    """`daw notes <ID>`: the ticket's notes from `/daw-explore`, fetched from
    the registry so any clone has them. Exit 0 printed · 1 the ticket has no
    notes · 2 refused (the reason on stderr)."""
    out = out or sys.stdout
    err = err or sys.stderr
    if not _ID.match(ticket or ""):
        print("daw notes: `%s` is not a ticket ID (FEAT-, FIX-, DOC-, TASK- or DISC- and a number)"
              % (ticket,), file=err)
        return 2
    root = os.path.abspath(root)
    try:
        remote, ref = registry(root)
    except Failed as why:
        print("daw notes: %s" % why, file=err)
        return 2
    try:
        fetch(root, remote, ref)
    except Failed as why:                    # offline: what this clone fetched last
        print("daw notes: the registry could not be fetched (%s); reading the last copy "
              "fetched here" % why, file=err)
    try:
        text = load_notes(root, ticket, ref)
    except Failed as why:
        print("daw notes: %s" % why, file=err)
        return 2
    if text is None:
        out.write("daw notes: %s has no notes on `%s`.\n" % (ticket, BRANCH))
        return 1
    out.write(text)
    return 0


# ── `daw split` and `daw part` (#107) ────────────────────────────────────────
#
# A split's parts live in the record's table, and nowhere else for a ticket born
# in the registry: `daw split` (daw_split.py) writes them once, `part` changes
# one row's status. Both fetch the registry, rebuild the record from its tip, and
# push without force; a push refused because the tip moved is fetched and the
# same change re-applied to the new tip, up to ATTEMPTS. Nothing is ever
# deleted from the table.

def _rewrite(root, ticket, change, message, also=None, check=False):
    """Apply `change(record) -> record` to `ticket`'s record at the registry's
    tip and push it. Returns the record written. Raises `Failed` (or `Invalid`
    from the checker) with the reason; nothing is written then. `also`
    ({path: text}) is written in the same commit. `check`: everything up to the
    commit, and no commit."""
    root = os.path.abspath(root)
    m = _ID.match(ticket or "")
    if not m or int(m.group(2)) == 0:
        raise Failed("`%s` is not a ticket ID (FEAT-, FIX-, DOC-, TASK- or DISC- and a number)" % (ticket,))
    remote, ref = registry(root)
    _author(root)                          # a missing git identity fails before anything
    path = "%s/%s.md" % (FOLDER, ticket)
    last = None
    for _ in range(ATTEMPTS):
        tip = fetch(root, remote, ref)
        rec = load(root, ticket, ref) if tip else None
        if rec is None:
            raise Failed("%s has no record on `%s`: a ticket is born with `daw new`"
                         % (ticket, BRANCH))
        new = change(rec)
        text = render(new, path)
        if text == render(rec, path):
            return new                     # already so: nothing to commit
        if check:
            return new
        sha = _commit(root, tip, dict(also or {}, **{path: text}), message)
        last = _push(root, remote, sha)
        if last is None:
            _refresh(root, remote, ref)
            return new
        if last != "moved":
            break
    raise Failed("the record could not be pushed to `%s`: %s"
                 % (BRANCH, "the remote's tip moved on each of %d attempts" % ATTEMPTS
                    if last == "moved" else "the push was refused: %s" % last))


def _status_problem(status):
    if status in STATUSES or (status.startswith("dropped: ")
                              and status[len("dropped: "):].strip()):
        if "|" in status or "\n" in status or "\r" in status:
            return "the status cannot carry `|` or a newline: it is a table cell"
        return None
    return "the status `%s` is not pending, active, done or `dropped: <why>`" % status


class Legacy(Failed):
    """An initiative opened before #107: its parts are rows of an index file,
    which `family_index_pr.py update-row` changes, never the record."""


_FAMILY_MARKER = re.compile(r"^\|\s*Status\s*\|\s*Multirepo", re.MULTILINE | re.IGNORECASE)


def legacy_index(root, ticket):
    """The path of `ticket`'s legacy family index (`docs/daw/prd/prd-<ID>.md`
    with the `| Status | Multirepo` marker) in this repository or the
    family's workspace clone, or None."""
    homes = [root]
    try:
        ws = _workspace_clone(root)
    except NoClone:
        ws = None
    if ws is not None:
        homes.append(ws[0])
    for home in homes:
        path = os.path.join(home, "docs", "daw", "prd", "prd-%s.md" % ticket)
        try:
            with open(path, encoding="utf-8") as fh:
                if _FAMILY_MARKER.search(fh.read()):
                    return path
        except OSError:
            continue
    return None


def part(root, ticket, repo, status):
    """Set the status of one row of `ticket`'s record, and nothing else. `repo`
    names it: a repository, or the letter of a part in a record by part. No row
    is added or deleted. `done` is written only when the forge names
    the merged pull request (`forge.merged_pr_for`); a row that is `done`
    never goes back to `pending` or `active`. Returns `(record, pr or None)`.
    Raises `Failed` with the reason."""
    status = (status or "").strip()
    why = _status_problem(status)
    if why:
        raise Failed(why)
    asked = {}

    def change(rec):
        if not is_split(rec) and legacy_index(root, ticket):
            import shlex
            raise Legacy("%s is an initiative opened before its parts moved into the record: "
                         "its rows are the index %s, and nothing was written. Run "
                         "`python3 .daw/scripts/family_index_pr.py update-row --ticket %s "
                         "--repo-row %s --status %s`"
                         % (ticket, legacy_index(root, ticket), ticket, shlex.quote(repo),
                            shlex.quote(status)))
        if by_part(rec) and status.startswith("dropped: "):
            # `daw_split.drop` writes it: this writes a status and nothing else.
            raise Failed("a part is dropped with a destination for each criterion, and with this "
                         "its criteria would be left with nobody. Nothing was written")
        rows = [p for p in rec["parts"] if key_of(p) == repo]
        if not rows:
            raise Failed("%s has no part `%s`: its parts are %s"
                         % (ticket, repo, ", ".join(key_of(p) for p in rec["parts"])))
        if rows[0]["status"] == "done" and status in ("pending", "active"):
            raise Failed("`%s` is done in %s, and a done part does not go back to `%s`; "
                         "`dropped: <why>` is the way out" % (repo, ticket, status))
        if status == "done" and "pr" not in asked:
            # A part's branch names its own ticket, never its parent's alone.
            asked["pr"] = _merged(root, rows[0].get("ticket", ticket), rows[0]["repo"])
        return dict(rec, parts=[dict(p, status=status) if key_of(p) == repo else p
                                for p in rec["parts"]])

    rec = _rewrite(root, ticket, change, "daw: %s %s -> %s" % (ticket, repo, status))
    return rec, asked.get("pr")


def _merged(root, ticket, repo):
    """The merged pull request's number, or `Failed` naming why not."""
    import forge
    why = []
    pr = forge.merged_pr_for(repo, ticket, cwd=root, why=why)
    if pr is forge.NO_VERDICT:
        raise Failed("`done` is refused, no verdict: the forge could not say whether a pull "
                     "request naming %s merged in %s: %s"
                     % (ticket, repo, (why[0] if why else "no reason given")[:300]))
    if pr is None:
        raise Failed("`done` is refused: no merged pull request names %s in %s"
                     % (ticket, repo))
    return pr


def main_part(root, ticket, repo, status, out=None, err=None):
    """`daw part`: exit 0 once the row's status is pushed, or 2 with the reason."""
    out = out or sys.stdout
    err = err or sys.stderr
    try:
        _, pr = part(root, ticket, repo, status)
    except (Failed, Invalid) as why:
        print("daw part: %s" % why, file=err)
        return 2
    out.write("daw part: %s's part %s is `%s` on `%s`%s.\n"
              % (ticket, repo, status.strip(), BRANCH,
                 " (the forge names its merged pull request #%s)" % pr if pr else ""))
    return 0
