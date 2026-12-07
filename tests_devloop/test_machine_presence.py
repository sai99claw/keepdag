"""#88: presence. A run declares itself in the machine folder (core/machine.register) so another run
on the machine can see it; nothing waits for it or is refused because of it.

Run: cd tests_devloop && python3 -m unittest test_machine_presence"""

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HOME, "devloop"))
from core import machine  # noqa: E402

IFACE = os.path.join(HOME, "scripts", "testiface.py")
ADAPTER = os.path.join(HOME, "scripts", "adapter-unittest.py")
RUN_ENV = "KEEPDAG_MACHINE_RUN"
FULL_RESULT = ("printf '%s' '{\"schema\": 1, \"ids\": [{\"id\": \"a\", \"status\": \"pass\"}], "
               "\"environment_suspect\": []}' > \"$KEEPDAG_TEST_OUT/result.json\"")


class Presence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="presence-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.machine = os.path.join(self.tmp, "machine")
        self.proj = os.path.join(self.tmp, "projA")
        os.makedirs(os.path.join(self.proj, "board"))
        os.makedirs(os.path.join(self.proj, "tests"))
        subprocess.run(["git", "init", "-q", self.proj], check=True)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("KEEPDAG_", "DEVLOOP_"))}
        self.env.update(KEEPDAG_MACHINE_DIR=self.machine, KEEPDAG_ROOT=self.proj,
                        KEEPDAG_CODE_ROOT=self.proj)
        old = os.environ.get(machine.ENV), os.environ.pop(RUN_ENV, None)
        os.environ[machine.ENV] = self.machine
        self.addCleanup(self._restore, old)

    def _restore(self, old):
        for key, value in ((machine.ENV, old[0]), (RUN_ENV, old[1])):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def config(self, **tests):
        with open(os.path.join(self.proj, "board", "config.json"), "w") as handle:
            json.dump({"tests": dict(tests, adapter="unittest")}, handle)

    def start(self, argv, **extra):
        env = dict(self.env, **extra)
        return subprocess.Popen([sys.executable] + argv, cwd=self.proj, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def registrant(self, project):
        proc = subprocess.Popen(
            [sys.executable, "-c",
             "import sys, time; sys.path.insert(0, %r); from core import machine; "
             "machine.register(%r, 'tests full'); print('up', flush=True); time.sleep(60)"
             % (os.path.join(HOME, "devloop"), project)],
            env=dict(self.env), stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.assertEqual(proc.stdout.readline().strip(), "up")
        return proc

    def wait_seen(self, what, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            seen = [d for d in machine.others() if d.get("what") == what]
            if seen:
                return seen
            time.sleep(0.05)
        self.fail("no registration %r in %s: %s" % (what, self.machine, machine.others()))

    def test_testiface_full_is_seen_while_it_runs_and_gone_after(self):
        self.config(full="sleep 2; " + FULL_RESULT)
        proc = self.start([IFACE, "full"])
        seen = self.wait_seen("tests full")
        self.assertEqual([(d["project"], d["pid"] == proc.pid) for d in seen], [("projA", True)])
        self.assertIn("projA tests full", machine.others_line())
        out, _ = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, out)
        self.assertEqual(machine.others(), [])
        self.assertEqual(machine.others_line(), "")

    def test_direct_adapter_full_is_seen(self):
        with open(os.path.join(self.proj, "tests", "test_one.py"), "w") as handle:
            handle.write("import time, unittest\n\n\nclass T(unittest.TestCase):\n"
                         "    def test_a(self):\n        time.sleep(2)\n")
        self.config()
        out = os.path.join(self.tmp, "out")
        proc = self.start([ADAPTER, "full"], KEEPDAG_TEST_OUT=out)
        seen = self.wait_seen("tests full")
        self.assertEqual([d["project"] for d in seen], ["projA"])
        text, _ = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, text)
        self.assertEqual(machine.others(), [])

    def test_killed_registrant_is_not_listed_and_its_file_is_removed(self):
        proc = self.registrant("dead")
        self.assertEqual([d["project"] for d in machine.others()], ["dead"])
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait()
        self.assertEqual(machine.others(), [])
        self.assertEqual(os.listdir(machine.runs_dir()), [])

    def test_nested_run_adds_no_second_registration(self):
        first = machine.register("outer", "release")
        self.addCleanup(first.release)
        self.assertTrue(first.path)
        os.environ[RUN_ENV] = first.path
        try:
            second = machine.register("inner", "tests full")
        finally:
            del os.environ[RUN_ENV]
        self.assertIsNone(second.path)
        self.assertEqual([f for f in os.listdir(machine.runs_dir()) if f.endswith(".json")],
                         [os.path.basename(first.path)])

    def test_nested_testiface_registers_nothing(self):
        self.config(full="sleep 1; " + FULL_RESULT)
        proc = self.start([IFACE, "full"], **{RUN_ENV: "/nonexistent/outer.json"})
        time.sleep(0.6)
        self.assertEqual(machine.others(), [])
        out, _ = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, out)

    def test_registration_never_waits_or_refuses_when_the_folder_is_unwritable(self):
        with open(self.machine, "w") as handle:         # a file where the folder should be
            handle.write("x")
        reg = machine.register("projA", "tests full")
        self.assertIsNone(reg.path)
        reg.release()
        self.assertEqual(machine.others(), [])

    def test_null_slots_project_full_starts_at_once_while_another_holds_exclusive(self):
        slots = os.path.join(self.machine, "slots")
        os.makedirs(slots)
        fd = os.open(os.path.join(slots, "exclusive"), os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.config(full=FULL_RESULT)
        began = time.monotonic()
        proc = self.start([IFACE, "full"])
        out, _ = proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, 0, out)
        self.assertLess(time.monotonic() - began, 15)

    def test_host_sample_has_runs(self):
        from core import host

        class Cfg:
            machine_slots = None
            worktree_root = self.tmp

        self.registrant("projA")
        row = host.sample(Cfg())
        self.assertEqual(row["runs"], [{"project": "projA", "what": "tests full"}])


if __name__ == "__main__":
    unittest.main()
