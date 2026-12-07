"""a release waits for calm (#89): before it starts, and before the run once more after rc 1"""

import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_release  # noqa: E402

PRESSURE = "load1 52.4 / 10 cpus (limit 1.5 per cpu)"
OTHERS = "also running on this machine: x"


class ReleaseCalm(test_release.ReleaseJobUnit):

    def limit(self, value=1.5):
        self.config(max_load_per_cpu=value)

    def ledger(self):
        return os.path.join(self.tmp, "wt", "runs", "release", "g1", "attempts.jsonl")

    def ledger_row(self, **row):
        os.makedirs(os.path.dirname(self.ledger()), exist_ok=True)
        with open(self.ledger(), "a") as fh:
            fh.write(json.dumps(dict({"sha": self.sha, "ran": True, "ok": False, "rc": 1}, **row)) + "\n")

    def last_row(self):
        with open(self.ledger()) as fh:
            return json.loads(fh.read().splitlines()[-1])

    def rc1(self, c, calls=None, requests=None):
        def open_fix(origin, request):
            if calls is not None:
                calls.append("open_fix")
            if requests is not None:
                requests.append(request)
            return ["9"], None
        with mock.patch.object(c, "open_fix", side_effect=open_fix), \
                mock.patch("core.host.wait_calm", side_effect=AssertionError("the controller must not block")), \
                mock.patch.object(c, "start_release",
                                  side_effect=lambda *a, **k: calls is not None and calls.append("start_release")):
            c.after_release("g1", {"kind": "release", "out": self.out({"ok": False, "text": "rc 1\nx"})}, 1)

    def test_rc1_with_pressure_opens_the_fix_ticket_and_holds_the_rerun_without_blocking(self):
        self.limit()
        self.ledger_row(pressure=PRESSURE)
        calls = []
        self.rc1(self.ctl(), calls)
        self.assertEqual(calls, ["open_fix"])
        g = self.g1()
        self.assertIsNone(g["job"])
        self.assertGreater(g["release_queued"]["calm_until"], time.time())
        self.assertEqual(g["release"], "pending")
        self.assertEqual(g["release_rerun"]["fix_tickets"], ["9"])

    def test_rc1_without_pressure_reruns_at_once(self):
        self.limit()
        self.ledger_row(pressure=None)
        calls = []
        self.rc1(self.ctl(), calls)
        self.assertEqual(calls, ["open_fix", "start_release"])

    def test_rc1_with_pressure_but_no_threshold_reruns_at_once(self):
        self.ledger_row(pressure=PRESSURE)
        calls = []
        self.rc1(self.ctl(), calls)
        self.assertEqual(calls, ["open_fix", "start_release"])

    def held_group(self, calm_until):
        self.pool.update(lambda tx: tx.put_group(dict(
            tx.data.groups["g1"], job=None, release_rerun={"fix_tickets": ["9"], "fix_open": [], "line": "fix ticket: #9"},
            release_queued={"rerun": {"fix_tickets": ["9"], "fix_open": [], "line": "fix ticket: #9"},
                            "release": None, "calm_until": calm_until})), "test: rerun waits for calm")

    def tick(self, pressure, calm_until):
        self.limit()
        self.held_group(calm_until)
        c = self.ctl()                          # a fresh controller: the hold is in the pool, not in memory
        with mock.patch("core.host.pressure", return_value=pressure), \
                mock.patch.object(c, "start_release") as start:
            t0 = time.time()
            c.start_queued_release()
        self.assertLess(time.time() - t0, 2)
        return start

    def test_the_held_rerun_is_not_started_while_pressured(self):
        self.tick(PRESSURE, time.time() + 600).assert_not_called()

    def test_the_held_rerun_starts_once_calm(self):
        start = self.tick(None, time.time() + 600)
        start.assert_called_once()
        self.assertEqual(start.call_args[1]["rerun"]["fix_tickets"], ["9"])

    def test_the_held_rerun_starts_when_the_wait_ran_out_though_still_pressured(self):
        self.tick(PRESSURE, time.time() - 1).assert_called_once()

    def test_idle_lines_say_the_rerun_waits_for_calm(self):
        from controller import idle
        self.held_group(time.time() + 600)
        lines = idle.idle_lines(self.snap(), cfg=self.ctl().cfg)
        self.assertTrue(any("g1 waits for the machine to calm down" in line for line in lines), lines)

    def test_fix_request_carries_the_pressure_and_who_else_runs(self):
        self.limit()
        self.ledger_row(pressure=PRESSURE)
        requests = []
        with mock.patch("core.machine.others_line", return_value=OTHERS):
            self.rc1(self.ctl(), requests=requests)
        self.assertIn(PRESSURE, requests[0])
        self.assertIn(OTHERS, requests[0])

    def test_fix_request_without_pressure_has_no_pressure_sentence(self):
        self.ledger_row(pressure=None)
        requests = []
        self.rc1(self.ctl(), requests=requests)
        self.assertNotIn("under pressure", requests[0])

    def run_release(self, cmd="true"):
        from core import release
        from core.config import Config
        self.config(release=cmd)
        return release.run(Config(self.proj), {"id": "g1", "members": ["1"]}, self.sha)

    def test_a_threshold_makes_the_release_wait_and_a_timeout_does_not_start_it(self):
        self.limit()
        marker = os.path.join(self.tmp, "ran")
        with mock.patch("core.release.host.wait_calm", return_value=PRESSURE) as wait, \
                mock.patch("core.release.machine.others_line", return_value=OTHERS):
            ok, text = self.run_release("touch %s" % marker)
        wait.assert_called_once()
        self.assertFalse(ok)
        self.assertIn(PRESSURE, text)
        self.assertIn(OTHERS, text)
        self.assertFalse(text.startswith("rc 1"))
        self.assertFalse(os.path.exists(marker))
        self.assertFalse(self.last_row()["ran"])

    def test_calm_release_starts_and_its_row_has_host_pressure_and_others(self):
        self.limit()
        with mock.patch("core.release.host.wait_calm", return_value=None), \
                mock.patch("core.release.host.pressure", return_value=PRESSURE), \
                mock.patch("core.release.machine.others_line", return_value=OTHERS):
            ok, _ = self.run_release()
        self.assertTrue(ok)
        row = self.last_row()
        self.assertEqual((row["pressure"], row["others"]), (PRESSURE, OTHERS))
        self.assertIn("load1", row["host"])

    def test_without_a_threshold_nothing_waits(self):
        with mock.patch("core.release.host.wait_calm", side_effect=AssertionError("waited")):
            ok, _ = self.run_release()
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
