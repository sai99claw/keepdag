"""Release pause: `actl release pause` holds the release of every group that lands while paused."""

import glob
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HOME, LOOP, LoopCase, git  # noqa: E402
from core import osx, release_pause  # noqa: E402,F401
from core import pool as pool_mod  # noqa: E402
from core.pool import Snapshot  # noqa: E402

STAMP = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"


class T190Acceptance(LoopCase):
    """Ticket #190: a pool-level release pause switch."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]

    # ------------------------------------------------------------ helpers

    def pause(self, *args):
        return self.run_py("release_switch.py", "pause", *args, timeout=60)

    def assert_paused_ok(self, *args):
        res = self.pause(*args)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    def rel_path(self):
        return os.path.join(self.pool_path, "release.json")

    def rel(self):
        with open(self.rel_path()) as fh:
            return json.load(fh)

    def rel_bytes(self):
        with open(self.rel_path(), "rb") as fh:
            return fh.read()

    def pool_head(self):
        return git(self.pool_path, "rev-parse", "HEAD")

    def wait_for(self, cond, seconds, what):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return
            time.sleep(0.05)
        self.fail("not within %s s: %s" % (seconds, what))

    def group(self, gid):
        return self.snap().groups.get(gid) or {}

    def pages(self, ref=None, kind=None):
        return [r for r in self.snap().inbox.values()
                if (ref is None or r.get("ref") == ref) and (kind is None or r.get("kind") == kind)]

    @staticmethod
    def third_line(gid):
        return ("groups that land while releases stay paused are held without another page; "
                "`actl release resume` releases the newest landed sha once; "
                "`actl tickets release %s` releases one group now" % gid)

    def held_events(self, g):
        return [e for e in g.get("history", []) if e.get("event") == "release held"]

    def assert_held(self, gid, n=1):
        g = self.group(gid)
        self.assertEqual(g.get("state"), "landed", g)
        self.assertEqual(g.get("release"), "held", g)
        self.assertEqual((g.get("release_held") or {}).get("pause"), n, g)
        self.assertIsNone(g.get("job"), g)
        evs = self.held_events(g)
        self.assertTrue(evs, g.get("history"))
        self.assertEqual(evs[-1].get("pause"), n, evs)
        self.assertFalse([e for e in g.get("history", []) if e.get("event") == "release started"], g.get("history"))
        return g

    def start_forever(self):
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_controller.py"), "--forever"],
                                cwd=self.proj, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)

        def stop():
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.communicate(timeout=60)
                except subprocess.TimeoutExpired:
                    pass
        self.addCleanup(stop)
        return proc

    def two_held(self):
        """Setup of case (c): paused, then tickets 1 and 2 land in g1 and g2 in one controller run."""
        self.assert_paused_ok("--reason", "r", "--by", "tester")
        self.add(1)
        self.add(2, deps=["1"], verify="alone")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    # ------------------------------------------------------------ (a) items 1-2

    def test_a_pause_writes_one_commit_and_a_second_pause_is_refused(self):
        before = self.pool_head()
        res = self.assert_paused_ok("--reason", "owner waits", "--by", "tester")
        self.assertEqual(res.stdout.splitlines(), [
            "releases paused (pause 1): landings go on and their releases are held until `actl release resume`"])
        rel = self.rel()
        at = rel["paused"]["at"]
        self.assertRegex(at, STAMP)
        self.assertEqual(rel["paused"], {"id": 1, "at": at, "by": "tester", "reason": "owner waits"})
        self.assertEqual(rel["pauses"], 1)
        self.assertEqual(rel["history"][-1], {"at": at, "event": "paused", "id": 1, "by": "tester",
                                              "reason": "owner waits"})
        self.assertEqual(git(self.pool_path, "log", "-1", "--format=%s"), "release: paused")
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD~1"), before)
        head, data = self.pool_head(), self.rel_bytes()
        res = self.pause()
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertEqual(res.stderr.strip().splitlines(),
                         ["release_switch: releases are already paused (pause 1 since %s)" % at])
        self.assertEqual(self.pool_head(), head)
        self.assertEqual(self.rel_bytes(), data)

    def test_a_no_pool_is_one_release_switch_line_and_exit_2(self):
        # the positive request first: on this setup a pause goes through
        self.assert_paused_ok()
        self.config(pool=os.path.join(self.tmp, "no-such-pool"))
        res = self.pause()
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        lines = res.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertTrue(lines[0].startswith("release_switch: "), lines)

    # ------------------------------------------------------------ (b) item 1 via bin/actl, item 9 help

    def test_b_actl_release_pause_blank_reason_is_null_and_help_lists_it(self):
        res = subprocess.run([os.path.join(HOME, "bin", "actl"), "release", "pause", "--reason", "   "],
                             cwd=self.proj, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        paused = self.rel()["paused"]
        self.assertIsNone(paused["reason"], paused)
        self.assertIsNone(paused["by"], paused)
        help_out = subprocess.run([os.path.join(HOME, "bin", "actl"), "--help"], cwd=self.proj, env=self.env,
                                  capture_output=True, text=True, timeout=60).stdout.split("\n")
        rows = [i for i, ln in enumerate(help_out) if ln.startswith("  release pause")]
        self.assertEqual(len(rows), 1, help_out)
        self.assertIn("devloop/release_switch.py", help_out[rows[0]])
        self.assertTrue(help_out[rows[0] - 1].startswith("  dag dep|move|after"), help_out)

    def test_b_blank_by_counts_as_not_given(self):
        self.assert_paused_ok("--by", " \t ", "--reason", "")
        paused = self.rel()["paused"]
        self.assertIsNone(paused["by"], paused)
        self.assertIsNone(paused["reason"], paused)
        self.assertEqual(self.rel()["history"][-1]["by"], None)

    # ------------------------------------------------------------ (c) items 3, 4, 7 (idle)

    def test_c_groups_landing_while_paused_are_held_with_one_page(self):
        self.two_held()
        self.assertEqual(self.state(1), "landed")
        self.assertEqual(self.state(2), "landed")
        g1 = self.assert_held("g1")
        g2 = self.assert_held("g2")
        self.assertEqual(g2.get("landed_sha"), git(self.proj, "rev-parse", "main"))
        self.assertFalse(os.path.exists(self.released), "a release command ran while paused")
        self.assertEqual(glob.glob(os.path.join(self.tmp, "wt", "runs", "release-job", "*", "result-*.json")), [])
        inbox = list(self.snap().inbox.values())
        self.assertEqual(len(inbox), 1, inbox)
        page = inbox[0]
        self.assertEqual((page["kind"], page["ref"]), ("landed", "g1"))
        at = self.rel()["paused"]["at"]
        self.assertEqual(page["text"].split("\n"), [
            "group g1 landed: #1 (%s); its release is held because releases are paused" % g1["landed_sha"][:12],
            "paused %s (pause 1); by: tester; reason: r" % at,
            self.third_line("g1")])
        self.assertFalse(self.pages(ref="g2"))
        self.assertFalse(self.pages(kind="idle"))

    # ------------------------------------------------------------ (d) item 3 without restart

    def test_d_a_pause_applies_to_a_running_forever_controller(self):
        proc = self.start_forever()
        self.add(1)
        self.wait_for(lambda: self.group("g1").get("release") == "ok" or proc.poll() is not None, 120,
                      "g1 released")
        self.assertEqual(self.group("g1").get("release"), "ok", "the controller ended before g1 was released")
        self.assert_paused_ok()
        self.add(2)
        self.wait_for(lambda: (self.group("g2").get("state") == "landed" and self.group("g2").get("release") not in
                               (None, "pending")) or proc.poll() is not None, 120, "g2 landed")
        g2 = self.group("g2")
        self.assertEqual((g2.get("state"), g2.get("release")), ("landed", "held"), g2)
        with open(self.released) as fh:
            self.assertEqual(fh.read(), "g1 1\n")
        # the group's state and its landed page are separate pool commits: wait for the page
        self.wait_for(lambda: self.pages(ref="g2", kind="landed"), 30, "g2's landed page")
        pages = self.pages(ref="g2", kind="landed")
        self.assertEqual(len(pages), 1, self.snap().inbox)
        self.assertEqual(pages[0]["text"].split("\n")[0],
                         "group g2 landed: #2 (%s); its release is held because releases are paused"
                         % g2["landed_sha"][:12])
        proc.terminate()
        proc.communicate(timeout=60)

    # ------------------------------------------------------------ (e) item 7, a running job

    def test_e_a_release_already_running_runs_to_its_end(self):
        started, go = os.path.join(self.tmp, "started"), os.path.join(self.tmp, "go")
        self.config(release="touch %s; while [ ! -f %s ]; do sleep 0.1; done; echo $DEVLOOP_GROUP >> %s"
                    % (started, go, self.released))
        proc = self.start_forever()
        self.add(1)
        self.wait_for(lambda: os.path.exists(started) or proc.poll() is not None, 120, "the release started")
        self.assertTrue(os.path.exists(started), "the controller ended before the release started")
        self.assert_paused_ok()
        open(go, "w").close()
        self.wait_for(lambda: self.group("g1").get("release") not in (None, "pending") or proc.poll() is not None,
                      120, "g1's release collected")
        self.assertEqual(self.group("g1").get("release"), "ok", self.group("g1"))
        pages = self.pages(ref="g1", kind="landed")
        self.assertEqual(len(pages), 1, self.snap().inbox)
        self.assertTrue(pages[0]["text"].split("\n")[0].startswith("group g1 landed and released: "), pages)
        proc.terminate()
        proc.communicate(timeout=60)

    # ------------------------------------------------------------ (f) item 7, tickets release

    def test_f_tickets_release_runs_one_held_group_and_keeps_the_pause(self):
        self.two_held()
        held = self.group("g1").get("release_held")
        self.assertEqual((held or {}).get("pause"), 1, self.group("g1"))
        data = self.rel_bytes()
        res = self.run_py("tickets.py", "release", "--by", "user", "g1", timeout=120)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        with open(self.released) as fh:
            self.assertEqual(fh.read(), "g1 1\n")
        g1 = self.group("g1")
        self.assertEqual(g1.get("release"), "ok", g1)
        self.assertEqual(g1.get("release_held"), held)
        self.assertEqual(self.group("g2").get("release"), "held")
        self.assertEqual(self.rel_bytes(), data)
        pages = [p for p in self.pages(ref="g1", kind="landed") if p["text"].startswith("group g1 released (re-run): ")]
        self.assertEqual(len(pages), 1, self.snap().inbox)

    # ------------------------------------------------------------ (g) item 6

    def rc1_fixture(self):
        sha = git(self.proj, "rev-parse", "main")
        self.add(1, state="landed", group="g1", landed_sha=sha)
        log = os.path.join(self.tmp, "wt", "runs", "release", "g1.log")
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "landed", "landed_sha": sha, "branch": "int/g1", "members": ["1"],
            "release": "pending", "release_log": log, "job": None, "fix_round": 0}), "test: g1 landed")
        self.add(9, state="stuck", stuck={"reason": "decision", "text": "x"},
                 origin={"kind": "release", "group": "g0", "sha": "0" * 40})
        return sha

    def ctl(self):
        import ticket_controller
        from core.config import Config
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = False
        return c

    def test_g_rc1_while_paused_holds_the_run_once_more(self):
        sha = self.rc1_fixture()
        self.assert_paused_ok()
        at = self.rel()["paused"]["at"]
        out = os.path.join(self.tmp, "out-rc1.json")
        with open(out, "w") as fh:
            json.dump({"ok": False, "text": "rc 1\nx"}, fh)
        c = self.ctl()
        with mock.patch.object(c, "start_release") as start:
            c.after_release("g1", {"kind": "release", "out": out}, 1)
        start.assert_not_called()
        g = self.group("g1")
        self.assertEqual(g.get("release"), "held", g)
        self.assertIsNone(g.get("job"), g)
        self.assertEqual(g.get("release_rerun"), {"fix_tickets": [], "fix_open": ["9"], "line": "fix ticket already open: #9"})
        self.assertEqual((g.get("release_held") or {}).get("pause"), 1, g)
        evs = self.held_events(g)
        self.assertEqual(len(evs), 1, g.get("history"))
        self.assertEqual((evs[0].get("pause"), evs[0].get("line")), (1, "fix ticket already open: #9"))
        pages = self.pages(ref="g1", kind="landed")
        self.assertEqual(len(pages), 1, self.snap().inbox)
        self.assertEqual(pages[0]["text"].split("\n"), [
            "group g1 (%s): its release exited 1 and the run once more is held because releases are paused" % sha[:12],
            "fix ticket already open: #9",
            "paused %s (pause 1); by: -; reason: -" % at,
            self.third_line("g1")])
        # the pause ends: the resumed release is still the one run more, with its rc-1 context
        self.pool.update(lambda tx: tx.write("release.json", dict(self.rel(), paused=None)), "test: resumed")
        c = self.ctl()
        with mock.patch.object(c, "start_release") as start:
            c.finish_jobs(self.snap())
        start.assert_called_once_with("g1", sha, ["1"], rerun=g["release_rerun"], release="pending")

    # ------------------------------------------------------------ (h) item 5

    def test_h_a_held_landing_gets_flaky_fix_and_its_page_the_flaky_line(self):
        sha = git(self.proj, "rev-parse", "main")
        git(self.proj, "branch", "int/g1", sha)
        self.add(1, state="merged", group="g1", merged_sha=sha)
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "verified", "verified_sha": sha, "branch": "int/g1", "members": ["1"],
            "job": None, "fix_round": 0,
            "history": [{"at": "2026-11-28T10:00:00Z", "event": "flaky: 1 id",
                         "flaky": [{"id": "test_x.Case.test_y", "message": "boom"}]}]}), "test: g1 verified")
        self.assert_paused_ok()
        c = self.ctl()
        with mock.patch.object(c, "flaky_fix", return_value="#77") as ff:
            c.land(self.snap().groups["g1"])
        g = self.group("g1")
        self.assertEqual(ff.call_count, 1, ff.call_args_list)
        self.assertEqual(ff.call_args[1].get("landing"), ["1"])
        self.assertEqual(ff.call_args[0][1], g.get("landed_sha"))
        self.assertEqual(g.get("release"), "held", g)
        pages = self.pages(ref="g1", kind="landed")
        self.assertEqual(len(pages), 1, self.snap().inbox)
        self.assertEqual(pages[0]["text"].split("\n")[-1],
                         "flaky (passed when run again): test_x.Case.test_y (boom) - fix ticket: #77")
        self.assertNotIn("release:g1", c.children)

    # ------------------------------------------------------------ (i) item 8

    def test_i_release_pause_module_and_pool_read_release_json(self):
        self.assertTrue(os.path.isfile(os.path.join(LOOP, "core", "release_pause.py")))
        from core import release_pause
        bare = pool_mod.Snapshot({"dag": {"tickets": {}}, "tickets": {}, "groups": {}, "inbox": {}, "lessons": {},
                                  "memory_state": {}})
        self.assertIsNone(release_pause.paused(bare))
        self.assertIsNone(release_pause.paused(self.snap()))
        self.assertEqual(self.snap().raw.get("release"), {})
        self.assert_paused_ok("--reason", "x")
        self.assertEqual(release_pause.paused(self.snap()), self.rel()["paused"])
        self.assertEqual(self.snap().raw["release"], self.rel())
        obj = {"pauses": 7, "history": [], "paused": None}
        got = self.pool.update(lambda tx: (tx.write("release.json", obj), tx.data.raw["release"])[1], "test")
        self.assertEqual(got, obj)
        self.assertEqual(self.rel(), obj)

    # ------------------------------------------------------------ (j) item 9

    def test_j_docstring_names_the_pause(self):
        path = os.path.join(LOOP, "release_switch.py")
        self.assertTrue(os.path.isfile(path))
        import ast
        with open(path) as fh:
            doc = ast.get_docstring(ast.parse(fh.read())) or ""
        self.assertIn("pause", doc)


class PausedRecord(unittest.TestCase):
    def test_paused_of_odd_records(self):
        for rel in (None, {}, {"paused": None}, {"paused": "yes"}, []):
            self.assertIsNone(release_pause.paused(Snapshot({"release": rel})), rel)
        self.assertIsNone(release_pause.paused(object()))
        self.assertEqual(release_pause.paused(Snapshot({"release": {"paused": {"id": 2}}})), {"id": 2})


class Switch(LoopCase):
    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]

    def rel(self):
        with open(os.path.join(self.pool_path, "release.json")) as fh:
            return json.load(fh)

    def test_blank_by_is_null_and_the_ids_count_on_after_a_cleared_pause(self):
        res = self.run_py("release_switch.py", "pause", "--by", "  ", "--reason", "x", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.rel()["paused"]["by"], self.rel()["paused"]["reason"]), (None, "x"))
        rec = dict(self.rel(), paused=None)       # what a later resume leaves (not this ticket's command)
        self.pool.update(lambda tx: tx.write("release.json", rec), "test: resumed")
        res = self.run_py("release_switch.py", "pause", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.rel()["paused"]["id"], self.rel()["pauses"]), (2, 2))
        self.assertEqual([r["id"] for r in self.rel()["history"]], [1, 2])


class Hold(LoopCase):
    """land() and after_release() while paused: held, one page per pause."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]
        self.sha = git(self.proj, "rev-parse", "main").strip()

    def test_rc1_not_paused_still_runs_once_more(self):
        import ticket_controller
        from unittest import mock
        from core.config import Config
        self.add(1, state="landed", group="g1", landed_sha=self.sha)
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "landed", "landed_sha": self.sha, "branch": "int/g1", "members": ["1"],
            "release": "pending", "release_log": "x.log", "job": None, "fix_round": 0}), "test")
        out = os.path.join(self.tmp, "out.json")
        with open(out, "w") as fh:
            json.dump({"ok": False, "text": "rc 1\nx"}, fh)
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        with mock.patch.object(c, "release_fix", return_value={"fix_tickets": [], "fix_open": ["9"], "line": "l"}), \
                mock.patch.object(c, "start_release") as start:
            c.after_release("g1", {"kind": "release", "out": out}, 1)
        start.assert_called_once_with("g1", self.sha, ["1"], rerun={"fix_tickets": [], "fix_open": ["9"], "line": "l"})
        self.assertNotIn("release_held", self.snap().groups["g1"])


