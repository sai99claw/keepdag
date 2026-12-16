"""State-machine audit: gaps between a state change and what the loop does with it. Each class
reproduces one finding with the real pool and real git: a frozen ticket cancelled alone (F1), an
issuer stopped after it moved its target (F2), a claim racing a group move (F6), a dirty main
checkout under --forever (F4), a state change whose page is lost in a crash (F3)."""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import osx  # noqa: E402
from core import pool as pool_mod  # noqa: E402


def put(pool, ticket=None, group=None, why="test"):
    def change(tx):
        if group is not None:
            tx.put_group(group)
        if ticket is not None:
            tx.put_ticket(ticket)
    pool.update(change, "test: %s" % why)


class F1CancelFrozen(LoopCase):
    """A merged ticket's commits are on its group branch: cancelling the ticket alone would leave
    them to land under a cancelled ticket. `tickets cancel N` refuses; the group is cancelled."""

    def merged_in(self, gstate):
        self.add(1)
        git(self.proj, "branch", "int/g1", "main")
        t = dict(self.snap().ticket("1"), state="merged", group="g1", target="int/g1")
        put(self.pool, t, {"id": "g1", "branch": "int/g1", "state": gstate, "members": ["1"],
                           "fix_round": 0, "job": None})

    def test_cancel_of_a_merged_ticket_is_refused_and_points_to_the_group(self):
        for gstate in ("pr", "fixing", "stuck"):
            with self.subTest(group=gstate):
                self.setUp()
                self.merged_in(gstate)
                res = self.run_py("tickets.py", "cancel", "--by", "user", "1", "--why", "no longer needed")
                self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
                self.assertIn("actl tickets cancel g1", res.stderr)
                self.assertEqual(self.state(1), "merged")

    def test_cancel_of_a_landed_ticket_is_refused(self):
        self.add(1)
        put(self.pool, dict(self.snap().ticket("1"), state="landed"))
        res = self.run_py("tickets.py", "cancel", "--by", "user", "1", "--why", "x")
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertIn("feature complete", res.stderr)
        self.assertEqual(self.state(1), "landed")

    def test_board_cancel_of_a_merged_ticket_is_refused(self):
        """The board's cancel button runs ticket_creator --decision cancel: the same rule."""
        self.merged_in("pr")
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "cancel",
                          "--reason", "x")
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertEqual(self.state(1), "merged")

    def test_cancelling_the_stuck_group_still_cancels_its_merged_ticket(self):
        self.merged_in("stuck")
        res = self.run_py("tickets.py", "cancel", "--by", "user", "g1", "--why", "x")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "cancelled")


class F2StoppedAfterIntegrate(LoopCase):
    """An issuer that moved int/g1 to t/1 and was stopped before its 'merged' write: the code is in
    the target, so the ticket is merged, not ready (SIGTERM: release(); SIGKILL: the controller)."""

    def setup_running(self, integrate=True):
        self.add(1)
        git(self.proj, "branch", "int/g1", "main")
        base = git(self.proj, "rev-parse", "int/g1")
        git(self.proj, "checkout", "-q", "-b", "t/1", "int/g1")
        if integrate:
            with open(os.path.join(self.proj, "one.txt"), "w") as fh:
                fh.write("one\n")
            git(self.proj, "add", "one.txt")
            git(self.proj, "commit", "-q", "-m", "ticket 1")
        git(self.proj, "checkout", "-q", "main")
        if integrate:
            git(self.proj, "update-ref", "refs/heads/int/g1", git(self.proj, "rev-parse", "t/1"), base)
        t = dict(self.snap().ticket("1"), state="running", group="g1", target="int/g1", round=1,
                 claimed_at=osx.now(), branch_base={"t/1": base})
        put(self.pool, t, {"id": "g1", "branch": "int/g1", "state": "open", "members": ["1"],
                           "fix_round": 0, "job": None})

    def issuer_interrupted(self):
        import signal
        import ticket_issuer
        from core.config import Config
        for sig in (signal.SIGTERM, signal.SIGINT):     # _outcome ignores them after Interrupted (D-120)
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")

        def go():
            issuer.claim()
            raise ticket_issuer.Interrupted("signal 15")
        issuer.go = go
        with contextlib.redirect_stderr(io.StringIO()):
            return ticket_issuer._go(issuer)

    def controller(self):
        import ticket_controller
        from core.config import Config
        return ticket_controller.Controller(Config(self.proj), self.pool)

    def check_merged(self):
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t.get("run")), ("merged", None), t.get("history"))
        ev = t["history"][-1]
        self.assertEqual((ev.get("event"), ev.get("target")), ("merged", "int/g1"), ev)

    def test_sigterm_after_the_target_moved_records_merged(self):
        self.setup_running()
        self.assertEqual(self.issuer_interrupted(), 4)
        self.check_merged()

    def test_sigterm_before_any_commit_still_goes_back_to_ready(self):
        self.setup_running(integrate=False)
        self.assertEqual(self.issuer_interrupted(), 4)
        self.assertEqual(self.state(1), "ready")

    def test_dead_issuer_after_the_target_moved_records_merged(self):
        self.setup_running()
        self.controller()._release_orphan("1")
        self.check_merged()

    def test_dead_issuer_with_its_code_not_in_the_target_goes_back_to_ready(self):
        self.setup_running()
        git(self.proj, "update-ref", "refs/heads/int/g1", self.snap().ticket("1")["branch_base"]["t/1"])
        self.controller()._release_orphan("1")
        self.assertEqual(self.state(1), "ready")


