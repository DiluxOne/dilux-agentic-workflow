#!/usr/bin/env python3
"""Running the project's own tests, in one place (#114).

Until #114 DAW never ran a suite: every receipt about tests attested a REPORT
the model wrote. `tests.local` in `.daw/config.yml` names the command, and this
module runs it and records what happened:

- With `tests.levels` set (#253), each test of a block runs with the command of
  the level the spec marks it with (`groups`), and the receipts record, under
  `levels`, the command, the tests and the run of each one. F-VER-09 reads them
  (`daw_levels.verify_findings`). The whole suite is `tests.local.command`'s.
- `daw test red <block>` (`red`): every test the spec's **Required tests** of
  that block names has to exist (its file matches `tests.local.paths` or the
  `paths` of its level in `tests.levels`, is on disk, and holds the test's name)
  and, run alone, has to FAIL. The receipt
  `test-red-<block>.json` records the command, the selection, the exit code,
  the duration and the failing tests. Until it exists the pre hook refuses a
  write to the block's production files.
- `daw test green <block>` (`green`): the block's tests together, then the
  whole command with no selection, both have to pass. The receipt
  `test-green-<block>.json` records both runs and the sha256 of every
  production file of every block, which F-VER-07 compares at VERIFY: a file
  changed after the run makes the receipt stale.
- A command that cannot start (not installed, not executable, exit 126 or 127)
  leaves a `skipped` receipt with the reason and exit 3. Under
  `tests.local.required: true` skipped is not proven, at the hook and at
  VERIFY; otherwise it is reported.

What stays the model's report: the counts of `validate_tests.py` (F-VER-01/06
read the verdict it wrote), and coverage unless `tests.coverage` is set: then
`green` hands the whole suite's run to `daw_coverage.record` (#155), which
reads the report the command wrote, and F-VER-08 judges it.

The command runs as an argument list, never through a shell; a test identifier
is one argument, and one that starts with `-` or holds a NUL is refused. The
receipt keeps the failing tests' names and a failure tail capped at 4 KB, never
the full output. Receipts are written in the ticket's `receipts/` and witnessed
in its journal through `daw_receipt`, so a receipt with no journal line is one
no DAW run wrote.

Reading (`settings`, `blocks`, `block_in_progress`, `read_receipt`,
`verify_findings`) never runs anything: the pre hook calls it on every write.

Exit of `red`/`green`: 0 = the receipt is written · 2 = refused (a test missing,
passing when it must fail, failing when it must pass, or no config) · 3 =
skipped, the command could not start.
"""
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import daw_config  # noqa: E402 — the one reader of the settings
import daw_levels  # noqa: E402 — the one reader of the test levels
import daw_receipt  # noqa: E402 — the one receipt writer
import daw_state  # noqa: E402 — the one answer to "where"
import daw_test_names  # noqa: E402 — which tests a file's text defines

SPECS = os.path.join("docs", "daw", "specs")
TAIL_BYTES = 4096
TAIL_LINES = 20
FAILURE_LINE = re.compile(r"FAIL|ERROR|panic")
NOT_STARTED = (126, 127)


class Refused(Exception):
    """What `red` or `green` refuses, said to the person."""


# ── Settings ─────────────────────────────────────────────────────────────────

def settings(root):
    """`tests.local` of the effective config, or None when no `command` is set.

    Its `paths` hold those of every level of `tests.levels` too (#250), so a
    level's test files are test files wherever this is read; the mapping the
    config holds is never changed. Raises `daw_config.Invalid` when the config
    cannot be read.
    """
    data = daw_config.load(root) or {}
    local = (data.get("tests") or {}).get("local") or {}
    if not isinstance(local.get("command"), str) or not local["command"].strip():
        return None
    levels = daw_levels.levels_of(data) or {}
    of_levels = [p for level in levels.values() for p in level["paths"]]
    if not of_levels:
        return local
    return dict(local, paths=list(dict.fromkeys((local.get("paths") or []) + of_levels)))


def settings_coverage(root):
    """`tests.coverage` (#155), `floor` defaulted, or None when not set.

    Raises `daw_config.Invalid` when the config cannot be read.
    """
    import daw_coverage  # same directory; it imports this module
    return daw_coverage.settings(root)


def required(root):
    """`tests.local.required`, False when it cannot be read."""
    try:
        data = daw_config.load(root) or {}
    except daw_config.Invalid:
        return False
    return ((data.get("tests") or {}).get("local") or {}).get("required") is True


