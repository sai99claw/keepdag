"""#90 (R4): a command that ended out of quota does not use up the next command's time, the caller's
own limit still bounds the run, and a timed-out run names the processes it left running."""

import json
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402

QUOTA = "Error: usage limit reached"


def cmd(script, model):
    return ["sh", "-c", "cat >/dev/null; " + script, "sh", "--model", model]


def quota_after(seconds, model="m1"):
    return cmd("sleep %s; echo '%s'; exit 1" % (seconds, QUOTA), model)


def done_after(seconds, model="m2"):
    return cmd("sleep %s; echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\"" % seconds, model)


class R4Acceptance(LoopCase):
    WAITED = r"(\d+) s passed since it started"

    def setUp(self):
        super().setUp()
        from unittest import mock
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)

    def cfg(self, worker, **devloop):
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(agents_cfg, worker=worker), **devloop)
        return Config(self.proj)

    def start(self, chain, limit, **kw):
        from core import agents
        p = agents.start(self.cfg(chain), "worker", "go", self.proj, os.path.join(self.tmp, "run"), limit, **kw)
        self.addCleanup(p.stop)
        return p

    def test_1_the_next_command_gets_the_whole_limit(self):
        # limit 4 s; the first command says quota after 2.5 s; the second needs 3 s (more than the 1.5 s left)
        hand = self.start([quota_after(2.5), done_after(3)], 4).finish()
        self.assertFalse(hand.timed_out, hand.problem())
        self.assertEqual(hand.cost["outcome"], "done")
        self.assertEqual(hand.cost["fell_back_from"][0]["outcome"], "out of quota")

    def test_2_the_callers_deadline_still_stops_the_next_command(self):
        began = time.time()
        deadline = began + 4
        p = self.start([quota_after(2.5), cmd("sleep 30", "m2")], 4,
                       outer=lambda: (deadline - time.time(), "the caller's limit"))
        hand = p.finish()
        self.assertTrue(hand.timed_out)
        self.assertLessEqual(p.ended, deadline + 3)     # stopped at the deadline (TERM and reaping take a moment)
        self.assertIn("(the caller's limit)", hand.problem())

    def test_3_a_timeout_ends_the_run_without_the_next_command(self):
        from core import cooldown
        marker = os.path.join(self.tmp, "second-ran")
        first = cmd("sleep 30", "m1")
        p = self.start([first, cmd("touch %s" % marker, "m2")], 1.5)
        hand = p.finish()
        self.assertTrue(hand.timed_out)
        self.assertEqual(hand.cost["outcome"], "timeout")
        self.assertEqual(p.tried, [])
        self.assertFalse(os.path.exists(marker))
        self.assertIsNone(cooldown.blocking(first, time.time()))

    def test_4_a_silent_command_that_hands_in_is_not_stopped(self):
        hand = self.start([cmd("echo working; sleep 3; echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\"", "m1")],
                          6).finish()
        self.assertFalse(hand.timed_out, hand.problem())
        self.assertEqual(hand.cost["outcome"], "done")

    def test_5_a_timeout_names_the_child_still_running(self):
        hand = self.start([cmd("sleep 301 & wait", "m1")], 1.5).finish()
        self.assertTrue(hand.timed_out)
        text = hand.problem()
        self.assertRegex(text, r"; processes still running when it was stopped: pid \d+ \(\d+ s\) sleep 301")

    def test_5_the_watched_wait_names_it_too(self):
        hand = self.start([cmd("sleep 302 & wait", "m1")], 1.5).finish(watch=lambda: False, interval=0.5)
        self.assertTrue(hand.timed_out)
        self.assertIn("sleep 302", hand.problem())

    def test_6_a_timeout_with_no_child_says_none(self):
        hand = self.start([cmd("exec sleep 30", "m1")], 1.5).finish()
        self.assertTrue(hand.timed_out)
        self.assertTrue(hand.problem().endswith(
            "; processes still running when it was stopped: none besides the command itself"), hand.problem())

    def test_7_cost_row_and_timeout_text_count_from_start(self):
        # the first command says quota after 2 s; the second runs into its own 2.5 s limit
        hand = self.start([quota_after(2), cmd("sleep 30", "m2")], 2.5).finish()
        self.assertTrue(hand.timed_out)
        self.assertGreaterEqual(hand.cost["seconds"], 4.4)
        waited = int(re.search(self.WAITED, hand.problem()).group(1))
        self.assertGreaterEqual(waited, 4)


class RunningTextUnits(unittest.TestCase):
    def test_could_not_be_listed(self):
        from core import agents
        self.assertEqual(agents.running_text(None, 1),
                         "processes still running when it was stopped: could not be listed")

    def test_at_most_ten_lines_cut_to_width(self):
        from core import agents
        procs = [(100 + i, 50 - i, "x" * 500) for i in range(12)]
        text = agents.running_text([(1, 99, "leader")] + procs, 1)
        self.assertNotIn("leader", text)
        self.assertEqual(text.count("pid "), agents.RUNNING_MOST)
        self.assertIn("pid 100 (50 s) " + "x" * agents.RUNNING_WIDTH + ";", text)
        self.assertNotIn("x" * (agents.RUNNING_WIDTH + 1), text)
        self.assertTrue(text.endswith(" and 2 more"))

    def test_group_processes_oldest_first(self):
        import subprocess
        from core import osx
        proc = subprocess.Popen(["sh", "-c", "sleep 303 & sleep 1; sleep 304 & wait"], start_new_session=True)
        try:
            time.sleep(2.5)
            found = osx.group_processes(proc.pid)
        finally:
            osx.kill_tree(proc.pid)
            proc.wait()
        lines = [c for _, _, c in found]
        self.assertEqual(found[0][0], proc.pid)
        self.assertLess(lines.index("sleep 303"), lines.index("sleep 304"))

    def test_etime(self):
        from core import osx
        self.assertEqual(osx._etime_seconds("01:02"), 62)
        self.assertEqual(osx._etime_seconds("1-02:03:04"), 86400 + 7384)
        self.assertIsNone(osx._etime_seconds("x"))


if __name__ == "__main__":
    unittest.main()