class F2SaveFailsAfterIntegrate(LoopCase):
    """D-126 re-review item 2: integrate() moved int/g1 to t/1, then the 'merged' write itself
    failed (the pool refused it, e.g. repeated push rejection). The stuck write that follows must
    record merged (the code is in the target); a ticket that is stuck while its code is in the
    target is refused cancel and ready by every path, with the frozen merged ticket's sentences."""

    setup_running = F2StoppedAfterIntegrate.setup_running
    check_merged = F2StoppedAfterIntegrate.check_merged

    def issuer_save_fails(self):
        import ticket_issuer
        from core.config import Config
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        real = self.pool.update

        def update(change, message):
            if message.startswith("#1: merged into"):
                raise pool_mod.PoolError("push rejected 8 times")
            return real(change, message)

        def go():
            issuer.claim()
            issuer.save(lambda x: issuer._merged(x, []), "merged into int/g1")
        issuer.go = go
        with mock.patch.object(self.pool, "update", update), contextlib.redirect_stderr(io.StringIO()):
            return ticket_issuer._go(issuer)

    def test_the_stuck_write_after_a_failed_merged_write_records_merged(self):
        self.setup_running()
        self.assertEqual(self.issuer_save_fails(), 1)
        self.check_merged()
        self.assertEqual([p for p in self.snap().inbox.values() if str(p.get("ref")) == "1"], [])

    def stuck_in_target(self):
        """What an older issuer left: stuck (error) while t/1 is in int/g1."""
        self.setup_running()
        t = dict(self.snap().ticket("1"), state="stuck", run=None,
                 stuck={"reason": "error", "text": "push rejected", "at": osx.now()})
        put(self.pool, t)

    def test_cancel_and_ready_of_a_stuck_ticket_whose_code_is_in_the_target_are_refused(self):
        self.stuck_in_target()
        cancel = pool_mod.frozen_cancel_reason("1", "merged", "g1")
        ready = pool_mod.frozen_reason("1", "merged")
        for args, line in ((("tickets.py", "cancel", "--by", "user", "1", "--why", "x"), "tickets: " + cancel),
                           (("tickets.py", "ready", "--by", "user", "1", "--why", "x"), "tickets: " + ready),
                           (("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "cancel",
                             "--reason", "x"), "ticket_creator: " + cancel),
                           (("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "retry",
                             "--reason", "x"), "ticket_creator: " + ready)):
            with self.subTest(args=args):
                res = self.run_py(*args)
                self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
                self.assertEqual(res.stderr.strip().splitlines()[-1], line)
                self.assertEqual(self.state(1), "stuck")

    def test_user_reset_refuses_it_too(self):
        import ticket_creator
        from core.config import Config, pool_for
        self.stuck_in_target()
        with self.assertRaises(osx.OSFailure) as ctx:     # the pool as the commands open it (its root known)
            ticket_creator.user_reset(pool_for(Config(self.proj)), "1", "cancelled", "x")
        self.assertEqual(str(ctx.exception), pool_mod.frozen_cancel_reason("1", "merged", "g1"))
        self.assertEqual(self.state(1), "stuck")

    def test_a_stuck_ticket_whose_code_is_not_in_the_target_can_still_be_cancelled(self):
        self.stuck_in_target()
        git(self.proj, "update-ref", "refs/heads/int/g1", self.snap().ticket("1")["branch_base"]["t/1"])
        res = self.run_py("tickets.py", "cancel", "--by", "user", "1", "--why", "x")
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        self.assertEqual(self.state(1), "cancelled")


