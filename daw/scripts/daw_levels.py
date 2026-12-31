#!/usr/bin/env python3
"""The levels of a project's tests, `tests.levels` in `.daw/config.yml` (#250).

`unit`, `integration` and `e2e`: for each, where its tests are (`paths`), which
changed files ask for one (`asks`), how it runs (`command`, `select`), the
ticket that sets it up (`ticket`) and whether a missing one stops a ticket
(`blocks`); or, alone, why the project needs none (`none`). A level with
`asks` and no `paths` is asked for and not set up yet.

This is the one reader of the levels: whoever needs one takes it from here,
with every key there. Who may set what, that `none` stands alone, and that a
repository drops nothing its organization asks for, are the config reader's
rules (`daw_config`), so an invalid level is refused before it gets here.

It only reads: it runs no level's command and writes nothing.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import daw_config  # noqa: E402 — the one reader of the settings

LEVELS = ("unit", "integration", "e2e")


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
