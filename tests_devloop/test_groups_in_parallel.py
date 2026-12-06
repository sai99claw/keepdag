"""Issue #66: devloop.groups_in_parallel. True (the default) is the behaviour before it: tickets of
every open group start at once and share devloop.max_parallel. False: a group's tickets start only
once every group before it in the chain (core/chain.sequence) is landed or cancelled, so its
integration branch is made from a main that already holds them. Read again at every scheduling
pass; tickets already running in a later group when it is turned off keep running."""

import contextlib
import io
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import chain, config, osx, phase  # noqa: E402
from core.config import Config  # noqa: E402
from core.pool import Snapshot  # noqa: E402

FLAG = "devloop.groups_in_parallel is false"


def hand_snap(groups, tickets=None, after=None):
    """A snapshot built by hand: groups {gid: (state, created)}; tickets {id: (state, gid)}."""
    gs = {gid: {"id": gid, "state": state, "created": created, "members": []}
          for gid, (state, created) in groups.items()}
    ts = {}
    for ident, (state, gid) in (tickets or {}).items():
        ts[ident] = {"id": ident, "state": state, "group": gid}
        gs[gid]["members"].append(ident)
    dag = {"tickets": {}}
    if after:
        dag["group_after"] = after
    return Snapshot({"dag": dag, "tickets": ts, "groups": gs, "inbox": {}, "lessons": {}, "memory_state": {}})


class StartWait(unittest.TestCase):
    """core.chain.start_wait(snap, gid): the nearest earlier group in the chain that is not landed
    or cancelled, or None when gid's tickets may start with groups not in parallel."""

    def test_head_group_and_group_with_no_predecessor(self):
        snap = hand_snap({"g1": ("open", "1"), "g2": ("open", "2")})
        self.assertIsNone(chain.start_wait(snap, "g1"))
        self.assertEqual(chain.start_wait(snap, "g2"), "g1")
        self.assertIsNone(chain.start_wait(hand_snap({"g2": ("open", "2")}), "g2"))

    def test_landed_or_cancelled_earlier_groups_do_not_count(self):
        for done in ("landed", "cancelled"):
            snap = hand_snap({"g1": (done, "1"), "g2": ("open", "2")})
            self.assertIsNone(chain.start_wait(snap, "g2"), done)

    def test_the_nearest_unfinished_group_is_named(self):
        snap = hand_snap({"g1": ("pr", "1"), "g2": ("fixing", "2"), "g3": ("open", "3")})
        self.assertEqual(chain.start_wait(snap, "g3"), "g2")

    def test_a_stuck_group_with_no_merged_ticket_still_counts(self):
        """chain.holds lets a stuck group with nothing merged hold no regression, but its tickets may
        still merge after a decision: with groups not in parallel the later group waits for it."""
        snap = hand_snap({"g1": ("stuck", "1"), "g2": ("open", "2")}, {"1": ("stuck", "g1")})
        self.assertIsNone(chain.waits_for(snap, "g2"))
        self.assertEqual(chain.start_wait(snap, "g2"), "g1")

    def test_group_after_orders_it(self):
        snap = hand_snap({"g1": ("open", "1"), "g2": ("open", "2")}, after={"g1": ["g2"]})
        self.assertEqual(chain.start_wait(snap, "g1"), "g2")
        self.assertIsNone(chain.start_wait(snap, "g2"))

    def test_a_group_outside_the_chain_waits_for_nothing(self):
        snap = hand_snap({"g1": ("open", "1"), "g2": ("landed", "2")})
        self.assertIsNone(chain.start_wait(snap, "g2"))
        self.assertIsNone(chain.start_wait(snap, "g9"))


class ConfigKey(LoopCase):

    def test_default_true_and_validation(self):
        self.assertIn(("groups_in_parallel", "bool", True), config.KEYS)
        self.assertIs(Config(self.proj).groups_in_parallel, True)
        self.config(groups_in_parallel=False)
        self.assertIs(Config(self.proj).groups_in_parallel, False)
        for bad in ("false", 0, None):
            self.config(groups_in_parallel=bad)
            with self.assertRaises(osx.OSFailure) as cm:
                Config(self.proj)
            self.assertIn("devloop.groups_in_parallel", str(cm.exception))

    def test_read_now_follows_the_file(self):
        cfg = Config(self.proj)
        self.assertIs(config.groups_in_parallel_now(cfg), True)
        self.config(groups_in_parallel=False)
        self.assertIs(config.groups_in_parallel_now(cfg), False, "read from the file, not the start value")
        self.config(groups_in_parallel="no")
        self.assertIs(config.groups_in_parallel_now(cfg), True, "a bad value keeps the value cfg was built with")
        stub = types.SimpleNamespace(values={"groups_in_parallel": False})
        self.assertIs(config.groups_in_parallel_now(stub), False, "no root: the stub's own value")

    def test_no_phase_changes_it(self):
        """The key is not a phase switch (core/phase.py): every phase keeps the value of the file."""
        self.assertNotIn("groups_in_parallel", phase.Rules._fields)
        for name in phase.PHASES:
            self.config(phase=name)
            self.assertIs(config.groups_in_parallel_now(Config(self.proj)), True, name)


