"""#76: the settings that say how a test run goes (time limits and the other operational keys) are
the project's, read from the main checkout's board/config.json, never the ones an older ticket or
integration branch carries; the tree under test only supplies its files, so a test module a branch
adds is still selected. `actl doctor` names an open group whose branch carries other values.

Run: cd tests_devloop && python3 -m unittest test_run_limits_main"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from loop_harness import HOME, LOOP, LoopCase, git

sys.path.insert(0, LOOP)
sys.path.insert(0, os.path.join(HOME, "scripts"))
from core import testrun  # noqa: E402
from core.config import Config  # noqa: E402
import doctor  # noqa: E402
import testiface  # noqa: E402

IFACE = os.path.join(HOME, "scripts", "testiface.py")


class MainLimitsInForce(LoopCase):
    """A ticket worktree of int/g1, whose board/config.json is older than main's."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"HOME": os.path.join(self.tmp, "home")})
        patch.start()
        self.addCleanup(patch.stop)
        self.seen = os.path.join(self.tmp, "timeouts.txt")
        os.environ["FAKE_RUN_TIMEOUTS"] = self.seen

    def set_run_limit(self, seconds, where=None, message="limit"):
        where = where or self.proj
        path = os.path.join(where, "board", "config.json")
        with open(path) as fh:
            raw = json.load(fh)
        raw["tests"]["timeout_seconds"] = {"run": seconds}
        with open(path, "w") as fh:
            json.dump(raw, fh)
        git(where, "commit", "-q", "--allow-empty", "-am", message)

    def ticket_tree(self, branch_limit, main_limit):
        """int/g1 made while main said `branch_limit`; main then says `main_limit`; the ticket's
        worktree t/1 is made from int/g1, as the issuer makes it."""
        self.set_run_limit(branch_limit, message="branch limit")
        git(self.proj, "branch", "int/g1")
        self.set_run_limit(main_limit, message="main limit")
        tree = os.path.join(self.tmp, "wt", "t1")
        git(self.proj, "worktree", "add", "-q", "-b", "t/1", tree, "int/g1")
        return tree

    def limits_seen(self):
        with open(self.seen) as fh:
            return [line.split()[1] for line in fh.read().splitlines()]

    def run_ids(self, cfg, tree, name):
        return testrun.run(cfg, tree, "run", ["suite.base"], keep_dir=os.path.join(self.tmp, "out", name))

    def test_a_ticket_tree_that_says_1800_runs_with_mains_3600(self):
        tree = self.ticket_tree(1800, 3600)
        got = self.run_ids(Config(self.proj), tree, "up")
        self.assertEqual(got.status, testrun.GREEN, got.detail)
        self.assertEqual(self.limits_seen(), ["3600"], "the command's KEEPDAG_TEST_TIMEOUT")
        self.assertEqual((got.timeout, got.limit), (3600, "tests.timeout_seconds.run"))
        with open(os.path.join(got.log_dir, "run.log")) as fh:
            log = fh.read()
        self.assertIn("tests.timeout_seconds.run 3600 (the tree's: 1800)", log)
        self.assertIn("KEEPDAG_TEST_TIMEOUT=3600", log)

    def test_and_the_reverse_a_tree_that_says_3600_runs_with_mains_1800(self):
        tree = self.ticket_tree(3600, 1800)
        got = self.run_ids(Config(self.proj), tree, "down")
        self.assertEqual(self.limits_seen(), ["1800"])
        self.assertEqual(got.timeout, 1800)
        with open(os.path.join(got.log_dir, "run.log")) as fh:
            self.assertIn("tests.timeout_seconds.run 1800 (the tree's: 3600)", fh.read())

    def test_no_line_when_the_tree_agrees(self):
        tree = self.ticket_tree(3600, 3600)
        got = self.run_ids(Config(self.proj), tree, "same")
        self.assertEqual(self.limits_seen(), ["3600"])
        with open(os.path.join(got.log_dir, "run.log")) as fh:
            self.assertNotIn("is in force", fh.read())

    def test_a_limit_raised_on_main_while_the_issuer_runs_is_the_one_it_names(self):
        """The issuer reads its Config once, at its start; main's limit changes later."""
        tree = self.ticket_tree(1800, 1800)
        cfg = Config(self.proj)                 # the issuer's, read while main said 1800
        self.set_run_limit(3600, message="raised")
        got = self.run_ids(cfg, tree, "raised")
        self.assertEqual(self.limits_seen(), ["3600"])
        self.assertEqual((got.timeout, got.limit), (3600, "tests.timeout_seconds.run"),
                         "classify's cut margin and the feedback must use the limit testiface enforced")

    def test_actl_test_in_the_ticket_tree_reads_the_main_checkout(self):
        """No KEEPDAG_ROOT and no KEEPDAG_CODE_ROOT, cwd the ticket worktree (an agent's own run):
        the project root is the worktree's main repository, so main's limit is the one in force."""
        tree = self.ticket_tree(1800, 3600)
        env = {k: v for k, v in os.environ.items() if not k.startswith("KEEPDAG_")}
        env.update(KEEPDAG_TEST_OUT=os.path.join(self.tmp, "out", "bare"), FAKE_RUN_TIMEOUTS=self.seen)
        res = subprocess.run([sys.executable, IFACE, "run", "suite.base"], cwd=tree, env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.limits_seen(), ["3600"])

    def test_a_test_module_the_branch_adds_is_still_selected(self):
        """The descriptive part: the built-in select reads the map and roots from the project's
        config, and the files from the tree under test, so a module only the branch has is found."""
        tree = self.ticket_tree(1800, 3600)
        os.makedirs(os.path.join(tree, "tests"))
        with open(os.path.join(tree, "tests", "test_branch_only.py"), "w") as fh:
            fh.write("import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        pass\n")
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "a test module of the branch")
        ids, unmapped, why = testrun.select(Config(self.proj), tree, ["tests/test_branch_only.py"])
        self.assertEqual((ids, unmapped, why), (["test_branch_only"], [], None))
        self.assertFalse(os.path.exists(os.path.join(self.proj, "tests", "test_branch_only.py")))

    def add_group(self, gid, state, branch):
        self.pool.update(lambda tx: tx.put_group({"id": gid, "branch": branch, "state": state,
                                                   "members": []}), "test: group %s" % gid)

    def test_doctor_names_an_open_group_whose_branch_carries_another_limit(self):
        self.ticket_tree(1800, 3600)
        git(self.proj, "branch", "int/g2")            # made from main: the same values
        git(self.proj, "branch", "int/g3", "int/g1")  # old values, but landed
        self.add_group("g1", "open", "int/g1")
        self.add_group("g2", "open", "int/g2")
        self.add_group("g3", "landed", "int/g3")
        rows = doctor.branch_config_rows(self.proj)
        self.assertEqual(len(rows), 1, rows)
        severity, text, fix = rows[0]
        self.assertEqual((severity, fix), ("info", None))
        self.assertTrue(text.startswith("g1: int/g1's board/config.json differs"), text)
        self.assertIn("tests.timeout_seconds.run 3600 (int/g1: 1800)", text)
        self.assertIn("the project's values are the ones in force for g1", text)

    def test_doctor_prints_the_row(self):
        self.ticket_tree(1800, 3600)
        self.add_group("g1", "fixing", "int/g1")
        env = dict(self.env, HOME=os.environ["HOME"])
        res = subprocess.run([sys.executable, os.path.join(LOOP, "doctor.py")], cwd=self.proj, env=env,
                             capture_output=True, text=True, timeout=120)
        line = [x for x in res.stdout.splitlines() if x.startswith("info: g1: int/g1's board/config.json")]
        self.assertEqual(len(line), 1, res.stdout + res.stderr)


