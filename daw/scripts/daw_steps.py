#!/usr/bin/env python3
"""The steps a change owes, by its type and by the paths it touches (#258), and
the ones a ticket owes, by the files it names (#260) and the ones it really
changes (#284).

`owed(type, files, rules, facts, added)` is the rule, and it is pure: no clock,
file, network or model, so the same question always has the same answer. The
rest of this module gathers what it is given: `rules_of`, the kinds of a path
(`daw/rules/path-rules.json` and `steps.paths` of `.daw/config.yml`);
`facts_of`, what only the disk and the config say; `changed`, the files that
differ from the merge base; `of_ticket`, all of it for a ticket, from the files
its box, its cause and its Spec name and, once it entered CODE, the changed ones
and the ones its journal recorded (`recorded`); `of_path`, what one path alone
owes, for the write hook (#285); and `main`, `daw steps`.

A ticket of version 2 of the graph passes the gates of an edge it does not owe:
`OF_GATE` says which steps a gate is for, and `passed` what its edge writes.

A step is owed for the first of these reasons that asks for it:

1. a path nobody can judge asks for every step (`cause` and `bug-test` only in
   a BUG): no rule knows it, it is absolute, it holds `..`, it is unreadable;
2. every change owes `commit` and `pr`;
3. the type, unless every file named is documentation (`OF_TYPE`);
4. the strictest kind of each path (`OF_KIND`);
5. a BUG over more files than `steps.bug-files` owes `spec`;
6. a step somebody added;
7. `verify` is owed exactly when `spec` is, whichever of the two was asked for.

docs/INSTALL.md has the table for the person who reads the answer.
"""
import collections
import functools
import importlib.util
import json
import os
import re
import stat
import sys
import unicodedata

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import ask  # noqa: E402 — the one place that starts git (#236)
import daw_config  # noqa: E402 — the one reader of the settings
import daw_coverage  # noqa: E402 — the one reader of the merge base
import daw_levels  # noqa: E402 — the one reader of the test levels
import daw_tests  # noqa: E402 — the one matcher of a glob

RULES = os.path.join(os.path.dirname(_HERE), "rules", "path-rules.json")
STEPS = ("cause", "change", "spec", "threat", "test-first", "bug-test", "sast", "verify",
         "commit", "pr")
TYPES = ("FEAT", "BUG", "DOC", "TASK")
# Strictest first. Each kind owes what the next one owes, and more, so the
# strictest kind of a path says all it owes.
KINDS = ("sensitive", "interface", "instructions", "code", "documentation")
OF_KIND = {
    "sensitive": ("change", "spec", "threat", "test-first", "sast"),
    "interface": ("change", "spec", "test-first", "sast"),
    "instructions": ("spec", "test-first", "sast"),
    "code": ("test-first", "sast"),
    "documentation": (),
}
OF_TYPE = {"FEAT": ("change", "spec"), "BUG": ("cause", "bug-test"), "DOC": (), "TASK": ()}
ONLY_BUG = ("cause", "bug-test")
BUG_FILES = 3               # `steps.bug-files` when nobody sets it
MAX_PATH = 4096             # characters of a path a glob is matched against
# Test files by their usual names, beside the ones the config declares.
TESTS = ("tests/**", "test/**", "**/tests/**", "**/test/**", "**/__tests__/**", "**/*.tests/**",
         "**/test_*.py", "**/*_test.py", "**/conftest.py", "**/*_test.go", "**/*_spec.rb",
         "**/*.test.*", "**/*.spec.*")
LATER = "decided when the Spec or the cause names the files"
# The steps each gate of the graph is for: a gate is owed when one of them is.
OF_GATE = {"define": ("cause", "change"), "spec": ("spec",), "threat": ("threat",),
           "tests": ("test-first", "bug-test"), "sast": ("sast",), "verify": ("verify",),
           "commit": ("commit",), "pr": ("pr",)}
