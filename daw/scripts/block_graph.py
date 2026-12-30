#!/usr/bin/env python3
"""The order of a spec's blocks, as code reads it (#118).

Each `## Block N` of a FEATURE spec says what it waits for in one line, right
under its heading:

    **Depends on:** none
    **Depends on:** 1, 3

This module is the one reader of that line, for the validator
(`validate_spec.py`: F-SPEC-11, 17, 18 and 19) and the scheduler
(`daw_blocks.py`), so the order the validator approved is the order CODE runs.
The files of a block come from `daw_tests.blocks`, the parser the hook and
`daw test` read them with.

It is text in, answers out: nothing here runs a command, reads a file or
writes one.
"""
import hashlib
import os
import posixpath
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

LABEL = "**Depends on:**"
# Bold or plain, the colon inside the bold or after it.
_LINE = re.compile(r"^[ \t]*(?:\*\*Depends on:\*\*|\*\*Depends on\*\*[ \t]*:|Depends on:)"
                   r"[ \t]*(.*?)[ \t]*$", re.MULTILINE | re.IGNORECASE)
_NUMBER = re.compile(r"(?:Block[ \t]+)?([0-9]{1,6})", re.IGNORECASE)
# Where a block's own text ends: the next heading of its level or above.
_NEXT = re.compile(r"^#{1,2}[ \t]", re.MULTILINE)


def _depends(body):
    """`(numbers, None)` of a block's `Depends on:` line, or `(None, why)`."""
    nxt = _NEXT.search(body)
    found = _LINE.findall(body[:nxt.start()] if nxt else body)
    if not found:
        return None, "it has no `Depends on:` line"
    if len(found) > 1:
        return None, "it has %d `Depends on:` lines" % len(found)
    value = found[0].strip("`").strip().rstrip(".").strip()
    if value.lower() == "none":
        return [], None
    numbers = [_NUMBER.fullmatch(part.strip()) for part in value.split(",")]
    if not all(numbers):
        return None, "`Depends on: %s` is not `none` or block numbers" % found[0][:60]
    return sorted({int(m.group(1)) for m in numbers}), None


def read(spec_text):
    """Every block of the spec, in the order it writes them: `[{number, name,
    depends, why, files, digest}]`. `depends` is None, and `why` says why,
    when its line cannot be read."""
    import daw_tests      # same directory; the one parser of a block's files
    import validate_spec  # same directory; the one parser of a block's heading
    out = []
    for head, (_, body), parsed in zip(validate_spec.BLOCK_HEAD.finditer(spec_text),
                                       validate_spec._blocks(spec_text),
                                       daw_tests.blocks(spec_text)):
        depends, why = _depends(body)
        out.append({"number": parsed["number"], "name": (head.group(2) or "").strip(),
                    "depends": depends, "why": why,
                    "files": sorted({normal(f) for f in parsed["files"]}),
                    "digest": hashlib.sha256((head.group(0) + body).encode("utf-8")).hexdigest()})
    return out


def normal(path):
    """A listed path as two blocks are compared by it: `./a//b.py` is `a/b.py`."""
    return posixpath.normpath(path.replace("\\", "/"))


# ── What can be wrong with the order ─────────────────────────────────────────

def unreadable(blocks):
    """`[(number, why)]` of the blocks whose `Depends on:` cannot be read."""
    return [(b["number"], b["why"]) for b in blocks if b["depends"] is None]


def repeated(blocks):
    """The block numbers the spec declares more than once."""
    numbers = [b["number"] for b in blocks]
    return sorted({n for n in numbers if numbers.count(n) > 1})


def missing(blocks):
    """`[(number, target)]`: a dependency on a block the spec does not have."""
    have = {b["number"] for b in blocks}
    return [(b["number"], t) for b in blocks for t in b["depends"] or [] if t not in have]


def _edges(blocks):
    """`{number: [the blocks it waits for]}`, the ones the spec has."""
    out = {b["number"]: [] for b in blocks}
    for b in blocks:
        out[b["number"]] += [t for t in b["depends"] or [] if t in out]
    return out


def reach(blocks):
    """`{number: every block it waits for, directly or through others}`."""
    edges, out = _edges(blocks), {}
    for number in edges:
        seen, todo = set(), list(edges[number])
        while todo:
            t = todo.pop()
            if t not in seen:
                seen.add(t)
                todo += edges[t]
        out[number] = seen
    return out


def cycle(blocks):
    """The blocks of one cycle, its first repeated at the end, or None: the
    shortest one through the lowest-numbered block that is in any."""
    edges, reached = _edges(blocks), reach(blocks)
    start = min((n for n in reached if n in reached[n]), default=None)
    if start is None:
        return None
    came, todo = {}, [start]
    while todo:
        at = todo.pop(0)
        for t in sorted(edges[at]):
            if t == start:
                back = [at]
                while back[-1] != start:
                    back.append(came[back[-1]])
                return back[::-1] + [start]
            if t not in came:
                came[t] = at
                todo.append(t)
    return None


def shared_files(blocks):
    """`[(number, number, path)]`: a path two blocks list when neither waits
    for the other, directly or through others, so they may run at once. Asks
    for a sound order."""
    reached, out = reach(blocks), []
    for i, a in enumerate(blocks):
        for b in blocks[i + 1:]:
            one, two = sorted((a["number"], b["number"]))
            if one in reached[two] or two in reached[one]:
                continue
            out += [(one, two, path) for path in a["files"] if path in b["files"]]
    return sorted(out)


def sound(blocks):
    """Can the blocks be put in an order? (every line read, every target
    there, each number once, no cycle)."""
    return bool(blocks) and not (unreadable(blocks) or repeated(blocks) or missing(blocks)
                                 or cycle(blocks))
