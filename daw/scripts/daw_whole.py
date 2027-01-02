#!/usr/bin/env python3
"""`daw whole`: a split ticket's PRD, asked of its parts together (#157).

VERIFY checks a part against its own criteria, on its own branch. Once every
part is merged, `daw whole <ID>` runs the test of each criterion of this
repository's parts on the default branch, and writes what came of it in the
record: a row of `## Whole` for each and, when every criterion of the ticket has
one that is `met`, this repository's or another's, `Closed`. Beside them it runs the
test of the whole flow (`Flow`), the one that no part's own criteria ask for, in the
repository of the part that carries it, and its row, `flow`, is held to the same. The
criteria that are not met go to one more part (`reopen`), at most twice in a ticket's
life; after that the record says `Stopped` and the ticket is parked, which waits for a
person. `--close` runs no test: it asks the forge what merged and closes from the rows
already there, or says what keeps the ticket open. Until `Closed`, `unchecked` is
what the gate, the walk and `daw run` say of it.

Three ends, never two. Every criterion here is met (exit 0); one is not, and it
is recorded (exit 1); or something could not be looked at, and then nothing is
written (exit 2): a refusal, or `NoVerdict`, a question nobody answered, which
never reads as met nor as failed.

- **Where.** This checkout, at the commit the forge has at the tip of the
  default branch, with nothing edited, and the merge of each part in it.
- **Which test.** The `- **TEST** <file>::<name>` line of the criterion's
  scenario in the OpenSpec change of its part, open or archived. A criterion
  with none is `not met: missing`, never passed over. The flow's is the record's.
- **How it runs.** Each test once and alone (`result_of`), with `tests.local` or
  the command of the level its part's Spec marks it with.
- **What keeps the parent open** is `standing`'s to say, and nobody else's.
- **The write, then the park** (`_park`), from a worktree that is not this checkout. The
  record is written by then, so a park that could not be made is said and undoes nothing.

The record's format, its checks and its one write are `daw_tickets`'. What a test
prints is for the terminal, and never goes in the record, which every clone reads.

Standard library only, like every script the hooks run.
"""
import os
import re
import shlex
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git, #236)
import daw_change  # noqa: E402
import daw_config  # noqa: E402
import daw_levels  # noqa: E402
import daw_park  # noqa: E402
import daw_receipt  # noqa: E402
import daw_tests  # noqa: E402
import daw_tickets  # noqa: E402
import forge  # noqa: E402
from daw_tickets import FLOW, MET, NOT_MET, NO_TEST, Failed, Invalid  # noqa: E402


class NoVerdict(Failed):
    """A question nobody could answer, so there is nothing to write."""


# ── What keeps the parent open ───────────────────────────────────────────────

def _number(criterion):
    """What a row is sorted and looked up by: the number of its criterion. The flow has
    none, and comes after them all."""
    return float("inf") if criterion == FLOW else int(criterion.split("-")[1])


def _alive(rec):
    """The parts that were not dropped."""
    return [p for p in rec["parts"] if not daw_tickets.is_dropped(p)]


def _carrier(rec):
    """The part that carries the test of the whole flow, or None in a record with none."""
    flow = rec.get("flow")
    return next(p for p in rec["parts"] if p["part"] == flow["part"]) if flow else None


def _asked_of(rec):
    """`[(what, the repository that answers it)]`: each criterion of a part that was not
    dropped, and the whole flow."""
    out = [(name, part["repo"]) for part in _alive(rec) for name in part["criteria"]]
    return out + ([(FLOW, _carrier(rec)["repo"])] if rec.get("flow") else [])


