"""the opener (ticket_creator): cost rows, limits in its prompt, required fields"""

import calendar
import contextlib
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


class OpenerCostRows(LoopCase):
    """ticket_creator.split, board.run_count / cost_rows and the opener's cost rows (implementer's unit cases)."""

    ROW = {"role": "creator", "model": "m", "run_dir": "/r/a1", "input_tokens": 1001, "output_tokens": 300,
           "cache_read_tokens": 5000, "cache_write_tokens": None, "usd": 0.9, "seconds": 3, "session_id": "s1"}

    def setUp(self):
        super().setUp()
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(k, None)

    def test_split_gives_the_remainder_to_the_lowest_id_and_keeps_nulls(self):
        import ticket_creator
        a, b, c = ticket_creator.split(self.ROW, ["10", "9", "11"])
        self.assertEqual([r["input_tokens"] for r in (a, b, c)], [335, 333, 333])
        self.assertEqual([r["output_tokens"] for r in (a, b, c)], [100, 100, 100])
        self.assertEqual([r["cache_write_tokens"] for r in (a, b, c)], [None] * 3)
        self.assertAlmostEqual(a["usd"], 0.3, delta=1e-9)
        self.assertAlmostEqual(c["seconds"], 1.0, delta=1e-9)
        self.assertEqual(a["split_over"], ["9", "10", "11"])
        self.assertEqual(a["session_id"], "s1")
        self.assertNotIn("split_over", self.ROW)

    def test_run_count_counts_a_split_run_once(self):
        import board
        import ticket_creator
        shares = ticket_creator.split(self.ROW, ["1", "2"])
        other = dict(self.ROW, run_dir="/r/a2")
        self.assertEqual(board.run_count(shares + ticket_creator.split(other, ["1", "2"]) + [self.ROW, self.ROW]), 4)
        self.assertEqual(board.run_count([]), 0)

    def test_cost_rows_reads_inbox_pages(self):
        import board
        self.pool.report("decision", "request", "q", cost=[self.ROW, "junk"])
        self.assertEqual([r["input_tokens"] for r in board.cost_rows(self.snap())], [1001])

    def test_request_rows_go_on_the_opened_tickets_and_question_page(self):
        self.plan(creator={"-": ["tickets"]})
        res = self.run_py("ticket_creator.py", "--request", "two things")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        rows = [snap.ticket(i)["cost"] for i in ("1", "2")]
        self.assertEqual([len(r) for r in rows], [1, 1])
        self.assertEqual(rows[0][0]["split_over"], ["1", "2"])
        self.assertEqual(rows[0][0]["run_dir"], rows[1][0]["run_dir"])
        self.plan(creator={"-": ["question"]})
        res = self.run_py("ticket_creator.py", "--request", "which")
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        page = [p for p in self.snap().inbox.values() if p.get("kind") == "decision"][0]
        self.assertEqual([(r["role"], "split_over" in r) for r in page["cost"]], [("creator", False)])

    def test_revise_appends_one_row_even_without_a_hand_in(self):
        self.add(1)
        self.plan(creator={"1": ["nothing"]})
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "worker", "--reason", "x")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        cost = self.snap().ticket("1")["cost"]
        self.assertEqual([(r["role"], r["outcome"]) for r in cost], [("creator", "no hand-in")])
        self.assertFalse(any(p.get("cost") for p in self.snap().inbox.values()))

    def test_the_revising_opener_runs_at_revise_effort(self):
        """The revise runs the creator chain at devloop.revise_effort (default medium); the opener of
        a request keeps the chain's own effort; revise_effort null keeps it for a revise too."""
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        creator = [BARE_AGENT + ["--model", "fake", "--effort", "xhigh"]]
        self.config(agents=dict(ag, creator=creator))
        self.add(1)
        self.plan(creator={"1": ["nothing"], "-": ["tickets"]})
        self.run_py("ticket_creator.py", "--revise", "1", "--from", "worker", "--reason", "x")
        self.assertEqual([r["effort"] for r in self.snap().ticket("1")["cost"]], ["medium"])
        res = self.run_py("ticket_creator.py", "--request", "two things")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual([r["effort"] for r in self.snap().ticket("2")["cost"]], ["xhigh"])
        self.config(agents=dict(ag, creator=creator), revise_effort=None)
        self.run_py("ticket_creator.py", "--revise", "1", "--from", "worker", "--reason", "x")
        self.assertEqual([r["effort"] for r in self.snap().ticket("1")["cost"]], ["medium", "xhigh"])
        from core import osx
        from core.config import Config
        self.config(revise_effort="huge")
        with self.assertRaisesRegex(osx.OSFailure, "devloop.revise_effort must be null or one of low"):
            Config(self.proj)

    def test_refused_revise_and_retry_add_no_row(self):
        self.add(1, state="merged")
        self.add(2, state="stuck")
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "worker", "--reason", "x")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        res = self.run_py("ticket_creator.py", "--revise", "2", "--from", "user", "--decision", "retry",
                          "--reason", "again")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertEqual([snap.ticket(i).get("cost") for i in ("1", "2")], [None, None])

class OpenerCodeMap(LoopCase):
    """D-115: the opener and the revising opener get a code map of the project checkout in their run dir."""

    LINE = ("Code map (one line per file, generated from this tree right before this run; use it to pick "
            "which files to open, then Grep/Read those files; never edit it): ")

    def setUp(self):
        super().setUp()
        for k in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(k, None)
        with open(os.path.join(self.proj, "app.py"), "w") as fh:
            fh.write('"""The app."""\n\n\ndef hello(name):\n    """Say hello."""\n')
        git(self.proj, "add", "app.py")
        git(self.proj, "commit", "-q", "-m", "app")

    def assert_map(self, run_dir):
        path = os.path.join(run_dir, "code-map.md")
        with open(path) as fh:
            self.assertIn("\napp.py - The app.\n", fh.read())
        with open(os.path.join(run_dir, "prompt.md")) as fh:
            prompt = fh.read()
        self.assertEqual(prompt.count(self.LINE), 1, prompt)
        self.assertIn(self.LINE + path + "\n", prompt)

    def test_the_opener_gets_the_map(self):
        self.plan(creator={"-": ["tickets"]})
        res = self.run_py("ticket_creator.py", "--request", "two things")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        runs = glob.glob(os.path.join(self.tmp, "wt", "runs", "creator", "*-a1"))
        self.assertEqual(len(runs), 1, runs)
        self.assert_map(runs[0])

    def test_the_revising_opener_gets_the_map_once(self):
        self.add(1)
        self.plan(creator={"1": ["nothing"]})
        self.run_py("ticket_creator.py", "--revise", "1", "--from", "worker", "--reason", "x")
        runs = glob.glob(os.path.join(self.tmp, "wt", "runs", "1", "revise-*"))
        self.assertEqual(len(runs), 1, runs)
        self.assert_map(runs[0])


class ThrownOutCasesUserRevise(LoopCase):
    """Review item 21: a user revision with cases_wrong drops t/<N>-cases and the verifier's clone
    (kept under refs/devloop/dropped/t<N>-cases-thrown-<n>), so the next verifier starts afresh."""

    def test_cases_branch_and_clone_go(self):
        from core import worktrees
        from core.config import Config
        from core.gitx import Git
        cfg = Config(self.proj)
        clone = os.path.join(cfg.worktree_root, "t1-cases")
        worktrees.cases_clone(cfg, Git(self.proj), clone, "t/1-cases", start="main")
        with open(os.path.join(clone, "case.txt"), "w") as fh:
            fh.write("old case\n")
        git(clone, "add", "-A")
        git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "old cases")
        made = git(clone, "rev-parse", "HEAD")
        self.add(1, state="stuck", cases={"branch": "t/1-cases", "run": ["case_1"]})
        self.plan(creator={"1": ["revised"]})
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--reason", "drop item 2")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["cases"]), ("ready", None))
        self.assertFalse(os.path.exists(clone))
        self.assertEqual(git(self.proj, "branch", "--list", "t/1-cases"), "")
        self.assertEqual(git(self.proj, "rev-parse", "refs/devloop/dropped/t1-cases-thrown-1"), made)

    def test_a_revision_that_keeps_the_cases_keeps_the_branch(self):
        git(self.proj, "branch", "t/1-cases", "main")
        self.add(1, state="stuck", cases={"branch": "t/1-cases", "run": ["case_1"]})
        self.plan(creator={"1": ["revised_kept_cases"]})
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--reason", "x")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(git(self.proj, "branch", "--list", "t/1-cases").strip(), "t/1-cases")


class T103Acceptance(LoopCase):
    """#103: an out-of-quota opener makes one attempt, exits 1, and its one page and stdout say out of
    quota, the CLI's excerpt and the reset time (verifier's acceptance cases 1-5)."""

    HEAD = "the opener is out of quota; nothing was opened:\n"
    LATER = ("the reset time could not be read from the message: send the request again once the limit "
             "has reset, with `actl new --request`")

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k)

    def open_out_of_quota(self, quota_text):
        self.plan(creator={"*": ["quota"]})
        self.env["FAKE_QUOTA_TEXT"] = quota_text
        res = self.run_py("ticket_creator.py", "--request", "x", timeout=120)
        counter = os.path.join(os.path.dirname(self.plan_path), "count-creator--")
        with open(counter) as fh:
            runs = int(fh.read())
        folders = sorted(glob.glob(os.path.join(self.tmp, "wt", "runs", "creator", "*")))
        pages_ = [row for row in self.snap().inbox.values()]
        return res, runs, folders, pages_

    def excerpt(self, folders):
        from core import agents
        self.assertTrue(hasattr(agents, "_excerpt") and hasattr(agents, "_log_tail"))
        text, _ = agents._log_tail(os.path.join(folders[0], "agent-1.log"))
        return agents._excerpt(text)

    def check(self, quota_text, when, must_contain):
        res, runs, folders, pages_ = self.open_out_of_quota(quota_text)
        out = res.stdout + res.stderr
        # acceptance 1: one attempt in total, exit 1
        self.assertEqual(runs, 1, out)
        self.assertEqual(len(folders), 1, folders)
        self.assertEqual(res.returncode, 1, out)
        # acceptance 2: exactly one page, decision/request, request + cost rows, one 'ack' option
        self.assertEqual(len(pages_), 1, pages_)
        page = pages_[0]
        self.assertEqual((page.get("kind"), page.get("ref")), ("decision", "request"))
        self.assertEqual(page.get("request"), "x")
        self.assertEqual([(r.get("role"), r.get("outcome")) for r in page.get("cost") or []],
                         [("creator", "out of quota")])
        self.assertEqual([o.get("action") for o in page.get("options") or []], ["ack"])
        expected = self.HEAD + self.excerpt(folders) + "\n" + when
        self.assertEqual(page.get("text"), expected)
        for piece in must_contain:
            self.assertIn(piece, page.get("text"))
        # acceptance 3: the same text on stdout
        self.assertIn(expected, res.stdout)
        for piece in must_contain:
            self.assertIn(piece, res.stdout)

    def test_epoch_message_gives_one_attempt_and_the_reset_time(self):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1900000000))
        self.assertEqual(stamp, "2030-03-17T17:46:40Z")
        when = ("the limit resets at %s: send the request again after that time with `actl new --request`"
                % stamp)
        self.check("Claude AI usage limit reached|1900000000", when,
                   ["out of quota", "Claude AI usage limit reached|1900000000", stamp])

    def test_unreadable_reset_says_it_could_not_be_read(self):
        self.check("Error: usage limit reached", self.LATER,
                   ["out of quota", "the reset time could not be read"])

    def test_long_request_is_cut_to_2000_characters(self):
        self.plan(creator={"*": ["quota"]})
        self.env["FAKE_QUOTA_TEXT"] = "Error: usage limit reached"
        request = "".join(chr(97 + i % 26) for i in range(2500))
        res = self.run_py("ticket_creator.py", "--request", request, timeout=120)
        pages_ = list(self.snap().inbox.values())
        self.assertEqual(len(pages_), 1, pages_)
        self.assertIn("out of quota", pages_[0].get("text", ""), res.stdout + res.stderr)
        self.assertEqual(pages_[0].get("request"), request[:2000])


