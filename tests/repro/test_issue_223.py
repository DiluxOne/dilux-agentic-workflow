"""Issue #223: two tests of parallel blocks assume which independent block finishes first.

The product is right to integrate independent blocks in the order they finish. The
reporter expects `test_a_stop_file_stops_every_block_and_the_next_run_goes_on` to pass
when block 3 finishes before block 2, and
`test_under_step_by_step_a_reviewed_block_waits_for_its_commits_approval` to pass when
block 2 finishes before block 1. Here each order is forced through the fake tool (a block
it holds waits for the test's `go-<N>` file), and the two tests are run as they are.
"""
import os
import sys
import threading
import time

TESTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, TESTS)

import test_parallel_blocks as tpb  # noqa: E402
from test_daw_run import env  # noqa: E402,F401  (the fixture the two tests ask for)


def _later(wait_for, then, seconds=60):
    """Run `then()` in the background once `wait_for()` holds (or after `seconds`)."""
    def work():
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if wait_for():
                    break
            except ValueError:      # a journal line that is half written
                pass
            time.sleep(0.05)
        then()
    threading.Thread(target=work, daemon=True).start()


def test_the_stop_file_test_passes_when_block_3_finishes_before_block_2(tmp_path, env, monkeypatch):
    real_go = tpb.Project.go

    def go(self, *numbers):
        for n in numbers:
            if n == 2:      # block 2 is let go only once block 3 is integrated
                _later(lambda: 3 in self.integrated(), lambda: real_go(self, 2))
            else:
                real_go(self, n)

    monkeypatch.setattr(tpb.Project, "go", go)
    tpb.test_a_stop_file_stops_every_block_and_the_next_run_goes_on(tmp_path, env)


def test_the_approval_test_passes_when_block_2_finishes_before_block_1(tmp_path, env, monkeypatch):
    real_plan, real_run = tpb.Project.plan, tpb.Project.run

    def plan(self, plan):      # block 1 stays at work until the test lets it go
        held = {k: dict(v) for k, v in plan.items()}
        held["1"]["attempts"] = [dict(a, hold=True) for a in held["1"]["attempts"]]
        real_plan(self, held)

    def run(self, *args, **fake):      # block 1 is let go once block 2 is reviewed
        _later(lambda: 2 in [r["block"] for r in self.records("block-ready")],
               lambda: real_go(self, 1))
        return real_run(self, *args, **fake)

    real_go = tpb.Project.go
    monkeypatch.setattr(tpb.Project, "plan", plan)
    monkeypatch.setattr(tpb.Project, "run", run)
    tpb.test_under_step_by_step_a_reviewed_block_waits_for_its_commits_approval(tmp_path, env)
