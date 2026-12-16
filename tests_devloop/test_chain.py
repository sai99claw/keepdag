"""#117: groups form one chain - a group's regression waits until every earlier group has landed."""

import ast
import importlib
import importlib.util
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HOME, LOOP, LoopCase, git  # noqa: E402,F401
from core.pool import Snapshot  # noqa: E402


def events(snap, gid):
    return [(h.get("at"), h.get("event")) for h in snap.groups[gid].get("history") or []]


def started(snap, gid):
    return [at for at, ev in events(snap, gid) if ev == "regression started"]


def landed_at(snap, gid):
    rows = [at for at, ev in events(snap, gid) if ev == "landed"]
    return rows[-1] if rows else None


class ChainHelpers(unittest.TestCase):
    """Acceptance 1: core.chain order / holds / waits_for / behind on the ticket's fixture."""

    def chain(self):
        self.assertIsNotNone(importlib.util.find_spec("core.chain"), "devloop/core/chain.py is missing")
        mod = importlib.import_module("core.chain")
        for name in ("order", "holds", "waits_for", "behind"):
            self.assertTrue(callable(getattr(mod, name, None)), "core.chain.%s is missing" % name)
        return mod

    def fixture(self):
        tickets = {}
        for ident, state in (("1", "landed"), ("2", "stuck"), ("3", "merged"), ("4", "cancelled"),
                             ("5", "merged"), ("6", "stuck"), ("10", "ready")):
            gid = "g5" if ident == "6" else "g" + ident
            tickets[ident] = {"id": ident, "state": state, "group": gid}
        groups = {}
        for gid, state, members in (("g1", "landed", ["1"]), ("g2", "stuck", ["2"]), ("g3", "pr", ["3"]),
                                    ("g4", "cancelled", ["4"]), ("g5", "stuck", ["5", "6"]),
                                    ("g10", "open", ["10"])):
            groups[gid] = {"id": gid, "state": state, "members": members}
        return Snapshot({"dag": {"tickets": {}}, "tickets": tickets, "groups": groups, "inbox": {},
                         "lessons": {}, "memory_state": {}})

    def test_order(self):
        chain = self.chain()
        self.assertEqual(chain.order(self.fixture()), ["g2", "g3", "g5", "g10"])

    def test_holds(self):
        chain, snap = self.chain(), self.fixture()
        expected = {"g1": False, "g2": False, "g3": True, "g5": True, "g10": True}
        self.assertEqual({gid: bool(chain.holds(snap, gid)) for gid in expected}, expected)

    def test_waits_for(self):
        chain, snap = self.chain(), self.fixture()
        expected = {"g1": None, "g2": None, "g3": None, "g5": "g3", "g10": "g5"}
        self.assertEqual({gid: chain.waits_for(snap, gid) for gid in expected}, expected)

    def test_behind(self):
        chain, snap = self.chain(), self.fixture()
        expected = {"g2": [], "g3": ["g5", "g10"], "g5": ["g10"], "g10": []}
        self.assertEqual({gid: list(chain.behind(snap, gid)) for gid in expected}, expected)

    def test_a_member_merged_in_another_group_does_not_count(self):
        """'a merged member' needs the ticket's group to be gid: g5's #5 moved to g7 leaves g5
        with no merged member, so g5 holds no one and g10 waits for g3."""
        chain, snap = self.chain(), self.fixture()
        snap.tickets["5"]["group"] = "g7"
        self.assertFalse(chain.holds(snap, "g5"))
        self.assertEqual(chain.waits_for(snap, "g10"), "g3")
        self.assertEqual(list(chain.behind(snap, "g5")), [])


def stamp(k):
    return "2026-11-20T00:00:0%dZ" % k


def dag_snap(groups, tickets):
    """groups: [(gid, k, state, [member ids])]; tickets: {id: [ids it depends on]}, each ready in
    the group that lists it."""
    where = {m: gid for gid, _, _, members in groups for m in members}
    return Snapshot({
        "dag": {"tickets": {i: {"depends_on": list(deps)} for i, deps in tickets.items()}},
        "tickets": {i: {"id": i, "state": "ready", "group": where[i]} for i in tickets},
        "groups": {gid: {"id": gid, "state": state, "members": list(members), "created": stamp(k)}
                   for gid, k, state, members in groups},
        "inbox": {}, "lessons": {}, "memory_state": {}})


