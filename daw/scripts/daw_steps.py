#!/usr/bin/env python3
"""The steps a change owes, by its type and by the paths it touches (#258).

`owed(type, files, rules, facts, added)` is the rule, and it is pure: no clock,
file, network or model, so the same question always has the same answer. The
rest of this module gathers what it is given: `rules_of`, the kinds of a path
(`daw/rules/path-rules.json` and `steps.paths` of `.daw/config.yml`);
`facts_of`, what only the disk and the config say; and `main`, `daw steps`.

It only informs: no ticket, gate or tier reads it yet.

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
import json
import os
import re
import stat
import sys
import unicodedata

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import daw_config  # noqa: E402 — the one reader of the settings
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
            owe([s for s in STEPS if type == "BUG" or s not in ONLY_BUG],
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


def known(type_, added):
    """`ValueError`, naming it, for a type or a step nobody knows."""
    for given, what, those in [(type_, "type", TYPES)] + [(s, "step", STEPS) for s in added]:
        if given not in those:
            raise ValueError("`%s` is not a %s (%s)" % (shown(given), what, ", ".join(those)))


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


# ── The command ──────────────────────────────────────────────────────────────

def main(args):
    """`daw steps`. Exit: 0 = printed · 2 = the config or the built-in rules
    cannot be read, with the reason on stderr."""
    import daw_state  # same directory
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    if not os.path.isdir(root):
        print("daw steps: %s is not a folder" % shown(root), file=sys.stderr)
        return 2
    try:
        data = daw_config.load(root)
        rules, facts = rules_of(data), facts_of(root, data, args.file)
    except (daw_config.Invalid, Unreadable) as why:
        print("daw steps: %s" % shown(str(why)), file=sys.stderr)
        return 2
    rows = owed(args.type, args.file, rules, facts, args.owe)
    if not args.file:
        have = {row["step"] for row in rows}
        rows += [{"step": step, "rule": LATER, "path": None} for step in STEPS
                 if step not in have and (args.type == "BUG" or step not in ONLY_BUG)]
    for row in rows:
        path = "" if row["path"] is None else "  [%s]" % shown(row["path"])
        print("%-10s  %s%s" % (row["step"], row["rule"], path))
    return 0
