"""The fix round's lifecycle across restarts and quota waits (#70 one fixer per group, #68 a round
whose agent never ran is not counted, #69 a fixing group whose branch moved goes back to the
regression, and a quota sleep moves to a command that became usable)."""

import json
import os
import signal
import subprocess
import threading
import time
from unittest import mock

from loop_harness import LOOP, LoopCase, git  # noqa: F401  (sets sys.path)
from core import cooldown, osx, ticketlock  # noqa: E402


class FixerCase(LoopCase):
    """A project with merged ticket 1 in group g1 (branch int/g1 one commit past main) and helpers
    to run auto_fixer.py as the controller would, or the controller's own steps."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key, None)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key, None)
        from core.config import Config
        self.cfg = Config(self.proj)
        self.add(1, state="merged", group="g1")
        git(self.proj, "branch", "int/g1", "main")
        self.measured = self.commit_on_branch("impl_1.txt", "red\n", "impl 1")
        self.report = self.write_report("red.json", self.measured)

    # ------------------------------------------------------------ helpers

    def commit_on_branch(self, name, text, subject):
        """One commit on int/g1 made in a throwaway worktree (the branch ref moves, nothing else)."""
        tree = os.path.join(self.tmp, "c-%d" % int(time.time() * 1000))
        git(self.proj, "worktree", "add", "-q", "--detach", tree, "int/g1")
        with open(os.path.join(tree, name), "w") as fh:
            fh.write(text)
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "--allow-empty", "-m", subject)
        sha = git(tree, "rev-parse", "HEAD")
        git(self.proj, "worktree", "remove", "--force", tree)
        git(self.proj, "update-ref", "refs/heads/int/g1", sha)
        return sha

    def write_report(self, name, sha):
        path = os.path.join(self.tmp, name)
        report = {"status": "red", "summary": "1 failing", "failures": [{"id": "suite.red"}]}
        if sha:
            report["sha"] = sha
        with open(path, "w") as fh:
            json.dump(report, fh)
        return path

    def head(self):
        return git(self.proj, "rev-parse", "int/g1")

    def put(self, **fields):
        g = {"id": "g1", "branch": "int/g1", "state": "fixing", "members": ["1"], "fix_round": 1,
             "fix_report": self.report, "job": {"kind": "fixer", "claim": "c1", "out": self.report,
                                                "stamp": dict(osx.stamp(), boot="not-this-boot")}}
        g.update(fields)
        for key in [k for k, v in g.items() if v is None]:
            g.pop(key)
        self.pool.update(lambda tx: tx.put_group(g), "test: group g1")

    def group(self):
        return self.snap().groups["g1"]

    def ctl(self, forever=True):
        import ticket_controller
        c = ticket_controller.Controller(self.cfg, self.pool)
        c.forever = forever
        return c

    def hold_lock(self):
        fd = ticketlock.take_fixer(self.cfg, "g1")
        self.assertIsNotNone(fd, "fixture: the fixer lock of g1 is free")
        self.addCleanup(self.drop_fd, fd)
        return fd

    @staticmethod
    def drop_fd(fd):
        try:
            os.close(fd)
        except OSError:
            pass

    def fixer_calls(self):
        path = os.path.join(os.path.dirname(self.plan_path), "count-fixer-g1")
        if not os.path.exists(path):
            return 0
        with open(path) as fh:
            return int(fh.read())

    def commits(self):
        return int(git(self.pool_path, "rev-list", "--count", "HEAD"))

    def cool_the_fixer(self, seconds=3600):
        """Every command of the fixer's chain out of quota for `seconds`: its agent waits."""
        for argv in self.cfg.agent_chain("fixer"):
            cooldown.record_quota(argv, time.time() + seconds, "usage limit reached", "p", "fixer")

    def free_the_fixer(self):
        cooldown.drop(lambda key, rec: True)

    def start_fixer_process(self, claim="c1", rnd=1):
        env = dict(self.env)
        if claim:
            env["DEVLOOP_FIXER_CLAIM"] = claim
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "auto_fixer.py"), "--group", "g1", "--report",
                                 self.report, "--round", str(rnd)], cwd=self.proj, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return proc

    def wait_for(self, what, proc=None, timeout=60):
        deadline = time.time() + timeout
        while not what():
            if proc is not None and proc.poll() is not None:
                self.fail("auto_fixer exited (rc %s) first: %s" % (proc.returncode, proc.stdout.read()))
            if time.time() > deadline:
                self.fail("timed out")
            time.sleep(0.1)

    def finish(self, proc, timeout=60):
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out

    def advance(self):
        """advance_groups with start_regression / start_fixer recorded instead of run."""
        ctl = self.ctl(forever=False)
        ctl.follow_main = lambda g: False
        calls = []
        ctl.start_regression = lambda g: calls.append(("regression", g["id"]))
        ctl.start_fixer = lambda gid, report, rnd: calls.append(("fixer", gid, report, rnd))
        ctl.advance_groups(self.snap())
        return calls