class ReleaseOwnership(LoopCase):
    """F-01, F-07: only the job whose stamp is the group's job writes that release's outcome; a pause
    committed after a snapshot holds the release instead of starting it; a queued release under a
    pause is held, so resume supersedes it like any other held group."""
    CLAIM = {"kind": "release", "stamp": {"pid": 1, "host": "h", "boot": "b", "started": "s"},
             "out": None, "by": "tickets release"}
    RERUN = {"fix_tickets": [], "fix_open": ["9"], "line": "fix ticket already open: #9"}
    LOST = "release outcome not recorded: the job was re-claimed"

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]
        self.sha = git(self.proj, "rev-parse", "main").strip()
        self.add(1, state="landed", group="g1", landed_sha=self.sha)
        self.mine = {"kind": "release", "stamp": {"pid": 2, "host": "h", "boot": "b", "started": "s"},
                     "out": os.path.join(self.tmp, "out.json")}
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "landed", "landed_sha": self.sha, "branch": "int/g1", "members": ["1"],
            "release": "pending", "release_log": "x.log", "job": self.mine, "fix_round": 0}), "test: g1")

    def ctl(self):
        import ticket_controller
        from core.config import Config
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = False
        return c

    def result(self, ok, text):
        with open(self.mine["out"], "w") as fh:
            json.dump({"ok": ok, "text": text}, fh)

    def claim(self):
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], job=self.CLAIM)), "test: CLI claim")

    def pause(self):
        return self.pool.update(lambda tx: release_pause.pause(tx, "u", "r"), "test: paused")

    def g(self, gid="g1"):
        return self.snap().groups[gid]

    def pages(self, gid="g1"):
        return [r for r in self.snap().inbox.values() if r.get("ref") == gid]

    def test_rc1_claimed_during_the_fix_ticket_writes_no_outcome_and_starts_no_rerun(self):
        for paused in (False, True):
            with self.subTest(paused=paused):
                self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], job=self.mine)), "test: reset")
                if paused:
                    self.pause()
                self.result(False, "rc 1\nx")
                c = self.ctl()

                def fix(*a, **k):
                    self.claim()                # `tickets release gN` while the opener runs
                    return dict(self.RERUN)
                with mock.patch.object(c, "release_fix", side_effect=fix), \
                        mock.patch.object(c, "start_release") as start, \
                        mock.patch.object(c, "flaky_fix", return_value=None):
                    c.after_release("g1", self.mine, 1)
                start.assert_not_called()
                g = self.g()
                self.assertEqual((g["job"], g["release"]), (self.CLAIM, "pending"))
                self.assertNotIn("release_held", g)
                self.assertNotIn("release_rerun", g)
                self.assertEqual(g["history"][-1]["event"], self.LOST)
                self.assertEqual(self.pages(), [])

    def test_a_collected_outcome_does_not_overwrite_a_newer_claim(self):
        for ok in (True, False):
            with self.subTest(ok=ok):
                self.claim()
                self.result(ok, "" if ok else "rc 86\nx")
                self.ctl().after_release("g1", self.mine, 0 if ok else 86)
                g = self.g()
                self.assertEqual((g["job"], g["release"]), (self.CLAIM, "pending"))
                self.assertEqual(g["history"][-1]["event"], self.LOST)
                self.assertEqual(self.pages(), [])

    def test_a_pause_after_the_snapshot_holds_the_release_instead_of_starting_it(self):
        import ticket_controller
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], job=None)), "test: no job")
        c = self.ctl()
        marks = []

        def spawn(*a, **k):
            marks.append(self.pause())          # committed between the caller's snapshot and the write
            return mock.Mock(pid=4250)
        with mock.patch.object(ticket_controller.osx, "spawn", side_effect=spawn), \
                mock.patch("controller.release.osx.kill_tree") as kill, \
                mock.patch.object(c, "flaky_fix", return_value=None):
            self.assertFalse(c.start_release("g1", self.sha, ["1"], rerun=dict(self.RERUN)))
        kill.assert_called_once_with(4250)
        self.assertEqual(c.children, {})
        g = self.g()
        self.assertFalse(g.get("job"))
        self.assertEqual((g["release"], g["release_held"]["pause"]), ("held", marks[0]["id"]))
        self.assertEqual(g["release_rerun"], self.RERUN)
        self.assertEqual([p["kind"] for p in self.pages()], ["landed"])
        c.finish_jobs(self.snap())             # held, so not "pending without a job" (lost)
        self.assertEqual(self.g()["release"], "held")

    def test_a_queued_release_under_a_pause_is_held_and_resume_supersedes_it(self):
        import ticket_controller
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], job=None,
                                                      release_queued={"rerun": None, "release": None})), "test: q")
        mark = self.pause()
        c = self.ctl()
        with mock.patch.object(ticket_controller.osx, "spawn") as spawn, \
                mock.patch.object(c, "flaky_fix", return_value=None):
            c.finish_jobs(self.snap())
        spawn.assert_not_called()
        g = self.g()
        self.assertEqual((g["release"], g["release_held"]["pause"]), ("held", mark["id"]))
        self.assertNotIn("release_queued", g)
        self.assertEqual([p["kind"] for p in self.pages()], ["landed"])
        # g2 lands during the pause (held, no page of its own), then resume: g1 superseded by g2
        git(self.proj, "commit", "-q", "--allow-empty", "-m", "g2")
        sha2 = git(self.proj, "rev-parse", "main").strip()

        def g2(tx):
            grp = {"id": "g2", "state": "landed", "landed_sha": sha2, "branch": "int/g2", "members": [],
                   "release": "pending", "release_log": "y.log", "job": None, "fix_round": 0}
            release_pause.hold(tx, grp, mark)
            tx.put_group(grp)
        self.pool.update(g2, "test: g2 held")
        res = self.pool.update(lambda tx: release_pause.resume(tx, "u", lambda cands: "g2"), "test: resumed")
        self.assertEqual((res["release"], res["superseded"]), ("g2", ["g1"]))
        with mock.patch.object(ticket_controller.osx, "spawn", return_value=mock.Mock(pid=4251)) as spawn:
            c.finish_jobs(self.snap())
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args[0][0][3], "g2")
        self.assertEqual(self.g()["release"], "superseded")

    def test_a_queued_rerun_held_under_a_pause_keeps_its_one_run_more(self):
        import ticket_controller
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], job=None,
                                                      release_queued={"rerun": dict(self.RERUN), "release": None})),
                         "test: queued rerun")
        self.pause()
        c = self.ctl()
        with mock.patch.object(ticket_controller.osx, "spawn") as spawn, \
                mock.patch.object(c, "flaky_fix", return_value=None):
            c.start_queued_release()
        spawn.assert_not_called()
        g = self.g()
        self.assertEqual((g["release"], g["release_rerun"]), ("held", self.RERUN))
        self.pool.update(lambda tx: release_pause.resume(tx, "u", lambda cands: cands[-1]), "test: resumed")
        with mock.patch.object(ticket_controller.osx, "spawn", return_value=mock.Mock(pid=4252)) as spawn:
            c.finish_jobs(self.snap())
        spawn.assert_called_once()
        g = self.g()
        self.assertTrue(g["job"]["rerun"])
        self.assertEqual(g["release_rerun"], self.RERUN)


if __name__ == "__main__":
    unittest.main()
