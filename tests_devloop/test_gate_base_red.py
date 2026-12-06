"""#64 and #65: what a pre-merge gate may hold against a ticket.

#64: a worker's unit test that is red on the ticket's base (the target head the round started from)
in the same way is not the ticket's red: the ticket is not sent back for it, and the group gets one
page naming those tests. A test the base does not have, or that fails there in another way, still
counts.

#65: rows a project runner wrote for work its own deadline kept out ("not started", "stopped at the
deadline"), in a run that ended at or just before its limit, are not red; the round is a free
`unfinished` round and its feedback says it was a timeout. The run's limit is the one the test
interface enforced (tests.timeout_seconds.<command> when smaller than the caller's).

#77: the round after an `unfinished` one runs only the ids that did not pass (the others are
carried over unless the code they cover changed), and the same test limit cutting a gate
devloop.max_unfinished_rounds rounds in a row stops the ticket with one page.

#78: the test runs of those free rounds do not use up devloop.issuer_timeout_seconds, and a run the
issuer's time left cut says where that time went.
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git  # noqa: E402

sys.path.insert(0, LOOP)
from core import testrun  # noqa: E402

HOME = os.path.dirname(LOOP)
FIXTURE = os.path.join(HOME, "tests", "fixtures", "project")


def out(status, rows=(), **kw):
    rows = list(rows)
    return testrun.Outcome(status, failures=[r for r in rows if r["status"] in ("fail", "error")],
                           rows=rows, **kw)


class DeadlineRowsAreNotRed(unittest.TestCase):
    """#65: the rows of a runner that stopped at its own deadline."""

    # the rows a project runner that stops at its own deadline wrote (issue #65), with no `finished: false`
    LAYERS = [{"id": "test_browsers_log", "status": "error", "message": "not started", "exception": None},
              {"id": "test_browsers_report", "status": "error", "exception": None,
               "message": "layer test_browsers_report: rc None, 0 row(s), 0.0 s, stopped at the deadline"},
              {"id": "test_scenarios_browser", "status": "error", "exception": None,
               "message": "phase 20 (test_scenarios_browser): not started"}]

    def test_not_started_and_stopped_at_the_deadline_say_the_run_did_not_finish(self):
        for row in self.LAYERS:
            self.assertTrue(testrun.row_unfinished(row, cut=True), row)
            self.assertTrue(testrun.row_unfinished(row, advisory=True), row)
            self.assertFalse(testrun.row_unfinished(row), row)   # a run that finished in time: red
        for row in ({"id": "a", "status": "fail", "exception": "AssertionError",
                     "message": "AssertionError: the job was not started"},
                    {"id": "a", "status": "error", "message": "ValueError: deadline must be a date",
                     "exception": "ValueError"}):
            self.assertFalse(testrun.row_unfinished(row, cut=True), row)

    def test_a_run_that_stopped_itself_just_before_its_limit_was_cut(self):
        passed = [{"id": "test_browsers_loading", "status": "pass"}]
        v = testrun.classify(out(testrun.RED, passed + self.LAYERS, elapsed=1690.0, timeout=1800))
        self.assertEqual((v.kind, v.red, v.ids(v.unfinished)),
                         (testrun.NOT_FINISHED, [], [r["id"] for r in self.LAYERS]))
        # a real failure in the same run still counts; the layers are named apart
        bad = {"id": "test_x.C.test_y", "status": "fail", "exception": "AssertionError", "message": "x"}
        v = testrun.classify(out(testrun.RED, passed + self.LAYERS + [bad], elapsed=1690.0, timeout=1800))
        self.assertEqual((v.kind, v.ids(v.red), len(v.unfinished)), (testrun.RED, ["test_x.C.test_y"], 3))

    def test_a_run_that_ended_well_before_its_limit_is_red(self):
        v = testrun.classify(out(testrun.RED, self.LAYERS, elapsed=600.0, timeout=1800))
        self.assertEqual((v.kind, len(v.red)), (testrun.RED, 3))

    def test_the_margin_is_a_tenth_of_the_limit_at_most_three_minutes(self):
        self.assertEqual([testrun.cut_margin(x) for x in (5, 60, 1800, 3600, 7200)], [0, 6, 180, 180, 180])
        row = dict(self.LAYERS[0])
        for elapsed, cut in ((53.9, False), (54.0, True)):
            v = testrun.classify(out(testrun.RED, [row], elapsed=elapsed, timeout=60))
            self.assertEqual(v.kind, testrun.NOT_FINISHED if cut else testrun.RED, elapsed)

    def test_the_limit_is_the_one_the_test_interface_enforced(self):
        # tests.timeout_seconds.run (600) is under the caller's 1000 s: testiface runs it for 600 s
        cfg = mock.Mock(home=HOME, raw={"tests": {"timeout_seconds": {"run": 600}}}, env=lambda **kw: {})
        with mock.patch.object(testrun.osx, "run", lambda *a, **kw: testrun.osx.Result(1, "", "")):
            got = testrun.run(cfg, "/nowhere", "run", ["a"], timeout=1000, limit="the caller's")
        self.assertEqual((got.timeout, got.limit), (600, "tests.timeout_seconds.run"))
        cfg.raw = {}
        with mock.patch.object(testrun.osx, "run", lambda *a, **kw: testrun.osx.Result(1, "", "")):
            got = testrun.run(cfg, "/nowhere", "run", ["a"], timeout=1000, limit="the caller's")
        self.assertEqual((got.timeout, got.limit), (1000, "the caller's"))


