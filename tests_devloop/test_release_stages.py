"""devloop.release_stages (#48 item 3, D-114 point 3): in the stable phase the release runs its
stages in order (command, check), a failed check runs that stage's rollback, a failed command
stops without one, nothing is retried"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402

MARK = "devloop-" + "stage:"


class ReleaseStages(LoopCase):

    def setUp(self):
        super().setUp()
        self.sha = git(self.proj, "rev-parse", "main").strip()
        self.group = {"id": "g1", "members": ["1"]}
        self.trace = os.path.join(self.tmp, "trace.txt")
        self.ledger = os.path.join(self.tmp, "wt", "runs", "release", "g1.attempts.jsonl")
        self.log = os.path.join(self.tmp, "wt", "runs", "release", "g1.log")

    def mark(self, word):
        return "echo %s >> %s" % (word, self.trace)

    def stage(self, name, command="true", check="true", rollback=True):
        st = {"name": name, "command": "%s; %s" % (self.mark(name + "-command"), command),
              "check": "%s; %s" % (self.mark(name + "-check"), check)}
        if rollback:
            st["rollback"] = self.mark(name + "-rollback")
        return st

    def go(self, stages, phase="stable", **extra):
        from core import release
        from core.config import Config
        self.config(phase=phase, release_stages=stages, release=self.mark("release"), **extra)
        return release.run(Config(self.proj), self.group, self.sha)

    def traced(self):
        try:
            with open(self.trace) as fh:
                return fh.read().split()
        except OSError:
            return []

    def rows(self):
        with open(self.ledger) as fh:
            return [json.loads(line) for line in fh.read().splitlines()]

    def log_text(self):
        with open(self.log) as fh:
            return fh.read()

    def test_1_two_stages_pass_in_order_and_the_release_is_ok(self):
        ok, text = self.go([self.stage("staging"), self.stage("prod")])
        self.assertTrue(ok, text)
        self.assertEqual(self.traced(), ["staging-command", "staging-check", "prod-command", "prod-check"])
        log = self.log_text()
        self.assertIn("%s stage staging\n" % MARK, log)
        self.assertIn("%s stage prod\n" % MARK, log)
        self.assertLess(log.index("stage staging"), log.index("stage prod"))
        row = self.rows()[-1]
        self.assertEqual((row["ok"], row["rc"], row["stages"]), (True, 0, ["stage staging", "stage prod"]), row)

    def test_2_a_failed_check_runs_its_own_rollback_once_and_names_the_stage(self):
        from core import release
        ok, text = self.go([self.stage("staging"), self.stage("prod", check="exit 3")])
        self.assertFalse(ok)
        self.assertEqual(self.traced(), ["staging-command", "staging-check", "prod-command", "prod-check",
                                         "prod-rollback"])
        self.assertEqual(release.staged_failure(text), "prod")
        self.assertFalse(release.product_failed(text), "a staged failure is not the rc 1 that is run once more")
        self.assertEqual(len(self.rows()), 1, "nothing is retried")

    def test_3_a_failed_command_runs_no_rollback_and_names_the_stage(self):
        from core import release
        ok, text = self.go([self.stage("staging"), self.stage("prod", command="exit 1")])
        self.assertFalse(ok)
        self.assertEqual(self.traced(), ["staging-command", "staging-check", "prod-command"])
        self.assertEqual(release.staged_failure(text), "prod")
        self.assertFalse(release.product_failed(text))
        self.assertIn("no rollback", text.split("\n")[0])

    def test_4_the_deadline_stops_the_stage_and_reports_its_timeout(self):
        from core import release
        ok, text = self.go([self.stage("staging"), self.stage("prod", command="sleep 30; %s" % self.mark("late"))],
                           release_timeout_seconds=2)
        self.assertFalse(ok)
        self.assertNotIn("late", self.traced())
        self.assertEqual(release.staged_failure(text), "prod")
        self.assertIn("command timeout", text.split("\n")[0])
        self.assertTrue(self.rows()[-1]["timed_out"])

    def test_5a_iterate_with_stages_runs_devloop_release(self):
        ok, text = self.go([self.stage("staging")], phase="iterate")
        self.assertTrue(ok, text)
        self.assertEqual(self.traced(), ["release"])

    def test_5b_stable_without_stages_runs_devloop_release(self):
        ok, text = self.go(None)
        self.assertTrue(ok, text)
        self.assertEqual(self.traced(), ["release"])

    def test_5c_the_pool_phase_record_decides(self):
        from core import phase
        from core.config import Config
        cfg_path = os.path.join(self.proj, "board", "config.json")
        self.config(phase="iterate")
        self.pool.update(lambda tx: phase.set_phase(tx, Config(self.proj), "stable", "test"), "test: stable")
        with open(cfg_path) as fh:
            self.assertEqual(json.load(fh)["devloop"]["phase"], "iterate")
        ok, text = self.go([self.stage("staging")], phase="iterate")
        self.assertTrue(ok, text)
        self.assertEqual(self.traced(), ["staging-command", "staging-check"])

    def test_6_a_duplicate_or_empty_stage_name_is_refused_naming_the_key(self):
        from core import osx
        from core.config import Config
        for stages in ([self.stage("a"), self.stage("a")], [self.stage("")], [{"command": "true", "check": "true"}]):
            self.config(release_stages=stages)
            with self.assertRaises(osx.OSFailure) as ctx:
                Config(self.proj)
            self.assertIn("devloop.release_stages", str(ctx.exception))


class StagedReleasePage(LoopCase):
    """At landing, a stable project's failed stage check: one decision page naming the stage, no rerun."""

    def test_the_page_names_the_stage_and_nothing_is_retried(self):
        trace = os.path.join(self.tmp, "trace.txt")
        self.config(phase="stable", sandbox="off", release_stages=[
            {"name": "staging", "command": "echo staging-command >> %s" % trace, "check": "true"},
            {"name": "prod", "command": "echo prod-command >> %s" % trace, "check": "exit 1",
             "rollback": "echo prod-rollback >> %s" % trace}])
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "landed")
        self.assertEqual(self.snap().groups["g1"]["release"], "failed")
        with open(trace) as fh:
            self.assertEqual(fh.read().split(), ["staging-command", "prod-command", "prod-rollback"])
        rows = [r for r in self.snap().inbox.values() if r["kind"] == "decision" and r["ref"] == "g1"]
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("stopped at stage prod", rows[0]["text"])
        self.assertNotIn("not rolled back", rows[0]["text"])


if __name__ == "__main__":
    unittest.main()
