"""the pool, DAG and git rules, the git-isolated test base (#54) and the classes #54 runs nested"""

import calendar
import glob
import html
import io
import json
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, HERE, HOME, LOOP, ROLES, TESTS, GitIsolatedCase, LoopCase, git, own_origin  # noqa: E402,F401
from core import dag as dagmod  # noqa: E402
from core import osx, pages  # noqa: E402
from core import pool as pool_mod  # noqa: E402
from core.pool import Pool, shown_state, TICKET_STATES  # noqa: E402


class TheHappyPath(LoopCase):
    def test_two_dependent_tickets_land_together_and_release_once(self):
        res = self.run_py("ticket_creator.py", "--request", "build two things")
        self.assertEqual(res.returncode, 0, res.stderr)
        snap = self.snap()
        self.assertEqual(sorted(snap.tickets), ["1", "2"])
        self.assertEqual(snap.dag["2"]["depends_on"], ["1"])
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "landed")
        self.assertEqual(self.state(2), "landed")
        groups = list(self.snap().groups.values())
        self.assertEqual(len(groups), 1, "together tickets share one integration branch")
        self.assertEqual(groups[0]["members"], ["1", "2"])
        self.assertTrue(self.main_has("impl_1.txt") and self.main_has("impl_2.txt"))
        with open(self.released) as fh:
            self.assertEqual(fh.read().split(), ["g1", "1,2"])
        self.assertIn("landed", self.inbox_kinds())
        self.assertIn("created", self.inbox_kinds())

    def test_an_alone_ticket_gets_its_own_integration_branch(self):
        self.add(1)
        self.add(2)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        groups = {g["id"]: g["members"] for g in self.snap().groups.values()}
        self.assertEqual(sorted(groups.values()), [["1"], ["2"]])
        self.assertEqual(self.state(2), "landed")


class FirstTicketId(unittest.TestCase):
    """dag.json's first_ticket_id: a pool restarted after a loss starts its numbers there."""

    def test_floor_applies_until_higher_numbers_exist(self):
        from core.pool import Snapshot

        def snap(dag, tickets=()):
            return Snapshot({"dag": dag, "tickets": {i: {} for i in tickets}, "groups": {}})
        self.assertEqual(snap({"tickets": {}}).next_ticket_id(), "1")
        self.assertEqual(snap({"tickets": {}, "first_ticket_id": 100}).next_ticket_id(), "100")
        self.assertEqual(snap({"tickets": {}, "first_ticket_id": 100}, ["100", "101"]).next_ticket_id(), "102")
        self.assertEqual(snap({"tickets": {}, "first_ticket_id": 100}, ["150"]).next_ticket_id(), "151")
        for bad in (0, -5, "100", True, None):
            self.assertEqual(snap({"tickets": {}, "first_ticket_id": bad}).next_ticket_id(), "1")


class TwoClones(GitIsolatedCase):
    """two clones (a, b) of one bare pool remote"""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="loop-pool-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        seed = Pool(os.path.join(self.tmp, "seed"), remote=None).init()
        self.bare = os.path.join(self.tmp, "remote.git")
        git(self.tmp, "clone", "-q", "--bare", seed.path, self.bare)
        self.a = self._clone("a")
        self.b = self._clone("b")

    def _clone(self, name):
        path = os.path.join(self.tmp, name)
        git(self.tmp, "clone", "-q", self.bare, path)
        git(path, "config", "user.name", name)
        git(path, "config", "user.email", name + "@t")
        return Pool(path, remote="origin")


class PoolRules(TwoClones):
    def test_a_rejected_push_reapplies_the_change_on_fresh_data(self):
        calls = []

        def change_b(tx):
            calls.append(1)
            if len(calls) == 1:   # someone else writes first
                self.a.update(lambda t2: t2.write("tickets/1.json", {"id": "1", "state": "ready"}), "a")
            t = tx.data.tickets.get("1")
            tx.write("tickets/2.json", {"id": "2", "saw_1": t is not None})
        self.b.update(change_b, "b")
        self.assertEqual(len(calls), 2)
        snap = self.a.snapshot()
        self.assertEqual(sorted(snap.tickets), ["1", "2"])
        self.assertTrue(snap.tickets["2"]["saw_1"])

    def test_a_change_that_touches_nothing_runs_no_git_add_or_commit(self):
        head = self.a.git.sha("HEAD")
        seen = []
        run = self.a.git.run

        def counted(*args, **kw):
            seen.append(args[0] if args else None)
            return run(*args, **kw)
        with mock.patch.object(self.a.git, "run", side_effect=counted):
            self.assertEqual(self.a.update(lambda tx: "read only", "nothing"), "read only")
        self.assertNotIn("add", seen)
        self.assertNotIn("commit", seen)
        self.assertEqual(self.a.git.sha("HEAD"), head)

    def test_a_rejected_push_backs_off_before_the_next_try(self):
        calls, sleeps = [], []

        def change_b(tx):
            calls.append(1)
            if len(calls) == 1:
                self.a.update(lambda t2: t2.write("tickets/1.json", {"id": "1"}), "a")
            tx.write("tickets/2.json", {"id": "2"})
        with mock.patch("core.pool._backoff", side_effect=sleeps.append):
            self.b.update(change_b, "b")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(sleeps), 1)
        self.assertTrue(0 < sleeps[0] <= 2.0, sleeps)

    def test_gc_auto_runs_every_gc_every_commits(self):
        from core import pool as pool_mod
        seen = []
        run = self.a.git.run

        def counted(*args, **kw):
            if args and args[0] == "gc":
                seen.append(args)
            return run(*args, **kw)
        with mock.patch.object(pool_mod, "GC_EVERY", 3), \
                mock.patch.object(self.a.git, "run", side_effect=counted):
            for i in range(7):
                self.a.update(lambda tx, i=i: tx.write("tickets/%d.json" % i, {"id": str(i)}), "w%d" % i)
        self.assertEqual(seen, [("gc", "--auto", "--quiet")] * 2)
        with open(os.path.join(self.a.path, ".git", "devloop-commits")) as fh:
            self.assertEqual(fh.read().strip(), "1")

    def test_a_write_counts_only_once_pushed(self):
        self.a.update(lambda tx: tx.write("tickets/5.json", {"id": "5"}), "a")
        self.assertIn("5", self.b.snapshot().tickets)


