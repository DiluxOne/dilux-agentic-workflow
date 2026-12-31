#!/usr/bin/env python3
"""What catches each fault of `scripts/mutate.py`, read from `scripts/catchers.d/` (#233).

One file per issue, `<issue>.txt`, as `scripts/totals.d/` is, so two pull
requests never edit the same one. A line that starts with `#` and holds no tab is
a comment (some faults are described as `#101: …`); any other is one catcher,
tab-separated, and a fault with several catchers has several lines:

    <the fault's description>⇥test⇥<pytest id>
    <the fault's description>⇥check⇥<unit>⇥<the check's text>

The key is the description, never the number, because numbers move with every
merge. The text of a check is its `bad "…"` as `verify_install.sh` declares it;
one that starts with a variable in a helper every unit shares (`have`,
`$label blocks…`) is written as it is printed, and compared exactly, so the same
helper going red for another label is not taken for it.

`mutate.py` judges a fault by these lines and `kill_map_ledger.py` asks which
checks they name. Both read them here, so they never disagree on what one means.
"""
import collections
import functools
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DIR_NAME = "catchers.d"

FILE_NAME = re.compile(r"^[0-9]+\.txt$")
TEST_ID = re.compile(r"^(tests/[A-Za-z0-9_./-]+\.py)((?:::[A-Za-z_][A-Za-z0-9_]*)+)(\[.+\])?$")
UNIT_START = re.compile(r"^if unit ([a-z0-9][a-z0-9-]*);", re.M)
# Where the code after the last unit starts: it belongs to no unit.
AFTER_UNITS = "\n# ── The units' account"
BAD = re.compile(r'\bbad\s+"((?:[^"\\]|\\.)*)"')
# What the shell puts something else in the place of. An unclosed `$(` is a
# message `BAD` cut at the quote inside it: the rest is whatever it printed.
EXPANSION = re.compile(r"(?<!\\)(?:\$\(\([^()]*\)\)|\$\([^()]*\)|\$\(.*\Z|\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*"
                       r"|\$[0-9@*#?])|(?<!\\)`(?:[^`\\]|\\.)*(?<!\\)`", re.S)
MARKS = ("✓", "✗", "–", "—")
ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Refused(Exception):
    """A line that says nothing usable, with its file and its number."""


# kind "test": `what` is the pytest id. kind "check": `unit`, and `what` its text.
Catcher = collections.namedtuple("Catcher", "kind what unit")


def is_line(raw):
    """Whether RAW, a line of a file, is meant to say something."""
    return bool(raw.strip()) and not (raw.startswith("#") and "\t" not in raw)


def line_of(label, catcher):
    """The line of `catchers.d/` that says CATCHER catches the fault LABEL."""
    if catcher.kind == "test":
        return "\t".join((label, "test", catcher.what))
    return "\t".join((label, "check", catcher.unit, catcher.what))


# ── The suite's checks, read from its source ─────────────────────────────────

def unit_texts(suite):
    """{unit: its text} of `verify_install.sh`, and under None the code outside every unit."""
    starts = [(m.start(), m.group(1)) for m in UNIT_START.finditer(suite)]
    if not starts:
        return {None: suite}
    end = suite.find(AFTER_UNITS, starts[-1][0])
    end = len(suite) if end < 0 else end
    bounds = [s for s, _ in starts[1:]] + [end]
    out = {None: suite[:starts[0][0]] + suite[end:]}
    for (start, name), stop in zip(starts, bounds):
        out[name] = out.get(name, "") + suite[start:stop]
    return out


@functools.lru_cache(maxsize=8)
def declared(suite):
    """{unit or None: the texts of its `bad`s, in order}, None being the shared helpers."""
    return {unit: tuple(dict.fromkeys(m.group(1).strip() for m in BAD.finditer(text)))
            for unit, text in unit_texts(suite).items()}


def _literal(piece):
    return re.sub(r"\\([\\\"`$])", r"\1", piece)


@functools.lru_cache(maxsize=None)
def pattern(text):
    """(expression, how many literal characters it holds) of a declared text."""
    parts, at, size = [], 0, 0
    for m in EXPANSION.finditer(text):
        piece = _literal(text[at:m.start()])
        parts += [re.escape(piece), ".*"]
        size += len(piece)
        at = m.end()
    piece = _literal(text[at:])
    return re.compile("".join(parts) + re.escape(piece), re.S), size + len(piece)


def as_printed(text):
    """Whether TEXT, a declared one, can only be written as it is printed."""
    return bool(EXPANSION.match(text))


def satisfies(text, printed):
    """Whether what a check PRINTED is an instance of the declared TEXT."""
    rx, size = pattern(text)
    # The space before a variable that printed nothing went with the line's end.
    return size > 0 and bool(rx.fullmatch(printed) or rx.fullmatch(printed + " "))


def names(text, bad):
    """Whether a line whose text is TEXT names the declared BAD."""
    return text == bad or (as_printed(bad) and satisfies(bad, text))


