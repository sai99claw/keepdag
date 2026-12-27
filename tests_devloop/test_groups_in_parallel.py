"""Issue #66, D-145: devloop.aggressive_parallel (old name groups_in_parallel). False (the default
since D-145): a group's tickets start only once every group before it in the chain
(core/chain.sequence) is landed or cancelled, so its integration branch is made from a main that
already holds them. True: tickets of every open group start at once and share devloop.max_parallel.
Read again at every scheduling pass; switching back to false while a later group has started blocks
the controller until the chain is repaired (D-146, tests_devloop/test_runnable.py)."""

import contextlib
import io
import os
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import chain, config, osx, phase  # noqa: E402
from core.config import Config  # noqa: E402
from core.pool import Snapshot  # noqa: E402

FLAG = "devloop.aggressive_parallel is false"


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

    def test_default_false_and_validation(self):
        self.assertIn(("aggressive_parallel", "bool", False), config.KEYS)
        self.assertIs(Config(self.proj).aggressive_parallel, False)
        self.config(aggressive_parallel=True)
        self.assertIs(Config(self.proj).aggressive_parallel, True)
        for bad in ("false", 0, None):
            self.config(aggressive_parallel=bad)
            with self.assertRaises(osx.OSFailure) as cm:
                Config(self.proj)
            self.assertIn("devloop.aggressive_parallel", str(cm.exception))

    def test_read_now_follows_the_file(self):
        cfg = Config(self.proj)
        self.assertIs(config.aggressive_parallel_now(cfg), False)
        self.config(aggressive_parallel=True)
        self.assertIs(config.aggressive_parallel_now(cfg), True, "read from the file, not the start value")
        self.config(aggressive_parallel="no")
        self.assertIs(config.aggressive_parallel_now(cfg), False, "a bad value keeps the value cfg was built with")
        stub = types.SimpleNamespace(values={"aggressive_parallel": True})
        self.assertIs(config.aggressive_parallel_now(stub), True, "no root: the stub's own value")

    def test_no_phase_changes_it(self):
        """The key is not a phase switch (core/phase.py): every phase keeps the value of the file."""
        self.assertNotIn("aggressive_parallel", phase.Rules._fields)
        self.config(aggressive_parallel=True)
        for name in phase.PHASES:
            self.config(phase=name)
            self.assertIs(config.aggressive_parallel_now(Config(self.proj)), True, name)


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
        if t1_state in ("merged", "running"):
            git(self.proj, "branch", "int/g1", "main")   # D-146 R3: a group with merged tickets has its branch

    def branch(self, name):
        try:
            return git(self.proj, "rev-parse", "--verify", "-q", "refs/heads/" + name)
        except Exception:
            return None

    # ------------------------------------------------------------ cases

    def test_aggressive_starts_tickets_of_every_open_group(self):
        self.config(max_parallel=4, aggressive_parallel=True)
        self.two_groups()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("1", "g1"), ("2", "g2"), ("3", "g1"), ("4", "g2")])

    def test_off_gives_every_place_to_the_head_group(self):
        self.config(max_parallel=4, aggressive_parallel=False)
        self.two_groups()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("1", "g1"), ("3", "g1")])
        self.assertIsNone(self.branch("int/g2"), "no branch is made for a group that waits")

    def test_off_g2_waits_while_g1_is_in_regression(self):
        self.config(aggressive_parallel=False)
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
        self.config(aggressive_parallel=False)
        self.two_groups(g1_state="landed", t1_state="landed")
        main = git(self.proj, "rev-parse", "main")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])
        self.assertEqual(self.branch("int/g2"), main)
        self.assertEqual(self.snap().groups["g2"].get("base"), main)

    def test_off_g2_starts_once_g1_is_cancelled(self):
        self.config(aggressive_parallel=False)
        self.two_groups(g1_state="cancelled", t1_state="cancelled")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])

    def test_off_a_group_with_no_predecessor_starts(self):
        self.config(aggressive_parallel=False)
        self.add(2, group="g2")
        self.group("g2", ["2"])
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("2", "g2")])

    def test_switch_is_read_at_every_pass(self):
        self.config(max_parallel=4)
        self.two_groups(g1_state="pr", t1_state="merged")
        self.config(max_parallel=4, aggressive_parallel=True)
        c = self.ctl()                                    # started with aggressive parallel
        self.config(max_parallel=4, aggressive_parallel=False)
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [], "turned off after the start: the next pass follows it")
        self.config(max_parallel=4, aggressive_parallel=True)
        c.dispatch(self.snap())
        self.assertEqual(sorted(c.issued), [("2", "g2"), ("4", "g2")])

    def test_switching_back_blocks_and_running_tickets_keep_running(self):
        """D-146: turned off while a later group runs, the started group is behind one that has not
        started: nothing new starts until the chain is repaired; #2 is not touched."""
        self.config(max_parallel=4, aggressive_parallel=True)
        self.add(1, group="g1")
        self.add(2, group="g2", state="running", target="int/g2", claimed_at=osx.now())
        self.add(4, group="g2")
        self.group("g1", ["1"], created="2026-11-20T00:00:00Z")
        self.group("g2", ["2", "4"], created="2026-11-21T00:00:00Z")
        git(self.proj, "branch", "int/g2", "main")
        c = self.ctl()
        self.config(max_parallel=4, aggressive_parallel=False)
        with contextlib.redirect_stderr(io.StringIO()):
            c.dispatch(self.snap())
            c.advance_groups(self.snap())
        s = self.snap()
        self.assertEqual(c.issued, [], "blocked until repaired")
        self.assertEqual(s.tickets["2"]["state"], "running")
        self.assertEqual(s.groups["g2"]["state"], "open")
        self.assertEqual([f.key for f in c.blocked_by], ["started:g2<g1"])
        self.pool.update(lambda tx: tx.put_dag(dict(tx.data.raw["dag"], group_after={"g1": ["g2"]})),
                         "test: g2 first (actl dag chain --set g2,g1)")
        with contextlib.redirect_stderr(io.StringIO()):
            c.dispatch(self.snap())
        self.assertEqual(c.issued, [("4", "g2")], "repaired: g2 is the head of the chain and goes on")
        self.assertEqual(c.blocked_by, ())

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
        self.config(aggressive_parallel=False)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(c.tick(), "only waiting work: the run without --forever ends")
            c.report_idle()
        self.assertEqual(c.issued, [])
        idle = [p for p in self.snap().inbox.values() if p.get("kind") == "idle"]
        self.assertEqual(len(idle), 1, idle)
        self.assertIn("#2 ready, waits for g1 to land before g2 starts its tickets (%s)" % FLAG,
                      idle[0]["text"].splitlines())