class T220Acceptance(LoopCase):
    """#220: an opener whose whole chain ran out of quota names the earliest reset among its commands,
    from the other commands' cooldown records too (verifier's acceptance cases 1, 2, 3 and 6). Expected
    texts and stamps are the ticket's: 2030-03-17T17:47:40Z = 1900000060, 2030-03-17T17:46:40Z = 1900000000."""

    HEAD = "the opener is out of quota; nothing was opened:\n"
    UNREADABLE = "Error: usage limit reached"
    EPOCH_A = "Claude AI usage limit reached|1900000000"
    EPOCH_B = "Claude AI usage limit reached|1900007200"

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.marker = os.path.join(self.tmp, "m1-ran")

    @staticmethod
    def _when(stamp):
        return "the limit resets at %s: send the request again after that time with `actl new --request`" % stamp

    def _member(self, name, text, touch=False):
        path = os.path.join(self.bin, name)
        body = "#!/bin/sh\n"
        if touch:
            body += "touch '%s'\n" % self.marker
        body += "cat > /dev/null\necho '%s'\nexit 1\n" % text
        with open(path, "w") as fh:
            fh.write(body)
        os.chmod(path, 0o755)
        return path

    def _chain(self, creator):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, creator=creator))

    def _open(self, expected_text):
        res = self.run_py("ticket_creator.py", "--request", "x", timeout=120)
        out = res.stdout + res.stderr
        self.assertEqual(res.returncode, 1, out)
        pages_ = list(self.snap().inbox.values())
        self.assertEqual(len(pages_), 1, pages_)
        page = pages_[0]
        self.assertEqual((page.get("kind"), page.get("ref")), ("decision", "request"))
        self.assertEqual(page.get("text"), expected_text)
        self.assertIn(expected_text, res.stdout)
        return res

    def test_item1_unreadable_last_message_names_the_other_members_recorded_reset(self):
        m1 = self._member("m1", self.EPOCH_A)
        m2 = self._member("m2", self.UNREADABLE)
        self._chain([[m1], [m2]])
        self._open(self.HEAD + self.UNREADABLE + "\n" + self._when("2030-03-17T17:47:40Z"))

    def test_item2_the_earlier_reset_wins_over_the_last_messages_later_one(self):
        m1 = self._member("m1", self.EPOCH_A)
        m2 = self._member("m2", self.EPOCH_B)
        self._chain([[m1], [m2]])
        self._open(self.HEAD + self.EPOCH_B + "\n" + self._when("2030-03-17T17:47:40Z"))

    def test_item3_a_tier_member_already_cooling_names_its_until(self):
        m1 = self._member("m1", self.EPOCH_A, touch=True)
        m2 = self._member("m2", self.UNREADABLE)
        self._chain([{"rotate": [[m1], [m2]]}])
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        osx.write_json(self.env["KEEPDAG_COOLDOWN_FILE"], {"version": 1, "commands": {
            # the key is the program plus its --model, which the harness fills as "m1" (D-113)
            "m1 m1": {"state": "quota", "until": "2030-03-17T17:46:40Z", "since": now, "text": "m1 said",
                   "project": "p", "role": "creator"}}})
        self._open(self.HEAD + self.UNREADABLE + "\n" + self._when("2030-03-17T17:46:40Z"))
        self.assertFalse(os.path.exists(self.marker), "m1 ran although it was cooling")