class Dispatch(LoopCase):

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    def group(self, gid, members, state="open", created="2026-11-21T00:00:00Z", **fields):
        g = {"id": gid, "branch": "int/" + gid, "state": state, "members": list(members),
             "fix_round": 0, "job": None, "created": created, "history": []}
        g.update(fields)
        self.pool.update(lambda tx: tx.put_group(g), "test: group %s" % gid)

    def ctl(self):
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = True
        c.issued = []
        c._start_job = lambda gid, kind, argv, out, **kw: None
        c.start_issuer = lambda ident, gid: c.issued.append((ident, gid))
        return c

    def two_groups(self, g1_state="open", t1_state="ready"):
        """g1 (#1, #3) before g2 (#2, #4); no ticket depends on another."""
        self.add(1, group="g1", state=t1_state)
        self.add(3, group="g1", state="ready" if t1_state == "ready" else t1_state)
        self.add(2, group="g2")
        self.add(4, group="g2")
        self.group("g1", ["1", "3"], state=g1_state, created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "4"], created="2026-11-21T00:00:00Z")

    def branch(self, name):
        try:
            return git(self.proj, "rev-parse", "--verify", "-q", "refs/heads/" + name)
        except Exception:
            return None

    # ------------------------------------------------------------ cases

    def test_default_starts_tickets_of_every_open_group(self):
        self.config(max_parallel=4)
        self.two_groups()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("1", "g1"), ("2", "g2"), ("3", "g1"), ("4", "g2")])

    def test_off_gives_every_place_to_the_head_group(self):
        self.config(max_parallel=4, groups_in_parallel=False)
        self.two_groups()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("1", "g1"), ("3", "g1")])
        self.assertIsNone(self.branch("int/g2"), "no branch is made for a group that waits")

    def test_off_g2_waits_while_g1_is_in_regression(self):
        self.config(groups_in_parallel=False)
        self.two_groups(g1_state="pr", t1_state="merged")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [])
        self.assertFalse(c.open_has_work(self.snap(), self.snap().groups["g2"]),
                         "a group that only waits for its turn is no work for a run without --forever")
        c.advance_groups(self.snap())
        g2 = self.snap().groups["g2"]
        self.assertEqual((g2["state"], g2["members"]), ("open", ["2", "4"]), "g2 stays open with its members")

    def test_off_g2_starts_once_g1_landed_from_a_main_with_g1(self):
        self.config(groups_in_parallel=False)
        self.two_groups(g1_state="landed", t1_state="landed")
        main = git(self.proj, "rev-parse", "main")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])
        self.assertEqual(self.branch("int/g2"), main)
        self.assertEqual(self.snap().groups["g2"].get("base"), main)

    def test_off_g2_starts_once_g1_is_cancelled(self):
        self.config(groups_in_parallel=False)
        self.two_groups(g1_state="cancelled", t1_state="cancelled")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])

    def test_off_a_group_with_no_predecessor_starts(self):
        self.config(groups_in_parallel=False)
        self.add(2, group="g2")
        self.group("g2", ["2"])
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("2", "g2")])

    def test_switch_is_read_at_every_pass(self):
        self.config(max_parallel=4)
        self.two_groups(g1_state="pr", t1_state="merged")
        c = self.ctl()                                    # started with the default (true)
        self.config(max_parallel=4, groups_in_parallel=False)
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [], "turned off after the start: the next pass follows it")
        self.config(max_parallel=4, groups_in_parallel=True)
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])

    def test_running_tickets_of_a_later_group_keep_running(self):
        self.config(max_parallel=4)
        self.add(1, group="g1")
        self.add(2, group="g2", state="running", target="int/g2", claimed_at=osx.now())
        self.add(4, group="g2")
        self.group("g1", ["1"], created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "4"], created="2026-11-21T00:00:00Z")
        git(self.proj, "branch", "int/g2", "main")
        c = self.ctl()
        self.config(max_parallel=4, groups_in_parallel=False)
        c.dispatch(self.snap())
        c.advance_groups(self.snap())
        s = self.snap()
        self.assertEqual(c.issued, [("1", "g1")], "#4 waits; #2 is not touched")
        self.assertEqual(s.tickets["2"]["state"], "running")
        self.assertEqual(s.groups["g2"]["state"], "open")
        self.assertTrue(c.open_has_work(s, s.groups["g2"]), "a running member is still work")

    def test_idle_lines_name_the_group_it_waits_for(self):
        import ticket_controller
        self.two_groups(g1_state="pr", t1_state="merged")
        lines = ticket_controller.idle_lines(self.snap(), parallel=False)
        for ident in ("2", "4"):
            self.assertIn("#%s ready, waits for g1 to land before g2 starts its tickets (%s)" % (ident, FLAG), lines)
        lines = ticket_controller.idle_lines(self.snap(), parallel=True)
        self.assertFalse([line for line in lines if FLAG in line], lines)
        self.assertIn("#2 ready, waits for: nothing found", lines)

    def test_idle_line_keeps_the_other_waits(self):
        import ticket_controller
        self.add(1, group="g1", state="stuck", stuck={"reason": "env", "text": "x"})
        self.add(2, deps=[5], group="g2")
        self.add(5, group="g2", state="running")
        self.group("g1", ["1"], state="stuck", created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "5"], created="2026-11-21T00:00:00Z")
        lines = ticket_controller.idle_lines(self.snap(), parallel=False)
        self.assertIn("#2 ready, waits for g1 to land before g2 starts its tickets (%s); also waits for: #5 running"
                      % FLAG, lines)

    def test_report_idle_reads_the_file(self):
        self.two_groups(g1_state="stuck", t1_state="stuck")
        c = self.ctl()
        c.forever = False
        self.config(groups_in_parallel=False)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(c.tick(), "only waiting work: the run without --forever ends")
            c.report_idle()
        self.assertEqual(c.issued, [])
        idle = [p for p in self.snap().inbox.values() if p.get("kind") == "idle"]
        self.assertEqual(len(idle), 1, idle)
        self.assertIn("#2 ready, waits for g1 to land before g2 starts its tickets (%s)" % FLAG,
                      idle[0]["text"].splitlines())