# ── The spec: blocks, files and tests ────────────────────────────────────────

def _glob_re(pattern):
    """A glob as a regular expression: `**` any number of folders, `*` and `?`
    inside one. The one matcher of this module."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + r"\Z")


def is_test_file(rel, paths):
    rel = rel.replace(os.sep, "/").lstrip("/")
    return any(_glob_re(p).match(rel) for p in (paths or []) if isinstance(p, str))


def _first_token(item):
    """The bullet's first token in backticks, else its first word."""
    m = re.search(r"`([^`]+)`", item)
    if m:
        return m.group(1).strip()
    return item.split()[0].strip(",;:") if item.split() else ""


def _norm(rel):
    rel = rel.replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    return rel


def spec_path(root, ticket):
    return os.path.join(root, SPECS, "spec-%s.md" % ticket)


def blocks(spec_text):
    """`[{number, files, tests}]` of every `## Block N`, read with
    `validate_spec`'s own parsing."""
    import validate_spec  # same directory; imported here, the hook reads it rarely
    out = []
    for m_body in zip(validate_spec.BLOCK_HEAD.finditer(spec_text),
                      validate_spec._blocks(spec_text)):
        head, (_, body) = m_body
        files = [_norm(_first_token(b)) for b in validate_spec._bullets(
            validate_spec._part(body, "Files"))]
        tests = [_first_token(b) for b in validate_spec._bullets(
            validate_spec._part(body, "Required tests"))]
        out.append({"number": int(head.group(1)), "files": [f for f in files if f],
                    "tests": [t for t in tests if t]})
    return out


def read_blocks(root, ticket):
    """The blocks of `ticket`'s spec, each with its `levels` too: the one level
    each of its `tests` says, None for one with no mark or with two. Raises
    Refused when the spec cannot be read."""
    path = spec_path(root, ticket)
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        raise Refused("the spec %s cannot be read" % os.path.relpath(path, root))
    out, marks = blocks(text), iter(daw_levels.tests_of(text))
    for block in out:             # both read the bullets in the order of the text
        said = [next(marks)["levels"] for _ in block["tests"]]
        block["levels"] = [levels[0] if len(levels) == 1 else None for levels in said]
    return out


def groups(block, local, levels):
    """How the tests of a block run: `[(level, settings, the block with only
    those tests)]`, in the order of the levels and then the tests that say no
    single one, whose level is None. `levels` is what `daw_levels.settings`
    gives. With none declared it is one group, the block under `tests.local`."""
    if levels is None:
        return [(None, local, block)]
    marked = list(zip(block["tests"], block["levels"]))
    out = []
    for level in (*daw_levels.LEVELS, None):
        tests = [test for test, said in marked if said == level]
        if tests:
            out.append((level, _settings_at(local, levels.get(level) or {}),
                        dict(block, tests=tests)))
    return out


def _settings_at(local, given):
    """`tests.local` with what a level sets of its own. A level with a command
    and no `select` never takes the other runner's: `{tests}` is the default."""
    own = {key: given[key] for key in ("command", "select", "paths") if given.get(key)}
    if "command" in own:
        own.setdefault("select", "{tests}")
    return dict(local, **own)


def _at(level, why):
    return why if level is None else "the level `%s`: %s" % (level, why)


def production_files(block, paths):
    return [f for f in block["files"] if not is_test_file(f, paths)]


def find_block(all_blocks, number):
    for b in all_blocks:
        if b["number"] == number:
            return b
    raise Refused("the spec has no Block %s (it has %s)"
                  % (number, ", ".join(str(b["number"]) for b in all_blocks) or "none"))


# ── The ticket and the block in progress ─────────────────────────────────────

def current_ticket(root):
    """The ticket this checkout works on, or None."""
    kind, path, ticket = daw_state.resolve(root)
    if ticket:
        return ticket
    if kind == "legacy" and path:
        try:
            with open(path, encoding="utf-8") as fh:
                return (json.load(fh) or {}).get("ticket")
        except (OSError, ValueError, AttributeError):
            return None
    return None


def _journal(root, ticket):
    return daw_receipt.records(daw_receipt.location(root, ticket)[1])


