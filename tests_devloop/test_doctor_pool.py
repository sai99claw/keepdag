"""#226: `actl doctor` warns when the pool lies inside KeepDAG's checkout and has no remote.

The fixture is a copy of KeepDAG in a temp folder, so the pool lies inside a checkout that is
not the tree under test. Run: cd tests_devloop && python3 -m unittest test_doctor_pool"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from loop_harness import GitIsolatedCase, HOME, LOOP, git
from core.pool import Pool

sys.path.insert(0, os.path.join(os.path.dirname(LOOP), "scripts"))
import doctor  # noqa: E402
import ticket_controller  # noqa: E402

FAKE_AGENT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_agent.py")


class T226Acceptance(GitIsolatedCase):
    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="doctor-pool-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.keepdag = os.path.join(self.tmp, "keepdag")
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        for sub in ("devloop", "scripts", "bin"):
            shutil.copytree(os.path.join(HOME, sub), os.path.join(self.keepdag, sub), ignore=ignore)
        git(self.keepdag, "init", "-q", "-b", "main")
        git(self.keepdag, "add", "-A")
        git(self.keepdag, "commit", "-q", "-m", "copy")
        self.home = os.path.realpath(self.keepdag)
        self.proj = os.path.join(self.tmp, "one")
        os.makedirs(os.path.join(self.proj, "board"))
        agent = [sys.executable, FAKE_AGENT, "--model", "fake"]
        self.loop = {"release": "true", "notify": "true",
                     "agents": {role: agent for role in (
                         "creator", "worker", "worker_simple", "verifier", "verifier_simple",
                         "reviewer", "fixer", "merger", "consolidator", "consolidator_peer")}}
        self.write_config()
        git(self.proj, "init", "-q", "-b", "main")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "init")
        self.pool = os.path.join(self.keepdag, "pools", "one")
        Pool(self.pool, remote=None).init()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("DEVLOOP_") and k != "KEEPDAG_ROOT"}
        self.env.update(KEEPDAG_COOLDOWN_FILE=os.path.join(self.tmp, "cooldown.json"),
                        KEEPDAG_ACCOUNTS_DIR=os.path.join(self.tmp, "accounts"),
                        KEEPDAG_MACHINE_DIR=os.path.join(self.tmp, "machine"))

    def write_config(self):
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "devloop": self.loop}, fh)

    def doctor(self):
        res = subprocess.run(["sh", os.path.join(self.keepdag, "bin", "actl"), "-C", self.proj, "doctor"],
                             env=self.env, capture_output=True, text=True, timeout=120)
        return res.returncode, res.stdout

    def row(self, pool):
        h = self.home
        return ("warning: the pool %s is inside KeepDAG's checkout %s and has no remote: a git "
                "clean -x in %s deletes it with its tickets and memory  -> fix: give it a remote "
                "(git -C %s remote add origin <url>, then push), or set devloop.pool to a folder "
                "outside %s" % (pool, h, h, pool, h))

    def test_default_pool_inside_checkout_without_remote_warns_once(self):
        code, out = self.doctor()
        self.assertEqual(out.splitlines().count(self.row(self.pool)), 1, out)
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(os.path.join(self.pool, ".git", "devloop-root")))

    def test_no_row_once_the_pool_has_a_remote(self):
        bare = os.path.join(self.tmp, "bare.git")
        git(self.tmp, "init", "-q", "--bare", bare)
        git(self.pool, "remote", "add", "origin", bare)
        code, out = self.doctor()
        self.assertNotIn("is inside KeepDAG's checkout", out)
        self.assertEqual(code, 0, out)

    def test_no_row_for_a_pool_outside_the_checkout(self):
        outside = os.path.join(self.tmp, "outside")
        Pool(outside, remote=None).init()
        self.loop["pool"] = outside
        self.write_config()
        code, out = self.doctor()
        self.assertNotIn("is inside KeepDAG's checkout", out)
        self.assertEqual(code, 0, out)


class PoolRowsTest(GitIsolatedCase):
    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pool-rows-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "keepdag")
        self.proj = os.path.join(self.tmp, "one")
        os.makedirs(os.path.join(self.proj, "board"))
        os.makedirs(self.home)

    def configure(self, **loop):
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "devloop": loop}, fh)

    def rows(self):
        return doctor.pool_rows(self.proj, home=self.home)

    def test_pool_inside_home_without_remote_warns(self):
        pool = os.path.join(self.home, "pools", "one")
        Pool(pool, remote=None).init()
        self.configure(pool=pool, pool_remote="up")
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        severity, text, fix = rows[0]
        self.assertEqual(severity, "warning")
        self.assertEqual(text, "the pool %s is inside KeepDAG's checkout %s and has no remote: a git "
                         "clean -x in %s deletes it with its tickets and memory" % (pool, self.home, self.home))
        self.assertEqual(fix, "give it a remote (git -C %s remote add up <url>, then push), or set "
                         "devloop.pool to a folder outside %s" % (pool, self.home))

    def test_null_pool_remote_counts_as_none_and_names_origin(self):
        pool = os.path.join(self.home, "p")
        Pool(pool, remote=None).init()
        git(pool, "remote", "add", "origin", os.path.join(self.tmp, "nowhere.git"))
        self.configure(pool=pool, pool_remote=None)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertIn("remote add origin <url>", rows[0][2])

    def test_pool_equal_to_home_through_a_symlink_warns(self):
        Pool(self.home, remote=None).init()
        link = os.path.join(self.tmp, "link")
        os.symlink(self.home, link)
        self.configure(pool=link)
        self.assertEqual(len(self.rows()), 1)

    def test_pool_outside_home_gives_no_row(self):
        pool = os.path.join(self.tmp, "ac-other", "pool")     # a sibling sharing the prefix "ac"
        Pool(pool, remote=None).init()
        self.configure(pool=pool)
        self.assertEqual(self.rows(), [])

    def test_pool_without_git_gives_no_row_and_writes_nothing(self):
        pool = os.path.join(self.home, "pools", "one")
        self.configure(pool=pool)
        self.assertEqual(self.rows(), [])
        self.assertFalse(os.path.exists(pool))

    def test_settings_that_do_not_load_give_no_row(self):
        self.configure(machine_slots=0)
        self.assertEqual(self.rows(), [])


class TestFileRows(GitIsolatedCase):
    """#50: doctor warns when the project's test files are no test files under its tests config."""

    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="test-file-rows-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proj = os.path.join(self.tmp, "one")
        self.wt = os.path.join(self.tmp, "wt")
        for rel in ("e2e/wish-status.e2e.mjs", "e2e/dump-ask.e2e.mjs", "e2e/README.md", "src/app.mjs",
                    "docs/notes.md"):
            path = os.path.join(self.proj, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write("x\n")
        self.configure({"run": "python3 scripts/keepdag-tests.py run"})
        git(self.proj, "init", "-q", "-b", "main")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "init")

    def configure(self, tests):
        os.makedirs(os.path.join(self.proj, "board"), exist_ok=True)
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "tests": tests,
                       "devloop": {"pool": os.path.join(self.tmp, "pool"), "worktrees": self.wt}}, fh)

    def test_test_files_by_shape_warn_once_with_examples_and_the_fix(self):
        rows = doctor.test_file_rows(self.proj)
        self.assertEqual(rows, [(
            "warning", "2 test file(s) are no test files to devloop (e2e/dump-ask.e2e.mjs, "
            "e2e/wish-status.e2e.mjs): a verifier's cases there are refused and the fixer may change them",
            "set tests.roots in board/config.json to their folders or globs, e.g. [\"e2e\"] "
            "(devloop/README.md, Test files)")])

    def test_no_row_once_tests_roots_covers_them(self):
        for roots in (["e2e/**/*.e2e.mjs"], ["e2e"]):
            self.configure({"run": "x", "roots": roots})
            self.assertEqual(doctor.test_file_rows(self.proj), [], roots)

    def test_the_last_full_runs_ids_name_the_files(self):
        out = os.path.join(self.wt, "runs", "regression", "int-g1", "full")
        os.makedirs(out)
        with open(os.path.join(out, "result.json"), "w") as fh:
            json.dump({"schema": 1, "ids": [{"id": "src/app.mjs.App.starts", "status": "pass"},
                                            {"id": "e2e/README.md", "status": "pass"}]}, fh)
        self.configure({"run": "x", "roots": ["e2e"]})
        rows = doctor.test_file_rows(self.proj)
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("1 test file(s) are no test files to devloop (src/app.mjs)", rows[0][1])

    def test_a_unittest_root_holding_code_gives_no_row(self):
        self.configure({"unittest": {"roots": ["src"]}, "roots": ["e2e"]})
        self.assertEqual(doctor.test_file_rows(self.proj), [])