def standing(rec, merges):
    """What keeps the parent of the record by part `rec` from closing, as
    `[{"kind", "what", "repo", "text"}]`; empty when it may close. `merges` is
    `{part letter: [the number of each of its merges]}`. Pure. Whoever calls it
    prints `text` as it is, whatever the kind:

    - `missing`: a criterion, or the whole flow (`what` is `flow` then), with no result
      from the repository of its part;
    - `old`: one whose result was there before a merge of `merges`, whichever part
      it is of. Said before `not-met`: it is no answer about the code of today;
    - `not-met`: a criterion whose result says so;
    - `stopped`: why no more parts open for those, with no repository. It explains
      the others and is never there without one.

    Only the merges given count, so for who did not ask the forge nothing is old.
    """
    rows = {(_number(r["criterion"]), r["repo"].lower()): r for r in rec.get("whole") or []}
    out = []
    for name, repo in _asked_of(rec):
        row = rows.get((_number(name), repo.lower()))
        later = row and ["%s#%d" % (letter, number) for letter in sorted(merges)
                         for number in merges[letter]
                         if number not in row["merges"].get(letter, ())]
        if row is None:
            kind, text = "missing", ("%s has no result from %s yet: run `daw whole %s` there"
                                     % (name, repo, rec["id"]))
        elif later:
            kind, text = "old", ("%s was checked in %s before %s merged: run `daw whole %s` there "
                                 "again" % (name, repo, ", ".join(later), rec["id"]))
        elif row["result"] != MET:
            kind, text = "not-met", "%s is not met in %s: %s (%s)" % (
                name, repo, row["result"][len(NOT_MET):], row["test"])
        else:
            continue
        out.append({"kind": kind, "what": name, "repo": repo, "text": text})
    if out and rec.get("stopped"):
        out.append({"kind": "stopped", "what": rec["id"], "repo": None,
                    "text": "%s is stopped: %s" % (rec["id"], rec["stopped"])})
    return out


def unchecked(rec, merges=None, unmerged=()):
    """What is said of the record by part `rec` once its parts are over and nobody
    closed it: what is missing, one line each, and the commands. None for any other,
    and for one whose parts were all dropped, which has nothing to check. Pure.
    `merges` is `standing`'s, and a gate, which asks no forge, has none to give;
    `unmerged` is what to say of each part the forge has no merge of."""
    if rec.get("closed") or daw_tickets.open_parts(rec) or not _alive(rec):
        return None
    left = standing(rec, merges or {})
    said = list(unmerged) + [what["text"] for what in left]
    repos = sorted({what["repo"] for what in left if what["repo"]})
    command = "python3 .daw/scripts/daw.py whole %s" % rec["id"]
    return "%s is merged, not checked yet:\n%s\n%s`%s --close` closes it from what is recorded." % (
        rec["id"],
        "\n".join("- " + text for text in said or ["every criterion recorded is met, and it is not "
                                                   "closed"]),
        "`%s`, in %s, checks it. " % (command, ", ".join(repos)) if repos else "", command)


# ── What is not met opens one more part ──────────────────────────────────────

def reopen(rec, failed, commit):
    """`(the record, the letter of its new part or None)`: the criteria of `failed`,
    `{criterion: why}`, leave the parts that have them for one new part, `active`, in
    their repository and waiting on nobody, with the reason `daw notes` prints. When the
    flow failed alone, they are those of the part that carries it. The new part is the
    last to merge now, so it carries the flow from then on, unless its test is in another
    repository. None, with no part and `stopped` saying why, when the check opened two
    already or no letter is left. Pure: `rec` stays as it is."""
    last, was = max(p["part"] for p in rec["parts"]), rec.get("opened") or []
    flow, carrier = rec.get("flow"), _carrier(rec)
    names = sorted(set(failed) - {FLOW} or carrier["criteria"], key=_number)
    why = "not met with the parts together at %s: %s" % (
        commit[:12], "; ".join("%s %s" % (name, failed[name])
                               for name in sorted(failed, key=_number)))
    if len(was) >= daw_tickets.OPENED_MAX:
        return dict(rec, stopped="the check opened %d parts already (%s), and no more: %s"
                    % (len(was), ", ".join(was), why)), None
    if last == "z":
        return dict(rec, stopped="no letter is left after `z`: %s" % why), None
    letter = chr(ord(last) + 1)
    repo = next(p["repo"] for p in rec["parts"] if set(p["criteria"]) & set(names))
    parts = [dict(p, criteria=[c for c in p["criteria"] if c not in names])
             for p in rec["parts"]]
    parts.append({"part": letter, "repo": repo, "ticket": rec["id"] + letter, "criteria": names,
                  "depends": [], "status": "active"})
    new = dict(rec, parts=parts, opened=was + [letter], reasons=(rec.get("reasons") or []) + [
        {"about": letter, "reason": why, "by": "daw whole"}])
    if flow and carrier["repo"].lower() == repo.lower():
        new["flow"] = dict(flow, part=letter)
    return new, letter


