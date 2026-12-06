"""#82: a prompt too large for a command. The merger prompt names the tickets' tests in short (the
full ids go to a file in the run dir); a command whose known prompt limit (devloop.prompt_limits,
built in: agy) is below the prompt is not started and the chain falls through, for every role; an
adapter's refusal of the prompt for its size is a fall-through too, not the agent's failure; a chain
none of whose commands can take the prompt ends with a clear problem, and the merge step pages at once
without a second attempt. Run: cd tests_devloop && python3 -m unittest test_prompt_size"""

import json
import os
import subprocess
import sys
import tempfile
import shutil
import unittest
from unittest import mock

from loop_harness import AGENT, HERE, LOOP, LoopCase, git

sys.path.insert(0, os.path.join(os.path.dirname(LOOP), "scripts"))
import testids  # noqa: E402
from core import agents, mergegate, osx  # noqa: E402

BIG = 130 * 1024     # a prompt over agy's 122880 bytes


class Cfg:
    def __init__(self, limits=None):
        self.values = {"prompt_limits": limits or {}}


class IdParent(unittest.TestCase):
    def test_parent_follows_the_nesting_rule(self):
        for ident, want in (("mod.Class.test_x", "mod.Class"), ("mod.Class", "mod"), ("mod", None),
                            ("pkg.sub.test_mod", "pkg.sub"),
                            ("tests/test_a.py::TestX::test_y[a.b-c]", "tests/test_a.py::TestX::test_y"),
                            ("tests/test_a.py::TestX::test_y", "tests/test_a.py::TestX"),
                            ("tests/test_a.py::TestX", "tests/test_a.py"), ("tests/test_a.py", None),
                            ("test_a.py", None), ("mod.Class.test[x.y]", "mod.Class.test"),
                            ("T12Acceptance", None), ("", None)):
            with self.subTest(ident=ident):
                self.assertEqual(testids.parent(ident), want)
                if want is not None:
                    self.assertTrue(testids.nested(ident, want))


