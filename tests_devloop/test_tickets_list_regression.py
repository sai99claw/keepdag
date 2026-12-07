"""New gap 2: `actl tickets list` shows a regression that is running for a group ("regression: full,
since HH:MM"); `regression-int-gN.json` is absent while a run is in progress, so the group's job and
the regression's live record are what say so.

Run: cd tests_devloop && python3 -m unittest test_tickets_list_regression"""

import calendar
import os
import subprocess
import sys
import time

from loop_harness import LoopCase, git

from core import inflight, osx  # noqa: E402
from core.config import Config  # noqa: E402


class ListShowsRegression(LoopCase):
    def setUp(self):
        super().setUp()
        self.proc = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.proc.wait)
        self.addCleanup(self.proc.kill)
        started = time.time() - 600
        self.started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started))
        self.local = time.strftime("%H:%M", time.localtime(calendar.timegm(time.gmtime(started))))
        self.stamp = {"pid": self.proc.pid, "host": osx.host(), "boot": osx.boot_id(), "started": self.started}
        git(self.proj, "branch", "int/g1", "main")

    def group(self, gid, job):
        def change(tx):
            tx.put_group({"id": gid, "branch": "int/%s" % gid, "base": git(self.proj, "rev-parse", "main"),
                          "state": "pr", "alone": False, "members": [], "fix_round": 0, "job": job,
                          "created": osx.now()})
        self.pool.update(change, "test: group")

    def live(self, stage):
        inflight.put(Config(self.proj), "regression-int-g1", {
            "kind": "regression", "stamp": self.stamp, "group": "g1", "branch": "int/g1", "stage": stage,
            "since": osx.now()})

    def listing(self):
        res = self.run_py("tickets.py", "list")
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def test_a_running_full_stage_is_shown_with_its_start_time(self):
        self.group("g1", {"kind": "regression", "stamp": self.stamp, "out": "x.json"})
        self.live("full")
        self.assertIn("regression: full, since %s" % self.local, self.listing())

    def test_the_quick_stage_is_named(self):
        self.group("g1", {"kind": "regression", "stamp": self.stamp, "out": "x.json"})
        self.live("quick")
        self.assertIn("regression: quick, since %s" % self.local, self.listing())

    def test_a_started_regression_with_no_live_record_yet_is_still_shown(self):
        self.group("g1", {"kind": "regression", "stamp": self.stamp, "out": "x.json"})
        self.assertIn("regression: starting, since %s" % self.local, self.listing())

    def test_a_group_with_no_regression_or_a_dead_one_shows_no_line(self):
        self.group("g1", None)
        self.assertNotIn("regression:", self.listing())
        self.group("g1", {"kind": "regression", "stamp": dict(self.stamp, pid=2 ** 22 + 12345), "out": "x.json"})
        self.assertNotIn("regression:", self.listing())

    def test_a_fixer_job_is_not_a_regression(self):
        self.group("g1", {"kind": "fixer", "stamp": self.stamp, "out": "x.json"})
        self.assertNotIn("regression:", self.listing())