# ── What came of one test ────────────────────────────────────────────────────

_COLOUR = re.compile(r"\x1b\[[0-9;]{0,20}m")
MAX_LINE = 400                  # a summary is short: a longer line is not read
# The last line of pytest: `1 passed, 2 skipped in 0.01s`.
_PYTEST = re.compile(r"^=* ?(no tests ran|\d+ [a-z ]{1,40}(?:, \d+ [a-z ]{1,40})*) in [0-9.]+s\b")
_UNITTEST = re.compile(r"^Ran (\d+) tests? in ")
_UNITTEST_SKIPS = re.compile(r"^(?:OK|NO TESTS RAN) \(.{0,200}?\bskipped=(\d+)")
_GO = re.compile(r"^(?:ok\s+\S+\s+(?:\(cached\)|[0-9.]+s)|\?\s+\S+\s+\[no test files\])")
_GO_NONE = re.compile(r"\[no tests? (?:to run|files)\]")
_GO_ONE = re.compile(r"^--- (PASS|FAIL|SKIP): ")
# Jest's `Tests:  1 skipped, 1 total`, and vitest's `Tests  1 skipped (1)`.
_JEST = re.compile(r"^Tests:?\s+(?=\d|no tests)")
_JEST_NONE = re.compile(r"^No (?:tests|test files) found, exiting with code 0")
_COUNT = re.compile(r"(\d+) ([a-z ]{1,40})")
_NOT_RUN = {"skipped", "deselected", "warning", "warnings", "todo", "pending", "total"}


def _counted(pairs):
    """`(how many ran, how many were skipped)` of `[(number, its word)]`."""
    pairs = [(int(n), words.split()[-1]) for n, words in pairs if words.split()]
    return (sum(n for n, word in pairs if word not in _NOT_RUN),
            sum(n for n, word in pairs if word == "skipped"))


def _nothing_passed(output):
    """Why an exit 0 shows nothing, `skipped` or `nothing ran`, when every summary
    in `output` that is known here (pytest, unittest, go, jest and vitest) says
    that no test ran; else None, and the exit code is the word."""
    known, ran, skipped, go, packages = False, 0, 0, [], 0
    for line in output.splitlines():
        line = _COLOUR.sub("", line[:MAX_LINE]).strip()
        pytest, unittest = _PYTEST.match(line), _UNITTEST.match(line)
        skips, one = _UNITTEST_SKIPS.match(line), _GO_ONE.match(line)
        if pytest or _JEST.match(line):
            more = _counted(_COUNT.findall(pytest.group(1) if pytest else line))
            ran, skipped = ran + more[0], skipped + more[1]
        elif unittest:
            ran += int(unittest.group(1))
        elif skips:
            skipped += int(skips.group(1))
            ran -= min(ran, int(skips.group(1)))
        elif one:
            go.append(one.group(1))
        elif _GO.match(line):
            packages += not _GO_NONE.search(line)
        elif not _JEST_NONE.match(line):
            continue
        known = True
    # Verbose, go names each test: a package where all were skipped is `ok` too.
    if go and set(go) == {"SKIP"}:
        skipped += len(go)
    else:
        ran += packages + len(go)
    if not known or ran:
        return None
    return "skipped" if skipped else "nothing ran"