class Compact(unittest.TestCase):
    def ids(self, modules=15, per=178):
        return ["test_m%02d.Test%d.test_%d" % (m, c, i) for m in range(modules) for c in range(2)
                for i in range(per // 2)]

    def test_a_short_list_is_kept_as_it_is(self):
        ids = ["case_1.T1Acceptance.test_it", "test_x.TestA.test_a", "test_x.TestA.test_a"]
        self.assertEqual(mergegate.compact(ids), [("case_1.T1Acceptance.test_it", 1), ("test_x.TestA.test_a", 1)])

    def test_thousands_of_methods_collapse_to_their_modules(self):
        ids = self.ids()
        self.assertEqual(len(ids), 2670)
        got = mergegate.compact(ids)
        self.assertEqual(len(got), 15)
        self.assertEqual(got[0], ("test_m00", 178))
        self.assertEqual(sum(n for _, n in got), len(ids))
        # with room for the classes, the classes are named
        self.assertEqual(mergegate.compact(ids[:178 * 2], most=4)[0], ("test_m00.Test0", 89))

    def test_pytest_ids_and_ids_without_parents(self):
        ids = ["t/test_a.py::TestX::test_%d[p%d]" % (i, j) for i in range(20) for j in range(3)] + \
              ["t/test_b.py::test_%d" % i for i in range(20)] + ["T7Acceptance", "smoke"]
        got = mergegate.compact(ids, most=4)
        self.assertEqual(got, [("t/test_a.py", 60), ("t/test_b.py", 20), ("T7Acceptance", 1), ("smoke", 1)])
        # names that cannot collapse further stay, even above `most`
        self.assertEqual(len(mergegate.compact(["a%d" % i for i in range(30)], most=4)), 30)


class Listing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="listing-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_the_issue_case_is_short_and_the_full_ids_are_in_the_file(self):
        """g158: 2,666 ids from 15 modules made a 945,270-byte section; now one short line per ticket."""
        ids = ["test_web_states.TestPage%d.test_case_%d" % (c, i) for c in range(40) for i in range(50)] + \
              ["test_m%02d.TestX.test_%d" % (m, i) for m in range(14) for i in range(47)] + \
              ["case_158.T158Acceptance.test_it"]
        plan = [{"ticket": "158", "ids": ids, "from": {}}, {"ticket": "159", "ids": ["test_one.T.test"], "from": {}}]
        text = mergegate.listing(plan, self.dir)
        self.assertLess(len(text), mergegate.LISTING_LIMIT)
        self.assertIn("- #158 (%d ids): test_web_states (2000 ids), test_m00 (47 ids)" % len(ids), text)
        self.assertIn("- #159 (1 id): test_one.T.test", text)
        path = os.path.join(self.dir, mergegate.IDS_FILE)
        self.assertIn(path, text)
        with open(path) as fh:
            self.assertEqual(json.load(fh), [{"ticket": "158", "ids": ids}, {"ticket": "159", "ids": ["test_one.T.test"]}])

    def test_the_section_has_a_hard_cap(self):
        """Ids that cannot collapse (no parent) and many tickets: lines and the whole stay capped."""
        plan = [{"ticket": str(t), "ids": ["%s_id_%d_%s" % ("x" * 80, i, t) for i in range(40)], "from": {}}
                for t in range(200)]
        text = mergegate.listing(plan, self.dir)
        self.assertLessEqual(len(text), mergegate.LISTING_LIMIT)
        self.assertIn("more name(s)", text)
        self.assertIn("more ticket(s): their tests are listed only in the file below", text)
        for line in text.splitlines():
            self.assertLessEqual(len(line), mergegate.LINE_LIMIT, line[:80])
        with open(os.path.join(self.dir, mergegate.IDS_FILE)) as fh:
            self.assertEqual(len(json.load(fh)), 200)

    def test_no_plan_writes_no_file(self):
        self.assertIn("no merged ticket of the group has a test id", mergegate.listing([], self.dir))
        self.assertFalse(os.path.exists(os.path.join(self.dir, mergegate.IDS_FILE)))


class Limits(unittest.TestCase):
    def test_built_in_agy_limit(self):
        self.assertEqual(agents.PROMPT_LIMITS["agy"], 122880)
        self.assertEqual(agents.prompt_limit(Cfg(), ["/x/agy", "--model", "g"]), 122880)
        self.assertEqual(agents.prompt_limit(None, ["agy"]), 122880)
        self.assertIsNone(agents.prompt_limit(Cfg(), ["/x/claude", "-p"]))
        self.assertIsNone(agents.prompt_limit(Cfg(), ["python3", "agent.py"]))

    def test_an_adapter_account_takes_its_clis_limit(self):
        from core import accounts
        argv = [os.path.join(accounts.adapters_dir(), "agy"), "--account", "agy/a1", "--model", "g"]
        self.assertEqual(accounts.account_of(argv), "agy/a1")
        self.assertEqual(agents.prompt_limit(Cfg(), argv), 122880)
        self.assertEqual(agents.prompt_limit(Cfg({"agy/a1": 5000, "agy": 7000}), argv), 5000)
        self.assertEqual(agents.prompt_limit(Cfg({"agy": 7000}), argv), 7000)
        self.assertIsNone(agents.prompt_limit(Cfg({"agy/a1": None}), argv))
        claude = [os.path.join(accounts.adapters_dir(), "claude"), "--account", "claude/c1", "--model", "o"]
        self.assertIsNone(agents.prompt_limit(Cfg(), claude))

    def test_configured_names(self):
        self.assertEqual(agents.prompt_limit(Cfg({"/opt/wrap": 100}), ["/opt/wrap", "-x"]), 100)
        self.assertEqual(agents.prompt_limit(Cfg({"wrap": 200}), ["/opt/wrap", "-x"]), 200)
        self.assertIsNone(agents.prompt_limit(Cfg({"agy": None}), ["/x/agy"]))

    def test_the_agy_adapter_uses_the_same_limit(self):
        with open(os.path.join(LOOP, "adapters", "agy")) as fh:
            self.assertIn("PROMPT_LIMIT = agents.PROMPT_LIMITS[CLI]", fh.read())


class Refusal(unittest.TestCase):
    def log(self, text):
        fd, path = tempfile.mkstemp(prefix="refusal-")
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        self.addCleanup(os.unlink, path)
        return path

    def test_the_agy_adapter_refusal_is_read(self):
        log = self.log("agy adapter: the prompt is 954188 bytes, over the 122880 agy can take (agy reads the "
                       "prompt only as its -p argument, and Linux caps one argument at 128 KiB)\n")
        self.assertEqual(agents.prompt_refused(log, 2), (954188, 122880))
        self.assertIsNone(agents.prompt_refused(log, 0))

    def test_e2big_on_the_adapters_own_line(self):
        log = self.log("agy adapter: cannot start /usr/bin/agy: [Errno 7] Argument list too long: '/usr/bin/agy'\n")
        self.assertEqual(agents.prompt_refused(log, 1), (None, None))

    def test_the_models_output_and_a_wrapped_clis_lines_do_not_count(self):
        for text in ("agy-out| the prompt is 954188 bytes, over the 122880 limit\n",
                     "agy-err| cannot start tool: Argument list too long\n",
                     '{"type": "error", "message": "the prompt is 5 bytes, over the 1 x can take"}\n',
                     "Error: usage limit reached\n"):
            with self.subTest(text=text):
                self.assertIsNone(agents.prompt_refused(self.log(text), 1))


class ThroughStart(LoopCase):
    """agents.start on a chain whose first command cannot take the prompt."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj

    def program(self, name, body):
        """An executable <tmp>/bin-<name>/<name> running `body` (python) that records each start."""
        path = os.path.join(self.tmp, "bin-" + name, name)
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as fh:
            fh.write("#!/usr/bin/env python3\nimport json, os, sys\nprompt = sys.stdin.read()\n"
                     "open(os.path.join(os.path.dirname(__file__), 'calls'), 'a').write(str(len(prompt)) + '\\n')\n"
                     + body)
        os.chmod(path, 0o755)
        return path

    def hands_in(self, name):
        return self.program(name, "open(os.environ['DEVLOOP_RESULT'], 'w').write('{\"kind\": \"done\"}')\n")

    def refuses(self, name):
        return self.program(name, "sys.stderr.write('%s adapter: the prompt is %%d bytes, over the 1000 %s can take\\n'"
                                  " %% len(prompt.encode()))\nsys.exit(2)\n" % (name, name))

    def calls(self, exe):
        path = os.path.join(os.path.dirname(exe), "calls")
        if not os.path.exists(path):
            return 0
        with open(path) as fh:
            return len(fh.read().splitlines())

    def start(self, chain, role="worker", prompt="x" * BIG, **devloop):
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(agents_cfg, **{role: chain}), **devloop)
        run_dir = os.path.join(self.tmp, "run-%s-%d" % (role, len(os.listdir(self.tmp))))
        return agents.start(Config(self.proj), role, prompt, self.proj, run_dir, 30).finish(), run_dir

    def test_an_agy_command_is_not_started_with_a_prompt_over_its_limit(self):
        agy, claude = self.hands_in("agy"), self.hands_in("claude")
        hand, run_dir = self.start([[agy, "--model", "g"], [claude, "-p", "--model", "opus"]])
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertEqual((self.calls(agy), self.calls(claude)), (0, 1))
        (row,) = hand.cost["fell_back_from"]
        self.assertEqual(row, {"command": agy, "model": "g", "outcome": "prompt too large",
                               "bytes": BIG, "limit": 122880})
        self.assertEqual(hand.cost["outcome"], "done")
        self.assertIsNone(hand.too_large)
        self.assertTrue(os.path.exists(os.path.join(run_dir, "agent-1.log")))
        self.assertFalse(os.path.exists(os.path.join(run_dir, "agent-2.log")))

    def test_a_prompt_under_the_limit_starts_agy(self):
        agy = self.hands_in("agy")
        hand, _ = self.start([[agy, "--model", "g"]], prompt="x" * 1000)
        self.assertEqual((hand.result, self.calls(agy)), ({"kind": "done"}, 1))

    def test_every_role_checks_its_prompt(self):
        for role in ("creator", "worker", "verifier", "reviewer", "fixer", "merger", "consolidator"):
            with self.subTest(role=role):
                agy, other = self.hands_in("agy-" + role), self.hands_in("other-" + role)
                hand, _ = self.start([[agy, "--model", "g"], [other, "--model", "o"]], role=role,
                                     prompt_limits={"agy-" + role: 500})
                self.assertEqual((self.calls(agy), self.calls(other)), (0, 1))
                self.assertEqual(hand.cost["fell_back_from"][0]["outcome"], "prompt too large")

    def test_no_command_takes_it_a_clear_problem_and_nothing_runs(self):
        a, b = self.hands_in("agy"), self.hands_in("wrap")
        hand, _ = self.start([[a, "--model", "g"], [b, "--model", "w"]], prompt_limits={"wrap": 4096})
        self.assertEqual((self.calls(a), self.calls(b)), (0, 0))
        self.assertIsNone(hand.result)
        self.assertEqual(hand.too_large, {"bytes": BIG, "commands": [{"command": a, "limit": 122880},
                                                                     {"command": b, "limit": 4096}]})
        problem = hand.problem()
        self.assertIn("worker did not run: its prompt is %d bytes, larger than every command of its chain can take" % BIG,
                      problem)
        self.assertIn("%s takes at most 122880 bytes, %s takes at most 4096 bytes" % (a, b), problem)

    def test_an_adapter_refusal_falls_through_and_is_not_the_agents_failure(self):
        wrap, claude = self.refuses("wrap"), self.hands_in("claude")
        hand, run_dir = self.start([[wrap, "--model", "w"], [claude, "-p", "--model", "opus"]], prompt="x" * 5000)
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertEqual((self.calls(wrap), self.calls(claude)), (1, 1))
        (row,) = hand.cost["fell_back_from"]
        self.assertEqual(row, {"command": wrap, "model": "w", "outcome": "prompt too large", "bytes": 5000,
                               "limit": 1000})
        from core import cooldown
        self.assertIsNone(cooldown.blocking([wrap, "--model", "w"], __import__("time").time()), "nothing parked")

    def test_an_adapter_refusal_at_the_chain_end_is_a_clear_failure(self):
        wrap = self.refuses("wrap")
        hand, _ = self.start([[wrap, "--model", "w"]], prompt="x" * 5000)
        self.assertEqual(self.calls(wrap), 1)
        self.assertIsNone(hand.result)
        self.assertEqual(hand.too_large, {"bytes": 5000, "commands": [{"command": wrap, "limit": 1000}]})
        self.assertIn("its prompt is 5000 bytes, larger than every command of its chain can take (%s takes at "
                      "most 1000 bytes)" % wrap, hand.problem())
        self.assertEqual(hand.cost["outcome"], "prompt too large")

    def test_validation(self):
        from core.config import Config, DEFAULTS
        self.assertEqual(DEFAULTS["prompt_limits"], {})
        for bad in (None, [], {"agy": 0}, {"agy": "1"}, {"agy": True}, {"": 5}, {"agy": 1.5}):
            with self.subTest(bad=bad):
                self.config(prompt_limits=bad)
                with self.assertRaises(osx.OSFailure) as ctx:
                    Config(self.proj)
                self.assertIn("devloop.prompt_limits", str(ctx.exception))
        self.config(prompt_limits={"agy": None, "codex/c1": 500000})
        self.assertEqual(Config(self.proj).prompt_limits, {"agy": None, "codex/c1": 500000})


class MergerChain(LoopCase):
    """The merge step (#67 / #74) with a merger chain whose first command cannot take the prompt."""

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        with open(os.path.join(self.proj, "app.txt"), "w") as fh:
            fh.write("base\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "app")
        self.env["FAKE_WORKER_FILES"] = json.dumps({"app.txt": "worker\n"})
        self.env["FAKE_MAIN_DURING_FULL"] = json.dumps({"app.txt": "main\n"})
        self.agy = os.path.join(self.tmp, "bin", "agy")
        os.makedirs(os.path.dirname(self.agy))
        with open(self.agy, "w") as fh:
            fh.write("#!/bin/sh\nexec python3 %s \"$@\"\n" % os.path.join(HERE, "fake_agent.py"))
        os.chmod(self.agy, 0o755)

    def run_group(self, chain):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(agents_cfg, merger=chain), prompt_limits={"agy": 2000})
        self.add(1)
        self.plan(worker={"1": ["write_files"]}, merger={"g1": ["union"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        return self.snap().groups["g1"]

    def merger_runs(self):
        path = os.path.join(os.path.dirname(self.plan_path), "count-merger-g1")
        if not os.path.exists(path):
            return 0
        with open(path) as fh:
            return int(fh.read())

    def merge_dir(self, n):
        return os.path.join(self.tmp, "wt", "runs", "fix", "g1", "r1", "merge-%d" % n)

    def test_the_merger_falls_through_to_a_command_that_takes_the_prompt(self):
        g = self.run_group([[self.agy, "--model", "g"], AGENT])
        self.assertEqual(self.state(1), "landed", g.get("history"))
        self.assertEqual(self.merger_runs(), 1)
        self.assertFalse(os.path.exists(self.merge_dir(2)), "no second merge attempt")
        rows = [c for c in g.get("cost") or [] if c and c.get("role") == "merger"]
        self.assertEqual(rows[0]["fell_back_from"][0]["outcome"], "prompt too large")
        with open(os.path.join(self.merge_dir(1), "prompt.md")) as fh:
            prompt = fh.read()
        self.assertIn("- #1 (1 id): case_1", prompt)
        self.assertIn(os.path.join(self.merge_dir(1), "ticket-tests.json"), prompt)

    def test_a_merger_chain_that_cannot_take_the_prompt_pages_at_once(self):
        g = self.run_group([[self.agy, "--model", "g"]])
        self.assertEqual(g["state"], "stuck")
        self.assertEqual(self.merger_runs(), 0)
        self.assertFalse(os.path.exists(self.merge_dir(2)), "no second merge attempt")
        rows = [row for row in self.snap().inbox.values() if row["kind"] == "decision"]
        self.assertEqual(len(rows), 1, self.snap().inbox)
        self.assertIn("merger did not run: its prompt is", rows[0]["text"])
        self.assertIn("%s takes at most 2000 bytes" % self.agy, rows[0]["text"])
        self.assertIn("no merger ran, so no merge was made", rows[0]["text"])
        self.assertTrue(any("not attempted (attempt 1)" in (h.get("event") or "") for h in g["history"]))


if __name__ == "__main__":
    unittest.main()