class T122Acceptance(LoopCase):
    """#122 (GitHub issue #13), verifier's cases: acceptance 3 (pure Snapshot fixtures F1-F5),
    5 (a group id that is not g<N>) and 6 (end to end: a dependency pulls its group ahead).
    Every expected value is copied from the ticket text."""

    GSTAMP = "2026-11-23T00:00:00Z"

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k)

    def chain(self, *names):
        self.assertIsNotNone(importlib.util.find_spec("core.chain"), "devloop/core/chain.py is missing")
        mod = importlib.import_module("core.chain")
        for name in ("order", "waits_for", "behind") + names:
            self.assertTrue(callable(getattr(mod, name, None)), "core.chain.%s is missing" % name)
        return mod

    def group(self, gid, members, state="open"):
        def change(tx):
            tx.put_group({"id": gid, "branch": "int/" + gid, "state": state, "members": list(members),
                          "fix_round": 0, "job": None, "created": self.GSTAMP,
                          "history": [{"at": self.GSTAMP, "event": "opened by the opener for "
                                       + ", ".join("#" + m for m in members)}]})
        self.pool.update(change, "test: group %s" % gid)

    def out(self, res):
        return res.stdout[-2000:] + res.stderr[-2000:]

    # ------------------------------------------------------------ acceptance 3

    def test_f1_a_dependency_pulls_its_group_ahead(self):
        chain = self.chain()
        snap = dag_snap([("g1", 1, "open", ["1"]), ("g2", 2, "open", ["2"]), ("g3", 3, "open", ["3"])],
                        {"1": ["2"], "2": [], "3": []})
        self.assertEqual(chain.order(snap), ["g2", "g1", "g3"])
        self.assertEqual(chain.waits_for(snap, "g1"), "g2")

    def test_f2_the_issue_case_g75_before_g63(self):
        chain = self.chain()
        snap = dag_snap([("g63", 1, "open", ["1"]), ("g64", 2, "open", ["2"]), ("g75", 3, "open", ["3"])],
                        {"1": ["3"], "2": [], "3": []})
        self.assertEqual(chain.order(snap), ["g75", "g63", "g64"])
        self.assertEqual(list(chain.behind(snap, "g75")), ["g63", "g64"])

    def test_f3_creation_before_number(self):
        """D-144: groups no edge orders (a pool written before the tail edges) fall back to the
        creation key, the creation time before the number."""
        chain = self.chain()
        snap = dag_snap([("g10", 1, "open", []), ("g9", 2, "open", [])], {})
        self.assertEqual(chain.order(snap), ["g10", "g9"])

    def test_f4_a_cycle_is_reported_and_order_does_not_raise(self):
        chain = self.chain("cycle")
        snap = dag_snap([("g1", 1, "open", ["1", "4"]), ("g2", 2, "open", ["2", "3"])],
                        {"1": [], "2": [], "3": ["1"], "4": ["2"]})
        self.assertEqual(chain.cycle(snap), ["g1", "g2", "g1"])
        got = chain.order(snap)
        self.assertEqual(sorted(got), ["g1", "g2"], got)

    def test_f4_no_cycle_is_none(self):
        chain = self.chain("cycle")
        snap = dag_snap([("g1", 1, "open", ["1"]), ("g2", 2, "open", ["2"]), ("g3", 3, "open", ["3"])],
                        {"1": ["2"], "2": [], "3": []})
        self.assertIsNone(chain.cycle(snap))

    def test_f5_sequence_puts_landed_and_cancelled_first_by_creation(self):
        chain = self.chain("sequence")
        snap = dag_snap([("g1", 3, "landed", []), ("g2", 1, "cancelled", []), ("g3", 2, "open", [])], {})
        self.assertEqual(chain.sequence(snap), ["g2", "g1", "g3"])

    # ------------------------------------------------------------ acceptance 5

    def g62a(self):
        self.add(1, needs_verifier=False, group="g62a")
        self.group("g62a", ["1"])

    def test_list_prints_a_group_that_is_not_g_n(self):
        self.g62a()
        res = self.run_py("tickets.py", "list")
        self.assertEqual(res.returncode, 0, self.out(res))
        self.assertTrue(any(ln.startswith("g62a") for ln in res.stdout.splitlines()), res.stdout)

    def test_board_tickets_tab_shows_a_group_that_is_not_g_n(self):
        self.g62a()
        page = os.path.join(self.tmp, "board.html")
        res = self.run_py("board.py", "html", "--out", page, "--query", "tab=tickets")
        self.assertEqual(res.returncode, 0, self.out(res))
        with open(page) as fh:
            self.assertIn("g62a", fh.read())

    def test_controller_lands_a_group_that_is_not_g_n(self):
        self.g62a()
        res = self.controller()
        self.assertEqual(res.returncode, 0, self.out(res))
        snap = self.snap()
        self.assertEqual(self.state(1), "landed")
        self.assertEqual(snap.groups["g62a"].get("state"), "landed", events(snap, "g62a"))

    def test_cancel_a_group_that_is_not_g_n(self):
        self.g62a()
        res = self.run_py("tickets.py", "cancel", "--by", "user", "g62a", "--why", "w")
        self.assertEqual(res.returncode, 0, self.out(res))
        self.assertEqual(self.snap().groups["g62a"].get("state"), "cancelled")

    def test_ready_and_rerun_route_a_non_number_to_the_group_path(self):
        self.g62a()
        res = self.run_py("tickets.py", "rerun", "--by", "user", "g62a", "--why", "w")
        self.assertNotIn("not for ticket g62a", self.out(res))
        res = self.run_py("tickets.py", "ready", "--by", "user", "g62a", "--why", "w")
        self.assertNotIn("no ticket g62a", self.out(res))
        res = self.run_py("tickets.py", "rerun", "--by", "user", "1", "--why", "w")
        self.assertIn("rerun is for a group g<N>, not for ticket 1", self.out(res))

    # ------------------------------------------------------------ acceptance 6

    def test_a_ticket_depending_on_a_later_group_lands_in_its_own_group(self):
        self.add(1, deps=[2], needs_verifier=False, group="g1")
        self.add(2, needs_verifier=False, group="g2")
        self.group("g1", ["1"])
        self.group("g2", ["2"])
        res = self.controller()
        self.assertEqual(res.returncode, 0, self.out(res))
        snap = self.snap()
        self.assertEqual((self.state(1), self.state(2)), ("landed", "landed"))
        self.assertEqual(snap.ticket("1").get("group"), "g1")
        self.assertEqual(snap.groups["g1"].get("state"), "landed", events(snap, "g1"))
        self.assertEqual(set(snap.groups), {"g1", "g2"})
        g2_landed = landed_at(snap, "g2")
        self.assertIsNotNone(g2_landed, events(snap, "g2"))
        self.assertTrue(started(snap, "g1"), events(snap, "g1"))
        self.assertGreaterEqual(started(snap, "g1")[0], g2_landed, events(snap, "g1"))


