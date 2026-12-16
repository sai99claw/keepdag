"""#45: a ticket with verify "manual" has no verifier and no red check; its group, once its
regression is green, waits on a decision page (diff summary, devloop.preview_command's output)
and lands after `actl tickets ready gN`. hard_block still stops it first."""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git  # noqa: E402

sys.path.insert(0, LOOP)
import ticket_creator  # noqa: E402
import ticket_issuer  # noqa: E402
from core import osx, pages  # noqa: E402
from core.config import Config  # noqa: E402


class FieldUnits(unittest.TestCase):
    class Snap:
        tickets, dag, groups = {}, {}, {}

    @staticmethod
    def ticket(**extra):
        t = {"key": "new-1", "title": "t", "objective": "o", "acceptance": ["a"], "needs_verifier": False,
             "complexity": "simple", "token_estimate": 1000}
        t.update(extra)
        return t

    def problems(self, t):
        return [p for p in ticket_creator.check_new({"tickets": [t], "dag": {}}, self.Snap())
                if "verify" in p]

    def test_verify_is_optional_and_takes_tests_or_manual(self):
        self.assertEqual(self.problems(self.ticket()), [])
        self.assertEqual(self.problems(self.ticket(verify="tests")), [])
        self.assertEqual(self.problems(self.ticket(verify="manual")), [])

    def test_other_values_are_refused(self):
        self.assertEqual(self.problems(self.ticket(verify="eyes")),
                         ['tickets[0]: "verify" must be "tests" or "manual", or left out'])

    def test_manual_with_a_verifier_is_refused(self):
        got = self.problems(self.ticket(verify="manual", needs_verifier=True))
        self.assertEqual(len(got), 1, got)
        self.assertIn('set "needs_verifier" to false', got[0])

    def test_verify_is_an_opener_field(self):
        self.assertIn("verify", ticket_creator.EDITABLE)
        self.assertIn("verify", ticket_issuer.BRIEF_KEYS)

    def test_has_verifier(self):
        self.assertTrue(ticket_issuer.has_verifier({}))
        self.assertTrue(ticket_issuer.has_verifier({"verify": "tests"}))
        self.assertFalse(ticket_issuer.has_verifier({"needs_verifier": False}))
        self.assertFalse(ticket_issuer.has_verifier({"needs_verifier": True, "verify": "manual"}))


