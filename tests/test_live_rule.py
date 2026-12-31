"""#234: a test looks at a running program through `tests/live.py` only.

`time.sleep`, `threading` and `subprocess.Popen` are how a test comes to wait a
fixed time, or to assume which of two things ends first, and then it fails on
the day the machine is slow. This reads the syntax tree of every file of
`tests/` and refuses the three outside `tests/live.py`, and outside `EXCEPTIONS`,
where one nobody needs any more is refused too.
"""
import ast
import os
import re

import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))

# What is refused, and what does its work.
USE = {
    "time.sleep": "wait for what has to happen, with `proc.wait(met, what)` of `live.start` or "
                  "`live.until(met, what)`",
    "threading": "run it as a program, with `live.start(argv)`",
    "subprocess.Popen": "`live.start(argv)`, which always ends what it starts",
}

# (path under tests/, the call, why). A path that ends in `/` is every file
# under it, and None is any of the three.
EXCEPTIONS = [
    ("fakecli.py", "time.sleep", "a stand-in for `gh`, `az` and `git` that answers late"),
    ("fixtures/fake_tool.py", "time.sleep", "the fake tool stays at work until it is let go"),
    ("fixtures/fake_tool.py", "subprocess.Popen", "the fake tool leaves a child running"),
    ("test_forge.py", "time.sleep", "it writes a stand-in for `gh` and `az` that answers late"),
    ("test_openspec_validator.py", "time.sleep",
     "it writes a stand-in for `openspec` that never answers"),
    ("repro/", None, "a reproduction is written before its fix, and stays as it was"),
    # Until they start, wait and read through `tests/live.py` (C7).
    ("test_daw_run.py", None, "not moved yet"),
    ("test_headless.py", None, "not moved yet"),
    ("test_parallel_blocks.py", None, "not moved yet"),
    ("test_specs_merge.py", None, "not moved yet"),
    ("test_ticket_lease.py", None, "not moved yet"),
    ("test_mutation_coverage.py", "subprocess.Popen", "not moved yet"),
]

# A call inside a program a test holds as text.
IN_TEXT = re.compile(r"\b(?:time\.sleep|threading\.\w+|subprocess\.Popen)\s*\(")


def refused(name):
    """Which of the three the dotted `name` is or goes through, or None."""
    return next((call for call in USE if (".%s." % call) in (".%s." % name)), None)


