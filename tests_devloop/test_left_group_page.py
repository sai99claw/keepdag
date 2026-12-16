"""#195: a ready ticket that close_open takes out of its group gets one decision page (ref its id)."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402


class T195Acceptance(LoopCase):
    """#195: close_open writes one decision page per ready member it takes out of its group."""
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

    # ------------------------------------------------------------ helpers (this ticket only)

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
        self.add(1, state="landed", group="g1")
        self.add(2, state="merged", group="g2", target="int/g2", merged_sha=git(self.proj, "rev-parse", "main"))
        self.add(3, deps=[1], group="g2")
        self.add(4, deps=[2, 3], group="g2")
        self.group("g1", ["1"], state="landed", created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "3", "4"], branch=True)
        self.commit_on("int/g2", {"shared.txt": "group\n"})
        return self.commit_on("main", {"shared.txt": "main\n"})

    def step(self, fn):
        before = set(self.snap().inbox)
        fn()
        return {n: r for n, r in self.snap().inbox.items() if n not in before}

    @staticmethod
    def second(n):
        return ("It has no group now and the controller gives it none (D-097 3): place it with "
                "actl dag move %s --to gK|new --reason <why>, or cancel it with actl tickets cancel %s --why <why>"
                % (n, n))

    def missing_dep(self):
        self.add(1, state="merged", group="g1", merged_sha=git(self.proj, "rev-parse", "main"))
        self.add(2, deps=[9], group="g1", target="int/g1")
        self.group("g1", ["1", "2"], branch=True)   # D-146 R3: #1 is merged in g1
        c = self.ctl()
        return c, self.step(lambda: c.advance_groups(self.snap()))

    # ------------------------------------------------------------ cases

    def test_missing_dependency_page(self):
        """acceptance 2 and 3: one decision page for #2, with the exact texts, the one ack option."""
        _, new = self.missing_dep()
        self.assertEqual(self.snap().groups["g1"]["state"], "pr")
        self.assertEqual(len(new), 1, new)
        row = list(new.values())[0]
        self.assertEqual(row.get("kind"), "decision")
        self.assertEqual(str(row.get("ref")), "2")
        self.assertIs(row.get("acked"), False)
        self.assertEqual(row.get("text", "").split("\n"),
                         ["#2 left g1: it cannot start in g1; waits for: #9 missing", self.second(2)])
        self.assertEqual([o["action"] for o in row.get("options") or []], ["ack"])
        self.assertEqual(row["options"][0]["consequence"],
                         "nothing runs for #2 until the main session moves it to a group "
                         "(actl dag move 2 --to gK|new) or cancels it")
        self.assertEqual(row.get("question"), "#2 cannot start in g1 and left it: place it in a group or cancel it?")
        self.assertEqual(row.get("recommendation"),
                         "move it to a group that can hold what it waits for; new makes one from main at the end of the chain")

    def test_g27_shape_pages(self):
        """acceptance 4: the g27 shape writes two decision pages, #3 waiting on main, #4 on #2 and #3."""
        main = self.shape()
        self.assertEqual(git(self.proj, "rev-parse", "main"), main)
        c = self.ctl()
        new = self.step(lambda: c.advance_groups(self.snap()))
        self.assertEqual(len(new), 2, new)
        rows = sorted(new.values(), key=lambda r: str(r.get("ref")))
        self.assertEqual([r.get("kind") for r in rows], ["decision", "decision"])
        self.assertEqual([str(r.get("ref")) for r in rows], ["3", "4"])
        main12 = main[:12]
        self.assertEqual(rows[0]["text"].split("\n"),
                         ["#3 left g2: it cannot start in g2; waits for: int/g2 to contain main %s (main conflicts with it)"
                          % main12, self.second(3)])
        self.assertEqual(rows[1]["text"].split("\n"),
                         ["#4 left g2: it cannot start in g2; waits for: #2 merged in g2 (pr), #3 ready", self.second(4)])

    def test_cancel_closes_the_page(self):
        """acceptance 5: tickets cancel 2 acks the page with acked_by 'tickets cancel'."""
        _, new = self.missing_dep()
        self.assertEqual(len(new), 1, new)
        name = list(new)[0]
        res = self.run_py("tickets.py", "cancel", "--by", "user", "2", "--why", "x")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        row = self.snap().inbox[name]
        self.assertIs(row.get("acked"), True)
        self.assertEqual(row.get("acked_by"), "tickets cancel")

    def test_a_retried_update_writes_no_second_page(self):
        """acceptance 1: a change function run twice by the pool writes one page per departing member."""
        self.add(1, state="merged", group="g1")
        self.add(2, deps=[9], group="g1", target="int/g1")
        self.group("g1", ["1", "2"])
        c = self.ctl()
        real = self.pool.update
        calls = {"n": 0}

        def twice(change, msg, *a, **kw):
            if msg == "group g1: goes on" and calls["n"] == 0:
                calls["n"] += 1
                snap = self.snap()

                class Tx:                       # a throwaway first run on a fresh read
                    data = snap

                    def put_ticket(self, t):
                        pass

                    def put_group(self, g):
                        pass

                    def write(self, *x):
                        pass
                try:
                    change(Tx())
                except Exception:
                    pass
            return real(change, msg, *a, **kw)

        with mock.patch.object(self.pool, "update", twice):
            new = self.step(lambda: c.close_open("g1"))
        self.assertEqual(calls["n"], 1)
        self.assertEqual(sorted(str(r.get("ref")) for r in new.values()), ["2"], new)


if __name__ == "__main__":
    unittest.main()