class LocalPoolSync(TwoClones):
    """A pool with no remote: a read throws away what a stopped write left, and writes no reflog line"""

    def test_a_read_restores_the_files_and_leaves_the_reflog_alone(self):
        pool = Pool(os.path.join(self.tmp, "seed"), remote=None)
        for i in ("1", "2"):
            pool.update(lambda tx: tx.write("tickets/%s.json" % i, {"id": i}), "add " + i)

        def path(rel):
            return os.path.join(pool.path, rel)
        with open(path(".git/logs/HEAD")) as fh:
            before = fh.read()
        with open(path("tickets/1.json"), "w") as fh:       # changed and staged
            fh.write('{"id": "X"}')
        with open(path("tickets/3.json"), "w") as fh:       # new and staged
            fh.write('{"id": "3"}')
        git(pool.path, "add", "-A")
        os.remove(path("tickets/2.json"))                   # gone, not staged
        self.assertEqual({k: t["id"] for k, t in pool.snapshot().tickets.items()}, {"1": "1", "2": "2"})
        self.assertEqual(git(pool.path, "status", "--porcelain"), "")
        for _ in range(3):
            pool.snapshot()
        with open(path(".git/logs/HEAD")) as fh:
            self.assertEqual(fh.read(), before)


class SnapshotCache(TwoClones):
    """#40: reads are parsed once per HEAD sha and synced once per controller tick"""

    def counting(self, pool):
        counts = {"fetch": 0, "read_all": 0}
        run, read_all = pool.git.run, pool._read_all

        def counted_run(*args, **kw):
            if args and args[0] == "fetch":
                counts["fetch"] += 1
            return run(*args, **kw)

        def counted_read_all():
            counts["read_all"] += 1
            return read_all()
        pool.git.run = counted_run
        pool._read_all = counted_read_all
        return counts

    def test_one_sync_per_tick(self):
        counts = self.counting(self.a)
        for _ in range(3):
            self.a.begin_tick()
            for _ in range(5):
                self.a.snapshot()
        self.assertEqual(counts["fetch"], 3)

    def test_without_ticks_every_read_syncs(self):
        counts = self.counting(self.a)
        for _ in range(4):
            self.a.snapshot()
        self.assertEqual(counts["fetch"], 4)

    def test_writes_keep_syncing_inside_a_tick(self):
        counts = self.counting(self.a)
        self.a.begin_tick()
        self.a.snapshot()
        self.b.update(lambda tx: tx.write("tickets/7.json", {"id": "7"}), "b")
        seen = []
        self.a.update(lambda tx: seen.append("7" in tx.data.tickets), "a reads in a write")
        self.assertEqual(seen, [True], "a write acts on fresh data")
        self.assertEqual(counts["fetch"], 2)

    def test_cached_read_equals_fresh_read_and_is_a_copy(self):
        self.a.update(lambda tx: tx.write("tickets/1.json", {"id": "1", "state": "ready", "history": [{"e": 1}]}), "a")
        counts = self.counting(self.a)
        first = self.a.snapshot()
        second = self.a.snapshot()
        self.assertEqual(first.raw, second.raw)
        self.assertEqual(second.raw, self.a._read_all())
        first.tickets["1"]["state"] = "mutated"
        first.tickets["1"]["history"].append({"e": 2})
        first.dag["9"] = {"depends_on": []}
        third = self.a.snapshot()
        self.assertEqual(third.tickets["1"], {"id": "1", "state": "ready", "history": [{"e": 1}]})
        self.assertNotIn("9", third.dag)
        self.assertEqual(counts["read_all"], 2, "three snapshots, one parse (plus the direct call)")

    def test_another_process_commit_is_seen_at_the_next_tick(self):
        self.a.begin_tick()
        self.assertNotIn("3", self.a.snapshot().tickets)
        self.b.update(lambda tx: tx.write("tickets/3.json", {"id": "3"}), "b")   # another machine
        self.a.begin_tick()
        self.assertIn("3", self.a.snapshot().tickets)

    def test_a_local_commit_by_another_process_is_seen_without_a_sync(self):
        self.a.begin_tick()
        self.a.snapshot()
        other = Pool(self.a.path, remote="origin")   # another process on the same working copy
        other.update(lambda tx: tx.write("tickets/4.json", {"id": "4"}), "other")
        self.assertIn("4", self.a.snapshot().tickets, "HEAD moved, so the cache is not used")

    def test_own_write_is_seen_in_the_same_tick(self):
        self.a.begin_tick()
        self.a.snapshot()
        self.a.update(lambda tx: tx.write("tickets/6.json", {"id": "6"}), "a")
        self.assertIn("6", self.a.snapshot().tickets)

    def test_a_failed_change_drops_the_cache(self):
        self.a.snapshot()

        def bad(tx):
            tx.write("tickets/8.json", {"id": "8"})
            raise RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            self.a.update(bad, "bad")
        self.assertIsNone(self.a._cache)


