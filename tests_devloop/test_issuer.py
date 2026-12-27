"""the issuer: rounds and feedback, cases, revisions, frozen tickets, hard_block of the own change, interrupted issuer cost rows, timeout and recovery"""

import calendar
import glob
import html
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, BARE_AGENT, HERE, HOME, LOOP, ROLES, TESTS, GitIsolatedCase, LoopCase, git, own_origin  # noqa: E402,F401
from core import dag as dagmod  # noqa: E402
from core import osx, pages  # noqa: E402
from core import pool as pool_mod  # noqa: E402
from core.pool import Pool, shown_state, TICKET_STATES  # noqa: E402


class RoundsAndFeedback(LoopCase):
    def test_failing_cases_send_the_worker_back_and_round_two_lands(self):
        self.add(1)
        self.plan(worker={"1": ["wrong", "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "landed")
        self.assertEqual(t["round"], 2)

    def test_the_verifier_clone_holds_nothing_of_the_worker_branch(self):
        # #43: round 1's cases are refused, so round 2's verifier runs while t/1 has the worker's commit
        self.add(1)
        self.plan(verifier={"1": ["weak", "probe"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2))
        with open(os.path.join(self.tmp, "wt", "runs", "1", "r2-verifier", "probe.json")) as fh:
            probe = json.load(fh)
        self.assertEqual([b.strip("* ") for b in probe["branches"].splitlines()], ["t/1-cases"])
        worker = git(self.proj, "log", "--format=%H", "main", "--", "impl_1.txt").split()
        self.assertTrue(worker)
        for sha in worker:
            self.assertNotIn(sha, probe["log"])
            self.assertNotIn(sha, probe["objects"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "t1-cases")), "the clone was not removed")

    def test_out_of_rounds_is_stuck_and_the_rest_of_the_group_lands(self):
        self.add(1)
        self.add(2)
        self.plan(worker={"1": ["wrong"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "stuck")
        self.assertEqual(self.snap().ticket("1")["stuck"]["reason"], "rounds")
        self.assertEqual(self.state(2), "landed")
        self.assertIn("decision", self.inbox_kinds())

    def test_a_dependent_of_a_stuck_ticket_is_never_dispatched(self):
        self.add(1)
        self.add(2, deps=[1])
        self.plan(worker={"1": ["wrong"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "stuck")
        self.assertEqual(self.state(2), "ready")

    def test_review_fail_is_feedback_like_any_other(self):
        self.add(1, complexity="complex")
        self.plan(reviewer={"1": ["fail", "pass"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2))
        fed = [h for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual([h.get("round") for h in fed], [1])

    def test_a_worker_that_needs_the_user_stops_the_ticket(self):
        self.add(1)
        self.plan(worker={"1": ["blocked"]})
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "decision"))

    def test_touching_hard_block_stops_before_merging(self):
        self.add(1)
        self.plan(worker={"1": ["touch_decisions"]})
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "hard_block"))
        self.assertFalse(self.main_has("impl_1.txt"))


class T100Acceptance(LoopCase):
    """Ticket #100: a round that ended on a merge conflict with the group's target or on a
    cases_wrong revision is free; the issuer stops for rounds after devloop.max_rounds rounds that
    were not free or 2 x max_rounds rounds in all, and the stuck page tallies real and free rounds."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]

    # ------------------------------------------------------------ acceptance 5: free_rounds

    @staticmethod
    def rs(n):
        return {"event": "round start", "round": n}

    @staticmethod
    def fb(n, free):
        h = {"event": "feedback", "round": n}
        if free is not None:
            h["free"] = free
        return h

    def free_rounds(self, t):
        import ticket_issuer
        self.assertTrue(hasattr(ticket_issuer, "free_rounds"), "ticket_issuer.free_rounds is missing")
        return ticket_issuer.free_rounds(t)

    def test_5_free_rounds_counts_free_feedback_events_since_the_last_round_one(self):
        rs, fb = self.rs, self.fb
        cases = [
            ({"round": 3, "history": [rs(1), fb(1, "merge"), rs(2), fb(2, "revision"), rs(3), fb(3, None)]},
             {"merge": 1, "revision": 1, "agent_env": 0, "unmeasured": 0, "red_check": 0}),
            ({"round": 1, "history": [rs(1), fb(1, "merge"), rs(2), fb(2, "merge"),
                                      {"event": "user decision: ready"}, rs(1), fb(1, "revision")]},
             {"merge": 0, "revision": 1, "agent_env": 0, "unmeasured": 0, "red_check": 0}),
            ({"round": 0, "history": [rs(1), fb(1, "merge"), rs(2), fb(2, "merge"),
                                      {"event": "user decision: ready"}]},
             {"merge": 0, "revision": 0, "agent_env": 0, "unmeasured": 0, "red_check": 0}),
            ({"round": 1, "history": [{"event": "round start"}, {"event": "feedback", "round": 1}]},
             {"merge": 0, "revision": 0, "agent_env": 0, "unmeasured": 0, "red_check": 0}),
            ({}, {"merge": 0, "revision": 0, "agent_env": 0, "unmeasured": 0, "red_check": 0}),
        ]
        for t, want in cases:
            with self.subTest(t=t):
                self.assertEqual(self.free_rounds(t), want)

    # ------------------------------------------------------------ end to end (acceptance 1, 2, 8-10)

    def run_loop(self):
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap()

    def decision_texts(self, snap, ident):
        return [row.get("text") or "" for row in snap.inbox.values()
                if row["kind"] == "decision" and row["ref"] == str(ident)]

    @staticmethod
    def feedback_events(t):
        return [h for h in t.get("history") or [] if h.get("event") == "feedback"]

    def test_8_two_tickets_of_a_group_on_the_same_file_one_lands_the_other_gets_free_merge_rounds(self):
        self.config(max_rounds=1)
        self.add(1, group="g1")
        self.add(2, group="g1")
        g = {"id": "g1", "branch": "int/g1", "state": "open", "members": ["1", "2"], "fix_round": 0,
             "job": None, "created": "2026-11-23T00:00:00Z", "history": []}
        self.pool.update(lambda tx: tx.put_group(g), "test: group g1")   # #118: one group, as an opening writes it
        self.plan(worker={"1": ["shared"], "2": ["shared"]})
        snap = self.run_loop()
        states = {i: snap.ticket(i)["state"] for i in ("1", "2")}
        landed = [i for i, s in states.items() if s == "landed"]
        stuck = [i for i, s in states.items() if s == "stuck"]
        self.assertEqual((len(landed), len(stuck)), (1, 1), states)
        t = snap.ticket(stuck[0])
        self.assertEqual((t["stuck"]["reason"], t["round"]), ("rounds", 2), t.get("history"))
        fed = self.feedback_events(t)
        self.assertEqual([h.get("free") for h in fed], ["merge", "merge"], fed)
        texts = self.decision_texts(snap, stuck[0])
        want = "2 rounds used and still not passing (0 real red, 2 free: 2 merge conflict, 0 revision)"
        self.assertTrue(any(want in x for x in texts), texts)

    def test_9_a_cases_wrong_revision_round_is_free_and_the_ticket_lands_in_round_two(self):
        self.config(max_rounds=1)
        self.add(1)
        self.plan(worker={"1": ["revise", "ok"]}, creator={"1": ["revised"]})
        t = self.run_loop().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t.get("history"))
        r1 = [h for h in self.feedback_events(t) if h.get("round") == 1]
        self.assertEqual(len(r1), 1, t.get("history"))
        self.assertEqual(r1[0].get("free"), "revision", r1)

    def test_10_a_free_revision_round_then_a_real_red_is_stuck_at_round_two(self):
        self.config(max_rounds=1)
        self.add(1)
        self.plan(worker={"1": ["revise", "wrong"]}, creator={"1": ["revised"]})
        snap = self.run_loop()
        t = snap.ticket("1")
        self.assertEqual(t["state"], "stuck", t.get("history"))
        self.assertEqual((t["stuck"]["reason"], t["round"]), ("rounds", 2), t.get("history"))
        texts = self.decision_texts(snap, 1)
        want = "2 rounds used and still not passing (1 real red, 1 free: 0 merge conflict, 1 revision)"
        self.assertTrue(any(want in x for x in texts), texts)


class T62Acceptance(LoopCase):
    """hard_block counts only the ticket's own change, not what was merged in from main."""

    def layout(self, main_change, patterns=None, branch_from="int/g1"):
        """int/g1 at the first commit; main one commit ahead (main_change writes it); a checkout
        of t/1 created from branch_from. Returns the checkout path."""
        if patterns is not None:
            path = os.path.join(self.proj, "board", "config.json")
            with open(path) as fh:
                cfg = json.load(fh)
            cfg["hard_block"]["patterns"] = patterns
            with open(path, "w") as fh:
                json.dump(cfg, fh)
        os.makedirs(os.path.join(self.proj, "docs"), exist_ok=True)
        with open(os.path.join(self.proj, "docs", "DECISIONS.md"), "w") as fh:
            fh.write("# decisions\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "--amend", "-m", "init")
        git(self.proj, "branch", "int/g1", "main")
        main_change(self.proj)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "main moves on")
        wt = os.path.join(self.tmp, "t1")
        git(self.proj, "worktree", "add", "-q", wt, "-b", "t/1", branch_from)
        return wt

    def commit(self, wt, rel, line, msg):
        with open(os.path.join(wt, rel), "a") as fh:
            fh.write(line + "\n")
        git(wt, "add", "-A")
        git(wt, "commit", "-q", "-m", msg)

    def hard_block(self, wt):
        import ticket_issuer
        from core.config import Config
        from core.gitx import Git
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        issuer.hard_block(Git(wt))

    def no_stuck(self, wt):
        import ticket_issuer
        try:
            self.hard_block(wt)
        except ticket_issuer.Stuck as e:
            self.fail("hard_block stopped a ticket whose own change is clean: %s %s" % (e.reason, e.text))

    @staticmethod
    def edit_decisions(root):
        with open(os.path.join(root, "docs", "DECISIONS.md"), "a") as fh:
            fh.write("a ruling made on main\n")

    def test_decisions_edit_merged_from_main_does_not_stop(self):
        import ticket_issuer
        wt = self.layout(self.edit_decisions)
        git(wt, "merge", "-q", "--no-edit", "main")
        self.commit(wt, "impl.py", "x = 1", "own work")
        self.no_stuck(wt)
        # the ticket's own edit of the same path still stops it
        self.commit(wt, "docs/DECISIONS.md", "a line from the ticket", "own decisions edit")
        with self.assertRaises(ticket_issuer.Stuck) as cm:
            self.hard_block(wt)
        self.assertEqual(cm.exception.reason, "hard_block")
        self.assertIn("docs/DECISIONS.md", cm.exception.text)

    def test_pattern_line_merged_from_main_does_not_stop(self):
        import ticket_issuer

        def add_mark(root):
            with open(os.path.join(root, "main_code.py"), "a") as fh:
                fh.write("y = 'FORBIDDEN_MARK'\n")
        wt = self.layout(add_mark, patterns=["FORBIDDEN_MARK"])
        git(wt, "merge", "-q", "--no-edit", "main")
        self.commit(wt, "impl.py", "x = 1", "own work")
        self.no_stuck(wt)
        # the ticket's own line with the pattern still stops it
        self.commit(wt, "impl.py", "z = 'FORBIDDEN_MARK'", "own pattern line")
        with self.assertRaises(ticket_issuer.Stuck) as cm:
            self.hard_block(wt)
        self.assertEqual(cm.exception.reason, "hard_block")
        self.assertIn("FORBIDDEN_MARK", cm.exception.text)

    def test_branch_started_from_newer_main_does_not_stop(self):
        wt = self.layout(self.edit_decisions, branch_from="main")
        self.commit(wt, "impl.py", "x = 1", "own work")
        self.no_stuck(wt)


class PageSetsOfIssuerAndWriters(LoopCase):
    """Unit tests of the question sets the issuer, creator and memory writers attach."""

    def test_issuer_stuck_sets_are_valid_and_ordered(self):
        import ticket_issuer
        from core.config import Config
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "5", "int/g1")
        for reason in ("rounds", "timeout", "target", "env", "error", "decision"):
            row = issuer.stuck_ask(reason)
            self.assertEqual(pages.problems("5", row), [], reason)
            self.assertEqual([o["action"] for o in row["options"]], ["retry", "revise", "cancel"])
            self.assertIn("#5", row["question"])
        row = issuer.stuck_ask("hard_block")
        self.assertEqual(pages.problems("5", row), [])
        self.assertEqual([o["action"] for o in row["options"]], ["revise", "approve", "cancel", "retry"])

    def test_rejected_page_carries_one_ack(self):
        import ticket_creator
        ticket_creator.rejected(self.pool, "request", "bad text", "web")
        row = list(self.snap().inbox.values())[0]
        self.assertEqual([o["action"] for o in row["options"]], ["ack"])
        self.assertIn("web", row["question"])
        self.assertEqual(pages.problems("request", row), [])


class T136Acceptance(LoopCase):
    """#136 (issue #16, D-097): the stuck page of a ticket its open group waits for names that group
    and the groups after it in the chain."""

    def setUp(self):
        super().setUp()
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(k, None)

    def page_lines(self, unacked):
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        rows = [r for r in self.snap().inbox.values()
                if r.get("kind") == "decision" and str(r.get("ref")) == "1"
                and (not unacked or not r.get("acked"))]
        self.assertEqual(len(rows), 1, "decision pages about #1: %r" % rows)
        return [ln.strip() for ln in str(rows[0].get("text", "")).splitlines()]

    def test_1_a_dependent_ticket_names_the_group_and_the_next_one(self):
        self.add(1)
        self.add(2, deps=[1])
        self.plan(worker={"1": ["blocked"]})
        lines = self.page_lines(unacked=True)
        self.assertIn("g1 waits for this decision; groups after it in the chain: g2", lines)

    def test_2_a_held_last_group_names_none_after(self):
        import ticket_issuer
        from core.config import Config
        self.add(1, state="running", target="int/g1", group="g1")
        self.add(2, group="g1")

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "state": "open", "members": ["1", "2"],
                          "fix_round": 0, "job": None, "created": osx.now(), "history": []})
        self.pool.update(change, "test: group g1")
        snap = self.snap()
        self.assertEqual(sorted(snap.groups), ["g1"])
        self.assertEqual(snap.ticket("2")["state"], "ready")

        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        issuer.stuck("decision", "need the user")
        self.assertEqual(self.snap().ticket("1")["state"], "stuck")
        # the page is written in the stuck write itself (audit F3)
        calls = [(p["kind"], str(p["ref"]), p["text"]) for _, p in sorted(self.snap().inbox.items())]
        self.assertEqual([c[:2] for c in calls], [("decision", "1")], calls)
        lines = [ln.strip() for ln in calls[0][2].splitlines()]
        self.assertIn("g1 waits for this decision; groups after it in the chain: none", lines)


class Timeout(LoopCase):
    loop_extra = {"issuer_timeout_seconds": 4}

    def test_an_issuer_past_its_time_is_stuck(self):
        self.add(1)
        self.plan(worker={"1": ["sleep"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "timeout"))


class T213Acceptance(LoopCase):
    """#213: agent, issuer and test-run timeout texts name the limit that fired, its value, and the
    seconds run and waited. Expected texts come from the ticket."""

    AGENT_TEXT = (r"(?P<role>\w+) ran out of time and was stopped: its limit was (?P<L>\d+) s \((?P<src>.*)\); "
                  r"(?P<W>\d+) s passed since it started, of which (?P<S>\d+) s waiting for a slot "
                  r"\(devloop\.machine_slots\) and (?P<Q>\d+) s waiting for a quota reset or a parked "
                  r"command, which do not count")
    ISSUER_TEXT = (r"issuer ran longer than (?P<L>\d+) s \(devloop\.issuer_timeout_seconds\): (?P<W>\d+) s "
                   r"passed since it started, of which (?P<S>\d+) s waiting for a slot \(devloop\.machine_slots\) "
                   r"and (?P<Q>\d+) s waiting for a quota reset or a parked command, which do not count"
                   # #78: where the counted time went
                   r"; the time that counts went to agent runs \d+ s( \(.*\))?, the issuer's own test runs "
                   r"\d+ s \(\d+ run\(s\)\) and other work \d+ s \(the opener's revisions, git, worktrees\)")
    NO_WORDS = "machine" + " slot"

    def _round1_feedback(self, ident="1"):
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#%s: round 1 feedback" % ident)
        self.assertTrue(log.split(), "no round 1 feedback commit in the pool history")
        old = json.loads(git(self.pool_path, "show", "%s:tickets/%s.json" % (log.split()[0], ident)))
        self.assertTrue(old.get("feedback"), "round 1 saved no feedback")
        return old["feedback"][-1]

    def _agent_match(self, text):
        # #90: the text ends with the processes the agent left running
        m = re.search(r"(?m)^(?:round \d+: )?" + self.AGENT_TEXT
                      + r"(?:; processes still running when it was stopped: .*)?$", text)
        self.assertIsNotNone(m, "no line of item 1's template in the feedback: %r" % text[-1500:])
        return m

    def _set_config(self, **devloop):
        self.config(**devloop)
        git(self.proj, "commit", "-q", "-am", "config")

    def test_item1_2_worker_past_agent_timeout_names_its_key(self):
        self._set_config(agent_timeout_seconds=3)
        self.add(1, needs_verifier=False)
        self.plan(worker={"1": ["sleep", "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        fb = self._round1_feedback()
        self.assertIn("worker ran out of time and was stopped: its limit was 3 s "
                      "(devloop.agent_timeout_seconds); ", fb)
        m = self._agent_match(fb)
        self.assertEqual((m["role"], m["L"], m["src"]), ("worker", "3", "devloop.agent_timeout_seconds"))
        self.assertGreaterEqual(int(m["W"]), 3)
        self.assertNotIn(self.NO_WORDS, fb)

    def test_item1_2_4_6_worker_stopped_by_issuers_time_left(self):
        self._set_config(agent_timeout_seconds=60, issuer_timeout_seconds=6)
        self.add(1, needs_verifier=False)
        self.plan(worker={"1": ["sleep", "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "timeout"))
        fb = self._round1_feedback()
        # #78: the source also says where the issuer's time went, so the worker does not read as slow
        self.assertIn("(the issuer's time left under devloop.issuer_timeout_seconds (6 s): ", fb)
        m = self._agent_match(fb)
        self.assertEqual(m["role"], "worker")
        self.assertTrue(m["src"].startswith("the issuer's time left under devloop.issuer_timeout_seconds (6 s): "),
                        m["src"])
        self.assertTrue(m["src"].endswith("; this run got only what was left"), m["src"])
        self.assertLessEqual(int(m["L"]), 6)
        self.assertNotIn(self.NO_WORDS, fb)
        stuck = t["stuck"]["text"]
        im = re.fullmatch(self.ISSUER_TEXT, stuck)
        self.assertIsNotNone(im, "issuer stuck text not item 4's template: %r" % stuck[:500])
        self.assertEqual(im["L"], "6")
        self.assertGreaterEqual(int(im["W"]), 6)
        self.assertNotIn(self.NO_WORDS, stuck)
        rows = [r for r in self.snap().inbox.values() if r.get("kind") == "decision"]
        self.assertTrue(any(stuck in str(r.get("text")) for r in rows),
                        "no decision page carries the issuer's stuck text")

    def test_item3_slot_wait_is_reported_and_not_counted(self):
        self._set_config(agent_timeout_seconds=3, machine_slots=1)
        self.add(1, needs_verifier=False)
        self.plan(worker={"1": ["sleep", "ok"]})
        folder = os.path.join(self.tmp, "machine", "slots")
        os.makedirs(folder, exist_ok=True)
        slot = os.path.join(folder, "slot-0")
        open(slot, "a").close()
        ready = os.path.join(self.tmp, "holder-ready")
        # #47: the holder keeps the slot until the worker's live record says it waits for one
        # (state "slot"), then 1.5 s more, instead of a fixed 4 s that a slow controller start used up
        live = os.path.join(self.tmp, "wt", "runs", "live", "*.json")
        holder = subprocess.Popen([sys.executable, "-c",
                                   "import fcntl,glob,json,sys,time\n"
                                   "f=open(sys.argv[1]);fcntl.flock(f,fcntl.LOCK_EX)\n"
                                   "open(sys.argv[2],'w').close()\n"
                                   "def waiting():\n"
                                   "    for p in glob.glob(sys.argv[3]):\n"
                                   "        try:\n"
                                   "            r = json.load(open(p))\n"
                                   "        except (OSError, ValueError):\n"
                                   "            continue\n"
                                   "        if str(r.get('role')).startswith('worker') and r.get('state') == 'slot':\n"
                                   "            return True\n"
                                   "    return False\n"
                                   "end = time.time() + 120\n"
                                   "while not waiting() and time.time() < end:\n"
                                   "    time.sleep(0.05)\n"
                                   "time.sleep(1.5)\n", slot, ready, live])
        self.addCleanup(holder.wait)
        deadline = time.time() + 30
        while not os.path.exists(ready):
            self.assertIsNone(holder.poll(), "the slot holder ended before taking the slot")
            self.assertLess(time.time(), deadline, "the slot holder never took the slot")
            time.sleep(0.05)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        m = self._agent_match(self._round1_feedback())
        S, W, L = int(m["S"]), int(m["W"]), int(m["L"])
        self.assertGreaterEqual(S, 1)
        self.assertGreaterEqual(W, L + S)

    def test_item5_red_check_on_issuers_time_left_says_so(self):
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["run"] = 'case "$PWD" in */red-t1) sleep 60;; esac; %s run' % TESTS
        cfg["devloop"]["issuer_timeout_seconds"] = 25
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        git(self.proj, "commit", "-q", "-am", "tests: red check sleeps")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        t = self.snap().ticket("1")
        texts = list(t.get("feedback") or []) + [str((t.get("stuck") or {}).get("text"))]
        texts += [str(r.get("text")) for r in self.snap().inbox.values()]
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#1: round 1 feedback")
        if log.split():
            old = json.loads(git(self.pool_path, "show", "%s:tickets/1.json" % log.split()[0]))
            texts += list(old.get("feedback") or [])
        carrying = [x for x in texts if "the caller's KEEPDAG_TEST_TIMEOUT)" in x]
        self.assertTrue(carrying, "no text carries testiface's caller-limit line")
        for x in carrying:
            m = re.search(r"; the caller's KEEPDAG_TEST_TIMEOUT was (\d+) s: the issuer's time left under "
                          r"devloop\.issuer_timeout_seconds", x)
            self.assertIsNotNone(m, "testiface's line without item 5's clause: %r" % x[-800:])
            self.assertLessEqual(int(m.group(1)), 25)
            self.assertNotIn(self.NO_WORDS, x)
        # a line naming tests.timeout_seconds.run gets no addition
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["run"] = 'case "$PWD" in */red-t2) sleep 30;; esac; %s run' % TESTS
        cfg["tests"]["timeout_seconds"] = {"run": 3}
        cfg["devloop"]["issuer_timeout_seconds"] = 120
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        git(self.proj, "commit", "-q", "-am", "tests: run limit 3")
        self.add(2)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#2: round 1 feedback")
        self.assertTrue(log.split(), "no round 1 feedback for #2")
        old = json.loads(git(self.pool_path, "show", "%s:tickets/2.json" % log.split()[0]))
        fb = old["feedback"][-1]
        self.assertIn("(tests.timeout_seconds.run)", fb)
        self.assertNotIn("KEEPDAG_TEST_TIMEOUT was", fb)

class StuckPageGroupLine(LoopCase):
    """#136 (the implementer's): Issuer.stuck() adds the D-097 'group waits' line to its page only when the ticket holds its open group."""

    group = __import__("test_groups").GroupFollowUnits.group

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    def page_text(self):
        import ticket_issuer
        me = mock.Mock(id="1", pool=self.pool, stuck_ask=lambda reason, t=None: {})
        ticket_issuer.Issuer.stuck(me, "decision", "need the user")
        rows = [p for p in self.snap().inbox.values() if str(p.get("ref")) == "1"]   # written with the state (F3)
        self.assertEqual(len(rows), 1, rows)
        return rows[0]["text"]

    def test_no_line_when_the_ticket_does_not_hold_its_group(self):
        self.add(1, state="stuck", group="g1")
        self.add(2, state="merged", group="g1")
        self.group("g1", ["1", "2"])
        self.assertEqual(self.page_text(), "#1 is stuck (decision): need the user")

    def test_line_names_the_group_when_an_unfinished_member_is_beside_it(self):
        self.add(1, state="stuck", group="g1")
        self.add(2, state="ready", group="g1")
        self.group("g1", ["1", "2"])
        self.assertIn("g1 waits for this decision; groups after it in the chain: none", self.page_text())


class Revise(LoopCase):
    def test_a_worker_can_have_the_ticket_revised_and_cases_rewritten(self):
        self.add(1)
        self.plan(worker={"1": ["revise", "ok"]}, creator={"1": ["revised"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "landed")
        self.assertEqual(t["acceptance"], ["a possible thing"])
        self.assertTrue(any(h["event"] == "revised" for h in t["history"]))

    def test_a_question_from_the_opener_opens_nothing(self):
        self.plan(creator={"-": ["question"]})
        res = self.run_py("ticket_creator.py", "--request", "make it nicer")
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertEqual(self.snap().tickets, {})
        self.assertEqual(self.inbox_kinds(), ["decision"])

    def test_an_invalid_hand_in_is_retried_then_reported(self):
        self.plan(creator={"-": ["bad"]})
        res = self.run_py("ticket_creator.py", "--request", "x")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(self.snap().tickets, {})


class T114Acceptance(LoopCase):
    """Ticket #114 (issue #4a): a ticket stuck on a worker's blocked hand-in always has a page: its
    own, or the one its revise escalation wrote in the same round."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]

    def run_loop(self):
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap()

    def decision_pages(self, snap):
        return {name: row for name, row in snap.inbox.items()
                if row.get("kind") == "decision" and row.get("ref") == "1"}

    def assert_stuck_decision(self, snap):
        t = snap.ticket("1")
        self.assertEqual(t["state"], "stuck")
        self.assertEqual(t["stuck"]["reason"], "decision")
        return t

    def assert_own_page(self, snap, text):
        found = self.decision_pages(snap)
        self.assertEqual(len(found), 1, "decision pages for #1: %r (all pages: %r)"
                         % (found, sorted(r.get("kind") + " " + str(r.get("ref")) for r in snap.inbox.values())))
        page = list(found.values())[0]
        self.assertIn(text, page["text"])
        self.assertEqual([o["action"] for o in page.get("options") or []], ["retry", "revise", "cancel"])
        self.assertEqual(pages.problems("1", page), [])

    @staticmethod
    def escalated(t):
        return [h for h in t.get("history") or [] if h.get("event") == "escalated"]

    # ------------------------------------------------------------ acceptance 1

    def test_1_a_blocked_hand_in_without_a_revise_leaves_one_decision_page(self):
        self.add(1)
        self.plan(worker={"1": ["blocked"]})
        snap = self.run_loop()
        self.assert_stuck_decision(snap)
        self.assert_own_page(snap, "need the user")

    # ------------------------------------------------------------ acceptance 2 and 3

    def test_2_3_an_escalated_revise_records_its_page_and_is_the_only_decision_page(self):
        self.add(1)
        self.plan(worker={"1": ["revise_blocked"]}, creator={"1": ["question"]})
        snap = self.run_loop()
        t = self.assert_stuck_decision(snap)
        found = self.decision_pages(snap)
        self.assertEqual(len(found), 1, "decision pages for #1: %r" % found)
        name, page = list(found.items())[0]
        self.assertTrue(page["text"].startswith("#1 needs your decision (raised by the worker)"), page["text"])
        events = self.escalated(t)
        self.assertEqual(len(events), 1, "escalated events on #1: %r" % t.get("history"))
        self.assertEqual(events[0].get("source"), "worker")
        self.assertEqual(events[0].get("page"), name)

    # ------------------------------------------------------------ acceptance 4

    def test_4_an_escalation_from_an_earlier_run_does_not_count(self):
        self.add(1, history=[{"event": "round start", "round": 1},
                             {"event": "escalated", "source": "worker", "page": "old"}])
        self.plan(worker={"1": ["blocked"]})
        snap = self.run_loop()
        self.assert_stuck_decision(snap)
        self.assert_own_page(snap, "need the user")


class T158Acceptance(LoopCase):
    """Ticket #158: a worker or verifier that finds the ticket wrong hands in kind 'revise' with its
    reason; the issuer runs the opener itself and starts the next round with the outcome."""

    KEPT = "the %s asked to revise the ticket; the opener kept it as written: the ticket stands: item 2 is possible"

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]

    # ------------------------------------------------------------ helpers

    def runs_dir(self):
        return os.path.join(self.tmp, "wt", "runs", "1")

    def read_prompt(self, rnd, role):
        path = os.path.join(self.runs_dir(), "r%d-%s" % (rnd, role), "prompt.md")
        self.assertTrue(os.path.exists(path), "%s was not written" % path)
        with open(path) as fh:
            return fh.read()

    def revise_dirs(self):
        if not os.path.isdir(self.runs_dir()):
            return []
        return sorted(d for d in os.listdir(self.runs_dir()) if d.startswith("revise-"))

    def revise_sources(self):
        out = []
        for d in self.revise_dirs():
            meta = os.path.join(self.runs_dir(), d, "revise.json")
            out.append(osx.read_json(meta).get("source") if os.path.exists(meta) else None)
        return out

    def run_loop(self):
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    @staticmethod
    def events(t, name):
        return [h for h in t.get("history") or [] if h.get("event") == name]

    def feedback_event(self, t, rnd):
        found = [h for h in self.events(t, "feedback") if h.get("round") == rnd]
        self.assertTrue(found, "no round-%d feedback event: %r" % (rnd, t.get("history")))
        return found[0]

    def first_seen_with_feedback(self, rnd):
        """The ticket as the pool first stored it with a round-<rnd> feedback event (landing clears
        'feedback', so read it from the pool's own git history)."""
        shas = git(self.pool_path, "log", "--reverse", "--format=%H", "--", "tickets/1.json").split()
        for sha in shas:
            res = subprocess.run(["git", "show", "%s:tickets/1.json" % sha], cwd=self.pool_path,
                                 capture_output=True, text=True)
            if res.returncode != 0:
                continue
            t = json.loads(res.stdout)
            if any(h.get("event") == "feedback" and h.get("round") == rnd for h in t.get("history") or []):
                return t
        self.fail("the pool never stored #1 with a round-%d feedback event" % rnd)

    # ------------------------------------------------------------ acceptance 1 and 2: the templates

    def test_1_2_the_prompt_templates_offer_the_revise_hand_in(self):
        with open(os.path.join(LOOP, "prompts", "worker.md")) as fh:
            worker = fh.read()
        self.assertNotIn("{revise_cmd}", worker)
        self.assertNotIn("ticket_creator.py", worker)
        self.assertIn("## If you think the ticket is wrong", worker)
        self.assertIn('"kind": "revise"', worker.split("## If you think the ticket is wrong")[1])
        # D-110: a test the worker is sure is wrong it fixes and declares
        self.assertIn("## If you are sure a test is itself wrong", worker)
        self.assertIn("cases_changed", worker.split("## Hand-in")[-1])
        self.assertIn('"revise"', worker.split("## Hand-in")[-1])
        with open(os.path.join(LOOP, "prompts", "verifier.md")) as fh:
            verifier = fh.read()
        self.assertIn("## If you think the ticket is wrong", verifier)
        self.assertIn('"kind": "revise"', verifier.split("## If you think the ticket is wrong")[1])
        self.assertIn('"revise"', verifier.split("## Hand-in")[-1])
        self.assertIn("## Feedback from earlier rounds", verifier)
        self.assertIn("{feedback}", verifier.split("## Feedback from earlier rounds")[1])

    # ------------------------------------------------------------ C1: acceptance 1, 4, 5

    def test_c1_a_worker_revise_hand_in_revised_ends_the_round_free(self):
        self.add(1)
        self.plan(worker={"1": ["revise_handin", "ok"]}, creator={"1": ["revised"]})
        t = self.run_loop()
        prompt = self.read_prompt(1, "worker")
        self.assertIn('"kind": "revise"', prompt)
        self.assertNotIn("ticket_creator.py", prompt)
        self.assertEqual(len(self.revise_dirs()), 1, self.revise_dirs())
        self.assertEqual(self.revise_sources(), ["worker"])
        self.assertEqual(len(self.events(t, "revised")), 1, t.get("history"))
        self.assertEqual(self.feedback_event(t, 1).get("free"), "revision")
        self.assertIn("a possible thing", self.read_prompt(2, "worker"))
        self.assertEqual(t["state"], "landed")

    # ------------------------------------------------------------ C2: acceptance 6

    def test_c2_a_worker_revise_hand_in_unchanged_ends_the_round_free_with_the_note(self):
        self.add(1)
        self.plan(worker={"1": ["revise_handin", "ok"]}, creator={"1": ["unchanged"]})
        t = self.run_loop()
        self.assertEqual(self.revise_sources(), ["worker"])
        self.assertEqual(self.feedback_event(t, 1).get("free"), "revision")
        seen = self.first_seen_with_feedback(1)
        self.assertTrue(seen.get("feedback"), seen)
        self.assertEqual(seen["feedback"][0], "round 1: " + self.KEPT % "worker")
        self.assertIn(self.KEPT % "worker", self.read_prompt(2, "worker"))
        self.assertEqual(t["acceptance"], ["a"])
        self.assertEqual(t["state"], "landed")

    # ------------------------------------------------------------ C3: acceptance 7

    def test_c3_a_worker_revise_hand_in_escalated_leaves_one_decision_page(self):
        self.add(1)
        self.plan(worker={"1": ["revise_handin"]}, creator={"1": ["question"]})
        t = self.run_loop()
        self.assertEqual(t["state"], "stuck")
        self.assertEqual((t.get("stuck") or {}).get("reason"), "decision")
        found = [row for row in self.snap().inbox.values()
                 if row.get("kind") == "decision" and row.get("ref") == "1"]
        self.assertEqual(len(found), 1, found)
        self.assertTrue(found[0]["text"].startswith("#1 needs your decision (raised by the worker)"),
                        found[0]["text"])
        self.assertEqual(len(self.events(t, "escalated")), 1, t.get("history"))

    # ------------------------------------------------------------ C4: acceptance 8

    def test_c4_a_failed_revision_counts_and_the_ticket_stands(self):
        self.add(1)
        self.plan(worker={"1": ["revise_handin", "ok"]}, creator={"1": ["bad"]})
        t = self.run_loop()
        self.assertEqual(self.revise_sources()[:1], ["worker"])
        ev = self.feedback_event(t, 1)
        self.assertNotIn("free", ev)
        seen = self.first_seen_with_feedback(1)
        self.assertTrue(seen.get("feedback"), seen)
        text = seen["feedback"][0]
        self.assertTrue(text.startswith("round 1: the worker asked to revise the ticket; the revision failed: "), text)
        self.assertTrue(text.endswith("; the ticket stands as written"), text)
        self.assertEqual(t["acceptance"], ["a"])

    # ------------------------------------------------------------ C5: acceptance 9

    def test_c5_a_revise_hand_in_without_a_reason_runs_no_opener(self):
        self.add(1)
        self.plan(worker={"1": ["revise_noreason", "ok"]})
        t = self.run_loop()
        self.assertEqual(self.revise_dirs(), [])
        ev = self.feedback_event(t, 1)
        self.assertNotIn("free", ev)
        seen = self.first_seen_with_feedback(1)
        self.assertTrue(seen.get("feedback"), seen)
        self.assertEqual(seen["feedback"][0], "round 1: the worker's revise hand-in has no \"reason\"")

    # ------------------------------------------------------------ C6: acceptance 2, 10

    def test_c6_a_verifier_revise_hand_in_unchanged_reruns_the_verifier_with_the_answer(self):
        self.add(1)
        self.plan(worker={"1": ["ok"]}, verifier={"1": ["revise_handin", "ok"]}, creator={"1": ["unchanged"]})
        t = self.run_loop()
        prompt = self.read_prompt(1, "verifier")
        self.assertIn('"kind": "revise"', prompt)
        self.assertIn("## Feedback from earlier rounds", prompt)
        self.assertEqual(self.revise_sources(), ["verifier"])
        self.assertEqual(self.feedback_event(t, 1).get("free"), "revision")
        seen = self.first_seen_with_feedback(1)
        self.assertTrue(seen.get("feedback"), seen)
        self.assertEqual(seen["feedback"][0], "round 1: " + self.KEPT % "verifier")
        self.assertIn(self.KEPT % "verifier", self.read_prompt(2, "verifier"))
        self.assertFalse(os.path.exists(os.path.join(self.runs_dir(), "r2-worker")),
                         "the worker's round-1 hand-in stood: round 2 runs only the verifier")
        self.assertEqual(t["state"], "landed")


class T138Acceptance(LoopCase):
    """Ticket #138 (D-098): a round-start replay that conflicts ends the round before any agent as a
    free merge round; the conflicting branch restarts at its start point and its old head is kept
    under refs/devloop/before-rebase/."""

    def setUp(self):
        super().setUp()
        for name in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(name, None)
        self.sides = 0

    # ------------------------------------------------------------ fixture helpers

    def side(self, branch, start=None):
        self.sides += 1
        path = os.path.join(self.tmp, "side-%d" % self.sides)
        if start is None:
            git(self.proj, "worktree", "add", "-q", path, branch)
        else:
            git(self.proj, "worktree", "add", "-q", "-b", branch, path, start)
        return path

    def commit_on(self, branch, files, subject, start=None):
        path = self.side(branch, start)
        for rel, text in files.items():
            full = os.path.join(path, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(text)
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", subject)
        sha = git(path, "rev-parse", "HEAD")
        git(self.proj, "worktree", "remove", "--force", path)
        return sha

    def merge_on(self, branch, other):
        path = self.side(branch)
        git(path, "merge", "-q", "--no-ff", "--no-edit", other)
        git(self.proj, "worktree", "remove", "--force", path)

    def put_group(self, gid, members):
        self.pool.update(lambda tx: tx.put_group({
            "id": gid, "branch": "int/" + gid, "state": "open", "members": members, "fix_round": 0,
            "job": None, "created": "2026-11-23T00:00:00Z", "history": []}), "test: group %s" % gid)

    def run_dir(self, name):
        return os.path.join(self.tmp, "wt", "runs", "1", name)

    def prompt(self, name):
        path = os.path.join(self.run_dir(name), "prompt.md")
        self.assertTrue(os.path.exists(path), "%s was not written" % path)
        with open(path) as fh:
            return fh.read()

    def ref(self, name):
        res = subprocess.run(["git", "rev-parse", "--verify", "--quiet", name], cwd=self.proj,
                             capture_output=True, text=True)
        return res.stdout.strip() if res.returncode == 0 else None

    @staticmethod
    def feedback_events(t):
        return [h for h in t.get("history") or [] if h.get("event") == "feedback"]

    def run_loop(self):
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout[-2000:] + res.stderr[-2000:])
        return self.snap()

    # ------------------------------------------------------------ item 1

    def test_1_conflict_on_the_ticket_branch_ends_round_one_before_any_agent(self):
        o = self.commit_on("t/1", {"README.md": "one\n"}, "work 1 readme", start="main")
        self.commit_on("int/g1", {"README.md": "two\n"}, "other ticket readme", start="main")
        self.add(1, group="g1", needs_verifier=False)
        self.put_group("g1", ["1"])
        snap = self.run_loop()
        t = snap.ticket("1")
        self.assertFalse(os.path.exists(self.run_dir("r1-worker")), "an agent ran in round 1")
        r1 = [h for h in self.feedback_events(t) if h.get("round") == 1]
        self.assertTrue(r1, t.get("history"))
        self.assertTrue(all(h.get("free") == "merge" for h in r1), r1)
        self.assertEqual(self.ref("refs/devloop/before-rebase/t1-r1"), o)
        prompt = self.prompt("r2-worker")
        self.assertIn("round 1: merging the latest int/g1 into t/1 failed (", prompt)
        self.assertIn("refs/devloop/before-rebase/t1-r1", prompt)
        self.assertIn("git cherry-pick " + o[:12], prompt)
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t.get("history"))
        self.assertEqual(git(self.proj, "show", "main:README.md"), "two")

    # ------------------------------------------------------------ item 2

    def test_2_conflict_on_the_cases_branch_throws_the_cases_out_and_the_verifier_writes_them_again(self):
        c = self.commit_on("t/1-cases", {"cases/case_1.txt": "old"}, "cases 1 old", start="main")
        path = self.side("t/1", "main")
        git(self.proj, "worktree", "remove", "--force", path)
        self.merge_on("t/1", "t/1-cases")
        self.commit_on("t/1", {"impl_1.txt": "bad"}, "work 1")
        self.commit_on("int/g1", {"cases/case_1.txt": "other"}, "other cases", start="main")
        self.add(1, group="g1", needs_verifier=True, cases={"branch": "t/1-cases", "run": ["case_1"]})
        self.put_group("g1", ["1"])
        snap = self.run_loop()
        t = snap.ticket("1")
        self.assertFalse(os.path.exists(self.run_dir("r1-worker")), "the worker ran in round 1")
        self.assertFalse(os.path.exists(self.run_dir("r1-verifier")), "the verifier ran in round 1")
        self.assertTrue(os.path.exists(self.run_dir("r2-verifier")), "the verifier did not write the cases again")
        self.assertEqual(self.ref("refs/devloop/before-rebase/t1-cases-r1"), c)
        prompt = self.prompt("r2-worker")
        self.assertIn("round 1: merging the latest int/g1 into t/1-cases failed (", prompt)
        self.assertIn("refs/devloop/before-rebase/t1-cases-r1", prompt)
        r1 = [h for h in self.feedback_events(t) if h.get("round") == 1]
        self.assertTrue(r1, t.get("history"))
        self.assertTrue(all(h.get("free") == "merge" for h in r1), r1)
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t.get("history"))

    # ------------------------------------------------------------ item 3

    def test_3_the_step_6_conflict_text_points_at_the_next_rounds_replay(self):
        self.config(max_rounds=1)
        self.add(1, group="g1")
        self.add(2, group="g1")
        self.put_group("g1", ["1", "2"])
        self.plan(worker={"1": ["shared"], "2": ["shared"]})
        snap = self.run_loop()
        stuck = [i for i in ("1", "2") if snap.ticket(i)["state"] == "stuck"]
        self.assertEqual(len(stuck), 1, {i: snap.ticket(i)["state"] for i in ("1", "2")})
        n = stuck[0]
        t = snap.ticket(n)
        head = "round 1: merging the latest int/g1 into t/%s failed (" % n
        tail = "the next round starts on the latest int/g1 and replays this ticket's own commits on it"
        items = t.get("feedback") or []
        self.assertTrue(any(x.startswith(head) and x.endswith(tail) for x in items), items)
        self.assertEqual((t["stuck"]["reason"], t["round"]), ("rounds", 2), t.get("history"))
        self.assertEqual([h.get("free") for h in self.feedback_events(t)], ["merge", "merge"],
                         self.feedback_events(t))


class FrozenWrites(LoopCase):
    """D-089: the pool writes of a revision refuse a merged or landed ticket inside the transaction."""

    def setUp(self):
        super().setUp()
        import ticket_creator
        from core.config import Config
        self.tc = ticket_creator
        self.cfg = Config(self.proj)
        self.add(1)

    def set_state(self, state):
        def change(tx):
            row = tx.ticket("1")
            row.update(state=state, group="g1", target="int/g1")
            tx.put_ticket(row)
        self.pool.update(change, "test: #1 %s" % state)
        return self.snap().ticket("1")

    def test_frozen_reason_names_only_merged_and_landed(self):
        from core.pool import frozen_reason
        self.assertEqual(
            frozen_reason("7", "merged"),
            "#7 is feature complete (merged) and frozen: it cannot be revised or reopened. To overturn it, "
            "open a new ticket: actl new --request \"...\" (the new ticket may revert #7).")
        self.assertIn("(landed)", frozen_reason("7", "landed"))
        for state in ("ready", "running", "stuck", "cancelled", None):
            self.assertIsNone(frozen_reason("7", state))

    def test_apply_revised_refuses_merged_and_landed_without_writing(self):
        res = {"kind": "revised", "ticket": {"acceptance": ["changed"]}}
        for state in ("merged", "landed"):
            before = self.set_state(state)
            with self.assertRaises(osx.OSFailure) as ctx:
                self.tc.apply_revised(self.cfg, self.pool, "1", "worker", res, "revise-x")
            self.assertIn("#1 is feature complete (%s)" % state, str(ctx.exception))
            self.assertEqual(self.snap().ticket("1"), before)

    def test_user_reset_refuses_merged_and_landed_without_writing(self):
        for state in ("merged", "landed"):
            before = self.set_state(state)
            for target in ("ready", "cancelled"):
                with self.assertRaises(osx.OSFailure) as ctx:
                    self.tc.user_reset(self.pool, "1", target, "x")
                self.assertIn("frozen", str(ctx.exception))
                self.assertEqual(self.snap().ticket("1"), before)

    def test_user_reset_still_resets_a_stuck_ticket(self):
        self.set_state("stuck")
        self.tc.user_reset(self.pool, "1", "ready", "x")
        self.assertEqual(self.snap().ticket("1")["state"], "ready")


class CasesThrownOut(LoopCase):
    def test_a_cases_wrong_revision_after_the_last_round_start_throws_out_the_cases(self):
        import ticket_issuer
        h = [{"event": "round start"}, {"event": "revised", "cases_wrong": True}]
        self.assertTrue(ticket_issuer.cases_thrown_out({"history": h}))

    def test_a_revision_before_the_round_or_without_cases_wrong_does_not(self):
        import ticket_issuer
        before = [{"event": "revised", "cases_wrong": True}, {"event": "round start"}]
        kept = [{"event": "round start"}, {"event": "revised", "cases_wrong": False}]
        self.assertFalse(ticket_issuer.cases_thrown_out({"history": before}))
        self.assertFalse(ticket_issuer.cases_thrown_out({"history": kept}))
        self.assertFalse(ticket_issuer.cases_thrown_out({}))


class T157Acceptance(LoopCase):
    """Ticket #157: a revision that changes a running round's work stops that round's agents, the
    round ends free ('revision'), and the next round's worker and verifier work on the revised ticket."""

    REVISED_MID_ROUND = ("the ticket was revised during this round; the round was stopped and does "
                         "not count, and the next round works on the revised ticket")

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        self.config(agent_timeout_seconds=30)

    # ------------------------------------------------------------ helpers

    def prompt(self, rnd, role):
        return os.path.join(self.tmp, "wt", "runs", "1", "r%d-%s" % (rnd, role), "prompt.md")

    def read_prompt(self, rnd, role):
        with open(self.prompt(rnd, role)) as fh:
            return fh.read()

    def ticket_file(self):
        try:
            return osx.read_json(os.path.join(self.pool_path, "tickets", "1.json"))
        except osx.OSFailure:
            return None    # caught mid-write

    @staticmethod
    def feedback_event(t, rnd):
        for h in (t or {}).get("history") or []:
            if h.get("event") == "feedback" and h.get("round") == rnd:
                return h
        return None

    def run_with_revision(self, rnd, role, fb_round):
        """Run the controller in the background; once r<rnd>-<role>/prompt.md exists, revise #1 the
        way a worker does. Returns (ticket at the end, seconds from the revise command's return to
        the round's feedback event, ticket as first seen with that event)."""
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_controller.py")], cwd=self.proj,
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def end():
            if proc.poll() is None:
                proc.terminate()
                proc.communicate(timeout=30)
        self.addCleanup(end)
        deadline = time.time() + 60
        while not os.path.exists(self.prompt(rnd, role)):
            if time.time() > deadline or proc.poll() is not None:
                end()
                self.fail("r%d-%s/prompt.md never appeared" % (rnd, role))
            time.sleep(0.1)
        res = self.run_py("ticket_creator.py", "--revise", "1", "--reason", "drop item 2")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        revised_at = time.time()
        first_seen, delay = None, None
        while proc.poll() is None:
            t = self.ticket_file()
            if self.feedback_event(t, fb_round):
                first_seen, delay = t, time.time() - revised_at
                break
            time.sleep(0.2)
        out, err = proc.communicate(timeout=240)
        self.assertEqual(proc.returncode, 0, out + err)
        t = self.snap().ticket("1")
        if first_seen is None and self.feedback_event(t, fb_round):
            first_seen, delay = t, time.time() - revised_at
        return t, delay, first_seen

    def assert_free_within(self, t, delay, rnd):
        ev = self.feedback_event(t, rnd)
        self.assertIsNotNone(ev, "no round-%d feedback event: %r" % (rnd, t.get("history")))
        self.assertEqual(ev.get("free"), "revision", ev)
        self.assertLess(delay, 20, "round %d's feedback came %.1f s after the revision" % (rnd, delay))

    # ------------------------------------------------------------ cases

    def test_c1_a_revision_keeping_the_cases_stops_the_worker_and_the_round_is_free(self):
        self.add(1)
        self.plan(worker={"1": ["sleep", "ok"]}, creator={"1": ["revised_kept_cases"]})
        t, delay, seen = self.run_with_revision(1, "worker", 1)
        self.assert_free_within(t, delay, 1)
        # the merge clears 'feedback' on landing: read it from the ticket as first seen with the event
        self.assertTrue(seen.get("feedback"), seen)
        self.assertEqual(seen["feedback"][0], "round 1: " + self.REVISED_MID_ROUND)
        # the stopped worker's row is written with the round's feedback
        rows = [(r.get("role"), r.get("round"), r.get("outcome")) for r in seen.get("cost") or []]
        self.assertIn(("worker", 1, "interrupted"), rows)
        # no cases were saved in the stopped round
        hist = t["history"]
        starts = [i for i, h in enumerate(hist) if h.get("event") == "round start" and h.get("round") == 1]
        fed = [i for i, h in enumerate(hist) if h.get("event") == "feedback" and h.get("round") == 1]
        self.assertFalse([h for h in hist[starts[0]:fed[0]] if h.get("event") == "cases ready"], hist)
        self.assertIn("a possible thing", self.read_prompt(2, "worker"))
        self.assertIn("a possible thing", self.read_prompt(2, "verifier"))
        self.assertEqual(t["state"], "landed")

    def test_c2_a_revision_during_a_verifier_only_round_reruns_the_worker(self):
        self.add(1)
        self.plan(worker={"1": ["ok"]}, verifier={"1": ["weak", "sleep", "ok"]},
                  creator={"1": ["revised_kept_cases"]})
        t, delay, _ = self.run_with_revision(2, "verifier", 2)
        self.assertFalse(os.path.exists(self.prompt(2, "worker")), "round 2 was meant to run only the verifier")
        ev = self.feedback_event(t, 2)
        self.assertIsNotNone(ev, t.get("history"))
        self.assertEqual(ev.get("free"), "revision", ev)
        self.assertTrue(os.path.exists(self.prompt(3, "worker")), "round 3 did not start the worker")
        self.assertIn("a possible thing", self.read_prompt(3, "worker"))
        self.assertEqual(t["state"], "landed")

    def test_c3_a_revision_while_the_reviewer_runs_stops_the_round(self):
        self.add(1, complexity="complex")
        self.plan(reviewer={"1": ["sleep", "pass"]}, creator={"1": ["revised_kept_cases"]})
        t, delay, _ = self.run_with_revision(1, "reviewer", 1)
        self.assert_free_within(t, delay, 1)
        self.assertIn("a possible thing", self.read_prompt(2, "worker"))

    def test_c4_a_cases_wrong_revision_stops_the_round_with_thrown_out(self):
        import ticket_issuer
        self.add(1)
        self.plan(worker={"1": ["sleep", "ok"]}, creator={"1": ["revised"]})
        t, delay, seen = self.run_with_revision(1, "worker", 1)
        self.assert_free_within(t, delay, 1)
        # the merge clears 'feedback' on landing: read it from the ticket as first seen with the event
        self.assertTrue(seen.get("feedback"), seen)
        self.assertEqual(seen["feedback"][0], "round 1: " + ticket_issuer.THROWN_OUT)


class T137Acceptance(LoopCase):
    """Ticket #137 (D-098): before the agents of an issuer round start, t/<N> and t/<N>-cases are the
    target's current head plus only the ticket's own commits; the target sha is recorded in branch_base."""

    def setUp(self):
        super().setUp()
        for name in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(name, None)
        self.sides = 0

    # ------------------------------------------------------------ fixture helpers

    def side(self, branch, start=None):
        """A throwaway worktree on `branch` (made from `start` when given); the project's main stays checked out."""
        self.sides += 1
        path = os.path.join(self.tmp, "side-%d" % self.sides)
        if start is None:
            git(self.proj, "worktree", "add", "-q", path, branch)
        else:
            git(self.proj, "worktree", "add", "-q", "-b", branch, path, start)
        return path

    def commit_on(self, branch, files, subject, start=None):
        path = self.side(branch, start)
        for rel, text in files.items():
            full = os.path.join(path, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(text)
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", subject)
        sha = git(path, "rev-parse", "HEAD")
        git(self.proj, "worktree", "remove", "--force", path)
        return sha

    def merge_on(self, branch, other):
        path = self.side(branch)
        git(path, "merge", "-q", "--no-ff", "--no-edit", other)
        git(self.proj, "worktree", "remove", "--force", path)

    def put_group(self, gid, state, members):
        self.pool.update(lambda tx: tx.put_group({
            "id": gid, "branch": "int/" + gid, "state": state, "members": members, "fix_round": 0,
            "job": None, "created": "2026-11-23T00:00:00Z", "history": []}), "test: group %s" % gid)

    def main_files(self):
        return set(git(self.proj, "ls-tree", "-r", "--name-only", "main").split())

    def moved_fixture(self, with_cases=False):
        """Items 3-5: t/1 made in g1 (at 'work 5'), took in int/g1 again after 'work 6'; now in g2."""
        a = self.commit_on("int/g1", {"five.txt": "5\n"}, "work 5", start="main")
        self.commit_on("t/1", {"seven.txt": "7\n"}, "work 1 r1", start=a)
        if with_cases:
            self.commit_on("t/1-cases", {"cases/case_1.txt": "case\n"}, "cases 1", start=a)
            self.merge_on("t/1", "t/1-cases")
        self.commit_on("int/g1", {"six.txt": "6\n"}, "work 6")
        self.merge_on("t/1", "int/g1")
        self.commit_on("t/1", {"seven.txt": "7b\n"}, "work 1 r2")
        self.commit_on("int/g2", {"new.txt": "n\n"}, "new group work", start="main")
        self.put_group("g1", "cancelled", [])
        self.put_group("g2", "open", ["1"])
        return a

    def assert_moved_landed(self, res):
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        self.assertEqual(self.state(1), "landed")
        files = self.main_files()
        self.assertEqual(git(self.proj, "show", "main:seven.txt"), "7b")
        self.assertIn("impl_1.txt", files)
        self.assertIn("new.txt", files)
        self.assertNotIn("five.txt", files, "a commit of the old group g1 reached main")
        self.assertNotIn("six.txt", files, "a commit of the old group g1 reached main")

    # ------------------------------------------------------------ items 1 and 2

    def test_1_2_retried_ticket_starts_on_the_targets_head_and_records_branch_base(self):
        self.commit_on("int/g1", {"other.txt": "o\n"}, "other ticket merged", start="main")
        self.commit_on("t/1", {"impl_1.txt": "bad"}, "work 1 old", start="main")
        self.add(1, group="g1")
        self.put_group("g1", "open", ["1"])
        t1 = git(self.proj, "rev-parse", "int/g1")
        starts = os.path.join(self.tmp, "starts.txt")
        wrap = os.path.join(self.tmp, "wrap.sh")
        with open(wrap, "w") as fh:
            fh.write("#!/bin/sh\n"
                     "if git merge-base --is-ancestor %s HEAD; then A=yes; else A=no; fi\n"
                     "echo \"ancestor=$A log=$(git log --format=%%s %s..HEAD | tr '\\n' '|')\" >> %s\n"
                     "exec python3 %s\n" % (t1, t1, starts, os.path.join(HERE, "fake_agent.py")))
        agents = {r: AGENT for r in ROLES}
        agents["worker"] = agents["worker_simple"] = ["sh", wrap]
        self.config(agents=agents)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        self.assertTrue(os.path.exists(starts), "the worker never started")
        with open(starts) as fh:
            first = fh.read().splitlines()[0]
        # item 1: the round-1 worker's HEAD holds T1 and exactly the one own commit on top of it
        self.assertEqual(first, "ancestor=yes log=work 1 old|")
        # item 2
        t = self.snap().ticket("1")
        self.assertEqual(t.get("branch_base"), {"t/1": t1, "t/1-cases": t1})
        rebased = [h for h in t.get("history") or [] if h.get("event") == "rebased"]
        self.assertEqual(len([h for h in rebased if h.get("branch") == "t/1"]), 1, rebased)
        self.assertEqual([h for h in rebased if h.get("branch") == "t/1-cases"], [], rebased)
        self.assertEqual(len(rebased), 1, rebased)
        ev = rebased[0]
        self.assertEqual((ev.get("onto"), ev.get("base"), ev.get("replayed")), ("int/g1", t1, 1), ev)

    # ------------------------------------------------------------ items 3 and 4

    def test_3_moved_ticket_with_a_recorded_base_carries_no_commit_of_the_old_group(self):
        a = self.moved_fixture()
        self.add(1, group="g2", branch_base={"t/1": a}, history=[])
        self.assert_moved_landed(self.controller())

    def test_4_moved_ticket_without_a_recorded_base_uses_the_old_target_from_history(self):
        self.moved_fixture()
        self.add(1, group="g2", history=[{"at": "2026-11-20T00:00:00Z", "event": "issuer started",
                                          "target": "int/g1"}])
        self.assertNotIn("branch_base", self.snap().ticket("1"))
        self.assert_moved_landed(self.controller())

    # ------------------------------------------------------------ item 5

    def test_5_accepted_cases_made_in_the_old_group_are_replayed_onto_the_new_target(self):
        a = self.moved_fixture(with_cases=True)
        self.add(1, group="g2", cases={"branch": "t/1-cases", "run": ["case_1"]},
                 branch_base={"t/1": a, "t/1-cases": a}, history=[])
        g2 = git(self.proj, "rev-parse", "int/g2")
        res = self.controller()
        self.assert_moved_landed(res)
        self.assertIn("cases/case_1.txt", self.main_files())
        self.assertEqual((self.snap().ticket("1").get("branch_base") or {}).get("t/1-cases"), g2)

    # ------------------------------------------------------------ item 6

    def test_6_uncommitted_tracked_changes_become_a_devloop_commit(self):
        self.commit_on("int/g1", {"other.txt": "o\n"}, "other ticket merged", start="main")
        self.commit_on("t/1", {"impl_1.txt": "bad"}, "work 1 old", start="main")
        self.add(1, group="g1", needs_verifier=False)
        self.put_group("g1", "open", ["1"])
        os.makedirs(os.path.join(self.tmp, "wt"))
        wt = os.path.join(self.tmp, "wt", "t1")
        git(self.proj, "worktree", "add", "-q", wt, "t/1")
        with open(os.path.join(wt, "README.md"), "w") as fh:
            fh.write("local\n")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        self.assertEqual(self.state(1), "landed")
        self.assertEqual(git(self.proj, "show", "main:README.md"), "local")
        lines = [ln for ln in git(self.proj, "log", "--format=%an|%s", "main").splitlines()
                 if ln == "devloop|devloop: uncommitted changes in t/1 at the start of round 1"]
        self.assertEqual(len(lines), 1, git(self.proj, "log", "--format=%an|%s", "main"))


class ReviseSaysWhatItChanged(LoopCase):
    """#102: a revision cannot set `cases`; the opener's note claimed it, and the ticket ran again unchanged."""

    def answer(self, fields):
        self.env["FAKE_REVISE_TICKET"] = json.dumps(fields)
        self.add(1, state="stuck", stuck={"reason": "cases", "text": "x"}, cases={"run": ["a"]})
        self.plan(creator={"1": ["revised_ticket"]})
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "revise",
                          "--reason", "replace a with b in cases.run")
        return res, self.snap().ticket("1")

    def test_an_edit_of_the_cases_alone_is_refused_and_the_ticket_stays_stuck(self):
        res, t = self.answer({"cases": {"run": ["b"]}})
        self.assertEqual((res.returncode, t["state"], t["cases"]), (1, "stuck", {"run": ["a"]}), res.stdout)
        self.assertIn("REVISE FAILED: the opener only changed cases, which a revision cannot set", res.stdout)
        self.assertIn("the verifier's cases are to be written again", res.stdout)

    def test_next_to_a_real_change_it_is_named_as_not_changed(self):
        res, t = self.answer({"cases": {"run": ["b"]}, "acceptance": ["new"]})
        self.assertEqual((res.returncode, t["state"], t["acceptance"], t["cases"]),
                         (0, "ready", ["new"], {"run": ["a"]}), res.stdout + res.stderr)
        self.assertIn("\nChanged: acceptance\nNOT changed, whatever the note says: cases ", res.stdout)
        [ev] = [h for h in t["history"] if h["event"] == "user decision: ready"]
        self.assertEqual((ev["fields"], ev["note"]),
                         (["acceptance"], "only the case id changed: a -> b (NOT changed: cases)"))


class ApplyUnapplied(LoopCase):
    """ticket_creator.apply_unapplied: which revise-* hand-ins the issuer writes into the pool."""

    REVISED = {"kind": "revised", "ticket": {"acceptance": ["changed"]}, "cases_wrong": True}

    def setUp(self):
        super().setUp()
        import ticket_creator
        from core.config import Config
        self.tc = ticket_creator
        self.cfg = Config(self.proj)
        self.add(1, cases=["c"])
        self.since = time.time()

    def hand_in(self, name, source="worker", result=REVISED, raw=None, age=None, meta=True):
        d = os.path.join(self.tmp, "wt", "runs", "1", name)
        os.makedirs(d)
        if meta:
            osx.write_json(os.path.join(d, "revise.json"), {"ticket": "1", "source": source})
        path = os.path.join(d, "result.json")
        if raw is not None:
            with open(path, "w") as fh:
                fh.write(raw)
        elif result is not None:
            osx.write_json(path, result)
        if age is not None and os.path.exists(path):
            os.utime(path, (self.since - age, self.since - age))
        return name

    def apply(self):
        return self.tc.apply_unapplied(self.cfg, self.pool, "1", self.since)

    def revised(self):
        return [h for h in self.snap().ticket("1").get("history", []) if h["event"] == "revised"]

    def assert_skipped(self):
        self.assertEqual(self.apply(), [])
        t = self.snap().ticket("1")
        self.assertEqual(self.revised(), [])
        self.assertEqual(t["acceptance"], ["a"])
        self.assertEqual(t["cases"], ["c"])

    def test_a_fresh_worker_revision_is_applied_once_by_the_issuer(self):
        name = self.hand_in("revise-2026-11-01T100000")
        self.assertEqual(self.apply(), [name])
        t = self.snap().ticket("1")
        self.assertEqual(t["acceptance"], ["changed"])
        self.assertIsNone(t["cases"])
        ev = self.revised()
        self.assertEqual(len(ev), 1)
        self.assertEqual((ev[0]["run"], ev[0]["applied_by"], ev[0]["source"], ev[0]["cases_wrong"]),
                         (name, "issuer", "worker", True))
        self.assertEqual(self.apply(), [], "a second scan applied the same hand-in again")
        self.assertEqual(len(self.revised()), 1)

    def test_several_are_applied_in_name_order(self):
        b = self.hand_in("revise-2026-11-01T100002")
        a = self.hand_in("revise-2026-11-01T100001")
        self.assertEqual(self.apply(), [a, b])
        self.assertEqual([e["run"] for e in self.revised()], [a, b])

    def test_a_hand_in_stamped_just_before_since_is_applied(self):
        # a file's mtime comes from a coarser clock than time.time(): it can read a little early
        name = self.hand_in("revise-2026-11-01T100003", age=1)
        self.assertEqual(self.apply(), [name])

    def test_no_runs_directory_is_not_an_error(self):
        self.assertEqual(self.apply(), [])

    def test_a_user_revision_is_skipped(self):
        self.hand_in("revise-x", source="user")
        self.assert_skipped()

    def test_a_hand_in_older_than_the_issuer_is_skipped(self):
        self.hand_in("revise-x", age=60)
        self.assert_skipped()

    def test_another_kind_is_skipped(self):
        for i, kind in enumerate(("unchanged", "question", "rejected")):
            self.hand_in("revise-%d" % i, result={"kind": kind, "text": "t"})
        self.assert_skipped()

    def test_a_missing_or_broken_result_is_skipped(self):
        self.hand_in("revise-a", result=None)
        self.hand_in("revise-b", raw="{not json")
        self.hand_in("revise-c", raw="[1, 2]")
        self.assert_skipped()

    def test_a_directory_without_revise_json_is_skipped(self):
        self.hand_in("revise-x", meta=False)
        self.assert_skipped()

    def test_a_hand_in_already_written_by_its_creator_is_skipped(self):
        name = self.hand_in("revise-x")
        self.tc.apply_revised(self.cfg, self.pool, "1", "worker", self.REVISED, name)
        self.assertEqual(self.apply(), [])
        ev = self.revised()
        self.assertEqual(len(ev), 1)
        self.assertNotIn("applied_by", ev[0])
        self.assertEqual(ev[0]["run"], name)


class ReviseHandIn(LoopCase):
    """#158, implementer's own: a worker's or verifier's kind "revise" hand-in, run by the issuer."""

    def setUp(self):
        super().setUp()
        import ticket_creator
        import ticket_issuer
        from core.config import Config
        self.tc, self.ti = ticket_creator, ticket_issuer
        self.cfg = Config(self.proj)
        self.add(1)

    def bare(self):
        issuer = self.ti.Issuer.__new__(self.ti.Issuer)
        issuer.cfg, issuer.pool, issuer.id = self.cfg, self.pool, "1"
        issuer.pending, issuer.started_agents, issuer._free = [], [], None
        issuer.deadline = time.time() + 600
        return issuer

    @staticmethod
    def hand(role, result):
        from core import agents
        return agents.Hand(role, result, 0, False, None, {"role": role})

    def outcome(self, out, role="worker", reason="item 2 is impossible"):
        issuer = self.bare()
        calls = []

        def fake(cfg, pool, ident, source, why, cur=None, outcome=None):
            calls.append((ident, source, why, cur is issuer.pending))
            outcome.update(out)
            return 0
        with mock.patch.object(self.tc, "revise", fake):
            res = issuer.revise_hand(self.hand(role, {"kind": "revise", "reason": reason}), role)
        return issuer, res, calls

    def test_unchanged_is_free_with_the_note(self):
        issuer, res, calls = self.outcome({"kind": "unchanged", "note": "it is possible"})
        self.assertEqual(res, ("unchanged", "the worker asked to revise the ticket; the opener kept "
                                            "it as written: it is possible"))
        self.assertEqual(issuer._free, "revision")
        self.assertEqual(calls, [("1", "worker", "item 2 is impossible", True)])
        _, res, _ = self.outcome({"kind": "unchanged", "note": ""}, role="verifier")
        self.assertEqual(res[1], "the verifier asked to revise the ticket; the opener kept it as "
                                 "written: (no note)")

    def test_revised_and_failed(self):
        issuer, res, _ = self.outcome({"kind": "revised", "note": "n"})
        self.assertEqual(res, ("revised", None))
        issuer, res, _ = self.outcome({"kind": "failed", "why": "boom"}, role="verifier")
        self.assertEqual(res, ("failed", "the verifier asked to revise the ticket; the revision "
                                         "failed: boom; the ticket stands as written"))
        self.assertIsNone(issuer._free)

    def test_escalated_is_stuck_decision_without_a_second_page(self):
        with self.assertRaises(self.ti.Stuck) as ctx:
            self.outcome({"kind": "escalated", "note": "B2B or B2C?"})
        self.assertEqual((ctx.exception.reason, ctx.exception.page), ("decision", False))
        self.assertIn("B2B or B2C?", ctx.exception.text)

    def test_no_reason_runs_no_opener(self):
        for reason in (None, "", "  ", 3):
            issuer, res, calls = self.outcome({"kind": "revised"}, reason=reason)
            self.assertEqual(res, ("failed", 'the worker\'s revise hand-in has no "reason"'))
            self.assertEqual(calls, [])

    def test_start_passes_no_revise_cmd(self):
        import inspect
        self.assertNotIn("revise_cmd", inspect.getsource(self.ti.Issuer.start))
        with open(os.path.join(LOOP, "prompts", "worker.md")) as fh:
            self.assertNotIn("{revise_cmd}", fh.read())

    # ---- both agents in one round (_round with stubbed agents)

    def round_with(self, whand, vhand, worker_end, worker_runs=0):
        """_round with stub agents; the worker's run ends after `worker_runs` steps that find it
        still running (the verifier's has ended at its first step)."""
        issuer = self.bare()
        issuer.worker_ok, issuer.round_costs = False, []
        issuer.target, issuer.cwt, issuer.wt, issuer.cases_branch = "int/g1", "/nowhere", "/nowhere", "t/1-cases"
        issuer.repo = mock.Mock()
        issuer.ticket = lambda: {"history": [{"event": "round start"}]}
        issuer.rebase_round = lambda t, r: (t, [])
        order = []

        class P:
            def __init__(self, h, runs=0):
                self.h, self.hand, self.proc, self.stopped, self.runs = h, None, None, False, runs
                self.wait = None

            def finish(self, *a):
                order.append("finish " + self.h.role)
                self.hand = self.h
                return self.h

            def step(self):
                if self.runs:
                    self.runs -= 1
                    return None
                return self.finish()

            def stop(self):
                self.stopped = True
                order.append("stop " + self.h.role)
                return {"role": self.h.role, "outcome": "interrupted"}
        ps = {"worker": P(whand, worker_runs), "verifier": P(vhand)}
        issuer.watch = lambda: False

        def start(role, *a):
            issuer.pending.append(ps[role])
            return ps[role]
        issuer.start = start

        def revise_hand(hand, role):
            order.append("revise " + role)
            if role == "worker":
                if worker_end == "revised":
                    return "revised", None
                if worker_end == "unchanged":
                    issuer._free = "revision"
                return worker_end, "W " + worker_end
            return "unchanged", "V unchanged"
        issuer.revise_hand = revise_hand
        t = {"id": "1", "needs_verifier": True}
        with mock.patch.object(self.ti.worktrees, "cases_clone"), \
                mock.patch.object(self.ti.worktrees, "fetch_back"), \
                mock.patch.object(self.ti.memory, "collect") as collect, \
                mock.patch.object(self.ti.ticket_creator, "apply_unapplied", return_value=[]):
            issuer.started = 0.0
            feedback, costs = issuer._round(t, 1)
        self.collected = [c[0][1].role for c in collect.call_args_list]
        self.costs = costs
        return issuer, feedback, order, ps

    def test_both_revise_the_verifiers_runs_after_the_workers_unchanged(self):
        rev = {"kind": "revise", "reason": "r"}
        issuer, feedback, order, _ = self.round_with(self.hand("worker", rev), self.hand("verifier", rev),
                                                     "unchanged")
        self.assertEqual(order, ["finish worker", "revise worker", "finish verifier", "revise verifier"])
        self.assertEqual(feedback, "W unchanged\nV unchanged")
        self.assertEqual(issuer._free, "revision")
        self.assertFalse(issuer.worker_ok)

    def test_both_revise_the_verifiers_does_not_run_after_the_workers_failed(self):
        rev = {"kind": "revise", "reason": "r"}
        issuer, feedback, order, _ = self.round_with(self.hand("worker", rev), self.hand("verifier", rev),
                                                     "failed")
        self.assertEqual(order, ["finish worker", "revise worker", "finish verifier"])
        self.assertTrue(feedback.startswith("W failed\nthe verifier's revise hand-in was not acted on"))
        self.assertIsNone(issuer._free)

    def test_a_workers_revised_stops_the_running_verifier_before_waiting_for_it(self):
        issuer, feedback, order, ps = self.round_with(
            self.hand("worker", {"kind": "revise", "reason": "r"}),
            self.hand("verifier", {"kind": "cases", "run": ["x"]}), "revised")
        self.assertEqual(order, ["finish worker", "revise worker", "stop verifier"])
        self.assertEqual(feedback, self.ti.REVISED_MID_ROUND)
        self.assertEqual(issuer._free, "revision")
        self.assertEqual(issuer.pending, [])

    def test_a_verifiers_revise_alone_runs_after_a_done_worker(self):
        issuer, feedback, order, _ = self.round_with(
            self.hand("worker", {"kind": "done"}), self.hand("verifier", {"kind": "revise", "reason": "r"}),
            "unused")
        self.assertEqual(order, ["finish worker", "finish verifier", "revise verifier"])
        self.assertEqual(feedback, "V unchanged")
        self.assertTrue(issuer.worker_ok)

    def test_a_verifier_that_ends_first_is_taken_first(self):
        """#92 A8: the verifier's run ends while the worker's still runs: its hand-in is taken
        first; each row is in the round's costs once and each hand-in collected once."""
        issuer, feedback, order, _ = self.round_with(
            self.hand("worker", {"kind": "done"}), self.hand("verifier", {"kind": "revise", "reason": "r"}),
            "unused", worker_runs=2)
        self.assertEqual(order, ["finish verifier", "finish worker", "revise verifier"])
        self.assertEqual(sorted(c["role"] for c in self.costs), ["verifier", "worker"])
        self.assertEqual(sorted(self.collected), ["verifier", "worker"])
        self.assertEqual(feedback, "V unchanged")

    # ---- item 11: the opener's Pending where stop_agents() reaches it

    def test_the_openers_pending_sits_in_cur_while_it_runs_and_leaves_after(self):
        from core import agents
        cur = ["round agent"]
        seen = []

        class P:
            hand = None

            def __init__(self, interrupt):
                self.interrupt = interrupt

            def finish(self):
                seen.append(list(cur))
                if self.interrupt:
                    raise agents.Interrupted("signal 15")
                return agents.Hand("creator", {"kind": "unchanged", "note": "fine"}, 0, False, None, None)
        p = P(False)
        out = {}
        with mock.patch.object(self.tc.agents, "start", return_value=p) as start:
            rc = self.tc.revise(self.cfg, self.pool, "1", "worker", "why", cur=cur, outcome=out)
        self.assertEqual(rc, 0)
        self.assertEqual(start.call_args[0][1], "creator")
        self.assertEqual(seen, [["round agent", p]])
        self.assertEqual(cur, ["round agent"])
        self.assertEqual(out, {"kind": "unchanged", "note": "fine"})
        meta = glob.glob(os.path.join(self.tmp, "wt", "runs", "1", "revise-*", "revise.json"))
        self.assertEqual([osx.read_json(m)["source"] for m in meta], ["worker"])
        q = P(True)
        with mock.patch.object(self.tc.agents, "start", return_value=q):
            with self.assertRaises(agents.Interrupted):
                self.tc.revise(self.cfg, self.pool, "1", "worker", "why", cur=cur, outcome={})
        self.assertEqual(cur, ["round agent", q], "an interrupted opener is no longer stoppable")

    def test_the_issuers_interrupt_stops_the_opener_and_keeps_its_row(self):
        issuer = self.bare()
        issuer.round_costs = []

        class P:
            hand = None

            def stop(self):
                return {"role": "creator", "outcome": "interrupted"}
        issuer.pending.append(P())
        self.assertEqual(issuer.interrupted_costs(), [{"role": "creator", "outcome": "interrupted"}])


class T204Acceptance(LoopCase):
    """#204: the same red-check rejection in devloop.max_same_red_checks rounds in a row goes to the
    opener as a revision of the test plan (source "red check")."""

    CASE = "case_1.T1Acceptance.test_it"
    H = ("the red check rejected the same case(s) for the same reason in the last %d round(s) "
         "(devloop.max_same_red_checks)")

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        clean = {k: v for k, v in os.environ.items() if not k.startswith("DEVLOOP_")}
        patcher = mock.patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    # ------------------------------------------------------------ helpers
    def runs_dir(self):
        return os.path.join(self.tmp, "wt", "runs", "1")

    def revise_dirs(self):
        if not os.path.isdir(self.runs_dir()):
            return []
        return sorted(d for d in os.listdir(self.runs_dir()) if d.startswith("revise-"))

    def revise_sources(self):
        out = []
        for d in self.revise_dirs():
            meta = os.path.join(self.runs_dir(), d, "revise.json")
            out.append(osx.read_json(meta).get("source") if os.path.exists(meta) else None)
        return out

    def counter(self, role):
        path = os.path.join(self.tmp, "plan", "count-%s-1" % role)
        if not os.path.exists(path):
            return None
        with open(path) as fh:
            return fh.read()

    @staticmethod
    def of(t, name):
        return [h for h in t.get("history") or [] if h.get("event") == name]

    def run_one(self):
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    # ------------------------------------------------------------ (a) acceptance 6
    def test_a_two_same_rejections_send_the_test_plan_to_the_opener_and_it_revises(self):
        self.plan(verifier={"1": ["weak", "weak", "ok"]}, creator={"1": ["revised"]})
        t = self.run_one()
        self.assertEqual((t["state"], t["round"]), ("landed", 3),
                         "stuck: %s" % (t.get("stuck") or {}).get("text"))
        fed = [(h.get("round"), h.get("free"), h.get("red_check")) for h in self.of(t, "feedback")]
        self.assertEqual(fed, [(1, "red_check", {"kind": "passes", "ids": [self.CASE]}),
                               (2, "revision", {"kind": "passes", "ids": [self.CASE], "opener": "revised"})])
        rev = self.of(t, "revised")
        self.assertEqual(len(rev), 1, t.get("history"))
        self.assertEqual(rev[0].get("source"), "red check", rev[0])
        self.assertIs(rev[0].get("cases_wrong"), True, rev[0])
        dirs = self.revise_dirs()
        self.assertEqual(len(dirs), 1, dirs)
        self.assertEqual(self.revise_sources(), ["red check"])
        with open(os.path.join(self.runs_dir(), dirs[0], "prompt.md")) as fh:
            prompt = fh.read()
        for words in ("devloop's red check ran the verifier's cases on the code before the change",
                      "the note is the verifier's next feedback", "devloop.max_same_red_checks",
                      "these cases already pass before the change", self.CASE):
            self.assertIn(words, prompt)
        self.assertEqual((self.counter("verifier"), self.counter("creator")), ("3", "1"))

    # ------------------------------------------------------------ (b) acceptance 7
    def test_b_with_one_the_first_rejection_goes_to_the_opener_and_it_keeps_the_ticket(self):
        self.config(max_same_red_checks=1)
        self.plan(verifier={"1": ["weak", "ok"]}, creator={"1": ["unchanged"]})
        t = self.run_one()
        self.assertEqual((t["state"], t["round"]), ("landed", 2),
                         "stuck: %s" % (t.get("stuck") or {}).get("text"))
        fed = self.of(t, "feedback")
        self.assertEqual(len(fed), 1, fed)
        self.assertEqual((fed[0].get("round"), fed[0].get("free"), fed[0].get("red_check")),
                         (1, "red_check", {"kind": "passes", "ids": [self.CASE], "opener": "unchanged"}))
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#1: round 1 feedback")
        self.assertTrue(log.split(), "no '#1: round 1 feedback' commit")
        old = json.loads(git(self.pool_path, "show", "%s:tickets/1.json" % log.split()[0]))
        entry = old["feedback"][-1]
        self.assertTrue(entry.startswith("round 1: verifier: these cases already pass before the change"), entry)
        self.assertTrue(entry.endswith("\n" + self.H % 1 + "; the opener kept the ticket as written: "
                                       "the ticket stands: item 2 is possible"), entry)
        self.assertEqual(self.revise_sources(), ["red check"])
        roles = [(c["role"], c["round"]) for c in t["cost"] if c.get("role") != "creator"]
        self.assertEqual(roles, [("worker", 1), ("verifier", 1), ("verifier", 2)])

    # ------------------------------------------------------------ (c) acceptance 8
    def test_c_an_opener_question_stops_the_ticket_with_one_decision_page(self):
        self.plan(verifier={"1": ["weak"]}, creator={"1": ["question"]})
        t = self.run_one()
        self.assertEqual((t["state"], (t.get("stuck") or {}).get("reason"), t["round"]),
                         ("stuck", "decision", 2), (t.get("stuck") or {}).get("text"))
        self.assertEqual(t["stuck"]["text"],
                         self.H % 2 + " and the opener asked the main session: B2B or B2C?")
        pages_ = [row for row in self.snap().inbox.values()
                  if row.get("ref") == "1" and row.get("kind") == "decision"]
        self.assertEqual(len(pages_), 1, pages_)
        self.assertTrue(pages_[0]["text"].startswith("#1 needs your decision (raised by the red check)"),
                        pages_[0]["text"])
        fed = [(h.get("round"), h.get("free")) for h in self.of(t, "feedback")]
        self.assertEqual(fed, [(1, "red_check")])

    # ------------------------------------------------------------ (d) acceptance 1
    def test_d_config_default_and_validation(self):
        from core.config import Config
        self.assertEqual(Config(self.proj).values.get("max_same_red_checks"), 2)
        self.config(max_same_red_checks=3)
        self.assertEqual(Config(self.proj).values.get("max_same_red_checks"), 3)
        for v in (0, -1, True, "2", 1.5, None):
            with self.subTest(value=v):
                self.config(max_same_red_checks=v)
                with self.assertRaises(osx.OSFailure, msg="accepted %r" % (v,)) as cm:
                    Config(self.proj)
                self.assertIn("devloop.max_same_red_checks", str(cm.exception))


class FreeRounds(LoopCase):
    """Rounds that ended on a merge conflict with the group or a cases_wrong revision are free."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def run_one(self, **plan):
        self.add(1, **plan.pop("extra", {}))
        self.plan(**plan)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    @staticmethod
    def of(t, name):
        return [h for h in t["history"] if h["event"] == name]

    def test_a_red_of_the_cases_is_not_free_and_round_starts_carry_their_number(self):
        t = self.run_one(worker={"1": ["wrong", "ok"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 2))
        self.assertEqual([h.get("round") for h in self.of(t, "round start")], [1, 2])
        fed = self.of(t, "feedback")
        self.assertEqual(len(fed), 1)
        self.assertNotIn("free", fed[0])

    def test_a_review_failure_is_not_free(self):
        t = self.run_one(extra={"complexity": "complex"}, reviewer={"1": ["fail", "pass"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 2))
        self.assertNotIn("free", self.of(t, "feedback")[0])

    def test_only_free_rounds_stop_at_twice_max_rounds(self):
        self.config(max_rounds=1)
        t = self.run_one(worker={"1": ["revise"]}, creator={"1": ["revised"]})
        self.assertEqual((t["state"], t["stuck"]["reason"], t["round"]), ("stuck", "rounds", 2))
        self.assertEqual([h.get("free") for h in self.of(t, "feedback")], ["revision", "revision"])
        self.assertIn("2 rounds used and still not passing (0 real red, 2 free: 0 merge conflict, "
                      "2 revision); last feedback:\nround 2: the ticket was revised", t["stuck"]["text"])

    def test_the_rounds_text_splits_real_and_free(self):
        import ticket_issuer
        t = {"round": 4, "feedback": ["round 3: x", "round 4: last"],
             "history": [{"event": "round start", "round": 1},
                         {"event": "feedback", "round": 1, "free": "merge"},
                         {"event": "feedback", "round": 2},
                         {"event": "feedback", "round": 3, "free": "revision"},
                         {"event": "feedback", "round": 4, "free": "merge"}]}
        self.assertEqual(ticket_issuer.rounds_text(t),
                         "4 rounds used and still not passing (1 real red, 3 free: 2 merge "
                         "conflict, 1 revision); last feedback:\nround 4: last")


class TimeoutTextIssuerUnits(LoopCase):
    """#213 implementer's tests: the issuer's timeout text, its limit names, testrun's clause and
    the revising opener's limit name."""

    def setUp(self):
        super().setUp()
        import ticket_issuer
        from core.config import Config
        self.ti = ticket_issuer
        self.cfg = Config(self.proj)

    def bare(self, started_ago, agents=(), test_waited=0.0):
        issuer = self.ti.Issuer.__new__(self.ti.Issuer)
        issuer.cfg = self.cfg
        issuer.started = time.time() - started_ago
        issuer.started_agents, issuer.test_waited = list(agents), test_waited
        issuer.deadline = time.time() - 1000    # the waits move it later
        return issuer

    def test_the_issuer_text_names_its_limit_and_splits_the_waits(self):
        a = mock.Mock(waited=10.5, slot_waited=3.2)
        b = mock.Mock(waited=4.0, slot_waited=0.0)
        issuer = self.bare(100.4, [a, b], test_waited=2.9)
        with self.assertRaises(self.ti.Stuck) as cm:
            issuer.check_time()
        self.assertEqual(cm.exception.reason, "timeout")
        self.assertEqual(cm.exception.text, (
            "issuer ran longer than %d s (devloop.issuer_timeout_seconds): 100 s passed since it started, "
            "of which 6 s waiting for a slot (devloop.machine_slots) and 11 s waiting for a quota reset or "
            "a parked command, which do not count; the time that counts went to agent runs 0 s, the "
            "issuer's own test runs 0 s (0 run(s)) and other work 83 s (the opener's revisions, git, "
            "worktrees)") % self.cfg.issuer_timeout_seconds)

    def test_the_board_files_the_issuer_text_under_timeout(self):
        import board
        issuer = self.bare(5)
        with self.assertRaises(self.ti.Stuck) as cm:
            issuer.check_time()
        t = {"id": "1", "state": "stuck", "round": 1, "feedback": [],
             "stuck": {"reason": "timeout", "text": cm.exception.text}}
        self.assertNotIn("machine slot", cm.exception.text)
        self.assertEqual(board.ticket_category(t), "timeout")

    def test_agents_get_the_issuers_limit_name_only_when_its_time_left_is_smaller(self):
        names = []
        for agent_limit, left in ((60, 30.0), (60, 600.0)):
            iss = mock.Mock()
            iss.cfg.agent_timeout_seconds, iss.cfg.handoff_wait_minutes = agent_limit, None
            iss.cfg.base_test_ids = []
            iss.cfg.agent.return_value = ["a"]
            iss.cfg.runs_dir.return_value = "/nowhere/runs/9"
            iss.id, iss.next_worker, iss.pending, iss.started_agents = "9", 0, [], []
            iss.left = lambda left=left: left
            iss.issuer_left_name.return_value = self.ti.ISSUER_LEFT + " (900 s): 870 s of it went to ..."
            with mock.patch.object(self.ti.agents, "start", return_value=mock.Mock()) as start, \
                    mock.patch.object(self.ti, "sandbox_check"), \
                    mock.patch.object(self.ti.agents, "render", return_value="p"), \
                    mock.patch.object(self.ti.memory, "for_prompt", return_value=""), \
                    mock.patch.object(self.ti.memory, "project_path", return_value=""):
                self.ti.Issuer.start(iss, "reviewer", "reviewer.md", {"id": "9"}, 1, "/nowhere")
            names.append((start.call_args[0][5], start.call_args.kwargs["limit_name"]))
        self.assertEqual(names, [(30.0, "the issuer's time left under devloop.issuer_timeout_seconds "
                                        "(900 s): 870 s of it went to ..."), (60, None)])

    def test_testrun_adds_the_callers_limit_only_to_its_own_timeout_line(self):
        from core import testrun
        caller = ("unmeasured: timeout — tests.run ran longer than 25s (the caller's KEEPDAG_TEST_TIMEOUT); "
                  "log /x/run.log")
        own = "unmeasured: timeout — tests.run ran longer than 1800s (tests.timeout_seconds.run); log /x/run.log"
        cases = [(caller, "L", caller + "; the caller's KEEPDAG_TEST_TIMEOUT was 25 s: L"),
                 (caller, None, caller), (own, "L", own)]
        for line, limit, want in cases:
            with self.subTest(line=line, limit=limit):
                res = mock.Mock(timed_out=False, rc=2, err=line + "\n", out="")
                with mock.patch.object(testrun.osx, "run", return_value=res):
                    out = testrun.run(self.cfg, self.proj, "run", ["a"], timeout=25.7,
                                      keep_dir=os.path.join(self.tmp, "keep"), limit=limit)
                self.assertEqual((out.status, out.detail), (testrun.UNMEASURED, want))
                self.assertEqual(out.summary(), "could not measure: " + want)

    def test_the_revising_opener_names_its_own_cap_when_it_is_smaller(self):
        import ticket_creator
        from core import agents
        self.add(1)
        got = []
        for agent_limit in (ticket_creator.REVISE_TIMEOUT + 1, ticket_creator.REVISE_TIMEOUT):
            self.cfg.agent_timeout_seconds = agent_limit
            p = mock.Mock()
            p.finish.return_value = agents.Hand("creator", {"kind": "unchanged", "note": "n"}, 0, False,
                                                None, None)
            with mock.patch.object(ticket_creator.agents, "start", return_value=p) as start:
                ticket_creator.revise(self.cfg, self.pool, "1", "worker", "why", outcome={})
            got.append(start.call_args.kwargs.get("limit_name"))
        self.assertEqual(got, ["the revising opener's limit", None])


class T203Acceptance(LoopCase):
    """#203: a round whose only problem is the red check rejecting the verifier's cases is free."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    # ------------------------------------------------------------ acceptance 3: end to end
    def test_a3_red_check_rejections_are_free_rounds_end_to_end(self):
        self.add(1)
        self.plan(verifier={"1": ["weak", "error", "weak", "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 4),
                         "stuck: %s" % (t.get("stuck") or {}).get("text"))
        fed = [(h.get("round"), h.get("free")) for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual(fed, [(1, "red_check"), (2, "red_check"), (3, "red_check")])
        roles = [(c["role"], c["round"]) for c in t["cost"]]
        self.assertEqual(roles, [("worker", 1), ("verifier", 1), ("verifier", 2),
                                 ("verifier", 3), ("verifier", 4)])

    # ------------------------------------------------------------ acceptance 2: units
    FIXTURE = {"round": 4, "feedback": ["round 4: last"],
               "history": [{"event": "round start", "round": 1},
                           {"event": "feedback", "round": 1, "free": "red_check"},
                           {"event": "feedback", "round": 2, "free": "unmeasured"},
                           {"event": "feedback", "round": 3, "free": "red_check"},
                           {"event": "feedback", "round": 4}]}

    def _issuer_module(self):
        if LOOP not in sys.path:
            sys.path.insert(0, LOOP)
        import ticket_issuer
        self.assertTrue(hasattr(ticket_issuer, "free_rounds"), "ticket_issuer.free_rounds is missing")
        self.assertTrue(hasattr(ticket_issuer, "rounds_text"), "ticket_issuer.rounds_text is missing")
        return ticket_issuer

    def test_a2_free_rounds_counts_red_check(self):
        ti = self._issuer_module()
        self.assertEqual(ti.free_rounds(json.loads(json.dumps(self.FIXTURE))),
                         {"merge": 0, "revision": 0, "agent_env": 0, "unmeasured": 1, "red_check": 2})

    def test_a2_rounds_text_names_red_check_rejection(self):
        ti = self._issuer_module()
        self.assertEqual(ti.rounds_text(json.loads(json.dumps(self.FIXTURE))),
                         "4 rounds used and still not passing (1 real red, 3 free: 0 merge conflict, "
                         "0 revision, 1 unmeasured red check, 2 red check rejection); last feedback:\n"
                         "round 4: last")


class CaseDefinitionsGate(LoopCase):
    """When the round-2 comparison of the cases' definitions runs and when it does not (#166 A8).
    The worker's round-1 commit adds a .py class named with the mark that the cases branch lacks,
    so the comparison, when it runs, always differs."""

    PY = {"tests/extra_t1.py": "class T1Acceptance:\n    pass\n"}

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.env["FAKE_WORKER_FILES"] = json.dumps(self.PY)

    def run_one(self, extra=None, **plan):
        self.add(1, **(extra or {}))
        self.plan(**plan)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def feedback(self, t):
        return [h for h in t["history"] if h["event"] == "feedback"]

    def test_round_two_with_recorded_cases_compares_them(self):
        # control: the same set-up as the cases below, checked, sends the round back
        self.config(max_rounds=2)
        t = self.run_one(extra={"complexity": "complex"}, worker={"1": ["write_files", "ok"]},
                         reviewer={"1": ["fail", "pass"]})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"))
        self.assertIn("changes the verifier's acceptance cases", t["feedback"][-1])
        self.assertIn("tests/extra_t1.py T1Acceptance", t["feedback"][-1])
        self.assertNotIn("free", self.feedback(t)[-1])

    def test_round_one_is_not_compared(self):
        t = self.run_one(worker={"1": ["write_files"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 1))

    def test_a_round_that_started_without_cases_is_not_compared(self):
        # round 1's cases are refused (they already pass); round 2's verifier writes them anew
        t = self.run_one(worker={"1": ["write_files", "ok"]}, verifier={"1": ["weak", "ok"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 2))

    def test_a_round_with_a_revision_that_keeps_the_cases_is_still_compared(self):
        # review item 21: only a revision that threw the cases out skips the comparison
        self.config(max_rounds=2)
        t = self.run_one(extra={"complexity": "complex"}, worker={"1": ["write_files", "revise"]},
                         reviewer={"1": ["fail", "pass"]}, creator={"1": ["revised_estimate"]})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"))
        self.assertIn("changes the verifier's acceptance cases", t["feedback"][-1])
        revised = [h for h in t["history"] if h["event"] == "revised"]
        self.assertTrue(revised and not any(h.get("cases_wrong") for h in revised), t["history"])

    def test_a_ticket_without_verifier_is_not_compared(self):
        t = self.run_one(extra={"complexity": "complex", "needs_verifier": False},
                         worker={"1": ["write_files", "ok"]}, reviewer={"1": ["fail", "pass"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 2))


class RevisedSinceRoundStart(unittest.TestCase):
    def test_any_revised_event_after_the_last_round_start(self):
        import ticket_issuer
        f = ticket_issuer.revised_since_round_start
        self.assertFalse(f({}))
        self.assertFalse(f({"history": [{"event": "revised"}, {"event": "round start"}]}))
        self.assertTrue(f({"history": [{"event": "round start"}, {"event": "revised"}]}))
        self.assertTrue(f({"history": [{"event": "round start"}, {"event": "revised", "fields": []},
                                       {"event": "feedback"}]}))


class PassingDetailUnits(LoopCase):
    """#202: the feedback for cases that already pass quotes their rows, log lines and source."""

    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.tmp, "pd")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")

    def _commit(self, files):
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(self.repo, rel)), exist_ok=True)
            with open(os.path.join(self.repo, rel), "w") as fh:
                fh.write(text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "c")
        return git(self.repo, "rev-parse", "HEAD")

    def _detail(self, sha, rows, log=None, mark="T9Acceptance"):
        import ticket_issuer
        from core.gitx import Git
        path = os.path.join(self.tmp, "run.log")
        if log is not None:
            with open(path, "w") as fh:
                fh.write(log)
        return ticket_issuer.passing_detail(Git(self.repo), sha, "t/9-cases", mark, rows, path)

    def test_three_blocks_and_message_and_at(self):
        rows = [{"id": "m.T9Acceptance.test_%d" % i, "status": "pass"} for i in range(4)]
        rows[0].update(message="  hi there\nmore", file="a.py", line=3)
        rows[1].update(file="b.py", line=True)
        out = self._detail(None, rows, "")
        self.assertEqual(sum(1 for l in out if l.startswith("- ")), 4)  # caller slices to 3
        self.assertIn("  message (result.json): hi there", out)
        self.assertIn("  at (result.json): a.py:3", out)
        self.assertIn("  at (result.json): b.py", out)
        self.assertIn("  no message, log line or source was found for this case", out)

    def test_source_truncated_and_class_without_method(self):
        body = "".join("        x = %d\n" % i for i in range(39))
        sha = self._commit({"t.py": "class T9Acceptance:\n    def test_a(self):\n" + body})
        out = self._detail(sha, [{"id": "m.T9Acceptance.test_a"}])
        self.assertIn("  source t.py:2-41 (T9Acceptance.test_a on t/9-cases):", out)
        self.assertIn("    ... (10 more lines)", out)
        self.assertEqual(len([l for l in out if l.startswith("            x")]), 29)
        out = self._detail(sha, [{"id": "m.T9Acceptance.test_zz"}])
        self.assertEqual(out[-1], "  no message, log line or source was found for this case")

    def test_function_unparsable_file_and_logs(self):
        sha = self._commit({"a.py": "T9Acceptance (\n", "b.py": "def T9Acceptance_f():\n    return 1  \n"})
        log = "".join("line %d m.T9Acceptance_f\n" % i for i in range(7))
        out = self._detail(sha, [{"id": "m.T9Acceptance_f"}], log)
        self.assertEqual(len([l for l in out if l.startswith("  log: ")]), 5)
        self.assertIn("  source b.py:1-2 (T9Acceptance_f on t/9-cases):", out)
        self.assertEqual(out[-1], "        return 1")
        os.remove(os.path.join(self.tmp, "run.log"))
        out = self._detail(sha, [{"id": "m.T9Acceptance_f"}], None)
        self.assertFalse([l for l in out if l.startswith("  log: ")])


class RevisedMidRound(LoopCase):
    """#157: a revision of the brief (or with cases_wrong) made while a round runs ends that round."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def test_brief_revised_needs_a_brief_field_or_cases_wrong_after_the_round_start(self):
        import ticket_issuer
        start = {"event": "round start"}
        rev = lambda fields, wrong=False: {"event": "revised", "fields": fields, "cases_wrong": wrong}
        self.assertTrue(ticket_issuer.brief_revised({"history": [start, rev(["acceptance"])]}))
        self.assertTrue(ticket_issuer.brief_revised({"history": [start, rev(["effort", "vision"])]}))
        self.assertTrue(ticket_issuer.brief_revised({"history": [start, rev([], True)]}))
        for fields in (["token_estimate"], ["token_basis", "vision", "removes"], [], ["id"]):
            self.assertFalse(ticket_issuer.brief_revised({"history": [start, rev(fields)]}), fields)
        self.assertFalse(ticket_issuer.brief_revised({"history": [rev(["acceptance"], True), start]}))
        self.assertFalse(ticket_issuer.brief_revised({}))

    def pending(self, script, role="worker"):
        from core import agents
        run = os.path.join(self.tmp, "run" if role == "worker" else "run-" + role)
        os.makedirs(run)
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEVLOOP_")}
        env["DEVLOOP_RESULT"] = os.path.join(run, "result.json")
        p = agents.Pending(role, [["sh", "-c", script]], "go", self.proj, env, run,
                           env["DEVLOOP_RESULT"], 30, 1)
        p.launch()
        return p

    def test_a_watch_that_turns_true_stops_the_run_between_slices(self):
        p = self.pending("cat >/dev/null; sleep 30")
        calls = []
        began = time.time()
        h = p.finish(lambda: calls.append(1) or len(calls) >= 3, 0.2)
        self.assertLess(time.time() - began, 10)
        self.assertEqual(len(calls), 3)
        self.assertTrue(h.stopped)
        self.assertEqual((h.cost["outcome"], h.cost["role"], h.cost["round"]), ("interrupted", "worker", 1))
        self.assertIn("revised", h.problem())
        self.assertIsNotNone(p.proc.poll())

    def test_a_watch_that_stays_false_collects_the_hand_in_as_usual(self):
        p = self.pending('cat >/dev/null; sleep 0.7; echo \'{"kind": "done"}\' > "$DEVLOOP_RESULT"')
        calls = []
        h = p.finish(lambda: calls.append(1) and False, 0.2)
        self.assertFalse(h.stopped)
        self.assertEqual((h.kind, h.cost["outcome"], h.problem()), ("done", "done", None))
        self.assertGreaterEqual(len(calls), 2)

    def test_the_runs_own_timeout_still_counts_with_a_watch(self):
        p = self.pending("cat >/dev/null; sleep 30")
        p.timeout = 1
        h = p.finish(lambda: False, 0.2)
        self.assertTrue(h.timed_out)
        self.assertFalse(h.stopped)
        self.assertEqual(h.cost["outcome"], "timeout")

    def round_of(self, work, ver, watch):
        """Issuer._round on the real Pendings `work` and `ver` with `watch` as the issuer's watch:
        (its feedback, its costs, the issuer)."""
        import ticket_issuer
        from core.config import Config
        issuer = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        issuer.cfg, issuer.pool, issuer.id = Config(self.proj), self.pool, "1"
        issuer.pending, issuer.started_agents, issuer._free = [], [], None
        issuer.deadline = time.time() + 600
        issuer.worker_ok, issuer.round_costs, issuer.started = False, [], 0.0
        issuer.target, issuer.cwt, issuer.wt, issuer.cases_branch = "int/g1", "/nowhere", "/nowhere", "t/1-cases"
        issuer.repo = mock.Mock()
        issuer.ticket = lambda: {"history": [{"event": "round start"}]}
        issuer.rebase_round = lambda t, r: (t, [])
        ps = {"worker": work, "verifier": ver}

        def start(role, *a):
            issuer.pending.append(ps[role])
            return ps[role]
        issuer.start = start
        issuer.watch = watch
        with mock.patch.object(ticket_issuer.worktrees, "cases_clone"), \
                mock.patch.object(ticket_issuer.worktrees, "fetch_back"), \
                mock.patch.object(ticket_issuer.memory, "collect"), \
                mock.patch.object(ticket_issuer.ticket_creator, "apply_unapplied", return_value=[]):
            feedback, costs = issuer._round({"id": "1", "needs_verifier": True}, 1)
        return feedback, costs, issuer

    def test_a_revision_while_both_run_stops_both(self):
        """#92 A5 (a): watch() turns true while both runs still run: both are stopped, one
        "interrupted" row each, and the round ends REVISED_MID_ROUND (free: revision)."""
        import ticket_issuer
        work = self.pending("cat >/dev/null; sleep 30")
        ver = self.pending("cat >/dev/null; sleep 30", role="verifier")
        calls = []
        began = time.time()
        feedback, costs, issuer = self.round_of(work, ver, lambda: calls.append(1) or len(calls) >= 3)
        self.assertLess(time.time() - began, 15)
        self.assertEqual(feedback, ticket_issuer.REVISED_MID_ROUND)
        self.assertEqual(issuer._free, "revision")
        self.assertEqual(sorted((c["role"], c["outcome"]) for c in costs),
                         [("verifier", "interrupted"), ("worker", "interrupted")])
        self.assertIsNotNone(work.proc.poll())
        self.assertIsNotNone(ver.proc.poll())

    def test_a_revision_after_the_verifiers_hand_in_stops_the_worker(self):
        """#92 A5 (b): the verifier's hand-in is taken first; watch() turns true while the worker
        runs: the worker is stopped (one "interrupted" row), the verifier's row is there once."""
        import ticket_issuer
        work = self.pending("cat >/dev/null; sleep 30")
        ver = self.pending('cat >/dev/null; echo \'{"kind": "cases", "run": ["x"]}\' > "$DEVLOOP_RESULT"',
                           role="verifier")
        began = time.time()
        feedback, costs, issuer = self.round_of(work, ver, lambda: ver.hand is not None)
        self.assertLess(time.time() - began, 15)
        self.assertEqual(feedback, ticket_issuer.REVISED_MID_ROUND)
        self.assertEqual(sorted((c["role"], c["outcome"]) for c in costs),
                         [("verifier", "cases"), ("worker", "interrupted")])
        self.assertIsNotNone(work.proc.poll())

    def test_the_check_right_before_the_merge_ends_the_round_without_merging(self):
        import ticket_issuer
        issuer = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        issuer.pending = []
        revised = {"history": [{"event": "round start"}, {"event": "revised", "fields": ["objective"],
                                                          "cases_wrong": False}]}
        issuer.ticket = lambda: revised
        issuer.integrate = mock.Mock(return_value=None)
        issuer.cfg, issuer.pool, issuer.id, issuer.started = None, None, "1", 0.0
        with mock.patch.object(ticket_issuer.ticket_creator, "apply_unapplied", return_value=[]):
            self.assertEqual(issuer.merge_unless_revised(None, {}, []), ticket_issuer.REVISED_MID_ROUND)
        self.assertEqual(issuer._free, "revision")
        issuer.integrate.assert_not_called()
        issuer.ticket = lambda: {"history": [{"event": "round start"}]}
        self.assertIsNone(issuer.merge_unless_revised(None, {}, []))
        issuer.integrate.assert_called_once()

    def test_a_revision_of_no_brief_field_neither_stops_nor_ends_the_round(self):
        self.add(1)
        self.plan(worker={"1": ["slow"]}, creator={"1": ["revised_estimate"]})
        prompt = os.path.join(self.tmp, "wt", "runs", "1", "r1-worker", "prompt.md")
        ctl = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_controller.py")], cwd=self.proj,
                               env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 60
            while not os.path.exists(prompt) and time.time() < deadline:
                time.sleep(0.1)
            self.assertTrue(os.path.exists(prompt))
            rev = self.run_py("ticket_creator.py", "--revise", "1", "--reason", "estimate")
            self.assertEqual(rev.returncode, 0, rev.stdout + rev.stderr)
            out, err = ctl.communicate(timeout=240)
        finally:
            if ctl.poll() is None:
                ctl.terminate()
                ctl.communicate()
        self.assertEqual(ctl.returncode, 0, out + err)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["token_estimate"]), ("landed", 123))
        events = [h["event"] for h in t["history"]]
        start = max(i for i, h in enumerate(t["history"]) if h["event"] == "round start" and h.get("round") == 1)
        self.assertLess(start, events.index("revised"))
        self.assertLess(events.index("revised"), events.index("merged"))
        self.assertNotIn("feedback", events)


class RoundEndOrderUnchanged(LoopCase):
    """#92 A4: worker and verifier both end normally: the round's result, cost rows and events are
    those of the base commit (the event list is a literal recorded there)."""

    EVENTS = ["round start", "cases ready", "merged", "landed"]   # recorded on the base commit

    def test_both_end_normally_the_round_is_as_before(self):
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        events = [h["event"] for h in t["history"]]
        start = max(i for i, h in enumerate(t["history"]) if h["event"] == "round start" and h.get("round") == 1)
        self.assertIn("merged", events[start:])
        rows = sorted(((c["role"], c["outcome"]) for c in t["cost"] if c.get("round") == 1
                       and c["role"] in ("worker", "verifier")))
        self.assertEqual(rows, [("verifier", "cases"), ("worker", "done")])
        self.assertEqual(events[start:], self.EVENTS)


class NotOwnedWrites(LoopCase):
    """Issuer.save() and integrate() write nothing and move nothing once the ticket is no longer
    running under the issuer's claim stamp; _go() turns that into one stderr line and exit 2."""

    def setUp(self):
        super().setUp()
        import ticket_issuer
        from core.config import Config
        self.ti = ticket_issuer
        self.add(1, state="running", target="int/g1", group="g1")
        self.issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        self.issuer.claim()

    def take_away(self, **fields):
        def change(tx):
            row = tx.ticket("1")
            row.update(fields)
            row.setdefault("history", []).append({"event": "taken away by the test"})
            tx.put_ticket(row)
        self.pool.update(change, "test: #1 taken away")
        return self.snap().ticket("1")

    def assert_refused(self, fn, before):
        with self.assertRaises(self.ti.NotOwned) as ctx:
            fn()
        self.assertEqual(self.snap().ticket("1"), before)
        return str(ctx.exception)

    def test_claim_keeps_the_stamp_it_wrote_and_its_own_ticket_is_still_written(self):
        self.assertEqual(self.snap().ticket("1")["run"], self.issuer.run_stamp)
        self.issuer.save(lambda t: t.__setitem__("round", 1), "round start")
        self.assertEqual(self.snap().ticket("1")["round"], 1)

    def test_a_released_ticket_takes_no_write(self):
        before = self.take_away(state="ready", run=None)
        msg = self.assert_refused(lambda: self.issuer.save(lambda t: t.__setitem__("round", 9), "x"),
                                  before)
        self.assertEqual(msg, "#1 is no longer this issuer's ticket (state ready)")
        self.assert_refused(lambda: self.issuer.stuck("env", "broken"), before)
        self.assert_refused(lambda: self.issuer.release("signal 15", [{"role": "worker"}]), before)
        self.assertEqual([p for p in self.snap().inbox.values() if str(p.get("ref")) == "1"], [])

    def test_another_stamp_takes_no_write(self):
        other = {"pid": 1, "host": "another-host", "boot": "b", "started": osx.now()}
        before = self.take_away(run=other)
        self.assert_refused(lambda: self.issuer.on_quota("wait", row={"role": "worker"},
                                                         until=time.time() + 60), before)
        self.assert_refused(lambda: self.issuer.on_quota("over"), before)
        self.assert_refused(lambda: self.issuer.save(lambda t: self.issuer._merged(t, []), "merged"),
                            before)

    def test_a_merged_ticket_is_not_turned_into_stuck(self):
        before = self.take_away(state="merged", run=None)
        msg = self.assert_refused(lambda: self.issuer.stuck("rounds", "x"), before)
        self.assertIn("(state merged)", msg)

    def fake_git(self, behind):
        repo, g = mock.Mock(), mock.Mock()
        repo.sha.return_value = "old"
        g.is_ancestor.return_value = not behind
        g.merge.return_value = (True, "")
        g.sha.return_value = "new"
        self.issuer.repo = repo
        return repo, g

    def test_integrate_neither_merges_nor_moves_a_ticket_that_is_not_its_own(self):
        before = self.take_away(state="ready", run=None)
        for behind in (True, False):
            repo, g = self.fake_git(behind)
            self.assert_refused(lambda: self.issuer.integrate(g, before), before)
            g.merge.assert_not_called()
            repo.move_ref.assert_not_called()

    def test_integrate_moves_the_target_of_its_own_ticket(self):
        repo, g = self.fake_git(False)
        repo.move_ref.return_value = True
        self.assertIsNone(self.issuer.integrate(g, self.snap().ticket("1")))
        repo.move_ref.assert_called_once_with("int/g1", "new", "old")

    def run_go(self, issuer):
        # _outcome() sets SIGTERM/SIGINT to SIG_IGN on Interrupted (a real issuer exits right after);
        # restore them so later tests' children are not born with TERM ignored, which bash cannot trap.
        for sig in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            rc = self.ti._go(issuer)
        return rc, [line for line in err.getvalue().splitlines() if line.strip()]

    def test_go_ends_a_stuck_or_interrupted_issuer_whose_ticket_is_gone_with_one_line_and_2(self):
        before = self.take_away(state="ready", run=None)
        for raised in (self.ti.Stuck("env", "broken"), self.ti.Interrupted("signal 15")):
            def go(exc=raised):
                raise exc
            with mock.patch.object(self.issuer, "go", go):
                rc, lines = self.run_go(self.issuer)
            self.assertEqual(rc, 2)
            self.assertEqual(lines, ["ticket_issuer: #1 is no longer this issuer's ticket (state "
                                     "ready); stopped without writing"])
            self.assertEqual(self.snap().ticket("1"), before)
            self.assertEqual([p for p in self.snap().inbox.values() if str(p.get("ref")) == "1"], [])


class T115Acceptance(LoopCase):
    """Ticket #115 (issue #4b): a blocked hand-in's failing ids are run by devloop; when they pass,
    the worker runs again in a round that does not count. Expected values come from the ticket and
    the fakes (fake_agent 'blocked_failing', fake_tests' rerun rows), never from ticket_issuer.py."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        clean = {k: v for k, v in os.environ.items() if not k.startswith("DEVLOOP_")}
        patch = mock.patch.dict(os.environ, clean, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids

    def run_loop(self):
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap()

    def ids_run(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.strip() for line in fh if line.strip()]

    def decision_pages(self, snap):
        return [row for row in snap.inbox.values() if row.get("kind") == "decision" and row.get("ref") == "1"]

    def worker_rows(self, t):
        return [(row.get("round"), row.get("model")) for row in t.get("cost") or [] if row.get("role") == "worker"]

    # ------------------------------------------------------------ acceptance 1

    def test_1_the_worker_prompt_shows_a_blocked_hand_in_with_failing_ids(self):
        import string
        from core import agents
        fields = {f for _, f, _, _ in string.Formatter().parse(agents.raw("worker.md")) if f}
        text = agents.render("worker.md", {f: "VALUE_%s" % f for f in fields})
        self.assertIn('"blocked"', text)
        self.assertIn('"failing"', text, "worker.md does not show a blocked hand-in with a \"failing\" list")

    # ------------------------------------------------------------ acceptance 2

    def test_2_passing_ids_give_a_free_agent_env_round_and_the_ticket_lands(self):
        self.config(max_rounds=1)
        self.add(1)
        self.plan(worker={"1": ["blocked_failing", "ok"]})
        snap = self.run_loop()
        t = snap.ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t.get("stuck"))
        fed = [h for h in t["history"] if h["event"] == "feedback" and h.get("round") == 1]
        self.assertEqual([h.get("free") for h in fed], ["agent_env"], t["history"])
        prompt = os.path.join(self.tmp, "wt", "runs", "1", "r2-worker", "prompt.md")
        self.assertTrue(os.path.exists(prompt), "no round-2 worker prompt at %s" % prompt)
        with open(prompt) as fh:
            text = fh.read()
        self.assertIn("passed when devloop ran them", text)
        self.assertIn("suite.base", text)
        self.assertEqual(self.ids_run(), ["suite.base"])
        self.assertEqual(self.decision_pages(snap), [])

    # ------------------------------------------------------------ acceptance 3

    def test_3_the_free_round_runs_the_next_command_of_a_two_command_chain(self):
        self.config(agents=dict({r: AGENT for r in ROLES},
                                worker_simple=[BARE_AGENT + ["--model", "w1"], BARE_AGENT + ["--model", "w2"]]))
        self.add(1)
        self.plan(worker={"1": ["blocked_failing", "ok"]})
        t = self.run_loop().ticket("1")
        self.assertEqual(t["state"], "landed", t.get("stuck"))
        self.assertEqual(self.worker_rows(t), [(1, "w1"), (2, "w2")])

    def test_3_a_chain_of_one_command_runs_the_same_command_again(self):
        self.config(agents=dict({r: AGENT for r in ROLES}, worker_simple=[BARE_AGENT + ["--model", "w1"]]))
        self.add(1)
        self.plan(worker={"1": ["blocked_failing", "ok"]})
        t = self.run_loop().ticket("1")
        self.assertEqual(t["state"], "landed", t.get("stuck"))
        self.assertEqual(self.worker_rows(t), [(1, "w1"), (2, "w1")])

    def test_a_simple_tickets_verifier_runs_the_verifier_simple_chain(self):
        def verifier_rows(t):
            return [row.get("model") for row in t.get("cost") or [] if row.get("role") == "verifier"]
        self.config(agents=dict({r: AGENT for r in ROLES}, verifier=[BARE_AGENT + ["--model", "v-full"]],
                                verifier_simple=[BARE_AGENT + ["--model", "v-simple"]]))
        self.add(1)
        self.add(2, complexity="complex")
        snap = self.run_loop()
        self.assertEqual([snap.ticket(i)["state"] for i in ("1", "2")], ["landed", "landed"])
        self.assertEqual(verifier_rows(snap.ticket("1")), ["v-simple"])
        self.assertEqual(verifier_rows(snap.ticket("2")), ["v-full"])

    # ------------------------------------------------------------ acceptance 4

    def test_4_ids_that_do_not_pass_leave_one_decision_page(self):
        self.env["FAKE_FAILING"] = '["impl.impl_1.txt"]'
        self.add(1)
        self.plan(worker={"1": ["blocked_failing"]})
        snap = self.run_loop()
        t = snap.ticket("1")
        self.assertEqual(t["state"], "stuck")
        self.assertEqual(t["stuck"]["reason"], "decision")
        self.assertEqual(self.ids_run(), ["impl.impl_1.txt"], "devloop did not run the worker's ids")
        found = self.decision_pages(snap)
        self.assertEqual(len(found), 1, found)
        self.assertIn("cannot reach 127.0.0.1 from this sandbox", found[0]["text"])
        self.assertIn("impl.impl_1.txt", found[0]["text"])

    # ------------------------------------------------------------ acceptance 5

    def test_5_a_worker_that_keeps_blocking_stops_at_twice_max_rounds(self):
        self.config(max_rounds=1)
        self.add(1)
        self.plan(worker={"1": ["blocked_failing"]})
        t = self.run_loop().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"], t["round"]), ("stuck", "rounds", 2), t.get("stuck"))
        self.assertIn("2 rounds used and still not passing (0 real red, 2 free: 0 merge conflict, "
                      "0 revision, 2 agent environment)", t["stuck"]["text"])


class T11Acceptance(LoopCase):
    """Ticket #11: a revision the opener finished reaches the pool even when the worker is stopped."""

    def runs_dir(self):
        return os.path.join(self.tmp, "wt", "runs", "1")

    def revise_dirs(self):
        return [d for d in os.listdir(self.runs_dir()) if d.startswith("revise-")]

    def revise_out(self):
        path = os.path.join(self.runs_dir(), "r1-worker", "revise.out")
        if not os.path.exists(path):
            return "(no %s)" % path
        with open(path) as fh:
            return fh.read()

    def test_v1_a_revision_left_by_a_stopped_worker_is_applied_before_round_two(self):
        """Items 1-3: one run with a worker that overruns its timeout while the opener hands in."""
        self.config(agent_timeout_seconds=5)
        self.add(1)
        self.plan(worker={"1": ["revise_overrun", "ok"]}, creator={"1": ["revised_hold"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        # item 1
        prompt = os.path.join(self.runs_dir(), "r2-worker", "prompt.md")
        self.assertTrue(os.path.exists(prompt), "no round-2 worker prompt")
        with open(prompt) as fh:
            self.assertIn("a possible thing", fh.read())
        # item 2
        t = self.snap().ticket("1")
        names = [h.get("event") for h in t["history"]]
        self.assertEqual(names.count("revised"), 1, names)
        starts = [i for i, n in enumerate(names) if n == "round start"]
        self.assertGreaterEqual(len(starts), 2, names)
        self.assertLess(names.index("revised"), starts[1], names)
        revised = t["history"][names.index("revised")]
        self.assertEqual(revised.get("applied_by"), "issuer", revised)
        dirs = self.revise_dirs()
        self.assertEqual(len(dirs), 1, dirs)
        self.assertEqual(revised.get("run"), dirs[0], revised)
        # item 3
        self.assertTrue(os.path.isdir(os.path.join(self.runs_dir(), "r2-verifier")),
                        "round 2 did not start the verifier again")
        self.assertEqual(t["state"], "landed")
        self.assertEqual(t["acceptance"], ["a possible thing"])

    def test_v2_a_revision_on_the_normal_path_records_its_run(self):
        """Item 4: the worker waits for the opener; the event names its run and no applied_by."""
        self.add(1)
        self.plan(worker={"1": ["revise", "ok"]}, creator={"1": ["revised"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "landed", (t.get("stuck"), t["history"]))
        events = [h for h in t["history"] if h.get("event") == "revised"]
        self.assertEqual(len(events), 1, t["history"])
        dirs = self.revise_dirs()
        self.assertEqual(len(dirs), 1, dirs)
        self.assertEqual(events[0].get("run"), dirs[0], events[0])
        self.assertNotIn("applied_by", events[0], (events[0], self.revise_out()))

    def test_v2_interleaved_a_revision_mid_commit_is_not_seen(self):
        """T11 v2's flake one layer down (#47): the worker's ticket_creator.py has put the revised
        ticket file in place and holds the pool lock for its commit. A watch that saw the revision
        then stopped the worker, killed the creator before its commit (the next sync reset the file
        away) and the issuer applied the hand-in itself (applied_by issuer). The watch must see the
        revision only once the write is committed."""
        import ticket_issuer
        from core.config import Config
        self.add(1, state="running", target="int/g1", group="g1",
                 history=[{"at": osx.now(), "event": "round start", "round": 1}])
        issuer = ticket_issuer.Issuer(Config(self.proj), Pool(self.pool_path, remote=None), "1", "int/g1")
        seen = []

        def revise(tx):
            t = tx.ticket("1")
            pool_mod.event(t, "revised", source="worker", fields=["acceptance"], cases_wrong=True,
                           run="revise-x")
            tx.put_ticket(t)
            seen.append(issuer.revision_seen())   # the file is in place; the commit is not made yet
        self.pool.update(revise, "test: revised")
        seen.append(issuer.revision_seen())
        self.assertEqual(seen, [False, True])


class RebaseRoundUnits(LoopCase):
    """Issuer.rebase_round (D-098) called on its own: what it leaves alone."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        from core.config import Config
        self.sides = 0
        self.side("int/g1", "main", "README.md", "group\n", "group work")
        self.target = git(self.proj, "rev-parse", "int/g1")
        self.cfg = Config(self.proj)

    def side(self, branch, start, path, text, subject):
        self.sides += 1
        where = os.path.join(self.tmp, "side-%d" % self.sides)
        new = ["-b", branch] if start else []
        git(self.proj, "worktree", "add", "-q", *new, where, start or branch)
        full = os.path.join(where, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
        git(where, "add", "-A")
        git(where, "commit", "-q", "-m", subject)
        git(self.proj, "worktree", "remove", "--force", where)
        return git(self.proj, "rev-parse", branch)

    def issuer(self, **extra):
        import ticket_issuer
        self.add(1, state="running", target="int/g1", group="g1", **extra)
        issuer = ticket_issuer.Issuer(self.cfg, self.pool, "1", "int/g1")
        issuer.claim()
        return issuer

    def events(self, name):
        return [h for h in self.snap().ticket("1").get("history") or [] if h.get("event") == name]

    def test_a_branch_already_on_its_start_with_only_its_own_commits_is_kept(self):
        head = self.side("t/1", "int/g1", "mine.txt", "m\n", "mine")
        t, conflicts = self.issuer().rebase_round(self.snap().ticket("1"), 1)
        self.assertEqual(conflicts, [])
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), head)
        self.assertEqual(self.events("rebased"), [])
        self.assertEqual(t["branch_base"], {"t/1": self.target})

    def test_uncommitted_changes_become_a_devloop_commit_that_is_replayed(self):
        self.side("t/1", "main", "mine.txt", "m\n", "work 1")
        issuer = self.issuer()
        os.makedirs(self.cfg.worktree_root, exist_ok=True)
        git(self.proj, "worktree", "add", "-q", issuer.wt, "t/1")
        with open(os.path.join(issuer.wt, "mine.txt"), "w") as fh:
            fh.write("local\n")
        issuer.rebase_round(self.snap().ticket("1"), 2)
        self.assertEqual(git(self.proj, "log", "--format=%an|%cn|%s", self.target + "..t/1").splitlines(),
                         ["devloop|devloop|devloop: uncommitted changes in t/1 at the start of round 2",
                          "t|devloop|work 1"])
        ev = self.events("rebased")
        self.assertEqual(len(ev), 1, ev)
        self.assertEqual((ev[0]["branch"], ev[0]["onto"], ev[0]["base"], ev[0]["replayed"]),
                         ("t/1", "int/g1", self.target, 2))


class T90LoopAcceptance(LoopCase):
    """#90: what a worker run that ended in an error left uncommitted becomes the round-start commit."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k, None)

    def test_1_new_and_edited_files_of_an_errored_run_are_one_devloop_commit(self):
        self.add(1, needs_verifier=False)
        self.plan(worker={"1": ["wip_error", "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        self.assertEqual(self.state(1), "landed")
        subject = "devloop: uncommitted changes in t/1 at the start of round 2"
        log = git(self.proj, "log", "--format=%H|%an|%s", "main").splitlines()
        hits = [ln.split("|", 1)[0] for ln in log if ln.split("|", 1)[1] == "devloop|" + subject]
        self.assertEqual(len(hits), 1, log)
        self.assertEqual(sorted(git(self.proj, "show", "--name-only", "--format=", hits[0]).split()),
                         ["README.md", "error-wip.txt"])


class T90Acceptance(LoopCase):
    """#90: rebase_round saves the worktree and the verifier's clone with wip_commit."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        from core.config import Config
        self.sides = 0
        self.target = self.side("int/g1", "main", "README.md", "group\n", "group work")
        self.cfg = Config(self.proj)

    side = RebaseRoundUnits.side
    issuer = RebaseRoundUnits.issuer

    def ticket_tree(self, ignore=False):
        if ignore:
            self.side("t/1", "int/g1", ".gitignore", "*.log\n", "work 1")
        else:
            self.side("t/1", "int/g1", "keep.txt", "k\n", "work 1")
        self.side("t/1", None, "mine.txt", "m\n", "work 2")
        issuer = self.issuer()
        os.makedirs(self.cfg.worktree_root, exist_ok=True)
        git(self.proj, "worktree", "add", "-q", issuer.wt, "t/1")
        return issuer

    def write(self, root, files):
        for name, text in files.items():
            full = os.path.join(root, name)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(text)

    def test_2_an_edit_and_a_new_file_are_one_devloop_commit(self):
        issuer = self.ticket_tree()
        self.write(issuer.wt, {"mine.txt": "local\n", "new.txt": "new\n"})
        issuer.rebase_round(self.snap().ticket("1"), 2)
        subject = "devloop: uncommitted changes in t/1 at the start of round 2"
        log = git(self.proj, "log", "--format=%an <%ae>|%cn <%ce>|%s", "int/g1..t/1").splitlines()
        self.assertEqual(log[0], "devloop <devloop@localhost>|devloop <devloop@localhost>|" + subject)
        self.assertEqual(sum(1 for ln in log if ln.endswith("|" + subject)), 1, log)
        self.assertEqual(sorted(git(self.proj, "show", "--name-only", "--format=", "t/1").split()),
                         ["mine.txt", "new.txt"])
        self.assertEqual(git(issuer.wt, "status", "--porcelain"), "")

    def test_5_an_ignored_file_is_left_out(self):
        issuer = self.ticket_tree(ignore=True)
        self.write(issuer.wt, {"mine.txt": "local\n", "new.txt": "new\n", "noise.log": "noise\n"})
        issuer.rebase_round(self.snap().ticket("1"), 2)
        self.assertEqual(sorted(git(self.proj, "show", "--name-only", "--format=", "t/1").split()),
                         ["mine.txt", "new.txt"])
        self.assertTrue(os.path.exists(os.path.join(issuer.wt, "noise.log")))
        self.assertIn("!! noise.log", git(issuer.wt, "status", "--porcelain", "--ignored").splitlines())

    def test_3_the_verifier_clone_is_saved_the_same_way(self):
        from core import worktrees
        from core.gitx import Git
        self.side("t/1-cases", "int/g1", "cases/c.txt", "case\n", "cases 1")
        self.side("t/1", "t/1-cases", "mine.txt", "m\n", "work 1")
        issuer = self.issuer(cases={"branch": "t/1-cases", "run": ["c"]})
        os.makedirs(self.cfg.worktree_root, exist_ok=True)
        worktrees.cases_clone(self.cfg, Git(self.proj), issuer.cwt, "t/1-cases")
        self.write(issuer.cwt, {"cases/c.txt": "changed\n", "cases/new_case.txt": "new\n"})
        issuer.rebase_round(self.snap().ticket("1"), 2)
        subject = "devloop: uncommitted changes in t/1-cases at the start of round 2"
        log = git(self.proj, "log", "--format=%H|%an|%s", "int/g1..t/1-cases").splitlines()
        hits = [ln.split("|", 1)[0] for ln in log if ln.split("|", 1)[1] == "devloop|" + subject]
        self.assertEqual(len(hits), 1, log)
        self.assertEqual(sorted(git(self.proj, "show", "--name-only", "--format=", hits[0]).split()),
                         ["cases/c.txt", "cases/new_case.txt"])


class T20Acceptance(LoopCase):
    """Ticket #20: a ticket that needs a verifier merges only on cases written after its latest
    cases_wrong revision; never with an empty case list."""

    def runs_dir(self):
        return os.path.join(self.tmp, "wt", "runs", "1")

    def run_loop(self):
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def assert_merged_on_fresh_cases(self, t, nth_start):
        names = [h.get("event") for h in t["history"]]
        starts = [i for i, n in enumerate(names) if n == "round start"]
        self.assertGreaterEqual(len(starts), nth_start, names)
        start = starts[nth_start - 1]
        merged = [i for i, n in enumerate(names) if n == "merged"]
        self.assertEqual(len(merged), 1, names)
        self.assertGreater(merged[0], start, names)
        self.assertTrue(any(n == "cases ready" for n in names[start + 1:]), names)

    def test_1_a_revision_during_a_verifier_round_lands_in_round_two(self):
        self.plan(worker={"1": ["revise", "ok"]}, creator={"1": ["revised"]})
        t = self.run_loop()
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t["history"])
        self.assert_merged_on_fresh_cases(t, 2)
        self.assertTrue(os.path.isdir(os.path.join(self.runs_dir(), "r2-verifier")))
        self.assertTrue(os.path.isdir(os.path.join(self.runs_dir(), "r2-worker")))

    def test_2_a_revision_in_a_round_without_a_verifier_lands_in_round_three(self):
        self.plan(worker={"1": ["wrong", "revise", "ok"]}, creator={"1": ["revised"]})
        t = self.run_loop()
        self.assertEqual((t["state"], t["round"]), ("landed", 3), t["history"])
        self.assert_merged_on_fresh_cases(t, 3)
        roles = [(c["role"], c["round"]) for c in t.get("cost") or []]
        self.assertIn(("verifier", 3), roles)
        prompt = os.path.join(self.runs_dir(), "r3-worker", "prompt.md")
        self.assertTrue(os.path.exists(prompt), "no round-3 worker prompt")
        with open(prompt) as fh:
            self.assertIn("threw out the verifier's cases", fh.read())

    def test_3_a_revision_in_the_last_round_goes_stuck_not_merged(self):
        self.config(max_rounds=1)
        self.plan(worker={"1": ["revise"]}, creator={"1": ["revised"]})
        t = self.run_loop()
        self.assertEqual(t["state"], "stuck", t["history"])
        self.assertEqual(t["stuck"]["reason"], "rounds", t["stuck"])
        self.assertFalse(self.main_has("impl_1.txt"))
        self.assertTrue(t["feedback"], "no feedback entry")
        self.assertIn("threw out the verifier's cases", str(t["feedback"][-1]))

    def test_4_run_cases_refuses_a_ticket_that_needs_a_verifier_and_has_no_cases(self):
        import ticket_issuer
        from core.config import Config
        self.assertTrue(hasattr(ticket_issuer.Issuer, "run_cases"))
        issuer = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        issuer.cfg, issuer.id, issuer.deadline = Config(self.proj), "1", time.time() + 60
        for t in ({"needs_verifier": True, "cases": None},
                  {"cases": {"branch": "t/1-cases", "run": []}}):
            out = issuer.run_cases(t)
            self.assertIsInstance(out, str, t)
            self.assertTrue(out, t)
            self.assertIn("no acceptance cases", out)

    def test_5_a_revision_its_stopped_creator_did_not_write_is_applied_before_the_round_ends(self):
        # The worker's ticket_creator.py was stopped with it after the opener handed in: the
        # revision is applied before the round's feedback is chosen, so the cases still go.
        import ticket_issuer
        issuer = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        issuer.cfg, issuer.id, issuer.pool, issuer.started = object(), "1", object(), 100.0
        t = {"history": [{"event": "round start", "round": 2}]}
        issuer.ticket = lambda: t
        issuer.save = mock.Mock()

        def applied(cfg, pool, ident, since):
            self.assertEqual((ident, since), ("1", 100.0))
            t["history"].append({"event": "revised", "cases_wrong": True})
            return ["revise-1"]
        with mock.patch.object(ticket_issuer.ticket_creator, "apply_unapplied", side_effect=applied) as ap, \
                mock.patch.object(ticket_issuer.ticket_creator, "drop_cases") as drop:
            out = issuer.revised_mid_round([], [])
        self.assertEqual(out, ticket_issuer.THROWN_OUT)
        ap.assert_called_once()
        drop.assert_called_once_with(issuer.cfg, "1")


class AbortInProgress(GitIsolatedCase):
    """abort_in_progress: a stale index.lock a stopped agent's git left in the worktree goes"""

    def test_a_stale_index_lock_in_a_worktree_is_removed(self):
        import ticket_issuer
        from core.gitx import Git
        tmp = tempfile.mkdtemp(prefix="loop-abort-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        repo, wt = os.path.join(tmp, "repo"), os.path.join(tmp, "wt")
        git(tmp, "init", "-q", repo)
        for k, v in (("user.name", "t"), ("user.email", "t@t")):
            git(repo, "config", k, v)
        with open(os.path.join(repo, "a.txt"), "w") as fh:
            fh.write("a\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "a")
        git(repo, "worktree", "add", "-q", "-b", "t/1", wt)
        lock = os.path.join(repo, ".git", "worktrees", "wt", "index.lock")
        open(lock, "w").close()
        with open(os.path.join(wt, "a.txt"), "w") as fh:
            fh.write("b\n")
        g = Git(wt)
        self.assertFalse(g.run("commit", "-q", "-a", "-m", "x", check=False).ok, "the lock blocks git")
        ticket_issuer.abort_in_progress(g)
        self.assertFalse(os.path.exists(lock))
        g.run("commit", "-q", "-a", "-m", "x")
        self.assertFalse(g.dirty())


class T22Acceptance(LoopCase):
    """Ticket #22: an interrupted ticket_issuer records one cost row for every agent run of the
    interrupted round; Pending.stop() returns the stopped run's row."""

    KEYS = ("role", "model", "effort", "command", "round", "seconds", "at", "outcome", "run_dir",
            "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "usd",
            "session_id")

    # ------------------------------------------------------------ Pending.stop() (items 1, 2)

    def start_worker(self, command):
        from core import agents
        from core.config import Config
        self.config(agents=dict({r: AGENT for r in ROLES}, worker=command))
        saved = {k: os.environ.get(k) for k in ("DEVLOOP_SLOT", "KEEPDAG_ROOT")}

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        cfg = Config(self.proj)
        p = agents.start(cfg, "worker", "prompt", self.proj, os.path.join(self.tmp, "run"), 60)
        self.addCleanup(p.stop)
        return p

    def test_1_stop_returns_an_interrupted_row_with_unknown_tokens(self):
        p = self.start_worker(["python3", "-c", "import sys, time; sys.stdin.read(); time.sleep(60)"])
        time.sleep(0.6)
        row = p.stop()
        self.assertIsInstance(row, dict, "Pending.stop() returned %r, not a cost row" % (row,))
        for k in self.KEYS:
            self.assertIn(k, row, "cost row lacks %r: %r" % (k, row))
        self.assertEqual(row["outcome"], "interrupted")
        self.assertEqual(row["role"], "worker")
        self.assertIsInstance(row["seconds"], (int, float))
        self.assertGreater(row["seconds"], 0)
        for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "usd",
                  "session_id"):
            self.assertIsNone(row[k], "%s should be unknown (None): %r" % (k, row))

    def test_2_stop_reads_a_claude_runs_tokens_from_its_transcript(self):
        bindir = os.path.join(self.tmp, "fake-claude-bin")
        os.makedirs(bindir)
        exe = os.path.join(bindir, "claude")
        with open(exe, "w") as fh:
            fh.write("#!/bin/sh\ncat > /dev/null\nexec sleep 60\n")
        os.chmod(exe, 0o755)
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        old_home = os.environ.get("HOME")
        self.addCleanup(lambda: os.environ.__setitem__("HOME", old_home) if old_home is not None
                        else os.environ.pop("HOME", None))
        os.environ["HOME"] = home
        p = self.start_worker([exe])
        import re
        folder = os.path.join(home, ".claude", "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(self.proj)))
        os.makedirs(folder)
        time.sleep(0.3)
        lines = [{"type": "assistant", "message": {"id": "msg_a", "usage": {
                     "input_tokens": 11, "output_tokens": 5, "cache_read_input_tokens": 100,
                     "cache_creation_input_tokens": 7}}},
                 {"type": "assistant", "message": {"id": "msg_b", "usage": {
                     "input_tokens": 30, "output_tokens": 9, "cache_read_input_tokens": 200,
                     "cache_creation_input_tokens": 0}}},
                 {"type": "assistant", "message": {"id": "msg_a", "usage": {
                     "input_tokens": 11, "output_tokens": 5, "cache_read_input_tokens": 100,
                     "cache_creation_input_tokens": 7}}}]
        with open(os.path.join(folder, "sess-t22.jsonl"), "w") as fh:
            for line in lines:
                fh.write(json.dumps(line) + "\n")
        time.sleep(0.3)
        row = p.stop()
        self.assertIsInstance(row, dict, "Pending.stop() returned %r, not a cost row" % (row,))
        self.assertEqual(row.get("outcome"), "interrupted", row)
        self.assertEqual(row.get("command"), "claude", row)
        self.assertEqual(row.get("input_tokens"), 41, row)
        self.assertIs(row.get("from_transcript"), True, row)
        self.assertEqual(row.get("session_id"), "sess-t22", row)

    # ------------------------------------------------------------ the issuer (items 4, 5, 6)

    def issue(self, roles, sig, **ticket):
        # when the suite itself runs inside a devloop agent, its ticket must not leak into the issuer
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.add(1, state="running", target="int/g1", group="g1", **ticket)
        self.pool.update(lambda tx: tx.put_group({"id": "g1", "state": "open", "members": ["1"],
                                                  "job": None}), "test: group g1")
        git(self.proj, "branch", "int/g1", "main")
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", "1",
                                 "--target", "int/g1"], cwd=self.proj, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.terminate())
        logs = [os.path.join(self.tmp, "wt", "runs", "1", "r1-%s" % r, "agent-1.log") for r in roles]
        deadline = time.time() + 60
        while not all(os.path.exists(f) for f in logs):
            if proc.poll() is not None:
                out, err = proc.communicate()
                self.fail("issuer exited (rc %s) before %s ran: %s" % (proc.returncode, roles, out + err))
            if time.time() > deadline:
                proc.terminate()
                out, err = proc.communicate(timeout=60)
                self.fail("%s never started; runs: %s; issuer said: %s" % (
                    roles, sorted(glob.glob(os.path.join(self.tmp, "wt", "runs", "*", "*", "*"))),
                    out + err + json.dumps(self.snap().ticket("1").get("feedback"))))
            time.sleep(0.1)
        time.sleep(1)
        proc.send_signal(sig)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 4, out + err)
        return self.snap().ticket("1")

    def test_4_sigterm_while_worker_and_verifier_run_records_both(self):
        self.plan(worker={"1": ["sleep"]}, verifier={"1": ["sleep"]})
        t = self.issue(["worker", "verifier"], signal.SIGTERM)
        self.assertEqual(t["state"], "ready")
        rows = t.get("cost") or []
        self.assertEqual(sorted(r.get("role") for r in rows), ["verifier", "worker"], rows)
        for r in rows:
            self.assertEqual(r.get("outcome"), "interrupted", r)
            self.assertEqual(r.get("round"), 1, r)
            self.assertTrue(str(r.get("run_dir")).rstrip("/").endswith("r1-%s" % r["role"]), r)

    def test_5_sigint_while_the_only_worker_runs_records_it(self):
        self.plan(worker={"1": ["sleep"]})
        t = self.issue(["worker"], signal.SIGINT, needs_verifier=False)
        rows = t.get("cost") or []
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual((rows[0].get("role"), rows[0].get("outcome"), rows[0].get("round")),
                         ("worker", "interrupted", 1), rows)

    def test_an_approval_survives_a_round_interrupted_before_it_merges(self):
        """A hard_block approval is consumed when the approved change merges, not at round start:
        SIGTERM in round 1 leaves it pending, so the next round again runs no worker."""
        import ticket_issuer
        self.plan(verifier={"1": ["sleep", "ok"]})
        approval = {"by": "user", "fingerprint": "ab" * 32, "paths": ["docs/DECISIONS.md"], "lines": []}
        t = self.issue(["verifier"], signal.SIGTERM, approval=approval, approval_pending=True)
        self.assertEqual(t["state"], "ready")
        self.assertIn("round start", [h.get("event") for h in t["history"]])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "runs", "1", "r1-worker")))
        self.assertIs(t.get("approval_pending"), True, t.get("history"))
        self.assertTrue(ticket_issuer.approval_pending(t))
        # the next run's round 1 again runs no worker; the approval ends once a round's feedback
        # sends the work back to the worker (here: the empty change fails the red check)
        self.pool.update(lambda tx: tx.put_ticket(dict(tx.ticket("1"), state="running", target="int/g1")),
                         "test: claimed again")
        res = self.run_py("ticket_issuer.py", "--id", "1", "--target", "int/g1")
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "merged", res.stdout + res.stderr + json.dumps(t.get("feedback")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "runs", "1", "r1-worker")))
        self.assertIs(t.get("approval_pending"), False)

    def test_6_sigterm_while_the_reviewer_runs_keeps_the_handed_in_rows(self):
        self.plan(reviewer={"1": ["sleep"]})
        t = self.issue(["reviewer"], signal.SIGTERM, complexity="complex")
        rows = t.get("cost") or []
        self.assertEqual(sorted((r.get("role"), r.get("outcome"), r.get("round")) for r in rows),
                         [("reviewer", "interrupted", 1), ("verifier", "cases", 1), ("worker", "done", 1)],
                         rows)


class T131Acceptance(LoopCase):
    """#131: an issuer whose ticket is no longer its own (released to ready, or claimed under another
    stamp) while its worker runs stops without writing anything, moves no branch and exits 2."""

    FIELDS = ("state", "run", "round", "feedback", "cost", "cases", "history")

    def setUp(self):
        super().setUp()
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(k, None)

    def take_away(self, change):
        self.add(1, state="running", target="int/g1", group="g1", needs_verifier=False)
        self.pool.update(lambda tx: tx.put_group({"id": "g1", "state": "open", "members": ["1"],
                                                  "branch": "int/g1", "job": None}), "test: group g1")
        git(self.proj, "branch", "int/g1", "main")
        hold = os.path.join(self.tmp, "hold.sh")
        mark = os.path.join(self.tmp, "held")
        with open(hold, "w") as fh:
            fh.write("#!/bin/sh\nif [ ! -e %s ]; then touch %s; sleep 8; fi\nexec python3 %s\n"
                     % (mark, mark, os.path.join(HERE, "fake_agent.py")))
        self.config(agents={r: ["sh", hold] for r in ("worker", "worker_simple", "verifier", "reviewer")})
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", "1",
                                 "--target", "int/g1"], cwd=self.proj, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and osx.kill_tree(proc.pid, grace=1))
        log = os.path.join(self.tmp, "wt", "runs", "1", "r1-worker", "agent-1.log")
        deadline = time.time() + 30
        while not os.path.exists(log):
            if proc.poll() is not None:
                out, err = proc.communicate()
                self.fail("issuer exited (rc %s) before its worker ran: %s" % (proc.returncode, out + err))
            if time.time() > deadline:
                self.fail("the worker never started (no %s)" % log)
            time.sleep(0.1)
        self.assertIsNone(proc.poll(), "the issuer ended before the test's write")
        start = git(self.proj, "rev-parse", "int/g1")

        def write(tx):
            t = tx.ticket("1")
            change(t)
            tx.put_ticket(t)
        self.pool.update(write, "test: take #1 away from its issuer")
        after = self.snap().ticket("1")
        out, err = proc.communicate(timeout=90)
        return proc.returncode, out, err, start, after

    def check(self, rc, out, err, start, after, event):
        self.assertEqual(rc, 2, "issuer rc %s; stdout: %s; stderr: %s" % (rc, out, err))
        lines = [ln for ln in err.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, "stderr should be exactly one non-empty line: %r" % err)
        self.assertIn("#1 is no longer this issuer's ticket", lines[0])
        now = self.snap().ticket("1")
        for f in self.FIELDS:
            self.assertEqual(now.get(f), after.get(f), "ticket field %r changed after the test's write" % f)
        self.assertEqual((now.get("history") or [{}])[-1].get("event"), event, now.get("history"))
        self.assertEqual(git(self.proj, "rev-parse", "int/g1"), start, "int/g1 moved")
        about = [r for r in self.snap().inbox.values() if str(r.get("ref")) == "1"]
        self.assertEqual(about, [], "pages about #1: %r" % about)

    def test_1_released_to_ready_under_a_live_issuer(self):
        def release(t):   # what Controller._release_orphan writes
            t["state"], t["run"] = "ready", None
            t.setdefault("history", []).append({"event": "released by the test"})
        rc, out, err, start, after = self.take_away(release)
        self.assertEqual((after.get("state"), after.get("run")), ("ready", None))
        self.check(rc, out, err, start, after, "released by the test")

    def test_2_run_replaced_by_another_stamp_under_a_live_issuer(self):
        other = {"pid": 1, "host": "another-host", "boot": "b", "started": osx.now()}

        def claim(t):
            t["run"] = dict(other)
            t.setdefault("history", []).append({"event": "claimed by the test"})
        rc, out, err, start, after = self.take_away(claim)
        self.assertEqual((after.get("state"), after.get("run")), ("running", other))
        self.check(rc, out, err, start, after, "claimed by the test")
        self.assertEqual(self.snap().ticket("1").get("run"), other)


class T27Acceptance(LoopCase):
    """D-089 item 2: a merged or landed ticket is frozen for every caller (#27)."""

    def line(self, state):
        return ('#1 is feature complete (%s) and frozen: it cannot be revised or reopened. To overturn it, '
                'open a new ticket: actl new --request "..." (the new ticket may revert #1).' % state)

    def frozen(self, state):
        self.add(1)

        def change(tx):
            t = tx.ticket("1")
            t.update(state=state, group="g1", target="int/g1")
            tx.put_ticket(t)
            tx.write("inbox/p1.json", {"kind": "decision", "ref": "1", "text": "x", "at": osx.now(),
                                       "acked": False})
        self.pool.update(change, "test: #1 %s" % state)
        self.plan(creator={"1": ["revised"]})

    def assert_refused(self, res, state, prefix, page=True, line=None):
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertEqual(res.stdout, "")
        lines = res.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertIn("#1 is feature complete", lines[0])
        self.assertIn("actl new --request", lines[0])
        self.assertEqual(lines[0], prefix + (line or self.line(state)))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.plan_path), "count-creator-1")),
                         "no opener started")
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], state)
        self.assertEqual(t["acceptance"], ["a"])
        self.assertFalse(any(h.get("event") == "revised" for h in t.get("history") or []))
        if page:
            self.assertFalse(self.snap().inbox["p1"]["acked"], "a refused answer leaves the page unread")

    def revise(self, *args):
        return self.run_py("ticket_creator.py", "--revise", "1", *args)

    # acceptance 1
    def test_agents_cannot_revise_a_merged_ticket(self):
        for role in ("worker", "verifier", "fixer"):
            with self.subTest(role=role):
                self.setUp()
                self.frozen("merged")
                self.assert_refused(self.revise("--from", role, "--reason", "x"), "merged", "ticket_creator: ")

    # acceptance 2
    def test_a_worker_cannot_revise_a_landed_ticket(self):
        self.frozen("landed")
        self.assert_refused(self.revise("--from", "worker", "--reason", "x"), "landed", "ticket_creator: ")

    # acceptance 3
    def test_user_decisions_on_a_merged_ticket_are_refused(self):
        cases = [("--decision", "retry", "--page", "p1", "--via", "web", "--by", "user"),
                 ("--decision", "cancel", "--page", "p1", "--by", "user"),
                 ("--decision", "revise", "--reason", "do it differently", "--page", "p1", "--via", "web",
                  "--by", "user")]
        from core.pool import frozen_cancel_reason
        for args in cases:
            with self.subTest(decision=args[1]):
                self.setUp()
                self.frozen("merged")
                # a cancel is refused with the one cancel sentence `tickets cancel` gives (D-126 re-review item 2)
                line = frozen_cancel_reason("1", "merged", "g1") if args[1] == "cancel" else None
                self.assert_refused(self.revise("--from", "user", *args), "merged", "ticket_creator: ", line=line)

    def test_a_revise_decision_on_a_landed_ticket_is_refused(self):
        self.frozen("landed")
        res = self.revise("--from", "user", "--decision", "revise", "--reason", "do it differently",
                          "--page", "p1", "--via", "web", "--by", "user")
        self.assert_refused(res, "landed", "ticket_creator: ")

    # acceptance 4
    def test_tickets_ready_refuses_a_merged_ticket_and_cancel_points_to_its_group(self):
        self.frozen("merged")
        self.assert_refused(self.run_py("tickets.py", "ready", "--by", "user", "1"), "merged", "tickets: ")
        # audit F1: its commits are on int/g1; cancelling the ticket alone would land them anyway
        res = self.run_py("tickets.py", "cancel", "--by", "user", "1")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("actl tickets cancel g1", res.stderr)
        self.assertEqual(self.state(1), "merged")

    # acceptance 5
    def test_the_board_shows_no_answer_form_for_a_merged_ticket(self):
        import board
        from core.config import Config
        self.frozen("merged")
        page = board.render(Config(self.proj), self.snap(), key="k", query={"tab": "tickets"})
        self.assertIn("decision · 1 · ", page, "the page is listed by its header")
        self.assertNotIn("不改,再試一次", page)


