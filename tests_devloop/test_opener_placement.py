"""D-154: openers run at the same time; each places its tickets seeing what the others already wrote
(ticket_creator.write_new's seen check, placement runs, distinct run dirs)."""

import contextlib
import glob
import io
import json
import os
import subprocess
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase  # noqa: E402


class OpenerPlacement(LoopCase):

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        self.run_py("tickets.py", "init")
        self.add(1, group="g1")
        self.group("g1", ["1"])

    def group(self, gid, members):
        def change(tx):
            tx.put_group({"id": gid, "branch": "int/" + gid, "state": "open", "members": list(members),
                          "fix_round": 0, "job": None, "created": "2026-12-17T00:00:00Z"})
        self.pool.update(change, "test: group %s" % gid)

    def open_while(self, arrive, placement=None):
        """Run the opener in this process; after each agent run starts, arrive(n) writes what another
        opener wrote meanwhile. Returns (rc, the prompts of the agent runs, the write_new calls' seen)."""
        import ticket_creator
        from core import agents
        from core.config import Config
        env = dict(self.env, **({"FAKE_PLACEMENT": json.dumps(placement)} if placement else {}))
        real_start, real_write = agents.start, ticket_creator.write_new
        prompts, seens = [], []

        def start(*args, **kw):
            prompts.append(args[2])
            pend = real_start(*args, **kw)
            arrive(len(prompts))
            return pend

        def write(*args, **kw):
            seens.append(kw.get("seen"))
            return real_write(*args, **kw)
        with mock.patch.dict(os.environ, env), mock.patch.object(ticket_creator.agents, "start", start), \
                mock.patch.object(ticket_creator, "write_new", write), contextlib.redirect_stdout(io.StringIO()):
            rc = ticket_creator._open_tickets(Config(self.proj), self.pool, "x", "main", None)
        return rc, prompts, seens

    def created(self):
        return [p for p in self.snap().inbox.values() if p.get("kind") == "created"]

    def test_a_hand_in_is_written_directly_when_no_live_ticket_appeared(self):
        """Only landed and cancelled tickets arrived: one opener run, one write checked against the
        snapshot the opener saw, no placement run."""
        self.plan(creator={"-": ["into_g1"]})

        def arrive(n):
            self.add(7, state="landed")
            self.add(8, state="cancelled")
        rc, prompts, seens = self.open_while(arrive)
        self.assertEqual(rc, 0)
        self.assertEqual(len(prompts), 1)
        self.assertEqual(seens, [{"1"}])
        self.assertEqual(self.snap().ticket("9")["group"], "g1")
        self.assertEqual(glob.glob(os.path.join(self.tmp, "wt", "runs", "creator", "*-p*")), [])

    def test_a_ticket_written_meanwhile_triggers_one_placement_run_whose_placement_is_written(self):
        self.plan(creator={"-": ["into_g1"]})

        def arrive(n):
            if n == 1:
                self.add(9, group="g1", title="arrived meanwhile", outline="the same lines as yours")
                self.group("g1", ["1", "9"])
        rc, prompts, seens = self.open_while(arrive, placement={"new-1": {"depends_on": ["9"], "group": "new-g1"}})
        self.assertEqual(rc, 0)
        self.assertEqual(len(prompts), 2)
        self.assertEqual(seens, [{"1"}, {"1", "9"}])
        placement = prompts[1]
        self.assertIn('{"kind": "placement"', placement)
        appeared = json.loads(placement.split("## Tickets written since", 1)[1].split("```json", 1)[1]
                              .split("```", 1)[0])
        self.assertEqual(appeared, [{"id": "9", "title": "arrived meanwhile", "objective": "o",
                                     "outline": "the same lines as yours", "group": "g1"}])
        self.assertIn('"new-1": {\n      "depends_on": [],\n      "group": "g1"', placement)
        self.assertIn("#9 [ready] arrived meanwhile", placement.split("## Groups", 1)[1])
        snap = self.snap()
        self.assertEqual(snap.ticket("10")["group"], "g2")
        self.assertEqual(snap.dag["10"], {"depends_on": ["9"]})
        self.assertEqual(snap.groups["g1"]["members"], ["1", "9"])
        self.assertEqual(snap.groups["g2"]["members"], ["10"])
        self.assertEqual(len(snap.ticket("10")["cost"]), 2)
        self.assertEqual(len(glob.glob(os.path.join(self.tmp, "wt", "runs", "creator", "*-a1-p1"))), 1)
        self.assertNotIn("stale", self.created()[0]["text"])

    def test_placement_runs_stop_at_the_cap_and_the_page_says_the_placement_may_be_stale(self):
        import ticket_creator
        self.plan(creator={"-": ["into_g1"]})

        def arrive(n):
            self.add(19 + n, title="arrival %d" % n)
        rc, prompts, seens = self.open_while(arrive, placement={"new-1": {"depends_on": [], "group": "new-g1"}})
        self.assertEqual(rc, 0)
        self.assertEqual(len(prompts), 1 + 3)
        self.assertEqual(ticket_creator.PLACEMENT_RUNS, 3)
        self.assertEqual(len(seens), 5)
        self.assertIsNone(seens[-1])
        snap = self.snap()
        self.assertEqual(snap.ticket("24")["group"], "g2")
        self.assertEqual(len(snap.ticket("24")["cost"]), 4)
        self.assertIn("the placement may be stale: #23 appeared after the last of 3 placement runs",
                      self.created()[0]["text"])

    def test_two_openers_at_once_write_distinct_ids_from_distinct_run_dirs(self):
        time.sleep(1.02 - time.time() % 1)      # both start early in one second
        procs = [subprocess.Popen(["python3", os.path.join(LOOP, "ticket_creator.py"), "--request", r],
                                  cwd=self.proj, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) for r in ("first request", "second request")]
        outs = [p.communicate(timeout=240) for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0], outs)
        snap = self.snap()
        self.assertEqual(sorted(snap.tickets, key=int), ["1", "2", "3", "4", "5"])
        self.assertEqual(sorted(snap.ticket(i)["request"] for i in ("2", "3", "4", "5")),
                         ["first request", "first request", "second request", "second request"])
        runs = glob.glob(os.path.join(self.tmp, "wt", "runs", "creator", "*-a1"))
        self.assertEqual(len(runs), 2, runs)
        for run in runs:
            self.assertTrue(os.path.exists(os.path.join(run, "prompt.md")), run)
