#!/usr/bin/env python3
"""The one place that starts git, `gh` and `az` (#236).

Twenty scripts used to start them by themselves, and each one decided on its
own what a failure meant: `None`, an empty text, an exit code nobody read. A
question that could not be asked then passed for an answer: "not merged",
"clean", "no origin". Here a question has two outcomes, and they cannot be
mistaken for each other:

- **an answer**: `asked` is True, and `out`, `err` and `code` hold it. A known
  "no" is an answer too: a folder that is not a repository, a repository with
  no such remote, a file that is not in the commit;
- **could not ask**: `asked` is False and `why` says it in one line: the
  program is not installed, it did not finish in time, or its own first
  `fatal:`/`error:` line. Reading `out`, `err`, `code`, `line` or `yes` raises
  `CouldNotAsk`.

What a script does with the second one is one rule (docs/DEVELOPMENT.md): a
step that protects something refuses; a step that reports says it could not
look; a notice that never blocks says so and goes on.

An act (a commit, a push, a checkout) is started here too, with `act=True`:
its caller reads `asked` and `why`, so what it has to undo is still undone.

Every call is an argument list, never a shell; none can wait for a person
(stdin closed, prompts off, no terminal), and every one has a time limit, at
which its whole process group is ended. Standard library only.
"""
import os
import re
import signal
import subprocess
import sys

TIMEOUT = 60                    # seconds, for a caller that names no limit
WHY_CHARS = 300

# ── What git and the forges' CLIs say when the answer is "no" ────────────────
#
# Read here and nowhere else, at the start of git's own `fatal:`/`error:` line
# (never in the middle of a text it quotes), and each only for the questions it
# belongs to. Git's are in English: a question runs with `LC_ALL=C`.
NO_SUCH_REMOTE = re.compile(r"(?:error|fatal): No such remote\b")
NOT_IN_THE_COMMIT = re.compile(
    r"fatal: path '.*' (?:does not exist in|exists on disk, but not in) '")
NO_SUCH_COMMIT = re.compile(
    r"fatal: (?:invalid object name '|your current branch '.*' does not have any commits yet"
    r"|ambiguous argument '.*': unknown revision)")
NO_SUCH_OBJECT = re.compile(r"fatal: Not a valid (?:object|commit) name ")
_NOT_A_REPOSITORY = re.compile(r"fatal: not a git repository \(or any\b")
# The forges': `gh api` on what is not there, or on a commit it does not know,
# and Azure DevOps' names for an item and for a version that are not there.
HTTP_404 = re.compile(r"HTTP 404")
HTTP_422 = re.compile(r"HTTP 422")
AZ_NO_ITEM = re.compile(r"TF401174")
AZ_NO_VERSION = re.compile(r"TF401175")
# A repository, or its project, that is not there or that this login cannot see.
AZ_NO_REPO = re.compile(r"\bTF(?:401019|200016)\b")
# A pull request number the forge has nothing under.
GH_NO_PR = re.compile(r"Could not resolve to a PullRequest\b")
AZ_NO_PR = re.compile(r"TF401180")

_USER_OF_URL = re.compile(r"(\b[A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]+@")
# What goes between `git` and the question's name, and says nothing about it.
_FLAGS = ("--literal-pathspecs", "--no-pager")


class CouldNotAsk(Exception):
    """A value was read from a question nobody could ask. Its text names the
    question, says why, and says how to go on."""

    def __init__(self, question, why, how="Try again"):
        super().__init__(question, why, how)
        self.question, self.why, self.how = question, why, how

    def __str__(self):
        return "`%s` could not be asked: %s. %s" % (self.question, self.why.rstrip("."), self.how)


class Answer:
    """What came of one question: see the module's text."""

    def __init__(self, question, code=None, out=None, err=None, why=None, how=None):
        self.question = question
        self.why = why
        self.failure = CouldNotAsk(question, why, how) if why is not None else None
        self._code, self._out, self._err = code, out, err

    @property
    def asked(self):
        return self.failure is None

    def _read(self, value):
        if self.failure is not None:
            raise self.failure
        return value

    @property
    def code(self):
        return self._read(self._code)

    @property
    def out(self):
        """What it printed, as it printed it."""
        return self._read(self._out)

    @property
    def err(self):
        return self._read(self._err)

    @property
    def line(self):
        """What it printed, without the blanks around it."""
        return self._read(self._out).strip()

    @property
    def said(self):
        """Its own sentence about a known "no", in one line."""
        return self._read(_said(self._err) or _said(self._out) or "exit %s" % self._code)

    def must(self):
        """`line` of an exit 0. Anything else raises, a known "no" too: for a
        step that cannot go on without it."""
        if not self.yes:
            raise CouldNotAsk(self.question, self.said)
        return self.line

    @property
    def yes(self):
        """Did it answer with exit 0? False is a known "no", never a failure."""
        return self._read(self._code) == 0


