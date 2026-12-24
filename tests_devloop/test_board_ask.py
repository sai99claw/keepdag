"""#241 (GitHub issue #92, board side): a question of the main session is one 要你判 card with 照建議 and
改成, the answers others gave for the user are listed under 代你答的, and the waiting metric is the
number of 要你判 cards."""

import json
import os
import re
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, own_origin  # noqa: E402
from core import osx  # noqa: E402
from core.pool import Snapshot  # noqa: E402

T = 1900000000.0
PROCEEDS = "不等你回:工作照建議先做下去。"
DONE = "已照建議做完(已落地);改成會當作新的改動。"


def sections(page):
    """{data-page: section html} of every 要你判 card."""
    out = {}
    for m in re.finditer(r'<section class="wait"[^>]*data-page="([^"]*)"', page):
        end = page.index("</section>", m.start())
        out.setdefault(m.group(1), []).append(page[m.start():end])
    return out


def snapshot(inbox, tickets=None, groups=None):
    return Snapshot({"dag": {"tickets": {}}, "tickets": tickets or {}, "groups": groups or {},
                     "inbox": inbox, "lessons": {}, "memory_state": {}})


class AskCase(LoopCase):

    def setUp(self):
        super().setUp()
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(k, None)

    def tickets_py(self, *args):
        res = self.run_py("tickets.py", *args)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    def ask(self, *args):
        return self.tickets_py("ask", *args).stdout.strip().splitlines()[-1]

    def set_ticket(self, ident, **fields):
        def change(tx):
            t = tx.ticket(str(ident))
            t.update(fields)
            tx.put_ticket(t)
        self.pool.update(change, "test: #%s" % ident)

    def put_group(self, gid, **fields):
        row = {"id": gid, "branch": "int/%s" % gid, "members": [], "fix_round": 0, "job": None}
        row.update(fields)
        self.pool.update(lambda tx: tx.put_group(row), "test: group %s" % gid)

    def render(self, key="K", snap=None):
        import board
        from core.config import Config
        return board.render(Config(self.proj), snap or self.snap(), key=key, query={"tab": "decide"}, now=T)

    def board_settings(self, settings):
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["board"] = settings
        with open(path, "w") as fh:
            json.dump(cfg, fh)