class T59Acceptance(LoopCase):
    """#59: every opener run leaves a cost row - split over the tickets it opened, on the revised
    ticket, or unsplit on the decision page of a request that opened none. Expected numbers come
    from the usage line of acceptance 2 (input 1001, output 300, cache read 5000, cache write 7,
    usd 0.9), not from the code."""

    USAGE = ('{"type": "result", "usage": {"input_tokens": 1001, "output_tokens": 300, '
             '"cache_read_input_tokens": 5000, "cache_creation_input_tokens": 7}, '
             '"total_cost_usd": 0.9, "session_id": "s1"}')
    FIELDS = ("role", "model", "effort", "command", "round", "seconds", "at", "outcome", "run_dir",
              "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "usd", "session_id")

    def setUp(self):
        super().setUp()
        for name in ("DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_SLOT"):
            self.env.pop(name, None)
            os.environ.pop(name, None)     # restored by GitIsolatedCase's patch.dict
        self.creator("exec python3 %s" % os.path.join(HERE, "fake_agent.py"))

    # ------------------------------------------------------------ helpers

    def creator(self, then):
        """The creator command: print the usage line into the run's log, then `then`."""
        self.config(agents=dict({r: AGENT for r in ROLES},
                                creator=["sh", "-c", "echo '%s'; %s" % (self.USAGE, then)]))

    def request(self, want_rc):
        res = self.run_py("ticket_creator.py", "--request", "build two things")
        self.assertEqual(res.returncode, want_rc, res.stdout + res.stderr)
        return res

    def creator_rows(self, ident):
        t = self.snap().tickets.get(str(ident)) or {}
        return [r for r in t.get("cost") or [] if isinstance(r, dict) and r.get("role") == "creator"]

    def request_page(self):
        pages = [p for p in self.snap().inbox.values() if p.get("ref") == "request" and p.get("kind") == "decision"]
        self.assertEqual(len(pages), 1, pages)
        return pages[0]

    def tokens_tab(self):
        import board
        from core.config import Config
        return board.render(Config(self.proj), self.snap(), query={"tab": "tokens"}, now=time.time())

    def section(self, page, heading):
        start = page.find("<h2>%s</h2>" % heading)
        self.assertNotEqual(start, -1, heading)
        return page[start:page.find("</section>", start)]

    def assert_share(self, row, inp, out, read, write):
        self.assertEqual((row.get("input_tokens"), row.get("output_tokens"), row.get("cache_read_tokens"),
                          row.get("cache_write_tokens")), (inp, out, read, write), row)
        self.assertIsInstance(row.get("usd"), (int, float), row)
        self.assertAlmostEqual(row.get("usd"), 0.45, delta=1e-9)

    # ------------------------------------------------------------ acceptance 1 and 2

    def test_an_opening_run_leaves_one_row_with_the_agent_fields_and_split_over_on_each_ticket(self):
        self.request(0)
        self.assertEqual(sorted(self.snap().tickets), ["1", "2"])
        for ident in ("1", "2"):
            rows = self.creator_rows(ident)
            self.assertEqual(len(rows), 1, "#%s: one creator row per opener run" % ident)
            missing = [f for f in self.FIELDS + ("split_over",) if f not in rows[0]]
            self.assertEqual(missing, [], rows[0])
            self.assertEqual(rows[0]["split_over"], ["1", "2"])

    def test_an_opening_run_is_split_over_the_tickets_it_opened(self):
        self.request(0)
        one, two = self.creator_rows(1), self.creator_rows(2)
        self.assertEqual((len(one), len(two)), (1, 1))
        one, two = one[0], two[0]
        self.assert_share(one, 501, 150, 2500, 4)
        self.assert_share(two, 500, 150, 2500, 3)
        self.assertEqual((one.get("split_over"), two.get("split_over")), (["1", "2"], ["1", "2"]))
        self.assertEqual((one.get("model"), one.get("session_id")), ("sh", "s1"))
        self.assertIsInstance(one.get("seconds"), (int, float))
        self.assertAlmostEqual(one["seconds"], two.get("seconds"), delta=1e-9)   # value / N on both
        for f in ("role", "model", "effort", "command", "round", "at", "outcome", "run_dir", "session_id"):
            self.assertEqual(one.get(f), two.get(f), "%s is copied" % f)

    # ------------------------------------------------------------ acceptance 3

    def test_a_failed_first_attempt_is_split_too(self):
        self.plan(creator={"-": ["bad", "tickets"]})
        self.request(0)
        self.assertEqual(sorted(self.snap().tickets), ["1", "2"])
        for ident, share in (("1", (501, 150, 2500, 4)), ("2", (500, 150, 2500, 3))):
            rows = self.creator_rows(ident)
            self.assertEqual(len(rows), 2, "#%s: one row per opener run" % ident)
            self.assertEqual(len({r.get("run_dir") for r in rows}), 2, rows)
            for r in rows:
                self.assertEqual(r.get("split_over"), ["1", "2"])
                self.assert_share(r, *share)

    # ------------------------------------------------------------ acceptance 4

    def no_ticket_request(self, action, rc, runs):
        self.plan(creator={"-": [action]})
        self.request(rc)
        self.assertEqual(self.snap().tickets, {})
        page = self.request_page()
        rows = [r for r in page.get("cost") or [] if isinstance(r, dict)]
        self.assertEqual(len(rows), runs, page)
        self.assertEqual(len({r.get("run_dir") for r in rows}), runs, "one row per opener run")
        for r in rows:
            self.assertEqual(r.get("role"), "creator")
            self.assertNotIn("split_over", r)
            self.assertEqual((r.get("input_tokens"), r.get("output_tokens"), r.get("cache_read_tokens"),
                              r.get("cache_write_tokens"), r.get("usd")), (1001, 300, 5000, 7, 0.9))

    def test_a_question_request_keeps_its_row_on_the_decision_page(self):
        self.no_ticket_request("question", 3, 1)

    def test_a_rejected_request_keeps_its_row_on_the_decision_page(self):
        self.no_ticket_request("rejected", 3, 1)

    def test_a_request_invalid_twice_keeps_both_rows_on_the_decision_page(self):
        self.no_ticket_request("bad", 1, 2)

    # ------------------------------------------------------------ acceptance 5

    UNCHANGED = "cat >/dev/null; printf '{\"kind\": \"unchanged\", \"note\": \"n\"}' > \"$DEVLOOP_RESULT\""

    def revise_once(self, source, action, command=None):
        """One --revise of #1 that starts the opener; #1 must then hold exactly one unsplit creator row."""
        self.add(1, state="stuck" if source == "user" else "ready")
        self.plan(creator={"1": [action]})
        if command:
            self.creator(command)
        args = ["--revise", "1", "--from", source, "--reason", "x"]
        if source == "user":
            args += ["--decision", "revise"]
        res = self.run_py("ticket_creator.py", *args)
        rows = self.creator_rows(1)
        self.assertEqual(len(rows), 1, res.stdout + res.stderr)
        self.assertNotIn("split_over", rows[0])
        self.assertEqual(rows[0].get("input_tokens"), 1001)
        return rows[0]

    def test_a_worker_revise_that_revises_leaves_one_row(self):
        self.revise_once("worker", "revised")

    def test_a_user_revise_that_revises_leaves_one_row(self):
        self.revise_once("user", "revised")

    def test_a_worker_revise_that_leaves_the_ticket_unchanged_leaves_one_row(self):
        self.revise_once("worker", "unchanged", self.UNCHANGED)

    def test_a_user_revise_that_leaves_the_ticket_unchanged_leaves_one_row(self):
        self.revise_once("user", "unchanged", self.UNCHANGED)

    def test_a_revise_that_asks_a_question_leaves_one_row(self):
        self.revise_once("worker", "question")

    def test_a_revise_that_is_rejected_leaves_one_row(self):
        self.revise_once("worker", "rejected")

    def test_a_worker_revise_without_a_hand_in_leaves_one_no_hand_in_row(self):
        self.assertEqual(self.revise_once("worker", "nothing").get("outcome"), "no hand-in")

    def test_a_user_revise_without_a_hand_in_leaves_one_no_hand_in_row(self):
        self.assertEqual(self.revise_once("user", "nothing").get("outcome"), "no hand-in")

    # ------------------------------------------------------------ acceptance 7, 8, 9

    def test_a_question_runs_row_on_its_page_reaches_the_token_tab(self):
        import board
        self.plan(creator={"-": ["question"]})
        self.request(3)
        rows = [r for r in board.cost_rows(self.snap()) if r.get("role") == "creator"]
        self.assertEqual(len(rows), 1, "cost_rows returns the page's row")
        self.assertIn("<td>creator</td>", self.section(self.tokens_tab(), "依角色"))

    def test_the_token_tab_counts_one_split_opening_run_once(self):
        self.request(0)
        now = osx.now()
        self.add(9, cost=[{"role": "worker", "model": "m", "at": now, "run_dir": "same", "input_tokens": 1},
                          {"role": "worker", "model": "m", "at": now, "run_dir": "same", "input_tokens": 1}])
        page = self.tokens_tab()
        self.assertIn('<tr><td>creator</td><td class="n">1</td>', page)
        self.assertIn('<tr><td>sh</td><td class="n">1</td>', self.section(page, "依模型"))
        self.assertIn('<tr><td>worker</td><td class="n">2</td>', page, "rows without split_over count as before")
        self.assertIn('<tr><td class="n">3</td>', self.section(page, "近 30 天"))
        today = time.strftime("%Y-%m-%d", time.localtime())
        self.assertIn('<tr><td>%s</td><td class="n">3</td>' % today, self.section(page, "每天"))

    def test_the_token_tab_drops_the_no_cost_rows_caveat(self):
        self.assertNotIn("不記 cost 列", self.tokens_tab())


class RequiredFields(LoopCase):
    def test_a_project_field_the_opener_left_out_is_rejected(self):
        self.config(required_fields={"vision": "which VISION metric this improves"})
        res = self.run_py("ticket_creator.py", "--request", "x")
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertEqual(self.snap().tickets, {})
        page = list(self.snap().inbox.values())[0]["text"]
        self.assertIn('"vision" is required by this project', page)


class UpdatesTestsField(unittest.TestCase):
    """Issue #58: a ticket's optional `updates_tests` - the old tests its acceptance redefines - is a
    list of objects with a non-empty path and acceptance; the opener path checks and writes it."""

    def setUp(self):
        import ticket_creator
        self.tc = ticket_creator
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.snap = Pool(os.path.join(tmp, "pool"), remote=None).init().snapshot()

    def hand_in(self, value):
        t = {"key": "new-1", "title": "t", "objective": "o", "acceptance": ["the keypad has 19 keys"],
             "needs_verifier": True, "complexity": "simple", "token_estimate": 1000, "updates_tests": value}
        return {"kind": "tickets", "tickets": [t], "dag": {"new-1": {"depends_on": [], "group": "new-g1"}}}

    def problems(self, value):
        return [p for p in self.tc.check_new(self.hand_in(value), self.snap) if "updates_tests" in p]

    def test_good_shapes_pass(self):
        for value in ([], [{"path": "tests/test_keypad.py", "acceptance": "the keypad has 19 keys"}],
                      [{"path": "tests/test_keypad.py::Keypad::test_count", "acceptance": "the keypad has 19 keys",
                        "old": "17 keys"}]):
            self.assertEqual(self.tc.check_new(self.hand_in(value), self.snap), [], value)
        no_field = self.hand_in([])
        del no_field["tickets"][0]["updates_tests"]
        self.assertEqual(self.tc.check_new(no_field, self.snap), [])

    def test_bad_shapes_are_refused(self):
        for value in ("tests/test_keypad.py", {"path": "x"}, ["tests/test_keypad.py"],
                      [{"path": "", "acceptance": "the keypad has 19 keys"}],
                      [{"path": "tests/test_keypad.py"}],
                      [{"path": "tests/test_keypad.py", "acceptance": "  "}],
                      [{"path": "tests/test_keypad.py", "acceptance": "x", "old": 17}]):
            self.assertTrue(self.problems(value), value)

    def test_the_field_is_written_and_revised_only_in_a_good_shape(self):
        self.assertIn("updates_tests", self.tc.EDITABLE)
        cfg = mock.Mock(required_fields={})
        good = [{"path": "tests/test_keypad.py", "acceptance": "the keypad has 19 keys"}]
        self.assertEqual(self.tc.revised_changes(cfg, {"ticket": {"updates_tests": good}}), {"updates_tests": good})
        self.assertEqual(self.tc.revised_changes(cfg, {"ticket": {"updates_tests": [{"path": "x"}], "notes": "n"}}),
                         {"notes": "n"})


class T154Acceptance(LoopCase):
    """#154: the opener's prompt lists the project's hard_block, and a ticket whose outline, test_plan
    or acceptance matches a pattern is refused unless hard_block_approval says why. Expected strings
    come from the ticket's acceptance text; the fixture uses zz_ words only."""

    HEAD = "## Merge stop (hard_block)"
    SENTENCE = ("A ticket whose own change touches one of these stops before merging and waits for the "
                "user's ruling.")
    LINE = ('tickets[0]: "test_plan" matches hard_block pattern `zz_forbidden`: a change that does this '
            'stops before merge for the user; avoid it, or say in "hard_block_approval" why this ticket '
            "needs the user's approval at merge")
    APPROVAL = "it must call zz_forbidden to stop its child"

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        self.hard_block({"paths": ["docs/X.md", "keep/"], "dirs": ["elsewhere/"],
                         "patterns": ["zz_forbidden", "zz_other\\("]})

    # ------------------------------------------------------------ helpers

    def hard_block(self, hb):
        """Rewrite the top-level hard_block of the harness's config (None drops the key)."""
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        if hb is None:
            cfg.pop("hard_block", None)
        else:
            cfg["hard_block"] = hb
        with open(path, "w") as fh:
            json.dump(cfg, fh)

    def request(self, rc):
        res = self.run_py("ticket_creator.py", "--request", "x")
        self.assertEqual(res.returncode, rc, res.stdout + res.stderr)
        return res

    def prompts(self, suffix="*"):
        return sorted(glob.glob(os.path.join(self.tmp, "wt", "runs", "creator", "*-a%s" % suffix, "prompt.md")))

    def newest_prompt(self):
        paths = self.prompts()
        self.assertTrue(paths, "no opener prompt written")
        with open(paths[-1]) as fh:
            return fh.read()

    def section(self, prompt):
        lines = prompt.splitlines()
        self.assertIn(self.HEAD, lines, "no '%s' heading" % self.HEAD)
        start = lines.index(self.HEAD)
        end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
        return lines[start + 1:end]

    def pages(self, kind):
        return [p for p in self.snap().inbox.values() if p.get("kind") == kind]

    # ------------------------------------------------------------ acceptance 1

    def test_section_sits_between_required_fields_and_time_limits_and_lists_the_entries(self):
        self.request(0)
        prompt = self.newest_prompt()
        heads = [l for l in prompt.splitlines() if l.startswith("## ")]
        self.assertIn(self.HEAD, heads, heads)
        k = heads.index(self.HEAD)
        self.assertEqual(heads[k - 1], "## Fields this project requires", heads)
        self.assertEqual(heads[k + 1], "## Time limits", heads)
        body = "\n".join(self.section(prompt))
        self.assertIn(self.SENTENCE, body)
        for entry in ("`docs/X.md`", "`keep/`", "`zz_forbidden`", "`zz_other\\(`"):
            self.assertIn(entry, body)
        self.assertIn("hard_block_approval", body)
        self.assertNotIn("elsewhere/", body, "hard_block.dirs is not listed")

    # ------------------------------------------------------------ acceptance 2

    def test_no_paths_and_no_patterns_says_the_project_has_none(self):
        for hb in ({"paths": [], "dirs": ["elsewhere/"], "patterns": []}, {}, None):
            with self.subTest(hard_block=hb):
                shutil.rmtree(os.path.join(self.tmp, "wt", "runs"), ignore_errors=True)
                self.hard_block(hb)
                self.request(0)
                body = [l for l in self.section(self.newest_prompt()) if l.strip()]
                self.assertTrue(body, "the section is empty")
                self.assertEqual(body[0], "This project has no hard_block.")

    # ------------------------------------------------------------ acceptance 3 and 4

    def test_a_matching_test_plan_handed_in_twice_opens_nothing_and_the_page_lists_the_line(self):
        self.plan(creator={"-": ["hb_plan", "hb_plan"]})
        self.request(1)
        self.assertEqual(self.snap().tickets, {})
        texts = [p.get("text") or "" for p in self.pages("decision")]
        self.assertEqual(len(texts), 1, texts)
        self.assertTrue(texts[0].startswith("the opener could not produce valid tickets:"), texts[0])
        self.assertIn("- " + self.LINE, texts[0].splitlines())

    def test_a_valid_second_hand_in_is_opened_and_its_prompt_lists_the_line(self):
        self.plan(creator={"-": ["hb_plan", "tickets"]})
        self.request(0)
        self.assertEqual(sorted(self.snap().tickets), ["1", "2"])
        second = self.prompts("2")
        self.assertEqual(len(second), 1, "a second attempt ran")
        with open(second[0]) as fh:
            prompt = fh.read()
        self.assertIn("## Your previous hand-in was rejected", prompt)
        tail = prompt[prompt.index("## Your previous hand-in was rejected"):]
        self.assertIn("- " + self.LINE, tail.splitlines())

    # ------------------------------------------------------------ acceptance 5 and 6

    def test_an_approved_match_is_opened_with_the_field_and_the_created_page_says_it_stops(self):
        self.plan(creator={"-": ["hb_plan_approved"]})
        self.request(0)
        self.assertEqual(len(self.prompts()), 1, "one attempt")
        self.assertEqual(sorted(self.snap().tickets), ["1"])
        self.assertEqual(self.snap().ticket("1").get("hard_block_approval"), self.APPROVAL)
        created = self.pages("created")
        self.assertEqual(len(created), 1, created)
        self.assertIn("#1 stops before merge for your approval (hard_block): " + self.APPROVAL,
                      (created[0].get("text") or "").splitlines())

    def test_the_created_page_of_tickets_without_the_field_is_unchanged(self):
        # the default fake hand-in matches no pattern; its page is the one the old code writes
        self.request(0)
        created = self.pages("created")
        self.assertEqual(len(created), 1, created)
        self.assertEqual(created[0].get("text"), "opened #1 first; #2 second")
        # the positive half: the same setup with an approved match gets the stop line
        self.plan(creator={"-": ["hb_plan_approved"]})
        self.request(0)
        texts = [p.get("text") or "" for p in self.pages("created")]
        self.assertTrue(any("#3 stops before merge for your approval (hard_block): " + self.APPROVAL
                            in t.splitlines() for t in texts), texts)


class T111Acceptance(LoopCase):
    """#111: --decision is never silently ignored - --from main acts like --from user, every other
    use of --decision is refused. Expected values come from the ticket's acceptance text."""

    UNCHANGED = "cat >/dev/null; printf '{\"kind\": \"unchanged\", \"note\": \"n\"}' > \"$DEVLOOP_RESULT\""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        self.add(1, state="stuck", stuck={"reason": "decision", "text": "x"}, round=3)

    # ------------------------------------------------------------ helpers

    def creator_runs(self, ticket):
        return os.path.exists(os.path.join(os.path.dirname(self.plan_path), "count-creator-%s" % ticket))

    def ticket(self):
        return self.snap().ticket("1")

    def answers(self):
        return [e for e in self.ticket().get("history") or [] if e.get("event") == "user answer"]

    def tc(self, *args, rc=0):
        res = self.run_py("ticket_creator.py", *args)
        self.assertEqual(res.returncode, rc, res.stdout + res.stderr)
        return res

    def assert_ready_round_0(self):
        t = self.ticket()
        self.assertEqual((t.get("state"), t.get("round"), t.get("stuck")), ("ready", 0, None), t)

    def assert_one_refusal_line(self, res):
        lines = res.stderr.splitlines()
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertTrue(lines[0].strip(), res.stderr)
        self.assertTrue(lines[0].startswith("ticket_creator: "), lines[0])
        self.assertIn("--decision", lines[0])

    # ------------------------------------------------------------ acceptance 1

    def test_main_retry_makes_the_ticket_ready_round_0(self):
        self.tc("--revise", "1", "--via", "main", "--from", "main", "--decision", "retry", "--reason", "go")
        self.assert_ready_round_0()
        answers = self.answers()
        self.assertTrue(answers, self.ticket().get("history"))
        self.assertEqual((answers[-1].get("decision"), answers[-1].get("by")), ("retry", "main-session"))

    # ------------------------------------------------------------ acceptance 2

    def test_main_cancel_cancels_the_ticket(self):
        self.tc("--revise", "1", "--from", "main", "--decision", "cancel", "--reason", "no")
        self.assertEqual(self.ticket().get("state"), "cancelled")

    # ------------------------------------------------------------ acceptance 3

    def test_main_revise_with_a_revised_hand_in_makes_the_ticket_ready_with_the_new_acceptance(self):
        self.plan(creator={"1": ["revised"]})
        self.tc("--revise", "1", "--from", "main", "--decision", "revise", "--reason", "drop item 2")
        self.assertTrue(self.creator_runs("1"), "the opener ran")
        self.assert_ready_round_0()
        self.assertEqual(self.ticket().get("acceptance"), ["a possible thing"])

    def test_main_revise_with_an_unchanged_hand_in_makes_the_ticket_ready_unchanged(self):
        self.config(agents=dict({r: AGENT for r in ROLES}, creator=["sh", "-c", self.UNCHANGED]))
        self.tc("--revise", "1", "--from", "main", "--decision", "revise", "--reason", "drop item 2")
        t = self.ticket()
        self.assertEqual((t.get("state"), t.get("round")), ("ready", 0), t)
        self.assertEqual(t.get("acceptance"), ["a"])

    # ------------------------------------------------------------ acceptance 4

    def test_main_without_decision_means_revise(self):
        self.plan(creator={"1": ["revised"]})
        self.tc("--revise", "1", "--from", "main", "--reason", "drop item 2")
        self.assertEqual(self.ticket().get("state"), "ready")

    def test_main_without_decision_and_without_reason_is_refused_like_user(self):
        res = self.tc("--revise", "1", "--from", "main", rc=2)
        self.assertIn("a revise decision needs the user's words", res.stderr)
        self.assertFalse(self.creator_runs("1"))
        self.assertEqual(self.ticket().get("state"), "stuck")
        # the positive half: the same setup with a reason goes through to ready
        self.plan(creator={"1": ["revised"]})
        self.tc("--revise", "1", "--from", "main", "--reason", "drop item 2")
        self.assertEqual(self.ticket().get("state"), "ready")

    # ------------------------------------------------------------ acceptance 5

    def page(self):
        return self.pool.report("decision", "1", "#1 is stuck")

    def test_by_name_is_the_answer_and_ack_name_for_main(self):
        page = self.page()
        self.tc("--revise", "1", "--from", "main", "--decision", "retry", "--reason", "go",
                "--by", "alice", "--page", page)
        self.assertEqual(self.answers()[-1].get("by"), "alice")
        row = self.snap().inbox[page]
        self.assertTrue(row.get("acked"), row)
        self.assertEqual(row.get("acked_by"), "alice")

    def test_main_without_by_is_main_session_for_answer_and_ack(self):
        # #92: a page answer names who gave it; without --page the answer is still main-session's
        page = self.page()
        res = self.tc("--revise", "1", "--from", "main", "--decision", "retry", "--reason", "go", "--page", page, rc=2)
        self.assertIn("--by", res.stderr)
        self.assertFalse(self.snap().inbox[page].get("acked"))
        self.tc("--revise", "1", "--from", "main", "--decision", "retry", "--reason", "go")
        self.assertEqual(self.answers()[-1].get("by"), "main-session")

    def test_user_answer_by_unchanged(self):
        self.tc("--revise", "1", "--from", "user", "--decision", "retry", "--reason", "go")
        self.assertEqual(self.answers()[-1].get("by"), "user")
        self.add(1, state="stuck", stuck={"reason": "decision", "text": "x"}, round=3)
        page = self.page()
        self.tc("--revise", "1", "--from", "user", "--decision", "retry", "--reason", "go",
                "--by", "bob", "--page", page)
        self.assertEqual(self.answers()[-1].get("by"), "bob")
        self.assertEqual(self.snap().inbox[page].get("acked_by"), "bob")
        # the --from main half of the same item (fails on code that ignores --decision for main)
        self.add(1, state="stuck", stuck={"reason": "decision", "text": "x"}, round=3)
        self.tc("--revise", "1", "--from", "main", "--decision", "retry", "--reason", "go", "--by", "carol")
        self.assertEqual(self.answers()[-1].get("by"), "carol")

    # ------------------------------------------------------------ acceptance 6

    def test_decision_with_another_source_is_refused_and_changes_nothing(self):
        self.plan(creator={"1": ["revised"]})
        for source in ("worker", "verifier", "fixer", "someone"):
            for decision in ("retry", "cancel", "revise"):
                with self.subTest(source=source, decision=decision):
                    before = json.dumps(self.ticket(), sort_keys=True)
                    res = self.tc("--revise", "1", "--from", source, "--decision", decision,
                                  "--reason", "go", rc=2)
                    self.assert_one_refusal_line(res)
                    self.assertFalse(self.creator_runs("1"), "no opener may start")
                    self.assertEqual(json.dumps(self.ticket(), sort_keys=True), before)

    # ------------------------------------------------------------ acceptance 7

    def test_decision_without_revise_is_refused_and_opens_nothing(self):
        path = os.path.join(self.tmp, "request.txt")
        with open(path, "w") as fh:
            fh.write("build two things\n")
        for args in (("--request", "x", "--decision", "cancel"),
                     ("--request-file", path, "--decision", "retry"),
                     ("--request", "x", "--decision", "revise")):
            with self.subTest(args=args):
                res = self.tc(*args, rc=2)
                self.assert_one_refusal_line(res)
                self.assertEqual(sorted(self.snap().tickets), ["1"], "no ticket opened")
                self.assertFalse(self.creator_runs("-"), "no opener may start")


class T12Acceptance(LoopCase):
    """#12: the opener is told the full suite is the regression's, and is given the time limits."""

    SENTENCES = (
        "Acceptance and test_plan never ask the worker or the verifier to run the full suite: "
        "the full suite is the regression's.",
        "The worker runs only the verifier's cases, its own unit tests and the base set.",
        "Every check you give the worker or the verifier must finish well within one agent call "
        "(see \"Time limits\" below).",
    )

    def full_result(self, group, content, age):
        d = os.path.join(self.tmp, "wt", "runs", "regression", group, "full")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "result.json")
        with open(path, "w") as fh:
            fh.write(content if isinstance(content, str) else json.dumps(content))
        t = time.time() - age
        os.utime(path, (t, t))

    def opener_prompt(self):
        res = self.run_py("ticket_creator.py", "--request", "x")
        self.assertEqual(res.returncode, 0, res.stderr)
        root = os.path.join(self.tmp, "wt", "runs", "creator")
        newest = sorted(os.listdir(root))[-1]
        with open(os.path.join(root, newest, "prompt.md")) as fh:
            return fh.read()

    def test_creator_chain_forbids_full_suite_for_worker_and_verifier(self):
        with open(os.path.join(LOOP, "prompts", "creator.md")) as fh:
            text = fh.read()
        for sentence in self.SENTENCES:
            self.assertIn(sentence, text)

    def test_prompt_states_the_agent_time_limit(self):
        self.config(agent_timeout_seconds=75)
        lines = self.opener_prompt().splitlines()
        self.assertIn("## Time limits", lines)
        head = lines.index("## Time limits")
        self.assertIn("One agent call is limited to 75 seconds (devloop.agent_timeout_seconds).",
                      lines[head + 1:])

    def test_prompt_states_the_newest_full_run(self):
        self.full_result("int-g1", {"schema": 1, "command": "full", "seconds": 2520.4}, 0)
        self.full_result("int-g2", {"schema": 1, "command": "full", "seconds": 30}, 3600)
        self.assertIn("The project's last full run took 2520 seconds.", self.opener_prompt())

    def test_prompt_says_no_full_run_when_none_recorded(self):
        self.assertIn("No full run of this project is recorded yet.", self.opener_prompt())

    def test_newest_without_numeric_seconds_is_skipped(self):
        for bad in ({"schema": 1, "command": "full"},
                    {"schema": 1, "command": "full", "seconds": "2520"},
                    "{not json"):
            with self.subTest(bad=bad):
                shutil.rmtree(os.path.join(self.tmp, "wt", "runs"), ignore_errors=True)
                self.full_result("int-g1", bad, 0)
                self.full_result("int-g2", {"schema": 1, "command": "full", "seconds": 30}, 3600)
                self.assertIn("The project's last full run took 30 seconds.", self.opener_prompt())


