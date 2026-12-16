"""Release resume: `actl release resume` ends the pause; the controller releases only the newest landed sha."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HOME, LOOP, LoopCase, git  # noqa: E402
from core.gitx import Git  # noqa: E402
import release_switch  # noqa: E402

STAMP = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"


class T191Acceptance(LoopCase):
    """Ticket #191: resume ends the pause; the newest held group is released once, older ones superseded."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]

    # ------------------------------------------------------------ helpers

    def sw(self, *args):
        return self.run_py("release_switch.py", *args, timeout=60)

    def sw_ok(self, *args):
        res = self.sw(*args)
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

    def group(self, gid):
        return self.snap().groups.get(gid) or {}

    def pages(self, ref=None, kind=None):
        return [r for r in self.snap().inbox.values()
                if (ref is None or r.get("ref") == ref) and (kind is None or r.get("kind") == kind)]

    def released_text(self):
        if not os.path.exists(self.released):
            return None
        with open(self.released) as fh:
            return fh.read()

    @staticmethod
    def release_line(gid, sha):
        return ("release of %s (%s) starts at the controller's next tick (start one with `actl run` when none runs)"
                % (gid, sha[:12]))

    def assert_superseded(self, gid, by):
        g = self.group(gid)
        self.assertEqual(g.get("release"), "superseded", g)
        sup = g.get("release_superseded") or {}
        self.assertEqual(sup.get("by"), by, g)
        self.assertRegex(str(sup.get("at")), STAMP)
        evs = [e for e in g.get("history") or [] if e.get("event") == "release superseded"]
        self.assertTrue(evs, g.get("history"))
        self.assertEqual(evs[-1].get("by"), by, evs)

    def held_two(self):
        self.sw_ok("pause", "--by", "tester")
        self.add(1)
        self.add(2, deps=["1"], verify="alone")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.group("g1").get("release"), "held", self.group("g1"))
        self.assertEqual(self.group("g2").get("release"), "held", self.group("g2"))
        return self.group("g2")["landed_sha"]

    def ctl(self):
        import ticket_controller
        from core.config import Config
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = False
        return c

    # ------------------------------------------------------------ (a) items 1, 2, 4

    def test_a_resume_keeps_the_newest_held_and_the_controller_releases_it_once(self):
        g2_sha = self.held_two()
        before = self.pool_head()
        res = self.sw("resume", "--by", "tester")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "releases resumed (pause 1 ended)", self.release_line("g2", g2_sha), "superseded: g1"])
        rel = self.rel()
        self.assertIsNone(rel["paused"])
        self.assertEqual(rel["pauses"], 1)
        last = dict(rel["history"][-1])
        self.assertRegex(str(last.pop("at", None)), STAMP)
        self.assertEqual(last, {"event": "resumed", "id": 1, "by": "tester", "release": "g2", "superseded": ["g1"]})
        self.assertEqual(git(self.pool_path, "log", "-1", "--format=%s"), "release: resumed")
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD~1"), before)
        self.assert_superseded("g1", "g2")
        self.assertEqual(self.group("g2").get("release"), "held")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.released_text(), "g2 2\n")
        self.assertEqual(self.group("g2").get("release"), "ok", self.group("g2"))
        first = [p["text"].split("\n")[0] for p in self.pages(ref="g2", kind="landed")]
        self.assertTrue([ln for ln in first if ln.startswith("group g2 landed and released: #2 (%s)" % g2_sha[:12])],
                        first)
        self.assertEqual(self.group("g1").get("release"), "superseded")

    # ------------------------------------------------------------ (b) N released on purpose

    def test_b_newest_released_on_purpose_leaves_nothing_to_release(self):
        g2_sha = self.held_two()
        res = self.run_py("tickets.py", "release", "--by", "user", "g2", timeout=120)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        res = self.sw("resume")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "releases resumed (pause 1 ended)",
            "nothing to release: g2 (%s), the newest group landed during the pause, had its release run on purpose "
            "(ok)" % g2_sha[:12],
            "superseded: g1"])
        last = self.rel()["history"][-1]
        self.assertEqual(last.get("event"), "resumed")
        self.assertIsNone(last.get("release"), last)
        self.assertIsNone(last.get("by"), last)
        self.assertEqual(last.get("superseded"), ["g1"])
        self.assert_superseded("g1", "g2")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.released_text(), "g2 2\n")

    # ------------------------------------------------------------ (c) the older one released on purpose

    def test_c_older_released_on_purpose_is_not_superseded(self):
        g2_sha = self.held_two()
        res = self.run_py("tickets.py", "release", "--by", "user", "g1", timeout=120)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        res = self.sw("resume")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "releases resumed (pause 1 ended)", self.release_line("g2", g2_sha)])
        last = self.rel()["history"][-1]
        self.assertEqual((last.get("release"), last.get("superseded")), ("g2", []), last)
        self.assertEqual(self.group("g1").get("release"), "ok")
        self.assertEqual(self.group("g2").get("release"), "held")

    # ------------------------------------------------------------ (d) nothing held

    def test_d_nothing_held(self):
        self.sw_ok("pause")
        res = self.sw("resume")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.splitlines(), ["releases resumed (pause 1 ended)", "nothing was held"])
        last = self.rel()["history"][-1]
        self.assertEqual(last.get("event"), "resumed")
        self.assertIsNone(last.get("release"), last)
        self.assertEqual(last.get("superseded"), [], last)
        self.assertIsNone(self.rel()["paused"])

    # ------------------------------------------------------------ (e) item 3

    def test_e_resume_when_not_paused_is_refused_and_writes_nothing(self):
        head = self.pool_head()
        res = self.sw("resume")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertEqual(res.stderr.strip().splitlines(), ["release_switch: releases are not paused"])
        self.assertEqual(self.pool_head(), head)
        self.assertFalse(os.path.exists(self.rel_path()))
        self.sw_ok("pause")
        self.sw_ok("resume")                       # the positive request on the same pool goes through
        head, data = self.pool_head(), self.rel_bytes()
        res = self.sw("resume")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertEqual(res.stderr.strip().splitlines(), ["release_switch: releases are not paused"])
        self.assertEqual(self.pool_head(), head)
        self.assertEqual(self.rel_bytes(), data)

    # ------------------------------------------------------------ (f) item 5

    def test_f_a_landing_while_not_paused_supersedes_held_groups(self):
        sha = git(self.proj, "rev-parse", "main")
        self.add(9, state="landed", group="g0", landed_sha=sha)
        self.pool.update(lambda tx: tx.put_group({
            "id": "g0", "state": "landed", "landed_sha": sha, "branch": "int/g0", "members": ["9"],
            "release": "held", "release_held": {"pause": 1, "at": "2026-11-28T10:00:00Z"}, "job": None,
            "fix_round": 0, "created": "2026-11-28T09:00:00Z"}), "test: g0 held")
        git(self.proj, "branch", "int/g1", sha)
        self.add(1, state="merged", group="g1", merged_sha=sha)
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "verified", "verified_sha": sha, "branch": "int/g1", "members": ["1"],
            "job": None, "fix_round": 0}), "test: g1 verified")
        c = self.ctl()
        c.land(self.snap().groups["g1"])
        proc = c.children.get("release:g1")
        if proc is not None:
            proc.wait(timeout=60)
        self.assert_superseded("g0", "g1")
        g1 = self.group("g1")
        self.assertEqual(g1.get("release"), "pending", g1)
        self.assertEqual((g1.get("job") or {}).get("kind"), "release", g1)

    # ------------------------------------------------------------ (g) item 6

    def test_g_release_of_a_held_group_does_not_open_a_second_flaky_fix(self):
        sha = git(self.proj, "rev-parse", "main")
        self.add(1, state="landed", group="g1", landed_sha=sha)
        log = os.path.join(self.tmp, "wt", "runs", "release", "g1.log")
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "landed", "landed_sha": sha, "branch": "int/g1", "members": ["1"],
            "release": "pending", "release_log": log, "job": None, "fix_round": 0,
            "release_held": {"pause": 1, "at": "2026-11-28T10:00:00Z"},
            "history": [{"at": "2026-11-28T10:00:00Z", "event": "flaky: 1 id",
                         "flaky": [{"id": "test_x.Case.test_y", "message": "boom"}]}]}), "test: g1 landed")
        out = os.path.join(self.tmp, "out-ok.json")
        with open(out, "w") as fh:
            json.dump({"ok": True, "text": "x", "sha": sha}, fh)
        c = self.ctl()
        with mock.patch.object(c, "flaky_fix", return_value="#77") as ff:
            c.after_release("g1", {"kind": "release", "out": out}, 0)
        ff.assert_not_called()
        g1 = self.group("g1")
        self.assertEqual(g1.get("release"), "ok", g1)
        self.assertNotIn("release_held", g1, "a finished release is no longer held")
        pages = self.pages(ref="g1", kind="landed")
        self.assertEqual(len(pages), 1, self.snap().inbox)
        self.assertEqual(pages[0]["text"].split("\n")[-1], "flaky (passed when run again): test_x.Case.test_y (boom)")

    # ------------------------------------------------------------ (h) item 7

    def test_h_each_pause_pages_once(self):
        self.sw_ok("pause")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.sw_ok("resume")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.group("g1").get("release"), "ok", self.group("g1"))
        self.sw_ok("pause")
        self.add(2)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        pages = self.pages(ref="g2")
        self.assertEqual(len(pages), 1, self.snap().inbox)
        self.assertEqual(pages[0]["kind"], "landed")
        second = pages[0]["text"].split("\n")[1]
        self.assertTrue(second.startswith("paused "), second)
        self.assertIn("(pause 2)", second)

    # ------------------------------------------------------------ (i) item 8

    def test_i_help_and_docstring_name_resume(self):
        help_out = subprocess.run([os.path.join(HOME, "bin", "actl"), "--help"], cwd=self.proj, env=self.env,
                                  capture_output=True, text=True, timeout=60).stdout.split("\n")
        rows = [ln for ln in help_out if ln.startswith("  release pause|resume")]
        self.assertEqual(len(rows), 1, help_out)
        self.assertIn("devloop/release_switch.py", rows[0])
        import ast
        with open(os.path.join(LOOP, "release_switch.py")) as fh:
            doc = ast.get_docstring(ast.parse(fh.read())) or ""
        self.assertIn("resume", doc)

    # ------------------------------------------------------------ (j) item 1, ancestry

    def test_j_newest_is_by_ancestry_not_id_creation_or_stamp(self):
        self.sw_ok("pause")
        c1 = git(self.proj, "rev-parse", "main")
        git(self.proj, "commit", "-q", "--allow-empty", "-m", "later")
        c2 = git(self.proj, "rev-parse", "main")
        self.add(1, state="landed", group="g1", landed_sha=c2)
        self.add(2, state="landed", group="g2", landed_sha=c1)

        def change(tx):
            tx.put_group({"id": "g1", "state": "landed", "release": "held", "landed_sha": c2,
                          "release_held": {"pause": 1, "at": "2026-11-28T10:00:00Z"},
                          "created": "2026-11-28T09:00:00Z", "members": ["1"], "branch": "int/g1",
                          "job": None, "fix_round": 0})
            tx.put_group({"id": "g2", "state": "landed", "release": "held", "landed_sha": c1,
                          "release_held": {"pause": 1, "at": "2026-11-28T11:00:00Z"},
                          "created": "2026-11-28T09:30:00Z", "members": ["2"], "branch": "int/g2",
                          "job": None, "fix_round": 0})
        self.pool.update(change, "test: two held groups")
        res = self.sw("resume")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "releases resumed (pause 1 ended)", self.release_line("g1", c2), "superseded: g2"])
        self.assert_superseded("g2", "g1")
        self.assertEqual(self.group("g1").get("release"), "held")


class Newest(LoopCase):
    def setUp(self):
        super().setUp()
        self.c1 = git(self.proj, "rev-parse", "main").strip()
        git(self.proj, "commit", "-q", "--allow-empty", "-m", "later")
        self.c2 = git(self.proj, "rev-parse", "main").strip()
        self.git = Git(self.proj)

    def test_an_unresolvable_sha_is_older_than_every_other(self):
        bad = "0" * 40
        for order in (["g1", "g2"], ["g2", "g1"]):
            self.assertEqual(release_switch.newest_of(order, {"g1": bad, "g2": self.c1}, self.git), "g2")
            self.assertEqual(release_switch.newest_of(order, {"g1": None, "g2": self.c1}, self.git), "g2")
        self.assertEqual(release_switch.newest_of(["g3", "g1", "g2"], {"g1": self.c1, "g2": self.c2, "g3": bad},
                                                  self.git), "g2")


if __name__ == "__main__":
    unittest.main()