def result_of(root, local, test):
    """`(result, tail)` of the test `path::name`, run once and alone with the
    settings `local` (`tests.local`, or a level's). `result` is `met`, or `not
    met: ` and why: `missing` or `skipped` in the source, with nothing run;
    `timed out`; `nothing ran`, which an exit 0 may hide; `failed`, for any
    other exit. `tail` is what to show a person, and never goes in the record.
    Raises `NoVerdict` when the test's file cannot be read or the command
    cannot start."""
    what, why = daw_tests.looked_up(root, test)
    if what == daw_tests.UNREAD:
        raise NoVerdict("%s %s" % (test, why))
    if what in (daw_tests.OUTSIDE, daw_tests.MISSING):
        return NOT_MET + "missing", why
    if what == daw_tests.SKIPPED:
        return NOT_MET + "skipped", why
    try:
        got = daw_tests.run(root, local, daw_tests.selection(
            root, {"tests": [test], "files": []}, local))
    except (daw_tests.Refused, ValueError, OSError) as exc:
        raise NoVerdict("%s could not be run with `%s`: %s" % (test, local["command"], exc))
    if "skipped" in got:
        raise NoVerdict("%s could not be run: %s" % (test, got["skipped"]))
    if got.get("timeout"):
        return NOT_MET + "timed out", got["output"]
    why = {0: _nothing_passed(got["output"]), 5: "nothing ran"}.get(got["exit_code"], "failed")
    return (NOT_MET + why if why else MET), daw_tests._tail(got["output"])


# ── What is looked at before a test runs ─────────────────────────────────────

def _record(root, ticket):
    """The record by part of `ticket`, fetched now."""
    if daw_tickets.PART_ID.match(ticket or ""):
        raise Failed("%s is a part, and VERIFY checks it on its own branch: name its ticket, %s"
                     % (ticket, ticket[:-1]))
    if not daw_tickets._ID.match(ticket or ""):
        raise Failed("`%s` is not a ticket ID (FEAT-, FIX-, DOC- or TASK- and a number)" % ticket)
    remote, ref = daw_tickets.registry(root)
    rec = daw_tickets.load(root, ticket, ref) if daw_tickets.fetch(root, remote, ref) else None
    if rec is None:
        raise Failed("%s has no record on `%s`" % (ticket, daw_tickets.BRANCH))
    if not daw_tickets.by_part(rec):
        raise Failed("%s is not split by part, and this looks at parts together" % ticket)
    return rec


def _over(rec):
    """Refuse a ticket with a part open."""
    still = daw_tickets.open_parts(rec)
    if still:
        raise Failed("the parts of %s are not over (%s). Once one is merged, `daw part %s %s "
                     "--status done` says so; `family_next.py %s` says what is next"
                     % (rec["id"], ", ".join("`%s` is %s" % (p["part"], p["status"])
                                             for p in still), rec["id"], still[0]["part"],
                        rec["id"]))


def _here(root, rec):
    """`(this repository's slug, its parts that were not dropped)`, once no part of
    the ticket is open."""
    why = []
    slug = forge.slug_of(root, why)
    if slug is None:
        raise NoVerdict("which repository this is on its forge is not known: %s"
                        % (why[0] if why else "its origin names none DAW knows"))
    mine = [p for p in _alive(rec) if p["repo"].lower() == slug.lower()]
    if not mine:
        raise Failed("%s has no part in %s: its parts are in %s" % (
            rec["id"], slug, ", ".join(sorted({p["repo"] for p in _alive(rec)})) or "none"))
    _over(rec)
    return slug, mine


