"""#238 (GitHub issue #92): the main session's questions are inbox pages that block nothing and close
only when answered; every page ack records who answered what (answer {action, why, by})."""

import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git, own_origin  # noqa: E402
from core import osx, pages  # noqa: E402
from core import pool as pool_mod  # noqa: E402
from core.gitx import GitError  # noqa: E402

PREFIX = "main session asks: "
FP = "ab" * 32
HB = {"paths": ["docs/DECISIONS.md"],
      "lines": [{"file": "impl.py", "text": "z = 3  # FORBIDDEN_MARK", "patterns": ["FORBIDDEN_MARK"]}],
      "fingerprint": FP}


class AskPages(LoopCase):

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k, None)

    # ------------------------------------------------------------ helpers

    def commits(self):
        return int(git(self.pool_path, "rev-list", "--count", "HEAD"))

    def tickets_py(self, *args):
        return self.run_py("tickets.py", *args)

    def ask(self, *args):
        res = self.tickets_py("ask", *args)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        name = res.stdout.strip().splitlines()[-1]
        self.assertIn(name, self.snap().inbox)
        return name

    def page(self, name, ref, kind="decision", **extra):
        row = {"kind": kind, "ref": str(ref), "text": "t", "at": osx.now(), "acked": False}
        row.update(extra)
        self.pool.update(lambda tx: tx.write("inbox/%s.json" % name, row), "test: page %s" % name)

    def set_ticket(self, ident, **fields):
        def change(tx):
            t = tx.ticket(str(ident))
            t.update(fields)
            tx.put_ticket(t)
        self.pool.update(change, "test: #%s" % ident)

    def stuck(self, ident, **extra):
        self.add(ident, **extra)
        self.set_ticket(ident, state="stuck", round=3, stuck={"reason": "rounds", "text": "x"})

    def group(self, gid, members=("7",), member_state="merged", **g):
        for m in members:
            self.add(m, state=member_state, group=gid)
        git(self.proj, "branch", "int/%s" % gid)
        row = {"id": gid, "branch": "int/%s" % gid, "members": list(members), "fix_round": 0, "job": None}
        row.update(g)
        self.pool.update(lambda tx: tx.put_group(row), "test: group %s" % gid)

    def start_wait(self, *args):
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "tickets.py"), "wait"] + list(args),
                                cwd=self.proj, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
        self.addCleanup(self.stop, proc)
        return proc

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            proc.communicate(timeout=10)

    def answer_pages(self, snap=None):
        snap = snap or self.snap()
        return {n: r for n, r in snap.inbox.items() if str(r.get("ref")) == "answer"}

    def assert_answer(self, page, action, why, by):
        row = self.snap().inbox[page]
        self.assertTrue(row.get("acked"), row)
        self.assertEqual(row.get("acked_by"), by, row)
        self.assertEqual(row.get("answer"), {"action": action, "why": why, "by": by}, row)

    # ------------------------------------------------------------ item 1

    def test_item1_ask_refusals_write_nothing(self):
        n = self.commits()
        before = json.dumps(self.pool.snapshot().raw, sort_keys=True)
        res = self.tickets_py("ask", "--question", "Q")
        self.assertEqual(res.returncode, 2)
        self.assertIn("--default", res.stderr)
        for args in (("--question", "", "--default", "D"), ("--question", "  ", "--default", "D"),
                     ("--question", "Q", "--default", ""), ("--question", "Q", "--default", " \t")):
            with self.subTest(args=args):
                res = self.tickets_py("ask", *args)
                self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertEqual(self.commits(), n)
        self.assertEqual(json.dumps(self.pool.snapshot().raw, sort_keys=True), before)

    # ------------------------------------------------------------ item 2

    def test_item2_ask_writes_one_unread_question_page(self):
        n = self.commits()
        p = self.ask("--question", "Q one?", "--default", "go with A", "--ref", "7")
        self.assertEqual(self.commits(), n + 1)
        row = self.snap().inbox[p]
        self.assertEqual((row["kind"], row["ref"], row["acked"]), ("decision", "7", False))
        self.assertEqual((row["asked_by"], row["ask_question"], row["ask_default"]), ("main", "Q one?", "go with A"))
        self.assertEqual(row["text"].splitlines()[0], PREFIX + "Q one?")
        self.assertIn("go with A", row["text"])
        self.assertNotIn("about", row)
        for key in pages.KEYS:
            self.assertNotIn(key, row)
        g3 = self.ask("--question", "Q", "--default", "D", "--ref", "g3")
        self.assertEqual(self.snap().inbox[g3]["ref"], "g3")
        free = self.ask("--question", "Q", "--default", "D", "--ref", "login flow")
        free = self.snap().inbox[free]
        self.assertEqual((free["ref"], free["about"]), ("ask", "login flow"))
        bare = self.ask("--question", "Q", "--default", "D")
        bare = self.snap().inbox[bare]
        self.assertEqual(bare["ref"], "ask")
        self.assertNotIn("about", bare)
        snap = self.snap()
        self.assertEqual((snap.tickets, snap.groups, snap.dag), ({}, {}, {}))

    # ------------------------------------------------------------ item 3

    def test_item3_wait_does_not_return_for_an_ask_page(self):
        plain = self.start_wait("--timeout", "3")
        decision = self.start_wait("--kind", "decision", "--timeout", "3")
        time.sleep(1)
        self.ask("--question", "Q", "--default", "D", "--ref", "7")
        for proc in (plain, decision):
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 1, out + err)

    # ------------------------------------------------------------ item 4

    def test_item4_a_ready_ticket_lands_with_its_question_unread(self):
        self.add(1)
        p = self.ask("--question", "Q", "--default", "D", "--ref", "1")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertEqual(snap.ticket("1")["state"], "landed")
        row = snap.inbox[p]
        self.assertFalse(row.get("acked"), row)
        self.assertNotIn("acked_by", row)
        self.assertNotIn("answer", row)
        for obj in list(snap.tickets.values()) + list(snap.groups.values()):
            self.assertNotIn(p, json.dumps(obj))

    # ------------------------------------------------------------ item 5

    def test_item5_a_question_about_a_landed_ticket_still_waits(self):
        import board_data
        from core import runnable
        self.add(1)
        p = self.ask("--question", "Q", "--default", "D", "--ref", "1")
        self.set_ticket(1, state="landed")
        snap = self.snap()
        row = snap.inbox[p]
        self.assertFalse(pages.subject_finished(snap, row))
        self.assertTrue(board_data.metrics(snap)["waiting"] == "1 件", board_data.metrics(snap))
        self.assertIn(p, [c["page"] for c in board_data.user_waiting_cards(snap, time.time())])
        self.assertNotIn("page:" + p, [f.key for f in runnable.warnings(snap)])
        self.pool.update(lambda tx: pool_mod.close_pages(tx, "1", "x"), "test: close")
        self.assertFalse(self.snap().inbox[p].get("acked"))

    # ------------------------------------------------------------ item 6

    def test_item6_the_moved_on_sweep_leaves_the_question(self):
        self.stuck(1)
        p = self.ask("--question", "Q", "--default", "D", "--ref", "1")
        q = self.pool.report("decision", "1", "#1 is stuck")
        snap = self.snap()
        self.assertEqual(snap.inbox[p].get("subject_waits"), ["stuck"])
        self.assertEqual(snap.inbox[q].get("subject_waits"), ["stuck"])
        time.sleep(1.1)        # the event comes after both pages' `at`

        def ready(tx):
            t = tx.ticket("1")
            t.update(state="ready", stuck=None, round=0)
            pool_mod.event(t, "made ready by hand")
            tx.put_ticket(t)
        self.pool.update(ready, "test: #1 ready")
        self.assertEqual(self.pool.close_answered(), [q])
        snap = self.snap()
        self.assertEqual(snap.inbox[q].get("acked_by"), "moved on")
        self.assertFalse(snap.inbox[p].get("acked"))

    # ------------------------------------------------------------ items 7 and 8

    def test_item7_accept_writes_one_answer_page_that_wakes_wait(self):
        self.add(1)
        p = self.ask("--question", "Q seven?", "--default", "use A", "--ref", "1")
        plain = self.start_wait("--timeout", "20")
        decision = self.start_wait("--kind", "decision", "--timeout", "20")
        time.sleep(1.5)
        n = self.commits()
        res = self.tickets_py("ack", p, "--by", "alice")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.commits(), n + 1)
        self.assert_answer(p, "accept", "", "alice")
        answers = self.answer_pages()
        self.assertEqual(len(answers), 1, answers)
        (a, row), = answers.items()
        asked = self.snap().inbox[p]
        self.assertEqual((row["kind"], row["acked"], row["audience"], row["answers"]), ("decision", False, "main", p))
        self.assertEqual((row["asked_ref"], row["ask_question"], row["ask_default"]), ("1", "Q seven?", "use A"))
        self.assertEqual(row["answer"], asked["answer"])
        self.assertIs(row["subject_finished"], False)
        self.assertIn("Q seven?", row["text"])
        self.assertIn("use A", row["text"])
        for proc in (plain, decision):
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, out + err)
            self.assertIn(a, out)
            self.assertNotIn(p, out)

    def test_item7_subject_finished_is_true_for_a_landed_or_cancelled_subject(self):
        for ident, state in ((1, "landed"), (2, "cancelled")):
            self.add(ident)
            p = self.ask("--question", "Q", "--default", "D", "--ref", str(ident))
            self.set_ticket(ident, state=state)
            self.assertEqual(self.tickets_py("ack", p, "--by", "bob").returncode, 0)
            rows = [r for r in self.answer_pages().values() if r["answers"] == p]
            self.assertEqual(len(rows), 1)
            self.assertIs(rows[0]["subject_finished"], True)

    def test_item8_change_records_the_text(self):
        p = self.ask("--question", "Q", "--default", "D", "--ref", "login flow")
        res = self.tickets_py("ack", p, "--by", "alice", "--answer", "use B")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assert_answer(p, "change", "use B", "alice")
        answers = list(self.answer_pages().values())
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]["answer"], {"action": "change", "why": "use B", "by": "alice"})
        self.assertIn("use B", answers[0]["text"])
        self.assertEqual(answers[0]["asked_ref"], "ask")

    def test_item8_change_refusals_write_nothing(self):
        p = self.ask("--question", "Q", "--default", "D")
        self.page("plain", "4")
        n = self.commits()
        for args in ((p, "--answer", ""), (p, "--answer", "  "), ("plain", "--answer", "x"),
                     ("--all", "--answer", "x")):
            with self.subTest(args=args):
                res = self.tickets_py("ack", *args, "--by", "alice")
                self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertEqual(self.commits(), n)

    # ------------------------------------------------------------ item 9

    def test_item9_ack_all_skips_questions(self):
        p = self.ask("--question", "Q", "--default", "D", "--ref", "3")
        self.page("x1", "4")
        self.page("x2", "g2", kind="env")
        res = self.tickets_py("ack", "--all", "--by", "alice")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertFalse(snap.inbox[p].get("acked"))
        for name in ("x1", "x2"):
            self.assertEqual(snap.inbox[name]["answer"], {"action": "ack", "why": "", "by": "alice"})
        self.assertEqual(self.answer_pages(snap), {})

    # ------------------------------------------------------------ item 10

    def test_item10_ack_ready_cancel_record_the_answer(self):
        self.page("pa", "9")
        self.assertEqual(self.tickets_py("ack", "pa", "--by", "b").returncode, 0)
        self.assert_answer("pa", "ack", "", "b")
        self.stuck(1)
        self.page("p1", "1")
        res = self.tickets_py("ready", "1", "--page", "p1", "--by", "b", "--why", "w")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_answer("p1", "ready", "w", "b")
        self.stuck(2)
        self.page("p2", "2")
        res = self.tickets_py("cancel", "2", "--page", "p2", "--by", "b", "--why", "w")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_answer("p2", "cancel", "w", "b")

    def test_item10_group_commands_record_the_answer(self):
        self.group("g1", ("7",), state="stuck")
        self.page("q1", "g1")
        res = self.tickets_py("ready", "g1", "--page", "q1", "--by", "main", "--why", "w")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_answer("q1", "ready", "w", "main")
        self.group("g2", ("8",), state="stuck")
        self.page("q2", "g2")
        res = self.tickets_py("cancel", "g2", "--page", "q2", "--by", "b", "--why", "w")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_answer("q2", "cancel", "w", "b")
        self.group("g3", ("9",), state="pr", paused={"at": osx.now(), "reason": "env"})
        self.page("q3", "g3", kind="env")
        res = self.tickets_py("rerun", "g3", "--page", "q3", "--by", "b", "--why", "w")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_answer("q3", "rerun", "w", "b")
        sha = git(self.proj, "rev-parse", "main")
        self.group("g4", ("10",), member_state="landed", state="landed", landed_sha=sha, release="failed")
        self.page("q4", "g4")
        res = self.tickets_py("release", "g4", "--page", "q4", "--by", "b")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assert_answer("q4", "release", "", "b")

    def test_item10_approve_records_the_answer(self):
        self.add(1, state="stuck", round=1, group=None,
                 stuck={"reason": "hard_block", "text": "x", "at": "2026-11-28T00:00:00Z", "hard_block": HB})
        p = self.pool.report("decision", "1", "#1 is stuck (hard_block): x", hard_block=HB)
        res = self.tickets_py("approve", "1", "--page", p, "--reason", "r", "--by", "b")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assert_answer(p, "approve", "r", "b")

    def test_item10_ticket_creator_answers_record_the_answer(self):
        for ident, decision in ((1, "retry"), (2, "cancel")):
            self.stuck(ident)
            self.page("c%d" % ident, ident)
            res = self.run_py("ticket_creator.py", "--revise", str(ident), "--from", "user", "--decision", decision,
                              "--reason", "r", "--page", "c%d" % ident, "--by", "b")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assert_answer("c%d" % ident, decision, "r", "b")
        request = "build two things " + "x" * 2100
        self.page("req", "request")
        res = self.run_py("ticket_creator.py", "--request", request, "--page", "req", "--by", "b")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assert_answer("req", "request", request[:2000], "b")

    # ------------------------------------------------------------ item 11

    def test_item11_every_answer_needs_by(self):
        self.stuck(1)
        self.page("p1", "1")
        self.group("g1", ("7",), state="stuck")
        calls = [("tickets.py", "ack", "p1"), ("tickets.py", "ack", "--all"), ("tickets.py", "ready", "1"),
                 ("tickets.py", "ready", "g1"), ("tickets.py", "cancel", "1"), ("tickets.py", "cancel", "g1"),
                 ("tickets.py", "rerun", "g1"), ("tickets.py", "release", "g1"),
                 ("tickets.py", "approve", "1", "--page", "p1", "--reason", "r"),
                 ("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "retry", "--page", "p1"),
                 ("ticket_creator.py", "--request", "R", "--page", "p1")]
        n = self.commits()
        runs = os.path.join(self.tmp, "wt", "runs", "creator")
        for call in calls:
            for by in ([], ["--by", ""], ["--by", "  "]):
                with self.subTest(call=call, by=by):
                    res = self.run_py(call[0], *(call[1:] + tuple(by)))
                    self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
                    self.assertIn("--by", res.stderr)
        self.assertEqual(self.commits(), n)
        self.assertFalse(os.path.isdir(runs), "no opener ran")

    def test_item11_ack_in_refuses_a_blank_by(self):
        self.page("p1", "1")
        for by in ("", None, "  "):
            with self.assertRaises(osx.OSFailure) as cm:
                self.pool.update(lambda tx: pool_mod.ack_in(tx, "p1", by), "test")
            self.assertIn("--by", str(cm.exception))
        self.assertFalse(self.snap().inbox["p1"].get("acked"))

    # ------------------------------------------------------------ item 12

    def test_item12_one_ack_function(self):
        sys.path.insert(0, LOOP)
        import ticket_creator
        import tickets
        self.assertIs(tickets.ack_in, pool_mod.ack_in)
        self.assertFalse(hasattr(ticket_creator, "_ack_in"))

    # ------------------------------------------------------------ item 13

    def test_item13_history_names_the_real_by(self):
        self.stuck(5)
        self.stuck(6)
        self.assertEqual(self.tickets_py("ready", "5", "--by", "alice", "--why", "w").returncode, 0)
        self.assertEqual(self.tickets_py("cancel", "6", "--by", "bob", "--why", "w").returncode, 0)
        snap = self.snap()
        ev = snap.ticket("5")["history"][-1]
        self.assertEqual((ev["event"], ev["by"]), ("set ready by alice", "alice"))
        self.assertEqual(snap.ticket("6")["history"][-1]["event"], "set cancelled by bob")
        sys.path.insert(0, LOOP)
        import ticket_issuer
        t = {"approval": {"by": "a"}, "history": [{"event": "hard_block approved"}, {"event": "set ready by alice"}]}
        self.assertFalse(ticket_issuer.approval_pending(t))

    # ------------------------------------------------------------ item 15

    def test_item15_every_option_command_names_by_main(self):
        for action in pages.ACTIONS:
            ref = "g3" if action in pages.GROUP_ACTIONS else "7"
            for note in ("", "a note"):
                self.assertTrue(pages.command(action, ref, "p1", note).endswith(" --by main"), action)

    def test_item15_the_printed_ack_command_runs(self):
        self.page("p1", "x", question="q", options=[pages.option("ack", "nothing")], recommendation="r")
        cmd = pages.command("ack", "x", "p1", "")
        self.assertEqual(cmd, "actl tickets ack p1 --by main")
        res = self.tickets_py(*cmd.split()[2:])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_answer("p1", "ack", "", "main")


class AskBoard(LoopCase):
    """Item 14: the board's answers always carry --by."""

    HEADER = "X-Auth-Request-Email"

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k, None)

    def board_settings(self, board):
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["board"] = board
        with open(path, "w") as fh:
            json.dump(cfg, fh)

    def start(self, *extra):
        import socket
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "board.py"), "serve", "--port", str(port),
                                 "--host", "127.0.0.1"] + list(extra), cwd=self.proj, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(AskPages.stop, proc)
        return port

    def submit(self, port, path, headers, body):
        """POST one form; returns the job folder it made, after its run finished."""
        import http.client
        root = os.path.join(self.tmp, "wt", "runs", "web")
        before = set(os.listdir(root)) if os.path.isdir(root) else set()
        deadline = time.time() + 5
        while True:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                h = own_origin(port, dict({"Content-Type": "application/x-www-form-urlencoded"}, **headers))
                conn.request("POST", path, body=body, headers=h)
                status = conn.getresponse().status
                break
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.1)
            finally:
                conn.close()
        self.assertIn(status, (200, 303))
        deadline = time.time() + 60
        new = []
        while time.time() < deadline:
            new = sorted(set(os.listdir(root)) - before) if os.path.isdir(root) else []
            if new and os.path.isfile(os.path.join(root, new[0], "rc")):
                break
            time.sleep(0.2)
        self.assertEqual(len(new), 1)
        return os.path.join(root, new[0])

    def test_item14_a_key_only_request_answer_carries_by_user(self):
        key = os.path.join(self.tmp, "key")
        with open(key, "w") as fh:
            fh.write("s3cret\n")
        preq = self.pool.report("decision", "request", "which color?")
        port = self.start("--key-file", key)
        folder = self.submit(port, "/request", {"X-Board-Key": "s3cret"}, "text=blue&page=" + preq)
        with open(os.path.join(folder, "job.json")) as fh:
            self.assertEqual(json.load(fh).get("by"), "user")
        with open(os.path.join(folder, "rc")) as fh:
            self.assertEqual(fh.read().strip(), "0")
        row = self.snap().inbox[preq]
        self.assertEqual(row.get("answer"), {"action": "request", "why": "blue", "by": "user"})

    def test_item14_a_trusted_retry_names_the_user(self):
        self.add(1)

        def change(tx):
            t = tx.ticket("1")
            t.update(state="stuck", round=3, stuck={"reason": "rounds", "text": "x"})
            tx.put_ticket(t)
            tx.write("inbox/p1.json", {"kind": "decision", "ref": "1", "text": "stuck", "at": osx.now(),
                                       "acked": False})
        self.pool.update(change, "test: stuck")
        self.board_settings({"trusted_user_header": self.HEADER, "allowed_users": ["u@x"]})
        port = self.start()
        self.submit(port, "/act", {self.HEADER: "u@x"}, "subject=1&page=p1&action=retry&text=")
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "ready")
        self.assertIn("u@x", [e.get("by") for e in t["history"]])
        self.assertFalse([e for e in t["history"] if "by main" in e.get("event", "")])
        self.assertEqual(self.snap().inbox["p1"]["answer"], {"action": "retry", "why": "", "by": "u@x"})