class F6ClaimAfterMove(LoopCase):
    """dispatch reads a snapshot, then claims: an `actl dag move` in between must not leave the
    ticket running in its old group while its new group lists it too."""

    def test_a_move_between_snapshot_and_claim_is_not_claimed(self):
        import ticket_controller
        from controller import dispatch
        from core.config import Config
        self.add(1)
        self.add(2)          # g1 keeps a member after the move, so it stays open
        put(self.pool, dict(self.snap().ticket("2"), group="g1", state="merged", target="int/g1"))
        put(self.pool, dict(self.snap().ticket("1"), group="g1"),
            {"id": "g1", "branch": "int/g1", "state": "open", "members": ["1", "2"], "fix_round": 0, "job": None})
        put(self.pool, None, {"id": "g2", "branch": "int/g2", "state": "open", "members": [], "fix_round": 0,
                              "job": None}, why="g2")
        before = self.snap()                       # what dispatch decided on
        res = self.run_py("dag_edit.py", "move", "1", "--to", "g2", "--reason", "race")
        self.assertEqual(res.returncode, 0, res.stderr)
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        spawned = []
        with mock.patch.object(dispatch.osx, "spawn", lambda argv, **kw: spawned.append(argv) or mock.Mock()):
            c.dispatch(before)
        t = self.snap().ticket("1")
        groups = self.snap().groups
        holders = sorted(gid for gid, g in groups.items() if "1" in (g.get("members") or []))
        self.assertEqual(holders, ["g2"], groups)
        self.assertEqual((t["state"], t["group"]), ("ready", "g2"))
        self.assertEqual(spawned, [])


class F4DirtyMainCheckout(LoopCase):
    """A verified group whose main checkout will not fast-forward: one page however often the
    controller looks (or is restarted), and under --forever the controller goes on (the group
    stays verified and is tried again) instead of exiting."""

    def verified(self):
        self.add(1)
        git(self.proj, "checkout", "-q", "-b", "int/g1")
        with open(os.path.join(self.proj, "README.md"), "w") as fh:
            fh.write("from the group\n")
        git(self.proj, "commit", "-q", "-am", "group change")
        git(self.proj, "checkout", "-q", "main")
        sha = git(self.proj, "rev-parse", "int/g1")
        put(self.pool, dict(self.snap().ticket("1"), state="merged", group="g1", target="int/g1", merged_sha=sha),
            {"id": "g1", "branch": "int/g1", "state": "verified", "verified_sha": sha, "members": ["1"],
             "fix_round": 0, "job": None})
        with open(os.path.join(self.proj, "README.md"), "w") as fh:
            fh.write("a local edit in the main checkout\n")

    def ctl(self, forever):
        import ticket_controller
        from core.config import Config
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = forever
        return c

    def pages(self):
        return [p for p in self.snap().inbox.values() if p.get("ref") == "g1" and p.get("kind") == "decision"]

    def test_forever_skips_the_group_and_pages_once(self):
        from controller.common import Stop
        self.verified()
        for _ in range(3):                         # ticks, and a restarted controller
            c = self.ctl(True)
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    c.land(self.snap().groups["g1"])
            except Stop as exc:
                self.fail("--forever exited on a dirty main checkout: %s" % exc)
        self.assertEqual(self.snap().groups["g1"]["state"], "verified")
        self.assertEqual(len(self.pages()), 1, self.pages())
        self.assertEqual(self.state(1), "merged")

    def test_one_shot_still_stops_with_one_page(self):
        from controller.common import Stop
        self.verified()
        for _ in range(2):
            with self.assertRaises(Stop) as cm:
                self.ctl(False).land(self.snap().groups["g1"])
            self.assertEqual(cm.exception.code, 3)
        self.assertEqual(len(self.pages()), 1, self.pages())

    def test_cleaned_checkout_lands_at_a_later_tick(self):
        self.verified()
        c = self.ctl(True)
        c.start_release = lambda *a, **kw: None
        with contextlib.redirect_stderr(io.StringIO()):
            c.land(self.snap().groups["g1"])
        git(self.proj, "checkout", "--", "README.md")
        c.land(self.snap().groups["g1"])
        self.assertEqual(self.snap().groups["g1"]["state"], "landed")

    def test_controller_stopped_page_is_written_once_per_unread_page(self):
        import ticket_controller
        for _ in range(3):                         # one per restart under launchd / systemd before
            ticket_controller.stopped_page(self.pool, "no main branch in /x")
        rows = [p for p in self.snap().inbox.values() if p.get("ref") == "controller"]
        self.assertEqual(len(rows), 1, rows)

    def test_a_stop_2_leaves_a_page(self):
        import signal
        import ticket_controller
        from controller.common import Stop

        def run(ctl, forever=False):
            raise Stop(2, "no main branch in %s" % self.proj)
        for sig in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))
        with mock.patch.dict(os.environ, {"KEEPDAG_ROOT": self.proj}), \
                mock.patch.object(ticket_controller.Controller, "run", run), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ticket_controller.main(["--forever"]), 2)
        rows = [p for p in self.snap().inbox.values() if p.get("ref") == "controller"]
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("no main branch", rows[0]["text"])


    def test_forever_survives_an_issuer_that_cannot_start(self):
        import ticket_controller
        from controller import dispatch
        from controller.common import Stop
        from core.config import Config
        self.add(1)
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = True

        def spawn(argv, **kw):
            raise osx.OSFailure("cannot fork: resource temporarily unavailable")
        with mock.patch.object(dispatch.osx, "spawn", spawn), contextlib.redirect_stderr(io.StringIO()):
            for _ in range(2):
                try:
                    c.dispatch(self.snap())
                except Stop as exc:
                    self.fail("--forever exited: %s" % exc)
        self.assertEqual(self.state(1), "ready")
        rows = [p for p in self.snap().inbox.values() if p.get("ref") == "controller"]
        self.assertEqual(len(rows), 1, rows)
        c.forever = False
        with mock.patch.object(dispatch.osx, "spawn", spawn), self.assertRaises(Stop):
            c.dispatch(self.snap())


