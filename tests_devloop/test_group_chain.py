"""D-144 / D-146: the groups form one straight chain decided by edges only. A new group gets a
group_after edge to the chain's tail (core/pool.new_group); a group_after edge passes through a
landed or cancelled group; core/chain.linear names neighbours no edge links; `actl dag chain`
prints the chain and rewrites it (--set)."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import chain, dagedit  # noqa: E402
from core.pool import Snapshot, new_group  # noqa: E402

STAMP = "2026-12-06T00:00:00Z"


def data(states, deps=None, after=None, jobs=None, created=None):
    """states: {gid: state}; group gN holds ticket N (ready, merged when the group is not open);
    deps: {ticket: [ids]}; after: group_after; created: {gid: stamp} (default one shared STAMP)."""
    groups, tickets, dag = {}, {}, {"tickets": {}}
    for gid, state in states.items():
        n = gid[1:]
        groups[gid] = {"id": gid, "state": state, "members": [n], "job": (jobs or {}).get(gid),
                       "created": (created or {}).get(gid, STAMP)}
        tstate = {"open": "ready", "landed": "landed", "cancelled": "cancelled"}.get(state, "merged")
        tickets[n] = {"id": n, "state": tstate, "group": gid}
        dag["tickets"][n] = {"depends_on": list((deps or {}).get(n, []))}
    if after is not None:
        dag["group_after"] = after
    return Snapshot({"dag": dag, "tickets": tickets, "groups": groups, "inbox": {}})


class TailEdge(unittest.TestCase):
    """core/pool.new_group puts the new group behind the chain's tail by an edge."""

    def test_a_new_group_goes_after_the_tail_by_an_edge(self):
        tx = dagedit.Dry(data({"g1": "open", "g2": "pr", "g3": "landed"}, after={"g2": ["g1"]}))
        tx.data.tickets["9"] = {"id": "9", "state": "ready"}
        gid = new_group(tx, ["9"], "test")
        self.assertEqual(gid, "g4")
        self.assertEqual(tx.data.raw["dag"]["group_after"], {"g2": ["g1"], "g4": ["g2"]})
        self.assertEqual(chain.order(tx.data), ["g1", "g2", "g4"])
        self.assertEqual(chain.linear(tx.data), [])

    def test_the_edge_beats_an_earlier_creation_time(self):
        """A new group created 'before' the others (clock skew) still goes last: the edge decides."""
        tx = dagedit.Dry(data({"g1": "open", "g2": "open"}, after={"g2": ["g1"]}))
        tx.data.tickets["9"] = {"id": "9", "state": "ready"}
        gid = new_group(tx, ["9"], "test")
        tx.data.groups[gid]["created"] = "2000-01-01T00:00:00Z"
        self.assertEqual(chain.order(tx.data), ["g1", "g2", "g3"])

    def test_no_edge_when_no_group_is_live(self):
        tx = dagedit.Dry(data({"g1": "landed", "g2": "cancelled"}))
        tx.data.tickets["9"] = {"id": "9", "state": "ready"}
        new_group(tx, ["9"], "test")
        self.assertNotIn("group_after", tx.data.raw["dag"])

    def test_dag_move_to_new_and_back_to_ready_carry_the_edge(self):
        tx = dagedit.Dry(data({"g1": "open", "g2": "open"}, after={"g2": ["g1"]}))
        tx.data.groups["g1"]["members"].append("5")
        tx.data.tickets["5"] = {"id": "5", "state": "ready", "group": "g1"}
        tx.data.dag["5"] = {"depends_on": []}
        self.assertIsNone(dagedit.apply(tx, "5", "me", "r", to="new"))
        self.assertEqual(tx.data.raw["dag"]["group_after"]["g3"], ["g2"])
        self.assertEqual(chain.order(tx.data), ["g1", "g2", "g3"])
        tx.data.tickets["6"] = {"id": "6", "state": "ready", "group": None}
        tx.data.dag["6"] = {"depends_on": []}
        self.assertIsNone(dagedit.back_to_ready(tx, tx.data.tickets["6"], "r"))
        self.assertEqual(tx.data.raw["dag"]["group_after"]["g4"], ["g3"])

    def test_a_move_to_new_that_an_earlier_group_depends_on_is_a_cycle(self):
        """#1 of g1 depends on #5: #5 in a new group at the end of the chain would make g1 wait for
        a group that waits for g2, which waits for g1."""
        d = data({"g1": "open", "g2": "open"}, deps={"1": ["5"]}, after={"g2": ["g1"]})
        d.groups["g2"]["members"].append("5")
        d.tickets["5"] = {"id": "5", "state": "ready", "group": "g2"}
        d.dag["5"] = {"depends_on": []}
        bad = dagedit.check(d, "5", "r", to="new")
        self.assertTrue(bad.startswith("the group order would be a cycle: "), bad)
        self.assertTrue(bad.endswith("(a new group goes at the end of the chain, D-144)"), bad)