def dotted(node, names):
    """`a.b.c` of a name or an attribute, its first part as it was imported."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    parts.append(names.get(node.id, node.id) if isinstance(node, ast.Name) else "")
    return ".".join(reversed(parts))


def calls_of(source):
    """[(line, call)]: each place `source` calls or names one of the three."""
    tree = ast.parse(source)
    lines = source.splitlines()
    names, found, docs = {}, set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for one in node.names:
                if one.asname:
                    names[one.asname] = one.name
                found.add((node.lineno, refused(one.name)))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""          # `from . import x` names none
            for one in node.names:
                whole = "%s.%s" % (module, one.name)
                names[one.asname or one.name] = whole
                found.add((node.lineno, refused(whole)))
                if one.name == "*":
                    found |= {(node.lineno, c) for c in USE if c.startswith(module + ".")}
        elif isinstance(node, ast.Expr):
            docs.add(node.value)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Name, ast.Attribute)):
            found.add((node.lineno, refused(dotted(node, names))))
        elif (isinstance(node, ast.Constant) and isinstance(node.value, str)
              and node not in docs):
            for call in IN_TEXT.findall(node.value):
                # The line of the text that has it, or where the text starts.
                at = [n for n in range(node.lineno, node.end_lineno + 1) if call in lines[n - 1]]
                found |= {(n, refused(call.rstrip("( "))) for n in at or [node.lineno]}
    return sorted((line, call) for line, call in found if call)


def _covers(where, rel):
    return rel.startswith(where) if where.endswith("/") else rel == where


def problems(top, exceptions):
    """What is wrong under `top`, a sentence each: a call nobody excepted, and
    an exception nobody needs."""
    said, needed = [], set()
    for folder, _, files in sorted(os.walk(top)):
        for name in sorted(files):
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, top).replace(os.sep, "/")
            if not name.endswith(".py") or rel == "live.py":
                continue
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            for line, call in calls_of(source):
                excepted = {(where, only) for where, only, _ in exceptions
                            if only in (None, call) and _covers(where, rel)}
                needed |= excepted
                if not excepted:
                    said.append("tests/%s:%d: `%s` in a test: %s" % (rel, line, call, USE[call]))
    said += ["tests/%s has no %s any more: take it out of EXCEPTIONS"
             % (where, "`%s`" % only if only else "call of the three")
             for where, only, _ in exceptions if (where, only) not in needed]
    return said


def tree(tmp_path, **files):
    """A `tests/` of its own, `a__b` for `a/b.py`."""
    for name, text in files.items():
        path = tmp_path / (name.replace("__", "/") + ".py")
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return str(tmp_path)


# ── C5: the three are refused outside `live.py` and the exceptions ───────────

def test_c5_no_test_sleeps_starts_a_thread_or_leaves_a_program_running():
    said = problems(TESTS, EXCEPTIONS)
    assert not said, "\n" + "\n".join(said)


# Each way to write one of the three, with the line it is on. The names are put
# together here, so that this file holds none of them.
WAYS = [
    ("import time\n\ntime.{sleep}(1)\n", "time.sleep", [3]),
    ("import time as clock\nclock.{sleep}(1)\n", "time.sleep", [2]),
    ("def test():\n    from time import {sleep} as nap\n    nap(1)\n", "time.sleep", [2, 3]),
    ("from time import *\n", "time.sleep", [1]),
    ("import time\npause = time.{sleep}\n", "time.sleep", [2]),
    ("import headless\nheadless.time.{sleep}(1)\n", "time.sleep", [2]),
    ("import {threading}\n", "threading", [1]),
    ("import os\nfrom {threading} import Thread\n", "threading", [2]),
    ("import subprocess\nsubprocess.{Popen}(['x'])\n", "subprocess.Popen", [2]),
    ("import subprocess as sp\nreal = sp.{Popen}\n", "subprocess.Popen", [2]),
    ("from subprocess import run, {Popen}\n", "subprocess.Popen", [1]),
    # A program held as text: the line is the text's own.
    ("PROGRAM = '''\nimport time\ntime.{sleep}(5)\n'''\n", "time.sleep", [3]),
    ("CODE = 'import time; time.{sleep}(5)'\n", "time.sleep", [1]),
    ("CODE = 'import {threading}\\n' \\\n    '{threading}.Thread()'\n", "threading", [2]),
    ("CODE = f'{{x}}: subprocess.{Popen}(1)'\n", "subprocess.Popen", [1]),
]


@pytest.mark.parametrize("source, call, at", WAYS)
def test_c5_each_way_to_write_one_is_refused_naming_file_line_and_what_to_use(tmp_path, source,
                                                                             call, at):
    top = tree(tmp_path, test_new=source.format(sleep="sleep", Popen="Popen",
                                                threading="threading"))
    said = problems(top, [])
    assert len(said) == len(at), said
    for line, got in zip(at, said):
        assert got.startswith("tests/test_new.py:%d: `%s` " % (line, call)), got
        assert "live.start" in got, got


def test_c5_what_only_talks_about_them_or_uses_the_rest_of_a_module_passes(tmp_path):
    top = tree(tmp_path, test_new=(
        '"""It never calls time.{0}(1)."""\n'
        "import subprocess\nimport time\n\n"
        'def test():\n    """Nor subprocess.{1}(1)."""\n'
        "    # nor time.{0}(1)\n"
        "    assert time.monotonic() and subprocess.run(['x'])\n"
        "    assert 'time.{0} is not called'\n").format("sleep", "Popen"))
    assert problems(top, []) == []


def test_c5_an_exception_covers_its_file_and_its_call_and_no_other(tmp_path):
    naps = "import time\ntime.%s(1)\n" % "sleep"
    starts = "import subprocess\nsubprocess.%s(1)\n" % "Popen"
    top = tree(tmp_path, live=naps + starts, fake=naps + starts, other=naps,
               repro__test_one=naps, repro__live=starts)
    said = problems(top, [("fake.py", "time.sleep", "it stands in for a tool")])
    assert [s.split(": use")[0].split(" in a test")[0] for s in said] == [
        "tests/fake.py:4: `subprocess.Popen`", "tests/other.py:2: `time.sleep`",
        "tests/repro/live.py:2: `subprocess.Popen`", "tests/repro/test_one.py:2: `time.sleep`"]
    assert problems(top, [("fake.py", None, "any"), ("other.py", None, "any"),
                          ("repro/", None, "every file of it")]) == []


# ── C6: an exception whose file no longer has the call is red ────────────────

def test_c6_an_exception_nothing_needs_any_more_is_refused_naming_it(tmp_path):
    naps = "import time\ntime.%s(1)\n" % "sleep"
    top = tree(tmp_path, fake=naps, clean="x = 1\n", repro__test_one="x = 1\n")
    needed = ("fake.py", "time.sleep", "it stands in for a tool")
    assert problems(top, [needed]) == []
    for where, only in (("fake.py", "threading"), ("clean.py", None), ("gone.py", "time.sleep"),
                        ("repro/", None)):
        said, = problems(top, [needed, (where, only, "it was needed once")])
        assert "tests/%s" % where in said and "EXCEPTIONS" in said, said
        assert "`%s`" % only in said or only is None, said


def test_c6_every_exception_says_why():
    assert all(why.strip() for _, _, why in EXCEPTIONS)
