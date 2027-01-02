#!/usr/bin/env python3
"""The levels of a project's tests, `tests.levels` in `.daw/config.yml` (#250),
and the level each test of a Spec or a fix-plan says it has (#251).

`unit`, `integration` and `e2e`: for each, where its tests are (`paths`), which
changed files ask for one (`asks`), how it runs (`command`, `select`), the
ticket that sets it up (`ticket`) and whether a missing one stops a ticket
(`blocks`); or, alone, why the project needs none (`none`). A level with
`asks` and no `paths` is asked for and not set up yet.

This is the one reader of the levels: whoever needs one takes it from here,
with every key there. Who may set what, that `none` stands alone, and that a
repository drops nothing its organization asks for, are the config reader's
rules (`daw_config`), so an invalid level is refused before it gets here.

And the one reader of the mark, `tests_of`: a test says its level in parentheses
right after its name in backticks, `` `<file>::<name>` (e2e) ``, one per test.
What the mark has to be is `validate_spec.py`'s rule, F-SPEC-27.

`outside` is the one answer to whether a test is where its level's tests are,
for PLAN (F-SPEC-27) and for VERIFY (F-VER-09).

`verify_findings` is what VERIFY asks (#252, #253). F-VER-09 says that the
levels were not checked, when none is declared. With levels, it refuses a test
outside its level's paths, and one whose red and green receipts do not record it
at its level: `daw_tests` runs each test there and writes them. F-VER-10, with
levels declared, refuses a test that was there at the merge base and is removed
or newly skipped now, by name, unless a criterion of the ticket asks for it.

`screen_missing` is what closing VERIFY asks, and `daw verify` of the commits
alone (#286): a changed screen, a file the `asks` of `e2e` matches, with no test
of that level.

It only reads: it runs no level's command and writes nothing.
"""
import os
import re
import stat
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import ask  # noqa: E402 — the one place that starts git (#236)
import block_graph  # noqa: E402 — the one spelling of a path a document names
import daw_config  # noqa: E402 — the one reader of the settings
import daw_test_names  # noqa: E402 — which tests a file's text defines

LEVELS = ("unit", "integration", "e2e")

IN_BACKTICKS = re.compile(r"`([^`]+)`")
IN_PARENTHESES = re.compile(r"[ \t]*\(([^()]*)\)")


def settings(root):
    """`{level: {paths, asks, command, select, ticket, blocks, none}}` of the
    levels `root`'s effective config declares, or None when it declares none.

    A list nobody set is empty, `blocks` is False, and any other key is None
    when it is missing or blank. Raises `daw_config.Invalid`, naming the key,
    when the config cannot be read.
    """
    return levels_of(daw_config.load(root))


def levels_of(data):
    """The same, of an effective config already read."""
    declared = ((data or {}).get("tests") or {}).get("levels")
    if not declared:
        return None
    return {name: _level(declared[name]) for name in LEVELS if name in declared}


def _level(given):
    def text(key):
        return (given.get(key) or "").strip() or None

    return {"paths": list(given.get("paths") or []), "asks": list(given.get("asks") or []),
            "command": text("command"), "select": text("select"), "ticket": text("ticket"),
            "blocks": given.get("blocks") is True, "none": text("none")}


def tests_of(text):
    """`[{block, test, file, levels}]` of the tests a Spec or a fix-plan names,
    in the order of the text.

    A text with `## Block N` headings is a Spec: one entry for each bullet of a
    block's **Required tests**, `test` being what `daw_tests.blocks` reads
    there. Any other is a fix-plan, whose `block` is None: each `<file>::<name>`
    in backticks under its `## Tests`, and a bullet with none is one entry too.
    `file` is None when the test does not name it. `levels` has one level when
    the test is marked as it should be; it is empty with no mark, and longer
    with more than one.
    """
    import daw_tests  # same directory; it imports this module at its top
    import validate_spec  # and this one imports both
    heads = [int(m.group(1)) for m in validate_spec.BLOCK_HEAD.finditer(text)]
    if heads:
        parts = [(n, validate_spec._part(body, "Required tests"))
                 for n, (_, body) in zip(heads, validate_spec._blocks(text))]
    else:
        parts = [(None, validate_spec._section_body(text, ("tests", "pruebas")))]
    out = []
    for block, part in parts:
        for item in validate_spec._bullets(part):
            named = list(IN_BACKTICKS.finditer(item))
            whole = [m for m in named if "::" in m.group(1)] if block is None else []
            found = [(m.group(1).strip(), _mark(item[m.end():])) for m in whole or named[:1]]
            for test, levels in found or [(daw_tests._first_token(item), [])]:
                if test:
                    file, sep, _ = test.partition("::")
                    out.append({"block": block, "test": test, "levels": levels,
                                "file": (daw_tests._norm(file) or None) if sep else None})
    return out


