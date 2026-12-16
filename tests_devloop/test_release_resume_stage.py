"""the release ledger and the resume variables (#89 part 2): runs/release/<gid>.attempts.jsonl,
DEVLOOP_RELEASE_RESUME / DEVLOOP_RELEASE_DONE, failure_text from the ledger"""

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402

MARK = "devloop-" + "stage:"
STAGES3 = "echo '%s build'; echo '%s staging'; echo '%s release-test'; " % (MARK, MARK, MARK)


class ResumeStage(LoopCase):

    def setUp(self):
        super().setUp()
        self.sha = git(self.proj, "rev-parse", "main").strip()
        self.group = {"id": "g1", "members": ["1"]}
        self.ledger = os.path.join(self.tmp, "wt", "runs", "release", "g1.attempts.jsonl")
        self.log = os.path.join(self.tmp, "wt", "runs", "release", "g1.log")
        self.seen = os.path.join(self.tmp, "seen")

    def go(self, cmd, sha=None):
        from core import release
        from core.config import Config
        self.config(release=cmd)
        return release.run(Config(self.proj), self.group, sha or self.sha)

    def rows(self):
        with open(self.ledger) as fh:
            return [json.loads(line) for line in fh.read().splitlines()]

    def dump(self):
        """A command part that writes the DEVLOOP_RELEASE_ resume variables it was given to self.seen."""
        return ('{ echo "RESUME=${DEVLOOP_RELEASE_RESUME-unset}"; echo "DONE=${DEVLOOP_RELEASE_DONE-unset}"; } > %s; '
                % self.seen)

    def seen_vars(self):
        with open(self.seen) as fh:
            return dict(line.split("=", 1) for line in fh.read().splitlines())

    def test_1_a_failed_run_appends_its_row_with_the_stages_in_order(self):
        ok, _ = self.go(STAGES3 + "exit 1")
        self.assertFalse(ok)
        rows = self.rows()
        self.assertEqual(len(rows), 1, rows)
        row = rows[0]
        self.assertEqual((row["sha"], row["rc"], row["timed_out"], row["ok"], row["ran"], row["deployed"]),
                         (self.sha, 1, False, False, True, False), row)
        self.assertEqual(row["stages"], ["build", "staging", "release-test"])
        self.assertTrue(row["started"] and row["ended"] and row["by"]["pid"], row)
        self.go("true")
        self.assertEqual([r["ok"] for r in self.rows()], [False, True], "the ledger is appended to, not rewritten")

    def test_1b_a_real_config_registers_the_release_and_keeps_the_ledger_out_of_its_dir(self):
        ok, text = self.go('cat "$KEEPDAG_MACHINE_RUN" > %s' % self.seen)
        self.assertTrue(ok, text)
        with open(self.seen) as fh:
            doc = json.load(fh)
        self.assertEqual((doc["project"], doc["what"]), (os.path.basename(self.proj), "release"), doc)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(os.listdir(os.path.join(self.tmp, "wt", "runs", "release", "g1")), [],
                         "the ledger is written into the release's own DEVLOOP_RELEASE_DIR")

    def test_2_the_same_sha_after_a_failed_run_gets_resume_and_done(self):
        self.go(STAGES3 + "exit 1")
        ok, _ = self.go(self.dump() + "true")
        self.assertTrue(ok)
        self.assertEqual(self.seen_vars(), {"RESUME": "release-test", "DONE": "build,staging"})

    def test_3a_another_sha_gets_neither(self):
        self.go(STAGES3 + "exit 1")
        with open(os.path.join(self.proj, "x.txt"), "w") as fh:
            fh.write("x\n")
        git(self.proj, "add", "x.txt")
        git(self.proj, "commit", "-q", "-m", "x")
        self.go(self.dump() + "true", sha=git(self.proj, "rev-parse", "main").strip())
        self.assertEqual(self.seen_vars(), {"RESUME": "unset", "DONE": "unset"})

    def test_3b_after_an_ok_run_neither(self):
        self.go(STAGES3 + "true")
        self.go(self.dump() + "true")
        self.assertEqual(self.seen_vars(), {"RESUME": "unset", "DONE": "unset"})

    def test_3c_after_a_deployed_run_neither(self):
        self.go(STAGES3 + "echo '%s deployed'; echo '%s android'; exit 1" % (MARK, MARK))
        self.assertTrue(self.rows()[-1]["deployed"])
        self.go(self.dump() + "true")
        self.assertEqual(self.seen_vars(), {"RESUME": "unset", "DONE": "unset"})

    def test_3d_a_failed_run_that_printed_no_stage_gives_neither(self):
        self.go("exit 1")
        self.go(self.dump() + "true")
        self.assertEqual(self.seen_vars(), {"RESUME": "unset", "DONE": "unset"})

    def test_3e_inherited_variables_are_not_passed_on(self):
        with mock.patch.dict(os.environ, {"DEVLOOP_RELEASE_RESUME": "staging", "DEVLOOP_RELEASE_DONE": "build"}):
            self.go(self.dump() + "true")
        self.assertEqual(self.seen_vars(), {"RESUME": "unset", "DONE": "unset"})

    def test_3f_a_run_whose_command_never_started_does_not_hide_the_failed_one(self):
        self.go(STAGES3 + "exit 1")
        self.config(worktree_setup='case "$PWD" in */release-*) exit 1;; esac')
        ok, _ = self.go("touch %s" % self.seen)
        self.assertFalse(ok)
        self.assertFalse(os.path.exists(self.seen))
        self.assertEqual([r["ran"] for r in self.rows()], [True, False])
        self.config(worktree_setup=None)
        self.go(self.dump() + "true")
        self.assertEqual(self.seen_vars(), {"RESUME": "release-test", "DONE": "build,staging"})

    def test_3g_done_lists_each_earlier_stage_once_and_not_the_resumed_one(self):
        self.go("echo '{m} build'; echo '{m} test'; echo '{m} build'; echo '{m} test'; exit 1".format(m=MARK))
        self.go(self.dump() + "true")
        self.assertEqual(self.seen_vars(), {"RESUME": "test", "DONE": "build"})

    def test_4_failure_text_reads_the_ledger_after_the_log_is_emptied(self):
        from core import release
        self.go(STAGES3 + "exit 1")
        with open(self.log, "w"):
            pass
        text = release.failure_text(self.log, "rc 1\nx")
        self.assertIn("last step: release-test", text.split("\n"))
        self.go(STAGES3 + "echo '%s deployed'; exit 1" % MARK)
        with open(self.log, "w"):
            pass
        self.assertTrue(release.deployed(self.log))

    def test_5_tickets_release_reruns_with_the_resume_variables(self):
        self.config(release=STAGES3 + "exit 7")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        g = self.snap().groups["g1"]
        self.assertEqual(g["release"], "failed", g.get("history"))
        self.config(release=self.dump() + "true")
        res = self.run_py("tickets.py", "release", "--by", "user", "g1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_vars(), {"RESUME": "release-test", "DONE": "build,staging"})
        self.assertEqual(self.snap().groups["g1"]["release"], "ok")


if __name__ == "__main__":
    unittest.main()
