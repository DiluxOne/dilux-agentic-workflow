#!/usr/bin/env python3
"""Writing a validation receipt, in one place.

Six validators each had their own copy of "hash the text, write
`.daw-sessions/<prefix>-validated-<digest>`, print the path". Six copies of one
rule is how the rule drifts, and it is the shape this project keeps finding.

What is new here is the second half. The receipt is a file, and a file can be
written by anything that can write files — `printf > .daw-sessions/prd-validated-
abc123` forges one in a single shell command. The pre-write hook refuses that
path through a tool, but a shell is not a tool call with a path in it
(`docs/RATIONALE.md` decision 11 is honest that the shell is detected rather than
prevented). So the validator that writes a receipt also records THAT IT DID, in
the append-only journal the hook keeps — and the gate then asks for both. A
forged receipt with no journal line is a receipt nobody's validator wrote.

This does not make forgery impossible: both files can be written by the same
shell. It makes it take two coordinated writes instead of one, and it leaves the
second one in a record that survives deleting the state. Stated plainly rather
than implied, because a guarantee whose scope is unstated gets read as total.
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git, #236)

JOURNAL = ".daw-journal.jsonl"
SESSIONS = ".daw-sessions"


def _journal_line(record):
    """One journal line, its credentials redacted (`daw_worker.journal_line`,
    #111)."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import daw_worker
    return daw_worker.journal_line(record)


def _tiers():
    """The tiers that exist, read from the graph that defines them.

    Every validator takes `--tier` and none of them constrained it, so any string
    at all was accepted — and since the tier selects which rules run, `--tier
    QUICK-FIX` on a FEATURE's document was a way to be judged by a shorter set of
    rules and get a receipt for it. Constraining the flag is half of closing
    that; the other half is the gate comparing the receipt's tier to the state's.

    Read from the graphs rather than typed here, so a tier added there is
    accepted here without anyone remembering to: version 1 has the tiers, and
    version 2 the types (#259). Falls back, for each one that cannot be read, to
    the names it has today: a validator that cannot find the graph must still
    be able to validate a document.
    """
    rules = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "rules")
    found = set()
    for graph, known in (("transition-graph.json", ("DISCOVERY", "FEATURE", "FIX", "QUICK-FIX")),
                         ("transition-graph-2.json", tuple(RULES_TIER))):
        try:
            with open(os.path.join(rules, graph), encoding="utf-8") as fh:
                names = tuple(json.load(fh).get("tiers", {}))
        except (OSError, ValueError, AttributeError):
            names = ()
        found.update(names or known)
    return tuple(sorted(found))


# The types of version 2 of the graph, and the tier whose rules judge each.
RULES_TIER = {"FEAT": "FEATURE", "BUG": "FIX", "DOC": "FEATURE", "TASK": "FEATURE"}


def rules_tier(tier):
    """The tier whose validator rules apply to `tier` (#259): FIX's for a BUG,
    FEATURE's for a FEAT, a DOC and a TASK, its own for an old tier. Asked
    wherever a tier selects behaviour. A receipt, and every message that prints
    a command, keep the real type: the gate compares it with the state's."""
    return RULES_TIER.get(tier, tier)


TIERS = _tiers()


def now_iso():
    """The one clock every DAW record is stamped with: UTC, to the second.

    Transitions, journal records and the hooks' bookkeeping all read it, so a
    report that subtracts one record's moment from another's is subtracting
    two readings of the same clock. Explicit Z suffix: `isoformat()` would give
    +00:00, and the history's validator expects Z.
    """
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_config(key, cwd):
    got = ask.git(cwd or ".", "config", "--get", key, no=(1,), timeout=2)
    if not got.asked:
        ask.notice("who does this could not be read, so it is recorded as `unknown`", got.failure)
        return ""
    return got.line