class PeekRules(TwoClones):
    """Pool.peek: a file of the local checkout without a sync, BUSY while a write holds the lock"""

    def test_peek_reads_the_local_file_as_committed(self):
        self.a.update(lambda tx: tx.write("tickets/3.json", {"id": "3"}), "a")
        self.assertEqual(self.a.peek("tickets/3.json"), {"id": "3"})
        self.assertIsNone(self.a.peek("tickets/9.json"))
        self.assertEqual(self.a.peek("tickets/9.json", {}), {})

    def test_peek_is_busy_while_a_write_holds_the_lock(self):
        seen = []

        def change(tx):
            tx.write("tickets/5.json", {"id": "5"})
            seen.append(Pool(self.a.path, remote="origin").peek("tickets/5.json"))
        self.a.update(change, "a")
        self.assertIs(seen[0], pool_mod.BUSY, "a write still committing is not shown")
        self.assertEqual(self.a.peek("tickets/5.json"), {"id": "5"})


class SnapshotCost(GitIsolatedCase):
    """the measured cost of one snapshot() on a pool the size of the largest project's (about 550 tickets)"""

    @staticmethod
    def fixture():
        rows = lambda n: [{"at": "2026-11-28T00:00:00Z", "event": "e" * 120} for _ in range(n)]
        files = {}
        for n in range(1, 551):
            files["tickets/%d.json" % n] = {
                "id": str(n), "title": "ticket %d" % n, "state": "landed", "group": "g%d" % ((n - 1) % 160 + 1),
                "objective": "o" * 200, "acceptance": ["a" * 300 for _ in range(8)],
                "outline": "x" * 4000, "test_plan": "t" * 2000, "history": rows(50)}
        for k in range(1, 161):
            files["groups/g%d.json" % k] = {
                "id": "g%d" % k, "branch": "int/g%d" % k, "state": "landed",
                "members": [str((k - 1) * 3 % 550 + 1 + j) for j in range(3)], "history": rows(10)}
        for i in range(1, 301):
            files["inbox/p%d.json" % i] = {
                "kind": "landed", "ref": "g%d" % ((i - 1) % 160 + 1), "text": "p" * 300,
                "at": "2026-11-28T00:00:00Z", "acked": True}
        files["dag.json"] = {"tickets": {str(n): {"depends_on": []} for n in range(1, 551)}}
        return files

    def test_snapshot_of_a_550_ticket_pool(self):
        tmp = tempfile.mkdtemp(prefix="snapshot-cost-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        seed = Pool(os.path.join(tmp, "seed"), remote=None).init()
        files = self.fixture()
        for rel, data in files.items():
            osx.write_json(os.path.join(seed.path, rel), data)
        git(seed.path, "add", "-A")
        git(seed.path, "commit", "-q", "-m", "fixture")
        bare = os.path.join(tmp, "remote.git")
        git(tmp, "clone", "-q", "--bare", seed.path, bare)
        path = os.path.join(tmp, "a")
        git(tmp, "clone", "-q", bare, path)
        git(path, "config", "user.name", "a")
        git(path, "config", "user.email", "a@t")
        pool = Pool(path, remote="origin")
        pool.snapshot()   # warm-up

        def timed(fn):
            out = []
            for _ in range(5):
                t0 = time.perf_counter()
                res = fn()
                out.append(time.perf_counter() - t0)
            return out, res
        snaps, snap = timed(pool.snapshot)   # HEAD unchanged: the cached parse, copied (#40)

        def cold():
            pool._cache = None
            return pool.snapshot()
        colds, _ = timed(cold)
        reads, _ = timed(pool._read_all)
        size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(path)
                   if ".git" not in d.split(os.sep) for f in fs if f.endswith(".json"))
        sys.stderr.write("snapshot cost: 550 tickets, 160 groups, 300 pages, %.1f MB of json, "
                         "snapshot median %.3f s max %.3f s (cached), uncached median %.3f s, read part median %.3f s, "
                         "%s cores\n"
                         % (size / 1e6, statistics.median(snaps), max(snaps), statistics.median(colds),
                            statistics.median(reads), os.cpu_count()))
        self.assertEqual(len(snap.tickets), 550)
        self.assertEqual(len(snap.groups), 160)
        self.assertEqual(len(snap.inbox), 300)
        self.assertEqual(snap.tickets["275"], files["tickets/275.json"])


class ShownState(unittest.TestCase):
    def test_merged_and_landed_have_labels_others_pass_through(self):
        self.assertEqual(shown_state("merged"), "功能完成")
        self.assertEqual(shown_state("landed"), "驗證完成")
        self.assertEqual(shown_state("ready"), "ready")
        self.assertIsNone(shown_state(None))
        for st in ("ready", "running", "stuck", "cancelled"):
            self.assertEqual(shown_state(st), st)
        self.assertIn("merged", TICKET_STATES)
        self.assertIn("landed", TICKET_STATES)


