"""What every test shares: git cleans nothing up by itself (#248).

A commit, a push or a fetch may start `git maintenance` behind it, which
removes files of `.git` while a test copies, compares or deletes them, and the
test fails with nothing wrong in what it tests. pytest loads this before any
test, so both settings are there for every test and every process one starts:

- `GIT_CONFIG_COUNT` with its keys and values, which git reads whatever
  `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_NOSYSTEM` say. They come after the ones
  the machine already passes, which are kept, and so they win.
- `GIT_TEMPLATE_DIR`, a folder whose `config` every new repository takes. Git
  itself drops the variables above when it starts another git in another
  repository (the receiving side of a push), and so does `check_facts.py`.

A test that gives a process an environment of its own builds it from
`os.environ`, or with `only()` when it wants nothing else of the machine:
`tests/test_git_maintenance_rule.py` holds that.
"""
import atexit
import os
import shutil
import tempfile

OFF = (("maintenance.auto", "false"), ("gc.auto", "0"))
COUNT, KEY, VALUE = "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_%d", "GIT_CONFIG_VALUE_%d"


def variables(environ):
    """The variables that add `OFF` to what `environ` already gives git."""
    given = int(environ.get(COUNT) or 0)
    out = {name: environ[name] for n in range(given) for name in (KEY % n, VALUE % n)
           if name in environ}
    for n, (key, value) in enumerate(OFF, given):
        out.update({KEY % n: key, VALUE % n: value})
    out[COUNT] = str(given + len(OFF))
    return out


def template(top):
    """`top` as the folder a new repository is copied from: the two keys, and
    the empty folders of git's own that some tests write in."""
    for folder in ("hooks", "info"):
        os.mkdir(os.path.join(top, folder))
    with open(os.path.join(top, "config"), "w", encoding="utf-8") as fh:
        fh.write("[maintenance]\n\tauto = false\n")
        fh.write("[gc]\n\tauto = 0\n")
    return top


def _shared():
    top = tempfile.mkdtemp(prefix="daw-tests-git-template-")
    atexit.register(shutil.rmtree, top, ignore_errors=True)
    return dict(variables(os.environ), GIT_TEMPLATE_DIR=template(top))


SHARED = _shared()
os.environ.update(SHARED)


def only(**values):
    """An environment with nothing but `values` and the shared setting."""
    return {**values, **SHARED}