def _at_the_tip(root, slug):
    """`(the commit checked out, the default branch)`, once it is the tip the forge
    names and nothing is edited over it."""
    why = []
    tip = forge.head_at_default(slug, cwd=root, why=why)
    if tip is forge.NO_VERDICT:
        raise NoVerdict("the forge could not say where the default branch of %s is: %s"
                        % (slug, why[0] if why else "no reason given"))
    head, branch = ask.head(root), tip["branch"]
    if head != tip["sha"]:
        raise Failed("this checkout is at %s, and `%s` of %s is at %s on the forge. Bring it "
                     "there: `git fetch origin && git checkout %s && git merge --ff-only %s`"
                     % ((head or "no commit")[:12], branch, slug, tip["sha"][:12],
                        shlex.quote(branch), shlex.quote("origin/" + branch)))
    # Named, or the person's own settings could hide a file from the answer.
    edited = ask.git(root, "status", "--porcelain", "--untracked-files=normal",
                     "--ignore-submodules=none").must().splitlines()
    if edited:
        raise Failed("this checkout has edits `%s` does not (%s%s): commit them on a branch of "
                     "their own, or `git stash --include-untracked`"
                     % (branch, ", ".join(line.strip().split(" ", 1)[-1].strip()
                                          for line in edited[:5]),
                        ", and %d more" % (len(edited) - 5) if len(edited) > 5 else ""))
    return head, branch


def asked(root, rec):
    """What the forge says merged of each part of `rec` that was not dropped, in its
    own repository: `({letter: forge.merges_of}, [what to say of each with none])`."""
    out, without = {}, []
    for part in _alive(rec):
        why = []
        got = forge.merges_of(part["repo"], part["ticket"], cwd=root, why=why)
        if got is forge.NO_VERDICT:
            raise NoVerdict("the forge could not say what merged for %s in %s: %s"
                            % (part["ticket"], part["repo"], why[0] if why else "no reason given"))
        if not got:
            without.append("no merged pull request names %s in %s, so its code is not there"
                           % (part["ticket"], part["repo"]))
        out[part["part"]] = got
    return out, without


def _merges(root, rec):
    """`asked`'s merges, and a refusal when a part has none."""
    merges, without = asked(root, rec)
    if without:
        raise Failed("; ".join(without))
    return merges


def numbers_of(merges):
    """`asked`'s merges as `standing` takes them and a row of `## Whole` keeps them."""
    return {letter: [merge["number"] for merge in of] for letter, of in merges.items()}


def _on_the_branch(root, part, merges, branch):
    """Refuse a part none of whose `merges` is in the commit checked out, the tip
    of `branch`: it was merged into another one."""
    for merge in merges:
        if ask.has_commit(root, merge["commit"]) and ask.git(
                root, "merge-base", "--is-ancestor", merge["commit"], "HEAD", no=(1,)).yes:
            return
    numbers = ", ".join("#%d" % merge["number"] for merge in merges)
    # With its history cut short, a clone cannot tell what it lacks from what is not there.
    if ask.git(root, "rev-parse", "--is-shallow-repository").line != "false":
        raise NoVerdict("this clone is shallow, and the merge of %s (%s) is not in what it has: "
                        "`git fetch --unshallow`" % (part["ticket"], numbers))
    raise Failed("%s merged (%s), and not into `%s`: none of its merges is in the commit checked "
                 "out" % (part["ticket"], numbers, branch))


# ── The test of each criterion ───────────────────────────────────────────────

def _tests_named(root, part):
    """`{the criterion's number: its tests}` of the OpenSpec change of `part`, by the
    TEST lines of its scenarios. None of a part with no change: one whose files are
    all documentation owes none (#258)."""
    out = {}
    try:
        change = daw_change.find_change(root, part["ticket"])
        found = daw_change.parse_change(root, change)["requirements"] if change else []
    except (daw_change.ChangeError, OSError, UnicodeDecodeError) as why:
        raise NoVerdict("the OpenSpec change of %s cannot be read, so the tests of its criteria "
                        "are not known: %s" % (part["ticket"], why))
    for requirement in found:
        for scenario in requirement["scenarios"]:
            if scenario["id"]:
                out.setdefault(_number(scenario["id"]), set()).update(
                    "%s::%s" % (t["file"], t["name"]) for t in scenario["tests"] if t["file"])
    return out