class GitRules(GitIsolatedCase):
    def test_a_merge_blocked_by_an_untracked_file_is_reported_not_raised(self):
        tmp = tempfile.mkdtemp(prefix="loop-git-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        git(tmp, "init", "-q", "-b", "main")
        git(tmp, "config", "user.name", "t")
        git(tmp, "config", "user.email", "t@t")
        open(os.path.join(tmp, "a.txt"), "w").write("a")
        git(tmp, "add", "-A")
        git(tmp, "commit", "-q", "-m", "a")
        git(tmp, "checkout", "-q", "-b", "other")
        open(os.path.join(tmp, "cache.pyc"), "w").write("from other")
        git(tmp, "add", "-A")
        git(tmp, "commit", "-q", "-m", "cache")
        git(tmp, "checkout", "-q", "main")
        open(os.path.join(tmp, "cache.pyc"), "w").write("untracked here")
        from core.gitx import Git
        ok, why = Git(tmp).merge("other")
        self.assertFalse(ok)
        self.assertIn("overwritten", why)
        self.assertEqual(git(tmp, "status", "--porcelain"), "?? cache.pyc")

    def test_a_repository_hook_never_runs_inside_devloops_git(self):
        tmp = tempfile.mkdtemp(prefix="loop-git-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        git(tmp, "init", "-q", "-b", "main")
        git(tmp, "config", "user.name", "t")
        git(tmp, "config", "user.email", "t@t")
        hook = os.path.join(tmp, ".git", "hooks", "pre-commit")
        with open(hook, "w") as fh:
            fh.write("#!/bin/sh\ntouch \"%s\"\nexit 1\n" % os.path.join(tmp, "hook-ran"))
        os.chmod(hook, 0o755)
        open(os.path.join(tmp, "a.txt"), "w").write("a")
        from core.gitx import Git
        g = Git(tmp)
        g.run("add", "-A")
        g.run("commit", "-q", "-m", "a")
        self.assertFalse(os.path.exists(os.path.join(tmp, "hook-ran")))
        self.assertEqual(g.out("log", "--format=%s"), "a")


class ReplayUnits(GitIsolatedCase):
    """Git.own_commits and Git.replay (D-098): a ticket branch replayed on its target's head."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="loop-replay-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        git(self.tmp, "init", "-q", "-b", "main")
        self.commit("a.txt", "a", "init")
        from core.gitx import Git
        self.g = Git(self.tmp)

    def commit(self, path, text, subject, author=None):
        with open(os.path.join(self.tmp, path), "w") as fh:
            fh.write(text)
        git(self.tmp, "add", "-A")
        extra = ["--author", author] if author else []
        git(self.tmp, "commit", "-q", "-m", subject, *extra)
        return git(self.tmp, "rev-parse", "HEAD")

    def subjects(self, rng):
        return git(self.tmp, "log", "--format=%s", rng).splitlines()

    def test_own_commits_skip_merges_and_what_they_brought_in(self):
        git(self.tmp, "checkout", "-q", "-b", "target")
        self.commit("t.txt", "t", "target 1")
        git(self.tmp, "checkout", "-q", "-b", "t/1")
        mine = self.commit("m.txt", "m", "mine 1")
        git(self.tmp, "checkout", "-q", "target")
        self.commit("o.txt", "o", "other ticket")
        git(self.tmp, "checkout", "-q", "t/1")
        git(self.tmp, "merge", "-q", "--no-ff", "--no-edit", "target")
        mine2 = self.commit("m.txt", "m2", "mine 2")
        self.assertEqual(self.g.own_commits("t/1", ["target", "main"]), [mine, mine2])

    def test_a_linear_branch_on_its_start_is_not_rewritten(self):
        start = git(self.tmp, "rev-parse", "HEAD")
        git(self.tmp, "checkout", "-q", "-b", "t/1")
        self.commit("m.txt", "m", "mine 1")
        head = self.commit("m.txt", "m2", "mine 2")
        own = self.g.own_commits("t/1", [start])
        self.assertEqual(self.g.replay(start, own), (True, ""))
        self.assertEqual(git(self.tmp, "rev-parse", "HEAD"), head)

    def test_no_own_commits_ends_at_the_start(self):
        git(self.tmp, "checkout", "-q", "-b", "target")
        start = self.commit("t.txt", "t", "target 1")
        git(self.tmp, "checkout", "-q", "-b", "t/1", "main")
        self.assertEqual(self.g.replay(start, []), (True, ""))
        self.assertEqual(git(self.tmp, "rev-parse", "t/1"), start)
        self.assertEqual(git(self.tmp, "status", "--porcelain"), "")

    def test_replay_drops_a_change_already_in_the_target_and_keeps_authors(self):
        git(self.tmp, "checkout", "-q", "-b", "target")
        start = self.commit("same.txt", "same", "target has it")
        git(self.tmp, "checkout", "-q", "-b", "t/1", "main")
        self.commit("same.txt", "same", "already there")
        self.commit("m.txt", "m", "mine", author="Ann <ann@x>")
        own = self.g.own_commits("t/1", [start])
        self.assertEqual(len(own), 2)
        self.assertEqual(self.g.replay(start, own), (True, ""))
        self.assertEqual(self.subjects(start + "..HEAD"), ["mine"])
        self.assertEqual(git(self.tmp, "log", "-1", "--format=%an <%ae>|%cn <%ce>"),
                         "Ann <ann@x>|devloop <devloop@localhost>")

    def test_a_conflict_is_reported_and_the_branch_is_put_back(self):
        git(self.tmp, "checkout", "-q", "-b", "target")
        start = self.commit("a.txt", "target", "target a")
        git(self.tmp, "checkout", "-q", "-b", "t/1", "main")
        head = self.commit("a.txt", "mine", "mine a")
        ok, why = self.g.replay(start, self.g.own_commits("t/1", [start]))
        self.assertFalse(ok)
        self.assertIn("a.txt", why)
        self.assertEqual(git(self.tmp, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.tmp, "symbolic-ref", "--short", "HEAD"), "t/1")
        self.assertEqual(git(self.tmp, "status", "--porcelain"), "")


class DiffLinesUnits(GitIsolatedCase):
    """Git.diff_lines: added and removed lines of base...head with the file each belongs to."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="loop-difflines-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        git(self.tmp, "init", "-q", "-b", "main")
        self.write("mod.txt", "a\nb\nc\n")
        self.write("gone.txt", "g1\ng2\n")
        self.write("tail.txt", "t1\nt2\n")
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "base")
        git(self.tmp, "checkout", "-q", "-b", "t/1")
        from core.gitx import Git
        self.g = Git(self.tmp)

    def write(self, path, text):
        with open(os.path.join(self.tmp, path), "w") as fh:
            fh.write(text)

    def change(self):
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "change")
        return self.g.diff_lines("main")

    def test_modified_file(self):
        self.write("mod.txt", "a\nB\nc\nd\n")
        self.assertEqual(self.change(), [("-", "mod.txt", "b"), ("+", "mod.txt", "B"), ("+", "mod.txt", "d")])

    def test_new_file(self):
        self.write("new.txt", "n1\nn2\n")
        self.assertEqual(self.change(), [("+", "new.txt", "n1"), ("+", "new.txt", "n2")])

    def test_deleted_file_takes_its_old_path(self):
        os.remove(os.path.join(self.tmp, "gone.txt"))
        self.assertEqual(self.change(), [("-", "gone.txt", "g1"), ("-", "gone.txt", "g2")])

    def test_path_with_a_space(self):
        self.write("with space.txt", "s\n")
        self.write("mod.txt", "a\nc\n")
        self.assertEqual(self.change(), [("-", "mod.txt", "b"), ("+", "with space.txt", "s")])

    def test_no_newline_marker_is_not_content(self):
        self.write("tail.txt", "t1\nt2\nt3")
        self.assertEqual(self.change(), [("+", "tail.txt", "t3")])
        self.write("tail.txt", "t1\n")
        git(self.tmp, "commit", "-q", "-am", "again")
        self.assertEqual(self.g.diff_lines("HEAD~1"), [("-", "tail.txt", "t2"), ("-", "tail.txt", "t3")])

    def test_content_starting_with_plus_plus_or_minus_minus(self):
        self.write("mod.txt", "-- a\n++ b\n--- c\n+++ d\n")
        self.assertEqual(self.change(), [
            ("-", "mod.txt", "a"), ("-", "mod.txt", "b"), ("-", "mod.txt", "c"),
            ("+", "mod.txt", "-- a"), ("+", "mod.txt", "++ b"), ("+", "mod.txt", "--- c"), ("+", "mod.txt", "+++ d")])
        self.write("mod.txt", "x\n")
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "again")
        self.assertEqual(self.g.diff_lines("HEAD~1"), [
            ("-", "mod.txt", "-- a"), ("-", "mod.txt", "++ b"), ("-", "mod.txt", "--- c"), ("-", "mod.txt", "+++ d"),
            ("+", "mod.txt", "x")])


