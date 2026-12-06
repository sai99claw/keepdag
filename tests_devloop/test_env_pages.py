"""#79: a login failure is re-probed once before its account is parked and paged, login and credit
env pages close by themselves once the account works again, and `actl tickets login-ok` closes the
stale pages of an account that waits for nothing (also the legacy page names such as credit-claude).
Fake CLIs and fake probes only: no real agent CLI runs."""

import json
import os
import subprocess
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402
from core import accounts, agents, availability, cooldown, envpages, osx  # noqa: E402
from core.config import Config  # noqa: E402

FMT = "%Y-%m-%dT%H:%M:%SZ"
AUTH = "Error: Authentication required"   # what agy printed on the transient failure in the report


def stamp(at=None):
    return time.strftime(FMT, time.gmtime(time.time() if at is None else at))


class Case(LoopCase):
    fill_models = False     # each command names "--model m" itself (D-113)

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
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.done = self.exe("done.sh", ["echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])

    # ---------------------------------------------------------------- helpers

    def exe(self, name, lines):
        path = os.path.join(self.bin, name)
        count = path + ".count"
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\ncat >/dev/null\nn=$(cat %s 2>/dev/null || echo 0); n=$((n+1)); echo $n > %s\n%s\n"
                     % (count, count, "\n".join(lines)))
        os.chmod(path, 0o755)
        return path

    def flaky(self, fails, slow=False):
        """agy.sh: its first `fails` runs say the login failed (no hand-in, exit 1), later runs hand in.
        `slow`: a failing run takes 1.1 s, so the needs_login record it leaves is stamped (whole
        seconds) after the chain start's cached probe ran, as with a real run (else that cached
        probe's usable row would drop it at the next chain start)."""
        return self.exe("agy.sh", ['if [ "$n" -le %d ]; then %secho "%s"; exit 1; fi' % (
                                       fails, "sleep 1.1; " if slow else "", AUTH),
                                   "echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])

    def probe(self, rows):
        """A fake devloop.availability command printing {"rows": rows}; it counts its runs."""
        out = os.path.join(self.tmp, "probe.json")
        with open(out, "w") as fh:
            json.dump({"rows": rows}, fh)
        path = os.path.join(self.tmp, "probe.sh")
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\nn=$(cat %s.count 2>/dev/null || echo 0); echo $((n+1)) > %s.count\ncat %s\n"
                     % (path, path, out))
        os.chmod(path, 0o755)
        return path

    def runs(self, path):
        try:
            with open(path + ".count") as fh:
                return int(fh.read())
        except FileNotFoundError:
            return 0

    def go(self, *argvs, **devloop):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            chains = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(chains, worker=[list(a) + ["--model", "m"] for a in argvs]), **devloop)
        return agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run"), 30).finish()

    def pages(self, ref):
        return [r for r in self.snap().inbox.values() if r.get("kind") == "env" and r.get("ref") == ref]

    def commits(self):
        return int(subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=self.pool_path,
                                  capture_output=True, text=True, check=True).stdout)