def _mark(after):
    """The levels in the parentheses `after` opens with. One that holds
    anything else is prose, and ends the mark."""
    levels, at = [], 0
    while True:
        m = IN_PARENTHESES.match(after, at)
        said = [w.strip() for w in re.split("[,/]", m.group(1))] if m else []
        if not said or any(w not in LEVELS for w in said):
            return levels
        levels, at = levels + said, m.end()


# ── Where a test is: F-SPEC-27 and F-VER-09 ──────────────────────────────────

def under(file, paths):
    """Is `file`, as a document writes it, under one of the globs `paths`?"""
    import daw_tests
    return daw_tests.is_test_file(block_graph.normal(file), paths)


def said(test):
    """An entry of `tests_of`, as a finding names it."""
    return "%s`%s`" % ("" if test["block"] is None else "Block %d: " % test["block"], test["test"])


def outside(tests, blocks, levels):
    """`[(test, why)]` of the entries of `tests_of` that are not under the
    `paths` of their one level. One that names no file is looked for, as `daw
    test` does, in the files its block of `blocks` lists. A level with no
    `paths` holds its tests to none."""
    listed = {}
    for b in blocks:
        listed.setdefault(b["number"], []).extend(b["files"])
    out = []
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
            why = None if any(under(f, paths) for f in listed[t["block"]]) else (
                "it names no file, and none its block lists is")
        if why:
            out.append((t, "%s is marked (%s) and %s under `tests.levels.%s.paths` (%s)"
                        % (said(t), level, why, level, ", ".join(paths))))
    return out


# ── VERIFY: F-VER-09 and F-VER-10 ────────────────────────────────────────────
#
# `daw_tests` imports this module, and `daw_coverage` and `validate_verify`
# import `daw_tests`: what is needed of them is imported where it is used.

RUNS, LOST = "F-VER-09", "F-VER-10"
NAMED = 20              # tests a row names before it says how many more
REMOVED, SKIPPED = "removed", "newly skipped"
# The word that asks for it, in a criterion that names the test. English and
# Spanish, as every reader of a ticket's documents.
_ASKS = {
    REMOVED: re.compile(
        r"\b(?:remov(?:e|es|ed|ing|al)|delet\w+|drop(?:s|ped|ping)?|retir\w+|replac\w+|renam\w+"
        r"|no\s+longer|quit(?:ar|a|an|en|ad[oa]s?|ó|aron)|elimin\w+|borr(?:ar|a|an|e|en|ad[oa]s?|ó"
        r"|aron)|reempla[zc]\w+|renombr\w+)\b", re.I),
    SKIPPED: re.compile(
        r"\b(?:skip(?:s|ped|ping)?|disabl\w+|omit\w*|salt(?:ar|a|an|e|en|ad[oa]s?|ó|aron)"
        r"|desactiv\w+)\b", re.I),
}
_QUOTED = re.compile(r"`[^`]*`|\"[^\"]*\"|“[^”]*”|«[^»]*»")


def verify_findings(root, ticket, text):
    """What VERIFY says of the levels and of the tests this change lost:
    `[(rule, level, message)]`, level `fail`, `warn` or `pass`. `text` is the
    ticket's Spec or fix-plan. Reads files and asks git; runs nothing."""
    root = os.path.abspath(root)
    try:
        levels = settings(root)
    except daw_config.Invalid as why:
        return [(RUNS, "fail", "%s cannot be read (%s), so the test levels cannot be judged"
                 % (daw_config.CONFIG, why))]
    except ask.CouldNotAsk as why:
        return [(RUNS, "fail", "whether `tests.levels` is set is not known: %s" % why)]
    if levels is None:
        return [(RUNS, "warn", "the test levels were not checked: `tests.levels` is not set, so "
                               "neither was whether this change removes or skips a test")]
    return ([(RUNS, level, why) for level, why in _runs(root, ticket, text, levels)]
            + [(LOST, level, why) for level, why in _lost_tests(root, ticket, text, levels)])