class OneFixerPerGroup(FixerCase):
    """#70: the group's fixer lock, the claim on the job, and the checks that keep a fixer whose
    round is over from starting its agent."""

    def test_a_second_fixer_of_the_group_exits_5_and_writes_nothing(self):
        self.put(job=None)
        self.hold_lock()
        before = self.commits()
        res = self.run_py("auto_fixer.py", "--group", "g1", "--report", self.report, "--round", "1")
        self.assertEqual(res.returncode, 5, res.stdout + res.stderr)
        self.assertIn("another fixer of g1 holds", res.stderr)
        self.assertEqual(self.commits(), before, "the second fixer wrote the pool")
        self.assertEqual(self.fixer_calls(), 0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "runs", "live", "fixer-g1.json")))

    def test_a_restarted_controller_adopts_a_fixer_that_holds_the_lock_whatever_its_stamp(self):
        self.put(fix_agent_round=1, waiting={"reason": "quota"}, fix_start_sha=self.measured)
        self.hold_lock()
        ctl = self.ctl()
        ctl.finish_jobs(self.snap())
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g["job"]["claim"]), ("fixing", 1, "c1"), g)
        self.assertEqual(self.advance(), [], "a regression or a new fix round started beside the fixer")

    def test_a_dead_fixer_without_the_lock_is_read_as_before(self):
        self.put(fix_agent_round=1, fix_start_sha=self.measured)
        self.ctl().finish_jobs(self.snap())
        g = self.group()
        self.assertEqual((g["state"], g.get("job")), ("pr", None), g)

    def test_start_fixer_waits_while_an_earlier_fixer_holds_the_lock(self):
        self.put(state="pr", job=None, fix_round=1)
        fd = self.hold_lock()
        ctl = self.ctl()
        import ticket_controller
        with mock.patch.object(ticket_controller.osx, "spawn", side_effect=AssertionError("spawned")):
            ctl.start_fixer("g1", self.report, 2)
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g.get("fix_retry"), g["fix_report"]),
                         ("pr", 1, True, self.report), g)
        self.assertIn("still holds", g["history"][-1]["event"])
        self.assertEqual(self.advance(), [], "the fix_retry path started a fixer while the lock was held")
        self.drop_fd(fd)
        self.assertEqual(self.advance(), [("fixer", "g1", self.report, 2)])

    def test_the_job_and_the_fixer_get_one_claim(self):
        self.put(state="pr", job=None, fix_round=0)
        seen = []

        def spawn(argv, cwd=None, env=None, log_path=None, stdin_text=None):
            seen.append(env)
            return mock.Mock(pid=4242)
        import ticket_controller
        with mock.patch.object(ticket_controller.osx, "spawn", side_effect=spawn):
            self.ctl().start_fixer("g1", self.report, 1)
        claim = self.group()["job"].get("claim")
        self.assertTrue(claim)
        self.assertEqual(seen[0].get("DEVLOOP_FIXER_CLAIM"), claim)

    def test_a_fixer_whose_round_is_over_marks_nothing(self):
        import auto_fixer
        self.put()
        guard = auto_fixer.Guard(self.pool, "g1", 1, claim="another")
        with self.assertRaises(auto_fixer.Superseded):
            auto_fixer.mark_agent_round(self.pool, "g1", 1, self.measured, guard)
        self.assertNotIn("fix_agent_round", self.group())
        for change in ({"state": "pr"}, {"fix_round": 2}, {"job": None}):
            self.put(**change)
            why = auto_fixer.Guard(self.pool, "g1", 1, claim="c1").why_not_current(self.group())
            self.assertTrue(why, change)
        self.put()
        self.assertIsNone(auto_fixer.Guard(self.pool, "g1", 1, claim="c1").why_not_current(self.group()))
        self.assertIsNone(auto_fixer.Guard(self.pool, "g1", 1).why_not_current({"state": "stuck"}),
                          "a fixer started by hand (no claim) is never superseded")

    def test_a_fixer_waiting_for_quota_steps_aside_when_its_round_ends_and_the_account_frees(self):
        """The #70 measurement: the round ended while its fixer waited; then the account became
        usable. The fixer must not start its agent."""
        self.put(fix_agent_round=0)
        self.cool_the_fixer()
        proc = self.start_fixer_process()
        self.wait_for(lambda: self.group().get("waiting"), proc)

        def ended(tx):
            g = tx.data.groups["g1"]
            g["state"], g["job"] = "pr", None
            tx.put_group(g)
        self.pool.update(ended, "test: the round ended")
        self.free_the_fixer()
        rc, out = self.finish(proc)
        self.assertEqual(rc, 5, out)
        self.assertEqual(self.fixer_calls(), 0, "the fixer agent ran: %s" % out)

    def test_the_fixer_waits_for_the_controllers_job_write(self):
        import auto_fixer
        self.put(job=None)
        guard = auto_fixer.Guard(self.pool, "g1", 1, claim="c1")
        with self.assertRaises(auto_fixer.Superseded):
            guard.await_claim(timeout=0.3, interval=0.1)
        self.put()
        guard.await_claim(timeout=0.3, interval=0.1)