ADDED = "step-added"        # the record of a step that came up after its phase (#285)
RCA = "docs/daw/specs/rca-%s.md"                      # a BUG's cause
SPECS = ("docs/daw/specs/spec-%s.md", "docs/daw/specs/fix-%s.md")
# What DAW writes by itself, which is no change of the ticket's: where its phases
# write documents, and the file its hooks add their own lines to.
DOCUMENTS = ("docs/daw/", "openspec/changes/", "openspec/specs/")
CHANGE_FILE = re.compile(r"openspec/changes/(?:archive/)?[^/]+/\.openspec\.yaml")
IGNORES = ".gitignore"


class Unreadable(ValueError):
    """The built-in rules, or a glob the config adds, cannot be used."""


# ── The rule ─────────────────────────────────────────────────────────────────

def owed(type, files, rules, facts, added):  # noqa: A002 — the contract's name
    """`[{step, rule, path}]` of the steps owed, in the order of `STEPS`; `path`
    is None when no path asked for the step.

    `rules` is what `rules_of` gives: the built-in globs of each kind and the
    added ones, apart. `facts` is what `facts_of` gives: `unreadable`
    (`{path: why}`), `bug-files` and `tests` (globs), each with a default.
    `added` are steps asked for by name: they only add. An unknown type or step
    is a `ValueError`.
    """
    known(type, added)
    out, files = {}, list(dict.fromkeys(files))

    def owe(steps, rule, path=None):
        for step in steps:
            out.setdefault(step, {"step": step, "rule": rule, "path": path})

    kinds = {}
    for path in files:
        why = unjudged(path) or facts.get("unreadable", {}).get(path)
        kinds[path] = None if why else kind_of(path, rules)
        if kinds[path] is None:
            owe(_every(type),
                "`%s` cannot be judged, so every step is owed: %s"
                % (shown(path), why or "no rule knows it"), path)
    owe(("commit", "pr"), "every change")
    if not files or any(k is None or k[0] != "documentation" for k in kinds.values()):
        owe(OF_TYPE[type], "every %s, unless it only touches documentation" % type)
    for path, kind in kinds.items():
        if kind:
            owe(OF_KIND[kind[0]], "%s: %s" % kind, path)
    if type == "BUG":
        limit = facts.get("bug-files", BUG_FILES)
        counted = [p for p, k in kinds.items() if k and k[0] != "documentation"
                   and not _match(p, facts.get("tests", TESTS))]
        if len(counted) > limit:
            owe(("spec",), "a BUG over %d files, more than `steps.bug-files` (%d)"
                % (len(counted), limit))
    owe(added, "asked for by name (`--owe`)")
    for one, other in (("spec", "verify"), ("verify", "spec")):
        if one in out:
            owe((other,), "goes with `%s`" % one, out[one]["path"])
    return [out[step] for step in STEPS if step in out]


def _every(type_):
    return [s for s in STEPS if type_ == "BUG" or s not in ONLY_BUG]


def known(type_, added):
    """`ValueError`, naming it, for a type or a step nobody knows."""
    for given, what, those in [(type_, "type", TYPES)] + [(s, "step", STEPS) for s in added]:
        if given not in those:
            raise ValueError("`%s` is not a %s (%s)" % (shown(str(given)), what, ", ".join(those)))


def kind_of(path, rules):
    """`(kind, which rule)` of the strictest kind `path` takes, or None when no
    rule knows it.

    A document for people, which a built-in `documentation` glob matches and no
    `instructions` glob does, takes a stricter kind only from an added rule.
    """
    def by(source, kind):
        return _match(path, rules.get(source, {}).get(kind, ()))

    for_people = by("built-in", "documentation") and not (
        by("built-in", "instructions") or by("added", "instructions"))
    for kind in KINDS:
        glob = by("built-in", kind) if kind == "documentation" or not for_people else None
        if glob:
            return kind, "the built-in rule `%s`" % glob
        glob = by("added", kind)
        if glob:
            return kind, "`%s` of `steps.paths.%s`" % (shown(glob), kind)
    return None


def _match(path, globs):
    """The first of `globs` that matches `path`, ignoring case, or None."""
    return next((g for g in globs if daw_tests._glob_re(g.lower()).match(path.lower())), None)


