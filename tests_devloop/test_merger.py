"""Issue #67 / #74: the merge step that brings main into an integration branch - git's own merge, the
merger agent's resolution of the conflicts, the checks of the merge commit (its parents, no conflict
markers), the tickets' own tests on it (#74), and the line audit, which since #74 only reports what
the merger changed beyond git's merge."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import GitIsolatedCase, LoopCase, git  # noqa: E402
from core import merging  # noqa: E402
from core.gitx import Git  # noqa: E402

# the file of issue #63 (g153): a route inventory test whose docstring tells each route added, with
# the counters it moved; main (#618) and the group (#625) each add one route
ROUTES = '''"""Route inventory.

#600 adds POST /api/a (107 -> 108, 147 -> 148)
%s"""
import unittest

ROUTES_AWAITING_A_PERSONA = (
    "POST /api/a",
%s)


class Inventory(unittest.TestCase):
    def test_routes(self):
        self.assertEqual(len(GET_ROUTES), 40)
        self.assertEqual(len(ROUTES), %d)
        self.assertEqual(len(self.routes()), %d)
'''
MAIN_DOC = "#618 adds POST /api/bank/unbind (108 -> 109, 148 -> 149)\n"
GROUP_DOC = "#625 adds POST /api/me/drop (108 -> 109, 148 -> 149)\n"
MAIN_ROUTE = '    "POST /api/bank/unbind",\n'
GROUP_ROUTE = '    "POST /api/me/drop",\n'


class MergeAuditUnits(GitIsolatedCase):
    """merging.start / finish / check / audit on a small repo: main and int/g1 change one file each
    way. Since #74 merging.audit's lines are findings recorded on the merge's event, not a
    refusal: the tests named `..._is_reported` pin what it reports (before #74 they were refusals)."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        git(self.tmp, "init", "-q", "-b", "main")
        self.g = Git(self.tmp)

    def write(self, path, text):
        full = os.path.join(self.tmp, path)
        os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)

    def commit(self, files):
        for path, text in files.items():
            self.write(path, text)
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "c")
        return git(self.tmp, "rev-parse", "HEAD")

    def sides(self, base, main, group):
        """base on main, then `main` on main and `group` on int/g1 (each {path: text}); int/g1 checked out."""
        self.commit(base)
        git(self.tmp, "branch", "int/g1")
        self.main = self.commit(main)
        git(self.tmp, "checkout", "-q", "int/g1")
        self.ours = self.commit(group)

    def conflict(self):
        kind, snap = merging.start(self.g, self.main)
        self.assertEqual(kind, "conflict", snap)
        return snap

    def resolve(self, snap, files):
        for path, text in files.items():
            self.write(path, text)
        self.assertEqual(merging.finish(self.g, snap), [])
        return merging.audit(self.g, self.g.sha("HEAD"), snap)

    TUPLE = "NAMES = (\n    \"a\",\n%s)\n"

    def tuple_conflict(self):
        self.sides({"t/test_c.py": self.TUPLE % ""}, {"t/test_c.py": self.TUPLE % "    \"main_line\",\n"},
                   {"t/test_c.py": self.TUPLE % "    \"group_line\",\n"})
        return self.conflict()

    def test_a_clean_merge_is_committed_without_an_agent(self):
        self.sides({"a.txt": "a\n", "b.txt": "b\n"}, {"a.txt": "main\n"}, {"b.txt": "group\n"})
        kind, sha = merging.start(self.g, self.main)
        self.assertEqual(kind, "clean")
        self.assertEqual(git(self.tmp, "rev-list", "--parents", "-n1", sha).split()[1:], [self.ours, self.main])
        self.assertEqual(git(self.tmp, "show", "HEAD:a.txt"), "main")

    def test_the_union_of_both_sides_passes(self):
        snap = self.tuple_conflict()
        self.assertIn("t/test_c.py", snap.conflicts)
        self.assertEqual(self.resolve(snap, {"t/test_c.py": self.TUPLE % "    \"group_line\",\n    \"main_line\",\n"}), [])

    def test_a_line_from_neither_side_is_reported(self):
        snap = self.tuple_conflict()
        found = self.resolve(snap, {"t/test_c.py": self.TUPLE % "    \"group_line\",\n    \"invented\",\n"})
        self.assertEqual(len(found), 1, found)
        self.assertIn("t/test_c.py: conflict hunk 1 has 1 line(s) from neither side", found[0])
        self.assertIn("invented", found[0])

    def test_a_change_outside_the_conflict_hunks_is_reported(self):
        snap = self.tuple_conflict()
        found = self.resolve(snap, {"t/test_c.py": "NAMES = (\n    \"changed\",\n    \"group_line\",\n"
                                                   "    \"main_line\",\n)\n"})
        self.assertEqual(len(found), 1, found)
        self.assertIn("t/test_c.py: the text outside the conflict hunks is not git's own merge result", found[0])

    def test_a_change_to_a_file_git_merged_itself_is_reported(self):
        self.sides({"t/test_c.py": self.TUPLE % "", "app.py": "x = 1\n"},
                   {"t/test_c.py": self.TUPLE % "    \"main_line\",\n"},
                   {"t/test_c.py": self.TUPLE % "    \"group_line\",\n"})
        snap = self.conflict()
        found = self.resolve(snap, {"t/test_c.py": self.TUPLE % "    \"group_line\",\n    \"main_line\",\n"})
        self.assertEqual(found, [])
        git(self.tmp, "reset", "-q", "--hard", self.ours)
        snap = self.conflict()
        self.write("app.py", "x = 2\n")
        git(self.tmp, "add", "app.py")
        found = self.resolve(snap, {"t/test_c.py": self.TUPLE % "    \"group_line\",\n    \"main_line\",\n"})
        self.assertEqual(found, ["app.py: changed outside the conflicts (git merged this path itself)"])

    def test_a_commit_beyond_the_merge_is_refused(self):
        snap = self.tuple_conflict()
        self.assertEqual(self.resolve(snap, {"t/test_c.py": self.TUPLE % "    \"group_line\",\n    \"main_line\",\n"}), [])
        self.assertEqual(merging.check(self.g, self.g.sha("HEAD"), snap), [])
        head = self.commit({"other.txt": "x\n"})
        found = merging.audit(self.g, head, snap)
        self.assertEqual(len(found), 1)
        self.assertIn("is not one merge commit of", found[0])
        # #74: still a hard requirement of the gate (merging.check), not only a finding
        found = merging.check(self.g, head, snap)
        self.assertEqual(len(found), 1, found)
        self.assertIn("is not one merge commit of the group head %s and main %s" % (self.ours[:12], self.main[:12]),
                      found[0])

    # ---- #74: the gate's own checks; where the merger edited is information

    MIGRATION = "MIGRATIONS = [\n    \"_V50\",\n%s]\n"

    def migration_conflict(self):
        """Both sides add migration _V51 (issue #74's case); the version constant VERSION = 51 in
        lib.sh, which neither side's hunk covers, must become 52 when one side is renumbered."""
        self.sides({"db/migrations.py": self.MIGRATION % "", "lib.sh": "VERSION=50\nOTHER=1\n",
                    "t/test_db.py": "WANT = 50\n"},
                   {"db/migrations.py": self.MIGRATION % "    \"_V51\",  # main: bank\n",
                    "lib.sh": "VERSION=51\nOTHER=1\n", "t/test_db.py": "WANT = 51\n"},
                   {"db/migrations.py": self.MIGRATION % "    \"_V51\",  # group: persona\n",
                    "lib.sh": "VERSION=51\nOTHER=1\n", "t/test_db.py": "WANT = 51\n"})
        return self.conflict()

    def test_74_a_renumbering_outside_the_hunks_passes_the_checks_and_is_recorded(self):
        snap = self.migration_conflict()
        self.write("db/migrations.py", self.MIGRATION % "    \"_V51\",  # main: bank\n    \"_V52\",  # group: persona\n")
        self.write("lib.sh", "VERSION=52\nOTHER=1\n")
        self.write("t/test_db.py", "WANT = 52\n")
        self.assertEqual(merging.finish(self.g, snap), [])
        head = self.g.sha("HEAD")
        self.assertEqual(merging.check(self.g, head, snap), [], "parents and markers are all the gate checks")
        self.assertEqual(git(self.tmp, "rev-list", "--parents", "-n1", head).split()[1:], [self.ours, self.main])
        found = merging.audit(self.g, head, snap)
        self.assertTrue(any(f.startswith("lib.sh: changed outside the conflicts") for f in found), found)
        edits = merging.own_edits(self.g, head, snap)
        self.assertEqual(edits["lib.sh"], ["VERSION=52"])
        self.assertEqual(edits["t/test_db.py"], ["WANT = 52"])
        self.assertIn('    "_V52",  # group: persona', edits["db/migrations.py"])

    def test_74_markers_left_in_a_file_the_merger_changed_fail_the_check(self):
        snap = self.migration_conflict()
        self.write("db/migrations.py", self.MIGRATION % "    \"_V51\",  # main: bank\n    \"_V52\",  # group: persona\n")
        self.assertEqual(merging.finish(self.g, snap), [])
        self.write("lib.sh", "<<<<<<< HEAD\nVERSION=52\n=======\nVERSION=51\n>>>>>>> main\n")
        git(self.tmp, "commit", "-q", "--amend", "-a", "--no-edit")
        self.assertEqual(merging.check(self.g, self.g.sha("HEAD"), snap), ["conflict markers are left in lib.sh"])

    def test_74_hold_leaves_a_clean_merge_uncommitted(self):
        self.sides({"a.txt": "a\n", "b.txt": "b\n"}, {"a.txt": "main\n"}, {"b.txt": "group\n"})
        kind, snap = merging.start(self.g, self.main, hold=True)
        self.assertEqual(kind, "held")
        self.assertEqual(snap.conflicts, {})
        self.assertEqual(git(self.tmp, "rev-parse", "HEAD"), self.ours, "nothing is committed yet")
        self.assertEqual(merging.finish(self.g, snap), [])
        self.assertEqual(merging.check(self.g, self.g.sha("HEAD"), snap), [])
        self.assertEqual(merging.own_edits(self.g, self.g.sha("HEAD"), snap), {})
        kind, sha = merging.start(self.g, self.main, hold=True)
        self.assertEqual((kind, sha), ("clean", self.g.sha("HEAD")), "already up to date: nothing to hold")

    def test_conflict_markers_left_are_not_committed(self):
        snap = self.tuple_conflict()
        self.assertEqual(merging.finish(self.g, snap),
                         ["conflict markers or unmerged entries are left in t/test_c.py"])

    def routes(self, docs, routes, total, all_routes):
        return ROUTES % ("".join(docs), "".join(routes), total, all_routes)

    def route_conflict(self):
        self.sides({"demo/test_routes.py": self.routes([], [], 108, 148)},
                   {"demo/test_routes.py": self.routes([MAIN_DOC], [MAIN_ROUTE], 109, 149)},
                   {"demo/test_routes.py": self.routes([GROUP_DOC], [GROUP_ROUTE], 109, 149)})
        return self.conflict()

    def test_63_summed_counters_pass(self):
        snap = self.route_conflict()
        found = self.resolve(snap, {"demo/test_routes.py": self.routes(
            [MAIN_DOC, GROUP_DOC], [MAIN_ROUTE, GROUP_ROUTE], 110, 150)})
        self.assertEqual(found, [])

    def test_63_git_takes_a_counter_both_sides_bumped_once(self):
        snap = self.route_conflict()
        text = snap.conflicts["demo/test_routes.py"]["text"]
        stable = [p for p in merging.parse(text)[0::2]]
        self.assertIn("        self.assertEqual(len(ROUTES), 109)\n", stable[-1])

    def test_63_a_changed_counter_only_git_merged_is_reported(self):
        snap = self.route_conflict()
        text = self.routes([MAIN_DOC, GROUP_DOC], [MAIN_ROUTE, GROUP_ROUTE], 110, 150)
        found = self.resolve(snap, {"demo/test_routes.py": text.replace("GET_ROUTES), 40", "GET_ROUTES), 41")})
        self.assertEqual(len(found), 1, found)
        self.assertIn("outside the conflict hunks is not git's own merge result", found[0])
        self.assertIn("GET_ROUTES), 41", found[0])

    def test_63_prose_renumbered_next_to_the_counter_passes(self):
        snap = self.route_conflict()
        found = self.resolve(snap, {"demo/test_routes.py": self.routes(
            [MAIN_DOC, GROUP_DOC.replace("(108 -> 109, 148 -> 149)", "(109 -> 110, 149 -> 150)")],
            [MAIN_ROUTE, GROUP_ROUTE], 110, 150)})
        self.assertEqual(found, [])

    def test_63_a_new_assertion_in_a_hunk_is_reported(self):
        snap = self.route_conflict()
        text = self.routes([MAIN_DOC, GROUP_DOC], [MAIN_ROUTE, GROUP_ROUTE], 110, 150)
        text = text.replace("    \"POST /api/me/drop\",\n", "    \"POST /api/me/drop\",\n    \"POST /api/new\",\n")
        found = self.resolve(snap, {"demo/test_routes.py": text})
        self.assertEqual(len(found), 1, found)
        self.assertIn("from neither side", found[0])
        self.assertIn("POST /api/new", found[0])

    def test_a_snapshot_survives_json(self):
        snap = self.tuple_conflict()
        again = merging.Snapshot.from_json(json.loads(json.dumps(snap.to_json())))
        self.write("t/test_c.py", self.TUPLE % "    \"group_line\",\n    \"main_line\",\n")
        self.assertEqual(merging.finish(self.g, again), [])
        self.assertEqual(merging.audit(self.g, self.g.sha("HEAD"), again), [])

    # ---- numbers inside a hunk: a sum or a shift by the other side's step, never any number

    COUNTER = "A = 0\nN = %d\nZ = 0\n"

    def counter_conflict(self):
        self.sides({"t/test_n.py": self.COUNTER % 5}, {"t/test_n.py": self.COUNTER % 7},
                   {"t/test_n.py": self.COUNTER % 6})
        return self.conflict()

    def test_a_sum_in_a_hunk_passes(self):
        snap = self.counter_conflict()
        self.assertEqual(self.resolve(snap, {"t/test_n.py": self.COUNTER % 8}), [])

    def test_a_number_in_a_hunk_that_is_not_the_sum_is_reported(self):
        snap = self.counter_conflict()
        found = self.resolve(snap, {"t/test_n.py": self.COUNTER % 9})
        self.assertEqual(len(found), 1, found)
        self.assertIn("t/test_n.py: conflict hunk 1:", found[0])
        self.assertIn("'N = 9'", found[0])
        self.assertIn("ours 6 + theirs 7 - base 5 = 8", found[0])

    CALLS = "CHECKS = (\n    check(a, 1),\n%s)\n"

    def test_an_arbitrary_number_on_a_line_one_side_added_is_reported(self):
        # the merger turns the group's new `check(x, 5)` into 6: main applied no step in this file
        self.sides({"t/test_c.py": self.CALLS % ""}, {"t/test_c.py": self.CALLS % "    check(m, 2),\n"},
                   {"t/test_c.py": self.CALLS % "    check(x, 5),\n"})
        snap = self.conflict()
        self.assertEqual(self.resolve(snap, {"t/test_c.py": self.CALLS % "    check(x, 5),\n    check(m, 2),\n"}), [])
        git(self.tmp, "reset", "-q", "--hard", self.ours)
        snap = self.conflict()
        found = self.resolve(snap, {"t/test_c.py": self.CALLS % "    check(x, 6),\n    check(m, 2),\n"})
        self.assertEqual(len(found), 1, found)
        self.assertIn("t/test_c.py: conflict hunk 1:", found[0])
        self.assertIn("check(x, 6)", found[0])
        self.assertIn("ours' 'check(x, 5),'", found[0])
        self.assertIn("theirs changed no counter in this file", found[0])

    def test_63_prose_shifted_by_a_step_the_other_side_did_not_take_is_reported(self):
        snap = self.route_conflict()
        found = self.resolve(snap, {"demo/test_routes.py": self.routes(
            [MAIN_DOC, GROUP_DOC.replace("(108 -> 109, 148 -> 149)", "(110 -> 111, 150 -> 151)")],
            [MAIN_ROUTE, GROUP_ROUTE], 110, 150)})
        self.assertEqual(len(found), 1, found)
        self.assertIn("demo/test_routes.py: conflict hunk 1:", found[0])
        self.assertIn("(110 -> 111, 150 -> 151)", found[0])
        self.assertIn("by +2", found[0])
        self.assertIn("theirs moved counters in this file only by +1", found[0])

    # ---- a line both sides changed the same way (git took it once): only the sum

    def test_63_a_bumped_counter_other_than_the_sum_is_reported(self):
        snap = self.route_conflict()
        found = self.resolve(snap, {"demo/test_routes.py": self.routes(
            [MAIN_DOC, GROUP_DOC], [MAIN_ROUTE, GROUP_ROUTE], 111, 150)})
        self.assertEqual(len(found), 1, found)
        self.assertIn("self.assertEqual(len(ROUTES), 111)", found[0])
        self.assertIn("self.assertEqual(len(ROUTES), 110)", found[0])

    def test_a_changed_bumped_line_without_one_base_line_of_its_shape_is_reported(self):
        tail = "\n\n\n\nX = %d\nY = 0\nX = 1\n"
        self.sides({"t/test_c.py": self.TUPLE % "" + tail % 1},
                   {"t/test_c.py": self.TUPLE % "    \"main_line\",\n" + tail % 2},
                   {"t/test_c.py": self.TUPLE % "    \"group_line\",\n" + tail % 2})
        snap = self.conflict()
        both = self.TUPLE % "    \"group_line\",\n    \"main_line\",\n"
        self.assertEqual(self.resolve(snap, {"t/test_c.py": both + tail % 2}), [])
        git(self.tmp, "reset", "-q", "--hard", self.ours)
        snap = self.conflict()
        found = self.resolve(snap, {"t/test_c.py": both + tail % 3})
        self.assertEqual(len(found), 1, found)
        self.assertIn("not git's own merge result", found[0])
        self.assertIn("X = 3", found[0])

    # ---- a clean merge that took a test line both sides bumped is reviewed, not committed

    @staticmethod
    def is_test(path):
        from core.cases import is_test_path
        return is_test_path(path)

    def bumped_clean(self, path):
        self.sides({path: "N = 108\nM = 1\n", "a.txt": "a\n"}, {path: "N = 109\nM = 1\n", "a.txt": "main\n"},
                   {path: "N = 109\nM = 1\n", "b.txt": "group\n"})
        return merging.start(self.g, self.main, review=self.is_test)

    def test_a_clean_merge_with_a_counter_both_sides_bumped_in_a_test_is_a_review(self):
        kind, snap = self.bumped_clean("t/test_n.py")
        self.assertEqual(kind, "review", snap)
        self.assertEqual(sorted(snap.conflicts), ["t/test_n.py"])
        self.assertEqual(snap.conflicts["t/test_n.py"]["review"],
                         [{"line": "N = 109", "base": "N = 108", "sum": "N = 110"}])
        self.assertEqual(git(self.tmp, "rev-parse", "HEAD"), self.ours, "nothing is committed yet")
        self.assertEqual(self.resolve(snap, {"t/test_n.py": "N = 110\nM = 1\n"}), [])
        self.assertEqual(git(self.tmp, "show", "HEAD:a.txt"), "main")

    def test_a_review_may_leave_the_line_as_git_merged_it(self):
        kind, snap = self.bumped_clean("t/test_n.py")
        self.assertEqual(self.resolve(snap, {}), [])
        self.assertEqual(git(self.tmp, "show", "HEAD:t/test_n.py"), "N = 109\nM = 1")

    def test_a_review_reports_any_other_number(self):
        kind, snap = self.bumped_clean("t/test_n.py")
        found = self.resolve(snap, {"t/test_n.py": "N = 111\nM = 1\n"})
        self.assertEqual(len(found), 1, found)
        self.assertIn("N = 111", found[0])
        self.assertIn("N = 110", found[0])
        git(self.tmp, "reset", "-q", "--hard", self.ours)
        kind, snap = merging.start(self.g, self.main, review=self.is_test)
        found = self.resolve(snap, {"t/test_n.py": "N = 109\nM = 2\n"})
        self.assertEqual(len(found), 1, found)
        self.assertIn("M = 2", found[0])

    def test_a_clean_merge_bumping_a_line_outside_the_tests_is_committed(self):
        kind, sha = self.bumped_clean("app.py")
        self.assertEqual(kind, "clean")
        self.assertEqual(git(self.tmp, "show", "%s:app.py" % sha), "N = 109\nM = 1")

    def test_a_clean_merge_without_bumped_lines_is_committed(self):
        self.sides({"t/test_n.py": "N = 108\n", "a.txt": "a\n"}, {"a.txt": "main\n"},
                   {"t/test_n.py": "N = 109\n"})
        kind, sha = merging.start(self.g, self.main, review=self.is_test)
        self.assertEqual(kind, "clean")

    def test_a_conflicted_merge_also_reviews_a_test_git_merged_itself(self):
        self.sides({"t/test_c.py": self.TUPLE % "", "t/test_n.py": "N = 108\n"},
                   {"t/test_c.py": self.TUPLE % "    \"main_line\",\n", "t/test_n.py": "N = 109\n"},
                   {"t/test_c.py": self.TUPLE % "    \"group_line\",\n", "t/test_n.py": "N = 109\n"})
        kind, snap = merging.start(self.g, self.main, review=self.is_test)
        self.assertEqual(kind, "conflict", snap)
        self.assertEqual(sorted(snap.conflicts), ["t/test_c.py", "t/test_n.py"])
        self.assertNotIn("t/test_n.py", snap.index)
        self.assertEqual(self.resolve(snap, {"t/test_c.py": self.TUPLE % "    \"group_line\",\n    \"main_line\",\n",
                                             "t/test_n.py": "N = 110\n"}), [])

    def test_parse_reads_diff3_markers(self):
        text = "a\n<<<<<<< HEAD\no\n||||||| base\nb\n=======\nt\n>>>>>>> main\nz\n"
        parts = merging.parse(text)
        self.assertEqual(parts[0], ["a\n"])
        self.assertEqual((parts[1].ours, parts[1].base, parts[1].theirs), (["o\n"], ["b\n"], ["t\n"]))
        self.assertEqual(parts[2], ["z\n"])
        self.assertIsNone(merging.parse("<<<<<<< HEAD\no\n"))


