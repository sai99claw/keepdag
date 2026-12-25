"""devloop.max_test_runs caps the machine's test runs, agents' included; a finished run leaves no
process behind, whatever session it is in."""

import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "devloop"))

from core import osx, slots  # noqa: E402
from hooks import large_read  # noqa: E402


class Cap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"KEEPDAG_MACHINE_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        for name in (slots.ENV, slots.MACHINE_ENV, slots.RUN_ENV):
            os.environ.pop(name, None)

    def cfg(self, name="p", **values):
        return types.SimpleNamespace(**dict({"name": name, "machine_slots": 4, "max_test_runs": 2}, **values))

    def take(self, cfg):
        got = slots.take_test_run(cfg, time.time(), "t")
        if got is not None:
            self.addCleanup(got.release)
        return got

    def test_runs_inside_agents_of_two_projects_share_the_cap(self):
        os.environ[slots.ENV] = "slot-of-the-agent"
        first, second = self.take(self.cfg("a")), self.take(self.cfg("b"))
        self.assertTrue(first and second)
        self.assertIsNone(self.take(self.cfg("a")))
        self.assertIn("test-1: pid %d" % os.getpid(), slots.held_by(self.cfg()))
        first.release()
        self.assertTrue(self.take(self.cfg("a")))

    def test_a_full_cap_gives_the_machine_slot_back(self):
        cfg = self.cfg(max_test_runs=1)
        self.assertTrue(self.take(cfg))
        self.assertIsNone(self.take(cfg))
        self.assertEqual([h["lock"] for h in slots.holders(cfg)], ["slot-0", "test-0"])

    def test_only_a_missing_place_uses_the_later_deadline(self):
        cfg = self.cfg(max_test_runs=1)
        self.assertTrue(self.take(cfg))
        began = time.time()
        self.assertIsNone(slots.take_test_run(cfg, began, "t", began + 1))
        self.assertGreaterEqual(time.time() - began, 0.9)
        began = time.time()
        self.assertIsNone(slots.take_test_run(self.cfg(machine_slots=1), began, "t", began + 30))
        self.assertLess(time.time() - began, 5)

    def test_a_run_nested_in_a_test_command_takes_no_place(self):
        cfg = self.cfg(max_test_runs=1)
        self.assertTrue(self.take(cfg))
        os.environ[slots.RUN_ENV] = "1"
        self.assertTrue(self.take(cfg))

    def test_only_heavy_runs_count_once_the_project_names_them(self):
        cfg = self.cfg(max_test_runs=1, machine_slots=9, heavy_tests=["test_browsers*", "verify.Web.*", "e2e/*"])
        self.assertTrue(self.take(cfg))
        for ids, free in ((["test_store", "test_api.A.test_b"], True), ([], True), (["t%d" % i for i in range(20)], True),
                          (["t%d" % i for i in range(21)], False), (["test_store", "test_browsers_log.A.test_b"], False),
                          (["verify"], False), (["verify_other"], True), (["e2e"], False), (["e2e/a.mjs"], False),
                          (None, False)):
            got = slots.take_test_run(cfg, time.time(), "t", ids=ids)
            self.assertEqual(got is not None, free, ids)
            if got is not None:
                self.assertTrue(got.path, "a light run outside an agent still holds a machine slot")
                got.release()
        self.assertIsNone(slots.take_test_run(self.cfg(max_test_runs=1), time.time(), "t", ids=["test_store"]),
                          "no heavy_tests: every run counts")

    def test_a_light_run_stays_off_a_held_machine(self):
        cfg = self.cfg(heavy_tests=[], regression_exclusive=True)
        whole = slots.take_machine(cfg, time.time() + 5)
        self.addCleanup(whole.release)
        self.assertIsNone(slots.take_test_run(cfg, time.time(), "t", ids=["test_store"]))

    def test_the_next_free_slot_and_place_go_to_who_holds_up_a_group(self):
        cfg = self.cfg(machine_slots=1, max_test_runs=1)
        for run in (False, True):
            def start(first, out):
                take = slots.take_test_run if run else slots.take
                slot = take(cfg, time.time() + 20, first=first)
                out.append(first)
                time.sleep(0.2)
                slot.release()
            held, order = (slots.take_test_run if run else slots.take)(cfg, time.time()), []
            others = [threading.Thread(target=start, args=(False, order)) for _ in range(4)]
            for t in others:
                t.start()
            time.sleep(0.6)
            urgent = [threading.Thread(target=start, args=(True, order)) for _ in range(2)]
            for t in urgent:
                t.start()
            time.sleep(1.2)
            held.release()
            for t in others + urgent:
                t.join()
            self.assertEqual(order[0], True, order)
            self.assertEqual(sorted(order), [False] * 4 + [True] * 2, "nobody is left out")

    def waiter(self, cfg, order, name, **how):
        def run():
            got = slots.take_test_run(cfg, time.time() + 20, name, **how)
            order.append(name)
            time.sleep(0.1)
            got.release()
        t = threading.Thread(target=run)
        t.start()
        self.addCleanup(t.join)
        return t

    def until_in_line(self, cfg, names):
        end = time.time() + 5
        while [w.get("what") for w in slots.line(cfg)] != names and time.time() < end:
            time.sleep(0.05)
        self.assertEqual([w.get("what") for w in slots.line(cfg)], names)

    def test_a_place_goes_to_who_waited_longest_and_first_to_accepted_work(self):
        cfg, order = self.cfg(max_test_runs=1, machine_slots=9), []
        held = self.take(cfg)
        waiting = [self.waiter(cfg, order, "a")]
        self.until_in_line(cfg, ["a"])
        waiting.append(self.waiter(cfg, order, "b"))
        self.until_in_line(cfg, ["a", "b"])
        waiting.append(self.waiter(cfg, order, "back again", since=time.time() - 60))
        waiting.append(self.waiter(cfg, order, "merge", accepted=True))
        self.until_in_line(cfg, ["merge", "back again", "a", "b"])
        held.release()
        self.assertIsNone(slots.take_test_run(cfg, time.time(), "late"), "a newcomer does not jump the line")
        for t in waiting:
            t.join()
        self.assertEqual(order, ["merge", "back again", "a", "b"])
        self.assertEqual(slots.line(cfg), [])

    def test_a_dead_waiter_or_one_without_a_machine_slot_holds_nobody_up(self):
        cfg = self.cfg(max_test_runs=1, machine_slots=1)
        folder = os.path.join(slots.slot_dir(cfg), slots.LINE)
        os.makedirs(folder)
        open(os.path.join(folder, "0-0000000001.000000-1-0"), "w").close()
        held, order = slots.take(cfg, time.time()), []
        t = self.waiter(cfg, order, "no slot")
        time.sleep(0.7)
        with mock.patch.dict(os.environ, {slots.ENV: held.path}):
            got = self.take(cfg)
        self.assertTrue(got)
        self.assertEqual(os.listdir(folder), [])
        got.release()
        held.release()
        t.join()

    def test_a_long_wait_is_told_once_with_its_reason(self):
        cfg, told = self.cfg(max_test_runs=1), []
        held = self.take(cfg)
        with mock.patch.object(slots, "TELL_AFTER", 0.1):
            self.assertIsNone(slots.take_test_run(cfg, time.time() + 1.5, "t", on_wait=told.append))
            held.release()
            self.assertTrue(slots.take_test_run(cfg, time.time(), "t", on_wait=told.append))
        self.assertEqual(told, ["every test place is taken"])

    def test_an_agents_own_test_leaves_the_place_but_not_for_a_waiting_fixer(self):
        cfg = self.cfg(machine_slots=1, max_test_runs=1)
        slot = slots.take(cfg, time.time())
        with mock.patch.dict(os.environ):
            fixer = threading.Thread(target=lambda: slots.take(cfg, time.time() + 3, first=True))
            fixer.start()
            time.sleep(0.5)
            os.environ[slots.ENV] = slot.path
            self.assertTrue(self.take(cfg), "a waiting fixer needs a slot, not the place")
        fixer.join()

    def test_the_default_follows_memory(self):
        for gib, want in ((4, 1), (16, 2), (64, 8)):
            sizes = {"SC_PHYS_PAGES": gib * 2 ** 18, "SC_PAGE_SIZE": 4096}
            with mock.patch.object(slots.os, "sysconf", sizes.get):
                self.assertEqual(slots.max_test_runs(self.cfg(max_test_runs=None)), want)


