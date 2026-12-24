"""The board's read-only JSON endpoints (#41) and the per-account usage and cooldown countdown (#38)."""

import calendar
import json
import os
import re
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase  # noqa: E402
from core import osx  # noqa: E402

KEY = "k3y-board-secret"
API_KEY = "sk-test-account-secret-0123456789"
LOGIN_SECRET = "refresh-token-do-not-show"


def stamp(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def local_noon():
    """Noon today in local time, so a reset 1h 23m later falls on the same local date."""
    t = time.localtime()
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 12, 0, 0, 0, 0, -1)))


class CountdownUnits(unittest.TestCase):
    def test_left_text(self):
        import board
        self.assertEqual(board.left_text(83 * 60), "1h 23m")
        self.assertEqual(board.left_text(83 * 60 - 30), "1h 23m", "a part minute counts as a whole one")
        self.assertEqual(board.left_text(5), "1m")
        self.assertEqual(board.left_text(0), "0m")
        self.assertEqual(board.left_text(-50), "0m")
        self.assertEqual(board.left_text(26 * 3600), "1d 2h")

    def test_countdown_is_only_for_a_reset_still_ahead(self):
        import board
        now = local_noon()
        until = now + 83 * 60
        want = "%s(尚餘 1h 23m)" % time.strftime("%H:%M", time.localtime(until))
        self.assertEqual(board.countdown(stamp(until), now), want)
        self.assertEqual(board.countdown(until, now), want, "an epoch works as well as a stamp")
        self.assertIsNone(board.countdown(stamp(now - 60), now))
        self.assertIsNone(board.countdown(None, now))
        self.assertIsNone(board.countdown("not a stamp", now))

    def test_countdown_names_the_date_of_another_day(self):
        import board
        now = local_noon()
        until = now + 26 * 3600
        self.assertEqual(board.countdown(until, now), "%s(尚餘 1d 2h)" % time.strftime("%m-%d %H:%M", time.localtime(until)))

    def test_group_state_text_counts_down_only_with_now(self):
        import board
        now = local_noon()
        until = stamp(now + 83 * 60)
        g = {"state": "fixing", "waiting": {"reason": "quota", "until": until}}
        self.assertEqual(board.group_state_text(g), "修紅中(額度用完,等到 %s)" % until)
        self.assertEqual(board.group_state_text(g, now), "修紅中(額度用完,等到 %s)" % board.countdown(until, now))
        self.assertIn("尚餘 1h 23m", board.group_state_text(g, now))
        past = {"state": "fixing", "waiting": {"reason": "quota", "until": stamp(now - 60)}}
        self.assertEqual(board.group_state_text(past, now), "修紅中(額度用完,等到 %s)" % stamp(now - 60))

    def test_cooldown_text(self):
        import board
        now = local_noon()
        left = board.countdown(now + 83 * 60, now)
        q = {"command": "claude", "model": "opus", "state": "quota", "until": stamp(now + 83 * 60)}
        self.assertEqual(board.cooldown_text(q, now), "額度用完(opus),到 %s" % left)
        c = {"command": "claude/a1", "model": None, "state": "no_credit", "until": stamp(now + 83 * 60)}
        self.assertEqual(board.cooldown_text(c, now), "沒有額度,到 %s 再試" % left)
        m = {"command": "member-x", "model": None, "state": "no_credit", "until": None}
        self.assertIn("沒有額度", board.cooldown_text(m, now))
        n = {"command": "codex", "model": None, "state": "needs_login", "until": None}
        self.assertIn("actl tickets login-ok codex", board.cooldown_text(n, now))