class IssuerLock(LoopCase):
    """core/ticketlock helpers and the controller's reading of a free lock (#130)."""

    def setUp(self):
        super().setUp()
        from core.config import Config
        self.cfg = Config(self.proj)
        self.lock = os.path.join(self.tmp, "wt", "locks", "issuer-1.lock")

    def other_holds(self):
        """A child process that holds the lock until its stdin closes."""
        code = ("import fcntl, sys; fh = open(sys.argv[1], 'a'); fcntl.flock(fh, fcntl.LOCK_EX); "
                "print('held', flush=True); sys.stdin.read()")
        os.makedirs(os.path.dirname(self.lock), exist_ok=True)
        proc = subprocess.Popen([sys.executable, "-c", code, self.lock], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True)
        self.assertEqual(proc.stdout.readline().strip(), "held")
        self.addCleanup(lambda: (proc.stdin.close(), proc.wait(timeout=10), proc.stdout.close()))
        return proc

    def test_path_is_under_the_worktree_root(self):
        from core import ticketlock
        self.assertEqual(ticketlock.path(self.cfg, "1"), self.lock)

    def test_take_creates_the_folder_holds_and_never_removes_the_file(self):
        import fcntl
        from core import ticketlock
        self.assertFalse(os.path.exists(os.path.dirname(self.lock)))
        fd = ticketlock.take(self.cfg, "1")
        self.assertIsNotNone(fd)
        try:
            self.assertIsNone(ticketlock.take(self.cfg, "1"))       # a second open description is refused
            with open(self.lock, "a") as fh, self.assertRaises(BlockingIOError):
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            ino = os.stat(self.lock).st_ino
        finally:
            os.close(fd)
        self.assertEqual(os.stat(self.lock).st_ino, ino)
        fd = ticketlock.take(self.cfg, "1")
        self.assertIsNotNone(fd)
        os.close(fd)

    def test_held_reads_another_process_and_leaves_a_free_lock_free(self):
        from core import ticketlock
        self.assertFalse(ticketlock.held(self.cfg, "1"))
        self.assertFalse(ticketlock.held(self.cfg, "1"))            # the probe dropped what it took
        proc = self.other_holds()
        self.assertTrue(ticketlock.held(self.cfg, "1"))
        self.assertFalse(ticketlock.held(self.cfg, "2"))
        proc.stdin.close()
        proc.wait(timeout=10)
        self.assertFalse(ticketlock.held(self.cfg, "1"))
        self.assertTrue(os.path.exists(self.lock))

    def ctl(self, boot):
        import ticket_controller
        self.add(1, state="running", target="int/g1", group="g1", needs_verifier=False,
                 claimed_at="2026-01-01T00:00:00Z",
                 run={"pid": os.getpid(), "host": osx.host(), "boot": boot, "started": osx.now()})
        self.pool.update(lambda tx: tx.put_group({"id": "g1", "state": "open", "members": ["1"],
                                                  "branch": "int/g1", "job": None}), "test: g1")
        c = ticket_controller.Controller(self.cfg, self.pool)
        c.forever = False
        c.issued = []
        c.start_issuer = lambda ident, gid: c.issued.append((ident, gid))
        return c

    def test_free_lock_and_dead_stamp_release_the_ticket(self):
        c = self.ctl("not-this-boot")
        c.finish_jobs(self.snap())
        t = self.snap().tickets["1"]
        self.assertEqual(t["state"], "ready")
        self.assertIn("issuer ended without an outcome; dispatch again",
                      [h.get("event") for h in t.get("history") or []])

    def test_free_lock_and_live_stamp_adopt_the_issuer(self):
        c = self.ctl(osx.boot_id())
        run = self.snap().tickets["1"]["run"]
        c.finish_jobs(self.snap())
        t = self.snap().tickets["1"]
        self.assertEqual((t["state"], t["run"]), ("running", run))