class FixtureRunnerDeadline(unittest.TestCase):
    """#65: the shipped fixture runner's `deadline` arm writes the shape a project runner that stops
    at its own deadline must write (`finished: false`); through the real test interface the run is
    not finished, not red, however early it ended."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="deadline-fixture-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.proj = os.path.join(self.tmp, "proj")
        shutil.copytree(FIXTURE, self.proj)

    def test_rows_kept_out_by_the_runners_deadline_are_not_red(self):
        proj = self.proj
        cfg = mock.Mock(home=HOME, raw={}, env=lambda **kw: dict(
            os.environ, KEEPDAG_HOME=HOME, KEEPDAG_ROOT=proj, KEEPDAG_TEST_FAKE_RUN="deadline",
            **{k: str(v) for k, v in kw.items() if v is not None}))
        got = testrun.run(cfg, proj, "run", ["browser:safari:a", "browser:safari:b", "browser:safari:c"],
                          timeout=300, keep_dir=os.path.join(self.tmp, "out"))
        self.assertEqual(got.status, testrun.RED, got.detail)
        self.assertEqual([r.get("finished") for r in got.rows], [None, False, False], got.rows)
        v = testrun.classify(got)
        self.assertEqual((v.kind, v.red, v.ids(v.unfinished)),
                         (testrun.NOT_FINISHED, [], ["browser:safari:b", "browser:safari:c"]))


class StrictTimeoutText(unittest.TestCase):
    """#65: a case or unit run that did not finish is fed back as a timeout, free, not as red."""

    def issuer(self):
        import ticket_issuer
        iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        iss.id, iss._free = "638", None
        return iss

    def test_the_feedback_says_timeout_and_names_the_rows(self):
        iss = self.issuer()
        v = testrun.classify(out(testrun.RED, DeadlineRowsAreNotRed.LAYERS, elapsed=1690.0, timeout=1800))
        v.budget = (1800, "tests.timeout_seconds.run")
        text = iss.strict("unit tests (test_browsers)", v)
        self.assertEqual(iss._free, "unfinished")
        self.assertIn("timeout", text)
        self.assertIn("1800 s, tests.timeout_seconds.run", text)
        self.assertIn("test_browsers_log", text)
        self.assertIn("not counted as red", text)
        self.assertNotIn("failing", text)


