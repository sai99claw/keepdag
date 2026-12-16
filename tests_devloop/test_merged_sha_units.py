"""#93: a ticket's merged write records merged_sha; a group whose branch lost a merged member's
code goes stuck at PR ready and at landing instead of landing it; actl doctor lists landed
tickets whose code is not in main."""

import os
import re
import sys
import unittest
from unittest import mock

from loop_harness import LOOP, LoopCase, git
from core import merged, osx
from core.config import Config
from core.gitx import Git

sys.path.insert(0, os.path.join(os.path.dirname(LOOP), "scripts"))
import doctor  # noqa: E402


class Case(LoopCase):

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    def ctl(self):
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = True
        c.jobs = []
        c._start_job = lambda gid, kind, argv, out, **kw: c.jobs.append((gid, kind))
        c.start_issuer = lambda ident, gid: None
        c.follow_phase(self.snap())
        return c

    def commits(self, branch, names):
        """One commit per name on `branch` (made from main), in a temporary worktree; their shas."""
        git(self.proj, "branch", branch, "main")
        wt = os.path.join(self.tmp, "wt-" + branch.replace("/", "-"))
        git(self.proj, "worktree", "add", "-q", wt, branch)
        shas = []
        for name in names:
            with open(os.path.join(wt, name + ".txt"), "w") as fh:
                fh.write(name + "\n")
            git(wt, "add", name + ".txt")
            git(wt, "commit", "-q", "-m", name)
            shas.append(git(wt, "rev-parse", "HEAD"))
        git(self.proj, "worktree", "remove", "--force", wt)
        return shas

    def fixture(self, state, lose_b=False, legacy_a=False):
        """gK with #1 (A) and #2 (B) merged, A's then B's commit on int/gK; `lose_b` resets int/gK
        to A's commit; `legacy_a` writes A with no merged_sha but its t/1 evidence."""
        base = git(self.proj, "rev-parse", "main")
        self.sha_a, self.sha_b = self.commits("int/gK", ["a", "b"])
        if lose_b:
            git(self.proj, "update-ref", "refs/heads/int/gK", self.sha_a)
        head = git(self.proj, "rev-parse", "int/gK")
        if legacy_a:
            git(self.proj, "branch", "t/1", self.sha_a)
            self.add(1, state="merged", group="gK", target="int/gK", branch_base={"t/1": base})
        else:
            self.add(1, state="merged", group="gK", target="int/gK", merged_sha=self.sha_a)
        self.add(2, state="merged", group="gK", target="int/gK", merged_sha=self.sha_b)
        g = {"id": "gK", "branch": "int/gK", "state": state, "members": ["1", "2"], "fix_round": 0,
             "job": None, "created": "2026-12-01T00:00:00Z", "history": []}
        if state == "verified":
            g["verified_sha"] = head
        self.pool.update(lambda tx: tx.put_group(g), "test: group gK")
        self.before = set(self.snap().inbox)

    def new_pages(self):
        snap = self.snap()
        return [row for name, row in snap.inbox.items()
                if name not in self.before and row.get("kind") == "decision" and row.get("ref") == "gK"
                and not row.get("acked")]

    def page_text(self, row):
        return row["text"]

    def assert_stuck_naming(self, main_before, ident, sha):
        snap = self.snap()
        self.assertEqual(git(self.proj, "rev-parse", "main"), main_before)
        self.assertEqual(snap.groups["gK"]["state"], "stuck")
        for i in ("1", "2"):
            self.assertEqual(snap.ticket(i)["state"], "merged")
            self.assertNotIn("landed_sha", snap.ticket(i))
        rows = self.new_pages()
        self.assertEqual(len(rows), 1, rows)
        lines = self.page_text(rows[0]).splitlines()
        want = "#%s merged_sha %s" % (ident, sha[:12]) if sha else "#%s merged_sha none" % ident
        self.assertTrue(any(line.startswith(want) for line in lines), lines)
        other = "2" if ident == "1" else "1"
        self.assertFalse(any(line.startswith("#%s merged_sha" % other) for line in lines), lines)

    def assert_landed_contain(self):
        """A5: every landed ticket's merged_sha is an ancestor of its landed_sha."""
        for t in self.snap().tickets.values():
            if t.get("state") == "landed":
                self.assertTrue(Git(self.proj).is_ancestor(t["merged_sha"], t["landed_sha"]), t["id"])