class MergeBeforeStart(Dispatch):
    """Issue #75: with devloop.groups_in_parallel false, an open group whose turn came and whose
    integration branch lacks main gets main merged in by the merge step (a group job of kind
    "merge") before any of its tickets starts."""

    def moved(self, state="ready"):
        """g2 (#2) is the chain's head; int/g2 was made from main, then main moved. Returns main's sha."""
        self.add(2, group="g2", state=state)
        self.group("g2", ["2"])
        git(self.proj, "branch", "int/g2", "main")
        with open(os.path.join(self.proj, "moved.txt"), "w") as fh:
            fh.write("main moved\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "main moves")
        return git(self.proj, "rev-parse", "main")

    def ctl(self):
        c = super().ctl()
        c.jobs = []
        c._start_job = lambda gid, kind, argv, out, **kw: c.jobs.append((gid, kind, argv, kw))
        return c

    def test_off_a_branch_without_main_is_merged_before_the_first_ticket(self):
        self.config(groups_in_parallel=False)
        main = self.moved()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [], "no ticket starts on a branch that lacks main")
        self.assertEqual(len(c.jobs), 1, c.jobs)
        gid, kind, argv, kw = c.jobs[0]
        self.assertEqual((gid, kind), ("g2", "merge"))
        self.assertEqual(argv[-4:], ["--group", "g2", "--merge-main", main])
        self.assertEqual(kw.get("merging_main"), main)

    def test_on_tickets_start_as_before(self):
        self.config(groups_in_parallel=True)
        self.moved()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([("2", "g2")], []))

    def test_off_a_branch_that_carries_main_starts_its_tickets(self):
        self.config(groups_in_parallel=False)
        main = self.moved()
        git(self.proj, "branch", "-f", "int/g2", main)
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([("2", "g2")], []))

    def test_off_no_merge_while_a_member_runs_or_nothing_would_start(self):
        self.config(groups_in_parallel=False)
        self.moved(state="running")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([], []))

    def test_off_a_merge_that_paged_holds_the_tickets_until_ready(self):
        import ticket_controller
        import tickets
        from core.config import pool_for
        self.config(groups_in_parallel=False)
        main = self.moved()
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g2"], job={"kind": "merge"},
                                                      merging_main=main)), "test: merge job")
        c = self.ctl()
        c.after_merge("g2", 3)
        g = self.snap().groups["g2"]
        self.assertEqual((g.get("merge_wait"), g.get("job"), g.get("merging_main")), (main, None, None))
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([], []), "the page is the main session's: nothing runs")
        self.assertFalse(c.open_has_work(self.snap(), g), "a run without --forever ends")
        self.assertTrue(c.open_stays(self.snap(), g))
        lines = ticket_controller.idle_lines(self.snap(), parallel=False)
        self.assertTrue(any(line.startswith("g2 waits for the main session: main %s did not merge into int/g2"
                                            % main[:12]) for line in lines), lines)
        cfg = Config(self.proj)
        self.assertEqual(tickets.cmd_ready_group(pool_for(cfg), cfg, "g2", "try again", note="keep both"), 0)
        g = self.snap().groups["g2"]
        self.assertNotIn("merge_wait", g)
        self.assertEqual(g["notes"][-1]["text"], "keep both")
        c.dispatch(self.snap())
        self.assertEqual([j[1] for j in c.jobs], ["merge"], "merged again, now with the note")

    def test_off_after_a_merge_the_tickets_start(self):
        self.config(groups_in_parallel=False)
        main = self.moved()
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g2"], job={"kind": "merge"},
                                                      merging_main=main)), "test: merge job")
        git(self.proj, "branch", "-f", "int/g2", main)
        c = self.ctl()
        c.after_merge("g2", 0)
        g = self.snap().groups["g2"]
        self.assertEqual((g.get("job"), g.get("merging_main")), (None, None))
        self.assertIn("merged into int/g2 before its tickets start", g["history"][-1]["event"])
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("2", "g2")])