class Crash(BaseException):
    """The process died: raised right after the pool write named by the test."""


class F3PageWithState(LoopCase):
    """A state change that needs the user and its page are one pool commit: a crash right after the
    write that puts the subject in that state must find the page written too (else the subject is
    stuck with nothing to tell anyone, and a --forever controller stays silent)."""

    def ctl(self):
        import ticket_controller
        from core.config import Config
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.start_release = lambda *a, **kw: None
        c.start_fixer = lambda *a, **kw: self.fail("no fixer here")
        return c

    def crash_once(self, reached):
        """Raise Crash right after the first pool write after which reached(snapshot) holds."""
        real = self.pool.update

        def update(change, message):
            out = real(change, message)
            if reached(self.pool.snapshot()):
                raise Crash(message)
            return out
        return mock.patch.object(self.pool, "update", update)

    def run_crashing(self, reached, fn):
        with self.crash_once(reached), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Crash, msg="the state was never reached"):
                fn()

    def unread(self, ref):
        return [p for p in self.snap().inbox.values() if str(p.get("ref")) == str(ref) and not p.get("acked")]

    def group(self, branch=True, **fields):
        self.add(1)
        if branch:
            git(self.proj, "branch", "int/g1", "main")
        put(self.pool, dict(self.snap().ticket("1"), state="merged", group="g1", target="int/g1"),
            dict({"id": "g1", "branch": "int/g1", "state": "pr", "members": ["1"], "fix_round": 0,
                  "job": None}, **fields))

    def gstate(self, snap, key="state"):
        return snap.groups["g1"].get(key)

    def test_issuer_stuck(self):
        import ticket_issuer
        from core.config import Config
        self.add(1)
        put(self.pool, dict(self.snap().ticket("1"), state="running", target="int/g1", claimed_at=osx.now()))
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        issuer.claim()
        self.run_crashing(lambda s: s.ticket("1")["state"] == "stuck",
                          lambda: issuer.stuck("rounds", "three red rounds"))
        rows = self.unread("1")
        self.assertEqual([r["kind"] for r in rows], ["decision"], rows)
        self.assertIn("three red rounds", rows[0]["text"])

    def test_issuer_stuck_when_the_page_decoration_fails(self):
        """D-126 re-review item 3: the stuck write never depends on the page's options or chain line;
        a failure there leaves a plain page in the same commit."""
        import ticket_issuer
        from core.config import Config
        self.add(1)
        put(self.pool, dict(self.snap().ticket("1"), state="running", target="int/g1", group="g1",
                            claimed_at=osx.now()),
            {"id": "g1", "branch": "int/g1", "state": "open", "members": ["1"], "fix_round": 0, "job": None})
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        issuer.claim()

        def broken(*a, **kw):
            raise RuntimeError("options broke")
        for where in ("stuck_ask", "chain"):
            with self.subTest(broken=where):
                put(self.pool, dict(self.snap().ticket("1"), state="running", stuck=None, run=issuer.run_stamp))
                with contextlib.ExitStack() as stack:
                    if where == "stuck_ask":
                        stack.enter_context(mock.patch.object(issuer, "stuck_ask", broken))
                    else:
                        stack.enter_context(mock.patch.object(ticket_issuer.chain, "stuck_holds", broken))
                    stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                    issuer.stuck("rounds", "three red rounds (%s)" % where)
                t = self.snap().ticket("1")
                self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"))
                rows = [r for r in self.unread("1") if where in r["text"]]
                self.assertEqual([r["kind"] for r in rows], ["decision"], self.unread("1"))
                self.assertIn("#1 is stuck (rounds): three red rounds", rows[0]["text"])

    def test_branch_missing(self):
        self.group(branch=False)
        c = self.ctl()
        self.run_crashing(lambda s: self.gstate(s) == "stuck", lambda: c.branch_missing(self.snap().groups["g1"]))
        self.assertEqual(len(self.unread("g1")), 1)

    def test_main_kept_moving(self):
        self.group(fix_round=3)
        c = self.ctl()
        self.run_crashing(lambda s: self.gstate(s) == "stuck", lambda: c.fix_main_moved(self.snap().groups["g1"]))
        self.assertEqual(len(self.unread("g1")), 1)

    def test_main_conflict_without_a_fixer(self):
        from core import phase
        self.group()
        c = self.ctl()
        c.rules = phase.EXPLORE
        self.run_crashing(lambda s: self.gstate(s) == "stuck", lambda: c.fix_main_moved(self.snap().groups["g1"]))
        self.assertEqual(len(self.unread("g1")), 1)

    def regression_out(self, status):
        out = os.path.join(self.tmp, "regression.json")
        osx.write_json(out, {"status": status, "summary": "1 failing", "failures": ["a"],
                             "sha": git(self.proj, "rev-parse", "int/g1")})
        return {"kind": "regression", "out": out}

    def test_red_after_the_last_fix_round(self):
        self.group(fix_round=3)
        c = self.ctl()
        job = self.regression_out("red")
        self.run_crashing(lambda s: self.gstate(s) == "stuck", lambda: c.after_regression("g1", job, 1))
        self.assertEqual(len(self.unread("g1")), 1)

    def test_red_without_a_fixer(self):
        from core import phase
        self.group()
        c = self.ctl()
        c.rules = phase.EXPLORE
        job = self.regression_out("red")
        self.run_crashing(lambda s: self.gstate(s) == "stuck", lambda: c.after_regression("g1", job, 1))
        self.assertEqual(len(self.unread("g1")), 1)

    def test_not_landed_without_a_regression(self):
        from core import phase
        self.group(fix_retry=True)
        c = self.ctl()
        c.rules = phase.EXPLORE
        self.run_crashing(lambda s: self.gstate(s) == "stuck",
                          lambda: c.verify_without_regression(self.snap().groups["g1"], False))
        self.assertEqual(len(self.unread("g1")), 1)

    def test_manual_wait(self):
        self.group(state="verified", verified_sha=git(self.proj, "rev-parse", "main"))
        put(self.pool, dict(self.snap().ticket("1"), verify="manual"))
        c = self.ctl()
        self.run_crashing(lambda s: self.gstate(s) == "stuck", lambda: c.land(self.snap().groups["g1"]))
        self.assertEqual(len(self.unread("g1")), 1)

    def test_ready_member_leaves_a_closed_open_group(self):
        self.add(1)
        self.add(2, deps=[3])        # waits for a ticket that does not exist: it cannot start in g1
        git(self.proj, "branch", "int/g1", "main")
        put(self.pool, dict(self.snap().ticket("1"), state="merged", group="g1", target="int/g1"))
        put(self.pool, dict(self.snap().ticket("2"), group="g1"),
            {"id": "g1", "branch": "int/g1", "state": "open", "members": ["1", "2"], "fix_round": 0, "job": None})
        c = self.ctl()
        self.run_crashing(lambda s: s.ticket("2").get("group") is None, lambda: c.close_open("g1"))
        self.assertEqual(len(self.unread("2")), 1)

    def landed(self):
        self.group(state="landed", landed_sha=git(self.proj, "rev-parse", "main"), release="pending")
        put(self.pool, dict(self.snap().ticket("1"), state="landed"))

    def test_landed_page_after_the_release(self):
        self.landed()
        out = os.path.join(self.tmp, "release.json")
        osx.write_json(out, {"ok": True, "text": "released"})
        c = self.ctl()
        self.run_crashing(lambda s: self.gstate(s, "release") == "ok",
                          lambda: c.after_release("g1", {"kind": "release", "out": out}, 0))
        self.assertEqual([r["kind"] for r in self.unread("g1")], ["landed"])

    def test_failed_release_page(self):
        self.landed()
        out = os.path.join(self.tmp, "release.json")
        osx.write_json(out, {"ok": False, "text": "rc 2: deploy failed"})
        c = self.ctl()
        self.run_crashing(lambda s: self.gstate(s, "release") == "failed",
                          lambda: c.after_release("g1", {"kind": "release", "out": out, "rerun": False}, 2))
        self.assertEqual([r["kind"] for r in self.unread("g1")], ["decision"])

    def test_release_lost(self):
        self.landed()
        c = self.ctl()
        self.run_crashing(lambda s: self.gstate(s, "release") == "failed", lambda: c.release_lost("g1"))
        self.assertEqual([r["kind"] for r in self.unread("g1")], ["decision"])