class Record(Case):

    def test_a1_an_issuer_merge_records_the_head_it_moved_the_target_to(self):
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "landed")
        self.assertEqual(t["merged_sha"], git(self.proj, "rev-parse", "refs/heads/t/1"))
        repo = Git(self.proj)
        self.assertTrue(repo.is_ancestor(t["merged_sha"], "refs/heads/" + t["target"]))
        self.assertTrue(repo.is_ancestor(t["merged_sha"], t["landed_sha"]))

    def test_a2_record_with_and_without_sha(self):
        t = merged.record({"id": "1", "state": "running"}, "int/g1", [], sha="abc", found="x")
        self.assertEqual(t["merged_sha"], "abc")
        t = merged.record({"id": "1", "state": "running"}, "int/g1", [])
        self.assertNotIn("merged_sha", t)

    def test_a2_the_recovered_write_records_the_t_head_found_in_the_target(self):
        self.add(1)
        git(self.proj, "branch", "int/g1", "main")
        base = git(self.proj, "rev-parse", "int/g1")
        (one,) = self.commits("t/1", ["one"])
        git(self.proj, "update-ref", "refs/heads/int/g1", one, base)
        t = dict(self.snap().ticket("1"), state="running", group="g1", target="int/g1", round=1,
                 claimed_at=osx.now(), branch_base={"t/1": base})
        g = {"id": "g1", "branch": "int/g1", "state": "open", "members": ["1"], "fix_round": 0, "job": None}

        def change(tx):
            tx.put_group(g)
            tx.put_ticket(t)
        self.pool.update(change, "test: running")
        self.ctl()._release_orphan("1")
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "merged")
        self.assertEqual(t["merged_sha"], git(self.proj, "rev-parse", "refs/heads/t/1"))


class Missing(Case):

    def test_unknown_sha_counts_as_missing_and_present_ones_do_not(self):
        a, b = self.commits("int/gK", ["a", "b"])
        repo = Git(self.proj)
        tickets = [{"id": "1", "merged_sha": a}, {"id": "2", "merged_sha": "0" * 40},
                   {"id": "3", "merged_sha": b}]
        self.assertEqual(merged.missing(repo, tickets, a), [("2", "0" * 40), ("3", b)])
        self.assertEqual(merged.missing(repo, tickets[:1] + tickets[2:], b), [])

    def test_no_merged_sha_falls_back_to_in_target(self):
        base = git(self.proj, "rev-parse", "main")
        (a,) = self.commits("int/gK", ["a"])
        repo = Git(self.proj)
        t = {"id": "1", "target": "int/gK", "branch_base": {"t/1": base}, "merged_sha": None}
        self.assertEqual(merged.missing(repo, [t], a), [("1", None)])
        git(self.proj, "branch", "t/1", a)
        self.assertEqual(merged.missing(repo, [t], a), [])
        self.assertEqual(merged.missing_lines([("1", None), ("2", a)]),
                         ["#1 merged_sha none (merged before merged_sha was recorded; t/1 is not in its target)",
                          "#2 merged_sha %s" % a[:12]])

    def test_landed_losses(self):
        (x,) = self.commits("side", ["x"])
        repo = Git(self.proj)
        main = git(self.proj, "rev-parse", "main")
        git(self.proj, "branch", "t/3", main)
        tickets = [{"id": "1", "state": "landed", "merged_sha": main},
                   {"id": "2", "state": "landed", "merged_sha": x},
                   {"id": "3", "state": "landed"},
                   {"id": "4", "state": "landed"},
                   {"id": "5", "state": "merged", "merged_sha": x}]
        self.assertEqual(merged.landed_losses(repo, tickets, main), ([("2", x[:12], "merged_sha")], ["4"], 3))


class Landing(Case):

    def test_a3_a5_a_lost_merge_stops_the_landing(self):
        self.fixture("verified", lose_b=True)
        main = git(self.proj, "rev-parse", "main")
        c = self.ctl()
        c.land(self.snap().groups["gK"])
        self.assert_stuck_naming(main, "2", self.sha_b)
        self.assertEqual(c.jobs, [])
        self.assertEqual(self.snap().groups["gK"]["history"][-1]["event"],
                         "merged code missing from int/gK at %s: #2" % self.sha_a[:12])
        self.assert_landed_contain()

    def test_a4_a5_all_code_present_lands_as_before(self):
        self.fixture("verified")
        self.ctl().land(self.snap().groups["gK"])
        snap = self.snap()
        self.assertEqual(snap.groups["gK"]["state"], "landed")
        self.assertEqual([snap.ticket(i)["state"] for i in ("1", "2")], ["landed", "landed"])
        self.assertEqual(git(self.proj, "rev-parse", "main"), snap.groups["gK"]["landed_sha"])
        self.assertEqual(self.new_pages(), [])
        self.assert_landed_contain()

    def test_a7_a_legacy_member_with_its_t_branch_in_the_target_lands(self):
        self.fixture("verified", legacy_a=True)
        self.ctl().land(self.snap().groups["gK"])
        self.assertEqual(self.snap().groups["gK"]["state"], "landed")

    def test_a7_a_legacy_member_without_evidence_blocks_the_landing(self):
        self.fixture("verified", legacy_a=True)
        git(self.proj, "branch", "-D", "t/1")
        main = git(self.proj, "rev-parse", "main")
        self.ctl().land(self.snap().groups["gK"])
        self.assert_stuck_naming(main, "1", None)

    def test_a8_a5_explore_does_not_land_a_lost_merge(self):
        self.config(phase="explore")
        self.fixture("pr", lose_b=True)
        main = git(self.proj, "rev-parse", "main")
        c = self.ctl()
        c.advance_groups(self.snap())
        self.assert_stuck_naming(main, "2", self.sha_b)
        self.assert_landed_contain()


