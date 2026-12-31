"""#119: a heavy test run on macOS wakes the display and keeps it on until it ends."""

import contextlib
import io
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP  # noqa: E402
sys.path.insert(0, LOOP)
from core import testrun  # noqa: E402


class DisplayOn(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls = os.path.join(tmp.name, "calls")
        fake = os.path.join(tmp.name, "caffeinate")
        with open(fake, "w") as fh:
            fh.write('#!/bin/sh\necho "$*" >> "%s"\n[ "$1" = -d ] && exec sleep 30\nexit 0\n' % self.calls)
        os.chmod(fake, 0o755)
        for patch in (mock.patch.object(testrun, "CAFFEINATE", fake), mock.patch.object(testrun.sys, "platform", "darwin")):
            patch.start()
            self.addCleanup(patch.stop)

    def cfg(self, heavy=("e2e/*",)):
        return types.SimpleNamespace(heavy_tests=heavy and list(heavy), home="/nowhere", root=None, raw={},
                                     env=lambda **kw: dict(os.environ))

    def lines(self):
        until = time.time() + 10
        while time.time() < until:
            if os.path.exists(self.calls):
                with open(self.calls) as fh:
                    got = sorted(fh.read().splitlines())
                if len(got) == 2:
                    return got
            time.sleep(0.02)
        self.fail("caffeinate was not started twice")

    def test_the_display_is_on_while_the_tests_run_and_let_go_after(self):
        started, real = [], testrun.osx.spawn

        def spawn(*a, **kw):
            started.append(real(*a, **kw))
            return started[-1]

        def tests(*a, **kw):
            self.assertEqual(self.lines(), ["-d -w %d" % os.getpid(), "-u -t 5"])
            self.assertIsNone(started[0].poll(), "still held while the tests run")
            return testrun.osx.Result(0, "", "")

        with mock.patch.object(testrun.osx, "spawn", spawn), mock.patch.object(testrun.osx, "run", tests):
            self.assertEqual(testrun.run(self.cfg(), "/nowhere", "full").status, testrun.GREEN)
        self.assertIsNotNone(started[0].poll(), "let go when the run ended")

    def test_who_leaves_the_display_alone(self):
        for what, cfg, command, ids in (("a light run", self.cfg(), "run", ["unit/a"]),
                                        ("no heavy_tests", self.cfg(None), "full", []),
                                        ("an empty list", self.cfg(()), "full", [])):
            with self.subTest(what):
                self.assertIsNone(testrun.display_kept_on(cfg, command, ids))
        with mock.patch.object(testrun.sys, "platform", "linux"):
            self.assertIsNone(testrun.display_kept_on(self.cfg(), "full", []))
        with mock.patch.object(testrun, "CAFFEINATE", "/nowhere/caffeinate"):
            self.assertIsNone(testrun.display_kept_on(self.cfg(), "full", []))

    def test_a_heavy_id_holds_it(self):
        awake = testrun.display_kept_on(self.cfg(), "run", ["e2e/a"])
        self.assertIsNotNone(awake)
        said = io.StringIO()
        self.lines()
        with contextlib.redirect_stderr(said):
            testrun.display_let_go(awake)
        self.assertEqual(said.getvalue(), "", "nothing to say when it worked")
        self.assertFalse(os.path.exists(awake.log))

    def test_a_failure_leaves_one_line(self):
        fake = os.path.join(os.path.dirname(self.calls), "broken")
        with open(fake, "w") as fh:
            fh.write("#!/bin/sh\nexit 3\n")
        os.chmod(fake, 0o755)
        with mock.patch.object(testrun, "CAFFEINATE", fake):
            awake = testrun.display_kept_on(self.cfg(), "full", [])
        awake.wait()
        until = time.time() + 10
        while not os.path.getsize(awake.log) and time.time() < until:
            time.sleep(0.05)
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            testrun.display_let_go(awake)
        self.assertEqual(said.getvalue(), "display: waking the display failed (rc 3); keeping it on ended early "
                                          "(rc 3); tests that count frames may go red\n")


if __name__ == "__main__":
    unittest.main()