class AccountUsageUnits(unittest.TestCase):
    NOW = calendar.timegm((2026, 11, 6, 12, 0, 0, 0, 0, 0))

    def row(self, ago, command, **extra):
        r = {"role": "worker", "model": "m", "at": stamp(self.NOW - ago), "command": command,
             "input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 1000, "cache_write_tokens": 5,
             "usd": 0.5}
        r.update(extra)
        return r

    def test_window_rows_bounds(self):
        import board
        rows = [self.row(0, "a"), self.row(5 * 3600 - 1, "a"), self.row(5 * 3600, "a"), self.row(-60, "a"),
                {"at": "bad"}, {}]
        got = board.window_rows(rows, self.NOW, 5 * 3600)
        self.assertEqual(got, rows[:2], "a window is (now - span, now]; future and unreadable rows are left out")

    def test_account_usage_windows(self):
        import board
        rows = [self.row(60, "claude/a1"),                      # 5h, 24h, 7d
                self.row(6 * 3600, "claude/a1"),                # 24h, 7d
                self.row(3 * 86400, "claude/a1", usd=None),     # 7d
                self.row(8 * 86400, "claude/a1"),               # none
                self.row(3600, "codex", input_tokens=None, output_tokens=None, cache_read_tokens=None),
                self.row(3600, None)]
        cools = [{"command": "gone", "model": None, "state": "needs_login", "until": None}]
        got = board.account_usage(rows, self.NOW, cools)
        self.assertEqual([a["account"] for a in got], ["claude/a1", "codex", "gone", None])
        a1 = got[0]["windows"]
        self.assertEqual([a1[w]["runs"] for w in ("5h", "24h", "7d")], [1, 2, 3])
        self.assertEqual([a1[w]["tokens"] for w in ("5h", "24h", "7d")], [1110, 2220, 3330])
        self.assertEqual(a1["7d"]["usd"], 1.0, "a row without usd adds nothing")
        self.assertEqual(a1["7d"]["input_tokens"], 300)
        self.assertEqual(a1["7d"]["cache_write_tokens"], 15)
        codex = got[1]["windows"]["5h"]
        self.assertEqual((codex["runs"], codex["tokens"], codex["unknown_rows"]), (1, None, 1),
                         "unknown stays None, never 0")
        gone = got[2]
        self.assertEqual(gone["windows"]["7d"]["runs"], 0)
        self.assertEqual([c["state"] for c in gone["cooldown"]], ["needs_login"])
        self.assertEqual(got[3]["windows"]["5h"]["runs"], 1, "rows without a command are one row of their own")

    def test_cooldown_command(self):
        import board
        self.assertEqual(board.cooldown_command("claude opus", {"state": "quota"}), ("claude", "opus"))
        self.assertEqual(board.cooldown_command("claude/a1 opus", {"state": "quota"}), ("claude/a1", "opus"))
        self.assertEqual(board.cooldown_command("claude", {"state": "quota"}), ("claude", None))
        self.assertEqual(board.cooldown_command("codex", {"state": "needs_login"}), ("codex", None))
        self.assertEqual(board.cooldown_command("/opt/bin/wrap --x y", {"state": "no_credit", "page": "wrap"}),
                         ("wrap", None))
        self.assertEqual(board.cooldown_command("/opt/bin/wrap --x y", {"state": "no_credit"}), ("wrap", None))