def unjudged(path):
    """Why the text of `path` is no path of a file of the repository, or None.
    It is never put right: a path that has to be is not one to trust."""
    if not path.strip():
        return "it is empty"
    if path[0] in "/\\" or re.match(r"~[^/\\]*[/\\]|~\Z|[A-Za-z]:", path):
        return "it is absolute, and a path is the repository's own"
    parts = re.split(r"[/\\]", path)
    if ".." in parts:
        return "it holds `..`"
    if len(path) > MAX_PATH:
        return "it is unreadable: over %d characters" % MAX_PATH
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in path):
        return "it is unreadable: a control character, or bytes that are not UTF-8"
    if path[-1] in "/\\":
        return "it is unreadable: a folder"
    if "\\" in path or "." in parts or "" in parts:
        return "it is not written as git writes it (`src/app.py`: no `./`, `//` or `\\`)"
    return None


def shown(text):
    """`text` on one line, with what does not print escaped."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape", "surrogatepass").decode()
                   for c in text)


def because(row):
    """Why the step of `row` is owed, on one line: its rule, and the file that
    asked for it when one did."""
    return row["rule"] + ("" if row["path"] is None else " [%s]" % shown(row["path"]))


def passed(type_, gates, rows):
    """`[{gate, reason}]` of the `gates` of an edge that a ticket owing `rows`
    does not owe, in the edge's order. The reason is the type's and the gate's
    alone, so it reads the same when it is computed again. A gate this module
    does not know is owed."""
    steps = {row["step"] for row in rows}
    return [{"gate": gate, "reason": "a %s owes no %s for the files it names" % (
        type_, " or ".join("`%s`" % s for s in OF_GATE[gate] if s in _every(type_)))}
        for gate in gates if gate in OF_GATE and not steps & set(OF_GATE[gate])]


# ── What it is given ─────────────────────────────────────────────────────────

def rules_of(data):
    """`{"built-in": {kind: [glob]}, "added": {kind: [glob]}}`: the built-in
    rules and those of `steps.paths` in `data`, an effective config (or None).

    Raises `Unreadable` when the built-in ones cannot be read, or when a glob
    can never match: a rule that silently does nothing is worse than none.
    """
    try:
        with open(RULES, encoding="utf-8") as fh:
            built_in = json.load(fh)
    except (OSError, ValueError) as why:
        raise Unreadable("the built-in rules %s cannot be read (%s)"
                         % (RULES, why.__class__.__name__))
    if not isinstance(built_in, dict) or set(built_in) != set(KINDS) or not all(
            isinstance(globs, list) and globs and all(isinstance(g, str) for g in globs)
            for globs in built_in.values()):
        raise Unreadable("the built-in rules %s do not have globs for each of %s"
                         % (RULES, ", ".join(KINDS)))
    added = {kind: list(globs) for kind, globs in
             (((data or {}).get("steps") or {}).get("paths") or {}).items()}
    for rules, where in ((built_in, RULES + ": %s"), (added, "`steps.paths.%s`")):
        for kind, globs in rules.items():
            for glob in globs:
                why = unjudged(glob)
                if why:
                    raise Unreadable("%s holds `%s`, which can never match a file: %s"
                                     % (where % kind, shown(glob), why))
    return {"built-in": built_in, "added": added}


def facts_of(root, data, files):
    """What `owed` is told of the disk and of `data`, an effective config (or
    None): why a file of `files` is unreadable, the limit of a BUG's files, and
    the globs of the test files. It opens no file."""
    data = data or {}
    tests = list(((data.get("tests") or {}).get("local") or {}).get("paths") or [])
    for level in (daw_levels.levels_of(data) or {}).values():
        tests += level["paths"]
    unreadable = {path: _unreadable(root, path) for path in files if not unjudged(path)}
    return {"unreadable": {path: why for path, why in unreadable.items() if why},
            "bug-files": (data.get("steps") or {}).get("bug-files", BUG_FILES),
            "tests": tests + list(TESTS)}


def _unreadable(root, path):
    """Why the system does not say that `path` is a file of `root`, or None. One
    that does not exist yet is fine: steps are asked of files to be written."""
    top = os.path.realpath(root)
    full = os.path.join(top, *path.split("/"))
    try:
        if os.path.normcase(os.path.realpath(full)) != os.path.normcase(full):
            return "it is unreadable: it is, or goes through, a link"
        mode = os.lstat(full).st_mode
    except FileNotFoundError:
        return None
    except OSError as why:
        return "it is unreadable: %s" % (why.strerror or why.__class__.__name__)
    if stat.S_ISDIR(mode):
        return "it is unreadable: a folder"
    return None if stat.S_ISREG(mode) else "it is unreadable: not a regular file"


def changed(root, commits=False):
    """`{path: tracked}` of the files that differ from the merge base with the
    default branch: in the working tree or in the index, and the untracked ones
    git would take (False). With `commits`, the ones HEAD's commits change, and
    nothing of the disk. A rename is its two paths, and a deletion counts. The
    files DAW writes by itself are left out (`_daws_own`), and so are, while a
    merge is open, the ones equal to what it brings: once it is committed the
    merge base has moved, and says so by itself.

    Raises `ask.CouldNotAsk` when git gives no answer, and when there is no
    merge base: that is not a branch that changed nothing."""
    base, against = daw_coverage.merge_base(root)
    if base is None:
        raise ask.CouldNotAsk("git merge-base HEAD <the default branch>", against,
                              "Fetch the default branch with its history, then try again")
    views = [[(base, "HEAD")] if commits else [(base,), ("--cached", base)]]
    brought = None if commits else ask.commit(root, "MERGE_HEAD")
    if brought is not None:
        views.append([(brought,), ("--cached", brought)])
    out = dict.fromkeys(set.intersection(*(_differ(root, side) for side in views)), True)
    if not commits:
        new = ask.git(root, "ls-files", "--others", "--exclude-standard", "-z", raw=True).out
        for path in _paths(new):
            out.setdefault(path, False)
    return {path: out[path] for path in sorted(out)
            if not (_daws_own(path) or path == IGNORES and _only_daws_lines(
                root, out[path] and views))}


def _differ(root, views):
    """The paths that differ in one of `views`, each what `git diff` compares."""
    return {path for view in views for path in _paths(ask.git(
        root, "diff", "--name-only", "--no-renames", "--no-ext-diff", "--ignore-submodules=dirty",
        "--relative", "-z", *view, "--", raw=True).out)}


def _paths(listing):
    """The paths of a `-z` listing of git: they need not be UTF-8."""
    return [os.fsdecode(path) for path in listing.split(b"\0") if path]


def _daws_own(path):
    """Does DAW write `path` by itself? Its tickets, its runtime, and the
    documents of its phases: a script among them is the ticket's."""
    import daw_state  # same directory
    if path in (daw_state.LEGACY_STATE, daw_state.JOURNAL) or path.startswith(tuple(
            folder + "/" for folder in (daw_state.TICKETS, daw_state.SESSIONS, daw_state.WORK,
                                        ".daw-paused"))):
        return True
    return unjudged(path) is None and (
        path.startswith(DOCUMENTS) and path.endswith(".md")
        or CHANGE_FILE.fullmatch(path) is not None)


