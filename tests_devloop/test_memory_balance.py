"""#39 (D-108): memory with no size cap - scopes, moved lines, readers' use, re-weighing without
lessons, keepers during a regression, memory-only commits on main and on KeepDAG's HEAD."""

import contextlib
import glob
import io
import json
import os
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git  # noqa: E402
from core import agents, memory, osx  # noqa: E402


def stamp(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


class Snap(types.SimpleNamespace):
    def __init__(self, tickets=(), groups=(), runs=(), inbox=None, last=None):
        super().__init__(tickets={str(i): t for i, t in enumerate(tickets)},
                         groups={str(i): g for i, g in enumerate(groups)},
                         memory_state={"runs": list(runs), "last": last or {}},
                         inbox=inbox or {}, lessons={})


class UseUnits(unittest.TestCase):
    class Cfg:
        memory_dir = "/nonexistent-memory-folder"

        def agent_chain(self, role):
            return [["x", "--model", "m-" + role]]

    def row(self, role, days_ago, tokens=(1000, 500, 100), model="m", **extra):
        r = {"role": role, "model": model, "at": stamp(days_ago * 86400)}
        r.update(zip(("input_tokens", "cache_read_tokens", "cache_write_tokens"), tokens))
        r.update(extra)
        return r

    def test_runs_and_average_prompt_tokens_of_the_last_14_days(self):
        snap = Snap(tickets=[{"cost": [self.row("worker", 1), self.row("worker", 2, (3000, 0, 0)),
                                       self.row("worker", 20), self.row("verifier", 1)]}],
                    groups=[{"cost": [self.row("fixer", 1)]}])
        self.assertEqual(memory.use(snap, "role", "worker"), (2, 2300))   # (1600 + 3000) / 2
        self.assertEqual(memory.use(snap, "role", "verifier"), (1, 1600))
        self.assertEqual(memory.use(snap, "project", "project"), (4, 1950))
        text = memory.readers_section(self.Cfg(), "role", "worker", snap)
        self.assertIn("In the last 14 days 2 runs read it, averaging 2,300 prompt tokens per run", text)
        self.assertIn("There is no size cap", text)
        self.assertNotIn("length cap", text)

    def test_model_file_counts_only_that_models_runs_and_split_runs_count_once(self):
        snap = Snap(tickets=[{"cost": [self.row("worker", 1, model="a"), self.row("verifier", 1, model="b"),
                                       self.row("creator", 1, (400, 0, 0), model="a", split_over=2, run_dir="r")]},
                             {"cost": [self.row("creator", 1, (400, 0, 0), model="a", split_over=2, run_dir="r")]}])
        self.assertEqual(memory.use(snap, "model", "a"), (2, 1200))   # worker 1600, opener 800

    def test_unknown_when_no_snapshot_or_no_tokens(self):
        cfg = self.Cfg()
        text = memory.readers_section(cfg, "role", "worker")
        self.assertIn("unknown runs read it, averaging unknown prompt tokens", text)
        snap = Snap(tickets=[{"cost": [{"role": "worker", "at": stamp(60), "input_tokens": None}]}])
        self.assertEqual(memory.use(snap, "role", "worker"), (1, None))
        self.assertIn("1 runs read it, averaging unknown prompt tokens",
                      memory.readers_section(cfg, "role", "worker", snap))


class MovedUnits(unittest.TestCase):
    def test_entries_are_checked_like_lessons(self):
        rows = [{"layer": "role", "name": "verifier", "text": "  for the verifier  "},
                {"layer": "project", "name": "anything", "text": "an invariant"},
                {"layer": "model", "name": "opus", "text": "x" * 5000},
                {"layer": "role", "name": "nosuchrole", "text": "t"},
                {"layer": "role", "name": "worker", "text": "same file"},
                {"layer": "elsewhere", "name": "worker", "text": "t"},
                {"layer": "role", "name": "fixer", "text": "  "},
                "not a dict"]
        got = memory.moved_rows(rows, "role", "worker", "src")
        self.assertEqual([(r["layer"], r["name"], r["text"][:20]) for r in got],
                         [("role", "verifier", "for the verifier"), ("project", "project", "an invariant"),
                          ("model", "opus", "x" * 20)])
        self.assertEqual(len(got[2]["text"]), memory.MAX_TEXT)
        self.assertEqual({r["source"] for r in got}, {"src"})
        self.assertEqual(memory.moved_rows("nope", "role", "worker", "src"), [])


class KeeperBalance(LoopCase):
    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.run_py("tickets.py", "init")

    def lesson(self, name="worker"):
        def change(tx):
            tx.write("memory/inbox/t39-%s.json" % name, {"layer": "role", "name": name, "text": "lesson 1 from #39",
                                                        "source": "test", "at": osx.now()})
        self.pool.update(change, "test: a lesson")

    def keep(self, name="worker"):
        res = self.run_py("memory_keeper.py", "--layer", "role", "--name", name)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        found = sorted(glob.glob(os.path.join(self.tmp, "wt", "runs", "memory", "role-%s-*" % name)))
        return found[-1] if found else None

    def last(self, key, seconds_ago):
        def change(tx):
            state = dict(tx.data.memory_state or {})
            state.setdefault("last", {})[key] = stamp(seconds_ago)
            tx.write("memory/state.json", state)
        self.pool.update(change, "test: last consolidation")

    def test_prompt_has_the_scopes_and_the_readers_prompt_path(self):
        self.lesson()
        with open(os.path.join(self.keep(), "prompt.md")) as fh:
            prompt = fh.read()
        self.assertIn("## Scope of each memory file", prompt)
        self.assertIn("**role/<role>**: what helps that role do the job its card names", prompt)
        self.assertIn(os.path.join(LOOP, "prompts", "worker.md"), prompt)
        self.assertIn("runs read it, averaging", prompt)
        self.assertNotIn("No lesson waits", prompt)
        self.assertNotIn("{reweigh}", prompt)
        self.assertNotIn("{reader_prompts}", prompt)

    def test_moved_lines_are_queued_for_their_file(self):
        self.lesson()
        self.plan(consolidator={"*": ["move"]})
        self.env["FAKE_MOVED"] = json.dumps([{"layer": "role", "name": "verifier", "text": "a verifier line"},
                                             {"layer": "project", "text": "an invariant"},
                                             {"layer": "role", "name": "bogus", "text": "dropped"}])
        self.keep()
        rows = sorted(self.snap().lessons.values(), key=lambda r: r["text"])
        self.assertEqual([(r["layer"], r["name"], r["text"]) for r in rows],
                         [("role", "verifier", "a verifier line"), ("project", "project", "an invariant")])
        for r in rows:
            self.assertIn("consolidation of memory/role/worker.md", r["source"])
        self.assertEqual(self.snap().memory_state["runs"][-1]["moved"], 2)
        self.assertNotIn("a verifier line", self.memory_texts("memory/role/worker.md"))

    def test_checks_go_to_the_main_session_once(self):
        key = "memory/role/worker.md"
        self.plan(consolidator={"*": ["checks"]})
        self.env["FAKE_CHECKS"] = json.dumps([
            {"text": "Register every new test file.", "check": "Fail when a test file is not listed."},
            {"text": "no check"}, "not a dict", {"text": " ", "check": "x"},
            {"text": "Register  every new test FILE.", "check": "the same lesson again"},
            {"text": "b", "check": "check b"}, {"text": "c", "check": "check c"}, {"text": "d", "check": "check d"}])
        self.lesson()
        self.keep()
        snap = self.snap()
        self.assertEqual([r["check"] for r in snap.memory_state["checks"]],
                         ["Fail when a test file is not listed.", "check b", "check c"])
        self.assertEqual(snap.memory_state["runs"][-1]["checks"], 3)
        found = [p for p in snap.inbox.values() if p.get("ref") == key]
        self.assertEqual([(p["kind"], p["audience"]) for p in found], [("decision", "main")])
        self.assertIn("lesson: Register every new test file.", found[0]["text"])
        self.assertNotIn("options repaired", found[0]["text"])
        self.assertEqual(snap.tickets, {}, "nothing is opened by itself")

        self.env["FAKE_CHECKS"] = json.dumps([{"text": "other words", "check": "fail when a test file is NOT listed."}])
        self.lesson()
        time.sleep(1.1)          # a run folder is named by the second
        with open(os.path.join(self.keep(), "prompt.md")) as fh:
            prompt = fh.read()
        self.assertIn("- Fail when a test file is not listed.\n- check b", prompt)
        self.assertNotIn("{proposed_checks}", prompt)
        snap = self.snap()
        self.assertEqual(len(snap.memory_state["checks"]), 3)
        self.assertEqual(len([p for p in snap.inbox.values() if p.get("ref") == key]), 1, "no second page")

    def test_reweigh_is_due_with_zero_lessons_and_the_keeper_runs(self):
        from core.config import Config
        key = "memory/role/worker.md"
        self.last(key, 20 * 86400)
        self.add(1, cost=[{"role": "worker", "model": "fake", "at": stamp(86400)}])   # a reader ran lately
        self.config(memory_reweigh_days=14)
        self.assertIn(("role", "worker"), memory.due(self.snap(), cfg=Config(self.proj)))
        self.assertEqual(memory.due(self.snap()), [], "without cfg only lessons count")
        self.config(memory_reweigh_days=None)
        self.assertEqual(memory.due(self.snap(), cfg=Config(self.proj)), [])
        self.config(memory_reweigh_days=30)
        self.assertEqual(memory.due(self.snap(), cfg=Config(self.proj)), [])
        self.assertIsNone(self.keep(), "not due: the keeper runs nothing")

        self.config(memory_reweigh_days=14)
        run = self.keep()
        with open(os.path.join(run, "prompt.md")) as fh:
            prompt = fh.read()
        self.assertIn("No lesson waits for this file", prompt)
        self.assertIn("```json\n[]\n```", prompt)
        self.assertIn("merged 0 lessons", self.memory_texts(key))
        self.assertLess(osx.age(self.snap().memory_state["last"][key]), 600)
        self.assertEqual(memory.due(self.snap(), cfg=Config(self.proj)), [])

    def test_reweigh_skips_a_file_nobody_read_lately(self):
        from core.config import Config
        self.config(memory_reweigh_days=14)
        for key in ("memory/role/worker.md", "memory/role/consolidator.md", "memory/role/nosuchrole.md",
                    "memory/model/fake.md", "memory/project.md"):
            self.last(key, 20 * 86400)
        path = os.path.join(self.proj, ".devloop", "memory", "role", "nosuchrole.md")
        with open(path, "w") as fh:
            fh.write("# Role memory: nosuchrole\n")
        cfg = Config(self.proj)
        self.assertEqual(memory.due(self.snap(), cfg=cfg), [], "no reader ran in the last 14 days")
        self.assertFalse(memory.reweigh_due(cfg, self.snap(), "memory/role/nosuchrole.md"))
        self.add(1, cost=[{"role": "worker", "model": "fake", "at": stamp(20 * 86400)}])
        self.assertEqual(memory.due(self.snap(), cfg=cfg), [], "a run older than the window does not count")
        self.add(2, cost=[{"role": "consolidator", "model": "fake", "at": stamp(86400)}])
        due = memory.due(self.snap(), cfg=cfg)
        self.assertIn(("role", "consolidator"), due, "the consolidator reads its own role file")
        self.assertNotIn(("role", "worker"), due)
        self.assertNotIn(("role", "nosuchrole"), due, "a file no agent reads is never re-weighed")
        self.assertIn(("model", "fake"), due, "the consolidator's model read its model file")
        self.assertNotIn(("project", "project"), due, "the consolidator does not read the project file")

    def test_consolidator_prompt_carries_its_own_role_memory(self):
        path = os.path.join(self.proj, ".devloop", "memory", "role", "consolidator.md")
        with open(path, "w") as fh:
            fh.write("# Role memory: consolidator\n\n- a consolidator principle from #8\n")
        self.lesson()
        with open(os.path.join(self.keep(), "prompt.md")) as fh:
            prompt = fh.read()
        self.assertIn("## What earlier consolidators learned", prompt)
        self.assertIn("- a consolidator principle from #8", prompt)
        self.assertIn("The file is %s." % os.path.join(self.proj, ".devloop", "memory", "role", "worker.md"), prompt)
        self.assertIn(agents.SEARCH_LINE, prompt)
        self.assertNotIn("<<devloop:memory>>", prompt)
        self.assertIn("never\n  read it whole", prompt)

    def test_config_refuses_a_bad_reweigh_value(self):
        from core.config import Config
        self.assertEqual(Config(self.proj).memory_reweigh_days, 14)
        for bad in (0, -1, "14", True):
            self.config(memory_reweigh_days=bad)
            with self.assertRaises(osx.OSFailure):
                Config(self.proj)


class ControllerMemory(LoopCase):
    def ctl(self, keepdag_sha=None):
        from core.config import Config
        import ticket_controller
        return ticket_controller.Controller(Config(self.proj), self.pool, keepdag_sha=keepdag_sha)

    def test_keeper_starts_while_a_group_regression_runs(self):
        live = {"pid": os.getpid(), "host": osx.host(), "boot": osx.boot_id(), "started": osx.now()}

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "state": "pr", "members": [], "fix_round": 0,
                          "job": {"kind": "regression", "stamp": live}})
        self.pool.update(change, "test: a running regression")
        c = self.ctl()
        spawned = []
        with mock.patch("ticket_controller.memory.due", return_value=[("role", "worker")]), \
                mock.patch("ticket_controller.osx.spawn",
                           side_effect=lambda argv, **kw: spawned.append(argv) or types.SimpleNamespace(
                               pid=1, poll=lambda: None)):
            self.assertTrue(c.consolidate(self.snap()))
        self.assertEqual(len(spawned), 1)
        self.assertIn("memory_keeper.py", spawned[0][1])
        self.assertEqual(self.snap().memory_state["job"]["path"], "memory/role/worker.md")

    def test_memory_folder_counts_as_no_reverify_whatever_the_list(self):
        os.makedirs(os.path.join(self.proj, "notes", "mem", ".git"))   # D-109: a repository of its own
        self.config(memory="notes/mem", no_reverify_paths=[])
        self.assertEqual(self.ctl().no_reverify_entries(), ["notes/mem/"])
        self.config(memory=None, no_reverify_paths=["docs/x.md"])
        self.assertEqual(self.ctl().no_reverify_entries(), ["docs/x.md", ".devloop/memory/"])
        self.config(memory=os.path.join(self.tmp, "elsewhere"), no_reverify_paths=["docs/x.md"])
        self.assertEqual(self.ctl().no_reverify_entries(), ["docs/x.md"])   # outside the project

    def test_memory_only_main_move_lands_without_a_second_regression(self):
        # D-109: config takes a folder in the root only with its own .git; an empty one is no repository
        # to git, so main can still be moved there and the #39 rule be seen at work
        os.makedirs(os.path.join(self.proj, "mem", ".git"))
        self.config(memory="mem", no_reverify_paths=[])
        log = os.path.join(self.tmp, "intervals.txt")
        self.env["FAKE_INTERVALS"] = log
        self.env["FAKE_MAIN_DURING_FULL"] = json.dumps({"mem/role/worker.md": "# Role memory: worker\n"})
        self.add(1)
        self.plan()
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.state(1), "landed")
        g = self.snap().groups["g1"]
        events = [h.get("event") or "" for h in g.get("history") or []]
        self.assertIn("main took only no-reverify paths: merged without re-verifying", events)
        with open(log) as fh:
            self.assertEqual(len([line for line in fh if line.startswith("tests full ")]), 1)

    def test_memory_only_home_move_is_no_restart_but_code_is(self):
        ac = os.path.join(self.tmp, "ac")
        os.makedirs(os.path.join(ac, "memory", "role"))
        git(ac, "init", "-q", "-b", "main")
        git(ac, "commit", "-q", "--allow-empty", "-m", "one")
        old = git(ac, "rev-parse", "HEAD")
        c = self.ctl(keepdag_sha=old)
        c.cfg.home = ac

        def commit(rel, text):
            path = os.path.join(ac, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
            git(ac, "add", rel)
            git(ac, "commit", "-q", "-m", "change " + rel)
            return git(ac, "rev-parse", "HEAD")

        mem = commit("memory/role/worker.md", "# Role memory: worker\n")
        with contextlib.redirect_stderr(io.StringIO()):
            c.check_home()
        self.assertIsNone(c.restart_to)
        self.assertEqual(c.keepdag_sha, mem)
        for rel in ("docs/HANDOFF.md", "README.md", "CHANGELOG.md", "tests_devloop/test_x.py"):
            doc = commit(rel, "text\n")
            c.check_home()
            self.assertEqual((c.restart_to, c.keepdag_sha), (None, doc), rel)
        code = commit("devloop/x.py", "x = 1\n")
        with contextlib.redirect_stderr(io.StringIO()):
            c.check_home()
        self.assertEqual(c.restart_to, code)


if __name__ == "__main__":
    unittest.main()