class BoardApi(LoopCase):
    """Served board: every endpoint needs the key, answers JSON and never carries a secret."""

    ENDPOINTS = ("status", "inbox", "accounts", "usage")

    def fixture(self):
        now = int(time.time())
        self.add(1, title="Alpha")
        self.add(2, title="Beta")
        until = stamp(now + 83 * 60)

        def change(tx):
            t = tx.ticket("1")
            t.update(state="stuck", round=2, stuck={"reason": "rounds", "text": "x"},
                     cost=[{"role": "worker", "model": "opus", "command": "claude/a1", "at": stamp(now - 60),
                            "input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 1000, "usd": 0.25}])
            tx.put_ticket(t)
            tx.write("inbox/p1.json", {"kind": "decision", "ref": "1", "text": "stuck on Alpha",
                                       "at": osx.now(), "acked": False})
            tx.write("inbox/p0.json", {"kind": "created", "ref": "2", "text": "read already",
                                       "at": osx.now(), "acked": True})
        self.pool.update(change, "test: api fixture")
        reg = os.environ["KEEPDAG_ACCOUNTS_DIR"]
        for cli, name, kind in (("claude", "a1", "login"), ("claude", "k1", "api_key")):
            d = os.path.join(reg, cli, name)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "account.json"), "w") as fh:
                json.dump({"cli": cli, "kind": kind, "priority": 1}, fh)
            if kind == "api_key":
                with open(os.path.join(d, "key"), "w") as fh:
                    fh.write(API_KEY + "\n")
                os.chmod(os.path.join(d, "key"), 0o600)
            else:
                with open(os.path.join(d, ".credentials.json"), "w") as fh:
                    json.dump({"token": LOGIN_SECRET}, fh)
        with open(os.environ["KEEPDAG_COOLDOWN_FILE"], "w") as fh:
            json.dump({"version": 1, "commands": {
                "claude/a1 opus": {"state": "quota", "until": until, "since": stamp(now - 60), "text": "limit",
                                   "project": "p", "role": "worker"},
                "/opt/wrap --token " + API_KEY: {"state": "no_credit", "until": until, "since": stamp(now),
                                                  "text": "Credit balance is too low", "project": "p",
                                                  "role": "worker", "command": "/opt/wrap", "member": None,
                                                  "page": "wrap"},
                "old": {"state": "quota", "until": stamp(now - 600), "since": stamp(now - 900)}}}, fh)
        return now

    def start(self):
        key = os.path.join(self.tmp, "board-key")
        with open(key, "w") as fh:
            fh.write(KEY + "\n")
        proc = subprocess.Popen(["python3", os.path.join(LOOP, "board.py"), "serve", "--port", "0", "--key-file", key],
                                cwd=self.proj, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.kill(), proc.wait(), proc.stdout.close(), proc.stderr.close()))
        line = proc.stdout.readline()
        m = re.search(r"http://127\.0\.0\.1:(\d+)/", line)
        self.assertTrue(m, "board did not print its address: %r %r" % (line, proc.poll()))
        return int(m.group(1))

    def call(self, port, path, headers=None):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", path, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.getheader("Content-Type") or "", resp.read().decode("utf-8")
        finally:
            conn.close()

    def get(self, port, name):
        status, ctype, body = self.call(port, "/api/" + name, {"X-Board-Key": KEY})
        self.assertEqual(status, 200, body[:500])
        self.assertTrue(ctype.startswith("application/json"), ctype)
        return body, json.loads(body)

    def test_endpoints_need_the_key_and_keep_the_host_rule(self):
        self.fixture()
        port = self.start()
        for name in self.ENDPOINTS:
            with self.subTest(name=name):
                self.assertEqual(self.call(port, "/api/" + name)[0], 403)
                self.assertEqual(self.call(port, "/api/" + name, {"X-Board-Key": "wrong"})[0], 403)
                self.assertEqual(self.call(port, "/api/" + name, {"X-Board-Key": KEY, "Host": "evil.example"})[0], 403)
                self.assertEqual(self.call(port, "/prefix/api/" + name, {"X-Board-Key": KEY})[0], 200,
                                 "the board works under a path prefix")
        self.assertEqual(self.call(port, "/api/nope", {"X-Board-Key": KEY})[0], 404)
        self.assertEqual(self.call(port, "/status", {"X-Board-Key": KEY})[0], 404)

    def test_cookie_works_as_for_the_page(self):
        import board
        self.fixture()
        port = self.start()
        cookie = "%s=%s" % (board.COOKIE, board.cookie_value(KEY))
        self.assertEqual(self.call(port, "/api/status", {"Cookie": cookie})[0], 200)

    def test_a_hard_block_stop_waits_for_the_user(self):
        self.fixture()
        self.add(2, title="Beta", state="stuck", stuck={"reason": "hard_block", "text": "x", "at": osx.now()})
        self.assertEqual(self.get(self.start(), "status")[1]["waiting"], 1)

    def test_shapes_and_no_secrets(self):
        now = self.fixture()
        port = self.start()
        bodies = {}
        for name in self.ENDPOINTS:
            bodies[name] = self.get(port, name)
        raw = "\n".join(b for b, _ in bodies.values())
        for secret in (KEY, API_KEY, LOGIN_SECRET):
            self.assertNotIn(secret, raw)

        status = bodies["status"][1]
        self.assertEqual(status["tickets"]["total"], 2)
        self.assertEqual(status["tickets"]["by_state"], {"ready": 1, "stuck": 1})
        self.assertEqual([t["id"] for t in status["tickets"]["rows"]], ["1", "2"])
        self.assertEqual(status["tickets"]["rows"][0]["title"], "Alpha")
        self.assertIsInstance(status["groups"], list)
        self.assertEqual(status["waiting"], 0, "the stuck ticket is the main session's")

        inbox = bodies["inbox"][1]
        self.assertEqual([p["name"] for p in inbox["pages"]], ["p1"])
        self.assertEqual(inbox["pages"][0]["kind"], "decision")
        self.assertEqual(inbox["pages"][0]["text"], "stuck on Alpha")

        acc = bodies["accounts"][1]
        rows = {a["id"]: a for a in acc["accounts"]}
        self.assertEqual(sorted(rows), ["claude/a1", "claude/k1"])
        for a in rows.values():
            self.assertNotIn("dir", a)
            self.assertNotIn("key", a)
        self.assertEqual(rows["claude/a1"]["state"], "quota")
        self.assertTrue(rows["claude/a1"]["files_present"])
        self.assertEqual(rows["claude/k1"]["state"], "ok")
        self.assertTrue(rows["claude/k1"]["files_present"])
        cools = {c["command"]: c for c in acc["cooldown"]}
        self.assertEqual(sorted(cools), ["claude/a1", "wrap"], "an expired quota record is not listed")
        self.assertEqual(cools["wrap"]["state"], "no_credit")
        self.assertGreater(cools["claude/a1"]["left_seconds"], 80 * 60)
        self.assertLessEqual(cools["claude/a1"]["left_seconds"], 83 * 60)
        for c in cools.values():
            self.assertNotIn("text", c)
            self.assertNotIn("key", c)

        usage = bodies["usage"][1]
        self.assertEqual([w["name"] for w in usage["windows"]], ["5h", "24h", "7d"])
        self.assertEqual(usage["total"]["5h"]["runs"], 1)
        self.assertEqual(usage["total"]["5h"]["tokens"], 1110)
        by = {a["account"]: a for a in usage["accounts"]}
        self.assertEqual(sorted(by, key=str), ["claude/a1", "wrap"])
        self.assertEqual(by["claude/a1"]["windows"]["24h"]["usd"], 0.25)
        self.assertEqual(by["claude/a1"]["cooldown"][0]["state"], "quota")
        self.assertEqual(by["wrap"]["windows"]["7d"]["runs"], 0)
        self.assertIn("worker", usage["roles"])
        self.assertIn("opus", usage["models"])
        self.assertLess(abs(calendar.timegm(time.strptime(usage["now"], "%Y-%m-%dT%H:%M:%SZ")) - now), 60)