class MergeBeforeStartLoop(LoopCase):
    """Issue #75 end to end: g2's branch was made long ago and holds merged ticket #3, which changed
    app.txt; main changed app.txt too. With groups not in parallel, g2's turn comes: the merger
    merges main into int/g2 (its gate runs #3's case on the merge) before #2 starts, so #2 works on
    a base that carries main, and the group lands without a fix round."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        with open(os.path.join(self.proj, "app.txt"), "w") as fh:
            fh.write("base\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "app")
        git(self.proj, "checkout", "-q", "-b", "int/g2")
        for name, text in (("app.txt", "group\n"), ("impl_3.txt", "ok")):
            with open(os.path.join(self.proj, name), "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "#3")
        git(self.proj, "checkout", "-q", "main")
        with open(os.path.join(self.proj, "app.txt"), "w") as fh:
            fh.write("main\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "main moves")
        self.main = git(self.proj, "rev-parse", "main")
        self.config(groups_in_parallel=False)

    def test_main_is_merged_before_the_first_ticket_starts(self):
        self.add(3, group="g2", state="merged", target="int/g2", cases={"run": ["case_3"]})
        self.add(2, group="g2")
        g = {"id": "g2", "branch": "int/g2", "state": "open", "members": ["3", "2"], "fix_round": 0,
             "job": None, "created": "2026-11-21T00:00:00Z", "history": []}
        self.pool.update(lambda tx: tx.put_group(g), "test: group g2")
        self.plan(merger={"g2": ["union"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        snap = self.snap()
        g = snap.groups["g2"]
        events = [h.get("event") for h in g.get("history") or []]
        self.assertEqual(self.state(2), "landed", events)
        self.assertEqual(self.state(3), "landed")
        merged_at = next(i for i, e in enumerate(events) if "merged into int/g2 before its tickets start" in e)
        gated = next(h for h in g["history"] if "by the merger (attempt 1)" in h.get("event", ""))
        self.assertEqual(gated["tests"], "green", gated)
        self.assertNotIn("round", gated, "no fix round: the merge before the tickets is none")
        self.assertLess(merged_at, events.index("all tickets merged or stuck: PR ready"))
        base = snap.tickets["2"]["branch_base"]["t/2"]
        self.assertEqual(subprocess.run(["git", "merge-base", "--is-ancestor", self.main, base],
                                        cwd=self.proj).returncode, 0, "#2 started on a branch that carries main")
        self.assertEqual(int(g.get("fix_round") or 0), 0)
        self.assertEqual(git(self.proj, "show", "main:app.txt"), "group\nmain")
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "wt", "runs", "fix", "g2", "start", "merge-1",
                                                    "prompt.md")))


def issue81_snap(sequential=True, after=None, deps=None, queued=None):
    """Issue #81's pool: g156 (8 tickets, #1561 merged, the rest ready) and g157 (6 ready) open,
    g158, g159 and g160 in pr with every ticket merged, all five created at the same moment; g162
    open, created later. deps {ticket: [tickets]}, queued {gid: stamp}."""
    at, later = "2026-12-04T06:30:31Z", "2026-12-05T00:00:00Z"
    groups = {"g156": ("open", at, ["1561"] + ["156%d" % k for k in range(2, 9)]),
              "g157": ("open", at, ["157%d" % k for k in range(1, 7)]),
              "g158": ("pr", at, ["1581"]), "g159": ("pr", at, ["1591"]), "g160": ("pr", at, ["1601"]),
              "g162": ("open", later, ["1621"])}
    gs, ts = {}, {}
    for gid, (state, created, members) in groups.items():
        gs[gid] = {"id": gid, "state": state, "created": created, "members": members}
        if (queued or {}).get(gid):
            gs[gid]["queued"] = queued[gid]
        for ident in members:
            merged = state != "open" or ident == "1561"
            ts[ident] = {"id": ident, "state": "merged" if merged else "ready", "group": gid}
    dag = {"tickets": {i: {"depends_on": list((deps or {}).get(i, []))} for i in ts}}
    if after:
        dag["group_after"] = after
    return Snapshot({"dag": dag, "tickets": ts, "groups": gs, "inbox": {}, "lessons": {}, "memory_state": {}},
                    sequential=sequential)


class FinishedFirst(unittest.TestCase):
    """Issue #81: with groups not in parallel, a group that left open (pr, fixing, verified, stuck)
    comes before an open group it does not wait for, so it takes its regression before work starts
    on the open one; with groups in parallel the order is the creation order, as before."""

    ISSUE = ["g158", "g159", "g160", "g156", "g157", "g162"]

    def test_the_issue_case(self):
        snap = issue81_snap()
        self.assertEqual(chain.order(snap), self.ISSUE)
        self.assertIsNone(chain.waits_for(snap, "g158"), "g158 takes its regression now")
        self.assertEqual(chain.waits_for(snap, "g159"), "g158")
        self.assertEqual(chain.start_wait(snap, "g156"), "g160", "g156 starts once g160 landed")
        self.assertEqual(chain.sequence(snap), self.ISSUE)

    def test_groups_in_parallel_keep_the_creation_order(self):
        """#117 acceptance 4: with groups in parallel a group done first waits for an earlier one."""
        snap = issue81_snap(sequential=False)
        self.assertEqual(chain.order(snap), ["g156", "g157", "g158", "g159", "g160", "g162"])
        self.assertEqual(chain.waits_for(snap, "g158"), "g157")

    def test_a_ticket_dependency_on_an_open_group_keeps_it_behind(self):
        """g159's ticket depends on #1562 of open g156: g159 waits for g156 and is placed among the
        open groups by creation key, as before #81 (g157 has the same 'created' and a smaller id),
        while g158 and g160, which wait for nothing, go first."""
        snap = issue81_snap(deps={"1591": ["1562"]})
        self.assertEqual(chain.order(snap), ["g158", "g160", "g156", "g157", "g159", "g162"])
        self.assertEqual(chain.waits_for(snap, "g159"), "g157", "the nearest earlier group that holds the chain")
        self.assertEqual(chain.open_path(snap, "g159"), ["g159", "g156"], "the open group it waits for")
        self.assertEqual(chain.edge_reasons(snap, "g159", "g156"), ["#1591 depends on #1562"])

    def test_a_transitive_wait_keeps_it_behind(self):
        """g160 waits for g158 (group_after), g158 for open g157 (a ticket): both stay behind g157."""
        snap = issue81_snap(deps={"1581": ["1571"]}, after={"g160": ["g158"]})
        self.assertEqual(chain.order(snap), ["g159", "g156", "g157", "g158", "g160", "g162"])
        self.assertEqual(chain.open_path(snap, "g160"), ["g160", "g158", "g157"])
        self.assertEqual(chain.edge_reasons(snap, "g160", "g158"), ["group_after"])

    def test_a_group_after_edge_is_authoritative(self):
        """`actl dag after g158 --add g156` keeps g158 behind open g156; the issue's workaround
        (g156 after g158, g157 after g159) gives the same order as the rule."""
        snap = issue81_snap(after={"g158": ["g156"]})
        self.assertEqual(chain.order(snap), ["g159", "g160", "g156", "g157", "g158", "g162"])
        self.assertEqual(chain.waits_for(snap, "g158"), "g157")
        self.assertEqual(chain.open_path(snap, "g158"), ["g158", "g156"])
        self.assertEqual(chain.edge_reasons(snap, "g158", "g156"), ["group_after"])
        self.assertIsNone(chain.open_path(snap, "g159"))
        snap = issue81_snap(after={"g156": ["g158"], "g157": ["g159"]})
        self.assertEqual(chain.order(snap), self.ISSUE)

    def test_finished_groups_keep_the_order_they_finished_in(self):
        """g156 finishes (queued) while g158 runs its regression: it does not pass g158, although it
        was created at the same moment with a smaller id. Groups without the mark (they left open
        before it existed) come first, by creation key."""
        snap = issue81_snap(queued={"g160": "2026-12-05T01:00:00Z", "g159": "2026-12-05T02:00:00Z"})
        self.assertEqual(chain.order(snap)[:3], ["g158", "g160", "g159"])
        snap.groups["g158"]["job"] = {"kind": "regression"}
        snap.groups["g156"].update(state="pr", queued="2026-12-06T00:00:00Z")
        for ident in snap.groups["g156"]["members"]:
            snap.tickets[ident]["state"] = "merged"
        self.assertEqual(chain.order(snap), ["g158", "g160", "g159", "g156", "g157", "g162"])
        self.assertIsNone(chain.waits_for(snap, "g158"))
        self.assertEqual(chain.waits_for(snap, "g156"), "g159")

    def test_stuck_and_reopened_groups(self):
        """A stuck group with a merged member (red after its regression) is past work; one with
        nothing merged keeps its place among the open groups by creation key (D-131: it holds the
        starts of the groups behind it, as before); a group open again for a fix ticket (#51) keeps
        its `queued` mark and its place."""
        snap = issue81_snap()
        snap.groups["g162"]["state"] = "stuck"
        snap.tickets["1621"]["state"] = "stuck"
        self.assertTrue(chain.unstarted(snap, "g162"))
        self.assertEqual(chain.order(snap), ["g158", "g159", "g160", "g156", "g157", "g162"])
        snap.groups["g162"]["members"].append("1622")
        snap.tickets["1622"] = {"id": "1622", "state": "merged", "group": "g162"}
        self.assertFalse(chain.unstarted(snap, "g162"))
        self.assertEqual(chain.order(snap), ["g158", "g159", "g160", "g162", "g156", "g157"])
        snap.groups["g162"].update(state="open", queued="2026-12-05T03:00:00Z")
        snap.tickets["1621"]["state"] = "ready"
        self.assertFalse(chain.unstarted(snap, "g162"))
        self.assertEqual(chain.order(snap), ["g158", "g159", "g160", "g162", "g156", "g157"])
        self.assertTrue(chain.unstarted(snap, "g156"))

    def test_a_finished_group_waiting_on_a_stuck_group_with_nothing_merged_goes_first(self):
        """g158's ticket depends on stuck #1621 of g162 (nothing merged there, it holds no
        regression): g158 still goes before the open groups, pulling g162 ahead of it."""
        snap = issue81_snap(deps={"1581": ["1621"]})
        snap.groups["g162"]["state"] = "stuck"
        snap.tickets["1621"]["state"] = "stuck"
        self.assertEqual(chain.order(snap), ["g162", "g158", "g159", "g160", "g156", "g157"])
        self.assertIsNone(chain.waits_for(snap, "g158"))
        self.assertIsNone(chain.open_path(snap, "g158"))

    def test_a_hand_built_snapshot_is_not_sequential(self):
        self.assertFalse(Snapshot({"dag": {}, "tickets": {}, "groups": {}}).sequential)
        calls = []
        snap = Snapshot({"dag": {}, "tickets": {}, "groups": {}}, sequential=lambda: calls.append(1) or True)
        self.assertTrue(snap.sequential)
        self.assertTrue(snap.sequential)
        self.assertEqual(calls, [1], "read once, on first use")


