"""#234: `tests/live.py`, the one way a test starts, waits for and reads a
program that is still running.

The programs here are Python or shell one-liners that end when they are told to
or never: nothing waits a fixed time. `LIMIT` is lowered where a test has to
reach it.
"""
import contextlib
import errno
import io
import json
import os
import signal
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live  # noqa: E402


def python(code, *args):
    """The command that runs `code` with this Python, its output unbuffered."""
    return [sys.executable, "-u", "-c", code] + [str(a) for a in args]


# Says it is there, and stays until a signal ends it.
STAYS = "import signal; print('ready'); signal.pause()"


# ── #243: a process reaped between the two looks of `alive` is gone ──────────

@pytest.fixture()
def proc_folder(tmp_path, monkeypatch):
    """Stands in for /proc on any machine: only `self` is in it, so a pid that
    answers the first look, this test's own, is not there at the second."""
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "stat").write_text("1 (python) S 0")
    monkeypatch.setattr(live, "STAT", str(tmp_path / "%s" / "stat"))
    return tmp_path


def test_243_a_process_reaped_before_its_stat_is_opened_is_gone(proc_folder):
    assert live.alive(os.getpid()) is False


def test_243_a_process_reaped_before_its_stat_is_read_is_gone(proc_folder, monkeypatch):
    class Reaped(io.StringIO):
        def read(self, *_):
            raise ProcessLookupError(errno.ESRCH, "No such process")    # as Linux says it

    monkeypatch.setattr(live, "open", lambda *_, **__: Reaped(), raising=False)
    assert live.alive(os.getpid()) is False


def test_243_with_no_proc_the_first_look_is_the_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "STAT", str(tmp_path / "no proc" / "%s" / "stat"))
    assert live.alive(os.getpid()) is True


# ── C1: a last line that is half written waits for the next read ─────────────

def test_c1_a_half_written_last_line_is_left_for_the_next_read(tmp_path):
    path = tmp_path / "records.jsonl"
    assert live.records(path) == [], "a file nobody wrote yet holds no record"
    path.write_bytes(b'{"n": 1}\n\n{"n": 2}\n{"n": ')
    assert live.records(path) == [{"n": 1}, {"n": 2}]
    with open(path, "ab") as fh:
        fh.write(b'3}\n')
    assert live.records(path) == [{"n": 1}, {"n": 2}, {"n": 3}]


@pytest.mark.parametrize("last", [b'{"n": "\xc3', b'{"n": 2}', b'{'],
                         ids=["inside a character", "whole but its line break", "cut short"])
def test_c1_only_a_line_break_makes_the_last_line_whole(tmp_path, last):
    path = tmp_path / "records.jsonl"
    path.write_bytes(b'{"n": 1}\n' + last)
    assert live.records(path) == [{"n": 1}]
    path.write_bytes(last)
    assert live.records(path) == [], "the only line is not whole either"


# ── C2: a whole line that is not JSON is an error, named ─────────────────────

@pytest.mark.parametrize("broken", [b'{"n": ', b'{"n": "\xc3"}'], ids=["cut short", "not UTF-8"])
def test_c2_a_broken_line_that_ends_is_an_error_naming_the_file_and_the_line(tmp_path, broken):
    path = tmp_path / "records.jsonl"
    path.write_bytes(b'{"n": 1}\n\n' + broken + b'\n{"n": 3}\n')
    with pytest.raises(AssertionError) as why:
        live.records(path)
    # The blank line counts: the number is the one an editor shows.
    assert "%s:3:" % path in str(why.value), why.value


# ── C3: a program that ends first ends the wait, and the failure shows it ────

def test_c3_a_program_that_ended_first_ends_the_wait_with_its_code_and_output(monkeypatch):
    # What it prints is not in its command, which the failure shows too.
    says = "import sys; print('out' * 3); print('err' * 3, file=sys.stderr); sys.exit(3)"
    with live.start(python(says)) as proc:
        proc.finish()
        # It has ended for certain, so one look is all there is to take.
        monkeypatch.setattr(live, "LIMIT", 1)
        looks = []
        with pytest.raises(AssertionError) as why:
            proc.wait(lambda: looks.append(1), "the file nobody writes")
    assert len(looks) == 1, "%d looks at a program that had ended" % len(looks)
    said = str(why.value)
    assert "the file nobody writes" in said and "ended first" in said, said
    assert "exit code 3" in said, said
    assert "outoutout" in said and "errerrerr" in said, said


def test_c3_what_the_program_did_last_is_seen_after_it_ended():
    with live.start(python(STAYS)) as proc:
        looks = []

        def met():
            looks.append(1)
            if len(looks) == 1:         # it ends between this look and the next
                proc.signal(signal.SIGTERM)
                proc.finish()
                return None
            return "there"

        assert proc.wait(met, "its last act") == "there"


def test_c3_the_output_is_read_while_the_program_runs_and_never_blocks_it():
    # More than any pipe holds, and nobody reads until it is all written.
    much = "import signal; print('x' * 2000000); print('ready'); signal.pause()"
    with live.start(python(much)) as proc:
        proc.wait(lambda: "ready" in proc.output(), "two million characters written")
        assert proc.code is None
        proc.signal(signal.SIGTERM)
        done = proc.finish()
    assert done.returncode == proc.code == -signal.SIGTERM
    assert len(done.stdout) > 2000000 and done.stderr == ""