def reds(stdout):
    """Each `✗` a run of the suite printed: its first line, and that line with the
    ones under it, for a message whose variable carried a newline."""
    out, block = [], None
    for raw in stdout.splitlines():
        ln = ANSI.sub("", raw)
        body = ln.strip()
        if body.startswith(MARKS):
            block = None
            if body.startswith("✗"):
                block = [body[1:].strip()]
                out.append(block)
        elif block is not None:
            block.append(ln)
    return [(b[0], "\n".join(b).strip()) for b in out]


def says(text, red, unit, suite):
    """Whether RED, one item of `reds()` from UNIT, is the check TEXT names.

    A text the suite declares as it stands matches with its variables as
    whatever they printed, unless another `bad` of the unit says it more
    exactly: then the red one is that other check. Any other text is a printed
    one, and has to be the same."""
    first, whole = red
    bads = declared(suite)
    here = bads.get(unit, ()) + bads.get(None, ())
    if text not in here or text in bads.get(None, ()) and as_printed(text):
        return first == text
    fits = [b for b in here if satisfies(b, first) or satisfies(b, whole)]
    return text in fits and pattern(text)[1] == max(pattern(b)[1] for b in fits)


def text_for(red, unit, suite):
    """The text a line writes for RED, one item of `reds()` from UNIT, or None."""
    first, whole = red
    bads = declared(suite)
    fits = [(pattern(b)[1], b, shared)
            for shared, group in ((False, bads.get(unit, ())), (True, bads.get(None, ())))
            for b in group if satisfies(b, first) or satisfies(b, whole)]
    if not fits:
        return None
    _, text, shared = max(fits, key=lambda f: f[0])
    text = first if shared and as_printed(text) else text
    return None if "\t" in text or not text.strip() else text


# ── The lines ────────────────────────────────────────────────────────────────

def _check_test(what, root, where):
    m = TEST_ID.match(what)
    if not m or ".." in m.group(1).split("/"):
        raise Refused("%s: %r is not a pytest id of tests/ (tests/<file>.py::<test>)" % (where, what))
    path = os.path.join(root, *m.group(1).split("/"))
    if not os.path.isfile(path):
        raise Refused("%s: there is no test file %s" % (where, m.group(1)))
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    names_ = m.group(2).split("::")[1:]
    for i, name in enumerate(names_):
        word = "def" if i == len(names_) - 1 else "class"
        if not re.search(r"^\s*(?:async\s+)?%s %s\b" % (word, name), text, re.M):
            raise Refused("%s: %s has no `%s %s`" % (where, m.group(1), word, name))


def parse(text, name, labels, suite, units, root=ROOT):
    """[(label, Catcher)] of one file's TEXT. LABELS, the faults of the list, and
    UNITS, the pinned ones, are what a line may name."""
    out = []
    for no, raw in enumerate(text.splitlines(), 1):
        if not is_line(raw):
            continue
        where = "%s/%s:%d" % (DIR_NAME, name, no)
        fields = raw.split("\t")
        if not ((len(fields) == 3 and fields[1] == "test")
                or (len(fields) == 4 and fields[1] == "check")) or not all(f.strip() for f in fields):
            raise Refused("%s: %r is not `<fault>⇥test⇥<pytest id>` or "
                          "`<fault>⇥check⇥<unit>⇥<the check's text>`" % (where, raw))
        label = fields[0]
        if label not in labels:
            raise Refused("%s: no fault of scripts/mutate.py is described as %r" % (where, label))
        if fields[1] == "test":
            _check_test(fields[2], root, where)
            out.append((label, Catcher("test", fields[2], None)))
            continue
        unit, what = fields[2], fields[3]
        if unit not in units:
            raise Refused("%s: %s is not a unit scripts/totals.d/ pins" % (where, unit))
        bads = declared(suite)
        shared = bads.get(None, ())
        if not (what in bads.get(unit, ()) or any(names(what, b) for b in bads.get(unit, ()))
                or what in [b for b in shared if not as_printed(b)]
                or any(as_printed(b) and what != b and satisfies(b, what) for b in shared)):
            raise Refused("%s: unit %s has no check that says %r (a shared helper's that starts "
                          "with a variable is written as it is printed)" % (where, unit, what))
        out.append((label, Catcher("check", what, unit)))
    return out


def read(labels, suite, units, root=ROOT, directory=None):
    """{fault: its Catchers} from every file of `catchers.d/`; none when there is no such directory."""
    directory = directory or os.path.join(root, "scripts", DIR_NAME)
    if not os.path.isdir(directory):
        return {}
    labels = set(labels)
    lines, seen = {}, {}
    entries = sorted(os.listdir(directory))
    for name in entries:
        if not FILE_NAME.match(name) or not os.path.isfile(os.path.join(directory, name)):
            raise Refused("%s/%s: only <issue>.txt is read here" % (DIR_NAME, name))
    for name in sorted(entries, key=lambda n: (int(n[:-4]), n)):
        with open(os.path.join(directory, name), encoding="utf-8") as fh:
            for label, catcher in parse(fh.read(), name, labels, suite, units, root):
                if (label, catcher) in seen:
                    raise Refused("%s/%s: the line %r is already in %s"
                                  % (DIR_NAME, name, line_of(label, catcher), seen[label, catcher]))
                seen[label, catcher] = name
                lines.setdefault(label, []).append(catcher)
    return lines