class UncountedRound(FixerCase):
    """#68: a round whose fixer ended while it waited for quota or a login, its agent having
    changed nothing, is not counted and starts again under the same number."""

    def test_a_fixer_gone_during_its_quota_wait_does_not_count_the_round(self):
        self.put(fix_round=2, fix_agent_round=2, fix_start_sha=self.measured,
                 waiting={"reason": "quota", "until": "2026-12-08T10:34:00Z"})
        self.ctl(forever=False).after_fixer("g1", None)
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g.get("fix_retry"), g.get("job")), ("pr", 1, True, None), g)
        self.assertNotIn("waiting", g)
        self.assertNotIn("paused", g)
        self.assertEqual([p for p in self.snap().inbox.values() if p.get("ref") == "g1"], [])
        self.assertEqual(self.advance(), [("fixer", "g1", self.report, 2)])

    def test_a_round_whose_branch_moved_during_the_wait_counts(self):
        self.put(fix_round=2, fix_agent_round=2, fix_start_sha=self.measured,
                 waiting={"reason": "quota"})
        self.commit_on_branch("impl_2.txt", "x\n", "moved")
        self.ctl(forever=False).after_fixer("g1", None)
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g.get("fix_retry")), ("pr", 2, None), g)
        self.assertNotIn("waiting", g)

    def test_a_fixer_that_stepped_aside_starts_the_same_round_again(self):
        self.put(fix_round=2, fix_agent_round=1)
        self.ctl(forever=False).after_fixer("g1", 5)
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g.get("fix_retry")), ("pr", 1, True), g)
        self.assertNotIn("paused", g)
        self.assertEqual(self.advance(), [("fixer", "g1", self.report, 2)])

    def test_sigterm_during_the_quota_wait_leaves_the_mark_and_the_round_is_not_counted(self):
        self.put(fix_agent_round=0)
        self.cool_the_fixer()
        proc = self.start_fixer_process()
        self.wait_for(lambda: self.group().get("waiting"), proc)
        proc.send_signal(signal.SIGTERM)
        rc, out = self.finish(proc)
        self.assertEqual(rc, 4, out)
        g = self.group()
        self.assertEqual((g.get("waiting") or {}).get("reason"), "quota", g)
        # F-06 (plan A.3): the round is marked only once a command really started; a chain parked
        # from the start never started one, so the mark stays at the earlier round
        self.assertEqual(g.get("fix_agent_round"), 0, g)
        self.ctl(forever=False).after_fixer("g1", rc)
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g.get("fix_retry")), ("pr", 0, True), g)
        self.assertEqual(self.fixer_calls(), 0)


