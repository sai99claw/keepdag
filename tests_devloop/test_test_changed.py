"""R6: `actl test select --changed FILE...|--since SHA` and `actl test run --changed ...` give the
selection the gates make (the project's `tests.select --mode branch`, devloop/core/testrun.select),
work from a fix-gN worktree with uncommitted changes, run the ids through `tests.run` (never the
`quick` subset: g156 missed test_web_states, which `quick` does not list) and set KEEPDAG_TEST_OUT
themselves.

Run: cd tests_devloop && python3 -m unittest test_test_changed"""

import json
import os
import subprocess
import sys

from loop_harness import HOME, LOOP, LoopCase, git

sys.path.insert(0, LOOP)
from core import testrun  # noqa: E402
from core.config import Config  # noqa: E402

IFACE = os.path.join(HOME, "scripts", "testiface.py")

SELECT = """#!/bin/sh
# the project's select: one id per changed file it maps, "unmapped <path>" for the rest
while read -r f; do
  case "$f" in
    demo/web/*.js) echo test_web_states ;;
    verify/*/test_*.py) b=${f%.py}; echo "$b" | tr / . ;;
    *) echo "unmapped $f" ;;
  esac
done
"""

RUN = """#!/bin/sh
# the project's run: every id passes; what it was given and where it was told to write go to $FAKE_SEEN
echo "run $* out=$KEEPDAG_TEST_OUT" >> "$FAKE_SEEN"
python3 - "$@" <<'PY'
import json, os, sys
rows = [{"id": i, "status": "pass"} for i in sys.argv[1:]]
json.dump({"schema": 1, "ids": rows, "environment_suspect": []},
          open(os.path.join(os.environ["KEEPDAG_TEST_OUT"], "result.json"), "w"))
PY
"""


class ChangedSelection(LoopCase):
    def setUp(self):
        super().setUp()
        for name, text in (("select.sh", SELECT), ("run.sh", RUN)):
            path = os.path.join(self.tmp, name)
            with open(path, "w") as fh:
                fh.write(text)
            os.chmod(path, 0o755)
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            raw = json.load(fh)
        raw["tests"].update({"select": "sh %s" % os.path.join(self.tmp, "select.sh"),
                             "run": "sh %s" % os.path.join(self.tmp, "run.sh"),
                             "quick": "sh -c 'exit 2'"})
        with open(path, "w") as fh:
            json.dump(raw, fh)
        git(self.proj, "commit", "-q", "-am", "tests config")
        self.base = git(self.proj, "rev-parse", "HEAD").strip()
        self.seen = os.path.join(self.tmp, "seen.txt")
        # a fix-gN worktree on int/g1
        git(self.proj, "branch", "int/g1")
        self.tree = os.path.join(self.tmp, "fix-g1")
        git(self.proj, "worktree", "add", "-q", self.tree, "int/g1")
        self.env.update(FAKE_SEEN=self.seen, KEEPDAG_HOME=HOME)
        for k in ("KEEPDAG_TEST_OUT", "KEEPDAG_CODE_ROOT"):
            self.env.pop(k, None)

    def iface(self, *args, env=None):
        return subprocess.run(["python3", IFACE] + list(args), cwd=self.tree, env=env or self.env,
                              capture_output=True, text=True, timeout=120)

    def write(self, path, text="x\n"):
        full = os.path.join(self.tree, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)

    def test_select_changed_lists_what_the_gates_select(self):
        res = self.iface("select", "--changed", "demo/web/app.js", "verify/a/test_x.py", "docs/x.md")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.split("\n")[:-1], ["test_web_states", "verify.a.test_x", "unmapped docs/x.md"])
        ids, unmapped, why = testrun.select(Config(self.proj), self.tree,
                                            ["demo/web/app.js", "verify/a/test_x.py", "docs/x.md"])
        self.assertEqual((ids, unmapped, why), (["test_web_states", "verify.a.test_x"], ["docs/x.md"], None))

    def test_since_sees_uncommitted_untracked_and_committed_changes(self):
        self.write("demo/web/old.js")
        git(self.tree, "add", "-A")
        git(self.tree, "commit", "-q", "-m", "committed")
        self.write("verify/b/test_y.py")                          # untracked
        with open(os.path.join(self.tree, "README.md"), "a") as fh:   # tracked, uncommitted
            fh.write("more\n")
        res = self.iface("select", "--since", self.base)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(sorted(res.stdout.splitlines()),
                         sorted(["test_web_states", "verify.b.test_y", "unmapped README.md"]))

    def test_run_changed_runs_the_ids_through_tests_run_and_sets_the_out_dir(self):
        res = self.iface("run", "--changed", "demo/web/app.js", "verify/a/test_x.py", "docs/x.md")
        self.assertEqual(res.returncode, 0, res.stderr)
        with open(self.seen) as fh:
            [line] = fh.read().splitlines()
        self.assertTrue(line.startswith("run test_web_states verify.a.test_x out="), line)
        out = line.split("out=", 1)[1]
        self.assertTrue(os.path.isfile(os.path.join(out, "result.json")), "KEEPDAG_TEST_OUT was not set by the command")
        self.assertIn("docs/x.md", res.stderr)                    # said it selected no test for it

    def test_run_changed_with_nothing_selected_is_not_green(self):
        res = self.iface("run", "--changed", "docs/x.md")
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        self.assertFalse(os.path.exists(self.seen))

    def test_run_since_works_from_the_fix_worktree_with_uncommitted_changes(self):
        self.write("demo/web/new.js")
        res = self.iface("run", "--since", self.base)
        self.assertEqual(res.returncode, 0, res.stderr)
        with open(self.seen) as fh:
            self.assertIn("run test_web_states out=", fh.read())

    def test_a_caller_out_dir_is_used_when_empty(self):
        out = os.path.join(self.tmp, "mine")
        res = self.iface("run", "--changed", "demo/web/app.js", env=dict(self.env, KEEPDAG_TEST_OUT=out))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isfile(os.path.join(out, "result.json")))