class ApproveHardBlock(LoopCase):
    """tickets.py approve and the issuer's first round after it (#164, implementer's own cases)."""

    HB = {"paths": ["docs/DECISIONS.md"], "lines": [], "fingerprint": "ab" * 32}

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def stuck_one(self, **extra):
        self.add(1, state="stuck", round=1, stuck={"reason": "hard_block", "text": "x",
                                                   "at": "2026-11-28T00:00:00Z", "hard_block": self.HB}, **extra)
        return self.pool.report("decision", "1", "#1 is stuck (hard_block): x", hard_block=self.HB)

    def test_ready_transition_leaves_a_closed_group_for_a_new_one(self):
        # #55 (D-122): back to ready out of a closed group opens a new group, as `dag move --to new` would
        self.pool.update(lambda tx: tx.put_group({"id": "g1", "state": "cancelled", "members": ["1"],
                                                  "branch": "int/g1", "job": None}), "test: g1")
        page = self.stuck_one(group="g1", target="int/g1")
        res = self.run_py("tickets.py", "approve", "--by", "user", "1", "--page", page, "--reason", "ok")
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        self.assertTrue(lines[0].startswith("#1 approved"), res.stdout)
        self.assertNotIn("actl dag move", res.stdout)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "ready")
        self.assertNotIn(t["group"], (None, "g1"))
        self.assertEqual(self.snap().groups[t["group"]]["members"], ["1"])
        self.assertEqual(self.snap().groups["g1"]["members"], [])
        self.assertEqual([h["event"] for h in t["history"]][-1:], ["hard_block approved"])
        self.assertNotIn("set ready by main", [h["event"] for h in t["history"]])

    def test_open_group_is_kept_and_no_second_line(self):
        self.pool.update(lambda tx: tx.put_group({"id": "g1", "state": "open", "members": ["1"],
                                                  "branch": "int/g1", "job": None}), "test: g1")
        page = self.stuck_one(group="g1")
        res = self.run_py("tickets.py", "approve", "--by", "user", "1", "--page", page, "--reason", "ok")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(res.stdout.splitlines()), 1, res.stdout)
        self.assertEqual(self.snap().ticket("1")["group"], "g1")

    def test_ready_and_cancel_still_work_after_an_approval(self):
        page = self.stuck_one()
        self.assertEqual(self.run_py("tickets.py", "approve", "--by", "user", "1", "--page", page, "--reason", "ok").returncode, 0)
        res = self.run_py("tickets.py", "cancel", "--by", "user", "1", "--why", "no")
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "cancelled")
        self.assertIn("approval", t)

    def test_approval_is_state_not_ticket_content(self):
        import ticket_creator
        import ticket_issuer
        self.assertNotIn("approval", ticket_creator.EDITABLE)
        self.assertNotIn("approval", ticket_issuer.BRIEF_KEYS)

    def go_worker_ok(self, t):
        """Issuer.go's worker_ok right after the claim (the missing target ends go there)."""
        import ticket_issuer
        from core.config import Config
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/none")
        issuer.claim = lambda: t
        issuer.live = lambda t: None
        with self.assertRaises(ticket_issuer.Stuck):
            issuer.go()
        return issuer.worker_ok

    def test_go_skips_the_worker_only_while_the_approval_is_pending(self):
        ap = {"fingerprint": "ab" * 32}
        h = [{"event": "hard_block approved"}, {"event": "issuer started"}]
        self.assertTrue(self.go_worker_ok({"id": "1", "approval": ap, "history": h}))
        self.assertFalse(self.go_worker_ok({"id": "1", "approval": ap, "history": h + [{"event": "round start"}]}))
        self.assertFalse(self.go_worker_ok({"id": "1", "history": h}))

    def test_approval_pending_counts_user_decisions_as_an_end(self):
        import ticket_issuer
        ap = {"fingerprint": "ab" * 32}
        h = [{"event": "hard_block approved"}]
        self.assertTrue(ticket_issuer.approval_pending({"approval": ap, "history": h + [{"event": "feedback"}]}))
        self.assertFalse(ticket_issuer.approval_pending(
            {"approval": ap, "history": h + [{"event": "user decision: retry"}]}))
        self.assertFalse(ticket_issuer.approval_pending({"approval": "yes", "history": h}))