class LiveDagInPrompt(LoopCase):
    """#153: '## Current DAG' holds the tickets not landed or cancelled and their direct dependencies."""

    POOL = (("1", "landed", []), ("2", "cancelled", []), ("3", "landed", []),
            ("4", "ready", ["3"]), ("5", "stuck", ["4", "2"]), ("6", "landed", ["1"]))

    opener_prompt = T12Acceptance.opener_prompt

    def dag_block(self, text):
        part = text.split("## Current DAG", 1)[1].split("## Groups", 1)[0]
        return json.loads(part.split("```json", 1)[1].split("```", 1)[0])

    def test_prompt_dag_holds_only_the_live_part(self):
        for ident, state, deps in self.POOL:
            self.add(ident, deps=deps, state=state)
        text = self.opener_prompt()
        shown = self.dag_block(text)
        self.assertEqual(list(shown), ["2", "3", "4", "5"])
        full = self.pool.snapshot().dag
        for k in shown:
            self.assertEqual(shown[k], full[k])
        heads = [l for l in text.splitlines() if l.startswith("## ")]
        i = heads.index("## Current DAG")
        self.assertEqual(heads[i - 1], "## Tickets still open")
        self.assertEqual(heads[i + 1], "## Groups")

    def test_dag_key_without_a_ticket_record_is_kept(self):
        sys.path.insert(0, LOOP)
        import ticket_creator
        snap = pool_mod.Snapshot({"dag": {"tickets": {"7": {"depends_on": []}, "8": {"depends_on": []}}},
                                  "tickets": {"8": {"state": "landed"}}})
        self.assertEqual(list(ticket_creator.live_dag(snap)), ["7"])

    def test_hand_in_depending_on_a_landed_ticket_is_accepted(self):
        sys.path.insert(0, LOOP)
        import ticket_creator
        for ident, state, deps in self.POOL:
            self.add(ident, deps=deps, state=state)
        result = {"tickets": [{"key": "new-1", "title": "t", "objective": "o", "acceptance": ["a"],
                               "token_estimate": 1000, "needs_verifier": False, "complexity": "simple"}],
                  "dag": {"new-1": {"depends_on": ["1"], "group": "new-g1"}}}
        self.assertEqual(ticket_creator.check_new(result, self.pool.snapshot()), [])