class MergeBeforeStart(Dispatch):
    """Issue #75: with devloop.aggressive_parallel false, an open group whose turn came and whose
    integration branch lacks main gets main merged in by the merge step (a group job of kind
    "merge") before any of its tickets starts."""

    def moved(self, state="ready"):
        """g2 (#2) is the chain's head; int/g2 was made from main, then main moved. Returns main's sha."""
        self.add(2, group="g2", state=state,
                 **({"merged_sha": git(self.proj, "rev-parse", "main")} if state == "merged" else {}))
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
        self.config(aggressive_parallel=False)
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
        self.config(aggressive_parallel=True)
        self.moved()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([("2", "g2")], []))

    def conflicting(self):
        """int/g2 with #3 merged, main with another text in the same file. Returns main's sha."""
        self.moved(state="running")
        git(self.proj, "checkout", "-q", "int/g2")
        with open(os.path.join(self.proj, "moved.txt"), "w") as fh:
            fh.write("the group's\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "#3")
        git(self.proj, "checkout", "-q", "main")
        return git(self.proj, "rev-parse", "main")

    def test_on_a_main_that_conflicts_is_merged_at_once_beside_running_tickets(self):
        """#109: also while a restart waits: the running issuers it waits for wait for this merge."""
        self.config(aggressive_parallel=True)
        main = self.conflicting()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.jobs, [], "follow_main has not tried it")
        c.follow_main(self.snap().groups["g2"])
        c.restart_to = "x"
        c.dispatch(self.snap())
        self.assertEqual([(j[0], j[1], j[2][-2:]) for j in c.jobs], [("g2", "merge", ["--merge-main", main])])
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g2"], merge_wait=main)), "test: paged")
        c.dispatch(self.snap())
        self.assertEqual(len(c.jobs), 1, "the main session has the page of this main")

    def issuer(self):
        """#2's issuer with its work committed on t/2, made from int/g2."""
        import ticket_issuer
        iss = ticket_issuer.Issuer(Config(self.proj), self.pool, "2", "int/g2")
        git(self.proj, "worktree", "add", "-q", "-b", iss.branch, iss.wt, "int/g2")
        with open(os.path.join(iss.wt, "impl_2.txt"), "w") as fh:
            fh.write("ok")
        git(iss.wt, "add", "-A")
        git(iss.wt, "commit", "-q", "-m", "#2")
        iss.owned = lambda t: None
        self.addCleanup(git, self.proj, "worktree", "remove", "--force", iss.wt)
        return iss

    def carries(self, sha, branch):
        return subprocess.run(["git", "merge-base", "--is-ancestor", sha, branch], cwd=self.proj).returncode == 0

    def test_on_a_ticket_done_as_main_moves_is_merged_only_with_main_and_tested_on_it(self):
        """#109: an earlier group landed in the round in which this ticket finished."""
        import ticket_issuer
        from core.gitx import Git
        self.config(aggressive_parallel=True)
        main = self.moved(state="running")
        iss, c, tested, looks = self.issuer(), self.ctl(), [], []

        def sleep(_seconds):
            looks.append(self.carries(iss.branch, "int/g2"))
            c.follow_main(self.snap().groups["g2"])

        def run_cases(t, advisory=True):
            tested.append(self.carries(main, iss.branch))
            if len(tested) == 1:                   # main moves once more while the tests run
                with open(os.path.join(self.proj, "again.txt"), "w") as fh:
                    fh.write("x")
                git(self.proj, "add", "-A")
                git(self.proj, "commit", "-q", "-m", "main moves again")
        # the module's own `time` only: subprocess waits with time.sleep too
        clock = types.SimpleNamespace(**dict(vars(time), sleep=sleep))
        with mock.patch.object(ticket_issuer, "time", clock), mock.patch.object(iss, "run_cases", run_cases):
            self.assertIsNone(iss.integrate(Git(iss.wt), iss.ticket()))
        self.assertEqual(looks, [False, False], "waited each time main moved, and was not merged meanwhile")
        self.assertEqual(tested, [True, True], "its tests ran again on each main it took in")
        self.assertTrue(self.carries("main", "int/g2") and self.carries(iss.branch, "int/g2"))
        self.assertEqual(git(self.proj, "rev-list", "--count", "--grep=^main moves", "int/g2"), "2", "no copies")

    def test_on_a_main_that_never_comes_stops_the_ticket_with_the_reason(self):
        import ticket_issuer
        from core.gitx import Git
        self.config(aggressive_parallel=True, slot_wait_seconds=1)
        main = self.moved(state="running")
        iss = self.issuer()
        with mock.patch.object(ticket_issuer, "MAIN_POLL", 0.2), self.assertRaises(ticket_issuer.Stuck) as stop:
            iss.integrate(Git(iss.wt), iss.ticket())
        self.assertEqual(stop.exception.reason, "env")
        self.assertIn("int/g2 still lacks main " + main[:12], stop.exception.text)
        self.assertFalse(self.carries(iss.branch, "int/g2"))

    def test_a_ticket_that_tests_again_a_second_time_keeps_the_merge_turn(self):
        """#115: other tickets of the group merged each time its long tests were done."""
        from core import ticketlock
        from core.gitx import Git
        self.config(aggressive_parallel=False)
        self.moved(state="running")
        iss, turns = self.issuer(), []

        def other_merges():
            fd = ticketlock.take_merge_turn(iss.cfg, "int/g2")
            turns.append(fd is not None)
            if fd is not None:
                name = "other_%d" % len(turns)
                git(self.proj, "worktree", "add", "-q", "--detach", os.path.join(self.tmp, name), "int/g2")
                with open(os.path.join(self.tmp, name, name + ".txt"), "w") as fh:
                    fh.write(name)
                git(os.path.join(self.tmp, name), "add", "-A")
                git(os.path.join(self.tmp, name), "commit", "-q", "-m", name)
                git(self.proj, "update-ref", "refs/heads/int/g2", git(os.path.join(self.tmp, name), "rev-parse", "HEAD"))
                os.close(fd)
        other_merges()
        with mock.patch.object(iss, "run_cases", lambda t, advisory=True: other_merges()):
            self.assertIsNone(iss.integrate(Git(iss.wt), iss.ticket()))
        self.assertEqual(turns, [True, True, False], "the third would have made it test a third time")
        self.assertTrue(self.carries(iss.branch, "int/g2"))
        fd = ticketlock.take_merge_turn(iss.cfg, "int/g2")
        self.assertIsNotNone(fd, "given back after the merge")
        os.close(fd)

    def held_turn(self, **limits):
        """(#2's issuer, the held merge turn of int/g2)."""
        from core import ticketlock
        self.config(aggressive_parallel=False, slot_wait_seconds=1, **limits)
        self.moved(state="running")
        iss = self.issuer()
        fd = ticketlock.take_merge_turn(iss.cfg, "int/g2")
        self.addCleanup(lambda: fd in open_fds and os.close(fd))
        open_fds = {fd}

        def give_back():
            open_fds.discard(fd)
            os.close(fd)
        return iss, give_back

    def test_a_merge_turn_that_never_comes_stops_the_ticket_unmerged(self):
        import ticket_issuer
        from core.gitx import Git
        iss, _ = self.held_turn(issuer_timeout_seconds=1)
        with mock.patch.object(ticket_issuer, "MAIN_POLL", 0.2), self.assertRaises(ticket_issuer.Stuck) as stop:
            iss.integrate(Git(iss.wt), iss.ticket())
        self.assertEqual(stop.exception.reason, "env")
        self.assertIn("merge turn of int/g2", stop.exception.text)
        self.assertFalse(self.carries(iss.branch, "int/g2"), "only the holder of the turn moves the branch")
        self.assertGreaterEqual(iss.test_waited, 1)
        self.assertEqual([h["event"] for h in self.snap().ticket("2")["history"]].count("waits for its merge turn"), 1)

    def test_a_merge_turn_that_comes_after_the_slot_wait_is_taken(self):
        import ticket_issuer
        from core.gitx import Git
        iss, give_back = self.held_turn()
        threading.Timer(2, give_back).start()
        with mock.patch.object(ticket_issuer, "MAIN_POLL", 0.2):
            self.assertIsNone(iss.integrate(Git(iss.wt), iss.ticket()))
        self.assertTrue(self.carries(iss.branch, "int/g2"))
        self.assertGreaterEqual(iss.test_waited, 1.5)

    def test_a_revision_that_comes_while_the_ticket_waits_for_its_turn_ends_the_round_unmerged(self):
        import ticket_issuer
        from core.gitx import Git
        iss, give_back = self.held_turn()

        def revise(tx):
            t = tx.ticket("2")
            t["history"] = (t.get("history") or []) + [{"at": osx.now(), "event": "revised", "fields": ["objective"]}]
            tx.put_ticket(t)

        def revised_then_free():
            self.pool.update(revise, "test: revised")
            give_back()
        threading.Timer(0.5, revised_then_free).start()
        with mock.patch.object(ticket_issuer, "MAIN_POLL", 0.2), \
                mock.patch.object(ticket_issuer.ticket_creator, "apply_unapplied", return_value=[]):
            self.assertEqual(iss.integrate(Git(iss.wt), iss.ticket()), ticket_issuer.REVISED_MID_ROUND)
        self.assertEqual(iss._free, "revision")
        self.assertFalse(self.carries(iss.branch, "int/g2"))

    def test_off_a_running_ticket_does_not_wait_for_main(self):
        from core.gitx import Git
        self.config(aggressive_parallel=False)
        self.moved(state="running")               # sequential: main is merged once nothing of the group runs
        iss = self.issuer()
        self.assertIsNone(iss.integrate(Git(iss.wt), iss.ticket()))
        self.assertTrue(self.carries(iss.branch, "int/g2"))

    def test_on_doctor_names_what_lacks_main(self):
        import doctor
        self.config(aggressive_parallel=True)
        main = self.moved(state="running")
        self.issuer()
        rows = [r for r in doctor.runnable_rows(self.proj) if "#109" in r[1]]
        self.assertEqual([r[0] for r in rows], ["info"])
        self.assertIn("g2: without main %s yet: int/g2, t/2;" % main[:12], rows[0][1])

    def test_off_a_branch_that_carries_main_starts_its_tickets(self):
        self.config(aggressive_parallel=False)
        main = self.moved()
        git(self.proj, "branch", "-f", "int/g2", main)
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([("2", "g2")], []))

    def test_off_no_merge_while_a_member_runs_or_nothing_would_start(self):
        self.config(aggressive_parallel=False)
        self.moved(state="running")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual((c.issued, c.jobs), ([], []))

    def test_off_a_merge_that_paged_holds_the_tickets_until_ready(self):
        import ticket_controller
        import tickets
        from core.config import pool_for
        self.config(aggressive_parallel=False)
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
        self.config(aggressive_parallel=False)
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

    # #106: a main that moved only in devloop.no_reverify_paths needs no merge step and no tests
    def moved_in(self, *paths):
        git(self.proj, "checkout", "-q", "-b", "int/g2")
        with open(os.path.join(self.proj, "impl_3.txt"), "w") as fh:
            fh.write("ok")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "#3")
        git(self.proj, "checkout", "-q", "main")
        for path in paths:
            os.makedirs(os.path.dirname(os.path.join(self.proj, path)), exist_ok=True)
            with open(os.path.join(self.proj, path), "w") as fh:
                fh.write("moved\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "main moves")
        self.config(aggressive_parallel=False, no_reverify_paths=["docs/"])
        self.add(3, group="g2", state="merged", target="int/g2", cases={"run": ["case_3"]},
                 merged_sha=git(self.proj, "rev-parse", "int/g2"))
        self.add(2, group="g2")
        self.group("g2", ["3", "2"])
        c = self.ctl()
        c.follow_main(self.snap().groups["g2"])
        c.dispatch(self.snap())
        carries = subprocess.run(["git", "merge-base", "--is-ancestor", "main", "int/g2"], cwd=self.proj).returncode == 0
        return c.issued, [j[1] for j in c.jobs], carries

    def test_a_documents_only_main_is_merged_in_the_tick_and_the_tickets_start(self):
        self.assertEqual(self.moved_in("docs/ruling.md"), ([("2", "g2")], [], True))

    def test_a_main_that_also_moved_code_still_goes_through_the_merge_step(self):
        self.assertEqual(self.moved_in("docs/ruling.md", "src/a.py"), ([], ["merge"], False))


class GreenOutlivesADocumentsMerge(Dispatch):
    """A green regression still holds when all that changed since lies in devloop.no_reverify_paths."""

    def commit(self, where, **files):
        for name, text in files.items():
            path = os.path.join(where, "docs", name + ".md") if name != "code" else os.path.join(where, "code.txt")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
        git(where, "add", "-A")
        git(where, "commit", "-q", "-m", "change")

    def resolved(self, extra=None, **fields):
        """g1 green at V; main and int/g1 both changed docs/rulings.md, and the merge was resolved by hand."""
        self.config(no_reverify_paths=["docs/"])
        self.commit(self.proj, rulings="one\n")
        tree = os.path.join(self.tmp, "g1")
        git(self.proj, "worktree", "add", "-q", "-b", "int/g1", tree, "main")
        self.commit(tree, rulings="one\nthe group's\n", code="x\n")
        green = git(tree, "rev-parse", "HEAD")
        self.commit(self.proj, rulings="one\nmain's\n")
        self.add(1, group="g1", state="merged", target="int/g1", merged_sha=green)
        self.group("g1", ["1"], state="pr", verified_sha=green, **fields)
        subprocess.run(["git", "merge", "-q", "main"], cwd=tree, capture_output=True)
        self.commit(tree, rulings="one\nthe group's\nmain's\n", **(extra or {}))
        git(self.proj, "worktree", "remove", "--force", tree)
        c = self.ctl()
        c.jobs = []
        c._start_job = lambda gid, kind, argv, out, **kw: c.jobs.append(kind)
        c.advance_groups(self.snap())
        g = self.snap().groups["g1"]
        return g, [k for k in c.jobs if k == "regression"]

    def test_a_conflict_only_in_documents_lands_without_a_second_regression(self):
        g, regressions = self.resolved()
        self.assertEqual((g["state"], regressions), ("landed", []), g["history"][-3:])
        self.assertTrue(any("no new regression" in h["event"] and "docs/rulings.md" in h["event"]
                            for h in g["history"]), g["history"])
        self.assertEqual(git(self.proj, "show", "main:docs/rulings.md"), "one\nthe group's\nmain's")

    def test_any_other_change_a_later_red_or_an_unmeasured_group_is_verified_again(self):
        for name, kw in (("code", {"extra": {"code": "y\n"}}), ("red", {"red_sha": "a" * 40}),
                         ("explore", {"no_regression": True})):
            with self.subTest(name):
                g, regressions = self.resolved(**kw)
                self.assertEqual((g["state"], regressions), ("pr", ["regression"]))
            self.tearDown_project()

    def tearDown_project(self):
        self.doCleanups()
        self.setUp()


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
        self.config(aggressive_parallel=False)

    def test_main_is_merged_before_the_first_ticket_starts(self):
        self.add(3, group="g2", state="merged", target="int/g2", cases={"run": ["case_3"]},
                 merged_sha=git(self.proj, "rev-parse", "int/g2"))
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


class ChainByEdges(unittest.TestCase):
    """D-144 / D-146: the chain is decided by edges only; #81's finished-groups-first key and its
    `queued` mark are gone. A finished group behind an unstarted one waits per the chain."""

    def snap(self, after=None, queued=None):
        """g1 open (#1 ready), g2 pr (#2 merged), both created at the same moment; queued {gid: stamp}."""
        snap = hand_snap({"g1": ("open", "2026-12-04T06:30:31Z"), "g2": ("pr", "2026-12-04T06:30:31Z")},
                         {"1": ("ready", "g1"), "2": ("merged", "g2")}, after=after)
        for gid, stamp in (queued or {}).items():
            snap.groups[gid]["queued"] = stamp
        return snap

    def test_a_finished_group_behind_an_unstarted_one_waits(self):
        snap = self.snap(after={"g2": ["g1"]})
        self.assertEqual(chain.order(snap), ["g1", "g2"])
        self.assertEqual(chain.waits_for(snap, "g2"), "g1", "g2's regression waits for g1 to land")
        self.assertIsNone(chain.start_wait(snap, "g1"), "g1 starts its tickets")
        self.assertEqual(chain.linear(snap), [])

    def test_the_edge_decides_not_the_state(self):
        """An edge the other way puts the finished group first: the chain is what the edges say."""
        snap = self.snap(after={"g1": ["g2"]})
        self.assertEqual(chain.order(snap), ["g2", "g1"])
        self.assertIsNone(chain.waits_for(snap, "g2"))
        self.assertEqual(chain.start_wait(snap, "g1"), "g2")

    def test_a_queued_mark_is_ignored(self):
        snap = self.snap(after={"g2": ["g1"]}, queued={"g2": "2026-12-04T07:00:00Z"})
        self.assertEqual(chain.order(snap), ["g1", "g2"])
        self.assertFalse(hasattr(chain, "place_key") or hasattr(chain, "unbuilt"))
        self.assertFalse(hasattr(Snapshot({"dag": {}, "tickets": {}, "groups": {}}), "sequential"))

    def test_set_group_state_writes_no_queued_mark(self):
        from core.pool import set_group_state
        g = {"id": "g1", "state": "open"}
        for state in ("pr", "fixing", "verified", "stuck"):
            set_group_state(g, state)
            self.assertNotIn("queued", g, state)


class ChainDispatch(Dispatch):
    """D-144 in the controller: g1 (open, #1 ready) and g2 (pr, #2 merged), g2 after g1 by an edge."""

    def setup_pair(self):
        self.add(1, group="g1")
        self.add(2, group="g2", state="merged", target="int/g2")
        self.group("g1", ["1"], created="2026-11-21T00:00:00Z")
        self.group("g2", ["2"], state="pr", created="2026-11-20T00:00:00Z")
        self.pool.update(lambda tx: tx.put_dag(dict(tx.data.raw["dag"], group_after={"g2": ["g1"]})),
                         "test: g2 after g1")
        git(self.proj, "branch", "int/g2", "main")

    def ctl(self):
        c = super().ctl()
        c.jobs = []
        c._start_job = lambda gid, kind, argv, out, **kw: c.jobs.append((gid, kind))
        return c

    def check_follows_the_edge(self, parallel):
        """g2 was created first and is finished, yet the edge puts it behind g1: its regression
        waits for g1, and g1's tickets start."""
        self.config(aggressive_parallel=parallel)
        self.setup_pair()
        c = self.ctl()
        self.assertEqual(chain.order(self.snap()), ["g1", "g2"])
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("1", "g1")])
        c.advance_groups(self.snap())
        self.assertEqual(c.jobs, [], "g2 waits for g1 to land")

    def test_off_a_finished_group_behind_an_unstarted_one_blocks(self):
        """D-146 R2: sequential, g2 (pr) has started behind g1 (open, nothing started): blocked."""
        self.config(aggressive_parallel=False)
        self.setup_pair()
        c = self.ctl()
        with contextlib.redirect_stderr(io.StringIO()):
            c.dispatch(self.snap())
            c.advance_groups(self.snap())
        self.assertEqual((c.issued, c.jobs), ([], []))
        self.assertEqual([f.key for f in c.blocked_by], ["started:g2<g1"])

    def test_on_follows_the_edge(self):
        self.check_follows_the_edge(True)

    def test_idle_board_and_doctor_show_one_order(self):
        import board_render
        import doctor
        import ticket_controller
        self.config(aggressive_parallel=False)
        self.setup_pair()
        snap = self.ctl().pool.snapshot()
        lines = ticket_controller.idle_lines(snap, parallel=False)
        self.assertIn("g2 waits for g1 to land (place 2 in the chain)", lines)
        html = board_render.render(Config(self.proj), snap, query={"tab": "dag"})
        self.assertIn('data-waits="g1"', html)
        self.assertEqual(doctor.chain_rows(self.proj), [("info", "chain: g1 (open), g2 (pr)", None)])
        self.config(aggressive_parallel=True)
        self.assertEqual(doctor.chain_rows(self.proj), [("info", "chain: g1 (open), g2 (pr)", None)])


