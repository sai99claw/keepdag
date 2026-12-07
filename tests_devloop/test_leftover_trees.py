"""#197: a leftover folder that git does not know as a worktree, at one of devloop's throwaway
paths under <worktrees>, is deleted right before devloop adds a worktree there."""

import contextlib
import inspect
import io
import os
import re
import shutil
import subprocess
import types
from unittest import mock

from loop_harness import LoopCase, git

from core import gitx, worktrees  # noqa: E402
from core.gitx import Git, GitError  # noqa: E402


class T197Acceptance(LoopCase):

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)
        self.sides = 0

    # ------------------------------------------------------------ helpers

    def assert_keywords(self):
        self.assertIn("root", inspect.signature(gitx.Git.detached).parameters)
        self.assertIn("root", inspect.signature(gitx.Git.worktree).parameters)
        self.assertIn("clear_leftover", inspect.signature(worktrees.branch_tree).parameters)

    @staticmethod
    def leftover(path):
        os.makedirs(os.path.join(path, "junk"))
        with open(os.path.join(path, "junk", "x"), "w") as fh:
            fh.write("x\n")

    @staticmethod
    def line(path):
        return "gitx: removed leftover folder %s (not a git worktree)\n" % path

    def side(self, branch, start, path, text, subject):
        self.sides += 1
        where = os.path.join(self.tmp, "side-%d" % self.sides)
        new = ["-b", branch] if start else []
        git(self.proj, "worktree", "add", "-q", *new, where, start or branch)
        full = os.path.join(where, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
        git(where, "add", "-A")
        git(where, "commit", "-q", "-m", subject)
        git(self.proj, "worktree", "remove", "--force", where)
        return git(self.proj, "rev-parse", branch)

    def issuer(self, cfg):
        import ticket_issuer
        self.add(1, state="running", target="int/g1", group="g1")
        issuer = ticket_issuer.Issuer(cfg, self.pool, "1", "int/g1")
        issuer.claim()
        return issuer

    def bare_controller(self):
        from core.config import Config
        import ticket_controller
        c = ticket_controller.Controller.__new__(ticket_controller.Controller)
        c.cfg, c.repo = Config(self.proj), Git(self.proj)
        c.set_group = lambda *a, **k: None
        return c

    def commit_main(self, rel, text):
        full = os.path.join(self.proj, rel)
        os.makedirs(os.path.dirname(full) or self.proj, exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "main " + rel)
        return git(self.proj, "rev-parse", "main")

    def wt(self):
        return os.path.join(self.tmp, "wt")

    # ------------------------------------------------------------ (a) acceptance 1

    def test_1_detached_and_worktree_clear_a_leftover(self):
        self.assert_keywords()
        root = self.wt()
        os.makedirs(root)
        path = os.path.join(root, "red-t9")
        self.leftover(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            out = Git(self.proj).detached(path, "HEAD", root=root)
        self.assertEqual(out, path)
        self.assertEqual(git(path, "rev-parse", "HEAD"), git(self.proj, "rev-parse", "HEAD"))
        self.assertFalse(os.path.exists(os.path.join(path, "junk")))
        self.assertEqual(err.getvalue(), self.line(path))

        git(self.proj, "branch", "side")
        path = os.path.join(root, "rebase-t9-cases")
        self.leftover(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            out = Git(self.proj).worktree(path, "side", root=root)
        self.assertEqual(out, path)
        self.assertEqual(git(path, "symbolic-ref", "--short", "HEAD"), "side")
        self.assertFalse(os.path.exists(os.path.join(path, "junk")))
        self.assertEqual(err.getvalue(), self.line(path))

    # ------------------------------------------------------------ (b) acceptance 2

    def test_2_outside_root_or_a_regular_file_is_left_alone(self):
        self.assert_keywords()
        root = self.wt()
        os.makedirs(root)
        path = os.path.join(self.tmp, "outside", "red-t9")
        self.leftover(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(gitx.GitError) as cm:
                Git(self.proj).detached(path, "HEAD", root=root)
        self.assertTrue(str(cm.exception).rstrip().rstrip("'\"").endswith("already exists"), str(cm.exception))
        self.assertTrue(os.path.isfile(os.path.join(path, "junk", "x")))
        self.assertEqual(err.getvalue(), "")

        path = os.path.join(root, "red-t8")
        with open(path, "w") as fh:
            fh.write("not a worktree")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(gitx.GitError):
                Git(self.proj).detached(path, "HEAD", root=root)
        with open(path) as fh:
            self.assertEqual(fh.read(), "not a worktree")
        self.assertEqual(err.getvalue(), "")

    # ------------------------------------------------------------ (c) acceptance 4

    def landed_with(self, name, **plan):
        self.assert_keywords()
        self.plan(**plan)
        self.add(1)
        self.leftover(os.path.join(self.wt(), name))
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        snap = self.snap()
        self.assertEqual(snap.ticket("1").get("state"), "landed", snap.ticket("1"))
        g = snap.groups["g1"]
        self.assertEqual(g.get("state"), "landed", g)
        self.assertEqual(g.get("release"), "ok", g)
        with open(self.released) as fh:
            self.assertEqual(fh.read(), "g1 1\n")
        trailer = git(self.proj, "log", "-1", "--format=%(trailers:key=Release,valueonly)", "main")
        self.assertTrue(trailer.endswith("-g1"), trailer)

    def test_4_red_t1(self):
        self.landed_with("red-t1")
        with open(os.path.join(self.wt(), "runs", "1", "issuer.log")) as fh:
            lines = fh.read().splitlines()
        self.assertIn(self.line(os.path.join(self.wt(), "red-t1")).rstrip("\n"), lines)

    def test_4_regression_int_g1(self):
        self.landed_with("regression-int-g1")

    def test_4_release_g1(self):
        self.landed_with("release-g1")

    def test_4_fix_g1(self):
        self.landed_with("fix-g1", worker={"1": ["red", "ok"]})

    # ------------------------------------------------------------ (d) acceptance 5

    def test_5_merge_main_clears_main_g1(self):
        self.assert_keywords()
        head = self.side("int/g1", "main", "group.txt", "g\n", "group work")
        main_sha = self.commit_main("other.txt", "o\n")
        self.leftover(os.path.join(self.wt(), "main-g1"))
        c = self.bare_controller()
        out = c.merge_main({"id": "g1", "branch": "int/g1"}, head, main_sha)
        self.assertEqual(out[0], "merged", out)
        self.assertEqual(git(self.proj, "rev-parse", "int/g1"), out[1])

    def test_5_merge_no_reverify_clears_nrv_g1(self):
        self.assert_keywords()
        verified = self.side("int/g1", "main", "group.txt", "g\n", "group work")
        main_sha = self.commit_main(os.path.join("memory", "note.md"), "note\n")
        self.leftover(os.path.join(self.wt(), "nrv-g1"))
        c = self.bare_controller()
        out = c.merge_no_reverify({"id": "g1", "branch": "int/g1"}, verified, main_sha)
        self.assertIsInstance(out, str, out)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{40}", out), out)
        self.assertEqual(git(self.proj, "rev-parse", "int/g1"), out)

    # ------------------------------------------------------------ (e) acceptance 6

    def test_6_rebase_round_clears_rebase_t1_cases(self):
        self.assert_keywords()
        from core.config import Config
        self.side("int/g1", "main", "README.md", "group\n", "g")
        self.side("t/1", "int/g1", "mine.txt", "m\n", "mine")
        self.side("t/1-cases", "int/g1", "cases.txt", "c\n", "cases")
        cfg = Config(self.proj)
        path = os.path.join(cfg.worktree_root, "rebase-t1-cases")
        self.leftover(path)
        t, conflicts = self.issuer(cfg).rebase_round(self.snap().ticket("1"), 1)
        self.assertEqual(conflicts, [])
        self.assertFalse(os.path.exists(path))


class LeftoverUnits(LoopCase):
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
        self.repo = Git(self.proj)

    def leftover(self, path):
        os.makedirs(os.path.join(path, "junk"))
        with open(os.path.join(path, "junk", "x"), "w") as fh:
            fh.write("x\n")

    def test_no_root_leaves_the_folder_and_add_fails(self):
        path = os.path.join(self.root, "red-t9")
        self.leftover(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(GitError) as cm:
                self.repo.detached(path, "HEAD")
        self.assertTrue(str(cm.exception).endswith("already exists"), str(cm.exception))
        self.assertTrue(os.path.isfile(os.path.join(path, "junk", "x")))
        self.assertEqual(err.getvalue(), "")

    def test_registered_worktree_is_replaced_without_a_line(self):
        path = os.path.join(self.root, "red-t9")
        self.repo.detached(path, "HEAD", root=self.root)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.repo.detached(path, "HEAD", root=self.root), path)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(git(path, "rev-parse", "HEAD"), git(self.proj, "rev-parse", "HEAD"))

    def test_registered_worktree_is_not_deleted_by_worktree(self):
        path = os.path.join(self.root, "rebase-t9-cases")
        git(self.proj, "branch", "side")
        self.repo.worktree(path, "side", root=self.root)
        with open(os.path.join(path, "mine.txt"), "w") as fh:
            fh.write("kept\n")
        deleted = []
        with mock.patch.object(gitx, "delete_leftover", deleted.append):
            self.repo._clear_leftover(path, self.root)
        self.assertEqual(deleted, [])
        self.assertTrue(os.path.isfile(os.path.join(path, "mine.txt")))

    def test_empty_leftover_folder(self):
        path = os.path.join(self.root, "release-g1")
        os.makedirs(path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.repo.detached(path, "HEAD", root=self.root), path)
        self.assertEqual(err.getvalue(), "gitx: removed leftover folder %s (not a git worktree)\n" % path)
        self.assertEqual(git(path, "rev-parse", "HEAD"), git(self.proj, "rev-parse", "HEAD"))

    def test_folder_still_there_after_delete_gives_git_error(self):
        path = os.path.join(self.root, "red-t9")
        self.leftover(path)
        with mock.patch.object(gitx, "delete_leftover", lambda p: None):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(GitError) as cm:
                    self.repo.detached(path, "HEAD", root=self.root)
        self.assertTrue(str(cm.exception).startswith("cannot clear %s: " % path), str(cm.exception))
        self.assertEqual(err.getvalue(), "")
        self.assertTrue(os.path.isfile(os.path.join(path, "junk", "x")))

    def test_symlink_is_left_alone(self):
        target = os.path.join(self.tmp, "elsewhere")
        self.leftover(target)
        path = os.path.join(self.root, "red-t9")
        os.symlink(target, path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(GitError):
                self.repo.detached(path, "HEAD", root=self.root)
        self.assertEqual(err.getvalue(), "")
        self.assertTrue(os.path.islink(path))
        self.assertTrue(os.path.isfile(os.path.join(target, "junk", "x")))

    def test_round_start_deletes_a_leftover_fix_folder(self):
        import auto_fixer
        from core.config import Config
        git(self.proj, "branch", "int/g1")
        with mock.patch.dict(os.environ, {"KEEPDAG_ROOT": self.proj}):
            cfg = Config(self.proj)
        tree = os.path.join(cfg.worktree_root, "fix-g1")
        self.leftover(tree)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(auto_fixer.round_start(cfg, self.pool, "g1", Git(cfg.root), tree, "int/g1"), tree)
        self.assertEqual(git(tree, "symbolic-ref", "--short", "HEAD"), "int/g1")
        self.assertFalse(os.path.exists(os.path.join(tree, "junk")))
        self.assertIn("gitx: removed leftover folder %s (not a git worktree)\n" % tree, err.getvalue())


class CasesCloneUnits(LoopCase):
    """#43: the verifier's t<N>-cases is a clone that holds nothing of the worker's t/<N>."""

    leftover = LeftoverUnits.leftover

    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp, "wt")
        os.makedirs(self.root)
        self.repo = Git(self.proj)
        runs = os.path.join(self.root, "runs")
        self.cfg = types.SimpleNamespace(
            values={"worktree_setup": "touch .setup-done"}, worktree_root=self.root,
            runs_dir=lambda *parts: os.makedirs(os.path.join(runs, *parts), exist_ok=True) or os.path.join(runs, *parts),
            env=lambda: dict(os.environ))
        self.base = git(self.proj, "rev-parse", "HEAD")
        work = os.path.join(self.tmp, "t9")
        git(self.proj, "worktree", "add", "-q", "-b", "t/9", work, self.base)
        with open(os.path.join(work, "impl.txt"), "w") as fh:
            fh.write("impl\n")
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "worker")
        self.worker = git(work, "rev-parse", "HEAD")
        self.path = os.path.join(self.root, "t9-cases")

    def commit_case(self, name):
        with open(os.path.join(self.path, name), "w") as fh:
            fh.write("case\n")
        git(self.path, "add", name)
        git(self.path, "commit", "-q", "-m", name)
        return git(self.path, "rev-parse", "HEAD")

    def test_the_clone_holds_only_its_branch_and_none_of_the_worker_objects(self):
        worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases", start=self.base)
        self.assertEqual(git(self.path, "branch", "-a"), "* t/9-cases")
        self.assertEqual(git(self.path, "log", "--all", "--format=%H"), self.base)
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", self.worker], cwd=self.path,
                                           capture_output=True).returncode, 0)
        self.assertEqual(git(self.path, "remote"), "")
        self.assertTrue(os.path.exists(os.path.join(self.path, ".setup-done")), "worktree_setup did not run")

    def test_fetch_back_locks_in_the_git_dir_of_a_separate_git_dir_repo(self):
        """The lock goes in the repository's own git dir (rev-parse --git-common-dir), not a
        guessed <root>/.git: with --separate-git-dir that is a file and the lock would land in the tree."""
        main = os.path.join(self.tmp, "sep")
        gitdir = os.path.join(self.tmp, "sep.gitdir")
        git(self.tmp, "init", "-q", "--separate-git-dir", gitdir, main)
        with open(os.path.join(main, "a.txt"), "w") as fh:
            fh.write("a\n")
        git(main, "add", "-A")
        git(main, "commit", "-q", "-m", "a")
        git(main, "branch", "t/9-cases")
        clone = os.path.join(self.tmp, "sep-clone")
        git(self.tmp, "clone", "-q", "--branch", "t/9-cases", main, clone)
        with open(os.path.join(clone, "case.txt"), "w") as fh:
            fh.write("c\n")
        git(clone, "add", "-A")
        git(clone, "commit", "-q", "-m", "case")
        repo = Git(main)
        worktrees.fetch_back(repo, clone, "t/9-cases")
        self.assertEqual(repo.sha("t/9-cases"), git(clone, "rev-parse", "HEAD"))
        self.assertTrue(os.path.isfile(os.path.join(gitdir, "devloop-repo.lock")))
        self.assertFalse(os.path.exists(os.path.join(main, "devloop-repo.lock")))

    def test_fetch_back_refresh_and_remove(self):
        worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases", start=self.base)
        sha = self.commit_case("case_a.txt")
        worktrees.fetch_back(self.repo, self.path, "t/9-cases")
        self.assertEqual(self.repo.sha("t/9-cases"), sha)
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".git", "shallow")))
        self.assertTrue(os.path.isfile(os.path.join(self.repo.common_dir(), "devloop-repo.lock")))
        self.assertFalse(os.path.exists(os.path.join(self.proj, "devloop-repo.lock")))
        # devloop moves the branch (a rebase): the clone follows, untracked files stay
        side = os.path.join(self.tmp, "side")
        git(self.proj, "worktree", "add", "-q", side, "t/9-cases")
        with open(os.path.join(side, "case_b.txt"), "w") as fh:
            fh.write("b\n")
        git(side, "add", "-A")
        git(side, "commit", "-q", "-m", "b")
        git(self.proj, "worktree", "remove", "--force", side)
        with open(os.path.join(self.path, "untracked.txt"), "w") as fh:
            fh.write("u\n")
        worktrees.refresh(self.repo, self.path, "t/9-cases")
        self.assertEqual(git(self.path, "rev-parse", "HEAD"), self.repo.sha("t/9-cases"))
        self.assertTrue(os.path.exists(os.path.join(self.path, "untracked.txt")))
        # an existing clone is reused as it is
        self.assertEqual(worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases"), self.path)
        self.assertTrue(os.path.exists(os.path.join(self.path, "untracked.txt")))
        worktrees.remove_tree(self.repo, self.path)
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.repo.sha("t/9-cases"), git(self.proj, "rev-parse", "t/9-cases"))

    def test_a_leftover_folder_or_old_worktree_is_replaced_by_a_clone(self):
        git(self.proj, "branch", "t/9-cases", self.base)
        self.repo.worktree(self.path, "t/9-cases")
        worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases")
        self.assertTrue(worktrees.is_clone(self.path))
        self.assertNotIn(self.path, git(self.proj, "worktree", "list"))
        shutil.rmtree(self.path)
        self.leftover(self.path)
        worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases")
        self.assertTrue(worktrees.is_clone(self.path))
        self.assertFalse(os.path.exists(os.path.join(self.path, "junk")))

    def test_a_failed_setup_removes_the_clone(self):
        self.cfg.values["worktree_setup"] = "exit 3"
        with self.assertRaises(worktrees.SetupFailed):
            worktrees.cases_clone(self.cfg, self.repo, self.path, "t/9-cases", start=self.base)
        self.assertFalse(os.path.exists(self.path))