class RedCheck(LoopCase):
    def feedback_of(self, ident):
        t = self.snap().ticket(str(ident))
        return [h for h in t["history"] if h["event"] == "feedback"], t

    def _round_two(self, action, words):
        self.add(1)
        self.plan(verifier={"1": [action, "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        fed, t = self.feedback_of(1)
        self.assertEqual((t["state"], t["round"], len(fed)), ("landed", 2, 1))
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#1: round 1 feedback")
        old = json.loads(git(self.pool_path, "show", "%s:tickets/1.json" % log.split()[0]))
        self.assertIn(words, old["feedback"][-1])
        roles = [(c["role"], c["round"]) for c in t["cost"]]
        self.assertEqual(roles, [("worker", 1), ("verifier", 1), ("verifier", 2)],
                         "only the verifier's cases went back: the worker's hand-in stands")

    def test_cases_that_pass_before_the_change_go_back_to_the_verifier(self):
        self._round_two("weak", "already pass before the change")

    def test_cases_that_error_instead_of_failing_go_back(self):
        self._round_two("error", "fail with an error instead of their assertion")

    def test_cases_without_the_ticket_mark_go_back(self):
        self._round_two("unnamed", "no acceptance case named T1Acceptance")

    def test_the_unnamed_message_points_at_result_json(self):
        self._round_two("unnamed", "result.json")


class T212Acceptance(LoopCase):
    """#212: the red check's test run is limited by tests.timeout_seconds.run and the issuer's time
    left, without a fixed 1800 s cap."""

    # the harness default of 120 s would make the time left the smaller limit before and after
    loop_extra = {"issuer_timeout_seconds": 3600}

    def test_a1_red_check_sees_the_projects_run_limit_above_1800(self):
        record = os.path.join(self.tmp, "seen-timeouts.txt")
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["run"] = 'echo "$PWD $KEEPDAG_TEST_TIMEOUT" >> %s; %s run' % (record, TESTS)
        cfg["tests"]["timeout_seconds"] = {"run": 2400}
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        git(self.proj, "commit", "-q", "-am", "tests: run limit 2400")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        self.assertEqual(self.state(1), "landed")
        self.assertTrue(os.path.exists(record), "the run command never ran")
        with open(record) as fh:
            lines = [ln.split() for ln in fh.read().splitlines() if ln.strip()]
        red = [ln for ln in lines if ln and ln[0].endswith("/red-t1")]
        self.assertTrue(red, "no test run in <worktrees>/red-t1 was recorded")
        for ln in red:
            self.assertEqual(ln[1:], ["2400"], "the red check's KEEPDAG_TEST_TIMEOUT")


class T202Acceptance(LoopCase):
    """#202: cases that already pass before the change are quoted with what they reported and their source."""

    FIRST = ("round 1: verifier: these cases already pass before the change, so they do not test the ticket: "
             "case_1.T1Acceptance.test_it")

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]

    def _round_one_feedback(self, action):
        self.add(1)
        self.plan(verifier={"1": [action, "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2))
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#1: round 1 feedback")
        self.assertTrue(log.strip(), "no round 1 feedback commit in the pool")
        old = json.loads(git(self.pool_path, "show", "%s:tickets/1.json" % log.split()[0]))
        return old["feedback"][-1]

    def test_a4_a_passing_case_is_quoted_with_message_log_line_and_source(self):
        # the fixture of the fake verifier's 'weak_py' (tests_devloop/fake_agent.py), lines 5-8
        source = ["    def test_it(self):",
                  "        for engine in (\"chrome\", \"firefox\"):",
                  "            with self.subTest(engine=engine):",
                  "                self.assertFalse(False, \"menu hidden\")"]
        lines = [self.FIRST,
                 "- case_1.T1Acceptance.test_it",
                 "  message (result.json): checked: menu hidden",
                 "  log: case_1.T1Acceptance.test_it: checked: menu hidden",
                 "  source cases/test_case_1.py:5-8 (T1Acceptance.test_it on t/1-cases):"]
        lines += ["    " + x for x in source]
        self.assertEqual(self._round_one_feedback("weak_py"), "\n".join(lines))

    def test_a5_a_passing_case_with_nothing_to_quote_says_so(self):
        self.assertEqual(self._round_one_feedback("weak"),
                         self.FIRST + "\n- case_1.T1Acceptance.test_it"
                         "\n  no message, log line or source was found for this case")


class T166Acceptance(LoopCase):
    """#166: acceptance cases count only by their exact result; a worker's change to them is sent back."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]

    # ------------------------------------------------------------ A3: red check, exactly fail
    def _red_check_back(self, action, row):
        self.add(1)
        self.plan(verifier={"1": [action, "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        fed = [h for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual((t["state"], t["round"], len(fed)), ("landed", 2, 1))
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#1: round 1 feedback")
        self.assertTrue(log.strip(), "no round 1 feedback commit in the pool")
        old = json.loads(git(self.pool_path, "show", "%s:tickets/1.json" % log.split()[0]))
        text = old["feedback"][-1]
        self.assertIn("did not fail on the code before the change", text)
        self.assertIn(row, text)
        roles = [(c["role"], c["round"]) for c in t["cost"]]
        self.assertEqual(roles, [("worker", 1), ("verifier", 1), ("verifier", 2)])

    def test_a3_skip_before_the_change_goes_back_to_the_verifier(self):
        self._red_check_back("skip", "case_1.T1Acceptance.test_it (skip)")

    def test_a3_xfail_before_the_change_goes_back_to_the_verifier(self):
        self._red_check_back("xfail", "case_1.T1Acceptance.test_it (xfail)")

    # ------------------------------------------------------------ A2 + A4: case runs, exactly pass
    def _worker_side(self, marker):
        self.config(max_rounds=1)
        self.add(1)
        self.env["FAKE_WORKER_FILES"] = json.dumps({marker: "x"})
        self.plan(worker={"1": ["write_files"]})
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "stuck")
        events = [h["event"] for h in t["history"]]
        self.assertNotIn("merged", events)
        self.assertNotIn("landed", events)
        self.assertFalse(self.main_has("impl_1.txt"))
        return t["feedback"][-1]

    def test_a4_skip_row_after_the_change_does_not_pass(self):
        text = self._worker_side("cases/case_1.skip")
        for words in ("verifier cases: ", "did not pass", "case_1.T1Acceptance.test_it (skip)"):
            self.assertIn(words, text)

    def test_a2_a4_xfail_row_is_measured_and_does_not_pass(self):
        text = self._worker_side("cases/case_1.xfail")
        for words in ("verifier cases: ", "did not pass", "case_1.T1Acceptance.test_it (xfail)"):
            self.assertIn(words, text)

    def test_a4_no_mark_row_after_the_change_does_not_pass(self):
        text = self._worker_side("cases/case_1.unnamed")
        self.assertIn("verifier cases: no acceptance case named T1Acceptance ran", text)

    # ------------------------------------------------------------ A5: verifier prompt
    def test_a5_verifier_step_one_keeps_helpers_inside_the_mark_class(self):
        from core import agents
        text = agents.render("verifier.md", {"case_mark": "T7Acceptance"})
        step = text.split("\n1. ", 1)[1].split("\n2. ", 1)[0]
        self.assertIn("Helpers that only this ticket's cases use go inside the T7Acceptance class", step)


    # ------------------------------------------------------------ A6: case_definitions
    SOURCE_A = ("import unittest\n\n\nclass T7Acceptance(unittest.TestCase):\n"
                "    def test_a(self):\n        self.assertTrue(True)\n")

    def _defs_repo(self):
        import ticket_issuer
        self.assertTrue(hasattr(ticket_issuer, "case_definitions"), "ticket_issuer.case_definitions is missing")
        from core.gitx import Git
        repo = os.path.join(self.tmp, "defs")
        os.makedirs(os.path.join(repo, "tests"))
        git(repo, "init", "-q")

        def commit(files):
            for rel, text in files.items():
                with open(os.path.join(repo, rel), "w") as fh:
                    fh.write(text)
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", "c")
            return git(repo, "rev-parse", "HEAD")

        def defs(sha, mark="T7Acceptance"):
            return ticket_issuer.case_definitions(Git(repo), sha, mark)
        return commit, defs

    def _base(self):
        import ast
        commit, defs = self._defs_repo()
        a = commit({"tests/test_x.py": self.SOURCE_A, "notes.txt": "T7Acceptance\n"})
        want = {("tests/test_x.py", "T7Acceptance"): [ast.dump(ast.parse(self.SOURCE_A).body[1])]}
        return commit, defs, a, want

    def test_a6_definitions_at_a_commit(self):
        commit, defs, a, want = self._base()
        self.assertEqual(defs(a), want)
        self.assertEqual(defs(a, "T9Acceptance"), {})

    def test_a6_comments_and_blank_lines_leave_it_equal(self):
        commit, defs, a, want = self._base()
        b = commit({"tests/test_x.py": self.SOURCE_A.replace(
            "\nclass T7", "\n# a comment\n\n\nclass T7")})
        self.assertEqual(defs(b), defs(a))

    def test_a6_a_changed_body_differs(self):
        commit, defs, a, want = self._base()
        b = commit({"tests/test_x.py": self.SOURCE_A.replace("assertTrue(True)", "assertTrue(1)")})
        self.assertNotEqual(defs(b), defs(a))

    def test_a6_an_added_decorator_differs(self):
        commit, defs, a, want = self._base()
        b = commit({"tests/test_x.py": self.SOURCE_A.replace(
            "    def test_a", "    @unittest.expectedFailure\n    def test_a")})
        self.assertNotEqual(defs(b), defs(a))

    def test_a6_a_second_same_named_class_gives_two_entries(self):
        commit, defs, a, want = self._base()
        b = commit({"tests/test_x.py": self.SOURCE_A + "\n\nclass T7Acceptance(unittest.TestCase):\n"
                    "    def test_a(self):\n        pass\n"})
        self.assertEqual(len(defs(b)[("tests/test_x.py", "T7Acceptance")]), 2)

    def test_a6_a_module_level_helper_with_the_mark_is_a_key(self):
        commit, defs, a, want = self._base()
        b = commit({"tests/test_x.py": self.SOURCE_A + "\n\ndef helper_T7Acceptance():\n    return 1\n"})
        self.assertIn(("tests/test_x.py", "helper_T7Acceptance"), defs(b))

    def test_a6_a_file_that_does_not_parse_gives_a_syntax_error_entry(self):
        commit, defs, a, want = self._base()
        b = commit({"tests/test_y.py": "class T7Acceptance(\n"})
        got = defs(b)
        self.assertIn(("tests/test_y.py", None), got)
        self.assertEqual(len(got[("tests/test_y.py", None)]), 1)
        self.assertTrue(got[("tests/test_y.py", None)][0].startswith("SyntaxError"), got[("tests/test_y.py", None)])

    # ------------------------------------------------------------ A7: round-2 comparison
    def _round_two_change(self, action):
        self.config(max_rounds=2)
        self.add(1)
        self.plan(verifier={"1": ["py_cases"]}, worker={"1": ["wrong", action]})
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "stuck")
        self.assertEqual(t["stuck"]["reason"], "rounds")
        fed = [h for h in t["history"] if h["event"] == "feedback" and h.get("round") == 2]
        self.assertTrue(fed, "no round 2 feedback event")
        self.assertNotIn("free", fed[-1])
        text = t["feedback"][-1]
        self.assertTrue(text.startswith("round 2: "), text)
        for words in ("changes the verifier's acceptance cases", "cases/test_case_1.py", "T1Acceptance"):
            self.assertIn(words, text)
        self.assertEqual(git(self.proj, "ls-tree", "--name-only", "main", "cases/test_case_1.py"), "")

    def test_a7_a_round_two_edit_of_the_case_body_is_sent_back(self):
        self._round_two_change("edit_cases")

    def test_a7_a_round_two_second_same_named_class_is_sent_back(self):
        self._round_two_change("dup_cases")

    def test_d110_a_round_two_case_change_the_worker_declared_lands(self):
        self.config(max_rounds=2)
        self.add(1)
        self.plan(verifier={"1": ["py_cases"]}, worker={"1": ["wrong", "edit_cases_declared"]})
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t.get("feedback"))
        self.assertEqual([c["case"] for c in t["cases"]["changed"]], ["T1Acceptance"])
        self.assertEqual(t["cases"]["changed"][0]["round"], 2)
        self.assertIn("worker changed 1 acceptance case(s)", [h["event"] for h in t["history"]])
        self.assertIn("self.assertTrue(1)", git(self.proj, "show", "main:cases/test_case_1.py"))


class VerifierTestUpdates(LoopCase):
    """#96: a verifier may update an old test redefined by the ticket, and both sides of the
    ticket gate prove that update instead of treating it as an undeclared worker test change."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "label.txt"), "w") as fh:
            fh.write("OLD\n")
        with open(os.path.join(self.proj, "tests", "test_old.py"), "w") as fh:
            fh.write('# expects ["label.txt", "OLD"]\n')
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "old behaviour and test")
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids

    def runs(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def test_test_updates_run_red_then_green_and_merge_as_declared(self):
        self.add(1)
        self.env["FAKE_WORKER_FILES"] = json.dumps({"label.txt": "NEW\n"})
        self.plan(verifier={"1": ["test_updates"]}, worker={"1": ["write_files"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        log = os.path.join(self.tmp, "wt", "runs", "1", "issuer.log")
        with open(log) as fh:
            detail = fh.read()
        self.assertEqual((t["state"], t["round"]), ("landed", 1), detail)
        self.assertEqual(t["cases"]["test_updates"], [
            {"path": "tests/test_old.py::OldTest", "acceptance": "a", "old": "OLD"}])
        self.assertGreaterEqual(self.runs().count(["case_1", "test_old"]), 2, self.runs())
        self.assertFalse([h for h in t["history"] if h["event"] == "worker changed existing tests"],
                         t["history"])
        self.assertIn('NEW', git(self.proj, "show", "main:tests/test_old.py"))

    def test_a_test_update_that_passes_on_old_code_goes_back_to_the_verifier(self):
        self.config(max_rounds=1)
        self.add(1)
        self.plan(verifier={"1": ["test_updates_pass"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t)
        self.assertIn("updated tests already pass before the change", t["feedback"][-1])
        self.assertIn("test_old", t["feedback"][-1])

    def test_updates_the_project_cannot_map_run_by_the_hand_in_or_stop_as_env(self):
        """#107: no round of the verifier repairs a missing tests.select."""
        import ticket_issuer
        path = "web/a.test.ts"

        def ask(run, select, tests):
            iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
            iss.repo, iss.target, iss.cases_branch = mock.Mock(), "main", "t/1-cases"
            iss.repo.out.return_value = path + "\n"
            iss.cfg = mock.Mock(raw={"tests": tests})
            iss.ticket = lambda: {"acceptance": ["a"]}
            iss.select = lambda paths: (list(select[0]),) + select[1:]
            return iss.verifier_test_updates(mock.Mock(result={
                "run": run, "test_updates": [{"path": path, "acceptance": "a", "old": "OLD"}]}))[1:]
        unmapped = ([], [path], None)
        for run in ([path], [path + "::old name"], [path + ".old name"]):
            self.assertEqual(ask(["case_1"] + run, unmapped, {}), (run, None))
            self.assertEqual(ask(["case_1"] + run, ([], [], "select rc 2"), {"select": "x"}), (run, None))
        for select, tests, words in ((unmapped, {}, "tests.select is not set"),
                                     (([], [], "select rc 2"), {"select": "x"}, "tests.select failed: select rc 2")):
            with self.assertRaises(ticket_issuer.Stuck) as stop:
                ask(["case_1"], select, tests)
            self.assertEqual(stop.exception.reason, "env")
            self.assertIn(words, stop.exception.text)
            self.assertIn(path, stop.exception.text)
        for tests in ({"select": "x"}, {"adapter": "unittest"}):   # the project maps tests: this path is none
            ids, problem = ask(["case_1"], unmapped, tests)
            self.assertIn("did not map to test ids: " + path, problem)

    def test_verifier_prompt_requires_the_search_declarations_and_e2e_timing(self):
        with open(os.path.join(LOOP, "prompts", "verifier.md")) as fh:
            text = " ".join(fh.read().split())
        for words in ("old values, selectors, strings and files", '"test_updates"', '"tests_kept"',
                      "leave those tests to the worker", "final state", "shared helper", "deadline"):
            self.assertIn(words, text)


class VerifierOwnershipAndMerge(LoopCase):
    """#101: verifier prompt boundary, ownership gate before red_check/merge, and free rounds."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "tests", "test_old.py"), "w") as fh:
            fh.write("OLD = 1\n")
        with open(os.path.join(self.proj, "tests", "test_shared.py"), "w") as fh:
            fh.write("import unittest\n\n\nclass T99Acceptance(unittest.TestCase):\n"
                     "    def test_other(self):\n        self.assertTrue(True)\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "seed tests")

    def _verifier_prompt(self, r=1):
        with open(os.path.join(self.tmp, "wt", "runs", "1", "r%d-verifier" % r, "prompt.md")) as fh:
            return " ".join(fh.read().split())

    def _round_two_feedback(self, role="verifier"):
        with open(os.path.join(self.tmp, "wt", "runs", "1", "r2-%s" % role, "prompt.md")) as fh:
            text = fh.read()
        start = text.index("## Feedback from earlier rounds") + len("## Feedback from earlier rounds")
        end = text.index("## What earlier agents learned", start)
        return [line for line in text[start:end].splitlines() if line.strip()]

    def test_verifier_prompt_lists_updates_tests_and_none_without_them(self):
        self.add(1, updates_tests=[{"path": "tests/test_old.py", "acceptance": "a", "old": "OLD"},
                                    {"path": "tests/golden/", "acceptance": "a", "old": "OLD"}])
        self.plan(verifier={"1": ["ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        prompt = self._verifier_prompt()
        self.assertIn("tests/test_old.py, tests/golden/", prompt)
        self.assertIn("T<n>Acceptance", prompt)

        self.add(2)
        self.plan(verifier={"2": ["ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        with open(os.path.join(self.tmp, "wt", "runs", "2", "r1-verifier", "prompt.md")) as fh:
            prompt2 = " ".join(fh.read().split())
        self.assertIn("**`updates_tests` paths (worker-owned; do not edit, create, or delete):** none", prompt2)

    def test_changing_updates_tests_is_refused_free_without_rerunning_worker(self):
        self.config(max_rounds=1)
        self.add(1, updates_tests=[{"path": "tests/test_old.py", "acceptance": "a", "old": "OLD"}])
        self.plan(verifier={"1": ["touch_owned", "revert_owned"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t)
        fed = [(h.get("round"), h.get("free")) for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual(fed, [(1, "red_check")])
        self.assertTrue(any(h["event"] == "verifier changes refused" and h["paths"] == ["tests/test_old.py"]
                            for h in t["history"]), t["history"])
        lines = self._round_two_feedback("verifier")
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("tests/test_old.py", lines[0])
        self.assertIn("updates_tests", lines[0])
        roles = [(c["role"], c["round"]) for c in t["cost"]]
        self.assertEqual(roles, [("worker", 1), ("verifier", 1), ("verifier", 2)])

    def test_changing_other_ticket_case_refused_but_adding_own_to_shared_allowed(self):
        self.config(max_rounds=1)
        self.add(1)
        self.plan(verifier={"1": ["touch_other_case", "add_own_to_shared"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t)
        fed = [(h.get("round"), h.get("free")) for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual(fed, [(1, "red_check")])
        self.assertTrue(any(h["event"] == "verifier changes refused"
                            and h["paths"] == ["tests/test_shared.py::T99Acceptance"]
                            for h in t["history"]), t["history"])
        lines = self._round_two_feedback("verifier")
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("tests/test_shared.py::T99Acceptance", lines[0])
        self.assertIn("T1Acceptance", git(self.proj, "show", "main:tests/test_shared.py"))

    def test_cases_merge_conflict_is_a_free_merge_round(self):
        self.config(max_rounds=1)
        self.add(1)
        self.plan(worker={"1": ["conflict_cases", "resolve_cases"]}, verifier={"1": ["ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t)
        fed = [(h.get("round"), h.get("free")) for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual(fed, [(1, "merge")])
        lines = self._round_two_feedback("worker")
        self.assertIn("merging the verifier's branch t/1-cases into t/1 failed", "\n".join(lines))


class RebaseConflictUnits(LoopCase):
    """Issuer.rebase_round (D-098, #138) when a replay fails: a conflict restarts the branch at
    its start point and keeps its old head; any other failure is an environment stop."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        from core.config import Config
        self.sides = 0
        self.target = self.side("int/g1", "main", "README.md", "group\n", "group work")
        self.cfg = Config(self.proj)

    side = RebaseRoundUnits.side
    issuer = RebaseRoundUnits.issuer
    events = RebaseRoundUnits.events

    def clean(self, path):
        self.assertEqual(git(path, "status", "--porcelain"), "")
        gitdir = git(path, "rev-parse", "--absolute-git-dir")
        self.assertFalse(os.path.exists(os.path.join(gitdir, "rebase-merge")))

    def test_a_ticket_branch_conflict_restarts_it_at_the_target_and_keeps_its_head(self):
        head = self.side("t/1", "main", "README.md", "mine\n", "work 1")
        issuer = self.issuer()
        main = git(self.proj, "rev-parse", "main")
        t, conflicts = issuer.rebase_round(self.snap().ticket("1"), 3)
        ref = "refs/devloop/before-rebase/t1-r3"
        self.assertEqual(git(self.proj, "rev-parse", ref), head)
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), self.target)
        self.assertEqual((git(self.proj, "rev-parse", "int/g1"), git(self.proj, "rev-parse", "main")),
                         (self.target, main))
        self.clean(issuer.wt)
        self.assertEqual(t["branch_base"], {"t/1": self.target})
        ev = self.events("rebase conflict")
        self.assertEqual([(e["branch"], e["onto"], e["kept"]) for e in ev], [("t/1", "int/g1", ref)])
        self.assertEqual(self.events("rebased"), [])
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0],
                         "merging the latest int/g1 into t/1 failed (CONFLICT (content): Merge conflict "
                         "in README.md) at the start of round 3: t/1 now starts at int/g1 (%s) and its "
                         "earlier commits are kept at %s; replay them with `git cherry-pick %s` (oldest "
                         "first) and resolve the conflicts" % (self.target[:12], ref, head[:12]))
        self.assertTrue(conflicts[0].startswith("merging the latest "))
        self.assertIn(" failed (", conflicts[0])

    def test_a_taken_ref_name_gets_the_first_free_suffix(self):
        head = self.side("t/1", "main", "README.md", "mine\n", "work 1")
        name = "refs/devloop/before-rebase/t1-r1"
        git(self.proj, "update-ref", name, "main")
        git(self.proj, "update-ref", name + "-2", "main")
        _, conflicts = self.issuer().rebase_round(self.snap().ticket("1"), 1)
        self.assertEqual(git(self.proj, "rev-parse", name + "-3"), head)
        self.assertEqual(self.events("rebase conflict")[0]["kept"], name + "-3")
        self.assertIn(name + "-3", conflicts[0])

    def test_a_cases_conflict_throws_the_cases_out_and_replays_the_ticket_on_the_target(self):
        cases = self.side("t/1-cases", "main", "README.md", "case\n", "cases 1")
        self.side("t/1", "t/1-cases", "mine.txt", "m\n", "work 1")
        issuer = self.issuer(cases={"branch": "t/1-cases", "run": ["c"]})
        t, conflicts = issuer.rebase_round(self.snap().ticket("1"), 1)
        ref = "refs/devloop/before-rebase/t1-cases-r1"
        self.assertEqual(git(self.proj, "rev-parse", ref), cases)
        self.assertEqual(git(self.proj, "rev-parse", "t/1-cases"), self.target)
        self.assertEqual(git(self.proj, "log", "--format=%s", self.target + "..t/1").splitlines(),
                         ["work 1"])
        self.assertIsNone(t["cases"])
        self.assertEqual(t["branch_base"], {"t/1": self.target, "t/1-cases": self.target})
        self.assertEqual([e["branch"] for e in self.events("rebase conflict")], ["t/1-cases"])
        self.assertEqual([e["branch"] for e in self.events("rebased")], ["t/1"])
        self.assertEqual(conflicts, [
            "merging the latest int/g1 into t/1-cases failed (CONFLICT (content): Merge conflict in "
            "README.md) at the start of round 1: the verifier's cases are kept at %s and the verifier "
            "writes them again from int/g1" % ref])
        self.assertFalse(os.path.exists(os.path.join(self.cfg.worktree_root, "rebase-t1-cases")))

    def test_a_ticket_conflict_after_replayed_cases_starts_at_the_cases_head(self):
        self.side("t/1-cases", "main", "cases/c.txt", "case\n", "cases 1")
        head = self.side("t/1", "t/1-cases", "README.md", "mine\n", "work 1")
        issuer = self.issuer(cases={"branch": "t/1-cases", "run": ["c"]})
        t, conflicts = issuer.rebase_round(self.snap().ticket("1"), 1)
        start = git(self.proj, "rev-parse", "t/1-cases")
        self.assertEqual(git(self.proj, "rev-parse", start + "^"), self.target)
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), start)
        self.assertEqual(t["cases"], {"branch": "t/1-cases", "run": ["c"]})
        self.assertEqual(t["branch_base"], {"t/1": self.target, "t/1-cases": self.target})
        self.assertIn("t/1 now starts at t/1-cases (%s)" % start[:12], conflicts[0])
        self.assertIn("`git cherry-pick %s`" % head[:12], conflicts[0])
        self.clean(issuer.wt)

    def test_both_branches_conflicting_give_two_texts(self):
        self.side("t/1-cases", "main", "README.md", "case\n", "cases 1")
        self.side("t/1", "main", "README.md", "mine\n", "work 1")
        issuer = self.issuer(cases={"branch": "t/1-cases", "run": ["c"]})
        _, conflicts = issuer.rebase_round(self.snap().ticket("1"), 1)
        self.assertEqual(len(conflicts), 2)
        self.assertIn("into t/1-cases failed (", conflicts[0])
        self.assertIn("into t/1 failed (", conflicts[1])
        self.assertEqual([e["branch"] for e in self.events("rebase conflict")], ["t/1-cases", "t/1"])
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), self.target)
        self.assertEqual(git(self.proj, "rev-parse", "t/1-cases"), self.target)

    def test_an_untracked_file_in_the_way_is_a_conflict(self):
        self.target = self.side("int/g1", None, "g.txt", "group\n", "group adds g.txt")
        self.side("t/1", "main", "mine.txt", "m\n", "work 1")
        issuer = self.issuer()
        os.makedirs(self.cfg.worktree_root, exist_ok=True)
        git(self.proj, "worktree", "add", "-q", issuer.wt, "t/1")
        with open(os.path.join(issuer.wt, "g.txt"), "w") as fh:
            fh.write("untracked\n")
        _, conflicts = issuer.rebase_round(self.snap().ticket("1"), 1)
        self.assertEqual(len(conflicts), 1, conflicts)
        self.assertIn("CONFLICT (add/add): Merge conflict in g.txt", conflicts[0])
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), self.target)
        self.assertEqual(git(self.proj, "show", "refs/devloop/before-rebase/t1-r1:g.txt"), "untracked")

    def test_a_failure_that_is_no_conflict_puts_the_branches_back_and_is_an_env_stop(self):
        import ticket_issuer
        main = git(self.proj, "rev-parse", "main")
        git(self.proj, "branch", "t/1-cases", "main")      # no own commits: moved by a reset
        head = self.side("t/1", "main", "mine.txt", "m\n", "work 1")
        issuer = self.issuer(cases={"branch": "t/1-cases", "run": ["c"]})
        signer = os.path.join(self.tmp, "signer.sh")
        with open(signer, "w") as fh:
            fh.write("#!/bin/sh\necho 'signer broke' >&2\nexit 128\n")
        os.chmod(signer, 0o755)
        git(self.proj, "config", "gpg.program", signer)
        git(self.proj, "config", "commit.gpgsign", "true")
        with self.assertRaises(ticket_issuer.Stuck) as cm:
            issuer.rebase_round(self.snap().ticket("1"), 1)
        self.assertEqual(cm.exception.reason, "env", cm.exception.text)
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), head)
        self.assertEqual(git(self.proj, "rev-parse", "t/1-cases"), main)
        self.clean(issuer.wt)
        self.assertEqual(self.events("rebase conflict"), [])
        self.assertEqual(git(self.proj, "for-each-ref", "refs/devloop/before-rebase/"), "")
        self.assertNotIn("branch_base", self.snap().ticket("1"))