class AskCards(AskCase):

    # ------------------------------------------------------------ 1

    def test_1_an_ask_page_is_one_card_with_question_default_and_proceeds(self):
        import board_data
        self.add(1)
        p = self.ask("--question", "Which DB?", "--default", "sqlite", "--ref", "1")
        page = self.render()
        cards = sections(page)
        self.assertEqual(len(cards.get(p, [])), 1)
        card = cards[p][0]
        self.assertIn('data-ask="1"', card)
        self.assertIn('<p class="want">主線問你:Which DB?</p>', card)
        self.assertIn('<p class="ask-default">建議:sqlite</p>', card)
        self.assertIn('<p class="ask-proceeds" data-done="0">%s</p>' % PROCEEDS, card)
        self.assertTrue(re.search(r"<title>\(1\) ", page), page[:400])
        self.assertIn("要你判 (1)", page)
        self.assertRegex(page, r'<a class="waitbadge[^"]*"[^>]*>1</a>')
        self.assertEqual(board_data.metrics(self.snap(), T)["waiting"], "1 件")

    # ------------------------------------------------------------ 2

    def test_2_the_card_stays_after_its_ticket_lands_and_says_so(self):
        import board_data
        self.add(1)
        p = self.ask("--question", "Q", "--default", "D", "--ref", "1")
        self.set_ticket(1, state="landed")
        page = self.render()
        card = sections(page)[p][0]
        self.assertIn('<p class="ask-proceeds" data-done="1">%s</p>' % DONE, card)
        self.assertTrue(re.search(r"<title>\(1\) ", page))
        self.assertEqual(board_data.metrics(self.snap(), T)["waiting"], "1 件")

    def test_2_a_landed_group_also_marks_it_done_others_not(self):
        self.add(2)
        self.put_group("g5", state="landed")
        pg = self.ask("--question", "Q", "--default", "D", "--ref", "g5")
        pt = self.ask("--question", "Q2", "--default", "D", "--ref", "2")
        pa = self.ask("--question", "Q3", "--default", "D")
        cards = sections(self.render())
        self.assertIn('data-done="1"', cards[pg][0])
        self.assertIn('data-done="0"', cards[pt][0])
        self.assertIn('data-done="0"', cards[pa][0])

    # ------------------------------------------------------------ 3

    def test_3_an_ask_card_has_only_its_two_answer_forms(self):
        self.add(1)
        p = self.ask("--question", "Q", "--default", "D", "--ref", "1")
        card = sections(self.render())[p][0]
        self.assertEqual(len(re.findall(r"<button", card)), 2, card)
        accept = re.search(r'<form method="post" action="act" class="act ask-accept">(.*?)</form>', card).group(1)
        change = re.search(r'<form method="post" action="act" class="act ask-change">(.*?)</form>', card).group(1)
        self.assertIn('<button name="action" value="accept">照建議</button>', accept)
        self.assertNotIn("<textarea", accept)
        self.assertIn('<button name="action" value="change">改成</button>', change)
        self.assertEqual(len(re.findall(r'<textarea name="text"[^>]*\brequired\b', change)), 1, change)
        for form in (accept, change):
            self.assertIn('<input type="hidden" name="subject" value="1">', form)
            self.assertIn('<input type="hidden" name="page" value="%s">' % p, form)
        ro = sections(self.render(key=None))[p][0]
        self.assertNotIn("<form", ro)
        self.assertNotIn("<button", ro)
        for cls in ("want", "ask-default", "ask-proceeds"):
            self.assertIn('class="%s"' % cls, ro)

    # ------------------------------------------------------------ 4

    def test_4_an_ask_about_a_stuck_ticket_keeps_the_stuck_card(self):
        import board_data
        self.add(1)
        self.set_ticket(1, state="stuck", round=3, stuck={"reason": "rounds", "text": "x", "at": osx.now()})
        p = self.ask("--question", "Q", "--default", "D", "--ref", "1")
        page = self.render()
        cards = sections(page)
        self.assertEqual(len(cards), 2, list(cards))
        ask = cards[p][0]
        for value in ("revise", "retry", "cancel", "ack"):
            self.assertNotIn('value="%s"' % value, ask)
        stuck = cards[""][0]
        self.assertIn('data-subject="1"', stuck)
        for value in ("revise", "retry", "cancel"):
            self.assertIn('<button name="action" value="%s"' % value, stuck)
        self.assertEqual(board_data.metrics(self.snap(), T)["waiting"], "1 件", "the stuck ticket is the main session's")
        self.assertTrue(re.search(r"<title>\(1\) ", page))

    # ------------------------------------------------------------ 5

    @staticmethod
    def answered_row(by, at, **extra):
        row = {"kind": "decision", "ref": "1", "text": "t", "acked": True, "acked_at": at, "acked_by": by,
               "answer": {"action": "cancel", "why": "w", "by": by}}
        row.update(extra)
        return row

    def test_5_answered_for_you_rule_and_shape(self):
        import board_data
        inbox = {
            "pa": self.answered_row("main", "2026-01-01T00:00:01Z", ask_question="AQ", question="Q"),
            "pb": self.answered_row("main-session", "2026-01-01T00:00:02Z", question="QQ"),
            "pc": self.answered_row("main", "2026-01-01T00:00:02Z", question="", text="x" * 400),
            "pd": self.answered_row("main", "bad"),
            "pu": self.answered_row(" user ", "2026-01-01T00:00:09Z"),
            "pv": self.answered_row("U@X.com", "2026-01-01T00:00:09Z"),
            "pm": self.answered_row("main", "2026-01-01T00:00:09Z", audience="main"),
            "pe": self.answered_row("main", "2026-01-01T00:00:09Z", kind="env"),
            "pn": {"kind": "decision", "ref": "1", "acked": True, "acked_at": "2026-01-01T00:00:09Z"},
            "pr": dict(self.answered_row("main", "2026-01-01T00:00:09Z"), acked=False),
        }
        rows = board_data.answered_for_you(snapshot(inbox), [" u@x.com "])
        self.assertEqual([r["page"] for r in rows], ["pc", "pb", "pa", "pd"])
        for r in rows:
            self.assertEqual(set(r), {"page", "question", "action", "why", "by", "at"})
        by = dict((r["page"], r) for r in rows)
        self.assertEqual(by["pa"]["question"], "AQ")
        self.assertEqual(by["pb"]["question"], "QQ")
        self.assertEqual(len(by["pc"]["question"]), 300)
        self.assertEqual(by["pa"]["action"], "cancel")
        self.assertEqual(by["pa"]["why"], "w")
        self.assertEqual(by["pa"]["by"], "main")
        self.assertEqual(by["pa"]["at"], "2026-01-01T00:00:01Z")

    # ------------------------------------------------------------ 6

    def test_6_a_page_answered_by_main_shows_under_answered_for_you(self):
        self.add(1)
        self.set_ticket(1, state="stuck", round=3, stuck={"reason": "rounds", "text": "x"})
        p = self.pool.report("decision", "1", "#1 is stuck")
        self.tickets_py("cancel", "1", "--page", p, "--by", "main", "--why", "w1")
        for key in ("K", None):
            page = self.render(key=key)
            self.assertNotIn(p, sections(page))
            m = re.search(r'<section id="answered-for-you"><h2>代你答的</h2>(.*?)</section>', page, re.S)
            self.assertTrue(m, page)
            div = re.search(r'<div class="answered" data-page="%s" data-action="cancel" data-by="main">(.*?)</div>'
                            % p, m.group(1))
            self.assertTrue(div, m.group(1))
            self.assertIn("w1", div.group(1))
            self.assertIn(self.snap().inbox[p]["acked_at"], div.group(1))
            self.assertLess(page.index("<h2>要你判</h2>"), page.index('id="answered-for-you"'))

    def test_6_no_entries_no_section(self):
        self.assertNotIn("answered-for-you", self.render())

    # ------------------------------------------------------------ 7

    def test_7_the_users_own_answers_are_not_listed(self):
        self.board_settings({"allowed_users": ["u@x.com"]})
        p1 = self.pool.report("decision", "ask", "one")
        p2 = self.pool.report("decision", "ask", "two")
        self.tickets_py("ack", p1, "--by", "user")
        self.tickets_py("ack", p2, "--by", "U@X.com")
        page = self.render()
        self.assertNotIn("answered-for-you", page)
        self.assertNotIn(p1, sections(page))
        self.assertNotIn(p2, sections(page))

    def test_7_main_audience_env_and_answerless_rows_are_not_listed_and_20_newest_are(self):
        import board_data
        inbox = {
            "m1": self.answered_row("main", "2026-01-02T00:00:00Z", audience="main"),
            "e1": self.answered_row("main", "2026-01-02T00:00:00Z", kind="env"),
            "n1": {"kind": "decision", "ref": "1", "acked": True, "acked_at": "2026-01-02T00:00:00Z"},
        }
        self.assertEqual(board_data.answered_for_you(snapshot(inbox)), [])
        for i in range(22):
            inbox["p%02d" % i] = self.answered_row("main", "2026-01-01T00:00:%02dZ" % i)
        page = self.render(snap=snapshot(inbox))
        listed = re.findall(r'<div class="answered" data-page="([^"]+)"', page)
        self.assertEqual(listed, ["p%02d" % i for i in range(21, 1, -1)])

    # ------------------------------------------------------------ 8

    def test_8_metrics_waiting_is_the_card_count(self):
        import board_data
        from core.config import Config
        with mock.patch.object(board_data, "user_waiting_cards", return_value=[{}] * 5):
            self.assertEqual(board_data.metrics(snapshot({}), T)["waiting"], "5 件")
        self.assertIn("waiting", board_data.metrics(snapshot({})))
        one = snapshot({"p": {"kind": "decision", "ref": "1", "acked": False, "at": "2026-01-01T00:00:00Z"}},
                       tickets={"1": {"id": "1", "state": "stuck", "stuck": {"reason": "hard_block"}}})
        grp = snapshot({}, groups={"g1": {"id": "g1", "state": "stuck", "manual_wait": True, "history": []}})
        for snap in (one, grp):
            self.assertEqual(board_data.metrics(snap, T)["waiting"], "1 件")
            self.assertTrue(re.search(r"<title>\(1\) ", self.render(snap=snap)))
        s = board_data.status_summary(Config(self.proj), one, T)
        self.assertEqual(s["metrics"]["waiting"], "%d 件" % s["waiting"])
        self.assertIn('<div class="n">要你判的卡片數,與分頁標題相同</div>', self.render())

    # ------------------------------------------------------------ 10

    def test_10_act_command_labels_and_actions(self):
        import board
        self.assertEqual(board.act_command("accept", "7", "p1", "", "u"),
                         ("tickets.py", ["ack", "--by", "u", "--via", "web", "--", "p1"]))
        self.assertEqual(board.act_command("change", "7", "p1", "-use B", "u"),
                         ("tickets.py", ["ack", "--by", "u", "--answer=-use B", "--via", "web", "--", "p1"]))
        self.assertEqual(board.ACT_LABELS["accept"], "照建議")
        self.assertEqual(board.ACT_LABELS["change"], "改成")
        self.assertIn("accept", board.ACTIONS)
        self.assertIn("change", board.ACTIONS)

    def test_10_act_problem_shapes(self):
        import board
        self.assertIsNone(board.act_problem("accept", "ask", "p1", ""))
        self.assertIsNone(board.act_problem("change", "g3", "p1", "x"))
        self.assertTrue(board.act_problem("accept", "7", "p1", "x"))
        self.assertTrue(board.act_problem("change", "7", "p1", ""))
        self.assertTrue(board.act_problem("accept", "7", "", ""))
        self.assertTrue(board.act_problem("change", "7", "", "x"))


