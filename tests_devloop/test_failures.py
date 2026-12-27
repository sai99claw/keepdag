"""Failures counted from the runs' tool results (core/failures.py) and shown to the consolidator."""

import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP  # noqa: E402
sys.path.insert(0, LOOP)
from core import agents, failures, memory  # noqa: E402

GLOB = "(eval):1: no matches found: --include=*.py"


class Signatures(unittest.TestCase):
    def test_the_same_mistake_in_two_places_is_one_signature(self):
        one = failures.signatures("ok\n(eval):4: no matches found: --include=*.py\n")
        self.assertEqual(one, failures.signatures("(eval):11: no matches found: --include=*.py"))
        self.assertEqual(failures.signatures("fatal: path 'a/b.py' exists on disk, but not in 'int/g1'"),
                         failures.signatures("fatal: path 'c.py' exists on disk, but not in 'main'"))
        self.assertEqual(failures.signatures("sed: /a/b/c.js: No such file"), set(), "a form it does not know")

    def test_forms(self):
        for line in ("bash: foo: command not found", "/bin/bash: line 3: foo: command not found", "zsh: no such thing",
                     "sed: illegal option -- r", "ModuleNotFoundError: No module named 'x'",
                     "<tool_use_error>File has not been read yet.</tool_use_error>",
                     "PreToolUse:Read hook error: Blocked: this Read would load all of /a/b (9 bytes)"):
            with self.subTest(line=line):
                self.assertEqual(len(failures.signatures("before\n" + line + "\nafter")), 1)

    def test_a_red_test_and_a_word_inside_a_line_are_no_failures(self):
        self.assertEqual(failures.signatures("AssertionError: 1 != 2\nsee fatal: here\n  error: indented"), set())

    def test_no_name_path_or_token_stays(self):
        (sig,) = failures.signatures("error: cannot reach host.example.com with sk-abcdefghijklmnopqrstuvwxyz1234 in /Users/me/x")
        for secret in ("example", "abcdef", "me"):
            self.assertNotIn(secret, sig.replace("NAME", ""))
        self.assertLessEqual(len(failures.signature("error: " + "word " * 90)), failures.LENGTH)

    def test_of_run_counts_results_and_keeps_the_most_frequent(self):
        rare = ["error: kind %s" % c for c in "abcdefg"]
        got = failures.of_run([GLOB + "\n" + GLOB, GLOB] + rare)
        self.assertEqual((got[0]["times"], len(got)), (2, failures.KEPT))
        self.assertIn("no matches found", got[0]["what"])
        self.assertEqual(failures.of_run(["fine", ""]), [])


class Shared(unittest.TestCase):
    def row(self, *whats, **more):
        return dict({"failures": [{"what": w, "times": 2} for w in whats]}, **more)

    def test_only_what_many_runs_had(self):
        rows = [self.row("a", "b")] * 3 + [self.row("b")] + [self.row("c")] * 2 + [{"failures": None}, {}]
        self.assertEqual(failures.shared(rows), (6, [(4, 8, "b"), (3, 6, "a")]))
        self.assertEqual(failures.shared([self.row("a")] * 3 + [self.row()] * 200), (203, []), "3 of 203 runs is not many")

    def test_the_shares_of_one_split_run_count_once(self):
        rows = [self.row("a", split_over=["1", "2"], run_dir="r")] * 5
        self.assertEqual(failures.shared(rows), (1, []))


class ForTheConsolidator(unittest.TestCase):
    def snap(self, *rows):
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return types.SimpleNamespace(tickets={"1": {"cost": [dict(r, at=at) for r in rows]}}, groups={}, memory_state={}, inbox={})

    def test_the_readers_failures_are_named_for_role_and_model_files_only(self):
        row = {"role": "worker", "model": "opus", "failures": [{"what": "no matches `found`", "times": 2}]}
        snap = self.snap(row, row, row, dict(row, role="verifier", model="other"))
        for layer, name in (("role", "worker"), ("model", "opus")):
            text = memory.failures_section(snap, layer, name)
            self.assertIn("tool results of 3 runs", text)
            self.assertIn("- 3 runs, 6 times: `no matches 'found'`", text)
        for layer, name in (("role", "verifier"), ("project", "project")):
            self.assertEqual(memory.failures_section(snap, layer, name), "")
        self.assertEqual(memory.failures_section(None, "role", "worker"), "")


class FromTheRecords(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def write(self, rows):
        path = os.path.join(self.tmp, "x.jsonl")
        with open(path, "w") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in rows))
        return path

    def test_a_claude_transcript(self):
        def result(content, **more):
            return dict({"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t", "content": content}]}}, **more)
        got = agents.transcript_metrics(self.write([result(GLOB), result([{"type": "text", "text": GLOB}]),
                                                    result("fatal: a helper's", isSidechain=True)]))
        self.assertEqual([f["times"] for f in got["failures"]], [2])

    def test_a_codex_log(self):
        got = agents.log_metrics(self.write([{"type": "item.completed", "item": {
            "type": "command_execution", "aggregated_output": "bash: rg: command not found"}}]))
        self.assertEqual([f["times"] for f in got["failures"]], [1])


if __name__ == "__main__":
    unittest.main()
