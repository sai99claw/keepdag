"""Issue #93 (ticket #236): auto_fixer's merge step makes and gates the merge of main on a detached
HEAD in the fix worktree and publishes it on int/gN only by compare-and-swap; it never resets the
branch, so a commit added to int/gN meanwhile is never erased."""

import os
import subprocess
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import GitIsolatedCase, LoopCase, git  # noqa: E402
from core import mergegate  # noqa: E402
from core.config import Config  # noqa: E402
from core.gitx import Git  # noqa: E402

BRANCH = "int/g2"
REF = "refs/heads/" + BRANCH


def green():
    return mergegate.Gate(mergegate.GREEN, ids=["case_3"])


def red():
    return mergegate.Gate(mergegate.RED, ids=["case_3"], failing={"3": [{"id": "case_3", "status": "fail"}]})


def no_verdict():
    return mergegate.Gate(mergegate.ENV, detail="no slot")


class DetachedMergeUnits(LoopCase):

    def setUp(self):
        super().setUp()
        import auto_fixer
        self.fx = auto_fixer
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)
        self.config(aggressive_parallel=False)
        self.tree = os.path.join(self.tmp, "wt", "fix-g2")
        self.calls, self.xs = [], []

    # ------------------------------------------------------------ fixture

    def build(self, conflict=False):
        """int/g2 holds merged #3 (and #2 ready); main moved since. Sets self.pre and self.main."""
        self.write(self.proj, "app.txt", "base\n")
        self.commit(self.proj, "app")
        git(self.proj, "checkout", "-q", "-b", BRANCH)
        self.write(self.proj, "app.txt" if conflict else "group.txt", "group\n")
        self.commit(self.proj, "#3")
        git(self.proj, "checkout", "-q", "main")
        self.write(self.proj, "app.txt" if conflict else "main.txt", "main\n")
        self.commit(self.proj, "main moves")
        self.pre, self.main = self.sha(REF), self.sha("main")
        self.add(3, group="g2", state="merged", target=BRANCH, cases={"run": ["case_3"]})
        self.add(2, group="g2")
        g = {"id": "g2", "branch": BRANCH, "state": "open", "members": ["3", "2"], "fix_round": 0,
             "job": None, "created": "2026-11-21T00:00:00Z", "history": []}
        self.pool.update(lambda tx: tx.put_group(g), "test: group g2")

    def write(self, cwd, name, text):
        with open(os.path.join(cwd, name), "w") as fh:
            fh.write(text)

    def commit(self, cwd, msg):
        git(cwd, "add", "-A")
        git(cwd, "commit", "-q", "-m", msg)
        return git(cwd, "rev-parse", "HEAD")

    def sha(self, ref):
        return git(self.proj, "rev-parse", ref)

    def parents(self, sha):
        return git(self.proj, "rev-list", "--parents", "-n", "1", sha).split()[1:]

    def ancestor(self, a, b):
        return subprocess.run(["git", "merge-base", "--is-ancestor", a, b], cwd=self.proj).returncode == 0

    def reflog(self):
        return git(self.proj, "reflog", "show", "--format=%H%x09%gs", REF).splitlines()

    def add_x(self, n=0):
        """Commit X on top of int/g2 in a throwaway worktree, moved there by compare-and-swap."""
        old = self.sha(REF)
        tree = os.path.join(self.tmp, "x-%d" % n)
        git(self.proj, "worktree", "add", "-q", "--detach", tree, old)
        self.write(tree, "x.txt", "x%d\n" % n)
        x = self.commit(tree, "X%d" % n)
        git(self.proj, "worktree", "remove", "--force", tree)
        git(self.proj, "update-ref", REF, x, old)
        self.xs.append(x)
        return x

    def gate(self, verdicts, move=(), hook=None):
        """A fake _run_gate returning verdicts in turn; on the calls listed in `move` X is added."""
        def fake(cfg, g, gid, pre, plan, run_dir):
            if hook is not None:
                hook()
            n = len(self.calls)
            head = g.sha("HEAD")
            self.calls.append({"pre": pre, "head": head, "parents": self.parents(head),
                               "branch": self.sha(REF),
                               "symbolic": subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=g.cwd,
                                                          capture_output=True).returncode})
            if n in move:
                self.calls[-1]["x"] = self.add_x(n)
            return verdicts[min(n, len(verdicts) - 1)]()
        return mock.patch.object(self.fx, "_run_gate", fake)

    def merger(self, kinds, act=None):
        """A fake agents.start: each run hands in kinds[i]; act(i, cwd) runs first."""
        runs = []

        def start(cfg, role, prompt, cwd, run_dir, timeout, **kw):
            i = len(runs)
            runs.append(cwd)

            def finish():
                if act is not None:
                    act(i, cwd)
                return types.SimpleNamespace(kind=kinds[min(i, len(kinds) - 1)], result={"text": "t"}, cost=None,
                                             too_large=None, role="merger", problem=lambda: "")
            return types.SimpleNamespace(too_large=None, proc=None, slot_why=None, finish=finish,
                                         stop=lambda: None)
        return mock.patch.object(self.fx.agents, "start", start), runs

    def no_reset_to(self):
        return mock.patch.object(self.fx, "reset_to", side_effect=AssertionError("reset_to called"))

    def start_merge(self):
        cfg = Config(self.proj)
        return self.fx.merge_before_start(cfg, self.pool, "g2", self.main)

    def assert_on_branch(self):
        """Item 10: the fix worktree is on int/g2 at its head, clean, no merge in progress."""
        self.assertEqual(git(self.tree, "symbolic-ref", "-q", "HEAD"), REF)
        self.assertEqual(git(self.tree, "rev-parse", "HEAD"), self.sha(REF))
        self.assertEqual(git(self.tree, "status", "--porcelain", "--untracked-files=no"), "")
        self.assertNotEqual(subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=self.tree,
                                           capture_output=True).returncode, 0)

    def events(self):
        return [h.get("event") for h in self.snap().groups["g2"].get("history") or []]

    # ------------------------------------------------------------ items

    def test_1_branch_untouched_and_tickets_held_while_the_gate_runs(self):
        import ticket_controller
        self.build()
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g2"], job={"kind": "merge"})), "test: job")
        held = []
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c._start_job = lambda *a, **kw: None
        c.start_issuer = lambda *a: held.append(a)
        with self.gate([green], hook=lambda: held.append(c.merge_first(self.pool.snapshot(), "g2"))):
            self.assertEqual(self.start_merge(), 0)
        call = self.calls[0]
        self.assertEqual(call["pre"], self.pre)
        self.assertEqual(call["branch"], self.pre, "int/g2 does not hold the merge while it is gated")
        self.assertNotEqual(call["symbolic"], 0, "the gate runs on a detached HEAD")
        self.assertEqual(call["parents"], [self.pre, self.main])
        self.assertEqual(held, [True], "merge_first holds the group's tickets")

    def test_2_gate_red_while_the_branch_moved_keeps_x(self):
        self.build()
        patch, _runs = self.merger(["semantic"])
        with self.gate([red], move=(0,)), patch, self.no_reset_to():
            self.assertEqual(self.start_merge(), 3)
        x = self.calls[0]["x"]
        self.assertEqual(self.sha(REF), x)
        self.assertFalse(self.ancestor(self.main, REF))
        kept = self.sha("refs/devloop/refused/g2-start-merge0")
        self.assertEqual(self.parents(kept), [self.pre, self.main])
        self.assert_on_branch()

    def conflicted_commit(self, moves=()):
        def act(i, cwd):
            if i in moves:
                self.add_x(i)
            git(cwd, "add", "-A")
            git(cwd, "commit", "-q", "--no-edit")
        return act

    def test_3_refused_merger_while_the_branch_moved_keeps_x(self):
        self.build(conflict=True)
        patch, runs = self.merger(["done"], self.conflicted_commit(moves=(0,)))
        with patch, self.no_reset_to():
            self.assertEqual(self.start_merge(), 3)
        self.assertEqual(len(runs), 2)
        self.assertEqual(len(self.xs), 1)
        self.assertTrue(self.ancestor(self.xs[0], REF))
        self.assertEqual(self.sha(REF), self.xs[0])
        for n in (1, 2):
            self.assertTrue(self.sha("refs/devloop/refused/g2-start-merge%d" % n))
        self.assert_on_branch()

    def test_4_gate_green_publishes_one_merge(self):
        self.build()
        before = self.reflog()
        with self.gate([green]):
            self.assertEqual(self.start_merge(), 0)
        merge = self.sha(REF)
        self.assertEqual(self.parents(merge), [self.pre, self.main])
        after = self.reflog()
        self.assertEqual(len(after), len(before) + 1, after)
        self.assertEqual(after[0].split("\t")[0], merge)
        self.assertIn("main %s merged into int/g2 by git (clean); the tickets' tests passed" % self.main[:12],
                      " ".join(self.events()))
        self.assert_on_branch()

    def test_4_merge_main_returns_gated(self):
        self.build()
        cfg = Config(self.proj)
        self.fx.round_start(cfg, self.pool, "g2", Git(cfg.root), self.tree, BRANCH)
        snap = self.snap()
        with self.gate([green]):
            out = self.fx.merge_main(cfg, self.pool, "g2", snap.groups["g2"], Git(self.tree), BRANCH, self.main,
                                     None, [], [], label="start", counted=False)
        self.assertEqual(out, (None, "gated"))

    def test_5_gate_green_but_the_branch_moved_merges_again(self):
        self.build()
        with self.gate([green], move=(0,)):
            self.assertEqual(self.start_merge(), 0)
        m1, x = self.calls[0]["head"], self.calls[0]["x"]
        self.assertFalse(self.ancestor(m1, REF), "the merge checked before the move is not published")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1]["pre"], x)
        m2 = self.calls[1]["head"]
        self.assertEqual(self.calls[1]["parents"], [x, self.main])
        self.assertEqual(self.sha(REF), m2)
        self.assertTrue(any("moved from %s to %s while the merge of main %s was checked; merge %s is not published"
                            % (self.pre[:12], x[:12], self.main[:12], m1[:12]) in e for e in self.events()))
        self.assert_on_branch()

    def test_6_counted_restart_moves_fix_start_sha(self):
        self.build()
        cfg = Config(self.proj)
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g2"], fix_start_sha=self.pre)), "test")
        self.fx.round_start(cfg, self.pool, "g2", Git(cfg.root), self.tree, BRANCH)
        snap = self.snap()
        with self.gate([green], move=(0,)):
            out = self.fx.merge_main(cfg, self.pool, "g2", snap.groups["g2"], Git(self.tree), BRANCH, self.main,
                                     1, [], [], counted=True)
        self.assertEqual(out, (None, "gated"))
        self.assertEqual(self.snap().groups["g2"]["fix_start_sha"], self.calls[0]["x"])
        self.assert_on_branch()

    def test_7_restarts_are_bounded(self):
        self.build()
        self.assertEqual(self.fx.MERGE_RESTARTS, 3)
        with self.gate([green], move=range(10)):
            with self.assertRaises(self.fx.BranchMoved):
                self.start_merge()
        self.assertEqual(len(self.calls), self.fx.MERGE_RESTARTS + 1)
        self.assertEqual(self.sha(REF), self.calls[-1]["x"])
        self.assertFalse(self.ancestor(self.main, REF))

    def test_7_restarted_passes_use_their_own_labels(self):
        self.build()
        patch, _runs = self.merger(["semantic"])
        with self.gate([green, red], move=(0,)), patch:
            self.assertEqual(self.start_merge(), 3)
        self.assertTrue(self.sha("refs/devloop/refused/g2-start-again1-merge0"))

    def test_8a_red_gate_then_semantic_leaves_no_reflog_entry(self):
        self.build()
        before = self.reflog()
        patch, _runs = self.merger(["semantic"])
        with self.gate([red]), patch, self.no_reset_to():
            self.assertEqual(self.start_merge(), 3)
        self.assertEqual(self.reflog(), before)
        self.assertEqual(self.sha(REF), self.pre)
        self.assert_on_branch()

    def test_8b_refused_merger_leaves_no_reflog_entry(self):
        self.build(conflict=True)
        before = self.reflog()
        patch, runs = self.merger(["done"], self.conflicted_commit())
        with patch, self.no_reset_to():
            self.assertEqual(self.start_merge(), 3)
        self.assertEqual(len(runs), 2)
        self.assertEqual(self.reflog(), before)
        self.assertEqual(self.sha(REF), self.pre)
        self.assert_on_branch()

    def test_8c_gate_without_verdict_leaves_no_reflog_entry(self):
        self.build()
        before = self.reflog()
        with self.gate([no_verdict]), self.no_reset_to():
            self.assertEqual(self.start_merge(), 3)
        self.assertEqual(self.reflog(), before)
        self.assertEqual(self.sha(REF), self.pre)
        self.assert_on_branch()

    def test_11_a_merger_that_checks_out_a_branch_fails_the_attempt(self):
        self.build(conflict=True)

        def act(i, cwd):
            self.write(cwd, "app.txt", "group\nmain\n")
            git(cwd, "add", "-A")
            git(cwd, "commit", "-q", "--no-edit")
            git(cwd, "checkout", "-q", "-B", "other")
        patch, runs = self.merger(["done"], act)
        with patch:
            self.assertEqual(self.start_merge(), 3)
        self.assertEqual(len(runs), 2)
        self.assertEqual(self.sha(REF), self.pre)
        for n in (1, 2):
            self.assertTrue(self.sha("refs/devloop/refused/g2-start-merge%d" % n))
        history = self.snap().groups["g2"]["history"]
        failed = [h for h in history if "failed its checks" in (h.get("event") or "")]
        self.assertEqual(len(failed), 2)
        self.assertEqual(failed[0]["problems"],
                         ["the merger checked out other; the merge is made on a detached HEAD"])
        self.assert_on_branch()

    def test_10_page_return_is_back_on_the_branch(self):
        self.build(conflict=True)
        patch, _runs = self.merger(["semantic"])
        with patch:
            self.assertEqual(self.start_merge(), 3)
        self.assert_on_branch()