class Leftovers(unittest.TestCase):
    def start(self, *args, **env):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", *args],
                                env=dict(os.environ, **env), start_new_session=True)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def test_only_the_marked_run_is_stopped(self):
        with tempfile.TemporaryDirectory(prefix="run dir ") as run:
            mine = self.start(DEVLOOP_RUN_DIR=run)
            other = self.start(DEVLOOP_RUN_DIR=run + "-2")
            daemon = self.start("org.gradle.launcher.daemon.bootstrap.GradleDaemon", DEVLOOP_RUN_DIR=run)
            time.sleep(0.5)
            self.assertEqual(osx.stop_marked("DEVLOOP_RUN_DIR", run), [mine.pid])
            self.assertIsNotNone(mine.wait(timeout=5))
            self.assertIsNone(other.poll())
            self.assertIsNone(daemon.poll())

    def test_a_system_program_left_in_another_session_is_stopped(self):
        # as a claude Bash call leaves it: its shell and the agent are gone, grep reads on
        script = ("import subprocess, time; subprocess.Popen(['/bin/sh', '-c', 'tail -f /dev/null | grep zzz & sleep 1'],"
                  " start_new_session=True); time.sleep(2)")
        agent = subprocess.Popen([sys.executable, "-c", script], start_new_session=True)
        family = osx.Family(agent.pid, every=0.2)
        agent.wait()
        self.assertEqual(len(family.stop()), 1)
        self.assertEqual(family.scan(), {})


class MachineSearch(unittest.TestCase):
    def test_only_searches_of_the_whole_machine_or_home_are_named(self):
        home = os.path.expanduser("~")
        for command, root in (
                ('cd /x; grep -rl "a|b" --include=verifier.md / 2>/dev/null | head -3 &\nsleep 20', "/"),
                ("timeout 40 grep -Rn x ~/", home), ("rg x $HOME", home), ("find / -name x", "/"),
                ("find /Volumes -name x", "/Volumes"),
                ("grep -rn x /tmp/a demo", None), ("grep x /", None), ("find ~ -maxdepth 2", None),
                ("rg x %s/project" % home, None), ("ls /", None), ("grep -rn / src", None), ("grep -rn -e x /", "/"), ("find . -path '/x*'", None),
                ("grep -rn 'unclosed src", None)):
            self.assertEqual(large_read.machine_search(command), root, command)


if __name__ == "__main__":
    unittest.main()
