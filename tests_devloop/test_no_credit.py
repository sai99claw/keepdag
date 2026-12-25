"""#32 / #33: a credit balance that is too low is its own state, no_credit.

#32: a wrapper that tries several members printed each member's last line; one member's credit
line parked the wrapper path machine-wide as needs_human and the other members' resets were
ignored. #33: no_credit parks only the command (or member) that said it, is re-checked after
devloop.no_credit_recheck_hours, sends one page and never hands a ticket off."""

import contextlib
import io
import json
import os
import sys
import threading
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402
from core import agents, cooldown, osx  # noqa: E402
from core.config import Config  # noqa: E402

FMT = "%Y-%m-%dT%H:%M:%SZ"
CODEX = "codex:c1: You've hit your usage limit. Upgrade to Pro or try again at 3:21 PM."
AGY_FAR = "agy:a1: Error: usage limit reached. Resets in 100h16m56s"
AGY_NEAR = "agy:a2: Error: usage limit reached. Resets in 5h0m0s"
CREDIT = "claude-api:opus: Credit balance is too low"
MEMBER = "claude-api:opus"
M = ["--model", "m"]   # D-113: every configured command names its model


def stamp(at):
    return time.strftime(FMT, time.gmtime(at))


def iso(at, fmt="%Y-%m-%dT%H:%M:%S+00:00"):
    """A probe row's measured_at / resets_at for epoch `at` (#90: ISO 8601 with an offset)."""
    return time.strftime(fmt, time.gmtime(at))


class Units(LoopCase):
    def test_member_of(self):
        self.assertEqual(agents.member_of(CREDIT), MEMBER)
        self.assertEqual(agents.member_of("[agy:a1] usage limit"), "agy:a1")
        self.assertEqual(agents.member_of("codex:c1 | try again"), "codex:c1")
        self.assertEqual(agents.member_of("agy:jp:hydrogen: usage limit reached"), "agy:jp:hydrogen")   # #53
        for line in ("Error: Credit balance is too low", "Credit balance is too low", "12:30 pm resets",
                     "https://x.example/y: down", ""):
            self.assertIsNone(agents.member_of(line), line)

    def test_reset_of_takes_the_earliest_member_reset(self):
        at = time.time()
        text = "\n".join([CODEX, AGY_FAR, AGY_NEAR, CREDIT])
        want = min(agents.quota_reset(CODEX, at), at + 5 * 3600, at + 100 * 3600 + 16 * 60)
        self.assertEqual(agents.reset_of(text, at), want)
        # with no member lines it is quota_reset (the last match wins, as before)
        self.assertEqual(agents.reset_of("resets in 2h\nresets in 1h", at), at + 3600)
        self.assertIsNone(agents.reset_of(CREDIT, at))

    def test_credit_reports_and_without_credit(self):
        text = "\n".join([CODEX, CREDIT, CREDIT, "Credit balance is too low"])
        self.assertEqual(agents.credit_reports(text), [(MEMBER, CREDIT), (None, "Credit balance is too low")])
        self.assertEqual(agents.without_credit((text, 5)), (CODEX, 5))

    def test_credit_key_is_the_whole_command_without_effort(self):
        self.assertEqual(cooldown.credit_key(["/w/rotate.sh", "worker", "--effort", "high"]), "/w/rotate.sh worker")
        self.assertEqual(cooldown.credit_key(["/w/rotate.sh", "verifier"]), "/w/rotate.sh verifier")

    def test_signs_and_part(self):
        self.assertEqual(agents.CREDIT_SIGNS, ("credit balance is too low", "credit balance too low"))
        self.assertFalse(hasattr(agents, "HUMAN_SIGNS"))
        self.assertEqual(cooldown.part("/w/x a", "no_credit", "2026-01-01T00:00:00Z"),
                         "/w/x a has no credit, re-checked after 2026-01-01T00:00:00Z (actl tickets login-ok '/w/x a')")

    def test_config_key(self):
        self.assertEqual(Config(self.proj).no_credit_recheck_hours, 6)
        self.config(no_credit_recheck_hours=0.5)
        self.assertEqual(Config(self.proj).no_credit_recheck_hours, 0.5)
        for bad in (0, -1, None, True, "6"):
            self.config(no_credit_recheck_hours=bad)
            with self.assertRaises(osx.OSFailure):
                Config(self.proj)


