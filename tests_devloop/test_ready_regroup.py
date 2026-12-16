"""Issue #55: a ticket put back to ready after its group closed without it gets a group of its own.

The only member of g1 goes stuck (env), leaves g1 (D-097) and g1 closes; the main session then
retries it (`--decision retry`, `tickets ready N`). Before the fix it stayed ready with group None,
and the controller never started it while nothing said why."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402


class ReadyRegroup(LoopCase):

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    def ctl(self):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = True
        c.issued = []
        c._start_job = lambda gid, kind, argv, out, **kw: None
        c.start_issuer = lambda ident, gid: c.issued.append((ident, gid))
        return c

    def stuck_alone(self):
        """#1 is g1's only member and stuck (env); the controller closes g1 without it."""
        self.add(1, state="stuck", group="g1", stuck={"reason": "env", "text": "no machine slot"})

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "state": "open", "members": ["1"],
                          "fix_round": 0, "job": None, "created": "2026-11-21T00:00:00Z", "history": []})
        self.pool.update(change, "test: g1")
        self.ctl().advance_groups(self.snap())
        s = self.snap()
        self.assertEqual(s.groups["g1"]["state"], "cancelled", s.groups["g1"])
        self.assertIsNone(s.ticket("1").get("group"))

    def assert_dispatched(self):
        s = self.snap()
        t = s.ticket("1")
        self.assertEqual(t.get("state"), "ready", t)
        gid = t.get("group")
        self.assertTrue(gid and gid != "g1", t)
        self.assertEqual(s.groups[gid]["state"], "open", s.groups[gid])
        self.assertEqual(s.groups[gid]["members"], ["1"])
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("1", gid)])

    def test_user_retry_gets_a_group_and_starts(self):
        self.stuck_alone()
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "retry")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("has no open group", res.stdout)
        self.assert_dispatched()

    def test_tickets_ready_gets_a_group_and_starts(self):
        self.stuck_alone()
        res = self.run_py("tickets.py", "ready", "--by", "user", "1", "--why", "slot free again")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assert_dispatched()

    def test_list_says_a_groupless_ready_ticket_waits_for_a_dag_move(self):
        """The safety net: a ready ticket with no open group is not listed silently."""
        self.add(1, group=None)
        res = self.run_py("tickets.py", "list")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        line = [ln for ln in res.stdout.splitlines() if ln.startswith("#1 ")][0]
        self.assertIn("no group", line)
        self.assertIn("actl dag move 1 --to gK|new", line)

    def test_refused_new_group_leaves_it_groupless_and_says_so(self):
        """When the new group would make the group order a cycle, the ticket waits for a dag move."""
        from core import dagedit
        # g2 (open) holds #2, which depends on #1; #1 depends on #3 in g2 as well: a new group for
        # #1 at the end would have to come both before and after g2.
        self.add(3, group="g2")
        self.add(1, deps=[3], state="stuck", group=None, stuck={"reason": "env", "text": "x"})
        self.add(2, deps=[1], group="g2")

        def change(tx):
            tx.put_group({"id": "g2", "branch": "int/g2", "state": "open", "members": ["2", "3"],
                          "fix_round": 0, "job": None, "created": "2026-11-21T00:00:00Z", "history": []})
        self.pool.update(change, "test: g2")
        out = {}

        def go(tx):
            t = tx.ticket("1")
            t["state"] = "ready"
            out["bad"] = dagedit.back_to_ready(tx, t, "retry")
            tx.put_ticket(t)
        self.pool.update(go, "test: back to ready")
        self.assertIn("cycle", out["bad"] or "")
        s = self.snap()
        self.assertIsNone(s.ticket("1").get("group"))
        self.assertTrue(dagedit.no_group(s, "1"))
        self.assertIn("actl dag move 1", s.ticket("1")["history"][-1]["event"])


if __name__ == "__main__":
    unittest.main()