class ManualLanding(LoopCase):
    def manual(self, ident=1, **extra):
        self.add(ident, needs_verifier=False, verify="manual", **extra)

    def verifier_calls(self, ident=1):
        path = os.path.join(os.path.dirname(self.plan_path), "count-verifier-%s" % ident)
        if not os.path.exists(path):
            return 0
        with open(path) as fh:
            return int(fh.read())

    def manual_page(self, gid="g1"):
        rows = [(n, r) for n, r in self.snap().inbox.items() if r["kind"] == "decision" and r["ref"] == gid]
        self.assertEqual(len(rows), 1, self.snap().inbox)
        return rows[0]

    def test_no_verifier_no_red_check_and_landing_waits_for_the_page(self):
        self.manual()
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.verifier_calls(), 0)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "merged")
        self.assertIsNone(git(self.proj, "branch", "--list", "t/1-cases") or None)
        self.assertNotIn("cases ready", [h.get("event") for h in t.get("history") or []])
        g = self.snap().groups["g1"]
        self.assertEqual(g["state"], "stuck")
        self.assertEqual(g["manual_wait"], g["verified_sha"])
        self.assertIn("regression started", [h.get("event") for h in g["history"]])
        self.assertFalse(self.main_has("impl_1.txt"))
        self.assertFalse(os.path.exists(self.released))
        name, row = self.manual_page()
        self.assertIn("verify: manual", row["text"])
        self.assertIn("#1 ticket 1", row["text"])
        self.assertIn("impl_1.txt", row["text"])             # the diff summary
        self.assertIn("Preview: none", row["text"])
        self.assertEqual(pages.problems("g1", row), [])
        self.assertEqual([o["action"] for o in row["options"]], ["group-ready", "group-cancel"])
        # a second run does not land it or write a second page
        self.assertEqual(self.controller().returncode, 0)
        self.assertEqual(self.snap().groups["g1"]["state"], "stuck")
        self.manual_page()

        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--page", name)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("manual check approved", res.stdout)
        g = self.snap().groups["g1"]
        self.assertEqual((g["state"], g.get("manual_wait")), ("verified", None))
        self.assertTrue(self.snap().inbox[name]["acked"])
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.state(1), "landed")
        self.assertTrue(self.main_has("impl_1.txt"))
        with open(self.released) as fh:
            self.assertEqual(fh.read().split(), ["g1", "1"])
        regressions = [h for h in self.snap().groups["g1"]["history"] if h.get("event") == "regression started"]
        self.assertEqual(len(regressions), 1, "the approval does not run the regression again")

    def test_a_group_without_manual_tickets_lands_as_before(self):
        self.add(1, needs_verifier=False)
        self.assertEqual(self.controller().returncode, 0)
        self.assertEqual(self.state(1), "landed")
        self.assertEqual(self.inbox_kinds().count("decision"), 0)

    def test_hard_block_still_stops_a_manual_ticket_first(self):
        self.manual()
        self.plan(worker={"1": ["touch_decisions"]})
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "hard_block"))
        self.assertFalse(self.main_has("impl_1.txt"))
        self.assertNotIn("manual_wait", self.snap().groups.get("g1") or {})

    def test_preview_command_output_appears_on_the_page(self):
        self.config(preview_command="echo file://$PWD/impl_1.txt")
        git(self.proj, "commit", "-q", "-am", "config")
        self.manual()
        self.assertEqual(self.controller().returncode, 0)
        _, row = self.manual_page()
        tree = os.path.join(self.tmp, "wt", "preview-g1")
        self.assertRegex(row["text"], r"\nPreview: file://\S*/preview-g1/impl_1\.txt\n")
        self.assertTrue(os.path.isfile(os.path.join(tree, "impl_1.txt")), "the preview tree is at the verified sha")

    def test_cancelling_a_waiting_group_removes_its_preview_tree(self):
        self.config(preview_command="echo file://$PWD/impl_1.txt")
        git(self.proj, "commit", "-q", "-am", "config")
        self.manual()
        self.assertEqual(self.controller().returncode, 0)
        name, _ = self.manual_page()
        tree = os.path.join(self.tmp, "wt", "preview-g1")
        self.assertTrue(os.path.isdir(tree))
        res = self.run_py("tickets.py", "cancel", "--by", "user", "g1", "--why", "not wanted", "--page", name)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.snap().groups["g1"]["state"], "cancelled")
        self.assertFalse(os.path.exists(tree), "the preview tree goes with the group")
        self.assertNotIn("preview-g1", git(self.proj, "worktree", "list"))

    def test_the_board_offers_landing_not_re_verifying(self):
        import board_data
        import board_render
        self.manual()
        self.assertEqual(self.controller().returncode, 0)
        name, _ = self.manual_page()
        snap = self.snap()
        self.assertEqual(board_data.group_category(snap, snap.groups["g1"]), "decision")
        card = next(c for c in board_data.waiting_cards(snap, time.time()) if c["subject"] == "g1")
        self.assertTrue(card["manual"])
        self.assertIn("看過了就落地", card["want"])
        self.assertNotIn("重驗,", card["want"])
        self.assertEqual(board_data.act_label(card, "group-ready"), board_data.MANUAL_READY_LABEL)
        form = board_render.render_act_form(card, board_data.card_actions(snap, card))
        options = board_render.render_options(card, True)
        for html_text in (form, options):
            self.assertIn(board_data.MANUAL_READY_LABEL, html_text)
            self.assertNotIn(board_data.ACT_LABELS["group-ready"], html_text)
        # a stuck group that does not wait for the manual check keeps the re-verify wording
        g = dict(snap.groups["g1"])
        g.pop("manual_wait")
        self.pool.update(lambda tx: tx.put_group(g), "test: a plain stuck group")
        snap = self.snap()
        self.assertIn("帶著你的話重驗", board_data.card_want(snap, "group", "g1"))
        card = next(c for c in board_data.waiting_cards(snap, time.time()) if c["subject"] == "g1")
        self.assertFalse(card["manual"])
        self.assertEqual(board_data.act_label(card, "group-ready"), board_data.ACT_LABELS["group-ready"])

    def test_a_failing_preview_command_is_named_and_the_page_still_comes(self):
        self.config(preview_command="echo broken; exit 4")
        git(self.proj, "commit", "-q", "-am", "config")
        self.manual()
        self.assertEqual(self.controller().returncode, 0)
        _, row = self.manual_page()
        self.assertIn("Preview: devloop.preview_command failed (rc 4", row["text"])
        self.assertIn("broken", row["text"])


class PreviewConfig(LoopCase):
    def test_preview_command_must_be_null_or_a_command(self):
        self.config(preview_command=3)
        with self.assertRaises(osx.OSFailure) as cm:
            Config(self.proj)
        self.assertIn("devloop.preview_command", str(cm.exception))
        self.config(preview_command=None)
        self.assertIsNone(Config(self.proj).values["preview_command"])


if __name__ == "__main__":
    unittest.main()