class QueuedMark(LoopCase):
    """#81: core/pool.set_group_state marks when a group first leaves open; pool_for's snapshots
    follow devloop.groups_in_parallel."""

    def test_set_group_state_marks_the_first_leave_of_open(self):
        from core.dagedit import reopen
        from core.pool import set_group_state
        g = {"id": "g1", "state": "open"}
        set_group_state(g, "pr")
        self.assertTrue(g.get("queued"))
        g["queued"] = "2026-01-01T00:00:00Z"
        for state in ("fixing", "pr", "stuck"):
            set_group_state(g, state)
        reopen(g, "9")
        set_group_state(g, "pr")
        self.assertEqual((g["state"], g["queued"]), ("pr", "2026-01-01T00:00:00Z"), "kept from the first leave")
        for state in ("open", "stuck", "landed", "cancelled"):
            g = {"id": "g2", "state": "open"}
            set_group_state(g, state)
            self.assertNotIn("queued", g, state)
        g = {"id": "g3", "state": "stuck"}
        set_group_state(g, "pr")
        self.assertNotIn("queued", g, "a group that left open before the mark existed gets none later")

    def test_pool_for_snapshots_follow_the_setting(self):
        from core.config import pool_for
        pool = pool_for(Config(self.proj))
        self.assertFalse(pool.snapshot().sequential)
        self.config(groups_in_parallel=False)
        self.assertTrue(pool.snapshot().sequential, "read again for every snapshot")
        seen = []
        pool.update(lambda tx: seen.append(tx.data.sequential), "test: read")
        self.assertEqual(seen, [True])