class BaseRedVerdicts(unittest.TestCase):
    """#64: testrun.red_before, the one rule for 'this failure was there before the ticket'."""

    def test_the_same_failure_on_the_base(self):
        mine = {"id": "test_s.A.test_x", "status": "fail", "exception": "AssertionError", "message": "1 != 2"}
        base = [{"id": "test_s.A.test_x", "status": "fail", "exception": "AssertionError", "message": "1 != 3"}]
        self.assertTrue(testrun.red_before(mine, base, same=True))
        self.assertTrue(testrun.red_before(mine, [dict(base[0], id="test_s")], same=True))
        self.assertFalse(testrun.red_before(mine, [dict(base[0], id="test_s.B")], same=True))

    def test_a_test_the_base_lacks_or_that_fails_there_otherwise_counts(self):
        mine = {"id": "test_s.A.test_new", "status": "fail", "exception": "AssertionError", "message": "x"}
        missing = {"id": "test_s.A.test_new", "status": "error", "exception": "AttributeError",
                   "message": "AttributeError: type object 'A' has no attribute 'test_new'"}
        self.assertFalse(testrun.red_before(mine, [missing], same=True))
        self.assertTrue(testrun.red_before(mine, [missing]))          # the affected run: any red there
        err = {"id": "t.A.test_e", "status": "error", "exception": "AttributeError",
               "message": "AttributeError: module 'pad' has no attribute 'total'"}
        self.assertFalse(testrun.red_before(err, [missing], same=True))
        self.assertTrue(testrun.red_before(err, [dict(err, message="AttributeError: module 'pad' has no "
                                                                   "attribute 'total'")], same=True))
        # numbers in an error's message (addresses, counts, times) do not make it another error
        self.assertTrue(testrun.red_before(dict(err, message="OSError: port 18960 at 0x7f3a busy"),
                                           [dict(err, message="OSError: port 18961 at 0x7f9c busy")],
                                           same=True))


class BaseRedUnitTests(LoopCase):
    """#64 end to end: the worker's unit tests through the issuer and the fake project tests."""

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids

    def existing(self, files):
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(self.proj, rel)), exist_ok=True)
            with open(os.path.join(self.proj, rel), "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "an old test that is red already")

    def run_one(self, files, rounds=1):
        self.config(max_rounds=rounds)
        self.add(1, needs_verifier=False)
        self.env["FAKE_WORKER_FILES"] = json.dumps(files)
        self.plan(worker={"1": ["write_files"] * rounds})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def runs(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def base_pages(self):
        return [row for row in self.snap().inbox.values() if "base_red" in row]

    def test_a_unit_test_red_on_the_base_too_does_not_send_the_worker_back(self):
        self.existing({"tests/test_old_1.py": "FAIL\n"})
        t = self.run_one({"tests/test_old_1.py": "FAIL\n# the worker touched this file\n"})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t.get("feedback"))
        self.assertEqual(self.runs(), [["test_old_1"], ["test_old_1"]])   # the branch, then the base
        ev = [h for h in t["history"] if h["event"] == "unit tests red on the base too"]
        self.assertEqual(ev[0]["ids"], ["test_old_1"], t["history"])
        pages = self.base_pages()
        self.assertEqual(len(pages), 1, self.snap().inbox)
        self.assertEqual((pages[0]["kind"], pages[0]["ref"], pages[0]["base_red"]),
                         ("decision", "g1", ["test_old_1"]))
        self.assertIn("red on int/g1 before #1", pages[0]["text"])

    def test_a_new_unit_test_the_base_lacks_still_counts(self):
        t = self.run_one({"tests/test_unit_1.py": "FAIL\n"})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t.get("feedback"))
        self.assertIn("1 failing", t["feedback"][-1])
        self.assertEqual(self.runs(), [["test_unit_1"], ["test_unit_1"]])
        self.assertEqual(self.base_pages(), [])

    def test_a_test_that_skips_on_the_base_is_not_red_there(self):
        # the base run's rows are read as every gate reads a run (classify): in a red base run a
        # skip is no red there (test_old_more fails on both and is not the ticket's)
        self.existing({"src/pad.py": 'LABEL = "Total amount"\n',
                       "tests/test_old_pad.py": '# skips while ["src/pad.py", "Total amount"]\n'
                                                '# expects ["src/pad.py", "Total amount"]\n',
                       "tests/test_old_more.py": '# about "Total amount"\nFAIL\n'})
        t = self.run_one({"src/pad.py": 'LABEL = "Sum"\n'})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t["history"])
        fb = t["feedback"][-1]
        self.assertIn("- test_old_pad: AssertionError", fb)
        self.assertNotIn("- test_old_more", fb)
        self.assertEqual([sorted(r) for r in self.runs()], [["test_old_more", "test_old_pad"]] * 2)
        ev = [h for h in t["history"] if h["event"] == "affected tests red on the base too"]
        self.assertEqual(ev[0]["ids"], ["test_old_more"], t["history"])


