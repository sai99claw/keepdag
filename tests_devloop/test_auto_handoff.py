"""An issuer hands its ticket off instead of a long wait on a parked chain (#179)"""

import calendar
import inspect
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HERE, LOOP, LoopCase, git  # noqa: E402
from core import osx  # noqa: E402


class T179Acceptance(LoopCase):
    """#179 acceptance items 1-5 and 7. Expected values come from the ticket's acceptance text."""

    FMT = "%Y-%m-%dT%H:%M:%SZ"
    LOGIN_PART = "agy.sh needs a login (actl tickets login-ok agy.sh)"
    PAGE_TAIL = "\nit starts again by itself when one of them is free"

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            os.environ.pop(name, None)
            self.env.pop(name, None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.cool = os.environ["KEEPDAG_COOLDOWN_FILE"]
        # an issuer the old code leaves waiting on a park resumes and ends
        self.addCleanup(lambda: osx.write_json(self.cool, {"version": 1, "commands": {}}))

    # ---------------------------------------------------------------- helpers

    def stamp(self, at):
        return time.strftime(self.FMT, time.gmtime(at))

    def write_cool(self, commands):
        osx.write_json(self.cool, {"version": 1, "commands": commands})

    def login_rec(self):
        return {"state": "needs_login", "since": self.stamp(time.time()), "text": "x", "project": "p",
                "role": "worker"}

    def quota_rec(self, until):
        return {"state": "quota", "until": until, "since": self.stamp(time.time()),
                "text": "usage limit reached", "project": "p", "role": "worker"}

    def script(self, body):
        d = os.path.join(self.tmp, "bin")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "agy.sh")
        with open(path, "w") as fh:
            fh.write(body)
        os.chmod(path, 0o755)
        return path

    def agents_cfg(self):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            return json.load(fh)["devloop"]["agents"]

    def chain(self, path, **devloop):
        self.config(agents=dict(self.agents_cfg(), worker=[[path, "--model", "m"]], worker_simple=[[path, "--model", "m"]]), **devloop)

    def fake_chain(self):
        self.chain(self.script("#!/bin/sh\nexec python3 %s\n" % os.path.join(HERE, "fake_agent.py")))

    def assert_new_names(self):
        from core import agents
        self.assertTrue(hasattr(agents, "LongWait"), "agents.LongWait does not exist")
        self.assertIn("handoff_after", inspect.signature(agents.start).parameters,
                      "agents.start takes no handoff_after")

    def running_ticket(self):
        self.add(1, state="running", target="int/g1", group="g1", needs_verifier=False)

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "base": git(self.proj, "rev-parse", "main"),
                          "state": "open", "alone": False, "members": ["1"], "fix_round": 0, "job": None,
                          "created": osx.now()})
        self.pool.update(change, "test: group")
        git(self.proj, "branch", "int/g1", "main")

    def start_issuer(self, env=None):
        out = open(os.path.join(self.tmp, "issuer.out"), "w")
        err = open(os.path.join(self.tmp, "issuer.err"), "w")
        self.addCleanup(out.close)
        self.addCleanup(err.close)
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", "1",
                                 "--target", "int/g1"], cwd=self.proj, env=env or self.env,
                                stdout=out, stderr=err, text=True)

        def stop():
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(60)
                except subprocess.TimeoutExpired:
                    pass
        self.addCleanup(stop)
        return proc

    def issuer_err(self):
        with open(os.path.join(self.tmp, "issuer.err")) as fh:
            return fh.read()[-2000:]

    def wait_exit(self, proc, seconds):
        try:
            return proc.wait(seconds)
        except subprocess.TimeoutExpired:
            self.fail("the issuer did not exit within %d s; ticket: %s" % (seconds, self.snap().ticket("1")))

    def env_pages(self, ref):
        return [r for r in self.snap().inbox.values() if r.get("kind") == "env" and str(r.get("ref")) == ref]

    def events(self, t, name):
        return [h for h in t.get("history") or [] if h.get("event") == name]

    def worker_rows(self, t):
        return [c for c in t.get("cost") or [] if c.get("role") in ("worker", "worker_simple")]

    def assert_handed(self, t, reason, until, began):
        """Items 3: ready, round not counted, the note, one auto 'handed off' event, the parked mark."""
        self.assertEqual((t["state"], t.get("run"), int(t.get("round") or 0)), ("ready", None, 0), t)
        self.assertNotIn("waiting", t)
        self.assertNotIn("handoff", t)
        ev = self.events(t, "handed off")
        self.assertEqual(len(ev), 1, t.get("history"))
        self.assertIs(ev[0].get("auto"), True, ev[0])
        self.assertNotIn("by", ev[0])
        self.assertEqual(ev[0].get("reason"), reason)
        self.assertEqual(ev[0].get("round"), 1)
        fb = t.get("feedback") or []
        self.assertTrue(fb and fb[-1].startswith("round 1: handed off: "), fb)
        self.assertIn(reason, fb[-1])
        mark = t.get("parked")
        self.assertIsInstance(mark, dict, t)
        # `commands` (the parked commands) lets `tickets login-ok` close this ticket's env page
        self.assertEqual(set(mark), {"role", "since", "until", "text", "commands"}, mark)
        self.assertTrue(mark["commands"] and all(isinstance(c, str) for c in mark["commands"]), mark)
        self.assertEqual((mark["role"], mark["until"], mark["text"]), ("worker_simple", until, reason), mark)
        self.assertTrue(began <= mark["since"] <= osx.now(), mark["since"])

    def run_finish(self, p):
        """finish() in a daemon thread: ('raised', exc) or ('returned', hand) or None if still running."""
        box = {}

        def go():
            try:
                box["out"] = ("returned", p.finish())
            except BaseException as exc:  # noqa: BLE001 - the case looks at what came out
                box["out"] = ("raised", exc)
        th = threading.Thread(target=go, daemon=True)
        th.start()
        return th, box

    def start_agent(self, hook, **kw):
        from core import agents
        from core.config import Config
        path = self.script('#!/bin/sh\ncat >/dev/null\necho \'{"kind": "done"}\' > "$DEVLOOP_RESULT"\n')
        self.chain(path)
        self._runs = getattr(self, "_runs", 0) + 1
        run_dir = os.path.join(self.tmp, "run-%d" % self._runs)
        return agents.start(Config(self.proj), "worker", "go", self.proj, run_dir, 30,
                            on_quota=hook, **kw)

    # ---------------------------------------------------------------- item 1

    def test_item1_default_and_validation(self):
        from core.config import Config
        self.assertEqual(getattr(Config(self.proj), "handoff_wait_minutes", None), 30)
        for bad in (0, -1, "30", True):
            self.config(handoff_wait_minutes=bad)
            res = self.run_py("ticket_controller.py", timeout=120)
            self.assertEqual(res.returncode, 2, "%r: %s" % (bad, res.stderr[-1000:]))
            self.assertIn("devloop.handoff_wait_minutes", res.stderr, repr(bad))
            with self.assertRaises(osx.OSFailure) as cm:
                Config(self.proj)
            self.assertIn("devloop.handoff_wait_minutes", str(cm.exception))
        for good in (None, 45, 0.5):
            self.config(handoff_wait_minutes=good)
            self.assertEqual(Config(self.proj).handoff_wait_minutes, good)
        self.config(handoff_wait_minutes=None)
        res = self.run_py("ticket_controller.py", timeout=120)
        self.assertEqual(res.returncode, 0, res.stderr[-1000:])

    # ---------------------------------------------------------------- item 2

    def test_item2a_a_login_park_raises_long_wait_and_without_handoff_after_waits(self):
        self.assert_new_names()
        from core import agents
        self.write_cool({"agy.sh": self.login_rec()})
        calls = []
        p = self.start_agent(lambda phase, **kw: calls.append(phase), handoff_after=60)
        th, box = self.run_finish(p)
        th.join(5)
        self.assertFalse(th.is_alive(), "finish() still waits after 5 s; hook calls: %s" % calls)
        kind, exc = box["out"]
        self.assertEqual(kind, "raised", exc)
        self.assertIsInstance(exc, agents.LongWait)
        self.assertIsNone(exc.row)
        self.assertIsNone(exc.until)
        self.assertEqual(exc.role, "worker")
        self.assertEqual(exc.parked, [{"command": "agy.sh", "state": "needs_login", "until": None}])
        self.assertNotIn("wait", calls)
        self.assertIsNone(p.stop())
        # the same park without handoff_after waits as before
        calls2 = []
        seen = threading.Event()

        def hook(phase, **kw):
            calls2.append(phase)
            if phase == "wait":
                seen.set()
        p2 = self.start_agent(hook)
        th2, box2 = self.run_finish(p2)
        self.assertTrue(seen.wait(10), "no 'wait' without handoff_after: %s" % box2)
        self.assertTrue(th2.is_alive())
        self.write_cool({})
        th2.join(30)
        self.assertFalse(th2.is_alive(), "finish() did not resume after the record went")
        self.assertEqual(box2["out"][0], "returned", box2["out"])
        self.assertEqual(box2["out"][1].cost["outcome"], "done")

    def test_item2b_a_far_quota_reset_raises_with_its_until(self):
        self.assert_new_names()
        from core import agents
        until = self.stamp(time.time() + 600)
        self.write_cool({"agy.sh m": self.quota_rec(until)})
        calls = []
        p = self.start_agent(lambda phase, **kw: calls.append(phase), handoff_after=60)
        th, box = self.run_finish(p)
        th.join(5)
        self.assertFalse(th.is_alive(), "finish() still waits after 5 s")
        kind, exc = box["out"]
        self.assertEqual(kind, "raised", exc)
        self.assertIsInstance(exc, agents.LongWait)
        self.assertEqual(exc.until, calendar.timegm(time.strptime(until, self.FMT)))
        self.assertEqual(exc.parked, [{"command": "agy.sh m", "state": "quota", "until": until}])
        self.assertIsNone(exc.row)
        self.assertNotIn("wait", calls)
        self.assertIsNone(p.stop())

    def test_item2c_a_near_quota_reset_waits_as_before(self):
        self.assert_new_names()
        until = time.time() + 8
        self.write_cool({"agy.sh m": self.quota_rec(self.stamp(until))})
        calls = []
        p = self.start_agent(lambda phase, **kw: calls.append(phase), handoff_after=60)
        th, box = self.run_finish(p)
        th.join(40)
        self.assertFalse(th.is_alive(), "finish() did not return after the reset")
        self.assertEqual(box["out"][0], "returned", box["out"])
        self.assertIn("wait", calls)
        self.assertGreaterEqual(time.time(), int(until) - 0.5)
        self.assertEqual(box["out"][1].cost["outcome"], "done")

    # ---------------------------------------------------------------- items 3, 4 (issuer)

    def test_items3_4_a_login_park_hands_off_with_mark_and_page(self):
        self.assert_new_names()
        self.write_cool({"agy.sh": self.login_rec()})
        self.fake_chain()
        self.running_ticket()
        began = osx.now()
        proc = self.start_issuer()
        self.assertEqual(self.wait_exit(proc, 30), 4, self.issuer_err())
        reason = "every worker_simple command is parked: " + self.LOGIN_PART
        t = self.snap().ticket("1")
        self.assert_handed(t, reason, None, began)
        self.assertEqual(self.worker_rows(t), [], t.get("cost"))
        pages = self.env_pages("parked-worker_simple")
        self.assertEqual(len(pages), 1, pages)
        self.assertEqual(pages[0]["text"], "#1 was handed off: " + reason + self.PAGE_TAIL)

    def test_issue99_parked_pages_are_once_per_chain(self):
        import ticket_issuer
        from core import agents
        issuer = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        issuer.pool = self.pool
        issuer.hand_off = lambda *args, **kwargs: None
        parked = [{"command": "agy.sh", "state": "needs_login", "until": None}]
        for ident in range(1, 7):
            issuer.id = str(ident)
            issuer.long_wait_off(agents.LongWait(None, None, parked, "worker_simple"), [])
        issuer.id = "7"
        issuer.long_wait_off(agents.LongWait(None, None, parked, "verifier"), [])
        self.assertEqual(len(self.env_pages("parked-worker_simple")), 1)
        self.assertEqual(len(self.env_pages("parked-verifier")), 1)

    def test_issue99_a_hand_in_closes_its_chain_page(self):
        from core import agents
        from core.config import Config
        page = self.pool.report("env", "parked-worker_simple", "parked")
        pending = agents.Pending.__new__(agents.Pending)
        pending.cfg = Config(self.proj)
        pending.chain_role = "worker_simple"
        pending.role = "worker"
        pending.ticket = "1"
        pending.chain_argv = ["agy.sh", "--model", "m"]
        pending._close_pages()
        self.assertIs(self.snap().inbox[page].get("acked"), True)

    def test_item3_the_row_of_a_run_that_hit_the_login_is_added_once(self):
        self.assert_new_names()
        self.write_cool({})
        self.fake_chain()
        self.running_ticket()
        self.plan(worker={"1": ["quota"]})
        began = osx.now()
        proc = self.start_issuer(dict(self.env, FAKE_QUOTA_TEXT="Error: Not logged in. Please run /login"))
        self.assertEqual(self.wait_exit(proc, 30), 4, self.issuer_err())
        t = self.snap().ticket("1")
        self.assert_handed(t, "every worker_simple command is parked: " + self.LOGIN_PART, None, began)
        self.assertEqual(len(t.get("cost") or []), 1, t.get("cost"))
        self.assertEqual([c.get("outcome") for c in self.worker_rows(t)], ["needs login"], t.get("cost"))
        # F-13: this run parked agy.sh and wrote the one login page (agents._park_login), which closes by
        # itself once the account works: no second env page with the ticket's ref
        self.assertEqual(self.env_pages("1"), [])
        self.assertEqual([p.get("acked") for p in self.env_pages("login-agy.sh")], [False])

    def test_items3_4_a_far_quota_reset_hands_off_without_a_page(self):
        self.assert_new_names()
        until = self.stamp(time.time() + 7200)
        self.write_cool({"agy.sh m": self.quota_rec(until)})
        self.fake_chain()
        self.running_ticket()
        began = osx.now()
        proc = self.start_issuer()
        self.assertEqual(self.wait_exit(proc, 30), 4, self.issuer_err())
        t = self.snap().ticket("1")
        self.assert_handed(t, "every worker_simple command is parked: agy.sh m until %s" % until, until, began)
        self.assertEqual(self.worker_rows(t), [], t.get("cost"))
        self.assertEqual(self.env_pages("1"), [])
        self.assertEqual(self.env_pages("parked-worker_simple"), [])

    def test_item3_a_near_quota_reset_waits(self):
        self.assert_new_names()
        self.write_cool({"agy.sh m": self.quota_rec(self.stamp(time.time() + 600))})
        self.fake_chain()
        self.running_ticket()
        proc = self.start_issuer()
        end = time.time() + 30
        t = {}
        while time.time() < end and proc.poll() is None:
            t = self.snap().ticket("1")
            if t.get("waiting"):
                break
            time.sleep(0.2)
        self.assertTrue(t.get("waiting"), "no waiting mark; issuer: %s" % self.issuer_err())
        time.sleep(5)
        self.assertIsNone(proc.poll(), "the issuer ended within 5 s: %s" % self.issuer_err())
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "running")
        self.assertEqual(self.events(t, "handed off"), [])
        self.assertNotIn("parked", t)
        proc.send_signal(signal.SIGTERM)
        self.wait_exit(proc, 60)

    # ---------------------------------------------------------------- item 5

    def test_item5_end_to_end_handoff_then_login_ok_lands(self):
        self.assert_new_names()
        self.write_cool({"agy.sh": self.login_rec()})
        self.fake_chain()
        self.add(1, needs_verifier=False)
        try:
            res = self.run_py("ticket_controller.py", timeout=120)
        except subprocess.TimeoutExpired:
            self.fail("the first controller run did not end within 120 s")
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "ready", t.get("history"))
        self.assertIsInstance(t.get("parked"), dict, t)
        self.assertEqual(t["parked"]["role"], "worker_simple")
        self.assertNotIn("waiting", t)
        self.assertEqual(self.worker_rows(t), [], t.get("cost"))
        pages = [(n, r) for n, r in self.snap().inbox.items()
                 if r.get("kind") == "env" and str(r.get("ref")) == "parked-worker_simple"]
        self.assertEqual(len(pages), 1, pages)
        name, page = pages[0]
        self.assertEqual(page["text"], "#1 was handed off: every worker_simple command is parked: agy.sh needs a "
                                       "login (actl tickets login-ok agy.sh)\nit starts again by itself when one "
                                       "of them is free")
        self.assertFalse(page.get("acked"))
        res = self.run_py("tickets.py", "login-ok", "agy.sh", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        try:
            res = self.run_py("ticket_controller.py", timeout=120)
        except subprocess.TimeoutExpired:
            self.fail("the second controller run did not end within 120 s")
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        self.assertEqual(self.state(1), "landed")
        row = self.snap().inbox[name]
        self.assertIs(row.get("acked"), True, row)
        # login-ok closes the env pages of the tickets that waited on that command
        self.assertEqual(row.get("acked_by"), "tickets login-ok")

    # ---------------------------------------------------------------- item 7


class HeldParts(LoopCase):
    """cooldown.record_key / held_part for each record state."""

    def test_record_key_and_part(self):
        from core import cooldown
        argv = ["/x/claude", "--model", "opus"]
        self.assertEqual(cooldown.record_key(argv, {"state": "needs_login"}), "claude")
        self.assertEqual(cooldown.record_key(argv, {"state": "quota"}), "claude opus")
        self.assertEqual(cooldown.record_key(argv, {"state": "no_credit"}), "/x/claude --model opus")
        self.assertEqual(cooldown.held_part(argv, {"state": "quota", "until": "2026-01-01T00:00:00Z"}),
                         "claude opus until 2026-01-01T00:00:00Z")
        self.assertEqual(cooldown.held_part(argv, {"state": "needs_login"}),
                         "claude needs a login (actl tickets login-ok claude)")
        self.assertEqual(cooldown.held_part(argv, {"state": "no_credit", "until": "2026-01-01T00:00:00Z"}),
                         "/x/claude --model opus has no credit, re-checked after 2026-01-01T00:00:00Z "
                         "(actl tickets login-ok '/x/claude --model opus')")


if __name__ == "__main__":
    unittest.main()
