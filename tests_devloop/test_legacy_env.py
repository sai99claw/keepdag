"""#80 (D-128 kept, no fallback): `actl doctor` warns when the project's test command, the files it
names or board/config.json read a variable of the old project name, and a test run whose adapter reads
the old TEST_OUT says so when its result.json is missing. T-j: doctor keeps reporting the old folder.

Run: cd tests_devloop && python3 -m unittest test_legacy_env"""

import json
import os
import subprocess
import sys
from unittest import mock

from loop_harness import HOME, LOOP, LoopCase, git

sys.path.insert(0, LOOP)
sys.path.insert(0, os.path.join(HOME, "scripts"))
import doctor  # noqa: E402
from core import userdir  # noqa: E402

OLD = userdir.OLD_VAR_PREFIX
OLD_OUT, OLD_ROOT = OLD + "TEST_OUT", OLD + "CODE_ROOT"
OLD_DIR = "/h/" + userdir.OLD_NAME
IFACE = os.path.join(HOME, "scripts", "testiface.py")


class LegacyEnv(LoopCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(userdir, "stale_old_folder", return_value=None)   # not the real home's
        patch.start()
        self.addCleanup(patch.stop)
        os.makedirs(os.path.join(self.proj, "scripts"))
        with open(os.path.join(self.proj, "scripts", "adapter.sh"), "w") as fh:
            fh.write('#!/bin/sh\nexec python3 scripts/adapter-run.py "$@"\n')
        with open(os.path.join(self.proj, "scripts", "adapter-run.py"), "w") as fh:
            fh.write('import os\nout = os.environ["%s"]\nroot = os.environ.get("%s")\n' % (OLD_OUT, OLD_ROOT))
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            raw = json.load(fh)
        raw["tests"]["run"] = "sh scripts/adapter.sh run"
        with open(path, "w") as fh:
            json.dump(raw, fh)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "legacy adapter")

    def test_doctor_warns_naming_the_file_the_variable_and_the_migration_doc(self):
        rows = [r for r in doctor.legacy_name_rows(self.proj) if r[0] == "warning"]
        text = "\n".join(r[1] + " | " + (r[2] or "") for r in rows)
        self.assertIn("scripts/adapter-run.py", text)
        self.assertIn(OLD_OUT, text)
        self.assertIn(OLD_ROOT, text)
        self.assertIn("KEEPDAG_TEST_OUT", text)
        self.assertIn("docs/MIGRATING-TO-KEEPDAG.md", text)

    def test_no_row_when_the_adapter_reads_keepdag_names(self):
        with open(os.path.join(self.proj, "scripts", "adapter-run.py"), "w") as fh:
            fh.write('import os\nout = os.environ["KEEPDAG_TEST_OUT"]\n')
        self.assertEqual(doctor.legacy_name_rows(self.proj), [])

    def test_doctor_keeps_reporting_the_old_folder_after_the_warning(self):
        with mock.patch.object(userdir, "stale_old_folder", return_value=OLD_DIR):
            rows = doctor.legacy_name_rows(self.proj)
        self.assertTrue(any(r[0] == "warning" and OLD_DIR in r[1] for r in rows), rows)

    def test_a_missing_result_json_names_the_old_variable_the_adapter_reads(self):
        env = dict(self.env, KEEPDAG_HOME=HOME)
        for name in ("KEEPDAG_TEST_OUT", "KEEPDAG_ROOT", "KEEPDAG_CODE_ROOT"):
            env.pop(name, None)
        res = subprocess.run(["python3", IFACE, "run", "x"], cwd=self.proj, env=env, capture_output=True,
                             text=True, timeout=120)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("result.json missing", res.stderr)
        self.assertIn(OLD_OUT, res.stderr)
        self.assertIn("KEEPDAG_TEST_OUT", res.stderr)

    def test_no_hint_when_the_adapter_does_not_read_it(self):
        with open(os.path.join(self.proj, "scripts", "adapter-run.py"), "w") as fh:
            fh.write("pass\n")
        env = dict(self.env, KEEPDAG_HOME=HOME)
        for name in ("KEEPDAG_TEST_OUT", "KEEPDAG_ROOT", "KEEPDAG_CODE_ROOT"):
            env.pop(name, None)
        res = subprocess.run(["python3", IFACE, "run", "x"], cwd=self.proj, env=env, capture_output=True,
                             text=True, timeout=120)
        self.assertIn("result.json missing", res.stderr)
        self.assertNotIn(OLD_OUT, res.stderr)