class BaseRedPageOncePerGroup(LoopCase):
    """#64: one page per group for the tests red on its integration branch, not one per ticket."""

    def issuer(self, ident):
        import ticket_issuer
        from core.config import Config
        iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        iss.cfg, iss.pool, iss.id, iss.target = Config(self.proj), self.pool, str(ident), "int/g7"
        iss.run_stamp = None
        return iss

    def test_two_members_with_the_same_base_red_give_one_page(self):
        for n in (1, 2):
            self.add(n, group="g7", state="running")
        self.issuer(1).note_base_red(["test_s.A.test_x", "test_i.G.test_y"], "a" * 40)
        self.issuer(2).note_base_red(["test_i.G.test_y", "test_s.A.test_x"], "b" * 40)
        pages = [row for row in self.snap().inbox.values() if "base_red" in row]
        self.assertEqual(len(pages), 1, pages)
        self.assertEqual((pages[0]["ref"], pages[0]["kind"]), ("g7", "decision"))
        self.assertIn("red on int/g7 before #1", pages[0]["text"])
        self.assertIn("test_s.A.test_x", pages[0]["text"])
        # a test that turns red later is paged on its own, the known ones not again
        self.issuer(2).note_base_red(["test_s.A.test_x", "test_n.N.test_z"], "c" * 40)
        pages = [row for _, row in sorted(self.snap().inbox.items()) if "base_red" in row]
        self.assertEqual([p["base_red"] for p in pages], [["test_i.G.test_y", "test_s.A.test_x"],
                                                          ["test_n.N.test_z"]])
        for n in ("1", "2"):
            ev = [h for h in self.snap().ticket(n)["history"] if h["event"] == "unit tests red on the base too"]
            self.assertTrue(ev, n)


class PassedIds(unittest.TestCase):
    """#77: testrun.passed_ids, which ids of a cut run passed (and need not run again)."""

    def test_only_ids_whose_every_row_passed_and_finished(self):
        rows = [{"id": "test_a.A.test_1", "status": "pass"}, {"id": "test_a.A.test_2", "status": "skip"},
                {"id": "test_b.B.test_1", "status": "pass"},
                {"id": "test_b.B.test_2", "status": "error", "finished": False, "message": "not started"},
                {"id": "test_c", "status": "error", "finished": False, "message": "stopped at the deadline"},
                {"id": "test_e.E.test_1", "status": "pass", "finished": False}]
        self.assertEqual(testrun.passed_ids(["test_a", "test_b", "test_c", "test_d", "test_e"], rows), ["test_a"])
        # a row over a coarser id covers it, both ways
        self.assertEqual(testrun.passed_ids(["test_a.A.test_1", "test_b.B"], rows), ["test_a.A.test_1"])


IDS = ["test_a", "test_b", "test_c"]
CUT = "tests.timeout_seconds.run"


def cut_run(ids, passed=(), elapsed=1790.0, limit=1800):
    """A run of `ids` its 1800 s test limit cut: `passed` passed, the rest marked finished false."""
    rows = [{"id": i, "status": "pass"} if i in passed else
            {"id": i, "status": "error", "finished": False, "message": "not started", "exception": None}
            for i in ids]
    return out(testrun.RED if len(passed) < len(ids) else testrun.GREEN, rows, elapsed=elapsed,
               timeout=limit, limit=CUT if limit else None)


def green_run(ids, elapsed=300.0):
    return out(testrun.GREEN, [{"id": i, "status": "pass"} for i in ids], elapsed=elapsed, timeout=1800, limit=CUT)