class NotifyUnits(LoopCase):
    def test_absent_notify_never_spawns(self):
        from unittest import mock
        from core.config import Config, pool_for
        pool = pool_for(Config(self.proj)).init()
        with mock.patch("core.osx.spawn") as spawn:
            pool.report("decision", "5", "first\nsecond")
        spawn.assert_not_called()

    def test_notify_must_be_null_or_a_non_empty_string(self):
        from core import osx
        from core.config import Config
        for bad in (5, "", ["x"]):
            self.config(notify=bad)
            with self.assertRaises(osx.OSFailure) as ctx:
                Config(self.proj)
            self.assertIn("devloop.notify", str(ctx.exception))
        for good in (None, "true"):
            self.config(notify=good)
            Config(self.proj)


class RemindUnits(LoopCase):
    """Pool.remind and Controller.remind (#161): reminders for unread decision and env pages."""

    def pool_with(self, rows):
        from core.config import Config, pool_for
        self.config(notify="true")
        pool = pool_for(Config(self.proj)).init()

        def change(tx):
            for name, row in rows.items():
                tx.write("inbox/%s.json" % name, row)
        pool.update(change, "test pages")
        return pool

    @staticmethod
    def ago(seconds):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))

    def page(self, kind="decision", age=3 * 3600, **extra):
        row = {"kind": kind, "ref": "5", "text": "one\ntwo", "at": self.ago(age), "acked": False}
        row.update(extra)
        return row

    def test_due_rule(self):
        pool = self.pool_with({
            "a-due": self.page(),
            "b-env": self.page("env"),
            "c-idle": self.page("idle"),
            "d-acked": self.page(acked=True),
            "e-young": self.page(age=3600),
            "f-bad-at": self.page(at="yesterday"),
            "g-full": self.page(reminded=[self.ago(9 * 3600)] * 3),
            "h-recent": self.page(reminded=[self.ago(1800)]),
            "i-spaced": self.page(age=9 * 3600, reminded=[self.ago(5 * 3600)]),
        })
        with mock.patch("core.osx.spawn") as spawn:
            names = pool.remind(2, 3)
        self.assertEqual(names, ["a-due", "b-env", "i-spaced"])
        texts = [c.kwargs["env"]["DEVLOOP_PAGE_TEXT"] for c in spawn.call_args_list]
        self.assertEqual(texts[0], "waiting 3h 0m (reminder 1 of 3): one")
        self.assertEqual(texts[2], "waiting 9h 0m (reminder 2 of 3): one")
        inbox = pool.snapshot().inbox
        self.assertEqual(len(inbox["i-spaced"]["reminded"]), 2)
        self.assertNotIn("reminded", inbox["e-young"])
        before = dict(self.page(), reminded=None)
        after = dict(inbox["a-due"], reminded=None)
        self.assertEqual(sorted(after), sorted(before))
        self.assertFalse(inbox["a-due"]["acked"])

    def test_a_page_of_a_landed_or_cancelled_subject_is_not_reminded(self):
        pool = self.pool_with({
            "a-landed": self.page(ref="5"), "b-cancelled": self.page(ref="6"), "c-ready": self.page(ref="7"),
            "d-group-cancelled": self.page(ref="g1"), "e-group-open": self.page(ref="g2"),
            "f-unknown": self.page(ref="login-x"),
        })

        def change(tx):
            for ident, state in (("5", "landed"), ("6", "cancelled"), ("7", "ready")):
                tx.put_ticket({"id": ident, "state": state, "history": []})
            for gid, state in (("g1", "cancelled"), ("g2", "open")):
                tx.put_group({"id": gid, "state": state, "members": [], "history": []})
        pool.update(change, "test subjects")
        with mock.patch("core.osx.spawn"):
            self.assertEqual(pool.remind(2, 3), ["c-ready", "e-group-open", "f-unknown"])

    def test_request_pages_stop_reminding_when_handled_or_superseded(self):
        pool = self.pool_with({
            "a-opened": self.page(ref="request", age=7200, request_id="r-1"),
            "b-older": self.page(ref="request", age=10800, request_id="r-2"),
            "c-newer": self.page(ref="request", age=7200, request_id="r-2"),
            "d-waiting": self.page(ref="request", age=7200, request_id="r-3"),
            "e-legacy": self.page(ref="request", age=7200),
        })
        pool.update(lambda tx: tx.put_ticket({"id": "1", "state": "ready", "request_id": "r-1", "history": []}),
                    "test: opened ticket for r-1")
        with mock.patch("core.osx.spawn"):
            self.assertEqual(pool.remind(2, 3), ["c-newer", "d-waiting", "e-legacy"])

    def test_no_notify_or_no_hours_writes_nothing(self):
        pool = self.pool_with({"a": self.page()})
        with mock.patch.object(pool, "update") as update:
            self.assertEqual(pool.remind(None, 3), [])
            pool.notify = None
            self.assertEqual(pool.remind(2, 3), [])
        update.assert_not_called()

    def test_nothing_due_enters_no_update(self):
        pool = self.pool_with({"young": self.page(age=600), "acked": self.page(acked=True)})
        with mock.patch.object(pool, "update") as update, mock.patch("core.osx.spawn") as spawn:
            self.assertEqual(pool.remind(2, 3), [])
        update.assert_not_called()
        spawn.assert_not_called()

    def test_settings_are_checked(self):
        from core.config import Config
        cfg = Config(self.proj)
        self.assertEqual((cfg.notify_remind_hours, cfg.notify_remind_max), (2, 3))
        for bad in (0, -1, True, "2", [2]):
            self.config(notify_remind_hours=bad)
            with self.assertRaises(osx.OSFailure) as ctx:
                Config(self.proj)
            self.assertIn("devloop.notify_remind_hours", str(ctx.exception))
        for good in (None, 2, 0.5):
            self.config(notify_remind_hours=good)
            self.assertEqual(Config(self.proj).values["notify_remind_hours"], good)
        for bad in (0, -1, True, 1.5, "3", None):
            self.config(notify_remind_max=bad)
            with self.assertRaises(osx.OSFailure) as ctx:
                Config(self.proj)
            self.assertIn("devloop.notify_remind_max", str(ctx.exception))
        for good in (1, 3):
            self.config(notify_remind_max=good)
            Config(self.proj)

    def test_controller_survives_a_failed_reminder_write(self):
        import ticket_controller
        ctl = ticket_controller.Controller.__new__(ticket_controller.Controller)
        ctl.cfg = mock.Mock(notify_remind_hours=2, notify_remind_max=3, poll_seconds=0)
        ctl.pool = mock.Mock()
        ctl.pool.remind.side_effect = osx.OSFailure("disk full")
        ctl.stopping = False
        ticks = iter([True, False])
        with mock.patch.object(ctl, "tick", side_effect=lambda: next(ticks)), \
                mock.patch.object(ctl, "report_idle") as idle, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err, \
                mock.patch("time.sleep"):
            self.assertEqual(ctl.run(), 0)
        self.assertEqual(ctl.pool.remind.call_count, 2)
        ctl.pool.remind.assert_called_with(2, 3)
        idle.assert_called_once_with()
        lines = err.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(line.startswith("ticket_controller: reminder") for line in lines))