class TokensTabAccounts(LoopCase):
    """The Token tab's per-account section and the countdown where a quota wait is shown."""

    def test_account_section(self):
        import board
        from core.config import Config
        now = local_noon()
        self.add(1, title="Alpha")

        def change(tx):
            t = tx.ticket("1")
            t["cost"] = [{"role": "worker", "model": "opus", "command": "claude/a1", "at": stamp(now - 60),
                          "input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 1000},
                         {"role": "worker", "model": "opus", "command": "claude/a1", "at": stamp(now - 7 * 3600),
                          "input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 1000}]
            tx.put_ticket(t)
        self.pool.update(change, "test: cost rows")
        until = stamp(now + 83 * 60)
        with open(os.environ["KEEPDAG_COOLDOWN_FILE"], "w") as fh:
            json.dump({"version": 1, "commands": {"claude/a1 opus": {"state": "quota", "until": until,
                                                                     "since": stamp(now)}}}, fh)
        page = board.render(Config(self.proj), self.snap(), query={"tab": "tokens"}, now=now)
        start = page.find('<section id="accounts">')
        self.assertGreaterEqual(start, 0)
        section = page[start:page.find("</section>", start)]
        self.assertIn("依帳號", section)
        row = re.search(r"<tr data-account=\"claude/a1\">(.*?)</tr>", section, re.S)
        self.assertTrue(row, section)
        cells = [re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row.group(1), re.S)]
        self.assertEqual(cells[0], "claude/a1")
        self.assertEqual(cells[1:7], ["1", "1,110", "2", "2,220", "2", "2,220"])
        self.assertEqual(cells[7], "額度用完(opus),到 %s(尚餘 1h 23m)" % time.strftime("%H:%M", time.localtime(now + 83 * 60)))

    def test_ticket_and_group_quota_waits_count_down(self):
        import board
        from core.config import Config
        now = local_noon()
        until = stamp(now + 83 * 60)
        self.add(1, title="Alpha")

        def change(tx):
            t = tx.ticket("1")
            t.update(state="running", waiting={"reason": "quota", "until": until, "since": stamp(now)})
            tx.put_ticket(t)
            tx.put_group({"id": "g1", "branch": "int/g1", "state": "fixing", "members": [], "fix_round": 1,
                          "waiting": {"reason": "quota", "since": stamp(now), "until": until}})
        self.pool.update(change, "test: quota waits")
        page = board.render(Config(self.proj), self.snap(), query={"tab": "tickets"}, now=now)
        left = board.countdown(until, now)
        self.assertIn("額度用完,等到 %s 再跑" % left, page)
        self.assertIn("修紅中(額度用完,等到 %s)" % left, page)


if __name__ == "__main__":
    unittest.main()
