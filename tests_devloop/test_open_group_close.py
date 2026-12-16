"""#193: an open group whose ready members can never start goes on instead of staying open."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402


class T193Acceptance(LoopCase):
    """#193: a ready dependency counts in can_still_start only while it can itself still start."""
    loop_extra = {"aggressive_parallel": True}   # D-145: the g27 shape is an open group that follows main (#75 merges first otherwise)

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    # ------------------------------------------------------------ helpers

    def commit_on(self, branch, files):
        if branch == "main":                 # main is checked out in the project; keep its config edits
            for rel, text in files.items():
                with open(os.path.join(self.proj, rel), "w") as fh:
                    fh.write(text)
            git(self.proj, "add", "--", *files)
            git(self.proj, "commit", "-q", "-m", "m")
            return git(self.proj, "rev-parse", "HEAD")
        tree = os.path.join(self.tmp, "side")
        git(self.proj, "worktree", "add", "-q", "--detach", tree, branch)
        for rel, text in files.items():
            with open(os.path.join(tree, rel), "w") as fh:
                fh.write(text)
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "c")
        sha = git(tree, "rev-parse", "HEAD")
        git(self.proj, "worktree", "remove", "--force", tree)
        git(self.proj, "update-ref", "refs/heads/" + branch, sha)
        return sha

    def group(self, gid, members, state="open", branch=False, created="2026-11-21T00:00:00Z", **fields):
        g = {"id": gid, "branch": "int/" + gid, "state": state, "members": list(members),
             "fix_round": 0, "job": None, "created": created, "history": []}
        g.update(fields)
        if branch:
            git(self.proj, "branch", "int/" + gid, "main")
        self.pool.update(lambda tx: tx.put_group(g), "test: group %s" % gid)

    def ctl(self):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = True
        c.started, c.issued = [], []
        c._start_job = lambda gid, kind, argv, out, **kw: c.started.append((gid, kind))
        c.start_issuer = lambda ident, gid: c.issued.append((ident, gid))
        return c

    def shape(self):
        """The g27 shape: #3 waits on landed #1 while main conflicts with int/g2; #4 waits on #3."""
        self.add(1, state="landed", group="g1")
        self.add(2, state="merged", group="g2", target="int/g2", merged_sha=git(self.proj, "rev-parse", "main"))
        self.add(3, deps=[1], group="g2")
        self.add(4, deps=[2, 3], group="g2")
        self.group("g1", ["1"], state="landed", created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "3", "4"], branch=True)
        self.commit_on("int/g2", {"shared.txt": "group\n"})
        return self.commit_on("main", {"shared.txt": "main\n"})

    def events(self, gid):
        return [h.get("event") for h in self.snap().groups[gid].get("history") or []]

    def can(self, ident, gid):
        c = self.ctl()
        snap = self.snap()
        self.assertTrue(hasattr(c, "can_still_start"), "Controller.can_still_start is missing")
        return c.can_still_start(snap, ident, snap.groups[gid])

    # ------------------------------------------------------------ cases

    def test_a_g27_shape_goes_on(self):
        """Acceptance 3: the first tick closes g2 to pr, the second starts the fixer."""
        self.shape()
        c = self.ctl()
        b1 = c.tick()
        g2 = self.snap().groups["g2"]
        self.assertEqual(g2["state"], "pr", g2)
        self.assertEqual(g2["members"], ["2"], g2)
        for ident in ("3", "4"):
            t = self.snap().tickets[ident]
            self.assertEqual(t.get("state"), "ready", t)
            self.assertIsNone(t.get("group"), t)
            self.assertIsNone(t.get("target"), t)
        self.assertEqual(self.events("g2")[-3:],
                         ["member #3 left: it cannot start in g2",
                          "member #4 left: it cannot start in g2",
                          "all tickets merged or stuck: PR ready"])
        self.assertIs(b1, True)
        c.tick()
        self.assertEqual(c.started, [("g2", "fixer")])
        self.assertEqual(c.issued, [])

    def test_b_g27_shape_can_still_start(self):
        """Acceptance 4: before any tick neither #4 nor #3 can still start in g2."""
        self.shape()
        self.assertFalse(self.can("4", "g2"))
        self.assertFalse(self.can("3", "g2"))

    def test_c_dependency_cycle(self):
        """Acceptance 2: a ready cycle in one open group is False for both, no RecursionError."""
        self.add(5, deps=[6], group="g3")
        self.add(6, deps=[5], group="g3")
        self.group("g3", ["5", "6"])
        try:
            r5, r6 = self.can("5", "g3"), self.can("6", "g3")
        except RecursionError as exc:   # pragma: no cover - the failure being guarded
            self.fail("can_still_start recursed without end: %r" % exc)
        self.assertFalse(r5)
        self.assertFalse(r6)

    def test_d_earlier_open_group_dep_that_cannot_start(self):
        """Acceptance 5: ready #7 (missing dep) in earlier open g4 blocks #8 in g5."""
        self.add(7, deps=[99], group="g4")
        self.add(8, deps=[7], group="g5")
        self.group("g4", ["7"], created="2026-11-22T00:00:00Z")
        self.group("g5", ["8"], created="2026-11-23T00:00:00Z")
        self.assertFalse(self.can("8", "g5"))

    def test_e_ready_dep_in_group_not_open(self):
        """Acceptance 6: ready #9 in g6 (state pr) does not count for #11 in open g7."""
        self.add(9, group="g6")
        self.add(10, state="merged", group="g6")
        self.add(11, deps=[9], group="g7")
        self.group("g6", ["9", "10"], state="pr", branch=True, created="2026-11-24T00:00:00Z")
        self.group("g7", ["11"], created="2026-11-25T00:00:00Z")
        self.assertFalse(self.can("11", "g7"))


if __name__ == "__main__":
    unittest.main()