class KeepDAGRelease(GitIsolatedCase):
    """scripts/release.sh, KeepDAG's own devloop.release: prints the landing commit's Release: trailer."""

    MSG = "devloop: release record for group g1\n\nRelease: 20261128-g1\nTickets: 1,2"

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="ac-release-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.git("init", "-q", "-b", "main")
        self.git("-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "--allow-empty", "-m", self.MSG)
        self.sha = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.run(["git"] + list(args), cwd=self.tmp, check=True, capture_output=True,
                              text=True).stdout

    def release(self, **env):
        full = dict(os.environ, GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x", **env)
        full.pop("DEVLOOP_REMOTE", None)
        full.update(env)
        return subprocess.run(["sh", os.path.join(HOME, "scripts", "release.sh")], cwd=self.tmp,
                              env=full, capture_output=True, text=True)

    def test_prints_the_trailer_name_and_makes_no_tag(self):
        for _ in range(2):
            res = self.release(DEVLOOP_RELEASE_SHA=self.sha, DEVLOOP_GROUP="g1", DEVLOOP_TICKETS="1,2")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout.splitlines()[-1], "released 20261128-g1")
            self.assertEqual(self.git("tag", "-l"), "")

    def test_refuses_without_a_sha(self):
        self.assertNotEqual(self.release().returncode, 0)

    def test_a_remote_is_not_used(self):
        res = self.release(DEVLOOP_RELEASE_SHA=self.sha, DEVLOOP_GROUP="g1", DEVLOOP_TICKETS="1,2",
                           DEVLOOP_REMOTE="nowhere")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines()[-1], "released 20261128-g1")
        self.assertEqual(self.git("tag", "-l"), "")
        self.assertNotIn("not pushed", res.stderr)

    def test_keepdag_config_names_it(self):
        with open(os.path.join(HOME, "board", "config.json")) as fh:
            self.assertEqual(json.load(fh)["devloop"]["release"], "sh scripts/release.sh")