class Wrapper(LoopCase):
    fill_models = False     # each command names "--model m" itself (D-113): M below

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            os.environ.pop(k, None)
            self.env.pop(k, None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.cool = os.environ["KEEPDAG_COOLDOWN_FILE"]
        self.done = self.exe("done", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])

    def exe(self, name, lines):
        path = os.path.join(self.tmp, "bin", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        count = path + ".count"
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\ncat >/dev/null\nn=$(cat %s 2>/dev/null || echo 0); echo $((n+1)) > %s\n%s\n"
                     % (count, count, "\n".join(lines)))
        os.chmod(path, 0o755)
        return path

    def wrapper(self, name, said):
        """A multi-member wrapper: prints each member's last line, writes no hand-in, exits 1."""
        out = os.path.join(self.tmp, name + ".said")
        with open(out, "w") as fh:
            fh.write("\n".join(said) + "\n")
        return self.exe(name, ["cat %s" % out, "exit 1"])

    def runs(self, path):
        try:
            with open(path + ".count") as fh:
                return int(fh.read())
        except FileNotFoundError:
            return 0

    def records(self):
        return cooldown.records()

    def chain(self, role, *argvs, **devloop):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            chains = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(chains, **{role: [list(a) + M for a in argvs]}), **devloop)

    def go(self, *argvs, name="run", **devloop):
        self.chain("worker", *argvs, **devloop)
        return agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, name), 30).finish()

    def pages(self, ref):
        return [r for r in self.snap().inbox.values() if r.get("kind") == "env" and r.get("ref") == ref]

    def test_a_folder_used_again_does_not_blame_this_command_for_an_earlier_runs_error(self):
        run = os.path.join(self.tmp, "run")
        os.makedirs(run)
        old = json.dumps({"type": "result", "is_error": True, "result": "Credit balance is too low"}) + "\n"
        with open(os.path.join(run, "agent-1.log"), "w") as fh:
            fh.write(old)
        w = self.wrapper("solo.sh", ["You've hit your usage limit, resets in 2h"])
        hand = self.go([w], [self.done])
        self.assertEqual((hand.kind, hand.cost["fell_back_from"][0]["outcome"]), ("done", "out of quota"))
        self.assertEqual((cooldown.credit_names(), self.pages("credit-solo.sh m")), ([], []))
        with open(os.path.join(run, "agent-1.log")) as fh:
            self.assertEqual(fh.read(), old, "the earlier run's log stays as it was")

    # ---------------------------------------------------------------- #32

    def test_32_mixed_lines_are_quota_with_the_earliest_reset_and_park_only_the_member(self):
        w = self.wrapper("rotate.sh", [CODEX, AGY_FAR, AGY_NEAR, CREDIT])
        began = time.time()
        hand = self.go([w, "worker"], [self.done])
        self.assertEqual(hand.kind, "done")
        self.assertEqual(hand.cost["fell_back_from"][0]["outcome"], "out of quota")
        recs = self.records()
        at = os.path.getmtime(os.path.join(self.tmp, "run", "agent-1.log"))
        reset = min(agents.quota_reset(CODEX, at), at + 5 * 3600)
        self.assertEqual(recs["rotate.sh m"]["state"], "quota")
        until = cooldown.epoch(recs["rotate.sh m"]["until"])     # quota_wait: at least 60 s, also when 3:21 PM just passed
        self.assertGreaterEqual(until, max(reset, at) + 60 - 2)
        self.assertLessEqual(until, max(reset, time.time()) + 60 + 2)
        member = recs[MEMBER]
        self.assertEqual((member["state"], member["until"], member["member"], member["text"]),
                         ("no_credit", None, MEMBER, CREDIT))
        # nothing else is no_credit: no record under the wrapper's path or command
        self.assertEqual(cooldown.credit_names(), [MEMBER])
        for argv in ([w, "worker"], [w, "verifier"], ["/elsewhere/rotate.sh", "worker"]):
            rec = cooldown.blocking(argv, began)
            self.assertNotEqual((rec or {}).get("state"), "no_credit", argv)
        # one page that names the member, not one per attempt
        osx.write_json(self.cool, {"version": 1, "commands": {MEMBER: member}})
        self.go([w, "worker"], [self.done], name="run2")
        got = self.pages("credit-" + MEMBER)
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["text"].startswith("%s (a member of %s worker --model m) has no credit\n%s\n" % (MEMBER, w, CREDIT)),
                        got[0]["text"])
        self.assertEqual(self.runs(self.done), 2)

    # ---------------------------------------------------------------- #33

    def test_33_credit_only_parks_exactly_that_command_until_the_recheck(self):
        w = self.wrapper("rotate.sh", [CREDIT])
        began = time.time()
        hand = self.go([w, "worker"], [self.done], no_credit_recheck_hours=1)
        self.assertEqual(hand.kind, "done")
        self.assertEqual(hand.cost["fell_back_from"][0]["outcome"], "no credit")
        rec = self.records()["%s worker --model m" % w]
        self.assertEqual((rec["state"], rec["member"], rec["command"]), ("no_credit", MEMBER, w))
        self.assertAlmostEqual(cooldown.epoch(rec["until"]), began + 3600, delta=5)
        self.assertEqual(cooldown.blocking([w, "worker", "--effort", "low"] + M, time.time())["state"], "no_credit")
        self.assertIsNone(cooldown.blocking([w, "verifier"] + M, time.time()))
        self.assertIsNone(cooldown.blocking([os.path.join(self.tmp, "rotate.sh"), "worker"] + M, time.time()))
        # the next start skips it without running it, and sends no second page
        hand = self.go([w, "worker"], [self.done], name="run2", no_credit_recheck_hours=1)
        self.assertEqual(self.runs(w), 1)
        self.assertEqual(hand.cost["fell_back_from"][0]["outcome"], "no credit")
        self.assertEqual(hand.cost["fell_back_from"][0]["until"], rec["until"])
        self.assertEqual(len(self.pages("credit-" + MEMBER)), 1)
        # after the re-check it is tried again; failing again moves until on, still one page
        recs = self.records()
        recs["%s worker --model m" % w]["until"] = stamp(time.time() - 1)
        osx.write_json(self.cool, {"version": 1, "commands": recs})
        self.go([w, "worker"], [self.done], name="run3", no_credit_recheck_hours=1)
        self.assertEqual(self.runs(w), 2)
        self.assertGreater(cooldown.epoch(self.records()["%s worker --model m" % w]["until"]), time.time() + 3000)
        self.assertEqual(len(self.pages("credit-" + MEMBER)), 1)

    def test_33_a_plain_cli_pages_by_its_name_and_a_hand_in_clears_it(self):
        bad = self.wrapper("acct1", ["Credit balance is too low"])
        self.go([bad], [self.done])
        self.assertEqual(self.records()[bad + " --model m"]["member"], None)
        self.assertEqual(len(self.pages("credit-acct1")), 1)
        self.assertTrue(self.pages("credit-acct1")[0]["text"].startswith("%s --model m has no credit\n" % bad))
        recs = self.records()
        recs[bad + " --model m"]["until"] = stamp(time.time() - 1)
        osx.write_json(self.cool, {"version": 1, "commands": recs})
        good = self.exe("acct1", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])   # topped up
        self.assertEqual(good, bad)
        hand = self.go([good], name="run2")
        self.assertEqual(hand.kind, "done")
        self.assertNotIn(bad + " --model m", self.records())

    def test_33_a_chain_parked_by_no_credit_waits_and_is_not_handed_off(self):
        w = self.wrapper("rotate.sh", [CREDIT])
        cooldown.record_credit([w] + M, CREDIT, "p", "worker", until=time.time() + 3600, member=MEMBER)
        self.chain("worker", [w], poll_seconds=1)
        calls, out = [], {}

        def hook(phase, row=None, until=None, text=None):
            calls.append((phase, until, text))

        def go():
            try:
                out["hand"] = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run"),
                                           30, on_quota=hook, handoff_after=60).finish()
            except Exception as exc:
                out["error"] = exc
        th = threading.Thread(target=go, daemon=True)
        th.start()
        deadline = time.time() + 10
        while not calls and time.time() < deadline and th.is_alive():
            time.sleep(0.05)
        self.assertNotIn("error", out)
        self.assertTrue(calls, "no wait was handed to on_quota")
        phase, until, text = calls[0]
        self.assertEqual(phase, "wait")
        self.assertEqual(stamp(until), self.records()[w + " --model m"]["until"])
        self.assertIn("%s --model m has no credit" % w, text)
        # topping up and login-ok brings it back
        os.unlink(w)
        self.exe("rotate.sh", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        res = self.run_py("tickets.py", "login-ok", "rotate.sh")
        self.assertEqual(res.returncode, 0, res.stderr)
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertEqual(out["hand"].kind, "done")

    def test_33_login_ok_by_member_clears_and_acks_its_page(self):
        w = self.wrapper("rotate.sh", [CODEX, CREDIT])
        self.go([w, "worker"], [self.done])
        self.assertEqual(len(self.pages("credit-" + MEMBER)), 1)
        res = self.run_py("tickets.py", "login-ok", "other")
        self.assertEqual(res.returncode, 2)
        self.assertIn("not waiting for a login or credit (waiting for a login: none; no credit: %s)" % MEMBER,
                      res.stderr)
        res = self.run_py("tickets.py", "login-ok", MEMBER)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(cooldown.credit_names(), [])
        self.assertTrue(all(p.get("acked") for p in self.pages("credit-" + MEMBER)))

    def test_login_ok_acks_the_env_pages_of_tickets_parked_on_that_command(self):
        # review item 21: the issuer's 'handed off ... parked' env page goes with login-ok
        osx.write_json(self.cool, {"version": 1, "commands": {"agy.sh": {"state": "needs_login",
                                                                          "since": stamp(time.time())}}})
        park = {"role": "worker", "since": stamp(time.time()), "until": None,
                "text": "every worker command is parked: agy.sh needs a login (actl tickets login-ok agy.sh)"}
        self.add(1, parked=dict(park, commands=["agy.sh"]))
        self.add(2, parked=dict(park, commands=["other.sh"], text="other.sh needs a login"))
        self.add(3, parked=park)                       # an older mark without commands: by its text
        for ident in ("1", "2", "3"):
            self.pool.report("env", ident, "#%s was handed off: parked" % ident)
        res = self.run_py("tickets.py", "login-ok", "agy.sh")
        self.assertEqual(res.returncode, 0, res.stderr)
        acked = {i: all(p.get("acked") for p in self.pages(i)) for i in ("1", "2", "3")}
        self.assertEqual(acked, {"1": True, "2": False, "3": True})
        self.assertEqual({p.get("acked_by") for i in ("1", "3") for p in self.pages(i)}, {"tickets login-ok"})

    def test_33_an_old_needs_human_record_parks_nothing(self):
        w = self.exe("api", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        osx.write_json(self.cool, {"version": 1, "commands": {w: {"state": "needs_human", "since": stamp(time.time())}}})
        self.assertIsNone(cooldown.blocking([w], time.time()))
        self.assertEqual(self.go([w]).kind, "done")

    def test_33_login_is_checked_before_credit(self):
        both = self.wrapper("acct1", ["Not logged in · Please run /login", "Credit balance is too low"])
        hand = self.go([both], [self.done])
        self.assertEqual(hand.cost["fell_back_from"][0]["outcome"], "needs login")
        self.assertEqual({k: v["state"] for k, v in self.records().items()}, {"acct1": "needs_login"})

    def test_33_the_opener_writes_a_no_credit_decision_page(self):
        api = self.wrapper("acct1", ["Credit balance is too low"])
        self.chain("creator", [api])
        for _ in (1, 2):         # the failing run, then the chain parked by its record
            res = self.run_py("ticket_creator.py", "--request", "x")
            self.assertEqual(res.returncode, 1, res.stderr[-2000:])
        rows = [r for r in self.snap().inbox.values() if r.get("kind") == "decision" and r.get("ref") == "request"]
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertTrue(r["text"].startswith("the opener could not run: %s --model m has no credit; nothing was opened:\n"
                                                 "Credit balance is too low\n" % api), r["text"])
        self.assertEqual(len(self.pages("credit-acct1")), 1)

    # ---------------------------------------------------------------- #53 availability probe

    def probe(self, rows, name="probe.sh", code=0, extra=""):
        """A fake devloop.availability command: counts its runs, prints {"rows": rows} (or `rows`
        itself when it is a string), exits `code`."""
        out = os.path.join(self.tmp, name + ".out")
        with open(out, "w") as fh:
            fh.write(rows if isinstance(rows, str) else json.dumps({"rows": rows}))
        return self.exe(name, [extra, "cat %s" % out, "exit %d" % code])

    def park(self, key, state="quota", **fields):
        rec = {"state": state, "until": stamp(time.time() + 4 * 86400), "since": stamp(time.time() - 3 * 86400),
               "text": "usage limit reached", "project": "other", "role": "worker"}
        rec.update(fields)
        recs = self.records()
        recs[key] = rec
        osx.write_json(self.cool, {"version": 1, "commands": recs})

    def test_53_a_usable_command_row_drops_its_stale_record_and_it_runs(self):
        w = self.exe("rotate.sh", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        self.park("rotate.sh m")
        hand = self.go([w, "large"])                          # no probe: the stale record parks it
        self.assertIsNotNone(hand.cooling)
        self.assertEqual(self.runs(w), 0)
        probe = self.probe([{"command": "rotate.sh m", "usable": True, "resets_at": None,
                             "measured_at": iso(time.time())},
                            {"command": "other.sh m", "usable": False, "resets_at": "2026-12-04T08:36:00Z"}])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            hand = self.go([w, "large"], name="run2", availability=probe)
        self.assertEqual(hand.kind, "done")
        self.assertEqual(self.runs(w), 1)
        self.assertNotIn("rotate.sh m", self.records())
        self.assertIn("availability: command rotate.sh m is usable: dropped the quota record of rotate.sh m (until ",
                      err.getvalue())

    def test_53_a_usable_member_frees_the_wrapper_whose_quota_named_it(self):
        near = "agy:jp:hydrogen: Error: usage limit reached. Resets in 5h0m0s"
        far = "agy:office:helium: Error: usage limit reached. Resets in 100h"
        w = self.wrapper("tiers.sh", [near, far])   # the last line is the far one
        hand = self.go([w, "large"])
        self.assertIsNone(hand.result)
        rec = self.records()["tiers.sh m"]
        # without a probe: the earliest member reset, not the last line's (three-word member names)
        at = os.path.getmtime(os.path.join(self.tmp, "run", "agent-1.log"))
        self.assertAlmostEqual(cooldown.epoch(rec["until"]), at + 5 * 3600 + 60, delta=2)
        self.assertEqual(rec["members"], ["agy:jp:hydrogen", "agy:office:helium"])
        self.assertIsNotNone(self.go([w, "large"], name="run2").cooling)
        self.assertEqual(self.runs(w), 1)
        self.exe("tiers.sh", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])   # the member is back
        probe = self.probe([{"member": "agy:office:helium", "usable": True}])
        with contextlib.redirect_stderr(io.StringIO()):
            hand = self.go([w, "large"], name="run3", availability=probe)
        self.assertIsNotNone(hand.cooling)                 # #90: a member row clears no quota record
        self.assertIn("tiers.sh m", self.records())
        self.assertEqual(self.runs(w), 1)
        measured = iso(cooldown.epoch(rec["since"]) + 1)      # measured after the hit
        probe = self.probe([{"command": "tiers.sh m", "usable": True, "measured_at": measured}], name="p2")
        with contextlib.redirect_stderr(io.StringIO()):
            hand = self.go([w, "large"], name="run4", availability=probe)
        self.assertEqual(hand.kind, "done")
        self.assertNotIn("tiers.sh m", self.records())

    def test_53_account_rows_drop_only_that_accounts_quota_unless_state_ok(self):
        from core import availability
        self.park("claude/a1 opus")
        self.park("claude/a1", state="no_credit")
        self.park("claude/a2 opus")
        self.park("claude/a1 sonnet", since=stamp(time.time() + 3600))   # written after the probe ran
        self.config(availability=self.probe([{"account": "claude/a1", "usable": True}]))
        with contextlib.redirect_stderr(io.StringIO()):
            gone = availability.refresh(Config(self.proj))
        self.assertEqual([k for k, _ in gone], [])           # #90: an account row clears no quota record
        self.assertEqual(sorted(self.records()), ["claude/a1", "claude/a1 opus", "claude/a1 sonnet",
                                                  "claude/a2 opus"])
        self.config(availability=self.probe([{"account": "claude/a1", "usable": True, "state": "ok"}], name="p2"))
        with contextlib.redirect_stderr(io.StringIO()):
            gone = availability.refresh(Config(self.proj))
        self.assertEqual([k for k, _ in gone], ["claude/a1"])

    def test_53_a_cached_result_already_applied_skips_the_cooldown_lock_until_the_file_changes(self):
        from core import availability
        self.park("claude/a2 opus")
        self.config(availability=self.probe([{"command": "claude/a1 opus", "usable": True,
                                              "measured_at": iso(time.time())}]))
        cfg = Config(self.proj)
        with mock.patch.object(cooldown, "drop", wraps=cooldown.drop) as drop, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(availability.refresh(cfg), [])
            self.assertEqual(availability.refresh(cfg), [])
            self.assertEqual(drop.call_count, 1)                 # same cached result, same file: no lock
            self.park("claude/a1 opus")                          # a new record: the file changed
            self.assertEqual([k for k, _ in availability.refresh(cfg)], ["claude/a1 opus"])
            self.assertEqual(drop.call_count, 2)
        self.assertEqual(sorted(self.records()), ["claude/a2 opus"])

    def test_53_no_credit_and_login_records_stay_without_state_ok(self):
        w = self.exe("acct1", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        key = "%s --model m" % w
        self.park(key, state="no_credit", member=None, command=w)
        probe = self.probe([{"command": key, "usable": True}])
        self.assertIsNotNone(self.go([w], availability=probe).cooling)
        self.assertEqual(self.records()[key]["state"], "no_credit")
        self.park("acct1", state="needs_login", until=None)
        probe = self.probe([{"command": key, "usable": True, "state": "ok"},
                            {"member": "acct1", "usable": True}], name="p2")
        with contextlib.redirect_stderr(io.StringIO()):
            hand = self.go([w], name="run2", availability=probe)
        self.assertEqual(self.records()["acct1"]["state"], "needs_login")   # the member row had no state ok
        self.assertNotIn(key, self.records())
        self.assertIsNotNone(hand.cooling)                                    # still parked by its login
        self.assertEqual(self.runs(w), 0)

    def test_53_one_probe_serves_a_burst_of_dispatches(self):
        w = self.exe("rotate.sh", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        probe = self.probe([{"command": "rotate.sh m", "usable": True, "measured_at": iso(time.time())}])
        with contextlib.redirect_stderr(io.StringIO()):
            for n in (1, 2):
                self.park("rotate.sh m", since=stamp(time.time() - 3 * 86400))
                self.assertEqual(self.go([w, "large"], name="run%d" % n, availability=probe).kind, "done")
            self.assertEqual(self.runs(probe), 1)
            self.assertEqual(self.runs(w), 2)
            self.go([w, "large"], name="run3", availability=probe, availability_ttl_seconds=0)
        self.assertEqual(self.runs(probe), 2)

    def test_53_a_failing_slow_or_malformed_probe_changes_nothing_and_says_so(self):
        from core import availability
        w = self.exe("rotate.sh", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        self.park("rotate.sh m")
        cases = [(self.probe([], name="fails", code=3, extra="echo boom >&2"), "it exited 3: boom"),
                 (self.probe("not json", name="garbage"), "its output is not JSON"),
                 (self.probe('{"usable": true}', name="shape"), 'not an object with a "rows" list'),
                 (self.probe([{"command": "rotate.sh m", "usable": True}], name="slow", extra="sleep 5"),
                  "did not finish within 1 s")]
        for n, (probe, why) in enumerate(cases):
            # the short limit only where it is the point: a busy machine takes over 1 s to start a script
            limit = 1 if "within 1 s" in why else availability.PROBE_TIMEOUT
            with self.subTest(why=why), mock.patch.object(availability, "PROBE_TIMEOUT", limit):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    hand = self.go([w, "large"], name="run%d" % n, availability=probe)
                self.assertIsNotNone(hand.cooling)
                self.assertEqual(err.getvalue().count("availability: devloop.availability failed, going on "
                                                      "with the stored cooldown records ("), 1, err.getvalue())
                self.assertIn(why, err.getvalue())
        self.assertEqual(self.runs(w), 0)
        self.assertEqual(self.records()["rotate.sh m"]["state"], "quota")

    def test_53_config_keys(self):
        cfg = Config(self.proj)
        self.assertEqual((cfg.availability, cfg.availability_ttl_seconds), (None, 300))
        for key, bad in (("availability", ""), ("availability", 3), ("availability_ttl_seconds", -1),
                         ("availability_ttl_seconds", True), ("availability_ttl_seconds", None)):
            self.config(**{key: bad})
            with self.subTest(key=key, bad=bad), self.assertRaises(osx.OSFailure):
                Config(self.proj)
            self.config(availability=None, availability_ttl_seconds=300)

    def test_53_the_controller_frees_a_held_ticket_when_the_probe_says_usable(self):
        from controller.dispatch import DispatchMixin
        w = self.exe("rotate.sh", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        self.chain("worker", [w, "large"])
        self.park("rotate.sh m")
        ticket = {"state": "ready", "parked": {"role": "worker"}}
        self.assertEqual(len(DispatchMixin.held(ticket, Config(self.proj), time.time())), 1)
        self.config(availability=self.probe([{"command": "rotate.sh m", "usable": True}]))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(len(DispatchMixin.held(ticket, Config(self.proj), time.time())), 1)   # #90
        self.config(availability=self.probe([{"command": "rotate.sh m", "usable": True,
                                              "measured_at": iso(time.time())}], name="p2"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(DispatchMixin.held(ticket, Config(self.proj), time.time()))

    # ---------------------------------------------------------------- #90 measured probe rows

    OPUS = "agy/b claude-opus-5-5"

    def quota_at(self, t, **fields):
        rec = {"state": "quota", "since": stamp(t), "until": stamp(t + 4 * 86400)}
        rec.update(fields)
        return rec

    def test_90_a_command_row_measured_after_the_hit_clears_its_quota_record(self):
        from core import availability
        t = int(time.time()) - 86400
        rec = self.quota_at(t)
        for measured in (iso(t + 300), iso(t + 300, "%Y-%m-%dT%H:%M:%SZ"),
                         time.strftime("%Y-%m-%dT%H:%M:%S+08:00", time.gmtime(t + 300 + 8 * 3600))):
            row = {"command": self.OPUS, "usable": True, "measured_at": measured}
            for at in (t - 600, t + 600, None):
                with self.subTest(measured=measured, at=at):
                    self.assertTrue(availability.matches(row, self.OPUS, rec, at))
        self.park(self.OPUS, since=stamp(t), until=stamp(t + 4 * 86400))
        self.config(availability=self.probe([{"command": self.OPUS, "usable": True, "measured_at": iso(t + 300)}]),
                    availability_ttl_seconds=0)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            gone = availability.refresh(Config(self.proj))
        self.assertEqual([k for k, _ in gone], [self.OPUS])
        self.assertNotIn(self.OPUS, self.records())
        self.assertIn("availability: command %s is usable: dropped the quota record of %s (until %s)"
                      % (self.OPUS, self.OPUS, stamp(t + 4 * 86400)), err.getvalue())

    def test_90_a_command_row_not_measured_after_the_hit_keeps_its_quota_record(self):
        from core import availability
        t = int(time.time()) - 86400
        rec = self.quota_at(t)
        missing = object()
        for measured in (iso(t - 60), iso(t), None, missing, "2026-12-16T10:44:29", "soon", t + 300):
            row = {"command": self.OPUS, "usable": True}
            if measured is not missing:
                row["measured_at"] = measured
            with self.subTest(measured=measured):
                self.assertFalse(availability.matches(row, self.OPUS, rec, t + 600))
        good = {"command": self.OPUS, "usable": True, "measured_at": iso(t + 300)}
        for since in (None, "yesterday"):
            with self.subTest(since=since):
                self.assertFalse(availability.matches(good, self.OPUS, dict(rec, since=since), t + 600))
        self.park(self.OPUS, since=stamp(t))
        self.config(availability=self.probe([{"command": self.OPUS, "usable": True, "measured_at": iso(t - 60)}]),
                    availability_ttl_seconds=0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(availability.refresh(Config(self.proj)), [])
        self.assertIn(self.OPUS, self.records())

    def test_90_account_rows_and_other_models_clear_no_quota_record(self):
        from core import accounts, availability
        t = int(time.time()) - 86400
        self.park(self.OPUS, since=stamp(t))
        argv = [os.path.join(accounts.adapters_dir(), "agy"), "--account", "agy/b", "--model", "claude-opus-5-5"]
        for n, account in enumerate(({"account": "agy/b", "usable": True},
                                     {"account": "agy/b", "usable": True, "measured_at": iso(t + 300)},
                                     {"account": "agy/b", "usable": True, "state": "ok"})):
            self.config(availability=self.probe([account, {"command": "agy/b gemini-4-hydrogen", "usable": True,
                                                            "measured_at": iso(t + 300)}], name="p%d" % n),
                        availability_ttl_seconds=0)
            cfg = Config(self.proj)
            with contextlib.redirect_stderr(io.StringIO()):
                for _ in (1, 2):
                    self.assertEqual(availability.refresh(cfg), [])
            self.assertEqual(self.runs(os.path.join(self.tmp, "bin", "p%d" % n)), 2)
            self.assertIn(self.OPUS, self.records())
            self.assertEqual(cooldown.blocking(argv, time.time()), self.records()[self.OPUS])

    def test_90_member_rows_clear_no_quota_record(self):
        from core import availability
        w = self.exe("tiers.sh", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        self.park("tiers.sh m", members=["agy:office:helium"])
        self.park("agy:office:helium")
        self.park("other.sh m", member="agy:office:helium")
        measured = iso(time.time())
        for n, row in enumerate(({"member": "agy:office:helium", "usable": True, "measured_at": measured},
                                 {"member": "agy:office:helium", "usable": True},
                                 {"member": "agy:office:helium", "usable": True, "measured_at": measured,
                                  "state": "ok"})):
            with self.subTest(row=row):
                probe = self.probe([row], name="p%d" % n)
                self.config(availability=probe, availability_ttl_seconds=0)
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(availability.refresh(Config(self.proj)), [])
                    hand = self.go([w, "large"], name="run%d" % n, availability=probe, availability_ttl_seconds=0)
                self.assertIsNotNone(hand.cooling)
                self.assertEqual(sorted(self.records()), ["agy:office:helium", "other.sh m", "tiers.sh m"])
        self.assertEqual(self.runs(w), 0)

    def test_90_no_credit_and_login_records_keep_the_state_ok_rule(self):
        from core import availability
        rec = {"state": "needs_login", "since": stamp(time.time() - 60)}
        ok = {"account": "agy/b", "usable": True, "state": "ok"}
        self.assertTrue(availability.matches(ok, "agy/b", rec, time.time()))
        self.assertFalse(availability.matches({"account": "agy/b", "usable": True}, "agy/b", rec,
                                              time.time()))
        self.assertFalse(availability.matches(ok, "agy/b", dict(rec, since=stamp(time.time() + 60)),
                                              time.time()))                  # written after the probe ran
        self.assertTrue(availability.matches(ok, "agy/b gemini", dict(rec, state="no_credit"), time.time()))
        self.assertTrue(availability.matches({"member": "agy:office:helium", "usable": True, "state": "ok"},
                                             "x", dict(rec, members=["agy:office:helium"]), time.time()))
        self.park("agy/b", state="needs_login", until=None, since=stamp(time.time() - 60))
        self.config(availability=self.probe([{"account": "agy/b", "usable": True}]), availability_ttl_seconds=0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(availability.refresh(Config(self.proj)), [])
            self.config(availability=self.probe([ok], name="p2"))
            self.assertEqual([k for k, _ in availability.refresh(Config(self.proj))], ["agy/b"])

    def test_90_row_block_and_iso_epoch(self):
        from core import availability
        now = 1781000000.25
        argv = ["/x/a", "--model", "m"]
        self.assertIsNone(availability.row_block(None, argv, now, 900))
        self.assertIsNone(availability.row_block([], argv, now, 900))
        for row in ({"command": "a m", "usable": True}, {"command": "a", "usable": False},
                    {"command": "a m x", "usable": False}, {"account": "a m", "usable": False},
                    {"member": "a m", "usable": False}):
            with self.subTest(row=row):
                self.assertIsNone(availability.row_block([row], argv, now, 900))
        want = {"state": "quota", "since": None, "text": "devloop.availability: command a m is not usable",
                "probe": True}
        got = availability.row_block([{"command": "a m", "usable": False}], argv, now, 900)
        self.assertEqual(got, dict(want, until=stamp(1781000901)))
        got = availability.row_block([{"command": "a m", "usable": False, "resets_at": iso(now + 600)}], argv, now, 900)
        self.assertEqual(got, dict(want, until=stamp(1781000600)))
        for reset in (iso(now - 600), "2026-12-16T10:44:29", "soon", None):
            got = availability.row_block([{"command": "a m", "usable": False, "resets_at": reset}], argv, now, 900)
            self.assertEqual(got["until"], stamp(1781000901))
        e = availability.iso_epoch("2026-12-16T10:39:29Z")
        self.assertEqual(e, availability.iso_epoch("2026-12-16T18:39:29+08:00"))
        self.assertEqual(e, availability.iso_epoch("2026-12-16T10:39:29+00:00"))
        self.assertEqual(e + 10 * 3600, availability.iso_epoch("2026-12-16T10:39:29-10:00"))
        self.assertEqual(e + 0.5, availability.iso_epoch("2026-12-16T10:39:29.500+00:00"))
        self.assertIsInstance(e, float)
        for bad in ("2026-12-16T10:39:29", "soon", "", None, True, 1781000000, 1.5):
            with self.subTest(bad=bad):
                self.assertIsNone(availability.iso_epoch(bad))

    def test_90_an_unusable_command_row_skips_that_member_for_this_start(self):
        a = self.exe("a", ["echo '{\"kind\": \"done\", \"by\": \"a\"}' > \"$DEVLOOP_RESULT\""])
        b = self.exe("b", ["echo '{\"kind\": \"done\", \"by\": \"b\"}' > \"$DEVLOOP_RESULT\""])
        probe = self.probe([{"command": "a m", "usable": False}])
        self.chain("worker", [a], [b], availability=probe, availability_ttl_seconds=0)
        hand = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run"), 30).finish()
        self.assertEqual((self.runs(a), self.runs(b)), (0, 1))
        self.assertEqual(hand.kind, "done")
        self.assertEqual(hand.result["by"], "b")
        fell = hand.cost["fell_back_from"]
        self.assertEqual(len(fell), 1)
        self.assertEqual(fell[0]["outcome"], agents.UNUSABLE_OUTCOME)
        self.assertEqual(agents.UNUSABLE_OUTCOME, "not usable (probe)")
        self.assertIn("a", fell[0]["command"])
        self.assertIsNotNone(cooldown.epoch(fell[0]["until"]))
        self.assertEqual(self.records(), {})
        self.probe([])                                     # the next probe no longer names a
        hand = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run2"), 30).finish()
        self.assertEqual(hand.result["by"], "a")
        self.assertEqual((self.runs(a), self.runs(b)), (1, 1))

    def test_90_other_unusable_rows_skip_nothing(self):
        a = self.exe("a", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        for n, row in enumerate(({"account": "a", "usable": False}, {"member": "a m", "usable": False},
                                 {"command": "a", "usable": False}, {"command": "a m x", "usable": False})):
            with self.subTest(row=row):
                hand = self.go([a], name="run%d" % n, availability=self.probe([row], name="p%d" % n))
                self.assertEqual(hand.kind, "done")
                self.assertEqual(self.runs(a), n + 1)

    def wait_on(self, chain, **devloop):
        """Start `chain` with an on_quota hook in a thread: (calls, out, thread)."""
        self.chain("worker", *chain, poll_seconds=1, availability_ttl_seconds=0, quota_retry_seconds=900, **devloop)
        calls, out = [], {}

        def hook(phase, row=None, until=None, text=None):
            calls.append((phase, row, until, text))

        def go():
            try:
                out["hand"] = agents.start(Config(self.proj), "worker", "go", self.proj,
                                           os.path.join(self.tmp, "run"), 30, on_quota=hook).finish()
            except Exception as exc:
                out["error"] = exc
        out["began"] = time.time()
        th = threading.Thread(target=go, daemon=True)
        th.start()
        deadline = time.time() + 10
        while not calls and time.time() < deadline and th.is_alive():
            time.sleep(0.05)
        self.assertNotIn("error", out)
        self.assertTrue(calls, "no wait was handed to on_quota")
        return calls, out, th

    def ended(self, calls, out, th):
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertNotIn("error", out)
        self.assertIn("over", [c[0] for c in calls])
        return out["hand"]

    def test_90_every_member_blocked_by_rows_waits_until_a_row_goes(self):
        a = self.exe("a", ["echo '{\"kind\": \"done\", \"by\": \"a\"}' > \"$DEVLOOP_RESULT\""])
        b = self.exe("b", ["echo '{\"kind\": \"done\", \"by\": \"b\"}' > \"$DEVLOOP_RESULT\""])
        reset = int(time.time()) + 600
        for case, rows in (("reset", [{"command": "a m", "usable": False, "resets_at": iso(reset)},
                                      {"command": "b m", "usable": False}]),
                           ("retry", [{"command": "a m", "usable": False}, {"command": "b m", "usable": False}])):
            with self.subTest(case=case):
                probe = self.probe(rows, name="p-" + case)
                calls, out, th = self.wait_on([[a], [b]], availability=probe)
                phase, row, until, text = calls[0]
                self.assertEqual((phase, row), ("wait", None))
                if case == "reset":
                    self.assertEqual(until, reset)
                else:
                    self.assertAlmostEqual(until, out["began"] + 900, delta=5)
                self.assertIn("a m", text)
                self.assertEqual((self.runs(a), self.runs(b)), (0, 0))
                self.probe(rows[1:], name="p-" + case)     # a's row is gone
                hand = self.ended(calls, out, th)
                self.assertEqual(hand.result["by"], "a")
                self.assertEqual((self.runs(a), self.runs(b)), (1, 0))
                os.unlink(a + ".count")
        # a row for a and a cooling record for b: the record going ends the wait
        self.park("b m", until=stamp(time.time() + 3600))
        probe = self.probe([{"command": "a m", "usable": False}], name="p-mixed")
        calls, out, th = self.wait_on([[a], [b]], availability=probe)
        self.assertEqual(calls[0][0], "wait")
        cooldown.drop(lambda k, v: k == "b m")
        hand = self.ended(calls, out, th)
        self.assertEqual(hand.result["by"], "b")
        self.assertEqual((self.runs(a), self.runs(b)), (0, 1))

    def test_90_every_member_blocked_by_a_row_without_a_wait_or_with_a_handoff(self):
        a = self.exe("a", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        reset = int(time.time()) + 7200
        probe = self.probe([{"command": "a m", "usable": False, "resets_at": iso(reset)}])
        hand = self.go([a], availability=probe)
        self.assertEqual((hand.cooling["command"], hand.cooling["state"], hand.cooling["until"]), ("a m", "quota", reset))
        self.assertEqual(self.runs(a), 0)
        with self.assertRaises(agents.LongWait) as caught:
            agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run2"), 30,
                         on_quota=lambda *x, **k: None, handoff_after=60).finish()
        self.assertEqual(caught.exception.until, reset)
        self.assertEqual(caught.exception.parked, [{"command": "a m", "state": "quota", "until": stamp(reset)}])
        self.assertEqual(self.runs(a), 0)
        self.assertEqual(self.records(), {})

    def test_90_the_controller_holds_a_ticket_while_a_row_blocks_its_chain(self):
        from controller.dispatch import DispatchMixin
        a = self.exe("a", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        self.chain("worker", [a], availability=self.probe([{"command": "a m", "usable": False}]),
                   availability_ttl_seconds=0)
        ticket = {"state": "ready", "parked": {"role": "worker"}}
        held = DispatchMixin.held(ticket, Config(self.proj), time.time())
        self.assertEqual(len(held), 1)
        self.assertIs(held[0][1]["probe"], True)
        self.assertEqual(held[0][1]["state"], "quota")
        self.probe([])
        self.assertIsNone(DispatchMixin.held(ticket, Config(self.proj), time.time()))
        self.assertEqual(self.records(), {})

    def test_90_a_failed_probe_drops_nothing_and_skips_nothing(self):
        from core import availability
        a = self.exe("a", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        self.park("other.sh m")
        failing = [self.probe([{"command": "a m", "usable": False},
                               {"command": "other.sh m", "usable": True, "measured_at": iso(time.time())}],
                              name="fails", code=3),
                   self.probe("not json", name="garbage"),
                   self.probe([{"command": "a m", "usable": False}], name="slow", extra="sleep 5")]
        with mock.patch.object(availability, "PROBE_TIMEOUT", 1):
            for n, probe in enumerate(failing):
                with self.subTest(probe=probe), contextlib.redirect_stderr(io.StringIO()):
                    hand = self.go([a], name="run%d" % n, availability=probe)
                    self.assertEqual(hand.kind, "done")
                    self.assertEqual(self.runs(a), n + 1)
                    self.assertEqual(self.records()["other.sh m"]["state"], "quota")

    # ---------------------------------------------------------------- #60 probe scores order an entry

    def scored(self, rows, *names, ttl=300):
        """Worker chain [solo, {"rotate": names}, tail] with devloop.availability printing `rows`
        (None = no probe); returns the command scripts by name."""
        cmds = {n: self.exe(n, ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
                for n in ("solo",) + names + ("tail",)}
        probe = None if rows is None else self.probe(rows, name="probe%d.sh" % len(os.listdir(self.tmp)))
        self.config(agents=dict(self.agents_now(), worker=[
            [cmds["solo"]] + M, {"rotate": [[cmds[n]] + M for n in names]}, [cmds["tail"]] + M]),
            availability=probe, availability_ttl_seconds=ttl)
        return cmds

    def agents_now(self):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            return json.load(fh)["devloop"]["agents"]

    def order(self, fresh=True):
        """Basenames of one chain start's order (rotation counter reset first when `fresh`), stderr."""
        from core import availability, rotation
        cfg = Config(self.proj)
        if fresh:
            try:
                os.unlink(rotation.path(cfg))
            except FileNotFoundError:
                pass
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            order = agents.chain_order(cfg, "worker", None, rows=availability.rows_of(availability.lookup(cfg)))
        return [os.path.basename(argv[0]) for _, argv in order], err.getvalue()

    def test_60_scores_order_an_entrys_members_scored_first_ties_stable_steps_kept(self):
        rows = [{"command": "a m", "usable": True, "score": 0.5},
                {"command": "c m", "usable": True, "score": 0.9},
                {"command": "d m", "usable": False, "score": 0.5},     # usable plays no part in the order
                {"command": "x m", "usable": True, "score": 1.0}]      # not in the chain
        self.scored(rows, "a", "b", "c", "d")
        got, err = self.order()
        # the steps keep their chain order; inside the tier c (0.9), then the tie a, d in the
        # rotated order, then unscored b
        self.assertEqual(got, ["solo", "c", "a", "d", "b", "tail"])
        self.assertEqual(err.count("availability: scores order the worker chain's entry 2 as "
                                   "c m (0.9), a m (0.5), d m (0.5), b m (no score) (was a m, b m, c m, d m)"), 1, err)
        got, _ = self.order(fresh=False)   # the next start steps the tier: b c d a, so d before a
        self.assertEqual(got, ["solo", "c", "d", "a", "b", "tail"])

    def test_60_a_chain_start_runs_the_highest_scored_member_and_probes_once(self):
        cmds = self.scored([{"command": "b m", "usable": True, "score": 3},
                            {"command": "a m", "usable": True, "score": 1}], "a", "b", ttl=0)
        self.config(agents=dict(self.agents_now(), worker=[{"rotate": [[cmds["a"]] + M, [cmds["b"]] + M]}]))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            hand = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run"), 30).finish()
        self.assertEqual(hand.kind, "done")
        self.assertEqual((self.runs(cmds["a"]), self.runs(cmds["b"])), (0, 1))
        self.assertIn("as b m (3), a m (1) (was a m, b m)", err.getvalue())
        probe = Config(self.proj).values["availability"]
        self.assertEqual(self.runs(probe), 1, "TTL 0: the order and the launch share one probe run")

    def test_60_no_probe_failed_probe_or_no_scores_keep_todays_order(self):
        from core import availability
        cases = [("no probe", None), ("no scores", [{"command": "c m", "usable": True}]),
                 ("bad scores", [{"command": "c m", "usable": True, "score": "0.9"},
                                 {"command": "b m", "usable": True, "score": True},
                                 {"command": "a m", "usable": True, "score": None},
                                 {"command": "d m", "usable": True, "score": float("nan")},
                                 {"command": "b m", "usable": True, "score": [1]}]),
                 ("failed", '{"no rows": 1}')]
        for label, rows in cases:
            with self.subTest(case=label):
                self.scored(rows, "a", "b", "c", "d")
                got, err = self.order()
                self.assertEqual(got, ["solo", "a", "b", "c", "d", "tail"])
                self.assertNotIn("scores order", err)
        self.assertIsNone(availability.score_of({"score": True}))
        self.assertEqual(availability.score_of({"score": 2}), 2.0)

    def test_60_an_account_row_scores_that_adapter_account(self):
        from core import accounts, availability
        agy = os.path.join(accounts.adapters_dir(), "agy")
        a, b = [agy, "--account", "agy/a", "--model", "m"], [agy, "--account", "agy/b", "--model", "m"]
        rows = [{"account": "agy/b", "usable": True, "score": 0.7},
                {"account": "agy/b", "usable": True, "score": 0.2},
                {"member": "agy/a", "usable": True, "score": 0.1}]   # a member row by its login key
        self.assertEqual(availability.score(rows, b), 0.7)
        self.assertEqual(availability.score(rows, a), 0.1)
        self.assertEqual(availability.by_score([a, b], rows)[0], [1, 0])

    # ---------------------------------------------------------------- a model name the CLI refuses

    def test_measured_outputs_fall_through_without_cooldown(self):
        cases = [
            ("claude", [
                'echo \'{"type":"result","is_error":true,"api_error_status":404,'
                '"result":"There\\x27s an issue with the selected model (claude-opus-9-9). '
                'It may not exist or you may not have access to it. Run --model to pick a different model."}\'',
                "exit 1",
            ]),
            ("agy_plain", [
                'echo \'error: invalid model selection (--model "x" --effort ""): '
                'model x is not recognized as a known model or custom model in settings\'',
                "exit 1",
            ]),
            ("agy_adapter", [
                'echo \'{"type": "turn.started"}\'',
                'echo \'{"type": "error", "message": "error: invalid model selection (--model \\"x\\" ...)"}\'',
                "exit 1",
            ]),
        ]
        for label, lines in cases:
            with self.subTest(case=label):
                bad = self.exe("bad_" + label, lines)
                hand = self.go([bad], [self.done], name="run_" + label)
                self.assertEqual(hand.kind, "done")
                self.assertEqual(hand.cost["fell_back_from"][0]["outcome"], agents.MODEL_OUTCOME)
                self.assertEqual(self.records(), {})

    def test_page_sent_once_and_closed_by_hand_in(self):
        bad = self.exe("bad_once", [
            'echo \'error: invalid model selection (--model "m" --effort ""): model m is not recognized\'',
            "exit 1",
        ])
        ref = "model-" + cooldown.key([bad] + M)
        hand1 = self.go([bad], [self.done], name="run1")
        hand2 = self.go([bad], [self.done], name="run2")
        self.assertEqual((hand1.kind, hand2.kind), ("done", "done"))
        pages = self.pages(ref)
        self.assertEqual(len(pages), 1)
        self.assertFalse(pages[0]["acked"])
        for needle in ("bad_once m", "model m was refused", "invalid model selection",
                       "board/config.json devloop.agents", "run the CLI with a wrong --model: agy prints the list",
                       "use an alias such as opus"):
            self.assertIn(needle, pages[0]["text"])
        # A hand-in of the same command closes the page via _close_pages
        with open(bad, "w") as fh:
            fh.write('#!/bin/sh\ncat >/dev/null\necho \'{"kind": "done"}\' > "$DEVLOOP_RESULT"\n')
        os.chmod(bad, 0o755)
        hand3 = self.go([bad], name="run3")
        self.assertEqual(hand3.kind, "done")
        self.assertTrue(self.pages(ref)[0]["acked"])

    def test_quota_wins_and_agent_output_or_exit_zero_not_matched(self):
        # Quota wins over invalid model text
        quota = self.exe("quota_wins", [
            'echo \'error: invalid model selection (--model "m")\'',
            'echo "usage limit reached. Resets in 2h"',
            "exit 1",
        ])
        hand = self.go([quota], [self.done], name="run_quota")
        self.assertEqual(hand.kind, "done")
        self.assertEqual(hand.cost["fell_back_from"][0]["outcome"], "out of quota")
        self.assertIn("quota_wins m", self.records())
        self.assertEqual(self.pages("model-" + cooldown.key([quota] + M)), [])

        # Agent writing the phrase in its own output (agy-out|) with exit 1 is not matched
        before = self.runs(self.done)
        agent_out = self.exe("agent_out", [
            'echo \'{"type": "turn.started"}\'',
            'echo \'agy-out| error: invalid model selection (--model "m")\'',
            "exit 1",
        ])
        hand = self.go([agent_out], [self.done], name="run_agent_out")
        self.assertIsNone(hand.result)
        self.assertEqual(self.runs(self.done), before)
        self.assertEqual(self.pages("model-" + cooldown.key([agent_out] + M)), [])

        # Exit 0 without hand-in is not matched
        exit_zero = self.exe("exit_zero", [
            'echo \'error: invalid model selection (--model "m")\'',
            "exit 0",
        ])
        hand = self.go([exit_zero], [self.done], name="run_exit_zero")
        self.assertIsNone(hand.result)
        self.assertEqual(self.pages("model-" + cooldown.key([exit_zero] + M)), [])

        # [claude-code:unrecognized_model] marker alone is not matched
        marker = self.exe("marker", ['echo "[claude-code:unrecognized_model]" >&2', "exit 1"])
        hand = self.go([marker], [self.done], name="run_marker")
        self.assertIsNone(hand.result)

    def test_only_command_refused_stops_ticket_as_env_without_burning_rounds(self):
        bad = self.exe("only_bad", [
            'echo \'{"type":"result","is_error":true,"api_error_status":404,'
            '"result":"There\\x27s an issue with the selected model (bad-m). '
            'It may not exist or you may not have access to it."}\'',
            "exit 1",
        ])
        cmd = [bad, "--model", "bad-m"]
        self.config(agents={"default": [cmd], "worker": [cmd], "worker_simple": [cmd]}, max_rounds=2)
        self.add(1)
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "stuck")
        self.assertEqual(t["stuck"]["reason"], "env")
        self.assertIn("bad-m", t["stuck"]["text"])
        self.assertLess(t["round"], 2)
        self.assertEqual(len(self.pages("model-" + cooldown.key(cmd))), 1)

    def test_a_refused_model_waits_for_a_command_that_is_only_out_of_quota(self):
        """The rest of the chain comes back at its reset, so the run waits instead of ending."""
        bad = self.exe("bad_first", ['echo \'error: invalid model selection (--model "m")\'', "exit 1"])
        for order in ("refused first", "refused last"):
            with self.subTest(order=order):
                chain = [[bad], [self.done]] if order == "refused first" else [[self.done], [bad]]
                self.chain("worker", *chain)
                cooldown.record_quota([self.done] + M, time.time() + 4, "usage limit reached", "p", "worker")
                waits = []
                hand = agents.start(Config(self.proj), "worker", "go", self.proj,
                                    os.path.join(self.tmp, "wait_" + order.split()[1]), 30,
                                    on_quota=lambda what, **k: waits.append(what)).finish()
                self.assertEqual(hand.kind, "done")
                self.assertFalse(hand.bad_model)
                self.assertEqual(waits, ["wait", "over"])
