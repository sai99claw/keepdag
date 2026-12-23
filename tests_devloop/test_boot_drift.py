"""#104: a stamp stays valid when macOS moves kern.boottime with the system clock."""

import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devloop"))
from core import osx  # noqa: E402

OLD = "{ sec = 1795950197, usec = 951066 } Sun Nov 29 19:03:17 2026"


class BootDrift(unittest.TestCase):
    def setUp(self):
        self.proc = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.proc.wait)
        self.addCleanup(self.proc.terminate)

    def stamp(self, boot, ago=0, pid=None):
        return {"pid": pid or self.proc.pid, "host": osx.host(), "boot": boot,
                "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))}

    def test_a_clock_adjustment_does_not_kill_a_running_process(self):
        self.assertFalse(osx.stamp_dead(self.stamp(OLD)))

    def test_a_pid_given_out_again_after_a_reboot_is_not_the_stamped_process(self):
        self.assertTrue(osx.stamp_dead(self.stamp(OLD, ago=3600)))

    def test_a_process_that_ended_is_dead(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        self.assertTrue(osx.stamp_dead(self.stamp(OLD, pid=gone.pid)))

    def test_another_boot_in_the_new_form_is_dead(self):
        self.assertTrue(osx.stamp_dead(self.stamp("0E518A91-0000-0000-0000-000000000000")))
        self.assertFalse(osx.stamp_dead(self.stamp(osx.boot_id())))

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_the_boot_id_does_not_come_from_the_clock(self):
        asked, real = [], osx.run
        with mock.patch.object(osx, "run", side_effect=lambda argv, **kw: asked.append(argv[-1]) or real(argv, **kw)):
            self.assertRegex(osx.boot_id(), r"^[0-9A-F-]{36}$")
        self.assertEqual(asked, ["kern.bootsessionuuid"])


if __name__ == "__main__":
    unittest.main()