class MergeResetUnits(GitIsolatedCase):
    """Item 9: _merge_reset(g, pre) detaches at pre, aborts a merge, moves no branch, raises nothing."""

    def setUp(self):
        super().setUp()
        import tempfile
        import shutil
        import auto_fixer
        self.fx = auto_fixer
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        git(self.tmp, "init", "-q", "-b", "main")
        self.write("a.txt", "a\n")
        self.commit()
        git(self.tmp, "checkout", "-q", "-b", "int/g1")
        self.write("a.txt", "start\n")
        self.start = self.commit()
        git(self.tmp, "checkout", "-q", "-B", "int/g1", "main")
        self.write("a.txt", "moved\n")
        self.moved = self.commit()

    def write(self, path, text):
        with open(os.path.join(self.tmp, path), "w") as fh:
            fh.write(text)

    def commit(self):
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "c")
        return git(self.tmp, "rev-parse", "HEAD")

    def test_detaches_at_pre_and_moves_no_branch(self):
        subprocess.run(["git", "merge", "-q", self.start], cwd=self.tmp, capture_output=True)
        self.write("b.txt", "")
        git(self.tmp, "add", "b.txt")
        self.fx._merge_reset(Git(self.tmp), self.start)
        self.assertNotEqual(subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=self.tmp).returncode, 0)
        self.assertEqual(git(self.tmp, "rev-parse", "HEAD"), self.start)
        self.assertEqual(git(self.tmp, "rev-parse", "int/g1"), self.moved)
        self.assertEqual(git(self.tmp, "status", "--porcelain", "--untracked-files=no"), "")
        self.assertNotEqual(subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=self.tmp,
                                           capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