def _runs(root, ticket, text, levels):
    """F-VER-09's `[(level, message)]`: each test is where its level's tests
    are, and the red and the green receipt of its block, which only a DAW run
    writes, both record it at that level. Whether the green one is still true
    of the production files is F-VER-07's question."""
    import daw_tests
    tests = tests_of(text)
    wrong = outside(tests, daw_tests.blocks(text), levels)
    out = [("fail", "%s. Move the test, or go back to PLAN to mark the level it is of"
            % "; ".join(why for _, why in wrong))] if wrong else []
    declared = "a run at each level of `tests.levels` (%s) is not proven" % _few(list(levels))
    if not any(t["block"] is not None for t in tests):
        return out + [("warn", "%s: `daw test` runs the tests of a Spec's blocks, and a fix-plan "
                               "has none" % declared)]
    strict = daw_tests.required(root)
    soft, because = ("fail", " and `tests.local.required` is true") if strict else ("warn", "")
    if daw_tests.settings(root) is None:
        return out + [(soft, "%s%s: `tests.local.command` is not set, so DAW ran no test"
                       % (declared, because))]
    unmarked = [t["test"] for t in tests if len(t["levels"]) != 1]
    if unmarked:
        out.append(("warn", "no single level is said for %s, so at which one it ran was not checked"
                    % _few([_shown(name) for name in unmarked])))
    left = [t for t in tests if len(t["levels"]) == 1 and t not in [w for w, _ in wrong]]
    skipped = []
    for number in dict.fromkeys(t["block"] for t in left):
        for kind, remedy in (("red", "Set the block's code aside, run %s and put the code back"),
                             ("green", "Run %s")):
            got = (daw_tests.read_receipt(root, ticket, kind, number) if ticket else None) or {}
            if got.get("result") == "skipped":
                skipped.append("Block %d's %s run (%s)" % (
                    number, kind, got.get("reason") or "the command could not start"))
                continue
            at = (got.get("levels") or {}) if got.get("result") == kind else {}
            lacking = {}
            for t in left:
                level = t["levels"][0]
                if t["block"] == number and t["test"] not in (at.get(level) or {}).get("tests", []):
                    lacking.setdefault(level, []).append(_shown(t["test"]))
            if lacking:
                out.append(("fail", "Block %d has no witnessed %s run of %s. %s" % (
                    number, kind, "; of ".join("%s at the level `%s`" % (_few(names), level)
                                               for level, names in lacking.items()),
                    remedy % ("`python3 .daw/scripts/daw.py test %s %d`" % (kind, number)))))
    if skipped:
        out.append((soft, "the tests were skipped, so they are not proven at their levels%s: %s"
                    % (because, "; ".join(skipped))))
    if not out:
        count = ["`%s` %d" % (level, sum(t["levels"] == [level] for t in left)) for level in LEVELS
                 if any(t["levels"] == [level] for t in left)]
        out.append(("pass", "every test of the Spec failed first and passed after at its level: "
                            + ", ".join(count)))
    return out


