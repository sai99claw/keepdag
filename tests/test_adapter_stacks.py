"""#229: a shard or in-process run stopped at its time limit leaves its Python stacks, and full.log
names the shard, its last started test and the stacks file.

Expected values are arithmetic from the ticket (L, M = min(30, max(1, L // 10))) and the fixture
text below, never read back from an adapter run."""

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import shutil
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_harness import SCRIPTS  # noqa: E402
from test_adapter_unittest import ParallelFixture, TWO_GREEN, clean_env  # noqa: E402


class T229Acceptance(ParallelFixture):
    """Items 1-4 and 6 of #229 (class StacksAtTheLimit of the test plan, named for the mark)."""

    HANG = '''import time, unittest


class T(unittest.TestCase):
    def test_hang(self):
        time.sleep(600)
'''
    HANGMOD = '''import time, unittest


def setUpModule():
    time.sleep(600)


class T(unittest.TestCase):
    def test_pass(self):
        pass
'''
    STACK_MARK = "most recent call first"

    @staticmethod
    def _margin(limit):
        return min(30, max(1, limit // 10))

    def _read(self, *parts):
        with open(os.path.join(*parts), encoding="utf-8", errors="replace") as handle:
            return handle.read()

    def _ends_with(self, text, word):
        return any(line.rstrip().endswith(word) for line in text.splitlines())

    def _expected_line(self, module, shard, limit, last):
        return ("adapter-unittest: shard %s (%s): stopped %ds before the run's limit of %ds "
                "(KEEPDAG_TEST_TIMEOUT / tests.timeout_seconds); last test started: %s; stacks in %s"
                % (module, shard, self._margin(limit), limit, last,
                   os.path.join(self.out, shard, "console.txt")))

    def test_sharded_full_leaves_stacks_and_names_the_stopped_shards(self):
        """Items 1-3: L 20 -> M 2; shard-2 (test_hang) and shard-3 (test_hangmod) are signalled,
        dump their stacks into console.txt, and full.log / stdout name them."""
        limit = 20
        self.assertEqual(self._margin(limit), 2)
        self.put("test_a.py", TWO_GREEN)
        self.put("test_hang.py", self.HANG)
        self.put("test_hangmod.py", self.HANGMOD)
        done, _ = self.full(env=self.env(KEEPDAG_TEST_TIMEOUT=str(limit), **self.cgroup))
        self.assertEqual(done.returncode, 2, done.stdout[-3000:] + done.stderr[-3000:])
        self.assertFalse(self.has_result(), "a stopped shard must leave no merged result.json")

        consoles = {k: self._read(self.out, "shard-%d" % k, "console.txt") for k in (1, 2, 3)}
        self.assertIn(self.STACK_MARK, consoles[2], "shard-2 console.txt has no stacks")
        self.assertIn(self.STACK_MARK, consoles[3], "shard-3 console.txt has no stacks")
        self.assertTrue(self._ends_with(consoles[2], "in test_hang"), "no `in test_hang` frame")
        self.assertTrue(self._ends_with(consoles[3], "in setUpModule"),
                        "no `in setUpModule` frame")
        # item 5 anchor: the shard that ended in time printed no stacks (shard-2 above did)
        self.assertNotIn(self.STACK_MARK, consoles[1], "a shard that ended in time has stacks")

        expected = {
            2: ("test_hang", self._expected_line("test_hang", "shard-2", limit,
                                                 "test_hang.T.test_hang")),
            3: ("test_hangmod", self._expected_line("test_hangmod", "shard-3", limit, "none")),
        }
        out_lines = done.stdout.splitlines()
        log = self.merged_log()
        log_lines = log.splitlines()
        for k, (module, line) in expected.items():
            with self.subTest(shard=k):
                self.assertEqual(out_lines.count(line), 1,
                                 "stdout lacks the line for shard-%d:\n%s" % (k, done.stdout))
                self.assertEqual(log_lines.count(line), 1, "full.log lacks the line for shard-%d" % k)
                header = [i for i, text in enumerate(log_lines)
                          if re.match(r"^==== shard %d/3 %s: timeout, " % (k, re.escape(module)),
                                      text)]
                self.assertEqual(len(header), 1, "no timeout header for shard-%d" % k)
                # item 1: stopped at L - M, plus the 1 s after SIGUSR1: well under L
                seconds = float(re.search(r": timeout, ([\d.]+) s,", log_lines[header[0]]).group(1))
                self.assertLess(seconds, limit - 0.5, "shard-%d ran to the limit itself" % k)
                at = log_lines.index(line)
                self.assertGreater(at, header[0], "the line comes before its shard's header")
                nxt = [i for i, text in enumerate(log_lines)
                       if i > header[0] and text.startswith("==== shard ")]
                end = nxt[0] if nxt else len(log_lines)
                stacks = [i for i in range(header[0], end) if self.STACK_MARK in log_lines[i]]
                self.assertTrue(stacks, "shard-%d's console text (stacks) is not in full.log" % k)
                self.assertLess(at, stacks[0], "the line comes after the shard's console text")
                run_log = self._read(self.out, "shard-%d" % k, "run.log") \
                    if os.path.exists(os.path.join(self.out, "shard-%d" % k, "run.log")) else ""
                if run_log.strip():
                    first = run_log.strip().splitlines()[0]
                    before = [i for i in range(header[0], at) if log_lines[i] == first]
                    self.assertTrue(before, "the line comes before shard-%d's run.log text" % k)
        self.assertNotIn("timeout after %ds" % limit, done.stdout, "today's wording stays")
        self.assertNotIn("timeout after %ds" % limit, log, "today's wording stays in full.log")

    def test_in_process_run_writes_its_stacks_before_testiface_stops_it(self):
        """Item 4: run.timeout 10 -> M 1 -> faulthandler's timer at 9 s writes into run.log."""
        limit = 10
        self.assertEqual(self._margin(limit), 1)
        self.put("test_hang.py", self.HANG)
        self.config(timeout_seconds={"run": limit}, timeout_grace_seconds=1)
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out, True)
        done = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "testiface.py"), "run", "test_hang.T.test_hang"],
            env=clean_env(KEEPDAG_ROOT=self.code, KEEPDAG_CODE_ROOT=self.code, KEEPDAG_TEST_OUT=out),
            cwd=self.code, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2, done.stdout[-3000:] + done.stderr[-3000:])
        lines = self._read(out, "run.log").splitlines()
        stop = [i for i, text in enumerate(lines)
                if text == "testiface: unmeasured: timeout after %ds" % limit]
        self.assertEqual(len(stop), 1, "testiface's own timeout line is missing")
        timer = [i for i, text in enumerate(lines)
                 if "Timeout (0:00:%02d)!" % (limit - self._margin(limit)) in text]
        self.assertTrue(timer, "no `Timeout (0:00:09)!` in run.log")
        mark = [i for i, text in enumerate(lines) if i > timer[0] and self.STACK_MARK in text]
        self.assertTrue(mark, "no stacks after the timer header")
        frame = [i for i, text in enumerate(lines)
                 if i > mark[0] and text.rstrip().endswith("in test_hang")]
        self.assertTrue(frame, "no `in test_hang` frame after the stacks header")
        self.assertLess(frame[0], stop[0], "the stacks come after testiface's timeout line")