class ThroughFinished(unittest.TestCase):
    """A group_after edge passes through a cancelled or landed group."""

    def test_a_cancelled_middle_group_does_not_break_the_chain(self):
        d = data({"g1": "open", "g2": "cancelled", "g3": "open"}, after={"g2": ["g1"], "g3": ["g2"]},
                 created={"g1": "2026-12-06T00:00:03Z", "g3": "2026-12-06T00:00:01Z"})
        self.assertEqual(chain.waits(d), {"g1": set(), "g3": {"g1"}})
        self.assertEqual(chain.order(d), ["g1", "g3"], "the edge, not the earlier creation of g3")
        self.assertEqual(chain.linear(d), [])
        self.assertEqual(chain.edge_reasons(d, "g3", "g1"), ["group_after"])

    def test_through_several_finished_groups_and_cycles_among_them(self):
        d = data({"g1": "open", "g2": "landed", "g3": "cancelled", "g4": "open"},
                 after={"g4": ["g3"], "g3": ["g2", "g3"], "g2": ["g1", "g3", "g9"]})
        self.assertEqual(chain.waits(d), {"g1": set(), "g4": {"g1"}})

    def test_a_chain_that_ends_in_a_finished_group_waits_for_nothing(self):
        d = data({"g1": "landed", "g2": "open"}, after={"g2": ["g1"]})
        self.assertEqual(chain.waits(d), {"g2": set()})


class Linear(unittest.TestCase):

    def test_neighbours_no_edge_links(self):
        d = data({"g1": "open", "g2": "open", "g3": "open", "g4": "open"}, deps={"3": ["2"]},
                 after={"g4": ["g1"]})
        self.assertEqual(chain.order(d), ["g1", "g2", "g3", "g4"])
        self.assertEqual(chain.linear(d), [("g1", "g2"), ("g3", "g4")],
                         "g2 -> g3 is a ticket dependency; g4 waits for g1, not for g3")

    def test_empty_chain_and_one_group(self):
        self.assertEqual(chain.linear(data({})), [])
        self.assertEqual(chain.linear(data({"g1": "open"})), [])