class T117Acceptance(LoopCase):
    """Acceptance 3, 4, 5 (end to end through the controller)."""
    loop_extra = {"aggressive_parallel": True}   # D-145: written for groups that run at once

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k)

    def run_ok(self, timeout=240):
        res = self.controller(timeout=timeout)
        self.assertEqual(res.returncode, 0, res.stdout[-2000:] + res.stderr[-2000:])
        return res

    def test_two_groups_reaching_pr_together_run_one_regression_each(self):
        """Acceptance 3."""
        self.add(1)
        self.add(2)
        self.run_ok()
        snap = self.snap()
        self.assertEqual((self.state(1), self.state(2)), ("landed", "landed"))
        self.assertEqual(len(started(snap, "g1")), 1, events(snap, "g1"))
        self.assertEqual(len(started(snap, "g2")), 1, events(snap, "g2"))
        g1_landed = landed_at(snap, "g1")
        self.assertIsNotNone(g1_landed, events(snap, "g1"))
        self.assertGreaterEqual(started(snap, "g2")[0], g1_landed, events(snap, "g2"))
        sha = snap.groups["g1"].get("landed_sha") or ""
        self.assertTrue(sha, snap.groups["g1"])
        # #74: g2 has a merged ticket with a test id, so the clean merge of g1's landing is made by
        # the merge step after #2's own tests passed on it (devloop.merge_tests_clean), not by the tick
        moved = "main %s merged into int/g2 by git (clean); the tickets' tests passed" % sha[:12]
        evs = [ev for _, ev in events(snap, "g2")]
        at = [i for i, ev in enumerate(evs) if ev.startswith(moved)]
        self.assertTrue(at, evs)
        self.assertLess(at[0], evs.index("regression started"), evs)
        self.assertIn("fix round 1 not counted", " ".join(evs))

    def test_a_later_group_done_first_waits_for_the_earlier_one(self):
        """Acceptance 4, D-144: by the edge adoption writes (g2 after g1), not by creation time."""
        self.add(1)
        self.add(2)
        self.plan(worker={"1": ["slow"]})
        self.run_ok()
        snap = self.snap()
        self.assertEqual(snap.raw["dag"].get("group_after"), {"g2": ["g1"]})
        self.assertEqual((self.state(1), self.state(2)), ("landed", "landed"))
        self.assertEqual(len(started(snap, "g2")), 1, events(snap, "g2"))
        g1_landed = landed_at(snap, "g1")
        self.assertIsNotNone(g1_landed, events(snap, "g1"))
        self.assertGreaterEqual(started(snap, "g2")[0], g1_landed, events(snap, "g2"))

    def test_a_stuck_group_with_a_merged_member_holds_later_groups_and_the_run_ends(self):
        """Acceptance 5."""
        self.add(1)
        self.add(2)
        self.plan(worker={"1": ["red"]}, fixer={"g1": ["blocked"]})
        self.run_ok(timeout=60)
        snap = self.snap()
        self.assertEqual(snap.groups["g1"].get("state"), "stuck", events(snap, "g1"))
        self.assertEqual(snap.groups["g2"].get("state"), "pr", events(snap, "g2"))
        self.assertEqual(started(snap, "g2"), [], events(snap, "g2"))
        self.assertEqual(self.state(2), "merged")
        idle = [r for r in snap.inbox.values() if r.get("kind") == "idle"]
        self.assertEqual(len(idle), 1, self.inbox_kinds())