class AskCardsServer(AskCase):
    """9: the two answers through a served board."""

    KEY = "K3y-ask"

    def start(self):
        import socket
        key = os.path.join(self.tmp, "key")
        with open(key, "w") as fh:
            fh.write(self.KEY + "\n")
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "board.py"), "serve", "--port", str(port),
                                 "--host", "127.0.0.1", "--key-file", key], cwd=self.proj, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def stop():
            if proc.poll() is None:
                proc.terminate()
                proc.communicate(timeout=10)
        self.addCleanup(stop)
        return port

    def runs(self):
        root = os.path.join(self.tmp, "wt", "runs", "web")
        return sorted(os.listdir(root)) if os.path.isdir(root) else []

    def post(self, port, fields):
        import http.client
        from urllib.parse import urlencode
        deadline = time.time() + 5
        while True:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                h = own_origin(port, {"Content-Type": "application/x-www-form-urlencoded",
                                      "X-Board-Key": self.KEY})
                conn.request("POST", "/act", body=urlencode(fields), headers=h)
                resp = conn.getresponse()
                return resp.status, resp.getheader("Location")
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.1)
            finally:
                conn.close()

    def wait_jobs(self):
        root = os.path.join(self.tmp, "wt", "runs", "web")
        deadline = time.time() + 60
        while time.time() < deadline:
            if all(os.path.exists(os.path.join(root, n, "rc")) for n in self.runs()):
                return
            time.sleep(0.2)

    def test_9_accept_and_change_through_the_board(self):
        self.add(1)
        self.add(2)
        p = self.ask("--question", "Q", "--default", "D", "--ref", "1")
        p2 = self.ask("--question", "Q2", "--default", "D2", "--ref", "2")
        port = self.start()
        self.addCleanup(self.wait_jobs)
        self.assertEqual(self.post(port, {"subject": "1", "page": p, "action": "accept"}),
                         (303, "./?tab=decide&sent=act-1-" + p))
        self.wait_jobs()
        row = self.snap().inbox[p]
        self.assertTrue(row.get("acked"))
        self.assertEqual(row.get("answer"), {"action": "accept", "why": "", "by": "user"})
        self.assertEqual(self.post(port, {"subject": "2", "page": p2, "action": "change", "text": "use B"})[0], 303)
        self.wait_jobs()
        self.assertEqual(self.snap().inbox[p2].get("answer"), {"action": "change", "why": "use B", "by": "user"})
        cards = sections(self.render())
        self.assertNotIn(p, cards)
        self.assertNotIn(p2, cards)

    def test_9_refusals_start_no_job(self):
        self.add(1)
        p = self.ask("--question", "Q", "--default", "D", "--ref", "1")
        main = self.pool.report("decision", "1", "for main", audience="main", asked_by="main")
        plain = self.pool.report("decision", "1", "an ordinary page")
        port = self.start()
        for fields in ({"subject": "1", "page": p, "action": "change", "text": ""},
                       {"subject": "1", "page": p, "action": "change", "text": "   "},
                       {"subject": "1", "page": p, "action": "accept", "text": "x"},
                       {"subject": "1", "page": "", "action": "accept"},
                       {"subject": "1", "page": "", "action": "change", "text": "x"},
                       {"subject": "1", "page": main, "action": "accept"},
                       {"subject": "1", "page": main, "action": "change", "text": "x"},
                       {"subject": "1", "page": plain, "action": "accept"},
                       {"subject": "1", "page": plain, "action": "change", "text": "x"}):
            with self.subTest(fields=fields):
                self.assertEqual(self.post(port, fields)[0], 400)
        self.assertEqual(self.runs(), [])


if __name__ == "__main__":
    unittest.main()