def _level_of(root, part, test):
    """The level the Spec of `part`, or its fix-plan, marks `test` with, or None."""
    file, _, name = test.partition("::")
    for kind in ("spec-%s.md", "fix-%s.md"):
        path = os.path.join(root, daw_tests.SPECS, kind % part["ticket"])
        if not os.path.lexists(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError) as why:
            raise NoVerdict("%s cannot be read, so the level of %s is not known: %s"
                            % (os.path.relpath(path, root), test, why))
        files = {block["number"]: block["files"] for block in daw_tests.blocks(text)}
        for said in daw_levels.tests_of(text):
            # Named whole, or by its name in a block that lists its file.
            whole = (said["file"], said["test"].partition("::")[2]) == (file, name)
            bare = said["test"] == name and file in files.get(said["block"], ())
            if (whole or bare) and len(said["levels"]) == 1:
                return said["levels"][0]
    return None


def _planned(root, parts, flow):
    """`[(the criterion, its test or None, the settings it runs with)]` of `parts`,
    in the order of the criteria, and last that of `flow` when one of them carries it."""
    try:
        local, levels = daw_tests.settings(root), daw_levels.settings(root)
    except daw_config.Invalid as why:
        raise NoVerdict("%s cannot be read: %s" % (daw_config.CONFIG, why))
    if local is None:
        raise NoVerdict("`tests.local.command` is not set in %s, so DAW has no command to run a "
                        "test with. Run /daw-init to propose one, or set it by hand"
                        % daw_config.CONFIG)

    def how(test, *marks):
        """The settings of the level the first of the parts `marks` to mark `test` says."""
        found = (_level_of(root, part, test) for part in marks) if test and levels else ()
        level = next(filter(None, found), None)
        return daw_tests._settings_at(local, levels.get(level) or {}) if level else local

    out = []
    for part in parts:
        named = _tests_named(root, part)
        for criterion in part["criteria"]:
            tests = sorted(named.get(_number(criterion), ()))
            if len(tests) > 1:
                raise NoVerdict("%s names %d tests in the change of %s (%s), and a criterion has "
                                "one" % (criterion, len(tests), part["ticket"], ", ".join(tests)))
            test = tests[0] if tests else None
            if test and daw_tickets.cell_problem(test):
                raise NoVerdict("the test of %s, `%s`, cannot be written in the record: it %s"
                                % (criterion, test, daw_tickets.cell_problem(test)))
            out.append((criterion, test, how(test, part)))
    if flow and flow["part"] in [part["part"] for part in parts]:
        # Who took the flow over may not mark its test again: then who marked it last says.
        out.append((FLOW, flow["test"], how(flow["test"], *sorted(
            parts, key=lambda p: (p["part"] == flow["part"], p["part"]), reverse=True))))
    return sorted(out, key=lambda planned: _number(planned[0]))


# ── `daw whole <ID>` ─────────────────────────────────────────────────────────

def _shape(rec):
    """What of the rows the answer rests on, and the flow."""
    return rec.get("flow"), [(p["part"], p["repo"], p["criteria"], p["depends"], p["status"])
                             for p in rec["parts"]]


def _still(now, rec, meanwhile):
    """Refuse `now`, the record a write lands on, when it is no longer `rec`, the one
    that was looked at: another run closed it `meanwhile`, or its parts moved."""
    if now.get("closed"):
        raise Failed("%s was closed by another run while %s (%s), and it stays as that one left it"
                     % (rec["id"], meanwhile, now["closed"]))
    if not daw_tickets.by_part(now) or _shape(now) != _shape(rec):
        raise Failed("its parts changed on `%s` while %s, so this answer is of a record that is no "
                     "more. Run it again" % (daw_tickets.BRANCH, meanwhile))