class DoctorChain(Dispatch):
    """D-144, D-146: actl doctor prints the chain as an info row; its gaps (neighbours no edge links)
    and a cycle are errors of the runnable check (doctor.runnable_rows)."""

    def r1_rows(self):
        import doctor
        return [r for r in doctor.runnable_rows(self.proj) if r[1].startswith("not runnable (R1)")]

    def setup_three(self, after=None):
        self.add(1, group="g1")
        self.add(2, group="g2", state="merged")
        self.add(3, group="g3", state="merged")
        self.group("g1", ["1"], created="2026-11-20T00:00:00Z")
        self.group("g2", ["2"], state="pr", created="2026-11-21T00:00:00Z")
        self.group("g3", ["3"], state="fixing", created="2026-11-22T00:00:00Z")
        if after:
            self.pool.update(lambda tx: tx.put_dag(dict(tx.data.raw["dag"], group_after=after)), "test: after")

    def test_gaps_are_an_error_with_the_chain_set_fix(self):
        import doctor
        self.setup_three(after={"g3": ["g2"]})
        self.assertEqual(doctor.chain_rows(self.proj), [("info", "chain: g1 (open), g2 (pr), g3 (fixing)", None)])
        rows = self.r1_rows()
        self.assertEqual([r[0] for r in rows], ["error"])
        self.assertIn("chain gap: no edge decides that g2 comes after g1", rows[0][1])
        self.assertIn('actl dag chain --set g2,g3,g1 --reason "..."', rows[0][2],
                      "the started groups first (sequential), ticket dependencies respected")

    def test_a_chain_of_edges_has_no_gap_row(self):
        import doctor
        self.setup_three(after={"g2": ["g1"], "g3": ["g2"]})
        self.assertEqual(doctor.chain_rows(self.proj), [("info", "chain: g1 (open), g2 (pr), g3 (fixing)", None)])
        self.assertEqual(self.r1_rows(), [])

    def test_a_cycle_is_an_error(self):
        self.setup_three(after={"g2": ["g1", "g3"], "g3": ["g2"]})
        rows = self.r1_rows()
        self.assertEqual(rows[0][0], "error")
        self.assertTrue(rows[0][1].startswith("not runnable (R1): the group chain is a cycle: "), rows)