class F8GroupStates(LoopCase):
    """GROUP_STATES names every state a group is written with; set_group refuses any other."""

    def test_every_state_the_controller_writes_is_listed(self):
        import glob
        import re
        from loop_harness import LOOP
        found = set()
        for path in glob.glob(os.path.join(LOOP, "**", "*.py"), recursive=True):
            with open(path) as fh:
                text = fh.read()
            found |= set(re.findall(r'set_group\([^,()]+, "([a-z]+)"', text))
            found |= set(re.findall(r'_start_job\([^)]*state="([a-z]+)"', text, re.S))
        self.assertTrue({"pr", "stuck", "verified", "cancelled", "fixing"} <= found, found)
        self.assertLessEqual(found | {"open", "landed"}, set(pool_mod.GROUP_STATES))

    def test_no_group_state_is_written_past_the_check(self):
        """D-126 re-review: every write of a group's state goes through pool.set_group_state (the
        GROUP_STATES check); a direct `g["state"] = ...` (also in a tuple assignment) on a group
        (a name g / grp / og / group, or `<x>.groups[...]`) anywhere else is a finding."""
        import ast
        import glob
        from loop_harness import LOOP
        names = {"g", "grp", "og", "group", "gr"}

        def is_group(node):
            if isinstance(node, ast.Name):
                return node.id in names
            if isinstance(node, ast.Subscript):
                inner = node.value
                return (isinstance(inner, ast.Attribute) and inner.attr == "groups") or \
                    (isinstance(inner, ast.Name) and inner.id == "groups")
            return False

        def state_writes(target):
            if isinstance(target, (ast.Tuple, ast.List)):
                for elt in target.elts:
                    yield from state_writes(elt)
            elif isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant) \
                    and target.slice.value == "state" and is_group(target.value):
                yield target
        found = []
        for path in glob.glob(os.path.join(LOOP, "**", "*.py"), recursive=True):
            with open(path) as fh:
                tree = ast.parse(fh.read())
            allowed = set()
            for fn in ast.walk(tree):
                if isinstance(fn, ast.FunctionDef) and fn.name == "set_group_state":
                    allowed |= {id(n) for n in ast.walk(fn)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        for hit in state_writes(target):
                            if id(hit) not in allowed:
                                found.append("%s:%d" % (os.path.relpath(path, LOOP), node.lineno))
        self.assertEqual(found, [])

    def test_set_group_state_refuses_an_unknown_state(self):
        g = {"id": "g1", "state": "pr"}
        with self.assertRaises(ValueError):
            pool_mod.set_group_state(g, "verfied")
        self.assertEqual(pool_mod.set_group_state(g, "verified")["state"], "verified")

    def test_set_group_refuses_an_unknown_state(self):
        import ticket_controller
        from core.config import Config
        put(self.pool, None, {"id": "g1", "branch": "int/g1", "state": "pr", "members": [], "fix_round": 0,
                              "job": None})
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        with self.assertRaises(ValueError):
            c.set_group("g1", "verfied", "a typo")
        self.assertEqual(self.snap().groups["g1"]["state"], "pr")


if __name__ == "__main__":
    unittest.main()