class UnfinishedRounds(LoopCase):
    """#77 and #78 on the issuer's unit gate, round after round: a round whose run a test limit cut
    is resumed (the ids that passed are carried over unless the code they cover changed), the same
    limit cutting it max_unfinished_rounds rounds in a row stops the ticket with one page, and the
    test time of those free rounds does not use up devloop.issuer_timeout_seconds."""

    FILES = {"src/pad.py": "def total_amount(x):\n    return x\n\n\ndef unrelated_helper(y):\n    return y\n",
             "cases/test_a.py": "from src.pad import total_amount\n",
             "cases/test_b.py": "# b\n", "cases/test_c.py": "# c\n"}

    def setUp(self):
        super().setUp()
        import ticket_issuer
        self.ti = ticket_issuer
        self.config(issuer_timeout_seconds=20000, agent_timeout_seconds=3000)
        self.commit(self.FILES, "pad and its tests")
        self.add(1)
        self.iss = self.issuer()
        self.runs, self.answers = [], []
        patcher = mock.patch.object(ticket_issuer.testrun, "run", side_effect=self.fake_run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def commit(self, files, message):
        for path, text in files.items():
            full = os.path.join(self.proj, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", message)
        return git(self.proj, "rev-parse", "HEAD")

    def issuer(self):
        from core.config import Config
        from core.gitx import Git
        iss = self.ti.Issuer.__new__(self.ti.Issuer)
        iss.cfg, iss.pool, iss.id, iss.wt = Config(self.proj), self.pool, "1", self.proj
        iss.repo, iss.target, iss.branch, iss.worker_ok = Git(self.proj), "main", "t/1", False
        iss.cases_branch = "t/1-cases"
        iss.started = time.time()
        iss.deadline = iss.started + iss.cfg.issuer_timeout_seconds
        iss.started_agents, iss.test_waited, iss.pending = [], 0.0, []
        # the project's select: a test file to its module id, any other file unmapped
        iss.select = lambda paths: ([p[len("cases/"):-3] for p in paths if p.startswith("cases/")],
                                    [p for p in paths if not p.startswith("cases/")], None)
        return iss

    def fake_run(self, cfg, root, command, ids=(), timeout=None, keep_dir=None, limit=None):
        self.runs.append(list(ids))
        got = self.answers.pop(0)(list(ids))
        if got.elapsed:          # the run took its time: the issuer's clock moves on that much
            self.iss.started -= got.elapsed
            self.iss.deadline = self.iss._deadline - got.elapsed
        return got

    def start_round(self, n):
        def change(tx):
            t = tx.ticket("1")
            t["state"], t["round"] = "running", n
            t["round_log"] = [] if n == 1 else list(self.ti.round_log(t))
            tx.put_ticket(t)
        self.pool.update(change, "test: round %d" % n)
        self.iss._round_no, self.iss._gates, self.iss._unfinished, self.iss._carried = n, {}, None, {}
        self.iss._free, self.iss._round_tested, self.iss._round_runs = None, 0.0, 0

    def round(self, n, answer, ids=IDS):
        """Round n of the unit gate on `ids`, its run answered by answer(ids run); the feedback (None:
        the gate passed) is written as the issuer writes it."""
        self.start_round(n)
        self.answers.append(answer)
        fb = self.iss.unit_run(list(ids))
        if fb is not None:
            self.iss.save(lambda x: self.iss._fed_back(x, n, fb, []), "round %d feedback" % n)
        return fb

    def ticket(self):
        return self.snap().ticket("1")

    def events(self, name):
        return [h for h in self.ticket()["history"] if h["event"] == name]

    def test_the_next_round_runs_only_what_did_not_pass_and_its_verdict_covers_all(self):
        self.config(max_unfinished_rounds=None)
        self.iss.cfg = self.issuer().cfg
        sha = git(self.proj, "rev-parse", "HEAD")
        fb = self.round(1, lambda ids: cut_run(ids, passed=["test_a"]))
        self.assertIn("timeout", fb)
        self.assertIn("the next round runs only the 2 id(s) that did not pass", fb)
        entry = self.ticket()["round_log"][-1]
        self.assertEqual((entry["free"], entry["unfinished"]["passed"]["unit"]), ("unfinished", {"test_a": [1, sha]}))
        self.assertEqual(self.round(2, lambda ids: green_run(ids)), None)
        self.assertEqual(self.runs, [IDS, ["test_b", "test_c"]])
        ev = self.events("tests carried over")
        self.assertEqual((ev[-1]["gate"], ev[-1]["ids"], ev[-1]["from"]),
                         ("unit", ["test_a"], [{"round": 1, "sha": sha[:12], "count": 1}]))
        self.assertEqual(self.iss._carried, {"unit": [{"round": 1, "sha": sha, "count": 1, "ids": ["test_a"]}]})
        # the gate's verdict is for the whole selection: the carried id is a pass row marked so
        self.start_round(3)
        self.ticket_free(2)
        self.answers.append(lambda ids: green_run(ids))
        v = self.iss.gate_run("unit", IDS, least=1)
        self.assertEqual(v.kind, testrun.GREEN)
        self.assertEqual(sorted(r["id"] for r in v.out.rows), IDS)
        self.assertEqual([r for r in v.out.rows if r.get("carried")],
                         [{"id": "test_a", "status": "pass", "carried": {"round": 1, "sha": sha}}])

    def ticket_free(self, n):
        """Make round n's round_log entry the round-1 one again (a free unfinished round), so round
        n + 1 resumes from it."""
        def change(tx):
            t = tx.ticket("1")
            first = dict(t["round_log"][0], round=n)
            t["round_log"] = list(t["round_log"]) + [first]
            tx.put_ticket(t)
        self.pool.update(change, "test: round %d unfinished" % n)

    def test_without_the_change_every_round_runs_the_whole_selection(self):
        # the round before was not unfinished: nothing is carried over
        self.config(max_unfinished_rounds=None)
        self.iss.cfg = self.issuer().cfg
        self.round(1, lambda ids: cut_run(ids, passed=["test_a"]))
        self.pool.update(lambda tx: tx.put_ticket(dict(tx.ticket("1"), round_log=[
            dict(tx.ticket("1")["round_log"][0], free=None)])), "test: round 1 counted")
        self.round(2, lambda ids: green_run(ids))
        self.assertEqual(self.runs, [IDS, IDS])

    def test_a_changed_file_a_kept_test_covers_makes_it_run_again(self):
        self.config(max_unfinished_rounds=None)
        self.iss.cfg = self.issuer().cfg
        cases = [
            # (what changed between the rounds, what runs in round 2, carried, rerun why)
            ({"src/pad.py": self.FILES["src/pad.py"].replace("return y", "return y + 1")},
             ["test_b", "test_c"], ["test_a"], None),
            ({"src/pad.py": self.FILES["src/pad.py"].replace("return x", "return x + 1")},
             IDS, [], "the code they cover changed: test_a"),
            ({"cases/test_a.py": "from src.pad import total_amount  # changed\n"},
             IDS, [], "the code they cover changed: test_a"),
            ({"assets/style.css": "body { color: red; }\n"},
             IDS, [], "changed files that select does not map and that name no function or string: "
                      "assets/style.css"),
        ]
        for changed, runs, kept, why in cases:
            with self.subTest(changed=sorted(changed)):
                self.runs = []
                git(self.proj, "reset", "-q", "--hard", git(self.proj, "rev-list", "--max-parents=0", "HEAD"))
                self.commit(self.FILES, "pad and its tests")
                self.iss._memo = {}
                self.round(1, lambda ids: cut_run(ids, passed=["test_a"]))
                self.commit(changed, "the worker's next change")
                self.round(2, lambda ids: green_run(ids))
                self.assertEqual(self.runs, [IDS, runs])
                ev = self.events("tests carried over")[-1]
                self.assertEqual(ev["ids"], kept, ev)
                if why:
                    self.assertEqual(ev["rerun"], ["test_a"], ev)
                    self.assertIn(why, ev["why"])
                else:
                    self.assertNotIn("rerun", ev)

    def test_the_same_limit_twice_in_a_row_stops_the_ticket_with_one_page(self):
        self.round(1, lambda ids: cut_run(ids, passed=["test_a"], elapsed=1790.0))
        with self.assertRaises(self.ti.Stuck) as cm:
            self.round(2, lambda ids: cut_run(ids, passed=[], elapsed=1795.0))
        self.assertEqual(self.runs, [IDS, ["test_b", "test_c"]])
        exc = cm.exception
        self.assertEqual(exc.reason, "timeout")
        text = exc.text
        self.assertTrue(text.startswith(self.ti.TEST_LIMIT_HEAD), text)
        for part in ("stopped at its time limit of 1800 s (tests.timeout_seconds.run) in 2 round(s) in a row",
                     "devloop.max_unfinished_rounds", "all 3 selected id(s)",
                     "- round 1: ran 3 id(s) for 1790 s; 1 of them passed",
                     "- round 2: ran 2 id(s) (1 more carried over as passed) for 1795 s; 0 of them passed",
                     "these runs took 3585 s (59 min) in all",
                     # 3585 s for 1 passed id of 3: about 10755 s; plus a quarter, up to 5 minutes: 13500
                     "needs about 10755 s in one run: set tests.timeout_seconds.run to 13500"):
            self.assertIn(part, text)
        self.iss.stuck(exc.reason, exc.text, exc.page, exc.detail)
        t = self.ticket()
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "timeout"))
        pages = [p for p in self.snap().inbox.values() if str(p.get("ref")) == "1"]
        self.assertEqual(len(pages), 1, pages)
        self.assertEqual(pages[0]["kind"], "decision")
        self.assertIn("13500", pages[0]["text"])
        self.assertIn("raise the limit and retry", pages[0]["question"])
        self.assertEqual([o["action"] for o in pages[0]["options"]], ["retry", "revise", "cancel"])

    def test_no_page_when_off_or_when_the_issuers_own_time_cut_the_run(self):
        self.config(max_unfinished_rounds=None)
        self.iss.cfg = self.issuer().cfg
        for n in (1, 2, 3):
            self.assertIn("timeout", self.round(n, lambda ids: cut_run(ids, elapsed=1790.0)))
        self.assertEqual(self.ti.free_rounds(self.ticket(), self.ti.FREE_KINDS)["unfinished"], 3)
        self.config(max_unfinished_rounds=2)
        self.iss = self.issuer()
        self.round(1, lambda ids: cut_run(ids, elapsed=10.0, limit=None))   # the issuer's time left cut it
        self.assertIn("timeout", self.round(2, lambda ids: cut_run(ids, elapsed=10.0, limit=None)))
        self.assertEqual(self.ticket()["round_log"][-1]["unfinished"]["limit"], self.ti.ISSUER_LEFT)

    def test_unfinished_rounds_do_not_use_up_the_issuers_time(self):
        # 3 rounds of 1790 s test runs each: 5370 s of a 6000 s issuer; the worker still gets its 3000 s
        self.config(max_unfinished_rounds=None, issuer_timeout_seconds=6000)
        self.iss = self.issuer()
        for n in (1, 2, 3):
            self.round(n, lambda ids: cut_run(ids, elapsed=1790.0))
        self.assertEqual((self.iss.free_runs, int(self.iss.free_tested)), (3, 5370))
        self.assertGreater(self.iss.left(), 5900)
        self.iss.check_time()          # no timeout
        self.assertEqual(self.start_worker(), (3000, None))
        # the same runs cut by the issuer's own time count: the next worker gets what is left
        self.iss = self.issuer()
        self.round(1, lambda ids: cut_run(ids, elapsed=2500.0, limit=None))
        self.round(2, lambda ids: cut_run(ids, elapsed=2500.0, limit=None))
        self.assertEqual(self.iss.free_runs, 0)
        limit, name = self.start_worker()
        self.assertLess(limit, 1001)
        self.assertTrue(name.startswith(self.ti.ISSUER_LEFT + " (6000 s): "), name)
        self.assertIn("the issuer's own test runs 5000 s (2 run(s))", name)

    def start_worker(self):
        """(timeout, limit_name) the issuer would give a worker now."""
        with mock.patch.object(self.ti.agents, "start", return_value=mock.Mock()) as start, \
                mock.patch.object(self.ti.agents, "render", return_value="p"), \
                mock.patch.object(self.ti, "sandbox_check"), \
                mock.patch.object(self.ti.memory, "for_prompt", return_value=""), \
                mock.patch.object(self.ti.memory, "project_path", return_value=""):
            self.iss.start("worker", "worker.md", self.ticket(), 1, self.proj)
        return start.call_args[0][5], start.call_args.kwargs["limit_name"]