class RulingGoesToTheFixer(FixerCase):
    """#117: the answer to a fixer's decision starts the next fix round from the same red report while the
    branch is still at the sha that report measured; anything else is verified first."""

    def stuck(self, **fields):
        self.put(**dict({"state": "stuck", "job": None, "fix_round": 1, "fix_agent_round": 1, "fixer_decision": 1,
                         "fix_end_sha": self.measured}, **fields))

    def ready(self, *extra):
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", *extra)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res.stdout

    def verified_first(self, *extra):
        out = self.ready(*extra)
        self.assertIn("goes back to the regression", out)
        g = self.group()
        self.assertNotIn("fix_retry", g)
        self.assertNotIn("fix_report", g)
        self.assertEqual(self.advance(), [("regression", "g1")])

    def test_a_note_starts_the_fixer_without_a_regression(self):
        self.stuck()
        self.assertIn("goes back to the fixer with your ruling", self.ready("--note", "apply the patch"))
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g["notes"][-1]["text"]), ("pr", 0, "apply the patch"), g)
        self.assertEqual(g["history"][-1].get("to"), "fixer", g["history"][-1])
        for key in ("fixer_decision", "fix_end_sha", "fix_agent_round"):
            self.assertNotIn(key, g)
        self.assertEqual(self.advance(), [("fixer", "g1", self.report, 1)])

    def test_a_test_grant_is_a_ruling_too(self):
        self.commit_on_branch("test_old.py", "def test_a():\n    pass\n", "a test")
        self.report = self.write_report("red2.json", self.head())
        self.stuck(fix_end_sha=self.head())
        self.assertIn("goes back to the fixer", self.ready("--allow-test", "test_old.py"))
        self.assertEqual(self.advance(), [("fixer", "g1", self.report, 1)])

    def test_a_test_granted_before_is_a_ruling_when_it_is_granted_again(self):
        self.commit_on_branch("test_old.py", "def test_a():\n    pass\n", "a test")
        self.report = self.write_report("red2.json", self.head())
        self.stuck(fix_end_sha=self.head(), allow_tests=[{"path": "test_old.py", "case": None}])
        self.assertIn("goes back to the fixer", self.ready("--allow-test", "test_old.py"))
        self.assertEqual(len(self.group()["allow_tests"]), 1)

    def test_a_page_answered_before_grants_nothing_to_a_later_round(self):
        self.commit_on_branch("test_old.py", "def test_a():\n    pass\n", "a test")
        self.pool.update(lambda tx: tx.write("inbox/p1.json", {
            "kind": "decision", "ref": "g1", "text": "t", "at": "2026-12-01T00:00:00Z", "acked": False,
            "allow_tests": ["test_old.py"]}), "test: a page")
        self.stuck()
        self.ready("--note", "do it another way")
        self.stuck()
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--page", "p1")
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("answered before", res.stderr)
        g = self.group()
        self.assertEqual((g["state"], g.get("allow_tests")), ("stuck", None))

    def test_without_a_ruling_the_group_is_verified(self):
        self.stuck()
        self.verified_first()

    def test_a_blank_note_is_no_ruling(self):
        self.stuck()
        self.verified_first("--note", "  ")

    def test_a_branch_that_moved_is_verified(self):
        self.stuck()
        self.commit_on_branch("impl_1.txt", "fixed\n", "fix by the main session")
        self.verified_first("--note", "fixed by hand")

    def test_a_group_stuck_for_another_reason_is_verified(self):
        self.stuck(fixer_decision=None)
        self.verified_first("--note", "try again")

    def test_a_report_that_is_gone_or_not_red_is_verified(self):
        self.stuck(fix_report=os.path.join(self.tmp, "gone.json"))
        self.verified_first("--note", "n")
        for report in ({"status": "unmeasured", "sha": self.measured}, [{"status": "red"}]):
            with self.subTest(report=report):
                with open(self.report, "w") as fh:
                    json.dump(report, fh)
                self.stuck(fix_report=self.report)
                self.verified_first("--note", "n")


