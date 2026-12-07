"""#198: a folder at one of devloop's throwaway paths that is still there after devloop deleted it
raises gitx.TreeInUse naming the path and the processes holding it; an issuer stops its ticket
with reason env."""

import contextlib
import io
import os
import subprocess
from unittest import mock

from loop_harness import LoopCase, git

from core import gitx, osx  # noqa: E402
from core.gitx import Git, GitError  # noqa: E402

PREFIX = "cannot clear %s: it is not a git worktree and is still there after deleting it; "


class T198Acceptance(LoopCase):

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    # ------------------------------------------------------------ helpers

    def root(self):
        root = os.path.join(self.tmp, "wt")
        os.makedirs(root, exist_ok=True)
        return root

    @staticmethod
    def leftover(path):
        os.makedirs(os.path.join(path, "sub"))
        with open(os.path.join(path, "sub", "x"), "w") as fh:
            fh.write("x\n")

    def child(self, cwd):
        proc = subprocess.Popen(["sleep", "30"], cwd=cwd)

        def stop():
            proc.terminate()
            proc.wait(10)
        self.addCleanup(stop)
        return proc

    def registered(self, path):
        real = os.path.realpath(path)
        out = git(self.proj, "worktree", "list", "--porcelain")
        return [l for l in out.splitlines()
                if l.startswith("worktree ") and os.path.realpath(l[len("worktree "):]) == real]

    def raises_in_use(self, call, path):
        with mock.patch.object(gitx, "delete_leftover", lambda p: None), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(gitx.TreeInUse) as ctx:
                call()
        exc = ctx.exception
        self.assertIsInstance(exc, gitx.GitError)
        self.assertEqual(exc.path, path)
        self.assertTrue(os.path.exists(os.path.join(path, "sub", "x")))
        self.assertEqual(self.registered(path), [])
        self.assertEqual(err.getvalue(), "")
        return exc

    def assert_held_by_child(self, exc, path, proc):
        self.assertIsInstance(exc.pids, list)
        self.assertIn(proc.pid, exc.pids)
        text = str(exc)
        self.assertTrue(text.startswith(PREFIX % path + "held by pids "), text)
        self.assertIn(str(proc.pid), text)

    # ------------------------------------------------------------ (a) acceptances 1-3

    def test_a_detached_raises_tree_in_use(self):
        self.assertTrue(hasattr(gitx, "TreeInUse"))
        root = self.root()
        path = os.path.join(root, "red-t9")
        self.leftover(path)
        proc = self.child(os.path.join(path, "sub"))
        exc = self.raises_in_use(lambda: Git(self.proj).detached(path, "HEAD", root=root), path)
        self.assert_held_by_child(exc, path, proc)

    def test_a_worktree_raises_tree_in_use(self):
        self.assertTrue(hasattr(gitx, "TreeInUse"))
        root = self.root()
        git(self.proj, "branch", "side")
        path = os.path.join(root, "fix-g9")
        self.leftover(path)
        proc = self.child(os.path.join(path, "sub"))
        exc = self.raises_in_use(lambda: Git(self.proj).worktree(path, "side", root=root), path)
        self.assert_held_by_child(exc, path, proc)

    # ------------------------------------------------------------ (b) acceptance 1

    def test_b_holders_unknown_or_empty(self):
        self.assertTrue(hasattr(gitx, "TreeInUse"))
        self.assertTrue(hasattr(gitx, "holders"))
        root = self.root()
        path = os.path.join(root, "red-t9")
        self.leftover(path)
        for value, tail in ((None, "the processes holding it could not be listed"),
                            ([], "no process holding it was found")):
            with mock.patch.object(gitx, "holders", lambda p, v=value: v):
                exc = self.raises_in_use(lambda: Git(self.proj).detached(path, "HEAD", root=root), path)
            self.assertEqual(exc.pids, value)
            self.assertEqual(str(exc), PREFIX % path + tail)

    def test_b_message_sorts_pids(self):
        self.assertTrue(hasattr(gitx, "TreeInUse"))
        exc = gitx.TreeInUse("/x", [12, 3])
        self.assertIsInstance(exc, gitx.GitError)
        self.assertEqual(exc.path, "/x")
        self.assertEqual(str(exc), PREFIX % "/x" + "held by pids 3, 12")
        self.assertEqual(str(gitx.TreeInUse("/x", None)), PREFIX % "/x" + "the processes holding it could not be listed")
        self.assertEqual(str(gitx.TreeInUse("/x", [])), PREFIX % "/x" + "no process holding it was found")

    # ------------------------------------------------------------ (c) acceptance 3

    def test_c_holders(self):
        self.assertTrue(hasattr(gitx, "holders"))
        self.assertEqual(gitx.HOLDERS_TIMEOUT, 30)
        folder = os.path.join(self.tmp, "held")
        os.makedirs(os.path.join(folder, "sub"))
        proc = self.child(os.path.join(folder, "sub"))
        got = gitx.holders(folder)
        self.assertIsInstance(got, list)
        self.assertIn(proc.pid, got)
        self.assertEqual(got, sorted(got))
        fresh = os.path.join(self.tmp, "fresh")
        os.makedirs(os.path.join(fresh, "a"))
        self.assertEqual(gitx.holders(fresh), [])

    # ------------------------------------------------------------ (d) acceptance 4

    def test_d_issuer_outcome_env(self):
        self.assertTrue(hasattr(gitx, "TreeInUse"))
        import ticket_issuer
        issuer = mock.Mock()
        issuer.id = "7"
        exc = gitx.TreeInUse("/w/red-t7", [4242])
        issuer.go.side_effect = exc
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc = ticket_issuer._outcome(issuer)
        self.assertEqual(rc, 1)
        issuer.stop_agents.assert_called_once_with()
        self.assertTrue(issuer.stuck.called)
        self.assertEqual(issuer.stuck.call_args[0][:2], ("env", str(exc)))
        self.assertIn("ticket_issuer: #7 stuck (env): cannot clear /w/red-t7", err.getvalue())