@functools.lru_cache(maxsize=None)
def _hooks_lines():
    """The lines a hook appends to `.gitignore`, from the one list of them. Read
    once: it is a whole module to run."""
    boot = importlib.util.spec_from_file_location(
        "daw_session_boot", os.path.join(_HERE, "session-boot.py"))
    module = importlib.util.module_from_spec(boot)
    boot.loader.exec_module(module)
    return frozenset(line.encode() for line in module.GITIGNORE_ENTRIES)


def _only_daws_lines(root, sides):
    """Is all that `.gitignore` gained the lines a hook appends to it
    (`session-boot.py`), with none lost? Since one of `sides`, the merge base
    and what an open merge brings, and in each view of it. With no sides it is
    untracked, and every line of it is gained."""
    entries = _hooks_lines()
    if not sides:
        if _unreadable(root, IGNORES):
            return False
        try:
            with open(os.path.join(root, IGNORES), "rb") as fh:
                lines = fh.read().split(b"\n")
        except OSError:
            return False
        return {line.rstrip(b"\r") for line in lines if line} <= entries
    return any(all(_gained(root, view) <= entries for view in side) for side in sides)


def _gained(root, view):
    """The lines `.gitignore` gained in `view`, what `git diff` compares; with
    None in them when it lost one, or changed in another way than its lines."""
    told = ask.git(root, "diff", "-U0", "--text", "--no-color", "--no-renames", "--no-ext-diff",
                   "--no-textconv", *view, "--", IGNORES, raw=True).out
    if not told:
        return set()
    lines = [line.rstrip(b"\r") for line in told.partition(b"\n@@")[2].split(b"\n")[1:]]
    gained, lost = (collections.Counter(line[1:] for line in lines if line.startswith(sign))
                    for sign in (b"+", b"-"))
    return set(gained - lost) | ({None} if lost - gained or not gained else set())