class Classification(unittest.TestCase):
    """The operational keys (#76 rule: the same tree gives the same rows under any value)."""

    def test_operational_keys_of_a_config(self):
        raw = {"environment_fail_fast_threshold": 8,
               "tests": {"timeout_seconds": {"run": 3600, "full": 7200}, "timeout_grace_seconds": 5,
                         "parallel": 2, "shard_stall_seconds": None, "run": "sh x.sh run",
                         "roots": ["e2e"], "unittest": {"roots": ["tests"]}, "adapter": "unittest"}}
        self.assertEqual(testiface.operational(raw), {
            "tests.timeout_seconds.run": 3600, "tests.timeout_seconds.full": 7200,
            "tests.timeout_grace_seconds": 5, "tests.parallel": 2, "tests.shard_stall_seconds": None,
            "environment_fail_fast_threshold": 8})
        self.assertEqual(testiface.operational({}), {})

    def test_the_note_compares_only_the_commands_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, full in (("main", 3600), ("tree", 7200)):
                os.makedirs(os.path.join(tmp, name, "board"))
                with open(os.path.join(tmp, name, "board", "config.json"), "w") as fh:
                    json.dump({"tests": {"timeout_seconds": {"full": full}}}, fh)
            main, tree = os.path.join(tmp, "main"), os.path.join(tmp, "tree")
            self.assertEqual(testiface.tree_note(main, tree, "run", 1800), "")
            self.assertIn("tests.timeout_seconds.full 3600 (the tree's: 7200)",
                          testiface.tree_note(main, tree, "full", 3600))
            self.assertEqual(testiface.tree_note(main, main, "full", 3600), "")

    def test_timeout_stops_process_group_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, stdout, stderr = testiface.launch(
                "sleep 6", [], dict(os.environ), tmp, tmp, "preflight",
                timeout=1, stdin_text="", split=True, grace=2.0,
            )
            self.assertIsNone(rc)
            self.assertEqual((stdout, stderr), ("", ""))
            with open(os.path.join(tmp, "preflight.log"), encoding="utf-8") as fh:
                log = fh.read()
            self.assertIn("testiface: unmeasured: timeout after 1s", log)


if __name__ == "__main__":
    unittest.main()
