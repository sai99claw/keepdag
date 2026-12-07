"""#228: osx.kill_tree returns only after every process of the stopped group has ended (zombies
count as ended), not as soon as its leader is gone."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from loop_harness import AGENT, ROLES, LoopCase

from core import osx  # noqa: E402

MEMBER = "import os, signal, sys, time\nd = sys.argv[1]\ndef term(*_):\n    time.sleep(2.0)\n    open(os.path.join(d, 'ended'), 'w').write('ended')\n    sys.exit(0)\nsignal.signal(signal.SIGTERM, term)\nopen(os.path.join(d, 'ready'), 'w').write('ready')\ntime.sleep(60)\n"
LEADER = "import subprocess, sys, time\nsys.stdin.read()\nsubprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\ntime.sleep(60)\n"


class T228Acceptance(LoopCase):

    def _dir(self):
        d = tempfile.mkdtemp(dir=self.tmp)
        return d, [sys.executable, "-c", LEADER, MEMBER, d]

    def _wait_ready(self, d):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if os.path.exists(os.path.join(d, "ready")):
                return
            time.sleep(0.02)
        self.fail("the MEMBER fixture never wrote %s/ready" % d)

    def _wait_ended_cleanup(self, d):
        # Leave nothing running: the member ends on its own about 2 s after TERM.
        def wait():
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not os.path.exists(os.path.join(d, "ended")):
                time.sleep(0.05)
        self.addCleanup(wait)

    def _start_agent(self, command, timeout):
        from core import agents
        from core.config import Config
        self.config(agents=dict({r: AGENT for r in ROLES}, worker=command))
        saved = {k: os.environ.get(k) for k in ("DEVLOOP_SLOT", "KEEPDAG_ROOT")}

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        cfg = Config(self.proj)
        p = agents.start(cfg, "worker", "prompt", self.proj, os.path.join(self.tmp, "run"), timeout)
        self.addCleanup(p.stop)
        return p

    def test_1_kill_tree_waits_for_a_member_that_ends_late(self):
        d, argv = self._dir()
        self._wait_ended_cleanup(d)
        proc = subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(osx.kill_tree, proc.pid, 1.0)
        self._wait_ready(d)
        t0 = time.monotonic()
        osx.kill_tree(proc.pid)
        took = time.monotonic() - t0
        self.assertTrue(os.path.exists(os.path.join(d, "ended")),
                        "kill_tree returned after %.2f s while the group's member was still running" % took)
        self.assertLess(took, 5.0)

    def test_2_pending_stop_waits_for_the_group(self):
        d, argv = self._dir()
        self._wait_ended_cleanup(d)
        p = self._start_agent(argv, 60)
        self._wait_ready(d)
        row = p.stop()
        self.assertTrue(os.path.exists(os.path.join(d, "ended")),
                        "Pending.stop() returned while the group's member was still running")
        self.assertEqual(row["outcome"], "interrupted")

    def test_3_pending_finish_on_timeout_waits_for_the_group(self):
        d, argv = self._dir()
        self._wait_ended_cleanup(d)
        p = self._start_agent(argv, 3)
        self._wait_ready(d)
        hand = p.finish()
        self.assertTrue(hand.timed_out, "finish() did not time out")
        self.assertTrue(os.path.exists(os.path.join(d, "ended")),
                        "Pending.finish() returned on timeout while the group's member was still running")

    def test_4_stopped_worker_with_a_late_git_child_does_not_stick_round_2(self):
        self.plan(worker={"1": ["revise_slow_git", "ok"]}, creator={"1": ["revised"]})
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t["history"])
        stuck = [h for h in t["history"] if h.get("event") == "stuck"]
        self.assertEqual(stuck, [], t["history"])


ZOMBIE_LEADER = ("import subprocess, sys, time\nc = subprocess.Popen(['true'])\n"
                 "open(sys.argv[1], 'w').write(str(c.pid))\ntime.sleep(60)\n")


def wait_for(path, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if os.path.exists(path):
            return True
        time.sleep(0.02)
    return False


class GroupMembersUnits(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def start(self, argv):
        proc = subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(osx.kill_tree, proc.pid, 1.0)
        return proc

    def test_a_zombie_member_is_not_listed(self):
        pidfile = os.path.join(self.d, "child.pid")
        proc = self.start([sys.executable, "-c", ZOMBIE_LEADER, pidfile])
        self.assertTrue(wait_for(pidfile), "the leader never wrote its child's pid")
        time.sleep(0.5)
        self.assertEqual(osx.group_members(proc.pid), [proc.pid])

    def test_ps_parser_leaves_out_zombies_and_other_groups(self):
        text = "  101   100 S\n  102   100 Z+\n  103   200 R\n"
        self.assertEqual(osx._ps_members(text, 100), [101])

    def test_unlistable_group_waits_for_the_leader_only(self):
        proc = self.start([sys.executable, "-c", LEADER, MEMBER, self.d])
        self.assertTrue(wait_for(os.path.join(self.d, "ready")), "the member never got ready")
        real_isdir = os.path.isdir

        def isdir(path):
            return False if path == "/proc" else real_isdir(path)

        with mock.patch.object(osx.os.path, "isdir", side_effect=isdir), \
                mock.patch.object(osx.subprocess, "run", side_effect=OSError("no ps")):
            self.assertIsNone(osx.group_members(proc.pid))
            osx.kill_tree(proc.pid)
        self.assertFalse(os.path.exists(os.path.join(self.d, "ended")))


class StaleRefLockUnits(LoopCase):
    """#47 (T20 test_3, T11 test_v2): a `git commit` stopped by SIGTERM can leave its branch's ref
    lock (measured: refs/heads/t/1.lock in 1 of 300 stops, git 2.39). The round-start commit of the
    next round then failed with "cannot lock ref 'HEAD' ... File exists"; abort_in_progress, which
    runs once the ticket's agents have ended, clears the worktree's HEAD and branch locks too."""

    def tree(self):
        wt = os.path.join(self.tmp, "t1")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "t/1", wt, "main"], cwd=self.proj, check=True,
                       capture_output=True)
        with open(os.path.join(wt, "README.md"), "a") as fh:
            fh.write("changed\n")
        return wt

    def git_path(self, wt, name):
        return subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-path", name], cwd=wt,
                              check=True, capture_output=True, text=True).stdout.strip()

    def test_stale_head_and_branch_locks_are_cleared_before_the_commit(self):
        import ticket_issuer
        from core.gitx import Git
        wt = self.tree()
        locks = [self.git_path(wt, n) for n in ("refs/heads/t/1.lock", "HEAD.lock", "index.lock")]
        for lock in locks:
            open(lock, "w").close()
        g = Git(wt)
        ticket_issuer.abort_in_progress(g)
        self.assertEqual([lock for lock in locks if os.path.exists(lock)], [])
        g.run("commit", "-q", "-a", "-m", "round start")
        self.assertEqual(g.out("log", "-1", "--format=%s"), "round start")

    def test_a_detached_worktree_has_no_branch_lock_to_clear(self):
        import ticket_issuer
        from core.gitx import Git
        wt = self.tree()
        subprocess.run(["git", "checkout", "-q", "--detach"], cwd=wt, check=True)
        other = self.git_path(wt, "refs/heads/main.lock")
        open(other, "w").close()
        self.addCleanup(lambda: os.path.exists(other) and os.remove(other))
        ticket_issuer.abort_in_progress(Git(wt))
        self.assertTrue(os.path.exists(other), "a lock of a branch the worktree is not on was removed")


class StaleRefLockLoop(LoopCase):
    """#47, forced: the stopped worker leaves t/1's ref lock behind; round 2 starts and lands."""

    def test_a_stopped_worker_that_left_its_branch_lock_does_not_stick_round_2(self):
        self.plan(worker={"1": ["revise_stale_ref_lock", "ok"]}, creator={"1": ["revised"]})
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), (t.get("stuck"), t["history"]))