# ── A ticket ─────────────────────────────────────────────────────────────────

class _Untold(ValueError):
    """What the ticket owes cannot be told, and this says why."""


def of_ticket(root, state, commits=False):
    """What `owed` returns, for the ticket of `state`, whose folder is in `root`.

    Its files are the ones of the box (`state.steps.files`), of a BUG's cause
    (`named_by`) and of its Spec; `state.steps.added` adds steps; the rules are
    those of the config the ticket recorded. When one of them cannot be told,
    or no file is named and one should be by now, it owes every step, and each
    rule says why. A closed or a paused ticket is read as its last entry left
    it. A `ValueError` for a ticket with no type.

    Once it entered CODE, the files of `changed(root, commits)` are asked about
    too, and the ones of its `step-added` records (#285), whether they were
    written or not. They only add: a step the named ones owe keeps its rule,
    whether they were touched or not. When git does not say which they are,
    every step is owed, or, with `commits`, `ask.CouldNotAsk` goes up."""
    return _answer(root, state, commits)[0]


def of_path(root, state, path):
    """What `owed` returns for `path` alone, by the type of the ticket of `state`
    and the rules it recorded. Every step when the rules cannot be told."""
    now = carried(state)
    type_ = now.get("tier")
    try:
        data = _recorded(root, now.get("ticket"), state)
        return owed(type_, [path], rules_of(data), facts_of(root, data, [path]), ())
    except (_Untold, Unreadable, daw_config.Invalid) as why:
        return _all(type_, (), "%s, so every step is owed" % shown(str(why)))


def left_out(root, path):
    """`(would `changed` leave `path` out?, why that is not known)`: DAW writes it
    by itself, or git ignores it. Git not answering is no yes, and is said."""
    if _daws_own(path):
        return True, None
    asked = ask.git(root, "check-ignore", "-z", "--stdin", no=(1,),
                    data=os.fsencode(path) + b"\0")
    return (asked.yes, None) if asked.asked else (False, asked.failure)


def recorded(lines, ticket):
    """The paths of the `step-added` records of `ticket` among `lines`, its
    journal, since it last left CLASSIFY, in order."""
    paths = []
    for line in lines:
        if not isinstance(line, dict) or line.get("ticket") not in (None, ticket):
            continue
        if line.get("from") == "CLASSIFY":
            paths = []
        elif line.get("record") == ADDED and isinstance(line.get("path"), str):
            paths.append(line["path"])
    return paths


def carried(state):
    """`state`, or, at IDLE, where the header is reset, what its last entry
    carries: the ticket, its type, its version, its `steps` and its phase."""
    if state.get("phase", "IDLE") != "IDLE":
        return state
    history = state.get("history") or []
    last = history[-1] if history and isinstance(history[-1], dict) else {}
    return dict(state, phase=last.get("from"),
                **{key: last.get(key) for key in ("ticket", "tier", "graph", "steps")})


def _entered_code(state):
    """Did the ticket enter CODE since it last left CLASSIFY? Its history says
    so, and one that went back a phase did enter it: its code is there."""
    ticket, inside = carried(state).get("ticket"), False
    for entry in state.get("history") or []:
        if isinstance(entry, dict) and entry.get("ticket") in (None, ticket):
            inside = entry.get("from") != "CLASSIFY" and (inside or entry.get("to") == "CODE")
    return inside