class WaitChildUnits(unittest.TestCase):
    """wait_child wakes at the deadline instead of overshooting by a full 0.5 s poll."""

    def test_wait_child_does_not_overshoot_deadline_by_poll_interval(self):
        from unittest import mock
        spec = importlib.util.spec_from_file_location(
            "adapter_unittest_t229", os.path.join(SCRIPTS, "adapter-unittest.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        now = [100.0]
        sleeps = []
        child = mock.Mock(pid=424242, returncode=None)

        def fake_wait4(pid, opts):
            if opts == 0:
                child.returncode = -9
                return pid, 9, mock.Mock(ru_maxrss=0)
            return 0, 0, None

        def fake_sleep(dt):
            sleeps.append(dt)
            now[0] += dt

        with mock.patch.object(mod.time, "monotonic", side_effect=lambda: now[0]), \
             mock.patch.object(mod.time, "sleep", side_effect=fake_sleep), \
             mock.patch.object(mod.os, "wait4", side_effect=fake_wait4):
            rc, _, _ = mod.wait_child(child, 0.1)
        self.assertIsNone(rc)
        self.assertEqual(len(sleeps), 2)
        self.assertAlmostEqual(sleeps[0], 0.1)
        self.assertEqual(sleeps[1], 1)


if __name__ == "__main__":
    unittest.main()