class ChainSetUnits(unittest.TestCase):

    def test_refusals(self):
        d = data({"g1": "open", "g2": "pr", "g3": "open", "g4": "landed"}, deps={"3": ["1"]},
                 jobs={"g2": {"kind": "regression"}})
        check = dagedit.chain_check
        self.assertEqual(check(d, ["g1", "g2", "g3"], " "), "--reason is required and must not be blank")
        self.assertEqual(check(d, ["g1", "g9"], "r"), "group g9 does not exist")
        self.assertEqual(check(d, ["g4", "g1", "g2", "g3"], "r"),
                         "group g4 is landed: the chain lists only groups not landed or cancelled")
        self.assertEqual(check(d, ["g1", "g2", "g1", "g3"], "r"), "listed more than once: g1")
        self.assertEqual(check(d, ["g1", "g3"], "r"),
                         "--set must list every group not landed or cancelled; missing: g2")
        self.assertEqual(check(d, ["g1", "g2", "g3"], "r"),
                         "a group has a job running: g2 (regression); the chain changes only while no group's "
                         "job runs: wait until its process ends, then run --set again")
        d.groups["g2"]["job"] = None
        self.assertEqual(check(d, ["g3", "g2", "g1"], "r"),
                         "the order contradicts ticket dependencies: g3 before g1, but #3 depends on #1")
        self.assertIsNone(check(d, ["g2", "g1", "g3"], "r"))

    def test_an_ended_job_blocks_only_a_chain_that_changes_the_groups_before_it(self):
        """#83: a job whose process is gone (the caller passes it in `ended`) and that the controller
        has not collected does not block a chain keeping the same groups before its group; the job
        stays on the group for the controller."""
        d = data({"g1": "open", "g2": "fixing", "g3": "open", "g4": "open"},
                 jobs={"g2": {"kind": "fixer", "out": "r.json"}})
        check = dagedit.chain_check
        self.assertEqual(chain.order(d), ["g1", "g2", "g3", "g4"])
        self.assertIn("a group has a job running: g2 (fixer)", check(d, ["g1", "g2", "g4", "g3"], "r"))
        self.assertIsNone(check(d, ["g1", "g2", "g4", "g3"], "r", ended={"g2"}))
        self.assertEqual(check(d, ["g2", "g1", "g3", "g4"], "r", ended={"g2"}),
                         "g2's fixer job ended but the controller has not collected it yet, and this chain "
                         "changes the groups before g2 (now: g1; asked: none): keep those groups before it, or "
                         "start the controller so it collects the job (with doctor errors it starts nothing "
                         "new), wait until g2 has no job, stop the controller and run --set again")
        self.assertIn("(now: g1; asked: g1, g3)", check(d, ["g1", "g3", "g2", "g4"], "r", ended={"g2"}))
        tx = dagedit.Dry(d)
        self.assertIsNone(dagedit.chain_apply(tx, ["g1", "g2", "g4", "g3"], "me", "r", ended={"g2"}))
        self.assertEqual(tx.data.groups["g2"]["job"], {"kind": "fixer", "out": "r.json"})
        self.assertEqual(chain.order(tx.data), ["g1", "g2", "g4", "g3"])

    def test_apply_writes_adjacent_edges_and_drops_the_rest(self):
        d = data({"g1": "open", "g2": "pr", "g3": "open", "g4": "cancelled"},
                 after={"g1": ["g2"], "g3": ["g1", "g2"], "g4": ["g1"]})
        tx = dagedit.Dry(d)
        self.assertIsNone(dagedit.chain_apply(tx, ["g3", "g1", "g2"], "me", "r"))
        self.assertEqual(tx.data.raw["dag"]["group_after"], {"g1": ["g3"], "g2": ["g1"], "g4": ["g1"]})
        self.assertEqual(chain.order(tx.data), ["g3", "g1", "g2"])
        self.assertEqual(chain.linear(tx.data), [])
        for gid in ("g1", "g2", "g3"):
            self.assertEqual([(h["event"], h["by"], h["why"]) for h in tx.data.groups[gid]["history"]],
                             [("dag: chain set: g3, g1, g2", "me", "r")])
        self.assertNotIn("history", tx.data.groups["g4"])

    def test_a_refusal_writes_nothing(self):
        d = data({"g1": "open", "g2": "open"})
        before = repr(d.raw)
        tx = dagedit.Dry(d)
        self.assertEqual(dagedit.chain_apply(tx, ["g1"], "me", "r"),
                         "--set must list every group not landed or cancelled; missing: g2")
        self.assertEqual(repr(tx.data.raw), before)


class AfterOnAFixedGroup(unittest.TestCase):
    """A group with its regression running or verified takes an edge that leaves the order as it is."""

    def test_an_edge_that_states_the_order_passes(self):
        d = data({"g1": "verified", "g2": "open"}, jobs={"g1": {"kind": "regression"}})
        self.assertIsNone(dagedit.after_check(d, "g2", "g1", "r", True))
        d = data({"g1": "open", "g2": "verified"}, jobs={"g2": {"kind": "regression"}})
        self.assertIsNone(dagedit.after_check(d, "g2", "g1", "r", True), "g2 is already after g1")
        d.raw["dag"]["group_after"] = {"g2": ["g1"]}
        self.assertIsNone(dagedit.after_check(d, "g2", "g1", "r", False), "dropping it leaves g1, g2 by creation")

    def test_an_edge_that_changes_the_order_is_refused(self):
        d = data({"g1": "verified", "g2": "open"}, jobs={"g1": {"kind": "regression"}})
        self.assertEqual(dagedit.after_check(d, "g1", "g2", "r", True),
                         "group g1 has a regression running: its order no longer changes "
                         "(the chain would be g2, g1 instead of g1, g2)")
        d = data({"g1": "verified", "g2": "open"})
        self.assertEqual(dagedit.after_check(d, "g1", "g2", "r", True),
                         "group g1 is verified: its order no longer changes "
                         "(the chain would be g2, g1 instead of g1, g2)")


class OpenerTrial(unittest.TestCase):
    """ticket_creator.group_problems: the new groups go at the end of the chain, in their order."""

    def test_an_existing_group_depending_on_a_new_group_is_a_cycle(self):
        import ticket_creator
        d = data({"g1": "open", "g2": "open"}, after={"g2": ["g1"]})
        result = {"tickets": [{"key": "new-1"}, {"key": "new-2"}],
                  "dag": {"new-1": {"depends_on": [], "group": "new-g1"},
                          "new-2": {"depends_on": ["new-1"], "group": "g1"}}}
        self.assertEqual(ticket_creator.group_problems(result, d),
                         ["new-2: group g1 makes the group order a cycle: g1 -> new-g1 -> g2 -> g1"])

    def test_new_groups_are_ordered_by_their_dependencies(self):
        import ticket_creator
        d = data({"g1": "open"})
        result = {"tickets": [{"key": "new-1"}, {"key": "new-2"}],
                  "dag": {"new-1": {"depends_on": [], "group": "new-g1"},
                          "new-2": {"depends_on": ["new-1"], "group": "new-g2"}}}
        self.assertEqual(ticket_creator.chain_order(result), ["new-g1", "new-g2"])
        self.assertEqual(ticket_creator.group_problems(result, d), [])
        result["dag"]["new-1"]["depends_on"] = ["new-2"]
        result["dag"]["new-2"]["depends_on"] = []
        self.assertEqual(ticket_creator.chain_order(result), ["new-g2", "new-g1"])
        self.assertEqual(ticket_creator.group_problems(result, d), [])


