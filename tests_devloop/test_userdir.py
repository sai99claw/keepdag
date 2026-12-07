"""D-128: core/userdir.py names the per-user folder ~/.keepdag and moves the folder of the old project
name, ~/.agent-control, once. Every case runs on a temp home; the real home is never touched."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
LOOP = os.path.join(os.path.dirname(HERE), "devloop")
if LOOP not in sys.path:
    sys.path.insert(0, LOOP)

from core import accounts, cooldown, machine, userdir  # noqa: E402

OLD = ".agent-control"


class UserDir(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="userdir-home-")
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.saved = dict(os.environ)
        self.addCleanup(self._restore_env)
        for name in (accounts.ENV, cooldown.ENV, machine.ENV):
            os.environ.pop(name, None)
        patches = (mock.patch.object(userdir, "real_home", lambda: self.home),
                   mock.patch.object(userdir, "_checked", set()))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.new, self.old = os.path.join(self.home, ".keepdag"), os.path.join(self.home, OLD)

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self.saved)

    def folder(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = userdir.folder()
        return got, err.getvalue()

    def test_names_the_old_folder_by_its_old_name(self):
        self.assertEqual((userdir.NAME, userdir.OLD_NAME), (".keepdag", OLD))

    def test_no_old_folder_creates_nothing_and_prints_nothing(self):
        got, err = self.folder()
        self.assertEqual(got, self.new)
        self.assertEqual(err, "")
        self.assertEqual(os.listdir(self.home), [], "folder() created something")

    def test_only_the_old_folder_is_renamed_to_the_new_one_with_one_line(self):
        os.makedirs(os.path.join(self.old, "accounts", "claude", "a1"))
        with open(os.path.join(self.old, "cooldown.json"), "w") as fh:
            fh.write('{"version": 1, "commands": {}}\n')
        inode = os.stat(self.old).st_ino
        got, err = self.folder()
        self.assertEqual(got, self.new)
        self.assertFalse(os.path.lexists(self.old), "the old folder is still there")
        self.assertEqual(os.stat(self.new).st_ino, inode, "moved by rename, not copied")
        self.assertTrue(os.path.isdir(os.path.join(self.new, "accounts", "claude", "a1")))
        self.assertTrue(os.path.isfile(os.path.join(self.new, "cooldown.json")))
        self.assertEqual(err, "keepdag: moved %s to %s (D-128 renamed the folder)\n" % (self.old, self.new))
        # a second call in the same process neither moves nor prints again
        self.assertEqual(self.folder(), (self.new, ""))

    def test_both_folders_use_the_new_one_and_warn_naming_the_old_one(self):
        os.makedirs(os.path.join(self.old, "accounts"))
        os.makedirs(os.path.join(self.new, "machine"))
        got, err = self.folder()
        self.assertEqual(got, self.new)
        self.assertTrue(os.path.isdir(os.path.join(self.old, "accounts")), "the old folder was touched")
        self.assertEqual(sorted(os.listdir(self.new)), [userdir.WARNED_MARKER, "machine"],
                         "the new folder got more than the once-only marker")
        self.assertEqual(err.count("\n"), 1, err)
        self.assertIn("warning", err)
        self.assertIn(self.old, err)
        self.assertIn(self.new, err)
        self.assertEqual(self.folder(), (self.new, ""), "warned twice in one process")

    def test_the_warning_is_printed_once_not_once_per_process(self):
        """T-j: every `actl` call is a new process; the second one must not print it again."""
        os.makedirs(os.path.join(self.old, "accounts"))
        os.makedirs(os.path.join(self.new, "machine"))
        self.assertIn("warning", self.folder()[1])
        for _ in range(2):
            with mock.patch.object(userdir, "_checked", set()):      # a new process
                self.assertEqual(self.folder(), (self.new, ""))

    def test_doctor_can_still_see_the_old_folder_after_the_warning_was_given(self):
        self.assertIsNone(userdir.stale_old_folder())
        os.makedirs(self.old)
        os.makedirs(self.new)
        self.assertEqual(userdir.stale_old_folder(), self.old)
        self.folder()
        self.assertEqual(userdir.stale_old_folder(), self.old)

    def test_a_new_folder_that_cannot_be_written_still_warns_without_raising(self):
        os.makedirs(self.old)
        os.makedirs(self.new)
        os.chmod(self.new, 0o500)
        self.addCleanup(os.chmod, self.new, 0o700)
        got, err = self.folder()
        self.assertEqual(got, self.new)
        self.assertIn("warning", err)

    def test_every_default_goes_through_folder(self):
        """accounts, cooldown and machine take their defaults from userdir.folder(): one migration."""
        os.makedirs(os.path.join(self.old, "accounts"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(accounts.registry_dir(), os.path.join(self.new, "accounts"))
            self.assertEqual(cooldown.path(), os.path.join(self.new, "cooldown.json"))
            self.assertEqual(machine.folder(), os.path.join(self.new, "machine"))
        self.assertEqual(err.getvalue().count("keepdag: moved "), 1, err.getvalue())
        self.assertTrue(os.path.isdir(os.path.join(self.new, "accounts")))

    def test_an_environment_override_does_not_migrate(self):
        os.makedirs(self.old)
        os.environ[accounts.ENV] = os.path.join(self.home, "reg")
        os.environ[cooldown.ENV] = os.path.join(self.home, "cd.json")
        os.environ[machine.ENV] = os.path.join(self.home, "m")
        accounts.registry_dir(), cooldown.path(), machine.folder()
        self.assertTrue(os.path.isdir(self.old))
        self.assertFalse(os.path.lexists(self.new))


if __name__ == "__main__":
    unittest.main()
