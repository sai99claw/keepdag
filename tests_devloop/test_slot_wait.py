"""#35: devloop.slot_wait_seconds bounds the machine-slot waits that had no limit (agents, the
issuer's test runs, the rehearsal); a waiter that gives up names the holders from their stamps."""

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase  # noqa: E402

HOLD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from core import slots
from core.config import Config
slot = slots.take(Config(sys.argv[2]), time.time() + 5, "holder under test")
print("held" if slot and slot.held else "free", flush=True)
sys.stdin.read()
slot.release()
"""

SLEEPER = ["sh", "-c", "cat >/dev/null; sleep 1"]


class SlotWaitUnits(LoopCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in ("DEVLOOP_SLOT", "DEVLOOP_MACHINE"):
            os.environ.pop(key, None)
        os.environ["KEEPDAG_ROOT"] = self.proj

    def cfg(self, **devloop):
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(agents_cfg, worker=SLEEPER), **devloop)
        return Config(self.proj)

    def hold_elsewhere(self):
        """Another process holds slot-0 (with its stamp) until the test ends."""
        proc = subprocess.Popen([sys.executable, "-c", HOLD, LOOP, self.proj], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True, env=dict(os.environ))

        def stop():
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.wait(10)
            proc.stdout.close()
        self.addCleanup(stop)
        self.assertEqual(proc.stdout.readline().strip(), "held")
        return proc

    # ------------------------------------------------------------ config

    def test_the_key_defaults_to_an_hour_takes_null_and_refuses_nonsense(self):
        from core import osx
        from core.config import Config
        self.assertEqual(Config(self.proj).slot_wait_seconds, 3600)
        self.config(slot_wait_seconds=None)
        self.assertIsNone(Config(self.proj).slot_wait_seconds)
        for bad in (0, -1, True, "60", 1.5):
            self.config(slot_wait_seconds=bad)
            with self.assertRaises(osx.OSFailure):
                Config(self.proj)

    # ------------------------------------------------------------ stamps

    def test_a_holder_stamps_its_slot_and_removes_the_stamp_on_release(self):
        from core import slots
        cfg = self.cfg(machine_slots=1)
        slot = slots.take(cfg, time.time() + 5, "mine")
        stamp = os.path.join(slots.slot_dir(cfg), "slot-0.holder")
        with open(stamp) as fh:
            st = json.load(fh)
        self.assertEqual((st["pid"], st["project"], st["what"]), (os.getpid(), "proj", "mine"))
        self.assertIn("started", st)
        slot.release()
        self.assertFalse(os.path.exists(stamp))

    def test_a_stamp_left_on_a_free_slot_is_not_named(self):
        from core import slots
        cfg = self.cfg(machine_slots=1)
        folder = os.makedirs(slots.slot_dir(cfg)) or slots.slot_dir(cfg)
        with open(os.path.join(folder, "slot-0.holder"), "w") as fh:
            json.dump({"pid": 1, "host": "x", "started": "then"}, fh)
        open(os.path.join(folder, "slot-0"), "w").close()
        self.assertEqual(slots.holders(cfg), [])
        self.assertEqual(slots.held_by(cfg), "")

    # ------------------------------------------------------------ agents

    def test_an_agent_stops_waiting_within_the_limit_and_names_the_holder(self):
        from core import agents
        cfg = self.cfg(machine_slots=1, slot_wait_seconds=1)
        holder = self.hold_elsewhere()
        began = time.time()
        p = agents.start(cfg, "worker", "go", self.proj, os.path.join(self.tmp, "run"), 30)
        hand = p.finish()
        took = time.time() - began
        self.assertLess(took, 1 + 3)
        self.assertGreaterEqual(p.slot_waited, 0.9)
        self.assertIsNone(p.proc)
        why = hand.problem()
        self.assertTrue(why.startswith("worker did not start: no machine slot came free within 1 s "
                                       "(devloop.slot_wait_seconds 1; devloop.machine_slots 1, all busy)"), why)
        self.assertIn("held by slot-0: pid %d on " % holder.pid, why)
        self.assertIn("project proj", why)
        self.assertIn("holder under test", why)

    def test_an_agent_with_the_slot_free_runs_as_before_and_stamps_it(self):
        from core import agents, slots
        cfg = self.cfg(machine_slots=1, slot_wait_seconds=1)
        p = agents.start(cfg, "worker", "go", self.proj, os.path.join(self.tmp, "run"), 30)
        self.assertIsNotNone(p.proc)
        stamp = os.path.join(slots.slot_dir(cfg), "slot-0.holder")
        with open(stamp) as fh:
            self.assertEqual(json.load(fh)["what"], "agent worker")
        hand = p.finish()
        self.assertIsNone(hand.why)
        self.assertEqual(hand.rc, 0)
        deadline = time.time() + 5
        while os.path.exists(stamp) and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(os.path.exists(stamp))

    # ------------------------------------------------------------ issuer and rehearsal

    def test_the_issuers_test_run_stops_the_ticket_as_env_naming_the_holder(self):
        import ticket_issuer
        iss = object.__new__(ticket_issuer.Issuer)
        iss.cfg, iss.id, iss.test_waited = self.cfg(machine_slots=1, slot_wait_seconds=1), "7", 0.0
        holder = self.hold_elsewhere()
        began = time.time()
        with self.assertRaises(ticket_issuer.Stuck) as ctx:
            iss.test_slot()
        self.assertLess(time.time() - began, 1 + 3)
        self.assertEqual(ctx.exception.reason, "env")
        self.assertIn("devloop.slot_wait_seconds 1", ctx.exception.text)
        self.assertIn("pid %d" % holder.pid, ctx.exception.text)
        self.assertGreaterEqual(iss.test_waited, 0.9)

    def test_the_issuers_test_run_with_the_slot_free_takes_it(self):
        import ticket_issuer
        iss = object.__new__(ticket_issuer.Issuer)
        iss.cfg, iss.id, iss.test_waited = self.cfg(machine_slots=1, slot_wait_seconds=1), "7", 0.0
        slot = iss.test_slot()
        self.addCleanup(slot.release)
        self.assertTrue(slot.held)

    def test_a_long_wait_of_the_issuers_test_run_is_in_the_tickets_history(self):
        import ticket_issuer
        from core import slots
        iss = object.__new__(ticket_issuer.Issuer)
        iss.cfg, iss.id, iss.test_waited = self.cfg(machine_slots=1, max_test_runs=1, slot_wait_seconds=30), "7", 0.0
        ticket = {"history": []}
        iss.save = lambda mutate, what: mutate(ticket)
        holder = slots.take_test_run(iss.cfg, time.time())
        os.environ[slots.ENV] = "the agent's"
        self.addCleanup(os.environ.pop, slots.ENV, None)
        threading.Timer(1.5, holder.release).start()
        with mock.patch.object(slots, "TELL_AFTER", 0.2):
            iss.test_slot().release()
        self.assertEqual([(h["event"], h.get("why")) for h in ticket["history"]],
                         [("waiting to run tests", "every test place is taken"), ("test run started", None)])

    def test_red_unit_tests_the_worker_could_not_run_make_the_round_free(self):
        import types
        import ticket_issuer
        from core import slots, testrun
        run = os.path.join(self.tmp, "worker-run")
        os.makedirs(run)
        iss = object.__new__(ticket_issuer.Issuer)
        iss.ticket = lambda: {"round": 2}
        iss.strict = lambda label, v: label
        worker = types.SimpleNamespace(role="worker", round_no=2, run_dir=run)
        red = testrun.Verdict(testrun.RED, None, [{"id": "test_web.A.test_b", "status": "fail"}], [])
        for asked, round_no, free in ((None, 2, None), (["test_web"], 2, "agent_env"), (["test_other"], 2, None),
                                      (["test_web"], 1, None)):
            if asked:
                with open(os.path.join(run, slots.NOT_RUN), "w") as fh:
                    json.dump({"since": 1.0, "ids": asked}, fh)
            iss._free, worker.round_no, iss.started_agents = None, round_no, [worker]
            text = iss.unit_red("unit tests", red)
            self.assertEqual(iss._free, free, (asked, round_no))
            self.assertEqual("the round is free" in text, bool(free))

    def test_the_rehearsal_exits_1_naming_the_holder(self):
        import contextlib
        import io
        from core import rehearse
        cfg = self.cfg(machine_slots=1, slot_wait_seconds=1)
        holder = self.hold_elsewhere()
        out = io.StringIO()
        began = time.time()
        with contextlib.redirect_stdout(out):
            rc = rehearse.rehearse(cfg)
        self.assertLess(time.time() - began, 1 + 3)
        self.assertEqual(rc, 1)
        self.assertIn("actl doctor --rehearse: did not start: no machine slot came free", out.getvalue())
        self.assertIn("pid %d" % holder.pid, out.getvalue())


if __name__ == "__main__":
    unittest.main()