class OpenerWrite(LoopCase):
    """ticket_creator.write_new writes the tail edges: g1 exists, the hand-in opens two new groups,
    the second placeholder's ticket a dependency of the first."""

    def test_new_groups_join_the_end_of_the_chain_in_dependency_order(self):
        import ticket_creator
        self.pool.update(lambda tx: tx.put_group({"id": "g1", "branch": "int/g1", "state": "open", "members": ["1"],
                                                  "fix_round": 0, "job": None, "created": STAMP}), "test: g1")
        self.add(1, group="g1")
        result = {"kind": "tickets",
                  "tickets": [{"key": "new-1", "title": "a"}, {"key": "new-2", "title": "b"}],
                  "dag": {"new-1": {"depends_on": ["new-2"], "group": "new-g1"},
                          "new-2": {"depends_on": [], "group": "new-g2"}}}
        ids, refused = ticket_creator.write_new(self.pool, result, "req")
        self.assertEqual((ids, refused), (["2", "3"], []))
        snap = self.snap()
        self.assertEqual((snap.tickets["2"]["group"], snap.tickets["3"]["group"]), ("g3", "g2"))
        self.assertEqual(snap.raw["dag"]["group_after"], {"g2": ["g1"], "g3": ["g2"]})
        self.assertEqual(chain.order(snap), ["g1", "g2", "g3"])
        self.assertEqual(chain.linear(snap), [])


class ChainPool(LoopCase):
    """Groups g1 (open), g2 (pr, #2 merged), g3 (open) for the `actl dag chain` tests."""

    def setUp(self):
        super().setUp()
        def change(tx):
            for gid, state in (("g1", "open"), ("g2", "pr"), ("g3", "open")):
                tx.put_group({"id": gid, "branch": "int/" + gid, "state": state, "members": [gid[1:]],
                              "fix_round": 0, "job": None, "created": STAMP})
            tx.put_dag(dict(tx.data.raw["dag"], group_after={"g3": ["g2"]}))
        self.pool.update(change, "test: groups")
        self.add(1, group="g1")
        self.add(2, group="g2", state="merged")
        self.add(3, group="g3")

    def dag(self, *args):
        return self.run_py("dag_edit.py", "chain", *args, timeout=120)


class ChainCli(ChainPool):
    """`actl dag chain` (devloop/dag_edit.py chain)."""

    def test_show(self):
        res = self.dag()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), ["chain: g1 (open), g2 (pr), g3 (open)", "gaps: g1 -> g2"])

    def test_set_then_show(self):
        before = git(self.pool_path, "rev-parse", "HEAD")
        res = self.dag("--set", "g2,g1,g3", "--reason", "g2 is done")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), ["chain set", "chain: g2, g1, g3"])
        self.assertNotEqual(git(self.pool_path, "rev-parse", "HEAD"), before)
        self.assertEqual(self.snap().raw["dag"]["group_after"], {"g1": ["g2"], "g3": ["g1"]})
        self.assertEqual(self.dag().stdout.splitlines(), ["chain: g2 (pr), g1 (open), g3 (open)", "gaps: none"])

    def test_refusals_write_nothing(self):
        before = git(self.pool_path, "rev-parse", "HEAD")
        res = self.dag("--set", "g2,g1", "--reason", "r")
        self.assertEqual((res.returncode, res.stderr.strip()),
                         (2, "dag: --set must list every group not landed or cancelled; missing: g3"))
        os.makedirs(os.path.join(self.tmp, "wt"), exist_ok=True)
        from core import osx
        with open(os.path.join(self.tmp, "wt", "controller.lock"), "w") as fh:
            json.dump(osx.stamp(), fh)
        res = self.dag("--set", "g2,g1,g3", "--reason", "r")
        self.assertEqual(res.returncode, 2, res.stdout)
        self.assertIn("the controller is running", res.stderr)
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), before)