class T110Acceptance(GitIsolatedCase):
    """release.sh exits 86 (the environment) when the commit carries no Release: trailer; no file makes tags."""

    BANNED = ("refs/tags/", "git tag", "push --tags")

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="ac-release-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.git("init", "-q", "-b", "main")
        self.git("-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "--allow-empty", "-m", "c")
        self.sha = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.run(["git"] + list(args), cwd=self.tmp, check=True, capture_output=True,
                              text=True).stdout

    def release(self, **env):
        full = dict(os.environ, GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")
        full.pop("DEVLOOP_REMOTE", None)
        full.update(env)
        return subprocess.run(["sh", os.path.join(HOME, "scripts", "release.sh")], cwd=self.tmp,
                              env=full, capture_output=True, text=True)

    def test_no_trailer_exits_86(self):
        res = self.release(DEVLOOP_RELEASE_SHA=self.sha, DEVLOOP_GROUP="g2")
        self.assertEqual(res.returncode, 86, res.stderr)
        self.assertIn("Release:", res.stderr)
        self.assertNotIn("released", res.stdout)

    def test_script_text_and_header(self):
        with open(os.path.join(HOME, "scripts", "release.sh")) as fh:
            text = fh.read()
        for bad in ("git tag", "refs/tags", "git push"):
            self.assertNotIn(bad, text)
        header = text.split("set -eu")[0]
        for need in ("Release:", "86", "git log --grep '^Release:'"):
            self.assertIn(need, header)

    def test_no_code_file_makes_tags(self):
        hits = []
        for d in ("bin", "devloop", "scripts"):
            for root, dirs, files in os.walk(os.path.join(HOME, d)):
                dirs[:] = [x for x in dirs if x != "__pycache__"]
                for name in files:
                    if name.endswith(".md"):
                        continue
                    path = os.path.join(root, name)
                    with open(path, errors="replace") as fh:
                        for n, line in enumerate(fh, 1):
                            if any(b in line for b in self.BANNED):
                                hits.append("%s:%d" % (path, n))
        self.assertEqual(hits, [])


class DagRules(unittest.TestCase):
    def test_problems(self):
        dag = {"1": {"depends_on": ["2"]}, "2": {"depends_on": ["1"]}, "3": {"depends_on": ["9"]}}
        text = "\n".join(dagmod.problems(dag))
        self.assertIn("cycle", text)
        self.assertIn("#3 depends on #9", text)

    def test_topo_puts_dependencies_first(self):
        dag = {"3": {"depends_on": ["1", "2"]}, "2": {"depends_on": ["1"]}, "1": {}}
        self.assertEqual(dagmod.topo(dag), ["1", "2", "3"])


class T54Acceptance(unittest.TestCase):
    """#54: git-using test classes run git with an isolated configuration (empty global, no
    system, identity t / t@t), so a machine's global or system git settings never reach them."""

    NESTED = ("TheHappyPath", "PoolRules", "GitRules", "KeepDAGRelease")

    def base(self):
        cls = globals().get("GitIsolatedCase")
        self.assertIsNotNone(cls, "tests_devloop/loop_harness.py defines no class GitIsolatedCase")
        return cls

    def tmpdir(self):
        tmp = tempfile.mkdtemp(prefix="t54-")
        self.addCleanup(shutil.rmtree, tmp, True)
        return tmp

    @staticmethod
    def summary(result):
        rows = []
        for kind, items in (("error", result.errors), ("failure", result.failures)):
            for test, tb in items:
                last = [ln for ln in tb.strip().splitlines() if ln.strip()][-1:] or [""]
                name = last[0].split(":", 1)[0].strip()
                rows.append("%s %s (%s)" % (kind, test.id(), name))
        return "; ".join(rows)

    def test_item1_base_class_and_subclasses(self):
        cls = self.base()
        self.assertTrue(issubclass(cls, unittest.TestCase), "GitIsolatedCase is not a unittest.TestCase")
        for name in ("LoopCase", "PoolRules", "GitRules", "KeepDAGRelease"):
            self.assertTrue(issubclass(globals()[name], cls), "%s is not a subclass of GitIsolatedCase" % name)

    def test_items2_3_environment_inside_and_restored_after(self):
        cls = self.base()
        from unittest import mock
        own = self.tmpdir()
        other = os.path.join(own, "other-gitconfig")
        with open(other, "w") as fh:
            fh.write("[user]\n\tname = someone\n")
        seen = {}

        class Probe(cls):
            def test_probe(self):
                env = dict(os.environ)
                seen["env"] = env
                path = env.get("GIT_CONFIG_GLOBAL", "")
                seen["isfile"] = bool(path) and os.path.isfile(path)
                seen["size"] = os.path.getsize(path) if seen["isfile"] else None

        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": other}):
            before = dict(os.environ)
            result = unittest.TextTestRunner(stream=io.StringIO()).run(
                unittest.defaultTestLoader.loadTestsFromTestCase(Probe))
            after = dict(os.environ)
        self.assertTrue(result.wasSuccessful() and result.testsRun == 1,
                        "probe run failed: %s" % self.summary(result))
        env = seen["env"]
        path = env.get("GIT_CONFIG_GLOBAL")
        # item 2
        self.assertNotEqual(path, other, "GIT_CONFIG_GLOBAL kept the file named before the test")
        self.assertTrue(seen["isfile"], "GIT_CONFIG_GLOBAL does not name an existing file")
        self.assertEqual(seen["size"], 0, "GIT_CONFIG_GLOBAL file is not empty")
        self.assertNotEqual(os.path.realpath(os.path.dirname(path)), os.path.realpath(own))
        self.assertFalse(os.path.realpath(path).startswith(os.path.realpath(own) + os.sep))
        self.assertEqual(env.get("GIT_CONFIG_NOSYSTEM"), "1")
        self.assertEqual(env.get("GIT_AUTHOR_NAME"), "t")
        self.assertEqual(env.get("GIT_COMMITTER_NAME"), "t")
        self.assertEqual(env.get("GIT_AUTHOR_EMAIL"), "t@t")
        self.assertEqual(env.get("GIT_COMMITTER_EMAIL"), "t@t")
        # item 3
        self.assertEqual(after, before, "os.environ differs after the test from before it")
        self.assertFalse(os.path.exists(path), "the test's GIT_CONFIG_GLOBAL file still exists")

    def hostile_run(self, var):
        from unittest import mock
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in list(os.environ):
            if (key in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_NOSYSTEM",
                        "DEVLOOP_SLOT", "DEVLOOP_TICKET", "DEVLOOP_GROUP", "DEVLOOP_ROLE")
                    or key.startswith("GIT_CONFIG_KEY_") or key.startswith("GIT_CONFIG_VALUE_")):
                del os.environ[key]
        tmp = self.tmpdir()
        signer = os.path.join(tmp, "signer.sh")
        with open(signer, "w") as fh:
            fh.write("#!/bin/sh\necho 'signer refused' >&2\nexit 1\n")
        os.chmod(signer, 0o755)
        hostile = os.path.join(tmp, "hostile-gitconfig")
        with open(hostile, "w") as fh:
            fh.write("[commit]\n\tgpgsign = true\n[gpg]\n\tformat = openpgp\n\tprogram = %s\n" % signer)
        if var == "GIT_CONFIG_SYSTEM":
            empty = os.path.join(tmp, "empty-gitconfig")
            open(empty, "w").close()
            os.environ["GIT_CONFIG_GLOBAL"] = empty
        os.environ[var] = hostile
        loader = unittest.defaultTestLoader
        suite = unittest.TestSuite(loader.loadTestsFromTestCase(globals()[n]) for n in self.NESTED)
        result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
        self.assertGreater(result.testsRun, 0)
        self.assertTrue(result.wasSuccessful(), "nested run not green: %s" % self.summary(result))

    def test_item4_hostile_global_config(self):
        self.hostile_run("GIT_CONFIG_GLOBAL")

    def test_item5_hostile_system_config(self):
        self.hostile_run("GIT_CONFIG_SYSTEM")


class GitLockCollisionText(GitIsolatedCase):
    """#47: a git command that fails on a lock file another git holds says which lock (so which
    repository) and which git processes run at that moment, not only git's last advice line."""

    def repo(self):
        tmp = tempfile.mkdtemp(prefix="loop-git-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        git(tmp, "init", "-q", "-b", "main")
        open(os.path.join(tmp, "a.txt"), "w").write("a")
        git(tmp, "add", "-A")
        git(tmp, "commit", "-q", "-m", "a")
        open(os.path.join(tmp, "a.txt"), "w").write("b")
        return tmp

    def failure(self, tmp):
        from core.gitx import Git, GitError
        with self.assertRaises(GitError) as cm:
            Git(tmp).run("commit", "-q", "-a", "-m", "b")
        return str(cm.exception)

    def test_the_text_names_the_command_and_the_lock_file(self):
        tmp = self.repo()
        lock = os.path.join(tmp, ".git", "index.lock")
        open(lock, "w").close()
        text = self.failure(tmp)
        self.assertIn("git commit -q -a failed in %s" % tmp, text)
        self.assertTrue(any("Unable to create '%s': File exists" % p in text for p in (lock, os.path.realpath(lock))),
                        text)
        self.assertIn("no other git process runs", text)

    def test_the_text_names_a_running_git_process_and_its_folder(self):
        tmp = self.repo()
        open(os.path.join(tmp, ".git", "index.lock"), "w").close()
        other = subprocess.Popen(["git", "hash-object", "--stdin"], cwd=tmp, stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL)
        self.addCleanup(other.wait)
        self.addCleanup(other.stdin.close)
        text = self.failure(tmp)
        self.assertRegex(text, r"pid %d \([^()]*git hash-object --stdin in (%s|%s)\)" % (
            other.pid, re.escape(tmp), re.escape(os.path.realpath(tmp))))

    def test_a_replay_stopped_by_a_lock_names_the_command_and_the_lock(self):
        from core.gitx import Git
        tmp = self.repo()
        git(tmp, "commit", "-q", "-a", "-m", "b")
        start = git(tmp, "rev-parse", "HEAD~1")
        mine = git(tmp, "rev-parse", "HEAD")
        lock = os.path.join(tmp, ".git", "refs", "heads", "main.lock")
        open(lock, "w").close()
        g = Git(tmp)
        ok, why = g.replay(start, [mine])
        self.assertFalse(ok)
        self.assertFalse(g.conflict)
        self.assertIn("git rebase -i --empty=drop failed in %s" % tmp, why)
        self.assertTrue(any("Unable to create '%s': File exists" % p in why for p in (lock, os.path.realpath(lock))),
                        why)


if __name__ == "__main__":
    unittest.main()