class MergerLoop(LoopCase):
    """Issue #67 end to end: main moves while the group's regression runs and conflicts with the
    group's ticket in app.txt; the merge step's merger (a fake agent) resolves it."""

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

    def run_group(self, merger):
        self.add(1)
        self.plan(worker={"1": ["write_files"]}, merger={"g1": merger})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        return self.snap().groups["g1"]

    def runs(self, role):
        path = os.path.join(os.path.dirname(self.plan_path), "count-%s-g1" % role)
        if not os.path.exists(path):
            return 0
        with open(path) as fh:
            return int(fh.read())

    @staticmethod
    def events(g):
        return [h.get("event") for h in g.get("history") or []]

    def page(self):
        rows = [row for row in self.snap().inbox.values() if row["kind"] == "decision"]
        self.assertEqual(len(rows), 1, self.snap().inbox)
        return rows[0]

    def prompt(self, attempt):
        with open(os.path.join(self.tmp, "wt", "runs", "fix", "g1", "r1", "merge-%d" % attempt, "prompt.md")) as fh:
            return fh.read()

    def lacks_main(self):
        main = git(self.proj, "rev-parse", "main")
        return subprocess.run(["git", "merge-base", "--is-ancestor", main, "int/g1"], cwd=self.proj).returncode != 0

    def test_a_conflict_is_combined_by_the_merger_and_lands(self):
        g = self.run_group(["union"])
        self.assertEqual(self.state(1), "landed", g.get("history"))
        self.assertEqual(git(self.proj, "show", "main:app.txt"), "worker\nmain")
        self.assertNotIn("decision", self.inbox_kinds(), self.snap().inbox)
        self.assertEqual(self.runs("merger"), 1)
        self.assertEqual(self.runs("fixer"), 0, "a main-moved round runs no fixer agent")
        self.assertEqual(g["fix_round"], 1)
        self.assertTrue(any("by the merger (attempt 1); the tickets' tests passed (1 id(s))" in e
                            for e in self.events(g)), self.events(g))
        row = next(h for h in g["history"] if "by the merger (attempt 1)" in h.get("event", ""))
        self.assertEqual((row["tests"], row["conflicts"], row["findings"]), ("green", ["app.txt"], []), row)
        self.assertIn("## The tests that decide your merge", self.prompt(1))
        self.assertIn("- #1 (1 id): case_1", self.prompt(1))
        self.assertIn("- app.txt", self.prompt(1))
        self.assertNotIn("Your last attempt did not pass", self.prompt(1))
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "wt", "runs", "fix", "g1", "r1", "merge-1",
                                                    "git-merge.json")))

    def test_a_staged_merge_is_committed_for_the_merger(self):
        g = self.run_group(["union_staged"])
        self.assertEqual(self.state(1), "landed", g.get("history"))
        self.assertEqual(git(self.proj, "show", "main:app.txt"), "worker\nmain")

    def test_74_a_line_from_neither_side_is_no_refusal_when_the_tickets_tests_pass(self):
        """Before #74 (D-132) this merge was refused for its invented line; now the tickets' own tests
        decide, and the audit's finding is recorded on the merge's event."""
        g = self.run_group(["invent"])
        self.assertEqual(self.state(1), "landed", g.get("history"))
        self.assertEqual(self.runs("merger"), 1)
        row = next(h for h in g["history"] if "by the merger (attempt 1)" in h.get("event", ""))
        self.assertIn("app.txt: conflict hunk 1 has 1 line(s) from neither side", " ".join(row["findings"]))
        self.assertEqual(row["edited"], ["app.txt"])

    def test_a_merge_whose_tickets_tests_fail_is_tried_once_more_with_them(self):
        """#74 (replaces D-132's refused-then-retried test): the first merge breaks ticket #1's
        acceptance case; the merger runs again with the failing ticket and test in front of it."""
        self.env["FAKE_MERGER_FILES"] = json.dumps({"impl_1.txt": "bad"})
        g = self.run_group(["files", "union"])
        self.assertEqual(self.state(1), "landed", g.get("history"))
        self.assertEqual(self.runs("merger"), 2)
        self.assertTrue(any(e.startswith("merge of main") and e.endswith("failed its checks (attempt 1)")
                            for e in self.events(g)), self.events(g))
        self.assertIn("Your last attempt did not pass", self.prompt(2))
        self.assertIn("the tickets' own tests fail on your merge", self.prompt(2))
        self.assertIn("#1 fails on the merge:", self.prompt(2))
        self.assertIn("case_1.T1Acceptance.test_it (fail)", self.prompt(2))
        self.assertTrue(git(self.proj, "rev-parse", "refs/devloop/refused/g1-r1-merge1"))
        self.assertEqual(git(self.proj, "show", "main:impl_1.txt"), "ok")

    def test_tickets_tests_failing_twice_page_the_main_session(self):
        """#74 (replaces D-132's two-refusals test): both merges fail ticket #1's case: one page for
        the main session naming the ticket, its failing test and the kept merges."""
        self.env["FAKE_MERGER_FILES"] = json.dumps({"impl_1.txt": "bad"})
        g = self.run_group(["files"])
        self.assertEqual(g["state"], "stuck")
        self.assertEqual(self.state(1), "merged")
        self.assertEqual(self.runs("merger"), 2)
        row = self.page()
        self.assertEqual(row.get("audience"), "main")
        self.assertIn("the tickets' own tests failed on the merger's merge 2 times: #1 (case_1.T1Acceptance.test_it)",
                      row["text"])
        self.assertIn("#1 fails on the merge:\n  - case_1.T1Acceptance.test_it (fail)", row["text"])
        self.assertIn("refs/devloop/refused/g1-r1-merge2", row["text"])
        self.assertIn("move int/g1 to it", row["text"])
        self.assertEqual([o["action"] for o in row["options"]], ["group-ready", "group-cancel"])
        self.assertTrue(self.lacks_main(), "int/g1 is back on its head from before the merge")
        kept = git(self.proj, "rev-parse", "refs/devloop/refused/g1-r1-merge2")
        self.assertEqual(git(self.proj, "show", "%s:impl_1.txt" % kept), "bad", "the failing merge is kept")

    def test_74_a_test_red_before_the_merge_is_reported_and_does_not_block(self):
        """A unit test of ticket #1 that is red on int/g1 before the merge (and on the merge, the same
        way) is named on the merge's event and does not stop it."""
        self.env["FAKE_WORKER_FILES"] = json.dumps({"app.txt": "worker\n",
                                                     "tests/test_unit_1.py": "# red in trees [\"fix-\", \"mergebase-\"]\n"})
        g = self.run_group(["union"])
        row = next(h for h in g["history"] if "by the merger (attempt 1)" in h.get("event", ""))
        self.assertEqual(row["tests"], "green", row)
        self.assertEqual(row["red_before_merge"], ["test_unit_1"], row)
        self.assertIn("red before the merge too, not counted: test_unit_1", row["event"])
        self.assertEqual(self.runs("merger"), 1)
        self.assertFalse(self.lacks_main())

    def test_a_semantic_conflict_pages_the_main_session_at_once(self):
        g = self.run_group(["semantic"])
        self.assertEqual(g["state"], "stuck")
        self.assertEqual(self.runs("merger"), 1)
        row = self.page()
        self.assertEqual(row.get("audience"), "main")
        self.assertIn("the merger reports a semantic conflict: both sides changed what impl returns", row["text"])
        self.assertTrue(self.lacks_main())

    def test_a_commit_beyond_the_merge_is_refused(self):
        self.run_group(["extra_commit"])
        self.assertIn("is not one merge commit of", self.page()["text"])

    def test_the_ruling_reaches_the_next_merger(self):
        self.run_group(["semantic", "union"])
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--note", "keep both lines, worker first")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "landed")
        self.assertIn("keep both lines, worker first", self.prompt(1))
        self.assertEqual(git(self.proj, "show", "main:app.txt"), "worker\nmain")