class BranchMovedPastTheRound(FixerCase):
    """#69: the main session fixed the branch itself."""

    def fix_it(self):
        return self.commit_on_branch("impl_1.txt", "fixed\n", "fix by the main session")

    def ready(self, *extra):
        return self.run_py("tickets.py", "ready", "--by", "user", "g1", *extra)

    # ------------------------------------------------------------ tickets ready gN

    def test_ready_ends_a_fix_round_whose_agent_waits_and_the_group_is_verified_again(self):
        self.put(fix_round=2, fix_agent_round=2, fix_start_sha=self.measured,
                 waiting={"reason": "quota"})
        head = self.fix_it()
        res = self.ready("--note", "fixed by hand")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g.get("job")), ("pr", 1, None), g)
        for key in ("fix_report", "waiting", "fix_retry"):
            self.assertNotIn(key, g)
        self.assertEqual(g["notes"][-1]["text"], "fixed by hand")
        last = g["history"][-1]
        self.assertIn(self.measured[:12], last["event"])
        self.assertIn(head[:12], last["event"])
        self.assertEqual(self.advance(), [("regression", "g1")])

    def test_ready_ends_a_fix_round_whose_agent_has_not_started(self):
        self.put(fix_round=1, fix_agent_round=0)
        self.fix_it()
        res = self.ready()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual((self.group()["state"], self.group()["fix_round"]), ("pr", 0))

    def test_ready_takes_a_group_waiting_to_start_its_fix_round(self):
        self.put(state="pr", job=None, fix_round=1, fix_retry=True,
                 paused={"reason": "fixer", "at": "t", "text": ""})
        self.fix_it()
        res = self.ready()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"]), ("pr", 1))
        self.assertNotIn("fix_retry", g)
        self.assertNotIn("paused", g)
        self.assertEqual(self.advance(), [("regression", "g1")])

    def refused(self, *needles):
        before = self.group()
        res = self.ready()
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        for needle in needles:
            self.assertIn(needle, res.stderr)
        self.assertEqual(self.group(), before)

    def test_ready_refuses_while_the_branch_is_at_the_measured_sha(self):
        self.put(fix_agent_round=0)
        self.refused("still at %s" % self.measured[:12], "commit the fix on int/g1 first")

    def test_ready_refuses_while_the_fixer_agent_runs(self):
        self.put(fix_agent_round=1, fix_start_sha=self.measured)
        self.fix_it()
        self.refused("the fixer agent of fix round 1 runs")

    def test_ready_refuses_a_branch_that_does_not_contain_the_measured_sha(self):
        self.put(fix_agent_round=0)
        main = git(self.proj, "rev-parse", "main")
        git(self.proj, "update-ref", "refs/heads/int/g1", main)
        self.commit_on_branch("other.txt", "x\n", "another line")
        self.refused("does not contain %s" % self.measured[:12])

    def test_ready_refuses_a_round_without_a_measured_sha(self):
        self.report = self.write_report("main-moved.json", None)
        self.put(fix_agent_round=0)
        self.fix_it()
        self.refused("names no measured sha")

    # ------------------------------------------------------------ the fixer itself

    def test_a_fixer_whose_report_measured_another_sha_starts_no_agent_and_exits_6(self):
        self.put(job=None)
        self.fix_it()
        res = self.run_py("auto_fixer.py", "--group", "g1", "--report", self.report, "--round", "1")
        self.assertEqual(res.returncode, 6, res.stdout + res.stderr)
        self.assertEqual(self.fixer_calls(), 0)
        self.assertNotIn("fix_agent_round", self.group())

    def test_after_fixer_6_verifies_again_without_counting_the_round(self):
        self.put(fix_round=2, fix_agent_round=2, fix_retry=True)
        self.ctl(forever=False).after_fixer("g1", 6)
        g = self.group()
        self.assertEqual((g["state"], g["fix_round"], g.get("job")), ("pr", 1, None), g)
        self.assertNotIn("fix_retry", g)
        self.assertEqual(self.advance(), [("regression", "g1")])

    def test_a_branch_moved_during_the_quota_wait_hands_back_instead_of_starting_the_agent(self):
        self.put(fix_agent_round=0)
        self.cool_the_fixer()
        proc = self.start_fixer_process()
        self.wait_for(lambda: self.group().get("waiting"), proc)
        self.fix_it()
        self.free_the_fixer()
        rc, out = self.finish(proc)
        self.assertEqual(rc, 6, out)
        self.assertEqual(self.fixer_calls(), 0, out)
        self.assertNotIn("waiting", self.group())

    def test_a_round_that_committed_before_its_wait_is_not_handed_back(self):
        import auto_fixer
        from core.gitx import Git
        guard = auto_fixer.Guard(self.pool, "g1", 1, repo=Git(self.proj), branch="int/g1")
        guard.start = self.measured
        guard.wait_head = self.commit_on_branch("impl_1.txt", "agent\n", "the agent's own commit")
        self.fix_it()
        guard.before_spawn()                  # no BranchMoved: the round's own commit came first
        guard.waiting()
        guard.start = guard.wait_head
        self.fix_it()
        with self.assertRaises(auto_fixer.BranchMoved):
            guard.before_spawn()
        guard.before_spawn()                  # consumed: a fall-through start is not checked again