def author(cwd=None):
    """Who the session says it is: `user.name <user.email>`, as git reports them.

    Self-declared, so it is recorded and never trusted: no rule reads it. Two
    seconds at most, and `unknown` when either half is missing or git cannot
    answer, which it says: naming the author must never cost a transition.
    """
    name = _git_config("user.name", cwd)
    email = _git_config("user.email", cwd)
    if not name or not email:
        return "unknown"
    return "%s <%s>" % (name, email)


def without_at(record):
    """The record as a repeat is compared: its moment left out.

    Every record carries the moment it was written, so comparing whole records
    would make every repeat look new — the dedupes compare what happened, not
    when.
    """
    if not isinstance(record, dict):
        return record
    return {k: v for k, v in record.items() if k != "at"}



FAMILY_MAP_NAMES = ("daw-family.md", "familia.md")


def find_family_map(start, limit=6):
    """The family map at or above `start`: `daw-family.md`, or the deprecated
    `familia.md` (still read so existing families keep working; anything that
    CREATES a map writes the new name)."""
    for name in FAMILY_MAP_NAMES:
        p = find_upward(start, name, limit)
        if p:
            return p
    return None


def family_map_in(root):
    """The family map directly inside `root`, preferring the new name."""
    for name in FAMILY_MAP_NAMES:
        p = os.path.join(root, name)
        if os.path.isfile(p):
            return p
    return None


def find_upward(start, name, limit=6):
    """The nearest `name` walking up from `start`'s directory; None past `limit` levels.

    Reports live under docs/daw/reports/, so the project root is a few levels
    up. Bounded, because an unbounded walk from /tmp finds someone else's file.
    """
    d = os.path.dirname(os.path.abspath(start))
    for _ in range(limit):
        cand = os.path.join(d, name)
        if os.path.isfile(cand):
            return cand
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    return None


def repo_root(artifact_path):
    """The repository the artifact belongs to, from its own path.

    Every phase artifact lives under `docs/daw/…`, so the segment before `docs/`
    is the root. Falls back to the working directory, which is what the
    validators did individually.
    """
    ab = os.path.abspath(artifact_path)
    for marker in (os.sep + "docs" + os.sep, os.sep + ".daw-work" + os.sep):
        idx = ab.rfind(marker)
        if idx > 0:
            return ab[:idx]
    return os.getcwd()


