"""#95: the project's source/data file map selects one more advisory pre-merge run."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git  # noqa: E402

sys.path.insert(0, LOOP)
from core import affected  # noqa: E402


class SelectedTestsBeforeMerge(LoopCase):
    SELECT = ("import os, sys\n"
              "paths = sys.stdin.read().splitlines()\n"
              "if os.environ.get('FAKE_SELECTED_WHY'):\n"
              "    print(os.environ['FAKE_SELECTED_WHY'], file=sys.stderr)\n"
              "    raise SystemExit(2)\n"
              "for path in paths:\n"
              "    if path in ('data/GLOSSARY.md', 'src/pad.py'):\n"
              "        print(os.environ.get('FAKE_SELECTED_IDS', 'test_glossary').replace(' ', '\\n'))\n"
              "    elif path.startswith(('tests/', 'cases/')) and path.endswith('.py'):\n"
              "        print(os.path.basename(path)[:-3])\n"
              "    else:\n"
              "        print('unmapped ' + path)\n")

    def setUp(self):
        super().setUp()
        for key in [key for key in self.env if key.startswith("DEVLOOP_")]:
            del self.env[key]
        self.run_ids = os.path.join(self.tmp, "run-ids.txt")
        self.env["FAKE_RUN_IDS"] = self.run_ids
        select = os.path.join(self.tmp, "select.py")
        with open(select, "w") as fh:
            fh.write(self.SELECT)
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"]["select"] = "python3 %s" % select
        cfg["tests"]["roots"] = ["cases", "tests"]
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        os.makedirs(os.path.join(self.proj, "data"))
        os.makedirs(os.path.join(self.proj, "tests"))

    def existing(self, files):
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(self.proj, rel)), exist_ok=True)
            with open(os.path.join(self.proj, rel), "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "existing mapped tests")

    def run_one(self, files, rounds=1, needs_verifier=False, verifier=None):
        self.config(max_rounds=rounds)
        self.add(1, needs_verifier=needs_verifier)
        self.env["FAKE_WORKER_FILES"] = json.dumps(files)
        plan = {"worker": {"1": ["write_files"] * rounds}}
        if verifier is not None:
            plan["verifier"] = {"1": verifier}
        self.plan(**plan)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.snap().ticket("1")

    def runs(self):
        if not os.path.exists(self.run_ids):
            return []
        with open(self.run_ids) as fh:
            return [line.split() for line in fh.read().splitlines()]

    def test_a_data_file_map_sends_a_red_selected_test_back_when_affected_is_off(self):
        self.existing({"data/GLOSSARY.md": "old term\n",
                       "tests/test_glossary.py": '# expects ["data/GLOSSARY.md", "old term"]\n'})
        self.config(affected_tests=0)
        t = self.run_one({"data/GLOSSARY.md": "new term\n"})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t["history"])
        self.assertEqual(self.runs()[:2], [["test_glossary"], ["test_glossary"]])
        self.assertIn("existing tests (test_glossary) fail on", t["feedback"][-1])
        self.assertIn("the project's test map (select) picks these tests", t["feedback"][-1])
        self.assertTrue([h for h in t["history"] if h["event"] == "selected tests"], t["history"])
        self.assertFalse([h for h in t["history"] if h["event"].startswith("affected tests")])

    def test_selected_ids_are_not_limited_by_affected_caps(self):
        count = affected.MAX_IDS + 1
        ids = ["test_selected_%03d" % n for n in range(count)]
        files = {"data/GLOSSARY.md": "old term\n"}
        files.update({"tests/%s.py" % ident: "# passes\n" for ident in ids})
        self.existing(files)
        self.config(affected_tests=1)
        self.env["FAKE_SELECTED_IDS"] = " ".join(ids)
        t = self.run_one({"data/GLOSSARY.md": "new term\n"})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.runs(), [ids])
        selected = [h for h in t["history"] if h["event"] == "selected tests"]
        self.assertEqual(selected[0]["ids"], ids[:20], t["history"])

    def test_a_selected_red_on_the_base_too_is_not_counted(self):
        self.existing({"data/GLOSSARY.md": "old term\n", "tests/test_glossary.py": "FAIL\n"})
        self.config(affected_tests=0)
        t = self.run_one({"data/GLOSSARY.md": "new term\n"})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.runs(), [["test_glossary"], ["test_glossary"]])
        red = [h for h in t["history"] if h["event"] == "selected tests red on the base too"]
        self.assertEqual(red[0]["ids"], ["test_glossary"], t["history"])

    def test_a_timed_out_selected_run_is_not_counted(self):
        self.existing({"data/GLOSSARY.md": "old term\n", "tests/test_glossary.py": "# sleeps 60\n"})
        self.config(affected_tests=0, affected_tests_seconds=2)
        t = self.run_one({"data/GLOSSARY.md": "new term\n"})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        notes = [h for h in t["history"] if h["event"] == "selected tests not counted"]
        self.assertEqual((len(notes), notes[0]["ids"]), (1, ["test_glossary"]), t["history"])
        self.assertIn("devloop.affected_tests_seconds", notes[0]["why"])

    def test_ids_run_by_cases_units_and_affected_are_not_selected_again(self):
        self.existing({"src/pad.py": 'LABEL = "old term"\n',
                       "tests/test_unit.py": "# passes\n",
                       "tests/test_affected.py": "# about old term\n"})
        self.env["FAKE_SELECTED_IDS"] = "case_1 test_unit test_affected"
        t = self.run_one({"src/pad.py": 'LABEL = "new term"\n',
                          "tests/test_unit.py": "# passes after the worker changed it\n",
                          "impl_1.txt": "ok"}, needs_verifier=True, verifier=["ok"])
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.runs(), [["test_unit"], ["test_affected"]], t["history"])
        self.assertFalse([h for h in t["history"] if h["event"] == "selected tests"], t["history"])

    def target_moves_during_select(self, text, path="data/other.txt"):
        """select, asked for the data file the first time, lands a change to `path` on the target."""
        with open(os.path.join(self.tmp, "select.py"), "a") as fh:
            fh.write("sys.path.pop(0)   # this file is named like a standard module\n"
                     "import subprocess\n"
                     "def git(*a, **k):\n"
                     "    return subprocess.run(('git',) + a, check=True, capture_output=True, text=True, **k)"
                     ".stdout.strip()\n"
                     "mark = %r\n"
                     "if 'data/GLOSSARY.md' in paths and not os.path.exists(mark):\n"
                     "    open(mark, 'w').close()\n"
                     "    ref = git('for-each-ref', '--format=%%(refname)', 'refs/heads/int/')\n"
                     "    env = dict(os.environ, GIT_INDEX_FILE=mark + '.index')\n"
                     "    git('read-tree', ref, env=env)\n"
                     "    blob = git('hash-object', '-w', '--stdin', input=%r)\n"
                     "    git('update-index', '--add', '--cacheinfo', '100644,' + blob + ',%s', env=env)\n"
                     "    tree = git('write-tree', env=env)\n"
                     "    git('update-ref', ref, git('commit-tree', tree, '-p', ref, '-m', 'another ticket'))\n"
                     % (os.path.join(self.tmp, "moved"), text, path))

    def test_a_target_that_moved_repeats_the_unit_tests_and_not_the_advisory_runs(self):
        self.existing({"data/GLOSSARY.md": "old term\n", "data/other.txt": "one\n",
                       "tests/test_unit.py": "# passes\n", "tests/test_glossary.py": "# passes\n"})
        self.config(affected_tests=0)
        self.target_moves_during_select("two\n")
        t = self.run_one({"data/GLOSSARY.md": "new term\n", "tests/test_unit.py": "# passes too\n"})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.runs(), [["test_unit"], ["test_glossary"], ["test_unit"]])
        self.assertEqual(git(self.proj, "show", "main:data/other.txt").strip(), "two")
        self.assertEqual(len([h for h in t["history"]
                              if h["event"] == "affected and selected tests not run again"]), 1, t["history"])

    def test_a_target_that_moved_only_in_no_reverify_paths_repeats_nothing(self):
        self.existing({"data/GLOSSARY.md": "old term\n", "tests/test_unit.py": "# passes\n",
                       "tests/test_glossary.py": "# passes\n"})
        self.config(affected_tests=0, no_reverify_paths=["docs/"])
        self.target_moves_during_select("a ruling\n", "docs/ruling.md")
        t = self.run_one({"data/GLOSSARY.md": "new term\n", "tests/test_unit.py": "# passes too\n"})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        self.assertEqual(self.runs(), [["test_unit"], ["test_glossary"]])
        self.assertEqual(git(self.proj, "show", "main:docs/ruling.md").strip(), "a ruling")
        self.assertIn("tests not run again", [h["event"] for h in t["history"]])

    def test_a_unit_test_broken_by_the_moved_target_still_sends_the_round_back(self):
        self.existing({"data/GLOSSARY.md": "old term\n", "data/other.txt": "one\n",
                       "tests/test_unit.py": "# passes\n", "tests/test_glossary.py": "# passes\n"})
        self.config(affected_tests=0)
        self.target_moves_during_select("two\n")
        t = self.run_one({"data/GLOSSARY.md": "new term\n",
                          "tests/test_unit.py": '# expects ["data/other.txt", "one"]\n'})
        self.assertEqual((t["state"], t["stuck"]["reason"]), ("stuck", "rounds"), t["history"])
        self.assertIn("after taking in int/", t["feedback"][-1])

    def test_select_unable_to_answer_is_noted_once_and_the_ticket_goes_on(self):
        self.existing({"data/GLOSSARY.md": "old term\n", "tests/test_glossary.py": "# passes\n"})
        self.config(affected_tests=0)
        self.env["FAKE_SELECTED_WHY"] = "fixture cannot answer"
        t = self.run_one({"data/GLOSSARY.md": "new term\n"})
        self.assertEqual((t["state"], t["round"]), ("landed", 1), t["history"])
        notes = [h for h in t["history"] if h["event"] == "selected tests not run before merging"]
        self.assertEqual(len(notes), 1, t["history"])
        self.assertIn("data/GLOSSARY.md", notes[0]["paths"])
        self.assertIn("select failed", notes[0]["why"])
        self.assertEqual(self.runs(), [])