class FinishedFirstDispatch(Dispatch):
    """#81 in the controller: g1 (open, created first, #1 ready) and g2 (pr, #2 merged)."""

    def setup_pair(self):
        self.add(1, group="g1")
        self.add(2, group="g2", state="merged", target="int/g2")
        self.group("g1", ["1"], created="2026-11-20T00:00:00Z")
        self.group("g2", ["2"], state="pr", created="2026-11-21T00:00:00Z")
        git(self.proj, "branch", "int/g2", "main")

    def ctl(self):
        c = super().ctl()
        c.jobs = []
        c._start_job = lambda gid, kind, argv, out, **kw: c.jobs.append((gid, kind))
        return c

    def test_off_the_finished_group_regresses_before_the_open_one_starts(self):
        self.config(groups_in_parallel=False)
        self.setup_pair()
        c = self.ctl()
        self.assertEqual(chain.order(self.snap()), ["g2", "g1"], "the controller's pool follows the setting")
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [], "g1 waits for g2 to land")
        c.advance_groups(self.snap())
        self.assertEqual(c.jobs, [("g2", "regression")])
        self.assertFalse(c.open_has_work(self.snap(), self.snap().groups["g1"]))

    def test_on_the_finished_group_waits_as_before(self):
        self.config(groups_in_parallel=True)
        self.setup_pair()
        c = self.ctl()
        self.assertEqual(chain.order(self.snap()), ["g1", "g2"])
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("1", "g1")])
        c.advance_groups(self.snap())
        self.assertEqual(c.jobs, [], "g2 waits for g1 (#117 acceptance 4)")

    def test_off_the_open_group_merges_main_once_its_turn_comes(self):
        """#75 after #81: no merge for g1 while g2 is ahead; once g2 landed g1 is the head and its
        branch, which lacks main, gets the merge step first."""
        self.config(groups_in_parallel=False)
        self.setup_pair()
        git(self.proj, "branch", "int/g1", "main")
        with open(os.path.join(self.proj, "landed.txt"), "w") as fh:
            fh.write("g2\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "g2 landed")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([], []))

        def landed(tx):
            tx.put_group(dict(tx.data.groups["g2"], state="landed"))
            tx.put_ticket(dict(tx.data.tickets["2"], state="landed"))
        self.pool.update(landed, "test: g2 landed")
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([], [("g1", "merge")]))

    def test_off_idle_board_and_doctor_show_one_order(self):
        import board_render
        import doctor
        import ticket_controller
        self.config(groups_in_parallel=False)
        self.setup_pair()
        snap = self.ctl().pool.snapshot()
        lines = ticket_controller.idle_lines(snap, parallel=False)
        self.assertIn("#1 ready, waits for g2 to land before g1 starts its tickets (%s)" % FLAG, lines)
        self.assertIn("g1 waits for g2 to land (place 2 in the chain)", lines)
        html = board_render.render(Config(self.proj), snap, query={"tab": "dag"})
        self.assertIn('data-waits="g2"', html)
        self.assertEqual(doctor.chain_rows(self.proj), [
            ("info", "chain (groups in sequence: finished groups first, #81): g2 (pr), g1 (open)", None)])
        self.config(groups_in_parallel=True)
        self.assertEqual(doctor.chain_rows(self.proj), [
            ("info", "chain (groups in parallel: creation order): g1 (open), g2 (pr)", None)])


