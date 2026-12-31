"""#236 C1: a question to git, `gh` or `az` that could not be asked has a reason,
and no value to read.

Real programs, stood in for by `fakecli` and by small shell scripts first on
PATH: one that fails, one that answers late, one that leaves a child holding
the pipe, and none at all.
"""
import os
import re
import signal
import stat
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "daw", "scripts"))
import ask  # noqa: E402
import live  # noqa: E402
from fakecli import FakeCLI  # noqa: E402

ASKERS = {"git": ask.git, "gh": ask.gh, "az": ask.az}
VALUES = ("out", "err", "code", "line", "yes")


@pytest.fixture
def cli(tmp_path, monkeypatch):
    return FakeCLI(tmp_path, monkeypatch)


def script(cli, name, body):
    """A shell script `name`, first on PATH."""
    path = os.path.join(cli.bin, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


def no_answer(got, why):
    """`got` was not asked, says `why`, and gives no value."""
    assert not got.asked and re.search(why, got.why), got.why
    for value in VALUES:
        with pytest.raises(ask.CouldNotAsk) as told:
            getattr(got, value)
        assert told.value is got.failure
    return str(got.failure)


# ── C1: could not ask, with its reason, and no value to read ─────────────────

@pytest.mark.parametrize("name", sorted(ASKERS))
def test_c1_one_that_fails_is_could_not_ask_with_what_it_said(cli, tmp_path, name):
    script(cli, name, "echo 'hint: something else' >&2; echo 'fatal: the disk is on fire' >&2; "
                      "echo 'fatal: a second one' >&2; echo half an answer; exit 128")
    said = no_answer(ASKERS[name](str(tmp_path), "status", "--porcelain"),
                     "^fatal: the disk is on fire$")
    assert "`%s status --porcelain` could not be asked: fatal: the disk is on fire." % name in said
    assert "in your own terminal, in %s, until it answers, then try again" % tmp_path in said


@pytest.mark.parametrize("name", sorted(ASKERS))
def test_c1_one_that_is_not_installed_is_could_not_ask(tmp_path, monkeypatch, name):
    monkeypatch.setenv("PATH", str(tmp_path))
    said = no_answer(ASKERS[name](str(tmp_path), "status"), "^`%s` is not installed$" % name)
    assert "Install `%s`, then try again" % name in said


@pytest.mark.parametrize("name", sorted(ASKERS))
def test_c1_one_that_does_not_finish_is_ended_with_all_it_started(cli, tmp_path, name):
    # The child holds the pipe: ending the program alone would wait for it.
    child = tmp_path / "child"
    script(cli, name, "sleep %d &\necho $! > %s\nwait" % (live.FOREVER, child))
    began = time.monotonic()
    no_answer(ASKERS[name](str(tmp_path), "status", timeout=1), "^it did not finish in 1 s$")
    assert time.monotonic() - began < 20
    pid = int(child.read_text())
    try:
        live.until(lambda: not running(pid), "the end of the child it started")
    finally:
        if running(pid):
            os.kill(pid, signal.SIGKILL)


def running(pid):
    try:
        os.kill(pid, 0)
        with open("/proc/%d/stat" % pid, encoding="utf-8") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def test_c1_one_that_says_nothing_still_has_a_reason(cli, tmp_path):
    script(cli, "gh", "exit 4")
    no_answer(ask.gh(str(tmp_path), "pr", "list"), "exited 4 and said nothing")


def test_c1_one_that_only_wrote_to_its_output_is_quoted_from_there(cli, tmp_path):
    script(cli, "git", "echo 'nothing to commit, working tree clean'; exit 1")
    no_answer(ask.git(str(tmp_path), "commit", act=True), "^nothing to commit")


def test_c1_a_folder_that_is_not_there_is_not_a_program_that_is_not_installed(cli, tmp_path):
    script(cli, "gh", "echo '[]'")
    no_answer(ask.gh(str(tmp_path / "gone"), "pr", "list"), "the folder .*gone is not there")


def test_c1_a_program_that_cannot_start_is_could_not_ask(tmp_path, monkeypatch):
    (tmp_path / "gh").write_text("not a program\n")
    monkeypatch.setenv("PATH", str(tmp_path))
    no_answer(ask.gh(str(tmp_path), "pr", "list"), "^`gh` could not start \\(")


# ── The reason: one line, short, with nothing that should not be printed ─────

def test_c1_the_reason_is_one_short_line_with_no_credential(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("DAW_GITHUB_TOKEN", "ghp_of_the_worker")
    script(cli, "git", r"printf 'fatal: \033[31mno access to https://me:pw@host.example/x "
                       r"with ghp_of_the_worker %0400d\nmore\n' 7 >&2; exit 128")
    got = ask.git(str(tmp_path), "fetch", "https://me:pw@host.example/x")
    said = no_answer(got, "no access to https://host.example/x")
    assert len(got.why) <= ask.WHY_CHARS and got.why.isprintable()
    for secret in ("pw", "ghp_of_the_worker"):
        assert secret not in said and secret not in got.question


# ── Nothing that is asked can wait for a person ──────────────────────────────

def test_c1_nothing_asked_can_prompt(cli, tmp_path):
    script(cli, "git", "echo \"$GIT_TERMINAL_PROMPT $GH_PROMPT_DISABLED [$(cat)]\"\n"
                       "(: < /dev/tty) 2>/dev/null && echo a terminal || echo none")
    assert ask.git(str(tmp_path), "fetch").out == "0 1 []\nnone\n"


def test_c1_only_a_question_changes_the_language(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("LC_ALL", "es_AR.UTF-8")
    script(cli, "git", 'echo "$LC_ALL"')
    assert ask.git(str(tmp_path), "status").line == "C"
    assert ask.git(str(tmp_path), "commit", act=True).line == "es_AR.UTF-8"


# ── What is asked, and how the answer is given ───────────────────────────────

def test_c1_an_answer_gives_its_values_and_no_reason(cli, tmp_path):
    script(cli, "git", "printf ' M a\\r\\n'; echo careful >&2")
    got = ask.git(str(tmp_path), "status")
    assert (got.asked, got.why, got.failure) == (True, None, None)
    assert (got.code, got.out, got.err, got.line, got.yes) == (0, " M a\n", "careful\n", "M a",
                                                               True)


def test_c1_stdin_bytes_an_environment_and_a_file_are_the_callers(cli, tmp_path):
    script(cli, "git", 'printf "%s:" "$MINE"; cat')
    env = dict(os.environ, MINE="here")
    assert ask.git(str(tmp_path), "x", data=b"\xff\0", raw=True, env=env).out == b"here:\xff\0"
    assert ask.git(str(tmp_path), "x", data="texto", env=env).out == "here:texto"
    with open(tmp_path / "out", "wb") as fh:
        got = ask.git(str(tmp_path), "x", data=b"\xfe", env=env, to=fh)
    assert got.yes and got.out == "" and (tmp_path / "out").read_bytes() == b"here:\xfe"


def test_c1_each_program_runs_where_it_was_asked_to(cli, tmp_path):
    cli.add("gh", {"pr list": {"out": "[]"}}).add("az", {"repos list": {"out": "[]"}})
    script(cli, "git", 'echo "$@"')
    assert ask.gh(str(tmp_path), "pr", "list").out == "[]"
    assert ask.az(str(tmp_path), "repos", "list").out == "[]"
    assert cli.cwds("gh") == cli.cwds("az") == [os.path.realpath(tmp_path)]
    assert ask.git(str(tmp_path), "-c", "a.b=c", "--literal-pathspecs", "add", "-c").line == (
        "-C %s -c a.b=c --literal-pathspecs add -c" % tmp_path)


def test_c1_the_question_is_named_without_what_goes_before_it(cli, tmp_path):
    script(cli, "git", "exit 9")
    got = ask.git(str(tmp_path), "-c", "gc.auto=0", "--literal-pathspecs", "add", "-c", "x")
    assert got.question == "git add -c x"


# ── A "no" the caller did not name is a failure ──────────────────────────────

def test_c1_only_the_exit_the_caller_named_is_a_no(cli, tmp_path):
    script(cli, "git", "exit 1")
    got = ask.git(str(tmp_path), "diff", "--quiet", no=(1,))
    assert got.asked and got.code == 1 and got.yes is False
    no_answer(ask.git(str(tmp_path), "diff", "--quiet"), "exited 1")
    no_answer(ask.git(str(tmp_path), "diff", "--quiet", no=(2,)), "exited 1")


def test_c1_a_no_with_a_complaint_is_a_failure_unless_it_is_an_act(cli, tmp_path):
    script(cli, "git", "echo 'error: bad signature' >&2; exit 1")
    no_answer(ask.git(str(tmp_path), "diff", "--quiet", no=(1,)), "^error: bad signature$")
    assert ask.git(str(tmp_path), "push", act=True, no=(1,)).code == 1


def test_c1_a_text_that_only_quotes_a_known_no_is_a_failure(cli, tmp_path):
    script(cli, "git", "echo \"fatal: hook: fatal: path 'a' does not exist in 'HEAD'\" >&2; exit 128")
    no_answer(ask.git(str(tmp_path), "show", "HEAD:a", known=(ask.NOT_IN_THE_COMMIT,)), "hook")
    script(cli, "git", "echo 'error: object file is empty' >&2; "
                       "echo \"fatal: path 'a' does not exist in 'HEAD'\" >&2; exit 128")
    no_answer(ask.git(str(tmp_path), "show", "HEAD:a", known=(ask.NOT_IN_THE_COMMIT,)),
              "object file is empty")


def test_c1_a_forges_no_is_one_only_for_the_question_that_names_it(cli, tmp_path):
    cli.add("gh", {"api": {"rc": 1, "err": "gh: Not Found (HTTP 404)\n"}})
    got = ask.gh(str(tmp_path), "api", "repos/a/b", known=(ask.HTTP_404,))
    assert got.asked and not got.yes and "HTTP 404" in got.err
    no_answer(ask.gh(str(tmp_path), "api", "repos/a/b"), "HTTP 404")


# ── What a script does with it when nothing else says ────────────────────────

def test_c1_a_command_ends_with_2_and_one_line(cli, tmp_path, capsys):
    script(cli, "git", "exit 9")
    assert ask.answered("daw x", lambda: ask.git(str(tmp_path), "status").out) == 2
    told = capsys.readouterr().err
    assert told.startswith("daw x: `git status` could not be asked: ") and told.count("\n") == 1
    assert ask.answered("daw x", lambda: 7) == 7


def test_c1_a_notice_is_said_once_per_reason(capsys, monkeypatch):
    monkeypatch.setattr(ask, "_NOTICED", set())
    for why in ("late", "late", "gone"):
        ask.notice("the author", why)
    out = capsys.readouterr()
    assert out.out == "" and out.err == ("DAW notice: the author: late.\n"
                                         "DAW notice: the author: gone.\n")