def _answer(root, state, commits=False):
    """`(the steps, are they all there is to say?)`: not while the files of the
    ticket are still to be named."""
    now = carried(state)
    type_, steps = now.get("tier"), now.get("steps")
    known(type_, ())
    try:
        if steps is None:
            raise _Untold("the ticket's state has no `steps`")
        wrong = malformed(steps)
        if wrong:
            raise _Untold(wrong)
        ticket = now.get("ticket")
        files = _files(root, type_, ticket, steps["files"])
        if not files and not (type_ == "FEAT" and now.get("phase") == "DEFINE"):
            raise _Untold("no file is named, and %s" % {
                "BUG": "a BUG names them under `## Files` in its cause",
                "FEAT": "a FEAT names them in its Spec"}.get(
                    type_, "a %s names them with `--file` when it leaves CLASSIFY" % type_))
        data = _recorded(root, ticket, state)
        rules = rules_of(data)
        rows = owed(type_, files, rules, facts_of(root, data, files), steps["added"])
    except (_Untold, Unreadable, daw_config.Invalid) as why:
        added = steps["added"] if steps and not malformed(steps) else ()
        return _all(type_, added, "%s, so every step is owed" % shown(str(why))), True
    if _entered_code(state):
        try:
            more = [path for path in dict.fromkeys(
                recorded(daw_tests._journal(root, ticket), ticket) + list(changed(root, commits)))
                if path not in files]
        except ask.CouldNotAsk as why:
            if commits:
                raise
            return _all(type_, steps["added"], "the files the ticket changed are not known, so "
                        "every step is owed: %s" % shown(str(why))), True
        rows = _with(rows, type_, files, more, rules, facts_of(root, data, files + more),
                     steps["added"])
    return rows, bool(files)


def _all(type_, added, rule):
    """Every step of `type_`, and the `added` ones, for the same `rule`."""
    return [{"step": step, "rule": rule, "path": None}
            for step in STEPS if step in _every(type_) or step in added]


def _with(rows, type_, files, more, rules, facts, added):
    """`rows`, what `files` owe, and the steps that only `more` files bring. One
    that the type or the number of files asks for names a file of them too, so
    every step says which file it came with."""
    out = {row["step"]: row for row in rows}
    for row in owed(type_, files + more, rules, facts, added):
        if row["step"] not in out:
            out[row["step"]] = dict(row, path=row["path"] or _one_that_counts(more, rules, facts))
    return [out[step] for step in STEPS if step in out]


def _one_that_counts(paths, rules, facts):
    """The first of `paths` that is no documentation, and no test if there is one."""
    code = [path for path in paths if (kind_of(path, rules) or ("",))[0] != "documentation"]
    return next((path for path in code if not _match(path, facts["tests"])), code[0])


def malformed(steps):
    """Why `steps` is not what a state holds, `{files: [path], added: [step]}`,
    or None."""
    if not isinstance(steps, dict) or set(steps) != {"files", "added"} or not all(
            isinstance(steps[key], list) and all(isinstance(one, str) for one in steps[key])
            for key in steps):
        return "`steps` is not `{files: [path], added: [step]}`"
    try:
        known(TYPES[0], steps["added"])
    except ValueError as why:
        return "`steps` adds a step nobody knows: %s" % why
    return None


def _files(root, type_, ticket, box):
    """Every file the ticket names, once. `_Untold` when its cause or its Spec
    is there and does not say which."""
    import daw_state  # same directory
    if not daw_state.ticket_id_ok(ticket):
        raise _Untold("the ticket has no ID to find its documents by")
    files = list(box)
    if type_ == "BUG":
        files += named_by(root, RCA % ticket) or []
    for rel in SPECS:
        text = _text(root, rel % ticket)
        if text is not None:
            import validate_spec  # the one reader of what a Spec changes
            named = validate_spec._changed_files(text, daw_tests.blocks(text))
            if not named:
                raise _Untold("%s names no file" % (rel % ticket))
            files += named
    return list(dict.fromkeys(files))