class TestToolingRows(GitIsolatedCase):
    """#72: doctor checks tests.helpers (every entry matches a tracked file, none leaves the
    repository) and tests.guide (exists, committed, inside the repository, within the prompt cap)."""

    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="tooling-rows-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proj = os.path.join(self.tmp, "one")
        for rel, text in (("tests/harness.py", "def run(x):\n    pass\n"), ("tests/probe.py", "x = 1\n"),
                          ("docs/TESTS.md", "How we test.\n")):
            path = os.path.join(self.proj, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
        git(self.proj, "init", "-q", "-b", "main")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "init")

    def rows(self, **tests):
        os.makedirs(os.path.join(self.proj, "board"), exist_ok=True)
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "tests": tests,
                       "devloop": {"pool": os.path.join(self.tmp, "pool"), "worktrees": os.path.join(self.tmp, "wt")}},
                      fh)
        return doctor.test_tooling_rows(self.proj)

    def test_matching_helpers_and_a_committed_guide_are_one_info_row_each(self):
        self.assertEqual(self.rows(helpers=["tests/harness.py", "tests/*.py"], guide="docs/TESTS.md"), [
            ("info", "tests.helpers: 2 file(s) listed with their signatures at the end of every agent's code map",
             None),
            ("info", "tests.guide: docs/TESTS.md (12 characters, in the verifier's and the worker's prompts)", None)])
        self.assertEqual(self.rows(), [])

    def test_a_helper_entry_matching_nothing_warns_and_one_outside_the_repository_is_an_error(self):
        rows = self.rows(helpers=["tests/harness.py", "tests/gone_*.py", "../other/h.py", "/abs/h.py", 3])
        self.assertEqual([r[:2] for r in rows], [
            ("warning", 'tests.helpers entry "tests/gone_*.py" matches no tracked file: the code map lists '
                        'nothing for it'),
            ("error", 'tests.helpers entry "../other/h.py" is outside the repository: it is never listed'),
            ("error", 'tests.helpers entry "/abs/h.py" is outside the repository: it is never listed'),
            ("error", "tests.helpers entry 3 is not a path or glob: it is never listed"),
            ("info", "tests.helpers: 1 file(s) listed with their signatures at the end of every agent's code map")])

    def test_a_missing_guide_warns(self):
        self.assertEqual(self.rows(guide="docs/NOPE.md"), [
            ("warning", "tests.guide docs/NOPE.md does not exist: the verifier's and the worker's prompts get no "
             "test guide", "write the file or remove tests.guide")])

    def test_a_guide_outside_the_repository_is_an_error(self):
        outside = os.path.join(self.tmp, "outside.md")
        with open(outside, "w") as fh:
            fh.write("x\n")
        os.symlink(outside, os.path.join(self.proj, "docs", "link.md"))
        for value in (outside, "../outside.md", "docs/link.md"):
            rows = self.rows(guide=value)
            self.assertEqual([r[0] for r in rows], ["error"], (value, rows))
            self.assertIn("is outside the repository: no prompt gets it", rows[0][1])

    def test_an_uncommitted_or_over_long_guide_warns(self):
        with open(os.path.join(self.proj, "docs", "LONG.md"), "w") as fh:
            fh.write("y" * (doctor.codemap.GUIDE_LIMIT + 5))
        rows = self.rows(guide="docs/LONG.md")
        self.assertEqual([r[0] for r in rows], ["warning", "warning"], rows)
        self.assertIn("docs/LONG.md is not committed", rows[0][1])
        self.assertEqual(rows[1][1], "tests.guide docs/LONG.md has %d characters: the prompts get the first %d and "
                         "a line naming the file for the rest" % (doctor.codemap.GUIDE_LIMIT + 5,
                                                                   doctor.codemap.GUIDE_LIMIT))