class RulingLoop(LoopCase):
    """Issue #74's case end to end: main and the group both add migration V51 and both set
    VERSION=51 in lib.sh (git takes that line once, outside any hunk). The merger first reports a
    semantic conflict; the main session's ruling renumbers the group's migration to V52 and bumps
    VERSION to 52 - an edit outside the conflict hunks, which D-132's audit refused. Now the merge
    stands because ticket #1's own tests pass on it."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        os.makedirs(os.path.join(self.proj, "db"))
        with open(os.path.join(self.proj, "db", "migrations.txt"), "w") as fh:
            fh.write("V50\n")
        with open(os.path.join(self.proj, "lib.sh"), "w") as fh:
            fh.write("VERSION=50\nOTHER=1\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "migrations")
        self.env["FAKE_WORKER_FILES"] = json.dumps({"db/migrations.txt": "V50\nV51 persona\n",
                                                    "lib.sh": "VERSION=51\nOTHER=1\n"})
        self.env["FAKE_MAIN_DURING_FULL"] = json.dumps({"db/migrations.txt": "V50\nV51 bank\n",
                                                        "lib.sh": "VERSION=51\nOTHER=1\n"})
        self.env["FAKE_MERGER_FILES"] = json.dumps({"db/migrations.txt": "V50\nV51 bank\nV52 persona\n",
                                                    "lib.sh": "VERSION=52\nOTHER=1\n"})

    def prompt(self):
        with open(os.path.join(self.tmp, "wt", "runs", "fix", "g1", "r1", "merge-1", "prompt.md")) as fh:
            return fh.read()

    def test_a_ruling_that_edits_outside_the_hunks_lands_when_the_tickets_tests_pass(self):
        self.add(1)
        self.plan(worker={"1": ["write_files"]}, merger={"g1": ["semantic", "files"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.snap().groups["g1"]["state"], "stuck")
        ruling = "renumber the group's migration to V52 and set VERSION=52 in lib.sh"
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--note", ruling)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        g = self.snap().groups["g1"]
        self.assertEqual(self.state(1), "landed", [h.get("event") for h in g.get("history") or []])
        self.assertIn(ruling, self.prompt())
        self.assertIn("every edit it names is yours to make", self.prompt())
        self.assertEqual(git(self.proj, "show", "main:lib.sh"), "VERSION=52\nOTHER=1")
        self.assertEqual(git(self.proj, "show", "main:db/migrations.txt"), "V50\nV51 bank\nV52 persona")
        row = next(h for h in g["history"] if "by the merger (attempt 1)" in h.get("event", ""))
        self.assertEqual(row["tests"], "green")
        self.assertIn("lib.sh", row["edited"])
        self.assertIn("lib.sh: changed outside the conflicts (git merged this path itself)", row["findings"])
        merge = git(self.proj, "log", "--merges", "--format=%H", "-n1", "main")
        parents = git(self.proj, "rev-list", "--parents", "-n1", merge).split()[1:]
        self.assertEqual(len(parents), 2, "the merge's parents are the group head and main")
        self.assertEqual(git(self.proj, "show", "%s:lib.sh" % parents[1]), "VERSION=51\nOTHER=1")
        self.assertIn("V51 persona", git(self.proj, "show", "%s:db/migrations.txt" % parents[0]))


class ReviewLoop(LoopCase):
    """Issue #67 review: main and the group bump the same counter in a test file the same way, so
    git's merge is clean but takes the bump once; the merge step hands it to the merger as a review."""

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "tests", "test_count.py"), "w") as fh:
            fh.write("COUNT = 108\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "count")
        self.env["FAKE_WORKER_FILES"] = json.dumps({"tests/test_count.py": "COUNT = 109\n", "w.txt": "w\n"})
        self.env["FAKE_MAIN_DURING_FULL"] = json.dumps({"tests/test_count.py": "COUNT = 109\n", "m.txt": "m\n"})

    def prompt(self):
        with open(os.path.join(self.tmp, "wt", "runs", "fix", "g1", "r1", "merge-1", "prompt.md")) as fh:
            return fh.read()

    def test_the_merger_reviews_a_counter_both_sides_bumped(self):
        self.env["FAKE_MERGER_FILES"] = json.dumps({"tests/test_count.py": "COUNT = 110\n"})
        self.add(1)
        self.plan(worker={"1": ["write_files"]}, merger={"g1": ["files"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        g = self.snap().groups["g1"]
        self.assertEqual(self.state(1), "landed", g.get("history"))
        self.assertEqual(git(self.proj, "show", "main:tests/test_count.py"), "COUNT = 110", [h.get("event") for h in g.get("history") or []])
        prompt = self.prompt()
        self.assertIn("## Lines to review", prompt)
        self.assertIn("tests/test_count.py: `COUNT = 109` (merge base `COUNT = 108`; the sum: `COUNT = 110`)",
                      prompt)
        self.assertNotIn("diff3", prompt, "no conflict hunks to explain")
        self.assertIn("## What earlier agents learned", prompt)
        self.assertIn("Role memory: merger", prompt)
        self.assertTrue(any("reviewed by the merger (attempt 1); the tickets' tests passed" in h.get("event", "")
                            for h in g.get("history") or []), g.get("history"))

    def test_a_review_that_sets_another_number_is_reported_not_refused(self):
        """Before #74 (D-132) this was refused for its number; now the tickets' own tests decide (they
        pass here), and the number off the sum is a finding on the merge's event."""
        self.env["FAKE_MERGER_FILES"] = json.dumps({"tests/test_count.py": "COUNT = 111\n"})
        self.add(1)
        self.plan(worker={"1": ["write_files"]}, merger={"g1": ["files"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        g = self.snap().groups["g1"]
        self.assertEqual(self.state(1), "landed", g.get("history"))
        self.assertNotIn("decision", self.inbox_kinds())
        row = next(h for h in g["history"] if "reviewed by the merger" in h.get("event", ""))
        self.assertIn("COUNT = 111", " ".join(row["findings"]))


INV = '''"""Inventory.

#0 adds a (0 -> 1)
%s"""
NAMES = (
    "a",
%s)
COUNT = %d
'''


class FixerDoesNotSeeTheMerge(LoopCase):
    """Issue #67 step 4: a red round whose branch lacks main merges main first (the merger, audited
    by core.merging), and the fixer's round starts after that merge, so the fixer's test audit sees
    only its own commits. The merge renumbers prose next to a counter both sides bumped (#63), which
    the fixer's own audit (core.cases.RoundChange, D-125/D-129) still counts when the fixer merges."""

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "tests", "test_inv.py"), "w") as fh:
            fh.write(INV % ("", "", 1))
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "inventory")
        self.env["FAKE_WORKER_FILES"] = json.dumps({
            "red.txt": "x", "tests/test_inv.py": INV % ("#1 adds g (1 -> 2)\n", '    "g",\n', 2)})
        self.env["FAKE_MAIN_DURING_FULL"] = json.dumps({
            "tests/test_inv.py": INV % ("#9 adds m (1 -> 2)\n", '    "m",\n', 2)})
        self.merged = INV % ("#1 adds g (2 -> 3)\n#9 adds m (1 -> 2)\n", '    "g",\n    "m",\n', 3)
        self.env["FAKE_MERGER_FILES"] = json.dumps({"tests/test_inv.py": self.merged})

    def test_the_fixer_starts_after_the_audited_merge(self):
        from core import cases
        from core.gitx import Git
        self.add(1)
        self.plan(worker={"1": ["write_files"]}, merger={"g1": ["files"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        g = self.snap().groups["g1"]
        self.assertEqual(self.state(1), "landed", g.get("history"))
        self.assertNotIn("decision", self.inbox_kinds(), self.snap().inbox)
        self.assertEqual(git(self.proj, "show", "main:tests/test_inv.py") + "\n", self.merged)
        self.assertFalse(self.main_has("red.txt"))
        start = g["fix_start_sha"]
        parents = git(self.proj, "rev-list", "--parents", "-n1", start).split()[1:]
        self.assertEqual(len(parents), 2, "the fixer's round starts at the merge commit")
        # the same merge made by the fixer itself is counted by its own audit (D-125/D-129 kept), and
        # the refusal line names the counted lines and the merge they came from (#63 diagnostics)
        rc = cases.RoundChange(Git(self.proj), parents[0], start, also=parents[1])
        self.assertEqual(rc.tests, ["tests/test_inv.py"])
        line = rc.test_line("tests/test_inv.py", counted=True)
        self.assertIn("#1 adds g (2 -> 3)", line)
        self.assertIn("merge %s" % start[:12], line)


class MainSessionPages(LoopCase):
    """Issue #67: the merge step's page is the main session's (audience "main"): in the inbox like
    any page, but no notify push and no reminder."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        self.config(notify="echo notified", notify_remind_hours=1)

    def spawned(self, **extra):
        from unittest import mock
        from core import osx
        from core.config import Config, pool_for
        calls = []
        pool = pool_for(Config(self.proj))

        def spawn(*args, **kwargs):
            calls.append(kwargs.get("env"))
            return mock.Mock(pid=0)
        with mock.patch.object(osx, "spawn", side_effect=spawn):
            name = pool.report("decision", "g1", "first line", **extra)
            self.pool.update(lambda tx: tx.write("inbox/%s.json" % name, dict(
                tx.data.inbox[name], at="2020-01-01T00:00:00Z")), "test: age the page")
            pool.remind(1, 3)
        return name, calls

    def test_a_main_session_page_is_neither_pushed_nor_reminded(self):
        name, calls = self.spawned(audience="main")
        self.assertEqual(calls, [])
        self.assertEqual(self.snap().inbox[name]["audience"], "main")
        self.assertNotIn("reminded", self.snap().inbox[name])
        # positive control: the same page without the audience is pushed and reminded
        name, calls = self.spawned()
        self.assertEqual(len(calls), 2)

    def test_inbox_marks_a_main_session_page(self):
        import tickets
        row = {"kind": "decision", "ref": "g1", "text": "t", "audience": "main"}
        self.assertEqual(tickets.page_lines("p1", row)[0], "* decision g1         p1  (for the main session)")


class MainSessionBoard(unittest.TestCase):
    """Issue #67: the board labels a page meant for the main session, on its card and in the inbox list."""

    @staticmethod
    def snap(row):
        import types
        page = dict({"kind": "decision", "ref": "g1", "at": "2026-01-01T00:00:00Z", "text": "t"}, **row)
        return types.SimpleNamespace(tickets={}, groups={"g1": {"state": "stuck", "id": "g1"}},
                                     inbox={"p1": page})

    def test_a_main_session_card_is_labelled(self):
        import board
        card, = board.waiting_cards(self.snap({"audience": "main"}), 0)
        self.assertEqual(card.get("audience"), "main")
        out = board.render_card(card, (), None, False)
        self.assertIn('data-audience="main"', out)
        self.assertIn('<span class="audience">給主線</span>', out)
        card, = board.waiting_cards(self.snap({}), 0)
        self.assertNotIn("給主線", board.render_card(card, (), None, False))

    def test_the_inbox_list_labels_a_main_session_page(self):
        import board_render
        self.assertEqual(board_render.page_head({"kind": "decision", "ref": "g1", "at": "t", "audience": "main"}),
                         "decision · g1 · t · 給主線")
        self.assertEqual(board_render.page_head({"kind": "decision", "ref": "g1", "at": "t"}), "decision · g1 · t")