def _write(root, rec, rows, mine, numbers, commit):
    """Put `rows`, of the code at `commit`, in the record, in place of those of this
    repository's parts `mine`. What is not met opens one more part, or says `stopped`,
    which goes once nothing is; and the record is closed when nothing stands, whatever
    repository each row is of. `(the record written, the letter opened or None)`.
    Refused when it is no longer the one that was looked at."""
    here = {p["repo"].lower() for p in mine}
    answered = {_number(row["criterion"]) for row in rows}
    asked = {_number(name) for name, _ in _asked_of(rec)}
    failed = {row["criterion"]: "%s (%s)" % (row["result"][len(NOT_MET):], row["test"])
              for row in rows if row["result"] != MET}
    criteria = [row["criterion"] for row in rows if row["criterion"] != FLOW]
    opened = []

    def change(now):
        _still(now, rec, "the tests ran")
        kept = [row for row in now.get("whole") or [] if row["repo"].lower() not in here
                and _number(row["criterion"]) in asked - answered]
        new = dict(now, whole=sorted(kept + rows, key=lambda row: _number(row["criterion"])))
        if failed:
            # Asked again on each tip: a push that lost its race opens it on the new one.
            new, letter = reopen(new, failed, commit)
            opened[:] = [letter]
        elif all(row["result"] == MET for row in new["whole"]):
            new.pop("stopped", None)
        if not standing(new, numbers):
            new["closed"] = daw_receipt.now_iso()
        return new

    written = daw_tickets._rewrite(root, rec["id"], change, "daw: %s whole: %d of %d criteria met"
                                   % (rec["id"], len([c for c in criteria if c not in failed]),
                                      len(criteria)))
    return written, opened[0] if opened else None


def _park(root, rec):
    """Park the ticket of `rec`, which is stopped: `(what to say, None)`, or `(None,
    why it could not be)`. Never raises: the record is written by now."""
    try:
        made, said = daw_park.park_apart(root, rec["id"], "gate-limit", rec["stopped"])
    except daw_park.Refused as why:
        return None, str(why).rstrip(".")
    return ("%s is parked with `gate-limit`" % rec["id"] if made
            else "%s was parked already: %s" % (rec["id"], said)), None


def close_recorded(root, ticket):
    """Close `ticket` from the rows its record has, and run nothing.
    `{"rec", "now": whether this is what closed it}`. Raises `Failed` with every
    text of `standing`, or the reason it cannot be asked; nothing is written then."""
    root = os.path.abspath(root)
    rec = _record(root, ticket)
    if rec["closed"]:
        return {"rec": rec, "now": False}
    _over(rec)
    if not _alive(rec):
        raise Failed("every part of %s was dropped, so there is nothing to check together and "
                     "nothing to close: what ends it is `abandon: its parts are over`" % ticket)
    numbers = numbers_of(_merges(root, rec))

    def change(now):
        _still(now, rec, "the forge was asked")
        left = standing(now, numbers)
        if left:
            raise Failed("%s stays open:\n%s" % (ticket, "\n".join("- " + what["text"]
                                                                   for what in left)))
        new = dict(now, closed=daw_receipt.now_iso())
        new.pop("stopped", None)         # what it was about is met, or was dropped since
        return new

    return {"rec": daw_tickets._rewrite(root, ticket, change, "daw: %s whole: closed" % ticket),
            "now": True}


def whole(root, ticket):
    """Look at `ticket` with its parts together, and write what was found.
    `{"rec", "ran": [(the row, its tail)], "slug", "branch", "commit", "opened",
    "standing", "parked"}`: `opened` is the letter of the part it opened, or None, and
    `parked` what `_park` says when it could open none, or None; only `rec` for one
    that was closed before, where nothing runs. Raises `Failed`, `NoVerdict` or
    `Invalid` with the reason, and nothing is written then."""
    root = os.path.abspath(root)
    rec = _record(root, ticket)
    if rec["closed"]:
        return {"rec": rec}
    daw_tickets._author(root)            # before a test runs: nothing is written without it
    slug, mine = _here(root, rec)
    commit, branch = _at_the_tip(root, slug)
    merges = _merges(root, rec)
    for part in mine:
        _on_the_branch(root, part, merges[part["part"]], branch)
    numbers = numbers_of(merges)

    results, ran = {}, []
    for criterion, test, how in _planned(root, mine, rec.get("flow")):
        key = (test, how["command"], how.get("select"))
        if test is None:
            result, tail = NOT_MET + "missing", "its scenario names no test"
        else:
            if key not in results:       # two criteria of one test share its run
                results[key] = result_of(root, how, test)
            result, tail = results[key]
        ran.append(({"criterion": criterion, "test": test or NO_TEST, "result": result,
                     "repo": mine[0]["repo"], "commit": commit, "merges": numbers}, tail))
    if ask.head(root) != commit:
        raise Failed("this checkout moved from %s while the tests ran, so what they answered is "
                     "of no one commit. Run it again" % commit[:12])
    rec, letter = _write(root, rec, [row for row, _ in ran], mine, numbers, commit)
    return {"rec": rec, "ran": ran, "slug": slug, "branch": branch, "commit": commit,
            "opened": letter, "standing": standing(rec, numbers),
            "parked": None if letter or all(row["result"] == MET for row, _ in ran)
            else _park(root, rec)}