# ── Asking ───────────────────────────────────────────────────────────────────

def git(root, *args, **how):
    """`git -C <root> <args>`. See `_ask` for what `how` takes."""
    return _ask("git", ("-C", root or ".") + args, None, root or ".", how)


def gh(cwd, *args, **how):
    """`gh <args>`, run in `cwd`. See `_ask` for what `how` takes."""
    return _ask("gh", args, cwd or None, cwd, how)


def az(cwd, *args, **how):
    """`az <args>`, run in `cwd`. See `_ask` for what `how` takes."""
    return _ask("az", args, cwd or None, cwd, how)


def _ask(name, args, cwd, where, how):
    """Start `name`, wait for it, and say what came of it. `how`:

    - `no`: the exit codes that are this question's "no" (1 for `rev-parse
      --verify --quiet`), an answer like any other;
    - `known`: the sentences above that are;
    - `act`: it changes something, so it is no question: only `no` counts, and
      the user's hooks keep their locale;
    - `timeout` in seconds, `env` (the process's own when none), `data` (bytes
      or text for its stdin), `raw` (the output as bytes), `to` (an open file
      its output goes to).
    """
    opts = dict({"no": (), "known": (), "act": False, "timeout": TIMEOUT, "env": None,
                 "data": None, "raw": False, "to": None})
    opts.update(how)
    question = _question(name, args)
    env = dict(os.environ if opts["env"] is None else opts["env"],
               GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")
    if not opts["act"]:
        env["LC_ALL"] = "C"
    data = opts["data"]
    if isinstance(data, str):
        data = data.encode("utf-8")
    code, out, err, why = _start([name, *args], cwd, env, data, opts["to"], opts["timeout"])
    if why is None and code != 0 and not _is_no(name, code, err, where, opts):
        why = _said(err) or _said(out) or "it exited %d and said nothing" % code
    if why is not None:
        return Answer(question, why=why, how=_how_to_go_on(name, args, why, where))
    return Answer(question, code, out if opts["raw"] else _text(out), _text(err))


def _start(argv, cwd, env, data, to, timeout):
    """`(exit code, stdout, stderr, None)`, or `(None, None, None, why)`."""
    if cwd is not None and not os.path.isdir(cwd):
        return None, None, None, "the folder %s is not there" % cwd
    try:
        # An argv list, never a shell, whose program is one of three names; a
        # value from outside is checked by its caller before it gets here.
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=to or subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL if data is None else subprocess.PIPE,
                                # Its own session: no terminal to ask a person
                                # on, and a group to end with all it started.
                                start_new_session=os.name == "posix")
    except FileNotFoundError:
        return None, None, None, "`%s` is not installed" % argv[0]
    except (OSError, ValueError) as exc:
        return None, None, None, "`%s` could not start (%s)" % (
            argv[0], getattr(exc, "strerror", None) or type(exc).__name__)
    try:
        out, err = proc.communicate(data, timeout=timeout)
    except subprocess.TimeoutExpired:
        _end(proc)
        return None, None, None, "it did not finish in %g s" % timeout
    except BaseException:
        _end(proc)
        raise
    return proc.returncode, out or b"", err or b"", None


def _end(proc):
    """End the program and everything it started: a child left holding the
    pipes (an `ssh`, say) would keep the wait going past the limit."""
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


def _is_no(name, code, err, where, opts):
    """Is this exit, which is not 0, a "no" rather than a failure?"""
    said = _first_error(err)
    if code in opts["no"]:
        # `--quiet` says nothing with its "no": a complaint is a failure.
        return opts["act"] or said is None
    if opts["act"]:
        return False
    if name != "git":
        text = _text(err)
        return any(known.search(text) for known in opts["known"])
    if said is None:
        return False
    if _NOT_A_REPOSITORY.match(said):
        return not _holds_a_repository(where)
    return any(known.match(said) for known in opts["known"])


def _holds_a_repository(folder):
    """Is there a `.git` at `folder` or above it, on its own disk, as git looks
    for one? Then "not a git repository" says it is broken, not that there is none."""
    here = os.path.realpath(folder)
    try:
        disk = os.stat(here).st_dev
        while True:
            if os.path.lexists(os.path.join(here, ".git")):
                return True
            up = os.path.dirname(here)
            if up == here or os.stat(up).st_dev != disk:
                return False
            here = up
    except OSError:
        return True                     # it cannot be looked at: no answer either


# ── What is said about it ────────────────────────────────────────────────────