class OpenerPromptSections(LoopCase):
    """Review items 7 and 11: the reviser gets memory; the opener's prompt lists a grouped ticket once
    and is rebuilt from the pool for its second attempt."""

    opener_prompt = T12Acceptance.opener_prompt

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        self.run_py("tickets.py", "init")

    def group(self, gid, members):
        def change(tx):
            tx.put_group({"id": gid, "branch": "int/" + gid, "state": "open", "members": list(members),
                          "fix_round": 0, "job": None, "created": "2026-11-24T00:00:00Z"})
        self.pool.update(change, "test: group %s" % gid)

    @staticmethod
    def open_list(text):
        part = text.split("## Tickets still open", 1)[1].split("## Current DAG", 1)[0]
        return [row["id"] for row in json.loads(part.split("```json", 1)[1].split("```", 1)[0])]

    def test_reviser_prompt_carries_the_openers_memory_and_the_project_path(self):
        from core import memory
        from core.config import Config
        path = os.path.join(self.proj, ".devloop", "memory", "role", "creator.md")
        with open(path, "w") as fh:
            fh.write("# Role memory: creator\n\n- an opener principle for review item 7\n")
        self.add(1, state="running")
        self.plan(creator={"1": ["unchanged"]})
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "worker", "--reason", "x")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        found = sorted(glob.glob(os.path.join(self.tmp, "wt", "runs", "1", "revise-*", "prompt.md")))
        self.assertTrue(found, "no reviser prompt saved")
        with open(found[-1]) as fh:
            prompt = fh.read()
        self.assertIn("- an opener principle for review item 7", prompt)
        self.assertIn(memory.project_path(Config(self.proj)), prompt)
        for raw in ("<<devloop:memory>>", "{memory}", "{project_memory}"):
            self.assertNotIn(raw, prompt)

    def test_open_list_leaves_out_grouped_tickets(self):
        self.add(1, group="g1")
        self.add(2)
        self.add(3, state="landed")
        self.group("g1", ["1"])
        text = self.opener_prompt()
        self.assertEqual(self.open_list(text), ["2"])
        self.assertIn("#1 [ready] ticket 1", text.split("## Groups", 1)[1])

    def test_second_attempt_reads_the_pool_again(self):
        import ticket_creator
        from core import agents
        from core.config import Config
        self.add(1)
        self.plan(creator={"*": ["bad", "tickets"]})
        real, calls = agents.start, []

        def spy(*args, **kw):
            calls.append(args)
            pend = real(*args, **kw)
            if len(calls) == 1:          # the pool changes while the first attempt runs
                self.add(9, title="arrived meanwhile")
            return pend
        with mock.patch.dict(os.environ, self.env), mock.patch.object(ticket_creator.agents, "start", spy), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = ticket_creator._open_tickets(Config(self.proj), self.pool, "x", "main", None)
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 2)
        first, second = calls[0][2], calls[1][2]
        self.assertEqual(self.open_list(first), ["1"])
        self.assertEqual(self.open_list(second), ["1", "9"])
        self.assertIn("## Your previous hand-in was rejected", second)


class T127Acceptance(LoopCase):
    """#127 acceptance 4 (a)-(e) (the test_plan's ReviseDagAcceptance): a revised hand-in's 'dag' part
    changes the ticket's depends_on and group. The creator is fake_agent.py's 'revised_dag' action,
    which hands in json.loads($FAKE_REVISE_DAG) as 'dag'. Expected values come from the ticket text."""
    auto_chain = False   # D-146: the case reorders hand-built groups by a dependency (no tail edge between them)

    STAMP = "2026-11-24T00:00:00Z"

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        self.plan(creator={"1": ["revised_dag"]})

    # ------------------------------------------------------------ helpers

    def groups(self, **groups):
        """groups: gid=[members], each written raw as an open group."""
        def change(tx):
            for gid, members in groups.items():
                tx.put_group({"id": gid, "branch": "int/" + gid, "state": "open", "members": list(members),
                              "fix_round": 0, "job": None, "created": self.STAMP})
        self.pool.update(change, "test: groups")

    def setup_two(self, state1="stuck", deps1=(), **extra1):
        """#1 in open g1 (stuck by default), ready #2 in open g2."""
        self.groups(g1=["1"], g2=["2"])
        if state1 == "stuck":
            extra1.setdefault("stuck", {"reason": "decision", "text": "x"})
        self.add(2, group="g2", target="int/g2")
        self.add(1, deps=deps1, state=state1, group="g1", target="int/g1", **extra1)

    def revise(self, dag, *args):
        self.env["FAKE_REVISE_DAG"] = json.dumps(dag)
        return self.run_py("ticket_creator.py", "--revise", "1", *args)

    def main_revise(self, dag):
        return self.revise(dag, "--from", "main", "--decision", "revise", "--reason", "x")

    def ok(self, res):
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def failed(self, res, *needles):
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("REVISE FAILED", res.stdout, res.stdout + res.stderr)
        for n in needles:
            self.assertIn(n, res.stdout, res.stdout + res.stderr)

    def ticket(self):
        return self.snap().ticket("1")

    @staticmethod
    def without_history(t):
        """The ticket's fields and state: 'history' (events) and 'cost' rows are run records, left out (#127, #59)."""
        return {k: v for k, v in t.items() if k not in ("history", "cost")}

    def assertCostKept(self, t0, t1):
        """The opener run's cost row stays even when the revision is refused: no earlier row is dropped (#59)."""
        old = t0.get("cost") or []
        self.assertEqual((t1.get("cost") or [])[:len(old)], old)

    # ------------------------------------------------------------ (a)

    def test_a_main_revise_sets_depends_on_and_reorders_the_chain(self):
        from core import chain
        self.setup_two()
        self.ok(self.main_revise({"depends_on": ["2"]}))
        snap = self.snap()
        t = snap.ticket("1")
        self.assertEqual(t.get("state"), "ready", t)
        self.assertEqual(t.get("acceptance"), ["a possible thing"])
        self.assertEqual(dagmod.deps(snap.dag, "1"), ["2"])
        events = [h for h in t.get("history") or [] if h.get("event") == "dag: depends on #2"]
        self.assertTrue(events, t.get("history"))
        self.assertEqual([h.get("by") for h in events], ["opener"], events)
        self.assertEqual(chain.order(snap), ["g2", "g1"])

    # ------------------------------------------------------------ (b)

    def test_b_main_revise_moves_the_ticket_to_a_new_group(self):
        self.setup_two()
        self.ok(self.main_revise({"group": "new"}))
        snap = self.snap()
        t = snap.ticket("1")
        self.assertEqual(t.get("state"), "ready", t)
        self.assertEqual(t.get("acceptance"), ["a possible thing"])
        self.assertEqual(t.get("group"), "g3", t)
        self.assertIn("g3", snap.groups)
        self.assertEqual(snap.groups["g3"].get("members"), ["1"])

    # ------------------------------------------------------------ (c)

    def test_c_a_missing_dependency_is_refused_and_writes_nothing_of_the_revision(self):
        self.setup_two()
        before = self.snap()
        t0, dag0 = before.ticket("1"), dict(before.dag.get("1") or {})
        res = self.main_revise({"depends_on": ["9"]})
        self.failed(res, "#9 does not exist")
        after = self.snap()
        t1 = after.ticket("1")
        self.assertEqual(self.without_history(t1), self.without_history(t0))
        self.assertEqual(t1.get("state"), "stuck")
        self.assertEqual(dict(after.dag.get("1") or {}), dag0)
        self.assertCostKept(t0, t1)
        old = t0.get("history") or []
        new = t1.get("history") or []
        self.assertEqual(new[:len(old)], old)
        self.assertEqual([h.get("event") for h in new[len(old):]], ["user answer"], new[len(old):])

    # ------------------------------------------------------------ (d)

    def test_d_a_mentioned_dependency_may_be_dropped_by_the_opener(self):
        self.setup_two(deps1=["2"], objective="o, after #2")
        self.ok(self.main_revise({"depends_on": []}))
        snap = self.snap()
        self.assertEqual(snap.ticket("1").get("state"), "ready")
        self.assertEqual(dagmod.deps(snap.dag, "1"), [])

    # ------------------------------------------------------------ (e)

    def test_e_a_worker_revision_with_a_dag_part_is_refused(self):
        self.setup_two(state1="running")
        before = self.snap()
        t0, dag0 = before.ticket("1"), dict(before.dag.get("1") or {})
        res = self.revise({"depends_on": []}, "--from", "worker", "--reason", "x")
        self.failed(res, "#1 is running")
        after = self.snap()
        t1 = after.ticket("1")
        self.assertEqual(self.without_history(t1), self.without_history(t0))
        self.assertEqual(dict(after.dag.get("1") or {}), dag0)
        self.assertCostKept(t0, t1)


class FixGroupRule(unittest.TestCase):
    """#155: the opener's group rule says where a controller-asked fix ticket goes."""
    SENTENCE = ('A fix ticket the controller asked for (a request that starts with "Flaky cases in group" '
                'or "Release red at landing") follows the same rule: the earliest open group in the chain '
                'with no parallel risk for it, a new group only when none fits.')

    def test_rules_file_and_chain_contain_the_sentence(self):
        import ticket_creator
        with open(os.path.join(LOOP, "prompts", "creator.md")) as f:
            self.assertIn(self.SENTENCE, f.read())
        self.assertIn(self.SENTENCE, ticket_creator.chain())


