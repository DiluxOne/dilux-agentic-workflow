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

It only reads: it runs no level's command and writes nothing.
"""
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import daw_config  # noqa: E402 — the one reader of the settings

LEVELS = ("unit", "integration", "e2e")

NAMED = re.compile(r"`([^`]+)`")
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
            named = list(NAMED.finditer(item))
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