class UnfinishedRoundsLoop(LoopCase):
    """#77 end to end (controller, issuer, the fake test interface): a case run that the project's
    tests.timeout_seconds.run cuts in two rounds in a row stops the ticket with one page."""

    def test_a_case_run_its_test_limit_cuts_twice_stops_the_ticket_with_one_page(self):
        import ticket_issuer
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["timeout_seconds"] = {"run": 4}
        cfg["devloop"]["issuer_timeout_seconds"] = 600
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        git(self.proj, "commit", "-qam", "a 4 s test limit")
        self.env["FAKE_CASE_SLEEP"] = "30"
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"], t["stuck"]["reason"]), ("stuck", 2, "timeout"), t["history"])
        text = t["stuck"]["text"]
        self.assertTrue(text.startswith(ticket_issuer.TEST_LIMIT_HEAD), text)
        self.assertIn("time limit of 4 s (tests.timeout_seconds.run) in 2 round(s) in a row", text)
        self.assertIn("set tests.timeout_seconds.run to at least 300", text)
        first = t["round_log"][0]
        self.assertEqual((first["free"], first["unfinished"]["gate"], first["unfinished"]["seconds"]),
                         ("unfinished", "cases", 4), t["round_log"])
        pages = [p for p in self.snap().inbox.values() if str(p.get("ref")) == "1" and p.get("kind") == "decision"]
        self.assertEqual(len(pages), 1, pages)
        self.assertIn(ticket_issuer.TEST_LIMIT_HEAD, pages[0]["text"])