class TreeInUseUnits(LoopCase):
    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)
        self.root = os.path.join(self.tmp, "wt")
        os.makedirs(self.root)

    def test_plain_git_error_keeps_reason_error(self):
        import ticket_issuer
        issuer = mock.Mock()
        issuer.id = "7"
        issuer.go.side_effect = GitError("git worktree add failed")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(ticket_issuer._outcome(issuer), 1)
        self.assertEqual(issuer.stuck.call_args[0][:2], ("error", "git worktree add failed"))
        self.assertIn("ticket_issuer: #7 stuck (error): git worktree add failed", err.getvalue())

    def test_no_proc_and_no_lsof_gives_none(self):
        real_isdir = os.path.isdir

        def no_proc(p):
            return False if p == "/proc" else real_isdir(p)

        def missing(argv, **kw):
            raise osx.OSFailure("cannot start lsof: not found")
        with mock.patch.object(gitx.os.path, "isdir", no_proc), mock.patch.object(gitx, "run", missing):
            self.assertIsNone(gitx.holders(self.root))

    def test_lsof_output_is_read_whatever_its_exit_code(self):
        real_isdir = os.path.isdir
        seen = []

        def no_proc(p):
            return False if p == "/proc" else real_isdir(p)

        def lsof(argv, **kw):
            seen.append((argv, kw.get("timeout")))
            return osx.Result(1, "812\n35\n812\n", "lsof: WARNING: something\n")
        with mock.patch.object(gitx.os.path, "isdir", no_proc), mock.patch.object(gitx, "run", lsof):
            self.assertEqual(gitx.holders(self.root), [35, 812])
        self.assertEqual(seen, [(["lsof", "-t", "+D", self.root], gitx.HOLDERS_TIMEOUT)])

    def test_lsof_past_the_time_limit_gives_none(self):
        real_isdir = os.path.isdir

        def no_proc(p):
            return False if p == "/proc" else real_isdir(p)
        with mock.patch.object(gitx.os.path, "isdir", no_proc), \
                mock.patch.object(gitx, "run", lambda argv, **kw: osx.Result(-9, "12\n", "", timed_out=True)):
            self.assertIsNone(gitx.holders(self.root))

    def test_holders_runs_after_the_lock_is_released(self):
        path = os.path.join(self.root, "red-t9")
        os.makedirs(os.path.join(path, "sub"))
        repo = Git(self.proj)
        locked = []
        real_lock = repo.repo_lock

        @contextlib.contextmanager
        def lock():
            with real_lock():
                locked.append(True)
                try:
                    yield
                finally:
                    locked.pop()
        seen = []

        def spy(p):
            seen.append((p, list(locked)))
            return []
        with mock.patch.object(repo, "repo_lock", lock), \
                mock.patch.object(gitx, "delete_leftover", lambda p: None), \
                mock.patch.object(gitx, "holders", spy):
            with self.assertRaises(gitx.TreeInUse):
                repo.detached(path, "HEAD", root=self.root)
        self.assertEqual(seen, [(path, [])])