class WaitReadsAgain(unittest.TestCase):
    """#116: one failed read of the pool does not end `tickets wait`."""

    def wait(self, reads, unreadable=900, timeout=None):
        import tickets
        rows = iter(reads)

        def snapshot():
            row = next(rows)
            if isinstance(row, Exception):
                raise row
            return mock.Mock(inbox=row)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(tickets, "WAIT_UNREADABLE", unreadable), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = tickets.cmd_wait(mock.Mock(snapshot=snapshot), mock.Mock(kind="idle", timeout=timeout), 0.01)
            except osx.OSFailure as exc:
                rc = str(exc)
        return rc, out.getvalue(), err.getvalue()

    PAGE = {"kind": "idle", "ref": "run", "text": "the new page", "at": "2026-12-26T00:00:00Z"}

    def test_a_page_that_comes_after_failed_reads_is_printed(self):
        slow = GitError("git fetch -q origin failed in /p: rc -9")
        rc, out, err = self.wait([{}, slow, slow, {"p1": self.PAGE}])
        self.assertEqual(rc, 0, err)
        self.assertIn("the new page", out)
        self.assertEqual(err.count("could not be read"), 1, err)

    def test_reads_that_keep_failing_end_the_wait_and_say_why(self):
        rc, out, _ = self.wait([{}, osx.OSFailure("rc -9"), osx.OSFailure("no such remote")], unreadable=0)
        self.assertRegex(str(rc), r"could not be read for \d+ s: rc -9")
        self.assertEqual(out, "")

    def test_the_time_between_two_polls_is_not_time_the_pool_could_not_be_read(self):
        """A poll interval as long as the limit: one failed read is still no news."""
        rc, out, err = self.wait([{}, osx.OSFailure("rc -9"), {"p1": self.PAGE}], unreadable=0.01)
        self.assertEqual(rc, 0, err)

    def test_the_timeout_ends_it_while_reads_fail(self):
        rc, out, _ = self.wait([{}] + [osx.OSFailure("rc -9")] * 1000, timeout=0.05)
        self.assertEqual(rc, 1)
        self.assertIn("no new page", out)

    def test_a_failure_of_the_first_read_ends_at_once(self):
        self.assertEqual(self.wait([osx.OSFailure("not a pool")])[0], "not a pool")


if __name__ == "__main__":
    unittest.main()