class Reprobe(Case):
    """Item 1: re-probe once after a short delay before the account is marked and paged."""

    OK = [{"command": "agy.sh", "usable": True, "state": "ok"}]

    def test_a_transient_failure_cleared_by_the_reprobe_is_not_marked_nor_paged(self):
        agy = self.flaky(1)
        probe = self.probe(self.OK)
        began = time.time()
        hand = self.go([agy], availability=probe, login_reprobe_seconds=1)
        took = time.time() - began
        self.assertEqual(hand.kind, "done")
        self.assertEqual(self.runs(agy), 2, "the same command did not run again after the re-probe")
        self.assertEqual(self.runs(probe), 2)     # the chain start's probe (cached after) and the re-probe
        self.assertEqual(cooldown.records(), {})
        self.assertEqual(self.pages("login-agy.sh"), [])
        self.assertEqual([t["outcome"] for t in hand.cost["fell_back_from"]], [agents.RELOGIN_OUTCOME])
        self.assertGreaterEqual(took, 1.0, "the re-probe did not wait its delay")
        self.assertLess(took, 1.0 + 15, "the waiting agent was held far longer than the delay")

    def test_two_failures_mark_and_page_once(self):
        agy = self.flaky(99)
        probe = self.probe([{"command": "agy.sh", "usable": False}])
        began = time.time()
        hand = self.go([agy], [self.done], availability=probe, login_reprobe_seconds=0.5)
        self.assertEqual(hand.kind, "done")
        self.assertEqual(self.runs(agy), 1)
        self.assertEqual(self.runs(probe), 2, "not one chain-start probe plus one re-probe")
        self.assertEqual(cooldown.records()["agy.sh"]["state"], "needs_login")
        [page] = self.pages("login-agy.sh")
        self.assertIn("re-probed after 0.5s: devloop.availability says", page["text"])
        self.assertLess(time.time() - began, 0.5 + 15)
        self.assertEqual([t["outcome"] for t in hand.cost["fell_back_from"]], ["needs login"])

    def test_a_probe_with_no_row_for_the_account_falls_back_to_a_retry(self):
        agy = self.flaky(99, slow=True)
        probe = self.probe([{"command": "other.sh", "usable": True, "state": "ok"}])
        hand = self.go([agy], [self.done], availability=probe, login_reprobe_seconds=0)
        self.assertEqual(self.runs(agy), 2, "the command was not run again as the re-probe")
        self.assertEqual(cooldown.records()["agy.sh"]["state"], "needs_login")
        [page] = self.pages("login-agy.sh")
        self.assertIn("retried after 0s (devloop.availability names no row for agy.sh): the retry also said "
                      "its login failed", page["text"])
        self.assertEqual([t["outcome"] for t in hand.cost["fell_back_from"]],
                         [agents.RETRY_OUTCOME, "needs login"])

    def test_the_rerun_failing_again_is_marked_without_a_second_probe(self):
        agy = self.flaky(2, slow=True)
        probe = self.probe(self.OK)
        hand = self.go([agy], [self.done], availability=probe, login_reprobe_seconds=0)
        self.assertEqual(hand.kind, "done")
        self.assertEqual(self.runs(agy), 2)
        self.assertEqual(self.runs(probe), 2)     # the chain start's probe and one re-probe, no second
        self.assertEqual(cooldown.records()["agy.sh"]["state"], "needs_login")
        self.assertEqual(len(self.pages("login-agy.sh")), 1)
        self.assertEqual([t["outcome"] for t in hand.cost["fell_back_from"]],
                         [agents.RELOGIN_OUTCOME, "needs login"])

    def test_without_a_probe_a_successful_retry_is_not_marked_nor_paged(self):
        agy = self.flaky(1)
        began = time.time()
        with mock.patch.object(availability, "run", side_effect=AssertionError("probe ran")):
            hand = self.go([agy], login_reprobe_seconds=1)
        took = time.time() - began
        self.assertEqual(hand.kind, "done")
        self.assertEqual(self.runs(agy), 2)
        self.assertEqual(cooldown.records(), {})
        self.assertEqual(self.pages("login-agy.sh"), [])
        self.assertEqual([t["outcome"] for t in hand.cost["fell_back_from"]], [agents.RETRY_OUTCOME])
        self.assertGreaterEqual(took, 1.0, "the retry did not wait its delay")
        self.assertLess(took, 1.0 + 15)

    def test_without_a_probe_two_failures_mark_and_page_once(self):
        agy = self.flaky(99)
        with mock.patch.object(availability, "run", side_effect=AssertionError("probe ran")):
            hand = self.go([agy], [self.done], login_reprobe_seconds=0)
        self.assertEqual(hand.kind, "done")
        self.assertEqual(self.runs(agy), 2)
        self.assertEqual(cooldown.records()["agy.sh"]["state"], "needs_login")
        [page] = self.pages("login-agy.sh")
        self.assertIn("retried after 0s (devloop.availability is not set): the retry also said its login failed",
                      page["text"])

    def test_without_a_probe_a_null_delay_parks_at_once(self):
        agy = self.flaky(99)
        began = time.time()
        self.go([agy], [self.done], login_reprobe_seconds=None)
        self.assertLess(time.time() - began, 20)
        self.assertEqual(self.runs(agy), 1)
        self.assertEqual(cooldown.records()["agy.sh"]["state"], "needs_login")
        self.assertEqual(len(self.pages("login-agy.sh")), 1)
        self.assertNotIn("retried", self.pages("login-agy.sh")[0]["text"])

    def test_a_null_delay_turns_the_reprobe_off(self):
        agy = self.flaky(99, slow=True)
        probe = self.probe(self.OK)
        self.go([agy], [self.done], availability=probe, login_reprobe_seconds=None)
        self.assertEqual(cooldown.records()["agy.sh"]["state"], "needs_login")
        self.assertEqual(self.runs(probe), 1)     # the chain start's probe only: no re-probe

    def test_reprobe_login_units(self):
        self.config(availability=self.probe([{"account": "claude/a1", "usable": True, "state": "ok"},
                                             {"member": "agy:a:b", "usable": True}]))
        self.config(login_reprobe_seconds=60)
        cfg = Config(self.proj)
        self.assertEqual(availability.reprobe_login(cfg, "claude/a1")[0], True)
        ok, why = availability.reprobe_login(cfg, "agy:a:b")    # usable, but no "state": "ok"
        self.assertIs(ok, False)
        self.assertIn('"member": "agy:a:b"', why)
        self.assertEqual(availability.reprobe_login(cfg, "claude/a2"),
                         (None, "devloop.availability names no row for claude/a2"))
        self.config(availability=None)
        self.assertEqual(availability.reprobe_login(Config(self.proj), "claude/a1"),
                         (None, "devloop.availability is not set"))

    def test_config_key(self):
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            raw = json.load(fh)
        raw["devloop"].pop("login_reprobe_seconds")
        with open(path, "w") as fh:
            json.dump(raw, fh)
        self.assertEqual(Config(self.proj).login_reprobe_seconds, 60)    # the default
        for good in (0, 0.5, None, 120):
            self.config(login_reprobe_seconds=good)
            self.assertEqual(Config(self.proj).login_reprobe_seconds, good)
        for bad in (-1, True, "60"):
            self.config(login_reprobe_seconds=bad)
            with self.assertRaises(osx.OSFailure):
                Config(self.proj)


