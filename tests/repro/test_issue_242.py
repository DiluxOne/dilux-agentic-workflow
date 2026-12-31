"""Issue #242: `live.alive` says a process runs when it is reaped between its two looks.

`alive(pid)` asks `os.kill(pid, 0)` and then opens `/proc/<pid>/stat`. The reporter
expects that, on a system with `/proc`, a process reaped between the two is not alive,
instead of `except OSError: return True` answering "alive".
"""
import os
import signal
import subprocess
import sys

import pytest

TESTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TESTS)

import live  # noqa: E402


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="needs /proc")
def test_a_process_reaped_after_the_signal_zero_look_is_not_alive(monkeypatch):
    proc = subprocess.Popen(["sleep", "60"])
    real_kill = os.kill

    def kill_then_reap(pid, number):
        real_kill(pid, number)
        if pid == proc.pid and number == 0:
            real_kill(pid, signal.SIGKILL)
            proc.wait()

    monkeypatch.setattr(live.os, "kill", kill_then_reap)
    try:
        answer = live.alive(proc.pid)
    finally:
        monkeypatch.undo()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert not os.path.exists("/proc/%d" % proc.pid)
    assert answer is False