def _lost_tests(root, ticket, text, levels):
    """F-VER-10's `[(level, message)]`: the tests of the merge base's test files
    that are not there, or are skipped, in the files on disk."""
    import daw_change
    import daw_coverage
    import daw_tests
    try:
        local = daw_tests.settings(root)
        paths = local.get("paths") if local else [p for v in levels.values() for p in v["paths"]]
        if not paths:
            return [("warn", "no test paths are declared (`tests.local.paths`, or the `paths` of a "
                             "level), so whether a test was removed or skipped was not checked")]
        base, against = daw_coverage.merge_base(root)
        if base is None:
            return [("fail", "whether a test was removed or skipped is not known: %s. Run `git "
                             "remote set-head origin -a`, and `git fetch --unshallow` in a shallow "
                             "clone" % against)]
        was, now, read, unread, broken = _tests(root, base, paths)
    except ask.CouldNotAsk as why:
        return [("fail", "whether a test was removed or skipped is not known: %s" % why)]
    since = "since the merge base %s (%s)" % (base[:12], against)
    out = []
    if unread:
        out.append(("warn", "DAW does not read the tests of %s, so one removed or skipped there "
                            "was not checked" % _few(unread)))
    if broken:
        out.append(("fail", "%s could be read at the merge base and cannot be now, so its tests "
                            "are not known" % _few(broken)))
    lost = _lost(was, now)
    if not lost:
        return out + [("pass", "no test removed or newly skipped %s, in %d changed test file(s)"
                       % (since, read))]
    asks = []
    try:
        asks = _criteria(root, ticket, text)
    except (daw_change.ChangeError, ask.CouldNotAsk) as why:
        out.append(("fail", "what the ticket's criteria ask for is not known: %s" % why))
    asked = []
    for how in (REMOVED, SKIPPED):
        refused = []
        for rel, name in lost[how]:
            by = next((i for i, said in asks if _asks_for(said, rel, name, how)), None)
            if by:
                asked.append("%s asks for `%s` %s" % (by, _shown(rel, name), how))
            else:
                refused.append(_shown(rel, name))
        if refused:
            out.append(("fail", "%s %s: %s. No criterion of the ticket asks for it by name: put it "
                                "back, or go back to DEFINE for one that names the test and says "
                                "that it is %s (on a FIX with no PRD, a step of the fix-plan)"
                        % (how, since, _few(refused), how.split()[-1])))
    if asked:
        out.append(("pass", "%s: %s" % (since, "; ".join(asked))))
    return out


def _changed(root, base, paths):
    """`{path: (was, there)}` of the test files that differ from `base`,
    committed or not: a regular file there then, and one git holds or would
    take now. Paths are `root`'s, which may be a folder of the repository."""
    import daw_tests
    raw = ask.git(root, "diff", "--raw", "--no-renames", "--no-ext-diff", "--relative", "-z", base,
                  "--", raw=True).out.split(b"\0")
    new = ask.git(root, "ls-files", "--others", "--exclude-standard", "-z", raw=True).out
    out = {}
    for meta, path in zip(raw[::2], raw[1::2]):
        mode, status = meta.split()[0], meta.split()[-1]
        rel = os.fsdecode(path)
        was, there = out.get(rel, (False, False))
        out[rel] = (was or mode.startswith(b":100"), there or not status.startswith(b"D"))
    for rel in map(os.fsdecode, filter(None, new.split(b"\0"))):
        out[rel] = (out.get(rel, (False,))[0], True)
    return {rel: how for rel, how in sorted(out.items()) if daw_tests.is_test_file(rel, paths)}


def _tests(root, base, paths):
    """`(was, now, read, unread, broken)`: the tests of the changed test files
    at `base` and on disk, `{name: {path: [defined, not skipped]}}`; how many
    files were read; the ones in a language nobody here reads, or that did not
    parse at `base`; and the ones that parsed there and do not now."""
    was, now, read, unread, broken = {}, {}, 0, [], []
    for rel, (before, there) in _changed(root, base, paths).items():
        old = new = []
        if before:
            data = ask.file_at(root, base, "./" + rel, raw=True)
            if data is None:
                raise ask.CouldNotAsk("git show %s:%s" % (base[:12], _shown(rel)),
                                      "git lists the file there and does not give it")
            try:
                old = daw_test_names.tests_of(rel, data.decode("utf-8", "replace"))
            except daw_test_names.Unreadable:
                old = None
            if old is None:
                unread.append(_shown(rel))
                continue
        try:
            new = _on_disk(root, rel) if there else []
        except (OSError, daw_test_names.Unreadable) as why:
            if before:
                broken.append("%s (%s)" % (_shown(rel), why if isinstance(
                    why, daw_test_names.Unreadable) else type(why).__name__))
            continue
        read += 1
        for tests, into in ((old, was), (new, now)):
            for name, skipped in tests or []:
                count = into.setdefault(name, {}).setdefault(rel, [0, 0])
                count[0] += 1
                count[1] += not skipped
    return was, now, read, unread, broken


def _on_disk(root, rel):
    """The tests of a file as it is now; none of what is no regular file, which
    is never followed."""
    full = os.path.join(root, rel)
    if not stat.S_ISREG(os.lstat(full).st_mode):
        return []
    with open(full, "rb") as fh:
        return daw_test_names.tests_of(rel, fh.read().decode("utf-8", "replace"))