class RebaseRoundSaveUnits(LoopCase):
    """#90: rebase_round saves everything uncommitted with wip_commit, and nothing when clean."""

    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        from core.config import Config
        self.sides = 0
        self.target = self.side("int/g1", "main", "README.md", "group\n", "group work")
        self.cfg = Config(self.proj)

    side = RebaseRoundUnits.side
    issuer = RebaseRoundUnits.issuer
    events = RebaseRoundUnits.events
    SUBJECT = "devloop: uncommitted changes in t/1 at the start of round 3"

    def tree(self):
        self.side("t/1", "int/g1", ".gitignore", "*.log\n", "work 1")
        head = self.side("t/1", None, "mine.txt", "m\n", "work 2")
        issuer = self.issuer()
        os.makedirs(self.cfg.worktree_root, exist_ok=True)
        git(self.proj, "worktree", "add", "-q", issuer.wt, "t/1")
        return issuer, head

    def write(self, root, name, text):
        with open(os.path.join(root, name), "w") as fh:
            fh.write(text)

    def subjects(self):
        return git(self.proj, "log", "--format=%an|%s", self.target + "..t/1").splitlines()

    def test_a_new_untracked_file_alone_is_saved(self):
        issuer, head = self.tree()
        self.write(issuer.wt, "only-new.txt", "n\n")
        issuer.rebase_round(self.snap().ticket("1"), 3)
        self.assertEqual(self.subjects()[0], "devloop|" + self.SUBJECT)
        self.assertEqual(git(self.proj, "show", "--name-only", "--format=", "t/1"), "only-new.txt")
        self.assertEqual(git(self.proj, "rev-parse", "t/1~1"), head)

    def test_an_edit_and_a_new_file_are_one_commit_and_the_tree_is_clean(self):
        issuer, _ = self.tree()
        self.write(issuer.wt, "mine.txt", "local\n")
        self.write(issuer.wt, "new.txt", "new\n")
        issuer.rebase_round(self.snap().ticket("1"), 3)
        self.assertEqual([s for s in self.subjects() if s.endswith(self.SUBJECT)], ["devloop|" + self.SUBJECT])
        self.assertEqual(sorted(git(self.proj, "show", "--name-only", "--format=", "t/1").split()),
                         ["mine.txt", "new.txt"])
        self.assertEqual(git(issuer.wt, "status", "--porcelain"), "")

    def test_the_verifier_clone_saves_a_new_case_file(self):
        from core import worktrees
        from core.gitx import Git
        self.side("t/1-cases", "int/g1", "c.txt", "case\n", "cases 1")
        self.side("t/1", "t/1-cases", "mine.txt", "m\n", "work 1")
        issuer = self.issuer(cases={"branch": "t/1-cases", "run": ["c"]})
        os.makedirs(self.cfg.worktree_root, exist_ok=True)
        worktrees.cases_clone(self.cfg, Git(self.proj), issuer.cwt, "t/1-cases")
        self.write(issuer.cwt, "c.txt", "changed\n")
        self.write(issuer.cwt, "c2.txt", "new\n")
        issuer.rebase_round(self.snap().ticket("1"), 3)
        log = git(self.proj, "log", "--format=%an|%s", self.target + "..t/1-cases").splitlines()
        self.assertEqual(log[0], "devloop|devloop: uncommitted changes in t/1-cases at the start of round 3")
        self.assertEqual(sorted(git(self.proj, "show", "--name-only", "--format=", "t/1-cases").split()),
                         ["c.txt", "c2.txt"])
        self.assertEqual(Git(issuer.cwt).out("status", "--porcelain"), "")

    def test_a_clean_tree_gets_no_commit(self):
        issuer, head = self.tree()
        issuer.rebase_round(self.snap().ticket("1"), 3)
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), head)
        self.assertNotIn("devloop|" + self.SUBJECT, self.subjects())

    def test_only_an_ignored_file_gets_no_commit(self):
        issuer, head = self.tree()
        self.write(issuer.wt, "noise.log", "noise\n")
        issuer.rebase_round(self.snap().ticket("1"), 3)
        self.assertEqual(git(self.proj, "rev-parse", "t/1"), head)
        self.assertTrue(os.path.exists(os.path.join(issuer.wt, "noise.log")))

    def test_an_ignored_file_next_to_real_changes_stays_out(self):
        issuer, _ = self.tree()
        self.write(issuer.wt, "mine.txt", "local\n")
        self.write(issuer.wt, "new.txt", "new\n")
        self.write(issuer.wt, "noise.log", "noise\n")
        issuer.rebase_round(self.snap().ticket("1"), 3)
        self.assertEqual(sorted(git(self.proj, "show", "--name-only", "--format=", "t/1").split()),
                         ["mine.txt", "new.txt"])
        self.assertIn("!! noise.log", git(issuer.wt, "status", "--porcelain", "--ignored").splitlines())

    def test_rebase_round_has_no_commit_all_left(self):
        with open(os.path.join(HOME, "devloop", "ticket_issuer.py")) as fh:
            src = fh.read()
        self.assertNotRegex(src, r'"commit",[^)]*"-a"')