class AvailabilityRows(GitIsolatedCase):
    """#53: doctor runs devloop.availability once and shows its row count or why it failed."""

    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="availability-rows-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proj = os.path.join(self.tmp, "one")
        os.makedirs(os.path.join(self.proj, "board"))

    def configure(self, **loop):
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "devloop": dict(loop, pool=os.path.join(self.tmp, "pool"))}, fh)

    def probe(self, body):
        path = os.path.join(self.tmp, "probe.sh")
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n%s\n" % body)
        os.chmod(path, 0o755)
        return path

    def test_no_row_without_the_setting(self):
        self.configure()
        self.assertEqual(doctor.availability_rows(self.proj), [])

    def test_a_working_probe_gives_its_row_count(self):
        probe = self.probe('pwd > "$0.cwd"; echo \'{"rows": [{"account": "claude/a1", "usable": true}, '
                           '{"member": "agy:a:b", "usable": false}, {"usable": true}]}\'')
        self.configure(availability=probe)
        self.assertEqual(doctor.availability_rows(self.proj),
                         [("info", "devloop.availability (%s): 2 row(s), 1 usable" % probe, None)])
        with open(probe + ".cwd") as fh:
            self.assertEqual(os.path.realpath(fh.read().strip()), os.path.realpath(self.proj))

    def test_a_failing_probe_is_a_warning_naming_why(self):
        probe = self.probe("echo 'no key' >&2; exit 2")
        self.configure(availability=probe)
        [(severity, text, fix)] = doctor.availability_rows(self.proj)
        self.assertEqual(severity, "warning")
        self.assertEqual(text, "devloop.availability (%s) failed: it exited 2: no key; dispatch goes on with "
                         "the stored cooldown records" % probe)
        self.assertIn('{"rows": [...]}', fix)