def _shown(text):
    """`text` as lines that cannot drive the terminal, set in."""
    return "".join("    %s\n" % "".join(c if c.isprintable() or c == "\t" else "?" for c in line)
                   for line in text.splitlines())


def main_whole(root, ticket, out=None, err=None, close=False):
    """`daw whole`: exit 0 when every criterion of this repository is met, and the whole
    flow where it is carried here, 1 when one is not, both recorded, or 2 with the reason
    and nothing written. With `close`, `daw whole --close`: 0 when the ticket is closed, or
    2."""
    out, err = out or sys.stdout, err or sys.stderr
    try:
        got = (close_recorded if close else whole)(root, ticket)
    except (Failed, Invalid, ask.CouldNotAsk) as why:
        verdict = not isinstance(why, (NoVerdict, ask.CouldNotAsk))
        said = str(why).rstrip(".")
        print("daw whole: %s%s.%sNothing was written."
              % ("" if verdict else "no verdict: ", said, "\n" if "\n" in said else " "), file=err)
        return 2
    rec = got["rec"]
    if got.get("now"):
        out.write("daw whole: %s is closed: every criterion recorded is met with its parts "
                  "together, and nothing was run.\n" % ticket)
        return 0
    if "ran" not in got:
        out.write("daw whole: %s is closed since %s, and nothing was run.\n"
                  % (ticket, rec["closed"]))
        return 0
    out.write("daw whole: %s on `%s` of %s, at %s:\n"
              % (ticket, got["branch"], got["slug"], got["commit"][:12]))
    for row, tail in got["ran"]:
        out.write("- %s: %s (%s)\n" % (row["criterion"], row["result"], row["test"]))
        if row["result"] != MET:
            out.write(_shown(tail))
    out.write("daw whole: recorded in `## Whole` of %s on `%s`.\n" % (ticket, daw_tickets.BRANCH))
    if rec["closed"]:
        out.write("daw whole: %s is closed: every criterion is met with its parts together.\n"
                  % ticket)
        return 0
    out.write("daw whole: %s stays open:\n" % ticket)
    out.write("".join("- %s\n" % what["text"] for what in got["standing"]))
    if got["opened"]:
        part = rec["parts"][-1]
        flow = (rec.get("flow") or {}).get("part") == part["part"]
        out.write("daw whole: the part `%s`, %s, is open and takes %s%s. `daw notes %s` says why, "
                  "and `family_next.py %s` what is next.\n"
                  % (part["part"], part["ticket"], ", ".join(part["criteria"]),
                     ", and carries the test of the whole flow" if flow else "", part["ticket"],
                     ticket))
    if got["parked"]:
        said, why = got["parked"]
        out.write("daw whole: no more parts open. %sOnce a fix is merged into `%s`, run `daw whole "
                  "%s` again. To unpark it is a person's: `daw unpark %s --answer \"…\"`.\n"
                  % (said + ". " if said else "", got["branch"], ticket, ticket))
        if why:
            print("daw whole: %s could not be parked: %s. What was found stays: the record is "
                  "written, and the next `daw whole %s` tries the park again."
                  % (ticket, why, ticket), file=err)
    return 0 if all(row["result"] == MET for row, _ in got["ran"]) else 1