class Shown(LoopCase):
    """actl doctor and the board show the setting."""

    def test_doctor_row(self):
        import doctor
        rows = doctor.groups_rows(self.proj)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "info")
        self.assertTrue(rows[0][1].startswith("devloop.aggressive_parallel: false"), rows)
        self.config(aggressive_parallel=True)
        self.assertTrue(doctor.groups_rows(self.proj)[0][1].startswith("devloop.aggressive_parallel: true"))

    def test_board(self):
        import board_data
        import board_render
        cfg = Config(self.proj)
        self.assertIs(board_data.status_summary(cfg, self.snap(), 0)["aggressive_parallel"], False)
        self.assertIn('id="groups-parallel"', board_render.render(cfg, self.snap()))
        self.assertIn('data-parallel="false"', board_render.render_groups_mode(cfg))
        self.config(aggressive_parallel=True)
        self.assertIs(board_data.status_summary(cfg, self.snap(), 0)["aggressive_parallel"], True)
        self.assertIn('data-parallel="true"', board_render.render_groups_mode(cfg))


class MergeWaitHoldsOnlyWhileItCanAct(Dispatch):
    """F-04: `merge_wait` keeps an open group open only while the merge step could still act for
    it (sequential, a phase with a fixer, a ready member that can still start). With only merged
    members left the group goes on at the next tick; the same write drops `merge_wait` and closes
    the merge's page."""

    moved = MergeBeforeStart.moved

    def waiting(self):
        main = self.moved(state="merged")
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g2"], merge_wait=main, main_tried=main,
                                                      main_how="conflict")), "test: merge_wait")
        self.pool.report("env", "g2", "group g2: the merge of main did not merge (rc 1)")
        return main

    def check_goes_on(self, c):
        c.advance_groups(self.snap())
        g = self.snap().groups["g2"]
        self.assertEqual(g["state"], "pr", g.get("history"))
        self.assertNotIn("merge_wait", g)
        rows = [r for r in self.snap().inbox.values() if r.get("ref") == "g2" and r.get("kind") == "env"]
        self.assertEqual([r.get("acked") for r in rows], [True], rows)

    def test_off_only_merged_members_goes_on(self):
        self.config(aggressive_parallel=False)
        self.waiting()
        self.check_goes_on(self.ctl())

    def test_on_only_merged_members_goes_on(self):
        self.config(aggressive_parallel=True)
        self.waiting()
        self.check_goes_on(self.ctl())

    def test_explore_only_merged_members_goes_on(self):
        self.config(aggressive_parallel=False, phase="explore")
        self.waiting()
        c = self.ctl()
        c.follow_phase(self.snap())
        self.assertFalse(c.rules.fixer)
        self.check_goes_on(c)

    def test_a_ready_member_that_can_start_keeps_it_open(self):
        self.config(aggressive_parallel=False)
        self.waiting()
        self.add(5, group="g2")
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g2"], members=["2", "5"])), "test: #5")
        c = self.ctl()
        c.advance_groups(self.snap())
        g = self.snap().groups["g2"]
        self.assertEqual((g["state"], bool(g.get("merge_wait"))), ("open", True))


if __name__ == "__main__":
    unittest.main()