class LastFullSecondsUnit(unittest.TestCase):
    """limits_section / last_full_seconds helpers of ticket_creator."""

    def test_newest_valid_wins_and_bad_files_skipped(self):
        import ticket_creator
        tmp = tempfile.mkdtemp(prefix="lfs-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        class Cfg:
            agent_timeout_seconds = 75

            def runs_dir(self, *parts):
                return os.path.join(tmp, *parts)
        cfg = Cfg()
        self.assertIn("No full run", ticket_creator.limits_section(cfg))
        now = time.time()
        for name, body, age in (("a", '{"seconds": 30}', 3600), ("b", "not json", 0)):
            d = os.path.join(tmp, "regression", name, "full")
            os.makedirs(d)
            f = os.path.join(d, "result.json")
            with open(f, "w") as fh:
                fh.write(body)
            os.utime(f, (now - age, now - age))
        text = ticket_creator.limits_section(cfg)
        self.assertIn("limited to 75 seconds", text)
        self.assertIn("took 30 seconds.", text)


class HardBlockCheckUnit(unittest.TestCase):
    """hard_block_section / check_new with hard_block patterns (ticket #154)."""

    class Cfg:
        required_fields = {}
        hard_paths = ["docs/X.md"]
        hard_patterns = ["zz_forbidden", "(unclosed"]

    class Snap:
        tickets = {}
        dag = {}
        groups = {}

    def check(self, **over):
        import ticket_creator
        t = {"key": "new-1", "title": "o", "objective": "o", "acceptance": ["a"], "needs_verifier": True,
             "complexity": "simple", "token_estimate": 1000}
        t.update(over)
        with mock.patch.object(ticket_creator, "group_problems", return_value=[]):
            got = ticket_creator.check_new({"tickets": [t], "dag": {"new-1": {}}}, self.Snap(), self.Cfg())
        return [g for g in got if "hard_block" in g]

    def test_matches_per_field(self):
        got = self.check(acceptance=["a", "uses zz_forbidden"], outline="do zz_forbidden")
        self.assertEqual(len(got), 2)
        self.assertIn('tickets[0]: "acceptance[1]" matches hard_block pattern `zz_forbidden`: a change '
                      'that does this stops before merge for the user; avoid it, or say in '
                      '"hard_block_approval" why this ticket needs the user\'s approval at merge', got)
        self.assertTrue(any('"outline" matches' in g for g in got))

    def test_notes_title_and_bad_pattern_not_refused(self):
        self.assertEqual(self.check(notes="zz_forbidden", title="zz_forbidden (unclosed"), [])

    def test_approval(self):
        self.assertEqual(self.check(outline="zz_forbidden", hard_block_approval="because"), [])
        msg = ('tickets[0]: "hard_block_approval" must be a sentence saying why the ticket needs the '
               "user's approval at merge, or left out")
        self.assertEqual(self.check(hard_block_approval=""), [msg])
        self.assertEqual(self.check(hard_block_approval=5), [msg])

    def test_section(self):
        import ticket_creator
        text = ticket_creator.hard_block_section(self.Cfg())
        self.assertIn("`docs/X.md`", text)
        self.assertIn("`zz_forbidden`", text)

        class Empty:
            hard_paths = hard_patterns = []
        self.assertEqual(ticket_creator.hard_block_section(Empty()).split("\n")[-1],
                         "This project has no hard_block.")


class ReviseDagUnit(LoopCase):
    """#127 (issue #9): a revised hand-in's 'dag' part (ticket_creator.with_dag, core.dagedit.replace);
    the implementer's unit cases."""
    auto_chain = False   # D-146: the case reorders hand-built groups by a dependency (no tail edge between them)

    def setUp(self):
        super().setUp()
        import ticket_creator
        from core.config import Config
        self.tc, self.cfg = ticket_creator, Config(self.proj)
        self.add(1, group="g1", state="stuck", objective="needs #2 first")
        self.add(2, group="g2", state="ready")
        for gid, members in (("g1", ["1"]), ("g2", ["2"])):
            def change(tx, gid=gid, members=members):
                tx.put_group({"id": gid, "branch": "int/" + gid, "state": "open", "members": members,
                              "fix_round": 0, "job": None, "created": "2026-11-23T00:00:00Z", "history": []})
            self.pool.update(change, "test: group %s" % gid)

    def dag_events(self, ident):
        return [e for e in self.snap().ticket(ident).get("history") or [] if e["event"].startswith("dag: ")]

    def frozen(self):
        snap = self.snap()
        return snap.ticket("1"), snap.dag.get("1"), sorted(snap.groups), snap.groups["g1"]

    def test_user_reset_applies_the_dag_after_the_ticket_is_ready_again(self):
        from core import chain
        self.tc.user_reset(self.pool, "1", "ready", "wait for #2", {"acceptance": ["b"]},
                           dag={"depends_on": ["2"]})
        snap = self.snap()
        t = snap.ticket("1")
        self.assertEqual((t["state"], t["acceptance"], snap.dag["1"]["depends_on"]), ("ready", ["b"], ["2"]))
        ev = self.dag_events("1")
        self.assertEqual([(e["event"], e.get("by"), e.get("why")) for e in ev],
                         [("dag: depends on #2", "opener", "wait for #2")])
        self.assertEqual(chain.order(snap), ["g2", "g1"])

    def test_group_new_and_depends_on_together(self):
        self.tc.user_reset(self.pool, "1", "ready", "n", dag={"group": "new", "depends_on": ["2"]})
        snap = self.snap()
        self.assertEqual(snap.ticket("1")["group"], "g3")
        self.assertEqual(snap.groups["g3"]["members"], ["1"])
        self.assertEqual(snap.groups["g1"]["state"], "cancelled")
        self.assertEqual(snap.dag["1"]["depends_on"], ["2"])

    def test_a_refusal_after_a_move_writes_nothing(self):
        """The move runs before the add: without the dry run g3 would already be written."""
        before = self.frozen()
        with self.assertRaises(self.tc.dagedit.Refused) as ctx:
            self.tc.user_reset(self.pool, "1", "ready", "n", {"acceptance": ["b"]},
                               dag={"group": "new", "depends_on": ["9"]})
        self.assertEqual(str(ctx.exception), "#9 does not exist")
        self.assertEqual(self.frozen(), before)
        self.assertFalse(os.path.exists(os.path.join(self.pool_path, "groups", "g3.json")))

    def test_the_opener_may_drop_a_mentioned_dependency_actl_dag_may_not(self):
        from core import dagedit
        self.add(1, deps=["2"], group="g1", state="ready", objective="needs #2 first")
        out = {}

        def change(tx):
            out["dag"] = dagedit.apply(tx, "1", "main-session", "x", drop="2")
        self.pool.update(change, "test: actl dag drop")
        self.assertIn("mentions #2", out["dag"])
        self.pool.update(lambda tx: dagedit.replace(tx, "1", "opener", "x", {"depends_on": []}), "test: drop")
        self.assertEqual(self.snap().dag["1"]["depends_on"], [])

    def test_an_unchanged_part_is_no_step_but_a_not_ready_ticket_is_refused(self):
        from core import dagedit
        self.add(1, deps=["2"], group="g1", state="ready")
        self.pool.update(lambda tx: dagedit.replace(tx, "1", "opener", "x", {"depends_on": ["2"], "group": "g1"}),
                         "test: same")
        self.assertEqual(self.dag_events("1"), [])
        self.add(1, group="g1", state="running")
        res = {"kind": "revised", "ticket": {"acceptance": ["b"]}, "note": "n", "dag": {"depends_on": []}}
        before = self.frozen()
        with self.assertRaises(dagedit.Refused) as ctx:
            self.tc.apply_revised(self.cfg, self.pool, "1", "worker", res, "revise-x")
        self.assertIn("#1 is running", str(ctx.exception))
        self.assertEqual(self.frozen(), before)

    def test_a_malformed_part_is_refused(self):
        from core import dagedit
        for part in ([], {"depends": []}, {"depends_on": "2"}, {"depends_on": [True]}, {"group": 3}):
            with self.subTest(part=part):
                with self.assertRaises(dagedit.Refused):
                    self.tc.user_reset(self.pool, "1", "ready", "n", dag=part)
                self.assertEqual(self.state(1), "stuck")

    def test_apply_revised_without_dag_is_unchanged(self):
        res = {"kind": "revised", "ticket": {"acceptance": ["b"]}, "note": "n"}
        self.assertEqual(self.tc.apply_revised(self.cfg, self.pool, "1", "worker", res, "revise-x"),
                         {"acceptance": ["b"]})
        self.assertEqual(self.dag_events("1"), [])

    def revise_prompt(self, *args):
        self.plan(creator={"1": ["revised"]})
        res = self.run_py("ticket_creator.py", "--revise", "1", "--reason", "x", *args)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        paths = sorted(glob.glob(os.path.join(self.tmp, "wt", "runs", "1", "revise-*", "prompt.md")))
        with open(paths[-1]) as fh:
            return fh.read()

    def test_the_prompt_names_dag_only_for_user_or_main(self):
        prompt = self.revise_prompt("--from", "main")
        self.assertIn('State: stuck; group: g1; depends_on: [].', prompt)
        self.assertIn('"dag": {"depends_on"', prompt)
        self.assertNotIn("{dag_part}", prompt)
        self.add(1, group="g1", state="running")
        prompt = self.revise_prompt("--from", "worker")
        self.assertNotIn('"dag"', prompt)
        self.assertNotIn("{dag_part}", prompt)


class OpenerGroupChoice(LoopCase):
    """#119 (issue #6 part 3): ticket_creator.group_problems / write_new (implementer's unit cases)."""

    @staticmethod
    def ticket(key):
        return {"key": key, "title": key, "objective": "o", "acceptance": ["a"], "needs_verifier": True,
                "complexity": "simple", "token_estimate": 200000}

    def group(self, gid, state, members):
        def change(tx):
            tx.put_group({"id": gid, "branch": "int/" + gid, "state": state, "members": list(members),
                          "fix_round": 0, "job": None, "created": "2026-11-23T00:00:00Z", "history": []})
        self.pool.update(change, "test: group %s" % gid)

    def test_new_groups_that_depend_on_each_other_without_a_cycle_are_accepted(self):
        """#122: the DAG orders the groups, so a new group depending on a later new group is no cycle."""
        import ticket_creator
        result = {"kind": "tickets", "tickets": [self.ticket("new-1"), self.ticket("new-2")],
                  "dag": {"new-1": {"depends_on": ["new-2"], "group": "new-g1"},
                          "new-2": {"depends_on": [], "group": "new-g2"}}}
        self.assertEqual(ticket_creator.check_new(result, self.snap()), [])
        result["dag"]["new-1"]["group"] = "new-g2"
        result["dag"]["new-2"]["group"] = "new-g1"
        self.assertEqual(ticket_creator.check_new(result, self.snap()), [])
        result["tickets"].reverse()
        self.assertEqual(ticket_creator.check_new(result, self.snap()), [])

    def test_a_landed_dependency_or_one_without_a_group_imposes_nothing(self):
        import ticket_creator
        self.add(1, group="g1", state="ready")
        self.add(2, group="g2", state="landed")
        self.add(3)
        self.group("g1", "open", ["1"])
        self.group("g2", "landed", ["2"])
        result = {"kind": "tickets", "tickets": [self.ticket("new-1")],
                  "dag": {"new-1": {"depends_on": ["2", "3"], "group": "g1"}}}
        self.assertEqual(ticket_creator.check_new(result, self.snap()), [])

    def test_the_write_refuses_a_group_that_stopped_being_open(self):
        import ticket_creator
        self.add(1, group="g1", state="ready")
        self.group("g1", "open", ["1"])
        result = {"kind": "tickets", "tickets": [self.ticket("new-1")],
                  "dag": {"new-1": {"depends_on": [], "group": "g1"}}}
        self.assertEqual(ticket_creator.check_new(result, self.snap()), [])
        self.group("g1", "pr", ["1"])          # went to pr while the opener worked
        before = self.pool.git.run("rev-parse", "HEAD").out.strip()
        ids, errors = ticket_creator.write_new(self.pool, result, "req")
        self.assertEqual((ids, errors), ([], ["new-1: group g1 is pr and takes no new tickets"]))
        self.assertEqual(self.pool.git.run("rev-parse", "HEAD").out.strip(), before)
        snap = self.snap()
        self.assertEqual(sorted(snap.tickets), ["1"])
        self.assertEqual(snap.groups["g1"]["members"], ["1"])

    def test_the_write_appends_to_an_open_group_and_makes_new_ones(self):
        import ticket_creator
        self.add(1, group="g1", state="ready")
        self.group("g1", "open", ["1"])
        result = {"kind": "tickets", "tickets": [self.ticket("new-1"), self.ticket("new-2"), self.ticket("new-3")],
                  "dag": {"new-1": {"depends_on": [], "group": "new-g2"},
                          "new-2": {"depends_on": [], "group": "g1"},
                          "new-3": {"depends_on": ["new-1"], "group": "new-g1"}}}
        self.assertEqual(ticket_creator.check_new(result, self.snap()), [])
        ids, errors = ticket_creator.write_new(self.pool, result, "req")
        self.assertEqual((ids, errors), (["2", "3", "4"], []))
        snap = self.snap()
        self.assertEqual(sorted(snap.groups), ["g1", "g2", "g3"])
        self.assertEqual(snap.groups["g1"]["members"], ["1", "3"])
        self.assertEqual(snap.groups["g1"]["history"][-1]["event"], "member #3 added by the opener")
        self.assertEqual(snap.groups["g2"]["members"], ["2"])
        self.assertEqual(snap.groups["g3"]["members"], ["4"])
        self.assertEqual([snap.tickets[i]["group"] for i in ("2", "3", "4")], ["g2", "g1", "g3"])
        self.assertEqual(snap.dag["4"], {"depends_on": ["2"]})

    def test_the_write_keeps_the_other_top_level_keys_of_dag_json(self):
        """#140: only `tickets` is replaced; first_ticket_id and group_after stay."""
        import ticket_creator
        self.group("g1", "open", [])
        self.pool.update(lambda tx: tx.put_dag({"tickets": {}, "first_ticket_id": 100,
                                                "group_after": {"g1": ["g2"]}}), "test: dag")
        result = {"kind": "tickets", "tickets": [self.ticket("new-1")],
                  "dag": {"new-1": {"depends_on": [], "group": "g1"}}}
        self.assertEqual(ticket_creator.write_new(self.pool, result, "req"), (["100"], []))
        self.assertEqual(self.snap().raw["dag"], {"tickets": {"100": {"depends_on": []}},
                                                  "first_ticket_id": 100, "group_after": {"g1": ["g2"]}})

    def test_the_write_drops_verify_and_why_alone_but_keeps_group_after(self):
        import ticket_creator
        self.group("g1", "open", [])
        self.pool.update(lambda tx: tx.put_dag({"tickets": {"7": {"depends_on": [], "verify": "alone",
                                                                  "why_alone": "w"}},
                                                "group_after": {"g1": ["g2"]}}), "test: dag")
        result = {"kind": "tickets", "tickets": [self.ticket("new-1")],
                  "dag": {"new-1": {"depends_on": [], "group": "g1"}}}
        ticket_creator.write_new(self.pool, result, "req")
        dag = self.snap().raw["dag"]
        self.assertEqual(dag["tickets"]["7"], {"depends_on": []})
        self.assertEqual(dag["group_after"], {"g1": ["g2"]})

    def test_the_harness_add_keeps_group_after(self):
        self.pool.update(lambda tx: tx.put_dag({"tickets": {}, "group_after": {"g1": ["g2"]}}), "test: dag")
        self.add(1)
        self.assertEqual(self.snap().raw["dag"], {"tickets": {"1": {"depends_on": []}},
                                                  "group_after": {"g1": ["g2"]}})

    def test_groups_section(self):
        import ticket_creator
        self.add(1, group="g1", state="ready")
        self.add(2, group="g2", state="landed")
        self.group("g1", "stuck", ["1"])
        self.group("g2", "landed", ["2"])
        self.assertEqual(ticket_creator.groups_section(self.snap()).split("\n")[2:],
                         ["The chain of groups, in order: one straight chain that only dependencies decide "
                         "(ticket dependencies and group_after edges); a new group goes at the end.",
                          "- g1 (stuck, takes no new tickets): #1 [ready] ticket 1"])

    def test_request_page_acks_on_outcome_and_refuses_bad_page(self):
        import ticket_creator
        from core.config import Config
        self.pool.report("created", "1", "opened #1")
        created_name = next(iter(self.snap().inbox))
        self.pool.report("decision", "1", "ticket question")
        ticket_page = [n for n in self.snap().inbox if n != created_name][0]
        for bad in ("no-such-page", created_name, ticket_page):
            res = self.run_py("ticket_creator.py", "--request", "answer", "--page", bad, "--by", "user")
            self.assertEqual(res.returncode, 2, (bad, res.stdout, res.stderr))

        p1 = self.pool.report("decision", "request", "which color?")
        self.plan(creator={"-": ["question"]})
        res = self.run_py("ticket_creator.py", "--request", "blue", "--page", p1, "--by", "user")
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        snap = self.snap()
        self.assertTrue(snap.inbox[p1].get("acked"), "p1 acked when opener reports a new question")
        p2 = [n for n, r in snap.inbox.items() if not r.get("acked") and r.get("ref") == "request"][0]

        self.plan(creator={"-": ["tickets"]})
        res = self.run_py("ticket_creator.py", "--request", "go ahead", "--page", p2, "--by", "user")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(self.snap().inbox[p2].get("acked"), "p2 acked when tickets are opened")

        p3 = self.pool.report("decision", "request", "another?")
        with mock.patch("core.agents.start", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                ticket_creator.open_tickets(Config(self.proj), self.pool, "x", page=p3)
        self.assertFalse(self.snap().inbox[p3].get("acked"), "exception before outcome leaves p3 unread")

    def opener_prompts(self):
        root = os.path.join(self.tmp, "wt", "runs", "creator")
        found = [os.path.join(root, d, "prompt.md") for d in os.listdir(root)]
        return [open(p).read() for p in sorted(found, key=os.path.getmtime)]

    def test_an_answer_reaches_the_opener_with_the_request_and_every_earlier_question(self):
        self.plan(creator={"-": ["question", "question", "tickets"]})
        first = self.run_py("ticket_creator.py", "--request", "R-FIRST a shop")
        self.assertEqual(first.returncode, 3)

        def asked():
            return [n for n, r in self.snap().inbox.items() if r.get("cause") == "question" and not r.get("acked")][0]
        self.assertIn("--page %s --by NAME" % asked(), first.stdout)
        res = self.run_py("ticket_creator.py", "--request", "A-ONE", "--page", asked(), "--by", "user", "--via", "web")
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        self.assertIn("--page %s --by NAME" % asked(), res.stdout)
        res = self.run_py("ticket_creator.py", "--request", "A-TWO", "--page", asked(), "--by", "user")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        last = self.opener_prompts()[-1]
        body = last[last.index("## The request"):]
        order = [body.index(x) for x in ("R-FIRST a shop", "## What you asked, round 1\n\nB2B or B2C?",
                                         "A-ONE", "## What you asked, round 2\n\nB2B or B2C?", "A-TWO")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(body.count("<<<WEB INPUT\n"), 1, "only the answer typed into the board is web input")
        self.assertIn("<<<WEB INPUT\nA-ONE\nWEB INPUT>>>", body)
        ticket = [t for t in self.snap().tickets.values()][0]
        self.assertEqual(ticket["request"], "R-FIRST a shop\n\nA-ONE\n\nA-TWO")

    def test_an_answer_to_a_page_without_rounds_still_brings_its_question(self):
        page = self.pool.report("decision", "request", "which color?", cause="question", request="R-OLD paint it")
        self.plan(creator={"-": ["tickets"]})
        res = self.run_py("ticket_creator.py", "--request", "blue", "--page", page, "--by", "user")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        body = self.opener_prompts()[-1]
        order = [body.rindex(x) for x in ("R-OLD paint it", "which color?", "blue")]
        self.assertEqual(order, sorted(order))

    def test_request_decision_pages_record_cause(self):
        import ticket_creator
        self.plan(creator={"-": ["question"]})
        self.assertEqual(self.run_py("ticket_creator.py", "--request", "q").returncode, 3)
        q_page = [p for p in self.snap().inbox.values() if p.get("ref") == "request"][0]
        self.assertEqual(q_page.get("cause"), "question")

        self.plan(creator={"-": ["nothing", "nothing"]})
        self.assertEqual(self.run_py("ticket_creator.py", "--request", "bad").returncode, 1)
        causes = {p.get("cause") for p in self.snap().inbox.values() if p.get("ref") == "request"}
        self.assertIn("invalid", causes)

        self.plan(creator={"-": ["rejected"]})
        self.assertEqual(self.run_py("ticket_creator.py", "--request", "inj", "--via", "web").returncode, 3)
        causes = {p.get("cause") for p in self.snap().inbox.values() if p.get("ref") == "request"}
        self.assertIn("rejected", causes)

        ticket_creator.opener_too_large(self.pool, "request", {"kind": "limit", "bytes": 9, "limit": 5},
                                      "the request", [], request_id="r-big")
        causes = {p.get("cause") for p in self.snap().inbox.values() if p.get("ref") == "request"}
        self.assertIn("prompt", causes)


def fake_revision(res):
    """agents.start's stand-in for one revising opener that hands in `res`."""
    hand = mock.Mock(too_large=None, cost=None, result=res, log="")
    hand.problem.return_value = None
    pend = mock.Mock()
    pend.finish.return_value = hand
    return pend


class CasesDropUnderTheTicketLock(LoopCase):
    """F-03: the opener drops t/<N>-cases (cases_wrong) only while it holds the ticket's issuer lock,
    so an issuer started between the ready write and the drop cannot lose its verifier's new cases."""

    def setUp(self):
        super().setUp()
        import ticket_creator
        from core.config import Config
        self.tc, self.cfg = ticket_creator, Config(self.proj)
        git(self.proj, "branch", "t/1-cases", "main")
        self.add(1, state="stuck", cases={"branch": "t/1-cases", "run": ["case_1"]})

    def issuer_after(self, real):
        """user_reset, then an issuer that starts at once: it takes the ticket lock (one try) and,
        when it got it, its verifier writes new cases on t/1-cases."""
        import fcntl
        from core import ticketlock
        seen = {}

        def reset(*a, **kw):
            real(*a, **kw)
            lock = ticketlock.path(self.cfg, "1")
            os.makedirs(os.path.dirname(lock), exist_ok=True)
            fh = open(lock, "a")
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                seen["issuer"] = False
                fh.close()
                return
            seen["issuer"] = True
            git(self.proj, "commit", "-q", "--allow-empty", "-m", "the new verifier's cases")
            git(self.proj, "branch", "-f", "t/1-cases", "HEAD")
            seen["cases"] = git(self.proj, "rev-parse", "t/1-cases")
            fh.close()
        return reset, seen

    def test_a_new_issuers_cases_survive_the_user_revision(self):
        reset, seen = self.issuer_after(self.tc.user_reset)
        res = {"kind": "revised", "ticket": {"acceptance": ["b"]}, "cases_wrong": True, "note": "n"}
        with mock.patch.object(self.tc, "user_reset", reset), \
                mock.patch.object(self.tc.agents, "start", return_value=fake_revision(res)), \
                mock.patch.object(self.tc.memory, "collect"):
            rc = self.tc.revise(self.cfg, self.pool, "1", "user", "drop item 2")
        self.assertEqual(rc, 0)
        if seen.get("issuer"):
            self.assertEqual(git(self.proj, "branch", "--list", "t/1-cases").strip(), "t/1-cases",
                             "the issuer that started after the ready write lost its verifier's cases")
            self.assertEqual(git(self.proj, "rev-parse", "t/1-cases"), seen["cases"])
        else:
            self.assertEqual(git(self.proj, "branch", "--list", "t/1-cases"), "")

    def test_a_live_issuer_keeps_the_drop_to_itself_on_a_worker_revision(self):
        """A ticket that is not running whose lock is held (its issuer is still exiting, or one just
        started): the revision is written and the drop is left to the issuer (cases_thrown_out)."""
        from core import ticketlock
        held = ticketlock.take(self.cfg, "1")
        self.addCleanup(os.close, held)
        res = {"kind": "revised", "ticket": {"acceptance": ["b"]}, "cases_wrong": True, "note": "n"}
        with mock.patch.object(self.tc.agents, "start", return_value=fake_revision(res)), \
                mock.patch.object(self.tc.memory, "collect"):
            rc = self.tc.revise(self.cfg, self.pool, "1", "worker", "x")
        self.assertEqual(rc, 0)
        self.assertEqual(self.snap().ticket("1")["cases"], None)
        self.assertEqual(git(self.proj, "branch", "--list", "t/1-cases").strip(), "t/1-cases")


class LockTakeRetries(LoopCase):
    """U2: ticketlock.take and take_keeper wait about a second for a lock another process holds for
    a moment (the controller's held() probe) instead of failing at once; held() itself does not wait."""

    def setUp(self):
        super().setUp()
        from core.config import Config
        self.cfg = Config(self.proj)

    def hold(self, path, seconds):
        code = ("import fcntl, sys, time; fh = open(sys.argv[1], 'a'); fcntl.flock(fh, fcntl.LOCK_EX); "
                "print('held', flush=True); time.sleep(float(sys.argv[2]))")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        proc = subprocess.Popen([sys.executable, "-c", code, path, str(seconds)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.wait(timeout=10), proc.stdout.close()))
        self.assertEqual(proc.stdout.readline().strip(), "held")

    def test_take_waits_out_a_probe(self):
        from core import ticketlock
        for take, path in ((lambda: ticketlock.take(self.cfg, "1"), ticketlock.path(self.cfg, "1")),
                           (lambda: ticketlock.take_keeper(self.cfg), ticketlock.keeper_path(self.cfg))):
            with self.subTest(path=path):
                self.hold(path, 0.05)
                fd = take()
                self.assertIsNotNone(fd, "a lock held for 50 ms made take() give up")
                os.close(fd)

    def test_held_does_not_wait(self):
        from core import ticketlock
        self.hold(ticketlock.path(self.cfg, "1"), 3)
        started = time.monotonic()
        self.assertTrue(ticketlock.held(self.cfg, "1"))
        self.assertLess(time.monotonic() - started, 0.5)


class ReviseChecksTheMergedTicket(LoopCase):
    """U9: a 'revised' hand-in is refused (nothing written) when the ticket's code already sits in
    its target (core.merged.in_target) or when it would make the ticket fail a new ticket's check."""

    def setUp(self):
        super().setUp()
        import ticket_creator
        from core.config import Config
        self.tc, self.cfg = ticket_creator, Config(self.proj)

    def test_a_ticket_whose_branch_is_in_its_target_is_refused(self):
        base = git(self.proj, "rev-parse", "main")
        git(self.proj, "branch", "t/1", "main")
        git(self.proj, "commit", "-q", "--allow-empty", "-m", "the ticket's work")
        git(self.proj, "branch", "-f", "t/1", "HEAD")
        git(self.proj, "branch", "int/g1", "t/1")
        git(self.proj, "reset", "-q", "--hard", base)
        self.add(1, state="stuck", group="g1", target="int/g1", branch_base={"t/1": base})
        before = self.snap().ticket("1")
        res = {"kind": "revised", "ticket": {"acceptance": ["b"]}, "note": "n"}
        with self.assertRaises(self.tc.dagedit.Refused):
            self.tc.apply_revised(self.cfg, self.pool, "1", "worker", res, "revise-x")
        self.assertEqual(self.snap().ticket("1"), before)

    def test_a_revision_that_breaks_a_new_ticket_check_is_refused(self):
        self.add(1, state="stuck", token_estimate=1000)
        before = self.snap().ticket("1")
        for bad in ({"acceptance": []}, {"complexity": "hard"}, {"token_estimate": -3}, {"title": " "}):
            with self.subTest(bad=bad):
                res = {"kind": "revised", "ticket": bad, "note": "n"}
                with self.assertRaises(self.tc.dagedit.Refused):
                    self.tc.apply_revised(self.cfg, self.pool, "1", "worker", res, "revise-x")
                self.assertEqual(self.snap().ticket("1"), before)

    def test_an_old_ticket_missing_a_field_can_still_be_revised(self):
        self.add(1, state="stuck")          # no token_estimate: older than that rule
        res = {"kind": "revised", "ticket": {"acceptance": ["b"]}, "note": "n"}
        self.assertEqual(self.tc.apply_revised(self.cfg, self.pool, "1", "worker", res, "revise-x"),
                         {"acceptance": ["b"]})


class OldValueTestsListed(LoopCase):
    """A new ticket whose acceptance changes a quoted literal from an old value lists every test file
    under the project's tests that asserts the old value in "updates_tests", or declines it with a
    reason in "updates_tests_declined"; otherwise check_new returns it to the opener."""

    def setUp(self):
        super().setUp()
        import ticket_creator
        from core.config import Config
        self.tc = ticket_creator
        os.makedirs(os.path.join(self.proj, "tests"))
        os.makedirs(os.path.join(self.proj, "web"))
        for rel, text in (("tests/test_home.py", "assert '#stHomeWindowRow' in page\n"),
                          ("tests/test_pool.py", "assert '超支說明舊字' in page\n"),
                          ("web/home.js", "row = '#stHomeWindowRow'\n"),
                          ("tests/test_other.py", "assert 'unrelated' in page\n")):
            with open(os.path.join(self.proj, rel), "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "tests")
        self.cfg = Config(self.proj)

    def hand_in(self, acceptance, **extra):
        t = {"key": "new-1", "title": "t", "objective": "o", "acceptance": acceptance,
             "needs_verifier": True, "complexity": "simple", "token_estimate": 1000}
        t.update(extra)
        return {"kind": "tickets", "tickets": [t], "dag": {"new-1": {"depends_on": [], "group": "new-g1"}}}

    def problems(self, result):
        return self.tc.check_new(result, self.snap(), self.cfg)

    def test_an_unlisted_test_of_the_old_value_returns_the_ticket(self):
        for acc in ("the home row's id changes from `#stHomeWindowRow` to `#stHomeWin`",
                    "the row is `#stHomeWin` instead of `#stHomeWindowRow`",
                    "首頁那列的 id「#stHomeWindowRow」改成「#stHomeWin」"):
            with self.subTest(acc=acc):
                got = self.problems(self.hand_in([acc]))
                self.assertEqual(len(got), 1, got)
                self.assertIn("#stHomeWindowRow", got[0])
                self.assertIn("tests/test_home.py", got[0])
                self.assertNotIn("web/home.js", got[0])
                self.assertIn("updates_tests_declined", got[0])

    def test_chinese_quotes_and_a_declared_old_value(self):
        got = self.problems(self.hand_in(["超支說明從「超支說明舊字」換成「超支說明新字」"]))
        self.assertTrue(got and "tests/test_pool.py" in got[0], got)
        ut = [{"path": "tests/test_other.py", "acceptance": "x", "old": "超支說明舊字"}]
        got = self.problems(self.hand_in(["x"], updates_tests=ut))
        self.assertTrue(got and "tests/test_pool.py" in got[0], got)

    def test_listed_or_declined_tests_pass(self):
        acc = ["the home row's id changes from `#stHomeWindowRow` to `#stHomeWin`"]
        ut = [{"path": "tests/test_home.py::Home::test_row", "acceptance": acc[0], "old": "#stHomeWindowRow"}]
        self.assertEqual(self.problems(self.hand_in(acc, updates_tests=ut)), [])
        no = [{"path": "tests/test_home.py", "why": "it asserts the desktop page, which keeps the old id"}]
        self.assertEqual(self.problems(self.hand_in(acc, updates_tests_declined=no)), [])
        self.assertIn("updates_tests_declined", self.tc.EDITABLE)

    def test_a_declined_entry_needs_a_reason(self):
        acc = ["the home row's id changes from `#stHomeWindowRow` to `#stHomeWin`"]
        for bad in ([{"path": "tests/test_home.py"}], [{"path": "tests/test_home.py", "why": " "}],
                    "tests/test_home.py"):
            with self.subTest(bad=bad):
                got = self.problems(self.hand_in(acc, updates_tests_declined=bad))
                self.assertTrue(any("updates_tests_declined" in p for p in got), got)

    def test_plain_quotes_without_a_change_are_not_checked(self):
        self.assertEqual(self.problems(self.hand_in(["the page shows `#stHomeWindowRow` with the total"])), [])

    def test_the_file_list_is_capped_with_a_note(self):
        cap = getattr(self.tc, "OLD_VALUE_FILES", 20)
        for k in range(cap + 3):
            with open(os.path.join(self.proj, "tests", "test_many_%02d.py" % k), "w") as fh:
                fh.write("assert 'oldLabelText' in page\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "many")
        got = self.problems(self.hand_in(["the label reads `newLabelText` instead of `oldLabelText`"]))
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0].count("tests/test_many_"), cap)
        self.assertIn("3 more", got[0])


class UpdatesTestsFolderEntry(LoopCase):
    """Issue #91: one updates_tests / updates_tests_declined entry whose path ends in `/` covers
    every test file under that folder (core.cases.entry_covers), may carry the command that
    regenerates them, and reaches the worker as one entry."""

    ITEM = "the quota field reads `quotaLeftNew` instead of `quotaRemainingOld`"
    SENTENCE = ("An entry whose path ends in `/` names every test file under that folder; when it carries a "
                "`command`, run that command to regenerate those files instead of editing them by hand.")

    def setUp(self):
        super().setUp()
        import ticket_creator
        from core.config import Config
        self.tc = ticket_creator
        conf = os.path.join(self.proj, "board", "config.json")
        with open(conf) as fh:
            data = json.load(fh)
        data.setdefault("tests", {})["roots"] = ["cases", "demo"]
        with open(conf, "w") as fh:
            json.dump(data, fh, indent=2)
        os.makedirs(os.path.join(self.proj, "demo", "expected"))
        os.makedirs(os.path.join(self.proj, "tests"), exist_ok=True)
        for k in range(50):
            with open(os.path.join(self.proj, "demo", "expected", "case_%02d.txt" % k), "w") as fh:
                fh.write("quotaRemainingOld: 3\n")
        with open(os.path.join(self.proj, "tests", "test_x.py"), "w") as fh:
            fh.write("assert 'quotaRemainingOld' in page\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "snapshots")
        self.cfg = Config(self.proj)

    def ticket(self, **extra):
        t = {"key": "new-1", "title": "t", "objective": "o", "acceptance": [self.ITEM],
             "needs_verifier": True, "complexity": "simple", "token_estimate": 1000}
        t.update(extra)
        return t

    def problems(self, **extra):
        res = {"kind": "tickets", "tickets": [self.ticket(**extra)],
               "dag": {"new-1": {"depends_on": [], "group": "new-g1"}}}
        return self.tc.check_new(res, self.snap(), self.cfg)

    def folder(self, **extra):
        return dict({"path": "demo/expected/", "acceptance": self.ITEM, "command": "make snapshots"}, **extra)

    def file_entry(self):
        return {"path": "tests/test_x.py", "acceptance": self.ITEM}

    def test_1_a_folder_entry_covers_the_files_under_it(self):
        self.assertEqual(self.problems(updates_tests=[self.folder(), self.file_entry()]), [])
        self.assertEqual(self.problems(updates_tests=[self.file_entry()], updates_tests_declined=[
            {"path": "demo/expected/", "why": "regenerated by make snapshots"}]), [])
        got = self.problems(updates_tests=[self.file_entry()])
        self.assertEqual(len(got), 1, got)
        self.assertIn("demo/expected/case_00.txt", got[0])
        self.assertIn("demo/expected/case_19.txt", got[0])
        self.assertNotIn("demo/expected/case_20.txt", got[0])
        self.assertIn("30 more", got[0])

    def test_1_a_command_must_be_non_empty_text(self):
        for bad in ("", 5):
            with self.subTest(command=bad):
                got = self.problems(updates_tests=[self.folder(command=bad)])
                self.assertTrue(any("updates_tests" in p and "command" in p for p in got), got)

    def test_2_a_sibling_folder_with_the_same_prefix_is_not_covered(self):
        os.makedirs(os.path.join(self.proj, "demo", "expected-old"))
        with open(os.path.join(self.proj, "demo", "expected-old", "case_00.txt"), "w") as fh:
            fh.write("quotaRemainingOld: 3\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "old snapshots")
        got = self.problems(updates_tests=[self.folder(), self.file_entry()])
        self.assertEqual(len(got), 1, got)
        self.assertIn("demo/expected-old/case_00.txt", got[0])
        self.assertNotIn("demo/expected/case_", got[0])

    def test_4_the_worker_sees_one_entry_and_its_command(self):
        import string
        import ticket_issuer
        from core import agents
        t = dict(self.ticket(updates_tests=[self.folder(), self.file_entry()]), id="1")
        fields = {f for _, f, _, _ in string.Formatter().parse(agents.raw("worker.md")) if f}
        values = {f: "VALUE_%s" % f for f in fields}
        values["ticket_json"] = json.dumps(ticket_issuer._brief(t), indent=2, ensure_ascii=False)
        text = agents.render("worker.md", values)
        self.assertEqual(text.count('"path": "demo/expected/"'), 1)
        self.assertIn('"command": "make snapshots"', text)
        self.assertNotIn("demo/expected/case_", text)
        self.assertIn(self.SENTENCE, " ".join(text.split()))


if __name__ == "__main__":
    unittest.main()