class PrReady(Case):

    def test_a6_a_lost_merge_stops_close_open(self):
        self.fixture("open", lose_b=True)
        main = git(self.proj, "rev-parse", "main")
        self.ctl().close_open("gK")
        self.assert_stuck_naming(main, "2", self.sha_b)

    def test_a6_all_code_present_goes_to_pr(self):
        self.fixture("open")
        self.ctl().close_open("gK")
        g = self.snap().groups["gK"]
        self.assertEqual(g["state"], "pr")
        self.assertEqual(g["history"][-1]["event"], "all tickets merged or stuck: PR ready")
        self.assertEqual(self.new_pages(), [])

    def test_a7_legacy_member_with_evidence_goes_to_pr(self):
        self.fixture("open", legacy_a=True)
        self.ctl().close_open("gK")
        self.assertEqual(self.snap().groups["gK"]["state"], "pr")

    def test_a7_legacy_member_without_evidence_blocks_close_open(self):
        self.fixture("open", legacy_a=True)
        git(self.proj, "branch", "-D", "t/1")
        main = git(self.proj, "rev-parse", "main")
        self.ctl().close_open("gK")
        self.assert_stuck_naming(main, "1", None)


class Doctor(Case):

    def landed(self, ident, **fields):
        self.add(ident, state="landed", group="g1", target="int/g1", **fields)

    def parts(self, text):
        lost, _, rest = text.partition("; not checkable")
        return set(re.findall(r"#(\d+)\b", lost)), set(re.findall(r"#(\d+)\b", rest))

    def build(self):
        git(self.proj, "commit", "-q", "--allow-empty", "-m", "x")
        self.main = git(self.proj, "rev-parse", "main")
        (self.side,) = self.commits("side", ["y"])
        git(self.proj, "branch", "t/3", self.main)
        self.landed(1, merged_sha=self.main, landed_sha=self.main)
        self.landed(2, merged_sha=self.side, landed_sha=self.main)
        self.landed(3, landed_sha=self.main)
        self.landed(4, landed_sha=self.main)
        self.add(5, state="merged", group="g2", target="int/g2", merged_sha=self.side)

    def test_a9_no_pool_or_no_landed_ticket_gives_no_row(self):
        self.add(5, state="merged")
        self.assertEqual(doctor.landed_rows(self.proj), [])
        self.config(pool=os.path.join(self.tmp, "no-pool"))
        self.assertEqual(doctor.landed_rows(self.proj), [])

    def test_a9_a_landed_ticket_whose_code_is_not_in_main_is_a_warning(self):
        self.build()
        rows = doctor.landed_rows(self.proj)
        self.assertEqual(len(rows), 1)
        sev, text, fix = rows[0]
        self.assertEqual(sev, "warning")
        self.assertTrue(text.startswith("landed tickets whose code is not in main: "), text)
        self.assertIn("#2 (merged_sha %s)" % self.side[:12], text)
        self.assertEqual(self.parts(text), ({"2"}, {"4"}))
        self.assertIn("actl new --request", fix)

    def test_a9_all_in_main_is_info(self):
        self.build()
        git(self.proj, "merge", "-q", "--no-edit", "side")
        sev, text, fix = doctor.landed_rows(self.proj)[0]
        self.assertEqual(sev, "info")
        self.assertTrue(text.startswith("landed tickets in main: 3 checked; not checkable "
                                        "(no merged_sha, no t/<N>): #4"), text)
        self.assertIsNone(fix)

    def test_a9_a_t_branch_not_in_main_is_named(self):
        self.build()
        (v,) = self.commits("t/6", ["v"])
        self.landed(6, landed_sha=self.main)
        sev, text, _ = doctor.landed_rows(self.proj)[0]
        self.assertEqual(sev, "warning")
        self.assertIn("#6 (t/6 %s)" % v[:12], text)
        self.assertEqual(self.parts(text), ({"2", "6"}, {"4"}))


if __name__ == "__main__":
    unittest.main()