class SelfClosing(Case):
    """Item 2: a run that hands in (or a probe that clears a record) closes the open pages."""

    def test_a_successful_run_closes_the_open_login_page_with_a_note(self):
        page = self.pool.report("env", "login-done.sh", "done.sh needs a new login")
        other = self.pool.report("env", "login-else.sh", "else.sh needs a new login")
        hand = self.go([self.done])
        self.assertEqual(hand.kind, "done")
        row = self.snap().inbox[page]
        self.assertTrue(row["acked"])
        self.assertEqual(row["acked_by"], envpages.BY)
        self.assertTrue(row["closed_note"].startswith("closed by itself at "), row["closed_note"])
        self.assertIn("done.sh completed a run (worker of proj) with a hand-in, so the account works again",
                      row["closed_note"])
        self.assertFalse(self.snap().inbox[other]["acked"])

    def test_no_pool_write_when_no_page_is_open(self):
        self.pool.report("env", "login-else.sh", "else.sh needs a new login")
        closed = self.pool.report("env", "credit-done.sh", "done.sh has no credit")
        self.pool.update(lambda tx: __import__("core.pool", fromlist=["close_pages"]).close_pages(
            tx, "credit-done.sh", "user"), "ack")
        before = self.commits()
        import core.config
        with mock.patch.object(core.config, "pool_for", side_effect=AssertionError("pool opened")) as opened:
            hand = self.go([self.done])
        self.assertEqual(hand.kind, "done")
        self.assertFalse(opened.called)
        self.assertEqual(self.commits(), before)
        self.assertNotIn("closed_note", self.snap().inbox[closed])

    def test_a_page_a_record_still_parks_stays_open(self):
        page = self.pool.report("env", "credit-done.sh", "done.sh has no credit")
        osx.write_json(self.cool, {"version": 1, "commands": {"/w/rotate.sh worker": {
            "state": "no_credit", "since": stamp(), "until": stamp(time.time() + 3600), "text": "x",
            "project": "p", "role": "worker", "command": "/w/rotate.sh", "member": None, "page": "done.sh"}}})
        self.go([self.done])
        self.assertFalse(self.snap().inbox[page]["acked"])

    def test_refs_of_an_adapter_command_include_the_legacy_basename_pages(self):
        argv = [os.path.join(accounts.adapters_dir(), "claude"), "--account", "claude/sub", "-p"]
        self.assertEqual(envpages.refs_of_argv(argv),
                         ["login-claude/sub", "credit-claude/sub", "human-claude/sub",
                          "login-claude", "credit-claude", "human-claude"])

    def test_close_finds_legacy_and_account_pages(self):
        legacy = self.pool.report("env", "credit-claude", "claude has no credit")
        acct = self.pool.report("env", "credit-claude/api", "claude/api has no credit")
        again = self.pool.report("env", "credit-claude/api", "a second one")      # "-2" suffix in one second
        argv = [os.path.join(accounts.adapters_dir(), "claude"), "--account", "claude/api", "-p"]
        done = envpages.close(Config(self.proj), envpages.refs_of_argv(argv), "a test")
        self.assertEqual(sorted(done), sorted([legacy, acct, again]))
        self.assertTrue(all(self.snap().inbox[n]["acked"] for n in done))

    def test_a_probe_that_drops_a_login_record_closes_its_page(self):
        page = self.pool.report("env", "login-claude/a1", "claude/a1 needs a new login")
        osx.write_json(self.cool, {"version": 1, "commands": {"claude/a1": {
            "state": "needs_login", "since": stamp(time.time() - 60), "text": "x", "project": "p", "role": "worker"}}})
        self.config(availability=self.probe([{"account": "claude/a1", "usable": True, "state": "ok"}]))
        gone = availability.refresh(Config(self.proj))
        self.assertEqual([k for k, _ in gone], ["claude/a1"])
        row = self.snap().inbox[page]
        self.assertTrue(row["acked"])
        self.assertIn('the availability probe reported account claude/a1 usable with "state": "ok"',
                      row["closed_note"])

    def test_inbox_all_prints_the_note(self):
        import tickets
        lines = tickets.page_lines("p", {"kind": "env", "ref": "login-x", "text": "x needs a new login",
                                         "acked": True, "closed_note": "closed by itself at T: why"})
        self.assertEqual(lines[-1], "    (closed by itself at T: why)")