class FinishedFirstLoop(LoopCase):
    """#81 end to end: g1 (open, #1 ready) was created before g2, whose #2 is merged on int/g2 (pr).
    With groups not in parallel g2 takes its regression and lands first, then g1's tickets start
    from a main that holds g2."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        git(self.proj, "checkout", "-q", "-b", "int/g2")
        with open(os.path.join(self.proj, "impl_2.txt"), "w") as fh:
            fh.write("ok")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "#2")
        git(self.proj, "checkout", "-q", "main")
        self.add(1, group="g1")
        self.add(2, group="g2", state="merged", target="int/g2", cases={"run": ["case_2"]})
        for gid, state, members, created in (("g1", "open", ["1"], "2026-11-20T00:00:00Z"),
                                             ("g2", "pr", ["2"], "2026-11-21T00:00:00Z")):
            g = {"id": gid, "branch": "int/" + gid, "state": state, "members": members, "fix_round": 0,
                 "job": None, "created": created, "history": []}
            self.pool.update(lambda tx, g=g: tx.put_group(g), "test: group %s" % gid)

    def test_off_the_finished_group_lands_before_the_open_one_starts(self):
        self.config(groups_in_parallel=False)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        snap = self.snap()
        self.assertEqual((self.state(1), self.state(2)), ("landed", "landed"))
        landed_sha = snap.groups["g2"].get("landed_sha")
        self.assertTrue(landed_sha, snap.groups["g2"])
        made = [h["event"] for h in snap.groups["g1"]["history"] if h.get("event", "").startswith("branch int/g1 made")]
        self.assertEqual(made, ["branch int/g1 made from main %s" % landed_sha[:12]], snap.groups["g1"]["history"])
        self.assertEqual(int(snap.groups["g2"].get("fix_round") or 0), 0, "g2 needed no merge of main")


class DoctorWhy(Dispatch):
    """#81: actl doctor says why a finished group waits for an open one (groups not in parallel)."""

    def setup_three(self, after=None, dep=False):
        self.add(1, group="g1")
        self.add(2, group="g2", state="merged", deps=[1] if dep else [])
        self.add(3, group="g3", state="merged")
        self.group("g1", ["1"], created="2026-11-20T00:00:00Z")
        self.group("g2", ["2"], state="pr", created="2026-11-21T00:00:00Z")
        self.group("g3", ["3"], state="fixing", created="2026-11-22T00:00:00Z")
        if after:
            self.pool.update(lambda tx: tx.put_dag(dict(tx.data.raw["dag"], group_after=after)), "test: after")
        self.config(groups_in_parallel=False)

    def test_a_group_after_edge_is_a_warning_naming_the_edge(self):
        import doctor
        self.setup_three(after={"g2": ["g1"]})
        rows = doctor.chain_rows(self.proj)
        self.assertEqual(rows[0][1], "chain (groups in sequence: finished groups first, #81): g3 (fixing), "
                         "g1 (open), g2 (pr)")
        self.assertEqual(rows[1:], [(
            "warning", "g2 (pr) waits for g1 (open): g2 waits for g1 (group_after: actl dag after g2 --add g1); no "
            "regression runs for it until g1 lands (the group_after edge g2 after g1 is why)",
            'actl dag after g2 --drop g1 --reason "..." if g2 should take its regression first')])

    def test_a_ticket_dependency_is_an_info_row(self):
        import doctor
        self.setup_three(dep=True)
        self.assertEqual(doctor.chain_rows(self.proj)[1:], [(
            "info", "g2 (pr) waits for g1 (open): g2 waits for g1 (#2 depends on #1); no regression runs for it "
            "until g1 lands", None)])

    def test_no_edge_is_a_warning(self):
        """Only an order that breaks #81 gets here: chain.order is replaced by the creation order."""
        import doctor
        self.setup_three()
        self.assertEqual(doctor.chain_rows(self.proj)[1:], [], "nothing to say: g2 and g3 go first")
        with mock.patch.object(chain, "order", lambda snap: ["g1", "g2", "g3"]):
            rows = doctor.chain_rows(self.proj)
        self.assertEqual([r[0] for r in rows[1:]], ["warning", "warning"])
        self.assertTrue(rows[1][1].startswith("g2 (pr) comes after g1 (open) in the chain but waits for no open "
                                              "group"), rows)
        self.assertIn("actl dag after g1 --add g2", rows[1][2])

    def test_groups_in_parallel_have_no_why_rows(self):
        import doctor
        self.setup_three(after={"g2": ["g1"]})
        self.config(groups_in_parallel=True)
        self.assertEqual(len(doctor.chain_rows(self.proj)), 1)


class Shown(LoopCase):
    """actl doctor and the board show the setting."""

    def test_doctor_row(self):
        import doctor
        rows = doctor.groups_rows(self.proj)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "info")
        self.assertTrue(rows[0][1].startswith("devloop.groups_in_parallel: true"), rows)
        self.config(groups_in_parallel=False)
        self.assertTrue(doctor.groups_rows(self.proj)[0][1].startswith("devloop.groups_in_parallel: false"))

    def test_board(self):
        import board_data
        import board_render
        cfg = Config(self.proj)
        self.assertIs(board_data.status_summary(cfg, self.snap(), 0)["groups_in_parallel"], True)
        self.assertIn('id="groups-parallel"', board_render.render(cfg, self.snap()))
        self.assertIn('data-parallel="true"', board_render.render_groups_mode(cfg))
        self.config(groups_in_parallel=False)
        self.assertIs(board_data.status_summary(cfg, self.snap(), 0)["groups_in_parallel"], False)
        self.assertIn('data-parallel="false"', board_render.render_groups_mode(cfg))


if __name__ == "__main__":
    unittest.main()