class Recovery(LoopCase):
    def test_a_running_ticket_whose_issuer_died_is_dispatched_again(self):
        self.add(1)

        def change(tx):
            t = tx.ticket("1")
            t.update(state="running", target="int/g1", group="g1",
                     run={"pid": 999999, "host": osx.host(), "boot": osx.boot_id(), "started": osx.now()})
            tx.put_ticket(t)
            tx.put_group({"id": "g1", "branch": "int/g1", "base": git(self.proj, "rev-parse", "main"),
                          "state": "open", "alone": False, "members": ["1"], "fix_round": 0, "job": None})
        self.pool.update(change, "test: orphan")
        git(self.proj, "branch", "int/g1", "main")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "landed")


class SameRedCheckUnits(LoopCase):
    """#204: the red check's rejection record, the streak of the same rejection, and the opener's
    revision it starts."""

    ID = "case_1.T1Acceptance.test_it"
    HEAD = ("the red check rejected the same case(s) for the same reason in the last %d round(s) "
            "(devloop.max_same_red_checks)")

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def run_one(self, **plan):
        self.add(1)
        self.plan(**plan)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        return t, [h for h in t["history"] if h["event"] == "feedback"]

    def revise_dirs(self):
        runs = os.path.join(self.tmp, "wt", "runs", "1")
        return sorted(d for d in os.listdir(runs) if d.startswith("revise-")) if os.path.isdir(runs) else []

    @staticmethod
    def fed(rnd, red=None, **more):
        ev = {"event": "feedback", "round": rnd}
        if red is not None:
            ev["red_check"] = red
        ev.update(more)
        return ev

    def test_the_streak_counts_the_same_kind_with_an_id_in_common(self):
        import ticket_issuer
        red = {"kind": "passes", "ids": ["a", "b"]}
        start = {"event": "round start", "round": 1}

        def streak(*events, top=4):
            return ticket_issuer.same_red_streak({"round": top, "history": [start] + list(events)}, top, red)

        self.assertEqual(streak(self.fed(1, {"kind": "passes", "ids": ["a"]}),
                                self.fed(2, {"kind": "passes", "ids": ["b", "c"]}),
                                self.fed(3, {"kind": "passes", "ids": ["a"]})), 3)
        self.assertEqual(streak(self.fed(2, {"kind": "passes", "ids": ["a"]}),
                                self.fed(3, {"kind": "passes", "ids": ["c"]})), 0, "no id in common")
        self.assertEqual(streak(self.fed(2, {"kind": "passes", "ids": ["a"]}),
                                self.fed(3, {"kind": "errors", "ids": ["a"]})), 0, "another kind")
        self.assertEqual(streak(self.fed(2, {"kind": "passes", "ids": ["a"]}),
                                self.fed(3, {"kind": "passes", "ids": ["a"], "opener": "unchanged"})), 0,
                         "a round that went to the opener")
        self.assertEqual(streak(self.fed(2, {"kind": "passes", "ids": ["a"]}), self.fed(3)), 0,
                         "a round with no red_check")
        self.assertEqual(streak(self.fed(2), self.fed(3, {"kind": "passes", "ids": ["a"]})), 1)
        self.assertEqual(streak(self.fed(3, {"kind": "errors", "ids": ["a"]}),
                                self.fed(3, {"kind": "passes", "ids": ["a"]})), 1, "the newest event counts")
        old = [self.fed(2, {"kind": "passes", "ids": ["a"]}), self.fed(3, {"kind": "passes", "ids": ["a"]})]
        self.assertEqual(streak(*old, start, top=4), 0, "events before a later round start 1 are ignored")

    def test_three_in_a_row_needed_runs_no_opener_on_two(self):
        self.config(max_same_red_checks=3)
        t, fed = self.run_one(verifier={"1": ["weak", "weak", "ok"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 3))
        self.assertEqual([(h["free"], h["red_check"]) for h in fed],
                         [("red_check", {"kind": "passes", "ids": [self.ID]})] * 2)
        self.assertEqual(self.revise_dirs(), [])

    def test_a_failed_revision_gives_the_failed_text(self):
        self.config(max_same_red_checks=1)
        t, fed = self.run_one(verifier={"1": ["weak", "ok"]}, creator={"1": ["bad"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 2))
        self.assertEqual((fed[0]["free"], fed[0]["red_check"]),
                         ("red_check", {"kind": "passes", "ids": [self.ID], "opener": "failed"}))
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#1: round 1 feedback")
        old = json.loads(git(self.pool_path, "show", "%s:tickets/1.json" % log.split()[0]))
        text = old["feedback"][-1]
        self.assertTrue(text.startswith("round 1: verifier: these cases already pass before the change"), text)
        self.assertIn("\n" + self.HEAD % 1 + "; asking the opener to revise the test plan failed: ", text)
        self.assertTrue(text.endswith("; the ticket stands as written"), text)

    def recorded(self, action):
        t, fed = self.run_one(verifier={"1": [action, "ok"]})
        self.assertEqual((t["state"], t["round"], len(fed)), ("landed", 2, 1))
        return fed[0].get("red_check")

    def test_an_erroring_case_records_errors(self):
        self.assertEqual(self.recorded("error"), {"kind": "errors", "ids": [self.ID]})

    def test_cases_without_the_mark_record_unnamed_with_the_run_list(self):
        self.assertEqual(self.recorded("unnamed"), {"kind": "unnamed", "ids": ["case_1"]})

    def test_a_skipped_case_records_not_failed(self):
        self.assertEqual(self.recorded("skip"), {"kind": "not_failed", "ids": [self.ID]})

    def test_an_unmeasured_red_check_records_none(self):
        with open(os.path.join(self.proj, ".red-unmeasured"), "w") as fh:
            fh.write("u")
        t, fed = self.run_one()
        self.assertEqual(t["state"], "landed")
        self.assertEqual(fed[0].get("free"), "unmeasured")
        self.assertNotIn("red_check", fed[0])

    def test_a_question_of_the_opener_stops_the_ticket_with_one_page(self):
        t, fed = self.run_one(verifier={"1": ["weak"]}, creator={"1": ["question"]})
        self.assertEqual((t["state"], t["stuck"]["reason"], t["round"]), ("stuck", "decision", 2))
        self.assertEqual(t["stuck"]["text"], self.HEAD % 2 + " and the opener asked the main session: B2B or B2C?")
        self.assertEqual([(h["round"], h.get("free")) for h in fed], [(1, "red_check")])

    def test_a_worker_revise_prompt_keeps_its_text(self):
        t, _ = self.run_one(worker={"1": ["revise_handin", "ok"]}, creator={"1": ["unchanged"]})
        runs = os.path.join(self.tmp, "wt", "runs", "1")
        with open(os.path.join(runs, self.revise_dirs()[0], "prompt.md")) as fh:
            prompt = fh.read()
        self.assertIn("The worker working on it says the ticket is wrong", prompt)
        self.assertNotIn("devloop's red check ran", prompt)


class T130Acceptance(LoopCase):
    """#15: one issuer per ticket - the issuer holds a per-ticket lock and the controller honours it (#130)."""

    def setUp(self):
        super().setUp()
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(k, None)
        self.lock_path = os.path.join(self.tmp, "wt", "locks", "issuer-1.lock")

    def hold_lock(self):
        import fcntl
        os.makedirs(os.path.dirname(self.lock_path), exist_ok=True)
        fh = open(self.lock_path, "a")
        self.addCleanup(fh.close)
        fcntl.flock(fh, fcntl.LOCK_EX)
        return fh

    def probe(self):
        """True when LOCK_EX|LOCK_NB on the lock path succeeds from this process (lock free)."""
        import fcntl
        os.makedirs(os.path.dirname(self.lock_path), exist_ok=True)
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            fcntl.flock(fd, fcntl.LOCK_UN)
            return True
        finally:
            os.close(fd)

    def running_layout(self):
        self.add(1, state="running", target="int/g1", group="g1", needs_verifier=False)

        def change(tx):
            tx.put_group({"id": "g1", "state": "open", "members": ["1"], "branch": "int/g1", "job": None})
        self.pool.update(change, "test: group g1")
        git(self.proj, "branch", "int/g1", "main")

    def ctl(self):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = False
        c.issued = []
        c.start_issuer = lambda ident, gid: c.issued.append((ident, gid))
        return c

    def history_events(self, ident):
        return [h.get("event") for h in self.snap().ticket(str(ident)).get("history") or []]

    # acceptance 1
    def test_issuer_holds_the_lock_while_its_worker_runs(self):
        self.running_layout()
        held = os.path.join(self.tmp, "held")
        hold = os.path.join(self.tmp, "hold.sh")
        with open(hold, "w") as fh:
            fh.write("#!/bin/sh\nif [ ! -e %s ]; then touch %s; sleep 10; fi\nexec python3 %s\n"
                     % (held, held, os.path.join(HERE, "fake_agent.py")))
        os.chmod(hold, 0o755)
        agents = {r: AGENT for r in ROLES}
        for r in ("worker", "worker_simple", "verifier", "reviewer"):
            agents[r] = ["sh", hold]
        self.config(agents=agents)
        out = open(os.path.join(self.tmp, "issuer.out"), "w")
        self.addCleanup(out.close)
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", "1",
                                 "--target", "int/g1"], cwd=self.proj, env=self.env,
                                stdout=out, stderr=subprocess.STDOUT, text=True)

        def reap():
            if proc.poll() is None:
                proc.terminate()
            proc.wait(60)
        self.addCleanup(reap)
        log = os.path.join(self.tmp, "wt", "runs", "1", "r1-worker", "agent-1.log")
        deadline = time.time() + 30
        while not os.path.exists(log) and proc.poll() is None and time.time() < deadline:
            time.sleep(0.1)
        if not os.path.exists(log):
            self.fail("the worker never started (rc %s); output: %s" % (proc.poll(), open(out.name).read()))
        self.assertTrue(proc.poll() is None, "the issuer ended before the probe")
        self.assertFalse(self.probe(), "the issuer's lock %s is not held while its worker runs" % self.lock_path)
        proc.communicate(timeout=90)
        self.assertEqual(proc.returncode, 0, open(out.name).read())
        self.assertTrue(self.probe(), "the lock is still held after the issuer exited")

    # acceptance 2
    def test_second_issuer_refuses_and_changes_nothing(self):
        self.running_layout()
        self.hold_lock()
        live = os.path.join(self.tmp, "wt", "runs", "live", "issuer-1.json")
        os.makedirs(os.path.dirname(live), exist_ok=True)
        with open(live, "w") as fh:
            json.dump({"kind": "issuer", "ticket": "1"}, fh)
        with open(live, "rb") as fh:
            before_bytes = fh.read()
        head = git(self.pool_path, "rev-parse", "HEAD")
        t0 = time.time()
        res = self.run_py("ticket_issuer.py", "--id", "1", "--target", "int/g1", timeout=60)
        took = time.time() - t0
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertLess(took, 10)
        lines = [ln for ln in res.stderr.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertIn("#1", lines[0])
        self.assertIn(self.lock_path, lines[0])
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), head, "the pool moved")
        self.assertTrue(os.path.exists(live), "the live record was removed")
        with open(live, "rb") as fh:
            self.assertEqual(fh.read(), before_bytes)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "t1")))

    # acceptance 3
    def test_finish_jobs_leaves_a_running_ticket_whose_lock_is_held(self):
        run = {"pid": os.getpid(), "host": osx.host(), "boot": "not-this-boot", "started": osx.now()}
        self.assertTrue(osx.stamp_dead(run), "fixture: the stamp must look dead")
        self.add(1, state="running", target="int/g1", group="g1", claimed_at="2026-01-01T00:00:00Z", run=run)

        def change(tx):
            tx.put_group({"id": "g1", "state": "open", "members": ["1"], "branch": "int/g1", "job": None})
        self.pool.update(change, "test: group g1")
        git(self.proj, "branch", "int/g1", "main")
        self.hold_lock()
        c = self.ctl()
        c.finish_jobs(self.snap())
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "running")
        self.assertEqual(t.get("run"), run)
        self.assertNotIn("issuer ended without an outcome; dispatch again", self.history_events(1))

    # acceptance 4
    def test_dispatch_skips_a_ready_ticket_whose_lock_is_held(self):
        self.add(1, group="g1")

        def change(tx):
            tx.put_group({"id": "g1", "state": "open", "members": ["1"], "branch": "int/g1", "job": None})
        self.pool.update(change, "test: group g1")
        git(self.proj, "branch", "int/g1", "main")
        fh = self.hold_lock()
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [], "dispatched while another process holds the issuer lock")
        fh.close()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("1", "g1")])