if __name__ == "__main__":
    unittest.main()


class GroupAfterUnits(unittest.TestCase):
    """#139 (D-099): dag.json's group_after edges in core.chain.waits (the implementer's)."""

    def snap(self, states, group_after, tickets=None, deps=None):
        groups = {gid: {"id": gid, "state": st, "members": [],
                        "created": "2026-11-20T00:00:%02dZ" % (i + 1)}
                  for i, (gid, st) in enumerate(states)}
        dag = {"tickets": deps or {}, "group_after": group_after}
        return Snapshot({"dag": dag, "tickets": tickets or {}, "groups": groups, "inbox": {},
                         "lessons": {}, "memory_state": {}})

    def test_edge_between_live_groups_is_waited_for(self):
        from core import chain
        snap = self.snap([("g1", "open"), ("g2", "pr"), ("g3", "open")], {"g1": ["g3", "g2"]})
        self.assertEqual(chain.waits(snap), {"g1": {"g2", "g3"}, "g2": set(), "g3": set()})

    def test_done_unknown_and_self_edges_order_nothing(self):
        """D-144: an edge passes through a landed or cancelled group (g1 after landed g2, g2 after
        g4: g1 waits for g4), not through an unknown one (g9) or a self edge."""
        from core import chain
        snap = self.snap([("g1", "open"), ("g2", "landed"), ("g3", "cancelled"), ("g4", "open")],
                         {"g1": ["g1", "g2", "g3", "g9"], "g9": ["g4"], "g2": ["g4"]})
        self.assertEqual(chain.waits(snap), {"g1": {"g4"}, "g4": set()})
        self.assertEqual(chain.after_edges(snap),
                         {"g1": ["g1", "g2", "g3", "g9"], "g9": ["g4"], "g2": ["g4"]})
        snap = self.snap([("g1", "open"), ("g2", "landed"), ("g3", "cancelled"), ("g4", "open")],
                         {"g1": ["g1", "g2", "g3", "g9"], "g9": ["g4"]})
        self.assertEqual(chain.waits(snap), {"g1": set(), "g4": set()})

    def test_ticket_part_unchanged_and_merged_with_edges(self):
        from core import chain
        tickets = {"1": {"id": "1", "state": "ready", "group": "g1"},
                   "2": {"id": "2", "state": "ready", "group": "g2"}}
        snap = self.snap([("g1", "open"), ("g2", "open"), ("g3", "open")], {"g2": ["g3"]},
                         tickets, {"2": {"depends_on": ["1"]}})
        self.assertEqual(chain.waits(snap), {"g1": set(), "g2": {"g1", "g3"}, "g3": set()})

    def test_hand_edits_never_raise(self):
        from core import chain
        for bad in (["g1"], "g1", {"g2": "g1"}, {"g2": [1, None, ["g1"], {"g1": 1}]}, {"g2": {"g1": 1}},
                    None, {1: ["g1"], ("g2",): ["g1"]}):
            snap = self.snap([("g1", "open"), ("g2", "open")], bad)
            self.assertEqual(chain.order(snap), ["g1", "g2"], bad)
            self.assertIsNone(chain.cycle(snap), bad)
            self.assertEqual(chain.waits(snap), {"g1": set(), "g2": set()}, bad)

    def test_after_edges_keeps_only_well_formed(self):
        from core import chain
        snap = self.snap([("g1", "open")], {"g2": [1, "g1", None], "g3": "g1", 4: ["g1"]})
        self.assertEqual(chain.after_edges(snap), {"g2": ["g1"]})
        no_dag = Snapshot({"tickets": {}, "groups": {}, "inbox": {}, "lessons": {}, "memory_state": {}})
        self.assertEqual(chain.after_edges(no_dag), {})