def digest_of(text):
    """The receipt's key: the artifact's CURRENT bytes, read as text.

    Text, not bytes, and the gate reads it the same way — the two disagreeing on
    `\\r\\n` alone made a Windows-authored report hash one way for the validator
    and another for the gate, and the refusal said "validate it again", which was
    a loop with no exit.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# ── The method version a ticket was classified under ─────────────────────────
#
# The what of a ticket used to be chosen by a project setting, which could
# change under a running ticket. It is the
# ticket's now: `transition.py` writes `what: "openspec"` on the edge out of
# CLASSIFY, and a state with no `what` is a ticket classified before that, which
# keeps the PRD path until its CLOSEOUT. This is the one place a script reads it
# from, so the validators and the gate cannot disagree about which path a ticket
# is on.
WHAT_OPENSPEC = "openspec"
WHAT_UNKNOWN = "unknown"


def what_of_state(state):
    """`openspec`, None (a legacy ticket: no `what`), or `unknown` for a state
    that is not a mapping or a `what` that is not one the method writes."""
    if not isinstance(state, dict):
        return WHAT_UNKNOWN
    what = state.get("what")
    if what is None:
        return None
    return WHAT_OPENSPEC if what == WHAT_OPENSPEC else WHAT_UNKNOWN


def ticket_what(repo):
    """The method version of the ticket in `repo`'s state, wherever
    `daw_state.state_path` says it is (the ticket's folder on its branch, the
    CLASSIFY file, or a legacy ticket's file).

    No state file is no ticket, which reads as None like a legacy ticket. A
    state that cannot be read is `unknown`, never None: a reader that cannot
    tell must not quietly pick the legacy path.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import daw_state  # same directory; the one answer to "where is the state"
    try:
        path = daw_state.state_path(repo)
    except (OSError, ValueError, ask.CouldNotAsk):
        return WHAT_UNKNOWN
    if not os.path.lexists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return what_of_state(json.load(fh))
    except (OSError, ValueError):
        return WHAT_UNKNOWN


# ── The OpenSpec change a spec names, sealed with it ─────────────────────────
#
# For a ticket with `what: openspec` the what lives in an OpenSpec change and
# the spec writes only the how. Approving the spec approves both, so the receipt
# has to name both: hashing the spec alone let the change be rewritten after
# the approval with every gate still green. `sealed_text` is the one place that
# says what a spec's receipt covers, and the validator and the gate both call
# it — two copies of "what is sealed" is how they come to disagree.
#
# It goes by what the SPEC names, never by the state or a config: a legacy
# ticket whose spec named a change keeps that change sealed.
OPENSPEC_LABEL = re.compile(r"^[ \t]*\*\*OpenSpec change:\*\*[ \t]*(.*?)[ \t]*$", re.M)
CHANGE_PATH = re.compile(r"^openspec/changes/([a-z0-9][a-z0-9-]*)/?$")
SEAL_MAX_FILES = 400
SEAL_MAX_BYTES = 2 * 1024 * 1024


class SealError(ValueError):
    """The change a spec names cannot be sealed, and this says why."""


def openspec_named(text):
    """Every value written after `**OpenSpec change:**`, backticks dropped."""
    return [m.group(1).strip().strip("`").strip() for m in OPENSPEC_LABEL.finditer(text)]


def openspec_change(text):
    """`openspec/changes/<name>` for the one change the spec names, or None.

    Raises SealError for two or more, or for a value that is not a change's
    path: a name like `../../x` never reaches the filesystem.
    """
    named = openspec_named(text)
    if not named:
        return None
    if len(named) > 1:
        raise SealError("the spec names %d OpenSpec changes; it names exactly one" % len(named))
    m = CHANGE_PATH.match(named[0])
    if not m:
        raise SealError("`%s` is not `openspec/changes/<name>` with a name of lowercase "
                        "letters, digits and hyphens" % named[0])
    return "openspec/changes/" + m.group(1)


def _inside(path, root):
    real, top = os.path.realpath(path), os.path.realpath(root)
    return real == top or real.startswith(top + os.sep)


def change_files(root, change):
    """The change's regular files as (repo-relative path, text), sorted.

    Fails closed: a missing folder, a symlink, a file that is not UTF-8, or a
    folder past the caps is a SealError, never a pass. A symlink is refused
    even when it stays inside the repository: hashing the link would leave its
    target free to change after the approval, and following it would seal a
    file that is not the change's.

    Each path is built from the change's OPEN path, `openspec/changes/<name>/…`,
    wherever the folder is now (`daw_change.change_folder`): archiving a change
    moves it and changes nothing anyone approved, so its seals hold.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import daw_change  # same directory; imported here, as it imports this one
    try:
        folder = os.path.join(root, *daw_change.change_folder(root, change).split("/"))
    except daw_change.ChangeError as why:
        raise SealError(str(why))
    if os.path.islink(folder) or not os.path.isdir(folder):
        raise SealError("%s is not a folder in this repository" % change)
    if not _inside(folder, root):
        raise SealError("%s resolves outside the repository" % change)
    out, total = [], 0
    for base, dirs, files in os.walk(folder):
        dirs.sort()
        for name in list(dirs):
            p = os.path.join(base, name)
            if os.path.islink(p):
                raise SealError("%s/%s is a symlink, which no receipt seals"
                                % (change, os.path.relpath(p, folder).replace(os.sep, "/")))
        for name in sorted(files):
            p = os.path.join(base, name)
            relp = change + "/" + os.path.relpath(p, folder).replace(os.sep, "/")
            if os.path.islink(p):
                raise SealError("%s is a symlink, which no receipt seals" % relp)
            if not os.path.isfile(p):
                continue
            total += os.path.getsize(p)
            if len(out) >= SEAL_MAX_FILES or total > SEAL_MAX_BYTES:
                raise SealError("%s holds more than %d files or %d bytes, past what a "
                                "receipt seals" % (change, SEAL_MAX_FILES, SEAL_MAX_BYTES))
            try:
                with open(p, encoding="utf-8") as fh:
                    out.append((relp, fh.read()))
            except UnicodeDecodeError:
                raise SealError("%s is not UTF-8 text, so no receipt can name it" % relp)
    return out


def sealed_text(spec_path, text, root=None):
    """What a spec's receipt hashes: its text, and the change it names.

    A spec that names no change returns its text unchanged, so its digest is the
    one it always had and receipts already on disk stay valid. One that names a
    change gets every regular file under that folder appended in sorted order,
    `relpath\\0content\\0` each: edit, add or remove one and the digest moves.
    """
    change = openspec_change(text)
    if change is None:
        return text
    root = root or repo_root(spec_path)
    return text + "".join("%s\0%s\0" % (relp, body) for relp, body in change_files(root, change))


DEFINE_RECEIPT = "prd-validated-"


def change_sealed(root, change):
    """Every file of the change, as a receipt seals it.

    DEFINE writes the what of a FEATURE as an OpenSpec change, and approving it
    approves every file in it, so every file is sealed — `relpath\\0content\\0`
    each, in sorted order, through `change_files` (the same caps, the same
    refusal of symlinks, the same fail-closed reading as `sealed_text`). Edit,
    add or remove one and the digest moves.

    The one exclusion is `*.validation.md`, the report `validate_prd.py` writes
    beside the proposal. It is written AFTER the digest is taken, so sealing it
    would make every passing run break its own receipt; it carries the report
    and never feeds a verdict.

    Every byte counts here, the TEST lines of PLAN too: this is what
    `specs-applied.json` names. The `define` receipt hashes `change_defined`.
    """
    return _sealed(change_files(root, change))


def _sealed(files):
    return "".join("%s\0%s\0" % (relp, body) for relp, body in files
                   if not relp.endswith(".validation.md"))


def change_defined(root, change):
    """What the `define` receipt of a change hashes (#210): `change_sealed` with
    the well-formed `- **TEST** <file>::<name>` lines of its scenarios left out.

    PLAN writes those lines into a change DEFINE approved already, and nothing
    else: any other edit moves this digest. A change with none hashes as
    `change_sealed` does, so receipts already on disk hold. The Spec's receipt
    seals the lines themselves (`sealed_text`)."""
    import daw_change  # same directory; imported here, as it imports this one
    out = []
    for relp, body in change_files(root, change):
        parts = relp[len(change) + 1:].split("/")
        # The files `parse_change` reads, whose lines F-SPEC-OS-03 judges.
        if (parts[0] == "specs" and parts[-1] == "spec.md"
                and not any(p.startswith(".") for p in parts)):
            body = daw_change.without_test_lines(body)
        out.append((relp, body))
    return _sealed(out)


def fix_defined(root, text, change):
    """What the `define` receipt of a FIX's RCA hashes (#211): its text, and the
    ticket's change (`change_defined`) when it has one, so approving the RCA
    approves both and an edit to either drops it. `change` is None for a FIX
    that leaves the descriptions as they are, whose RCA hashes as it always did."""
    return text if change is None else text + change_defined(root, change)


def records(journal):
    """Every record of a journal file, in order; a line that is not one is
    passed over, and a journal that cannot be read holds none."""
    try:
        with open(journal, "rb") as fh:
            raw = fh.read()
    except OSError:
        return []
    out = []
    for line in raw.splitlines():
        try:
            rec = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def define_approved(root, ticket, change):
    """The name of the receipt DEFINE left PLAN with for this change, or None.

    The last `prd-validated-*` of `change` the ticket's journal witnesses before
    its last DEFINE → PLAN edge (or the last one, when it has no such edge). By
    the journal and not by the receipts on disk: validating the change again
    from PLAN writes one more, and approves nothing."""
    found, approved, left = None, None, False
    for rec in records(location(root)[1]):
        if (rec.get("record") == "receipt" and rec.get("openspec") == change
                and str(rec.get("name")).startswith(DEFINE_RECEIPT)):
            found = rec["name"]
        elif (not rec.get("record") and rec.get("ticket") == ticket
                and (rec.get("from"), rec.get("to")) == ("DEFINE", "PLAN")):
            approved, left = found, True
    return approved if left else found


def _state_module():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import daw_state
    return daw_state


def location(root, ticket=None):
    """(receipts folder, journal, ticket or None) where a receipt of this checkout is written.

    A ticket's own folder (`daw/tickets/<ID>/receipts/` and its
    `journal.jsonl`, #103) when the checkout is on a ticket; for a record
    `transition.py` writes on leaving CLASSIFY (`ticket` named), whenever no
    legacy ticket is open; today's `.daw-sessions/` and
    `.daw-journal.jsonl` otherwise (legacy, CLASSIFY, IDLE).
    """
    ds = _state_module()
    if ticket:
        proof = ticket if ds.record_in_folder(root, ticket) else None
    else:
        proof = ds.proof_ticket(root)
    return ds.receipts_dir(root, proof), ds.ticket_journal_path(root, proof), proof


def witness(root, name, extra=None):
    """Record in the journal that a DAW helper wrote `name` (the recorded
    config of #100), as `write` does for a receipt: the ticket's journal when
    `extra` names a ticket whose proof is its folder. Best effort: an
    unwritten line costs the witness, and the gate then refuses."""
    record = dict(extra or {})
    record.update({"record": "receipt", "name": name, "file": name, "at": now_iso()})
    _, journal, _ = location(root, record.get("ticket"))
    try:
        os.makedirs(os.path.dirname(journal), exist_ok=True)
        with open(journal, "a", encoding="utf-8") as fh:
            fh.write(_journal_line(record) + "\n")
    except OSError:
        pass


# Check mode (#105). `daw verify` asks every validator what receipt it WOULD
# write for the committed artifact, and compares that with the receipt the
# ticket carries. Set by a validator's `--check`, in its own process only:
# `shown` then writes nothing (no receipt, no journal line) and says what it
# computed instead.
CHECK = False


def compute(artifact_path, prefix, text, tier=None, asof=None, openspec=None, root=None,
            facts=None, tests=None, depends=None, levels=None):
    """The receipt `write` would write, as `(name, body)`, writing nothing.

    `body` is every line but `at:`, the moment, which only a write has: the
    filename the receipt names, then `tier:`, `asof:` and `openspec:` when
    given, `facts:` (#152: how many facts and assumptions a Spec states, or
    `none`), `tests:` (#210: how many scenarios of the change name their
    test), `depends:` (#118: how many blocks of a Spec declare what they
    depend on) and `levels:` (#251: how many tests of a Spec say their level)
    when given. `write` writes exactly this, so a receipt and its
    recomputation cannot disagree on anything but the moment."""
    name = "%s-validated-%s" % (prefix, digest_of(text))
    filename = os.path.basename(os.path.abspath(artifact_path))
    body = filename + "\n"
    if tier:
        body += "tier: %s\n" % tier
    if asof:
        body += "asof: %s\n" % asof
    if openspec:
        body += "openspec: %s\n" % openspec
    if facts is not None:
        body += "facts: %s\n" % facts
    if tests is not None:
        body += "tests: %s\n" % tests
    if depends is not None:
        body += "depends: %s\n" % depends
    if levels is not None:
        body += "levels: %s\n" % levels
    return name, body


def shown(*args, **kwargs):
    """`write`, and the receipt's place as a person reads it: relative to the
    repository, `daw/tickets/<ID>/receipts/<name>` on a ticket's branch,
    `.daw-sessions/<name>` otherwise. What the validators print.

    Under `CHECK`, nothing is written and the place is where it would be."""
    root = kwargs.get("root") or repo_root(args[0])
    name = compute(*args, **kwargs)[0] if CHECK else write(*args, **kwargs)
    folder, _, _ = location(root)
    return os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")


def receipt_line(*args, **kwargs):
    """The line a validator prints for its receipt: `Receipt: <path>`, after
    writing it; under `CHECK`, `Receipt (check): <path>` and one machine line,
    `Receipt-check: {"name", "file", "tier", "asof", "openspec", "facts",
    "tests", "depends", "levels"}`, the receipt it would have written, which `daw verify`
    reads."""
    path = shown(*args, **kwargs)
    if not CHECK:
        return "Receipt: " + path
    name, body = compute(*args, **kwargs)
    fields = {"name": name, "file": body.splitlines()[0], "tier": None, "asof": None,
              "openspec": None, "facts": None, "tests": None, "depends": None,
              "levels": None}
    for line in body.splitlines()[1:]:
        key, _, value = line.partition(": ")
        fields[key] = value
    return "Receipt (check): %s\nReceipt-check: %s" % (path, json.dumps(fields, sort_keys=True))


def write(artifact_path, prefix, text, tier=None, asof=None, openspec=None, root=None,
          facts=None, tests=None, depends=None, levels=None):
    """Write the receipt for `artifact_path` and record having written it.

    Returns the receipt's name, so the caller can print it.

    The receipt records WHICH RULES the document was judged under. Every
    validator takes `--tier`, and the tier decides which rules run: the same
    bytes that FAIL as a FEATURE PASS as a QUICK-FIX. Nothing recorded which one
    had been asked for, and the receipt's name is a digest of the content alone,
    so the two runs produced byte-identical receipts. Anyone could validate a
    FEATURE's PRD under QUICK-FIX rules, and the gate — which knows the state's
    tier perfectly well — had nothing to compare it to.

    A receipt with no tier line is one written before this existed, and it is
    still honoured; the gate only refuses a tier that is present and wrong.

    `asof` is the same argument for a different variable: the CLOCK. SAST
    suppressions expire, `validate_sast.py --today` lets the caller say which
    day to age them against, and nothing recorded the answer — so a report whose
    suppressions lapsed months ago passed under `--today 2025-02-01` and left a
    receipt indistinguishable from one earned this morning. Recorded here, the
    gate can ask; unrecorded, there was nothing to ask.
    """
    root = root or repo_root(artifact_path)
    name, body = compute(artifact_path, prefix, text, tier, asof, openspec, root, facts, tests,
                         depends, levels)
    # Where: the ticket's folder on a ticket's branch, so the receipt is
    # committed with the ticket and a clone reads it (#103); `.daw-sessions/`
    # for a legacy ticket and outside a ticket, as before.
    sess, journal, ticket = location(root)
    os.makedirs(sess, exist_ok=True)
    filename = os.path.basename(os.path.abspath(artifact_path))
    at = now_iso()
    with open(os.path.join(sess, name), "w", encoding="utf-8") as fh:
        fh.write(body)
        # The moment it was written: read by people and by `daw report`,
        # never by a gate, which judges a receipt by its bytes (and SAST's
        # by its `asof`).
        if ticket:
            fh.write("at: %s\n" % at)
    # Best effort, like every other write to the journal: a record that cannot be
    # kept must not stop a validation that passed. It costs the extra guarantee,
    # not the run.
    try:
        record = {"record": "receipt", "name": name, "file": filename}
        if ticket:
            record["ticket"] = ticket
        if tier:
            record["tier"] = tier
        if asof:
            record["asof"] = asof
        if openspec:
            record["openspec"] = openspec
        if facts is not None:
            record["facts"] = str(facts)
        if tests is not None:
            record["tests"] = str(tests)
        if depends is not None:
            record["depends"] = str(depends)
        if levels is not None:
            record["levels"] = str(levels)
        record["at"] = at
        line = _journal_line(record)
        os.makedirs(os.path.dirname(journal), exist_ok=True)
        with open(journal, "a+", encoding="utf-8") as fh:
            # Re-validating unchanged bytes is legitimate and common — the same
            # digest, the same record. Twice in a row is noise the audit then
            # has to explain (measured: lines 48/49 of a live journal, identical
            # and consecutive, one validator run). Skip only the exact repeat of
            # the LAST line: a later re-validation after other records is a real
            # event and stays. Compared without `at`: a repeat differs from
            # the last line only in its moment, and that is still a repeat.
            fh.seek(0)
            tail = ""
            for tail in fh:
                pass
            try:
                last = json.loads(tail) if tail.strip() else None
            except ValueError:
                last = None
            # Like with like: the last line was written redacted (#111), so
            # the record is compared as it would be written, not as held.
            if without_at(last) != without_at(json.loads(line)):
                fh.write(line + "\n")
    except OSError:
        pass
    return name


# ── A Spec approved before a rule existed (#152, #210, #118, #251) ───────────
#
# Since #152 the `spec` receipt carries `facts: <n>|none`, and since #210 the
# one of a FEATURE with `specs: "daw"` carries `tests: <n>`; `depends: <n>` is
# #118's, and `levels: <n>` #251's, only where the project declares its test
# levels. A ticket whose receipts hold a `spec` receipt and none with the line
# was approved before that update: its Spec is held to the rules it was approved
# under, and the gates of that line do not apply to it. A ticket with no `spec`
# receipt is new.

SPEC_RECEIPT = "spec-validated-"


def approved_before_facts(root, ticket=None, filename=None):
    return approved_before("facts:", root, ticket, filename)


def approved_before_tests(root, ticket=None, filename=None, folder=None):
    return approved_before("tests:", root, ticket, filename, folder)


def approved_before_depends(root, filename):
    return approved_before("depends:", root, filename=filename)


def approved_before_levels(root, filename):
    """Before #251, or before the project declared its `tests.levels`."""
    return approved_before("levels:", root, filename=filename)


def approved_before(line, root, ticket=None, filename=None, folder=None):
    """True when the receipts folder of this checkout holds a `spec` receipt
    for this Spec and none of them carries a `line` (`facts:`, `tests:`, `depends:`,
    `levels:`).

    `filename` (`spec-<ticket>.md` or `fix-<ticket>.md`) narrows a shared
    folder (`.daw-sessions/`) to this Spec's receipts; with only `ticket`,
    either name counts. `folder` is where the receipts of a ticket that is not
    this checkout's own are (#212). A receipt that cannot be read counts as new: the
    newer rules are the safe side to be wrong on."""
    if ticket and not folder:
        ds = _state_module()
        folder = ds.receipts_dir(root, ds.proof_ticket_for(root, ticket))
    folder = folder or location(root)[0]
    names = ({filename} if filename else
             {"spec-%s.md" % ticket, "fix-%s.md" % ticket} if ticket else None)
    try:
        listed = sorted(os.listdir(folder))
    except OSError:
        return False
    found = False
    for entry in listed:
        if not entry.startswith(SPEC_RECEIPT):
            continue
        try:
            with open(os.path.join(folder, entry), encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except (OSError, UnicodeDecodeError):
            return False
        if not lines or (names is not None and lines[0] not in names):
            continue
        if any(ln.startswith(line) for ln in lines[1:]):
            return False
        found = True
    return found