class ChainSetEndedJob(ChainPool):
    """#83: `actl dag chain --set` with a group job the stopped controller has not collected."""

    JOB = {"kind": "fixer", "out": "report.json", "claim": "c1"}

    def job(self, stamp):
        def change(tx):
            g = tx.data.groups["g2"]
            g["state"], g["job"] = "fixing", dict(self.JOB, stamp=stamp)
            tx.put_group(g)
        self.pool.update(change, "test: g2 job")

    def dead(self):
        from core import osx
        return {"pid": 999999, "host": osx.host(), "boot": "another-boot", "started": STAMP}

    def test_a_gone_job_does_not_block_and_stays(self):
        """The repair of #83: a gap before g2 (no edge says g2 comes after g1), g2's fixer gone."""
        self.job(self.dead())
        self.pool.update(lambda tx: tx.put_dag(dict(tx.data.raw["dag"], group_after={"g3": ["g2"]})), "test: gap")
        self.assertEqual(self.dag().stdout.splitlines()[1], "gaps: g1 -> g2")
        res = self.dag("--set", "g1,g2,g3", "--reason", "g2's fixer ended while the controller was stopped")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), ["chain set", "chain: g1, g2, g3"])
        g2 = self.snap().groups["g2"]
        self.assertEqual(g2["job"], dict(self.JOB, stamp=self.dead()), "the controller still collects it")
        self.assertEqual(g2["state"], "fixing")
        self.assertEqual(self.snap().raw["dag"]["group_after"], {"g2": ["g1"], "g3": ["g2"]})

    def test_a_gone_job_whose_group_gets_new_groups_before_it_is_refused(self):
        self.job(self.dead())
        before = git(self.pool_path, "rev-parse", "HEAD")
        res = self.dag("--set", "g2,g1,g3", "--reason", "r")
        self.assertEqual(res.returncode, 2, res.stdout)
        self.assertIn("dag: g2's fixer job ended but the controller has not collected it yet", res.stderr)
        self.assertIn("start the controller so it collects the job", res.stderr)
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), before)

    def test_a_job_not_provably_gone_blocks(self):
        from core import osx
        before = git(self.pool_path, "rev-parse", "HEAD")
        self.job(osx.stamp())                                   # this test's process: alive
        edges = self.snap().raw["dag"].get("group_after")
        self.assertIn("a group has a job running: g2 (fixer)",
                      self.dag("--set", "g1,g2,g3", "--reason", "r").stderr)
        self.job(dict(self.dead(), host="another-host", boot=osx.boot_id()))   # cannot ask another host
        self.assertIn("a group has a job running: g2 (fixer)",
                      self.dag("--set", "g1,g2,g3", "--reason", "r").stderr)
        self.job(self.dead())
        live = os.path.join(self.tmp, "wt", "runs", "live")
        os.makedirs(live, exist_ok=True)
        with open(os.path.join(live, "fixer-g2.json"), "w") as fh:   # stopped hard: its record is left
            json.dump({"kind": "fixer", "group": "g2", "stamp": self.dead(), "result": None}, fh)
        self.assertIn("a group has a job running: g2 (fixer)",
                      self.dag("--set", "g1,g2,g3", "--reason", "r").stderr)
        os.unlink(os.path.join(live, "fixer-g2.json"))
        with open(os.path.join(live, "agent-g2.json"), "w") as fh:   # the fixer's agent still runs
            json.dump({"kind": "agent", "group": "g2", "stamp": osx.stamp(), "result": None}, fh)
        self.assertIn("a group has a job running: g2 (fixer)",
                      self.dag("--set", "g1,g2,g3", "--reason", "r").stderr)
        with open(os.path.join(live, "agent-g2.json"), "w") as fh:   # ended, left behind: not the job's
            json.dump({"kind": "agent", "group": "g2", "stamp": self.dead(), "result": None}, fh)
        import fcntl
        locks = os.path.join(self.tmp, "wt", "locks")
        os.makedirs(locks, exist_ok=True)
        with open(os.path.join(locks, "fixer-g2.lock"), "w") as fh:    # #70: a fixer holds the lock
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertIn("a group has a job running: g2 (fixer)",
                          self.dag("--set", "g1,g2,g3", "--reason", "r").stderr)
        self.assertEqual(self.snap().raw["dag"].get("group_after"), edges)
        self.assertNotEqual(git(self.pool_path, "rev-parse", "HEAD"), before)   # only the test's job writes
        res = self.dag("--set", "g1,g2,g3", "--reason", "r")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.snap().groups["g2"]["job"], dict(self.JOB, stamp=self.dead()))


if __name__ == "__main__":
    unittest.main()