def _lost(was, now):
    """`{removed: [(path, name)], newly skipped: […]}`, or None. Counted over
    every changed file, so a test that moves to another one is not lost."""
    out = {REMOVED: [], SKIPPED: []}
    for name in sorted(was):
        a, b = was[name], now.get(name, {})
        gone = {rel: a.get(rel, [0, 0])[0] - b.get(rel, [0, 0])[0] for rel in sorted({*a, *b})}
        live = {rel: a.get(rel, [0, 0])[1] - b.get(rel, [0, 0])[1] for rel in gone}
        removed = max(0, sum(gone.values()))
        skipped = max(0, sum(live.values()) - removed)
        for how, left, each in ((REMOVED, removed, gone),
                                (SKIPPED, skipped, {rel: live[rel] - gone[rel] for rel in gone})):
            for rel, count in each.items():
                if left > 0 and count > 0:
                    out[how].append((rel, name))
                    left -= count
    return out if out[REMOVED] or out[SKIPPED] else None


def _criteria(root, ticket, text):
    """`[(id, text)]` of what the ticket was asked: its ACs, or, with none on
    disk (a FIX with no PRD), the steps of the fix-plan, its contract then."""
    import daw_change
    import validate_verify
    what, _ = daw_change.what_of(root, ticket)
    if what:
        return [(ac["id"], ac["text"]) for ac in what["AC"]]
    return [("Step %s" % n, said) for n, said in validate_verify._fix_step_texts(text)]


def _asks_for(said, rel, name, how):
    """Does a criterion ask for the test `name` of `rel` to be `how`: it names
    it, and says so in a word of its own, outside the name and outside quotes?
    A criterion that only names the test is the one it validates."""
    where = r"(?:(?P<at>[^`\"'“”‘’«»]*)(?:::| > ))?" + re.escape(name)
    names = [re.compile(r"[`\"'“‘«]" + where + r"[`\"'”’»]")]
    if re.fullmatch(r"\w+[?!]?", name) and re.search(r"_|\d|[a-z][A-Z]", name):
        # An identifier. A plain word, or a title with spaces, is in any
        # sentence: it counts only between quotes.
        names.append(re.compile(r"(?<!\w)(?:(?P<at>[^\s`\"'“”‘’«»()]+)::)?" + re.escape(name)
                                + r"(?!\w)"))
    if not any(_same_file(m.group("at"), rel) for n in names for m in n.finditer(said)):
        return False
    for n in names:
        said = n.sub(" ", said)
    return _ASKS[how].search(_QUOTED.sub(" ", said)) is not None


def _same_file(at, rel):
    """Is `at`, what a criterion writes before the test's name, no other file?"""
    at = re.split(r"::| > ", at or "")[0].strip()
    if "/" not in at and "." not in at:
        return True                         # nothing, or the class or the group it is in
    at = at[2:] if at.startswith("./") else at
    return rel == at or rel.endswith("/" + at)


def _shown(*parts):
    """`path::name` in one line, with nothing that does not print."""
    text = "::".join(parts).replace("`", "'")
    return "".join(c if c.isprintable() else "\ufffd" for c in text)[:300]


def _few(names):
    more = len(names) - NAMED
    return "`%s`%s" % ("`, `".join(names[:NAMED]), " and %d more" % more if more > 0 else "")


# ── Closing VERIFY: a changed screen and its e2e test (#286) ─────────────────

SCREENS = "e2e"         # the level whose `asks` says which files are screens


