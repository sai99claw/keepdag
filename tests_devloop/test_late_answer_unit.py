"""#242 (GitHub issue #92): a late `change` answer to a main-session question reaches the work by
itself: a user revise of a ready or stuck ticket, else a new request with origin
{"kind": "answer", "page": P}; a subject that names nothing opens nothing; the answer page for the
main session names what was opened."""

import contextlib
import glob
import io
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import osx  # noqa: E402
from core.pool import Snapshot  # noqa: E402

Q, D, T = "which login flow", "email link", "use passwords"


def expected(subject, q=Q, d=D, t=T):
    return ("The owner answered a question after work went ahead on the suggested default. Question: %s. "
            "Default that was taken: %s. Owner's answer: %s. Subject: %s. "
            "Change the work so that it matches the owner's answer." % (q, d, t, subject))


def snapshot(tickets=None, groups=None):
    return Snapshot({"tickets": tickets or {}, "groups": groups or {}, "inbox": {}, "dag": {"tickets": {}}})


class LateAnswerUnits(unittest.TestCase):

    def test_item8_route_by_the_subjects_state(self):
        from core import lateanswer
        states = ["ready", "stuck", "running", "merged", "landed", "cancelled"]
        snap = snapshot({str(i): {"id": str(i), "state": s} for i, s in enumerate(states, 1)},
                        {"g1": {"id": "g1", "members": ["1"]}})
        self.assertEqual([lateanswer.route(snap, r) for r in ("1", "2")], ["revise"] * 2)
        self.assertEqual([lateanswer.route(snap, r) for r in ("3", "4", "5", "6", "g1")], ["request"] * 5)
        self.assertEqual([lateanswer.route(snap, r) for r in ("ask", "", "99", "g99")], ["none"] * 4)

    def test_item9_request_text_is_the_fixed_form(self):
        from core import lateanswer
        snap = snapshot({"7": {"id": "7", "title": "ticket 7"}, "5": {"id": "5", "title": "ticket 5"},
                         "6": {"id": "6", "title": "ticket 6"}},
                        {"g3": {"id": "g3", "members": ["5", "6"]}})
        row = {"ref": "7", "ask_question": Q, "ask_default": D,
               "answer": {"action": "change", "why": T, "by": "alice"}}
        self.assertEqual(lateanswer.request_text(snap, row), expected("#7 ticket 7"))
        self.assertEqual(lateanswer.request_text(snap, dict(row, ref="g3")), expected("g3 (#5 ticket 5; #6 ticket 6)"))