class LoginOkStale(Case):
    """Item 3: login-ok on an account that waits for nothing closes its stale pages."""

    def test_a_non_waiting_account_closes_its_stale_pages(self):
        login = self.pool.report("env", "login-claude/sub", "claude/sub needs a new login")
        credit = self.pool.report("env", "credit-claude/sub", "claude/sub has no credit")
        other = self.pool.report("env", "login-claude/a1", "claude/a1 needs a new login")
        res = self.run_py("tickets.py", "login-ok", "claude/sub")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("claude/sub is not waiting for a login or credit; closed its stale page(s): ", res.stdout)
        inbox = self.snap().inbox
        self.assertTrue(inbox[login]["acked"] and inbox[credit]["acked"])
        self.assertEqual(inbox[login]["acked_by"], "tickets login-ok")
        self.assertFalse(inbox[other]["acked"])

    def test_the_legacy_page_without_an_account_name(self):
        legacy = self.pool.report("env", "credit-claude", "claude has no credit")
        res = self.run_py("tickets.py", "login-ok", "claude")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(self.snap().inbox[legacy]["acked"])

    def test_nothing_waits_and_no_page_answers_not_waiting(self):
        before = self.commits()
        res = self.run_py("tickets.py", "login-ok", "claude/sub")
        self.assertEqual(res.returncode, 2)
        self.assertIn("claude/sub is not waiting for a login", res.stderr)
        self.assertEqual(self.commits(), before)


class DoctorLine(Case):
    """Item 1: doctor says in one row how login failures are re-probed: probe or retry per chain
    command, or off."""

    def rows(self):
        import doctor
        return doctor.login_probe_rows(self.proj)

    def chains(self):
        agy = self.flaky(0)
        self.config(agents={"default": [[agy, "--model", "m"], [self.done, "--model", "m"]]},
                    login_reprobe_seconds=60)

    def test_retry_without_a_probe(self):
        self.chains()
        self.assertEqual(self.rows(), [("info", "login re-probe: after 60s: retry (the failed command runs once "
                                        "more) for every chain command, devloop.availability is not set", None)])

    def test_off_with_a_null_delay(self):
        self.config(availability=self.probe([]), login_reprobe_seconds=None)
        self.assertEqual(self.rows(), [("info", "login re-probe: off, devloop.login_reprobe_seconds is null: a "
                                        "login failure parks its account and pages login-<account> at once", None)])

    def test_probe_or_retry_per_chain_command(self):
        self.chains()
        self.config(availability=self.probe([{"command": "agy.sh", "usable": False}]))
        self.assertEqual(self.rows(), [("info", "login re-probe: after 60s: probe (devloop.availability) for "
                                        "agy.sh; retry (no row names it) for done.sh", None)])
        self.config(availability=self.probe([{"command": "agy.sh", "usable": False},
                                             {"member": "done.sh", "usable": True}]))
        self.assertEqual(self.rows(), [("info", "login re-probe: after 60s: probe (devloop.availability) for "
                                        "every chain command", None)])
        self.config(availability=self.probe([{"command": "else.sh", "usable": False}]))
        self.assertEqual(self.rows(), [("info", "login re-probe: after 60s: retry (the failed command runs once "
                                        "more) for every chain command, no devloop.availability row names one",
                                        None)])

    def test_a_failing_probe_means_retry(self):
        self.chains()
        path = os.path.join(self.tmp, "bad-probe.sh")
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\nexit 3\n")
        os.chmod(path, 0o755)
        self.config(availability=path)
        self.assertEqual(self.rows(), [("info", "login re-probe: after 60s: retry (the failed command runs once "
                                        "more) for every chain command while devloop.availability fails (it "
                                        "failed now)", None)])