def screen_missing(root, state, commits=False):
    """Why the ticket of `state` changed a screen and has no e2e test for it, on
    one line; None when it has one, changed no screen, or its project has not
    set the level up, both its `asks` and its `paths`. With `commits`, of what
    HEAD holds and not of the disk. The levels are the ones the ticket recorded.

    Raises `ask.CouldNotAsk` when git does not say what changed."""
    import daw_steps  # it imports this module at its top
    import daw_tests
    root, ticket = os.path.abspath(root), daw_steps.carried(state).get("ticket")
    # A resume can leave an open ticket with no `config` (one whose state is outside
    # its folder): its record is then the one its journal witnessed, as at IDLE.
    sealed = state if state.get("config") is not None else dict(state, phase="IDLE")
    try:
        data = daw_steps._recorded(root, ticket, sealed)
    except ValueError as why:
        return "whether a changed screen owes an e2e test is not known: %s" % daw_steps.shown(
            str(why))
    levels = levels_of(data) or {}
    asks, paths = ((levels.get(SCREENS) or {}).get(key) for key in ("asks", "paths"))
    if not asks or not paths:
        return None
    tests = [glob for level in levels.values() for glob in level["paths"]] + list(
        (data["tests"].get("local") or {}).get("paths") or [])
    changed = list(daw_steps.changed(root, commits))
    screens = [rel for rel in changed if daw_tests.is_test_file(rel, asks)
               and not daw_tests.is_test_file(rel, tests)]
    if not screens:
        return None
    left = []               # the changed files of the level, and why each is no test
    for rel in changed:
        if daw_tests.is_test_file(rel, paths):
            why = _no_test(root, rel, commits)
            if why is None:
                return None
            left.append("`%s` %s" % (_shown(rel), why))
    if any(_no_test(root, rel, commits, test) is None
           for rel, test in _marked(root, ticket, paths, commits)):
        return None
    return ("%s changed, which `tests.levels.e2e.asks` (%s) asks an e2e test for, and no test of "
            "the level `e2e` goes with it: under `tests.levels.e2e.paths` (%s), none that is there "
            "and not skipped was added or edited, or is marked `(e2e)` in the Spec%s. Go back to "
            "CODE and add or edit one, or go back to PLAN and mark `(e2e)`, in the Spec, one that "
            "is there" % (
                _few([_shown(rel) for rel in screens]), _few([_shown(glob) for glob in asks]),
                _few([_shown(glob) for glob in paths]),
                " (%s%s)" % ("; ".join(left[:NAMED]), "; and %d more" % (len(left) - NAMED)
                             if len(left) > NAMED else "") if left else ""))


def _no_test(root, rel, commits, test=None):
    """Why `rel` holds no test that runs, or not the one a document names `test`;
    None when it does. In a language nobody here reads, the file being there is
    enough, and for `test`, that it holds its name."""
    import daw_tests
    text = _text_of(root, rel, commits)
    if text is None:
        return "is not there, or is no regular file"
    try:
        found = daw_test_names.tests_of(rel, text)
    except daw_test_names.Unreadable as why:
        return "cannot be read: %s" % why
    if found is None:
        return None if test is None or daw_tests.names_test(text, test) else "does not name it"
    last = (test or "").rsplit("::", 1)[-1]
    if any(not skipped and (test is None or name in (last, last.split("[", 1)[0]))
           for name, skipped in found):
        return None
    return "has no test that is not skipped"


def _marked(root, ticket, paths, commits):
    """`[(file, test)]` of the tests the ticket's Spec or fix-plan marks `(e2e)`,
    under `paths`: in its own file or, when it names none, in each its block lists."""
    import daw_steps
    import daw_tests
    out = []
    for where in daw_steps.SPECS:
        text = _text_of(root, where % ticket, commits) or ""
        listed = {}
        for block in daw_tests.blocks(text):
            listed.setdefault(block["number"], []).extend(block["files"])
        out += [(block_graph.normal(file), t["test"]) for t in tests_of(text)
                if t["levels"] == [SCREENS]
                for file in ([t["file"]] if t["file"] else listed.get(t["block"], ()))]
    return [(file, test) for file, test in out if daw_tests.is_test_file(file, paths)]


def _text_of(root, rel, commits):
    """The text of the regular file `rel`, on the disk or, with `commits`, in
    HEAD. None when there is none there: a link is never followed."""
    import daw_steps
    if daw_steps.unjudged(rel):
        return None
    if commits:
        data = _at_head(root, rel)
    elif daw_steps._unreadable(root, rel):
        return None
    else:
        try:
            with open(os.path.join(root, *rel.split("/")), "rb") as fh:
                data = fh.read()
        except OSError:
            return None
    return None if data is None else data.decode("utf-8", "replace")


def _at_head(root, rel):
    """The bytes of `rel` in HEAD, None when no regular file is there."""
    if not ask.git(root, "ls-tree", "HEAD", "--", "./" + rel).line.startswith("100"):
        return None
    return ask.file_at(root, "HEAD", "./" + rel, raw=True)