def block_in_progress(root, state):
    """The number of the block in progress, from the last `block` record of the
    ticket's journal: `N/M` means block N is done, so N+1 is in progress; no
    record is block 1; a marker cleared after it was set is none (None). In a
    block's own run (#118) it is that block: several are in progress then."""
    own = daw_state.block_number(daw_state.run_block())
    if own is not None:
        return own
    ticket = (state or {}).get("ticket")
    recs = [r for r in _journal(root, ticket)
            if r.get("record") == "block" and r.get("ticket") in (None, ticket)]
    if not recs:
        return 1
    last = recs[-1].get("block")
    if not last:
        return None if any(r.get("block") for r in recs) else 1
    m = re.match(r"^(\d+)/\d+$", str(last))
    return int(m.group(1)) + 1 if m else 1


# ── Receipts ─────────────────────────────────────────────────────────────────

def receipt_name(kind, number):
    return "test-%s-%s.json" % (kind, number)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def write_receipt(root, ticket, name, body):
    """Write the receipt and witness it in the ticket's journal. Returns its
    path relative to `root`."""
    folder, _, _ = daw_receipt.location(root, ticket)
    os.makedirs(folder, exist_ok=True)
    data = (json.dumps(body, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path = os.path.join(folder, name)
    with open(path, "wb") as fh:
        fh.write(data)
    daw_receipt.witness(root, name, {"ticket": ticket, "sha256": _sha(data)})
    return os.path.relpath(path, root).replace(os.sep, "/")


def read_receipt(root, ticket, kind, number):
    """The receipt `test-<kind>-<number>.json` when the journal's last witness
    of it names its bytes, else None (absent, or no DAW run wrote it)."""
    return read_named(root, ticket, receipt_name(kind, number))


def read_named(root, ticket, name):
    """The receipt `name` of the ticket's `receipts/`, read as `read_receipt`
    reads one: None unless the journal's last witness of it names its bytes."""
    folder, _, _ = daw_receipt.location(root, ticket)
    try:
        with open(os.path.join(folder, name), "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    seen = [r for r in _journal(root, ticket)
            if r.get("record") == "receipt" and r.get("name") == name]
    if not seen or seen[-1].get("sha256") != _sha(data):
        return None
    try:
        body = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def file_digest(root, rel):
    try:
        with open(os.path.join(root, *rel.split("/")), "rb") as fh:
            return _sha(fh.read())
    except OSError:
        return None


# ── Running ──────────────────────────────────────────────────────────────────

def _check_ids(ids):
    for t in ids:
        if t.startswith("-") or "\0" in t:
            raise Refused("the test identifier %r is refused: one that starts with `-` would "
                          "be read as an option, and a NUL cannot be an argument" % t)


def argv_for(local, ids=None):
    """The command as an argument list; with `ids`, `select` added, `{tests}`
    replaced by the identifiers, each its own argument."""
    argv = shlex.split(local["command"])
    if ids is None:
        return argv
    _check_ids(ids)
    for tok in shlex.split(local.get("select") or "{tests}"):
        if tok == "{tests}":
            argv += list(ids)
        elif "{tests}" in tok:
            argv.append(tok.replace("{tests}", "|".join(ids)))
        else:
            argv.append(tok)
    return argv


def run(root, local, ids=None, should_stop=None):
    """One run: `{argv, exit_code, duration_s, output}` or, when the command
    cannot start, `{argv, skipped: reason}`. A timeout is a failure, and
    never a red one: `red` refuses it. `should_stop` (#118), asked twice a
    second, ends it as a timeout does, with its reason."""
    argv = argv_for(local, ids)
    limit = int(local.get("timeout-minutes") or 10) * 60
    start = time.monotonic()
    if not argv:
        return {"argv": argv, "skipped": "`tests.local.command` is empty"}
    try:
        # Its own process group, so a timeout kills the runner's children too:
        # one left holding the pipes would keep the wait going past the limit.
        proc = subprocess.Popen(argv, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, start_new_session=os.name == "posix")
    except (FileNotFoundError, PermissionError, NotADirectoryError) as exc:
        return {"argv": argv, "skipped": "`%s` could not start: %s"
                % (argv[0], exc.strerror or type(exc).__name__)}
    while True:
        left = start + limit - time.monotonic()
        try:
            stdout, stderr = proc.communicate(timeout=max(0.01, min(left, 0.5) if should_stop
                                                          else left))
            break
        except subprocess.TimeoutExpired:
            why = should_stop() if should_stop else None
            if not why and time.monotonic() < start + limit:
                continue
        _kill(proc)
        return {"argv": argv, "exit_code": None, "duration_s": round(time.monotonic() - start, 3),
                "output": why or "timed out after %d minute(s)" % (limit // 60), "timeout": True}
    out = (stdout or b"").decode("utf-8", "replace") + (stderr or b"").decode("utf-8", "replace")
    if proc.returncode in NOT_STARTED:
        return {"argv": argv, "skipped": "`%s` exited %d: the command could not start (%s)"
                % (argv[0], proc.returncode, _tail(out).strip()[:200])}
    return {"argv": argv, "exit_code": proc.returncode,
            "duration_s": round(time.monotonic() - start, 3), "output": out}


def _kill(proc):
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=5)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass


def _tail(output):
    """The output's lines that name a failure, else its last lines; 4 KB at most."""
    lines = output.splitlines()
    named = [ln for ln in lines if FAILURE_LINE.search(ln)]
    text = "\n".join(named or lines[-TAIL_LINES:])
    data = text.encode("utf-8")
    if len(data) > TAIL_BYTES:
        text = data[:TAIL_BYTES].decode("utf-8", "ignore")
    return text


def _test_exists(root, tid, paths):
    """Is the test `tid` there: its file a test file under `paths`, on disk,
    holding its name? `path::name` names both; a bare name is looked for in
    every test file of the block (passed as `paths` candidates by the caller)."""
    path, sep, rest = tid.partition("::")
    path = _norm(path)
    return bool(sep) and is_test_file(path, paths) and holds_test(root, path, rest)


def names_test(text, test):
    """Does the text of a file hold the name of `test`: its last `::` part, the
    parameters in `[…]` left out?"""
    name = test.rsplit("::", 1)[-1].split("[", 1)[0]
    return bool(name) and re.search(
        r"(?<![\w])%s(?![\w])" % re.escape(name), text) is not None


def holds_test(root, path, test):
    """Is `path` a regular file under `root` that holds the name of `test`? The
    one answer to whether a test is there: it is looked up, never run.
    `names_test` is the same question of a file read from a commit."""
    full = os.path.join(root, *path.split("/"))
    if not os.path.isfile(full):
        return False
    try:
        with open(full, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return False
    return names_test(text, test)


# What `looked_up` says of a test.
THERE, OUTSIDE, MISSING, SKIPPED = "there", "outside", "missing", "skipped"
UNREAD, UNPARSED = "unread", "unparsed"


def looked_up(root, test):
    """`(what, its sentence)`: is the test `path::name` in this checkout, and not
    skipped in its source? THERE, or what it is instead: OUTSIDE the checkout (a
    symlink too), MISSING, SKIPPED, in a file of a language `daw_test_names`
    reads that does not parse (UNPARSED), or in one nobody could read (UNREAD).
    Nothing is run. Asked of a contract's test (V8-contracts) and of a
    criterion's (`daw whole`)."""
    path, _, _ = test.partition("::")
    top = os.path.realpath(root)
    full = os.path.realpath(os.path.join(top, path))
    if os.path.commonpath([top, full]) != top:
        return OUTSIDE, "is outside this checkout"
    if not os.path.isfile(full):
        return MISSING, "is not there"
    try:
        with open(full, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as why:
        return UNREAD, "could not be read (%s)" % type(why).__name__
    if not names_test(text, test):
        return MISSING, "is not there"
    try:
        tests = daw_test_names.tests_of(path, text)
    except daw_test_names.Unreadable as why:
        return UNPARSED, "cannot be parsed: %s" % why
    name = test.rsplit("::", 1)[-1].split("[", 1)[0]
    runs = [not skipped for found, skipped in tests or [] if found == name]
    if runs and not any(runs):
        return SKIPPED, "is skipped"
    return THERE, "is there"


def missing_tests(root, block, paths):
    """The block's required tests that are not there."""
    test_files = [f for f in block["files"] if is_test_file(f, paths)]
    missing = []
    for tid in block["tests"]:
        if "::" in tid:
            ok = _test_exists(root, tid, paths)
        else:
            ok = any(_test_exists(root, "%s::%s" % (f, tid), paths) for f in test_files)
        if not ok:
            missing.append(tid)
    return missing


def _positional(local):
    """Does `select` hand the identifiers over as positional arguments: `{tests}`
    a token of its own, after no option (`{tests}` for pytest, not `-run {tests}`)?
    A runner reads those as paths, so a bare name has to carry its file."""
    toks = shlex.split(local.get("select") or "{tests}")
    for i, tok in enumerate(toks):
        if tok == "{tests}":
            return i == 0 or not toks[i - 1].startswith("-")
    return False


def _name_only(tid):
    """`path::name` as the name alone: `path::name` is a pytest node id, and a
    runner that selects by name (go's `-run`, jest's `--testNamePattern`)
    matches it against no test."""
    return tid.rsplit("::", 1)[-1] if "::" in tid else tid


def selection(root, block, local):
    """The identifiers handed to the runner, one per Required test. Under a
    positional `{tests}` (pytest's node ids) a bare name becomes `path::name`,
    the block's test file that holds it: pytest reads a bare `test_y` as a file,
    exits 4 (not found), and that would pass for a red run and never for a green
    one. Under an option (`-run {tests}`, `--testNamePattern={tests}`) the runner
    selects by name, so each identifier reaches it as its name alone, without
    the pytest-only `path::` in front."""
    ids = list(block["tests"])
    if not _positional(local):
        return [_name_only(t) for t in ids]
    paths = local.get("paths") or []
    test_files = [f for f in block["files"] if is_test_file(f, paths)]
    out = []
    for tid in ids:
        if "::" not in tid:
            for f in test_files:
                if _test_exists(root, "%s::%s" % (f, tid), paths):
                    tid = "%s::%s" % (f, tid)
                    break
        out.append(tid)
    return out


def _context(root, number):
    root = os.path.abspath(root)
    try:
        local = settings(root)
    except daw_config.Invalid as why:
        raise Refused("%s cannot be read: %s" % (daw_config.CONFIG, why))
    if local is None:
        raise Refused("`tests.local.command` is not set in %s, so DAW has no command to run. "
                      "Run /daw-init to propose one, or set it by hand." % daw_config.CONFIG)
    ticket = current_ticket(root)
    if not ticket:
        raise Refused("no ticket is in progress in this checkout")
    block = find_block(read_blocks(root, ticket), number)
    if not block["tests"]:
        raise Refused("Block %s names no Required tests, so there is nothing to run"
                      % number)
    return root, local, ticket, block


def _skip(root, ticket, kind, number, local, ids, why, say=print):
    body = {"block": number, "command": local["command"], "selection": ids,
            "result": "skipped", "reason": why, "at": daw_receipt.now_iso()}
    where = write_receipt(root, ticket, receipt_name(kind, number), body)
    say("daw test %s %s: SKIPPED, %s. Receipt: %s (not proven)" % (kind, number, why, where))
    return 3


def red(root, number):
    root, local, ticket, block = _context(root, number)
    levels = daw_levels.settings(root)
    parts = groups(block, local, levels)
    _check_ids(block["tests"])
    missing = [t for _, how, part in parts
               for t in missing_tests(root, part, how.get("paths") or [])]
    if missing:
        raise Refused("Block %s: the test%s %s %s missing. Write %s first (in a test file "
                      "under `tests.local.paths`, or under the `paths` of its level "
                      "in `tests.levels`), then run this again; no red receipt is "
                      "written." % (number, "s" if len(missing) > 1 else "",
                                    ", ".join(missing), "are" if len(missing) > 1 else "is",
                                    "them" if len(missing) > 1 else "it"))
    asked = [(level, how, tid) for level, how, part in parts for tid in selection(root, part, how)]
    ids = [tid for _, _, tid in asked]
    runs, failing, passing, total, skipped = [], [], [], 0.0, {}
    for level, how, tid in asked:
        if level in skipped:
            continue
        got = run(root, how, [tid])
        if "skipped" in got:
            # The other levels still answer: one of their tests may pass already.
            skipped[level] = _at(level, got["skipped"])
            continue
        if got.get("timeout"):
            raise Refused("Block %s: %s %s; a test that never finished proves no failure, so "
                          "no red receipt is written. Make it finish, or raise "
                          "`tests.local.timeout-minutes`." % (number, tid, got["output"]))
        total += got["duration_s"] or 0
        runs.append(dict({"test": tid, "exit_code": got["exit_code"],
                          "duration_s": got["duration_s"]},
                         **({} if levels is None else {"level": level})))
        (passing if got["exit_code"] == 0 else failing).append(tid)
    if passing:
        raise Refused("Block %s: %s already pass%s before the code exists. A red test fails "
                      "first: make it test what the block adds." % (
                          number, ", ".join(passing), "" if len(passing) > 1 else "es"))
    if skipped:
        return _skip(root, ticket, "red", number, local, ids, "; ".join(skipped.values()))
    body = {"block": number, "command": local["command"], "selection": ids,
            "exit_code": runs[0]["exit_code"], "duration_s": round(total, 3),
            "failing": failing, "runs": runs, "at": daw_receipt.now_iso(), "result": "red"}
    if levels is not None:
        body["levels"] = {level: {"command": how["command"], "tests": part["tests"],
                                  "failing": [r["test"] for r in runs if r["level"] == level]}
                          for level, how, part in parts if level}
    where = write_receipt(root, ticket, receipt_name("red", number), body)
    print("daw test red %s: %d test(s) fail as they must. Receipt: %s"
          % (number, len(failing), where))
    return 0


class Failed(Refused):
    """Tests that had to pass and did not. `number` is the block whose own
    tests they are, None when they are the whole suite's."""

    def __init__(self, who, label, got):
        super().__init__("%s: %s failed (%s):\n%s" % (
            who, label, "timed out" if got.get("timeout") else
            "exit %s" % got["exit_code"], _tail(got["output"])))
        self.number = None


class Skipped(Exception):
    """The command could not start; the reason."""


def passes(root, local, who, label, ids, should_stop=None):
    """One of green's runs, as the receipt keeps it; raises Failed or Skipped."""
    got = run(root, local, ids, should_stop)
    if "skipped" in got:
        raise Skipped(got["skipped"])
    if got["exit_code"] != 0:
        raise Failed(who, label, got)
    return {"argv": got["argv"], "exit_code": got["exit_code"], "duration_s": got["duration_s"]}


def run_green(root, all_blocks, local, levels, who, should_stop=None):
    """Each block's own tests, a run for each of its `groups`, and then the
    whole suite once: `([(number, selection, its own runs)], the suite's run,
    when that began)`, a block's own runs being `[(level, command, tests, run)]`.
    Raises Failed, whose `number` is the block whose own tests fail, or Skipped.
    A level that cannot start says so last, so it hides no failure."""
    ran, skipped = [], None
    for block in all_blocks:
        own, selected = [], []
        for level, how, part in groups(block, local, levels):
            ids = selection(root, part, how)
            selected += ids
            label = "the block's tests" + (" at the level `%s`" % level if level else "")
            try:
                own.append((level, how["command"], part["tests"], passes(
                    root, how, "Block %d" % block["number"], label, ids, should_stop)))
            except Failed as why:
                why.number = block["number"]
                raise
            except Skipped as why:
                if level is None:
                    raise                 # the whole suite's own command
                skipped = skipped or _at(level, str(why))
        ran.append((block["number"], selected, own))
    started = time.time()
    full = passes(root, local, who, "the whole suite", None, should_stop)
    if skipped:
        raise Skipped(skipped)
    return ran, full, started


def _selected(root, block, local, levels):
    return [tid for _, how, part in groups(block, local, levels)
            for tid in selection(root, part, how)]


def _green_receipts(root, ticket, local, levels, ran, full, started, say=print):
    """The green receipt of each block, from what `run_green` gave."""
    paths, digests = local.get("paths") or [], {}
    for b in read_blocks(root, ticket):
        for rel in production_files(b, paths):
            digests[rel] = file_digest(root, rel)
    for number, selected, own in ran:
        body = {"block": number, "command": local["command"], "selection": selected,
                "full_run": full, "production": digests,
                "at": daw_receipt.now_iso(), "result": "green"}
        if levels is not None:
            body["levels"] = {level: dict(got, command=command, tests=tests)
                              for level, command, tests, got in own if level}
        body.update({"block_run": got for level, _, _, got in own if level is None})
        where = write_receipt(root, ticket, receipt_name("green", number), body)
        say("daw test green %s: the block's tests and the whole suite pass. Receipt: %s"
            % (number, where))
    try:
        cov = settings_coverage(root)
    except daw_config.Invalid:
        cov = None
    if cov is not None:
        # #155: the whole suite's run wrote the report; read it now.
        import daw_coverage
        say("daw test green %s: %s. Receipt: %s" % (
            ", ".join(str(number) for number, _, _ in ran),
            daw_coverage.record(root, ticket, local, cov, started),
            os.path.relpath(os.path.join(daw_receipt.location(root, ticket)[0],
                                         daw_coverage.RECEIPT), root).replace(os.sep, "/")))


def green(root, number):
    root, local, ticket, block = _context(root, number)
    levels = daw_levels.settings(root)
    try:
        got = run_green(root, [block], local, levels, "Block %d" % number)
    except Skipped as why:
        return _skip(root, ticket, "green", number, local, _selected(root, block, local, levels),
                     str(why))
    _green_receipts(root, ticket, local, levels, *got)
    return 0


def green_all(root, ticket, local, levels, should_stop=None, say=print):
    """Every block's own tests, then the whole suite once, and the green
    receipts of them all from it (#118): the final check of the blocks CODE
    ran at once. Raises Failed (its `number` is the first block whose own
    tests fail, None when only the whole suite does) or Skipped, with a
    `skipped` receipt for every block, as `green` leaves its own."""
    all_blocks = read_blocks(root, ticket)
    try:
        got = run_green(root, all_blocks, local, levels, "All the blocks", should_stop)
    except Skipped as why:
        for block in all_blocks:
            _skip(root, ticket, "green", block["number"], local,
                  _selected(root, block, local, levels), str(why), say)
        raise
    _green_receipts(root, ticket, local, levels, *got, say=say)


def main_test(kind, number, repo):
    try:
        return (red if kind == "red" else green)(repo, number)
    except Refused as why:
        print("daw test %s %s: %s" % (kind, number, why), file=sys.stderr)
        return 2


# ── VERIFY: F-VER-07 ─────────────────────────────────────────────────────────

def verify_findings(root, ticket, spec_text):
    """F-VER-07's findings, `[(level, message)]` with level `fail`, `warn` or
    `ok`: every block of the spec has a witnessed green receipt whose recorded
    production files still hold the bytes it ran against. A `skipped` receipt,
    or no `tests.local.command`, is not proven: a refusal under
    `tests.local.required: true`, a warning otherwise."""
    root = os.path.abspath(root)
    try:
        local = settings(root)
    except daw_config.Invalid as why:
        return [("fail", "%s cannot be read (%s), so no test run can be judged"
                 % (daw_config.CONFIG, why))]
    strict = required(root)
    soft = "fail" if strict else "warn"
    if local is None:
        return [(soft, "`tests.local.command` is not set, so DAW ran no test of this ticket: "
                       "the tests are not proven%s" % (
                           " and `tests.local.required` is true" if strict else ""))]
    all_blocks = blocks(spec_text)
    if not all_blocks:
        return [("warn", "the spec names no blocks, so no block's test run is proven")]
    paths = local.get("paths") or []
    now = {}
    for b in all_blocks:
        for rel in production_files(b, paths):
            now[rel] = file_digest(root, rel)
    out, skipped, fresh = [], [], 0
    for b in all_blocks:
        n = b["number"]
        got = read_receipt(root, ticket, "green", n) if ticket else None
        again = "run `python3 .daw/scripts/daw.py test green %d`" % n
        if got is None:
            out.append(("fail", "Block %d has no green receipt a DAW run wrote: %s" % (n, again)))
            continue
        if got.get("result") == "skipped":
            skipped.append("Block %d (%s)" % (n, got.get("reason") or "the command could not "
                                                                      "start"))
            continue
        if got.get("result") != "green":
            out.append(("fail", "Block %d's green receipt records no green run: %s" % (n, again)))
            continue
        recorded = got.get("production") if isinstance(got.get("production"), dict) else {}
        stale = [rel for rel in sorted(now) if rel not in recorded or recorded[rel] != now[rel]]
        if stale:
            out.append(("fail", "Block %d's green receipt is stale: `%s` changed after it was "
                                "earned; %s again" % (n, "`, `".join(stale[:5]), again)))
            continue
        fresh += 1
    if skipped:
        out.append((soft, "the tests were skipped, so they are not proven%s: %s" % (
            " and `tests.local.required` is true" if strict else "", "; ".join(skipped))))
    if fresh == len(all_blocks):
        out.append(("ok", "every block (%d) has a green receipt, fresh against the production "
                          "files" % fresh))
    return out
