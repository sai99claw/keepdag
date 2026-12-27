"""#73 (and #71 item 4): the opener's rule and soft cap on tickets per request, the request id on
tickets, per-run metrics (turns, peak context, largest tool results) and the usage numbers per
request, landed ticket and role in `actl tickets usage`, api/usage and the board's Token tab."""

import glob
import json
import os
import re
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HERE, LOOP, LoopCase  # noqa: E402,F401


class HomeInTmp(LoopCase):
    """HOME (and so ~/.claude and the per-user folder) inside the test's temp folder, in this process
    and in the scripts it starts."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home, exist_ok=True)
        os.environ["HOME"] = self.env["HOME"] = self.home
        os.environ["KEEPDAG_ROOT"] = self.proj
        os.environ.pop("DEVLOOP_SLOT", None)
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)


# ---------------------------------------------------------------- the opener's rule and cap


class CreatorRuleAndCap(HomeInTmp):

    CAP_LINE = ("the hand-in opens 3 tickets, more than this project's cap of 2 per request "
                "(devloop.max_tickets_per_request): merge the tickets that touch the same screen and can be "
                "verified together, or say in \"split_reason\" why they cannot be merged")
    REASON = "each part lands on its own and is large on its own"

    def request(self, rc):
        res = self.run_py("ticket_creator.py", "--request", "settings pages are messy")
        self.assertEqual(res.returncode, rc, res.stdout + res.stderr)
        return res

    def prompts(self, suffix="*"):
        return sorted(glob.glob(os.path.join(self.tmp, "wt", "runs", "creator", "*-a%s" % suffix, "prompt.md")))

    def read(self, path):
        with open(path) as fh:
            return fh.read()

    def pages(self, kind):
        return [p for p in self.snap().inbox.values() if p.get("kind") == kind]

    def section(self, prompt, head):
        lines = prompt.splitlines()
        self.assertIn(head, lines)
        start = lines.index(head)
        end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
        return "\n".join(lines[start + 1:end])

    def test_the_creator_prompt_holds_the_rule_and_the_split_reason_field(self):
        text = self.read(os.path.join(LOOP, "prompts", "creator.md"))
        flat = " ".join(text.split())
        self.assertIn("One ticket = the work one worker and one verifier can reasonably finish within their time "
                      "limits, and that delivers one behaviour completely when it lands", flat)
        self.assertIn("Changes from the same request that touch the same screen and can be verified together "
                      "go in one ticket", flat)
        self.assertIn("Split only when a part can land on its own and is large on its own, or when the DAG "
                      "needs it", flat)
        self.assertIn('"split_reason"', flat)
        # the rules that were there stay
        for kept in ("`acceptance`: a list of checkable statements", "`token_estimate`", "`test_plan`",
                     "`updates_tests`", "`needs_verifier`"):
            self.assertIn(kept, flat)

    def test_flaky_fix_notes_point_at_the_e2e_timing_rules(self):
        text = " ".join(self.read(os.path.join(LOOP, "prompts", "creator.md")).split())
        self.assertIn('When the request starts with "Flaky cases in group"', text)
        for words in ("no fixed sleeps", "final state", "loading placeholder", "deadline", "shared helper"):
            self.assertIn(words, text)

    def test_verifier_asserts_behaviour_not_how_it_is_built(self):
        text = " ".join(self.read(os.path.join(LOOP, "prompts", "verifier.md")).split())
        for words in ("Assert the behaviour a user or caller sees, not how it is built",
                      "only when the acceptance item itself states that value as the requirement",
                      "by role, label or visible text, not by CSS class or DOM id",
                      "never \"X appears nowhere in the project\""):
            self.assertIn(words, text)

    def test_worker_and_fixer_write_the_least_code(self):
        worker = " ".join(self.read(os.path.join(LOOP, "prompts", "worker.md")).split())
        for words in ("standard library",
                      "a dependency the project already has",
                      "never add a new dependency",
                      "trust boundary",
                      "data from being lost",
                      "security checks",
                      "accessibility",
                      "shortcut:"):
            self.assertIn(words, worker)

        fixer = " ".join(self.read(os.path.join(LOOP, "prompts", "fixer.md")).split())
        for words in ("add no new dependency",
                      "trust boundary",
                      "data from being lost",
                      "security checks",
                      "accessibility"):
            self.assertIn(words, fixer)

    def test_readme_recommends_the_e2e_timing_rules_for_tests_guide(self):
        text = " ".join(self.read(os.path.join(LOOP, "README.md")).split())
        self.assertIn("A project guide should give its e2e timing rules", text)
        for words in ("no fixed sleeps", "final state", "loading placeholder", "deadline", "shared helper"):
            self.assertIn(words, text)

    def test_the_opener_prompt_names_the_default_cap(self):
        self.request(0)
        body = self.section(self.read(self.prompts()[-1]), "## Tickets per request")
        self.assertIn("This project's cap is 10 tickets per request (devloop.max_tickets_per_request).", body)
        self.assertIn('"split_reason"', body)

    def test_the_opener_prompt_says_when_there_is_no_cap(self):
        self.config(max_tickets_per_request=None)
        self.request(0)
        body = self.section(self.read(self.prompts()[-1]), "## Tickets per request")
        self.assertIn("This project sets no cap", body)

    def test_over_the_cap_without_a_reason_twice_opens_nothing_and_the_page_lists_why(self):
        self.config(max_tickets_per_request=2)
        self.plan(creator={"-": ["three_new", "three_new"]})
        self.request(1)
        self.assertEqual(self.snap().tickets, {})
        texts = [p.get("text") or "" for p in self.pages("decision")]
        self.assertEqual(len(texts), 1, texts)
        self.assertIn("- " + self.CAP_LINE, texts[0].splitlines())

    def test_over_the_cap_the_retry_gets_the_feedback_and_a_reason_is_accepted_and_shown(self):
        self.config(max_tickets_per_request=2)
        self.plan(creator={"-": ["three_new", "three_new_reason"]})
        self.request(0)
        self.assertEqual(sorted(self.snap().tickets), ["1", "2", "3"])
        second = self.prompts("2")
        self.assertEqual(len(second), 1, "no second attempt")
        tail = self.read(second[0])
        tail = tail[tail.index("## Your previous hand-in was rejected"):]
        self.assertIn("- " + self.CAP_LINE, tail.splitlines())
        created = self.pages("created")
        self.assertEqual(len(created), 1, created)
        self.assertIn("why 3 tickets and not fewer (split_reason): " + self.REASON,
                      (created[0].get("text") or "").splitlines())
        self.assertEqual(created[0].get("split_reason"), self.REASON)

    def test_a_reason_on_the_first_hand_in_passes_at_once(self):
        self.config(max_tickets_per_request=2)
        self.plan(creator={"-": ["three_new_reason"]})
        self.request(0)
        self.assertEqual(len(self.prompts()), 1)

    def test_at_or_under_the_cap_and_without_a_cap_nothing_changes(self):
        self.plan(creator={"-": ["three_new"]})
        self.request(0)                          # default cap 10
        self.config(max_tickets_per_request=3)
        self.request(0)                          # exactly the cap
        self.config(max_tickets_per_request=None)
        self.request(0)                          # no cap
        self.assertEqual(len(self.snap().tickets), 9)
        for p in self.pages("created"):
            self.assertNotIn("split_reason", p)
            self.assertNotIn("split_reason", p.get("text") or "")

    def test_check_new_refuses_an_empty_reason_and_counts_against_the_cap(self):
        import ticket_creator
        from core.config import Config
        self.config(max_tickets_per_request=1)
        cfg = Config(self.proj)
        snap = self.snap()
        one = {"key": "new-1", "title": "t", "objective": "o", "acceptance": ["a"], "needs_verifier": True,
               "complexity": "simple", "token_estimate": 1}
        two = {"kind": "tickets", "tickets": [one, dict(one, key="new-2")],
               "dag": {"new-1": {"depends_on": [], "group": "new-g1"}, "new-2": {"depends_on": [], "group": "new-g1"}}}
        self.assertTrue(any("cap of 1 per request" in p for p in ticket_creator.check_new(two, snap, cfg)))
        self.assertEqual(ticket_creator.check_new(dict(two, split_reason="the DAG needs it"), snap, cfg), [])
        for bad in ("", "  ", 3, None):
            got = ticket_creator.check_new(dict(two, split_reason=bad), snap, cfg)
            self.assertTrue(any('"split_reason" must be a sentence' in p for p in got), (bad, got))
        self.assertEqual(ticket_creator.check_new(dict(two, tickets=[one], dag={"new-1": two["dag"]["new-1"]}),
                                                  snap, cfg), [])

    def test_the_cap_must_be_null_or_a_whole_number_of_one_or_more(self):
        from core import osx
        from core.config import Config
        for bad in (0, -1, 2.5, True, "10"):
            self.config(max_tickets_per_request=bad)
            with self.assertRaisesRegex(osx.OSFailure, "devloop.max_tickets_per_request must be null or a whole"):
                Config(self.proj)
        self.config(max_tickets_per_request=1)
        self.assertEqual(Config(self.proj).max_tickets_per_request, 1)

    def test_one_request_gives_its_tickets_and_pages_one_request_id(self):
        self.request(0)
        snap = self.snap()
        ids = {snap.ticket(i).get("request_id") for i in ("1", "2")}
        self.assertEqual(len(ids), 1, ids)
        rid = ids.pop()
        self.assertTrue(isinstance(rid, str) and rid.startswith("r-"), rid)
        self.assertEqual([p.get("request_id") for p in self.pages("created")], [rid])
        self.request(0)
        self.assertNotEqual(self.snap().ticket("3").get("request_id"), rid)
        self.plan(creator={"-": ["question"]})
        self.request(3)
        page = self.pages("decision")[0]
        self.assertTrue(page.get("request_id", "").startswith("r-"), page)
        self.assertNotIn(page.get("request_id"), (rid, self.snap().ticket("3").get("request_id")))


# ---------------------------------------------------------------- per-run metrics


def jline(rows):
    return "".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows)


class RunMetrics(HomeInTmp):
    """agents.claude_metrics / log_metrics / transcript_metrics, and the metrics on a run's cost row."""

    RESULT = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 7, "result": "ok",
              "session_id": "sess-m", "total_cost_usd": 0.5,
              "usage": {"input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 3,
                        "cache_creation_input_tokens": 4}}

    @staticmethod
    def assistant(mid, inp, read, write, tools=()):
        return {"type": "assistant", "message": {
            "id": mid, "role": "assistant",
            "content": [{"type": "tool_use", "id": tid, "name": name, "input": {}} for tid, name in tools],
            "usage": {"input_tokens": inp, "output_tokens": 50, "cache_read_input_tokens": read,
                      "cache_creation_input_tokens": write}}}

    @staticmethod
    def result(tid, content):
        return {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid, "content": content}]}}

    def transcript(self, cwd, sid="sess-m"):
        """A recorded main transcript: 3 calls (one streamed in two lines), 4 tool results, a sidechain
        row bigger than all of them that must not count."""
        rows = [
            self.assistant("m1", 10, 1000, 500, [("t1", "Read")]),
            self.result("t1", "x" * 28000),
            self.assistant("m2", 5, 1500, 200, [("t2", "Bash"), ("t3", "Grep")]),
            self.assistant("m2", 5, 1500, 200),
            self.result("t2", [{"type": "text", "text": "y" * 78000}, {"type": "image", "source": {}}]),
            self.result("t3", "é" * 100),                         # 200 bytes in UTF-8
            {"isSidechain": True, "type": "assistant", "message": {"id": "s1", "role": "assistant", "content": [],
                                                                   "usage": {"input_tokens": 999999}}},
            {"isSidechain": True, "type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "zz", "content": "z" * 500000}]}},
            self.assistant("m3", 1, 2600, 0, [("t4", "Read")]),
            self.result("t4", "w" * 10),
            "not json",
        ]
        folder = os.path.join(self.home, ".claude", "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(cwd)))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, sid + ".jsonl"), "w") as fh:
            fh.write(jline(rows))
        return folder

    TOP = [{"tool": "Bash", "bytes": 78000}, {"tool": "Read", "bytes": 28000}, {"tool": "Grep", "bytes": 200}]

    def log(self, rows, name="claude.log"):
        path = os.path.join(self.tmp, name)
        with open(path, "w") as fh:
            fh.write(jline(rows))
        return path

    def test_claude_turns_from_the_result_line_and_peak_and_tools_from_the_transcript(self):
        from core import agents
        self.transcript(self.proj)
        got = agents.claude_metrics(self.log(["text", self.RESULT]), self.proj, "sess-m")
        self.assertEqual(got, {"turns": 7, "peak_context_tokens": 2601, "top_tool_results": self.TOP, "failures": []})

    def test_without_a_result_line_turns_are_the_transcripts_assistant_messages(self):
        from core import agents
        self.transcript(self.proj)
        got = agents.claude_metrics(self.log(["killed"]), self.proj, "sess-m")
        self.assertEqual(got["turns"], 3)
        self.assertEqual(got["peak_context_tokens"], 2601)

    def test_without_a_transcript_only_turns_are_known(self):
        from core import agents
        got = agents.claude_metrics(self.log([self.RESULT]), self.proj, "sess-m")
        self.assertEqual(got, {"turns": 7, "peak_context_tokens": None, "top_tool_results": None, "failures": None})
        got = agents.claude_metrics(self.log(["plain"]), self.proj, None)
        self.assertEqual(got, {"turns": None, "peak_context_tokens": None, "top_tool_results": None, "failures": None})
        got = agents.claude_metrics(os.path.join(self.tmp, "missing.log"), self.proj, "")
        self.assertEqual(got, dict.fromkeys(agents.METRICS))

    def test_codex_log_gives_tool_results_only_and_other_logs_nothing(self):
        from core import agents
        events = [{"type": "thread.started", "thread_id": "t-1"},
                  {"type": "item.completed", "item": {"type": "command_execution", "aggregated_output": "a" * 40}},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": "b" * 900}},
                  {"type": "item.completed", "item": {"type": "command_execution", "aggregated_output": "c" * 70}},
                  {"type": "turn.completed", "usage": {"input_tokens": 10}}]
        got = agents.log_metrics(self.log(events, "codex.log"))
        self.assertEqual(got, {"turns": None, "peak_context_tokens": None, "top_tool_results": [
            {"tool": "command_execution", "bytes": 70}, {"tool": "command_execution", "bytes": 40}], "failures": []})
        got = agents.log_metrics(self.log(events[:1] + events[-1:], "codex2.log"))
        self.assertEqual(got["top_tool_results"], [])
        self.assertEqual(agents.log_metrics(self.log(["hello", self.RESULT], "other.log")),
                         dict.fromkeys(agents.METRICS))

    # ------------------------------------------------------------ on the run's cost row

    def bin_script(self, name, lines):
        d = os.path.join(self.tmp, "bin")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n" + "\n".join(lines) + "\n")
        os.chmod(path, 0o755)
        return path

    def start_cost(self, cmd, run, timeout=30):
        from core import agents
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=[[cmd]]))
        hand = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, run),
                            timeout).finish()
        self.assertIsInstance(hand.cost, dict, "the run has no cost row")
        return hand.cost

    def test_a_claude_runs_cost_row_carries_the_metrics(self):
        self.transcript(self.proj)
        data = os.path.join(self.tmp, "claude.out")
        with open(data, "w") as fh:
            fh.write(jline([self.RESULT]))
        cmd = self.bin_script("claude", ["cat >/dev/null", "cat '%s'" % data,
                                         "echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        cost = self.start_cost(cmd, "run-claude")
        self.assertEqual((cost.get("turns"), cost.get("peak_context_tokens"), cost.get("top_tool_results")),
                         (7, 2601, self.TOP))
        self.assertEqual(cost.get("input_tokens"), 1, "the token counts are unchanged")

    def test_a_stopped_claude_run_has_metrics_from_its_transcript(self):
        self.transcript(self.proj)
        cmd = self.bin_script("claude", ["cat >/dev/null", "sleep 30"])
        cost = self.start_cost(cmd, "run-stop", timeout=2)
        self.assertEqual(cost.get("outcome"), "timeout")
        self.assertEqual((cost.get("turns"), cost.get("peak_context_tokens"), cost.get("top_tool_results")),
                         (3, 2601, self.TOP))

    def test_another_programs_row_has_null_metrics(self):
        self.transcript(self.proj)
        data = os.path.join(self.tmp, "agent.out")
        with open(data, "w") as fh:
            fh.write(jline([self.RESULT]))
        cmd = self.bin_script("agent.sh", ["cat >/dev/null", "cat '%s'" % data,
                                           "echo '{\"kind\": \"done\"}' > \"$DEVLOOP_RESULT\""])
        cost = self.start_cost(cmd, "run-sh")
        for k in ("turns", "peak_context_tokens", "top_tool_results", "failures"):
            self.assertIn(k, cost)
            self.assertIsNone(cost[k], k)


# ---------------------------------------------------------------- the numbers


def row(role, inp, out, read, usd, at="2026-12-01T10:00:00Z", **extra):
    r = {"role": role, "model": "m", "command": "claude", "input_tokens": inp, "output_tokens": out,
         "cache_read_tokens": read, "cache_write_tokens": 0, "usd": usd, "at": at, "run_dir": "/r/%s" % role}
    r.update(extra)
    return r


class UsageNumbers(HomeInTmp):
    """board_data.usage_breakdown on a small synthetic pool; `actl tickets usage`; api/usage; the board."""

    def setUp(self):
        super().setUp()
        import ticket_creator
        opener = row("creator", 300, 30, 3000, 0.3, run_dir="/r/open-a", turns=9, peak_context_tokens=40000,
                     top_tool_results=[{"tool": "Read", "bytes": 5000}])
        a1, a2 = ticket_creator.split(opener, ["1", "2"])
        # request A: #1 landed, #2 landed; request B (an old ticket: no request_id, only its text): #3 ready
        self.add(1, state="landed", request_id="r-A", request="settings pages are messy", cost=[
            a1, row("worker", 100, 10, 1000, 1.0, turns=20, peak_context_tokens=70000,
                    top_tool_results=[{"tool": "Bash", "bytes": 78000}, {"tool": "Read", "bytes": 28000}]),
            row("verifier", 200, 20, 2000, 2.0, turns=40, peak_context_tokens=162000,
                top_tool_results=[{"tool": "Read", "bytes": 30000}])])
        self.add(2, state="landed", request_id="r-A", request="settings pages are messy", cost=[
            a2, row("worker", 10, 1, 100, 0.1, turns=None, peak_context_tokens=None, top_tool_results=None)])
        self.add(3, state="ready", request="old words", cost=[row("worker", 1, 1, 1, None)])
        self.add(4, state="landed", request="old words", cost=[])
        # a request whose opener asked a question: its row stays on the page
        self.pool.report("decision", "request", "q", request="what to build", request_id="r-Q",
                         cost=[row("creator", 7, 7, 7, 0.07, turns=2)])

        def group(tx):
            tx.put_group({"id": "g1", "state": "landed", "members": ["1", "2"],
                          "cost": [row("merger", 5, 5, 5, 0.05)]})
        self.pool.update(group, "test: group")

    def data(self, **kw):
        import board_data
        return board_data.usage_breakdown(self.snap(), **kw)

    def test_per_request(self):
        reqs = dict((r["request"], r) for r in self.data()["requests"])
        a = reqs["r-A"]
        self.assertEqual((a["tickets"], a["ticket_ids"], a["landed"], a["runs"]), (2, ["1", "2"], 2, 4))
        # tokens = input + output + cache read: opener 3330 + 1110 + 2220 + 111
        self.assertEqual(a["tokens"], 3330 + 1110 + 2220 + 111)
        self.assertAlmostEqual(a["usd"], 0.3 + 1.0 + 2.0 + 0.1)
        self.assertEqual(a["text"], "settings pages are messy")
        old = [r for k, r in reqs.items() if k.startswith("text:")]
        self.assertEqual(len(old), 1, reqs)
        self.assertEqual((old[0]["ticket_ids"], old[0]["landed"], old[0]["tokens"], old[0]["usd"]),
                         (["3", "4"], 1, 3, None))
        self.assertIsNone(old[0]["request_id"])
        q = reqs["r-Q"]
        self.assertEqual((q["tickets"], q["runs"], q["tokens"]), (0, 1, 21))
        self.assertEqual([r["request"] for r in self.data()["requests"]][0], "r-A", "most tokens first")

    def test_per_landed_ticket_and_outside(self):
        d = self.data()
        landed = d["landed"]
        # #1: 1665 + 1110 + 2220 (its opener share is 1665 of the 3330); #2: 1665 + 111; #4: no rows
        self.assertEqual((landed["tickets"], landed["unknown_tickets"]), (3, 1))
        self.assertEqual(landed["tokens"], 1665 + 1110 + 2220 + 1665 + 111)
        self.assertEqual(landed["tokens_per_ticket"], round((1665 + 1110 + 2220 + 1665 + 111) / 2.0))
        self.assertEqual([x["id"] for x in landed["top"]], ["1", "2"])
        self.assertEqual(d["outside_requests"]["tokens"], 15)
        self.assertEqual(d["outside_requests"]["runs"], 1)

    def test_per_role_and_per_run(self):
        d = self.data()
        roles = d["roles"]
        self.assertEqual(sorted(roles), ["creator", "merger", "verifier", "worker"])
        c = roles["creator"]
        self.assertEqual((c["runs"], c["measured_runs"], c["turns_total"], c["turns_max"]), (2, 2, 11, 9))
        self.assertEqual(c["tokens"], 3330 + 21)
        w = roles["worker"]
        self.assertEqual((w["runs"], w["measured_runs"], w["turns_mean"], w["peak_context_max"]), (3, 1, 20, 70000))
        self.assertEqual((roles["verifier"]["peak_context_mean"], roles["merger"]["turns_mean"]), (162000, None))
        runs = d["runs"]
        self.assertEqual((runs["runs"], runs["measured_runs"], runs["turns_max"], runs["peak_context_max"]),
                         (7, 4, 40, 162000))
        self.assertEqual(runs["peak_context_mean"], round((40000 + 70000 + 162000) / 3.0))
        tools = d["largest_tool_results"]
        self.assertEqual([(t["bytes"], t["tool"], t["role"], t["owner"]) for t in tools],
                         [(78000, "Bash", "worker", "#1"), (30000, "Read", "verifier", "#1"),
                          (28000, "Read", "worker", "#1"), (5000, "Read", "creator", "#1")],
                         "a split opener run's tool results count once")
        self.assertEqual(len(self.data(top=2)["largest_tool_results"]), 2)

    def test_since_keeps_recent_rows(self):
        import calendar
        late = row("worker", 1000, 0, 0, 1.0, at="2026-12-04T00:00:00Z")
        self.add(5, state="landed", request_id="r-A", request="settings pages are messy", cost=[late])
        d = self.data(since=calendar.timegm(time.strptime("2026-12-03T00:00:00Z", "%Y-%m-%dT%H:%M:%SZ")))
        self.assertEqual([(r["request"], r["tokens"], r["tickets"]) for r in d["requests"]], [("r-A", 1000, 3)])
        self.assertEqual((d["landed"]["tickets"], d["runs"]["runs"]), (1, 1))
        self.assertEqual(d["since"], "2026-12-03T00:00:00Z")

    def test_cli_text_and_json(self):
        res = self.run_py("tickets.py", "usage")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = res.stdout
        self.assertIn("tokens = input + output + cache read", out)
        line = [l for l in out.splitlines() if l.strip().startswith("r-A")]
        self.assertEqual(len(line), 1, out)
        self.assertEqual(line[0].split()[:5], ["r-A", "2", "2", "4", format(3330 + 1110 + 2220 + 111, ",")])
        self.assertIn("landed tickets: 3, tokens 6,771 (3,386 per ticket)", out)
        self.assertTrue(any(l.split()[:4] == ["verifier", "1", "2,220", "$2.00"] for l in
                            (x.strip() for x in out.splitlines())), out)
        self.assertTrue(any("78,000 B" in l and "Bash" in l and "#1" in l for l in out.splitlines()), out)
        res = self.run_py("tickets.py", "usage", "--json", "--top", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["requests"][0]["request"], "r-A")
        self.assertEqual(len(data["largest_tool_results"]), 1)
        self.assertEqual(data["roles"]["verifier"]["turns_max"], 40)

    def test_actl_routes_tickets_usage(self):
        import subprocess
        res = subprocess.run([os.path.join(os.path.dirname(LOOP), "bin", "actl"), "-C", self.proj, "tickets",
                              "usage", "--json"], env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(json.loads(res.stdout)["requests"][0]["request"], "r-A")

    def test_api_usage_carries_the_breakdown(self):
        import board
        from core.config import Config
        body = json.loads(board.api_body(Config(self.proj), self.snap(), "usage", time.time()))
        self.assertIn("roles", body)                                  # the windows stay
        b = body["breakdown"]
        self.assertEqual(b["requests"][0]["request"], "r-A")
        self.assertEqual(b["landed"]["tickets"], 3)
        self.assertEqual(b["runs"]["turns_max"], 40)

    def test_the_token_tab_shows_the_request_and_run_tables(self):
        import board
        from core.config import Config
        html = board.render_tokens_tab(Config(self.proj), self.snap(), {}, time.time())
        self.assertIn('<section id="requests"><h2>依需求</h2>', html)
        self.assertIn('data-request="r-A"', html)
        self.assertIn('<section id="runs">', html)
        self.assertRegex(html, r'<tr data-role="verifier"><td>verifier</td><td class="n">1</td><td class="n">1</td>'
                               r'<td class="n">40</td><td class="n">40</td><td class="n">162,000</td>')

    def test_models_used_and_model_version_display(self):
        from core import agents
        import board_data, board_render
        claude_log = os.path.join(self.tmp, "claude.log")
        with open(claude_log, "w") as fh:
            fh.write(json.dumps({
                "type": "result",
                "total_cost_usd": 0.5,
                "session_id": "s1",
                "usage": {"input_tokens": 10, "output_tokens": 5,
                          "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
                "modelUsage": {
                    "claude-opus-5-6": {"inputTokens": 8, "outputTokens": 4,
                                        "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0},
                    "claude-haiku-4-5": {"inputTokens": 2, "outputTokens": 1,
                                         "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0},
                },
            }) + "\n")
        u = agents.usage_from_log(claude_log)
        self.assertEqual(u["models_used"], ["claude-haiku-4-5", "claude-opus-5-6"])

        codex_log = os.path.join(self.tmp, "codex.log")
        with open(codex_log, "w") as fh:
            fh.write(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 0,
                                                                      "output_tokens": 5}}) + "\n")
        self.assertNotIn("models_used", agents.usage_from_log(codex_log))
        self.assertNotIn("models_used", agents.usage_from_log(os.path.join(self.tmp, "missing.log")))

        self.assertEqual(agents.model_version("opus", ["claude-haiku-4-5", "claude-opus-5-6"]), "claude-opus-5-6")
        self.assertEqual(agents.model_version("sonnet", ["claude-opus-5-6"]), "claude-opus-5-6")
        self.assertIsNone(agents.model_version("sonnet", ["claude-haiku-4-5", "claude-opus-5-6"]))
        self.assertIsNone(agents.model_version("opus", ["claude-opus-5-5", "claude-opus-5-6"]))
        self.assertIsNone(agents.model_version("opus", None))

        row = {"role": "worker", "model": "opus", "models_used": ["claude-haiku-4-5", "claude-opus-5-6"],
               "seconds": 12, "outcome": "done"}
        self.assertEqual(board_data.cost_value(row, "model"), "opus (claude-opus-5-6)")
        self.assertIn("opus (claude-opus-5-6)", board_render.render_cost_table([row]))
        self.assertIn("opus (claude-opus-5-6)", board_render.render_timeline([], [row]))
        same = {"role": "worker", "model": "claude-opus-5-6", "models_used": ["claude-opus-5-6"]}
        self.assertEqual(board_data.cost_value(same, "model"), "claude-opus-5-6")
        old = {"role": "worker", "model": "opus", "seconds": 12, "outcome": "done"}
        self.assertEqual(board_data.cost_value(old, "model"), "opus")


if __name__ == "__main__":
    unittest.main()