class HardBlockOwnChange(LoopCase):
    def _issuer_for(self, from_main, own_file, own_text, patterns=None):
        import ticket_issuer
        from core.config import Config
        from core.gitx import Git
        if patterns is not None:
            path = os.path.join(self.proj, "board", "config.json")
            with open(path) as fh:
                cfg = json.load(fh)
            cfg["hard_block"]["patterns"] = patterns
            with open(path, "w") as fh:
                json.dump(cfg, fh)
        os.makedirs(os.path.join(self.proj, "docs"), exist_ok=True)
        with open(os.path.join(self.proj, "docs", "DECISIONS.md"), "w") as fh:
            fh.write("d\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "first")
        git(self.proj, "branch", "int/g1", "main")
        with open(os.path.join(self.proj, "docs", "DECISIONS.md"), "a") as fh:
            fh.write("main edit\n")
        with open(os.path.join(self.proj, "main_code.py"), "w") as fh:
            fh.write("x = 1  # FORBIDDEN_MARK\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "main change")
        wt = os.path.join(self.tmp, "t1")
        git(self.proj, "worktree", "add", "-q", wt, "-b", "t/1", "main" if from_main else "int/g1")
        if not from_main:
            git(wt, "merge", "-q", "--no-edit", "main")
        with open(os.path.join(wt, own_file), "a") as fh:
            fh.write(own_text)
        git(wt, "add", "-A")
        git(wt, "commit", "-q", "-m", "own")
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")
        return issuer, Git(wt)

    def test_merged_in_main_change_does_not_count_but_own_change_does(self):
        import ticket_issuer
        issuer, g = self._issuer_for(False, "impl.py", "y = 2\n")
        issuer.hard_block(g)
        with open(os.path.join(g.cwd, "docs", "DECISIONS.md"), "a") as fh:
            fh.write("own\n")
        git(g.cwd, "commit", "-q", "-am", "own decisions")
        with self.assertRaises(ticket_issuer.Stuck) as cm:
            issuer.hard_block(g)
        self.assertEqual(cm.exception.reason, "hard_block")
        self.assertIn("docs/DECISIONS.md", str(cm.exception))

    def test_pattern_from_main_does_not_count_but_own_line_does(self):
        import ticket_issuer
        issuer, g = self._issuer_for(False, "impl.py", "y = 2\n", patterns=["FORBIDDEN_MARK"])
        issuer.hard_block(g)
        with open(os.path.join(g.cwd, "impl.py"), "a") as fh:
            fh.write("z = 3  # FORBIDDEN_MARK\n")
        git(g.cwd, "commit", "-q", "-am", "own mark")
        with self.assertRaises(ticket_issuer.Stuck) as cm:
            issuer.hard_block(g)
        self.assertIn("FORBIDDEN_MARK", str(cm.exception))

    def test_branch_started_from_newer_main_does_not_count_main(self):
        issuer, g = self._issuer_for(True, "impl.py", "y = 2\n", patterns=["FORBIDDEN_MARK"])
        issuer.hard_block(g)


class RedCheckFreeUnits(LoopCase):
    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k, None)

    def frees(self):
        t = self.snap().ticket("1")
        return [(h["round"], h.get("free")) for h in t["history"] if h["event"] == "feedback"]

    def test_a_round_whose_worker_also_failed_is_not_free(self):
        self.add(1)
        self.plan(worker={"1": ["nothing", "ok"]}, verifier={"1": ["weak", "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.frees()[0], (1, None))

    def test_an_unmeasured_red_check_stays_unmeasured(self):
        with open(os.path.join(self.proj, ".red-unmeasured"), "w") as fh:
            fh.write("u")
        self.add(1)
        self.plan(verifier={"1": ["ok", "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.frees()[0], (1, "unmeasured"))


class T163Acceptance(LoopCase):
    """#163: a hard_block stop lists every hit path and matched added line, and records a
    fingerprint of the ticket's own change that a replay onto a newer target keeps."""

    FP_F1 = "9f1402d85621cccfe852c47c332b9689f891b2af1b9818fc015bd24efbb8e313"
    P_F1 = ["docs/DECISIONS.md", "impl.py", "keep.txt"]
    A_F1 = [["docs/DECISIONS.md", "own"], ["impl.py", "y = 2"],
            ["impl.py", "z = 3  # FORBIDDEN_MARK zz_forbidden"], ["keep.txt", "c"]]
    PATHS_F1 = ["docs/DECISIONS.md"]
    LINES_F1 = [{"file": "impl.py", "text": "z = 3  # FORBIDDEN_MARK zz_forbidden",
                 "patterns": ["FORBIDDEN_MARK", "zz_forbidden"]}]

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k, None)

    # ------------------------------------------------------------ helpers (own, not inherited)

    @staticmethod
    def fp(paths, added, removed):
        """The A3 formula, written from the ticket text (the oracle)."""
        import hashlib
        return hashlib.sha256(json.dumps({"paths": paths, "added": added, "removed": removed},
                                         sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def write(self, root, rel, text, mode="w"):
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full) or root, exist_ok=True)
        with open(full, mode) as fh:
            fh.write(text)

    def commit_all(self, root, msg):
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", msg)

    def set_patterns(self, patterns):
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["hard_block"]["patterns"] = patterns
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        self.commit_all(self.proj, "patterns")

    def fixture(self, f2=False):
        """F1 (or F2 with f2=True) as written in the ticket; returns (issuer, Git(worktree))."""
        import ticket_issuer
        from core.config import Config
        from core.gitx import Git
        self.set_patterns(["FORBIDDEN_MARK", "zz_forbidden"])
        self.write(self.proj, "keep.txt", "a\nb\n")
        self.commit_all(self.proj, "keep")
        git(self.proj, "branch", "int/g1", "main")
        if f2:
            self.write(self.proj, "main_code.py", "x = 1  # FORBIDDEN_MARK\n")
            self.commit_all(self.proj, "main code")
        wt = os.path.join(self.tmp, "t1")
        git(self.proj, "worktree", "add", "-q", wt, "-b", "t/1", "int/g1")
        if f2:
            git(wt, "merge", "-q", "--no-edit", "main")
        self.write(wt, "keep.txt", "c\n", mode="a")
        self.write(wt, "impl.py", "y = 2\nz = 3  # FORBIDDEN_MARK zz_forbidden\n")
        self.write(wt, "docs/DECISIONS.md", "own\n")
        self.commit_all(wt, "own")
        return ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1"), Git(wt)

    def stop(self, issuer, g):
        import ticket_issuer
        with self.assertRaises(ticket_issuer.Stuck) as cm:
            issuer.hard_block(g)
        exc = cm.exception
        self.assertEqual(exc.reason, "hard_block")
        detail = getattr(exc, "detail", None)
        self.assertIsNotNone(detail, "Stuck carries no detail: %r" % (exc.text,))
        self.assertIsInstance(detail, dict)
        return exc, detail

    def assert_f1_detail(self, detail):
        self.assertEqual(sorted(detail), ["fingerprint", "lines", "paths"])
        self.assertEqual(detail["paths"], self.PATHS_F1)
        self.assertEqual(detail["lines"], self.LINES_F1)
        self.assertEqual(self.fp(self.P_F1, self.A_F1, []), self.FP_F1)   # oracle matches the ticket's literal
        self.assertEqual(detail["fingerprint"], self.FP_F1)

    # ------------------------------------------------------------ A1-A5

    def test_a1_stuck_carries_the_hit_list(self):
        import inspect
        import ticket_issuer
        issuer, g = self.fixture()
        exc, detail = self.stop(issuer, g)
        self.assert_f1_detail(detail)
        params = inspect.signature(ticket_issuer.Stuck.__init__).parameters
        self.assertIn("detail", params)
        self.assertIsNone(params["detail"].default)
        self.assertIsNone(ticket_issuer.Stuck("env", "x").detail)
        self.assertEqual(ticket_issuer.Stuck("env", "x", detail={"k": 1}).detail, {"k": 1})

    def test_a2_stuck_text_has_four_lines(self):
        issuer, g = self.fixture()
        exc, detail = self.stop(issuer, g)
        self.assertEqual(exc.text.splitlines(), [
            "the change touches hard_block: docs/DECISIONS.md, pattern 'FORBIDDEN_MARK', pattern 'zz_forbidden'",
            "  path docs/DECISIONS.md",
            "  line impl.py: z = 3  # FORBIDDEN_MARK zz_forbidden  (pattern FORBIDDEN_MARK, zz_forbidden)",
            "  fingerprint " + self.FP_F1])
        self.assertEqual(detail["fingerprint"], self.FP_F1)

    def test_a3_fingerprint_f1(self):
        issuer, g = self.fixture()
        exc, detail = self.stop(issuer, g)
        self.assert_f1_detail(detail)

    def test_a3_merged_in_main_counts_in_neither_hits_nor_fingerprint_f2(self):
        issuer, g = self.fixture(f2=True)
        exc, detail = self.stop(issuer, g)
        self.assert_f1_detail(detail)

    def test_a4_replay_keeps_the_detail(self):
        issuer, g = self.fixture()
        exc, first = self.stop(issuer, g)
        self.assert_f1_detail(first)
        self.write(self.proj, "other.txt", "o\n")
        self.commit_all(self.proj, "other")
        git(self.proj, "branch", "-f", "int/g1", "main")
        git(g.cwd, "rebase", "-q", "int/g1")
        self.assertEqual(git(g.cwd, "rev-parse", "HEAD~1"), git(self.proj, "rev-parse", "main"))
        exc, again = self.stop(issuer, g)
        self.assertEqual(again, first)
        self.assertEqual(again["fingerprint"], self.FP_F1)

    def variant(self, change, want_fp, paths, added, removed):
        issuer, g = self.fixture()
        change(g.cwd)
        self.commit_all(g.cwd, "variant")
        exc, detail = self.stop(issuer, g)
        self.assertEqual(detail["paths"], self.PATHS_F1)
        self.assertEqual(detail["lines"], self.LINES_F1)
        self.assertEqual(self.fp(paths, added, removed), want_fp)   # oracle matches the ticket's literal
        self.assertNotEqual(want_fp, self.FP_F1)
        self.assertEqual(detail["fingerprint"], want_fp)

    def test_a5a_added_line_changes_the_fingerprint(self):
        added = self.A_F1[:3] + [["impl.py", "w = 4"]] + self.A_F1[3:]
        self.variant(lambda wt: self.write(wt, "impl.py", "w = 4\n", mode="a"),
                     "82e724276c69e44f056e4c3bd7e31f78e390adc3f9610a5c5a44f2c38da42333",
                     self.P_F1, added, [])

    def test_a5b_removed_line_changes_the_fingerprint(self):
        self.variant(lambda wt: self.write(wt, "keep.txt", "b\nc\n"),
                     "7f988bccb37045975883a7f67b78198097cc4ab7974691ae7e330c2d791756ff",
                     self.P_F1, self.A_F1, [["keep.txt", "a"]])

    def test_a5c_empty_new_file_changes_the_fingerprint(self):
        self.variant(lambda wt: self.write(wt, "empty.txt", ""),
                     "9898ffec620c20f09929a0d6fe1f38c929fb23676229eed539c60e6f1c82f0d9",
                     ["docs/DECISIONS.md", "empty.txt", "impl.py", "keep.txt"], self.A_F1, [])

    # ------------------------------------------------------------ A6 (real controller)

    def test_a6_ticket_and_page_end_to_end(self):
        self.set_patterns(["FORBIDDEN_MARK"])
        self.add(1)
        self.env["FAKE_WORKER_FILES"] = json.dumps({"impl.py": "z = 3  # FORBIDDEN_MARK\n",
                                                    "docs/DECISIONS.md": "own\n"})
        self.plan(worker={"1": ["write_files"]})
        res = self.controller()
        t = self.snap().ticket("1")
        self.assertEqual(t.get("state"), "stuck", res.stdout + res.stderr)
        self.assertEqual(t["stuck"]["reason"], "hard_block")
        self.assertIn("hard_block", t["stuck"], t["stuck"])
        self.assertEqual(sorted(t["stuck"]), ["at", "hard_block", "reason", "text"])
        hb = t["stuck"]["hard_block"]
        self.assertEqual(hb["paths"], ["docs/DECISIONS.md"])
        self.assertEqual(hb["lines"], [{"file": "impl.py", "text": "z = 3  # FORBIDDEN_MARK",
                                        "patterns": ["FORBIDDEN_MARK"]}])
        self.assertRegex(hb["fingerprint"], r"^[0-9a-f]{64}$")
        rows = [r for r in self.snap().inbox.values() if r.get("kind") == "decision" and r.get("ref") == "1"]
        self.assertEqual(len(rows), 1, self.snap().inbox)
        row = rows[0]
        self.assertEqual(row.get("hard_block"), hb)
        self.assertEqual(row["text"].splitlines(), [
            "#1 is stuck (hard_block): the change touches hard_block: docs/DECISIONS.md, pattern 'FORBIDDEN_MARK'",
            "  path docs/DECISIONS.md",
            "  line impl.py: z = 3  # FORBIDDEN_MARK  (pattern FORBIDDEN_MARK)",
            "  fingerprint " + hb["fingerprint"]])
        self.assertEqual([o.get("action") for o in row.get("options") or []], ["revise", "approve", "cancel", "retry"])


class BlockedCheckUnits(unittest.TestCase):
    """Issuer.blocked_check and the agent-environment free round (implementer's tests of #115)."""

    def issuer(self, chain_len=2):
        import ticket_issuer
        iss = object.__new__(ticket_issuer.Issuer)
        iss.id, iss.branch, iss._free, iss.started_agents = "9", "t/9", None, []
        iss.cases_branch, iss.target = "t/9-cases", "int/g1"
        iss.wt, iss.deadline = "/nowhere", time.time() + 600
        iss.cfg = mock.Mock()
        iss.cfg.agent_chain.return_value = [["a"]] * chain_len
        iss.cfg.runs_dir.return_value = "/nowhere/runs/9"
        iss.test_slot = mock.Mock()
        return iss

    def work(self, index):
        return mock.Mock(index=index, chain_role="worker", role="worker")

    def test_invalid_failing_runs_nothing_and_is_stuck_with_the_text(self):
        import ticket_issuer
        for bad in (None, [], "suite.base", [1], ["a", None], {"a": 1}):
            with self.subTest(failing=bad):
                iss = self.issuer()
                with mock.patch.object(ticket_issuer.testrun, "run") as run:
                    with self.assertRaises(ticket_issuer.Stuck) as cm:
                        iss.blocked_check(self.work(0), "no net", bad)
                run.assert_not_called()
                iss.test_slot.assert_not_called()
                self.assertEqual((cm.exception.reason, cm.exception.text, cm.exception.page),
                                 ("decision", "no net", True))

    def test_green_makes_the_round_free_and_moves_to_the_next_command(self):
        import ticket_issuer
        green = mock.Mock(status=ticket_issuer.testrun.GREEN)
        for index, size, want in ((0, 2, 1), (1, 2, 1), (0, 1, 0)):
            with self.subTest(index=index, size=size):
                iss = self.issuer(size)
                with mock.patch.object(ticket_issuer.testrun, "run", return_value=green) as run:
                    text = iss.blocked_check(self.work(index), "no net", ["suite.base", "x.y"])
                self.assertEqual(run.call_count, 1)
                args, kw = run.call_args
                self.assertEqual(args[1:4], ("/nowhere", "run", ["suite.base", "x.y"]))
                self.assertEqual(kw["keep_dir"], os.path.join("/nowhere/runs/9", "blocked-check"))
                iss.test_slot.return_value.release.assert_called_once_with()
                self.assertEqual((iss._free, iss.next_worker), ("agent_env", want))
                self.assertIn("passed when devloop ran them on t/9", text)
                self.assertIn("(no net)", text)
                self.assertIn("(suite.base x.y)", text)

    def test_not_green_is_stuck_with_the_summary(self):
        import ticket_issuer
        for status in (ticket_issuer.testrun.RED, ticket_issuer.testrun.ENV,
                       ticket_issuer.testrun.UNMEASURED):
            with self.subTest(status=status):
                iss = self.issuer()
                out = mock.Mock(status=status)
                out.summary.return_value = "SUMMARY"
                with mock.patch.object(ticket_issuer.testrun, "run", return_value=out):
                    with self.assertRaises(ticket_issuer.Stuck) as cm:
                        iss.blocked_check(self.work(0), "no net", ["impl.impl_1.txt"])
                self.assertEqual(cm.exception.reason, "decision")
                self.assertEqual(cm.exception.text,
                                 "no net\ndevloop ran the ids the worker named: SUMMARY")
                self.assertIsNone(iss._free)
                self.assertEqual(iss.next_worker, 0)

    def test_rounds_text_names_agent_environment_only_when_there_is_one(self):
        import ticket_issuer
        hist = [{"event": "round start", "round": 1},
                {"event": "feedback", "round": 1, "free": "agent_env"},
                {"event": "feedback", "round": 2, "free": "merge"},
                {"event": "feedback", "round": 3}]
        t = {"round": 3, "feedback": ["round 3: last"], "history": hist}
        self.assertEqual(ticket_issuer.free_rounds(t), {"merge": 1, "revision": 0, "agent_env": 1, "unmeasured": 0, "red_check": 0})
        self.assertEqual(ticket_issuer.rounds_text(t),
                         "3 rounds used and still not passing (1 real red, 2 free: 1 merge "
                         "conflict, 0 revision, 1 agent environment); last feedback:\nround 3: last")
        t["history"] = hist[:1] + hist[2:]
        self.assertIn("(1 real red, 1 free: 1 merge conflict, 0 revision); last",
                      ticket_issuer.rounds_text(dict(t, round=2)))

    def test_the_next_worker_index_is_used_once(self):
        import ticket_issuer
        iss = self.issuer()
        iss.next_worker, iss.pending = 1, []
        iss.cfg.max_rounds, iss.cfg.agent_timeout_seconds = 1, 60
        iss.cfg.base_test_ids = []
        iss.cfg.handoff_wait_minutes = None
        iss.cfg.agent.return_value = ["a"]
        iss.check_time = lambda: None
        firsts = []
        with mock.patch.object(ticket_issuer.agents, "start",
                               side_effect=lambda *a, **kw: firsts.append(kw.get("first")) or mock.Mock(waited=0.0)), \
                mock.patch.object(ticket_issuer.agents, "render", return_value="p"), \
                mock.patch.object(ticket_issuer.memory, "for_prompt", return_value=""), \
                mock.patch.object(ticket_issuer.memory, "project_path", return_value=""):
            t = {"id": "9", "complexity": "complex"}
            iss.start("verifier", "verifier.md", t, 1, "/nowhere")
            iss.start("worker", "worker.md", t, 1, "/nowhere")
            iss.start("worker", "worker.md", t, 2, "/nowhere")
        self.assertEqual(firsts, [0, 1, 0])


class CaseNamedExactly(unittest.TestCase):
    """Review item 21: a declared case names a definition exactly (alone, as Class.method, a dotted
    id or path::Class), never by a substring."""

    def test_forms(self):
        import ticket_issuer
        f = ticket_issuer.case_named
        for case in ("T1Acceptance", "T1Acceptance.test_a", "cases.test_case_1.T1Acceptance.test_it",
                     "cases/test_case_1.py::T1Acceptance", "test_it (cases.test_case_1.T1Acceptance)"):
            self.assertTrue(f("T1Acceptance", case), case)
        for case in ("T1AcceptanceExtra", "XT1Acceptance", "T11Acceptance.test_a", "", None):
            self.assertFalse(f("T1Acceptance", case), case)
        self.assertFalse(f(None, "T1Acceptance"))


class RoundLogBeyondHistory(LoopCase):
    """Review item 21: the round counters read the ticket's round_log, which is not capped like the
    history (50 events); a ticket without one falls back to the history."""

    def issuer(self):
        import ticket_issuer
        from core.config import Config
        return ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/none")

    def test_fed_back_rounds_are_logged_and_counted_past_the_history_cap(self):
        import ticket_issuer
        from core.pool import event
        iss = self.issuer()
        t = {"round": 0, "history": []}
        for r in range(1, 9):
            t["round"] = r
            if r == 1:
                t["round_log"] = []
            event(t, "round start", round=r)
            iss._free = "merge" if r % 2 else "unmeasured"
            iss._red = {"kind": "passes", "ids": ["a"]} if r >= 5 else None
            iss._fed_back(t, r, "x", [])
            for i in range(10):
                event(t, "filler %d" % i)
        self.assertEqual(len(t["history"]), 50)
        self.assertFalse(any(h["event"] == "round start" and h.get("round") == 1 for h in t["history"]))
        self.assertEqual([e["round"] for e in t["round_log"]], list(range(1, 9)))
        self.assertEqual(ticket_issuer.free_rounds(t)["merge"], 4)
        self.assertEqual(ticket_issuer.free_rounds(t)["unmeasured"], 4)
        self.assertEqual(ticket_issuer.same_red_streak(t, 9, {"kind": "passes", "ids": ["a"]}), 4)
        t["round_log"][-1]["free"] = "unmeasured"
        self.assertEqual(ticket_issuer.unmeasured_streak(t, 9), 1)

    def test_a_ticket_without_round_log_reads_its_history(self):
        import ticket_issuer
        t = {"round": 2, "history": [{"event": "round start", "round": 1},
                                     {"event": "feedback", "round": 1, "free": "merge"},
                                     {"event": "round start", "round": 2},
                                     {"event": "feedback", "round": 2, "free": "unmeasured"}]}
        self.assertEqual(ticket_issuer.free_rounds(t)["merge"], 1)
        self.assertEqual(ticket_issuer.unmeasured_streak(t, 3), 1)
        iss = self.issuer()
        iss._free, iss._red = "revision", None
        iss._fed_back(t, 2, "again", [])
        self.assertEqual([(e["round"], e["free"]) for e in t["round_log"]],
                         [(1, "merge"), (2, "unmeasured"), (2, "revision")])

    def test_a_run_writes_its_round_log(self):
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.add(1)
        self.plan(worker={"1": ["wrong", "ok"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2))
        self.assertEqual(t["round_log"], [{"round": 1, "free": None, "red_check": None}])


class ApprovalPendingFlag(LoopCase):
    """Review item 21: `tickets approve` marks the approval pending on the ticket (approval_pending), so a
    history cut to 50 events still knows it; tickets ready / a round start end it."""

    HB = {"paths": ["docs/DECISIONS.md"], "lines": [], "fingerprint": "cd" * 32}

    def approve(self):
        self.add(1, state="stuck", round=1, stuck={"reason": "hard_block", "text": "x",
                                                   "at": "2026-11-28T00:00:00Z", "hard_block": self.HB})
        page = self.pool.report("decision", "1", "#1 is stuck (hard_block): x", hard_block=self.HB)
        res = self.run_py("tickets.py", "approve", "--by", "user", "1", "--page", page, "--reason", "ok")
        self.assertEqual(res.returncode, 0, res.stderr)
        return self.snap().ticket("1")

    def test_pending_survives_a_full_history(self):
        import ticket_issuer
        from core.pool import event
        t = self.approve()
        self.assertIs(t["approval_pending"], True)
        for i in range(60):
            event(t, "filler %d" % i)
        self.assertNotIn("hard_block approved", [h["event"] for h in t["history"]])
        self.assertTrue(ticket_issuer.approval_pending(t))
        ticket_issuer.end_approval(t)
        self.assertFalse(ticket_issuer.approval_pending(t))

    def test_tickets_ready_ends_it(self):
        import ticket_issuer
        self.approve()
        self.pool.update(lambda tx: tx.put_ticket(dict(tx.ticket("1"), state="stuck")), "test: stuck")
        res = self.run_py("tickets.py", "ready", "--by", "user", "1", "--why", "again")
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertIs(t["approval_pending"], False)
        self.assertFalse(ticket_issuer.approval_pending(t))


class ParkedMarkCleared(LoopCase):
    """Review item 21: the 'parked' mark goes when the user readies the ticket or decides on it."""

    PARK = {"role": "worker", "since": "2026-11-28T00:00:00Z", "until": None, "text": "x",
            "commands": ["sh"]}

    def test_tickets_ready_drops_it(self):
        self.add(1, state="stuck", parked=dict(self.PARK))
        res = self.run_py("tickets.py", "ready", "--by", "user", "1", "--why", "go")
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "ready")
        self.assertNotIn("parked", t)

    def test_a_user_retry_drops_it(self):
        self.add(1, state="stuck", parked=dict(self.PARK))
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "retry",
                          "--reason", "again")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "ready")
        self.assertNotIn("parked", t)


class VerifierAndReviewerStayInTheirLane(LoopCase):
    """Review item 21: a verifier branch that changes a non-test file is refused; a reviewer that
    changes the worktree has it discarded and the round ends with that feedback."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def run_one(self, extra=None, **plan):
        self.add(1, **(extra or {}))
        self.plan(**plan)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def round_two_prompt(self):
        with open(os.path.join(self.tmp, "wt", "runs", "1", "r2-worker", "prompt.md")) as fh:
            return " ".join(fh.read().split())

    def test_a_verifier_changing_a_non_test_file_is_refused(self):
        self.config(max_rounds=1)
        t = self.run_one(verifier={"1": ["touch_src"]})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"))
        self.assertIn("changes files that are not tests: app_verifier.txt", t["feedback"][-1])
        self.assertIsNone(t.get("cases"))
        self.assertTrue(any(h["event"] == "verifier changes refused" and h["paths"] == ["app_verifier.txt"]
                            for h in t["history"]), t["history"])
        self.assertFalse(self.main_has("app_verifier.txt"))

    def test_a_reviewer_commit_is_discarded(self):
        t = self.run_one(extra={"complexity": "complex"}, reviewer={"1": ["edit", "pass"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t["history"])
        self.assertIn("review refused: the reviewer changed the worktree (new commits)", self.round_two_prompt())
        self.assertFalse(self.main_has("reviewer_note.txt"))
        kept = git(self.proj, "rev-parse", "refs/devloop/dropped/t1-review-r1")
        self.assertIn("reviewer_note.txt", git(self.proj, "show", "--name-only", "--format=", kept))
        ev = [h for h in t["history"] if h["event"] == "reviewer changes discarded"]
        self.assertEqual([(h["round"], h["kept"]) for h in ev], [(1, "refs/devloop/dropped/t1-review-r1")])

    def test_a_reviewer_edit_left_uncommitted_is_discarded(self):
        t = self.run_one(extra={"complexity": "complex"}, reviewer={"1": ["edit_dirty", "pass"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t["history"])
        self.assertIn("review refused: the reviewer changed the worktree (uncommitted changes)",
                      self.round_two_prompt())
        self.assertEqual(git(self.proj, "show", "main:README.md"), "demo")
        self.assertFalse(self.main_has("reviewer_note.txt"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "t1", "reviewer_note.txt")))


class ThrownOutCasesAreDropped(LoopCase):
    """Review item 21: a cases_wrong revision during a round drops t/<N>-cases and the verifier's
    clone once the verifier stopped (kept under refs/devloop/dropped/t<N>-cases-thrown-<n>)."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def test_a_running_tickets_thrown_out_cases_are_dropped_and_written_again(self):
        self.add(1)
        self.plan(worker={"1": ["wrong", "revise", "ok"]}, creator={"1": ["revised"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "landed", t["history"])
        old = git(self.proj, "rev-parse", "refs/devloop/dropped/t1-cases-thrown-1")
        self.assertTrue(old)
        self.assertIn(("verifier", 3), [(c["role"], c["round"]) for c in t.get("cost") or []])


class WorkerUnitTests(LoopCase):
    """D-118: before merging, the issuer also runs the unit tests the ticket branch added or
    changed (selected through the test interface), apart from the verifier's acceptance cases."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids

    def run_one(self, files=None, extra=None, **plan):
        self.add(1, **(extra or {}))
        if files:
            self.env["FAKE_WORKER_FILES"] = json.dumps(files)
        self.plan(**plan)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def unit_runs(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def test_a_red_unit_test_sends_the_worker_back_naming_it_and_its_fix_lands(self):
        t = self.run_one({"tests/test_unit_1.py": "FAIL\n"}, worker={"1": ["write_files", "fix_unit"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t["history"])
        fed = [h for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual([h.get("round") for h in fed], [1])
        with open(os.path.join(self.tmp, "wt", "runs", "1", "r2-worker", "prompt.md")) as fh:
            prompt = fh.read()
        self.assertIn("unit tests (test_unit_1)", prompt)
        self.assertIn("- test_unit_1", prompt)
        self.assertEqual(self.unit_runs()[:2], [["test_unit_1"], ["test_unit_1"]])
        self.assertIn("PASS", git(self.proj, "show", "main:tests/test_unit_1.py"))

    def test_a_red_unit_test_is_never_merged(self):
        self.config(max_rounds=1)
        t = self.run_one({"tests/test_unit_1.py": "FAIL\n"}, worker={"1": ["write_files"]})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"))
        self.assertFalse(self.main_has("impl_1.txt"))
        self.assertFalse(self.main_has("tests"))

    def test_a_green_unit_test_merges(self):
        t = self.run_one({"tests/test_unit_1.py": "PASS\n"}, worker={"1": ["write_files"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertIn(["test_unit_1"], self.unit_runs())
        self.assertTrue(self.main_has("impl_1.txt"))

    def test_no_unit_test_change_merges_as_before(self):
        t = self.run_one()
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.unit_runs(), [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "runs", "1", "unit")))
        self.assertFalse([h for h in t["history"] if "unit tests" in h["event"]])

    def test_a_ticket_without_a_verifier_and_no_tests_runs_nothing(self):
        t = self.run_one(extra={"needs_verifier": False})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.unit_runs(), [])
        runs = os.path.join(self.tmp, "wt", "runs", "1")
        self.assertFalse(os.path.exists(os.path.join(runs, "cases")))
        self.assertFalse(os.path.exists(os.path.join(runs, "unit")))

    def test_the_verifiers_case_files_are_not_run_as_unit_tests(self):
        # select would map the cases folder's test_*.py files to ids: neither the verifier's case
        # file (as the cases branch has it) nor a file the worker wrote carrying the mark is one
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["unittest"] = {"roots": ["cases", "tests"]}
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        git(self.proj, "commit", "-qam", "unittest roots")
        more = "import unittest\n\n\nclass T1AcceptanceMore(unittest.TestCase):\n    pass\n"
        t = self.run_one({"cases/test_more_1.py": more},
                         verifier={"1": ["py_cases"]}, worker={"1": ["write_files"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t.get("feedback"))
        self.assertTrue(self.main_has("cases/test_case_1.py"))
        self.assertTrue(self.main_has("cases/test_more_1.py"))
        self.assertEqual(self.unit_runs(), [])

    def test_a_red_unit_test_in_the_verifiers_case_file_sends_the_worker_back(self):
        # the worker adds its own (red) unit test to the file the verifier's case lives in: the
        # file carries the case mark but changed beyond the case classes, so it is run
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["unittest"] = {"roots": ["cases", "tests"]}
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        git(self.proj, "commit", "-qam", "unittest roots")
        self.config(max_rounds=2)
        both = ("import unittest\n\n\nclass T1Acceptance(unittest.TestCase):\n"
                "    def test_it(self):\n        self.assertTrue(True)\n\n\n"
                "class UnitTests(unittest.TestCase):\n    def test_it(self):\n        pass  # FAIL\n")
        # round 2 writes it on top of the merged cases branch (round 1 is a plain red case)
        t = self.run_one({"cases/test_case_1.py": both},
                         verifier={"1": ["py_cases"]}, worker={"1": ["wrong", "write_files"]})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t.get("feedback"))
        # on the ticket branch, then once on the base (#64), where it does not fail the same way
        self.assertEqual(self.unit_runs(), [["test_case_1"], ["test_case_1"]], t.get("feedback"))
        self.assertIn("unit tests (test_case_1)", t["feedback"][-1])
        self.assertFalse(self.main_has("impl_1.txt"))

    def test_files_select_cannot_map_are_noted_and_not_run(self):
        t = self.run_one({"cases/extra_check.txt": "x\n"}, worker={"1": ["write_files"]})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        notes = [h for h in t["history"] if h["event"] == "unit tests not run before merging"]
        self.assertTrue(notes, t["history"])
        self.assertEqual(notes[0]["paths"], ["cases/extra_check.txt"])
        self.assertIn("select maps them to no id", notes[0]["why"])
        self.assertEqual(self.unit_runs(), [])


class UnitTestClasses(unittest.TestCase):
    """#57: a shared file's split loads only classes that can be test classes."""

    def test_plain_private_and_mixin_classes_are_not_test_ids(self):
        import ast
        sys.path.insert(0, LOOP)
        import ticket_issuer
        src = (
            "import unittest\n"
            "from harness import LoopCase\n"
            "class _RetiredT285:\n    x = 1\n"
            "class Namespace:\n    y = 2\n"
            "class Plain(object):\n    pass\n"
            "class _MigrationCase:\n    pass\n"
            "class Mixin(_MigrationCase):\n    pass\n"
            "class _Base(unittest.TestCase):\n    pass\n"
            "class Real(unittest.TestCase):\n    pass\n"
            "class Mixed(_MigrationCase, unittest.TestCase):\n    pass\n"
            "class ViaBase(_Base):\n    pass\n"
            "class Imported(LoopCase):\n    pass\n"
        )
        self.assertEqual(ticket_issuer.test_classes(ast.parse(src)), ["Real", "Mixed", "ViaBase", "Imported"])


class AffectedTokens(unittest.TestCase):
    """#58: the names and old strings a `git diff -U0` touched (core.affected.tokens)."""

    @staticmethod
    def diff(path, *hunks):
        out = ["diff --git a/%s b/%s" % (path, path), "index 1..2 100644", "--- a/%s" % path, "+++ b/%s" % path]
        for header, lines in hunks:
            out.append("@@ -1 +1 @@%s" % ((" " + header) if header else ""))
            out += lines
        return "\n".join(out) + "\n"

    def tokens(self, text, keep=None):
        from core import affected
        return affected.tokens(text, keep=keep)

    def test_python_definitions_on_changed_lines(self):
        names, _ = self.tokens(self.diff("pad.py", ("", [
            "-def keypad_rows(n):", "+def keypad_rows(n, extra):",
            "+class AmountFormat:", "+    def render_total(self):", "+    async def fetch_levels(self):"])))
        self.assertEqual(names, ["AmountFormat", "fetch_levels", "keypad_rows", "render_total"])

    def test_the_hunk_header_names_the_enclosing_function(self):
        names, _ = self.tokens(self.diff("pad.py", ("    def level_names(self):", ["-        x = 1", "+        x = 2"]),
                                         ("class LevelTable:", ["-    y = 1", "+    y = 2"])))
        self.assertEqual(names, ["LevelTable", "level_names"])

    def test_js_and_go_definitions(self):
        names, _ = self.tokens(self.diff("a.js", ("export function formatAmount(v) {", ["-  return 1", "+  return 2"]))
                               + self.diff("b.go", ("", ["+func (p *Pad) KeyCount() int {"])))
        self.assertEqual(names, ["KeyCount", "formatAmount"])

    def test_removed_string_literals_are_the_old_values(self):
        _, texts = self.tokens(self.diff("fmt.py", ("", [
            "-    return '90000' + \"  Total due  \" + `level one`",
            "+    return '90,000'"])))
        self.assertEqual(texts, ["90000", "Total due", "level one"])

    def test_short_punctuation_and_kept_strings_are_no_tokens(self):
        names, texts = self.tokens(self.diff("fmt.py", ("", [
            "-    x = 'abc' + ' , ' + '----' + '    ' + 'still here' + \"\"",
            "+    x = 'still here'", "-def run(): pass", "-    def __init__(self): pass"])))
        self.assertEqual((names, texts), ([], []))

    def test_only_the_kept_files_count(self):
        text = (self.diff("src/pad.py", ("", ["-LABEL = 'Total amount'"]))
                + self.diff("tests/test_pad.py", ("", ["-    self.assertEqual(x, 'Other string')"])))
        self.assertEqual(self.tokens(text, keep=lambda p: not p.startswith("tests/")), ([], ["Total amount"]))

    def test_a_removed_line_starting_with_dashes_is_no_file_header(self):
        text = self.diff("q.sql", ("", ["--- old comment 'gone value'", "+-- new"]))
        self.assertEqual(self.tokens(text, keep=lambda p: p == "q.sql"), ([], ["gone value"]))

    def test_matches_counts_per_token_and_file(self):
        from core import affected
        out = "t/a.py\0Total\nt/a.py\0Total\nt/b.py\0Total\nt/b.py\0keypad_rows\n\n"
        self.assertEqual(affected.matches(out), {"Total": {"t/a.py": 2, "t/b.py": 1},
                                                 "keypad_rows": {"t/b.py": 1}})

    def test_narrow_drops_a_token_too_many_kept_files_name(self):
        from core import affected
        per = {"common": {"t/%d.py" % k: 1 for k in range(4)}, "rare": {"t/0.py": 2, "src/x.py": 5}}
        per["common"]["src/y.py"] = 1         # a file keep leaves out does not count toward generic
        keep = lambda p: p.startswith("t/")   # noqa: E731
        self.assertEqual(affected.narrow(per, keep=keep, generic=4),
                         ({"t/0.py": 3, "t/1.py": 1, "t/2.py": 1, "t/3.py": 1}, []))
        self.assertEqual(affected.narrow(per, keep=keep, generic=3), ({"t/0.py": 2}, ["common"]))

    def test_cap_ids_keeps_whole_files_in_order_within_the_cap(self):
        from core import affected
        per_file = [("a", ["x", "y"]), ("b", ["y", "z"]), ("c", ["p", "q"]), ("d", ["r"])]
        self.assertEqual(affected.cap_ids(per_file, most=3), (["x", "y", "z"], ["a", "b"], ["c", "d"]))
        self.assertEqual(affected.cap_ids(per_file, most=6), (["x", "y", "z", "p", "q", "r"],
                                                              ["a", "b", "c", "d"], []))
        self.assertEqual(affected.cap_ids([("big", ["1", "2", "3"])], most=2), ([], [], ["big"]))
        self.assertEqual(affected.MAX_IDS, 200)

    def test_css_hunks_yield_selector_and_custom_property_names(self):
        # #94: class / id names of the selectors, custom properties declared or used in var(),
        # also from the hunk header the css driver gives; not hex colours, urls or string literals
        names, _ = self.tokens(self.diff("ui/themes.css", (".pie-tab {", [
            "-  font-size: var(--fs-2);", "+  font-size: var(--fs-3, 1.5rem);"]), ("", [
            "+#homeValve .primary, a.muted-link:hover {", "+  --accent-ink: #ffffff;",
            "+  background: url(img/bg.woff2) #abcdef;", "+  content: '.quoted-name';", "+}"])))
        self.assertEqual(names, ["--accent-ink", "--fs-2", "--fs-3", "homeValve", "muted-link",
                                 "pie-tab", "primary"])

    def test_an_arrow_function_hunk_yields_its_binding_name(self):
        names, _ = self.tokens(self.diff("ui/draw.js", ("const drawPie = (data) => {", [
            "-  return 1", "+  return 2"]), ("", [
            "-let drawBars = function (rows) {", "+var drawLegend = async (rows) => rows.map(String)"])))
        self.assertEqual(names, ["drawBars", "drawLegend", "drawPie"])

    def test_export_const_yields_its_name(self):
        names, _ = self.tokens(self.diff("ui/fmt.mjs", ("", [
            "+export const formatLevel = (v) => String(v)", "+export class LevelView {",
            "+export function levelText(v) {"])))
        self.assertEqual(names, ["LevelView", "formatLevel", "levelText"])

    def test_methods_are_tokens_and_control_keywords_are_not(self):
        names, _ = self.tokens(self.diff("ui/app.js", ("  render(state) {", [
            "+    while (busy) {", "+    switch (kind) {", "+    } catch (err) {", "+    if (ready) {",
            "+    for (const row of rows) {", "+    setTimeout(function () {", "+  async refreshAll() {",
            "+  get totalDue() {", "+  with (scope) {"])))
        self.assertEqual(names, ["refreshAll", "render", "totalDue"])

    def test_js_and_css_names_stay_out_of_other_files(self):
        names, _ = self.tokens(self.diff("ui/notes.txt", ("", [
            "+const drawPie = 1", "+.pie-tab {", "+  render(state) {"]))
                               + self.diff("ui/app.js", ("", ["+const drawPie = 1", "+.pie-tab {"])))
        self.assertEqual(names, ["drawPie"])

    def test_short_and_generic_css_names_still_drop_out(self):
        from core import affected
        names, _ = self.tokens(self.diff("ui/style.css", ("", ["+#homeValve .primary .btn {", "+  --g: 1;"])))
        self.assertEqual(names, ["homeValve", "primary"])
        per = {"homeValve": {"t/a.py": 1}, "primary": {"t/%d.py" % k: 1 for k in range(affected.GENERIC_FILES + 1)}}
        self.assertEqual(affected.narrow(per), ({"t/a.py": 1}, ["primary"]))


class AffectedDiffDrivers(GitIsolatedCase):
    """#94: the issuer's affected_diff names the enclosing JS function / method and CSS rule in the
    hunk headers (core.affected DIFF_DRIVERS through the attributes file, FUNCNAMES through -c)."""

    def test_hunk_headers_name_the_enclosing_js_function_and_css_rule(self):
        import ticket_issuer
        from core.gitx import Git
        repo = tempfile.mkdtemp(prefix="affected-drivers-")
        self.addCleanup(shutil.rmtree, repo, True)
        js = ("const drawPie = (data) => {\n  let total = 0;\n  return total;\n};\nconst api = {\n"
              "  render(state) {\n    if (state) {\n      return 1;\n    }\n  },\n};\n"
              "export function formatAmount(v) {\n  while (v) {\n    v = 0;\n  }\n}\n")
        css = ".pie-tab {\n  color: red;\n}\n#homeValve .primary {\n  margin: 0;\n}\n"
        git(repo, "init", "-q")
        for name, text in (("a.js", js), ("b.mjs", js), ("s.css", css)):
            with open(os.path.join(repo, name), "w") as fh:
                fh.write(text)
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "base")
        for name, text in (("a.js", js), ("b.mjs", js), ("s.css", css)):
            with open(os.path.join(repo, name), "w") as fh:
                fh.write(text.replace("return total", "return total + 1").replace("return 1", "return 2")
                         .replace("v = 0", "v = 1").replace("red", "blue").replace("margin: 0", "margin: 1px"))
        git(repo, "commit", "-qam", "change")
        runs = tempfile.mkdtemp(prefix="affected-runs-")
        self.addCleanup(shutil.rmtree, runs, True)
        me = mock.Mock(id="7", cfg=mock.Mock(runs_dir=lambda i: runs))
        diff = ticket_issuer.Issuer.affected_diff(me, Git(repo), "HEAD~1..HEAD")
        heads = [line.split(" @@", 1)[1][1:] for line in diff.split("\n") if line.startswith("@@ ")]
        self.assertEqual(heads, ["const drawPie = (data) => {", "  render(state) {", "export function formatAmount(v) {"] * 2
                         + [".pie-tab {", "#homeValve .primary {"], diff)


class AffectedRowsNotFinished(unittest.TestCase):
    """#59: the failing rows that only say the test did not run or finish (core.testrun.row_unfinished):
    marked `finished: false`; with no exception a message saying so, in a run its limit cut or an
    advisory run (D-126 re-review item 1); a timeout exception only when the run reached its own
    limit (`cut`)."""

    def test_rows(self):
        from core.testrun import row_unfinished
        for row in ({"message": "did not run: no test answered this id"}, {"message": "did not finish"},
                    {"message": "  Timed out after 30s"}, {"message": "stalled: x did not grow for 60s"},
                    {"message": "killed at the deadline"}):
            self.assertTrue(row_unfinished(dict(row, id="a", status="error"), advisory=True), row)
            self.assertTrue(row_unfinished(dict(row, id="a", status="error"), cut=True), row)
            self.assertFalse(row_unfinished(dict(row, id="a", status="error")), row)
        for row in ({"message": "did not run", "finished": False},
                    {"exception": "AssertionError", "message": "x", "finished": False}):
            self.assertTrue(row_unfinished(dict(row, id="a", status="error")), row)
        self.assertFalse(row_unfinished({"id": "a", "status": "error", "message": "loads no tests"},
                                        cut=True, advisory=True))
        for row in ({"exception": "subprocess.TimeoutExpired"}, {"exception": "TimeoutError", "message": ""}):
            self.assertTrue(row_unfinished(dict(row, id="a", status="error"), cut=True), row)
            self.assertFalse(row_unfinished(dict(row, id="a", status="error")), row)
        for row in ({"message": "AssertionError: 'Total' != 'Sum'"}, {"message": "unknown id"},
                    {"exception": "AssertionError"}, {"message": "Traceback\nTimeoutError"},
                    {"exception": "TimeoutError", "message": "did not finish in time"}):
            self.assertFalse(row_unfinished(dict(row, id="a", status="fail")), row)


class AffectedTestsBeforeMerge(LoopCase):
    """#58: before merging, the issuer also runs the existing test files that name a function or an
    old string the ticket changed; a red there that passed on the base sends the worker back."""

    PAD = 'LABEL = "Total amount"\n'

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids

    def existing(self, test_text):
        os.makedirs(os.path.join(self.proj, "src"))
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "src", "pad.py"), "w") as fh:
            fh.write(self.PAD)
        with open(os.path.join(self.proj, "tests", "test_old_pad.py"), "w") as fh:
            fh.write(test_text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "pad and its old test")

    def run_one(self, rounds=2):
        self.config(max_rounds=rounds)
        self.add(1)
        self.env["FAKE_WORKER_FILES"] = json.dumps({"src/pad.py": 'LABEL = "Sum"\n'})
        self.plan(worker={"1": ["write_files"] * rounds})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def runs(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def test_an_old_test_asserting_the_changed_string_sends_the_worker_back(self):
        self.existing('# expects ["src/pad.py", "Total amount"]\n')
        t = self.run_one()
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t["history"])
        self.assertFalse(git(self.proj, "show", "main:src/pad.py").startswith('LABEL = "Sum"'))
        with open(os.path.join(self.tmp, "wt", "runs", "1", "r2-worker", "prompt.md")) as fh:
            prompt = fh.read()
        self.assertIn("existing tests (test_old_pad) fail on", prompt)
        self.assertIn("- test_old_pad: AssertionError: 'Total amount' not in src/pad.py", prompt)
        self.assertIn("update the test and declare it in tests_changed", prompt)
        # run on the ticket branch, then once on the base (where it passed)
        self.assertEqual(self.runs()[:2], [["test_old_pad"], ["test_old_pad"]])
        events = [h for h in t["history"] if h["event"] == "affected tests"]
        self.assertEqual(events[0]["ids"], ["test_old_pad"], t["history"])
        self.assertIn("Total amount", events[0]["tokens"])

    def test_an_old_test_already_red_on_the_base_does_not_send_the_worker_back(self):
        self.existing('# about "Total amount"\n# expects ["src/pad.py", "never there"]\n')
        t = self.run_one(rounds=1)
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertTrue(git(self.proj, "show", "main:src/pad.py").startswith('LABEL = "Sum"'))
        self.assertEqual(self.runs(), [["test_old_pad"], ["test_old_pad"]])
        self.assertTrue([h for h in t["history"] if h["event"] == "affected tests red on the base too"],
                        t["history"])

    def test_affected_tests_zero_runs_none(self):
        self.existing('# expects ["src/pad.py", "Total amount"]\n')
        self.config(affected_tests=0)
        t = self.run_one(rounds=1)
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.runs(), [])
        self.assertFalse([h for h in t["history"] if h["event"].startswith("affected tests")])

    def test_more_files_than_the_limit_run_the_most_hits_first(self):
        self.existing('# expects ["src/pad.py", "Total amount"]\n# "Total amount" again\n')
        with open(os.path.join(self.proj, "tests", "test_also_pad.py"), "w") as fh:
            fh.write('# mentions "Total amount" once\n')
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "another old test")
        self.config(affected_tests=1)
        t = self.run_one(rounds=1)
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t["history"])
        self.assertEqual(self.runs()[0], ["test_old_pad"])
        skipped = [h for h in t["history"] if h["event"] == "affected tests skipped"]
        self.assertEqual((skipped[0]["count"], skipped[0]["paths"]), (1, ["tests/test_also_pad.py"]))

    def test_config_defaults_and_bad_seconds(self):
        from core import config, osx
        cfg = config.Config(self.proj)
        self.assertEqual((cfg.affected_tests, cfg.affected_tests_seconds), (10, 300))
        for v in (0, -1, True, "300", 1.5, None):
            with self.subTest(v=v):
                self.config(affected_tests_seconds=v)
                with self.assertRaises(osx.OSFailure) as ctx:
                    config.Config(self.proj)
                self.assertIn("devloop.affected_tests_seconds must be a whole number of seconds >= 1, "
                              "not %r" % (v,), str(ctx.exception))

    def not_counted(self, t):
        return [h for h in t["history"] if h["event"] == "affected tests not counted"]

    def test_an_affected_run_past_its_seconds_does_not_count(self):
        # #59: the run outlasts devloop.affected_tests_seconds: stopped, not counted, the ticket merges
        self.existing('# about "Total amount"\n# sleeps 300\n')
        self.config(affected_tests_seconds=2)
        began = time.time()
        t = self.run_one(rounds=1)
        self.assertLess(time.time() - began, 280)
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertTrue(git(self.proj, "show", "main:src/pad.py").startswith('LABEL = "Sum"'))
        ev = self.not_counted(t)
        self.assertEqual((len(ev), ev[0]["count"], ev[0]["ids"]), (1, 1, ["test_old_pad"]), t["history"])
        self.assertIn("timeout", ev[0]["why"])
        self.assertIn("devloop.affected_tests_seconds", ev[0]["why"])
        self.assertIn("left to the group regression", ev[0]["why"])
        self.assertEqual(self.runs(), [["test_old_pad"]])   # no base run

    def test_an_unmeasured_affected_run_does_not_cost_a_round(self):
        self.existing('# about "Total amount"\n# unmeasured\n')
        t = self.run_one(rounds=1)
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        ev = self.not_counted(t)
        self.assertEqual((len(ev), ev[0]["ids"]), (1, ["test_old_pad"]), t["history"])
        self.assertIn("could not measure", ev[0]["why"])

    def test_ids_that_did_not_run_do_not_count(self):
        # the old test gives no answer on the ticket branch (it would on the base): not the worker's red
        self.existing('# about "Total amount"\n# did not run while ["src/pad.py", "Sum"]\n')
        t = self.run_one(rounds=1)
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        ev = self.not_counted(t)
        self.assertEqual((len(ev), ev[0]["count"], ev[0]["ids"]), (1, 1, ["test_old_pad"]), t["history"])
        self.assertIn("did not run or did not finish", ev[0]["why"])
        self.assertEqual(self.runs(), [["test_old_pad"]])   # nothing to run on the base

    def test_a_token_too_many_test_files_name_is_dropped(self):
        from core import affected
        self.existing('# expects ["src/pad.py", "Total amount"]\n')
        for k in range(affected.GENERIC_FILES):
            with open(os.path.join(self.proj, "tests", "test_more_%02d.py" % k), "w") as fh:
                fh.write('# mentions "Total amount" of src/pad.py\n')   # L6b: the file name too
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "many tests naming the label")
        t = self.run_one(rounds=1)
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.runs(), [])
        ev = [h for h in t["history"] if h["event"] == "affected tokens too generic"]
        self.assertEqual((ev[0]["count"], ev[0]["tokens"], ev[0]["files"]),
                         (2, ["Total amount", "pad.py"], affected.GENERIC_FILES), t["history"])