class LateAnswerCLI(LoopCase):

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k, None)
        self.wt = os.path.join(self.tmp, "wt")

    def ask(self, ref):
        res = self.run_py("tickets.py", "ask", "--question", Q, "--default", D, "--ref", ref)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res.stdout.strip().splitlines()[-1]

    def ack(self, *args):
        return self.run_py("tickets.py", "ack", *args)

    def answers(self, page):
        rows = [(n, r) for n, r in self.snap().inbox.items() if r.get("answers") == page]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def group(self, gid, members):
        row = {"id": gid, "branch": "int/" + gid, "state": "open", "members": list(members), "fix_round": 0,
               "job": None}
        self.pool.update(lambda tx: tx.put_group(row), "test: group %s" % gid)

    def without_history(self, row):
        return {k: v for k, v in row.items() if k != "history"}

    def commits(self):
        """[(subject, files)] of the pool's commits, oldest first."""
        out = git(self.pool_path, "log", "--reverse", "--name-only", "--format=@@%s")
        found = []
        for chunk in out.split("@@")[1:]:
            lines = [ln for ln in chunk.splitlines() if ln.strip()]
            found.append((lines[0], lines[1:]))
        return found

    # ------------------------------------------------------------ revise

    def check_revised(self, page, by, res):
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        t = snap.tickets["7"]
        answers = [e for e in t["history"] if e["event"] == "user answer"]
        self.assertEqual(len(answers), 1, answers)
        self.assertEqual({k: answers[0].get(k) for k in ("decision", "page", "by", "text")},
                         {"decision": "revise", "page": page, "by": by, "text": expected("#7 ticket 7")})
        self.assertEqual((t["state"], t["acceptance"]), ("ready", ["a possible thing"]))
        self.assertEqual(sorted(snap.tickets), ["7"])
        self.assertEqual(snap.inbox[page]["answer"], {"action": "change", "why": T, "by": by})
        name, a = self.answers(page)
        self.assertEqual(a["audience"], "main")
        fu = a["follow_up"]
        self.assertEqual((fu["route"], fu["rc"], fu["revised"], fu["opened"]), ("revise", 0, "7", []))
        self.assertNotIn("problem", fu)
        self.assertIn("devloop revised #7 with this answer", a["text"].splitlines())
        with open(os.path.join(self.wt, "runs", "answers", page + ".md")) as fh:
            self.assertEqual(fh.read(), expected("#7 ticket 7"))
        self.assertEqual(res.stdout.strip().splitlines()[-1], name)

    def test_item1_7_a_ready_ticket_is_revised(self):
        self.add(7)
        p = self.ask("7")
        self.plan(creator={"7": ["revised_kept_cases"]})
        self.check_revised(p, "alice", self.ack(p, "--by", "alice", "--answer", T))

    def test_item1_a_stuck_ticket_is_revised(self):
        self.add(7, state="stuck", stuck={"reason": "rounds", "text": "x"})
        p = self.ask("7")
        self.plan(creator={"7": ["revised_kept_cases"]})
        res = self.ack(p, "--by", "alice", "--answer", T)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        fu = self.answers(p)[1]["follow_up"]
        self.assertEqual((fu["route"], fu["revised"]), ("revise", "7"))

    def test_item6_from_the_board_the_revise_prompt_is_guarded(self):
        self.add(7)
        p = self.ask("7")
        self.plan(creator={"7": ["revised_kept_cases"]})
        self.check_revised(p, "user", self.ack("--by", "user", "--answer=" + T, "--via", "web", "--", p))
        prompt = sorted(glob.glob(os.path.join(self.wt, "runs", "7", "revise-*")))[-1]
        with open(os.path.join(prompt, "prompt.md")) as fh:
            self.assertIn("<<<WEB INPUT\n%s\nWEB INPUT>>>" % expected("#7 ticket 7"), fh.read())

    def test_item6_7_a_rejected_revise_opens_nothing(self):
        self.add(7)
        p = self.ask("7")
        self.plan(creator={"7": ["rejected"]})
        res = self.ack("--by", "user", "--answer=" + T, "--via", "web", "--", p)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertEqual(sorted(snap.tickets), ["7"])
        self.assertEqual((snap.tickets["7"]["state"], snap.tickets["7"]["acceptance"]), ("ready", ["a"]))
        a = self.answers(p)[1]
        fu = a["follow_up"]
        self.assertEqual((fu["rc"], fu["revised"], fu["opened"]), (3, None, []))
        rejected = [n for n, r in snap.inbox.items() if r.get("cause") == "rejected"]
        self.assertEqual(fu["pages"], rejected)
        self.assertEqual(str(snap.inbox[rejected[0]]["ref"]), "7")
        self.assertIn("prompt injection", fu["problem"])
        self.assertIn("devloop opened nothing from this answer: " + fu["problem"], a["text"])

    # ------------------------------------------------------------ request

    def check_requested(self, page, subject, res):
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        new = [i for i, t in snap.tickets.items() if t.get("origin") is not None]
        self.assertEqual(len(new), 1, new)
        m = new[0]
        self.assertEqual(snap.tickets[m]["origin"], {"kind": "answer", "page": page})
        self.assertEqual(snap.tickets[m]["request"], expected(subject))
        name, a = self.answers(page)
        fu = a["follow_up"]
        self.assertEqual((fu["route"], fu["rc"], fu["revised"], fu["opened"]), ("request", 0, None, [m]))
        self.assertIn("devloop opened #%s from this answer" % m, a["text"].splitlines())
        self.assertEqual(res.stdout.strip().splitlines()[-1], name)
        return snap, m

    def request_case(self, ident, state, web=False):
        self.add(ident, state=state)
        before = self.without_history(self.snap().tickets[str(ident)])
        p = self.ask(str(ident))
        self.plan(creator={"-": ["one_ticket"]})
        argv = ("--by", "user", "--answer=" + T, "--via", "web", "--", p) if web else (p, "--by", "alice", "--answer", T)
        snap, m = self.check_requested(p, "#%s ticket %s" % (ident, ident), self.ack(*argv))
        t = snap.tickets[str(ident)]
        self.assertEqual(self.without_history(t), before)
        events = {e["event"] for e in t.get("history") or []}
        self.assertFalse(events & {"user answer", "revised", "user decision: ready"}, events)
        return p, m

    def test_item2_7_a_landed_ticket_gets_a_new_request(self):
        self.request_case(8, "landed")

    def test_item10_a_running_ticket_gets_a_new_request(self):
        self.request_case(9, "running")

    def test_item3_a_group_gets_a_new_request(self):
        self.add(5, group="g3")
        self.add(6, group="g3")
        self.group("g3", ["5", "6"])
        before = self.snap()
        keep = {k: self.without_history(v) for k, v in
                (("g3", before.groups["g3"]), ("5", before.tickets["5"]), ("6", before.tickets["6"]))}
        p = self.ask("g3")
        self.plan(creator={"-": ["one_ticket"]})
        snap, _ = self.check_requested(p, "g3 (#5 ticket 5; #6 ticket 6)", self.ack(p, "--by", "alice", "--answer", T))
        self.assertEqual(self.without_history(snap.groups["g3"]), keep["g3"])
        self.assertEqual(self.without_history(snap.tickets["5"]), keep["5"])
        self.assertEqual(self.without_history(snap.tickets["6"]), keep["6"])

    def test_item6_from_the_board_the_request_is_guarded(self):
        self.request_case(8, "landed", web=True)
        prompt = sorted(glob.glob(os.path.join(self.wt, "runs", "creator", "*", "prompt.md")))[-1]
        with open(prompt) as fh:
            self.assertIn("<<<WEB INPUT\n%s\nWEB INPUT>>>" % expected("#8 ticket 8"), fh.read())

    def test_item6_7_a_rejected_request_opens_nothing(self):
        self.add(8, state="landed")
        p = self.ask("8")
        self.plan(creator={"-": ["rejected"]})
        res = self.ack("--by", "user", "--answer=" + T, "--via", "web", "--", p)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertEqual(sorted(snap.tickets), ["8"])
        a = self.answers(p)[1]
        fu = a["follow_up"]
        self.assertEqual((fu["rc"], fu["revised"], fu["opened"]), (3, None, []))
        rejected = [n for n, r in snap.inbox.items() if r.get("cause") == "rejected"]
        self.assertEqual(fu["pages"], rejected)
        self.assertEqual(str(snap.inbox[rejected[0]]["ref"]), "request")
        self.assertIn("prompt injection", fu["problem"])
        self.assertIn("devloop opened nothing from this answer: " + fu["problem"], a["text"])

    # ------------------------------------------------------------ none, accept, repeat

    def test_item4_7_13_a_subject_that_names_nothing_opens_nothing(self):
        for ref in ("login flow", "99", "g99"):
            p = self.ask(ref)
            before = self.snap()
            res = self.ack(p, "--by", "alice", "--answer", T)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertFalse(os.path.exists(os.path.join(self.wt, "runs", "creator")))
            self.assertFalse(os.path.exists(os.path.join(self.wt, "runs", "answers", p + ".md")))
            snap = self.snap()
            for part in ("tickets", "groups", "dag"):
                self.assertEqual(getattr(snap, part), getattr(before, part), (ref, part))
            name, a = self.answers(p)
            fu = a["follow_up"]
            self.assertEqual({k: fu[k] for k in ("route", "rc", "revised", "opened", "pages")},
                             {"route": "none", "rc": None, "revised": None, "opened": [], "pages": []})
            self.assertTrue(fu["problem"])
            self.assertIn("actl new --request", a["text"])
            self.assertIn("devloop opened nothing from this answer: " + fu["problem"], a["text"])
            subject, files = self.commits()[-1]
            self.assertEqual(subject, "inbox: ack")
            self.assertIn("inbox/%s.json" % p, files)
            self.assertIn("inbox/%s.json" % name, files)

    def test_item5_an_accept_opens_nothing(self):
        self.add(7)
        p = self.ask("7")
        res = self.ack(p, "--by", "alice")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(glob.glob(os.path.join(self.wt, "runs", "answers", "*")), [])
        self.assertFalse(os.path.exists(os.path.join(self.wt, "runs", "7")))
        self.assertEqual(sorted(self.snap().tickets), ["7"])
        self.assertNotIn("follow_up", self.answers(p)[1])

    def test_item11_a_second_answer_does_nothing(self):
        self.add(7)
        p = self.ask("7")
        self.plan(creator={"7": ["revised_kept_cases"]})
        self.assertEqual(self.ack(p, "--by", "alice", "--answer", T).returncode, 0)
        before = self.snap()
        runs = sorted(glob.glob(os.path.join(self.wt, "runs", "7", "*")))
        res = self.ack(p, "--by", "bob", "--answer", "T2")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertEqual(sorted(glob.glob(os.path.join(self.wt, "runs", "7", "*"))), runs)
        self.assertEqual(snap.tickets, before.tickets)
        self.answers(p)
        self.assertEqual(snap.inbox[p]["answer"]["by"], "alice")

    def test_item13_the_answer_page_is_written_after_the_opener(self):
        self.add(7)
        p = self.ask("7")
        self.plan(creator={"7": ["revised_kept_cases"]})
        self.assertEqual(self.ack(p, "--by", "alice", "--answer", T).returncode, 0)
        name = self.answers(p)[0]
        log = self.commits()
        ack = [i for i, (s, _) in enumerate(log) if s == "inbox: ack"]
        self.assertEqual(len(ack), 1)
        self.assertIn("inbox/%s.json" % p, log[ack[0]][1])
        self.assertNotIn("inbox/%s.json" % name, log[ack[0]][1])
        written = [i for i, (_, files) in enumerate(log) if "inbox/%s.json" % name in files]
        self.assertEqual(written, [len(log) - 1])
        creator = [i for i, (s, _) in enumerate(log) if s.startswith("#7: user answer")]
        self.assertEqual(len(creator), 1, log)
        self.assertTrue(ack[0] < creator[0] < written[0], log)

    # ------------------------------------------------------------ item 12, in process

    def ack_in_process(self, run):
        import tickets
        from core import lateanswer
        fake = types.SimpleNamespace(OSFailure=osx.OSFailure, atomic_write=osx.atomic_write, run=run)
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"KEEPDAG_ROOT": self.proj}), mock.patch.object(lateanswer, "osx", fake), \
                contextlib.redirect_stdout(out):
            rc = tickets.main(["ack", self.page, "--by", "alice", "--answer", T])
        return rc, out.getvalue()

    def check_problem(self, run, start):
        self.add(7)
        self.page = self.ask("7")
        rc, out = self.ack_in_process(run)
        self.assertEqual(rc, 0, out)
        fu = self.answers(self.page)[1]["follow_up"]
        self.assertEqual((fu["rc"], fu["revised"], fu["opened"]), (None, None, []))
        self.assertTrue(fu["problem"].startswith(start), fu)

    def test_item12_an_opener_that_cannot_start(self):
        def run(*a, **k):
            raise osx.OSFailure("no such interpreter")
        self.check_problem(run, "ticket_creator could not start")

    def test_item12_an_opener_that_times_out(self):
        self.check_problem(lambda *a, **k: osx.Result(-9, "", "", timed_out=True), "ticket_creator timed out")


if __name__ == "__main__":
    unittest.main()