class QuotaSleepMovesOn(LoopCase):
    """#69: a quota sleep (some command of the chain not parked) ends early when a command that was
    parked as it began is free again, and the chain starts again from its first command."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj

    def test_a_cleared_record_ends_the_sleep(self):
        from core import agents
        from core.config import Config
        count = os.path.join(self.tmp, "count")
        first = ["sh", "-c", 'cat >/dev/null; n=$(cat %s 2>/dev/null || echo 0); echo $((n+1)) > %s; '
                 'if [ "$n" -lt 1 ]; then echo "Error: usage limit reached"; exit 1; fi; '
                 'echo \'{"kind": "done"}\' > "$DEVLOOP_RESULT"' % (count, count), "sh", "--model", "m"]
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(agents_cfg, worker=[first, ["/no/such/agent-cli", "--model", "x"]]),
                    quota_retry_seconds=120, poll_seconds=0.2)
        cfg = Config(self.proj)
        calls = []
        timers = []

        def hook(phase, **kw):
            calls.append(phase)
            if phase == "wait":       # `actl tickets login-ok` or a probe, a second into the sleep
                timers.append(threading.Timer(1.0, cooldown.drop, (lambda key, rec: True,)))
                timers[-1].start()
                self.addCleanup(timers[-1].cancel)
        began = time.time()
        hand = agents.start(cfg, "worker", "go", self.proj, os.path.join(self.tmp, "run"), 30,
                            on_quota=hook).finish()
        self.assertEqual(calls, ["wait", "over"])
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertLess(time.time() - began, 30, "the sleep waited for the reset")