class TestRunVerdicts(unittest.TestCase):
    """One outcome classifier for every pre-merge run (core.testrun.classify) and one id-overlap rule
    (core.testrun.ids_overlap) for dotted and pytest `::` ids."""

    def setUp(self):
        sys.path.insert(0, LOOP)
        from core import testrun
        self.tr = testrun

    def test_ids_overlap_dotted_and_pytest_ids(self):
        yes = [("a", "a"), ("test_x", "test_x.C"), ("test_x.C.test_m", "test_x"),
               ("tests/test_x.py", "tests/test_x.py::C::test_m"), ("tests/test_x.py::C", "tests/test_x.py::C::t"),
               ("tests/test_x.py::C::t", "tests/test_x.py::C::t[2]")]
        no = [("test_x", "test_xy"), ("test_x.C", "test_x.D"), ("tests/test_x.py::C", "tests/test_x.py::CD"),
              ("tests/test_x.py", "tests/test_x.pyc"), ("a.b", "a.c")]
        for a, b in yes:
            self.assertTrue(self.tr.ids_overlap(a, b), (a, b))
            self.assertTrue(self.tr.ids_overlap(b, a), (b, a))
        for a, b in no:
            self.assertFalse(self.tr.ids_overlap(a, b), (a, b))

    def test_loadable_takes_only_lists_of_ids(self):
        # D-126 re-review item 5: behind an interface that passed it on, {path: "mod.Cls"} is no answer
        done = self.tr.osx.Result(0, json.dumps({"a.py": "mod.Cls", "b.py": ["mod.B"], "c.py": [1]}), "")
        cfg = mock.Mock(home=os.path.dirname(LOOP), env=lambda **kw: {})
        problems = []
        with mock.patch.object(self.tr.osx, "run", lambda *a, **kw: done):
            got = self.tr.loadable(cfg, "/nowhere", ["a.py", "b.py", "c.py"], problems=problems)
        self.assertEqual(got, {"b.py": ["mod.B"]})
        self.assertEqual(len(problems), 2, problems)

    def test_case_id_predicate(self):
        self.assertTrue(self.tr.is_case_id("test_c.T7Acceptance.test_it"))
        self.assertTrue(self.tr.is_case_id("cases/test_c.py::T7Acceptance::test_it", "7"))
        self.assertFalse(self.tr.is_case_id("test_c.T7Acceptance.test_it", "17"))
        self.assertFalse(self.tr.is_case_id("test_c.T17Acceptance.test_it", "7"))
        self.assertFalse(self.tr.is_case_id("test_c.Worker.test_it"))

    def out(self, status, rows=(), **kw):
        rows = list(rows)
        return self.tr.Outcome(status, failures=[r for r in rows if r["status"] in ("fail", "error")],
                               rows=rows, **kw)

    def test_a_timeout_error_a_test_raised_in_time_is_red(self):
        row = {"id": "t.C.test_wait", "status": "error", "exception": "TimeoutError",
               "message": "TimeoutError: the pad did not answer in 1s"}
        v = self.tr.classify(self.out(self.tr.RED, [row], elapsed=2.0, timeout=100))
        self.assertEqual((v.kind, [r["id"] for r in v.red], v.unfinished), (self.tr.RED, ["t.C.test_wait"], []))

    def test_rows_that_did_not_run_or_finish_are_not_red(self):
        rows = [{"id": "a", "status": "error", "message": "did not run", "finished": False},
                {"id": "b", "status": "error", "message": "did not run: no test answered this id"},
                {"id": "c", "status": "error", "message": "stalled: x did not grow for 60s", "finished": False}]
        v = self.tr.classify(self.out(self.tr.RED, rows, elapsed=1.0, timeout=100), advisory=True)
        self.assertEqual((v.kind, v.red, [r["id"] for r in v.unfinished]), (self.tr.NOT_FINISHED, [], ["a", "b", "c"]))
        v = self.tr.classify(self.out(self.tr.RED, rows + [{"id": "d", "status": "fail", "message": "x"}]),
                             advisory=True)
        self.assertEqual((v.kind, [r["id"] for r in v.red], len(v.unfinished)), (self.tr.RED, ["d"], 3))
        # a gate run that finished in time: only the rows the adapter marked are not finished
        v = self.tr.classify(self.out(self.tr.RED, rows, elapsed=1.0, timeout=100))
        self.assertEqual((v.kind, [r["id"] for r in v.red], [r["id"] for r in v.unfinished]),
                         (self.tr.RED, ["b"], ["a", "c"]))

    def test_a_run_cut_by_its_own_limit_did_not_finish(self):
        v = self.tr.classify(self.tr.Outcome(self.tr.UNMEASURED, detail="run timed out", timed_out=True))
        self.assertEqual(v.kind, self.tr.NOT_FINISHED)
        v = self.tr.classify(self.tr.Outcome(self.tr.UNMEASURED, detail="result.json missing"))
        self.assertEqual(v.kind, self.tr.UNMEASURED)
        row = {"id": "t", "status": "error", "exception": "TimeoutError", "message": "TimeoutError: x"}
        v = self.tr.classify(self.out(self.tr.RED, [row], elapsed=30.5, timeout=30))
        self.assertEqual((v.kind, [r["id"] for r in v.unfinished]), (self.tr.NOT_FINISHED, ["t"]))

    def test_the_rounds_text_counts_unfinished_runs_as_free(self):
        import ticket_issuer
        t = {"round": 3, "feedback": ["round 3: last"],
             "round_log": [{"round": 1, "free": "unfinished"}, {"round": 2, "free": "merge"}, {"round": 3}]}
        self.assertEqual(ticket_issuer.rounds_text(t),
                         "3 rounds used and still not passing (1 real red, 2 free: 1 merge conflict, "
                         "0 revision, 1 unfinished test run); last feedback:\nround 3: last")

    def test_green_and_env(self):
        self.assertEqual(self.tr.classify(self.tr.Outcome(self.tr.GREEN)).kind, self.tr.GREEN)
        self.assertEqual(self.tr.classify(self.tr.Outcome(self.tr.ENV)).kind, self.tr.ENV)


class SplitSharedLoadsReal(LoopCase):
    """#57: a file the worker and the verifier both changed is split into ids the real unittest
    adapter can load (asked through the test interface's `loadable`), not into every class whose
    base is imported (an exception or an Enum is no test class)."""

    SHARED = (
        "import unittest\n"
        "from enum import Enum\n\n\n"
        "class FakeError(Exception):\n    pass\n\n\n"
        "class Mode(Enum):\n    ON = 1\n\n\n"
        "class _Mixin:\n    def helper(self):\n        return 2\n\n\n"
        "class T7Acceptance(unittest.TestCase):\n    def test_case(self):\n        self.assertTrue(True)\n\n\n"
        "class Worker(_Mixin, unittest.TestCase):\n"
        "    def test_unit(self):\n        self.assertEqual(self.helper(), 2)\n"
        "        self.assertIs(Mode.ON, Mode(1))\n"
        "        with self.assertRaises(FakeError):\n            raise FakeError()\n"
    )

    def setUp(self):
        super().setUp()
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"] = {"unittest": {"roots": ["tests"]}}   # the built-in adapter: select / run / loadable
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "tests", "test_shared.py"), "w") as fh:
            fh.write(self.SHARED)
        import ticket_issuer
        from core.config import Config
        self.ti = ticket_issuer
        self.cfg = Config(self.proj)

    def issuer(self):
        iss = self.ti.Issuer.__new__(self.ti.Issuer)
        iss.cfg, iss.wt, iss.id = self.cfg, self.proj, "7"
        iss.started_agents, iss.test_waited = [], 0.0
        iss.deadline = time.time() + 600
        return iss

    def test_the_split_ids_load_and_run_with_no_type_error(self):
        from core import testrun
        ids = self.issuer()._split_shared(["tests/test_shared.py"], ["test_shared"],
                                          ["test_shared.T7Acceptance"])
        self.assertEqual(ids, ["test_shared.Worker"])
        out = testrun.run(self.cfg, self.proj, "run", ids, timeout=120)
        rows = [(r["id"], r["status"], r.get("exception")) for r in out.rows]
        self.assertEqual((out.status, rows), (testrun.GREEN, [("test_shared.Worker.test_unit", "pass", None)]))

    def test_the_interface_answers_loadable_ids_per_file(self):
        from core import testrun
        self.assertEqual(testrun.loadable(self.cfg, self.proj, ["tests/test_shared.py", "tests/none.py"]),
                         {"tests/test_shared.py": ["test_shared.T7Acceptance", "test_shared.Worker"]})


    def test_a_loadable_answer_that_is_no_list_of_ids_is_no_answer(self):
        # D-126 re-review item 5: {path: "mod.Cls"} must not become one id per character
        from core import testrun
        script = os.path.join(self.tmp, "loadable.py")
        with open(script, "w") as fh:
            fh.write("import json\nprint(json.dumps({'tests/test_shared.py': 'test_shared.Worker'}))\n")
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["loadable"] = "python3 %s" % script
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        from core.config import Config
        self.cfg = Config(self.proj)
        # the real interface refuses the whole answer (rc 2); the caller hears why
        problems = []
        self.assertEqual(testrun.loadable(self.cfg, self.proj, ["tests/test_shared.py"], problems=problems), {})
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("without one JSON object {path: [ids]}", problems[0])
        iss = self.issuer()
        saved = []
        iss.save = lambda mutate, message: saved.append(mutate({"history": []}))
        ids = iss._split_shared(["tests/test_shared.py"], ["test_shared"], ["test_shared.T7Acceptance"])
        self.assertFalse([i for i in ids if len(i.split(".")[-1]) <= 1], ids)
        self.assertNotIn("test_shared.T7Acceptance", ids)
        ev = [h for t in saved for h in t["history"]]
        self.assertEqual([h["event"] for h in ev], ["loadable answer ignored"])
        self.assertIn("the AST guess is used", ev[0]["why"])

    def test_loadable_is_asked_in_the_test_slot_within_the_gate_budget(self):
        from core import testrun
        iss = self.issuer()
        seen = []
        iss._take = lambda: seen.append("slot")
        real = testrun.loadable

        def loadable(*a, **kw):
            seen.append(("loadable", kw.get("timeout"), iss.budget(least=1)[0]))   # the time left as it is asked
            return real(*a, **kw)
        began = iss.budget(least=1)[0]
        with mock.patch.object(testrun, "loadable", loadable):
            ids = iss._split_shared(["tests/test_shared.py"], ["test_shared"], ["test_shared.T7Acceptance"])
        self.assertEqual(ids, ["test_shared.Worker"])
        self.assertEqual(seen[0], "slot", seen)
        self.assertEqual(seen[1][0], "loadable")
        self.assertLessEqual(seen[1][1], began)
        self.assertGreaterEqual(seen[1][1], seen[1][2])


class NoTestsIsRed(LoopCase):
    """D-126 re-review item 1: a wanted id that loads no tests (a case class without a test method)
    is a red the worker answers for, read through the real unittest adapter and test interface; only
    a run its own limit cut (or a row the adapter marks `finished: false`) is not finished."""

    EMPTY = ("import unittest\n\n\nclass T5AcceptanceFoo(unittest.TestCase):\n"
             "    def helper(self):\n        return 1\n")

    def setUp(self):
        super().setUp()
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"] = {"unittest": {"roots": ["tests"]}}
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "tests", "test_x.py"), "w") as fh:
            fh.write(self.EMPTY)
        import ticket_issuer
        from core.config import Config
        self.ti = ticket_issuer
        self.cfg = Config(self.proj)

    def test_an_id_that_loads_no_tests_is_red_and_costs_a_round(self):
        from core import testrun
        out = testrun.run(self.cfg, self.proj, "run", ["test_x.T5AcceptanceFoo"], timeout=120)
        v = testrun.classify(out)
        self.assertEqual((v.kind, v.ids(v.red), v.unfinished),
                         (testrun.RED, ["test_x.T5AcceptanceFoo"], []), out.rows)
        self.assertEqual(v.red[0]["message"], "loads no tests")
        iss = self.ti.Issuer.__new__(self.ti.Issuer)
        iss.id, iss._free = "5", None
        v.budget = (100, "x")
        text = iss.strict("verifier cases", v)
        self.assertIsNone(iss._free, text)
        self.assertEqual(text, "verifier cases: 1 failing:\n- test_x.T5AcceptanceFoo: loads no tests\n"
                         "full output: %s" % os.path.join(out.log_dir, "run.log"))
        self.assertTrue(os.path.exists(os.path.join(out.log_dir, "run.log")))

    def test_the_summary_says_why_each_test_failed(self):
        from core import testrun
        for row, want in (
                ({"message": "scroll was not in flight (top=166)", "exception": None}, ": scroll was not in flight (top=166)"),
                ({"message": "AssertionError: 1 != 2", "exception": "AssertionError"}, ": AssertionError: 1 != 2"),
                ({"message": "1 != 2", "exception": "AssertionError"}, ": AssertionError: 1 != 2"),
                ({"message": "\x1b[31mTimeout 10000ms\x1b[39m\n\nCall log:\n  - waiting\n  - more"},
                 ": Timeout 10000ms | Call log: | - waiting | - more"),
                ({"message": "Lists differ: ['a.py:4'] != []\n\nFirst list contains 1 additional elements.\n"
                             "First extra element 0:\n'a.py:4'\n\n- ['a.py:4']\n+ [] : raw sql outside the store"},
                 ": Lists differ: ['a.py:4'] != [] | First list contains 1 additional elements. | "
                 "First extra element 0: | 'a.py:4' | - ['a.py:4'] | + [] : raw sql outside the store"),
                ({"excerpt": "Traceback\nValueError: x\n"}, ": ValueError: x"),
                ({"exception": "KeyError"}, ": KeyError"), ({}, ""),
                ({"message": "x" * 400 + "y" * 150}, ": " + "x" * 145 + " ... " + "y" * 150)):
            out = testrun.Outcome(testrun.RED, failures=[dict(row, id="a.b")])
            self.assertEqual(out.summary(), "1 failing:\n- a.b" + want)

    def test_the_reason_keeps_the_differing_values_of_a_node_diff(self):
        """#118: brackets and the legend are the first to go when the message is too long."""
        from core import testrun
        node = "no overflow\n+ actual - expected\n\n+ [\n+   '%s'\n+ ]\n- []\n"
        self.assertEqual(testrun.reason({"message": node % "scrollWidth=373 > 360"}),
                         "no overflow | + actual - expected | + [ | + 'scrollWidth=373 > 360' | + ] | - []")
        self.assertEqual(testrun.reason({"message": node % ("w" * 250)}), "no overflow | + '%s'" % ("w" * 250))
        many = "own words\n+ actual - expected\n\n+ [\n" + "".join("+   'value %d'\n" % i for i in range(60)) + "+ ]\n- []"
        self.assertEqual(testrun.reason({"message": many}), "own words | + 'value 0' | + 'value 1' | + 'value 59'")
        self.assertEqual(testrun.reason({"message": "[\n" * 200}), "[ | [ | [ | [", "nothing but brackets stays as it is")

    def test_only_a_cut_run_or_a_marked_row_is_not_finished(self):
        from core import testrun
        row = {"id": "a", "status": "error", "message": "did not run: the run stopped before it"}
        v = testrun.classify(testrun.Outcome(testrun.RED, failures=[row], rows=[row], elapsed=1, timeout=100))
        self.assertEqual(v.kind, testrun.RED)
        v = testrun.classify(testrun.Outcome(testrun.RED, failures=[row], rows=[row], elapsed=100, timeout=100))
        self.assertEqual(v.kind, testrun.NOT_FINISHED)
        marked = dict(row, finished=False)
        v = testrun.classify(testrun.Outcome(testrun.RED, failures=[marked], rows=[marked], elapsed=1, timeout=100))
        self.assertEqual(v.kind, testrun.NOT_FINISHED)


class NoBudgetForAGate(LoopCase):
    """D-126 re-review item 4: when the issuer has no time left for the cases or the unit tests
    (under a second after the merge margin), the ticket is stuck (timeout) at once; no free round
    starts only to time out."""

    def issuer(self, left):
        import ticket_issuer
        from core.config import Config
        self.config(issuer_timeout_seconds=8)          # merge margin: a quarter, 2 s
        iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        iss.cfg, iss.wt, iss.id, iss._free = Config(self.proj), self.proj, "1", None
        iss.started_agents, iss.test_waited = [], 0.0
        iss.deadline = time.time() + 2 + left
        return ticket_issuer, iss

    def test_cases_and_unit_tests_with_no_time_left_are_a_timeout_stop(self):
        for gate in ("case_run", "unit_run"):
            with self.subTest(gate=gate):
                ti, iss = self.issuer(0.5)
                with self.assertRaises(ti.Stuck) as ctx:
                    getattr(iss, gate)(["test_x.T1Acceptance"])
                self.assertEqual(ctx.exception.reason, "timeout")
                self.assertIn("devloop.issuer_timeout_seconds", ctx.exception.text)
                self.assertIsNone(iss._free)

    def test_the_affected_run_with_no_time_left_is_still_only_not_counted(self):
        ti, iss = self.issuer(0.5)
        v = iss.gate_run("affected", ["test_x"], 60, ti.AFFECTED_LIMIT)
        self.assertEqual((v.kind, v.budget[0]), ("not_finished", None))


class GateBudgetsAndUnfinished(LoopCase):
    """Every pre-merge run (cases, unit tests, affected tests, the base rerun) gets min(its own cap,
    the issuer's time left minus a margin for the merge); rows that did not run or finish, and a run
    its own limit cut, are never called red against the worker."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.timeouts = os.path.join(self.tmp, "run-timeouts.txt")
        self.env["FAKE_RUN_TIMEOUTS"] = self.timeouts
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids

    def limits(self, kind):   # the KEEPDAG_TEST_TIMEOUT of each run of `kind` (cases | ids; not the red check)
        with open(self.timeouts) as fh:
            return [int(x.split()[1]) for x in fh.read().splitlines() if x.split()[0] == kind]

    def runs(self):
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def first_feedback(self):
        log = git(self.pool_path, "log", "--reverse", "--format=%H", "--grep", "#1: round 1 feedback")
        self.assertTrue(log.split(), "no round 1 feedback")
        return json.loads(git(self.pool_path, "show", "%s:tickets/1.json" % log.split()[0]))

    def test_a_green_case_run_past_the_issuers_time_merges_in_its_round(self):
        # #115: the agents are done, so the time limit no longer cuts the gates or stops the merge
        self.existing('# about "Total amount"\n')
        self.config(issuer_timeout_seconds=20)
        self.env["FAKE_CASE_SLEEP"] = "25"
        t = self.run_pad()
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertGreater(self.limits("cases")[0], 25)
        why = [h["why"] for h in t["history"] if h["event"] == "affected and selected tests not run"]
        self.assertEqual(why, ["the issuer's time (devloop.issuer_timeout_seconds) is over; left to the "
                               "group regression"], t["history"])
        self.assertEqual(self.pages("decision"), [])

    def test_a_red_unit_run_past_the_issuers_time_stops_the_ticket(self):
        self.config(issuer_timeout_seconds=20)
        self.add(1, needs_verifier=False)
        self.env["FAKE_WORKER_FILES"] = json.dumps({"tests/test_unit_1.py": "# sleeps 25\n# FAIL\n"})
        self.plan(worker={"1": ["write_files"] * 3})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "timeout"), t["history"])
        self.assertLessEqual(len([h for h in t["history"] if h["event"] == "round start"]), 2)
        self.assertIn("failing", self.first_feedback()["feedback"][-1])

    def pages(self, kind):
        return [k for k, v in self.snap().inbox.items() if v.get("kind") == kind]

    def test_a_unit_run_cut_by_its_own_test_limit_is_not_red(self):
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["timeout_seconds"] = {"run": 5}
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        git(self.proj, "commit", "-qam", "a 5 s test limit")
        self.add(1, needs_verifier=False)
        self.env["FAKE_WORKER_FILES"] = json.dumps({"tests/test_unit_1.py": "# sleeps 60\n"})
        self.plan(worker={"1": ["write_files"] * 3})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        old = self.first_feedback()
        fb = old["feedback"][-1]
        self.assertIn("unit tests (test_unit_1)", fb)
        self.assertIn("did not finish", fb)
        self.assertNotIn("failing", fb)
        self.assertEqual(old["round_log"][-1]["free"], "unfinished", old["round_log"])

    def test_a_unit_row_that_only_says_it_did_not_run_is_red(self):
        # D-126 re-review item 1: the run finished in time and the adapter did not mark the row
        # `finished: false`, so "did not run" is the worker's red, not a free round every round
        self.config(max_rounds=1)
        self.add(1, needs_verifier=False)
        self.env["FAKE_WORKER_FILES"] = json.dumps(
            {"tests/test_unit_1.py": '# did not run while ["tests/test_unit_1.py", "FA\\u0049L"]\n# FAIL\n'})
        self.plan(worker={"1": ["write_files", "fix_unit"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"], t["stuck"]["reason"]), ("stuck", 1, "rounds"), t["history"])
        old = self.first_feedback()
        self.assertIn("1 failing", old["feedback"][-1])
        self.assertIsNone(old["round_log"][-1]["free"], old["round_log"])

    PAD = 'LABEL = "Total amount"\n'

    def existing(self, test_text):
        os.makedirs(os.path.join(self.proj, "src"))
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "src", "pad.py"), "w") as fh:
            fh.write(self.PAD)
        with open(os.path.join(self.proj, "tests", "test_old_pad.py"), "w") as fh:
            fh.write(test_text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "pad and its old test")

    def run_pad(self, rounds=1):
        self.config(max_rounds=rounds)
        self.add(1)
        self.env["FAKE_WORKER_FILES"] = json.dumps({"src/pad.py": 'LABEL = "Sum"\n'})
        self.plan(worker={"1": ["write_files"] * rounds})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def test_a_slow_affected_run_keeps_the_merge_margin_and_the_ticket_merges(self):
        self.existing('# about "Total amount"\n# sleeps 60\n')
        self.config(issuer_timeout_seconds=30)
        t = self.run_pad()
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertLessEqual(self.limits("ids")[0], 30 - 7)
        ev = [h for h in t["history"] if h["event"] == "affected tests not counted"]
        self.assertEqual(ev[0]["ids"], ["test_old_pad"], t["history"])

    def test_a_timeout_error_raised_by_a_test_that_ran_in_time_is_red(self):
        self.existing('# about "Total amount"\n# raises timeout while ["src/pad.py", "Sum"]\n')
        t = self.run_pad()
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t["history"])
        self.assertIn("- test_old_pad: TimeoutError: the pad did not answer in 1s", t["feedback"][-1])
        self.assertEqual(self.runs(), [["test_old_pad"], ["test_old_pad"]])   # the branch, then the base

    def test_a_base_worktree_that_cannot_be_set_up_counts_nothing(self):
        self.existing('# expects ["src/pad.py", "Total amount"]\n')
        self.config(worktree_setup='case "$PWD" in */base-t1) exit 1;; esac')
        git(self.proj, "commit", "-qam", "setup fails in the base worktree")
        t = self.run_pad()
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t.get("feedback"))
        ev = [h for h in t["history"] if h["event"] == "affected tests not counted"]
        self.assertEqual(ev[0]["ids"], ["test_old_pad"], t["history"])
        self.assertIn("base worktree", ev[0]["why"])


class AffectedLandedCaseFiles(LoopCase):
    """T-c / R1 (the issuer's earlier net): an existing acceptance-case file of another ticket that
    names what this ticket changed runs that ticket's recorded case ids in the affected run, even
    when the project's `select` maps the case file only to guard modules (a downstream pool maps
    verify/*.py to test_load_time_clock / test_verify_api), so the stale case reaches the worker."""

    SELECT = ("import os, sys\n"
              "for p in sys.stdin.read().split():\n"
              "    name = os.path.basename(p)[:-3]\n"
              "    print('test_guard' if name.startswith('test_ticket_') else name)\n")

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids
        select = os.path.join(self.tmp, "select.py")
        with open(select, "w") as fh:
            fh.write(self.SELECT)
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["select"] = "python3 %s" % select
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        os.makedirs(os.path.join(self.proj, "src"))
        os.makedirs(os.path.join(self.proj, "tests"))
        files = {"src/pad.py": 'LABEL = "Total amount"\n',
                 "tests/test_guard.py": "# a guard over the case files; passes\n",
                 "tests/test_ticket_9.py": ('class T9Acceptance:\n'
                                            '    pass\n# expects ["src/pad.py", "Total amount"]\n')}
        for rel, text in files.items():
            with open(os.path.join(self.proj, rel), "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "pad and #9's landed acceptance case")
        self.add(9, state="landed", cases={"branch": "t/9-cases", "run": ["test_ticket_9"]})

    def runs(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def test_a_landed_case_file_naming_the_changed_string_sends_the_worker_back(self):
        self.config(max_rounds=2)
        self.add(1)
        self.env["FAKE_WORKER_FILES"] = json.dumps({"src/pad.py": 'LABEL = "Sum"\n'})
        self.plan(worker={"1": ["write_files"] * 2})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], (t.get("stuck") or {}).get("reason")), ("stuck", "rounds"),
                         (self.runs(), t["history"]))
        self.assertIn("- test_ticket_9: AssertionError: 'Total amount' not in src/pad.py", t["feedback"][-1])
        self.assertEqual(self.runs()[:2], [["test_guard", "test_ticket_9"], ["test_ticket_9"]])
        events = [h for h in t["history"] if h["event"] == "affected tests"]
        self.assertEqual(events[0]["ids"], ["test_guard", "test_ticket_9"], t["history"])

    def moved(self, loadable):
        """#9's cases were recorded under a module they have left since (#114); (ids, covered paths, events)."""
        self.pool.update(lambda tx: tx.put_ticket(dict(tx.data.tickets["9"], cases={
            "branch": "t/9-cases", "run": ["test_old.T9Acceptance"]})), "test: #9's old case id")
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        script = os.path.join(self.tmp, "loadable.py")
        with open(script, "w") as fh:
            fh.write(loadable)
        cfg["tests"]["loadable"] = "python3 %s" % script
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        import ticket_issuer
        from core.config import Config
        iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        iss.cfg, iss.wt, iss.id, iss.pool = Config(self.proj), self.proj, "1", self.pool
        iss.started_agents, iss.test_waited, iss.deadline = [], 0.0, time.time() + 600
        saved = []
        iss.save = lambda mutate, message: saved.append(mutate({"history": []})["history"][0])
        return iss.landed_case_ids(["tests/test_ticket_9.py"]) + (saved,)

    def test_a_moved_case_runs_under_the_id_it_has_now(self):
        ids, covered, saved = self.moved(
            "import json\nprint(json.dumps({'tests/test_ticket_9.py': "
            "['test_ticket_9.T9Acceptance', 'test_ticket_9.Helper', 'test_ticket_9.T8Acceptance']}))\n")
        self.assertEqual((ids, covered, saved), (["test_ticket_9.T9Acceptance"], ["tests/test_ticket_9.py"], []))

    def test_a_moved_case_nobody_can_name_is_left_to_select(self):
        self.assertEqual(self.moved("raise SystemExit(3)\n"), ([], [], []))
        ids, covered, saved = self.moved("raise SystemExit(1)\n")
        self.assertEqual((ids, covered), ([], []))
        self.assertEqual(saved[0]["event"], "loadable answer ignored")
        self.assertIn("the file is left to select", saved[0]["why"])

    def test_which_ids_are_of_another_file(self):
        from core import testrun
        for ident, other in (("test_a.T5Acceptance", False), ("verify.test_a.T5Acceptance.test_x", False),
                             ("test_a", False), ("test_a.Plain.test_x", False), ("tests/test_a.py::T5Acceptance", False),
                             ("test_a.py::T5Acceptance", False), ("T5Acceptance", False), ("the case T5Acceptance 1", False),
                             ("test_b.T5Acceptance", True), ("verify.test_b.T5Acceptance.test_x", True), ("test_b", True),
                             ("tests/test_b.py::T5Acceptance", True)):
            self.assertIs(testrun.of_other_file(ident, "tests/test_a.py"), other, ident)


class AffectedCaseFilesFirstAndFileNames(LoopCase):
    """L6b, the two gaps wave 1's T-c net left in the affected run, measured downstream: (A) an
    older ticket's case file was the first file the devloop.affected_tests cap skipped (#649), so
    files with a landed ticket's case mark are taken first and do not count against the cap; (B)
    the only tokens reaching the stale structural asserts were dropped as generic (#658), so the
    basenames of the non-test files the branch changed are text tokens too."""

    SELECT = AffectedLandedCaseFiles.SELECT

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids
        select = os.path.join(self.tmp, "select.py")
        with open(select, "w") as fh:
            fh.write(self.SELECT)
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["select"] = "python3 %s" % select
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        os.makedirs(os.path.join(self.proj, "src"))
        os.makedirs(os.path.join(self.proj, "tests"))

    def commit(self, files):
        for rel, text in files.items():
            with open(os.path.join(self.proj, rel), "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "fixture")

    def runs(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def sent_back(self, worker_files, message):
        self.config(max_rounds=2, affected_tests=1)
        self.add(1)
        self.env["FAKE_WORKER_FILES"] = json.dumps(worker_files)
        self.plan(worker={"1": ["write_files"] * 2})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], (t.get("stuck") or {}).get("reason")), ("stuck", "rounds"),
                         (self.runs(), t["history"]))
        self.assertIn(message, t["feedback"][-1])
        return t

    def test_a_landed_case_file_is_taken_before_the_cap(self):
        self.commit({"src/pad.py": 'LABEL = "Total amount"\n',
                     "tests/test_many.py": "# Total amount\n# Total amount\n# Total amount\n",
                     "tests/test_ticket_9.py": ('class T9Acceptance:\n'
                                                '    pass\n# expects ["src/pad.py", "Total amount"]\n')})
        self.add(9, state="landed", cases={"branch": "t/9-cases", "run": ["test_ticket_9"]})
        t = self.sent_back({"src/pad.py": 'LABEL = "Sum"\n'},
                           "- test_ticket_9: AssertionError: 'Total amount' not in src/pad.py")
        first = [h for h in t["history"] if h["event"] == "affected tests"][0]
        self.assertEqual(sorted(first["ids"]), ["test_guard", "test_many", "test_ticket_9"], t["history"])
        self.assertEqual(first["paths"], ["tests/test_ticket_9.py", "tests/test_many.py"])
        self.assertFalse([h for h in t["history"] if h["event"] == "affected tests skipped"], t["history"])

    def test_the_cap_still_skips_ordinary_files(self):
        self.commit({"src/pad.py": 'LABEL = "Total amount"\n',
                     "tests/test_many.py": "# Total amount\n# Total amount\n# Total amount\n",
                     "tests/test_more.py": "# Total amount\n# Total amount\n",
                     "tests/test_ticket_9.py": ('class T9Acceptance:\n'
                                                '    pass\n# expects ["src/pad.py", "Total amount"]\n')})
        self.add(9, state="landed", cases={"branch": "t/9-cases", "run": ["test_ticket_9"]})
        t = self.sent_back({"src/pad.py": 'LABEL = "Sum"\n'},
                           "- test_ticket_9: AssertionError: 'Total amount' not in src/pad.py")
        skipped = [h for h in t["history"] if h["event"] == "affected tests skipped"]
        self.assertEqual([(h["paths"], h["limit"]) for h in skipped][:1], [(["tests/test_more.py"], 1)],
                         t["history"])

    def test_a_test_naming_a_changed_file_runs(self):
        self.commit({"src/me-pool.js": "var lanes = 1;\n",
                     "tests/test_web.py": ('# reads src/me-pool.js\n'
                                           '# expects ["src/me-pool.js", "lanes = 1"]\n')})
        t = self.sent_back({"src/me-pool.js": "var lanes = 2;\n"},
                           "- test_web: AssertionError: 'lanes = 1' not in src/me-pool.js")
        first = [h for h in t["history"] if h["event"] == "affected tests"][0]
        self.assertEqual(first["ids"], ["test_web"], t["history"])
        self.assertIn("me-pool.js", first["tokens"])

    def test_a_file_name_too_many_tests_name_is_dropped(self):
        files = {"src/me-pool.js": "var lanes = 1;\n"}
        for n in range(21):
            files["tests/test_web_%02d.py" % n] = ('# reads src/me-pool.js\n'
                                                   '# expects ["src/me-pool.js", "lanes = 1"]\n')
        self.commit(files)
        self.config(max_rounds=2, affected_tests=1)
        self.add(1)
        self.env["FAKE_WORKER_FILES"] = json.dumps({"src/me-pool.js": "var lanes = 2;\n"})
        self.plan(worker={"1": ["write_files"] * 2})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        generic = [h for h in t["history"] if h["event"] == "affected tokens too generic"]
        # #94: `var lanes` is a JS binding token now, and as generic as the file name
        self.assertEqual([h["tokens"] for h in generic][:1], [["lanes", "me-pool.js"]], t["history"])
        self.assertFalse([h for h in t["history"] if h["event"] == "affected tests"], t["history"])



class CasesBeforeReview(LoopCase):
    """D-148 item 5 (「ok 走 Fable 的 Q3 方案」): per round the worker's change runs the ticket's
    cases first; a red run goes back to the worker with no reviewer run, a green one gets the
    reviewer once."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def reviewer_rounds(self, t):
        return [c.get("round") for c in t.get("cost") or [] if c.get("role") == "reviewer"]

    def test_a_red_case_run_starts_no_reviewer_and_a_green_one_exactly_one(self):
        self.add(1, complexity="complex")
        self.plan(worker={"1": ["wrong", "ok"]}, reviewer={"1": ["pass", "pass"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2), t.get("feedback"))
        self.assertEqual(self.reviewer_rounds(t), [2], t.get("cost"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "runs", "1", "r1-reviewer")))

    def test_a_reviewer_rejection_reruns_cases_and_review(self):
        self.add(1, complexity="complex")
        self.plan(reviewer={"1": ["fail", "pass"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2))
        self.assertEqual(self.reviewer_rounds(t), [1, 2], t.get("cost"))
        self.assertEqual([h.get("round") for h in t["history"] if h["event"] == "feedback"], [1])


class BlockedWorkerKeepsCases(LoopCase):
    """F-18b: a blocked worker's Stuck keeps the cases a finished verifier handed in (they pass the
    red check), so the next run starts no verifier. U5: the Stuck write keeps the round's cost rows."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def test_blocked_worker_keeps_the_verifiers_cases_and_the_next_run_starts_no_verifier(self):
        self.add(1)
        self.plan(worker={"1": ["blocked", "ok"]})
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "decision"))
        self.assertEqual((t.get("cases") or {}).get("branch"), "t/1-cases", t.get("history"))
        self.assertTrue((t.get("cases") or {}).get("run"), t.get("cases"))
        res = self.run_py("tickets.py", "ready", "--by", "user", "1", "--why", "retry")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "landed", t.get("feedback"))
        self.assertEqual(sorted(c.get("round") for c in t.get("cost") or [] if c.get("role") == "verifier"),
                         [1], t.get("cost"))

    def test_a_mid_round_stuck_keeps_the_rounds_cost_rows(self):
        self.add(1)
        self.plan(worker={"1": ["blocked"]})
        self.controller()
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "stuck")
        self.assertEqual(sorted((c.get("role"), c.get("round")) for c in t.get("cost") or []),
                         [("verifier", 1), ("worker", 1)], t.get("cost"))


class KeepBlockedCasesUnits(unittest.TestCase):
    """F-18b: Issuer.keep_blocked_cases saves only valid cases of a round no revision changed."""

    def issuer(self, t):
        import ticket_issuer
        iss = object.__new__(ticket_issuer.Issuer)
        iss.id, iss.cases_branch = "9", "t/9-cases"
        iss.ticket = lambda: t
        iss.save = mock.Mock()
        iss.cases_problem = mock.Mock(return_value=None)
        iss.red_check = mock.Mock(return_value=None)
        return iss

    def hand(self, kind="cases"):
        return mock.Mock(kind=kind, result={"run": ["c1"]}, problem=mock.Mock(return_value=None))

    def test_valid_cases_are_saved(self):
        iss = self.issuer({"history": [{"event": "round start"}]})
        iss.keep_blocked_cases(self.hand())
        iss.red_check.assert_called_once_with(["c1"])
        iss.save.assert_called_once()

    def test_a_cases_wrong_revision_keeps_nothing(self):
        iss = self.issuer({"history": [{"event": "round start"}, {"event": "revised", "cases_wrong": True}]})
        iss.keep_blocked_cases(self.hand())
        iss.red_check.assert_not_called()
        iss.save.assert_not_called()

    def test_no_verifier_a_revise_hand_in_or_a_red_check_failure_keeps_nothing(self):
        import ticket_issuer
        iss = self.issuer({"history": []})
        iss.keep_blocked_cases(None)
        iss.keep_blocked_cases(self.hand("revise"))
        iss.red_check.return_value = "these cases already pass"
        iss.keep_blocked_cases(self.hand())
        iss.red_check.side_effect = ticket_issuer.Stuck("env", "no tests")
        iss.keep_blocked_cases(self.hand())
        iss.save.assert_not_called()


class HandoffWantedPeeks(unittest.TestCase):
    """U1: handoff_wanted reads the ticket through pool.peek (BUSY while a write holds the lock)."""

    def issuer(self, peeked):
        import ticket_issuer
        iss = object.__new__(ticket_issuer.Issuer)
        iss.id = "9"
        iss.pool = mock.Mock(path="/nowhere")
        iss.pool.peek.return_value = peeked
        return iss

    def test_reads_through_peek(self):
        iss = self.issuer({"handoff": {"reason": "r"}})
        self.assertEqual(iss.handoff_wanted(), {"reason": "r"})
        iss.pool.peek.assert_called_once_with(os.path.join("tickets", "9.json"))

    def test_busy_counts_as_none(self):
        self.assertIsNone(self.issuer(pool_mod.BUSY).handoff_wanted())


class WorkerTestsChangedRecorded(LoopCase):
    """F-14b (D-110 #1 「要申報」): a worker's declared tests_changed is one event of its round."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]

    def test_the_declaration_is_an_event(self):
        self.add(1)
        self.plan(worker={"1": ["tests_declared"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        ev = [h for h in t["history"] if h["event"] == "worker changed existing tests"]
        self.assertEqual(len(ev), 1, t["history"])
        self.assertEqual(ev[0]["round"], 1)
        self.assertEqual(ev[0]["tests"], [{"test": "tests.test_old.TOld", "why": "asserted the old value"}])


if __name__ == "__main__":
    unittest.main()