def named_by(root, rel):
    """The files the cause `rel` names, or None when it is not there: the items
    `- <path>` under its `## Files`, the path in backticks or not. Raises a
    `ValueError` that says why for a cause that names none or holds another
    line there."""
    text = _text(root, rel)
    if text is None:
        return None
    files, inside = [], False
    for line in text.splitlines():
        if re.match(r"#{1,2}\s", line):
            inside = re.fullmatch(r"##\s+Files\s*", line) is not None
        elif inside and line.strip():
            item = re.fullmatch(r"- (`?)([^`]*[^`\s])\1\s*", line)
            if not item:
                raise _Untold("%s has a line under `## Files` that is not `- <path>`: %s"
                              % (rel, line.strip()[:80]))
            files.append(item.group(2))
    if not files:
        raise _Untold("no file is named under `## Files` in %s" % rel)
    return files


def _text(root, rel):
    """The text of the document `rel`, None when it is not there."""
    path = os.path.join(root, *rel.split("/"))
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise _Untold("%s cannot be read: it is not a regular file" % rel)
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as why:
        raise _Untold("%s cannot be read (%s)" % (rel, why.__class__.__name__))


def _recorded(root, ticket, state):
    """The settings the ticket recorded when it left CLASSIFY. At IDLE its state
    names none any more, and they are the ones its journal witnessed."""
    expected = state.get("config")
    if expected is None and state.get("phase", "IDLE") == "IDLE":
        name = daw_config.record_name(ticket)
        seen = [r.get("digest") for r in daw_tests._journal(root, ticket) if r.get("name") == name]
        try:
            with open(daw_config.record_path(root, ticket), encoding="utf-8") as fh:
                workspace = json.load(fh).get("workspace") or {}
            expected = {"digest": seen[-1], "workspace_sha": workspace.get("sha")}
        except (OSError, ValueError, AttributeError, IndexError):
            raise _Untold("the config %s recorded cannot be read" % ticket)
    return daw_config.verify_record(root, ticket, expected)


# ── The command ──────────────────────────────────────────────────────────────

def _of_id(root, ticket):
    """What the ticket `ticket` owes and whether that is all, as `_answer`.
    `Unreadable` when it has no state here, or none with steps."""
    import daw_state  # same directory
    path = daw_state.ticket_path(root, ticket) if daw_state.ticket_id_ok(ticket) else ""
    if not os.path.isfile(path):
        raise Unreadable("%s has no state here (daw/tickets/<ID>/state.json, on its branch)"
                         % ticket)
    state = daw_state._read_json(path) or {"phase": "?"}
    if state.get("phase") == "?":
        raise Unreadable("the state of %s cannot be read" % ticket)
    if carried(state).get("tier") not in TYPES:
        raise Unreadable("%s walks version 1 of the transition graph, whose tiers owe the gates of "
                         "their path and have no steps" % ticket)
    return _answer(root, state)


def main(args):
    """`daw steps`. Exit: 0 = printed · 2 = the ticket, the config or the
    built-in rules cannot be read, with the reason on stderr."""
    import daw_state  # same directory
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    if not os.path.isdir(root):
        print("daw steps: %s is not a folder" % shown(root), file=sys.stderr)
        return 2
    try:
        if args.ticket is not None:
            return _print(*_of_id(root, args.ticket))
        data = daw_config.load(root)
        rules, facts = rules_of(data), facts_of(root, data, args.file)
    except (daw_config.Invalid, Unreadable) as why:
        print("daw steps: %s" % shown(str(why)), file=sys.stderr)
        return 2
    return _print(owed(args.type, args.file, rules, facts, args.owe), bool(args.file), args.type)


def _print(rows, whole, type_="FEAT"):
    """Each step with its rule and its path; when they are not the whole answer
    yet, the other steps of `type_` too, as what a file could still ask for. Of
    a ticket, only a FEAT's is ever not whole: in DEFINE, before its Spec."""
    if not whole:
        have = {row["step"] for row in rows}
        rows = rows + [{"step": step, "rule": LATER, "path": None} for step in _every(type_)
                       if step not in have]
    for row in rows:
        path = "" if row["path"] is None else "  [%s]" % shown(row["path"])
        print("%-10s  %s%s" % (row["step"], row["rule"], path))
    return 0