class IssuerTimeText(unittest.TestCase):
    """#78: a run the issuer's time left cut, and the issuer's own timeout, say what used the time."""

    class Agent:
        def __init__(self, role, began, ended, waited=0.0, slot_waited=0.0):
            self.role, self.began, self.ended, self.waited, self.slot_waited = role, began, ended, waited, slot_waited

    def issuer(self):
        import ticket_issuer
        self.ti = ticket_issuer
        iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        now = time.time()
        iss.cfg = mock.Mock(issuer_timeout_seconds=10800, agent_timeout_seconds=3600)
        iss.started, iss.test_waited = now - 10505, 0.0
        iss.deadline = iss.started + 10800
        iss.started_agents = [self.Agent("worker", now - 10400, now - 9400),
                              self.Agent("worker", now - 7000, now - 6000, waited=200.0),
                              self.Agent("verifier", now - 10400, now - 9900)]
        iss.tested, iss.test_runs = 7200.0, 5
        return iss

    def test_a_worker_the_issuers_time_cut_reads_as_the_issuers_limit(self):
        from core import agents
        iss = self.issuer()
        name = iss.issuer_left_name()
        text = agents.Hand("worker", None, None, True, "/x/agent-1.log", {},
                           timing=(295, name, 300.0, 0.0, 0.0)).problem()
        self.assertTrue(text.startswith(
            "worker ran out of time and was stopped: its limit was 295 s (the issuer's time left under "
            "devloop.issuer_timeout_seconds (10800 s): 10305 s of it went to agent runs 2300 s "
            "(verifier: 1 run(s), 500 s; worker: 2 run(s), 1800 s), the issuer's own test runs 7200 s "
            "(5 run(s)) and other work 805 s (the opener's revisions, git, worktrees); this run got only "
            "what was left)"), text)
        # free unfinished test runs are named apart as not counted
        iss.free_tested, iss.free_runs = 5400.0, 3
        self.assertIn("; 5400 s in 3 test run(s) of free unfinished rounds did not count",
                      iss.issuer_left_name())

    def test_the_issuers_timeout_names_what_used_its_time(self):
        iss = self.issuer()
        iss.free_tested, iss.free_runs = 5400.0, 3
        iss.started -= 5400
        iss.deadline = time.time() - 1 - 5400 - 200     # past, with the waits and the free runs added
        with self.assertRaises(self.ti.Stuck) as cm:
            iss.check_time()
        self.assertIn("of which 0 s waiting for a slot (devloop.machine_slots), 200 s waiting for a quota "
                      "reset or a parked command and 5400 s in 3 test run(s) of free unfinished rounds, which "
                      "do not count; the time that counts went to agent runs 2300 s", cm.exception.text)
        self.assertIn("the issuer's own test runs 1800 s (2 run(s))", cm.exception.text)


class MaxUnfinishedRoundsConfig(LoopCase):
    def test_default_null_and_bad_values(self):
        from core.config import Config
        self.assertEqual(Config(self.proj).max_unfinished_rounds, 2)
        for good in (None, 1, 3):
            self.config(max_unfinished_rounds=good)
            self.assertEqual(Config(self.proj).max_unfinished_rounds, good)
        for bad in (0, -1, True, 2.5, "2"):
            with self.subTest(bad=bad):
                self.config(max_unfinished_rounds=bad)
                with self.assertRaises(Exception) as cm:
                    Config(self.proj)
                self.assertIn("devloop.max_unfinished_rounds", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