def _text(data):
    """Bytes as text, with the line endings Python's own text mode gives."""
    text = data if isinstance(data, str) else (data or b"").decode("utf-8", "replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _first_error(err):
    for line in _text(err).splitlines():
        if line.strip().startswith(("fatal:", "error:")):
            return line.strip()
    return None


def _said(output):
    """The program's own sentence, safe to print, or None when it said nothing."""
    output = _text(output)
    lines = [l.strip() for l in output.splitlines() if l.strip()]
    said = _first_error(output) or (lines[0] if lines else "")
    if said.endswith(":"):              # "gpg failed to sign the data:", and what gpg said
        said = " ".join([said] + lines[lines.index(said) + 1:][:1])
    return _safe(said, WHY_CHARS) or None


def _safe(text, limit):
    """One line, cut short, with no credential and no control character."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import daw_worker                   # the one reader of the worker's credentials
    text = _USER_OF_URL.sub(r"\1", daw_worker.scrub(str(text)))
    return "".join(c if c.isprintable() else " " for c in text)[:limit].strip()


def _question(name, args):
    """`git status --porcelain`: the words of the question, for a person."""
    words, skip = [], False
    for word in args:
        if skip:
            skip = False
        elif name == "git" and not words and (word in ("-C", "-c") or word in _FLAGS):
            skip = word in ("-C", "-c")
        else:
            words.append(word)
    return _safe(" ".join([name] + words), 120)


def _how_to_go_on(name, args, why, where):
    if why.endswith("is not installed"):
        return "Install `%s`, then try again" % name
    return ("Run it in your own terminal, in %s, until it answers, then try again"
            % _safe(os.path.abspath(where or "."), WHY_CHARS))


_NOTICED = set()


def notice(what, why):
    """Say on stderr that `what` could not be looked at, once per reason: for a
    step that never blocks, and whose stdout may be somebody's message."""
    said = "DAW notice: %s: %s." % (what, why)
    if said not in _NOTICED:
        _NOTICED.add(said)
        print(said, file=sys.stderr)


def told(exc):
    """An exception in a sentence: a question's whole text, which says how to
    go on, and of any other only its type."""
    return str(exc) if isinstance(exc, CouldNotAsk) else type(exc).__name__


def answered(name, main):
    """`main()`'s exit code; 2, with one line, when a question it needed could
    not be asked and nothing below it said what to do then."""
    try:
        return main()
    except CouldNotAsk as why:
        print("%s: %s." % (name, why), file=sys.stderr)
        return 2


# ── The questions every script has ───────────────────────────────────────────
#
# 30 seconds each, and 10 for the branch, unless the caller names its own limit.
# A hook's own guards and the forge's remote name 10, as they always waited:
# Codex and Gemini end a hook at 15, and one that was ended refuses nothing.

def toplevel(root, timeout=30):
    """The top of the work tree `root` is in, or None outside a repository."""
    got = git(root, "rev-parse", "--show-toplevel", timeout=timeout)
    return got.out.rstrip("\n") if got.yes else None


def branch(root):
    """The branch checked out, or None: HEAD is detached, or no repository."""
    got = git(root, "symbolic-ref", "--quiet", "--short", "HEAD", no=(1,), timeout=10)
    return (got.line or None) if got.yes else None


def remote_url(root, remote="origin", timeout=30):
    """The URL of `remote`, or None when there is no such remote."""
    got = git(root, "remote", "get-url", remote, known=(NO_SUCH_REMOTE,), timeout=timeout)
    return (got.line or None) if got.yes else None


def commit(root, name="HEAD", timeout=30):
    """The commit `name` stands for, or None when it names none."""
    got = git(root, "rev-parse", "--verify", "--quiet", name, no=(1,), timeout=timeout)
    return (got.line or None) if got.yes else None


def head(root, timeout=30):
    """The commit checked out, or None before the first one."""
    return commit(root, "HEAD", timeout)


def file_at(root, rev, path, raw=False, timeout=30):
    """The text of `path` in the commit `rev`, or None when it is not in it, or
    when `rev` names no commit. Of a commit it cannot read (a shallow clone, a
    damaged repository) git says that the file is not in it too, so a "no" is
    one only once the commit's tree was read."""
    got = git(root, "show", "%s:%s" % (rev, path), known=(NOT_IN_THE_COMMIT, NO_SUCH_COMMIT),
              raw=raw, timeout=timeout)
    if got.yes:
        return got.out
    if commit(root, rev, timeout) is not None:
        git(root, "ls-tree", "--full-tree", rev, "--", path, timeout=timeout).out
    return None


def holds(root, rev, path):
    """Is there a file or a folder at `path` in the commit `rev`, which is here?"""
    return bool(git(root, "ls-tree", "--full-tree", "--name-only", rev, "--",
                    path.rstrip("/")).line)


def has_commit(root, sha):
    """Is the commit `sha` in this repository?"""
    return git(root, "cat-file", "-e", sha + "^{commit}", known=(NO_SUCH_OBJECT,)).yes


def default_branch(root, timeout=30):
    """The name of `origin`'s default branch, as `origin/HEAD` has it here, or
    None when nothing here names it."""
    got = git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", no=(1,),
              timeout=timeout)
    name = got.line if got.yes else ""
    return name[len("origin/"):] if name.startswith("origin/") else None