class SelectRows(GitIsolatedCase):
    """#97: doctor and controller start-up warn when tests.select is missing, errors, or maps
    the project's tracked test files to no id, naming the three gates that skip."""

    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="select-rows-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proj = os.path.join(self.tmp, "one")
        for rel in ("e2e/login.e2e.mjs", "src/app.mjs"):
            path = os.path.join(self.proj, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write("export default 1;\n")
        git(self.proj, "init", "-q", "-b", "main")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "init")

    def configure(self, tests):
        os.makedirs(os.path.join(self.proj, "board"), exist_ok=True)
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "tests": tests,
                       "devloop": {"pool": os.path.join(self.tmp, "pool"),
                                   "worktrees": os.path.join(self.tmp, "wt"),
                                   "release": "true", "notify": "true"}}, fh)

    def test_warns_when_select_is_missing_and_builtin_maps_nothing(self):
        self.configure({"run": "true", "roots": ["e2e"]})
        rows = doctor.select_rows(self.proj)
        self.assertEqual(len(rows), 1, rows)
        sev, text, fix = rows[0]
        self.assertEqual(sev, "warning")
        for gate in ("pre-merge unit tests", "affected tests", "selected run"):
            self.assertIn(gate, text)
        self.assertIn("tests.select", fix)

    def test_warns_when_select_exits_3_or_errors(self):
        for cmd in ("exit 3", "exit 2"):
            self.configure({"run": "true", "roots": ["e2e"], "select": cmd})
            rows = doctor.select_rows(self.proj)
            self.assertEqual(len(rows), 1, (cmd, rows))
            self.assertEqual(rows[0][0], "warning")
            self.assertIn("pre-merge unit tests, affected tests, selected run", rows[0][1])

    def test_no_row_when_select_maps_test_files(self):
        self.configure({"run": "true", "roots": ["e2e"],
                        "select": "%s -c 'import sys; [print(\"browser:chromium:\" + l.strip()) for l in sys.stdin if l.strip()]'" % sys.executable})
        self.assertEqual(doctor.select_rows(self.proj), [])

    def test_controller_warns_once_at_startup_on_stderr(self):
        self.configure({"run": "true", "roots": ["e2e"]})
        Pool(os.path.join(self.tmp, "pool"), remote=None).init()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, {"KEEPDAG_ROOT": self.proj}), \
             mock.patch.object(ticket_controller.Controller, "run", return_value=0), \
             mock.patch.object(sys, "stderr", stderr):
            rc = ticket_controller.main([])
        self.assertEqual(rc, 0)
        self.assertIn("pre-merge unit tests, affected tests, selected run", stderr.getvalue())


class MaxLoadRows(GitIsolatedCase):
    """#100.2: doctor suggests devloop.max_load_per_cpu when unset on a project with a browser e2e layer."""

    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="max-load-rows-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proj = os.path.join(self.tmp, "one")
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "tests", "test_unit.py"), "w") as fh:
            fh.write("import unittest\n")
        git(self.proj, "init", "-q", "-b", "main")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "init")

    def configure(self, tests=None, **loop):
        os.makedirs(os.path.join(self.proj, "board"), exist_ok=True)
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "tests": tests or {"run": "true"},
                       "devloop": dict(loop, pool=os.path.join(self.tmp, "pool"),
                                       worktrees=os.path.join(self.tmp, "wt"))}, fh)

    def test_no_row_without_browser_layer(self):
        self.configure()
        self.assertEqual(doctor.max_load_rows(self.proj), [])

    def test_warns_when_e2e_browser_layer_present_and_unset(self):
        os.makedirs(os.path.join(self.proj, "e2e"))
        with open(os.path.join(self.proj, "e2e", "login.e2e.mjs"), "w") as fh:
            fh.write("import { test } from '@playwright/test';\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "e2e")
        self.configure(tests={"run": "true", "roots": ["e2e"]})
        rows = doctor.max_load_rows(self.proj)
        self.assertEqual(len(rows), 1, rows)
        sev, text, fix = rows[0]
        self.assertEqual(sev, "warning")
        self.assertIn("devloop.max_load_per_cpu", text)
        self.assertIn("devloop.max_load_per_cpu", fix)
        self.assertIn("Host pressure", fix)

    def test_no_row_when_max_load_per_cpu_is_set(self):
        self.configure(rehearse_ids={"browser": "browser:chromium:test_login"}, max_load_per_cpu=2)
        self.assertEqual(doctor.max_load_rows(self.proj), [])


if __name__ == "__main__":
    unittest.main()
