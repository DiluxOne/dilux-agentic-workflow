"""How the tests look at a program that is still running (#234).

A test that starts a program and looks at it while it works uses this module
and nothing else: it is the only file of `tests/` that sleeps between two looks
or starts a program it does not wait for (`tests/test_live_rule.py` holds that).
So a test never waits a fixed time and never assumes an order:

    with live.start([sys.executable, DAW, "run", TICKET], env=env) as proc:
        proc.wait(lambda: started(repo), "the tool's start")
        ...
        done = proc.finish()
    assert done.returncode == 0, done.stdout + done.stderr

- `start(argv, **kw)` runs a program and always ends it, with every process it
  started. A failure of its `wait` or its `finish` shows the exit code and the
  output.
- `until(met, what)` is the same wait for a process the test did not start.
- `records(path)` reads a file of JSON lines somebody may still be writing.
- `held(step)` and `let_go(folder, *numbers)` keep a step of the fake tool at
  work until the test says so: that is how a test forces which of two ends first.
- `record_starts(monkeypatch, module)` is the list of what a module starts.
"""
import contextlib
import json
import os
import signal
import subprocess
import tempfile
import time

# The seconds any wait may take. It is a limit and not a delay: a wait ends as
# soon as what it waits for holds, so a slow machine is never a red test.
LIMIT = 180
# How long a program stays when only the test, or what it tests, is to end it:
# longer than any wait, so one that ends by itself is never taken for ended.
FOREVER = 3 * LIMIT
# Between two looks.
PAUSE = 0.05
# Where a system with /proc says how a process is: of a pid, or of "self".
STAT = "/proc/%s/stat"


def alive(pid):
    """True while `pid` runs; a zombie waiting to be reaped is gone."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(STAT % pid, encoding="utf-8") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        # Reaped since the first look, before the open or before the read. With
        # no /proc (macOS) nothing is ever there, and the first look is the answer.
        return not os.path.exists(STAT % "self")
    except OSError:
        return True


def _look(met, over=lambda: False):
    """What `met()` answers as soon as it holds, or None: `LIMIT` passed, or
    `over()` held and nothing can bring it about any more."""
    end = time.monotonic() + LIMIT
    while True:
        # Asked before the look: what a program did last is there once it ended.
        last = over() or time.monotonic() > end
        found = met()
        if found:
            return found
        if last:
            return None
        time.sleep(PAUSE)


class Program:
    """A program `start` runs, in a process group of its own."""

    def __init__(self, argv, **kw):
        self.argv = argv
        # Files and not pipes: they are read at any moment, and never fill up.
        self._out, self._err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
        kw.setdefault("stdin", subprocess.DEVNULL)
        self._proc = subprocess.Popen(argv, stdout=self._out, stderr=self._err,
                                      start_new_session=True, **kw)
        self.pid = self._proc.pid

    @property
    def code(self):
        """Its exit code, or None while it runs."""
        return self._proc.poll()

    def signal(self, number):
        self._proc.send_signal(number)

    def output(self):
        """What it wrote so far: its standard output, then its standard error."""
        return self._text(self._out) + self._text(self._err)

    @staticmethod
    def _text(fh):
        # `pread`: the program writes where this same offset says, so a read
        # that moved it would have the next line written over another.
        found = os.pread(fh.fileno(), os.fstat(fh.fileno()).st_size, 0)
        return found.decode("utf-8", "replace")

    def wait(self, met, what):
        """Until `met()` holds, and what it answered. A program that ends first
        fails the test at once, and so does `LIMIT`; both say `what`."""
        found = _look(met, over=lambda: self.code is not None)
        if found:
            return found
        why = "the program ended first" if self.code is not None else (
            "the program was still running after %s seconds and was ended" % LIMIT)
        self.end()
        raise AssertionError("%s never happened: %s, with exit code %s\n%s\n%s" % (
            what, why, self.code, self.argv, self.output()))

    def finish(self):
        """Until it ends by itself: its exit code, its output and its errors."""
        self.wait(lambda: self.code is not None, "the program's end")
        return subprocess.CompletedProcess(self.argv, self.code, self._text(self._out),
                                           self._text(self._err))

    def end(self):
        """End it, and every process of it: `daw run` starts its tool in a group
        of its own, which a kill of the program's group does not reach."""
        mine, stopped = {self.pid}, set()
        while True:
            left = _running(mine)
            if not left:
                break
            # Stopped first, and killed once a look finds nobody new: one that
            # dies while it starts another would leave it with no parent to
            # find it by.
            number = signal.SIGKILL if left <= stopped else signal.SIGSTOP
            for pid in left:
                try:
                    os.kill(pid, number)
                except ProcessLookupError:
                    pass
            stopped |= left
        self._proc.wait()


def _running(mine):
    """The pids that run among `mine`, the processes they started and all of
    their groups. `mine` grows with what is found: once a process ends, its
    children no longer say whose they are."""
    said = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "pgid=", "-o", "stat="],
                          capture_output=True, text=True, check=True).stdout
    rows = [line.split() for line in said.splitlines()]
    rows = [(int(pid), int(parent), int(group), stat) for pid, parent, group, stat in rows]
    while True:
        groups = {group for pid, _, group, _ in rows if pid in mine} | mine
        more = {pid for pid, parent, group, _ in rows if parent in mine or group in groups}
        if more <= mine:
            break
        mine |= more
    return {pid for pid, _, _, stat in rows if pid in mine and not stat.startswith("Z")}


@contextlib.contextmanager
def start(argv, **kw):
    """`argv` running, as a `Program`; leaving the `with` ends it. `kw` is what
    `subprocess` takes: `cwd`, `env`, `stdin`."""
    program = Program(argv, **kw)
    try:
        yield program
    finally:
        program.end()


def until(met, what):
    """The same wait for a process the test did not start, a detached one say."""
    found = _look(met)
    if not found:
        raise AssertionError("%s never happened in %s seconds" % (what, LIMIT))
    return found


def records(path):
    """The records of a file of one JSON per line; none when it is not there.

    A last line with no line break is not whole yet: it is left for the next
    read, even when what is there would parse. Any other line that is not JSON
    is a corrupt file, and a test must hear it."""
    try:
        with open(path, "rb") as fh:
            # Cut as bytes: the write may have stopped inside a character.
            whole = fh.read().rpartition(b"\n")[0]
    except FileNotFoundError:
        return []
    found = []
    for number, line in enumerate(whole.split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            found.append(json.loads(line))
        except ValueError as why:
            raise AssertionError("%s:%d: not a JSON line (%s): %r" % (path, number, why, line))
    return found


def held(step):
    """`step`, one attempt of the fake tool's plan (`tests/fixtures/fake_tool.py`),
    that stays at work once it has written its files, until `let_go`."""
    return dict(step, hold=True)


def let_go(folder, *numbers):
    """Let the held steps of these blocks end; `folder` is their plan's."""
    for number in numbers:
        with open(os.path.join(folder, "go-%d" % number), "w", encoding="utf-8"):
            pass


def record_starts(monkeypatch, module):
    """The command of every program `module` starts from here on, in order; each
    one still runs."""
    started, real = [], module.subprocess.Popen

    def spy(argv, *args, **kw):
        started.append(list(argv))
        return real(argv, *args, **kw)

    monkeypatch.setattr(module.subprocess, "Popen", spy)
    return started
