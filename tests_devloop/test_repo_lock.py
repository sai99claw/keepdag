"""#47 B1: devloop's worktree add / remove / prune and fetch_back's fetch share one repository
lock. git's fetch connectivity check reads the HEAD of every registered worktree, and an add or a
remove in flight leaves one with an all-zero HEAD; without a common lock fetch_back fails at random
("bad object worktrees/<name>/HEAD", "did not send all necessary objects")."""

import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from loop_harness import GitIsolatedCase, git

from core import worktrees  # noqa: E402
from core.gitx import Git, GitError  # noqa: E402


class RepoLockCase(GitIsolatedCase):

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="repo-lock-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.proj)
        git(self.proj, "init", "-q", "-b", "main")
        with open(os.path.join(self.proj, "a.txt"), "w") as fh:
            fh.write("a\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "a")
        self.repo = Git(self.proj)

    def cases_clone(self, k, i):
        branch = "t/%d%03d-cases" % (k, i)
        path = os.path.join(self.tmp, "c%d-%d" % (k, i))
        git(self.proj, "branch", branch, "main")
        git(self.proj, "clone", "-q", "--no-local", "--depth", "1", "--single-branch", "--no-tags",
            "--branch", branch, "file://" + self.proj, path)
        with open(os.path.join(path, "case.py"), "w") as fh:
            fh.write(branch)
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "case")
        return path, branch


class FetchWaitsForTheRegistry(RepoLockCase):

    def test_fetch_back_waits_while_a_worktree_entry_is_half_made(self):
        path, branch = self.cases_clone(1, 1)
        entry = os.path.join(self.repo.common_dir(), "worktrees", "half")
        placed, fetches = threading.Event(), []
        real = self.repo.run

        def run(*args, **kw):
            if args[0] == "fetch":
                fetches.append(args)
            return real(*args, **kw)

        def half_made_add():
            with self.repo.repo_lock():
                os.makedirs(entry)
                with open(os.path.join(entry, "HEAD"), "w") as fh:
                    fh.write("0" * 40 + "\n")
                with open(os.path.join(entry, "commondir"), "w") as fh:
                    fh.write("../..\n")
                with open(os.path.join(entry, "gitdir"), "w") as fh:
                    fh.write(os.path.join(self.tmp, "half-made", ".git") + "\n")
                placed.set()
                time.sleep(1.0)
                shutil.rmtree(entry, ignore_errors=True)

        adder = threading.Thread(target=half_made_add)
        adder.start()
        self.assertTrue(placed.wait(10))
        with mock.patch.object(self.repo, "run", side_effect=run):
            worktrees.fetch_back(self.repo, path, branch)
        adder.join()
        self.assertEqual(len(fetches), 1)
        self.assertEqual(self.repo.sha("refs/heads/" + branch), git(path, "rev-parse", "HEAD"))
        self.assertFalse(os.path.exists(os.path.join(self.repo.common_dir(), "devloop-fetch-back.lock")))


class FetchBackUnderWorktreeChurn(RepoLockCase):

    SECONDS = 20

    def test_no_single_fetch_fails_while_worktrees_come_and_go(self):
        stop = time.time() + self.SECONDS
        failures, done, calls = [], [0], []
        real = self.repo.run

        def run(*args, **kw):
            if args[0] != "fetch":
                return real(*args, **kw)
            calls.append(args)
            try:
                return real(*args, **kw)
            except GitError as exc:
                failures.append(str(exc).replace(self.tmp, "")[-200:])
                raise

        def fetcher(k):
            i = 0
            while time.time() < stop:
                i += 1
                path, branch = self.cases_clone(k, i)
                try:
                    worktrees.fetch_back(self.repo, path, branch)
                    done[0] += 1
                except GitError:
                    pass
                shutil.rmtree(path, ignore_errors=True)

        def churn(k):
            i = 0
            while time.time() < stop:
                i += 1
                wt = os.path.join(self.tmp, "w%d-%d" % (k, i))
                try:
                    Git(self.proj).worktree(wt, "t/%d%03d" % (k, i), "main")
                    Git(self.proj).remove_worktree(wt)
                except GitError as exc:
                    failures.append("worktree: " + str(exc).replace(self.tmp, "")[-200:])

        threads = [threading.Thread(target=fetcher, args=(k,)) for k in range(3)] + \
                  [threading.Thread(target=churn, args=(k,)) for k in range(6)]
        with mock.patch.object(self.repo, "run", side_effect=run):
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertGreater(done[0], 0)
        self.assertEqual(failures, [])
        self.assertEqual(len(calls), done[0])


if __name__ == "__main__":
    unittest.main()