class T139Acceptance(LoopCase):
    """#139 (D-099), verifier's cases: dag.json's `group_after` edges order the group chain.
    Acceptance 2, 3, 4, 6(a), 6(b), 7(a), 7(b), 8 and 9; every expected value is copied from the
    ticket text."""
    loop_extra = {"aggressive_parallel": True}   # D-145: written for groups that run at once

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k)

    @staticmethod
    def snap_of(groups, tickets=None, after=None):
        """groups: [(gid, k, state)]; tickets: {id: (gid, state, [deps])}; after: group_after."""
        tickets = tickets or {}
        dag = {"tickets": {i: {"depends_on": list(d)} for i, (_, _, d) in tickets.items()}}
        if after is not None:
            dag["group_after"] = after
        return Snapshot({
            "dag": dag,
            "tickets": {i: {"id": i, "state": st, "group": g} for i, (g, st, _) in tickets.items()},
            "groups": {gid: {"id": gid, "state": st, "created": stamp(k),
                             "members": [i for i, (g, _, _) in tickets.items() if g == gid]}
                       for gid, k, st in groups},
            "inbox": {}, "lessons": {}, "memory_state": {}})

    def out(self, res):
        return res.stdout[-2000:] + res.stderr[-2000:]

    def edge(self, after):
        self.pool.update(lambda tx: tx.put_dag(dict(tx.data.raw["dag"], group_after=after)), "test: edge")

    # ------------------------------------------------------------ acceptance 2

    def test_item2_pull_ahead_not_kahn(self):
        from core import chain
        snap = self.snap_of([("g1", 1, "open"), ("g2", 2, "open"), ("g3", 3, "open")], after={"g1": ["g3"]})
        self.assertEqual(chain.order(snap), ["g3", "g1", "g2"])
        self.assertEqual(chain.waits_for(snap, "g1"), "g3")
        self.assertEqual(list(chain.behind(snap, "g3")), ["g1", "g2"])

    # ------------------------------------------------------------ acceptance 3

    def test_item3_edges_to_landed_cancelled_unknown_order_nothing(self):
        from core import chain
        after = {"g1": ["g3", "g4", "g5"], "g9": ["g1"]}
        snap = self.snap_of([("g1", 1, "open"), ("g2", 2, "open"), ("g3", 3, "landed"),
                             ("g4", 4, "cancelled"), ("g5", 5, "open")], after=after)
        self.assertEqual(chain.order(snap), ["g5", "g1", "g2"])
        self.assertEqual(chain.sequence(snap), ["g3", "g4", "g5", "g1", "g2"])
        self.assertEqual(snap.raw["dag"]["group_after"], {"g1": ["g3", "g4", "g5"], "g9": ["g1"]})

    # ------------------------------------------------------------ acceptance 4

    def test_item4_cycle_through_a_dependency_and_an_edge(self):
        from core import chain
        snap = self.snap_of([("g1", 1, "open"), ("g2", 2, "open")],
                            {"1": ("g1", "ready", ["2"]), "2": ("g2", "ready", [])}, after={"g2": ["g1"]})
        self.assertEqual(chain.cycle(snap), ["g1", "g2", "g1"])
        got = chain.order(snap)
        self.assertEqual(sorted(got), ["g1", "g2"], got)

    # ------------------------------------------------------------ acceptance 6

    def test_item6a_dag_edit_refuses_a_cycle_through_an_edge(self):
        def groups(tx):
            for gid, m in (("g1", "1"), ("g2", "2")):
                tx.put_group({"id": gid, "branch": "int/" + gid, "state": "open", "members": [m],
                              "fix_round": 0, "job": None, "created": "2026-11-23T00:00:00Z"})
        self.pool.update(groups, "test: groups")
        self.add(1, group="g1", target="int/g1")
        self.add(2, group="g2", target="int/g2")
        self.edge({"g2": ["g1"]})
        head = git(self.pool_path, "rev-parse", "HEAD")
        res = self.run_py("dag_edit.py", "dep", "1", "--add", "2", "--reason", "r", timeout=120)
        self.assertEqual(res.returncode, 2, self.out(res))
        lines = [ln for ln in res.stderr.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertIn("the group order would be a cycle: g1 -> g2 -> g1", lines[0])
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), head, "pool written")

    def test_item6b_opener_refuses_a_cycle_through_an_edge(self):
        import ticket_creator
        snap = self.snap_of([("g1", 1, "open"), ("g2", 2, "open")],
                            {"1": ("g1", "ready", []), "2": ("g2", "ready", [])}, after={"g2": ["g1"]})
        result = {"tickets": [{"key": "new-1"}], "dag": {"new-1": {"depends_on": ["2"], "group": "g1"}}}
        self.assertEqual(ticket_creator.group_problems(result, snap),
                         ["new-1: group g1 makes the group order a cycle: g1 -> g2 -> g1"])

    # ------------------------------------------------------------ acceptance 7

    def test_item7a_board_lanes_follow_the_edge(self):
        import board
        snap = self.snap_of([("g1", 1, "open"), ("g2", 2, "open"), ("g3", 3, "open")],
                            {"1": ("g1", "ready", []), "2": ("g2", "ready", []), "3": ("g3", "ready", [])},
                            after={"g1": ["g3"]})
        self.assertEqual([gid for gid, _ in board.dag_lanes(snap, {"1", "2", "3"})], ["g2", "g1", "g3"])  # D-127: newest on top

    def test_item7b_idle_lines_follow_the_edge(self):
        import ticket_controller
        snap = self.snap_of([("g1", 1, "pr"), ("g2", 2, "open"), ("g3", 3, "open")],
                            {"1": ("g1", "merged", []), "2": ("g2", "ready", []), "3": ("g3", "ready", [])},
                            after={"g1": ["g3"]})
        lines = ticket_controller.idle_lines(snap)
        self.assertIn("g1 waits for g3 to land (place 2 in the chain)", lines)
        self.assertIn("g2 waits for g1 to land (place 3 in the chain)", lines)

    # ------------------------------------------------------------ acceptance 8

    def test_item8_controller_lands_the_group_named_by_the_edge_first(self):
        self.add(1, needs_verifier=False, group="g1", target="int/g1")
        self.add(2, needs_verifier=False, group="g2", target="int/g2")
        for gid, k in (("g1", 1), ("g2", 2)):
            at = "2026-11-23T00:00:0%dZ" % k
            num = gid[1:]
            self.pool.update(lambda tx, gid=gid, at=at, num=num: tx.put_group(
                {"id": gid, "branch": "int/" + gid, "state": "open", "members": [num], "fix_round": 0,
                 "job": None, "created": at, "history": [{"at": at, "event": "opened by the opener for #" + num}]}),
                "test: group %s" % gid)
        self.edge({"g1": ["g2"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, self.out(res))
        snap = self.snap()
        self.assertEqual((self.state(1), self.state(2)), ("landed", "landed"))
        self.assertEqual(len(started(snap, "g1")), 1, events(snap, "g1"))
        g2_landed = landed_at(snap, "g2")
        self.assertIsNotNone(g2_landed, events(snap, "g2"))
        self.assertGreaterEqual(started(snap, "g1")[0], g2_landed, events(snap, "g1"))
        sha = snap.groups["g2"].get("landed_sha") or ""
        self.assertTrue(sha, snap.groups["g2"])
        moved = "main moved to %s: merged it into int/g1" % sha[:12]
        evs = [ev for _, ev in events(snap, "g1")]
        self.assertIn(moved, evs, evs)
        self.assertLess(evs.index(moved), evs.index("regression started"), evs)
        self.assertEqual(snap.raw["dag"].get("group_after"), {"g1": ["g2"]})

    # ------------------------------------------------------------ acceptance 9

    def test_item9_docstring_names_group_after(self):
        with open(os.path.join(HOME, "devloop", "core", "chain.py")) as fh:
            doc = ast.get_docstring(ast.parse(fh.read())) or ""
        self.assertIn("group_after", doc)
        self.assertIn("D-099", doc)


class BehindLine(unittest.TestCase):
    """#120: the stuck-group page line from core.chain.behind (the implementer's)."""

    def snap(self, groups):
        tickets = {"1": {"id": "1", "state": "merged", "group": "g1"}}
        return Snapshot({"dag": {"tickets": {}}, "tickets": tickets,
                         "groups": {gid: {"id": gid, "state": st, "members": ["1"] if gid == "g1" else []}
                                    for gid, st in groups},
                         "inbox": {}, "lessons": {}, "memory_state": {}})

    def test_names_every_later_group_in_chain_order(self):
        from core import chain
        snap = self.snap([("g1", "stuck"), ("g12", "open"), ("g3", "pr"), ("g2", "landed")])
        self.assertEqual(chain.behind_line(snap, "g1"), "later groups waiting for g1 to land: 2 (g3, g12)")
        self.assertEqual(chain.with_behind("head", snap, "g1"),
                         "head\nlater groups waiting for g1 to land: 2 (g3, g12)")

    def test_nothing_behind_is_empty(self):
        from core import chain
        snap = self.snap([("g1", "stuck"), ("g0", "landed")])
        self.assertEqual(chain.behind_line(snap, "g1"), "")
        self.assertEqual(chain.with_behind("head", snap, "g1"), "head")


class DagOrderUnits(unittest.TestCase):
    """#122: core.chain order / sequence / cycle edge cases and the call sites (the implementer's)."""

    def snap(self, groups, tickets=(), deps=None):
        """groups: (gid, state, created or None); tickets: (id, group, state)."""
        gs = {}
        for gid, state, created in groups:
            gs[gid] = {"id": gid, "state": state, "members": []}
            if created is not None:
                gs[gid]["created"] = created
        ts = {i: {"id": i, "state": st, "group": g} for i, g, st in tickets}
        dag = {i: {"depends_on": d} for i, d in (deps or {}).items()}
        return Snapshot({"dag": {"tickets": dag}, "tickets": ts, "groups": gs,
                         "inbox": {}, "lessons": {}, "memory_state": {}})

    def test_natural_id_order_when_nothing_else_differs(self):
        from core import chain
        snap = self.snap([(g, "open", None) for g in ("gx", "g10", "g63", "g62a", "g2", "g62")])
        self.assertEqual(chain.order(snap), ["g2", "g10", "g62", "g62a", "g63", "gx"])

    def test_a_missing_created_sorts_first(self):
        from core import chain
        snap = self.snap([("g1", "open", "2026-11-20T00:00:01Z"), ("g2", "open", None)])
        self.assertEqual(chain.order(snap), ["g2", "g1"])

    def test_edges_of_landed_or_cancelled_tickets_and_groups_are_ignored(self):
        from core import chain
        groups = [("g1", "open", "a"), ("g2", "open", "b")]
        for t1, t2, want in (("ready", "ready", ["g2", "g1"]), ("ready", "landed", ["g1", "g2"]),
                             ("cancelled", "ready", ["g1", "g2"]), ("ready", "cancelled", ["g1", "g2"])):
            snap = self.snap(groups, [("1", "g1", t1), ("2", "g2", t2)], {"1": ["2"]})
            self.assertEqual(chain.order(snap), want, (t1, t2))
        snap = self.snap([("g1", "open", "a"), ("g2", "cancelled", "b"), ("g3", "open", "c")],
                         [("1", "g1", "ready"), ("2", "g2", "merged")], {"1": ["2"]})
        self.assertEqual(chain.order(snap), ["g1", "g3"])
        self.assertEqual(chain.sequence(snap), ["g2", "g1", "g3"])

    def test_prerequisites_are_pulled_ahead_recursively(self):
        from core import chain
        snap = self.snap([("g1", "open", "a"), ("g2", "open", "b"), ("g3", "open", "c"), ("g4", "open", "d")],
                         [("1", "g1", "ready"), ("3", "g3", "ready"), ("4", "g4", "merged")],
                         {"1": ["3"], "3": ["4"]})
        self.assertEqual(chain.order(snap), ["g4", "g3", "g1", "g2"])
        self.assertEqual(chain.waits_for(snap, "g2"), "g1")
        self.assertIsNone(chain.cycle(snap))

    def test_cycle_starts_at_the_smallest_key_on_one(self):
        from core import chain
        snap = self.snap([("g1", "open", "a"), ("g2", "open", "b"), ("g3", "open", "c")],
                         [("1", "g1", "ready"), ("2", "g2", "ready"), ("3", "g3", "ready")],
                         {"1": ["2"], "2": ["3"], "3": ["1"]})
        self.assertEqual(chain.cycle(snap), ["g1", "g2", "g3", "g1"])
        self.assertEqual(sorted(chain.order(snap)), ["g1", "g2", "g3"])
        snap = self.snap([("g1", "open", "a"), ("g2", "open", "b"), ("g3", "open", "c")],
                         [("1", "g1", "ready"), ("2", "g2", "ready"), ("3", "g3", "ready"), ("4", "g3", "ready")],
                         {"1": ["2"], "3": ["2"], "2": ["4"]})
        self.assertEqual(chain.cycle(snap), ["g2", "g3", "g2"])

    def test_the_opener_refuses_a_cycle_among_new_groups(self):
        import ticket_creator
        snap = self.snap([])
        result = {"tickets": [{"key": k} for k in ("new-1", "new-2", "new-3")],
                  "dag": {"new-1": {"depends_on": ["new-2"], "group": "new-g1"},
                          "new-2": {"depends_on": ["new-3"], "group": "new-g2"},
                          "new-3": {"depends_on": [], "group": "new-g1"}}}
        self.assertEqual(ticket_creator.group_problems(result, snap),
                         ["new-3: group new-g1 makes the group order a cycle: new-g1 -> new-g2 -> new-g1"])
        self.assertEqual(snap.groups, {}, "the check runs on a copy")

    def test_a_cycle_already_in_the_pool_refuses_nothing_new(self):
        import ticket_creator
        snap = self.snap([("g1", "open", "a"), ("g2", "open", "b")],
                         [("1", "g1", "ready"), ("2", "g2", "ready"), ("3", "g2", "ready")],
                         {"1": ["2"], "3": ["1"]})
        result = {"tickets": [{"key": "new-1"}], "dag": {"new-1": {"depends_on": ["1"], "group": "g1"}}}
        self.assertEqual(ticket_creator.group_problems(result, snap), [])

    def test_tickets_routes_every_non_number_to_the_group_path(self):
        import tickets
        self.assertEqual([tickets._is_ticket_id(i) for i in ("12", "g12", "g62a", "x")],
                         [True, False, False, False])

    def test_no_code_sorts_groups_by_the_digits_of_the_id(self):
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devloop")
        hits = []
        for base, _, files in os.walk(root):
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(base, name)) as fh:
                        for n, line in enumerate(fh, 1):
                            if re.search(r"int\([^)]*\[1:\]\)|_gnum|group_order", line) \
                                    and "next_group_id" not in line and 'k[1:]) for k in self.groups' not in line:
                                hits.append("%s:%d" % (name, n))
                    # A helper that slices off the 'g' and int()s the rest on another line.
                    with open(os.path.join(base, name)) as fh:
                        src = fh.read()
                    for node in ast.walk(ast.parse(src)):
                        if isinstance(node, ast.FunctionDef) and node.name != "next_group_id":
                            seg = ast.get_source_segment(src, node) or ""
                            if "[1:]" in seg and re.search(r"\bint\(", seg):
                                hits.append("%s:%s" % (name, node.name))
        self.assertEqual(hits, [])

    def test_texts_name_the_dag_order(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "devloop", "prompts", "creator.md")) as fh:
            rules = " ".join(fh.read().split("# Rules for the DAG", 1)[1].split())
        self.assertNotIn("Never a group that comes before", rules)
        self.assertIn("cycle", rules)

    def test_dag_lanes_follow_the_sequence(self):
        import board
        snap = self.snap([("g63", "open", "1"), ("g64", "open", "2"), ("g75", "open", "3"), ("g9", "landed", "4")],
                         [("1", "g63", "ready"), ("2", "g64", "ready"), ("3", "g75", "ready"),
                          ("4", "g9", "landed"), ("5", "g7", "ready"), ("6", "", "ready")], {"1": ["3"]})
        lanes = [gid for gid, _ in board.dag_lanes(snap, {"1", "2", "3", "4", "5", "6"})]
        self.assertEqual(lanes, ["", "g7", "g64", "g63", "g75", "g9"])  # D-127: ungrouped and unknown on top, chain reversed