def test_c3_the_output_read_while_it_runs_does_not_move_where_it_writes(tmp_path):
    go = tmp_path / "go"
    twice = ("import os, sys\nprint('one')\nwhile not os.path.exists(sys.argv[1]): pass\n"
             "print('two')")
    with live.start(python(twice, go)) as proc:
        proc.wait(lambda: "one" in proc.output(), "its first line")
        go.write_text("")
        assert proc.finish().stdout == "one\ntwo\n"


def test_c3_a_program_is_never_left_running_when_a_test_fails():
    with pytest.raises(ZeroDivisionError):
        with live.start(python(STAYS)) as proc:
            proc.wait(lambda: "ready" in proc.output(), "its start")
            assert live.alive(proc.pid)
            1 / 0
    assert not live.alive(proc.pid)


# ── C4: at the limit the program is ended, with every process of it ──────────

# A tool in a session of its own, as `daw run` starts one, with a child: a kill
# of the program's own group reaches neither. It prints both pids.
WITH_A_TOOL = ("import subprocess, sys; subprocess.run(['sh', '-c', "
               "'echo $$; sleep 60 & echo $!; wait'], start_new_session=True)")
# Starts one more process, each in a session of its own, again and again.
KEEPS_STARTING = ("import os, select\nwhile True:\n    pid = os.fork()\n    if not pid:\n"
                  "        os.setsid()\n        os.execvp('sleep', ['sleep', '60'])\n"
                  "    print(pid)\n    select.select([], [], [], 0.005)\n")


def pids_in(proc):
    """The pids a program printed, its last line left out while it is written."""
    return [int(n) for n in proc.output().rpartition("\n")[0].split()]


@pytest.mark.parametrize("code, least", [(WITH_A_TOOL, 2), (KEEPS_STARTING, 5)],
                         ids=["a tool and its child", "one that keeps starting more"])
def test_c4_at_the_limit_the_program_is_ended_and_no_process_of_it_is_left(monkeypatch, code,
                                                                          least):
    with live.start(python(code)) as proc:
        proc.wait(lambda: len(pids_in(proc)) >= least, "the processes it starts")
        monkeypatch.setattr(live, "LIMIT", 0.2)
        with pytest.raises(AssertionError) as why:
            proc.wait(lambda: False, "the moon")
        # Ended by the wait itself, before the test leaves the `with`.
        left = [pid for pid in pids_in(proc) + [proc.pid] if live.alive(pid)]
    assert left == [], "these outlived the program"
    said = str(why.value)
    assert "the moon never happened" in said and "after 0.2 seconds" in said, said


def test_c4_what_a_program_that_ended_left_in_its_group_ends_too():
    with live.start(["sh", "-c", "sleep 60 & echo $!"]) as proc:
        proc.finish()
        child, = pids_in(proc)
        assert live.alive(child)
    assert not live.alive(child)


def test_c4_a_wait_for_what_the_test_did_not_start_has_the_same_limit(monkeypatch):
    looks = iter([None, 0, "there"])
    assert live.until(lambda: next(looks), "a heartbeat") == "there"
    monkeypatch.setattr(live, "LIMIT", 0.2)
    with pytest.raises(AssertionError, match="a heartbeat never happened in 0.2 seconds"):
        live.until(lambda: False, "a heartbeat")


# ── C7: a test forces the order in which the steps of the fake tool end ──────

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "fake_tool.py")


@pytest.fixture()
def block(tmp_path):
    """Starts block N of a plan as `daw blocks` would: the fake tool, in a
    repository, with an implementer's prompt."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                    "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    (tmp_path / "prompt").write_text("You are DAW's implementer (block)")

    @contextlib.contextmanager
    def start(number, **env):
        env = dict(os.environ, FAKE_TOOL_BLOCKS=str(tmp_path), DAW_RUN_BLOCK=str(number), **env)
        with open(tmp_path / "prompt") as prompt, live.start(
                [sys.executable, FAKE], cwd=str(tmp_path), env=env, stdin=prompt) as proc:
            yield proc
    return start


def plan(tmp_path, *held):
    (tmp_path / "plan.json").write_text(json.dumps(
        {str(n): {"attempts": [live.held({"print": "over"})]} for n in held}))


def test_c7_held_steps_end_in_the_order_the_test_lets_them_go(tmp_path, block):
    plan(tmp_path, 1, 2)
    with block(1) as one, block(2) as two:
        two.wait(lambda: len(live.records(tmp_path / "starts.jsonl")) == 2, "both at work")
        live.let_go(tmp_path, 2)
        assert two.finish().stdout == "over\n"
        assert one.code is None, "block 1 ended before it was let go"
        live.let_go(tmp_path, 1)
        assert one.finish().returncode == 0


def test_c7_a_held_step_nobody_lets_go_fails_and_never_goes_on_by_itself(tmp_path, block):
    assert live.FOREVER > live.LIMIT, "it would end before the test that waits for it does"
    plan(tmp_path, 1)
    with block(1, FAKE_TOOL_HOLD="0.2") as one:
        done = one.finish()
    assert done.returncode == 1 and "over" not in done.stdout, done
    assert "block 1 was held for 0.2 seconds and no test let it go" in done.stderr, done


def test_c7_the_fake_tool_counts_its_starts_past_a_line_another_block_is_writing(tmp_path, block):
    (tmp_path / "plan.json").write_text(json.dumps(
        {"1": {"attempts": [{"print": "the first"}, {"print": "the second"}]}}))
    whole = json.dumps({"block": "1", "role": "implementer"})
    (tmp_path / "starts.jsonl").write_text(whole + "\n" + whole[:20])
    with block(1) as one:
        assert one.finish().stdout == "the second\n"
